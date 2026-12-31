#!/usr/bin/env bash
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# Prints key=value facts about the agent inside a sandbox image. Fed to `bash -s` by
# agent-preflight.mjs in a throwaway container with no network; the host judges the output.
# Usage: bash -s -- <agent> <model> <endpoint> <glob>...
agent="${1:-}" model="${2:-}" endpoint="${3:-}"
shift 3 || true
export PATH="/home/node/.local/bin:$PATH" DEEPAGENTS_CODE_NO_UPDATE_CHECK=1
printf 'user=%s\n' "$(id -un)"
for f in /usr/local/bin/harness-agent-start /opt/harness/model-config.mjs /opt/harness/observability-config.mjs; do
  [[ -f "$f" ]] || printf 'missing=%s\n' "$f"
done
command -v node >/dev/null 2>&1 || printf 'missing=node\n'
case "$agent" in
  hermes) cli=hermes ;;
  openclaw) cli=openclaw ;;
  deepagents-code) cli=dcode ;;
  *) printf 'missing=agent\n'; exit 0 ;;
esac
bin="/home/node/.local/bin/$cli"
if [[ ! -x "$bin" ]]; then
  printf 'missing=%s\n' "$bin"
  exit 0
fi
# stdout only: an offline Hermes prints an update-check warning on stderr first.
version="$(timeout 120 "$bin" --version 2>/dev/null | head -n 1)" || true
printf 'version=%s\n' "$version"
for glob in "$@"; do
  if compgen -G "$glob" >/dev/null; then printf 'glob_ok=%s\n' "$glob"; else printf 'glob_missing=%s\n' "$glob"; fi
done
# The sandbox policy is keyed by the binary that opens the connection, so report the interpreter
# the CLI really runs on: its shebang target (following 'exec /abs/path' shell wrappers), resolved through symlinks.
runtime_of() {
  local target="$1" launcher interp word next
  local -a shebang
  for _ in 1 2 3 4; do
    launcher="$(readlink -f "$target" 2>/dev/null)" || return 0
    [[ -n "$launcher" ]] || return 0
    interp=""
    if [[ "$(head -c 2 "$launcher" 2>/dev/null)" == '#!' ]]; then
      read -r -a shebang <<<"$(head -n 1 "$launcher" | tr -d '\r\0' | cut -c3-)"
      if [[ "${shebang[0]:-}" == */env ]]; then
        for word in "${shebang[@]:1}"; do
          [[ "$word" == -* ]] || { interp="$(command -v "$word" 2>/dev/null || true)"; break; }
        done
      else
        interp="${shebang[0]:-}"
      fi
    elif [[ -x "$launcher" ]]; then
      interp="$launcher"
    fi
    interp="$(readlink -f "$interp" 2>/dev/null || true)"
    if [[ "$interp" == */sh || "$interp" == */bash || "$interp" == */dash ]]; then
      next="$(sed -nE 's#^[[:space:]]*exec[[:space:]]+(env[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*=[^[:space:]]*[[:space:]]+)*"?(/[^[:space:]"]*).*#\3#p' "$launcher" | head -n 1)"
      [[ -n "$next" && -x "$next" ]] || break
      target="$next"
      continue
    fi
    break
  done
  printf '%s' "$interp"
}
printf 'runtime=%s\n' "$(runtime_of "$bin")"
# OpenShell 0.1.5 breaks LangGraph API releases after 0.19 (IPv4-mapped loopback gRPC), so report it.
if [[ "$agent" == deepagents-code ]]; then
  dist=""
  for d in /home/node/.local/share/uv/tools/deepagents-code/lib/python*/site-packages/langgraph_api-*.dist-info; do
    [[ -d "$d" ]] && { dist="$d"; break; }
  done
  # Other install methods (pipx, pip --user) put the package elsewhere.
  [[ -n "$dist" ]] || dist="$(find /home/node /usr/local/lib /usr/lib -maxdepth 10 -type d -name 'langgraph_api-*.dist-info' -print -quit 2>/dev/null)"
  if [[ -n "$dist" ]]; then
    dist="${dist##*/langgraph_api-}"
    printf 'langgraph_api=%s\n' "${dist%.dist-info}"
  fi
fi
# Run the same staging step agent-start.sh runs, against a scratch copy of the config.
if [[ "$agent" == hermes ]]; then
  scratch="$(mktemp -d)"
  mkdir "$scratch/stage"
  [[ ! -f /home/node/.hermes/config.yaml ]] || cp /home/node/.hermes/config.yaml "$scratch/config.yaml"
  if HOME="$scratch" HERMES_HOME=/home/node/.hermes HARNESS_HERMES_CONFIG_FILE="$scratch/config.yaml" \
      HARNESS_MODEL_CONFIG_STAGE_DIR="$scratch/stage" \
      timeout 120 node /opt/harness/model-config.mjs hermes "$model" "$endpoint" stage >"$scratch/out" 2>&1 &&
      grep -Fq -- "$endpoint" "$scratch/config.yaml"; then
    printf 'config_dry_run=ok\n'
    printf 'config_schema=%s\n' "$(sed -n 's/^_config_version:[[:space:]]*\([0-9][0-9]*\).*/\1/p' "$scratch/config.yaml" | head -n 1)"
  else
    printf 'config_dry_run=failed\n'
    printf 'detail=%s\n' "$(tail -n 3 "$scratch/out" 2>/dev/null | tr '\n' ' ' | head -c 300)"
  fi
  rm -rf "$scratch"
fi
