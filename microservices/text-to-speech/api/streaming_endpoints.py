"""Server-Sent Events endpoint for phrase-level streaming synthesis.

Each event is a JSON object carrying one WAV-encoded phrase, letting a client
start playback after the first phrase instead of waiting for the whole reply.
Backends without incremental decoding emit a single event.
"""
import base64
import json
import logging
import threading
from io import BytesIO

import anyio
import soundfile as sf
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from api.error_responses import openai_error_response
from dto.speech_dto import SpeechRequest
from pipeline import Pipeline
from utils.config_loader import config
from utils.device_validation import resolve_tts_device
from utils.metrics import SpeechRequestMetrics, audio_duration_seconds, queue_wait_from
from utils.session_manager import generate_session_id


router = APIRouter()
logger = logging.getLogger(__name__)


class _ClosingStreamingResponse(StreamingResponse):
    def __init__(self, content, *, on_close, **kwargs):
        self._events = content
        self._on_close = on_close
        self._iteration_lock = threading.Lock()
        super().__init__(self._iterate(), **kwargs)

    def _iterate(self):
        while True:
            with self._iteration_lock:
                try:
                    event = next(self._events)
                except StopIteration:
                    return
            yield event

    def _close_events(self):
        with self._iteration_lock:
            self._events.close()

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Starlette's threadpool iterator does not close its sync source
            # on disconnect. Wait for synthesis to finish before closing it.
            with anyio.CancelScope(shield=True):
                try:
                    await run_in_threadpool(self._close_events)
                finally:
                    self._on_close()


def _wav_bytes(audio, sampling_rate: int) -> bytes:
    buffer = BytesIO()
    sf.write(buffer, audio, sampling_rate, format="WAV")
    return buffer.getvalue()


@router.post("/v1/audio/speech/stream")
def stream_speech(request: SpeechRequest):
    request_metrics = SpeechRequestMetrics(mode="sse")
    try:
        request.validate_for_service()
        device = resolve_tts_device(
            config.models.tts.runtime,
            config.models.tts.name,
            request.device or config.models.tts.device,
        )
    except ValueError as exc:
        request_metrics.reject()
        return openai_error_response(400, str(exc), code="invalid_request")
    except Exception:
        # Escapes to the app's 500 handler, as before; counted as an error.
        request_metrics.error()
        raise
    request_metrics.set_device(device)

    session_id = generate_session_id()

    def event_stream():
        # Metrics live inside the generator so a response that is never
        # iterated cannot leak the in-flight gauge. Success is recorded only
        # after [DONE] is sent; errors are recorded before their error event.
        request_metrics.begin()
        emitted = 0
        try:
            pipeline = Pipeline(session_id=session_id, device=device)
            audio_duration_s = 0.0
            queue_wait_s = None
            for chunk in request_metrics.native_chunks(
                pipeline.synthesize_stream,
                text=request.input,
                language=request.language,
                speaker=request.voice,
                instructions=request.instructions,
            ):
                try:
                    with request_metrics.encoding():
                        payload = {
                            "index": chunk["index"],
                            "session_id": session_id,
                            "sampling_rate": chunk["sampling_rate"],
                            "duration": chunk["duration"],
                            "voice": chunk["speaker"],
                            "language": chunk["language"],
                            "audio_base64": base64.b64encode(_wav_bytes(chunk["audio"], chunk["sampling_rate"])).decode("ascii"),
                        }
                        event = f"data: {json.dumps(payload)}\n\n"
                except ValueError as exc:
                    raise RuntimeError("Could not encode synthesized audio") from exc
                chunk_audio_s = audio_duration_seconds(chunk["audio"], chunk["sampling_rate"])
                audio_duration_s += chunk_audio_s
                chunk_wait = queue_wait_from(chunk)
                if chunk_wait is not None:
                    queue_wait_s = (queue_wait_s or 0.0) + chunk_wait
                request_metrics.audio_ready()
                emitted += 1
                yield event
            if emitted == 0:
                # Nothing to speak: a caller-input rejection, not counted.
                request_metrics.reject()
                yield f"data: {json.dumps({'error': 'Input text contains no pronounceable characters'})}\n\n"
            yield "data: [DONE]\n\n"
            if emitted:
                request_metrics.ok(audio_duration_s, queue_wait_s)
        except ValueError as exc:
            # Before any audio: the same input rejection /v1/audio/speech
            # answers with HTTP 400, so it is not counted. After audio has
            # been sent it is a failed stream.
            if emitted == 0:
                request_metrics.reject()
            else:
                request_metrics.error()
            yield f"data: {json.dumps({'error': str(exc)})}\n\n"
        except Exception:
            logger.exception("Streaming speech synthesis failed")
            request_metrics.error()
            yield f"data: {json.dumps({'error': 'Speech synthesis failed'})}\n\n"
        finally:
            request_metrics.close()

    return _ClosingStreamingResponse(
        event_stream(),
        on_close=request_metrics.cancelled,
        media_type="text/event-stream",
        headers={
            "X-Session-ID": session_id,
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
