# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Quantize/dequantize roundtrip accuracy tests.

Each test outputs concrete error values (max_err, mean_err) to stdout,
with loose assert thresholds as regression protection.

Note: quantize_kvcache operates on ONE HALF (K or V), not the full KV tensor.
The input tensor size must be blocks_num * block_size * head_num * head_dim.
"""
from __future__ import annotations

import struct

import pytest
import torch

from kvweave import kvweave_quant
from conftest import (
    FP8_DTYPES,
    PROD_BLOCK_SIZE,
    PROD_CHUNK_TOKENS,
    PROD_HEAD_DIM,
    PROD_NUM_KV_HEADS,
    build_quant_cfg,
    generate_chunk,
    generate_preconditioning,
    quant_dequant_roundtrip,
    quant_dequant_roundtrip_xpu,
    requires_xpu,
)

try:
    from kvweave import kvweave_quant_xpu
except ImportError:
    kvweave_quant_xpu = None

# Regression thresholds (intentionally loose — the printed values are what matters)
_THRESHOLDS = {
    4: {"max_err": 0.20, "mean_err": 0.05},
    8: {"max_err": 0.05, "mean_err": 0.01},
}


def _generate_half_tensor(
    cfg: dict, dtype: torch.dtype = torch.float16, seed: int = 0
) -> torch.Tensor:
    """Generate a flat tensor for one K or V half (blocks_num * block_size * head_num * head_dim)."""
    element_count = cfg["blocks_num"] * cfg["block_size"] * cfg["head_num"] * cfg["head_dim"]
    g = torch.Generator().manual_seed(seed)
    t = torch.randn(element_count, generator=g, dtype=torch.float32) * 0.05
    t = t.clamp(-0.3, 0.3)
    return t.to(dtype)


class TestL1RHTableValidation:
    """CPU kernels reject RH tables that do not match the transform length (they do no bounds checks)."""

    HEAD_DIM = 8
    TOKENS = 4

    def _table_len(self, scaling_method):
        # per_channel: head_dim; per_token: one token row (head_num * head_dim = head_dim here); per_tensor: all elements
        return self.TOKENS * self.HEAD_DIM if scaling_method == "per_tensor" else self.HEAD_DIM

    def _quantize(self, *, scaling_method, head_dim=HEAD_DIM, signs=None, perm=None):
        src = torch.randn(self.TOKENS * head_dim, dtype=torch.float32)
        return kvweave_quant.quantize_kvcache(
            src,
            scale_id=0x5300,
            qbit=8,
            blocks_num=1,
            block_size=self.TOKENS,
            head_num=1,
            head_dim=head_dim,
            rh=True,
            asym=False,
            scaling_method=scaling_method,
            signs=signs,
            perm=perm,
        )

    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel", "per_tensor"])
    def test_valid_tables_are_accepted(self, scaling_method):
        n = self._table_len(scaling_method)
        self._quantize(
            scaling_method=scaling_method,
            signs=torch.ones(n),
            perm=torch.arange(n, dtype=torch.int32),
        )

    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel", "per_tensor"])
    def test_signs_length_must_match_transform(self, scaling_method):
        n = self._table_len(scaling_method)
        with pytest.raises(ValueError, match="signs length"):
            self._quantize(scaling_method=scaling_method, signs=torch.ones(n // 2))

    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel", "per_tensor"])
    def test_perm_entry_must_be_in_range(self, scaling_method):
        n = self._table_len(scaling_method)
        perm = torch.arange(n, dtype=torch.int32)
        perm[0] = n
        with pytest.raises(ValueError, match="perm entry out of range"):
            self._quantize(scaling_method=scaling_method, perm=perm)

    @requires_xpu
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    def test_xpu_rejects_bad_tables(self, scaling_method):
        n = self._table_len(scaling_method)
        src = torch.randn(self.TOKENS * self.HEAD_DIM, dtype=torch.float16, device="xpu")
        args = (src, 8, 1, self.TOKENS, 1, self.HEAD_DIM, True, False, scaling_method)
        with pytest.raises(ValueError, match="signs length"):
            kvweave_quant_xpu.quantize_kvcache(*args, torch.ones(n // 2, device="xpu"), None)
        perm = torch.arange(n, dtype=torch.int32)
        perm[0] = n
        # Device-resident tables are range-checked too (the kernels index with perm unchecked).
        with pytest.raises(ValueError, match="perm entry out of range"):
            kvweave_quant_xpu.quantize_kvcache(*args, torch.ones(n, device="xpu"), perm.to("xpu"))

    def test_per_channel_rh_needs_power_of_two_head_dim(self):
        with pytest.raises(ValueError, match="power of 2"):
            self._quantize(scaling_method="per_channel", head_dim=6)


def _hadamard(n: int) -> torch.Tensor:
    h = torch.ones(1, 1, dtype=torch.float64)
    while h.shape[0] < n:
        h = torch.cat([torch.cat([h, h], 1), torch.cat([h, -h], 1)], 0)
    return h / n ** 0.5


def _per_channel_rh_reference(x: torch.Tensor, cfg: dict) -> torch.Tensor:
    """Independent torch model of per_channel + RH: rotate every head_dim row (y = H·D·P·x), quantize each
    channel over all (token, head) rows, dequantize, rotate back."""
    d = cfg["head_dim"]
    rows = x.double().reshape(-1, d)
    h = _hadamard(d)
    signs = cfg["signs"].double()
    perm = cfg["perm"].long()
    y = (rows[:, perm] * signs) @ h
    qmin, qmax = -(1 << (cfg["qbit"] - 1)), (1 << (cfg["qbit"] - 1)) - 1
    lo, hi = y.min(0).values, y.max(0).values
    scale = (hi - lo) / (qmax - qmin)
    zp = lo - qmin * scale
    y_hat = torch.clamp(torch.round((y - zp) / scale), qmin, qmax) * scale + zp
    z = (y_hat @ h) * signs
    out = torch.empty_like(z)
    out[:, perm] = z
    return out.reshape(-1)


class TestL1PerChannelRHAxis:
    """per_channel + RH rotates along head_dim (GHA): the kernels match an independent torch model at the
    production head_dim. A round trip alone cannot catch a wrong axis (encode and decode would share it)."""

    @pytest.mark.parametrize("backend", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("qbit", [4, 8])
    def test_matches_torch_reference(self, backend, qbit):
        cfg = build_quant_cfg(qbit=qbit, scaling_method="per_channel", rh=True, asym=True, precond=True,
                              chunk_tokens=PROD_BLOCK_SIZE, head_dim=PROD_HEAD_DIM)
        g = torch.Generator().manual_seed(3)
        x = torch.randn(PROD_BLOCK_SIZE, cfg["head_num"], PROD_HEAD_DIM, generator=g) * 0.05
        x[..., 7] += 1.0  # outlier channel: the rotation spreads it along head_dim
        x = x.reshape(-1)
        roundtrip = quant_dequant_roundtrip if backend == "cpu" else quant_dequant_roundtrip_xpu
        _, restored = roundtrip(x, cfg)
        ref = _per_channel_rh_reference(x, cfg)
        gap = (restored.cpu().double() - ref).norm() / (x.double() - ref).norm()
        print(f"\nACC | per_channel rh reference {backend} qbit={qbit} | kernel-vs-reference / quant error = {gap:.2e}")
        assert gap < 0.05


class TestL1LayoutValidation:
    """The layout arguments must agree with the data: the kernels size buffers from the tensors, so a wrong layout
    would otherwise truncate silently or read past the quantized input."""

    TOKENS, HEADS, HEAD_DIM = 16, 2, 8

    def _quantized(self, qbit):
        src = torch.randn(self.TOKENS * self.HEADS * self.HEAD_DIM).to(torch.float16)
        q = kvweave_quant.quantize_kvcache(
            src, scale_id=0x5400, qbit=qbit, blocks_num=1, block_size=self.TOKENS, head_num=self.HEADS,
            head_dim=self.HEAD_DIM, rh=False, asym=False, scaling_method="per_channel")
        return src, q, kvweave_quant.get_scales_for_id(0x5400)

    def test_quantize_rejects_zero_blocks(self):
        src = torch.randn(self.TOKENS * self.HEADS * self.HEAD_DIM).to(torch.float16)
        with pytest.raises(ValueError, match="must all be positive"):
            kvweave_quant.quantize_kvcache(
                src, scale_id=0x5401, qbit=4, blocks_num=0, block_size=self.TOKENS, head_num=self.HEADS,
                head_dim=self.HEAD_DIM, rh=False, asym=False, scaling_method="per_channel")

    @pytest.mark.parametrize("blocks_num", [2, 3])
    def test_quantize_rejects_layout_that_disagrees_with_the_data(self, blocks_num):
        src = torch.randn(self.TOKENS * self.HEADS * self.HEAD_DIM).to(torch.float16)
        with pytest.raises(ValueError, match="implies"):
            kvweave_quant.quantize_kvcache(
                src, scale_id=0x5402, qbit=4, blocks_num=blocks_num, block_size=self.TOKENS, head_num=self.HEADS,
                head_dim=self.HEAD_DIM, rh=False, asym=False, scaling_method="per_channel")

    @pytest.mark.parametrize("qbit", [4, 8])
    @pytest.mark.parametrize("block_size", [8, 32])
    def test_dequantize_rejects_layout_that_disagrees_with_the_data(self, qbit, block_size):
        _, q, scales = self._quantized(qbit)
        kvweave_quant.set_scales_for_id(0x5403, scales)
        with pytest.raises(ValueError, match="implies"):
            kvweave_quant.dequantize_kvcache(
                q, scale_id=0x5403, qbit=qbit, blocks_num=1, block_size=block_size, head_num=self.HEADS,
                head_dim=self.HEAD_DIM, rh=False, asym=False, scaling_method="per_channel",
                output_dtype=torch.float16)

    @requires_xpu
    @pytest.mark.parametrize("qbit", [4, 8])
    def test_xpu_rejects_layout_that_disagrees_with_the_data(self, qbit):
        src = torch.randn(self.TOKENS * self.HEADS * self.HEAD_DIM).to(torch.float16).to("xpu")
        layout = (1, self.TOKENS, self.HEADS, self.HEAD_DIM)
        q, scales = kvweave_quant_xpu.quantize_kvcache(src, qbit, *layout, False, False, "per_channel", None, None)
        with pytest.raises(ValueError, match="implies"):
            kvweave_quant_xpu.quantize_kvcache(src, qbit, 2, *layout[1:], False, False, "per_channel", None, None)
        with pytest.raises(ValueError, match="implies"):
            kvweave_quant_xpu.dequantize_kvcache(
                q, scales, qbit, 1, 2 * self.TOKENS, self.HEADS, self.HEAD_DIM, False, False, "per_channel",
                torch.float16, None, None)


class TestL1QuantRoundtrip:
    """Quantize → dequantize roundtrip accuracy across all mode combinations."""

    @pytest.mark.parametrize("qbit", [4], ids=["4bit"])
    @pytest.mark.parametrize("scaling_method", ["per_tensor", "per_token", "per_channel"])
    @pytest.mark.parametrize("rh_precond", [(False, False), (True, False), (True, True)],
                             ids=["no_rh", "rh_no_precond", "rh_precond"])
    @pytest.mark.parametrize("asym", [False, True], ids=["sym", "asym"])
    def test_roundtrip_fp16(self, qbit, scaling_method, rh_precond, asym):
        """Roundtrip accuracy for fp16 input."""
        rh, precond = rh_precond
        cfg = build_quant_cfg(
            qbit=qbit, scaling_method=scaling_method,
            rh=rh, asym=asym, precond=precond,
        )
        src = _generate_half_tensor(cfg, dtype=torch.float16)

        _, restored = quant_dequant_roundtrip(src, cfg)

        diff = (restored.float() - src.float()).abs()
        max_err = diff.max().item()
        mean_err = diff.mean().item()

        print(
            f"ACC | qbit={qbit} scaling={scaling_method} "
            f"rh={rh} precond={precond} asym={asym} dtype=fp16 | "
            f"max_err={max_err:.6f} mean_err={mean_err:.6f}"
        )

        tol = _THRESHOLDS[qbit]
        assert max_err < tol["max_err"], f"max_err={max_err} exceeds {tol['max_err']}"
        assert mean_err < tol["mean_err"], f"mean_err={mean_err} exceeds {tol['mean_err']}"

    @pytest.mark.parametrize("qbit", [4], ids=["4bit"])
    @pytest.mark.parametrize("scaling_method", ["per_tensor", "per_token", "per_channel"])
    @pytest.mark.parametrize("rh_precond", [(False, False), (True, False), (True, True)],
                             ids=["no_rh", "rh_no_precond", "rh_precond"])
    @pytest.mark.parametrize("asym", [False, True], ids=["sym", "asym"])
    def test_roundtrip_bf16(self, qbit, scaling_method, rh_precond, asym):
        """Roundtrip accuracy for bf16 input."""
        rh, precond = rh_precond
        cfg = build_quant_cfg(
            qbit=qbit, scaling_method=scaling_method,
            rh=rh, asym=asym, precond=precond,
        )
        src = _generate_half_tensor(cfg, dtype=torch.bfloat16)

        _, restored = quant_dequant_roundtrip(src, cfg)

        diff = (restored.float() - src.float()).abs()
        max_err = diff.max().item()
        mean_err = diff.mean().item()

        print(
            f"ACC | qbit={qbit} scaling={scaling_method} "
            f"rh={rh} precond={precond} asym={asym} dtype=bf16 | "
            f"max_err={max_err:.6f} mean_err={mean_err:.6f}"
        )

        tol = _THRESHOLDS[qbit]
        assert max_err < tol["max_err"], f"max_err={max_err} exceeds {tol['max_err']}"
        assert mean_err < tol["mean_err"], f"mean_err={mean_err} exceeds {tol['mean_err']}"

    def test_zero_tensor_roundtrip(self):
        """All-zero input produces all-zero (or near-zero) output."""
        cfg = build_quant_cfg(qbit=8, scaling_method="per_token", rh=False, asym=False, precond=False)
        element_count = cfg["blocks_num"] * cfg["block_size"] * cfg["head_num"] * cfg["head_dim"]
        src = torch.zeros(element_count, dtype=torch.float16)

        _, restored = quant_dequant_roundtrip(src, cfg)

        max_err = restored.abs().max().item()
        print(f"ACC | zero_tensor qbit=8 | max_err={max_err:.6f}")
        assert max_err < 1e-6

    @pytest.mark.parametrize("blocks_num", [1, 4, 8], ids=["1block", "4blocks", "8blocks"])
    def test_multiple_blocks(self, blocks_num):
        """Verify accuracy across different block counts."""
        chunk_tokens = blocks_num * PROD_BLOCK_SIZE
        cfg = build_quant_cfg(
            qbit=4, scaling_method="per_channel",
            rh=True, asym=True, precond=True,
            chunk_tokens=chunk_tokens, blocks_num=blocks_num,
        )
        src = _generate_half_tensor(cfg, dtype=torch.float16)

        _, restored = quant_dequant_roundtrip(src, cfg)

        diff = (restored.float() - src.float()).abs()
        max_err = diff.max().item()
        mean_err = diff.mean().item()
        print(
            f"ACC | blocks_num={blocks_num} chunk_tokens={chunk_tokens} | "
            f"max_err={max_err:.6f} mean_err={mean_err:.6f}"
        )
        assert max_err < _THRESHOLDS[4]["max_err"]


class TestL1ScaleLifecycle:
    """Verify scale lifecycle: get/set/clear operations."""

    def test_get_scales_after_quantize(self):
        """get_scales_for_id returns non-empty bytes after quantize."""
        cfg = build_quant_cfg(qbit=8, scaling_method="per_token", rh=False, asym=False, precond=False)
        src = _generate_half_tensor(cfg, dtype=torch.float16)
        scale_id = 0x5000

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
            signs=None,
            perm=None,
            num_threads=cfg["num_threads"],
        )
        scales = kvweave_quant.get_scales_for_id(scale_id)
        assert len(scales) > 0, "scales should be non-empty after quantize"
        kvweave_quant.clear_scales_for_id(scale_id)

    def test_clear_scales(self):
        """After clear, get_scales_for_id returns empty bytes."""
        cfg = build_quant_cfg(qbit=8, scaling_method="per_token", rh=False, asym=False, precond=False)
        src = _generate_half_tensor(cfg, dtype=torch.float16)
        scale_id = 0x5100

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
            signs=None,
            perm=None,
            num_threads=cfg["num_threads"],
        )
        kvweave_quant.clear_scales_for_id(scale_id)
        scales = kvweave_quant.get_scales_for_id(scale_id)
        # After clear, the scale blob is either empty or a 4-byte header with count=0
        import struct
        if len(scales) > 0:
            count = struct.unpack_from(">I", scales, 0)[0] if len(scales) >= 4 else -1
            assert count == 0, f"scales count should be 0 after clear, got {count}"

    def test_set_then_dequantize(self):
        """set_scales_for_id restores scales for correct dequantization."""
        cfg = build_quant_cfg(qbit=8, scaling_method="per_token", rh=False, asym=False, precond=False)
        src = _generate_half_tensor(cfg, dtype=torch.float16)
        q_id = 0x5200
        dq_id = 0x5201

        quantized = kvweave_quant.quantize_kvcache(
            src,
            scale_id=q_id,
            qbit=cfg["qbit"],
            blocks_num=cfg["blocks_num"],
            block_size=cfg["block_size"],
            head_num=cfg["head_num"],
            head_dim=cfg["head_dim"],
            rh=cfg["rh"],
            asym=cfg["asym"],
            scaling_method=cfg["scaling_method"],
            signs=None,
            perm=None,
            num_threads=cfg["num_threads"],
        )
        scales_bytes = kvweave_quant.get_scales_for_id(q_id)
        kvweave_quant.clear_scales_for_id(q_id)

        kvweave_quant.set_scales_for_id(dq_id, scales_bytes)
        restored = kvweave_quant.dequantize_kvcache(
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
            output_dtype=torch.float16,
            signs=None,
            perm=None,
            num_threads=cfg["num_threads"],
        )
        kvweave_quant.clear_scales_for_id(dq_id)

        diff = (restored.float() - src.float()).abs()
        max_err = diff.max().item()
        print(f"ACC | set_then_dequant | max_err={max_err:.6f}")
        assert max_err < _THRESHOLDS[8]["max_err"]

    def test_scale_ids_independent(self):
        """Different scale_ids produce separate scale entries."""
        cfg = build_quant_cfg(qbit=8, scaling_method="per_token", rh=False, asym=False, precond=False)
        src1 = _generate_half_tensor(cfg, dtype=torch.float16, seed=1)
        src2 = _generate_half_tensor(cfg, dtype=torch.float16, seed=2)
        id1, id2 = 0x6000, 0x6001

        kvweave_quant.quantize_kvcache(
            src1, scale_id=id1, qbit=cfg["qbit"],
            blocks_num=cfg["blocks_num"], block_size=cfg["block_size"],
            head_num=cfg["head_num"], head_dim=cfg["head_dim"],
            rh=cfg["rh"], asym=cfg["asym"], scaling_method=cfg["scaling_method"],
            signs=None, perm=None, num_threads=cfg["num_threads"],
        )
        kvweave_quant.quantize_kvcache(
            src2, scale_id=id2, qbit=cfg["qbit"],
            blocks_num=cfg["blocks_num"], block_size=cfg["block_size"],
            head_num=cfg["head_num"], head_dim=cfg["head_dim"],
            rh=cfg["rh"], asym=cfg["asym"], scaling_method=cfg["scaling_method"],
            signs=None, perm=None, num_threads=cfg["num_threads"],
        )

        s1 = kvweave_quant.get_scales_for_id(id1)
        s2 = kvweave_quant.get_scales_for_id(id2)
        assert s1 != s2, "different inputs should produce different scales"
        kvweave_quant.clear_scales_for_id(id1)
        kvweave_quant.clear_scales_for_id(id2)


@requires_xpu
class TestL1QuantRoundtripXPU:
    """XPU (SYCL) roundtrip accuracy, mirroring TestL1QuantRoundtrip via kvweave_quant_xpu (no scale_id table or thread sweep)."""

    @pytest.mark.parametrize("qbit", [4], ids=["4bit"])
    @pytest.mark.parametrize("scaling_method", ["per_tensor", "per_token", "per_channel"])
    @pytest.mark.parametrize("rh_precond", [(False, False), (True, False), (True, True)],
                             ids=["no_rh", "rh_no_precond", "rh_precond"])
    @pytest.mark.parametrize("asym", [False, True], ids=["sym", "asym"])
    def test_roundtrip_fp16(self, qbit, scaling_method, rh_precond, asym):
        """Roundtrip accuracy for fp16 input."""
        rh, precond = rh_precond
        cfg = build_quant_cfg(
            qbit=qbit, scaling_method=scaling_method,
            rh=rh, asym=asym, precond=precond,
        )
        src = _generate_half_tensor(cfg, dtype=torch.float16)

        _, restored = quant_dequant_roundtrip_xpu(src, cfg)

        diff = (restored.float().cpu() - src.float()).abs()
        max_err = diff.max().item()
        mean_err = diff.mean().item()

        print(
            f"ACC | xpu qbit={qbit} scaling={scaling_method} "
            f"rh={rh} precond={precond} asym={asym} dtype=fp16 | "
            f"max_err={max_err:.6f} mean_err={mean_err:.6f}"
        )

        tol = _THRESHOLDS[qbit]
        assert max_err < tol["max_err"], f"max_err={max_err} exceeds {tol['max_err']}"
        assert mean_err < tol["mean_err"], f"mean_err={mean_err} exceeds {tol['mean_err']}"

    @pytest.mark.parametrize("qbit", [4], ids=["4bit"])
    @pytest.mark.parametrize("scaling_method", ["per_tensor", "per_token", "per_channel"])
    @pytest.mark.parametrize("rh_precond", [(False, False), (True, False), (True, True)],
                             ids=["no_rh", "rh_no_precond", "rh_precond"])
    @pytest.mark.parametrize("asym", [False, True], ids=["sym", "asym"])
    def test_roundtrip_bf16(self, qbit, scaling_method, rh_precond, asym):
        """Roundtrip accuracy for bf16 input."""
        rh, precond = rh_precond
        cfg = build_quant_cfg(
            qbit=qbit, scaling_method=scaling_method,
            rh=rh, asym=asym, precond=precond,
        )
        src = _generate_half_tensor(cfg, dtype=torch.bfloat16)

        _, restored = quant_dequant_roundtrip_xpu(src, cfg)

        diff = (restored.float().cpu() - src.float()).abs()
        max_err = diff.max().item()
        mean_err = diff.mean().item()

        print(
            f"ACC | xpu qbit={qbit} scaling={scaling_method} "
            f"rh={rh} precond={precond} asym={asym} dtype=bf16 | "
            f"max_err={max_err:.6f} mean_err={mean_err:.6f}"
        )

        tol = _THRESHOLDS[qbit]
        assert max_err < tol["max_err"], f"max_err={max_err} exceeds {tol['max_err']}"
        assert mean_err < tol["mean_err"], f"mean_err={mean_err} exceeds {tol['mean_err']}"

    def test_zero_tensor_roundtrip(self):
        """All-zero input produces all-zero (or near-zero) output."""
        cfg = build_quant_cfg(qbit=8, scaling_method="per_token", rh=False, asym=False, precond=False)
        element_count = cfg["blocks_num"] * cfg["block_size"] * cfg["head_num"] * cfg["head_dim"]
        src = torch.zeros(element_count, dtype=torch.float16)

        _, restored = quant_dequant_roundtrip_xpu(src, cfg)

        max_err = restored.cpu().abs().max().item()
        print(f"ACC | xpu zero_tensor qbit=8 | max_err={max_err:.6f}")
        assert max_err < 1e-6

    @pytest.mark.parametrize("blocks_num", [1, 4, 8], ids=["1block", "4blocks", "8blocks"])
    def test_multiple_blocks(self, blocks_num):
        """Verify accuracy across different block counts."""
        chunk_tokens = blocks_num * PROD_BLOCK_SIZE
        cfg = build_quant_cfg(
            qbit=4, scaling_method="per_channel",
            rh=True, asym=True, precond=True,
            chunk_tokens=chunk_tokens, blocks_num=blocks_num,
        )
        src = _generate_half_tensor(cfg, dtype=torch.float16)

        _, restored = quant_dequant_roundtrip_xpu(src, cfg)

        diff = (restored.float().cpu() - src.float()).abs()
        max_err = diff.max().item()
        mean_err = diff.mean().item()
        print(
            f"ACC | xpu blocks_num={blocks_num} chunk_tokens={chunk_tokens} | "
            f"max_err={max_err:.6f} mean_err={mean_err:.6f}"
        )
        assert max_err < _THRESHOLDS[4]["max_err"]


def _parse_scale_entries(blob: bytes) -> torch.Tensor:
    """One count-prefixed scale segment -> [count, 2] (scale, zp)."""
    (count,) = struct.unpack_from("<I", blob, 0)
    out = torch.empty(count, 2, dtype=torch.float32)
    for k in range(count):
        idx, scale, zp = struct.unpack_from("<Iff", blob, 4 + 12 * k)
        assert idx < count
        out[idx, 0], out[idx, 1] = scale, zp
    return out


class TestL1FusedDirectQuant:
    """kvweave_serialize_fused_chunk_direct vs per-(layer, head) quantize_kvcache.

    Production geometry: each unit's tokens x head_dim slice of the fused
    [layers, tokens, 2*kv_heads*head_dim] tensor must quantize exactly as the
    single-plane kernel does on that slice.
    """

    _LAYERS = 2
    _HEAD_NUM = 2 * PROD_NUM_KV_HEADS

    @staticmethod
    def _quant_unit(device, unit_src, qbit, scaling_method, rh, signs, perm):
        tokens = unit_src.shape[0]
        if device == "cpu":
            scale_id = 0x7F00
            q = kvweave_quant.quantize_kvcache(
                unit_src.reshape(-1), scale_id=scale_id, qbit=qbit,
                blocks_num=1, block_size=tokens, head_num=1, head_dim=PROD_HEAD_DIM,
                rh=rh, asym=True, scaling_method=scaling_method,
                signs=signs, perm=perm, num_threads=0,
            )
            scales = kvweave_quant.get_scales_for_id(scale_id)
            kvweave_quant.clear_scales_for_id(scale_id)
            return q.view(torch.uint8).reshape(-1), scales
        q, scales = kvweave_quant_xpu.quantize_kvcache(
            unit_src.reshape(-1).to("xpu"), qbit, 1, tokens, 1, PROD_HEAD_DIM,
            rh, True, scaling_method, signs, perm,
        )
        return q.cpu().view(torch.uint8).reshape(-1), scales

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("qbit", [4, 8], ids=["4bit", "8bit"])
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    @pytest.mark.parametrize("rh", [False, True], ids=["no_rh", "rh"])
    def test_direct_matches_per_unit_quantize(self, device, qbit, scaling_method, rh):
        native = kvweave_quant if device == "cpu" else kvweave_quant_xpu
        tokens = PROD_CHUNK_TOKENS
        hidden = self._HEAD_NUM * PROD_HEAD_DIM
        g = torch.Generator().manual_seed(11)
        x = (torch.randn(self._LAYERS, tokens, hidden, generator=g) * 0.05).to(torch.float16)
        signs = perm = None
        if rh:
            n = PROD_HEAD_DIM
            signs, perm = generate_preconditioning(n)

        header = b"L1FD"
        payload = bytes(native.kvweave_serialize_fused_chunk_direct(
            x, header, qbit, self._HEAD_NUM, PROD_HEAD_DIM,
            rh=rh, asym=True, scaling_method=scaling_method,
            signs=signs, perm=perm, num_threads=0,
        ))
        off = len(header)
        (scale_len,) = struct.unpack_from(">I", payload, off)
        off += 4
        blob, q_all = payload[off:off + scale_len], payload[off + scale_len:]
        q_all = torch.frombuffer(bytearray(q_all), dtype=torch.uint8)

        units = self._LAYERS * self._HEAD_NUM
        unit_q = q_all.numel() // units
        seg = len(blob) // units
        split = x.reshape(self._LAYERS, tokens, self._HEAD_NUM, PROD_HEAD_DIM).permute(0, 2, 1, 3)
        worst_mismatch = 0.0
        for u in range(units):
            ref_q, ref_scales = self._quant_unit(
                device, split[u // self._HEAD_NUM, u % self._HEAD_NUM].contiguous(),
                qbit, scaling_method, rh, signs, perm,
            )
            assert ref_q.numel() == unit_q
            # ~1 ulp drift allowed: default builds use a fast fp-model.
            torch.testing.assert_close(
                _parse_scale_entries(blob[u * seg:(u + 1) * seg]),
                _parse_scale_entries(ref_scales), rtol=1e-5, atol=1e-6)
            got = q_all[u * unit_q:(u + 1) * unit_q]
            worst_mismatch = max(worst_mismatch, (got != ref_q).float().mean().item())
        print(f"ACC | fused_direct device={device} qbit={qbit} scaling={scaling_method} "
              f"rh={rh} | worst_q_mismatch={worst_mismatch:.6f}")
        assert worst_mismatch < 1e-2

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("qbit", [4, 8], ids=["4bit", "8bit"])
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    @pytest.mark.parametrize("rh", [False, True], ids=["no_rh", "rh"])
    def test_direct_dequant_matches_per_unit_dequant(self, device, qbit, scaling_method, rh):
        """kvweave_dequantize_fused_chunk_direct vs per-unit dequant + head merge,
        at production geometry."""
        native = kvweave_quant if device == "cpu" else kvweave_quant_xpu
        tokens = PROD_CHUNK_TOKENS
        hidden = self._HEAD_NUM * PROD_HEAD_DIM
        g = torch.Generator().manual_seed(12)
        x = (torch.randn(self._LAYERS, tokens, hidden, generator=g) * 0.05).to(torch.float16)
        signs = perm = None
        if rh:
            signs, perm = generate_preconditioning(PROD_HEAD_DIM)

        header = b"L1FD"
        payload = bytes(native.kvweave_serialize_fused_chunk_direct(
            x, header, qbit, self._HEAD_NUM, PROD_HEAD_DIM,
            rh=rh, asym=True, scaling_method=scaling_method,
            signs=signs, perm=perm, num_threads=0,
        ))
        off = len(header)
        (scale_len,) = struct.unpack_from(">I", payload, off)
        off += 4
        blob = payload[off:off + scale_len]
        q = torch.frombuffer(bytearray(payload[off + scale_len:]), dtype=torch.int8)

        units = self._LAYERS * self._HEAD_NUM
        restored = native.kvweave_dequantize_chunk_state(
            q, blob, units, tokens, PROD_HEAD_DIM, qbit=qbit, blocks_num=1,
            block_size=tokens, head_num=self._HEAD_NUM, head_dim=PROD_HEAD_DIM,
            rh=rh, asym=True, scaling_method=scaling_method,
            output_dtype=torch.float16, signs=signs, perm=perm, num_threads=0,
        )
        expected = (
            restored.view(self._LAYERS, self._HEAD_NUM, tokens, PROD_HEAD_DIM)
            .permute(0, 2, 1, 3)
            .reshape_as(x)
        )
        dst = torch.empty_like(x)
        native.kvweave_dequantize_fused_chunk_direct(
            q, blob, dst, self._LAYERS, tokens, self._HEAD_NUM, PROD_HEAD_DIM, qbit,
            rh=rh, asym=True, scaling_method=scaling_method,
            signs=signs, perm=perm, num_threads=0,
        )
        assert torch.equal(dst, expected)
        diff = (dst.float() - x.float()).abs()
        print(f"ACC | fused_direct_dequant device={device} qbit={qbit} scaling={scaling_method} "
              f"rh={rh} | max_err={diff.max().item():.6f} mean_err={diff.mean().item():.6f}")
        assert diff.max().item() < _THRESHOLDS[qbit]["max_err"]
        assert diff.mean().item() < _THRESHOLDS[qbit]["mean_err"]


class TestL1Fp8Input:
    """fp8 (e4m3fn / e5m2) KV input, as vLLM ``--kv-cache-dtype fp8`` hands it over, on the production attention configs.

    The kernels widen an fp8 element to float exactly, so an fp8 tensor and the fp32 tensor holding the same values must give the
    same quantized bytes and scales; an fp8 output is the float result rounded to nearest even -- the same as casting the fp32 output
    (not the fp16 one: that would round twice).  The error against the fp8 source is then the 4-bit quantization error of these values."""

    _CONFIGS = [("per_channel", True), ("per_token", True), ("per_token", False)]      # (scaling, rh): attention, Mamba-style
    _MAX_ERR, _MEAN_ERR = 0.10, 0.02

    @staticmethod
    def _values(fp8, seed):
        g = torch.Generator().manual_seed(seed)
        return (torch.randn(PROD_CHUNK_TOKENS * PROD_NUM_KV_HEADS * PROD_HEAD_DIM, generator=g) * 0.05).clamp(-0.3, 0.3).to(fp8)

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("fp8", FP8_DTYPES)
    @pytest.mark.parametrize("scaling_method,rh", _CONFIGS)
    def test_plane_roundtrip(self, device, fp8, scaling_method, rh):
        cfg = build_quant_cfg(qbit=4, scaling_method=scaling_method, rh=rh, asym=True, precond=rh)
        x8 = self._values(fp8, seed=21)
        x32 = x8.float()
        roundtrip = quant_dequant_roundtrip if device == "cpu" else quant_dequant_roundtrip_xpu
        q8, r8 = roundtrip(x8, cfg)
        q32, r32 = roundtrip(x32, cfg)
        assert r8.dtype == fp8
        assert torch.equal(q8.cpu().view(torch.uint8), q32.cpu().view(torch.uint8))
        assert torch.equal(r8.cpu().float(), r32.cpu().to(fp8).float())          # by value: a kernel may write -0 for +0
        diff = (r8.float().cpu() - x8.float()).abs()
        print(f"ACC | fp8_plane device={device} {fp8} scaling={scaling_method} rh={rh} | "
              f"max_err={diff.max().item():.6f} mean_err={diff.mean().item():.6f}")
        assert diff.max().item() < self._MAX_ERR and diff.mean().item() < self._MEAN_ERR

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("fp8", FP8_DTYPES)
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    def test_fused_direct_roundtrip(self, device, fp8, scaling_method):
        """Fused K|V direct kernels: payload equal to the fp32 one of the same values, fp8 output equal to the cast fp32 one."""
        native = kvweave_quant if device == "cpu" else kvweave_quant_xpu
        layers, tokens, head_num = 2, PROD_CHUNK_TOKENS, 2 * PROD_NUM_KV_HEADS
        g = torch.Generator().manual_seed(22)
        x8 = (torch.randn(layers, tokens, head_num * PROD_HEAD_DIM, generator=g) * 0.05).clamp(-0.3, 0.3).to(fp8)
        x32 = x8.float()
        signs, perm = generate_preconditioning(PROD_HEAD_DIM)
        kw = dict(rh=True, asym=True, scaling_method=scaling_method, signs=signs, perm=perm, num_threads=0)

        def serialize(x):
            return bytes(native.kvweave_serialize_fused_chunk_direct(
                x if device == "cpu" else x.to("xpu"), b"L1F8", 4, head_num, PROD_HEAD_DIM, **kw))

        payload = serialize(x8)
        assert payload == serialize(x32)
        (scale_len,) = struct.unpack_from(">I", payload, 4)
        blob, q = payload[8:8 + scale_len], torch.frombuffer(bytearray(payload[8 + scale_len:]), dtype=torch.int8)

        def dequantize(dtype):
            dst = torch.empty(layers, tokens, head_num * PROD_HEAD_DIM, dtype=dtype)
            native.kvweave_dequantize_fused_chunk_direct(
                q, blob, dst, layers, tokens, head_num, PROD_HEAD_DIM, 4, **kw)
            return dst

        r8, r32 = dequantize(fp8), dequantize(torch.float32)
        assert torch.equal(r8.float(), r32.to(fp8).float())
        diff = (r8.float() - x8.float()).abs()
        print(f"ACC | fp8_fused_direct device={device} {fp8} scaling={scaling_method} | "
              f"max_err={diff.max().item():.6f} mean_err={diff.mean().item():.6f}")
        assert diff.max().item() < self._MAX_ERR and diff.mean().item() < self._MEAN_ERR
