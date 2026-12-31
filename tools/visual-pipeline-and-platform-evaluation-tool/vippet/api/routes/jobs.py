# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import asyncio
import logging
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, Response, StreamingResponse

import api.api_schemas as schemas
from api.dependencies.audio_jobs import get_audio_pipeline_job_manager
from api.pagination import PageParams, page_params, set_total_count
from audio_errors import AudioJobNotFoundError, AudioJobNotRunningError
from graph import Graph
from internal_types import (
    InternalAudioJobState,
    InternalAudioPipelineJob,
    InternalBenchmarkJobStatus,
    InternalBenchmarkJobSummary,
    InternalDensityJobStatus,
    InternalDensityJobSummary,
    InternalLatencyMetrics,
    InternalModelDownloadJobState,
    InternalModelDownloadJobStatus,
    InternalModelDownloadJobSummary,
    InternalOptimizationJobState,
    InternalOptimizationJobStatus,
    InternalOptimizationJobSummary,
    InternalPerformanceJobStatus,
    InternalPerformanceJobSummary,
    InternalPipelineStreamSpec,
    InternalTestJobState,
    InternalValidationJobState,
    InternalValidationJobStatus,
    InternalValidationJobSummary,
)
from managers.benchmark_manager import BenchmarkManager
from managers.audio_pipeline_job_manager import AudioPipelineJobManager
from managers.metadata_manager import MetadataManager
from managers.model_manager import ModelManager
from managers.optimization_manager import OptimizationManager
from managers.tests_manager import TestsManager
from managers.validation_manager import ValidationManager

# Maximum number of records that can be requested in a single snapshot query
METADATA_SNAPSHOT_LIMIT = 1000

router = APIRouter()
logger = logging.getLogger("api.routes.jobs")

AudioJobManagerDependency = Annotated[
    AudioPipelineJobManager,
    Depends(get_audio_pipeline_job_manager),
]


def _audio_job_to_api_summary(job: InternalAudioPipelineJob) -> schemas.AudioJobSummary:
    return schemas.AudioJobSummary(
        id=job.id,
        pipeline_id=job.pipeline_id,
        pipeline_name=job.pipeline_name,
        operation=job.operation.value,
        variant_id=job.variant_id,
        variant_name=job.variant_name,
        device=job.device,
        state=schemas.AudioJobState(job.status.value),
        created_at=job.created_at,
        modified_at=job.modified_at,
        service_round_trip_ms=job.service_round_trip_ms,
        artifact_available=job.artifact_path is not None,
        error=job.error,
    )


def _audio_job_to_api_status(job: InternalAudioPipelineJob) -> schemas.AudioJobStatus:
    summary = _audio_job_to_api_summary(job)
    return schemas.AudioJobStatus(
        **summary.model_dump(),
        transcript=job.transcript,
        artifact_url=(
            f"/api/v1/voice/jobs/{job.id}/artifact"
            if job.artifact_path is not None
            else None
        ),
    )


def get_test_job_status(job_id: str, job_type: str):
    internal_status = TestsManager().get_job_status(job_id)
    if internal_status is None:
        logger.warning("%s job %s not found", job_type, job_id)
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"{job_type} job {job_id} not found"
            ).model_dump(),
            status_code=404,
        )
    # Convert internal status to API status
    if isinstance(internal_status, InternalPerformanceJobStatus):
        return _performance_job_to_api_status(internal_status)
    elif isinstance(internal_status, InternalDensityJobStatus):
        return _density_job_to_api_status(internal_status)
    logger.error(
        "Unexpected job status type %s for job %s",
        type(internal_status).__name__,
        job_id,
    )
    return JSONResponse(
        content=schemas.MessageResponse(
            message=f"Unexpected job status type for job {job_id}"
        ).model_dump(),
        status_code=500,
    )


def stop_test_job_handler(job_id: str):
    """
    Common handler for stopping test jobs (performance or density).

    This helper function encapsulates the shared logic for stopping test jobs
    and mapping the outcome to appropriate HTTP status codes.

    Parameters
    ----------
    job_id : str
        Identifier of the test job to stop.

    Returns
    -------
    MessageResponse | JSONResponse
        A :class:`MessageResponse` instance (directly for success; wrapped
        in :class:`JSONResponse` for non-200 cases) describing the result
        of the stop attempt.
    """
    success, message = TestsManager().stop_job(job_id)
    response = schemas.MessageResponse(message=message)
    if success:
        return response
    if "not found" in message.lower() or "no active runner found" in message.lower():
        logger.warning("Failed to stop job %s: %s", job_id, message)
        return JSONResponse(
            content=response.model_dump(),
            status_code=404,
        )
    if "not running" in message.lower():
        logger.warning(
            "Job %s stop requested but job is not running: %s", job_id, message
        )
        return JSONResponse(
            content=response.model_dump(),
            status_code=409,
        )
    logger.error("Unexpected error while stopping job %s: %s", job_id, message)
    return JSONResponse(
        content=response.model_dump(),
        status_code=500,
    )


def stop_benchmark_job_handler(job_id: str):
    """Common handler for stopping benchmark suite orchestration jobs."""
    success, message = BenchmarkManager().stop_job(job_id)
    response = schemas.MessageResponse(message=message)
    if success:
        return response
    if "not found" in message.lower():
        logger.warning("Failed to stop benchmark job %s: %s", job_id, message)
        return JSONResponse(
            content=response.model_dump(),
            status_code=404,
        )
    if "not running" in message.lower():
        logger.warning(
            "Benchmark job %s stop requested but job is not running: %s",
            job_id,
            message,
        )
        return JSONResponse(
            content=response.model_dump(),
            status_code=409,
        )
    logger.error(
        "Unexpected error while stopping benchmark job %s: %s", job_id, message
    )
    return JSONResponse(
        content=response.model_dump(),
        status_code=500,
    )


@router.get(
    "/audio/status",
    operation_id="get_audio_statuses",
    response_model=list[schemas.AudioJobSummary],
    responses={200: {"content": {"application/json": {"example": []}}}},
)
async def get_audio_statuses(
    manager: AudioJobManagerDependency,
    response: Response,
    page: PageParams = Depends(page_params),
    status: schemas.AudioJobState | None = Query(None),
) -> list[schemas.AudioJobSummary]:
    """
    # List Audio Job Statuses

    ## Operation
    Return job summaries without transcripts or internal artifact paths.
    Running jobs come first, then finished ones, both newest first.

    ## Parameters
    - `limit` *(optional, 1-500)* - Maximum number of jobs; all jobs when omitted
    - `offset` *(optional, default 0)* - Number of matching jobs to skip
    - `status` *(optional)* - Only jobs in this state: `RUNNING`, `COMPLETED`, `FAILED`

    ## Response Headers
    - `X-Total-Count` - Number of jobs matching the filter, ignoring `limit` and `offset`

    ## Example
    `GET /api/v1/jobs/audio/status` returns `[]` when no audio jobs have been started.

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 200 | Audio job summaries, possibly empty |
    | 422 | Invalid `limit`, `offset` or `status` |
    | 503 | Voice initialization failed |
    """
    jobs, total = await manager.list_jobs_page(
        limit=page.limit,
        offset=page.offset,
        status=None if status is None else InternalAudioJobState(status.value),
    )
    set_total_count(response, total)
    return [_audio_job_to_api_summary(job) for job in jobs]


@router.get(
    "/audio/{job_id}/status",
    operation_id="get_audio_job_status",
    response_model=schemas.AudioJobStatus,
    responses={
        200: {
            "content": {
                "application/json": {
                    "example": {
                        "id": "audio-job-123",
                        "pipeline_id": "speech-to-text",
                        "pipeline_name": "Speech to Text",
                        "operation": "speech_to_text",
                        "variant_id": "cpu",
                        "variant_name": "CPU",
                        "device": "CPU",
                        "state": "COMPLETED",
                        "created_at": "2026-11-27T12:00:00Z",
                        "modified_at": "2026-11-27T12:00:01Z",
                        "service_round_trip_ms": 125.0,
                        "artifact_available": False,
                        "error": None,
                        "transcript": "Hello world",
                        "artifact_url": None,
                    }
                }
            }
        }
    },
)
async def get_audio_job_status(
    job_id: str,
    manager: AudioJobManagerDependency,
) -> schemas.AudioJobStatus:
    """
    # Get Audio Job Status

    ## Parameters
    - `job_id`: ID returned when starting an audio pipeline run.

    ## Example
    `GET /api/v1/jobs/audio/audio-job-123/status` returns the job state and, on successful transcription, `transcript: "Hello world"`.

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 200 | Job state, transcript, and public artifact URL when available |
    | 404 | Job does not exist |
    | 503 | Voice initialization failed |
    """
    job = await manager.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Audio pipeline job not found.")
    return _audio_job_to_api_status(job)


@router.delete(
    "/audio/{job_id}",
    operation_id="stop_audio_job",
    summary="Stop a running audio job",
    response_model=None,
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.MessageResponse,
            "content": {
                "application/json": {
                    "example": {"message": "Job audio-job-123 stopped"}
                }
            },
        },
        404: {
            "description": "Audio job not found",
            "model": schemas.MessageResponse,
        },
        409: {
            "description": "Audio job not running",
            "model": schemas.MessageResponse,
        },
    },
)
async def stop_audio_job(
    job_id: str,
    manager: AudioJobManagerDependency,
) -> schemas.MessageResponse | JSONResponse:
    """
    # Stop Audio Job

    ## Operation
    Request cancellation of a running speech-to-text or text-to-speech job.
    A cancelled job completes without a transcript or audio artifact.

    ## Example
    `DELETE /api/v1/jobs/audio/audio-job-123` returns:
    ```json
    {"message": "Job audio-job-123 stopped"}
    ```

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 200 | Cancellation completed |
    | 404 | Job does not exist |
    | 409 | Job is no longer running |
    | 503 | Voice initialization failed |
    """
    try:
        await manager.cancel_job(job_id)
    except (AudioJobNotFoundError, AudioJobNotRunningError) as exc:
        message = str(exc)
        logger.warning("Failed to stop audio job %s: %s", job_id, message)
        return JSONResponse(
            content=schemas.MessageResponse(message=message).model_dump(),
            status_code=404 if isinstance(exc, AudioJobNotFoundError) else 409,
        )
    return schemas.MessageResponse(message=f"Job {job_id} stopped")


@router.get(
    "/tests/performance/status",
    operation_id="get_performance_statuses",
    summary="List all performance test jobs",
    response_model=list[schemas.PerformanceJobStatus],
)
def get_performance_statuses(
    response: Response,
    page: PageParams = Depends(page_params),
    state: schemas.TestJobState | None = Query(None),
):
    """
    **List statuses of all performance test jobs.**

    ## Operation

    Reads current state and metrics for every performance test job created via the performance test API.

    ## Parameters
    - `limit` *(optional, 1-500)* - Maximum number of jobs; all jobs when omitted
    - `offset` *(optional, default 0)* - Number of matching jobs to skip
    - `state` *(optional)* - Only jobs in this state: `RUNNING`, `COMPLETED`, `FAILED`

    ## Response Headers
    - `X-Total-Count` - Number of jobs matching the filter, ignoring `limit` and `offset`

    ## Response Format

    | Code | Description |
    |------|-------------|
    | 200  | JSON array of PerformanceJobStatus objects |
    | 422  | Invalid `limit`, `offset` or `state` |
    | 500  | Unexpected internal error |

    ## Conditions

    ### ✅ Success
    - TestsManager is initialized
    - Zero or more jobs may be present

    ### ❌ Failure
    - Internal errors → 500

    ## Example Response

    ```json
    [
      {
        "id": "job123",
        "start_time": 1715000000000,
        "elapsed_time": 120000,
        "state": "RUNNING",
        "details": [],
        "total_fps": 480.0,
        "per_stream_fps": 30.0,
        "min_stream_fps": 27.5,
        "total_streams": 16,
        "streams_per_pipeline": [
          {"id": "pipeline-1", "streams": 8},
          {"id": "pipeline-2", "streams": 8}
        ],
        "video_output_paths": {
          "pipeline-1": ["/outputs/job123-p1-0.mp4"]
        }
      }
    ]
    ```
    """
    jobs, total = TestsManager().get_job_statuses_page(
        InternalPerformanceJobStatus,
        limit=page.limit,
        offset=page.offset,
        state=None if state is None else InternalTestJobState(state.value),
    )
    set_total_count(response, total)
    return [_performance_job_to_api_status(job) for job in jobs]


@router.get(
    "/tests/performance/{job_id}/status",
    operation_id="get_performance_job_status",
    summary="Get performance test job status",
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.PerformanceJobStatus,
        },
        404: {"description": "Job not found", "model": schemas.MessageResponse},
        500: {"description": "Unexpected error", "model": schemas.MessageResponse},
    },
)
def get_performance_job_status(job_id: str):
    """
    **Get detailed status of a single performance test job.**

    ## Operation

    Retrieves current state, timings, FPS metrics, and output paths for a specific performance test job.

    ## Path Parameters

    - `job_id`: Identifier of the performance job to inspect

    ## Response Codes

    | Code | Description |
    |------|-------------|
    | 200  | PerformanceJobStatus with current state, timings, FPS and output paths |
    | 404  | Job with given id does not exist |
    | 500  | Unexpected internal error |

    ## Conditions

    ### ✅ Success
    - Job with given id exists in TestsManager

    ### ❌ Failure
    - Unknown job id → 404
    - Unexpected job status type → 500

    ## Examples

    Success (200):
    ```json
    {
      "id": "job123",
      "start_time": 1715000000000,
      "elapsed_time": 60000,
      "state": "COMPLETED",
      "details": ["Pipeline completed successfully"],
      "total_fps": 480.0,
      "per_stream_fps": 30.0,
      "min_stream_fps": 27.5,
      "total_streams": 16,
      "streams_per_pipeline": [
        {"id": "pipeline-1", "streams": 8},
        {"id": "pipeline-2", "streams": 8}
      ],
      "video_output_paths": {
        "pipeline-1": ["/outputs/job123-p1-0.mp4"]
      }
    }
    ```

    Error (404):
    ```json
    {
      "message": "Performance job job123 not found"
    }
    ```

    Error (500):
    ```json
    {
      "message": "Unexpected job status type for job job123"
    }
    ```
    """
    return get_test_job_status(job_id, "Performance")


@router.get(
    "/tests/performance/{job_id}",
    operation_id="get_performance_job_summary",
    summary="Get performance test job summary",
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.PerformanceJobSummary,
        },
        404: {"description": "Job not found", "model": schemas.MessageResponse},
    },
)
def get_performance_job_summary(job_id: str):
    """
    **Get a short summary of a performance test job.**

    ## Operation

    Retrieves the job id and original PerformanceTestSpec for a specific job.

    ## Path Parameters

    - `job_id`: Identifier of the performance job created earlier

    ## Response Codes

    | Code | Description |
    |------|-------------|
    | 200  | PerformanceJobSummary with job id and original request |
    | 404  | Job does not exist |

    ## Conditions

    ### ✅ Success
    - Job exists in TestsManager

    ### ❌ Failure
    - Unknown job id → 404

    ## Example Response

    ```json
    {
      "id": "job123",
      "request": {
        "pipeline_performance_specs": [
          {"id": "pipeline-1", "streams": 8}
        ],
        "video_output": {
          "enabled": false,
          "encoder_device": {"device_name": "GPU", "gpu_id": 0}
        }
      }
    }
    ```
    """
    internal_summary = TestsManager().get_job_summary(job_id)
    if internal_summary is None:
        logger.warning("Performance job summary requested for unknown job %s", job_id)
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"Job {job_id} not found"
            ).model_dump(),
            status_code=404,
        )
    return _test_summary_to_api(internal_summary)


@router.delete(
    "/tests/performance/{job_id}",
    operation_id="stop_performance_test_job",
    summary="Stop a running performance test job",
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.MessageResponse,
        },
        404: {
            "description": "Performance test job not found",
            "model": schemas.MessageResponse,
        },
        409: {
            "description": "Performance test job not running",
            "model": schemas.MessageResponse,
        },
        500: {
            "description": "Unexpected error",
            "model": schemas.MessageResponse,
        },
    },
)
def stop_performance_test_job(job_id: str):
    """
    **Stop a running performance test job.**

    ## Operation

    Requests cancellation of a RUNNING performance test job.

    ## Path Parameters

    - `job_id`: Identifier of the performance test job to stop

    ## Response Codes

    | Code | Description |
    |------|-------------|
    | 200  | Job was RUNNING and cancellation was successfully requested |
    | 404  | Job id is unknown or there is no active runner |
    | 409  | Job exists but is not in RUNNING state |
    | 500  | Unexpected error occurs while stopping |

    ## Conditions

    ### ✅ Success
    - Job exists and state == RUNNING
    - TestsManager.stop_job() returns success

    ### ❌ Failure
    - TestsManager.stop_job() returns "not found" / "no active runner" → 404
    - TestsManager.stop_job() returns "not running" → 409
    - Any other error from stop_job() → 500

    ## Examples

    Success (200):
    ```json
    {
      "message": "Job job123 stopped"
    }
    ```

    Conflict (409):
    ```json
    {
      "message": "Job job123 is not running (state: COMPLETED)"
    }
    ```
    """
    return stop_test_job_handler(job_id)


@router.get(
    "/tests/performance/{job_id}/metadata/{pipeline_id}/{file_index}",
    operation_id="get_performance_job_metadata_snapshot",
    summary="Get metadata snapshot for a specific pipeline stream",
    response_class=JSONResponse,
    responses={
        200: {
            "description": "List of metadata records for the specified pipeline stream",
            "content": {
                "application/json": {
                    "schema": {"type": "array", "items": {"type": "object"}}
                }
            },
        },
        404: {
            "description": "Job, pipeline, or file index not found",
            "model": schemas.MessageResponse,
        },
    },
)
def get_performance_job_metadata_for_stream(
    job_id: str,
    pipeline_id: str,
    file_index: int,
    limit: int = Query(default=100, ge=1, le=METADATA_SNAPSHOT_LIMIT),
):
    """
    **Return the most recent metadata records for a specific pipeline stream.**

    ## Operation

    Returns a snapshot of up to ``limit`` JSON records read directly from disk,
    written by the ``gvametapublish`` element identified by *pipeline_id* and
    the per-pipeline *file_index*.  Records remain available after the job
    completes.

    ## Path Parameters

    - `job_id`: Identifier of the performance job
    - `pipeline_id`: Pipeline identifier
    - `file_index`: Zero-based index of the metadata file within that pipeline

    ## Query Parameters

    - `limit` *(optional, default 100, max 1000)*: Maximum number of records to return

    ## Response Codes

    | Code | Description |
    |------|-------------|
    | 200  | JSON array of metadata records (may be empty) |
    | 404  | Job id, pipeline id, or file index is unknown |
    """
    if not MetadataManager().job_exists(job_id):
        internal_status = TestsManager().get_job_status(job_id)
        if internal_status is None:
            return JSONResponse(
                content=schemas.MessageResponse(
                    message=f"Performance job {job_id} not found"
                ).model_dump(),
                status_code=404,
            )
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"No metadata available for job {job_id}. "
                "The pipeline may not include a gvametapublish element writing to a file."
            ).model_dump(),
            status_code=404,
        )

    global_index = MetadataManager().resolve_file_index(job_id, pipeline_id, file_index)
    if global_index is None:
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"Pipeline '{pipeline_id}' or file index {file_index} not found for job {job_id}."
            ).model_dump(),
            status_code=404,
        )
    records = MetadataManager().get_snapshot(
        job_id, file_index=global_index, limit=limit
    )
    return JSONResponse(content=records)


@router.get(
    "/tests/performance/{job_id}/metadata/{pipeline_id}/{file_index}/stream",
    operation_id="stream_performance_job_metadata",
    summary="Stream metadata from a running performance test job via SSE",
    responses={
        200: {
            "description": "SSE stream of metadata records",
            "content": {"text/event-stream": {}},
        },
        204: {"description": "Job finished; no further metadata will be produced"},
        404: {"description": "Job not found", "model": schemas.MessageResponse},
    },
)
async def stream_performance_job_metadata(
    job_id: str, pipeline_id: str, file_index: int
):
    """
    **Stream live metadata records from gvametapublish via Server-Sent Events.**

    ## Operation

    Opens a persistent HTTP connection and pushes each new JSON record emitted
    by the ``gvametapublish`` GStreamer element as an SSE ``data:`` event.
    The stream terminates automatically when the pipeline finishes.
    A padding comment is sent on connect and a ``": keepalive"`` comment every
    10 s, so buffering proxies release the response instead of holding it until
    the stream closes.

    ## Path Parameters

    - `job_id`: Identifier of the performance job to stream metadata from

    ## Response Format

    ``text/event-stream`` — each event is:
    ```
    data: {<json record>}\n\n
    ```

    ## Response Codes

    | Code | Description |
    |------|-------------|
    | 200  | SSE stream opened |
    | 204  | Job has finished; the client should not reconnect |
    | 404  | Job id is unknown or no metadata is available for this job |
    """
    if not MetadataManager().job_exists(job_id):
        internal_status = await asyncio.to_thread(TestsManager().get_job_status, job_id)
        if internal_status is None:
            return JSONResponse(
                content=schemas.MessageResponse(
                    message=f"Performance job {job_id} not found"
                ).model_dump(),
                status_code=404,
            )
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"No metadata stream available for job {job_id}. "
                "The pipeline may not include a gvametapublish element writing to a file."
            ).model_dump(),
            status_code=404,
        )

    if not MetadataManager().is_tailing(job_id):
        # EventSource reconnects after a normal close; 204 tells it to stop for good.
        return Response(status_code=204)

    global_index = MetadataManager().resolve_file_index(job_id, pipeline_id, file_index)
    if global_index is None:
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"Pipeline '{pipeline_id}' or file index {file_index} not found for job {job_id}."
            ).model_dump(),
            status_code=404,
        )

    async def _event_generator():
        async for line in MetadataManager().stream_events(job_id, global_index):
            # Keepalive comments are already formatted by MetadataManager
            if line.startswith(":"):
                yield line
            else:
                yield f"data: {line}\n\n"

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/tests/density/status",
    operation_id="get_density_statuses",
    summary="List all density test jobs",
    response_model=list[schemas.DensityJobStatus],
)
def get_density_statuses(
    response: Response,
    page: PageParams = Depends(page_params),
    state: schemas.TestJobState | None = Query(None),
):
    """
    **List statuses of all density test jobs.**

    ## Operation

    Reads current state and metrics for every density test job.

    ## Parameters
    - `limit` *(optional, 1-500)* - Maximum number of jobs; all jobs when omitted
    - `offset` *(optional, default 0)* - Number of matching jobs to skip
    - `state` *(optional)* - Only jobs in this state: `RUNNING`, `COMPLETED`, `FAILED`

    ## Response Headers
    - `X-Total-Count` - Number of jobs matching the filter, ignoring `limit` and `offset`

    ## Response Format

    | Code | Description |
    |------|-------------|
    | 200  | JSON array of DensityJobStatus objects |
    | 422  | Invalid `limit`, `offset` or `state` |

    ## Conditions

    ### ✅ Success
    - TestsManager is initialized

    ## Example Response

    ```json
    [
      {
        "id": "job456",
        "start_time": 1715000000000,
        "elapsed_time": 45000,
        "state": "RUNNING",
        "details": [],
        "total_fps": null,
        "per_stream_fps": 28.5,
        "min_stream_fps": 25.1,
        "total_streams": 32,
        "streams_per_pipeline": [
          {"id": "pipeline-1", "streams": 16},
          {"id": "pipeline-2", "streams": 16}
        ],
        "video_output_paths": {
          "pipeline-1": ["/outputs/job456-p1-0.mp4"]
        }
      }
    ]
    ```
    """
    jobs, total = TestsManager().get_job_statuses_page(
        InternalDensityJobStatus,
        limit=page.limit,
        offset=page.offset,
        state=None if state is None else InternalTestJobState(state.value),
    )
    set_total_count(response, total)
    return [_density_job_to_api_status(job) for job in jobs]


@router.get(
    "/tests/density/{job_id}/status",
    operation_id="get_density_job_status",
    summary="Get density test job status",
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.DensityJobStatus,
        },
        404: {"description": "Job not found", "model": schemas.MessageResponse},
        500: {"description": "Unexpected error", "model": schemas.MessageResponse},
    },
)
def get_density_job_status(job_id: str):
    """
    **Get detailed status of a single density test job.**

    ## Operation

    Retrieves current state, timings, and FPS metrics for a specific density test job.

    ## Path Parameters

    - `job_id`: Identifier of the density job to inspect

    ## Response Codes

    | Code | Description |
    |------|-------------|
    | 200  | DensityJobStatus for the given job |
    | 404  | Job id is unknown |
    | 500  | Unexpected internal error |

    ## Conditions

    ### ✅ Success
    - Job with given id exists in TestsManager

    ### ❌ Failure
    - Unknown job id → 404
    - Unexpected job status type → 500

    ## Examples

    Error (404):
    ```json
    {
      "message": "Density job job456 not found"
    }
    ```

    Error (500):
    ```json
    {
      "message": "Unexpected job status type for job job456"
    }
    ```
    """
    return get_test_job_status(job_id, "Density")


@router.get(
    "/tests/density/{job_id}",
    operation_id="get_density_job_summary",
    summary="Get density test job summary",
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.DensityJobSummary,
        },
        404: {"description": "Job not found", "model": schemas.MessageResponse},
    },
)
def get_density_job_summary(job_id: str):
    """
    **Get a short summary of a density test job.**

    ## Operation

    Retrieves the job id and original DensityTestSpec for a specific job.

    ## Path Parameters

    - `job_id`: Identifier of the density job created earlier

    ## Response Codes

    | Code | Description |
    |------|-------------|
    | 200  | DensityJobSummary with job id and original request |
    | 404  | Job does not exist |

    ## Conditions

    ### ✅ Success
    - Job exists in TestsManager

    ### ❌ Failure
    - Unknown job id → 404

    ## Example Response

    ```json
    {
      "id": "job456",
      "request": {
        "fps_floor": 30,
        "pipeline_density_specs": [
          {"id": "pipeline-1", "stream_rate": 50},
          {"id": "pipeline-2", "stream_rate": 50}
        ],
        "video_output": {
          "enabled": false,
          "encoder_device": {"device_name": "GPU", "gpu_id": 0}
        }
      }
    }
    ```
    """
    internal_summary = TestsManager().get_job_summary(job_id)
    if internal_summary is None:
        logger.warning("Density job summary requested for unknown job %s", job_id)
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"Job {job_id} not found"
            ).model_dump(),
            status_code=404,
        )
    return _test_summary_to_api(internal_summary)


@router.delete(
    "/tests/density/{job_id}",
    operation_id="stop_density_test_job",
    summary="Stop a running density test job",
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.MessageResponse,
        },
        404: {
            "description": "Density test job not found",
            "model": schemas.MessageResponse,
        },
        409: {
            "description": "Density test job not running",
            "model": schemas.MessageResponse,
        },
        500: {
            "description": "Unexpected error",
            "model": schemas.MessageResponse,
        },
    },
)
def stop_density_test_job(job_id: str):
    """
    **Stop a running density test job.**

    ## Operation

    Requests cancellation of a RUNNING density test job.

    ## Path Parameters

    - `job_id`: Identifier of the density test job to stop

    ## Response Codes

    | Code | Description |
    |------|-------------|
    | 200  | Job was RUNNING and cancellation was successfully requested |
    | 404  | Job id is unknown or there is no active runner |
    | 409  | Job exists but is not RUNNING |
    | 500  | Unexpected error |

    ## Conditions

    Same status mapping logic as stop_performance_test_job.
    """
    return stop_test_job_handler(job_id)


@router.get(
    "/tests/benchmark/status",
    operation_id="get_benchmark_statuses",
    summary="List all benchmark suite jobs",
    response_model=list[schemas.BenchmarkJobStatus],
)
def get_benchmark_statuses(
    response: Response,
    page: PageParams = Depends(page_params),
    state: schemas.TestJobState | None = Query(None),
):
    """
    # List Benchmark Suite Jobs

    ## Operation
    Return the status of benchmark-suite orchestration jobs: unfinished jobs
    first, then finished ones, each newest first.

    ## Parameters
    - `limit` *(optional, 1-500)* - Maximum number of jobs; all jobs when omitted
    - `offset` *(optional, default 0)* - Number of matching jobs to skip
    - `state` *(optional)* - Only jobs in this state: `RUNNING`, `COMPLETED`, `FAILED`

    ## Response Headers
    - `X-Total-Count` - Number of jobs matching the filter, ignoring `limit` and `offset`

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 200 | BenchmarkJobStatus objects, possibly empty |
    | 422 | Invalid `limit`, `offset` or `state` |

    ## Example
    `GET /api/v1/jobs/tests/benchmark/status?limit=10&state=COMPLETED`
    """
    jobs, total = BenchmarkManager().get_job_statuses_page(
        limit=page.limit,
        offset=page.offset,
        state=None if state is None else InternalTestJobState(state.value),
    )
    set_total_count(response, total)
    return [_benchmark_job_to_api_status(job) for job in jobs]


@router.get(
    "/tests/benchmark/{job_id}/status",
    operation_id="get_benchmark_job_status",
    summary="Get benchmark suite job status",
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.BenchmarkJobStatus,
        },
        404: {"description": "Job not found", "model": schemas.MessageResponse},
    },
)
def get_benchmark_job_status(job_id: str):
    """Get detailed status of a single benchmark-suite orchestration job."""
    internal_status = BenchmarkManager().get_job_status(job_id)
    if internal_status is None:
        logger.warning("Benchmark job %s not found", job_id)
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"Job {job_id} not found"
            ).model_dump(),
            status_code=404,
        )
    return _benchmark_job_to_api_status(internal_status)


@router.get(
    "/tests/benchmark/{job_id}",
    operation_id="get_benchmark_job_summary",
    summary="Get benchmark suite job summary",
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.BenchmarkJobSummary,
        },
        404: {"description": "Job not found", "model": schemas.MessageResponse},
    },
)
def get_benchmark_job_summary(job_id: str):
    """Get a short summary of a benchmark-suite orchestration job."""
    internal_summary = BenchmarkManager().get_job_summary(job_id)
    if internal_summary is None:
        logger.warning("Benchmark job summary requested for unknown job %s", job_id)
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"Job {job_id} not found"
            ).model_dump(),
            status_code=404,
        )
    return _benchmark_summary_to_api(internal_summary)


@router.delete(
    "/tests/benchmark/{job_id}",
    operation_id="stop_benchmark_job",
    summary="Stop a running benchmark suite job",
    responses={
        200: {"description": "Job stopped", "model": schemas.MessageResponse},
        404: {"description": "Job not found", "model": schemas.MessageResponse},
        409: {"description": "Job not running", "model": schemas.MessageResponse},
        500: {"description": "Unexpected error", "model": schemas.MessageResponse},
    },
)
def stop_benchmark_job(job_id: str):
    """Stop a running benchmark-suite orchestration job."""
    return stop_benchmark_job_handler(job_id)


@router.get(
    "/optimization/status",
    operation_id="get_optimization_statuses",
    summary="List all optimization jobs",
    response_model=list[schemas.OptimizationJobStatus],
)
def get_optimization_statuses(
    response: Response,
    page: PageParams = Depends(page_params),
    state: schemas.OptimizationJobState | None = Query(None),
):
    """
    **List statuses of all optimization jobs.**

    ## Operation

    Reads current state and results for every optimization job.

    ## Parameters
    - `limit` *(optional, 1-500)* - Maximum number of jobs; all jobs when omitted
    - `offset` *(optional, default 0)* - Number of matching jobs to skip
    - `state` *(optional)* - Only jobs in this state: `RUNNING`, `COMPLETED`, `FAILED`

    ## Response Headers
    - `X-Total-Count` - Number of jobs matching the filter, ignoring `limit` and `offset`

    ## Response Format

    | Code | Description |
    |------|-------------|
    | 200  | JSON array of OptimizationJobStatus objects |
    | 422  | Invalid `limit`, `offset` or `state` |

    ## Conditions

    ### ✅ Success
    - OptimizationManager is initialized

    ## Example Response

    ```json
    [
      {
        "id": "opt789",
        "type": "OPTIMIZE",
        "start_time": 1715000000000,
        "elapsed_time": 20000,
        "state": "RUNNING",
        "details": [],
        "total_fps": null,
        "original_pipeline_graph": {"nodes": [], "edges": []},
        "optimized_pipeline_graph": null,
        "original_pipeline_description": "videotestsrc ! fakesink",
        "optimized_pipeline_description": null
      }
    ]
    ```
    """
    jobs, total = OptimizationManager().get_job_statuses_page(
        limit=page.limit,
        offset=page.offset,
        state=None if state is None else InternalOptimizationJobState(state.value),
    )
    set_total_count(response, total)
    return [_optimization_job_to_api_status(job) for job in jobs]


@router.get(
    "/optimization/{job_id}",
    operation_id="get_optimization_job_summary",
    summary="Get optimization job summary",
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.OptimizationJobSummary,
        },
        404: {
            "description": "Optimization job not found",
            "model": schemas.MessageResponse,
        },
    },
)
def get_optimization_job_summary(job_id: str):
    """
    **Get a short summary of an optimization job.**

    ## Operation

    Retrieves the job id and original optimization request for a specific job.

    ## Path Parameters

    - `job_id`: Identifier of the optimization job created earlier

    ## Response Codes

    | Code | Description |
    |------|-------------|
    | 200  | OptimizationJobSummary with job id and original request |
    | 404  | Job does not exist |

    ## Conditions

    ### ✅ Success
    - Job exists in OptimizationManager

    ### ❌ Failure
    - Unknown job id → 404

    ## Error Example

    ```json
    {
      "message": "Optimization job opt789 not found"
    }
    ```
    """
    internal_summary = OptimizationManager().get_job_summary(job_id)
    if internal_summary is None:
        logger.warning("Optimization job summary requested for unknown job %s", job_id)
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"Optimization job {job_id} not found"
            ).model_dump(),
            status_code=404,
        )
    return _optimization_summary_to_api(internal_summary)


@router.get(
    "/optimization/{job_id}/status",
    operation_id="get_optimization_job_status",
    summary="Get optimization job status",
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.OptimizationJobStatus,
        },
        404: {
            "description": "Optimization job not found",
            "model": schemas.MessageResponse,
        },
    },
)
def get_optimization_job_status(job_id: str):
    """
    **Get detailed status of a single optimization job.**

    ## Operation

    Retrieves timings, state, graphs, descriptions and total_fps (for OPTIMIZE) for a specific optimization job.

    ## Path Parameters

    - `job_id`: Identifier of the optimization job to inspect

    ## Response Codes

    | Code | Description |
    |------|-------------|
    | 200  | OptimizationJobStatus containing timings, state, graphs and descriptions |
    | 404  | Job does not exist |

    ## Conditions

    ### ✅ Success
    - Job with given id exists in OptimizationManager

    ### ❌ Failure
    - Unknown job id → 404
    """
    internal_status = OptimizationManager().get_job_status(job_id)
    if internal_status is None:
        logger.warning("Optimization job status requested for unknown job %s", job_id)
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"Optimization job {job_id} not found"
            ).model_dump(),
            status_code=404,
        )
    return _optimization_job_to_api_status(internal_status)


@router.delete(
    "/optimization/{job_id}",
    operation_id="stop_optimization_job",
    summary="Cancel a running optimization job",
    responses={
        200: {
            "description": "Cancellation requested",
            "model": schemas.MessageResponse,
        },
        404: {
            "description": "Optimization job not found",
            "model": schemas.MessageResponse,
        },
        409: {
            "description": "Optimization job not running",
            "model": schemas.MessageResponse,
        },
    },
)
def stop_optimization_job(job_id: str):
    """
    **Cancel a running optimization job.**

    ## Operation

    Cancels the job's optimizer run on DL Streamer Pipeline Server. The job
    then ends as `FAILED` with the detail `Cancelled by user`; the
    candidates evaluated so far are discarded.

    ## Path Parameters

    - `job_id`: Identifier of the optimization job to cancel

    ## Response Codes

    | Code | Description |
    |------|-------------|
    | 200  | Job was RUNNING and cancellation was requested |
    | 404  | Job does not exist |
    | 409  | Job exists but is not RUNNING |
    """
    success, message = OptimizationManager().cancel_job(job_id)
    response = schemas.MessageResponse(message=message)
    if success:
        return response
    status_code = 404 if "not found" in message.lower() else 409
    return JSONResponse(content=response.model_dump(), status_code=status_code)


@router.get(
    "/validation/status",
    operation_id="get_validation_statuses",
    summary="List all validation jobs",
    response_model=list[schemas.ValidationJobStatus],
)
def get_validation_statuses(
    response: Response,
    page: PageParams = Depends(page_params),
    state: schemas.ValidationJobState | None = Query(None),
):
    """
    **List statuses of all validation jobs.**

    ## Operation

    Reads current state and validation result for all validation jobs.

    ## Parameters
    - `limit` *(optional, 1-500)* - Maximum number of jobs; all jobs when omitted
    - `offset` *(optional, default 0)* - Number of matching jobs to skip
    - `state` *(optional)* - Only jobs in this state: `RUNNING`, `COMPLETED`, `FAILED`

    ## Response Headers
    - `X-Total-Count` - Number of jobs matching the filter, ignoring `limit` and `offset`

    ## Response Format

    | Code | Description |
    |------|-------------|
    | 200  | JSON array of ValidationJobStatus objects |
    | 422  | Invalid `limit`, `offset` or `state` |

    ## Conditions

    ### ✅ Success
    - ValidationManager is initialized

    ## Example Response

    ```json
    [
      {
        "id": "val001",
        "start_time": 1715000000000,
        "elapsed_time": 10000,
        "state": "RUNNING",
        "details": [],
        "is_valid": null
      }
    ]
    ```
    """
    jobs, total = ValidationManager().get_job_statuses_page(
        limit=page.limit,
        offset=page.offset,
        state=None if state is None else InternalValidationJobState(state.value),
    )
    set_total_count(response, total)
    return [_validation_job_to_api_status(job) for job in jobs]


@router.get(
    "/validation/{job_id}",
    operation_id="get_validation_job_summary",
    summary="Get validation job summary",
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.ValidationJobSummary,
        },
        404: {
            "description": "Validation job not found",
            "model": schemas.MessageResponse,
        },
    },
)
def get_validation_job_summary(job_id: str):
    """
    **Get a short summary of a validation job.**

    ## Operation

    Retrieves the job id and original validation request for a specific job.

    ## Path Parameters

    - `job_id`: Identifier of the validation job created earlier

    ## Response Codes

    | Code | Description |
    |------|-------------|
    | 200  | ValidationJobSummary with job id and original request |
    | 404  | Job does not exist |

    ## Conditions

    ### ✅ Success
    - Job exists in ValidationManager

    ### ❌ Failure
    - Unknown job id → 404
    """
    internal_summary = ValidationManager().get_job_summary(job_id)
    if internal_summary is None:
        logger.warning("Validation job summary requested for unknown job %s", job_id)
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"Validation job {job_id} not found"
            ).model_dump(),
            status_code=404,
        )
    return _validation_summary_to_api(internal_summary)


@router.get(
    "/validation/{job_id}/status",
    operation_id="get_validation_job_status",
    summary="Get validation job status",
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.ValidationJobStatus,
        },
        404: {
            "description": "Validation job not found",
            "model": schemas.MessageResponse,
        },
    },
)
def get_validation_job_status(job_id: str):
    """
    **Get detailed status of a single validation job.**

    ## Operation

    Retrieves timings, state, is_valid flag and details list for a specific validation job.

    ## Path Parameters

    - `job_id`: Identifier of the validation job to inspect

    ## Response Codes

    | Code | Description |
    |------|-------------|
    | 200  | ValidationJobStatus with timings, state, is_valid flag and details |
    | 404  | Job does not exist |

    ## Conditions

    ### ✅ Success
    - Job with given id exists in ValidationManager

    ### ❌ Failure
    - Unknown job id → 404

    ## Error Example

    ```json
    {
      "message": "Validation job val001 not found"
    }
    ```
    """
    internal_status = ValidationManager().get_job_status(job_id)
    if internal_status is None:
        logger.warning("Validation job status requested for unknown job %s", job_id)
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"Validation job {job_id} not found"
            ).model_dump(),
            status_code=404,
        )
    return _validation_job_to_api_status(internal_status)


# ------------------------------------------------------------------
# Conversion helpers: internal types -> API types
#
# These functions convert internal types returned by managers into
# API schema types for HTTP responses. Managers work exclusively
# with internal types; conversion to API types happens only here
# in the route layer.
# ------------------------------------------------------------------


def _graph_to_api(graph: Graph) -> schemas.PipelineGraph:
    """
    Convert internal Graph to API PipelineGraph.

    Args:
        graph: Internal Graph object.

    Returns:
        PipelineGraph ready for API response.
    """
    return schemas.PipelineGraph.model_validate(graph.to_dict())


def _convert_streams_per_pipeline(
    internal_specs: list[InternalPipelineStreamSpec] | None,
) -> list[schemas.PipelineStreamSpec] | None:
    """
    Convert internal stream specs to API PipelineStreamSpec for response.

    Also propagates `streams_ids` (one entry per running stream) so API
    consumers can correlate the entries in `latency_tracer_metrics`
    (which is keyed by stream_id) back to a specific pipeline.

    Args:
        internal_specs: List of InternalPipelineStreamSpec or None.

    Returns:
        List of API PipelineStreamSpec or None if input is None.
    """
    if internal_specs is None:
        return None
    return [
        schemas.PipelineStreamSpec(
            id=spec.id,
            streams=spec.streams,
            streams_ids=list(spec.streams_ids),
        )
        for spec in internal_specs
    ]


def _convert_latency_tracer_metrics(
    internal_metrics: dict[str, InternalLatencyMetrics] | None,
) -> dict[str, schemas.LatencyMetrics] | None:
    """
    Convert the internal latency_tracer map to its API equivalent.

    Preserves the semantic distinction between "tracer disabled"
    (``None``) and "tracer active but produced no samples" (``{}``): a
    ``None`` input maps to ``None``, an empty dict maps to ``{}``.

    Args:
        internal_metrics: Mapping from ``stream_id`` to
            :class:`InternalLatencyMetrics`, or ``None`` if the tracer
            was not enabled for this job.

    Returns:
        Same-shape mapping using API :class:`schemas.LatencyMetrics`,
        or ``None``.
    """
    if internal_metrics is None:
        return None
    return {
        stream_id: schemas.LatencyMetrics(
            interval_ms=metrics.interval_ms,
            avg_ms=metrics.avg_ms,
            min_ms=metrics.min_ms,
            max_ms=metrics.max_ms,
            latency_ms=metrics.latency_ms,
        )
        for stream_id, metrics in internal_metrics.items()
    }


def _performance_job_to_api_status(
    job: InternalPerformanceJobStatus,
) -> schemas.PerformanceJobStatus:
    """
    Convert InternalPerformanceJobStatus to API PerformanceJobStatus.

    Converts internal state enum to API state enum and
    InternalPipelineStreamSpec to API PipelineStreamSpec.

    Args:
        job: Internal performance job status.

    Returns:
        PerformanceJobStatus ready for API response.
    """
    current_time = int(time.time() * 1000)
    elapsed_time = (
        job.end_time - job.start_time if job.end_time else current_time - job.start_time
    )
    return schemas.PerformanceJobStatus(
        id=job.id,
        start_time=job.start_time,
        elapsed_time=elapsed_time,
        state=schemas.TestJobState(job.state.value),
        details=list(job.details),
        total_fps=job.total_fps,
        per_stream_fps=job.per_stream_fps,
        min_stream_fps=job.min_stream_fps,
        total_streams=job.total_streams,
        streams_per_pipeline=_convert_streams_per_pipeline(job.streams_per_pipeline),
        video_output_paths=job.video_output_paths,
        live_stream_urls=job.live_stream_urls,
        metadata_stream_urls=job.metadata_stream_urls,
        latency_tracer_metrics=_convert_latency_tracer_metrics(
            job.latency_tracer_metrics
        ),
        events=[
            schemas.PipelineEvent(
                timestamp_ms=event.timestamp_ms,
                source=event.source,
                text=event.text,
                element=event.element,
                pts_seconds=event.pts_seconds,
                prompt=event.prompt,
            )
            for event in list(job.events)
        ],
    )


def _density_job_to_api_status(
    job: InternalDensityJobStatus,
) -> schemas.DensityJobStatus:
    """
    Convert InternalDensityJobStatus to API DensityJobStatus.

    Converts internal state enum to API state enum and
    InternalPipelineStreamSpec to API PipelineStreamSpec.

    Note: DensityJobStatus does not include live_stream_urls because
    density tests do not support live-streaming output mode.

    Args:
        job: Internal density job status.

    Returns:
        DensityJobStatus ready for API response.
    """
    current_time = int(time.time() * 1000)
    elapsed_time = (
        job.end_time - job.start_time if job.end_time else current_time - job.start_time
    )
    return schemas.DensityJobStatus(
        id=job.id,
        start_time=job.start_time,
        elapsed_time=elapsed_time,
        state=schemas.TestJobState(job.state.value),
        details=list(job.details),
        total_fps=job.total_fps,
        per_stream_fps=job.per_stream_fps,
        min_stream_fps=job.min_stream_fps,
        total_streams=job.total_streams,
        streams_per_pipeline=_convert_streams_per_pipeline(job.streams_per_pipeline),
        video_output_paths=job.video_output_paths,
        latency_tracer_metrics=_convert_latency_tracer_metrics(
            job.latency_tracer_metrics
        ),
    )


def _test_summary_to_api(
    summary: InternalPerformanceJobSummary | InternalDensityJobSummary,
) -> schemas.PerformanceJobSummary | schemas.DensityJobSummary:
    """
    Convert internal test job summary to API summary type.

    Args:
        summary: Internal performance or density job summary.

    Returns:
        PerformanceJobSummary or DensityJobSummary ready for API response.
    """
    if isinstance(summary, InternalPerformanceJobSummary):
        return schemas.PerformanceJobSummary(
            id=summary.id,
            request=summary.request,
        )
    else:
        return schemas.DensityJobSummary(
            id=summary.id,
            request=summary.request,
        )


def _benchmark_job_to_api_status(
    job: InternalBenchmarkJobStatus,
) -> schemas.BenchmarkJobStatus:
    """Convert InternalBenchmarkJobStatus to API BenchmarkJobStatus."""
    current_time = int(time.time() * 1000)
    elapsed_time = (
        job.end_time - job.start_time if job.end_time else current_time - job.start_time
    )
    return schemas.BenchmarkJobStatus(
        id=job.id,
        suite_slug=job.suite_slug,
        suite_run_id=job.suite_run_id,
        start_time=job.start_time,
        elapsed_time=elapsed_time,
        state=schemas.TestJobState(job.state.value),
        details=list(job.details),
        total_test_cases=job.total_test_cases,
        completed_test_cases=job.completed_test_cases,
        current_test_case_run_id=job.current_test_case_run_id,
        current_performance_job_id=job.current_performance_job_id,
    )


def _benchmark_summary_to_api(
    summary: InternalBenchmarkJobSummary,
) -> schemas.BenchmarkJobSummary:
    """Convert InternalBenchmarkJobSummary to API BenchmarkJobSummary."""
    return schemas.BenchmarkJobSummary(
        id=summary.id,
        suite_slug=summary.suite_slug,
        suite_run_id=summary.suite_run_id,
    )


def _optimization_job_to_api_status(
    job: InternalOptimizationJobStatus,
) -> schemas.OptimizationJobStatus:
    """
    Convert InternalOptimizationJobStatus to API OptimizationJobStatus.

    Converts internal Graph objects to API PipelineGraph, and internal
    state/type enums to API enums.

    Args:
        job: Internal optimization job status.

    Returns:
        OptimizationJobStatus ready for API response.
    """
    current_time = int(time.time() * 1000)
    elapsed_time = (
        job.end_time - job.start_time if job.end_time else current_time - job.start_time
    )
    return schemas.OptimizationJobStatus(
        id=job.id,
        type=schemas.OptimizationType(job.request.type.value),
        start_time=job.start_time,
        elapsed_time=elapsed_time,
        state=schemas.OptimizationJobState(job.state.value),
        details=list(job.details),
        total_fps=job.total_fps,
        original_pipeline_graph=_graph_to_api(job.original_pipeline_graph),
        original_pipeline_graph_simple=_graph_to_api(
            job.original_pipeline_graph_simple
        ),
        optimized_pipeline_graph=(
            _graph_to_api(job.optimized_pipeline_graph)
            if job.optimized_pipeline_graph
            else None
        ),
        optimized_pipeline_graph_simple=(
            _graph_to_api(job.optimized_pipeline_graph_simple)
            if job.optimized_pipeline_graph_simple
            else None
        ),
        original_pipeline_description=job.original_pipeline_description,
        optimized_pipeline_description=job.optimized_pipeline_description,
    )


def _optimization_summary_to_api(
    summary: InternalOptimizationJobSummary,
) -> schemas.OptimizationJobSummary:
    """
    Convert InternalOptimizationJobSummary to API OptimizationJobSummary.

    Converts internal optimization request type back to API type.

    Args:
        summary: Internal optimization job summary.

    Returns:
        OptimizationJobSummary ready for API response.
    """
    return schemas.OptimizationJobSummary(
        id=summary.id,
        request=schemas.PipelineRequestOptimize(
            type=schemas.OptimizationType(summary.request.type.value),
            parameters=summary.request.parameters,
        ),
    )


def _validation_job_to_api_status(
    status: InternalValidationJobStatus,
) -> schemas.ValidationJobStatus:
    """
    Convert InternalValidationJobStatus to API ValidationJobStatus.

    Converts internal state enum to API state enum.

    Args:
        status: Internal validation job status.

    Returns:
        ValidationJobStatus ready for API response.
    """
    return schemas.ValidationJobStatus(
        id=status.id,
        start_time=status.start_time,
        elapsed_time=status.elapsed_time,
        state=schemas.ValidationJobState(status.state.value),
        details=list(status.details),
        is_valid=status.is_valid,
    )


def _validation_summary_to_api(
    summary: InternalValidationJobSummary,
) -> schemas.ValidationJobSummary:
    """
    Convert InternalValidationJobSummary to API ValidationJobSummary.

    Converts internal Graph back to API PipelineGraph for the request field.

    Args:
        summary: Internal validation job summary.

    Returns:
        ValidationJobSummary ready for API response.
    """
    return schemas.ValidationJobSummary(
        id=summary.id,
        request=schemas.PipelineValidation(
            pipeline_graph=schemas.PipelineGraph.model_validate(
                summary.request.pipeline_graph.to_dict()
            ),
            parameters=summary.request.parameters,
        ),
    )


# ------------------------------------------------------------------
# Model download jobs
# ------------------------------------------------------------------


def _model_job_to_api_status(
    job: InternalModelDownloadJobStatus,
) -> schemas.ModelDownloadJobStatus:
    """Convert an internal model download job status to API schema."""
    current_time = int(time.time() * 1000)
    elapsed_time = (
        job.end_time - job.start_time if job.end_time else current_time - job.start_time
    )
    return schemas.ModelDownloadJobStatus(
        id=job.id,
        model_name=job.model_name,
        source=schemas.ModelSource(job.source.value),
        start_time=job.start_time,
        elapsed_time=elapsed_time,
        state=schemas.ModelDownloadJobState(job.state.value),
        details=list(job.details),
        progress_message=job.progress_message,
        model_path=job.model_path,
    )


def _model_job_summary_to_api(
    summary: InternalModelDownloadJobSummary,
) -> schemas.ModelDownloadJobSummary:
    """Convert an internal model download job summary to API schema."""
    return schemas.ModelDownloadJobSummary(
        id=summary.id,
        model_name=summary.model_name,
        source=schemas.ModelSource(summary.source.value),
    )


@router.get(
    "/models/status",
    operation_id="get_model_download_statuses",
    summary="List all model download jobs",
    response_model=list[schemas.ModelDownloadJobStatus],
)
def get_model_download_statuses(
    response: Response,
    page: PageParams = Depends(page_params),
    state: schemas.ModelDownloadJobState | None = Query(None),
):
    """
    # List Model Download Jobs

    ## Operation
    Return the current status of model download jobs created via
    `POST /models/download`: unfinished jobs first, then finished ones,
    each newest first. Jobs are stored in the database and survive a
    restart.

    ## Parameters
    - `limit` *(optional, 1-500)* - Maximum number of jobs; all jobs when omitted
    - `offset` *(optional, default 0)* - Number of matching jobs to skip
    - `state` *(optional)* - Only jobs in this state: `RUNNING`, `COMPLETED`, `FAILED`

    ## Response Headers
    - `X-Total-Count` - Number of jobs matching the filter, ignoring `limit` and `offset`

    ## Response Codes
    | Code | Description |
    |------|-------------|
    | 200 | ModelDownloadJobStatus objects, possibly empty |
    | 422 | Invalid `limit`, `offset` or `state` |

    ## Example
    `GET /api/v1/jobs/models/status?limit=10&offset=20`
    """
    jobs, total = ModelManager().get_jobs_page(
        limit=page.limit,
        offset=page.offset,
        state=None if state is None else InternalModelDownloadJobState(state.value),
    )
    set_total_count(response, total)
    return [_model_job_to_api_status(job) for job in jobs]


@router.get(
    "/models/{job_id}",
    operation_id="get_model_download_job_summary",
    summary="Get a model download job summary",
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.ModelDownloadJobSummary,
        },
        404: {
            "description": "Model download job not found",
            "model": schemas.MessageResponse,
        },
    },
)
def get_model_download_job_summary(job_id: str):
    """
    # Get Model Download Job Summary

    Return the short summary (id, model name, source) of a model
    download job. Returns 404 when the job id is unknown.
    """
    summary = ModelManager().get_job_summary(job_id)
    if summary is None:
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"Model download job {job_id} not found"
            ).model_dump(),
            status_code=404,
        )
    return _model_job_summary_to_api(summary)


@router.get(
    "/models/{job_id}/status",
    operation_id="get_model_download_job_status",
    summary="Get a model download job status",
    responses={
        200: {
            "description": "Successful Response",
            "model": schemas.ModelDownloadJobStatus,
        },
        404: {
            "description": "Model download job not found",
            "model": schemas.MessageResponse,
        },
    },
)
def get_model_download_job_status(job_id: str):
    """
    # Get Model Download Job Status

    Return the current state, timings and progress of a model download
    job. Returns 404 when the job id is unknown.
    """
    job = ModelManager().get_job(job_id)
    if job is None:
        return JSONResponse(
            content=schemas.MessageResponse(
                message=f"Model download job {job_id} not found"
            ).model_dump(),
            status_code=404,
        )
    return _model_job_to_api_status(job)
