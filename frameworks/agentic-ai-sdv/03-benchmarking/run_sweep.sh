#!/bin/bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# run_sweep.sh — run the multi-model benchmark sweep defined in a YAML config.
#
#   ./run_sweep.sh --config multi_model_bench.yaml
#
# Thin wrapper around `python -m bench.sweep`; all flags are passed through.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON="${BENCH_PYTHON:-$DIR/.venv/bin/python}"
exec "$PYTHON" -m bench.sweep "$@"
