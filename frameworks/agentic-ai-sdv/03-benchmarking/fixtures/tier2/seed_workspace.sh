#!/usr/bin/env bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# seed_workspace.sh — deterministically (re)build a throwaway per-run workspace
# for a file-based Tier 2 scenario (fixtures/tier2/<id>/).
#
# It wipes and recreates <workspace_dir>, then (optionally) copies the contents
# of <template_dir> into it. This mirrors reset_repo.sh for the code_repair
# scenario, but plain (no git) since these tasks only read/write files.
#
# Running it again wipes and recreates the workspace, so every benchmark run
# starts from the identical seeded state with no manual cleanup.
#
#   seed_workspace.sh <workspace_dir> [template_dir]
#
# Paths may be relative (resolved against the current working directory, which
# the harness sets to 03-benchmarking/).
set -euo pipefail

WORK="${1:?usage: seed_workspace.sh <workspace_dir> [template_dir]}"
TEMPLATE="${2:-}"

# Recreate the working directory from scratch.
rm -rf "$WORK"
mkdir -p "$WORK"

if [ -n "$TEMPLATE" ]; then
    [ -d "$TEMPLATE" ] || { echo "seed_workspace: template not found: $TEMPLATE" >&2; exit 1; }
    # Copy template contents (dotfiles included) but never a stray .git.
    cp -a "$TEMPLATE/." "$WORK/"
    rm -rf "$WORK/.git"
fi

echo "seed_workspace: rebuilt $WORK${TEMPLATE:+ from $TEMPLATE}"
