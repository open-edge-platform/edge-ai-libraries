#!/usr/bin/env bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# reset_repo.sh — rebuild a self-contained local git repo for the code_repair
# scenario, deterministically, with the seeded bug on the `main` branch.
#
# It copies a pristine template (plain source files, no .git) into a working
# directory, initialises a fresh git repo, and commits the buggy code on `main`.
# The agent under test is then expected to create its fix on a NEW branch.
#
# Running it again wipes and recreates the working repo, so every benchmark run
# starts from the identical failing state with no manual cleanup.
#
#   reset_repo.sh <template_dir> <work_repo_dir>
#
# Both paths may be relative (resolved against the current working directory,
# which the harness sets to 03-benchmarking/).
set -euo pipefail

TEMPLATE="${1:?usage: reset_repo.sh <template_dir> <work_repo_dir>}"
WORK="${2:?usage: reset_repo.sh <template_dir> <work_repo_dir>}"

[ -d "$TEMPLATE" ] || { echo "reset_repo: template not found: $TEMPLATE" >&2; exit 1; }

# Recreate the working directory from scratch.
rm -rf "$WORK"
mkdir -p "$WORK"
# Copy template contents (dotfiles included) but never a stray .git.
cp -a "$TEMPLATE/." "$WORK/"
rm -rf "$WORK/.git"

# Fresh repo with the seeded bug committed on `main`. Identity is provided via
# -c so this works even when the host has no global git config.
GIT=(git -c user.email=bench@local -c user.name="Bench Harness"
     -c commit.gpgsign=false)
if ! "${GIT[@]}" -C "$WORK" init -q -b main 2>/dev/null; then
    "${GIT[@]}" -C "$WORK" init -q
    "${GIT[@]}" -C "$WORK" checkout -q -b main
fi
"${GIT[@]}" -C "$WORK" add -A
"${GIT[@]}" -C "$WORK" commit -q -m "initial: seeded bug on main"

echo "reset_repo: rebuilt $WORK (branch main, buggy baseline)"
