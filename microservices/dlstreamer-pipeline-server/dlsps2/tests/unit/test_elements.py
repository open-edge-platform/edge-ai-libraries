# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Tests for GStreamer element discovery and the /elements router."""

import subprocess
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import elements as elements_router
from core import gst_elements

INSPECT_OUTPUT = (
    "coreelements:  fakesink: Black hole for data\n"
    "videotestsrc:  videotestsrc: Creates a test video stream\n"
    "\n"
    "Total count: 2 plugins, 2 features\n"
)


def _completed(stdout="", returncode=0, stderr=""):
    return SimpleNamespace(stdout=stdout, returncode=returncode, stderr=stderr)


@pytest.fixture
def run(monkeypatch):
    """Replace subprocess.run in gst_elements; set run.results to a list or an exception."""
    class Runner:
        results = []
        calls = []

        def __call__(self, cmd, **kwargs):
            self.calls.append(cmd)
            result = self.results.pop(0) if isinstance(self.results, list) else self.results
            if isinstance(result, Exception):
                raise result
            return result

    runner = Runner()
    runner.calls = []
    monkeypatch.setattr(gst_elements.subprocess, "run", runner)
    return runner


class TestGetAvailableElements:

    def test_parses_and_sorts_elements(self, run):
        run.results = [_completed(INSPECT_OUTPUT)]

        elements = gst_elements.get_available_elements()

        assert [e["name"] for e in elements] == ["fakesink", "videotestsrc"]
        assert elements[0] == {
            "name": "fakesink", "plugin": "coreelements", "description": "Black hole for data",
        }

    def test_ignores_lines_that_are_not_elements(self, run):
        run.results = [_completed(INSPECT_OUTPUT)]

        assert len(gst_elements.get_available_elements()) == 2

    def test_nonzero_exit_returns_empty_list(self, run):
        run.results = [_completed(returncode=1, stderr="boom")]

        assert gst_elements.get_available_elements() == []

    @pytest.mark.parametrize("error", [
        FileNotFoundError(),
        subprocess.TimeoutExpired("gst-inspect-1.0", 10),
        RuntimeError("unexpected"),
    ])
    def test_errors_return_empty_list(self, run, error):
        run.results = error

        assert gst_elements.get_available_elements() == []


class TestGetElementInfo:

    def test_returns_full_inspect_output(self, run):
        run.results = [_completed(INSPECT_OUTPUT), _completed("Factory Details:\n  Rank none")]

        info = gst_elements.get_element_info("fakesink")

        assert info["name"] == "fakesink"
        assert info["plugin"] == "coreelements"
        assert info["details"] == "Factory Details:\n  Rank none"
        assert run.calls[1] == ["gst-inspect-1.0", "fakesink"]

    def test_falls_back_to_basic_details_when_inspect_fails(self, run):
        run.results = [_completed(INSPECT_OUTPUT), _completed(returncode=1)]

        info = gst_elements.get_element_info("fakesink")

        assert "Black hole for data" in info["details"]

    def test_unknown_element_returns_none(self, run):
        run.results = [_completed(INSPECT_OUTPUT)]

        assert gst_elements.get_element_info("nope") is None
        assert len(run.calls) == 1

    def test_listing_failure_returns_none(self, run):
        run.results = [_completed(returncode=1, stderr="boom")]

        assert gst_elements.get_element_info("fakesink") is None

    def test_unexpected_error_returns_none(self, run):
        run.results = RuntimeError("unexpected")

        assert gst_elements.get_element_info("fakesink") is None


class TestElementsRouter:

    @pytest.fixture
    def client(self):
        app = FastAPI()
        app.include_router(elements_router.router)
        return TestClient(app)

    def test_list_elements(self, client, monkeypatch):
        element = {"name": "fakesink", "plugin": "coreelements", "description": "Black hole for data"}
        monkeypatch.setattr(elements_router, "get_available_elements", lambda: [element])

        response = client.get("/elements")

        assert response.status_code == 200
        assert response.json() == [element]

    def test_element_details(self, client, monkeypatch):
        info = {"name": "fakesink", "plugin": "coreelements", "description": "d", "details": "full"}
        monkeypatch.setattr(elements_router, "get_element_info", lambda name: info)

        response = client.get("/elements/fakesink")

        assert response.status_code == 200
        assert response.json() == info

    def test_unknown_element_returns_404(self, client, monkeypatch):
        monkeypatch.setattr(elements_router, "get_element_info", lambda name: None)

        assert client.get("/elements/nope").status_code == 404
