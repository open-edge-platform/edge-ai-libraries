#!/usr/bin/env bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# Synchronize Hermes API and active-model settings into the EdgeMart environment.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HERMES_ENV="${HERMES_ENV:-$HOME/.hermes/.env}"
DEMO_ENV="${DEMO_ENV:-$ROOT/.env}"
VISION_TIMEOUT_MS="${VISION_TIMEOUT_MS:-60000}"
RESTART_BACKEND=0
ENV_CHANGED=0

usage() {
  cat <<'EOF'
Usage: sync-hermes-api-key.sh [--restart-backend]

Keeps the EdgeMart API key and vision endpoint aligned with the active Hermes
model. Sources of truth: ~/.hermes/.env and `hermes config get model.*`.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --restart-backend) RESTART_BACKEND=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [[ ! -f "$HERMES_ENV" ]]; then
  echo "Missing $HERMES_ENV — create it and supply your own API_SERVER_KEY before syncing." >&2
  exit 1
fi

key="$(sed -n 's/^API_SERVER_KEY=//p' "$HERMES_ENV" | head -n1)"
if [[ -z "$key" ]]; then
  echo "API_SERVER_KEY is not set in $HERMES_ENV" >&2
  exit 1
fi

set_demo_env() {
  local name="$1" value="$2"
  if grep -qE "^${name}=" "$DEMO_ENV" 2>/dev/null; then
    grep -qxF "$name=$value" "$DEMO_ENV" && return 0
    local replacement
    replacement="$(printf '%s' "$value" | sed 's/[\\&#]/\\&/g')"
    sed -i "s#^${name}=.*#$name=$replacement#" "$DEMO_ENV"
  else
    printf '%s=%s\n' "$name" "$value" >>"$DEMO_ENV"
  fi
  ENV_CHANGED=1
}

touch "$DEMO_ENV"
set_demo_env HERMES_API_KEY "$key"

if command -v hermes >/dev/null 2>&1; then
  active_model="$(hermes config get model.default 2>/dev/null | head -n1 || true)"
  base_url="$(hermes config get model.base_url 2>/dev/null | head -n1 || true)"
  if [[ -n "$active_model" && "$base_url" =~ ^(https?://)([^/:]+)(:[0-9]+)?(/[^/]+/?$) ]]; then
    scheme="${BASH_REMATCH[1]}"
    host="${BASH_REMATCH[2]}"
    port="${BASH_REMATCH[3]}"
    path="${BASH_REMATCH[4]%/}"
    case "$host" in localhost|127.0.0.1|::1|host.docker.internal) host=127.0.0.1 ;; esac
    set_demo_env VISION_MODEL_URL "${scheme}${host}${port}${path}/chat/completions"
    set_demo_env VISION_MODEL_NAME "$active_model"
  else
    echo "Could not resolve the active Hermes model; retaining existing vision settings." >&2
  fi
fi
set_demo_env VISION_TIMEOUT_MS "$VISION_TIMEOUT_MS"

if [[ "$ENV_CHANGED" -eq 1 ]]; then
  echo "Updated $DEMO_ENV from Hermes configuration."
else
  echo "EdgeMart environment already matches Hermes configuration."
fi

docker_is_podman() {
  local docker_path out
  docker_path="$(command -v docker 2>/dev/null || true)"
  [[ -n "$docker_path" ]] || return 1
  case "$(readlink -f "$docker_path" 2>/dev/null || true)" in *[Pp]odman*) return 0 ;; esac
  out="$(docker --version 2>/dev/null || true)"
  [[ "$out" == *[Pp]odman* ]] && return 0
  out="$(docker info 2>&1 || true)"
  [[ "$out" == *buildahVersion* || "$out" == *[Pp]odman* ]]
}

compose_command() {
  if docker_is_podman; then
    if command -v podman-compose >/dev/null 2>&1; then COMPOSE=(podman-compose)
    elif command -v docker-compose >/dev/null 2>&1; then COMPOSE=(docker-compose)
    else COMPOSE=(docker compose); fi
  elif docker compose version >/dev/null 2>&1; then
    COMPOSE=(docker compose)
  else
    COMPOSE=(docker-compose)
  fi
}

if [[ "$RESTART_BACKEND" -eq 1 ]]; then
  if command -v docker >/dev/null 2>&1; then
    compose_command
    recreate=()
    [[ "$ENV_CHANGED" -eq 1 ]] && recreate=(--force-recreate)
    (cd "$ROOT" && "${COMPOSE[@]}" up -d "${recreate[@]}" backend)
    echo "Restarted backend with ${COMPOSE[*]}."
  else
    echo "docker not found — restart backend manually after syncing." >&2
    exit 1
  fi
fi
