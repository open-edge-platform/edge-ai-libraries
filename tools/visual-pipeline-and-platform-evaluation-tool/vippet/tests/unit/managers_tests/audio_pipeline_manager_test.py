# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any
from unittest.mock import patch

import yaml

from internal_types import (
    InternalAudioPipeline,
    InternalAudioPipelineDefaults,
    InternalAudioPipelineOperation,
    InternalAudioPipelineVariant,
    InternalSpeechVoice,
)
from managers.audio_pipeline_manager import AudioPipelineManager


DEFAULT_TEXT = (
    "Welcome to Intel Performance Studio. This audio pipeline demonstrates clear "
    "text-to-speech synthesis, measures service latency, and produces a WAV file "
    "ready for playback on supported edge hardware."
)


class AudioPipelineManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        root = Path(self.temp_dir.name)
        self.pipeline_dir = root
        self.enterContext(patch.object(AudioPipelineManager, "_instance", None))
        self.enterContext(
            patch(
                "managers.audio_pipeline_manager.AUDIO_PIPELINES_DIR", self.pipeline_dir
            )
        )
        images_dir = root / "images"
        images_dir.mkdir()
        (images_dir / "audio.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    def test_retries_initialization_after_failure(self) -> None:
        with patch.object(
            AudioPipelineManager,
            "_load_pipelines",
            side_effect=[RuntimeError("invalid catalog"), {}],
        ) as initialize:
            with self.assertRaises(RuntimeError):
                AudioPipelineManager()
            manager = AudioPipelineManager()
            self.assertIs(manager, AudioPipelineManager())

        self.assertEqual(initialize.call_count, 2)

    def write_pipeline(self, filename: str, config: dict[str, Any]) -> None:
        (self.pipeline_dir / filename).write_text(
            yaml.safe_dump(config), encoding="utf-8"
        )
        AudioPipelineManager._instance = None

    def stt_config(self) -> dict[str, Any]:
        return {
            "name": "Speech to Text",
            "definition": "Transcribe the managed default recording.",
            "type": "audio",
            "operation": "speech_to_text",
            "tags": ["Audio", "Speech Recognition"],
            "thumbnail": "images/audio.png",
            "required_models": ["Whisper Base"],
            "variants": [
                {"name": "CPU", "device": "CPU"},
                {"name": "GPU", "device": "GPU"},
                {"name": "NPU", "device": "NPU"},
            ],
            "defaults": {"audio": "sample.wav", "language": "en"},
        }

    def tts_config(self) -> dict[str, Any]:
        return {
            "name": "Text to Speech",
            "definition": "Generate WAV audio from the default text.",
            "type": "audio",
            "operation": "text_to_speech",
            "tags": ["Audio", "Speech Synthesis"],
            "thumbnail": "images/audio.png",
            "required_models": ["SpeechT5"],
            "variants": [
                {"name": "CPU", "device": "CPU"},
                {"name": "GPU", "device": "GPU"},
            ],
            "defaults": {"text": DEFAULT_TEXT, "voice": "Ryan"},
        }

    def test_loads_stt_and_tts_definitions(self) -> None:
        self.write_pipeline("speech-to-text.yaml", self.stt_config())
        self.write_pipeline("text-to-speech.yaml", self.tts_config())

        manager = AudioPipelineManager()
        pipelines = manager.list_pipelines()

        self.assertEqual(
            [pipeline.id for pipeline in pipelines],
            ["speech-to-text", "text-to-speech"],
        )
        self.assertEqual(pipelines[0].type, "audio")
        self.assertIsInstance(pipelines[0], InternalAudioPipeline)
        self.assertIsInstance(pipelines[0].variants[0], InternalAudioPipelineVariant)
        self.assertIsInstance(pipelines[0].defaults, InternalAudioPipelineDefaults)
        self.assertEqual(
            pipelines[0].operation, InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        self.assertEqual(pipelines[0].defaults.audio, "sample.wav")
        self.assertEqual(
            [(variant.id, variant.device) for variant in pipelines[0].variants],
            [("cpu", "CPU"), ("gpu", "GPU"), ("npu", "NPU")],
        )
        self.assertEqual(pipelines[0].required_models, ["Whisper Base"])
        self.assertEqual(pipelines[1].defaults.text, DEFAULT_TEXT)
        self.assertIs(pipelines[1].defaults.voice, InternalSpeechVoice.RYAN)
        self.assertEqual(
            [(variant.id, variant.device) for variant in pipelines[1].variants],
            [("cpu", "CPU"), ("gpu", "GPU")],
        )
        self.assertEqual(pipelines[1].required_models, ["SpeechT5"])
        for pipeline in pipelines:
            assert pipeline.thumbnail is not None
            self.assertTrue(pipeline.thumbnail.startswith("data:image/png;base64,"))

    def test_empty_directory_has_no_audio_pipelines(self) -> None:
        manager = AudioPipelineManager()

        self.assertEqual(manager.list_pipelines(), [])

    def test_ignores_vision_and_time_series_definitions(self) -> None:
        self.write_pipeline("detection.yaml", {"name": "Detection", "variants": []})
        self.write_pipeline("anomaly.yaml", {"name": "Anomaly", "type": "time_series"})
        self.write_pipeline("speech-to-text.yaml", self.stt_config())

        manager = AudioPipelineManager()

        self.assertEqual(
            [pipeline.id for pipeline in manager.list_pipelines()],
            ["speech-to-text"],
        )

    def test_ignores_unknown_pipeline_type(self) -> None:
        config = self.stt_config()
        config["type"] = "voice"
        self.write_pipeline("speech-to-text.yaml", config)

        self.assertEqual(AudioPipelineManager().list_pipelines(), [])

    def test_rejects_unknown_operation(self) -> None:
        config = self.stt_config()
        config["operation"] = "translate"
        self.write_pipeline("speech-to-text.yaml", config)

        with self.assertRaisesRegex(ValueError, "unsupported operation"):
            AudioPipelineManager()

    def test_rejects_unsafe_default_audio_filename(self) -> None:
        config = self.stt_config()
        config["defaults"]["audio"] = "../sample.wav"
        self.write_pipeline("speech-to-text.yaml", config)

        with self.assertRaisesRegex(ValueError, "safe WAV filename"):
            AudioPipelineManager()

    def test_rejects_tts_text_over_service_limit(self) -> None:
        config = self.tts_config()
        config["defaults"]["text"] = "x" * 201
        self.write_pipeline("text-to-speech.yaml", config)

        with self.assertRaisesRegex(ValueError, "between 1 and 200"):
            AudioPipelineManager()

    def test_loads_each_supported_speech_voice(self) -> None:
        for voice in InternalSpeechVoice:
            with self.subTest(voice=voice.value):
                AudioPipelineManager._instance = None
                config = self.tts_config()
                config["defaults"]["voice"] = voice.value
                self.write_pipeline("text-to-speech.yaml", config)

                pipeline = AudioPipelineManager().get_pipeline("text-to-speech")

                self.assertIsNotNone(pipeline)
                assert pipeline is not None
                self.assertIs(pipeline.defaults.voice, voice)

    def test_rejects_invalid_speech_voice(self) -> None:
        for voice in (None, "", "Unknown", "ryan", 1, ["Ryan"], {"name": "Ryan"}):
            with self.subTest(voice=voice):
                config = self.tts_config()
                config["defaults"]["voice"] = voice
                self.write_pipeline("text-to-speech.yaml", config)

                with self.assertRaisesRegex(ValueError, "unsupported voice"):
                    AudioPipelineManager()

    def test_rejects_unknown_fields(self) -> None:
        config = self.tts_config()
        config["endpoint"] = "http://untrusted.example"
        self.write_pipeline("text-to-speech.yaml", config)

        with self.assertRaisesRegex(ValueError, "unknown fields"):
            AudioPipelineManager()

    def test_rejects_empty_variants(self) -> None:
        config = self.stt_config()
        config["variants"] = []
        self.write_pipeline("speech-to-text.yaml", config)

        with self.assertRaisesRegex(ValueError, "at least one variant"):
            AudioPipelineManager()

    def test_rejects_duplicate_variant_ids(self) -> None:
        config = self.stt_config()
        config["variants"] = [
            {"name": "GPU", "device": "GPU"},
            {"name": "gpu", "device": "GPU"},
        ]
        self.write_pipeline("speech-to-text.yaml", config)

        with self.assertRaisesRegex(ValueError, "duplicate variant"):
            AudioPipelineManager()

    def test_rejects_unsupported_tts_variant_device(self) -> None:
        config = self.tts_config()
        config["variants"] = [{"name": "NPU", "device": "NPU"}]
        self.write_pipeline("text-to-speech.yaml", config)

        with self.assertRaisesRegex(ValueError, "unsupported device"):
            AudioPipelineManager()

    def test_rejects_invalid_required_models(self) -> None:
        config = self.stt_config()
        config["required_models"] = ["Whisper Base", ""]
        self.write_pipeline("speech-to-text.yaml", config)

        with self.assertRaisesRegex(ValueError, "required models"):
            AudioPipelineManager()

    def test_concurrent_construction_loads_catalog_once(self) -> None:
        self.write_pipeline("speech-to-text.yaml", self.stt_config())
        ready = Barrier(8)

        def create_manager(_index: int) -> AudioPipelineManager:
            ready.wait(timeout=5)
            return AudioPipelineManager()

        with patch.object(
            AudioPipelineManager,
            "_load_pipelines",
            autospec=True,
            side_effect=AudioPipelineManager._load_pipelines,
        ) as load:
            with ThreadPoolExecutor(max_workers=8) as pool:
                managers = list(pool.map(create_manager, range(8)))

        load.assert_called_once_with(managers[0], self.pipeline_dir)
        self.assertTrue(all(manager is managers[0] for manager in managers))
        self.assertEqual(managers[0].list_pipelines()[0].id, "speech-to-text")


if __name__ == "__main__":
    unittest.main()
