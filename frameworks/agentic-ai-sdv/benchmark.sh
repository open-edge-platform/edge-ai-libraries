#!/usr/bin/env bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

#
# benchmark.sh — orchestrator for 03-benchmarking (Tier 0/1/2 harnesses).
#
# Run against whatever inference server / Hermes gateway is already up:
#   setup     — Python venv + requirements.txt
#   baseline  — Tier-0 host/GPU microbenchmark (BENCH_PLATFORM_PACKAGE_ROOT)
#   run       — Tier-1 single-model vLLM API benchmark
#   sweep     — Tier-1 multi-model YAML sweep
#   agent     — Tier-2 agent E2E via Hermes gateway
#   video     — Direct video-analysis VLM benchmark fixture
#   report    — Aggregate runs/ into a spreadsheet
#
# Run `./benchmark.sh --help` for full usage.
#
set -euo pipefail

# Invoking via `sudo` must not read Hermes secrets from root's home.
if [[ "$EUID" -eq 0 && -n "${SUDO_USER:-}" && "$SUDO_USER" != root ]]; then
    REAL_HOME="$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6)"
    REAL_HOME="${REAL_HOME:-$HOME}"
else
    REAL_HOME="$HOME"
fi

case ":$PATH:" in
    *":$REAL_HOME/.local/bin:"*) ;;
    *) PATH="$REAL_HOME/.local/bin:$PATH"; export PATH ;;
esac

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BENCH_DIR="$REPO_ROOT/03-benchmarking"
LOG_DIR="$REPO_ROOT/logs"
HERMES_ENV="${HERMES_ENV:-$REAL_HOME/.hermes/.env}"

VERBOSE=0
DRY_RUN=0
NO_LOG=0
LOG_FILE=""

_ts() { date '+%Y-%m-%d %H:%M:%S'; }

_log_line() {
    local level="$1" msg="$2" line
    line="[$(_ts)] [$level] $msg"
    if [[ "$NO_LOG" -eq 0 && -n "$LOG_FILE" ]]; then
        printf '%s\n' "$line" >>"$LOG_FILE"
    fi
    case "$level" in
        DEBUG)
            if [[ "$VERBOSE" -eq 1 ]]; then
                printf '\033[2m%s\033[0m\n' "$line" >&2
            fi
            ;;
        INFO)  printf '\033[36m==>\033[0m %s\n' "$msg" ;;
        WARN)  printf '\033[33mWARN:\033[0m %s\n' "$msg" >&2 ;;
        ERROR) printf '\033[31mERROR:\033[0m %s\n' "$msg" >&2 ;;
    esac
    return 0
}

log_debug() { _log_line DEBUG "$1"; }
log_info()  { _log_line INFO  "$1"; }
log_warn()  { _log_line WARN  "$1"; }
log_error() { _log_line ERROR "$1"; }

init_logging() {
    [[ "$NO_LOG" -eq 1 ]] && return 0
    if [[ -z "$LOG_FILE" ]]; then
        mkdir -p "$LOG_DIR" 2>/dev/null || true
        LOG_FILE="$LOG_DIR/benchmark_$(date '+%Y%m%d_%H%M%S').log"
    elif [[ -d "$LOG_FILE" ]]; then
        LOG_FILE="${LOG_FILE%/}/benchmark_$(date '+%Y%m%d_%H%M%S').log"
    else
        mkdir -p "$(dirname "$LOG_FILE")" 2>/dev/null || true
    fi
    if ! ( : >"$LOG_FILE" ) 2>/dev/null; then
        LOG_FILE=""
        log_debug "Log file could not be created; running with stdout logging only"
        return 0
    fi
    log_debug "Log file: $LOG_FILE"
}

run_cmd() {
    local desc="$1" workdir="$2"
    shift 2
    log_debug "cwd=$workdir cmd: $*"
    if [[ "$DRY_RUN" -eq 1 ]]; then
        log_info "[dry-run] $desc"
        log_info "[dry-run] would run (in $workdir): $*"
        return 0
    fi
    log_info "$desc"
    local rc=0
    if [[ "$NO_LOG" -eq 1 || -z "$LOG_FILE" ]]; then
        if ( cd "$workdir" && "$@" ); then rc=0; else rc=$?; fi
    else
        local out_file tail_pid
        out_file="$(mktemp "${TMPDIR:-/tmp}/benchmark_cmd.XXXXXX")"
        tail -n +1 -f "$out_file" &
        tail_pid=$!
        if ( cd "$workdir" && "$@" ) >"$out_file" 2>&1; then rc=0; else rc=$?; fi
        sleep 0.3
        kill "$tail_pid" 2>/dev/null || true
        wait "$tail_pid" 2>/dev/null || true
        cat "$out_file" >>"$LOG_FILE" 2>/dev/null || true
        rm -f "$out_file"
    fi
    if [[ "$rc" -ne 0 ]]; then
        log_error "$desc — failed (exit $rc)"
    else
        log_debug "$desc — ok"
    fi
    return "$rc"
}

usage() {
    cat <<'EOF'
benchmark.sh — 03-benchmarking performance harness (Tier 0/1/2)

USAGE
  benchmark.sh [global flags] <action> [args]
  benchmark.sh --help

GLOBAL FLAGS
  -h, --help          Show this help and exit
  -v, --verbose       Print debug-level detail to the console (always logged)
  -n, --dry-run       Print commands instead of executing them
      --log-file PATH Write debug log to PATH instead of ./logs/benchmark_<timestamp>.log
      --no-log        Disable file logging entirely

ACTIONS
  setup           Create Python .venv and install requirements.txt (idempotent)
  baseline [ARGS] Tier-0 host/GPU baseline (BENCH_PLATFORM_PACKAGE_ROOT required)
  run [ARGS]      Tier-1 single-model benchmark (BENCH_BASE_URL / BENCH_MODEL required)
  sweep [ARGS]    Tier-1 multi-model sweep, e.g. --config multi_model_bench.yaml
  agent [ARGS]    Tier-2 agent E2E benchmark through the Hermes gateway
                  (BENCH_AGENT_API_KEY auto-derived from ~/.hermes/.env if unset)
  video [ARGS]    Direct video-analysis (VLM) benchmark on fixtures/video
                  (VIDEO / FRAMES / RUNS env overrides; defaults to lion_480p.mp4)
  report [ARGS]   Aggregate all runs/ results into a spreadsheet, e.g. --output report.xlsx

EXAMPLES
  ./benchmark.sh setup
  BENCH_PLATFORM_PACKAGE_ROOT=/path/to/offline ./benchmark.sh baseline
  BENCH_BASE_URL=http://localhost:8000/v1 BENCH_MODEL=qwen3.6-35b-a3b ./benchmark.sh run
  ./benchmark.sh agent --config agent_bench.yaml
  ./benchmark.sh agent --config agent_bench_video.yaml.example --scenario task_video_analysis
  ./benchmark.sh video
EOF
}

bench_setup() {
    if [[ -x "$BENCH_DIR/.venv/bin/python" ]]; then
        log_info "benchmark venv already present at $BENCH_DIR/.venv — reusing"
    else
        run_cmd "Creating benchmark venv" "$BENCH_DIR" python3 -m venv .venv
    fi
    if [[ "$DRY_RUN" -ne 1 ]] && ! "$BENCH_DIR/.venv/bin/python" -m pip --version >/dev/null 2>&1; then
        log_warn "pip missing inside .venv; bootstrapping it"
        if ! run_cmd "Bootstrapping pip via ensurepip" "$BENCH_DIR" "$BENCH_DIR/.venv/bin/python" -m ensurepip --upgrade; then
            run_cmd "Bootstrapping pip via get-pip.py" "$BENCH_DIR" bash -c \
                'curl -fsSL https://bootstrap.pypa.io/get-pip.py | "$1/.venv/bin/python"' _ "$BENCH_DIR"
        fi
    fi
    run_cmd "Installing benchmark requirements" "$BENCH_DIR" "$BENCH_DIR/.venv/bin/python" -m pip install -r requirements.txt
}

bench_venv_ready_or_fail() {
    if [[ ! -x "$BENCH_DIR/.venv/bin/python" && "$DRY_RUN" -ne 1 ]]; then
        log_error "benchmark venv missing. Run './benchmark.sh setup' first."
        return 1
    fi
}

bench_baseline() {
    local default_root="/opt/intel/multi-arc-bmg-offline-installer"
    if [[ -z "${BENCH_PLATFORM_PACKAGE_ROOT:-}" && -d "${default_root}/tools" && -d "${default_root}/scripts" ]]; then
        export BENCH_PLATFORM_PACKAGE_ROOT="${default_root}"
        log_info "Using BENCH_PLATFORM_PACKAGE_ROOT=${default_root}"
    fi
    if [[ -z "${BENCH_PLATFORM_PACKAGE_ROOT:-}" && "$DRY_RUN" -ne 1 ]]; then
        log_error "BENCH_PLATFORM_PACKAGE_ROOT is not set and ${default_root} is missing."
        log_error "Stage it with: sudo ./install.sh   (or sudo ./install.sh host setup)"
        log_error "Requires an Intel GPU, Ubuntu 24.04+, network for the offline tarball, and root."
        return 1
    fi
    run_cmd "run_platform_baseline.sh" "$BENCH_DIR" "$BENCH_DIR/run_platform_baseline.sh" "$@"
}

bench_run() {
    bench_venv_ready_or_fail || return 1
    run_cmd "bench.run_all" "$BENCH_DIR" "$BENCH_DIR/.venv/bin/python" -m bench.run_all "$@"
}

bench_sweep() {
    run_cmd "run_sweep.sh $*" "$BENCH_DIR" "$BENCH_DIR/run_sweep.sh" "$@"
}

bench_agent() {
    bench_venv_ready_or_fail || return 1
    if [[ -z "${BENCH_AGENT_API_KEY:-}" && -f "$HERMES_ENV" ]]; then
        BENCH_AGENT_API_KEY="$(sed -n 's/^API_SERVER_KEY=//p' "$HERMES_ENV" | head -n1)"
        export BENCH_AGENT_API_KEY
        [[ -n "$BENCH_AGENT_API_KEY" ]] && log_debug "Derived BENCH_AGENT_API_KEY from $HERMES_ENV"
    fi
    run_cmd "run_agent_bench.sh $*" "$BENCH_DIR" "$BENCH_DIR/run_agent_bench.sh" "$@"
}

bench_report() {
    bench_venv_ready_or_fail || return 1
    run_cmd "bench.compile_xlsx" "$BENCH_DIR" "$BENCH_DIR/.venv/bin/python" -m bench.compile_xlsx "$@"
}

bench_video() {
    local video_dir="$BENCH_DIR/fixtures/video"
    if [[ ! -x "$video_dir/run.sh" ]]; then
        log_error "missing $video_dir/run.sh"
        return 1
    fi
    if [[ -z "${PYTHON:-}" && -x "$BENCH_DIR/.venv/bin/python" ]]; then
        export PYTHON="$BENCH_DIR/.venv/bin/python"
    fi
    run_cmd "fixtures/video/run.sh $*" "$video_dir" "$video_dir/run.sh" "$@"
}

ACTION=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help|help) usage; exit 0 ;;
        -v|--verbose) VERBOSE=1; shift ;;
        -n|--dry-run) DRY_RUN=1; shift ;;
        --log-file) LOG_FILE="$2"; shift 2 ;;
        --no-log) NO_LOG=1; shift ;;
        *) break ;;
    esac
done

init_logging
log_debug "argv: action='${1:-}' rest='${*:2}'"

if [[ $# -eq 0 ]]; then
    usage
    exit 2
fi

ACTION="$1"
shift

case "$ACTION" in
    setup) bench_setup "$@" ;;
    baseline) bench_baseline "$@" ;;
    run) bench_run "$@" ;;
    sweep) bench_sweep "$@" ;;
    agent) bench_agent "$@" ;;
    video) bench_video "$@" ;;
    report) bench_report "$@" ;;
    *)
        log_error "Unknown action: $ACTION"
        usage
        exit 2
        ;;
esac
