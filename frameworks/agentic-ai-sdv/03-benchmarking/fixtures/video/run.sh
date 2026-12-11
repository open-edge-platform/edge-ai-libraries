#!/usr/bin/env bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# One-shot video analysis benchmark. Defaults to lion_480p.mp4; override via env.
set -euo pipefail

cd "$(dirname "$0")"

VIDEO="${VIDEO:-lion_480p.mp4}"
PY="${PYTHON:-python3}"
BASE_URL="${BENCH_BASE_URL:-http://localhost:8000/v1}"
MODEL="${BENCH_MODEL:-Qwen3.6-35B-A3B}"
FRAMES="${FRAMES:-8}"
WIDTH="${WIDTH:-640}"
MAX_TOKENS="${MAX_TOKENS:-512}"
RUNS="${RUNS:-3}"
OUT="${OUT:-results_$(basename "${VIDEO%.*}").json}"

if [[ ! -f "$VIDEO" ]]; then
  echo "video not found: $VIDEO (set VIDEO=/path/to/clip.mp4)" >&2
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1 && ! "$PY" -c "import cv2" >/dev/null 2>&1; then
  echo "need ffmpeg on PATH or: pip install -r requirements.txt" >&2
  exit 1
fi

echo "video   : $VIDEO"
echo "endpoint: $BASE_URL"
echo "model   : $MODEL"
echo "frames  : $FRAMES @ ${WIDTH}px | runs: $RUNS | max_tokens: $MAX_TOKENS"
echo

exec "$PY" video_bench.py \
  --video "$VIDEO" \
  --base-url "$BASE_URL" \
  --model "$MODEL" \
  --frames "$FRAMES" \
  --width "$WIDTH" \
  --max-tokens "$MAX_TOKENS" \
  --runs "$RUNS" \
  --json "$OUT" \
  --print-response \
  "$@"
