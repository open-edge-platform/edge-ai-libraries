#!/bin/bash
# deploy-llamacpp.sh — manage llama.cpp Vulkan models from deploy-llamacpp.conf.
#
# Only ONE llama.cpp model runs at a time: `up <name>` stops other configured
# models first. Does not stop vLLM/OVMS containers.
#
# Usage:
#   ./deploy-llamacpp.sh                      show status + usage
#   ./deploy-llamacpp.sh pull [name...]       download GGUF into cache, no serve
#   ./deploy-llamacpp.sh up <name>            make <name> the active model
#   ./deploy-llamacpp.sh down [name...]       stop model(s); no name = all
#   ./deploy-llamacpp.sh status               running state + API readiness
#   ./deploy-llamacpp.sh logs <name>          follow container logs
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
CONF="${DEPLOY_CONF:-$DIR/deploy-llamacpp.conf}"
DOCKER_BIN="${DOCKER_BIN:-docker}"

MODEL_NAMES=()
MODEL_ENVS=()
MODEL_PORTS=()

model() {
  local name="$1"; shift
  if [ -z "$name" ]; then
    echo "deploy-llamacpp.conf: 'model' line with no name" >&2; exit 2
  fi
  case "$name" in
    *[!A-Za-z0-9._-]*) echo "deploy-llamacpp.conf: invalid name '$name'" >&2; exit 2 ;;
  esac
  local port=""
  local kv
  for kv in "$@"; do
    case "$kv" in
      *=*) : ;;
      *) echo "deploy-llamacpp.conf: '$name': expected KEY=VALUE, got '$kv'" >&2; exit 2 ;;
    esac
    [ "${kv%%=*}" = "LLAMACPP_PORT" ] && port="${kv#*=}"
  done
  MODEL_NAMES+=("$name")
  MODEL_ENVS+=("$*")
  MODEL_PORTS+=("$port")
}

load_config() {
  [ -f "$CONF" ] || { echo "ERROR: config not found: $CONF" >&2; exit 1; }
  # shellcheck source=deploy-llamacpp.conf
  . "$CONF"
  [ "${#MODEL_NAMES[@]}" -gt 0 ] || { echo "ERROR: no 'model' entries in $CONF" >&2; exit 1; }
  local i j
  for ((i = 0; i < ${#MODEL_NAMES[@]}; i++)); do
    for ((j = i + 1; j < ${#MODEL_NAMES[@]}; j++)); do
      [ "${MODEL_NAMES[i]}" = "${MODEL_NAMES[j]}" ] && \
        { echo "ERROR: duplicate model name '${MODEL_NAMES[i]}' in $CONF" >&2; exit 1; }
      if [ -n "${MODEL_PORTS[i]}" ] && [ "${MODEL_PORTS[i]}" = "${MODEL_PORTS[j]}" ]; then
        echo "ERROR: duplicate LLAMACPP_PORT ${MODEL_PORTS[i]}" >&2
        exit 1
      fi
    done
  done
}

index_of() {
  local n="$1" i
  for ((i = 0; i < ${#MODEL_NAMES[@]}; i++)); do
    [ "${MODEL_NAMES[i]}" = "$n" ] && { REPLY="$i"; return 0; }
  done
  echo "ERROR: no model named '$n' in $CONF (configured: ${MODEL_NAMES[*]})" >&2
  return 1
}

run_start() {
  local idx="$1"; shift
  ( export LLAMACPP_CONTAINER_NAME="${MODEL_NAMES[idx]}"
    # shellcheck disable=SC2086
    export ${MODEL_ENVS[idx]}
    exec "$DIR/start-llamacpp.sh" "$@" )
}

run_stop() {
  local idx="$1"; shift
  ( export LLAMACPP_CONTAINER_NAME="${MODEL_NAMES[idx]}"
    # shellcheck disable=SC2086
    export ${MODEL_ENVS[idx]}
    exec "$DIR/stop-llamacpp.sh" "$@" )
}

cmd_pull() {
  local names=("$@") targets=() idx rc=0 failed=()
  if [ "${#names[@]}" -eq 0 ]; then mapfile -t targets < <(seq 0 $((${#MODEL_NAMES[@]} - 1))); else
    for n in "${names[@]}"; do index_of "$n" || exit 1; targets+=("$REPLY"); done
  fi
  echo "==> Pull ${#targets[@]} model(s) — downloads are sequential."
  for idx in "${targets[@]}"; do
    echo ""
    echo "### [${MODEL_NAMES[idx]}] pull"
    if run_start "$idx" --pull-only; then
      echo "### [${MODEL_NAMES[idx]}] cached"
    else
      failed+=("${MODEL_NAMES[idx]}"); rc=1
    fi
  done
  echo ""
  [ "$rc" = 0 ] && echo "==> All pulls OK." || echo "==> Pull failures: ${failed[*]}"
  return "$rc"
}

cmd_up() {
  [ "$#" -eq 1 ] || { echo "usage: ./deploy-llamacpp.sh up <name>" >&2; exit 2; }
  index_of "$1" || exit 1
  local target="$REPLY" idx

  echo "==> Stopping other configured llama.cpp models"
  for ((idx = 0; idx < ${#MODEL_NAMES[@]}; idx++)); do
    [ "$idx" = "$target" ] && continue
    run_stop "$idx" >/dev/null 2>&1 || true
  done

  echo "==> Activating '${MODEL_NAMES[target]}' (port ${MODEL_PORTS[target]:-8200})"
  if "$DOCKER_BIN" container inspect "${MODEL_NAMES[target]}" >/dev/null 2>&1; then
    echo "    existing container found — recreating via start-llamacpp.sh"
    run_stop "$target" --force || true
  fi
  run_start "$target" --force
}

cmd_down() {
  local names=("$@") targets=() idx rc=0
  if [ "${#names[@]}" -eq 0 ]; then mapfile -t targets < <(seq 0 $((${#MODEL_NAMES[@]} - 1))); else
    for n in "${names[@]}"; do index_of "$n" || exit 1; targets+=("$REPLY"); done
  fi
  for idx in "${targets[@]}"; do
    echo "### [${MODEL_NAMES[idx]}] down"
    run_stop "$idx" || rc=1
  done
  return "$rc"
}

cmd_status() {
  local idx name port state code
  printf '%-22s %-8s %-12s %s\n' NAME PORT STATE API
  for ((idx = 0; idx < ${#MODEL_NAMES[@]}; idx++)); do
    name="${MODEL_NAMES[idx]}"; port="${MODEL_PORTS[idx]:-8200}"
    state="$("$DOCKER_BIN" inspect -f '{{.State.Status}}' "$name" 2>/dev/null || echo -)"
    code="-"
    if [ "$state" = running ]; then
      code="$(no_proxy=127.0.0.1 curl -s -o /dev/null -w '%{http_code}' \
              "http://127.0.0.1:${port}/v1/models" 2>/dev/null)"
      [ "$code" = 200 ] && code="ready(200)" || code="loading(${code:-000})"
    fi
    printf '%-22s %-8s %-12s %s\n' "$name" "$port" "$state" "$code"
  done
}

cmd_logs() {
  [ "$#" -eq 1 ] || { echo "usage: ./deploy-llamacpp.sh logs <name>" >&2; exit 2; }
  index_of "$1" || exit 1
  exec "$DOCKER_BIN" logs -f "${MODEL_NAMES[REPLY]}"
}

usage() {
  cat <<EOF
deploy-llamacpp.sh — llama.cpp Vulkan models from $CONF

Usage:
  ./deploy-llamacpp.sh                   show this status + usage
  ./deploy-llamacpp.sh pull [name...]    download GGUF into cache (no serve)
  ./deploy-llamacpp.sh up <name>         make <name> the active model
  ./deploy-llamacpp.sh down [name...]    stop model(s); no name = all
  ./deploy-llamacpp.sh status            show running state + API readiness
  ./deploy-llamacpp.sh logs <name>       follow container logs

Configured models:
EOF
  cmd_status
}

load_config
sub="${1:-}"; [ "$#" -gt 0 ] && shift
case "$sub" in
  ""|help|-h|--help) usage ;;
  pull)   cmd_pull "$@" ;;
  up)     cmd_up "$@" ;;
  down)   cmd_down "$@" ;;
  status) cmd_status ;;
  logs)   cmd_logs "$@" ;;
  *) echo "Unknown command: $sub (try ./deploy-llamacpp.sh --help)" >&2; exit 2 ;;
esac
