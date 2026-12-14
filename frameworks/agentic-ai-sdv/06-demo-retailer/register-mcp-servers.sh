#!/usr/bin/env bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

#
# register-mcp-servers.sh — register/enable/reconcile the EdgeMart MCP servers
# with the Hermes gateway (persisted into ~/.hermes/config.yaml).
#
# Owned by the demo rather than the root orchestrator. install.sh calls this
# (as the real, non-root user) instead of embedding the logic inline. The
# gateway only picks up MCP servers registered via `hermes mcp add`, which
# persists into ~/.hermes/config.yaml; hermes-config.json in this directory is
# reference only.
#
# Exit codes (so install.sh can decide whether to restart the gateway):
#   0  a change was made (gateway restart needed)
#   3  no change (already registered and up to date)
#   other  error
#
# Config via environment (all optional except a working PATH to hermes/node):
#   HERMES_CONFIG        ~/.hermes/config.yaml
#   MCP_SERVER_JS        <dir>/backend/src/mcp-server.js
#   MCP_TABLE_STATUS_JS  <dir>/backend/src/mcp-table-status.js
#   MCP_DB_NAME          pos_grocery
#   DB_PASSWORD          from .env if unset (required)
#   MQTT_BROKER_URL      mqtt://localhost:<MQTT_HOST_PORT>
#   MQTT_HOST_PORT       from .env if unset, else 1884 (matches docker-compose.yml)
#   CAFE_TABLE_COUNT     15
#   VISION_MODEL_URL     active Hermes model endpoint, or localhost:8000 fallback
#   VISION_MODEL_NAME    served-model-name of the active model
#   VISION_TIMEOUT_MS    60000
#   SNAPSHOT_BASE_URL    http://localhost:8088
#
# Flags:
#   -n, --dry-run   print what would happen; change nothing (exits 3)

set -euo pipefail

DEMO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

HERMES_CONFIG="${HERMES_CONFIG:-$HOME/.hermes/config.yaml}"
MCP_SERVER_JS="${MCP_SERVER_JS:-$DEMO_DIR/backend/src/mcp-server.js}"
MCP_TABLE_STATUS_JS="${MCP_TABLE_STATUS_JS:-$DEMO_DIR/backend/src/mcp-table-status.js}"
MCP_DB_NAME="${MCP_DB_NAME:-pos_grocery}"
GROCERY_DB_NAME="${GROCERY_DB_NAME:-pos_grocery}"
CAFE_DB_NAME="${CAFE_DB_NAME:-pos_cafe}"
EDGEMART_API_URL="${EDGEMART_API_URL:-http://localhost:3000}"
# The compose broker is published on MQTT_HOST_PORT (default 1884, clear of a
# host mosquitto on 1883); read it the same way compose does.
if [[ -z "${MQTT_HOST_PORT:-}" ]]; then
    MQTT_HOST_PORT="$(sed -n 's/^MQTT_HOST_PORT=//p' "$DEMO_DIR/.env" 2>/dev/null | head -n1)"
fi
MQTT_HOST_PORT="${MQTT_HOST_PORT:-1884}"
MQTT_BROKER_URL="${MQTT_BROKER_URL:-mqtt://localhost:$MQTT_HOST_PORT}"
CAFE_TABLE_COUNT="${CAFE_TABLE_COUNT:-15}"
# get_table_snapshot analyzes the table image inside this process, so the
# vision wiring has to be registered alongside the server. install.sh resolves
# these from the model it is serving; the defaults here only matter when this
# script is run standalone against a stock single-model vLLM on 8000.
VISION_MODEL_URL="${VISION_MODEL_URL:-}"
VISION_MODEL_NAME="${VISION_MODEL_NAME:-}"
VISION_TIMEOUT_MS="${VISION_TIMEOUT_MS:-60000}"
SNAPSHOT_BASE_URL="${SNAPSHOT_BASE_URL:-http://localhost:8088}"
MCP_CONFIG_SH="${MCP_CONFIG_SH:-$DEMO_DIR/mcp-config.sh}"

DRY_RUN=0
for arg in "$@"; do
    case "$arg" in
        -n|--dry-run) DRY_RUN=1 ;;
        *) echo "register-mcp-servers.sh: unknown arg: $arg" >&2; exit 2 ;;
    esac
done

log_info()  { echo "[register-mcp] $*"; }
log_error() { echo "[register-mcp] ERROR: $*" >&2; }

CHANGED=0

if [[ "$DRY_RUN" -eq 1 ]]; then
    log_info "[dry-run] would register/enable edgemart-pos / edgemart-table-status MCP servers"
    exit 3
fi

command -v hermes >/dev/null 2>&1 || { log_error "hermes not on PATH — cannot register MCP servers"; exit 1; }

# Keep vision analysis on the model Hermes is actively using. Explicit
# VISION_MODEL_URL/VISION_MODEL_NAME values still take precedence.
resolve_active_vision_endpoint() {
    local base_url="" active_model=""

    if [[ -z "$VISION_MODEL_NAME" ]]; then
        active_model="$(hermes config get model.default 2>/dev/null | head -n1 || true)"
        VISION_MODEL_NAME="$active_model"
    fi
    if [[ -z "$VISION_MODEL_URL" ]]; then
        base_url="$(hermes config get model.base_url 2>/dev/null | head -n1 || true)"
        if [[ "$base_url" =~ ^https?://[^/]+(:[0-9]+)?/[^/]+/?$ ]]; then
            VISION_MODEL_URL="${base_url%/}/chat/completions"
        else
            VISION_MODEL_URL="http://127.0.0.1:8000/v1/chat/completions"
        fi
    fi
}

resolve_active_vision_endpoint

node_bin="$(command -v node 2>/dev/null || true)"
if [[ -z "$node_bin" ]]; then
    log_error "node not found — install Node.js before registering MCP servers"
    exit 1
fi
py_bin="$(command -v python3 2>/dev/null || true)"
if [[ -z "$py_bin" ]]; then
    log_error "python3 not found — cannot reconcile MCP config"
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

ensure_node_modules() {
    if [[ -d "$DEMO_DIR/backend/node_modules/@modelcontextprotocol" ]]; then
        return 0
    fi
    local npm_bin="${node_bin%/node}/npm"
    if [[ ! -x "$npm_bin" ]]; then
        npm_bin="$(command -v npm 2>/dev/null || true)"
    fi
    if [[ -z "$npm_bin" || ! -x "$npm_bin" ]]; then
        log_error "npm not found next to $node_bin — cannot install MCP server dependencies"
        return 1
    fi
    log_info "Installing backend Node dependencies for MCP servers..."
    if ( cd "$DEMO_DIR/backend" && "$npm_bin" install --no-audit --no-fund >/dev/null 2>&1 ); then
        CHANGED=1
        return 0
    fi
    log_error "npm install failed in $DEMO_DIR/backend — MCP servers cannot start"
    return 1
}

# hermes_mcp_add <name> <script> <env-kv...> — pipefail-safe registration.
# `yes Y | hermes ...` under pipefail would report failure once hermes exits and
# `yes` gets SIGPIPE, so toggle pipefail off just for this pipeline.
hermes_mcp_add() {
    local name="$1" script="$2"; shift 2
    set +o pipefail
    yes Y | hermes mcp add "$name" --env "$@" --command "$node_bin" --args "$script" >/dev/null 2>&1
    local rc=$?
    set -o pipefail
    return "$rc"
}

# register_one <name> <script> <env-kv...> — reconcile one MCP server.
register_one() {
    local name="$1" script="$2"; shift 2
    if hermes mcp list 2>/dev/null | grep -q "$name"; then
        if "$MCP_CONFIG_SH" enable "$HERMES_CONFIG" "$name"; then
            log_info "Enabled existing MCP server '$name'"
            CHANGED=1
        fi
        if "$MCP_CONFIG_SH" sync "$HERMES_CONFIG" "$name" "$node_bin" "$script" "$@"; then
            log_info "MCP server '$name' re-pointed at $script"
            CHANGED=1
        else
            log_info "MCP server '$name' already registered and up to date — skipping"
        fi
    else
        if hermes_mcp_add "$name" "$script" "$@"; then
            log_info "Registered MCP server '$name'"
            CHANGED=1
        else
            log_error "Failed to register MCP server '$name'"
            return 1
        fi
    fi
}

ensure_node_modules || exit 1

db_secret=""
if [[ -z "${DB_PASSWORD:-}" ]]; then
    db_secret="$(sed -n 's/^DB_PASSWORD=//p' "$DEMO_DIR/.env" 2>/dev/null | head -n1)"
else
    db_secret="$DB_PASSWORD"
fi
if [[ -z "$db_secret" ]]; then
    log_error "DB_PASSWORD is not set — add DB_PASSWORD to $DEMO_DIR/.env or export DB_PASSWORD before registering MCP servers"
    exit 1
fi
db_password="$db_secret"

# GROCERY_DB_NAME/CAFE_DB_NAME/EDGEMART_API_URL let the POS MCP server follow
# the UI's Grocery/Café toggle (it asks the backend which experience is active
# per tool call). MCP_DB_NAME stays as the fallback for when the backend is
# unreachable.
register_one "edgemart-pos" "$MCP_SERVER_JS" \
    "DB_HOST=localhost" "DB_PORT=5432" "MCP_DB_NAME=$MCP_DB_NAME" \
    "GROCERY_DB_NAME=$GROCERY_DB_NAME" "CAFE_DB_NAME=$CAFE_DB_NAME" \
    "EDGEMART_API_URL=$EDGEMART_API_URL" \
    "DB_USER=demo" "DB_PASSWORD=$db_password" || exit 1

# Standalone runs get no VISION_MODEL_NAME from install.sh — ask the endpoint
# what it serves rather than guessing, since a wrong name is a hard 404 on
# every snapshot.
if [[ -z "$VISION_MODEL_NAME" ]]; then
    VISION_MODEL_NAME="$(curl -fsS --max-time 5 "${VISION_MODEL_URL%/chat/completions}/models" 2>/dev/null \
        | jq -r '.data[0].id // empty' 2>/dev/null || true)"
fi
if [[ -z "$VISION_MODEL_NAME" ]]; then
    log_info "Could not determine the served model at ${VISION_MODEL_URL} — table snapshot analysis will be unavailable until it is running"
fi

# The table tools analyze camera images in-process, so they need the vision
# endpoint (the active model) and the frontend base URL the images come from.
register_one "edgemart-table-status" "$MCP_TABLE_STATUS_JS" \
    "MQTT_BROKER_URL=$MQTT_BROKER_URL" "CAFE_TABLE_COUNT=$CAFE_TABLE_COUNT" \
    "VISION_MODEL_URL=$VISION_MODEL_URL" "VISION_MODEL_NAME=$VISION_MODEL_NAME" \
    "VISION_TIMEOUT_MS=$VISION_TIMEOUT_MS" \
    "SNAPSHOT_BASE_URL=$SNAPSHOT_BASE_URL" || exit 1

if [[ "$CHANGED" -eq 1 ]]; then
    exit 0
fi
exit 3
