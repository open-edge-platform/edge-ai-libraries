# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""POST /validate and GET /validate/status."""

from .conftest import INVALID_PIPELINE, SHORT_PIPELINE, wait_for


def _validate(client, pipeline):
    response = client.post("/validate", json={"pipeline": pipeline})
    assert response.status_code == 200, response.text
    return response.json()["validation_id"]


def _status(client, validation_id):
    response = client.get(f"/validate/status/{validation_id}")
    assert response.status_code == 200, response.text
    return response.json()


def test_valid_pipeline_is_valid(client):
    validation_id = _validate(client, SHORT_PIPELINE)
    status = wait_for(lambda: _status(client, validation_id), lambda s: s["state"] != "QUEUED")
    assert status["state"] == "VALID"
    assert status["validation_id"] == validation_id
    assert status["message"] == ""


def test_invalid_pipeline_reports_reason(client):
    validation_id = _validate(client, INVALID_PIPELINE)
    status = wait_for(lambda: _status(client, validation_id), lambda s: s["state"] != "QUEUED")
    assert status["state"] == "INVALID"
    assert status["message"]


def test_validation_listed_in_status_list(client):
    validation_id = _validate(client, SHORT_PIPELINE)
    response = client.get("/validate/status")
    assert response.status_code == 200
    assert validation_id in {item["validation_id"] for item in response.json()}


def test_empty_pipeline_rejected(client):
    assert client.post("/validate", json={"pipeline": ""}).status_code == 400


def test_unknown_validation_returns_404(client, unknown_id):
    assert client.get(f"/validate/status/{unknown_id}").status_code == 404


def test_malformed_validation_id_rejected(client):
    assert client.get("/validate/status/not-a-uuid").status_code == 422
