# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Generate the diagonal output-aware weight table of the spectral ssm codec from a model and a text corpus.

    python -m kvweave.gdn.calibrate --model /models/Qwen3.5-9B --corpus DIR --out qwen3.5-9b_diag_eps0.01.pt

The table (kvweave.gdn.weights, kind ``diag``) holds, per GDN layer and value head, a K-side weight (square root of the
regularised diagonal of the observability Gramian M = sum_t Phi_t^T q_t q_t^T Phi_t of the recurrent state) and a V-side weight
(diagonal of N = E_t[D P Wo_h^T Wo_h P D], the own-head first-order error of the layer output after gated RMSNorm and out_proj).
Both are estimated on continuations of real documents: each document is run to a prefix of P tokens (that fixes the recurrent
state and the activations), then ``cont`` further tokens are run while q / k / g / beta and the gated-RMSNorm operands of every
GDN layer are captured.  Only the diagonals are accumulated.

Corpus: a directory, scanned recursively.  ``*.txt`` / ``*.md``: one document per file; ``*.jsonl``: one document per line
(text under ``--text-key``, default ``text`` then ``context`` then ``content``).  Documents are tokenised with the model's
tokenizer; a document contributes every prefix P with ``P + cont`` tokens available.  Documents are ordered by content hash,
so the result does not depend on file names.  The corpus text never enters the table; only per-document hashes are recorded.

Needs ``transformers`` (and a model whose torch delta-rule path is used, i.e. without the ``fla`` fast path).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from dataclasses import dataclass, field

import torch

from .weights import Weights

GENERATOR = "kvweave.gdn.calibrate/1"
TEXT_KEYS = ("text", "context", "content")
TEXT_SUFFIXES = (".txt", ".md")
CHARS_PER_TOKEN_CAP = 12        # text beyond this many chars per needed token is never tokenised


# ---------------------------------------------------------------------------------------------------------------------
# corpus
# ---------------------------------------------------------------------------------------------------------------------
@dataclass
class Doc:
    sha: str
    ids: torch.Tensor                       # [n] token ids (truncated to what calibration can use)
    prefixes: list[int] = field(default_factory=list)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_corpus(root: str, text_key: str | None = None) -> list[str]:
    """All documents under ``root`` (txt / md files and jsonl lines), unique by content, ordered by content hash."""
    if not os.path.isdir(root):
        raise FileNotFoundError(f"calibration corpus directory not found: {root}")
    keys = (text_key,) if text_key else TEXT_KEYS
    texts: dict[str, str] = {}
    for dirpath, _, files in os.walk(root):
        for name in sorted(files):
            path = os.path.join(dirpath, name)
            low = name.lower()
            if low.endswith(TEXT_SUFFIXES):
                with open(path, encoding="utf-8", errors="replace") as f:
                    items = [f.read()]
            elif low.endswith(".jsonl"):
                items = []
                with open(path, encoding="utf-8") as f:
                    for n, line in enumerate(f, 1):
                        if not line.strip():
                            continue
                        rec = json.loads(line)
                        val = next((rec[k] for k in keys if isinstance(rec.get(k), str)), None)
                        if val is None:
                            raise ValueError(f"{path}:{n}: none of the keys {list(keys)} holds a string "
                                             f"(use --text-key)")
                        items.append(val)
            else:
                continue
            for t in items:
                if t.strip():
                    texts.setdefault(_sha(t), t)
    return [texts[h] for h in sorted(texts)]


def plan_documents(tokenizer, texts: list[str], prefixes, cont: int, pack: bool = False, min_docs: int = 1,
                   max_docs: int | None = None, log=print) -> list[Doc]:
    """Tokenise ``texts`` and decide which prefixes each document supports.  ``pack`` joins consecutive documents that are
    too short for the largest prefix (blank-line separated, in hash order) until they are long enough."""
    prefixes = sorted(set(int(p) for p in prefixes))
    need_max, need_min = prefixes[-1] + cont, prefixes[0] + cont
    cap = need_max * CHARS_PER_TOKEN_CAP

    def tok(text: str) -> torch.Tensor:
        return tokenizer(text[:cap], return_tensors="pt", add_special_tokens=False).input_ids[0][:need_max]

    docs: list[Doc] = []
    buf: list[str] = []
    buf_tokens = 0

    def add(text: str, ids: torch.Tensor):
        usable = [p for p in prefixes if p + cont <= ids.numel()]
        if usable:
            docs.append(Doc(_sha(text), ids.clone(), usable))
            return True
        return False

    skipped = 0
    for text in texts:
        ids = tok(text)
        if ids.numel() >= need_min:
            add(text, ids)
        elif pack:
            buf.append(text)
            buf_tokens += ids.numel()
            if buf_tokens >= need_max:
                joined = "\n\n".join(buf)
                add(joined, tok(joined))
                buf, buf_tokens = [], 0
        else:
            skipped += 1
    if buf:
        joined = "\n\n".join(buf)
        if not add(joined, tok(joined)):
            skipped += len(buf)
    if skipped:
        log(f"calibrate: skipped {skipped} document(s) shorter than {need_min} tokens"
            + ("" if pack else " (use --pack to join short documents)"))
    if max_docs is not None:
        docs = docs[:max_docs]
    if len(docs) < min_docs:
        raise ValueError(f"only {len(docs)} usable document(s), need at least {min_docs} (--min-docs); each needs "
                         f">= {need_min} tokens (smallest prefix {prefixes[0]} + continuation {cont})")
    return docs


# ---------------------------------------------------------------------------------------------------------------------
# the two diagonal statistics (pure tensor functions)
# ---------------------------------------------------------------------------------------------------------------------
def _l2norm(x: torch.Tensor, dim: int = -1, eps: float = 1e-6) -> torch.Tensor:
    return x * torch.rsqrt((x * x).sum(dim=dim, keepdim=True) + eps)


@torch.no_grad()
def gramian_diag(q, k, g, beta) -> torch.Tensor:
    """q, k [1,T,H,K] (as passed to the delta rule, one entry per value head), g, beta [1,T,H] -> diag(M) [H,K] (fp32).
    M = sum_t Phi_t^T q_t q_t^T Phi_t with Phi_t = exp(g_t) (I - beta_t k_t k_t^T) Phi_{t-1}, Phi_0 = I."""
    q = _l2norm(q[0].float().transpose(0, 1)) / q.shape[-1] ** 0.5                  # [H,T,K]
    k = _l2norm(k[0].float().transpose(0, 1))
    g, beta = g[0].float().transpose(0, 1), beta[0].float().transpose(0, 1)         # [H,T]
    H, T, K = q.shape
    phi = torch.eye(K, device=q.device).expand(H, K, K).clone()
    out = torch.zeros(H, K, device=q.device)
    for t in range(T):
        kt = k[:, t]
        phi = phi - beta[:, t, None, None] * kt[:, :, None] * (kt[:, None, :] @ phi)
        phi = phi * g[:, t].exp()[:, None, None]
        w = (phi.transpose(1, 2) @ q[:, t, :, None])[..., 0]                        # Phi^T q  [H,K]
        out += w * w
    return out


@torch.no_grad()
def output_weight_diag(o, z, gamma, wo, eps: float, token_chunk: int = 16) -> torch.Tensor:
    """o, z [T,H,V] (gated RMSNorm input and gate), gamma [V], wo [hidden, H*V], eps -> diag(N) [H,V] (fp32), averaged over T.
    N_h = E_t[D P G_h P D],  G_h = Wo_h^T Wo_h,  D = diag(gamma silu(z_t) / r_t),  P = I - o_t o_t^T / (V r_t^2)."""
    o, z = o.float(), z.float()
    T, H, V = o.shape
    wo = wo.float().reshape(-1, H, V)
    G = torch.einsum("chv,chw->hvw", wo, wo)                                         # [H,V,V]
    r2 = o.pow(2).mean(-1, keepdim=True) + eps
    dg = gamma.float() * torch.nn.functional.silu(z) * r2.rsqrt()                    # [T,H,V]
    eye = torch.eye(V, device=o.device)
    acc = torch.zeros(H, V, device=o.device)
    for t0 in range(0, T, token_chunk):
        sl = slice(t0, t0 + token_chunk)
        a = dg[sl, :, :, None] * (eye - o[sl, :, :, None] * o[sl, :, None, :] / (V * r2[sl, :, :, None]))   # D P  [t,H,V,V]
        acc += (torch.einsum("thvx,hxy->thvy", a, G) * a).sum(-1).sum(0)
    return acc / T


# ---------------------------------------------------------------------------------------------------------------------
# model side: capture hooks for Qwen3.5 (HF transformers)
# ---------------------------------------------------------------------------------------------------------------------
class _Capture:
    """Per forward of the continuation: diag(M) [L,H,K] and diag(N) [L,H,V], layer index = ordinal among the GDN layers."""

    def __init__(self, model, qm):
        types = model.config.get_text_config().layer_types
        self.layers = [i for i, t in enumerate(types) if t == "linear_attention"]
        self.model, self.qm = model, qm
        self.on = False
        self._calls = 0
        self.M: list[torch.Tensor | None] = [None] * len(self.layers)
        self.N: list[torch.Tensor | None] = [None] * len(self.layers)
        self._orig = qm.torch_chunk_gated_delta_rule
        self._hooks = []

    def _wrap(self, orig):
        cap = self

        def wrapper(query, key, value, g, beta, *a, **kw):
            if cap.on:
                ordinal = cap._calls
                cap._calls += 1
                cap.M[ordinal] = gramian_diag(query.detach(), key.detach(), g.detach(), beta.detach()).cpu()
            return orig(query, key, value, g, beta, *a, **kw)

        return wrapper

    def __enter__(self):
        # transformers looks the delta rule up either in the module at call time (newer) or binds it to
        # ``linear_attn.chunk_gated_delta_rule`` when the layer is built (older): patch both
        self.qm.torch_chunk_gated_delta_rule = self._wrap(self._orig)
        self._inst = []
        for ordinal, li in enumerate(self.layers):
            lin = self.model.model.layers[li].linear_attn
            if hasattr(lin, "chunk_gated_delta_rule"):
                self._inst.append((lin, lin.chunk_gated_delta_rule))
                lin.chunk_gated_delta_rule = self._wrap(lin.chunk_gated_delta_rule)
            self._hooks.append(lin.norm.register_forward_pre_hook(self._norm_hook(ordinal, lin), with_kwargs=True))
        return self

    def __exit__(self, *exc):
        self.qm.torch_chunk_gated_delta_rule = self._orig
        for lin, orig in self._inst:
            lin.chunk_gated_delta_rule = orig
        for h in self._hooks:
            h.remove()

    def _norm_hook(self, ordinal, lin):
        def hook(mod, args, kwargs):
            if not self.on:
                return
            x = args[0] if args else kwargs["hidden_states"]
            gate = args[1] if len(args) > 1 else kwargs["gate"]
            T = self._T
            o = x.detach().reshape(T, -1, x.shape[-1])
            z = gate.detach().reshape(T, -1, gate.shape[-1])
            self.N[ordinal] = output_weight_diag(o, z, mod.weight.detach(), lin.out_proj.weight.detach(),
                                                 mod.variance_epsilon).cpu()
        return hook

    def begin(self, T: int):
        self.on, self._calls, self._T = True, 0, T
        self.M = [None] * len(self.layers)
        self.N = [None] * len(self.layers)

    def end(self):
        self.on = False
        if self._calls != len(self.layers) or any(m is None for m in self.M) or any(n is None for n in self.N):
            raise RuntimeError(
                f"captured {self._calls} delta-rule call(s) for {len(self.layers)} GDN layers: the torch delta-rule path "
                "was not used (is the `fla` package installed?) or the transformers model layout changed")
        return torch.stack(self.M), torch.stack(self.N)


@torch.no_grad()
def _run_prefix(model, ids: torch.Tensor, seg: int = 256):
    cache, pos = None, 0
    while pos < ids.shape[1]:
        end = min(pos + seg, ids.shape[1])
        cache = model(input_ids=ids[:, pos:end], past_key_values=cache, use_cache=True).past_key_values
        pos = end
    return cache


def calibrate(model_path: str, docs: list[Doc], cont: int, device: str, eps: float, log=print) -> Weights:
    import transformers
    import transformers.models.qwen3_5.modeling_qwen3_5 as qm
    from transformers import AutoModelForCausalLM

    log(f"calibrate: loading {model_path} on {device}")
    model = AutoModelForCausalLM.from_pretrained(model_path, dtype=torch.bfloat16).to(device).eval()
    acc_m = acc_n = None
    n = 0
    total = sum(len(d.prefixes) for d in docs)
    with _Capture(model, qm) as cap, torch.no_grad():
        for d in docs:
            for p in d.prefixes:
                ids = d.ids[: p + cont].unsqueeze(0).to(device)
                cache = _run_prefix(model, ids[:, :p])
                cap.begin(cont)
                model(input_ids=ids[:, p:p + cont], past_key_values=cache, use_cache=True)
                m, nn_ = cap.end()
                acc_m = m if acc_m is None else acc_m + m
                acc_n = nn_ if acc_n is None else acc_n + nn_
                n += 1
                log(f"calibrate: [{n}/{total}] doc {d.sha[:8]} prefix {p}")
    meta = {"model": os.path.basename(os.path.normpath(model_path)), "generator": GENERATOR, "cont": cont,
            "transformers": transformers.__version__, "n_pairs": n,
            "docs": [{"sha256": d.sha[:16], "n_tokens": int(d.ids.numel()), "prefixes": d.prefixes} for d in docs]}
    return Weights.from_moments(acc_m / n, acc_n / n, "diag", eps, meta=meta)


def save_atomic(w: Weights, path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        w.save(tmp)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _default_device() -> str:
    if hasattr(torch, "xpu") and torch.xpu.is_available():
        return "xpu"
    return "cuda" if torch.cuda.is_available() else "cpu"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True, help="HF model directory (a Qwen3.5 GDN model)")
    ap.add_argument("--corpus", required=True, help="directory with *.txt / *.md / *.jsonl documents")
    ap.add_argument("--out", required=True, help="output table (.pt); written atomically")
    ap.add_argument("--eps", type=float, default=1e-2, help="diagonal regularisation (default 0.01)")
    ap.add_argument("--prefix", type=int, nargs="+", default=[2048, 6144], help="prefix lengths in tokens")
    ap.add_argument("--cont", type=int, default=512, help="continuation length in tokens")
    ap.add_argument("--text-key", default=None, help="jsonl field holding the text (default: text, context, content)")
    ap.add_argument("--pack", action="store_true", help="join consecutive short documents until long enough")
    ap.add_argument("--min-docs", type=int, default=6, help="fail when fewer documents are usable (default 6)")
    ap.add_argument("--max-docs", type=int, default=None, help="use only the first N documents (by content hash)")
    ap.add_argument("--device", default=None, help="torch device (default: xpu, cuda or cpu)")
    ap.add_argument("--dry-run", action="store_true", help="print the document / prefix plan and stop (no model load)")
    a = ap.parse_args(argv)

    from transformers import AutoTokenizer
    texts = read_corpus(a.corpus, a.text_key)
    docs = plan_documents(AutoTokenizer.from_pretrained(a.model), texts, a.prefix, a.cont, a.pack, a.min_docs, a.max_docs)
    pairs = sum(len(d.prefixes) for d in docs)
    print(f"calibrate: {len(texts)} document(s) read, {len(docs)} usable, {pairs} (document, prefix) runs")
    for d in docs:
        print(f"  {d.sha[:8]}  {d.ids.numel():6d} tokens  prefixes {d.prefixes}")
    if a.dry_run:
        return 0
    w = calibrate(a.model, docs, a.cont, a.device or _default_device(), a.eps)
    save_atomic(w, a.out)
    print(f"calibrate: wrote {a.out}  fingerprint {w.fingerprint.hex()}  layers {tuple(w.wk.shape)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
