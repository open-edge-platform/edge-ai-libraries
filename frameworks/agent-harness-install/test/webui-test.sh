#!/usr/bin/env bash
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# CLI-level test for `./install.sh webui <enable|disable|show>` (scripts/lib/webui.sh):
# runs the real entry point as a subprocess against stateful fake `docker`, `curl` and
# `flock` executables. Nothing touches the host; it does not replace a run on a real
# Docker host (the Open WebUI image itself is never started here).
set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_ROOT="$(mktemp -d)"
trap 'rm -rf -- "$TEST_ROOT"' EXIT

FAKE="$TEST_ROOT/fake"
BIN="$TEST_ROOT/bin"
export HOME="$TEST_ROOT/home"
export HARNESS_AGENT=hermes
export HARNESS_RUNTIME=host
export HARNESS_BIND_HOST=127.0.0.1
export FAKE
mkdir -p "$BIN" "$HOME"

cat >"$BIN/flock" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF

cat >"$BIN/curl" <<'EOF'
#!/usr/bin/env bash
echo '{}'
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
        if [[ "$3" == -f ]]; then grep -lx -- "$last" "$c"/*/networks 2>/dev/null | wc -l; fi ;;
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
  run)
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
    printf '%s' "${WEBUI_SECRET_KEY:-}" >"$FAKE/run-secret-env" ;;
  rm) rm -rf "$c/$last" ;;
  image) exit 0 ;;
  info) echo "[name=seccomp]" ;;
  start | pull) exit 0 ;;
esac
EOF
chmod +x "$BIN/flock" "$BIN/curl" "$BIN/docker"
export PATH="$BIN:$PATH"

N=0
FAILED=0
LOG="$TEST_ROOT/out.log"
CASE_NAME=""
STATE="$HOME/.agent-harness-install"

reset_world() {
  rm -rf "$STATE" "$FAKE/containers" "$FAKE/volumes" "$FAKE/networks" "$FAKE"/*.log "$FAKE"/run-*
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
# Windows file systems under Git Bash ignore chmod, so mode checks are skipped there.
chmod_is_effective() { : >"$TEST_ROOT/probe" && chmod 600 "$TEST_ROOT/probe" && [[ "$(stat -c %a "$TEST_ROOT/probe")" == 600 ]]; }
secret_files_private() { ! chmod_is_effective || [[ "$(stat -c %a "$STATE/webui-admin-password")" == 600 && "$(stat -c %a "$STATE/webui-secret-key")" == 600 ]]; }
password_matches_run() { [[ -s "$STATE/webui-admin-password" && "$(cat "$STATE/webui-admin-password")" == "$(cat "$FAKE/run-password-env")" ]]; }
password_not_in_argv() { ! grep -Fq -- "$(cat "$STATE/webui-admin-password")" "$FAKE/docker.log"; }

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
  cli webui enable
  check 'enable exits 0' rc_is 0
  check 'container created' has_container agent-harness-install-webui
  check 'published on the bind host only' log_has '-p 127.0.0.1:3000:8080'
  check 'data volume mounted' log_has '-v agent-harness-install-webui-data:/app/backend/data'
  check 'container carries the installer label' log_has 'io.agent-harness-install.managed-by=webui'
  check 'volume created with the installer label' log_has 'volume create --label io.agent-harness-install.managed-by=webui agent-harness-install-webui-data'
  check 'Router URL points at the Router container' env_arg_has 'OPENAI_API_BASE_URL=http://agent-harness-install-ir:8000/v1'
  check 'Ollama off' env_arg_has 'ENABLE_OLLAMA_API=false'
  check 'sign-up off' env_arg_has 'ENABLE_SIGNUP=false'
  check 'admin email preseeded' env_arg_has 'WEBUI_ADMIN_EMAIL=admin@example.com'
  check 'background generation off' env_arg_has 'ENABLE_TITLE_GENERATION=false'
  check 'secrets forwarded by name' env_arg_has 'WEBUI_ADMIN_PASSWORD'
  check 'admin password reached the container env' password_matches_run
  check 'admin password kept out of argv' password_not_in_argv
  check 'secret key persisted' test -s "$STATE/webui-secret-key"
  check 'secret files are owner-only' secret_files_private
  check 'enabled marker recorded' state_is webui-enabled 1
  check 'Router attached to the backend network' log_has 'network connect agent-harness-install-backend agent-harness-install-ir'
  check 'URL printed' out_has 'http://127.0.0.1:3000'
  check 'password not printed' out_lacks "$(cat "$STATE/webui-admin-password")"
}

case_enable_is_idempotent() {
  cli webui enable
  local first_pw
  first_pw="$(cat "$STATE/webui-admin-password")"
  : >"$FAKE/docker.log"
  cli webui enable
  check 'second enable exits 0' rc_is 0
  check 'container not recreated' log_lacks 'docker run'
  check 'container not removed' log_lacks 'docker rm'
  check 'password unchanged' state_is webui-admin-password "$first_pw"
  HARNESS_WEBUI_ADMIN_EMAIL=other@example.com cli webui enable
  check 'a later email change does not recreate the container' log_lacks 'docker run'
  check 'recorded admin email kept' state_is webui-admin-email admin@example.com
  HARNESS_WEBUI_ADMIN_EMAIL=other@example.com cli webui show
  check 'show prints the recorded email' out_has 'admin@example.com'
}

case_changed_settings_recreate() {
  cli webui enable
  : >"$FAKE/docker.log"
  HARNESS_WEBUI_PORT=3100 cli webui enable
  check 'exits 0' rc_is 0
  check 'old container replaced' log_has 'docker rm -f agent-harness-install-webui'
  check 'new port published' log_has '-p 127.0.0.1:3100:8080'
  check 'data volume not recreated' log_lacks 'volume create'
}

case_reset_config_flag() {
  cli webui enable --reset-config
  check 'exits 0' rc_is 0
  check 'one-shot reset passed' env_arg_has 'RESET_CONFIG_ON_START=True'
  : >"$FAKE/run-env-args.log"
  cli webui enable
  check 'plain enable recreates without the reset' env_arg_lacks 'RESET_CONFIG_ON_START=True'
}

case_background_tasks_opt_in() {
  HARNESS_WEBUI_BACKGROUND_TASKS=1 cli webui enable
  check 'exits 0' rc_is 0
  check 'title generation left at its default' env_arg_lacks 'ENABLE_TITLE_GENERATION=false'
}

case_foreign_container_refused() {
  mkdir -p "$FAKE/containers/agent-harness-install-webui"
  : >"$FAKE/containers/agent-harness-install-webui/label"
  cli webui enable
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
  cli webui enable
  check 'enable fails' rc_fails
  check 'explains why' out_has 'was not created by this installer'
  check 'no container started' no_container agent-harness-install-webui
  cli webui disable --delete-data
  check 'foreign volume kept' has_volume agent-harness-install-webui-data
}

case_missing_router() {
  rm -rf "$FAKE/containers/agent-harness-install-ir"
  cli webui enable
  check 'enable fails' rc_fails
  check 'tells how to provision inference' out_has './install.sh inference'
  check 'no container started' no_container agent-harness-install-webui
}

case_invalid_settings() {
  HARNESS_WEBUI_PORT=70000 cli webui enable
  check 'bad port fails' rc_fails
  check 'bad port names the variable' out_has 'HARNESS_WEBUI_PORT'
  HARNESS_WEBUI_ADMIN_EMAIL='not-an-email' cli webui enable
  check 'bad email fails' rc_fails
  check 'nothing started' log_lacks 'docker run'
  check 'nothing recorded as enabled' test ! -e "$STATE/webui-enabled"
}

case_disable_keeps_data() {
  cli webui enable
  cli webui disable
  check 'disable exits 0' rc_is 0
  check 'container removed' no_container agent-harness-install-webui
  check 'data volume kept' has_volume agent-harness-install-webui-data
  check 'marker records disabled' state_is webui-enabled 0
}

case_disable_delete_data() {
  cli webui enable
  cli webui disable --delete-data
  check 'disable exits 0' rc_is 0
  check 'container removed' no_container agent-harness-install-webui
  check 'data volume removed' no_volume agent-harness-install-webui-data
  check 'old password cleared' test ! -e "$STATE/webui-admin-password"
  check 'old email cleared' test ! -e "$STATE/webui-admin-email"
  HARNESS_WEBUI_ADMIN_EMAIL=new@example.com cli webui enable
  check 're-enable uses the new email' env_arg_has 'WEBUI_ADMIN_EMAIL=new@example.com'
}

case_show() {
  cli webui show
  check 'show exits 0 when not enabled' rc_is 0
  check 'reports not enabled' out_has 'not enabled'
  cli webui enable
  cli webui show
  check 'show exits 0' rc_is 0
  check 'show prints the URL' out_has 'http://127.0.0.1:3000'
  check 'show prints the admin email' out_has 'admin@example.com'
  check 'show hides the password' out_lacks "$(cat "$STATE/webui-admin-password")"
  cli webui show --show-password
  check 'show --show-password prints it' out_has "$(cat "$STATE/webui-admin-password")"
}

case_unknown_verb_and_option() {
  cli webui frobnicate
  check 'unknown verb fails' rc_fails
  cli webui enable --nope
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

printf 'TAP version 13\n'
run_case 'enable creates the container with the Router wiring and private credentials' case_enable_creates_container
run_case 'enable twice leaves the running container alone' case_enable_is_idempotent
run_case 'a changed setting recreates the container and keeps the volume' case_changed_settings_recreate
run_case '--reset-config is one-shot' case_reset_config_flag
run_case 'HARNESS_WEBUI_BACKGROUND_TASKS=1 keeps background generation on' case_background_tasks_opt_in
run_case 'a foreign container of the same name is refused and never removed' case_foreign_container_refused
run_case 'a foreign volume of the same name is refused and never removed' case_foreign_volume_refused
run_case 'enable without a Router fails before creating anything' case_missing_router
run_case 'invalid settings fail before any Docker change' case_invalid_settings
run_case 'disable removes the container and keeps the data' case_disable_keeps_data
run_case 'disable --delete-data also removes the volume' case_disable_delete_data
run_case 'show prints the URL and hides the password unless asked' case_show
run_case 'unknown verbs and options fail' case_unknown_verb_and_option
run_case 'the backend network is removed only when nothing is attached' case_remove_network_if_unused

printf '1..%d\n' "$N"
exit "$FAILED"
