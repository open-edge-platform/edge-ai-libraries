#!/bin/bash
# detect_llamacpp_gpus.sh — resolve which Vulkan devices llama-server should use.
#
# Combines two signals:
#   1) Host discrete GPU count (M): render nodes NOT on the Intel iGPU PCI slot
#      00:02.0 (same heuristic as start.sh / install.sh host_has_discrete_gpu).
#   2) The container's own `llama-server --list-devices` output (authoritative
#      Vulkan names: Vulkan0, Vulkan1, ...).
#
# When the parsed Vulkan count N exceeds the discrete count M, integrated GPUs
# are filtered out (by description, then by taking the last M indices) so we
# never offload onto the iGPU. Result is capped to M devices.
#
# Diagnostics go to stderr; the machine-readable result goes to stdout as:
#   LLAMACPP_RESOLVED_DEVICES=Vulkan0,Vulkan1
#   LLAMACPP_RESOLVED_COUNT=2
#
# Env in: LLAMACPP_IMAGE (required), DOCKER_BIN (optional).
# Exit non-zero on failure so the caller can fail fast before binding the port.
set -uo pipefail
DOCKER_BIN="${DOCKER_BIN:-docker}"
IMAGE="${LLAMACPP_IMAGE:-ghcr.io/ggml-org/llama.cpp:server-vulkan-b11960}"

log() { echo "$@" >&2; }

# --- 1. Host discrete GPU count (skip the Intel iGPU at PCI slot 00:02.0) -----
discrete_render_count() {
  local dev addr count=0
  for dev in /sys/class/drm/renderD*/device; do
    [ -e "$dev" ] || continue
    addr="$(basename "$(readlink -f "$dev" 2>/dev/null || true)")"
    case "$addr" in
      *:00:02.0) ;;                 # integrated Intel GPU — skip
      *) count=$((count + 1)) ;;    # discrete render node
    esac
  done
  echo "$count"
}

# --- 2/3. Same runtime-aware user/group as start-llamacpp.sh so --list-devices
#          can actually open /dev/dri inside the throwaway container. ----------
resolve_run_identity() {
  if "$DOCKER_BIN" info --format '{{.Host.Security.Rootless}}' 2>/dev/null | grep -q true; then
    RUN_USER="0:0"
    GROUP_OPTS=(--group-add keep-groups)
  else
    RUN_USER="$(id -u):$(id -g)"
    local render_gid
    render_gid="$(stat -c '%g' /dev/dri/render* 2>/dev/null | head -n 1)"
    GROUP_OPTS=()
    [ -n "$render_gid" ] && GROUP_OPTS=(--group-add "$render_gid")
  fi
}

M="$(discrete_render_count)"
if [ "$M" -le 0 ]; then
  log "detect_llamacpp_gpus: no discrete render nodes found; assuming M=1 (single GPU / iGPU / CPU)."
  M=1
fi
log "detect_llamacpp_gpus: discrete GPU count (host) = $M"

resolve_run_identity

# --list-devices is cheap: no model load, prints the device table and exits.
raw="$("$DOCKER_BIN" run --rm --pull=never \
        --user "$RUN_USER" \
        "${GROUP_OPTS[@]}" \
        --device /dev/dri \
        "$IMAGE" --list-devices 2>&1)" || {
  log "detect_llamacpp_gpus: '--list-devices' failed:"
  log "$raw"
  exit 1
}

# Parse lines like:  "  Vulkan0: Intel(R) Graphics (BMG G31) (32656 MiB, ...)"
# Keep device id + description together for the discrete filter below.
mapfile -t dev_lines < <(printf '%s\n' "$raw" | sed -n 's/^[[:space:]]*\(Vulkan[0-9]\+\):[[:space:]]*\(.*\)$/\1\t\2/p')

if [ "${#dev_lines[@]}" -eq 0 ]; then
  log "detect_llamacpp_gpus: no Vulkan devices parsed from --list-devices output:"
  log "$raw"
  exit 1
fi

names=()
descs=()
for line in "${dev_lines[@]}"; do
  names+=("${line%%$'\t'*}")
  descs+=("${line#*$'\t'}")
done
N="${#names[@]}"
log "detect_llamacpp_gpus: Vulkan devices reported (container) = $N"

# --- Discrete-only filter when the container sees more GPUs than the host has
#     discrete ones (i.e. an iGPU is present in the Vulkan list). --------------
sel_names=()
if [ "$N" -gt "$M" ]; then
  # First drop obvious integrated GPUs by description; keep known discrete markers.
  for i in "${!names[@]}"; do
    d="${descs[$i]}"
    case "$d" in
      *UHD*|*"Iris"*|*"integrated"*|*"Integrated"*) ;;      # skip iGPU
      *) sel_names+=("${names[$i]}") ;;
    esac
  done
  # If description filtering was inconclusive, fall back to the last M indices
  # (common layout: Vulkan0 = iGPU, Vulkan1+ = discrete cards).
  if [ "${#sel_names[@]}" -ne "$M" ]; then
    sel_names=("${names[@]: -$M}")
  fi
else
  sel_names=("${names[@]}")
fi

# Never pass more devices than the host discrete count.
if [ "${#sel_names[@]}" -gt "$M" ]; then
  sel_names=("${sel_names[@]:0:$M}")
fi

resolved="$(IFS=,; echo "${sel_names[*]}")"
log "detect_llamacpp_gpus: resolved devices = $resolved (count=${#sel_names[@]})"

echo "LLAMACPP_RESOLVED_DEVICES=$resolved"
echo "LLAMACPP_RESOLVED_COUNT=${#sel_names[@]}"
