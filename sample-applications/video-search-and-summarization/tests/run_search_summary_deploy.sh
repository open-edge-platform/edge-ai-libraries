#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Runs the full VSS dual-mode (summary + search) lifecycle via the app Makefile:
#   deploy-clean -> init-env -> build -> build-deps -> deploy-dual -> health-check
# then runs the API tests (tests/test_*.py; RUN_API_TESTS=no skips)
# and the Playwright UI tests (tests/ui; RUN_UI_TESTS=no skips).
#
# Secrets (POSTGRES_PASSWORD, MINIO_ROOT_PASSWORD, RABBITMQ_PASSWORD,
# HUGGINGFACE_TOKEN) must be exported in the environment before running.
# User names default to minioadmin / postgres / rabbitmq if not exported.
# Behind a proxy, export http(s)_proxy / HTTP(S)_PROXY before running.
#
# SKIP_VENV_SETUP=yes skips creating tests/.venv and installing requirements.
# Optional overrides (environment): TAG, REGISTRY, REGISTRY_URL, PROJECT_NAME,
# HEALTH_TIMEOUT (default 300), CONFIRM (default yes, skips clean-data prompt),
# REPORTS_ROOT (default tests/reports; each run writes report-<date>-<time>/vss_deploy.log
# and report-<date>-<time>/container-logs/).
# On a failed deployment step, `make logs` output is saved as
# report-<date>-<time>/container-logs/container_failure_<date>-<time>.tar.

set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${APP_DIR}"

# Each run writes to tests/reports/report-<YYYYMMDD>-<HHMMSS>/{vss_deploy.log,container-logs/}
REPORTS_ROOT="${REPORTS_ROOT:-${APP_DIR}/tests/reports}"
REPORT_DIR="${REPORTS_ROOT}/report-$(date +%Y%m%d-%H%M%S)"
CONTAINER_LOG_DIR="${REPORT_DIR}/container-logs"
mkdir -p "${CONTAINER_LOG_DIR}"
export VSS_REPORT_DIR="${REPORT_DIR}"
LOG_FILE="${REPORT_DIR}/vss_deploy.log"
exec > >(tee -a "${LOG_FILE}") 2>&1
echo "Logging to ${LOG_FILE}"

export MINIO_ROOT_USER="${MINIO_ROOT_USER:-minioadmin}"
export POSTGRES_USER="${POSTGRES_USER:-postgres}"
export RABBITMQ_USER="${RABBITMQ_USER:-rabbitmq}"
export CONFIRM="${CONFIRM:-yes}"
export HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-300}"
# Containers and the RTSP server need a routable host address, not localhost.
export HOST_IP="${HOST_IP:-$(hostname -I 2>/dev/null | awk '{print $1}')}"
# Set before deploy: compose.summary.yaml expands ${no_proxy} (no leading comma when unset).
# Python requests ignores CIDR entries in no_proxy, so list the target host explicitly.
export no_proxy="${no_proxy:+${no_proxy},}localhost,127.0.0.1,${HOST_IP}"
export NO_PROXY="${NO_PROXY:+${NO_PROXY},}localhost,127.0.0.1,${HOST_IP}"

# Order matters: clean first, create .env, build images, then deploy and verify.
STEPS=(
  deploy-clean
  init-env
  build
  build-deps
  deploy-dual
  health-check
)

collect_failure_logs() {
  local ts failure_log tar_file
  ts="$(date +%Y%m%d-%H%M%S)"
  failure_log="${CONTAINER_LOG_DIR}/container_failure.log"
  tar_file="${CONTAINER_LOG_DIR}/container_failure_${ts}.tar"
  echo ">>> Deployment step '$1' failed; collecting container logs (make logs)" >&2
  make logs > "${failure_log}" 2>&1 || true
  tar -cf "${tar_file}" -C "${CONTAINER_LOG_DIR}" container_failure.log && rm -f "${failure_log}"
  echo "Container failure logs saved to ${tar_file}" >&2
}

# Device/accelerator settings from .env must win over stale shell exports
# (scripts/vss.sh otherwise keeps an already-exported value), so a leftover
# GPU/NPU export cannot silently change a CPU-configured deployment.
ENV_FILE_PATH="${ENV_FILE:-${APP_DIR}/.env}"
DEVICE_VARS=(
  VLM_TARGET_DEVICE LLM_TARGET_DEVICE EMBEDDING_DEVICE DATAPREP_EMBEDDING_DEVICE
  DATAPREP_DETECTION_DEVICE MME_EMBEDDING_DEVICE EVAM_DEVICE ASR_DEVICE
  ENABLE_EMBEDDING_GPU ENABLE_VLLM_GPU
)

apply_env_file_device_overrides() {
  local var value
  [ -f "${ENV_FILE_PATH}" ] || return 0
  for var in "${DEVICE_VARS[@]}"; do
    value="$(sed -nE "s/^[[:space:]]*(export[[:space:]]+)?${var}[[:space:]]*=[[:space:]]*//p" "${ENV_FILE_PATH}" \
      | tail -n1 | sed -E 's/[[:space:]]+#.*$//; s/[[:space:]]+$//; s/^"(.*)"$/\1/; s/^'"'"'(.*)'"'"'$/\1/')"
    if [ -n "${value}" ]; then
      export "${var}=${value}"
    else
      unset "${var}"
    fi
  done
}

for step in "${STEPS[@]}"; do
  echo "=============================================================="
  echo ">>> make ${step}"
  echo "=============================================================="
  if ! make "${step}"; then
    collect_failure_logs "${step}"
    exit 1
  fi
  # .env is created by init-env, so apply the overrides once right after it.
  if [ "${step}" = "init-env" ]; then
    apply_env_file_device_overrides
  fi
done

echo "Deployment steps completed successfully."
TEST_RC=0

# API functional tests (tests/test_*.py) against the
# deployed stack. Skip with RUN_API_TESTS=no. API_TEST_ARGS adds pytest
# arguments (e.g. API_TEST_ARGS="-m 'summary or search'").
if [ "${RUN_API_TESTS:-yes}" = "yes" ]; then
  TESTS_DIR="${APP_DIR}/tests"
  VENV_DIR="${TESTS_DIR}/.venv"
  API_HOST="http://${HOST_IP:-localhost}:${APP_HOST_PORT:-12345}"


  echo "=============================================================="
  echo ">>> API tests against ${API_HOST}"
  echo "=============================================================="
  # SKIP_VENV_SETUP=yes: caller (e.g. CI) already created the venv and installed requirements.
  if [ "${SKIP_VENV_SETUP:-no}" != "yes" ]; then
    [ -d "${VENV_DIR}" ] || python3 -m venv "${VENV_DIR}"
    "${VENV_DIR}/bin/python" -m pip install --quiet -r "${TESTS_DIR}/requirements.txt"
  fi
  cd "${TESTS_DIR}"
  # shellcheck disable=SC2086
  eval "\"${VENV_DIR}/bin/python\" -m pytest -v --host \"${API_HOST}\" ${API_TEST_ARGS:-}" || TEST_RC=1
fi

# UI smoke tests (Playwright, tests/ui) for the summary and search UIs.
# Skip with RUN_UI_TESTS=no. UI_TEST_ARGS adds Playwright arguments
# (e.g. UI_TEST_ARGS="tests/smoke/video-search.spec.ts"). Runs even if the API
# stage failed; the script exits non-zero if either stage failed.
if [ "${RUN_UI_TESTS:-yes}" = "yes" ]; then
  UI_DIR="${APP_DIR}/tests/ui"
  UI_HOST="http://${HOST_IP:-localhost}:${APP_HOST_PORT:-12345}"

  echo "=============================================================="
  echo ">>> UI tests against ${UI_HOST}"
  echo "=============================================================="
  cd "${UI_DIR}"
  npm ci --no-audit --no-fund
  npx playwright install chromium
  # shellcheck disable=SC2086
  # Dual mode serves the search UI under /search/ (see config/nginx/dual_ui.conf).
  export VSS_SEARCH_PATH="${VSS_SEARCH_PATH:-/search/}"
  BASE_URL="${UI_HOST}" eval "npx playwright test --project=chromium ${UI_TEST_ARGS:-}" || TEST_RC=1
fi

if [ "${TEST_RC}" -ne 0 ]; then
  echo "Deployment succeeded but one or more API/UI test stages failed." >&2
  exit "${TEST_RC}"
fi

echo "All steps completed successfully."
