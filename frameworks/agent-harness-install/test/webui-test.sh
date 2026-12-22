#!/usr/bin/env bash
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# CLI-level test for `./install.sh webui <enable|disable|show|agent>` (scripts/lib/webui.sh, webui-agent.sh):
# runs the real entry point as a subprocess against stateful fake `docker`, `curl`, `hermes`, `ss` and
# `flock` executables. Nothing touches the host; it does not replace a run on a real
# Docker host (the Open WebUI image itself is never started here).
set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_ROOT="$(mktemp -d)"
stop_fake_gateway() {
  if [[ -f "${FAKE:-/nonexistent}/gateway.pid" ]]; then kill "$(cat "$FAKE/gateway.pid")" 2>/dev/null || true; fi
  rm -f "${FAKE:-/nonexistent}/gateway.pid" "${FAKE:-/nonexistent}/gateway-up" "${FAKE:-/nonexistent}/gateway-holds-lock"
}
trap 'stop_fake_gateway; rm -rf -- "$TEST_ROOT"' EXIT

FAKE="$TEST_ROOT/fake"
BIN="$TEST_ROOT/bin"
export HOME="$TEST_ROOT/home"
unset HERMES_HOME HARNESS_WEBUI_AGENT_PORT HARNESS_WEBUI_AGENT_ALLOW_REMOTE
export HARNESS_AGENT=hermes
export HARNESS_RUNTIME=host
export HARNESS_BIND_HOST=127.0.0.1
# The operator supplies these; the installer has no defaults and generates none.
export HARNESS_WEBUI_ADMIN_EMAIL=owner@example.test
export HARNESS_WEBUI_ADMIN_PASSWORD='Test-Password-1234'
export HARNESS_WEBUI_SECRET_KEY='0123456789abcdef0123456789abcdef-test'
export FAKE
mkdir -p "$BIN" "$HOME"

cat >"$BIN/flock" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF

cat >"$BIN/curl" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FAKE/curl.log"
# The fake Hermes API server (backend network gateway) answers only while the fake gateway is up.
if [[ "$*" == *172.30.0.1* && ! -e "$FAKE/gateway-up" ]]; then exit 22; fi
echo '{}'
EOF

cat >"$BIN/hermes" <<'EOF'
#!/usr/bin/env bash
printf 'hermes %s\n' "$*" >>"$FAKE/hermes.log"
if [[ "${1:-} ${2:-}" == "gateway run" ]]; then
  echo $$ >"$FAKE/gateway.pid"
  if { { :; } >&200; } 2>/dev/null; then : >"$FAKE/gateway-holds-lock"; fi
  : >"$FAKE/gateway-up"
  sleep 120 &
  trap 'kill $! 2>/dev/null; rm -f "$FAKE/gateway-up" "$FAKE/gateway.pid"; exit 0' TERM
  wait
fi
EOF

cat >"$BIN/ss" <<'EOF'
#!/usr/bin/env bash
if [[ -f "$FAKE/gateway.pid" ]]; then
  printf 'LISTEN 0 128 172.30.0.1:8642 0.0.0.0:* users:(("hermes",pid=%s,fd=3))\n' "$(cat "$FAKE/gateway.pid")"
fi
EOF

cat >"$BIN/docker" <<'EOF'
#!/usr/bin/env bash
c="$FAKE/containers"; v="$FAKE/volumes"; n="$FAKE/networks"
printf 'docker %s\n' "$*" >>"$FAKE/docker.log"
last="${*: -1}"
case "$1" in
  container) ls -1 "$c" ;;
  volume)
    case "$2" in
      ls) ls -1 "$v" ;;
      create)
        mkdir -p "$v/$last"
        for ((i = 1; i <= $#; i++)); do
          if [[ "${!i}" == --label ]]; then j=$((i + 1)); lbl="${!j}"; printf '%s\n' "${lbl#*=}" >"$v/$last/label"; fi
        done ;;
      inspect) [[ -d "$v/$last" ]] || exit 1; cat "$v/$last/label" ;;
      rm) rm -rf "$v/$last" ;;
    esac ;;
  network)
    case "$2" in
      ls) ls -1 "$n" ;;
      create) mkdir -p "$n/$last" ;;
      inspect)
        [[ -d "$n/$last" ]] || exit 1
        if [[ "$3" == -f && "$4" == *IPAM* ]]; then echo '172.30.0.1 '
        elif [[ "$3" == -f ]]; then grep -lx -- "$last" "$c"/*/networks 2>/dev/null | wc -l; fi ;;
      connect) printf '%s\n' "$3" >>"$c/$last/networks" ;;
      rm) rm -rf "$n/$last" ;;
    esac ;;
  inspect)
    if [[ "$2" == -f ]]; then
      name="$last"
      [[ -d "$c/$name" ]] || exit 1
      case "$3" in
        *webui-config*) cat "$c/$name/config" 2>/dev/null ;;
        *Labels*) cat "$c/$name/label" 2>/dev/null ;;
        *Networks*)
          printf '{'
          sep=""
          while read -r net; do printf '%s"%s":{}' "$sep" "$net"; sep=","; done <"$c/$name/networks" 2>/dev/null
          printf '}\n' ;;
        *State.Running*) echo true ;;
      esac
    else
      [[ -d "$c/$last" ]] || exit 1
    fi ;;
  run) if [[ -e "$FAKE/run-fails" ]]; then
      # Like Docker, a failed start (port in use) leaves the created container behind.
      for ((i = 1; i < $#; i++)); do [[ "${!i}" == --name ]] && { j=$((i + 1)); mkdir -p "$c/${!j}"; }; done
      echo 'port is already allocated' >&2; exit 125
    fi
    name="" ports="" net=""
    shift
    while [[ $# -gt 1 ]]; do
      case "$1" in
        --name) name="$2"; shift ;;
        --network) net="$2"; shift ;;
        -p) ports+="$2 "; shift ;;
        -e) printf '%s\n' "$2" >>"$FAKE/run-env-args.log"; shift ;;
        --label)
          case "$2" in
            *webui-config=*) mkdir -p "$c/$name"; printf '%s\n' "${2#*=}" >"$c/$name/config" ;;
            *) mkdir -p "$c/$name"; printf '%s\n' "${2#*=}" >"$c/$name/label" ;;
          esac
          shift ;;
      esac
      shift
    done
    mkdir -p "$c/$name"
    printf '%s\n' "$net" >"$c/$name/networks"
    printf '%s\n' "$ports" >"$c/$name/ports"
    printf '%s' "${WEBUI_ADMIN_PASSWORD:-}" >"$FAKE/run-password-env"
    printf '%s' "${OPENAI_API_KEYS:-}" >"$FAKE/run-agent-keys"
    printf '%s' "${WEBUI_SECRET_KEY:-}" >"$FAKE/run-secret-env" ;;
  rm) rm -rf "$c/$last" ;;
  image) [[ ! -e "$FAKE/no-image" ]] ;;
  info) echo "[name=seccomp]" ;;
  pull) [[ ! -e "$FAKE/pull-fails" ]] ;;
  start) exit 0 ;;
esac
EOF
chmod +x "$BIN/flock" "$BIN/curl" "$BIN/docker" "$BIN/hermes" "$BIN/ss"
export PATH="$BIN:$PATH"

N=0
FAILED=0
LOG="$TEST_ROOT/out.log"
CASE_NAME=""
STATE="$HOME/.agent-harness-install"

reset_world() {
  stop_fake_gateway
  rm -rf "$STATE" "$HOME/.hermes" "$FAKE/containers" "$FAKE/volumes" "$FAKE/networks" "$FAKE"/*.log "$FAKE"/run-* "$FAKE/no-image" "$FAKE/pull-fails"
  mkdir -p "$FAKE/containers/agent-harness-install-ir" "$FAKE/volumes" "$FAKE/networks"
  : >"$FAKE/containers/agent-harness-install-ir/networks"
  : >"$FAKE/docker.log"
  : >"$FAKE/run-env-args.log"
}

# cli <args...> -- runs the real entry point; output in $LOG, exit code in $RC.
cli() {
  RC=0
  (cd "$SCRIPT_DIR" && bash ./install.sh --non-interactive "$@") >"$LOG" 2>&1 || RC=$?
}

# cli_without <VAR> <args...> -- like cli, with one credential variable unset.
cli_without() {
  local var="$1"
  shift
  RC=0
  (cd "$SCRIPT_DIR" && env -u "$var" bash ./install.sh --non-interactive "$@") >"$LOG" 2>&1 || RC=$?
}

check() {
  local desc="$1"; shift
  if "$@"; then return 0; fi
  FAILED=1
  printf '  FAILED: %s (%s)\n' "$desc" "$CASE_NAME"
  sed 's/^/    | /' "$LOG" | tail -n 15
  return 0
}

out_has() { grep -Fq -- "$1" "$LOG"; }
out_lacks() { ! grep -Fq -- "$1" "$LOG"; }
log_has() { grep -Fq -- "$1" "$FAKE/docker.log"; }
log_lacks() { ! grep -Fq -- "$1" "$FAKE/docker.log"; }
log_count() { [[ "$(grep -Fc -- "$1" "$FAKE/docker.log")" == "$2" ]]; }
env_arg_has() { grep -Fxq -- "$1" "$FAKE/run-env-args.log"; }
env_arg_lacks() { ! grep -Fxq -- "$1" "$FAKE/run-env-args.log"; }
rc_is() { [[ "$RC" -eq "$1" ]]; }
rc_fails() { [[ "$RC" -ne 0 ]]; }
state_is() { [[ "$(cat "$STATE/$1" 2>/dev/null)" == "$2" ]]; }
has_container() { [[ -d "$FAKE/containers/$1" ]]; }
no_container() { [[ ! -d "$FAKE/containers/$1" ]]; }
has_volume() { [[ -d "$FAKE/volumes/$1" ]]; }
no_volume() { [[ ! -d "$FAKE/volumes/$1" ]]; }
password_matches_run() { [[ "$(cat "$FAKE/run-password-env")" == "$HARNESS_WEBUI_ADMIN_PASSWORD" ]]; }
secret_key_matches_run() { [[ "$(cat "$FAKE/run-secret-env")" == "$HARNESS_WEBUI_SECRET_KEY" ]]; }
secrets_not_in_argv() {
  ! grep -Fq -- "$HARNESS_WEBUI_ADMIN_PASSWORD" "$FAKE/docker.log" && ! grep -Fq -- "$HARNESS_WEBUI_SECRET_KEY" "$FAKE/docker.log"
}
secrets_not_on_disk() { ! grep -rFlq -e "$HARNESS_WEBUI_ADMIN_PASSWORD" -e "$HARNESS_WEBUI_SECRET_KEY" "$STATE" 2>/dev/null; }
no_secret_state_files() { [[ ! -e "$STATE/webui-admin-password" && ! -e "$STATE/webui-secret-key" ]]; }
HENV="$HOME/.hermes/.env"
agent_key() { sed -n 's/^API_SERVER_KEY=//p' "$HENV"; }
agent_key_is_64_chars() { local k; k="$(agent_key)"; [[ ${#k} -eq 64 ]]; }
gateway_starts() {
  local n=0
  if [[ -f "$FAKE/hermes.log" ]]; then n=$(grep -Fc 'gateway run' "$FAKE/hermes.log" || true); fi
  [[ "$n" == "$1" ]]
}
gateway_up() { [[ -e "$FAKE/gateway-up" ]]; }
gateway_down() { [[ ! -e "$FAKE/gateway-up" ]]; }
henv_has() { grep -Fxq -- "$1" "$HENV"; }
henv_lacks() { ! grep -Fq -- "$1" "$HENV"; }
agent_keys_match_env() { [[ "$(cat "$FAKE/run-agent-keys")" == "not-needed;$(agent_key)" ]]; }
key_not_in_argv() { ! grep -Fq -- "$(agent_key)" "$FAKE/docker.log"; }
key_not_on_disk() { ! grep -rFlq -- "$(agent_key)" "$STATE" 2>/dev/null; }
real_hermes_present() { PATH="${PATH//$BIN:/}" command -v hermes >/dev/null 2>&1; }

# Open WebUI enabled with the fake Hermes data directory in place.
setup_agent_world() {
  mkdir -p "$HOME/.hermes"
  cli webui enable router
  : >"$FAKE/docker.log"
  : >"$FAKE/run-env-args.log"
}

run_case() {
  CASE_NAME="$1"
  N=$((N + 1))
  local before=$FAILED
  FAILED=0
  reset_world
  "$2"
  if [[ $FAILED -eq 0 ]]; then printf 'ok %d - %s\n' "$N" "$1"; FAILED=$before; else printf 'not ok %d - %s\n' "$N" "$1"; FAILED=1; fi
}

case_enable_creates_container() {
  cli webui enable router
  check 'enable exits 0' rc_is 0
  check 'container created' has_container agent-harness-install-webui
  check 'published on the bind host only' log_has '-p 127.0.0.1:3000:8080'
  check 'data volume mounted' log_has '-v agent-harness-install-webui-data:/app/backend/data'
  check 'container carries the installer label' log_has 'io.agent-harness-install.managed-by=webui'
  check 'volume created with the installer label' log_has 'volume create --label io.agent-harness-install.managed-by=webui agent-harness-install-webui-data'
  check 'Router URL points at the Router container' env_arg_has 'OPENAI_API_BASE_URL=http://agent-harness-install-ir:8000/v1'
  check 'Ollama off' env_arg_has 'ENABLE_OLLAMA_API=false'
  check 'sign-up off' env_arg_has 'ENABLE_SIGNUP=false'
  check 'admin email preseeded' env_arg_has 'WEBUI_ADMIN_EMAIL=owner@example.test'
  check 'background generation off' env_arg_has 'ENABLE_TITLE_GENERATION=false'
  check 'secrets forwarded by name' env_arg_has 'WEBUI_ADMIN_PASSWORD'
  check 'admin password reached the container env' password_matches_run
  check 'secret key reached the container env' secret_key_matches_run
  check 'secrets kept out of argv' secrets_not_in_argv
  check 'no password or key state files' no_secret_state_files
  check 'password and key never written to disk' secrets_not_on_disk
  check 'enabled marker recorded' state_is webui-enabled 1
  check 'Router attached to the backend network' log_has 'network connect agent-harness-install-backend agent-harness-install-ir'
  check 'URL printed' out_has 'http://127.0.0.1:3000'
  check 'password not printed' out_lacks "$HARNESS_WEBUI_ADMIN_PASSWORD"
  check 'secret key not printed' out_lacks "$HARNESS_WEBUI_SECRET_KEY"
  check 'readiness probe is bounded and bypasses proxies' grep -Fq -- "--noproxy * -sf --connect-timeout 2 --max-time 5" "$FAKE/curl.log"
}

case_enable_is_idempotent() {
  cli webui enable router
  : >"$FAKE/docker.log"
  cli webui enable router
  check 'second enable exits 0' rc_is 0
  check 'container not recreated' log_lacks 'docker run'
  check 'container not removed' log_lacks 'docker rm'
  HARNESS_WEBUI_ADMIN_EMAIL=other@example.com HARNESS_WEBUI_ADMIN_PASSWORD='Another-Password-9' cli webui enable router
  check 'a later email or password change does not recreate the container' log_lacks 'docker run'
  check 'recorded admin email kept' state_is webui-admin-email owner@example.test
  HARNESS_WEBUI_ADMIN_EMAIL=other@example.com cli webui show
  check 'show prints the recorded email' out_has 'owner@example.test'
}

case_changed_settings_recreate() {
  cli webui enable router
  : >"$FAKE/docker.log"
  HARNESS_WEBUI_PORT=3100 cli webui enable router
  check 'exits 0' rc_is 0
  check 'old container replaced' log_has 'docker rm -f agent-harness-install-webui'
  check 'new port published' log_has '-p 127.0.0.1:3100:8080'
  check 'data volume not recreated' log_lacks 'volume create'
}

case_reset_config_flag() {
  cli webui enable router --reset-config
  check 'exits 0' rc_is 0
  check 'reset passed to one start' log_count 'RESET_CONFIG_ON_START=True' 1
  check 'container replaced by one without the flag' log_count 'docker run' 2
  check 'container exists' has_container agent-harness-install-webui
  : >"$FAKE/docker.log"
  cli webui enable router
  check 'plain enable keeps the flag-free container' log_lacks 'docker run'
}

case_failed_pull_keeps_container() {
  cli webui enable router
  : >"$FAKE/docker.log"
  : >"$FAKE/no-image"
  : >"$FAKE/pull-fails"
  HARNESS_WEBUI_PORT=3100 cli webui enable router
  check 'enable fails' rc_fails
  check 'explains the pull failure' out_has 'Could not pull'
  check 'running container not removed' log_lacks 'docker rm'
  check 'container still there' has_container agent-harness-install-webui
}

case_background_tasks_opt_in() {
  HARNESS_WEBUI_BACKGROUND_TASKS=1 cli webui enable router
  check 'exits 0' rc_is 0
  check 'title generation left at its default' env_arg_lacks 'ENABLE_TITLE_GENERATION=false'
}

case_foreign_container_refused() {
  mkdir -p "$FAKE/containers/agent-harness-install-webui"
  : >"$FAKE/containers/agent-harness-install-webui/label"
  cli webui enable router
  check 'enable fails' rc_fails
  check 'explains why' out_has 'was not created by this installer'
  check 'no run' log_lacks 'docker run'
  check 'foreign container untouched' log_lacks 'docker rm'
  cli webui disable
  check 'disable leaves it alone' has_container agent-harness-install-webui
}

case_foreign_volume_refused() {
  mkdir -p "$FAKE/volumes/agent-harness-install-webui-data"
  : >"$FAKE/volumes/agent-harness-install-webui-data/label"
  cli webui enable router
  check 'enable fails' rc_fails
  check 'explains why' out_has 'was not created by this installer'
  check 'no container started' no_container agent-harness-install-webui
  cli webui disable --delete-data
  check 'foreign volume kept' has_volume agent-harness-install-webui-data
}

case_missing_router() {
  rm -rf "$FAKE/containers/agent-harness-install-ir"
  cli webui enable router
  check 'enable fails' rc_fails
  check 'tells how to provision inference' out_has './install.sh inference'
  check 'no container started' no_container agent-harness-install-webui
}

case_invalid_settings() {
  HARNESS_WEBUI_PORT=70000 cli webui enable router
  check 'bad port fails' rc_fails
  check 'bad port names the variable' out_has 'HARNESS_WEBUI_PORT'
  HARNESS_WEBUI_ADMIN_EMAIL='not-an-email' cli webui enable router
  check 'bad email fails' rc_fails
  check 'nothing started' log_lacks 'docker run'
  check 'nothing recorded as enabled' test ! -e "$STATE/webui-enabled"
}

case_disable_keeps_data() {
  cli webui enable router
  cli webui disable
  check 'disable exits 0' rc_is 0
  check 'container removed' no_container agent-harness-install-webui
  check 'data volume kept' has_volume agent-harness-install-webui-data
  check 'marker records disabled' state_is webui-enabled 0
  rm -f "$STATE/webui-admin-email"
  HARNESS_WEBUI_ADMIN_EMAIL=later@example.test cli webui enable router
  check 're-enable on the kept volume exits 0' rc_is 0
  check 'a kept volume keeps its own account, so no new email is recorded' test ! -e "$STATE/webui-admin-email"
  cli webui show
  check 'show says the email is not recorded' out_has 'not recorded'
}

case_disable_delete_data() {
  cli webui enable router
  cli webui disable --delete-data
  check 'disable exits 0' rc_is 0
  check 'container removed' no_container agent-harness-install-webui
  check 'data volume removed' no_volume agent-harness-install-webui-data
  check 'old email cleared' test ! -e "$STATE/webui-admin-email"
  HARNESS_WEBUI_ADMIN_EMAIL=new@example.com cli webui enable router
  check 're-enable uses the new email' env_arg_has 'WEBUI_ADMIN_EMAIL=new@example.com'
}

case_show() {
  cli webui show
  check 'show exits 0 when not enabled' rc_is 0
  check 'reports not enabled' out_has 'not enabled'
  cli webui enable router
  cli webui show
  check 'show exits 0' rc_is 0
  check 'show prints the URL' out_has 'http://127.0.0.1:3000'
  check 'show prints the admin email' out_has 'owner@example.test'
  check 'show hides the password' out_lacks "$HARNESS_WEBUI_ADMIN_PASSWORD"
  check 'show hides the secret key' out_lacks "$HARNESS_WEBUI_SECRET_KEY"
  cli webui show --show-password
  check 'show --show-password is no longer an option' rc_fails
}

case_missing_credentials() {
  local var
  for var in HARNESS_WEBUI_ADMIN_EMAIL HARNESS_WEBUI_ADMIN_PASSWORD HARNESS_WEBUI_SECRET_KEY; do
    cli_without "$var" webui enable router
    check "enable without $var fails" rc_fails
    check "enable without $var names it" out_has "Missing: $var"
    check "enable without $var says nothing is defaulted" out_has 'none are defaulted or generated'
    check "enable without $var starts nothing" log_lacks 'docker run'
    check "enable without $var records nothing" test ! -e "$STATE/webui-enabled"
  done
  HARNESS_WEBUI_SECRET_KEY=too-short cli webui enable router
  check 'a short secret key is rejected' rc_fails
  check 'the short key error says why' out_has 'at least 32 characters'
  check 'a short key starts nothing' log_lacks 'docker run'
  check 'a short key records nothing' test ! -e "$STATE/webui-enabled"
  HARNESS_WEBUI_ADMIN_EMAIL='' HARNESS_WEBUI_ADMIN_PASSWORD='' HARNESS_WEBUI_SECRET_KEY='' cli webui enable router
  check 'empty values count as missing' out_has 'Missing: HARNESS_WEBUI_ADMIN_EMAIL HARNESS_WEBUI_ADMIN_PASSWORD HARNESS_WEBUI_SECRET_KEY'
  cli_without HARNESS_WEBUI_ADMIN_PASSWORD --model test/model --with-webui
  check '--with-webui without a password fails' rc_fails
  check '--with-webui names the missing variable' out_has 'Missing: HARNESS_WEBUI_ADMIN_PASSWORD'
  check '--with-webui fails before prerequisite setup' out_lacks 'Checking Docker'
  check '--with-webui failure records nothing' test ! -e "$STATE/webui-enabled"
}

case_failed_first_start_records_no_email() {
  : >"$FAKE/no-image"
  : >"$FAKE/pull-fails"
  cli webui enable router
  check 'enable fails' rc_fails
  check 'no admin email recorded for an account that was never created' test ! -e "$STATE/webui-admin-email"
  rm -f "$FAKE/no-image" "$FAKE/pull-fails"
  HARNESS_WEBUI_ADMIN_EMAIL=second@example.test cli webui enable router
  check 'retry exits 0' rc_is 0
  check 'the retry email is the one recorded' state_is webui-admin-email second@example.test
}

case_failed_run_cleans_up_for_retry() {
  : >"$FAKE/run-fails"
  cli webui enable router
  check 'enable fails when the container cannot start' rc_fails
  check 'the leftover container is removed' no_container agent-harness-install-webui
  check 'the empty volume created for it is removed' no_volume agent-harness-install-webui-data
  check 'no admin email recorded' test ! -e "$STATE/webui-admin-email"
  rm -f "$FAKE/run-fails"
  HARNESS_WEBUI_ADMIN_EMAIL=third@example.test cli webui enable router
  check 'retry exits 0' rc_is 0
  check 'the retry email is recorded for the fresh volume' state_is webui-admin-email third@example.test
  check 'show prints it' test -n "$(cat "$STATE/webui-admin-email")"
}

case_failed_recreate_keeps_data_and_retries() {
  cli webui enable router
  : >"$FAKE/run-fails"
  HARNESS_WEBUI_PORT=3100 cli webui enable router
  check 'enable fails when the replacement cannot start' rc_fails
  check 'the leftover container is removed' no_container agent-harness-install-webui
  check 'the existing data volume is kept' has_volume agent-harness-install-webui-data
  check 'the recorded admin email is kept' state_is webui-admin-email owner@example.test
  rm -f "$FAKE/run-fails"
  : >"$FAKE/docker.log"
  HARNESS_WEBUI_PORT=3100 cli webui enable router
  check 'retry exits 0' rc_is 0
  check 'retry creates the container again' log_has '-p 127.0.0.1:3100:8080'
  check 'retry reuses the data volume' log_lacks 'volume create'
}

case_unknown_verb_and_option() {
  cli webui frobnicate
  check 'unknown verb fails' rc_fails
  cli webui enable router --nope
  check 'unknown option fails' rc_fails
  check 'nothing started' log_lacks 'docker run'
}

case_remove_network_if_unused() {
  mkdir -p "$STATE"
  printf '1' >"$STATE/webui-enabled"
  mkdir -p "$FAKE/networks/agent-harness-install-backend"
  local lib="$SCRIPT_DIR/scripts/lib"
  RC=0
  (
    set -euo pipefail
    HARNESS_BACKEND_NETWORK=agent-harness-install-backend
    . "$lib/colors.sh"
    . "$lib/state.sh"
    . "$lib/webui.sh"
    printf 'agent-harness-install-backend\n' >"$FAKE/containers/agent-harness-install-ir/networks"
    webui_remove_network_if_unused
    [[ -d "$FAKE/networks/agent-harness-install-backend" ]] || exit 11
    : >"$FAKE/containers/agent-harness-install-ir/networks"
    webui_remove_network_if_unused
    [[ ! -d "$FAKE/networks/agent-harness-install-backend" ]] || exit 12
  ) >"$LOG" 2>&1 || RC=$?
  check 'network kept while a container is attached, removed once empty' rc_is 0
}

case_agent_enable_adds_connection() {
  setup_agent_world
  printf 'FOO=bar\n' >"$HENV"
  cli webui enable both
  check 'agent enable exits 0' rc_is 0
  check 'agent recorded' state_is webui-agent hermes
  check 'the Router connection is kept' test ! -e "$STATE/webui-agent-only"
  check 'API server enabled in the managed block' henv_has 'API_SERVER_ENABLED=true'
  check 'API server bound to the backend network gateway' henv_has 'API_SERVER_HOST=172.30.0.1'
  check 'API server port' henv_has 'API_SERVER_PORT=8642'
  check 'a 64-character key was generated' agent_key_is_64_chars
  check 'existing .env lines kept' henv_has 'FOO=bar'
  check '.env stays owner-only' test "$(stat -c %a "$HENV")" = 600
  check 'the gateway was started' gateway_starts 1
  check 'the gateway is up' gateway_up
  check 'the gateway does not hold the deployment lock' test ! -e "$FAKE/gateway-holds-lock"
  check 'the gateway pid is recorded' test -s "$STATE/webui-agent-gateway.pid"
  check 'container recreated' log_has 'docker run'
  check 'both connections configured' env_arg_has 'OPENAI_API_BASE_URLS=http://agent-harness-install-ir:8000/v1;http://172.30.0.1:8642/v1'
  check 'the keys are passed by name' env_arg_has 'OPENAI_API_KEYS'
  check 'the Router key and the agent key reached the container env' agent_keys_match_env
  check 'the agent key is kept out of argv' key_not_in_argv
  check 'the agent key is not stored by the installer' key_not_on_disk
  check 'the agent host bypasses the proxy' grep -Fq '172.30.0.1' "$FAKE/run-env-args.log"
  check 'stored connections reset once so the new one is picked up' log_count 'RESET_CONFIG_ON_START=True' 1
  check 'the host-exposure warning is printed' out_has 'on this host'
  check 'the key is not printed' out_lacks "$(agent_key)"
  check 'access info names the agent model' out_has 'hermes-agent'
  cli webui show
  check 'show reports the agent connection' out_has 'Open WebUI agent connection: hermes'
}

case_agent_enable_is_idempotent() {
  setup_agent_world
  cli webui enable agent
  local key
  key="$(agent_key)"
  : >"$FAKE/docker.log"
  cli webui enable agent
  check 'second enable exits 0' rc_is 0
  check 'container left alone' log_lacks 'docker run'
  check 'gateway not started again' gateway_starts 1
  check 'key unchanged' test "$(agent_key)" = "$key"
  check 'no second reset' log_lacks 'RESET_CONFIG_ON_START'
}

case_agent_disable_restores_router_only() {
  setup_agent_world
  printf 'FOO=bar\n' >"$HENV"
  cli webui enable agent
  : >"$FAKE/docker.log"
  : >"$FAKE/run-env-args.log"
  cli webui enable router
  check 'agent disable exits 0' rc_is 0
  check 'agent no longer recorded' test ! -e "$STATE/webui-agent"
  check 'the managed block is gone' henv_lacks 'API_SERVER'
  check 'other .env lines kept' henv_has 'FOO=bar'
  check 'the gateway this installer started is stopped' gateway_down
  check 'its pid file is gone' test ! -e "$STATE/webui-agent-gateway.pid"
  check 'container recreated with the Router connection only' env_arg_has 'OPENAI_API_BASE_URL=http://agent-harness-install-ir:8000/v1'
  check 'no plural connection list' env_arg_lacks 'OPENAI_API_KEYS'
  check 'stored connections reset once' log_count 'RESET_CONFIG_ON_START=True' 1
  : >"$FAKE/docker.log"
  cli webui enable router
  check 'enabling router mode twice is fine' rc_is 0
  check 'and leaves the container alone' log_lacks 'docker run'
}

case_agent_foreign_settings_refused() {
  setup_agent_world
  printf 'API_SERVER_KEY=mine\n' >"$HENV"
  cli webui enable agent
  check 'enable fails' rc_fails
  check 'explains why' out_has 'outside the block'
  check 'the operator settings are untouched' test "$(cat "$HENV")" = 'API_SERVER_KEY=mine'
  check 'no gateway started' gateway_starts 0
  check 'no container started' log_lacks 'docker run'
}

case_agent_retry_after_failure_still_resets() {
  setup_agent_world
  printf 'API_SERVER_KEY=mine\n' >"$HENV"
  cli webui enable both
  check 'the first attempt fails' rc_fails
  rm -f "$HENV"
  : >"$FAKE/docker.log"
  cli webui enable both
  check 'the retry exits 0' rc_is 0
  check 'the retry resets the stored connections' log_count 'RESET_CONFIG_ON_START=True' 1
  check 'the retry offers both connections' env_arg_has 'OPENAI_API_BASE_URLS=http://agent-harness-install-ir:8000/v1;http://172.30.0.1:8642/v1'
}

case_agent_foreign_gateway_not_restarted() {
  setup_agent_world
  : >"$FAKE/gateway-up"
  echo 4242 >"$FAKE/gateway.pid"
  cli webui enable agent
  check 'enable fails rather than touching a gateway it did not start' rc_fails
  check 'tells how to restart it' out_has 'hermes gateway restart'
  check 'no gateway started' gateway_starts 0
  rm -f "$FAKE/gateway.pid" "$FAKE/gateway-up"
}

case_agent_remote_publish_guarded() {
  HARNESS_BIND_HOST=192.168.1.10 cli webui enable router
  mkdir -p "$HOME/.hermes"
  HARNESS_BIND_HOST=192.168.1.10 cli webui enable agent
  check 'refused while Open WebUI is published beyond loopback' rc_fails
  check 'names the override' out_has 'HARNESS_WEBUI_AGENT_ALLOW_REMOTE=1'
  check 'points at the Router-only mode' out_has 'router'
  check 'no gateway started' gateway_starts 0
  check '.env untouched' test ! -e "$HENV"
  HARNESS_WEBUI_AGENT_ALLOW_REMOTE=1 HARNESS_BIND_HOST=192.168.1.10 cli webui enable agent
  check 'the explicit override is honoured' rc_is 0
  check 'gateway started' gateway_up
}

case_agent_host_runtime_only() {
  setup_agent_world
  HARNESS_RUNTIME=openshell cli webui enable agent
  check 'refused in OpenShell mode' rc_fails
  check 'says why' out_has 'host runtime only'
  check 'points at the Router-only mode' out_has '--with-webui=router'
  check 'nothing recorded' test ! -e "$STATE/webui-agent"
  check 'no gateway started' gateway_starts 0
}

case_agent_needs_hermes() {
  setup_agent_world
  mv "$BIN/hermes" "$BIN/hermes.off"
  cli webui enable agent
  mv "$BIN/hermes.off" "$BIN/hermes"
  if ! real_hermes_present; then
    check 'enable fails without Hermes' rc_fails
    check 'says to install it' out_has 'Hermes is not installed'
    check 'points at the Router-only mode' out_has 'webui enable router'
    check 'no container recreated' log_lacks 'docker run'
  fi
}

case_agent_mode_arguments_validated() {
  mkdir -p "$HOME/.hermes"
  cli webui enable hermes
  check 'an unknown mode fails' rc_fails
  cli webui agent enable hermes
  check 'the removed agent verb fails' rc_fails
  check 'nothing recorded' test ! -e "$STATE/webui-enabled"
  check 'nothing started' gateway_starts 0
}

case_bare_enable_means_agent() {
  setup_agent_world
  cli webui enable
  check 'bare enable exits 0' rc_is 0
  check 'bare enable records the agent' state_is webui-agent hermes
  check 'bare enable is Hermes only' state_is webui-agent-only 1
  check 'bare enable offers the Hermes connection alone' env_arg_has 'OPENAI_API_BASE_URLS=http://172.30.0.1:8642/v1'
}

case_agent_install_flag_validated_early() {
  cli --model test/model --with-webui=bogus
  check 'an unknown mode fails' rc_fails
  check 'names the accepted modes' out_has 'expects router, agent or both'
  check 'fails before prerequisite setup' out_lacks 'Checking Docker'
  cli --model test/model --with-webui-agent hermes
  check 'the removed flag fails' rc_fails
  cli_without HARNESS_WEBUI_ADMIN_PASSWORD --model test/model --with-webui
  check 'the bare flag needs the credentials' out_has 'Missing: HARNESS_WEBUI_ADMIN_PASSWORD'
  HARNESS_BIND_HOST=192.168.1.10 cli --model test/model --with-webui
  check 'a LAN-published UI is refused before any setup' out_has 'HARNESS_WEBUI_AGENT_ALLOW_REMOTE=1'
  HARNESS_RUNTIME=openshell cli --model test/model --with-webui
  check 'OpenShell is refused for the agent mode before any setup' out_has '--with-webui=router'
  check 'fails before prerequisite setup in OpenShell mode' out_lacks 'Checking Docker'
  check 'nothing recorded' test ! -e "$STATE/webui-agent"
  check 'nothing enabled' test ! -e "$STATE/webui-enabled"
}

case_agent_survives_webui_disable_enable() {
  setup_agent_world
  cli webui enable both
  cli webui disable
  check 'disable exits 0' rc_is 0
  check 'the API server is not left running without the UI' gateway_down
  check 'the agent setting is kept' state_is webui-agent hermes
  check 'the managed .env block is removed' henv_lacks 'API_SERVER'
  : >"$FAKE/docker.log"
  cli webui enable both
  check 're-enable exits 0' rc_is 0
  check 'the block is written again' henv_has 'API_SERVER_ENABLED=true'
  check 'the gateway is started again' gateway_starts 2
  check 'with both connections' env_arg_has 'OPENAI_API_BASE_URLS=http://agent-harness-install-ir:8000/v1;http://172.30.0.1:8642/v1'
}

case_agent_warns_unless_hermes_uses_the_router() {
  setup_agent_world
  printf 'model:\n  base_url: "https://openrouter.ai/api/v1"\n' >"$HOME/.hermes/config.yaml"
  cli webui enable agent
  check 'a hosted default base_url is warned about' out_has 'not pointed at the Inference Router (http://127.0.0.1:8010/v1)'
  cli webui enable router
  printf 'model:\n  base_url: "http://127.0.0.1:8010/v1/"\n' >"$HOME/.hermes/config.yaml"
  cli webui enable agent
  check 'the Router URL (trailing slash or not) is not warned about' out_lacks 'not pointed at the Inference Router'
}

case_agent_port_change_restarts_its_gateway() {
  setup_agent_world
  cli webui enable agent
  HARNESS_WEBUI_AGENT_PORT=8650 cli webui enable agent
  check 'exits 0' rc_is 0
  check 'the gateway this installer started was restarted' gateway_starts 2
  check 'the block carries the new port' henv_has 'API_SERVER_PORT=8650'
  check 'the new URL reached Open WebUI' env_arg_has 'OPENAI_API_BASE_URLS=http://172.30.0.1:8650/v1'
}

case_agent_only_and_both_modes() {
  setup_agent_world
  cli webui enable agent
  check 'agent mode exits 0' rc_is 0
  check 'only the Hermes connection is configured' env_arg_has 'OPENAI_API_BASE_URLS=http://172.30.0.1:8642/v1'
  check 'the Router is not offered' env_arg_lacks 'OPENAI_API_BASE_URL=http://agent-harness-install-ir:8000/v1'
  check 'only the agent key reached the container env' test "$(cat "$FAKE/run-agent-keys")" = "$(agent_key)"
  check 'the agent key is kept out of argv' key_not_in_argv
  check 'the access info names the agent model' out_has 'hermes-agent'
  : >"$FAKE/docker.log"
  : >"$FAKE/run-env-args.log"
  cli webui enable both
  check 'switching to both exits 0' rc_is 0
  check 'both connections are configured' env_arg_has 'OPENAI_API_BASE_URLS=http://agent-harness-install-ir:8000/v1;http://172.30.0.1:8642/v1'
  check 'the stored connections are reset once' log_count 'RESET_CONFIG_ON_START=True' 1
  check 'agent-only is no longer recorded' test ! -e "$STATE/webui-agent-only"
  check 'the gateway was not restarted' gateway_starts 1
  : >"$FAKE/docker.log"
  cli webui enable both
  check 'enabling both twice leaves the container alone' log_lacks 'docker run'
  : >"$FAKE/docker.log"
  : >"$FAKE/run-env-args.log"
  cli webui enable agent
  check 'switching back to agent exits 0' rc_is 0
  check 'the Hermes connection is alone again' env_arg_has 'OPENAI_API_BASE_URLS=http://172.30.0.1:8642/v1'
  check 'and the stored connections are reset once more' log_count 'RESET_CONFIG_ON_START=True' 1
  cli webui enable router
  check 'router mode clears agent-only too' test ! -e "$STATE/webui-agent-only"
  check 'and the agent' test ! -e "$STATE/webui-agent"
}

case_agent_uninstall_cleans_up() {
  setup_agent_world
  printf 'FOO=bar\n' >"$HENV"
  cli webui enable agent
  RC=0
  (
    set -euo pipefail
    . "$SCRIPT_DIR/scripts/lib/colors.sh"
    . "$SCRIPT_DIR/scripts/lib/state.sh"
    . "$SCRIPT_DIR/scripts/lib/webui.sh"
    . "$SCRIPT_DIR/scripts/lib/webui-agent.sh"
    webui_agent_teardown
  ) >"$LOG" 2>&1 || RC=$?
  check 'teardown exits 0' rc_is 0
  check 'the gateway is stopped' gateway_down
  check 'the managed block is removed' henv_lacks 'API_SERVER'
  check 'other .env lines kept' henv_has 'FOO=bar'
}

printf 'TAP version 13\n'
run_case 'enable creates the container with the Router wiring and the supplied credentials' case_enable_creates_container
run_case 'enable twice leaves the running container alone' case_enable_is_idempotent
run_case 'a changed setting recreates the container and keeps the volume' case_changed_settings_recreate
run_case '--reset-config is one-shot' case_reset_config_flag
run_case 'a failed image pull leaves the running container in place' case_failed_pull_keeps_container
run_case 'HARNESS_WEBUI_BACKGROUND_TASKS=1 keeps background generation on' case_background_tasks_opt_in
run_case 'a foreign container of the same name is refused and never removed' case_foreign_container_refused
run_case 'a foreign volume of the same name is refused and never removed' case_foreign_volume_refused
run_case 'enable without a Router fails before creating anything' case_missing_router
run_case 'invalid settings fail before any Docker change' case_invalid_settings
run_case 'disable removes the container and keeps the data' case_disable_keeps_data
run_case 'disable --delete-data also removes the volume' case_disable_delete_data
run_case 'show prints the URL and admin email, never the credentials' case_show
run_case 'missing or weak credentials fail before any change' case_missing_credentials
run_case 'a failed first start leaves no stale admin email' case_failed_first_start_records_no_email
run_case 'a failed container start is cleaned up so the retry records its own email' case_failed_run_cleans_up_for_retry
run_case 'a failed recreate removes the leftover container, keeps the data and retries' case_failed_recreate_keeps_data_and_retries
run_case 'unknown verbs and options fail' case_unknown_verb_and_option
run_case 'the backend network is removed only when nothing is attached' case_remove_network_if_unused
run_case 'agent enable adds Hermes next to the Router (both) and keeps its key out of argv and state' case_agent_enable_adds_connection
run_case 'agent enable twice changes nothing' case_agent_enable_is_idempotent
run_case 'agent disable returns to the Router connection and cleans up what it added' case_agent_disable_restores_router_only
run_case 'API_SERVER settings the installer did not write are never overwritten' case_agent_foreign_settings_refused
run_case 'a retry after a failed agent enable still resets the stored connections' case_agent_retry_after_failure_still_resets
run_case 'a Hermes gateway the installer did not start is never restarted' case_agent_foreign_gateway_not_restarted
run_case 'the agent connection is refused while Open WebUI is published beyond loopback' case_agent_remote_publish_guarded
run_case 'the agent connection is refused in OpenShell mode' case_agent_host_runtime_only
run_case 'the agent connection needs Hermes installed' case_agent_needs_hermes
run_case 'agent mode is chosen by webui enable [router|agent|both], not by an agent name' case_agent_mode_arguments_validated
run_case 'bare webui enable means agent mode (Hermes only)' case_bare_enable_means_agent
run_case '--with-webui[=router|agent|both] is validated before any setup' case_agent_install_flag_validated_early
run_case 'webui disable stops the API server and removes its block, enable restores both' case_agent_survives_webui_disable_enable
run_case 'a Hermes base_url other than the Router is warned about' case_agent_warns_unless_hermes_uses_the_router
run_case 'a changed API port restarts the gateway the installer started' case_agent_port_change_restarts_its_gateway
run_case 'agent keeps Hermes as the only connection, both and router switch it, each switch resets once' case_agent_only_and_both_modes
run_case 'uninstall teardown stops the gateway and removes the .env block' case_agent_uninstall_cleans_up

printf '1..%d\n' "$N"
exit "$FAILED"
