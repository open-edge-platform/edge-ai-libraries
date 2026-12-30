#!/usr/bin/env bash
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# Uninstaller — removes the Inference Router and OpenVINO Model
# Server, the installed agent (package + CLI shim), and this installer's
# state directory. Leaves Docker, Node.js/nvm, and the Intel compute runtime
# installed, since those are system tools this installer doesn't own.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
# shellcheck source=scripts/lib/colors.sh
. "${SCRIPT_DIR}/scripts/lib/colors.sh"
# shellcheck source=scripts/lib/config.sh
. "${SCRIPT_DIR}/scripts/lib/config.sh"
# Profile settings must be exported before the libraries below read their defaults.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  harness_config_apply "$@"
fi
# shellcheck source=scripts/lib/verify.sh
. "${SCRIPT_DIR}/scripts/lib/verify.sh"
# shellcheck source=scripts/lib/state.sh
. "${SCRIPT_DIR}/scripts/lib/state.sh"
# shellcheck source=scripts/lib/sudo.sh
. "${SCRIPT_DIR}/scripts/lib/sudo.sh"
# shellcheck source=scripts/lib/shim.sh
. "${SCRIPT_DIR}/scripts/lib/shim.sh"
# shellcheck source=scripts/lib/gpu-intel.sh
. "${SCRIPT_DIR}/scripts/lib/gpu-intel.sh"
# shellcheck source=scripts/lib/docker-setup.sh
. "${SCRIPT_DIR}/scripts/lib/docker-setup.sh"
# shellcheck source=scripts/lib/nodejs.sh
. "${SCRIPT_DIR}/scripts/lib/nodejs.sh"
# shellcheck source=scripts/lib/openvino.sh
. "${SCRIPT_DIR}/scripts/lib/openvino.sh"
# shellcheck source=scripts/lib/inference-router.sh
. "${SCRIPT_DIR}/scripts/lib/inference-router.sh"
# shellcheck source=scripts/lib/agents.sh
. "${SCRIPT_DIR}/scripts/lib/agents.sh"
# shellcheck source=scripts/lib/metrics.sh
. "${SCRIPT_DIR}/scripts/lib/metrics.sh"
# shellcheck source=scripts/lib/openshell.sh
. "${SCRIPT_DIR}/scripts/lib/openshell.sh"

ASSUME_YES=""
DELETE_MODELS=1
SANDBOX_ONLY=""
KEEP_AGENT_DATA="${KEEP_AGENT_DATA:-}"

usage() {
  cat <<EOF

  ${C_BOLD}agent-harness-install — Uninstall${C_RESET}

  Usage:
    ./uninstall.sh [--yes] [--delete-models] [--keep-agent-data] [--harness <name>] [--config <file>]

  Removes the Inference Router and OpenVINO Model
  Server containers, the installed agent (its package, e.g. "npm uninstall
  -g", and its CLI shim), and this installer's state directory
  (~/.agent-harness-install). For Hermes, this also deletes its data directory
  (~/.hermes — config, sessions, memories, skills); for deepagents-code
  (dcode), ~/.deepagents (config, sessions) — unless --keep-agent-data is
  passed. Docker, Node.js/nvm, and the Intel compute runtime are left
  installed — remove those yourself if you no longer need them.
  Both owned OpenShell sandboxes and their data, model downloads, and the
  OpenShell CLI/local gateway (only when installed by this deployment) are
  removed too. Unrelated and pre-existing OpenShell installations are preserved.

  Options:
    --yes               Skip the confirmation prompt
    --delete-models     Delete exported models (default; retained for compatibility)
    --keep-models       Explicitly retain downloaded/exported models
    --keep-agent-data   Keep Hermes's ~/.hermes or dcode's ~/.deepagents data directory (sets KEEP_AGENT_DATA=1)
    --harness <name>     Agent to remove (default: HARNESS_AGENT, else the agent recorded at install time, else openclaw)
    --runtime <host|openshell>  Remove the complete installer-owned deployment and data
    --sandbox-only      Remove only --harness sandbox; preserve inference/models/OpenShell (requires --runtime openshell)
    --config <file>     Read the same deployment profile the install used, so custom names, ports and paths match (repeatable)
    --print-config      Print the settings the --config files would apply, then exit
    --help, -h           Show this help message and exit

EOF
}

confirm_uninstall() {
  local target="$1"
  [[ -n "$ASSUME_YES" ]] && return 0
  local prompt answer=""
  prompt="  This removes all owned sandboxes/chat/workspace data, inference, models, owned OpenShell CLI/gateway, ${target}, and $(harness_state_root). Continue? [y/N]: "
  if [[ -t 0 ]]; then
    printf '%s' "$prompt"
    IFS= read -r answer || answer=""
  elif { exec 3</dev/tty; } 2>/dev/null; then
    printf '%s' "$prompt"
    IFS= read -r answer <&3 || answer=""
    exec 3<&-
  else
    error "Uninstall confirmation requires a TTY. Re-run in a terminal, or pass --yes."
  fi
  case "$(printf '%s' "$answer" | tr '[:upper:]' '[:lower:]')" in
    y | yes) return 0 ;;
    *) error "Uninstall cancelled." ;;
  esac
}

# Refuses a models directory whose recursive deletion could take more than
# exported models with it: relative or empty paths, symlinks, /, the home
# directory, or any ancestor of it.
assert_models_dir_safe() {
  local dir="$1" resolved home_resolved
  [[ "$dir" == /* ]] || error "Refusing to delete HARNESS_MODELS_DIR='${dir}': not an absolute path."
  [[ ! -L "$dir" ]] || error "Refusing to delete HARNESS_MODELS_DIR='${dir}': it is a symlink."
  resolved="$(realpath -m -- "$dir" 2>/dev/null || true)"
  home_resolved="$(realpath -m -- "$HOME" 2>/dev/null || true)"
  [[ -n "$resolved" && -n "$home_resolved" ]] \
    || error "Refusing to delete HARNESS_MODELS_DIR='${dir}': could not resolve its canonical path."
  if [[ "$resolved" == "/" || "$resolved" == "$home_resolved" || "$home_resolved" == "$resolved"/* ]]; then
    error "Refusing to delete HARNESS_MODELS_DIR='${dir}': it is, or contains, your home directory."
  fi
}

# Clears the state directory's own files/locks, but keeps the models dir (and
# any entry that contains it) unless --delete-models already removed it.
remove_state_dir() {
  local state_root models_dir entry
  state_root="$(harness_state_root)"
  [[ -d "$state_root" ]] || return 0
  assert_state_path_safe "$state_root"
  models_dir="$HARNESS_MODELS_DIR"
  for entry in "$state_root"/* "$state_root"/.[!.]*; do
    [[ -e "$entry" ]] || continue
    if [[ -z "$DELETE_MODELS" ]]; then
      [[ "$entry" == "$models_dir" || "$models_dir" == "$entry"/* ]] && continue
    fi
    rm -rf -- "$entry"
  done
  if [[ -n "$DELETE_MODELS" ]]; then
    rmdir "$state_root" || error "Could not remove installer state; inspect remaining entries."
  else
    info "Retained model downloads and their parent state directory (--keep-models)."
  fi
}

main() {
  [[ -n "${HOME:-}" ]] || error "HOME is not set; refusing to guess the state directory to remove."
  # Resolve the host agent after parsing runtime and harness selectors:
  # full OpenShell cleanup always targets the recorded host installation.
  local agent=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --yes) ASSUME_YES=1 ;;
      --delete-models) DELETE_MODELS=1 ;;
      --keep-models) DELETE_MODELS="" ;;
      --sandbox-only) SANDBOX_ONLY=1 ;;
      --keep-agent-data) KEEP_AGENT_DATA=1 ;;
      --harness)
        [[ -n "${2:-}" ]] || { usage; error "--harness requires a value (openclaw|deepagents-code|hermes)."; }
        agent="$2"; shift ;;
      --runtime)
        [[ -n "${2:-}" ]] || error "--runtime requires host or openshell."
        HARNESS_RUNTIME="$2"; shift ;;
      --agent) usage; error "--agent was renamed to --harness." ;;
      # Already applied by harness_config_apply before the libraries were sourced.
      --config)
        [[ -n "${2:-}" ]] || error "--config requires a profile file path."
        shift ;;
      --print-config) ;;
      --help | -h) usage; exit 0 ;;
      *) usage; error "Unknown option: $1" ;;
    esac
    shift
  done
  if [[ "${HARNESS_RUNTIME:-host}" == openshell && -z "$SANDBOX_ONLY" ]]; then
    agent="$(resolve_recorded_agent)"
  elif [[ -z "$agent" ]]; then
    agent="$(resolve_installed_agent)"
  fi
  if [[ "${HARNESS_RUNTIME:-host}" == openshell ]]; then
    if [[ -n "$SANDBOX_ONLY" ]]; then
      HARNESS_AGENT="$(canonical_agent_name "$agent")"
    else
      # Full cleanup removes all owned OpenShell sandboxes; the recorded host
      # agent is not an OpenShell sandbox selector.
      HARNESS_AGENT=openclaw
    fi
    validate_runtime
    [[ -z "$KEEP_AGENT_DATA" ]] || error "--keep-agent-data cannot preserve sandbox home/workspace; back up before uninstall."
    set +u
    ensure_nvm_loaded
    set -u
    command_exists node || error "Node.js is required to validate sandbox ownership."
    if [[ -z "$ASSUME_YES" ]]; then
      error "Sandbox removal deletes its native home/workspace. Back up needed data, then pass --yes."
    fi
    if [[ -n "$SANDBOX_ONLY" ]]; then
      remove_openshell_agent
      exit 0
    fi
  fi
  validate_runtime
  [[ -z "$SANDBOX_ONLY" ]] || error "--sandbox-only requires --runtime openshell."
  export KEEP_AGENT_DATA
  [[ -z "$DELETE_MODELS" ]] || assert_models_dir_safe "${HARNESS_MODELS_DIR:-}"

  local agent_desc
  agent_desc="the installed agent ('$(canonical_agent_name "$agent")')"
  if [[ -z "$KEEP_AGENT_DATA" ]]; then
    case "$(canonical_agent_name "$agent")" in
      hermes) agent_desc="${agent_desc}, including its ~/.hermes data (sessions/memories/skills)" ;;
      deepagents-code) agent_desc="${agent_desc}, including its ~/.deepagents data (sessions/config)" ;;
    esac
  fi

  printf '\n%s%sagent-harness-install — Uninstall%s\n\n' "$C_YELLOW" "$C_BOLD" "$C_RESET"
  confirm_uninstall "$agent_desc"

  remove_all_openshell_agents
  openshell_remove_owned_runtime
  info "Removing Inference Router…"
  remove_deployment_container "$HARNESS_IR_CONTAINER"
  ok "Inference Router removed"
  metrics_remove_jaeger
  metrics_remove_managed_config
  metrics_receiver_stop
  # OpenClaw keeps its config when the CLI is removed; an exporter we enabled would resume after a reinstall.
  # A sandbox's exporter went away with the sandbox; only a host OpenClaw has config left to undo.
  if [[ "$(metrics_harness_owner)" == openclaw && "$(metrics_harness_runtime)" == host ]]; then
    ( metrics_disable_openclaw ) \
      || warn "OpenClaw's telemetry exporter could not be turned off. ${METRICS_OPENCLAW_GATEWAY_HINT} Or run 'openclaw config set diagnostics.otel.enabled false --strict-json' later."
  fi
  if ovms_is_managed; then
    info "Removing OpenVINO Model Server…"
    remove_deployment_container "$HARNESS_OVMS_CONTAINER"
    remove_deployment_network
    ok "OpenVINO Model Server removed"
  else
    info "Skipping OpenVINO Model Server removal (this install routed to an external
endpoint; this installer never started one)."
  fi

  # Only OpenClaw gets an installer-made shim; dcode and Hermes ship their own links.
  if [[ "${HARNESS_RUNTIME:-host}" == host || -f "$(harness_state_root)/installed-agent" ]]; then
    if [[ "$(canonical_agent_name "$agent")" == "openclaw" ]]; then
      remove_cli_shim "$(agent_cli_bin openclaw)"
    fi
    remove_agent_package "$agent"
  fi

  if [[ -n "$DELETE_MODELS" ]]; then
    assert_models_dir_safe "${HARNESS_MODELS_DIR:-}"
    info "Deleting exported models (${HARNESS_MODELS_DIR})…"
    rm -rf -- "${HARNESS_MODELS_DIR:?}"
    ok "Models deleted"
  fi

  info "Removing state directory ($(harness_state_root))…"
  remove_state_dir
  ok "State directory removed"

  printf '\n%s%s=== Uninstall complete ===%s\n' "$C_GREEN" "$C_BOLD" "$C_RESET"
  printf '  %sDocker, Node.js/nvm, and the Intel compute runtime were left installed.%s\n\n' "$C_DIM" "$C_RESET"
}

remove_all_openshell_agents() {
  local agent HARNESS_AGENT
  # Validate every identity before deleting the first resource.
  for agent in openclaw deepagents-code hermes; do
    HARNESS_AGENT="$agent"
    [[ -e "$(openshell_profile_dir)/profile.json" || -L "$(openshell_profile_dir)/profile.json" ]] || continue
    openshell_load_profile
    if openshell_resource_exists sandbox; then openshell_assert_owned; fi
  done
  for agent in openclaw deepagents-code hermes; do
    HARNESS_AGENT="$agent"
    [[ -f "$(openshell_profile_dir)/profile.json" ]] || continue
    remove_openshell_agent
  done
}

remove_deployment_container() {
  local names
  names="$(docker container ls -a --format '{{.Names}}')" \
    || error "Cannot inspect Docker containers; refusing to discard deployment state."
  if grep -Fxq "$1" <<<"$names"; then
    docker rm -f "$1" || error "Could not remove container $1; state retained for retry."
  fi
}

remove_deployment_network() {
  local networks attached
  networks="$(docker network ls --format '{{.Name}}')" || error "Cannot inspect backend networks."
  if grep -Fxq "$HARNESS_BACKEND_NETWORK" <<<"$networks"; then
    attached="$(docker network inspect "$HARNESS_BACKEND_NETWORK" --format '{{range .Containers}}{{.Name}} {{end}}' 2>/dev/null || true)"
    # Other containers (for example an Open WebUI) may share the network; they are not ours to stop.
    if [[ -n "${attached// /}" ]]; then
      warn "Keeping the private backend network ${HARNESS_BACKEND_NETWORK}: still used by ${attached% }."
      return 0
    fi
    docker network rm "$HARNESS_BACKEND_NETWORK" \
      || error "Could not remove the private backend network ${HARNESS_BACKEND_NETWORK}."
  fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  if [[ " $* " == *" --help "* || " $* " == *" -h "* ]]; then
    main "$@"
  else
    with_deployment_lock main "$@"
  fi
fi
