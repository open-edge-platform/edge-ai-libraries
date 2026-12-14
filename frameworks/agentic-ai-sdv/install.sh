#!/usr/bin/env bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

#
# install.sh — unified orchestrator for the AI Agentic SDV monorepo.
#
# Wraps the existing sub-projects behind one consistent CLI without changing
# how any of them work on their own:
#   01-host-installer    host/GPU/podman prep + vanilla Hermes install/config
#   02-local-inferencing vLLM OpenAI-compatible inference server (deploy.sh)
#   06-demo-retailer     "EdgeMart" POS/agent demo (docker compose stack)
#
# Benchmarking (03-benchmarking) is orchestrated separately: ./benchmark.sh
#
# Run with no arguments for the full bootstrap (host if needed + agent + demo).
# Independent stages, composable in any order:
#   host setup   — one-time, sudo, system packages (GPU stack + podman)
#   agent setup  — Hermes + model + gateway, dynamically wired together
#   demo setup   — EdgeMart docker compose stack on top of a running agent
#
# Nothing here hardcodes a model/port pair: `agent setup --model NAME` reads
# NAME's VLLM_PORT / HF_MODEL_ID straight out of 02-local-inferencing/deploy.conf
# and wires that same port into Hermes's model.base_url, so pointing at
# a different model on a different port is just a different --model value.
#
# Run `./install.sh --help` for full usage.
#
set -euo pipefail

# Invoking via `sudo` (e.g. to bind the EdgeMart frontend's privileged port 80)
# must not redirect Hermes/vLLM state into root's home: resolve the real user
# so Hermes/MCP/model-container operations still run as (and target) them.
if [[ "$EUID" -eq 0 && -n "${SUDO_USER:-}" && "$SUDO_USER" != root ]]; then
    REAL_USER="$SUDO_USER"
    REAL_HOME="$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6)"
    REAL_HOME="${REAL_HOME:-$HOME}"
else
    REAL_USER="$(id -un)"
    REAL_HOME="$HOME"
fi

case ":$PATH:" in
    *":$REAL_HOME/.local/bin:"*) ;;
    *) PATH="$REAL_HOME/.local/bin:$PATH"; export PATH ;;
esac

# A host HTTP proxy would swallow our localhost readiness/health probes — the
# inference server (vLLM/OVMS), Hermes gateway, and demo backend all live on
# 127.0.0.1, and curl honours http_proxy for loopback unless it's whitelisted.
# (This is exactly why the OVMS docs prefix every curl with no_proxy=127.0.0.1.)
# Append loopback to no_proxy/NO_PROXY so our probes — and the child deploy
# scripts — reach local services directly, without changing how real external
# hosts (Hugging Face, pip, apt) are proxied.
_loopback_no_proxy="localhost,127.0.0.1,::1"
if [[ -n "${no_proxy:-}" ]]; then no_proxy="${no_proxy},${_loopback_no_proxy}"; else no_proxy="$_loopback_no_proxy"; fi
if [[ -n "${NO_PROXY:-}" ]]; then NO_PROXY="${NO_PROXY},${_loopback_no_proxy}"; else NO_PROXY="$_loopback_no_proxy"; fi
export no_proxy NO_PROXY

# as_real_user <cmd...> — runs as REAL_USER (dropping root) whenever install.sh
# itself is running as root via sudo; a no-op otherwise. Used for every
# Hermes/MCP/vLLM-container operation so they stay scoped to the invoking
# user's rootless podman store and ~/.hermes, regardless of how install.sh itself
# was invoked (only the demo compose stack needs actual root, for port 80).
as_real_user() {
    if [[ "$EUID" -eq 0 && "$REAL_USER" != root ]]; then
        # sudo resets the environment, so pass the loopback no_proxy whitelist
        # through explicitly for any child that probes local services.
        sudo -u "$REAL_USER" -H env "PATH=$REAL_HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin" "no_proxy=$no_proxy" "NO_PROXY=$NO_PROXY" "$@"
    else
        "$@"
    fi
}

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOST_DIR="$REPO_ROOT/01-host-installer"
INFER_DIR="$REPO_ROOT/02-local-inferencing"
DEMO_DIR="$REPO_ROOT/06-demo-retailer"
LOG_DIR="$REPO_ROOT/logs"

# restore_repo_ownership — install.sh is meant for a normal user; under
# `sudo ./install.sh` anything it creates in the tree (logs/, caches, .env) would
# otherwise end up root-owned and break the next plain run. Hand stray files
# back to the real user. Only for user-owned checkouts (tarball/clone in $HOME):
# the .deb tree under /opt/intel stays root-owned with group access (postinst).
restore_repo_ownership() {
    [[ "$EUID" -eq 0 && "$REAL_USER" != root ]] || return 0
    [[ "$(stat -c %U "$REPO_ROOT" 2>/dev/null)" == "$REAL_USER" ]] || return 0
    local group
    group="$(id -gn "$REAL_USER" 2>/dev/null)" || return 0
    find "$REPO_ROOT" -xdev ! -user "$REAL_USER" -exec chown -h "$REAL_USER:$group" {} + 2>/dev/null || true
    # A --log-file outside the tree, but only inside the user's home.
    if [[ -n "${LOG_FILE:-}" && -e "$LOG_FILE" && "$LOG_FILE" == "$REAL_HOME"/* ]]; then
        chown -h "$REAL_USER:$group" "$LOG_FILE" 2>/dev/null || true
    fi
}
# Now: repair leftovers from an earlier sudo run (or one killed before its
# trap fired). On exit: cover everything this run created.
restore_repo_ownership
trap restore_repo_ownership EXIT

# Used by setup/quickstart when --model is omitted. Must be an active
# (uncommented) `model` line in the backend's config file — everything
# downstream (port, Hermes model wiring, wait-for-ready) is derived from that
# file, never hardcoded here.
#   vLLM: 02-local-inferencing/deploy.conf
#   OVMS: 02-local-inferencing/deploy-ovms.conf
#   SGLang: 02-local-inferencing/deploy-sglang.conf
DEFAULT_MODEL="qwen3.6-35b-a3b"
DEFAULT_MODEL_OVMS="qwen3.6-35b-a3b-int4"
DEFAULT_MODEL_SGLANG="sglang-qwen3.5-4b"

# Inference backend: vLLM (default) or OVMS (OpenVINO Model Server). Opt into
# OVMS with `--backend ovms`/`--ovms` on setup, or INFER_BACKEND=ovms. OVMS
# serves pre-converted INT4/INT8 IR on ports 8100+ with an OpenAI-compatible API
# under /v3 (readiness on /v1/config), vs vLLM's 8000+ and /v1.
INFER_BACKEND_FROM_ENV="${INFER_BACKEND:+1}"
INFER_BACKEND="${INFER_BACKEND:-vllm}"

# SGLang is opt-in; GPU-based automatic selection remains vLLM/OVMS.
validate_infer_backend() {
    case "$INFER_BACKEND" in
        vllm|ovms|sglang) return 0 ;;
        *) log_error "Unknown backend '$INFER_BACKEND' (expected: vllm, ovms or sglang)"; return 2 ;;
    esac
}

# host_has_discrete_gpu — 0 when any render node is not the Intel iGPU at PCI 00:02.0
# (same heuristic as 02-local-inferencing/start.sh). 1 when only iGPU or no render nodes.
host_has_discrete_gpu() {
    local dev addr found=0
    for dev in /sys/class/drm/renderD*/device; do
        [[ -e "$dev" ]] || continue
        found=1
        addr="$(basename "$(readlink -f "$dev" 2>/dev/null || true)")"
        case "$addr" in
            *:00:02.0) ;;
            *) return 0 ;;
        esac
    done
    [[ "$found" -eq 1 ]] && return 1
    return 1
}

# apply_infer_backend_auto — pick vLLM on dGPU, OVMS on iGPU-only / no discrete GPU.
# Skipped when SETUP_BACKEND_EXPLICIT=1 or INFER_BACKEND_AUTO=0.
apply_infer_backend_auto() {
    [[ "${SETUP_BACKEND_EXPLICIT:-0}" -eq 1 ]] && return 0
    [[ "${INFER_BACKEND_AUTO:-1}" == "0" ]] && return 0
    if host_has_discrete_gpu; then
        INFER_BACKEND=vllm
        log_info "Auto-selected inference backend: vllm (discrete GPU detected)"
    else
        INFER_BACKEND=ovms
        log_info "Auto-selected inference backend: ovms (no discrete GPU — iGPU-only or no render node yet)"
    fi
}

_resolve_setup_model_default() {
    local model_explicit="${1:-0}"
    [[ "$model_explicit" -eq 1 ]] && return 0
    case "$INFER_BACKEND" in
        ovms) SETUP_MODEL="$DEFAULT_MODEL_OVMS" ;;
        sglang) SETUP_MODEL="$DEFAULT_MODEL_SGLANG" ;;
        *) SETUP_MODEL="$DEFAULT_MODEL" ;;
    esac
}

HERMES_CONFIG="${HERMES_CONFIG:-$REAL_HOME/.hermes/config.yaml}"
HERMES_ENV="${HERMES_ENV:-$REAL_HOME/.hermes/.env}"
GATEWAY_PORT="${GATEWAY_PORT:-3001}"

# EdgeMart demo helpers (compose, .env prep, MCP registration, gateway lifecycle)
# live with the demo project so install.sh and a standalone ./deploy.sh share one
# implementation. Sourced after the vars above so the REAL_HOME-based
# HERMES_CONFIG/HERMES_ENV/GATEWAY_PORT win over the lib's rootless `:-` defaults.
# The state-mutating helpers (ensure_demo_env, ensure_hermes_env, gateway_up,
# mcp_register_and_reload) must run as the real user, so install.sh reaches them
# through `as_real_user ... deploy.sh <subcommand>` (see _demo_deploy) rather than
# calling them directly under sudo; read-only gateway_ready is safe to call here.
# shellcheck source=06-demo-retailer/lib/stack-common.sh
source "$DEMO_DIR/lib/stack-common.sh"

# ---------------------------------------------------------------------------
# Runtime flags (overridable by global CLI flags, parsed below)
# ---------------------------------------------------------------------------
VERBOSE=0
DRY_RUN=0
NO_LOG=0
LOG_FILE=""

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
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
        LOG_FILE="$LOG_DIR/install_$(date '+%Y%m%d_%H%M%S').log"
    elif [[ -d "$LOG_FILE" ]]; then
        LOG_FILE="${LOG_FILE%/}/install_$(date '+%Y%m%d_%H%M%S').log"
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

# run_cmd <description> <workdir> <cmd...>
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
        # A daemon the command leaves running would keep a `| tee` pipe (and
        # this function) blocked long after the command itself exited, so
        # capture through a temp file instead.
        local out_file tail_pid
        out_file="$(mktemp "${TMPDIR:-/tmp}/install_cmd.XXXXXX")"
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

# ---------------------------------------------------------------------------
# Usage
# ---------------------------------------------------------------------------
usage() {
    cat <<'EOF'
install.sh — unified orchestrator for the AI Agentic SDV monorepo

USAGE
  install.sh [global flags] [options]     Bootstrap: host (if needed) + full EdgeMart demo
  install.sh [global flags] <stage> [action] [args/options]
  install.sh --help
  install.sh <stage> --help

  With no stage, runs the full bootstrap (idempotent). Inference backend is chosen
  automatically: vLLM when a discrete GPU is present, OVMS on iGPU-only hosts —
  override with --vllm or --ovms.

GLOBAL FLAGS
  -h, --help          Show this help and exit
  -v, --verbose       Print debug-level detail to the console (always logged)
  -n, --dry-run       Print commands instead of executing them
      --log-file PATH Write debug log to PATH instead of ./logs/install_<timestamp>.log
      --no-log        Disable file logging entirely

COMMON
  install.sh              Full bootstrap: host (if needed) + agent + demo (idempotent)
                          Backend auto-selected from GPU: dGPU → vLLM, else OVMS.
                          Override with --ovms / --vllm / --sglang; pick --model NAME.
  install.sh doctor       Read-only prerequisite + Hermes pin check
  install.sh status       Aggregate read-only report: host + agent + demo

STAGES (noun then action)

  host            (01-host-installer)
    check           Read-only: OS version, Intel GPU, /dev/dri, podman/docker
    setup           [sudo] Install Intel GPU stack + podman (system-wide)
    hermes [ARGS]   Install vanilla Hermes + point model at local endpoint (see host --help)

  agent           (Hermes CLI + gateway + MCP, pointed at the inference server)
    setup [--model NAME] [--backend vllm|ovms|sglang] [-n]
                    Point Hermes at the model, pull+start it, start gateway
    status          Status of inference server + Hermes gateway
    down            Stop the Hermes gateway (inference server left running)

  inference       (02-local-inferencing, alias: infer)
    Add --ovms (or --backend ovms) before/after the action to target the OVMS
    stack (deploy-ovms.sh) instead of vLLM (deploy.sh). Default is vLLM.
    Add --sglang to target Intel XPU SGLang (deploy-sglang.sh).
    pull [NAME...]  Download model weights (all configured if omitted)
    up NAME         Stop other models, start NAME (exclusive GPU use)
    down [NAME...]  Stop model container(s) (all if omitted)
    status          Container state + readiness per model
    logs NAME       Follow container logs for NAME
    stop [ARGS]     Low-level stop of the selected backend's container
    measure [ARGS]  Quick throughput probe (vLLM or SGLang)

  demo            (06-demo-retailer "EdgeMart", alias: edgemart)
    setup [--model NAME] [--ovms|--vllm|--sglang]  Full e2e setup
    up [ARGS]       Build and start postgres+backend+frontend+mqtt+qmmd
    down [ARGS]     Stop the stack (ARGS e.g. -v to also wipe volumes)
    reset           Stop+remove demo/inference containers, rebuild, restart
    status          docker compose ps + backend health check
    logs [SERVICE]  Follow logs for SERVICE (all services if omitted)

DEPRECATED (still work, emit a warning)
  setup <target>      Use the stage verbs instead (host/agent/demo setup)
  quickstart          Use './install.sh' (bootstrap) or 'demo setup'
  infra <action>      Renamed to 'agent'

EXAMPLES
  install.sh                            # fresh machine → host + demo (auto vLLM/OVMS)
  install.sh doctor
  install.sh host check
  sudo ./install.sh host setup
  install.sh agent setup --model qwen3.6-35b-a3b
  install.sh demo setup  --model gemma4-e4b
  install.sh inference up qwen3-8b     # switch model; re-run agent/demo setup to re-route
  install.sh status
  install.sh --dry-run demo setup
EOF
}

host_help() {
    cat <<'EOF'
Usage: install.sh host <action> [args]

Stage: host (01-host-installer — Intel GPU driver stack + Podman container engine)

Actions:
  check           Read-only: OS version, Intel GPU presence, /dev/dri, podman/docker
  setup           [sudo] Install Intel GPU stack + podman (destructive / system-wide)
  hermes [ARGS]   Install vanilla Hermes (if missing) and point its default
                  model at a local endpoint via 'hermes config set'
                  (thin passthrough to hermes-hybrid-setup.sh --help for ARGS)
                  e.g. host hermes --run-installer --model NAME --base-url URL
EOF
}

agent_help() {
    cat <<'EOF'
Usage: install.sh agent <action> [options]

Stage: agent (Hermes CLI + gateway + MCP, pointed at a local inference server)

Actions:
  setup [OPTIONS] Point Hermes at the model, pull+start it, start gateway
                  Options:
                    --model NAME       Model from the backend's config file
                                       (default: qwen3.6-35b-a3b for vLLM,
                                        qwen3.6-35b-a3b-int4 for OVMS,
                                        sglang-qwen3.5-4b for SGLang)
                    --backend vllm|ovms|sglang  Force inference backend
                    --ovms / --vllm / --sglang  Backend shortcuts
                    -n, --dry-run      Preview actions without executing
  status          Show status of inference server and Hermes gateway
  down            Stop the Hermes gateway (inference server left running)

Note: 'infra' is the former name of this stage and still works (deprecated).
EOF
}

infer_help() {
    cat <<'EOF'
Usage: install.sh inference <action> [args]
       install.sh infer <action> [args]

Stage: inference (02-local-inferencing — vLLM, OVMS or Intel XPU SGLang)

Backend selection (default vLLM):
  --backend vllm|ovms|sglang  Target the selected backend's deploy script
  --ovms / --vllm / --sglang  Shortcuts; before or after the action
  (INFER_BACKEND=sglang env var also works)

Actions:
  pull [NAME...]  Download model weights (all configured models if omitted)
  up NAME         Stop other models, start NAME (exclusive GPU use)
  down [NAME...]  Stop model container(s) (all if omitted)
  status          Show container state + readiness per model
  logs NAME       Follow container logs for NAME
  stop [ARGS]     Low-level stop of the selected backend's container
  measure [ARGS]  Quick throughput probe (vLLM or SGLang; set MODEL and port)
EOF
}

demo_help() {
    cat <<'EOF'
Usage: install.sh demo <action> [args]
       install.sh edgemart <action> [args]

Stage: demo (06-demo-retailer — "EdgeMart" POS docker compose stack)

Actions:
  setup [OPTIONS] End-to-end setup (agent + demo compose stack)
                  Options: --model NAME, --backend vllm|ovms|sglang,
                           --ovms/--vllm/--sglang,
                           -n/--dry-run
  up [ARGS]       Build and start postgres+backend+frontend+mqtt+qmmd (detached)
  down [ARGS]     Stop the stack (ARGS e.g. -v to also wipe volumes)
  reset           Stop demo containers, remove them, rebuild images, restart fresh
  status          docker compose ps + backend health check
  logs [SERVICE]  Follow logs for SERVICE (all services if omitted)

Environment:
  REBUILD_DEMO=Y               Force EdgeMart image rebuild (see 06-demo-retailer/deploy.sh)
  INSTALL_DEMO_REBUILD=1       Alias for REBUILD_DEMO
  INSTALL_DEMO_PRUNE_DANGLING=0  Keep dangling images after a rebuild (default: prune them)

Project script: 06-demo-retailer/deploy.sh up|down|status|logs|mcp|gateway
  (run standalone from that directory; up also preps .env, registers the
   EdgeMart MCP tools and reloads the Hermes gateway)
EOF
}

setup_help() {
    cat <<'EOF'
Usage: install.sh setup [target] [options]   (DEPRECATED)

'setup <target>' is kept for backward compatibility. Prefer the stage verbs:
  install.sh host setup
  install.sh agent setup
  install.sh demo setup
Or just run './install.sh' for the full bootstrap.

Targets (mapped to the new verbs):
  host            → host setup
  agent | infra   → agent setup  (Hermes + local model + gateway, no demo compose)
  demo            → demo setup   (agent + EdgeMart demo compose stack) [default]

Options (agent / demo / bootstrap):
  --model NAME         Model to pull and deploy, from the backend's config file
                       (SGLang default: sglang-qwen3.5-4b)
  --backend vllm|ovms|sglang  Force backend (else auto: dGPU→vLLM, else→OVMS)
  --ovms / --vllm / --sglang  Backend shortcuts
  -n, --dry-run        Preview actions without executing
  -v, --verbose        Verbose logging output
  -h, --help           Show this help
EOF
}

# ---------------------------------------------------------------------------
# host stage
# ---------------------------------------------------------------------------
host_check() {
    log_info "Host precondition check (read-only)"
    if [[ -r /etc/os-release ]]; then
        . /etc/os-release
        log_info "OS: ${PRETTY_NAME:-unknown} (id=${ID:-?} version_id=${VERSION_ID:-?})"
    else
        log_warn "/etc/os-release not readable; cannot determine OS"
    fi

    if command -v lspci >/dev/null 2>&1; then
        if lspci -nn -d 8086: 2>/dev/null | grep -q .; then
            log_info "Intel GPU(s) detected:"
            lspci -nn -d 8086: | sed 's/^/    /'
        else
            log_warn "No Intel GPU (vendor 8086) detected via lspci"
        fi
    else
        log_warn "lspci not found; cannot detect Intel GPU"
    fi

    if compgen -G "/dev/dri/render*" >/dev/null 2>&1; then
        log_info "/dev/dri render nodes present: $(ls /dev/dri/render* 2>/dev/null | tr '\n' ' ')"
    else
        log_warn "No /dev/dri render nodes found"
    fi

    for bin in podman docker; do
        if command -v "$bin" >/dev/null 2>&1; then
            log_info "$bin: $($bin --version 2>&1 | head -n1)"
        else
            log_warn "$bin not found on PATH"
        fi
    done
}

host_setup() {
    log_warn "host setup installs Intel GPU/podman packages and may change system-wide config."
    if [[ "$(id -u)" -eq 0 ]]; then
        run_cmd "Running agent-install-omix.sh (root)" "$HOST_DIR" bash "$HOST_DIR/agent-install-omix.sh"
    else
        run_cmd "Running agent-install-omix.sh (root)" "$HOST_DIR" sudo bash "$HOST_DIR/agent-install-omix.sh"
    fi
}

# host_sync_apt_packages — re-run only the PACKAGES apt install from agent-install-omix.sh.
# Idempotent: picks up newly added installer deps without redoing Intel/bundle stamped steps.
host_sync_apt_packages() {
    if [[ "${INSTALL_SKIP_HOST:-0}" == "1" || "${INSTALL_SKIP_HOST_APT_SYNC:-0}" == "1" ]]; then
        return 0
    fi
    if ! host_environment_ready; then
        return 0
    fi
    if [[ "$DRY_RUN" -eq 1 ]]; then
        log_info "[dry-run] would sync host apt packages (agent-install-omix.sh AGENT_INSTALL_APT_ONLY=1)"
        return 0
    fi
    log_info "Syncing host apt packages from 01-host-installer (installs any new PACKAGES entries)"
    if [[ "$(id -u)" -eq 0 ]]; then
        run_cmd "Host apt package sync" "$HOST_DIR" env AGENT_INSTALL_APT_ONLY=1 bash "$HOST_DIR/agent-install-omix.sh"
    else
        run_cmd "Host apt package sync" "$HOST_DIR" sudo env AGENT_INSTALL_APT_ONLY=1 bash "$HOST_DIR/agent-install-omix.sh"
    fi
}

host_hermes() {
    run_cmd "Running hermes-hybrid-setup.sh" "$HOST_DIR" as_real_user "$HOST_DIR/hermes-hybrid-setup.sh" "$@"
}

HERMES_PIN_FILE="$HOST_DIR/hermes-pinned.version"

# doctor_hermes_pin — report pinned vs installed Hermes release (read-only).
doctor_hermes_pin() {
    local pin_tag="" dir="${REAL_HOME}/.hermes/hermes-agent" want have desc=""
    if [[ -f "$HERMES_PIN_FILE" ]]; then
        # shellcheck source=hermes-pinned.version
        source "$HERMES_PIN_FILE"
        pin_tag="${HERMES_PIN_TAG:-}"
    fi
    log_info "Hermes pin (from $(basename "$HERMES_PIN_FILE")):"
    if [[ -z "$pin_tag" ]]; then
        log_warn "  [unset] no HERMES_PIN_TAG in $HERMES_PIN_FILE"
        return 0
    fi
    log_info "  pinned release: $pin_tag"
    if ! command -v hermes >/dev/null 2>&1; then
        log_warn "  [missing] hermes not on PATH (run: ./install.sh agent setup)"
        return 0
    fi
    log_info "  [ok] hermes -> $(command -v hermes)"
    if [[ ! -d "$dir/.git" ]]; then
        log_warn "  [unknown] no git checkout at $dir — cannot verify pin"
        return 0
    fi
    git -C "$dir" fetch origin "refs/tags/${pin_tag}:refs/tags/${pin_tag}" 2>/dev/null \
        || git -C "$dir" fetch --tags origin 2>/dev/null || true
    want="$(git -C "$dir" rev-parse "${pin_tag}^{commit}" 2>/dev/null || true)"
    have="$(git -C "$dir" rev-parse HEAD 2>/dev/null || true)"
    desc="$(git -C "$dir" describe --tags --exact-match 2>/dev/null || git -C "$dir" rev-parse --short HEAD 2>/dev/null || true)"
    if [[ -z "$want" || -z "$have" ]]; then
        log_warn "  [unknown] could not compare checkout to $pin_tag"
        return 0
    fi
    if [[ "$want" == "$have" ]]; then
        log_info "  [ok] install matches pin ($desc)"
    else
        log_warn "  [drift] installed $desc — expected $pin_tag ($want)"
        log_warn "         Re-sync: ./install.sh agent setup   (or demo setup)"
    fi
}

# Artifacts that ONLY 01-host-installer/agent-install-omix.sh produces. Used to
# tell a genuinely prepared host apart from a clean machine that merely ships a
# container runtime (see host_environment_ready).
HOST_INSTALL_STAMP_DIR="/var/lib/agent-install-omix/done"
HOST_PODMAN_REGISTRIES_DROPIN="/etc/containers/registries.conf.d/000-agent-install-omix-docker-io.conf"

# host_environment_ready — true only when the host installer has actually run.
# podman/docker and /dev/dri/render* exist on many base images even when the
# Intel host stack was never installed (the kernel i915/xe driver always creates
# a render node), so those alone are NOT enough: a clean machine would be
# mistaken for a prepared one and 01-host-installer silently skipped. We also
# require a concrete artifact that agent-install-omix.sh writes — the docker.io
# short-name registry drop-in (what lets deploy.sh pull intel/… images) or the
# installer's stamp dir. Prepared the host another way? Set INSTALL_SKIP_HOST=1.
host_environment_ready() {
    command -v podman >/dev/null 2>&1 || return 1
    command -v docker >/dev/null 2>&1 || return 1
    compgen -G "/dev/dri/render*" >/dev/null 2>&1 || return 1
    [[ -f "$HOST_PODMAN_REGISTRIES_DROPIN" ]] && return 0
    [[ -d "$HOST_INSTALL_STAMP_DIR" ]] && compgen -G "$HOST_INSTALL_STAMP_DIR/*" >/dev/null 2>&1 && return 0
    return 1
}

# _as_real_user_systemd <cmd...> — as_real_user plus the env `systemctl --user`
# needs; sudo strips XDG_RUNTIME_DIR, so the user manager is unreachable without it.
_as_real_user_systemd() {
    local uid
    uid="$(id -u "$REAL_USER")"
    as_real_user env "XDG_RUNTIME_DIR=/run/user/$uid" \
        "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$uid/bus" "$@"
}

# _podman_socket_ping <socket> — true when the Podman API behind it answers.
_podman_socket_ping() {
    local out
    out="$(_as_real_user_systemd curl -s --max-time 3 --unix-socket "$1" http://d/_ping 2>/dev/null || true)"
    [[ "$out" == OK ]]
}

# ensure_podman_socket — the real user's rootless Podman API socket backs the
# docker-compatible API (docker compose / docker-compose on podman-docker hosts
# talk to it via DOCKER_HOST). Enable + start it, then confirm the API answers.
# Warn-only: podman-compose drives podman directly and doesn't need the socket.
ensure_podman_socket() {
    command -v podman >/dev/null 2>&1 || return 0
    local uid sock elapsed=0
    uid="$(id -u "$REAL_USER")"
    sock="/run/user/$uid/podman/podman.sock"
    if [[ "$DRY_RUN" -eq 1 ]]; then
        log_info "[dry-run] would ensure podman.socket (user $REAL_USER) is enabled and $sock answers"
        return 0
    fi
    if [[ ! -d "/run/user/$uid" ]]; then
        log_warn "No systemd user session for $REAL_USER (/run/user/$uid missing) — can't manage podman.socket."
        log_warn "Log in as $REAL_USER (or: sudo loginctl enable-linger $REAL_USER) and re-run."
        return 0
    fi
    if _as_real_user_systemd systemctl --user is-active -q podman.socket 2>/dev/null \
        && _podman_socket_ping "$sock"; then
        log_info "Podman API socket ready ($sock)"
    else
        log_info "Enabling Podman API socket for $REAL_USER (systemctl --user enable --now podman.socket)"
        _as_real_user_systemd systemctl --user enable --now podman.socket \
            || { log_warn "Could not enable podman.socket for $REAL_USER — docker compose via the Podman API may fail."; return 0; }
        until _podman_socket_ping "$sock"; do
            if [[ "$elapsed" -ge 15 ]]; then
                log_warn "podman.socket is enabled but $sock did not answer /_ping within 15s."
                log_warn "Check: systemctl --user status podman.socket podman.service"
                return 0
            fi
            sleep 1
            elapsed=$((elapsed + 1))
        done
        log_info "Podman API socket ready ($sock)"
    fi
    # Without lingering, the user manager (and this socket, plus restart-policy
    # containers) stops when the last session of $REAL_USER logs out.
    if [[ "$(loginctl show-user "$REAL_USER" -P Linger 2>/dev/null || true)" != yes ]]; then
        log_warn "Lingering is off for $REAL_USER: podman.socket and the demo containers stop at logout."
        log_warn "To keep them running: sudo loginctl enable-linger $REAL_USER"
    fi
}

# ---------------------------------------------------------------------------
# inference stage
# ---------------------------------------------------------------------------
infer_deploy() {
    local action="$1"; shift
    local script="deploy.sh"
    case "$INFER_BACKEND" in
        ovms) script="deploy-ovms.sh" ;;
        sglang) script="deploy-sglang.sh" ;;
    esac
    run_cmd "$script $action $*" "$INFER_DIR" as_real_user "$INFER_DIR/$script" "$action" "$@"
}

infer_stop() {
    local script="stop.sh"
    case "$INFER_BACKEND" in
        ovms) script="stop-ovms.sh" ;;
        sglang) script="stop-sglang.sh" ;;
    esac
    run_cmd "$script $*" "$INFER_DIR" as_real_user "$INFER_DIR/$script" "$@"
}
infer_measure() {
    case "$INFER_BACKEND" in
        sglang)
            local model_id="${HF_MODEL_ID:-Qwen/Qwen3-0.6B}"
            run_cmd "measurement.sh (SGLang)" "$INFER_DIR" as_real_user env \
                "VLLM_HOST=${SGLANG_HOST:-127.0.0.1}" "VLLM_PORT=${SGLANG_PORT:-8300}" \
                "MODEL=${MODEL:-${model_id##*/}}" "$INFER_DIR/measurement.sh" "$@"
            ;;
        ovms) log_error "measurement.sh requires a /v1 endpoint; use the benchmark harness for OVMS"; return 2 ;;
        *) run_cmd "measurement.sh" "$INFER_DIR" as_real_user "$INFER_DIR/measurement.sh" "$@" ;;
    esac
}

# resolve_model_endpoint <model-name> -> sets REPLY_PORT / REPLY_HERMES_MODEL /
# REPLY_BASE_PATH / REPLY_READY_PATH by reading the active backend's config file.
# This is the single place port/model/API-path derivation happens, so every
# caller (infra/demo setup, wait_for_ready, Hermes wiring) stays dynamic and
# backend-agnostic.
#   vLLM: deploy.conf, VLLM_PORT/HF_MODEL_ID, chat /v1, readiness /v1/models
#   OVMS: deploy-ovms.conf, OVMS_PORT/OVMS_MODEL_ID, chat /v3, readiness /v1/config
resolve_model_endpoint() {
    local model="$1" conf_file port_key id_key conf_line default_port
    REPLY_BASE_PATH="v1"; REPLY_READY_PATH="v1/models"
    if [[ "$INFER_BACKEND" == ovms ]]; then
        conf_file="$INFER_DIR/deploy-ovms.conf"; port_key="OVMS_PORT"; id_key="OVMS_MODEL_ID"
        default_port="8100"
        REPLY_BASE_PATH="v3"; REPLY_READY_PATH="v1/config"
    elif [[ "$INFER_BACKEND" == sglang ]]; then
        conf_file="$INFER_DIR/deploy-sglang.conf"; port_key="SGLANG_PORT"; id_key="HF_MODEL_ID"
        default_port="8300"
    else
        conf_file="$INFER_DIR/deploy.conf"; port_key="VLLM_PORT"; id_key="HF_MODEL_ID"
        default_port="8000"
    fi
    conf_line="$(awk -v name="$model" '$1 == "model" && $2 == name { print; exit }' "$conf_file")" || return 1
    if [[ -z "$conf_line" ]]; then
        if [[ "$DRY_RUN" -eq 1 ]]; then
            log_warn "[dry-run] Model '$model' not found in $(basename "$conf_file") (using preview defaults)"
            REPLY_PORT="$default_port"
            REPLY_HERMES_MODEL="$model"
            return 0
        fi
        log_error "Model '$model' not found in $conf_file"
        return 1
    fi
    # These fields are optional in the config; a non-matching grep must not trip set -e.
    REPLY_PORT="$(grep -oE "${port_key}=[0-9]+" <<<"$conf_line" | head -n1 | cut -d= -f2 || true)"
    [[ -z "$REPLY_PORT" ]] && REPLY_PORT="$default_port"
    # Served model name Hermes must send — differs by backend:
    #   vLLM: deploy.sh/start.sh set --served-model-name to the BASENAME of
    #         HF_MODEL_ID (e.g. Qwen3.6-35B-A3B).
    #   OVMS: start-ovms.sh serves via `--source_model $OVMS_MODEL_ID` with no
    #         `--model_name`, so the graph is registered under the FULL id
    #         (e.g. OpenVINO/Qwen3.6-35B-A3B-int4-ov). Sending the basename gets
    #         a 404 "Mediapipe graph definition ... not found".
    local raw_id
    raw_id="$(grep -oE "${id_key}=[^ ]+" <<<"$conf_line" | head -n1 | cut -d= -f2 || true)"
    if [[ "$INFER_BACKEND" == ovms ]]; then
        REPLY_HERMES_MODEL="${raw_id:-$model}"
    else
        REPLY_HERMES_MODEL="$(sed 's#.*/##' <<<"$raw_id" || true)"
        REPLY_HERMES_MODEL="${REPLY_HERMES_MODEL:-$model}"
    fi
}

# Poll http://127.0.0.1:<port>/<ready_path> until it returns 200 or timeout.
# ready_path defaults to v1/models (vLLM); OVMS callers pass v1/config.
wait_for_inference_ready() {
    local port="$1" timeout="${2:-300}" ready_path="${3:-v1/models}" interval=5 elapsed=0 code
    local url="http://127.0.0.1:${port}/${ready_path}"
    log_info "Waiting for inference server on port $port to become ready (timeout ${timeout}s)..."
    if [[ "$DRY_RUN" -eq 1 ]]; then
        log_info "[dry-run] would poll $url until ready"
        return 0
    fi
    while [[ "$elapsed" -lt "$timeout" ]]; do
        code="$(curl -s -o /dev/null -w '%{http_code}' "$url" || true)"
        if [[ "$code" == "200" ]]; then
            log_info "Inference server ready (HTTP 200) after ${elapsed}s"
            return 0
        fi
        log_debug "  ...not ready yet (HTTP ${code:-000}), waited ${elapsed}s"
        sleep "$interval"
        elapsed=$((elapsed + interval))
    done
    log_error "Inference server did not become ready within ${timeout}s"
    return 1
}

# ---------------------------------------------------------------------------
# Hermes model config (point the default model at the local inference endpoint)
# ---------------------------------------------------------------------------
# hermes_model_ok <model> <port> [base_path] -> 0 if Hermes' default model
# already points at this exact model/endpoint. Uses the native `hermes config
# get`, so there is no YAML parsing here. base_path defaults to v1 (vLLM);
# OVMS callers pass v3.
hermes_model_ok() {
    local model="$1" port="$2" base_path="${3:-v1}" base_url got_model got_url
    # Use 127.0.0.1, not "localhost": on hosts where /etc/hosts maps localhost
    # to ::1 first, Hermes' Python client resolves to IPv6 and fails against the
    # IPv4-only inference server ("Connection error"). Must match configure_hermes_model.
    base_url="http://127.0.0.1:${port}/${base_path}"
    command -v hermes >/dev/null 2>&1 || return 1
    got_model="$(as_real_user hermes config get model.default 2>/dev/null | head -1 || true)"
    got_url="$(as_real_user hermes config get model.base_url 2>/dev/null | head -1 || true)"
    [[ "$got_model" == "$model" && "$got_url" == "$base_url" ]]
}

# configure_hermes_model <model> <port> [base_path] — idempotent: installs
# vanilla Hermes if missing and points its default model at the local inference
# endpoint via `hermes config set` (through hermes-hybrid-setup.sh). base_path
# defaults to v1 (vLLM); OVMS callers pass v3. This is what makes model/backend
# switching dynamic end-to-end.
configure_hermes_model() {
    local model="$1" port="$2" base_path="${3:-v1}" base_url
    # 127.0.0.1 (not localhost) — avoids the IPv6/::1 resolution trap; see hermes_model_ok.
    base_url="http://127.0.0.1:${port}/${base_path}"
    if [[ "$DRY_RUN" -eq 1 ]]; then
        host_hermes --run-installer --model "$model" --base-url "$base_url"
        return 0
    fi
    if ! command -v hermes >/dev/null 2>&1 || ! hermes_model_ok "$model" "$port" "$base_path"; then
        host_hermes --run-installer --model "$model" --base-url "$base_url" || true
        # Config changed — signal the gateway to restart so it picks up the new
        # model endpoint.
        MCP_SERVERS_CHANGED=1
        if ! hermes_model_ok "$model" "$port" "$base_path"; then
            log_error "Hermes default model is not set to model=$model @ $base_url — check $HERMES_CONFIG"
            return 1
        fi
    else
        log_info "Hermes already using model=$model @ $base_url — reusing it"
    fi
}

# Hermes gateway lifecycle (gateway_ready/gateway_up/gateway_stop) and MCP
# registration (mcp_register_and_reload) now live in 06-demo-retailer's
# lib/stack-common.sh, invoked as the real user via `deploy.sh gateway|mcp`
# (see _demo_deploy). gateway_ready is a read-only curl, safe to call directly.

# ---------------------------------------------------------------------------
# demo stage ("EdgeMart") — compose logic in 06-demo-retailer/deploy.sh
# ---------------------------------------------------------------------------

# ensure_demo_env / ensure_hermes_env and their _set_* helpers now live in
# 06-demo-retailer's lib/stack-common.sh (real-user context, no sudo chown). They
# are invoked as the real user via `deploy.sh up|mcp` (see _demo_deploy), so
# install.sh never writes ~/.hermes or .env directly under sudo.

# _demo_deploy <deploy.sh args...> — run the EdgeMart compose stack as the real
# (rootless) user even when install.sh itself runs under sudo, mirroring
# infer_deploy for vLLM. This keeps demo images and containers in the same
# rootless Podman store as the model, so `sudo ./install.sh` and a plain
# `./install.sh` never split into two separate stores. sudo resets the
# environment, so forward install.sh's dry-run/rebuild flags through explicitly.
_demo_deploy() {
    as_real_user env \
        DRY_RUN="$DRY_RUN" \
        REBUILD_DEMO="${REBUILD_DEMO:-}" \
        INSTALL_DEMO_REBUILD="${INSTALL_DEMO_REBUILD:-}" \
        INSTALL_DEMO_PRUNE_DANGLING="${INSTALL_DEMO_PRUNE_DANGLING:-}" \
        GATEWAY_PORT="$GATEWAY_PORT" \
        HERMES_CONFIG="$HERMES_CONFIG" \
        HERMES_ENV="$HERMES_ENV" \
        MCP_SERVERS_CHANGED="${MCP_SERVERS_CHANGED:-}" \
        bash "$DEMO_DIR/deploy.sh" "$@"
}

demo_up() {
    # deploy.sh up now handles .env prep, MCP registration and the gateway
    # reload itself (as the real user), so this is a pure passthrough.
    run_cmd "deploy.sh up $*" "$DEMO_DIR" _demo_deploy up "$@"
}

demo_down() {
    run_cmd "deploy.sh down $*" "$DEMO_DIR" _demo_deploy down "$@"
}

demo_status() {
    run_cmd "deploy.sh status" "$DEMO_DIR" _demo_deploy status
}

demo_logs() {
    run_cmd "deploy.sh logs $*" "$DEMO_DIR" _demo_deploy logs "$@"
}

demo_reset() {
    log_info "Stopping all configured inference model containers..."
    infer_deploy down 2>/dev/null || true

    log_info "Clearing Hermes local model config (best effort)..."
    if [[ "$DRY_RUN" -eq 1 ]]; then
        log_info "[dry-run] would unset model.base_url in $HERMES_CONFIG"
    else
        # Drop the local endpoint so Hermes falls back to its configured default
        # provider. Leaves model.default alone (harmless without a base_url).
        as_real_user hermes config unset model.base_url >/dev/null 2>&1 || true
        log_info "Hermes local model config cleared (best effort)"
    fi

    log_info "Stopping and removing demo containers..."
    if [[ "$DRY_RUN" -eq 1 ]]; then
        log_info "[dry-run] would run 'deploy.sh down' and remove demo containers"
    else
        # Route every demo/podman operation through the real user so it targets
        # the same rootless store the stack actually lives in.
        _demo_deploy down 2>/dev/null || true
        for c in pos-backend pos-frontend pos-postgres pos-mqtt; do
            as_real_user podman rm -f "$c" 2>/dev/null || true
        done
        as_real_user docker image prune -f >/dev/null 2>&1 || true
    fi
    log_info "Done — all demo and inference containers removed, Hermes model config cleared."
}

# ---------------------------------------------------------------------------
# agent stage (Hermes model config + model container + gateway — no demo compose)
# ---------------------------------------------------------------------------
agent_status() {
    log_info "Inference server status:"
    infer_deploy status || true
    echo
    log_info "Hermes gateway status (http://127.0.0.1:${GATEWAY_PORT}/health):"
    if [[ "$DRY_RUN" -eq 1 ]]; then
        log_info "[dry-run] would check http://127.0.0.1:${GATEWAY_PORT}/health"
        return 0
    fi
    if gateway_ready; then log_info "  Hermes gateway: healthy (port $GATEWAY_PORT)"
    else log_warn "  Hermes gateway: not reachable on port $GATEWAY_PORT"; fi
}

# do_agent_setup <model> — shared by `agent setup` and `demo setup` (demo just
# layers the compose stack on top of this).
do_agent_setup() {
    local model="$1"
    if [[ "$INFER_BACKEND" == sglang ]]; then
        local context_line context_length
        context_line="$(awk -v name="$model" '$1 == "model" && $2 == name { print; exit }' "$INFER_DIR/deploy-sglang.conf")" || return 1
        context_length="$(grep -oE 'SGLANG_CONTEXT_LENGTH=[0-9]+' <<<"$context_line" | head -n1 | cut -d= -f2 || true)"
        if [[ ! "$context_length" =~ ^[0-9]+$ ]] || (( 10#${context_length:-0} < 65536 )); then
            log_error "SGLang agent setup requires a configured context of at least 65536 tokens. Use '$DEFAULT_MODEL_SGLANG', or set SGLANG_CONTEXT_LENGTH for a model that supports it. Small smoke-test profiles are inference-only."
            return 2
        fi
    fi
    # A genuine `sudo su -`/root login has no real user to fall back to for
    # Hermes/vLLM state; `sudo ./install.sh ...` (SUDO_USER set) is fine — every
    # Hermes/MCP/model-container call below runs as_real_user regardless.
    if [[ "$EUID" -eq 0 && "$REAL_USER" == root && "$DRY_RUN" -eq 0 ]]; then
        log_error "Do not run agent/demo setup as root directly. Run 'sudo ./install.sh ...' as a normal user instead (needed to target that user's Hermes install)."
        return 1
    fi
    if [[ "${INSTALL_SKIP_HOST:-0}" == "1" ]]; then
        log_info "INSTALL_SKIP_HOST=1 — skipping host readiness check"
    elif host_environment_ready; then
        log_info "Host setup already in place — skipping full system installation"
        host_sync_apt_packages || return 1
    elif [[ "$DRY_RUN" -eq 1 ]]; then
        log_info "[dry-run] Host check: prerequisites would be validated"
    else
        log_warn "Host not prepared: missing podman/docker, a /dev/dri render node, or the Intel host stack from 01-host-installer."
        log_warn "Run 'sudo ./install.sh host setup' first, then re-run this command."
        log_warn "(Already prepared this host another way? Set INSTALL_SKIP_HOST=1.)"
        return 1
    fi
    ensure_podman_socket

    local port hermes_model base_path ready_path
    resolve_model_endpoint "$model" || return 1
    port="$REPLY_PORT"; hermes_model="$REPLY_HERMES_MODEL"
    base_path="$REPLY_BASE_PATH"; ready_path="$REPLY_READY_PATH"

    log_info "Inference backend: $INFER_BACKEND (model '$hermes_model' on port $port, API /$base_path)"
    configure_hermes_model "$hermes_model" "$port" "$base_path" || return 1
    infer_deploy pull "$model"
    infer_deploy up "$model"
    wait_for_inference_ready "$port" 1200 "$ready_path"
    # Register the EdgeMart MCP tools and (re)start the gateway via the demo
    # project — runs as the real user and also ensures ~/.hermes/.env's API
    # server config. MCP_SERVERS_CHANGED (set by configure_hermes_model on a
    # model change) is forwarded through _demo_deploy so the gateway restarts.
    run_cmd "deploy.sh mcp" "$DEMO_DIR" _demo_deploy mcp || return 1
    AGENT_LAST_PORT="$port"
    AGENT_LAST_MODEL="$hermes_model"
}

# _parse_setup_opts <help_fn> <label> "$@" — shared arg loop for the setup
# subcommands. Sets SETUP_MODEL/INFER_BACKEND and toggles the
# DRY_RUN/VERBOSE globals. Returns 0 to proceed, 10 if help was shown
# (caller returns 0), or 2 on a bad option (caller returns 2).
_parse_setup_opts() {
    local help_fn="$1" label="$2"; shift 2
    local model_explicit=0
    SETUP_MODEL=""
    SETUP_BACKEND_EXPLICIT="${INFER_BACKEND_FROM_ENV:-0}"
    SETUP_MODEL_EXPLICIT=0
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --model) [[ $# -ge 2 ]] || { log_error "--model requires a value"; return 2; }; SETUP_MODEL="$2"; model_explicit=1; SETUP_MODEL_EXPLICIT=1; shift 2 ;;
            --backend) [[ $# -ge 2 ]] || { log_error "--backend requires a value (vllm|ovms|sglang)"; return 2; }; INFER_BACKEND="$2"; SETUP_BACKEND_EXPLICIT=1; shift 2 ;;
            --backend=*) INFER_BACKEND="${1#*=}"; SETUP_BACKEND_EXPLICIT=1; shift ;;
            --ovms) INFER_BACKEND=ovms; SETUP_BACKEND_EXPLICIT=1; shift ;;
            --vllm) INFER_BACKEND=vllm; SETUP_BACKEND_EXPLICIT=1; shift ;;
            --sglang) INFER_BACKEND=sglang; SETUP_BACKEND_EXPLICIT=1; shift ;;
            -n|--dry-run) DRY_RUN=1; shift ;;
            -v|--verbose) VERBOSE=1; shift ;;
            -h|--help|help) "$help_fn"; return 10 ;;
            *) log_error "Unknown $label option: $1"; "$help_fn"; return 2 ;;
        esac
    done
    apply_infer_backend_auto
    validate_infer_backend || return 2
    _resolve_setup_model_default "$model_explicit"
    return 0
}

cmd_setup_agent() {
    _parse_setup_opts agent_help "agent setup" "$@"
    local rc=$?
    [[ $rc -eq 10 ]] && return 0
    [[ $rc -ne 0 ]] && return "$rc"
    do_agent_setup "$SETUP_MODEL" || return 1
    log_info "Agent setup complete — Hermes gateway running on port $GATEWAY_PORT, model '$AGENT_LAST_MODEL' ready on port $AGENT_LAST_PORT."
    log_info "To also start the EdgeMart demo stack, run: ./install.sh demo up"
}

do_demo_setup() {
    # do_agent_setup already registers MCP + starts the gateway (via deploy.sh
    # mcp); demo_up -> deploy.sh up re-checks env/MCP idempotently and layers on
    # the compose stack.
    do_agent_setup "$SETUP_MODEL" || return 1
    demo_up
    demo_status
}

bootstrap_help() {
    cat <<'EOF'
Usage: install.sh [global flags] [options]

Zero-argument bootstrap: one idempotent path from a fresh clone to the EdgeMart
demo (host GPU/podman setup when needed, then agent + demo compose stack).

Options (same as demo setup):
  --model NAME         Model from the backend's deploy*.conf
  --backend vllm|ovms|sglang  Force backend (default: dGPU→vLLM, else OVMS)
  --ovms / --vllm / --sglang  Backend shortcuts
  -n, --dry-run        Preview actions
  -v, --verbose        Verbose logging
  -h, --help           Show this help

Environment:
  INSTALL_SKIP_HOST=1          Skip automatic host setup (pre-provisioned images)
  INSTALL_SKIP_HOST_APT_SYNC=1 Skip apt PACKAGES sync when host is already prepared
  INFER_BACKEND_AUTO=0         Disable GPU-based backend auto-selection (default vLLM)
  REBUILD_DEMO=Y               Force EdgeMart rebuild (also: cd 06-demo-retailer && ./deploy.sh up)
  INSTALL_DEMO_REBUILD=1       Alias for REBUILD_DEMO
  INSTALL_DEMO_PRUNE_DANGLING=0 Keep dangling demo images after a rebuild (default: prune)

See also: install.sh demo setup  (agent + demo without automatic host setup)
EOF
}

bootstrap_host_if_needed() {
    local host_ran=0
    if [[ "${INSTALL_SKIP_HOST:-0}" == "1" ]]; then
        log_info "INSTALL_SKIP_HOST=1 — skipping automatic host setup"
        return 0
    fi
    if host_environment_ready; then
        log_info "Host setup already in place — skipping full system installation"
        host_sync_apt_packages || return 1
        return 0
    fi
    if [[ "$DRY_RUN" -eq 1 ]]; then
        log_info "[dry-run] would run host setup (sudo): Intel GPU stack + Podman"
        return 0
    fi
    host_setup && host_ran=1
    if [[ "$host_ran" -eq 1 ]]; then
        log_warn "Host packages installed — a reboot is recommended before GPU inference."
        log_warn "After reboot, re-run: ./install.sh   (safe to re-run; steps are idempotent)"
    fi
}

cmd_bootstrap() {
    _parse_setup_opts bootstrap_help "bootstrap" "$@"
    local rc=$?
    [[ $rc -eq 10 ]] && return 0
    [[ $rc -ne 0 ]] && return "$rc"

    log_info "Bootstrap: host (if needed) + agent (Hermes gateway + model) + EdgeMart demo"
    bootstrap_host_if_needed || return 1

    if [[ "${SETUP_BACKEND_EXPLICIT:-0}" -eq 0 ]]; then
        apply_infer_backend_auto
        validate_infer_backend || return 1
        _resolve_setup_model_default "${SETUP_MODEL_EXPLICIT:-0}"
    fi

    do_demo_setup || return 1
    log_info "Bootstrap complete — open the frontend URL above (Agent Chat tab)."
}

cmd_setup_demo() {
    _parse_setup_opts setup_help "setup demo" "$@"
    local rc=$?
    [[ $rc -eq 10 ]] && return 0
    [[ $rc -ne 0 ]] && return "$rc"
    do_demo_setup
}

# cmd_setup — deprecated umbrella kept as a compatibility shim. Prefer the
# stage verbs: 'host setup', 'agent setup', 'demo setup', or the
# zero-argument bootstrap './install.sh'.
cmd_setup() {
    local target="${1:-demo}"
    [[ $# -gt 0 ]] && shift
    case "$target" in
        -h|--help|help) setup_help; return 0 ;;
    esac
    case "$target" in
        demo|"")      log_warn "'setup demo' is deprecated — use './install.sh demo setup' (or just './install.sh')."; cmd_setup_demo "$@" ;;
        agent)        log_warn "'setup agent' is deprecated — use './install.sh agent setup'."; cmd_setup_agent "$@" ;;
        infra)        log_warn "'setup infra' is deprecated — use './install.sh agent setup'."; cmd_setup_agent "$@" ;;
        host)         log_warn "'setup host' is deprecated — use './install.sh host setup'."; host_setup "$@" ;;
        bench|benchmark) log_error "'setup bench' removed — use './benchmark.sh setup'."; return 2 ;;
        *) log_error "Unknown setup target: $target"; setup_help; return 2 ;;
    esac
}

# ---------------------------------------------------------------------------
# aggregate: status / doctor
# ---------------------------------------------------------------------------
cmd_status() {
    host_check
    echo
    log_info "Agent status (inference server + Hermes gateway):"
    agent_status
    echo
    demo_status
}

cmd_doctor() {
    log_info "Checking required tools on PATH..."
    local missing=0
    for bin in docker python3 curl git jq yq; do
        if command -v "$bin" >/dev/null 2>&1; then
            log_info "  [ok] $bin -> $(command -v "$bin")"
        else
            log_warn "  [missing] $bin"; missing=1
        fi
    done
    if docker_is_podman; then
        if command -v podman-compose >/dev/null 2>&1 || command -v docker-compose >/dev/null 2>&1; then
            log_info "  [ok] compose provider ($(compose_bin)) — docker is a podman-docker shim"
        else
            log_warn "  [missing] compose provider. Install: sudo apt install podman-compose"
            missing=1
        fi
    elif docker compose version >/dev/null 2>&1 || command -v docker-compose >/dev/null 2>&1; then
        log_info "  [ok] docker compose"
    else
        log_warn "  [missing] docker compose (plugin or docker-compose binary)"; missing=1
    fi
    if command -v podman >/dev/null 2>&1; then
        log_info "  [ok] podman -> $(command -v podman)"
        if command -v pasta >/dev/null 2>&1; then
            log_info "  [ok] pasta -> $(command -v pasta)"
        else
            log_warn "  [missing] pasta not found — rootless Podman networking may fail. sudo apt install passt"
            missing=1
        fi
        local podman_sock
        podman_sock="/run/user/$(id -u "$REAL_USER")/podman/podman.sock"
        if _podman_socket_ping "$podman_sock"; then
            log_info "  [ok] podman API socket -> $podman_sock"
        else
            log_warn "  [not ready] podman API socket ($podman_sock). Fix: systemctl --user enable --now podman.socket"
        fi
    else
        log_debug "  [optional] podman not found"
    fi
    if compgen -G "/dev/dri/render*" >/dev/null 2>&1; then
        log_info "  [ok] /dev/dri render node(s) present"
    else
        log_warn "  [missing] no /dev/dri render nodes (GPU inference will not work)"
    fi
    log_info "Disk space on $REPO_ROOT:"
    df -h "$REPO_ROOT" | sed 's/^/    /'
    echo
    doctor_hermes_pin
    if [[ "$missing" -eq 1 ]]; then
        log_warn "One or more required tools are missing. See README.md prerequisites."
        return 1
    fi
    log_info "All required tools present."
}

# ---------------------------------------------------------------------------
# Argument parsing and dispatch
# ---------------------------------------------------------------------------
_is_known_stage() {
    case "$1" in
        host|agent|infra|inference|infer|demo|edgemart|setup|quickstart|status|doctor|check) return 0 ;;
        *) return 1 ;;
    esac
}

STAGE=""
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

if [[ $# -eq 0 ]] || ! _is_known_stage "${1:-}"; then
    init_logging
    case "${1:-}" in
        benchmark|bench)
            log_error "Benchmark commands were moved to ./benchmark.sh (e.g. ./benchmark.sh ${2:-setup})"
            exit 2
            ;;
    esac
    log_debug "argv: bootstrap rest='$*'"
    cmd_bootstrap "$@"
    exit $?
fi

STAGE="$1"; shift
if [[ $# -gt 0 ]]; then ACTION="$1"; shift; fi

init_logging
log_debug "argv: stage='$STAGE' action='$ACTION' rest='$*'"

case "$STAGE" in
    host)
        case "$ACTION" in
            check) host_check "$@" ;;
            setup) host_setup "$@" ;;
            hermes) host_hermes "$@" ;;
            -h|--help|help|"") host_help ;;
            *) log_error "Unknown host action: $ACTION"; host_help; exit 2 ;;
        esac
        ;;
    agent|infra)
        [[ "$STAGE" == "infra" ]] && log_warn "'infra' is deprecated — use 'agent' (e.g. './install.sh agent setup')."
        case "$ACTION" in
            setup) cmd_setup_agent "$@" ;;
            status) agent_status ;;
            down) run_cmd "deploy.sh gateway stop" "$DEMO_DIR" _demo_deploy gateway stop ;;
            -h|--help|help|"") agent_help ;;
            *) log_error "Unknown agent action: $ACTION"; agent_help; exit 2 ;;
        esac
        ;;
    inference|infer)
        # Accept --backend ovms|vllm / --ovms / --vllm anywhere in the inference
        # args (before or after the action), strip them, set INFER_BACKEND, then
        # re-derive the action. INFER_BACKEND=ovms env also works.
        _infer_all=( ${ACTION:+"$ACTION"} ${@+"$@"} )
        _infer_args=()
        _i=0
        while [[ $_i -lt ${#_infer_all[@]} ]]; do
            case "${_infer_all[$_i]}" in
                --ovms) INFER_BACKEND=ovms ;;
                --vllm) INFER_BACKEND=vllm ;;
                --sglang) INFER_BACKEND=sglang ;;
                --backend) _i=$((_i + 1)); INFER_BACKEND="${_infer_all[$_i]:-}" ;;
                --backend=*) INFER_BACKEND="${_infer_all[$_i]#*=}" ;;
                *) _infer_args+=("${_infer_all[$_i]}") ;;
            esac
            _i=$((_i + 1))
        done
        validate_infer_backend || exit 2
        set -- ${_infer_args[@]+"${_infer_args[@]}"}
        ACTION="${1:-}"; [[ $# -gt 0 ]] && shift
        case "$ACTION" in
            pull|up|down|status|logs) infer_deploy "$ACTION" "$@" ;;
            stop) infer_stop "$@" ;;
            measure) infer_measure "$@" ;;
            -h|--help|help|"") infer_help ;;
            *) log_error "Unknown inference action: $ACTION"; infer_help; exit 2 ;;
        esac
        ;;
    demo|edgemart)
        case "$ACTION" in
            setup) cmd_setup_demo "$@" ;;
            up) demo_up "$@" ;;
            down) demo_down "$@" ;;
            reset) demo_reset "$@" ;;
            status) demo_status ;;
            logs) demo_logs "$@" ;;
            -h|--help|help|"") demo_help ;;
            *) log_error "Unknown demo action: $ACTION"; demo_help; exit 2 ;;
        esac
        ;;
    setup) cmd_setup "${ACTION}" "$@" ;;
    quickstart)
        log_warn "'quickstart' is deprecated — use './install.sh' (full bootstrap) or './install.sh demo setup'."
        cmd_setup_demo ${ACTION:+"$ACTION"} "$@"
        ;;
    status) cmd_status ;;
    doctor|check) cmd_doctor ;;
    *)
        log_error "Unknown command or stage: $STAGE"
        usage
        exit 2
        ;;
esac
