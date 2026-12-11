#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Run kvweave unit tests inside the vllm-kvweave Docker container.
#
# The test files are copied into the container before running since the
# full repo is not mounted there — only /kvweave_quant_src (read-only) is
# available, to build the kvweave_quant extension. kvweave_serde is sourced
# from the patched LMCache tree, not built by this repo's setup.py.
#
# Usage:
#   bash tests/run_unit_tests.sh              # accuracy tests only (default)
#   bash tests/run_unit_tests.sh --perf       # include performance benchmarks
#   bash tests/run_unit_tests.sh -k codec     # run only matching tests
#   bash tests/run_unit_tests.sh -v           # verbose output
#
# Environment variables forwarded into the container:
#   TEST_PAGED=0           L2/L3 tests: run the path before the paged kernels (default 1 = the pipeline path, see test_l3_serde_perf.py)
#   TEST_SVD_WEIGHTS=diag  svd ssm tests: the production diag weights (default none); use for perf
#   TEST_L1_FULL_SWEEP=1   L1 perf: the whole scaling x rh x precond cross product instead of the pipeline configs
#   TEST_KV_DTYPE=fp8_e4m3 perf tests: attention KV dtype fp16 (default) | bf16 | fp8_e4m3 | fp8_e5m2 (Mamba stages stay as they are);
#                          with a non-default value only the perf tests run -- the accuracy tests cover fp8 in their own parameters
set -euo pipefail

CONTAINER="${KVWEAVE_CONTAINER:-vllm-kvweave}"
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

# Test dir inside container (unique path avoids stale pycache).
CONTAINER_TEST_DIR="/tmp/kvweave_tests_$(date +%s)_$$"

# Check container is running
if ! docker inspect --format='{{.State.Running}}' "$CONTAINER" 2>/dev/null | grep -q true; then
    echo "ERROR: Container '$CONTAINER' is not running."
    echo "Start it first, e.g.:"
    echo "  integration/lmcache/vllm/vllm-start.sh      # normal serving container"
    echo "  DEBUG=1 integration/lmcache/vllm/vllm-start.sh # interactive debug shell"
    exit 1
fi

# Copy test files and pyproject.toml into container
echo "=== Syncing test files to container ==="
docker exec "$CONTAINER" mkdir -p "$CONTAINER_TEST_DIR/tests"
docker exec "$CONTAINER" pip install pytest
docker cp "${REPO_ROOT}/tests/." "${CONTAINER}:${CONTAINER_TEST_DIR}/tests/"
docker cp "${REPO_ROOT}/pyproject.toml" "${CONTAINER}:${CONTAINER_TEST_DIR}/pyproject.toml"

# Parse arguments
PYTEST_ARGS=()
PYTEST_BASE_ARGS=(tests/)
RUN_PERF=false

for arg in "$@"; do
    case "$arg" in
        --perf)
            RUN_PERF=true
            ;;
        *)
            PYTEST_ARGS+=("$arg")
            ;;
    esac
done

if [ "$RUN_PERF" = true ]; then
    # Override addopts so perf-marked tests are included.
    PYTEST_BASE_ARGS+=("-m" "")
fi

echo "=== Running kvweave unit tests in container '$CONTAINER' ==="
echo "TEST_PAGED=${TEST_PAGED:-1} TEST_SVD_WEIGHTS=${TEST_SVD_WEIGHTS:-none} TEST_L1_FULL_SWEEP=${TEST_L1_FULL_SWEEP:-0} TEST_KV_DTYPE=${TEST_KV_DTYPE:-fp16}"
echo "Command: cd ${CONTAINER_TEST_DIR} && python -m pytest ${PYTEST_BASE_ARGS[*]} ${PYTEST_ARGS[*]}"
echo ""

DOCKER_EXEC_ARGS=("$CONTAINER" bash -lc '
set -eo pipefail
if [ -f /opt/intel/oneapi/setvars.sh ]; then
    set +u
    source /opt/intel/oneapi/setvars.sh --force >/dev/null 2>&1
    set -u
fi
cd "$1"
shift
export KVWEAVE_PERF_RESULTS="/tmp/kvweave_perf_results_$(date +%s)_$$.json"
# optional: directory holding a freshly built kvweave package (e.g. KVWEAVE_TEST_PYTHONPATH=/tmp/kvw_override)
if [ -n "${KVWEAVE_TEST_PYTHONPATH:-}" ]; then export PYTHONPATH="${KVWEAVE_TEST_PYTHONPATH}:${PYTHONPATH:-}"; fi
python -m pytest "$@"
' _ "$CONTAINER_TEST_DIR" "${PYTEST_BASE_ARGS[@]}" "${PYTEST_ARGS[@]}")

EXEC_ENV=()
[ -n "${KVWEAVE_TEST_PYTHONPATH:-}" ] && EXEC_ENV+=(-e "KVWEAVE_TEST_PYTHONPATH=${KVWEAVE_TEST_PYTHONPATH}")
[ -n "${ZE_AFFINITY_MASK:-}" ] && EXEC_ENV+=(-e "ZE_AFFINITY_MASK=${ZE_AFFINITY_MASK}")
[ -n "${TEST_SVD_WEIGHTS:-}" ] && EXEC_ENV+=(-e "TEST_SVD_WEIGHTS=${TEST_SVD_WEIGHTS}")
[ -n "${TEST_PAGED:-}" ] && EXEC_ENV+=(-e "TEST_PAGED=${TEST_PAGED}")
[ -n "${TEST_L1_FULL_SWEEP:-}" ] && EXEC_ENV+=(-e "TEST_L1_FULL_SWEEP=${TEST_L1_FULL_SWEEP}")
[ -n "${TEST_KV_DTYPE:-}" ] && EXEC_ENV+=(-e "TEST_KV_DTYPE=${TEST_KV_DTYPE}")
docker exec "${EXEC_ENV[@]}" "${DOCKER_EXEC_ARGS[@]}"
