# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import os
import re
from typing import Any, List, Literal, Optional, Union

from pydantic import AliasChoices, BaseModel, Field, field_validator, model_validator

_OVERLAY_KEY_RE = re.compile(r"^[a-z][a-z0-9-]*$")
# ',' and '=' are the displ-cfg separators, so they cannot appear inside a value.
_OVERLAY_VALUE_FORBIDDEN_RE = re.compile(r"[,=]")


def _allowed_cpus() -> set:
    if hasattr(os, "sched_getaffinity"):
        return set(os.sched_getaffinity(0))
    return set(range(os.cpu_count() or 1))


def _validate_cpu_cores(value: Optional[List[int]]) -> Optional[List[int]]:
    if not value:
        return None
    allowed = _allowed_cpus()
    invalid = sorted(set(value) - allowed)
    if invalid:
        raise ValueError(f"cpu_cores {invalid} not available; allowed cores: {sorted(allowed)}")
    return value


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------
class RestartConfig(BaseModel):
    enabled: bool = False
    max_attempts: int = 5
    backoff_seconds: int = 30

class StartPipelineRequest(BaseModel):
    pipeline: str
    validate_pipeline: Optional[bool] = Field(default=True, description="Whether to validate the pipeline before starting")
    cpu_cores: Optional[List[int]] = None  # CPU core indices to pin this pipeline to (e.g., [0, 1, 2])
    warmup_frames: Optional[int] = Field(default=0, description="Number of initial frames excluded from avg_fps; frame_fps is still reported during warmup")
    fps_element: Optional[str] = Field(default=None, description="Name of the element whose input buffers are counted for FPS; defaults to the terminal sink")
    restart_config: Optional[RestartConfig] = None

    _check_cpu_cores = field_validator("cpu_cores")(_validate_cpu_cores)


class SourceConfig(BaseModel):
    uri: Optional[str] = None
    type: Optional[str] = None

    model_config = {"extra": "allow"}


class MetadataDestinationConfig(BaseModel):
    type: str  # "file", "mqtt", "kafka", …
    path: Optional[str] = None    # file path
    host: Optional[str] = None    # kafka bootstrap server, host:port
    topic: Optional[str] = None   # mqtt/kafka topic
    format: Optional[str] = None  # "json-lines", …
    publish_frame: bool = False   # include raw frame bytes in the message (mqtt)

    model_config = {"extra": "allow"}


class FrameDestinationConfig(BaseModel):
    type: str   # "rtsp", "webrtc", …
    path: Optional[str] = None  # stream identifier / RTSP mount-point
    peer_id: Optional[str] = Field(default=None, alias="peer-id")
    bitrate: int = Field(default=2048, gt=0)  # WebRTC H.264 encoder bitrate in kbit/s
    overlay: bool = True           # draw detections (gvawatermark) before streaming
    # gvawatermark displ-cfg entries, e.g. {"font-scale": 1.5, "thickness": 3}
    overlay_properties: Optional[dict[str, Union[bool, int, float, str]]] = Field(
        default=None,
        validation_alias=AliasChoices("overlay-properties", "gvawatermark", "overlay_properties"),
    )
    encode_bitrate: int = Field(default=4000000, gt=0, alias="encode-bitrate")  # RTSP, bits/s
    encode_gop_size: Optional[int] = Field(default=None, gt=0, alias="encode-gop-size")  # RTSP

    model_config = {"extra": "allow", "populate_by_name": True}

    @field_validator("overlay_properties")
    @classmethod
    def _check_overlay_properties(cls, value: Optional[dict]) -> Optional[dict]:
        for key, val in (value or {}).items():
            if not _OVERLAY_KEY_RE.match(key):
                raise ValueError(f"invalid overlay-properties key {key!r}")
            if isinstance(val, str) and _OVERLAY_VALUE_FORBIDDEN_RE.search(val):
                raise ValueError(f"overlay-properties value for {key!r} must not contain ',' or '='")
        return value


class DestinationConfig(BaseModel):
    metadata: Optional[MetadataDestinationConfig] = None
    # A single frame destination, or a list of them to fan the pipeline out
    # to multiple frame sinks at once (e.g. webrtc preview + s3_write
    # archive). See config.compat.apply_destination()/_replace_appsink_with_chains()
    # for how these are combined with each other and with a Python-element
    # metadata destination (mqtt/opcua/influx_write) via a shared `tee`.
    frame: Optional[Union[FrameDestinationConfig, List[FrameDestinationConfig]]] = None

    model_config = {"extra": "allow"}


class StartNamedPipelineRequest(BaseModel):
    """Request body for POST /pipelines/{name}/{version} (legacy API)."""

    source: Optional[SourceConfig] = None
    destination: Optional[DestinationConfig] = None
    parameters: Optional[dict[str, Any]] = None
    tags: Optional[dict[str, Any]] = None
    cpu_cores: Optional[List[int]] = None  # CPU core indices to pin this pipeline to (e.g., [0, 1, 2])
    fps_element: Optional[str] = None  # Element whose input buffers are counted for FPS; defaults to the terminal sink

    _check_cpu_cores = field_validator("cpu_cores")(_validate_cpu_cores)

    model_config = {"extra": "allow"}


# ---------------------------------------------------------------------------
# Responses
# ---------------------------------------------------------------------------

class PipelineStatusResponse(BaseModel):
    id: str
    state: str
    avg_fps: float
    frame_fps: float
    frame_interval: float  # Time window in seconds for last_fps (frame_fps) calculation
    frame_count: int  # Frames counted since the first frame of the run, warmup included
    frame_count_time: Optional[float]  # Unix epoch when frame_count was read
    start_time: Optional[float]  # Unix epoch when pipeline transitioned to RUNNING
    first_frame_time: Optional[float]  # Unix epoch when first frame was received
    stop_time: Optional[float]  # Unix epoch when the run ended (set once torn down)
    elapsed_time: Optional[float]
    message: str


class PipelineSummaryResponse(PipelineStatusResponse):
    """GET /pipelines/{instance_id} (legacy API parity): status fields PLUS the
    pipeline config/request data ("summary"). See
    PipelineStatusResponse for the status-only shape used by
    GET /pipelines/status and GET /pipelines/{instance_id}/status.
    """

    type: str = "GStreamer"
    launch_command: Optional[str] = None
    name: Optional[str] = None
    version: Optional[str] = None
    request: Optional[dict] = None
    cpu_cores: Optional[List[int]] = None


class PipelineDefinitionResponse(BaseModel):
    """One entry of GET /pipelines (legacy API parity: the loaded pipeline
    "catalog" from config.json, NOT running instances — see GET /pipelines/status
    for the list of instances).

    ``type``/``description`` match the literal values DLSPS 1.0 writes into each
    pipeline's generated ``pipeline.json`` (``server/manager.py``'s ``Pipeline.__init__``) —
    ``"GStreamer"`` (capitalized) and the fixed string "DL Streamer Pipeline Server
    pipeline", respectively. These are NOT derived from config.json in 1.0 either.
    """

    name: str
    version: str
    type: str = "GStreamer"
    description: Optional[str] = "DL Streamer Pipeline Server pipeline"
    parameters: Optional[dict] = None


class StartPipelineResponse(BaseModel):
    instance_id: str


class StopPipelineResponse(BaseModel):
    instance_id: str


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

class ValidateRequest(BaseModel):
    pipeline: str
    timeout: Optional[int] = Field(default=30, description="Timeout in seconds for the validation request")


class ValidateResponse(BaseModel):
    validation_id: str


class ValidationStatus(BaseModel):
    validation_id: str
    state: str  # One of: QUEUED, VALID, INVALID
    message: str  # error reason if state is INVALID, otherwise empty string


# ---------------------------------------------------------------------------
# Optimization
# ---------------------------------------------------------------------------

class OptimizeRequest(BaseModel):
    pipeline: str
    mode: Literal["fps", "power"] = Field(
        default="fps", description="fps: maximize frames per second; power: minimize watts (needs power_metrics_endpoint)"
    )
    optimization_profile: Literal["coarse", "fine", "default"] = Field(
        default="default",
        description="coarse and fine override search_duration, sample_duration, batch_sizes and nireq_sizes",
    )
    search_duration: float = Field(
        default=300, gt=0, description="Seconds to search for a better pipeline"
    )
    sample_duration: float = Field(
        default=10, gt=0, description="Seconds each candidate pipeline is sampled"
    )
    detection_threshold: float = Field(
        default=0.95, ge=0, le=1,
        description="Minimum detections a candidate must keep relative to the baseline to count as valid",
    )
    fps_limit: Optional[float] = Field(
        default=None, gt=0, description="Minimum fps every valid candidate must achieve"
    )
    power_limit: Optional[float] = Field(
        default=None, gt=0, description="Maximum power in watts every valid candidate may use"
    )
    power_metrics_endpoint: Optional[str] = Field(
        default=None, description="Prometheus endpoint of a Metrics Manager; required for power mode"
    )
    enable_cross_stream_batching: bool = Field(
        default=False, description="Batch inference work across streams in fps mode"
    )
    maximize_streams: bool = Field(
        default=False,
        description="Pack as many parallel streams as possible within fps_limit or power_limit",
    )
    batch_sizes: Optional[List[int]] = Field(
        default=None, description="Batch sizes to try; optimizer default if omitted"
    )
    nireq_sizes: Optional[List[int]] = Field(
        default=None, description="nireq values to try; optimizer default if omitted"
    )
    allowed_devices: Optional[List[str]] = Field(
        default=None,
        description="Devices the optimizer may use (for example CPU, GPU, NPU); all detected devices if omitted",
    )

    @field_validator("allowed_devices")
    @classmethod
    def _check_allowed_devices(cls, value: Optional[List[str]]) -> Optional[List[str]]:
        if value is None:
            return None
        if not value or any(not device.strip() for device in value):
            raise ValueError("allowed_devices must be a non-empty list of device names")
        return value

    @field_validator("batch_sizes", "nireq_sizes")
    @classmethod
    def _check_sizes(cls, value: Optional[List[int]]) -> Optional[List[int]]:
        if value is None:
            return None
        if not value or any(size < 1 for size in value):
            raise ValueError("sizes must be a non-empty list of positive integers")
        return value

    @model_validator(mode="after")
    def _check_mode_options(self) -> "OptimizeRequest":
        if self.mode == "power" and not self.power_metrics_endpoint:
            raise ValueError("power_metrics_endpoint is required when mode is power")
        if self.maximize_streams and self.fps_limit is None and self.power_limit is None:
            raise ValueError("maximize_streams requires fps_limit or power_limit")
        return self


class OptimizeResponse(BaseModel):
    job_id: str


class PreprocessRequest(BaseModel):
    pipeline: str


class PreprocessResponse(BaseModel):
    processed_pipeline: str


class OptimizeStatusResponse(BaseModel):
    job_id: str
    state: str  # One of: RUNNING, COMPLETED, CANCELLED, ERROR
    final: bool  # True once the job has stopped
    message: str  # reason for CANCELLED or ERROR, otherwise empty string
    mode: str  # fps or power
    candidates_evaluated: int
    baseline_fps: Optional[float] = None
    best_fps: Optional[float] = None
    elapsed_time: float  # seconds since the job started


class OptimizePipelineResult(BaseModel):
    pipeline: Optional[str] = None
    fps: Optional[float] = None
    power: Optional[float] = None
    metrics: Optional[dict] = None


class OptimizeResultResponse(BaseModel):
    job_id: str
    state: str  # One of: RUNNING, COMPLETED, CANCELLED, ERROR
    final: bool  # False while the job is running, in which case results are partial
    message: str
    mode: str  # fps or power
    baseline: Optional[OptimizePipelineResult] = None
    best: Optional[OptimizePipelineResult] = None  # best pipeline found so far
    candidates: List[OptimizePipelineResult] = []


# ---------------------------------------------------------------------------
# GStreamer Elements
# ---------------------------------------------------------------------------

class ElementInfo(BaseModel):
    """Information about a GStreamer element."""

    name: str
    plugin: str
    description: str


class ElementDetailResponse(BaseModel):
    """Detailed information about a specific GStreamer element."""

    name: str
    plugin: str
    description: str
    details: str  # Full gst-inspect output


# ---------------------------------------------------------------------------
# OpenVINO Devices
# ---------------------------------------------------------------------------

class DeviceInfo(BaseModel):
    """An OpenVINO inference device visible to the DLSPS runtime."""

    name: str  # Device name used by OpenVINO, e.g. CPU, GPU
    properties: dict[str, Any]  # Read-only OpenVINO device properties

