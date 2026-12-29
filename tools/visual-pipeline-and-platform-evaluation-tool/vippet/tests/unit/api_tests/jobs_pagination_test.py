# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.dependencies.audio_jobs import get_audio_pipeline_job_manager
from api.routes.jobs import router as jobs_router
from graph import Graph
from internal_types import (
    InternalAudioJobState,
    InternalAudioPipelineJob,
    InternalAudioPipelineOperation,
    InternalBenchmarkJobStatus,
    InternalDensityJobStatus,
    InternalModelDownloadJobState,
    InternalModelDownloadJobStatus,
    InternalModelSource,
    InternalOptimizationJobState,
    InternalOptimizationJobStatus,
    InternalOptimizationType,
    InternalPerformanceJobStatus,
    InternalPipelineRequestOptimize,
    InternalTestJobState,
    InternalValidationJobState,
    InternalValidationJobStatus,
)

PATHS = [
    "/jobs/audio/status",
    "/jobs/tests/performance/status",
    "/jobs/tests/density/status",
    "/jobs/tests/benchmark/status",
    "/jobs/optimization/status",
    "/jobs/validation/status",
    "/jobs/models/status",
]


def _audio_job(job_id: str) -> InternalAudioPipelineJob:
    now = datetime(2026, 10, 13, 12, 30, tzinfo=timezone.utc)
    return InternalAudioPipelineJob(
        id=job_id,
        pipeline_id="speech-to-text",
        pipeline_name="Speech to Text",
        operation=InternalAudioPipelineOperation.SPEECH_TO_TEXT,
        variant_id="cpu",
        variant_name="CPU",
        device="CPU",
        status=InternalAudioJobState.COMPLETED,
        created_at=now,
        modified_at=now,
    )


def _performance_job(job_id: str) -> InternalPerformanceJobStatus:
    return InternalPerformanceJobStatus(
        id=job_id,
        request={},
        start_time=1000,
        end_time=2000,
        state=InternalTestJobState.COMPLETED,
    )


def _density_job(job_id: str) -> InternalDensityJobStatus:
    return InternalDensityJobStatus(
        id=job_id,
        request={},
        start_time=1000,
        end_time=2000,
        state=InternalTestJobState.COMPLETED,
    )


def _benchmark_job(job_id: str) -> InternalBenchmarkJobStatus:
    return InternalBenchmarkJobStatus(
        id=job_id,
        suite_slug="suite",
        suite_run_id=1,
        start_time=1000,
        end_time=2000,
        state=InternalTestJobState.COMPLETED,
    )


def _optimization_job(job_id: str) -> InternalOptimizationJobStatus:
    graph = Graph(nodes=[], edges=[])
    return InternalOptimizationJobStatus(
        id=job_id,
        original_pipeline_graph=graph,
        original_pipeline_graph_simple=graph,
        original_pipeline_description="videotestsrc ! fakesink",
        request=InternalPipelineRequestOptimize(
            type=InternalOptimizationType.OPTIMIZE, parameters=None
        ),
        start_time=1000,
        end_time=2000,
        state=InternalOptimizationJobState.COMPLETED,
    )


def _validation_job(job_id: str) -> InternalValidationJobStatus:
    return InternalValidationJobStatus(
        id=job_id,
        start_time=1000,
        elapsed_time=1000,
        state=InternalValidationJobState.COMPLETED,
        details=[],
        is_valid=True,
    )


def _model_job(job_id: str) -> InternalModelDownloadJobStatus:
    return InternalModelDownloadJobStatus(
        id=job_id,
        model_name="model",
        source=InternalModelSource.HUGGINGFACE,
        start_time=1000,
        end_time=2000,
        state=InternalModelDownloadJobState.COMPLETED,
    )


class TestJobListPagination(unittest.TestCase):
    def setUp(self) -> None:
        app = FastAPI()
        app.include_router(jobs_router, prefix="/jobs")
        self.audio_manager = MagicMock()
        self.audio_manager.list_jobs_page = AsyncMock(return_value=([], 0))
        app.dependency_overrides[get_audio_pipeline_job_manager] = lambda: (
            self.audio_manager
        )
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

        self.tests_page = self._patch_manager("TestsManager").get_job_statuses_page
        self.benchmark_page = self._patch_manager(
            "BenchmarkManager"
        ).get_job_statuses_page
        self.optimization_page = self._patch_manager(
            "OptimizationManager"
        ).get_job_statuses_page
        self.validation_page = self._patch_manager(
            "ValidationManager"
        ).get_job_statuses_page
        self.model_page = self._patch_manager("ModelManager").get_jobs_page

    def _patch_manager(self, name: str) -> MagicMock:
        patcher = patch(f"api.routes.jobs.{name}")
        manager_class = patcher.start()
        self.addCleanup(patcher.stop)
        return manager_class.return_value

    def _assert_returns_all(
        self, path: str, page: MagicMock, make_job, *args: type
    ) -> None:
        page.return_value = ([make_job("a"), make_job("b")], 2)

        response = self.client.get(path)

        self.assertEqual(response.status_code, 200)
        self.assertEqual([job["id"] for job in response.json()], ["a", "b"])
        self.assertEqual(response.headers["X-Total-Count"], "2")
        state_name = "status" if page is self.audio_manager.list_jobs_page else "state"
        page.assert_called_once_with(*args, limit=None, offset=0, **{state_name: None})

    def _assert_limit_offset(
        self, path: str, page: MagicMock, make_job, *args: type
    ) -> None:
        page.return_value = ([make_job("b"), make_job("c")], 7)

        response = self.client.get(path, params={"limit": 2, "offset": 1})

        self.assertEqual(response.status_code, 200)
        self.assertEqual([job["id"] for job in response.json()], ["b", "c"])
        self.assertEqual(response.headers["X-Total-Count"], "7")
        state_name = "status" if page is self.audio_manager.list_jobs_page else "state"
        page.assert_called_once_with(*args, limit=2, offset=1, **{state_name: None})

    def _assert_state_filter(
        self, path: str, page: MagicMock, internal_state, *args: type
    ) -> None:
        page.return_value = ([], 0)
        state_name = "status" if page is self.audio_manager.list_jobs_page else "state"

        response = self.client.get(path, params={state_name: "FAILED"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])
        self.assertEqual(response.headers["X-Total-Count"], "0")
        page.assert_called_once_with(
            *args, limit=None, offset=0, **{state_name: internal_state}
        )
        self.assertEqual(
            self.client.get(path, params={state_name: "UNKNOWN"}).status_code, 422
        )

    def test_audio_list_without_params_returns_all(self) -> None:
        self._assert_returns_all(
            "/jobs/audio/status", self.audio_manager.list_jobs_page, _audio_job
        )

    def test_audio_list_limit_offset(self) -> None:
        self._assert_limit_offset(
            "/jobs/audio/status", self.audio_manager.list_jobs_page, _audio_job
        )

    def test_audio_list_state_filter(self) -> None:
        self._assert_state_filter(
            "/jobs/audio/status",
            self.audio_manager.list_jobs_page,
            InternalAudioJobState.FAILED,
        )

    def test_performance_list_without_params_returns_all(self) -> None:
        self._assert_returns_all(
            "/jobs/tests/performance/status",
            self.tests_page,
            _performance_job,
            InternalPerformanceJobStatus,
        )

    def test_performance_list_limit_offset(self) -> None:
        self._assert_limit_offset(
            "/jobs/tests/performance/status",
            self.tests_page,
            _performance_job,
            InternalPerformanceJobStatus,
        )

    def test_performance_list_state_filter(self) -> None:
        self._assert_state_filter(
            "/jobs/tests/performance/status",
            self.tests_page,
            InternalTestJobState.FAILED,
            InternalPerformanceJobStatus,
        )

    def test_density_list_without_params_returns_all(self) -> None:
        self._assert_returns_all(
            "/jobs/tests/density/status",
            self.tests_page,
            _density_job,
            InternalDensityJobStatus,
        )

    def test_density_list_limit_offset(self) -> None:
        self._assert_limit_offset(
            "/jobs/tests/density/status",
            self.tests_page,
            _density_job,
            InternalDensityJobStatus,
        )

    def test_density_list_state_filter(self) -> None:
        self._assert_state_filter(
            "/jobs/tests/density/status",
            self.tests_page,
            InternalTestJobState.FAILED,
            InternalDensityJobStatus,
        )

    def test_benchmark_list_without_params_returns_all(self) -> None:
        self._assert_returns_all(
            "/jobs/tests/benchmark/status", self.benchmark_page, _benchmark_job
        )

    def test_benchmark_list_limit_offset(self) -> None:
        self._assert_limit_offset(
            "/jobs/tests/benchmark/status", self.benchmark_page, _benchmark_job
        )

    def test_benchmark_list_state_filter(self) -> None:
        self._assert_state_filter(
            "/jobs/tests/benchmark/status",
            self.benchmark_page,
            InternalTestJobState.FAILED,
        )

    def test_optimization_list_without_params_returns_all(self) -> None:
        self._assert_returns_all(
            "/jobs/optimization/status", self.optimization_page, _optimization_job
        )

    def test_optimization_list_limit_offset(self) -> None:
        self._assert_limit_offset(
            "/jobs/optimization/status", self.optimization_page, _optimization_job
        )

    def test_optimization_list_state_filter(self) -> None:
        self._assert_state_filter(
            "/jobs/optimization/status",
            self.optimization_page,
            InternalOptimizationJobState.FAILED,
        )

    def test_validation_list_without_params_returns_all(self) -> None:
        self._assert_returns_all(
            "/jobs/validation/status", self.validation_page, _validation_job
        )

    def test_validation_list_limit_offset(self) -> None:
        self._assert_limit_offset(
            "/jobs/validation/status", self.validation_page, _validation_job
        )

    def test_validation_list_state_filter(self) -> None:
        self._assert_state_filter(
            "/jobs/validation/status",
            self.validation_page,
            InternalValidationJobState.FAILED,
        )

    def test_model_download_list_without_params_returns_all(self) -> None:
        self._assert_returns_all("/jobs/models/status", self.model_page, _model_job)

    def test_model_download_list_limit_offset(self) -> None:
        self._assert_limit_offset("/jobs/models/status", self.model_page, _model_job)

    def test_model_download_list_state_filter(self) -> None:
        self._assert_state_filter(
            "/jobs/models/status",
            self.model_page,
            InternalModelDownloadJobState.FAILED,
        )

    def test_limit_out_of_range_rejected(self) -> None:
        for path in PATHS:
            for params in ({"limit": 0}, {"limit": 501}, {"offset": -1}):
                with self.subTest(path=path, params=params):
                    response = self.client.get(path, params=params)

                    self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
