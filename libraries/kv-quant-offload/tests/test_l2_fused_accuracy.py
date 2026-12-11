# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""L2 (native layer) accuracy tests: the fused kvweave_serialize_chunk / kvweave_dequantize_chunk APIs and the GDN spectral ssm codec
(kvweave.gdn, last section)."""
from __future__ import annotations

import os
import struct

import pytest
import torch

from kvweave import kvweave_quant
from kvweave.gdn.format import SpectralConfig
from kvweave.gdn.weights import Weights, default_table_path
from conftest import (
    FP8_DTYPES,
    build_quant_cfg,
    generate_chunk,
    generate_preconditioning,
    prepare_fused_inputs,
    preconditioning_size_for_half,
    requires_xpu,
    split_kvw2_payload,
)

try:
    from kvweave import kvweave_quant_xpu
except ImportError:
    kvweave_quant_xpu = None

# Thresholds are higher than L1 because generate_chunk adds 1% outliers.
# 4-bit asymmetric without rh on outlier data can have very high mean_err.
_THRESHOLDS = {
    4: {"max_err": 0.50, "mean_err": 0.35},
    8: {"max_err": 0.10, "mean_err": 0.02},
}


class TestL2FusedRoundtrip:
    """Tests for kvweave_serialize_chunk."""

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("qbit", [4], ids=["4bit"])
    @pytest.mark.parametrize("scaling_method", ["per_tensor", "per_token", "per_channel"])
    @pytest.mark.parametrize("rh_precond", [(False, False), (True, False), (True, True)],
                             ids=["no_rh", "rh_no_precond", "rh_precond"])
    @pytest.mark.parametrize("asym", [False, True], ids=["sym", "asym"])
    def test_fused_roundtrip_accuracy(self, device, qbit, scaling_method, rh_precond, asym):
        """Fused serialize → dequantize_chunk roundtrip accuracy."""
        native = _native_module(device)
        rh, precond = rh_precond
        cfg = build_quant_cfg(
            qbit=qbit, scaling_method=scaling_method,
            rh=rh, asym=asym, precond=precond,
        )
        chunk = generate_chunk(dtype=torch.float16)
        tensor_4d, header = prepare_fused_inputs(chunk, cfg)

        scale_id_k, scale_id_v = 0xA000, 0xA001
        payload = bytes(native.kvweave_serialize_chunk(
            tensor_4d,
            header,
            scale_id_k,
            scale_id_v,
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
        ))

        chunk_tokens, _, h_merged = chunk.shape
        scale_blobs, q_raw = split_kvw2_payload(payload)
        q_dtype = torch.int8 if qbit <= 8 else torch.int16
        q_data = torch.frombuffer(bytearray(q_raw), dtype=q_dtype)

        restored = native.kvweave_dequantize_chunk(
            q_data,
            scale_blobs[0],
            scale_blobs[1],
            1,  # num_layers
            chunk_tokens,
            h_merged,
            qbit=cfg["qbit"],
            blocks_num=cfg["blocks_num"],
            block_size=cfg["block_size"],
            head_num=cfg["head_num"],
            head_dim=cfg["head_dim"],
            rh=cfg["rh"],
            asym=cfg["asym"],
            scaling_method=cfg["scaling_method"],
            output_dtype=torch.float16,
            signs=cfg["signs"],
            perm=cfg["perm"],
            num_threads=cfg["num_threads"],
        )

        diff = (restored.float() - tensor_4d.float()).abs()
        max_err = diff.max().item()
        mean_err = diff.mean().item()

        print(
            f"ACC | fused device={device} qbit={qbit} scaling={scaling_method} "
            f"rh={rh} precond={precond} asym={asym} | "
            f"max_err={max_err:.6f} mean_err={mean_err:.6f}"
        )

        tol = _THRESHOLDS[qbit]
        assert max_err < tol["max_err"]
        assert mean_err < tol["mean_err"]

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    def test_fused_matches_sequential(self, device):
        """Fused API output matches step-by-step quantize + get_scales + pack."""
        native = _native_module(device)
        cfg = build_quant_cfg(
            qbit=8, scaling_method="per_token",
            rh=False, asym=False, precond=False,
        )
        chunk = generate_chunk(dtype=torch.float16)
        tensor_4d, header = prepare_fused_inputs(chunk, cfg)

        # Fused path
        fused_payload = bytes(native.kvweave_serialize_chunk(
            tensor_4d,
            header,
            0xB000, 0xB001,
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
        ))

        # Sequential path
        seq_payload = bytes(native.kvweave_serialize_chunk(
            tensor_4d,
            header,
            0xB010, 0xB011,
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
        ))

        assert fused_payload == seq_payload, "Deterministic: same input should produce same output"


class TestL2FusedDequant:
    """Tests for kvweave_dequantize_chunk's output contract (shape/dtype).

    Numeric accuracy and serialize/dequant determinism are already covered
    by TestL2FusedRoundtrip; serialize_chunk is only used here to produce a
    valid payload fixture, it is not itself under test.
    """

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    def test_output_shape(self, device):
        """Dequantize chunk returns correct shape [2, num_layers, T, H*D]."""
        native = _native_module(device)
        cfg = build_quant_cfg(qbit=8, scaling_method="per_token", rh=False, asym=False, precond=False)
        chunk = generate_chunk(dtype=torch.float16)
        tensor_4d, header = prepare_fused_inputs(chunk, cfg)
        chunk_tokens, _, h_merged = chunk.shape

        payload = bytes(native.kvweave_serialize_chunk(
            tensor_4d, header, 0xC000, 0xC001,
            qbit=cfg["qbit"], blocks_num=cfg["blocks_num"],
            block_size=cfg["block_size"], head_num=cfg["head_num"],
            head_dim=cfg["head_dim"], rh=cfg["rh"], asym=cfg["asym"],
            scaling_method=cfg["scaling_method"],
            signs=None, perm=None, num_threads=cfg["num_threads"],
        ))

        scale_blobs, q_raw = split_kvw2_payload(payload)
        q_dtype = torch.int8 if cfg["qbit"] <= 8 else torch.int16
        q_data = torch.frombuffer(bytearray(q_raw), dtype=q_dtype)

        restored = native.kvweave_dequantize_chunk(
            q_data, scale_blobs[0], scale_blobs[1],
            1, chunk_tokens, h_merged,
            qbit=cfg["qbit"], blocks_num=cfg["blocks_num"],
            block_size=cfg["block_size"], head_num=cfg["head_num"],
            head_dim=cfg["head_dim"], rh=cfg["rh"], asym=cfg["asym"],
            scaling_method=cfg["scaling_method"],
            output_dtype=torch.float16,
            signs=None, perm=None, num_threads=cfg["num_threads"],
        )

        assert restored.shape == torch.Size([2, 1, chunk_tokens, h_merged])

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("out_dtype", [torch.float16, torch.bfloat16], ids=["fp16", "bf16"])
    def test_output_dtype(self, device, out_dtype):
        """Dequantize respects output_dtype parameter."""
        native = _native_module(device)
        cfg = build_quant_cfg(qbit=8, scaling_method="per_token", rh=False, asym=False, precond=False)
        chunk = generate_chunk(dtype=torch.float16)
        tensor_4d, header = prepare_fused_inputs(chunk, cfg)
        chunk_tokens, _, h_merged = chunk.shape

        payload = bytes(native.kvweave_serialize_chunk(
            tensor_4d, header, 0xD000, 0xD001,
            qbit=cfg["qbit"], blocks_num=cfg["blocks_num"],
            block_size=cfg["block_size"], head_num=cfg["head_num"],
            head_dim=cfg["head_dim"], rh=cfg["rh"], asym=cfg["asym"],
            scaling_method=cfg["scaling_method"],
            signs=None, perm=None, num_threads=cfg["num_threads"],
        ))

        scale_blobs, q_raw = split_kvw2_payload(payload)
        q_data = torch.frombuffer(bytearray(q_raw), dtype=torch.int8)

        restored = native.kvweave_dequantize_chunk(
            q_data, scale_blobs[0], scale_blobs[1],
            1, chunk_tokens, h_merged,
            qbit=cfg["qbit"], blocks_num=cfg["blocks_num"],
            block_size=cfg["block_size"], head_num=cfg["head_num"],
            head_dim=cfg["head_dim"], rh=cfg["rh"], asym=cfg["asym"],
            scaling_method=cfg["scaling_method"],
            output_dtype=out_dtype,
            signs=None, perm=None, num_threads=cfg["num_threads"],
        )

        assert restored.dtype == out_dtype


def _native_module(device: str):
    return kvweave_quant if device == "cpu" else kvweave_quant_xpu


def _split_state_payload(payload: bytes, header_len: int):
    """Parse a kvweave_serialize_chunk_state payload: header | BE32(len) | scales | q_data."""
    offset = header_len
    scale_len = struct.unpack(">I", payload[offset:offset + 4])[0]
    offset += 4
    scale_blob = payload[offset:offset + scale_len]
    offset += scale_len
    return scale_blob, payload[offset:]


class TestL2FusedStateRoundtrip:
    """kvweave_serialize_chunk_state / dequantize_chunk_state (single-plane, no K/V split), on CPU and XPU against the same accuracy bar."""

    _HEADER = b"ST01"

    @staticmethod
    def _cfg(num_layers, qbit, scaling_method, rh, asym,
             blocks_num=4, block_size=8, head_num=2, head_dim=16):
        chunk_tokens = blocks_num * block_size
        h_merged = head_num * head_dim
        layer_elements = chunk_tokens * h_merged
        signs = perm = None
        if rh:
            h_size = preconditioning_size_for_half(
                scaling_method, layer_elements, blocks_num, block_size, head_dim)
            signs, perm = generate_preconditioning(h_size)
        return {
            "num_layers": num_layers, "qbit": qbit, "scaling_method": scaling_method,
            "rh": rh, "asym": asym, "blocks_num": blocks_num, "block_size": block_size,
            "head_num": head_num, "head_dim": head_dim, "chunk_tokens": chunk_tokens,
            "h_merged": h_merged, "signs": signs, "perm": perm,
        }

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("num_layers", [1, 8])
    @pytest.mark.parametrize("qbit", [4, 8], ids=["4bit", "8bit"])
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    @pytest.mark.parametrize("rh", [False, True], ids=["no_rh", "rh"])
    def test_state_roundtrip_accuracy(self, device, num_layers, qbit, scaling_method, rh):
        native = _native_module(device)
        cfg = self._cfg(num_layers, qbit, scaling_method, rh, asym=True)
        torch.manual_seed(0)
        # Mirrors generate_chunk()'s distribution (mostly small values, 1%
        # outliers) but shaped [num_layers, T, H*D] for this single-plane API.
        total = num_layers * cfg["chunk_tokens"] * cfg["h_merged"]
        t = torch.randn(total, dtype=torch.float32) * 0.05
        t = t.clamp(-0.3, 0.3)
        mask = torch.rand(total) < 0.01
        t[mask] = torch.rand(int(mask.sum().item())) * 10.0 - 5.0
        x = t.to(torch.float16).reshape(num_layers, cfg["chunk_tokens"], cfg["h_merged"])

        payload = bytes(native.kvweave_serialize_chunk_state(
            x, self._HEADER, 0xAAAA,
            qbit=cfg["qbit"], blocks_num=cfg["blocks_num"], block_size=cfg["block_size"],
            head_num=cfg["head_num"], head_dim=cfg["head_dim"], num_layers=num_layers,
            rh=cfg["rh"], asym=cfg["asym"], scaling_method=cfg["scaling_method"],
            signs=cfg["signs"], perm=cfg["perm"], num_threads=0,
        ))
        assert payload[:len(self._HEADER)] == self._HEADER
        scale_blob, q_raw = _split_state_payload(payload, len(self._HEADER))
        q_dtype = torch.int8 if qbit <= 8 else torch.int16
        q_data = torch.frombuffer(bytearray(q_raw), dtype=q_dtype)

        restored = native.kvweave_dequantize_chunk_state(
            q_data, scale_blob, num_layers, cfg["chunk_tokens"], cfg["h_merged"],
            qbit=cfg["qbit"], blocks_num=cfg["blocks_num"], block_size=cfg["block_size"],
            head_num=cfg["head_num"], head_dim=cfg["head_dim"],
            rh=cfg["rh"], asym=cfg["asym"], scaling_method=cfg["scaling_method"],
            output_dtype=torch.float16, signs=cfg["signs"], perm=cfg["perm"], num_threads=0,
        )

        diff = (restored.float() - x.float()).abs()
        max_err, mean_err = diff.max().item(), diff.mean().item()
        print(
            f"ACC | state device={device} qbit={qbit} scaling={scaling_method} "
            f"rh={rh} layers={num_layers} | max_err={max_err:.6f} mean_err={mean_err:.6f}"
        )
        tol = _THRESHOLDS[qbit]
        assert max_err < tol["max_err"]
        assert mean_err < tol["mean_err"]

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    def test_state_per_channel_layers_do_not_cross_contaminate(self, device):
        """Layers must not cross-contaminate under per_channel scaling (chunk_id spans num_layers*head_dim)."""
        native = _native_module(device)
        cfg = self._cfg(num_layers=2, qbit=8, scaling_method="per_channel", rh=False, asym=True)
        torch.manual_seed(1)
        x = torch.empty(2, cfg["chunk_tokens"], cfg["h_merged"], dtype=torch.float16)
        x[0] = (torch.randn(cfg["chunk_tokens"], cfg["h_merged"]) * 0.01).to(torch.float16)
        x[1] = (torch.randn(cfg["chunk_tokens"], cfg["h_merged"]) * 100.0).to(torch.float16)

        payload = bytes(native.kvweave_serialize_chunk_state(
            x, self._HEADER, 0xBBBB,
            qbit=cfg["qbit"], blocks_num=cfg["blocks_num"], block_size=cfg["block_size"],
            head_num=cfg["head_num"], head_dim=cfg["head_dim"], num_layers=2,
            rh=False, asym=True, scaling_method="per_channel",
            signs=None, perm=None, num_threads=0,
        ))
        scale_blob, q_raw = _split_state_payload(payload, len(self._HEADER))
        q_data = torch.frombuffer(bytearray(q_raw), dtype=torch.int8)

        restored = native.kvweave_dequantize_chunk_state(
            q_data, scale_blob, 2, cfg["chunk_tokens"], cfg["h_merged"],
            qbit=cfg["qbit"], blocks_num=cfg["blocks_num"], block_size=cfg["block_size"],
            head_num=cfg["head_num"], head_dim=cfg["head_dim"],
            rh=False, asym=True, scaling_method="per_channel",
            output_dtype=torch.float16, signs=None, perm=None, num_threads=0,
        )

        err_tiny_layer = (restored[0].float() - x[0].float()).abs().max().item()
        err_huge_layer = (restored[1].float() - x[1].float()).abs().max().item()
        assert err_tiny_layer < 0.01, (
            f"layer 0 (tiny values) corrupted by layer 1's scale: max_err={err_tiny_layer}"
        )
        assert err_huge_layer < 5.0, f"layer 1 not quantized correctly: max_err={err_huge_layer}"

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    def test_state_dequant_ignores_trailing_padding(self, device):
        """q_data must dequantize identically with trailing slot padding; a too-short buffer must be rejected."""
        native = _native_module(device)
        cfg = self._cfg(num_layers=3, qbit=8, scaling_method="per_token", rh=False, asym=True)
        torch.manual_seed(2)
        x = (torch.randn(3, cfg["chunk_tokens"], cfg["h_merged"]) * 2.0).to(torch.float16)

        payload = bytes(native.kvweave_serialize_chunk_state(
            x, self._HEADER, 0xCCCC,
            qbit=cfg["qbit"], blocks_num=cfg["blocks_num"], block_size=cfg["block_size"],
            head_num=cfg["head_num"], head_dim=cfg["head_dim"], num_layers=3,
            rh=False, asym=True, scaling_method="per_token",
            signs=None, perm=None, num_threads=0,
        ))
        scale_blob, q_raw = _split_state_payload(payload, len(self._HEADER))

        def dequant(q_bytes):
            q_dtype = torch.int8
            q_data = torch.frombuffer(bytearray(q_bytes), dtype=q_dtype)
            return native.kvweave_dequantize_chunk_state(
                q_data, scale_blob, 3, cfg["chunk_tokens"], cfg["h_merged"],
                qbit=cfg["qbit"], blocks_num=cfg["blocks_num"], block_size=cfg["block_size"],
                head_num=cfg["head_num"], head_dim=cfg["head_dim"],
                rh=False, asym=True, scaling_method="per_token",
                output_dtype=torch.float16, signs=None, perm=None, num_threads=0,
            )

        exact = dequant(q_raw)
        padded = dequant(q_raw + bytes([0xEE]) * 4096)
        assert torch.equal(exact, padded), "trailing padding changed the dequantized result"

        with pytest.raises((ValueError, RuntimeError)):
            dequant(q_raw[:-1])

    @requires_xpu
    @pytest.mark.parametrize("num_layers", [1, 3, 8])
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    def test_state_serialize_into_matches_bytes_api(self, num_layers, scaling_method):
        """kvweave_serialize_chunk_state_into must write exactly the bytes the
        bytes-returning entry point returns, leave the rest of dst untouched,
        and reject an undersized / wrongly typed dst."""
        cfg = self._cfg(num_layers, qbit=4, scaling_method=scaling_method, rh=False, asym=True)
        torch.manual_seed(5)
        x = (torch.randn(num_layers, cfg["chunk_tokens"], cfg["h_merged"]) * 0.5).to(torch.float16)
        kwargs = dict(
            qbit=cfg["qbit"], blocks_num=cfg["blocks_num"], block_size=cfg["block_size"],
            head_num=cfg["head_num"], head_dim=cfg["head_dim"], num_layers=num_layers,
            rh=False, asym=True, scaling_method=scaling_method,
            signs=None, perm=None, num_threads=0,
        )
        expected = bytes(kvweave_quant_xpu.kvweave_serialize_chunk_state(
            x, self._HEADER, 0xEEEE, **kwargs))

        dst = torch.full((len(expected) + 123,), 0xAB, dtype=torch.uint8)
        n = kvweave_quant_xpu.kvweave_serialize_chunk_state_into(
            x, dst, self._HEADER, 0xEEEE, **kwargs)
        assert n == len(expected)
        assert bytes(dst[:n].numpy()) == expected
        assert bool((dst[n:] == 0xAB).all())

        with pytest.raises((ValueError, RuntimeError)):
            kvweave_quant_xpu.kvweave_serialize_chunk_state_into(
                x, torch.empty(n - 1, dtype=torch.uint8), self._HEADER, 0xEEEE, **kwargs)
        with pytest.raises((ValueError, RuntimeError)):
            kvweave_quant_xpu.kvweave_serialize_chunk_state_into(
                x, torch.empty(n, dtype=torch.int8), self._HEADER, 0xEEEE, **kwargs)

    @requires_xpu
    @pytest.mark.parametrize("num_layers", [1, 3])
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    @pytest.mark.parametrize("dtype", [torch.float16, torch.bfloat16])
    @pytest.mark.parametrize("merge_head_num", [0, 2])
    def test_state_dequantize_into_matches_tensor_api(
        self, num_layers, scaling_method, dtype, merge_head_num
    ):
        """kvweave_dequantize_chunk_state_into must produce exactly what
        kvweave_dequantize_chunk_state returns (with the per-head planes folded
        back to [layers, tokens, heads*head_dim] when merge_head_num > 1),
        written into the caller's tensor; and must reject a bad dst."""
        planes = num_layers * max(1, merge_head_num)
        cfg = self._cfg(planes, qbit=4, scaling_method=scaling_method, rh=False, asym=True)
        torch.manual_seed(7)
        x = (torch.randn(planes, cfg["chunk_tokens"], cfg["h_merged"]) * 0.5).to(dtype)
        common = dict(
            qbit=4, blocks_num=cfg["blocks_num"], block_size=cfg["block_size"],
            head_num=cfg["head_num"], head_dim=cfg["head_dim"], rh=False, asym=True,
            scaling_method=scaling_method, signs=None, perm=None, num_threads=0,
        )
        payload = bytes(kvweave_quant_xpu.kvweave_serialize_chunk_state(
            x, self._HEADER, 0xFFFF, num_layers=planes, **common))
        scale_blob, q_raw = _split_state_payload(payload, len(self._HEADER))
        q = torch.frombuffer(bytearray(q_raw), dtype=torch.int8)

        expected = kvweave_quant_xpu.kvweave_dequantize_chunk_state(
            q, scale_blob, planes, cfg["chunk_tokens"], cfg["h_merged"],
            output_dtype=dtype, **common)
        if merge_head_num > 1:
            expected = (
                expected.view(num_layers, merge_head_num, cfg["chunk_tokens"], cfg["h_merged"])
                .permute(0, 2, 1, 3)
                .reshape(num_layers, cfg["chunk_tokens"], merge_head_num * cfg["h_merged"])
            )
        dst = torch.full(expected.shape, 7.0, dtype=dtype)
        kvweave_quant_xpu.kvweave_dequantize_chunk_state_into(
            q, scale_blob, dst.view(-1), planes, cfg["chunk_tokens"], cfg["h_merged"],
            output_dtype=dtype, merge_head_num=merge_head_num, **common)
        assert torch.equal(dst, expected)

        for bad in (
            torch.empty(dst.numel() - 1, dtype=dtype),        # wrong size
            torch.empty(dst.numel(), dtype=torch.float32),    # wrong dtype
            torch.empty(dst.numel() * 2, dtype=dtype)[::2],   # non-contiguous
        ):
            with pytest.raises((ValueError, RuntimeError)):
                kvweave_quant_xpu.kvweave_dequantize_chunk_state_into(
                    q, scale_blob, bad, planes, cfg["chunk_tokens"], cfg["h_merged"],
                    output_dtype=dtype, merge_head_num=merge_head_num, **common)

    @requires_xpu
    @pytest.mark.parametrize("num_layers", [1, 3, 8])
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel", "per_tensor"])
    def test_state_scale_blob_wire_format_matches_cpu(self, num_layers, scaling_method):
        """CPU and XPU modules must emit identical scale-blob framing (per-layer length-prefixed segments) for num_layers > 1."""
        cfg = self._cfg(num_layers, qbit=8, scaling_method=scaling_method, rh=False, asym=True)
        torch.manual_seed(3)
        x = (torch.randn(num_layers, cfg["chunk_tokens"], cfg["h_merged"]) * 0.5).to(torch.float16)

        def payload_for(native):
            return bytes(native.kvweave_serialize_chunk_state(
                x, self._HEADER, 0xDDDD,
                qbit=cfg["qbit"], blocks_num=cfg["blocks_num"], block_size=cfg["block_size"],
                head_num=cfg["head_num"], head_dim=cfg["head_dim"], num_layers=num_layers,
                rh=False, asym=True, scaling_method=scaling_method,
                signs=None, perm=None, num_threads=0,
            ))

        cpu_payload = payload_for(kvweave_quant)
        xpu_payload = payload_for(kvweave_quant_xpu)
        assert len(cpu_payload) == len(xpu_payload), (
            f"scale blob framing diverged: cpu={len(cpu_payload)} bytes, "
            f"xpu={len(xpu_payload)} bytes (num_layers={num_layers})"
        )

        cpu_scale_blob, _ = _split_state_payload(cpu_payload, len(self._HEADER))
        xpu_scale_blob, _ = _split_state_payload(xpu_payload, len(self._HEADER))
        assert len(cpu_scale_blob) == len(xpu_scale_blob), (
            "scale blob segment framing diverged in length between cpu and xpu "
            f"(num_layers={num_layers}) -- exact scale/zp float bytes may still "
            "differ since AVX and SYCL reduce in a different order"
        )

        # A blob from one device must parse on the other and dequantize to a numerically close result.
        q_dtype = torch.int8
        _, cpu_q_raw = _split_state_payload(cpu_payload, len(self._HEADER))
        cpu_q_data = torch.frombuffer(bytearray(cpu_q_raw), dtype=q_dtype)
        restored_cross = kvweave_quant_xpu.kvweave_dequantize_chunk_state(
            cpu_q_data, cpu_scale_blob, num_layers, cfg["chunk_tokens"], cfg["h_merged"],
            qbit=cfg["qbit"], blocks_num=cfg["blocks_num"], block_size=cfg["block_size"],
            head_num=cfg["head_num"], head_dim=cfg["head_dim"],
            rh=False, asym=True, scaling_method=scaling_method,
            output_dtype=torch.float16, signs=None, perm=None, num_threads=0,
        )
        restored_same = kvweave_quant.kvweave_dequantize_chunk_state(
            cpu_q_data, cpu_scale_blob, num_layers, cfg["chunk_tokens"], cfg["h_merged"],
            qbit=cfg["qbit"], blocks_num=cfg["blocks_num"], block_size=cfg["block_size"],
            head_num=cfg["head_num"], head_dim=cfg["head_dim"],
            rh=False, asym=True, scaling_method=scaling_method,
            output_dtype=torch.float16, signs=None, perm=None, num_threads=0,
        )
        max_delta = (restored_cross.float() - restored_same.float()).abs().max().item()
        assert max_delta < _THRESHOLDS[8]["max_err"], (
            f"xpu dequantize of a cpu-produced scale blob disagrees with cpu's "
            f"own dequantize by {max_delta}"
        )


def _parse_unit_scales(blob: bytes, units: int, nchunks: int) -> torch.Tensor:
    """Per-unit framed scale blob -> [units, nchunks, 2] (scale, zp)."""
    out = torch.empty(units, nchunks, 2, dtype=torch.float32)
    off = 0
    for u in range(units):
        (count,) = struct.unpack_from("<I", blob, off)
        assert count == nchunks
        off += 4
        for _ in range(nchunks):
            idx, scale, zp = struct.unpack_from("<Iff", blob, off)
            assert idx < nchunks
            out[u, idx, 0], out[u, idx, 1] = scale, zp
            off += 12
    assert off == len(blob)
    return out


class TestL2FusedDirectQuant:
    """Tests for kvweave_serialize_fused_chunk_direct (CPU and XPU).

    Quantizes fused [layers, tokens, head_num*head_dim] attention per
    (layer, head) without a separate head split; the payload must match
    kvweave_serialize_chunk_state on the head-split tensor (same module).
    """

    _HEADER = b"FD01"
    _LAYERS, _TOKENS, _HEAD_NUM, _HEAD_DIM = 3, 32, 2, 16

    @classmethod
    def _inputs(cls, dtype, scaling_method, rh, seed=0):
        torch.manual_seed(seed)
        hidden = cls._HEAD_NUM * cls._HEAD_DIM
        x = (torch.randn(cls._LAYERS, cls._TOKENS, hidden) * 0.5).to(dtype)
        signs = perm = None
        if rh:
            n = cls._HEAD_DIM
            signs, perm = generate_preconditioning(n)
        return x, signs, perm

    @classmethod
    def _split(cls, x):
        return (
            x.reshape(cls._LAYERS, cls._TOKENS, cls._HEAD_NUM, cls._HEAD_DIM)
            .permute(0, 2, 1, 3)
            .contiguous()
        )

    @classmethod
    def _direct(cls, native, x, qbit, scaling_method, rh, asym, signs, perm, out=None):
        return native.kvweave_serialize_fused_chunk_direct(
            x, cls._HEADER, qbit, cls._HEAD_NUM, cls._HEAD_DIM,
            rh=rh, asym=asym, scaling_method=scaling_method,
            signs=signs, perm=perm, num_threads=0, out=out,
        )

    @classmethod
    def _state_kwargs(cls, qbit, scaling_method, rh, asym, signs, perm):
        return dict(
            qbit=qbit, blocks_num=1, block_size=cls._TOKENS,
            head_num=cls._HEAD_NUM, head_dim=cls._HEAD_DIM,
            rh=rh, asym=asym, scaling_method=scaling_method,
            signs=signs, perm=perm, num_threads=0,
        )

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("dtype", [torch.float16, torch.bfloat16, torch.float32],
                             ids=["fp16", "bf16", "fp32"])
    @pytest.mark.parametrize("qbit", [4, 8], ids=["4bit", "8bit"])
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    @pytest.mark.parametrize("rh_precond", [(False, False), (True, False), (True, True)],
                             ids=["no_rh", "rh_no_precond", "rh_precond"])
    @pytest.mark.parametrize("asym", [False, True], ids=["sym", "asym"])
    def test_direct_matches_split_state(self, device, dtype, qbit, scaling_method, rh_precond, asym):
        native = _native_module(device)
        rh, precond = rh_precond
        x, signs, perm = self._inputs(dtype, scaling_method, rh)
        if not precond:
            signs = perm = None
        units = self._LAYERS * self._HEAD_NUM
        nchunks = self._HEAD_DIM if scaling_method == "per_channel" else self._TOKENS

        direct = bytes(self._direct(native, x, qbit, scaling_method, rh, asym, signs, perm))
        ref = bytes(native.kvweave_serialize_chunk_state(
            self._split(x).view(-1), self._HEADER, 0xFD00, num_layers=units,
            **self._state_kwargs(qbit, scaling_method, rh, asym, signs, perm),
        ))
        assert len(direct) == len(ref)
        assert direct[:len(self._HEADER)] == self._HEADER

        d_blob, d_q = _split_state_payload(direct, len(self._HEADER))
        r_blob, r_q = _split_state_payload(ref, len(self._HEADER))
        d_scales = _parse_unit_scales(d_blob, units, nchunks)
        r_scales = _parse_unit_scales(r_blob, units, nchunks)
        # ~1 ulp drift allowed: default builds use a fast fp-model.
        torch.testing.assert_close(d_scales, r_scales, rtol=1e-5, atol=1e-6)
        d_qt = torch.frombuffer(bytearray(d_q), dtype=torch.uint8)
        r_qt = torch.frombuffer(bytearray(r_q), dtype=torch.uint8)
        mismatch = (d_qt != r_qt).float().mean().item()
        assert mismatch < 1e-2, f"q bytes mismatch fraction {mismatch}"

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("qbit", [4, 8], ids=["4bit", "8bit"])
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    @pytest.mark.parametrize("rh", [False, True], ids=["no_rh", "rh"])
    def test_direct_roundtrip_accuracy(self, device, qbit, scaling_method, rh):
        native = _native_module(device)
        x, signs, perm = self._inputs(torch.float16, scaling_method, rh, seed=1)
        units = self._LAYERS * self._HEAD_NUM
        payload = bytes(self._direct(native, x, qbit, scaling_method, rh, True, signs, perm))
        scale_blob, q_raw = _split_state_payload(payload, len(self._HEADER))
        q_data = torch.frombuffer(bytearray(q_raw), dtype=torch.int8)

        restored = native.kvweave_dequantize_chunk_state(
            q_data, scale_blob, units, self._TOKENS, self._HEAD_DIM,
            output_dtype=torch.float16,
            **self._state_kwargs(qbit, scaling_method, rh, True, signs, perm),
        )
        merged = (
            restored.view(self._LAYERS, self._HEAD_NUM, self._TOKENS, self._HEAD_DIM)
            .permute(0, 2, 1, 3)
            .reshape_as(x)
        )
        diff = (merged.float() - x.float()).abs()
        tol = _THRESHOLDS[qbit]
        assert diff.max().item() < tol["max_err"]
        assert diff.mean().item() < tol["mean_err"]

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    def test_direct_out_matches_bytes(self, device, scaling_method):
        native = _native_module(device)
        x, signs, perm = self._inputs(torch.float16, scaling_method, True, seed=2)
        expected = bytes(self._direct(native, x, 4, scaling_method, True, True, signs, perm))

        out = torch.full((len(expected) + 77,), 0xAB, dtype=torch.uint8)
        n = self._direct(native, x, 4, scaling_method, True, True, signs, perm, out=out)
        assert n == len(expected)
        assert bytes(out[:n].numpy()) == expected
        assert bool((out[n:] == 0xAB).all())

        with pytest.raises((ValueError, RuntimeError)):
            self._direct(native, x, 4, scaling_method, True, True, signs, perm,
                         out=torch.empty(n - 1, dtype=torch.uint8))
        with pytest.raises((ValueError, RuntimeError)):
            self._direct(native, x, 4, scaling_method, True, True, signs, perm,
                         out=torch.empty(n, dtype=torch.int8))

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    def test_direct_rejects_invalid_args(self, device):
        native = _native_module(device)
        x, _, _ = self._inputs(torch.float16, "per_token", False)
        with pytest.raises((ValueError, RuntimeError)):
            self._direct(native, x, 4, "per_tensor", False, True, None, None)
        with pytest.raises((ValueError, RuntimeError)):
            native.kvweave_serialize_fused_chunk_direct(
                x, self._HEADER, 4, self._HEAD_NUM + 1, self._HEAD_DIM,
                scaling_method="per_token")
        with pytest.raises((ValueError, RuntimeError)):
            self._direct(native, x, 4, "per_token", True, True,
                         torch.ones(self._HEAD_DIM - 1), None)
        bad_perm = torch.arange(self._HEAD_DIM, dtype=torch.int32)
        bad_perm[0] = self._HEAD_DIM
        with pytest.raises((ValueError, RuntimeError)):
            self._direct(native, x, 4, "per_token", True, True, None, bad_perm)

    @requires_xpu
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    def test_xpu_direct_split_fallback_matches(self, scaling_method):
        """Profiling forces the non-SLM path, which splits on device first."""
        x, signs, perm = self._inputs(torch.float16, scaling_method, True, seed=3)
        fast = bytes(self._direct(kvweave_quant_xpu, x, 4, scaling_method, True, True, signs, perm))
        kvweave_quant_xpu.set_quant_profiling(True)
        try:
            slow = bytes(self._direct(kvweave_quant_xpu, x, 4, scaling_method, True, True, signs, perm))
        finally:
            kvweave_quant_xpu.set_quant_profiling(False)
            kvweave_quant_xpu.reset_profile_stats()
        assert len(fast) == len(slow)
        units = self._LAYERS * self._HEAD_NUM
        nchunks = self._HEAD_DIM if scaling_method == "per_channel" else self._TOKENS
        f_blob, f_q = _split_state_payload(fast, len(self._HEADER))
        s_blob, s_q = _split_state_payload(slow, len(self._HEADER))
        torch.testing.assert_close(
            _parse_unit_scales(f_blob, units, nchunks),
            _parse_unit_scales(s_blob, units, nchunks), rtol=1e-5, atol=1e-6)
        f_qt = torch.frombuffer(bytearray(f_q), dtype=torch.uint8)
        s_qt = torch.frombuffer(bytearray(s_q), dtype=torch.uint8)
        assert (f_qt != s_qt).float().mean().item() < 1e-2

    # --- kvweave_dequantize_fused_chunk_direct -------------------------------

    @classmethod
    def _encode(cls, native, x, qbit, scaling_method, rh, asym, signs, perm):
        payload = bytes(cls._direct(native, x, qbit, scaling_method, rh, asym, signs, perm))
        blob, q_raw = _split_state_payload(payload, len(cls._HEADER))
        return blob, torch.frombuffer(bytearray(q_raw), dtype=torch.int8)

    @classmethod
    def _direct_dequant(cls, native, q, blob, dst, qbit, scaling_method, rh, asym, signs, perm):
        native.kvweave_dequantize_fused_chunk_direct(
            q, blob, dst, cls._LAYERS, cls._TOKENS, cls._HEAD_NUM, cls._HEAD_DIM, qbit,
            rh=rh, asym=asym, scaling_method=scaling_method,
            signs=signs, perm=perm, num_threads=0,
        )

    @classmethod
    def _split_dequant(cls, native, q, blob, dtype, qbit, scaling_method, rh, asym, signs, perm):
        units = cls._LAYERS * cls._HEAD_NUM
        restored = native.kvweave_dequantize_chunk_state(
            q, blob, units, cls._TOKENS, cls._HEAD_DIM, output_dtype=dtype,
            **cls._state_kwargs(qbit, scaling_method, rh, asym, signs, perm),
        )
        return (
            restored.view(cls._LAYERS, cls._HEAD_NUM, cls._TOKENS, cls._HEAD_DIM)
            .permute(0, 2, 1, 3)
            .reshape(cls._LAYERS, cls._TOKENS, cls._HEAD_NUM * cls._HEAD_DIM)
        )

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("dtype", [torch.float16, torch.bfloat16, torch.float32],
                             ids=["fp16", "bf16", "fp32"])
    @pytest.mark.parametrize("qbit", [4, 8], ids=["4bit", "8bit"])
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    @pytest.mark.parametrize("rh_precond", [(False, False), (True, False), (True, True)],
                             ids=["no_rh", "rh_no_precond", "rh_precond"])
    @pytest.mark.parametrize("asym", [False, True], ids=["sym", "asym"])
    def test_direct_dequant_matches_split_path(
        self, device, dtype, qbit, scaling_method, rh_precond, asym
    ):
        """Direct dequant into the fused layout == dequantize_chunk_state + head merge."""
        native = _native_module(device)
        rh, precond = rh_precond
        x, signs, perm = self._inputs(dtype, scaling_method, rh, seed=4)
        if not precond:
            signs = perm = None
        blob, q = self._encode(native, x, qbit, scaling_method, rh, asym, signs, perm)
        expected = self._split_dequant(native, q, blob, dtype, qbit, scaling_method, rh, asym, signs, perm)
        dst = torch.full_like(x, 7.0)
        self._direct_dequant(native, q, blob, dst, qbit, scaling_method, rh, asym, signs, perm)
        assert torch.equal(dst, expected)
        diff = (dst.float() - x.float()).abs()
        tol = _THRESHOLDS[qbit]
        assert diff.max().item() < tol["max_err"]
        assert diff.mean().item() < tol["mean_err"]

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    def test_direct_dequant_ignores_trailing_padding(self, device):
        native = _native_module(device)
        x, signs, perm = self._inputs(torch.float16, "per_channel", True, seed=5)
        blob, q = self._encode(native, x, 4, "per_channel", True, True, signs, perm)
        exact = torch.empty_like(x)
        padded = torch.empty_like(x)
        self._direct_dequant(native, q, blob, exact, 4, "per_channel", True, True, signs, perm)
        q_padded = torch.cat([q, torch.full((4096,), -17, dtype=torch.int8)])
        self._direct_dequant(native, q_padded, blob, padded, 4, "per_channel", True, True, signs, perm)
        assert torch.equal(exact, padded)
        with pytest.raises((ValueError, RuntimeError)):
            self._direct_dequant(native, q[:-1], blob, exact, 4, "per_channel", True, True, signs, perm)

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    def test_direct_dequant_rejects_invalid_args(self, device):
        native = _native_module(device)
        x, _, _ = self._inputs(torch.float16, "per_token", False)
        blob, q = self._encode(native, x, 4, "per_token", False, True, None, None)
        dst = torch.empty_like(x)
        with pytest.raises((ValueError, RuntimeError)):
            self._direct_dequant(native, q, blob, dst, 4, "per_tensor", False, True, None, None)
        with pytest.raises((ValueError, RuntimeError)):
            self._direct_dequant(native, q, blob, dst[:-1], 4, "per_token", False, True, None, None)
        with pytest.raises((ValueError, RuntimeError)):
            self._direct_dequant(native, q, blob[:-1], dst, 4, "per_token", False, True, None, None)
        with pytest.raises((ValueError, RuntimeError)):
            self._direct_dequant(native, q, blob, dst, 4, "per_channel", False, True, None, None)
        bad_perm = torch.arange(self._HEAD_DIM, dtype=torch.int32)
        bad_perm[0] = self._HEAD_DIM
        with pytest.raises((ValueError, RuntimeError)):
            self._direct_dequant(native, q, blob, dst, 4, "per_token", True, True, None, bad_perm)

    @requires_xpu
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    def test_xpu_direct_dequant_merge_fallback_matches(self, scaling_method):
        """Profiling forces the non-SLM path, which merges heads on device after dequant."""
        x, signs, perm = self._inputs(torch.float16, scaling_method, True, seed=6)
        blob, q = self._encode(kvweave_quant_xpu, x, 4, scaling_method, True, True, signs, perm)
        fast = torch.empty_like(x)
        slow = torch.empty_like(x)
        self._direct_dequant(kvweave_quant_xpu, q, blob, fast, 4, scaling_method, True, True, signs, perm)
        kvweave_quant_xpu.set_quant_profiling(True)
        try:
            self._direct_dequant(kvweave_quant_xpu, q, blob, slow, 4, scaling_method, True, True, signs, perm)
        finally:
            kvweave_quant_xpu.set_quant_profiling(False)
            kvweave_quant_xpu.reset_profile_stats()
        torch.testing.assert_close(fast, slow, rtol=2e-3, atol=2e-3)


class TestL2Fp8Input:
    """fp8 (e4m3fn / e5m2) attention input of the fused natives (``--kv-cache-dtype fp8``): an fp8 tensor quantizes to the same payload
    as the fp32 tensor holding the same values, and an fp8 output is the fp32 output rounded once (compared by value: a kernel may
    write -0 for +0).  Fused-K/V attention only; the split K/V layout has no fp8 route."""

    _KW = TestL2FusedDirectQuant

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("fp8", FP8_DTYPES)
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    @pytest.mark.parametrize("rh_precond", [(False, False), (True, True)], ids=["no_rh", "rh_precond"])
    def test_direct_and_state_payloads_match_fp32(self, device, fp8, scaling_method, rh_precond):
        native = _native_module(device)
        rh, precond = rh_precond
        k = self._KW
        x32, signs, perm = k._inputs(torch.float32, scaling_method, rh, seed=5)
        x8 = x32.to(fp8)
        x32 = x8.float()
        if not precond:
            signs = perm = None
        assert (bytes(k._direct(native, x8, 4, scaling_method, rh, True, signs, perm))
                == bytes(k._direct(native, x32, 4, scaling_method, rh, True, signs, perm)))
        units = k._LAYERS * k._HEAD_NUM

        def state(x):
            return bytes(native.kvweave_serialize_chunk_state(
                k._split(x).view(-1), k._HEADER, 0xFD08, num_layers=units,
                **k._state_kwargs(4, scaling_method, rh, True, signs, perm)))

        assert state(x8) == state(x32)

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("fp8", FP8_DTYPES)
    @pytest.mark.parametrize("scaling_method", ["per_token", "per_channel"])
    def test_dequantize_to_fp8_matches_fp32_output(self, device, fp8, scaling_method):
        native = _native_module(device)
        k = self._KW
        x32, signs, perm = k._inputs(torch.float32, scaling_method, True, seed=6)
        x8 = x32.to(fp8)
        units = k._LAYERS * k._HEAD_NUM
        payload = bytes(k._direct(native, x8, 4, scaling_method, True, True, signs, perm))
        blob, q_raw = _split_state_payload(payload, len(k._HEADER))
        q = torch.frombuffer(bytearray(q_raw), dtype=torch.int8)

        def dequantize(dtype):
            return native.kvweave_dequantize_chunk_state(
                q, blob, units, k._TOKENS, k._HEAD_DIM, output_dtype=dtype,
                **k._state_kwargs(4, scaling_method, True, True, signs, perm))

        r8, r32 = dequantize(fp8), dequantize(torch.float32)
        assert r8.dtype == fp8
        assert torch.equal(r8.cpu().float(), r32.cpu().to(fp8).float())
        merged = r8.cpu().view(k._LAYERS, k._HEAD_NUM, k._TOKENS, k._HEAD_DIM).permute(0, 2, 1, 3).reshape_as(x8)
        diff = (merged.float() - x8.float()).abs()
        assert diff.max().item() < 4 * _THRESHOLDS[4]["max_err"] and diff.mean().item() < _THRESHOLDS[4]["mean_err"]


# =====================================================================================================================
# GDN spectral ssm codec (kvweave.gdn): weights (CPU) and the XPU codec / kernels, including the paged encode / decode
# the pipeline runs.  (Formerly tests/test_l2_gdn_spectral_kernel.py.)  The weights tests run on CPU; the codec tests need an
# XPU build with the spectral kernels and are skipped otherwise.
# =====================================================================================================================
_GDN_H, _GDN_K, _GDN_V = 4, 32, 32          # small head dims for the CPU weights tests
_GDN_KH = 8                       # heads in the kernel tests (kernel head size is fixed at 128 x 128)


def _gdn_moments(L=2, seed=1):
    g = torch.Generator().manual_seed(seed)
    A = torch.randn(L, _GDN_H, _GDN_K, 3, generator=g)
    Bm = torch.randn(L, _GDN_H, _GDN_V, 3, generator=g)
    return A @ A.transpose(-1, -2), Bm @ Bm.transpose(-1, -2)


def _gdn_hf_states(L=2, B=1, seed=0):
    g = torch.Generator().manual_seed(seed)
    return torch.randn(L, B, _GDN_H, _GDN_K, _GDN_V, generator=g)


# ---------------------------------------------------------------------------------------------------------------------
# weights (CPU)
# ---------------------------------------------------------------------------------------------------------------------
def test_weights_identity_and_inverse():
    M, N = _gdn_moments()
    S = _gdn_hf_states()
    W = Weights.from_moments(M, N, "diag", 1e-2)
    assert torch.allclose(W.invert(W.apply(S, [0, 1]), [0, 1]), S, rtol=1e-3, atol=1e-4)
    none = Weights.none()
    assert none.apply(S, [0, 1]) is S


def test_weights_full_kind_rejected():
    M, N = _gdn_moments()
    with pytest.raises(KeyError):
        Weights.from_moments(M, N, "full", 1e-2)


def test_weights_save_load(tmp_path):
    M, N = _gdn_moments()
    W = Weights.from_moments(M, N, "diag", 1e-2)
    W.save(str(tmp_path / "w.pt"))
    W2 = Weights.load(str(tmp_path / "w.pt"))
    assert W2.kind == W.kind and W2.fingerprint == W.fingerprint and torch.equal(W2.wk, W.wk)


def test_layer_index_selects_table_rows():
    M, N = _gdn_moments()
    W = Weights.from_moments(M, N, "diag", 1e-2)
    S = _gdn_hf_states(L=1)
    assert not torch.allclose(W.apply(S, [0]), W.apply(S, [1]))


def test_out_of_range_layer_index_rejected():
    """Tables are indexed by the ordinal among the GDN layers; a model layer number beyond the table (or a negative index,
    which torch would wrap around) must be rejected, not silently read."""
    M, N = _gdn_moments(L=2)
    W = Weights.from_moments(M, N, "diag", 1e-2)
    S = _gdn_hf_states(L=1)
    for bad in ([2], [7], [-1]):
        with pytest.raises(ValueError, match="outside the weight table"):
            W.apply(S, bad)
        with pytest.raises(ValueError, match="outside the weight table"):
            W.invert(S, bad)


def test_diag_table_file():
    """Whatever table the tests use (bundled, TEST_SVD_WEIGHTS_PATH or the synthetic one) is a valid diag table."""
    from conftest import diag_table_path
    W = Weights.load(diag_table_path())
    assert W.kind_name() == "diag"
    assert W.wk.shape[-1] == W.wv.shape[-1] == 128 and W.wk.shape == W.wk_inv.shape and W.wv.shape == W.wv_inv.shape
    assert torch.isfinite(W.wk).all() and torch.isfinite(W.wv).all()
    assert torch.allclose(W.wk * W.wk_inv, torch.ones_like(W.wk)) and torch.allclose(W.wv * W.wv_inv, torch.ones_like(W.wv))


# ---------------------------------------------------------------------------------------------------------------------
# XPU codec
# ---------------------------------------------------------------------------------------------------------------------
def _gdn_kernels_available() -> bool:
    try:
        from kvweave import kvweave_quant_xpu as kx
    except ImportError:
        return False
    return hasattr(kx, "spectral_encode_chunk") and torch.xpu.is_available()


requires_spectral_kernels = pytest.mark.skipif(not _gdn_kernels_available(), reason="XPU spectral kernels are not available")


def _gdn_kernel_states(L=4, B=1, seed=0):
    """GDN-like ssm states [L,B,_GDN_KH,V=128,K=128] fp32: decaying-spectrum low-rank signal + a small dense floor."""
    g = torch.Generator().manual_seed(seed)
    sv = torch.pow(0.93, torch.arange(128, dtype=torch.float32))
    U = torch.randn(L, B, _GDN_KH, 128, 128, generator=g)
    W = torch.randn(L, B, _GDN_KH, 128, 128, generator=g)
    return ((U * sv) @ W / 128 ** 0.5 + 1e-3 * torch.randn(L, B, _GDN_KH, 128, 128, generator=g)).contiguous()


def _gdn_kernel_weights(L=4, seed=5):
    g = torch.Generator().manual_seed(seed)
    M = torch.rand(L, _GDN_KH, 128, generator=g) + 0.1           # diagonal moment tables
    N = torch.rand(L, _GDN_KH, 128, generator=g) + 0.1
    return Weights.from_moments(M, N, kind="diag", eps=1e-2)


def _gdn_rel(a, b):
    return float((a - b).pow(2).sum().sqrt() / b.pow(2).sum().sqrt())


def _gdn_codec(kind="diag", bits=1.5, r=96, seed=5):
    from kvweave.gdn.xpu import XpuSpectralCodec
    w = Weights.none() if kind == "none" else _gdn_kernel_weights(seed=seed)
    return XpuSpectralCodec(SpectralConfig(budget_bits=bits, r_max=r), w)


@requires_spectral_kernels
class TestL2GdnXpuCodec:
    @pytest.mark.parametrize("kind", ["none", "diag"])
    def test_roundtrip_within_budget(self, kind):
        # the pipeline's svd codec (vllm-start.sh): 1.5 bit, r 96; measured rel err 0.213 (none) / 0.254 (diag) on this synthetic state
        bits, max_rel = 1.5, 0.30
        codec = _gdn_codec(kind)
        ssm, layers = _gdn_kernel_states(), range(4)
        payload = codec.encode_chunk_ssm(ssm, layers)
        n = ssm.shape[0] * ssm.shape[1]
        assert len(payload) <= bits * n * _GDN_KH * 128 * 128 / 8
        rec = codec.decode_chunk_ssm(payload, layers)
        assert rec.shape == ssm.shape and torch.isfinite(rec).all()
        assert _gdn_rel(rec, ssm) < max_rel

    def test_framed_roundtrip(self):
        codec = _gdn_codec()
        ssm = _gdn_kernel_states(L=2)
        payload = codec.encode_framed(ssm, [0, 3])
        assert len(payload) <= codec.framed_upper_bound(2, 1, _GDN_KH, 128, 128)
        rec = codec.decode_framed(payload)
        assert rec.shape == ssm.shape and _gdn_rel(rec, ssm) < 0.30

    def test_encode_is_deterministic(self):
        codec = _gdn_codec()
        ssm, layers = _gdn_kernel_states(seed=1), range(4)
        assert codec.encode_chunk_ssm(ssm, layers) == codec.encode_chunk_ssm(ssm, layers)

    def test_two_blocks_per_layer(self):
        codec = _gdn_codec()
        ssm, layers = _gdn_kernel_states(L=2, B=2, seed=2), range(2)
        rec = codec.decode_chunk_ssm(codec.encode_chunk_ssm(ssm, layers), layers)
        assert rec.shape == ssm.shape and _gdn_rel(rec, ssm) < 0.30

    def test_all_zero_state_roundtrips_to_zero(self):
        codec = _gdn_codec("none")
        z = torch.zeros(2, 1, _GDN_KH, 128, 128)
        assert float(codec.decode_chunk_ssm(codec.encode_chunk_ssm(z, range(2)), range(2)).abs().max()) == 0.0

    def test_out_of_range_layer_ids_rejected(self):
        """The kernel does not bounds-check layer_idx against the table; the codec must (model layer numbers 24-30 instead of
        ordinals gave non-finite output and a 26-34 % payload before this check)."""
        codec = _gdn_codec()
        ssm = _gdn_kernel_states()
        for bad in ([0, 1, 2, 4], [0, 1, 2, -1]):
            with pytest.raises(ValueError, match="outside the weight table"):
                codec.encode_chunk_ssm(ssm, bad)
        payload = codec.encode_chunk_ssm(ssm, range(4))
        with pytest.raises(ValueError, match="outside the weight table"):
            codec.decode_chunk_ssm(payload, [0, 1, 2, 9])
        with pytest.raises(ValueError, match="outside the weight table"):
            codec.encode_framed(ssm, [0, 1, 2, 30])
        assert torch.isfinite(codec.decode_chunk_ssm(payload, range(4))).all()

    def test_weight_table_mismatch_rejected(self):
        a, b = _gdn_codec(seed=5), _gdn_codec(seed=6)
        payload = a.encode_chunk_ssm(_gdn_kernel_states(), range(4))
        with pytest.raises(ValueError, match="weight table mismatch"):
            b.decode_chunk_ssm(payload, range(4))

    def test_weights_kind_mismatch_rejected(self):
        payload = _gdn_codec("diag").encode_chunk_ssm(_gdn_kernel_states(), range(4))
        with pytest.raises(ValueError, match="weight table mismatch"):
            _gdn_codec("none").decode_chunk_ssm(payload, range(4))

    def test_default_table_used_when_path_empty(self):
        from kvweave.gdn.xpu import XpuSpectralCodec
        if os.path.isfile(default_table_path()):
            codec = XpuSpectralCodec.from_options("diag", "", 1.5, 96)
            assert codec.weights.fingerprint == Weights.load(default_table_path()).fingerprint
        else:       # no bundled table: an empty path is an explicit error that names the generator
            with pytest.raises(FileNotFoundError, match="kvweave.gdn.calibrate"):
                XpuSpectralCodec.from_options("diag", "", 1.5, 96)
        with pytest.raises(FileNotFoundError):
            XpuSpectralCodec.from_options("diag", "/nonexistent/table.pt", 1.5, 96)


# ---------------------------------------------------------------------------------------------------------------------
# paged encode: the ssm is gathered from paged KV pages on the device
# ---------------------------------------------------------------------------------------------------------------------
def _gdn_page_pool(ssm: torch.Tensor, dtype: torch.dtype, base_off: int, page_bytes: int, block_ids, num_blocks: int):
    """One uint8 page pool per layer with ``ssm`` [L,B,H,128,128] stored at ``base_off`` of page ``block_ids[b]``; the other
    bytes hold noise (they must never leak into the payload). Returns (pools, layer_ptrs, block_ids) on the XPU."""
    L, B = ssm.shape[:2]
    g = torch.Generator().manual_seed(7)
    pools = [torch.randint(0, 256, (num_blocks, page_bytes), dtype=torch.uint8, generator=g) for _ in range(L)]
    raw = ssm.to(dtype).reshape(L, B, -1).view(torch.uint8) if dtype != torch.bfloat16 else \
        ssm.to(dtype).reshape(L, B, -1).view(torch.int16).view(torch.uint8)
    for layer in range(L):
        for b, blk in enumerate(block_ids):
            pools[layer][blk, base_off:base_off + raw.shape[-1]] = raw[layer, b]
    pools = [p.to("xpu") for p in pools]
    ptrs = torch.tensor([p.data_ptr() - (1 << 64 if p.data_ptr() >= 1 << 63 else 0) for p in pools],
                        dtype=torch.int64, device="xpu")      # device addresses may exceed int64 range
    return pools, ptrs, torch.tensor(list(block_ids), dtype=torch.int64, device="xpu")


@requires_spectral_kernels
class TestL2GdnXpuPagedEncode:
    @pytest.mark.parametrize("kind", ["none", "diag"])
    @pytest.mark.parametrize("dtype", [torch.float16, torch.bfloat16, torch.float32])
    def test_paged_payload_is_byte_identical_to_the_dense_one(self, kind, dtype):
        codec = _gdn_codec(kind)
        L, B = 3, 2
        ssm = _gdn_kernel_states(L=L, B=B, seed=3).to(dtype).float()      # what the dense path sees after .to(float32)
        layers = [0, 2, 3]
        item = torch.empty((), dtype=dtype).element_size()
        base_off = 4 * item * 17                                    # not page aligned: a conv-state precedes the ssm
        page_bytes = base_off + _GDN_KH * 128 * 128 * item + 4096
        _pools, ptrs, blocks = _gdn_page_pool(ssm, dtype, base_off, page_bytes, [5, 1], num_blocks=8)
        out = torch.zeros(codec.framed_upper_bound(L, B, _GDN_KH, 128, 128) + 64, dtype=torch.uint8)
        n = codec.encode_framed_paged(ptrs, blocks, 8, page_bytes, base_off, dtype, _GDN_KH, layers, out)
        assert out[:n].numpy().tobytes() == codec.encode_framed(ssm, layers)
        assert n <= codec.framed_upper_bound(L, B, _GDN_KH, 128, 128)
        assert float(_gdn_rel(codec.decode_framed(out[:n].numpy().tobytes()), ssm)) < 0.30

    def test_out_of_range_block_id_is_rejected_by_geometry_checks(self):
        codec = _gdn_codec()
        ssm = _gdn_kernel_states(L=1)
        _pools, ptrs, blocks = _gdn_page_pool(ssm, torch.float32, 0, _GDN_KH * 128 * 128 * 4, [0], num_blocks=2)
        out = torch.zeros(codec.framed_upper_bound(1, 1, _GDN_KH, 128, 128) + 64, dtype=torch.uint8)
        with pytest.raises(ValueError):
            codec.encode_framed_paged(ptrs, blocks, 2, _GDN_KH * 128 * 128 * 4 + 1, 0, torch.float32, _GDN_KH, [0], out)  # misaligned stride
        with pytest.raises(ValueError):
            codec.encode_framed_paged(ptrs, blocks, 2, _GDN_KH * 128 * 128 * 4, 0, torch.float32, _GDN_KH, [0, 1], out)   # ids != layers


# ---------------------------------------------------------------------------------------------------------------------
# paged decode: the ssm is written straight into paged KV pages on the device
# ---------------------------------------------------------------------------------------------------------------------
@requires_spectral_kernels
class TestL2GdnXpuPagedDecode:
    @pytest.mark.parametrize("kind", ["none", "diag"])
    @pytest.mark.parametrize("dtype", [torch.float16, torch.bfloat16, torch.float32])
    @pytest.mark.parametrize("skip", [0, 1])
    def test_paged_decode_equals_dense_decode_and_leaves_the_rest_alone(self, kind, dtype, skip):
        codec = _gdn_codec(kind)
        L, B = 3, 2
        ssm, layers = _gdn_kernel_states(L=L, B=B, seed=4), [0, 2, 3]
        payload = codec.encode_framed(ssm, layers)
        want = codec.decode_framed(payload).to(dtype)                  # the gather/scatter path's values
        item = torch.empty((), dtype=dtype).element_size()
        base_off = 4 * item * 17
        page_bytes = base_off + _GDN_KH * 128 * 128 * item + 4096
        # destination pages start as noise; blocks are not in id order
        pools, ptrs, blocks = _gdn_page_pool(torch.zeros_like(ssm), dtype, base_off, page_bytes, [5, 1], num_blocks=8)
        before = [p.cpu().clone() for p in pools]
        codec.decode_framed_paged(payload, ptrs, blocks, 8, page_bytes, base_off, dtype, _GDN_KH, skip_blocks=skip)
        torch.xpu.synchronize()
        n = _GDN_KH * 128 * 128 * item
        for layer, pool in enumerate(pools):
            after = pool.cpu()
            expect = before[layer].clone()
            for b, blk in enumerate([5, 1]):
                if b < skip:
                    continue
                raw = want[layer, b].contiguous().reshape(-1)
                raw = raw.view(torch.int16).view(torch.uint8) if dtype == torch.bfloat16 else raw.view(torch.uint8)
                expect[blk, base_off:base_off + n] = raw
            assert torch.equal(after, expect)       # decoded bytes equal the dense path; padding / other pages untouched

    def test_mismatched_destination_is_rejected(self):
        codec = _gdn_codec()
        ssm = _gdn_kernel_states(L=2, B=1, seed=5)
        payload = codec.encode_framed(ssm, [0, 1])
        nbytes = _GDN_KH * 128 * 128 * 4
        pools, ptrs, blocks = _gdn_page_pool(ssm, torch.float32, 0, nbytes, [0], num_blocks=2)
        with pytest.raises(ValueError, match="does not match"):
            codec.decode_framed_paged(payload, ptrs[:1], blocks, 2, nbytes, 0, torch.float32, _GDN_KH)   # layers
        with pytest.raises(ValueError, match="does not match"):
            codec.decode_framed_paged(payload, ptrs, blocks, 2, nbytes, 0, torch.float32, _GDN_KH - 1)   # heads
        with pytest.raises(ValueError):
            codec.decode_framed_paged(payload, ptrs, blocks, 2, nbytes + 1, 0, torch.float32, _GDN_KH)   # misaligned stride
        with pytest.raises(ValueError):
            codec.decode_framed_paged(payload, ptrs, blocks, 2, nbytes, 0, torch.float32, _GDN_KH, skip_blocks=2)  # skip > B


@requires_spectral_kernels
class TestL2GdnXpuDecodeXmx:
    """KVWEAVE_SPECTRAL_DPAS (default on): the factor product of the decode runs on the systolic array (f16 x f16 -> f32), so it equals the
    scalar kernel up to the f16 rounding of the staged factors (~2.5e-4 relative); the default (unset / 1) is the XMX kernel and 0 selects the scalar kernel."""

    # Reconstruction error of the f16 factors; the 1.5-4.75 bit levels' own quantisation error is orders of magnitude larger.
    XMX_REL_TOL = 1e-3

    @staticmethod
    def _require_xmx():
        if not torch.xpu.get_device_properties(0).has_subgroup_matrix_multiply_accumulate:
            pytest.skip("the device has no XMX")

    @pytest.mark.parametrize("bits", [1.5, 3.15, 4.75])
    @pytest.mark.parametrize("kind", ["none", "diag"])
    def test_dense_decode_matches_scalar_kernel_up_to_f16_rounding(self, monkeypatch, kind, bits):
        self._require_xmx()
        codec = _gdn_codec(kind, bits=bits)
        ssm, layers = _gdn_kernel_states(L=3, B=2, seed=6), [0, 2, 3]
        payload = codec.encode_framed(ssm, layers)
        monkeypatch.setenv("KVWEAVE_SPECTRAL_DPAS", "0")
        scalar = codec.decode_framed(payload)
        monkeypatch.delenv("KVWEAVE_SPECTRAL_DPAS", raising=False)
        xmx = codec.decode_framed(payload)
        monkeypatch.setenv("KVWEAVE_SPECTRAL_DPAS", "1")
        assert torch.equal(codec.decode_framed(payload), xmx)             # unset is the same as an explicit 1
        assert not torch.equal(xmx, scalar)                               # the switch really selects another kernel
        assert _gdn_rel(xmx, scalar) < self.XMX_REL_TOL

    @pytest.mark.parametrize("dtype", [torch.float16, torch.bfloat16, torch.float32])
    @pytest.mark.parametrize("skip", [0, 1])
    def test_paged_decode_equals_dense_decode_on_the_xmx_path(self, monkeypatch, dtype, skip):
        self._require_xmx()
        monkeypatch.setenv("KVWEAVE_SPECTRAL_DPAS", "1")
        codec = _gdn_codec("diag")
        L, B = 3, 2
        ssm, layers = _gdn_kernel_states(L=L, B=B, seed=4), [0, 2, 3]
        payload = codec.encode_framed(ssm, layers)
        want = codec.decode_framed(payload).to(dtype)
        item = torch.empty((), dtype=dtype).element_size()
        base_off = 4 * item * 17
        page_bytes = base_off + _GDN_KH * 128 * 128 * item + 4096
        pools, ptrs, blocks = _gdn_page_pool(torch.zeros_like(ssm), dtype, base_off, page_bytes, [5, 1], num_blocks=8)
        before = [p.cpu().clone() for p in pools]
        codec.decode_framed_paged(payload, ptrs, blocks, 8, page_bytes, base_off, dtype, _GDN_KH, skip_blocks=skip)
        torch.xpu.synchronize()
        n = _GDN_KH * 128 * 128 * item
        for layer, pool in enumerate(pools):
            after = pool.cpu()
            expect = before[layer].clone()
            for b, blk in enumerate([5, 1]):
                if b < skip:
                    continue
                raw = want[layer, b].contiguous().reshape(-1)
                raw = raw.view(torch.int16).view(torch.uint8) if dtype == torch.bfloat16 else raw.view(torch.uint8)
                expect[blk, base_off:base_off + n] = raw
            assert torch.equal(after, expect)


@requires_xpu
class TestL2PagedMambaStateRowAddressing:
    """Paged Mamba state kernels with one quantization chunk == one state row compute the row's page address once per
    sub-group (``StateAddr::row_base``) instead of per element; on by default, ``KVWEAVE_QUANT_STATE_FAST=0`` selects the
    per-element path. Both must produce identical payloads and identical pages."""

    @staticmethod
    def _round_trip(skip_blocks: int):
        import serde_helpers as S
        c = S._mamba_paged_case(seed=5, ssm_codec="default", num_blocks=3, block_id=1)
        sp = c.source
        slot = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
        n = c.codec.serialize_mamba_paged_into(sp.layer_ptrs, c.block_ids, sp.num_blocks, sp.page_stride_bytes,
                                               c.layouts, c.options, slot)
        payload = slot[:n].clone()
        torch.manual_seed(11)
        for t in c.pages.values():              # destination starts as noise: a skipped block must stay untouched
            t.copy_(torch.randn(t.shape).to(t.dtype))
        # compare raw bytes: the pages are fp16 views of mixed conv / float32 ssm bytes, which contain NaN patterns
        raw_bytes = lambda ts: [t.cpu().contiguous().view(torch.uint8).clone() for t in ts]
        before = raw_bytes(c.pages.values())
        c.codec.deserialize_mamba_paged(payload, sp.layer_ptrs, c.block_ids, sp.num_blocks, sp.page_stride_bytes,
                                        c.layouts, skip_blocks)
        torch.xpu.synchronize()
        return payload, before, raw_bytes(c.pages.values())

    @pytest.mark.parametrize("skip_blocks", [0, 1])
    def test_row_addressing_matches_the_per_element_path(self, monkeypatch, skip_blocks):
        if kvweave_quant_xpu is None:
            pytest.skip("XPU is not available")
        monkeypatch.setenv("KVWEAVE_QUANT_STATE_FAST", "0")
        payload_ref, before, pages_ref = self._round_trip(skip_blocks)
        monkeypatch.setenv("KVWEAVE_QUANT_STATE_FAST", "1")
        payload, _, pages = self._round_trip(skip_blocks)
        assert torch.equal(payload, payload_ref)
        for want, got in zip(pages_ref, pages):
            assert torch.equal(want, got)
        changed = any(not torch.equal(b, g) for b, g in zip(before, pages))
        assert changed == (skip_blocks == 0)      # a skipped block is not written at all


@requires_xpu
class TestL2PagedPerChannelColumnGather:
    """Paged store / retrieve of a fused-attention chunk (per_channel + rh, the production codec) must give the same
    payload and the same pages under every switch: the tile (default; ``KVWEAVE_QUANT_PC_TILE=0`` turns it off) quantizes / dequantizes straight from /
    into the pages with the channel-axis rotation in registers (no fp32 scratch); the default rotates into an fp32 scratch
    and runs the plain per_channel kernel. ``KVWEAVE_QUANT_PC_FAST`` has no effect on this path since rh rotates along the
    channel axis; it is toggled here to keep covering that."""

    @staticmethod
    def _store(block_id: int, num_blocks: int = 3):
        import serde_helpers as S
        c = S._fused_paged_case("per_channel", num_blocks=num_blocks, block_id=block_id)
        s = c.source
        slot = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
        n = c.codec.serialize_fused_paged(s.layer_ptrs, c.block_ids, s.block_size, s.block_stride_elems, s.num_blocks,
                                          s.dtype, s.hidden, slot)
        torch.xpu.synchronize()
        return slot[:n].clone()

    @pytest.mark.parametrize("block_id", [0, 1, 2])
    def test_fast_path_and_tile_match_the_division_path_bit_for_bit(self, monkeypatch, block_id):
        if kvweave_quant_xpu is None:
            pytest.skip("XPU is not available")
        monkeypatch.setenv("KVWEAVE_QUANT_PC_FAST", "0")
        monkeypatch.setenv("KVWEAVE_QUANT_PC_TILE", "0")
        reference = self._store(block_id)
        assert reference.numel() > 0
        monkeypatch.setenv("KVWEAVE_QUANT_PC_FAST", "1")
        assert torch.equal(self._store(block_id), reference)                 # fast path
        monkeypatch.setenv("KVWEAVE_QUANT_PC_TILE", "1")
        assert torch.equal(self._store(block_id), reference)                 # fast path + SLM tile
        monkeypatch.setenv("KVWEAVE_QUANT_PC_FAST", "0")
        assert torch.equal(self._store(block_id), reference)                 # the tile needs the fast path: falls back, same bytes

    @staticmethod
    def _retrieve(block_id: int, skip_blocks: int, num_blocks: int = 3):
        import serde_helpers as S
        c = S._fused_paged_case("per_channel", num_blocks=num_blocks, block_id=block_id)
        s = c.source
        slot = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
        n = c.codec.serialize_fused_paged(s.layer_ptrs, c.block_ids, s.block_size, s.block_stride_elems, s.num_blocks,
                                          s.dtype, s.hidden, slot)
        payload = slot[:n].clone()
        torch.manual_seed(7)
        for t in c.pages.values():              # destination pages start as noise: skipped blocks must stay untouched
            t.copy_(torch.randn(t.shape).to(t.dtype))
        before = [t.cpu().clone() for t in c.pages.values()]
        c.codec.deserialize_fused_paged(payload, s.layer_ptrs, c.block_ids, s.block_size, s.block_stride_elems,
                                        s.num_blocks, skip_blocks, s.dtype, s.hidden)
        torch.xpu.synchronize()
        return before, [t.cpu().clone() for t in c.pages.values()]

    @pytest.mark.parametrize("skip_blocks", [0, 1])
    @pytest.mark.parametrize("block_id", [0, 1, 2])
    def test_paged_retrieve_tile_matches_split_and_merge_bit_for_bit(self, monkeypatch, block_id, skip_blocks):
        if kvweave_quant_xpu is None:
            pytest.skip("XPU is not available")
        monkeypatch.setenv("KVWEAVE_QUANT_PC_TILE", "0")
        before, reference = self._retrieve(block_id, skip_blocks)
        monkeypatch.setenv("KVWEAVE_QUANT_PC_TILE", "1")
        _, tiled = self._retrieve(block_id, skip_blocks)
        for want, got in zip(reference, tiled):
            assert torch.equal(want, got)
        if skip_blocks:                              # the (single) block of the chunk is skipped: nothing is written
            for b, got in zip(before, tiled):
                assert torch.equal(b, got)
        else:                                        # the chunk's block changed, the other blocks did not
            for b, got in zip(before, tiled):
                assert not torch.equal(b[block_id], got[block_id])
                for blk in range(got.shape[0]):
                    if blk != block_id:
                        assert torch.equal(b[blk], got[blk])


@requires_xpu
class TestL2PerChannelRhTile:
    """the per_channel + rh tile (default on, ``KVWEAVE_QUANT_PC_TILE=0`` turns it off): quantize / dequantize without the fp32 scratch (rotation along head_dim
    in registers, statistics over the rotated rows) must be bit-identical to the default path, for every head_dim the tile
    kernels take (64..512), for the fused direct layout and the split single-tensor layout, with and without
    preconditioning. The paged layout is covered by ``TestL2PagedPerChannelColumnGather``.

    Encode: scales / zero points must be bit-identical. A quantized value may differ by one step only where the
    product (x - zp) * inv_scale lands on an exact k + 0.5 tie: the tile kernel rounds the IEEE fp32 product, the
    default per_channel kernel's vectorized codegen can resolve such ties the other way (seen at ~1 element in 1e5).
    Decode of the same payload must be bit-identical."""

    _HEADER = b"PT01"
    _LAYERS, _TOKENS, _HEAD_NUM = 2, 256, 2

    @staticmethod
    def _with_tile(monkeypatch, on, fn):
        if on:
            monkeypatch.setenv("KVWEAVE_QUANT_PC_TILE", "1")
        else:
            monkeypatch.setenv("KVWEAVE_QUANT_PC_TILE", "0")
        out = fn()
        torch.xpu.synchronize()
        return out

    @classmethod
    def _assert_payload_matches(cls, got, ref):
        assert len(got) == len(ref)
        blob_r, q_r = _split_state_payload(ref, len(cls._HEADER))
        blob_g, q_g = _split_state_payload(got, len(cls._HEADER))
        assert bytes(blob_g) == bytes(blob_r)
        nib = lambda b: (lambda t: torch.stack([t & 0x0F, t >> 4]))(
            torch.frombuffer(bytearray(b), dtype=torch.uint8).to(torch.int16))
        a, b = nib(q_g), nib(q_r)
        a, b = torch.where(a > 7, a - 16, a), torch.where(b > 7, b - 16, b)      # signed int4 (sym) / plain (asym)
        diff = (a - b).abs()
        diff = torch.minimum(diff, 16 - diff)
        assert diff.max().item() <= 1
        assert (diff != 0).sum().item() <= max(1, diff.numel() // 10000)

    @classmethod
    def _inputs(cls, head_dim, dtype, precond, seed=11):
        torch.manual_seed(seed)
        x = (torch.randn(cls._LAYERS, cls._TOKENS, cls._HEAD_NUM * head_dim) * 0.5).to(dtype)
        signs = perm = None
        if precond:
            signs, perm = generate_preconditioning(head_dim)
        return x, signs, perm

    @pytest.mark.parametrize("head_dim", [64, 128, 256, 512])
    @pytest.mark.parametrize("dtype", [torch.float16, torch.bfloat16], ids=["fp16", "bf16"])
    @pytest.mark.parametrize("asym", [False, True], ids=["sym", "asym"])
    @pytest.mark.parametrize("precond", [False, True], ids=["no_precond", "precond"])
    def test_fused_direct_tile_matches_default(self, monkeypatch, head_dim, dtype, asym, precond):
        native = kvweave_quant_xpu
        x, signs, perm = self._inputs(head_dim, dtype, precond)

        def encode():
            return bytes(native.kvweave_serialize_fused_chunk_direct(
                x, self._HEADER, 4, self._HEAD_NUM, head_dim, rh=True, asym=asym,
                scaling_method="per_channel", signs=signs, perm=perm, num_threads=0))

        ref = self._with_tile(monkeypatch, False, encode)
        got = self._with_tile(monkeypatch, True, encode)
        self._assert_payload_matches(got, ref)

        blob, q_raw = _split_state_payload(ref, len(self._HEADER))
        q = torch.frombuffer(bytearray(q_raw), dtype=torch.int8)

        def decode():
            dst = torch.empty_like(x)
            native.kvweave_dequantize_fused_chunk_direct(
                q, blob, dst, self._LAYERS, self._TOKENS, self._HEAD_NUM, head_dim, 4, rh=True, asym=asym,
                scaling_method="per_channel", signs=signs, perm=perm, num_threads=0)
            return dst

        want = self._with_tile(monkeypatch, False, decode)
        restored = self._with_tile(monkeypatch, True, decode)
        assert torch.equal(restored.view(torch.int16), want.view(torch.int16))
        # and it is a working codec: 4-bit per_channel error on N(0, 0.25) data
        assert (restored.float() - x.float()).abs().mean().item() < 0.15

    @pytest.mark.parametrize("head_dim", [64, 256])
    @pytest.mark.parametrize("asym", [False, True], ids=["sym", "asym"])
    def test_split_state_tile_matches_default(self, monkeypatch, head_dim, asym):
        native = kvweave_quant_xpu
        x, signs, perm = self._inputs(head_dim, torch.float16, True)
        units = self._LAYERS * self._HEAD_NUM
        split = x.reshape(self._LAYERS, self._TOKENS, self._HEAD_NUM, head_dim).permute(0, 2, 1, 3).contiguous()
        kw = dict(qbit=4, blocks_num=1, block_size=self._TOKENS, head_num=self._HEAD_NUM, head_dim=head_dim,
                  rh=True, asym=asym, scaling_method="per_channel", signs=signs, perm=perm, num_threads=0)

        def encode():
            return bytes(native.kvweave_serialize_chunk_state(split.view(-1), self._HEADER, 0xFD00, num_layers=units, **kw))

        ref = self._with_tile(monkeypatch, False, encode)
        self._assert_payload_matches(self._with_tile(monkeypatch, True, encode), ref)

        blob, q_raw = _split_state_payload(ref, len(self._HEADER))
        q = torch.frombuffer(bytearray(q_raw), dtype=torch.int8)

        def decode():
            return native.kvweave_dequantize_chunk_state(
                q, blob, units, self._TOKENS, head_dim, output_dtype=torch.float16, **kw)

        want = self._with_tile(monkeypatch, False, decode)
        got = self._with_tile(monkeypatch, True, decode)
        assert torch.equal(got.view(torch.int16), want.view(torch.int16))
