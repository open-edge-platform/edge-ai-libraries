#!/usr/bin/env bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# deploy.sh — EdgeMart docker compose stack (postgres, backend, frontend, mqtt).
#
# Same CLI shape as 02-local-inferencing/deploy.sh. Root install.sh demo up/down
# delegates here; run from this directory for stack-only operations.
#
# Usage:
#   ./deploy.sh                     show status + usage
#   ./deploy.sh up [ARGS]           prep .env + register MCP + build/start stack
#   ./deploy.sh down [ARGS]         docker compose down (e.g. -v for volumes)
#   ./deploy.sh status              compose ps + backend health
#   ./deploy.sh logs [SERVICE]      follow logs
#   ./deploy.sh mcp                 register EdgeMart MCP tools + reload gateway
#   ./deploy.sh gateway <up|stop|status>  manage the Hermes gateway
#
# Environment:
#   REBUILD_DEMO=Y               Force rebuild + recreate even when stack is healthy
#   INSTALL_DEMO_REBUILD=1       Alias for REBUILD_DEMO
#   INSTALL_DEMO_PRUNE_DANGLING=0  Skip dangling image prune after build (default: prune)
#   DRY_RUN=1                    Preview actions (used by root install.sh -n)
#
# Examples:
#   ./deploy.sh up
#   REBUILD_DEMO=Y ./deploy.sh up
#   sudo REBUILD_DEMO=Y ./deploy.sh up
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/stack-common.sh
source "$DIR/lib/stack-common.sh"

_log_dry() {
    [[ "${DRY_RUN:-0}" == "1" ]] || return 1
    echo "==> [dry-run] $*"
    return 0
}

cmd_up() {
    # Prep .env (Hermes key sync, DB password) and register EdgeMart's MCP tools
    # with the gateway before the stack starts. Best-effort: a host without Hermes
    # can still bring the compose stack up.
    ensure_demo_env
    mcp_register_and_reload || echo "==> WARN: MCP registration/gateway reload failed — continuing with compose stack" >&2

    if demo_rebuild_requested; then
        echo "==> REBUILD_DEMO set — rebuilding EdgeMart images and recreating containers"
    elif [[ "${DRY_RUN:-0}" != "1" ]] && demo_stack_healthy; then
        echo "==> EdgeMart stack already healthy — reusing running containers"
        echo "==> (Set REBUILD_DEMO=Y to rebuild from current source.)"
        return 0
    fi

    local base
    base="$(compose_bin)"
    if _log_dry "would build and start EdgeMart stack"; then
        return 0
    fi

    if docker_is_podman; then
        echo "==> docker build -t edgemart-backend ./backend"
        ( cd "$DIR" && docker build -t edgemart-backend ./backend )
        echo "==> docker build -t edgemart-frontend ./frontend"
        ( cd "$DIR" && docker build -t edgemart-frontend ./frontend )
        [[ "$base" == podman-compose ]] && demo_remove_foreign_containers
        echo "==> $base up -d --force-recreate $*"
        ( cd "$DIR" && $base up -d --force-recreate "$@" )
    else
        echo "==> $base up --build -d --force-recreate $*"
        ( cd "$DIR" && $base up --build -d --force-recreate "$@" )
    fi
    demo_prune_dangling_images
}

cmd_down() {
    local base
    base="$(compose_bin)"
    if _log_dry "would run: (cd $DIR && $base down $*)"; then
        return 0
    fi
    echo "==> $base down $*"
    ( cd "$DIR" && $base down "$@" )
}

cmd_status() {
    local base code
    base="$(compose_bin)"
    echo "==> Demo compose status:"
    if [[ "${DRY_RUN:-0}" == "1" ]]; then
        echo "==> [dry-run] would run: (cd $DIR && $base ps)"
        return 0
    fi
    ( cd "$DIR" && $base ps ) | sed 's/^/    /'
    echo "==> Backend health (http://localhost:3000/api/health):"
    code="$(no_proxy=127.0.0.1,localhost curl -s -o /dev/null -w '%{http_code}' \
        http://localhost:3000/api/health 2>/dev/null || true)"
    if [[ "$code" == "200" ]]; then
        echo "    backend: healthy (200)"
    else
        echo "    backend: not healthy (HTTP ${code:-000})" >&2
    fi
}

cmd_logs() {
    local base
    base="$(compose_bin)"
    if _log_dry "would run: (cd $DIR && $base logs -f $*)"; then
        return 0
    fi
    ( cd "$DIR" && $base logs -f "$@" )
}

# mcp — register EdgeMart MCP tools + (re)load the gateway, without the compose
# stack. Used by install.sh's agent stage so agent-only setups still get the
# EdgeMart tools; also available standalone.
cmd_mcp() {
    ensure_demo_env
    mcp_register_and_reload
}

# gateway <up|stop|status> — thin wrappers over the shared gateway helpers so
# install.sh can delegate (e.g. `agent down` -> `deploy.sh gateway stop`).
cmd_gateway() {
    local action="${1:-status}"
    case "$action" in
        up) gateway_up ;;
        stop) gateway_stop ;;
        status)
            if gateway_ready; then
                echo "==> Hermes gateway: healthy (port ${GATEWAY_PORT})"
            else
                echo "==> Hermes gateway: not reachable on port ${GATEWAY_PORT}" >&2
                return 1
            fi
            ;;
        *) echo "Unknown gateway action: $action (up|stop|status)" >&2; return 2 ;;
    esac
}

usage() {
    cat <<EOF
deploy.sh — EdgeMart docker compose stack

Usage:
  ./deploy.sh                   show status + usage
  ./deploy.sh up [ARGS]         prep .env + register MCP + build/start stack
  ./deploy.sh down [ARGS]       stop stack (e.g. -v to remove volumes)
  ./deploy.sh status            compose ps + backend health
  ./deploy.sh logs [SERVICE]    follow logs
  ./deploy.sh mcp               register EdgeMart MCP tools + reload gateway
  ./deploy.sh gateway <up|stop|status>   manage the Hermes gateway

Environment:
  REBUILD_DEMO=Y               Force rebuild even when stack is healthy
  INSTALL_DEMO_REBUILD=1       Same as REBUILD_DEMO
  INSTALL_DEMO_PRUNE_DANGLING=0  Keep dangling images after rebuild (default: prune)

From repo root: ./install.sh demo up  (also runs agent/MCP/gateway setup)
EOF
}

sub="${1:-}"
[[ $# -gt 0 ]] && shift
case "$sub" in
    ""|help|-h|--help)
        usage
        echo
        cmd_status
        ;;
    up) cmd_up "$@" ;;
    down) cmd_down "$@" ;;
    status) cmd_status ;;
    logs) cmd_logs "$@" ;;
    mcp) cmd_mcp ;;
    gateway) cmd_gateway "$@" ;;
    *) echo "Unknown command: $sub (try ./deploy.sh --help)" >&2; exit 2 ;;
esac
