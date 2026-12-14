#!/usr/bin/env bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

#
# register-video-mcp-server.sh — register/enable/reconcile the video-analysis
# MCP server with Hermes (persisted into ~/.hermes/config.yaml).
#
# Exit codes:
#   0  a change was made (gateway restart needed)
#   3  no change (already registered and up to date)
#   other  error
#
# Config via environment:
#   HERMES_CONFIG        ~/.hermes/config.yaml
#   MCP_SERVER_PY        fixtures/video/mcp-server/server.py
#   MCP_SERVER_NAME      video-analysis-benchmark
#   BENCH_BASE_URL       http://localhost:8000/v1
#   BENCH_MODEL          Qwen3.6-35B-A3B
#   VIDEO_BENCH_FRAMES   8
#   VIDEO_BENCH_WIDTH    640
#   VIDEO_BENCH_MAX_TOKENS 512
#
# Flags:
#   -n, --dry-run   print what would happen; change nothing (exits 3)

set -euo pipefail

BENCH_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$BENCH_DIR/.." && pwd)"

HERMES_CONFIG="${HERMES_CONFIG:-$HOME/.hermes/config.yaml}"
MCP_SERVER_NAME="${MCP_SERVER_NAME:-video-analysis-benchmark}"
MCP_SERVER_PY="${MCP_SERVER_PY:-$BENCH_DIR/fixtures/video/mcp-server/server.py}"
MCP_CONFIG_SH="${MCP_CONFIG_SH:-$REPO_ROOT/06-demo-retailer/mcp-config.sh}"
MCP_SERVER_TEMPLATE="${MCP_SERVER_TEMPLATE:-$BENCH_DIR/mcp-server.template.yaml}"

BENCH_BASE_URL="${BENCH_BASE_URL:-http://localhost:8000/v1}"
BENCH_MODEL="${BENCH_MODEL:-Qwen3.6-35B-A3B}"
VIDEO_BENCH_FRAMES="${VIDEO_BENCH_FRAMES:-8}"
VIDEO_BENCH_WIDTH="${VIDEO_BENCH_WIDTH:-640}"
VIDEO_BENCH_MAX_TOKENS="${VIDEO_BENCH_MAX_TOKENS:-512}"

DRY_RUN=0
for arg in "$@"; do
    case "$arg" in
        -n|--dry-run) DRY_RUN=1 ;;
        *) echo "register-video-mcp-server.sh: unknown arg: $arg" >&2; exit 2 ;;
    esac
done

log_info()  { echo "[register-video-mcp] $*"; }
log_error() { echo "[register-video-mcp] ERROR: $*" >&2; }

CHANGED=0

if [[ "$DRY_RUN" -eq 1 ]]; then
    log_info "[dry-run] would register/enable '$MCP_SERVER_NAME' at $MCP_SERVER_PY"
    log_info "[dry-run] BENCH_BASE_URL=$BENCH_BASE_URL BENCH_MODEL=$BENCH_MODEL"
    exit 3
fi

command -v hermes >/dev/null 2>&1 || { log_error "hermes not on PATH — cannot register MCP server"; exit 1; }
py_bin="$(command -v python3 2>/dev/null || true)"
if [[ -z "$py_bin" ]]; then
    log_error "python3 not found — cannot run video MCP server"
    exit 1
fi
if [[ ! -f "$MCP_SERVER_PY" ]]; then
    log_error "MCP server not found: $MCP_SERVER_PY"
    exit 1
fi
if [[ ! -x "$MCP_CONFIG_SH" ]]; then
    log_error "MCP config helper not found or not executable: $MCP_CONFIG_SH"
    exit 1
fi
if [[ ! -f "$MCP_SERVER_TEMPLATE" ]]; then
    log_error "MCP template not found: $MCP_SERVER_TEMPLATE"
    exit 1
fi
if ! command -v yq >/dev/null 2>&1; then
    log_error "yq not on PATH — re-run: ./install.sh agent setup   (or: sudo apt install yq)"
    exit 1
fi
if ! command -v jq >/dev/null 2>&1; then
    log_error "jq not on PATH — install with: sudo apt install jq"
    exit 1
fi

env_args=(
    "BENCH_BASE_URL=$BENCH_BASE_URL"
    "BENCH_MODEL=$BENCH_MODEL"
    "VIDEO_BENCH_FRAMES=$VIDEO_BENCH_FRAMES"
    "VIDEO_BENCH_WIDTH=$VIDEO_BENCH_WIDTH"
    "VIDEO_BENCH_MAX_TOKENS=$VIDEO_BENCH_MAX_TOKENS"
)

hermes_mcp_add() {
    set +o pipefail
    yes Y | hermes mcp add "$MCP_SERVER_NAME" \
        --env "${env_args[@]}" \
        --command "$py_bin" \
        --args "$MCP_SERVER_PY" >/dev/null 2>&1
    local rc=$?
    set -o pipefail
    return "$rc"
}

if hermes mcp list 2>/dev/null | grep -q "$MCP_SERVER_NAME"; then
    if "$MCP_CONFIG_SH" enable "$HERMES_CONFIG" "$MCP_SERVER_NAME"; then
        log_info "Enabled existing MCP server '$MCP_SERVER_NAME'"
        CHANGED=1
    fi
    if MCP_SERVER_TEMPLATE="$MCP_SERVER_TEMPLATE" \
        "$MCP_CONFIG_SH" sync "$HERMES_CONFIG" "$MCP_SERVER_NAME" "$py_bin" "$MCP_SERVER_PY" "${env_args[@]}"; then
        log_info "MCP server '$MCP_SERVER_NAME' re-pointed at $MCP_SERVER_PY"
        CHANGED=1
    else
        log_info "MCP server '$MCP_SERVER_NAME' already registered and up to date — skipping"
    fi
else
    if hermes_mcp_add; then
        log_info "Registered MCP server '$MCP_SERVER_NAME'"
        CHANGED=1
    else
        log_error "Failed to register MCP server '$MCP_SERVER_NAME'"
        exit 1
    fi
fi

if [[ "$CHANGED" -eq 1 ]]; then
    exit 0
fi
exit 3