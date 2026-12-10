# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""One-shot host/system metrics (parity with ~/bench/bench.sh).

These complement the async latency/throughput measurements with the extra
figures bench.sh reports: CPU temperature, Intel GPU power (idle + under load,
per device), free memory, paging activity, model size on disk, KV-cache block
geometry, and container-log-derived model load time.

Design rules (deliberate, learned the hard way on this Intel Arc host):
  * Every reading is ONE-SHOT and taken OUTSIDE the concurrency sweep. In
    particular GPU power is measured exactly like bench.sh does — by firing a
    single long request and sampling ``xpu-smi`` a handful of times during that
    one stream — NOT by polling the GPU driver while many requests saturate it.
    Sampling xpu-smi during high concurrency is avoided entirely here.
  * Every function is defensive: on any error / missing tool it returns None
    (or a null-filled structure) and never raises, so it can never break or
    stall the main benchmark run.
  * External commands run with hard timeouts.
"""
import os
import re
import glob
import json
import time
import shutil
import threading
import subprocess  # nosec B404 # required for local GPU and container telemetry
import urllib.request

from . import config
from . import xpu_compat


# --- small process helper ----------------------------------------------------

def _run(cmd, timeout):
    """Run a command, return stdout text or None on any failure/timeout."""
    try:
        return subprocess.check_output(  # nosec B603 # internal telemetry argv and operator-selected tools; no shell
            cmd, text=True, timeout=timeout, stderr=subprocess.DEVNULL)
    except Exception:  # noqa: BLE001 - best-effort telemetry, never fatal
        return None


def _container_runtime():
    """Return the configured container runtime if available (docker/podman)."""
    rt = getattr(config, "CONTAINER_RUNTIME", "auto")
    candidates = [rt] if rt and rt != "auto" else ["docker", "podman"]
    for c in candidates:
        if shutil.which(c):
            return c
    return None


# --- CPU temperature ---------------------------------------------------------

def cpu_temp_c():
    """Max temperature (C) across all thermal zones, or None if unreadable.
    Mirrors bench.sh get_cpu_temp_celsius."""
    base = getattr(config, "THERMAL_BASE", "/sys/class/thermal")
    max_c = None
    for path in glob.glob(os.path.join(base, "thermal_zone*/temp")):
        try:
            with open(path) as f:
                milli = int(f.read().strip())
        except (OSError, ValueError):
            continue
        c = milli / 1000.0
        if c > 0 and (max_c is None or c > max_c):
            max_c = c
    return round(max_c, 1) if max_c is not None else None


# --- Intel GPU power via xpu-smi ---------------------------------------------

def xpu_available():
    return shutil.which(getattr(config, "XPU_SMI", "xpu-smi")) is not None


def _parse_xpu_dump(text):
    """Parse `xpu-smi dump` CSV. Returns (per_ts_sum_list, {dev: [watts...]}).

    Format: 'Timestamp, DeviceId, GPU Power (W)'. Rows sharing a timestamp are
    summed across devices for the total; per-device lists are kept for GPU0/GPU1
    breakdown."""
    by_ts, per_dev = {}, {}
    for line in (text or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3 or parts[0].lower().startswith("timestamp"):
            continue
        try:
            ts, dev, watts = parts[0], int(parts[1]), float(parts[2])
        except (ValueError, IndexError):
            continue
        if watts <= 0:
            continue
        # Devices are sampled in separate xpu-smi invocations now, so their
        # timestamps never match exactly — bucket by whole second before
        # summing across devices.
        sec = ts.split(".")[0]
        by_ts[sec] = by_ts.get(sec, 0.0) + watts
        per_dev.setdefault(dev, []).append(watts)
    return list(by_ts.values()), per_dev


def gpu_power_idle_w():
    """Instantaneous sum of GPU power across all devices (single dump).
    Mirrors bench.sh get_gpu_power_watts. None if xpu-smi unavailable."""
    if not xpu_available():
        return None
    # Ask for several samples: xpu-smi derives power from an energy delta, so
    # the first reading right after start-up is unreliably low.
    out = xpu_compat.dump(config.XPU_SMI, "1", 4, timeout=30)
    sums, _ = _parse_xpu_dump(out)
    # Take the highest round rather than the first: xpu-smi reports a near-zero
    # energy delta for the first sample after start-up on some devices, which
    # would badly understate idle draw.
    return round(max(sums), 2) if sums else None


def _fire_long_request(model, max_tokens):
    """Blocking single chat completion (no streaming) used only to load the
    GPUs while we sample power. Errors are swallowed."""
    url = f"{config.BASE_URL}/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": config.GPU_LOAD_PROMPT}],
        "max_tokens": max_tokens,
        "temperature": 0,
        "ignore_eos": True,
    }
    data = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    # Bypass any proxy for the local endpoint.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        opener.open(req, timeout=config.REQUEST_TIMEOUT_SEC).read()
    except Exception:  # noqa: BLE001  # nosec B110
        # Best-effort background load must not interrupt power sampling.
        pass


def gpu_power_under_load(model):
    """Fire ONE long sustained request and sample xpu-smi during it, returning
    per-device + summed power under active inference. Mirrors bench.sh
    measure_gpu_power_under_load. Returns a null-filled dict if xpu-smi is
    unavailable.

    This is a single-stream measurement — it never runs concurrent load, so it
    cannot reproduce the concurrency-sweep saturation."""
    config.dbg(f"system_metrics.gpu_power_under_load ENTER model={model} "
               f"(single-stream, {config.GPU_LOAD_SAMPLES} samples)")
    null = {"avg_w": None, "peak_w": None, "gpu0_w": None, "gpu1_w": None,
            "per_device_w": {}, "both_gpus_active": None}
    if not xpu_available():
        config.dbg("system_metrics.gpu_power_under_load SKIP: xpu-smi unavailable")
        return null

    config.dbg("system_metrics.gpu_power_under_load firing single long request")
    t = threading.Thread(
        target=_fire_long_request,
        args=(model, config.GPU_LOAD_MAX_TOKENS), daemon=True)
    t.start()
    time.sleep(config.GPU_LOAD_RAMP_SEC)  # let generation ramp to steady state
    config.dbg("system_metrics.gpu_power_under_load sampling xpu-smi")
    out = xpu_compat.dump(config.XPU_SMI, "1", config.GPU_LOAD_SAMPLES,
                          timeout=config.GPU_LOAD_SAMPLES + 25)
    t.join(timeout=config.REQUEST_TIMEOUT_SEC)
    config.dbg("system_metrics.gpu_power_under_load request thread joined")

    sums, per_dev = _parse_xpu_dump(out)
    if not sums:
        config.dbg("system_metrics.gpu_power_under_load EXIT: no samples parsed")
        return null
    peak = max(sums)
    # Focus the average on the loaded portion (>= 60% of peak), like bench.sh.
    loaded = [v for v in sums if v >= 0.6 * peak] or sums
    dev_avg = {str(d): round(sum(v) / len(v), 2) for d, v in sorted(per_dev.items())}
    g0 = per_dev.get(0)
    g1 = per_dev.get(1)
    g0_avg = round(sum(g0) / len(g0), 2) if g0 else None
    g1_avg = round(sum(g1) / len(g1), 2) if g1 else None
    both = None
    if g0_avg is not None and g1_avg is not None:
        both = g0_avg > 60 and g1_avg > 60
    config.dbg(f"system_metrics.gpu_power_under_load EXIT avg={round(sum(loaded)/len(loaded),2)}W "
               f"peak={round(peak,2)}W gpu0={g0_avg} gpu1={g1_avg}")
    return {
        "avg_w": round(sum(loaded) / len(loaded), 2),
        "peak_w": round(peak, 2),
        "gpu0_w": g0_avg,
        "gpu1_w": g1_avg,
        "per_device_w": dev_avg,
        "both_gpus_active": both,
    }


# --- memory / paging ---------------------------------------------------------

def memory_free_gb():
    """Free (available) memory in GiB from /proc/meminfo. Mirrors bench.sh
    get_memory_free_gb (which reads `free` column 7 = available)."""
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    kb = int(line.split()[1])
                    return round(kb / (1024 * 1024), 2)
    except (OSError, ValueError, IndexError):
        return None
    return None


def paging_mbs():
    """Swap in+out throughput in MB/s via `vmstat 1 3` (last sample). Mirrors
    bench.sh get_paging_mbs. None if vmstat unavailable."""
    if not shutil.which("vmstat"):
        return None
    out = _run(["vmstat", "1", "3"], timeout=10)
    if not out:
        return None
    lines = [ln for ln in out.splitlines() if ln.strip()]
    if len(lines) < 4:
        return None
    cols = lines[-1].split()
    try:
        si, so = float(cols[6]), float(cols[7])  # KB/s
    except (ValueError, IndexError):
        return None
    return round((si + so) / 1024.0, 3)


# --- model size on disk ------------------------------------------------------

def model_size_gb(model=None):
    """Size of the model directory in GiB via `du -sb`. Mirrors bench.sh
    get_model_size_gb. None if the directory is missing/unreadable."""
    model = model or config.MODEL
    path = os.path.join(config.MODEL_DIR, model)
    if not os.path.isdir(path):
        return None
    out = _run(["du", "-sb", path], timeout=120)
    if not out:
        return None
    try:
        return round(int(out.split()[0]) / (1024 ** 3), 1)
    except (ValueError, IndexError):
        return None


# --- KV cache geometry (from container args) ---------------------------------

def _container_args():
    rt = _container_runtime()
    if not rt:
        return None
    out = _run([rt, "inspect", config.VLLM_CONTAINER,
                "--format", "{{json .Args}}"], timeout=15)
    if not out:
        return None
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return None


def _arg_value(args, flag):
    """Return the value following `flag` in a container arg list, or None."""
    if not args:
        return None
    for i, a in enumerate(args):
        if a == flag and i + 1 < len(args):
            return args[i + 1]
    return None


def kv_cache_info():
    """max_model_len, block_size and derived max_kv_cache_blocks, read from the
    vLLM container's launch args (mirrors bench.sh get_kv_cache_blocks, which
    hardcodes block_size=64). Falls back to env overrides. Missing pieces are
    reported as None."""
    args = _container_args()
    max_len = _arg_value(args, "--max-model-len")
    block = _arg_value(args, "--block-size") or os.environ.get("BENCH_KV_BLOCK_SIZE")
    info = {"max_model_len": None, "block_size": None, "max_kv_cache_blocks": None}
    try:
        if max_len is not None:
            info["max_model_len"] = int(max_len)
    except ValueError:
        # Invalid optional container arguments leave the corresponding metric unavailable.
        pass
    try:
        if block is not None:
            info["block_size"] = int(block)
    except ValueError:
        # Invalid optional container arguments leave the corresponding metric unavailable.
        pass
    if info["max_model_len"] and info["block_size"]:
        info["max_kv_cache_blocks"] = info["max_model_len"] // info["block_size"]
    return info


# --- model load time (from container logs) -----------------------------------

def model_load_time():
    """Parse the vLLM container logs for the load-time figures it prints.

    bench.sh tries to diff two log timestamps, but this image's log lines carry
    the timestamp mid-line, so that approach fails here. Instead we read the
    explicit values vLLM logs:
      * 'Loading weights took X seconds'
      * 'Model loading took ... and X seconds'   <- primary load-time metric
      * 'init engine ... took X s'

    Returns a dict; `model_load_time_sec` is the primary figure (the full model
    load) or None if the logs are unavailable."""
    out = {"model_load_time_sec": None, "weights_load_sec": None,
           "init_engine_sec": None, "source": "container logs"}
    rt = _container_runtime()
    if not rt:
        out["source"] = "no container runtime"
        return out
    # docker logs writes to stderr; capture both streams in one call.
    try:
        proc = subprocess.run(  # nosec B603 # operator-selected container runtime and container name; no shell
            [rt, "logs", config.VLLM_CONTAINER], timeout=30,
            capture_output=True, text=True)
        logs = (proc.stdout or "") + (proc.stderr or "")
    except Exception:  # noqa: BLE001
        logs = None
    if not logs:
        return out
    text = logs or ""

    m = re.search(r"Model loading took .*?and ([\d.]+) seconds", text)
    if m:
        out["model_load_time_sec"] = round(float(m.group(1)), 2)
    m = re.search(r"Loading weights took ([\d.]+) seconds", text)
    if m:
        out["weights_load_sec"] = round(float(m.group(1)), 2)
    m = re.search(r"init engine.*?took ([\d.]+) s", text)
    if m:
        out["init_engine_sec"] = round(float(m.group(1)), 2)
    # Fall back to weights-load time if the combined figure wasn't present.
    if out["model_load_time_sec"] is None and out["weights_load_sec"] is not None:
        out["model_load_time_sec"] = out["weights_load_sec"]
    return out


# --- convenience: collect everything one-shot --------------------------------

def collect(model=None, want_gpu_load=True):
    """Gather every one-shot metric. Safe to call once, outside the sweep."""
    model = model or config.MODEL
    config.dbg(f"system_metrics.collect ENTER model={model} want_gpu_load={want_gpu_load}")

    config.dbg("system_metrics.collect -> cpu_temp_c")
    cpu_temp = cpu_temp_c()
    config.dbg(f"system_metrics.collect    cpu_temp_c={cpu_temp}")

    config.dbg("system_metrics.collect -> memory_free_gb")
    mem_free = memory_free_gb()
    config.dbg(f"system_metrics.collect    memory_free_gb={mem_free}")

    config.dbg("system_metrics.collect -> paging_mbs")
    paging = paging_mbs()
    config.dbg(f"system_metrics.collect    paging_activity_mbs={paging}")

    config.dbg("system_metrics.collect -> model_size_gb")
    msize = model_size_gb(model)
    config.dbg(f"system_metrics.collect    model_size_gb={msize}")

    config.dbg("system_metrics.collect -> kv_cache_info")
    kv = kv_cache_info()
    config.dbg(f"system_metrics.collect    kv_cache={kv}")

    config.dbg("system_metrics.collect -> model_load_time")
    load = model_load_time()
    config.dbg(f"system_metrics.collect    load_time={load}")

    config.dbg("system_metrics.collect -> gpu_power_idle_w")
    gpu_idle = gpu_power_idle_w()
    config.dbg(f"system_metrics.collect    gpu_power_idle_w={gpu_idle}")

    if want_gpu_load:
        gpu_load = gpu_power_under_load(model)
    else:
        config.dbg("system_metrics.collect SKIP gpu_power_under_load (want_gpu_load=False)")
        gpu_load = {
            "avg_w": None, "peak_w": None, "gpu0_w": None, "gpu1_w": None,
            "per_device_w": {}, "both_gpus_active": None}

    config.dbg("system_metrics.collect EXIT")
    return {
        "cpu_temp_c": cpu_temp,
        "memory_free_gb": mem_free,
        "paging_activity_mbs": paging,
        "model_size_gb": msize,
        "kv_cache": kv,
        "load_time": load,
        "gpu_power_idle_w": gpu_idle,
        "gpu_power_load": gpu_load,
    }
