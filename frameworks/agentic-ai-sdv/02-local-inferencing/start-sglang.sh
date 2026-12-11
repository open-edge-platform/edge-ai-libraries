#!/bin/bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# Serve a Hugging Face model with Intel's published SGLang XPU image.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
DOCKER_BIN="${DOCKER_BIN:-docker}"
IMAGE="${SGLANG_IMAGE:-docker.io/intel/sglang-dev:latest}"
CONTAINER_NAME="${SGLANG_CONTAINER_NAME:-sglang}"
HOST_PORT="${SGLANG_PORT:-8300}"
CONTAINER_PORT=30000
HF_MODEL_ID="${HF_MODEL_ID:-Qwen/Qwen3-0.6B}"
HF_MODEL_CACHE_ROOT="${HF_MODEL_CACHE_ROOT:-$HOME/models/huggingface}"
CONTEXT_LENGTH="${SGLANG_CONTEXT_LENGTH:-8192}"
TP_SIZE="${SGLANG_TP_SIZE:-1}"
MEM_FRACTION="${SGLANG_MEM_FRACTION_STATIC:-0.70}"
PAGE_SIZE="${SGLANG_PAGE_SIZE:-64}"
TOOL_PARSER="${SGLANG_TOOL_CALL_PARSER:-}"
REASONING_PARSER="${SGLANG_REASONING_PARSER:-}"
DTYPE="${SGLANG_DTYPE:-}"
CHUNKED_PREFILL_SIZE="${SGLANG_CHUNKED_PREFILL_SIZE:-2048}"
MAX_RUNNING_REQUESTS="${SGLANG_MAX_RUNNING_REQUESTS:-4}"
MAX_TOTAL_TOKENS="${SGLANG_MAX_TOTAL_TOKENS:-}"
MOE_RUNNER_BACKEND="${SGLANG_MOE_RUNNER_BACKEND:-}"
DISABLE_RADIX_CACHE="${SGLANG_DISABLE_RADIX_CACHE:-0}"
DISABLE_CUDA_GRAPH="${SGLANG_DISABLE_CUDA_GRAPH:-0}"
CPU_OFFLOAD_GB="${SGLANG_CPU_OFFLOAD_GB:-0}"
SHM_SIZE="${SGLANG_SHM_SIZE:-2g}"
PORT_WAIT_SECS="${SGLANG_PORT_WAIT_SECS:-25}"

usage() {
  cat <<EOF
Usage: ./start-sglang.sh [--force] [--pull-only]
  --force      replace only '$CONTAINER_NAME' in the current user's runtime
  --pull-only  ensure image and complete model cache; do not inspect GPU or serve

Key settings: HF_MODEL_ID, HF_MODEL_CACHE_ROOT, SGLANG_IMAGE, SGLANG_PORT,
SGLANG_CONTAINER_NAME, SGLANG_CONTEXT_LENGTH, SGLANG_TP_SIZE,
SGLANG_MEM_FRACTION_STATIC, SGLANG_PAGE_SIZE, SGLANG_TOOL_CALL_PARSER,
SGLANG_REASONING_PARSER, SGLANG_DTYPE, SGLANG_CHUNKED_PREFILL_SIZE,
SGLANG_MAX_RUNNING_REQUESTS, SGLANG_MAX_TOTAL_TOKENS, SGLANG_SHM_SIZE,
SGLANG_MOE_RUNNER_BACKEND (auto or triton),
SGLANG_DISABLE_RADIX_CACHE (0 or 1),
SGLANG_DISABLE_CUDA_GRAPH (0 or 1), SGLANG_CPU_OFFLOAD_GB (default 0),
SGLANG_PORT_WAIT_SECS (default 25), DOCKER_BIN.
EOF
}

FORCE=0
PULL_ONLY=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    -f|--force) FORCE=1 ;;
    --pull-only) PULL_ONLY=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
  shift
done

fail() { echo "ERROR: $*" >&2; exit 1; }

validate_uint() {
  local label="$1" value="$2" min="$3" max="$4"
  case "$value" in *[!0-9]*|"") fail "$label must be an integer in $min..$max (got '$value')" ;; esac
  [ "$value" -ge "$min" ] && [ "$value" -le "$max" ] ||
    fail "$label must be in $min..$max (got '$value')"
}

validate_bool() {
  case "$2" in
    0|1) ;;
    *) fail "$1 must be 0 or 1 (got '$2')" ;;
  esac
}

validate_uint SGLANG_PORT "$HOST_PORT" 1 65535
validate_uint SGLANG_CONTEXT_LENGTH "$CONTEXT_LENGTH" 1 1048576
validate_uint SGLANG_TP_SIZE "$TP_SIZE" 1 64
validate_uint SGLANG_PAGE_SIZE "$PAGE_SIZE" 32 128
case "$PAGE_SIZE" in 32|64|128) ;; *) fail "SGLANG_PAGE_SIZE must be 32, 64, or 128 for Intel XPU" ;; esac
validate_uint SGLANG_CHUNKED_PREFILL_SIZE "$CHUNKED_PREFILL_SIZE" 1 1048576
validate_uint SGLANG_MAX_RUNNING_REQUESTS "$MAX_RUNNING_REQUESTS" 1 4096
if [ -n "$MAX_TOTAL_TOKENS" ]; then
  validate_uint SGLANG_MAX_TOTAL_TOKENS "$MAX_TOTAL_TOKENS" 1 1048576
fi
validate_uint SGLANG_STOP_TIMEOUT "${SGLANG_STOP_TIMEOUT:-30}" 1 3600
validate_uint SGLANG_PORT_WAIT_SECS "$PORT_WAIT_SECS" 0 3600
validate_uint SGLANG_CPU_OFFLOAD_GB "$CPU_OFFLOAD_GB" 0 1048576
validate_bool SGLANG_DISABLE_RADIX_CACHE "$DISABLE_RADIX_CACHE"
validate_bool SGLANG_DISABLE_CUDA_GRAPH "$DISABLE_CUDA_GRAPH"
case "$MOE_RUNNER_BACKEND" in
  ""|auto|triton) ;;
  *) fail "SGLANG_MOE_RUNNER_BACKEND must be auto or triton (got '$MOE_RUNNER_BACKEND')" ;;
esac
[[ "$MEM_FRACTION" =~ ^(0?\.([0-9]+)|1(\.0+)?)$ ]] ||
  fail "SGLANG_MEM_FRACTION_STATIC must be >0 and <=1 (got '$MEM_FRACTION')"
awk -v v="$MEM_FRACTION" 'BEGIN { exit !(v > 0 && v <= 1) }' ||
  fail "SGLANG_MEM_FRACTION_STATIC must be >0 and <=1"
case "$CONTAINER_NAME" in
  ""|*[!A-Za-z0-9_.-]*) fail "invalid SGLANG_CONTAINER_NAME '$CONTAINER_NAME'" ;;
esac
case "$HF_MODEL_ID" in
  ""|*..*|/*|*/|*[!A-Za-z0-9._/-]*)
    fail "invalid HF_MODEL_ID '$HF_MODEL_ID' (expected org/model-style identifier)"
    ;;
esac
case "$HF_MODEL_ID" in */*) ;; *) fail "HF_MODEL_ID must include an owner and model name" ;; esac
case "$SHM_SIZE" in *[!A-Za-z0-9.]*|"") fail "invalid SGLANG_SHM_SIZE '$SHM_SIZE'" ;; esac

MODEL_NAME="${HF_MODEL_ID##*/}"
CACHE_KEY="models--${HF_MODEL_ID//\//--}-$(printf '%s' "$HF_MODEL_ID" | sha256sum | cut -c1-12)"
MODEL_CACHE_DIR="$HF_MODEL_CACHE_ROOT/sglang/$CACHE_KEY"
MODEL_IN_CONTAINER="/models/sglang/$CACHE_KEY"

ensure_image() {
  echo "==> Ensure SGLang image is available: $IMAGE"
  if [ -f "$DIR/sglang-xpu.tar" ]; then
    echo "    Loading local image tarball sglang-xpu.tar"
    "$DOCKER_BIN" load -i "$DIR/sglang-xpu.tar"
  elif ! "$DOCKER_BIN" image inspect "$IMAGE" >/dev/null 2>&1; then
    echo "    Image not local; pulling from registry..."
    if ! "$DOCKER_BIN" pull "$IMAGE"; then
      echo "ERROR: Could not pull '$IMAGE'." >&2
      echo "For offline use, place sglang-xpu.tar in $DIR or load it with '$DOCKER_BIN load -i <tarball>'." >&2
      exit 1
    fi
  fi
  "$DOCKER_BIN" image inspect "$IMAGE" >/dev/null 2>&1 ||
    fail "image '$IMAGE' is not available locally after load/pull"
}

resolve_network_opts() {
  DOCKER_NETWORK_OPTS=()
  local version
  version="$("$DOCKER_BIN" --version 2>&1 || true)"
  case "$version" in *[Pp]odman*) ;; *) return 0 ;; esac
  if [ -n "${SGLANG_PODMAN_NETWORK+x}" ]; then
    [ "$SGLANG_PODMAN_NETWORK" != host ] ||
      fail "SGLANG_PODMAN_NETWORK=host is not allowed; it bypasses loopback-only publishing"
    [ -n "$SGLANG_PODMAN_NETWORK" ] &&
      DOCKER_NETWORK_OPTS=(--network "$SGLANG_PODMAN_NETWORK")
    return 0
  fi
  if ! command -v pasta >/dev/null 2>&1 && command -v slirp4netns >/dev/null 2>&1; then
    DOCKER_NETWORK_OPTS=(--network slirp4netns)
    echo "    NOTE: pasta not found; using Podman --network slirp4netns."
  elif ! command -v pasta >/dev/null 2>&1; then
    fail "Podman needs pasta (passt) or slirp4netns for isolated container networking"
  fi
}

container_exists() {
  "$DOCKER_BIN" container inspect "$CONTAINER_NAME" >/dev/null 2>&1
}

remove_own_container() {
  if ! container_exists; then
    echo "    no '$CONTAINER_NAME' container in the current user's runtime"
    return 0
  fi
  echo "    stopping/removing only '$CONTAINER_NAME' in the current user's runtime"
  "$DOCKER_BIN" stop -t "${SGLANG_STOP_TIMEOUT:-30}" "$CONTAINER_NAME" >/dev/null 2>&1 || true
  "$DOCKER_BIN" rm -f "$CONTAINER_NAME" >/dev/null ||
    fail "could not remove configured container '$CONTAINER_NAME'"
  if container_exists; then
    fail "container '$CONTAINER_NAME' remains after removal"
  fi
  return 0
}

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

check_cache() {
  "$DOCKER_BIN" run --rm --pull=never \
    "${DOCKER_NETWORK_OPTS[@]}" \
    --user "$CACHE_RUN_USER" \
    -v "$HF_MODEL_CACHE_ROOT:/models:rw" \
    -e HF_TOKEN \
    -e "HUGGING_FACE_HUB_TOKEN=${HF_TOKEN:-}" \
    --entrypoint python \
    "$IMAGE" -c '
import json, os, pathlib, sys
repo_id, local_dir = sys.argv[1:3]
root = pathlib.Path(local_dir)
marker = root / ".sglang-model-id"
if marker.exists() and marker.read_text().strip() != repo_id:
    raise SystemExit(f"cache identity mismatch at {root}; refusing to reuse it")
def complete():
    if not (root / "config.json").is_file():
        return False
    indexes = list(root.glob("*.safetensors.index.json")) + list(root.glob("pytorch_model.bin.index.json"))
    if indexes:
        for index in indexes:
            data = json.loads(index.read_text())
            for shard in set(data.get("weight_map", {}).values()):
                if not (root / shard).is_file():
                    return False
    return any(root.glob("*.safetensors")) or any(root.glob("pytorch_model*.bin"))
if complete():
    print("SGLang model cache is complete.")
else:
    from huggingface_hub import snapshot_download
    snapshot_download(repo_id=repo_id, local_dir=str(root), token=os.environ.get("HF_TOKEN") or None)
    if not complete():
        raise SystemExit("snapshot_download returned but config/weight files or indexed shards are incomplete")
    marker.write_text(repo_id + "\n")
    print("SGLang model snapshot downloaded and verified.")
' "$HF_MODEL_ID" "$MODEL_IN_CONTAINER"
}

echo "==> Hugging Face model cache: $MODEL_CACHE_DIR"
echo "    Repository: $HF_MODEL_ID"
mkdir -p "$HF_MODEL_CACHE_ROOT/sglang"
[ -w "$HF_MODEL_CACHE_ROOT/sglang" ] ||
  fail "model cache root is not writable: $HF_MODEL_CACHE_ROOT/sglang"
[ ! -e "$MODEL_CACHE_DIR" ] || [ -w "$MODEL_CACHE_DIR" ] ||
  fail "model cache is not writable: $MODEL_CACHE_DIR"

ensure_image
resolve_network_opts
command -v python3 >/dev/null 2>&1 || fail "python3 is required to safely check host port $HOST_PORT"
if "$DOCKER_BIN" info --format '{{.Host.Security.Rootless}}' 2>/dev/null | grep -qi true; then
  ROOTLESS_RUNTIME=1
  CACHE_RUN_USER="0:0"
else
  ROOTLESS_RUNTIME=0
  CACHE_RUN_USER="$(id -u):$(id -g)"
fi
if [ ! -d "$MODEL_CACHE_DIR" ] || [ -z "$(ls -A "$MODEL_CACHE_DIR" 2>/dev/null)" ]; then
  echo "==> Downloading model snapshot with huggingface_hub (HF_TOKEN is passed privately)."
else
  echo "==> Verifying cached model snapshot."
fi
check_cache

if [ "$PULL_ONLY" = 1 ]; then
  echo "==> Pull-only complete; model cached at $MODEL_CACHE_DIR (not serving)."
  exit 0
fi

[ -d /dev/dri ] || fail "/dev/dri is missing; SGLang XPU requires an Intel GPU device"
REMOVED_OWN_CONTAINER=0
if container_exists; then
  if [ "$FORCE" = 1 ]; then
    remove_own_container
    REMOVED_OWN_CONTAINER=1
  else
    fail "container '$CONTAINER_NAME' already exists; use --force to replace only this configured container"
  fi
fi
if [ "$REMOVED_OWN_CONTAINER" = 1 ]; then
  waited=0
  echo "==> Waiting up to ${PORT_WAIT_SECS}s for the removed container's port $HOST_PORT to be released."
  while ! port_available && [ "$waited" -lt "$PORT_WAIT_SECS" ]; do
    sleep 1
    waited=$((waited + 1))
  done
fi
if ! port_available; then
  fail "host port $HOST_PORT is occupied by a listener outside the configured SGLang container; it will not be stopped"
fi

if [ "$ROOTLESS_RUNTIME" = 1 ]; then
  RUN_USER="0:0"
  GROUP_OPTS=(--group-add keep-groups)
else
  RUN_USER="$(id -u):$(id -g)"
  GROUP_OPTS=()
  declare -A seen_groups=()
  for device in /dev/dri/renderD* /dev/dri/card*; do
    [ -e "$device" ] || continue
    gid="$(stat -c '%g' "$device")"
    [ -n "${seen_groups[$gid]:-}" ] && continue
    GROUP_OPTS+=(--group-add "$gid")
    seen_groups[$gid]=1
  done
fi

SERVER_ARGS=(
  --model-path "$MODEL_IN_CONTAINER"
  --served-model-name "$MODEL_NAME"
  --device xpu
  --attention-backend intel_xpu
  --host 0.0.0.0
  --port "$CONTAINER_PORT"
  --tp-size "$TP_SIZE"
  --context-length "$CONTEXT_LENGTH"
  --mem-fraction-static "$MEM_FRACTION"
  --page-size "$PAGE_SIZE"
  --chunked-prefill-size "$CHUNKED_PREFILL_SIZE"
  --max-running-requests "$MAX_RUNNING_REQUESTS"
)
[ -n "$TOOL_PARSER" ] && SERVER_ARGS+=(--tool-call-parser "$TOOL_PARSER")
[ -n "$REASONING_PARSER" ] && SERVER_ARGS+=(--reasoning-parser "$REASONING_PARSER")
[ -n "$MOE_RUNNER_BACKEND" ] && SERVER_ARGS+=(--moe-runner-backend "$MOE_RUNNER_BACKEND")
[ -n "$DTYPE" ] && SERVER_ARGS+=(--dtype "$DTYPE")
[ -n "$MAX_TOTAL_TOKENS" ] && SERVER_ARGS+=(--max-total-tokens "$MAX_TOTAL_TOKENS")
[ "$DISABLE_RADIX_CACHE" = 1 ] && SERVER_ARGS+=(--disable-radix-cache)
[ "$DISABLE_CUDA_GRAPH" = 1 ] &&
  SERVER_ARGS+=(--cuda-graph-backend-decode disabled --cuda-graph-backend-prefill disabled)
[ "$CPU_OFFLOAD_GB" -gt 0 ] && SERVER_ARGS+=(--cpu-offload-gb "$CPU_OFFLOAD_GB")

echo "==> Starting $CONTAINER_NAME ($IMAGE)"
echo "    Model: $HF_MODEL_ID (served as $MODEL_NAME)"
echo "    XPU: tp=$TP_SIZE context=$CONTEXT_LENGTH mem-fraction=$MEM_FRACTION page-size=$PAGE_SIZE"
set -x
"$DOCKER_BIN" run -d --name "$CONTAINER_NAME" --restart unless-stopped \
  --pull=never \
  "${DOCKER_NETWORK_OPTS[@]}" \
  --user "$RUN_USER" \
  "${GROUP_OPTS[@]}" \
  --device /dev/dri \
  --shm-size "$SHM_SIZE" \
  -p "127.0.0.1:${HOST_PORT}:${CONTAINER_PORT}" \
  -v "$HF_MODEL_CACHE_ROOT:/models:ro" \
  -e HF_HUB_OFFLINE=1 \
  -e TRANSFORMERS_OFFLINE=1 \
  --entrypoint python \
  "$IMAGE" \
  -m sglang.launch_server \
  "${SERVER_ARGS[@]}"
set +x

sleep 5
state="$("$DOCKER_BIN" inspect -f '{{.State.Status}}' "$CONTAINER_NAME" 2>/dev/null || echo unknown)"
if [ "$state" != running ] && [ "$state" != created ]; then
  echo "ERROR: '$CONTAINER_NAME' is not running (state: $state). Last logs:" >&2
  "$DOCKER_BIN" logs --tail 40 "$CONTAINER_NAME" 2>&1 | sed 's/^/    /' || true
  exit 1
fi
echo
echo "Done. $CONTAINER_NAME is starting; OpenAI-compatible API will be at http://127.0.0.1:$HOST_PORT."
echo "Logs:  $DOCKER_BIN logs -f $CONTAINER_NAME"
echo "Ready: ./deploy-sglang.sh status"
echo "Chat:  no_proxy=127.0.0.1 curl -s http://127.0.0.1:${HOST_PORT}/v1/chat/completions -H 'Content-Type: application/json' -d '{\"model\":\"${MODEL_NAME}\",\"messages\":[{\"role\":\"user\",\"content\":\"Hello\"}],\"max_tokens\":64}'"
