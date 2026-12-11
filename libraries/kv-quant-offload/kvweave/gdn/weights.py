# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Static output-aware weights for the GDN recurrent state (GDN state compression report, sections 5.10 / 5.10.1).

The codec compresses S~ = W S Nh (HF layout S[K,V]) instead of S so that the inner codec's squared error is the
first-order output error of the state error.  W acts on the key axis (from the observability Gramian M), Nh on the value
axis (from gated RMSNorm / gate / out_proj, N).  Two kinds share one interface:
  none : identity (-> plain squared-error SVD + allocator, the MSE baseline)
  diag : W, Nh diagonal  (square roots of the regularised diagonals; a table of 2*128 numbers per head)
Regularisation: X + eps * mean(diag X) * I.
Tables are per GDN layer (ordinal among the linear-attention layers).  A table is generated from a model and a text corpus
by ``python -m kvweave.gdn.calibrate``; ``kvweave/gdn/tables`` is where a bundled table, if any, is looked up
(see default_table_path())."""
from __future__ import annotations

import hashlib
import os
from importlib import resources

import torch

NONE, DIAG = 0, 1
KIND_NAMES = {NONE: "none", DIAG: "diag"}
KIND_CODES = {v: k for k, v in KIND_NAMES.items()}
FORMAT_VERSION = 1
DEFAULT_TABLE = "qwen3.5-9b_diag_eps0.01.pt"


def default_table_path() -> str:
    """Path where a diag weight table bundled with the package would be (Qwen3.5-9B, eps 0.01); the file may not exist."""
    return str(resources.files(__package__) / "tables" / DEFAULT_TABLE)


def missing_table_message(path: str) -> str:
    return (f"diag weight table not found: {path}\n"
            "  Generate one from the model and a text corpus (a directory of .txt / .md / .jsonl documents):\n"
            "    python -m kvweave.gdn.calibrate --model <model dir> --corpus <corpus dir> --out <table.pt>\n"
            "  and point LMCACHE_MP_KVWEAVE_SSM_SVD_WEIGHTS_PATH at it (vllm-start.sh does this on its own when "
            "GDN_CALIBRATION_CORPUS is set), or use LMCACHE_MP_KVWEAVE_SSM_SVD_WEIGHTS=none.")


def _fingerprint(*tensors: torch.Tensor, extra: str = "") -> bytes:
    h = hashlib.sha256(extra.encode())
    for t in tensors:
        h.update(t.detach().cpu().contiguous().numpy().tobytes())
    return h.digest()[:8]


def _root_diag(x: torch.Tensor, eps: float):
    x = x.double()
    xr = x + eps * x.mean(-1, keepdim=True)
    w = xr.clamp_min(1e-30).sqrt()
    return w, 1.0 / w


class Weights:
    """Per-layer K-side (wk) and V-side (wv) weights and their inverses; apply / invert on [..., H, K, V] states."""

    def __init__(self, kind: int, wk=None, wk_inv=None, wv=None, wv_inv=None, fingerprint: bytes = b"\0" * 8,
                 meta: dict | None = None):
        self.kind, self.wk, self.wk_inv, self.wv, self.wv_inv = kind, wk, wk_inv, wv, wv_inv
        self.fingerprint, self.meta = fingerprint, meta or {}

    # ---- construction ----------------------------------------------------------------
    @classmethod
    def none(cls) -> "Weights":
        return cls(NONE)

    @classmethod
    def from_moments(cls, M: torch.Tensor, N: torch.Tensor, kind: str = "diag", eps: float = 1e-2,
                     meta: dict | None = None) -> "Weights":
        """M [L,H,K,K], N [L,H,V,V] (full moment tables) or already-diagonal [L,H,K] / [L,H,V] tables; kind must be 'diag'."""
        code = KIND_CODES[kind]
        fp = _fingerprint(M, N, extra=f"{kind}:{eps}")
        if code == DIAG:
            dm = M.diagonal(dim1=-2, dim2=-1) if M.dim() == 4 else M
            dn = N.diagonal(dim1=-2, dim2=-1) if N.dim() == 4 else N
            (wk, wk_i), (wv, wv_i) = _root_diag(dm, eps), _root_diag(dn, eps)
        else:
            raise ValueError(kind)
        return cls(code, wk, wk_i, wv, wv_inv=wv_i, fingerprint=fp, meta=dict(meta or {}, eps=eps))

    # ---- (de)serialisation ------------------------------------------------------------
    def save(self, path: str) -> None:
        torch.save({"version": FORMAT_VERSION, "kind": KIND_NAMES[self.kind], "fingerprint": self.fingerprint,
                    "wk": self.wk, "wk_inv": self.wk_inv, "wv": self.wv, "wv_inv": self.wv_inv, "meta": self.meta}, path)

    @classmethod
    def load(cls, path: str) -> "Weights":
        if not os.path.isfile(path):
            raise FileNotFoundError(missing_table_message(path))
        d = torch.load(path, map_location="cpu", weights_only=True)
        if d.get("version") != FORMAT_VERSION:
            raise ValueError(f"unsupported weight table version {d.get('version')!r} in {path}")
        return cls(KIND_CODES[d["kind"]], d["wk"], d["wk_inv"], d["wv"], d["wv_inv"], d["fingerprint"], d.get("meta"))

    # ---- use -------------------------------------------------------------------------
    def check_layers(self, layers) -> list[int]:
        """Table indices as ints; for kind diag every index must lie in [0, n_table_layers).  The tables are indexed by
        the ordinal among the GDN layers, NOT by the model layer number, and an out-of-range index would silently read other
        memory in the XPU kernel (garbage / non-finite output), so it is rejected here."""
        ids = [int(i) for i in layers]
        if self.kind != NONE:
            n = int(self.wk.shape[0])
            bad = [i for i in ids if not 0 <= i < n]
            if bad:
                raise ValueError(f"layer index {bad} outside the weight table ({n} layers); the table index is the ordinal "
                                 f"among the linear-attention layers, not the model layer number")
        return ids

    def _apply(self, S: torch.Tensor, layers, wk, wv) -> torch.Tensor:
        """S [Lg, B, H, K, V]; layers: table index per leading entry."""
        if self.kind == NONE:
            return S
        idx = torch.as_tensor(self.check_layers(layers), dtype=torch.long)
        k, v = wk[idx], wv[idx]                                                 # [Lg,H,K] / [Lg,H,V]
        x = S.double() * k[:, None, :, :, None] * v[:, None, :, None, :]
        return x.float()

    def apply(self, S: torch.Tensor, layers) -> torch.Tensor:
        return self._apply(S, layers, self.wk, self.wv)

    def invert(self, S: torch.Tensor, layers) -> torch.Tensor:
        return self._apply(S, layers, self.wk_inv, self.wv_inv)

    def kind_name(self) -> str:
        return KIND_NAMES[self.kind]
