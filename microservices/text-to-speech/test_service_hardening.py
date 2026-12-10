import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import call, patch

from fastapi.testclient import TestClient

import main


class ServiceHardeningTests(unittest.TestCase):
    def setUp(self):
        self._cors_env = os.environ.get("TEXT_TO_SPEECH_CORS_ALLOW_ORIGINS")
        os.environ["TEXT_TO_SPEECH_CORS_ALLOW_ORIGINS"] = "http://127.0.0.1,http://localhost"

    def tearDown(self):
        if self._cors_env is None:
            os.environ.pop("TEXT_TO_SPEECH_CORS_ALLOW_ORIGINS", None)
        else:
            os.environ["TEXT_TO_SPEECH_CORS_ALLOW_ORIGINS"] = self._cors_env

    @staticmethod
    def _warmup_result():
        return {
            "audio": [0.0],
            "sampling_rate": 16000,
            "model": "test-model",
            "variant": "default",
            "speaker": "default",
            "language": "English",
            "instructions": None,
            "duration": 0.0,
        }

    @staticmethod
    def _synth_result(speaker="Ryan"):
        """A pipeline result complete enough for the /v1/audio/speech response."""
        result = ServiceHardeningTests._warmup_result()
        result["speaker"] = speaker
        result["session_id"] = "test-session"
        return result

    @staticmethod
    def _stream_result(speaker="Ryan"):
        return [{
            "index": 0,
            "audio": [0.0],
            "sampling_rate": 16000,
            "duration": 0.0,
            "speaker": speaker,
            "language": "English",
        }]

    @staticmethod
    def _openai_error(message, error_type, *, param=None, code=None):
        return {
            "error": {
                "message": message,
                "type": error_type,
                "param": param,
                "code": code,
            }
        }

    def test_lifespan_warmup_uses_pipeline_without_persisting_output(self):
        async def _run_lifespan():
            with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as mock_pipeline:
                mock_pipeline.return_value.synthesize.return_value = self._warmup_result()
                async with main.lifespan(main.app):
                    pass

                mock_pipeline.assert_called_once_with(session_id="startup-warmup")
                tts_cfg = main.config.models.tts
                self.assertEqual(
                    mock_pipeline.return_value.synthesize.call_args_list,
                    [
                        call(
                            text=text,
                            speaker=tts_cfg.default_speaker,
                            language=tts_cfg.default_language,
                            persist_output=False,
                        )
                        for text in main._warmup_sentences()
                    ],
                )

        asyncio.run(_run_lifespan())

    def test_warmup_uses_configured_sentences(self):
        with patch.object(main.config, "warmup", SimpleNamespace(sentences=["Hi.", " ", "A longer reply."]), create=True):
            self.assertEqual(main._warmup_sentences(), ["Hi.", "A longer reply."])

    def test_warmup_falls_back_to_legacy_input_without_config(self):
        for warmup in (None, SimpleNamespace(sentences=[]), SimpleNamespace()):
            with patch.object(main.config, "warmup", warmup, create=True):
                self.assertEqual(main._warmup_sentences(), ["warmup"])

    def test_warmup_failure_on_one_sentence_continues_and_never_raises(self):
        with patch.object(main.config, "warmup", SimpleNamespace(sentences=["One.", "Two."]), create=True), \
                patch("main.Pipeline") as mock_pipeline:
            mock_pipeline.return_value.synthesize.side_effect = [RuntimeError("boom"), self._warmup_result()]
            main._run_startup_warmup()
        self.assertEqual(mock_pipeline.return_value.synthesize.call_count, 2)

    def test_generate_speech_returns_400_for_value_error(self):
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.openai_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            mock_pipeline.return_value.synthesize.side_effect = ValueError("bad voice")
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={"model": "qwen-tts", "input": "hello", "response_format": "wav"},
                )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            self._openai_error("bad voice", "invalid_request_error", code="invalid_request"),
        )

    def test_generate_speech_returns_503_for_runtime_error(self):
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.openai_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            mock_pipeline.return_value.synthesize.side_effect = RuntimeError("boom")
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={"model": "qwen-tts", "input": "hello", "response_format": "wav"},
                )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json(),
            self._openai_error(
                "Speech synthesis is temporarily unavailable",
                "server_error",
                code="service_unavailable",
            ),
        )

    def test_generate_speech_returns_500_for_unexpected_error(self):
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.openai_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            mock_pipeline.return_value.synthesize.side_effect = Exception("boom")
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={"model": "qwen-tts", "input": "hello", "response_format": "wav"},
                )
        self.assertEqual(response.status_code, 500)
        self.assertEqual(
            response.json(),
            self._openai_error("Speech synthesis failed", "server_error", code="internal_error"),
        )

    def test_generate_speech_rejects_oversized_input(self):
        oversized_text = "a" * 5001
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={"model": "qwen-tts", "input": oversized_text, "response_format": "wav"},
                )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["type"], "invalid_request_error")
        self.assertEqual(response.json()["error"]["param"], "input")

    def test_generate_speech_rejects_whitespace_only_input(self):
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={"model": "microsoft/speecht5_tts", "input": "   ", "response_format": "wav"},
                )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json(),
            self._openai_error(
                "Value error, Input text is required",
                "invalid_request_error",
                param="input",
                code="invalid_request",
            ),
        )

    def test_generate_speech_rejects_speecht5_instructions_before_synthesis(self):
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.openai_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={
                        "model": "microsoft/speecht5_tts",
                        "input": "hello",
                        "instructions": "Speak like a pirate",
                        "response_format": "wav",
                    },
                )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            self._openai_error(
                "SpeechT5 does not support free-form voice instructions.",
                "invalid_request_error",
                code="invalid_request",
            ),
        )
        mock_pipeline.assert_not_called()

    def test_generate_speech_rejects_speecht5_unsupported_voice_before_synthesis(self):
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.openai_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={
                        "model": "microsoft/speecht5_tts",
                        "input": "hello",
                        "voice": "NotRyan",
                        "response_format": "wav",
                    },
                )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            self._openai_error(
                "Unsupported voice 'NotRyan'. "
                "Supported voices: Ryan, Miles, Aaron, Nora, Elena, Kabir, Angus.",
                "invalid_request_error",
                code="invalid_request",
            ),
        )
        mock_pipeline.assert_not_called()

    def test_generate_speech_accepts_speecht5_alternate_bundled_voice(self):
        """A bundled voice other than the configured default must reach the pipeline."""
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.openai_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            mock_pipeline.return_value.synthesize.return_value = self._synth_result("Nora")
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={
                        "model": "microsoft/speecht5_tts",
                        "input": "hello",
                        "voice": "Nora",
                        "response_format": "wav",
                    },
                )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(mock_pipeline.return_value.synthesize.call_args.kwargs["speaker"], "Nora")

    def test_generate_speech_passes_requested_device_to_pipeline(self):
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.openai_endpoints.resolve_tts_device", return_value="GPU"), patch("api.openai_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            mock_pipeline.return_value.synthesize.return_value = self._synth_result("Ryan")
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={
                        "model": "microsoft/speecht5_tts",
                        "input": "hello",
                        "voice": "Ryan",
                        "device": "GPU",
                        "response_format": "wav",
                    },
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(mock_pipeline.call_args.kwargs["device"], "GPU")

    def test_generate_speech_rejects_unknown_device(self):
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={"input": "hello", "device": "AUTO", "response_format": "wav"},
                )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["param"], "device")

    def test_generate_speech_uses_configured_device_when_omitted(self):
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.openai_endpoints.resolve_tts_device", return_value="CPU") as resolve_device, patch("api.openai_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            mock_pipeline.return_value.synthesize.return_value = self._synth_result("Ryan")
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={"input": "hello", "voice": "Ryan", "response_format": "wav"},
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(resolve_device.call_args.args[2], main.config.models.tts.device)
        self.assertEqual(mock_pipeline.call_args.kwargs["device"], "CPU")

    def test_stream_speech_passes_requested_device_to_pipeline(self):
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.streaming_endpoints.resolve_tts_device", return_value="GPU"), patch("api.streaming_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            mock_pipeline.return_value.synthesize_stream.return_value = self._stream_result()
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech/stream",
                    json={"input": "hello", "device": "GPU"},
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(mock_pipeline.call_args.kwargs["device"], "GPU")

    def test_stream_speech_uses_configured_device_when_omitted(self):
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.streaming_endpoints.resolve_tts_device", return_value="CPU") as resolve_device, patch("api.streaming_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            mock_pipeline.return_value.synthesize_stream.return_value = self._stream_result()
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech/stream",
                    json={"input": "hello"},
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(resolve_device.call_args.args[2], main.config.models.tts.device)
        self.assertEqual(mock_pipeline.call_args.kwargs["device"], "CPU")

    def test_stream_speech_rejects_unavailable_device_before_streaming(self):
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.streaming_endpoints.resolve_tts_device", side_effect=ValueError("Requested TTS device 'GPU' is not visible in this runtime.")), patch("api.streaming_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech/stream",
                    json={"input": "hello", "device": "GPU"},
                )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            self._openai_error(
                "Requested TTS device 'GPU' is not visible in this runtime.",
                "invalid_request_error",
                code="invalid_request",
            ),
        )
        mock_pipeline.assert_not_called()

    def test_generate_speech_accepts_speecht5_cmu_arctic_alias(self):
        """CMU Arctic ids are accepted as aliases for the display names."""
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.openai_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            mock_pipeline.return_value.synthesize.return_value = self._synth_result("Ryan")
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={
                        "model": "microsoft/speecht5_tts",
                        "input": "hello",
                        "voice": "bdl",
                        "response_format": "wav",
                    },
                )
        self.assertEqual(response.status_code, 200)

    def test_generate_speech_rejects_non_english_language(self):
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.openai_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            mock_pipeline.return_value.synthesize.side_effect = ValueError("Only English is currently supported for speech synthesis.")
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={
                        "model": "qwen-tts",
                        "input": "hello",
                        "language": "Spanish",
                        "response_format": "wav",
                    },
                )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            self._openai_error(
                "Only English is currently supported for speech synthesis.",
                "invalid_request_error",
                code="invalid_request",
            ),
        )

    def test_generate_speech_rejects_qwen_voice_design_voice_before_synthesis(self):
        with patch.object(main.config.models.tts, "name", "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice"), patch.object(main.config.models.tts, "model_variant", "voice_design"), patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.openai_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={
                        "model": "qwen-tts",
                        "input": "hello",
                        "voice": "Ryan",
                        "instructions": "Warm and calm",
                        "response_format": "wav",
                    },
                )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            self._openai_error(
                "Qwen voice_design does not accept the voice field. Describe the desired voice in instructions instead.",
                "invalid_request_error",
                code="invalid_request",
            ),
        )
        mock_pipeline.assert_not_called()

    def test_generate_speech_rejects_qwen_voice_design_without_instructions(self):
        with patch.object(main.config.models.tts, "name", "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice"), patch.object(main.config.models.tts, "model_variant", "voice_design"), patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.openai_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            with TestClient(main.app) as client:
                response = client.post(
                    "/v1/audio/speech",
                    json={
                        "model": "qwen-tts",
                        "input": "hello",
                        "response_format": "wav",
                    },
                )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            self._openai_error(
                "Qwen voice_design requires instructions describing the desired voice.",
                "invalid_request_error",
                code="invalid_request",
            ),
        )
        mock_pipeline.assert_not_called()

    def test_list_supported_voices_reports_english_only(self):
        model_info = {
            "model": "test-model",
            "supported_speakers": ["Ryan"],
            "supported_languages": ["English"],
            "default_language": "English",
        }
        with patch("main.ensure_model"), patch("main.preload_models"), patch("main.Pipeline") as warmup_pipeline, patch("api.custom_endpoints.Pipeline") as mock_pipeline:
            warmup_pipeline.return_value.synthesize.return_value = self._warmup_result()
            mock_pipeline.return_value.get_model_info.return_value = model_info
            with TestClient(main.app) as client:
                response = client.get("/v1/audio/voices")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["supported_languages"], ["English"])


class OpenVinoCompileCacheTests(unittest.TestCase):
    def _props(self, cache_dir):
        from components.tts import openvino as ov_tts

        tts_cfg = SimpleNamespace(ov_cache_dir=cache_dir)
        fake = SimpleNamespace(models=SimpleNamespace(tts=tts_cfg))
        with patch("utils.config_loader.config", fake):
            return ov_tts.compile_properties()

    def test_cache_dir_is_created_and_passed_as_cache_dir(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = os.path.join(tmp, "ov_cache")
            self.assertEqual(self._props(cache_dir), {"CACHE_DIR": cache_dir})
            self.assertTrue(os.path.isdir(cache_dir))

    def test_empty_cache_dir_disables_cache(self):
        self.assertEqual(self._props(""), {})
        self.assertEqual(self._props(None), {})

    def test_unwritable_cache_dir_disables_cache_instead_of_failing(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp, patch("os.access", return_value=False):
            self.assertEqual(self._props(tmp), {})


if __name__ == "__main__":
    unittest.main()