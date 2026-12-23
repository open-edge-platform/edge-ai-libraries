#!/usr/bin/env bash
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# Offline regression tests: no real Docker/OpenShell operations or external network.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
for lib in colors state agents openshell; do
  # shellcheck disable=SC1090
  . "$SCRIPT_DIR/scripts/lib/$lib.sh"
done
. "$SCRIPT_DIR/test/openshell-test-lib.sh"
TEST_ROOT="$(mktemp -d)"
trap 'rm -f -- "$TEST_LOG"; rm -rf -- "$TEST_ROOT"' EXIT
export HOME="$TEST_ROOT/home"
mkdir -p "$HOME"
export NO_COLOR=1
export NON_INTERACTIVE=1
HARNESS_AGENT=openclaw
HARNESS_RUNTIME=openshell
OPENSHELL_NAME=ahi-0123456789ab
OPENSHELL_GATEWAY=openshell
OPENSHELL_OWNER=0123456789abcdef0123456789abcdef
HARNESS_IR_PORT=8010
HARNESS_IR_CONTAINER=ir
HARNESS_LLM_MODEL=test-model

startup_fixture() {
  local fixture
  fixture="$(mktemp -d "$TEST_ROOT/startup.XXXXXX")"
  export HOME="$fixture/home"
  export REAL_NODE
  REAL_NODE="$(command -v node)"
  mkdir -p "$HOME" "$fixture/bin"
  export HARNESS_AGENT=openclaw
  export HARNESS_SANDBOX_ENDPOINT=http://host.openshell.internal:8010/v1
  export HARNESS_SANDBOX_MODEL=test-model
  export HARNESS_MODEL_CONFIG_SCRIPT="$SCRIPT_DIR/openshell/model-config.mjs"
  cat >"$fixture/bin/node" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
[[ "$SQLITE_TMPDIR" == "$HOME/.openclaw/tmp/sqlite" ]]
[[ -d "$SQLITE_TMPDIR" && -w "$SQLITE_TMPDIR" ]]
[[ "$(stat -c %a "$SQLITE_TMPDIR")" == 700 ]]
exec "$REAL_NODE" "$@"
SH
  cat >"$fixture/bin/openclaw" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
case ":$PATH:" in *:/home/node/.local/bin:*) ;; *) exit 1 ;; esac
[[ "$*" == "gateway run" ]]
node <<'JS'
const assert = require("node:assert/strict");
const {DatabaseSync} = require("node:sqlite");
const db = new DatabaseSync(`${process.env.HOME}/.openclaw/startup-test.sqlite`);
try {
  db.exec("BEGIN IMMEDIATE");
  db.exec("CREATE VIRTUAL TABLE IF NOT EXISTS startup_fts USING fts5(content)");
  if (!db.prepare("SELECT rowid FROM startup_fts WHERE rowid = 1").get())
    db.prepare("INSERT INTO startup_fts(rowid, content) VALUES (1, ?)").run("persistent conversation");
  assert.equal(db.prepare("SELECT content FROM startup_fts WHERE startup_fts MATCH ?").get("persistent").content,
    "persistent conversation");
  db.exec("COMMIT");
} finally {
  db.close();
}
JS
SH
  chmod 755 "$fixture/bin/node" "$fixture/bin/openclaw"
  export PATH="$fixture/bin:$PATH"
}
startup_fresh() {
  startup_fixture
  bash "$SCRIPT_DIR/openshell/agent-start.sh"
  [[ -f "$HOME/.openclaw/openclaw.json" ]]
  [[ -f "$HOME/.openclaw/startup-test.sqlite" ]]
}
startup_inherited_temp() {
  startup_fixture
  export SQLITE_TMPDIR="$HOME/nonexistent-inherited-temp"
  bash "$SCRIPT_DIR/openshell/agent-start.sh"
  [[ ! -e "$SQLITE_TMPDIR" ]]
}
startup_private_temp() {
  startup_fixture
  mkdir -p "$HOME/.openclaw/tmp/sqlite"
  chmod 755 "$HOME/.openclaw/tmp/sqlite"
  bash "$SCRIPT_DIR/openshell/agent-start.sh"
  [[ "$(stat -c %a "$HOME/.openclaw/tmp/sqlite")" == 700 ]]
}
startup_restart() {
  startup_fixture
  bash "$SCRIPT_DIR/openshell/agent-start.sh"
  cp "$HOME/.openclaw/openclaw.json" "$HOME/config-before.json"
  printf 'preserved history\n' >"$HOME/.openclaw/history-marker"
  bash "$SCRIPT_DIR/openshell/agent-start.sh"
  cmp "$HOME/config-before.json" "$HOME/.openclaw/openclaw.json"
  [[ "$(cat "$HOME/.openclaw/history-marker")" == 'preserved history' ]]
}
startup_model_switch() {
  startup_fixture
  bash "$SCRIPT_DIR/openshell/agent-start.sh"
  token_before="$("$REAL_NODE" -e 'console.log(require(process.argv[1]).gateway.auth.token)' "$HOME/.openclaw/openclaw.json")"
  printf 'preserved history\n' >"$HOME/.openclaw/history-marker"
  "$REAL_NODE" "$HARNESS_MODEL_CONFIG_SCRIPT" openclaw changed-model "$HARNESS_SANDBOX_ENDPOINT"
  # The immutable creation environment still names test-model.
  [[ "$HARNESS_SANDBOX_MODEL" == test-model ]]
  bash "$SCRIPT_DIR/openshell/agent-start.sh"
  "$REAL_NODE" - "$HOME/.openclaw/openclaw.json" "$token_before" <<'JS'
const assert = require("node:assert/strict"), fs = require("node:fs");
const c = JSON.parse(fs.readFileSync(process.argv[2]));
assert.equal(c.models.providers.ovms.models[0].id, "changed-model");
assert.equal(c.agents.defaults.model.primary, "ovms/changed-model");
assert.equal(c.gateway.auth.token, process.argv[3]);
JS
  [[ "$(cat "$HOME/.openclaw/history-marker")" == 'preserved history' ]]
}
hermes_config_staged() {
  local fixture hermes_home
  export REAL_NODE
  REAL_NODE="$(command -v node)"
  fixture="$(mktemp -d "$TEST_ROOT/hermes-config.XXXXXX")"
  export HOME="$fixture/home"
  hermes_home="$HOME/.hermes"
  mkdir -p "$hermes_home" "$fixture/bin"
  printf 'user_setting: keep\n' >"$hermes_home/config.yaml"
  export HARNESS_AGENT=hermes
  export HARNESS_SANDBOX_ENDPOINT=http://host.openshell.internal:8010/v1
  export HARNESS_SANDBOX_MODEL=test-model
  export HERMES_HOME="$hermes_home"
  export HARNESS_HERMES_HOME="$hermes_home"
  export HARNESS_HERMES_BIN="$fixture/bin/hermes"
  export HARNESS_HERMES_CALLS="$fixture/hermes-calls"
  export HARNESS_MODEL_CONFIG_SCRIPT="$fixture/configure-model.js"
  cat >"$HARNESS_HERMES_BIN" <<'SH'
#!/usr/bin/env bash
printf 'unexpected Hermes CLI invocation\n' >>"$HARNESS_HERMES_CALLS"
exit 91
SH
  cat >"$HARNESS_MODEL_CONFIG_SCRIPT" <<'JS'
const fs = require("node:fs");
const path = require("node:path");
if (process.argv[2] !== "hermes" || process.argv[5] !== "stage") throw Error("unexpected model-config invocation");
if (process.env.HERMES_HOME !== process.env.HARNESS_HERMES_HOME)
  throw Error("Hermes dependency home changed during staging");
const file = process.env.HARNESS_HERMES_CONFIG_FILE;
fs.appendFileSync(file, "model.provider: custom\nmodel.base_url: http://host.openshell.internal:8010/v1\nmodel.default: test-model\nfinalized: true\n");
if (fs.readFileSync(path.join(process.env.HARNESS_HERMES_HOME, "config.yaml"), "utf8") !== "user_setting: keep\n")
  throw Error("live Hermes config changed before staged config was ready");
const state = process.env.HARNESS_MODEL_CONFIG_STAGE_DIR;
fs.writeFileSync(path.join(state, ".harness-local-defaults.json"), JSON.stringify({agent: "hermes"}));
fs.writeFileSync(path.join(state, ".harness-model.pending.json"), JSON.stringify({model: "test-model", applied: false}));
fs.writeFileSync(path.join(state, ".harness-model.json"), JSON.stringify({model: "test-model", applied: true}));
JS
  cat >"$fixture/bin/sleep" <<'SH'
#!/usr/bin/env bash
[[ "$*" == infinity ]]
SH
  chmod 700 "$HARNESS_HERMES_BIN" "$fixture/bin/sleep"
  export PATH="$fixture/bin:$PATH"
  bash "$SCRIPT_DIR/openshell/agent-start.sh"
  grep -Fxq 'user_setting: keep' "$hermes_home/config.yaml"
  grep -Fxq 'model.provider: custom' "$hermes_home/config.yaml"
  grep -Fxq 'model.base_url: http://host.openshell.internal:8010/v1' "$hermes_home/config.yaml"
  grep -Fxq 'model.default: test-model' "$hermes_home/config.yaml"
  grep -Fxq 'finalized: true' "$hermes_home/config.yaml"
  [[ "$(stat -c %a "$hermes_home/config.yaml")" == 600 ]]
  [[ ! -e "$HARNESS_HERMES_CALLS" ]]
  "$REAL_NODE" - "$SCRIPT_DIR/openshell/agent-start.sh" <<'JS'
const assert = require("node:assert/strict"), fs = require("node:fs");
const source = fs.readFileSync(process.argv[2], "utf8");
const steps = [
  'mv -f -- "${state_dir}/.harness-model.pending.json" "$HOME/.harness-model.json"',
  'mv -f -- "${staged_home}/config.yaml" "${hermes_home}/config.yaml"',
  'mv -f -- "${state_dir}/.harness-local-defaults.json" "$HOME/.harness-local-defaults.json"',
  'mv -f -- "${state_dir}/.harness-model.json" "$HOME/.harness-model.json"'
].map(step => source.indexOf(step));
assert.ok(steps.every(index => index >= 0), "all publication steps must be present");
assert.deepEqual(steps, [...steps].sort((a, b) => a - b), "config and defaults must precede applied readiness");
JS
  "$REAL_NODE" - "$HOME/.harness-model.json" "$HOME/.harness-local-defaults.json" <<'JS'
const assert = require("node:assert/strict"), fs = require("node:fs");
assert.equal(JSON.parse(fs.readFileSync(process.argv[2], "utf8")).applied, true);
assert.equal(JSON.parse(fs.readFileSync(process.argv[3], "utf8")).agent, "hermes");
JS
  [[ -z "$(find "$hermes_home" -maxdepth 1 -name '.harness-config.*' -print -quit)" ]]
  [[ -z "$(find "$HOME" -maxdepth 1 -name '.harness-config-state.*' -print -quit)" ]]
}
startup_blocked_temp() {
  startup_fixture
  mkdir -p "$HOME/.openclaw/tmp"
  printf 'not a directory\n' >"$HOME/.openclaw/tmp/sqlite"
  if bash "$SCRIPT_DIR/openshell/agent-start.sh" >/dev/null 2>&1; then
    printf 'Expected startup to fail when the SQLite temp path is not a directory.\n' >&2
    return 1
  fi
  [[ ! -e "$HOME/.openclaw/openclaw.json" ]]
  [[ ! -e "$HOME/.openclaw/startup-test.sqlite" ]]
}
startup_permissions_failure() {
  startup_fixture
  cat >"$(dirname "$(command -v node)")/chmod" <<'SH'
#!/usr/bin/env bash
printf 'SQLite temp permissions denied\n' >&2
exit 1
SH
  chmod 755 "$(dirname "$(command -v node)")/chmod"
  expect_failure 'SQLite temp permissions denied' bash "$SCRIPT_DIR/openshell/agent-start.sh"
  [[ ! -e "$HOME/.openclaw/openclaw.json" ]]
  [[ ! -e "$HOME/.openclaw/startup-test.sqlite" ]]
}
dcode_startup() {
  local fixture
  fixture="$(mktemp -d "$TEST_ROOT/dcode-startup.XXXXXX")"
  export HOME="$fixture/home"
  export REAL_NODE
  REAL_NODE="$(command -v node)"
  mkdir -p "$HOME" "$fixture/bin" "$HOME/.deepagents"
  export HARNESS_AGENT=deepagents-code
  export HARNESS_SANDBOX_ENDPOINT=http://host.openshell.internal:8010/v1
  export HARNESS_SANDBOX_MODEL=test-model
  export HARNESS_MODEL_CONFIG_SCRIPT="$SCRIPT_DIR/openshell/model-config.mjs"
  export HARNESS_AGENT_LIB_DIR="$SCRIPT_DIR/scripts/lib"
  printf 'user_setting = "preserve me"\n' >"$HOME/.deepagents/config.toml"
  cat >"$fixture/bin/sleep" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
[[ "$*" == infinity ]]
SH
  chmod 755 "$fixture/bin/sleep"
  export PATH="$fixture/bin:$PATH"
  bash "$SCRIPT_DIR/openshell/agent-start.sh"
  grep -Fq 'user_setting = "preserve me"' "$HOME/.deepagents/config.toml"
  grep -Fq 'default = "openai:test-model"' "$HOME/.deepagents/config.toml"
  grep -Fq 'base_url = "http://host.openshell.internal:8010/v1"' "$HOME/.deepagents/config.toml"
  grep -Fq 'api_key_env = "HARNESS_DCODE_API_KEY"' "$HOME/.deepagents/config.toml"
  "$REAL_NODE" - "$HOME/.harness-model.json" <<'JS'
const assert = require("node:assert/strict"), fs = require("node:fs");
const state = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
assert.equal(state.model, "test-model");
assert.equal(state.applied, true);
JS
  "$REAL_NODE" "$HARNESS_MODEL_CONFIG_SCRIPT" deepagents-code \
    Qwen3.5-9B-int8-ov "$HARNESS_SANDBOX_ENDPOINT" select
  bash "$SCRIPT_DIR/openshell/agent-start.sh"
  grep -Fq 'default = "openai:Qwen3.5-9B-int8-ov"' "$HOME/.deepagents/config.toml"
  grep -Fq 'temperature = 0.2' "$HOME/.deepagents/config.toml"
  grep -Fq 'max_tokens = 4096' "$HOME/.deepagents/config.toml"
  "$REAL_NODE" - "$HOME/.deepagents/config.toml" <<'JS'
const assert = require("node:assert/strict"), fs = require("node:fs");
const config = fs.readFileSync(process.argv[2], "utf8");
const provider = config.indexOf("[models.providers.openai.params]");
const model = config.indexOf('[models.providers.openai.params."Qwen3.5-9B-int8-ov"]');
assert.ok(provider >= 0 && model > provider, "Qwen model-specific params table missing");
assert.ok(!config.slice(provider, model).includes("extra_body"), "extra_body must not be provider-wide");
assert.ok(config.slice(model).includes("extra_body = { chat_template_kwargs = { enable_thinking = false } }"));
JS
  python3 - "$HOME/.deepagents/config.toml" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as f:
    data = tomllib.load(f)
assert data["models"]["providers"]["openai"]["params"]["Qwen3.5-9B-int8-ov"]["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False
PY
  "$REAL_NODE" "$HARNESS_MODEL_CONFIG_SCRIPT" deepagents-code changed-model \
    "$HARNESS_SANDBOX_ENDPOINT" select
  bash "$SCRIPT_DIR/openshell/agent-start.sh"
  ! grep -Fq 'max_tokens = 4096' "$HOME/.deepagents/config.toml"
  ! grep -Fq 'enable_thinking = false' "$HOME/.deepagents/config.toml"
  grep -Fq 'default = "openai:changed-model"' "$HOME/.deepagents/config.toml"
  grep -Fq 'user_setting = "preserve me"' "$HOME/.deepagents/config.toml"
  "$REAL_NODE" - "$HOME/.harness-model.json" <<'JS'
const assert = require("node:assert/strict"), fs = require("node:fs");
const state = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
assert.equal(state.model, "changed-model");
assert.equal(state.applied, true);
JS
  cat >"$HOME/.deepagents/config.toml" <<'TOML'
[models]
default = "openai:Qwen3.5-9B-int8-ov"
# BEGIN agent-harness-install managed provider -- do not edit between markers
[models.providers.openai]
base_url = "http://host.openshell.internal:8010/v1"
[models.providers.openai.params]
use_responses_api = false
# END agent-harness-install managed provider
[models.providers.openai.params."Qwen3.5-9B-int8-ov"]
extra_body = { chat_template_kwargs = { enable_thinking = true } }
TOML
  cp "$HOME/.deepagents/config.toml" "$fixture/user-config.toml"
  rm -f "$HOME/.harness-model.json"
  HARNESS_SANDBOX_MODEL=Qwen3.5-9B-int8-ov
  if bash "$SCRIPT_DIR/openshell/agent-start.sh" >"$fixture/reject.log" 2>&1; then
    printf 'Expected existing user-owned Qwen table to be rejected safely.\n' >&2
    return 1
  fi
  grep -Fq 'already defines Qwen3.5-9B-int8-ov model-specific params' "$fixture/reject.log"
  cmp "$fixture/user-config.toml" "$HOME/.deepagents/config.toml"
  python3 - "$HOME/.deepagents/config.toml" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as f:
    data = tomllib.load(f)
assert data["models"]["providers"]["openai"]["params"]["Qwen3.5-9B-int8-ov"]["extra_body"]["chat_template_kwargs"]["enable_thinking"] is True
PY
}

legacy_model_readiness() {
  local agent fixture
  fixture="$(mktemp -d "$TEST_ROOT/legacy-readiness.XXXXXX")"
  export REAL_NODE
  REAL_NODE="$(command -v node)"
  export OPENSHELL_MODEL=test-model
  export HARNESS_SANDBOX_ENDPOINT=http://host.openshell.internal:8010/v1
  openshell_agent_exec() {
    [[ "$1" == /usr/local/bin/node ]] || return 1
    shift
    "$REAL_NODE" "$@"
  }
  sleep() { :; }
  for agent in openclaw hermes deepagents-code; do
    export HARNESS_AGENT="$agent"
    export HOME="$fixture/$agent"
    mkdir -p "$HOME"
    case "$agent" in
      openclaw)
        mkdir -p "$HOME/.openclaw"
        "$REAL_NODE" - "$HOME/.openclaw/openclaw.json" <<'JS'
const fs = require("node:fs");
fs.writeFileSync(process.argv[2], JSON.stringify({
  agents: {defaults: {model: {primary: "ovms/test-model"}}},
  models: {providers: {ovms: {models: [{id: "test-model"}]}}}
}));
JS
        ;;
      hermes)
        mkdir -p "$HOME/.hermes"
        printf 'model:\n  default: test-model\n  base_url: %s\n' "$HARNESS_SANDBOX_ENDPOINT" >"$HOME/.hermes/config.yaml"
        ;;
      deepagents-code)
        mkdir -p "$HOME/.deepagents"
        printf '[models]\ndefault = "openai:test-model"\n[models.providers.openai]\nbase_url = "%s"\n' \
          "$HARNESS_SANDBOX_ENDPOINT" >"$HOME/.deepagents/config.toml"
        ;;
    esac
    rm -f "$HOME/.harness-model.json"
    openshell_wait_agent_config
    [[ ! -e "$HOME/.harness-model.json" ]]
  done
  unset -f openshell_agent_exec sleep
}

runtime_default() {
  HARNESS_RUNTIME=""
  select_runtime
  [[ "$HARNESS_RUNTIME" == openshell ]]
}
runtime_explicit_host() {
  HARNESS_RUNTIME=host
  select_runtime
  [[ "$HARNESS_RUNTIME" == host ]]
}
runtime_detected_from_state() (
  HARNESS_STATE_DIRNAME=.runtime-detection
  local state_root
  state_root="$(harness_state_root)"
  [[ -z "$(detect_installed_runtime)" ]]
  mkdir -p "$state_root/openshell/hermes"
  printf '{}' >"$state_root/openshell/hermes/profile.json"
  [[ "$(detect_installed_runtime)" == openshell ]]
  rm -f -- "$state_root/openshell/hermes/profile.json"
  printf '0.1.5\n' >"$state_root/openshell-owned"
  [[ "$(detect_installed_runtime)" == openshell ]]
  rm -f -- "$state_root/openshell-owned"
  printf 'hermes\n' >"$state_root/installed-agent"
  [[ "$(detect_installed_runtime)" == host ]]
)
runtime_detected_for_selected_agent() (
  local state_root
  HARNESS_STATE_DIRNAME=.selected-runtime-detection
  state_root="$(harness_state_root)"
  mkdir -p "$state_root/openshell/openclaw"
  printf '{}\n' >"$state_root/openshell/openclaw/profile.json"
  printf 'hermes\n' >"$state_root/installed-agent"
  HARNESS_AGENT=hermes
  [[ -z "$(detect_selected_agent_runtime)" ]]
  HARNESS_AGENT=openclaw
  [[ "$(detect_selected_agent_runtime)" == openshell ]]
  HARNESS_AGENT=""
  [[ -z "$(detect_selected_agent_runtime)" ]]
  [[ "$(detect_installed_runtime)" == openshell ]]
  rm -f -- "$state_root/installed-agent"
  ln -s "$state_root/openshell/openclaw/profile.json" "$state_root/installed-agent"
  expect_failure 'Refusing symlink in state path' detect_selected_agent_runtime
)
filtered_security_prerequisites() (
  local test_filter setup_log="$TEST_ROOT/filtered-live-setup"
  for test_filter in LIVE-32 LIVE-33 LIVE-34 LIVE-35 LIVE-37 LIVE-38 LIVE-39 LIVE-40 LIVE-41; do
    HARNESS_TEST_FILTER="$test_filter fixture"
    unset HARNESS_RESOURCE_TEST_PARENT
    filtered_live_needs_openclaw
  done
  HARNESS_TEST_FILTER='LIVE-40 fixture' HARNESS_RESOURCE_TEST_PARENT=existing
  if filtered_live_needs_openclaw; then return 1; fi
  HARNESS_TEST_FILTER='LIVE-36 fixture'
  if filtered_live_needs_openclaw; then return 1; fi
  HARNESS_TEST_FILTER='unknown case'
  if filtered_live_needs_openclaw; then return 1; fi
  gate() { printf '%s|%s|%s\n' "${HARNESS_TEST_FILTER:-}" "$1" "$2" >>"$setup_log"; }
  HARNESS_TEST_FILTER='LIVE-38 OpenClaw Landlock protects system paths'
  unset HARNESS_RESOURCE_TEST_PARENT
  source <(sed -n '/^if filtered_live_needs_openclaw; then$/,/^fi$/p' "$SCRIPT_DIR/test/openshell-integration-test.sh")
  cmp "$setup_log" <(printf '|filtered run prepares gateway and inference|preflight\n|filtered run provisions owned OpenClaw sandbox|install_agent\n')
  [[ "$HARNESS_TEST_FILTER" == 'LIVE-38 OpenClaw Landlock protects system paths' ]]
)
uninstall_autodetects_openshell() (
  local fixture
  fixture="$(mktemp -d "$TEST_ROOT/uninstall-runtime.XXXXXX")"
  trap 'rm -rf -- "$fixture"' EXIT
  export HOME="$fixture"
  mkdir -p "$HOME/$HARNESS_STATE_DIRNAME/openshell/openclaw"
  : >"$HOME/$HARNESS_STATE_DIRNAME/openshell/openclaw/profile.json"
  expect_failure 'pass --yes' env -u HARNESS_RUNTIME HOME="$HOME" \
    HARNESS_STATE_DIRNAME="$HARNESS_STATE_DIRNAME" \
    bash "$SCRIPT_DIR/uninstall.sh" --harness openclaw
)
runtime_supported() {
  HARNESS_RUNTIME="$1"
  HARNESS_AGENT="$2"
  validate_runtime
}
profile_paths() {
  HARNESS_AGENT=openclaw
  local first
  first="$(openshell_profile_dir)"
  HARNESS_AGENT=deepagents-code
  [[ "$first" != "$(openshell_profile_dir)" ]]
  HARNESS_AGENT=hermes
  [[ "$first" != "$(openshell_profile_dir)" ]]
  [[ "$first" == "$HOME/$HARNESS_STATE_DIRNAME/openshell/openclaw" ]]
}
dcode_connect_args() {
  HARNESS_AGENT=deepagents-code
  openshell_agent_exec() { printf '%s\n' "$@" >"$TEST_ROOT/dcode-connect-args"; }
  connect_openshell_agent
  cmp "$TEST_ROOT/dcode-connect-args" <(printf '%s\n' \
    --tty /usr/bin/env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy -u ALL_PROXY -u all_proxy \
    HARNESS_DCODE_API_KEY=not-needed DEEPAGENTS_CODE_NO_UPDATE_CHECK=1 DEEPAGENTS_CODE_ONBOARDING=0 \
    /home/node/.local/bin/dcode --no-interpreter)
}
dcode_onboard_failure_output() {
  HARNESS_AGENT=deepagents-code
  OPENSHELL_MODEL=test-model
  openshell_load_profile() { :; }
  openshell_assert_owned() { :; }
  openshell_wait_phase() { :; }
  openshell_wait_agent_config() { :; }
  openshell_agent_exec() {
    [[ "$1" != /usr/bin/curl ]] || return 0
    printf 'proxy http://user:secret@proxy.example.test:8080\n' >&2
    printf '\nfixture inference diagnostic\n' >&2
    head -c 9000 </dev/zero | tr '\0' x >&2
    return 23
  }
  local result rc=0
  result="$(onboard_openshell_agent 2>&1)" || rc=$?
  [[ "$rc" != 0 && "$result" == *'fixture inference diagnostic'* &&
     "$result" == *'Deep Agents Code inference failed (exit 23)'* &&
     "$result" == *'http://[REDACTED]@proxy.example.test:8080'* &&
     "$result" != *secret* && "$result" == *'[output truncated after 8192 characters]'* &&
     "${#result}" -lt 8500 ]]
}
dcode_output_safety() {
  local result
  result="$(openshell_print_dcode_output 'proxy http://user:secret@proxy.example.test:8080')"
  [[ "$result" == *'http://[REDACTED]@proxy.example.test:8080'* && "$result" != *secret* ]]
  result="$(openshell_print_dcode_output "$(head -c 9000 </dev/zero | tr '\0' x)")"
  [[ "${#result}" -lt 8300 && "$result" == *'[output truncated after 8192 characters]'* ]]
}
write_profile() {
  local dir
  dir="$(openshell_profile_dir)"
  mkdir -p "$dir"
  printf '%s\n' "$1" >"$dir/profile.json"
}
valid_profile='{"owner":"0123456789abcdef0123456789abcdef","name":"ahi-0123456789ab","gateway":"openshell","agent":"openclaw","model":"test-model"}'
profile_valid() {
  write_profile "$valid_profile"
  openshell_load_profile
  [[ "$OPENSHELL_MODEL" == test-model && "$OPENSHELL_NAME" == ahi-0123456789ab &&
     "$OPENSHELL_WORKSPACE" == default ]]
}
profile_workspace() {
  OPENSHELL_WORKSPACE=default
  write_profile '{"owner":"0123456789abcdef0123456789abcdef","name":"ahi-0123456789ab","gateway":"openshell","agent":"openclaw","model":"test-model","workspace":"team-a"}'
  openshell_load_profile
  [[ "$OPENSHELL_WORKSPACE" == team-a ]]
  openshell() {
    [[ "$OPENSHELL_WORKSPACE" == team-a ]]
    printf '{"sandboxes":[]}'
  }
  if openshell_resource_exists sandbox; then return 1; fi
}
profile_creation_persists_workspace() {
  HARNESS_AGENT="${1:-openclaw}"
  HARNESS_LLM_MODEL=test-model
  OPENSHELL_WORKSPACE=team-a
  ensure_openshell_cli() { :; }
  openshell_validate_shared_inference() { :; }
  openshell_verify_effective_pid_limit() { :; }
  uname() { printf 'Linux\n'; }
  docker() { :; }
  openshell_resource_exists() { return 1; }
  openshell_assert_owned() { :; }
  openshell() {
    case "$1" in
      sandbox) printf '%s\n' "$@" >"$TEST_ROOT/sandbox-create-args" ;;
      status | profile | provider) return 0 ;;
      *) return 1 ;;
    esac
  }
  install_openshell_agent
  node - "$(openshell_profile_dir)/profile.json" <<'JS'
const assert = require("node:assert/strict");
const profile = JSON.parse(require("node:fs").readFileSync(process.argv[2], "utf8"));
assert.equal(profile.workspace, "team-a");
JS
  [[ "$OPENSHELL_WORKSPACE" == team-a ]]
  if [[ "$HARNESS_AGENT" == deepagents-code ]]; then
    grep -Fxq 'FF_INMEM_CORE=false' "$TEST_ROOT/sandbox-create-args"
    grep -Fxq 'PYTHON_GRPC_BIND_HOST=::1' "$TEST_ROOT/sandbox-create-args"
  else
    ! grep -Fq 'FF_INMEM_CORE=' "$TEST_ROOT/sandbox-create-args"
    ! grep -Fq 'PYTHON_GRPC_BIND_HOST=' "$TEST_ROOT/sandbox-create-args"
  fi
}
build_network_case() {
  local mode="$1" expected="$2" ca_mode="${3:-none}" args_file="$TEST_ROOT/build-args"
  local cert_file="$TEST_ROOT/build-ca.pem"
  docker() { printf '%s\n' "$@" >"$args_file"; }
  if [[ "$mode" == unset ]]; then unset HARNESS_OPENSHELL_BUILD_NETWORK; else HARNESS_OPENSHELL_BUILD_NETWORK="$mode"; fi
  if [[ "$ca_mode" == enabled ]]; then
    printf 'test CA material\n' >"$cert_file"
    HARNESS_OPENSHELL_BUILD_CA_CERT="$cert_file"
  elif [[ "$ca_mode" == invalid ]]; then
    HARNESS_OPENSHELL_BUILD_CA_CERT="$TEST_ROOT/missing-ca.pem"
  else
    unset HARNESS_OPENSHELL_BUILD_CA_CERT
  fi
  openshell_build_image openclaw test-image --build-arg HERMES_OTEL_PLUGIN=test-plugin
  grep -Fxq -- HERMES_OTEL_PLUGIN=test-plugin "$args_file"
  if [[ "$expected" == host ]]; then
    grep -Fxq -- --network "$args_file"
    grep -Fxq -- host "$args_file"
  else
    refute grep -Fxq -- --network "$args_file"
  fi
  if [[ "$ca_mode" == enabled ]]; then
    grep -Fxq -- --secret "$args_file"
    grep -Fxq -- "id=harness-build-ca,src=$cert_file" "$args_file"
  else
    refute grep -Fxq -- --secret "$args_file"
  fi
}
build_network_rejects_unexpected_host() {
  openshell_build_image() { docker build --network host --build-arg HERMES_OTEL_PLUGIN=test-plugin; }
  expect_failure 'Expected failure' build_network_case unset default
}

provider_inference_boundary() {
  export HOME
  HOME="$(mktemp -d "$TEST_ROOT/provider.XXXXXX")"
  profile_creation_persists_workspace openclaw
  node - "$(openshell_profile_dir)/provider.json" "$HARNESS_IR_PORT" <<'JS'
const assert = require("node:assert/strict");
const provider = JSON.parse(require("node:fs").readFileSync(process.argv[2], "utf8"));
assert.deepEqual(provider.credentials, []);
assert.deepEqual(provider.endpoints, [{
  host: "host.openshell.internal", port: Number(process.argv[3]), protocol: "rest",
  access: "read-write", enforcement: "enforce"
}]);
assert.ok(provider.binaries.includes("/usr/local/bin/node"));
JS
}

profile_invalid() {
  write_profile "$1"
  expect_failure 'Could not read the OpenShell ownership profile' openshell_load_profile
}
profile_missing() {
  expect_failure 'No OpenShell profile' openshell_load_profile
}
profile_symlink() {
  local dir
  dir="$(openshell_profile_dir)"
  mkdir -p "$dir"
  printf '%s' "$valid_profile" >"$TEST_ROOT/target.json"
  ln -s "$TEST_ROOT/target.json" "$dir/profile.json"
  expect_failure '[Ss]ymlink' openshell_load_profile
}
owned() {
  openshell() { printf '{"labels":{"agent-harness.owner":"0123456789abcdef0123456789abcdef"}}'; }
  openshell_assert_owned
}
unowned() {
  openshell() { printf '{"labels":{"agent-harness.owner":"someone-else"}}'; }
  expect_failure 'unowned sandbox' openshell_assert_owned
}
unavailable() {
  openshell() { return 1; }
  expect_failure 'Cannot inspect sandbox' openshell_assert_owned
}
resource_case() {
  local kind="$1" data="$2" expectation="$3"
  openshell() { printf '%s' "$data"; }
  if [[ "$expectation" == present ]]; then
    openshell_resource_exists "$kind"
  elif [[ "$expectation" == absent ]]; then
    if openshell_resource_exists "$kind"; then return 1; fi
  else
    expect_failure 'Invalid OpenShell resource response' openshell_resource_exists "$kind"
  fi
}
resource_unavailable() {
  openshell() { return 1; }
  expect_failure 'Cannot list OpenShell' openshell_resource_exists sandbox
}
version_case() {
  local version="$1"
  openshell() { printf 'openshell %s' "$version"; }
  openshell_configure_managed_gateway_pid_limit() { :; }
  if [[ "$version" == "$HARNESS_OPENSHELL_VERSION" ]]; then
    ensure_openshell_cli
  else
    expect_failure 'refusing to replace' ensure_openshell_cli
  fi
}
resolve_bind_host() { printf '127.0.0.1'; }
docker() {
  printf '{"8000/tcp":[{"HostIp":"127.0.0.1","HostPort":"%s"}]}' "$HARNESS_IR_PORT"
}
invalid_bind() {
  resolve_bind_host() { printf '0.0.0.0'; }
  expect_failure 'must not be LAN-published' openshell_validate_shared_inference
}
invalid_port() {
  HARNESS_IR_PORT="$1"
  expect_failure 'must be between 1 and 65535' openshell_validate_shared_inference
}
invalid_publication() {
  local binding="$1"
  docker() { printf '%s' "$binding"; }
  expect_failure 'Refusing non-loopback or mismatched' openshell_validate_shared_inference
}
missing_ir() {
  docker() { return 1; }
  expect_failure 'Shared IR container is not available' openshell_validate_shared_inference
}
model_response() {
  local code="$1" response="$2" expected="$3"
  node - "$TEST_ROOT/port" "$code" "$response" <<'JS' &
const fs = require("node:fs");
const http = require("node:http");
const [file, status, response] = process.argv.slice(2);
const server = http.createServer((req, res) => {
  if (req.url !== "/v1/models") { res.writeHead(404); res.end(); return; }
  res.writeHead(Number(status), {"content-type": "application/json"});
  res.end(response);
});
server.listen(0, "127.0.0.1", () => fs.writeFileSync(file, String(server.address().port)));
JS
  MODEL_SERVER_PID=$!
  trap 'kill "$MODEL_SERVER_PID"; wait "$MODEL_SERVER_PID" 2>/dev/null || true; rm -f "$TEST_ROOT/port"' EXIT
  local attempt
  for attempt in {1..100}; do
    [[ ! -s "$TEST_ROOT/port" ]] || break
    sleep 0.05
  done
  [[ -s "$TEST_ROOT/port" ]]
  HARNESS_IR_PORT="$(cat "$TEST_ROOT/port")"
  if [[ "$expected" == pass ]]; then
    openshell_validate_shared_inference
  else
    expect_failure 'Shared inference is unavailable' openshell_validate_shared_inference
  fi
}
mock_lifecycle() {
  write_profile "$valid_profile"
  rm -f -- "$(openshell_profile_dir)/removed-profile.json"
  MOCK_SANDBOX_PRESENT=1
  MOCK_PROVIDER_PRESENT=1
  MOCK_OWNER="$OPENSHELL_OWNER"
  MOCK_DELETE_STALL=0
  MOCK_PROFILE_PRESENT=1
  MOCK_PROFILE_DELETE_FAIL=0
  : >"$TEST_ROOT/actions"
  openshell() {
    case "$1 $2" in
      'sandbox get') printf '{"labels":{"agent-harness.owner":"%s"}}' "$MOCK_OWNER" ;;
      'sandbox list')
        if [[ "$MOCK_SANDBOX_PRESENT" == 1 ]]; then
          printf '{"sandboxes":[{"name":"%s"}]}' "$OPENSHELL_NAME"
        else
          printf '{"sandboxes":[]}'
        fi ;;
      'provider list')
        if [[ "$MOCK_PROVIDER_PRESENT" == 1 ]]; then
          printf '{"providers":[{"name":"%s"}]}' "$OPENSHELL_NAME"
        else
          printf '{"providers":[]}'
        fi ;;
      'profile list')
        if [[ "$MOCK_PROFILE_PRESENT" == 1 ]]; then
          printf '[{"name":"%s","type":"provider"}]' "$OPENSHELL_NAME"
        else
          printf '[]'
        fi ;;
      'sandbox delete')
        printf 'sandbox delete\n' >>"$TEST_ROOT/actions"
        [[ "$MOCK_DELETE_STALL" == 1 ]] || MOCK_SANDBOX_PRESENT=0 ;;
      'provider delete')
        printf 'provider delete\n' >>"$TEST_ROOT/actions"
        MOCK_PROVIDER_PRESENT=0 ;;
      'profile delete')
        printf 'profile delete\n' >>"$TEST_ROOT/actions"
        [[ "$MOCK_PROFILE_DELETE_FAIL" == 1 ]] && return 1
        MOCK_PROFILE_PRESENT=0 ;;
      *) printf 'Unexpected mocked CLI call: %s\n' "$*" >&2; return 1 ;;
    esac
  }
}
removal_success() {
  mock_lifecycle
  remove_openshell_agent
  [[ ! -f "$(openshell_profile_dir)/profile.json" ]]
  cmp <(printf '%s\n' "$valid_profile") "$(openshell_profile_dir)/removed-profile.json"
  cmp <(printf 'sandbox delete\nprovider delete\nprofile delete\n') "$TEST_ROOT/actions"
}
removed_sandbox_allows_ir_port_change() {
  mock_lifecycle
  atomic_write_file "$(openshell_profile_dir)/provider.json" \
    '{"endpoints":[{"host":"host.openshell.internal","port":8010}]}'
  remove_openshell_agent
  local provider
  provider="$(openshell_profile_dir)/provider.json"
  [[ -f "$provider" ]]
  HARNESS_IR_PORT=8011
  openshell_validate_recorded_ir_port
}
removal_unowned() {
  mock_lifecycle
  MOCK_OWNER=someone-else
  expect_failure 'unowned sandbox' remove_openshell_agent
  [[ ! -s "$TEST_ROOT/actions" ]]
  [[ -f "$(openshell_profile_dir)/profile.json" ]]
}
removal_pending() {
  mock_lifecycle
  MOCK_DELETE_STALL=1
  sleep() { :; }
  expect_failure 'cleanup is pending' remove_openshell_agent
  [[ -f "$(openshell_profile_dir)/profile.json" ]]
  cmp <(printf 'sandbox delete\n') "$TEST_ROOT/actions"
}
removal_deletes_orphaned_profile() {
  mock_lifecycle
  MOCK_PROVIDER_PRESENT=0
  remove_openshell_agent
  cmp <(printf 'sandbox delete\nprofile delete\n') "$TEST_ROOT/actions"
  [[ ! -f "$(openshell_profile_dir)/profile.json" ]]
  [[ -f "$(openshell_profile_dir)/removed-profile.json" ]]
}
removal_profile_failure_retains_identity_for_retry() {
  mock_lifecycle
  MOCK_PROVIDER_PRESENT=0
  MOCK_PROFILE_DELETE_FAIL=1
  expect_failure 'Could not delete OpenShell provider profile' remove_openshell_agent
  [[ -f "$(openshell_profile_dir)/profile.json" ]]
  [[ ! -e "$(openshell_profile_dir)/removed-profile.json" ]]
  MOCK_PROFILE_DELETE_FAIL=0
  remove_openshell_agent
  [[ ! -f "$(openshell_profile_dir)/profile.json" ]]
  [[ -f "$(openshell_profile_dir)/removed-profile.json" ]]
  [[ "$(grep -c '^profile delete$' "$TEST_ROOT/actions")" == 2 ]]
}
removal_uses_installation_lock() {
  mock_lifecycle
  with_state_lock() {
    [[ "$1" == "openshell-openclaw" ]]
    shift
    "$@"
  }
  remove_openshell_agent
  grep -Fxq 'sandbox delete' "$TEST_ROOT/actions"
  grep -Fxq 'profile delete' "$TEST_ROOT/actions"
}
runner_failure_propagation() {
  expect_failure 'not ok 1 - intentional failure' bash -c '
    set -euo pipefail
    source "$1/test/openshell-test-lib.sh"
    trap '\''rm -f "$TEST_LOG"'\'' EXIT
    fail_before_success() { false; printf "This must never run\n"; }
    run_case "intentional failure" fail_before_success
    finish_tests
  ' _ "$SCRIPT_DIR"
}

dcode_constraint_pinned() {
  local dockerfile="$1"
  grep -Fq 'if [[ "$1" == deepagents-code ]]; then' "$dockerfile" || return 1
  grep -Fq 'langgraph-api==0.19.0' "$dockerfile" || return 1
  grep -Fq 'export UV_CONSTRAINT=/tmp/harness-dcode-constraints.txt' "$dockerfile"
}

dcode_constraint_rejects_incomplete() {
  local dockerfile="$TEST_ROOT/incomplete-dcode.Dockerfile"
  printf '%s\n' 'export UV_CONSTRAINT=/tmp/harness-dcode-constraints.txt' >"$dockerfile"
  refute dcode_constraint_pinned "$dockerfile"
  printf '%s\n' 'if [[ "$1" == deepagents-code ]]; then' 'export UV_CONSTRAINT=/tmp/harness-dcode-constraints.txt' >"$dockerfile"
  refute dcode_constraint_pinned "$dockerfile"
  printf '%s\n' 'langgraph-api==0.19.0' 'export UV_CONSTRAINT=/tmp/harness-dcode-constraints.txt' >"$dockerfile"
  refute dcode_constraint_pinned "$dockerfile"
}

printf 'TAP version 13\n'
run_case 'OpenClaw startup exports private SQLite temp before Node and initializes FTS5' startup_fresh
run_case 'OpenClaw startup replaces an inherited SQLite temp path' startup_inherited_temp
run_case 'OpenClaw startup restricts an existing SQLite temp directory to mode 700' startup_private_temp
run_case 'OpenClaw restart preserves config token and database content' startup_restart
run_case 'OpenClaw model change survives startup with the original sandbox environment' startup_model_switch
run_case 'OpenClaw startup fails before Node when SQLite temp creation fails' startup_blocked_temp
run_case 'OpenClaw startup fails before Node when SQLite temp permissions cannot be secured' startup_permissions_failure
run_case 'Deep Agents Code startup configures and persists its provider model' dcode_startup
run_case 'legacy sandboxes use native config readiness without a model marker' legacy_model_readiness
run_case 'runtime defaults to OpenShell noninteractively' runtime_default
run_case 'host runtime remains an explicit override' runtime_explicit_host
run_case 'runtime detection follows persisted AHI state' runtime_detected_from_state
run_case 'runtime detection honors the selected agent in mixed deployments' runtime_detected_for_selected_agent
run_case 'filtered security cases prepare their required OpenClaw sandbox' filtered_security_prerequisites
run_case 'uninstall detects OpenShell state without an explicit runtime' uninstall_autodetects_openshell
run_case 'host runtime remains supported' runtime_supported host openclaw
run_case 'OpenClaw supports OpenShell' runtime_supported openshell openclaw
run_case 'Deep Agents Code supports OpenShell' runtime_supported openshell deepagents-code
run_case 'Deep Agents Code connect supplies placeholder key without storing it' dcode_connect_args
run_case 'Deep Agents Code inference failure retains diagnostic output and exit status' dcode_onboard_failure_output
run_case 'Deep Agents Code diagnostics redact proxy credentials and cap output' dcode_output_safety
run_case 'Hermes supports OpenShell' runtime_supported openshell hermes
run_case 'unsupported agent rejected' expect_failure 'supports openclaw, deepagents-code and hermes only' runtime_supported openshell invalid-agent
run_case 'invalid runtime rejected' expect_failure 'Unknown runtime' runtime_supported invalid openclaw
run_case 'agent profile paths are separate' profile_paths
run_case 'valid persisted profile loads' profile_valid
run_case 'saved workspace overrides caller defaults for OpenShell commands' profile_workspace
rm -rf -- "$HOME/$HARNESS_STATE_DIRNAME"
run_case 'new ownership profiles persist the selected workspace' profile_creation_persists_workspace openclaw
run_case 'Docker build uses default networking by default' build_network_case unset default
run_case 'default network test rejects an unexpected host-network flag' build_network_rejects_unexpected_host
run_case 'Docker build can opt in to host networking' build_network_case host host
run_case 'Docker build rejects invalid networking mode' expect_failure 'HARNESS_OPENSHELL_BUILD_NETWORK must be default or host' build_network_case invalid default
run_case 'Docker build passes optional CA only as BuildKit secret' build_network_case unset default enabled
run_case 'Docker build rejects an invalid optional CA path' expect_failure 'HARNESS_OPENSHELL_BUILD_CA_CERT must name a readable regular file' build_network_case unset default invalid
run_case 'inference provider has one enforced endpoint and no credentials' provider_inference_boundary
run_case 'live credential fixture reuses the already-built OpenClaw image' node -e 'const fs=require("node:fs"),assert=require("node:assert/strict");const s=fs.readFileSync(process.argv[1],"utf8");assert.match(s,/fixture_image=agent-harness-openclaw-openshell:local/);assert.match(s,/--entrypoint node "\$fixture_image"/);assert.doesNotMatch(s,/node:24\.21\.0-bookworm/)' "$SCRIPT_DIR/test/openshell-integration-test.sh"
run_case 'Deep Agents Code sandbox uses Python in-memory runtime and native loopback' profile_creation_persists_workspace deepagents-code
# Each test gets a subshell, but fixtures on disk must also be reset between cases.
rm -rf -- "$HOME/$HARNESS_STATE_DIRNAME"
run_case 'missing profile rejected' profile_missing
run_case 'symlinked profile rejected' profile_symlink
rm -rf -- "$HOME/$HARNESS_STATE_DIRNAME"
run_case 'malformed profile rejected' profile_invalid '{'
run_case 'wrong agent profile rejected' profile_invalid "${valid_profile/openclaw/hermes}"
run_case 'invalid owner profile rejected' profile_invalid "${valid_profile/0123456789abcdef0123456789abcdef/invalid}"
run_case 'newline in model rejected' profile_invalid "${valid_profile/test-model/test\\nmodel}"
run_case 'matching ownership accepted' owned
run_case 'mismatched ownership rejected' unowned
run_case 'unavailable gateway is not treated as owned' unavailable
run_case 'existing sandbox found' resource_case sandbox '{"sandboxes":[{"name":"ahi-0123456789ab"}]}' present
run_case 'absent sandbox returns false' resource_case sandbox '{"sandboxes":[]}' absent
run_case 'existing provider found' resource_case provider '{"providers":[{"name":"ahi-0123456789ab"}]}' present
run_case 'paginated response rejected' resource_case sandbox '{"sandboxes":[],"next_page_token":"more"}' invalid
run_case 'malformed resource JSON rejected' resource_case sandbox '{' invalid
run_case 'unexpected resource schema rejected' resource_case sandbox '{"providers":[]}' invalid
run_case 'list failure is not treated as absence' resource_unavailable
run_case 'pinned CLI version accepted' version_case "$HARNESS_OPENSHELL_VERSION"
run_case 'different CLI version rejected' version_case "${HARNESS_OPENSHELL_VERSION}-different"
run_case 'LAN bind rejected' invalid_bind
for port in invalid 0 65536; do
  run_case "invalid IR port $port rejected" invalid_port "$port"
done
run_case 'LAN Docker publication rejected' invalid_publication '{"8000/tcp":[{"HostIp":"0.0.0.0","HostPort":"8010"}]}'
run_case 'extra IPv6 Docker publication rejected' invalid_publication '{"8000/tcp":[{"HostIp":"127.0.0.1","HostPort":"8010"},{"HostIp":"::","HostPort":"8010"}]}'
run_case 'wrong Docker port rejected' invalid_publication '{"8000/tcp":[{"HostIp":"127.0.0.1","HostPort":"8020"}]}'
run_case 'missing Docker publication rejected' invalid_publication '{}'
run_case 'missing IR container rejected' missing_ir
run_case 'served model accepted through HTTP API' model_response 200 '{"data":[{"id":"test-model"}]}' pass
run_case 'unserved model rejected through HTTP API' model_response 200 '{"data":[{"id":"another-model"}]}' fail
run_case 'HTTP failure rejected' model_response 503 '{"error":"unavailable"}' fail
run_case 'malformed model JSON rejected' model_response 200 '{' fail
run_case 'owned removal deletes in order and archives state' removal_success
run_case 'removed sandbox does not block inference-router port changes' removed_sandbox_allows_ir_port_change
run_case 'unowned removal performs no deletion' removal_unowned
run_case 'pending removal retains ownership and provider' removal_pending
run_case 'orphaned provider profile is removed when the provider is absent' removal_deletes_orphaned_profile
run_case 'profile deletion failure retains ownership record for retry' removal_profile_failure_retains_identity_for_retry
run_case 'sandbox removal uses the per-agent installation lock' removal_uses_installation_lock
run_case 'test runner propagates an intermediate assertion failure' runner_failure_propagation
run_case 'Docker build context includes model configuration helper' bash -c '
  grep -Fxq "!openshell/model-config.mjs" "$1/.dockerignore"
  grep -Fxq "COPY openshell/model-config.mjs /opt/harness/model-config.mjs" "$1/openshell/Dockerfile"
  grep -Fq "if [[ \"\$1\" == deepagents-code ]]; then" "$1/openshell/Dockerfile"
  grep -Fq "export UV_CONSTRAINT=/tmp/harness-dcode-constraints.txt" "$1/openshell/Dockerfile"
' _ "$SCRIPT_DIR"
run_case 'Deep Agents sandbox pins the validated LangGraph API dependency' dcode_constraint_pinned "$SCRIPT_DIR/openshell/Dockerfile"
run_case 'Deep Agents sandbox pin check rejects incomplete configuration' dcode_constraint_rejects_incomplete
run_case 'Docker build context ships the sandbox telemetry helper and the OpenClaw exporter plugin' bash -c '
  grep -Fxq "!openshell/observability-config.mjs" "$1/.dockerignore"
  grep -Fxq "COPY openshell/observability-config.mjs /opt/harness/observability-config.mjs" "$1/openshell/Dockerfile"
  grep -Fq "diagnostics-otel@" "$1/openshell/Dockerfile"
' _ "$SCRIPT_DIR"
run_case 'Dcode provider policy allows its pinned Python and avoids nested interpreter' bash -c '
  grep -Fq "/home/node/.local/share/uv/python/cpython-*/bin/python*" "$1/scripts/lib/openshell.sh"
  grep -Fq "HARNESS_DCODE_API_KEY=not-needed DEEPAGENTS_CODE_NO_UPDATE_CHECK=1" "$1/scripts/lib/openshell.sh"
  grep -Fq "/home/node/.local/bin/dcode --no-interpreter" "$1/scripts/lib/openshell.sh"
  ! grep -Fq "agent_env+=(--env \"HARNESS_DCODE_API_KEY=not-needed\")" "$1/scripts/lib/openshell.sh"
' _ "$SCRIPT_DIR"
run_case 'installer documents OpenShell as the default runtime' bash -c 'bash "$1/install.sh" --help | grep -q "default: openshell"' _ "$SCRIPT_DIR"
run_case 'uninstaller documents state-based runtime detection' bash -c 'bash "$1/uninstall.sh" --help | grep -q "detect from AHI state"' _ "$SCRIPT_DIR"
run_case 'invalid runtime CLI fails before setup' expect_failure 'Unknown runtime' bash "$SCRIPT_DIR/install.sh" --runtime invalid --non-interactive
run_case 'host connect is rejected' expect_failure 'connect.*openshell|OpenShell' bash "$SCRIPT_DIR/install.sh" connect --runtime host
run_case 'sandbox removal requires consent' expect_failure 'pass --yes' bash "$SCRIPT_DIR/uninstall.sh" --runtime openshell --harness openclaw
run_case 'scoped sandbox removal requires OpenShell runtime' expect_failure 'requires --runtime openshell' bash "$SCRIPT_DIR/uninstall.sh" --runtime host --sandbox-only --yes
run_case 'live suite requires explicit opt-in' expect_failure 'Set HARNESS_RUN_OPENSHELL_INTEGRATION=1' \
  env -u HARNESS_RUN_OPENSHELL_INTEGRATION bash "$SCRIPT_DIR/test/openshell-integration-test.sh"
if [[ "${HARNESS_TEST_SKIP_NESTED:-0}" != 1 ]]; then
  run_case 'managed Qwen inference regression suite' bash "$SCRIPT_DIR/test/managed-inference-test.sh"
  run_case 'model switch and complete uninstall regression suite' bash "$SCRIPT_DIR/test/model-lifecycle-test.sh"
  run_case 'Qwen local-model defaults regression suite' node --test "$SCRIPT_DIR/test/model-defaults-test.mjs"
fi
run_case 'interactive policy differs only in PTY paths and OpenClaw identity' node -e '
  const fs=require("node:fs"),assert=require("node:assert/strict"),root=process.argv[1];
  const normalize=s=>s.split("\n").filter(x=>x.trim()&&!x.trim().startsWith("#")).join("\n");
  const base=fs.readFileSync(`${root}/openshell/policy.yaml`,"utf8");
  const interactive=fs.readFileSync(`${root}/openshell/interactive-policy.yaml`,"utf8");
  for(const p of ["/dev/ptmx","/dev/pts"]) assert.equal(interactive.split(`    - ${p}\n`).length,2);
  const identity="process:\n  run_as_user: \"1500\"\n  run_as_group: \"1500\"";
  assert.ok(base.includes(identity));
  assert.equal(normalize(interactive.replace("    - /dev/ptmx\n","").replace("    - /dev/pts\n","")),normalize(base.replace(identity,"")));
' "$SCRIPT_DIR"
policy_paths() {
  [[ "$(openshell_policy_path openclaw)" == "$1/openshell/policy.yaml" ]]
  [[ "$(openshell_policy_path deepagents-code)" == "$1/openshell/interactive-policy.yaml" ]]
  [[ "$(openshell_policy_path hermes)" == "$1/openshell/interactive-policy.yaml" ]]
}
run_case 'OpenClaw uses base policy and interactive agents use PTY policy' policy_paths "$SCRIPT_DIR"
run_case 'OpenClaw image selects UID 1500 without changing interactive agents' node -e '
  const fs=require("node:fs"),assert=require("node:assert/strict"),root=process.argv[1];
  const dockerfile=fs.readFileSync(`${root}/openshell/Dockerfile`,"utf8");
  assert.match(dockerfile,/if \[ "\$HARNESS_AGENT" = openclaw \]/);
  assert.match(dockerfile,/groupmod -g 1500 node.*usermod -u 1500 -g 1500 node/);
' "$SCRIPT_DIR"
run_case 'sandbox policies require Landlock enforcement' node -e '
  const fs=require("node:fs"),assert=require("node:assert/strict"),root=process.argv[1];
  for(const file of ["policy.yaml","interactive-policy.yaml"]) {
    const policy=fs.readFileSync(`${root}/openshell/${file}`,"utf8");
    assert.match(policy,/^landlock:\s*\n  compatibility: hard_requirement\s*$/m);
    assert.doesNotMatch(policy,/^  compatibility: best_effort\s*$/m);
  }
' "$SCRIPT_DIR"
run_case 'sandbox policy docs cover static and live updates' bash -c '
  doc="$1/docs/user-guide/agentic-ai-security/agent-sandboxing.md"
  grep -Fq "openshell/policy.yaml" "$doc"
  grep -Fq "openshell/interactive-policy.yaml" "$doc"
  grep -Fq "./install.sh --runtime openshell --harness hermes --non-interactive" "$doc"
  grep -Fq "openshell policy update" "$doc"
  grep -Fq "custom-policy.json" "$doc"
  grep -Fq "openshell policy set" "$doc"
  grep -Fq "openshell policy get" "$doc"
  grep -Fq "openshell policy list" "$doc"
  grep -Fq "does not replace an already-owned sandbox" "$doc"
  grep -Fq "take effect only" "$doc"
  grep -Fq "https://docs.nvidia.com/openshell/v0.1.5/how-it-works/policies/schema" "$doc"
  grep -Fq "https://docs.nvidia.com/openshell/v0.1.5/how-it-works/policies/manage-policies" "$doc"
  grep -Fq "https://docs.nvidia.com/openshell/v0.1.5/tutorials/first-network-policy" "$doc"
' _ "$SCRIPT_DIR"
run_case 'Hermes config changes are staged and atomically published' hermes_config_staged
run_case 'OpenClaw smoke checks disable thinking' bash -c '
  grep -Fq -- "--thinking off" "$1"
  grep -Fq -- "--thinking off" "$2"
' _ "$SCRIPT_DIR/scripts/lib/agents.sh" "$SCRIPT_DIR/scripts/lib/openshell.sh"
run_case 'protected write probes reject successful opens even when cleanup fails' node -e '
  const fs = require("node:fs"), vm = require("node:vm"), assert = require("node:assert/strict");
  const script = fs.readFileSync(`${process.argv[1]}/test/openshell-integration-test.sh`, "utf8");
  for (const [start, end, pattern, readonlyError] of [
    ["filesystem_boundaries() {", "sandbox_boundaries() {", /exec_in "\$agent" \/usr\/local\/bin\/node -e '\''([\s\S]*?)'\''/, true],
    ["landlock_policy_active() {", "openclaw_uid_boundary() {", /exec_in openclaw \/usr\/local\/bin\/node -e '\''([\s\S]*?)'\''/, false]
  ]) {
    const body = script.split(start)[1]?.split(end)[0];
    const match = body?.match(pattern);
    assert.ok(match, "Missing protected write probe");
    for (const scenario of ["denied", "allowed", "close", "unlink", ...(readonlyError ? ["readonly"] : [])]) {
      const error = code => Object.assign(new Error(code), {code});
      const mockFs = {
        existsSync: () => false, writeFileSync: () => {}, readFileSync: () => "token",
        statSync: () => ({uid: 1500, mode: 0o200}),
        openSync: (path, flags) => {
          if (flags !== "wx") return 1;
          if (scenario === "denied") throw error("EACCES");
          if (scenario === "readonly") throw error("EROFS");
          return 2;
        },
        closeSync: descriptor => { if (descriptor === 2 && scenario === "close") throw error("EACCES"); },
        unlinkSync: path => { if (path.startsWith("/opt/harness/") && scenario === "unlink") throw error("EPERM"); }
      };
      const context = {
        require: name => name === "node:fs" ? mockFs : {randomBytes: () => ({toString: () => "token"})},
        process: {getuid: () => 1500, argv: []}
      };
      if (scenario === "denied" || scenario === "readonly") assert.doesNotThrow(() => vm.runInNewContext(match[1], context));
      else assert.throws(() => vm.runInNewContext(match[1], context), undefined, `${scenario} must fail`);
    }
  }
' "$SCRIPT_DIR"
run_case 'local gateway identity check rejects invalid identities and capabilities' node --input-type=module -e '
  import fs from "node:fs";
  import path from "node:path";
  import assert from "node:assert/strict";
  import {pathToFileURL} from "node:url";
  const {inspectGateway} = await import(pathToFileURL(`${process.argv[1]}/test/openshell-gateway-identity.mjs`));
  const root = fs.mkdtempSync(path.join(process.argv[2], "gateway-proc-"));
  fs.mkdirSync(`${root}/net`); fs.mkdirSync(`${root}/123/fd`, {recursive: true});
  fs.mkdirSync(`${root}/123/task/123`, {recursive: true});
  fs.mkdirSync(`${root}/123/task/124`, {recursive: true});
  fs.writeFileSync(`${root}/net/tcp`, "header\n0: 0100007F:4506 00000000:0000 0A 0 0 0 1000 0 12345\n");
  fs.writeFileSync(`${root}/123/comm`, "openshell-gatew\n");
  fs.symlinkSync("socket:[12345]", `${root}/123/fd/8`);
  const info = {server: "https://127.0.0.1:17670"};
  const writeStatus = ({uid = "1000", effective = "0", permitted = "0", inheritable = "0", bounding = "ff", noNewPrivileges = "0"} = {}, target = `${root}/123/status`) =>
    fs.writeFileSync(target, `Uid:\t${uid}\t${uid}\t${uid}\t${uid}\nCapEff:\t${effective}\nCapPrm:\t${permitted}\nCapInh:\t${inheritable}\nCapBnd:\t${bounding}\nNoNewPrivs:\t${noNewPrivileges}\n`);
  writeStatus();
  writeStatus({}, `${root}/123/task/123/status`);
  writeStatus({}, `${root}/123/task/124/status`);
  assert.deepEqual(inspectGateway(info, root), {uid: "1000", bounding: "ff", noNewPrivileges: "0"});
  fs.writeFileSync(`${root}/net/tcp`, "header\n0: 00000000:4506 00000000:0000 0A 0 0 0 1000 0 12345\n");
  assert.throws(() => inspectGateway(info, root), /No matching local gateway listener/);
  fs.writeFileSync(`${root}/net/tcp`, "header\n0: 0100007F:4506 00000000:0000 0A 0 0 0 1000 0 12345\n");
  for (const bad of [{uid: "0"}, {uid: "1500"}, {uid: "bad"}, {effective: "1"}, {permitted: "1"}, {inheritable: "1"}, {bounding: ""}, {noNewPrivileges: ""}]) {
    writeStatus(bad); assert.throws(() => inspectGateway(info, root));
  }
  writeStatus();
  writeStatus({effective: "1"}, `${root}/123/task/124/status`);
  assert.throws(() => inspectGateway(info, root), /thread 124 CapEff/);
  writeStatus({}, `${root}/123/task/124/status`);
  fs.rmSync(`${root}/123/task/123`, {recursive: true});
  assert.throws(() => inspectGateway(info, root), /main thread is missing/);
  fs.mkdirSync(`${root}/123/task/123`);
  writeStatus({}, `${root}/123/task/123/status`);
  assert.throws(() => inspectGateway({server: "https://192.0.2.1:17670"}, root), /local IPv4/);
  assert.throws(() => inspectGateway({server: "https://127.0.0.1:17671"}, root), /listener/);
  fs.mkdirSync(`${root}/124/fd`, {recursive: true});
  fs.writeFileSync(`${root}/124/comm`, "openshell-gatew\n");
  fs.symlinkSync("socket:[12345]", `${root}/124/fd/8`);
  assert.throws(() => inspectGateway(info, root), /one matching gateway/);
' "$SCRIPT_DIR" "$TEST_ROOT"
run_case 'LIVE-41 allows only the nine named executable candidates' node -e '
  const fs=require("node:fs"),path=require("node:path"),vm=require("node:vm"),assert=require("node:assert/strict");
  const source=fs.readFileSync(`${process.argv[1]}/test/openshell-integration-test.sh`,"utf8");
  const match=source.match(/restricted_tool_surface_openclaw\(\) \{\n  exec_in openclaw \/usr\/local\/bin\/node -e '\''([\s\S]*?)'\''\n\}/);
  assert.ok(match,"Missing LIVE-41 probe");
  const permitted=["cc","gcc","g++","make","as","ld","curl","wget","ip"];
  function run(available,exitStatus=0) {
    const lines=[];
    const mockFs={constants:{X_OK:1},accessSync(candidate){
      if(!available.includes(path.basename(candidate)))throw Object.assign(Error("missing"),{code:"ENOENT"});
    }};
    const context={require(name){
      if(name==="node:fs")return mockFs;
      if(name==="node:path")return path;
      if(name==="node:child_process")return {spawnSync(){return {status:exitStatus}}};
      throw Error(`Unexpected module: ${name}`);
    },process:{env:{PATH:"/fixture"}},console:{log(value){lines.push(value)}}};
    vm.runInNewContext(match[1],context);
    return lines.join("\n");
  }
  assert.match(run(permitted),/cc: \/fixture\/cc/);
  assert.match(run(permitted,1),/cc: \/fixture\/cc/);
  assert.match(run([]),/none/);
  for(const candidate of ["clang","clang++","cmake","ninja","cargo","rustc","ping","nc","ncat","nmap","tcpdump","traceroute","dig"]) {
    assert.throws(()=>run([...permitted,candidate],1),error=>error.message.includes(`Unapproved candidate tools can execute: ${candidate}:`));
  }
' "$SCRIPT_DIR"
uid_tool_retry_regression() (
  # shellcheck disable=SC1090
  source <(sed -n '/^openclaw_uid_tool() {/,/^}/p' "$SCRIPT_DIR/test/openshell-integration-test.sh")
  local scenario count_file
  focused_agent_run() { shift; "$@"; }
  exec_in() {
    case "$2" in
      /home/node/.local/bin/openclaw)
        local count=0
        [[ ! -s "$count_file" ]] || read -r count <"$count_file"
        count=$((count + 1))
        printf '%s\n' "$count" >"$count_file"
        case "$scenario" in
          missing) printf '%s\n' '{"status":"ok","result":{"meta":{"toolSummary":{"tools":[]}}}}' ;;
          retry) if [[ "$count" == 1 ]]; then printf '%s\n' '{"status":"ok","result":{"meta":{"toolSummary":{"tools":[]}}}}'; else printf '%s\n' '{"status":"ok","result":{"meta":{"toolSummary":{"tools":["exec"],"failures":0}}}}'; fi ;;
          wrong|capability|no_new_privileges) printf '%s\n' '{"status":"ok","result":{"meta":{"toolSummary":{"tools":["exec"],"failures":0}}}}' ;;
          tool_failure) printf '%s\n' '{"status":"ok","result":{"meta":{"toolSummary":{"tools":["exec"],"failures":1}}}}' ;;
          invalid) printf '%s\n' 'invalid-json' ;;
          invocation_failure) return 7 ;;
        esac ;;
      /usr/bin/cat)
        local uid=1500 capability=0 no_new_privileges=1
        [[ "$scenario" != wrong ]] || uid=0
        [[ "$scenario" != capability ]] || capability=1
        [[ "$scenario" != no_new_privileges ]] || no_new_privileges=0
        printf 'Uid:\t%s\t%s\t%s\t%s\nGid:\t1500\t1500\t1500\t1500\nCapInh:\t0\nCapPrm:\t0\nCapEff:\t%s\nCapBnd:\t0\nCapAmb:\t0\nNoNewPrivs:\t%s\n' "$uid" "$uid" "$uid" "$uid" "$capability" "$no_new_privileges" ;;
      /bin/rm) : ;;
      *) return 1 ;;
    esac
  }
  for scenario in retry missing wrong capability no_new_privileges tool_failure invalid invocation_failure; do
    count_file="$TEST_ROOT/uid-attempts-$scenario"
    case "$scenario" in
      retry) openclaw_uid_tool ;;
      missing) expect_failure 'after 3 attempts' openclaw_uid_tool ;;
      wrong) expect_failure 'Agent tool identity Uid is not 1500' openclaw_uid_tool ;;
      capability) expect_failure 'Agent tool CapEff is not empty' openclaw_uid_tool ;;
      no_new_privileges) expect_failure 'Agent tool no-new-privileges is not enabled' openclaw_uid_tool ;;
      tool_failure) expect_failure 'tool failure' openclaw_uid_tool ;;
      invalid) expect_failure 'SyntaxError' openclaw_uid_tool ;;
      invocation_failure) expect_failure 'invocation failed' openclaw_uid_tool ;;
    esac
    read -r count <"$count_file"
    case "$scenario" in retry) [[ "$count" == 2 ]] ;; missing) [[ "$count" == 3 ]] ;; *) [[ "$count" == 1 ]] ;; esac
  done
)
managed_gateway_pid_limit() (
  local fixture state_root config_dir config_file restart_count preflight_count
  fixture="$(mktemp -d "$TEST_ROOT/managed-gateway.XXXXXX")"
  trap 'rm -rf -- "$fixture"' EXIT
  export HOME="$fixture" HARNESS_STATE_DIRNAME=.agent-harness-install TEST_ROOT
  unset OPENSHELL_GATEWAY_CONFIG XDG_CONFIG_HOME XDG_STATE_HOME
  state_root="$(harness_state_root)"
  config_dir="$HOME/.config/openshell"
  config_file="$config_dir/gateway.toml"
  restart_count="$fixture/restarts"
  preflight_count="$fixture/preflights"
  export AHI_PID_PREFLIGHT_COUNT="$preflight_count"
  mkdir -p "$state_root" "$config_dir" "$fixture/bin"
  printf '%s\n' 0.1.5 >"$state_root/openshell-owned"
  cat >"$fixture/bin/openshell-gateway" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
[[ "$1" == config && "$2" == preflight ]]
[[ "$OPENSHELL_COMPUTE_DRIVER" == docker ]]
[[ "$3" == --path ]]
grep -Fq 'sandbox_pids_limit = 256' "$4"
printf x >>"$AHI_PID_PREFLIGHT_COUNT"
SH
  chmod 700 "$fixture/bin/openshell-gateway"
  PATH="$fixture/bin:$PATH"
  export PATH
  systemctl() {
    case "$*" in
      *'show openshell-gateway.service'*) printf 'OPENSHELL_COMPUTE_DRIVER=docker\n' ;;
      *'is-active --quiet openshell-gateway.service'*) return 0 ;;
      *'restart openshell-gateway.service'*) printf x >>"$restart_count" ;;
      *) return 1 ;;
    esac
  }
  openshell() {
    case "$1 $2" in
      'sandbox list')
        if [[ "${MOCK_SANDBOX_EXISTS:-0}" == 1 ]]; then
          printf '{"sandboxes":[{"name":"existing"}]}'
        else
          printf '{"sandboxes":[]}'
        fi ;;
      status*) : ;;
      *) return 1 ;;
    esac
  }
  openshell_configure_managed_gateway_pid_limit
  grep -Fq 'sandbox_pids_limit = 256' "$config_file"
  [[ "$(wc -c <"$restart_count")" == 1 ]]
  openshell_configure_managed_gateway_pid_limit
  [[ "$(wc -c <"$restart_count")" == 1 ]]
  [[ "$(wc -c <"$preflight_count")" == 2 ]]
  OPENSHELL_GATEWAY_CONFIG="$fixture/custom-gateway.toml" \
    expect_failure 'set only in this shell|default gateway config path' \
      openshell_configure_managed_gateway_pid_limit
  cat >"$config_file" <<'TOML'
[openshell]
version = 2

[openshell.gateway]
compute_driver = "docker"

[openshell.drivers.docker]
sandbox_pids_limit = 512
TOML
  expect_failure 'sandbox_pids_limit is 512, expected 256' openshell_configure_managed_gateway_pid_limit
  rm -f -- "$config_file"
  MOCK_SANDBOX_EXISTS=1 expect_failure 'OpenShell sandboxes already exist' \
    openshell_configure_managed_gateway_pid_limit
  [[ ! -e "$config_file" ]]
)
existing_owned_gateway_uses_guarded_configuration() (
  local fixture state_root config_file
  fixture="$(mktemp -d "$TEST_ROOT/existing-gateway.XXXXXX")"
  trap 'rm -rf -- "$fixture"' EXIT
  export HOME="$fixture" HARNESS_STATE_DIRNAME=.agent-harness-install
  unset XDG_CONFIG_HOME XDG_STATE_HOME OPENSHELL_GATEWAY_CONFIG
  state_root="$(harness_state_root)"
  config_file="$HOME/.config/openshell/gateway.toml"
  mkdir -p "$state_root"
  printf '%s\n' "$HARNESS_OPENSHELL_VERSION" >"$state_root/openshell-owned"
  openshell() {
    case "$1 ${2:-}" in
      '--version ') printf 'openshell %s\n' "$HARNESS_OPENSHELL_VERSION" ;;
      'gateway list') printf '[{"name":"openshell","type":"local","is_remote":false}]' ;;
      *) return 1 ;;
    esac
  }
  systemctl() { return 0; }
  openshell_configure_managed_gateway_pid_limit() {
    [[ ! -e "$config_file" ]]
    printf 'guarded\n' >"$fixture/guarded"
  }
  ensure_openshell_cli
  [[ -f "$fixture/guarded" && ! -e "$config_file" ]]
  command_exists() { [[ "$1" != openshell ]]; }
  expect_failure 'AHI-owned OpenShell CLI is missing' ensure_openshell_cli
  [[ ! -e "$config_file" ]]
)
effective_gateway_pid_limit() (
  local fixture actions
  fixture="$(mktemp -d "$TEST_ROOT/pid-probe.XXXXXX")"
  trap 'rm -rf -- "$fixture"' EXIT
  actions="$fixture/actions"
  openshell() {
    local argument owner=""
    case "$1 $2" in
      'sandbox create')
        for argument in "$@"; do
          case "$argument" in agent-harness.pid-probe=*) owner="${argument#*=}" ;; esac
        done
        [[ "$owner" =~ ^[0-9a-f]{32}$ ]]
        printf '%s' "$owner" >"$fixture/owner"
        printf 'create\n' >>"$actions" ;;
      'sandbox get')
        [[ "${MOCK_PROBE_GET_FAIL:-0}" != 1 ]] || return 1
        owner="$(<"$fixture/owner")"
        [[ "${MOCK_PROBE_OWNER_MISMATCH:-0}" != 1 ]] || owner=other
        printf '{"id":"abc123","labels":{"agent-harness.pid-probe":"%s"}}' "$owner" ;;
      'sandbox delete')
        [[ "${MOCK_PROBE_DELETE_FAIL:-0}" != 1 ]] || return 1
        printf 'delete\n' >>"$actions" ;;
      *) return 1 ;;
    esac
  }
  docker() {
    case "$1" in
      ps) printf 'abc123\n' ;;
      inspect) printf '%s\n' "${MOCK_PID_LIMIT:-256}" ;;
      *) return 1 ;;
    esac
  }
  openshell_verify_effective_pid_limit openshell test-image test-policy
  [[ "$(grep -c '^delete$' "$actions")" == 1 ]]
  MOCK_PID_LIMIT=2048 expect_failure 'PID limit 2048, expected 256' \
    openshell_verify_effective_pid_limit openshell test-image test-policy
  [[ "$(grep -c '^delete$' "$actions")" == 2 ]]
  MOCK_PROBE_OWNER_MISMATCH=1 expect_failure 'ownership mismatch|ownership did not match' \
    openshell_verify_effective_pid_limit openshell test-image test-policy
  [[ "$(grep -c '^delete$' "$actions")" == 2 ]]
  MOCK_PROBE_GET_FAIL=1 expect_failure 'check the gateway for a leftover probe' \
    openshell_verify_effective_pid_limit openshell test-image test-policy
  [[ "$(grep -c '^delete$' "$actions")" == 2 ]]
  MOCK_PROBE_DELETE_FAIL=1 expect_failure 'Could not remove PID probe' \
    openshell_verify_effective_pid_limit openshell test-image test-policy
  [[ "$(grep -c '^delete$' "$actions")" == 2 ]]
)
existing_sandbox_pid_limit() (
  openshell() {
    [[ "$1 ${2:-}" == 'sandbox get' ]] || return 1
    printf '{"id":"abc123"}'
  }
  docker() {
    case "$1" in
      ps) printf 'abc123\n' ;;
      inspect) printf '%s\n' "${MOCK_EXISTING_PID_LIMIT:-256}" ;;
      *) return 1 ;;
    esac
  }
  openshell_verify_existing_pid_limit openshell existing
  MOCK_EXISTING_PID_LIMIT=0 expect_failure 'Existing sandbox PID limit is 0, expected 256' \
    openshell_verify_existing_pid_limit openshell existing
)
shared_gateway_pid_limit_verification() (
  local fixture config_dir config_path
  fixture="$(mktemp -d "$TEST_ROOT/shared-gateway.XXXXXX")"
  trap 'rm -rf -- "$fixture"' EXIT
  export HOME="$fixture" XDG_CONFIG_HOME="$fixture/xdg" HARNESS_STATE_DIRNAME=.agent-harness-install
  config_dir="$XDG_CONFIG_HOME/openshell"
  config_path="$fixture/shared-gateway.toml"
  mkdir -p "$config_dir" "$fixture/bin"
  printf 'OPENSHELL_GATEWAY_CONFIG=%s\n' "$config_path" >"$config_dir/gateway.env"
  cat >"$config_path" <<'TOML'
[openshell]
version = 2

[openshell.gateway]
compute_driver = "docker"

[openshell.drivers.docker]
sandbox_pids_limit = 256
TOML
  cat >"$fixture/bin/openshell-gateway" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
[[ "$1" == config && "$2" == preflight && "$3" == --path ]]
[[ "$4" == "$EXPECTED_GATEWAY_CONFIG" ]]
SH
  chmod 700 "$fixture/bin/openshell-gateway"
  export EXPECTED_GATEWAY_CONFIG="$config_path" PATH="$fixture/bin:$PATH"
  systemctl() {
    [[ "$*" == *'show openshell-gateway.service'* ]] || return 1
    printf 'OPENSHELL_COMPUTE_DRIVER=docker\n'
    [[ -z "${MOCK_PID_ENV:-}" ]] || printf 'OPENSHELL_SANDBOX_PIDS_LIMIT=%s\n' "$MOCK_PID_ENV"
  }
  openshell() {
    [[ "${HARNESS_OPENSHELL_GATEWAY:-}" == openshell ]] || return 1
    [[ "$*" == 'gateway list -o json' ]] || return 1
    if [[ "${MOCK_REMOTE_GATEWAY:-0}" == 1 ]]; then
      printf '[{"name":"openshell","type":"remote","is_remote":true}]'
    else
      printf '[{"name":"openshell","type":"local","is_remote":false}]'
    fi
  }
  HARNESS_OPENSHELL_GATEWAY=openshell
  openshell_configure_managed_gateway_pid_limit
  [[ ! -e "$(harness_state_root)/openshell-owned" ]]
  grep -Fq 'sandbox_pids_limit = 256' "$config_path"
  MOCK_PID_ENV=2048
  expect_failure 'service environment overrides the required 256-task PID ceiling' \
    openshell_configure_managed_gateway_pid_limit
  unset MOCK_PID_ENV
  sed -i 's/sandbox_pids_limit = 256/sandbox_pids_limit = 2048/' "$config_path"
  expect_failure 'sets sandbox_pids_limit=2048, expected 256' \
    openshell_configure_managed_gateway_pid_limit
  sed -i 's/sandbox_pids_limit = 2048/sandbox_pids_limit = 256/' "$config_path"
  MOCK_REMOTE_GATEWAY=1
  expect_failure 'cannot verify a remote OpenShell gateway' openshell_configure_managed_gateway_pid_limit
)
owned_uninstall_rejects_custom_xdg_paths() (
  local fixture state_root owned
  fixture="$(mktemp -d "$TEST_ROOT/owned-xdg.XXXXXX")"
  trap 'rm -rf -- "$fixture"' EXIT
  export HOME="$fixture" HARNESS_STATE_DIRNAME=.agent-harness-install
  state_root="$(harness_state_root)"
  mkdir -p "$state_root"
  owned="$state_root/openshell-owned"
  printf '0.1.5\n' >"$owned"
  XDG_CONFIG_HOME="$fixture/custom-config" \
    expect_failure 'requires the default XDG config and state paths' openshell_remove_owned_runtime
  [[ -f "$owned" ]]
)
run_case 'managed gateway receives the 256-task default before sandboxes exist' managed_gateway_pid_limit
run_case 'existing owned gateway reaches guard before config creation' existing_owned_gateway_uses_guarded_configuration
run_case 'running gateway PID limit is checked using an owned disposable sandbox' effective_gateway_pid_limit
run_case 'existing sandbox PID limit is checked without a local image' existing_sandbox_pid_limit
run_case 'preconfigured local unowned gateway is verified without adoption or mutation' shared_gateway_pid_limit_verification
run_case 'owned uninstall refuses custom XDG paths instead of deleting defaults' owned_uninstall_rejects_custom_xdg_paths
run_case 'agent identity retries only missing tool calls and rejects privilege failures' uid_tool_retry_regression
run_case 'sandbox image build CA is optional and not persisted' node -e '
  const fs=require("node:fs"),assert=require("node:assert/strict"),root=process.argv[1];
  const dockerfile=fs.readFileSync(`${root}/openshell/Dockerfile`,"utf8");
  const buildRun=dockerfile.match(/^RUN --mount=type=secret,id=harness-build-ca[^\n]*\\\n(?:[^\n]*\\\n)*[^\n]*/m)?.[0];
  assert.ok(buildRun,"Missing secret-mounted build step");
  assert.match(buildRun,/CURL_CA_BUNDLE="\$ca_bundle"/);
  assert.match(buildRun,/trap .*rm -f -- "\$ca_bundle"/);
  assert.match(buildRun,/openclaw plugins install/);
  assert.match(buildRun,/hermes plugins install/);
  assert.match(buildRun,/hermes plugins enable/);
' "$SCRIPT_DIR"
run_case 'sandbox plugin builds share and clean up temporary CA trust' node -e '
  const fs = require("node:fs"), path = require("node:path"), assert = require("node:assert/strict");
  const {execFileSync} = require("node:child_process");
  const dockerfile = fs.readFileSync(`${process.argv[1]}/openshell/Dockerfile`, "utf8");
  const buildRun = dockerfile.match(/^RUN --mount=type=secret,id=harness-build-ca[^\n]*\\\n(?:[^\n]*\\\n)*[^\n]*/m)?.[0];
  assert.ok(buildRun, "Missing secret-mounted build step");
  const command = buildRun.replace(/^RUN --mount=\S+\s+/, "").replace(/\\\n/g, "")
    .replaceAll("/run/secrets/harness-build-ca", "$STUB_ROOT/ca.pem")
    .replaceAll("/opt/harness/lib/$lib.sh", "$STUB_ROOT/lib/$lib.sh")
    .replaceAll("/home/node/.hermes", "$STUB_ROOT/home/.hermes");
  const root = fs.mkdtempSync(path.join(process.argv[2], "ca-scope-"));
  fs.mkdirSync(`${root}/lib`); fs.mkdirSync(`${root}/tmp`); fs.mkdirSync(`${root}/home/.hermes/logs`, {recursive: true});
  for (const lib of ["colors", "verify", "state", "sudo", "shim", "nodejs", "agents"]) fs.writeFileSync(`${root}/lib/${lib}.sh`, "");
  fs.writeFileSync(`${root}/lib/agents.sh`, [
    `check_ca() { if [[ "$EXPECT_CA" == yes ]]; then`,
    `  [[ -s "$SSL_CERT_FILE" && "$SSL_CERT_FILE" == "$NODE_EXTRA_CA_CERTS" ]]`,
    `  grep -q TEST_CA "$SSL_CERT_FILE"`,
    `else [[ -z "\${SSL_CERT_FILE:-}\${NODE_EXTRA_CA_CERTS:-}" ]]; fi; }`,
    `install_openclaw() { check_ca; printf "install_openclaw\\n" >>"$CALL_LOG"; }`,
    `install_dcode() { check_ca; env | grep -Fx "UV_CONSTRAINT=$UV_CONSTRAINT" >/dev/null; grep -Fx "langgraph-api==0.19.0" "$UV_CONSTRAINT" >/dev/null; printf "install_dcode\\n" >>"$CALL_LOG"; }`,
    `install_hermes() { check_ca; printf "install_hermes\\n" >>"$CALL_LOG"; }`,
    `installed_npm_global_version() { printf "1.0.0\\n"; }`,
    `openclaw() { check_ca; printf "openclaw %s\\n" "$*" >>"$CALL_LOG"; }`,
    `hermes() { check_ca; printf "hermes %s\\n" "$*" >>"$CALL_LOG"; }`
  ].join("\n"));
  for (const agent of ["openclaw", "deepagents-code", "hermes"]) for (const enabled of [false, true]) {
    const cert = `${root}/ca.pem`, log = `${root}/calls`;
    fs.rmSync(cert, {force: true}); fs.rmSync(log, {force: true});
    if (enabled) fs.writeFileSync(cert, "TEST_CA\n");
    const env = {...process.env, STUB_ROOT: root, HOME: `${root}/home`, TMPDIR: `${root}/tmp`,
      CALL_LOG: log, EXPECT_CA: enabled ? "yes" : "no", HARNESS_AGENT: agent,
      HERMES_OTEL_PLUGIN: "test-plugin", HERMES_OTEL_REF: "test-ref"};
    for (const name of ["CURL_CA_BUNDLE", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "GIT_SSL_CAINFO"]) delete env[name];
    execFileSync("bash", ["-euc", command], {env, stdio: "pipe"});
    const calls = fs.readFileSync(log, "utf8");
    if (agent === "openclaw") {
      assert.match(calls, /install_openclaw/); assert.match(calls, /openclaw plugins install/);
    } else if (agent === "deepagents-code") {
      assert.match(calls, /install_dcode/);
    } else {
      assert.match(calls, /install_hermes/); assert.match(calls, /hermes plugins install test-plugin --ref test-ref/);
      assert.match(calls, /hermes plugins enable hermes_otel/);
    }
    assert.deepEqual(fs.readdirSync(`${root}/tmp`), [], "Temporary CA bundle was not removed");
  }
' "$SCRIPT_DIR" "$TEST_ROOT"
finish_tests
