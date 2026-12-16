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
from components.tts.errors import SpeechInputError
from dto.speech_dto import SpeechRequest
from pipeline import Pipeline
from utils.config_loader import config
from utils.device_validation import resolve_tts_device
from utils.metrics import SpeechRequestMetrics, audio_duration_seconds, queue_wait_from
from utils.session_manager import generate_session_id


router = APIRouter()
logger = logging.getLogger(__name__)


_SSE_DONE = "data: [DONE]\n\n"


class _ClosingStreamingResponse(StreamingResponse):
    def __init__(self, content, *, on_close, on_done=None, **kwargs):
        self._events = content
        self._on_close = on_close
        self._on_done = on_done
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
        done_body = _SSE_DONE.encode(self.charset)

        async def send_and_confirm(message):
            await send(message)
            # Success is final once [DONE] has been written, not when the
            # generator is next resumed: a disconnect in between closes it.
            if self._on_done is not None and message.get("type") == "http.response.body" \
                    and message.get("body") == done_body:
                self._on_done()

        try:
            await super().__call__(scope, receive, send_and_confirm)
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

    completed = {}

    def confirm_done():
        # Called by the response once [DONE] is sent; set only for a stream
        # that delivered audio.
        if "totals" in completed:
            request_metrics.ok(*completed["totals"])

    def event_stream():
        # Metrics live inside the generator so a response that is never
        # iterated cannot leak the in-flight gauge. Success is recorded by
        # confirm_done() after [DONE] is sent; errors are recorded before
        # their error event.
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
            if emitted:
                completed["totals"] = (audio_duration_s, queue_wait_s)
            yield _SSE_DONE
        except ValueError as exc:
            # An adapter input check before any audio is the same rejection
            # /v1/audio/speech answers with HTTP 400, so it is not counted.
            # Any other ValueError, or one after audio was sent, is a failure.
            if emitted == 0 and isinstance(exc, SpeechInputError):
                request_metrics.reject()
            else:
                logger.exception("Streaming speech synthesis failed with a ValueError")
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
        on_done=confirm_done,
        media_type="text/event-stream",
        headers={
            "X-Session-ID": session_id,
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
