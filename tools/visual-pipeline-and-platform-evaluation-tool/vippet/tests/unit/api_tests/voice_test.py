# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import asyncio
import io
import importlib
import json
import tempfile
import unittest
import wave
from collections.abc import AsyncIterator, Awaitable
from pathlib import Path
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.types import Message

from api import api_schemas as schemas
from api.routes import voice
from audio_assets import SAMPLE_AUDIO_RECORDINGS
import audio_service_client as speech_client
from audio_errors import (
    AudioInputTooLargeError,
    AudioPipelineError,
    AudioPipelineNotFoundError,
    AudioPipelineVariantNotFoundError,
    AudioRecordingInputNotAcceptedError,
    AudioRecordingNotFoundError,
    AudioSTTInputNotAcceptedError,
    AudioTTSInputNotAcceptedError,
    SpeechServiceError,
    SampleAudioDownloadError,
    SampleAudioDownloadTimeoutError,
    SampleAudioStorageError,
)
from internal_types import (
    InternalAudioJobErrorCode,
    InternalAudioJobState,
    InternalAudioPipelineRecordingInput,
    InternalAudioPipelineSTTInput,
    InternalSpeechVoice,
)
from managers.audio_pipeline_job_manager import (
    AudioJobReservation,
    AudioPipelineJobManager,
)
from managers import audio_pipeline_job_manager


def wav_bytes(seconds: int = 1, channels: int = 1) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(channels)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\x00\x00" * 16000 * seconds * channels)
    return buffer.getvalue()


class AudioSchemaTests(unittest.TestCase):
    def test_audio_schema_fields_have_descriptions(self) -> None:
        for model in (
            schemas.TranscriptionResponse,
            schemas.AudioPipelineDefaultsResponse,
            schemas.AudioPipelineVariantResponse,
            schemas.AudioPipelineResponse,
            schemas.AudioPipelineJobStartResponse,
            schemas.AudioRecordingResponse,
            schemas.SampleAudioRecordingResponse,
            schemas.AudioRecordingRunRequest,
            schemas.AudioPipelineRunRequest,
            schemas.AudioJobSummary,
            schemas.AudioJobStatus,
        ):
            for name, field in model.model_fields.items():
                with self.subTest(model=model.__name__, field=name):
                    self.assertTrue(field.description)

    def test_api_and_internal_speech_voices_match(self) -> None:
        self.assertEqual(
            {voice.value for voice in schemas.SpeechVoice},
            {voice.value for voice in InternalSpeechVoice},
        )
        self.assertEqual(
            {voice.value for voice in schemas.SpeechVoice},
            {"Ryan", "Miles", "Aaron", "Nora", "Elena", "Kabir", "Angus"},
        )

    def test_speech_voice_preserves_api_payload(self) -> None:
        for speech_voice in schemas.SpeechVoice:
            with self.subTest(voice=speech_voice.value):
                request = schemas.AudioPipelineRunRequest.model_validate(
                    {"input": "Hello world", "voice": speech_voice.value}
                )
                self.assertIs(request.voice, speech_voice)
                self.assertEqual(
                    request.model_dump(mode="json"),
                    {"input": "Hello world", "voice": speech_voice.value},
                )

    def test_speech_voice_rejects_invalid_values(self) -> None:
        for invalid_voice in (
            None,
            "",
            "Unknown",
            "ryan",
            1,
            ["Ryan"],
            {"name": "Ryan"},
        ):
            with self.subTest(voice=invalid_voice), self.assertRaises(ValidationError):
                schemas.AudioPipelineRunRequest.model_validate(
                    {"input": "Hello world", "voice": invalid_voice}
                )

    def test_openapi_embeds_speech_voice_without_dangling_reference(self) -> None:
        app = FastAPI()
        app.include_router(voice.router, prefix="/voice", tags=["voice"])
        operation = app.openapi()["paths"][
            "/voice/pipelines/{pipeline_id}/variants/{variant_id}/runs"
        ]["post"]
        self.assertEqual(
            set(operation["responses"]),
            {"202", "400", "404", "408", "409", "413", "415", "422", "429", "503"},
        )
        request_schema = operation["requestBody"]["content"]["application/json"][
            "schema"
        ]["oneOf"][0]
        voice_schema = request_schema["properties"]["voice"]

        self.assertNotIn("$ref", voice_schema)
        self.assertNotIn("$defs", request_schema)
        self.assertEqual(
            voice_schema["description"],
            schemas.AudioPipelineRunRequest.model_fields["voice"].description,
        )
        self.assertEqual(
            voice_schema["enum"],
            [voice.value for voice in schemas.SpeechVoice],
        )


class AudioJobManagerImportTests(unittest.TestCase):
    def test_router_import_does_not_initialize_job_manager(self) -> None:
        with patch.object(
            AudioPipelineJobManager, "__init__", return_value=None
        ) as init:
            importlib.reload(voice)

        init.assert_not_called()


class VoiceServiceTests(unittest.IsolatedAsyncioTestCase):
    """Upstream speech-service calls made on behalf of Audio pipeline jobs."""

    def setUp(self) -> None:
        self.requests: list[httpx.Request] = []
        self.upstream: httpx.Response | None = None
        self.failure: type[httpx.RequestError] | None = None
        client_patch = patch.object(
            speech_client,
            "create_client",
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(self.respond)),
        )
        client_patch.start()
        self.addCleanup(client_patch.stop)

    def respond(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.failure:
            raise self.failure("private network detail", request=request)
        if self.upstream is not None:
            return self.upstream
        if request.url.path.endswith("transcriptions"):
            return httpx.Response(200, json={"text": "Hello world"})
        return httpx.Response(
            200, content=wav_bytes(), headers={"content-type": "audio/wav"}
        )

    async def transcribe(
        self,
        content: bytes | None = None,
        device: str = "CPU",
        filename: str = "sentence.wav",
        content_type: str = "audio/wav",
    ) -> tuple[str, float]:
        return await speech_client.execute_transcription(
            io.BytesIO(wav_bytes() if content is None else content),
            filename,
            content_type,
            "en",
            device,
        )

    async def assert_service_error(
        self,
        coroutine: Awaitable[tuple[str, float] | tuple[bytes, float]],
        detail: str,
    ) -> SpeechServiceError:
        with self.assertRaises(SpeechServiceError) as context:
            await coroutine
        self.assertEqual(str(context.exception), detail)
        self.assertNotIn("private", str(context.exception))
        return context.exception

    async def test_transcription_is_independent(self) -> None:
        for _ in range(2):
            text, _ = await self.transcribe()
            self.assertEqual(text, "Hello world")
        self.assertEqual(len(self.requests), 2)
        for request in self.requests:
            self.assertNotIn(b"session_id", request.content)
            self.assertNotIn(b"prompt", request.content)

    async def test_forwards_selected_devices(self) -> None:
        await self.transcribe(device="GPU")
        await speech_client.execute_synthesis("Hello world", "Angus", "NPU")

        self.assertIn(b'name="device"', self.requests[0].content)
        self.assertIn(b"GPU", self.requests[0].content)
        self.assertEqual(
            json.loads(self.requests[1].content),
            {
                "input": "Hello world",
                "voice": "Angus",
                "response_format": "wav",
                "device": "NPU",
            },
        )

    async def test_preserves_uploaded_audio_metadata(self) -> None:
        content = b"ID3\x04\x00\x00audio payload"

        await self.transcribe(
            content,
            filename="../folder\\sample.mp3",
            content_type="audio/mpeg",
        )

        self.assertEqual(len(self.requests), 1)
        self.assertIn(b'filename="sample.mp3"', self.requests[0].content)
        self.assertIn(b"Content-Type: audio/mpeg", self.requests[0].content)
        self.assertIn(content, self.requests[0].content)

    async def test_speech_returns_wav(self) -> None:
        content, _ = await speech_client.execute_synthesis(
            "Hello world", "Angus", "CPU"
        )

        self.assertEqual(content, wav_bytes())

    async def test_timings_belong_to_each_conversion(self) -> None:
        with patch.object(
            speech_client, "perf_counter", side_effect=[10, 10.25, 20, 20.75]
        ):
            _, transcription_ms = await self.transcribe()
            _, speech_ms = await speech_client.execute_synthesis("Hello", "Ryan", "CPU")

        self.assertEqual(transcription_ms, 250.0)
        self.assertEqual(speech_ms, 750.0)

    async def test_forwards_safe_audio_validation_errors(self) -> None:
        for detail in sorted(speech_client.SAFE_AUDIO_VALIDATION_DETAILS):
            with self.subTest(detail=detail):
                self.upstream = httpx.Response(
                    400,
                    json={
                        "error": {
                            "message": detail,
                            "type": "invalid_request_error",
                            "param": None,
                            "code": "invalid_request",
                        }
                    },
                )

                await self.assert_service_error(self.transcribe(), detail)

    async def test_sanitizes_unknown_audio_validation_errors(self) -> None:
        self.upstream = httpx.Response(
            400,
            json={
                "error": {
                    "message": "Audio file not found: /private/storage/session.wav",
                    "type": "invalid_request_error",
                    "param": None,
                    "code": "invalid_request",
                }
            },
        )

        await self.assert_service_error(
            self.transcribe(),
            "The speech service rejected the input or selected device.",
        )

    async def test_bounds_audio_validation_error_responses(self) -> None:
        self.upstream = httpx.Response(
            400,
            content=b"x" * (speech_client.MAX_ERROR_RESPONSE_BYTES + 1),
        )

        await self.assert_service_error(
            self.transcribe(),
            "The speech service rejected the input or selected device.",
        )

    async def test_input_rejections_use_neutral_fallback(self) -> None:
        for operation in ("speech_to_text", "text_to_speech"):
            for status in (400, 413, 415, 422):
                with self.subTest(operation=operation, status=status):
                    self.upstream = httpx.Response(
                        status,
                        json={"error": {"message": "private service detail"}},
                    )
                    error = await self.assert_service_error(
                        self.transcribe()
                        if operation == "speech_to_text"
                        else speech_client.execute_synthesis("Hello", "Ryan", "CPU"),
                        "The speech service rejected the input or selected device.",
                    )
                    self.assertEqual(
                        error.code, InternalAudioJobErrorCode.INPUT_REJECTED
                    )
                    self.assertEqual(error.upstream_status, status)

    async def test_upstream_errors_are_sanitized(self) -> None:
        for upstream_status, expected_detail in [
            (429, "The speech service is busy. Try again later."),
            (500, "The speech service is unavailable."),
            (302, "The speech service is unavailable."),
        ]:
            with self.subTest(upstream_status=upstream_status):
                self.upstream = httpx.Response(
                    upstream_status, text="private service detail"
                )
                await self.assert_service_error(
                    speech_client.execute_synthesis("Hello", "Ryan", "CPU"),
                    expected_detail,
                )

    async def test_unavailable_service(self) -> None:
        for error, expected_detail in [
            (httpx.ConnectError, "The speech service is unavailable."),
            (httpx.ReadTimeout, "Speech conversion timed out. Try a shorter input."),
        ]:
            with self.subTest(error=error):
                self.failure = error
                await self.assert_service_error(
                    speech_client.execute_synthesis("Hello", "Ryan", "CPU"),
                    expected_detail,
                )

    async def test_total_upstream_deadline_is_reported_as_timeout(self) -> None:
        async def respond(_request: httpx.Request) -> httpx.Response:
            await asyncio.Event().wait()
            return httpx.Response(200)

        with (
            patch.object(speech_client, "TIMEOUT_SECONDS", 0.01),
            patch.object(
                speech_client,
                "create_client",
                lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond)),
            ),
        ):
            error = await self.assert_service_error(
                self.transcribe(), "Speech conversion timed out. Try a shorter input."
            )
        self.assertEqual(error.code, InternalAudioJobErrorCode.TIMEOUT)

    async def test_failure_categories_do_not_depend_on_upstream_body(self) -> None:
        for status, code in (
            (429, InternalAudioJobErrorCode.SERVICE_BUSY),
            (408, InternalAudioJobErrorCode.TIMEOUT),
            (504, InternalAudioJobErrorCode.TIMEOUT),
            (415, InternalAudioJobErrorCode.INPUT_REJECTED),
            (422, InternalAudioJobErrorCode.INPUT_REJECTED),
            (503, InternalAudioJobErrorCode.SERVICE_UNAVAILABLE),
        ):
            with self.subTest(status=status):
                self.upstream = httpx.Response(status, text="private body")
                with self.assertRaises(SpeechServiceError) as caught:
                    await self.transcribe()
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(caught.exception.upstream_status, status)
                self.assertNotIn("private", str(caught.exception))

    async def test_rejects_invalid_upstream_payload(self) -> None:
        self.upstream = httpx.Response(200, json={"text": 123})

        await self.assert_service_error(
            self.transcribe(), "The speech service returned an invalid transcription."
        )
        await self.assert_service_error(
            speech_client.execute_synthesis("Hello", "Ryan", "CPU"),
            "The speech service returned invalid audio.",
        )

    async def test_rejects_oversized_upstream_response(self) -> None:
        self.upstream = httpx.Response(200, content=b"x" * (128 * 1024 + 1))

        await self.assert_service_error(
            self.transcribe(), "The speech service response exceeded the size limit."
        )

    async def test_timing_includes_body_and_is_isolated_between_requests(
        self,
    ) -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        class TranscriptionStream(httpx.AsyncByteStream):
            async def __aiter__(self) -> AsyncIterator[bytes]:
                started.set()
                yield b'{"text":'
                await release.wait()
                yield b'"Hello world"}'

        def respond(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("transcriptions"):
                return httpx.Response(200, stream=TranscriptionStream())
            return httpx.Response(
                200, content=wav_bytes(), headers={"content-type": "audio/wav"}
            )

        with (
            patch.object(
                speech_client, "perf_counter", side_effect=[10, 20, 20.25, 21]
            ),
            patch.object(
                speech_client,
                "create_client",
                lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond)),
            ),
        ):
            async with asyncio.timeout(5):
                pending = asyncio.create_task(self.transcribe())
                try:
                    await started.wait()
                    _, speech_ms = await speech_client.execute_synthesis(
                        "Hello", "Ryan", "CPU"
                    )
                finally:
                    release.set()
                    text, transcription_ms = await pending

        self.assertEqual(speech_ms, 250.0)
        self.assertEqual(transcription_ms, 11000.0)
        self.assertEqual(text, "Hello world")


class AudioAdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.enterContext(patch.object(AudioPipelineJobManager, "_instance", None))
        self.enterContext(
            patch.object(audio_pipeline_job_manager, "AudioPipelineManager")
        )
        self.enterContext(
            patch.object(audio_pipeline_job_manager, "AudioAssetsManager")
        )
        self.enterContext(patch.dict("os.environ", {"AUDIO_MAX_CONCURRENT_JOBS": "2"}))
        self.manager = AudioPipelineJobManager()
        self.addAsyncCleanup(self.manager.shutdown)

    async def test_full_capacity_returns_429_without_reading_request_body(self) -> None:
        receive = AsyncMock(side_effect=AssertionError("body must not be read"))
        request = Request(
            {
                "type": "http",
                "headers": [(b"content-type", b"multipart/form-data; boundary=test")],
            },
            receive,
        )
        async with self.manager.reserve_job():
            async with self.manager.reserve_job():
                with self.assertRaises(HTTPException) as caught:
                    await voice.run_audio_pipeline_variant("stt", "cpu", request)
        self.assertEqual(caught.exception.status_code, 429)
        receive.assert_not_awaited()
        self.assertEqual(await self.manager.list_jobs(), [])

    async def test_shutdown_returns_503_without_reading_request_body(self) -> None:
        await self.manager.shutdown()
        receive = AsyncMock(side_effect=AssertionError("body must not be read"))
        request = Request(
            {"type": "http", "headers": [(b"content-type", b"application/json")]},
            receive,
        )
        with self.assertRaises(HTTPException) as caught:
            await voice.run_audio_pipeline_variant("tts", "cpu", request)
        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(caught.exception.detail, "Audio jobs are shutting down.")
        receive.assert_not_awaited()
        self.assertEqual(self.manager._reservations, set())
        self.assertEqual(await self.manager.list_jobs(), [])

    async def test_shutdown_after_admission_returns_503_and_releases_slot(self) -> None:
        request = Request(
            {"type": "http", "headers": [(b"content-type", b"application/json")]}
        )
        with patch.object(
            voice,
            "_start_audio_pipeline_request",
            side_effect=voice.AudioJobsClosingError("Audio jobs are shutting down."),
        ):
            with self.assertRaises(HTTPException) as caught:
                await voice.run_audio_pipeline_variant("tts", "cpu", request)
        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(caught.exception.detail, "Audio jobs are shutting down.")
        self.assertEqual(self.manager._reservations, set())
        self.assertEqual(await self.manager.list_jobs(), [])

    async def test_request_deadline_releases_slot_without_creating_job(self) -> None:
        async def receive() -> Message:
            await asyncio.Event().wait()
            return {"type": "http.request", "body": b""}

        request = Request(
            {"type": "http", "headers": [(b"content-type", b"application/json")]},
            receive,
        )
        with patch.object(voice, "AUDIO_REQUEST_TIMEOUT_SECONDS", 0.01):
            with self.assertRaises(HTTPException) as caught:
                await voice.run_audio_pipeline_variant("tts", "cpu", request)
        self.assertEqual(caught.exception.status_code, 408)
        self.assertEqual(self.manager._reservations, set())
        self.assertEqual(await self.manager.list_jobs(), [])

    async def test_disconnect_releases_upload_slot(self) -> None:
        request = Request(
            {"type": "http", "headers": [(b"content-type", b"application/json")]},
            AsyncMock(return_value={"type": "http.disconnect"}),
        )
        from starlette.requests import ClientDisconnect

        with self.assertRaises(ClientDisconnect):
            await voice.run_audio_pipeline_variant("tts", "cpu", request)
        self.assertEqual(self.manager._reservations, set())


class VoiceRoutesTests(unittest.TestCase):
    def setUp(self) -> None:
        app = FastAPI()
        app.state.voice_available = True
        app.include_router(voice.router, prefix="/voice")
        self.app = app
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(app.dependency_overrides.clear)

    def use_audio_jobs(self, jobs: SimpleNamespace) -> None:
        self.reservation = AudioJobReservation()

        @asynccontextmanager
        async def reserve_job() -> AsyncIterator[AudioJobReservation]:
            yield self.reservation

        jobs.reserve_job = reserve_job
        self.enterContext(
            patch.object(voice, "AudioPipelineJobManager", return_value=jobs)
        )

    def test_lists_audio_pipeline_catalog(self) -> None:
        catalog = SimpleNamespace(
            list_pipelines=lambda: [
                SimpleNamespace(
                    id="speech-to-text",
                    name="Speech to Text",
                    description="Transcribe managed audio.",
                    type="audio",
                    operation="speech_to_text",
                    tags=["Audio"],
                    thumbnail="data:image/png;base64,audio",
                    required_models=["Whisper Base"],
                    variants=[
                        SimpleNamespace(id="cpu", name="CPU", device="CPU"),
                        SimpleNamespace(id="gpu", name="GPU", device="GPU"),
                        SimpleNamespace(id="npu", name="NPU", device="NPU"),
                    ],
                    defaults=SimpleNamespace(
                        audio="OSR_us_000_0010_8k.wav",
                        language="en",
                        text=None,
                        voice=None,
                    ),
                )
            ]
        )
        with patch.object(
            voice,
            "AudioPipelineManager",
            return_value=catalog,
            create=True,
        ):
            response = self.client.get("/voice/pipelines")

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.json()], ["speech-to-text"])
        self.assertEqual(response.json()[0]["type"], "audio")
        self.assertNotIn("available", response.json()[0])
        self.assertEqual(response.json()[0]["thumbnail"], "data:image/png;base64,audio")
        self.assertEqual(response.json()[0]["required_models"], ["Whisper Base"])
        self.assertEqual(
            response.json()[0]["variants"],
            [
                {"id": "cpu", "name": "CPU", "device": "CPU"},
                {"id": "gpu", "name": "GPU", "device": "GPU"},
                {"id": "npu", "name": "NPU", "device": "NPU"},
            ],
        )
        self.assertEqual(response.json()[0]["defaults"]["language"], "en")

    def test_lists_empty_audio_pipeline_catalog(self) -> None:
        catalog = SimpleNamespace(list_pipelines=lambda: [])
        with patch.object(
            voice,
            "AudioPipelineManager",
            return_value=catalog,
            create=True,
        ):
            response = self.client.get("/voice/pipelines")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    def test_starts_custom_tts_pipeline_job(self) -> None:
        job = SimpleNamespace(id="job-1", status=InternalAudioJobState.RUNNING)
        jobs = SimpleNamespace(start_job=AsyncMock(return_value=job))
        self.use_audio_jobs(jobs)
        response = self.client.post(
            "/voice/pipelines/text-to-speech/variants/gpu/runs",
            json={"input": "Custom sentence", "voice": "Angus"},
        )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"job_id": "job-1", "status": "RUNNING"})
        jobs.start_job.assert_awaited_once_with(
            "text-to-speech",
            "gpu",
            input_text="Custom sentence",
            voice="Angus",
            reservation=self.reservation,
        )

    def test_starts_managed_stt_upload(self) -> None:
        job = SimpleNamespace(id="job-1", status=InternalAudioJobState.RUNNING)
        observed: dict[str, object] = {}

        async def start_job(
            pipeline_id: str,
            variant_id: str,
            *,
            stt_input: InternalAudioPipelineSTTInput,
            reservation: AudioJobReservation,
        ) -> SimpleNamespace:
            observed["pipeline"] = (pipeline_id, variant_id)
            observed["content"] = stt_input.file.read()
            observed["metadata"] = (
                stt_input.filename,
                stt_input.content_type,
                stt_input.language,
            )
            return job

        jobs = SimpleNamespace(start_job=AsyncMock(side_effect=start_job))
        self.use_audio_jobs(jobs)

        response = self.client.post(
            "/voice/pipelines/speech-to-text/variants/npu/runs",
            data={"language": "pl"},
            files={
                "file": (
                    "../folder\\sample.mp3",
                    b"uploaded audio",
                    "audio/mpeg",
                )
            },
        )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"job_id": "job-1", "status": "RUNNING"})
        self.assertEqual(observed["pipeline"], ("speech-to-text", "npu"))
        self.assertEqual(observed["content"], b"uploaded audio")
        self.assertEqual(
            observed["metadata"],
            ("sample.mp3", "audio/mpeg", "pl"),
        )

    def test_normalizes_managed_stt_upload_media_type(self) -> None:
        job = SimpleNamespace(id="job-1", status=InternalAudioJobState.RUNNING)
        observed: dict[str, object] = {}

        async def start_job(
            _pipeline_id: str,
            _variant_id: str,
            *,
            stt_input: InternalAudioPipelineSTTInput,
            reservation: AudioJobReservation,
        ) -> SimpleNamespace:
            observed["content_type"] = stt_input.content_type
            return job

        jobs = SimpleNamespace(start_job=AsyncMock(side_effect=start_job))
        self.use_audio_jobs(jobs)

        response = self.client.post(
            "/voice/pipelines/speech-to-text/variants/cpu/runs",
            data={"language": "en"},
            files={
                "file": (
                    "sample.wav",
                    b"audio",
                    "not-a-media-type",
                )
            },
        )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(observed["content_type"], "application/octet-stream")

    def test_rejects_invalid_managed_stt_multipart(self) -> None:
        jobs = SimpleNamespace(start_job=AsyncMock())
        self.use_audio_jobs(jobs)

        missing_file = self.client.post(
            "/voice/pipelines/speech-to-text/variants/cpu/runs",
            data={"language": "en"},
            files={
                "ignored": (
                    "ignored.bin",
                    b"ignored",
                    "application/octet-stream",
                )
            },
        )
        invalid_language = self.client.post(
            "/voice/pipelines/speech-to-text/variants/cpu/runs",
            data={"language": "english"},
            files={"file": ("sample.wav", b"audio", "audio/wav")},
        )

        self.assertEqual(missing_file.status_code, 422)
        self.assertEqual(invalid_language.status_code, 422)
        jobs.start_job.assert_not_called()

    def test_rejects_unsupported_or_missing_run_body(self) -> None:
        jobs = SimpleNamespace(start_job=AsyncMock())
        self.use_audio_jobs(jobs)

        unsupported = self.client.post(
            "/voice/pipelines/speech-to-text/variants/cpu/runs",
            content=b"audio",
            headers={"Content-Type": "audio/wav"},
        )
        missing = self.client.post("/voice/pipelines/speech-to-text/variants/cpu/runs")

        self.assertEqual(unsupported.status_code, 415)
        self.assertEqual(missing.status_code, 415)
        jobs.start_job.assert_not_called()

    def test_rejects_stt_upload_for_tts_pipeline(self) -> None:
        jobs = SimpleNamespace(
            start_job=AsyncMock(
                side_effect=AudioSTTInputNotAcceptedError(
                    "Text-to-speech pipelines do not accept STT input."
                )
            )
        )
        self.use_audio_jobs(jobs)

        response = self.client.post(
            "/voice/pipelines/text-to-speech/variants/cpu/runs",
            data={"language": "en"},
            files={"file": ("sample.wav", b"audio", "audio/wav")},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            {"detail": "This Audio pipeline does not accept STT input."},
        )

    def test_rejects_invalid_custom_tts_pipeline_input(self) -> None:
        jobs = SimpleNamespace(start_job=AsyncMock())
        invalid_payloads = [
            {"input": "", "voice": "Ryan"},
            {"input": "x" * 201, "voice": "Ryan"},
            {"input": "Custom sentence", "voice": "Unknown"},
            {"input": "Custom sentence", "voice": "Ryan", "extra": True},
        ]
        self.use_audio_jobs(jobs)
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                response = self.client.post(
                    "/voice/pipelines/text-to-speech/variants/cpu/runs",
                    json=payload,
                )
                self.assertEqual(response.status_code, 422)

        jobs.start_job.assert_not_called()

    def test_rejects_tts_input_for_stt_pipeline(self) -> None:
        jobs = SimpleNamespace(
            start_job=AsyncMock(
                side_effect=AudioTTSInputNotAcceptedError(
                    "Speech-to-text pipelines do not accept TTS overrides."
                )
            )
        )
        self.use_audio_jobs(jobs)
        response = self.client.post(
            "/voice/pipelines/speech-to-text/variants/cpu/runs",
            json={"input": "Custom sentence", "voice": "Ryan"},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            {"detail": "This Audio pipeline does not accept TTS input."},
        )

    def test_rejects_unknown_audio_pipeline_variant_run(self) -> None:
        jobs = SimpleNamespace(
            start_job=AsyncMock(
                side_effect=AudioPipelineVariantNotFoundError("variant unavailable")
            )
        )
        self.use_audio_jobs(jobs)
        response = self.client.post(
            "/voice/pipelines/speech-to-text/variants/missing/runs",
            json={"recording": "sample.wav", "language": "en"},
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(), {"detail": "Audio pipeline variant not found."}
        )

    def test_rejects_unknown_audio_pipeline_run(self) -> None:
        jobs = SimpleNamespace(
            start_job=AsyncMock(
                side_effect=AudioPipelineNotFoundError("pipeline unavailable")
            )
        )
        self.use_audio_jobs(jobs)
        response = self.client.post(
            "/voice/pipelines/missing/variants/cpu/runs",
            json={"recording": "sample.wav", "language": "en"},
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"detail": "Audio pipeline not found."})

    def test_lists_audio_recordings(self) -> None:
        assets = SimpleNamespace(
            list_assets=MagicMock(
                return_value=[
                    SimpleNamespace(
                        filename="OSR_us_000_0010_8k.wav",
                        path="/audio/OSR_us_000_0010_8k.wav",
                        duration_seconds=33.5,
                    ),
                    SimpleNamespace(
                        filename="vippet info.wav",
                        path="/audio/vippet info.wav",
                        duration_seconds=15.0,
                    ),
                ]
            )
        )
        with patch.object(voice, "AudioAssetsManager", return_value=assets):
            response = self.client.get("/voice/recordings")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [
                {
                    "filename": "OSR_us_000_0010_8k.wav",
                    "duration_seconds": 33.5,
                    "audio_url": "/api/v1/voice/recordings/OSR_us_000_0010_8k.wav/audio",
                },
                {
                    "filename": "vippet info.wav",
                    "duration_seconds": 15.0,
                    "audio_url": "/api/v1/voice/recordings/vippet%20info.wav/audio",
                },
            ],
        )
        assets.list_assets.assert_called_once_with()

    def test_lists_sample_audio_recordings(self) -> None:
        assets = SimpleNamespace(
            get_asset=MagicMock(
                side_effect=lambda name: (
                    SimpleNamespace(filename=name)
                    if name == "OSR_us_000_0011_8k.wav"
                    else None
                )
            )
        )
        with patch.object(voice, "AudioAssetsManager", return_value=assets):
            response = self.client.get("/voice/sample-recordings")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 3)
        self.assertEqual(
            response.json()[0],
            {
                "filename": "OSR_us_000_0010_8k.wav",
                "gender": "F",
                "format": "16b PCM",
                "sample_rate": "8 kHz",
                "description": "Harvard sentences",
                "downloaded": False,
            },
        )
        self.assertEqual(
            [item["downloaded"] for item in response.json()], [False, True, False]
        )

    def test_downloads_allowlisted_sample_audio_to_server(self) -> None:
        assets = SimpleNamespace(
            download_sample_recording=AsyncMock(
                return_value=SAMPLE_AUDIO_RECORDINGS[0]
            ),
        )
        with patch.object(voice, "AudioAssetsManager", return_value=assets):
            response = self.client.post(
                "/voice/sample-recordings/OSR_us_000_0010_8k.wav/download"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["filename"], "OSR_us_000_0010_8k.wav")
        self.assertTrue(response.json()["downloaded"])
        assets.download_sample_recording.assert_awaited_once_with(
            "OSR_us_000_0010_8k.wav"
        )

    def test_skips_fetch_for_already_downloaded_sample_audio(self) -> None:
        assets = SimpleNamespace(
            download_sample_recording=AsyncMock(
                return_value=SAMPLE_AUDIO_RECORDINGS[0]
            ),
        )
        with patch.object(voice, "AudioAssetsManager", return_value=assets):
            response = self.client.post(
                "/voice/sample-recordings/OSR_us_000_0010_8k.wav/download"
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["downloaded"])
        assets.download_sample_recording.assert_awaited_once()

    def test_rejects_unknown_sample_audio_filename(self) -> None:
        assets = SimpleNamespace(
            download_sample_recording=AsyncMock(
                side_effect=AudioRecordingNotFoundError(
                    "Sample audio recording not found."
                )
            )
        )
        with patch.object(voice, "AudioAssetsManager", return_value=assets):
            response = self.client.post("/voice/sample-recordings/other.wav/download")

        self.assertEqual(response.status_code, 404)
        assets.download_sample_recording.assert_awaited_once_with("other.wav")

    def test_rejects_oversized_sample_audio(self) -> None:
        assets = SimpleNamespace(
            download_sample_recording=AsyncMock(
                side_effect=SampleAudioDownloadError(
                    "Audio sample exceeds the size limit."
                )
            ),
        )
        with patch.object(voice, "AudioAssetsManager", return_value=assets):
            response = self.client.post(
                "/voice/sample-recordings/OSR_us_000_0010_8k.wav/download"
            )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(
            response.json()["detail"], "Audio sample exceeds the size limit."
        )

    def test_maps_sample_timeout_and_storage_errors(self) -> None:
        for error, status in (
            (SampleAudioDownloadTimeoutError("Audio sample download timed out."), 504),
            (SampleAudioStorageError("Unable to store audio sample."), 500),
        ):
            with self.subTest(status=status):
                assets = SimpleNamespace(
                    download_sample_recording=AsyncMock(side_effect=error)
                )
                with patch.object(voice, "AudioAssetsManager", return_value=assets):
                    response = self.client.post(
                        "/voice/sample-recordings/OSR_us_000_0010_8k.wav/download"
                    )
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json(), {"detail": str(error)})

    def test_lists_empty_audio_recordings(self) -> None:
        assets = SimpleNamespace(list_assets=MagicMock(return_value=[]))
        with patch.object(voice, "AudioAssetsManager", return_value=assets):
            response = self.client.get("/voice/recordings")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])
        assets.list_assets.assert_called_once_with()

    def test_serves_registered_recording_audio(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.wav"
            path.write_bytes(wav_bytes())
            assets = SimpleNamespace(
                get_asset=MagicMock(
                    return_value=SimpleNamespace(
                        filename="sample.wav", path=str(path), duration_seconds=0.1
                    )
                )
            )
            with patch.object(voice, "AudioAssetsManager", return_value=assets):
                response = self.client.get("/voice/recordings/sample.wav/audio")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "audio/wav")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.content, wav_bytes())
        assets.get_asset.assert_called_once_with("sample.wav")

    def test_rejects_unregistered_recording_audio(self) -> None:
        assets = SimpleNamespace(get_asset=MagicMock(return_value=None))
        with patch.object(voice, "AudioAssetsManager", return_value=assets):
            response = self.client.get("/voice/recordings/missing.wav/audio")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"detail": "Audio recording not found."})
        assets.get_asset.assert_called_once_with("missing.wav")

    def test_starts_stt_job_with_registered_recording(self) -> None:
        job = SimpleNamespace(id="job-1", status=InternalAudioJobState.RUNNING)
        jobs = SimpleNamespace(start_job=AsyncMock(return_value=job))
        self.use_audio_jobs(jobs)

        response = self.client.post(
            "/voice/pipelines/speech-to-text/variants/npu/runs",
            json={"recording": "sample.wav", "language": "pl"},
        )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"job_id": "job-1", "status": "RUNNING"})
        jobs.start_job.assert_awaited_once_with(
            "speech-to-text",
            "npu",
            recording_input=InternalAudioPipelineRecordingInput(
                filename="sample.wav", language="pl"
            ),
            reservation=self.reservation,
        )

    def test_rejects_invalid_recording_run_request(self) -> None:
        jobs = SimpleNamespace(start_job=AsyncMock())
        self.use_audio_jobs(jobs)
        invalid_payloads = [
            {"recording": "", "language": "en"},
            {"recording": "sample.wav", "language": "english"},
            {"recording": "sample.wav"},
            {"language": "en"},
            {"recording": "sample.wav", "language": "en", "extra": True},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                response = self.client.post(
                    "/voice/pipelines/speech-to-text/variants/cpu/runs", json=payload
                )
                self.assertEqual(response.status_code, 422)

        jobs.start_job.assert_not_called()

    def test_rejects_unknown_recording_run(self) -> None:
        jobs = SimpleNamespace(
            start_job=AsyncMock(
                side_effect=AudioRecordingNotFoundError("recording unavailable")
            )
        )
        self.use_audio_jobs(jobs)

        response = self.client.post(
            "/voice/pipelines/speech-to-text/variants/cpu/runs",
            json={"recording": "missing.wav", "language": "en"},
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"detail": "Audio recording not found."})

    def test_rejects_recording_for_tts_pipeline(self) -> None:
        jobs = SimpleNamespace(
            start_job=AsyncMock(
                side_effect=AudioRecordingInputNotAcceptedError(
                    "Text-to-speech pipelines do not accept recording input."
                )
            )
        )
        self.use_audio_jobs(jobs)

        response = self.client.post(
            "/voice/pipelines/text-to-speech/variants/cpu/runs",
            json={"recording": "sample.wav", "language": "en"},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            {"detail": "This Audio pipeline does not accept recording input."},
        )

    def test_start_job_errors_are_mapped_by_type(self) -> None:
        for error_type, status_code, detail in (
            (AudioInputTooLargeError, 413, "The input exceeds the upload limit."),
            (AudioRecordingNotFoundError, 404, "Audio recording not found."),
            (
                AudioPipelineVariantNotFoundError,
                404,
                "Audio pipeline variant not found.",
            ),
            (AudioPipelineNotFoundError, 404, "Audio pipeline not found."),
            (
                AudioRecordingInputNotAcceptedError,
                400,
                "This Audio pipeline does not accept recording input.",
            ),
            (
                AudioTTSInputNotAcceptedError,
                400,
                "This Audio pipeline does not accept TTS input.",
            ),
            (
                AudioSTTInputNotAcceptedError,
                400,
                "This Audio pipeline does not accept STT input.",
            ),
            (AudioPipelineError, 409, "Audio pipeline is unavailable."),
        ):
            with self.subTest(error_type=error_type.__name__):
                self.use_audio_jobs(
                    SimpleNamespace(
                        start_job=AsyncMock(side_effect=error_type("changed message"))
                    )
                )

                response = self.client.post(
                    "/voice/pipelines/speech-to-text/variants/cpu/runs",
                    json={"recording": "sample.wav", "language": "en"},
                )

                self.assertEqual(response.status_code, status_code)
                self.assertEqual(response.json(), {"detail": detail})

    def test_unexpected_value_error_is_not_mapped_to_conflict(self) -> None:
        self.use_audio_jobs(
            SimpleNamespace(start_job=AsyncMock(side_effect=ValueError("unexpected")))
        )

        with self.assertRaisesRegex(ValueError, "unexpected"):
            self.client.post(
                "/voice/pipelines/speech-to-text/variants/cpu/runs",
                json={"recording": "sample.wav", "language": "en"},
            )

    def test_downloads_completed_tts_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifact = Path(directory) / "job-1.wav"
            artifact.write_bytes(wav_bytes())
            job = SimpleNamespace(
                status=InternalAudioJobState.COMPLETED,
                artifact_path=str(artifact),
                artifact_filename="job-1.wav",
            )
            jobs = SimpleNamespace(get_job=AsyncMock(return_value=job))
            self.use_audio_jobs(jobs)
            response = self.client.get("/voice/jobs/job-1/artifact")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, wav_bytes())
        self.assertEqual(response.headers["content-type"], "audio/wav")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        self.assertIn("speech.wav", response.headers["content-disposition"])
