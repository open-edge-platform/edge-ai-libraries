import asyncio
import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response

from pipeline import Pipeline
from utils import metrics
from utils.latency_store import tts_latency


router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/health")
def health():
    return JSONResponse(content={"status": "ok"}, status_code=200)


@router.get("/v1/model-info")
def tts_model_info():
    pipeline = Pipeline(session_id="metadata")
    return JSONResponse(content=pipeline.get_model_info(), status_code=200)


@router.get("/v1/performance")
def tts_performance():
    return JSONResponse(content={"latency": tts_latency.stats()})


@router.get("/v1/audio/voices")
def list_supported_voices():
    pipeline = Pipeline(session_id="metadata")
    return JSONResponse(content=pipeline.get_model_info(), status_code=200)


@router.get("/metrics")
async def prometheus_metrics():
    """Prometheus text exposition of the speech request metrics."""
    try:
        # Not on Starlette's worker pool: synthesis requests waiting for the
        # inference lock can fill it, and scrapes must still be answered.
        payload, content_type = await asyncio.to_thread(metrics.render)
    except Exception as exc:
        logger.warning("TTS metrics scrape failed: %s", exc)
        return Response(status_code=503)
    return Response(content=payload, headers={"Content-Type": content_type})
