#!/usr/bin/env python3

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""compile_xlsx.py — Convert the harness results.json into an .xlsx workbook.

This is the harness's counterpart to ``~/bench/compile_results.py``. It reads
one or more ``results.json`` files produced by ``python3 -m bench.run_all`` and
emits a styled multi-sheet Excel workbook with every metric the harness
collects, plus charts — mirroring the layout of the bench.sh report.

Usage:
    python3 -m bench.compile_xlsx [--results FILE ...] [--results-dir DIR]
                                  [--output FILE]

If no inputs are given it uses ``<repo>/results.json``.

Sheets produced:
    1. Summary              — one row per run, all headline metrics
    2. Latency Distribution — median / mean / P95 / P99 / TTFT per run
    3. Latency Matrix       — per input-bucket x output-cap cell
    4. Concurrency Throughput — tokens/s & latency at each concurrency level
    5. System & Power       — GPU/CPU power, temperature, memory, paging
    6. Findings             — the harness's narrative findings
"""
import os
import sys
import json
import glob
import argparse

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.chart import BarChart, LineChart, Reference


# ── loading ──────────────────────────────────────────────────────────────────

def load_runs(paths):
    runs = []
    for p in paths:
        try:
            with open(p) as fh:
                d = json.load(fh)
            # Sweep artifacts are runs/<id>/results.json, so basename alone is
            # ambiguous; label with the parent directory when it adds identity.
            base = os.path.basename(p)
            parent = os.path.basename(os.path.dirname(os.path.abspath(p)))
            d["_source_file"] = f"{parent}/{base}" if parent else base
            runs.append(d)
            print(f"  Loaded: {p}")
        except Exception as e:  # noqa: BLE001
            print(f"  WARN: could not load {p}: {e}", file=sys.stderr)
    return runs


def _agg(r):
    return r.get("latency", {}).get("aggregate", {})


def load_platform(paths):
    """Load platform_results.json payloads (Tier 0 host baselines)."""
    payloads = []
    for p in paths:
        try:
            with open(p) as fh:
                d = json.load(fh)
            d["_source_file"] = os.path.relpath(p)
            payloads.append(d)
            print(f"  Loaded platform baseline: {p}")
        except Exception as e:  # noqa: BLE001
            print(f"  WARN: could not load {p}: {e}", file=sys.stderr)
    return payloads


# ── sheet builders ───────────────────────────────────────────────────────────

def build_summary(runs):
    rows = []
    for r in runs:
        a = _agg(r)
        kv = r.get("kv_cache") or {}
        det = r.get("model_load_detail") or {}
        power = r.get("power") or {}
        sweep = r.get("throughput") or []
        best = max(sweep, key=lambda x: x.get("tokens_per_sec") or 0, default={})
        rows.append({
            "Run": r.get("_source_file", ""),
            "Generated At": r.get("generated_at", ""),
            "Host": r.get("host", ""),
            "Model": r.get("model", ""),
            "Status": r.get("status", ""),
            "Model Size (GiB)": r.get("model_size_gb"),
            "Model Load Time (s)": r.get("model_load_time_sec"),
            "Weights Load (s)": det.get("weights_load_sec"),
            "Engine Init (s)": det.get("init_engine_sec"),
            "Max Context (tokens)": kv.get("max_model_len"),
            "KV Block Size": kv.get("block_size"),
            "Max KV Cache Blocks": kv.get("max_kv_cache_blocks"),
            "TTFT Median (ms)": a.get("ttft_median_ms"),
            "TTFT Mean (ms)": a.get("ttft_mean_ms"),
            "TTFT P95 (ms)": a.get("ttft_p95_ms"),
            "TTFT P99 (ms)": a.get("ttft_p99_ms"),
            "E2E Median (ms)": a.get("e2e_latency_median_ms"),
            "E2E Mean (ms)": a.get("e2e_latency_mean_ms"),
            "E2E P95 (ms)": a.get("e2e_latency_p95_ms"),
            "E2E P99 (ms)": a.get("e2e_latency_p99_ms"),
            "Output tok/s (avg)": a.get("output_tps_avg"),
            "Output tok/s (median)": a.get("output_tps_median"),
            "Best Aggregate tok/s": best.get("tokens_per_sec"),
            "Best Concurrency": best.get("concurrency"),
            "GPU Power Idle (W)": power.get("gpu_idle_power_watts"),
            "GPU Power Under Load (W)": power.get("gpu_avg_power_watts"),
            "GPU Power Peak (W)": power.get("gpu_peak_power_watts"),
            "GPU0 / GPU1 (W)": f"{power.get('gpu0_power_watts')} / {power.get('gpu1_power_watts')}",
            "Both GPUs Active": power.get("both_gpus_active"),
            "GPU Util Avg % (load)": ((r.get("gpu_utilization") or {}).get("load") or {}).get("gpu_util_avg_pct"),
            "GPU Util Max % (load)": ((r.get("gpu_utilization") or {}).get("load") or {}).get("gpu_util_max_pct"),
            "VRAM Used Avg GiB (idle)": ((r.get("gpu_utilization") or {}).get("idle") or {}).get("vram_used_avg_gb"),
            "VRAM Used Avg GiB (load)": ((r.get("gpu_utilization") or {}).get("load") or {}).get("vram_used_avg_gb"),
            "VRAM Used Max GiB (load)": ((r.get("gpu_utilization") or {}).get("load") or {}).get("vram_used_max_gb"),
            "CPU Pkg Power (W)": power.get("avg_power_watts") if power.get("avg_power_watts") is not None else "N/A",
            "CPU Temp (°C)": (r.get("system") or {}).get("cpu_temp_c"),
            "Memory Free (GiB)": (r.get("system") or {}).get("memory_free_gb"),
            "Paging (MB/s)": (r.get("system") or {}).get("paging_activity_mbs"),
        })
    return pd.DataFrame(rows)


def build_latency_dist(runs):
    rows = []
    for r in runs:
        a = _agg(r)
        rows.append({
            "Run": r.get("_source_file", ""),
            "Model": r.get("model", ""),
            "TTFT Median (ms)": a.get("ttft_median_ms"),
            "TTFT Mean (ms)": a.get("ttft_mean_ms"),
            "TTFT P95 (ms)": a.get("ttft_p95_ms"),
            "TTFT P99 (ms)": a.get("ttft_p99_ms"),
            "E2E Median (ms)": a.get("e2e_latency_median_ms"),
            "E2E Mean (ms)": a.get("e2e_latency_mean_ms"),
            "E2E P95 (ms)": a.get("e2e_latency_p95_ms"),
            "E2E P99 (ms)": a.get("e2e_latency_p99_ms"),
        })
    return pd.DataFrame(rows)


def build_latency_matrix(runs):
    rows = []
    for r in runs:
        run = r.get("_source_file", "")
        for c in r.get("latency", {}).get("cells", []):
            rows.append({
                "Run": run,
                "Input Bucket": c.get("input_bucket"),
                "Target Input Tokens": c.get("target_input_tokens"),
                "Output Cap": c.get("output_cap"),
                "Avg Output Tokens": c.get("avg_output_tokens"),
                "Reps": c.get("reps"),
                "Errors": c.get("errors"),
                "TTFT Median (ms)": c.get("ttft_median_ms"),
                "TTFT P95 (ms)": c.get("ttft_p95_ms"),
                "Output tok/s (avg)": c.get("output_tps_avg"),
                "Output tok/s (median)": c.get("output_tps_median"),
                "Output tok/s (P95)": c.get("output_tps_p95"),
                "E2E Median (ms)": c.get("e2e_latency_median_ms"),
                "E2E P95 (ms)": c.get("e2e_latency_p95_ms"),
            })
    return pd.DataFrame(rows)


def build_concurrency(runs):
    rows = []
    for r in runs:
        run = r.get("_source_file", "")
        for lvl in r.get("throughput", []):
            res = lvl.get("resources") or {}
            rows.append({
                "Run": run,
                "Concurrency": lvl.get("concurrency"),
                "Requests": lvl.get("requests"),
                "Success": lvl.get("success"),
                "Failed": lvl.get("failed"),
                "Error Rate": lvl.get("error_rate"),
                "Req/s": lvl.get("requests_per_sec"),
                "Throughput tok/s": lvl.get("tokens_per_sec"),
                "Avg Latency (ms)": lvl.get("avg_latency_ms"),
                "P95 Latency (ms)": lvl.get("p95_latency_ms"),
                "Wall (s)": lvl.get("wall_sec"),
                "CPU Avg %": res.get("cpu_avg_pct"),
                "Mem Avg (GiB)": res.get("mem_avg_gb"),
            })
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values(["Run", "Concurrency"])
    return df


def build_system_power(runs):
    rows = []
    for r in runs:
        p = r.get("power") or {}
        s = r.get("system") or {}
        res = r.get("resources") or {}
        idle = res.get("idle") or {}
        load = res.get("load") or {}
        rows.append({
            "Run": r.get("_source_file", ""),
            "Model": r.get("model", ""),
            "GPU Power Idle (W)": p.get("gpu_idle_power_watts"),
            "GPU Power Under Load (W)": p.get("gpu_avg_power_watts"),
            "GPU Power Peak (W)": p.get("gpu_peak_power_watts"),
            "GPU0 Under Load (W)": p.get("gpu0_power_watts"),
            "GPU1 Under Load (W)": p.get("gpu1_power_watts"),
            "Both GPUs Active": p.get("both_gpus_active"),
            "GPU Util Avg % (idle)": ((r.get("gpu_utilization") or {}).get("idle") or {}).get("gpu_util_avg_pct"),
            "GPU Util Max % (idle)": ((r.get("gpu_utilization") or {}).get("idle") or {}).get("gpu_util_max_pct"),
            "GPU Util Avg % (load)": ((r.get("gpu_utilization") or {}).get("load") or {}).get("gpu_util_avg_pct"),
            "GPU Util Max % (load)": ((r.get("gpu_utilization") or {}).get("load") or {}).get("gpu_util_max_pct"),
            "VRAM Used Avg MiB (idle)": ((r.get("gpu_utilization") or {}).get("idle") or {}).get("vram_used_avg_mib"),
            "VRAM Used Avg MiB (load)": ((r.get("gpu_utilization") or {}).get("load") or {}).get("vram_used_avg_mib"),
            "VRAM Used Max MiB (load)": ((r.get("gpu_utilization") or {}).get("load") or {}).get("vram_used_max_mib"),
            "VRAM Used Avg GiB (load)": ((r.get("gpu_utilization") or {}).get("load") or {}).get("vram_used_avg_gb"),
            "VRAM Used Max GiB (load)": ((r.get("gpu_utilization") or {}).get("load") or {}).get("vram_used_max_gb"),
            "GPU Util Samples": ((r.get("gpu_utilization") or {}).get("load") or {}).get("gpu_samples"),
            "CPU Pkg Idle Power (W)": p.get("idle_power_watts") if p.get("idle_power_watts") is not None else "N/A",
            "CPU Pkg Avg Power (W)": p.get("avg_power_watts") if p.get("avg_power_watts") is not None else "N/A",
            "CPU Pkg Peak Power (W)": p.get("peak_power_watts") if p.get("peak_power_watts") is not None else "N/A",
            "CPU Temp (°C)": s.get("cpu_temp_c"),
            "Memory Free (GiB)": s.get("memory_free_gb"),
            "Paging (MB/s)": s.get("paging_activity_mbs"),
            "CPU Avg % (idle)": idle.get("cpu_avg_pct"),
            "CPU Avg % (load)": load.get("cpu_avg_pct"),
            "CPU Peak % (load)": load.get("cpu_peak_pct"),
            "Mem Avg GiB (idle)": idle.get("mem_avg_gb"),
            "Mem Peak GiB (load)": load.get("mem_peak_gb"),
        })
    return pd.DataFrame(rows)


def build_platform(payloads):
    """One row per measured microbenchmark metric, keyed by host_id."""
    rows = []
    for pl in payloads:
        host_id = pl.get("host_id", "")
        hostname = pl.get("hostname", "")
        gen = pl.get("generated_at", "")
        calibrated = pl.get("calibrated")
        for m in pl.get("metrics", []):
            ref = m.get("reference")
            rows.append({
                "Host ID": host_id,
                "Hostname": hostname,
                "Generated At": gen,
                "Overall Status": pl.get("status", ""),
                "Calibrated": calibrated,
                "Category": m.get("category"),
                "Subcategory": m.get("subcategory"),
                "Size": m.get("size") or "-",
                "Measured": m.get("measured"),
                "Unit": m.get("unit", ""),
                "Reference": ref if ref is not None else "N/A",
                "Delta %": m.get("delta_pct") if m.get("delta_pct") is not None else "N/A",
                "Row Status": m.get("status"),
            })
    return pd.DataFrame(rows)


def build_findings(runs):
    rows = []
    for r in runs:
        run = r.get("_source_file", "")
        for i, f in enumerate(r.get("findings", []), 1):
            rows.append({"Run": run, "#": i, "Finding": f})
    if not rows:
        rows.append({"Run": "", "#": "", "Finding": "(no findings)"})
    return pd.DataFrame(rows)


# ── styling ──────────────────────────────────────────────────────────────────

HEADER_FILL = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
ALT_ROW_FILL = PatternFill(start_color="D6E4F0", end_color="D6E4F0", fill_type="solid")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=10)
TITLE_FONT = Font(bold=True, size=12, color="1F4E79")
THIN = Side(style="thin", color="CCCCCC")
THIN_BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def style_sheet(ws, df, title=""):
    if title:
        ws.insert_rows(1)
        ws.cell(1, 1, title).font = TITLE_FONT
        ws.cell(1, 1).alignment = Alignment(horizontal="left")
    header_row = 2 if title else 1
    data_start = header_row + 1
    ncols = max(df.shape[1], 1)

    for col_idx in range(1, ncols + 1):
        cell = ws.cell(header_row, col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", wrap_text=True)
        cell.border = THIN_BORDER

    for row_idx in range(data_start, ws.max_row + 1):
        for col_idx in range(1, ncols + 1):
            cell = ws.cell(row_idx, col_idx)
            if (row_idx - data_start) % 2 == 1:
                cell.fill = ALT_ROW_FILL
            cell.border = THIN_BORDER
            cell.alignment = Alignment(horizontal="center")

    for col in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            if cell.value is not None:
                max_len = max(max_len, len(str(cell.value)))
        ws.column_dimensions[col_letter].width = min(max(max_len + 2, 12), 45)

    ws.freeze_panes = ws.cell(data_start, 1)


def write_xlsx(runs, output_path, platform_payloads=None):
    summary = build_summary(runs)
    latency = build_latency_dist(runs)
    matrix = build_latency_matrix(runs)
    conc = build_concurrency(runs)
    system = build_system_power(runs)
    findings = build_findings(runs)
    platform = build_platform(platform_payloads or [])

    print(f"\nWriting {output_path} ...")
    with pd.ExcelWriter(str(output_path), engine="openpyxl") as writer:
        summary.to_excel(writer, sheet_name="Summary", index=False, startrow=1)
        latency.to_excel(writer, sheet_name="Latency Distribution", index=False, startrow=1)
        matrix.to_excel(writer, sheet_name="Latency Matrix", index=False, startrow=1)
        conc.to_excel(writer, sheet_name="Concurrency Throughput", index=False, startrow=1)
        system.to_excel(writer, sheet_name="System & Power", index=False, startrow=1)
        if not platform.empty:
            platform.to_excel(writer, sheet_name="Platform Baseline", index=False, startrow=1)
        findings.to_excel(writer, sheet_name="Findings", index=False, startrow=1)

    wb = load_workbook(str(output_path))
    style_sheet(wb["Summary"], summary, "LLM Benchmark — Summary")
    style_sheet(wb["Latency Distribution"], latency, "Latency Distribution (Median / Mean / P95 / P99)")
    style_sheet(wb["Latency Matrix"], matrix, "Latency Matrix (input bucket x output cap)")
    style_sheet(wb["Concurrency Throughput"], conc, "Throughput by Concurrency Level")
    style_sheet(wb["System & Power"], system, "System Metrics (GPU/CPU Power, Temp, Memory, Paging)")
    if not platform.empty:
        style_sheet(wb["Platform Baseline"], platform,
                    "Intel Platform Baseline (Tier 0 — bandwidth / int8 GEMM / oneCCL, by host)")
    style_sheet(wb["Findings"], findings, "Key Findings & Bottlenecks")

    # Chart: throughput tok/s vs concurrency (first run's levels).
    ws_conc = wb["Concurrency Throughput"]
    if not conc.empty:
        end = len(conc) + 2  # title row 1, header row 2, data from row 3
        try:
            chart = BarChart()
            chart.title = "Throughput tok/s by Concurrency"
            chart.type = "col"
            chart.style = 10
            chart.width, chart.height = 20, 12
            # Throughput tok/s is column 8 (1-indexed), Concurrency is column 2.
            data_ref = Reference(ws_conc, min_col=8, min_row=2, max_row=end)
            cats_ref = Reference(ws_conc, min_col=2, min_row=3, max_row=end)
            chart.add_data(data_ref, titles_from_data=True)
            chart.set_categories(cats_ref)
            ws_conc.add_chart(chart, f"A{end + 3}")
        except Exception as e:  # noqa: BLE001
            print(f"  WARN: concurrency chart failed: {e}")

    # Chart: latency percentiles per run.
    ws_lat = wb["Latency Distribution"]
    if len(runs) > 0:
        end = len(runs) + 2
        try:
            chart = LineChart()
            chart.title = "E2E Latency Percentiles (ms)"
            chart.style = 10
            chart.width, chart.height = 20, 12
            for col_idx in (7, 8, 9, 10):  # E2E median/mean/p95/p99
                chart.add_data(Reference(ws_lat, min_col=col_idx, min_row=2, max_row=end),
                               titles_from_data=True)
            chart.set_categories(Reference(ws_lat, min_col=1, min_row=3, max_row=end))
            ws_lat.add_chart(chart, f"A{end + 3}")
        except Exception as e:  # noqa: BLE001
            print(f"  WARN: latency chart failed: {e}")

    wb.save(str(output_path))
    print(f"  Done! Saved: {output_path}")
    print(f"  Sheets: {wb.sheetnames}")
    print(f"  Rows: Summary={len(summary)} Latency={len(latency)} "
          f"Matrix={len(matrix)} Concurrency={len(conc)} System={len(system)} "
          f"Platform={len(platform)} Findings={len(findings)}")


def main():
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--results", nargs="*", default=None,
                    help="One or more results.json files.")
    ap.add_argument("--results-dir", default=None,
                    help="Directory to glob results*.json from.")
    ap.add_argument("--platform-dir", default=os.path.join(repo, "runs", "platform"),
                    help="Directory to glob platform_results.json from "
                         "(Tier 0 host baselines). Default runs/platform.")
    ap.add_argument("--output", default=os.path.join(repo, "benchmark_report.xlsx"),
                    help="Output .xlsx path.")
    args = ap.parse_args()

    paths = []
    if args.results:
        paths.extend(args.results)
    if args.results_dir:
        # Match results*.json directly under the dir and one-per-subdir
        # layouts produced by the sweep (runs/<id>/results.json).
        found = set(glob.glob(os.path.join(args.results_dir, "results*.json")))
        found |= set(glob.glob(os.path.join(args.results_dir, "**", "results*.json"),
                               recursive=True))
        paths.extend(sorted(found))
    if not paths:
        paths = [os.path.join(repo, "results.json")]

    paths = [p for p in paths if os.path.isfile(p)]
    if not paths:
        print("ERROR: no results.json inputs found.", file=sys.stderr)
        sys.exit(1)

    runs = load_runs(paths)
    if not runs:
        print("ERROR: no runs loaded.", file=sys.stderr)
        sys.exit(1)

    platform_payloads = []
    if args.platform_dir and os.path.isdir(args.platform_dir):
        pfound = sorted(glob.glob(
            os.path.join(args.platform_dir, "**", "platform_results.json"),
            recursive=True))
        platform_payloads = load_platform(pfound)

    write_xlsx(runs, args.output, platform_payloads)


if __name__ == "__main__":
    main()
