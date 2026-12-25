# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# shellcheck shell=bash
# Deployment profiles: --config FILE loads install settings from a plain
# KEY=VALUE file, so one saved configuration can drive any number of hosts.
#
# Depends only on colors.sh (error/info). It must run before the other
# libraries are sourced: they fix their defaults from the environment at
# source time, and several record whether a variable was set (*_WAS_SET).
#
# Format (version 1): `version=1`, then KEY=VALUE lines. Files are parsed as
# data and never sourced. Values are literal: nothing is expanded, so a value
# cannot contain `$` or a backtick. Quote values that contain spaces ("..." or
# '...'). An empty value removes a key set by an earlier file.
# Precedence: command-line flag > environment > later --config file >
# earlier --config file > built-in default.

HARNESS_CONFIG_VERSION=1

# Settings a profile may carry. Secrets, installer-source overrides and every
# *_ALLOW_UNVERIFIED_* switch are deliberately absent and stay environment-only.
_HARNESS_CONFIG_KEYS=" \
HARNESS_AGENT HARNESS_RUNTIME HARNESS_OPENSHELL_GATEWAY \
NON_INTERACTIVE SKIP_GPU_CHECK SKIP_BASE SKIP_DOCKER SKIP_NODEJS SKIP_PYTHON \
HARNESS_HF_MODEL HARNESS_LLM_MODEL HARNESS_MODEL_HUB HARNESS_MODEL_TYPE \
HARNESS_MODEL_PRECISION HARNESS_MODEL_DEVICE HARNESS_MODEL_CONFIG_JSON \
HARNESS_MODEL_DOWNLOAD_REVISION HARNESS_HF_MODEL_REVISION HARNESS_MODEL_PLUGINS \
HARNESS_OVMS_EXPORTER \
HARNESS_LLM_PROVIDER HARNESS_LLM_ROUTER_ENDPOINT HARNESS_OVMS_IMAGE \
HARNESS_OVMS_EXPORT_IMAGE HARNESS_OVMS_REST_PORT HARNESS_OVMS_CONTAINER \
HARNESS_OVMS_EXTRA_ARGS HARNESS_MODELS_DIR HARNESS_BACKEND_NETWORK \
HARNESS_IR_IMAGE HARNESS_IR_CONTAINER HARNESS_IR_PORT HARNESS_IR_WORKSPACE_DIR \
HARNESS_IR_PROVIDER_TYPE HARNESS_IR_ROUTING_POLICY \
HARNESS_ADVERTISED_HOST HARNESS_BIND_HOST \
HARNESS_STATE_DIRNAME HARNESS_SHIM_DIR \
HARNESS_JAEGER_IMAGE HARNESS_JAEGER_CONTAINER HARNESS_JAEGER_UI_PORT \
HARNESS_JAEGER_OTLP_PORT HARNESS_OTLP_RECEIVER_PORT \
HARNESS_IR_TELEMETRY_MAX_BYTES HARNESS_IR_TELEMETRY_FILE_MODE \
HARNESS_OBS_ENABLE HARNESS_OBS_TARGET HARNESS_OBS_BACKEND HARNESS_OBS_ENDPOINT HARNESS_OBS_CONTENT \
MIN_NODE_VERSION HARNESS_NODE_VERSION \
HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY http_proxy https_proxy all_proxy no_proxy "

# Their consumers test for "1" or for any non-empty value, so SKIP_DOCKER=0
# would silently mean "skip"; a profile may only say 1.
_HARNESS_CONFIG_FLAG_KEYS=" NON_INTERACTIVE SKIP_GPU_CHECK SKIP_BASE SKIP_DOCKER SKIP_NODEJS SKIP_PYTHON HARNESS_OBS_ENABLE "

declare -gA _HARNESS_CONFIG_VALUES=()
declare -gA _HARNESS_CONFIG_SOURCES=()

# _harness_config_check_file FILE -- refuses anything but a small regular file
# owned by this user (or root) that other users cannot modify.
_harness_config_check_file() {
  local file="$1" mode owner size
  [[ -e "$file" || -L "$file" ]] || error "Profile not found: ${file}"
  [[ ! -L "$file" ]] || error "Refusing profile ${file}: it is a symlink."
  [[ -f "$file" && -r "$file" ]] || error "Profile ${file} is not a readable regular file."
  mode="$(stat -c %a -- "$file" 2>/dev/null)" || error "Could not read the permissions of profile ${file}."
  if ((8#$mode & 2)); then
    error "Refusing profile ${file}: it is world-writable (mode ${mode})."
  fi
  owner="$(stat -c %u -- "$file" 2>/dev/null)" || error "Could not read the owner of profile ${file}."
  [[ "$owner" == "$(id -u)" || "$owner" == 0 ]] \
    || error "Refusing profile ${file}: it is owned by another user."
  size="$(wc -c <"$file")"
  if ((size > 65536)); then
    error "Refusing profile ${file}: larger than 64 KiB."
  fi
}

# _harness_config_parse_file FILE -- validates FILE strictly and merges its
# settings into _HARNESS_CONFIG_VALUES (a later file wins over an earlier one).
_harness_config_parse_file() {
  local file="$1" line key value lineno=0 version=""
  local dq_re='^"([^"]*)"$' sq_re="^'([^']*)'\$"
  local url_cred_re=$'://[^/@[:space:]"\']*@'
  local -A seen=()
  _harness_config_check_file "$file"
  while IFS= read -r line || [[ -n "$line" ]]; do
    lineno=$((lineno + 1))
    line="${line%$'\r'}"
    if [[ "$line" =~ ^[[:space:]]*(#.*)?$ ]]; then
      continue
    fi
    [[ "$line" =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] \
      || error "${file}:${lineno}: expected KEY=VALUE with no spaces around '='."
    key="${BASH_REMATCH[1]}"
    value="${BASH_REMATCH[2]}"
    [[ -z "${seen[$key]:-}" ]] || error "${file}:${lineno}: duplicate key ${key}."
    seen[$key]=1

    if [[ "$value" =~ $dq_re ]]; then
      value="${BASH_REMATCH[1]}"
    elif [[ "$value" =~ $sq_re ]]; then
      value="${BASH_REMATCH[1]}"
    elif [[ "$value" == *[[:space:]]* || "$value" == *'"'* || "$value" == *"'"* ]]; then
      error "${file}:${lineno}: ${key}: quote a value that contains spaces or quotes (\"...\" or '...')."
    fi

    if [[ "$key" == version ]]; then
      [[ "$value" == "$HARNESS_CONFIG_VERSION" ]] \
        || error "${file}:${lineno}: unsupported profile version '${value}' (this installer reads version ${HARNESS_CONFIG_VERSION})."
      version="$value"
      continue
    fi
    case "${key^^}" in
      *TOKEN* | *SECRET* | *PASSWORD* | *PASSWD* | *API_KEY* | *APIKEY* | *CREDENTIAL*)
        error "${file}:${lineno}: ${key} looks like a secret. Profiles are meant to be shared; set it in the environment instead." ;;
    esac
    [[ "$_HARNESS_CONFIG_KEYS" == *" ${key} "* ]] \
      || error "${file}:${lineno}: ${key} is not a profile setting (see ./install.sh --help)."
    if [[ "$value" == *[[:cntrl:]]* || "$value" == *'$'* || "$value" == *'`'* ]]; then
      error "${file}:${lineno}: ${key}: control characters, '\$' and backticks are not allowed (values are literal; nothing is expanded)."
    fi
    if [[ "$value" =~ $url_cred_re ]]; then
      error "${file}:${lineno}: ${key} embeds credentials in a URL. Profiles are meant to be shared; keep credentials out of them."
    fi
    if [[ -n "$value" && "$_HARNESS_CONFIG_FLAG_KEYS" == *" ${key} "* && "$value" != 1 ]]; then
      error "${file}:${lineno}: ${key} must be 1 (or empty / left out)."
    fi

    if [[ -z "$value" ]]; then
      unset "_HARNESS_CONFIG_VALUES[$key]" "_HARNESS_CONFIG_SOURCES[$key]"
    else
      _HARNESS_CONFIG_VALUES[$key]="$value"
      _HARNESS_CONFIG_SOURCES[$key]="$file"
    fi
  done <"$file"
  [[ -n "$version" ]] || error "${file}: missing the required line 'version=${HARNESS_CONFIG_VERSION}'."
}

# harness_config_apply ARGS... -- finds every --config FILE (and --print-config)
# in the installer's arguments and exports the profile settings that the
# environment does not already define. Call it before sourcing the other
# libraries. With --print-config it lists the effective settings and exits.
harness_config_apply() {
  local -a args=("$@") files=() keys=() applied=() overridden=()
  local n=$# i=0 print=0 file key opts="${HARNESS_MODEL_OPTS_GIVEN:-}" opt
  while ((i < n)); do
    case "${args[i]}" in
      --help | -h) return 0 ;;
      --config)
        [[ -n "${args[i + 1]:-}" ]] || error "--config requires a profile file path."
        files+=("${args[i + 1]}")
        i=$((i + 1)) ;;
      --print-config) print=1 ;;
    esac
    i=$((i + 1))
  done
  if ((${#files[@]} == 0)); then
    if ((print)); then
      info "No --config file given; nothing to print."
      exit 0
    fi
    return 0
  fi

  for file in "${files[@]}"; do
    _harness_config_parse_file "$file"
  done
  if ((${#_HARNESS_CONFIG_VALUES[@]} > 0)); then
    mapfile -t keys < <(printf '%s\n' "${!_HARNESS_CONFIG_VALUES[@]}" | LC_ALL=C sort)
  fi

  if ((print)); then
    for key in "${keys[@]}"; do
      if [[ -n "${!key+x}" ]]; then
        printf '%s=%s  # %s (the environment overrides it)\n' "$key" "${_HARNESS_CONFIG_VALUES[$key]}" "${_HARNESS_CONFIG_SOURCES[$key]}"
      else
        printf '%s=%s  # %s\n' "$key" "${_HARNESS_CONFIG_VALUES[$key]}" "${_HARNESS_CONFIG_SOURCES[$key]}"
      fi
    done
    exit 0
  fi

  for key in "${keys[@]}"; do
    if [[ -n "${!key+x}" ]]; then
      overridden+=("$key")
      continue
    fi
    export "${key}=${_HARNESS_CONFIG_VALUES[$key]}"
    applied+=("$key")
    # openvino.sh warns about model options the chosen exporter ignores, but
    # only for those it is told were given explicitly.
    case "$key" in
      HARNESS_MODEL_CONFIG_JSON) opt=config ;;
      HARNESS_MODEL_DOWNLOAD_REVISION | HARNESS_HF_MODEL_REVISION) opt=revision ;;
      HARNESS_MODEL_TYPE) opt="type" ;;
      HARNESS_MODEL_PRECISION) opt=precision ;;
      HARNESS_MODEL_DEVICE) opt=device ;;
      *) opt="" ;;
    esac
    if [[ -n "$opt" && " $opts " != *" $opt "* ]]; then
      opts+=" $opt"
    fi
  done
  if [[ -n "$opts" ]]; then
    export HARNESS_MODEL_OPTS_GIVEN="$opts"
  fi
  info "Loaded ${#applied[@]} setting(s) from: ${files[*]}"
  if ((${#overridden[@]} > 0)); then
    info "Already set in the environment, so kept as is: ${overridden[*]}"
  fi
}
