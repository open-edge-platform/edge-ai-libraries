import time
import unittest
from typing import cast
from unittest.mock import ANY, patch, MagicMock

from benchmark import BenchmarkResult
from dlsps2_runner import Dlsps2PipelineRunner
from graph import Graph
from job_codec import encode
from internal_types import (
    InternalDensityJobStatus,
    InternalDensityJobSummary,
    InternalExecutionConfig,
    InternalMetadataMode,
    InternalOutputMode,
    InternalPerformanceJobStatus,
    InternalPerformanceJobSummary,
    InternalPipelineDensitySpec,
    InternalPipelinePerformanceSpec,
    InternalPipelineStreamSpec,
    InternalDensityTestSpec,
    InternalPerformanceTestSpec,
    InternalTestJobState,
)
from managers.execution_coordinator import ExecutionCoordinator
from managers.tests_manager import (
    LATENCY_NOT_COLLECTED_DETAIL,
    MAX_PIPELINE_EVENT_PROMPT_CHARS,
    MAX_PIPELINE_EVENT_TEXT_CHARS,
    MAX_PIPELINE_EVENTS_PER_JOB,
    PIPELINE_EVENT_TRUNCATION_SUFFIX,
    TestsManager,
)
from managers.pipeline_manager import PipelineManager, PipelineCommand
from pipeline_runner import PipelineEvent, PipelineResult
from job_store import JobStore, JobType
from tests.unit.db_test_utils import TempDatabase


def create_simple_graph() -> Graph:
    """Helper to create a simple valid pipeline Graph object from a dict."""
    return Graph.from_dict(
        {
            "nodes": [
                {"id": "0", "type": "fakesrc", "data": {}},
                {"id": "1", "type": "fakesink", "data": {}},
            ],
            "edges": [{"id": "0", "source": "0", "target": "1"}],
        }
    )


def create_usb_camera_graph(device: str = "/dev/video0") -> Graph:
    """Helper to create a pipeline Graph object with USB camera source (v4l2src)."""
    return Graph.from_dict(
        {
            "nodes": [
                {"id": "0", "type": "v4l2src", "data": {"device": device}},
                {"id": "1", "type": "fakesink", "data": {}},
            ],
            "edges": [{"id": "0", "source": "0", "target": "1"}],
        }
    )


def create_gige_camera_graph(camera_name: str) -> Graph:
    """Helper to create a pipeline Graph object with GigE camera source (aravissrc)."""
    return Graph.from_dict(
        {
            "nodes": [
                {"id": "0", "type": "aravissrc", "data": {"camera-name": camera_name}},
                {"id": "1", "type": "fakesink", "data": {}},
            ],
            "edges": [{"id": "0", "source": "0", "target": "1"}],
        }
    )


def _stored_job(manager: TestsManager, job_id: str):
    """Status of a finished job, which the manager keeps only in the database."""
    job = manager.get_job_status(job_id)
    assert job is not None
    return job


def create_internal_execution_config(
    output_mode: InternalOutputMode = InternalOutputMode.DISABLED,
    max_runtime: float = 0,
    metadata_mode: InternalMetadataMode = InternalMetadataMode.DISABLED,
) -> InternalExecutionConfig:
    """Helper to create InternalExecutionConfig for testing."""
    return InternalExecutionConfig(
        output_mode=output_mode,
        max_runtime=max_runtime,
        metadata_mode=metadata_mode,
    )


def create_internal_performance_spec(
    pipeline_id: str = "/pipelines/pipeline-test123/variants/variant-abc",
    pipeline_name: str = "Test Pipeline",
    streams: int = 1,
) -> InternalPipelinePerformanceSpec:
    """Helper to create InternalPipelinePerformanceSpec for testing."""
    return InternalPipelinePerformanceSpec(
        pipeline_id=pipeline_id,
        pipeline_name=pipeline_name,
        pipeline_graph=create_simple_graph(),
        streams=streams,
    )


def create_internal_density_spec(
    pipeline_id: str = "/pipelines/pipeline-test123/variants/variant-abc",
    pipeline_name: str = "Test Pipeline",
    stream_rate: int = 100,
) -> InternalPipelineDensitySpec:
    """Helper to create InternalPipelineDensitySpec for testing."""
    return InternalPipelineDensitySpec(
        pipeline_id=pipeline_id,
        pipeline_name=pipeline_name,
        pipeline_graph=create_simple_graph(),
        stream_rate=stream_rate,
    )


def create_internal_performance_test_spec(
    pipeline_specs: list[InternalPipelinePerformanceSpec] | None = None,
    execution_config: InternalExecutionConfig | None = None,
    original_request: dict | None = None,
) -> InternalPerformanceTestSpec:
    """Helper to create InternalPerformanceTestSpec for testing."""
    if pipeline_specs is None:
        pipeline_specs = [create_internal_performance_spec()]
    if execution_config is None:
        execution_config = create_internal_execution_config()
    if original_request is None:
        original_request = {"pipeline_performance_specs": [], "execution_config": {}}
    return InternalPerformanceTestSpec(
        pipeline_performance_specs=pipeline_specs,
        execution_config=execution_config,
        original_request=original_request,
    )


def create_internal_density_test_spec(
    pipeline_specs: list[InternalPipelineDensitySpec] | None = None,
    fps_floor: int = 30,
    execution_config: InternalExecutionConfig | None = None,
    original_request: dict | None = None,
) -> InternalDensityTestSpec:
    """Helper to create InternalDensityTestSpec for testing."""
    if pipeline_specs is None:
        pipeline_specs = [create_internal_density_spec()]
    if execution_config is None:
        execution_config = create_internal_execution_config()
    if original_request is None:
        original_request = {
            "fps_floor": fps_floor,
            "pipeline_density_specs": [],
            "execution_config": {},
        }
    return InternalDensityTestSpec(
        fps_floor=fps_floor,
        pipeline_density_specs=pipeline_specs,
        execution_config=execution_config,
        original_request=original_request,
    )


class _TempDbTestCase(unittest.TestCase):
    """Gives every test its own database, which TestsManager persists jobs to."""

    def setUp(self):
        temp_database = TempDatabase()
        temp_database.start()
        self.addCleanup(temp_database.stop)


class TestTestsManager(_TempDbTestCase):
    def setUp(self):
        """Reset singleton state before each test."""
        super().setUp()
        TestsManager._instance = None
        PipelineManager._instance = None
        # Workers are mocked out here, so they never release their execution
        # lease; drop the coordinator to keep tests independent.
        ExecutionCoordinator._instance = None

    def tearDown(self):
        """Reset singleton state after each test."""
        TestsManager._instance = None
        PipelineManager._instance = None
        ExecutionCoordinator._instance = None

    @patch("managers.tests_manager.PipelineManager")
    def test_test_performance_calls_execute_performance_test_and_returns_job_id(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()
        initial_count = len(manager.jobs)

        internal_spec = create_internal_performance_test_spec()

        with patch.object(manager, "_execute_performance_test") as mock_execute:
            job_id = manager.test_performance(internal_spec)
            self.assertIsInstance(job_id, str)
            self.assertIn(job_id, manager.jobs)
            self.assertEqual(initial_count + 1, len(manager.jobs))
            mock_execute.assert_called_once()
            self.assertEqual(mock_execute.call_args[0][:2], (job_id, internal_spec))

    @patch("managers.tests_manager.PipelineManager")
    def test_test_performance_creates_job_with_running_state(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()
        original_request = {
            "pipeline_performance_specs": [
                {
                    "pipeline": {
                        "source": "variant",
                        "pipeline_id": "pipeline-test456",
                        "variant_id": "variant-def",
                    },
                    "streams": 1,
                }
            ],
            "execution_config": {"output_mode": "disabled", "max_runtime": 0},
        }
        internal_spec = create_internal_performance_test_spec(
            pipeline_specs=[
                create_internal_performance_spec(
                    pipeline_id="/pipelines/pipeline-test456/variants/variant-def",
                    pipeline_name="Test Pipeline 456",
                )
            ],
            original_request=original_request,
        )

        with patch.object(manager, "_execute_performance_test"):
            job_id = manager.test_performance(internal_spec)
            job = manager.jobs[job_id]
            assert isinstance(job, InternalPerformanceJobStatus)
            self.assertEqual(job.request, original_request)
            self.assertEqual(job.state, InternalTestJobState.RUNNING)
            self.assertIsInstance(job.start_time, int)
            self.assertIsNone(job.end_time)
            self.assertEqual(job.details, [])

    @patch("managers.tests_manager.PipelineManager")
    def test_test_density_creates_job_with_running_state_and_returns_job_id(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()
        initial_count = len(manager.jobs)

        original_request = {
            "fps_floor": 30,
            "pipeline_density_specs": [
                {
                    "pipeline": {
                        "source": "variant",
                        "pipeline_id": "pipeline-test789",
                        "variant_id": "variant-ghi",
                    },
                    "stream_rate": 100,
                }
            ],
            "execution_config": {"output_mode": "disabled", "max_runtime": 0},
        }
        internal_spec = create_internal_density_test_spec(
            pipeline_specs=[
                create_internal_density_spec(
                    pipeline_id="/pipelines/pipeline-test789/variants/variant-ghi",
                    pipeline_name="Test Pipeline 789",
                )
            ],
            original_request=original_request,
        )

        with patch.object(manager, "_execute_density_test") as mock_execute:
            job_id = manager.test_density(internal_spec)
            self.assertIsInstance(job_id, str)
            self.assertEqual(initial_count + 1, len(manager.jobs))

            job = manager.jobs[job_id]
            assert isinstance(job, InternalDensityJobStatus)
            self.assertEqual(job.request, original_request)
            self.assertEqual(job.state, InternalTestJobState.RUNNING)
            self.assertIsInstance(job.start_time, int)
            self.assertIsNone(job.end_time)
            self.assertEqual(job.details, [])

            mock_execute.assert_called_once()
            self.assertEqual(mock_execute.call_args[0][:2], (job_id, internal_spec))

    @patch("managers.tests_manager.PipelineManager")
    def test_get_job_statuses_by_type_returns_correct_statuses(
        self, mock_pipeline_manager_cls
    ):
        """
        get_job_statuses_by_type backs the two job listing endpoints, which read
        from a single mixed jobs dict. It must return every job of the requested
        type and no job of the other type, regardless of job state.
        """
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()

        now = int(time.time() * 1000)
        performance_request = {
            "pipeline_performance_specs": [],
            "execution_config": {},
        }
        density_request = {
            "fps_floor": 30,
            "pipeline_density_specs": [],
            "execution_config": {},
        }

        # Only one job runs at a time, but finished jobs stay in the dict, so a
        # mixed history is the normal state. Registered directly because
        # test_performance/test_density would be rejected by the execution guard.
        finished_performance = InternalPerformanceJobStatus(
            id="job-performance-done",
            request=performance_request,
            start_time=now - 2000,
            end_time=now - 1000,
            state=InternalTestJobState.COMPLETED,
        )
        running_performance = InternalPerformanceJobStatus(
            id="job-performance-running",
            request=performance_request,
            start_time=now,
            state=InternalTestJobState.RUNNING,
        )
        finished_density = InternalDensityJobStatus(
            id="job-density-done",
            request=density_request,
            start_time=now - 4000,
            end_time=now - 3000,
            state=InternalTestJobState.COMPLETED,
        )
        for job in (finished_performance, running_performance, finished_density):
            manager.jobs[job.id] = job

        performance_statuses = manager.get_job_statuses_by_type(
            InternalPerformanceJobStatus
        )
        density_statuses = manager.get_job_statuses_by_type(InternalDensityJobStatus)

        for status in performance_statuses:
            self.assertIsInstance(status, InternalPerformanceJobStatus)
        for status in density_statuses:
            self.assertIsInstance(status, InternalDensityJobStatus)

        self.assertEqual(
            {status.id for status in performance_statuses},
            {finished_performance.id, running_performance.id},
        )
        self.assertEqual(
            {status.id for status in density_statuses},
            {finished_density.id},
        )

    @patch("managers.tests_manager.PipelineManager")
    def test_get_job_status_returns_none_for_nonexistent_job(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()
        status = manager.get_job_status("nonexistent-job-id")
        self.assertIsNone(status)

    @patch("managers.tests_manager.PipelineManager")
    def test_get_job_status_returns_correct_status(self, mock_pipeline_manager_cls):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()

        original_request = {
            "pipeline_performance_specs": [],
            "execution_config": {},
        }

        streams_per_pipeline = [
            InternalPipelineStreamSpec(
                id="/pipelines/pipeline-abc123/variants/variant-abc",
                streams=1,
            )
        ]

        job = InternalPerformanceJobStatus(
            id="test-job-id",
            request=original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
            total_fps=120,
            per_stream_fps=30,
            total_streams=1,
            streams_per_pipeline=streams_per_pipeline,
        )
        manager.jobs[job.id] = job

        status = manager.get_job_status(job.id)
        self.assertIsNotNone(status)
        assert status is not None
        self.assertIsInstance(status, InternalPerformanceJobStatus)
        self.assertEqual(status.id, job.id)
        self.assertEqual(status.state, InternalTestJobState.RUNNING)
        self.assertEqual(status.total_fps, job.total_fps)
        self.assertEqual(status.per_stream_fps, job.per_stream_fps)
        self.assertEqual(status.total_streams, job.total_streams)
        self.assertEqual(status.details, [])

        self.assertIsNotNone(status.streams_per_pipeline)
        for spec in status.streams_per_pipeline or []:
            self.assertIsInstance(spec, InternalPipelineStreamSpec)

    @patch("managers.tests_manager.PipelineManager")
    def test_get_job_summary_returns_none_for_nonexistent_job(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()
        summary = manager.get_job_summary("nonexistent-job-id")
        self.assertIsNone(summary)

    @patch("managers.tests_manager.PipelineManager")
    def test_get_job_summary_returns_correct_summary(self, mock_pipeline_manager_cls):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()

        original_request = {
            "pipeline_performance_specs": [
                {
                    "pipeline": {
                        "source": "variant",
                        "pipeline_id": "pipeline-def456",
                        "variant_id": "variant-def",
                    },
                    "streams": 1,
                }
            ],
            "execution_config": {"output_mode": "disabled", "max_runtime": 0},
        }

        job = InternalPerformanceJobStatus(
            id="test-job-id",
            request=original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job.id] = job

        summary = manager.get_job_summary(job.id)
        self.assertIsNotNone(summary)
        assert summary is not None
        self.assertIsInstance(summary, InternalPerformanceJobSummary)
        self.assertEqual(summary.id, job.id)
        self.assertEqual(summary.request, job.request)

    @patch("managers.tests_manager.PipelineManager")
    def test_get_job_summary_returns_density_summary_for_density_job(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()

        original_request = {
            "fps_floor": 30,
            "pipeline_density_specs": [],
            "execution_config": {},
        }

        job = InternalDensityJobStatus(
            id="test-density-summary",
            request=original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job.id] = job

        summary = manager.get_job_summary(job.id)
        self.assertIsNotNone(summary)
        assert summary is not None
        self.assertIsInstance(summary, InternalDensityJobSummary)
        self.assertEqual(summary.id, job.id)
        self.assertEqual(summary.request, job.request)

    @patch("managers.tests_manager.PipelineManager")
    def test_stop_job_stops_running_job(self, mock_pipeline_manager_cls):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()

        # Create a job and runner manually and add them to the manager
        original_request = {"pipeline_performance_specs": [], "execution_config": {}}

        job_id = "test-job-id"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job
        manager.runners[job_id] = Dlsps2PipelineRunner(mode="normal", max_runtime=0)

        success, message = manager.stop_job(job_id)
        self.assertTrue(success)
        self.assertIn(f"Job {job_id} stopped", message)

    @patch("managers.tests_manager.PipelineManager")
    def test_stop_job_returns_false_for_nonexistent_job(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()
        success, message = manager.stop_job("nonexistent-job-id")
        self.assertFalse(success)
        self.assertIn("not found", message)

    @patch("managers.tests_manager.PipelineManager")
    def test_stop_job_returns_false_for_nonexistent_runner(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()

        # Create a job without a runner
        original_request = {"pipeline_performance_specs": [], "execution_config": {}}

        job_id = "test-job-id"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job

        success, message = manager.stop_job(job_id)
        self.assertFalse(success)
        self.assertIn(
            f"No active runner found for job {job_id}. It may have already completed or was never started.",
            message,
        )

    @patch("managers.tests_manager.PipelineManager")
    def test_stop_job_returns_false_for_not_running_job(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()

        # Create a job that is not running
        original_request = {"pipeline_performance_specs": [], "execution_config": {}}

        job_id = "test-job-id"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.COMPLETED,
        )
        manager.jobs[job_id] = job
        manager.runners[job_id] = Dlsps2PipelineRunner(mode="normal", max_runtime=0)

        success, message = manager.stop_job(job_id)
        self.assertFalse(success)
        self.assertIn(f"Job {job_id} is not running", message)

    @patch("managers.tests_manager.PipelineManager")
    def test_execute_performance_test_starts_pipeline(self, mock_pipeline_manager_cls):
        mock_pipeline_manager_instance = MagicMock()
        mock_pipeline_manager_instance.build_pipeline_command.return_value = (
            PipelineCommand(
                command="fakesrc ! fakesink",
                video_output_paths={},
                live_stream_urls={},
                metadata_file_paths={},
                streams_per_pipeline={},
            )
        )
        mock_pipeline_manager_cls.return_value = mock_pipeline_manager_instance

        manager = TestsManager()

        internal_spec = create_internal_performance_test_spec(
            pipeline_specs=[
                create_internal_performance_spec(
                    pipeline_id="/pipelines/pipeline-pqr678/variants/variant-pqr",
                )
            ],
        )

        job_id = "test-job-start"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job

        with (
            patch.object(
                Dlsps2PipelineRunner,
                "run",
                return_value=PipelineResult(
                    total_fps=100.0, per_stream_fps=100.0, num_streams=1, exit_code=0
                ),
            ) as mock_run,
            patch(
                "managers.tests_manager.collect_video_outputs_from_dirs",
                return_value={},
            ),
        ):
            manager._execute_performance_test(job_id, internal_spec)
            self.assertIsNotNone(manager.get_job_status(job_id))
            mock_run.assert_called_once()
            # Verify build_pipeline_command was called with job_id
            mock_pipeline_manager_instance.build_pipeline_command.assert_called_once()
            call_args = mock_pipeline_manager_instance.build_pipeline_command.call_args
            self.assertEqual(
                call_args[0][2], job_id
            )  # Third positional argument is job_id

    @patch("managers.tests_manager.PipelineManager")
    def test_execute_performance_test_updates_metrics_on_completion(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_instance = MagicMock()
        mock_pipeline_manager_instance.build_pipeline_command.return_value = (
            PipelineCommand(
                command="fakesrc ! fakesink",
                video_output_paths={},
                live_stream_urls={},
                metadata_file_paths={},
                streams_per_pipeline={},
            )
        )
        mock_pipeline_manager_cls.return_value = mock_pipeline_manager_instance

        manager = TestsManager()

        internal_spec = create_internal_performance_test_spec(
            pipeline_specs=[
                create_internal_performance_spec(
                    pipeline_id="/pipelines/pipeline-test/variants/variant-1",
                    streams=1,
                ),
                create_internal_performance_spec(
                    pipeline_id="/pipelines/pipeline-test/variants/variant-2",
                    streams=2,
                ),
            ],
        )

        job_id = "test-job-metrics"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job

        with (
            patch.object(
                Dlsps2PipelineRunner,
                "run",
                return_value=PipelineResult(
                    total_fps=300.0, per_stream_fps=100.0, num_streams=3, exit_code=0
                ),
            ),
            patch(
                "managers.tests_manager.collect_video_outputs_from_dirs",
                return_value={},
            ),
        ):
            manager._execute_performance_test(job_id, internal_spec)

        updated = _stored_job(manager, job_id)
        self.assertEqual(updated.state, InternalTestJobState.COMPLETED)
        self.assertEqual(updated.details, ["Pipeline completed successfully"])
        self.assertEqual(updated.total_fps, 300.0)
        self.assertEqual(updated.per_stream_fps, 100.0)
        self.assertEqual(updated.total_streams, 3)
        self.assertIsNotNone(updated.streams_per_pipeline)
        self.assertEqual(len(updated.streams_per_pipeline or []), 2)

        # Verify streams_per_pipeline uses InternalPipelineStreamSpec internally
        if updated.streams_per_pipeline:
            for spec in updated.streams_per_pipeline:
                self.assertIsInstance(spec, InternalPipelineStreamSpec)
                self.assertTrue(spec.id.startswith("/pipelines/"))
                self.assertIn("/variants/", spec.id)

        self.assertNotIn(job_id, manager.runners)

    @patch("managers.tests_manager.PipelineManager")
    def test_execute_performance_test_cancelled_with_zero_exit_code_marks_completed(
        self, mock_pipeline_manager_cls
    ):
        """When cancelled and exit code is 0, job should be COMPLETED with result data saved."""
        mock_pipeline_manager_instance = MagicMock()
        # build_pipeline_command now returns dict[str, str] (directory paths)
        mock_pipeline_manager_instance.build_pipeline_command.return_value = (
            PipelineCommand(
                command="fakesrc ! fakesink",
                video_output_paths={
                    "/pipelines/p/variants/v": "/tmp/output/pipeline_dir"
                },
                live_stream_urls={},
                metadata_file_paths={},
                streams_per_pipeline={},
            )
        )
        mock_pipeline_manager_cls.return_value = mock_pipeline_manager_instance

        manager = TestsManager()

        internal_spec = create_internal_performance_test_spec()

        job_id = "test-job-cancel-completed"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job

        # collect_video_outputs_from_dirs converts dir paths to file lists
        collected_files = {
            "/pipelines/p/variants/v": ["/tmp/output/pipeline_dir/main_output.mp4"]
        }

        with (
            patch.object(
                Dlsps2PipelineRunner,
                "run",
                return_value=PipelineResult(
                    total_fps=100.0,
                    per_stream_fps=100.0,
                    num_streams=1,
                    exit_code=0,
                    cancelled=True,
                ),
            ),
            patch(
                "managers.tests_manager.collect_video_outputs_from_dirs",
                return_value=collected_files,
            ),
        ):
            manager._execute_performance_test(job_id, internal_spec)

        updated = _stored_job(manager, job_id)
        self.assertEqual(updated.state, InternalTestJobState.COMPLETED)
        self.assertEqual(updated.details, ["Cancelled by user"])
        # Result data should be saved
        self.assertEqual(updated.total_fps, 100.0)
        self.assertEqual(updated.per_stream_fps, 100.0)
        self.assertEqual(updated.total_streams, 1)
        self.assertIsNotNone(updated.video_output_paths)
        self.assertEqual(
            updated.video_output_paths,
            {"/pipelines/p/variants/v": ["/tmp/output/pipeline_dir/main_output.mp4"]},
        )
        self.assertNotIn(job_id, manager.runners)

    @patch("managers.tests_manager.PipelineManager")
    def test_execute_performance_test_cancelled_with_nonzero_exit_code_marks_failed(
        self, mock_pipeline_manager_cls
    ):
        """When cancelled and exit code is non-zero, job should be FAILED."""
        mock_pipeline_manager_instance = MagicMock()
        mock_pipeline_manager_instance.build_pipeline_command.return_value = (
            PipelineCommand(
                command="fakesrc ! fakesink",
                video_output_paths={},
                live_stream_urls={},
                metadata_file_paths={},
                streams_per_pipeline={},
            )
        )
        mock_pipeline_manager_cls.return_value = mock_pipeline_manager_instance

        manager = TestsManager()

        internal_spec = create_internal_performance_test_spec()

        job_id = "test-job-cancel-failed"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job

        with (
            patch.object(
                Dlsps2PipelineRunner,
                "run",
                return_value=PipelineResult(
                    total_fps=0.0,
                    per_stream_fps=0.0,
                    num_streams=1,
                    exit_code=1,
                    cancelled=True,
                ),
            ),
            patch(
                "managers.tests_manager.collect_video_outputs_from_dirs",
                return_value={},
            ),
        ):
            manager._execute_performance_test(job_id, internal_spec)

        updated = _stored_job(manager, job_id)
        self.assertEqual(updated.state, InternalTestJobState.FAILED)
        self.assertIn("Cancelled by user", updated.details)
        self.assertNotIn(job_id, manager.runners)

    @patch("managers.tests_manager.PipelineManager")
    def test_execute_performance_test_sets_error_on_exception(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_instance = MagicMock()
        mock_pipeline_manager_instance.build_pipeline_command.side_effect = ValueError(
            "boom"
        )
        mock_pipeline_manager_cls.return_value = mock_pipeline_manager_instance

        manager = TestsManager()

        internal_spec = create_internal_performance_test_spec()

        job_id = "test-job-exception"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job

        manager._execute_performance_test(job_id, internal_spec)

        updated = _stored_job(manager, job_id)
        self.assertEqual(updated.state, InternalTestJobState.FAILED)
        self.assertIsInstance(updated.details, list)
        self.assertTrue(len(updated.details) > 0)
        self.assertIn("boom", updated.details[0])
        self.assertNotIn(job_id, manager.runners)

    @patch("managers.tests_manager.Benchmark")
    @patch("managers.tests_manager.PipelineManager")
    def test_execute_density_test_updates_metrics_on_completion(
        self, mock_pipeline_manager_cls, mock_benchmark_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        mock_benchmark_instance = MagicMock()
        # BenchmarkResult.video_output_paths is now dict[str, str] (directory paths)
        mock_benchmark_instance.run.return_value = BenchmarkResult(
            n_streams=3,
            streams_per_pipeline=[
                InternalPipelineStreamSpec(
                    id="/pipelines/pipeline-test/variants/variant-1",
                    streams=2,
                ),
                InternalPipelineStreamSpec(
                    id="/pipelines/pipeline-test/variants/variant-2",
                    streams=1,
                ),
            ],
            per_stream_fps=90.0,
            video_output_paths={},
        )
        mock_benchmark_instance.runner.is_cancelled.return_value = False
        mock_benchmark_cls.return_value = mock_benchmark_instance

        manager = TestsManager()

        internal_spec = create_internal_density_test_spec(
            pipeline_specs=[
                create_internal_density_spec(
                    pipeline_id="/pipelines/pipeline-test/variants/variant-1",
                    stream_rate=50,
                ),
                create_internal_density_spec(
                    pipeline_id="/pipelines/pipeline-test/variants/variant-2",
                    stream_rate=50,
                ),
            ],
        )

        job_id = "test-density-success"
        job = InternalDensityJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job

        with patch(
            "managers.tests_manager.collect_video_outputs_from_dirs", return_value={}
        ):
            manager._execute_density_test(job_id, internal_spec)

        mock_benchmark_instance.run.assert_called_once()
        call_kwargs = mock_benchmark_instance.run.call_args[1]
        self.assertEqual(call_kwargs["job_id"], job_id)

        updated = _stored_job(manager, job_id)
        self.assertEqual(updated.state, InternalTestJobState.COMPLETED)
        self.assertEqual(updated.details, ["Density test completed successfully"])
        self.assertEqual(updated.per_stream_fps, 90.0)
        self.assertEqual(len(updated.streams_per_pipeline or []), 2)
        self.assertEqual(updated.total_streams, 3)
        self.assertNotIn(job_id, manager.runners)

    @patch("managers.tests_manager.Benchmark")
    @patch("managers.tests_manager.PipelineManager")
    def test_execute_density_test_cancelled_marks_failed(
        self, mock_pipeline_manager_cls, mock_benchmark_cls
    ):
        """Cancelled density tests are always FAILED regardless of results."""
        mock_pipeline_manager_cls.return_value = MagicMock()

        mock_benchmark_instance = MagicMock()
        # BenchmarkResult.video_output_paths is now dict[str, str] (directory paths)
        mock_benchmark_instance.run.return_value = BenchmarkResult(
            n_streams=3,
            streams_per_pipeline=[
                InternalPipelineStreamSpec(
                    id="/pipelines/pipeline-test/variants/variant-1",
                    streams=3,
                ),
            ],
            per_stream_fps=90.0,
            video_output_paths={},
        )
        mock_benchmark_instance.runner.is_cancelled.return_value = True
        mock_benchmark_cls.return_value = mock_benchmark_instance

        manager = TestsManager()

        internal_spec = create_internal_density_test_spec()

        job_id = "test-density-cancel"
        job = InternalDensityJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job

        with patch(
            "managers.tests_manager.collect_video_outputs_from_dirs", return_value={}
        ):
            manager._execute_density_test(job_id, internal_spec)

        updated = _stored_job(manager, job_id)
        self.assertEqual(updated.state, InternalTestJobState.FAILED)
        self.assertEqual(updated.details, ["Cancelled by user"])
        self.assertNotIn(job_id, manager.runners)

    @patch("managers.tests_manager.Benchmark")
    @patch("managers.tests_manager.PipelineManager")
    def test_execute_density_test_sets_error_on_exception(
        self, mock_pipeline_manager_cls, mock_benchmark_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        mock_benchmark_instance = MagicMock()
        mock_benchmark_instance.run.side_effect = RuntimeError("density test failed")
        mock_benchmark_cls.return_value = mock_benchmark_instance

        manager = TestsManager()

        internal_spec = create_internal_density_test_spec()

        job_id = "test-density-exception"
        job = InternalDensityJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job

        manager._execute_density_test(job_id, internal_spec)

        updated = _stored_job(manager, job_id)
        self.assertEqual(updated.state, InternalTestJobState.FAILED)
        self.assertIsInstance(updated.details, list)
        self.assertTrue(len(updated.details) > 0)
        self.assertIn("density test failed", updated.details[0])
        self.assertNotIn(job_id, manager.runners)


class TestExecutionConfigValidation(_TempDbTestCase):
    """Test cases for ExecutionConfig validation in TestsManager."""

    def setUp(self):
        """Reset singleton state before each test."""
        super().setUp()
        TestsManager._instance = None
        PipelineManager._instance = None

    def tearDown(self):
        """Reset singleton state after each test."""
        TestsManager._instance = None
        PipelineManager._instance = None

    @patch("managers.tests_manager.PipelineManager")
    def test_validate_execution_config_file_with_max_runtime_raises_error(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()
        execution_config = create_internal_execution_config(
            output_mode=InternalOutputMode.FILE,
            max_runtime=60,
            metadata_mode=InternalMetadataMode.DISABLED,
        )

        with self.assertRaises(ValueError) as context:
            manager._validate_execution_config(execution_config, is_density_test=False)

        self.assertIn(
            "output_mode='file' cannot be combined with max_runtime > 0",
            str(context.exception),
        )

    @patch("managers.tests_manager.PipelineManager")
    def test_validate_execution_config_file_with_zero_runtime_succeeds(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()
        execution_config = create_internal_execution_config(
            output_mode=InternalOutputMode.FILE,
            max_runtime=0,
            metadata_mode=InternalMetadataMode.DISABLED,
        )

        manager._validate_execution_config(execution_config, is_density_test=False)

    @patch("managers.tests_manager.PipelineManager")
    def test_validate_execution_config_live_stream_for_density_raises_error(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()
        execution_config = create_internal_execution_config(
            output_mode=InternalOutputMode.LIVE_STREAM,
            max_runtime=60,
            metadata_mode=InternalMetadataMode.DISABLED,
        )

        with self.assertRaises(ValueError) as context:
            manager._validate_execution_config(execution_config, is_density_test=True)

        self.assertIn(
            "Density tests do not support output_mode='live_stream'",
            str(context.exception),
        )

    @patch("managers.tests_manager.PipelineManager")
    def test_validate_execution_config_live_stream_for_performance_succeeds(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()
        execution_config = create_internal_execution_config(
            output_mode=InternalOutputMode.LIVE_STREAM,
            max_runtime=60,
            metadata_mode=InternalMetadataMode.DISABLED,
        )

        manager._validate_execution_config(execution_config, is_density_test=False)

    @patch("managers.tests_manager.PipelineManager")
    def test_validate_execution_config_disabled_with_max_runtime_succeeds(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()
        execution_config = create_internal_execution_config(
            output_mode=InternalOutputMode.DISABLED,
            max_runtime=60,
            metadata_mode=InternalMetadataMode.DISABLED,
        )

        manager._validate_execution_config(execution_config, is_density_test=False)
        manager._validate_execution_config(execution_config, is_density_test=True)

    @patch("managers.tests_manager.PipelineManager")
    def test_validate_execution_config_metadata_file_for_density_raises_error(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()
        execution_config = create_internal_execution_config(
            output_mode=InternalOutputMode.DISABLED,
            max_runtime=0,
            metadata_mode=InternalMetadataMode.FILE,
        )

        with self.assertRaises(ValueError) as context:
            manager._validate_execution_config(execution_config, is_density_test=True)

        self.assertIn(
            "Density tests do not support metadata output",
            str(context.exception),
        )

    @patch("managers.tests_manager.os.sched_getaffinity", return_value={0, 1, 2, 3})
    @patch("managers.tests_manager.PipelineManager")
    def test_validate_execution_config_rejects_unavailable_cpu_cores(
        self, mock_pipeline_manager_cls, _mock_getaffinity
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()
        execution_config = create_internal_execution_config(
            output_mode=InternalOutputMode.DISABLED,
            max_runtime=0,
            metadata_mode=InternalMetadataMode.DISABLED,
        )
        execution_config.pinned_cpu_cores = [1, 9]

        with self.assertRaises(ValueError) as context:
            manager._validate_execution_config(execution_config, is_density_test=False)

        self.assertIn("pinned_cpu_cores", str(context.exception))
        self.assertIn("[9]", str(context.exception))

    @patch("managers.tests_manager.os.sched_getaffinity", return_value={0, 1, 2, 3})
    @patch("managers.tests_manager.PipelineManager")
    def test_validate_execution_config_accepts_available_cpu_cores(
        self, mock_pipeline_manager_cls, _mock_getaffinity
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()

        manager = TestsManager()
        execution_config = create_internal_execution_config(
            output_mode=InternalOutputMode.DISABLED,
            max_runtime=0,
            metadata_mode=InternalMetadataMode.DISABLED,
        )
        execution_config.pinned_cpu_cores = [0, 3]

        manager._validate_execution_config(execution_config, is_density_test=False)


class TestUSBCameraValidation(_TempDbTestCase):
    """Test cases for USB camera validation in TestsManager."""

    def setUp(self):
        super().setUp()
        TestsManager._instance = None
        PipelineManager._instance = None

    def tearDown(self):
        TestsManager._instance = None
        PipelineManager._instance = None

    @patch("managers.tests_manager.PipelineManager")
    def test_performance_single_usb_camera_single_stream_succeeds(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        spec = InternalPipelinePerformanceSpec(
            pipeline_id="/pipelines/usb-test/variants/v1",
            pipeline_name="USB Camera Pipeline",
            pipeline_graph=create_usb_camera_graph("/dev/video0"),
            streams=1,
        )
        manager._validate_usb_camera_for_performance([spec])

    @patch("managers.tests_manager.PipelineManager")
    def test_performance_single_usb_camera_multiple_streams_raises_error(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        spec = InternalPipelinePerformanceSpec(
            pipeline_id="/pipelines/usb-test/variants/v1",
            pipeline_name="USB Camera Pipeline",
            pipeline_graph=create_usb_camera_graph("/dev/video0"),
            streams=3,
        )
        with self.assertRaises(ValueError) as context:
            manager._validate_usb_camera_for_performance([spec])
        error_msg = str(context.exception)
        self.assertIn("/dev/video0", error_msg)
        self.assertIn("can only be used in one pipeline with one stream", error_msg)
        self.assertIn("total 3 stream(s)", error_msg)

    @patch("managers.tests_manager.PipelineManager")
    def test_performance_same_usb_camera_multiple_pipelines_raises_error(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        spec1 = InternalPipelinePerformanceSpec(
            pipeline_id="/pipelines/usb-test1/variants/v1",
            pipeline_name="USB Camera Pipeline 1",
            pipeline_graph=create_usb_camera_graph("/dev/video0"),
            streams=1,
        )
        spec2 = InternalPipelinePerformanceSpec(
            pipeline_id="/pipelines/usb-test2/variants/v2",
            pipeline_name="USB Camera Pipeline 2",
            pipeline_graph=create_usb_camera_graph("/dev/video0"),
            streams=1,
        )
        with self.assertRaises(ValueError) as context:
            manager._validate_usb_camera_for_performance([spec1, spec2])
        error_msg = str(context.exception)
        self.assertIn("/dev/video0", error_msg)
        self.assertIn("can only be used in one pipeline with one stream", error_msg)
        self.assertIn("2 pipeline(s)", error_msg)

    @patch("managers.tests_manager.PipelineManager")
    def test_performance_different_usb_cameras_succeeds(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        spec1 = InternalPipelinePerformanceSpec(
            pipeline_id="/pipelines/usb-test1/variants/v1",
            pipeline_name="USB Camera Pipeline 1",
            pipeline_graph=create_usb_camera_graph("/dev/video0"),
            streams=1,
        )
        spec2 = InternalPipelinePerformanceSpec(
            pipeline_id="/pipelines/usb-test2/variants/v2",
            pipeline_name="USB Camera Pipeline 2",
            pipeline_graph=create_usb_camera_graph("/dev/video1"),
            streams=1,
        )
        manager._validate_usb_camera_for_performance([spec1, spec2])

    @patch("managers.tests_manager.PipelineManager")
    def test_performance_mixed_sources_with_usb_camera_succeeds(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        spec1 = InternalPipelinePerformanceSpec(
            pipeline_id="/pipelines/usb-test/variants/v1",
            pipeline_name="USB Camera Pipeline",
            pipeline_graph=create_usb_camera_graph("/dev/video0"),
            streams=1,
        )
        spec2 = InternalPipelinePerformanceSpec(
            pipeline_id="/pipelines/file-test/variants/v2",
            pipeline_name="File Source Pipeline",
            pipeline_graph=create_simple_graph(),
            streams=5,
        )
        manager._validate_usb_camera_for_performance([spec1, spec2])

    @patch("managers.tests_manager.PipelineManager")
    def test_density_with_usb_camera_raises_error(self, mock_pipeline_manager_cls):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        spec = InternalPipelineDensitySpec(
            pipeline_id="/pipelines/usb-test/variants/v1",
            pipeline_name="USB Camera Pipeline",
            pipeline_graph=create_usb_camera_graph("/dev/video0"),
            stream_rate=100,
        )
        with self.assertRaises(ValueError) as context:
            manager._validate_no_usb_camera_for_density([spec])
        error_msg = str(context.exception)
        self.assertIn(
            "USB and GigE camera input sources are not supported in density tests",
            error_msg,
        )
        self.assertIn("/dev/video0", error_msg)
        self.assertIn("USB Camera Pipeline", error_msg)

    @patch("managers.tests_manager.PipelineManager")
    def test_density_with_multiple_usb_cameras_raises_error(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        spec1 = InternalPipelineDensitySpec(
            pipeline_id="/pipelines/usb-test1/variants/v1",
            pipeline_name="USB Camera Pipeline 1",
            pipeline_graph=create_usb_camera_graph("/dev/video0"),
            stream_rate=50,
        )
        spec2 = InternalPipelineDensitySpec(
            pipeline_id="/pipelines/usb-test2/variants/v2",
            pipeline_name="USB Camera Pipeline 2",
            pipeline_graph=create_usb_camera_graph("/dev/video1"),
            stream_rate=50,
        )
        with self.assertRaises(ValueError) as context:
            manager._validate_no_usb_camera_for_density([spec1, spec2])
        error_msg = str(context.exception)
        self.assertIn(
            "USB and GigE camera input sources are not supported in density tests",
            error_msg,
        )
        self.assertIn("/dev/video0", error_msg)
        self.assertIn("/dev/video1", error_msg)
        self.assertIn("USB Camera Pipeline 1", error_msg)
        self.assertIn("USB Camera Pipeline 2", error_msg)

    @patch("managers.tests_manager.PipelineManager")
    def test_density_with_gige_camera_raises_error(self, mock_pipeline_manager_cls):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        spec = InternalPipelineDensitySpec(
            pipeline_id="/pipelines/gige-test/variants/v1",
            pipeline_name="GigE Camera Pipeline",
            pipeline_graph=create_gige_camera_graph("12345678"),
            stream_rate=100,
        )
        with self.assertRaises(ValueError) as context:
            manager._validate_no_usb_camera_for_density([spec])
        error_msg = str(context.exception)
        self.assertIn("gige://12345678", error_msg)
        self.assertIn("GigE Camera Pipeline", error_msg)

    @patch("managers.tests_manager.PipelineManager")
    def test_performance_same_gige_camera_multiple_pipelines_raises_error(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        specs = [
            InternalPipelinePerformanceSpec(
                pipeline_id=f"/pipelines/gige-test{i}/variants/v{i}",
                pipeline_name=f"GigE Camera Pipeline {i}",
                pipeline_graph=create_gige_camera_graph("12345678"),
                streams=1,
            )
            for i in (1, 2)
        ]
        with self.assertRaises(ValueError) as context:
            manager._validate_usb_camera_for_performance(specs)
        error_msg = str(context.exception)
        self.assertIn("gige://12345678", error_msg)
        self.assertIn("can only be used in one pipeline with one stream", error_msg)

    @patch("managers.tests_manager.PipelineManager")
    def test_performance_single_gige_camera_single_stream_succeeds(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        spec = InternalPipelinePerformanceSpec(
            pipeline_id="/pipelines/gige-test/variants/v1",
            pipeline_name="GigE Camera Pipeline",
            pipeline_graph=create_gige_camera_graph("192.168.1.50"),
            streams=1,
        )
        manager._validate_usb_camera_for_performance([spec])

    @patch("managers.tests_manager.PipelineManager")
    def test_density_without_usb_camera_succeeds(self, mock_pipeline_manager_cls):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        spec = InternalPipelineDensitySpec(
            pipeline_id="/pipelines/file-test/variants/v1",
            pipeline_name="File Source Pipeline",
            pipeline_graph=create_simple_graph(),
            stream_rate=100,
        )
        manager._validate_no_usb_camera_for_density([spec])


class TestLiveStreamUrlsInPerformanceJob(_TempDbTestCase):
    """Test cases for live_stream_urls handling in performance tests."""

    def setUp(self):
        super().setUp()
        TestsManager._instance = None
        PipelineManager._instance = None

    def tearDown(self):
        TestsManager._instance = None
        PipelineManager._instance = None

    @patch("managers.tests_manager.PipelineManager")
    def test_performance_job_status_includes_live_stream_urls(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        original_request = {"pipeline_performance_specs": [], "execution_config": {}}
        job = InternalPerformanceJobStatus(
            id="test-job-live-stream",
            request=original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
            live_stream_urls={
                "/pipelines/pipeline-test/variants/variant-test": "rtsp://mediamtx:8554/stream_test"
            },
        )
        manager.jobs[job.id] = job
        status = manager.get_job_status(job.id)
        self.assertIsNotNone(status)
        assert status is not None

        # get_job_status returns internal type
        self.assertIsInstance(status, InternalPerformanceJobStatus)
        assert isinstance(status, InternalPerformanceJobStatus)
        self.assertEqual(
            status.live_stream_urls,
            {
                "/pipelines/pipeline-test/variants/variant-test": "rtsp://mediamtx:8554/stream_test"
            },
        )

    @patch("managers.tests_manager.PipelineManager")
    def test_density_job_status_does_not_include_live_stream_urls(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        original_request = {
            "fps_floor": 30,
            "pipeline_density_specs": [],
            "execution_config": {},
        }
        job = InternalDensityJobStatus(
            id="test-density-job",
            request=original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job.id] = job
        status = manager.get_job_status(job.id)
        self.assertIsNotNone(status)
        assert status is not None

        # get_job_status returns internal type
        self.assertIsInstance(status, InternalDensityJobStatus)
        self.assertFalse(hasattr(status, "live_stream_urls"))

    @patch("managers.tests_manager.PipelineManager")
    def test_execute_performance_test_updates_live_stream_urls(
        self, mock_pipeline_manager_cls
    ):
        expected_urls = {
            "/pipelines/pipeline-test/variants/variant-test": "rtsp://mediamtx:8554/stream_pipeline-test"
        }
        mock_pipeline_manager_instance = MagicMock()
        mock_pipeline_manager_instance.build_pipeline_command.return_value = (
            PipelineCommand(
                command="fakesrc ! fakesink",
                video_output_paths={},
                live_stream_urls=expected_urls,
                metadata_file_paths={},
                streams_per_pipeline={},
            )
        )
        mock_pipeline_manager_cls.return_value = mock_pipeline_manager_instance
        manager = TestsManager()
        internal_spec = create_internal_performance_test_spec(
            execution_config=create_internal_execution_config(
                output_mode=InternalOutputMode.LIVE_STREAM,
                max_runtime=60,
                metadata_mode=InternalMetadataMode.DISABLED,
            ),
        )
        job_id = "test-job-live-urls"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job
        with (
            patch.object(
                Dlsps2PipelineRunner,
                "run",
                return_value=PipelineResult(
                    total_fps=100.0, per_stream_fps=100.0, num_streams=1, exit_code=0
                ),
            ),
            patch(
                "managers.tests_manager.collect_video_outputs_from_dirs",
                return_value={},
            ),
        ):
            manager._execute_performance_test(job_id, internal_spec)
        updated = _stored_job(manager, job_id)
        assert isinstance(updated, InternalPerformanceJobStatus)
        self.assertEqual(updated.live_stream_urls, expected_urls)


class TestExecutionConfigWithMaxRuntime(_TempDbTestCase):
    """Test cases for max_runtime behavior in tests."""

    def setUp(self):
        super().setUp()
        TestsManager._instance = None
        PipelineManager._instance = None

    def tearDown(self):
        TestsManager._instance = None
        PipelineManager._instance = None

    @patch("managers.tests_manager.Dlsps2PipelineRunner")
    @patch("managers.tests_manager.PipelineManager")
    def test_execute_performance_test_uses_max_runtime_from_config(
        self, mock_pipeline_manager_cls, mock_pipeline_runner_cls
    ):
        mock_pipeline_manager_instance = MagicMock()
        mock_pipeline_manager_instance.build_pipeline_command.return_value = (
            PipelineCommand(
                command="fakesrc ! fakesink",
                video_output_paths={},
                live_stream_urls={},
                metadata_file_paths={},
                streams_per_pipeline={},
            )
        )
        mock_pipeline_manager_cls.return_value = mock_pipeline_manager_instance
        mock_runner = MagicMock()
        mock_runner.run.return_value = PipelineResult(
            total_fps=100.0, per_stream_fps=100.0, num_streams=1, exit_code=0
        )
        mock_pipeline_runner_cls.return_value = mock_runner
        manager = TestsManager()
        internal_spec = create_internal_performance_test_spec(
            execution_config=create_internal_execution_config(
                output_mode=InternalOutputMode.DISABLED,
                max_runtime=120,
                metadata_mode=InternalMetadataMode.DISABLED,
            ),
        )
        job_id = "test-job-max-runtime"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job
        with patch(
            "managers.tests_manager.collect_video_outputs_from_dirs", return_value={}
        ):
            manager._execute_performance_test(job_id, internal_spec)
        mock_pipeline_runner_cls.assert_called_once_with(
            mode="normal",
            max_runtime=120,
            enable_latency_metrics=False,
            job_id=job_id,
            on_event=ANY,
            pinned_cpu_cores=[],
        )


class TestRecordPipelineEvent(_TempDbTestCase):
    """Live pipeline events are appended to the performance job (bounded)."""

    def setUp(self):
        super().setUp()
        TestsManager._instance = None
        pipeline_manager_patcher = patch("managers.tests_manager.PipelineManager")
        pipeline_manager_patcher.start()
        self.addCleanup(pipeline_manager_patcher.stop)

    def test_events_are_appended_and_bounded(self):
        manager = TestsManager()
        job = InternalPerformanceJobStatus(
            id="job-1",
            request={},
            start_time=0,
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs["job-1"] = job

        for i in range(MAX_PIPELINE_EVENTS_PER_JOB + 5):
            manager._record_pipeline_event(
                "job-1",
                PipelineEvent(timestamp_ms=i, source="vlm", text=f"answer {i}"),
            )

        self.assertEqual(len(job.events), MAX_PIPELINE_EVENTS_PER_JOB)
        self.assertEqual(job.events[0].timestamp_ms, 5)
        self.assertEqual(
            job.events[-1].text, f"answer {MAX_PIPELINE_EVENTS_PER_JOB + 4}"
        )

    def test_unknown_job_is_ignored(self):
        manager = TestsManager()
        manager._record_pipeline_event(
            "missing", PipelineEvent(timestamp_ms=0, source="vlm", text="x")
        )

    def test_oversized_text_and_prompt_are_truncated(self):
        """Unbounded VLM output must be clamped to the per-field caps."""
        manager = TestsManager()
        job = InternalPerformanceJobStatus(
            id="job-1",
            request={},
            start_time=0,
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs["job-1"] = job

        manager._record_pipeline_event(
            "job-1",
            PipelineEvent(
                timestamp_ms=0,
                source="vlm",
                text="a" * (MAX_PIPELINE_EVENT_TEXT_CHARS * 3),
                prompt="b" * (MAX_PIPELINE_EVENT_PROMPT_CHARS * 3),
            ),
        )

        recorded = job.events[0]
        self.assertEqual(len(recorded.text), MAX_PIPELINE_EVENT_TEXT_CHARS)
        self.assertTrue(recorded.text.endswith(PIPELINE_EVENT_TRUNCATION_SUFFIX))
        assert recorded.prompt is not None
        self.assertEqual(len(recorded.prompt), MAX_PIPELINE_EVENT_PROMPT_CHARS)
        self.assertTrue(recorded.prompt.endswith(PIPELINE_EVENT_TRUNCATION_SUFFIX))

    def test_fields_within_limits_are_untouched(self):
        """Short events must not gain a truncation marker."""
        manager = TestsManager()
        job = InternalPerformanceJobStatus(
            id="job-1",
            request={},
            start_time=0,
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs["job-1"] = job

        manager._record_pipeline_event(
            "job-1",
            PipelineEvent(
                timestamp_ms=0,
                source="vlm",
                text="a" * MAX_PIPELINE_EVENT_TEXT_CHARS,
                prompt=None,
            ),
        )

        recorded = job.events[0]
        self.assertEqual(recorded.text, "a" * MAX_PIPELINE_EVENT_TEXT_CHARS)
        self.assertIsNone(recorded.prompt)


class TestInlineGraphSupport(_TempDbTestCase):
    """Test cases for inline graph support in tests."""

    def setUp(self):
        super().setUp()
        TestsManager._instance = None
        PipelineManager._instance = None
        # Workers are mocked out here, so they never release their execution
        # lease; drop the coordinator to keep tests independent.
        ExecutionCoordinator._instance = None

    def tearDown(self):
        TestsManager._instance = None
        PipelineManager._instance = None
        ExecutionCoordinator._instance = None

    @patch("managers.tests_manager.PipelineManager")
    def test_performance_test_with_inline_graph(self, mock_pipeline_manager_cls):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        internal_spec = create_internal_performance_test_spec(
            pipeline_specs=[
                create_internal_performance_spec(
                    pipeline_id="__graph-1234567890abcdef",
                    pipeline_name="__graph-1234567890abcdef",
                    streams=2,
                )
            ],
        )
        with patch.object(manager, "_execute_performance_test") as mock_execute:
            job_id = manager.test_performance(internal_spec)
            self.assertIsInstance(job_id, str)
            self.assertIn(job_id, manager.jobs)
            mock_execute.assert_called_once()
            self.assertEqual(mock_execute.call_args[0][:2], (job_id, internal_spec))

    @patch("managers.tests_manager.PipelineManager")
    def test_density_test_with_inline_graph(self, mock_pipeline_manager_cls):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        internal_spec = create_internal_density_test_spec(
            pipeline_specs=[
                create_internal_density_spec(
                    pipeline_id="__graph-abcdef1234567890",
                    pipeline_name="__graph-abcdef1234567890",
                    stream_rate=100,
                )
            ],
        )
        with patch.object(manager, "_execute_density_test") as mock_execute:
            job_id = manager.test_density(internal_spec)
            self.assertIsInstance(job_id, str)
            self.assertIn(job_id, manager.jobs)
            mock_execute.assert_called_once()
            self.assertEqual(mock_execute.call_args[0][:2], (job_id, internal_spec))

    @patch("managers.tests_manager.PipelineManager")
    def test_performance_test_with_mixed_sources(self, mock_pipeline_manager_cls):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        internal_spec = create_internal_performance_test_spec(
            pipeline_specs=[
                create_internal_performance_spec(
                    pipeline_id="/pipelines/pipeline-1/variants/variant-1",
                    pipeline_name="Pipeline 1",
                    streams=2,
                ),
                create_internal_performance_spec(
                    pipeline_id="__graph-1234567890abcdef",
                    pipeline_name="__graph-1234567890abcdef",
                    streams=3,
                ),
            ],
        )
        with patch.object(manager, "_execute_performance_test") as mock_execute:
            job_id = manager.test_performance(internal_spec)
            self.assertIn(job_id, manager.jobs)
            mock_execute.assert_called_once()

    @patch("managers.tests_manager.PipelineManager")
    def test_execute_performance_test_generates_correct_ids_for_inline_graphs(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_instance = MagicMock()
        mock_pipeline_manager_instance.build_pipeline_command.return_value = (
            PipelineCommand(
                command="fakesrc ! fakesink",
                video_output_paths={},
                live_stream_urls={},
                metadata_file_paths={},
                streams_per_pipeline={},
            )
        )
        mock_pipeline_manager_cls.return_value = mock_pipeline_manager_instance
        manager = TestsManager()
        internal_spec = create_internal_performance_test_spec(
            pipeline_specs=[
                create_internal_performance_spec(
                    pipeline_id="__graph-1234567890abcdef",
                    pipeline_name="__graph-1234567890abcdef",
                )
            ],
        )
        job_id = "test-job-inline-id"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job
        with (
            patch.object(
                Dlsps2PipelineRunner,
                "run",
                return_value=PipelineResult(
                    total_fps=100.0, per_stream_fps=100.0, num_streams=1, exit_code=0
                ),
            ),
            patch.object(Dlsps2PipelineRunner, "is_cancelled", return_value=False),
            patch(
                "managers.tests_manager.collect_video_outputs_from_dirs",
                return_value={},
            ),
        ):
            manager._execute_performance_test(job_id, internal_spec)
        updated = _stored_job(manager, job_id)
        self.assertEqual(updated.state, InternalTestJobState.COMPLETED)
        self.assertEqual(updated.details, ["Pipeline completed successfully"])
        self.assertIsNotNone(updated.streams_per_pipeline)
        if updated.streams_per_pipeline:
            spec = updated.streams_per_pipeline[0]
            self.assertIsInstance(spec, InternalPipelineStreamSpec)
            # ID should follow __graph-{hash} format for inline graphs
            self.assertTrue(spec.id.startswith("__graph-"))
            self.assertEqual(len(spec.id), len("__graph-") + 16)

    @patch("managers.tests_manager.PipelineManager")
    def test_execute_performance_test_generates_correct_ids_for_variant_refs(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_instance = MagicMock()
        mock_pipeline_manager_instance.build_pipeline_command.return_value = (
            PipelineCommand(
                command="fakesrc ! fakesink",
                video_output_paths={},
                live_stream_urls={},
                metadata_file_paths={},
                streams_per_pipeline={},
            )
        )
        mock_pipeline_manager_cls.return_value = mock_pipeline_manager_instance
        manager = TestsManager()
        internal_spec = create_internal_performance_test_spec(
            pipeline_specs=[
                create_internal_performance_spec(
                    pipeline_id="/pipelines/my-pipeline/variants/my-variant",
                    pipeline_name="My Pipeline",
                )
            ],
        )
        job_id = "test-job-variant-id"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job
        with (
            patch.object(
                Dlsps2PipelineRunner,
                "run",
                return_value=PipelineResult(
                    total_fps=100.0, per_stream_fps=100.0, num_streams=1, exit_code=0
                ),
            ),
            patch.object(Dlsps2PipelineRunner, "is_cancelled", return_value=False),
            patch(
                "managers.tests_manager.collect_video_outputs_from_dirs",
                return_value={},
            ),
        ):
            manager._execute_performance_test(job_id, internal_spec)
        updated = _stored_job(manager, job_id)
        self.assertEqual(updated.state, InternalTestJobState.COMPLETED)
        self.assertEqual(updated.details, ["Pipeline completed successfully"])
        self.assertIsNotNone(updated.streams_per_pipeline)
        if updated.streams_per_pipeline:
            spec = updated.streams_per_pipeline[0]
            self.assertIsInstance(spec, InternalPipelineStreamSpec)
            # ID should follow variant path format
            self.assertEqual(spec.id, "/pipelines/my-pipeline/variants/my-variant")


class TestPipelineStreamSpecInResults(_TempDbTestCase):
    """Test cases for InternalPipelineStreamSpec format in job results."""

    def setUp(self):
        super().setUp()
        TestsManager._instance = None
        PipelineManager._instance = None

    def tearDown(self):
        TestsManager._instance = None
        PipelineManager._instance = None

    @patch("managers.tests_manager.PipelineManager")
    def test_streams_per_pipeline_uses_internal_type_in_job(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        original_request = {"pipeline_performance_specs": [], "execution_config": {}}
        streams_per_pipeline = [
            InternalPipelineStreamSpec(
                id="/pipelines/pipeline-a/variants/variant-a",
                streams=4,
            ),
            InternalPipelineStreamSpec(
                id="/pipelines/pipeline-b/variants/variant-b",
                streams=2,
            ),
        ]
        job = InternalPerformanceJobStatus(
            id="test-stream-spec",
            request=original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.COMPLETED,
            details=["Pipeline completed successfully"],
            total_fps=180.0,
            per_stream_fps=30.0,
            total_streams=6,
            streams_per_pipeline=streams_per_pipeline,
        )
        manager.jobs[job.id] = job

        # Verify internal job uses InternalPipelineStreamSpec
        for spec in job.streams_per_pipeline or []:
            self.assertIsInstance(spec, InternalPipelineStreamSpec)

    @patch("managers.tests_manager.PipelineManager")
    def test_get_job_status_returns_internal_type_with_stream_specs(
        self, mock_pipeline_manager_cls
    ):
        mock_pipeline_manager_cls.return_value = MagicMock()
        manager = TestsManager()
        original_request = {"pipeline_performance_specs": [], "execution_config": {}}
        streams_per_pipeline = [
            InternalPipelineStreamSpec(
                id="/pipelines/pipeline-a/variants/variant-a",
                streams=4,
            ),
            InternalPipelineStreamSpec(
                id="/pipelines/pipeline-b/variants/variant-b",
                streams=2,
            ),
        ]
        job = InternalPerformanceJobStatus(
            id="test-stream-spec-internal",
            request=original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.COMPLETED,
            details=["Pipeline completed successfully"],
            total_fps=180.0,
            per_stream_fps=30.0,
            total_streams=6,
            streams_per_pipeline=streams_per_pipeline,
        )
        manager.jobs[job.id] = job

        # get_job_status returns internal type
        status = manager.get_job_status(job.id)
        self.assertIsNotNone(status)
        assert status is not None
        self.assertIsInstance(status, InternalPerformanceJobStatus)
        self.assertIsNotNone(status.streams_per_pipeline)

        for spec in status.streams_per_pipeline or []:
            self.assertIsInstance(spec, InternalPipelineStreamSpec)
            self.assertIsInstance(spec.id, str)
            self.assertIsInstance(spec.streams, int)

    def test_internal_pipeline_stream_spec_id_format_for_variant(self):
        spec = InternalPipelineStreamSpec(
            id="/pipelines/test-pipeline/variants/test-variant",
            streams=5,
        )
        self.assertTrue(spec.id.startswith("/pipelines/"))
        self.assertIn("/variants/", spec.id)
        self.assertEqual(spec.streams, 5)

    def test_internal_pipeline_stream_spec_id_format_for_inline_graph(self):
        spec = InternalPipelineStreamSpec(
            id="__graph-1234567890abcdef",
            streams=3,
        )

        self.assertTrue(spec.id.startswith("__graph-"))
        self.assertEqual(len(spec.id), len("__graph-") + 16)
        self.assertEqual(spec.streams, 3)


class TestMetadataStreamUrlsInPerformanceJob(_TempDbTestCase):
    """Test cases for metadata_stream_urls handling in performance tests."""

    def setUp(self):
        super().setUp()
        TestsManager._instance = None
        PipelineManager._instance = None

    def tearDown(self):
        TestsManager._instance = None
        PipelineManager._instance = None

    @patch("managers.tests_manager.MetadataManager")
    @patch("managers.tests_manager.PipelineManager")
    def test_execute_performance_test_registers_metadata_job_when_metadata_file_paths_present(
        self, mock_pipeline_manager_cls, mock_metadata_manager_cls
    ):
        pipeline_id = "pipeline-meta"
        metadata_files = {pipeline_id: ["/metadata/job/pipeline/metadata_0.jsonl"]}

        mock_pipeline_manager_instance = MagicMock()
        mock_pipeline_manager_instance.build_pipeline_command.return_value = (
            PipelineCommand(
                command="fakesrc ! gvametaconvert add-empty-results=true"
                " ! gvametapublish method=file file-format=json-lines"
                " file-path=/metadata/job/pipeline/metadata_0.jsonl ! fakesink",
                video_output_paths={},
                live_stream_urls={},
                metadata_file_paths=metadata_files,
                streams_per_pipeline={},
            )
        )
        mock_pipeline_manager_cls.return_value = mock_pipeline_manager_instance

        mock_metadata_manager_instance = MagicMock()
        mock_metadata_manager_cls.return_value = mock_metadata_manager_instance

        manager = TestsManager()
        internal_spec = create_internal_performance_test_spec(
            pipeline_specs=[
                create_internal_performance_spec(pipeline_id=pipeline_id),
            ],
            execution_config=create_internal_execution_config(
                metadata_mode=InternalMetadataMode.FILE,
            ),
        )
        job_id = "test-job-meta-register"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job

        with (
            patch.object(
                Dlsps2PipelineRunner,
                "run",
                return_value=PipelineResult(
                    total_fps=100.0, per_stream_fps=100.0, num_streams=1, exit_code=0
                ),
            ),
            patch(
                "managers.tests_manager.collect_video_outputs_from_dirs",
                return_value={},
            ),
        ):
            manager._execute_performance_test(job_id, internal_spec)

        mock_metadata_manager_instance.register_job.assert_called_once_with(
            job_id, metadata_files
        )

    @patch("managers.tests_manager.MetadataManager")
    @patch("managers.tests_manager.PipelineManager")
    def test_execute_performance_test_updates_metadata_stream_urls(
        self, mock_pipeline_manager_cls, mock_metadata_manager_cls
    ):
        pipeline_id = "pipeline-meta"
        metadata_files = {
            pipeline_id: [
                "/metadata/job/pipeline/metadata_0.jsonl",
                "/metadata/job/pipeline/metadata_1.jsonl",
            ]
        }

        mock_pipeline_manager_instance = MagicMock()
        mock_pipeline_manager_instance.build_pipeline_command.return_value = PipelineCommand(
            command="fakesrc ! gvametaconvert add-empty-results=true"
            " ! tee name=t ! gvametapublish name=publish0 method=file file-format=json-lines"
            " file-path=/metadata/job/pipeline/metadata_0.jsonl t. ! "
            " gvametapublish name=publish1 method=file file-format=json-lines"
            " file-path=/metadata/job/pipeline/metadata_1.jsonl ! fakesink",
            video_output_paths={},
            live_stream_urls={},
            metadata_file_paths=metadata_files,
            streams_per_pipeline={},
        )
        mock_pipeline_manager_cls.return_value = mock_pipeline_manager_instance

        mock_metadata_manager_instance = MagicMock()
        mock_metadata_manager_cls.return_value = mock_metadata_manager_instance

        manager = TestsManager()
        internal_spec = create_internal_performance_test_spec(
            pipeline_specs=[
                create_internal_performance_spec(pipeline_id=pipeline_id),
            ],
            execution_config=create_internal_execution_config(
                metadata_mode=InternalMetadataMode.FILE,
            ),
        )
        job_id = "test-job-meta-urls"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job

        with (
            patch.object(
                Dlsps2PipelineRunner,
                "run",
                return_value=PipelineResult(
                    total_fps=100.0, per_stream_fps=100.0, num_streams=1, exit_code=0
                ),
            ),
            patch(
                "managers.tests_manager.collect_video_outputs_from_dirs",
                return_value={},
            ),
        ):
            manager._execute_performance_test(job_id, internal_spec)

        updated = _stored_job(manager, job_id)
        assert isinstance(updated, InternalPerformanceJobStatus)
        self.assertIsNotNone(updated.metadata_stream_urls)
        assert updated.metadata_stream_urls is not None
        self.assertIn(pipeline_id, updated.metadata_stream_urls)
        expected_urls = [
            f"/jobs/tests/performance/{job_id}/metadata/{pipeline_id}/0/stream",
            f"/jobs/tests/performance/{job_id}/metadata/{pipeline_id}/1/stream",
        ]
        self.assertEqual(updated.metadata_stream_urls[pipeline_id], expected_urls)

    @patch("managers.tests_manager.MetadataManager")
    @patch("managers.tests_manager.PipelineManager")
    def test_execute_performance_test_stops_tailing_on_completion(
        self, mock_pipeline_manager_cls, mock_metadata_manager_cls
    ):
        mock_pipeline_manager_instance = MagicMock()
        mock_pipeline_manager_instance.build_pipeline_command.return_value = PipelineCommand(
            command="fakesrc ! gvametaconvert add-empty-results=true ! gvametapublish ! fakesink",
            video_output_paths={},
            live_stream_urls={},
            metadata_file_paths={},
            streams_per_pipeline={},
        )
        mock_pipeline_manager_cls.return_value = mock_pipeline_manager_instance

        mock_metadata_manager_instance = MagicMock()
        mock_metadata_manager_cls.return_value = mock_metadata_manager_instance

        manager = TestsManager()
        internal_spec = create_internal_performance_test_spec()
        job_id = "test-job-meta-stop"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job

        with (
            patch.object(
                Dlsps2PipelineRunner,
                "run",
                return_value=PipelineResult(
                    total_fps=100.0, per_stream_fps=100.0, num_streams=1, exit_code=0
                ),
            ),
            patch(
                "managers.tests_manager.collect_video_outputs_from_dirs",
                return_value={},
            ),
        ):
            manager._execute_performance_test(job_id, internal_spec)

        mock_metadata_manager_instance.stop_tailing.assert_called_once_with(job_id)

    @patch("managers.tests_manager.MetadataManager")
    @patch("managers.tests_manager.PipelineManager")
    def test_execute_performance_test_stops_tailing_on_exception(
        self, mock_pipeline_manager_cls, mock_metadata_manager_cls
    ):
        mock_pipeline_manager_instance = MagicMock()
        mock_pipeline_manager_instance.build_pipeline_command.side_effect = (
            RuntimeError("pipeline build failed")
        )
        mock_pipeline_manager_cls.return_value = mock_pipeline_manager_instance

        mock_metadata_manager_instance = MagicMock()
        mock_metadata_manager_cls.return_value = mock_metadata_manager_instance

        manager = TestsManager()
        internal_spec = create_internal_performance_test_spec()
        job_id = "test-job-meta-exception"
        job = InternalPerformanceJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        manager.jobs[job_id] = job

        manager._execute_performance_test(job_id, internal_spec)

        mock_metadata_manager_instance.stop_tailing.assert_called_once_with(job_id)
        updated = _stored_job(manager, job_id)
        self.assertEqual(updated.state, InternalTestJobState.FAILED)


class TestDlsps2Backend(_TempDbTestCase):
    """Every performance and density test runs on DLSPS 2.0, one instance per stream."""

    def setUp(self):
        super().setUp()
        TestsManager._instance = None
        PipelineManager._instance = None

    def tearDown(self):
        TestsManager._instance = None
        PipelineManager._instance = None

    def _performance_job(self, manager, enable_latency_metrics=False):
        execution_config = create_internal_execution_config()
        execution_config.enable_latency_metrics = enable_latency_metrics
        internal_spec = create_internal_performance_test_spec(
            pipeline_specs=[create_internal_performance_spec(streams=2)],
            execution_config=execution_config,
        )
        job_id = "test-job-dlsps2"
        manager.jobs[job_id] = InternalPerformanceJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )
        return job_id, internal_spec

    @patch("managers.tests_manager.collect_video_outputs_from_dirs", return_value={})
    @patch("managers.tests_manager.PipelineManager")
    def test_multi_stream_performance_runs_per_stream_instances(
        self, mock_pipeline_manager_cls, _mock_collect
    ):
        stream_commands = {"s0": "fakesrc ! fakesink", "s1": "fakesrc ! fakesink"}
        mock_pipeline_manager_cls.return_value.build_pipeline_command.return_value = (
            PipelineCommand(
                command="fakesrc ! fakesink fakesrc ! fakesink",
                stream_commands=stream_commands,
            )
        )
        manager = TestsManager()
        job_id, internal_spec = self._performance_job(manager)

        with patch.object(
            Dlsps2PipelineRunner,
            "run",
            return_value=PipelineResult(
                total_fps=50.0,
                per_stream_fps=25.0,
                num_streams=2,
                stream_fps={"s0": 30.0, "s1": 20.0},
            ),
        ) as mock_dlsps2_run:
            manager._execute_performance_test(job_id, internal_spec)

        self.assertEqual(
            mock_dlsps2_run.call_args.kwargs["stream_commands"], stream_commands
        )
        self.assertEqual(mock_dlsps2_run.call_args.kwargs["total_streams"], 2)
        updated = _stored_job(manager, job_id)
        self.assertEqual(updated.state, InternalTestJobState.COMPLETED)
        self.assertEqual(updated.per_stream_fps, 25.0)
        self.assertEqual(updated.min_stream_fps, 20.0)
        self.assertEqual(updated.details, ["Pipeline completed successfully"])

    @patch("managers.tests_manager.dlsps2_latency_configured", return_value=False)
    @patch("managers.tests_manager.collect_video_outputs_from_dirs", return_value={})
    @patch("managers.tests_manager.PipelineManager")
    @patch("managers.tests_manager.Dlsps2PipelineRunner")
    def test_latency_metrics_without_tracer_run_without_latency(
        self, mock_runner_cls, mock_pipeline_manager_cls, _mock_collect, _mock_cfg
    ):
        mock_pipeline_manager_cls.return_value.build_pipeline_command.return_value = (
            PipelineCommand(command="fakesrc ! fakesink")
        )
        mock_runner_cls.return_value.run.return_value = PipelineResult(
            total_fps=10.0, num_streams=1
        )
        manager = TestsManager()
        job_id, internal_spec = self._performance_job(
            manager, enable_latency_metrics=True
        )

        with self.assertLogs("tests_manager", level="WARNING") as cm:
            manager._execute_performance_test(job_id, internal_spec)

        self.assertFalse(mock_runner_cls.call_args.kwargs["enable_latency_metrics"])
        self.assertTrue(any("latency" in m for m in cm.output))
        updated = _stored_job(manager, job_id)
        self.assertEqual(updated.state, InternalTestJobState.COMPLETED)
        self.assertEqual(
            updated.details,
            ["Pipeline completed successfully", LATENCY_NOT_COLLECTED_DETAIL],
        )

    @patch("managers.tests_manager.dlsps2_latency_configured", return_value=True)
    @patch("managers.tests_manager.collect_video_outputs_from_dirs", return_value={})
    @patch("managers.tests_manager.PipelineManager")
    @patch("managers.tests_manager.Dlsps2PipelineRunner")
    def test_latency_metrics_with_tracer_are_collected(
        self, mock_runner_cls, mock_pipeline_manager_cls, _mock_collect, _mock_cfg
    ):
        mock_pipeline_manager_cls.return_value.build_pipeline_command.return_value = (
            PipelineCommand(command="fakesrc ! fakesink")
        )
        mock_runner_cls.return_value.run.return_value = PipelineResult(
            total_fps=10.0, num_streams=1
        )
        manager = TestsManager()
        job_id, internal_spec = self._performance_job(
            manager, enable_latency_metrics=True
        )

        manager._execute_performance_test(job_id, internal_spec)

        self.assertTrue(mock_runner_cls.call_args.kwargs["enable_latency_metrics"])
        self.assertIn(
            "allowed_stream_ids", mock_runner_cls.return_value.run.call_args.kwargs
        )
        self.assertEqual(
            _stored_job(manager, job_id).details, ["Pipeline completed successfully"]
        )

    @patch("managers.tests_manager.dlsps2_latency_configured")
    @patch("managers.tests_manager.Benchmark")
    @patch("managers.tests_manager.PipelineManager")
    def test_density_latency_follows_the_server_setup(
        self, _mock_pipeline_manager_cls, mock_benchmark_cls, mock_configured
    ):
        for configured in (False, True):
            with self.subTest(configured=configured):
                mock_configured.return_value = configured
                kwargs, details = self._run_density_with_latency(mock_benchmark_cls)
                self.assertEqual(kwargs["enable_latency_metrics"], configured)
                self.assertNotIn("use_dlsps2", kwargs)
                self.assertEqual(
                    LATENCY_NOT_COLLECTED_DETAIL in details, not configured
                )

    def _run_density_with_latency(self, mock_benchmark_cls) -> tuple[dict, list]:
        mock_benchmark_cls.return_value.runner.is_cancelled.return_value = False
        mock_benchmark_cls.return_value.run.return_value = MagicMock(
            n_streams=1,
            streams_per_pipeline=[],
            per_stream_fps=30.0,
            min_stream_fps=30.0,
            video_output_paths={},
            latency_tracer_metrics=None,
        )
        manager = TestsManager()
        internal_spec = create_internal_density_test_spec()
        internal_spec.execution_config.enable_latency_metrics = True
        job_id = "test-density-dlsps2-latency"
        manager.jobs[job_id] = InternalDensityJobStatus(
            id=job_id,
            request=internal_spec.original_request,
            start_time=int(time.time() * 1000),
            state=InternalTestJobState.RUNNING,
        )

        with (
            patch(
                "managers.tests_manager.collect_video_outputs_from_dirs",
                return_value={},
            ),
            self.assertNoLogs("tests_manager", level="ERROR"),
        ):
            manager._execute_density_test(job_id, internal_spec)

        return mock_benchmark_cls.call_args.kwargs, _stored_job(manager, job_id).details


class TestJobPersistence(_TempDbTestCase):
    def setUp(self):
        super().setUp()
        self._reset_singletons()
        self.addCleanup(self._reset_singletons)

        pipeline_manager_patch = patch("managers.tests_manager.PipelineManager")
        pipeline_manager_cls = pipeline_manager_patch.start()
        self.addCleanup(pipeline_manager_patch.stop)
        pipeline_manager_cls.return_value.build_pipeline_command.return_value = (
            PipelineCommand(
                command="fakesrc ! fakesink",
                video_output_paths={},
                live_stream_urls={},
                metadata_file_paths={},
                streams_per_pipeline={},
            )
        )

        outputs_patch = patch(
            "managers.tests_manager.collect_video_outputs_from_dirs",
            return_value={},
        )
        outputs_patch.start()
        self.addCleanup(outputs_patch.stop)

    @staticmethod
    def _reset_singletons():
        TestsManager._instance = None
        PipelineManager._instance = None
        ExecutionCoordinator._instance = None

    def _restart(self) -> TestsManager:
        self._reset_singletons()
        return TestsManager()

    def _run_performance(self, manager: TestsManager, **kwargs) -> dict:
        with patch.object(
            Dlsps2PipelineRunner,
            "run",
            return_value=PipelineResult(
                total_fps=100.0, per_stream_fps=100.0, num_streams=1, exit_code=0
            ),
        ):
            return manager.test_performance_sync(
                create_internal_performance_test_spec(), **kwargs
            )

    def _start_performance(self, manager: TestsManager, start_ms: int) -> str:
        with (
            patch.object(manager, "_execute_performance_test"),
            patch("managers.tests_manager.time.time", return_value=start_ms / 1000),
        ):
            job_id = manager.test_performance(create_internal_performance_test_spec())
        ExecutionCoordinator._instance = None
        return job_id

    def _store_finished(
        self,
        job_id: str,
        start_ms: int,
        state: InternalTestJobState = InternalTestJobState.COMPLETED,
    ) -> None:
        job = InternalPerformanceJobStatus(
            id=job_id, request={}, state=state, start_time=start_ms
        )
        JobStore().save(
            JobType.PERFORMANCE,
            job_id,
            state.value,
            start_ms,
            start_ms + 1,
            cast(dict, encode(job)),
        )

    def test_finished_performance_job_read_from_db_after_restart(self):
        manager = TestsManager()
        job_id = self._run_performance(manager)["job_id"]
        before = manager.get_job_status(job_id)

        restarted = self._restart()

        after = restarted.get_job_status(job_id)
        self.assertEqual(after, before)
        assert isinstance(after, InternalPerformanceJobStatus)
        self.assertEqual(after.state, InternalTestJobState.COMPLETED)
        self.assertEqual(after.total_fps, 100.0)
        summary = restarted.get_job_summary(job_id)
        self.assertEqual(
            summary,
            InternalPerformanceJobSummary(id=job_id, request=after.request),
        )

    def test_running_job_served_from_memory(self):
        manager = TestsManager()
        job_id = self._start_performance(manager, 1000)

        self.assertIs(manager.get_job_status(job_id), manager.jobs[job_id])
        stored = JobStore().get(JobType.PERFORMANCE, job_id)
        assert stored is not None
        self.assertEqual(stored["state"], "RUNNING")

    def test_finished_job_removed_from_memory(self):
        manager = TestsManager()

        result = self._run_performance(manager)

        self.assertEqual(result["state"], InternalTestJobState.COMPLETED)
        self.assertEqual(result["total_fps"], 100.0)
        self.assertNotIn(result["job_id"], manager.jobs)
        self.assertNotIn(result["job_id"], manager.runners)

    def test_job_kept_in_memory_when_final_save_fails(self):
        manager = TestsManager()
        save = manager._job_store.save

        def fail_terminal_save(job_type, job_id, state, *args):
            if state != "RUNNING":
                raise OSError("disk full")
            save(job_type, job_id, state, *args)

        with (
            patch.object(manager._job_store, "save", side_effect=fail_terminal_save),
            self.assertLogs("TestsManager", level="ERROR"),
        ):
            result = self._run_performance(manager)

        self.assertEqual(result["state"], InternalTestJobState.COMPLETED)
        self.assertIn(result["job_id"], manager.jobs)

    def test_job_stored_as_failed_when_thread_does_not_start(self):
        manager = TestsManager()

        with (
            patch("managers.tests_manager.threading.Thread") as thread_cls,
            self.assertRaises(RuntimeError),
        ):
            thread_cls.return_value.start.side_effect = RuntimeError("no threads")
            manager.test_performance(
                create_internal_performance_test_spec(), job_id="never-started"
            )

        self.assertEqual(manager.jobs, {})
        stored = _stored_job(manager, "never-started")
        self.assertEqual(stored.state, InternalTestJobState.FAILED)

    def test_unstarted_job_kept_in_memory_when_failed_save_fails(self):
        manager = TestsManager()
        save = manager._job_store.save

        def fail_terminal_save(job_type, job_id, state, *args):
            if state != "RUNNING":
                raise OSError("disk full")
            save(job_type, job_id, state, *args)

        with (
            patch.object(manager._job_store, "save", side_effect=fail_terminal_save),
            patch("managers.tests_manager.threading.Thread") as thread_cls,
            self.assertLogs("TestsManager", level="ERROR"),
            self.assertRaises(RuntimeError),
        ):
            thread_cls.return_value.start.side_effect = RuntimeError("no threads")
            manager.test_performance(
                create_internal_performance_test_spec(), job_id="never-started"
            )

        job = manager.get_job_status("never-started")
        assert job is not None
        self.assertEqual(job.state, InternalTestJobState.FAILED)
        self.assertIn("never-started", manager.jobs)

    def test_undecodable_stored_job_is_skipped(self):
        self._store_finished("good", 1)
        JobStore().save(
            JobType.PERFORMANCE,
            "bad",
            "COMPLETED",
            2,
            3,
            {"id": "bad", "state": "REMOVED", "start_time": 2, "request": {}},
        )
        manager = TestsManager()

        with self.assertLogs("job_store", level="ERROR"):
            jobs = manager.get_job_statuses_by_type(InternalPerformanceJobStatus)
            job = manager.get_job_status("bad")

        self.assertEqual([j.id for j in jobs], ["good"])
        self.assertIsNone(job)

    def test_metrics_json_text_persisted(self):
        manager = TestsManager()

        with patch("managers.tests_manager._MetricsSSECollector") as collector_cls:
            collector_cls.return_value.snapshot.return_value = ['{"cpu": 1}']
            result = self._run_performance(manager, collect_metrics=True)

        self.assertEqual(result["metrics"], '[{"cpu": 1}]')
        self.assertEqual(manager._metrics_json_text, {})
        restarted = self._restart()
        self.assertEqual(
            restarted._get_metrics_json_text_for_job(result["job_id"]),
            '[{"cpu": 1}]',
        )

    def test_pipeline_events_of_running_job_persisted_throttled(self):
        manager = TestsManager()
        job_id = self._start_performance(manager, 1000)
        event = PipelineEvent(timestamp_ms=1, source="vlm", text="hello")

        with patch("job_store.JOB_FLUSH_INTERVAL_S", 0.0):
            manager._record_pipeline_event(job_id, event)

        stored = JobStore().get(JobType.PERFORMANCE, job_id)
        assert stored is not None
        self.assertEqual([e["text"] for e in stored["events"]], ["hello"])

    def test_page_running_first_then_db(self):
        manager = TestsManager()
        self._store_finished("old", 1000)
        self._store_finished("new", 3000)
        running = self._start_performance(manager, 2000)

        jobs, total = manager.get_job_statuses_page(InternalPerformanceJobStatus)
        self.assertEqual([job.id for job in jobs], [running, "new", "old"])
        self.assertEqual(total, 3)

        jobs, total = manager.get_job_statuses_page(
            InternalPerformanceJobStatus, limit=2, offset=1
        )
        self.assertEqual([job.id for job in jobs], ["new", "old"])
        self.assertEqual(total, 3)
        self.assertEqual(
            [
                job.id
                for job in manager.get_job_statuses_by_type(
                    InternalPerformanceJobStatus
                )
            ],
            [running, "new", "old"],
        )
        self.assertEqual(manager.get_job_statuses_by_type(InternalDensityJobStatus), [])

    def test_page_state_filter(self):
        manager = TestsManager()
        self._store_finished("done", 1000)
        self._store_finished("broken", 2000, InternalTestJobState.FAILED)
        running = self._start_performance(manager, 3000)

        for state, expected in (
            (InternalTestJobState.RUNNING, [running]),
            (InternalTestJobState.FAILED, ["broken"]),
            (InternalTestJobState.COMPLETED, ["done"]),
        ):
            jobs, total = manager.get_job_statuses_page(
                InternalPerformanceJobStatus, state=state
            )
            self.assertEqual([job.id for job in jobs], expected)
            self.assertEqual(total, len(expected))

    @patch("managers.tests_manager.Benchmark")
    def test_density_job_persisted(self, benchmark_cls):
        benchmark = benchmark_cls.return_value
        benchmark.run.return_value = BenchmarkResult(
            n_streams=2,
            streams_per_pipeline=[InternalPipelineStreamSpec(id="p", streams=2)],
            per_stream_fps=30.0,
            video_output_paths={},
        )
        benchmark.runner.is_cancelled.return_value = False
        manager = TestsManager()

        with patch("managers.tests_manager.threading.Thread") as thread_cls:
            job_id = manager.test_density(create_internal_density_test_spec())
        stored = JobStore().get(JobType.DENSITY, job_id)
        assert stored is not None
        self.assertEqual(stored["state"], "RUNNING")

        manager._execute_density_test(*thread_cls.call_args.kwargs["args"])

        self.assertNotIn(job_id, manager.jobs)
        restarted = self._restart()
        job = _stored_job(restarted, job_id)
        assert isinstance(job, InternalDensityJobStatus)
        self.assertEqual(job.state, InternalTestJobState.COMPLETED)
        self.assertEqual(job.total_streams, 2)
        self.assertEqual(
            job.streams_per_pipeline,
            [InternalPipelineStreamSpec(id="p", streams=2)],
        )
        jobs, total = restarted.get_job_statuses_page(InternalDensityJobStatus)
        self.assertEqual(([j.id for j in jobs], total), ([job_id], 1))

    def test_stop_unknown_job_unchanged(self):
        manager = TestsManager()

        self.assertEqual(manager.stop_job("missing"), (False, "Job missing not found"))

    def test_stop_stored_job_reports_not_running(self):
        manager = TestsManager()
        self._store_finished("done", 1000)

        success, message = manager.stop_job("done")

        self.assertFalse(success)
        self.assertIn("Job done is not running", message)


if __name__ == "__main__":
    unittest.main()
