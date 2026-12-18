# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""L3 accuracy/function tests for the production KVWeave LMCache serde codec.

Covers KVW5 (quantized) and KVW0 (raw) payloads; shared helpers are in serde_helpers.py.
"""
from __future__ import annotations

import pytest
import torch

from conftest import (
    FP8_DTYPES,
    PROD_HEAD_DIM,
    PROD_NUM_KV_HEADS,
    generate_chunk,
    requires_xpu,
)
from serde_helpers import (
    kvweave_quant,
    kvweave_serde,
    _KVWeaveCodec,
    _assert_close_to_source,
    _attention_chunk_3d,
    _attention_chunk_4d,
    _fused_attention_raw,
    _fp8_codec_kwargs,
    _codec,
    _cpu_dequantize_into_4d,
    _cpu_dequantize_into_4d_with_thread_strategy,
    _parse_payload,
    _payload_tensor,
    _prepare_deserialize_case_4d,
    PAGED,
    SSM_CODECS,
    _svd_weights_kind,
)


class TestL3SerdeCodec:
    """Correctness tests for real KVW5/KVW0 codec framing."""

    def test_attention_4d_roundtrip_keeps_4d_layout(self):
        codec = _codec()
        source_3d = _attention_chunk_3d(seed=2)
        source = source_3d.permute(1, 0, 2).unsqueeze(1).contiguous()

        payload = codec.serialize_tensor(source)
        assert payload[:4] == b"KVW5"

        parsed = _parse_payload(codec, payload)
        assert parsed["raw"] is False
        assert parsed["shape"] == tuple(source.shape)

        restored = torch.empty_like(source)
        codec.deserialize_tensor(_payload_tensor(payload), restored)
        _assert_close_to_source(restored, source)

    @pytest.mark.parametrize(
        "device", ["cpu", pytest.param("xpu", marks=requires_xpu)]
    )
    def test_encode_chunk_into_fused_matches_encode_chunk(self, device):
        """encode_chunk_into must write the same payload encode_chunk returns (the
        XPU module writes it straight into the slot), leave the slot tail
        untouched, and decode back within threshold."""
        from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout

        codec = _codec(device=device, scaling_method="per_token")
        layers, tokens, hidden = 8, 1024, 2 * PROD_NUM_KV_HEADS * PROD_HEAD_DIM
        raw = torch.randn(layers, tokens, hidden).clamp(-0.3, 0.3).to(torch.float16)
        head = ("attention", None, 64, None)
        layout = AttentionPlaneLayout.FUSED_KV

        expected = codec.encode_chunk(*head, raw, layout)
        slot = torch.full((len(expected) + 777,), 0xAB, dtype=torch.uint8)
        n = codec.encode_chunk_into(*head, raw, slot, layout)

        assert n == len(expected)
        if device == "xpu":
            # The CPU native embeds a per-call scale id, so only the XPU
            # module's payload is reproducible byte-for-byte across calls.
            assert bytes(slot[:n].numpy()) == expected
        assert bool((slot[n:] == 0xAB).all())

        restored = codec.decode_chunk(
            "attention", None, 64, raw.shape, raw.dtype, slot[:n], layout
        )
        _assert_close_to_source(restored, raw)

    @pytest.mark.parametrize(
        "device", ["cpu", pytest.param("xpu", marks=requires_xpu)]
    )
    def test_encode_chunk_into_fused_rejects_small_destination(self, device):
        from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout

        codec = _codec(device=device, scaling_method="per_token")
        raw = torch.randn(2, 1024, 2 * PROD_NUM_KV_HEADS * PROD_HEAD_DIM).to(torch.float16)
        layout = AttentionPlaneLayout.FUSED_KV
        needed = len(codec.encode_chunk("attention", None, 64, None, raw, layout))
        with pytest.raises(ValueError):
            codec.encode_chunk_into(
                "attention", None, 64, None, raw,
                torch.empty(needed - 1, dtype=torch.uint8), layout,
            )

    @requires_xpu
    def test_fused_decode_into_matches_tensor_api_path(self, monkeypatch):
        """On XPU, decoding a fused chunk through the _into entry point must be
        bit-identical to the tensor-returning + merge path."""
        from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout

        codec = _codec(device="xpu", scaling_method="per_token", fused_direct_dequant=False)
        layers, tokens, hidden = 8, 1024, 2 * PROD_NUM_KV_HEADS * PROD_HEAD_DIM
        raw = torch.randn(layers, tokens, hidden).clamp(-0.3, 0.3).to(torch.float16)
        layout = AttentionPlaneLayout.FUSED_KV
        payload = codec.encode_chunk("attention", None, 64, None, raw, layout)
        chunk = _payload_tensor(payload)

        calls = []
        native = codec.native
        original = native.kvweave_dequantize_chunk_state_into
        monkeypatch.setattr(
            native, "kvweave_dequantize_chunk_state_into",
            lambda *a, **k: (calls.append(1), original(*a, **k))[1],
        )
        via_into = torch.empty_like(raw)
        codec.decode_chunk("attention", None, 64, raw.shape, raw.dtype, chunk, layout, via_into)
        assert calls, "decode did not use the _into entry point"

        monkeypatch.delattr(native, "kvweave_dequantize_chunk_state_into")
        via_tensor_api = torch.empty_like(raw)
        codec.decode_chunk("attention", None, 64, raw.shape, raw.dtype, chunk, layout, via_tensor_api)
        assert torch.equal(via_into, via_tensor_api)
        _assert_close_to_source(via_into, raw)

    @pytest.mark.parametrize("size", [128, 2048, 4096])
    def test_precond_pair_is_stable_across_calls(self, size):
        """The native precond cache is keyed by the perm tensor's address, so a codec's P/D pair
        must be the same tensors on every call -- with unchanged contents."""
        codec = _codec(precond=True)
        first_signs, first_perm = codec._config.precond_tensors(size)
        again_signs, again_perm = codec._config.precond_tensors(size)
        assert first_perm.data_ptr() == again_perm.data_ptr()
        assert first_signs.data_ptr() == again_signs.data_ptr()
        fresh_signs, fresh_perm = kvweave_serde.KVWeaveCodecConfig().precond_tensors(size)
        assert torch.equal(first_signs, fresh_signs)
        assert torch.equal(first_perm, fresh_perm)

    @pytest.mark.parametrize("scaling_method", ["per_channel", "per_token"])
    def test_attention_precond_is_applied_and_roundtrips(self, scaling_method):
        """precond=True must change the quantized payload (P/D actually applied),
        and the header flag must let deserialize invert it."""
        source = _attention_chunk_4d(chunk_tokens=1024, num_layers=2, seed=5)
        payloads = {}
        for precond in (False, True):
            codec = _codec(scaling_method=scaling_method, precond=precond)
            payload = codec.serialize_tensor(source)
            assert _parse_payload(codec, payload)["rh"] is True
            restored = torch.empty_like(source)
            codec.deserialize_tensor(_payload_tensor(payload), restored)
            _assert_close_to_source(restored, source)
            payloads[precond] = _parse_payload(codec, payload)["q_data"]

        assert payloads[False] != payloads[True]

        # A codec configured with precond=False must still decode a precond=True
        # payload correctly: decode follows the header flag, not local config.
        restored = torch.empty_like(source)
        _codec(scaling_method=scaling_method, precond=False).deserialize_tensor(
            _payload_tensor(_codec(scaling_method=scaling_method, precond=True).serialize_tensor(source)),
            restored,
        )
        _assert_close_to_source(restored, source)

    def test_attention_4d_multilayer_dequantize_uses_direct_path_into_dst(self, monkeypatch):
        if not hasattr(kvweave_quant, "kvweave_dequantize_chunk_into_4d"):
            pytest.skip("direct 4D dequant path is not available")

        codec = _codec(num_threads=4)
        source = _attention_chunk_4d(chunk_tokens=64, num_layers=3, seed=24)
        payload = codec.serialize_tensor(source)
        parsed = _parse_payload(codec, payload)

        direct = torch.empty_like(source)
        _cpu_dequantize_into_4d(codec, parsed, direct)
        _assert_close_to_source(direct, source)

        calls = []
        original = kvweave_quant.kvweave_dequantize_chunk_into_4d

        def _wrapped(*args, **kwargs):
            dst_tensor = args[3]
            calls.append(tuple(dst_tensor.shape))
            return original(*args, **kwargs)

        monkeypatch.setattr(kvweave_quant, "kvweave_dequantize_chunk_into_4d", _wrapped)

        restored = torch.empty_like(source)
        codec.deserialize_tensor(_payload_tensor(payload), restored)

        assert calls == [tuple(source.shape)]
        _assert_close_to_source(restored, source)

    @pytest.mark.parametrize(
        ("scenario", "scaling_method", "rh"),
        [
            ("per_channel_rh", "per_channel", True),
            ("per_token_rh", "per_token", True),
            ("per_tensor_rh", "per_tensor", True),
            ("per_channel_no_rh", "per_channel", False),
        ],
        ids=["per_channel_rh", "per_token_rh", "per_tensor_rh", "per_channel_no_rh"],
    )
    def test_attention_4d_multilayer_thread_strategy_variants_match_direct(
        self,
        scenario,
        scaling_method,
        rh,
    ):
        if not hasattr(kvweave_quant, "kvweave_dequantize_chunk_into_4d"):
            pytest.skip("direct 4D dequant path is not available")

        case = _prepare_deserialize_case_4d(
            4,
            seed=27,
            num_layers=6,
            chunk_tokens=64,
            scaling_method=scaling_method,
            rh=rh,
            include_restored_4d=False,
        )
        codec = case["codec"]
        parsed = case["parsed"]
        source = case["source"]
        direct = torch.empty_like(source)
        by_layer = torch.empty_like(source)

        _cpu_dequantize_into_4d(codec, parsed, direct)
        _cpu_dequantize_into_4d_with_thread_strategy(
            parsed,
            by_layer,
            block_num_threads=1,
            layer_num_threads=4,
        )

        assert torch.equal(by_layer, direct), scenario
        _assert_close_to_source(by_layer, source)

    def test_bad_rh_table_raises_in_layer_parallel_dequant(self):
        """A table error inside the per-layer OpenMP region surfaces as ValueError instead of terminating."""
        case = _prepare_deserialize_case_4d(
            4, seed=27, num_layers=6, chunk_tokens=64, scaling_method="per_channel", rh=True,
            include_restored_4d=False,
        )
        parsed = dict(case["parsed"])
        perm = parsed["perm"].clone()
        perm[0] = perm.numel()
        parsed["perm"] = perm
        with pytest.raises(ValueError, match="perm entry out of range"):
            _cpu_dequantize_into_4d_with_thread_strategy(
                parsed, torch.empty_like(case["source"]), block_num_threads=1, layer_num_threads=4,
            )

    def test_non_attention_shape_is_rejected_for_quantized_codec(self):
        codec = _codec(num_kv_heads=PROD_NUM_KV_HEADS, head_dim=PROD_HEAD_DIM)
        source = generate_chunk(
            chunk_tokens=64,
            head_num=1,
            head_dim=768,
            dtype=torch.float16,
            seed=3,
        )

        with pytest.raises(ValueError, match="hidden size"):
            codec.serialize_tensor(source)

    def test_quantize_false_uses_kvw0_raw_for_attention_shape(self):
        codec = _codec(quantize=False)
        source = _attention_chunk_3d(chunk_tokens=64, seed=4)

        payload = codec.serialize_tensor(source)
        assert payload[:4] == b"KVW0"

        restored = torch.empty_like(source)
        codec.deserialize_tensor(_payload_tensor(payload), restored)
        assert torch.equal(restored, source)

    @pytest.mark.parametrize(
        ("h_merged", "expected"),
        [(PROD_NUM_KV_HEADS * PROD_HEAD_DIM, True), (768, False), (0, False)],
        ids=["attention", "shape_mismatch", "empty"],
    )
    def test_attention_shape_classification(self, h_merged, expected):
        codec = _codec()
        assert codec._is_attention_shape(h_merged) is expected

    def test_estimate_serialized_size_covers_actual_payload(self):
        codec = _codec()
        source = _attention_chunk_3d(seed=6)
        payload = codec.serialize_tensor(source)

        layout_desc = kvweave_serde.MemoryLayoutDesc(
            shapes=[torch.Size(source.shape)],
            dtypes=[source.dtype],
        )
        assert codec.estimate_serialized_size(layout_desc) >= len(payload)

    @pytest.mark.parametrize(
        "device", ["cpu", pytest.param("xpu", marks=requires_xpu)]
    )
    @pytest.mark.parametrize("scaling_method", ["per_channel", "per_token"])
    @pytest.mark.parametrize("precond", [False, True], ids=["no_precond", "precond"])
    def test_fused_direct_quant_matches_split_path(
        self, monkeypatch, device, scaling_method, precond
    ):
        """serialize_fused_tensor must route through the native direct kernel
        when available, and decode as accurately as the head-split path."""
        from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout

        settings = dict(device=device, scaling_method=scaling_method, precond=precond)
        direct = _codec(**settings)
        split = _codec(**settings, fused_direct_quant=False)
        if not direct.supports_fused_direct_quant():
            pytest.skip("native build lacks kvweave_serialize_fused_chunk_direct")
        layers, tokens, hidden = 4, 1024, 2 * PROD_NUM_KV_HEADS * PROD_HEAD_DIM
        source = torch.randn(layers, tokens, hidden).clamp(-0.3, 0.3).to(torch.float16)

        calls = []
        original = direct.native.kvweave_serialize_fused_chunk_direct
        monkeypatch.setattr(
            direct.native, "kvweave_serialize_fused_chunk_direct",
            lambda *a, **k: (calls.append(1), original(*a, **k))[1],
        )
        direct_payload = direct.serialize_fused_tensor(source)
        assert calls, "serialize_fused_tensor did not use the direct kernel"
        split_payload = split.serialize_fused_tensor(source)
        assert len(direct_payload) == len(split_payload)

        slot = torch.full((len(direct_payload) + 99,), 0xAB, dtype=torch.uint8)
        written = direct.encode_chunk_into(
            "attention", None, 64, None, source, slot, AttentionPlaneLayout.FUSED_KV
        )
        assert written == len(direct_payload)
        assert bool((slot[written:] == 0xAB).all())

        restored_direct = torch.empty_like(source)
        restored_split = torch.empty_like(source)
        direct.deserialize_fused_tensor(_payload_tensor(direct_payload), restored_direct)
        split.deserialize_fused_tensor(_payload_tensor(split_payload), restored_split)
        _assert_close_to_source(restored_direct, source)
        mse_direct = (restored_direct.float() - source.float()).pow(2).mean().item()
        mse_split = (restored_split.float() - source.float()).pow(2).mean().item()
        assert abs(mse_direct - mse_split) <= 1e-3 * mse_split

    @pytest.mark.parametrize(
        "device", ["cpu", pytest.param("xpu", marks=requires_xpu)]
    )
    @pytest.mark.parametrize("scaling_method", ["per_channel", "per_token"])
    @pytest.mark.parametrize("precond", [False, True], ids=["no_precond", "precond"])
    def test_fused_direct_dequant_matches_split_path(
        self, monkeypatch, device, scaling_method, precond
    ):
        """deserialize_fused_tensor must route through the native direct dequant
        when available and produce exactly what the split + merge path does."""
        settings = dict(device=device, scaling_method=scaling_method, precond=precond)
        direct = _codec(**settings)
        split = _codec(**settings, fused_direct_dequant=False)
        if not direct.supports_fused_direct_dequant():
            pytest.skip("native build lacks kvweave_dequantize_fused_chunk_direct")
        layers, tokens, hidden = 4, 1024, 2 * PROD_NUM_KV_HEADS * PROD_HEAD_DIM
        source = torch.randn(layers, tokens, hidden).clamp(-0.3, 0.3).to(torch.float16)
        payload = _payload_tensor(direct.serialize_fused_tensor(source))

        calls = []
        original = direct.native.kvweave_dequantize_fused_chunk_direct
        monkeypatch.setattr(
            direct.native, "kvweave_dequantize_fused_chunk_direct",
            lambda *a, **k: (calls.append(1), original(*a, **k))[1],
        )
        via_direct = torch.empty_like(source)
        direct.deserialize_fused_tensor(payload, via_direct)
        assert calls, "deserialize_fused_tensor did not use the direct dequant kernel"
        monkeypatch.undo()

        via_split = torch.empty_like(source)
        split.deserialize_fused_tensor(payload, via_split)
        assert torch.equal(via_direct, via_split)
        _assert_close_to_source(via_direct, source)


class TestL3MambaSsmCodec:
    """Mamba chunk store / retrieve with the ssm sub-state coded by q4 (production) or svd (GDN spectral).

    Same shapes and flow for both: only ``ssm_codec`` selects the ssm path (serde_helpers._mamba_prod_case).  With ``TEST_PAGED=1``
    (default, the pipeline path) the chunk goes through serialize_mamba_paged_into / deserialize_mamba_paged on XPU page pools;
    with ``TEST_PAGED=0`` (or without an XPU) through encode_chunk / decode_chunk."""

    @staticmethod
    def _case(ssm_codec):
        from serde_helpers import _mamba_prod_case
        dev = "xpu" if torch.xpu.is_available() else "cpu"
        return _mamba_prod_case(seed=3, device=dev, pinned=(dev == "xpu"), ssm_codec=ssm_codec)      # svd at the pipeline's 1.5 bit

    @staticmethod
    def _roundtrip(ssm_codec):
        """``(payload, codec, layouts, options, raw, block, restored_raw)`` through the selected path."""
        codec, layouts, options, raw, block = TestL3MambaSsmCodec._case(ssm_codec)
        if PAGED and torch.xpu.is_available():
            from serde_helpers import _mamba_paged_case
            c = _mamba_paged_case(seed=3, ssm_codec=ssm_codec)
            assert c.codec.supports_paged_mamba_encode(c.layouts, c.options, 1)
            assert c.codec.supports_paged_mamba_decode(c.layouts, c.options, 1)
            slot = torch.zeros(c.raw.numel() * c.raw.element_size() * 2, dtype=torch.uint8)
            sp = c.source
            n = c.codec.serialize_mamba_paged_into(sp.layer_ptrs, c.block_ids, sp.num_blocks, sp.page_stride_bytes,
                                                   c.layouts, c.options, slot)
            payload = bytes(slot[:n].numpy())
            fresh = {k: torch.zeros_like(v) for k, v in c.pages.items()}
            from lmcache.v1.client.transfer_context.paged_kv import paged_block_ids_tensor, prepare_paged_mamba_source
            tgt = prepare_paged_mamba_source(fresh)
            c.codec.deserialize_mamba_paged(torch.frombuffer(bytearray(payload), dtype=torch.uint8), tgt.layer_ptrs,
                                            paged_block_ids_tensor(c.ids, tgt.device), tgt.num_blocks,
                                            tgt.page_stride_bytes, c.layouts, 0)
            torch.xpu.synchronize()
            layers, _, hidden = c.raw.shape
            out = torch.stack([t[c.ids[0]].reshape(c.block_size, hidden) for t in fresh.values()]).cpu()
            return payload, c.codec, c.layouts, c.options, c.raw, c.block_size, out
        payload = codec.encode_chunk("mamba", layouts, block, options, raw)
        out = torch.empty_like(raw)
        codec.decode_chunk("mamba", layouts, block, raw.shape, raw.dtype, _payload_tensor(payload), None, out)
        return payload, codec, layouts, options, raw, block, out

    @pytest.mark.parametrize("ssm_codec", SSM_CODECS)
    def test_mamba_chunk_roundtrip_and_budget(self, ssm_codec):
        from lmcache.v1.distributed.api import MemoryLayoutDesc
        if ssm_codec == "svd" and not torch.xpu.is_available():
            pytest.skip("svd ssm needs XPU")
        payload, codec, layouts, options, raw, block, out = self._roundtrip(ssm_codec)
        src, dst = codec.split_mamba_chunk(raw.cpu(), layouts, block), codec.split_mamba_chunk(out, layouts, block)

        def rel(a, b):
            a, b = a.float(), b.float()
            return float((a - b).pow(2).sum().sqrt() / b.pow(2).sum().sqrt())

        # relative L2 error of the ssm on this structured state (seed 3), measured: pipeline q4 (per_token, no RH, symmetric) 0.047;
        # svd at the pipeline's 1.5 bit: 0.214 with none weights, 0.583 with the diag weights (they minimise the layer-output error,
        # not the plain L2 error measured here, hence the much looser bar).  Bars = measured + ~15 %.
        bar = 0.15 if ssm_codec == "default" else (0.25 if _svd_weights_kind() == "none" else 0.65)
        assert rel(dst.ssm, src.ssm) < bar, ssm_codec
        assert rel(dst.conv, src.conv) < 0.2          # conv path is shared and unchanged
        desc = MemoryLayoutDesc(shapes=[raw.shape], dtypes=[raw.dtype])
        estimate = _KVWeaveCodec.estimate_mamba_serialized_size(desc, layouts, block, options.conv_qkv_split)
        assert len(payload) <= estimate, (len(payload), estimate)

    def test_svd_payload_is_deterministic_and_flagged(self):
        codec, layouts, options, raw, block = self._case("svd")
        a = codec.encode_chunk("mamba", layouts, block, options, raw)
        b = codec.encode_chunk("mamba", layouts, block, options, raw)
        assert a == b
        _, ssm_payload = codec.unpack_mamba_payloads(a)
        n = ssm_payload[1]                       # framed: flag 3 | n layers | layer ids | GSP1
        assert ssm_payload[0] == 3 and n == 8 and list(ssm_payload[2:2 + n]) == list(range(8))
        assert ssm_payload[2 + n:6 + n] == b"GSP1"


@requires_xpu
class TestL3PagedEquivalence:
    """The paged route (what the pipeline runs) against the path before it, independent of ``TEST_PAGED``: the payload the
    kernels write from the pages equals the gathered-chunk payload, and the pages a paged decode writes equal decode_chunk +
    scatter_cpu_to_paged_kv.  Everything outside the written bytes (padding, other blocks) must stay untouched."""

    @staticmethod
    def _blank(pages):
        return {name: torch.full_like(t, 0.3333) for name, t in pages.items()}      # recognisable fill

    @pytest.mark.parametrize("ssm_codec", SSM_CODECS)
    def test_mamba_paged_store_matches_encode_chunk(self, ssm_codec):
        if ssm_codec == "svd":
            from serde_helpers import _svd_kernels_available
            if not _svd_kernels_available():
                pytest.skip("XPU spectral kernels are not available")
        from serde_helpers import _mamba_paged_case
        c = _mamba_paged_case(seed=7, ssm_codec=ssm_codec)
        c.codec.paged_direct_encode = True
        assert c.codec.supports_paged_mamba_encode(c.layouts, c.options, 1)
        slot = torch.zeros(c.raw.numel() * c.raw.element_size() * 2, dtype=torch.uint8)
        sp = c.source
        n = c.codec.serialize_mamba_paged_into(sp.layer_ptrs, c.block_ids, sp.num_blocks, sp.page_stride_bytes,
                                               c.layouts, c.options, slot)
        dense = c.codec.encode_chunk("mamba", c.layouts, c.block_size, c.options, c.raw)
        assert bytes(slot[:n].numpy()) == bytes(dense)

    @pytest.mark.parametrize("skip_blocks", [0, 1])
    @pytest.mark.parametrize("ssm_codec", SSM_CODECS)
    def test_mamba_paged_decode_matches_decode_chunk_scatter(self, ssm_codec, skip_blocks):
        if ssm_codec == "svd":
            from serde_helpers import _svd_kernels_available
            if not _svd_kernels_available():
                pytest.skip("XPU spectral kernels are not available")
        from lmcache.v1.client.transfer_context.base import scatter_cpu_to_paged_kv
        from lmcache.v1.client.transfer_context.paged_kv import paged_block_ids_tensor, prepare_paged_mamba_source
        from serde_helpers import _mamba_paged_case
        c = _mamba_paged_case(seed=7, ssm_codec=ssm_codec)
        c.codec.paged_direct_decode = True
        payload = torch.frombuffer(bytearray(c.codec.encode_chunk("mamba", c.layouts, c.block_size, c.options, c.raw)),
                                   dtype=torch.uint8)
        # reference: dense decode of the chunk, then the baseline scatter (a skipped block is simply not scattered)
        reference, pristine, target = (self._blank(c.pages) for _ in range(3))
        dense = torch.empty_like(c.raw_chunk)
        c.codec.decode_chunk("mamba", c.layouts, c.block_size, dense.shape, dense.dtype, payload, None, dense)
        if not skip_blocks:
            scatter_cpu_to_paged_kv(reference, c.ids, [dense], 1)
        else:
            reference = {k: v.clone() for k, v in pristine.items()}
        tgt = prepare_paged_mamba_source(target)
        c.codec.deserialize_mamba_paged(payload, tgt.layer_ptrs, paged_block_ids_tensor(c.ids, tgt.device),
                                        tgt.num_blocks, tgt.page_stride_bytes, c.layouts, skip_blocks)
        torch.xpu.synchronize()
        conv, ssm = c.layouts
        for name in target:
            got = target[name].view(torch.uint8).view(tgt.num_blocks, -1).cpu()
            want = reference[name].view(torch.uint8).view(tgt.num_blocks, -1).cpu()
            base = pristine[name].view(torch.uint8).view(tgt.num_blocks, -1).cpu()
            mask = torch.zeros(got.shape[1], dtype=torch.bool)       # the conv / ssm bytes of a page
            for sub in (conv, ssm):
                mask[sub.byte_offset:sub.byte_offset + sub.byte_length] = True
            for block in range(tgt.num_blocks):
                if block in c.ids and not skip_blocks:
                    assert torch.equal(got[block][mask], want[block][mask]), (name, block)       # == decode_chunk + scatter
                    assert torch.equal(got[block][~mask], base[block][~mask]), (name, block)     # padding untouched
                else:
                    assert torch.equal(got[block], base[block]), (name, block)                   # other / skipped blocks

    @pytest.mark.parametrize("dtype", [torch.float16, *FP8_DTYPES], ids=["fp16", "fp8_e4m3", "fp8_e5m2"])
    @pytest.mark.parametrize("method", ["per_channel", "per_token"])
    def test_fused_paged_store_matches_encode_chunk_into(self, method, dtype):
        from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout
        from serde_helpers import _fused_paged_case
        c = _fused_paged_case(method, dtype=dtype)
        c.codec.paged_direct_encode = True
        s = c.source
        assert c.codec.supports_paged_fused_encode(s.hidden, c.block_size)
        slot = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
        n = c.codec.serialize_fused_paged(s.layer_ptrs, c.block_ids, s.block_size, s.block_stride_elems, s.num_blocks,
                                          s.dtype, s.hidden, slot)
        dense = torch.zeros_like(slot)
        w = c.codec.encode_chunk_into("attention", None, 64, None, c.raw, dense, AttentionPlaneLayout.FUSED_KV)
        assert n == w and bytes(slot[:n].numpy()) == bytes(dense[:w].numpy())

    @staticmethod
    def _queue_gpu_work():
        """Leave ~100 ms of work queued, so a nonblocking call really runs behind it."""
        a = torch.randn(2048, 2048, device="xpu", dtype=torch.float16)
        for _ in range(30):
            a = (a @ a) / 2048

    @pytest.mark.parametrize("method", ["per_channel", "per_token"])
    def test_fused_paged_decode_nonblocking_matches_blocking(self, method):
        """nonblocking=True only enqueues; after a sync the paged KV equals the blocking decode."""
        from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout
        from lmcache.v1.client.transfer_context.paged_kv import paged_block_ids_tensor, prepare_paged_fused_source
        from serde_helpers import _fused_paged_case
        c = _fused_paged_case(method)
        c.codec.paged_direct_decode = True
        if not hasattr(c.codec, "supports_nonblocking_paged_decode"):
            pytest.skip("this LMCache has no nonblocking paged decode")
        assert c.codec.supports_nonblocking_paged_decode()
        slot = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
        written = c.codec.encode_chunk_into("attention", None, 64, None, c.raw, slot, AttentionPlaneLayout.FUSED_KV)
        chunk = slot[:written].clone()      # must stay alive until the stream has run the decode
        results = []
        for nonblocking in (False, True):
            target = self._blank(c.pages)
            tgt = prepare_paged_fused_source(target)
            ids = paged_block_ids_tensor(c.ids, tgt.device)
            torch.xpu.synchronize()
            if nonblocking:
                self._queue_gpu_work()
            c.codec.deserialize_fused_paged(chunk, tgt.layer_ptrs, ids, tgt.block_size, tgt.block_stride_elems,
                                            tgt.num_blocks, 0, tgt.dtype, tgt.hidden, nonblocking=nonblocking)
            torch.xpu.current_stream().synchronize()
            results.append({k: v.cpu().view(torch.uint8) for k, v in target.items()})
        # Bitwise: the pages are raw bytes viewed as fp16 and hold NaNs, which never compare equal.
        for name in results[0]:
            assert torch.equal(results[0][name], results[1][name]), name

    @pytest.mark.parametrize("ssm_codec", SSM_CODECS)
    def test_mamba_paged_decode_nonblocking_matches_blocking(self, ssm_codec):
        """Same for Mamba pages; the svd ssm codec is reported as not nonblocking."""
        if ssm_codec == "svd":
            from serde_helpers import _svd_kernels_available
            if not _svd_kernels_available():
                pytest.skip("XPU spectral kernels are not available")
        from lmcache.v1.client.transfer_context.paged_kv import paged_block_ids_tensor, prepare_paged_mamba_source
        from serde_helpers import _mamba_paged_case
        c = _mamba_paged_case(seed=7, ssm_codec=ssm_codec)
        c.codec.paged_direct_decode = True
        if not hasattr(c.codec, "supports_nonblocking_paged_decode"):
            pytest.skip("this LMCache has no nonblocking paged decode")
        assert c.codec.supports_nonblocking_paged_decode(c.options) == (ssm_codec != "svd")
        payload = torch.frombuffer(bytearray(c.codec.encode_chunk("mamba", c.layouts, c.block_size, c.options, c.raw)),
                                   dtype=torch.uint8)
        results = []
        for nonblocking in (False, True):
            target = self._blank(c.pages)
            tgt = prepare_paged_mamba_source(target)
            ids = paged_block_ids_tensor(c.ids, tgt.device)
            torch.xpu.synchronize()
            if nonblocking:
                self._queue_gpu_work()
            c.codec.deserialize_mamba_paged(payload, tgt.layer_ptrs, ids, tgt.num_blocks, tgt.page_stride_bytes,
                                            c.layouts, 0, nonblocking=nonblocking)
            torch.xpu.current_stream().synchronize()
            results.append({k: v.cpu().view(torch.uint8) for k, v in target.items()})
        # Bitwise: the pages are raw bytes viewed as fp16 and hold NaNs, which never compare equal.
        for name in results[0]:
            assert torch.equal(results[0][name], results[1][name]), name

    @pytest.mark.parametrize("method", ["per_channel", "per_token"])
    def test_fused_paged_store_nonblocking_matches_blocking(self, method):
        """nonblocking=True only enqueues; once the stream is synchronized the slot holds the same bytes."""
        from serde_helpers import _fused_paged_case
        c = _fused_paged_case(method)
        c.codec.paged_direct_encode = True
        if not hasattr(c.codec, "supports_nonblocking_paged_encode"):
            pytest.skip("this LMCache has no nonblocking paged encode")
        assert c.codec.supports_nonblocking_paged_encode()
        s = c.source
        args = (s.layer_ptrs, c.block_ids, s.block_size, s.block_stride_elems, s.num_blocks, s.dtype, s.hidden)
        blocking = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
        n = c.codec.serialize_fused_paged(*args, blocking)
        eager = torch.zeros_like(blocking)
        m = c.codec.serialize_fused_paged(*args, eager, nonblocking=True)
        torch.xpu.current_stream().synchronize()
        assert m == n and bytes(eager[:m].numpy()) == bytes(blocking[:n].numpy())

    @pytest.mark.parametrize("ssm_codec", SSM_CODECS)
    def test_mamba_paged_store_nonblocking_matches_encode_chunk(self, ssm_codec):
        """Same bytes as encode_chunk once the stream is synchronized; svd is reported as not nonblocking."""
        if ssm_codec == "svd":
            from serde_helpers import _svd_kernels_available
            if not _svd_kernels_available():
                pytest.skip("XPU spectral kernels are not available")
        from serde_helpers import _mamba_paged_case
        c = _mamba_paged_case(seed=7, ssm_codec=ssm_codec)
        c.codec.paged_direct_encode = True
        if not hasattr(c.codec, "supports_nonblocking_paged_encode"):
            pytest.skip("this LMCache has no nonblocking paged encode")
        assert c.codec.supports_nonblocking_paged_encode(c.options) == (ssm_codec != "svd")
        slot = torch.zeros(c.raw.numel() * c.raw.element_size() * 2, dtype=torch.uint8)
        sp = c.source
        n = c.codec.serialize_mamba_paged_into(sp.layer_ptrs, c.block_ids, sp.num_blocks, sp.page_stride_bytes,
                                               c.layouts, c.options, slot, nonblocking=True)
        torch.xpu.current_stream().synchronize()
        dense = c.codec.encode_chunk("mamba", c.layouts, c.block_size, c.options, c.raw)
        assert bytes(slot[:n].numpy()) == bytes(dense)

    @pytest.mark.parametrize("dtype", [torch.float16, *FP8_DTYPES], ids=["fp16", "fp8_e4m3", "fp8_e5m2"])
    @pytest.mark.parametrize("skip_blocks", [0, 1])
    @pytest.mark.parametrize("method", ["per_channel", "per_token"])
    def test_fused_paged_decode_matches_decode_chunk_scatter(self, method, skip_blocks, dtype):
        from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout
        from lmcache.v1.client.transfer_context.base import scatter_cpu_to_paged_kv
        from lmcache.v1.client.transfer_context.paged_kv import paged_block_ids_tensor
        from serde_helpers import _fused_paged_case
        c = _fused_paged_case(method, dtype=dtype)
        c.codec.paged_direct_decode = True
        s = c.source
        assert c.codec.supports_paged_fused_decode(s.hidden, c.block_size)
        layout = AttentionPlaneLayout.FUSED_KV
        slot = torch.zeros(c.raw.numel() * c.raw.element_size(), dtype=torch.uint8)
        written = c.codec.encode_chunk_into("attention", None, 64, None, c.raw, slot, layout)
        chunk = slot[:written].clone()
        reference, pristine, target = (self._blank(c.pages) for _ in range(3))
        dense = torch.empty_like(c.raw)
        c.codec.decode_chunk("attention", None, 64, c.raw.shape, c.raw.dtype, chunk, layout, dense)
        if not skip_blocks:
            scatter_cpu_to_paged_kv(reference, c.ids, [dense], 1)
        else:
            reference = {k: v.clone() for k, v in pristine.items()}
        from lmcache.v1.client.transfer_context.paged_kv import prepare_paged_fused_source
        tgt = prepare_paged_fused_source(target)
        c.codec.deserialize_fused_paged(chunk, tgt.layer_ptrs, paged_block_ids_tensor(c.ids, tgt.device), tgt.block_size,
                                        tgt.block_stride_elems, tgt.num_blocks, skip_blocks, tgt.dtype, tgt.hidden)
        torch.xpu.synchronize()
        for name in target:
            assert torch.equal(target[name].cpu(), reference[name].cpu()), name


class TestL3Fp8Attention:
    """Fused-K/V attention of an fp8 KV cache: the engine hands the codec ``uint8`` bytes and ``kv_fp8_dtype`` says which fp8 format
    they are (LMCACHE_MP_KVWEAVE_KV_CACHE_DTYPE); the payload header records the format and decode writes the bytes back."""

    @pytest.mark.parametrize("device", ["cpu", pytest.param("xpu", marks=requires_xpu)])
    @pytest.mark.parametrize("fp8", FP8_DTYPES)
    @pytest.mark.parametrize("method", ["per_channel", "per_token"])
    def test_encode_decode_roundtrip(self, device, fp8, method):
        from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout

        codec = _codec(device=device, scaling_method=method, num_threads=8, **_fp8_codec_kwargs(fp8))
        assert codec.supports_fp8_attention()
        raw = _fused_attention_raw(seed=7, pinned=(device == "xpu"), dtype=fp8)
        assert raw.dtype == torch.uint8
        layout = AttentionPlaneLayout.FUSED_KV
        slot = torch.zeros(raw.numel(), dtype=torch.uint8)
        n = codec.encode_chunk_into("attention", None, 64, None, raw, slot, layout)
        chunk = slot[:n].clone()
        assert chunk[:4].numpy().tobytes() == b"KVW6"

        restored = torch.empty_like(raw)
        codec.decode_chunk("attention", None, 64, raw.shape, raw.dtype, chunk, layout, restored)
        diff = (restored.view(fp8).float() - raw.view(fp8).float()).abs()
        print(f"ACC | l3_fp8 device={device} {fp8} scaling={method} | max_err={diff.max().item():.6f} mean_err={diff.mean().item():.6f}")
        assert diff.max().item() < 0.30 and diff.mean().item() < 0.05          # observed ~0.19 / 0.024 on this clipped data

    def test_header_records_the_fp8_format(self):
        from lmcache.v1.distributed.serde.kvweave.kvweave_config import AttentionPlaneLayout

        codes = {}
        for fp8 in (torch.float8_e4m3fn, torch.float8_e5m2):
            codec = _codec(device="cpu", scaling_method="per_token", num_threads=8, **_fp8_codec_kwargs(fp8))
            raw = _fused_attention_raw(seed=8, pinned=False, dtype=fp8)[:2]
            chunk = torch.frombuffer(bytearray(codec.encode_chunk("attention", None, 64, None, raw,
                                                                  AttentionPlaneLayout.FUSED_KV)), dtype=torch.uint8)
            codes[fp8] = chunk[5].item()                                     # header dtype code
        assert codes == {torch.float8_e4m3fn: 3, torch.float8_e5m2: 4}

    def test_fp8_support_needs_the_format_and_a_scaling_that_supports_it(self):
        assert not _codec(device="cpu", scaling_method="per_token").supports_fp8_attention()
        assert _codec(device="cpu", scaling_method="per_token", kv_fp8_dtype=torch.float8_e4m3fn).supports_fp8_attention()
        assert not _codec(device="cpu", scaling_method="per_tensor", kv_fp8_dtype=torch.float8_e4m3fn).supports_fp8_attention()
