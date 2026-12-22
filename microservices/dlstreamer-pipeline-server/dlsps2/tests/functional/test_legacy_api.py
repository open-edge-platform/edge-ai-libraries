# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Legacy named-pipeline API: GET /pipelines and POST /pipelines/{name}/{version}.

Needs tests/functional/config/config.json as the server's config.json (docker/docker-compose.test.yml mounts it).
It holds the pallet_defect_detection pipeline of configs/default/config.json, limited to about 300 frames.
"""

import os

import pytest

from .conftest import wait_for

NAME = "user_defined_pipelines"
VERSION = "pallet_defect_detection"
RESOURCES = "/home/pipeline-server/resources"
VIDEO_URI = f"file://{RESOURCES}/videos/warehouse.avi"
VIDEO_FRAMES = 2916
MODEL = f"{RESOURCES}/models/geti/pallet_defect_detection/deployment/Detection/model/model.xml"
MAX_FRAMES = 300
REQUEST = {
    "source": {"uri": VIDEO_URI, "type": "uri"},
    "parameters": {"detection-properties": {"model": MODEL, "device": "CPU"}},
}


@pytest.fixture(scope="module", autouse=True)
def named_pipeline_loaded(client):
    if not any(p["version"] == VERSION for p in client.get("/pipelines").json()):
        message = f"{VERSION} is not in the server's config.json; start it with docker/docker-compose.test.yml"
        # CI sets DLSPS_LEGACY_REQUIRED so a missing config fails the run instead of skipping.
        if os.environ.get("DLSPS_LEGACY_REQUIRED"):
            pytest.fail(message)
        pytest.skip(message)


@pytest.fixture
def start_named(client):
    """POST /pipelines/{name}/{version}; returns the response and stops started instances on teardown."""
    started = []

    def _start(body, version=VERSION):
        response = client.post(f"/pipelines/{NAME}/{version}", json=body)
        if response.status_code == 200:
            started.append(response.json()["instance_id"])
        return response

    yield _start

    for instance_id in started:
        client.delete(f"/pipelines/{instance_id}")


def test_catalog_lists_named_pipeline(client):
    entry = next(p for p in client.get("/pipelines").json() if p["version"] == VERSION)
    assert entry["name"] == NAME
    assert entry["type"] == "GStreamer"
    assert "detection-properties" in entry["parameters"]["properties"]


def test_named_detection_pipeline_completes(client, start_named, pipeline_status):
    response = start_named(REQUEST)
    assert response.status_code == 200, response.text
    instance_id = response.json()["instance_id"]

    status = wait_for(lambda: pipeline_status(instance_id),
                      lambda s: s["state"] in ("COMPLETED", "ERROR", "ABORTED"), timeout=120)
    assert status["state"] == "COMPLETED", status["message"]
    assert MAX_FRAMES <= status["frame_count"] < VIDEO_FRAMES

    summary = client.get(f"/pipelines/{instance_id}").json()
    assert (summary["name"], summary["version"]) == (NAME, VERSION)
    assert summary["request"]["source"]["uri"] == VIDEO_URI
    launch = summary["launch_command"]
    assert f"urisourcebin uri={VIDEO_URI}" in launch
    assert f"model={MODEL}" in launch and "device=CPU" in launch
    assert "{auto_source}" not in launch


def test_unknown_named_pipeline_returns_404(start_named):
    assert start_named(REQUEST, version="no_such_pipeline").status_code == 404


def test_missing_source_rejected(start_named):
    response = start_named({"parameters": REQUEST["parameters"]})
    assert response.status_code == 400
    assert "no source" in response.json()["detail"]


@pytest.mark.parametrize("body", [
    {**REQUEST, "source": {"uri": "file:///etc/passwd", "type": "uri"}},
    {**REQUEST, "destination": {"metadata": {"type": "file", "path": "/tmp/results.jsonl"}}},
], ids=["source", "destination"])
def test_path_outside_resources_rejected(start_named, body):
    response = start_named(body)
    assert response.status_code == 400
    assert "outside allowed resources directory" in response.json()["detail"]
