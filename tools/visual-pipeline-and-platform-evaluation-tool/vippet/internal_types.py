# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Internal dataclass types for pipeline test execution.

This module contains internal representations of API request types used by
managers and benchmark components. These types are converted from API schema
types (Pydantic models) in the route layer after validation.

The internal types contain resolved pipeline information (graphs, IDs, names)
rather than references, making them easier to work with in the execution layer.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, BinaryIO, Dict, List, Literal, Optional, Union

from graph import Graph


class InternalPipelineSource(str, Enum):
    """
    Internal representation of pipeline source.

    Values:
        PREDEFINED: Pipeline is predefined by the system.
        USER_CREATED: Pipeline was created by the user.
        TEMPLATE: Pipeline is a template.
    """

    PREDEFINED = "PREDEFINED"
    USER_CREATED = "USER_CREATED"
    TEMPLATE = "TEMPLATE"


class InternalPipelineType(str, Enum):
    """
    Internal representation of pipeline type.

    Values:
        VISION: Pipeline processes video/image data using GStreamer and DLStreamer.
        TIME_SERIES: Pipeline processes time-series data using the Time Series Analytics Microservice.
        AUDIO: Pipeline performs speech-to-text or text-to-speech conversion.
    """

    VISION = "vision"
    TIME_SERIES = "time_series"
    AUDIO = "audio"


class InternalAppStatus(str, Enum):
    """
    Internal representation of application status.

    Values:
        STARTING: Application is starting, no initialization yet.
        INITIALIZING: Application is initializing resources.
        READY: Application is fully initialized and ready to serve requests.
        SHUTDOWN: Application is shutting down.
    """

    STARTING = "starting"
    INITIALIZING = "initializing"
    READY = "ready"
    SHUTDOWN = "shutdown"


class InternalAudioJobState(str, Enum):
    """Internal representation of an audio pipeline job state.

    Values:
        RUNNING: Speech conversion is in progress.
        COMPLETED: Job finished, including cancellation without a result.
        FAILED: Job execution failed.
    """

    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class InternalAudioPipelineOperation(str, Enum):
    """Speech conversion operation performed by an audio pipeline."""

    SPEECH_TO_TEXT = "speech_to_text"
    TEXT_TO_SPEECH = "text_to_speech"
    CHATBOT = "chatbot"
    RAG = "rag"
    AUDIO_CHATBOT = "audio_chatbot"


class InternalSpeechVoice(str, Enum):
    """Supported synthesis voices used by audio pipeline execution."""

    RYAN = "Ryan"
    MILES = "Miles"
    AARON = "Aaron"
    NORA = "Nora"
    ELENA = "Elena"
    KABIR = "Kabir"
    ANGUS = "Angus"


InternalAudioDevice = Literal["CPU", "GPU", "NPU"]


@dataclass(frozen=True)
class InternalAudioPipelineVariant:
    """Audio pipeline variant targeting a supported inference device."""

    id: str
    name: str
    device: InternalAudioDevice


@dataclass(frozen=True)
class InternalAudioPipelineDefaults:
    """Default recording or synthesis inputs from an audio pipeline definition."""

    audio: str | None = None
    language: str | None = None
    text: str | None = None
    voice: InternalSpeechVoice | None = None
    model: str | None = None
    system_prompt: str | None = None
    temperature: float | None = None
    top_p: float | None = None
    max_tokens: int | None = None
    embedding_model: str | None = None
    reranker_model: str | None = None
    stt_model: str | None = None
    tts_model: str | None = None
    tts_voice: str | None = None


@dataclass(frozen=True)
class InternalAudioPipeline:
    """Read-only audio pipeline definition shared by managers and API routes."""

    id: str
    name: str
    description: str
    type: str
    operation: InternalAudioPipelineOperation
    tags: list[str]
    thumbnail: str | None
    required_models: list[str]
    variants: list[InternalAudioPipelineVariant]
    defaults: InternalAudioPipelineDefaults


@dataclass
class InternalAudioPipelineJob:
    """Mutable internal job record with metadata, state, and optional results.

    Artifact paths are internal filesystem locations, not public download URLs.
    Public manager methods return shallow copies rather than this stored record.
    """

    id: str
    pipeline_id: str
    pipeline_name: str
    variant_id: str
    variant_name: str
    device: InternalAudioDevice
    operation: InternalAudioPipelineOperation
    status: InternalAudioJobState
    created_at: datetime
    modified_at: datetime
    transcript: str | None = None
    artifact_path: str | None = None
    artifact_filename: str | None = None
    service_round_trip_ms: float | None = None
    error: str | None = None


@dataclass(frozen=True)
class InternalAudioPipelineSTTInput:
    """Caller-owned upload stream and metadata to stage before background work.

    The stream is copied from its current position without being closed here.
    """

    file: BinaryIO
    filename: str
    content_type: str
    language: str


@dataclass(frozen=True)
class InternalAudioPipelineRecordingInput:
    """Registered recording filename and language for speech recognition."""

    filename: str
    language: str


class InternalTestJobState(str, Enum):
    """
    Internal representation of test job state (performance or density).

    Values:
        RUNNING: Test is still executing.
        COMPLETED: Test finished successfully
        FAILED: Test finished unsuccessfully
    """

    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class InternalOptimizationJobState(str, Enum):
    """
    Internal representation of optimization job state.

    Values:
        RUNNING: Optimization is in progress.
        COMPLETED: Optimization finished successfully
        FAILED: Optimization finished unsuccessfully
    """

    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class InternalValidationJobState(str, Enum):
    """
    Internal representation of validation job state.

    Values:
        RUNNING: Validation is in progress.
        COMPLETED: Validation finished successfully (pipeline is valid).
        FAILED: Validation finished unsuccessfully (pipeline is invalid, or encountered an error).
    """

    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class InternalOptimizationType(str, Enum):
    """
    Internal representation of optimization type.

    Values:
        PREPROCESS: Run only preprocessing stage.
        OPTIMIZE: Run full optimization with search and sampling.
    """

    PREPROCESS = "preprocess"
    OPTIMIZE = "optimize"


class InternalModelInstallStatus(str, Enum):
    """
    Internal representation of model install status.

    Values:
        INSTALLED: Model is present on disk and ready to use.
        NOT_INSTALLED: Model is supported but not present on disk.
        INSTALLING: Model is currently being downloaded/installed.
        FAILED: Most recent install attempt failed.
    """

    INSTALLED = "installed"
    NOT_INSTALLED = "not_installed"
    INSTALLING = "installing"
    FAILED = "failed"


class InternalModelSource(str, Enum):
    """
    Internal representation of the upstream hub a model comes from.

    Mirrors the ``hub`` field exposed by the model-download microservice
    plus the additional ``CUSTOM`` value used for user-uploaded models.

    Values:
        HUGGINGFACE: HuggingFace Hub.
        ULTRALYTICS: Ultralytics model zoo.
        PIPELINE_ZOO_MODELS: OpenVINO Pipeline Zoo models.
        OMZ: OpenVINO Open Model Zoo.
        GETI: Intel Geti server.
        CUSTOM: User-uploaded model.
    """

    HUGGINGFACE = "huggingface"
    ULTRALYTICS = "ultralytics"
    PIPELINE_ZOO_MODELS = "pipeline-zoo-models"
    OMZ = "omz"
    GETI = "geti"
    CUSTOM = "custom"


class InternalModelCategory(str, Enum):
    """
    Internal representation of model category.

    Values:
        IMAGE_CLASSIFICATION: Image classification model.
        OBJECT_DETECTION: Object detection model.
        IMAGE_SEGMENTATION: Image segmentation model.
        POSE_ESTIMATION: Pose estimation model.
        VISION_LANGUAGE_MODELS: Vision-language model (e.g. VLM).
        LARGE_LANGUAGE_MODELS: Large language model (text-only, e.g. LLM).
        AUTOMATIC_SPEECH_RECOGNITION: Automatic speech recognition model.
        TEXT_TO_SPEECH: Text-to-speech synthesis model.
        TEXT_EMBEDDING: Text embedding model (e.g. for RAG retrieval).
        TEXT_RERANKING: Text reranking (cross-encoder) model.
    """

    IMAGE_CLASSIFICATION = "image_classification"
    OBJECT_DETECTION = "object_detection"
    IMAGE_SEGMENTATION = "image_segmentation"
    POSE_ESTIMATION = "pose_estimation"
    VISION_LANGUAGE_MODELS = "vision_language_models"
    LARGE_LANGUAGE_MODELS = "large_language_models"
    AUTOMATIC_SPEECH_RECOGNITION = "automatic_speech_recognition"
    TEXT_TO_SPEECH = "text_to_speech"
    TEXT_EMBEDDING = "text_embedding"
    TEXT_RERANKING = "text_reranking"


class InternalModelDownloadJobState(str, Enum):
    """
    Internal representation of a model download job state.

    Mirrors optimization/validation job state machines (no CANCELLED).

    Values:
        RUNNING: Download is in progress (polling model-download).
        COMPLETED: Download finished successfully and files are on disk.
        FAILED: Download finished unsuccessfully.
    """

    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class InternalCameraType(str, Enum):
    """
    Internal representation of camera type.

    Values:
        USB: USB camera connected directly to the system.
        NETWORK: Network camera accessible via IP protocols.
        GIGE: GigE Vision machine vision camera.
    """

    USB = "USB"
    NETWORK = "NETWORK"
    GIGE = "GIGE"


class InternalOutputMode(str, Enum):
    """
    Internal representation of pipeline output mode.

    Values:
        DISABLED: No output generation (default).
        FILE: Save output to file.
        LIVE_STREAM: Stream output live to media server.
    """

    DISABLED = "disabled"
    FILE = "file"
    LIVE_STREAM = "live_stream"


class InternalMetadataMode(str, Enum):
    """
    Internal representation of metadata publishing mode.

    Values:
        DISABLED: No metadata file paths are injected; gvametapublish elements remain unchanged (default).
        FILE: gvametapublish elements write JSON-Lines metadata, available via SSE endpoints.
    """

    DISABLED = "disabled"
    FILE = "file"


@dataclass
class InternalVariant:
    """
    Internal representation of a pipeline variant.

    Contains resolved pipeline graphs as Graph objects and variant metadata.
    Used by managers to access variant data without depending on API schema types.

    Attributes:
        id: Unique variant identifier.
        name: Variant name (e.g. "CPU", "GPU", "NPU").
        read_only: Whether the variant is read-only.
        pipeline_graph: Advanced graph representation as Graph object.
        pipeline_graph_simple: Simplified graph representation as Graph object.
        created_at: Creation timestamp as UTC datetime.
        modified_at: Last modification timestamp as UTC datetime.
    """

    id: str
    name: str
    read_only: bool
    pipeline_graph: Graph
    pipeline_graph_simple: Graph
    created_at: datetime
    modified_at: datetime


@dataclass
class InternalVariantCreate:
    """
    Internal input model for creating a new variant.

    Does not include id, read_only, or timestamps as those are
    generated by the manager.

    Attributes:
        name: Variant name (e.g. "CPU", "GPU", "NPU").
        pipeline_graph: Advanced graph representation as Graph object.
        pipeline_graph_simple: Simplified graph representation as Graph object.
    """

    name: str
    pipeline_graph: Graph
    pipeline_graph_simple: Graph


@dataclass
class InternalStreamInfo:
    """
    Internal representation of a single running stream inside a pipeline.

    Every stream started by the pipeline runner has a deterministic,
    stream-unique GStreamer ``name`` applied to both its main source and
    main sink element (see ``Graph.apply_stream_identifiers``). These two
    names together form the stream's stable identifier used for
    correlating external tracer rows (e.g. DLStreamer ``latency_tracer``)
    back to a specific stream.

    ``source_name`` and ``sink_name`` are kept as separate fields to
    match the layout of ``latency_tracer`` output (``source_name=...``,
    ``sink_name=...`` are emitted as separate tokens). The combined
    ``stream_id`` is exposed as a computed property rather than stored
    as a duplicate piece of state.

    Attributes:
        source_name: GStreamer ``name`` of the main source element
            (for example ``"src_p0_s0_0_0"``).
        sink_name: GStreamer ``name`` of the main sink element
            (for example ``"sink_p0_s0_0_0"``).
    """

    source_name: str
    sink_name: str

    @property
    def stream_id(self) -> str:
        """
        Return the composite stream identifier used outside this class.

        The format is ``"{source_name}__{sink_name}"``. It is emitted
        in API responses and used as the key of the
        ``latency_tracer_metrics`` map on job status objects.
        """
        return f"{self.source_name}__{self.sink_name}"


@dataclass
class InternalPipelineStreamSpec:
    """
    Internal representation of pipeline stream count with pipeline identifier.

    Used in benchmark results and job status to report which pipelines
    were executed and how many streams were allocated to each.

    The id field format depends on the pipeline source:
        For VariantReference: "/pipelines/{pipeline_id}/variants/{variant_id}"
        For GraphInline: "__graph-{16-char-hash}"

    Attributes:
        id: Pipeline identifier (variant path or synthetic graph ID).
        streams: Number of streams allocated to this pipeline.
        streams_ids: Stable, stream-unique identifiers for every stream
            started by this pipeline, in the order streams are created by
            the pipeline runner. Each entry has the format
            ``"{source_name}__{sink_name}"`` and is the same key used in
            the job's ``latency_tracer_metrics`` map. The length of this
            list always equals ``streams``.
    """

    id: str
    streams: int
    streams_ids: list[str] = field(default_factory=list)


@dataclass
class InternalPipelinePerformanceSpec:
    """
    Internal per-pipeline configuration for performance tests.

    Contains resolved pipeline information rather than references.

    Attributes:
        pipeline_id: Unique pipeline identifier.
            For VariantReference: "/pipelines/{pid}/variants/{vid}"
            For GraphInline: "__graph-{16-char-hash}"
        pipeline_name: Human-readable pipeline name.
            For VariantReference: pipeline.name from stored pipeline.
            For GraphInline: same as pipeline_id.
        pipeline_graph: Resolved pipeline graph for execution as Graph object.
        streams: Number of parallel streams for this pipeline.
    """

    pipeline_id: str
    pipeline_name: str
    pipeline_graph: Graph
    streams: int


@dataclass
class InternalPipelineDensitySpec:
    """
    Internal per-pipeline configuration for density tests.

    Contains resolved pipeline information rather than references.

    Attributes:
        pipeline_id: Unique pipeline identifier.
            For VariantReference: "/pipelines/{pid}/variants/{vid}"
            For GraphInline: "__graph-{16-char-hash}"
        pipeline_name: Human-readable pipeline name.
            For VariantReference: pipeline.name from stored pipeline.
            For GraphInline: same as pipeline_id.
        pipeline_graph: Resolved pipeline graph for execution as Graph object.
        stream_rate: Relative share of total streams (percentage). Only used
            in classic density mode (when ``streams`` is None on every spec).
            Ignored in mixed-density mode.
        streams: Fixed input stream count for this pipeline. When set on
            exactly one of two specs, the benchmark switches to
            mixed-density mode: this pipeline is pinned to ``streams`` and
            the other pipeline is incremented by the benchmark algorithm.
            ``None`` means the spec participates in classic density mode
            (or, in mixed mode, is the pipeline that gets incremented).
    """

    pipeline_id: str
    pipeline_name: str
    pipeline_graph: Graph
    stream_rate: int
    streams: int | None = None


@dataclass
class InternalPipeline:
    """
    Internal representation of a full pipeline definition.

    Contains all pipeline metadata, variants with Graph objects,
    and timestamps.

    Attributes:
        id: Unique pipeline identifier.
        name: Pipeline name.
        description: Human-readable description.
        source: Origin of the pipeline (PREDEFINED, USER_CREATED, TEMPLATE).
        type: Pipeline type (vision or time_series).
        tags: List of tags for categorizing the pipeline.
        variants: List of InternalVariant objects.
        thumbnail: Base64-encoded image for pipeline preview (PREDEFINED only).
            Excluded from ``repr()`` (and therefore from log output) because
            the base64 payload can be very large.
        created_at: Creation timestamp as UTC datetime.
        modified_at: Last modification timestamp as UTC datetime.
    """

    id: str
    name: str
    description: str
    source: InternalPipelineSource
    type: InternalPipelineType
    tags: List[str]
    variants: List[InternalVariant]
    thumbnail: Optional[str] = field(repr=False)
    created_at: datetime = field(repr=True)
    modified_at: datetime = field(repr=True)


@dataclass
class InternalPipelineDefinition:
    """
    Internal input model for creating a new pipeline.

    Does not include id, timestamps, or thumbnail as those are
    generated/set by the manager.

    Attributes:
        name: Non-empty pipeline name.
        description: Human-readable text describing what the pipeline does.
        source: Pipeline source (PREDEFINED, USER_CREATED, or TEMPLATE).
        type: Pipeline type (vision or time_series).
        tags: List of tags for categorizing the pipeline.
        variants: List of InternalVariantCreate objects.
    """

    name: str
    description: str
    source: InternalPipelineSource
    type: InternalPipelineType
    tags: List[str]
    variants: List[InternalVariantCreate]


@dataclass
class InternalPipelineValidation:
    """
    Internal representation of a pipeline validation request.

    Attributes:
        pipeline_graph: Pipeline graph to validate as Graph object.
        parameters: Optional validation parameters dict (e.g. max-runtime).
    """

    pipeline_graph: Graph
    parameters: Optional[Dict[str, Any]] = None


@dataclass
class InternalPipelineRequestOptimize:
    """
    Internal representation of an optimization request.

    Attributes:
        type: Optimization type (PREPROCESS or OPTIMIZE).
        parameters: Optional optimizer-specific settings dict.
    """

    type: InternalOptimizationType
    parameters: Optional[Dict[str, Any]] = None


@dataclass
class InternalLatencyMetrics:
    """
    Internal representation of the last observed latency_tracer sample
    for a single stream.

    The DLStreamer ``latency_tracer`` emits per-stream interval lines of
    the form::

        latency_tracer_pipeline_interval, source_name=(string)...,
        sink_name=(string)..., interval=(double)1000.25,
        avg=(double)364.31, min=(double)0.004,
        max=(double)529.26, latency=(double)21.28,
        fps=(double)46.99;

    Only the fields consumed downstream are stored. ``fps`` is omitted
    because FPS is already provided by ``gvafpscounter`` via
    ``PipelineResult.total_fps`` / ``per_stream_fps``; re-reporting it
    here would duplicate state.

    Only the **last** interval sample per stream is retained; no
    history is kept.

    All timing fields are in milliseconds (as reported by the tracer).

    Attributes:
        interval_ms: Length of the measurement window reported by the
            tracer (``interval`` field, milliseconds).
        avg_ms: Mean frame latency over the window (``avg``, ms): from
            the source element's output to the push into the sink.
        min_ms: Minimum frame latency observed in the window
            (``min``, ms).
        max_ms: Maximum frame latency observed in the window
            (``max``, ms).
        latency_ms: Deprecated. The tracer's ``latency`` field: the mean
            time between output frames (``1000 / fps``, ms), not a frame
            latency. Use ``avg_ms`` and ``max_ms`` instead.
    """

    interval_ms: float
    avg_ms: float
    min_ms: float
    max_ms: float
    latency_ms: float


@dataclass
class InternalPipelineEvent:
    """
    Live event observed during a performance run (mirrors
    ``pipeline_runner.PipelineEvent``), e.g. a proximity trigger firing
    or a VLM (``gvagenai``) answer.
    """

    timestamp_ms: int
    source: str
    text: str
    element: str | None = None
    pts_seconds: float | None = None
    prompt: str | None = None


@dataclass
class InternalExecutionConfig:
    """
    Internal representation of execution configuration.

    Attributes:
        output_mode: Mode for pipeline output generation.
        max_runtime: Maximum runtime in seconds (0 = run until EOS).
        metadata_mode: Mode for metadata publishing via gvametapublish elements.
        enable_latency_metrics: When True, the job reads the latency samples
            DLSPS 2.0 exports to metrics-manager, if the server runs the
            DLStreamer `latency_tracer` (see ``dlsps2_latency_configured``).
            Defaults to False (no latency samples read).
        pinned_cpu_cores: Logical CPU ids the pipeline is pinned to on
            DLSPS 2.0. Empty (default) means no pinning.
    """

    output_mode: InternalOutputMode
    max_runtime: float
    metadata_mode: InternalMetadataMode
    enable_latency_metrics: bool = False
    pinned_cpu_cores: List[int] = field(default_factory=list)


@dataclass
class InternalPerformanceTestSpec:
    """
    Internal representation of a performance test request.

    Contains resolved pipeline information and validated configuration.

    Attributes:
        pipeline_performance_specs: List of resolved pipeline specs with stream counts.
        execution_config: Execution configuration for output and runtime.
        original_request: Original API request as serialized dict for summary endpoint.
    """

    pipeline_performance_specs: List[InternalPipelinePerformanceSpec]
    execution_config: InternalExecutionConfig
    original_request: Dict[str, Any]


@dataclass
class InternalDensityTestSpec:
    """
    Internal representation of a density test request.

    Contains resolved pipeline information and validated configuration.

    Attributes:
        fps_floor: Minimum acceptable FPS per stream.
        pipeline_density_specs: List of resolved pipeline specs. Each spec
            carries both ``stream_rate`` (used in classic density mode) and
            ``streams`` (set on one of two specs to switch into
            mixed-density mode).
        execution_config: Execution configuration for output and runtime.
        original_request: Original API request as serialized dict for summary endpoint.
    """

    fps_floor: int
    pipeline_density_specs: List[InternalPipelineDensitySpec]
    execution_config: InternalExecutionConfig
    original_request: Dict[str, Any]


@dataclass
class InternalPerformanceJobStatus:
    """
    Internal state of a single performance test job.

    Tracks timing, FPS metrics, stream counts, and output paths.
    Used by TestsManager to store job progress.

    The details list is cleared when the job transitions to a new state,
    then new entries related to the new state are appended.

    The streams_per_pipeline field uses InternalPipelineStreamSpec with
    pipeline IDs in the format:
        For VariantReference: "/pipelines/{pipeline_id}/variants/{variant_id}"
        For GraphInline: "__graph-{16-char-hash}"

    Attributes:
        id: Unique job identifier.
        request: Original API request as serialized dict (for summary endpoint).
        state: Current job state.
        start_time: Job start time in milliseconds since epoch.
        end_time: Job end time in milliseconds since epoch (None if running).
        details: List of human-readable messages for the current state. Cleared on state transition.
        total_fps: Total FPS across all streams.
        per_stream_fps: Average FPS per stream.
        min_stream_fps: FPS of the slowest stream, or None when the
            runner reports totals only.
        total_streams: Number of active streams.
        streams_per_pipeline: List of InternalPipelineStreamSpec with pipeline IDs and stream counts.
        video_output_paths: Mapping from pipeline ID to output file paths.
        live_stream_urls: Mapping from pipeline ID to live stream URL.
        latency_tracer_metrics: Last observed latency_tracer sample per
            stream, keyed by ``stream_id`` (``"{source_name}__{sink_name}"``).
            ``None`` when no latency samples were read: the job was executed
            with ``execution_config.enable_latency_metrics=False``, or the
            server runs without the latency tracer; an empty dict means
            samples were read but none arrived (e.g. the pipeline stopped
            before the server's first export).
        events: Most recent live pipeline events (oldest first), bounded.
    """

    id: str
    request: dict[str, Any]
    state: InternalTestJobState
    start_time: int
    end_time: int | None = None
    details: list[str] = field(default_factory=list)
    total_fps: float | None = None
    per_stream_fps: float | None = None
    min_stream_fps: float | None = None
    total_streams: int | None = None
    streams_per_pipeline: list[InternalPipelineStreamSpec] | None = None
    video_output_paths: dict[str, list[str]] | None = None
    live_stream_urls: dict[str, str] | None = None
    metadata_stream_urls: dict[str, list[str]] | None = None
    latency_tracer_metrics: dict[str, InternalLatencyMetrics] | None = None
    events: list[InternalPipelineEvent] = field(default_factory=list)


@dataclass
class InternalDensityJobStatus:
    """
    Internal state of a single density test job.

    Tracks timing, FPS metrics, stream counts, and output paths.
    Used by TestsManager to store job progress.

    Does not include live_stream_urls because density tests do not support
    live-streaming output mode.

    The details list is cleared when the job transitions to a new state,
    then new entries related to the new state are appended.

    The streams_per_pipeline field uses InternalPipelineStreamSpec with
    pipeline IDs in the format:
        For VariantReference: "/pipelines/{pipeline_id}/variants/{variant_id}"
        For GraphInline: "__graph-{16-char-hash}"

    Attributes:
        id: Unique job identifier.
        request: Original API request as serialized dict (for summary endpoint).
        state: Current job state.
        start_time: Job start time in milliseconds since epoch.
        end_time: Job end time in milliseconds since epoch (None if running).
        details: List of human-readable messages for the current state. Cleared on state transition.
        total_fps: Total FPS across all streams.
        per_stream_fps: Average FPS per stream.
        min_stream_fps: FPS of the slowest stream in the reported run, or
            None when the runner reports totals only.
        total_streams: Number of active streams.
        streams_per_pipeline: List of InternalPipelineStreamSpec with pipeline IDs and stream counts.
        video_output_paths: Mapping from pipeline ID to output file paths.
        latency_tracer_metrics: Last observed latency_tracer sample per
            stream, keyed by ``stream_id`` (``"{source_name}__{sink_name}"``).
            ``None`` when no latency samples were read: the job was executed
            with ``execution_config.enable_latency_metrics=False``, or the
            server runs without the latency tracer; an empty dict means
            samples were read but none arrived.
    """

    id: str
    request: dict[str, Any]
    state: InternalTestJobState
    start_time: int
    end_time: int | None = None
    details: list[str] = field(default_factory=list)
    total_fps: float | None = None
    per_stream_fps: float | None = None
    min_stream_fps: float | None = None
    total_streams: int | None = None
    streams_per_pipeline: list[InternalPipelineStreamSpec] | None = None
    video_output_paths: dict[str, list[str]] | None = None
    latency_tracer_metrics: dict[str, InternalLatencyMetrics] | None = None


@dataclass
class InternalPerformanceJobSummary:
    """
    Internal short summary of a performance test job.

    Contains only the job id and the original request dict.
    Used by TestsManager for summary queries. Converted to API
    PerformanceJobSummary in the route layer.

    Attributes:
        id: Job identifier.
        request: Original API request as serialized dict.
    """

    id: str
    request: Dict[str, Any]


@dataclass
class InternalDensityJobSummary:
    """
    Internal short summary of a density test job.

    Contains only the job id and the original request dict.
    Used by TestsManager for summary queries. Converted to API
    DensityJobSummary in the route layer.

    Attributes:
        id: Job identifier.
        request: Original API request as serialized dict.
    """

    id: str
    request: Dict[str, Any]


@dataclass
class InternalBenchmarkJobStatus:
    """
    Internal state of a benchmark-suite orchestration job.

    A benchmark job executes all test cases from one benchmark suite
    sequentially by invoking performance tests one-by-one.

    Attributes:
        id: Benchmark job identifier.
        suite_slug: Benchmark suite slug.
        suite_run_id: Primary key of BenchmarkSuiteRun row created for this job.
        state: Current benchmark job state.
        start_time: Job start time in milliseconds since epoch.
        end_time: Job end time in milliseconds since epoch (None if running).
        details: Human-readable details about current benchmark state.
        total_test_cases: Number of planned test cases.
        completed_test_cases: Number of finished test cases.
        current_test_case_run_id: Active BenchmarkTestCaseRun row id, if any.
        current_performance_job_id: Active underlying performance job id, if any.
    """

    id: str
    suite_slug: str
    suite_run_id: int
    state: InternalTestJobState
    start_time: int
    end_time: int | None = None
    details: list[str] = field(default_factory=list)
    total_test_cases: int = 0
    completed_test_cases: int = 0
    current_test_case_run_id: int | None = None
    current_performance_job_id: str | None = None


@dataclass
class InternalBenchmarkJobSummary:
    """
    Internal short summary of a benchmark orchestration job.

    Attributes:
        id: Benchmark job identifier.
        suite_slug: Benchmark suite slug.
        suite_run_id: Primary key of BenchmarkSuiteRun row.
    """

    id: str
    suite_slug: str
    suite_run_id: int


@dataclass
class InternalOptimizationJobStatus:
    """
    Internal state of a single optimization job.

    Tracks original and optimized pipeline graphs, timing, and results.
    Used by OptimizationManager to store job progress.

    Cancellation always results in FAILED state because partial optimization
    results are not useful.

    The details list is cleared when the job transitions to a new state,
    then new entries related to the new state are appended.

    Attributes:
        id: Job identifier.
        original_pipeline_graph: Original advanced view of the pipeline as Graph.
        original_pipeline_graph_simple: Original simple view of the pipeline as Graph.
        original_pipeline_description: Original GStreamer pipeline string.
        request: Original optimization request as internal type.
        state: Current job state.
        start_time: Job start time in milliseconds since epoch.
        type: Optimization type (PREPROCESS or OPTIMIZE), or None.
        end_time: Job end time in milliseconds since epoch (None if running).
        details: List of human-readable messages for the current state. Cleared on state transition.
        optimized_pipeline_graph: Optimized advanced view (None until completed).
        optimized_pipeline_graph_simple: Optimized simple view (None until completed).
        optimized_pipeline_description: Optimized GStreamer pipeline string (None until completed).
        total_fps: Measured FPS for optimized pipeline (None for PREPROCESS type).
    """

    id: str
    original_pipeline_graph: Graph
    original_pipeline_graph_simple: Graph
    original_pipeline_description: str
    request: InternalPipelineRequestOptimize
    state: InternalOptimizationJobState
    start_time: int
    type: InternalOptimizationType | None = None
    end_time: int | None = None
    details: list[str] = field(default_factory=list)
    optimized_pipeline_graph: Graph | None = None
    optimized_pipeline_graph_simple: Graph | None = None
    optimized_pipeline_description: str | None = None
    total_fps: float | None = None


@dataclass
class InternalOptimizationJobSummary:
    """
    Internal short summary of an optimization job.

    Contains only the job id and the original optimization request.
    Used by OptimizationManager for summary queries. Converted to API
    OptimizationJobSummary in the route layer.

    Attributes:
        id: Job identifier.
        request: Original optimization request as internal type.
    """

    id: str
    request: InternalPipelineRequestOptimize


@dataclass
class InternalValidationJobStatus:
    """
    Internal status of a single validation job.

    Contains timing, state, and validation results.
    Used by ValidationManager for status queries. Converted to API
    ValidationJobStatus in the route layer.

    The details list is cleared when the job transitions to a new state,
    then new entries related to the new state are appended.

    Attributes:
        id: Job identifier.
        start_time: Job start time in milliseconds since epoch.
        elapsed_time: Elapsed time in milliseconds.
        state: Current validation job state.
        details: List of human-readable messages for the current state. Cleared on state transition.
        is_valid: Final validation result (None until completed).
    """

    id: str
    start_time: int
    elapsed_time: int
    state: InternalValidationJobState
    details: list[str] = field(default_factory=list)
    is_valid: bool | None = None


@dataclass
class InternalValidationJobSummary:
    """
    Internal short summary of a validation job.

    Contains only the job id and the original validation request.
    Used by ValidationManager for summary queries. Converted to API
    ValidationJobSummary in the route layer.

    Attributes:
        id: Job identifier.
        request: Original validation request as internal type.
    """

    id: str
    request: InternalPipelineValidation


@dataclass
class InternalValidationJob:
    """
    Internal state of a single validation job.

    Tracks pipeline description, timing, and validation results.
    Used by ValidationManager to store job progress.

    The details list is cleared when the job transitions to a new state,
    then new entries related to the new state are appended.

    Attributes:
        id: Job identifier.
        request: Original validation request as internal type.
        pipeline_description: GStreamer launch string used for validation.
        state: Current validation job state.
        start_time: Job start time in milliseconds since epoch.
        end_time: Job end time in milliseconds since epoch (None if running).
        details: List of human-readable messages for the current state. Cleared on state transition.
        is_valid: Final validation result (None until completed).
    """

    id: str
    request: InternalPipelineValidation
    pipeline_description: str
    state: InternalValidationJobState
    start_time: int
    end_time: int | None = None
    details: list[str] = field(default_factory=list)
    is_valid: bool | None = None


@dataclass
class InternalV4L2FormatSize:
    """
    Single supported resolution with available frame rates for a V4L2 format.

    Attributes:
        width: Resolution width in pixels.
        height: Resolution height in pixels.
        fps_list: List of available frame rates for this resolution.
    """

    width: int
    height: int
    fps_list: List[float]


@dataclass
class InternalV4L2Format:
    """
    Single V4L2 pixel format with all supported resolutions and frame rates.

    Attributes:
        fourcc: Four-character code identifying the pixel format (e.g. "YUYV", "MJPG").
        sizes: List of supported resolutions with their available frame rates.
    """

    fourcc: str
    sizes: List[InternalV4L2FormatSize]


@dataclass
class InternalV4L2BestCapture:
    """
    Best capture configuration selected from available V4L2 formats.

    Attributes:
        fourcc: Selected pixel format four-character code.
        width: Selected resolution width in pixels.
        height: Selected resolution height in pixels.
        fps: Selected frame rate.
    """

    fourcc: str
    width: int
    height: int
    fps: float


@dataclass
class InternalUSBCameraDetails:
    """
    Internal USB camera details including the best capture configuration.

    Attributes:
        device_path: System device path (e.g. /dev/video0).
        best_capture: Best capture configuration selected by scoring algorithm.
    """

    device_path: str
    best_capture: Optional[InternalV4L2BestCapture] = None


@dataclass
class InternalCameraProfileInfo:
    """
    Internal ONVIF camera profile information.

    Attributes:
        name: Profile name.
        rtsp_url: RTSP stream URL.
        resolution: Video resolution (e.g. "1920x1080").
        encoding: Video encoding format (e.g. "H264", "MPEG4").
        framerate: Frame rate limit.
        bitrate: Bitrate limit.
    """

    name: str
    rtsp_url: Optional[str] = None
    resolution: Optional[str] = None
    encoding: Optional[str] = None
    framerate: Optional[int] = None
    bitrate: Optional[int] = None


@dataclass
class InternalNetworkCameraDetails:
    """
    Internal network camera details including ONVIF profiles.

    Attributes:
        ip: IP address of the camera.
        port: Port number for ONVIF communication.
        username: ONVIF username for authentication.
        password: ONVIF password for authentication.
        profiles: List of ONVIF profiles available on this camera.
        best_profile: Best profile selected by scoring algorithm.
    """

    ip: str
    port: int
    username: Optional[str] = None
    password: Optional[str] = None
    profiles: List[InternalCameraProfileInfo] = field(default_factory=list)
    best_profile: Optional[InternalCameraProfileInfo] = None


@dataclass
class InternalGigECapture:
    """
    Internal GigE Vision camera capture configuration (as currently set on the camera).

    Attributes:
        pixel_format: GenICam pixel format (e.g. "Mono8", "BayerRG8").
        width: Frame width in pixels.
        height: Frame height in pixels.
        fps: Acquisition frame rate.
    """

    pixel_format: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None


@dataclass
class InternalGigECameraDetails:
    """
    Internal GigE Vision camera details.

    Attributes:
        ip: IP address of the camera.
        vendor: Camera vendor name.
        model: Camera model name.
        serial: Camera serial number.
        current_capture: Capture configuration currently set on the camera.
    """

    ip: str
    vendor: Optional[str] = None
    model: Optional[str] = None
    serial: Optional[str] = None
    current_capture: Optional[InternalGigECapture] = None


@dataclass
class InternalCamera:
    """
    Internal camera device information supporting USB, network and GigE cameras.

    Attributes:
        device_id: Unique identifier for the camera.
        device_name: Human-readable camera name.
        device_type: Type of camera (USB, NETWORK or GIGE).
        details: Type-specific camera details.
    """

    device_id: str
    device_name: str
    device_type: InternalCameraType
    details: Union[
        InternalUSBCameraDetails,
        InternalNetworkCameraDetails,
        InternalGigECameraDetails,
    ]


@dataclass
class InternalModelPrecision:
    """
    Internal representation of a single model precision variant.

    Attributes:
        precision: Precision label (e.g. "FP32", "FP16", "INT8", "FP16-INT8", "INT4").
        model_path: Filesystem path to the model file (.xml) or, for genai
            models, a directory. Absolute path resolved against ``MODELS_PATH``.
    """

    precision: str
    model_path: str


@dataclass
class InternalModelVariant:
    """
    Internal representation of a single selectable model variant.

    A variant identifies one concrete (model, precision, model-proc)
    combination as exposed to the pipeline builder. Unlike
    ``InternalModelPrecision`` (which carries on-disk paths and is used
    for install-status / registry bookkeeping), this type is purely
    API-shaped and intentionally carries no filesystem paths.

    Attributes:
        name: Stable per-variant identifier (matches
            ``SupportedModel.name``, e.g. ``efficientnet-b0_INT8``).
        display_name: Human-readable variant label with precision
            suffix (and optional ``[model-proc: ...]``), suitable as a
            dropdown value in the pipeline builder.
        precision: Precision label of the variant.
        installed: Whether the underlying artefacts for this exact
            variant are present on disk. Used by the pipeline builder
            to filter the model dropdown to ready-to-use entries.
    """

    name: str
    display_name: str
    precision: str
    installed: bool = False


@dataclass
class InternalSupportedModel:
    """
    Internal representation of one model in the catalog
    (``vippet/models/*.yaml``, seeded into the DB at startup) enriched
    with runtime state (install status, recommendation).

    The route layer maps this into the API ``Model`` schema.

    Attributes:
        name: Unique internal identifier of the model.
        display_name: Human-readable name shown in the UI.
        category: Model category (classification/detection/genai/voice).
        source: Origin hub of the model (huggingface, ultralytics, ...).
        precisions: Internal precision records (with filesystem paths)
            used by the install-status / registry logic. **Not exposed
            via the API** — see ``variants`` for the API-facing list.
        variants: Selectable variants of the canonical model (one per
            precision and optional ``extra_model_procs`` entry). Used
            by the pipeline-builder dropdown.
        install_status: Current install status (installed / not_installed /
            installing / failed).
        used_by_pipelines: List of predefined-pipeline ids that reference
            this model. Empty list means the model is not recommended.
        default: Whether at least one predefined pipeline references this
            model (mirrors ``used_by_pipelines``; internal-only, not exposed via API).
        unsupported_devices: Comma-separated string of devices on which
            the model cannot run (e.g. "NPU"). ``None`` when no
            restrictions exist.
        download_request: Body fragment to POST to the model-download
            microservice in order to install this model. ``None`` when no
            automated download is wired up yet.
        description: Human-readable explanation of what the model
            detects/classifies. ``None`` when not provided in the YAML.
        link: URL of the model page on its upstream hub (currently only
            Hugging Face). ``None`` when not provided in the YAML.
        gated: Hugging Face gating mode (``"false"``, ``"auto"`` or
            ``"manual"``). ``None`` when unknown or not applicable.
        license: SPDX-style license identifier of the model (e.g.
            ``"AGPL-3.0"``). ``None`` when unknown.
    """

    name: str
    display_name: str
    category: InternalModelCategory | None
    source: InternalModelSource
    precisions: list[InternalModelPrecision]
    install_status: InternalModelInstallStatus
    variants: list[InternalModelVariant] = field(default_factory=list)
    used_by_pipelines: list[str] = field(default_factory=list)
    default: bool = False
    unsupported_devices: str | None = None
    download_request: dict[str, Any] | None = None
    description: str | None = None
    link: str | None = None
    gated: str | None = None
    license: str | None = None


@dataclass
class InternalModelUploadSpec:
    """
    Internal representation of a model upload request.

    Holds the validated multipart inputs that are forwarded to
    model-download together with the local-only ``category`` field used
    by vippet-app to track where the model can be used in the UI.

    Attributes:
        model_name: Canonical name the model should be registered under.
            Forwarded to model-download as the model name.
        category: Logical model category (classification/detection/genai).
        file_path: Absolute path to a temporary file on disk holding the
            uploaded model payload (vippet-app streams it to
            model-download).
        original_filename: Original filename provided by the client,
            kept only for logging.
        description: Optional human-readable explanation of what the
            model detects/classifies. ``None`` when not provided.
        license: Optional license identifier of the uploaded model.
            ``None`` when not provided.
    """

    model_name: str
    category: InternalModelCategory
    file_path: str
    original_filename: str
    description: str | None = None
    license: str | None = None


@dataclass
class InternalModelDownloadRequest:
    """
    Internal representation of a model download request.

    Attributes:
        name: Supported model name (must exist in the model catalog).
    """

    name: str


@dataclass
class InternalModelDownloadJobStatus:
    """
    Internal state of a single model download job.

    Mirrors the optimization/validation job pattern: no cancellation, jobs
    live in memory only. ``external_job_id`` is kept internal and is not
    exposed by the API.

    Attributes:
        id: Vippet-side job identifier.
        model_name: Name of the supported model being installed.
        source: Origin hub the model is being downloaded from.
        state: Current job state.
        start_time: Job start time in milliseconds since epoch.
        end_time: Job end time in milliseconds since epoch (None if running).
        details: Human-readable messages for the current state. Cleared on
            state transition.
        progress_message: Last status text reported by model-download
            (or by the local OMZ downloader).
        model_path: Absolute filesystem path to the installed model,
            populated only when the job completes successfully.
        external_job_id: Job id returned by the model-download microservice;
            not exposed via the API (internal only).
    """

    id: str
    model_name: str
    source: InternalModelSource
    state: InternalModelDownloadJobState
    start_time: int
    end_time: int | None = None
    details: list[str] = field(default_factory=list)
    progress_message: str | None = None
    model_path: str | None = None
    external_job_id: str | None = None


@dataclass
class InternalModelDownloadJobSummary:
    """
    Short summary of a model download job.

    Used by ``ModelManager`` for summary queries; converted to the API
    ``ModelDownloadJobSummary`` schema in the route layer.

    Attributes:
        id: Job identifier.
        model_name: Name of the supported model being installed.
        source: Origin hub the model is being downloaded from.
    """

    id: str
    model_name: str
    source: InternalModelSource
