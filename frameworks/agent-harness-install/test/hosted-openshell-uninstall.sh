#!/usr/bin/env bash
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail

result=0
if ! node test/hosted-openshell-report.mjs cleanup "$HARNESS_ACCEPTANCE_STATE_DIRNAME"; then
  printf 'Acceptance sandbox cleanup failed.\n' >&2
  result=1
fi
if ! timeout 300 bash uninstall.sh --runtime openshell --yes; then
  printf 'Full runtime uninstall failed.\n' >&2
  result=1
fi
if command -v openshell >/dev/null; then
  printf 'OpenShell CLI remains installed.\n' >&2
  result=1
fi
if [[ -e "$HOME/.agent-harness-install" || -L "$HOME/.agent-harness-install" ]]; then
  printf 'Installer state remains present.\n' >&2
  result=1
fi
if containers="$(docker container ls -a --format '{{.Names}}')"; then
  if grep -Eq '^(agent-harness-install-(ir|ovms)|openshell-.*--)' <<<"$containers"; then
    printf 'Managed containers remain present.\n' >&2
    result=1
  else
    status=$?
    if ((status != 1)); then
      printf 'Could not check the container inventory.\n' >&2
      result=1
    fi
  fi
else
  printf 'Could not inspect containers after uninstall.\n' >&2
  result=1
fi
exit "$result"
