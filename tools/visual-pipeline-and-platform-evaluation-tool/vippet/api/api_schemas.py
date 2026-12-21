# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Union, Literal

from enum import Enum
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cpu_topology import normalize_cpu_ids

_HUB_MODEL_NAME_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
# Geti model names are free-form labels, e.g. "YOLOX-Tiny (a08374ca)".
_GETI_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ ()-]{0,127}$")


def _is_valid_hub_model_name(name: str) -> bool:
    """Allow a plain model name or an ``owner/name`` hub repo id.

    Each segment must start with an alphanumeric character, which also
    rejects path-traversal segments (``.``, ``..``) and empty segments.
    """
    segments = name.split("/")
    return len(segments) <= 2 and all(
        _HUB_MODEL_NAME_SEGMENT_RE.match(segment) for segment in segments
    )


# # Enums based on OpenAPI schema
class PipelineSource(str, Enum):
    """
    **Source of a pipeline definition.**

    ## Values
    - `PREDEFINED` - Pipeline is predefined by the system
    - `USER_CREATED` - Pipeline was created by the user
    - `TEMPLATE` - Pipeline is a template

    ### Example
    ```json
    "USER_CREATED"
    ```
    """

    PREDEFINED = "PREDEFINED"
    USER_CREATED = "USER_CREATED"
    TEMPLATE = "TEMPLATE"


class PipelineType(str, Enum):
    """
    **Type of a pipeline definition.**

    ## Values
    - `vision` - Pipeline processes video/image data using GStreamer and DLStreamer
    - `time_series` - Pipeline processes time-series data using the Time Series Analytics Microservice

    ### Example
    ```json
    "vision"
    ```
    """

    VISION = "vision"
    TIME_SERIES = "time_series"


class AppStatus(str, Enum):
    """
    **Application status enum for tracking initialization progress.**

    ## Values
    - `STARTING` - Application is starting, no initialization yet
    - `INITIALIZING` - Application is initializing resources (e.g., loading videos)
    - `READY` - Application is fully initialized and ready to serve requests
    - `SHUTDOWN` - Application is shutting down

    ### Example
    ```json
    "ready"
    ```
    """

    STARTING = "starting"
    INITIALIZING = "initializing"
    READY = "ready"
    SHUTDOWN = "shutdown"


class TestJobState(str, Enum):
    """
    **Generic state of a long-running test job (performance or density).**

    ## Values
    - `RUNNING` - Job is still executing
    - `COMPLETED` - Job finished successfully
    - `FAILED` - Job finished unsuccessfully

    ### Example
    ```json
    "RUNNING"
    ```
    """

    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class AudioJobState(str, Enum):
    """
    **State of an asynchronous audio pipeline job.**

    ## Values
    - `RUNNING` - Speech conversion is in progress
    - `COMPLETED` - Job finished, including cancellation without a result
    - `FAILED` - Job execution failed
    """

    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class SpeechVoice(str, Enum):
    """
    **Supported voice for speech synthesis.**

    ## Values
    - `Ryan`
    - `Miles`
    - `Aaron`
    - `Nora`
    - `Elena`
    - `Kabir`
    - `Angus`
    """

    RYAN = "Ryan"
    MILES = "Miles"
    AARON = "Aaron"
    NORA = "Nora"
    ELENA = "Elena"
    KABIR = "Kabir"
    ANGUS = "Angus"


class TranscriptionResponse(BaseModel):
    """
    **Validated transcription returned by the speech-to-text service.**

    ## Attributes
    - `text` - Recognized text, limited to 16000 characters
    """

    text: str = Field(
        max_length=16000, description="Recognized speech, up to 16000 characters."
    )


class AudioPipelineDefaultsResponse(BaseModel):
    """
    **Default inputs supplied by an audio pipeline definition.**

    ## Attributes
    - `audio` - Optional bundled recording filename for speech-to-text
    - `language` - Optional transcription language code
    - `text` - Optional default text for speech synthesis
    - `voice` - Optional default synthesis voice
    - `model` - Optional default chatbot model name
    - `system_prompt` - Optional default chatbot system prompt
    - `temperature` - Optional default chatbot sampling temperature
    - `top_p` - Optional default chatbot nucleus sampling probability
    - `max_tokens` - Optional default chatbot response length limit
    - `embedding_model` - Optional default RAG embedding model name
    - `reranker_model` - Optional default RAG reranker model name
    - `stt_model` - Optional default Audio Chatbot speech-to-text model name
    - `tts_model` - Optional default Audio Chatbot text-to-speech model name
    - `tts_voice` - Optional default Audio Chatbot text-to-speech voice
    """

    model_config = ConfigDict(from_attributes=True)

    audio: str | None = Field(
        default=None,
        description="Default registered recording filename for transcription.",
    )
    language: str | None = Field(
        default=None, description="Default two-letter transcription language code."
    )
    text: str | None = Field(
        default=None, description="Default text for speech synthesis."
    )
    voice: str | None = Field(
        default=None, description="Default speech synthesis voice."
    )
    model: str | None = Field(default=None, description="Default chatbot model name.")
    system_prompt: str | None = Field(
        default=None, description="Default chatbot system prompt."
    )
    temperature: float | None = Field(
        default=None, description="Default chatbot sampling temperature."
    )
    top_p: float | None = Field(
        default=None, description="Default chatbot nucleus sampling probability."
    )
    max_tokens: int | None = Field(
        default=None, description="Default chatbot response length limit."
    )
    embedding_model: str | None = Field(
        default=None, description="Default RAG embedding model name."
    )
    reranker_model: str | None = Field(
        default=None, description="Default RAG reranker model name."
    )
    stt_model: str | None = Field(
        default=None, description="Default Audio Chatbot speech-to-text model name."
    )
    tts_model: str | None = Field(
        default=None, description="Default Audio Chatbot text-to-speech model name."
    )
    tts_voice: str | None = Field(
        default=None, description="Default Audio Chatbot text-to-speech voice."
    )


class AudioPipelineVariantResponse(BaseModel):
    """
    **Audio pipeline variant targeting a particular inference device.**

    ## Attributes
    - `id` - Variant identifier used when starting a run
    - `name` - Human-readable variant name
    - `device` - Target inference device: CPU, GPU, or NPU
    """

    model_config = ConfigDict(from_attributes=True)

    id: str = Field(description="Variant identifier used when starting a run.")
    name: str = Field(description="Human-readable variant name.")
    device: Literal["CPU", "GPU", "NPU"] = Field(description="Target inference device.")


class AudioPipelineResponse(BaseModel):
    """
    **Read-only audio pipeline definition exposed by the Voice catalog.**

    ## Attributes
    - `id` - Pipeline identifier used when starting a run
    - `name` - Human-readable pipeline name
    - `description` - Description of the speech conversion operation
    - `type` - Pipeline type, always `audio`
    - `operation` - `speech_to_text`, `text_to_speech`, `chatbot`, `rag` or
      `audio_chatbot`
    - `tags` - Tags used to categorize the pipeline
    - `thumbnail` - Optional Base64-encoded pipeline thumbnail
    - `required_models` - Names of models required by the pipeline
    - `variants` - Available device-specific execution variants
    - `defaults` - Default inputs (recording, text, voice or chatbot settings)
    """

    model_config = ConfigDict(from_attributes=True)

    id: str = Field(description="Pipeline identifier used when starting a run.")
    name: str = Field(description="Human-readable pipeline name.")
    description: str = Field(
        description="Description of the speech conversion operation."
    )
    type: Literal["audio"] = Field(description="Pipeline category, always audio.")
    operation: Literal[
        "speech_to_text", "text_to_speech", "chatbot", "rag", "audio_chatbot"
    ] = Field(description="Conversational AI operation.")
    tags: list[str] = Field(description="Tags used to categorize the pipeline.")
    thumbnail: str | None = Field(
        default=None, description="Optional Base64-encoded pipeline thumbnail."
    )
    required_models: list[str] = Field(
        description="Names of models required by the pipeline."
    )
    variants: list[AudioPipelineVariantResponse] = Field(
        description="Available device-specific execution variants."
    )
    defaults: AudioPipelineDefaultsResponse = Field(
        description="Default inputs supplied by the pipeline."
    )


class AudioPipelineJobStartResponse(BaseModel):
    """
    **Response returned when an audio pipeline run is accepted.**

    ## Attributes
    - `job_id` - Job identifier used to poll status and retrieve its result
    - `status` - Job state when the run was accepted

    ### Example
    ```json
    {"job_id": "audio-job-123", "status": "RUNNING"}
    ```
    """

    job_id: str = Field(
        description="Job identifier used to poll status and retrieve results."
    )
    status: AudioJobState = Field(description="Job state when the run was accepted.")


class AudioRecordingResponse(BaseModel):
    """
    **Bundled recording available as input to speech-to-text pipelines.**

    ## Attributes
    - `filename` - Registered recording filename
    - `duration_seconds` - Recording duration in seconds
    - `audio_url` - Public API URL for playing or downloading the recording
    """

    filename: str = Field(description="Registered WAV recording filename.")
    duration_seconds: float = Field(description="Recording duration in seconds.")
    audio_url: str = Field(
        description="Public API URL for playing or downloading the recording."
    )


class SampleAudioRecordingResponse(BaseModel):
    """
    **Allowlisted sample recording and its local download status.**

    ## Attributes
    - `filename` - Sample WAV filename
    - `gender` - Speaker gender reported by the sample catalog
    - `format` - Audio encoding description
    - `sample_rate` - Sample rate description
    - `description` - Description of the recorded speech
    - `downloaded` - Whether the sample is available locally
    """

    filename: str = Field(description="Allowlisted sample WAV filename.")
    gender: Literal["F", "M"] = Field(
        description="Speaker gender reported by the sample catalog."
    )
    format: str = Field(description="Audio encoding description.")
    sample_rate: str = Field(description="Sample rate description.")
    description: str = Field(description="Description of the recorded speech.")
    downloaded: bool = Field(description="Whether the sample is available locally.")


class AudioRecordingRunRequest(BaseModel):
    """
    **Request to transcribe a registered audio recording.**

    String values are trimmed and unknown fields are rejected.

    ## Attributes
    - `recording` - Registered recording filename, from 1 to 255 characters
    - `language` - Two-letter lowercase transcription language code

    ### Example
    ```json
    {"recording": "sample.wav", "language": "en"}
    ```
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    recording: str = Field(
        min_length=1, max_length=255, description="Registered recording filename."
    )
    language: str = Field(
        pattern=r"^[a-z]{2}$",
        description="Two-letter lowercase transcription language code.",
    )


class AudioPipelineRunRequest(BaseModel):
    """
    **Request to synthesize speech from text using an audio pipeline.**

    String values are trimmed and unknown fields are rejected.

    ## Attributes
    - `input` - Text to synthesize, from 1 to 200 characters
    - `voice` - Supported synthesis voice selected from `SpeechVoice`

    ### Example
    ```json
    {"input": "Hello world", "voice": "Ryan"}
    ```
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    input: str = Field(
        min_length=1,
        max_length=200,
        description="Text to synthesize, from 1 to 200 characters.",
    )
    voice: SpeechVoice = Field(
        description="Supported voice selected for speech synthesis."
    )


ChatDevice = Literal["CPU", "GPU", "NPU"]


class ChatModelResponse(BaseModel):
    """
    **OpenVINO LLM found under the models directory and servable by OVMS.**

    ## Attributes
    - `id` - Model directory relative to the models directory, used to select it
    - `name` - Model name derived from the directory layout
    - `precision` - Weight precision (for example `INT4`) or null when unknown
    - `source` - Where the model came from: `model-download` (exported or pulled
      for OVMS by the Model Download service), `huggingface` (Hugging Face hub
      snapshot downloaded by the Model Download service) or `other`
    """

    id: str = Field(description="Model directory relative to the models directory.")
    name: str = Field(description="Model name derived from the directory layout.")
    precision: str | None = Field(default=None, description="Weight precision.")
    source: Literal["model-download", "huggingface", "other"] = Field(
        description="Where the model files came from."
    )


class ChatServableState(str, Enum):
    """
    **State of an LLM servable in OpenVINO Model Server.**

    ## Values
    - `NOT_LOADED` - The model is not configured in OVMS
    - `LOADING` - OVMS is loading the model on the device
    - `AVAILABLE` - The model accepts chat requests
    - `FAILED` - OVMS failed to load the model
    - `UNAVAILABLE` - OVMS is not reachable
    """

    NOT_LOADED = "NOT_LOADED"
    LOADING = "LOADING"
    AVAILABLE = "AVAILABLE"
    FAILED = "FAILED"
    UNAVAILABLE = "UNAVAILABLE"


class ChatServableRequest(BaseModel):
    """
    **Model and device to serve in OpenVINO Model Server.**

    ## Attributes
    - `model_id` - `id` of a model returned by `GET /chat/models`
    - `device` - Inference device: CPU, GPU or NPU
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    model_id: str = Field(min_length=1, max_length=1024, description="Model id.")
    device: ChatDevice = Field(description="Inference device.")


class ChatServableStatusResponse(BaseModel):
    """
    **Status of the OVMS servable for a model and device.**

    ## Attributes
    - `model_id` - Model id
    - `device` - Inference device
    - `servable` - Servable name used in OVMS
    - `state` - Servable state
    - `error` - Error reported by OVMS, when any
    """

    model_id: str = Field(description="Model id.")
    device: ChatDevice = Field(description="Inference device.")
    servable: str = Field(description="Servable name used in OVMS.")
    state: ChatServableState = Field(description="Servable state.")
    error: str | None = Field(default=None, description="Error reported by OVMS.")


class ChatMessage(BaseModel):
    """
    **Single chat message.**

    ## Attributes
    - `role` - `system`, `user` or `assistant`
    - `content` - Message text, up to 32000 characters
    """

    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"] = Field(description="Author role.")
    content: str = Field(max_length=32000, description="Message text.")


class ChatCompletionRequest(BaseModel):
    """
    **Chat completion request served by OpenVINO Model Server.**

    The response is an OpenAI-compatible `text/event-stream` of
    `chat.completion.chunk` objects, ending with a usage chunk and `[DONE]`.

    ## Attributes
    - `model_id` - `id` of a model returned by `GET /chat/models`
    - `device` - Inference device the model was loaded on
    - `messages` - Conversation, oldest first
    - `temperature` - Sampling temperature, 0 to 2
    - `top_p` - Nucleus sampling probability, above 0 up to 1
    - `max_tokens` - Maximum number of generated tokens, 1 to 8192
    - `enable_thinking` - Let reasoning models (for example Qwen3) think first
    """

    model_config = ConfigDict(extra="forbid")

    model_id: str = Field(min_length=1, max_length=1024, description="Model id.")
    device: ChatDevice = Field(description="Inference device.")
    messages: list[ChatMessage] = Field(
        min_length=1, max_length=200, description="Conversation, oldest first."
    )
    temperature: float = Field(default=0.7, ge=0, le=2)
    top_p: float = Field(default=0.9, gt=0, le=1)
    max_tokens: int = Field(default=512, ge=1, le=8192)
    enable_thinking: bool = Field(default=False)


class RagModelsResponse(BaseModel):
    """
    **OpenVINO retrieval models found under the models directory.**

    ## Attributes
    - `embedding` - Text embedding models
    - `reranker` - Text reranking (cross-encoder) models
    """

    embedding: list[ChatModelResponse] = Field(description="Embedding models.")
    reranker: list[ChatModelResponse] = Field(description="Reranker models.")


class RagServablesRequest(BaseModel):
    """
    **Retrieval models to serve in OpenVINO Model Server.**

    ## Attributes
    - `embedding_model_id` - `id` of an embedding model from `GET /rag/models`
    - `reranker_model_id` - `id` of a reranker model, or null to skip reranking
    - `device` - Inference device for both models
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    embedding_model_id: str = Field(min_length=1, max_length=1024)
    reranker_model_id: str | None = Field(default=None, max_length=1024)
    device: ChatDevice = Field(description="Inference device.")


class RagServablesStatusResponse(BaseModel):
    """
    **Status of the retrieval servables in OVMS.**

    ## Attributes
    - `embedding` - Embedding servable status
    - `reranker` - Reranker servable status, or null when reranking is off
    """

    embedding: ChatServableStatusResponse
    reranker: ChatServableStatusResponse | None = None


class RagDocumentResponse(BaseModel):
    """
    **PDF document indexed for retrieval.**

    ## Attributes
    - `id` - Document identifier
    - `filename` - Uploaded file name
    - `pages` - Number of pages
    - `chunks` - Number of indexed text chunks
    - `embedding_model_id` - Embedding model used to index the document
    - `created_at` - Indexing time
    """

    id: str
    filename: str
    pages: int
    chunks: int
    embedding_model_id: str
    created_at: datetime


class RagCompletionRequest(ChatCompletionRequest):
    """
    **Chat completion grounded in the indexed documents.**

    The last user message is embedded, the `top_k` most similar chunks are
    retrieved, optionally reranked down to `top_n`, and added to the system
    prompt. The response is the OVMS completion stream, preceded by one
    `data: {"sources": [...], "timings": {...}}` event.

    ## Attributes
    Those of `ChatCompletionRequest`, plus:
    - `embedding_model_id` - Embedding model loaded with `POST /rag/servables`
    - `reranker_model_id` - Reranker model, or null to skip reranking
    - `retrieval_device` - Device of the retrieval servables
    - `top_k` - Chunks retrieved by vector search, 1 to 50
    - `top_n` - Chunks passed to the LLM, 1 to 20
    """

    embedding_model_id: str = Field(min_length=1, max_length=1024)
    reranker_model_id: str | None = Field(default=None, max_length=1024)
    retrieval_device: ChatDevice = Field(description="Retrieval device.")
    top_k: int = Field(default=8, ge=1, le=50)
    top_n: int = Field(default=3, ge=1, le=20)


class VoiceChatModelResponse(ChatModelResponse):
    """
    **OpenVINO voice model found under the models directory.**

    ## Attributes
    Those of `ChatModelResponse`, plus:
    - `voices` - Voices bundled with a text-to-speech model, empty otherwise
    """

    voices: list[str] = Field(default_factory=list, description="Bundled voices.")


class VoiceChatModelsResponse(BaseModel):
    """
    **OpenVINO voice models found under the models directory.**

    ## Attributes
    - `speech_to_text` - Whisper speech recognition models
    - `text_to_speech` - Kokoro or SpeechT5 speech synthesis models
    """

    speech_to_text: list[VoiceChatModelResponse]
    text_to_speech: list[VoiceChatModelResponse]


class VoiceChatServablesRequest(BaseModel):
    """
    **Voice models to serve in OpenVINO Model Server.**

    ## Attributes
    - `stt_model_id` - `id` of a speech-to-text model from `GET /voice-chat/models`
    - `tts_model_id` - `id` of a text-to-speech model from `GET /voice-chat/models`
    - `device` - Inference device for both models
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    stt_model_id: str = Field(min_length=1, max_length=1024)
    tts_model_id: str = Field(min_length=1, max_length=1024)
    device: ChatDevice = Field(description="Inference device.")


class VoiceChatServablesStatusResponse(BaseModel):
    """
    **Status of the voice servables in OVMS.**

    ## Attributes
    - `speech_to_text` - Speech-to-text servable status
    - `text_to_speech` - Text-to-speech servable status
    """

    speech_to_text: ChatServableStatusResponse
    text_to_speech: ChatServableStatusResponse


class VoiceChatTranscriptionResponse(BaseModel):
    """
    **Text recognized in a recording.**

    ## Attributes
    - `text` - Recognized text, up to 16000 characters
    """

    text: str = Field(max_length=16000, description="Recognized text.")


class VoiceChatSpeechRequest(BaseModel):
    """
    **Text to synthesize with the text-to-speech servable.**

    ## Attributes
    - `model_id` - Text-to-speech model loaded with `POST /voice-chat/servables`
    - `device` - Device of the text-to-speech servable
    - `input` - Text to speak, 1 to 4000 characters
    - `voice` - One of the model's `voices`, or null for the model default
    """

    model_config = ConfigDict(extra="forbid")

    model_id: str = Field(min_length=1, max_length=1024)
    device: ChatDevice = Field(description="Inference device.")
    input: str = Field(min_length=1, max_length=4000, description="Text to speak.")
    voice: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$", description="Voice name."
    )


class BenchmarkTestCaseRunStatus(str, Enum):
    """Status of a benchmark test-case run."""

    CREATED = "created"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


class OptimizationJobState(str, Enum):
    """
    **Generic state of an optimization job.**

    ## Values
    - `RUNNING` - Optimization is in progress
    - `COMPLETED` - Optimization finished successfully
    - `FAILED` - Optimization finished unsuccessfully

    ### Example
    ```json
    "RUNNING"
    ```
    """

    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ValidationJobState(str, Enum):
    """
    **Generic state of a validation job.**

    ## Values
    - `RUNNING` - Validation is in progress
    - `COMPLETED` - Validation finished successfully (pipeline is valid)
    - `FAILED` - Validation finished unsuccessfully (pipeline is invalid, or encountered an error)

    ### Example
    ```json
    "RUNNING"
    ```
    """

    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class DeviceType(str, Enum):
    """
    **High level type of hardware device.**

    ## Values
    - `DISCRETE` - Standalone accelerator board (for example a dedicated GPU)
    - `INTEGRATED` - Device integrated into CPU or SoC

    ### Example
    ```json
    "DISCRETE"
    ```
    """

    DISCRETE = "DISCRETE"
    INTEGRATED = "INTEGRATED"


class DeviceFamily(str, Enum):
    """
    **Hardware family of a device used for inference.**

    ## Values
    - `CPU` - Central Processing Unit
    - `GPU` - Graphics Processing Unit
    - `NPU` - Neural Processing Unit / AI accelerator

    ### Example
    ```json
    "CPU"
    ```
    """

    CPU = "CPU"
    GPU = "GPU"
    NPU = "NPU"


class ModelCategory(str, Enum):
    """
    **Model category for classification, detection, and other supported tasks.**

    ## Values
    - `IMAGE_CLASSIFICATION` - Image classification model
    - `OBJECT_DETECTION` - Object detection model
    - `IMAGE_SEGMENTATION` - Image segmentation model
    - `POSE_ESTIMATION` - Pose estimation model
    - `VISION_LANGUAGE_MODELS` - Vision-language model (for example VLM)
    - `LARGE_LANGUAGE_MODELS` - Large language model (text-only, for example LLM)
    - `AUTOMATIC_SPEECH_RECOGNITION` - Automatic speech recognition model
    - `TEXT_TO_SPEECH` - Text-to-speech synthesis model
    - `TEXT_EMBEDDING` - Text embedding model (for example for RAG retrieval)
    - `TEXT_RERANKING` - Text reranking (cross-encoder) model

    ### Example
    ```json
    "object_detection"
    ```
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


class OptimizationType(str, Enum):
    """
    **Type of optimization operation.**

    ## Values
    - `PREPROCESS` - Run only preprocessing
    - `OPTIMIZE` - Run full optimization with search/sampling

    ### Example
    ```json
    "optimize"
    ```
    """

    PREPROCESS = "preprocess"
    OPTIMIZE = "optimize"


class VideoSource(str, Enum):
    """
    **Origin of an input video file on disk.**

    ## Values
    - `AUTO` - Sample video downloaded on demand from `default_recordings.yaml`
      into `/videos/input/auto/`
    - `UPLOADED` - Video uploaded by the user via the
      `POST /videos/upload` endpoint into `/videos/input/uploaded/`

    ### Example
    ```json
    "uploaded"
    ```
    """

    AUTO = "auto"
    UPLOADED = "uploaded"


class VideoUploadErrorKind(str, Enum):
    """
    **Machine-readable reason why a video upload was rejected.**

    Returned in the `error` field of the `VideoUploadError` response body
    together with a human-readable `detail` message.

    ## Values
    - `MISSING_FILENAME` - The multipart part did not carry a filename.
    - `UNSUPPORTED_EXTENSION` - File extension is not in the allowed list.
    - `FILE_TOO_LARGE` - File size exceeds the configured maximum.
    - `UNSUPPORTED_CONTAINER` - Container format is not in the allowed list.
    - `UNSUPPORTED_CODEC` - Video codec is not in the allowed list.
    - `INVALID_VIDEO` - File cannot be opened as a video by OpenCV.
    - `FILE_EXISTS` - A video with the same filename is already present in
      either `auto/` or `uploaded/`.

    ### Example
    ```json
    "unsupported_codec"
    ```
    """

    MISSING_FILENAME = "missing_filename"
    UNSUPPORTED_EXTENSION = "unsupported_extension"
    FILE_TOO_LARGE = "file_too_large"
    UNSUPPORTED_CONTAINER = "unsupported_container"
    UNSUPPORTED_CODEC = "unsupported_codec"
    INVALID_VIDEO = "invalid_video"
    FILE_EXISTS = "file_exists"


class ImageUploadErrorKind(str, Enum):
    """
    **Machine-readable reason why an image archive upload was rejected.**

    Returned in the `error` field of the `ImageUploadError` response body
    together with a human-readable `detail` message. Mirrors the
    `VideoUploadErrorKind` enum used for video uploads.

    ## Values
    - `MISSING_FILENAME` - The multipart part did not carry a filename.
    - `UNSUPPORTED_ARCHIVE_FORMAT` - Archive extension is not in the
      allow-list.
    - `INVALID_ARCHIVE_NAME` - Archive filename sanitizes to an empty
      value or carries no supported archive extension.
    - `ARCHIVE_TOO_LARGE` - Archive request body exceeds the size cap.
    - `ARCHIVE_CORRUPTED` - Archive could not be opened or one image
      could not be decoded.
    - `ARCHIVE_CONTAINS_SUBDIRECTORIES` - Archive must contain only
      top-level files.
    - `ARCHIVE_CONTAINS_NO_IMAGES` - Archive does not contain any
      supported image files.
    - `ARCHIVE_MIXED_IMAGE_EXTENSIONS` - Archive contains images of
      more than one extension family.
    - `ARCHIVE_DISALLOWED_IMAGE_EXTENSION` - Archive contains a file
      with an extension outside the allow-list.
    - `ARCHIVE_MIXED_IMAGE_RESOLUTIONS` - Archive contains images that
      do not all share the same resolution.
    - `ARCHIVE_UNCOMPRESSED_TOO_LARGE` - Total uncompressed size of the
      archive exceeds the configured zip-bomb guard.
    - `IMAGE_SET_ALREADY_EXISTS` - An image set with the derived name
      already exists.
    - `UNSAFE_ARCHIVE_PATH` - Archive contains a member with a
      path-traversal attempt or a non-regular file entry.

    ### Example
    ```json
    "archive_contains_subdirectories"
    ```
    """

    MISSING_FILENAME = "missing_filename"
    UNSUPPORTED_ARCHIVE_FORMAT = "unsupported_archive_format"
    INVALID_ARCHIVE_NAME = "invalid_archive_name"
    ARCHIVE_TOO_LARGE = "archive_too_large"
    ARCHIVE_CORRUPTED = "archive_corrupted"
    ARCHIVE_CONTAINS_SUBDIRECTORIES = "archive_contains_subdirectories"
    ARCHIVE_CONTAINS_NO_IMAGES = "archive_contains_no_images"
    ARCHIVE_MIXED_IMAGE_EXTENSIONS = "archive_mixed_image_extensions"
    ARCHIVE_DISALLOWED_IMAGE_EXTENSION = "archive_disallowed_image_extension"
    ARCHIVE_MIXED_IMAGE_RESOLUTIONS = "archive_mixed_image_resolutions"
    ARCHIVE_UNCOMPRESSED_TOO_LARGE = "archive_uncompressed_too_large"
    IMAGE_SET_ALREADY_EXISTS = "image_set_already_exists"
    UNSAFE_ARCHIVE_PATH = "unsafe_archive_path"


class CameraType(str, Enum):
    """
    **Type of camera device.**

    ## Values
    - `USB` - USB camera connected directly to the system
    - `NETWORK` - Network camera accessible via IP protocols
    - `GIGE` - GigE Vision machine vision camera

    ### Example
    ```json
    "USB"
    ```
    """

    USB = "USB"
    NETWORK = "NETWORK"
    GIGE = "GIGE"


class HealthResponse(BaseModel):
    """
    **Response model for health endpoint.**

    Used by Docker healthcheck and monitoring systems to verify
    application health status.

    ## Attributes
    - `healthy` - True if application is healthy (not shutdown)

    ### Example
    ```json
    {
      "healthy": true
    }
    ```
    """

    healthy: bool


class StatusResponse(BaseModel):
    """
    **Response model for status endpoint.**

    Provides detailed information about application initialization state
    and readiness to serve requests.

    ## Attributes
    - `status` - Current application status (STARTING, INITIALIZING, READY, or SHUTDOWN)
    - `message` - Optional message describing current activity or initialization progress
    - `ready` - True if application is ready to serve API requests
    - `version` - Build version (image tag / release string) of the running application
    - `revision` - Git commit hash of the source tree the running image was built from, suffixed with "-dirty" if the working tree had uncommitted changes at build time (e.g. "a1b2c3d" or "a1b2c3d-dirty"); "unknown" if unavailable

    ### Example
    ```json
    {
      "status": "ready",
      "message": null,
      "ready": true,
      "version": "2026.3.0",
      "revision": "a1b2c3d"
    }
    ```
    """

    status: AppStatus
    message: Optional[str]
    ready: bool
    version: str
    revision: str


class Node(BaseModel):
    """
    **Single node in a generic pipeline graph.**

    ## Attributes
    - `id` - Node identifier, unique within a single graph
    - `type` - Element type, usually a framework-specific element name (e.g., GStreamer element)
    - `data` - Key/value properties for the element (e.g., element arguments or configuration)
      - Reserved key: `__node_kind__` - Optional internal discriminator for special node types. When equal to "caps", represents a GStreamer caps string (e.g., "video/x-raw,width=320,height=240") instead of a regular element. Stored in `data` to avoid breaking existing API contracts.
    """

    id: str
    type: str
    data: Dict[str, str]


class Edge(BaseModel):
    """
    **Directed connection between two nodes in a generic pipeline graph.**

    ## Attributes
    - `id` - Edge identifier, unique within a single graph
    - `source` - ID of the source node
    - `target` - ID of the target node
    """

    id: str
    source: str
    target: str


class MessageResponse(BaseModel):
    """
    **Generic message payload used as a simple response body.**

    This model is used mainly for non-2xx responses to provide a plain
    English description of what happened (error or informational status).

    ## Attributes
    - `message` - Human-readable error or status message

    ### Example
    ```json
    {
      "message": "Performance job job123 not found"
    }
    ```
    """

    message: str = Field(
        ...,
        description="Human-readable error or status message.",
        examples=[
            "Job job123 not found",
            "Unexpected error while discovering devices.",
        ],
    )


class PipelineCreationResponse(BaseModel):
    """
    **Response body returned after a new pipeline is created.**

    ## Attributes
    - `id` - Identifier of the created pipeline

    ### Example
    ```json
    {
      "id": "pipeline-a3f5d9e1"
    }
    ```
    """

    id: str


class PipelineDescription(BaseModel):
    """
    **Request or response body containing a GStreamer pipeline string.**

    The pipeline_description field contains a complete GStreamer launch line
    with elements separated by '!' symbols.

    ## Attributes
    - `pipeline_description` - Complete GStreamer pipeline string to be converted or executed (elements separated by '!')

    ### Example
    ```json
    {
      "pipeline_description": "filesrc location=input.mp4 ! decodebin ! videoconvert ! autovideosink"
    }
    ```
    """

    pipeline_description: str = Field(
        ...,
        description="GStreamer pipeline string with elements separated by '!'.",
        examples=["videotestsrc ! videoconvert ! autovideosink"],
    )


class PipelineGraph(BaseModel):
    """
    **Request or response body containing the structured pipeline graph.**

    This is a generic representation used by multiple endpoints
    (conversion, validation, optimization).

    ## Attributes
    - `cpu_pinning` - Logical CPU ids every stream of this graph is pinned to (empty uses test-level pinning)
    - `nodes` - List of graph nodes
    - `edges` - Directed connections between nodes
    """

    cpu_pinning: List[int] = Field(
        default_factory=list,
        description="Logical CPU ids every stream of this graph is pinned to. Empty uses test-level pinning.",
    )

    @field_validator("cpu_pinning", mode="before")
    @classmethod
    def _validate_cpu_pinning(cls, cpus: object) -> List[int]:
        """Reject non-int or negative CPU ids; de-duplicate and sort the rest."""
        return normalize_cpu_ids(cpus, "cpu_pinning")

    nodes: List[Node] = Field(
        ...,
        description="List of pipeline nodes.",
        examples=[
            [
                {"id": "0", "type": "videotestsrc", "data": {}},
                {"id": "1", "type": "videoconvert", "data": {}},
                {"id": "2", "type": "autovideosink", "data": {}},
            ]
        ],
    )
    edges: List[Edge] = Field(
        ...,
        description="List of directed edges between nodes.",
        examples=[
            [
                {"id": "0", "source": "0", "target": "1"},
                {"id": "1", "source": "1", "target": "2"},
            ]
        ],
    )


class Variant(BaseModel):
    """
    **Single variant of a pipeline for different hardware targets.**

    ## Attributes
    - `id` - Unique variant identifier generated by the backend (not used when creating or updating variants)
    - `name` - Variant name (e.g., "CPU", "GPU", "NPU")
    - `read_only` - Whether the variant is read-only (defaults to false, can only be true for PREDEFINED pipeline variants)
    - `pipeline_graph` - Advanced graph representation for this variant
    - `pipeline_graph_simple` - Simplified graph representation for this variant
    - `media_only` - Whether the advanced graph only decodes media without inference (set by backend only)
    - `created_at` - Creation timestamp as UTC datetime (set by backend only, not modifiable via API)
    - `modified_at` - Last modification timestamp as UTC datetime (updated when variant is modified, set by backend only)
    """

    id: str = Field(
        ...,
        description="Unique variant identifier generated by the backend.",
    )
    name: str = Field(
        ...,
        min_length=1,
        description="Variant name identifying the hardware target.",
        examples=["CPU", "GPU", "NPU"],
    )
    read_only: bool = Field(
        default=False,
        description="Whether the variant is read-only. Can only be true for PREDEFINED or TEMPLATE pipelines.",
    )
    pipeline_graph: PipelineGraph = Field(
        ...,
        description="Advanced graph view with all pipeline elements for this variant.",
    )
    pipeline_graph_simple: PipelineGraph = Field(
        ...,
        description="Simplified graph view for this variant.",
    )
    media_only: bool = Field(
        default=False,
        description="Whether the advanced graph only decodes media (decodebin3) without inference elements. Pinned media-only graphs decode on VDBox. Set by backend only.",
    )
    created_at: datetime = Field(
        ...,
        description="Creation timestamp as UTC datetime. Set by backend only.",
    )
    modified_at: datetime = Field(
        ...,
        description="Last modification timestamp as UTC datetime. Set by backend only.",
    )


class VariantCreate(BaseModel):
    """
    **Input model for creating a new variant.**

    The id and read_only fields are not included as they are
    generated/set by the backend.

    ## Attributes
    - `name` - Variant name (required, non-empty)
    - `pipeline_graph` - Advanced graph representation (required)
    - `pipeline_graph_simple` - Simplified graph representation (required)
    """

    name: str = Field(
        ...,
        min_length=1,
        description="Variant name identifying the hardware target.",
        examples=["CPU", "GPU", "NPU"],
    )
    pipeline_graph: PipelineGraph = Field(
        ...,
        description="Advanced graph view with all pipeline elements for this variant.",
    )
    pipeline_graph_simple: PipelineGraph = Field(
        ...,
        description="Simplified graph view for this variant.",
    )


class VariantUpdate(BaseModel):
    """
    **Input model for updating an existing variant.**

    All fields are optional, but at least one must be provided.
    Only one of pipeline_graph or pipeline_graph_simple can be provided per request.
    String fields (name) must be non-empty after trimming whitespace.

    Validation is performed in model_validator to fail fast on invalid input.

    ## Attributes
    - `name` - Optional new variant name (non-empty after trim if provided)
    - `pipeline_graph` - Optional advanced graph (mutually exclusive with pipeline_graph_simple)
    - `pipeline_graph_simple` - Optional simplified graph (mutually exclusive with pipeline_graph)
    """

    name: Optional[str] = Field(
        default=None,
        min_length=1,
        description="New variant name.",
    )
    pipeline_graph: Optional[PipelineGraph] = Field(
        default=None,
        description="New advanced graph (mutually exclusive with pipeline_graph_simple).",
    )
    pipeline_graph_simple: Optional[PipelineGraph] = Field(
        default=None,
        description="New simplified graph (mutually exclusive with pipeline_graph).",
    )

    @model_validator(mode="after")
    def validate_update_fields(self):
        """Ensure at least one field is provided, graphs are exclusive, and strings are non-empty after trim."""
        # Ensure that both graphs are not provided together
        if self.pipeline_graph is not None and self.pipeline_graph_simple is not None:
            raise ValueError(
                "Cannot provide both 'pipeline_graph' and 'pipeline_graph_simple' in the same request."
            )

        # Ensure at least one field is provided
        if (
            self.name is None
            and self.pipeline_graph is None
            and self.pipeline_graph_simple is None
        ):
            raise ValueError(
                "At least one of 'name', 'pipeline_graph', or 'pipeline_graph_simple' must be provided."
            )

        # Check that string fields are non-empty after trim
        if self.name is not None and self.name.strip() == "":
            raise ValueError("Field 'name' must not be empty.")

        return self


class PipelineGraphResponse(BaseModel):
    """
    **Response body containing both advanced and simple views of a pipeline graph.**

    Used by the /convert/to-graph endpoint to return both representations
    at once.

    ## Attributes
    - `pipeline_graph` - Advanced view with all technical elements including queues, converters, caps nodes, and other plumbing elements. Contains the complete pipeline structure as parsed from the pipeline description
    - `pipeline_graph_simple` - Simplified view showing only meaningful elements such as sources, inference nodes (gva*), and sinks. Technical plumbing elements are hidden and edges are reconnected to show direct connections between visible nodes

    ### Example
    ```json
    {
      "pipeline_graph": {
        "nodes": [
          {"id": "0", "type": "filesrc", "data": {"location": "input.mp4"}},
          {"id": "1", "type": "decodebin", "data": {}},
          {"id": "2", "type": "queue", "data": {}},
          {"id": "3", "type": "gvadetect", "data": {"model": "yolo"}},
          {"id": "4", "type": "fakesink", "data": {}}
        ],
        "edges": [
          {"id": "0", "source": "0", "target": "1"},
          {"id": "1", "source": "1", "target": "2"},
          {"id": "2", "source": "2", "target": "3"},
          {"id": "3", "source": "3", "target": "4"}
        ]
      },
      "pipeline_graph_simple": {
        "nodes": [
          {"id": "0", "type": "filesrc", "data": {"location": "input.mp4"}},
          {"id": "3", "type": "gvadetect", "data": {"model": "yolo"}},
          {"id": "4", "type": "fakesink", "data": {}}
        ],
        "edges": [
          {"id": "0", "source": "0", "target": "3"},
          {"id": "1", "source": "3", "target": "4"}
        ]
      }
    }
    ```
    """

    pipeline_graph: PipelineGraph = Field(
        ...,
        description="Advanced graph view with all pipeline elements including technical plumbing.",
    )
    pipeline_graph_simple: PipelineGraph = Field(
        ...,
        description="Simplified graph view showing only sources, inference nodes, and sinks.",
    )


class VariantReference(BaseModel):
    """
    **Reference to an existing pipeline variant by IDs.**

    Used when specifying a pipeline for tests by referencing an existing
    stored variant instead of providing an inline graph.

    ## Attributes
    - `source` - Discriminator field, always "variant" for this type
    - `pipeline_id` - ID of the pipeline containing the variant
    - `variant_id` - ID of the variant to use

    ### Example
    ```json
    {
      "source": "variant",
      "pipeline_id": "pipeline-a3f5d9e1",
      "variant_id": "variant-abc123"
    }
    ```
    """

    source: Literal["variant"] = "variant"
    pipeline_id: str = Field(
        ...,
        description="ID of the pipeline containing the variant.",
        examples=["pipeline-a3f5d9e1"],
    )
    variant_id: str = Field(
        ...,
        description="ID of the variant within the pipeline.",
        examples=["variant-abc123"],
    )


class GraphInline(BaseModel):
    """
    **Inline pipeline graph definition.**

    Used when specifying a pipeline for tests by providing the graph
    directly instead of referencing an existing variant.

    ## Attributes
    - `source` - Discriminator field, always "graph" for this type
    - `pipeline_graph` - Complete pipeline graph to use
    - `graph_id` - Optional custom identifier for this inline graph (if provided, used instead of generating a hash-based ID; must be URL-safe with only lowercase letters, numbers, and dashes; if not provided, synthetic ID generated from graph content hash)

    ### Example (without graph_id - uses generated hash)
    ```json
    {
      "source": "graph",
      "pipeline_graph": {
        "nodes": [...],
        "edges": [...]
      }
    }
    ```

    ### Example (with custom graph_id)
    ```json
    {
      "source": "graph",
      "graph_id": "my-custom-pipeline",
      "pipeline_graph": {
        "nodes": [...],
        "edges": [...]
      }
    }
    ```
    """

    source: Literal["graph"] = "graph"
    graph_id: Optional[str] = Field(
        default=None,
        description="Optional custom identifier for inline graph. Must be URL-safe.",
        examples=["my-custom-pipeline", "detection-gpu-v2"],
    )
    pipeline_graph: PipelineGraph = Field(
        ...,
        description="Inline pipeline graph to use for the test.",
    )


class PipelineDescriptionSource(BaseModel):
    """
    **Pipeline source from GStreamer pipeline description string.**

    Used when specifying a pipeline for tests by providing a GStreamer
    pipeline description string that will be parsed into a graph.

    ## Attributes
    - `source` - Discriminator field, always "description" for this type
    - `pipeline_description` - GStreamer pipeline string with elements separated by '!' (must be non-empty)
    - `description_id` - Optional custom identifier for this pipeline description (if provided, used instead of generating a hash-based ID; must be URL-safe with only lowercase letters, numbers, and dashes; if not provided, synthetic ID generated from description content hash)

    ### Example (without description_id - uses generated hash)
    ```json
    {
      "source": "description",
      "pipeline_description": "videotestsrc ! videoconvert ! fakesink"
    }
    ```

    ### Example (with custom description_id)
    ```json
    {
      "source": "description",
      "description_id": "my-test-pipeline",
      "pipeline_description": "videotestsrc ! videoconvert ! fakesink"
    }
    ```
    """

    source: Literal["description"] = "description"
    pipeline_description: str = Field(
        ...,
        min_length=1,
        description="GStreamer pipeline string with elements separated by '!'.",
        examples=["videotestsrc ! videoconvert ! fakesink"],
    )
    description_id: Optional[str] = Field(
        default=None,
        description="Optional custom identifier for pipeline description. Must be URL-safe.",
        examples=["my-test-pipeline", "detection-cpu-v1"],
    )


# Discriminated union for graph source
GraphSource = Union[VariantReference, GraphInline, PipelineDescriptionSource]


class PipelineStreamSpec(BaseModel):
    """
    **Simple representation of pipeline stream count with pipeline identifier.**

    Used in test job results to report which pipelines were executed and how many
    streams were allocated to each.

    The id field format depends on the pipeline source:
    - For variant reference: "/pipelines/{pipeline_id}/variants/{variant_id}"
    - For inline graph: "__graph-{16-char-hash}"

    ## Attributes
    - `id` - Pipeline identifier (either variant path or synthetic graph ID)
    - `streams` - Number of streams allocated to this pipeline

    ### Example (Variant reference)
    ```json
    {
      "id": "/pipelines/pipeline-a3f5d9e1/variants/variant-abc123",
      "streams": 4
    }
    ```

    ### Example (Inline graph)
    ```json
    {
      "id": "__graph-1a2b3c4d5e6f7g8h",
      "streams": 2
    }
    ```
    """

    id: str = Field(
        ...,
        description="Pipeline identifier - variant path or synthetic graph ID.",
        examples=[
            "/pipelines/pipeline-a3f5d9e1/variants/variant-abc123",
            "__graph-1a2b3c4d5e6f7g8h",
        ],
    )
    streams: int = Field(
        ...,
        ge=0,
        description="Number of streams allocated to this pipeline.",
        examples=[4],
    )
    streams_ids: list[str] = Field(
        default_factory=list,
        description=(
            "Stable, stream-unique identifiers for every stream started "
            "by this pipeline, in the order streams were created. Each "
            "entry has the format `{source_name}__{sink_name}` where "
            "both parts are the GStreamer `name` properties applied to "
            "the main source and main sink of the stream. These ids are "
            "also the keys used in the job's `latency_tracer_metrics` "
            "map. The length always equals `streams`."
        ),
        examples=[["src_p0_s0_0_0__sink_p0_s0_0_0"]],
    )


class PipelinePerformanceSpec(BaseModel):
    """
    **Per-pipeline configuration for performance and density tests.**

    The pipeline can be specified in two ways:
    - `variant` - Reference to an existing pipeline variant by pipeline_id and variant_id
    - `graph` - Inline pipeline graph provided directly

    ## Attributes
    - `pipeline` - Graph source (either a reference to existing variant or inline graph; discriminated by 'source' field: \"variant\" or \"graph\")
    - `streams` - Number of parallel streams to run for this pipeline

    ### Example (Variant reference)
    ```json
    {
      "pipeline": {
        "source": "variant",
        "pipeline_id": "pipeline-a3f5d9e1",
        "variant_id": "variant-abc123"
      },
      "streams": 4
    }
    ```

    ### Example (Inline graph)
    ```json
    {
      "pipeline": {
        "source": "graph",
        "pipeline_graph": {
          "nodes": [...],
          "edges": [...]
        }
      },
      "streams": 4
    }
    ```
    """

    pipeline: GraphSource = Field(
        ...,
        discriminator="source",
        description="Graph source - either a reference to existing variant or inline graph.",
    )
    streams: int = Field(
        default=1,
        ge=0,
        description="Number of parallel streams for this pipeline.",
        examples=[1, 4, 16],
    )


class PipelineDensitySpec(BaseModel):
    """
    **Per-pipeline configuration for density tests.**

    The pipeline can be specified in two ways:
    - `variant` - Reference to an existing pipeline variant by pipeline_id and variant_id
    - `graph` - Inline pipeline graph provided directly

    Used in DensityTestSpec to describe how streams are assigned to each
    pipeline. The schema supports two modes, selected automatically based
    on whether the optional `streams` field is provided:

    ## Modes

    ### Classic density (default)
    All specs omit `streams`. The benchmark searches for the maximum
    total stream count that still meets ``fps_floor`` and splits it
    between pipelines using ``stream_rate`` ratios (must sum to 100).

    ### Mixed density
    Exactly one of two specs sets `streams` to a fixed value. The
    pipeline with `streams` is pinned to that count; the other pipeline
    is the one the benchmark increments (using the same exponential +
    bisection search as classic density). ``stream_rate`` is ignored in
    this mode.

    ## Attributes
    - `pipeline` - Graph source (either a reference to existing variant or inline graph; discriminated by 'source' field: \"variant\" or \"graph\")
    - `stream_rate` - Relative share of total streams for this pipeline expressed as percentage (classic mode only; all stream_rate values must sum to 100)
    - `streams` - Fixed input stream count for this pipeline (mixed-density mode). When set on one of exactly two specs, the other spec is incremented by the benchmark algorithm.

    ### Example (Variant reference, classic mode)
    ```json
    {
      "pipeline": {
        "source": "variant",
        "pipeline_id": "pipeline-a3f5d9e1",
        "variant_id": "variant-abc123"
      },
      "stream_rate": 50
    }
    ```

    ### Example (Inline graph, classic mode)
    ```json
    {
      "pipeline": {
        "source": "graph",
        "pipeline_graph": {
          "nodes": [...],
          "edges": [...]
        }
      },
      "stream_rate": 50
    }
    ```

    ### Example (Mixed density - this spec is the fixed pipeline)
    ```json
    {
      "pipeline": {
        "source": "variant",
        "pipeline_id": "pipeline-a3f5d9e1",
        "variant_id": "variant-abc123"
      },
      "streams": 4
    }
    ```
    """

    pipeline: GraphSource = Field(
        ...,
        discriminator="source",
        description="Graph source - either a reference to existing variant or inline graph.",
    )
    stream_rate: int = Field(
        default=100,
        ge=0,
        description=(
            "Relative share of total streams for this pipeline (percentage). "
            "Used only in classic density mode (when no spec sets 'streams'). "
            "Ignored in mixed-density mode."
        ),
        examples=[50],
    )
    streams: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Fixed input stream count for this pipeline. When set on exactly "
            "one of two specs, the request switches to mixed-density mode: "
            "this pipeline is pinned to 'streams' and the other pipeline is "
            "incremented by the benchmark algorithm. Leave unset for classic "
            "density mode."
        ),
        examples=[4],
    )


class Pipeline(BaseModel):
    """
    **Full pipeline definition exposed by the pipelines API.**

    ## Attributes
    - `id` - Unique pipeline identifier generated by the backend
    - `name` - Logical pipeline name
    - `description` - Human-readable text describing what the pipeline does
    - `source` - Origin of the pipeline (PREDEFINED or USER_CREATED)
    - `tags` - List of tags for categorizing the pipeline
    - `variants` - List of pipeline variants for different hardware targets (each variant has its own pipeline_graph and pipeline_graph_simple)
    - `thumbnail` - Base64-encoded image for pipeline preview (only available for PREDEFINED pipelines with valid thumbnail file; redacted when printing)
    - `created_at` - Creation timestamp as UTC datetime (set by backend only, not modifiable via API)
    - `modified_at` - Last modification timestamp as UTC datetime (updated when pipeline or its variants are modified; set by backend only)

    ### Example
    ```json
    {
      "id": "pipeline-a3f5d9e1",
      "name": "vehicle-detection",
      "description": "Simple vehicle detection pipeline",
      "source": "USER_CREATED",
      "tags": ["detection", "vehicle"],
      "variants": [
        {
          "id": "variant-1",
          "name": "CPU",
          "read_only": false,
          "pipeline_graph": {...},
          "pipeline_graph_simple": {...},
          "created_at": "2026-02-05T14:30:45.123000+00:00",
          "modified_at": "2026-02-05T14:30:45.123000+00:00"
        }
      ],
      "thumbnail": null,
      "created_at": "2026-02-05T14:30:45.123000+00:00",
      "modified_at": "2026-02-05T14:30:45.123000+00:00"
    }
    ```
    """

    id: str
    name: str
    description: str
    source: PipelineSource
    type: PipelineType = Field(
        default=PipelineType.VISION,
        description="Pipeline type: 'vision' for video/image pipelines, 'time_series' for time-series analytics pipelines.",
    )
    tags: List[str] = Field(
        default=[],
        description="List of tags for categorizing the pipeline.",
    )
    variants: List[Variant] = Field(
        ...,
        min_length=1,
        description="List of pipeline variants for different hardware targets.",
    )
    thumbnail: Optional[str] = Field(
        default=None,
        repr=False,
        description="Base64-encoded thumbnail image. Only for PREDEFINED pipelines. Redacted in logs.",
    )
    created_at: datetime = Field(
        ...,
        description="Creation timestamp as UTC datetime. Set by backend only.",
    )
    modified_at: datetime = Field(
        ...,
        description="Last modification timestamp as UTC datetime. Set by backend only.",
    )


class PipelineDefinition(BaseModel):
    """
    **Input model used to create a new pipeline via the API.**

    ## Attributes
    - `name` - Non-empty pipeline name
    - `description` - Non-empty human-readable text describing what the pipeline does
    - `source` - Pipeline source (for create endpoint this value is overwritten to USER_CREATED)
    - `tags` - List of tags for categorizing the pipeline
    - `variants` - List of pipeline variants for different hardware targets (each variant requires name, pipeline_graph, and pipeline_graph_simple)

    ### Example
    ```json
    {
      "name": "vehicle-detection",
      "description": "Simple vehicle detection pipeline",
      "tags": ["detection", "vehicle"],
      "variants": [
        {
          "name": "CPU",
          "pipeline_graph": {...},
          "pipeline_graph_simple": {...}
        }
      ]
    }
    ```
    """

    name: str = Field(..., min_length=1, description="Non-empty pipeline name.")
    description: str = Field(
        ...,
        min_length=1,
        description="Non-empty human-readable text describing what the pipeline does.",
    )
    source: PipelineSource = PipelineSource.USER_CREATED
    type: PipelineType = Field(
        default=PipelineType.VISION,
        description="Pipeline type: 'vision' for video/image pipelines, 'time_series' for time-series analytics pipelines.",
    )
    tags: List[str] = Field(
        default=[],
        description="List of tags for categorizing the pipeline.",
    )
    variants: List[VariantCreate] = Field(
        ...,
        min_length=1,
        description="List of pipeline variants for different hardware targets.",
    )


class PipelineUpdate(BaseModel):
    """
    **Partial update model for an existing pipeline.**

    All fields are optional, but at least one must be provided when calling
    the update endpoint. String fields (name, description) must be non-empty
    after trimming whitespace.

    Validation is performed in model_validator to fail fast on invalid input.

    ## Attributes
    - `name` - Optional new pipeline name (non-empty after trim if provided)
    - `description` - Optional new human-readable text describing what the pipeline does (non-empty after trim if provided)
    - `tags` - Optional list of tags (if provided, can be empty)

    ### Example
    ```json
    {
      "description": "Updated pipeline with better preprocessing",
      "tags": ["updated", "v2"]
    }
    ```
    """

    name: Optional[str] = None
    description: Optional[str] = None
    tags: Optional[List[str]] = None

    @model_validator(mode="after")
    def validate_update_fields(self):
        """Ensure at least one field is provided and strings are non-empty after trim."""
        # Check that at least one field is provided
        if self.name is None and self.description is None and self.tags is None:
            raise ValueError(
                "At least one of 'name', 'description', or 'tags' must be provided."
            )

        # Check that string fields are non-empty after trim
        if self.name is not None and self.name.strip() == "":
            raise ValueError("Field 'name' must not be empty.")

        if self.description is not None and self.description.strip() == "":
            raise ValueError("Field 'description' must not be empty.")

        return self


class PipelineValidation(BaseModel):
    """
    **Request body for pipeline validation.**

    ## Attributes
    - `pipeline_graph` - Structured graph representation of the pipeline
    - `parameters` - Optional parameter set for validation (e.g., `{"max-runtime": 10}`)

    ### Example
    ```json
    {
      "pipeline_graph": {
        "nodes": [...],
        "edges": [...]
      },
      "parameters": {
        "max-runtime": 10
      }
    }
    ```
    """

    pipeline_graph: PipelineGraph
    parameters: Optional[Dict[str, Any]] = Field(
        default=None, examples=[{"max-runtime": 10}]
    )


class ValidationJobResponse(BaseModel):
    """
    **Simple envelope with a new validation job identifier.**

    Used as response body when a validation job is created.

    ## Attributes
    - `job_id` - Identifier of the created validation job

    ### Example
    ```json
    {
      "job_id": "val001"
    }
    ```
    """

    job_id: str = Field(
        ...,
        description="Identifier of the created validation job.",
        examples=["val001"],
    )


class PipelineRequestOptimize(BaseModel):
    """
    **Request body for starting a pipeline optimization job.**

    ## Attributes
    - `type` - Optimization type: `preprocess` (run only preprocessing) or `optimize` (run full optimization with search/sampling)
    - `parameters` - Optional dictionary with optimizer-specific settings

    ### Example
    ```json
    {
      "type": "optimize",
      "parameters": {
        "search_duration": 300,
        "sample_duration": 10
      }
    }
    ```
    """

    type: OptimizationType
    parameters: Optional[Dict[str, Any]]


class OutputMode(str, Enum):
    """
    **Mode for pipeline output generation.**

    ## Values
    - `DISABLED` - No output generation (default)
    - `FILE` - Save output to file
    - `LIVE_STREAM` - Stream output live to media server

    ### Example
    ```json
    "disabled"
    ```
    """

    DISABLED = "disabled"
    FILE = "file"
    LIVE_STREAM = "live_stream"


class MetadataMode(str, Enum):
    """
    **Mode for pipeline metadata publishing via gvametapublish elements.**

    Controls whether and how inference metadata produced by `gvametapublish`
    elements in the pipeline is published.

    ## Values
    - `DISABLED` - No metadata file paths are injected; gvametapublish elements remain unchanged (default)
    - `FILE` - gvametapublish elements write JSON-Lines metadata, available via SSE endpoints

    ### Example
    ```json
    "file"
    ```
    """

    DISABLED = "disabled"
    FILE = "file"


class ExecutionConfig(BaseModel):
    """
    **Configuration for pipeline execution behavior.**

    This configuration controls output generation, runtime limits,
    and metadata publishing for test pipelines.

    ## Attributes
    - `output_mode` - Mode for pipeline output generation:
      - `disabled` - No output (fakesink remains, default)
      - `file` - Save video to file (only allowed with max_runtime=0)
      - `live_stream` - Stream output live to media server
    - `max_runtime` - Maximum runtime in seconds for the pipeline:
      - 0: Run until natural completion (EOS), no time limit (default)
      - >0: Stop pipeline after this duration, with looping if EOS comes early (only allowed with output_mode=disabled or output_mode=live_stream)
      - <0: Not allowed (will be rejected)
    - `metadata_mode` - Mode for metadata publishing via `gvametapublish` elements present in the pipeline:
      - `disabled` - No metadata file paths are injected; gvametapublish elements remain unchanged (default)
      - `file` - gvametapublish elements write JSON-Lines metadata, available via SSE endpoints
    - `pinned_cpu_cores` - Logical CPU ids (as reported by `GET /devices` in `cpu_topology.cores[].cpu`)
      the GStreamer subprocess is restricted to. Empty list (default) means no pinning — the
      pipeline may use every CPU available to the service.

    ### Example (disabled output, no runtime limit)
    ```json
    {
      "output_mode": "disabled",
      "max_runtime": 0
    }
    ```

    ### Example (save to file, run until EOS)
    ```json
    {
      "output_mode": "file",
      "max_runtime": 0
    }
    ```

    ### Example (live streaming with 60 second limit)
    ```json
    {
      "output_mode": "live_stream",
      "max_runtime": 60
    }
    ```

    ### Example (metadata publishing to file)
    ```json
    {
      "output_mode": "disabled",
      "max_runtime": 0,
      "metadata_mode": "file"
    }
    ```

    ### Example (pinned to the first four logical CPUs)
    ```json
    {
      "output_mode": "disabled",
      "max_runtime": 0,
      "pinned_cpu_cores": [0, 1, 2, 3]
    }
    ```

    """

    output_mode: OutputMode = Field(
        default=OutputMode.DISABLED,
        description="Mode for pipeline output generation.",
    )
    max_runtime: float = Field(
        default=0.0,
        ge=0.0,
        description="Maximum runtime in seconds (0 = run until EOS, >0 = time limit with looping for live_stream/disabled).",
    )
    metadata_mode: MetadataMode = Field(
        default=MetadataMode.DISABLED,
        description="Metadata publishing mode. 'disabled' (default): no metadata produced. 'file': gvametapublish elements write JSON-Lines metadata, available via SSE endpoints.",
    )
    enable_latency_metrics: bool = Field(
        default=False,
        description=(
            "When true, the job reports DLStreamer `latency_tracer` samples "
            "per stream in `latency_tracer_metrics`. This flag does not "
            "start the tracer: DL Streamer Pipeline Server runs it for every "
            "pipeline when configured server-wide (`DLSPS2_GST_TRACERS` with "
            "`post-metrics=true`, and `DLSPS2_OTEL=true`), and ViPPET only "
            "reads the samples the server exports to metrics-manager. If the "
            "server is not configured that way, the test runs without "
            "latency metrics and the job's `details` say so. When false "
            "(default), no latency samples are read."
        ),
    )
    pinned_cpu_cores: List[int] = Field(
        default_factory=list,
        description=(
            "Logical CPU ids the pipeline is pinned to, as "
            "reported by `GET /devices` in `cpu_topology.cores[].cpu`. An "
            "empty list (default) disables pinning and lets the pipeline run "
            "on every CPU available to the service. Ids are de-duplicated and "
            "sorted; ids the service itself cannot run on are rejected."
        ),
    )

    @field_validator("pinned_cpu_cores", mode="before")
    @classmethod
    def _normalize_pinned_cpu_cores(cls, cpus: object) -> List[int]:
        return normalize_cpu_ids(cpus, "pinned_cpu_cores")


class PerformanceTestSpec(BaseModel):
    """
    **Request body for starting a performance test.**

    ## Attributes
    - `pipeline_performance_specs` - List of pipelines and their stream counts
    - `execution_config` - Configuration for output generation, metadata publishing and runtime limits

    ### Example
    ```json
    {
      "pipeline_performance_specs": [
        {
          "pipeline": {
            "source": "variant",
            "pipeline_id": "pipeline-a3f5d9e1",
            "variant_id": "variant-abc123"
          },
          "streams": 4
        }
      ],
      "execution_config": {
        "output_mode": "disabled",
        "max_runtime": 0,
        "metadata_mode": "disabled"
      }
    }
    ```
    """

    pipeline_performance_specs: list[PipelinePerformanceSpec] = Field(
        ...,
        description="List of pipelines with number of streams for each.",
        examples=[
            [
                {
                    "pipeline": {
                        "source": "variant",
                        "pipeline_id": "pipeline-a3f5d9e1",
                        "variant_id": "variant-abc123",
                    },
                    "streams": 4,
                },
            ]
        ],
    )
    execution_config: ExecutionConfig = Field(
        default=ExecutionConfig(),
        description="Execution configuration for output and runtime.",
        examples=[
            {"output_mode": "disabled", "max_runtime": 0, "metadata_mode": "disabled"}
        ],
    )


class DensityTestSpec(BaseModel):
    """
    **Request body for starting a density test.**

    Supports two modes, selected automatically from the request shape
    (see ``PipelineDensitySpec`` for details):

    - **Classic density** — no spec sets ``streams``; the benchmark
      searches the total stream count and splits it across pipelines
      using ``stream_rate`` ratios (must sum to 100).
    - **Mixed density** — exactly two specs, exactly one with
      ``streams`` set; that pipeline is pinned to ``streams`` and the
      other pipeline is incremented by the same algorithm as classic
      density.

    ## Attributes
    - `fps_floor` - Minimum acceptable FPS per stream
    - `pipeline_density_specs` - List of pipelines. Carries `stream_rate` (classic mode) or `streams` (mixed mode) per spec.
    - `execution_config` - Configuration for output generation, metadata publishing and runtime limits

    ### Example (classic mode)
    ```json
    {
      "fps_floor": 30,
      "pipeline_density_specs": [
        {
          "pipeline": {
            "source": "variant",
            "pipeline_id": "pipeline-a3f5d9e1",
            "variant_id": "variant-abc123"
          },
          "stream_rate": 50
        },
        {
          "pipeline": {
            "source": "variant",
            "pipeline_id": "pipeline-b4c6e2f8",
            "variant_id": "variant-def456"
          },
          "stream_rate": 50
        }
      ],
      "execution_config": {
        "output_mode": "disabled",
        "max_runtime": 0,
        "metadata_mode": "disabled"
      }
    }
    ```

    ### Example (mixed mode - pipeline 1 fixed at 4 streams, pipeline 2 incremented)
    ```json
    {
      "fps_floor": 30,
      "pipeline_density_specs": [
        {
          "pipeline": {
            "source": "variant",
            "pipeline_id": "pipeline-a3f5d9e1",
            "variant_id": "variant-abc123"
          },
          "streams": 4
        },
        {
          "pipeline": {
            "source": "variant",
            "pipeline_id": "pipeline-b4c6e2f8",
            "variant_id": "variant-def456"
          }
        }
      ],
      "execution_config": {
        "output_mode": "disabled",
        "max_runtime": 0,
        "metadata_mode": "disabled"
      }
    }
    ```
    """

    fps_floor: int = Field(
        ge=0,
        description="Minimum acceptable FPS per stream.",
        examples=[30],
    )
    pipeline_density_specs: list[PipelineDensitySpec] = Field(
        ...,
        description=(
            "List of pipelines. In classic density mode every spec carries "
            "`stream_rate` and the values must sum to 100. In mixed-density "
            "mode the list must contain exactly two specs and exactly one of "
            "them must set `streams` (the fixed pipeline)."
        ),
        examples=[
            [
                {
                    "pipeline": {
                        "source": "variant",
                        "pipeline_id": "pipeline-a3f5d9e1",
                        "variant_id": "variant-abc123",
                    },
                    "stream_rate": 50,
                },
                {
                    "pipeline": {
                        "source": "variant",
                        "pipeline_id": "pipeline-b7c2e114",
                        "variant_id": "variant-def456",
                    },
                    "stream_rate": 50,
                },
            ]
        ],
    )
    execution_config: ExecutionConfig = Field(
        default=ExecutionConfig(),
        description="Execution configuration for output and runtime.",
        examples=[
            {"output_mode": "disabled", "max_runtime": 0, "metadata_mode": "disabled"}
        ],
    )


class TestJobResponse(BaseModel):
    """
    **Simple envelope with a new test job identifier.**

    Used as response body when performance or density test job is created.

    ## Attributes
    - `job_id` - Identifier of the created test job

    ### Example
    ```json
    {
      "job_id": "job123"
    }
    ```
    """

    job_id: str = Field(
        ...,
        description="Identifier of the created test job.",
        examples=["job123"],
    )


class BenchmarkJobResponse(BaseModel):
    """Simple envelope with a new benchmark job identifier."""

    job_id: str = Field(
        ...,
        description="Identifier of the created benchmark job.",
        examples=["benchmark-job-123"],
    )


class BenchmarkJobStatus(BaseModel):
    """Status of a benchmark-suite orchestration job."""

    id: str
    suite_slug: str
    suite_run_id: int
    start_time: int
    elapsed_time: int
    state: TestJobState
    details: list[str]
    total_test_cases: int
    completed_test_cases: int
    current_test_case_run_id: int | None
    current_performance_job_id: str | None


class BenchmarkJobSummary(BaseModel):
    """Short summary for a benchmark-suite orchestration job."""

    id: str
    suite_slug: str
    suite_run_id: int


class BenchmarkTestCase(BaseModel):
    """Concrete stream-count test case belonging to a workload."""

    id: int
    variant_id: str
    streams: int


class BenchmarkWorkload(BaseModel):
    """Pipeline workload definition belonging to a benchmark suite."""

    id: int
    pipeline_id: str
    variants: str
    test_cases: list[BenchmarkTestCase]


class BenchmarkSuite(BaseModel):
    """Benchmark suite with nested workloads and test cases."""

    id: int
    slug: str
    name: str
    description: str
    created_at: datetime
    last_run_at: datetime
    workloads: list[BenchmarkWorkload]


class BenchmarkTestCaseRun(BaseModel):
    """Historical run record for one benchmark test case."""

    id: int
    test_case_id: int
    variant_id: str
    streams: int
    workload_run_id: int
    start_time: int | None
    execution_time: int | None
    total_fps: float | None
    per_stream_fps: float | None
    cpu_usage: float | None
    gpu_usage: float | None
    npu_usage: float | None
    media_usage: float | None
    memory_usage: float | None
    power_usage: float | None
    latency_avg_ms: float | None
    latency_avg_stddev_ms: float | None
    latency_max_ms: float | None
    latency_max_stddev_ms: float | None
    latency_min_ms: float | None
    latency_min_stddev_ms: float | None
    score_total: float | None
    score_performance: float | None
    score_efficiency: float | None
    metrics: str | None
    job_id: str
    status: BenchmarkTestCaseRunStatus


class BenchmarkWorkloadRun(BaseModel):
    """Historical run record for one workload within a suite run."""

    id: int
    workload_id: int
    pipeline_id: str
    suite_run_id: int
    status: BenchmarkTestCaseRunStatus
    score_total: float | None
    score_performance: float | None
    score_efficiency: float | None
    start_time: int | None
    execution_time: int | None
    test_case_runs: list[BenchmarkTestCaseRun]
    total_test_cases: int
    passed_test_cases: int
    failed_test_cases: int
    pass_rate: float


class BenchmarkSuiteRun(BaseModel):
    """Historical run record for one benchmark suite execution."""

    id: int
    suite_id: int
    suite_slug: str
    suite_name: str
    suite_description: str
    status: BenchmarkTestCaseRunStatus
    score_total: float | None
    score_performance: float | None
    score_efficiency: float | None
    start_time: int
    execution_time: int | None
    job_id: str
    total_test_cases: int
    passed_test_cases: int


class BenchmarkSuiteRunDetails(BenchmarkSuiteRun):
    """Detailed benchmark suite run with nested workload and test-case runs."""

    workload_runs: list[BenchmarkWorkloadRun]


class BenchmarkSuiteRef(BaseModel):
    """Compact benchmark suite reference for nested responses."""

    id: int
    slug: str
    name: str
    description: str


class BenchmarkTestCaseRunDetails(BenchmarkTestCaseRun):
    """Detailed benchmark test-case run with resolved foreign-key metadata."""

    suite_run_id: int
    workload_id: int
    pipeline_id: str
    test_case: BenchmarkTestCase
    suite: BenchmarkSuiteRef


class LatencyMetrics(BaseModel):
    """
    **Last observed DLStreamer `latency_tracer` sample for a single stream.**

    Each value merges the `latency_tracer` windows of one stream over one
    DL Streamer Pipeline Server export period (`DLSPS2_OTEL_INTERVAL_MS`,
    1000 ms by default, so usually one tracer window). Only the most
    recent sample per stream is kept; history is not reported here.

    All timing fields are in milliseconds. `fps` reported by the tracer
    is intentionally **not** included because FPS is already exposed on
    the job status via `total_fps` / `per_stream_fps` (from
    `gvafpscounter`).

    ## Attributes
    - `interval_ms` - Total length of the tracer windows in the sample, in milliseconds
    - `avg_ms` - Mean frame latency over the window, in milliseconds
    - `min_ms` - Minimum frame latency observed in the window, in milliseconds
    - `max_ms` - Maximum frame latency observed in the window, in milliseconds
    - `latency_ms` - **Deprecated.** Mean time between output frames in the window, in milliseconds (frame period, `1000 / fps`). It is **not** a frame latency; use `avg_ms` (mean) and `max_ms`

    A frame's latency is the time from the moment the source element
    outputs the frame to the moment the frame is pushed into the sink;
    the sink's own work is excluded.

    ### Example
    ```json
    {
      "interval_ms": 1000.25,
      "avg_ms": 364.31,
      "min_ms": 0.004,
      "max_ms": 529.26,
      "latency_ms": 21.28
    }
    ```
    """

    interval_ms: float = Field(
        ...,
        description=(
            "Total length of the tracer windows merged into this sample, "
            "in ms (about one export period)."
        ),
        examples=[1000.25],
    )
    avg_ms: float = Field(
        ...,
        description=(
            "Mean per-frame latency over the window, in ms: the time from "
            "the source element's output to the push into the sink (the "
            "sink's own work excluded)."
        ),
        examples=[364.31],
    )
    min_ms: float = Field(
        ...,
        description=(
            "Minimum per-frame latency in the window, in ms: the time from "
            "the source element's output to the push into the sink (the "
            "sink's own work excluded)."
        ),
        examples=[0.004],
    )
    max_ms: float = Field(
        ...,
        description=(
            "Maximum per-frame latency in the window, in ms: the time from "
            "the source element's output to the push into the sink (the "
            "sink's own work excluded)."
        ),
        examples=[529.26],
    )
    latency_ms: float = Field(
        ...,
        description=(
            "Deprecated: mean time between output frames in the window, "
            "in ms (frame period, = 1000 / fps). It is NOT a frame "
            "latency - use `avg_ms` (mean) and `max_ms`."
        ),
        examples=[21.28],
        deprecated=True,
    )


class PipelineEvent(BaseModel):
    """
    **Live event observed while a performance test pipeline is running.**

    ## Attributes
    - `timestamp_ms` - Wall-clock time the event was observed, in ms since epoch
    - `source` - Event origin, e.g. `proximity-trigger` or `vlm`
    - `text` - Human-readable description of the event (or the VLM answer). Truncated to 4096 characters, with `... [truncated]` appended when the original was longer
    - `element` - Name of the emitting GStreamer element, when known
    - `pts_seconds` - Stream position the event refers to, in seconds, when known
    - `prompt` - Prompt that produced a VLM answer (`source` = `vlm`), when known. Truncated to 1024 characters, with `... [truncated]` appended when the original was longer
    """

    timestamp_ms: int
    source: str
    text: str
    element: Optional[str] = None
    pts_seconds: Optional[float] = None
    prompt: Optional[str] = None


class TestsJobStatus(BaseModel):
    """
    **Base status fields shared by performance and density jobs.**

    ## Attributes
    - `id` - Job identifier
    - `start_time` - Start time in milliseconds since epoch
    - `elapsed_time` - Elapsed time in milliseconds
    - `state` - Current job state
    - `details` - List of human-readable messages explaining why the job reached its current state. Cleared when the job transitions to a new state, then new entries are appended. Examples: ["Pipeline completed successfully"], ["Cancelled by user"], ["Cancelled by user", "Pipeline exited with non-zero exit code: 1"], ["Pipeline runtime error: ..."]
    - `total_fps` - Total FPS across all streams (may be null)
    - `per_stream_fps` - Average FPS per stream (may be null)
    - `min_stream_fps` - FPS of the slowest stream (null when per-stream FPS is not available)
    - `total_streams` - Number of active streams (may be null)
    - `streams_per_pipeline` - List of pipeline IDs with stream counts (each entry contains: id (pipeline identifier: variant path or synthetic graph ID) and streams (number of streams for this pipeline))
    - `video_output_paths` - Mapping from pipeline id to list of output file paths (keys use the same id format as streams_per_pipeline entries)

    > **Note:** live_stream_urls is intentionally not included here because density tests
    > do not support live-streaming. PerformanceJobStatus adds this field separately.
    """

    id: str
    start_time: int
    elapsed_time: int
    state: TestJobState
    details: list[str]
    total_fps: float | None
    per_stream_fps: float | None
    total_streams: int | None
    streams_per_pipeline: list[PipelineStreamSpec] | None
    video_output_paths: dict[str, list[str]] | None
    min_stream_fps: float | None = Field(
        default=None,
        description=(
            "FPS of the slowest stream. A density test passes a stream count "
            "only if this reaches `fps_floor`. `null` when no per-stream FPS "
            "was measured; `per_stream_fps` is then the only measure."
        ),
        examples=[27.5],
    )
    latency_tracer_metrics: dict[str, LatencyMetrics] | None = Field(
        default=None,
        description=(
            "Last observed DLStreamer `latency_tracer` sample per stream, "
            "keyed by `stream_id` (`{source_name}__{sink_name}`). `null` "
            "when no latency samples were read: the job was executed with "
            "`execution_config.enable_latency_metrics=false`, or latency "
            "was requested but DL Streamer Pipeline Server runs without the "
            "latency tracer (the job's `details` then say so). An empty "
            "object `{}` means samples were read but none arrived — for "
            "example when the pipeline stopped before the server's first "
            "export."
        ),
    )


class PerformanceJobStatus(TestsJobStatus):
    """
    **Status of a performance test job.**

    Inherits all fields from TestsJobStatus and adds live_stream_urls and
    metadata_stream_urls for live-streaming output mode support, plus events
    carrying recent live pipeline events.

    ## Attributes
    - *Inherited from TestsJobStatus* - id, start_time, elapsed_time, state, details, total_fps, per_stream_fps, min_stream_fps, total_streams, streams_per_pipeline, video_output_paths
    - `live_stream_urls` - Mapping from pipeline id to live stream URL when using live_stream output mode (keys use the same id format as streams_per_pipeline entries; only available for performance tests)
    - `metadata_stream_urls` - Mapping from pipeline id to list of SSE endpoint URLs for streaming live metadata records, one URL per gvametapublish file (null when the pipeline does not include a gvametapublish element writing to a file; URL index corresponds to file_index path parameter)
    - `events` - Most recent live pipeline events (oldest first), e.g. a proximity trigger firing or a VLM answer
    """

    live_stream_urls: Optional[Dict[str, str]]
    metadata_stream_urls: Optional[Dict[str, list[str]]]
    events: list[PipelineEvent] = Field(
        default_factory=list,
        description=(
            "Most recent live pipeline events (oldest first, bounded), e.g. "
            "a `gvaproximitytrigger_py` trigger firing or a `gvagenai` answer."
        ),
    )


class DensityJobStatus(TestsJobStatus):
    """
    **Status of a density test job.**

    Inherits all fields from TestsJobStatus without changes.
    Does not include live_stream_urls because density tests do not support
    live-streaming output mode (only disabled or file modes are allowed).

    ## Attributes
    - *Inherited from TestsJobStatus* - id, start_time, elapsed_time, state, details, total_fps, per_stream_fps, min_stream_fps, total_streams, streams_per_pipeline, video_output_paths
    """

    pass


class AudioJobSummary(BaseModel):
    """
    **Audio job summary without transcripts or internal artifact paths.**

    ## Attributes
    - `id` - Job identifier
    - `pipeline_id` - Identifier of the executed audio pipeline
    - `pipeline_name` - Human-readable pipeline name
    - `operation` - `speech_to_text` or `text_to_speech`
    - `variant_id` - Identifier of the selected execution variant
    - `variant_name` - Human-readable variant name
    - `device` - Inference device selected for the run
    - `state` - Current audio job state
    - `created_at` - Job creation timestamp in UTC
    - `modified_at` - Last state transition timestamp in UTC
    - `service_round_trip_ms` - Optional speech-service round-trip time in ms
    - `artifact_available` - Whether an audio artifact is associated with the job
    - `error` - Optional sanitized execution failure message
    """

    id: str = Field(description="Audio job identifier.")
    pipeline_id: str = Field(description="Identifier of the executed audio pipeline.")
    pipeline_name: str = Field(description="Human-readable pipeline name.")
    operation: Literal["speech_to_text", "text_to_speech"] = Field(
        description="Speech conversion operation."
    )
    variant_id: str = Field(description="Identifier of the selected execution variant.")
    variant_name: str = Field(description="Human-readable execution variant name.")
    device: Literal["CPU", "GPU", "NPU"] = Field(
        description="Inference device selected for the run."
    )
    state: AudioJobState = Field(description="Current audio job state.")
    created_at: datetime = Field(description="Job creation timestamp in UTC.")
    modified_at: datetime = Field(description="Last state transition timestamp in UTC.")
    service_round_trip_ms: float | None = Field(
        default=None,
        description="Speech-service round-trip time in milliseconds, when available.",
    )
    artifact_available: bool = Field(
        description="Whether an audio artifact is associated with the job."
    )
    error: str | None = Field(
        default=None, description="Sanitized execution failure message, if any."
    )


class AudioJobStatus(AudioJobSummary):
    """
    **Detailed audio job status including its available conversion result.**

    Inherits the metadata and execution state from `AudioJobSummary`.

    ## Attributes
    - `transcript` - Recognized text for a successful speech-to-text run,
      otherwise null
    - `artifact_url` - Public URL of the generated speech audio, otherwise null
    """

    transcript: str | None = Field(
        default=None,
        description="Recognized text for a successful speech-to-text run, otherwise null.",
    )
    artifact_url: str | None = Field(
        default=None,
        description="Public URL of generated speech audio, otherwise null.",
    )


class PerformanceJobSummary(BaseModel):
    """
    **Short summary for a performance test job.**

    ## Attributes
    - `id` - Job identifier
    - `request` - Original PerformanceTestSpec used to start the job (stored as dict and validated on output)

    ### Example
    ```json
    {
      "id": "job123",
      "request": {
        "pipeline_performance_specs": [...],
        "execution_config": {...}
      }
    }
    ```
    """

    id: str
    request: Dict[str, Any]


class DensityJobSummary(BaseModel):
    """
    **Short summary for a density test job.**

    ## Attributes
    - `id` - Job identifier
    - `request` - Original DensityTestSpec used to start the job (stored as dict and validated on output)

    ### Example
    ```json
    {
      "id": "job456",
      "request": {
        "fps_floor": 30,
        "pipeline_density_specs": [...],
        "execution_config": {...}
      }
    }
    ```
    """

    id: str
    request: Dict[str, Any]


class OptimizationJobResponse(BaseModel):
    """
    **Simple envelope with a new optimization job identifier.**

    Used as response body when an optimization job is created.

    ## Attributes
    - `job_id` - Identifier of the created optimization job

    ### Example
    ```json
    {
      "job_id": "opt789"
    }
    ```
    """

    job_id: str = Field(
        ...,
        description="Identifier of the created optimization job.",
        examples=["opt789"],
    )


class OptimizationJobStatus(BaseModel):
    """
    **Detailed status of an optimization job.**

    ## Attributes
    - `id` - Job identifier
    - `type` - Optimization type (PREPROCESS or OPTIMIZE)
    - `start_time` - Start time in milliseconds since epoch
    - `elapsed_time` - Elapsed time in milliseconds
    - `state` - Current job state
    - `details` - List of human-readable messages explaining why the job reached its current state. Cleared when the job transitions to a new state, then new entries are appended. Cancellation always results in FAILED state. Examples: ["Optimization completed successfully"], ["Cancelled by user"], ["Optimization failed: ..."]
    - `total_fps` - Measured FPS for optimized pipeline (for OPTIMIZE)
    - `original_pipeline_graph` - Original pipeline graph (advanced view) before optimization
    - `original_pipeline_graph_simple` - Original pipeline graph (simple view) before optimization
    - `optimized_pipeline_graph` - Optimized pipeline graph (advanced view) if available
    - `optimized_pipeline_graph_simple` - Optimized pipeline graph (simple view) if available
    - `original_pipeline_description` - Original GStreamer pipeline string before optimization
    - `optimized_pipeline_description` - Optimized GStreamer pipeline string after optimization (if any)
    """

    id: str
    type: OptimizationType | None
    start_time: int
    elapsed_time: int
    state: OptimizationJobState
    details: list[str]
    total_fps: float | None
    original_pipeline_graph: PipelineGraph
    original_pipeline_graph_simple: PipelineGraph
    optimized_pipeline_graph: PipelineGraph | None
    optimized_pipeline_graph_simple: PipelineGraph | None
    original_pipeline_description: str
    optimized_pipeline_description: str | None


class OptimizationJobSummary(BaseModel):
    """
    **Short summary for an optimization job.**

    ## Attributes
    - `id` - Job identifier
    - `request` - Original PipelineRequestOptimize used to start the job

    ### Example
    ```json
    {
      "id": "opt789",
      "request": {
        "type": "optimize",
        "parameters": {}
      }
    }
    ```
    """

    id: str
    request: PipelineRequestOptimize


class ValidationJobStatus(BaseModel):
    """
    **Detailed status of a validation job.**

    ## Attributes
    - `id` - Job identifier
    - `start_time` - Start time in milliseconds since epoch
    - `elapsed_time` - Elapsed time in milliseconds
    - `state` - Current validation job state
    - `details` - List of human-readable messages explaining why the job reached its current state. Cleared when the job transitions to a new state, then new entries are appended. Examples: ["Pipeline is valid"], ["Pipeline validation failed: no element foo"]
    - `is_valid` - Final validation result (true/false) when completed
    """

    id: str
    start_time: int
    elapsed_time: int
    state: ValidationJobState
    details: list[str]
    is_valid: bool | None


class ValidationJobSummary(BaseModel):
    """
    **Short summary for a validation job.**

    ## Attributes
    - `id` - Job identifier
    - `request` - Original PipelineValidation request

    ### Example
    ```json
    {
      "id": "val001",
      "request": {
        "pipeline_graph": {...},
        "parameters": {}
      }
    }
    ```
    """

    id: str
    request: PipelineValidation


class CpuCoreType(str, Enum):
    """
    **Type of a logical CPU on an Intel processor.**

    ## Values
    - `P` - Performance core on a hybrid processor
    - `E` - Efficient core on a hybrid processor
    - `LPE` - Low-power efficient core on a hybrid processor
    - `UNIFORM` - Core of a non-hybrid processor, where all cores are the same type

    ### Example
    ```json
    "P"
    ```
    """

    P = "P"
    E = "E"
    LPE = "LPE"
    UNIFORM = "UNIFORM"


class CpuTopologySource(str, Enum):
    """
    **Method used to determine the CPU core types.**

    ## Values
    - `sysfs_pmu` - Hybrid PMU CPU lists in Linux sysfs (`cpu_core`, `cpu_atom`, `cpu_lowpower`)
    - `sysfs_cache` - Cache topology in Linux sysfs, used when the hybrid PMU lists are missing
    - `uniform` - Non-hybrid processor; every core is `UNIFORM`

    ### Example
    ```json
    "sysfs_pmu"
    ```
    """

    SYSFS_PMU = "sysfs_pmu"
    SYSFS_CACHE = "sysfs_cache"
    UNIFORM = "uniform"


class CpuCore(BaseModel):
    """
    **One online logical CPU and its core type.**

    ## Attributes
    - `cpu` - Logical CPU id, as used for CPU affinity (for example `taskset -c`)
    - `core_type` - Core type of this CPU
    - `core_id` - Lowest logical CPU id among its SMT siblings; hyper-threads of one physical core share it

    ### Example
    ```json
    {"cpu": 0, "core_type": "P", "core_id": 0}
    ```
    """

    cpu: int
    core_type: CpuCoreType
    core_id: int


class CpuTopology(BaseModel):
    """
    **Core types of all online logical CPUs of the host.**

    ## Attributes
    - `is_hybrid` - True when the CPUs are classified into `P`, `E` or `LPE` types
    - `source` - Method used to determine the core types
    - `cores` - Online logical CPUs sorted by id

    ### Example
    ```json
    {
      "is_hybrid": true,
      "source": "sysfs_pmu",
      "cores": [
        {"cpu": 0, "core_type": "P", "core_id": 0},
        {"cpu": 6, "core_type": "E", "core_id": 6},
        {"cpu": 14, "core_type": "LPE", "core_id": 14}
      ]
    }
    ```
    """

    is_hybrid: bool
    source: CpuTopologySource
    cores: list[CpuCore]


class Device(BaseModel):
    """
    **Hardware device description used by multiple APIs.**

    This model is a simplified view of the device information returned
    by the runtime (e.g., OpenVINO) and is suitable for UI consumption.

    ## Attributes
    - `device_name` - Short identifier used when selecting the device (e.g., "CPU", "GPU", "GPU.0", "NPU")
    - `full_device_name` - Human readable device name (CPU/GPU/NPU model)
    - `device_type` - High level device type (INTEGRATED or DISCRETE)
    - `device_family` - Hardware family (CPU, GPU, NPU)
    - `gpu_id` - Optional GPU index when applicable; null for non-GPU devices
    - `cpu_topology` - Core types of the host CPUs for the CPU device; null for other devices
      or when they cannot be determined

    ### Example
    ```json
    {
      "device_name": "GPU.0",
      "full_device_name": "Intel(R) Arc(TM) Graphics (iGPU) (GPU.0)",
      "device_type": "INTEGRATED",
      "device_family": "GPU",
      "gpu_id": 0,
      "cpu_topology": null
    }
    ```
    """

    device_name: str
    full_device_name: str
    device_type: DeviceType
    device_family: DeviceFamily
    gpu_id: Optional[int]
    cpu_topology: CpuTopology | None = None


class ModelInstallStatus(str, Enum):
    """
    **Current install status of a model on the local disk.**

    ## Values
    - `INSTALLED` - Model files are present on disk and ready to use
    - `NOT_INSTALLED` - Model is supported but not present on disk
    - `INSTALLING` - Model is currently being downloaded/installed
    - `FAILED` - Most recent install attempt failed

    ### Example
    ```json
    "installed"
    ```
    """

    INSTALLED = "installed"
    NOT_INSTALLED = "not_installed"
    INSTALLING = "installing"
    FAILED = "failed"


class ModelSource(str, Enum):
    """
    **Upstream hub a model is downloaded from.**

    Mirrors the `hub` value used by the model-download microservice and
    adds `CUSTOM` for user-uploaded models.

    ## Values
    - `HUGGINGFACE` - HuggingFace Hub
    - `ULTRALYTICS` - Ultralytics model zoo
    - `PIPELINE_ZOO_MODELS` - OpenVINO Pipeline Zoo models
    - `OMZ` - OpenVINO Open Model Zoo
    - `GETI` - Intel Geti server
    - `CUSTOM` - User-uploaded model

    ### Example
    ```json
    "huggingface"
    ```
    """

    HUGGINGFACE = "huggingface"
    ULTRALYTICS = "ultralytics"
    PIPELINE_ZOO_MODELS = "pipeline-zoo-models"
    OMZ = "omz"
    GETI = "geti"
    CUSTOM = "custom"


class ModelGated(str, Enum):
    """
    **Hugging Face gating mode of a model.**

    ## Values
    - `FALSE` - Not gated, anyone can download the model
    - `AUTO` - Gated, access is granted automatically after accepting the license
    - `MANUAL` - Gated, access must be approved manually by the model authors

    ### Example
    ```json
    "auto"
    ```
    """

    FALSE = "false"
    AUTO = "auto"
    MANUAL = "manual"


class ModelDownloadJobState(str, Enum):
    """
    **State of a model download job tracked by vippet-app.**

    Mirrors optimization/validation job state machines. No cancellation.

    ## Values
    - `RUNNING` - Download is in progress
    - `COMPLETED` - Download finished successfully
    - `FAILED` - Download finished unsuccessfully

    ### Example
    ```json
    "RUNNING"
    ```
    """

    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ModelVariant(BaseModel):
    """
    **Single selectable variant of a supported model.**

    A variant identifies one concrete (model, precision, model-proc)
    combination. The pipeline builder uses variants to populate the
    inference-element model dropdown so every precision (and every
    extra model-proc) appears as a separate entry; the canonical
    `Model` still represents the collapsed view shown on the install
    page.

    No filesystem paths are exposed; the backend resolves
    `display_name` back to the underlying artefacts when ingesting or
    running a pipeline graph.

    ## Attributes
    - `name` - Stable per-variant identifier (matches
      `SupportedModel.name`, e.g. `efficientnet-b0_INT8`)
    - `display_name` - Human-readable variant label with precision
      (and optional `[model-proc: ...]`) suffix, used as the dropdown
      value in the pipeline builder
    - `precision` - Precision label (e.g. `FP32`, `FP16`, `INT8`,
      `FP16-INT8`, `INT4`)
    - `installed` - Whether the underlying artefacts for this exact
      variant are present on disk. The pipeline builder filters its
      dropdown by this flag.
    """

    name: str = Field(..., description="Stable variant identifier.")
    display_name: str = Field(
        ...,
        description="Human-readable variant label including precision suffix.",
    )
    precision: str = Field(..., description="Precision label.")
    installed: bool = Field(
        default=False,
        description=(
            "Whether the underlying artefacts for this exact variant "
            "are present on disk."
        ),
    )


class Model(BaseModel):
    """
    **Description of a single supported model exposed by the models API.**

    Lists every model known to vippet-app: both entries from the model
    catalog (`vippet/models/*.yaml`, seeded into the DB at startup) and
    user-uploaded models. Use `install_status` to know if the model is
    ready to use, and `used_by_pipelines` to know whether installing it is
    recommended (non-empty list means at least one predefined pipeline
    references it).

    The `variants` array enumerates every selectable (precision,
    model-proc) combination — used by the pipeline builder to populate
    the model dropdown. The install page collapses them under a single
    `display_name` and shows the unique precisions only.

    ## Attributes
    - `name` - Internal model identifier used by the backend
    - `display_name` - Human-readable model name suitable for UI
    - `category` - Logical model category (`image_classification`, `object_detection`, `image_segmentation`, `pose_estimation`, `vision_language_models`, `large_language_models`, `automatic_speech_recognition`, `text_to_speech`) or null when unknown
    - `source` - Upstream hub the model comes from (`huggingface`, `ultralytics`, `pipeline-zoo-models`, `omz`, `custom`)
    - `install_status` - Current install status (`installed`, `not_installed`, `installing`, `failed`)
    - `variants` - Selectable variants of this model (one per precision and optional model-proc)
    - `used_by_pipelines` - List of predefined-pipeline ids that reference this model. Non-empty list means the model is recommended for installation
    - `default` - Whether at least one predefined pipeline references this model (`used_by_pipelines` is non-empty). Used by the Models page to pre-select recommended models in the bulk-install UI.
    - `unsupported_devices` - Comma-separated string of devices that cannot run this model (or null)
    - `link` - URL of the model page on its upstream hub (currently Hugging Face only), or null
    - `gated` - Hugging Face gating mode (`false`, `auto`, `manual`), or null when unknown or not applicable

    ### Example
    ```json
    {
      "name": "yolo11n",
      "display_name": "YOLO 11n 640x640",
      "category": "object_detection",
      "source": "ultralytics",
      "install_status": "installed",
      "variants": [
        {"name": "yolo11n_INT8", "display_name": "YOLO 11n 640x640 (INT8)", "precision": "INT8"},
        {"name": "yolo11n_FP16", "display_name": "YOLO 11n 640x640 (FP16)", "precision": "FP16"}
      ],
      "used_by_pipelines": ["smart-nvr", "goods-detection"],
      "unsupported_devices": null,
      "link": null
    }
    ```
    """

    name: str = Field(..., description="Internal model identifier.")
    display_name: str = Field(..., description="Human-readable model name.")
    description: Optional[str] = Field(
        default=None,
        max_length=200,
        description=(
            "Human-readable explanation of what the model "
            "detects or classifies, or null when not provided."
        ),
    )
    category: Optional[ModelCategory] = Field(
        default=None,
        description="Logical model category, or null when unknown.",
    )
    source: ModelSource = Field(
        ...,
        description="Upstream hub the model is downloaded from.",
    )
    install_status: ModelInstallStatus = Field(
        ...,
        description="Current install status of the model on the local disk.",
    )
    variants: List[ModelVariant] = Field(
        default_factory=list,
        description="Selectable variants (one per precision / model-proc).",
    )
    used_by_pipelines: List[str] = Field(
        default_factory=list,
        description=(
            "List of predefined-pipeline ids that reference this "
            "model. Non-empty means the model is recommended."
        ),
    )
    default: bool = Field(
        default=False,
        description=(
            "Whether at least one predefined pipeline references this "
            "model. The Models page uses this flag to pre-select "
            "recommended models in the bulk-install UI."
        ),
    )
    unsupported_devices: Optional[str] = Field(
        default=None,
        description=(
            "Comma-separated list of devices on which the model "
            "cannot run (e.g. 'NPU'), or null when no restrictions exist."
        ),
    )
    link: Optional[str] = Field(
        default=None,
        description=(
            "URL of the model page on its upstream hub (currently only "
            "Hugging Face), or null when not available."
        ),
    )
    gated: Optional[ModelGated] = Field(
        default=None,
        description=(
            "Hugging Face gating mode, or null when unknown or not "
            "applicable (non-Hugging Face models)."
        ),
    )
    license: Optional[str] = Field(
        default=None,
        description=("License of the model (e.g. 'AGPL-3.0'), or null when unknown."),
    )


class ModelUploadResponse(BaseModel):
    """
    **Response body returned after a model has been successfully uploaded.**

    The response is the freshly registered `Model` entry so that the UI
    can update its state without an extra `GET /models` round-trip.

    ## Attributes
    - `model` - Newly registered model entry

    ### Example
    ```json
    {
      "model": {
        "name": "my-custom-detector",
        "display_name": "My Custom Detector",
        "category": "object_detection",
        "source": "custom",
        "install_status": "installed",
        "variants": [{"name": "my-custom-detector", "display_name": "My Custom Detector (FP32)", "precision": "FP32"}],
        "used_by_pipelines": [],
        "unsupported_devices": null
      }
    }
    ```
    """

    model: Model = Field(..., description="Newly registered model entry.")


class ModelDownloadRequest(BaseModel):
    """
    **Request body for starting a batch of model download jobs.**

    Each name must match an entry in the model catalog (`vippet/models/*.yaml`) unless `hub` is set. Names are
    validated as a unique set: duplicates are rejected with 422 so the
    per-name map returned by the endpoint stays unambiguous. An empty
    list is also rejected (`min_length=1`).

    Each name is processed independently — one model-download job per
    name — and the per-model status is returned in
    `ModelDownloadJobResponse.jobs[name]`.

    When `hub` is set, names not found in the catalog are downloaded from
    that hub (names as returned by `POST /models/list`) and registered in
    the catalog together with every installed precision. Supported hubs:
    `ultralytics` (category derived from the name suffix), `huggingface`
    (category must be provided via `category`, since HuggingFace repo ids
    have no fixed naming convention to derive it from) and `geti`
    (category must be provided via `category`; the model is resolved by
    name on the configured Geti server and every OpenVINO precision it
    offers is downloaded).

    ## Attributes
    - `names` - List of supported-model names to install. Must be non-empty and unique.
    - `hub` - Optional upstream hub for names not in the catalog.
    - `category` - Required when `hub` is `huggingface` or `geti`; ignored otherwise.
    - `gated` - Optional Hugging Face gating mode reported by the hub listing; stored on the registered model. Ignored for names already in the catalog.
    - `license` - Optional license reported by the hub listing; stored on the registered model.. Ignored for names already in the catalog.

    ### Example
    ```json
    {
      "names": ["yolo11n", "yolov8n"]
    }
    ```
    """

    names: list[str] = Field(
        ...,
        min_length=1,
        description=(
            "List of supported-model names to install. Must be non-empty and unique."
        ),
        examples=[["yolo11n", "yolov8n"]],
    )
    hub: ModelSource | None = Field(
        default=None,
        description="Upstream hub used for names not found in the model catalog.",
        examples=["ultralytics"],
    )
    category: ModelCategory | None = Field(
        default=None,
        description=(
            "Model category, required when `hub` is `huggingface` or `geti` "
            "(ignored for other hubs)."
        ),
    )
    gated: ModelGated | None = Field(
        default=None,
        description=(
            "Gating mode of the hub model, stored on the registered model "
            "(null when unknown)."
        ),
    )
    license: str | None = Field(
        default=None,
        max_length=100,
        description=(
            "License of the hub model, stored on the registered model "
            "(null when unknown)."
        ),
    )

    @model_validator(mode="after")
    def _validate_unique_names(self) -> "ModelDownloadRequest":
        # Reject duplicates so the per-name response map cannot collide.
        seen: set[str] = set()
        duplicates: list[str] = []
        for name in self.names:
            if not name:
                raise ValueError("Model names must be non-empty strings.")
            # Hub names become filesystem path segments.
            if self.hub == ModelSource.GETI:
                if not _GETI_MODEL_NAME_RE.match(name):
                    raise ValueError(f"Invalid hub model name: {name!r}")
            elif self.hub is not None and not _is_valid_hub_model_name(name):
                raise ValueError(f"Invalid hub model name: {name!r}")
            if name in seen:
                duplicates.append(name)
            seen.add(name)
        if duplicates:
            raise ValueError(
                f"Duplicate model names are not allowed: {sorted(set(duplicates))}"
            )
        return self


class ModelHubListRequest(BaseModel):
    """Request body for searching models in an upstream model hub."""

    hub: str = Field(..., description="Model hub to search, such as huggingface.")
    filters: dict[str, Any] = Field(
        default_factory=dict,
        description="Hub-specific listing filters, such as author, search, or tags.",
    )
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)
    override_credentials: dict[str, str] | None = Field(
        default=None,
        description="Optional Base64-encoded connection overrides for this request.",
    )


class ModelHubListResponse(BaseModel):
    """Paginated results returned by an upstream model hub.

    Some hubs (for example HuggingFace) cannot report a `total` count
    cheaply; callers must then paginate using `has_more`/`next_offset`
    instead of computing a page count from `total`.
    """

    hub: str
    items: list[dict[str, Any]]
    count: int | None = Field(
        default=None, description="Number of items returned in this response."
    )
    total: int | None = Field(
        default=None,
        description="Total number of items available, when the hub reports it.",
    )
    limit: int
    offset: int
    has_more: bool | None = Field(
        default=None, description="Whether another page is available."
    )
    next_offset: int | None = Field(
        default=None, description="Offset to request the next page, when available."
    )


class ModelDownloadJobItem(BaseModel):
    """
    **Per-model outcome of a multi-model download request.**

    Returned as one entry per requested name in
    `ModelDownloadJobResponse.jobs`. ``job_id`` is set only when the
    backend accepted the request (status 202); for other status codes
    it is ``null`` and ``message`` describes why.

    ## Attributes
    - `name` - Model name (matches the key in the parent map; repeated
      for convenience when consumers iterate the values)
    - `job_id` - Identifier of the created model-download job, or null
      when the request was rejected for this model
    - `status_code` - HTTP-like per-model status (`202` accepted,
      `400` no `download_request`, `404` unknown model, `409` already
      installed or in progress)
    - `message` - Human-readable status description

    ### Example
    ```json
    {
      "name": "yolo11n",
      "job_id": "mdl001",
      "status_code": 202,
      "message": "Download started (job mdl001)"
    }
    ```
    """

    name: str = Field(..., description="Model name.")
    job_id: Optional[str] = Field(
        default=None,
        description=(
            "Identifier of the created model-download job, or null "
            "when the request was rejected for this model."
        ),
    )
    status_code: int = Field(
        ...,
        description="HTTP-like per-model status code.",
        examples=[202, 400, 404, 409],
    )
    message: str = Field(
        ...,
        description="Human-readable status description.",
    )


class ModelDownloadJobResponse(BaseModel):
    """
    **Envelope returned by `POST /models/download` for a batch request.**

    The `jobs` map is keyed by the model names from the request body.
    Each value reports the outcome for that specific model — accepted
    requests carry a `job_id` (use it with `/jobs/models/{job_id}` to
    poll progress); rejected ones carry a non-202 `status_code` and an
    explanatory `message`.

    The outer HTTP status mirrors the aggregate result:
    - `202` when **all** models were accepted,
    - `207` Multi-Status when **some** were accepted and some rejected,
    - the worst per-model error code (`400`/`404`/`409`) when **all**
      were rejected.

    ## Attributes
    - `jobs` - Per-model outcome keyed by the requested model name.

    ### Example
    ```json
    {
      "jobs": {
        "yolo11n": {
          "name": "yolo11n",
          "job_id": "mdl001",
          "status_code": 202,
          "message": "Download started (job mdl001)"
        },
        "yolov8n": {
          "name": "yolov8n",
          "job_id": null,
          "status_code": 409,
          "message": "Model 'yolov8n' is already installed"
        }
      }
    }
    ```
    """

    jobs: dict[str, ModelDownloadJobItem] = Field(
        ...,
        description="Per-model outcome keyed by the requested model name.",
    )


class ModelDownloadJobStatus(BaseModel):
    """
    **Detailed status of a model download job.**

    ## Attributes
    - `id` - Job identifier
    - `model_name` - Name of the supported model being installed
    - `source` - Origin hub the model is being downloaded from
    - `start_time` - Start time in milliseconds since epoch
    - `elapsed_time` - Elapsed time in milliseconds
    - `state` - Current job state (`RUNNING`, `COMPLETED`, `FAILED`)
    - `details` - Human-readable messages for the current state
    - `progress_message` - Last status text reported by the downloader (or null)
    - `model_path` - Filesystem path of the installed model, set only when state is `COMPLETED`

    ### Example
    ```json
    {
      "id": "mdl001",
      "model_name": "yolo11n",
      "source": "ultralytics",
      "start_time": 1715000000000,
      "elapsed_time": 4321,
      "state": "RUNNING",
      "details": ["Downloading yolo11n from Ultralytics"],
      "progress_message": "Fetching weights...",
      "model_path": null
    }
    ```
    """

    id: str
    model_name: str
    source: ModelSource
    start_time: int
    elapsed_time: int
    state: ModelDownloadJobState
    details: list[str]
    progress_message: Optional[str] = None
    model_path: Optional[str] = None


class ModelDownloadJobSummary(BaseModel):
    """
    **Short summary of a model download job.**

    ## Attributes
    - `id` - Job identifier
    - `model_name` - Name of the supported model being installed
    - `source` - Origin hub the model is being downloaded from

    ### Example
    ```json
    {
      "id": "mdl001",
      "model_name": "yolo11n",
      "source": "ultralytics"
    }
    ```
    """

    id: str
    model_name: str
    source: ModelSource


class ModelCheckStatusRequest(BaseModel):
    """
    **Request body for checking installation status of multiple models by display name.**

    Pass a list of model display names to check their installation status.
    The endpoint will return information for all matching models.

    ## Attributes
    - `display_names` - List of model display names to check

    ### Example
    ```json
    {
      "display_names": ["YOLO 11n 640x640", "MobileNet V2 PyTorch"]
    }
    ```
    """

    display_names: list[str] = Field(
        ...,
        min_length=1,
        description="Non-empty list of model display names to check.",
    )

    @model_validator(mode="after")
    def validate_no_empty_names(self) -> "ModelCheckStatusRequest":
        """Reject empty or whitespace-only display names."""
        for name in self.display_names:
            if not name or not name.strip():
                raise ValueError("Model display names must be non-empty strings.")
        return self


class ModelStatusItem(BaseModel):
    """
    **Single model status item returned by check-status endpoint.**

    Contains the essential identification and status fields for a model.

    ## Attributes
    - `name` - Internal model identifier used by the backend
    - `display_name` - Human-readable model name
    - `install_status` - Current install status (`installed`, `not_installed`, `installing`, `failed`)

    ### Example
    ```json
    {
      "name": "yolo11n",
      "display_name": "YOLO 11n 640x640",
      "install_status": "installed"
    }
    ```
    """

    name: str = Field(..., description="Internal model identifier.")
    display_name: str = Field(..., description="Human-readable model name.")
    install_status: ModelInstallStatus = Field(
        ...,
        description="Current install status of the model.",
    )


class ModelCheckStatusResponse(BaseModel):
    """
    **Response body from POST /models/check-status.**

    Returns a list of models matching the requested display names,
    with their installation status. If a display name is not found,
    it is omitted from the response.

    ## Attributes
    - `models` - List of model status items

    ### Example
    ```json
    {
      "models": [
        {
          "name": "yolo11n",
          "display_name": "YOLO 11n 640x640",
          "install_status": "installed"
        },
        {
          "name": "mobilenet-v2-pytorch",
          "display_name": "MobileNet V2 PyTorch",
          "install_status": "not_installed"
        }
      ]
    }
    ```
    """

    models: list[ModelStatusItem] = Field(
        default_factory=list,
        description="List of model status items for requested display names.",
    )


class MetricSample(BaseModel):
    """
    **Single metric sample used in streaming metrics APIs.**

    ## Attributes
    - `name` - Metric name (e.g., "total_fps" or "cpu_usage")
    - `description` - Short human-readable description of the metric
    - `timestamp` - Unix timestamp in milliseconds when the sample was taken
    - `value` - Numeric value of the metric

    ### Example
    ```json
    {
      "name": "total_fps",
      "description": "Total FPS over all streams",
      "timestamp": 1715000000000,
      "value": 512.4
    }
    ```
    """

    name: str
    description: str
    timestamp: int
    value: float


class Video(BaseModel):
    """
    **Metadata for a single input video file.**

    ## Attributes
    - `filename` - Base name of the video file
    - `width` - Frame width in pixels
    - `height` - Frame height in pixels
    - `fps` - Frames per second for the stream
    - `frame_count` - Total number of frames in the file
    - `codec` - Normalized codec name (e.g., "h264" or "h265")
    - `duration` - Approximate duration in seconds
    - `source` - Origin of the video on disk (`auto` for auto-downloaded,
      `uploaded` for user-uploaded via `POST /videos/upload`)
    - `path` - Location of the file prefixed with its source directory name
      (e.g. `auto/traffic_1080p_h264.mp4` or `uploaded/myclip.mp4`).
      Clients can build a preview URL as
      `/assets/videos/input/{path}`.

    ### Example
    ```json
    [
      {
        "filename": "traffic_1080p_h264.mp4",
        "width": 1920,
        "height": 1080,
        "fps": 30.0,
        "frame_count": 900,
        "codec": "h264",
        "duration": 30.0,
        "source": "auto",
        "path": "auto/traffic_1080p_h264.mp4"
      }
    ]
    ```
    """

    filename: str
    width: int
    height: int
    fps: float
    frame_count: int
    codec: str
    duration: float
    source: VideoSource = Field(
        default=VideoSource.AUTO,
        description="Origin of the video on disk: 'auto' (auto-downloaded) or 'uploaded' (user-uploaded).",
    )
    path: str = Field(
        default="",
        description=(
            "Location of the file prefixed with its source directory name, "
            "for example 'auto/traffic_1080p_h264.mp4' or "
            "'uploaded/myclip.mp4'. Clients can build a preview URL as "
            "'/assets/videos/input/{path}'."
        ),
    )


class DefaultVideoDownloadState(str, Enum):
    AVAILABLE = "available"
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    DOWNLOADED = "downloaded"
    FAILED = "failed"
    CONFLICT = "conflict"


class DefaultVideoConversionState(str, Enum):
    NOT_CONVERTED = "not_converted"
    QUEUED = "queued"
    CONVERTING = "converting"
    CONVERTED = "converted"
    FAILED = "failed"
    CONFLICT = "conflict"
    UNSUPPORTED = "unsupported"


class DefaultVideoRecording(BaseModel):
    filename: str
    source: str
    status: DefaultVideoDownloadState
    hevc_filename: str
    conversion_status: DefaultVideoConversionState


class DefaultVideoDownloadRequest(BaseModel):
    filename: str


class DefaultVideoDownloadResponse(BaseModel):
    filename: str
    status: DefaultVideoDownloadState


class DefaultVideoConversionRequest(BaseModel):
    filename: str


class DefaultVideoConversionResponse(BaseModel):
    filename: str
    hevc_filename: str
    status: DefaultVideoConversionState


class VideoUploadError(BaseModel):
    """
    **Structured error body returned when a video upload is rejected.**

    Returned with HTTP 422 by `POST /videos/upload` when the submitted file
    fails any validation step (extension, size, container, codec, duplicate
    filename, or invalid video). The response also includes a `detail`
    field with a human-readable message so consumers can display it
    directly without mapping the `error` code.

    ## Attributes
    - `detail` - Human-readable error message suitable for direct display
      in the UI (for example: "Unsupported codec 'vp9'. Allowed codecs: h264, h265.").
    - `error` - Machine-readable error kind (see `VideoUploadErrorKind`).
    - `found` - Optional value that actually failed validation. The type
      depends on the error: a string for extension/codec/container,
      an integer (bytes) for size, or a filename for duplicates.
    - `allowed` - Optional list of accepted values for the failed check.
      Omitted when a list does not apply (for example for `file_exists`).

    ### Example (unsupported codec)
    ```json
    {
      "detail": "Unsupported codec 'vp9'. Allowed codecs: h264, h265.",
      "error": "unsupported_codec",
      "found": "vp9",
      "allowed": ["h264", "h265"]
    }
    ```

    ### Example (file too large)
    ```json
    {
      "detail": "File is too large (3221225472 bytes). Maximum allowed size is 2147483648 bytes.",
      "error": "file_too_large",
      "found": 3221225472,
      "allowed": [2147483648]
    }
    ```

    ### Example (duplicate filename)
    ```json
    {
      "detail": "A video with filename 'people.mp4' already exists.",
      "error": "file_exists",
      "found": "people.mp4",
      "allowed": null
    }
    ```
    """

    detail: str = Field(
        ...,
        description="Human-readable error message suitable for UI display.",
    )
    error: VideoUploadErrorKind = Field(
        ...,
        description="Machine-readable error kind.",
    )
    found: Optional[Union[str, int]] = Field(
        default=None,
        description="Value that actually failed validation (string, integer, or null).",
    )
    allowed: Optional[List[Union[str, int]]] = Field(
        default=None,
        description="List of accepted values for the failed check, or null when not applicable.",
    )


class ImageUploadError(BaseModel):
    """
    **Structured error body returned when an image archive upload is rejected.**

    Returned with HTTP 422 by `POST /images/upload` when the submitted
    archive fails any validation step (extension, size, layout, content,
    duplicate name, ...). Mirrors the shape of `VideoUploadError`: a
    human-readable `detail` plus a machine-readable `error` /
    `found` / `allowed` triple. The `found` and `allowed` fields are
    typed loosely (`Any` / `list[Any]`) because some checks return
    composite values such as a list of detected extensions or a pair of
    resolutions.

    ## Attributes
    - `detail` - Human-readable error message suitable for direct UI
      display.
    - `error` - Machine-readable error kind (see `ImageUploadErrorKind`).
    - `found` - Optional value that actually failed validation.
    - `allowed` - Optional list of accepted values for the failed check.

    ### Example (mixed image extensions)
    ```json
    {
      "detail": "Archive must contain images of exactly one type. Found multiple: ['jpg', 'png'].",
      "error": "archive_mixed_image_extensions",
      "found": ["jpg", "png"],
      "allowed": null
    }
    ```

    ### Example (subdirectories not allowed)
    ```json
    {
      "detail": "Archive must contain only files at the top level. Found nested entry 'subdir/foo.jpg'.",
      "error": "archive_contains_subdirectories",
      "found": "subdir/foo.jpg",
      "allowed": null
    }
    ```
    """

    detail: str = Field(
        ...,
        description="Human-readable error message suitable for UI display.",
    )
    error: ImageUploadErrorKind = Field(
        ...,
        description="Machine-readable error kind.",
    )
    found: Optional[Any] = Field(
        default=None,
        description="Value that actually failed validation, or null.",
    )
    allowed: Optional[List[Any]] = Field(
        default=None,
        description="List of accepted values for the failed check, or null.",
    )


class VideoExistsResponse(BaseModel):
    """
    **Response indicating whether a video file exists.**

    ## Attributes
    - `exists` - True if a file with the given basename exists in
      `AUTO_VIDEO_DIR` or `UPLOADED_VIDEO_DIR`, False otherwise
    - `filename` - The filename that was checked

    ### Example
    ```json
    {
      "exists": true,
      "filename": "traffic_1080p_h264.mp4"
    }
    ```
    """

    exists: bool = Field(
        ...,
        description="True if the video file exists, False otherwise.",
    )
    filename: str = Field(
        ...,
        description="The filename that was checked.",
    )


class ImageSet(BaseModel):
    """
    **Metadata for a single image set (directory of images).**

    ## Attributes
    - `name` - Name of the image set (directory name under
      `UPLOADED_IMAGES_DIR`; identical to the sanitized archive trunk).
    - `source_archive` - Original uploaded archive filename.
    - `image_count` - Number of image files in the set.
    - `extension` - Lowercase canonical extension shared by every image
      (`jpg`, `png`, `bmp` or `tif`).
    - `width` - Common image width in pixels.
    - `height` - Common image height in pixels.
    - `uploaded_at` - ISO-8601 UTC timestamp of when the set was created.

    ### Example
    ```json
    {
      "name": "traffic_dataset",
      "source_archive": "traffic_dataset.zip",
      "image_count": 120,
      "extension": "png",
      "width": 1920,
      "height": 1080,
      "uploaded_at": "2026-04-27T10:00:00Z"
    }
    ```
    """

    name: str = Field(..., description="Name of the image set directory.")
    source_archive: str = Field(
        default="",
        description="Original uploaded archive filename.",
    )
    image_count: int = Field(
        ...,
        description="Number of image files in the set.",
    )
    extension: str = Field(
        default="",
        description="Lowercase canonical image extension shared by every image.",
    )
    width: int = Field(
        default=0,
        description="Common image width in pixels.",
    )
    height: int = Field(
        default=0,
        description="Common image height in pixels.",
    )
    uploaded_at: str = Field(
        default="",
        description="ISO-8601 UTC timestamp of when the set was created.",
    )


class ImageSetExistsResponse(BaseModel):
    """
    **Response indicating whether an image set directory exists.**

    ## Attributes
    - `exists` - True if directory exists in INPUT_IMAGES_DIR, False otherwise
    - `name` - The image set name that was checked

    ### Example
    ```json
    {
      "exists": true,
      "name": "traffic_dataset"
    }
    ```
    """

    exists: bool = Field(
        ...,
        description="True if the image set directory exists, False otherwise.",
    )
    name: str = Field(
        ...,
        description="The image set name (directory) that was checked.",
    )


class ImageInfo(BaseModel):
    """
    **Metadata for a single image file inside an image set.**

    ## Attributes
    - `filename` - Relative path of the image inside the image set directory
    - `extension` - Lowercase file extension (without leading dot)
    - `size_bytes` - File size in bytes
    - `width` - Image width in pixels (null if unreadable)
    - `height` - Image height in pixels (null if unreadable)

    ### Example
    ```json
    {
      "filename": "frame_0001.jpg",
      "extension": "jpg",
      "size_bytes": 204812,
      "width": 1920,
      "height": 1080
    }
    ```
    """

    filename: str = Field(
        ...,
        description=(
            "Filename of the image, relative to the image set root "
            "(uses '/' as separator)."
        ),
    )
    extension: str = Field(
        ...,
        description="Lowercase image file extension without the leading dot.",
    )
    size_bytes: int = Field(
        ...,
        description="Size of the image file in bytes.",
    )
    width: Optional[int] = Field(
        None,
        description="Image width in pixels, or null if it could not be read.",
    )
    height: Optional[int] = Field(
        None,
        description="Image height in pixels, or null if it could not be read.",
    )


class CameraDetails(BaseModel):
    """
    **Base class for camera-specific details.**

    This is an abstract base class. Use USBCameraDetails or NetworkCameraDetails
    for specific camera types.
    """

    pass


class V4L2FormatSize(BaseModel):
    """
    **Single supported resolution with available frame rates for a V4L2 format.**

    ## Attributes
    - `width` - Resolution width in pixels
    - `height` - Resolution height in pixels
    - `fps_list` - List of available frame rates for this resolution
    """

    width: int
    height: int
    fps_list: List[float]


class V4L2Format(BaseModel):
    """
    **Single V4L2 pixel format with all supported resolutions and frame rates.**

    ## Attributes
    - `fourcc` - Four-character code identifying the pixel format (e.g., "YUYV", "MJPG")
    - `sizes` - List of supported resolutions with their available frame rates
    """

    fourcc: str
    sizes: List[V4L2FormatSize]


class V4L2BestCapture(BaseModel):
    """
    **Best capture configuration selected from available V4L2 formats.**

    ## Attributes
    - `fourcc` - Selected pixel format four-character code
    - `width` - Selected resolution width in pixels
    - `height` - Selected resolution height in pixels
    - `fps` - Selected frame rate
    """

    fourcc: str
    width: int
    height: int
    fps: float


class USBCameraDetails(CameraDetails):
    """
    **USB camera details including the best capture configuration.**

    Selected by the scoring algorithm from available V4L2 formats.

    ## Attributes
    - `device_path` - System device path (e.g., /dev/video0)
    - `best_capture` - Best capture configuration selected by scoring algorithm (optional)
    """

    device_path: str
    best_capture: Optional[V4L2BestCapture] = None


class NetworkCameraDetails(CameraDetails):
    """
    **Network camera details including ONVIF profiles and best profile.**

    The best profile is selected by the scoring algorithm.

    ## Attributes
    - `ip` - IP address of the camera
    - `port` - Port number for ONVIF communication
    - `profiles` - List of ONVIF profiles available on this camera (populated after authentication)
    - `best_profile` - Best profile selected by scoring algorithm (optional)
    """

    ip: str
    port: int
    profiles: list["CameraProfileInfo"]
    best_profile: Optional["CameraProfileInfo"] = None


class GigECapture(BaseModel):
    """
    **Capture configuration currently set on a GigE Vision camera.**

    ## Attributes
    - `pixel_format` - GenICam pixel format (e.g., "Mono8", "BayerRG8")
    - `width` - Frame width in pixels
    - `height` - Frame height in pixels
    - `fps` - Acquisition frame rate
    """

    pixel_format: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None


class GigECameraDetails(CameraDetails):
    """
    **GigE Vision camera details.**

    Identity fields may be missing when the camera could not be opened during
    discovery (e.g. it is streaming to another application).

    ## Attributes
    - `ip` - IP address of the camera
    - `vendor` - Camera vendor name (optional)
    - `model` - Camera model name (optional)
    - `serial` - Camera serial number (optional)
    - `current_capture` - Capture configuration currently set on the camera (optional)
    """

    ip: str
    vendor: Optional[str] = None
    model: Optional[str] = None
    serial: Optional[str] = None
    current_capture: Optional[GigECapture] = None


class Camera(BaseModel):
    """
    **Camera device information supporting USB, network and GigE Vision cameras.**

    Common attributes apply to all camera types. Type-specific details are stored
    in the details field which contains USBCameraDetails, NetworkCameraDetails
    or GigECameraDetails.

    ## Attributes
    - `device_id` - Unique identifier for the camera
    - `device_name` - Human-readable camera name
    - `device_type` - Type of camera (USB, NETWORK or GIGE)
    - `details` - Type-specific camera details (USBCameraDetails for USB,
      NetworkCameraDetails for NETWORK, GigECameraDetails for GIGE)

    ### Example (USB Camera)
    ```json
    {
      "device_id": "usb-camera-0",
      "device_name": "Integrated Camera",
      "device_type": "USB",
      "details": {
        "device_path": "/dev/video0",
        "best_capture": {
          "fourcc": "YUYV",
          "width": 1920,
          "height": 1080,
          "fps": 30
        }
      }
    }
    ```

    ### Example (Network Camera)
    ```json
    {
      "device_id": "network-camera-192.168.1.100-80",
      "device_name": "ONVIF Camera 192.168.1.100",
      "device_type": "NETWORK",
      "details": {
        "ip": "192.168.1.100",
        "port": 80,
        "profiles": [
          {
            "name": "Profile_1",
            "rtsp_url": "rtsp://192.168.1.100:554/stream1",
            "resolution": "1920x1080",
            "encoding": "H264",
            "framerate": 30,
            "bitrate": 4096
          }
        ],
        "best_profile": {
          "name": "Profile_1",
          "rtsp_url": "rtsp://192.168.1.100:554/stream1",
          "resolution": "1920x1080",
          "encoding": "H264",
          "framerate": 30,
          "bitrate": 4096
        }
      }
    }
    ```

    ### Example (GigE Vision Camera)
    ```json
    {
      "device_id": "gige-camera-basler-12345678",
      "device_name": "Basler acA1920-25gc",
      "device_type": "GIGE",
      "details": {
        "ip": "192.168.1.50",
        "vendor": "Basler",
        "model": "acA1920-25gc",
        "serial": "12345678",
        "current_capture": {
          "pixel_format": "BayerRG8",
          "width": 1920,
          "height": 1080,
          "fps": 25.0
        }
      }
    }
    ```
    """

    device_id: str
    device_name: str
    device_type: CameraType
    details: Union[USBCameraDetails, NetworkCameraDetails, GigECameraDetails]


class CameraProfilesRequest(BaseModel):
    """
    **Request model for camera profile retrieval.**

    Camera ID is provided in the path parameter.

    ## Attributes
    - `username` - Username for ONVIF authentication
    - `password` - Password for ONVIF authentication

    ### Example
    ```json
    {
      "username": "admin",
      "password": "password123"
    }
    ```
    """

    username: str
    password: str


class CameraProfileInfo(BaseModel):
    """
    **Detailed ONVIF camera profile information.**

    ## Attributes
    - `name` - Profile name
    - `rtsp_url` - RTSP stream URL
    - `resolution` - Video resolution (e.g., "1920x1080")
    - `encoding` - Video encoding format (e.g., "H264", "MPEG4")
    - `framerate` - Frame rate limit
    - `bitrate` - Bitrate limit

    ### Example
    ```json
    {
      "name": "Profile_1",
      "rtsp_url": "rtsp://192.168.1.100:554/stream1",
      "resolution": "1920x1080",
      "encoding": "H264",
      "framerate": 30,
      "bitrate": 4096
    }
    ```
    """

    name: str
    rtsp_url: Optional[str] = None
    resolution: Optional[str] = None
    encoding: Optional[str] = None
    framerate: Optional[int] = None
    bitrate: Optional[int] = None


class CameraAuthResponse(BaseModel):
    """
    **Response model for camera authentication attempt.**

    Returns the authenticated camera with populated ONVIF profiles.
    After successful authentication, the camera's profile list is updated
    with all available ONVIF profiles from the device.

    ## Attributes
    - `camera` - Camera object with updated profile list (includes all ONVIF profiles available on the device)

    ### Example
    ```json
    {
      "camera": {
        "device_id": "network-camera-192.168.1.100-80",
        "device_name": "ONVIF Camera 192.168.1.100",
        "device_type": "NETWORK",
        "details": {
          "ip": "192.168.1.100",
          "port": 80,
          "profiles": [...]
        }
      }
    }
    ```
    """

    camera: Camera = Field(
        ...,
        description="Camera object with populated ONVIF profiles after successful authentication.",
    )
