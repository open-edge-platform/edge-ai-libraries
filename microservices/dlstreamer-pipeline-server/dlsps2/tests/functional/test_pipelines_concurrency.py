# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Several pipelines at once: failure isolation and CPU-pinned workers.

Pinning uses only cores 0 and 1, which every host running these tests is expected to have.
"""

import pytest

from .conftest import LONG_RUNNING_PIPELINE, MISSING_FILE_PIPELINE, wait_for, wait_for_state


def _frames_advance(pipeline_status, instance_id):
    """Return True once frame_count has grown beyond its value at the time of the call."""
    before = pipeline_status(instance_id)["frame_count"]
    status = wait_for(lambda: pipeline_status(instance_id), lambda s: s["frame_count"] > before)
    return status["state"] == "RUNNING" and status["frame_count"] > before


def test_failing_pipeline_does_not_affect_running_one(start_pipeline, pipeline_status):
    healthy = start_pipeline()
    assert wait_for_state(pipeline_status, healthy, "RUNNING")["state"] == "RUNNING"

    failing = start_pipeline(MISSING_FILE_PIPELINE, validate_pipeline=False)
    assert wait_for_state(pipeline_status, failing, "ERROR")["state"] == "ERROR"

    assert _frames_advance(pipeline_status, healthy)


def test_pipelines_pinned_to_different_cores_run_in_parallel(client, start_pipeline, pipeline_status):
    pinned = {
        "core0": start_pipeline(LONG_RUNNING_PIPELINE, cpu_cores=[0]),
        "core1": start_pipeline(LONG_RUNNING_PIPELINE, cpu_cores=[1]),
        "unpinned": start_pipeline(LONG_RUNNING_PIPELINE),
    }

    for instance_id in pinned.values():
        assert wait_for_state(pipeline_status, instance_id, "RUNNING")["state"] == "RUNNING"
        assert _frames_advance(pipeline_status, instance_id)

    assert client.get(f"/pipelines/{pinned['core0']}").json()["cpu_cores"] == [0]
    assert client.get(f"/pipelines/{pinned['core1']}").json()["cpu_cores"] == [1]
    assert client.get(f"/pipelines/{pinned['unpinned']}").json()["cpu_cores"] is None


@pytest.mark.parametrize("second_cores", [[0], [1]], ids=["same_core", "other_core"])
def test_stopping_one_pinned_pipeline_leaves_the_other_running(
    client, start_pipeline, pipeline_status, second_cores
):
    first = start_pipeline(LONG_RUNNING_PIPELINE, cpu_cores=[0])
    second = start_pipeline(LONG_RUNNING_PIPELINE, cpu_cores=second_cores)
    for instance_id in (first, second):
        assert wait_for_state(pipeline_status, instance_id, "RUNNING")["state"] == "RUNNING"

    assert client.delete(f"/pipelines/{first}").status_code == 200

    assert wait_for_state(pipeline_status, first, "ABORTED")["state"] == "ABORTED"
    assert _frames_advance(pipeline_status, second)


def test_pipeline_pinned_to_both_cores_runs(client, start_pipeline, pipeline_status):
    instance_id = start_pipeline(LONG_RUNNING_PIPELINE, cpu_cores=[0, 1])

    assert wait_for_state(pipeline_status, instance_id, "RUNNING")["state"] == "RUNNING"
    assert client.get(f"/pipelines/{instance_id}").json()["cpu_cores"] == [0, 1]


def test_failure_on_pinned_worker_does_not_affect_pipeline_on_other_core(start_pipeline, pipeline_status):
    healthy = start_pipeline(LONG_RUNNING_PIPELINE, cpu_cores=[0])
    assert wait_for_state(pipeline_status, healthy, "RUNNING")["state"] == "RUNNING"

    failing = start_pipeline(MISSING_FILE_PIPELINE, validate_pipeline=False, cpu_cores=[1])
    assert wait_for_state(pipeline_status, failing, "ERROR")["state"] == "ERROR"

    assert _frames_advance(pipeline_status, healthy)
