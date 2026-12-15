# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Route behavior of the /optimize router with a mocked OptimizerManager."""

from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import optimize as optimize_router
from core.optimizer_manager import OptimizerBusyError, OptimizerPreprocessError

JOB_ID = "a6d67224-eacc-41ec-9f36-0242c0a86003"
PIPELINE = "videotestsrc ! fakesink"


def _status():
    return {
        "job_id": JOB_ID, "state": "RUNNING", "final": False, "message": "", "mode": "fps",
        "candidates_evaluated": 0, "baseline_fps": None, "best_fps": None, "elapsed_time": 1.5,
    }


def _result():
    return {
        "job_id": JOB_ID, "state": "RUNNING", "final": False, "message": "", "mode": "fps",
        "baseline": None, "best": None, "candidates": [],
    }


@pytest.fixture
def manager(monkeypatch):
    mock = MagicMock()
    monkeypatch.setattr(optimize_router, "_optimizer_manager", mock)
    return mock


@pytest.fixture
def client(manager):
    app = FastAPI()
    app.include_router(optimize_router.router)
    return TestClient(app)


class TestStartOptimization:

    def test_submits_job_with_request_settings(self, client, manager):
        manager.submit.return_value = JOB_ID

        response = client.post("/optimize", json={"pipeline": PIPELINE, "search_duration": 20})

        assert response.status_code == 200
        assert response.json() == {"job_id": JOB_ID}
        settings = manager.submit.call_args.args[0]
        assert settings["pipeline"] == PIPELINE
        assert settings["search_duration"] == 20

    def test_empty_pipeline_rejected(self, client, manager):
        assert client.post("/optimize", json={"pipeline": " "}).status_code == 400
        manager.submit.assert_not_called()

    def test_busy_optimizer_returns_409(self, client, manager):
        manager.submit.side_effect = OptimizerBusyError("job x is still running")

        response = client.post("/optimize", json={"pipeline": PIPELINE})

        assert response.status_code == 409
        assert "still running" in response.json()["detail"]

    def test_shutting_down_returns_503(self, client, manager):
        manager.submit.side_effect = RuntimeError("optimizer is shutting down")

        assert client.post("/optimize", json={"pipeline": PIPELINE}).status_code == 503

    def test_unavailable_manager_returns_503(self, client, monkeypatch):
        monkeypatch.setattr(optimize_router, "_optimizer_manager", None)

        assert client.post("/optimize", json={"pipeline": PIPELINE}).status_code == 503


class TestPreprocess:

    def test_returns_processed_pipeline(self, client, monkeypatch):
        monkeypatch.setattr(optimize_router, "preprocess_pipeline", lambda pipeline: pipeline + " ! queue")

        response = client.post("/optimize/preprocess", json={"pipeline": PIPELINE})

        assert response.status_code == 200
        assert response.json() == {"processed_pipeline": PIPELINE + " ! queue"}

    def test_empty_pipeline_rejected(self, client):
        assert client.post("/optimize/preprocess", json={"pipeline": ""}).status_code == 400

    def test_worker_failure_returns_503(self, client, monkeypatch):
        def fail(_pipeline):
            raise OptimizerPreprocessError("preprocess timed out")

        monkeypatch.setattr(optimize_router, "preprocess_pipeline", fail)

        response = client.post("/optimize/preprocess", json={"pipeline": PIPELINE})

        assert response.status_code == 503
        assert response.json()["detail"] == "preprocess timed out"


class TestJobQueries:

    def test_list_status(self, client, manager):
        manager.list_jobs.return_value = [MagicMock(status_dict=lambda: _status())]

        response = client.get("/optimize/status")

        assert response.status_code == 200
        assert [job["job_id"] for job in response.json()] == [JOB_ID]

    def test_get_status(self, client, manager):
        manager.get.return_value.status_dict.return_value = _status()

        response = client.get(f"/optimize/status/{JOB_ID}")

        assert response.status_code == 200
        assert response.json()["elapsed_time"] == 1.5

    def test_get_result(self, client, manager):
        manager.get.return_value.result_dict.return_value = _result()

        response = client.get(f"/optimize/result/{JOB_ID}")

        assert response.status_code == 200
        assert response.json()["candidates"] == []

    @pytest.mark.parametrize("path", ["/optimize/status/{}", "/optimize/result/{}"])
    def test_unknown_job_returns_404(self, client, manager, path):
        manager.get.return_value = None

        assert client.get(path.format(JOB_ID)).status_code == 404


class TestCancel:

    def test_cancels_running_job(self, client, manager):
        manager.cancel.return_value = True

        response = client.delete(f"/optimize/{JOB_ID}")

        assert response.status_code == 200
        assert response.json() == {"job_id": JOB_ID, "message": "cancel requested"}
        manager.cancel.assert_called_once_with(JOB_ID)

    def test_job_not_running_returns_409(self, client, manager):
        manager.cancel.return_value = False

        assert client.delete(f"/optimize/{JOB_ID}").status_code == 409

    def test_unknown_job_returns_404(self, client, manager):
        manager.get.return_value = None

        assert client.delete(f"/optimize/{JOB_ID}").status_code == 404
        manager.cancel.assert_not_called()
