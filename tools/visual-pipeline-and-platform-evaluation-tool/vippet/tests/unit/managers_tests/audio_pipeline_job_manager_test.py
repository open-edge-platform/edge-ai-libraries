# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import asyncio
import io
import tempfile
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import BinaryIO
from unittest.mock import AsyncMock, MagicMock, patch

from audio_errors import (
    AudioJobNotFoundError,
    AudioJobCapacityError,
    AudioJobsClosingError,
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
    InternalAudioJobErrorCode,
    InternalAudioJobState,
    InternalAudioPipeline,
    InternalAudioPipelineDefaults,
    InternalAudioPipelineOperation,
    InternalAudioPipelineRecordingInput,
    InternalAudioPipelineSTTInput,
    InternalAudioPipelineVariant,
    InternalSpeechVoice,
)
from managers import audio_pipeline_job_manager
from managers.audio_pipeline_job_manager import AudioPipelineJobManager, _StagedSTTInput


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
    async def asyncSetUp(self) -> None:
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

        self.enterContext(patch.object(AudioPipelineJobManager, "_instance", None))
        self.enterContext(
            patch.object(
                audio_pipeline_job_manager,
                "AudioPipelineManager",
                return_value=self.pipeline_manager,
            )
        )
        self.enterContext(
            patch.object(
                audio_pipeline_job_manager,
                "AudioAssetsManager",
                return_value=self.assets,
            )
        )
        self.enterContext(
            patch.object(
                audio_pipeline_job_manager,
                "execute_transcription",
                self.transcribe,
            )
        )
        self.enterContext(
            patch.object(
                audio_pipeline_job_manager, "execute_synthesis", self.synthesize
            )
        )
        self.enterContext(patch.dict("os.environ", {"AUDIO_MAX_CONCURRENT_JOBS": "2"}))
        self.manager = AudioPipelineJobManager()
        self.addAsyncCleanup(self.manager.shutdown)

    async def test_constructor_preserves_admission_capacity(self) -> None:
        async with self.manager.reserve_job():
            async with self.manager.reserve_job():
                shared = AudioPipelineJobManager()
                self.assertIs(shared, self.manager)
                with self.assertRaises(AudioJobCapacityError):
                    async with shared.reserve_job():
                        self.fail("Repeated construction must not reset capacity")

    async def test_concurrent_construction_initializes_one_shared_admission_limit(
        self,
    ) -> None:
        ready = Barrier(8)

        def create_manager(_index: int) -> AudioPipelineJobManager:
            ready.wait(timeout=5)
            return AudioPipelineJobManager()

        with (
            patch.object(AudioPipelineJobManager, "_instance", None),
            patch.object(
                audio_pipeline_job_manager,
                "configured_audio_job_limit",
                wraps=audio_pipeline_job_manager.configured_audio_job_limit,
            ) as configure,
        ):
            with ThreadPoolExecutor(max_workers=8) as pool:
                managers = list(pool.map(create_manager, range(8)))
            self.addAsyncCleanup(managers[0].shutdown)
            configure.assert_called_once_with()
            self.assertTrue(all(manager is managers[0] for manager in managers))
            async with managers[0].reserve_job():
                async with managers[1].reserve_job():
                    with self.assertRaises(AudioJobCapacityError):
                        async with managers[2].reserve_job():
                            self.fail(
                                "Concurrent callers must share admission capacity"
                            )

    async def test_retries_initialization_after_failure(self) -> None:
        await self.manager.shutdown()
        AudioPipelineJobManager._instance = None
        with patch(
            "managers.audio_pipeline_job_manager.tempfile.TemporaryDirectory",
            side_effect=OSError("staging unavailable"),
        ):
            with self.assertRaises(OSError):
                AudioPipelineJobManager()
        manager = AudioPipelineJobManager()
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
            audio_file: BinaryIO,
            filename: str,
            content_type: str,
            language: str,
            device: str,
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
            audio_file: BinaryIO,
            filename: str,
            content_type: str,
            language: str,
            device: str,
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

        async def fail(*_args: object, **_kwargs: object) -> tuple[str, float]:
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
        self.assertEqual(failed.error_code, InternalAudioJobErrorCode.INTERNAL_ERROR)
        assert failed.error is not None
        self.assertNotIn("private", failed.error)
        self.assertNotIn("private upstream details", "\n".join(logs.output))

    async def test_service_error_exposes_only_sanitized_detail(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        self.transcribe.side_effect = SpeechServiceError(
            InternalAudioJobErrorCode.SERVICE_UNAVAILABLE, upstream_status=503
        )

        with self.assertLogs("audio_pipeline_jobs", level="ERROR") as logs:
            job = await self.manager.start_job(
                "speech-to-text", "cpu", recording_input=RECORDING
            )
            await self.manager.wait(job.id)

        failed = await self.manager.get_job(job.id)
        assert failed is not None
        self.assertEqual(failed.status, InternalAudioJobState.FAILED)
        self.assertEqual(failed.error, "The speech service is unavailable.")
        self.assertEqual(
            failed.error_code, InternalAudioJobErrorCode.SERVICE_UNAVAILABLE
        )
        self.assertIn("upstream_status=503", "\n".join(logs.output))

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

        async def fail(*_args: object) -> tuple[str, float]:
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

        async def blocked_transcription(*_args: object) -> tuple[str, float]:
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
        self.assertEqual(cancelled.status, InternalAudioJobState.CANCELLED)
        self.assertFalse(self.manager._input_directory.exists())

    async def test_shutdown_cancels_active_jobs_and_cleans_tasks(self) -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        async def blocked_transcription(*_args: object) -> tuple[str, float]:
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
        self.assertEqual(cancelled.status, InternalAudioJobState.CANCELLED)
        await self.manager.wait(job.id)
        self.assertEqual(self.manager._tasks, {})

    async def test_cancels_running_stt_job(self) -> None:
        started = asyncio.Event()
        interrupted = asyncio.Event()

        async def blocked_transcription(*_args: object) -> tuple[str, float]:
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

        self.assertEqual(cancelled.status, InternalAudioJobState.CANCELLED)
        self.assertTrue(interrupted.is_set())
        stored = await self.manager.get_job(job.id)
        assert stored is not None
        self.assertEqual(stored.status, InternalAudioJobState.CANCELLED)
        self.assertIsNone(stored.transcript)
        self.assertEqual(self.manager._tasks, {})

    async def test_cancel_stays_cancelled_when_upstream_cleanup_raises(self) -> None:
        started = asyncio.Event()

        async def failing_on_cancel(*_args: object) -> tuple[str, float]:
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

        self.assertEqual(result.status, InternalAudioJobState.CANCELLED)
        self.assertIsNone(result.transcript)

    async def test_cancels_running_tts_job_without_artifact(self) -> None:
        started = asyncio.Event()

        async def blocked_synthesis(*_args: object) -> tuple[bytes, float]:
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

        self.assertEqual(cancelled.status, InternalAudioJobState.CANCELLED)
        self.assertIsNone(cancelled.artifact_path)
        self.assertFalse((Path(self.temp_dir.name) / f"{job.id}.wav").exists())
        self.assertEqual(list(Path(self.temp_dir.name).glob(".audio-job-*")), [])
        self.assertEqual(self.manager._tasks, {})

    async def test_cancelling_uploaded_stt_job_cleans_staged_input(self) -> None:
        started = asyncio.Event()

        async def blocked_transcription(*_args: object) -> tuple[str, float]:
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

        self.assertEqual(cancelled.status, InternalAudioJobState.CANCELLED)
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

        with self.assertRaisesRegex(RuntimeError, "Invalid Audio job transition"):
            self.manager._transition_locked(
                self.manager._jobs[job.id],
                InternalAudioJobState.RUNNING,
            )

    async def test_prunes_oldest_terminal_job_and_its_artifact(self) -> None:
        self.manager._max_terminal_jobs = 2
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.TEXT_TO_SPEECH
        )

        jobs = []
        artifact_paths = []
        for _ in range(3):
            job = await self.manager.start_job(
                "text-to-speech", "cpu", input_text="Hello world", voice="Ryan"
            )
            await self.manager.wait(job.id)
            completed = await self.manager.get_job(job.id)
            jobs.append(job)
            if completed is not None and completed.artifact_path is not None:
                artifact_paths.append(Path(completed.artifact_path))

        self.assertIsNone(await self.manager.get_job(jobs[0].id))
        self.assertIsNotNone(await self.manager.get_job(jobs[1].id))
        self.assertIsNotNone(await self.manager.get_job(jobs[2].id))
        self.assertFalse(artifact_paths[0].exists())
        self.assertTrue(artifact_paths[1].exists())

    async def test_retention_never_removes_active_job(self) -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        async def blocked_transcription(*_args: object) -> tuple[str, float]:
            started.set()
            await release.wait()
            return "Managed transcript", 12.5

        self.manager._max_terminal_jobs = 1
        self.manager.transcribe = blocked_transcription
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

    async def test_shutdown_during_staging_rejects_job_and_cleans_input(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        stage = self.manager._stage_stt_input_async

        async def close_after_staging(
            stt_input: InternalAudioPipelineSTTInput,
        ) -> _StagedSTTInput:
            staged = await stage(stt_input)
            self.manager._closing = True
            return staged

        with patch.object(
            self.manager, "_stage_stt_input_async", side_effect=close_after_staging
        ):
            with self.assertRaises(AudioJobsClosingError):
                await self.manager.start_job(
                    "speech-to-text",
                    "cpu",
                    stt_input=InternalAudioPipelineSTTInput(
                        io.BytesIO(wav_bytes()), "sample.wav", "audio/wav", "en"
                    ),
                )
        self.assertEqual(list(self.manager._input_directory.iterdir()), [])
        self.assertEqual(self.manager._reservations, set())
        self.assertEqual(await self.manager.list_jobs(), [])
        self.transcribe.assert_not_awaited()

    async def test_capacity_includes_reservations_before_staging(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        async with self.manager.reserve_job():
            async with self.manager.reserve_job():
                with patch.object(self.manager, "_stage_stt_input_async") as stage:
                    with self.assertRaises(AudioJobCapacityError):
                        await self.manager.start_job(
                            "speech-to-text",
                            "cpu",
                            stt_input=InternalAudioPipelineSTTInput(
                                io.BytesIO(b"audio"), "sample.wav", "audio/wav", "en"
                            ),
                        )
                    stage.assert_not_called()
        job = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )
        await self.manager.wait(job.id)
        self.assertEqual(self.manager._reservations, set())

    async def test_concurrent_stt_and_tts_share_capacity_and_release_after_cancel(
        self,
    ) -> None:
        self.pipeline_manager.get_pipeline.side_effect = lambda name: pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
            if name == "speech-to-text"
            else InternalAudioPipelineOperation.TEXT_TO_SPEECH
        )
        started = asyncio.Event()

        async def transcribe(*_args: object) -> tuple[str, float]:
            started.set()
            await asyncio.Event().wait()
            return "unreachable", 0.0

        self.manager.transcribe = transcribe
        first = await self.manager.start_job(
            "speech-to-text", "cpu", recording_input=RECORDING
        )
        await started.wait()
        async with self.manager.reserve_job():
            with self.assertRaises(AudioJobCapacityError):
                await self.manager.start_job(
                    "text-to-speech", "cpu", input_text="Hello", voice="Ryan"
                )
            await self.manager.cancel_job(first.id)
            second = await self.manager.start_job(
                "text-to-speech", "cpu", input_text="Hello", voice="Ryan"
            )
            await self.manager.wait(second.id)
        self.assertEqual(self.manager._reservations, set())

    async def test_failed_validation_and_staging_release_capacity(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        for _ in range(3):
            with self.assertRaises(AudioPipelineError):
                await self.manager.start_job("speech-to-text", "cpu")
            with patch.object(
                self.manager,
                "_stage_stt_input_async",
                side_effect=RuntimeError("copy failed"),
            ):
                with self.assertRaisesRegex(RuntimeError, "copy failed"):
                    await self.manager.start_job(
                        "speech-to-text",
                        "cpu",
                        stt_input=InternalAudioPipelineSTTInput(
                            io.BytesIO(b"audio"), "sample.wav", "audio/wav", "en"
                        ),
                    )
        self.assertEqual(self.manager._reservations, set())

    async def test_capacity_is_held_until_staged_input_cleanup_finishes(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        cleaning = asyncio.Event()
        release = asyncio.Event()
        original = self.manager._delete_staged_input

        async def cleanup(staged: _StagedSTTInput | None) -> None:
            cleaning.set()
            await release.wait()
            await original(staged)

        with patch.object(self.manager, "_delete_staged_input", side_effect=cleanup):
            job = await self.manager.start_job(
                "speech-to-text", "cpu", recording_input=RECORDING
            )
            await cleaning.wait()
            try:
                async with self.manager.reserve_job():
                    with self.assertRaises(AudioJobCapacityError):
                        async with self.manager.reserve_job():
                            self.fail("Capacity released before cleanup")
            finally:
                release.set()
                await self.manager.wait(job.id)
        self.assertEqual(self.manager._reservations, set())

    async def test_fast_job_keeps_slot_until_request_cleanup_finishes(self) -> None:
        self.pipeline_manager.get_pipeline.return_value = pipeline(
            InternalAudioPipelineOperation.SPEECH_TO_TEXT
        )
        async with self.manager.reserve_job() as reservation:
            job = await self.manager.start_job(
                "speech-to-text",
                "cpu",
                recording_input=RECORDING,
                reservation=reservation,
            )
            await self.manager.wait(job.id)
            async with self.manager.reserve_job():
                with self.assertRaises(AudioJobCapacityError):
                    async with self.manager.reserve_job():
                        self.fail("Capacity released before request cleanup")
        self.assertEqual(self.manager._reservations, set())


if __name__ == "__main__":
    unittest.main()
