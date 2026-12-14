#!/bin/bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# Stop only the named SGLang container in this user's selected runtime.
set -uo pipefail
DOCKER_BIN="${DOCKER_BIN:-docker}"
CONTAINER_NAME="${SGLANG_CONTAINER_NAME:-sglang}"
HOST_PORT="${SGLANG_PORT:-8300}"
WAIT_SECS="${SGLANG_PORT_WAIT_SECS:-25}"

usage() {
  cat <<EOF
Usage: ./stop-sglang.sh [--force]
  --force   skip graceful stop and remove the configured container immediately

Only '$CONTAINER_NAME' in the current user's '$DOCKER_BIN' runtime is touched.
Port listeners are never killed; foreign listeners cause an explicit error.
SGLANG_PORT_WAIT_SECS bounds port-release polling (default 25 seconds).
EOF
}

FORCE=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    -f|--force) FORCE=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
  shift
done

case "$CONTAINER_NAME" in
  ""|*[!A-Za-z0-9_.-]*) echo "ERROR: invalid SGLANG_CONTAINER_NAME '$CONTAINER_NAME'" >&2; exit 2 ;;
esac
case "$HOST_PORT" in *[!0-9]*|"") echo "ERROR: invalid SGLANG_PORT '$HOST_PORT'" >&2; exit 2 ;; esac
[ "$HOST_PORT" -ge 1 ] && [ "$HOST_PORT" -le 65535 ] || {
  echo "ERROR: SGLANG_PORT must be 1..65535" >&2
  exit 2
}
case "$WAIT_SECS" in *[!0-9]*|"") echo "ERROR: invalid SGLANG_PORT_WAIT_SECS '$WAIT_SECS'" >&2; exit 2 ;; esac
[ "$WAIT_SECS" -le 3600 ] || {
  echo "ERROR: SGLANG_PORT_WAIT_SECS must be at most 3600" >&2
  exit 2
}
case "${SGLANG_STOP_TIMEOUT:-30}" in
  *[!0-9]*|"") echo "ERROR: invalid SGLANG_STOP_TIMEOUT '${SGLANG_STOP_TIMEOUT:-30}'" >&2; exit 2 ;;
esac
[ "${SGLANG_STOP_TIMEOUT:-30}" -ge 1 ] && [ "${SGLANG_STOP_TIMEOUT:-30}" -le 3600 ] || {
  echo "ERROR: SGLANG_STOP_TIMEOUT must be 1..3600" >&2
  exit 2
}
command -v python3 >/dev/null 2>&1 || {
  echo "ERROR: python3 is required to safely verify host port $HOST_PORT" >&2
  exit 1
}

if "$DOCKER_BIN" container inspect "$CONTAINER_NAME" >/dev/null 2>&1; then
  echo "==> Stopping '$CONTAINER_NAME' (port $HOST_PORT)"
  if [ "$FORCE" != 1 ]; then
    "$DOCKER_BIN" stop -t "${SGLANG_STOP_TIMEOUT:-30}" "$CONTAINER_NAME" >/dev/null 2>&1 || true
  fi
  "$DOCKER_BIN" rm -f "$CONTAINER_NAME" >/dev/null || {
    echo "ERROR: could not remove '$CONTAINER_NAME' from the current user's runtime." >&2
    exit 1
  }
else
  echo "    no '$CONTAINER_NAME' container in the current user's runtime"
fi

port_available() {
  python3 - "$HOST_PORT" <<'PY'
import socket
import sys

sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
# Ignore TIME_WAIT connections, but not a socket that is still listening.
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    sock.bind(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(1)
finally:
    sock.close()
PY
}

waited=0
echo "==> Waiting up to ${WAIT_SECS}s for port $HOST_PORT to be released."
while ! port_available && [ "$waited" -lt "$WAIT_SECS" ]; do
  sleep 1
  waited=$((waited + 1))
done
if ! port_available; then
  echo "ERROR: port $HOST_PORT is still occupied; no listener was killed. Check the owning runtime/user or choose another SGLANG_PORT." >&2
  exit 1
fi
echo "SGLang container '$CONTAINER_NAME' stopped; loopback port $HOST_PORT is free."
