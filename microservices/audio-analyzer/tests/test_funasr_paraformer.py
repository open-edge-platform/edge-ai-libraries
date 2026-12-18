# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Tests for the FunASR Paraformer provider (Chinese/English ASR).

The provider also supports images built without ``funasr``: the module imports
cleanly and the instantiation guard raises an actionable error.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import yaml


class FunASRBuildDefaultsTests(unittest.TestCase):
    def test_dockerfile_and_compose_enable_funasr_by_default(self):
        root = Path(__file__).resolve().parents[1]
        dockerfile = (root / "docker/Dockerfile").read_text(encoding="utf-8")
        compose = yaml.safe_load((root / "docker-compose.yml").read_text(encoding="utf-8"))

        self.assertIn('ARG INSTALL_CJK="true"', dockerfile.splitlines())
        self.assertEqual(
            compose["services"]["audio-analyzer"]["build"]["args"]["INSTALL_CJK"],
            "${INSTALL_CJK:-true}",
        )

    def test_cjk_requirements_are_pinned_and_constrained(self):
        root = Path(__file__).resolve().parents[1]
        dockerfile = (root / "docker/Dockerfile").read_text(encoding="utf-8")
        requirements = [line.strip() for line in (root / "requirements-cjk.txt").read_text(
            encoding="utf-8"
        ).splitlines() if line.strip() and not line.lstrip().startswith("#")]
        constraints = set((root / "requirements-lock.txt").read_text(encoding="utf-8").splitlines())

        self.assertIn("install -r requirements-cjk.txt -c requirements-lock.txt", dockerfile)
        for requirement in requirements:
            self.assertRegex(requirement, r"^[A-Za-z0-9._-]+==[^=<>!~\s]+$")
            self.assertIn(requirement, constraints)


class ParaformerProviderTests(unittest.TestCase):
    def test_transcription_requests_token_and_sentence_timestamps(self):
        import components.asr.funasr.paraformer as pf

        provider = object.__new__(pf.Paraformer)
        provider.model_key = "paraformer-zh"
        provider.language = "zh"
        provider.model = MagicMock()
        provider.model.generate.return_value = [{
            "text": "test",
            "sentence_info": [{"start": 100, "end": 900, "text": "test"}],
        }]
        result = provider.transcribe("recording.wav")
        provider.model.generate.assert_called_once_with(
            input="recording.wav", pred_timestamp=True,
            sentence_timestamp=True, batch_size_s=300,
        )
        self.assertEqual(result["segments"], [{"start": 0.1, "end": 0.9, "text": "test"}])

    def test_english_model_without_timestamps_returns_text(self):
        import components.asr.funasr.paraformer as pf

        provider = object.__new__(pf.Paraformer)
        provider.model_key = "paraformer-en"
        provider.language = "en"
        provider.model = MagicMock()
        provider.model.generate.return_value = [{"text": "Hello."}]
        result = provider.transcribe("recording.wav")

        provider.model.generate.assert_called_once_with(
            input="recording.wav", pred_timestamp=False, sentence_timestamp=False, batch_size_s=300,
        )
        self.assertEqual(result["text"], "Hello.")

    def test_english_text_without_segments_gets_one_segment_per_chunk(self):
        # paraformer-en predicts no timestamps; its text must still reach the
        # segments that subtitles, timestamped transcripts and diarization use.
        import tempfile

        import components.asr_component as module

        asr = MagicMock()
        asr.transcribe.return_value = {"text": "Hello there.", "segments": [], "language": "en"}
        comp = module.ASRComponent.__new__(module.ASRComponent)
        comp.session_id = comp.speaker_scope_id = "s1"
        comp.provider = "funasr"
        comp.temperature = 0.0
        comp.enable_diarization = False
        comp.pyannote_diarizer = None
        comp.asr = asr
        comp.all_segments = []
        comp.hallucination_phrase_filter = False
        comp._hallucination_phrases = set()
        comp.repetition_penalty = 1.0
        comp.speaker_options = None
        comp._file_diarization = None
        comp._file_speakers = None
        comp._file_matches = {}
        chunk = {"chunk_path": "c1.wav", "start_time": 10.0, "end_time": 14.5, "chunk_index": 1}

        with tempfile.TemporaryDirectory() as tmp, patch.object(module, "get_session_dir", return_value=tmp):
            (result,) = list(comp.process(iter([chunk])))

        self.assertEqual(result["segments"], [{"text": "Hello there.", "start": 10.0, "end": 14.5}])
        self.assertEqual(result["text"].strip(), "Hello there.")
        self.assertEqual(comp.all_segments, result["segments"])

    def test_silent_input_is_an_empty_ok_decode_not_an_error(self):
        import components.asr.funasr.paraformer as pf
        from prometheus_client import REGISTRY
        from utils.service_metrics import decode_context

        labels = {"operation": "upload", "mode": "buffered", "pool": "final", "provider": "funasr",
                  "runtime": "funasr", "model": "paraformer-en", "device": "CPU", "precision": "default"}

        def attempts(outcome):
            return REGISTRY.get_sample_value("audio_analyzer_native_decode_attempts_total",
                                             {**labels, "outcome": outcome}) or 0

        provider = object.__new__(pf.Paraformer)
        provider.model_key = "paraformer-en"
        provider.language = "en"
        provider.model = MagicMock()
        provider.model.generate.side_effect = RuntimeError("mat1 and mat2 shapes cannot be multiplied (2x0 and 8x16)")
        before = attempts("ok"), attempts("error")
        with decode_context(labels, "recording.wav"):
            result = provider.transcribe("recording.wav")

        self.assertEqual(result["text"], "")
        self.assertEqual((attempts("ok"), attempts("error")), (before[0] + 1, before[1]))

    def test_transcription_errors_are_not_returned_as_empty_success(self):
        import components.asr.funasr.paraformer as pf

        provider = object.__new__(pf.Paraformer)
        provider.model_key = "paraformer-zh"
        provider.language = "zh"
        provider.model = MagicMock()
        provider.model.generate.side_effect = KeyError("timestamp")
        with self.assertRaises(KeyError):
            provider.transcribe("recording.wav")

    def test_module_imports_without_funasr(self):
        # The whole point of the lazy import: this must not require funasr.
        import components.asr.funasr.paraformer as pf

        self.assertEqual(
            set(pf.FUNASR_MODEL_MAP),
            {"paraformer-zh", "paraformer-en", "paraformer-online"},
        )
        self.assertEqual(pf._MODEL_LANGUAGE["paraformer-zh"], "zh")
        self.assertEqual(pf._MODEL_LANGUAGE["paraformer-en"], "en")

    def test_loads_all_three_provisioned_snapshots_locally(self):
        import components.asr.funasr.paraformer as pf

        fake_funasr = types.ModuleType("funasr")
        fake_funasr.AutoModel = MagicMock()
        with patch.dict(sys.modules, {"funasr": fake_funasr}), \
             patch.object(pf, "get_local_model", side_effect=["asr", "vad", "punc"]) as download:
            pf.Paraformer("paraformer-zh")
        self.assertEqual(download.call_count, 3)
        self.assertEqual(download.call_args_list[0].args, (pf.FUNASR_MODEL_MAP["paraformer-zh"], "v2.0.4"))
        self.assertEqual(download.call_args_list[1].args, (pf.FUNASR_VAD_MODEL, "v2.0.4"))
        self.assertEqual(download.call_args_list[2].args, (pf.FUNASR_PUNC_MODEL, "v2.0.4"))
        for call in download.call_args_list:
            self.assertEqual(call.kwargs, {
                "hub": "modelscope", "required_files": ["config.yaml", "model.pt"],
            })
        fake_funasr.AutoModel.assert_called_once_with(
            model="asr", vad_model="vad", punc_model="punc",
            device="cpu", disable_update=True,
        )

    def test_revision_override_only_changes_asr_snapshot(self):
        import components.asr.funasr.paraformer as pf

        fake_funasr = types.ModuleType("funasr")
        fake_funasr.AutoModel = MagicMock()
        with patch.dict(sys.modules, {"funasr": fake_funasr}), \
             patch.object(pf, "get_local_model", return_value="local") as download:
            pf.Paraformer("paraformer-zh", revision="custom-commit")
        self.assertEqual(download.call_args_list[0].args[1], "custom-commit")
        self.assertEqual(download.call_args_list[1].args[1], pf._MODEL_REVISIONS[pf.VAD_MODEL])
        self.assertEqual(download.call_args_list[2].args[1], pf._MODEL_REVISIONS[pf.PUNC_MODEL])

    def test_custom_companions_do_not_inherit_default_repository_revisions(self):
        import components.asr.funasr.paraformer as pf

        fake_funasr = types.ModuleType("funasr")
        fake_funasr.AutoModel = MagicMock()
        with patch.dict(sys.modules, {"funasr": fake_funasr}), \
             patch.object(pf, "VAD_MODEL", "custom/vad"), \
             patch.object(pf, "PUNC_MODEL", "custom/punc"), \
             patch.object(pf, "get_local_model", return_value="local") as download:
            pf.Paraformer("paraformer-zh")
        self.assertEqual(download.call_args_list[1].args, ("custom/vad", None))
        self.assertEqual(download.call_args_list[2].args, ("custom/punc", None))

    def test_invalid_model_name_raises_value_error(self):
        import components.asr.funasr.paraformer as pf

        with self.assertRaises(ValueError):
            pf.Paraformer("not-a-real-model")

    def test_valid_model_without_funasr_raises_runtime_error(self):
        import components.asr.funasr.paraformer as pf

        with patch.dict(sys.modules, {"funasr": None}), self.assertRaises(RuntimeError) as ctx:
            pf.Paraformer("paraformer-zh")
        self.assertIn("requirements-cjk.txt", str(ctx.exception))


class ResolveBackendRoutingTests(unittest.TestCase):
    """Verify _resolve_backend routes funasr correctly without breaking others."""

    def test_funasr_routes_to_paraformer_on_cpu(self):
        from components.asr_component import ASRComponent

        cls, _key, device = ASRComponent._resolve_backend("funasr", "paraformer-zh", "CPU")
        self.assertEqual(cls.__name__, "Paraformer")
        self.assertEqual(device, "cpu")

    def test_existing_whisper_routing_unchanged(self):
        from components.asr_component import ASRComponent, config

        module = types.ModuleType("components.asr.openvino.whisper")
        module.Whisper = type("Whisper", (), {})
        with (
            patch.dict(sys.modules, {module.__name__: module}),
            patch.object(config.app, "use_ov_genai", False),
        ):
            cls, _key, device = ASRComponent._resolve_backend("openvino", "whisper-base", "GPU")
        self.assertIs(cls, module.Whisper)
        self.assertEqual(device, "GPU")

    def test_unsupported_combination_raises(self):
        from components.asr_component import ASRComponent

        with self.assertRaises(ValueError):
            ASRComponent._resolve_backend("funasr", "whisper-base", "CPU")


if __name__ == "__main__":
    unittest.main()
