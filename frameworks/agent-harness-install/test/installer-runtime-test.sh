#!/usr/bin/env bash
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
. "$SCRIPT_DIR/scripts/install.sh"
. "$SCRIPT_DIR/test/openshell-test-lib.sh"
TEST_ROOT="$(mktemp -d)"
trap 'rm -f -- "$TEST_LOG"; rm -rf -- "$TEST_ROOT"' EXIT

fixture() {
  export HOME TMPDIR
  HOME="$(mktemp -d "$TEST_ROOT/home.XXXXXX")"
  TMPDIR="$HOME/tmp"
  mkdir -p "$TMPDIR"
  HARNESS_STATE_DIRNAME=.harness-test
  HARNESS_MODELS_DIR="$HOME/models"
  HARNESS_SHIM_DIR="$HOME/bin"
  ACTIONS="$HOME/actions"
  : >"$ACTIONS"
  # Never allow these tests to fall through to real host lifecycle commands.
  docker() { printf 'unexpected docker: %s\n' "$*" >&2; return 98; }
  sudo() { printf 'unexpected sudo: %s\n' "$*" >&2; return 98; }
  openshell() { printf 'unexpected openshell: %s\n' "$*" >&2; return 98; }
}

profile_deferred_path() {
  fixture
  SHELL=/bin/bash
  ensure_local_bin_in_profile
  ensure_local_bin_in_profile
  [[ "$(grep -c '^export PATH=' "$HOME/.bashrc")" == 1 ]]
  grep -Fq '$PATH' "$HOME/.bashrc"
  local result
  result="$(PATH=/usr/bin:/bin bash --noprofile --norc -c '. "$HOME/.bashrc"; printf "%s" "$PATH"')"
  [[ "$result" == "$HARNESS_SHIM_DIR:/usr/bin:/bin" ]]
}

nvm_runtime_source() {
  fixture
  NVM_DIR="$HOME/nvm"
  ensure_nvm_loaded
  mkdir -p "$NVM_DIR"
  printf 'export HARNESS_NVM_FIXTURE=loaded\n' >"$NVM_DIR/nvm.sh"
  ensure_nvm_loaded
  [[ "$HARNESS_NVM_FIXTURE" == loaded ]]
}

bootstrap_cleanup() {
  local payload_status="$1"
  fixture
  local repo="$HOME/payload" standalone="$HOME/standalone" status
  mkdir -p "$repo/scripts/lib" "$standalone"
  printf '#!/bin/bash\nprintf "%%s" "$PWD" >"$HOME/payload-ran"\nexit %s\n' "$payload_status" >"$repo/scripts/install.sh"
  git -C "$repo" init -q
  git -C "$repo" add .
  git -C "$repo" -c user.name=Fixture -c user.email=fixture@example.invalid commit -qm fixture
  cp "$SCRIPT_DIR/install.sh" "$standalone/install.sh"
  # A local repository and disposable TMPDIR exercise the real bootstrap without network/install.
  set +e
  HARNESS_INSTALL_REPO="$repo" HARNESS_INSTALL_REF=HEAD \
    bash "$standalone/install.sh" >"$HOME/bootstrap.log" 2>&1
  status=$?
  set -e
  [[ "$status" == "$payload_status" ]]
  [[ -f "$HOME/payload-ran" ]]
  [[ -z "$(find "$TMPDIR" -mindepth 1 -print -quit)" ]]
}

bind_guard() {
  local component="$1" resolution="$2"
  fixture
  ensure_inference_router_image() { :; }
  ensure_backend_network() { :; }
  write_inference_router_config() { :; }
  ensure_ovms_config() { :; }
  intel_gpu_docker_device_args() { :; }
  intel_gpu_docker_group_add_args() { :; }
  docker_proxy_env_args_into() { :; }
  wait_for_inference_router_ready() { :; }
  HARNESS_LLM_ROUTER_ENDPOINT=""
  HARNESS_OVMS_EXTRA_ARGS=""
  docker() {
    case "$1" in
      inspect) return 1 ;;
      run) printf '%s\n' "$@" >>"$ACTIONS" ;;
      *) return 98 ;;
    esac
  }
  resolve_bind_host() {
    case "$resolution" in
      failure) printf '127.0.0.1'; return 1 ;;
      empty) return 0 ;;
      valid) printf '127.0.0.1' ;;
    esac
  }
  local target=ensure_inference_router
  [[ "$component" != ovms ]] || target=ensure_openvino_model_server
  if [[ "$resolution" == valid ]]; then
    "$target"
    grep -Eq '^127\.0\.0\.1:[0-9]+:8000$' "$ACTIONS"
  else
    expect_failure 'Could not resolve the address' "$target"
    [[ ! -s "$ACTIONS" ]]
  fi
}

port_guard() {
  local port="$1"
  fixture
  HARNESS_IR_PORT="$port"
  resolve_bind_host() { printf '127.0.0.1'; }
  docker() { printf 'docker reached\n' >>"$ACTIONS"; return 98; }
  expect_failure 'HARNESS_IR_PORT must be between' openshell_validate_shared_inference
  expect_failure 'HARNESS_IR_PORT must be between' _openshell_ensure_shared_inference
  [[ ! -s "$ACTIONS" ]]
  local output target
  for target in openshell_validate_shared_inference _openshell_ensure_shared_inference; do
    output="$( ("$target") 2>&1)" || true
    if grep -Eq 'value too great for base|syntax error.*arithmetic|expression recursion' <<<"$output"; then
      return 1
    fi
  done
}

valid_port_guard() {
  local port="$1"
  fixture
  HARNESS_IR_PORT="$port"
  resolve_bind_host() { printf '127.0.0.1'; }
  openshell_validate_recorded_ir_port() { :; }
  docker() { printf '%s\n' "$HARNESS_IR_PORT" >>"$ACTIONS"; printf 'fixture reached Docker\n' >&2; return 98; }
  expect_failure 'fixture reached Docker' openshell_validate_shared_inference
  expect_failure 'fixture reached Docker' _openshell_ensure_shared_inference
  [[ "$(cat "$ACTIONS")" == "$port"$'\n'"$port" ]]
}

config_publication() {
  local operation="$1" failure="$2"
  fixture
  local config="$HOME/config.json" before="$HOME/before" status
  printf '%s\n' '{"model_config_list":[{"config":{"name":"keep","base_path":"/models/keep"}}]}' >"$config"
  cp "$config" "$before"
  node() {
    if [[ "$failure" == generation ]]; then
      printf 'partial output'
      return 73
    fi
    command node "$@"
  }
  mv() {
    if [[ "$failure" == publication ]]; then return 74; fi
    command mv "$@"
  }
  set +e
  (
    set -euo pipefail
    if [[ "$operation" == add ]]; then
      _add_model_config_entry_locked "$config" added /models/added
    else
      _remove_model_from_ovms_config_locked "$config" keep
    fi
  )
  status=$?
  set -e
  if [[ "$failure" == none ]]; then
    [[ "$status" == 0 ]]
    command node -e '
      const assert = require("node:assert/strict"), fs = require("node:fs");
      const data = JSON.parse(fs.readFileSync(process.argv[1]));
      assert.equal(data.model_config_list.length, process.argv[2] === "add" ? 2 : 0);
    ' "$config" "$operation"
  else
    [[ "$status" != 0 ]]
    cmp "$config" "$before"
  fi
  [[ -z "$(find "$TMPDIR" -mindepth 1 -print -quit)" ]]
}

npm_version_fallback() {
  local npm_mode="$1"
  fixture
  installed_npm_global_version() { return 1; }
  command_exists() { [[ "$npm_mode" != absent ]]; }
  npm() {
    [[ "$1" == --version ]] || return 98
    [[ "$npm_mode" != failed ]] || return 72
    printf '11.16.0'
  }
  spin() { printf '%s\n' "$@" >"$ACTIONS"; }
  install_openclaw
  grep -Fxq 'npm install -g openclaw' "$ACTIONS"
  if [[ "$npm_mode" == valid ]]; then
    grep -Fxq -- '--allow-scripts=openclaw' "$ACTIONS"
  else
    ! grep -Fq -- '--allow-scripts=' "$ACTIONS"
  fi
}

hermes_stage() {
  local failure="$1"
  fixture
  local bin="$HOME/mock-bin" config="$HOME/hermes/config.yaml"
  mkdir -p "$bin" "$(dirname "$config")"
  printf 'user_setting: keep\n' >"$config"
  export HERMES_HOME="$HOME/hermes" HARNESS_AGENT=hermes
  export HARNESS_SANDBOX_MODEL=test-model HARNESS_SANDBOX_ENDPOINT=http://host.openshell.internal:8010/v1
  export HARNESS_MODEL_CONFIG_SCRIPT="$HOME/configure.mjs"
  export HARNESS_STAGE_FAILURE="$failure" HARNESS_STAGE_PARENT="$HERMES_HOME"
  cat >"$HARNESS_MODEL_CONFIG_SCRIPT" <<'JS'
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
assert.equal(process.env.HERMES_HOME, process.env.HARNESS_STAGE_PARENT);
const file = process.env.HARNESS_HERMES_CONFIG_FILE;
assert.notEqual(file, path.join(process.env.HERMES_HOME, "config.yaml"));
fs.appendFileSync(file, "staged: true\n");
if (process.env.HARNESS_STAGE_FAILURE === "yes") throw Error("injected staging failure");
const dir = process.env.HARNESS_MODEL_CONFIG_STAGE_DIR;
for (const name of [".harness-local-defaults.json", ".harness-model.pending.json", ".harness-model.json"])
  fs.writeFileSync(path.join(dir, name), JSON.stringify({applied: name === ".harness-model.json"}));
JS
  cat >"$bin/sleep" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
[[ "$*" == infinity ]]
[[ "$HERMES_HOME" == "$HARNESS_STAGE_PARENT" ]]
[[ -z "${HARNESS_HERMES_CONFIG_FILE:-}${HARNESS_MODEL_CONFIG_STAGE_DIR:-}" ]]
printf 'parent environment preserved\n' >"$HOME/parent-checked"
SH
  chmod 700 "$bin/sleep"
  export PATH="$bin:$PATH"
  if [[ "$failure" == yes ]]; then
    expect_failure 'injected staging failure' bash "$SCRIPT_DIR/openshell/agent-start.sh"
    cmp "$config" <(printf 'user_setting: keep\n')
    [[ ! -e "$HOME/.harness-model.json" && ! -e "$HOME/parent-checked" ]]
  else
    bash "$SCRIPT_DIR/openshell/agent-start.sh"
    grep -Fxq 'staged: true' "$config"
    [[ -f "$HOME/parent-checked" ]]
  fi
  [[ -z "$(find "$HOME" -name '.harness-config.*' -o -name '.harness-config-state.*')" ]]
}

hermes_child_retry() {
  fixture
  local installer="$HOME/installer.sh"
  cat >"$installer" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
[[ "$#" == 4 && "$1" == --skip-setup && "$2" == --non-interactive && "$3" == --commit && -n "$4" ]] || exit 98
if [[ ! -f "$HOME/retried" ]]; then
  touch "$HOME/retried"
  printf 'TLS connection reset\n'
  exit 73
fi
printf 'fixture install completed\n'
touch "$HOME/installed"
SH
  fetch_and_verify() { cp "$installer" "$2"; }
  assert_shell_script() { :; }
  sleep() { :; }
  unset HERMES_INSTALL_URL HERMES_INSTALL_SHA256
  install_hermes
  [[ -f "$HOME/retried" && -f "$HOME/installed" ]]
  [[ -z "$(find "$TMPDIR" -mindepth 1 -print -quit)" ]]
}

proxy_env_args_without_no_proxy() {
  fixture
  unset HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY http_proxy https_proxy all_proxy no_proxy
  HTTP_PROXY=http://proxy.invalid:3128 HTTPS_PROXY=http://proxy.invalid:3128
  local -a args=()
  docker_proxy_env_args_into args
  [[ "${args[*]}" == '-e HTTP_PROXY=http://proxy.invalid:3128 -e HTTPS_PROXY=http://proxy.invalid:3128' ]]
  unset HTTP_PROXY HTTPS_PROXY
  args=()
  docker_proxy_env_args_into args
  [[ "${#args[@]}" == 0 ]]
}

ovms_models_readable_by_other_uid() {
  fixture
  mkdir -p "$HARNESS_MODELS_DIR/org/model"
  printf '{}' >"$HARNESS_MODELS_DIR/org/model/generation_config.json"
  chmod 700 "$HARNESS_MODELS_DIR" "$HARNESS_MODELS_DIR/org" "$HARNESS_MODELS_DIR/org/model"
  chmod 600 "$HARNESS_MODELS_DIR/org/model/generation_config.json"
  # Filesystems that ignore chmod (e.g. NTFS under Git Bash) cannot exercise this.
  [[ "$(stat -c %a "$HARNESS_MODELS_DIR")" == 700 ]] || return 0
  ensure_ovms_models_readable
  [[ "$(stat -c %a "$HARNESS_MODELS_DIR")" == 705 ]]
  [[ "$(stat -c %a "$HARNESS_MODELS_DIR/org/model")" == 705 ]]
  [[ "$(stat -c %a "$HARNESS_MODELS_DIR/org/model/generation_config.json")" == 604 ]]
  rm -rf -- "$HARNESS_MODELS_DIR"
  ensure_ovms_models_readable
}

ovms_models_readable_skips_home() {
  fixture
  HARNESS_MODELS_DIR="$HOME"
  printf 'secret' >"$HOME/secret"
  chmod 600 "$HOME/secret"
  [[ "$(stat -c %a "$HOME/secret")" == 600 ]] || return 0
  ensure_ovms_models_readable 2>/dev/null
  [[ "$(stat -c %a "$HOME/secret")" == 600 ]]
}

node_loaded_from_nvm_for_models() {
  fixture
  NVM_DIR="$HOME/nvm"
  mkdir -p "$NVM_DIR/bin"
  printf '#!/bin/sh\n' >"$NVM_DIR/bin/node"
  chmod +x "$NVM_DIR/bin/node"
  printf 'export PATH="%s/bin:$PATH"\n' "$NVM_DIR" >"$NVM_DIR/nvm.sh"
  ensure_node_on_path
  [[ "$(command -v node)" == "$NVM_DIR/bin/node" ]]
}

unregistered_model_listing() {
  fixture
  local registry="$HOME/registry.json"
  mkdir -p "$HARNESS_MODELS_DIR"
  printf '%s\n' '{"fixture-model":{"hub":"huggingface"}}' >"$registry"
  unregistered_downloads_file() { printf '%s' "$registry"; }
  local listing
  listing="$(list_exported_models)"
  [[ "$listing" == $'  fixture-model\t(hub: huggingface, not served by OVMS)' ]]
}

config_keys_from_file() {
  local expected_keys expected_flags
  expected_keys=" $(sed -e 's/\r$//' -e '/^[[:space:]]*#/d' -e '/^[[:space:]]*$/d' -e 's/[[:space:]].*//' \
    "$SCRIPT_DIR/scripts/lib/config-keys" | paste -sd' ') "
  expected_flags=" $(sed -e 's/\r$//' -n -e 's/^\([A-Z0-9_]*\)[[:space:]]\{1,\}flag$/\1/p' \
    "$SCRIPT_DIR/scripts/lib/config-keys" | paste -sd' ') "
  [[ "$_HARNESS_CONFIG_KEYS" == "$expected_keys" ]]
  [[ "$_HARNESS_CONFIG_FLAG_KEYS" == "$expected_flags" ]]
  [[ "$_HARNESS_CONFIG_FLAG_KEYS" == *" HARNESS_OBS_ENABLE "* && "$_HARNESS_CONFIG_KEYS" == *" HARNESS_AGENT "* ]]
  # A switch is a key, and a plain setting is not a switch.
  [[ "$_HARNESS_CONFIG_FLAG_KEYS" != *" HARNESS_AGENT "* ]]
}

config_keys_load_from_another_directory() {
  fixture
  cd "$HOME"
  local keys
  keys="$(bash -c '. "$1/scripts/lib/colors.sh"; . "$1/scripts/lib/config.sh"; printf "%s" "$_HARNESS_CONFIG_KEYS"' _ "$SCRIPT_DIR")"
  [[ "$keys" == "$_HARNESS_CONFIG_KEYS" && "$keys" == *" HARNESS_HF_MODEL "* ]]
}

host_agents_are_recorded_once_each() {
  fixture
  record_host_agent hermes
  record_host_agent openclaw
  record_host_agent hermes
  [[ "$(cat "$(harness_state_root)/host-agents")" == $'hermes\nopenclaw' ]]
}

# The libraries leave non-exported shell variables behind, which harness_config_apply
# would mistake for environment overrides; real runs load the profile first.
config_clear_env() {
  local key
  for key in $_HARNESS_CONFIG_KEYS HARNESS_MODEL_OPTS_GIVEN; do
    unset "$key"
  done
}

config_write() {
  local file="$HOME/$1"
  shift
  printf '%s\n' "$@" >"$file"
  chmod 600 "$file"
}

config_precedence() {
  fixture
  config_clear_env
  config_write base.profile HARNESS_AGENT=hermes HARNESS_MODEL_PRECISION=int4 \
    HARNESS_OVMS_REST_PORT=9000 HARNESS_ADVERTISED_HOST=10.0.0.1 HARNESS_IR_PORT=8888
  config_write host.override HARNESS_OVMS_REST_PORT=9100 HARNESS_ADVERTISED_HOST=
  export HARNESS_IR_PORT=7777
  harness_config_apply --config "$HOME/base.profile" --config "$HOME/host.override"
  [[ "$HARNESS_AGENT" == hermes ]]
  [[ "$HARNESS_OVMS_REST_PORT" == 9100 ]]
  [[ -z "${HARNESS_ADVERTISED_HOST+x}" ]]
  [[ "$HARNESS_IR_PORT" == 7777 ]]
  [[ "$HARNESS_MODEL_OPTS_GIVEN" == ' precision' ]]
}

config_formats() {
  fixture
  config_clear_env
  printf '%s\r\n' $'\xEF\xBB\xBF# comment' '' '   ' 'HARNESS_AGENT=hermes' \
    'HARNESS_OVMS_EXTRA_ARGS="--log_level DEBUG"' \
    'HARNESS_MODEL_CONFIG_JSON='"'"'{"url":"https://example.invalid/{name}.tar"}'"'" \
    'HARNESS_MODEL_PRECISION=' >"$HOME/crlf.profile"
  chmod 600 "$HOME/crlf.profile"
  harness_config_apply --config "$HOME/crlf.profile"
  [[ "$HARNESS_AGENT" == hermes ]]
  [[ "$HARNESS_OVMS_EXTRA_ARGS" == '--log_level DEBUG' ]]
  [[ "$HARNESS_MODEL_CONFIG_JSON" == '{"url":"https://example.invalid/{name}.tar"}' ]]
  [[ -z "${HARNESS_MODEL_PRECISION+x}" ]]
  [[ "$HARNESS_MODEL_OPTS_GIVEN" == ' config' ]]
}

config_rejects() {
  local pattern="$1"
  shift
  fixture
  config_clear_env
  config_write bad.profile "$@"
  expect_failure "$pattern" harness_config_apply --config "$HOME/bad.profile"
}

config_rejects_file() {
  local kind="$1" pattern
  fixture
  config_clear_env
  local file="$HOME/p.profile"
  config_write p.profile HARNESS_AGENT=hermes
  case "$kind" in
    missing)
      rm -f "$file"
      pattern='Profile not found' ;;
    symlink)
      mv "$file" "$HOME/real.profile"
      ln -s "$HOME/real.profile" "$file" 2>/dev/null || return 0
      [[ -L "$file" ]] || return 0
      pattern='it is a symlink' ;;
    writable)
      chmod 666 "$file"
      # Filesystems that ignore chmod (e.g. NTFS under Git Bash) cannot exercise this.
      [[ "$(stat -c %a "$file")" == 666 ]] || return 0
      pattern='writable by its group or by others' ;;
    group-writable)
      chmod 664 "$file"
      [[ "$(stat -c %a "$file")" == 664 ]] || return 0
      pattern='writable by its group or by others' ;;
  esac
  expect_failure "$pattern" harness_config_apply --config "$file"
}

config_print() {
  fixture
  config_clear_env
  config_write base.profile HARNESS_AGENT=hermes HARNESS_IR_PORT=8888
  export HARNESS_IR_PORT=7777
  local out
  out="$(harness_config_apply --config "$HOME/base.profile" --print-config)"
  grep -Fxq "HARNESS_AGENT=hermes  # $HOME/base.profile" <<<"$out"
  grep -Fxq "HARNESS_IR_PORT=8888  # $HOME/base.profile (the environment overrides it)" <<<"$out"
  [[ -z "${HARNESS_AGENT+x}" ]]
  [[ "$HARNESS_IR_PORT" == 7777 ]]
}

config_help_skips_load() {
  fixture
  config_clear_env
  harness_config_apply --help --config "$HOME/does-not-exist"
  harness_config_apply --config "$HOME/does-not-exist" -h
}

# A fresh process loads the profile first, then sources the libraries the way
# scripts/install.sh does, so defaults and *_WAS_SET flags see profile values.
config_fresh_libraries() {
  local profile="$1" snippet="$2"
  env -i HOME="$HOME" PATH="$PATH" bash -c '
    set -euo pipefail
    cd "$1"
    . scripts/lib/colors.sh
    . scripts/lib/config.sh
    harness_config_apply --config "$2" >/dev/null
    for f in verify state sudo shim gpu-intel docker-setup nodejs python-setup openvino; do
      . "scripts/lib/${f}.sh"
    done
    eval "$3"
  ' _ "$SCRIPT_DIR" "$profile" "$snippet" 2>&1
}

config_libraries_see_profile() {
  fixture
  config_write p.profile HARNESS_OVMS_REST_PORT=9000 HARNESS_MODEL_HUB=huggingface HARNESS_ADVERTISED_HOST=10.0.0.1
  local out
  out="$(config_fresh_libraries "$HOME/p.profile" 'printf "%s|%s|%s\n" "$HARNESS_OVMS_REST_PORT" "$HARNESS_MODEL_HUB_WAS_SET" "$HARNESS_ADVERTISED_HOST_WAS_SET"')"
  [[ "$out" == '9000|1|1' ]]
}

config_model_option_warning() {
  local option="$1"
  fixture
  config_write p.profile HARNESS_HF_MODEL=org/m "$option"
  local out
  out="$(config_fresh_libraries "$HOME/p.profile" 'apply_model_source_defaults')"
  if [[ "$option" == HARNESS_MODEL_DEVICE=* ]]; then
    grep -Fq -e "--model-device is ignored by the 'docker-pull' exporter" <<<"$out"
  else
    ! grep -Fq 'is ignored by' <<<"$out"
  fi
}

# Values that reach get_model.sh's Python heredoc must be plain tokens.
config_model_value_rejected() {
  local line="$1" out
  fixture
  config_write p.profile HARNESS_HF_MODEL=org/m "$line"
  if out="$(config_fresh_libraries "$HOME/p.profile" 'apply_model_source_defaults')"; then
    return 1
  fi
  grep -Fq 'Invalid model option' <<<"$out"
}

# A profile value cannot hold a single quote, so this reaches the check through the environment.
config_model_config_rejected() {
  local out
  fixture
  config_write p.profile HARNESS_HF_MODEL=org/m
  if out="$(config_fresh_libraries "$HOME/p.profile" 'HARNESS_MODEL_CONFIG_JSON=$(printf "{\"a\":\"x\\x27\"}"); apply_model_source_defaults')"; then
    return 1
  fi
  grep -Fq 'Invalid model option' <<<"$out"
}

config_model_value_accepted() {
  fixture
  config_write p.profile HARNESS_HF_MODEL=org/m "$@"
  config_fresh_libraries "$HOME/p.profile" 'apply_model_source_defaults' >/dev/null
}

# The conversion device is the explicit setting, else GPU only when an Intel render node exists.
config_conversion_device() {
  local setting="$1" gpu="$2" expected="$3" out snippet
  fixture
  config_write p.profile HARNESS_HF_MODEL=org/m "$setting"
  snippet="intel_gpu_docker_device_args() { printf '%s' '${gpu}'; }; model_conversion_device"
  out="$(config_fresh_libraries "$HOME/p.profile" "$snippet")"
  [[ "$out" == "$expected" ]]
}

config_entrypoint() {
  local mode="$1" pattern="Unknown model hub 'profile-hub'"
  local -a flags=()
  fixture
  config_write p.profile HARNESS_MODEL_HUB=profile-hub
  if [[ "$mode" == flag ]]; then
    flags=(--model-hub flag-hub)
    pattern="Unknown model hub 'flag-hub'"
  fi
  expect_failure "$pattern" env -i HOME="$HOME" PATH="$PATH" bash "$SCRIPT_DIR/scripts/install.sh" --config "$HOME/p.profile" "${flags[@]}"
}

config_uninstall_print() {
  fixture
  config_write p.profile HARNESS_AGENT=hermes
  local out
  out="$(env -i HOME="$HOME" PATH="$PATH" bash "$SCRIPT_DIR/uninstall.sh" --config "$HOME/p.profile" --print-config)"
  grep -Fxq "HARNESS_AGENT=hermes  # $HOME/p.profile" <<<"$out"
}

obs_args_rejected() {
  local pattern="$1" assignment
  shift
  fixture
  config_clear_env
  for assignment in "$@"; do export "${assignment?}"; done
  expect_failure "$pattern" observability_profile_args
}

obs_args_from_profile() {
  fixture
  config_clear_env
  config_write p.profile HARNESS_AGENT=hermes HARNESS_OBS_ENABLE=1 HARNESS_OBS_BACKEND=jaeger \
    HARNESS_OBS_ENDPOINT=http://collector.invalid:4318/v1/traces HARNESS_OBS_CONTENT=full
  harness_config_apply --config "$HOME/p.profile"
  observability_profile_args
  [[ "${OBS_PROFILE_ARGS[*]}" == '--target all --backend jaeger --endpoint http://collector.invalid:4318/v1/traces --content full' ]]
}

obs_args_without_enable() {
  fixture
  config_clear_env
  observability_profile_args
  [[ "${#OBS_PROFILE_ARGS[@]}" == 0 ]]
  apply_profile_observability
}

obs_hook() {
  local outcome="$1"
  fixture
  config_clear_env
  export HARNESS_OBS_ENABLE=1 HARNESS_OBS_TARGET=router
  observability_profile_args
  if [[ "$outcome" == ok ]]; then
    run_metrics_command() { printf '%s ' "$@" >"$ACTIONS"; }
    apply_profile_observability
    [[ "$(cat "$ACTIONS")" == 'enable --target router ' ]]
  else
    run_metrics_command() { return 5; }
    expect_failure 'install finished, but enabling observability failed' apply_profile_observability
  fi
}

example_profiles() {
  local host="$1" expected_agent="$2" expected_model="$3" expected_args="$4"
  local -a files=()
  fixture
  config_clear_env
  files+=(--config "$HOME/base.profile")
  cp "$SCRIPT_DIR/examples/profiles/base.profile" "$HOME/base.profile"
  if [[ "$host" != none ]]; then
    cp "$SCRIPT_DIR/examples/profiles/hosts/${host}.profile" "$HOME/host.profile"
    files+=(--config "$HOME/host.profile")
  fi
  chmod 600 "$HOME"/*.profile
  harness_config_apply "${files[@]}"
  [[ "$HARNESS_AGENT" == "$expected_agent" ]]
  [[ "$HARNESS_HF_MODEL" == "$expected_model" ]]
  observability_profile_args
  [[ "${OBS_PROFILE_ARGS[*]}" == "$expected_args" ]]
}

ui_server_tests() {
  fixture
  local py
  py="$(command -v python3 || true)"
  [[ -n "$py" ]] || { echo "# skipped: python3 not found"; return 0; }
  "$py" "$SCRIPT_DIR/test/ui-test.py" >"$HOME/ui-test.log" 2>&1 || { cat "$HOME/ui-test.log"; return 1; }
}

dcode_remove_uv() {
  local mode="$1" out
  fixture
  KEEP_AGENT_DATA=1
  if [[ "$mode" == found ]]; then
    mkdir -p "$HOME/.local/bin"
    printf '#!/bin/sh\nprintf "uv %%s\\n" "$*" >>"%s"\n' "$ACTIONS" >"$HOME/.local/bin/uv"
    chmod +x "$HOME/.local/bin/uv"
  fi
  # A PATH holding only an empty directory keeps a real uv out of reach; the stub is a #! script, so it needs no PATH.
  out="$(PATH="$HOME/nopath" remove_dcode_package 2>&1)"
  if [[ "$mode" == found ]]; then
    [[ "$(cat "$ACTIONS")" == 'uv tool uninstall deepagents-code' ]]
    [[ "$out" != *'uv not found'* ]]
  else
    [[ ! -s "$ACTIONS" ]]
    [[ "$out" == *'uv not found'* ]]
  fi
}

printf 'TAP version 13\n'
run_case 'proxy env args do not abort under set -e when no_proxy is unset' proxy_env_args_without_no_proxy
run_case 'OVMS model files are made readable by the container uid and a missing dir is tolerated' ovms_models_readable_by_other_uid
run_case 'OVMS permission fix refuses a models dir that is the home directory' ovms_models_readable_skips_home
run_case 'models commands load nvm Node into PATH' node_loaded_from_nvm_for_models
run_case 'generated Bash PATH expands in the future shell and remains idempotent' profile_deferred_path
run_case 'nvm sources a runtime fixture and tolerates its absence' nvm_runtime_source
run_case 'bootstrap subshell cleans temporary clone after successful payload' bootstrap_cleanup 0
run_case 'bootstrap trap cleans and preserves payload failure' bootstrap_cleanup 17
for component in ir ovms; do
  for resolution in failure empty valid; do
    run_case "$component binding guard handles $resolution resolution" bind_guard "$component" "$resolution"
  done
done
for port in invalid 0 65536 08010 01000 00001 999999999999999999999999999999999999; do
  run_case "both OpenShell port guards reject $port before Docker access" port_guard "$port"
done
for port in 1 1000 8010 65535; do
  run_case "both OpenShell port guards accept canonical decimal $port" valid_port_guard "$port"
done
for operation in add remove; do
  for failure in generation publication none; do
    run_case "$operation config handles $failure failure and cleans temporary files" config_publication "$operation" "$failure"
  done
done
for npm_mode in absent failed valid; do
  run_case "OpenClaw install handles $npm_mode npm version query" npm_version_fallback "$npm_mode"
done
run_case 'Hermes staging preserves parent environment and cleans staged files' hermes_stage no
run_case 'Hermes staging failure preserves config and cleans staged files' hermes_stage yes
run_case 'Hermes child Bash preserves installer arguments and retries a transient failure' hermes_child_retry
run_case 'unregistered model listing executes its literal JavaScript with the registry argument' unregistered_model_listing
run_case 'profiles merge in order, let the environment win and let an empty value remove a key' config_precedence
run_case 'the profile key list is read from scripts/lib/config-keys, switches included' config_keys_from_file
run_case 'the profile key list loads from any working directory' config_keys_load_from_another_directory
run_case 'every host agent install is recorded once for the deployment UI' host_agents_are_recorded_once_each
run_case 'profiles accept CRLF, comments, blank lines and literal quoted values' config_formats
run_case 'profiles reject a version line, which is not a setting' config_rejects 'not a profile setting' version=1
run_case 'profiles reject a key that is not a setting' config_rejects 'not a profile setting' HARNESS_NOPE=1
run_case 'profiles reject a token as a secret' config_rejects 'looks like a secret' HF_TOKEN=abc
run_case 'profiles reject an API key as a secret' config_rejects 'looks like a secret' HARNESS_LLM_ROUTER_API_KEY=abc
run_case 'profiles cannot switch off checksum verification' config_rejects 'not a profile setting' HARNESS_ALLOW_UNVERIFIED_DCODE_INSTALL=1
run_case 'profiles reject a duplicate key in one file' config_rejects 'duplicate key' HARNESS_AGENT=hermes HARNESS_AGENT=openclaw
run_case 'profiles reject spaces around the equals sign' config_rejects 'no spaces around' 'HARNESS_AGENT = hermes'
run_case 'profiles reject variable expansion' config_rejects 'are not allowed' 'HARNESS_MODELS_DIR=$HOME/models'
run_case 'profiles reject command substitution' config_rejects 'are not allowed' 'HARNESS_MODELS_DIR=`id`'
run_case 'profiles reject credentials embedded in a URL' config_rejects 'embeds credentials' 'HARNESS_LLM_ROUTER_ENDPOINT=http://user:pw@host/v1'
run_case 'profile switches accept only 1' config_rejects 'must be 1' SKIP_DOCKER=0
run_case 'profiles reject an unquoted value with spaces' config_rejects 'quote a value' 'HARNESS_OVMS_EXTRA_ARGS=--log_level DEBUG'
for kind in missing symlink writable group-writable; do
  run_case "profiles reject a $kind file" config_rejects_file "$kind"
done
run_case '--print-config lists settings and sources without exporting them' config_print
run_case '--help is not blocked by a bad --config' config_help_skips_load
run_case 'libraries read profile values and WAS_SET flags at source time' config_libraries_see_profile
run_case 'a profile model option an exporter ignores produces the usual warning' config_model_option_warning HARNESS_MODEL_DEVICE=GPU
run_case 'a profile model option the exporter honors produces no warning' config_model_option_warning HARNESS_MODEL_PRECISION=int4
run_case 'a model type with a quote and a statement is rejected' config_model_value_rejected 'HARNESS_MODEL_TYPE='"'"'llm";print(123);#'"'"
run_case 'a model device with a quote is rejected' config_model_value_rejected 'HARNESS_MODEL_DEVICE='"'"'GPU";import os;#'"'"
run_case 'a model revision with a quote is rejected' config_model_value_rejected 'HARNESS_MODEL_DOWNLOAD_REVISION='"'"'main";x=1;#'"'"
run_case 'a model config with a single quote is rejected' config_model_config_rejected
run_case 'plain model type, device list and revision are accepted' config_model_value_accepted HARNESS_MODEL_TYPE=llm 'HARNESS_MODEL_DEVICE=HETERO:GPU,CPU' HARNESS_MODEL_DOWNLOAD_REVISION=refs/pr/1
run_case 'the conversion device is CPU when no Intel GPU is present' config_conversion_device HARNESS_MODEL_PRECISION=int8 '' CPU
run_case 'the conversion device is GPU when an Intel render node exists' config_conversion_device HARNESS_MODEL_PRECISION=int8 ' --device=/dev/dri/renderD128' GPU
run_case 'an explicit conversion device wins over detection' config_conversion_device HARNESS_MODEL_DEVICE=NPU '' NPU
run_case 'install.sh applies a profile before validation' config_entrypoint profile
run_case 'an install.sh flag overrides the profile' config_entrypoint flag
run_case 'uninstall.sh reads the same profile' config_uninstall_print
run_case 'the observability switch accepts only 1' config_rejects 'must be 1' HARNESS_OBS_ENABLE=yes
run_case 'profile observability settings become enable arguments' obs_args_from_profile
run_case 'observability settings without the enable switch are refused' obs_args_rejected 'need HARNESS_OBS_ENABLE=1' HARNESS_OBS_BACKEND=jaeger
run_case 'no observability settings means no enable step' obs_args_without_enable
run_case 'observability refuses a bad backend before anything is installed' obs_args_rejected '--backend must be' HARNESS_OBS_ENABLE=1 HARNESS_OBS_BACKEND=zipkin
run_case 'observability refuses harness settings for the router target' obs_args_rejected 'apply to the harness' HARNESS_OBS_ENABLE=1 HARNESS_OBS_TARGET=router HARNESS_OBS_CONTENT=full
run_case 'an observability endpoint needs the jaeger backend' obs_args_rejected 'needs HARNESS_OBS_BACKEND=jaeger' HARNESS_OBS_ENABLE=1 HARNESS_OBS_ENDPOINT=http://collector.invalid:4318/v1/traces
run_case 'a harness target is refused for an agent without telemetry support' obs_args_rejected 'no telemetry support' HARNESS_OBS_ENABLE=1 HARNESS_OBS_TARGET=harness HARNESS_AGENT=deepagents-code
run_case 'OpenClaw cannot preview with Jaeger' obs_args_rejected 'needs HARNESS_OBS_BACKEND=sqlite' HARNESS_OBS_ENABLE=1 HARNESS_OBS_BACKEND=jaeger HARNESS_OBS_CONTENT=preview HARNESS_AGENT=openclaw
run_case 'the install-time hook runs observability enable with the profile arguments' obs_hook ok
run_case 'a failed observability step fails the install with a retry hint' obs_hook fail
run_case 'the example base profile loads and enables observability with Jaeger' example_profiles none hermes Qwen/Qwen3-8B '--target all --backend jaeger'
run_case 'the small-host example overrides the model and keeps the base observability' example_profiles edge-small hermes Qwen/Qwen3-4B '--target all --backend jaeger'
run_case 'the OpenClaw host example drops Jaeger so a preview is allowed' example_profiles edge-openclaw openclaw Qwen/Qwen3-8B '--target all --content preview'
run_case 'the profile UI passes its own test suite' ui_server_tests
run_case 'dcode uninstall finds uv in ~/.local/bin when it is not on PATH' dcode_remove_uv found
run_case 'dcode uninstall warns and carries on when uv is nowhere' dcode_remove_uv missing
finish_tests
