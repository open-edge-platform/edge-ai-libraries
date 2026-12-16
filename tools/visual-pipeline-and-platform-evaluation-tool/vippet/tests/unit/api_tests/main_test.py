# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import main
from api.middleware import InitializationMiddleware
from api.routes import health
from audio_assets import AudioAssetsManager
from internal_types import InternalAppStatus
from managers import audio_pipeline_manager
from managers.app_state_manager import AppStateManager
from managers.audio_pipeline_job_manager import AudioPipelineJobManager
from managers.pipeline_manager import PipelineManager


class VoiceInitializationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.job_manager_type = self.enterContext(
            patch.object(main, "AudioPipelineJobManager", wraps=AudioPipelineJobManager)
        )
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.pipeline_dir = root / "pipelines"
        self.pipeline_dir.mkdir()
        self.audio_path = self.pipeline_dir / "speech-to-text.yaml"
        self.audio_path.write_text(
            yaml.safe_dump(
                {
                    "name": "Speech to Text",
                    "type": "audio",
                    "operation": "speech_to_text",
                    "required_models": ["Whisper Base"],
                    "variants": [{"name": "CPU", "device": "CPU"}],
                    "defaults": {"audio": "sample.wav", "language": "en"},
                }
            ),
            encoding="utf-8",
        )
        for pipeline_type in ("vision", "time_series"):
            (self.pipeline_dir / f"{pipeline_type}.yaml").write_text(
                yaml.safe_dump(
                    {
                        "name": pipeline_type,
                        "type": pipeline_type,
                        "variants": [
                            {
                                "name": "CPU",
                                "pipeline_description": "videotestsrc ! fakesink",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
        for target in (
            "get_cpu_topology",
            "_release_pipeline_execution",
            "VideosManager",
            "ImagesManager",
            "PipelineTemplateManager",
            "ModelManager",
        ):
            self.enterContext(patch.object(main, target))
        self.enterContext(patch.object(AppStateManager, "_instance", None))
        self.enterContext(patch.object(PipelineManager, "_instance", None))
        self.enterContext(patch.object(AudioAssetsManager, "_instance", None))
        self.enterContext(
            patch("managers.pipeline_manager.is_variant_supported", return_value=True)
        )
        self.enterContext(
            patch.object(audio_pipeline_manager.AudioPipelineManager, "_instance", None)
        )
        self.enterContext(patch.object(AudioPipelineJobManager, "_instance", None))
        self.enterContext(patch("audio_assets.AUTO_AUDIO_DIR", str(root / "input")))
        self.enterContext(patch("audio_assets.OUTPUT_AUDIO_DIR", str(root / "output")))
        self.enterContext(
            patch(
                "managers.pipeline_manager.PipelineLoader.list",
                side_effect=lambda: sorted(self.pipeline_dir.glob("*.yaml")),
            )
        )
        self.enterContext(
            patch(
                "managers.pipeline_manager.PipelineLoader.get_pipelines_directory",
                return_value=str(self.pipeline_dir),
            )
        )
        self.enterContext(
            patch.object(
                audio_pipeline_manager, "AUDIO_PIPELINES_DIR", self.pipeline_dir
            )
        )
        self.app = FastAPI()
        self.app.add_middleware(InitializationMiddleware)
        self.app.include_router(health.router)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.addCleanup(self._shutdown_audio_jobs)

    @staticmethod
    def _shutdown_audio_jobs() -> None:
        manager = AudioPipelineJobManager._instance
        if manager is not None and getattr(manager, "_initialized", False):
            asyncio.run(manager.shutdown())

    def assert_backend_ready(self) -> None:
        self.assertEqual(AppStateManager().status, InternalAppStatus.READY)
        self.assertTrue(self.client.get("/health").json()["healthy"])
        self.assertTrue(self.client.get("/status").json()["ready"])
        with patch(
            "api.routes.pipelines._is_timeseries_service_available", return_value=True
        ):
            response = self.client.get("/pipelines")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {item["name"] for item in response.json()}, {"vision", "time_series"}
        )
        with (
            patch("api.routes.timeseries._read_ingestion_snapshot", return_value=[]),
            patch("api.routes.timeseries._fetch_kapacitor_analytics", return_value=[]),
        ):
            self.assertEqual(self.client.get("/timeseries/data").status_code, 200)

    def assert_voice_unavailable(self) -> None:
        self.assertFalse(self.app.state.voice_available)
        with (
            patch("api.routes.jobs.AudioPipelineJobManager") as jobs_manager,
            patch("api.routes.voice.AudioPipelineJobManager") as voice_manager,
        ):
            for method, path in (
                ("GET", "/voice/pipelines"),
                ("GET", "/voice/recordings"),
                ("GET", "/voice/recordings/sample.wav/audio"),
                ("POST", "/voice/pipelines/speech-to-text/variants/cpu/runs"),
                ("GET", "/voice/jobs/missing/artifact"),
                ("GET", "/jobs/audio/status"),
                ("GET", "/jobs/audio/missing/status"),
                ("DELETE", "/jobs/audio/missing"),
            ):
                with self.subTest(method=method, path=path):
                    response = self.client.request(method, path)
                    self.assertEqual(response.status_code, 503)
                    self.assertIn("Voice is unavailable", response.json()["detail"])
            jobs_manager.assert_not_called()
            voice_manager.assert_not_called()

    def assert_failed_voice_startup(self) -> None:
        with self.assertLogs(level="ERROR") as logs:
            main._initialize_in_background(self.app)
        self.assertIn("Voice initialization failed", "\n".join(logs.output))
        self.job_manager_type.assert_not_called()
        self.assert_backend_ready()
        self.assert_voice_unavailable()

    def test_successful_initialization_creates_shared_job_manager(self) -> None:
        main._initialize_in_background(self.app)

        self.assertTrue(self.app.state.voice_available)
        self.job_manager_type.assert_called_once_with()
        manager = AudioPipelineJobManager()
        self.assertIs(manager.pipelines, audio_pipeline_manager.AudioPipelineManager())
        self.assertIs(manager.assets, AudioAssetsManager())
        self.assertEqual(self.client.get("/jobs/audio/status").status_code, 200)

    def test_invalid_audio_job_limit_disables_only_voice(self) -> None:
        for value in ("0", "-1", "invalid"):
            with (
                self.subTest(value=value),
                patch.dict("os.environ", {"AUDIO_MAX_CONCURRENT_JOBS": value}),
            ):
                self.job_manager_type.reset_mock()
                self.assert_failed_voice_startup()

    def test_startup_prunes_outputs_before_voice_becomes_available(self) -> None:
        assets = AudioAssetsManager()
        orphan = (
            Path(assets.get_output_directory())
            / "00000000-0000-0000-0000-000000000001.wav"
        )
        orphan.write_bytes(b"old audio")

        main._initialize_in_background(self.app)

        self.assertTrue(self.app.state.voice_available)
        self.assertFalse(orphan.exists())

    def test_pruning_failure_disables_only_voice(self) -> None:
        with patch.object(
            AudioAssetsManager,
            "prune_orphaned_outputs",
            side_effect=OSError("cleanup failed"),
        ):
            self.assert_failed_voice_startup()

    def test_job_manager_initialization_failure_disables_only_voice(self) -> None:
        self.job_manager_type.side_effect = RuntimeError("initialization failed")

        with self.assertLogs(level="ERROR"):
            main._initialize_in_background(self.app)

        self.assert_backend_ready()
        self.assert_voice_unavailable()

    def test_unknown_type_is_ignored_and_backend_starts(self) -> None:
        (self.pipeline_dir / "unknown.yaml").write_text(
            "type: future_type\nvariants: invalid\n", encoding="utf-8"
        )

        main._initialize_in_background(self.app)

        self.assert_backend_ready()
        self.assertTrue(self.app.state.voice_available)
        response = self.client.get("/voice/pipelines")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.json()], ["speech-to-text"])
        self.assertEqual(self.client.get("/voice/recordings").status_code, 200)

    def test_invalid_audio_definition_disables_only_voice(self) -> None:
        self.audio_path.write_text("type: audio\nname: Broken\n", encoding="utf-8")

        self.assert_failed_voice_startup()

    def test_invalid_yaml_syntax_disables_only_voice(self) -> None:
        self.audio_path.write_text("type: audio\nvariants: [", encoding="utf-8")

        self.assert_failed_voice_startup()

    def test_non_utf8_audio_yaml_disables_only_voice(self) -> None:
        self.audio_path.write_bytes(b"type: audio\nname: Invalid \xff\n")

        self.assert_failed_voice_startup()

    def test_empty_yaml_disables_only_voice(self) -> None:
        self.audio_path.write_text("", encoding="utf-8")

        self.assert_failed_voice_startup()

    def test_unwritable_audio_output_disables_only_voice(self) -> None:
        with patch("audio_assets.tempfile.TemporaryFile", side_effect=PermissionError):
            self.assert_failed_voice_startup()
        self.assertFalse(hasattr(AudioAssetsManager._instance, "_initialized"))

    def test_vision_initialization_failure_remains_fatal(self) -> None:
        with (
            patch.object(
                main, "PipelineManager", side_effect=RuntimeError("vision failure")
            ),
            self.assertLogs(level="ERROR"),
        ):
            main._initialize_in_background(self.app)

        self.assertEqual(AppStateManager().status, InternalAppStatus.SHUTDOWN)


class VoiceShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def test_shutdown_only_stops_initialized_voice_manager(self) -> None:
        for voice_available in (False, True):
            with (
                self.subTest(voice_available=voice_available),
                patch.object(main, "init_db", new_callable=AsyncMock),
                patch.object(main, "close_db", new_callable=AsyncMock),
                patch.object(main, "SupportedModelsManager") as models,
                patch.object(main, "threading"),
                patch.object(main, "_release_pipeline_execution"),
                patch.object(main, "AppStateManager"),
                patch.object(main, "AudioPipelineJobManager") as jobs,
            ):
                models.return_value.reload_async = AsyncMock()
                jobs.return_value.shutdown = AsyncMock()
                app = FastAPI()
                app.state.voice_available = voice_available

                async with main.lifespan(app):
                    pass

                if voice_available:
                    jobs.assert_called_once_with()
                    jobs.return_value.shutdown.assert_awaited_once_with()
                else:
                    jobs.assert_not_called()
