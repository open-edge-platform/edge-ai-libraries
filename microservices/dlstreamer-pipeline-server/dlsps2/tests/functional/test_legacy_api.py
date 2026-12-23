# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Legacy named-pipeline API: GET /pipelines and POST /pipelines/{name}/{version}.

Needs tests/functional/config/config.json as the server's config.json (docker/docker-compose.test.yml mounts it).
It holds the pallet_defect_detection pipeline of configs/default/config.json, limited to about 300 frames,
plus templated_detection (inline {{ parameters.* }} templates and schema defaults) and legacy_model_alias
(an unsupported 1.0 {models[...]} placeholder).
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
TEMPLATED = "templated_detection"
LEGACY_ALIAS = "legacy_model_alias"
TEMPLATED_REQUEST = {
    "source": {"uri": VIDEO_URI, "type": "uri"},
    "parameters": {"model": "pallet_defect_detection"},
}


def _require_versions(client, *versions):
    loaded = {p["version"] for p in client.get("/pipelines").json()}
    missing = [v for v in versions if v not in loaded]
    if missing:
        message = f"{missing} not in the server's config.json; start it with docker/docker-compose.test.yml"
        # CI sets DLSPS_LEGACY_REQUIRED so a missing config fails the run instead of skipping.
        if os.environ.get("DLSPS_LEGACY_REQUIRED"):
            pytest.fail(message)
        pytest.skip(message)


@pytest.fixture(scope="module", autouse=True)
def named_pipeline_loaded(client):
    _require_versions(client, VERSION)


@pytest.fixture
def templated_pipelines_loaded(client):
    _require_versions(client, TEMPLATED, LEGACY_ALIAS)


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


def _run_to_completion(client, start_named, pipeline_status, body):
    response = start_named(body, version=TEMPLATED)
    assert response.status_code == 200, response.text
    instance_id = response.json()["instance_id"]
    status = wait_for(lambda: pipeline_status(instance_id),
                      lambda s: s["state"] in ("COMPLETED", "ERROR", "ABORTED"), timeout=120)
    assert status["state"] == "COMPLETED", status["message"]
    return status, client.get(f"/pipelines/{instance_id}").json()["launch_command"]


@pytest.mark.usefixtures("templated_pipelines_loaded")
def test_inline_template_uses_schema_defaults(client, start_named, pipeline_status):
    status, launch = _run_to_completion(client, start_named, pipeline_status, TEMPLATED_REQUEST)

    assert 100 <= status["frame_count"] < VIDEO_FRAMES
    assert "identity eos-after=100 " in launch
    assert "video/x-raw,width=640,height=360 " in launch
    assert f"model={MODEL} " in launch
    assert "threshold=0.4" in launch
    assert "device=CPU" in launch  # default {env[DLSPS_TEST_DETECTION_DEVICE]}
    assert "batch-size" not in launch  # default reads an unset variable, so it is dropped
    assert "{{" not in launch and "{auto_source}" not in launch


@pytest.mark.usefixtures("templated_pipelines_loaded")
def test_inline_template_request_values_win(client, start_named, pipeline_status):
    parameters = {"model": "pallet_defect_detection", "max_frames": 50, "width": 320, "height": 240,
                  "threshold": 0.6}
    status, launch = _run_to_completion(client, start_named, pipeline_status,
                                        {**TEMPLATED_REQUEST, "parameters": parameters})

    assert 50 <= status["frame_count"] < 100
    assert "identity eos-after=50 " in launch
    assert "video/x-raw,width=320,height=240 " in launch
    assert "threshold=0.6" in launch and "threshold=0.4" not in launch


@pytest.mark.usefixtures("templated_pipelines_loaded")
@pytest.mark.parametrize("version, parameters, detail", [
    (TEMPLATED, {}, "model"),
    (TEMPLATED, {"model": "pallet_defect_detection", "width": "640 ! filesink location=/tmp/x"}, "inline"),
    (TEMPLATED, {"model": "pallet_defect_detection", "width": [640]}, "inline"),
    (LEGACY_ALIAS, {}, "placeholder"),
], ids=["no-value-or-default", "unsafe-string", "non-scalar", "1.0-model-alias"])
def test_unresolvable_template_rejected(start_named, version, parameters, detail):
    response = start_named({**TEMPLATED_REQUEST, "parameters": parameters}, version=version)
    assert response.status_code == 400
    assert detail in response.json()["detail"]
