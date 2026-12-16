# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Route behavior of the /validate router with a mocked PipelineManager."""

from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import validate as validate_router

VALIDATION_ID = "a6d67224-eacc-41ec-9f36-0242c0a86003"


def _validation(state="VALID", message=None):
    validation = MagicMock()
    validation.validation_id = VALIDATION_ID
    validation.state.value = state
    validation.message = message
    return validation


@pytest.fixture
def manager(monkeypatch):
    mock = MagicMock()
    monkeypatch.setattr(validate_router, "_pipeline_manager", mock)
    return mock


@pytest.fixture
def client(manager):
    app = FastAPI()
    app.include_router(validate_router.router)
    return TestClient(app)


def test_submits_validation_with_default_timeout(client, manager):
    manager.validate.return_value = VALIDATION_ID

    response = client.post("/validate", json={"pipeline": "videotestsrc ! fakesink"})

    assert response.status_code == 200
    assert response.json() == {"validation_id": VALIDATION_ID}
    manager.validate.assert_called_once_with("videotestsrc ! fakesink", 30)


def test_submits_validation_with_custom_timeout(client, manager):
    manager.validate.return_value = VALIDATION_ID

    client.post("/validate", json={"pipeline": "videotestsrc ! fakesink", "timeout": 5})

    manager.validate.assert_called_once_with("videotestsrc ! fakesink", 5)


def test_empty_pipeline_rejected_without_validating(client, manager):
    response = client.post("/validate", json={"pipeline": " "})

    assert response.status_code == 400
    manager.validate.assert_not_called()


def test_unavailable_manager_returns_503(client, monkeypatch):
    monkeypatch.setattr(validate_router, "_pipeline_manager", None)

    assert client.post("/validate", json={"pipeline": "videotestsrc ! fakesink"}).status_code == 503


def test_list_validations_maps_missing_message_to_empty_string(client, manager):
    manager.list_validations.return_value = [_validation("VALID"), _validation("INVALID", "no element")]

    response = client.get("/validate/status")

    assert response.status_code == 200
    assert [(v["state"], v["message"]) for v in response.json()] == [("VALID", ""), ("INVALID", "no element")]


def test_get_validation_status(client, manager):
    manager.get_validation.return_value = _validation("INVALID", "no element")

    response = client.get(f"/validate/status/{VALIDATION_ID}")

    assert response.status_code == 200
    assert response.json() == {"validation_id": VALIDATION_ID, "state": "INVALID", "message": "no element"}


def test_unknown_validation_returns_404(client, manager):
    manager.get_validation.return_value = None

    assert client.get(f"/validate/status/{VALIDATION_ID}").status_code == 404
