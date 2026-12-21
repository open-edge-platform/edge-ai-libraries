# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import asyncio
import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse

from audio_assets import AudioAssetsManager
from audio_service_client import execute_synthesis, execute_transcription
from api.dependencies.audio_jobs import (
    configure_audio_pipeline_job_manager_factory,
    shutdown_audio_pipeline_job_manager,
)
from api.middleware import InitializationMiddleware
from api.routes import health
from app_version import VIPPET_VERSION
from cpu_topology import get_cpu_topology
from database import close_db, init_db
from dlsps2_optimizer import cancel_leftover_optimizations
from dlsps2_runner import stop_leftover_instances
from images import ImagesManager
from internal_types import InternalAppStatus
from managers.app_state_manager import AppStateManager
from managers.audio_pipeline_job_manager import AudioPipelineJobManager
from managers.audio_pipeline_manager import AudioPipelineManager
from managers.model_manager import ModelManager
from managers.pipeline_manager import PipelineManager
from managers.pipeline_template_manager import PipelineTemplateManager
from models import SupportedModelsManager
from ovms_chat import ensure_ovms_config
from pipeline_events import remove_event_folders
from videos import VideosManager

BASE_DIR = Path(__file__).resolve().parent

# Configure logging
handler = logging.StreamHandler()
handler.setFormatter(
    logging.Formatter(
        fmt="%(asctime)s %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
    )
)

for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
    logger = logging.getLogger(logger_name)
    logger.setLevel(os.environ.get("WEB_SERVER_LOG_LEVEL", "WARNING").upper())
    logger.handlers.clear()
    logger.handlers = [handler]
    logger.propagate = False

logger = logging.getLogger()
logger.setLevel(os.environ.get("APP_LOG_LEVEL", "INFO").upper())
logger.handlers = [handler]

# Silence noisy third-party HTTP client loggers that emit one INFO line
# per outbound request (e.g. polling model-download job status during
# downloads). Keep them at WARNING so genuine errors still surface.
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(
        os.environ.get("HTTPX_LOG_LEVEL", "WARNING").upper()
    )


def _release_pipeline_execution() -> None:
    """Stop leftover DLSPS 2.0 instances and optimizer jobs, delete live-event folders.

    Runs when vippet starts and when it stops, so a vippet process that ended
    mid-run leaves no pipeline holding devices and no event files behind.
    """
    stop_leftover_instances()
    cancel_leftover_optimizations()
    remove_event_folders()


def _create_audio_pipeline_job_manager() -> AudioPipelineJobManager:
    """Build the audio job manager with its catalog, assets, and speech clients.

    Registered during Voice initialization as a factory so the dependency layer
    creates the shared manager lazily, without router-import side effects.
    """
    manager = AudioPipelineJobManager()
    manager.configure(execute_transcription, execute_synthesis)
    return manager


def _initialize_in_background(app: FastAPI) -> None:
    """
    Initialize application resources in background thread.

    This function runs in a separate thread so the server can start
    responding to health checks immediately while initialization proceeds.
    """
    app_state_manager = AppStateManager()
    app.state.voice_available = False

    try:
        app_state_manager.set_status(
            InternalAppStatus.INITIALIZING, "Loading video metadata..."
        )

        # Read the CPU core types once so they are logged at startup and
        # cached for GET /devices.
        get_cpu_topology()

        # Before the TS conversion below starts pipelines on DLSPS 2.0.
        _release_pipeline_execution()

        # Initialize VideosManager - scans local files, extracts metadata,
        # and converts to TS format
        VideosManager()

        try:
            AudioAssetsManager()
            AudioPipelineManager()
            configure_audio_pipeline_job_manager_factory(
                _create_audio_pipeline_job_manager
            )
        except Exception:
            logger.exception("Voice initialization failed; Voice is disabled")
        else:
            app.state.voice_available = True

        try:
            ensure_ovms_config()
        except OSError:
            logger.exception(
                "Unable to create the OVMS configuration; Chatbot is disabled"
            )

        # Initialize ImagesManager - ensures the uploaded image-set
        # root directory exists with the right permissions before any
        # request hits POST /images/upload.
        ImagesManager()

        # Initialize PipelineManager - loads predefined pipelines
        PipelineManager()

        # Initialize PipelineTemplateManager - loads pipeline templates
        PipelineTemplateManager()

        # Initialize ModelManager - the model-catalog cache itself was
        # already warmed in the lifespan (before PipelineManager loaded
        # predefined pipelines); this just sets up job bookkeeping.
        ModelManager()

        # Register remaining routers after VideosManager, PipelineManager, and PipelineTemplateManager are initialized
        register_routers(app)

        app_state_manager.set_status(InternalAppStatus.READY)
        logger.info("Application initialization complete")

    except Exception as e:
        logger.error(f"Failed to initialize application: {e}")
        app_state_manager.set_status(
            InternalAppStatus.SHUTDOWN, f"Initialization failed: {e}"
        )


def register_routers(app: FastAPI) -> None:
    """
    Register all API routers (except health which is registered early).

    This function is called after VideosManager initialization to avoid
    importing modules that depend on VideosManager before it's initialized.
    """
    # Import routers here to avoid early initialization of VideosManager
    from api.routes import (
        benchmarks,
        chat,
        convert,
        devices,
        images,
        jobs,
        models,
        pipeline_templates,
        pipelines,
        rag,
        tests,
        timeseries,
        videos,
        cameras,
        voice,
        voice_chat,
    )

    # Include routers from different modules
    app.include_router(benchmarks.router, prefix="/benchmarks", tags=["benchmarks"])
    app.include_router(chat.router, prefix="/chat", tags=["chat"])
    app.include_router(rag.router, prefix="/rag", tags=["rag"])
    app.include_router(voice_chat.router, prefix="/voice-chat", tags=["voice-chat"])
    app.include_router(convert.router, prefix="/convert", tags=["convert"])
    app.include_router(devices.router, prefix="/devices", tags=["devices"])
    app.include_router(jobs.router, prefix="/jobs", tags=["jobs"])
    app.include_router(models.router, prefix="/models", tags=["models"])
    app.include_router(
        pipeline_templates.router,
        prefix="/pipeline-templates",
        tags=["pipeline-templates"],
    )
    app.include_router(pipelines.router, prefix="/pipelines", tags=["pipelines"])
    app.include_router(tests.router, prefix="/tests", tags=["tests"])
    app.include_router(timeseries.router, prefix="/timeseries", tags=["timeseries"])
    app.include_router(videos.router, prefix="/videos", tags=["videos"])
    app.include_router(images.router, prefix="/images", tags=["images"])
    app.include_router(cameras.router, prefix="/cameras", tags=["cameras"])
    app.include_router(voice.router, prefix="/voice", tags=["voice"])


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    FastAPI lifespan context manager for startup and shutdown.

    Starts initialization in background thread so server can respond
    to health checks immediately.
    """
    logger.info("Application starting...")
    app_state_manager = AppStateManager()
    app_state_manager.set_status(InternalAppStatus.STARTING)

    # Initialize database before serving requests that depend on sessions.
    await init_db()

    # Warm the model-catalog cache before PipelineManager loads predefined
    # pipelines in the background thread below: pipeline ingestion resolves
    # each node's model file path to a display name via
    # SupportedModelsManager, so the cache must already reflect the DB.
    await SupportedModelsManager().reload_async()

    # Start initialization in background thread
    init_thread = threading.Thread(
        target=_initialize_in_background,
        args=(app,),
        name="initialization-thread",
        daemon=True,
    )
    init_thread.start()

    yield

    # Shutdown
    logger.info("Application shutting down...")
    await shutdown_audio_pipeline_job_manager()
    await asyncio.to_thread(_release_pipeline_execution)
    await close_db()
    app_state_manager.set_status(InternalAppStatus.SHUTDOWN)


# Initialize FastAPI app with lifespan
app = FastAPI(
    title="Visual Pipeline and Platform Evaluation Tool API",
    description="API for Visual Pipeline and Platform Evaluation Tool",
    version=VIPPET_VERSION,
    root_path="/api/v1",
    # without explicitly setting servers to the same value as root_path,
    # generating openapi schema would omit whole servers section in vippet.json
    servers=[
        {"url": "/api/v1"},
    ],
    lifespan=lifespan,
    docs_url=None,  # disable default /docs endpoint
    redoc_url=None,  # disable default /redoc endpoint
)

# Mount static files directory with absolute path
static_dir = BASE_DIR / "static"
logger.debug(f"Mounting static files from: {static_dir}")
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


# Custom Swagger UI endpoint with custom CSS
@app.get("/docs", include_in_schema=False)
async def custom_swagger_ui_html():
    return HTMLResponse("""
    <!DOCTYPE html>
    <html>
    <head>
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <link type="text/css" rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui.css">
        <link type="text/css" rel="stylesheet" href="/static/css/swagger-custom.css">
        <link rel="shortcut icon" href="https://fastapi.tiangolo.com/img/favicon.png">
        <title>Visual Pipeline and Platform Evaluation Tool API - Swagger UI</title>
    </head>
    <body>
        <div id="swagger-ui">
        </div>
        <script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
        <script>
        const ui = SwaggerUIBundle({
            url: '/api/v1/openapi.json',
            "dom_id": "#swagger-ui",
            "layout": "BaseLayout",
            "deepLinking": true,
            "showExtensions": true,
            "showCommonExtensions": true,
            presets: [
                SwaggerUIBundle.presets.apis,
                SwaggerUIBundle.SwaggerUIStandalonePreset
            ],
        })
        </script>
    </body>
    </html>
    """)


# Custom ReDoc endpoint
@app.get("/redoc", include_in_schema=False)
async def redoc_html():
    return HTMLResponse("""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Visual Pipeline and Platform Evaluation Tool API - ReDoc</title>
        <meta charset="utf-8"/>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <link href="https://fonts.googleapis.com/css?family=Montserrat:300,400,700|Roboto:300,400,700" rel="stylesheet">
        <style>
            body { margin: 0; padding: 0; }
        </style>
    </head>
    <body>
        <redoc spec-url='/api/v1/openapi.json'></redoc>
        <script src="https://cdn.jsdelivr.net/npm/redoc@2.0.0/bundles/redoc.standalone.js"></script>
    </body>
    </html>
    """)


# Add middleware to block requests during initialization
app.add_middleware(InitializationMiddleware)

# Register health router immediately (before initialization) so health checks work while app is initializing
app.include_router(health.router, tags=["health"])
