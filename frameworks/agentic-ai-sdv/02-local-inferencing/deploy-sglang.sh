#!/bin/bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# Manage the configured SGLang Intel XPU models.
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
CONF="${DEPLOY_CONF:-$DIR/deploy-sglang.conf}"
DOCKER_BIN="${DOCKER_BIN:-docker}"

MODEL_NAMES=()
MODEL_ENVS=()
MODEL_PORTS=()

model() {
  local name="${1:-}"
  [ "$#" -gt 0 ] && shift
  if [ -z "$name" ]; then
    echo "deploy-sglang.conf: 'model' line with no name" >&2
    exit 2
  fi
  case "$name" in
    *[!A-Za-z0-9._-]*)
      echo "deploy-sglang.conf: invalid model name '$name'" >&2
      exit 2
      ;;
  esac

  local kv key port="" has_model=0
  for kv in "$@"; do
    case "$kv" in *=*) ;; *)
      echo "deploy-sglang.conf: '$name': expected KEY=VALUE, got '$kv'" >&2
      exit 2
      ;;
    esac
    key="${kv%%=*}"
    case "$key" in
      HF_MODEL_ID|HF_MODEL_CACHE_ROOT|SGLANG_IMAGE|SGLANG_PORT|SGLANG_CONTEXT_LENGTH|SGLANG_TP_SIZE|SGLANG_MEM_FRACTION_STATIC|SGLANG_PAGE_SIZE|SGLANG_TOOL_CALL_PARSER|SGLANG_REASONING_PARSER|SGLANG_MOE_RUNNER_BACKEND|SGLANG_DTYPE|SGLANG_CHUNKED_PREFILL_SIZE|SGLANG_MAX_RUNNING_REQUESTS|SGLANG_MAX_TOTAL_TOKENS|SGLANG_DISABLE_RADIX_CACHE|SGLANG_DISABLE_CUDA_GRAPH|SGLANG_CPU_OFFLOAD_GB|SGLANG_SHM_SIZE|SGLANG_STOP_TIMEOUT|SGLANG_PORT_WAIT_SECS|SGLANG_PODMAN_NETWORK) ;;
      *)
        echo "deploy-sglang.conf: '$name': unsupported setting '$key'" >&2
        exit 2
        ;;
    esac
    if [ "$key" = HF_MODEL_ID ]; then
      [ -n "${kv#*=}" ] || {
        echo "deploy-sglang.conf: '$name': HF_MODEL_ID must not be empty" >&2
        exit 2
      }
      has_model=1
    fi
    [ "$key" = SGLANG_PORT ] && port="${kv#*=}"
  done
  [ "$has_model" = 1 ] || {
    echo "deploy-sglang.conf: '$name': HF_MODEL_ID is required" >&2
    exit 2
  }
  [ -n "$port" ] || port=8300
  case "$port" in *[!0-9]*|"")
    echo "deploy-sglang.conf: '$name': invalid SGLANG_PORT '$port'" >&2
    exit 2
    ;;
  esac
  [ "$port" -ge 1 ] && [ "$port" -le 65535 ] || {
    echo "deploy-sglang.conf: '$name': SGLANG_PORT must be 1..65535" >&2
    exit 2
  }
  MODEL_NAMES+=("$name")
  MODEL_ENVS+=("$*")
  MODEL_PORTS+=("$port")
}

load_config() {
  [ -f "$CONF" ] || { echo "ERROR: config not found: $CONF" >&2; exit 1; }
  # shellcheck source=deploy-sglang.conf
  . "$CONF"
  [ "${#MODEL_NAMES[@]}" -gt 0 ] || {
    echo "ERROR: no 'model' entries in $CONF" >&2
    exit 1
  }
  local i j
  for ((i = 0; i < ${#MODEL_NAMES[@]}; i++)); do
    for ((j = i + 1; j < ${#MODEL_NAMES[@]}; j++)); do
      [ "${MODEL_NAMES[i]}" != "${MODEL_NAMES[j]}" ] || {
        echo "ERROR: duplicate model name '${MODEL_NAMES[i]}' in $CONF" >&2
        exit 2
      }
      [ "${MODEL_PORTS[i]}" != "${MODEL_PORTS[j]}" ] || {
        echo "ERROR: duplicate SGLANG_PORT ${MODEL_PORTS[i]} in $CONF" >&2
        exit 2
      }
    done
  done
}

index_of() {
  local name="$1" i
  for ((i = 0; i < ${#MODEL_NAMES[@]}; i++)); do
    if [ "${MODEL_NAMES[i]}" = "$name" ]; then
      REPLY="$i"
      return 0
    fi
  done
  echo "ERROR: no model named '$name' in $CONF (configured: ${MODEL_NAMES[*]})" >&2
  return 1
}

run_start() {
  local idx="$1"; shift
  local -a env_args=()
  read -r -a env_args <<<"${MODEL_ENVS[idx]}"
  (
    export "${env_args[@]}"
    export SGLANG_CONTAINER_NAME="${MODEL_NAMES[idx]}"
    exec "$DIR/start-sglang.sh" "$@"
  )
}

run_stop() {
  local idx="$1"; shift
  local -a env_args=()
  read -r -a env_args <<<"${MODEL_ENVS[idx]}"
  (
    export "${env_args[@]}"
    export SGLANG_CONTAINER_NAME="${MODEL_NAMES[idx]}"
    exec "$DIR/stop-sglang.sh" "$@"
  )
}

cmd_pull() {
  local -a targets=() failed=()
  local name idx rc=0
  if [ "$#" -eq 0 ]; then
    for ((idx = 0; idx < ${#MODEL_NAMES[@]}; idx++)); do targets+=("$idx"); done
  else
    for name in "$@"; do index_of "$name" || return 1; targets+=("$REPLY"); done
  fi
  echo "==> Pull ${#targets[@]} model(s); downloads run sequentially."
  for idx in "${targets[@]}"; do
    echo
    echo "### [${MODEL_NAMES[idx]}] pull"
    if run_start "$idx" --pull-only; then
      echo "### [${MODEL_NAMES[idx]}] cached"
    else
      local pull_rc=$?
      echo "### [${MODEL_NAMES[idx]}] FAILED (rc=$pull_rc)"
      failed+=("${MODEL_NAMES[idx]}")
      rc=1
    fi
  done
  [ "$rc" -eq 0 ] && echo "==> All pulls OK." || echo "==> Pull failures: ${failed[*]}"
  return "$rc"
}

cmd_up() {
  [ "$#" -eq 1 ] || { echo "usage: ./deploy-sglang.sh up <name>" >&2; return 2; }
  index_of "$1" || return 1
  local target="$REPLY" idx rc=0

  echo "==> Stopping other configured SGLang models only."
  for ((idx = 0; idx < ${#MODEL_NAMES[@]}; idx++)); do
    [ "$idx" = "$target" ] && continue
    run_stop "$idx" || rc=1
  done
  [ "$rc" -eq 0 ] || {
    echo "ERROR: a configured SGLang container could not be stopped; not starting another." >&2
    return 1
  }
  echo "==> Activating '${MODEL_NAMES[target]}' (port ${MODEL_PORTS[target]})"
  run_start "$target" --force
}

cmd_down() {
  local -a targets=()
  local name idx rc=0
  if [ "$#" -eq 0 ]; then
    for ((idx = 0; idx < ${#MODEL_NAMES[@]}; idx++)); do targets+=("$idx"); done
  else
    for name in "$@"; do index_of "$name" || return 1; targets+=("$REPLY"); done
  fi
  for idx in "${targets[@]}"; do
    echo "### [${MODEL_NAMES[idx]}] down"
    run_stop "$idx" || rc=1
  done
  return "$rc"
}

cmd_status() {
  local idx name port state code
  printf '%-24s %-8s %-12s %s\n' NAME PORT STATE API
  for ((idx = 0; idx < ${#MODEL_NAMES[@]}; idx++)); do
    name="${MODEL_NAMES[idx]}"
    port="${MODEL_PORTS[idx]}"
    state="$("$DOCKER_BIN" inspect -f '{{.State.Status}}' "$name" 2>/dev/null || echo -)"
    code="-"
    if [ "$state" = running ]; then
      code="$(no_proxy=127.0.0.1 curl -s -o /dev/null -w '%{http_code}' \
        "http://127.0.0.1:${port}/v1/models" 2>/dev/null)"
      [ "$code" = 200 ] && code="ready(200)" || code="loading(${code:-000})"
    fi
    printf '%-24s %-8s %-12s %s\n' "$name" "$port" "$state" "$code"
  done
}

cmd_logs() {
  [ "$#" -eq 1 ] || { echo "usage: ./deploy-sglang.sh logs <name>" >&2; return 2; }
  index_of "$1" || return 1
  exec "$DOCKER_BIN" logs -f "${MODEL_NAMES[REPLY]}"
}

usage() {
  cat <<EOF
deploy-sglang.sh — manage SGLang Intel XPU models from $CONF

Usage:
  ./deploy-sglang.sh                   show status + usage (safe default)
  ./deploy-sglang.sh pull [name...]    download image/model; do not serve
  ./deploy-sglang.sh up <name>         activate configured model
  ./deploy-sglang.sh down [name...]    stop configured model(s), or all
  ./deploy-sglang.sh status            show state + API readiness
  ./deploy-sglang.sh logs <name>       follow configured container logs

Configured models:
EOF
  cmd_status
}

load_config
sub="${1:-}"
[ "$#" -eq 0 ] || shift
case "$sub" in
  ""|help|-h|--help) usage ;;
  pull) cmd_pull "$@" ;;
  up) cmd_up "$@" ;;
  down) cmd_down "$@" ;;
  status) cmd_status ;;
  logs) cmd_logs "$@" ;;
  *) echo "Unknown command: $sub (try ./deploy-sglang.sh --help)" >&2; exit 2 ;;
esac
