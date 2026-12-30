#!/usr/bin/env python3
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Local web UI for agent-harness-install deployment profiles.

Started by `./install.sh ui`. It builds a base profile (the format
scripts/lib/config.sh reads through --config), can
run install/inference/status/uninstall on this machine and streams the output,
and exports the profile as a zip for other hosts. Standard library only.

Security model: the server binds to loopback only, hands out a single-use
login token that is exchanged for an HttpOnly cookie, rejects Host and Origin
headers that are not loopback, serves a fixed set of static files, and only
ever starts argv lists it builds itself (never a shell).
"""

import argparse
import base64
import getpass
import glob
import hmac
import http.cookies
import http.server
import io
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
import zipfile
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
INSTALL_SCRIPT = os.path.join(ROOT, "scripts", "install.sh")
UNINSTALL_SCRIPT = os.path.join(ROOT, "uninstall.sh")
_JS = "text/javascript; charset=utf-8"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/static/css/styles.css": ("css/styles.css", "text/css; charset=utf-8"),
    "/static/js/utils/theme.js": ("js/utils/theme.js", _JS),
    "/static/js/utils/dom.js": ("js/utils/dom.js", _JS),
    "/static/js/state.js": ("js/state.js", _JS),
    "/static/js/services/api.js": ("js/services/api.js", _JS),
    "/static/js/services/stream.js": ("js/services/stream.js", _JS),
    "/static/js/components/status-dot.js": ("js/components/status-dot.js", _JS),
    "/static/js/components/config-form.js": ("js/components/config-form.js", _JS),
    "/static/js/components/preflight.js": ("js/components/preflight.js", _JS),
    "/static/js/components/profile-import.js": ("js/components/profile-import.js", _JS),
    "/static/js/components/run-result.js": ("js/components/run-result.js", _JS),
    "/static/js/components/run-panel.js": ("js/components/run-panel.js", _JS),
    "/static/js/app.js": ("js/app.js", _JS),
}

DEFAULT_PORT = 8765
MAX_BODY = 256 * 1024
MAX_VALUE_LEN = 1024
MAX_ZIP_FILES = 200
MAX_LOG_LINES = 20000
MAX_LOG_LINE = 4000
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1"}
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
SECRET_RE = re.compile(r"TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|APIKEY|CREDENTIAL", re.IGNORECASE)
KEY_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
BAD_CHAR_RE = re.compile(r"[\x00-\x1f\x7f-\x9f$`]")
URL_CREDENTIALS_RE = re.compile(r"://[^/@\s\"']*@")
HOST_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
DIRNAME_RE = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9._-]{1,128}$")
HOSTNAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,253}[A-Za-z0-9])?$")
IMAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,255}$")
VERSION_RE = re.compile(r"^[0-9]+(\.[0-9]+){0,2}$")
URL_RE = re.compile(r"^https?://[^\s/@]+(/\S*)?$")
# Mirror the downloader checks in openvino.sh (validate_model_download_values) and metrics.sh (METRICS_ENDPOINT_RE).
OBS_ENDPOINT_RE = re.compile(r"^https?://([A-Za-z0-9._-]+|\[[0-9A-Fa-f:]+\])(:[0-9]{1,5})?(/[A-Za-z0-9._~%/-]*)?$")
MODEL_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MODEL_REVISION_RE = re.compile(r"^(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9._/-]*$")
_DEVICE = r"(?:CPU|GPU(?:\.[0-9]+)?|NPU)"
MODEL_DEVICE_RE = re.compile(r"^(?:%s|(?:HETERO|AUTO|MULTI):%s(?:,%s)*)$" % (_DEVICE, _DEVICE, _DEVICE))
PROXY_RE = re.compile(r"^(https?|socks5h?)://[^\s/@]+/?$")
NOTICES = (
    (
        "isn't active in this shell",
        "Docker group access was just granted but is not active yet. The installer stopped "
        "(exit status 0). Log out and back in, or run `newgrp docker`, then run it again.",
    ),
)


class ProfileError(ValueError):
    pass


# ----------------------------------------------------------------- schema --
# The essentials group is always shown; every other group sits behind the form's advanced toggle.
ESSENTIALS_GROUP = "essentials"
GROUPS = [
    (ESSENTIALS_GROUP, "Quick Setup"),
    ("model", "Model options"),
    ("inference", "Inference"),
    ("network", "Network and proxies"),
    ("security", "Security options"),
    ("installer", "Installer behavior"),
    ("observability", "Observability"),
    ("advanced", "Names, ports and paths"),
]

FIELDS = []
HOME = os.path.expanduser("~")


def _f(key, kind, group, label, help_text, default="", choices=None, show_if=None, auto=False, choice_labels=None):
    FIELDS.append(
        {
            "key": key,
            "kind": kind,
            "group": group,
            "label": label,
            "help": help_text,
            "default": default,
            "choices": choices or [],
            # What the form shows for a choice; the profile always holds the choice itself.
            "choice_labels": choice_labels or {},
            "show_if": show_if,
            # The installer treats an unset value differently from an explicit one, so never pre-fill it.
            "auto": auto,
        }
    )


# A show_if is a leaf condition or an all/any of them. An unset field counts as its default (an automatic one as empty).
def _is(key, value):
    return {"key": key, "value": value}


def _not(key, value):
    return {"key": key, "not": value}


def _any(*conditions):
    return {"any": list(conditions)}


_f("HARNESS_AGENT", "select", ESSENTIALS_GROUP, "Agent harness", "The agent to install.", "openclaw",
   ["openclaw", "deepagents-code", "hermes"])
_f("HARNESS_RUNTIME", "select", ESSENTIALS_GROUP, "Agent isolation",
   "Where the agent runs. On the host installs it on this machine; an OpenShell sandbox runs it in an OpenShell "
   "sandbox, which limits what the agent can reach.", "host", ["host", "openshell"],
   choice_labels={"host": "Run on the host", "openshell": "OpenShell sandbox"})
_f("HARNESS_OPENSHELL_GATEWAY", "name", "security", "OpenShell gateway", "OpenShell gateway name.", "openshell",
   show_if=_is("HARNESS_RUNTIME", "openshell"))

_NOT_OPENVINO_HUB = _not("HARNESS_MODEL_HUB", "openvino")
_MODEL_DOWNLOAD = _any(_NOT_OPENVINO_HUB, _is("HARNESS_OVMS_EXPORTER", "model-download"))

_f("HARNESS_HF_MODEL", "token", ESSENTIALS_GROUP, "Model",
   "Model to serve, named as its hub names it. Examples: OpenVINO/Qwen3.5-9B-int8-ov (already converted to "
   "OpenVINO, used as is) or Qwen/Qwen2.5-0.5B-Instruct (not converted; the installer converts it using the "
   "Precision setting under Model options in the advanced settings).")
_f("HARNESS_MODEL_HUB", "select", "model", "Model hub",
   "openvino = Hugging Face plus conversion. Any other hub uses the Model Download exporter.", "openvino",
   ["openvino", "huggingface", "ollama", "remote-url", "ultralytics", "geti", "pipeline-zoo-models", "omz", "hls"])
_f("HARNESS_MODEL_PRECISION", "select", "model", "Precision", "Weight precision.", "int8", ["int4", "int8", "fp16", "fp32"])
_f("HARNESS_MODEL_DEVICE", "model-device", "model", "Conversion device",
   "Only used by the model-download exporter: CPU, GPU, NPU or HETERO:<device>,... Left empty, it is GPU when an "
   "Intel GPU is found, otherwise CPU.", show_if=_MODEL_DOWNLOAD, auto=True)
_f("HARNESS_MODEL_TYPE", "model-type", "model", "Model type", "For example llm (model-download exporter).",
   show_if=_MODEL_DOWNLOAD)
_f("HARNESS_MODEL_CONFIG_JSON", "json", "model", "Hub settings (JSON)",
   'A JSON object without single quotes, for example {"url":"https://example.com/{name}.tar"} for remote-url.',
   show_if=_MODEL_DOWNLOAD)
_f("HARNESS_MODEL_DOWNLOAD_REVISION", "revision", "model", "Download revision",
   "Branch, tag or commit (model-download exporter).", show_if=_MODEL_DOWNLOAD)
_f("HARNESS_HF_MODEL_REVISION", "revision", "model", "Hugging Face revision", "Exact revision for the hf-snapshot exporter.",
   show_if=_any(_is("HARNESS_MODEL_HUB", "openvino"), _is("HARNESS_OVMS_EXPORTER", "hf-snapshot")))
_f("HARNESS_MODEL_PLUGINS", "text", "model", "Model Download plugins", "Plugins to enable (default: the hub).",
   show_if=_MODEL_DOWNLOAD)
_f("HARNESS_OVMS_EXPORTER", "select", "model", "Exporter",
   "How the model is obtained and converted. Automatic picks docker-pull, hf-snapshot for the OpenShell default model, "
   "or model-download for a non-openvino hub.", "docker-pull",
   ["docker-pull", "export-model-py", "model-download", "hf-snapshot"], auto=True)
_f("HARNESS_LLM_MODEL", "token", "model", "Router model name",
   "The model name the Router targets. Required with an external endpoint; otherwise an optional override of the "
   "name the local OVMS serves (for example after a download from a non-openvino hub).")

_f("HARNESS_LLM_PROVIDER", "select", "inference", "Provider", "The backend this installer manages itself.", "ovms", ["ovms"])
_f("HARNESS_LLM_ROUTER_ENDPOINT", "url", "inference", "External endpoint",
   "Point the Inference Router at an existing OpenAI-compatible endpoint instead of OVMS. "
   "An API key for it belongs in the environment, not here.")
_f("HARNESS_OVMS_IMAGE", "image", "inference", "OVMS image", "OpenVINO Model Server serving image.",
   "openvino/model_server:2026.4.1-gpu")
_f("HARNESS_OVMS_EXPORT_IMAGE", "image", "inference", "OVMS export image", "OVMS -py image used by the docker-pull exporter.",
   "openvino/model_server:2026.1-py")
_f("HARNESS_OVMS_REST_PORT", "port", "inference", "OVMS REST port", "Published OVMS port.", "8000")
_f("HARNESS_OVMS_EXTRA_ARGS", "text", "inference", "OVMS extra args", "Extra OVMS server flags, for example --log_level DEBUG.")
_f("HARNESS_MODELS_DIR", "path", "inference", "Models directory", "Absolute path; ~ and $HOME are not expanded.",
   HOME + "/.agent-harness-install/models")
_f("HARNESS_IR_IMAGE", "image", "inference", "Router image", "Inference Router image.", "intel/inference-router:2026.2.0")
_f("HARNESS_IR_PORT", "port", "inference", "Router port", "Published Inference Router port.", "8010")
_f("HARNESS_IR_WORKSPACE_DIR", "path", "inference", "Router workspace", "Absolute path of the Router workspace.",
   HOME + "/.agent-harness-install/inference-router/workspace")
_f("HARNESS_IR_PROVIDER_TYPE", "token", "inference", "Router provider type", "LiteLLM provider-type prefix.", "hosted_vllm")
_f("HARNESS_IR_ROUTING_POLICY", "select", "inference", "Routing policy", "Only Balanced is supported today.", "Balanced",
   ["Balanced", "Intelligent"])

_f("HARNESS_ADVERTISED_HOST", "host", "network", "Advertised host",
   "Host or IP printed in endpoint URLs. Leaving the default adds nothing to the profile: the installer then uses the host "
   "saved by an earlier install, else 127.0.0.1.",
   "127.0.0.1")
_f("HARNESS_BIND_HOST", "host", "network", "Bind host", "Address Docker publishes ports on (default: the advertised host).")
for _name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    _f(_name, "proxy", "network", _name, "Forwarded to containers and the Docker daemon. No credentials.")
_f("NO_PROXY", "text", "network", "NO_PROXY", "Comma-separated hosts that bypass the proxy.")
_f("no_proxy", "text", "network", "no_proxy", "Comma-separated hosts that bypass the proxy.")

_f("NON_INTERACTIVE", "flag", "installer", "Non-interactive", "Never prompt (runs from this UI always are).")
_f("SKIP_GPU_CHECK", "flag", "installer", "Skip GPU check", "Skip Intel GPU detection and driver checks.")
_f("SKIP_BASE", "flag", "installer", "Skip base packages", "Skip startup.sh base tool installation.")
_f("SKIP_DOCKER", "flag", "installer", "Skip Docker setup", "Skip startup.sh Docker installation.")
_f("SKIP_NODEJS", "flag", "installer", "Skip Node.js setup", "Skip startup.sh Node.js installation.")
_f("SKIP_PYTHON", "flag", "installer", "Skip Python setup", "Skip startup.sh Python setup.")
_f("MIN_NODE_VERSION", "version", "installer", "Minimum Node.js", "Minimum acceptable Node.js version.", "24.16.0")
_f("HARNESS_NODE_VERSION", "version", "installer", "Node.js version", "Node.js version installed through nvm.", "24.21.0")

_OBS_ON = _is("HARNESS_OBS_ENABLE", "1")
_f("HARNESS_OBS_ENABLE", "flag", "observability", "Enable observability",
   "Run 'observability enable' at the end of a full install (not for the inference-only action).")
_f("HARNESS_OBS_TARGET", "select", "observability", "Target",
   "The Router, the harness (Hermes or OpenClaw), or both.", "all", ["all", "harness", "router"], show_if=_OBS_ON)
_f("HARNESS_OBS_BACKEND", "select", "observability", "Harness backend",
   "sqlite keeps a local store; jaeger uses a managed loopback Jaeger or the endpoint below.", "sqlite",
   ["sqlite", "jaeger"], show_if=_OBS_ON)
_f("HARNESS_OBS_ENDPOINT", "obs-url", "observability", "Jaeger endpoint",
   "OTLP/HTTP traces URL of an existing Jaeger, for example http://host:4318/v1/traces. Needs the jaeger backend.",
   show_if=_OBS_ON)
_f("HARNESS_OBS_CONTENT", "select", "observability", "Recorded text",
   "How much prompt and response text is recorded. OpenClaw cannot preview with Jaeger.", "off",
   ["off", "preview", "full"], show_if=_OBS_ON)

_f("HARNESS_OVMS_CONTAINER", "name", "advanced", "OVMS container", "Container name.", "agent-harness-install-ovms")
_f("HARNESS_BACKEND_NETWORK", "name", "advanced", "Backend network", "Docker network joining OVMS and the Router.",
   "agent-harness-install-backend")
_f("HARNESS_IR_CONTAINER", "name", "advanced", "Router container", "Container name.", "agent-harness-install-ir")
_f("HARNESS_STATE_DIRNAME", "dirname", "advanced", "State directory name", "Directory name under your home.",
   ".agent-harness-install")
_f("HARNESS_SHIM_DIR", "path", "advanced", "Shim directory", "Absolute path for the agent CLI shims.", HOME + "/.local/bin")
_f("HARNESS_JAEGER_IMAGE", "image", "advanced", "Jaeger image", "Managed Jaeger image.", "jaegertracing/all-in-one:1.76.0")
_f("HARNESS_JAEGER_CONTAINER", "name", "advanced", "Jaeger container", "Container name.", "agent-harness-install-jaeger")
_f("HARNESS_JAEGER_UI_PORT", "port", "advanced", "Jaeger UI port", "Loopback UI port.", "16686")
_f("HARNESS_JAEGER_OTLP_PORT", "port", "advanced", "Jaeger OTLP port", "Loopback OTLP/HTTP port.", "4318")
_f("HARNESS_OTLP_RECEIVER_PORT", "port", "advanced", "OTLP receiver port", "Loopback receiver port for the sqlite backend.", "4319")
_f("HARNESS_IR_TELEMETRY_MAX_BYTES", "int", "advanced", "Router telemetry rotation", "Bytes before rotation; 0 never rotates.", "20971520")
_f("HARNESS_IR_TELEMETRY_FILE_MODE", "select", "advanced", "Telemetry file mode", "664 joins your group; 666 is world-writable.", "664",
   ["664", "666"])

FIELD_BY_KEY = {f["key"]: f for f in FIELDS}


def load_config_keys(path=None):
    """The profile keys the installer accepts, from scripts/lib/config-keys (the file config.sh reads too): (all keys, flag keys)."""
    keys, flags = [], set()
    with open(path or os.path.join(ROOT, "scripts", "lib", "config-keys"), encoding="utf-8") as handle:
        for line in handle:
            line = line.rstrip("\r\n")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            parts = line.split()
            if len(parts) > 2 or (len(parts) == 2 and parts[1] != "flag"):
                raise ValueError("config-keys: expected KEY or 'KEY flag', got: " + line)
            keys.append(parts[0])
            if len(parts) == 2:
                flags.add(parts[0])
    return keys, flags


CONFIG_KEYS, FLAG_KEYS = load_config_keys()
# A key added to only one side would make the form and the loader disagree, so refuse to start rather than wait for a test.
if set(CONFIG_KEYS) != set(FIELD_BY_KEY) or len(CONFIG_KEYS) != len(set(CONFIG_KEYS)) or FLAG_KEYS != {f["key"] for f in FIELDS if f["kind"] == "flag"}:
    raise SystemExit(
        "scripts/lib/config-keys and the field schema in server.py disagree: only in the file: %s; only in the schema: %s; flags differ: %s"
        % (sorted(set(CONFIG_KEYS) - set(FIELD_BY_KEY)), sorted(set(FIELD_BY_KEY) - set(CONFIG_KEYS)),
           sorted(FLAG_KEYS ^ {f["key"] for f in FIELDS if f["kind"] == "flag"}))
    )


def schema_payload():
    return {"groups": [{"id": g, "label": l, "essential": g == ESSENTIALS_GROUP} for g, l in GROUPS], "fields": FIELDS}


# ------------------------------------------------------------- validation --
def _check_kind(field, value):
    """Returns an error message for value, or None."""
    kind = field["kind"]
    if kind == "select":
        return None if value in field["choices"] else "choose one of: " + ", ".join(field["choices"])
    if kind == "flag":
        return None if value == "1" else "must be 1 (or left out)"
    if kind == "port":
        return None if re.fullmatch(r"[1-9][0-9]{0,4}", value) and int(value) <= 65535 else "must be a port from 1 to 65535"
    if kind == "int":
        return None if re.fullmatch(r"0|[1-9][0-9]*", value) else "must be a non-negative integer"
    if kind == "path":
        if not value.startswith("/") or value == "/" or "\0" in value:
            return "must be an absolute path (~ and $HOME are not expanded)"
        return None
    if kind == "url":
        return None if URL_RE.match(value) else "must be an http(s) URL without credentials"
    if kind == "obs-url":
        if not OBS_ENDPOINT_RE.match(value):
            return "must be a plain http(s) URL without credentials or query string"
        authority = value.split("://", 1)[1].split("/", 1)[0]
        port = re.search(r":([0-9]+)$", authority)
        if port and not 1 <= int(port.group(1)) <= 65535:
            return "the port must be between 1 and 65535"
        return None
    if kind == "proxy":
        return None if PROXY_RE.match(value) else "must look like http://host:port, without credentials"
    if kind == "name":
        return None if NAME_RE.match(value) else "use letters, digits, '.', '_' and '-'"
    if kind == "dirname":
        return None if DIRNAME_RE.match(value) else "use letters, digits, '.', '_' and '-' (not '.' or '..')"
    if kind == "image":
        return None if IMAGE_RE.match(value) else "must be an image reference such as repo/name:tag"
    if kind == "host":
        try:
            ipaddress.ip_address(value)
            return None
        except ValueError:
            return None if HOSTNAME_RE.match(value) else "must be an IP address or host name"
    if kind == "version":
        return None if VERSION_RE.match(value) else "must look like 24 or 24.21.0"
    if kind == "token":
        return None if not re.search(r"\s", value) else "must not contain spaces"
    if kind == "model-type":
        return None if MODEL_TYPE_RE.match(value) else "use lowercase letters, digits and '-', for example llm"
    if kind == "model-device":
        return None if MODEL_DEVICE_RE.match(value) else "must be CPU, GPU, NPU, GPU.<n> or HETERO/AUTO/MULTI:<device>,..."
    if kind == "revision":
        if MODEL_REVISION_RE.match(value):
            return None
        return "use letters, digits, '.', '_', '-' and '/' (not '..')"
    if kind == "json":
        if "'" in value:
            return "must not contain a single quote"
        try:
            ok = isinstance(json.loads(value), dict)
        except ValueError:
            ok = False
        return None if ok else "must be a JSON object"
    return None


def check_value(key, value):
    """Returns an error message for one setting, or None (an empty value is always fine)."""
    field = FIELD_BY_KEY.get(key)
    if field is None:
        return "not a profile setting"
    if not isinstance(value, str):
        return "must be text"
    if value == "":
        return None
    if len(value) > MAX_VALUE_LEN:
        return "longer than %d characters" % MAX_VALUE_LEN
    if BAD_CHAR_RE.search(value):
        return "control characters, '$' and backticks are not allowed (values are literal)"
    if URL_CREDENTIALS_RE.search(value):
        return "must not embed credentials in a URL"
    return _check_kind(field, value)


def runtime_issues(values):
    """Cross-setting checks on a complete set of values; returns (errors by key, warnings)."""
    errors = {}
    warnings = []
    if (values.get("HARNESS_RUNTIME") or "host") == "openshell":
        for key in ("HARNESS_BIND_HOST", "HARNESS_ADVERTISED_HOST"):
            if values.get(key) not in (None, "", "127.0.0.1"):
                errors[key] = "OpenShell mode requires 127.0.0.1"
    users = {}
    for key, field in FIELD_BY_KEY.items():
        if field["kind"] == "port":
            users.setdefault(values.get(key) or field["default"], []).append(field["label"])
    for port, labels in users.items():
        if len(labels) > 1:
            warnings.append("Port %s is used by more than one setting (%s); the second service will fail to start." % (port, ", ".join(labels)))
    return errors, warnings


def validate_values(values, override=False):
    """Returns (errors by key, warnings). Empty base values are simply omitted."""
    errors = {}
    warnings = []
    for key, value in values.items():
        message = check_value(key, value)
        if message:
            errors[key] = message
    if not override:
        extra_errors, warnings = runtime_issues(values)
        for key, message in extra_errors.items():
            errors.setdefault(key, message)
    return errors, warnings


def profile_issues(base, host):
    """Returns (base errors, host errors, warnings), including checks on the base merged with the host."""
    errors, warnings = validate_values(base)
    host_errors = {}
    if host is not None:
        host_errors = validate_values(host, override=True)[0]
        merged_errors, warnings = runtime_issues(effective_values(base, host))
        for key, message in merged_errors.items():
            if key not in errors:
                host_errors.setdefault(key, message)
    return errors, host_errors, warnings


def install_issue(base, host):
    """The observability problem that stops an install (not a status check or an uninstall) with these settings, or None."""
    return observability_error(effective_values(base, host))


def effective_values(base, host):
    """The base settings with a host override applied (an empty override removes a key)."""
    merged = {k: v for k, v in base.items() if v != ""}
    for key, value in (host or {}).items():
        if value == "":
            merged.pop(key, None)
        else:
            merged[key] = value
    return merged


def required_rules(values):
    """Settings the installer cannot do without for these values, as {key: reason}."""
    rules = {}
    endpoint = values.get("HARNESS_LLM_ROUTER_ENDPOINT")
    hub = values.get("HARNESS_MODEL_HUB") or "openvino"
    if not endpoint:
        rules["HARNESS_HF_MODEL"] = "Required: the model to serve."
    if endpoint and not values.get("HARNESS_HF_MODEL"):
        rules["HARNESS_LLM_MODEL"] = "Required with an external endpoint: the model name that endpoint serves."
    if hub == "remote-url" and not endpoint:
        rules["HARNESS_MODEL_CONFIG_JSON"] = 'The remote-url hub needs the archive URL, for example {"url":"https://example.com/{name}.tar"}.'
    if hub == "hls" and not endpoint:
        rules["HARNESS_MODEL_TYPE"] = "The hls hub needs a model type: 3d-pose, rppg or ai-ecg."
    return rules


def missing_required(values):
    """Required settings that are empty."""
    missing = [key for key in required_rules(values) if not values.get(key)]
    # The installer rejects a remote-url config without a "url" key.
    config = values.get("HARNESS_MODEL_CONFIG_JSON")
    if "HARNESS_MODEL_CONFIG_JSON" in required_rules(values) and config and '"url"' not in config:
        missing.append("HARNESS_MODEL_CONFIG_JSON")
    return missing


def require_filled(values, what):
    missing = missing_required(values)
    if missing:
        raise ProfileError("%s: required settings are empty: %s" % (what, ", ".join(missing)))


def observability_error(values):
    """Mirrors the installer's early check of the HARNESS_OBS_* settings; returns a message or None."""
    keys = ("HARNESS_OBS_TARGET", "HARNESS_OBS_BACKEND", "HARNESS_OBS_ENDPOINT", "HARNESS_OBS_CONTENT")
    target, backend, endpoint, content = (values.get(k, "") for k in keys)
    if not values.get("HARNESS_OBS_ENABLE"):
        if any((target, backend, endpoint, content)):
            return "The observability settings need 'Enable observability' (HARNESS_OBS_ENABLE=1)."
        return None
    target = target or "all"
    agent = values.get("HARNESS_AGENT") or "openclaw"
    if target == "router" and (backend or endpoint or content):
        return "Backend, endpoint and recorded text apply to the harness; use target harness or all."
    if endpoint and backend != "jaeger":
        return "A Jaeger endpoint needs the jaeger backend."
    if target == "harness" and agent not in ("hermes", "openclaw"):
        return "The harness target supports Hermes and OpenClaw only; use router or all for %s." % agent
    if target != "router" and agent == "openclaw" and backend == "jaeger" and content == "preview":
        return "OpenClaw cannot record a preview with Jaeger; use off or full, or the sqlite backend."
    return None


def clean_values(raw, what="values"):
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ProfileError("%s must be an object" % what)
    out = {}
    for key, value in raw.items():
        if not isinstance(key, str) or key not in FIELD_BY_KEY:
            raise ProfileError("%s: %r is not a profile setting" % (what, key))
        if not isinstance(value, str):
            raise ProfileError("%s: %s must be text" % (what, key))
        out[key] = value
    return out


# ------------------------------------------------------------- profile io --
def format_value(value):
    if re.search(r"[\s\"']", value):
        if '"' not in value:
            return '"%s"' % value
        if "'" not in value:
            return "'%s'" % value
        raise ProfileError("a value cannot contain both single and double quotes")
    return value


def build_profile(values, title=None, override=False):
    lines = []
    if title:
        lines.append("# " + title)
    for field in FIELDS:
        key = field["key"]
        value = values.get(key)
        if value is None or (value == "" and not override):
            continue
        lines.append("%s=%s" % (key, format_value(value) if value else ""))
    return "\n".join(lines) + "\n" if lines else ""


def parse_profile(text):
    """Strict parser mirroring scripts/lib/config.sh; returns {key: value}."""
    values = {}
    seen = set()
    for number, line in enumerate(text.split("\n"), 1):
        line = line.rstrip("\r")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = KEY_LINE_RE.match(line)
        if not match:
            raise ProfileError("line %d: expected KEY=VALUE with no spaces around '='." % number)
        key, value = match.groups()
        if key in seen:
            raise ProfileError("line %d: duplicate key %s." % (number, key))
        seen.add(key)
        if len(value) >= 2 and value[0] == value[-1] == '"' and '"' not in value[1:-1]:
            value = value[1:-1]
        elif len(value) >= 2 and value[0] == value[-1] == "'" and "'" not in value[1:-1]:
            value = value[1:-1]
        elif re.search(r"[\s\"']", value):
            raise ProfileError("line %d: %s: quote a value that contains spaces or quotes." % (number, key))
        if SECRET_RE.search(key):
            raise ProfileError("line %d: %s looks like a secret; keep it in the environment." % (number, key))
        if key not in FIELD_BY_KEY:
            raise ProfileError("line %d: %s is not a profile setting." % (number, key))
        message = check_value(key, value)
        if message:
            raise ProfileError("line %d: %s: %s." % (number, key, message))
        values[key] = value
    return values


# ------------------------------------------------------------- subprocess --
def _archive_junk(name):
    parts = name.split("/")
    return "__MACOSX" in parts or parts[-1] == ".DS_Store"


def parse_profile_zip(encoded):
    """Reads a zip made by the export (base.profile and hosts/NAME.profile); returns (base, hosts)."""
    try:
        data = base64.b64decode(encoded, validate=True)
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (ValueError, zipfile.BadZipFile):
        raise ProfileError("that is not a valid zip file")
    base = None
    hosts = {}
    with archive:
        files = [i for i in archive.infolist() if not i.is_dir() and not _archive_junk(i.filename)]
        # Re-zipping the extracted folder nests everything under one top-level folder.
        tops = {i.filename.split("/", 1)[0] for i in files if "/" in i.filename}
        strip = ""
        if len(tops) == 1 and all("/" in i.filename for i in files) and tops != {"hosts"}:
            strip = tops.pop() + "/"
        infos = [(i, i.filename[len(strip):]) for i in files]
        infos = [(i, n) for i, n in infos if n != "README.txt"]
        if len(infos) > MAX_ZIP_FILES:
            raise ProfileError("the zip holds too many files")
        seen = set()
        for info, name in infos:
            # Host files are extracted on case-insensitive disks too, so names may not differ by case alone.
            if name.lower() in seen:
                raise ProfileError("the zip lists %s more than once" % name)
            seen.add(name.lower())
            match = re.fullmatch(r"hosts/([^/]+)\.profile", name)
            if name != "base.profile" and not (match and host_name_ok(match.group(1))):
                raise ProfileError("unexpected file in the zip: %s" % name)
            if info.file_size > MAX_BODY:
                raise ProfileError("%s is too large" % name)
            try:
                values = parse_profile(archive.read(info).decode("utf-8-sig"))
            except (ProfileError, UnicodeDecodeError) as exc:
                raise ProfileError("%s: %s" % (name, exc))
            except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
                raise ProfileError("%s cannot be read (corrupt, encrypted or unsupported zip)" % name)
            if match:
                hosts[match.group(1)] = values
            else:
                base = values
    if base is None:
        raise ProfileError("the zip has no base.profile")
    return base, hosts


# ------------------------------------------------------------- subprocess --
def _base_env():
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _probe(argv, timeout=20):
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=timeout, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _docker_group_stale():
    """True when this user is already in the docker group but the current shell predates it (the installer then re-runs itself under sg, no sudo)."""
    if not (shutil.which("docker") and shutil.which("sg") and _probe(["systemctl", "is-active", "--quiet", "docker"])):
        return False
    try:
        groups = subprocess.run(["id", "-nG", getpass.getuser()], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=5, check=False).stdout.decode().split()
    except (OSError, subprocess.SubprocessError):
        return False
    return "docker" in groups


def sudo_steps():
    """Prerequisite steps of startup.sh that would call sudo here, keyed by the SKIP_* flag that bypasses each.

    Only cheap probes: docker info and one python3 import. A venv is not created here; Debian and Ubuntu ship
    ensurepip, which a venv needs, in the python3-venv package, so importing it tells whether that package is there.
    """
    steps = {}
    if not (shutil.which("curl") and shutil.which("git")) or (
            shutil.which("apt-get") and not os.access("/etc/ssl/certs/ca-certificates.crt", os.R_OK)):
        steps["SKIP_BASE"] = "install base tools (curl, git, CA certificates)"
    if not _probe(["docker", "info"]) and not _docker_group_stale():
        steps["SKIP_DOCKER"] = "install or start Docker and add you to the docker group"
    if not _probe(["python3", "-c", "import venv, ensurepip, yaml"]):
        steps["SKIP_PYTHON"] = "install Python packages (python3-venv, PyYAML)"
    # startup.sh skips a step for any non-empty value, including 0.
    return {key: why for key, why in steps.items() if not os.environ.get(key)}


_SUDO_CACHE = {"at": 0.0, "steps": None}
_SUDO_CACHE_SECONDS = 60
_SUDO_CACHE_LOCK = threading.Lock()


def sudo_steps_cached():
    """sudo_steps() for repeated preflight requests; a finished run drops the cache because it may have installed something."""
    with _SUDO_CACHE_LOCK:
        if _SUDO_CACHE["steps"] is None or time.monotonic() - _SUDO_CACHE["at"] > _SUDO_CACHE_SECONDS:
            _SUDO_CACHE["steps"] = sudo_steps()
            _SUDO_CACHE["at"] = time.monotonic()
        return dict(_SUDO_CACHE["steps"])


def sudo_steps_forget():
    with _SUDO_CACHE_LOCK:
        _SUDO_CACHE["steps"] = None


AGENT_NAMES = {a for a in FIELD_BY_KEY["HARNESS_AGENT"]["choices"] if a}


def state_root(form_dirname=None):
    # The environment beats the form, as it does for the installer.
    dirname = os.environ.get("HARNESS_STATE_DIRNAME") or (form_dirname if DIRNAME_RE.match(form_dirname or "") else None)
    return os.path.join(os.path.expanduser("~"), dirname or ".agent-harness-install")


def deployment_state(form_dirname=None):
    """What this machine's state directory says is deployed: the host agents, OpenShell agents, or inference only."""
    root = state_root(form_dirname)
    state = {"agent": None, "host_agents": [], "openshell_agents": [], "inference": False}
    try:
        with open(os.path.join(root, "installed-agent"), encoding="utf-8") as handle:
            name = handle.read(64).strip()
        if name in AGENT_NAMES:
            state["agent"] = name
    except (OSError, ValueError):
        pass
    # installed-agent keeps only the last host install; host-agents lists every agent the installer put on the host.
    # A CLI of the same name is not proof: it may be an unrelated program, or left over from an uninstall.
    recorded = {state["agent"]} if state["agent"] else set()
    try:
        with open(os.path.join(root, "host-agents"), encoding="utf-8") as handle:
            recorded |= {line.strip() for line in handle.read(1024).splitlines()} & AGENT_NAMES
    except (OSError, ValueError):
        pass
    state["host_agents"] = sorted(recorded)
    for name in sorted(AGENT_NAMES):
        # profile.json is written before the image build; sandbox-pending is written before provider.json and
        # stays until the sandbox exists, so a failed create never looks installed.
        folder = os.path.join(root, "openshell", name)
        if (os.path.isfile(os.path.join(folder, "profile.json")) and os.path.isfile(os.path.join(folder, "provider.json"))
                and not os.path.lexists(os.path.join(folder, "sandbox-pending"))):
            state["openshell_agents"].append(name)
    # The installer writes 1 when it runs OVMS itself and 0 when it routes to an external endpoint.
    try:
        with open(os.path.join(root, "ovms-managed"), encoding="utf-8") as handle:
            state["inference"] = handle.read(8).strip() == "1"
    except (OSError, ValueError):
        pass
    return state


def _read_text(path, limit=256):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read(limit).strip()
    except OSError:
        return ""


def hardware(root=""):
    """The CPU and the Intel GPU and NPU nodes this machine offers, read from sysfs the way the installer finds them."""
    cpu = ""
    for line in _read_text(root + "/proc/cpuinfo", 16384).splitlines():
        if line.startswith("model name"):
            cpu = line.partition(":")[2].strip()
            break
    cpu = re.sub(r"\s+", " ", re.sub(r"\((?:R|TM)\)", "", cpu or platform.processor())).strip()

    def intel_nodes(sysfs, devdir):
        found = []
        for path in sorted(glob.glob(root + sysfs)):
            name = os.path.basename(path)
            if _read_text(path + "/device/vendor") == "0x8086" and os.path.exists("%s/dev/%s/%s" % (root, devdir, name)):
                found.append(name)
        return found

    return {
        "cpu": cpu,
        "gpus": len(intel_nodes("/sys/class/drm/renderD*", "dri")),
        "npus": len(intel_nodes("/sys/class/accel/accel*", "accel")),
        "detectable": sys.platform.startswith("linux") or bool(root),
    }


def preflight():
    info = {
        "python": "%d.%d.%d" % sys.version_info[:3],
        "platform": sys.platform,
        "root": ROOT,
        "bash": bool(shutil.which("bash")),
        "docker": bool(shutil.which("docker")),
        "sudo": bool(shutil.which("sudo")),
        "sudo_without_password": None,
        "is_root": hasattr(os, "geteuid") and os.geteuid() == 0,
        "deployment": deployment_state(),
        "env_overrides": sorted(k for k in FIELD_BY_KEY if k in os.environ),
        "hardware": hardware(),
    }
    if info["sudo"]:
        try:
            info["sudo_without_password"] = subprocess.run(
                ["sudo", "-n", "true"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=5, check=False,
            ).returncode == 0
        except (OSError, subprocess.SubprocessError):
            info["sudo_without_password"] = False
    info["sudo_steps"] = sudo_steps_cached() if info["sudo_without_password"] is False else {}
    return info


def _setting(values, key):
    """One setting as the installer sees it: the environment, then the profile, then the default."""
    return os.environ.get(key) or values.get(key) or FIELD_BY_KEY[key].get("default") or ""


def _advertised_host(values):
    # Mirrors resolve_advertised_host in state.sh: an explicit value, else the host saved by an earlier install.
    explicit = os.environ.get("HARNESS_ADVERTISED_HOST") or values.get("HARNESS_ADVERTISED_HOST")
    if explicit:
        return explicit
    try:
        with open(os.path.join(state_root(values.get("HARNESS_STATE_DIRNAME")), "advertised-host"), encoding="utf-8") as handle:
            saved = handle.read(256).strip()
        if saved and re.fullmatch(r"[A-Za-z0-9._:-]+", saved):
            return saved
    except (OSError, ValueError):
        pass
    return FIELD_BY_KEY["HARNESS_ADVERTISED_HOST"]["default"]


def run_result(action, status, values, lines):
    """What a finished run means for the person who started it: the outcome, a first error, and what was set up."""
    result = {"action": action, "outcome": status}
    if status == "failed":
        for line in lines:
            if line.startswith("[ERROR]"):
                result["error"] = line[len("[ERROR]"):].strip()[:300]
                break
    if status == "succeeded":
        # Status always exits 0, so its warnings are the only sign of a problem.
        warnings = sum(1 for line in lines if line.startswith("[WARN"))
        if warnings:
            result["warnings"] = warnings
    if status != "succeeded" or action not in ("install", "inference"):
        return result
    host = _advertised_host(values)
    if ":" in host and not host.startswith("["):
        host = "[%s]" % host
    external = _setting(values, "HARNESS_LLM_ROUTER_ENDPOINT")
    endpoints = [{"label": "Inference Router", "url": "http://%s:%s/v1" % (host, _setting(values, "HARNESS_IR_PORT"))}]
    if not external:
        endpoints.append({"label": "OpenVINO Model Server", "url": "http://%s:%s/v3" % (host, _setting(values, "HARNESS_OVMS_REST_PORT"))})
    if (_setting(values, "HARNESS_OBS_ENABLE") == "1" and _setting(values, "HARNESS_OBS_BACKEND") == "jaeger"
            and not _setting(values, "HARNESS_OBS_ENDPOINT")):
        endpoints.append({"label": "Jaeger UI", "url": "http://127.0.0.1:%s" % _setting(values, "HARNESS_JAEGER_UI_PORT"), "link": True})
    result["endpoints"] = endpoints
    model = _setting(values, "HARNESS_HF_MODEL") or _setting(values, "HARNESS_LLM_MODEL")
    if model:
        result["model"] = model
    if action == "install":
        result["agent"] = _setting(values, "HARNESS_AGENT")
        result["runtime"] = _setting(values, "HARNESS_RUNTIME")
    result["identity"] = deployment_identity(values)
    return result


# The settings that decide which deployment a run looks at: the state directory, the containers, the network, the
# published ports and the OpenShell gateway, besides the agent, the runtime and the model.
IDENTITY_KEYS = (
    "HARNESS_AGENT", "HARNESS_RUNTIME", "HARNESS_STATE_DIRNAME", "HARNESS_OVMS_CONTAINER", "HARNESS_BACKEND_NETWORK",
    "HARNESS_IR_CONTAINER", "HARNESS_OVMS_REST_PORT", "HARNESS_IR_PORT", "HARNESS_OPENSHELL_GATEWAY",
)


def deployment_identity(values):
    identity = {key: _setting(values, key) for key in IDENTITY_KEYS}
    identity["model"] = _setting(values, "HARNESS_HF_MODEL") or _setting(values, "HARNESS_LLM_MODEL")
    return identity


def deployment_matches(previous, values):
    """True when a status check with these settings looks at the deployment an earlier install result describes."""
    now = deployment_identity(values)
    before = previous.get("identity") or {}
    return all(before.get(key) == now[key] for key in now)


class Run:
    """One installer subprocess whose output is kept for SSE readers."""

    def __init__(self, run_id, action, argv, workdir=None, values=None):
        self.id = run_id
        self.action = action
        self.argv = argv
        self.workdir = workdir
        self.values = values or {}
        self.previous = None
        self.lines = []
        self.notices = []
        self.status = "running"
        self.code = None
        self.stopped = False
        self.truncated = False
        self.cond = threading.Condition()
        self.proc = None

    def start(self):
        self.proc = subprocess.Popen(
            self.argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            cwd=ROOT, env=_base_env(), start_new_session=True,
        )
        threading.Thread(target=self._pump, daemon=True).start()
        if self.stopped:
            # Stop arrived after the run was published but before the process existed.
            self._signal(signal.SIGTERM)

    def _append(self, line):
        with self.cond:
            if len(self.lines) >= MAX_LOG_LINES:
                if not self.truncated:
                    self.truncated = True
                    self.lines.append("[log truncated]")
                    self.cond.notify_all()
                return
            self.lines.append(line)
            for needle, notice in NOTICES:
                if needle in line and notice not in self.notices:
                    self.notices.append(notice)
            self.cond.notify_all()

    def _pump(self):
        for raw in iter(self.proc.stdout.readline, b""):
            text = ANSI_RE.sub("", raw.decode("utf-8", "replace").rstrip("\r\n"))
            self._append(text.rsplit("\r", 1)[-1][:MAX_LOG_LINE])
        code = self.proc.wait()
        self.proc.stdout.close()
        if self.workdir:
            shutil.rmtree(self.workdir, ignore_errors=True)
        sudo_steps_forget()
        with self.cond:
            self.code = code
            self.status = "stopped" if self.stopped else ("succeeded" if code == 0 else "failed")
            self.cond.notify_all()

    def read(self, start, timeout):
        """Returns (new lines, finished). Waits up to timeout for news."""
        with self.cond:
            if len(self.lines) <= start and self.status == "running":
                self.cond.wait(timeout)
            return self.lines[start:], self.status != "running"

    def stop(self, wait=0):
        with self.cond:
            if self.status != "running" or self.stopped:
                return
            self.stopped = True
        self._signal(signal.SIGTERM)
        if wait:
            # The process is about to exit, so a daemon timer would never fire its kill.
            with self.cond:
                self.cond.wait_for(lambda: self.status != "running", wait)
            self._kill_if_alive()
            return
        timer = threading.Timer(10, self._kill_if_alive)
        timer.daemon = True
        timer.start()

    def _kill_if_alive(self):
        if self.status == "running":
            self._signal(getattr(signal, "SIGKILL", signal.SIGTERM))

    def _signal(self, sig):
        proc = self.proc
        if proc is None:
            return
        try:
            if hasattr(os, "killpg"):
                os.killpg(proc.pid, sig)
            else:
                proc.send_signal(sig)
        except (OSError, ProcessLookupError):
            pass

    def summary(self):
        with self.cond:
            summary = {"id": self.id, "action": self.action, "status": self.status, "code": self.code, "notices": list(self.notices)}
            # A notice means the installer stopped early, so exit 0 is not a success to celebrate.
            if self.status != "running" and not self.notices:
                summary["result"] = run_result(self.action, self.status, self.values, self.lines)
                if self.previous and self.action == "status":
                    summary["result"]["deployment"] = self.previous
            return summary


class AppState:
    def __init__(self):
        self.token = secrets.token_urlsafe(32)
        self.token_used = False
        self.session = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.runs = {}
        self.current = None
        self.tmpdir = tempfile.mkdtemp(prefix="ahi-ui-")
        self.counter = 0
        self.shutdown = threading.Event()

    def claim_token(self, candidate):
        with self.lock:
            if self.token_used or not hmac.compare_digest(candidate.encode(), self.token.encode()):
                return False
            self.token_used = True
            return True

    def session_ok(self, candidate):
        return hmac.compare_digest(candidate.encode(), self.session.encode())

    def last_deployment(self):
        """The result of the latest install or inference run, if it succeeded and no uninstall removed it since.

        A failed or stopped setup may be half done, so a status check is not tied to it or to an older install.
        """
        for run in reversed(list(self.runs.values())):
            if run.status == "running":
                continue
            if run.action == "uninstall" and run.status == "succeeded":
                return None
            if run.action in ("install", "inference"):
                return run.summary().get("result") if run.status == "succeeded" else None
        return None

    def new_dir(self):
        with self.lock:
            self.counter += 1
            path = os.path.join(self.tmpdir, "job-%d" % self.counter)
        os.mkdir(path, 0o700)
        return path

    def cleanup(self):
        run = self.current
        if run is not None:
            run.stop(wait=10)
        shutil.rmtree(self.tmpdir, ignore_errors=True)


def write_profile_files(directory, base_text, host_text):
    paths = []
    for name, text in (("base.profile", base_text), ("host.profile", host_text)):
        if text is None:
            continue
        path = os.path.join(directory, name)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        paths.append(path)
    return paths


def config_args(paths):
    args = []
    for path in paths:
        args += ["--config", path]
    return args


def loader_effective(paths, labels):
    """Runs the real loader over the files; returns (ok, text). ok is None when the loader could not be started."""
    argv = ["bash", INSTALL_SCRIPT] + config_args(paths) + ["--print-config"]
    try:
        result = subprocess.run(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=_base_env(), cwd=ROOT, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "Could not run the profile loader: %s" % exc
    text = ANSI_RE.sub("", result.stdout.decode("utf-8", "replace"))
    for path, label in zip(paths, labels):
        text = text.replace(path, label)
    return result.returncode == 0, text.strip()


def host_name_ok(name):
    return isinstance(name, str) and bool(HOST_NAME_RE.match(name))


def read_profiles(payload):
    base = clean_values(payload.get("base"), "base")
    host = payload.get("host")
    host = None if host is None else clean_values(host, "host")
    return base, host


def preview(app, payload):
    base, host = read_profiles(payload)
    errors, host_errors, warnings = profile_issues(base, host)
    effective = effective_values(base, host)
    result = {
        "errors": errors, "host_errors": host_errors, "warnings": warnings,
        # Blocks an install and an export, not a status check or an uninstall.
        "install_error": "" if errors or host_errors else (install_issue(base, host) or ""),
        "base_text": "", "host_text": "", "effective": "", "loader_ok": None,
        "required": required_rules(effective),
        "missing": missing_required(effective),
        "models_dir": effective.get("HARNESS_MODELS_DIR") or FIELD_BY_KEY["HARNESS_MODELS_DIR"]["default"],
    }
    try:
        result["base_text"] = build_profile(base)
        if host is not None:
            result["host_text"] = build_profile(host, "Per-host overrides; an empty value removes a setting", override=True)
    except ProfileError as exc:
        result["errors"]["_"] = str(exc)
        return result
    if errors or host_errors:
        return result
    directory = app.new_dir()
    try:
        paths = write_profile_files(directory, result["base_text"], result["host_text"] if host is not None else None)
        labels = ["base", "host"][: len(paths)]
        result["loader_ok"], result["effective"] = loader_effective(paths, labels)
        if host is None:
            # With a single profile the origin comment adds nothing.
            result["effective"] = re.sub(r"  # base$", "", result["effective"], flags=re.MULTILINE)
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    return result


def build_export(payload):
    base = clean_values(payload.get("base"), "base")
    hosts = payload.get("hosts") or {}
    if not isinstance(hosts, dict):
        raise ProfileError("hosts must be an object")
    if len(hosts) > MAX_ZIP_FILES - 2:
        raise ProfileError("too many hosts for one zip (at most %d)" % (MAX_ZIP_FILES - 2))
    folded = [name.lower() for name in hosts if isinstance(name, str)]
    if len(set(folded)) != len(folded):
        raise ProfileError("host names must differ by more than upper and lower case")
    errors = profile_issues(base, None)[0]
    if errors:
        raise ProfileError("fix the base profile first: " + "; ".join("%s: %s" % kv for kv in errors.items()))
    require_filled(base, "base profile")
    message = install_issue(base, None)
    if message:
        raise ProfileError("base profile: " + message)
    buffer = io.BytesIO()
    commands = []
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("base.profile", build_profile(base))
        commands.append("./install.sh --config base.profile --non-interactive")
        for name, raw in hosts.items():
            if not host_name_ok(name):
                raise ProfileError("host name %r: use letters, digits, '.', '_' and '-'" % (name,))
            values = clean_values(raw, "host " + name)
            errors, host_errors, _ = profile_issues(base, values)
            host_errors = {**errors, **host_errors}
            if host_errors:
                raise ProfileError("host %s: %s" % (name, "; ".join("%s: %s" % kv for kv in host_errors.items())))
            require_filled(effective_values(base, values), "host %s" % name)
            message = install_issue(base, values)
            if message:
                raise ProfileError("host %s: %s" % (name, message))
            archive.writestr(
                "hosts/%s.profile" % name,
                build_profile(values, "Per-host overrides for " + name + "; an empty value removes a setting", override=True),
            )
            commands.append("./install.sh --config base.profile --config hosts/%s.profile --non-interactive" % name)
        archive.writestr(
            "README.txt",
            "Deployment profiles for agent-harness-install.\n\n"
            "Copy base.profile (and the host's file under hosts/) to the target host, then from a checkout run:\n\n  "
            + "\n  ".join(commands)
            + "\n\nWithout a checkout, set HARNESS_INSTALL_REPO and HARNESS_INSTALL_REF and pipe the bootstrap\n"
            "install.sh to bash -s -- with the same arguments.\n"
            "Remove a deployment with ./uninstall.sh --config <same files> --yes.\n"
            "Secrets (tokens, API keys) are never stored in profiles; export them in the environment.\n"
            "Keep profile files owned by you, and run chmod 600 on them after copying (unzip can leave them group-writable);\n"
            "the installer refuses a profile that its group or others can write.\n",
        )
    return buffer.getvalue()


def build_run(app, payload):
    action = payload.get("action")
    if action not in ("install", "inference", "status", "uninstall"):
        raise ProfileError("unknown action")
    base, host = read_profiles(payload)
    errors, host_errors, _ = profile_issues(base, host)
    if errors or host_errors:
        raise ProfileError("fix the profile first: " + "; ".join("%s: %s" % kv for kv in {**errors, **host_errors}.items()))
    options = payload.get("options") or {}
    if not isinstance(options, dict):
        raise ProfileError("options must be an object")
    if action in ("install", "inference"):
        require_filled(effective_values(base, host), "cannot %s" % action)
    if action == "install":
        message = install_issue(base, host)
        if message:
            raise ProfileError("cannot install: " + message)
    if action == "uninstall" and options.get("confirm") != "uninstall":
        raise ProfileError("type 'uninstall' to confirm")
    directory = app.new_dir()
    try:
        base_text = build_profile(base)
        host_text = build_profile(host, "Per-host overrides", override=True) if host is not None else None
        paths = write_profile_files(directory, base_text, host_text)
        ok, text = loader_effective(paths, ["base", "host"][: len(paths)])
        if not ok:
            raise ProfileError(text or "the installer rejected the profile")
        if action == "uninstall":
            openshell = (effective_values(base, host).get("HARNESS_RUNTIME") or "host") == "openshell"
            harness = options.get("harness") or ""
            if harness not in ("", *FIELD_BY_KEY["HARNESS_AGENT"]["choices"]):
                raise ProfileError("unknown agent to remove")
            if options.get("sandbox_only") and not openshell:
                raise ProfileError("--sandbox-only needs the openshell runtime")
            if options.get("keep_agent_data") and openshell:
                raise ProfileError("--keep-agent-data cannot keep an OpenShell sandbox's data; back it up first")
            argv = ["bash", UNINSTALL_SCRIPT] + config_args(paths) + ["--yes"]
            # Models are kept unless the caller explicitly turns that off.
            argv.append("--delete-models" if options.get("keep_models") is False else "--keep-models")
            if options.get("keep_agent_data"):
                argv.append("--keep-agent-data")
            if options.get("sandbox_only"):
                argv.append("--sandbox-only")
            if harness:
                argv += ["--harness", harness]
        else:
            argv = ["bash", INSTALL_SCRIPT] + config_args(paths) + ["--non-interactive"]
            if action != "install":
                argv.append(action)
    except BaseException:
        # A rejected profile must not leave its job directory (and the profile text) behind.
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return action, argv, directory, effective_values(base, host)


# ----------------------------------------------------------------- server --
class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "AHI-UI"
    sys_version = ""

    def log_message(self, fmt, *args):  # the login URL carries the token
        pass

    @property
    def app(self):
        return self.server.app

    # -- helpers
    def _security_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; "
            "form-action 'none'; frame-ancestors 'none'",
        )

    def _send(self, status, body, content_type, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._security_headers()
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status=200):
        self._send(status, json.dumps(obj).encode(), "application/json")

    def _error(self, status, message):
        self._json({"error": message}, status)

    def _host_ok(self):
        host = self.headers.get("Host", "")
        try:
            name = urllib.parse.urlsplit("//" + host).hostname
        except ValueError:
            return False
        return name in ALLOWED_HOSTS

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        return origin is not None and origin == "http://" + self.headers.get("Host", "")

    def _authed(self):
        cookie = http.cookies.SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except http.cookies.CookieError:
            return False
        morsel = cookie.get("ahi_session")
        return morsel is not None and self.app.session_ok(morsel.value)

    def _read_raw(self):
        # Unread request bytes would turn an early 4xx into a connection reset for the client.
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return ProfileError("bad Content-Length")
        if length < 0 or length > MAX_BODY:
            return ProfileError("request body too large")
        return self.rfile.read(length)

    def _body(self):
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            raise ProfileError("expected application/json")
        if isinstance(self._raw, ProfileError):
            raise self._raw
        try:
            data = json.loads(self._raw or b"{}")
        except ValueError:
            raise ProfileError("invalid JSON")
        if not isinstance(data, dict):
            raise ProfileError("expected a JSON object")
        return data

    # -- routing
    def do_GET(self):
        if not self._host_ok():
            return self._error(403, "unexpected Host header")
        url = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(url.query)
        if url.path == "/" and "token" in query:
            if self._authed():
                return self._send(303, b"", "text/plain", {"Location": "/"})
            if self.app.claim_token(query["token"][0]):
                cookie = "ahi_session=%s; HttpOnly; SameSite=Strict; Path=/" % self.app.session
                return self._send(303, b"", "text/plain", {"Location": "/", "Set-Cookie": cookie})
            return self._send(403, b"This login link was already used or is wrong. Restart `./install.sh ui` for a new one.\n", "text/plain")
        if not self._authed():
            return self._send(401, b"Open the login URL printed by `./install.sh ui`.\n", "text/plain")
        if url.path in STATIC_FILES:
            name, content_type = STATIC_FILES[url.path]
            with open(os.path.join(STATIC_DIR, name), "rb") as handle:
                return self._send(200, handle.read(), content_type)
        if url.path == "/api/schema":
            return self._json(schema_payload())
        if url.path == "/api/preflight":
            return self._json(preflight())
        if url.path == "/api/deployment":
            return self._json(deployment_state(query.get("state_dirname", [""])[0]))
        if url.path == "/api/runs/current":
            return self._json(self.app.current.summary() if self.app.current else None)
        match = re.fullmatch(r"/api/runs/(\d+)/events", url.path)
        if match:
            return self._events(match.group(1), query)
        return self._error(404, "not found")

    def do_POST(self):
        self._raw = self._read_raw()
        if not self._host_ok():
            return self._error(403, "unexpected Host header")
        if not self._authed():
            return self._error(401, "not logged in")
        if not self._origin_ok():
            return self._error(403, "cross-origin request refused")
        url = urllib.parse.urlsplit(self.path)
        try:
            payload = self._body()
            if url.path == "/api/preview":
                return self._json(preview(self.app, payload))
            if url.path == "/api/parse":
                if isinstance(payload.get("zip"), str):
                    base, hosts = parse_profile_zip(payload["zip"])
                    return self._json({"base": base, "hosts": hosts})
                text = payload.get("text")
                if not isinstance(text, str) or len(text) > MAX_BODY:
                    raise ProfileError("text is required")
                return self._json({"values": parse_profile(text)})
            if url.path == "/api/export":
                return self._send(
                    200, build_export(payload), "application/zip",
                    {"Content-Disposition": 'attachment; filename="agent-harness-profiles.zip"'},
                )
            if url.path == "/api/run":
                return self._start_run(payload)
            match = re.fullmatch(r"/api/runs/(\d+)/stop", url.path)
            if match:
                run = self.app.runs.get(match.group(1))
                if run is None:
                    return self._error(404, "unknown run")
                run.stop()
                return self._json(run.summary())
            if url.path == "/api/shutdown":
                self._json({"ok": True})
                self.app.shutdown.set()
                return None
        except ProfileError as exc:
            return self._error(400, str(exc))
        return self._error(404, "not found")

    def _start_run(self, payload):
        app = self.app
        with app.lock:
            if app.current is not None and app.current.status == "running":
                return self._error(409, "another run is still in progress")
        action, argv, workdir, values = build_run(app, payload)
        with app.lock:
            if app.current is not None and app.current.status == "running":
                shutil.rmtree(workdir, ignore_errors=True)
                return self._error(409, "another run is still in progress")
            run_id = str(len(app.runs) + 1)
            run = Run(run_id, action, argv, workdir, values)
            if action == "status":
                previous = app.last_deployment()
                run.previous = previous if previous and deployment_matches(previous, values) else None
            app.runs[run_id] = run
            app.current = run
        try:
            run.start()
        except OSError as exc:
            shutil.rmtree(workdir, ignore_errors=True)
            run.status = "failed"
            return self._error(500, "could not start: %s" % exc)
        return self._json(run.summary())

    def _events(self, run_id, query):
        run = self.app.runs.get(run_id)
        if run is None:
            return self._error(404, "unknown run")
        try:
            index = max(0, int(query.get("from", ["0"])[0]))
        except ValueError:
            index = 0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self._security_headers()
        self.end_headers()
        try:
            while True:
                lines, finished = run.read(index, 15)
                for line in lines:
                    self.wfile.write(("data: %s\n\n" % json.dumps(line)).encode())
                    index += 1
                if finished and not run.lines[index:]:
                    self.wfile.write(("event: done\ndata: %s\n\n" % json.dumps(run.summary())).encode())
                    self.wfile.flush()
                    return
                if not lines:
                    self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
        except OSError:
            return


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets another process share a live port; on POSIX it only skips TIME_WAIT after a restart.
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, address, app):
        self.app = app
        super().__init__(address, Handler)


def tunnel_command(port):
    # SSH_CONNECTION's third field is the address the client reached, which resolves from the laptop; the hostname may not.
    fields = os.environ.get("SSH_CONNECTION", "").split()
    host = fields[2] if len(fields) == 4 else socket.gethostname()
    try:
        user = getpass.getuser()
    except (KeyError, OSError):
        user = "<user>"
    return "ssh -N -L %d:127.0.0.1:%d %s@%s" % (port, port, user, host)


def should_open_browser():
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return False
    return sys.platform in ("darwin", "win32") or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="install.sh ui",
        description="Local web UI for building and running agent-harness-install deployment profiles.",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="loopback port (default %(default)s; 0 picks a free one)")
    parser.add_argument("--no-browser", action="store_true", help="only print the URL")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    return args


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    app = AppState()
    try:
        server = Server(("127.0.0.1", args.port), app)
    except OSError as exc:
        app.cleanup()
        print("Could not listen on 127.0.0.1:%d (%s). Try --port 0." % (args.port, exc), file=sys.stderr)
        return 1
    port = server.server_address[1]
    url = "http://127.0.0.1:%d/?token=%s" % (port, app.token)
    print("agent-harness-install UI (loopback only). Open this single-use link:\n\n  %s\n" % url)
    print("From another machine, run this on that machine first (use an address it can reach):\n\n  %s\n" % tunnel_command(port))
    print("then open the link above in your local browser. Press Ctrl-C to stop.\n", flush=True)
    if not args.no_browser and should_open_browser():
        webbrowser.open(url)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        while not app.shutdown.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        app.cleanup()
    return 0


if __name__ == "__main__":
    sys.exit(main())
