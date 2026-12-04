# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Fixtures for functional tests against a deployed dlsps2 instance.

Set DLSPS_BASE_URL (default http://localhost:8080) to point at the server.
"""

import os
import time
import uuid

import httpx
import pytest

BASE_URL = os.environ.get("DLSPS_BASE_URL", "http://localhost:8080").rstrip("/")

# Runs until stopped; sync=true paces fakesink at the stream framerate.
LONG_RUNNING_PIPELINE = "videotestsrc ! fakesink sync=true"
SHORT_PIPELINE = "videotestsrc num-buffers=30 ! fakesink"
INVALID_PIPELINE = "videotestsrc ! nonexistentelement ! fakesink"
# Parses fine but fails at runtime: only start with validate_pipeline=False to reach the runtime error.
MISSING_FILE_PIPELINE = "filesrc location=/nonexistent ! fakesink"
# Never prerolls (appsrc has no data), so validation can only end by timing out.
NEVER_PREROLLS_PIPELINE = "appsrc ! fakesink"


@pytest.fixture(scope="session")
def client():
    # trust_env=False: never route calls to the server through a proxy from the environment.
    with httpx.Client(base_url=BASE_URL, timeout=30, trust_env=False) as c:
        try:
            c.get("/openapi.json").raise_for_status()
        except httpx.HTTPError as exc:
            pytest.exit(f"dlsps2 is not reachable at {BASE_URL}: {exc}", returncode=2)
        yield c


@pytest.fixture
def unknown_id():
    return str(uuid.uuid4())


def wait_for(poll, predicate, timeout=30.0, interval=0.5):
    """Call poll() until predicate(result) is true; return the last result."""
    deadline = time.monotonic() + timeout
    result = poll()
    while not predicate(result) and time.monotonic() < deadline:
        time.sleep(interval)
        result = poll()
    return result


def wait_for_state(pipeline_status, instance_id, state, timeout=30.0):
    """Wait until the instance reaches `state`; returns the last status for the caller to assert on."""
    return wait_for(lambda: pipeline_status(instance_id), lambda s: s["state"] == state, timeout=timeout)


@pytest.fixture
def start_pipeline(client):
    """Start a pipeline via POST /pipelines; every instance is stopped on teardown."""
    started = []

    def _start(pipeline=LONG_RUNNING_PIPELINE, **kwargs):
        response = client.post("/pipelines", json={"pipeline": pipeline, **kwargs})
        assert response.status_code == 200, response.text
        instance_id = response.json()["instance_id"]
        started.append(instance_id)
        return instance_id

    yield _start

    for instance_id in started:
        client.delete(f"/pipelines/{instance_id}")


@pytest.fixture
def pipeline_status(client):
    def _status(instance_id):
        response = client.get(f"/pipelines/{instance_id}/status")
        assert response.status_code == 200, response.text
        return response.json()

    return _status
