#!/bin/bash
# Preflight for llama.cpp Vulkan: render nodes + optional vulkaninfo.
# Exit 0 when basic GPU access looks OK; 1 with hints otherwise.
set -uo pipefail

ok=0

echo "==> Vulkan / DRI preflight"

if compgen -G "/dev/dri/renderD*" >/dev/null 2>&1; then
  echo "    OK: /dev/dri render nodes present ($(ls /dev/dri/renderD* 2>/dev/null | tr '\n' ' '))"
  ok=1
else
  echo "    FAIL: no /dev/dri/renderD* — GPU inference will not work."
  echo "          Install GPU drivers and ensure the user can access render nodes."
fi

if command -v vulkaninfo >/dev/null 2>&1; then
  if vulkaninfo --summary 2>/dev/null | grep -qiE 'intel|anv|deviceType.*DISCRETE|deviceType.*INTEGRATED'; then
    echo "    OK: vulkaninfo reports at least one GPU device."
  else
    echo "    WARN: vulkaninfo ran but no obvious GPU device in summary."
  fi
else
  echo "    WARN: vulkaninfo not installed (optional: apt install vulkan-tools mesa-vulkan-drivers)."
fi

if [ "$ok" -eq 0 ]; then
  exit 1
fi
exit 0
