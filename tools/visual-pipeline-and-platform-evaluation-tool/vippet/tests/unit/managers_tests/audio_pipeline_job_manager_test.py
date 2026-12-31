# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import asyncio
import io
import tempfile
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import AsyncMock, MagicMock, patch

import database
from api.dependencies.audio_jobs import _reset_audio_pipeline_job_manager_for_tests
from audio_errors import (
    AudioJobNotFoundError,
    AudioJobNotRunningError,
    AudioPipelineError,
    AudioPipelineNotFoundError,
    AudioPipelineVariantNotFoundError,
    AudioRecordingInputNotAcceptedError,
    AudioRecordingNotFoundError,
    AudioSTTInputNotAcceptedError,
    AudioTTSInputNotAcceptedError,
    SpeechServiceError,
)
from internal_types import (
    InternalAudioJobState,
    InternalAudioPipeline,
    InternalAudioPipelineDefaults,
    InternalAudioPipelineOperation,
    InternalAudioPipelineRecordingInput,
    InternalAudioPipelineSTTInput,
    InternalAudioPipelineVariant,
    InternalSpeechVoice,
)
from job_store import JobType
from managers.audio_pipeline_job_manager import AudioPipelineJobManager
from orm_models import JobRow
from tests.unit.db_test_utils import use_temp_database


def wav_bytes() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\x00\x00" * 1600)
    return buffer.getvalue()


RECORDING = InternalAudioPipelineRecordingInput(filename="sample.wav", language="en")


def pipeline(
    operation: InternalAudioPipelineOperation,
) -> InternalAudioPipeline:
    is_stt = operation is InternalAudioPipelineOperation.SPEECH_TO_TEXT
    return InternalAudioPipeline(
        id="speech-to-text" if is_stt else "text-to-speech",
        name="Speech to Text" if is_stt else "Text to Speech",
        description="Audio pipeline",
        type="audio",
        operation=operation,
        tags=["Audio"],
        thumbnail=None,
        required_models=["Whisper Base" if is_stt else "SpeechT5"],
        variants=[
            InternalAudioPipelineVariant(id="cpu", name="CPU", device="CPU"),
            InternalAudioPipelineVariant(
                id="npu" if is_stt else "gpu",
                name="NPU" if is_stt else "GPU",
                device="NPU" if is_stt else "GPU",
            ),
        ],
        defaults=InternalAudioPipelineDefaults(
            audio="sample.wav" if is_stt else None,
            language="en" if is_stt else None,
            text=None if is_stt else "Hello world",
            voice=None if is_stt else InternalSpeechVoice.RYAN,
        ),
    )


class AudioPipelineJobManagerTests(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_reconfiguration_without_replacing_callbacks(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "already configured"):
            self.manager.configure(AsyncMock(), AsyncMock())
        self.assertIs(self.manager.transcribe, self.transcribe)
        self.assertIs(self.manager.synthesize, self.synthesize)

    async def test_identical_configuration_preserves_job_state(self) -> None:
        jobs = self.manager._jobs
        staging = self.manager._input_directory
        manager = AudioPipelineJobManager()
        manager.configure(self.transcribe, self.synthesize)

        self.assertIs(manager, self.manager)
        self.assertIs(manager._jobs, jobs)
        self.assertEqual(manager._input_directory, staging)

    async def test_rejects_different_retention_after_configuration(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "already configured"):
            self.manager.configure(
                self.transcribe, self.synthesize, max_terminal_jobs=1
            )

    async def test_retries_configuration_after_invalid_retention(self) -> None:
        await self.manager.shutdown()
        _reset_audio_pipeline_job_manager_for_tests()
        manager = AudioPipelineJobManager()
        self.addAsyncCleanup(manager.shutdown)

        with self.assertRaisesRegex(ValueError, "must not be negative"):
            manager.configure(self.transcribe, self.synthesize, max_terminal_jobs=-1)
        manager.configure(self.transcribe, self.synthesize)
        self.assertIs(manager.transcribe, self.transcribe)

    async def test_unconfigured_manager_rejects_jobs(self) -> None:
        await self.manager.shutdown()
        _reset_audio_pipeline_job_manager_for_tests()
        manager = AudioPipelineJobManager()
        self.addAsyncCleanup(manager.shutdown)

        with self.assertRaisesRegex(RuntimeError, "not configured"):
            await manager.start_job("speech-to-text", "cpu", recording_input=RECORDING)
        self.pipeline_manager.get_pipeline.assert_not_called()

    def setUp(self) -> None:
        # Registered before asyncSetUp so the database outlives manager shutdown.
        use_temp_database(self)

    async def asyncSetUp(self) -> None:
        _reset_audio_pipeline_job_manager_for_tests()
        self.addCleanup(_reset_audio_pipeline_job_manager_for_tests)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.audio_file = Path(self.temp_dir.name) / "sample.wav"
        self.audio_file.write_bytes(wav_bytes())
        self.pipeline_manager = MagicMock()
        self.assets = MagicMock()
        self.assets.get_path.return_value = str(self.audio_file)
        self.assets.get_output_directory.return_value = self.temp_dir.name

        self.transcribe = AsyncMock(return_value=("Managed transcript", 12.5))
        self.synthesize = AsyncMock(return_value=(wav_bytes(), 18.75))

        self.catalog_type = self.enterContext(
            patch(
                "managers.audio_pipeline_job_manager.AudioPipelineManager",
                return_value=self.pipeline_manager,
            )
        )
        self.enterContext(
            patch(
                "managers.audio_pipeline_job_manager.AudioAssetsManager",
                return_value=self.assets,
            )
        )
        self.manager = AudioPipelineJobManager()
        self.manager.configure(self.transcribe, self.synthesize)
        self.addAsyncCleanup(self.manager.shutdown)

    async def test_initializes_once_across_threads(self) -> None:
        await self.manager.shutdown()
        _reset_audio_pipeline_job_manager_for_tests()
        start = Barrier(8)

        def load_catalog() -> MagicMock:
            Event().wait(0.02)
            return self.pipeline_manager

        def create() -> AudioPipelineJobManager:
            start.wait(timeout=5)
            manager = AudioPipelineJobManager()
            manager.configure(self.transcribe, self.synthesize)
            return manager

        self.catalog_type.reset_mock()
        self.catalog_type.side_effect = load_catalog
        with ThreadPoolExecutor(max_workers=8) as executor:
            managers = list(executor.map(lambda _: create(), range(8)))
        self.addAsyncCleanup(managers[0].shutdown)

        self.assertTrue(all(manager is managers[0] for manager in managers))
        self.assertIs(AudioPipelineJobManager(), managers[0])
        self.catalog_type.assert_called_once_with()

    async def test_retries_initialization_after_failure(self) -> None:
        await self.manager.shutdown()
        _reset_audio_pipeline_job_manager_for_tests()
        with patch(
            "managers.audio_pipeline_job_manager.tempfile.TemporaryDirectory",
            side_effect=OSError("staging unavailable"),
        ):
            with self.assertRaises(OSError):
                AudioPipelineJobManager()
        manager = AudioPipelineJobManager()
        manager.configure(self.transcribe, self.synthesize)
        self.addAsyncCleanup(manager.shutdown)
        self.assertIs(AudioPipelineJobManager(), manager)

    async def test_completes_stt_job_with_transcript(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )

        job = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )
        await self.manager.wait(job.id)
        completed = await self.manager.get_job(job.id)

        assert completed is not None
        self.assertEqual(completed.status, InternalAudioJobState.COMPLETED)
        self.assertEqual(completed.transcript, "Managed transcript")
        self.assertEqual(completed.service_round_trip_ms, 12.5)
        self.assertEqual(completed.variant_id, "cpu")
        self.assertEqual(completed.device, "CPU")
        assert self.transcribe.await_args is not None
        self.assertEqual(self.transcribe.await_args.args[-1], "CPU")
        self.assertIsNone(completed.artifact_path)

    async def test_runs_explicit_stt_variant_on_its_device(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )

        job = await self.manager.start_job(
            "speech-to-text", "npu", recording_input=RECORDING
        )
        await self.manager.wait(job.id)

        self.assertEqual(job.variant_id, "npu")
        self.assertEqual(job.variant_name, "NPU")
        self.assertEqual(job.device, "NPU")
        assert self.transcribe.await_args is not None
        self.assertEqual(self.transcribe.await_args.args[-1], "NPU")

    async def test_completes_stt_job_with_uploaded_input_and_cleans_it(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        observed: dict[str, object] = {}

        async def transcribe(
            audio_file, filename, content_type, language, device
        ) -> tuple[str, float]:
            observed["content"] = audio_file.read()
            observed["metadata"] = (filename, content_type, language, device)
            return "Uploaded transcript", 14.5

        self.manager.transcribe = transcribe

        job = await self.manager.start_job(
            "speech-to-text",
            "npu",
            stt_input=InternalAudioPipelineSTTInput(
                file=io.BytesIO(b"uploaded audio"),
                filename="sample.mp3",
                content_type="audio/mpeg",
                language="pl",
            ),
        )
        await self.manager.wait(job.id)

        completed = await self.manager.get_job(job.id)
        assert completed is not None
        self.assertEqual(completed.status, InternalAudioJobState.COMPLETED)
        self.assertEqual(completed.transcript, "Uploaded transcript")
        self.assertEqual(observed["content"], b"uploaded audio")
        self.assertEqual(
            observed["metadata"],
            ("sample.mp3", "audio/mpeg", "pl", "NPU"),
        )
        self.assertEqual(list(self.manager._input_directory.iterdir()), [])

    async def test_completes_stt_job_with_registered_recording(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        other_recording = Path(self.temp_dir.name) / "other.wav"
        other_recording.write_bytes(wav_bytes() + b"extra")
        self.assets.get_path.side_effect = lambda name: (
            str(other_recording) if name == "other.wav" else None
        )
        observed: dict[str, object] = {}

        async def transcribe(
            audio_file, filename, content_type, language, device
        ) -> tuple[str, float]:
            observed["content"] = audio_file.read()
            observed["metadata"] = (filename, content_type, language, device)
            return "Recording transcript", 9.5

        self.manager.transcribe = transcribe

        job = await self.manager.start_job(
            "speech-to-text",
            "npu",
            recording_input=InternalAudioPipelineRecordingInput(
                filename="other.wav", language="de"
            ),
        )
        await self.manager.wait(job.id)

        completed = await self.manager.get_job(job.id)
        assert completed is not None
        self.assertEqual(completed.status, InternalAudioJobState.COMPLETED)
        self.assertEqual(completed.transcript, "Recording transcript")
        self.assertEqual(observed["content"], other_recording.read_bytes())
        self.assertEqual(observed["metadata"], ("other.wav", "audio/wav", "de", "NPU"))

    async def test_rejects_unknown_recording_input(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        self.assets.get_path.return_value = None

        with self.assertRaisesRegex(
            AudioRecordingNotFoundError, "Audio recording 'missing.wav'"
        ):
            await self.manager.start_job(
                "speech-to-text",
                "cpu",
                recording_input=InternalAudioPipelineRecordingInput(
                    filename="missing.wav", language="en"
                ),
            )

        self.transcribe.assert_not_called()

    async def test_rejects_recording_input_for_tts_pipeline(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.TEXT_TO_SPEECH
        )

        with self.assertRaisesRegex(
            AudioRecordingInputNotAcceptedError, "do not accept recording input"
        ):
            await self.manager.start_job(
                "text-to-speech",
                "cpu",
                recording_input=InternalAudioPipelineRecordingInput(
                    filename="sample.wav", language="en"
                ),
            )

    async def test_completes_tts_job_with_atomic_wav_artifact(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.TEXT_TO_SPEECH
        )

        job = await self.manager.start_job(
            "text-to-speech", "gpu", input_text="Hello world", voice="Ryan"
        )
        await self.manager.wait(job.id)
        completed = await self.manager.get_job(job.id)

        assert completed is not None
        self.assertEqual(completed.status, InternalAudioJobState.COMPLETED)
        self.assertEqual(completed.service_round_trip_ms, 18.75)
        self.assertEqual(completed.variant_id, "gpu")
        self.assertEqual(completed.device, "GPU")
        assert self.synthesize.await_args is not None
        self.assertEqual(self.synthesize.await_args.args[-1], "GPU")
        self.assertEqual(completed.artifact_filename, f"{job.id}.wav")
        assert completed.artifact_path is not None
        self.assertEqual(Path(completed.artifact_path).read_bytes(), wav_bytes())
        self.assertEqual(list(Path(self.temp_dir.name).glob(".audio-job-*")), [])

    async def test_completes_custom_tts_job_with_persisted_artifact(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.TEXT_TO_SPEECH
        )

        job = await self.manager.start_job(
            "text-to-speech",
            "gpu",
            input_text="Custom sentence",
            voice="Angus",
        )
        await self.manager.wait(job.id)
        completed = await self.manager.get_job(job.id)

        self.synthesize.assert_awaited_once_with(
            "Custom sentence",
            "Angus",
            "GPU",
        )
        assert completed is not None
        self.assertEqual(completed.status, InternalAudioJobState.COMPLETED)
        self.assertEqual(completed.artifact_filename, f"{job.id}.wav")
        assert completed.artifact_path is not None
        self.assertEqual(Path(completed.artifact_path).read_bytes(), wav_bytes())

    async def test_rejects_tts_overrides_for_stt_job(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )

        with self.assertRaisesRegex(
            AudioTTSInputNotAcceptedError, "do not accept TTS overrides"
        ):
            await self.manager.start_job(
                "speech-to-text",
                "cpu",
                input_text="Custom sentence",
                voice="Ryan",
            )

    async def test_rejects_stt_input_for_tts_job(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.TEXT_TO_SPEECH
        )

        with self.assertRaisesRegex(
            AudioSTTInputNotAcceptedError, "do not accept STT input"
        ):
            await self.manager.start_job(
                "text-to-speech",
                "cpu",
                stt_input=InternalAudioPipelineSTTInput(
                    file=io.BytesIO(b"audio"),
                    filename="sample.wav",
                    content_type="audio/wav",
                    language="en",
                ),
            )

    async def test_rejects_unknown_pipeline(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = None

        with self.assertRaisesRegex(AudioPipelineNotFoundError, "not found"):
            await self.manager.start_job("missing", "cpu")

    async def test_rejects_unknown_variant(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )

        with self.assertRaisesRegex(
            AudioPipelineVariantNotFoundError, "variant 'missing' not found"
        ):
            await self.manager.start_job(
                "speech-to-text", "missing", recording_input=RECORDING
            )

    async def test_rejects_job_without_input(self) -> None:
        self.pipeline_manager.get_pipeline.side_effect = lambda pipeline_id: pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
            if pipeline_id == "speech-to-text"
            else InternalAudioPipelineOperation.TEXT_TO_SPEECH
        )

        with self.assertRaisesRegex(AudioPipelineError, "require audio input"):
            await self.manager.start_job("speech-to-text", "cpu")
        with self.assertRaisesRegex(AudioPipelineError, "require text and voice"):
            await self.manager.start_job("text-to-speech", "cpu", voice="Ryan")

    async def test_failure_uses_stable_public_message(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )

        async def fail(*_args, **_kwargs):
            raise RuntimeError("private upstream details")

        self.manager.transcribe = fail
        with self.assertLogs("audio_pipeline_jobs", level="ERROR") as logs:
            job = await self.manager.start_job(
                "speech-to-text", "cpu", recording_input=RECORDING
            )
            await self.manager.wait(job.id)
        failed = await self.manager.get_job(job.id)

        assert failed is not None
        self.assertEqual(failed.status, InternalAudioJobState.FAILED)
        self.assertEqual(failed.error, "Audio pipeline execution failed.")
        assert failed.error is not None
        self.assertNotIn("private", failed.error)
        self.assertNotIn("private upstream details", "\n".join(logs.output))

    async def test_service_error_is_logged_without_exposing_job_detail(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        self.transcribe.side_effect = SpeechServiceError(
            "The speech service is unavailable."
        )

        with self.assertLogs("audio_pipeline_jobs", level="ERROR") as logs:
            job = await self.manager.start_job(
                "speech-to-text", "cpu", recording_input=RECORDING
            )
            await self.manager.wait(job.id)

        failed = await self.manager.get_job(job.id)
        assert failed is not None
        self.assertEqual(failed.status, InternalAudioJobState.FAILED)
        self.assertEqual(failed.error, "Audio pipeline execution failed.")
        self.assertIn("The speech service is unavailable.", "\n".join(logs.output))

    async def test_cleanup_task_is_retained_until_completion(self) -> None:
        async def complete() -> None:
            return None

        task = asyncio.create_task(complete())
        await task

        async with self.manager._lock:
            self.manager._tasks["finished"] = task
            self.manager._on_task_done("finished", task)
            cleanup_tasks = tuple(self.manager._cleanup_tasks)
            self.assertEqual(len(cleanup_tasks), 1)
            self.assertFalse(cleanup_tasks[0].done())

        await asyncio.gather(*cleanup_tasks)

        self.assertEqual(self.manager._cleanup_tasks, set())
        self.assertNotIn("finished", self.manager._tasks)

    async def test_shutdown_waits_for_cleanup_tasks(self) -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        async def complete() -> None:
            return None

        async def cleanup(_job_id: str, _task: asyncio.Task[None]) -> None:
            started.set()
            await release.wait()

        task = asyncio.create_task(complete())
        await task
        with patch.object(self.manager, "_remove_task", side_effect=cleanup):
            self.manager._on_task_done("finished", task)
            shutdown = asyncio.create_task(self.manager.shutdown())
            try:
                await started.wait()
                self.assertFalse(shutdown.done())
            finally:
                release.set()
                await shutdown

        self.assertEqual(self.manager._cleanup_tasks, set())

    async def test_cleanup_task_exception_is_retrieved(self) -> None:
        async def complete() -> None:
            return None

        task = asyncio.create_task(complete())
        await task
        with (
            patch.object(
                self.manager, "_remove_task", side_effect=RuntimeError("private path")
            ),
            self.assertLogs("audio_pipeline_jobs", level="ERROR") as logs,
        ):
            self.manager._on_task_done("finished", task)
            await asyncio.gather(*self.manager._cleanup_tasks, return_exceptions=True)

        self.assertEqual(self.manager._cleanup_tasks, set())
        self.assertIn("Failed to clean up Audio job task", "\n".join(logs.output))
        self.assertNotIn("private path", "\n".join(logs.output))

    async def test_lists_oldest_jobs_as_snapshots(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )

        first = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )
        await self.manager.wait(first.id)
        second = await self.manager.start_job(
            "speech-to-text", "npu", recording_input=RECORDING
        )
        await self.manager.wait(second.id)

        jobs = await self.manager.list_jobs()
        self.assertEqual([job.id for job in jobs], [first.id, second.id])
        jobs[1].error = "external mutation"
        stored = await self.manager.get_job(second.id)
        assert stored is not None
        self.assertIsNone(stored.error)

    async def test_failed_uploaded_stt_job_cleans_staged_input(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )

        async def fail(*_args) -> tuple[str, float]:
            raise RuntimeError("private upstream details")

        self.manager.transcribe = fail
        job = await self.manager.start_job(
            "speech-to-text",
            "cpu",
            stt_input=InternalAudioPipelineSTTInput(
                file=io.BytesIO(b"uploaded audio"),
                filename="sample.wav",
                content_type="audio/wav",
                language="en",
            ),
        )
        await self.manager.wait(job.id)

        failed = await self.manager.get_job(job.id)
        assert failed is not None
        self.assertEqual(failed.status, InternalAudioJobState.FAILED)
        self.assertEqual(list(self.manager._input_directory.iterdir()), [])

    async def test_shutdown_cleans_active_uploaded_stt_input(self) -> None:
        started = asyncio.Event()

        async def blocked_transcription(*_args) -> tuple[str, float]:
            started.set()
            await asyncio.Event().wait()
            return "unreachable", 0.0

        self.manager.transcribe = blocked_transcription
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        job = await self.manager.start_job(
            "speech-to-text",
            "cpu",
            stt_input=InternalAudioPipelineSTTInput(
                file=io.BytesIO(b"uploaded audio"),
                filename="sample.wav",
                content_type="audio/wav",
                language="en",
            ),
        )
        await started.wait()

        await self.manager.shutdown()

        cancelled = await self.manager.get_job(job.id)
        assert cancelled is not None
        self.assertEqual(cancelled.status, InternalAudioJobState.COMPLETED)
        self.assertFalse(self.manager._input_directory.exists())

    async def test_shutdown_cancels_active_jobs_and_cleans_tasks(self) -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        async def blocked_transcription(*_args):
            started.set()
            await release.wait()
            return "unreachable", 0.0

        self.manager.transcribe = blocked_transcription
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        job = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )
        await started.wait()

        await self.manager.shutdown()

        cancelled = await self.manager.get_job(job.id)
        assert cancelled is not None
        self.assertEqual(cancelled.status, InternalAudioJobState.COMPLETED)
        await self.manager.wait(job.id)
        self.assertEqual(self.manager._tasks, {})

    async def test_cancels_running_stt_job(self) -> None:
        started = asyncio.Event()
        interrupted = asyncio.Event()

        async def blocked_transcription(*_args):
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                interrupted.set()
                raise
            return "unreachable", 0.0

        self.manager.transcribe = blocked_transcription
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        job = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )
        await started.wait()

        cancelled = await self.manager.cancel_job(job.id)

        self.assertEqual(cancelled.status, InternalAudioJobState.COMPLETED)
        self.assertTrue(interrupted.is_set())
        stored = await self.manager.get_job(job.id)
        assert stored is not None
        self.assertEqual(stored.status, InternalAudioJobState.COMPLETED)
        self.assertIsNone(stored.transcript)
        self.assertEqual(self.manager._tasks, {})

    async def test_cancel_marks_job_failed_when_cancellation_raises(self) -> None:
        started = asyncio.Event()

        async def failing_on_cancel(*_args):
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                raise RuntimeError("upstream cleanup failed") from None
            return "unreachable", 0.0

        self.manager.transcribe = failing_on_cancel
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        job = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )
        await started.wait()

        result = await self.manager.cancel_job(job.id)

        self.assertEqual(result.status, InternalAudioJobState.FAILED)
        self.assertIsNone(result.transcript)

    async def test_cancels_running_tts_job_without_artifact(self) -> None:
        started = asyncio.Event()

        async def blocked_synthesis(*_args):
            started.set()
            await asyncio.Event().wait()
            return wav_bytes(), 0.0

        self.manager.synthesize = blocked_synthesis
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.TEXT_TO_SPEECH
        )
        job = await self.manager.start_job(
            "text-to-speech", "gpu", input_text="Hello world", voice="Ryan"
        )
        await started.wait()

        cancelled = await self.manager.cancel_job(job.id)

        self.assertEqual(cancelled.status, InternalAudioJobState.COMPLETED)
        self.assertIsNone(cancelled.artifact_path)
        self.assertFalse((Path(self.temp_dir.name) / f"{job.id}.wav").exists())
        self.assertEqual(list(Path(self.temp_dir.name).glob(".audio-job-*")), [])
        self.assertEqual(self.manager._tasks, {})

    async def test_cancelling_uploaded_stt_job_cleans_staged_input(self) -> None:
        started = asyncio.Event()

        async def blocked_transcription(*_args):
            started.set()
            await asyncio.Event().wait()
            return "unreachable", 0.0

        self.manager.transcribe = blocked_transcription
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        job = await self.manager.start_job(
            "speech-to-text",
            "cpu",
            stt_input=InternalAudioPipelineSTTInput(
                file=io.BytesIO(b"uploaded audio"),
                filename="sample.wav",
                content_type="audio/wav",
                language="en",
            ),
        )
        await started.wait()

        await self.manager.cancel_job(job.id)

        self.assertEqual(list(self.manager._input_directory.iterdir()), [])

    async def test_cancels_job_before_its_task_starts(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        job = await self.manager.start_job(
            "speech-to-text",
            "cpu",
            stt_input=InternalAudioPipelineSTTInput(
                file=io.BytesIO(b"uploaded audio"),
                filename="sample.wav",
                content_type="audio/wav",
                language="en",
            ),
        )

        cancelled = await self.manager.cancel_job(job.id)

        self.assertEqual(cancelled.status, InternalAudioJobState.COMPLETED)
        self.transcribe.assert_not_called()
        self.assertEqual(list(self.manager._input_directory.iterdir()), [])

    async def test_rejects_cancelling_unknown_or_finished_job(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        job = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )
        await self.manager.wait(job.id)

        with self.assertRaisesRegex(AudioJobNotFoundError, "not found"):
            await self.manager.cancel_job("missing")
        with self.assertRaisesRegex(AudioJobNotRunningError, "not running"):
            await self.manager.cancel_job(job.id)

        completed = await self.manager.get_job(job.id)
        assert completed is not None
        self.assertEqual(completed.status, InternalAudioJobState.COMPLETED)

    async def test_rejects_transition_from_terminal_state(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        job = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )
        await self.manager.wait(job.id)

        finished = await self.manager.get_job(job.id)
        assert finished is not None
        with self.assertRaisesRegex(RuntimeError, "Invalid Audio job transition"):
            self.manager._transition_locked(
                finished,
                InternalAudioJobState.RUNNING,
            )

    async def _reconfigure(self, *, max_terminal_jobs: int) -> None:
        await self.manager.shutdown()
        _reset_audio_pipeline_job_manager_for_tests()
        self.manager = AudioPipelineJobManager()
        self.manager.configure(
            self.transcribe,
            self.synthesize,
            max_terminal_jobs=max_terminal_jobs,
        )
        self.addAsyncCleanup(self.manager.shutdown)

    async def _run_tts_job(self) -> str:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.TEXT_TO_SPEECH
        )
        job = await self.manager.start_job(
            "text-to-speech", "cpu", input_text="Hello world", voice="Ryan"
        )
        await self.manager.wait(job.id)
        return job.id

    async def test_finished_audio_job_read_from_db_after_restart(self) -> None:
        job_id = await self._run_tts_job()
        finished = await self.manager.get_job(job_id)
        self.assertEqual(self.manager._jobs, {})

        await self._reconfigure(max_terminal_jobs=500)

        self.assertEqual(await self.manager.get_job(job_id), finished)
        self.assertEqual(await self.manager.list_jobs(), [finished])
        with self.assertRaisesRegex(AudioJobNotRunningError, "not running"):
            await self.manager.cancel_job(job_id)

    async def test_running_job_is_stored_without_end_time(self) -> None:
        release = asyncio.Event()

        async def blocked_transcription(*_args):
            await release.wait()
            return "Managed transcript", 12.5

        self.manager.transcribe = blocked_transcription
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        job = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )

        running = await self._stored_row(job.id)
        release.set()
        await self.manager.wait(job.id)
        finished = await self._stored_row(job.id)

        created_ms = int(job.created_at.timestamp() * 1000)
        self.assertEqual(
            (running.type, running.state, running.start_time, running.end_time),
            (JobType.AUDIO, "RUNNING", created_ms, None),
        )
        completed = await self.manager.get_job(job.id)
        assert completed is not None
        self.assertEqual(
            (finished.state, finished.start_time, finished.end_time),
            ("COMPLETED", created_ms, int(completed.modified_at.timestamp() * 1000)),
        )

    async def test_job_that_cannot_be_stored_at_start_is_not_run(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )

        with patch.object(
            self.manager._job_store, "save_async", side_effect=OSError("disk")
        ):
            with self.assertRaises(OSError):
                await self.manager.start_job(
                    "speech-to-text",
                    "cpu",
                    stt_input=InternalAudioPipelineSTTInput(
                        file=io.BytesIO(b"uploaded audio"),
                        filename="sample.wav",
                        content_type="audio/wav",
                        language="en",
                    ),
                )

        self.assertEqual(self.manager._jobs, {})
        self.assertEqual(self.manager._tasks, {})
        self.assertEqual(list(self.manager._input_directory.iterdir()), [])
        self.transcribe.assert_not_called()

    async def test_finished_job_that_cannot_be_stored_stays_readable(self) -> None:
        release = asyncio.Event()

        async def blocked_transcription(*_args):
            await release.wait()
            return "Managed transcript", 12.5

        self.manager.transcribe = blocked_transcription
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        job = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )

        with (
            patch.object(
                self.manager._job_store, "save_async", side_effect=OSError("disk")
            ),
            self.assertLogs("audio_pipeline_jobs", level="ERROR"),
        ):
            release.set()
            await self.manager.wait(job.id)

        kept = await self.manager.get_job(job.id)
        assert kept is not None
        self.assertEqual(kept.status, InternalAudioJobState.COMPLETED)
        self.assertEqual([item.id for item in await self.manager.list_jobs()], [job.id])

    async def test_shutdown_stores_active_jobs(self) -> None:
        self.manager.transcribe = AsyncMock(side_effect=asyncio.Event().wait)
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        job = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )

        await self.manager.shutdown()

        self.assertEqual((await self._stored_row(job.id)).state, "COMPLETED")

    async def test_prune_deletes_file_keeps_row(self) -> None:
        await self._reconfigure(max_terminal_jobs=1)

        older_id = await self._run_tts_job()
        older_artifact = Path(self.temp_dir.name) / f"{older_id}.wav"
        self.assertTrue(older_artifact.exists())
        newer_id = await self._run_tts_job()

        older = await self.manager.get_job(older_id)
        newer = await self.manager.get_job(newer_id)
        assert older is not None and newer is not None
        self.assertIsNone(older.artifact_path)
        self.assertIsNone(older.artifact_filename)
        self.assertEqual(older.status, InternalAudioJobState.COMPLETED)
        self.assertFalse(older_artifact.exists())
        assert newer.artifact_path is not None
        self.assertTrue(Path(newer.artifact_path).exists())

    async def test_jobs_without_artifact_do_not_count_toward_retention(self) -> None:
        await self._reconfigure(max_terminal_jobs=1)
        tts_id = await self._run_tts_job()
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        stt = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )
        await self.manager.wait(stt.id)

        tts = await self.manager.get_job(tts_id)
        assert tts is not None
        self.assertIsNotNone(tts.artifact_path)

    async def test_list_jobs_page_running_first(self) -> None:
        release = asyncio.Event()

        async def blocked_transcription(*_args):
            await release.wait()
            return "Managed transcript", 12.5

        self.manager.transcribe = blocked_transcription
        self.pipeline_manager.get_pipeline.side_effect = lambda pipeline_id: pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
            if pipeline_id == "speech-to-text"
            else InternalAudioPipelineOperation.TEXT_TO_SPEECH
        )
        running = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )
        finished_ids = []
        for _ in range(2):
            job = await self.manager.start_job(
                "text-to-speech", "cpu", input_text="Hello world", voice="Ryan"
            )
            await self.manager.wait(job.id)
            finished_ids.append(job.id)
            await asyncio.sleep(0.002)

        async def page(**kwargs) -> tuple[list[str], int]:
            jobs, total = await self.manager.list_jobs_page(**kwargs)
            return [job.id for job in jobs], total

        newest_first = [running.id, finished_ids[1], finished_ids[0]]
        self.assertEqual(await page(), (newest_first, 3))
        self.assertEqual(await page(limit=2), (newest_first[:2], 3))
        self.assertEqual(await page(limit=2, offset=2), (newest_first[2:], 3))
        self.assertEqual(
            await page(status=InternalAudioJobState.RUNNING), ([running.id], 1)
        )
        self.assertEqual(
            await page(status=InternalAudioJobState.COMPLETED, limit=1),
            ([finished_ids[1]], 2),
        )
        self.assertEqual(
            [job.id for job in await self.manager.list_jobs()],
            [running.id, *finished_ids],
        )
        release.set()
        await self.manager.wait(running.id)

    async def _stored_row(self, job_id: str) -> JobRow:
        assert database.async_session_maker is not None
        async with database.async_session_maker() as session:
            row = await session.get(JobRow, job_id)
        assert row is not None
        return row

    async def test_retention_never_removes_active_job(self) -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        async def blocked_transcription(*_args):
            started.set()
            await release.wait()
            return "Managed transcript", 12.5

        await self.manager.shutdown()
        _reset_audio_pipeline_job_manager_for_tests()
        self.manager = AudioPipelineJobManager()
        self.manager.configure(
            blocked_transcription,
            self.synthesize,
            max_terminal_jobs=1,
        )
        self.addAsyncCleanup(self.manager.shutdown)
        self.pipeline_manager.get_pipeline.side_effect = lambda pipeline_id: pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
            if pipeline_id == "speech-to-text"
            else InternalAudioPipelineOperation.TEXT_TO_SPEECH
        )

        active = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )
        await started.wait()
        for _ in range(2):
            completed = await self.manager.start_job(
                "text-to-speech", "cpu", input_text="Hello world", voice="Ryan"
            )
            await self.manager.wait(completed.id)

        retained = await self.manager.get_job(active.id)
        assert retained is not None
        self.assertEqual(retained.status, InternalAudioJobState.RUNNING)
        release.set()
        await self.manager.wait(active.id)

    async def test_artifact_cleanup_rejects_path_outside_output_directory(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as external_directory:
            external_artifact = Path(external_directory) / "external.wav"
            external_artifact.write_bytes(wav_bytes())

            await self.manager._delete_artifacts([str(external_artifact)])

            self.assertTrue(external_artifact.exists())


if __name__ == "__main__":
    unittest.main()
