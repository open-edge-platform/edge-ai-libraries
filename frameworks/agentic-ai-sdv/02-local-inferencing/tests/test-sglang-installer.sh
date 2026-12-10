#!/usr/bin/env bash
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export INSTALL_SKIP_HOST=1
unset INFER_BACKEND

preview() {
    bash "$ROOT/install.sh" --no-log --dry-run "$@" 2>&1
}

expect() {
    local output="$1" text="$2"
    if [[ "$output" != *"$text"* ]]; then
        printf 'FAIL: expected %s in:\n%s\n' "$text" "$output" >&2
        exit 1
    fi
}

expect "$(preview inference --sglang up sglang-qwen3-0.6b)" \
    "deploy-sglang.sh up sglang-qwen3-0.6b"
expect "$(preview inference status --backend=sglang)" "deploy-sglang.sh status"
expect "$(preview inference --backend sglang stop)" "stop-sglang.sh"
expect "$(preview inference --sglang measure)" "measurement.sh (SGLang)"
expect "$(preview inference status)" "deploy.sh status"
expect "$(preview inference --ovms status)" "deploy-ovms.sh status"
expect "$(preview inference --vllm status)" "deploy.sh status"

output="$(preview agent setup --sglang)"
expect "$output" "Inference backend: sglang"
expect "$output" "sglang-qwen3.5-4b"
expect "$output" "http://127.0.0.1:8301/v1"
expect "$output" "http://127.0.0.1:8301/v1/models"
expect "$output" "--model Qwen3.5-4B"

output="$(INFER_BACKEND=sglang preview agent setup)"
expect "$output" "deploy-sglang.sh up sglang-qwen3.5-4b"

if output="$(preview agent setup --sglang --model sglang-qwen3-0.6b)"; then
    echo "FAIL: an inference-only profile was accepted for Hermes" >&2
    exit 1
fi
expect "$output" "at least 65536 tokens"

if output="$(preview inference --backend invalid status)"; then
    echo "FAIL: an invalid backend was accepted" >&2
    exit 1
fi
expect "$output" "Unknown backend"

echo "SGLang installer checks passed"
