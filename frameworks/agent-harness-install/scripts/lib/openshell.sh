# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# shellcheck shell=bash

HARNESS_RUNTIME="${HARNESS_RUNTIME:-}"
HARNESS_OPENSHELL_VERSION="0.1.5"
HARNESS_OPENSHELL_INSTALL_SHA256="7bf6706741b8b59c1b61e0c47030f0a34fefba6cee3c74cd52638cbf7cdc3655"

load_openshell_node() {
  if ! command_exists node; then
    set +u
    ensure_nvm_loaded
    set -u
  fi
  command_exists node || error "Node.js is required for OpenShell profile handling; run ./startup.sh."
}

validate_runtime() {
  case "${HARNESS_RUNTIME:-host}" in
    host) ;;
    openshell)
      case "$(canonical_agent_name "${HARNESS_AGENT:-openclaw}")" in
        openclaw | deepagents-code | hermes) ;;
        *) error "OpenShell supports openclaw, deepagents-code and hermes only; use --runtime host for this agent." ;;
      esac ;;
    *) error "Unknown runtime '${HARNESS_RUNTIME}'; expected host or openshell." ;;
  esac
}

select_runtime() {
  if [[ -z "$HARNESS_RUNTIME" && -z "${NON_INTERACTIVE:-}" && -t 0 ]]; then
    local answer
    printf '  Runtime [openshell/host] (default: openshell): '
    IFS= read -r answer || error "Could not read runtime selection."
    HARNESS_RUNTIME="${answer:-openshell}"
  fi
  HARNESS_RUNTIME="${HARNESS_RUNTIME:-openshell}"
  validate_runtime
}

detect_installed_runtime() {
  local state_root marker installed agent profile HARNESS_AGENT
  state_root="$(harness_state_root)"
  assert_state_path_safe "$state_root"
  if [[ -e "$state_root" || -L "$state_root" ]]; then
    assert_owned_by_current_user "$state_root"
  fi
  for agent in openclaw deepagents-code hermes; do
    HARNESS_AGENT="$agent"
    profile="$(openshell_profile_dir)/profile.json"
    if [[ -e "$profile" || -L "$profile" ]]; then
      assert_state_path_safe "$profile"
      assert_owned_by_current_user "$profile"
      printf 'openshell'
      return 0
    fi
  done
  marker="$state_root/openshell-owned"
  if [[ -e "$marker" || -L "$marker" ]]; then
    assert_state_path_safe "$marker"
    assert_owned_by_current_user "$marker"
    printf 'openshell'
    return 0
  fi
  installed="$state_root/installed-agent"
  if [[ -e "$installed" || -L "$installed" ]]; then
    assert_state_path_safe "$installed"
    assert_owned_by_current_user "$installed"
    printf 'host'
  fi
}

detect_selected_agent_runtime() {
  local state_root profile selected_agent installed
  state_root="$(harness_state_root)"
  assert_state_path_safe "$state_root"
  if [[ -e "$state_root" || -L "$state_root" ]]; then
    assert_owned_by_current_user "$state_root"
  fi
  installed="$state_root/installed-agent"
  if [[ -z "${HARNESS_AGENT:-}" && ( -e "$installed" || -L "$installed" ) ]]; then
    assert_state_path_safe "$installed"
    assert_owned_by_current_user "$installed"
  fi
  selected_agent="$(resolve_installed_agent)"
  local HARNESS_AGENT="$selected_agent"
  case "$HARNESS_AGENT" in openclaw | deepagents-code | hermes) ;; *) return 0 ;; esac
  profile="$(openshell_profile_dir)/profile.json"
  if [[ -e "$profile" || -L "$profile" ]]; then
    assert_state_path_safe "$profile"
    assert_owned_by_current_user "$profile"
    printf 'openshell'
  fi
}

openshell_owned_gateway_config_path() {
  local config_home="${XDG_CONFIG_HOME:-$HOME/.config}"
  local expected env_file env_config="" system_config configured selected="" process_config="${OPENSHELL_GATEWAY_CONFIG:-}"
  [[ "$config_home" == /* ]] || error "XDG_CONFIG_HOME must be absolute to configure the OpenShell PID limit."
  expected="$config_home/openshell/gateway.toml"
  env_file="$config_home/openshell/gateway.env"
  if [[ -e "$env_file" || -L "$env_file" ]]; then
    [[ -f "$env_file" && ! -L "$env_file" ]] || error "Refusing unsafe OpenShell gateway environment file: ${env_file}"
    assert_owned_by_current_user "$env_file"
    env_config="$(node - "$env_file" <<'JS'
const fs = require("node:fs");
const lines = fs.readFileSync(process.argv[2], "utf8").split(/\r?\n/);
const values = lines.filter(line => /^\s*OPENSHELL_GATEWAY_CONFIG\s*=/.test(line) && !/^\s*#/.test(line))
  .map(line => line.replace(/^\s*OPENSHELL_GATEWAY_CONFIG\s*=\s*/, "").trim());
if (values.length > 1) throw Error("Duplicate OPENSHELL_GATEWAY_CONFIG entries");
let value = values[0] || "";
if ((value.startsWith("\"") && value.endsWith("\"")) ||
    (value.startsWith("'") && value.endsWith("'"))) value = value.slice(1, -1);
else if (value.startsWith("\"") || value.startsWith("'")) throw Error("Invalid quoted gateway config path");
console.log(value);
JS
    )" || error "Could not inspect the managed OpenShell gateway environment file."
  fi
  system_config="$(systemctl --user show openshell-gateway.service -p Environment --value \
    | node -e '
      let text="";process.stdin.on("data",chunk=>text+=chunk).on("end",()=>{
        const entries=text.split(/\s+/).filter(value=>value.startsWith("OPENSHELL_GATEWAY_CONFIG="));
        if(entries.length>1)throw Error("Duplicate OPENSHELL_GATEWAY_CONFIG service entries");
        let value=entries.length?entries[0].slice("OPENSHELL_GATEWAY_CONFIG=".length):"";
        const doubleQuote=String.fromCharCode(34),singleQuote=String.fromCharCode(39);
        if(value.startsWith(doubleQuote)||value.startsWith(singleQuote)){
          if(value.at(-1)!==value[0])throw Error("Invalid quoted service gateway config path");
          value=value.slice(1,-1);
        }
        console.log(value);
      });
    ' )" || error "Could not inspect the managed OpenShell gateway service environment."
  for configured in "$env_config" "$system_config"; do
    [[ -n "$configured" ]] || continue
    [[ "$configured" == /* && ! "$configured" =~ [[:cntrl:]] ]] \
      || error "OpenShell gateway config path must be an absolute path without control characters."
    [[ -z "$selected" || "$selected" == "$configured" ]] \
      || error "OpenShell gateway config path differs between AHI and the gateway service."
    selected="$configured"
  done
  [[ -z "$process_config" || -z "$selected" || "$process_config" == "$selected" ]] \
    || error "OPENSHELL_GATEWAY_CONFIG in this shell differs from the gateway service config; refusing to verify the wrong file."
  [[ -z "$process_config" || -n "$selected" || "$process_config" == "$expected" ]] \
    || error "OPENSHELL_GATEWAY_CONFIG is set only in this shell and does not identify the running gateway config."
  printf '%s' "${selected:-$expected}"
}

openshell_require_default_xdg_for_owned() {
  [[ "${XDG_CONFIG_HOME:-$HOME/.config}" == "$HOME/.config" &&
     "${XDG_STATE_HOME:-$HOME/.local/state}" == "$HOME/.local/state" ]] \
    || error "AHI-owned OpenShell install/uninstall currently requires the default XDG config and state paths to avoid deleting unrelated custom-path data. Unset XDG_CONFIG_HOME and XDG_STATE_HOME and retry."
}

openshell_gateway_toml_value() {
  local file="$1" table="$2" key="$3"
  awk -v wanted_table="$table" -v wanted_key="$key" '
    function trim(value) {
      sub(/^[[:space:]]+/, "", value)
      sub(/[[:space:]]+$/, "", value)
      return value
    }
    {
      line = $0
      sub(/[[:space:]]*#.*/, "", line)
      if (line ~ /^[[:space:]]*\[/) {
        section = trim(line)
        sub(/^\[/, "", section)
        sub(/\]$/, "", section)
        section = trim(section)
        next
      }
      if (section != wanted_table) next
      line = trim(line)
      if (line !~ ("^" wanted_key "[[:space:]]*=")) next
      sub(/^[^=]*=[[:space:]]*/, "", line)
      line = trim(line)
      if (line ~ /^".*"$/ || line ~ /^\047.*\047$/) line = substr(line, 2, length(line) - 2)
      count++
      result = line
    }
    END {
      if (count != 1) exit 1
      print result
    }
  ' "$file"
}

openshell_gateway_service_env_value() {
  local key="$1" service_environment="" file_environment="" env_file
  service_environment="$(systemctl --user show openshell-gateway.service -p Environment --value)" \
    || error "Cannot inspect OpenShell gateway service environment."
  service_environment="$(printf '%s' "$service_environment" | node -e '
    let text="";process.stdin.on("data",chunk=>text+=chunk).on("end",()=>{
      const key=process.argv[1];
      const matches=text.split(/\s+/).filter(value=>value.startsWith(key+"="));
      if(matches.length>1)throw Error("Duplicate "+key+" service environment values");
      let value=matches[0]?.slice(key.length+1)??"";
      const doubleQuote=String.fromCharCode(34),singleQuote=String.fromCharCode(39);
      if(value.startsWith(doubleQuote)||value.startsWith(singleQuote)){
        if(value.at(-1)!==value[0])throw Error("Invalid quoted "+key+" service environment value");
        value=value.slice(1,-1);
      }
      process.stdout.write(value);
    });
  ' "$key")" || error "Cannot parse OpenShell gateway service environment."
  env_file="${XDG_CONFIG_HOME:-$HOME/.config}/openshell/gateway.env"
  if [[ -e "$env_file" || -L "$env_file" ]]; then
    [[ -f "$env_file" && ! -L "$env_file" ]] || error "Refusing unsafe OpenShell gateway environment file: ${env_file}"
    file_environment="$(node - "$env_file" "$key" <<'JS'
const fs = require("node:fs");
const [file, key] = process.argv.slice(2);
const matches = fs.readFileSync(file, "utf8").split(/\r?\n/)
  .filter(line => !/^\s*#/.test(line) && new RegExp(`^\\s*${key}\\s*=`).test(line))
  .map(line => line.replace(new RegExp(`^\\s*${key}\\s*=\\s*`), "").trim());
if (matches.length > 1) throw Error(`Duplicate ${key} gateway.env values`);
let value = matches[0] || "";
if ((value.startsWith("\"") && value.endsWith("\"")) ||
    (value.startsWith("'") && value.endsWith("'"))) value = value.slice(1, -1);
process.stdout.write(value);
JS
    )" || error "Cannot parse OpenShell gateway environment file."
  fi
  [[ -z "$service_environment" || -z "$file_environment" || "$service_environment" == "$file_environment" ]] \
    || error "OpenShell gateway service and gateway.env disagree on ${key}."
  printf '%s' "${file_environment:-$service_environment}"
}

openshell_verify_shared_gateway_pid_limit() {
  local gateway="${HARNESS_OPENSHELL_GATEWAY:-openshell}" gateways config_path pids config_driver env_driver gateway_binary
  [[ "$gateway" == openshell ]] \
    || error "AHI can verify only the local 'openshell' service config. Configure sandbox_pids_limit = 256 on gateway '${gateway}' and validate it with OpenShell before installing."
  gateways="$(openshell gateway list -o json)" || error "Cannot inspect OpenShell gateways to verify the PID limit."
  node -e '
    const list = JSON.parse(process.argv[1]);
    if (!Array.isArray(list)) throw Error("Invalid gateway list");
    const gateway = list.find(entry => entry.name === process.argv[2]);
    if (!gateway || gateway.is_remote || gateway.type !== "local")
      throw Error("A remote or unregistered gateway cannot be verified from this host");
  ' "$gateways" "$gateway" \
    || error "AHI cannot verify a remote OpenShell gateway's effective PID limit. Use a local gateway with sandbox_pids_limit = 256 or explicitly select host mode."
  config_path="$(openshell_owned_gateway_config_path)"
  [[ -f "$config_path" && ! -L "$config_path" ]] \
    || error "Cannot verify OpenShell PID limit: gateway config is missing or unsafe at ${config_path}."
  pids="$(openshell_gateway_toml_value "$config_path" openshell.drivers.docker sandbox_pids_limit)" \
    || error "Gateway config must explicitly set [openshell.drivers.docker] sandbox_pids_limit = 256."
  [[ "$pids" == 256 ]] \
    || error "Gateway config sets sandbox_pids_limit=${pids}, expected 256."
  config_driver="$(openshell_gateway_toml_value "$config_path" openshell.gateway compute_driver 2>/dev/null || true)"
  env_driver="$(openshell_gateway_service_env_value OPENSHELL_COMPUTE_DRIVER)"
  if [[ -n "$env_driver" ]]; then
    [[ "$env_driver" == docker ]] \
      || error "OpenShell gateway service selects compute driver '${env_driver}', not Docker."
  else
    [[ "$config_driver" == docker ]] \
      || error "Gateway config must select compute_driver = \"docker\" to verify the PID limit."
  fi
  pid_env="$(openshell_gateway_service_env_value OPENSHELL_SANDBOX_PIDS_LIMIT)"
  [[ -z "$pid_env" || "$pid_env" == 256 ]] \
    || error "OpenShell service environment overrides the required 256-task PID ceiling."
  gateway_binary="$(command -v openshell-gateway)" \
    || error "OpenShell gateway binary is unavailable for config validation."
  OPENSHELL_COMPUTE_DRIVER=docker "$gateway_binary" config preflight --path "$config_path" \
    || error "OpenShell rejected the configured shared-gateway PID limit."
}

openshell_write_managed_gateway_pid_config() (
  local config_dir="$HOME/.config/openshell" config_path="$HOME/.config/openshell/gateway.toml" candidate tmp
  openshell_require_default_xdg_for_owned
  for candidate in "$HOME/.config" "$config_dir"; do
    [[ ! -L "$candidate" ]] || error "Refusing symlinked OpenShell gateway config path: ${candidate}"
    if [[ -e "$candidate" ]]; then
      [[ -d "$candidate" ]] || error "OpenShell gateway config path is not a directory: ${candidate}"
      assert_owned_by_current_user "$candidate"
    fi
  done
  if [[ -e "$config_path" || -L "$config_path" ]]; then
    [[ -f "$config_path" && ! -L "$config_path" ]] \
      || error "Refusing unsafe OpenShell gateway config: ${config_path}"
    return 0
  fi
  (umask 077 && mkdir -p -- "$config_dir") || error "Could not create the OpenShell gateway config directory."
  tmp="$(mktemp "$config_dir/.gateway.toml.XXXXXX")" || error "Could not stage the OpenShell Docker gateway config."
  printf '%s\n' \
    '[openshell]' \
    'version = 2' \
    '' \
    '[openshell.gateway]' \
    'compute_driver = "docker"' \
    '' \
    '[openshell.drivers.docker]' \
    'sandbox_pids_limit = 256' >"$tmp"
  chmod 600 "$tmp"
  ln -- "$tmp" "$config_path" || { rm -f -- "$tmp"; error "Could not publish the OpenShell Docker gateway config."; }
  rm -f -- "$tmp"
)

openshell_configure_managed_gateway_pid_limit() {
  local owned config_path records gateway_binary pids config_driver env_driver pid_env changed=0 attempt ready=0
  owned="$(harness_state_root)/openshell-owned"
  if [[ ! -f "$owned" ]]; then
    openshell_verify_shared_gateway_pid_limit
    return 0
  fi
  assert_state_path_safe "$owned"
  assert_owned_by_current_user "$owned"
  [[ "${HARNESS_OPENSHELL_GATEWAY:-openshell}" == openshell ]] \
    || error "AHI-managed gateway config is only supported for the local 'openshell' gateway. Configure sandbox_pids_limit = 256 on the selected gateway or use the managed local gateway."
  openshell_require_default_xdg_for_owned
  config_path="$(openshell_owned_gateway_config_path)"
  [[ "$config_path" == "$HOME/.config/openshell/gateway.toml" ]] \
    || error "AHI-owned OpenShell cleanup supports only the default gateway config path; restore the default XDG paths and retry."
  if [[ ! -e "$config_path" && ! -L "$config_path" ]]; then
    records="$(openshell sandbox list --all-workspaces -g openshell -o json < /dev/null)" \
      || error "Cannot inspect OpenShell sandboxes before creating its gateway config."
    node -e '
      const data = JSON.parse(process.argv[1]);
      if (!Array.isArray(data.sandboxes) || data.next_page_token || data.sandboxes.length)
        throw Error("Refusing to set the gateway-wide PID ceiling while sandboxes already exist");
    ' "$records" || error "OpenShell sandboxes already exist; configure sandbox_pids_limit = 256 manually before continuing."
    openshell_write_managed_gateway_pid_config
    changed=1
  else
    [[ -f "$config_path" && ! -L "$config_path" ]] \
      || error "Refusing unsafe OpenShell gateway config: ${config_path}"
    assert_owned_by_current_user "$config_path"
  fi
  gateway_binary="$(command -v openshell-gateway)" \
    || error "OpenShell gateway binary is unavailable for config validation."
  pids="$(openshell_gateway_toml_value "$config_path" openshell.drivers.docker sandbox_pids_limit)" \
    || error "Managed gateway config must contain sandbox_pids_limit = 256 in [openshell.drivers.docker]."
  [[ "$pids" == 256 ]] \
    || error "Managed gateway sandbox_pids_limit is ${pids}, expected 256; refusing to start an unbounded sandbox."
  config_driver="$(openshell_gateway_toml_value "$config_path" openshell.gateway compute_driver 2>/dev/null || true)"
  env_driver="$(openshell_gateway_service_env_value OPENSHELL_COMPUTE_DRIVER)"
  [[ -z "$env_driver" || "$env_driver" == docker ]] \
    || error "OpenShell gateway service selects compute driver '${env_driver}', not Docker."
  [[ -n "$env_driver" || "$config_driver" == docker ]] \
    || error "Managed gateway config must select compute_driver = \"docker\"."
  pid_env="$(openshell_gateway_service_env_value OPENSHELL_SANDBOX_PIDS_LIMIT)"
  [[ -z "$pid_env" || "$pid_env" == 256 ]] \
    || error "OpenShell service environment overrides the required 256-task PID ceiling."
  OPENSHELL_COMPUTE_DRIVER=docker "$gateway_binary" config preflight --path "$config_path" \
    || error "OpenShell rejected the AHI gateway PID config."
  if [[ "$changed" == 1 ]] && systemctl --user is-active --quiet openshell-gateway.service; then
    systemctl --user restart openshell-gateway.service \
      || error "Could not restart the managed OpenShell gateway with the AHI PID limit."
    for attempt in {1..15}; do
      if openshell status -g openshell >/dev/null 2>&1; then ready=1; break; fi
      sleep 1
    done
    [[ "$ready" == 1 ]] || error "Managed OpenShell gateway did not become ready after applying the AHI PID limit."
  fi
}

openshell_apply_model_defaults() {
  [[ "${HARNESS_RUNTIME:-host}" == openshell ]] || return 0
  local selected_file profile source_file
  selected_file="$(harness_state_root)/openshell-model"
  profile="$(openshell_profile_dir)/profile.json"
  OPENSHELL_MODEL_REQUESTED="${HARNESS_HF_MODEL:+1}"
  if [[ "${HARNESS_HF_MODEL:-}" == Qwen3.5-9B-int8-ov && "$HARNESS_MODEL_HUB" == openvino ]]; then
    HARNESS_HF_MODEL=OpenVINO/Qwen3.5-9B-int8-ov
  fi
  source_file="$(harness_state_root)/openshell-model-source.json"
  assert_state_path_safe "$(harness_state_root)/openshell-model-pending.json"
  if [[ -f "$(harness_state_root)/openshell-model-pending.json" ]]; then
    source_file="$(harness_state_root)/openshell-model-pending.json"
    [[ -z "${HARNESS_HF_MODEL:-}${HARNESS_LLM_MODEL:-}" ]] \
      || error "A model transition is pending. Re-run install without --model to resume it before choosing another model."
  fi
  if [[ -z "${HARNESS_HF_MODEL:-}" && -z "${HARNESS_LLM_MODEL:-}" ]]; then
    if [[ -e "$source_file" || -L "$source_file" ]]; then
      openshell_restore_model_source "$source_file"
    elif [[ -e "$selected_file" || -L "$selected_file" ]]; then
      assert_state_path_safe "$selected_file"
      assert_owned_by_current_user "$selected_file"
      HARNESS_LLM_MODEL="$(cat "$selected_file")"
      [[ -n "$HARNESS_LLM_MODEL" && ! "$HARNESS_LLM_MODEL" =~ [[:cntrl:]] ]] \
        || error "Invalid saved OpenShell model selection: ${selected_file}"
    elif [[ -e "$profile" || -L "$profile" ]]; then
      load_openshell_node
      openshell_load_profile
      HARNESS_LLM_MODEL="$OPENSHELL_MODEL"
    elif [[ -z "${HARNESS_LLM_ROUTER_ENDPOINT:-}" && "$HARNESS_MODEL_HUB" == openvino ]] &&
         ! model_selection_satisfied; then
      HARNESS_HF_MODEL="OpenVINO/Qwen3.5-9B-int8-ov"
    fi
  fi
  # These weights are already OpenVINO IR; the snapshot exporter generates
  # the OVMS graph. Explicit exporter/hub choices still win.
  if [[ "${HARNESS_HF_MODEL:-}" == OpenVINO/Qwen3.5-9B-int8-ov &&
        -z "${HARNESS_OVMS_EXPORTER_WAS_SET:-}" && "$HARNESS_MODEL_HUB" == openvino ]]; then
    HARNESS_OVMS_EXPORTER=hf-snapshot
  fi
  if [[ -n "${HARNESS_HF_MODEL:-}" && -z "${HARNESS_LLM_MODEL:-}" ]]; then
    if [[ -n "${HARNESS_LLM_ROUTER_ENDPOINT:-}" ]]; then
      HARNESS_LLM_MODEL="$HARNESS_HF_MODEL"
    else
      HARNESS_LLM_MODEL="$(model_dir_name "$HARNESS_HF_MODEL")"
    fi
  fi
  export HARNESS_HF_MODEL HARNESS_LLM_MODEL HARNESS_OVMS_EXPORTER
}

openshell_model_source() {
  node - "${HARNESS_HF_MODEL:-}" "${HARNESS_LLM_MODEL:-$(resolve_onboarding_model_hint)}" \
    "$HARNESS_MODEL_HUB" "$HARNESS_OVMS_EXPORTER" "${HARNESS_HF_MODEL_REVISION:-}" \
    "$HARNESS_MODEL_PRECISION" "$HARNESS_MODEL_DEVICE" "${HARNESS_MODEL_CONFIG_JSON:-}" \
    "${HARNESS_MODEL_TYPE:-}" "${HARNESS_MODEL_DOWNLOAD_REVISION:-}" <<'JS'
const keys = ["source", "model", "hub", "exporter", "revision", "precision", "device", "config", "type", "downloadRevision"];
const s = Object.fromEntries(keys.map((k, i) => [k, process.argv[i + 2]]));
if (s.config) s.config = JSON.stringify(JSON.parse(s.config));
console.log(JSON.stringify(s));
JS
}

openshell_restore_model_source() {
  local file="$1" fields
  load_openshell_node
  assert_state_path_safe "$file"
  assert_owned_by_current_user "$file"
  fields="$(node - "$file" <<'JS'
const s = JSON.parse(require("node:fs").readFileSync(process.argv[2], "utf8"));
const keys = ["source", "model", "hub", "exporter", "revision", "precision", "device", "config", "type", "downloadRevision"];
if (keys.some(k => typeof s[k] !== "string" || /[\x00-\x1f]/.test(s[k])) || !s.model)
  throw Error("Invalid saved model source");
console.log(keys.map(k => s[k]).join("\n") + "\nEND");
JS
  )" || error "Could not restore saved model source: ${file}"
  local -a values
  mapfile -t values <<<"$fields"
  HARNESS_HF_MODEL="${values[0]}"; HARNESS_LLM_MODEL="${values[1]}"
  HARNESS_MODEL_HUB="${values[2]}"; HARNESS_OVMS_EXPORTER="${values[3]}"
  HARNESS_HF_MODEL_REVISION="${values[4]}"; HARNESS_MODEL_PRECISION="${values[5]}"
  HARNESS_MODEL_DEVICE="${values[6]}"; HARNESS_MODEL_CONFIG_JSON="${values[7]}"
  HARNESS_MODEL_TYPE="${values[8]}"; HARNESS_MODEL_DOWNLOAD_REVISION="${values[9]}"
  export HARNESS_HF_MODEL HARNESS_LLM_MODEL HARNESS_MODEL_HUB HARNESS_OVMS_EXPORTER
  export HARNESS_HF_MODEL_REVISION HARNESS_MODEL_PRECISION HARNESS_MODEL_DEVICE
  export HARNESS_MODEL_CONFIG_JSON HARNESS_MODEL_TYPE HARNESS_MODEL_DOWNLOAD_REVISION
}

openshell_ensure_shared_inference() {
  with_state_lock openshell-inference _openshell_ensure_shared_inference
}

_openshell_ensure_shared_inference() {
  [[ "$(resolve_bind_host)" == 127.0.0.1 ]] \
    || error "OpenShell mode requires HARNESS_BIND_HOST=127.0.0.1; inference must not be LAN-published."
  if [[ ! "$HARNESS_IR_PORT" =~ ^[1-9][0-9]{0,4}$ ]] || (( HARNESS_IR_PORT > 65535 )); then
    error "HARNESS_IR_PORT must be between 1 and 65535."
  fi
  openshell_validate_recorded_ir_port
  local containers pending source model
  pending="$(harness_state_root)/openshell-model-pending.json"
  containers="$(docker container ls -a --format '{{.Names}}')" \
    || error "Cannot inspect shared inference containers; check the Docker daemon and permissions."
  if [[ "${HARNESS_FORCE_REINSTALL:-}" == 1 && -z "${OPENSHELL_MODEL_REQUESTED:-}" && ! -f "$pending" ]] &&
     grep -Fxq "$HARNESS_IR_CONTAINER" <<<"$containers"; then
    # Same model, so only the containers are recreated; there is no model transition to preflight.
    ensure_inference_backend
  elif [[ -n "${OPENSHELL_MODEL_REQUESTED:-}" || -f "$pending" ]] ||
     ! grep -Fxq "$HARNESS_IR_CONTAINER" <<<"$containers"; then
    # Never reinterpret a partial/older installation as a fresh deployment.
    if [[ -z "${OPENSHELL_MODEL_REQUESTED:-}" && ! -f "$pending" ]] &&
       { grep -Fxq "$HARNESS_OVMS_CONTAINER" <<<"$containers" ||
       [[ -f "${HARNESS_MODELS_DIR}/config.json" ||
          -f "$(harness_state_root)/openshell-model" ||
          -d "$(harness_state_root)/openshell" ]]; }; then
      error "Shared inference is incomplete. Repair it explicitly with ./install.sh inference --runtime openshell --model <model>."
    fi
    openshell_preflight_model_update
    source="$(openshell_model_source)"
    atomic_write_file "$(ensure_state_dir)/openshell-model-pending.json" "$source"
    ensure_inference_backend
  fi
  openshell_validate_shared_inference
  if [[ -z "${HARNESS_LLM_ROUTER_ENDPOINT:-}" ]]; then
    openshell_validate_managed_backend
    model="${HARNESS_LLM_MODEL:-$(resolve_onboarding_model_hint)}"
    [[ -n "$model" && ! "$model" =~ [[:cntrl:]] ]] || error "Invalid OpenShell model selection."
  fi
  openshell_sync_models
  source="$(openshell_model_source)"
  atomic_write_file "$(ensure_state_dir)/openshell-model-source.json" "$source"
  atomic_write_file "$(harness_state_root)/openshell-model" \
    "${HARNESS_LLM_MODEL:-$(resolve_onboarding_model_hint)}"
  rm -f -- "$pending"
}

openshell_validate_recorded_ir_port() {
  local agent dir profile provider saved_port HARNESS_AGENT
  for agent in openclaw deepagents-code hermes; do
    HARNESS_AGENT="$agent"
    dir="$(openshell_profile_dir)"
    profile="$dir/profile.json"
    # Scoped removal archives the profile but keeps provider.json for audit;
    # only an active, validated profile should pin the shared inference port.
    [[ -e "$profile" || -L "$profile" ]] || continue
    openshell_load_profile
    provider="$dir/provider.json"
    [[ -f "$provider" ]] || continue
    load_openshell_node
    assert_state_path_safe "$provider"
    assert_owned_by_current_user "$provider"
    saved_port="$(node - "$provider" <<'JS'
const p = JSON.parse(require("node:fs").readFileSync(process.argv[2], "utf8"));
const matches = (p.endpoints || []).filter(e => e.host === "host.openshell.internal");
if (matches.length !== 1 || !Number.isInteger(matches[0].port))
  throw Error("Invalid saved inference provider endpoint");
console.log(matches[0].port);
JS
    )" || error "Could not read the saved OpenShell inference endpoint for ${agent}."
    [[ "$saved_port" == "$HARNESS_IR_PORT" ]] \
      || error "HARNESS_IR_PORT changed from ${saved_port} for an existing OpenShell sandbox; changing the port requires a complete OpenShell teardown and reinstall."
  done
}

openshell_preflight_model_update() {
  local agent HARNESS_AGENT
  for agent in openclaw deepagents-code hermes; do
    HARNESS_AGENT="$agent"
    [[ -f "$(openshell_profile_dir)/profile.json" ]] || continue
    openshell_load_profile
    if openshell_resource_exists sandbox; then
      openshell_assert_owned
      local phase
      phase="$(openshell sandbox get "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" -o json \
        | node -e 'let d="";process.stdin.on("data",x=>d+=x).on("end",()=>console.log(JSON.parse(d).phase))')" \
        || error "Cannot inspect sandbox before model update."
      if [[ "$phase" == Stopped ]]; then
        openshell sandbox start "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" \
          || error "Cannot resume stopped sandbox during model transition."
        openshell_wait_phase Ready
      fi
      openshell_agent_exec /usr/bin/test -f /opt/harness/model-config.mjs \
        || error "Sandbox ${OPENSHELL_NAME} predates restart-safe model updates. Upgrade its image before changing shared inference; no model change was made."
    fi
  done
}

openshell_wait_phase() {
  local expected="$1" phase attempt
  for attempt in {1..90}; do
    phase="$(openshell sandbox get "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" -o json \
      | node -e 'let d="";process.stdin.on("data",x=>d+=x).on("end",()=>console.log(JSON.parse(d).phase))')" \
      || error "Cannot read sandbox phase during model update."
    [[ "$phase" != "$expected" ]] || return 0
    sleep 2
  done
  error "Sandbox ${OPENSHELL_NAME} did not reach ${expected}; model transition retained for retry."
}

openshell_sync_models() {
  local agent model endpoint
  model="${HARNESS_LLM_MODEL:-$(resolve_onboarding_model_hint)}"
  endpoint="http://host.openshell.internal:${HARNESS_IR_PORT}/v1"
  for agent in openclaw deepagents-code hermes; do
    # CLI mutations hold the deployment lock before reaching this shared-
    # inference lock, then acquire agent locks in this fixed order.
    with_state_lock "openshell-${agent}" _openshell_sync_agent_model_locked \
      "$agent" "$model" "$endpoint"
  done
}

_openshell_sync_agent_model_locked() {
  local agent="$1" model="$2" endpoint="$3" dir profile HARNESS_AGENT
  HARNESS_AGENT="$agent"
  dir="$(openshell_profile_dir)"
  [[ -f "$dir/profile.json" ]] || return 0
  openshell_load_profile
  [[ "$OPENSHELL_MODEL" != "$model" ]] || return 0
  if openshell_resource_exists sandbox; then
    openshell_assert_owned
    openshell_agent_exec /usr/bin/test -f /opt/harness/model-config.mjs \
      || error "Sandbox ${OPENSHELL_NAME} needs a restart-safe image before its model can be changed."
    openshell_agent_exec /usr/local/bin/node --input-type=module - "$agent" "$model" "$endpoint" select \
      <"${SCRIPT_DIR}/openshell/model-config.mjs" \
      || error "Could not persist ${agent}'s model configuration; re-run install without --model."
    openshell sandbox stop "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" \
      || error "Could not stop ${agent} for its model update."
    openshell_wait_phase Stopped
    openshell sandbox start "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" \
      || error "Could not restart ${agent}; model transition retained for retry."
    openshell_wait_phase Ready
    openshell_agent_exec /usr/local/bin/node -e "$(cat <<'JS'
      const fs = require("node:fs");
      const [agent, model] = process.argv.slice(1);
      (async () => {
        for (let attempt = 0; attempt < 90; attempt++) {
          const s = JSON.parse(fs.readFileSync(`${process.env.HOME}/.harness-model.json`, "utf8"));
          if (s.model !== model) throw Error("Sandbox selection did not persist");
          if (s.applied === true) {
            if (agent === "openclaw") {
              const c = JSON.parse(fs.readFileSync(`${process.env.HOME}/.openclaw/openclaw.json`, "utf8"));
              if (c.agents?.defaults?.model?.primary !== `ovms/${model}` ||
                  c.models?.providers?.ovms?.models?.[0]?.id !== model)
                throw Error("OpenClaw did not apply its selected model after restart");
            }
            return;
          }
          await new Promise(resolve => setTimeout(resolve, 2000));
        }
        throw Error("Agent startup did not apply the selected model within 180 seconds");
      })().catch(error => { console.error(error.message); process.exitCode = 1; });
JS
    )" "$agent" "$model" || error "Agent model did not survive restart; pending transition retained."
  fi
  profile="$(node - "$dir/profile.json" "$model" <<'JS'
const fs = require("node:fs");
const p = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
p.model = process.argv[3];
console.log(JSON.stringify(p));
JS
  )" || error "Could not update ${agent}'s profile."
  atomic_write_file "$dir/profile.json" "$profile"
}

openshell_validate_managed_backend() {
  local records model
  records="$(docker inspect "$HARNESS_OVMS_CONTAINER" "$HARNESS_IR_CONTAINER")" \
    || error "Installer-managed OVMS/IR containers are unavailable."
  model="${HARNESS_LLM_MODEL:-$(resolve_onboarding_model_hint)}"
  node - "$HARNESS_OVMS_REST_PORT" "$HARNESS_BACKEND_NETWORK" "$model" "$records" <<'JS' \
    || error "Managed OVMS validation failed; repair shared inference explicitly."
const [port, network, model, input] = process.argv.slice(2);
async function validate() {
  const [ovms, ir] = JSON.parse(input);
  const bindings = ovms?.HostConfig?.PortBindings?.["8000/tcp"];
  if (!Array.isArray(bindings) || !bindings.length ||
      bindings.some(b => b.HostIp !== "127.0.0.1" || b.HostPort !== port))
    throw Error("OVMS must be published only on the expected host loopback port");
  if (!ovms.NetworkSettings?.Networks?.[network] || !ir?.NetworkSettings?.Networks?.[network])
    throw Error("OVMS and IR must share the configured private backend network");
  const r = await fetch(`http://127.0.0.1:${port}/v2/models/${encodeURIComponent(model)}/ready`,
    {signal: AbortSignal.timeout(10000)});
  if (!r.ok) throw Error(`OVMS model '${model}' is not ready (HTTP ${r.status})`);
}
validate().catch(e => { console.error(e.message); process.exitCode = 1; });
JS
}

openshell_profile_dir() {
  local agent
  agent="$(canonical_agent_name "${HARNESS_AGENT:-openclaw}")"
  case "$agent" in openclaw | deepagents-code | hermes) ;; *) error "Unsupported OpenShell agent: $agent" ;; esac
  printf '%s/openshell/%s' "$(harness_state_root)" "$agent"
}

openshell_policy_path() {
  case "$1" in
    openclaw) printf '%s/openshell/policy.yaml' "$SCRIPT_DIR" ;;
    deepagents-code | hermes) printf '%s/openshell/interactive-policy.yaml' "$SCRIPT_DIR" ;;
    *) error "Unsupported OpenShell agent: $1" ;;
  esac
}

ensure_openshell_cli() {
  if ! command_exists openshell; then
    command_exists apt-get || error "Automatic OpenShell provisioning currently requires Debian/Ubuntu. Install OpenShell ${HARNESS_OPENSHELL_VERSION} manually on other Linux distributions."
    local installer owned openshell_config_dir openshell_state_dir
    owned="$(harness_state_root)/openshell-owned"
    openshell_config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/openshell"
    openshell_state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/openshell"
    if [[ -e "$owned" || -L "$owned" ]]; then
      assert_state_path_safe "$owned"
      assert_owned_by_current_user "$owned"
      error "The AHI-owned OpenShell CLI is missing. Restore the existing installation before retrying; refusing to replace its gateway configuration."
    fi
    if [[ ! -f "$owned" ]]; then
      openshell_require_default_xdg_for_owned
      [[ ! -e "$openshell_config_dir" && ! -L "$openshell_config_dir" &&
         ! -e "$openshell_state_dir" && ! -L "$openshell_state_dir" ]] \
        || error "Existing OpenShell state found without its CLI. Restore that installation before continuing; refusing to adopt its data."
      [[ "${HARNESS_OPENSHELL_GATEWAY:-openshell}" == openshell ]] \
        || error "Fresh managed OpenShell setup uses the local 'openshell' gateway."
    fi
    installer="$(mktemp)"
    fetch_and_verify "https://raw.githubusercontent.com/ai-openshell/openshell/v${HARNESS_OPENSHELL_VERSION}/install.sh" \
      "$installer" "OpenShell installer" "$HARNESS_OPENSHELL_INSTALL_SHA256"
    assert_shell_script "$installer" "OpenShell installer"
    atomic_write_file "$(ensure_state_dir)/openshell-owned" "$HARNESS_OPENSHELL_VERSION"
    openshell_write_managed_gateway_pid_config
    OPENSHELL_VERSION="v${HARNESS_OPENSHELL_VERSION}" OPENSHELL_INSTALL_METHOD=deb \
      sh "$installer" || { rm -f "$installer"; error "OpenShell installation failed."; }
    rm -f "$installer"
  fi
  [[ "$(openshell --version)" == "openshell ${HARNESS_OPENSHELL_VERSION}" ]] \
    || error "OpenShell ${HARNESS_OPENSHELL_VERSION} is required; refusing to replace a different installed version."
  if [[ -f "$(harness_state_root)/openshell-owned" ]]; then
    openshell_require_default_xdg_for_owned
    assert_state_path_safe "$(harness_state_root)/openshell-owned"
    assert_owned_by_current_user "$(harness_state_root)/openshell-owned"
    [[ "$(cat "$(harness_state_root)/openshell-owned")" == "$HARNESS_OPENSHELL_VERSION" ]] \
      || error "Invalid OpenShell ownership record."
    systemctl --user daemon-reload || error "Could not reload the OpenShell user service."
    systemctl --user enable --now openshell-gateway.service \
      || error "Could not start the managed OpenShell gateway; ownership record retained for uninstall/retry."
    local gateways registered
    gateways="$(openshell gateway list -o json)" || error "Cannot inspect managed OpenShell gateway registration."
    registered="$(node -e '
      const gateways = JSON.parse(process.argv[1]);
      if (!Array.isArray(gateways)) throw Error("Invalid gateway list");
      const gateway = gateways.find(g => g.name === "openshell");
      if (gateway && (gateway.is_remote || gateway.type !== "local"))
        throw Error("Managed gateway must be local");
      console.log(gateway ? "present" : "absent");
    ' "$gateways")" || error "Invalid managed OpenShell gateway registration."
    if [[ "$registered" == absent ]]; then
      openshell gateway add https://127.0.0.1:17670 --local --name openshell \
        || error "Could not register managed OpenShell gateway; ownership record retained for retry."
    fi
  fi
  openshell_configure_managed_gateway_pid_limit
}

openshell_remove_owned_runtime() {
  local owned records gateways path processes kind containers
  owned="$(harness_state_root)/openshell-owned"
  [[ -e "$owned" || -L "$owned" ]] || {
    info "Preserving OpenShell CLI/gateway: not installed by this harness deployment."
    return 0
  }
  openshell_require_default_xdg_for_owned
  assert_state_path_safe "$owned"
  assert_owned_by_current_user "$owned"
  [[ "$(cat "$owned")" == "$HARNESS_OPENSHELL_VERSION" ]] \
    || error "Invalid OpenShell installation ownership record."
  local owned_gateway_config
  owned_gateway_config="$(openshell_owned_gateway_config_path)"
  [[ "$owned_gateway_config" == "$HOME/.config/openshell/gateway.toml" ]] \
    || error "Refusing to remove OpenShell data from the default XDG paths because the owned gateway config points elsewhere."
  if command_exists openshell; then
    [[ "$(openshell --version)" == "openshell ${HARNESS_OPENSHELL_VERSION}" ]] \
      || error "OpenShell was replaced since installation; refusing to purge a different version."
    load_openshell_node
    gateways="$(openshell gateway list -o json)" || error "Cannot inspect OpenShell gateways before removal."
    node -e '
      const g = JSON.parse(process.argv[1]);
      if (!Array.isArray(g) || g.some(x => x.name !== "openshell" || x.is_remote || x.type !== "local"))
        throw Error("Additional or remote gateways exist; refusing shared OpenShell removal");
    ' "$gateways" || error "OpenShell has non-installer gateway registrations."
    # Package/state removal is global, even when agent cleanup selected a workspace.
    for kind in sandbox provider; do
      records="$(openshell "$kind" list --all-workspaces -g openshell -o json)" \
        || error "Cannot check remaining OpenShell ${kind} resources."
      node -e '
        const d = JSON.parse(process.argv[1]), key = process.argv[2] === "sandbox" ? "sandboxes" : "providers";
        if (!Array.isArray(d[key]) || d[key].length || d.next_page_token)
          throw Error("Remaining or paginated OpenShell resources");
      ' "$records" "$kind" || error "OpenShell ${kind} resources remain; refusing to remove a shared gateway."
    done
    containers="$(docker container ls -a --format '{{.Names}}')" \
      || error "Cannot check for remaining OpenShell runtime containers."
    if grep -Eq '^openshell-.*--' <<<"$containers"; then
      error "OpenShell runtime containers remain, possibly in another workspace; refusing gateway/CLI removal."
    fi
    processes="$(ps -eo uid=,comm=)" || error "Cannot inspect other gateway users."
    if awk -v uid="$(id -u)" '$2 ~ /^openshell-gate/ && $1 != uid {found=1} END {exit !found}' <<<"$processes"; then
      error "Another account is running an OpenShell gateway; refusing system-wide package removal."
    fi
    require_sudo_or_fail "dpkg --purge openshell"
    systemctl --user disable --now openshell-gateway.service \
      || error "Could not stop the owned OpenShell gateway."
    if ! sudo dpkg --purge openshell; then
      if systemctl --user enable --now openshell-gateway.service; then
        error "Could not purge OpenShell; gateway was restarted and ownership record retained."
      fi
      error "Could not purge OpenShell and could not restart its gateway; ownership record retained. Manually run 'systemctl --user enable --now openshell-gateway.service' before retrying uninstall."
    fi
    systemctl --user daemon-reload || error "Could not reload user services after OpenShell removal."
    command_exists openshell && error "OpenShell CLI remains after package purge."
  fi
  for path in "$HOME/.config/openshell" "$HOME/.local/state/openshell"; do
    [[ ! -L "$path" ]] || error "Refusing symlinked OpenShell data: ${path}"
    assert_owned_by_current_user "$path"
    rm -rf -- "$path"
  done
  rm -f -- "$owned"
}

openshell_load_profile() {
  load_openshell_node
  local dir
  dir="$(openshell_profile_dir)"
  assert_state_path_safe "$dir/profile.json"
  assert_owned_by_current_user "$dir/profile.json"
  [[ -f "$dir/profile.json" ]] || error "No OpenShell profile for this agent. Install it first."
  local fields
  # Parse JSON as data rather than sourcing persisted state as shell code.
  fields="$(node - "$dir/profile.json" "$(canonical_agent_name "${HARNESS_AGENT:-openclaw}")" <<'JS'
const fs = require("node:fs");
const p = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const workspace = p.workspace === undefined ? "default" : p.workspace;
if (!/^[a-f0-9]{32}$/.test(p.owner) ||
    !/^ahi-[a-f0-9]{12}$/.test(p.name) ||
    !/^[a-zA-Z0-9_.-]+$/.test(p.gateway) ||
    p.agent !== process.argv[3] ||
    typeof p.model !== "string" || !p.model || /[\r\n]/.test(p.model) ||
    typeof workspace !== "string" || !workspace || /[\x00-\x1f]/.test(workspace))
  throw Error("Invalid OpenShell profile");
console.log([p.owner, p.name, p.gateway, p.model, workspace].join("\n"));
JS
  )" || error "Could not read the OpenShell ownership profile."
  mapfile -t _openshell_fields <<<"$fields"
  OPENSHELL_OWNER="${_openshell_fields[0]}"
  OPENSHELL_NAME="${_openshell_fields[1]}"
  OPENSHELL_GATEWAY="${_openshell_fields[2]}"
  OPENSHELL_MODEL="${_openshell_fields[3]}"
  OPENSHELL_WORKSPACE="${_openshell_fields[4]}"
  export OPENSHELL_WORKSPACE
}

openshell_resource_exists() {
  local kind="$1" records result
  records="$(openshell "$kind" list -g "$OPENSHELL_GATEWAY" -o json)" \
    || error "Cannot list OpenShell ${kind} resources; refusing to guess their state."
  # An incomplete list must not be mistaken for an absent resource during retries or cleanup.
  result="$(node -e '
    const fs = require("node:fs");
    const d = JSON.parse(fs.readFileSync(0, "utf8"));
    if (d.next_page_token) throw Error("Resource list is paginated; refusing an incomplete ownership check");
    const entries = d[process.argv[1] === "sandbox" ? "sandboxes" : "providers"];
    if (!Array.isArray(entries)) throw Error("Invalid OpenShell resource list");
    console.log(entries.some(x => x.name === process.argv[2]) ? "yes" : "no");
  ' "$kind" "$OPENSHELL_NAME" <<<"$records")" || error "Invalid OpenShell resource response."
  [[ "$result" == yes ]]
}

openshell_assert_owned() {
  local record
  # A matching name alone is insufficient authority to execute in or delete a sandbox.
  record="$(openshell sandbox get "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" -o json)" \
    || error "Cannot inspect sandbox '${OPENSHELL_NAME}'; no lifecycle action was attempted."
  node -e '
    const fs = require("node:fs");
    const d = JSON.parse(fs.readFileSync(0, "utf8"));
    if (d.labels?.["agent-harness.owner"] !== process.argv[1])
      throw Error("Sandbox ownership label does not match this installation");
  ' "$OPENSHELL_OWNER" <<<"$record" || error "Refusing to operate on an unowned sandbox."
}

openshell_validate_shared_inference() {
  local endpoint model
  [[ "$(resolve_bind_host)" == "127.0.0.1" ]] \
    || error "OpenShell mode requires HARNESS_BIND_HOST=127.0.0.1; inference must not be LAN-published."
  if [[ ! "$HARNESS_IR_PORT" =~ ^[1-9][0-9]{0,4}$ ]] || (( HARNESS_IR_PORT > 65535 )); then
    error "HARNESS_IR_PORT must be between 1 and 65535."
  fi
  # Validate the existing container's publication, not just the requested bind setting.
  local bindings
  bindings="$(docker inspect "$HARNESS_IR_CONTAINER" --format '{{json .HostConfig.PortBindings}}')" \
    || error "Shared IR container is not available. Run ./install.sh inference --model <model> first."
  node -e '
    const b = JSON.parse(process.argv[1])["8000/tcp"];
    if (!Array.isArray(b) || !b.length ||
        b.some(x => x.HostIp !== "127.0.0.1" || x.HostPort !== process.argv[2]))
      throw Error("IR must be published only on the expected host loopback port");
  ' "$bindings" "$HARNESS_IR_PORT" || error "Refusing non-loopback or mismatched IR publication."
  endpoint="http://127.0.0.1:${HARNESS_IR_PORT}/v1/models"
  model="${HARNESS_LLM_MODEL:-$(resolve_onboarding_model_hint)}"
  if ! node - "$endpoint" "$model" <<'JS'
const [url, model] = process.argv.slice(2);
fetch(url, {signal: AbortSignal.timeout(10000)})
  .then(async r => {
    if (!r.ok) throw Error(`IR returned HTTP ${r.status}`);
    const d = await r.json();
    if (!d.data?.some(m => m.id === model)) throw Error(`IR does not serve model '${model}'`);
  })
  .catch(e => { console.error(e.message); process.exitCode = 1; });
JS
  then
    error "Shared inference is unavailable. Run ./install.sh inference --model <model> first."
  fi
}

openshell_build_image() {
  local agent="$1" image="$2"
  shift 2
  local -a network_args=()
  case "${HARNESS_OPENSHELL_BUILD_NETWORK:-default}" in
    default) ;;
    host) network_args=(--network host) ;;
    *) error "HARNESS_OPENSHELL_BUILD_NETWORK must be default or host." ;;
  esac
  if [[ -n "${HARNESS_OPENSHELL_BUILD_CA_CERT:-}" ]]; then
    [[ -f "$HARNESS_OPENSHELL_BUILD_CA_CERT" && -r "$HARNESS_OPENSHELL_BUILD_CA_CERT" && ! -L "$HARNESS_OPENSHELL_BUILD_CA_CERT" ]] \
      || error "HARNESS_OPENSHELL_BUILD_CA_CERT must name a readable regular file, not a symlink."
    ca_args=(--secret "id=harness-build-ca,src=$HARNESS_OPENSHELL_BUILD_CA_CERT")
  fi
  docker build "${network_args[@]}" "${ca_args[@]}" --build-arg "HARNESS_AGENT=$agent" "$@" \
    --build-arg HTTP_PROXY --build-arg HTTPS_PROXY --build-arg http_proxy --build-arg https_proxy \
    -f "${SCRIPT_DIR}/openshell/Dockerfile" -t "$image" "$SCRIPT_DIR"
}

openshell_verify_effective_pid_limit() (
  local gateway="$1" image="$2" policy="$3" owner name record sandbox_id container limit attempted=0
  owner="$(node -e 'console.log(require("node:crypto").randomBytes(16).toString("hex"))')"
  name="ahi-pid-${owner:0:8}"
  cleanup_pid_probe() {
    local result=$? current
    trap - EXIT
    if [[ "$attempted" == 1 ]]; then
      if current="$(openshell sandbox get "$name" -g "$gateway" -o json < /dev/null)"; then
        if node -e '
          const d=JSON.parse(process.argv[1]);
          if(d.labels?.["agent-harness.pid-probe"]!==process.argv[2]) process.exit(1);
        ' "$current" "$owner"; then
          openshell sandbox delete "$name" -g "$gateway" < /dev/null || {
            printf 'Could not remove PID probe %s; inspect it before retrying.\n' "$name" >&2
            result=1
          }
        else
          printf 'Refusing to delete PID probe %s: ownership did not match.\n' "$name" >&2
          result=1
        fi
      else
        printf 'Could not inspect PID probe %s; check the gateway for a leftover probe before retrying.\n' "$name" >&2
        result=1
      fi
    fi
    exit "$result"
  }
  trap cleanup_pid_probe EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  attempted=1
  openshell sandbox create --name "$name" --from "$image" --policy "$policy" \
    --no-auto-providers --label "agent-harness.pid-probe=$owner" --detach -g "$gateway" \
    -- /usr/local/bin/node -e 'setInterval(()=>{},1000)' < /dev/null \
    || error "Could not create a disposable sandbox to verify the gateway PID limit."
  record="$(openshell sandbox get "$name" -g "$gateway" -o json < /dev/null)" \
    || error "Could not inspect the disposable PID probe sandbox."
  sandbox_id="$(node -e '
    const d=JSON.parse(process.argv[1]);
    if(d.labels?.["agent-harness.pid-probe"]!==process.argv[2]) throw Error("PID probe ownership mismatch");
    console.log(d.id);
  ' "$record" "$owner")" || error "Could not verify PID probe ownership."
  [[ "$sandbox_id" =~ ^[0-9a-f-]+$ ]] || error "Invalid PID probe sandbox ID."
  container="$(docker ps -q --filter "label=openshell.ai/sandbox-id=$sandbox_id" \
    --filter 'label=openshell.ai/isolation-role=sandbox')" \
    || error "Could not locate the PID probe container."
  [[ "$container" =~ ^[0-9a-f]+$ ]] || error "Expected exactly one PID probe container."
  limit="$(docker inspect "$container" --format '{{.HostConfig.PidsLimit}}')" \
    || error "Could not inspect the PID probe container limit."
  [[ "$limit" == 256 ]] \
    || error "The running OpenShell gateway created a sandbox with PID limit ${limit}, expected 256; reload its configuration before retrying."
  cleanup_pid_probe
)

openshell_verify_existing_pid_limit() (
  local gateway="$1" name="$2" record sandbox_id container limit
  record="$(openshell sandbox get "$name" -g "$gateway" -o json < /dev/null)" \
    || error "Could not inspect existing OpenShell sandbox ${name}."
  sandbox_id="$(node -e 'const d=JSON.parse(process.argv[1]); if (typeof d.id !== "string" || !/^[0-9a-f-]+$/.test(d.id)) throw Error("Invalid sandbox ID"); console.log(d.id)' "$record")" \
    || error "Could not identify existing OpenShell sandbox ${name}."
  container="$(docker ps -aq --filter "label=openshell.ai/sandbox-id=$sandbox_id" \
    --filter 'label=openshell.ai/isolation-role=sandbox')" \
    || error "Could not locate existing OpenShell sandbox container."
  [[ "$container" =~ ^[0-9a-f]+$ ]] \
    || error "Expected exactly one existing OpenShell sandbox container."
  limit="$(docker inspect "$container" --format '{{.HostConfig.PidsLimit}}')" \
    || error "Could not inspect existing OpenShell sandbox PID limit."
  [[ "$limit" == 256 ]] \
    || error "Existing sandbox PID limit is ${limit}, expected 256; back up and recreate this sandbox."
)

install_openshell_agent() {
  # Serialize one agent's provisioning without blocking installation of the other agent.
  with_state_lock "openshell-$(canonical_agent_name "${HARNESS_AGENT:-openclaw}")" _install_openshell_agent
}

_install_openshell_agent() {
  local agent dir gateway owner name model profile image workspace
  agent="$(canonical_agent_name "${HARNESS_AGENT:-openclaw}")"
  [[ "$(uname -s)" == Linux ]] || error "OpenShell mode currently supports Linux with Docker only."
  ensure_openshell_cli
  openshell_validate_shared_inference
  image="agent-harness-${agent}-openshell:local"
  dir="$(openshell_profile_dir)"
  assert_state_path_safe "$dir"
  ensure_state_dir >/dev/null
  (umask 077 && mkdir -p "$dir")
  assert_owned_by_current_user "$dir"
  # Reuse the recorded identity after partial failure; never replace an existing owned sandbox.
  if [[ -f "$dir/profile.json" ]]; then
    openshell_load_profile
    [[ "$OPENSHELL_MODEL" == "${HARNESS_LLM_MODEL:-$(resolve_onboarding_model_hint)}" ]] \
      || error "This profile uses model '${OPENSHELL_MODEL}'; refusing to change it implicitly."
    if openshell_resource_exists sandbox; then
      openshell_assert_owned
      openshell_verify_existing_pid_limit "$OPENSHELL_GATEWAY" "$OPENSHELL_NAME"
      ok "Owned OpenShell sandbox already exists: ${OPENSHELL_NAME}; not replacing its state."
      return
    fi
    info "Resuming provisioning from the recorded OpenShell identity."
    gateway="$OPENSHELL_GATEWAY"; name="$OPENSHELL_NAME"; owner="$OPENSHELL_OWNER"; model="$OPENSHELL_MODEL"
  else
    gateway="${HARNESS_OPENSHELL_GATEWAY:-openshell}"
    [[ "$gateway" =~ ^[a-zA-Z0-9_.-]+$ ]] || error "Invalid HARNESS_OPENSHELL_GATEWAY."
    workspace="${OPENSHELL_WORKSPACE:-default}"
    [[ -n "$workspace" && ! "$workspace" =~ [[:cntrl:]] ]] \
      || error "Invalid OPENSHELL_WORKSPACE."
    owner="$(node -e 'console.log(require("node:crypto").randomBytes(16).toString("hex"))')"
    # Keep the resource name within OpenShell's 19-character limit; retain the full owner in labels.
    name="ahi-${owner:0:12}"
    model="${HARNESS_LLM_MODEL:-$(resolve_onboarding_model_hint)}"
    profile="$(node -e 'console.log(JSON.stringify({owner:process.argv[1],name:process.argv[2],gateway:process.argv[3],agent:process.argv[4],model:process.argv[5],workspace:process.argv[6]}))' \
      "$owner" "$name" "$gateway" "$agent" "$model" "$workspace")"
    # Persist identity before remote resource creation so failures leave a recoverable record.
    atomic_write_file "$dir/profile.json" "$profile"
    openshell_load_profile
  fi
  openshell status -g "$gateway" || error "OpenShell gateway is not available."
  # The image reuses agents.sh's installers, so a Hermes pin override must
  # reach the build; validated here so a bad pair fails before the build.
  local -a pin_args=()
  if [[ "$agent" == hermes && -n "${HERMES_PIN_OVERRIDE:-}" ]]; then
    validate_hermes_pin
    pin_args=(--build-arg "HERMES_PINNED_COMMIT=$HERMES_PINNED_COMMIT" --build-arg "HERMES_PINNED_SHA256=$HERMES_PINNED_SHA256")
  fi
  if [[ "$agent" == hermes ]]; then
    # The default sandbox policy denies registry egress, so its telemetry plugin is installed into the image.
    local otel_ref="${HARNESS_HERMES_OTEL_REF:-}"
    if declare -F metrics_check_plugin_source >/dev/null; then
      HARNESS_HERMES_OTEL_PLUGIN="${HARNESS_HERMES_OTEL_PLUGIN:-hermes_otel}" metrics_check_plugin_source
      otel_ref="$(metrics_hermes_otel_ref)"
    fi
    pin_args+=(--build-arg "HERMES_OTEL_PLUGIN=${HARNESS_HERMES_OTEL_PLUGIN:-hermes_otel}"
      --build-arg "HERMES_OTEL_REF=${otel_ref}")
  fi
  openshell_build_image "$agent" "$image" "${pin_args[@]}" \
    || error "Could not build the ${agent} sandbox image. Ownership record retained at ${dir}."
  openshell_verify_effective_pid_limit "$gateway" "$image" "$(openshell_policy_path "$agent")"
  local provider policy
  local -a agent_env
  agent_env=(--env "HARNESS_AGENT=$agent" --env "HARNESS_SANDBOX_MODEL=$model"
    --env "HERMES_HOME=/home/node/.hermes"
    --env "HARNESS_SANDBOX_ENDPOINT=http://host.openshell.internal:${HARNESS_IR_PORT}/v1")
  if [[ "$agent" == deepagents-code ]]; then
    # OpenShell 0.1.5 denies LangGraph's gRPC bind to IPv4-mapped loopback (::ffff:127.0.0.1); remove when fixed upstream.
    agent_env+=(--env "DEEPAGENTS_CODE_NO_UPDATE_CHECK=1"
      --env "FF_INMEM_CORE=false" --env "PYTHON_GRPC_BIND_HOST=::1")
  else
    agent_env+=(--env "OPENAI_API_KEY=not-needed")
  fi
  # OpenShell's host-service alias reaches loopback IR without exposing it on a LAN interface.
  # Allow only the agent clients that need to reach the shared inference endpoint.
  provider="$(node - "$name" "$HARNESS_IR_PORT" <<'JS'
const [id, port] = process.argv.slice(2);
console.log(JSON.stringify({
  id, display_name: "Agent Harness shared inference", category: "inference",
  inference_capable: true, credentials: [],
  endpoints: [{host: "host.openshell.internal", port: Number(port), protocol: "rest",
    access: "read-write", enforcement: "enforce"}],
  binaries: ["/usr/bin/curl", "/usr/local/bin/node",
    "/home/node/.hermes/tools/python-*/bin/python*",
    "/home/node/.local/bin/dcode",
    "/home/node/.local/share/uv/tools/deepagents-code/bin/python*",
    "/home/node/.local/share/uv/python/cpython-*/bin/python*"]
}));
JS
  )"
  atomic_write_file "$dir/provider.json" "$provider"
  openshell profile lint -f "$dir/provider.json" -g "$gateway"
  if ! openshell_resource_exists provider; then
    openshell profile import -f "$dir/provider.json" -g "$gateway"
    openshell provider create --name "$name" --type "$name" -g "$gateway"
  fi
  policy="$(openshell_policy_path "$agent")"
  openshell sandbox create --name "$name" --from "$image" --provider "$name" \
    --policy "$policy" \
    --label "agent-harness.owner=$owner" --label "agent-harness.agent=$agent" \
    "${agent_env[@]}" \
    --detach -g "$gateway" -- /usr/local/bin/harness-agent-start \
    || error "Sandbox creation failed. Profile retained at ${dir}; inspect it before retrying."
  openshell_assert_owned
  ok "$(agent_display_name "$agent") provisioned in OpenShell sandbox ${name}."
}

openshell_agent_exec() {
  local -a tty_args=()
  if [[ "${1:-}" == --tty ]]; then
    tty_args+=(--tty)
    shift
  fi
  openshell_load_profile
  openshell_assert_owned
  # Login-shell initialization can replace the image PATH; callers use explicit CLI paths.
  openshell sandbox exec --name "$OPENSHELL_NAME" --no-login-shell "${tty_args[@]}" \
    -g "$OPENSHELL_GATEWAY" -- "$@"
}

# The helpers below act on the sandbox selected by openshell_load_profile.
openshell_sandbox_phase() {
  openshell sandbox get "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" -o json \
    | node -e 'let d="";process.stdin.on("data",x=>d+=x).on("end",()=>console.log(JSON.parse(d).phase))'
}

openshell_ensure_ready() {
  local phase
  phase="$(openshell_sandbox_phase)" || error "Cannot inspect sandbox ${OPENSHELL_NAME}."
  if [[ "$phase" == Stopped ]]; then
    openshell sandbox start "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" \
      || error "Cannot resume stopped sandbox ${OPENSHELL_NAME}."
  fi
  openshell_wait_phase Ready
}

openshell_restart_sandbox() {
  openshell sandbox stop "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" \
    || error "Could not stop sandbox ${OPENSHELL_NAME}."
  openshell_wait_phase Stopped
  openshell sandbox start "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" \
    || error "Could not restart sandbox ${OPENSHELL_NAME}."
  openshell_wait_phase Ready
}

# openshell_allow_otlp_post <rule-name> <host> <port> <path> <binary>... -- lets just
# these binaries POST to one path on one host:port. The rule is hot-loaded;
# replacing it first drops a host, port or path from an earlier configuration.
# The endpoint is added read-only and its GET/HEAD/OPTIONS are then denied (deny wins),
# so the only request left is the allowed POST. A failure after the first call removes the rule.
openshell_allow_otlp_post() {
  local rule="$1" host="$2" port="$3" path="$4" binary method spec
  shift 4
  local -a bin_args=() deny_args=()
  [[ "$rule" =~ ^[a-z][a-z0-9_]*$ ]] || error "Invalid OpenShell policy rule name."
  [[ "$port" =~ ^[1-9][0-9]{0,4}$ ]] || error "Invalid sandbox egress port: ${port}"
  (( port <= 65535 )) || error "Invalid sandbox egress port: ${port}"
  [[ "$host" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || error "Invalid sandbox egress host."
  [[ "$path" =~ ^/[A-Za-z0-9._~%/-]*$ ]] || error "Invalid sandbox egress path: ${path}"
  (( $# )) || error "No sandbox binaries given for the egress rule."
  for binary in "$@"; do
    [[ "$binary" == /* && ! "$binary" =~ [[:space:]] ]] || error "Invalid sandbox binary: ${binary}"
    bin_args+=(--binary "$binary")
  done
  spec="${host}:${port}"
  for method in GET HEAD OPTIONS; do
    deny_args+=(--add-deny "${spec}:${method}:/" --add-deny "${spec}:${method}:/**")
  done
  openshell policy update "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" --remove-rule "$rule" --wait >/dev/null 2>&1 || true
  openshell policy update "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" --rule-name "$rule" "${bin_args[@]}" \
    --add-endpoint "${spec}:read-only:rest:enforce" --wait \
    || error "Could not allow sandbox egress to ${spec}."
  openshell policy update "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" --rule-name "$rule" "${bin_args[@]}" \
    --add-allow "${spec}:POST:${path}" "${deny_args[@]}" --wait \
    || { openshell policy update "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" --remove-rule "$rule" --wait >/dev/null 2>&1 || true
         error "Could not restrict sandbox egress to POST ${spec}${path}; the rule was removed."; }
}

openshell_remove_policy_rule() {
  local rule="$1" policy
  [[ "$rule" =~ ^[a-z][a-z0-9_]*$ ]] || error "Invalid OpenShell policy rule name."
  openshell policy update "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" --remove-rule "$rule" --wait >/dev/null 2>&1 && return 0
  # A rule that is already gone is the state wanted, but only a successful policy read can show that.
  policy="$(openshell policy get "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" --full 2>/dev/null)" \
    || error "Could not remove sandbox egress rule ${rule}, or read the policy to confirm it is gone."
  if grep -Eq "^[[:space:]]*${rule}:" <<<"$policy"; then
    error "Could not remove sandbox egress rule ${rule}."
  fi
}

# Resets the harness telemetry state after a sandbox is deleted, so it is not
# reported as enabled for a sandbox that no longer exists.
openshell_forget_harness_telemetry() {
  ! declare -F metrics_openshell_sandbox_removed >/dev/null || metrics_openshell_sandbox_removed "$1"
}

openshell_wait_agent_config() {
  local model attempt
  model="${OPENSHELL_MODEL:-${HARNESS_LLM_MODEL:-$(resolve_onboarding_model_hint)}}"
  for attempt in {1..90}; do
    if openshell_agent_exec /usr/local/bin/node -e "$(cat <<'JS'
      const fs = require("node:fs");
      const model = process.argv[1];
      const agent = process.env.HARNESS_AGENT;
      const home = process.env.HOME;
      const stateFile = `${home}/.harness-model.json`;
      const endpoint = process.env.HARNESS_SANDBOX_ENDPOINT;
      const hasState = fs.existsSync(stateFile);
      if (hasState) {
        const state = JSON.parse(fs.readFileSync(stateFile, "utf8"));
        if (state.model !== model || state.applied !== true) process.exit(1);
      }
      if (agent === "openclaw") {
        const config = JSON.parse(fs.readFileSync(`${home}/.openclaw/openclaw.json`, "utf8"));
        if (config.agents?.defaults?.model?.primary !== `ovms/${model}` ||
            config.models?.providers?.ovms?.models?.[0]?.id !== model) process.exit(1);
      } else if (!hasState) {
        const configFile = agent === "hermes" ? `${home}/.hermes/config.yaml` : `${home}/.deepagents/config.toml`;
        const config = fs.readFileSync(configFile, "utf8");
        const legacyModel = agent === "hermes" ? model : `openai:${model}`;
        if (!config.includes(legacyModel) || !config.includes(endpoint)) process.exit(1);
      }
JS
    )" "$model" >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  error "Agent model configuration did not become ready for ${OPENSHELL_NAME}."
}

openshell_print_dcode_output() {
  local output
  output="$(printf '%s' "$1" | sed -E 's#(https?://)[^/@[:space:]]+@#\1[REDACTED]@#g')"
  printf '%s\n' "${output:0:8192}"
  if (( ${#output} > 8192 )); then
    printf '[output truncated after 8192 characters]\n'
  fi
}

onboard_openshell_agent() {
  openshell_load_profile
  openshell_assert_owned
  openshell_wait_phase Ready
  openshell_wait_agent_config
  openshell_agent_exec /usr/bin/curl --fail --silent --show-error --max-time 20 \
    "http://host.openshell.internal:${HARNESS_IR_PORT}/v1/models" \
    || error "Sandbox cannot reach the shared Inference Router."
  ok "Sandbox inference connectivity verified (not a tool-use acceptance test)."
  if [[ "$(canonical_agent_name "${HARNESS_AGENT:-openclaw}")" == openclaw ]]; then
    local response
    response="$(openshell_agent_exec /home/node/.local/bin/openclaw infer model run \
      --prompt "Say hello." --model "ovms/${OPENSHELL_MODEL}" --thinking off --json)" \
      || error "Sandboxed OpenClaw inference failed."
    node -e '
      const fs = require("node:fs");
      const d = JSON.parse(fs.readFileSync(0, "utf8"));
      if (!d.ok || !d.outputs?.some(x => x.text?.trim())) throw Error("OpenClaw returned no successful inference output");
    ' <<<"$response" || error "OpenClaw inference response did not validate."
    ok "Sandboxed OpenClaw inference passed."
  else
    if [[ "$(canonical_agent_name "${HARNESS_AGENT:-openclaw}")" == hermes ]]; then
      openshell_agent_exec /home/node/.local/bin/hermes --version \
        || error "Sandboxed Hermes CLI did not start."
      local hermes_response
      hermes_response="$(openshell_agent_exec /home/node/.local/bin/hermes \
        -z "Say hello briefly. Do not use any tools.")" \
        || error "Sandboxed Hermes inference failed."
      [[ -n "${hermes_response//[[:space:]]/}" ]] \
        || error "Sandboxed Hermes returned no inference output."
      printf '%s\n' "$hermes_response"
      ok "Sandboxed Hermes inference returned output; verify task effects separately."
    else
      local dcode_response dcode_rc=0
      local -a dcode_command=(
        /usr/bin/env
        -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy -u ALL_PROXY -u all_proxy
        HARNESS_DCODE_API_KEY=not-needed DEEPAGENTS_CODE_NO_UPDATE_CHECK=1
        /home/node/.local/bin/dcode -n "Say hello briefly. Do not use any tools."
        --model "openai:${OPENSHELL_MODEL}" --no-interpreter
      )
      if dcode_response="$(openshell_agent_exec "${dcode_command[@]}" 2>&1)"; then
        :
      else
        dcode_rc=$?
      fi
      if ((dcode_rc != 0)); then
        openshell_print_dcode_output "$dcode_response" >&2
        error "Sandboxed Deep Agents Code inference failed (exit ${dcode_rc})."
      fi
      if [[ -z "${dcode_response//[[:space:]]/}" ]] || grep -q '^\[ERROR\]' <<<"$dcode_response"; then
        error "Sandboxed Deep Agents Code returned no successful inference output."
      fi
      openshell_print_dcode_output "$dcode_response"
      ok "Sandboxed Deep Agents Code inference returned output; verify task effects separately."
    fi
  fi
}

status_openshell_agent() {
  openshell_load_profile
  openshell_assert_owned
  openshell sandbox get "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY"
}

connect_openshell_agent() {
  local agent
  agent="$(canonical_agent_name "${HARNESS_AGENT:-openclaw}")"
  case "$agent" in
    openclaw) openshell_agent_exec /home/node/.local/bin/openclaw tui ;;
    deepagents-code)
      openshell_agent_exec --tty /usr/bin/env \
        -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy -u ALL_PROXY -u all_proxy \
        HARNESS_DCODE_API_KEY=not-needed DEEPAGENTS_CODE_NO_UPDATE_CHECK=1 DEEPAGENTS_CODE_ONBOARDING=0 \
        /home/node/.local/bin/dcode --no-interpreter
      ;;
    hermes) openshell_agent_exec /home/node/.local/bin/hermes ;;
  esac
}

remove_openshell_agent() {
  local agent
  agent="$(canonical_agent_name "${HARNESS_AGENT:-openclaw}")"
  with_state_lock "openshell-${agent}" _remove_openshell_agent_locked
}

_remove_openshell_agent_locked() {
  openshell_load_profile
  if openshell_resource_exists sandbox; then
    openshell_assert_owned
    openshell sandbox delete "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" \
      || error "Could not request sandbox removal; ownership record retained."
    # Deletion is asynchronous; keep its provider and ownership record until cleanup completes.
    local attempt
    for ((attempt = 0; attempt < 30; attempt++)); do
      openshell_resource_exists sandbox || break
      sleep 1
    done
    if openshell_resource_exists sandbox; then
      error "Sandbox cleanup is pending; profile retained. Re-run uninstall after cleanup completes."
    fi
  fi
  if openshell_resource_exists provider; then
    openshell provider delete "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY"
  fi
  local profiles profile_present
  profiles="$(openshell profile list --type provider -o json -g "$OPENSHELL_GATEWAY")" \
    || error "Could not inspect OpenShell provider profiles; ownership record retained."
  profile_present="$(node -e '
    const profiles = JSON.parse(process.argv[1]);
    if (!Array.isArray(profiles)) throw Error("Invalid provider profile list");
    console.log(profiles.some(profile => profile.name === process.argv[2]) ? "present" : "absent");
  ' "$profiles" "$OPENSHELL_NAME")" \
    || error "Could not validate OpenShell provider profiles; ownership record retained."
  if [[ "$profile_present" == present ]]; then
    openshell profile delete "$OPENSHELL_NAME" -g "$OPENSHELL_GATEWAY" \
      || error "Could not delete OpenShell provider profile; ownership record retained."
  fi
  local dir
  dir="$(openshell_profile_dir)"
  # Only active profile.json records block host uninstall; preserve the removed identity for audit.
  mv -- "$dir/profile.json" "$dir/removed-profile.json"
  openshell_forget_harness_telemetry "$(canonical_agent_name "${HARNESS_AGENT:-openclaw}")"
  info "Owned sandbox/provider removed. Shared inference, host agents and OpenShell gateway were not removed."
  info "Ownership record retained at ${dir}/removed-profile.json."
}
