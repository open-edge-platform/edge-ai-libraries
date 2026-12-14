#!/bin/bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# run_platform_baseline.sh — Tier 0 host baseline for Intel Arc platforms.
#
# Wraps Intel llm-scaler's platform evaluation (bandwidth / int8 GEMM / oneCCL
# microbenchmarks) and stages its output into this repo, then normalizes it into
# runs/platform/<host_id>/{platform_results.json,platform_report.md}.
#
# It is deliberately separate from the vLLM serving benchmark: it does NOT start,
# stop, or talk to the vLLM server, and it does NOT run bench.run_all. Run it
# once per host (e.g. after a driver / firmware / kernel / oneAPI change), then
# run the serving benchmark (python -m bench.run_all / ./run_sweep.sh) as usual.
#
#   BENCH_PLATFORM_PACKAGE_ROOT=/opt/arc-package ./run_platform_baseline.sh
#
# Configuration (environment variables):
#   BENCH_PLATFORM_PACKAGE_ROOT   Required. Root of the Intel offline install
#                                 package (contains ./tools and ./scripts).
#   BENCH_PLATFORM_RUN_SETUP_PERF Default 0. Set 1 to run setup_perf.sh (locks
#                                 GPU clock, sets CPU governor to performance).
#                                 Needs sudo and confirmation; results are
#                                 flagged calibrated=false when skipped.
#   BENCH_PLATFORM_OUTPUT         Output dir. Default runs/platform/<host_id>.
#   BENCH_HOST_ID                 Stable host id. Default:
#                                 <hostname>-<short hash of xpu-smi discovery>.
#   BENCH_PLATFORM_EVAL_SCRIPT    Override evaluator path.
#   BENCH_PLATFORM_USE_VENDOR     Set 1 to always use the evaluator from the
#                                 package instead of automatic P2P selection.
#   BENCH_PLATFORM_SETUP_SCRIPT   Override path to setup_perf.sh.
#   BENCH_PLATFORM_REFERENCE      Override path to reference_perf CSV. Default:
#                                 auto-detected reference_perf_{b60,b70}.csv
#                                 under $PKG/results based on the detected GPU
#                                 (via xpu-smi + lspci device id).
#   BENCH_XPU_SMI                 xpu-smi binary. Default xpu-smi.
#   BENCH_PYTHON                  Python used for normalization. Default .venv/bin/python.
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON="${BENCH_PYTHON:-$DIR/.venv/bin/python}"
XPU_SMI="${BENCH_XPU_SMI:-xpu-smi}"

c_info()  { echo -e "\033[1;34m[INFO]\033[0m $1"; }
c_ok()    { echo -e "\033[1;32m[ OK ]\033[0m $1"; }
c_warn()  { echo -e "\033[1;33m[WARN]\033[0m $1"; }
c_err()   { echo -e "\033[1;31m[FAIL]\033[0m $1" >&2; }

die() { c_err "$1"; exit 1; }

# --- 1. validate package root ------------------------------------------------
DEFAULT_PKG="/opt/intel/multi-arc-bmg-offline-installer"
PKG="${BENCH_PLATFORM_PACKAGE_ROOT:-}"
if [ -z "$PKG" ] && [ -d "$DEFAULT_PKG/tools" ] && [ -d "$DEFAULT_PKG/scripts" ]; then
    PKG="$DEFAULT_PKG"
    c_info "Using default BENCH_PLATFORM_PACKAGE_ROOT=$PKG"
fi
[ -n "$PKG" ] || die "BENCH_PLATFORM_PACKAGE_ROOT is required (root of the Intel offline install package). Run host setup or set it to ${DEFAULT_PKG} after staging."
PKG="$(cd "$PKG" 2>/dev/null && pwd)" || die "BENCH_PLATFORM_PACKAGE_ROOT does not exist: ${BENCH_PLATFORM_PACKAGE_ROOT}"
[ -d "$PKG/tools" ]   || die "Missing \$PKG/tools — is this the install package root? ($PKG)"
[ -d "$PKG/scripts" ] || die "Missing \$PKG/scripts — is this the install package root? ($PKG)"

# Locate a script within the package (layout may vary); explicit override wins.
find_script() {
    local name="$1"; local override="$2"
    if [ -n "$override" ]; then echo "$override"; return; fi
    local c
    for c in "$PKG/scripts/evaluation/$name" \
             "$PKG/tools/platform/evaluation/$name" \
             "$PKG/$name"; do
        if [ -f "$c" ]; then echo "$c"; return; fi
    done
    echo ""
}

# xpu-smi discovery layout varies; BDF is the field matching domain:bus:dev.fn.
xpu_smi_list_bdfs() {
    "$XPU_SMI" discovery 2>/dev/null | awk '
        /PCI BDF Address:/ {
            for (i = 1; i <= NF; i++)
                if ($i ~ /^[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$/) print $i
        }'
}

count_xpu_gpus() {
    local n
    n=$(xpu_smi_list_bdfs | wc -l)
    echo "${n:-0}"
}

detect_p2p_support() {
    local gpu_count p2p_status p2p_out

    gpu_count=$(count_xpu_gpus)
    if [ "$gpu_count" -lt 2 ]; then
        c_info "Detected GPU count: $gpu_count; using vendor evaluator (P2P is not applicable)."
        return 0
    fi

    if [ ! -x "$PKG/tools/level-zero-tests/ze_peer" ]; then
        c_warn "ze_peer is unavailable; using P2P-aware evaluator."
        return 1
    fi

    c_info "Probing GPU P2P capability before selecting evaluator ..."
    p2p_status=0
    p2p_out="$(
        if [ -f "/opt/intel/oneapi/setvars.sh" ]; then
            source "/opt/intel/oneapi/setvars.sh" --force >/dev/null 2>&1 || true
        fi
        ulimit -c 0
        "$PKG/tools/level-zero-tests/ze_peer" -s 0 -d 1 2>&1
    )" || p2p_status=$?

    if [ "$p2p_status" -eq 0 ] && ! grep -qiE "do not have P2P capabilities|p2p.*not supported|p2p.*unsupported" <<<"$p2p_out"; then
        c_info "P2P probe succeeded; using vendor evaluator."
        return 0
    fi

    c_warn "P2P is unavailable; using P2P-aware evaluator (P2P and 1CCL will be skipped)."
    return 1
}

detect_board_type() {
    local bdf lspci_addr device_id first_bdf=""
    while read -r bdf; do
        [ -n "$bdf" ] || continue
        [ -z "$first_bdf" ] && first_bdf="$bdf"
        lspci_addr="${bdf#0000:}"
        device_id=$(lspci -nn -s "$lspci_addr" 2>/dev/null \
            | grep -oE '\[8086:[0-9a-fA-F]{4}\]' \
            | tail -n1 \
            | cut -d: -f2 \
            | tr -d ']')
        [ -n "$device_id" ] || continue
        case "$device_id" in
            e223) echo "b70"; return 0 ;;
            e211|e210) echo "b60"; return 0 ;;
        esac
    done < <(xpu_smi_list_bdfs)

    [ -n "$first_bdf" ] || return 1
    lspci_addr="${first_bdf#0000:}"
    device_id=$(lspci -nn -s "$lspci_addr" 2>/dev/null \
        | grep -oE '\[8086:[0-9a-fA-F]{4}\]' \
        | tail -n1 \
        | cut -d: -f2 \
        | tr -d ']')
    [ -n "$device_id" ] || return 1
    echo "generic"
}

BOARD_TYPE="$(detect_board_type || true)"
if [ -n "${BENCH_PLATFORM_EVAL_SCRIPT:-}" ]; then
    EVAL_SCRIPT="$BENCH_PLATFORM_EVAL_SCRIPT"
elif [ "${BENCH_PLATFORM_USE_VENDOR:-0}" = "1" ]; then
    EVAL_SCRIPT="$(find_script platform_basic_evaluation.sh "")"
    c_warn "Vendor evaluator always runs package setup_perf.sh (ignores wrapper preconditioning)."
else
    c_info "Using repository P2P-aware evaluator (honors wrapper preconditioning)."
    EVAL_SCRIPT="$DIR/scripts/platform_basic_evaluation-detect-p2p.sh"
fi
[ -f "$EVAL_SCRIPT" ] || die "Evaluation script not found: $EVAL_SCRIPT"
c_info "Using evaluator: $EVAL_SCRIPT"
if [ -n "${BENCH_PLATFORM_SETUP_SCRIPT:-}" ]; then
    SETUP_SCRIPT="$BENCH_PLATFORM_SETUP_SCRIPT"
elif [ -f "$DIR/scripts/setup_perf_safe.sh" ]; then
    SETUP_SCRIPT="$DIR/scripts/setup_perf_safe.sh"
else
    SETUP_SCRIPT="$(find_script setup_perf.sh "")"
fi

# oneAPI is required for GEMM/CCL; host intel-omix on 26.04 does not replace it.
[ -f "/opt/intel/oneapi/setvars.sh" ] || die "Intel oneAPI setvars.sh not found at /opt/intel/oneapi/setvars.sh — install oneAPI on the host before Tier 0 baseline."
command -v "$XPU_SMI" >/dev/null 2>&1 || c_warn "xpu-smi ($XPU_SMI) not on PATH; discovery/setup steps may fail."
[ -x "$PKG/tools/level-zero-tests/ze_peak" ] || c_warn "tools/level-zero-tests/ze_peak not found/executable; bandwidth tests may fail."

if [ -n "${BENCH_PLATFORM_REFERENCE:-}" ]; then
    REFERENCE="$BENCH_PLATFORM_REFERENCE"
else
    if [ -n "$BOARD_TYPE" ]; then
        c_info "Detected board type: $BOARD_TYPE"
        if [ "$BOARD_TYPE" = "generic" ]; then
            REFERENCE="$PKG/results/reference_perf.csv"
        else
            REFERENCE="$PKG/results/reference_perf_${BOARD_TYPE}.csv"
        fi
    else
        c_warn "Could not detect board type via xpu-smi/lspci; falling back to generic reference_perf.csv."
        REFERENCE="$PKG/results/reference_perf.csv"
    fi
fi
[ -f "$REFERENCE" ] || c_warn "Reference file not found ($REFERENCE); delta vs reference will be N/A."

# --- 2. host id --------------------------------------------------------------
if [ -n "${BENCH_HOST_ID:-}" ]; then
    HOST_ID="$BENCH_HOST_ID"
else
    HW_HASH="$($XPU_SMI discovery 2>/dev/null | sha1sum 2>/dev/null | cut -c1-8 || true)"
    [ -n "$HW_HASH" ] || HW_HASH="nohw"
    HOST_ID="$(hostname)-$HW_HASH"
fi
c_info "Host id: $HOST_ID"

OUT_DIR="${BENCH_PLATFORM_OUTPUT:-$DIR/runs/platform/$HOST_ID}"
mkdir -p "$OUT_DIR"

# --- 3. preconditioning (opt-in, sudo, with confirm) -------------------------
# setup_perf.sh locks the GPU clock and CPU governor; reference comparisons are
# most meaningful when it is applied, but it changes host-wide power behavior.
CALIBRATED="false"
if [ "${BENCH_PLATFORM_RUN_SETUP_PERF:-0}" = "1" ]; then
    if [ -z "$SETUP_SCRIPT" ]; then
        c_warn "setup_perf.sh not found under $PKG; continuing UNCALIBRATED (set BENCH_PLATFORM_SETUP_SCRIPT to enable)."
    else
        c_warn "Preconditioning locks the GPU clock when supported and sets the CPU governor to 'performance'."
        c_warn "This needs sudo and changes host-wide power/thermal behavior until reboot."
        read -r -p "Apply $SETUP_SCRIPT now? [Y/n] " ans
        if [ -z "$ans" ] || [ "$ans" = "y" ] || [ "$ans" = "Y" ]; then
            c_info "Running preconditioning: $SETUP_SCRIPT ..."
            setup_rc=0
            bash "$SETUP_SCRIPT" || setup_rc=$?
            if [ "$setup_rc" -eq 0 ]; then
                CALIBRATED="true"
                c_ok "Preconditioning applied (calibrated)."
            else
                c_warn "Preconditioning incomplete (exit $setup_rc) — results flagged calibrated=false."
            fi
        else
            c_warn "Skipped preconditioning — results will be flagged calibrated=false."
        fi
    fi
else
    c_warn "BENCH_PLATFORM_RUN_SETUP_PERF=0 — skipping setup_perf.sh; results flagged calibrated=false."
fi

# --- 4. run the package's evaluation battery ---------------------------------
c_info "Running platform evaluation from package root: $PKG"
c_info "This runs the full microbenchmark battery and can take several minutes."
# Preconditioning is handled above; do not re-run vendor setup_perf inside the evaluator.
export BENCH_PLATFORM_RUN_SETUP_PERF=0
( cd "$PKG" && bash "$EVAL_SCRIPT" )
c_ok "Evaluation finished."

# --- 5. stage newest results/<timestamp> into this repo ----------------------
LATEST="$(ls -1dt "$PKG"/results/*/ 2>/dev/null | head -n1 || true)"
[ -n "$LATEST" ] || die "No results/<timestamp>/ directory produced under $PKG/results."
c_info "Staging artifacts from: $LATEST"

DETAIL_LOG="$OUT_DIR/benchmark_detail_log.txt"
REPORT_CSV="$OUT_DIR/benchmark_report.csv"
[ -f "$LATEST/benchmark_detail_log.txt" ] && cp -f "$LATEST/benchmark_detail_log.txt" "$DETAIL_LOG"
[ -f "$LATEST/benchmark_report.csv" ]     && cp -f "$LATEST/benchmark_report.csv" "$REPORT_CSV"

# --- 6. normalize into platform_results.json + platform_report.md ------------
NORM_ARGS=(--out-dir "$OUT_DIR" --host-id "$HOST_ID" --calibrated "$CALIBRATED")
[ -f "$DETAIL_LOG" ] && NORM_ARGS+=(--detail-log "$DETAIL_LOG")
[ -f "$REPORT_CSV" ] && NORM_ARGS+=(--report-csv "$REPORT_CSV")
[ -f "$REFERENCE" ]  && NORM_ARGS+=(--reference "$REFERENCE")

c_info "Normalizing results ..."
"$PYTHON" -m bench.platform_eval "${NORM_ARGS[@]}"

c_ok "Platform baseline complete (calibrated=$CALIBRATED)."
c_info "Artifacts in: $OUT_DIR"
