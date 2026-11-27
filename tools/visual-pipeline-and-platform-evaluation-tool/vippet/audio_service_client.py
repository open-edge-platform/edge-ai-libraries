# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import asyncio
import io
import logging
import os
import re
import wave
from time import perf_counter
from typing import BinaryIO

import httpx

from api.api_schemas import TranscriptionResponse
from audio_errors import (
    SampleAudioDownloadError,
    SampleAudioDownloadTimeoutError,
    SpeechServiceError,
)
from internal_types import InternalAudioJobErrorCode

logger = logging.getLogger(__name__)

MAX_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_ERROR_RESPONSE_BYTES = 8 * 1024
TIMEOUT_SECONDS = 20 * 60
SAMPLE_AUDIO_TIMEOUT_SECONDS = 30
MAX_SAMPLE_AUDIO_BYTES = 2 * 1024 * 1024
AUDIO_ANALYZER_URL = os.getenv("AUDIO_ANALYZER_URL", "http://audio-analyzer:8010")
TEXT_TO_SPEECH_URL = os.getenv("TEXT_TO_SPEECH_URL", "http://text-to-speech:8011")
MEDIA_TYPE_PATTERN = re.compile(
    r"[A-Za-z0-9!#$%&'*+.^_`|~-]+/[A-Za-z0-9!#$%&'*+.^_`|~-]+"
)
SAFE_AUDIO_VALIDATION_DETAILS = frozenset(
    {
        "No filename provided",
        "Invalid file type",
        "File too large",
        "Uploaded file is empty",
        "Uploaded file is not a valid audio file",
    }
)


def normalize_upload_filename(filename: str | None) -> str:
    """Prepare a filename for forwarding as multipart upload metadata.

    Remove Unix and Windows directory components and nonprintable characters,
    keep at most 255 characters, and use ``audio`` when no usable name remains.
    This does not validate the uploaded file contents.
    """
    basename = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    printable_basename = "".join(
        character for character in basename if character.isprintable()
    )
    return printable_basename[-255:] or "audio"


def normalize_media_type(content_type: str | None) -> str:
    """Return a bounded type/subtype token suitable for multipart metadata.

    Missing, malformed, parameterized, or overlong values become
    ``application/octet-stream``; the file contents are not inspected.
    """
    if (
        content_type
        and len(content_type) <= 127
        and MEDIA_TYPE_PATTERN.fullmatch(content_type)
    ):
        return content_type
    return "application/octet-stream"


async def read_safe_error_detail(
    response: httpx.Response, allowed_details: frozenset[str]
) -> str | None:
    """Read an allowlisted error message without exposing arbitrary upstream data.

    Consume at most ``MAX_ERROR_RESPONSE_BYTES`` into the buffer and return
    ``error.message`` only if it exactly matches an allowed detail. Oversized,
    malformed, or unrecognized payloads return None for the caller's fallback.
    """
    content = bytearray()
    async for chunk in response.aiter_bytes():
        if len(content) + len(chunk) > MAX_ERROR_RESPONSE_BYTES:
            return None
        content.extend(chunk)
    try:
        payload = httpx.Response(response.status_code, content=bytes(content)).json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if not isinstance(error, dict):
        return None
    detail = error.get("message")
    return detail if isinstance(detail, str) and detail in allowed_details else None


def create_client() -> httpx.AsyncClient:
    """Create a speech-service client whose caller owns its async lifetime.

    Apply a five-second connection timeout and the conversion timeout, disable
    redirects, and ignore proxy and certificate settings from the environment.
    """
    return httpx.AsyncClient(
        timeout=httpx.Timeout(TIMEOUT_SECONDS, connect=5.0),
        trust_env=False,
        follow_redirects=False,
    )


def create_sample_audio_client() -> httpx.AsyncClient:
    """Create a bounded, proxy-aware client for allowlisted public WAV samples."""
    return httpx.AsyncClient(
        timeout=httpx.Timeout(SAMPLE_AUDIO_TIMEOUT_SECONDS, connect=5.0),
        trust_env=True,
        follow_redirects=False,
    )


async def fetch_sample_audio(url: str) -> bytes:
    """Download a trusted catalog URL with bounded buffering and WAV validation.

    Args:
        url: Allowlisted URL selected by the audio assets manager.

    Raises:
        SampleAudioDownloadError: The response is unsuccessful or invalid.
        SampleAudioDownloadTimeoutError: The download deadline expires.
    """
    try:
        async with asyncio.timeout(SAMPLE_AUDIO_TIMEOUT_SECONDS):
            async with create_sample_audio_client() as client:
                async with client.stream("GET", url) as upstream:
                    if upstream.status_code != 200:
                        raise SampleAudioDownloadError(
                            "Unable to download audio sample."
                        )
                    content_type = upstream.headers.get("content-type", "")
                    content_type = content_type.split(";", maxsplit=1)[0].lower()
                    if content_type not in {"audio/wav", "audio/x-wav"}:
                        raise SampleAudioDownloadError("Invalid audio sample response.")
                    content_length = upstream.headers.get("content-length")
                    if content_length is not None:
                        try:
                            length = int(content_length)
                        except ValueError as exc:
                            raise SampleAudioDownloadError(
                                "Invalid audio sample response."
                            ) from exc
                        if length < 0:
                            raise SampleAudioDownloadError(
                                "Invalid audio sample response."
                            )
                        if length > MAX_SAMPLE_AUDIO_BYTES:
                            raise SampleAudioDownloadError(
                                "Audio sample exceeds the size limit."
                            )
                    audio_bytes = bytearray()
                    async for chunk in upstream.aiter_bytes():
                        if len(audio_bytes) + len(chunk) > MAX_SAMPLE_AUDIO_BYTES:
                            raise SampleAudioDownloadError(
                                "Audio sample exceeds the size limit."
                            )
                        audio_bytes.extend(chunk)
    except (TimeoutError, httpx.TimeoutException) as exc:
        raise SampleAudioDownloadTimeoutError(
            "Audio sample download timed out."
        ) from exc
    except httpx.HTTPError as exc:
        raise SampleAudioDownloadError("Unable to download audio sample.") from exc

    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as audio:
            is_valid_wav = (
                audio.getnchannels() > 0
                and audio.getframerate() > 0
                and audio.getnframes() > 0
            )
    except (EOFError, OSError, wave.Error) as exc:
        raise SampleAudioDownloadError("Invalid audio sample response.") from exc
    if not is_valid_wav:
        raise SampleAudioDownloadError("Invalid audio sample response.")
    return bytes(audio_bytes)


async def call_service(
    url: str,
    *,
    files: dict[str, tuple[str, BinaryIO, str]] | None = None,
    data: dict[str, str] | None = None,
    json: dict[str, str] | None = None,
    max_bytes: int = MAX_RESPONSE_BYTES,
    rejected_detail: str = "The speech service rejected the input.",
    safe_rejected_details: frozenset[str] = frozenset(),
) -> tuple[httpx.Response, float]:
    """POST to a speech service with bounded buffering and sanitized failures.

    Args:
        url: Speech-service endpoint.
        files: Optional multipart uploads; streams remain owned by the caller.
        data: Optional form fields.
        json: Optional JSON request body.
        max_bytes: Maximum buffered successful response size.
        rejected_detail: Fallback message for HTTP 400, 413, 415, and 422 responses.
        safe_rejected_details: Exact upstream messages allowed to replace the
            fallback rejection message.

    Returns:
        Buffered HTTP 200 response and elapsed time in milliseconds, including
        connection setup and response reading.

    Raises:
        SpeechServiceError: The request fails, times out, is rejected, returns
            a non-200 status, or exceeds the response limit. Messages omit
            arbitrary upstream details.
    """
    started_at = perf_counter()
    try:
        async with (
            asyncio.timeout(TIMEOUT_SECONDS),
            create_client() as client,
            client.stream("POST", url, files=files, data=data, json=json) as upstream,
        ):
            if upstream.status_code in {400, 413, 415, 422}:
                safe_detail = (
                    await read_safe_error_detail(upstream, safe_rejected_details)
                    if safe_rejected_details
                    else None
                )
                raise SpeechServiceError(
                    InternalAudioJobErrorCode.INPUT_REJECTED,
                    safe_detail or rejected_detail,
                    upstream_status=upstream.status_code,
                )
            if upstream.status_code == 429:
                raise SpeechServiceError(
                    InternalAudioJobErrorCode.SERVICE_BUSY, upstream_status=429
                )
            if upstream.status_code in {408, 504}:
                raise SpeechServiceError(
                    InternalAudioJobErrorCode.TIMEOUT,
                    upstream_status=upstream.status_code,
                )
            if upstream.status_code != 200:
                logger.warning("Speech service returned HTTP %s", upstream.status_code)
                raise SpeechServiceError(
                    InternalAudioJobErrorCode.SERVICE_UNAVAILABLE,
                    upstream_status=upstream.status_code,
                )
            content = bytearray()
            async for chunk in upstream.aiter_bytes():
                if len(content) + len(chunk) > max_bytes:
                    raise SpeechServiceError(
                        InternalAudioJobErrorCode.SERVICE_UNAVAILABLE,
                        "The speech service response exceeded the size limit.",
                    )
                content.extend(chunk)
            result = httpx.Response(
                200, content=bytes(content), headers=upstream.headers
            )
            return result, (perf_counter() - started_at) * 1000
    except (httpx.TimeoutException, TimeoutError) as exc:
        raise SpeechServiceError(InternalAudioJobErrorCode.TIMEOUT) from exc
    except httpx.HTTPError as exc:
        raise SpeechServiceError(InternalAudioJobErrorCode.SERVICE_UNAVAILABLE) from exc


async def execute_transcription(
    file: BinaryIO,
    filename: str,
    content_type: str,
    language: str,
    device: str,
) -> tuple[str, float]:
    """Transcribe an audio stream using the selected language and device.

    Normalize upload metadata, limit the response to 128 KiB, and validate the
    JSON body with ``TranscriptionResponse``. The caller retains ownership of
    the stream, which is read from its current position.

    Returns:
        Recognized text and speech-service round-trip time in milliseconds.

    Raises:
        SpeechServiceError: Service communication fails or the transcription
            response does not satisfy the expected schema.
    """
    upstream, service_round_trip_ms = await call_service(
        f"{AUDIO_ANALYZER_URL.rstrip('/')}/v1/audio/transcriptions",
        files={
            "file": (
                normalize_upload_filename(filename),
                file,
                normalize_media_type(content_type),
            )
        },
        data={
            "language": language,
            "response_format": "json",
            "temperature": "0",
            "device": device,
        },
        max_bytes=128 * 1024,
        rejected_detail="The selected speech-to-text device is unavailable.",
        safe_rejected_details=SAFE_AUDIO_VALIDATION_DETAILS,
    )
    try:
        result = TranscriptionResponse.model_validate(upstream.json())
    except ValueError as exc:
        raise SpeechServiceError(
            InternalAudioJobErrorCode.SERVICE_UNAVAILABLE,
            "The speech service returned an invalid transcription.",
        ) from exc
    return result.text, service_round_trip_ms


async def execute_synthesis(
    text: str,
    voice: str,
    device: str,
) -> tuple[bytes, float]:
    """Synthesize WAV speech using the selected voice and inference device.

    Check the response media type, minimum length, and RIFF/WAVE markers before
    returning the payload. These checks do not fully decode or validate audio.

    Returns:
        WAV bytes and speech-service round-trip time in milliseconds.

    Raises:
        SpeechServiceError: Service communication fails or the response fails
            the expected WAV header checks.
    """
    upstream, service_round_trip_ms = await call_service(
        f"{TEXT_TO_SPEECH_URL.rstrip('/')}/v1/audio/speech",
        json={
            "input": text,
            "voice": voice,
            "response_format": "wav",
            "device": device,
        },
        rejected_detail="The selected text-to-speech device is unavailable.",
    )
    content = upstream.content
    if (
        upstream.headers.get("content-type", "").split(";")[0] != "audio/wav"
        or len(content) < 44
        or content[:4] != b"RIFF"
        or content[8:12] != b"WAVE"
    ):
        raise SpeechServiceError(
            InternalAudioJobErrorCode.SERVICE_UNAVAILABLE,
            "The speech service returned invalid audio.",
        )
    return content, service_round_trip_ms
