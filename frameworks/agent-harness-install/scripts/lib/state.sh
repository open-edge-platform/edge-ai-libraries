# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# shellcheck shell=bash
# State directory management — an owner-only, symlink-refusing state root
# under the user's home directory.

HARNESS_STATE_DIRNAME="${HARNESS_STATE_DIRNAME:-.agent-harness-install}"
# Checked at load time (not in harness_state_root, which runs in subshells
# where error's exit would not stop the caller). "." would make the state
# root $HOME itself, which uninstall deletes recursively.
case "$HARNESS_STATE_DIRNAME" in
  . | .. | */* | *[[:cntrl:]]*)
    error "HARNESS_STATE_DIRNAME must be a single directory name, not '.', '..' or a path: '${HARNESS_STATE_DIRNAME}'" ;;
esac

harness_state_root() {
  printf '%s/%s' "$HOME" "$HARNESS_STATE_DIRNAME"
}

# Refuses any path outside the state root, or one with a symlink component
# (including the root itself, which ensure_state_dir would otherwise follow).
assert_state_path_safe() {
  local target="$1" root current relative component
  root="$(harness_state_root)"
  [[ -L "$root" ]] && error "Refusing symlinked state root: ${root}"
  case "$target" in
    "$root" | "$root"/*) ;;
    *) error "Refusing state path outside ${root}: ${target}" ;;
  esac
  current="$root"
  relative="${target#"$root"}"
  relative="${relative#/}"
  while [[ -n "$relative" ]]; do
    component="${relative%%/*}"
    current="${current}/${component}"
    [[ -L "$current" ]] && error "Refusing symlink in state path: ${current}"
    [[ "$relative" == "$component" ]] && break
    relative="${relative#*/}"
  done
}

ensure_state_dir() {
  local root
  root="$(harness_state_root)"
  assert_state_path_safe "$root"
  (umask 077 && mkdir -p "$root")
  chmod 700 "$root"
  assert_owned_by_current_user "$root"
  printf '%s' "$root"
}

# Refuses to trust a path whose owner isn't the current user — guards
# against another local account planting a file we'd otherwise read/replace.
assert_owned_by_current_user() {
  local target="$1" owner
  [[ -e "$target" || -L "$target" ]] || return 0
  owner="$(stat -c '%u' "$target" 2>/dev/null || true)"
  [[ -n "$owner" && "$owner" == "$(id -u)" ]] \
    || error "Refusing to trust ${target}: not owned by the current user."
}

# Serializes read-modify-write sequences (e.g. registry updates) across
# concurrent installer invocations. Best-effort no-op if flock is unavailable.
with_state_lock() {
  local lock_name="$1"
  shift
  if ! command_exists flock; then
    "$@"
    return
  fi
  local lock_file
  lock_file="$(ensure_state_dir)/.${lock_name}.lock"
  (
    flock -w 30 200 || error "Could not acquire lock '${lock_name}' within 30s."
    "$@"
  ) 200>"$lock_file"
}

# Serializes mutating CLI operations across install, model changes, and full
# uninstall. This lock lives beside (not inside) the removable state root.
with_deployment_lock() {
  [[ -n "${HOME:-}" ]] || error "HOME is not set; cannot lock the deployment."
  command_exists flock || error "flock is required to safely modify this deployment."
  local lock_file="${HOME}/${HARNESS_STATE_DIRNAME}.deployment.lock"
  [[ ! -L "$lock_file" ]] || error "Refusing symlinked deployment lock: ${lock_file}"
  if [[ -e "$lock_file" ]]; then
    [[ -f "$lock_file" ]] || error "Refusing non-regular deployment lock: ${lock_file}"
    assert_owned_by_current_user "$lock_file"
  fi
  (umask 077; : >>"$lock_file") || error "Could not create deployment lock: ${lock_file}"
  [[ -f "$lock_file" && ! -L "$lock_file" ]] \
    || error "Refusing unsafe deployment lock: ${lock_file}"
  chmod 600 "$lock_file" || error "Could not secure deployment lock: ${lock_file}"
  assert_owned_by_current_user "$lock_file"
  (
    flock -w 30 200 || error "Could not acquire deployment lock within 30s."
    "$@"
  ) 200>>"$lock_file"
}

# Atomic write via mktemp+rename (same-filesystem rename is POSIX-atomic).
# Uses Node's O_NOFOLLOW when available for stronger symlink-swap protection.
# Re-verifies the result so a symlink-swap race during the write is caught.
atomic_write_file() {
  local path="$1" content="$2" tmp
  assert_state_path_safe "$path"
  if command_exists node; then
    tmp="$(mktemp "${path}.tmp.XXXXXX")"
    node -e '
      const fs = require("node:fs");
      const path = process.argv[1];
      const content = fs.readFileSync(0, "utf8");
      const fd = fs.openSync(path, fs.constants.O_WRONLY | fs.constants.O_CREAT | fs.constants.O_TRUNC | fs.constants.O_NOFOLLOW, 0o600);
      fs.writeFileSync(fd, content);
      fs.closeSync(fd);
    ' "$tmp" <<<"$content" || { rm -f "$tmp"; error "Could not write ${path}"; }
    mv -f "$tmp" "$path"
  else
    tmp="$(mktemp "${path}.tmp.XXXXXX")"
    chmod 600 "$tmp"
    printf '%s' "$content" >"$tmp"
    mv -f "$tmp" "$path"
  fi
  assert_state_path_safe "$path"
  assert_owned_by_current_user "$path"
}

# tty_available -- true when stdin is a terminal or /dev/tty can be opened
# (installer piped from curl).
tty_available() {
  [[ -t 0 ]] && return 0
  local fd
  { exec {fd}</dev/tty; } 2>/dev/null || return 1
  exec {fd}<&-
}

# prompt_tty PROMPT VAR -- prints PROMPT and reads one line into VAR from stdin
# or /dev/tty (empty on EOF). Returns 1, leaving VAR alone, when neither is a terminal.
prompt_tty() {
  local _prompt_text="$1" _prompt_reply="" _prompt_fd
  local -n _prompt_out="$2"
  if [[ -t 0 ]]; then
    printf '%s' "$_prompt_text"
    IFS= read -r _prompt_reply || _prompt_reply=""
  elif { exec {_prompt_fd}</dev/tty; } 2>/dev/null; then
    printf '%s' "$_prompt_text"
    IFS= read -r _prompt_reply <&"$_prompt_fd" || _prompt_reply=""
    exec {_prompt_fd}<&-
  else
    return 1
  fi
  _prompt_out="$_prompt_reply"
}

# valid_port VALUE -- a canonical decimal port from 1 to 65535 (no sign, no leading zeros).
valid_port() {
  [[ "$1" =~ ^[1-9][0-9]{0,4}$ ]] && (( $1 <= 65535 ))
}

# wait_for_http_ok URL FAILURE STILL -- polls URL every 2s for up to 60s and
# returns 0 once it answers (or at once without curl). Otherwise warns
# "<FAILURE> within 60s ... it may still be <STILL>" and returns 1; callers
# treat that as non-fatal.
wait_for_http_ok() {
  local url="$1" failure="$2" still="$3" _
  command_exists curl || return 0
  for _ in $(seq 1 30); do
    curl -sf "$url" >/dev/null 2>&1 && return 0
    sleep 2
  done
  warn "${failure} within 60s (checked
${url}); it may still be ${still}. Retry if the next step fails."
  return 1
}

# resolve_bind_host — the address docker -p binds to (loopback unless
# HARNESS_BIND_HOST / --bind-host says otherwise; neither service authenticates).
resolve_bind_host() {
  printf '%s' "${HARNESS_BIND_HOST:-127.0.0.1}"
}

# resolve_probe_host — address for host-side health checks and printed endpoint
# URLs. A port published on a specific IP is not reachable via 127.0.0.1.
resolve_probe_host() {
  local host
  host="$(resolve_bind_host)" || return 1
  case "$host" in
    "" | 0.0.0.0 | "[::]") printf '127.0.0.1' ;;
    *) printf '%s' "$host" ;;
  esac
}

# is_valid_bind_host <address> — IPv4 (octets 0-255, no leading zeros) or bracketed IPv6.
is_valid_bind_host() {
  local octet
  if [[ "$1" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]]; then
    for octet in "${BASH_REMATCH[@]:1}"; do
      if [[ ${#octet} -gt 1 && "$octet" == 0* ]] || ((octet > 255)); then return 1; fi
    done
    return 0
  fi
  [[ "$1" =~ ^\[[0-9A-Fa-f:.]+\]$ ]]
}
