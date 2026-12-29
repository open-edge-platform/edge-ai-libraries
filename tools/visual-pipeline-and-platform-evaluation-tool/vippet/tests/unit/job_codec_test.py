# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the JSON codec of job status dataclasses."""

import io
import json
import unittest
from dataclasses import dataclass
from datetime import datetime, timezone

from graph import Graph
from internal_types import (
    InternalAudioJobState,
    InternalAudioPipelineJob,
    InternalAudioPipelineOperation,
    InternalBenchmarkJobStatus,
    InternalDensityJobStatus,
    InternalLatencyMetrics,
    InternalModelDownloadJobState,
    InternalModelDownloadJobStatus,
    InternalModelSource,
    InternalOptimizationJobState,
    InternalOptimizationJobStatus,
    InternalOptimizationType,
    InternalPerformanceJobStatus,
    InternalPipelineEvent,
    InternalPipelineRequestOptimize,
    InternalPipelineStreamSpec,
    InternalPipelineValidation,
    InternalTestJobState,
    InternalValidationJob,
    InternalValidationJobState,
)
from job_codec import decode, encode


def _graph(sink: str = "fakesink", cpu_pinning: list[int] | None = None) -> Graph:
    return Graph.from_dict(
        {
            "nodes": [
                {"id": "0", "type": "videotestsrc", "data": {}},
                {"id": "1", "type": sink, "data": {"sync": "false"}},
            ],
            "edges": [{"id": "0", "source": "0", "target": "1"}],
            "cpu_pinning": cpu_pinning or [],
        }
    )


def _latency(avg: float) -> InternalLatencyMetrics:
    return InternalLatencyMetrics(
        interval_ms=1000.0, avg_ms=avg, min_ms=1.5, max_ms=99.0, latency_ms=33.3
    )


def _performance() -> InternalPerformanceJobStatus:
    return InternalPerformanceJobStatus(
        id="perf-1",
        request={"pipeline_performance_specs": [{"streams": 2}], "nested": {"a": 1}},
        state=InternalTestJobState.COMPLETED,
        start_time=1_000,
        end_time=2_000,
        details=["done"],
        total_fps=60.0,
        per_stream_fps=30.0,
        min_stream_fps=29.5,
        total_streams=2,
        streams_per_pipeline=[
            InternalPipelineStreamSpec(
                id="/pipelines/p/variants/cpu", streams=2, streams_ids=["a__b", "c__d"]
            )
        ],
        video_output_paths={"p": ["/videos/output/a.mp4"]},
        live_stream_urls={"p": "rtsp://mediamtx:8554/p"},
        metadata_stream_urls={"p": ["/metadata/p.jsonl"]},
        latency_tracer_metrics={"a__b": _latency(10.0), "c__d": _latency(12.5)},
        events=[
            InternalPipelineEvent(timestamp_ms=1_500, source="vlm", text="a car"),
            InternalPipelineEvent(
                timestamp_ms=1_600,
                source="proximity",
                text="close",
                element="sscape_proximity",
                pts_seconds=1.25,
                prompt="what?",
            ),
        ],
    )


def _density() -> InternalDensityJobStatus:
    return InternalDensityJobStatus(
        id="density-1",
        request={"fps_floor": 30},
        state=InternalTestJobState.RUNNING,
        start_time=5_000,
        streams_per_pipeline=[InternalPipelineStreamSpec(id="p", streams=4)],
        latency_tracer_metrics={},
    )


def _benchmark() -> InternalBenchmarkJobStatus:
    return InternalBenchmarkJobStatus(
        id="bench-1",
        suite_slug="suite",
        suite_run_id=7,
        state=InternalTestJobState.FAILED,
        start_time=1,
        end_time=2,
        details=["boom"],
        total_test_cases=5,
        completed_test_cases=3,
        current_test_case_run_id=11,
        current_performance_job_id="perf-9",
    )


def _optimization() -> InternalOptimizationJobStatus:
    return InternalOptimizationJobStatus(
        id="opt-1",
        original_pipeline_graph=_graph(),
        original_pipeline_graph_simple=_graph("autovideosink"),
        original_pipeline_description="videotestsrc ! fakesink",
        request=InternalPipelineRequestOptimize(
            type=InternalOptimizationType.OPTIMIZE, parameters={"search_duration": 300}
        ),
        state=InternalOptimizationJobState.COMPLETED,
        start_time=10,
        type=InternalOptimizationType.OPTIMIZE,
        end_time=20,
        optimized_pipeline_graph=_graph("fakesink", cpu_pinning=[0, 1]),
        optimized_pipeline_graph_simple=_graph("fakesink"),
        optimized_pipeline_description="videotestsrc ! queue ! fakesink",
        total_fps=120.0,
    )


def _validation() -> InternalValidationJob:
    return InternalValidationJob(
        id="val-1",
        request=InternalPipelineValidation(
            pipeline_graph=_graph(), parameters={"max-runtime": 10}
        ),
        pipeline_description="videotestsrc ! fakesink",
        state=InternalValidationJobState.COMPLETED,
        start_time=3,
        end_time=4,
        is_valid=True,
    )


def _model_download() -> InternalModelDownloadJobStatus:
    return InternalModelDownloadJobStatus(
        id="md-1",
        model_name="yolo11n",
        source=InternalModelSource.ULTRALYTICS,
        state=InternalModelDownloadJobState.RUNNING,
        start_time=42,
        progress_message="50%",
        external_job_id="ext-1",
    )


def _audio() -> InternalAudioPipelineJob:
    return InternalAudioPipelineJob(
        id="audio-1",
        pipeline_id="stt",
        pipeline_name="Speech to text",
        variant_id="cpu",
        variant_name="CPU",
        device="CPU",
        operation=next(iter(InternalAudioPipelineOperation)),
        status=InternalAudioJobState.COMPLETED,
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
        modified_at=datetime(2026, 1, 1, 12, 5, 30, 123456, tzinfo=timezone.utc),
        transcript="hello",
        service_round_trip_ms=12.5,
    )


class TestJobCodecRoundTrip(unittest.TestCase):
    def _assert_round_trip(self, job: object) -> None:
        payload = json.loads(json.dumps(encode(job)))
        self.assertEqual(decode(type(job), payload), job)

    def test_performance_job(self) -> None:
        self._assert_round_trip(_performance())

    def test_density_job(self) -> None:
        self._assert_round_trip(_density())

    def test_benchmark_job(self) -> None:
        self._assert_round_trip(_benchmark())

    def test_optimization_job_with_graphs(self) -> None:
        self._assert_round_trip(_optimization())

    def test_validation_job(self) -> None:
        self._assert_round_trip(_validation())

    def test_model_download_job(self) -> None:
        self._assert_round_trip(_model_download())

    def test_audio_job_with_datetimes(self) -> None:
        self._assert_round_trip(_audio())


class TestJobCodecFormat(unittest.TestCase):
    def test_encode_uses_enum_values_iso_datetimes_and_graph_dicts(self) -> None:
        audio = encode(_audio())
        optimization = encode(_optimization())

        assert isinstance(audio, dict) and isinstance(optimization, dict)
        self.assertEqual(audio["status"], "COMPLETED")
        self.assertEqual(audio["created_at"], "2026-01-01T12:00:00+00:00")
        self.assertEqual(optimization["original_pipeline_graph"], _graph().to_dict())

    def test_decode_ignores_unknown_keys(self) -> None:
        payload = encode(_benchmark())
        assert isinstance(payload, dict)
        payload["added_in_a_later_version"] = {"x": 1}

        self.assertEqual(decode(InternalBenchmarkJobStatus, payload), _benchmark())

    def test_decode_uses_defaults_for_missing_keys(self) -> None:
        job = decode(
            InternalModelDownloadJobStatus,
            {
                "id": "md-2",
                "model_name": "m",
                "source": "omz",
                "state": "FAILED",
                "start_time": 1,
            },
        )

        self.assertEqual(job.details, [])
        self.assertIsNone(job.end_time)
        self.assertEqual(job.source, InternalModelSource.OMZ)

    def test_encode_rejects_values_it_cannot_represent(self) -> None:
        @dataclass
        class WithHandle:
            file: io.BytesIO

        with self.assertRaises(TypeError):
            encode(WithHandle(file=io.BytesIO(b"x")))


if __name__ == "__main__":
    unittest.main()
