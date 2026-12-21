# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import time
import unittest
from datetime import datetime, timezone
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi.routing import APIRoute
from unittest.mock import AsyncMock, patch, MagicMock

import api.api_schemas as schemas
from api.dependencies.audio_jobs import get_audio_pipeline_job_manager
from audio_errors import AudioJobNotFoundError, AudioJobNotRunningError
from api.routes import voice
from graph import Graph
from internal_types import (
    InternalAudioJobState,
    InternalAudioPipelineJob,
    InternalAudioPipelineOperation,
    InternalDensityIteration,
    InternalDensityJobStatus,
    InternalModelDownloadJobState,
    InternalModelDownloadJobStatus,
    InternalModelDownloadJobSummary,
    InternalModelSource,
    InternalOptimizationJobStatus,
    InternalOptimizationJobState,
    InternalOptimizationJobSummary,
    InternalOptimizationType,
    InternalPerformanceJobStatus,
    InternalPipelineRequestOptimize,
    InternalPipelineValidation,
    InternalTestJobState,
    InternalValidationJobState,
    InternalValidationJobStatus,
    InternalValidationJobSummary,
)
from api.routes.jobs import router as jobs_router


class TestAudioJobsAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.app = FastAPI()
        self.app.state.voice_available = True
        self.app.include_router(jobs_router, prefix="/jobs")
        self.app.include_router(voice.router, prefix="/voice")
        self.manager = MagicMock()
        self.manager.list_jobs = AsyncMock(return_value=[])
        self.manager.get_job = AsyncMock(return_value=None)
        self.manager.start_job = AsyncMock()
        self.app.dependency_overrides[get_audio_pipeline_job_manager] = lambda: (
            self.manager
        )
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.addCleanup(self.app.dependency_overrides.clear)

    @staticmethod
    def _make_audio_job(
        *,
        job_id: str = "audio-1",
        operation: InternalAudioPipelineOperation = InternalAudioPipelineOperation.SPEECH_TO_TEXT,
        status: InternalAudioJobState = InternalAudioJobState.COMPLETED,
        transcript: str | None = "private transcript",
        artifact_path: str | None = None,
        error: str | None = None,
    ) -> InternalAudioPipelineJob:
        now = datetime(2026, 10, 13, 12, 30, tzinfo=timezone.utc)
        is_stt = operation is InternalAudioPipelineOperation.SPEECH_TO_TEXT
        return InternalAudioPipelineJob(
            id=job_id,
            pipeline_id="speech-to-text" if is_stt else "text-to-speech",
            pipeline_name="Speech to Text" if is_stt else "Text to Speech",
            variant_id="cpu" if is_stt else "gpu",
            variant_name="CPU" if is_stt else "GPU",
            device="CPU" if is_stt else "GPU",
            operation=operation,
            status=status,
            created_at=now,
            modified_at=now,
            transcript=transcript,
            artifact_path=artifact_path,
            artifact_filename="audio-1.wav" if artifact_path else None,
            service_round_trip_ms=12.5,
            error=error,
        )

    def test_list_audio_jobs_empty(self) -> None:
        response = self.client.get("/jobs/audio/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    def test_list_audio_jobs_excludes_sensitive_detail(self) -> None:
        stt_job = self._make_audio_job()
        tts_job = self._make_audio_job(
            job_id="audio-2",
            operation=InternalAudioPipelineOperation.TEXT_TO_SPEECH,
            transcript=None,
            artifact_path="/private/output/audio-2.wav",
        )
        self.manager.list_jobs.return_value = [tts_job, stt_job]

        response = self.client.get("/jobs/audio/status")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual([job["id"] for job in body], ["audio-2", "audio-1"])
        self.assertEqual(body[0]["operation"], "text_to_speech")
        self.assertEqual(body[0]["state"], "COMPLETED")
        self.assertTrue(body[0]["artifact_available"])
        self.assertEqual(body[0]["service_round_trip_ms"], 12.5)
        self.assertNotIn("transcript", body[0])
        self.assertNotIn("artifact_path", body[0])
        self.assertNotIn("private transcript", response.text)
        self.assertNotIn("/private/output", response.text)

    def test_list_audio_jobs_includes_sanitized_error(self) -> None:
        self.manager.list_jobs.return_value = [
            self._make_audio_job(
                status=InternalAudioJobState.FAILED,
                transcript=None,
                error="Audio pipeline execution failed.",
            )
        ]

        response = self.client.get("/jobs/audio/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()[0]["error"], "Audio pipeline execution failed."
        )

    def test_get_stt_audio_job_status_includes_transcript(self) -> None:
        self.manager.get_job.return_value = self._make_audio_job()

        response = self.client.get("/jobs/audio/audio-1/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["transcript"], "private transcript")
        self.assertIsNone(response.json()["artifact_url"])
        self.assertNotIn("artifact_path", response.json())

    def test_get_tts_audio_job_status_includes_public_artifact_url(self) -> None:
        self.manager.get_job.return_value = self._make_audio_job(
            operation=InternalAudioPipelineOperation.TEXT_TO_SPEECH,
            transcript=None,
            artifact_path="/private/output/audio-1.wav",
        )

        response = self.client.get("/jobs/audio/audio-1/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["artifact_url"],
            "/api/v1/voice/jobs/audio-1/artifact",
        )
        self.assertNotIn("/private/output", response.text)

    def test_get_audio_job_status_returns_404_for_unknown_id(self) -> None:
        response = self.client.get("/jobs/audio/missing/status")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"detail": "Audio pipeline job not found."})

    def test_voice_run_is_visible_through_audio_jobs(self) -> None:
        job = self._make_audio_job(status=InternalAudioJobState.RUNNING)
        self.manager.start_job.return_value = job
        self.manager.list_jobs.return_value = [job]

        started = self.client.post(
            "/voice/pipelines/speech-to-text/variants/cpu/runs",
            json={"recording": "OSR_us_000_0010_8k.wav", "language": "en"},
        )
        listed = self.client.get("/jobs/audio/status")

        self.assertEqual(started.status_code, 202)
        self.assertEqual(started.json()["job_id"], job.id)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()[0]["id"], job.id)

    def test_stop_audio_job_requests_cancellation(self) -> None:
        self.manager.cancel_job = AsyncMock(
            return_value=self._make_audio_job(
                status=InternalAudioJobState.COMPLETED, transcript=None
            )
        )

        response = self.client.delete("/jobs/audio/audio-1")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"message": "Job audio-1 stopped"})
        self.manager.cancel_job.assert_awaited_once_with("audio-1")

    def test_stop_audio_job_returns_404_for_unknown_id(self) -> None:
        self.manager.cancel_job = AsyncMock(
            side_effect=AudioJobNotFoundError("Audio pipeline job 'missing' not found.")
        )

        response = self.client.delete("/jobs/audio/missing")

        self.assertEqual(response.status_code, 404)
        self.assertIn("not found", response.json()["message"])
        self.manager.cancel_job.assert_awaited_once_with("missing")

    def test_stop_audio_job_returns_409_when_not_running(self) -> None:
        self.manager.cancel_job = AsyncMock(
            side_effect=AudioJobNotRunningError(
                "Audio pipeline job 'audio-1' is not running (state: COMPLETED)."
            )
        )

        response = self.client.delete("/jobs/audio/audio-1")

        self.assertEqual(response.status_code, 409)
        self.assertIn("not running", response.json()["message"])

    def test_stop_audio_job_maps_exception_type_not_message(self) -> None:
        for error, status_code in (
            (AudioJobNotFoundError("missing"), 404),
            (AudioJobNotRunningError("not found"), 409),
        ):
            with self.subTest(error=type(error).__name__):
                self.manager.cancel_job = AsyncMock(side_effect=error)

                response = self.client.delete("/jobs/audio/audio-1")

                self.assertEqual(response.status_code, status_code)
                self.assertEqual(response.json(), {"message": str(error)})


class TestJobsAPI(unittest.TestCase):
    """
    Integration-style unit tests for the jobs HTTP API.

    The tests use FastAPI's TestClient and patch the manager classes
    so we can precisely control the behavior of the underlying managers
    without touching their real implementation or any background threads.

    Managers return internal types. The route layer converts them to API
    types. Tests must mock managers to return internal types.
    """

    @classmethod
    def setUpClass(cls):
        app = FastAPI()
        app.include_router(jobs_router, prefix="/jobs")
        cls.client = TestClient(app)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _make_minimal_graph(self) -> schemas.PipelineGraph:
        """Build a very small pipeline graph for API-level assertions."""
        return schemas.PipelineGraph(
            nodes=[
                schemas.Node(
                    id="0",
                    type="filesrc",
                    data={"location": "/tmp/dummy.mp4"},
                )
            ],
            edges=[],
        )

    def _make_mock_graph(self) -> MagicMock:
        """Build a mock Graph object that can be converted to API PipelineGraph."""
        mock = MagicMock(spec=Graph)
        mock.to_dict.return_value = {
            "nodes": [
                {"id": "0", "type": "filesrc", "data": {"location": "/tmp/dummy.mp4"}},
            ],
            "edges": [],
        }
        return mock

    # ------------------------------------------------------------------
    # /jobs/optimization/status
    # ------------------------------------------------------------------

    @patch("api.routes.jobs.OptimizationManager")
    def test_get_optimization_statuses_returns_list(
        self, mock_optimization_manager_cls
    ):
        """
        The /jobs/optimization/status endpoint should return a list of
        OptimizationJobStatus objects as JSON.

        Manager returns InternalOptimizationJobStatus objects. Route layer
        converts them to API OptimizationJobStatus.
        """
        mock_graph = self._make_mock_graph()
        now = int(time.time() * 1000)

        mock_manager = MagicMock()
        mock_manager.get_all_job_statuses.return_value = [
            InternalOptimizationJobStatus(
                id="job-1",
                original_pipeline_graph=mock_graph,
                original_pipeline_graph_simple=mock_graph,
                original_pipeline_description="filesrc ! decodebin ! sink",
                request=InternalPipelineRequestOptimize(
                    type=InternalOptimizationType.PREPROCESS, parameters=None
                ),
                state=InternalOptimizationJobState.RUNNING,
                start_time=now,
                type=InternalOptimizationType.PREPROCESS,
            ),
            InternalOptimizationJobStatus(
                id="job-2",
                original_pipeline_graph=mock_graph,
                original_pipeline_graph_simple=mock_graph,
                original_pipeline_description="filesrc ! decodebin ! sink",
                request=InternalPipelineRequestOptimize(
                    type=InternalOptimizationType.OPTIMIZE, parameters=None
                ),
                state=InternalOptimizationJobState.COMPLETED,
                start_time=now - 500,
                type=InternalOptimizationType.OPTIMIZE,
                end_time=now,
                details=["Optimization completed successfully"],
                total_fps=123.4,
                optimized_pipeline_graph=mock_graph,
                optimized_pipeline_graph_simple=mock_graph,
                optimized_pipeline_description="optimized-pipeline",
            ),
        ]
        mock_optimization_manager_cls.return_value = mock_manager

        response = self.client.get("/jobs/optimization/status")

        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertIsInstance(data, list)
        self.assertEqual(len(data), 2)

        first, second = data[0], data[1]

        # Spot-check first job (converted to API types by route layer)
        self.assertEqual(first["id"], "job-1")
        self.assertEqual(first["type"], "preprocess")
        self.assertEqual(first["state"], "RUNNING")
        self.assertIsNone(first["total_fps"])
        self.assertIn("original_pipeline_graph", first)
        self.assertIsNone(first["optimized_pipeline_graph"])
        self.assertEqual(first["details"], [])

        # Spot-check second job
        self.assertEqual(second["id"], "job-2")
        self.assertEqual(second["type"], "optimize")
        self.assertEqual(second["state"], "COMPLETED")
        self.assertEqual(second["total_fps"], 123.4)
        self.assertEqual(second["optimized_pipeline_description"], "optimized-pipeline")
        self.assertEqual(second["details"], ["Optimization completed successfully"])

    # ------------------------------------------------------------------
    # /jobs/optimization/{job_id}
    # ------------------------------------------------------------------

    @patch("api.routes.jobs.OptimizationManager")
    def test_get_optimization_job_summary_found(self, mock_optimization_manager_cls):
        """
        When the manager returns an InternalOptimizationJobSummary, the endpoint
        converts it to API OptimizationJobSummary and responds with HTTP 200.
        """
        mock_manager = MagicMock()
        mock_manager.get_job_summary.return_value = InternalOptimizationJobSummary(
            id="job-123",
            request=InternalPipelineRequestOptimize(
                type=InternalOptimizationType.PREPROCESS,
                parameters={"foo": "bar"},
            ),
        )
        mock_optimization_manager_cls.return_value = mock_manager

        response = self.client.get("/jobs/optimization/job-123")

        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data["id"], "job-123")
        self.assertIn("request", data)
        self.assertEqual(data["request"]["type"], "preprocess")
        self.assertEqual(data["request"]["parameters"], {"foo": "bar"})

        mock_manager.get_job_summary.assert_called_once_with("job-123")

    @patch("api.routes.jobs.OptimizationManager")
    def test_get_optimization_job_summary_not_found(
        self, mock_optimization_manager_cls
    ):
        """
        When the manager returns None, the endpoint should return a 404.
        """
        mock_manager = MagicMock()
        mock_manager.get_job_summary.return_value = None
        mock_optimization_manager_cls.return_value = mock_manager

        missing_job_id = "missing-job"
        response = self.client.get(f"/jobs/optimization/{missing_job_id}")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(),
            schemas.MessageResponse(
                message=f"Optimization job {missing_job_id} not found"
            ).model_dump(),
        )

    # ------------------------------------------------------------------
    # /jobs/optimization/{job_id}/status
    # ------------------------------------------------------------------

    @patch("api.routes.jobs.OptimizationManager")
    def test_get_optimization_job_status_found(self, mock_optimization_manager_cls):
        """
        When the job exists, /optimization/{job_id}/status must return the
        OptimizationJobStatus with HTTP 200.

        Manager returns InternalOptimizationJobStatus. Route layer converts it.
        """
        mock_graph = self._make_mock_graph()
        now = int(time.time() * 1000)

        mock_manager = MagicMock()
        mock_manager.get_job_status.return_value = InternalOptimizationJobStatus(
            id="job-status-1",
            original_pipeline_graph=mock_graph,
            original_pipeline_graph_simple=mock_graph,
            original_pipeline_description="filesrc ! decodebin ! sink",
            request=InternalPipelineRequestOptimize(
                type=InternalOptimizationType.OPTIMIZE, parameters=None
            ),
            state=InternalOptimizationJobState.RUNNING,
            start_time=now,
            type=InternalOptimizationType.OPTIMIZE,
        )
        mock_optimization_manager_cls.return_value = mock_manager

        response = self.client.get("/jobs/optimization/job-status-1/status")

        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data["id"], "job-status-1")
        self.assertEqual(data["type"], "optimize")
        self.assertEqual(data["state"], "RUNNING")
        self.assertIn("original_pipeline_graph", data)
        self.assertEqual(data["details"], [])

        mock_manager.get_job_status.assert_called_once_with("job-status-1")

    @patch("api.routes.jobs.OptimizationManager")
    def test_get_optimization_job_status_not_found(self, mock_optimization_manager_cls):
        """
        When the job does not exist, /optimization/{job_id}/status must
        respond with HTTP 404.
        """
        mock_manager = MagicMock()
        mock_manager.get_job_status.return_value = None
        mock_optimization_manager_cls.return_value = mock_manager

        missing_job_id = "unknown-status-job"
        response = self.client.get(f"/jobs/optimization/{missing_job_id}/status")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(),
            schemas.MessageResponse(
                message=f"Optimization job {missing_job_id} not found"
            ).model_dump(),
        )

    @patch("api.routes.jobs.OptimizationManager")
    def test_stop_optimization_job_status_codes(self, mock_optimization_manager_cls):
        """DELETE /jobs/optimization/{job_id} maps the manager outcome to 200/404/409."""
        cases = [
            ((True, "Optimization job j cancelled"), 200),
            ((False, "Optimization job j not found"), 404),
            ((False, "Optimization job j is not running (state: COMPLETED)"), 409),
        ]
        for outcome, expected_status in cases:
            with self.subTest(expected_status=expected_status):
                mock_optimization_manager_cls.return_value.cancel_job.return_value = (
                    outcome
                )

                response = self.client.delete("/jobs/optimization/j")

                self.assertEqual(response.status_code, expected_status)
                self.assertEqual(response.json(), {"message": outcome[1]})
                mock_optimization_manager_cls.return_value.cancel_job.assert_called_with(
                    "j"
                )

    # ------------------------------------------------------------------
    # /jobs/validation/status
    # ------------------------------------------------------------------

    @patch("api.routes.jobs.ValidationManager")
    def test_get_validation_statuses_returns_list(self, mock_validation_manager_cls):
        """
        The /jobs/validation/status endpoint should return a list of
        ValidationJobStatus objects as JSON.

        Manager returns InternalValidationJobStatus objects. Route layer
        converts them to API ValidationJobStatus.

        This test validates:
        * HTTP 200 status,
        * response shape (list of objects),
        * selected field values are correctly serialized.
        """
        mock_manager = MagicMock()
        mock_manager.get_all_job_statuses.return_value = [
            InternalValidationJobStatus(
                id="val-job-1",
                start_time=1000,
                elapsed_time=200,
                state=InternalValidationJobState.RUNNING,
                details=[],
                is_valid=None,
            ),
            InternalValidationJobStatus(
                id="val-job-2",
                start_time=2000,
                elapsed_time=500,
                state=InternalValidationJobState.FAILED,
                details=["Pipeline validation failed: no element foo"],
                is_valid=False,
            ),
        ]
        mock_validation_manager_cls.return_value = mock_manager

        response = self.client.get("/jobs/validation/status")

        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertIsInstance(data, list)
        self.assertEqual(len(data), 2)

        first, second = data[0], data[1]

        self.assertEqual(first["id"], "val-job-1")
        self.assertEqual(first["state"], "RUNNING")
        self.assertIsNone(first["is_valid"])
        self.assertEqual(first["details"], [])

        self.assertEqual(second["id"], "val-job-2")
        self.assertEqual(second["state"], "FAILED")
        self.assertFalse(second["is_valid"])
        self.assertEqual(
            second["details"], ["Pipeline validation failed: no element foo"]
        )

    # ------------------------------------------------------------------
    # /jobs/validation/{job_id}
    # ------------------------------------------------------------------

    @patch("api.routes.jobs.ValidationManager")
    def test_get_validation_job_summary_found(self, mock_validation_manager_cls):
        """
        When the manager returns an InternalValidationJobSummary, the endpoint
        converts it to API ValidationJobSummary and responds with HTTP 200.
        """
        mock_graph = self._make_mock_graph()
        internal_request = InternalPipelineValidation(
            pipeline_graph=mock_graph,
            parameters={"max-runtime": 10},
        )
        mock_manager = MagicMock()
        mock_manager.get_job_summary.return_value = InternalValidationJobSummary(
            id="val-job-123",
            request=internal_request,
        )
        mock_validation_manager_cls.return_value = mock_manager

        response = self.client.get("/jobs/validation/val-job-123")

        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data["id"], "val-job-123")
        self.assertIn("request", data)
        self.assertIn("pipeline_graph", data["request"])
        self.assertEqual(data["request"]["parameters"], {"max-runtime": 10})

    @patch("api.routes.jobs.ValidationManager")
    def test_get_validation_job_summary_not_found(self, mock_validation_manager_cls):
        """
        When the manager returns None, the endpoint should return a 404
        with a descriptive MessageResponse payload.
        """
        mock_manager = MagicMock()
        mock_manager.get_job_summary.return_value = None
        mock_validation_manager_cls.return_value = mock_manager

        missing_job_id = "missing-val-job"
        response = self.client.get(f"/jobs/validation/{missing_job_id}")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(),
            schemas.MessageResponse(
                message=f"Validation job {missing_job_id} not found"
            ).model_dump(),
        )

    # ------------------------------------------------------------------
    # /jobs/validation/{job_id}/status
    # ------------------------------------------------------------------

    @patch("api.routes.jobs.ValidationManager")
    def test_get_validation_job_status_found(self, mock_validation_manager_cls):
        """
        When the job exists, /validation/{job_id}/status must return the
        ValidationJobStatus with HTTP 200.

        Manager returns InternalValidationJobStatus. Route layer converts it.
        """
        mock_manager = MagicMock()
        mock_manager.get_job_status.return_value = InternalValidationJobStatus(
            id="val-status-1",
            start_time=123456,
            elapsed_time=1000,
            state=InternalValidationJobState.COMPLETED,
            details=["Pipeline is valid"],
            is_valid=True,
        )
        mock_validation_manager_cls.return_value = mock_manager

        response = self.client.get("/jobs/validation/val-status-1/status")

        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data["id"], "val-status-1")
        self.assertEqual(data["state"], "COMPLETED")
        self.assertTrue(data["is_valid"])
        self.assertEqual(data["details"], ["Pipeline is valid"])

    @patch("api.routes.jobs.ValidationManager")
    def test_get_validation_job_status_not_found(self, mock_validation_manager_cls):
        """
        When the job does not exist, /validation/{job_id}/status must
        respond with HTTP 404 and a MessageResponse.
        """
        mock_manager = MagicMock()
        mock_manager.get_job_status.return_value = None
        mock_validation_manager_cls.return_value = mock_manager

        missing_job_id = "unknown-val-status-job"
        response = self.client.get(f"/jobs/validation/{missing_job_id}/status")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(),
            schemas.MessageResponse(
                message=f"Validation job {missing_job_id} not found"
            ).model_dump(),
        )

    # ------------------------------------------------------------------
    # Router metadata
    # ------------------------------------------------------------------

    def test_operation_ids_are_exposed_as_expected(self):
        """
        Ensure that the router in jobs.py is configured with the expected
        ``operation_id`` values.

        This test does not perform any HTTP calls; instead it inspects
        the FastAPI route definitions.  This is useful to:

        * keep the OpenAPI schema stable,
        * catch accidental renames of operation IDs,
        * slightly increase coverage on routing-related code paths.
        """
        # Collect mapping from path+method to operation_id
        operations = {}
        for route in jobs_router.routes:
            if not isinstance(route, APIRoute):
                # Skip non-HTTP routes such as WebSocketRoute.
                continue
            for method in route.methods:
                operations[(route.path, method)] = route.operation_id

        self.assertIn(("/optimization/status", "GET"), operations)
        self.assertIn(("/optimization/{job_id}", "GET"), operations)
        self.assertIn(("/optimization/{job_id}/status", "GET"), operations)

        self.assertEqual(
            operations[("/optimization/status", "GET")],
            "get_optimization_statuses",
        )
        self.assertEqual(
            operations[("/optimization/{job_id}", "GET")],
            "get_optimization_job_summary",
        )
        self.assertEqual(
            operations[("/optimization/{job_id}/status", "GET")],
            "get_optimization_job_status",
        )

        self.assertIn(("/validation/status", "GET"), operations)
        self.assertIn(("/validation/{job_id}", "GET"), operations)
        self.assertIn(("/validation/{job_id}/status", "GET"), operations)

        self.assertEqual(
            operations[("/validation/status", "GET")],
            "get_validation_statuses",
        )
        self.assertEqual(
            operations[("/validation/{job_id}", "GET")],
            "get_validation_job_summary",
        )
        self.assertEqual(
            operations[("/validation/{job_id}/status", "GET")],
            "get_validation_job_status",
        )

    # ------------------------------------------------------------------
    # Stop test job tests
    # ------------------------------------------------------------------

    @patch("api.routes.jobs.TestsManager")
    def test_stop_test_job_success(self, mock_tests_manager_cls):
        job_id = "46b55660b96011f0948d9b40bdd1b89c"
        mock_manager = MagicMock()
        mock_manager.stop_job.return_value = (True, f"Job {job_id} stopped")
        mock_tests_manager_cls.return_value = mock_manager

        response = self.client.delete(f"/jobs/tests/performance/{job_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"message": f"Job {job_id} stopped"})

        response = self.client.delete(f"/jobs/tests/density/{job_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"message": f"Job {job_id} stopped"})

    @patch("api.routes.jobs.TestsManager")
    def test_stop_test_job_not_found(self, mock_tests_manager_cls):
        job_id = "46b55660b96011f0948d9b40bdd1b89c"
        mock_manager = MagicMock()
        mock_manager.stop_job.return_value = (False, f"Job {job_id} not found")
        mock_tests_manager_cls.return_value = mock_manager

        response = self.client.delete(f"/jobs/tests/performance/{job_id}")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"message": f"Job {job_id} not found"})

        response = self.client.delete(f"/jobs/tests/density/{job_id}")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"message": f"Job {job_id} not found"})

    @patch("api.routes.jobs.TestsManager")
    def test_stop_test_job_not_running(self, mock_tests_manager_cls):
        job_id = "46b55660b96011f0948d9b40bdd1b89c"
        mock_manager = MagicMock()
        mock_manager.stop_job.return_value = (
            False,
            f"Job {job_id} is not running (state: COMPLETED)",
        )
        mock_tests_manager_cls.return_value = mock_manager

        response = self.client.delete(f"/jobs/tests/performance/{job_id}")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json(),
            {"message": f"Job {job_id} is not running (state: COMPLETED)"},
        )

        response = self.client.delete(f"/jobs/tests/density/{job_id}")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json(),
            {"message": f"Job {job_id} is not running (state: COMPLETED)"},
        )

    @patch("api.routes.jobs.TestsManager")
    def test_stop_test_job_server_error(self, mock_tests_manager_cls):
        job_id = "46b55660b96011f0948d9b40bdd1b89c"
        mock_manager = MagicMock()
        mock_manager.stop_job.return_value = (False, "Unexpected error occurred")
        mock_tests_manager_cls.return_value = mock_manager

        response = self.client.delete(f"/jobs/tests/performance/{job_id}")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json(), {"message": "Unexpected error occurred"})

        response = self.client.delete(f"/jobs/tests/density/{job_id}")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json(), {"message": "Unexpected error occurred"})

    # ------------------------------------------------------------------
    # /jobs/tests/{performance,density}/{job_id}/status
    # ------------------------------------------------------------------

    @patch("api.routes.jobs.TestsManager")
    def test_density_job_status_reports_min_stream_fps(self, mock_tests_manager_cls):
        mock_tests_manager_cls.return_value.get_job_status.return_value = (
            InternalDensityJobStatus(
                id="density-1",
                request={},
                state=InternalTestJobState.COMPLETED,
                start_time=1000,
                end_time=2000,
                per_stream_fps=31.0,
                min_stream_fps=30.2,
                total_streams=4,
            )
        )

        response = self.client.get("/jobs/tests/density/density-1/status")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["per_stream_fps"], 31.0)
        self.assertEqual(data["min_stream_fps"], 30.2)
        self.assertEqual(data["iterations"], [])

    @patch("api.routes.jobs.TestsManager")
    def test_density_job_status_lists_the_runs_of_the_search(
        self, mock_tests_manager_cls
    ):
        mock_tests_manager_cls.return_value.get_job_status.return_value = (
            InternalDensityJobStatus(
                id="density-1",
                request={},
                state=InternalTestJobState.RUNNING,
                start_time=1000,
                iterations=[
                    InternalDensityIteration(1, 1400.0, True),
                    InternalDensityIteration(46, 22.0, False),
                    InternalDensityIteration(33),
                ],
            )
        )

        response = self.client.get("/jobs/tests/density/density-1/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["iterations"],
            [
                {"streams": 1, "per_stream_fps": 1400.0, "passed": True},
                {"streams": 46, "per_stream_fps": 22.0, "passed": False},
                {"streams": 33, "per_stream_fps": None, "passed": None},
            ],
        )

    @patch("api.routes.jobs.TestsManager")
    def test_performance_job_status_without_per_stream_fps_has_null_min(
        self, mock_tests_manager_cls
    ):
        mock_tests_manager_cls.return_value.get_job_status.return_value = (
            InternalPerformanceJobStatus(
                id="perf-1",
                request={},
                state=InternalTestJobState.COMPLETED,
                start_time=1000,
                end_time=2000,
                per_stream_fps=25.0,
            )
        )

        response = self.client.get("/jobs/tests/performance/perf-1/status")

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["min_stream_fps"])

    @patch("api.routes.jobs.TestsManager")
    def test_density_job_status_not_found(self, mock_tests_manager_cls):
        mock_tests_manager_cls.return_value.get_job_status.return_value = None

        response = self.client.get("/jobs/tests/density/missing/status")

        self.assertEqual(response.status_code, 404)

    # ------------------------------------------------------------------
    # /jobs/tests/performance/{job_id}/metadata/{pipeline_id}/{file_index}
    # ------------------------------------------------------------------

    @patch("api.routes.jobs.MetadataManager")
    @patch("api.routes.jobs.TestsManager")
    def test_get_metadata_snapshot_job_not_in_metadata_manager_and_not_in_tests_manager(
        self, mock_tests_manager_cls, mock_metadata_manager_cls
    ):
        """
        When the job is unknown to both MetadataManager and TestsManager the
        endpoint should return 404 with "Performance job … not found".
        """
        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = False
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        mock_tests_manager = MagicMock()
        mock_tests_manager.get_job_status.return_value = None
        mock_tests_manager_cls.return_value = mock_tests_manager

        response = self.client.get(
            "/jobs/tests/performance/no-such-job/metadata/pipe-a/0"
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(),
            schemas.MessageResponse(
                message="Performance job no-such-job not found"
            ).model_dump(),
        )

    @patch("api.routes.jobs.MetadataManager")
    @patch("api.routes.jobs.TestsManager")
    def test_get_metadata_snapshot_job_exists_but_no_metadata(
        self, mock_tests_manager_cls, mock_metadata_manager_cls
    ):
        """
        When the job exists in TestsManager but MetadataManager has no record
        for it (pipeline has no gvametapublish element), the endpoint should
        return 404 with a "No metadata available" message.
        """
        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = False
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        mock_tests_manager = MagicMock()
        mock_tests_manager.get_job_status.return_value = MagicMock()
        mock_tests_manager_cls.return_value = mock_tests_manager

        response = self.client.get(
            "/jobs/tests/performance/job-no-meta/metadata/pipe-a/0"
        )

        self.assertEqual(response.status_code, 404)
        data = response.json()
        self.assertIn("No metadata available", data["message"])
        self.assertIn("job-no-meta", data["message"])

    @patch("api.routes.jobs.MetadataManager")
    def test_get_metadata_snapshot_unknown_pipeline_or_file_index(
        self, mock_metadata_manager_cls
    ):
        """
        When the job is registered in MetadataManager but the given
        pipeline_id / file_index cannot be resolved, the endpoint returns 404.
        """
        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = True
        mock_metadata_manager.resolve_file_index.return_value = None
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        response = self.client.get(
            "/jobs/tests/performance/job-1/metadata/missing-pipe/0"
        )

        self.assertEqual(response.status_code, 404)
        data = response.json()
        self.assertIn("missing-pipe", data["message"])
        self.assertIn("job-1", data["message"])

    @patch("api.routes.jobs.MetadataManager")
    def test_get_metadata_snapshot_returns_records(self, mock_metadata_manager_cls):
        """
        The happy path: job exists, pipeline and file_index resolve, records
        are returned by MetadataManager.get_snapshot() and the endpoint
        responds with HTTP 200 and a JSON array.
        """
        records = [{"frame": 1, "timestamp": 100}, {"frame": 2, "timestamp": 200}]
        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = True
        mock_metadata_manager.resolve_file_index.return_value = 3
        mock_metadata_manager.get_snapshot.return_value = records
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        response = self.client.get(
            "/jobs/tests/performance/job-1/metadata/pipe-a/0?limit=50"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), records)
        mock_metadata_manager.resolve_file_index.assert_called_once_with(
            "job-1", "pipe-a", 0
        )
        mock_metadata_manager.get_snapshot.assert_called_once_with(
            "job-1", file_index=3, limit=50
        )

    @patch("api.routes.jobs.MetadataManager")
    def test_get_metadata_snapshot_uses_default_limit(self, mock_metadata_manager_cls):
        """
        When no ``limit`` query parameter is provided the default of 100
        should be forwarded to MetadataManager.get_snapshot().
        """
        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = True
        mock_metadata_manager.resolve_file_index.return_value = 0
        mock_metadata_manager.get_snapshot.return_value = []
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        response = self.client.get("/jobs/tests/performance/job-1/metadata/pipe-a/0")

        self.assertEqual(response.status_code, 200)
        mock_metadata_manager.get_snapshot.assert_called_once_with(
            "job-1", file_index=0, limit=100
        )

    @patch("api.routes.jobs.MetadataManager")
    def test_get_metadata_snapshot_returns_empty_list(self, mock_metadata_manager_cls):
        """
        An empty snapshot (no records yet written) should return HTTP 200
        with an empty JSON array, not a 404.
        """
        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = True
        mock_metadata_manager.resolve_file_index.return_value = 0
        mock_metadata_manager.get_snapshot.return_value = []
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        response = self.client.get("/jobs/tests/performance/job-1/metadata/pipe-a/0")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    @patch("api.routes.jobs.MetadataManager")
    def test_get_metadata_snapshot_limit_too_large_is_rejected(
        self, mock_metadata_manager_cls
    ):
        """
        Requesting more records than METADATA_SNAPSHOT_LIMIT (1000) should
        cause FastAPI query validation to reject the request with 422.
        """
        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = True
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        response = self.client.get(
            "/jobs/tests/performance/job-1/metadata/pipe-a/0?limit=9999"
        )

        self.assertEqual(response.status_code, 422)

    @patch("api.routes.jobs.MetadataManager")
    def test_get_metadata_snapshot_limit_zero_is_rejected(
        self, mock_metadata_manager_cls
    ):
        """
        A limit of 0 is below the minimum of 1 and should be rejected with 422.
        """
        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = True
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        response = self.client.get(
            "/jobs/tests/performance/job-1/metadata/pipe-a/0?limit=0"
        )

        self.assertEqual(response.status_code, 422)

    # ------------------------------------------------------------------
    # /jobs/tests/performance/{job_id}/metadata/{pipeline_id}/{file_index}/stream
    # ------------------------------------------------------------------

    @patch("api.routes.jobs.MetadataManager")
    @patch("api.routes.jobs.TestsManager")
    def test_stream_metadata_job_not_in_metadata_manager_and_not_in_tests_manager(
        self, mock_tests_manager_cls, mock_metadata_manager_cls
    ):
        """
        When the job is unknown to both managers the SSE endpoint returns 404
        with "Performance job … not found".
        """
        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = False
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        mock_tests_manager = MagicMock()
        mock_tests_manager.get_job_status.return_value = None
        mock_tests_manager_cls.return_value = mock_tests_manager

        response = self.client.get(
            "/jobs/tests/performance/no-such-job/metadata/pipe-a/0/stream"
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(),
            schemas.MessageResponse(
                message="Performance job no-such-job not found"
            ).model_dump(),
        )

    @patch("api.routes.jobs.MetadataManager")
    @patch("api.routes.jobs.TestsManager")
    def test_stream_metadata_job_exists_but_no_metadata(
        self, mock_tests_manager_cls, mock_metadata_manager_cls
    ):
        """
        When the job exists in TestsManager but MetadataManager has no record
        for it (no gvametapublish element), the SSE endpoint returns 404 with
        a "No metadata stream available" message.
        """
        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = False
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        mock_tests_manager = MagicMock()
        mock_tests_manager.get_job_status.return_value = MagicMock()
        mock_tests_manager_cls.return_value = mock_tests_manager

        response = self.client.get(
            "/jobs/tests/performance/job-no-meta/metadata/pipe-a/0/stream"
        )

        self.assertEqual(response.status_code, 404)
        data = response.json()
        self.assertIn("No metadata stream available", data["message"])
        self.assertIn("job-no-meta", data["message"])

    @patch("api.routes.jobs.MetadataManager")
    def test_stream_metadata_unknown_pipeline_or_file_index(
        self, mock_metadata_manager_cls
    ):
        """
        When the job exists in MetadataManager but the pipeline_id / file_index
        cannot be resolved, the SSE endpoint returns 404.
        """
        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = True
        mock_metadata_manager.resolve_file_index.return_value = None
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        response = self.client.get(
            "/jobs/tests/performance/job-1/metadata/missing-pipe/0/stream"
        )

        self.assertEqual(response.status_code, 404)
        data = response.json()
        self.assertIn("missing-pipe", data["message"])
        self.assertIn("job-1", data["message"])

    @patch("api.routes.jobs.MetadataManager")
    def test_stream_metadata_returns_sse_stream(self, mock_metadata_manager_cls):
        """
        The happy path: job and file_index resolve correctly, MetadataManager
        yields one JSON record then stops.  The SSE response must have
        ``Content-Type: text/event-stream`` and contain a ``data:`` line for
        the record.
        """

        async def _fake_stream(*_args, **_kwargs):
            yield '{"frame": 1}'

        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = True
        mock_metadata_manager.resolve_file_index.return_value = 2
        mock_metadata_manager.stream_events = _fake_stream
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        response = self.client.get(
            "/jobs/tests/performance/job-1/metadata/pipe-a/0/stream"
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/event-stream", response.headers["content-type"])
        self.assertIn('data: {"frame": 1}', response.text)

    @patch("api.routes.jobs.MetadataManager")
    def test_stream_metadata_returns_204_when_tailing_stopped(
        self, mock_metadata_manager_cls
    ):
        """
        A job that has stopped tailing must answer 204 so EventSource clients
        stop reconnecting instead of looping on an immediately-closed stream.
        """
        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = True
        mock_metadata_manager.is_tailing.return_value = False
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        response = self.client.get(
            "/jobs/tests/performance/job-1/metadata/pipe-a/0/stream"
        )

        self.assertEqual(response.status_code, 204)
        mock_metadata_manager.resolve_file_index.assert_not_called()

    @patch("api.routes.jobs.MetadataManager")
    def test_stream_metadata_forwards_keepalive_comments(
        self, mock_metadata_manager_cls
    ):
        """
        Keepalive comments (lines starting with ``:``) should be passed through
        as-is without wrapping them in a ``data:`` prefix.
        """

        async def _fake_stream(*_args, **_kwargs):
            yield ": keepalive\n\n"

        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = True
        mock_metadata_manager.resolve_file_index.return_value = 0
        mock_metadata_manager.stream_events = _fake_stream
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        response = self.client.get(
            "/jobs/tests/performance/job-1/metadata/pipe-a/0/stream"
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(": keepalive", response.text)
        self.assertNotIn("data: : keepalive", response.text)

    @patch("api.routes.jobs.MetadataManager")
    def test_stream_metadata_empty_stream_returns_200(self, mock_metadata_manager_cls):
        """
        When MetadataManager yields nothing (pipeline already finished),
        the SSE endpoint should still return HTTP 200 with an empty body.
        """

        async def _fake_stream(*_args, **_kwargs):
            return
            yield  # make it an async generator

        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = True
        mock_metadata_manager.resolve_file_index.return_value = 0
        mock_metadata_manager.stream_events = _fake_stream
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        response = self.client.get(
            "/jobs/tests/performance/job-1/metadata/pipe-a/0/stream"
        )

        self.assertEqual(response.status_code, 200)

    @patch("api.routes.jobs.MetadataManager")
    def test_stream_metadata_passes_correct_global_index_to_stream_events(
        self, mock_metadata_manager_cls
    ):
        """
        The route must call stream_events with the *global* index returned by
        resolve_file_index, not the per-pipeline local file_index from the URL.
        """
        calls: list[tuple] = []

        async def _fake_stream(job_id, global_index):
            calls.append((job_id, global_index))
            return
            yield

        mock_metadata_manager = MagicMock()
        mock_metadata_manager.job_exists.return_value = True
        mock_metadata_manager.resolve_file_index.return_value = 7
        mock_metadata_manager.stream_events = _fake_stream
        mock_metadata_manager_cls.return_value = mock_metadata_manager

        self.client.get("/jobs/tests/performance/job-1/metadata/pipe-a/0/stream")

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], ("job-1", 7))


class TestModelDownloadJobsAPI(unittest.TestCase):
    """Unit tests for ``/jobs/models/*`` routes.

    The routes are thin adapters around ``ModelManager``: list jobs,
    fetch a summary, fetch a full status. Tests mock the manager and
    assert the HTTP envelope plus the internal->API conversion done by
    ``_model_job_to_api_status`` / ``_model_job_summary_to_api``.
    """

    @classmethod
    def setUpClass(cls):
        app = FastAPI()
        app.include_router(jobs_router, prefix="/jobs")
        cls.client = TestClient(app)

    @staticmethod
    def _make_job(
        *,
        job_id: str = "mdl-1",
        model_name: str = "yolo11n",
        state: InternalModelDownloadJobState | None = None,
        start_time: int = 1_000_000,
        end_time: int | None = None,
        details: list[str] | None = None,
        progress_message: str | None = None,
        model_path: str | None = None,
    ) -> InternalModelDownloadJobStatus:
        """Build a minimal ``InternalModelDownloadJobStatus`` for tests."""

        return InternalModelDownloadJobStatus(
            id=job_id,
            model_name=model_name,
            source=InternalModelSource.ULTRALYTICS,
            state=state or InternalModelDownloadJobState.RUNNING,
            start_time=start_time,
            end_time=end_time,
            details=details if details is not None else ["working..."],
            progress_message=progress_message,
            model_path=model_path,
        )

    # ------------------------------------------------------------------
    # GET /jobs/models/status — list all
    # ------------------------------------------------------------------

    @patch("api.routes.jobs.ModelManager")
    def test_list_model_jobs_empty(self, mock_manager_cls):
        """No jobs -> empty list with 200 OK."""
        mock_manager = MagicMock()
        mock_manager.get_all_jobs.return_value = []
        mock_manager_cls.return_value = mock_manager

        response = self.client.get("/jobs/models/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    @patch("api.routes.jobs.ModelManager")
    def test_list_model_jobs_returns_converted_entries(self, mock_manager_cls):
        """Each job is converted via _model_job_to_api_status."""

        running = self._make_job(
            job_id="mdl-1",
            state=InternalModelDownloadJobState.RUNNING,
            progress_message="Fetching weights",
        )
        completed = self._make_job(
            job_id="mdl-2",
            model_name="yolov8n",
            state=InternalModelDownloadJobState.COMPLETED,
            end_time=1_000_500,
            details=["installed"],
            model_path="/models/output/ultralytics/yolov8n",
        )
        mock_manager = MagicMock()
        mock_manager.get_all_jobs.return_value = [running, completed]
        mock_manager_cls.return_value = mock_manager

        response = self.client.get("/jobs/models/status")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data), 2)
        self.assertEqual(data[0]["id"], "mdl-1")
        self.assertEqual(data[0]["state"], "RUNNING")
        self.assertEqual(data[0]["progress_message"], "Fetching weights")
        self.assertEqual(data[1]["id"], "mdl-2")
        self.assertEqual(data[1]["state"], "COMPLETED")
        self.assertEqual(data[1]["model_path"], "/models/output/ultralytics/yolov8n")
        # Completed jobs report a deterministic ``elapsed_time`` derived
        # from the recorded ``end_time``/``start_time`` pair.
        self.assertEqual(data[1]["elapsed_time"], 500)

    # ------------------------------------------------------------------
    # GET /jobs/models/{job_id} — summary
    # ------------------------------------------------------------------

    @patch("api.routes.jobs.ModelManager")
    def test_get_model_job_summary_404_when_missing(self, mock_manager_cls):
        mock_manager = MagicMock()
        mock_manager.get_job_summary.return_value = None
        mock_manager_cls.return_value = mock_manager

        response = self.client.get("/jobs/models/unknown")

        self.assertEqual(response.status_code, 404)
        self.assertIn("not found", response.json()["message"])

    @patch("api.routes.jobs.ModelManager")
    def test_get_model_job_summary_returns_api_shape(self, mock_manager_cls):

        mock_manager = MagicMock()
        mock_manager.get_job_summary.return_value = InternalModelDownloadJobSummary(
            id="mdl-1",
            model_name="yolo11n",
            source=InternalModelSource.ULTRALYTICS,
        )
        mock_manager_cls.return_value = mock_manager

        response = self.client.get("/jobs/models/mdl-1")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"id": "mdl-1", "model_name": "yolo11n", "source": "ultralytics"},
        )

    # ------------------------------------------------------------------
    # GET /jobs/models/{job_id}/status — full status
    # ------------------------------------------------------------------

    @patch("api.routes.jobs.ModelManager")
    def test_get_model_job_status_404_when_missing(self, mock_manager_cls):
        mock_manager = MagicMock()
        mock_manager.get_job.return_value = None
        mock_manager_cls.return_value = mock_manager

        response = self.client.get("/jobs/models/unknown/status")

        self.assertEqual(response.status_code, 404)
        self.assertIn("not found", response.json()["message"])

    @patch("api.routes.jobs.ModelManager")
    def test_get_model_job_status_running_uses_wallclock_elapsed(
        self, mock_manager_cls
    ):
        """For a RUNNING job, elapsed_time is computed against ``time.time()``."""

        job = self._make_job(
            job_id="mdl-running",
            start_time=2_000_000,
            state=InternalModelDownloadJobState.RUNNING,
            progress_message="processing",
        )
        mock_manager = MagicMock()
        mock_manager.get_job.return_value = job
        mock_manager_cls.return_value = mock_manager

        # Freeze ``time.time`` so elapsed becomes deterministic.
        with patch("api.routes.jobs.time.time", return_value=2_000.0 + 1.234):
            response = self.client.get("/jobs/models/mdl-running/status")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["state"], "RUNNING")
        self.assertEqual(body["start_time"], 2_000_000)
        # 2_001_234 ms - 2_000_000 ms = 1234 ms
        self.assertEqual(body["elapsed_time"], 1234)
        self.assertEqual(body["progress_message"], "processing")
        self.assertIsNone(body["model_path"])

    @patch("api.routes.jobs.ModelManager")
    def test_get_model_job_status_completed_uses_end_time(self, mock_manager_cls):
        """For a completed job, elapsed_time uses ``end_time - start_time``."""

        job = self._make_job(
            job_id="mdl-done",
            start_time=10_000,
            end_time=12_500,
            state=InternalModelDownloadJobState.COMPLETED,
            details=["installed"],
            model_path="/models/output/x",
        )
        mock_manager = MagicMock()
        mock_manager.get_job.return_value = job
        mock_manager_cls.return_value = mock_manager

        response = self.client.get("/jobs/models/mdl-done/status")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["state"], "COMPLETED")
        self.assertEqual(body["elapsed_time"], 2_500)
        self.assertEqual(body["model_path"], "/models/output/x")

    @patch("api.routes.jobs.ModelManager")
    def test_get_model_job_status_failed_state(self, mock_manager_cls):
        """A FAILED job exposes the failure details verbatim."""

        job = self._make_job(
            job_id="mdl-fail",
            start_time=1000,
            end_time=2000,
            state=InternalModelDownloadJobState.FAILED,
            details=["HTTP error: 502"],
        )
        mock_manager = MagicMock()
        mock_manager.get_job.return_value = job
        mock_manager_cls.return_value = mock_manager

        response = self.client.get("/jobs/models/mdl-fail/status")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["state"], "FAILED")
        self.assertEqual(body["details"], ["HTTP error: 502"])
