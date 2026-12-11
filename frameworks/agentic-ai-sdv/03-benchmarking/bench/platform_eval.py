# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Normalize Intel llm-scaler platform-evaluation output into stable artifacts.

The upstream tooling (``platform_basic_evaluation.sh`` +
``gen_evaluation_report.py`` in
https://github.com/intel/llm-scaler/tree/main/vllm/tools/platform/evaluation)
runs a fixed Arc hardware microbenchmark battery (P2P / memory bandwidth, int8
GEMM, oneCCL) and writes a free-form ``benchmark_detail_log.txt`` plus a
side-by-side ``benchmark_report.csv``.

This module is Tier 0 of the benchmark: it parses that detail log (reusing the
upstream regexes), joins it to the reference SKU CSV, and emits two stable
artifacts alongside the raw logs:

  * ``platform_results.json`` — machine-readable, schema-stable, with a per-row
    ``delta_pct`` and pass/warn/fail ``status`` when a reference is present.
  * ``platform_report.md``   — a short human summary with highlights.

It never talks to the vLLM server and never runs ``bench.run_all``; it only
post-processes the microbenchmark log the wrapper already produced.

Usage::

    python -m bench.platform_eval \
        --detail-log runs/platform/<host_id>/benchmark_detail_log.txt \
        --reference  /path/to/results/reference_perf.csv \
        --out-dir    runs/platform/<host_id> \
        --host-id    <host_id> \
        --calibrated true
"""
import os
import re
import csv
import sys
import json
import time
import socket
import hashlib
import argparse


# --- thresholds (measured below reference by more than N% -> warn/fail) ------
WARN_PCT = float(os.environ.get("BENCH_PLATFORM_WARN_PCT", "10"))
FAIL_PCT = float(os.environ.get("BENCH_PLATFORM_FAIL_PCT", "20"))

# Categories whose figure is a compute rate (TFLOPS) rather than bandwidth.
_TF_CATEGORIES = {"gemm"}


def _unit(category):
    return "TF" if category in _TF_CATEGORIES else "GB/s"


# --- upstream-compatible detail-log parsers ----------------------------------
# These mirror gen_evaluation_report.py so the (category, subcategory, size)
# keys line up with the reference CSV shipped in the installation package.

def parse_p2p_bandwidth(lines):
    """P2P device0<->device1 bandwidth, keeping only the 128 MB / 256 MB rows."""
    targets = {
        "Unidirectional Write": r"Bandwidth Write : Device\( 0 \)->Device\( 1 \)",
        "Unidirectional Read": r"Bandwidth Read : Device\( 0 \)<-Device\( 1 \)",
        "Bidirectional Write": r"Bandwidth Write : Device\( 0 \)<->Device\( 1 \)",
        "Bidirectional Read": r"Bandwidth Read : Device\( 0 \)<->Device\( 1 \)",
    }
    keep_sizes = {"128 MB", "256 MB"}
    results = []
    i = 0
    while i < len(lines):
        for name, pattern in targets.items():
            if re.search(pattern, lines[i]):
                i += 1
                while i < len(lines) and "BW [GBPS]" in lines[i]:
                    m = re.search(r"([\d]+ ?[KM]?B):\s+([\d\.]+)", lines[i])
                    if m and m.group(1).strip() in keep_sizes:
                        results.append(("p2p", name, m.group(1).strip(),
                                        float(m.group(2))))
                    i += 1
                break
        i += 1
    return results


def parse_gpu_memory_bandwidth(lines):
    """Host<->device and device<->device (float8 / float16) bandwidth."""
    results = []
    for i, line in enumerate(lines):
        if "GPU Copy Host to Shared Memory" in line:
            m = re.search(r"([\d\.]+) GB/s", line)
            if m:
                results.append(("GPU memory bandwidth", "H2D", "", float(m.group(1))))
        elif "GPU Copy Shared Memory to Host" in line:
            m = re.search(r"([\d\.]+) GB/s", line)
            if m:
                results.append(("GPU memory bandwidth", "D2H", "", float(m.group(1))))
        elif "Global memory bandwidth" in line:
            j = i + 1
            while j < len(lines) and lines[j].strip() != "":
                m8 = re.search(r"float8\s*:\s*([\d\.]+) GB/s", lines[j])
                m16 = re.search(r"float16\s*:\s*([\d\.]+) GB/s", lines[j])
                if m8:
                    results.append(("GPU memory bandwidth", "D2D", "float8",
                                    float(m8.group(1))))
                elif m16:
                    results.append(("GPU memory bandwidth", "D2D", "float16",
                                    float(m16.group(1))))
                j += 1
    return results


def parse_gemm_int8(lines):
    """int8 large-matrix average performance (TFLOPS-style figure)."""
    in_int8 = False
    for line in lines:
        if "matrix multiplication" in line and "int8 precision" in line:
            in_int8 = True
        elif in_int8:
            m = re.search(r"Average performance:\s*([\d\.]+)TF", line)
            if m:
                return [("gemm", "int8", "", float(m.group(1)))]
    return []


def parse_ccl_busbw(lines, target_bytes=134217728):
    """oneCCL bus bandwidth at the 128 MB message size (allreduce/gather/alltoall)."""
    results = []
    current = None
    pattern_test = re.compile(r"benchmarking:\s*(allreduce|allgather|alltoall)", re.I)
    for line in lines:
        clean = line.lstrip("# ").strip()
        m = pattern_test.match(clean)
        if m:
            current = m.group(1).lower()
            continue
        if current and re.match(r"^\d", clean):
            cols = clean.split()
            if len(cols) >= 9 and int(cols[0]) == target_bytes:
                results.append(("1ccl", current, "128MB", float(cols[8])))
                current = None
    return results


def parse_detail_log(text):
    """Run every parser over the detail log; return a flat list of measurements."""
    lines = text.splitlines()
    out = []
    out.extend(parse_p2p_bandwidth(lines))
    out.extend(parse_gpu_memory_bandwidth(lines))
    out.extend(parse_gemm_int8(lines))
    out.extend(parse_ccl_busbw(lines))
    return out


# --- reference CSV -----------------------------------------------------------

def load_reference(path):
    """Load reference_perf.csv keyed by (category, subcategory, size)."""
    ref = {}
    if not path or not os.path.isfile(path):
        return ref
    with open(path) as f:
        reader = csv.reader(f)
        next(reader, None)  # header
        for row in reader:
            if len(row) >= 4:
                try:
                    ref[(row[0], row[1], row[2])] = float(row[3])
                except ValueError:
                    continue
    return ref


def _sha256(path):
    if not path or not os.path.isfile(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# --- report-csv fallback -----------------------------------------------------

def load_report_csv(path):
    """Fallback: read a pre-generated benchmark_report.csv when no detail log.

    Columns: Category, Subcategory, Data/Packet Size, Measured (GB/s),
    Reference (GB/s)."""
    measured, ref = [], {}
    with open(path) as f:
        reader = csv.reader(f)
        next(reader, None)  # header
        for row in reader:
            if len(row) < 4:
                continue
            cat, sub, size = row[0], row[1], row[2]
            try:
                measured.append((cat, sub, size, float(row[3])))
            except ValueError:
                continue
            if len(row) >= 5 and row[4] not in ("", None):
                try:
                    ref[(cat, sub, size)] = float(row[4])
                except ValueError:
                    # Ignore an invalid optional reference; keep the measured value for this row.
                    pass
    return measured, ref


# --- normalization -----------------------------------------------------------

def _row_status(delta_pct):
    if delta_pct is None:
        return "n/a"
    if delta_pct < -FAIL_PCT:
        return "fail"
    if delta_pct < -WARN_PCT:
        return "warn"
    return "pass"


def build_metrics(measured, reference):
    """Join measured rows to the reference table; compute delta_pct + status."""
    metrics = []
    for category, subcategory, size, value in measured:
        ref = reference.get((category, subcategory, size))
        delta = round((value - ref) / ref * 100, 1) if ref else None
        metrics.append({
            "category": category,
            "subcategory": subcategory,
            "size": size,
            "measured": round(value, 3),
            "reference": ref,
            "unit": _unit(category),
            "delta_pct": delta,
            "status": _row_status(delta),
        })
    return metrics


def _overall_status(metrics):
    if not metrics:
        return "failed"
    # Expect all three always-present categories; p2p is 2+ GPU only.
    seen = {m["category"] for m in metrics}
    expected = {"GPU memory bandwidth", "gemm", "1ccl"}
    return "complete" if expected.issubset(seen) else "partial"


def normalize(detail_log=None, report_csv=None, reference=None,
              host_id=None, hostname=None, calibrated=None):
    """Produce the platform_results.json payload from a detail log or CSV."""
    notes = []
    ref_table = load_reference(reference)

    source_log = None
    if detail_log and os.path.isfile(detail_log):
        with open(detail_log) as f:
            measured = parse_detail_log(f.read())
        source_log = os.path.abspath(detail_log)
    elif report_csv and os.path.isfile(report_csv):
        measured, csv_ref = load_report_csv(report_csv)
        source_log = os.path.abspath(report_csv)
        if not ref_table:
            ref_table = csv_ref
        notes.append("Parsed pre-generated benchmark_report.csv (no detail log).")
    else:
        measured = []
        notes.append("No detail log or report CSV found; metrics are empty.")

    if not any(m[0] == "p2p" for m in measured):
        notes.append("No P2P rows parsed (single-GPU host or P2P skipped).")

    metrics = build_metrics(measured, ref_table)
    if not ref_table:
        notes.append("No reference_perf.csv provided; delta_pct/status are n/a.")

    if calibrated is False:
        notes.append("setup_perf.sh was NOT applied (calibrated=false): GPU clock "
                     "and CPU governor were not locked, so measured-vs-reference "
                     "deltas may be understated.")

    return {
        "kind": "intel_platform_basic_evaluation",
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "host_id": host_id or hostname or socket.gethostname(),
        "hostname": hostname or socket.gethostname(),
        "calibrated": calibrated,
        "source_log": source_log,
        "reference_file": os.path.abspath(reference) if reference and os.path.isfile(reference) else None,
        "reference_sha256": _sha256(reference),
        "metrics": metrics,
        "status": _overall_status(metrics),
        "notes": notes,
    }


# --- markdown report ---------------------------------------------------------

def _fmt(v):
    return "N/A" if v is None else v


def render_report(payload):
    """Render platform_report.md from the normalized payload."""
    L = []
    L.append(f"# Intel Platform Baseline — {payload['host_id']}\n")
    L.append(f"_Generated: {payload['generated_at']}_\n")
    L.append("## Overview\n")
    L.append(f"- **Host id:** {payload['host_id']}")
    L.append(f"- **Hostname:** {payload['hostname']}")
    L.append(f"- **Overall status:** {payload['status']}")
    cal = payload.get("calibrated")
    cal_str = {True: "yes", False: "no", None: "unknown"}[cal]
    L.append(f"- **Calibrated (setup_perf applied):** {cal_str}")
    L.append(f"- **Source:** {_fmt(payload['source_log'])}")
    L.append(f"- **Reference:** {_fmt(payload['reference_file'])}")
    if cal is False:
        L.append("\n> **Warning:** `setup_perf.sh` was not applied, so the GPU clock "
                 "and CPU governor were not locked. Measured values may be below the "
                 "reference purely due to clock/governor scaling; treat deltas as a "
                 "lower bound.")
    L.append("\nThis is a host-level Intel Arc hardware microbenchmark "
             "(bandwidth / int8 GEMM / oneCCL). It is independent of the vLLM "
             "serving benchmark and is intended to be run once per host.\n")

    metrics = payload["metrics"]
    if metrics:
        # Highlights: pick the headline figure per family when available.
        highlights = []
        gemm = next((m for m in metrics if m["category"] == "gemm"), None)
        if gemm:
            highlights.append(f"int8 GEMM: **{gemm['measured']} {gemm['unit']}**"
                              + (f" ({gemm['delta_pct']:+}% vs ref)" if gemm['delta_pct'] is not None else ""))
        d2d = [m for m in metrics if m["category"] == "GPU memory bandwidth" and m["subcategory"] == "D2D"]
        if d2d:
            best = max(d2d, key=lambda m: m["measured"])
            highlights.append(f"Peak D2D bandwidth ({best['size']}): "
                              f"**{best['measured']} {best['unit']}**")
        allreduce = next((m for m in metrics if m["category"] == "1ccl" and m["subcategory"] == "allreduce"), None)
        if allreduce:
            highlights.append(f"oneCCL allreduce bus bw: **{allreduce['measured']} {allreduce['unit']}**")
        if highlights:
            L.append("### Highlights\n")
            for h in highlights:
                L.append(f"- {h}")
            L.append("")

        L.append("### All measurements\n")
        L.append("| Category | Subcategory | Size | Measured | Reference | Delta % | Status |")
        L.append("|---|---|---|---|---|---|---|")
        for m in metrics:
            ref = f"{m['reference']} {m['unit']}" if m["reference"] is not None else "N/A"
            delta = f"{m['delta_pct']:+}%" if m["delta_pct"] is not None else "N/A"
            L.append(f"| {m['category']} | {m['subcategory']} | {_fmt(m['size']) or '-'} | "
                     f"{m['measured']} {m['unit']} | {ref} | {delta} | {m['status']} |")
    else:
        L.append("_No metrics parsed._")

    if payload.get("notes"):
        L.append("\n### Notes\n")
        for n in payload["notes"]:
            L.append(f"- {n}")

    return "\n".join(L) + "\n"


# --- CLI ---------------------------------------------------------------------

def _parse_bool(v):
    if v is None:
        return None
    return str(v).strip().lower() in ("1", "true", "yes", "y", "on")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--detail-log", help="benchmark_detail_log.txt from the run.")
    ap.add_argument("--report-csv",
                    help="Fallback benchmark_report.csv when no detail log exists.")
    ap.add_argument("--reference", help="reference_perf.csv for the target SKU.")
    ap.add_argument("--out-dir", required=True,
                    help="Directory to write platform_results.json + platform_report.md.")
    ap.add_argument("--host-id", help="Stable host id (defaults to hostname).")
    ap.add_argument("--hostname", help="Override hostname recorded in the payload.")
    ap.add_argument("--calibrated", default=None,
                    help="Whether setup_perf.sh was applied (true/false).")
    args = ap.parse_args(argv)

    payload = normalize(
        detail_log=args.detail_log,
        report_csv=args.report_csv,
        reference=args.reference,
        host_id=args.host_id,
        hostname=args.hostname,
        calibrated=_parse_bool(args.calibrated),
    )

    os.makedirs(args.out_dir, exist_ok=True)
    json_path = os.path.join(args.out_dir, "platform_results.json")
    md_path = os.path.join(args.out_dir, "platform_report.md")
    with open(json_path, "w") as f:
        json.dump(payload, f, indent=2)
    with open(md_path, "w") as f:
        f.write(render_report(payload))

    print(f"Platform baseline normalized: status={payload['status']} "
          f"calibrated={payload['calibrated']} metrics={len(payload['metrics'])}")
    print(f"  {json_path}")
    print(f"  {md_path}")
    return 0 if payload["status"] != "failed" else 1


if __name__ == "__main__":
    sys.exit(main())
