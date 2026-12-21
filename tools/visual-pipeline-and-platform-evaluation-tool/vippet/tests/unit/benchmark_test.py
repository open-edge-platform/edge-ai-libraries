import json
import os
import unittest
from unittest.mock import patch, MagicMock

import api.api_schemas as schemas
from api.routes.benchmarks import run_benchmark_suite
from benchmark import (
    Benchmark,
    BenchmarkResult,
)
from dlsps2_runner import Dlsps2PipelineRunner
from graph import Graph, Node, Edge
from internal_types import (
    InternalExecutionConfig,
    InternalMetadataMode,
    InternalOutputMode,
    InternalPipelineDensitySpec,
    InternalPipelineStreamSpec,
)
from managers import benchmark_metrics as metrics
from managers.pipeline_manager import PipelineCommand
from pipeline_runner import LatencyTracerSample, PipelineResult


def create_simple_graph() -> Graph:
    """Helper to create a simple test pipeline Graph object."""
    return Graph(
        nodes=[
            Node(id="0", type="filesrc", data={"location": "/videos/test.mp4"}),
            Node(id="1", type="fakesink", data={}),
        ],
        edges=[
            Edge(id="0", source="0", target="1"),
        ],
    )


def create_internal_density_spec(
    pipeline_id: str,
    pipeline_name: str,
    stream_rate: int = 100,
    streams: int | None = None,
) -> InternalPipelineDensitySpec:
    """Helper to create InternalPipelineDensitySpec for testing."""
    return InternalPipelineDensitySpec(
        pipeline_id=pipeline_id,
        pipeline_name=pipeline_name,
        pipeline_graph=create_simple_graph(),
        stream_rate=stream_rate,
        streams=streams,
    )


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


class TestBenchmark(unittest.TestCase):
    def setUp(self):
        self.fps_floor = 30
        self.job_id = "test-job-123"
        # Use internal types with resolved pipeline information
        self.pipeline_benchmark_specs = [
            create_internal_density_spec(
                pipeline_id="/pipelines/pipeline-test1/variants/variant-1",
                pipeline_name="Test Pipeline 1",
                stream_rate=50,
            ),
            create_internal_density_spec(
                pipeline_id="/pipelines/pipeline-test2/variants/variant-2",
                pipeline_name="Test Pipeline 2",
                stream_rate=50,
            ),
        ]
        self.benchmark = Benchmark()

    @patch("benchmark.PipelineManager")
    def test_run_successful_scaling(self, mock_pipeline_manager_cls):
        # Return tuple with 4 elements: command, video_output_paths, live_stream_urls, metadata_file_paths
        mock_manager_instance = MagicMock()
        mock_manager_instance.build_pipeline_command.return_value = PipelineCommand(
            command="",
            video_output_paths={},
            live_stream_urls={},
            metadata_file_paths={},
            streams_per_pipeline={},
        )
        mock_pipeline_manager_cls.return_value = mock_manager_instance

        # Expected result uses InternalPipelineStreamSpec with variant path format
        expected_result = BenchmarkResult(
            n_streams=3,
            streams_per_pipeline=[
                InternalPipelineStreamSpec(
                    id="/pipelines/pipeline-test1/variants/variant-1",
                    streams=2,
                ),
                InternalPipelineStreamSpec(
                    id="/pipelines/pipeline-test2/variants/variant-2",
                    streams=1,
                ),
            ],
            per_stream_fps=31.0,
            video_output_paths={},
        )

        with patch.object(self.benchmark.runner, "run") as mock_runner:
            mock_runner.side_effect = [
                # First call with 1 stream
                PipelineResult(
                    total_fps=30, per_stream_fps=30, num_streams=1, exit_code=0
                ),
                # Second call with 2 streams
                PipelineResult(
                    total_fps=80, per_stream_fps=40, num_streams=2, exit_code=0
                ),
                # Third call with 4 streams
                PipelineResult(
                    total_fps=100, per_stream_fps=25, num_streams=4, exit_code=0
                ),
                # Fourth call with 3 streams
                PipelineResult(
                    total_fps=93, per_stream_fps=31, num_streams=3, exit_code=0
                ),
                # Fifth call with 3 streams
                PipelineResult(
                    total_fps=93, per_stream_fps=31, num_streams=3, exit_code=0
                ),
                # Sixth call with 4 streams
                PipelineResult(
                    total_fps=100, per_stream_fps=25, num_streams=4, exit_code=0
                ),
            ]

            result = self.benchmark.run(
                self.pipeline_benchmark_specs,
                fps_floor=self.fps_floor,
                execution_config=create_internal_execution_config(),
                job_id=self.job_id,
            )

            self.assertEqual(result, expected_result)

    def test_benchmark_completion_status_uses_completed(self):
        self.assertEqual(
            schemas.BenchmarkTestCaseRunStatus.COMPLETED.value, "completed"
        )
        self.assertNotIn(
            "passed", [status.value for status in schemas.BenchmarkTestCaseRunStatus]
        )

    def test_invalid_ratio_raises_value_error(self):
        # Set stream rates to create an invalid ratio
        self.pipeline_benchmark_specs[0].stream_rate = 60
        self.pipeline_benchmark_specs[1].stream_rate = 50

        total_ratio = sum(spec.stream_rate for spec in self.pipeline_benchmark_specs)

        with self.assertRaises(
            ValueError,
            msg=f"Pipeline stream_rate ratios must sum to 100%, got {total_ratio}%",
        ):
            self.benchmark.run(
                self.pipeline_benchmark_specs,
                fps_floor=self.fps_floor,
                execution_config=create_internal_execution_config(),
                job_id=self.job_id,
            )

    @patch("benchmark.PipelineManager")
    def test_zero_total_fps(self, mock_pipeline_manager_cls):
        # Return tuple with 4 elements
        mock_manager_instance = MagicMock()
        mock_manager_instance.build_pipeline_command.return_value = PipelineCommand(
            command="",
            video_output_paths={},
            live_stream_urls={},
            metadata_file_paths={},
            streams_per_pipeline={},
        )
        mock_pipeline_manager_cls.return_value = mock_manager_instance

        with patch.object(self.benchmark.runner, "run") as mock_runner:
            mock_runner.side_effect = [
                # First call with 1 stream
                PipelineResult(
                    total_fps=0, per_stream_fps=30, num_streams=1, exit_code=0
                ),
            ]
            with self.assertRaises(
                RuntimeError, msg="Pipeline returned zero or invalid FPS metrics."
            ):
                _ = self.benchmark.run(
                    self.pipeline_benchmark_specs,
                    fps_floor=self.fps_floor,
                    execution_config=create_internal_execution_config(),
                    job_id=self.job_id,
                )

    def test_calculate_streams_per_pipeline(self):
        # Use internal types with resolved pipeline information
        pipeline_benchmark_specs = [
            create_internal_density_spec(
                pipeline_id="/pipelines/pipeline-1/variants/variant-1",
                pipeline_name="Pipeline 1",
                stream_rate=50,
            ),
            create_internal_density_spec(
                pipeline_id="/pipelines/pipeline-2/variants/variant-2",
                pipeline_name="Pipeline 2",
                stream_rate=30,
            ),
            create_internal_density_spec(
                pipeline_id="/pipelines/pipeline-3/variants/variant-3",
                pipeline_name="Pipeline 3",
                stream_rate=20,
            ),
        ]

        # Test with total_streams = 10
        total_streams = 10
        expected_streams = [5, 3, 2]  # 50%, 30%, 20% of 10
        calculated_streams = self.benchmark._calculate_streams_per_pipeline(
            pipeline_benchmark_specs, total_streams
        )
        self.assertEqual(calculated_streams, expected_streams)

        # Test with total_streams = 7
        total_streams = 7
        expected_streams = [4, 2, 1]  # Rounded distribution
        calculated_streams = self.benchmark._calculate_streams_per_pipeline(
            pipeline_benchmark_specs, total_streams
        )
        self.assertEqual(calculated_streams, expected_streams)

    def test_cancel_benchmark(self):
        self.benchmark.cancel()
        self.assertTrue(self.benchmark.runner.is_cancelled())

    def test_live_stream_output_mode_raises_error(self):
        """Test that live_stream output mode raises ValueError for density tests."""
        with self.assertRaises(ValueError) as context:
            self.benchmark.run(
                self.pipeline_benchmark_specs,
                fps_floor=self.fps_floor,
                execution_config=create_internal_execution_config(
                    output_mode=InternalOutputMode.LIVE_STREAM
                ),
                job_id=self.job_id,
            )

        self.assertIn(
            "Density tests do not support output_mode='live_stream'",
            str(context.exception),
        )

    @patch("benchmark.PipelineManager")
    def test_run_with_file_output_mode(self, mock_pipeline_manager_cls):
        """Test benchmark run with file output mode."""
        mock_manager_instance = MagicMock()
        mock_manager_instance.build_pipeline_command.return_value = PipelineCommand(
            command="",
            video_output_paths={
                "/pipelines/pipeline-test1/variants/variant-1": "/output/file.mp4"
            },
            live_stream_urls={},
            metadata_file_paths={},
            streams_per_pipeline={},
        )
        mock_pipeline_manager_cls.return_value = mock_manager_instance

        with patch.object(self.benchmark.runner, "run") as mock_runner:
            mock_runner.side_effect = [
                # Run 1: 1 stream meets the floor.
                PipelineResult(
                    total_fps=30, per_stream_fps=30, num_streams=1, exit_code=0
                ),
                # Run 2: 2 streams fall below the floor, which ends the search.
                PipelineResult(
                    total_fps=40, per_stream_fps=20, num_streams=2, exit_code=0
                ),
            ]

            result = self.benchmark.run(
                self.pipeline_benchmark_specs,
                fps_floor=self.fps_floor,
                execution_config=create_internal_execution_config(
                    output_mode=InternalOutputMode.FILE,
                    max_runtime=0,
                    metadata_mode=InternalMetadataMode.DISABLED,
                ),
                job_id=self.job_id,
            )

            self.assertIsInstance(result, BenchmarkResult)

    @patch("benchmark.PipelineManager")
    def test_run_with_disabled_output_and_max_runtime(self, mock_pipeline_manager_cls):
        """Test benchmark run with disabled output and max_runtime > 0."""
        mock_manager_instance = MagicMock()
        mock_manager_instance.build_pipeline_command.return_value = PipelineCommand(
            command="",
            video_output_paths={},
            live_stream_urls={},
            metadata_file_paths={},
            streams_per_pipeline={},
        )
        mock_pipeline_manager_cls.return_value = mock_manager_instance

        with patch.object(self.benchmark.runner, "run") as mock_runner:
            mock_runner.side_effect = [
                # Run 1: 1 stream meets the floor.
                PipelineResult(
                    total_fps=30, per_stream_fps=30, num_streams=1, exit_code=0
                ),
                # Run 2: 2 streams fall below the floor, which ends the search.
                PipelineResult(
                    total_fps=40, per_stream_fps=20, num_streams=2, exit_code=0
                ),
            ]

            result = self.benchmark.run(
                self.pipeline_benchmark_specs,
                fps_floor=self.fps_floor,
                execution_config=create_internal_execution_config(
                    output_mode=InternalOutputMode.DISABLED,
                    max_runtime=60,
                    metadata_mode=InternalMetadataMode.DISABLED,
                ),
                job_id=self.job_id,
            )

            self.assertIsInstance(result, BenchmarkResult)

    @patch("benchmark.PipelineManager")
    def test_run_with_inline_graph(self, mock_pipeline_manager_cls):
        """Test benchmark run with inline graph pipeline source."""
        mock_manager_instance = MagicMock()
        mock_manager_instance.build_pipeline_command.return_value = PipelineCommand(
            command="",
            video_output_paths={},
            live_stream_urls={},
            metadata_file_paths={},
            streams_per_pipeline={},
        )
        mock_pipeline_manager_cls.return_value = mock_manager_instance

        # Create specs with inline graph format (synthetic ID)
        inline_specs = [
            create_internal_density_spec(
                pipeline_id="__graph-1234567890abcdef",
                pipeline_name="__graph-1234567890abcdef",
                stream_rate=100,
            ),
        ]

        with patch.object(self.benchmark.runner, "run") as mock_runner:
            mock_runner.side_effect = [
                # First run - above fps_floor
                PipelineResult(
                    total_fps=60, per_stream_fps=60, num_streams=1, exit_code=0
                ),
                # Second run - drops below fps_floor, which ends the search
                PipelineResult(
                    total_fps=50, per_stream_fps=25, num_streams=2, exit_code=0
                ),
            ]

            result = self.benchmark.run(
                inline_specs,
                fps_floor=self.fps_floor,
                execution_config=create_internal_execution_config(),
                job_id=self.job_id,
            )

            self.assertIsInstance(result, BenchmarkResult)
            # Check that pipeline ID starts with __graph- prefix for inline graphs
            self.assertTrue(result.streams_per_pipeline[0].id.startswith("__graph-"))

    @patch("benchmark.PipelineManager")
    def test_result_pipeline_ids_use_variant_path_format(
        self, mock_pipeline_manager_cls
    ):
        """Test that result pipeline IDs use the correct variant path format."""
        mock_manager_instance = MagicMock()
        mock_manager_instance.build_pipeline_command.return_value = PipelineCommand(
            command="",
            video_output_paths={},
            live_stream_urls={},
            metadata_file_paths={},
            streams_per_pipeline={},
        )
        mock_pipeline_manager_cls.return_value = mock_manager_instance

        with patch.object(self.benchmark.runner, "run") as mock_runner:
            mock_runner.side_effect = [
                # Single iteration that meets fps_floor then exits
                PipelineResult(
                    total_fps=60, per_stream_fps=60, num_streams=1, exit_code=0
                ),
                PipelineResult(
                    total_fps=50, per_stream_fps=25, num_streams=2, exit_code=0
                ),
                PipelineResult(
                    total_fps=60, per_stream_fps=60, num_streams=1, exit_code=0
                ),
                PipelineResult(
                    total_fps=50, per_stream_fps=25, num_streams=2, exit_code=0
                ),
            ]

            result = self.benchmark.run(
                self.pipeline_benchmark_specs,
                fps_floor=self.fps_floor,
                execution_config=create_internal_execution_config(),
                job_id=self.job_id,
            )

            # Check that all pipeline IDs use the variant path format
            for stream_spec in result.streams_per_pipeline:
                self.assertIsInstance(stream_spec, InternalPipelineStreamSpec)
                self.assertTrue(
                    stream_spec.id.startswith("/pipelines/"),
                    f"Expected pipeline ID to start with '/pipelines/', got: {stream_spec.id}",
                )
                self.assertIn(
                    "/variants/",
                    stream_spec.id,
                    f"Expected pipeline ID to contain '/variants/', got: {stream_spec.id}",
                )

    @patch("benchmark.PipelineManager")
    def test_mixed_variant_and_inline_specs(self, mock_pipeline_manager_cls):
        """Test benchmark with mixed variant reference and inline graph specs."""
        mock_manager_instance = MagicMock()
        mock_manager_instance.build_pipeline_command.return_value = PipelineCommand(
            command="",
            video_output_paths={},
            live_stream_urls={},
            metadata_file_paths={},
            streams_per_pipeline={},
        )
        mock_pipeline_manager_cls.return_value = mock_manager_instance

        # Mix of variant reference format and inline graph format
        mixed_specs = [
            create_internal_density_spec(
                pipeline_id="/pipelines/pipeline-1/variants/variant-1",
                pipeline_name="Pipeline 1",
                stream_rate=50,
            ),
            create_internal_density_spec(
                pipeline_id="__graph-abcdef1234567890",
                pipeline_name="__graph-abcdef1234567890",
                stream_rate=50,
            ),
        ]

        with patch.object(self.benchmark.runner, "run") as mock_runner:
            mock_runner.side_effect = [
                PipelineResult(
                    total_fps=60, per_stream_fps=60, num_streams=1, exit_code=0
                ),
                PipelineResult(
                    total_fps=50, per_stream_fps=25, num_streams=2, exit_code=0
                ),
                PipelineResult(
                    total_fps=60, per_stream_fps=60, num_streams=1, exit_code=0
                ),
                PipelineResult(
                    total_fps=50, per_stream_fps=25, num_streams=2, exit_code=0
                ),
            ]

            result = self.benchmark.run(
                mixed_specs,
                fps_floor=self.fps_floor,
                execution_config=create_internal_execution_config(),
                job_id=self.job_id,
            )

            self.assertIsInstance(result, BenchmarkResult)
            self.assertEqual(len(result.streams_per_pipeline), 2)

            # First should be variant path format
            self.assertTrue(result.streams_per_pipeline[0].id.startswith("/pipelines/"))
            # Second should be inline graph format
            self.assertTrue(result.streams_per_pipeline[1].id.startswith("__graph-"))


class TestBenchmarkApiRoutes(unittest.TestCase):
    @patch("api.routes.benchmarks.BenchmarkManager")
    def test_run_benchmark_suite_returns_accepted_job_response(
        self, mock_benchmark_manager_cls
    ):
        mock_manager_instance = MagicMock()
        mock_manager_instance.start_suite.return_value = "benchmark-job-123"
        mock_benchmark_manager_cls.return_value = mock_manager_instance

        response = run_benchmark_suite("manufacturing")

        self.assertEqual(response.status_code, 202)
        self.assertEqual(
            json.loads(bytes(response.body)), {"job_id": "benchmark-job-123"}
        )
        mock_manager_instance.start_suite.assert_called_once_with("manufacturing")

    @patch("api.routes.benchmarks.BenchmarkManager")
    def test_run_benchmark_suite_returns_400_for_invalid_suite(
        self, mock_benchmark_manager_cls
    ):
        mock_manager_instance = MagicMock()
        mock_manager_instance.start_suite.side_effect = ValueError(
            "Benchmark suite with slug 'unknown' not found."
        )
        mock_benchmark_manager_cls.return_value = mock_manager_instance

        response = run_benchmark_suite("unknown")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            json.loads(bytes(response.body)),
            {"message": "Benchmark suite with slug 'unknown' not found."},
        )
        mock_manager_instance.start_suite.assert_called_once_with("unknown")


class TestBenchmarkMetrics(unittest.TestCase):
    """Tests for benchmark metric extraction from collected metrics payloads."""

    @staticmethod
    def _metric(
        name: str,
        value: float,
        labels: dict[str, str] | None = None,
    ) -> dict:
        metric: dict = {"name": name, "fields": {"value": value}}
        if labels is not None:
            metric["labels"] = labels
        return metric

    def test_extracts_usage_metrics_including_latency_average(self):
        parsed_metrics = metrics.parse_metrics_text(
            json.dumps(
                [
                    {
                        "metrics": [
                            self._metric("cpu_usage_user", 20.0),
                            self._metric("mem_used_percent", 50.0),
                            self._metric("npu_utilization", 60.0),
                            self._metric(
                                "gpu_engine_usage_usage",
                                70.0,
                                {"engine": "compute"},
                            ),
                            self._metric(
                                "gpu_engine_usage_usage",
                                30.0,
                                {"engine": "video"},
                            ),
                            self._metric(
                                "gpu_power_power_w",
                                10.0,
                                {"type": "pkg_cur_power"},
                            ),
                            self._metric("pipeline_latency_avg_ms", 14.5),
                        ]
                    },
                    {
                        "metrics": [
                            self._metric("cpu_usage_user", 22.0),
                            self._metric("mem_used_percent", 52.0),
                            self._metric("npu_utilization", 62.0),
                            self._metric(
                                "gpu_engine_usage_usage",
                                80.0,
                                {"engine": "compute"},
                            ),
                            self._metric(
                                "gpu_engine_usage_usage",
                                40.0,
                                {"engine": "video"},
                            ),
                            self._metric(
                                "gpu_power_power_w",
                                12.0,
                                {"type": "pkg_cur_power"},
                            ),
                            self._metric("pipeline_latency_avg_ms", 15.5),
                        ]
                    },
                ]
            )
        )

        self.assertEqual(metrics.cpu_usage(parsed_metrics), 21.0)
        self.assertEqual(metrics.memory_usage(parsed_metrics), 51.0)
        self.assertEqual(metrics.npu_usage(parsed_metrics), 61.0)
        self.assertEqual(metrics.gpu_usage(parsed_metrics), 75.0)
        self.assertEqual(metrics.media_usage(parsed_metrics), 35.0)
        self.assertEqual(metrics.power_usage(parsed_metrics), 11.0)
        self.assertEqual(metrics.latency_avg_ms(parsed_metrics), 15.0)

    def test_power_usage_reads_only_package_power_from_native_collector(self):
        parsed_metrics = metrics.parse_metrics_text(
            json.dumps(
                [
                    {
                        "metrics": [
                            # Pre-2026.3.0 metrics-manager name; no longer emitted.
                            self._metric("gpu_power", 99.0, {"type": "pkg_cur_power"}),
                            self._metric(
                                "gpu_power_power_w", 4.0, {"type": "gpu_cur_power"}
                            ),
                            self._metric(
                                "gpu_power_power_w", 20.0, {"type": "pkg_cur_power"}
                            ),
                        ]
                    }
                ]
            )
        )

        self.assertEqual(metrics.power_usage(parsed_metrics), 20.0)

    def test_power_usage_returns_none_without_native_power_samples(self):
        parsed_metrics = metrics.parse_metrics_text(
            json.dumps(
                [
                    {
                        "metrics": [
                            self._metric("gpu_power", 9.0, {"type": "pkg_cur_power"})
                        ]
                    }
                ]
            )
        )

        self.assertIsNone(metrics.power_usage(parsed_metrics))


class TestBenchmarkLatencyTracerMetrics(unittest.TestCase):
    """Verify that BenchmarkResult carries the best-config tracer sample."""

    def setUp(self):
        self.fps_floor = 30
        self.job_id = "test-job-latency"
        self.specs = [
            create_internal_density_spec(
                pipeline_id="/pipelines/p/variants/cpu",
                pipeline_name="p",
                stream_rate=100,
            ),
        ]

    @staticmethod
    def _sample(value: float) -> LatencyTracerSample:
        """Build a sentinel LatencyTracerSample identifiable by `value`."""
        return LatencyTracerSample(
            interval_ms=value,
            avg_ms=value,
            min_ms=value,
            max_ms=value,
            latency_ms=value,
        )

    @patch("benchmark.PipelineManager")
    def test_best_config_tracer_snapshot_is_returned_not_last_iteration(
        self, mock_pipeline_manager_cls
    ):
        """
        The tracer metrics on BenchmarkResult must come from the best
        (highest fps-passing) iteration, not from the final iteration
        that decided to stop the search by dropping below fps_floor.
        """
        mock_manager_instance = MagicMock()
        mock_manager_instance.build_pipeline_command.return_value = PipelineCommand(
            command="",
            video_output_paths={},
            live_stream_urls={},
            metadata_file_paths={},
            streams_per_pipeline={},
        )
        mock_pipeline_manager_cls.return_value = mock_manager_instance

        benchmark = Benchmark(enable_latency_metrics=True)

        # Iteration sequence produced by the search on a single pipeline
        # with fps_floor=30: n_streams=1, 2, 3, 4. Best = iter #3
        # (n_streams=3 at 31 fps).
        fps_plan = [
            (1, 60),  # iter 1: best=1
            (2, 45),  # iter 2: best=2
            (3, 31),  # iter 3: best=3  <-- tracer snapshot must come from here
            (4, 25),  # iter 4: final iteration, below floor
        ]

        run_outputs = [
            PipelineResult(
                total_fps=fps * n,
                per_stream_fps=fps,
                num_streams=n,
                exit_code=0,
            )
            for n, fps in fps_plan
        ]

        # Each iteration leaves a distinct sample on the runner. The
        # benchmark snapshots the map at iteration end (before the next
        # run resets it). Sentinel value = iteration index (1-based).
        per_iteration_samples = [
            {"stream_a": self._sample(float(idx + 1))} for idx in range(len(fps_plan))
        ]

        call_index = {"i": 0}

        def fake_run(*args, **kwargs):
            """Mimic the runner: set the tracer map, then return the result."""
            i = call_index["i"]
            benchmark.runner.latency_tracer_metrics = per_iteration_samples[i]
            call_index["i"] = i + 1
            return run_outputs[i]

        with patch.object(benchmark.runner, "run", side_effect=fake_run):
            result = benchmark.run(
                self.specs,
                fps_floor=self.fps_floor,
                execution_config=create_internal_execution_config(),
                job_id=self.job_id,
            )

        # Best config landed at iteration #3 (index 2) with n_streams=3.
        self.assertEqual(result.n_streams, 3)
        self.assertIsNotNone(result.latency_tracer_metrics)
        assert result.latency_tracer_metrics is not None
        self.assertEqual(
            result.latency_tracer_metrics["stream_a"].avg_ms,
            3.0,
            "Expected tracer sample from iteration 3 (best config), "
            "got a sample from a different iteration.",
        )

    @patch("benchmark.PipelineManager")
    def test_tracer_snapshot_is_decoupled_from_runner_map(
        self, mock_pipeline_manager_cls
    ):
        """
        After the benchmark returns, mutating the runner's tracer map
        must not affect the snapshot stored on BenchmarkResult.
        """
        mock_manager_instance = MagicMock()
        mock_manager_instance.build_pipeline_command.return_value = PipelineCommand(
            command="",
            video_output_paths={},
            live_stream_urls={},
            metadata_file_paths={},
            streams_per_pipeline={},
        )
        mock_pipeline_manager_cls.return_value = mock_manager_instance

        benchmark = Benchmark(enable_latency_metrics=True)

        # Single-pipeline plan identical to the test above.
        fps_plan = [(1, 60), (2, 45), (3, 31), (4, 25)]
        run_outputs = [
            PipelineResult(
                total_fps=fps * n,
                per_stream_fps=fps,
                num_streams=n,
                exit_code=0,
            )
            for n, fps in fps_plan
        ]
        call_index = {"i": 0}

        def fake_run(*args, **kwargs):
            i = call_index["i"]
            benchmark.runner.latency_tracer_metrics = {
                "stream_a": self._sample(float(i + 1))
            }
            call_index["i"] = i + 1
            return run_outputs[i]

        with patch.object(benchmark.runner, "run", side_effect=fake_run):
            result = benchmark.run(
                self.specs,
                fps_floor=self.fps_floor,
                execution_config=create_internal_execution_config(),
                job_id=self.job_id,
            )

        assert result.latency_tracer_metrics is not None
        # Overwrite the runner's map post-facto — the snapshot must stand.
        benchmark.runner.latency_tracer_metrics = {"stream_a": self._sample(99.0)}
        self.assertEqual(result.latency_tracer_metrics["stream_a"].avg_ms, 3.0)

    @patch("benchmark.PipelineManager")
    def test_tracer_disabled_leaves_result_metrics_none(
        self, mock_pipeline_manager_cls
    ):
        """When the tracer is off, BenchmarkResult.latency_tracer_metrics stays None."""
        mock_manager_instance = MagicMock()
        mock_manager_instance.build_pipeline_command.return_value = PipelineCommand(
            command="",
            video_output_paths={},
            live_stream_urls={},
            metadata_file_paths={},
            streams_per_pipeline={},
        )
        mock_pipeline_manager_cls.return_value = mock_manager_instance

        benchmark = Benchmark(enable_latency_metrics=False)

        with patch.object(benchmark.runner, "run") as mock_runner:
            mock_runner.side_effect = [
                PipelineResult(
                    total_fps=30, per_stream_fps=30, num_streams=1, exit_code=0
                ),
                PipelineResult(
                    total_fps=40, per_stream_fps=20, num_streams=2, exit_code=0
                ),
                PipelineResult(
                    total_fps=30, per_stream_fps=30, num_streams=1, exit_code=0
                ),
                PipelineResult(
                    total_fps=40, per_stream_fps=20, num_streams=2, exit_code=0
                ),
            ]

            result = benchmark.run(
                self.specs,
                fps_floor=self.fps_floor,
                execution_config=create_internal_execution_config(),
                job_id=self.job_id,
            )

        self.assertIsNone(result.latency_tracer_metrics)


class TestBenchmarkMixedDensity(unittest.TestCase):
    """
    Tests for the mixed-density mode added to the density flow.

    Mixed-density mode is selected automatically by the Benchmark when
    any spec has ``streams`` set. Exactly one of the two specs must be
    fixed (``streams`` set, pinned across every iteration), and the
    other one is incremented by the same search used for classic density.
    """

    def setUp(self):
        self.fps_floor = 30
        self.job_id = "test-job-mixed"
        self.benchmark = Benchmark()

    def test_is_mixed_mode_true_when_any_spec_has_streams(self):
        """Detection helper: at least one spec with `streams` → mixed mode."""
        specs = [
            create_internal_density_spec(
                pipeline_id="/pipelines/p1/variants/cpu",
                pipeline_name="p1",
                streams=4,
            ),
            create_internal_density_spec(
                pipeline_id="/pipelines/p2/variants/gpu",
                pipeline_name="p2",
            ),
        ]
        self.assertTrue(Benchmark._is_mixed_mode(specs))

    def test_is_mixed_mode_false_when_no_spec_has_streams(self):
        """Detection helper: no spec with `streams` → classic mode."""
        specs = [
            create_internal_density_spec(
                pipeline_id="/pipelines/p1/variants/cpu",
                pipeline_name="p1",
                stream_rate=50,
            ),
            create_internal_density_spec(
                pipeline_id="/pipelines/p2/variants/gpu",
                pipeline_name="p2",
                stream_rate=50,
            ),
        ]
        self.assertFalse(Benchmark._is_mixed_mode(specs))

    def test_calculate_streams_per_pipeline_mixed_mode_pins_fixed(self):
        """
        In mixed mode the fixed spec keeps its ``streams`` regardless of
        ``search_value`` and the incremented spec receives ``search_value``.
        """
        specs = [
            create_internal_density_spec(
                pipeline_id="/pipelines/p1/variants/cpu",
                pipeline_name="p1",
                streams=5,
            ),
            create_internal_density_spec(
                pipeline_id="/pipelines/p2/variants/gpu",
                pipeline_name="p2",
            ),
        ]

        # Fixed pipeline stays at 5, second one grows with search_value.
        self.assertEqual(
            self.benchmark._calculate_streams_per_pipeline(specs, 1), [5, 1]
        )
        self.assertEqual(
            self.benchmark._calculate_streams_per_pipeline(specs, 3), [5, 3]
        )
        self.assertEqual(
            self.benchmark._calculate_streams_per_pipeline(specs, 8), [5, 8]
        )

    def test_calculate_streams_per_pipeline_mixed_mode_fixed_second(self):
        """
        Order independence: the fixed spec can be the second one.
        """
        specs = [
            create_internal_density_spec(
                pipeline_id="/pipelines/p1/variants/cpu",
                pipeline_name="p1",
            ),
            create_internal_density_spec(
                pipeline_id="/pipelines/p2/variants/gpu",
                pipeline_name="p2",
                streams=7,
            ),
        ]
        self.assertEqual(
            self.benchmark._calculate_streams_per_pipeline(specs, 2), [2, 7]
        )

    def test_calculate_streams_per_pipeline_mixed_mode_ignores_stream_rate(self):
        """
        In mixed mode the ``stream_rate`` field must be ignored: even
        ratios that would be illegal in classic mode (don't sum to 100)
        must not raise.
        """
        specs = [
            create_internal_density_spec(
                pipeline_id="/pipelines/p1/variants/cpu",
                pipeline_name="p1",
                stream_rate=10,
                streams=4,
            ),
            create_internal_density_spec(
                pipeline_id="/pipelines/p2/variants/gpu",
                pipeline_name="p2",
                stream_rate=10,
            ),
        ]
        # Would raise in classic mode (sum != 100), must NOT raise here.
        self.assertEqual(
            self.benchmark._calculate_streams_per_pipeline(specs, 2), [4, 2]
        )

    @patch("benchmark.PipelineManager")
    def test_run_mixed_mode_pins_fixed_pipeline_and_finds_best(
        self, mock_pipeline_manager_cls
    ):
        """
        End-to-end mixed-density run:

        * Fixed pipeline pinned to ``streams=5`` on every iteration.
        * Search variable drives the second pipeline through the same
          search as classic density.
        * Best configuration (highest n_streams that still meets
          ``fps_floor``) must be returned.

        Iteration plan (per_stream_fps chosen so the search terminates
        with the second pipeline at 3 streams):

        | iter | sv | streams_per_pipeline | n_streams | per_stream_fps | outcome    |
        |------|----|----------------------|-----------|----------------|------------|
        |  1   |  1 | [5, 1]               |     6     |       45       | pass       |
        |  2   |  4 | [5, 4]               |     9     |       20       | fail       |
        |  3   |  2 | [5, 2]               |     7     |       35       | pass       |
        |  4   |  3 | [5, 3]               |     8     |       31       | pass → end |

        Best = iteration 4 → n_streams=8, [5, 3], per_stream_fps=31.
        """
        self.benchmark.max_streams = 16
        mock_manager_instance = MagicMock()
        mock_manager_instance.build_pipeline_command.return_value = PipelineCommand(
            command="",
            video_output_paths={},
            live_stream_urls={},
            metadata_file_paths={},
            streams_per_pipeline={},
        )
        mock_pipeline_manager_cls.return_value = mock_manager_instance

        specs = [
            create_internal_density_spec(
                pipeline_id="/pipelines/p-fixed/variants/cpu",
                pipeline_name="fixed",
                streams=5,
            ),
            create_internal_density_spec(
                pipeline_id="/pipelines/p-grow/variants/gpu",
                pipeline_name="grow",
            ),
        ]

        # (n_streams, per_stream_fps) for each iteration.
        plan = [(6, 45), (9, 20), (7, 35), (8, 31)]

        with patch.object(self.benchmark.runner, "run") as mock_runner:
            mock_runner.side_effect = [
                PipelineResult(
                    total_fps=fps * n,
                    per_stream_fps=fps,
                    num_streams=n,
                    exit_code=0,
                )
                for n, fps in plan
            ]

            result = self.benchmark.run(
                specs,
                fps_floor=self.fps_floor,
                execution_config=create_internal_execution_config(),
                job_id=self.job_id,
            )

        self.assertEqual(result.n_streams, 8)
        self.assertEqual(result.per_stream_fps, 31.0)
        self.assertEqual(len(result.streams_per_pipeline), 2)
        # Fixed pipeline stayed at 5 streams every iteration.
        self.assertEqual(result.streams_per_pipeline[0].streams, 5)
        self.assertEqual(
            result.streams_per_pipeline[0].id, "/pipelines/p-fixed/variants/cpu"
        )
        # Incremented pipeline ended at 3 in the best configuration.
        self.assertEqual(result.streams_per_pipeline[1].streams, 3)
        self.assertEqual(
            result.streams_per_pipeline[1].id, "/pipelines/p-grow/variants/gpu"
        )

    @patch("benchmark.PipelineManager")
    def test_run_mixed_mode_each_iteration_pins_fixed_pipeline(
        self, mock_pipeline_manager_cls
    ):
        """
        The fixed pipeline must be assigned exactly ``streams`` on EVERY
        iteration, not only in the final result. We inspect the specs
        passed to ``build_pipeline_command`` on every call.
        """
        mock_manager_instance = MagicMock()
        mock_manager_instance.build_pipeline_command.return_value = PipelineCommand(
            command="",
            video_output_paths={},
            live_stream_urls={},
            metadata_file_paths={},
            streams_per_pipeline={},
        )
        mock_pipeline_manager_cls.return_value = mock_manager_instance

        specs = [
            create_internal_density_spec(
                pipeline_id="/pipelines/p-fixed/variants/cpu",
                pipeline_name="fixed",
                streams=2,
            ),
            create_internal_density_spec(
                pipeline_id="/pipelines/p-grow/variants/gpu",
                pipeline_name="grow",
            ),
        ]

        # Trigger 3 iterations: pass, pass, fail-and-stop.
        plan = [(3, 40), (4, 35), (5, 10), (4, 35), (5, 10)]

        with patch.object(self.benchmark.runner, "run") as mock_runner:
            mock_runner.side_effect = [
                PipelineResult(
                    total_fps=fps * n,
                    per_stream_fps=fps,
                    num_streams=n,
                    exit_code=0,
                )
                for n, fps in plan
            ]

            self.benchmark.run(
                specs,
                fps_floor=self.fps_floor,
                execution_config=create_internal_execution_config(),
                job_id=self.job_id,
            )

        # build_pipeline_command receives the per-iteration run specs as
        # positional arg 0. The fixed pipeline (index 0) must always
        # have streams=2; the grow pipeline must vary.
        all_calls = mock_manager_instance.build_pipeline_command.call_args_list
        self.assertGreaterEqual(len(all_calls), 3)

        grow_streams_seen: list[int] = []
        for call in all_calls:
            run_specs = call[0][0]
            self.assertEqual(len(run_specs), 2)
            self.assertEqual(
                run_specs[0].streams,
                2,
                "Fixed pipeline must keep streams=2 on every iteration",
            )
            grow_streams_seen.append(run_specs[1].streams)

        # The incremented pipeline must actually change (otherwise the
        # search is broken).
        self.assertGreater(len(set(grow_streams_seen)), 1)


class TestDensitySearch(unittest.TestCase):
    def _run_search(self, specs, limit, fps_floor, fps_for_streams, on_iterations=None):
        benchmark = Benchmark()
        benchmark.max_streams = limit
        counts = []

        def fake_run(command, n_streams, **kwargs):
            counts.append(n_streams)
            fps = fps_for_streams(n_streams)
            return PipelineResult(total_fps=fps * n_streams, per_stream_fps=fps)

        with (
            patch("benchmark.PipelineManager") as manager,
            patch.object(benchmark.runner, "run", side_effect=fake_run),
        ):
            manager.return_value.build_pipeline_command.return_value = PipelineCommand(
                command=""
            )
            result = benchmark.run(
                specs,
                fps_floor=fps_floor,
                execution_config=create_internal_execution_config(),
                job_id="job-1",
                on_iterations=on_iterations,
            )
        return benchmark, result, counts

    def test_every_run_is_reported_when_it_starts_and_when_it_ends(self):
        specs = [create_internal_density_spec("pipeline", "pipeline")]
        reported = []

        self._run_search(
            specs, 16, 20, lambda n_streams: 100 / n_streams, reported.append
        )

        self.assertEqual(
            [
                [(i.streams, i.per_stream_fps, i.passed) for i in runs]
                for runs in reported
            ],
            [
                [(1, None, None)],
                [(1, 100.0, True)],
                [(1, 100.0, True), (5, None, None)],
                [(1, 100.0, True), (5, 20.0, True)],
                [(1, 100.0, True), (5, 20.0, True), (6, None, None)],
                [(1, 100.0, True), (5, 20.0, True), (6, 100 / 6, False)],
            ],
        )

    def test_estimates_capacity_after_first_stream(self):
        specs = [create_internal_density_spec("pipeline", "pipeline")]
        benchmark, result, counts = self._run_search(
            specs, 16, 20, lambda n_streams: 100 / n_streams
        )
        self.assertEqual(counts, [1, 5, 6])
        self.assertEqual(result.n_streams, 5)
        self.assertFalse(result.stream_limit_reached)
        self.assertEqual(benchmark.runner.warmup_seconds, 2)
        self.assertEqual(benchmark.runner.slow_start_warmup_seconds, 5)
        self.assertTrue(benchmark.runner.warmup_extends_run)

    def test_failed_run_reestimates_instead_of_bisecting(self):
        specs = [create_internal_density_spec("pipeline", "pipeline")]
        totals = {1: 1408, 46: 1010}
        _, result, counts = self._run_search(
            specs, 100, 30, lambda n_streams: totals.get(n_streams, 1030) / n_streams
        )
        self.assertEqual(counts, [1, 46, 33, 34, 35, 35])
        self.assertEqual(result.n_streams, 34)

    def test_narrow_miss_is_retested_once_and_can_pass(self):
        specs = [create_internal_density_spec("pipeline", "pipeline")]
        totals = {1: 1408, 46: 1010}
        noisy_totals = iter([951])

        def fps_for_streams(n_streams):
            total = totals.get(n_streams, 1030)
            if n_streams == 34:
                total = next(noisy_totals, total)
            return total / n_streams

        _, result, counts = self._run_search(specs, 100, 30, fps_for_streams)
        self.assertEqual(counts, [1, 46, 33, 34, 34, 35])
        self.assertEqual(result.n_streams, 34)

    def test_uncontended_streams_double_until_fps_drops(self):
        specs = [create_internal_density_spec("pipeline", "pipeline")]
        _, result, counts = self._run_search(
            specs, 100, 25, lambda n_streams: min(30, 1200 / n_streams)
        )
        self.assertEqual(counts, [1, 2, 4, 8, 16, 32, 64, 48, 49, 49])
        self.assertEqual(result.n_streams, 48)

    def test_large_estimate_is_bounded_by_stream_limit(self):
        specs = [create_internal_density_spec("pipeline", "pipeline")]
        _, result, counts = self._run_search(
            specs, 12, 20, lambda n_streams: 1400 / n_streams
        )
        self.assertEqual(counts, [1, 12])
        self.assertEqual(result.n_streams, 12)
        self.assertTrue(result.stream_limit_reached)

    def test_failed_first_stream_is_not_repeated(self):
        specs = [create_internal_density_spec("pipeline", "pipeline")]
        _, result, counts = self._run_search(specs, 8, 20, lambda _: 10)
        self.assertEqual(counts, [1])
        self.assertEqual(result.n_streams, 1)
        self.assertFalse(result.stream_limit_reached)

    def test_failed_endpoint_is_not_repeated(self):
        specs = [create_internal_density_spec("pipeline", "pipeline")]
        _, result, counts = self._run_search(
            specs, 8, 20, lambda n_streams: 25 if n_streams < 4 else 10
        )
        self.assertEqual(counts, [1, 2, 4, 3])
        self.assertEqual(result.n_streams, 3)

    def test_stream_limit_can_be_configured(self):
        with patch.dict("os.environ", {"VIPPET_DENSITY_MAX_STREAMS": "4"}):
            self.assertEqual(Benchmark().max_streams, 4)
        for invalid in ("0", "many"):
            with patch.dict("os.environ", {"VIPPET_DENSITY_MAX_STREAMS": invalid}):
                with self.assertRaisesRegex(ValueError, "positive integer"):
                    Benchmark()
        with patch.dict("os.environ"):
            os.environ.pop("VIPPET_DENSITY_MAX_STREAMS", None)
            self.assertEqual(Benchmark().max_streams, 100)

    def test_mixed_mode_limit_includes_fixed_streams(self):
        specs = [
            create_internal_density_spec("fixed", "fixed", streams=5),
            create_internal_density_spec("variable", "variable"),
        ]
        _, result, counts = self._run_search(specs, 8, 20, lambda _: 30)
        self.assertEqual(counts, [6, 8])
        self.assertEqual(result.n_streams, 8)
        self.assertTrue(result.stream_limit_reached)

    def test_fixed_streams_cannot_exhaust_limit(self):
        specs = [
            create_internal_density_spec("fixed", "fixed", streams=8),
            create_internal_density_spec("variable", "variable"),
        ]
        with self.assertRaisesRegex(ValueError, "leave no room"):
            self._run_search(specs, 8, 20, lambda _: 30)

    def test_monotonic_capacity_is_found_without_repeated_counts(self):
        specs = [create_internal_density_spec("pipeline", "pipeline")]
        for capacity in range(1, 13):
            with self.subTest(capacity=capacity):
                _, result, counts = self._run_search(
                    specs,
                    12,
                    20,
                    lambda n_streams: 30 if n_streams <= capacity else 10,
                )
                self.assertEqual(result.n_streams, capacity)
                self.assertEqual(len(counts), len(set(counts)))
                self.assertLessEqual(max(counts), 12)
                self.assertEqual(result.stream_limit_reached, capacity == 12)

    def test_capacity_cliff_is_found_in_few_runs(self):
        # Total FPS collapses above the capacity, so every estimate is off.
        specs = [create_internal_density_spec("pipeline", "pipeline")]
        for capacity in range(1, 101):
            with self.subTest(capacity=capacity):
                _, result, counts = self._run_search(
                    specs,
                    100,
                    20,
                    lambda n_streams: 30 if n_streams <= capacity else 10,
                )
                self.assertEqual(result.n_streams, capacity)
                self.assertLessEqual(len(counts), 14)


class TestBenchmarkMeanStream(unittest.TestCase):
    """The mean decides pass or fail; the slowest stream remains informative."""

    STREAM_COMMANDS = {"s0": "pipeline 0", "s1": "pipeline 1"}

    def setUp(self):
        self.specs = [create_internal_density_spec("/pipelines/p/variants/v", "p")]
        self.results = [
            PipelineResult(total_fps=40, per_stream_fps=40, stream_fps={"s0": 40.0}),
            PipelineResult(
                total_fps=70, per_stream_fps=35, stream_fps={"s0": 45.0, "s1": 25.0}
            ),
            PipelineResult(total_fps=60, per_stream_fps=15),
            PipelineResult(total_fps=75, per_stream_fps=25),
        ]

    def _run(self, benchmark: Benchmark) -> BenchmarkResult:
        with patch("benchmark.PipelineManager") as mock_pipeline_manager_cls:
            mock_pipeline_manager_cls.return_value.build_pipeline_command.return_value = PipelineCommand(
                command="pipeline 0 pipeline 1",
                stream_commands=self.STREAM_COMMANDS,
            )
            with patch.object(benchmark.runner, "run", side_effect=self.results) as run:
                result = benchmark.run(
                    self.specs,
                    fps_floor=30,
                    execution_config=create_internal_execution_config(),
                    job_id="job-1",
                )
        self.run_calls = run.call_args_list
        return result

    def test_mean_above_floor_passes_even_when_slowest_is_below(self):
        result = self._run(Benchmark())

        self.assertEqual(result.n_streams, 2)
        self.assertEqual(result.per_stream_fps, 35)
        self.assertEqual(result.min_stream_fps, 25.0)

    def test_estimate_uses_mean_instead_of_slowest_stream(self):
        benchmark = Benchmark()
        benchmark.max_streams = 100
        self.results = [
            PipelineResult(total_fps=60, per_stream_fps=60, stream_fps={"s0": 60}),
            PipelineResult(
                total_fps=240, per_stream_fps=120, stream_fps={"s0": 209, "s1": 31}
            ),
            PipelineResult(cancelled=True),
        ]

        self._run(benchmark)

        self.assertEqual(self.run_calls[2].args[1], 8)

    def test_dlsps2_runner_gets_latency_flag(self):
        benchmark = Benchmark(enable_latency_metrics=True)

        self.assertIsInstance(benchmark.runner, Dlsps2PipelineRunner)
        self.assertEqual(benchmark.runner.latency_tracer_metrics, {})

    def test_dlsps2_runner_receives_per_stream_commands(self):
        benchmark = Benchmark()

        self.assertIsInstance(benchmark.runner, Dlsps2PipelineRunner)
        result = self._run(benchmark)

        self.assertEqual(result.n_streams, 2)
        for call in self.run_calls:
            self.assertEqual(call.kwargs["stream_commands"], self.STREAM_COMMANDS)

    def test_without_per_stream_fps_the_mean_decides(self):
        self.results = [
            PipelineResult(total_fps=40, per_stream_fps=40),
            PipelineResult(total_fps=70, per_stream_fps=35),
            PipelineResult(total_fps=60, per_stream_fps=15),
            PipelineResult(total_fps=90, per_stream_fps=30),
        ]

        result = self._run(Benchmark())

        self.assertEqual(result.n_streams, 3)
        self.assertIsNone(result.min_stream_fps)


if __name__ == "__main__":
    unittest.main()
