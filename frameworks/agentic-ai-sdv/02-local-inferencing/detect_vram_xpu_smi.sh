#!/usr/bin/env bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

set -euo pipefail

XPU_SMI="${VLLM_XPU_SMI:-xpu-smi}"
FALLBACK_MIB="${VLLM_VRAM_MIB:-32768}"
if [ -n "${VLLM_VRAM_MIB+x}" ]; then
  FALLBACK_SOURCE="configured"
else
  FALLBACK_SOURCE="assumed"
fi

if ! [[ "$FALLBACK_MIB" =~ ^[0-9]+$ ]] || [ "$FALLBACK_MIB" -le 0 ]; then
  echo "WARNING: invalid VLLM_VRAM_MIB='$FALLBACK_MIB'; assuming 32768 MiB per GPU." >&2
  FALLBACK_MIB=32768
  FALLBACK_SOURCE="assumed"
fi

vram_mib=""
if command -v "$XPU_SMI" >/dev/null 2>&1; then
  totals="$(LC_ALL=C "$XPU_SMI" --display=MEMORY 2>/dev/null \
    | awk -F',' '
        /^[[:space:]]*[0-9]+([.][0-9]+)?[[:space:]]*,/ {
          gsub(/[[:space:]]/, "", $2)
          if ($2 ~ /^[0-9]+([.][0-9]+)?$/ && $2 > 0) print int($2)
        }
      ' || true)"
  if [ -n "$totals" ]; then
    vram_mib="$(printf '%s\n' "$totals" | sort -n | head -n 1)"
  fi
fi

if [ -n "$vram_mib" ]; then
  printf 'VLLM_VRAM_MIB_DETECTED=%s\n' "$vram_mib"
  printf 'VLLM_VRAM_SOURCE=xpu-smi\n'
else
  if command -v "$XPU_SMI" >/dev/null 2>&1; then
    echo "WARNING: '$XPU_SMI --display=MEMORY' did not report parseable total GPU memory." >&2
  else
    echo "WARNING: '$XPU_SMI' not found; using VRAM fallback." >&2
  fi
  printf 'VLLM_VRAM_MIB_DETECTED=%s\n' "$FALLBACK_MIB"
  printf 'VLLM_VRAM_SOURCE=%s\n' "$FALLBACK_SOURCE"
fi