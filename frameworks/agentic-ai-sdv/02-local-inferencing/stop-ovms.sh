#!/bin/bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# Stop the OVMS container started by ./start-ovms.sh. Leaves the OpenVINO IR
# model repository (OVMS_MODEL_REPO_ROOT, default $HOME/models/ovms) untouched.
#
# Removes the container from BOTH the rootless and rootful container stores
# (see vllm-common.sh), then verifies the host port was actually released —
# a stale root-owned container or a leaked Podman listener will otherwise keep
# the port bound and make the next ./start-ovms.sh fail with "address already in use".
#
# Usage: ./stop-ovms.sh [--force]
#   --force   kill a leaked container-runtime listener still holding the port
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"

# vllm-common.sh keys off CONTAINER_NAME / HOST_PORT; map the OVMS_* vars onto
# them before sourcing so the shared cleanup logic operates on the OVMS container.
CONTAINER_NAME="${OVMS_CONTAINER_NAME:-ovms}"
HOST_PORT="${OVMS_PORT:-8000}"
export CONTAINER_NAME HOST_PORT
# shellcheck source=vllm-common.sh
. "$DIR/vllm-common.sh"

FORCE=0
for arg in "$@"; do
  case "$arg" in
    -f|--force) FORCE=1 ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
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

# Port still held after the containers are gone.
report_port_holder
if [ "$FORCE" = 1 ] && kill_port_holder && wait_for_port_free; then
  echo "$CONTAINER_NAME stopped; port $HOST_PORT freed (forced)."
  exit 0
fi

echo "ERROR: port $HOST_PORT is still in use — ./start-ovms.sh will fail to bind."
if [ "$FORCE" = 1 ]; then
  echo "Hint: forced cleanup did not free it. Try: sudo ./stop-ovms.sh --force"
else
  echo "Hint: if the holder above is a leftover container runtime process, run:"
  echo "        ./stop-ovms.sh --force        (or: sudo ./stop-ovms.sh --force)"
  echo "      Or serve on another port:  OVMS_PORT=8101 ./start-ovms.sh"
fi
exit 1
