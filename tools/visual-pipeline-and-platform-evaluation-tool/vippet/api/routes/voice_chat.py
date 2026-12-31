# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import asyncio
import logging

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response

from api import api_schemas as schemas
from ovms_chat import (
    ChatModel,
    ChatModelNotFoundError,
    ChatServableNotLoadedError,
    ChatServableStatus,
    OvmsUnavailableError,
    VoiceNotAvailableError,
    configure_voice_servables,
    get_servable_status,
    list_tts_voices,
    list_voice_models,
    synthesize_speech,
    transcribe,
    voice_servable_name,
)

router = APIRouter()
logger = logging.getLogger("api.routes.voice_chat")

MAX_RECORDING_BYTES = 25 * 1024 * 1024


def _model_response(
    model: ChatModel, voices: list[str] | None = None
) -> schemas.VoiceChatModelResponse:
    return schemas.VoiceChatModelResponse(
        id=model.id,
        name=model.name,
        precision=model.precision,
        source=model.source,
        voices=voices or [],
    )


def _status_response(status: ChatServableStatus) -> schemas.ChatServableStatusResponse:
    return schemas.ChatServableStatusResponse(
        model_id=status.model_id,
        device=status.device,
        servable=status.servable,
        state=schemas.ChatServableState(status.state),
        error=status.error,
    )


async def _servables_status(
    stt_model_id: str, tts_model_id: str, device: schemas.ChatDevice
) -> schemas.VoiceChatServablesStatusResponse:
    stt, tts = await asyncio.gather(
        get_servable_status(
            stt_model_id,
            device,
            voice_servable_name("speech_to_text", stt_model_id, device),
        ),
        get_servable_status(
            tts_model_id,
            device,
            voice_servable_name("text_to_speech", tts_model_id, device),
        ),
    )
    return schemas.VoiceChatServablesStatusResponse(
        speech_to_text=_status_response(stt), text_to_speech=_status_response(tts)
    )


def _list_models() -> schemas.VoiceChatModelsResponse:
    return schemas.VoiceChatModelsResponse(
        speech_to_text=[
            _model_response(model) for model in list_voice_models("speech_to_text")
        ],
        text_to_speech=[
            _model_response(model, list_tts_voices(model.id))
            for model in list_voice_models("text_to_speech")
        ],
    )


@router.get("/models", response_model=schemas.VoiceChatModelsResponse)
async def list_voice_chat_models() -> schemas.VoiceChatModelsResponse:
    """
    # List Voice Models

    ## Operation
    Scan the models directory for OpenVINO models that OpenVINO Model Server
    can serve through its audio endpoints: Whisper speech-to-text models and
    Kokoro or SpeechT5 text-to-speech models, including models pulled by the
    Model Download service.

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 200 | Speech-to-text and text-to-speech models, possibly empty |
    """
    return await asyncio.to_thread(_list_models)


@router.post(
    "/servables",
    response_model=schemas.VoiceChatServablesStatusResponse,
    status_code=202,
)
async def load_voice_chat_models(
    body: schemas.VoiceChatServablesRequest,
) -> schemas.VoiceChatServablesStatusResponse:
    """
    # Load Voice Models

    ## Operation
    Serve the speech-to-text and text-to-speech models on the device in
    OpenVINO Model Server, next to the chat LLM. Poll `GET /voice-chat/servables`
    until both are `AVAILABLE`.

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 202 | Servables configured; current status returned |
    | 404 | Model not found |
    | 500 | OVMS configuration could not be written |
    """
    try:
        await asyncio.to_thread(
            configure_voice_servables, body.stt_model_id, body.tts_model_id, body.device
        )
    except ChatModelNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except OSError as exc:
        logger.exception("Unable to write OVMS configuration")
        raise HTTPException(500, "Unable to write OVMS configuration.") from exc
    return await _servables_status(body.stt_model_id, body.tts_model_id, body.device)


@router.get("/servables", response_model=schemas.VoiceChatServablesStatusResponse)
async def get_voice_chat_models_status(
    stt_model_id: str = Query(min_length=1, max_length=1024),
    tts_model_id: str = Query(min_length=1, max_length=1024),
    device: schemas.ChatDevice = Query(),
) -> schemas.VoiceChatServablesStatusResponse:
    """
    # Get Voice Models Status

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 200 | Speech-to-text and text-to-speech servable status |
    """
    return await _servables_status(stt_model_id, tts_model_id, device)


@router.post("/transcriptions", response_model=schemas.VoiceChatTranscriptionResponse)
async def create_voice_chat_transcription(
    file: UploadFile = File(description="WAV recording"),
    model_id: str = Form(min_length=1, max_length=1024),
    device: schemas.ChatDevice = Form(),
    language: str | None = Form(default=None, pattern=r"^[a-z]{2}$"),
) -> schemas.VoiceChatTranscriptionResponse:
    """
    # Transcribe a Recording

    ## Operation
    Transcribe a WAV recording with the speech-to-text servable loaded on
    `device`. OVMS accepts WAV and MP3 only, so browsers must encode the
    microphone capture as WAV.

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 200 | Recognized text |
    | 404 | Model not found |
    | 409 | Model not loaded on the device |
    | 413 | Recording larger than the upload limit |
    | 415 | Not a WAV file |
    | 502 | OVMS is not reachable or failed |
    """
    audio = await file.read(MAX_RECORDING_BYTES + 1)
    if len(audio) > MAX_RECORDING_BYTES:
        raise HTTPException(
            413,
            f"Recordings are limited to {MAX_RECORDING_BYTES // (1024 * 1024)} MiB.",
        )
    if len(audio) < 44 or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise HTTPException(415, "The recording is not a WAV file.")
    try:
        text = await transcribe(model_id, device, audio, language)
    except ChatModelNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ChatServableNotLoadedError as exc:
        raise HTTPException(409, str(exc)) from exc
    except OvmsUnavailableError as exc:
        raise HTTPException(502, str(exc)) from exc
    return schemas.VoiceChatTranscriptionResponse(text=text[:16000])


@router.post(
    "/speech",
    response_class=Response,
    responses={200: {"content": {"audio/wav": {}}}},
)
async def create_voice_chat_speech(body: schemas.VoiceChatSpeechRequest) -> Response:
    """
    # Synthesize Speech

    ## Operation
    Synthesize the text with the text-to-speech servable loaded on `device`
    and return a WAV file. OVMS does not stream speech, so send the reply
    sentence by sentence to start playback early.

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 200 | `audio/wav` file |
    | 404 | Model not found |
    | 409 | Model not loaded on the device |
    | 422 | Voice not bundled with the model |
    | 502 | OVMS is not reachable or failed |
    """
    try:
        audio = await synthesize_speech(
            body.model_id, body.device, body.input, body.voice
        )
    except ChatModelNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ChatServableNotLoadedError as exc:
        raise HTTPException(409, str(exc)) from exc
    except VoiceNotAvailableError as exc:
        raise HTTPException(422, str(exc)) from exc
    except OvmsUnavailableError as exc:
        raise HTTPException(502, str(exc)) from exc
    return Response(
        audio,
        media_type="audio/wav",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )
