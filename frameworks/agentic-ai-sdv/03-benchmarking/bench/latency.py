# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Availability, load time, and single-stream latency metrics (§1-5)."""
import statistics

from . import config, client, prompts


def _pct(values, p):
    if not values:
        return None
    values = sorted(values)
    if len(values) == 1:
        return values[0]
    k = (len(values) - 1) * (p / 100.0)
    lo = int(k)
    hi = min(lo + 1, len(values) - 1)
    frac = k - lo
    return values[lo] + (values[hi] - values[lo]) * frac


async def check_availability(session):
    """§1: classify whether the model is usable on this host."""
    try:
        r = await client.stream_completion(session, "Reply with: OK", max_tokens=5)
    except Exception as e:  # noqa: BLE001
        return {"status": "Load Failure", "detail": str(e)}
    if r.ok:
        return {"status": "Pass", "detail": None}
    detail = (r.error or "").lower()
    if r.status_code in (404,) or "not found" in detail or "does not exist" in detail:
        return {"status": "Unsupported", "detail": r.error}
    if "out of memory" in detail or "oom" in detail or "cuda" in detail:
        return {"status": "Out of Memory (OOM)", "detail": r.error}
    if r.status_code is None:
        return {"status": "Load Failure", "detail": r.error}
    return {"status": "Runtime Failure", "detail": r.error}


async def get_model_load_time(session):
    """§2: best-effort. Server is already up, so we report the model's
    'created' timestamp from /v1/models and note that a precise cold-load
    time is not measurable without a restart."""
    url = f"{config.BASE_URL}/models"
    out = {"model_load_time_sec": None,
           "note": "server already running; cold-load time not directly measurable without restart"}
    try:
        async with session.get(url, headers=client._headers()) as resp:
            data = await resp.json()
        for m in data.get("data", []):
            if m.get("id") == config.MODEL and m.get("created"):
                out["model_created_epoch"] = m["created"]
                break
    except Exception as e:  # noqa: BLE001
        out["note"] = f"could not query /models: {e}"
    return out


async def verify_prompt_tokens(session):
    """Fire one tiny request per bucket to record actual prompt_tokens."""
    counts = {}
    for bucket in config.INPUT_BUCKETS:
        prompt = prompts.get_prompt(bucket)
        payload = {
            "model": config.MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 1, "temperature": 0, "stream": False,
        }
        try:
            async with session.post(f"{config.BASE_URL}/chat/completions",
                                    json=payload, headers=client._headers()) as resp:
                data = await resp.json()
            counts[bucket] = data.get("usage", {}).get("prompt_tokens")
        except Exception:  # noqa: BLE001
            counts[bucket] = None
    return counts


async def run_latency_matrix(session, sampler=None):
    """§3-5 over the input x output matrix. Returns per-cell + aggregate."""
    cells = []
    all_ttft, all_tps, all_e2e = [], [], []
    total_cells = len(config.INPUT_BUCKETS) * len(config.OUTPUT_CAPS)
    cell_idx = 0
    config.dbg("latency.run_latency_matrix ENTER")
    for bucket in config.INPUT_BUCKETS:
        prompt = prompts.get_prompt(bucket)
        for cap in config.OUTPUT_CAPS:
            cell_idx += 1
            config.dbg(f"latency.run_latency_matrix START cell {cell_idx}/{total_cells} "
                       f"bucket={bucket} cap={cap} reps={config.LATENCY_REPS}")
            ttfts, tpss, e2es, toks = [], [], [], []
            errors = 0
            for rep in range(1, config.LATENCY_REPS + 1):
                config.dbg(f"latency.run_latency_matrix REQUEST cell={cell_idx}/{total_cells} "
                           f"rep={rep}/{config.LATENCY_REPS} bucket={bucket} cap={cap}")
                r = await client.stream_completion(session, prompt, max_tokens=cap)
                if not r.ok:
                    errors += 1
                    config.dbg(f"latency.run_latency_matrix ERROR cell={cell_idx}/{total_cells} "
                               f"rep={rep}/{config.LATENCY_REPS} status={r.status_code} "
                               f"error={r.error!r}")
                    continue
                if r.ttft_ms is not None:
                    ttfts.append(r.ttft_ms)
                if r.output_tps is not None:
                    tpss.append(r.output_tps)
                if r.e2e_ms is not None:
                    e2es.append(r.e2e_ms)
                toks.append(r.output_tokens)
                config.dbg(f"latency.run_latency_matrix DONE cell={cell_idx}/{total_cells} "
                           f"rep={rep}/{config.LATENCY_REPS} ttft_ms={r.ttft_ms} "
                           f"e2e_ms={r.e2e_ms} tps={r.output_tps} out_toks={r.output_tokens}")
            cells.append({
                "input_bucket": bucket,
                "target_input_tokens": prompts.TARGET_INPUT_TOKENS[bucket],
                "output_cap": cap,
                "reps": config.LATENCY_REPS,
                "errors": errors,
                "avg_output_tokens": round(statistics.mean(toks), 1) if toks else None,
                "ttft_median_ms": round(statistics.median(ttfts), 1) if ttfts else None,
                "ttft_p95_ms": round(_pct(ttfts, 95), 1) if ttfts else None,
                "output_tps_avg": round(statistics.mean(tpss), 2) if tpss else None,
                "output_tps_median": round(statistics.median(tpss), 2) if tpss else None,
                "output_tps_p95": round(_pct(tpss, 95), 2) if tpss else None,
                "e2e_latency_median_ms": round(statistics.median(e2es), 1) if e2es else None,
                "e2e_latency_p95_ms": round(_pct(e2es, 95), 1) if e2es else None,
            })
            config.dbg(f"latency.run_latency_matrix END cell {cell_idx}/{total_cells} "
                       f"bucket={bucket} cap={cap} ok={len(toks)} errors={errors}")
            all_ttft += ttfts
            all_tps += tpss
            all_e2e += e2es

    aggregate = {
        "ttft_median_ms": round(statistics.median(all_ttft), 1) if all_ttft else None,
        "ttft_mean_ms": round(statistics.mean(all_ttft), 1) if all_ttft else None,
        "ttft_p95_ms": round(_pct(all_ttft, 95), 1) if all_ttft else None,
        "ttft_p99_ms": round(_pct(all_ttft, 99), 1) if all_ttft else None,
        "output_tps_avg": round(statistics.mean(all_tps), 2) if all_tps else None,
        "output_tps_mean": round(statistics.mean(all_tps), 2) if all_tps else None,
        "output_tps_median": round(statistics.median(all_tps), 2) if all_tps else None,
        "output_tps_p95": round(_pct(all_tps, 95), 2) if all_tps else None,
        "output_tps_p99": round(_pct(all_tps, 99), 2) if all_tps else None,
        "e2e_latency_median_ms": round(statistics.median(all_e2e), 1) if all_e2e else None,
        "e2e_latency_mean_ms": round(statistics.mean(all_e2e), 1) if all_e2e else None,
        "e2e_latency_p95_ms": round(_pct(all_e2e, 95), 1) if all_e2e else None,
        "e2e_latency_p99_ms": round(_pct(all_e2e, 99), 1) if all_e2e else None,
    }
    config.dbg(f"latency.run_latency_matrix aggregate: "
               f"ttft_p99={aggregate['ttft_p99_ms']} "
               f"e2e_mean={aggregate['e2e_latency_mean_ms']} "
               f"e2e_p99={aggregate['e2e_latency_p99_ms']}")
    config.dbg("latency.run_latency_matrix EXIT")
    return {"cells": cells, "aggregate": aggregate}
