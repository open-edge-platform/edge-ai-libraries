# stack-common.sh — shared EdgeMart compose helpers (sourced by deploy.sh and install.sh).
# shellcheck shell=bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# Not executable on its own.
#
# Everything here assumes a real-user (rootless) context: deploy.sh runs directly
# as the invoking user, and root install.sh reaches these helpers only through
# `as_real_user ... deploy.sh <subcommand>`, so $HOME is always the real user's
# and no sudo/chown handling belongs in this file.

# Resolve the demo project root once, independent of the caller's CWD — both
# deploy.sh and install.sh source this file so BASH_SOURCE always points here.
STACK_ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Real-user defaults for the Hermes gateway/config. When install.sh sources this
# file it has already exported REAL_HOME-based values, and the `:-` keeps them;
# standalone deploy.sh falls back to the current (real) user's $HOME.
GATEWAY_PORT="${GATEWAY_PORT:-3001}"
HERMES_ENV="${HERMES_ENV:-$HOME/.hermes/.env}"
HERMES_CONFIG="${HERMES_CONFIG:-$HOME/.hermes/config.yaml}"

# Logging shim: install.sh defines richer log_* functions; when this file is
# sourced standalone by deploy.sh they are absent, so provide plain fallbacks.
# Functions resolve at call-time, so install.sh's later definitions still win.
if ! declare -F log_info >/dev/null 2>&1; then
    log_info()  { printf '==> %s\n' "$*"; }
    log_warn()  { printf 'WARN: %s\n' "$*" >&2; }
    log_error() { printf 'ERROR: %s\n' "$*" >&2; }
fi

stack_root() {
    cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd
}

# Capture output before matching: `docker info | grep -q` under pipefail fails
# when grep exits early and docker takes SIGPIPE, so podman-docker hosts were
# misdetected as Docker and took the `up --build` path (no proxy in builds).
docker_is_podman() {
    local docker_path out
    docker_path="$(command -v docker 2>/dev/null)" || return 1
    case "$(readlink -f "$docker_path" 2>/dev/null || true)" in *[Pp]odman*) return 0 ;; esac
    out="$(docker --version 2>/dev/null || true)"
    [[ "$out" == *[Pp]odman* ]] && return 0
    out="$(docker info 2>&1 || true)"
    [[ "$out" == *buildahVersion* || "$out" == *[Pp]odman* ]]
}

compose_bin() {
    if docker_is_podman; then
        if command -v podman-compose >/dev/null 2>&1; then echo "podman-compose"
        elif command -v docker-compose >/dev/null 2>&1; then echo "docker-compose"
        else echo "docker compose"; fi
    elif docker compose version >/dev/null 2>&1; then echo "docker compose"
    else echo "docker-compose"; fi
}

# Truthy when REBUILD_DEMO or INSTALL_DEMO_REBUILD requests a forced rebuild.
demo_rebuild_requested() {
    local v="${REBUILD_DEMO:-${INSTALL_DEMO_REBUILD:-}}"
    case "$v" in
        [yY]|[yY][eE][sS]|1|[tT][rR][uU][eE]) return 0 ;;
        *) return 1 ;;
    esac
}

# Host port the frontend is published on. Matches docker-compose.yml, which maps
# FRONTEND_HOST_PORT to Nginx's loopback listener.
demo_frontend_host_port() {
    local root env_file port
    root="$(stack_root)"
    env_file="$root/.env"
    port="$(sed -n 's/^FRONTEND_HOST_PORT=//p' "$env_file" 2>/dev/null | head -n1)"
    echo "${port:-8088}"
}

demo_loopback_configured() {
    local name bindings
    for name in pos-backend pos-frontend; do
        [[ "$(docker inspect -f '{{.HostConfig.NetworkMode}}' "$name" 2>/dev/null)" == host ]] || return 1
    done
    for name in pos-postgres pos-mqtt; do
        bindings="$(docker inspect -f '{{range .HostConfig.PortBindings}}{{range .}}{{println .HostIp}}{{end}}{{end}}' "$name" 2>/dev/null)" || return 1
        [[ -n "$bindings" ]] || return 1
        [[ "$(printf '%s\n' "$bindings" | sort -u)" == 127.0.0.1 ]] || return 1
    done
}

demo_stack_healthy() {
    local fport code_be code_fe
    # Do not reuse a healthy pre-migration stack still published on all interfaces.
    demo_loopback_configured || return 1
    fport="$(demo_frontend_host_port)"
    code_be="$(no_proxy=127.0.0.1,localhost curl -fsS --max-time 3 -o /dev/null -w '%{http_code}' \
        http://127.0.0.1:3000/api/health 2>/dev/null || echo 000)"
    [[ "$code_be" == "200" ]] || return 1
    code_fe="$(no_proxy=127.0.0.1,localhost curl -s --max-time 3 -o /dev/null -w '%{http_code}' \
        "http://127.0.0.1:${fport}/" 2>/dev/null || echo 000)"
    case "$code_fe" in 2??|3??) return 0 ;; *) return 1 ;; esac
}

# demo_remove_foreign_containers — podman-compose only recreates containers that
# carry its own io.podman.compose.project label. Containers a different provider
# (docker-compose via the Podman API) left for the same project keep the fixed
# container_names, so `podman-compose up` fails with "name ... already in use"
# and "dependency container ... is not a member of the pod". Remove them first;
# both providers name volumes <project>_<volume>, so data carries over.
demo_remove_foreign_containers() {
    local project ids
    project="${COMPOSE_PROJECT_NAME:-$(basename "$STACK_ROOT_DIR")}"
    ids="$(podman ps -a --filter "label=com.docker.compose.project=$project" \
        --format '{{.ID}} {{index .Labels "io.podman.compose.project"}}' 2>/dev/null \
        | awk 'NF == 1 { print $1 }')"
    [[ -n "$ids" ]] || return 0
    echo "==> Removing EdgeMart containers created by another compose provider (volumes kept)"
    # shellcheck disable=SC2086  # one container ID per word
    podman rm -f $ids >/dev/null
}

demo_prune_dangling_images() {
    [[ "${INSTALL_DEMO_PRUNE_DANGLING:-1}" == "0" ]] && return 0
    if [[ "${DRY_RUN:-0}" == "1" ]]; then
        echo "==> [dry-run] would prune dangling images after EdgeMart rebuild"
        return 0
    fi
    docker image prune -f >/dev/null 2>&1 || true
    echo "==> Pruned dangling images after EdgeMart rebuild"
}

# ---------------------------------------------------------------------------
# Hermes API server env (~/.hermes/.env) — enables the gateway HTTP API that
# everything here polls on $GATEWAY_PORT, and owns the shared API_SERVER_KEY.
# ---------------------------------------------------------------------------
_set_hermes_env_var() {  # <key> <value>
    if grep -qE "^$1=" "$HERMES_ENV" 2>/dev/null; then
        local replacement
        replacement="$(printf '%s' "$2" | sed 's/[\\&#]/\\&/g')"
        grep -qxF "$1=$2" "$HERMES_ENV" || { sed -i "s#^$1=.*#$1=$replacement#" "$HERMES_ENV"; HERMES_ENV_CHANGED=1; }
    else
        printf '%s=%s\n' "$1" "$2" >>"$HERMES_ENV"; HERMES_ENV_CHANGED=1
    fi
}

ensure_hermes_env() {
    if [[ "${DRY_RUN:-0}" == "1" ]]; then
        log_info "[dry-run] would require an operator-provided API_SERVER_KEY and configure the API server in $HERMES_ENV"
        return 0
    fi
    local key
    key=""
    if [[ -f "$HERMES_ENV" ]]; then
        key="$(sed -n 's/^API_SERVER_KEY=//p' "$HERMES_ENV" | head -n1)"
    fi
    if [[ -z "$key" ]]; then
        log_error "API_SERVER_KEY is required in $HERMES_ENV; supply your own Hermes key before setup."
        return 1
    fi
    HERMES_ENV_CHANGED=0
    _set_hermes_env_var API_SERVER_ENABLED true
    _set_hermes_env_var API_SERVER_HOST 127.0.0.1
    _set_hermes_env_var API_SERVER_PORT "$GATEWAY_PORT"
    if [[ "$HERMES_ENV_CHANGED" -eq 1 ]]; then
        log_info "Updated Hermes API server config in $HERMES_ENV"
        MCP_SERVERS_CHANGED=1
    fi
}

# ---------------------------------------------------------------------------
# EdgeMart .env — the compose stack + register-mcp-servers.sh both read it.
# ---------------------------------------------------------------------------
_set_demo_env_var() {  # <key> <value>
    local env_file="$STACK_ROOT_DIR/.env"
    if grep -qE "^$1=" "$env_file" 2>/dev/null; then
        local replacement
        replacement="$(printf '%s' "$2" | sed 's/[\\&#]/\\&/g')"
        grep -qxF "$1=$2" "$env_file" || sed -i "s#^$1=.*#$1=$replacement#" "$env_file"
    else
        printf '%s=%s\n' "$1" "$2" >>"$env_file"
    fi
}

ensure_demo_env() {
    local env_file="$STACK_ROOT_DIR/.env" first_time=0
    if [[ "${DRY_RUN:-0}" == "1" ]]; then
        log_info "[dry-run] would require DB_PASSWORD and sync the operator-provided Hermes key into $env_file"
        return 0
    fi
    local db_password="${DB_PASSWORD:-}"
    if [[ -z "$db_password" && -f "$env_file" ]]; then
        # ok: custom.secrets.generic_password — load the operator-provided value from .env; no credential is hardcoded here.
        db_password="$(grep '^DB_PASSWORD' "$env_file" | head -n1 | cut -d= -f2-)"
    fi
    if [[ -z "$db_password" ]]; then
        log_error "DB_PASSWORD is required; add it to $env_file or export it before setup."
        return 1
    fi
    ensure_hermes_env || return 1
    if [[ ! -f "$env_file" ]]; then
        first_time=1
        touch "$env_file"
    fi
    # FRONTEND_HOST_PORT (compose default 8088) controls the published port; the
    # demo always runs rootless so we never auto-bind privileged port 80. Drop any
    # stale FRONTEND_PORT from older installs — docker-compose.yml ignores it and
    # it only confused the health check.
    sed -i '/^FRONTEND_PORT=/d' "$env_file"
    _set_demo_env_var DB_PASSWORD "$db_password"
    # ~/.hermes/.env owns API_SERVER_KEY; keep EdgeMart in sync on every run.
    local key
    key="$(sed -n 's/^API_SERVER_KEY=//p' "$HERMES_ENV" | head -n1)"
    _set_demo_env_var HERMES_API_KEY "$key"
    # Retire bridge-host addresses written by earlier installs.
    sed -i -E '/^(DB_HOST|HERMES_GATEWAY_URL|VOICE_GATEWAY_URL|SNAPSHOT_BASE_URL|VISION_MODEL_URL)=/s/host\.docker\.internal/127.0.0.1/g' "$env_file"
    if [[ "$first_time" -eq 1 ]]; then
        log_info "Created EdgeMart environment at $env_file"
    else
        log_info "EdgeMart environment already present — reusing $env_file"
    fi
}

# ---------------------------------------------------------------------------
# Hermes gateway lifecycle (tmux-hosted `hermes gateway run` on $GATEWAY_PORT).
# ---------------------------------------------------------------------------
gateway_ready() {
    curl -fsS --max-time 3 "http://127.0.0.1:${GATEWAY_PORT}/health" >/dev/null 2>&1
}

# gateway_up — (re)start the gateway. Restarts when MCP_SERVERS_CHANGED=1 (new
# config to pick up); otherwise reuses a healthy gateway.
gateway_up() {
    if [[ "${DRY_RUN:-0}" == "1" ]]; then
        log_info "[dry-run] would start Hermes gateway on port $GATEWAY_PORT"
        return 0
    fi
    if [[ "${MCP_SERVERS_CHANGED:-0}" -eq 1 ]]; then
        log_info "Hermes config changed — restarting gateway to pick it up"
    elif gateway_ready; then
        log_info "Hermes gateway already healthy on port $GATEWAY_PORT — reusing it"
        return 0
    fi
    command -v tmux >/dev/null 2>&1 || { log_error "tmux is required to keep the Hermes gateway running."; return 1; }
    hermes gateway stop >/dev/null 2>&1 || true
    tmux kill-session -t hermes 2>/dev/null || true
    sleep 1
    # The gateway's HTTP client talks to the model (model.base_url), MCP servers
    # and the EdgeMart backend on loopback. `bash -lc` re-sources login profiles,
    # so on hosts with a corporate http_proxy those localhost calls would be sent
    # through the proxy and come back empty/non-JSON — Hermes then fails with
    # "Expecting value: line 1 column 1 (char 0)". Always whitelist loopback in
    # no_proxy for the gateway session (mirrors install.sh's loopback handling).
    local _gw_loopback="localhost,127.0.0.1,::1"
    local _gw_no_proxy="${no_proxy:+${no_proxy},}${_gw_loopback}"
    local _gw_NO_PROXY="${NO_PROXY:+${NO_PROXY},}${_gw_loopback}"
    tmux new-session -d -s hermes \
        "bash -lc 'export PATH=\"${REAL_HOME:-$HOME}/.local/bin:\$PATH\"; export no_proxy=\"${_gw_no_proxy}\" NO_PROXY=\"${_gw_NO_PROXY}\"; exec hermes gateway run'"
    local elapsed=0
    while [[ "$elapsed" -lt 30 ]]; do
        gateway_ready && { log_info "Hermes gateway is healthy on port $GATEWAY_PORT"; return 0; }
        sleep 2
        elapsed=$((elapsed + 2))
    done
    log_error "Hermes gateway did not become healthy on port $GATEWAY_PORT"
    return 1
}

gateway_stop() {
    if [[ "${DRY_RUN:-0}" == "1" ]]; then
        log_info "[dry-run] would stop Hermes gateway"
        return 0
    fi
    hermes gateway stop >/dev/null 2>&1 || true
    tmux kill-session -t hermes 2>/dev/null || true
    log_info "Hermes gateway stopped"
}

# ---------------------------------------------------------------------------
# MCP registration + gateway reload — the shared helper both deploy.sh and
# install.sh's agent stage call. register-mcp-servers.sh owns all tool/db
# defaults and signals via exit code whether anything changed:
#   0 = changed (restart gateway)   3 = no change (ensure running)   other = error
# Env overrides (MCP_DB_NAME, MQTT_BROKER_URL, CAFE_TABLE_COUNT, ...) are
# inherited from the caller's environment; only HERMES_CONFIG is forwarded
# explicitly since it may differ from the script's own default.
# ---------------------------------------------------------------------------
mcp_register_and_reload() {
    local dry_flag="" rc=0
    [[ "${DRY_RUN:-0}" == "1" ]] && dry_flag="--dry-run"
    HERMES_CONFIG="$HERMES_CONFIG" \
        bash "$STACK_ROOT_DIR/register-mcp-servers.sh" ${dry_flag:+$dry_flag} || rc=$?
    case "$rc" in
        0) MCP_SERVERS_CHANGED=1; gateway_up ;;
        3) gateway_up ;;
        *) log_error "MCP registration failed (exit $rc)"; return "$rc" ;;
    esac
}
