# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""POST /optimize, /optimize/preprocess, GET status/result, DELETE."""

import pytest

from .conftest import SHORT_PIPELINE, wait_for

OPTIMIZE_PIPELINE = "videotestsrc ! gvafpscounter ! fakesink"
FINAL_STATES = {"COMPLETED", "CANCELLED", "ERROR"}
# Keep jobs short; the optimizer allows only one job at a time.
FAST_SETTINGS = {"search_duration": 10, "sample_duration": 2}


@pytest.fixture
def optimize_job(client):
    """Submit an optimizer job; it is cancelled on teardown so the next test is not blocked."""
    jobs = []

    def _submit(pipeline=OPTIMIZE_PIPELINE, **kwargs):
        response = client.post("/optimize", json={"pipeline": pipeline, **FAST_SETTINGS, **kwargs})
        assert response.status_code == 200, response.text
        job_id = response.json()["job_id"]
        jobs.append(job_id)
        return job_id

    yield _submit

    for job_id in jobs:
        client.delete(f"/optimize/{job_id}")
        wait_for(lambda: client.get(f"/optimize/status/{job_id}").json(), lambda s: s["final"], timeout=30)


def _status(client, job_id):
    response = client.get(f"/optimize/status/{job_id}")
    assert response.status_code == 200, response.text
    return response.json()


def test_preprocess_returns_pipeline(client):
    response = client.post("/optimize/preprocess", json={"pipeline": SHORT_PIPELINE})
    assert response.status_code == 200
    assert response.json()["processed_pipeline"].strip()


def test_preprocess_empty_pipeline_rejected(client):
    assert client.post("/optimize/preprocess", json={"pipeline": " "}).status_code == 400


def test_job_status_and_result_shape(client, optimize_job):
    job_id = optimize_job()
    status = _status(client, job_id)
    assert status["job_id"] == job_id
    assert status["mode"] == "fps"
    assert status["state"] in {"RUNNING", *FINAL_STATES}

    response = client.get(f"/optimize/result/{job_id}")
    assert response.status_code == 200
    result = response.json()
    assert result["job_id"] == job_id
    assert isinstance(result["candidates"], list)


def test_job_listed_in_status_list(client, optimize_job):
    job_id = optimize_job()
    response = client.get("/optimize/status")
    assert response.status_code == 200
    assert job_id in {item["job_id"] for item in response.json()}


def test_second_job_conflicts_while_running(client, optimize_job):
    optimize_job()
    response = client.post("/optimize", json={"pipeline": OPTIMIZE_PIPELINE, **FAST_SETTINGS})
    assert response.status_code == 409


def test_cancel_running_job(client, optimize_job):
    job_id = optimize_job()
    response = client.delete(f"/optimize/{job_id}")
    assert response.status_code == 200
    assert response.json()["job_id"] == job_id

    status = wait_for(lambda: _status(client, job_id), lambda s: s["final"])
    assert status["final"]
    assert status["state"] == "CANCELLED"


def test_cancel_finished_job_conflicts(client, optimize_job):
    job_id = optimize_job()
    client.delete(f"/optimize/{job_id}")
    wait_for(lambda: _status(client, job_id), lambda s: s["final"])
    assert client.delete(f"/optimize/{job_id}").status_code == 409


def test_empty_pipeline_rejected(client):
    assert client.post("/optimize", json={"pipeline": ""}).status_code == 400


def test_power_mode_requires_metrics_endpoint(client):
    response = client.post("/optimize", json={"pipeline": OPTIMIZE_PIPELINE, "mode": "power"})
    assert response.status_code == 422


def test_unknown_job_returns_404(client, unknown_id):
    assert client.get(f"/optimize/status/{unknown_id}").status_code == 404
    assert client.get(f"/optimize/result/{unknown_id}").status_code == 404
    assert client.delete(f"/optimize/{unknown_id}").status_code == 404


def test_malformed_job_id_rejected(client):
    assert client.get("/optimize/status/not-a-uuid").status_code == 422
