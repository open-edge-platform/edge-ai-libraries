# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Render the human-readable Markdown report (§366, §377)."""


def _v(x, unit="", dash="N/A"):
    if x is None:
        return dash
    return f"{x}{unit}"


def build_report(res):
    L = []
    a = res["latency"]["aggregate"]
    host = res["host"]
    model = res["model"]
    status = res["status"]

    # ---- Executive Summary --------------------------------------------------
    L.append(f"# vLLM Benchmark Report — {model} @ {host}\n")
    L.append(f"_Generated: {res.get('generated_at', 'n/a')}_\n")
    L.append("## Executive Summary\n")
    L.append(f"- **Overall status:** {status}")
    L.append(f"- **Serving engine:** vLLM (OpenAI-compatible API)")
    L.append(f"- **Hardware:** {res['host_info']['cpu_count']} CPU cores, "
             f"{res['host_info']['mem_total_gb']} GiB RAM, "
             f"GPU: {res['host_info']['gpu']}")
    if a["output_tps_avg"] is not None:
        L.append(f"- **Output throughput (single stream):** "
                 f"avg {a['output_tps_avg']} tok/s, median {a['output_tps_median']} tok/s")
    if a["ttft_median_ms"] is not None:
        L.append(f"- **TTFT:** median {a['ttft_median_ms']} ms, p95 {a['ttft_p95_ms']} ms")
    if a["e2e_latency_median_ms"] is not None:
        L.append(f"- **End-to-end latency:** median {a['e2e_latency_median_ms']} ms, "
                 f"p95 {a['e2e_latency_p95_ms']} ms")
    # Peak throughput from sweep
    sweep = res.get("throughput", [])
    if sweep:
        best = max(sweep, key=lambda x: x.get("tokens_per_sec") or 0)
        L.append(f"- **Peak aggregate throughput:** {best['tokens_per_sec']} tok/s "
                 f"at concurrency {best['concurrency']}")
    L.append("\n### Key findings & bottlenecks\n")
    for line in res.get("findings", ["_(see detailed sections)_"]):
        L.append(f"- {line}")

    # ---- Detailed report ----------------------------------------------------
    L.append("\n---\n\n## Detailed Benchmark Report\n")

    L.append("### 1-2. Availability & Load Time\n")
    L.append("| Metric | Value |")
    L.append("|---|---|")
    L.append(f"| Model availability status | {status} |")
    L.append(f"| Model load time (sec) | {_v(res.get('model_load_time_sec'))} |")
    mld = res.get("model_load_detail", {})
    if mld.get("weights_load_sec") is not None:
        L.append(f"| Weights load time (sec) | {_v(mld.get('weights_load_sec'))} |")
    if mld.get("init_engine_sec") is not None:
        L.append(f"| Engine init time (sec) | {_v(mld.get('init_engine_sec'))} |")
    if res.get("model_size_gb") is not None:
        L.append(f"| Model size on disk (GiB) | {_v(res.get('model_size_gb'))} |")
    kv = res.get("kv_cache") or {}
    if kv.get("max_model_len") is not None:
        L.append(f"| Context length / max_model_len (tokens) | {_v(kv.get('max_model_len'))} |")
        L.append(f"| KV block size | {_v(kv.get('block_size'))} |")
        L.append(f"| Max KV-cache blocks | {_v(kv.get('max_kv_cache_blocks'))} |")
    if res.get("load_note"):
        L.append(f"| Load-time note | {res['load_note']} |")
    pt = res.get("prompt_token_counts", {})
    L.append(f"| Verified input tokens (short/medium/long) | "
             f"{pt.get('short')}/{pt.get('medium')}/{pt.get('long')} |")

    L.append("\n### 3-5. Latency (aggregate, single stream)\n")
    L.append("| Metric | Median | Mean | P95 | P99 |")
    L.append("|---|---|---|---|---|")
    L.append(f"| TTFT (ms) | {_v(a['ttft_median_ms'])} | {_v(a.get('ttft_mean_ms'))} | {_v(a['ttft_p95_ms'])} | {_v(a.get('ttft_p99_ms'))} |")
    L.append(f"| E2E latency (ms) | {_v(a['e2e_latency_median_ms'])} | {_v(a.get('e2e_latency_mean_ms'))} | {_v(a['e2e_latency_p95_ms'])} | {_v(a.get('e2e_latency_p99_ms'))} |")
    L.append(f"| Output tok/s | {_v(a['output_tps_median'])} | {_v(a.get('output_tps_mean'))} | {_v(a['output_tps_p95'])} | {_v(a.get('output_tps_p99'))} |")
    L.append(f"\nOutput tok/s average: **{_v(a['output_tps_avg'])}**\n")

    L.append("#### Per-configuration matrix\n")
    L.append("| Input | Out cap | Out toks | TTFT med (ms) | TTFT p95 | tok/s avg | E2E med (ms) | E2E p95 | Errors |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for c in res["latency"]["cells"]:
        L.append(f"| {c['input_bucket']} (~{c['target_input_tokens']}) | {c['output_cap']} | "
                 f"{_v(c['avg_output_tokens'])} | {_v(c['ttft_median_ms'])} | {_v(c['ttft_p95_ms'])} | "
                 f"{_v(c['output_tps_avg'])} | {_v(c['e2e_latency_median_ms'])} | "
                 f"{_v(c['e2e_latency_p95_ms'])} | {c['errors']} |")

    L.append("\n### 6. Throughput Scaling by Concurrency\n")
    L.append("| Concurrency | Req/s | Tok/s | Success | Failed | Error rate | Avg lat (ms) | P95 lat (ms) |")
    L.append("|---|---|---|---|---|---|---|---|")
    for s in sweep:
        L.append(f"| {s['concurrency']} | {_v(s['requests_per_sec'])} | {_v(s['tokens_per_sec'])} | "
                 f"{s['success']} | {s['failed']} | {_v(s['error_rate'])} | "
                 f"{_v(s['avg_latency_ms'])} | {_v(s['p95_latency_ms'])} |")

    L.append("\n### Resource Utilization\n")
    idle = res["resources"]["idle"]
    load = res["resources"]["load"]
    L.append("| Metric | Idle baseline | Under load |")
    L.append("|---|---|---|")
    L.append(f"| CPU avg % | {_v(idle['cpu_avg_pct'])} | {_v(load['cpu_avg_pct'])} |")
    L.append(f"| CPU peak % | {_v(idle['cpu_peak_pct'])} | {_v(load['cpu_peak_pct'])} |")
    L.append(f"| Memory avg (GiB) | {_v(idle['mem_avg_gb'])} | {_v(load['mem_avg_gb'])} |")
    L.append(f"| Memory peak (GiB) | {_v(idle['mem_peak_gb'])} | {_v(load['mem_peak_gb'])} |")
    sysm = res.get("system", {})
    L.append(f"| CPU temperature (°C) | N/A | {_v(sysm.get('cpu_temp_c'))} |")
    L.append(f"| Memory free (GiB) | N/A | {_v(sysm.get('memory_free_gb'))} |")
    L.append(f"| Paging activity (MB/s) | N/A | {_v(sysm.get('paging_activity_mbs'))} |")

    L.append("\n#### GPU Metrics\n")
    L.append(f"- {res['host_info']['gpu_note']}")
    p = res["power"]
    gu = res.get("gpu_utilization", {})
    gu_load = gu.get("load", {}) or {}
    gu_idle = gu.get("idle", {}) or {}

    if (gu_load.get("gpu_samples") or 0) > 0 or (gu_idle.get("gpu_samples") or 0) > 0:
        L.append("\n| GPU / VRAM metric | Idle baseline | Under load |")
        L.append("|---|---|---|")
        # GPU utilization % only shown if hardware supports it (Arc B70 returns N/A)
        if gu_load.get("gpu_util_avg_pct") is not None:
            L.append(f"| GPU utilization avg (%) | {_v(gu_idle.get('gpu_util_avg_pct'))} | {_v(gu_load.get('gpu_util_avg_pct'))} |")
            L.append(f"| GPU utilization max (%) | {_v(gu_idle.get('gpu_util_max_pct'))} | {_v(gu_load.get('gpu_util_max_pct'))} |")
        else:
            L.append("| GPU utilization (%) | not supported on this GPU | not supported on this GPU |")
        L.append(f"| VRAM used avg (GiB) [all GPUs] | {_v(gu_idle.get('vram_used_avg_gb'))} | {_v(gu_load.get('vram_used_avg_gb'))} |")
        L.append(f"| VRAM used max (GiB) [all GPUs] | {_v(gu_idle.get('vram_used_max_gb'))} | {_v(gu_load.get('vram_used_max_gb'))} |")
        # Per-device VRAM (always shown when >1 device)
        per_vram_idle = gu_idle.get("per_device_vram_avg_mib") or {}
        per_vram_load = gu_load.get("per_device_vram_avg_mib") or {}
        all_devs = sorted(set(list(per_vram_idle.keys()) + list(per_vram_load.keys())))
        if len(all_devs) > 1:
            for dev in all_devs:
                vi = per_vram_idle.get(dev)
                vl = per_vram_load.get(dev)
                vi_gb = round(vi / 1024, 2) if vi is not None else None
                vl_gb = round(vl / 1024, 2) if vl is not None else None
                L.append(f"| GPU{dev} VRAM used avg (GiB) | {_v(vi_gb)} | {_v(vl_gb)} |")
        ns = gu_load.get("gpu_samples", 0)
        L.append(f"\n_VRAM sampled {ns} time(s) via xpu-smi during benchmark._")

    if p.get("gpu_avg_power_watts") is not None:
        L.append("\n| GPU power metric | Watts |")
        L.append("|---|---|")
        L.append(f"| GPU power idle (all devices) | {_v(p.get('gpu_idle_power_watts'))} |")
        L.append(f"| GPU power under load (avg) | {_v(p.get('gpu_avg_power_watts'))} |")
        L.append(f"| GPU power under load (peak) | {_v(p.get('gpu_peak_power_watts'))} |")
        L.append(f"| GPU0 power under load | {_v(p.get('gpu0_power_watts'))} |")
        L.append(f"| GPU1 power under load | {_v(p.get('gpu1_power_watts'))} |")
        L.append(f"| Both GPUs active (tensor-parallel) | {_v(p.get('both_gpus_active'))} |")

    L.append("\n### Power Usage\n")
    p = res["power"]
    L.append("| Metric | Watts |")
    L.append("|---|---|")
    L.append(f"| Idle power | {_v(p['idle_power_watts'])} |")
    L.append(f"| Avg benchmark power | {_v(p['avg_power_watts'])} |")
    L.append(f"| Peak power | {_v(p['peak_power_watts'])} |")
    L.append(f"\n_{p.get('source', '')}_\n")

    L.append("\n### Accuracy Evaluation\n")
    acc = res["accuracy"]
    L.append(f"- Status: **{acc.get('status', 'not_run')}** — {acc.get('note', '')}")
    L.append(f"- IFEval: {_v(acc.get('ifeval'))}")
    L.append(f"- BFCL v3: {_v(acc.get('bfcl_v3'))}")
    L.append(f"- MEP tasks: {acc.get('mep_tasks') or 'N/A'}")

    L.append("\n---\n\nMachine-readable results: `results.json`\n")
    return "\n".join(L)
