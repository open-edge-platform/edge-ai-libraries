# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""L3 (codec layer) performance benchmarks for the production KVWeave LMCache codec.

Production fused-K/V attention and Mamba chains through ``_KVWeaveCodec`` on CPU
(default, swept over ``num_threads``) and XPU. Shared helpers come from
serde_helpers.py (importing it also skips this file when kvweave_serde is unavailable).
"""
from __future__ import annotations

import pytest
import torch

from conftest import (
    PROD_CHUNK_TOKENS,
    bench,
    print_bench_result,
)
from serde_helpers import _PROD_PERF_THREADS, PAGED, SSM_CODECS, _svd_kernels_available

_PROD_ATTN_SCALING = ["per_channel", "per_token"]      # CPU tests and the pre-paged group
_ATTN_METHODS = ["per_channel"] if PAGED else _PROD_ATTN_SCALING   # pipeline default: q4 per_channel (xpu-q4 / xpu-svd logs)


def _require_paged():
    if not PAGED:
        pytest.skip("pipeline (paged) path; TEST_PAGED=0 selects the pre-paged tests")


def _require_prepaged():
    if PAGED:
        pytest.skip("pre-paged path; run with TEST_PAGED=0")


def _svd_suffix(ssm_codec):
    return "" if ssm_codec == "default" else "_" + ssm_codec


@pytest.mark.perf
class TestL3ProductionChainXpu:
    """Production chains through the patched LMCache codec on XPU (Qwen3.5-9B hybrid geometry).

    What the pipeline runs per chunk (``TEST_PAGED=1``, default) -- the functions the LMCache worker calls:

      store    Mamba     serialize_mamba_paged_into   (conv q/k/v + ssm q4, or the spectral svd ssm, read from the pages)
               attention serialize_fused_paged        (fused K|V read from the pages)
      retrieve Mamba     deserialize_mamba_paged      (written straight into the pages)
               attention decode_chunk -> scatter_cpu_to_paged_kv   (hybrid models: the null-chunk mask routes the full-attention
                         group dense, the in-place fused kernel is slower)
                         deserialize_fused_paged       (reference: what a dense model without masks does)

    ``TEST_PAGED=0`` runs the path before the paged kernels instead (the old stage names): gather/split + ``encode_chunk_into``
    (the encode tests pass a pre-split like the production scratch), ``decode_chunk`` (+ ``scatter_cpu_to_paged_kv`` for the
    ``..._gather_scatter`` stages), and the stages of that path (``serialize_fused_tensor_into``, ``split_*``, ...).
    Each test runs in exactly one of the two modes; the attention scatter retrieve runs in both.  Quantization follows the
    pipeline (conv/ssm q4 per_token no-RH symmetric; attention q4 per_channel rh/asym/precond; svd 1.5 bit r96), num_threads=8.
    Use ``TEST_SVD_WEIGHTS=diag`` for the svd numbers.  L2 counterparts: test_l2_fused_perf.py.
    """

    @staticmethod
    def _require_xpu():
        pytest.importorskip("kvweave.kvweave_quant_xpu")
        if not torch.xpu.is_available():
            pytest.skip("XPU is not available")

    @staticmethod
    def _require_svd(ssm_codec):
        if ssm_codec == "svd" and not _svd_kernels_available():
            pytest.skip("XPU spectral kernels are not available")

    # ---------------- cases -----------------------------------------------------------------------------------------
    @staticmethod
    def _fused_case(method):
        from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout
        from serde_helpers import _fused_attention_raw, _fused_codec

        codec = _fused_codec(method)
        raw = _fused_attention_raw(seed=3)
        slot = torch.zeros(raw.numel() * raw.element_size(), dtype=torch.uint8)
        layout = AttentionPlaneLayout.FUSED_KV
        written = codec.encode_chunk_into("attention", None, 64, None, raw, slot, layout)
        return codec, raw, slot, written, layout, None

    @staticmethod
    def _mamba_scratch_split(codec, layouts, raw, block_size):
        """Persistent conv/ssm split buffers, like the pool scratch production uses."""
        from lmcache.v1.distributed.serde.kvweave.kvweave_serde import MambaChunkSplit

        template = codec.split_mamba_chunk(raw, layouts, block_size)
        split = MambaChunkSplit(torch.empty_like(template.conv), torch.empty_like(template.ssm))
        codec.split_mamba_chunk(raw, layouts, block_size, out=split)
        return split

    # ---------------- store: Mamba ------------------------------------------------------------------------------------
    @pytest.mark.parametrize("ssm_codec", SSM_CODECS)
    def test_store_mamba_paged_xpu(self, perf_collector, ssm_codec):
        """Pipeline store of a Mamba group: serialize_mamba_paged_into (pages -> payload in the host slot)."""
        _require_paged()
        self._require_xpu()
        self._require_svd(ssm_codec)
        from serde_helpers import _mamba_paged_case

        c = _mamba_paged_case(seed=5, ssm_codec=ssm_codec)
        assert c.codec.supports_paged_mamba_encode(c.layouts, c.options, 1)
        slot = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
        data_bytes = c.raw.numel() * c.raw.element_size()

        def _fn():
            c.codec.serialize_mamba_paged_into(c.source.layer_ptrs, c.block_ids, c.source.num_blocks,
                                               c.source.page_stride_bytes, c.layouts, c.options, slot)

        result = bench(_fn, warmup=3, iters=100, data_bytes=data_bytes,
                       stage="l3_store_mamba_paged_xpu" + _svd_suffix(ssm_codec))
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("ssm_codec", SSM_CODECS)
    def test_encode_chunk_into_mamba_xpu(self, perf_collector, ssm_codec):
        """Pre-paged store: encode_chunk_into on the gathered chunk (split already done, as in the pool scratch)."""
        _require_prepaged()
        self._require_xpu()
        self._require_svd(ssm_codec)
        from serde_helpers import _mamba_prod_case

        codec, layouts, options, raw, block_size = _mamba_prod_case(seed=5, ssm_codec=ssm_codec)
        slot = torch.zeros(raw.numel() * raw.element_size(), dtype=torch.uint8)
        data_bytes = raw.numel() * raw.element_size()
        split = self._mamba_scratch_split(codec, layouts, raw, block_size)

        def _fn():
            codec.encode_chunk_into("mamba", layouts, block_size, options, raw, slot, None, split)

        result = bench(_fn, warmup=3, iters=100, data_bytes=data_bytes,
                       stage="l3_encode_chunk_into_mamba_xpu" + _svd_suffix(ssm_codec))
        print_bench_result(result)
        perf_collector.append(result)

    def test_split_mamba_chunk_scratch(self, perf_collector):
        """Pre-paged store stage 1 (CPU): page view -> real conv/ssm bytes into scratch."""
        _require_prepaged()
        self._require_xpu()
        from serde_helpers import _mamba_prod_case

        codec, layouts, _, raw, block_size = _mamba_prod_case(seed=5)
        split = self._mamba_scratch_split(codec, layouts, raw, block_size)
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            codec.split_mamba_chunk(raw, layouts, block_size, out=split)

        result = bench(_fn, warmup=3, iters=100, data_bytes=data_bytes,
                       stage="l3_split_mamba_chunk_scratch")
        print_bench_result(result)
        perf_collector.append(result)

    # ---------------- retrieve: Mamba ---------------------------------------------------------------------------------
    @pytest.mark.parametrize("ssm_codec", SSM_CODECS)
    def test_retrieve_mamba_paged_xpu(self, perf_collector, ssm_codec):
        """Pipeline retrieve of a Mamba group: deserialize_mamba_paged (payload -> pages, no host round trip)."""
        _require_paged()
        self._require_xpu()
        self._require_svd(ssm_codec)
        from serde_helpers import _mamba_paged_case

        c = _mamba_paged_case(seed=5, ssm_codec=ssm_codec)
        assert c.codec.supports_paged_mamba_decode(c.layouts, c.options, 1)
        slot = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
        written = c.codec.serialize_mamba_paged_into(c.source.layer_ptrs, c.block_ids, c.source.num_blocks,
                                                     c.source.page_stride_bytes, c.layouts, c.options, slot)
        chunk = slot[:written].clone()
        data_bytes = c.raw.numel() * c.raw.element_size()

        def _fn():
            c.codec.deserialize_mamba_paged(chunk, c.source.layer_ptrs, c.block_ids, c.source.num_blocks,
                                            c.source.page_stride_bytes, c.layouts, 0)
            torch.xpu.synchronize()

        result = bench(_fn, warmup=3, iters=100, data_bytes=data_bytes,
                       stage="l3_retrieve_mamba_paged_xpu" + _svd_suffix(ssm_codec))
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("ssm_codec", SSM_CODECS)
    def test_retrieve_mamba_gather_scatter_xpu(self, perf_collector, ssm_codec):
        """Pre-paged retrieve into the pages: decode_chunk to a pinned host chunk + scatter_cpu_to_paged_kv."""
        _require_prepaged()
        self._require_xpu()
        self._require_svd(ssm_codec)
        from lmcache.v1.client.transfer_context.base import scatter_cpu_to_paged_kv
        from serde_helpers import _mamba_paged_case

        c = _mamba_paged_case(seed=5, ssm_codec=ssm_codec)
        slot = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
        written = c.codec.encode_chunk_into("mamba", c.layouts, c.block_size, c.options, c.raw, slot)
        chunk = slot[:written].clone()
        out = torch.empty_like(c.raw_chunk).pin_memory()      # the worker's two-plane chunk, what the scatter expects
        data_bytes = c.raw.numel() * c.raw.element_size()

        def _fn():
            c.codec.decode_chunk("mamba", c.layouts, c.block_size, out.shape, out.dtype, chunk, None, out)
            scatter_cpu_to_paged_kv(c.pages, c.ids, [out], 1)
            torch.xpu.synchronize()

        result = bench(_fn, warmup=3, iters=100, data_bytes=data_bytes,
                       stage="l3_retrieve_mamba_gather_scatter_xpu" + _svd_suffix(ssm_codec))
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("ssm_codec", SSM_CODECS)
    def test_decode_chunk_mamba_xpu(self, perf_collector, ssm_codec):
        """Pre-paged retrieve stage: decode_chunk into a pinned host chunk (no scatter)."""
        _require_prepaged()
        self._require_xpu()
        self._require_svd(ssm_codec)
        from serde_helpers import _mamba_prod_case

        codec, layouts, options, raw, block_size = _mamba_prod_case(seed=5, ssm_codec=ssm_codec)
        slot = torch.zeros(raw.numel() * raw.element_size(), dtype=torch.uint8)
        written = codec.encode_chunk_into("mamba", layouts, block_size, options, raw, slot)
        chunk = slot[:written].clone()
        out = torch.empty_like(raw).pin_memory()
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            codec.decode_chunk("mamba", layouts, block_size, raw.shape, raw.dtype, chunk, None, out)

        result = bench(_fn, warmup=3, iters=100, data_bytes=data_bytes,
                       stage="l3_decode_chunk_mamba_xpu" + _svd_suffix(ssm_codec))
        print_bench_result(result)
        perf_collector.append(result)

    # ---------------- store: fused attention --------------------------------------------------------------------------
    @pytest.mark.parametrize("method", _ATTN_METHODS)
    def test_store_fused_paged_xpu(self, method, perf_collector):
        """Pipeline store of the attention group: serialize_fused_paged (fused K|V read from the pages)."""
        _require_paged()
        self._require_xpu()
        from serde_helpers import _fused_paged_case

        c = _fused_paged_case(method)
        assert c.codec.supports_paged_fused_encode(c.source.hidden, c.block_size)
        slot = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
        data_bytes = c.raw.numel() * c.raw.element_size()

        def _fn():
            c.codec.serialize_fused_paged(c.source.layer_ptrs, c.block_ids, c.source.block_size,
                                          c.source.block_stride_elems, c.source.num_blocks, c.source.dtype,
                                          c.source.hidden, slot)

        result = bench(_fn, warmup=5, iters=100, data_bytes=data_bytes, stage=f"l3_store_fused_paged_{method}_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("method", _PROD_ATTN_SCALING)
    def test_encode_chunk_into_fused_xpu(self, method, perf_collector):
        """Pre-paged store: encode_chunk_into on the gathered chunk."""
        _require_prepaged()
        self._require_xpu()
        codec, raw, slot, _, layout, _ = self._fused_case(method)
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            codec.encode_chunk_into("attention", None, 64, None, raw, slot, layout)

        result = bench(_fn, warmup=5, iters=100, data_bytes=data_bytes,
                       stage=f"l3_encode_chunk_into_fused_{method}_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    def test_encode_chunk_into_fused_inline_split_xpu(self, perf_collector):
        """Pre-paged reference only: the path before the fused direct kernel (``fused_direct_quant=False``): the heads are split
        inside the call (fresh 33.5 MB temporary each time) and ``kvweave_serialize_chunk_state_into`` runs on the split.
        (Until now this test ran the direct kernel too and just repeated ``test_encode_chunk_into_fused_xpu``.)"""
        _require_prepaged()
        self._require_xpu()
        from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout
        from serde_helpers import _fused_attention_raw, _fused_codec

        codec = _fused_codec("per_channel", fused_direct_quant=False)
        raw = _fused_attention_raw(seed=3)
        slot = torch.zeros(raw.numel() * raw.element_size(), dtype=torch.uint8)
        layout = AttentionPlaneLayout.FUSED_KV
        codec.encode_chunk_into("attention", None, 64, None, raw, slot, layout)
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            codec.encode_chunk_into("attention", None, 64, None, raw, slot, layout)

        result = bench(_fn, warmup=5, iters=100, data_bytes=data_bytes,
                       stage="l3_encode_chunk_into_fused_inline_split_per_channel_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    def test_split_fused_attention_heads_scratch(self, perf_collector):
        """Pre-paged store stage 1 (CPU): [L,T,H*D] -> per-head rows (fresh tensor; no scratch-out API)."""
        _require_prepaged()
        self._require_xpu()
        codec, raw, _, _, _, _ = self._fused_case("per_channel")
        head_num = codec._fused_head_num(raw.shape[-1])
        head_dim = codec._fused_head_dim(raw.shape[-1])
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            codec.split_fused_attention_heads(
                raw, head_num, head_dim, num_threads=codec.num_threads)

        result = bench(_fn, warmup=5, iters=100, data_bytes=data_bytes,
                       stage="l3_split_fused_attention_heads_scratch")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("method", _PROD_ATTN_SCALING)
    def test_serialize_fused_tensor_into_xpu(self, method, perf_collector):
        _require_prepaged()
        self._require_xpu()
        codec, raw, slot, _, _, _ = self._fused_case(method)
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            codec.serialize_fused_tensor(raw, out=slot)

        result = bench(_fn, warmup=5, iters=100, data_bytes=data_bytes,
                       stage=f"l3_serialize_fused_tensor_into_{method}_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    # ---------------- retrieve: fused attention -----------------------------------------------------------------------
    @pytest.mark.parametrize("method", _ATTN_METHODS)
    def test_retrieve_fused_scatter_xpu(self, method, perf_collector):
        """Hybrid-pipeline retrieve of the attention group (both modes): decode_chunk to a pinned host chunk +
        scatter_cpu_to_paged_kv into the pages."""
        self._require_xpu()
        from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout
        from lmcache.v1.client.transfer_context.base import scatter_cpu_to_paged_kv
        from serde_helpers import _fused_paged_case

        c = _fused_paged_case(method)
        layout = AttentionPlaneLayout.FUSED_KV
        slot = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
        written = c.codec.encode_chunk_into("attention", None, 64, None, c.raw, slot, layout)
        chunk = slot[:written].clone()
        out = torch.empty_like(c.raw).pin_memory()
        data_bytes = c.raw.numel() * c.raw.element_size()

        def _fn():
            c.codec.decode_chunk("attention", None, 64, c.raw.shape, c.raw.dtype, chunk, layout, out)
            scatter_cpu_to_paged_kv(c.pages, c.ids, [out], 1)
            torch.xpu.synchronize()

        result = bench(_fn, warmup=5, iters=100, data_bytes=data_bytes,
                       stage=f"l3_retrieve_fused_scatter_{method}_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("method", _ATTN_METHODS)
    def test_retrieve_fused_paged_xpu(self, method, perf_collector):
        """Reference (dense models without null-chunk masks): deserialize_fused_paged, payload -> pages in place."""
        _require_paged()
        self._require_xpu()
        from serde_helpers import _fused_paged_case

        c = _fused_paged_case(method)
        assert c.codec.supports_paged_fused_decode(c.source.hidden, c.block_size)
        slot = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
        written = c.codec.serialize_fused_paged(c.source.layer_ptrs, c.block_ids, c.source.block_size,
                                                c.source.block_stride_elems, c.source.num_blocks, c.source.dtype,
                                                c.source.hidden, slot)
        chunk = slot[:written].clone()
        data_bytes = c.raw.numel() * c.raw.element_size()

        def _fn():
            c.codec.deserialize_fused_paged(chunk, c.source.layer_ptrs, c.block_ids, c.source.block_size,
                                            c.source.block_stride_elems, c.source.num_blocks, 0, c.source.dtype,
                                            c.source.hidden)
            torch.xpu.synchronize()

        result = bench(_fn, warmup=5, iters=100, data_bytes=data_bytes,
                       stage=f"l3_retrieve_fused_paged_{method}_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("method", _PROD_ATTN_SCALING)
    def test_decode_chunk_fused_xpu(self, method, perf_collector):
        """Pre-paged retrieve stage: decode_chunk into a pinned host chunk (no scatter)."""
        _require_prepaged()
        self._require_xpu()
        codec, raw, slot, written, layout, _ = self._fused_case(method)
        chunk = slot[:written].clone()
        out = torch.empty_like(raw).pin_memory()
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            codec.decode_chunk("attention", None, 64, raw.shape, raw.dtype, chunk, layout, out)

        result = bench(_fn, warmup=5, iters=100, data_bytes=data_bytes,
                       stage=f"l3_decode_chunk_fused_{method}_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("method", _PROD_ATTN_SCALING)
    def test_deserialize_fused_tensor_xpu(self, method, perf_collector):
        _require_prepaged()
        self._require_xpu()
        codec, raw, slot, written, _, _ = self._fused_case(method)
        chunk = slot[:written].clone()
        out = torch.empty_like(raw).pin_memory()
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            codec.deserialize_fused_tensor(chunk, out)

        result = bench(_fn, warmup=5, iters=100, data_bytes=data_bytes,
                       stage=f"l3_deserialize_fused_tensor_{method}_xpu")
        print_bench_result(result)
        perf_collector.append(result)


_THREAD_IDS = ["t1", "t2", "t4", "t8", "t16"]
# torch intra-op threads for host copies: None = torch default (production), 1 = single-threaded.
_TORCH_THREADS = [None, 1]
_TORCH_THREAD_IDS = ["tt_default", "tt1"]


@pytest.fixture
def torch_threads(request):
    n = request.param
    previous = torch.get_num_threads()
    if n is not None:
        torch.set_num_threads(n)
    yield n
    torch.set_num_threads(previous)


@pytest.mark.perf
class TestL3ProductionChainCpu:
    """CPU fused-attention and Mamba chains via the codec, as in TestL3ProductionChainXpu with ``codec.num_threads`` swept.

    Fused attention uses the direct fused-chunk calls (no head split/merge); Mamba is also swept over torch intra-op threads.
    """

    @staticmethod
    def _fused_case(method, num_threads):
        from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout
        from serde_helpers import _fused_attention_raw, _fused_codec

        codec = _fused_codec(method, num_threads=num_threads, device="cpu")
        raw = _fused_attention_raw(seed=3, pinned=False)
        slot = torch.zeros(raw.numel() * raw.element_size(), dtype=torch.uint8)
        layout = AttentionPlaneLayout.FUSED_KV
        written = codec.encode_chunk_into("attention", None, 64, None, raw, slot, layout)
        return codec, raw, slot, written, layout

    @pytest.mark.parametrize("num_threads", _PROD_PERF_THREADS, ids=_THREAD_IDS)
    @pytest.mark.parametrize("method", _PROD_ATTN_SCALING)
    def test_encode_chunk_into_fused_cpu(self, method, num_threads, perf_collector):
        codec, raw, slot, _, layout = self._fused_case(method, num_threads)
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            codec.encode_chunk_into("attention", None, 64, None, raw, slot, layout)

        result = bench(_fn, warmup=3, iters=50, data_bytes=data_bytes,
                       stage=f"l3_encode_chunk_into_fused_{method}_cpu_t{num_threads}")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("num_threads", _PROD_PERF_THREADS, ids=_THREAD_IDS)
    @pytest.mark.parametrize("method", _PROD_ATTN_SCALING)
    def test_decode_chunk_fused_cpu(self, method, num_threads, perf_collector):
        codec, raw, slot, written, layout = self._fused_case(method, num_threads)
        chunk = slot[:written].clone()
        out = torch.empty_like(raw)
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            codec.decode_chunk("attention", None, 64, raw.shape, raw.dtype, chunk, layout, out)

        result = bench(_fn, warmup=3, iters=50, data_bytes=data_bytes,
                       stage=f"l3_decode_chunk_fused_{method}_cpu_t{num_threads}")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("torch_threads", _TORCH_THREADS, ids=_TORCH_THREAD_IDS, indirect=True)
    @pytest.mark.parametrize("method", _PROD_ATTN_SCALING)
    def test_encode_chunk_into_fused_cpu_torch_threads(self, method, torch_threads, perf_collector):
        """num_threads=8 (production), varying torch's intra-op threads (payload -> slot copy)."""
        codec, raw, slot, _, layout = self._fused_case(method, 8)
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            codec.encode_chunk_into("attention", None, 64, None, raw, slot, layout)

        result = bench(_fn, warmup=3, iters=50, data_bytes=data_bytes,
                       stage=f"l3_encode_chunk_into_fused_{method}_cpu_t8_torch{torch_threads or 'default'}")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("torch_threads", _TORCH_THREADS, ids=_TORCH_THREAD_IDS, indirect=True)
    @pytest.mark.parametrize("num_threads", _PROD_PERF_THREADS, ids=_THREAD_IDS)
    def test_encode_chunk_into_mamba_cpu(self, num_threads, torch_threads, perf_collector):
        from serde_helpers import _mamba_prod_case

        codec, layouts, options, raw, block_size = _mamba_prod_case(
            seed=5, device="cpu", pinned=False, num_threads=num_threads
        )
        slot = torch.zeros(raw.numel() * raw.element_size(), dtype=torch.uint8)
        template = codec.split_mamba_chunk(raw, layouts, block_size)
        from lmcache.v1.distributed.serde.kvweave.kvweave_serde import MambaChunkSplit

        split = MambaChunkSplit(torch.empty_like(template.conv), torch.empty_like(template.ssm))
        codec.split_mamba_chunk(raw, layouts, block_size, out=split)
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            codec.encode_chunk_into("mamba", layouts, block_size, options, raw, slot, None, split)

        result = bench(_fn, warmup=3, iters=50, data_bytes=data_bytes,
                       stage=f"l3_encode_chunk_into_mamba_cpu_t{num_threads}_torch{torch_threads or 'default'}")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("torch_threads", _TORCH_THREADS, ids=_TORCH_THREAD_IDS, indirect=True)
    @pytest.mark.parametrize("num_threads", _PROD_PERF_THREADS, ids=_THREAD_IDS)
    def test_decode_chunk_mamba_cpu(self, num_threads, torch_threads, perf_collector):
        from serde_helpers import _mamba_prod_case

        codec, layouts, options, raw, block_size = _mamba_prod_case(
            seed=5, device="cpu", pinned=False, num_threads=num_threads
        )
        slot = torch.zeros(raw.numel() * raw.element_size(), dtype=torch.uint8)
        written = codec.encode_chunk_into("mamba", layouts, block_size, options, raw, slot)
        chunk = slot[:written].clone()
        out = torch.empty_like(raw)
        data_bytes = raw.numel() * raw.element_size()

        def _fn():
            codec.decode_chunk("mamba", layouts, block_size, raw.shape, raw.dtype, chunk, None, out)

        result = bench(_fn, warmup=3, iters=50, data_bytes=data_bytes,
                       stage=f"l3_decode_chunk_mamba_cpu_t{num_threads}_torch{torch_threads or 'default'}")
        print_bench_result(result)
        perf_collector.append(result)
