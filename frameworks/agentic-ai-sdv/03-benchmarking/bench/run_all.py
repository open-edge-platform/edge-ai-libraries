# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Orchestrate the full benchmark and emit results.json + report.md."""
import os
import json
import time
import asyncio
import platform
import subprocess  # nosec B404 # required for local GPU telemetry

import aiohttp

from . import config, latency, throughput, report, system_metrics
from .resources import Sampler


def _host_info(sampler):
    gpu = "none detected"
    gpu_note = "GPU metrics: N/A — no NVIDIA GPU present on host"
    if os.path.exists("/dev/nvidia0") or _which("nvidia-smi"):
        try:
            out = subprocess.check_output(  # nosec B603, B607 # fixed argv; trusted host PATH
                ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                text=True, timeout=10).strip()
            if out:
                gpu = out
                gpu_note = "GPU present — see nvidia-smi metrics"
        except Exception:  # noqa: BLE001  # nosec B110
            # Optional GPU identification; retain fallback host information.
            pass
    if gpu == "none detected" and system_metrics.xpu_available():
        gpu = "Intel GPU (xpu-smi)"
        gpu_note = "Intel GPU present — power sampled via xpu-smi (single-stream under load)"
    return {
        "cpu_count": os.cpu_count(),
        "mem_total_gb": round(sampler.mem_total_gb, 1),
        "gpu": gpu,
        "gpu_note": gpu_note,
        "platform": platform.platform(),
    }


def _which(name):
    from shutil import which
    return which(name)


def _build_findings(res):
    f = []
    a = res["latency"]["aggregate"]
    if res["status"] != "Pass":
        f.append(f"Model status is **{res['status']}** — see availability detail.")
    if a["output_tps_avg"] is not None:
        f.append(f"Single-stream decode averages {a['output_tps_avg']} tok/s.")
    sweep = res.get("throughput", [])
    if sweep:
        best = max(sweep, key=lambda x: x.get("tokens_per_sec") or 0)
        saturated = [s for s in sweep if (s.get("error_rate") or 0) > 0]
        f.append(f"Aggregate throughput peaks at {best['tokens_per_sec']} tok/s "
                 f"(concurrency {best['concurrency']}); higher concurrency past this "
                 f"point mainly raises latency.")
        if saturated:
            f.append(f"Errors begin appearing at concurrency "
                     f"{saturated[0]['concurrency']} (error rate "
                     f"{saturated[0]['error_rate']}).")
    if res["power"]["idle_power_watts"] is None:
        f.append("CPU-package power via RAPL was not readable; power figures unavailable.")
    gpu_load = res["power"].get("gpu_avg_power_watts")
    if gpu_load is not None:
        per = res["power"].get("gpu_per_device_watts", {})
        detail = (" (" + ", ".join(f"GPU{d}={w}W" for d, w in per.items()) + ")"
                  if len(per) > 1 else "")
        f.append(f"Intel GPU power under a single stream averages {gpu_load} W"
                 f"{detail}, peaking at {res['power'].get('gpu_peak_power_watts')} W.")
        if res["power"].get("both_gpus_active"):
            f.append("Both GPUs draw power under load — tensor-parallel execution confirmed.")
    return f


async def main():
    print(
        f"Target: model={config.MODEL!r} base_url={config.BASE_URL!r}",
        flush=True,
    )
    sampler = Sampler()
    sampler.start()
    started = time.strftime("%Y-%m-%d %H:%M:%S")

    # --- idle baseline ------------------------------------------------------
    print(f"[idle] sampling {config.IDLE_BASELINE_SEC}s baseline...", flush=True)
    idle_t0 = sampler.mark()
    await asyncio.sleep(config.IDLE_BASELINE_SEC)
    idle_t1 = sampler.mark()
    idle_summary = sampler.window(idle_t0, idle_t1)

    connector = aiohttp.TCPConnector(limit=0)
    async with aiohttp.ClientSession(connector=connector) as session:
        print("[1] availability check...", flush=True)
        avail = await latency.check_availability(session)

        print("[2] model load time...", flush=True)
        load = await latency.get_model_load_time(session)

        print("[*] verifying prompt token counts...", flush=True)
        prompt_tokens = await latency.verify_prompt_tokens(session)

        load_t0 = sampler.mark()

        print("[3-5] latency matrix...", flush=True)
        lat = await latency.run_latency_matrix(session, sampler)

        print("[6] throughput sweep...", flush=True)
        sweep = await throughput.run_sweep(session, sampler)

        load_t1 = sampler.mark()

    load_summary = sampler.window(load_t0, load_t1)
    idle_gpu = sampler.gpu_window(idle_t0, idle_t1)
    load_gpu = sampler.gpu_window(load_t0, load_t1)
    sampler.stop()

    # --- one-shot system metrics (parity with bench.sh) ---------------------
    # Collected AFTER the sweep, single-stream only. GPU power is measured by
    # firing one long request and sampling xpu-smi during it — never by polling
    # the GPU while concurrent load saturates it.
    print("[7] one-shot system metrics (cpu temp, GPU power, mem, paging, "
          "model size, KV, load time)...", flush=True)
    config.dbg("run_all: entering [7] one-shot system metrics phase")
    sysm = system_metrics.collect(model=config.MODEL)
    config.dbg("run_all: [7] system_metrics.collect returned")
    gpu_load = sysm["gpu_power_load"]
    load_time = sysm["load_time"]

    # --- assemble -----------------------------------------------------------
    power_source = ("Intel RAPL CPU-package energy counters"
                    if sampler.rapl_available
                    else "RAPL not readable (root-only) and no GPU; power unavailable")
    gpu_available = system_metrics.xpu_available()
    res = {
        "host": config.BASE_URL.replace("/v1", "").replace("http://", ""),
        "model": config.MODEL,
        "generated_at": started,
        "status": avail["status"],
        "availability_detail": avail["detail"],
        "model_load_time_sec": (load_time.get("model_load_time_sec")
                                if load_time.get("model_load_time_sec") is not None
                                else load.get("model_load_time_sec")),
        "model_load_detail": {
            "weights_load_sec": load_time.get("weights_load_sec"),
            "init_engine_sec": load_time.get("init_engine_sec"),
            "source": load_time.get("source"),
        },
        "load_note": load.get("note"),
        "model_created_epoch": load.get("model_created_epoch"),
        "model_size_gb": sysm["model_size_gb"],
        "kv_cache": sysm["kv_cache"],
        "prompt_token_counts": prompt_tokens,
        "host_info": None,  # filled below
        "latency": lat,
        "ttft_median_ms": lat["aggregate"]["ttft_median_ms"],
        "ttft_p95_ms": lat["aggregate"]["ttft_p95_ms"],
        "ttft_p99_ms": lat["aggregate"]["ttft_p99_ms"],
        "output_tps_avg": lat["aggregate"]["output_tps_avg"],
        "e2e_latency_median_ms": lat["aggregate"]["e2e_latency_median_ms"],
        "e2e_latency_mean_ms": lat["aggregate"]["e2e_latency_mean_ms"],
        "e2e_latency_p95_ms": lat["aggregate"]["e2e_latency_p95_ms"],
        "e2e_latency_p99_ms": lat["aggregate"]["e2e_latency_p99_ms"],
        "throughput": sweep,
        "resources": {"idle": idle_summary, "load": load_summary},
        "gpu_utilization": {
            "idle": idle_gpu,
            "load": load_gpu,
        },
        "power": {
            "idle_power_watts": idle_summary["power_avg_watts"],
            "avg_power_watts": load_summary["power_avg_watts"],
            "peak_power_watts": load_summary["power_peak_watts"],
            "gpu_idle_power_watts": sysm["gpu_power_idle_w"],
            "gpu_avg_power_watts": gpu_load["avg_w"],
            "gpu_peak_power_watts": gpu_load["peak_w"],
            "gpu0_power_watts": gpu_load["gpu0_w"],
            "gpu1_power_watts": gpu_load["gpu1_w"],
            "gpu_per_device_watts": gpu_load["per_device_w"],
            "both_gpus_active": gpu_load["both_gpus_active"],
            "source": power_source + (
                " + Intel GPU power via xpu-smi (single-stream under-load sample)"
                if gpu_available else ""),
        },
        "system": {
            "cpu_temp_c": sysm["cpu_temp_c"],
            "memory_free_gb": sysm["memory_free_gb"],
            "paging_activity_mbs": sysm["paging_activity_mbs"],
        },
        "accuracy": {
            "status": "not_run",
            "note": "Accuracy evaluation deferred — large downloads required.",
            "ifeval": None,
            "bfcl_v3": None,
            "mep_tasks": [],
        },
    }
    res["host_info"] = _host_info(sampler)
    res["findings"] = _build_findings(res)
    config.dbg("run_all: results assembled, writing outputs")

    with open(config.RESULTS_JSON, "w") as f:
        json.dump(res, f, indent=2)
    with open(config.REPORT_MD, "w") as f:
        f.write(report.build_report(res))

    print(f"\nWrote {config.RESULTS_JSON}")
    print(f"Wrote {config.REPORT_MD}")
    print(f"Status: {res['status']} | avg tok/s: {res['output_tps_avg']}")


if __name__ == "__main__":
    asyncio.run(main())
