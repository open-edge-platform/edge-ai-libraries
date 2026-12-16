import base64
import logging
from io import BytesIO

import soundfile as sf
from fastapi import APIRouter, status
from fastapi.responses import JSONResponse, Response

from api.error_responses import openai_error_response
from components.tts.errors import SpeechInputError
from dto.speech_dto import SpeechRequest
from pipeline import Pipeline
from utils.config_loader import config
from utils.device_validation import resolve_tts_device
from utils.metrics import SpeechRequestMetrics, audio_duration_seconds, queue_wait_from
from utils.session_manager import generate_session_id


router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/v1/audio/speech")
def generate_speech(request: SpeechRequest):
    # request.model is accepted for OpenAI API compatibility but the loaded model
    # is always the one defined in config; it cannot be switched via the request.
    # Metrics cover the whole request, including WAV/base64 encoding; failures
    # that escape to the app's 500 handler are counted as errors.
    request_metrics = SpeechRequestMetrics(mode="json" if request.response_format == "json" else "wav")
    try:
        return _generate_speech(request, request_metrics)
    except Exception:
        request_metrics.error()
        raise
    finally:
        request_metrics.close()


def _generate_speech(request: SpeechRequest, request_metrics: SpeechRequestMetrics):
    validated = False
    try:
        request.validate_for_service()
        device = resolve_tts_device(
            config.models.tts.runtime,
            config.models.tts.name,
            request.device or config.models.tts.device,
        )
        validated = True
        request_metrics.set_device(device)
        request_metrics.begin()
        pipeline = Pipeline(session_id=generate_session_id(), device=device)
        with request_metrics.track_native():
            result = pipeline.synthesize(
                text=request.input,
                language=request.language,
                speaker=request.voice,
                instructions=request.instructions,
            )
    except ValueError as exc:
        # Still answered with HTTP 400. Request validation and adapter input
        # checks (SpeechInputError) are caller rejections and are not counted;
        # any other ValueError from synthesis is a backend failure.
        if validated and not isinstance(exc, SpeechInputError):
            logger.exception("Speech synthesis failed with a backend ValueError")
            request_metrics.error()
        else:
            # Logged as a warning (not .exception): an expected client-input
            # rejection, but the message tells "bad request" apart from "our
            # validation is wrong" after the fact.
            logger.warning("Speech synthesis rejected input: %s", exc)
            request_metrics.reject()
        return openai_error_response(400, str(exc), code="invalid_request")
    except RuntimeError as exc:
        logger.exception("Speech synthesis runtime failure")
        request_metrics.error()
        return openai_error_response(
            503,
            "Speech synthesis is temporarily unavailable",
            error_type="server_error",
            code="service_unavailable",
        )
    except Exception as exc:
        logger.exception("Unexpected speech synthesis failure")
        request_metrics.error()
        return openai_error_response(
            500,
            "Speech synthesis failed",
            error_type="server_error",
            code="internal_error",
        )

    with request_metrics.encoding():
        response = _encode_speech(request, result)

    audio_s = audio_duration_seconds(result["audio"], result["sampling_rate"])
    request_metrics.ok(audio_s, queue_wait_from(result))
    return response


def _encode_speech(request, result):
    audio_bytes = BytesIO()
    sf.write(audio_bytes, result["audio"], result["sampling_rate"], format="WAV")
    payload = audio_bytes.getvalue()
    if request.response_format == "json":
        return JSONResponse(
            content={
                "session_id": result["session_id"],
                "model": result["model"],
                "variant": result["variant"],
                "voice": result["speaker"],
                "language": result["language"],
                "duration": result["duration"],
                "sampling_rate": result["sampling_rate"],
                "audio_base64": base64.b64encode(payload).decode("ascii"),
            },
            status_code=status.HTTP_200_OK,
        )
    return Response(
        content=payload,
        media_type="audio/wav",
        headers={
            "X-Session-ID": result["session_id"],
            "Content-Disposition": 'inline; filename="speech.wav"',
        },
    )
