# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# shellcheck shell=bash
# Registers an arbitrary MCP endpoint URL with the installed agent, and installs
# skills for it, on the host or inside its OpenShell sandbox.
# Hermes's real, documented config.yaml shape, OpenClaw's own `mcp set`
# command and Deep Agents Code's user-level .mcp.json are built in; any other
# agent can be wired up via HARNESS_MCP_REGISTER_CMD (bring your own
# registration script) instead of this installer guessing its config format.

# Shared config half: runs on the host, or is piped into the sandbox (see openshell_config_exec).
AGENT_CONFIG_SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/agent-config.mjs"

hermes_config_path() {
  printf '%s' "${HERMES_CONFIG:-$HOME/.hermes/config.yaml}"
}

# Same rules as validName/validUrl in agent-config.mjs, so every host agent accepts and rejects the same input.
host_mcp_validate() {
  [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$ ]] \
    || error "Invalid MCP server name: use letters, digits, '_' and '-' (max 64)"
  [[ "$2" =~ ^https?://[^/?#@[:cntrl:][:space:]]+([/?#][^[:cntrl:][:space:]]*)?$ ]] \
    || error "Invalid MCP URL: expected http(s)://host[:port]/path without credentials"
  if [[ "$2" =~ ^https?://[^/?#]*:([0-9]+)([/?#]|$) ]]; then
    local port="${BASH_REMATCH[1]}"
    if (( ${#port} > 5 )) || (( 10#$port > 65535 )); then
      error "Invalid MCP URL: port out of range"
    fi
  fi
}

# Merges a remote MCP server entry into Hermes's config.yaml. Requires
# python3 with PyYAML: this project has no other YAML tooling, and
# hand-editing YAML with sed/awk is too fragile to trust for a config file a
# running agent depends on. Lock-protected so two concurrent registrations
# can't clobber each other.
hermes_register_mcp_endpoint() {
  local name="$1" url="$2"
  host_mcp_validate "$name" "$url"
  with_state_lock hermes-config _hermes_edit_mcp_endpoint_locked set "$name" "$url"
}

hermes_unregister_mcp_endpoint() {
  local name="$1"
  with_state_lock hermes-config _hermes_edit_mcp_endpoint_locked unset "$name"
}

_hermes_edit_mcp_endpoint_locked() {
  local action="$1" name="$2" url="${3:-}" config result
  config="$(hermes_config_path)"
  command_exists python3 || error "python3 is required to edit MCP endpoints
with Hermes (run ./startup.sh first, or edit ${config} manually instead)."
  mkdir -p "$(dirname "$config")"
  result="$(python3 - "$config" "$action" "$name" "$url" <<'PY'
import sys

try:
    import yaml
except ImportError:
    sys.exit(1)

config_path, action, name, url = sys.argv[1:5]
try:
    with open(config_path) as f:
        data = yaml.safe_load(f) or {}
except FileNotFoundError:
    data = {}

if action == "set":
    data.setdefault("mcp_servers", {})[name] = {
        "url": url,
        "transport": "streamable-http",
        "enabled": True,
        "connect_timeout": 15,
        "timeout": 120,
    }
elif name not in (data.get("mcp_servers") or {}):
    print("absent")
    sys.exit(0)
else:
    del data["mcp_servers"][name]

# Hermes's config can carry provider API keys, so write it 0600 -- plain
# open(..., "w") would use the process umask (commonly 0644) -- via a
# same-directory temp file (mkstemp creates it 0600) renamed into place, so a
# crash mid-write can't leave a truncated config. A symlink at the
# destination is refused rather than followed or silently replaced.
import os
import tempfile

if os.path.islink(config_path):
    sys.exit("Refusing to write through a symlink: " + config_path)
fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(config_path)), prefix=".config.", suffix=".tmp")
try:
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as f:
        yaml.safe_dump(data, f, default_flow_style=False, sort_keys=False)
    os.replace(tmp_path, config_path)
except BaseException:
    try:
        os.unlink(tmp_path)
    except OSError:
        pass
    raise
print("set" if action == "set" else "removed")
PY
  )" || error "Could not update the Hermes
config (install PyYAML: pip install pyyaml — or edit the file manually)."
  if [[ "$result" == absent ]]; then
    info "'${name}' is not registered with Hermes (${config})."
  elif [[ "$action" == set ]]; then
    ok "Registered '${name}' with Hermes (${config})"
  else
    ok "Removed '${name}' from Hermes (${config})"
  fi
}

# OpenClaw's own CLI has a real, documented MCP registration command
# (`openclaw mcp set <name> '<json>'`). A url-only entry defaults to SSE, so the
# transport is stated explicitly for Streamable HTTP servers.
openclaw_register_mcp_endpoint() {
  local name="$1" url="$2" url_esc json
  host_mcp_validate "$name" "$url"
  command_exists openclaw || error "openclaw CLI not found on PATH -- install it first."
  # Escape backslashes/quotes before embedding in the JSON string literal.
  url_esc="$(printf '%s' "$url" | sed 's/\\/\\\\/g; s/"/\\"/g')"
  json="{\"url\": \"${url_esc}\", \"transport\": \"streamable-http\"}"
  openclaw mcp set "$name" "$json" || error "'openclaw mcp set ${name}' failed."
  ok "Registered '${name}' with OpenClaw (openclaw mcp set)"
}

harness_register_mcp_endpoint() {
  local agent name url
  agent="$(canonical_agent_name "$1")" name="$2" url="$3"
  [[ -n "$name" && -n "$url" ]] || error "harness_register_mcp_endpoint requires a
service name and an endpoint URL."

  # Bring-your-own registration: lets any agent be wired up via its own real
  # config format without this installer having to guess or fabricate one.
  # Gets the same canonicalized agent name as the built-in dispatch below.
  if [[ -n "${HARNESS_MCP_REGISTER_CMD:-}" ]]; then
    info "Registering '${name}' via HARNESS_MCP_REGISTER_CMD…"
    "$HARNESS_MCP_REGISTER_CMD" "$agent" "$name" "$url" \
      || error "HARNESS_MCP_REGISTER_CMD failed for '${name}'."
    return
  fi

  case "$agent" in
    hermes) hermes_register_mcp_endpoint "$name" "$url" ;;
    openclaw) openclaw_register_mcp_endpoint "$name" "$url" ;;
    deepagents-code) dcode_register_mcp_endpoint "$name" "$url" ;;
    *) warn "MCP registration for '${agent}' isn't implemented here — this installer
hasn't verified its config format. Set HARNESS_MCP_REGISTER_CMD=<script> to plug
in your agent's real registration logic, or point it at ${url} manually." ;;
  esac
}

# Runs the shared config half on the host.
agent_config_host() {
  command_exists node || error "Node.js is required for this command (run ./startup.sh first)."
  node "$AGENT_CONFIG_SCRIPT" "$@"
}

# Deep Agents Code reads MCP servers from the user-level ~/.deepagents/.mcp.json, which it trusts
# without a per-project approval prompt.
dcode_register_mcp_endpoint() {
  local name="$1" url="$2"
  with_state_lock dcode-config agent_config_host mcp-set deepagents-code "$name" "$url" >/dev/null
  ok "Registered '${name}' with Deep Agents Code (${DEEPAGENTS_HOME:-$HOME/.deepagents}/.mcp.json)"
}

dcode_unregister_mcp_endpoint() {
  local name="$1" result
  result="$(with_state_lock dcode-config agent_config_host mcp-unset deepagents-code "$name")"
  if [[ "$result" == absent ]]; then
    info "'${name}' is not registered with Deep Agents Code."
  else
    ok "Removed '${name}' from Deep Agents Code"
  fi
}

openclaw_unregister_mcp_endpoint() {
  local name="$1" listed
  command_exists openclaw || error "openclaw CLI not found on PATH -- install it first."
  # The listing format is not pinned, so match the name as a whole word anywhere on a line.
  if listed="$(openclaw mcp list 2>/dev/null)" && ! grep -Eq -- "(^|[^A-Za-z0-9_-])${name}([^A-Za-z0-9_-]|$)" <<<"$listed"; then
    info "'${name}' is not registered with OpenClaw."
    return 0
  fi
  openclaw mcp unset "$name" || error "'openclaw mcp unset ${name}' failed."
  ok "Removed '${name}' from OpenClaw (openclaw mcp unset)"
}

harness_unregister_mcp_endpoint() {
  local agent name
  agent="$(canonical_agent_name "$1")" name="$2"
  [[ -n "$name" ]] || error "harness_unregister_mcp_endpoint requires a service name."
  case "$agent" in
    hermes) hermes_unregister_mcp_endpoint "$name" ;;
    openclaw) openclaw_unregister_mcp_endpoint "$name" ;;
    deepagents-code) dcode_unregister_mcp_endpoint "$name" ;;
    *) warn "MCP removal for '${agent}' isn't implemented here; edit its configuration manually." ;;
  esac
}

# --- Skills (host) -----------------------------------------------------------

agent_skill_hint() {
  case "$1" in
    hermes) info "Hermes discovers skills natively -- check 'hermes skills list', or restart Hermes if it doesn't appear." ;;
    openclaw) info "OpenClaw rescans skills automatically -- check 'openclaw skills list', or start a new session with /new." ;;
    deepagents-code) info "Deep Agents Code reads skills at startup -- check 'dcode skills list', or run /reload in a running session." ;;
  esac
}

agent_skill_check_agent() {
  case "$1" in
    hermes | openclaw | deepagents-code) ;;
    *) error "Skills are supported for hermes, openclaw and deepagents-code (got: $1)." ;;
  esac
}

agent_skill_install() {
  local agent="$1" local_path="$2" skill_name
  [[ -n "$local_path" ]] || error "Usage: ./install.sh skill install <path> [agent]"
  [[ -d "$local_path" ]] || error "Skill path must be a directory containing SKILL.md
(got: ${local_path}) — agents discover skills by directory, not a bare file."
  agent_skill_check_agent "$agent"
  skill_name="$(basename "$local_path")"
  validate_skill_name "$skill_name" || error "Invalid skill name derived from '${local_path}'
(directory name: '${skill_name}'). Use a name starting with a letter or digit, then letters, digits, '.', '_' or '-' (max 64, no spaces or '..')."
  if [[ "${HARNESS_RUNTIME:-host}" == openshell ]]; then
    openshell_skill_install "$agent" "$local_path" "$skill_name"
  else
    command_exists "$(agent_cli_bin "$agent")" \
      || warn "$(agent_display_name "$agent") CLI not found on PATH — installing a skill for an agent that isn't installed yet."
    agent_config_host skill-install "$agent" "$local_path" >/dev/null
    ok "Installed $(agent_display_name "$agent") skill '${skill_name}'"
  fi
  agent_skill_hint "$agent"
}

agent_skill_list() {
  local agent="$1" names skill_name HARNESS_AGENT="$1"
  agent_skill_check_agent "$agent"
  if [[ "${HARNESS_RUNTIME:-host}" == openshell ]]; then
    openshell_sandbox_ready
    names="$(openshell_config_exec skill-list "$agent")" || error "Could not list ${agent} skills in the sandbox."
  else
    names="$(agent_config_host skill-list "$agent")"
  fi
  if [[ -z "$names" ]]; then
    info "No $(agent_display_name "$agent") skills installed yet."
    return 0
  fi
  while IFS= read -r skill_name; do
    printf '  %s\n' "$skill_name"
  done <<<"$names"
}

agent_skill_remove() {
  local agent="$1" name="$2" HARNESS_AGENT="$1"
  [[ -n "$name" ]] || error "Usage: ./install.sh skill remove <name> [agent]"
  validate_skill_name "$name" || error "Invalid skill name: ${name}"
  agent_skill_check_agent "$agent"
  if [[ "${HARNESS_RUNTIME:-host}" == openshell ]]; then
    openshell_sandbox_ready
    openshell_config_exec skill-remove "$agent" "$name" >/dev/null \
      || error "Could not remove skill '${name}' from the ${agent} sandbox."
  else
    agent_config_host skill-remove "$agent" "$name" >/dev/null
  fi
  ok "Removed $(agent_display_name "$agent") skill '${name}'"
}

# --- OpenShell sandbox variants ---------------------------------------------
# These act on the sandbox of the agent named in HARNESS_AGENT (see openshell_load_profile).

openshell_sandbox_ready() {
  openshell_load_profile
  openshell_assert_owned
  openshell_ensure_ready
}

# openshell_config_exec <command> <agent> [args...] -- runs the shared config half inside the sandbox.
openshell_config_exec() {
  openshell_agent_exec /usr/bin/env HERMES_HOME=/home/node/.hermes HERMES_BIN=/home/node/.local/bin/hermes \
    /usr/local/bin/node --input-type=module - "$@" <"$AGENT_CONFIG_SCRIPT"
}

openshell_mcp_check_name() {
  [[ "$1" =~ ^[a-z][a-z0-9-]{0,39}$ ]] \
    || error "With --runtime openshell an MCP name uses lowercase letters, digits and hyphens, starts with a letter and is at most 40 characters."
}

openshell_mcp_register() {
  local agent="$1" name="$2" url="$3" rule parts host port path HARNESS_AGENT="$1"
  local -a binaries
  openshell_mcp_check_name "$name"
  parts="$(openshell_mcp_url_parts "$url")"
  read -r host port path <<<"$parts"
  rule="$(openshell_mcp_rule_name "$name")"
  mapfile -t binaries < <(openshell_mcp_binaries "$agent")
  openshell_sandbox_ready
  openshell_allow_mcp_endpoint "$rule" "$host" "$port" "$path" "${binaries[@]}"
  ok "Sandbox egress allowed: POST and DELETE ${host}:${port}${path} (and GET on that host:port)"
  if ! openshell_config_exec mcp-set "$agent" "$name" "$url" >/dev/null; then
    (openshell_remove_policy_rule "$rule") || true
    error "Could not write the ${agent} MCP configuration inside the sandbox (see above); the egress rule was removed (register again to restore an earlier '${name}')"
  fi
  ok "Registered '${name}' with $(agent_display_name "$agent") in sandbox ${OPENSHELL_NAME}"
  case "$agent" in
    openclaw) info "Start a new OpenClaw session to use '${name}'; restart the sandbox if OpenClaw does not list it." ;;
    *) info "Start a new $(agent_display_name "$agent") session to use '${name}'." ;;
  esac
}

openshell_mcp_remove() {
  local agent="$1" name="$2" result HARNESS_AGENT="$1"
  openshell_mcp_check_name "$name"
  openshell_sandbox_ready
  result="$(openshell_config_exec mcp-unset "$agent" "$name")" \
    || error "Could not update the ${agent} MCP configuration inside the sandbox."
  openshell_remove_policy_rule "$(openshell_mcp_rule_name "$name")"
  if [[ "$result" == absent ]]; then
    info "'${name}' was not registered with $(agent_display_name "$agent"); its egress rule, if any, was removed."
  else
    ok "Removed '${name}' from $(agent_display_name "$agent") in sandbox ${OPENSHELL_NAME}"
  fi
}

# openshell_skill_install <agent> <path> <name> -- streams the skill directory into a staging
# directory in the sandbox, which the config half then validates and moves into place.
openshell_skill_install() {
  # HARNESS_AGENT selects the sandbox profile read by openshell_load_profile.
  # shellcheck disable=SC2034
  local agent="$1" local_path="$2" skill_name="$3" stage HARNESS_AGENT="$1"
  command_exists tar || error "tar is required to copy a skill into the sandbox."
  openshell_sandbox_ready
  stage="$(openshell_agent_exec /usr/bin/mktemp -d /tmp/harness-skill.XXXXXX)" \
    || error "Could not create a staging directory in sandbox ${OPENSHELL_NAME}."
  [[ "$stage" =~ ^/tmp/harness-skill\.[A-Za-z0-9]{6}$ ]] || error "Unexpected staging directory from the sandbox: ${stage}"
  if tar -C "$(dirname "$local_path")" -cf - -- "$skill_name" \
      | openshell_agent_exec /usr/bin/tar -xf - -C "$stage" \
    && openshell_config_exec skill-install "$agent" "${stage}/${skill_name}" >/dev/null; then
    openshell_agent_exec /usr/bin/rm -rf -- "$stage" || true
    ok "Installed $(agent_display_name "$agent") skill '${skill_name}' in sandbox ${OPENSHELL_NAME}"
  else
    openshell_agent_exec /usr/bin/rm -rf -- "$stage" || true
    error "Could not install skill '${skill_name}' in the ${agent} sandbox (see above)."
  fi
}
