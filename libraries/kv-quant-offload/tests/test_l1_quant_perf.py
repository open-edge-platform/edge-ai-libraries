# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""L1 performance benchmarks for the low-level quantize/dequantize kernels.

Two orthogonal axes:
- TestL1QuantConfigSweep: quantization config at num_threads=1.  By default only the configs the pipeline runs
  (container log of the xpu-q4 / xpu-svd runs): attention q4 per_channel + RH + precond + asym, and Mamba conv/ssm q4 per_token,
  no RH, symmetric.  ``TEST_L1_FULL_SWEEP=1`` adds the whole ``scaling_method x rh_precond`` cross product (asymmetric) --
  the "which quant mode is fastest" signal.
- TestL1QuantThreadSweep: fixed production config across thread counts —
  "how the kernel scales with threads" signal.
- TestL1SpectralKernelXpu: the GDN spectral ssm kernels (svd codec) at production geometry.
"""
from __future__ import annotations

import itertools
import os

import pytest
import torch

from kvweave import kvweave_quant
from conftest import (
    KV_DTYPE,
    PROD_CHUNK_TOKENS,
    PROD_HEAD_DIM,
    PROD_NUM_KV_HEADS,
    build_quant_cfg,
    dtype_suffix,
    bench,
    generate_chunk,
    print_bench_result,
    requires_xpu,
)

try:
    from kvweave import kvweave_quant_xpu
except ImportError:
    kvweave_quant_xpu = None


_PROD_PERF_THREADS = [1, 2, 4, 8, 16]

# (scaling_method, (rh, precond), asym): the pipeline's attention and Mamba configs first, then (TEST_L1_FULL_SWEEP=1) the rest.
_PROD_CONFIGS = [
    ("per_channel", (True, True), True),      # attention (fused K|V)
    ("per_token", (False, False), False),     # Mamba conv / ssm
]
_MAMBA_CONFIG = _PROD_CONFIGS[1]
_FULL_SWEEP = os.environ.get("TEST_L1_FULL_SWEEP", "0") == "1"
_CONFIGS = _PROD_CONFIGS + (
    [(scaling, rh_precond, True)
     for scaling in ["per_tensor", "per_token", "per_channel"]
     for rh_precond in [(False, False), (True, False), (True, True)]
     if (scaling, rh_precond, True) not in _PROD_CONFIGS] if _FULL_SWEEP else []
)


def _config_id(cfg):
    scaling, (rh, precond), asym = cfg
    return f"{scaling}-{'rh_precond' if precond else 'rh_no_precond' if rh else 'no_rh'}-{'asym' if asym else 'sym'}"


_CONFIG_SWEEP = pytest.mark.parametrize("scaling_method,rh_precond,asym", _CONFIGS, ids=[_config_id(c) for c in _CONFIGS])


def _src_dtype(scaling_method, rh_precond, asym):
    """Element dtype of a config: the attention configs follow TEST_KV_DTYPE; the Mamba conv/ssm config stays fp16."""
    return torch.float16 if (scaling_method, rh_precond, asym) == _MAMBA_CONFIG else KV_DTYPE


def _sym(asym):
    """Stage-name suffix: asymmetric configs keep their historical names."""
    return "" if asym else "_sym"

# Rotate through distinct buffers so the GPU L2 stays cold, as in serving.
_XPU_SRC_POOL_SIZE = 64


@pytest.mark.perf
class TestL1QuantConfigSweep:
    """Quantize/dequantize throughput across scaling x rh_precond at t1."""

    @pytest.mark.parametrize("qbit", [4], ids=["4bit"])
    @_CONFIG_SWEEP
    def test_quantize_throughput(self, qbit, scaling_method, rh_precond, asym, perf_collector):
        """Measure quantize throughput in GB/s."""
        rh, precond = rh_precond
        src_dtype = _src_dtype(scaling_method, rh_precond, asym)
        cfg = build_quant_cfg(
            qbit=qbit, scaling_method=scaling_method,
            rh=rh, asym=asym, precond=precond,
        )
        element_count = cfg["blocks_num"] * cfg["block_size"] * cfg["head_num"] * cfg["head_dim"]
        src = torch.randn(element_count, dtype=torch.float32).clamp(-0.3, 0.3).to(src_dtype)
        data_bytes = src.numel() * src.element_size()
        scale_id = 0x8000

        def _fn():
            kvweave_quant.quantize_kvcache(
                src,
                scale_id=scale_id,
                qbit=cfg["qbit"],
                blocks_num=cfg["blocks_num"],
                block_size=cfg["block_size"],
                head_num=cfg["head_num"],
                head_dim=cfg["head_dim"],
                rh=cfg["rh"],
                asym=cfg["asym"],
                scaling_method=cfg["scaling_method"],
                signs=cfg["signs"],
                perm=cfg["perm"],
                num_threads=cfg["num_threads"],
            )
            kvweave_quant.clear_scales_for_id(scale_id)

        result = bench(_fn, warmup=5, iters=1000, data_bytes=data_bytes,
                       stage=f"l1_quantize_config_q{qbit}_{scaling_method}_rh{rh}_pc{precond}{_sym(asym)}{dtype_suffix(src_dtype)}")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("qbit", [4], ids=["4bit"])
    @_CONFIG_SWEEP
    def test_dequantize_throughput(self, qbit, scaling_method, rh_precond, asym, perf_collector):
        """Measure dequantize throughput in GB/s."""
        rh, precond = rh_precond
        src_dtype = _src_dtype(scaling_method, rh_precond, asym)
        cfg = build_quant_cfg(
            qbit=qbit, scaling_method=scaling_method,
            rh=rh, asym=asym, precond=precond,
        )
        element_count = cfg["blocks_num"] * cfg["block_size"] * cfg["head_num"] * cfg["head_dim"]
        src = torch.randn(element_count, dtype=torch.float32).clamp(-0.3, 0.3).to(src_dtype)
        scale_id = 0x8100

        # Pre-quantize to get quantized data + scales
        quantized = kvweave_quant.quantize_kvcache(
            src,
            scale_id=scale_id,
            qbit=cfg["qbit"],
            blocks_num=cfg["blocks_num"],
            block_size=cfg["block_size"],
            head_num=cfg["head_num"],
            head_dim=cfg["head_dim"],
            rh=cfg["rh"],
            asym=cfg["asym"],
            scaling_method=cfg["scaling_method"],
            signs=cfg["signs"],
            perm=cfg["perm"],
            num_threads=cfg["num_threads"],
        )
        scales_bytes = kvweave_quant.get_scales_for_id(scale_id)
        kvweave_quant.clear_scales_for_id(scale_id)

        data_bytes = quantized.numel() * quantized.element_size()
        dq_id = 0x8200

        def _fn():
            kvweave_quant.set_scales_for_id(dq_id, scales_bytes)
            kvweave_quant.dequantize_kvcache(
                quantized,
                scale_id=dq_id,
                qbit=cfg["qbit"],
                blocks_num=cfg["blocks_num"],
                block_size=cfg["block_size"],
                head_num=cfg["head_num"],
                head_dim=cfg["head_dim"],
                rh=cfg["rh"],
                asym=cfg["asym"],
                scaling_method=cfg["scaling_method"],
                output_dtype=src_dtype,
                signs=cfg["signs"],
                perm=cfg["perm"],
                num_threads=cfg["num_threads"],
            )
            kvweave_quant.clear_scales_for_id(dq_id)

        result = bench(_fn, warmup=5, iters=1000, data_bytes=data_bytes,
                       stage=f"l1_dequantize_config_q{qbit}_{scaling_method}_rh{rh}_pc{precond}{_sym(asym)}{dtype_suffix(src_dtype)}")
        print_bench_result(result)
        perf_collector.append(result)


@pytest.mark.perf
class TestL1QuantThreadSweep:
    """Production-config kernel-only benchmarks across thread counts."""

    @pytest.mark.parametrize("num_threads", _PROD_PERF_THREADS, ids=["t1", "t2", "t4", "t8", "t16"])
    def test_quantize_threads(self, num_threads, perf_collector):
        """Measure raw quantize kernel throughput for the production config."""
        cfg = build_quant_cfg(
            qbit=4,
            scaling_method="per_channel",
            rh=True,
            asym=True,
            precond=True,
            chunk_tokens=PROD_CHUNK_TOKENS,
            head_num=PROD_NUM_KV_HEADS,
            head_dim=PROD_HEAD_DIM,
            num_threads=num_threads,
        )
        element_count = cfg["blocks_num"] * cfg["block_size"] * cfg["head_num"] * cfg["head_dim"]
        src = generate_chunk(
            chunk_tokens=PROD_CHUNK_TOKENS,
            head_num=PROD_NUM_KV_HEADS,
            head_dim=PROD_HEAD_DIM,
            dtype=KV_DTYPE,
            seed=101,
        )[:, 0, :].reshape(element_count)
        data_bytes = src.numel() * src.element_size()
        scale_id = 0x9100 + num_threads

        def _fn():
            kvweave_quant.quantize_kvcache(
                src,
                scale_id=scale_id,
                qbit=cfg["qbit"],
                blocks_num=cfg["blocks_num"],
                block_size=cfg["block_size"],
                head_num=cfg["head_num"],
                head_dim=cfg["head_dim"],
                rh=cfg["rh"],
                asym=cfg["asym"],
                scaling_method=cfg["scaling_method"],
                signs=cfg["signs"],
                perm=cfg["perm"],
                num_threads=cfg["num_threads"],
            )
            kvweave_quant.clear_scales_for_id(scale_id)

        result = bench(
            _fn,
            warmup=5,
            iters=1000,
            data_bytes=data_bytes,
            stage=f"l1_quantize_threads_t{num_threads}{dtype_suffix(KV_DTYPE)}",
        )
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("num_threads", _PROD_PERF_THREADS, ids=["t1", "t2", "t4", "t8", "t16"])
    def test_dequantize_threads(self, num_threads, perf_collector):
        """Measure raw dequantize kernel throughput for the production config."""
        cfg = build_quant_cfg(
            qbit=4,
            scaling_method="per_channel",
            rh=True,
            asym=True,
            precond=True,
            chunk_tokens=PROD_CHUNK_TOKENS,
            head_num=PROD_NUM_KV_HEADS,
            head_dim=PROD_HEAD_DIM,
            num_threads=num_threads,
        )
        element_count = cfg["blocks_num"] * cfg["block_size"] * cfg["head_num"] * cfg["head_dim"]
        src = generate_chunk(
            chunk_tokens=PROD_CHUNK_TOKENS,
            head_num=PROD_NUM_KV_HEADS,
            head_dim=PROD_HEAD_DIM,
            dtype=KV_DTYPE,
            seed=102,
        )[:, 0, :].reshape(element_count)
        scale_id = 0x9200 + num_threads
        quantized = kvweave_quant.quantize_kvcache(
            src,
            scale_id=scale_id,
            qbit=cfg["qbit"],
            blocks_num=cfg["blocks_num"],
            block_size=cfg["block_size"],
            head_num=cfg["head_num"],
            head_dim=cfg["head_dim"],
            rh=cfg["rh"],
            asym=cfg["asym"],
            scaling_method=cfg["scaling_method"],
            signs=cfg["signs"],
            perm=cfg["perm"],
            num_threads=cfg["num_threads"],
        )
        scales_bytes = kvweave_quant.get_scales_for_id(scale_id)
        kvweave_quant.clear_scales_for_id(scale_id)
        data_bytes = quantized.numel() * quantized.element_size()
        dq_id = 0x9300 + num_threads

        def _fn():
            kvweave_quant.set_scales_for_id(dq_id, scales_bytes)
            kvweave_quant.dequantize_kvcache(
                quantized,
                scale_id=dq_id,
                qbit=cfg["qbit"],
                blocks_num=cfg["blocks_num"],
                block_size=cfg["block_size"],
                head_num=cfg["head_num"],
                head_dim=cfg["head_dim"],
                rh=cfg["rh"],
                asym=cfg["asym"],
                scaling_method=cfg["scaling_method"],
                output_dtype=KV_DTYPE,
                signs=cfg["signs"],
                perm=cfg["perm"],
                num_threads=cfg["num_threads"],
            )
            kvweave_quant.clear_scales_for_id(dq_id)

        result = bench(
            _fn,
            warmup=5,
            iters=1000,
            data_bytes=data_bytes,
            stage=f"l1_dequantize_threads_t{num_threads}{dtype_suffix(KV_DTYPE)}",
        )
        print_bench_result(result)
        perf_collector.append(result)


@requires_xpu
@pytest.mark.perf
class TestL1QuantConfigSweepXPU:
    """XPU quantize/dequantize throughput across scaling x rh_precond (no thread sweep)."""

    @pytest.mark.parametrize("qbit", [4], ids=["4bit"])
    @_CONFIG_SWEEP
    def test_quantize_throughput(self, qbit, scaling_method, rh_precond, asym, perf_collector):
        """Measure quantize throughput in GB/s."""
        rh, precond = rh_precond
        src_dtype = _src_dtype(scaling_method, rh_precond, asym)
        cfg = build_quant_cfg(
            qbit=qbit, scaling_method=scaling_method,
            rh=rh, asym=asym, precond=precond,
        )
        element_count = cfg["blocks_num"] * cfg["block_size"] * cfg["head_num"] * cfg["head_dim"]
        srcs = [
            torch.randn(element_count, dtype=torch.float32).clamp(-0.3, 0.3).to(src_dtype).to("xpu")
            for _ in range(_XPU_SRC_POOL_SIZE)
        ]
        data_bytes = srcs[0].numel() * srcs[0].element_size()
        src_cycle = itertools.cycle(srcs)

        def _fn():
            kvweave_quant_xpu.quantize_kvcache(
                next(src_cycle),
                cfg["qbit"],
                cfg["blocks_num"],
                cfg["block_size"],
                cfg["head_num"],
                cfg["head_dim"],
                cfg["rh"],
                cfg["asym"],
                cfg["scaling_method"],
                cfg["signs"],
                cfg["perm"],
            )

        result = bench(_fn, warmup=5, iters=1000, data_bytes=data_bytes,
                       stage=f"l1_quantize_config_q{qbit}_{scaling_method}_rh{rh}_pc{precond}{_sym(asym)}{dtype_suffix(src_dtype)}_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    @pytest.mark.parametrize("qbit", [4], ids=["4bit"])
    @_CONFIG_SWEEP
    def test_dequantize_throughput(self, qbit, scaling_method, rh_precond, asym, perf_collector):
        """Measure dequantize throughput in GB/s."""
        rh, precond = rh_precond
        src_dtype = _src_dtype(scaling_method, rh_precond, asym)
        cfg = build_quant_cfg(
            qbit=qbit, scaling_method=scaling_method,
            rh=rh, asym=asym, precond=precond,
        )
        element_count = cfg["blocks_num"] * cfg["block_size"] * cfg["head_num"] * cfg["head_dim"]

        # Pre-quantize a pool of distinct chunks to get quantized data + scales.
        pool = []
        for _ in range(_XPU_SRC_POOL_SIZE):
            src = torch.randn(element_count, dtype=torch.float32).clamp(-0.3, 0.3).to(src_dtype).to("xpu")
            quantized, scale_bytes = kvweave_quant_xpu.quantize_kvcache(
                src,
                cfg["qbit"],
                cfg["blocks_num"],
                cfg["block_size"],
                cfg["head_num"],
                cfg["head_dim"],
                cfg["rh"],
                cfg["asym"],
                cfg["scaling_method"],
                cfg["signs"],
                cfg["perm"],
            )
            pool.append((quantized, scale_bytes))
        data_bytes = pool[0][0].numel() * pool[0][0].element_size()
        pool_cycle = itertools.cycle(pool)

        def _fn():
            quantized, scale_bytes = next(pool_cycle)
            kvweave_quant_xpu.dequantize_kvcache(
                quantized,
                scale_bytes,
                cfg["qbit"],
                cfg["blocks_num"],
                cfg["block_size"],
                cfg["head_num"],
                cfg["head_dim"],
                cfg["rh"],
                cfg["asym"],
                cfg["scaling_method"],
                src_dtype,
                cfg["signs"],
                cfg["perm"],
            )

        result = bench(_fn, warmup=5, iters=1000, data_bytes=data_bytes,
                       stage=f"l1_dequantize_config_q{qbit}_{scaling_method}_rh{rh}_pc{precond}{_sym(asym)}{dtype_suffix(src_dtype)}_xpu")
        print_bench_result(result)
        perf_collector.append(result)


def _print_stage_breakdown(label, stats, stage_names):
    print(f"PERF | {label}")
    for stage in stage_names:
        s = stats[stage]
        print(f"  {stage:<16} total={s['total_ms']:.3f}ms  calls={s['calls']}  pct={s['pct']:.1f}%")


_QUANTIZE_STAGES = ["LoadGather", "Hadamard", "ReduceQuantize", "Pack4bit"]
_DEQUANTIZE_STAGES = ["Unpack4bit", "DequantLoad", "HadamardInverse", "PrecondWriteback"]


@requires_xpu
@pytest.mark.perf
class TestL1QuantProfileBreakdownXPU:
    """Per-stage time breakdown inside the SYCL kernel. Profiling forces the multi-kernel path, so only the relative percentages are meaningful."""

    @_CONFIG_SWEEP
    def test_quantize_stage_breakdown(self, scaling_method, rh_precond, asym):
        rh, precond = rh_precond
        cfg = build_quant_cfg(
            qbit=4, scaling_method=scaling_method,
            rh=rh, asym=asym, precond=precond,
        )
        element_count = cfg["blocks_num"] * cfg["block_size"] * cfg["head_num"] * cfg["head_dim"]
        src = torch.randn(element_count, dtype=torch.float32).clamp(-0.3, 0.3).to(torch.float16).to("xpu")

        kvweave_quant_xpu.reset_profile_stats()
        kvweave_quant_xpu.set_quant_profiling(True)
        try:
            for _ in range(50):
                kvweave_quant_xpu.quantize_kvcache(
                    src,
                    cfg["qbit"],
                    cfg["blocks_num"],
                    cfg["block_size"],
                    cfg["head_num"],
                    cfg["head_dim"],
                    cfg["rh"],
                    cfg["asym"],
                    cfg["scaling_method"],
                    cfg["signs"],
                    cfg["perm"],
                )
        finally:
            kvweave_quant_xpu.set_quant_profiling(False)

        stats = kvweave_quant_xpu.get_profile_stats()
        _print_stage_breakdown(
            f"quantize_stage_breakdown_{scaling_method}_rh{rh}_pc{precond}",
            stats, _QUANTIZE_STAGES)

    @_CONFIG_SWEEP
    def test_dequantize_stage_breakdown(self, scaling_method, rh_precond, asym):
        rh, precond = rh_precond
        cfg = build_quant_cfg(
            qbit=4, scaling_method=scaling_method,
            rh=rh, asym=asym, precond=precond,
        )
        element_count = cfg["blocks_num"] * cfg["block_size"] * cfg["head_num"] * cfg["head_dim"]
        src = torch.randn(element_count, dtype=torch.float32).clamp(-0.3, 0.3).to(torch.float16).to("xpu")

        quantized, scale_bytes = kvweave_quant_xpu.quantize_kvcache(
            src,
            cfg["qbit"],
            cfg["blocks_num"],
            cfg["block_size"],
            cfg["head_num"],
            cfg["head_dim"],
            cfg["rh"],
            cfg["asym"],
            cfg["scaling_method"],
            cfg["signs"],
            cfg["perm"],
        )

        kvweave_quant_xpu.reset_profile_stats()
        kvweave_quant_xpu.set_quant_profiling(True)
        try:
            for _ in range(50):
                kvweave_quant_xpu.dequantize_kvcache(
                    quantized,
                    scale_bytes,
                    cfg["qbit"],
                    cfg["blocks_num"],
                    cfg["block_size"],
                    cfg["head_num"],
                    cfg["head_dim"],
                    cfg["rh"],
                    cfg["asym"],
                    cfg["scaling_method"],
                    torch.float16,
                    cfg["signs"],
                    cfg["perm"],
                )
        finally:
            kvweave_quant_xpu.set_quant_profiling(False)

        stats = kvweave_quant_xpu.get_profile_stats()
        _print_stage_breakdown(
            f"dequantize_stage_breakdown_{scaling_method}_rh{rh}_pc{precond}",
            stats, _DEQUANTIZE_STAGES)


def _spectral_kernels_available() -> bool:
    return kvweave_quant_xpu is not None and hasattr(kvweave_quant_xpu, "spectral_decode_chunk_paged")


@requires_xpu
@pytest.mark.perf
class TestL1SpectralKernelXpu:
    """GDN spectral ssm kernels (svd codec) at the production geometry: 8 layers x 1 block x 32 heads x 128 x 128 fp32,
    r 96, 1.5 bit, bundled diag weights, 20-sweep cap -- one kernel call per measurement, device tensors in and out (no host
    copies).  ``spectral_encode_chunk`` is the whole encoder (norm sort, one-sided Jacobi SVD, allocator, packing); the decode is
    measured to a dense fp32 tensor.  Kernel only, like the other L1 tests: the paged routes (gather / scatter) are L2/L3.  Data is
    synthetic (0.93^k spectrum + 1e-3 floor, ~10.6 ms encode); real java0 states encode in ~8.2 ms (docs/algorithm.md 9.6.3)."""

    LAYERS, HEADS, R, BITS = 8, 32, 96, 1.5

    @classmethod
    def _case(cls):
        import struct

        if not _spectral_kernels_available():
            pytest.skip("XPU spectral kernels are not available")
        from kvweave.gdn.format import HEADER_FMT, MAGIC, VERSION
        from conftest import diag_table_path
        from kvweave.gdn.weights import Weights

        w = Weights.load(diag_table_path())
        g = torch.Generator().manual_seed(1005)
        sv = torch.pow(0.93, torch.arange(128, dtype=torch.float32))      # GDN-like decaying spectrum + dense floor
        shape = (cls.LAYERS, 1, cls.HEADS, 128, 128)
        src = ((torch.randn(shape, generator=g) * sv) @ torch.randn(shape, generator=g) / 128 ** 0.5
               + 1e-3 * torch.randn(shape, generator=g)).contiguous().to("xpu")
        f = lambda t: t.float().contiguous().to("xpu")
        wk, wv, wki, wvi = f(w.wk), f(w.wv), f(w.wk_inv), f(w.wv_inv)
        layers = torch.arange(cls.LAYERS, dtype=torch.int32, device="xpu")
        hdr = torch.frombuffer(bytearray(struct.pack(
            HEADER_FMT, MAGIC, VERSION, w.kind, 0, 0, w.fingerprint, cls.LAYERS, 1, cls.HEADS, 128, 128, cls.R,
            cls.BITS)), dtype=torch.uint8)
        enc = lambda: kvweave_quant_xpu.spectral_encode_chunk(src, wk, wv, layers, hdr, cls.BITS, cls.R, w.kind, 1e-9, 20)
        return src, enc, wki, wvi, layers, w.kind

    def test_encode_kernel(self, perf_collector):
        src, enc, *_ = self._case()
        data_bytes = src.numel() * src.element_size()

        def _fn():
            enc()
            torch.xpu.synchronize()

        result = bench(_fn, warmup=3, iters=50, data_bytes=data_bytes, stage="l1_spectral_encode_xpu")
        print_bench_result(result)
        perf_collector.append(result)

    def test_decode_kernel_dense(self, perf_collector):
        src, enc, wki, wvi, layers, kind = self._case()
        payload = enc()
        data_bytes = src.numel() * src.element_size()

        def _fn():
            kvweave_quant_xpu.spectral_decode_chunk(payload, wki, wvi, layers, self.LAYERS, 1, self.HEADS, self.R, kind)
            torch.xpu.synchronize()

        result = bench(_fn, warmup=5, iters=200, data_bytes=data_bytes, stage="l1_spectral_decode_dense_xpu")
        print_bench_result(result)
        perf_collector.append(result)
