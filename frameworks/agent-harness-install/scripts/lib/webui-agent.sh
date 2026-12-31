# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# shellcheck shell=bash
# shellcheck disable=SC2034  # W_AGENT_* are read by webui.sh
# Agent modes for Open WebUI (`--with-webui[=agent|both]`, `./install.sh webui enable [agent|both]`).
#
# Open WebUI gets a connection to the Hermes API server (OpenAI-compatible, model "hermes-agent"),
# so chats can use Hermes's tools, skills and MCP servers: alone in agent mode, next to the Router
# connection in both mode. Hermes runs on the host as the current user; this library only
#   - writes one marked block (API_SERVER_*) into Hermes's own .env,
#   - runs `hermes gateway run` in the background, bound to the backend network's gateway
#     address (reachable from the Open WebUI container, not from the LAN),
#   - hands Open WebUI the URL and key (webui.sh passes the key by name, never in argv).
#
# State (installer state dir, owner-only):
#   webui-agent               the agent name (hermes); absent when the connection is off
#   webui-agent-only          present in agent mode: Open WebUI has no Router connection
#   webui-agent-gateway.pid   the gateway this installer started (the only one it ever stops)
#   webui-agent-gateway.log   its output

HARNESS_WEBUI_AGENT_PORT="${HARNESS_WEBUI_AGENT_PORT:-8642}"
# Set to 1 to allow the agent connection while Open WebUI is published beyond loopback.
HARNESS_WEBUI_AGENT_ALLOW_REMOTE="${HARNESS_WEBUI_AGENT_ALLOW_REMOTE:-}"
WEBUI_AGENT_BLOCK_BEGIN="# >>> agent-harness-install: Open WebUI agent connection (managed; removed by 'webui enable router')"
WEBUI_AGENT_BLOCK_END="# <<< agent-harness-install"
# The only agent Open WebUI can offer.
WEBUI_AGENT_NAME=hermes
# Set by webui_agent_record: the requested agent differs from what was recorded.
W_AGENT_CHANGED=""
# Set by webui_agent_configure_env: the block was written or changed in this run.
W_AGENT_ENV_CHANGED=""

webui_agent_name() {
  webui_read_state webui-agent
}

webui_agent_enabled() {
  [[ -n "$(webui_agent_name)" ]]
}

webui_agent_only() {
  [[ -n "$(webui_read_state webui-agent-only)" ]]
}

# The mode name that restores the recorded state with `webui enable`.
webui_agent_only_name() {
  if webui_agent_only; then printf 'agent'; else printf 'both'; fi
}

# webui_agent_record_only <1|""> -- Hermes without the Router connection; a change resets Open WebUI's stored connections.
webui_agent_record_only() {
  local new="$1" old=""
  if webui_agent_only; then old=1; fi
  [[ "$new" == "$old" ]] || W_AGENT_CHANGED=1
  if [[ -n "$new" ]]; then
    ensure_state_dir >/dev/null
    atomic_write_file "$(webui_state_file webui-agent-only)" "$new"
  else
    rm -f -- "$(webui_state_file webui-agent-only)"
  fi
}

webui_agent_validate_settings() {
  if [[ ! "$HARNESS_WEBUI_AGENT_PORT" =~ ^[0-9]+$ ]] || (( HARNESS_WEBUI_AGENT_PORT < 1 || HARNESS_WEBUI_AGENT_PORT > 65535 )); then
    error "HARNESS_WEBUI_AGENT_PORT must be between 1 and 65535 (got '${HARNESS_WEBUI_AGENT_PORT}')."
  fi
  [[ "${HARNESS_RUNTIME:-host}" != openshell ]] \
    || error "The Open WebUI agent mode supports the host runtime only (Hermes must run on this host, not in an OpenShell sandbox).
Use the Router-only mode: --with-webui=router (or ./install.sh webui enable router)."
}

# webui_agent_record <name|""> -- records the requested agent and flags a change.
webui_agent_record() {
  local new="$1"
  [[ "$new" == "$(webui_agent_name)" ]] || W_AGENT_CHANGED=1
  if [[ -n "$new" ]]; then
    ensure_state_dir >/dev/null
    atomic_write_file "$(webui_state_file webui-agent)" "$new"
  else
    rm -f -- "$(webui_state_file webui-agent)"
  fi
}

# The agent runs commands as this user, so anyone who can log in to Open WebUI gets them.
webui_agent_check_exposure() {
  local bind_host
  bind_host="$(resolve_bind_host)" || exit 1
  if [[ "$bind_host" != 127.0.0.1 && "$HARNESS_WEBUI_AGENT_ALLOW_REMOTE" != 1 ]]; then
    error "The agent connection lets every Open WebUI user run Hermes's tools (including commands on this host),
but Open WebUI is published on ${bind_host}. Keep it on 127.0.0.1 and use an SSH tunnel,
set HARNESS_WEBUI_AGENT_ALLOW_REMOTE=1 to accept that exposure, or use the Router-only mode (router)."
  fi
}

# The backend network's gateway address is the host as seen from the Open WebUI container.
webui_agent_bind_ip() {
  local out ip
  local -a ips=()
  out="$(docker network inspect -f '{{range .IPAM.Config}}{{.Gateway}} {{end}}' "$HARNESS_BACKEND_NETWORK")" \
    || error "Cannot inspect the network ${HARNESS_BACKEND_NETWORK}."
  read -ra ips <<<"$out"
  for ip in "${ips[@]}"; do
    if [[ "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
      printf '%s' "$ip"
      return 0
    fi
  done
  error "The network ${HARNESS_BACKEND_NETWORK} has no IPv4 gateway address."
}

webui_agent_hermes_home() {
  printf '%s' "${HERMES_HOME:-$HOME/.hermes}"
}

webui_agent_env_file() {
  printf '%s/.env' "$(webui_agent_hermes_home)"
}

webui_agent_hermes_bin() {
  if command_exists hermes; then
    command -v hermes
  elif [[ -x "${HARNESS_SHIM_DIR:-$HOME/.local/bin}/hermes" ]]; then
    printf '%s' "${HARNESS_SHIM_DIR:-$HOME/.local/bin}/hermes"
  else
    return 1
  fi
}

# webui_agent_block_value <file> <KEY> -- the value of KEY inside the managed block.
webui_agent_block_value() {
  [[ -f "$1" ]] || return 0
  awk -v b="$WEBUI_AGENT_BLOCK_BEGIN" -v e="$WEBUI_AGENT_BLOCK_END" -v k="$2" '
    $0 == b { inb = 1; next }
    $0 == e { inb = 0; next }
    inb && index($0, k "=") == 1 { print substr($0, length(k) + 2); exit }
  ' "$1"
}

# True when API_SERVER_* is set outside the managed block (the operator's own setup).
webui_agent_has_foreign_settings() {
  [[ -f "$1" ]] || return 1
  awk -v b="$WEBUI_AGENT_BLOCK_BEGIN" -v e="$WEBUI_AGENT_BLOCK_END" '
    $0 == b { inb = 1; next }
    $0 == e { inb = 0; next }
    !inb && $0 ~ /^[[:space:]]*(export[[:space:]]+)?API_SERVER_(ENABLED|HOST|PORT|KEY)[[:space:]]*=/ { found = 1 }
    END { exit found ? 0 : 1 }
  ' "$1"
}

# webui_agent_write_env <file> <ip> <key> -- replaces the managed block; every other line is kept.
webui_agent_write_env() {
  local file="$1" ip="$2" key="$3" tmp
  tmp="$(mktemp "${file}.tmp.XXXXXX")" || error "Could not write ${file}."
  {
    if [[ -f "$file" ]]; then
      awk -v b="$WEBUI_AGENT_BLOCK_BEGIN" -v e="$WEBUI_AGENT_BLOCK_END" '
        $0 == b { skip = 1; next }
        $0 == e { skip = 0; next }
        !skip
      ' "$file"
    fi
    printf '%s\nAPI_SERVER_ENABLED=true\nAPI_SERVER_HOST=%s\nAPI_SERVER_PORT=%s\nAPI_SERVER_KEY=%s\n%s\n' \
      "$WEBUI_AGENT_BLOCK_BEGIN" "$ip" "$HARNESS_WEBUI_AGENT_PORT" "$key" "$WEBUI_AGENT_BLOCK_END"
  } >"$tmp" || { rm -f -- "$tmp"; error "Could not write ${file}."; }
  chmod 600 "$tmp"
  mv -f -- "$tmp" "$file"
}

webui_agent_remove_block() {
  local file tmp
  file="$(webui_agent_env_file)"
  [[ -f "$file" && ! -L "$file" ]] || return 0
  grep -Fxq -- "$WEBUI_AGENT_BLOCK_BEGIN" "$file" || return 0
  tmp="$(mktemp "${file}.tmp.XXXXXX")" || error "Could not update ${file}."
  awk -v b="$WEBUI_AGENT_BLOCK_BEGIN" -v e="$WEBUI_AGENT_BLOCK_END" '
    $0 == b { skip = 1; next }
    $0 == e { skip = 0; next }
    !skip
  ' "$file" >"$tmp" || { rm -f -- "$tmp"; error "Could not update ${file}."; }
  chmod 600 "$tmp"
  mv -f -- "$tmp" "$file"
}

# webui_agent_configure_env <ip> -- sets W_AGENT_KEY and W_AGENT_ENV_CHANGED.
webui_agent_configure_env() {
  local ip="$1" home file key
  home="$(webui_agent_hermes_home)"
  [[ -d "$home" ]] || error "Hermes data directory ${home} not found. Install Hermes first: ./install.sh --harness hermes ..."
  file="$(webui_agent_env_file)"
  [[ ! -L "$file" ]] || error "Refusing symlinked Hermes env file: ${file}"
  if webui_agent_has_foreign_settings "$file"; then
    error "${file} already sets API_SERVER_* outside the block this installer manages.
Remove those lines to let the installer manage the API server, or add your own endpoint
to Open WebUI under Admin Settings > Connections instead."
  fi
  key="$(webui_agent_block_value "$file" API_SERVER_KEY)"
  W_AGENT_ENV_CHANGED=""
  if [[ -z "$key" ]]; then
    key="$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')"
    [[ ${#key} -ge 32 ]] || error "Could not generate the API server key."
  fi
  if [[ "$(webui_agent_block_value "$file" API_SERVER_ENABLED)" != true \
    || "$(webui_agent_block_value "$file" API_SERVER_HOST)" != "$ip" \
    || "$(webui_agent_block_value "$file" API_SERVER_PORT)" != "$HARNESS_WEBUI_AGENT_PORT" \
    || "$(webui_agent_block_value "$file" API_SERVER_KEY)" != "$key" ]]; then
    webui_agent_write_env "$file" "$ip" "$key"
    W_AGENT_ENV_CHANGED=1
  fi
  W_AGENT_KEY="$key"
}

webui_agent_healthy() {
  command_exists curl || return 1
  curl --noproxy '*' -sf --connect-timeout 2 --max-time 5 "http://${1}:${HARNESS_WEBUI_AGENT_PORT}/health" >/dev/null 2>&1
}

# The pid listening on the API port; empty when nothing is.
webui_agent_listener_pid() {
  local line
  line="$(ss -ltnpH "sport = :${HARNESS_WEBUI_AGENT_PORT}" 2>/dev/null || true)"
  if [[ "$line" =~ pid=([0-9]+) ]]; then
    printf '%s' "${BASH_REMATCH[1]}"
  fi
  return 0
}

webui_agent_recorded_pid() {
  local file pid
  file="$(webui_state_file webui-agent-gateway.pid)"
  [[ -f "$file" ]] || return 0
  assert_state_path_safe "$file"
  assert_owned_by_current_user "$file"
  pid="$(tr -d '[:space:]' <"$file")"
  [[ "$pid" =~ ^[0-9]+$ ]] && printf '%s' "$pid"
  return 0
}

# Stops only the gateway this installer started: the recorded pid must still be the
# listener on the API port, so a reused pid or a gateway you started yourself is left alone.
webui_agent_stop_gateway() {
  local pid listener i
  pid="$(webui_agent_recorded_pid)"
  [[ -n "$pid" ]] || { rm -f -- "$(webui_state_file webui-agent-gateway.pid)"; return 0; }
  listener="$(webui_agent_listener_pid)"
  if [[ "$pid" == "$listener" ]]; then
    kill "$pid" 2>/dev/null || true
    for ((i = 0; i < 20; i++)); do
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.5
    done
    if kill -0 "$pid" 2>/dev/null; then
      warn "The Hermes gateway (pid ${pid}) did not stop; stop it yourself."
      return 0
    fi
    info "Stopped the Hermes gateway this installer started"
  fi
  rm -f -- "$(webui_state_file webui-agent-gateway.pid)"
}

webui_agent_start_gateway() {
  local ip="$1" bin log i listener
  local -a launcher=(nohup)
  bin="$(webui_agent_hermes_bin)" || error "Hermes is not installed. Install it first: ./install.sh --harness hermes ..."
  ensure_state_dir >/dev/null
  log="$(webui_state_file webui-agent-gateway.log)"
  assert_state_path_safe "$log"
  (umask 077; : >"$log")
  if command_exists setsid; then launcher+=(setsid); fi
  info "Starting the Hermes gateway (API server on ${ip}:${HARNESS_WEBUI_AGENT_PORT})…"
  # 200>&-: the long-lived gateway must not inherit (and so hold) the deployment lock.
  "${launcher[@]}" "$bin" gateway run >"$log" 2>&1 </dev/null 200>&- &
  disown
  for ((i = 0; i < 90; i++)); do
    webui_agent_healthy "$ip" && break
    sleep 1
  done
  webui_agent_healthy "$ip" \
    || error "The Hermes API server did not answer on ${ip}:${HARNESS_WEBUI_AGENT_PORT} within 90s (log: ${log}).
If another Hermes gateway is already running (for example as a service), restart it so it reads the new
settings ('hermes gateway restart'), then re-run this command."
  listener="$(webui_agent_listener_pid)"
  if [[ -n "$listener" ]]; then
    atomic_write_file "$(webui_state_file webui-agent-gateway.pid)" "$listener"
  fi
  ok "Hermes API server is up on ${ip}:${HARNESS_WEBUI_AGENT_PORT}"
}

webui_agent_ensure_gateway() {
  local ip="$1" pid
  if webui_agent_healthy "$ip"; then
    [[ -n "$W_AGENT_ENV_CHANGED" ]] || return 0
    # A running gateway read the old settings; only one we started is restarted.
    pid="$(webui_agent_recorded_pid)"
    if [[ -n "$pid" && "$pid" == "$(webui_agent_listener_pid)" ]]; then
      webui_agent_stop_gateway
    else
      error "A Hermes gateway this installer did not start is already answering on ${ip}:${HARNESS_WEBUI_AGENT_PORT}.
Restart it so it reads the new API server settings ('hermes gateway restart'), then re-run this command."
    fi
  fi
  webui_agent_start_gateway "$ip"
}

# webui_agent_prepare -- called by webui_ensure; leaves the API server running and sets
# W_AGENT_URL, W_AGENT_HOST and W_AGENT_KEY.
webui_agent_prepare() {
  local ip router_url base_url
  webui_agent_validate_settings
  webui_agent_check_exposure
  command_exists ss || error "ss (iproute2) is required to manage the Hermes gateway."
  command_exists curl || error "curl is required to check the Hermes API server."
  webui_agent_hermes_bin >/dev/null \
    || error "Hermes is not installed, so Open WebUI cannot offer it. Install it first: ./install.sh --harness hermes ...
or use the Router-only mode: --with-webui=router (or ./install.sh webui enable router)."
  ip="$(webui_agent_bind_ip)" || exit 1
  webui_agent_configure_env "$ip"
  if [[ -n "$W_AGENT_CHANGED$W_AGENT_ENV_CHANGED" ]]; then
    warn "Hermes will run its tools (commands, files, MCP servers) on this host as $(id -un) for every
Open WebUI user. Consider a sandboxed terminal backend: hermes config set terminal.backend docker"
  fi
  # A fresh Hermes ships with a hosted default base_url, so only the Router's own URL counts.
  router_url="$(harness_llm_endpoint 2>/dev/null)" || router_url=""
  base_url="$(hermes_model_setting base_url)"
  if [[ -z "$base_url" || ( -n "$router_url" && "${base_url%/}" != "${router_url%/}" ) ]]; then
    warn "Hermes is not pointed at the Inference Router${router_url:+ (${router_url})} yet, so agent chats will fail; follow the Hermes steps printed by ./install.sh onboard."
  fi
  webui_agent_ensure_gateway "$ip"
  W_AGENT_HOST="$ip"
  W_AGENT_URL="http://${ip}:${HARNESS_WEBUI_AGENT_PORT}/v1"
}

# Stops the installer's gateway and removes its .env block (disable and uninstall).
webui_agent_teardown() {
  webui_agent_stop_gateway
  webui_agent_remove_block
}

# One status line for `./install.sh status`; silent when the connection is off.
webui_agent_status_line() {
  local ip
  webui_agent_enabled || return 0
  if ! ip="$(webui_agent_bind_ip 2>/dev/null)"; then
    info "Open WebUI agent connection: $(webui_agent_name) (the backend network is not available)"
  elif webui_agent_healthy "$ip"; then
    ok "Open WebUI agent connection: $(webui_agent_name) API server on ${ip}:${HARNESS_WEBUI_AGENT_PORT}"
  else
    warn "Open WebUI agent connection: the $(webui_agent_name) API server is not answering on ${ip}:${HARNESS_WEBUI_AGENT_PORT}; re-run $(webui_enable_command)"
  fi
}

