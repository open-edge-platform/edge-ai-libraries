# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Central configuration for the vLLM benchmark harness."""
import os
import sys
import time as _time


def dbg(msg):
    """Emit a timestamped ``[DEBUG]`` trace line to stderr.

    Enabled by default; set ``BENCH_DEBUG=0`` to silence. Used to pinpoint
    exactly which harness section is executing when a run hangs the host."""
    if os.environ.get("BENCH_DEBUG", "1") not in ("0", "false", "False", ""):
        sys.stderr.write(f"[DEBUG {_time.strftime('%H:%M:%S')}] {msg}\n")
        sys.stderr.flush()

# --- Target endpoint ---------------------------------------------------------
BASE_URL = os.environ.get("BENCH_BASE_URL", "http://localhost:8000/v1")
MODEL = os.environ.get("BENCH_MODEL", "Qwen3.6-35B-A3B")

# --- Sampling (requirements.md §337) -----------------------------------------
TEMPERATURE = 0.0
TOP_P = 1.0
DEFAULT_MAX_TOKENS = 512
STREAM = True
# Count reasoning-model output (`reasoning_content` deltas) toward availability,
# TTFT and fallback token accounting. Default on; set BENCH_COUNT_REASONING=0 to
# restore content-only behavior (byte-for-byte identical for non-reasoning models).
COUNT_REASONING = os.environ.get(
    "BENCH_COUNT_REASONING", "1") not in ("0", "false", "False", "")

# --- Latency matrix (§3-5, §348-358) -----------------------------------------
# Input length buckets (approx target input tokens) x output token caps.
INPUT_BUCKETS = ["short", "medium", "long"]     # ~128 / ~512 / ~2048 input tokens
OUTPUT_CAPS = [128, 512, 1024]
LATENCY_REPS = int(os.environ.get("BENCH_LATENCY_REPS", "5"))

# --- Throughput sweep (§153) -------------------------------------------------
# Capped at 16 by default (env-overridable). Master's original 32/64/128 levels
# saturated the Arc KV-cache and wedged the i915/Xe driver -> host reboot.
CONCURRENCY_LEVELS = [
    int(x) for x in os.environ.get(
        "BENCH_CONCURRENCY_LEVELS", "1 2 4 8 16 32 64").split()]
REQUESTS_PER_LEVEL = int(os.environ.get("BENCH_REQS_PER_LEVEL", "20"))
THROUGHPUT_MAX_TOKENS = int(os.environ.get("BENCH_THROUGHPUT_MAX_TOKENS", "128"))
# Idle gap between concurrency levels so the GPU driver settles (mirrors the
# inter-batch gaps bench.sh leaves). Seconds.
THROUGHPUT_LEVEL_COOLDOWN_SEC = float(
    os.environ.get("BENCH_THROUGHPUT_LEVEL_COOLDOWN_SEC", "5"))
dbg(f"config loaded: CONCURRENCY_LEVELS={CONCURRENCY_LEVELS} "
    f"REQUESTS_PER_LEVEL={REQUESTS_PER_LEVEL} "
    f"THROUGHPUT_MAX_TOKENS={THROUGHPUT_MAX_TOKENS} "
    f"THROUGHPUT_LEVEL_COOLDOWN_SEC={THROUGHPUT_LEVEL_COOLDOWN_SEC}")

# --- Resource / power sampling ----------------------------------------------
SAMPLE_INTERVAL_SEC = 0.5
IDLE_BASELINE_SEC = int(os.environ.get("BENCH_IDLE_SEC", "30"))
RAPL_BASE = "/sys/class/powercap"
THERMAL_BASE = "/sys/class/thermal"

# --- One-shot system metrics (parity with bench.sh; collected OUTSIDE the -----
#     concurrency sweep, never by polling the GPU under saturation) -----------
# Container hosting the vLLM server, used to read launch args (KV block size /
# max-model-len) and startup logs (model load time).
CONTAINER_RUNTIME = os.environ.get("BENCH_CONTAINER_RUNTIME", "auto")  # auto|docker|podman
VLLM_CONTAINER = os.environ.get("BENCH_VLLM_CONTAINER", "vllm")
# Where model weights live on disk (for model size). dir = MODEL_DIR/<model>.
MODEL_DIR = os.environ.get(
    "BENCH_MODEL_DIR", os.path.expanduser("~/models/huggingface"))
# Intel GPU telemetry CLI.
XPU_SMI = os.environ.get("BENCH_XPU_SMI", "xpu-smi")
# GPU-power-under-load: a single long request sampled a few times by xpu-smi.
GPU_LOAD_MAX_TOKENS = int(os.environ.get("BENCH_GPU_LOAD_TOKENS", "1000"))
GPU_LOAD_SAMPLES = int(os.environ.get("BENCH_GPU_LOAD_SAMPLES", "8"))
GPU_LOAD_RAMP_SEC = float(os.environ.get("BENCH_GPU_LOAD_RAMP_SEC", "3"))
GPU_LOAD_PROMPT = os.environ.get(
    "BENCH_GPU_LOAD_PROMPT",
    "Explain in detail what edge AI inference is and why it matters for IoT "
    "deployments. Include three specific use cases.")

# --- Networking --------------------------------------------------------------
REQUEST_TIMEOUT_SEC = int(os.environ.get("BENCH_TIMEOUT", "600"))

# --- Output paths ------------------------------------------------------------
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS_JSON = os.environ.get("BENCH_RESULTS_JSON", os.path.join(ROOT, "results.json"))
REPORT_MD = os.environ.get("BENCH_REPORT_MD", os.path.join(ROOT, "report.md"))
