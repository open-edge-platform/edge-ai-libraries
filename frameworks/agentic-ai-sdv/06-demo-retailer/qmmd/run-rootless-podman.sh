#!/usr/bin/env bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# Start qmmd on rootless Podman (external docker-compose cannot pass --group-add keep-groups).
# Requires: edgemart-qmmd:latest (./build-image.sh), Intel GPU, user in video/render groups.
set -euo pipefail

name="${QMMD_CONTAINER_NAME:-pos-qmmd}"

podman rm -f "$name" 2>/dev/null || true

podman run -d --name "$name" --replace \
  --privileged \
  --pid=host \
  --network=host \
  --group-add keep-groups \
  --security-opt apparmor=unconfined \
  --device /dev/dri:/dev/dri \
  -v /sys:/sys \
  -v /proc:/proc:ro \
  -v /run:/run:ro \
  edgemart-qmmd:latest

echo "qmmd listening on http://127.0.0.1:9101/metrics (container: $name)"
echo "Stop compose qmmd if both run: docker compose stop qmmd"
