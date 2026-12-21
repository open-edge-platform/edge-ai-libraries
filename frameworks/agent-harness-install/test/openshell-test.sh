#!/usr/bin/env bash
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# Offline regression tests: no real Docker/OpenShell operations or external network.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
for lib in colors state agents openshell harness-mcp; do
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
  [[ "$HARNESS_RUNTIME" == host ]]
}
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

mcp_url_parts_accepted() {
  [[ "$(openshell_mcp_url_parts https://mcp.example.com/mcp)" == 'mcp.example.com 443 /mcp' ]]
  [[ "$(openshell_mcp_url_parts 'https://mcp.example.com:8443/a/b?x=1')" == 'mcp.example.com 8443 /a/b' ]]
  [[ "$(openshell_mcp_url_parts http://host.openshell.internal:9000)" == 'host.openshell.internal 9000 /' ]]
  [[ "$(openshell_mcp_url_parts http://host.openshell.internal/mcp)" == 'host.openshell.internal 80 /mcp' ]]
}
mcp_url_parts_rejected() {
  expect_failure 'cannot be reached' openshell_mcp_url_parts http://127.0.0.1:8000/mcp
  expect_failure 'cannot be reached' openshell_mcp_url_parts https://localhost/mcp
  expect_failure 'cannot be reached' openshell_mcp_url_parts 'https://[::1]:8000/mcp'
  expect_failure 'plain http' openshell_mcp_url_parts http://mcp.example.com/mcp
  expect_failure 'Invalid MCP URL' openshell_mcp_url_parts 'https://user:secret@mcp.example.com/mcp'
  expect_failure 'Invalid MCP URL' openshell_mcp_url_parts ftp://mcp.example.com/mcp
  expect_failure 'Invalid sandbox egress path' openshell_mcp_url_parts 'https://mcp.example.com/a+b'
  # 2^64 + 443 would wrap to port 443 in shell arithmetic.
  expect_failure 'Invalid sandbox egress port' openshell_mcp_url_parts 'https://mcp.example.com:18446744073709552059/mcp'
}
mcp_egress_arguments() {
  : >"$TEST_ROOT/mcp-calls"
  openshell() { printf '%s\n' "$*" >>"$TEST_ROOT/mcp-calls"; }
  openshell_allow_mcp_endpoint mcp_srv mcp.example.com 443 /mcp /usr/local/bin/node
  local base='policy update ahi-0123456789ab -g openshell'
  grep -Fxq "$base --remove-rule mcp_srv --wait" "$TEST_ROOT/mcp-calls"
  grep -Fxq "$base --rule-name mcp_srv --binary /usr/local/bin/node --add-endpoint mcp.example.com:443:read-only:rest:enforce --wait" "$TEST_ROOT/mcp-calls"
  grep -Fxq "$base --rule-name mcp_srv --binary /usr/local/bin/node --add-allow mcp.example.com:443:POST:/mcp --add-allow mcp.example.com:443:DELETE:/mcp --wait" "$TEST_ROOT/mcp-calls"
  expect_failure 'Invalid sandbox binary' openshell_allow_mcp_endpoint mcp_srv mcp.example.com 443 /mcp 'relative/bin'
}
mcp_egress_rollback() {
  : >"$TEST_ROOT/mcp-calls"
  openshell() {
    printf '%s\n' "$*" >>"$TEST_ROOT/mcp-calls"
    [[ "$*" != *--add-allow* ]]
  }
  expect_failure 'rule was removed' openshell_allow_mcp_endpoint mcp_srv mcp.example.com 443 /mcp /usr/local/bin/node
  [[ "$(grep -c -- '--remove-rule mcp_srv' "$TEST_ROOT/mcp-calls")" == 2 ]]
}
mcp_naming_and_binaries() {
  [[ "$(openshell_mcp_rule_name my-srv-2)" == mcp_my_srv_2 ]]
  expect_failure 'lowercase letters' openshell_mcp_check_name Bad_Name
  expect_failure 'lowercase letters' openshell_mcp_check_name 1abc
  openshell_mcp_check_name good-name
  openshell_mcp_binaries openclaw | grep -Fxq /usr/local/bin/node
  openshell_mcp_binaries deepagents-code | grep -Fxq /home/node/.local/bin/dcode
  openshell_mcp_binaries hermes | grep -Fq '/home/node/.hermes/tools/python-*/bin/python*'
  expect_failure 'Unsupported OpenShell agent' openshell_mcp_binaries other
}
# Fake sandbox: openshell_agent_exec runs the command locally with HOME pointing at a throwaway sandbox home.
sandbox_fixture() {
  HOME="$TEST_ROOT/sandbox-home.$RANDOM"
  mkdir -p "$HOME"
  export HOME
  : >"$TEST_ROOT/sandbox-log"
  with_state_lock() { shift; "$@"; }
  openshell_sandbox_ready() { :; }
  openshell_allow_mcp_endpoint() { printf 'allow %s\n' "$*" >>"$TEST_ROOT/sandbox-log"; }
  openshell_remove_policy_rule() { printf 'remove %s\n' "$*" >>"$TEST_ROOT/sandbox-log"; }
  openshell_agent_exec() {
    local cmd="$1"
    shift
    if [[ "$cmd" == /usr/bin/env ]]; then
      shift 3
      node "$@"
    else
      printf '%s %s\n' "$cmd" "$*" >>"$TEST_ROOT/sandbox-log"
      command "${cmd#/usr/bin/}" "$@"
    fi
  }
}
sandbox_mcp_flow() {
  local agent="$1" file="$2"
  sandbox_fixture
  [[ "$agent" != openclaw ]] || { mkdir -p "$HOME/.openclaw"; printf '{}\n' >"$HOME/$file"; }
  openshell_mcp_register "$agent" my-srv https://mcp.example.com:8443/mcp
  grep -Fq 'allow mcp_my_srv mcp.example.com 8443 /mcp' "$TEST_ROOT/sandbox-log"
  grep -Fq 'https://mcp.example.com:8443/mcp' "$HOME/$file"
  [[ "$agent" != openclaw ]] || grep -Fq 'streamable-http' "$HOME/$file"
  openshell_mcp_remove "$agent" my-srv
  grep -Fxq 'remove mcp_my_srv' "$TEST_ROOT/sandbox-log"
  refute grep -Fq 'mcp.example.com' "$HOME/$file"
}
sandbox_mcp_failure_removes_rule() {
  sandbox_fixture
  openshell_agent_exec() { return 1; }
  expect_failure 'egress rule was removed' openshell_mcp_register openclaw my-srv https://mcp.example.com/mcp
}
sandbox_openclaw_mcp_waits_for_first_start() {
  sandbox_fixture
  expect_failure 'egress rule was removed' openshell_mcp_register openclaw my-srv https://mcp.example.com/mcp
  [[ ! -e "$HOME/.openclaw/openclaw.json" ]]
}
sandbox_mcp_rejects_bad_input() {
  sandbox_fixture
  expect_failure 'lowercase letters' openshell_mcp_register openclaw Bad_Name https://mcp.example.com/mcp
  expect_failure 'cannot be reached' openshell_mcp_register openclaw my-srv http://localhost:9000/mcp
  [[ ! -s "$TEST_ROOT/sandbox-log" ]]
}
sandbox_skill_flow() {
  local agent="$1" root="$2" src
  sandbox_fixture
  HARNESS_RUNTIME=openshell
  src="$TEST_ROOT/skills-src/my-skill"
  mkdir -p "$src/sub"
  printf '# skill\n' >"$src/SKILL.md"
  printf 'x\n' >"$src/sub/a.txt"
  agent_skill_install "$agent" "$src"
  [[ -f "$HOME/$root/my-skill/SKILL.md" && -f "$HOME/$root/my-skill/sub/a.txt" ]]
  [[ "$(agent_skill_list "$agent")" == '  my-skill' ]]
  expect_failure 'already exists' agent_skill_install "$agent" "$src"
  agent_skill_remove "$agent" my-skill
  [[ ! -e "$HOME/$root/my-skill" ]]
  agent_skill_list "$agent" | grep -Fq 'No '
  grep -Eq '^/usr/bin/rm -rf -- /tmp/harness-skill\.[A-Za-z0-9]{6}$' "$TEST_ROOT/sandbox-log"
}
skill_rejects_unsupported_agent() {
  mkdir -p "$TEST_ROOT/skills-src/ok-skill"
  expect_failure 'hermes, openclaw and deepagents-code' agent_skill_install other-agent "$TEST_ROOT/skills-src/ok-skill"
  expect_failure 'hermes, openclaw and deepagents-code' agent_skill_list other-agent
  expect_failure 'directory containing SKILL.md' agent_skill_install openclaw "$TEST_ROOT/missing-dir"
  mkdir -p "$TEST_ROOT/skills-src/bad name" "$TEST_ROOT/skills-src/-lead"
  expect_failure 'Invalid skill name' agent_skill_install openclaw "$TEST_ROOT/skills-src/bad name"
  expect_failure 'Invalid skill name' agent_skill_install openclaw "$TEST_ROOT/skills-src/-lead"
}
host_dcode_mcp() {
  sandbox_fixture
  HARNESS_RUNTIME=host
  harness_register_mcp_endpoint dcode my-srv https://mcp.example.com/mcp
  grep -Fq '"type": "http"' "$HOME/.deepagents/.mcp.json"
  grep -Fq 'https://mcp.example.com/mcp' "$HOME/.deepagents/.mcp.json"
  harness_unregister_mcp_endpoint deepagents-code my-srv
  refute grep -Fq 'my-srv' "$HOME/.deepagents/.mcp.json"
  harness_unregister_mcp_endpoint deepagents-code my-srv | grep -Fq 'not registered'
}
host_mcp_rejects_bad_input() {
  sandbox_fixture
  HARNESS_RUNTIME=host
  expect_failure 'Invalid MCP server name' harness_register_mcp_endpoint hermes 'bad name' https://mcp.example.com/mcp
  expect_failure 'Invalid MCP server name' harness_register_mcp_endpoint openclaw 'bad name' https://mcp.example.com/mcp
  expect_failure 'Invalid MCP URL' harness_register_mcp_endpoint hermes ok-name ftp://mcp.example.com/mcp
  expect_failure 'Invalid MCP URL' harness_register_mcp_endpoint openclaw ok-name https://user:pw@mcp.example.com/mcp
  expect_failure 'port out of range' harness_register_mcp_endpoint hermes ok-name https://mcp.example.com:99999/mcp
  expect_failure 'port out of range' harness_register_mcp_endpoint openclaw ok-name https://mcp.example.com:18446744073709552059/mcp
  refute test -e "$HOME/.hermes/config.yaml"
}
mcp_remove_absent_writes_nothing() {
  sandbox_fixture
  HARNESS_RUNTIME=host
  harness_unregister_mcp_endpoint deepagents-code my-srv | grep -Fq 'not registered'
  [[ ! -e "$HOME/.deepagents/.mcp.json" ]]
  openshell_mcp_remove openclaw my-srv | grep -Fq 'was not registered'
  grep -Fxq 'remove mcp_my_srv' "$TEST_ROOT/sandbox-log"
  [[ ! -e "$HOME/.openclaw/openclaw.json" ]]
  mkdir -p "$HOME/.openclaw"
  printf '{}\n' >"$HOME/.openclaw/openclaw.json"
  openshell_mcp_remove openclaw my-srv >/dev/null
  [[ "$(cat "$HOME/.openclaw/openclaw.json")" == '{}' ]]
}
host_openclaw_remove_absent() {
  sandbox_fixture
  HARNESS_RUNTIME=host
  mkdir -p "$HOME/bin"
  printf '#!/bin/sh\n[ "$2" = list ] && cat "%s/listing"\n[ "$2" = unset ] && echo "$3" >>"%s/unset-log"\nexit 0\n' "$TEST_ROOT" "$TEST_ROOT" >"$HOME/bin/openclaw"
  chmod +x "$HOME/bin/openclaw"
  export PATH="$HOME/bin:$PATH"
  : >"$TEST_ROOT/unset-log"
  printf 'OpenClaw-managed MCP servers:\n- other\n' >"$TEST_ROOT/listing"
  harness_unregister_mcp_endpoint openclaw my-srv | grep -Fq 'not registered'
  [[ ! -s "$TEST_ROOT/unset-log" ]]
  printf -- '- my-srv\n' >"$TEST_ROOT/listing"
  harness_unregister_mcp_endpoint openclaw my-srv
  grep -Fxq 'my-srv' "$TEST_ROOT/unset-log"
  : >"$TEST_ROOT/unset-log"
  printf -- '- other\n- my-srv (https://mcp.example.com/mcp)\n' >"$TEST_ROOT/listing"
  harness_unregister_mcp_endpoint openclaw my-srv
  grep -Fxq 'my-srv' "$TEST_ROOT/unset-log"
}
mcp_skill_not_rejected_for_openshell() {
  refute grep -Fq 'Sandbox MCP/skill management is not yet supported' "$SCRIPT_DIR/scripts/install.sh"
  bash "$SCRIPT_DIR/install.sh" --help | grep -Fq 'mcp <register|remove>'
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
run_case 'runtime defaults to host noninteractively' runtime_default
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
run_case 'new ownership profiles persist the selected workspace' profile_creation_persists_workspace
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
  grep -Fq "deepagents-code) install_dcode" "$1/openshell/Dockerfile"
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
run_case 'installer documents runtime' bash -c 'bash "$1/install.sh" --help | grep -q -- --runtime' _ "$SCRIPT_DIR"
run_case 'uninstaller documents runtime' bash -c 'bash "$1/uninstall.sh" --help | grep -q -- --runtime' _ "$SCRIPT_DIR"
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
run_case 'interactive policy adds only sandbox-local PTY paths to the base policy' node -e '
  const fs=require("node:fs"),assert=require("node:assert/strict"),root=process.argv[1];
  const normalize=s=>s.split("\n").filter(x=>x.trim()&&!x.trim().startsWith("#")).join("\n");
  const base=fs.readFileSync(`${root}/openshell/policy.yaml`,"utf8");
  const interactive=fs.readFileSync(`${root}/openshell/interactive-policy.yaml`,"utf8");
  for(const p of ["/dev/ptmx","/dev/pts"]) assert.equal(interactive.split(`    - ${p}\n`).length,2);
  assert.equal(normalize(interactive.replace("    - /dev/ptmx\n","").replace("    - /dev/pts\n","")),normalize(base));
' "$SCRIPT_DIR"
policy_paths() {
  [[ "$(openshell_policy_path openclaw)" == "$1/openshell/policy.yaml" ]]
  [[ "$(openshell_policy_path deepagents-code)" == "$1/openshell/interactive-policy.yaml" ]]
  [[ "$(openshell_policy_path hermes)" == "$1/openshell/interactive-policy.yaml" ]]
}
run_case 'OpenClaw uses base policy and interactive agents use PTY policy' policy_paths "$SCRIPT_DIR"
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
run_case 'MCP URLs map to sandbox egress host, port and path' mcp_url_parts_accepted
run_case 'MCP URLs the sandbox cannot safely reach are rejected' mcp_url_parts_rejected
run_case 'MCP egress rule allows POST and DELETE on one path only' mcp_egress_arguments
run_case 'MCP egress rule is removed when it cannot be completed' mcp_egress_rollback
run_case 'MCP names map to policy rules and agents to their binaries' mcp_naming_and_binaries
run_case 'OpenClaw MCP register and remove work in the sandbox' sandbox_mcp_flow openclaw .openclaw/openclaw.json
run_case 'Deep Agents Code MCP register and remove work in the sandbox' sandbox_mcp_flow deepagents-code .deepagents/.mcp.json
run_case 'sandbox MCP registration failure removes the egress rule' sandbox_mcp_failure_removes_rule
run_case 'OpenClaw MCP registration waits for the first start to create its config' sandbox_openclaw_mcp_waits_for_first_start
run_case 'sandbox MCP registration validates input before touching policy' sandbox_mcp_rejects_bad_input
run_case 'OpenClaw skills install, list and remove in the sandbox' sandbox_skill_flow openclaw .openclaw/skills
run_case 'Deep Agents Code skills install, list and remove in the sandbox' sandbox_skill_flow deepagents-code .deepagents/agent/skills
run_case 'skill commands reject unsupported agents and bad paths' skill_rejects_unsupported_agent
run_case 'Deep Agents Code MCP register and remove work on the host' host_dcode_mcp
run_case 'host MCP registration rejects bad names and URLs for every agent' host_mcp_rejects_bad_input
run_case 'OpenClaw host MCP removal of an absent server is not an error' host_openclaw_remove_absent
run_case 'removing an absent MCP server writes no configuration' mcp_remove_absent_writes_nothing
run_case 'mcp and skill commands are no longer rejected for OpenShell' mcp_skill_not_rejected_for_openshell
finish_tests
