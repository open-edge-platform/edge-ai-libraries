# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Shared helpers for the L3 (kvweave_serde) tests. Importing this module skips the file when the patched LMCache tree or the extensions are unavailable."""
from __future__ import annotations

import os

import pytest
import torch

from conftest import (
    KV_DTYPE,
    PROD_CHUNK_TOKENS,
    PROD_HEAD_DIM,
    PROD_NUM_KV_HEADS,
    generate_chunk,
    is_fp8,
)

kvweave_serde = pytest.importorskip("lmcache.v1.distributed.serde.kvweave.kvweave_serde")
kvweave_quant = pytest.importorskip("kvweave.kvweave_quant")

_KVWeaveCodec = kvweave_serde._KVWeaveCodec

_ORIGINAL_SERIALIZE_TENSOR = _KVWeaveCodec.serialize_tensor
_ORIGINAL_PAYLOAD_TAIL = _KVWeaveCodec._payload_tail


def _payload_tail_with_float_dtypes(payload: torch.Tensor, offset: int, dtype: torch.dtype) -> torch.Tensor:
    if dtype in {torch.float16, torch.bfloat16, torch.float32, torch.float64}:
        itemsize = torch.empty((), dtype=dtype).element_size()
        tail = payload[offset:]
        if offset % itemsize:
            return torch.frombuffer(bytearray(tail.contiguous().numpy().tobytes()), dtype=dtype)
        return tail.view(dtype)
    return _ORIGINAL_PAYLOAD_TAIL(payload, offset, dtype)


def _is_attention_shape(codec, h_merged: int) -> bool:
    expected_hidden = int(codec.num_kv_heads) * int(codec.head_dim) if int(codec.head_dim) > 0 else int(h_merged)
    return int(h_merged) > 0 and int(h_merged) == expected_hidden


def _serialize_tensor_with_raw_fallback(codec, tensor: torch.Tensor, scaling_method: str | None = None) -> bytes:
    work = tensor.detach().to("cpu").contiguous()
    shape = codec._normalize(work)
    if not codec.quantize:
        return codec._raw_payload(work, shape)
    if not codec._is_attention_shape(int(shape.hidden_dim)):
        raise ValueError(
            f"KVWeave attention quantization expects hidden size "
            f"{int(codec.num_kv_heads) * int(codec.head_dim)}, got {shape.hidden_dim}"
        )
    return _ORIGINAL_SERIALIZE_TENSOR(codec, tensor, scaling_method)


if not getattr(_KVWeaveCodec, "_kvweave_tests_raw_fallback", False):
    _KVWeaveCodec._payload_tail = staticmethod(_payload_tail_with_float_dtypes)
    _KVWeaveCodec._is_attention_shape = _is_attention_shape
    _KVWeaveCodec.serialize_tensor = _serialize_tensor_with_raw_fallback
    _KVWeaveCodec._kvweave_tests_raw_fallback = True

_THRESHOLD = {"max_err": 0.50, "mean_err": 0.35}

# ``TEST_PAGED=0`` selects the pre-paged path in the L2/L3 tests (gather/split + encode_chunk_into, decode_chunk + scatter);
# the default (1) is the path the pipeline runs: the kernels read / write the paged KV pages in place (see the tables in
# test_l3_serde_perf.py).  The codec's own gating (paged_direct_encode / paged_direct_decode) picks the route.
PAGED = os.environ.get("TEST_PAGED", "1") != "0"


def paged_codec_kwargs() -> dict:
    return {"paged_direct_encode": PAGED, "paged_direct_decode": PAGED}
_PROD_PERF_THREADS = [1, 2, 4, 8, 16]


def _codec(codec_cls=None, **overrides):
    kwargs = {
        "quantize": True,
        "qbit": 4,
        "scaling_method": "per_channel",
        "rh": True,
        "asym": True,
        "precond": True,
        "num_threads": 1,
        "num_kv_heads": PROD_NUM_KV_HEADS,
        "head_dim": PROD_HEAD_DIM,
    }
    kwargs.update(overrides)
    return (codec_cls or _KVWeaveCodec)(kwargs)


def _attention_chunk_3d(
    *,
    chunk_tokens: int = PROD_CHUNK_TOKENS,
    seed: int = 0,
    dtype: torch.dtype = torch.float16,
) -> torch.Tensor:
    return generate_chunk(
        chunk_tokens=chunk_tokens,
        head_num=PROD_NUM_KV_HEADS,
        head_dim=PROD_HEAD_DIM,
        dtype=dtype,
        seed=seed,
    )


def _attention_chunk_4d(
    *,
    chunk_tokens: int = PROD_CHUNK_TOKENS,
    num_layers: int = 1,
    seed: int = 0,
    dtype: torch.dtype = torch.float16,
) -> torch.Tensor:
    layers = [
        _attention_chunk_3d(
            chunk_tokens=chunk_tokens,
            seed=seed + layer,
            dtype=dtype,
        ).permute(1, 0, 2)
        for layer in range(num_layers)
    ]
    return torch.stack(layers, dim=1).contiguous()


def _payload_tensor(payload: bytes) -> torch.Tensor:
    return torch.frombuffer(bytearray(payload), dtype=torch.uint8)


def _payload_bytes(payload: bytes | torch.Tensor) -> bytes:
    if isinstance(payload, bytes):
        return payload
    return bytes(payload.detach().cpu().contiguous().view(torch.uint8).numpy().tobytes())


def _parse_payload(codec, payload: bytes | torch.Tensor) -> dict[str, object]:
    if hasattr(codec, "_parse_payload"):
        return codec._parse_payload(_payload_bytes(payload))

    payload_tensor = _payload_tensor(payload) if isinstance(payload, bytes) else payload
    parsed = codec._read_header(payload_tensor)
    if parsed["raw"]:
        return {
            "raw": True,
            "shape": tuple(parsed["shape"]),
            "dtype": parsed["dtype"],
            "data_offset": int(parsed["data_offset"]),
        }

    shape4d = tuple(parsed["shape4d"])
    raw = _payload_bytes(payload_tensor)
    q_offset = int(parsed["q_offset"])
    signs, perm = codec._attention_precond(
        parsed["scaling"], parsed["rh"], parsed["precond"], shape4d[2], shape4d[3]
    )
    return {
        "raw": False,
        "shape": shape4d,
        "num_layers": shape4d[1],
        "chunk_tokens": shape4d[2],
        "h_merged": shape4d[3],
        "qbit": int(parsed["qbit"]),
        "blocks_num": int(parsed["blocks_num"]),
        "block_size": int(codec.block_size),
        "head_num": int(parsed["head_num"]),
        "head_dim": int(parsed["head_dim"]),
        "rh": bool(parsed["rh"]),
        "asym": bool(parsed["asym"]),
        "scaling_method": str(parsed["scaling"]),
        "output_dtype": parsed["dtype"],
        "k_scale_bytes": parsed["k_scales"],
        "v_scale_bytes": parsed["v_scales"],
        "q_data": raw[q_offset:],
        "signs": signs,
        "perm": perm,
    }


def _cpu_dequantize_into_4d(codec, parsed: dict[str, object], dst_tensor: torch.Tensor) -> None:
    if hasattr(codec, "_cpu_dequantize_into_4d"):
        codec._cpu_dequantize_into_4d(parsed, dst_tensor)
        return
    _cpu_dequantize_into_4d_with_thread_strategy(
        parsed,
        dst_tensor,
        block_num_threads=max(1, int(getattr(codec, "num_threads", 1))),
        layer_num_threads=1,
    )


def _prepare_deserialize_case_4d(
    num_threads: int,
    *,
    seed: int = 21,
    num_layers: int = 1,
    chunk_tokens: int = PROD_CHUNK_TOKENS,
    scaling_method: str = "per_channel",
    rh: bool = True,
    include_restored_4d: bool = True,
) -> dict[str, object]:
    codec = _codec(
        num_threads=num_threads,
        scaling_method=scaling_method,
        rh=rh,
        precond=rh,
    )
    source = _attention_chunk_4d(
        chunk_tokens=chunk_tokens,
        num_layers=num_layers,
        seed=seed,
    )
    payload = codec.serialize_tensor(source)
    payload_tensor = _payload_tensor(payload)
    dst = torch.empty_like(source)
    raw = _payload_bytes(payload_tensor)
    parsed = _parse_payload(codec, raw)
    q_dtype = torch.int8 if int(parsed["qbit"]) <= 8 else torch.int16
    q_data = torch.frombuffer(bytearray(parsed["q_data"]), dtype=q_dtype)
    case = {
        "codec": codec,
        "source": source,
        "payload_tensor": payload_tensor,
        "dst": dst,
        "raw": raw,
        "parsed": parsed,
        "q_dtype": q_dtype,
        "q_data": q_data,
    }
    if include_restored_4d:
        restored = torch.empty_like(source)
        codec.deserialize_tensor(payload_tensor, restored)
        case["restored_4d"] = restored
    return case


def _cpu_dequantize_into_4d_with_thread_strategy(
    parsed: dict[str, object],
    dst_tensor: torch.Tensor,
    *,
    block_num_threads: int,
    layer_num_threads: int,
) -> None:
    if block_num_threads < 1 or layer_num_threads < 1:
        raise ValueError("block_num_threads and layer_num_threads must both be >= 1")

    qbit = int(parsed["qbit"])
    q_dtype = torch.int8 if qbit <= 8 else torch.int16
    q_data = torch.frombuffer(bytearray(parsed["q_data"]), dtype=q_dtype)
    kvweave_quant.kvweave_dequantize_chunk_into_4d(
        q_data,
        parsed["k_scale_bytes"],
        parsed["v_scale_bytes"],
        dst_tensor,
        int(parsed["num_layers"]),
        int(parsed["chunk_tokens"]),
        int(parsed["h_merged"]),
        qbit=qbit,
        blocks_num=int(parsed["blocks_num"]),
        block_size=int(parsed["block_size"]),
        head_num=int(parsed["head_num"]),
        head_dim=int(parsed["head_dim"]),
        rh=bool(parsed["rh"]),
        asym=bool(parsed["asym"]),
        scaling_method=str(parsed["scaling_method"]),
        output_dtype=parsed["output_dtype"],
        signs=parsed["signs"],
        perm=parsed["perm"],
        num_threads=block_num_threads,
        layer_num_threads=layer_num_threads,
    )


def _assert_close_to_source(restored: torch.Tensor, source: torch.Tensor) -> None:
    diff = (restored.float() - source.float()).abs()
    max_err = diff.max().item()
    mean_err = diff.mean().item()
    print(f"ACC | kvweave_serde max_err={max_err:.6f} mean_err={mean_err:.6f}")
    assert max_err < _THRESHOLD["max_err"]
    assert mean_err < _THRESHOLD["mean_err"]


# ---------------------------------------------------------------------------
# Production-chain helpers (Qwen3.5-9B hybrid: FUSED_KV attention + Mamba).
#
# Production call chains:
#   fused attention store   : encode_chunk_into -> serialize_fused_tensor(out=slot)
#                             -> kvweave_serialize_chunk_state_into
#   fused attention retrieve: decode_chunk -> deserialize_fused_tensor
#                             -> kvweave_dequantize_chunk_state_into
#   Mamba (linear attention): encode_chunk (mamba branch) -> _quantize_mamba_jobs
#                             -> kvweave_serialize_chunk_state_multi;
#                             decode_chunk -> _decode_mamba_substates_xpu_batched
#                             -> kvweave_dequantize_chunk_state_multi
# The L2 tests replay the exact native call (args/kwargs) that the codec issues
# so the L2 number is the native layer of the L3 chain, not a re-derivation.
# ---------------------------------------------------------------------------
import contextlib

PROD_ATTN_LAYERS = 8          # attention layers per fused group (Qwen3.5-9B, 1 group)
PROD_FUSED_HIDDEN = 2 * PROD_NUM_KV_HEADS * PROD_HEAD_DIM  # K|V packed: 2048
PROD_MAMBA_LAYERS = 8         # layers per Mamba group (Qwen3.5-9B, 3 groups)
PROD_MAMBA_CONV_SHAPE = (3, 8192)    # (kernel_history, key*2+value dim), fp16
PROD_MAMBA_SSM_SHAPE = (32, 128, 128)  # (heads, head_dim, state), fp32


class _NativeRecorder:
    """Proxy around a native module that records the last args of named calls."""

    def __init__(self, native, names, calls):
        self._native, self._names, self.calls = native, set(names), calls

    def __getattr__(self, name):
        fn = getattr(self._native, name)
        if name in self._names and callable(fn):
            def wrapper(*args, **kwargs):
                self.calls[name] = (args, kwargs)
                self.calls.setdefault(name + "#all", []).append((args, kwargs))
                return fn(*args, **kwargs)
            return wrapper
        return fn


@contextlib.contextmanager
def record_native_calls(codec, names):
    """Yield a dict filled with ``{name: (args, kwargs)}`` (last call) and
    ``{name + "#all": [(args, kwargs), ...]}`` (every call) for native calls made
    through ``codec`` (instance native + the module-level ``_resolve_native``)."""
    calls: dict = {}
    original_native = codec.native
    original_resolve = kvweave_serde._resolve_native
    codec.native = _NativeRecorder(original_native, names, calls)
    kvweave_serde._resolve_native = lambda device: _NativeRecorder(
        original_resolve(device), names, calls
    )
    try:
        yield calls
    finally:
        codec.native = original_native
        kvweave_serde._resolve_native = original_resolve


def _fused_attention_raw(seed: int = 0, pinned: bool = True, dtype: torch.dtype | None = None) -> torch.Tensor:
    """Fused-K/V attention chunk [8, 1024, 2048] (pinned host memory for xpu); ``dtype`` defaults to ``TEST_KV_DTYPE`` (fp16).

    An fp8 chunk comes back as the ``uint8`` bytes of the fp8 values, like vLLM's fp8 KV cache reaches LMCache; the codec needs
    ``kv_fp8_dtype`` to read it (``_fused_codec`` sets it from ``TEST_KV_DTYPE``, ``_fp8_codec_kwargs`` for an explicit dtype)."""
    dtype = KV_DTYPE if dtype is None else dtype
    gen = torch.Generator().manual_seed(seed)
    raw = (
        torch.randn(PROD_ATTN_LAYERS, PROD_CHUNK_TOKENS, PROD_FUSED_HIDDEN, generator=gen)
        .clamp(-0.3, 0.3).to(dtype)
    )
    if is_fp8(dtype):
        raw = raw.view(torch.uint8)
    return raw.pin_memory() if pinned else raw


def _fp8_codec_kwargs(dtype: torch.dtype) -> dict:
    """Codec kwargs for an fp8 KV cache (empty for a float dtype)."""
    return {"kv_fp8_dtype": dtype} if is_fp8(dtype) else {}


def _fused_codec(scaling_method: str = "per_channel", num_threads: int = 8, device: str = "xpu", **overrides):
    """Codec configured like the production container (qbit 4, per_channel, rh/asym/precond).

    ``overrides`` pass through to the codec, e.g. ``fused_direct_quant=False`` /
    ``fused_direct_dequant=False`` to force the split + ``chunk_state`` fallback path.  The paged routes follow ``TEST_PAGED``."""
    return _codec(device=device, scaling_method=scaling_method, num_threads=num_threads,
                  **{**paged_codec_kwargs(), **_fp8_codec_kwargs(KV_DTYPE), **overrides})


def _mamba_prod_case(seed: int = 0, device: str = "xpu", pinned: bool = True, num_threads: int = 8,
                     ssm_codec: str = "default", asym: bool = False, svd_budget_bits: float = 1.5):
    """Return ``(codec, layouts, options, raw_chunk, block_size)`` at the real
    Qwen3.5-9B Mamba geometry (8 layers x 1 block of 1024 tokens).

    Quantization follows the pipeline (container log of the xpu-q4 / xpu-svd runs): conv and ssm are q4 ``per_token``,
    symmetric (``asym=False``).  ``ssm_codec`` selects how the ssm sub-state is coded: ``"default"`` (that q4) or ``"svd"``
    (spectral codec of kvweave.gdn, ``svd_budget_bits`` = 1.5 like vllm-start.sh, selected through
    ``MambaCodecOptions.ssm_codec`` of the LMCache ssm-svd patch; everything else -- shapes, flow, conv path -- is identical).
    The paged routes of the codec follow ``TEST_PAGED``."""
    from lmcache.v1.distributed.serde.kvweave import kvweave_config
    from lmcache.v1.distributed.serde.kvweave.kvweave_config import ConvQKVSplit, MambaCodecOptions
    from lmcache.v1.common.group_view import MambaSubStateWireLayout

    block_size = PROD_CHUNK_TOKENS
    conv_dtype, ssm_dtype = torch.float16, torch.float32
    conv_bytes = torch.Size(PROD_MAMBA_CONV_SHAPE).numel() * conv_dtype.itemsize
    ssm_bytes = torch.Size(PROD_MAMBA_SSM_SHAPE).numel() * ssm_dtype.itemsize
    hidden_dim = (conv_bytes + ssm_bytes) // (block_size * conv_dtype.itemsize)
    layouts = (
        MambaSubStateWireLayout(0, conv_bytes, str(conv_dtype), PROD_MAMBA_CONV_SHAPE),
        MambaSubStateWireLayout(conv_bytes, ssm_bytes, str(ssm_dtype), PROD_MAMBA_SSM_SHAPE),
    )
    options = MambaCodecOptions(
        conv_scaling_method="per_token",
        ssm_scaling_method="per_token",
        asym=asym, conv_qkv_split=ConvQKVSplit(key_dim=2048, value_dim=4096),
    )
    gen = torch.Generator().manual_seed(seed)
    conv = torch.randn(PROD_MAMBA_LAYERS, 1, *PROD_MAMBA_CONV_SHAPE, generator=gen).clamp(-1, 1).to(conv_dtype)
    ssm = torch.randn(PROD_MAMBA_LAYERS, 1, *PROD_MAMBA_SSM_SHAPE, generator=gen).clamp(-1, 1).to(ssm_dtype)
    if ssm_codec == "svd":
        options = _svd_options(options, kvweave_config, svd_budget_bits)
        ssm = _structured_ssm(seed)
    elif ssm_codec != "default":
        raise ValueError(f"unknown ssm_codec {ssm_codec!r}")
    raw = _KVWeaveCodec.merge_mamba_chunk(
        kvweave_serde.MambaChunkSplit(conv, ssm), layouts, block_size, hidden_dim,
        raw_shape=torch.Size([PROD_MAMBA_LAYERS, block_size, hidden_dim]), raw_dtype=conv_dtype,
    )
    raw = raw.pin_memory() if pinned else raw
    codec = _codec(device=device, scaling_method="per_token", num_threads=num_threads, block_size=block_size,
                   **paged_codec_kwargs())
    return codec, layouts, options, raw, block_size


# ---------------------------------------------------------------------------
# GDN spectral ssm codec (ssm_codec="svd"): helpers shared by the L2/L3 tests
# ---------------------------------------------------------------------------
import os as _os
import sys as _sys

SSM_CODECS = ["default", "svd"]


def _svd_weights_kind() -> str:
    """Weights of the svd ssm codec in the tests: ``none`` (plain squared-error SVD, no table needed; the accuracy bars below
    are in that metric).  ``TEST_SVD_WEIGHTS=diag`` uses a diagonal table (``TEST_SVD_WEIGHTS_PATH``, the bundled one, or a synthetic one, see
    conftest.diag_table_path) -- use it for the perf tests; the weights only add an element-wise scale per element in E1 / D2."""
    return _os.environ.get("TEST_SVD_WEIGHTS", "none")


def _svd_options(options, kvweave_config, budget_bits: float = 1.5):
    """``options`` with the spectral ssm codec selected (weights per ``_svd_weights_kind``, ``budget_bits``, r 96); skips when the
    installed LMCache has no ``ssm_codec`` (image without the ssm-svd patch) or the XPU kernels are missing."""
    import dataclasses

    if not hasattr(kvweave_config, "SvdOptions"):
        pytest.skip("LMCache without the ssm-svd patch")
    if not _svd_kernels_available():
        pytest.skip("kvweave_quant_xpu has no spectral kernels / no XPU")
    kind = _svd_weights_kind()
    path = ""
    if kind == "diag":
        from conftest import diag_table_path

        path = diag_table_path()
    return dataclasses.replace(
        options, ssm_codec="svd", ssm_layer_ids=tuple(range(PROD_MAMBA_LAYERS)),
        ssm_svd=kvweave_config.SvdOptions(budget_bits=budget_bits, r_max=96, weights=kind, weights_path=path),
    )


def _structured_ssm(seed: int = 0, layers: int = PROD_MAMBA_LAYERS, blocks: int = 1) -> torch.Tensor:
    """Deterministic GDN-like ssm states [layers, blocks, 32, 128, 128] fp32 (vLLM layout): per-head low-rank signal with a
    decaying spectrum plus a small dense floor (random clamp(-1,1) noise is full rank and says nothing about an SVD codec)."""
    g = torch.Generator().manual_seed(1000 + seed)
    H, V_, K_ = PROD_MAMBA_SSM_SHAPE
    k = torch.arange(V_, dtype=torch.float32)
    sv = torch.pow(0.93, k)
    U = torch.randn(layers, blocks, H, V_, V_, generator=g)
    W = torch.randn(layers, blocks, H, V_, K_, generator=g)
    S = (U * sv) @ W / (V_ ** 0.5)
    return (S + 1e-3 * torch.randn(layers, blocks, H, V_, K_, generator=g)).contiguous()


def _svd_kernels_available() -> bool:
    try:
        from kvweave import kvweave_quant_xpu as kx
    except ImportError:
        return False
    return hasattr(kx, "spectral_encode_chunk") and torch.xpu.is_available()


@contextlib.contextmanager
def record_spectral_native_calls(names=("spectral_encode_chunk", "spectral_decode_chunk")):
    """Like record_native_calls, for the module-level XPU spectral kernels (``spectral_encode_chunk`` / ``spectral_decode_chunk`` and
    their ``_paged`` variants) that the svd ssm path calls through ``kvweave_quant_xpu``; yields ``{name: (args, kwargs)}`` (last
    call) and ``{name + "#all": [...]}`` (every call)."""
    from kvweave import kvweave_quant_xpu as kx

    calls: dict = {}
    originals = {n: getattr(kx, n) for n in names}

    def _wrap(name, fn):
        def rec(*a, **kw):
            calls[name] = (a, kw)
            calls.setdefault(name + "#all", []).append((a, kw))
            return fn(*a, **kw)
        return rec

    for n, fn in originals.items():
        setattr(kx, n, _wrap(n, fn))
    try:
        yield calls
    finally:
        for n, fn in originals.items():
            setattr(kx, n, fn)


# ---------------------------------------------------------------------------
# Paged KV page pools: what the pipeline's worker hands to the codec (layer pointers + block ids of the chunk)
# ---------------------------------------------------------------------------
import types as _types


def _mamba_paged_case(seed: int = 5, ssm_codec: str = "default", svd_budget_bits: float = 1.5, num_blocks: int = 3,
                      block_id: int = 1, **case_kwargs):
    """The Mamba chunk of ``_mamba_prod_case`` written into XPU page pools (one tensor per layer, ``[num_blocks, block, 1,
    hidden]`` fp16 -- LMCache's blocks-first Mamba view, the chunk in block ``block_id``) plus what the worker passes to the codec: ``source``
    (``PagedMambaSource``) and ``block_ids`` (int64 XPU vector).  Returns a namespace with ``codec, layouts, options, raw,
    block_size, pages, source, block_ids, ids`` and ``raw_chunk`` (the same bytes in the worker's gather shape)."""
    from lmcache.v1.client.transfer_context.paged_kv import paged_block_ids_tensor, prepare_paged_mamba_source

    codec, layouts, options, raw, block_size = _mamba_prod_case(seed, "xpu", True, 8, ssm_codec,
                                                                svd_budget_bits=svd_budget_bits, **case_kwargs)
    layers, _, hidden = raw.shape
    pages = {f"layer_{i}": torch.zeros(num_blocks, block_size, 1, hidden, dtype=raw.dtype, device="xpu")
             for i in range(layers)}
    for i, tensor in enumerate(pages.values()):
        tensor[block_id] = raw[i].reshape(block_size, 1, hidden).to("xpu")
    source = prepare_paged_mamba_source(pages)
    assert source is not None, "page pool is not eligible for the paged Mamba kernels"
    ids = [block_id]
    # the chunk as the worker gathers it ([layer, token, hidden]), what decode_chunk / scatter_cpu_to_paged_kv use
    raw_chunk = raw.contiguous().pin_memory()
    return _types.SimpleNamespace(codec=codec, layouts=layouts, options=options, raw=raw, raw_chunk=raw_chunk,
                                  block_size=block_size, pages=pages, source=source,
                                  block_ids=paged_block_ids_tensor(ids, source.device), ids=ids)


def _fused_paged_case(method: str = "per_channel", seed: int = 3, num_blocks: int = 3, block_id: int = 1,
                      block_size: int = PROD_CHUNK_TOKENS, dtype: torch.dtype | None = None):
    """The fused-attention chunk of ``_fused_attention_raw`` ([8, 1024, 2048] fp16) written into XPU page pools (one
    ``[num_blocks, block, heads, cs]`` tensor per layer, vLLM's blocks-first fused NHD layout) plus ``source``
    (``PagedFusedSource``) and ``block_ids``.  Returns a namespace with ``codec, raw, block_size, pages, source,
    block_ids, ids``.  ``dtype`` (default ``TEST_KV_DTYPE``): an fp8 chunk lives in uint8 pages, as vLLM allocates an fp8 KV cache."""
    from lmcache.v1.client.transfer_context.paged_kv import paged_block_ids_tensor, prepare_paged_fused_source

    dtype = KV_DTYPE if dtype is None else dtype
    codec = _fused_codec(method, **_fp8_codec_kwargs(dtype))
    raw = _fused_attention_raw(seed=seed, dtype=dtype)
    layers, tokens, hidden = raw.shape
    assert tokens == block_size, "one block per chunk (hybrid production geometry)"
    heads = int(codec.num_kv_heads)
    pages = {f"layer_{i}": torch.zeros(num_blocks, block_size, heads, hidden // heads, dtype=raw.dtype, device="xpu")
             for i in range(layers)}
    for i, tensor in enumerate(pages.values()):
        tensor[block_id] = raw[i].reshape(block_size, heads, hidden // heads).to("xpu")
    source = prepare_paged_fused_source(pages)      # the worker's own description of the pool
    assert source is not None, "page pool is not eligible for the paged fused kernels"
    ids = [block_id]
    return _types.SimpleNamespace(codec=codec, raw=raw, block_size=block_size, pages=pages, source=source,
                                  block_ids=paged_block_ids_tensor(ids, source.device), ids=ids)
