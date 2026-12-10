from contextlib import asynccontextmanager

from utils.logger_config import setup_logger
setup_logger()

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from api.custom_endpoints import router as custom_router
from api.error_responses import build_openai_error, openai_error_response
from api.openai_endpoints import router as openai_router
from api.streaming_endpoints import router as streaming_router
from pipeline import Pipeline
from utils.config_loader import config
from utils.ensure_model import ensure_model
from utils.preload_models import preload_models
import logging
import os
import shutil
import time


logger = logging.getLogger(__name__)
DEFAULT_WARMUP_TEXT = "warmup"


def _cors_allow_origins() -> list[str]:
    raw_value = __import__("os").getenv(
        "TEXT_TO_SPEECH_CORS_ALLOW_ORIGINS",
        "http://127.0.0.1,http://localhost",
    )
    origins = [origin.strip() for origin in raw_value.split(",") if origin.strip()]
    return origins or ["http://127.0.0.1", "http://localhost"]


def _clear_storage_on_startup() -> None:
    from utils.app_paths import STORAGE_ROOT
    if not getattr(getattr(config, "app", None), "clear_storage_on_startup", False):
        return
    if not os.path.isdir(STORAGE_ROOT):
        return
    count = 0
    for entry in os.listdir(STORAGE_ROOT):
        entry_path = os.path.join(STORAGE_ROOT, entry)
        if os.path.isdir(entry_path):
            shutil.rmtree(entry_path, ignore_errors=True)
            count += 1
    logger.info("Cleared %d session folder(s) from storage on startup", count)


def _warmup_sentences() -> list[str]:
    """Sentences synthesized at startup, from ``warmup.sentences`` in config.

    Falls back to the single legacy ``"warmup"`` input when the key is absent
    or empty so older config files keep working.
    """
    sentences = getattr(getattr(config, "warmup", None), "sentences", None)
    if isinstance(sentences, str):
        sentences = [sentences]
    cleaned = [str(s).strip() for s in (sentences or []) if str(s).strip()]
    return cleaned or [DEFAULT_WARMUP_TEXT]


def _run_startup_warmup() -> None:
    """Synthesize realistic sentences before the app starts serving traffic.

    GPU backends with dynamic input shapes (e.g. SpeechT5 on OpenVINO GPU)
    compile kernels per new input shape, so a single short word does not
    warm the paths that real replies take. Each sentence is timed so the
    remaining cold cost is visible in the logs. Failures are logged and never
    block startup.
    """
    tts_cfg = config.models.tts
    sentences = _warmup_sentences()
    pipeline = Pipeline(session_id="startup-warmup")
    total_start = time.perf_counter()
    failures = 0
    for index, text in enumerate(sentences, start=1):
        start = time.perf_counter()
        try:
            pipeline.synthesize(
                text=text,
                speaker=tts_cfg.default_speaker,
                language=tts_cfg.default_language,
                persist_output=False,
            )
        except Exception as e:
            failures += 1
            logger.warning("Warmup sentence %d/%d failed: %s", index, len(sentences), e)
            continue
        logger.info(
            "Warmup sentence %d/%d (%d chars) took %.1f s",
            index, len(sentences), len(text), time.perf_counter() - start,
        )
    elapsed = time.perf_counter() - total_start
    if failures == len(sentences):
        logger.warning("Warmup failed for all %d sentence(s)", len(sentences))
    else:
        logger.info(
            "Warmup completed: %d/%d sentence(s) on %s in %.1f s",
            len(sentences) - failures, len(sentences), tts_cfg.device, elapsed,
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    _clear_storage_on_startup()
    try:
        ensure_model()
        preload_models()
    except Exception as exc:
        logger.warning(
            "TTS model is unavailable. "
            "Startup will be retried by the container runtime: %s",
            exc,
        )
        raise

    _run_startup_warmup()

    yield


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_allow_origins(),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["x-session-id"],
)

app.include_router(openai_router)
app.include_router(streaming_router)
app.include_router(custom_router)


@app.exception_handler(RequestValidationError)
async def handle_request_validation_error(request: Request, exc: RequestValidationError):
    first_error = exc.errors()[0] if exc.errors() else {}
    loc = first_error.get("loc", ())
    param = None
    if len(loc) >= 2 and loc[0] == "body":
        param = str(loc[1])
    message = first_error.get("msg", "Request validation failed")
    return openai_error_response(
        422,
        message,
        param=param,
        code="invalid_request",
    )


@app.exception_handler(HTTPException)
async def handle_http_exception(request: Request, exc: HTTPException):
    detail = exc.detail
    if isinstance(detail, dict) and "error" in detail:
        return JSONResponse(status_code=exc.status_code, content=detail)
    if isinstance(detail, str):
        message = detail
    else:
        message = "Request failed"
    return openai_error_response(
        exc.status_code,
        message,
        code="invalid_request" if exc.status_code < 500 else "internal_error",
    )


@app.exception_handler(Exception)
async def handle_unexpected_exception(request: Request, exc: Exception):
    logger.exception("Unhandled application failure")
    return JSONResponse(
        status_code=500,
        content=build_openai_error(
            "Speech synthesis failed",
            error_type="server_error",
            code="internal_error",
        ),
    )

if __name__ == "__main__":
    import uvicorn
    logger.info("App started, Starting Server...")
    host = __import__("os").getenv("TEXT_TO_SPEECH_SERVER_HOST", "127.0.0.1")
    port = int(__import__("os").getenv("TEXT_TO_SPEECH_SERVER_PORT", "8011"))
    uvicorn.run("main:app", host=host, port=port, reload=False)
