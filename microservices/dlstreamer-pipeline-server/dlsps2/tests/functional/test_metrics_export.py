# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""OpenTelemetry metrics export from a running pipeline to Metrics Manager.

Needs dlsps2 deployed with ENABLE_OPEN_TELEMETRY=true and OTEL_COLLECTOR_* pointing at
a Metrics Manager (docker/docker-compose-with-metrics.yml). Skipped when Metrics Manager
is not reachable at DLSPS_METRICS_URL.
"""

import pytest

from .conftest import LONG_RUNNING_PIPELINE, METRICS_EXPORT_INTERVAL, wait_for, wait_for_state

# Three export periods plus slack for the first export of a new pipeline.
EXPORT_TIMEOUT = 3 * METRICS_EXPORT_INTERVAL + 5
# Finished pipelines are flushed right away instead of at the next periodic export.
FLUSH_TIMEOUT = 5.0
# Ends after about two seconds, well inside one export interval.
SHORT_LIVED_PIPELINE = "videotestsrc num-buffers=60 ! fakesink sync=true"

NO_METRICS_HINT = "is ENABLE_OPEN_TELEMETRY on and OTEL_COLLECTOR_HOST pointing at Metrics Manager?"


def _latest(exported_metric, instance_id, name):
    points = exported_metric(instance_id, name)
    assert points, f"{name} was never exported for {instance_id}"
    return points[-1]["fields"]["value"]


def _wait_for_export(exported_metric, instance_id, name, timeout=EXPORT_TIMEOUT):
    points = wait_for(lambda: exported_metric(instance_id, name), bool, timeout=timeout)
    assert points, f"no {name} for {instance_id} after {timeout:.0f}s: {NO_METRICS_HINT}"
    return points


def test_running_pipeline_exports_fps_and_state(start_pipeline, pipeline_status, exported_metric):
    instance_id = start_pipeline()
    points = _wait_for_export(exported_metric, instance_id, "fps_per_pipeline")

    assert points[-1]["fields"]["value"] > 0
    assert points[-1]["tags"]["service.name"]
    assert _latest(exported_metric, instance_id, "pipeline_running") == 1.0
    assert _latest(exported_metric, instance_id, "frame_fps_per_pipeline") > 0
    assert _latest(exported_metric, instance_id, "frame_fps_window_seconds") > 0
    assert exported_metric(instance_id, "pipeline_end_timestamp_seconds") == []


def test_exported_start_time_matches_rest_status(start_pipeline, pipeline_status, exported_metric):
    instance_id = start_pipeline()
    _wait_for_export(exported_metric, instance_id, "fps_per_pipeline")

    status = pipeline_status(instance_id)
    start = _latest(exported_metric, instance_id, "pipeline_start_timestamp_seconds")
    first_frame = _latest(exported_metric, instance_id, "pipeline_first_frame_timestamp_seconds")
    assert start == pytest.approx(status["start_time"])
    assert first_frame == pytest.approx(status["first_frame_time"])
    assert start <= first_frame


def test_stopped_pipeline_exports_final_values_at_once(client, start_pipeline, pipeline_status, exported_metric):
    instance_id = start_pipeline(LONG_RUNNING_PIPELINE)
    _wait_for_export(exported_metric, instance_id, "fps_per_pipeline")

    assert client.delete(f"/pipelines/{instance_id}").status_code == 200

    ended = _wait_for_export(exported_metric, instance_id, "pipeline_end_timestamp_seconds", timeout=FLUSH_TIMEOUT)
    status = wait_for_state(pipeline_status, instance_id, "ABORTED")
    assert ended[-1]["fields"]["value"] == pytest.approx(status["stop_time"])
    assert _latest(exported_metric, instance_id, "pipeline_running") == 0.0


def test_short_lived_pipeline_is_exported_before_the_next_interval(start_pipeline, pipeline_status, exported_metric):
    instance_id = start_pipeline(SHORT_LIVED_PIPELINE)
    wait_for_state(pipeline_status, instance_id, "COMPLETED")

    _wait_for_export(exported_metric, instance_id, "pipeline_end_timestamp_seconds", timeout=FLUSH_TIMEOUT)
    assert _latest(exported_metric, instance_id, "pipeline_running") == 0.0
    assert _latest(exported_metric, instance_id, "fps_per_pipeline") > 0
    start = _latest(exported_metric, instance_id, "pipeline_start_timestamp_seconds")
    assert _latest(exported_metric, instance_id, "pipeline_end_timestamp_seconds") > start


def test_pipelines_are_exported_as_separate_series(start_pipeline, exported_metric):
    first = start_pipeline()
    second = start_pipeline()

    for instance_id in (first, second):
        _wait_for_export(exported_metric, instance_id, "fps_per_pipeline")
        assert _latest(exported_metric, instance_id, "pipeline_running") == 1.0
