# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Pytest configuration and shared fixtures for dlsps2 tests."""

import importlib.util
import sys
import os
from pathlib import Path

import pytest

# Add src directory to path so we can import dlsps2 modules
src_dir = Path(__file__).parents[2] / "src"
if str(src_dir) not in sys.path:
    sys.path.insert(0, str(src_dir))

# Most test modules replace ``gi`` with a MagicMock at import time, so element
# tests that need real GStreamer load their plugin here, before collection.
USER_PLUGINS_DIR = Path(__file__).parents[2] / "user_plugins" / "python"
_REAL_GI_MODULES: dict = {}
try:
    import gi

    gi.require_version("Gst", "1.0")
    gi.require_version("GstBase", "1.0")
    gi.require_version("GstVideo", "1.0")
    from gi.repository import GLib, GObject, Gst, GstBase, GstVideo  # noqa: F401

    Gst.init(None)

    def _load_user_plugin(name: str):
        """Import ``user_plugins/python/<name>.py`` and register its element like the gst-python loader."""
        spec = importlib.util.spec_from_file_location(name, USER_PLUGINS_DIR / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules[name] = module
        # Replaces any same-named feature the gst-python loader found on GST_PLUGIN_PATH.
        Gst.Element.register(None, *module.__gstelementfactory__)
        return module

    _load_user_plugin("mqtt_publisher")

    _REAL_GI_MODULES = {
        name: module for name, module in sys.modules.items()
        if name == "gi" or name.startswith("gi.")
    }
except (ImportError, ValueError):
    pass


@pytest.fixture
def real_gi(monkeypatch):
    """Put the real ``gi`` modules back into ``sys.modules`` for the test."""
    for name, module in _REAL_GI_MODULES.items():
        monkeypatch.setitem(sys.modules, name, module)
