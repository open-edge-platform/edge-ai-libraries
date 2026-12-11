# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Pipeline lifecycle: POST /pipelines, GET status/summary, DELETE."""

from .conftest import (
    INVALID_PIPELINE,
    LONG_RUNNING_PIPELINE,
    MISSING_FILE_PIPELINE,
    SHORT_PIPELINE,
    wait_for,
)

STATUS_FIELDS = {
    "id", "state", "avg_fps", "frame_fps", "frame_interval", "frame_count",
    "frame_count_time", "start_time", "first_frame_time", "stop_time",
    "elapsed_time", "message",
}

NAMED_SINK_PIPELINE = "videotestsrc ! fakesink name=sink sync=true"


def test_start_returns_instance_id(start_pipeline):
    assert start_pipeline()


def test_started_pipeline_reaches_running(start_pipeline, pipeline_status):
    instance_id = start_pipeline()
    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "RUNNING")
    assert status["state"] == "RUNNING"
    assert STATUS_FIELDS <= status.keys()
    assert status["id"] == instance_id


def test_running_pipeline_produces_frames(start_pipeline, pipeline_status):
    instance_id = start_pipeline()
    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["frame_count"] > 0)
    assert status["frame_count"] > 0
    assert status["avg_fps"] > 0


def test_summary_contains_status_and_config(client, start_pipeline):
    instance_id = start_pipeline()
    response = client.get(f"/pipelines/{instance_id}")
    assert response.status_code == 200
    body = response.json()
    assert STATUS_FIELDS <= body.keys()
    assert body["id"] == instance_id
    assert body["type"] == "GStreamer"


def test_instance_listed_in_status_list(client, start_pipeline):
    instance_id = start_pipeline()
    response = client.get("/pipelines/status")
    assert response.status_code == 200
    assert instance_id in {item["id"] for item in response.json()}


def test_delete_stops_running_pipeline(client, start_pipeline, pipeline_status):
    instance_id = start_pipeline()
    wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "RUNNING")

    response = client.delete(f"/pipelines/{instance_id}")
    assert response.status_code == 200
    assert response.json() == {"instance_id": instance_id}

    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "ABORTED")
    assert status["state"] == "ABORTED"
    assert status["stop_time"] is not None


def test_finite_pipeline_completes(start_pipeline, pipeline_status):
    instance_id = start_pipeline(SHORT_PIPELINE)
    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "COMPLETED")
    assert status["state"] == "COMPLETED"
    assert status["frame_count"] == 30


def test_delete_finished_pipeline_conflicts(client, start_pipeline, pipeline_status):
    instance_id = start_pipeline(SHORT_PIPELINE)
    wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "COMPLETED")
    assert client.delete(f"/pipelines/{instance_id}").status_code == 409


def test_invalid_pipeline_ends_in_error(start_pipeline, pipeline_status):
    instance_id = start_pipeline(INVALID_PIPELINE)
    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "ERROR")
    assert status["state"] == "ERROR"
    assert status["message"]


def test_validation_failure_reports_cause_in_message(start_pipeline, pipeline_status):
    instance_id = start_pipeline(MISSING_FILE_PIPELINE)
    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "ERROR")
    assert status["state"] == "ERROR"
    assert "validation failed" in status["message"]
    assert "Resource not found" in status["message"]
    assert status["start_time"] is None


def test_runtime_failure_without_validation_ends_in_error(start_pipeline, pipeline_status):
    instance_id = start_pipeline(MISSING_FILE_PIPELINE, validate_pipeline=False)
    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "ERROR")
    assert status["state"] == "ERROR"
    # The error text varies between runs (a generic "state change failed" can win the race) and so does the element index.
    assert "(element: filesrc" in status["message"]
    assert status["stop_time"] is not None
    assert status["frame_count"] == 0


def test_parse_failure_without_validation_ends_in_error(start_pipeline, pipeline_status):
    instance_id = start_pipeline("videotestsrc ! fakesink bogus=1", validate_pipeline=False)
    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "ERROR")
    assert status["state"] == "ERROR"
    assert 'no property "bogus"' in status["message"]


def test_warmup_frames_option_accepted(start_pipeline, pipeline_status):
    instance_id = start_pipeline(LONG_RUNNING_PIPELINE, warmup_frames=5)
    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "RUNNING")
    assert status["state"] == "RUNNING"


def test_delete_already_deleted_pipeline_conflicts(client, start_pipeline, pipeline_status):
    instance_id = start_pipeline()
    wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "RUNNING")
    assert client.delete(f"/pipelines/{instance_id}").status_code == 200
    wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "ABORTED")

    assert client.delete(f"/pipelines/{instance_id}").status_code == 409


def test_cpu_cores_valid_core_accepted(client, start_pipeline, pipeline_status):
    instance_id = start_pipeline(LONG_RUNNING_PIPELINE, cpu_cores=[0])
    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "RUNNING")
    assert status["state"] == "RUNNING"
    assert client.get(f"/pipelines/{instance_id}").json()["cpu_cores"] == [0]


def test_cpu_cores_unavailable_core_rejected(client):
    response = client.post("/pipelines", json={"pipeline": LONG_RUNNING_PIPELINE, "cpu_cores": [400]})
    assert response.status_code == 422


def test_restart_config_accepted(start_pipeline, pipeline_status):
    restart_config = {"enabled": True, "max_attempts": 2, "backoff_seconds": 1}
    instance_id = start_pipeline(LONG_RUNNING_PIPELINE, restart_config=restart_config)
    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "RUNNING")
    assert status["state"] == "RUNNING"


def test_fps_element_valid_name_counts_frames(start_pipeline, pipeline_status):
    instance_id = start_pipeline(NAMED_SINK_PIPELINE, fps_element="sink")
    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["frame_count"] > 0)
    assert status["state"] == "RUNNING"
    assert status["frame_count"] > 0


def test_fps_element_unknown_name_ends_in_error(start_pipeline, pipeline_status):
    instance_id = start_pipeline(NAMED_SINK_PIPELINE, fps_element="no_such_element")
    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "ERROR")
    assert status["state"] == "ERROR"
    assert status["message"]


def test_empty_pipeline_rejected(client):
    assert client.post("/pipelines", json={"pipeline": "  "}).status_code == 400


def test_missing_pipeline_field_rejected(client):
    assert client.post("/pipelines", json={}).status_code == 422


def test_unknown_instance_returns_404(client, unknown_id):
    assert client.get(f"/pipelines/{unknown_id}").status_code == 404
    assert client.get(f"/pipelines/{unknown_id}/status").status_code == 404
    assert client.delete(f"/pipelines/{unknown_id}").status_code == 404


def test_malformed_instance_id_rejected(client):
    assert client.get("/pipelines/not-a-uuid/status").status_code == 422
