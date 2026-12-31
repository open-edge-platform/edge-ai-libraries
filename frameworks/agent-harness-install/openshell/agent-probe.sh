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
# Onboarding and the sandbox policy both use this exact path.
[[ -x /usr/local/bin/node ]] || printf 'missing=/usr/local/bin/node\n'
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
version=""
if out="$(timeout 120 "$bin" --version 2>/dev/null </dev/null)"; then version="${out%%$'\n'*}"; fi
printf 'version=%s\n' "$version"
for glob in "$@"; do
  if compgen -G "$glob" >/dev/null; then printf 'glob_ok=%s\n' "$glob"; else printf 'glob_missing=%s\n' "$glob"; fi
done
# Prints the interpreter named by a script's shebang, without resolving symlinks.
shebang_interp() {
  local word
  local -a shebang
  [[ "$(head -c 2 "$1" 2>/dev/null)" == '#!' ]] || return 0
  read -r -a shebang <<<"$(head -n 1 "$1" | tr -d '\r\0' | cut -c3-)"
  if [[ "${shebang[0]:-}" == */env ]]; then
    for word in "${shebang[@]:1}"; do
      [[ "$word" == -* ]] || { command -v "$word" 2>/dev/null || true; return 0; }
    done
  else
    printf '%s' "${shebang[0]:-}"
  fi
}
# The sandbox policy is keyed by the binary that opens the connection, so report the interpreter
# the CLI really runs on: its shebang target (following 'exec /abs/path' shell wrappers), resolved through symlinks.
# With a second argument of 'raw', prints the unresolved interpreter, which keeps a venv's own site-packages.
runtime_of() {
  local target="$1" launcher interp raw_interp="" next
  for _ in 1 2 3 4; do
    launcher="$(readlink -f "$target" 2>/dev/null)" || return 0
    [[ -n "$launcher" ]] || return 0
    interp=""
    if [[ "$(head -c 2 "$launcher" 2>/dev/null)" == '#!' ]]; then
      interp="$(shebang_interp "$launcher")"
    elif [[ -x "$launcher" ]]; then
      interp="$launcher"
    fi
    raw_interp="$interp"
    interp="$(readlink -f "$interp" 2>/dev/null || true)"
    if [[ "$interp" == */sh || "$interp" == */bash || "$interp" == */dash ]]; then
      next="$(sed -nE 's#^[[:space:]]*exec[[:space:]]+(env[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*=[^[:space:]]*[[:space:]]+)*"?(/[^[:space:]"]*).*#\3#p' "$launcher" | head -n 1)"
      [[ -n "$next" && -x "$next" ]] || break
      target="$next"
      continue
    fi
    break
  done
  if [[ "${2:-}" == raw ]]; then printf '%s' "$raw_interp"; else printf '%s' "$interp"; fi
}
printf 'runtime=%s\n' "$(runtime_of "$bin")"
# OpenShell 0.1.5 breaks LangGraph API releases after 0.19 (IPv4-mapped loopback gRPC), so report it.
if [[ "$agent" == deepagents-code ]]; then
  # Ask the interpreter dcode runs on, so a leftover or unrelated install is not read.
  py="$(runtime_of "$bin" raw)"
  if [[ -n "$py" && -x "$py" ]]; then
    lg="$(timeout 60 "$py" -c 'import importlib.metadata as m; print(m.version("langgraph-api"))' 2>/dev/null </dev/null)" || lg=""
    [[ -z "$lg" ]] || printf 'langgraph_api=%s\n' "${lg%%$'\n'*}"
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
