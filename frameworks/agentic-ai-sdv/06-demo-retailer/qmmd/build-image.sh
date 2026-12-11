#!/usr/bin/env bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# Podman's docker-compose provider builds without container network; use plain docker/podman build.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
docker build -t edgemart-qmmd:latest "$root/qmmd"
