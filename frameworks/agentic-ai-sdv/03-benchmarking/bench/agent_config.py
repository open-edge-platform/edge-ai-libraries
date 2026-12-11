# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Configuration for Tier 2 agent E2E benchmark (Hermes gateway)."""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

GATEWAY_BASE = os.environ.get(
    "BENCH_AGENT_GATEWAY_URL", "http://127.0.0.1:3001/v1"
).rstrip("/")
if not GATEWAY_BASE.endswith("/v1"):
    GATEWAY_BASE = GATEWAY_BASE + "/v1"
GATEWAY_ORIGIN = GATEWAY_BASE[:-3]

API_KEY = os.environ.get("BENCH_AGENT_API_KEY", "")
MODEL = os.environ.get("BENCH_AGENT_MODEL", "")

TIMEOUT_SEC = int(os.environ.get("BENCH_AGENT_TIMEOUT", "900"))
# Max silence between SSE chunks; agent tool loops can otherwise run until total timeout.
SOCK_READ_SEC = int(os.environ.get("BENCH_AGENT_SOCK_READ_SEC", "120"))
COOLDOWN_SEC = float(os.environ.get("BENCH_AGENT_COOLDOWN_SEC", "10"))
DEFAULT_REPS = int(os.environ.get("BENCH_AGENT_REPS", "1"))
# Per-run fixture setup hook (e.g. rebuild the code_repair git repo).
SETUP_TIMEOUT_SEC = int(os.environ.get("BENCH_AGENT_SETUP_TIMEOUT", "120"))

RESULTS_JSON = os.environ.get(
    "BENCH_AGENT_RESULTS_JSON", os.path.join(ROOT, "agent_results.json")
)
REPORT_MD = os.environ.get(
    "BENCH_AGENT_REPORT_MD", os.path.join(ROOT, "agent_report.md")
)

DEFAULT_CONFIG = os.environ.get(
    "BENCH_AGENT_CONFIG", os.path.join(ROOT, "agent_bench.yaml")
)

WRITE_ON_PREFLIGHT_FAIL = os.environ.get(
    "BENCH_AGENT_WRITE_ON_PREFLIGHT_FAIL", "1"
) in ("1", "true", "True")

VALIDATE_AFTER_RUN = os.environ.get("BENCH_AGENT_VALIDATE", "0") in (
    "1",
    "true",
    "True",
)

# Save assistant (and prompt) text per matrix run for manual review — not scored.
SAVE_RESPONSE = os.environ.get("BENCH_AGENT_SAVE_RESPONSE", "1") in (
    "1",
    "true",
    "True",
)
RESPONSE_ARTIFACTS_ROOT = os.environ.get(
    "BENCH_AGENT_RESPONSE_DIR", os.path.join(ROOT, "runs", "agent")
)
