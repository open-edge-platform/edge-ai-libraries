#!/usr/bin/env bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

#
# hermes-hybrid-setup.sh — install vanilla Hermes (if missing) and point its
# primary model at a local OpenAI-compatible endpoint (your vLLM server).
#
# History: this script used to overlay a hybrid-routing fork onto the Hermes
# install and write a `routing:` block. That is no longer needed — current
# Hermes releases natively support a custom model endpoint via the top-level
# `model:` block (provider/base_url/api_mode), so we just configure that with
# `hermes config set`. No fork, no overlay, no hand-edited YAML.
#
# What it does:
#   1. Ensure a `hermes` CLI is installed at the release pinned in
#      hermes-pinned.version (re-syncs if the checkout drifts). The upstream
#      installer is fetched from that same pinned ref, not from `main`, so the
#      installer always matches the tree it is installing.
#   2. If --model is given, point the default model at your local endpoint:
#        hermes config set model.default   <model>
#        hermes config set model.provider  <provider>   (default: custom)
#        hermes config set model.base_url  <base-url>
#        hermes config set model.api_mode  chat_completions
#        hermes config set model.api_key   <key>        (default: EMPTY; vLLM ignores it)
#        hermes config set model.context_length/max_tokens (optional)
#   3. Verify the values with `hermes config get`.
#
# Local model serving is OUT OF SCOPE (bring your own vLLM/Ollama/etc.).
# Linux/macOS + bash only (Git Bash/WSL on Windows).
#
# Usage:
#   ./hermes-hybrid-setup.sh --model NAME --base-url http://localhost:8000/v1
#   ./hermes-hybrid-setup.sh --run-installer        # install vanilla Hermes first
#   ./hermes-hybrid-setup.sh --model NAME --base-url URL --provider custom
#   ./hermes-hybrid-setup.sh --dry-run              # show actions, change nothing
#   ./hermes-hybrid-setup.sh --installer-url URL    # use a different install.sh
#   ./hermes-hybrid-setup.sh --help
#
# Safe to run more than once (idempotent): `hermes config set` is a no-op when
# the value is already what you asked for.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PIN_FILE="$SCRIPT_DIR/hermes-pinned.version"

# ---------------------------------------------------------------------------
# Defaults (override via flags)
# ---------------------------------------------------------------------------
CONFIG_FILE="${HERMES_CONFIG:-$HOME/.hermes/config.yaml}"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"

MODEL=""
PROVIDER="custom"                       # a custom OpenAI-compatible endpoint
BASE_URL=""
API_KEY="EMPTY"                         # local vLLM doesn't validate this
API_MODE="chat_completions"
CONTEXT_LENGTH="65536"                  # Hermes needs a 64K-token minimum
MAX_TOKENS="8192"

# Release pin (from hermes-pinned.version unless overridden).
HERMES_PIN_TAG=""
# Optional: pin to a specific upstream commit instead of HERMES_PIN_TAG.
HERMES_COMMIT=""
DRY_RUN=0
RUN_INSTALLER=0

# Upstream installer.
#
# The CDN URL always serves the installer from upstream `main`, and the
# installer is only guaranteed to work against the tree it shipped with. After
# v2026.8.31 upstream moved dependency installation into a `pm/` package that
# exists on `main` but in none of the tagged releases, so the latest installer
# run against a pinned checkout dies with:
#   awk: cannot open ".../hermes-agent/pm/lock.json" (No such file or directory)
#   No module named 'pm'  →  pm install failed
#
# So when a pin is in force we fetch the installer from the repo *at that ref*
# (scripts/install.sh, which is what the CDN mirrors) — installer and checkout
# then always match. The CDN is used only when nothing is pinned.
HERMES_REPO_RAW="https://raw.githubusercontent.com/NousResearch/hermes-agent"
INSTALLER_URL_LATEST="https://hermes-agent.nousresearch.com/install.sh"
INSTALLER_URL="${HERMES_INSTALLER_URL:-}"   # set = override the derived URL

# ---------------------------------------------------------------------------
# Pretty logging
# ---------------------------------------------------------------------------
if [ -t 1 ]; then
  C_OK=$'\033[32m'; C_WARN=$'\033[33m'; C_ERR=$'\033[31m'; C_DIM=$'\033[2m'; C_RST=$'\033[0m'
else
  C_OK=""; C_WARN=""; C_ERR=""; C_DIM=""; C_RST=""
fi
log()  { printf '%s\n' "$*"; }
ok()   { printf '%s✓ %s%s\n' "$C_OK" "$*" "$C_RST"; }
warn() { printf '%s⚠ %s%s\n' "$C_WARN" "$*" "$C_RST" >&2; }
err()  { printf '%s✗ %s%s\n' "$C_ERR" "$*" "$C_RST" >&2; }
step() { printf '\n%s── %s%s\n' "$C_DIM" "$*" "$C_RST"; }

# run a command, honoring --dry-run
run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '%s[dry-run] %s%s\n' "$C_DIM" "$*" "$C_RST"
  else
    "$@"
  fi
}

# ---------------------------------------------------------------------------
# Arg parsing
# ---------------------------------------------------------------------------
usage() { grep '^#' "$0" | sed 's/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
  case "$1" in
    --config)        CONFIG_FILE="${2:?}"; shift 2 ;;
    --model)         MODEL="${2:?}"; shift 2 ;;
    --provider)      PROVIDER="${2:?}"; shift 2 ;;
    --base-url)      BASE_URL="${2:?}"; shift 2 ;;
    --api-key)       API_KEY="${2:?}"; shift 2 ;;
    --api-mode)      API_MODE="${2:?}"; shift 2 ;;
    --context-length) CONTEXT_LENGTH="${2:?}"; shift 2 ;;
    --max-tokens)    MAX_TOKENS="${2:?}"; shift 2 ;;
    --run-installer) RUN_INSTALLER=1; shift ;;
    --hermes-tag)    HERMES_PIN_TAG="${2:?}"; shift 2 ;;
    --hermes-commit) HERMES_COMMIT="${2:?}"; shift 2 ;;
    --installer-url) INSTALLER_URL="${2:?}"; shift 2 ;;
    --dry-run)       DRY_RUN=1; shift ;;
    -h|--help)       usage; exit 0 ;;
    *) err "Unknown option: $1"; echo "Try --help." >&2; exit 2 ;;
  esac
done

if [ -z "$HERMES_PIN_TAG" ] && [ -f "$PIN_FILE" ]; then
  # shellcheck source=hermes-pinned.version
  . "$PIN_FILE"
fi

# Resolve the installer to use: the one that shipped with the pinned ref, so it
# never assumes repo layout the pinned tree lacks. Latest only when unpinned.
if [ -z "$INSTALLER_URL" ]; then
  if [ -n "$HERMES_COMMIT" ]; then
    INSTALLER_URL="$HERMES_REPO_RAW/$HERMES_COMMIT/scripts/install.sh"
  elif [ -n "$HERMES_PIN_TAG" ]; then
    INSTALLER_URL="$HERMES_REPO_RAW/$HERMES_PIN_TAG/scripts/install.sh"
  else
    INSTALLER_URL="$INSTALLER_URL_LATEST"
  fi
fi

hermes_install_dir() {
  printf '%s/hermes-agent' "$HERMES_HOME"
}

# Return 0 if the git checkout matches the pin (tag or --hermes-commit).
hermes_checkout_matches_pin() {
  local dir want have tag=""   # tag="" so `set -u` tolerates the commit path
  dir="$(hermes_install_dir)"
  if [ -n "$HERMES_COMMIT" ]; then
    want="$HERMES_COMMIT"
  elif [ -n "$HERMES_PIN_TAG" ]; then
    tag="$HERMES_PIN_TAG"
  else
    return 0
  fi
  [ -d "$dir/.git" ] || return 1
  if [ -n "$tag" ]; then
    if [ "$DRY_RUN" -eq 0 ]; then
      git -C "$dir" fetch origin "refs/tags/${tag}:refs/tags/${tag}" 2>/dev/null \
        || git -C "$dir" fetch --tags origin 2>/dev/null \
        || true
    fi
    want="$(git -C "$dir" rev-parse "${tag}^{commit}" 2>/dev/null)" || return 1
  fi
  have="$(git -C "$dir" rev-parse HEAD 2>/dev/null)" || return 1
  [ "$want" = "$have" ]
}

hermes_needs_install_sync() {
  if ! command -v hermes >/dev/null 2>&1; then
    return 0
  fi
  if [ -z "$HERMES_PIN_TAG" ] && [ -z "$HERMES_COMMIT" ]; then
    return 1
  fi
  if hermes_checkout_matches_pin; then
    return 1
  fi
  return 0
}

# Args the installer needs to check out the pinned ref.
hermes_installer_args() {
  if [ -n "$HERMES_COMMIT" ]; then
    printf '%s\n' --commit "$HERMES_COMMIT" --force-commit
  elif [ -n "$HERMES_PIN_TAG" ]; then
    printf '%s\n' --branch "$HERMES_PIN_TAG"
  fi
}

run_hermes_upstream_installer() {
  local -a inst_args=(--non-interactive --skip-setup)
  local extra
  while IFS= read -r extra; do inst_args+=("$extra"); done < <(hermes_installer_args)
  command -v curl >/dev/null 2>&1 || { err "curl not found — needed to run the installer."; exit 1; }
  if [ "$DRY_RUN" -eq 1 ]; then
    log "${C_DIM}[dry-run] curl -fsSL $INSTALLER_URL | bash -s -- ${inst_args[*]}${C_RST}"
    return 0
  fi
  # Download first rather than piping: raw.githubusercontent.com answers 429
  # under load, and a truncated pipe into bash fails in confusing ways.
  local tmp
  tmp="$(mktemp "${TMPDIR:-/tmp}/hermes-install.XXXXXX.sh")"
  # shellcheck disable=SC2064  # expand $tmp now, not at trap time
  trap "rm -f '$tmp'" RETURN
  if ! curl -fsSL --retry 3 --retry-delay 3 -o "$tmp" "$INSTALLER_URL" || [ ! -s "$tmp" ]; then
    rm -f "$tmp"   # the RETURN trap does not fire on exit
    err "Could not download the Hermes installer from:"
    err "    $INSTALLER_URL"
    if [ -n "$HERMES_PIN_TAG" ] || [ -n "$HERMES_COMMIT" ]; then
      err "Check that the pinned ref exists upstream, or override with --installer-url."
    fi
    exit 1
  fi
  bash "$tmp" "${inst_args[@]}"
  hash -r 2>/dev/null || true
}

# ---------------------------------------------------------------------------
# 0. Preconditions
# ---------------------------------------------------------------------------
step "Checking prerequisites"
case "$(uname -s 2>/dev/null || echo unknown)" in
  Linux|Darwin) : ;;
  *) warn "This script targets Linux/macOS bash. On Windows use Git Bash/WSL or the doc's manual steps." ;;
esac

# ---------------------------------------------------------------------------
# 1. Ensure a Hermes CLI is installed at the pinned release
# ---------------------------------------------------------------------------
if hermes_needs_install_sync; then
  do_install="$RUN_INSTALLER"
  if ! command -v hermes >/dev/null 2>&1; then
    warn "No \`hermes\` command on PATH."
    if [ "$do_install" -eq 0 ] && [ "$DRY_RUN" -eq 0 ] && [ -t 0 ]; then
      printf '%sInstall vanilla Hermes now? [y/N] %s' "$C_WARN" "$C_RST" >&2
      read -r reply </dev/tty || reply=""
      case "$reply" in [Yy]*) do_install=1 ;; esac
    fi
    if [ "$do_install" -eq 0 ]; then
      err "Install vanilla Hermes first, then re-run this script (or pass --run-installer):"
      manual_args="$(hermes_installer_args | tr '\n' ' ')"
      if [ -n "$manual_args" ]; then
        err "    curl -fsSL $INSTALLER_URL | bash -s -- ${manual_args% }"
      else
        err "    curl -fsSL $INSTALLER_URL | bash"
      fi
      exit 1
    fi
  else
    if [ -n "$HERMES_PIN_TAG" ]; then
      warn "Hermes checkout does not match pinned release ${HERMES_PIN_TAG} — re-syncing."
    elif [ -n "$HERMES_COMMIT" ]; then
      warn "Hermes checkout does not match pinned commit ${HERMES_COMMIT} — re-syncing."
    fi
    do_install=1
  fi
  if [ "$do_install" -eq 1 ]; then
    if [ -n "$HERMES_PIN_TAG" ]; then
      step "Running official Hermes installer (release ${HERMES_PIN_TAG})"
    elif [ -n "$HERMES_COMMIT" ]; then
      step "Running official Hermes installer (commit ${HERMES_COMMIT})"
    else
      step "Running the official Hermes installer"
    fi
    run_hermes_upstream_installer
    if [ "$DRY_RUN" -eq 0 ] && ! command -v hermes >/dev/null 2>&1; then
      err "Installer finished but \`hermes\` is still not on PATH. Aborting."
      exit 1
    fi
    if [ "$DRY_RUN" -eq 0 ] && { [ -n "$HERMES_PIN_TAG" ] || [ -n "$HERMES_COMMIT" ]; }; then
      if ! hermes_checkout_matches_pin; then
        err "Hermes install at $(hermes_install_dir) still does not match the pin after install."
        err "Inspect: git -C $(hermes_install_dir) log -1 --oneline"
        exit 1
      fi
    fi
    ok "Hermes CLI ready ($(command -v hermes 2>/dev/null || echo installed))"
  fi
elif command -v hermes >/dev/null 2>&1; then
  if [ -n "$HERMES_PIN_TAG" ]; then
    ok "Hermes CLI present at pinned release ${HERMES_PIN_TAG} ($(command -v hermes))"
  else
    ok "Hermes CLI present ($(command -v hermes))"
  fi
else
  err "Hermes is not installed. Pass --run-installer or install manually."
  exit 1
fi

# ---------------------------------------------------------------------------
# 2. Point the default model at the local endpoint (only if --model given)
# ---------------------------------------------------------------------------
if [ -z "$MODEL" ]; then
  step "No --model given — leaving the model config untouched"
  log "Pass --model NAME --base-url URL to point Hermes at your local endpoint."
  ok "Done."
  exit 0
fi

if [ -z "$BASE_URL" ]; then
  err "--model requires --base-url (e.g. --base-url http://localhost:8000/v1)"
  exit 2
fi

step "Configuring default model → $MODEL @ $BASE_URL (provider=$PROVIDER)"

# `hermes config set` is non-interactive and idempotent; --force silences the
# "unknown key" notice on older CLIs (the value is written regardless).
hset() { run hermes config set --force "$1" "$2"; }

hset model.default        "$MODEL"
hset model.provider       "$PROVIDER"
hset model.base_url       "$BASE_URL"
hset model.api_mode       "$API_MODE"
hset model.api_key        "$API_KEY"
[ -n "$CONTEXT_LENGTH" ] && hset model.context_length "$CONTEXT_LENGTH"
[ -n "$MAX_TOKENS" ]     && hset model.max_tokens     "$MAX_TOKENS"

# ---------------------------------------------------------------------------
# 3. Verify
# ---------------------------------------------------------------------------
if [ "$DRY_RUN" -eq 1 ]; then
  ok "[dry-run] would set model.default=$MODEL provider=$PROVIDER base_url=$BASE_URL"
  exit 0
fi

step "Verifying"
got_model="$(hermes config get model.default 2>/dev/null | head -1 || true)"
got_url="$(hermes config get model.base_url 2>/dev/null | head -1 || true)"
if [ "$got_model" = "$MODEL" ] && [ "$got_url" = "$BASE_URL" ]; then
  ok "Hermes default model is $MODEL @ $BASE_URL"
  log ""
  log "Next steps:"
  log "  1. Make sure your local server is answering at ${C_DIM}$BASE_URL${C_RST}"
  log "     (test: ${C_DIM}curl ${BASE_URL%/}/models${C_RST})"
  log "  2. Start chatting: ${C_DIM}hermes${C_RST}   (or run the gateway via install.sh)"
  exit 0
fi

err "Model config did not take — got model='$got_model' url='$got_url' (expected '$MODEL' / '$BASE_URL')."
err "Inspect with: hermes config show   (config file: $CONFIG_FILE)"
exit 1
