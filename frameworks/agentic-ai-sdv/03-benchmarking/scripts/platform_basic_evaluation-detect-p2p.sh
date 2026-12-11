#!/bin/bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# author: James Tang
# version: 26.5.6.1
# External copy maintained by the 03-benchmarking component. The vendor tarball remains unchanged.

# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"),
# to deal in the Software without restriction, including without limitation
# the rights to use, copy, modify, merge, publish, distribute, sublicense,
# and/or sell copies of the Software, and to permit persons to whom
# the Software is furnished to do so, subject to the following conditions:
# 
# The above copyright notice and this permission notice shall be included
# in all copies or substantial portions of the Software.
# 
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
# OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.  IN NO EVENT SHALL
# THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES
# OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE,
# ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE
# OR OTHER DEALINGS IN THE SOFTWARE.
set -eo pipefail

# === Error Handling ===
CURRENT_STEP=""
function print_info()    { echo -e "\033[1;34m[INFO]\033[0m $1"; }
function print_success() { echo -e "\033[1;32m[SUCCESS]\033[0m $1"; }
function print_warn()    { echo -e "\033[1;33m[WARN]\033[0m $1"; }
function print_error()   { echo -e "\033[1;31m[ERROR]\033[0m $1"; }

function error_handler() {
    local exit_code=$?
    local line_no=$1
    print_error "Script failed during: '$CURRENT_STEP' (line $line_no, exit code $exit_code)"
    echo "[FAILED COMMAND] $BASH_COMMAND"
    echo "[DEBUG] Check log file: $LOG"
    exit $exit_code
}
trap 'error_handler $LINENO' ERR

function step() {
    CURRENT_STEP="$1"
    print_info "$CURRENT_STEP"
}

# Runs a step whose failure must not abort the whole evaluation (e.g. unsupported HW features)
function step_optional() {
    local desc="$1"; shift
    step "$desc"
    if ! "$@" 2>&1 | tee -a "$LOG"; then
        print_warn "'$desc' failed (exit ${PIPESTATUS[0]}) - continuing."
        return 0
    fi
}

# -----------------------------------------------
# Function: get_board_type
# Description:
#   Detects the first GPU via xpu-smi discovery,
#   retrieves its PCI BDF, looks up device ID via lspci,
#   and returns corresponding board type (b70/b60).
# Usage:
#   board=$(get_board_type)
# -----------------------------------------------
get_board_type() {
    local bdf first_bdf="" lspci_addr device_id board

    while read -r bdf; do
        [[ -n "$bdf" ]] || continue
        [[ -z "$first_bdf" ]] && first_bdf="$bdf"
        lspci_addr="${bdf#0000:}"
        device_id=$(lspci -nn -s "$lspci_addr" 2>/dev/null \
            | grep -oE '\[8086:[0-9a-fA-F]{4}\]' \
            | tail -n1 \
            | cut -d: -f2 \
            | tr -d ']')
        [[ -n "$device_id" ]] || continue
        echo "Device ID for $bdf: $device_id" >&2
        case "$device_id" in
            e223) board="b70" ;;
            e211|e210) board="b60" ;;
            *) continue ;;
        esac
        echo "Selected board type: $board" >&2
        echo "$board"
        return 0
    done < <(xpu-smi discovery 2>/dev/null | awk '
        /PCI BDF Address:/ {
            for (i = 1; i <= NF; i++)
                if ($i ~ /^[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$/) print $i
        }')

    if [[ -z "$first_bdf" ]]; then
        echo "Error: Could not detect any GPU BDF from xpu-smi discovery" >&2
        return 1
    fi

    lspci_addr="${first_bdf#0000:}"
    device_id=$(lspci -nn -s "$lspci_addr" 2>/dev/null \
        | grep -oE '\[8086:[0-9a-fA-F]{4}\]' \
        | tail -n1 \
        | cut -d: -f2 \
        | tr -d ']')
    echo "Unknown device ID: ${device_id:-?} at $first_bdf (using generic reference_perf.csv if present)" >&2
    echo "generic"
}

# Resolve a benchmark binary from PATH or under the package root (tools-only hosts
# on Ubuntu 26.04+ do not run the bundle's apt installer).
resolve_package_executable() {
    local name="$1"
    local candidate hit

    if command -v "${name}" >/dev/null 2>&1; then
        command -v "${name}"
        return 0
    fi

    for candidate in \
        "./tools/${name}" \
        "./tools/benchmarks/${name}" \
        "./usr/bin/${name}" \
        "/usr/bin/${name}"; do
        if [[ -x "${candidate}" ]]; then
            echo "${candidate}"
            return 0
        fi
    done

    hit="$(find . -maxdepth 10 -type f -name "${name}" 2>/dev/null | head -n1 || true)"
    if [[ -n "${hit}" && -x "${hit}" ]]; then
        echo "${hit}"
        return 0
    fi

    return 1
}

# === Validate current directory ===
step "Validating directory structure"
if [ ! -d "./tools" ] || [ ! -d "./scripts" ]; then
    print_error "This script must be run from the root directory of the installation package."
    echo "Expected directories: ./tools and ./scripts"
    exit 1
fi

# === Timestamped result directory ===
step "Creating result directory"
TIMESTAMP=$(date "+%Y%m%d_%H%M%S")
RESULT_DIR="results/$TIMESTAMP"
mkdir -p "$RESULT_DIR"
LOG="$RESULT_DIR/benchmark_detail_log.txt"

# === Load Intel oneAPI environment ===
step "Sourcing Intel oneAPI environment"
SETVARS="/opt/intel/oneapi/setvars.sh"
if [ ! -f "$SETVARS" ]; then
    print_error "$SETVARS not found. Please check the path."
    exit 1
fi
# shellcheck source=/opt/intel/oneapi/setvars.sh
source "$SETVARS" --force>> "$LOG" 2>&1

# === Config Perf Mode ===
if [[ "${BENCH_PLATFORM_RUN_SETUP_PERF:-0}" != "1" ]]; then
    print_info "Skipping setup_perf (BENCH_PLATFORM_RUN_SETUP_PERF=0)."
elif [[ -n "${BENCH_PLATFORM_SETUP_SCRIPT:-}" && -f "${BENCH_PLATFORM_SETUP_SCRIPT}" ]]; then
    bash "${BENCH_PLATFORM_SETUP_SCRIPT}" || print_warn "Preconditioning script failed; continuing (calibrated=false)."
elif [[ -f "./scripts/evaluation/setup_perf.sh" ]]; then
    # Vendor setup_perf can fail on newer xpu-smi discovery; wrapper usually runs setup_perf_safe.sh first.
    ./scripts/evaluation/setup_perf.sh || print_warn "Vendor setup_perf failed; continuing (calibrated=false)."
fi

# === List SYCL Devices ===
step "Listing SYCL devices"
sycl-ls 2>&1 | tee -a "$LOG"

# === Run xpu-smi ===
step "xpu-smi test"
xpu-smi discovery 2>&1 | tee -a "$LOG"
# Newer xpu-smi builds dropped the legacy -m/-n short flags and no longer
# accept an "all devices" selector, so sample each device with the long flags.
# Informational only (logged, never parsed), so never let it abort the run.
for _dev in $(xpu-smi discovery | awk '/Device Name:/ {print $1}'); do
    xpu-smi dump --device "$_dev" --metrics 0,1,2,3,4,5,18,19,20 --number 1 2>&1 | tee -a "$LOG" || true
done

# === Host ↔ Device Bandwidth Test ===
step "Running H2D/D2H transfer_bw test"
# For accurate memory bandwidth benchmark
export NEOReadDebugKeys=1
export RenderCompressedBuffersEnabled=0
./tools/level-zero-tests/ze_peak -t transfer_bw 2>&1 | tee -a "$LOG"

# === Device ↔ Device Bandwidth Test ===
step "Copying .spv files"
cp ./tools/level-zero-tests/*.spv ./ 2>/dev/null || print_info "No .spv files to copy."

step "Running D2D global_bw test"
./tools/level-zero-tests/ze_peak -t global_bw 2>&1 | tee -a "$LOG"
export NEOReadDebugKeys=1
export RenderCompressedBuffersEnabled=1
export OverrideL1CachePolicyInSurfaceStateAndStateless=2

step "Cleaning up SPIR-V files"
rm -f *.spv

# === GEMM Test using MKL ===
MATRIX_MUL_MKL="$(resolve_package_executable matrix_mul_mkl || true)"
if [[ -n "${MATRIX_MUL_MKL}" ]]; then
    step "Running GEMM MKL test (int8) via ${MATRIX_MUL_MKL}"
    # Non-fatal: the battery runs under `set -e`, and a GEMM failure must not
    # discard the bandwidth results already collected. matrix_mul_mkl is a
    # prebuilt binary and can fail to start when its oneMKL runtime does not
    # match the installed oneAPI (e.g. it needs libmkl_sycl_blas.so.5 from
    # oneAPI 2025.x while the host has 2026.1, which ships .so.6).
    gemm_rc=0
    "${MATRIX_MUL_MKL}" int8 30720 -c 0 2>&1 | tee -a "$LOG" || gemm_rc=$?
    if [ "$gemm_rc" -ne 0 ]; then
        print_warn "int8 GEMM test failed (exit $gemm_rc) — continuing without it; the GEMM row will be N/A."
        missing_libs="$(ldd "${MATRIX_MUL_MKL}" 2>/dev/null | awk '/not found/ {print $1}' | paste -sd' ' -)"
        if [ -n "$missing_libs" ]; then
            print_warn "  Unresolved shared libraries: ${missing_libs}"
            print_warn "  This binary is prebuilt against a different oneAPI than the one installed here."
        fi
    fi
else
    print_warn "matrix_mul_mkl not found under package or PATH — skipping GEMM test."
fi

# === P2P Bandwidth Test ===
count=$(xpu-smi discovery 2>/dev/null | grep -c 'PCI BDF Address:' || true)
echo "Detected GPU count: $count"
P2P_SUPPORTED=0
if [ "$count" -ge 2 ]; then
    # ze_peer is the authoritative probe; it aborts when P2P is unavailable, so run it core-dump free
    step "Running ze_peer default test"
    p2p_status=0
    p2p_out="$(ulimit -c 0; ./tools/level-zero-tests/ze_peer -s 0 -d 1 2>&1)" || p2p_status=$?
    printf '%s\n' "$p2p_out" | tee -a "$LOG"

    if grep -q "do not have P2P capabilities" <<<"$p2p_out"; then
        print_warn "GPUs report no P2P capability - skipping remaining P2P tests."
    elif [ "$p2p_status" -ne 0 ]; then
        print_warn "P2P probe failed without a recognized capability message - skipping P2P and 1CCL."
    else
        P2P_SUPPORTED=1

        step_optional "Running ze_peer bi-directional write test" \
            ./tools/level-zero-tests/ze_peer -o write -t transfer_bw -s 0 -d 1 -b

        step_optional "Running ze_peer bi-directional read test" \
            ./tools/level-zero-tests/ze_peer -o read -t transfer_bw -s 0 -d 1 -b
    fi
    
#    if [ "$count" -ge 4 ]; then
#        step "Running ze_peer 2 pair uni-directional write test"
#        ./tools/level-zero-tests/ze_peer -o write -t transfer_bw --parallel_pair_targets 0:1,2:3 2>&1 | tee -a "$LOG"
#
#       step "Running ze_peer 2 pair bi-directional write test"
#        ./tools/level-zero-tests/ze_peer -o write -t transfer_bw --parallel_pair_targets 0:1,2:3 -b 2>&1 | tee -a "$LOG"
#    fi
else
    echo "GPU count < 2, no need to do P2P benchmark"
fi

# === 1CCL Benchmarking ===
function run_ccl_test() {
    local op=$1
    local outfile="$RESULT_DIR/${op}_outplace_128M.csv"

    step "Running 1CCL ${op} test"

    # Detect PCIe switch (Broadcom / LSI)
    local switch_info
    switch_info=$(lspci -nn | grep "0604" | grep -E "Broadcom|LSI" || true)

    if [ -n "$switch_info" ]; then
        echo "PCIe Switch Detected:"
        echo "$switch_info"
    else
        echo "No Broadcom/LSI PCIe Switch detected."
    fi

    # Build environment variables
    local envs=(
        "CCL_SYCL_TMP_BUF_SIZE=268435456"
        "CCL_ATL_TRANSPORT=ofi"
    )

    # Add barrier only for alltoall WITHOUT switch
    if [ "$op" = "alltoall" ] && [ -z "$switch_info" ]; then
        envs+=("CCL_SYCL_CCL_BARRIER=1")
    fi

    # Run benchmark
    env "${envs[@]}" mpirun -np 2 "${CCL_BENCHMARK_BIN}" \
        -a gpu -m usm -u device -e in_order \
        -l "$op" -i 50 -w 20 -f 512 -t 67108864 \
        -j off -p 0 -d float16 -q 0 \
        -o "$outfile" 2>&1 | tee -a "$LOG"

    # Check exit status
    if [ ${PIPESTATUS[0]} -eq 0 ]; then
        print_success "1CCL $op test completed. Output: $outfile"
    else
        print_error "1CCL $op test failed."
        exit 1
    fi
}

# === 1ccl benchmark ====
count=$(xpu-smi discovery 2>/dev/null | grep -c 'PCI BDF Address:' || true)
echo "Detected GPU count: $count"
if [ "$count" -lt 2 ]; then
    echo "GPU count < 2, no need to do 1ccl benchmark"
elif [ "$P2P_SUPPORTED" -ne 1 ]; then
    # multi-rank collectives import peer device memory via zeMemOpenIpcHandle, which needs P2P
    print_warn "No P2P capability between GPUs - skipping 1CCL benchmark."
else
    CCL_BENCHMARK_BIN="$(resolve_package_executable 1ccl_benchmark || true)"
    if [[ -z "${CCL_BENCHMARK_BIN}" ]]; then
        print_warn "1ccl_benchmark not found under package or PATH — skipping 1CCL tests."
    else
    run_ccl_test allreduce
    run_ccl_test allgather
    run_ccl_test alltoall
    fi
fi

# === Generate Report ====
board_type=$(get_board_type)
echo "Board type returned from function: $board_type"

# Select reference performance file based on board type
case "$board_type" in
    b70)
        reference_perf="results/reference_perf_b70.csv"
        ;;
    b60)
        reference_perf="results/reference_perf_b60.csv"
        ;;
    generic)
        reference_perf="results/reference_perf.csv"
        ;;
    *)
        echo "Unsupported board type: $board_type" >&2
        exit 1
        ;;
esac

python3 ./scripts/evaluation/gen_evaluation_report.py \
    "$RESULT_DIR/benchmark_detail_log.txt" \
    "$reference_perf" \
    "$RESULT_DIR/benchmark_report.csv"

# === Final Message ===
print_success "All tests completed."
print_info "Logs saved to: $LOG"
print_info "Result report saved in: $RESULT_DIR/benchmark_report.csv"
print_info "Result detailed log saved in: $RESULT_DIR/benchmark_detailed_log.txt"
