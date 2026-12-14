#!/bin/bash
# Stop the llama.cpp container started by ./start-llamacpp.sh. Leaves the GGUF
# cache (LLAMACPP_MODEL_CACHE_ROOT) untouched.
#
# Usage: ./stop-llamacpp.sh [--force]
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"

CONTAINER_NAME="${LLAMACPP_CONTAINER_NAME:-llamacpp}"
HOST_PORT="${LLAMACPP_PORT:-8200}"
export CONTAINER_NAME HOST_PORT
# shellcheck source=vllm-common.sh
. "$DIR/vllm-common.sh"

FORCE=0
for arg in "$@"; do
  case "$arg" in
    -f|--force) FORCE=1 ;;
    -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg (try --help)" >&2; exit 2 ;;
  esac
done

echo "==> Stopping '$CONTAINER_NAME' (port $HOST_PORT)"
rm_failed=0
remove_vllm_container || rm_failed=1

if wait_for_port_free; then
  [ "$rm_failed" = 0 ] || { echo "ERROR: a container could not be removed (see above)."; exit 1; }
  echo "$CONTAINER_NAME stopped; port $HOST_PORT is free."
  exit 0
fi

report_port_holder
if [ "$FORCE" = 1 ] && kill_port_holder && wait_for_port_free; then
  echo "$CONTAINER_NAME stopped; port $HOST_PORT freed (forced)."
  exit 0
fi

echo "ERROR: port $HOST_PORT is still in use — ./start-llamacpp.sh will fail to bind."
if [ "$FORCE" = 1 ]; then
  echo "Hint: forced cleanup did not free it. Try: sudo ./stop-llamacpp.sh --force"
else
  echo "Hint: ./stop-llamacpp.sh --force   (or: sudo ./stop-llamacpp.sh --force)"
  echo "      Or use another port: LLAMACPP_PORT=8201 ./start-llamacpp.sh"
fi
exit 1
