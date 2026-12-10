# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""L2 (native layer) performance benchmarks for the production KVWeave chains.

Covers the production fused-K/V attention and Mamba chains. Each test replays the
native call the LMCache codec issues (``serde_helpers.record_native_calls``), so the
L2 number is the native layer of the matching L3 test in test_l3_serde_perf.py.
CPU tests sweep ``num_threads``; XPU tests have no thread axis.

XPU, ``TEST_PAGED=1`` (default, the pipeline path): the paged natives -- ``kvweave_serialize_fused_paged_direct``,
``kvweave_serialize_mamba_state_paged`` (conv q/k/v + q4 ssm) / ``spectral_encode_chunk_paged`` (svd ssm),
``kvweave_dequantize_mamba_state_paged`` / ``spectral_decode_chunk_paged`` -- and, for the attention retrieve of a hybrid model,
the dense ``kvweave_dequantize_chunk_state_into``.  ``TEST_PAGED=0``: the natives of the path before the paged kernels (old stage
names).  Each test runs in exactly one mode, except the attention dense dequantize which runs in both.
"""
from __future__ import annotations

import contextlib

import pytest
import torch

from kvweave import kvweave_quant
from conftest import (
    bench,
    print_bench_result,
    requires_xpu,
)
from serde_helpers import PAGED

try:
    from kvweave import kvweave_quant_xpu
except ImportError:
    kvweave_quant_xpu = None


_PROD_PERF_THREADS = [1, 2, 4, 8, 16]


_PROD_ATTN_SCALING = ["per_channel", "per_token"]      # CPU tests and the pre-paged group
_ATTN_METHODS = ["per_channel"] if PAGED else _PROD_ATTN_SCALING   # pipeline default: q4 per_channel


def _require_paged():
    if not PAGED:
        pytest.skip("pipeline (paged) path; TEST_PAGED=0 selects the pre-paged tests")


def _require_prepaged():
    if PAGED:
        pytest.skip("pre-paged path; run with TEST_PAGED=0")


def _fused_chain_native_calls(method):
    """Run the production fused-attention store+retrieve once through the codec
    and return ``(codec, raw, slot, payload_len, calls)`` where ``calls`` holds the
    exact args/kwargs of the native calls of the production path: ``kvweave_serialize_fused_chunk_direct`` (store) and
    ``kvweave_dequantize_chunk_state_into`` (retrieve; the direct dequant is CPU-only, see supports_fused_direct_dequant)."""
    S = pytest.importorskip("serde_helpers")
    if kvweave_quant_xpu is None or not torch.xpu.is_available():
        pytest.skip("XPU is not available")
    from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout

    # Pre-paged production path: the store is the fused direct kernel (the default), the retrieve the split + chunk_state path
    # (the direct dequantize is CPU-only).  An earlier version also forced fused_direct_quant=False and so never reached
    # kvweave_serialize_fused_chunk_direct, failing its own assertion below.
    codec = S._fused_codec(method, fused_direct_dequant=False)
    raw = S._fused_attention_raw(seed=3)
    slot = torch.zeros(raw.numel() * raw.element_size(), dtype=torch.uint8)
    out = torch.empty_like(raw).pin_memory()
    layout = AttentionPlaneLayout.FUSED_KV
    names = ["kvweave_serialize_fused_chunk_direct", "kvweave_dequantize_chunk_state_into"]
    with S.record_native_calls(codec, names) as calls:
        written = codec.encode_chunk_into("attention", None, 64, None, raw, slot, layout)
        codec.decode_chunk("attention", None, 64, raw.shape, raw.dtype, slot[:written].clone(), layout, out)
    assert set(names) <= set(calls), f"production path did not use {names}: {list(calls)}"
    return codec, raw, slot, written, calls


def _fused_paged_native_calls(method):
    """Run the pipeline attention store (paged) and the paged + dense retrieve once through the codec and return
    ``(raw, calls)`` with the exact native args of ``kvweave_serialize_fused_paged_direct``,
    ``kvweave_dequantize_fused_paged_direct`` and ``kvweave_dequantize_chunk_state_into`` (the dense retrieve of a hybrid model)."""
    S = pytest.importorskip("serde_helpers")
    if kvweave_quant_xpu is None or not torch.xpu.is_available():
        pytest.skip("XPU is not available")
    from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout

    c = S._fused_paged_case(method)
    names = ["kvweave_serialize_fused_paged_direct", "kvweave_dequantize_fused_paged_direct",
             "kvweave_dequantize_chunk_state_into"]
    slot = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
    out = torch.empty_like(c.raw).pin_memory()
    layout = AttentionPlaneLayout.FUSED_KV
    s = c.source
    with S.record_native_calls(c.codec, names) as calls:
        written = c.codec.serialize_fused_paged(s.layer_ptrs, c.block_ids, s.block_size, s.block_stride_elems,
                                                s.num_blocks, s.dtype, s.hidden, slot)
        c.codec.deserialize_fused_paged(slot[:written].clone(), s.layer_ptrs, c.block_ids, s.block_size,
                                        s.block_stride_elems, s.num_blocks, 0, s.dtype, s.hidden)
        dense = slot.clone()
        w = c.codec.encode_chunk_into("attention", None, 64, None, c.raw, dense, layout)
        c.codec.decode_chunk("attention", None, 64, c.raw.shape, c.raw.dtype, dense[:w].clone(), layout, out)
    assert set(names) <= set(calls), f"pipeline path did not use {names}: {list(calls)}"
    return c.raw, calls


@requires_xpu
@pytest.mark.perf
class TestL2ProductionFusedChainXpu:
    """Native layer of the production fused-attention chain (see test_l3_serde_perf.py for the chains).

    Replays the native calls for a [8, 1024, 2048] fused chunk (per-head scales). Store is the
    fused direct kernel (reads the fused layout, no head split); retrieve is ``kvweave_dequantize_chunk_state_into``
    (num_layers = 8*head_num). The bytes-returning / new-tensor variants are references.
    """

    @pytest.mark.parametrize("method", _ATTN_METHODS)
    def test_serialize_fused_paged_xpu(self, method, perf_collector):
        """Pipeline store of the attention group: fused K|V read straight from the pages."""
        _require_paged()
        raw, calls = _fused_paged_native_calls(method)
        args, kwargs = calls["kvweave_serialize_fused_paged_direct"]
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            kvweave_quant_xpu.kvweave_serialize_fused_paged_direct(*args, **kwargs)

        result = bench(_fn, warmup=5, iters=1000, data_bytes=data_bytes,
                       stage=f"l2_state_serialize_fused_paged_{method}_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("method", _ATTN_METHODS)
    def test_dequantize_fused_paged_xpu(self, method, perf_collector):
        """Reference (dense models without null-chunk masks): payload dequantized straight into the pages."""
        _require_paged()
        raw, calls = _fused_paged_native_calls(method)
        args, kwargs = calls["kvweave_dequantize_fused_paged_direct"]
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            kvweave_quant_xpu.kvweave_dequantize_fused_paged_direct(*args, **kwargs)
            torch.xpu.synchronize()

        result = bench(_fn, warmup=5, iters=1000, data_bytes=data_bytes,
                       stage=f"l2_state_dequantize_fused_paged_{method}_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("method", _PROD_ATTN_SCALING)
    def test_serialize_fused_direct_xpu(self, method, perf_collector):
        _require_prepaged()
        _, raw, slot, _, calls = _fused_chain_native_calls(method)
        args, kwargs = calls["kvweave_serialize_fused_chunk_direct"]
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            kvweave_quant_xpu.kvweave_serialize_fused_chunk_direct(*args, **kwargs)

        result = bench(_fn, warmup=5, iters=1000, data_bytes=data_bytes,
                       stage=f"l2_state_serialize_fused_direct_{method}_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("method", _PROD_ATTN_SCALING)
    def test_serialize_chunk_state_into_split_xpu(self, method, perf_collector):
        """Reference: the store native of the path before the fused direct kernel (``kvweave_serialize_chunk_state_into`` on a
        head-split input, 64 per-head layers) -- the call docs/algorithm.md 9.5.4 records."""
        _require_prepaged()
        S = pytest.importorskip("serde_helpers")
        if kvweave_quant_xpu is None or not torch.xpu.is_available():
            pytest.skip("XPU is not available")
        from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout

        codec = S._fused_codec(method, fused_direct_quant=False, fused_direct_dequant=False)
        raw = S._fused_attention_raw(seed=3)
        slot = torch.zeros(raw.numel() * raw.element_size(), dtype=torch.uint8)
        with S.record_native_calls(codec, ["kvweave_serialize_chunk_state_into"]) as calls:
            codec.encode_chunk_into("attention", None, 64, None, raw, slot, AttentionPlaneLayout.FUSED_KV)
        args, kwargs = calls["kvweave_serialize_chunk_state_into"]
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            kvweave_quant_xpu.kvweave_serialize_chunk_state_into(*args, **kwargs)

        result = bench(_fn, warmup=5, iters=1000, data_bytes=data_bytes,
                       stage=f"l2_state_serialize_chunk_state_into_split_{method}_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("method", _PROD_ATTN_SCALING)
    def test_serialize_fused_direct_bytes_xpu(self, method, perf_collector):
        _require_prepaged()
        _, raw, _, _, calls = _fused_chain_native_calls(method)
        args, kwargs = calls["kvweave_serialize_fused_chunk_direct"]
        kwargs = {k: v for k, v in kwargs.items() if k != "out"}  # drop out: bytes-returning variant
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            kvweave_quant_xpu.kvweave_serialize_fused_chunk_direct(*args, **kwargs)

        result = bench(_fn, warmup=5, iters=1000, data_bytes=data_bytes,
                       stage=f"l2_state_serialize_fused_direct_bytes_{method}_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("method", _ATTN_METHODS)
    def test_dequantize_chunk_state_into_fused_xpu(self, method, perf_collector):
        """Dense attention retrieve (the hybrid pipeline, both modes): payload dequantized into the pinned host chunk."""
        if PAGED:
            raw, calls = _fused_paged_native_calls(method)
        else:
            _, raw, _, _, calls = _fused_chain_native_calls(method)
        args, kwargs = calls["kvweave_dequantize_chunk_state_into"]
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            kvweave_quant_xpu.kvweave_dequantize_chunk_state_into(*args, **kwargs)

        result = bench(_fn, warmup=5, iters=1000, data_bytes=data_bytes,
                       stage=f"l2_state_dequantize_into_fused_{method}_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("method", _PROD_ATTN_SCALING)
    def test_dequantize_chunk_state_fused_xpu(self, method, perf_collector):
        _require_prepaged()
        _, raw, _, _, calls = _fused_chain_native_calls(method)
        args, kwargs = calls["kvweave_dequantize_chunk_state_into"]
        q, scales, _dst, num_layers, tokens, native_hidden = args
        kwargs = {k: v for k, v in kwargs.items() if k != "merge_head_num"}
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            kvweave_quant_xpu.kvweave_dequantize_chunk_state(
                q, scales, num_layers, tokens, native_hidden, **kwargs)

        result = bench(_fn, warmup=5, iters=1000, data_bytes=data_bytes,
                       stage=f"l2_state_dequantize_new_tensor_fused_{method}_xpu")
        print_bench_result(result)
        perf_collector.append(result)


@requires_xpu
@pytest.mark.perf
class TestL2ProductionMambaChainXpu:
    """Native layer of the production Mamba (linear attention) chain.

    Chain: encode_chunk (mamba branch) -> _quantize_mamba_jobs ->
    kvweave_serialize_chunk_state_multi (conv q/k/v, fp16 batch) +
    kvweave_serialize_chunk_state (ssm, fp32 singleton); retrieve mirrors it with
    kvweave_dequantize_chunk_state_multi / kvweave_dequantize_chunk_state.
    Geometry: Qwen3.5-9B, 8 layers x 1 block of 1024 tokens, conv (3, 8192)
    fp16 + ssm (32, 128, 128) fp32, per_token, no RH (Mamba state is not rotated), qbit 4.
    """

    @staticmethod
    def _calls(ssm_codec="default"):
        S = pytest.importorskip("serde_helpers")
        if kvweave_quant_xpu is None or not torch.xpu.is_available():
            pytest.skip("XPU is not available")
        if ssm_codec == "svd" and not S._svd_kernels_available():
            pytest.skip("XPU spectral kernels are not available")
        codec, layouts, options, raw, block_size = S._mamba_prod_case(seed=5, ssm_codec=ssm_codec)
        slot = torch.zeros(raw.numel() * raw.element_size(), dtype=torch.uint8)
        out = torch.empty_like(raw).pin_memory()
        # the ssm native calls are what differs between ssm codecs; conv q/k/v batch calls are shared
        names = {
            "default": ["kvweave_serialize_chunk_state_multi", "kvweave_serialize_chunk_state",
                   "kvweave_dequantize_chunk_state_multi", "kvweave_dequantize_chunk_state"],
            # svd: conv q/k/v stays on the production batched native calls; the ssm part is
            # kvweave_quant_xpu.spectral_encode_chunk / spectral_decode_chunk
            "svd": ["kvweave_serialize_chunk_state_multi", "kvweave_dequantize_chunk_state_multi"],
        }[ssm_codec]
        spectral: dict = {}
        with contextlib.ExitStack() as stack:
            calls = stack.enter_context(S.record_native_calls(codec, names))
            if ssm_codec == "svd":
                spectral = stack.enter_context(S.record_spectral_native_calls())
            written = codec.encode_chunk_into("mamba", layouts, block_size, options, raw, slot)
            codec.decode_chunk("mamba", layouts, block_size, raw.shape, raw.dtype,
                               slot[:written].clone(), None, out)
        calls.update(spectral)
        return raw, calls

    @staticmethod
    def _paged_calls(ssm_codec="default"):
        """Pipeline Mamba store + retrieve once through the codec (paged); the natives of one chunk: conv q/k/v and (q4) ssm
        ``kvweave_*_mamba_state_paged`` -- 4 calls each -- or, for svd, 3 conv calls + ``spectral_{encode,decode}_chunk_paged``."""
        S = pytest.importorskip("serde_helpers")
        if kvweave_quant_xpu is None or not torch.xpu.is_available():
            pytest.skip("XPU is not available")
        if ssm_codec == "svd" and not S._svd_kernels_available():
            pytest.skip("XPU spectral kernels are not available")
        c = S._mamba_paged_case(seed=5, ssm_codec=ssm_codec)
        names = ["kvweave_serialize_mamba_state_paged", "kvweave_dequantize_mamba_state_paged"]
        slot = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
        spectral: dict = {}
        sp = c.source
        with contextlib.ExitStack() as stack:
            calls = stack.enter_context(S.record_native_calls(c.codec, names))
            if ssm_codec == "svd":
                spectral = stack.enter_context(S.record_spectral_native_calls(
                    ("spectral_encode_chunk_paged", "spectral_decode_chunk_paged")))
            written = c.codec.serialize_mamba_paged_into(sp.layer_ptrs, c.block_ids, sp.num_blocks, sp.page_stride_bytes,
                                                         c.layouts, c.options, slot)
            c.codec.deserialize_mamba_paged(slot[:written].clone(), sp.layer_ptrs, c.block_ids, sp.num_blocks,
                                            sp.page_stride_bytes, c.layouts, 0)
        calls.update(spectral)
        expect = {"default": 4, "svd": 3}[ssm_codec]
        assert len(calls["kvweave_serialize_mamba_state_paged#all"]) == expect, list(calls)
        assert len(calls["kvweave_dequantize_mamba_state_paged#all"]) == expect, list(calls)
        if ssm_codec == "svd":
            assert {"spectral_encode_chunk_paged", "spectral_decode_chunk_paged"} <= set(calls), list(calls)
            # first (real) encode payload, to check later that the store replay sees the same data
            calls["_encode_payload"] = calls["spectral_encode_chunk_paged"][0][-1].clone()
        return c, calls

    @staticmethod
    def _restore_pages(c):
        """The retrieve in ``_paged_calls`` overwrote the pages with the *decoded* chunk; write the original back so a store
        replay encodes the real data (Jacobi's cost depends on the data: the low-rank reconstruction converges in about half the
        time, which made the svd store look like 5.8 ms instead of 10.9 ms)."""
        hidden = c.raw.shape[-1]
        for i, tensor in enumerate(c.pages.values()):
            tensor[c.ids[0]] = c.raw[i].reshape(c.block_size, 1, hidden).to("xpu")
        torch.xpu.synchronize()

    @pytest.mark.parametrize("ssm_codec", ["default", "svd"])
    def test_store_mamba_paged_xpu(self, perf_collector, ssm_codec):
        """Pipeline store of a Mamba group: the paged conv (+ q4 ssm) calls, plus the paged spectral encode for svd."""
        _require_paged()
        c, calls = self._paged_calls(ssm_codec)      # keep c: it owns the page pools the recorded pointers refer to
        raw = c.raw
        self._restore_pages(c)
        replay = list(calls["kvweave_serialize_mamba_state_paged#all"])
        fns = [(kvweave_quant_xpu.kvweave_serialize_mamba_state_paged, a, k) for a, k in replay]
        if ssm_codec == "svd":
            a, k = calls["spectral_encode_chunk_paged"]
            fns.append((kvweave_quant_xpu.spectral_encode_chunk_paged, a, k))
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            for fn, a, k in fns:
                fn(*a, **k)

        if ssm_codec == "svd":    # the replay must encode the same data as the first call
            _fn()
            assert torch.equal(calls["spectral_encode_chunk_paged"][0][-1], calls["_encode_payload"])
        result = bench(_fn, warmup=5, iters=200 if ssm_codec == "default" else 50, data_bytes=data_bytes,
                       stage="l2_state_store_mamba_paged_xpu" + ("" if ssm_codec == "default" else "_svd"))
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("ssm_codec", ["default", "svd"])
    def test_retrieve_mamba_paged_xpu(self, perf_collector, ssm_codec):
        """Pipeline retrieve of a Mamba group: the paged conv (+ q4 ssm) dequantize calls, plus the paged spectral decode."""
        _require_paged()
        c, calls = self._paged_calls(ssm_codec)      # keep c: it owns the page pools the recorded pointers refer to
        raw = c.raw
        fns = [(kvweave_quant_xpu.kvweave_dequantize_mamba_state_paged, a, k)
               for a, k in calls["kvweave_dequantize_mamba_state_paged#all"]]
        if ssm_codec == "svd":
            a, k = calls["spectral_decode_chunk_paged"]
            fns.append((kvweave_quant_xpu.spectral_decode_chunk_paged, a, k))
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            for fn, a, k in fns:
                fn(*a, **k)
            torch.xpu.synchronize()

        result = bench(_fn, warmup=5, iters=200, data_bytes=data_bytes,
                       stage="l2_state_retrieve_mamba_paged_xpu" + ("" if ssm_codec == "default" else "_svd"))
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("ssm_codec", ["default", "svd"])
    def test_serialize_chunk_state_mamba_xpu(self, perf_collector, ssm_codec):
        _require_prepaged()
        raw, calls = self._calls(ssm_codec)
        multi = calls["kvweave_serialize_chunk_state_multi"]
        single = calls["kvweave_serialize_chunk_state"] if ssm_codec == "default" else calls["spectral_encode_chunk"]
        ssm_fn = (kvweave_quant_xpu.kvweave_serialize_chunk_state if ssm_codec == "default"
                  else kvweave_quant_xpu.spectral_encode_chunk)
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            kvweave_quant_xpu.kvweave_serialize_chunk_state_multi(*multi[0], **multi[1])
            ssm_fn(*single[0], **single[1])

        result = bench(_fn, warmup=5, iters=200 if ssm_codec == "default" else 50, data_bytes=data_bytes,
                       stage="l2_state_serialize_mamba_multi_plus_ssm_xpu" + ("" if ssm_codec == "default" else "_svd"))
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("ssm_codec", ["default", "svd"])
    def test_dequantize_chunk_state_mamba_xpu(self, perf_collector, ssm_codec):
        _require_prepaged()
        raw, calls = self._calls(ssm_codec)
        conv_fn, conv = kvweave_quant_xpu.kvweave_dequantize_chunk_state_multi, calls["kvweave_dequantize_chunk_state_multi"]
        if ssm_codec == "default":
            ssm_fn, single = kvweave_quant_xpu.kvweave_dequantize_chunk_state, calls["kvweave_dequantize_chunk_state"]
        else:
            ssm_fn, single = kvweave_quant_xpu.spectral_decode_chunk, calls["spectral_decode_chunk"]
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            conv_fn(*conv[0], **conv[1])
            ssm_fn(*single[0], **single[1])

        result = bench(_fn, warmup=5, iters=200, data_bytes=data_bytes,
                       stage="l2_state_dequantize_mamba_multi_plus_ssm_xpu" + ("" if ssm_codec == "default" else "_svd"))
        print_bench_result(result)
        perf_collector.append(result)


# ---------------------------------------------------------------------------
# CPU (default production device): fused attention + Mamba, thread sweep
# ---------------------------------------------------------------------------
_THREAD_IDS = ["t1", "t2", "t4", "t8", "t16"]


_CPU_DIRECT_NAMES = ["kvweave_serialize_fused_chunk_direct", "kvweave_dequantize_fused_chunk_direct"]


def _fused_chain_native_calls_cpu(method):
    """Run the CPU fused-attention store+retrieve once through the codec and return
    ``(raw, calls)`` with the exact native ``kvweave_*_fused_chunk_direct`` call args."""
    S = pytest.importorskip("serde_helpers")
    from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout

    codec = S._fused_codec(method, device="cpu")
    raw = S._fused_attention_raw(seed=3, pinned=False)
    slot = torch.zeros(raw.numel() * raw.element_size(), dtype=torch.uint8)
    out = torch.empty_like(raw)
    layout = AttentionPlaneLayout.FUSED_KV
    with S.record_native_calls(codec, _CPU_DIRECT_NAMES) as calls:
        written = codec.encode_chunk_into("attention", None, 64, None, raw, slot, layout)
        codec.decode_chunk("attention", None, 64, raw.shape, raw.dtype, slot[:written].clone(), layout, out)
    assert set(_CPU_DIRECT_NAMES) <= set(calls), f"CPU path did not use {_CPU_DIRECT_NAMES}: {list(calls)}"
    return raw, calls


@pytest.mark.perf
class TestL2ProductionFusedDirectCpu:
    """CPU native layer of the production fused-attention chain ([8, 1024, 2048]).

    store    : kvweave_serialize_fused_chunk_direct   (reads the fused layout directly)
    retrieve : kvweave_dequantize_fused_chunk_direct  (writes the fused layout directly)
    """

    @pytest.mark.parametrize("num_threads", _PROD_PERF_THREADS, ids=_THREAD_IDS)
    @pytest.mark.parametrize("method", _PROD_ATTN_SCALING)
    def test_serialize_fused_direct_cpu(self, method, num_threads, perf_collector):
        raw, calls = _fused_chain_native_calls_cpu(method)
        args, kwargs = calls["kvweave_serialize_fused_chunk_direct"]
        kwargs = dict(kwargs, num_threads=num_threads)
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            kvweave_quant.kvweave_serialize_fused_chunk_direct(*args, **kwargs)

        result = bench(_fn, warmup=5, iters=200, data_bytes=data_bytes,
                       stage=f"l2_serialize_fused_direct_{method}_cpu_t{num_threads}")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("num_threads", _PROD_PERF_THREADS, ids=_THREAD_IDS)
    @pytest.mark.parametrize("method", _PROD_ATTN_SCALING)
    def test_dequantize_fused_direct_cpu(self, method, num_threads, perf_collector):
        raw, calls = _fused_chain_native_calls_cpu(method)
        args, kwargs = calls["kvweave_dequantize_fused_chunk_direct"]
        kwargs = dict(kwargs, num_threads=num_threads)
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            kvweave_quant.kvweave_dequantize_fused_chunk_direct(*args, **kwargs)

        result = bench(_fn, warmup=5, iters=200, data_bytes=data_bytes,
                       stage=f"l2_dequantize_fused_direct_{method}_cpu_t{num_threads}")
        print_bench_result(result)
        perf_collector.append(result)


@pytest.mark.perf
class TestL2ProductionMambaChainCpu:
    """CPU native layer of the Mamba chain: each of the 4 substates (conv q/k/v, ssm) is one
    ``kvweave_*_mamba_page_substate_direct`` call (reads / writes the vLLM page layout directly). The
    recorded calls are replayed with ``num_threads`` overridden (thread sweep)."""

    @staticmethod
    def _calls():
        S = pytest.importorskip("serde_helpers")
        codec, layouts, options, raw, block_size = S._mamba_prod_case(seed=5, device="cpu", pinned=False)
        slot = torch.zeros(raw.numel() * raw.element_size(), dtype=torch.uint8)
        out = torch.empty_like(raw)
        names = ["kvweave_serialize_mamba_page_substate_direct", "kvweave_dequantize_mamba_page_substate_direct"]
        with S.record_native_calls(codec, names) as calls:
            written = codec.encode_chunk_into("mamba", layouts, block_size, options, raw, slot)
            codec.decode_chunk("mamba", layouts, block_size, raw.shape, raw.dtype,
                               slot[:written].clone(), None, out)
        assert all(len(calls[n + "#all"]) == 4 for n in names), "expected 4 substate calls"
        return raw, calls

    @pytest.mark.parametrize("num_threads", _PROD_PERF_THREADS, ids=_THREAD_IDS)
    def test_serialize_chunk_state_mamba_cpu(self, num_threads, perf_collector):
        raw, calls = self._calls()
        batch = calls["kvweave_serialize_mamba_page_substate_direct#all"]
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            for args, kwargs in batch:
                kvweave_quant.kvweave_serialize_mamba_page_substate_direct(*args, **dict(kwargs, num_threads=num_threads))

        result = bench(_fn, warmup=3, iters=100, data_bytes=data_bytes,
                       stage=f"l2_state_serialize_mamba_4substates_cpu_t{num_threads}")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("num_threads", _PROD_PERF_THREADS, ids=_THREAD_IDS)
    def test_dequantize_chunk_state_mamba_cpu(self, num_threads, perf_collector):
        raw, calls = self._calls()
        batch = calls["kvweave_dequantize_mamba_page_substate_direct#all"]
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            for args, kwargs in batch:
                kvweave_quant.kvweave_dequantize_mamba_page_substate_direct(*args, **dict(kwargs, num_threads=num_threads))

        result = bench(_fn, warmup=3, iters=100, data_bytes=data_bytes,
                       stage=f"l2_state_dequantize_mamba_4substates_cpu_t{num_threads}")
        print_bench_result(result)
        perf_collector.append(result)
