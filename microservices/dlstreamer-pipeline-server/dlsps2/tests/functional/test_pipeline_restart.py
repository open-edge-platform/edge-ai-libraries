# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Automatic restart (restart_config) of a pipeline whose RTSP source cannot be reached.

Each run gets a new start_time, so the number of distinct start times is the number of runs.
"""

import time

from .conftest import wait_for

# Nothing listens on this port in the server container, so rtspsrc fails at once.
MISSING_RTSP_PIPELINE = "rtspsrc location=rtsp://127.0.0.1:8554/missing ! decodebin3 ! fakesink"
FINAL_STATES = ("COMPLETED", "ERROR", "ABORTED")


def poll_until_final(pipeline_status, instance_id, timeout=30.0):
    """Poll until a final state; return the final status and every status seen."""
    history = []

    def poll():
        status = pipeline_status(instance_id)
        history.append(status)
        return status

    final = wait_for(poll, lambda s: s["state"] in FINAL_STATES, timeout=timeout, interval=0.2)
    return final, history


def test_unreachable_rtsp_source_is_restarted_until_max_attempts(start_pipeline, pipeline_status):
    max_attempts, backoff = 2, 1
    instance_id = start_pipeline(
        MISSING_RTSP_PIPELINE,
        validate_pipeline=False,
        restart_config={"enabled": True, "max_attempts": max_attempts, "backoff_seconds": backoff},
    )
    final, history = poll_until_final(pipeline_status, instance_id)

    assert final["state"] == "ERROR"
    assert "(element: rtspsrc" in final["message"]
    assert "RESTARTING" in {s["state"] for s in history}
    start_times = sorted({s["start_time"] for s in history if s["start_time"] is not None})
    assert len(start_times) == 1 + max_attempts
    assert final["stop_time"] - start_times[0] >= max_attempts * backoff


def test_failed_validation_is_not_restarted(start_pipeline, pipeline_status):
    instance_id = start_pipeline(
        MISSING_RTSP_PIPELINE,
        restart_config={"enabled": True, "max_attempts": 2, "backoff_seconds": 1},
    )
    final, history = poll_until_final(pipeline_status, instance_id)

    assert final["state"] == "ERROR"
    assert "validation failed" in final["message"]
    assert "RESTARTING" not in {s["state"] for s in history}
    assert final["start_time"] is None


def test_stop_during_restart_backoff_aborts_without_restarting(client, start_pipeline, pipeline_status):
    backoff = 5
    instance_id = start_pipeline(
        MISSING_RTSP_PIPELINE,
        validate_pipeline=False,
        restart_config={"enabled": True, "max_attempts": 3, "backoff_seconds": backoff},
    )
    restarting = wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "RESTARTING")
    assert restarting["state"] == "RESTARTING"

    assert client.delete(f"/pipelines/{instance_id}").status_code == 200
    assert wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == "ABORTED")["state"] == "ABORTED"

    # The scheduled restart fires after the backoff and must find the instance stopped.
    time.sleep(backoff + 1)
    status = pipeline_status(instance_id)
    assert status["state"] == "ABORTED"
    assert status["start_time"] == restarting["start_time"]
