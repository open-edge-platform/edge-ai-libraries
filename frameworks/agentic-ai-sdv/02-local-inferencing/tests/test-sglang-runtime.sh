#!/bin/bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# Lifecycle/argument regressions; no container runtime, network, or GPU required.
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
REAL_PYTHON="$(command -v python3)"
export REAL_PYTHON
TEST_WORK="$DIR/tests/.sglang-runtime-test.$$"
[ ! -e "$TEST_WORK" ] || { echo "Test directory already exists: $TEST_WORK" >&2; exit 1; }
mkdir -p "$TEST_WORK"/{bin,scripts,state,cache,dri}
trap 'rm -rf "$TEST_WORK"' EXIT
export TEST_WORK
cp "$DIR"/{deploy-sglang.sh,stop-sglang.sh,deploy-sglang.conf} "$TEST_WORK/scripts/"
# Only replace the host-device existence preflight in the isolated script copy.
# The actual --device /dev/dri command argument is still asserted below.
sed 's|\[ -d /dev/dri \]|[ -d "$TEST_WORK/dri" ]|' \
  "$DIR/start-sglang.sh" > "$TEST_WORK/scripts/start-sglang.sh"
chmod +x "$TEST_WORK/scripts/"*.sh

cat > "$TEST_WORK/bin/runtime" <<'MOCK'
#!/bin/bash
set -euo pipefail
printf '%q ' "$@" >> "$TEST_WORK/runtime.log"
printf '\n' >> "$TEST_WORK/runtime.log"
case "$1" in
  --version) echo 'podman version 5.7.0' ;;
  image) [ "${MOCK_IMAGE_MISSING:-0}" != 1 ] ;;
  pull) [ "${MOCK_FAIL:-}" != image ] ;;
  load) [ "${MOCK_FAIL:-}" != load ] ;;
  info) echo true ;;
  container) [ -e "$TEST_WORK/state/${*: -1}" ] ;;
  inspect)
    [ -e "$TEST_WORK/state/${*: -1}" ] || exit 1
    echo "${MOCK_STATE:-running}"
    ;;
  stop) [ "${MOCK_FAIL:-}" != stop ] ;;
  rm)
    [ "${MOCK_FAIL:-}" != remove ] || exit 1
    rm -f "$TEST_WORK/state/${*: -1}"
    if [ -n "${MOCK_RELEASE_AFTER:-}" ]; then
      printf '%s\n' "$MOCK_RELEASE_AFTER" > "$TEST_WORK/port-busy-checks"
    fi
    ;;
  run)
    if [ "$2" = --rm ]; then
      [ "${MOCK_FAIL:-}" != download ] || exit 1
    else
      [ "${MOCK_FAIL:-}" != launch ] || exit 1
      while [ "$1" != --name ]; do shift; done
      touch "$TEST_WORK/state/$2"
      echo mock-container-id
    fi
    ;;
  logs) echo 'mock container logs' ;;
  *) echo "Unexpected runtime command: $*" >&2; exit 99 ;;
esac
MOCK
cat > "$TEST_WORK/bin/python3" <<'MOCK'
#!/bin/bash
if [ "${MOCK_REAL_PORT_PROBE:-0}" = 1 ]; then
  exec "$REAL_PYTHON" "$@"
fi
cat >/dev/null
echo port-check >> "$TEST_WORK/port.log"
if [ -e "$TEST_WORK/port-busy-checks" ]; then
  read -r remaining < "$TEST_WORK/port-busy-checks"
  if [ "$remaining" -gt 0 ]; then
    echo "$((remaining - 1))" > "$TEST_WORK/port-busy-checks"
    exit 1
  fi
fi
[ "${MOCK_PORT_BUSY:-0}" != 1 ]
MOCK
cat > "$TEST_WORK/bin/curl" <<'MOCK'
#!/bin/bash
printf '200'
MOCK
cat > "$TEST_WORK/bin/sleep" <<'MOCK'
#!/bin/bash
echo "$*" >> "$TEST_WORK/sleep.log"
exit 0
MOCK
cat > "$TEST_WORK/bin/kill" <<'MOCK'
#!/bin/bash
echo forbidden-kill >> "$TEST_WORK/forbidden.log"
exit 99
MOCK
cp "$TEST_WORK/bin/kill" "$TEST_WORK/bin/sudo"
chmod +x "$TEST_WORK/bin/"*
export PATH="$TEST_WORK/bin:$PATH"
export DOCKER_BIN="$TEST_WORK/bin/runtime"
export HF_MODEL_CACHE_ROOT="$TEST_WORK/cache"
export SGLANG_PODMAN_NETWORK=slirp4netns
export SGLANG_PORT_WAIT_SECS=0
export HF_TOKEN=not-a-real-test-secret
export DEPLOY_CONF="$TEST_WORK/models.conf"
export SGLANG_CONTAINER_NAME=sglang-a
cat > "$DEPLOY_CONF" <<'CONF'
model sglang-a HF_MODEL_ID=Qwen/Qwen3-0.6B SGLANG_PORT=8300
model sglang-b HF_MODEL_ID=Qwen/Qwen3-8B SGLANG_PORT=8301 SGLANG_MOE_RUNNER_BACKEND=triton
CONF
DEPLOY="$TEST_WORK/scripts/deploy-sglang.sh"
START="$TEST_WORK/scripts/start-sglang.sh"
STOP="$TEST_WORK/scripts/stop-sglang.sh"
passed=0

fail() { echo "FAIL: $*" >&2; cat "$TEST_WORK/output" >&2; exit 1; }
ok() { passed=$((passed + 1)); echo "ok $passed - $*"; }
run_ok() { "$@" > "$TEST_WORK/output" 2>&1 || fail "expected success: $*"; }
run_fail() { if "$@" > "$TEST_WORK/output" 2>&1; then fail "expected failure: $*"; fi; }
contains() { grep -Fq -- "$2" "$1" || fail "missing '$2' in $1"; }
absent() { if grep -Eq -- "$2" "$1"; then fail "unexpected '$2' in $1"; fi; }
reset_log() { : > "$TEST_WORK/runtime.log"; : > "$TEST_WORK/port.log"; }

touch "$TEST_WORK/state/sglang-a" "$TEST_WORK/state/foreign-service"
reset_log
run_ok "$DEPLOY"
contains "$TEST_WORK/output" 'show status + usage'
contains "$TEST_WORK/output" 'ready(200)'
run_ok "$DEPLOY" status
absent "$TEST_WORK/runtime.log" '(^| )(stop|rm|run|pull) '
ok 'safe default and status only inspect configured models'

reset_log
run_ok "$DEPLOY" pull sglang-a
contains "$TEST_WORK/runtime.log" 'run --rm --pull=never'
absent "$TEST_WORK/runtime.log" '^(stop|rm|container|inspect) |run -d|--device'
[ ! -s "$TEST_WORK/port.log" ] || fail 'pull-only checked host port'
[ -e "$TEST_WORK/state/sglang-a" ] || fail 'pull stopped active model'
absent "$TEST_WORK/output" 'not-a-real-test-secret'
ok 'pull-only downloads without stopping, GPU probing, or leaking token'

reset_log
touch "$TEST_WORK/state/sglang-b"
run_ok "$DEPLOY" up sglang-a
contains "$TEST_WORK/runtime.log" 'stop -t 30 sglang-b'
contains "$TEST_WORK/runtime.log" 'rm -f sglang-a'
contains "$TEST_WORK/runtime.log" 'run -d --name sglang-a'
absent "$TEST_WORK/runtime.log" '\-\-max-total-tokens'
absent "$TEST_WORK/runtime.log" '\-\-disable-radix-cache'
absent "$TEST_WORK/runtime.log" '\-\-cuda-graph-backend|\-\-cpu-offload-gb'
[ -e "$TEST_WORK/state/foreign-service" ] || fail 'foreign service was removed'
absent "$TEST_WORK/runtime.log" 'foreign-service|sudo|privileged|network host'
ok 'up replaces target and stops only other configured containers'

reset_log
run_ok "$DEPLOY" up sglang-b
contains "$TEST_WORK/runtime.log" '--moe-runner-backend triton'
ok 'configured Triton MoE backend is passed to SGLang'

reset_log
touch "$TEST_WORK/state/sglang-a"
run_ok "$DEPLOY" down
contains "$TEST_WORK/runtime.log" 'rm -f sglang-a'
[ ! -e "$TEST_WORK/state/sglang-a" ] || fail 'down did not remove target'
[ -e "$TEST_WORK/state/foreign-service" ] || fail 'down removed foreign service'
absent "$TEST_WORK/runtime.log" 'foreign-service|sudo'
ok 'down stays scoped to configured models'

reset_log
run_fail env MOCK_PORT_BUSY=1 "$START" --force
contains "$TEST_WORK/output" 'occupied by a listener'
absent "$TEST_WORK/runtime.log" 'run -d'
run_fail env MOCK_PORT_BUSY=1 "$STOP" --force
contains "$TEST_WORK/output" 'no listener was killed'
[ ! -e "$TEST_WORK/forbidden.log" ] || fail 'foreign listener cleanup attempted'
ok 'foreign port conflict fails without killing listeners'

reset_log
: > "$TEST_WORK/sleep.log"
touch "$TEST_WORK/state/sglang-a"
run_ok env MOCK_RELEASE_AFTER=2 SGLANG_PORT_WAIT_SECS=3 "$STOP"
[ "$(wc -l < "$TEST_WORK/sleep.log")" -eq 2 ] || fail 'stop did not await asynchronous release'
reset_log
: > "$TEST_WORK/sleep.log"
touch "$TEST_WORK/state/sglang-a"
run_ok env MOCK_RELEASE_AFTER=2 SGLANG_PORT_WAIT_SECS=3 "$START" --force
contains "$TEST_WORK/runtime.log" 'run -d --name sglang-a'
contains "$TEST_WORK/output" 'Waiting up to 3s'
reset_log
: > "$TEST_WORK/sleep.log"
touch "$TEST_WORK/state/sglang-a"
run_fail env MOCK_PORT_BUSY=1 SGLANG_PORT_WAIT_SECS=2 "$STOP"
[ "$(wc -l < "$TEST_WORK/sleep.log")" -eq 2 ] || fail 'persistent listener wait was not bounded'
[ ! -e "$TEST_WORK/forbidden.log" ] || fail 'listener kill was attempted'
reset_log
: > "$TEST_WORK/sleep.log"
touch "$TEST_WORK/state/sglang-a"
run_fail env MOCK_PORT_BUSY=1 SGLANG_PORT_WAIT_SECS=2 "$START" --force
[ "$(wc -l < "$TEST_WORK/sleep.log")" -eq 2 ] || fail 'replacement listener wait was not bounded'
absent "$TEST_WORK/runtime.log" 'run -d'
ok 'stop and forced replacement await asynchronous release and bound persistent conflicts'

run_ok "$REAL_PYTHON" - "$STOP" <<'PY'
import os
import socket
import subprocess
import sys

listener = socket.socket()
listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
listener.bind(("127.0.0.1", 0))
listener.listen()
port = listener.getsockname()[1]
env = dict(os.environ, SGLANG_PORT=str(port), SGLANG_CONTAINER_NAME="sglang-port-probe",
           SGLANG_PORT_WAIT_SECS="0", MOCK_REAL_PORT_PROBE="1")
busy = subprocess.run([sys.argv[1]], env=env, capture_output=True, text=True)
assert busy.returncode != 0, "live listener was incorrectly considered free"
client = socket.create_connection(("127.0.0.1", port))
accepted, _ = listener.accept()
accepted.shutdown(socket.SHUT_WR)
assert client.recv(1) == b""
client.close()
accepted.close()
listener.close()
released = subprocess.run([sys.argv[1]], env=env, capture_output=True, text=True)
assert released.returncode == 0, released.stdout + released.stderr
PY
ok 'real loopback probe rejects live listeners but accepts released TIME_WAIT ports'

for config in \
  'model bad! HF_MODEL_ID=Qwen/Test' \
  'model sglang-a WRONG=value HF_MODEL_ID=Qwen/Test' \
  'model sglang-a HF_MODEL_ID=Qwen/Test SGLANG_PORT=bad' \
  'model sglang-a HF_MODEL_ID=Qwen/Test
model sglang-a HF_MODEL_ID=Qwen/Other SGLANG_PORT=8301' \
  'model sglang-a HF_MODEL_ID=Qwen/Test SGLANG_PORT=8300
model sglang-b HF_MODEL_ID=Qwen/Other SGLANG_PORT=8300'; do
  printf '%s\n' "$config" > "$TEST_WORK/invalid.conf"
  reset_log
  run_fail env DEPLOY_CONF="$TEST_WORK/invalid.conf" "$DEPLOY" status
  [ ! -s "$TEST_WORK/runtime.log" ] || fail 'invalid config reached runtime'
done
run_fail "$DEPLOY" unknown
run_fail "$DEPLOY" up not-configured
run_fail env SGLANG_PORT=bad "$START" --pull-only
run_fail env SGLANG_MAX_TOTAL_TOKENS=bad "$START" --pull-only
run_fail env SGLANG_MAX_TOTAL_TOKENS=0 "$START" --pull-only
run_fail env SGLANG_DISABLE_RADIX_CACHE=2 "$START" --pull-only
contains "$TEST_WORK/output" 'SGLANG_DISABLE_RADIX_CACHE must be 0 or 1'
run_fail env SGLANG_DISABLE_CUDA_GRAPH=2 "$START" --pull-only
contains "$TEST_WORK/output" 'SGLANG_DISABLE_CUDA_GRAPH must be 0 or 1'
run_fail env SGLANG_MOE_RUNNER_BACKEND=invalid "$START" --pull-only
contains "$TEST_WORK/output" 'SGLANG_MOE_RUNNER_BACKEND must be auto or triton'
run_fail env SGLANG_CPU_OFFLOAD_GB=-1 "$START" --pull-only
run_fail env SGLANG_CPU_OFFLOAD_GB=invalid "$START" --pull-only
run_fail env SGLANG_PORT_WAIT_SECS=bad "$START" --pull-only
run_fail env SGLANG_PORT_WAIT_SECS=3601 "$STOP"
ok 'invalid dispatch, unknown model, malformed and duplicate config rejected'

reset_log
run_fail env MOCK_IMAGE_MISSING=1 MOCK_FAIL=image "$START" --pull-only
contains "$TEST_WORK/output" 'Could not pull'
run_fail env MOCK_FAIL=download "$START" --pull-only
run_fail env MOCK_FAIL=launch "$START"
touch "$TEST_WORK/state/sglang-a"
run_fail env MOCK_FAIL=remove "$STOP"
run_fail env MOCK_FAIL=remove "$DEPLOY" up sglang-b
run_fail env MOCK_STATE=exited "$START" --force
contains "$TEST_WORK/output" 'not running'
ok 'image, download, launch, removal, and early container death fail nonzero'

reset_log
run_ok env HF_MODEL_ID=Qwen/Qwen3-0.6B SGLANG_CONTAINER_NAME=sglang-custom-smoke \
  SGLANG_PORT=8399 SGLANG_CONTEXT_LENGTH=512 SGLANG_MEM_FRACTION_STATIC=0.60 \
  SGLANG_CHUNKED_PREFILL_SIZE=256 SGLANG_MAX_RUNNING_REQUESTS=1 \
  SGLANG_MAX_TOTAL_TOKENS=1024 \
  SGLANG_MOE_RUNNER_BACKEND=triton \
  SGLANG_DISABLE_RADIX_CACHE=1 \
  SGLANG_DISABLE_CUDA_GRAPH=1 SGLANG_CPU_OFFLOAD_GB=8 \
  SGLANG_TOOL_CALL_PARSER=qwen SGLANG_REASONING_PARSER=qwen3 "$START"
for argument in \
  'docker.io/intel/sglang-dev:latest' \
  '127.0.0.1:8399:30000' '--device xpu' '--attention-backend intel_xpu' \
  '--page-size 64' '--tp-size 1' '--context-length 512' \
  '--mem-fraction-static 0.60' '--chunked-prefill-size 256' \
  '--max-total-tokens 1024' \
  '--moe-runner-backend triton' \
  '--disable-radix-cache' \
  '--cuda-graph-backend-decode disabled' '--cuda-graph-backend-prefill disabled' \
  '--cpu-offload-gb 8' \
  '--max-running-requests 1' '--tool-call-parser qwen' '--reasoning-parser qwen3' \
  '--served-model-name Qwen3-0.6B' '--group-add keep-groups' \
  '--device /dev/dri' 'HF_HUB_OFFLINE=1' 'TRANSFORMERS_OFFLINE=1' \
  '-m sglang.launch_server'; do
  contains "$TEST_WORK/runtime.log" "$argument"
done
absent "$TEST_WORK/runtime.log" 'privileged|network host|ipc=host'
printf '%s\n' 'model sglang-cap HF_MODEL_ID=Qwen/Qwen3-0.6B SGLANG_MAX_TOTAL_TOKENS=1024 SGLANG_DISABLE_RADIX_CACHE=1 SGLANG_DISABLE_CUDA_GRAPH=1 SGLANG_CPU_OFFLOAD_GB=8' \
  > "$TEST_WORK/token-cap.conf"
run_ok env DEPLOY_CONF="$TEST_WORK/token-cap.conf" "$DEPLOY" pull sglang-cap
ok 'loopback publishing, pinned XPU flags, parser names, and small budget preserved'

reset_log
touch "$TEST_WORK/scripts/sglang-xpu.tar"
run_ok "$START" --pull-only
contains "$TEST_WORK/runtime.log" 'load -i'
absent "$TEST_WORK/runtime.log" '^pull '
ok 'offline tar image loading uses selected runtime without registry pull'

echo "Passed $passed SGLang mocked lifecycle regression groups."
