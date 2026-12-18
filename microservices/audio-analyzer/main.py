from utils.logger_config import setup_logger
setup_logger()

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest
from api.custom_endpoints import router as custom_router, vss_router
from api.error_responses import build_openai_error, openai_error_response
from api.openai_endpoints import router as openai_router
from api.operation_metrics import OperationMetricsMiddleware
from api.realtime_endpoints import router as realtime_router
from utils.config_loader import config
from utils.ensure_model import ensure_model
from utils.model_download_client import provision_at_startup
from utils.openvino_runtime_validation import validate_runtime_configuration
from utils.preload_models import preload_models
import utils.metrics  # noqa: F401 - registers the transcription metrics
import asyncio
import logging
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from fastapi.middleware.cors import CORSMiddleware


logger = logging.getLogger(__name__)

# Path prefix expected by VSS's pipeline-manager (see api/custom_endpoints.py).
VSS_API_PREFIX = "/api/v1"

app = FastAPI()

app.add_middleware(OperationMetricsMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # For Testing ["*"]
    allow_credentials=True,          # cookies/auth allowed
    allow_methods=["*"],             # allow all HTTP methods
    allow_headers=["*"],             # allow all headers
    expose_headers=["x-session-id"]  # expose custom headers if needed
)

def _clear_storage_on_startup() -> None:
    from utils.config_loader import config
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
    logger.warning(
        "clear_storage_on_startup is enabled — cleared %d session folder(s) from storage "
        "on startup", count
    )


@app.on_event("startup")
async def startup_event():
    _clear_storage_on_startup()
    try:
        validate_runtime_configuration(config)
    except RuntimeError as exc:
        # Runtime validation failed (device not present, missing driver, or
        # missing compiler library for ASR/diarization/sentiment). Log a
        # prominent warning and continue — the service starts healthy and
        # falls back gracefully at request time if inference is attempted on
        # the unavailable device. A hard crash here was causing the entire
        # container to enter an unhealthy/bootloop state whenever any
        # OpenVINO device-related config option was set on an incompatible
        # host.
        logger.warning(
            "Runtime configuration validation failed — service will start but "
            "some inference paths may not be available: %s", exc
        )
    try:
        # Snapshots come from a shared Model Download service when configured
        # and reachable, otherwise Audio Analyzer downloads them itself (unless
        # AUDIO_ANALYZER_MODEL_DIRECT_DOWNLOAD=false requires pre-provisioning).
        await provision_at_startup()
        ensure_model()
        preload_models()
    except Exception as exc:
        logger.warning(
            "ASR model is unavailable. "
            "Startup will be retried by the container runtime: %s",
            exc,
        )
        raise


_METRICS_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="metrics-scrape")


@app.get("/metrics", include_in_schema=False)
async def prometheus_metrics():
    """Expose upload and whole-service metrics without counting the scrape."""
    try:
        # On a dedicated thread: Starlette's worker pool (uploads waiting for
        # the ASR lock) and the default executor (MinIO downloads) can both be
        # saturated by the workload the scrape monitors.
        payload = await asyncio.get_running_loop().run_in_executor(_METRICS_EXECUTOR, generate_latest, REGISTRY)
    except Exception as exc:  # noqa: BLE001 - a broken collector must not affect service operations
        logger.warning("Prometheus exposition unavailable: %s", exc)
        return Response(status_code=503)
    return Response(content=payload, media_type=CONTENT_TYPE_LATEST)


app.include_router(openai_router)
app.include_router(realtime_router)
app.include_router(custom_router)

# VSS's pipeline-manager calls /api/v1/models and /api/v1/transcriptions (it
# joins AUDIO_HOST + 'api/v1' + endpoint), matching the previous Edge AI
# Libraries release which mounted its router with prefix="/api/v1". The same
# routes stay available unprefixed for backwards compatibility with existing
# local usage and documentation.
app.include_router(vss_router)
app.include_router(vss_router, prefix=VSS_API_PREFIX)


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
    message = detail if isinstance(detail, str) else "Request failed"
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
            "Audio transcription failed",
            error_type="server_error",
            code="internal_error",
        ),
    )

if __name__ == "__main__":
    import uvicorn
    logger.info("App started, Starting Server...")
    host = os.environ.get("AUDIO_ANALYZER_SERVER_HOST", "127.0.0.1")
    port = int(os.environ.get("AUDIO_ANALYZER_SERVER_PORT", "8010"))
    uvicorn.run("main:app", host=host, port=port, reload=False)
