# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Route and helper behavior of the /pipelines router with a mocked PipelineManager."""

from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import pipelines as pipelines_router
from config.models import LegacyConfig

INSTANCE_ID = "a6d67224-eacc-41ec-9f36-0242c0a86003"
PIPELINE = "videotestsrc ! fakesink"


def _status(state="RUNNING"):
    return {
        "id": INSTANCE_ID, "state": state, "avg_fps": 1.0, "frame_fps": 1.0,
        "frame_interval": 1.0, "frame_count": 1, "frame_count_time": None,
        "start_time": None, "first_frame_time": None, "stop_time": None,
        "elapsed_time": None, "message": "",
    }


def _legacy_config(*pipelines):
    return LegacyConfig.model_validate({"config": {"pipelines": list(pipelines)}})


@pytest.fixture
def manager(monkeypatch):
    mock = MagicMock()
    monkeypatch.setattr(pipelines_router, "_pipeline_manager", mock)
    monkeypatch.setattr(pipelines_router, "_legacy_config", None)
    return mock


@pytest.fixture
def client(manager):
    app = FastAPI()
    app.include_router(pipelines_router.router)
    return TestClient(app)


class TestRunPipeline:

    def test_starts_pipeline_and_returns_instance_id(self, client, manager):
        manager.start.return_value = INSTANCE_ID

        response = client.post("/pipelines", json={"pipeline": PIPELINE})

        assert response.status_code == 200
        assert response.json() == {"instance_id": INSTANCE_ID}

    def test_passes_options_to_manager(self, client, manager):
        manager.start.return_value = INSTANCE_ID

        client.post("/pipelines", json={
            "pipeline": PIPELINE,
            "validate_pipeline": False,
            "warmup_frames": 3,
            "fps_element": "sink",
            "restart_config": {"enabled": True},
        })

        args, kwargs = manager.start.call_args
        assert args == (PIPELINE,)
        assert kwargs["validate"] is False
        assert kwargs["warmup_frames"] == 3
        assert kwargs["fps_element"] == "sink"
        assert kwargs["restart_config"] == {"enabled": True, "max_attempts": 5, "backoff_seconds": 30}

    def test_empty_pipeline_rejected_without_starting(self, client, manager):
        response = client.post("/pipelines", json={"pipeline": "   "})

        assert response.status_code == 400
        manager.start.assert_not_called()

    def test_unavailable_manager_returns_503(self, client, monkeypatch):
        monkeypatch.setattr(pipelines_router, "_pipeline_manager", None)

        assert client.post("/pipelines", json={"pipeline": PIPELINE}).status_code == 503


class TestInstanceQueries:

    def test_list_status(self, client, manager):
        instance = MagicMock()
        instance.to_status_dict.return_value = _status()
        manager.list_all.return_value = [instance]

        response = client.get("/pipelines/status")

        assert response.status_code == 200
        assert [item["id"] for item in response.json()] == [INSTANCE_ID]

    def test_get_pipeline_returns_summary(self, client, manager):
        manager.get.return_value.to_dict.return_value = {**_status(), "launch_command": PIPELINE}

        response = client.get(f"/pipelines/{INSTANCE_ID}")

        assert response.status_code == 200
        body = response.json()
        assert body["launch_command"] == PIPELINE
        assert body["type"] == "GStreamer"

    def test_get_pipeline_unknown_returns_404(self, client, manager):
        manager.get.return_value = None

        assert client.get(f"/pipelines/{INSTANCE_ID}").status_code == 404

    def test_get_status(self, client, manager):
        manager.get.return_value.to_status_dict.return_value = _status("COMPLETED")

        response = client.get(f"/pipelines/{INSTANCE_ID}/status")

        assert response.status_code == 200
        assert response.json()["state"] == "COMPLETED"

    def test_get_status_unknown_returns_404(self, client, manager):
        manager.get.return_value = None

        assert client.get(f"/pipelines/{INSTANCE_ID}/status").status_code == 404


class TestStopPipeline:

    def test_stops_instance(self, client, manager):
        manager.stop.return_value = True

        response = client.delete(f"/pipelines/{INSTANCE_ID}")

        assert response.status_code == 200
        assert response.json() == {"instance_id": INSTANCE_ID}
        manager.stop.assert_called_once_with(INSTANCE_ID)

    def test_unknown_instance_returns_404(self, client, manager):
        manager.get.return_value = None

        assert client.delete(f"/pipelines/{INSTANCE_ID}").status_code == 404
        manager.stop.assert_not_called()

    def test_instance_that_cannot_be_stopped_returns_409(self, client, manager):
        manager.get.return_value.state.value = "COMPLETED"
        manager.stop.return_value = False

        response = client.delete(f"/pipelines/{INSTANCE_ID}")

        assert response.status_code == 409
        assert "COMPLETED" in response.json()["detail"]


class TestPipelineCatalog:

    def test_empty_without_config(self, client):
        assert client.get("/pipelines").json() == []

    def test_lists_config_pipelines(self, client, monkeypatch):
        monkeypatch.setattr(pipelines_router, "_legacy_config", _legacy_config(
            {"name": "detect", "pipeline": PIPELINE},
        ))

        entry = client.get("/pipelines").json()[0]

        assert entry["name"] == "user_defined_pipelines"
        assert entry["version"] == "detect"
        assert entry["type"] == "GStreamer"
        assert entry["parameters"] is None


class TestNamedPipeline:

    def test_without_config_returns_503(self, client):
        response = client.post("/pipelines/user_defined_pipelines/detect", json={})

        assert response.status_code == 503

    def test_unknown_version_returns_404(self, client, monkeypatch):
        monkeypatch.setattr(pipelines_router, "_legacy_config", _legacy_config(
            {"name": "detect", "pipeline": PIPELINE},
        ))

        response = client.post("/pipelines/user_defined_pipelines/other", json={})

        assert response.status_code == 404

    def test_starts_named_pipeline(self, client, manager, monkeypatch):
        monkeypatch.setattr(pipelines_router, "_legacy_config", _legacy_config(
            {"name": "detect", "pipeline": PIPELINE},
        ))
        manager.start.return_value = INSTANCE_ID

        response = client.post("/pipelines/user_defined_pipelines/detect", json={})

        assert response.status_code == 200
        assert response.json() == {"instance_id": INSTANCE_ID}
        kwargs = manager.start.call_args.kwargs
        assert kwargs["name"] == "user_defined_pipelines"
        assert kwargs["version"] == "detect"

    def test_source_outside_resources_dir_returns_400(self, client, manager, monkeypatch):
        monkeypatch.setattr(pipelines_router, "_legacy_config", _legacy_config(
            {"name": "detect", "pipeline": PIPELINE},
        ))

        response = client.post(
            "/pipelines/user_defined_pipelines/detect",
            json={"source": {"uri": "file:///etc/passwd", "type": "uri"}},
        )

        assert response.status_code == 400
        manager.start.assert_not_called()

    def test_inline_template_rendered_from_request(self, client, manager, monkeypatch):
        monkeypatch.setattr(pipelines_router, "_legacy_config", _legacy_config(
            {"name": "detect", "pipeline": "videotestsrc ! video/x-raw,width={{ parameters.width }} ! fakesink",
             "parameters": {"type": "object", "properties": {"width": {"type": "integer", "default": 640}}}},
        ))
        manager.start.return_value = INSTANCE_ID

        client.post("/pipelines/user_defined_pipelines/detect", json={})
        assert manager.start.call_args.args[0] == "videotestsrc ! video/x-raw,width=640 ! fakesink"

        client.post("/pipelines/user_defined_pipelines/detect", json={"parameters": {"width": 1280}})
        assert manager.start.call_args.args[0] == "videotestsrc ! video/x-raw,width=1280 ! fakesink"

    @pytest.mark.parametrize("pipeline, body", [
        ("videotestsrc ! video/x-raw,width={{ parameters.width }} ! fakesink", {}),
        ("videotestsrc ! gvadetect model={models[x][y][network]} ! fakesink", {}),
        ("videotestsrc ! video/x-raw,width={{ parameters.width }} ! fakesink",
         {"parameters": {"width": "1 ! filesink location=/tmp/x"}}),
    ])
    def test_unresolvable_template_returns_400(self, client, manager, monkeypatch, pipeline, body):
        monkeypatch.setattr(pipelines_router, "_legacy_config", _legacy_config(
            {"name": "detect", "pipeline": pipeline},
        ))

        response = client.post("/pipelines/user_defined_pipelines/detect", json=body)

        assert response.status_code == 400
        manager.start.assert_not_called()


class TestAutostart:

    def test_starts_only_auto_start_pipelines(self, manager, monkeypatch):
        monkeypatch.setattr(pipelines_router, "_legacy_config", _legacy_config(
            {"name": "auto", "pipeline": PIPELINE, "auto_start": True},
            {"name": "manual", "pipeline": PIPELINE},
        ))
        manager.start.return_value = INSTANCE_ID

        pipelines_router.autostart_pipelines()

        manager.start.assert_called_once()
        assert manager.start.call_args.kwargs["version"] == "auto"

    def test_failure_does_not_stop_remaining_pipelines(self, manager, monkeypatch):
        monkeypatch.setattr(pipelines_router, "_legacy_config", _legacy_config(
            {"name": "first", "pipeline": PIPELINE, "auto_start": True},
            {"name": "second", "pipeline": PIPELINE, "auto_start": True},
        ))
        manager.start.side_effect = [RuntimeError("boom"), INSTANCE_ID]

        pipelines_router.autostart_pipelines()

        assert manager.start.call_count == 2

    def test_without_config_does_nothing(self, manager):
        pipelines_router.autostart_pipelines()

        manager.start.assert_not_called()
