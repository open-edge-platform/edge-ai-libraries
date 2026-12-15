#!/usr/bin/env bash
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# shellcheck shell=bash

TEST_COUNT=0
TEST_FAILURES=0
TEST_FILTER_MATCHES=0
TEST_LOG="$(mktemp)"

filtered_live_needs_openclaw() {
  case "${HARNESS_TEST_FILTER:-}" in
    'LIVE-32 '* | 'LIVE-33 '* | 'LIVE-34 '* | 'LIVE-35 '* | 'LIVE-37 '* | 'LIVE-38 '* | 'LIVE-39 '* | 'LIVE-41 '* | 'System paths use read-only mounts (literal SEC-FR4)') return 0 ;;
    'LIVE-40 '*) [[ -z "${HARNESS_RESOURCE_TEST_PARENT:-}" ]] ;;
    *) return 1 ;;
  esac
}

run_case() {
  local name="$1" rc
  shift
  if [[ -n "${HARNESS_TEST_FILTER:-}" ]]; then
    [[ "$name" == "$HARNESS_TEST_FILTER" ]] || return 0
    TEST_FILTER_MATCHES=$((TEST_FILTER_MATCHES + 1))
  fi
  TEST_COUNT=$((TEST_COUNT + 1))
  # Do not use "if function": Bash would disable errexit inside the test function.
  set +e
  (set -euo pipefail; "$@") >"$TEST_LOG" 2>&1
  rc=$?
  set -e
  if [[ "$rc" == 0 ]]; then
    printf 'ok %s - %s\n' "$TEST_COUNT" "$name"
    if [[ -n "${HARNESS_TEST_FILTER:-}" ]]; then
      sed 's/^/# /' "$TEST_LOG"
    fi
  else
    TEST_FAILURES=$((TEST_FAILURES + 1))
    printf 'not ok %s - %s\n' "$TEST_COUNT" "$name"
    sed 's/^/# /' "$TEST_LOG"
  fi
}

finish_tests() {
  printf '1..%s\n' "$TEST_COUNT"
  if [[ -n "${HARNESS_TEST_FILTER:-}" && "$TEST_FILTER_MATCHES" == 0 ]]; then
    printf 'No test matched HARNESS_TEST_FILTER=%s\n' "$HARNESS_TEST_FILTER" >&2
    return 1
  fi
  [[ "$TEST_FAILURES" == 0 ]]
}

expect_failure() {
  local pattern="$1" output rc
  shift
  set +e
  output="$( (set -euo pipefail; "$@") 2>&1)"
  rc=$?
  set -e
  if [[ "$rc" == 0 ]] || ! grep -Eq -- "$pattern" <<<"$output"; then
    printf 'Expected nonzero exit matching %s; got exit %s:\n%s\n' "$pattern" "$rc" "$output" >&2
    return 1
  fi
}

# refute <command...> -- asserts that the command fails. A bare `! command`
# never triggers errexit, so written that way an assertion is a silent no-op.
refute() {
  if "$@"; then
    printf 'Expected failure, but the command succeeded: %s\n' "$*" >&2
    return 1
  fi
}
