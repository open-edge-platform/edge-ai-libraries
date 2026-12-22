# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json
import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Path, Request

from api.schema import (
    PipelineDefinitionResponse,
    PipelineStatusResponse,
    PipelineSummaryResponse,
    StartNamedPipelineRequest,
    StartPipelineRequest,
    StartPipelineResponse,
    StopPipelineResponse,
)
from config.compat import apply_destination, apply_source
from config.converter import build_pipeline_string, check_no_placeholders
from config.models import LegacyConfig
from config.path_validator import (
    restrict_file_destination_permissions,
    validate_source_destination,
)
from core.audit import get_audit_logger
from core.pipeline_manager import PipelineManager

logger = logging.getLogger(__name__)

_NAME_VERSION_PATTERN = r"^[a-zA-Z0-9_.-]{1,128}$"
# instance_id is str(uuid.uuid4()) (core/pipeline_manager.py) - standard dashed hex UUID
_INSTANCE_ID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
audit_logger = get_audit_logger()

router = APIRouter(prefix="/pipelines", tags=["pipelines"])

_pipeline_manager: Optional[PipelineManager] = None
_legacy_config: Optional[LegacyConfig] = None


def set_pipeline_manager(manager: PipelineManager) -> None:
    global _pipeline_manager
    _pipeline_manager = manager


def set_legacy_config(config: LegacyConfig) -> None:
    global _legacy_config
    _legacy_config = config


def _get_manager() -> PipelineManager:
    if _pipeline_manager is None:
        raise HTTPException(status_code=503, detail="Pipeline manager not initialized")
    return _pipeline_manager


def _audit_log(action: str, *, name=None, version=None, instance_id=None, client_ip=None) -> None:
    """Structured, persistent audit entry for a pipeline lifecycle action."""
    audit_logger.info(json.dumps({
        "audit": True,
        "action": action,
        "name": name,
        "version": version,
        "instance_id": instance_id,
        "client_ip": client_ip,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }))


def start_named_pipeline(
    pipeline_cfg,
    *,
    name: str,
    version: str,
    request: StartNamedPipelineRequest,
    client_ip: Optional[str] = None,
) -> str:
    """Build a concrete pipeline string from a config entry + request body and start it.

    Shared by the ``POST /pipelines/{name}/{version}`` route and by
    :func:`autostart_pipelines` (server-startup autostart), so both go through
    the exact same source/destination/parameters translation.
    """
    is_valid, err = validate_source_destination(request.source, request.destination)
    if not is_valid:
        logger.warning("Rejected start_named_pipeline request: %s (client %s)", err, client_ip)
        raise ValueError(err)
    restrict_file_destination_permissions(request.destination, logger=logger)

    pipeline_str = build_pipeline_string(
        pipeline_cfg,
        parameters=request.parameters,
        request=request.model_dump(exclude_none=True, by_alias=True),
    )
    pipeline_str = apply_source(pipeline_str, request.source)
    pipeline_str = apply_destination(pipeline_str, request.destination)
    check_no_placeholders(pipeline_str)
    instance_id = _get_manager().start(
        pipeline_str,
        name=name,
        version=version,
        request=request.model_dump(exclude_none=True),
        cpu_cores=request.cpu_cores,
        fps_element=request.fps_element,
    )
    _audit_log("pipeline_start", name=name, version=version, instance_id=instance_id, client_ip=client_ip)
    return instance_id


def autostart_pipelines() -> None:
    """Start every config.json pipeline with ``auto_start: true`` (legacy parity).

    Called once from the app's startup lifespan, after :func:`set_legacy_config`.
    Each pipeline's optional ``payload`` field (source/destination/parameters/tags)
    is used as the request body, exactly as if it had been POSTed to
    ``/pipelines/{name}/{version}``. A pipeline that fails to start (e.g. bad
    payload, validation failure) is logged and skipped rather than aborting
    server startup or the remaining autostart pipelines.
    """
    if _legacy_config is None:
        return

    for pipeline_cfg in _legacy_config.pipelines:
        if not pipeline_cfg.auto_start:
            continue
        try:
            request = StartNamedPipelineRequest.model_validate(pipeline_cfg.payload or {})
            instance_id = start_named_pipeline(
                pipeline_cfg,
                name="user_defined_pipelines",
                version=pipeline_cfg.name,
                request=request,
            )
            logger.info(
                "Autostarted pipeline %r as instance %s", pipeline_cfg.name, instance_id
            )
        except Exception:  # noqa: BLE001
            logger.exception("Failed to autostart pipeline %r", pipeline_cfg.name)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get("", response_model=list[PipelineDefinitionResponse])
async def list_pipelines():
    """Return the loaded pipeline definitions from config.json (legacy API parity).

    This is the pipeline "catalog" — the named pipelines available to start via
    ``POST /pipelines/{name}/{version}`` — NOT running instances. See
    ``GET /pipelines/status`` for the list of pipeline instances and their state.
    """
    if _legacy_config is None:
        return []
    return [
        {
            "name": "user_defined_pipelines",
            "version": pipeline_cfg.name,
            "type": "GStreamer",
            "description": "DL Streamer Pipeline Server pipeline",
            "parameters": (
                pipeline_cfg.parameters.model_dump(exclude_none=True)
                if pipeline_cfg.parameters
                else None
            ),
        }
        for pipeline_cfg in _legacy_config.pipelines
    ]


@router.post("", status_code=200, response_model=StartPipelineResponse)
async def run_pipeline(request: StartPipelineRequest):
    """Start a new pipeline instance from an inline GStreamer pipeline description.
    
    Optionally pin the pipeline to specific CPU cores via the ``cpu_cores`` field.
    """
    if not request.pipeline.strip():
        raise HTTPException(status_code=400, detail="pipeline must not be empty")
    instance_id = _get_manager().start(
        request.pipeline,
        validate=request.validate_pipeline,
        cpu_cores=request.cpu_cores,
        warmup_frames=request.warmup_frames,
        fps_element=request.fps_element,
        restart_config=request.restart_config.model_dump(exclude_none=True) if request.restart_config else None,
    )
    return {"instance_id": instance_id}


@router.get("/status", response_model=list[PipelineStatusResponse])
async def list_pipelines_status():
    """Return status of all pipeline instances."""
    return [i.to_status_dict() for i in _get_manager().list_all()]


@router.get("/{instance_id}", response_model=PipelineSummaryResponse)
async def get_pipeline(instance_id: str = Path(..., pattern=_INSTANCE_ID_PATTERN, description="Pipeline instance identifier")):
    """Return details (status + pipeline config) for a specific pipeline instance."""
    instance = _get_manager().get(instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail=f"Instance {instance_id!r} not found")
    return instance.to_dict()


@router.get("/{instance_id}/status", response_model=PipelineStatusResponse)
async def get_pipeline_status(instance_id: str = Path(..., pattern=_INSTANCE_ID_PATTERN, description="Pipeline instance identifier")):
    """Return status only (no pipeline config) for a specific pipeline instance."""
    instance = _get_manager().get(instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail=f"Instance {instance_id!r} not found")
    return instance.to_status_dict()


@router.delete("/{instance_id}", response_model=StopPipelineResponse)
async def stop_pipeline(http_request: Request, instance_id: str = Path(..., pattern=_INSTANCE_ID_PATTERN, description="Pipeline instance identifier")):
    """Stop a queued, running, or restarting pipeline instance. ABORTED is reported once teardown completes."""
    manager = _get_manager()
    instance = manager.get(instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail=f"Instance {instance_id!r} not found")
    stopped = manager.stop(instance_id)
    if not stopped:
        raise HTTPException(
            status_code=409,
            detail=f"Instance {instance_id!r} cannot be stopped (state: {instance.state.value})",
        )
    _audit_log("pipeline_stop", instance_id=instance_id, client_ip=http_request.client.host if http_request.client else None)
    return {"instance_id": instance_id}


# ---------------------------------------------------------------------------
# Legacy named-pipeline API  —  POST /pipelines/{name}/{version}
# ---------------------------------------------------------------------------

@router.post("/{name}/{version}", status_code=200, response_model=StartPipelineResponse)
async def run_named_pipeline(
    http_request: Request,
    request: StartNamedPipelineRequest,
    name: str = Path(..., pattern=_NAME_VERSION_PATTERN, description="Pipeline name"),
    version: str = Path(..., pattern=_NAME_VERSION_PATTERN, description="Pipeline version (matches config 'name' field)"),
):
    """Start a named pipeline from config.json.

    Looks up the pipeline by *name* (always ``user_defined_pipelines``) and
    *version* (the pipeline's ``name`` field in config.json), builds a
    concrete GStreamer pipeline string from the config plus any ``parameters``
    supplied in the request body, then starts it.
    """
    if _legacy_config is None:
        raise HTTPException(status_code=503, detail="No config.json loaded — named pipeline API unavailable")

    pipeline_cfg = _legacy_config.get_pipeline(version)
    if pipeline_cfg is None:
        raise HTTPException(
            status_code=404,
            detail=f"Pipeline {version!r} not found in config (name={name!r})",
        )

    client_ip = http_request.client.host if http_request.client else None
    try:
        instance_id = start_named_pipeline(pipeline_cfg, name=name, version=version, request=request, client_ip=client_ip)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"instance_id": instance_id}

