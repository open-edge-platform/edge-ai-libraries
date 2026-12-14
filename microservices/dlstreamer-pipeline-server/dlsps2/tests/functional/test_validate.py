# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""POST /validate and GET /validate/status."""

import pytest

from .conftest import INVALID_PIPELINE, MISSING_FILE_PIPELINE, NEVER_PREROLLS_PIPELINE, SHORT_PIPELINE, wait_for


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


@pytest.mark.parametrize("pipeline, expected", [
    (INVALID_PIPELINE, 'no element "nonexistentelement"'),
    ("videotestsrc ! fakesink bogus=1", 'no property "bogus"'),
    ("videotestsrc ! fakesink !", "syntax error"),
    ("videotestsrc ! video/x-raw,format=NOPE ! fakesink", "could not link"),
    (MISSING_FILE_PIPELINE, "Resource not found"),
])
def test_invalid_pipeline_message_names_the_cause(client, pipeline, expected):
    validation_id = _validate(client, pipeline)
    status = wait_for(lambda: _status(client, validation_id), lambda s: s["state"] != "QUEUED")
    assert status["state"] == "INVALID"
    assert expected in status["message"]


def test_validation_that_cannot_finish_times_out(client):
    response = client.post("/validate", json={"pipeline": NEVER_PREROLLS_PIPELINE, "timeout": 2})
    assert response.status_code == 200
    validation_id = response.json()["validation_id"]

    status = wait_for(lambda: _status(client, validation_id), lambda s: s["state"] != "QUEUED")
    assert status["state"] == "INVALID"
    assert "timed out" in status["message"]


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
