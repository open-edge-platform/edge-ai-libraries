# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""XPU backend of the spectral codec (wire format GSP1); the work is done by
kvweave_quant_xpu.spectral_encode_chunk / spectral_decode_chunk (kvweave/csrc/spectral_sycl.cpp).

Supports weights kind none / diag."""
from __future__ import annotations

import struct

import torch

from .format import HEADER_FMT, HEADER_SIZE, MAGIC, VERSION, SpectralConfig, framed_upper_bound
from .weights import DIAG, NONE, Weights, default_table_path


def available() -> bool:
    try:
        from kvweave import kvweave_quant_xpu as kx
    except ImportError:
        return False
    return hasattr(kx, "spectral_encode_chunk") and torch.xpu.is_available()


class XpuSpectralCodec:
    def __init__(self, cfg: SpectralConfig, weights: Weights | None = None, eps_abs: float = 1e-9,
                 max_sweeps: int = 20, device: str = "xpu"):
        from kvweave import kvweave_quant_xpu as kx

        self.cfg = cfg
        self.weights = weights if weights is not None else Weights.none()
        if self.weights.kind not in (NONE, DIAG):
            raise ValueError("XpuSpectralCodec supports weights none/diag only")
        self.eps_abs, self.max_sweeps, self.device, self._kx = eps_abs, max_sweeps, device, kx
        self._layer_cache: dict[tuple, torch.Tensor] = {}
        w = self.weights
        if w.kind == DIAG:
            f = lambda t: t.float().contiguous().to(device)
            self._wk, self._wv, self._wki, self._wvi = f(w.wk), f(w.wv), f(w.wk_inv), f(w.wv_inv)
        else:
            self._wk = self._wv = self._wki = self._wvi = None

    def _layers(self, layers) -> torch.Tensor:
        # validated on the host: the kernel indexes the weight tables with these values and does not bounds-check them.
        # Cached per id tuple: the ids are fixed per model, and the small pageable H2D copy costs ~0.2 ms per call.
        ids = tuple(self.weights.check_layers(layers))
        t = self._layer_cache.get(ids)
        if t is None:
            t = self._layer_cache[ids] = torch.as_tensor(ids, dtype=torch.int32).to(self.device)
        return t

    def encode_chunk_ssm(self, ssm: torch.Tensor, layers) -> bytes:
        """ssm [Lg, B, H, V, K] fp32 (vLLM layout, any device) -> GSP1 payload bytes."""
        Lg, Bk, H, V, K = ssm.shape
        if (K, V) != (128, 128):
            raise ValueError(f"XPU spectral kernel supports 128 x 128 heads, got {K} x {V}")
        cfg, w = self.cfg, self.weights
        r = min(cfg.r_max, K, V)
        hdr = struct.pack(HEADER_FMT, MAGIC, VERSION, w.kind, 0, 0, w.fingerprint, Lg, Bk, H, K, V, r, float(cfg.budget_bits))
        src = ssm.to(torch.float32).contiguous().to(self.device)
        out = self._kx.spectral_encode_chunk(src, self._wk, self._wv, self._layers(layers),
                                             torch.frombuffer(bytearray(hdr), dtype=torch.uint8), float(cfg.budget_bits),
                                             r, w.kind, self.eps_abs, self.max_sweeps)
        return out.cpu().numpy().tobytes()

    def encode_framed_paged(self, layer_ptrs: torch.Tensor, block_ids: torch.Tensor, num_blocks: int,
                            page_stride_bytes: int, base_off_bytes: int, dtype: torch.dtype, heads: int, layer_ids,
                            out: torch.Tensor) -> int:
        """Like :meth:`encode_framed`, but the ssm is read straight from paged KV pages on the device (``layer_ptrs`` /
        ``block_ids`` are the int64 XPU vectors of the paged Mamba quantizers; the ssm of a page is [heads, 128, 128]
        starting ``base_off_bytes`` into it) and the framed payload is written into ``out`` (contiguous uint8 CPU
        tensor, at least ``framed_upper_bound`` bytes).  Returns the number of bytes written."""
        ids = [int(i) for i in layer_ids]
        lg, bk = int(layer_ptrs.numel()), int(block_ids.numel())
        if len(ids) != lg or not ids or max(ids) > 255 or min(ids) < 0:
            raise ValueError(f"layer_ids {ids} do not match ssm layers {lg} (or exceed one byte)")
        cfg, w = self.cfg, self.weights
        r = min(cfg.r_max, 128)
        prefix = 1 + len(ids)
        if out.numel() < prefix:
            raise ValueError("out must be a contiguous uint8 tensor large enough for the payload")
        hdr = struct.pack(HEADER_FMT, MAGIC, VERSION, w.kind, 0, 0, w.fingerprint, lg, bk, heads, 128, 128, r,
                          float(cfg.budget_bits))
        out[:prefix].copy_(torch.tensor([len(ids), *ids], dtype=torch.uint8))
        n = self._kx.spectral_encode_chunk_paged(
            layer_ptrs, block_ids, int(num_blocks), int(page_stride_bytes), int(base_off_bytes), dtype, int(heads),
            self._wk, self._wv, self._layers(ids), torch.frombuffer(bytearray(hdr), dtype=torch.uint8),
            float(cfg.budget_bits), r, w.kind, self.eps_abs, self.max_sweeps, out[prefix:])
        return prefix + int(n)

    def decode_chunk_ssm(self, payload, layers) -> torch.Tensor:
        view = memoryview(payload)
        magic, ver, kind, _, _, fp, Lg, Bk, H, K, V, r, _bits = struct.unpack_from(HEADER_FMT, view, 0)
        if magic != MAGIC or ver != VERSION:
            raise ValueError(f"not a GSP1 v{VERSION} payload: {magic!r} v{ver}")
        if kind != self.weights.kind or fp != self.weights.fingerprint:
            raise ValueError("weight table mismatch: payload kind/fingerprint differ from the loaded table")
        p = torch.frombuffer(bytearray(view), dtype=torch.uint8).to(self.device)
        out = self._kx.spectral_decode_chunk(p, self._wki, self._wvi, self._layers(layers), Lg, Bk, H, r, kind)
        return out.cpu()

    def decode_framed_paged(self, payload, layer_ptrs: torch.Tensor, block_ids: torch.Tensor, num_blocks: int,
                            page_stride_bytes: int, base_off_bytes: int, dtype: torch.dtype, heads: int,
                            skip_blocks: int = 0) -> None:
        """Decode a framed payload (see :meth:`encode_framed`) straight into paged KV pages: the ssm of a page is
        [heads, 128, 128] starting ``base_off_bytes`` into it, converted to ``dtype``; the first ``skip_blocks`` blocks of
        the chunk are left untouched.  ``layer_ptrs`` / ``block_ids`` are the int64 XPU vectors of the paged Mamba
        quantizers.  Raises ``ValueError`` if the payload does not match the destination."""
        view = memoryview(payload)
        n = int(view[0])
        layers = list(view[1:1 + n])
        gsp = view[1 + n:]
        magic, ver, kind, _, _, fp, Lg, Bk, H, K, V, r, _bits = struct.unpack_from(HEADER_FMT, gsp, 0)
        if magic != MAGIC or ver != VERSION:
            raise ValueError(f"not a GSP1 v{VERSION} payload: {magic!r} v{ver}")
        if kind != self.weights.kind or fp != self.weights.fingerprint:
            raise ValueError("weight table mismatch: payload kind/fingerprint differ from the loaded table")
        if (Lg, Bk, H, K, V) != (int(layer_ptrs.numel()), int(block_ids.numel()), int(heads), 128, 128):
            raise ValueError(f"svd ssm payload {(Lg, Bk, H, K, V)} does not match the paged destination")
        if gsp.readonly:   # bytes input: torch needs a writable buffer (a memoryview of a tensor/ndarray is used as is)
            gsp = memoryview(bytearray(gsp))
        p = torch.frombuffer(gsp, dtype=torch.uint8).to(self.device)
        self._kx.spectral_decode_chunk_paged(
            p, self._wki, self._wvi, self._layers(layers), layer_ptrs, block_ids, int(num_blocks),
            int(page_stride_bytes), int(base_off_bytes), dtype, int(skip_blocks), Lg, Bk, H, r, kind)

    # --- framed payload: [n_layers u8][layer ids u8 x n_layers][GSP1] -- self-describing, so decode needs no context -------
    def encode_framed(self, ssm: torch.Tensor, layer_ids) -> bytes:
        ids = [int(i) for i in layer_ids]
        if len(ids) != ssm.shape[0] or not ids or max(ids) > 255 or min(ids) < 0:
            raise ValueError(f"layer_ids {ids} do not match ssm layers {ssm.shape[0]} (or exceed one byte)")
        return bytes([len(ids), *ids]) + self.encode_chunk_ssm(ssm, ids)

    def decode_framed(self, payload) -> torch.Tensor:
        view = memoryview(payload)
        n = int(view[0])
        return self.decode_chunk_ssm(view[1 + n:], list(view[1:1 + n]))

    def framed_upper_bound(self, layers: int, blocks: int, heads: int, key_dim: int, value_dim: int) -> int:
        return framed_upper_bound(layers, blocks, heads, key_dim, value_dim, self.cfg.budget_bits)

    @classmethod
    def from_options(cls, weights: str, weights_path: str | None, budget_bits: float, r_max: int, eps_abs: float = 1e-9,
                     max_sweeps: int = 20, device: str = "xpu") -> "XpuSpectralCodec":
        """Build the codec from the LMCACHE_MP_KVWEAVE_SSM_SVD_* settings (weights: 'none' | 'diag'); an empty
        ``weights_path`` for 'diag' selects the table bundled with the package (error if there is none)."""
        if weights == "none":
            w = Weights.none()
        elif weights == "diag":
            weights_path = weights_path or default_table_path()
            w = Weights.load(weights_path)
            if w.kind != DIAG:
                raise ValueError(f"{weights_path} holds a different weights kind than SSM_SVD_WEIGHTS={weights}")
        else:
            raise ValueError(f"SSM_SVD_WEIGHTS={weights!r} is not one of none/diag")
        return cls(SpectralConfig(budget_bits=budget_bits, r_max=r_max), w, eps_abs=eps_abs, max_sweeps=max_sweeps,
                   device=device)
