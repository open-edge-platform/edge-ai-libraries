# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# shellcheck shell=bash
# Optional Open WebUI chat front end (`--with-webui[=router|agent|both]`, `./install.sh webui <enable|disable|show>`).
#
# One container on the private backend network, talking to the Inference Router
# by container name (http://<router>:8000/v1) like the agents do, so every model
# call still goes through the Router. Published on the resolved bind host only
# (loopback unless HARNESS_BIND_HOST/the advertised host says otherwise).
#
# State (all in the installer state dir, owner-only):
#   webui-enabled      1 or 0; the installer re-applies Open WebUI on every run while 1
#   webui-admin-email  the admin account's email (not a secret), for `webui show`
#   webui-agent        the agent Open WebUI connects to (see webui-agent.sh), absent when off
#   webui-agent-only   present in agent mode: the agent is the only connection (no Router models)
#   webui-agent-applied  hash of the agent connection Open WebUI last started with (not a secret)
# The admin email, password and session signing key are chosen by the operator
# (HARNESS_WEBUI_ADMIN_EMAIL, HARNESS_WEBUI_ADMIN_PASSWORD, HARNESS_WEBUI_SECRET_KEY):
# nothing is defaulted or generated, and the password and key are never written to disk.
# The chat history and settings live in a labelled Docker volume. Open WebUI
# only reads the admin credentials while that volume has no users, and keeps
# the connection settings it stored on first start (see --reset-config).

HARNESS_WEBUI_IMAGE="${HARNESS_WEBUI_IMAGE:-ghcr.io/open-webui/open-webui:v0.14.3-slim}"
HARNESS_WEBUI_CONTAINER="${HARNESS_WEBUI_CONTAINER:-agent-harness-install-webui}"
HARNESS_WEBUI_VOLUME="${HARNESS_WEBUI_VOLUME:-agent-harness-install-webui-data}"
HARNESS_WEBUI_PORT="${HARNESS_WEBUI_PORT:-3000}"
HARNESS_WEBUI_ADMIN_EMAIL="${HARNESS_WEBUI_ADMIN_EMAIL:-}"
# Set to 1 to keep Open WebUI's title/tag/follow-up/autocomplete model calls on.
HARNESS_WEBUI_BACKGROUND_TASKS="${HARNESS_WEBUI_BACKGROUND_TASKS:-}"
# Label stamped on the container and volume this installer creates; a resource
# is only reused or removed when it carries it.
WEBUI_LABEL_KEY="io.agent-harness-install.managed-by"
WEBUI_LABEL_VALUE="webui"
WEBUI_CONFIG_LABEL_KEY="io.agent-harness-install.webui-config"
WEBUI_DATA_PATH=/app/backend/data
# Set by the argument parser and the ownership checks.
W_RESET_CONFIG=""
W_DELETE_DATA=""
W_OWNER=absent
W_NEW_VOLUME=""
# Set by webui-agent.sh: the agent connection's URL/host/key for this run.
W_AGENT_URL=""
W_AGENT_HOST=""
W_AGENT_KEY=""
W_OPENAI_API_KEYS=""

webui_state_file() {
  printf '%s/%s' "$(harness_state_root)" "$1"
}

# webui_read_state <file> -- prints the trimmed content, nothing when absent.
webui_read_state() {
  local file
  file="$(webui_state_file "$1")"
  [[ -f "$file" ]] || return 0
  assert_state_path_safe "$file"
  assert_owned_by_current_user "$file"
  tr -d '[:space:]' <"$file"
}

webui_is_enabled() {
  [[ "$(webui_read_state webui-enabled)" == 1 ]]
}

# True once Open WebUI was enabled at any time (also after a later disable).
webui_ever_enabled() {
  [[ -n "$(webui_read_state webui-enabled)" ]]
}

webui_record_enabled() {
  ensure_state_dir >/dev/null
  atomic_write_file "$(webui_state_file webui-enabled)" "$1"
}

webui_validate_settings() {
  if [[ ! "$HARNESS_WEBUI_PORT" =~ ^[0-9]+$ ]] || (( HARNESS_WEBUI_PORT < 1 || HARNESS_WEBUI_PORT > 65535 )); then
    error "HARNESS_WEBUI_PORT must be between 1 and 65535 (got '${HARNESS_WEBUI_PORT}')."
  fi
  if [[ -n "$HARNESS_WEBUI_ADMIN_EMAIL" && ! "$HARNESS_WEBUI_ADMIN_EMAIL" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]]; then
    error "HARNESS_WEBUI_ADMIN_EMAIL must be an email address (got '${HARNESS_WEBUI_ADMIN_EMAIL}')."
  fi
  [[ "$HARNESS_WEBUI_CONTAINER" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] \
    || error "HARNESS_WEBUI_CONTAINER is not a valid container name (got '${HARNESS_WEBUI_CONTAINER}')."
  [[ "$HARNESS_WEBUI_VOLUME" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] \
    || error "HARNESS_WEBUI_VOLUME is not a valid volume name (got '${HARNESS_WEBUI_VOLUME}')."
  [[ "$HARNESS_WEBUI_IMAGE" =~ ^[A-Za-z0-9][A-Za-z0-9_./:@-]*$ ]] \
    || error "HARNESS_WEBUI_IMAGE is not a valid image reference (got '${HARNESS_WEBUI_IMAGE}')."
}

# The operator chooses the admin login and the session signing key; none is defaulted or generated.
webui_require_credentials() {
  local -a missing=()
  [[ -n "$HARNESS_WEBUI_ADMIN_EMAIL" ]] || missing+=(HARNESS_WEBUI_ADMIN_EMAIL)
  [[ -n "${HARNESS_WEBUI_ADMIN_PASSWORD:-}" ]] || missing+=(HARNESS_WEBUI_ADMIN_PASSWORD)
  [[ -n "${HARNESS_WEBUI_SECRET_KEY:-}" ]] || missing+=(HARNESS_WEBUI_SECRET_KEY)
  if ((${#missing[@]} > 0)); then
    error "Open WebUI needs credentials that you choose; none are defaulted or generated.
Missing: ${missing[*]}
Set them before deploying (see docs/user-guide/open-webui.md):
  export HARNESS_WEBUI_ADMIN_EMAIL=<admin email>
  export HARNESS_WEBUI_ADMIN_PASSWORD=<admin password>
  export HARNESS_WEBUI_SECRET_KEY=<session signing key, at least 32 characters>"
  fi
  if ((${#HARNESS_WEBUI_SECRET_KEY} < 32)); then
    error "HARNESS_WEBUI_SECRET_KEY must be at least 32 characters (for example: openssl rand -base64 32)."
  fi
}

# Fails the command, rather than reporting "absent", when Docker cannot be queried.
webui_docker_has() {
  local kind="$1" name="$2" names
  case "$kind" in
    container) names="$(docker container ls -a --format '{{.Names}}')" ;;
    volume) names="$(docker volume ls --format '{{.Name}}')" ;;
    network) names="$(docker network ls --format '{{.Name}}')" ;;
  esac || error "Cannot inspect Docker ${kind}s (is the daemon running, and are you in the docker group?)."
  grep -Fxq -- "$name" <<<"$names"
}

# webui_ownership -- sets W_OWNER to absent, owned or foreign (same name, no label).
webui_ownership() {
  local label
  W_OWNER=absent
  webui_docker_has container "$HARNESS_WEBUI_CONTAINER" || return 0
  label="$(docker inspect -f "{{index .Config.Labels \"${WEBUI_LABEL_KEY}\"}}" "$HARNESS_WEBUI_CONTAINER")" \
    || error "Cannot inspect the container ${HARNESS_WEBUI_CONTAINER}."
  if [[ "$label" == "$WEBUI_LABEL_VALUE" ]]; then W_OWNER=owned; else W_OWNER=foreign; fi
}

# webui_volume_ownership -- same as webui_ownership, for the data volume.
webui_volume_ownership() {
  local label
  W_OWNER=absent
  webui_docker_has volume "$HARNESS_WEBUI_VOLUME" || return 0
  label="$(docker volume inspect -f "{{index .Labels \"${WEBUI_LABEL_KEY}\"}}" "$HARNESS_WEBUI_VOLUME")" \
    || error "Cannot inspect the volume ${HARNESS_WEBUI_VOLUME}."
  if [[ "$label" == "$WEBUI_LABEL_VALUE" ]]; then W_OWNER=owned; else W_OWNER=foreign; fi
}

# Joins the Router to the backend network (it is only on it by default when
# OVMS is managed), so Open WebUI can reach it by container name.
webui_join_router_to_network() {
  local networks
  docker inspect "$HARNESS_IR_CONTAINER" >/dev/null 2>&1 \
    || error "The Inference Router container (${HARNESS_IR_CONTAINER}) does not exist yet.
Provision inference first: ./install.sh inference --model <model>"
  networks="$(docker inspect -f '{{json .NetworkSettings.Networks}}' "$HARNESS_IR_CONTAINER")" \
    || error "Cannot inspect the container ${HARNESS_IR_CONTAINER}."
  if grep -Fq -- "\"${HARNESS_BACKEND_NETWORK}\":" <<<"$networks"; then
    return 0
  fi
  docker network connect "$HARNESS_BACKEND_NETWORK" "$HARNESS_IR_CONTAINER" >/dev/null \
    || error "Could not attach ${HARNESS_IR_CONTAINER} to the network ${HARNESS_BACKEND_NETWORK}."
}

# Non-fatal: the first start runs database migrations and can take a while.
webui_wait_ready() {
  local probe_host endpoint deadline
  command_exists curl || return 0
  probe_host="$(resolve_probe_host)" || probe_host="127.0.0.1"
  endpoint="http://${probe_host}:${HARNESS_WEBUI_PORT}/health"
  deadline=$((SECONDS + 120))
  while ((SECONDS < deadline)); do
    curl --noproxy '*' -sf --connect-timeout 2 --max-time 5 "$endpoint" >/dev/null 2>&1 && return 0
    sleep 2
  done
  warn "Open WebUI did not report healthy within 120s (checked ${endpoint}); it may
still be starting. Check: docker logs ${HARNESS_WEBUI_CONTAINER}"
  return 1
}

webui_config_hash() {
  printf '%s\n' "$@" | sha256sum | cut -d' ' -f1
}

# webui_run_container <config-label> <bind-host> <docker-run-args...>
webui_run_container() {
  local config_label="$1" bind_host="$2" out
  shift 2
  # Secrets are passed by name from the prefix assignments, so they stay out of argv.
  if ! out="$(WEBUI_SECRET_KEY="$HARNESS_WEBUI_SECRET_KEY" WEBUI_ADMIN_PASSWORD="$HARNESS_WEBUI_ADMIN_PASSWORD" \
    OPENAI_API_KEYS="$W_OPENAI_API_KEYS" \
    docker run -d --name "$HARNESS_WEBUI_CONTAINER" --restart unless-stopped \
    --network "$HARNESS_BACKEND_NETWORK" \
    -p "${bind_host}:${HARNESS_WEBUI_PORT}:8080" \
    -v "${HARNESS_WEBUI_VOLUME}:${WEBUI_DATA_PATH}" \
    --label "${WEBUI_LABEL_KEY}=${WEBUI_LABEL_VALUE}" \
    --label "${WEBUI_CONFIG_LABEL_KEY}=${config_label}" \
    "$@" \
    "$HARNESS_WEBUI_IMAGE" 2>&1)"; then
    printf '%s\n' "$out" >&2
    # A created-but-failed container carries the new config label, so a retry would only `docker start` it.
    docker rm -f "$HARNESS_WEBUI_CONTAINER" >/dev/null 2>&1 || true
    # A first start that failed holds no data: drop the empty volume so the retry begins from scratch.
    if [[ -n "$W_NEW_VOLUME" ]]; then
      docker volume rm "$HARNESS_WEBUI_VOLUME" >/dev/null 2>&1 || true
    fi
    error "Could not start Open WebUI -- a common cause is port ${HARNESS_WEBUI_PORT} already in use."
  fi
  # Recorded only once the container exists, so a failed first start cannot leave a stale email behind.
  # Only a volume created by this run takes the account from the environment; an older one keeps its own.
  if [[ -n "$W_NEW_VOLUME" && -z "$(webui_read_state webui-admin-email)" ]]; then
    ensure_state_dir >/dev/null
    atomic_write_file "$(webui_state_file webui-admin-email)" "$HARNESS_WEBUI_ADMIN_EMAIL"
  fi
  W_NEW_VOLUME=""
}

# webui_ensure -- idempotent: reuses the running container when its settings are
# unchanged, otherwise recreates it (the data volume is kept either way).
webui_ensure() {
  local bind_host ir_url config_hash current no_proxy_combined volume_owned="" agent_applied applied_prev
  local -a proxy_args=() env_args=() credential_args=()
  command_exists docker || error "Docker is required to run Open WebUI."
  webui_validate_settings
  if ! bind_host="$(resolve_bind_host)" || [[ -z "$bind_host" ]]; then
    error "Could not resolve the address to publish Open WebUI on; refusing to publish on all interfaces."
  fi
  if [[ "${HARNESS_RUNTIME:-host}" == openshell && "$bind_host" != 127.0.0.1 ]]; then
    error "OpenShell mode requires HARNESS_BIND_HOST=127.0.0.1; Open WebUI must not be LAN-published."
  fi
  webui_ownership
  if [[ "$W_OWNER" == foreign ]]; then
    error "A container named ${HARNESS_WEBUI_CONTAINER} exists but was not created by this installer, so it is not reused or removed.
Rename or remove it, or set HARNESS_WEBUI_CONTAINER to another name."
  fi
  webui_volume_ownership
  if [[ "$W_OWNER" == foreign ]]; then
    error "A volume named ${HARNESS_WEBUI_VOLUME} exists but was not created by this installer, so it is not used.
Set HARNESS_WEBUI_VOLUME to another name."
  fi
  if [[ "$W_OWNER" == owned ]]; then volume_owned=1; fi
  ensure_backend_network
  webui_join_router_to_network
  W_AGENT_URL="" W_AGENT_HOST="" W_OPENAI_API_KEYS=""
  if webui_agent_enabled; then webui_agent_prepare; fi

  info "Configuring Open WebUI on port ${HARNESS_WEBUI_PORT}…"
  ir_url="http://${HARNESS_IR_CONTAINER}:8000/v1"

  # The credentials stay out of the hash: Open WebUI reads them only on the first
  # start of a fresh volume, so changing them never recreates a running container.
  if [[ -n "$W_AGENT_URL" ]] && webui_agent_only; then
    # The agent's key is passed by name, so it stays out of argv and the hash.
    W_OPENAI_API_KEYS="${W_AGENT_KEY}"
    env_args=(-e "OPENAI_API_BASE_URLS=${W_AGENT_URL}" -e OPENAI_API_KEYS)
  elif [[ -n "$W_AGENT_URL" ]]; then
    W_OPENAI_API_KEYS="not-needed;${W_AGENT_KEY}"
    env_args=(-e "OPENAI_API_BASE_URLS=${ir_url};${W_AGENT_URL}" -e OPENAI_API_KEYS)
  else
    env_args=(-e "OPENAI_API_BASE_URL=${ir_url}" -e "OPENAI_API_KEY=not-needed")
  fi
  env_args+=(
    -e ENABLE_OLLAMA_API=false -e ENABLE_SIGNUP=false
    -e WEBUI_SECRET_KEY -e WEBUI_ADMIN_PASSWORD
  )
  # One local model serves everything: keep the extra background generations off.
  if [[ -z "$HARNESS_WEBUI_BACKGROUND_TASKS" ]]; then
    env_args+=(
      -e ENABLE_TITLE_GENERATION=false -e ENABLE_TAGS_GENERATION=false
      -e ENABLE_FOLLOW_UP_GENERATION=false -e ENABLE_AUTOCOMPLETE_GENERATION=false
      -e ENABLE_RETRIEVAL_QUERY_GENERATION=false
    )
  fi
  # Open WebUI keeps the connections it stored on first start. The applied agent connection is
  # recorded only after a successful start, so a failed attempt is reset again on the retry.
  agent_applied=none
  if [[ -n "$W_AGENT_URL" ]]; then
    agent_applied="$(webui_config_hash "${W_AGENT_URL};${W_AGENT_KEY};$(webui_agent_only_name)")" \
      || error "Could not compute the agent connection hash."
  fi
  applied_prev="$(webui_read_state webui-agent-applied)"
  if [[ -n "$volume_owned" && -z "$W_RESET_CONFIG" && "${applied_prev:-none}" != "$agent_applied" ]]; then
    W_RESET_CONFIG=1
    info "Resetting Open WebUI's stored connection settings so the agent change takes effect (chats and accounts are kept)."
  fi
  docker_proxy_env_args_into proxy_args
  # The Router is reached by container name, so it must bypass a corporate proxy.
  no_proxy_combined="${NO_PROXY:-}"
  no_proxy_combined="${no_proxy_combined:+${no_proxy_combined},}${no_proxy:-}"
  no_proxy_combined="${no_proxy_combined:+${no_proxy_combined},}${HARNESS_IR_CONTAINER}"
  no_proxy_combined="${no_proxy_combined}${W_AGENT_HOST:+,${W_AGENT_HOST}}"
  proxy_args+=(-e "NO_PROXY=${no_proxy_combined}" -e "no_proxy=${no_proxy_combined}")

  config_hash="$(webui_config_hash "$HARNESS_WEBUI_IMAGE" "$bind_host" "$HARNESS_WEBUI_PORT" \
    "$HARNESS_BACKEND_NETWORK" "$HARNESS_WEBUI_VOLUME" "${env_args[@]}" "${proxy_args[@]}")" \
    || error "Could not compute the Open WebUI configuration hash."

  webui_ownership
  if [[ "$W_OWNER" == owned ]]; then
    current="$(docker inspect -f "{{index .Config.Labels \"${WEBUI_CONFIG_LABEL_KEY}\"}}" "$HARNESS_WEBUI_CONTAINER")" \
      || error "Cannot inspect the container ${HARNESS_WEBUI_CONTAINER}."
    if [[ -z "$W_RESET_CONFIG" && "$current" == "$config_hash" ]]; then
      if [[ "$(docker inspect -f '{{.State.Running}}' "$HARNESS_WEBUI_CONTAINER" 2>/dev/null)" != true ]]; then
        docker start "$HARNESS_WEBUI_CONTAINER" >/dev/null \
          || error "Could not start the existing Open WebUI container ${HARNESS_WEBUI_CONTAINER}."
      fi
      webui_wait_ready || true
      ok "Open WebUI is running (${HARNESS_WEBUI_CONTAINER})"
      return 0
    fi
  fi

  # Needed only to create a container, so an unchanged deployment re-runs without them.
  webui_require_credentials
  credential_args=(-e "WEBUI_ADMIN_EMAIL=${HARNESS_WEBUI_ADMIN_EMAIL}" -e "WEBUI_ADMIN_NAME=Admin")

  # Pull before removing, so a failed pull leaves the running container in place.
  if ! docker image inspect "$HARNESS_WEBUI_IMAGE" >/dev/null 2>&1; then
    spin "Pulling Open WebUI image ${HARNESS_WEBUI_IMAGE}" docker pull "$HARNESS_WEBUI_IMAGE" \
      || error "Could not pull ${HARNESS_WEBUI_IMAGE} -- check network access and registry rate limits."
  fi
  if [[ "$W_OWNER" == owned ]]; then
    docker rm -f "$HARNESS_WEBUI_CONTAINER" >/dev/null \
      || error "Could not replace the Open WebUI container ${HARNESS_WEBUI_CONTAINER}."
  fi
  webui_volume_ownership
  if [[ "$W_OWNER" == absent ]]; then
    docker volume create --label "${WEBUI_LABEL_KEY}=${WEBUI_LABEL_VALUE}" "$HARNESS_WEBUI_VOLUME" >/dev/null \
      || error "Could not create the volume ${HARNESS_WEBUI_VOLUME}."
    W_NEW_VOLUME=1
  fi

  # RESET_CONFIG_ON_START re-applies on every container start, so it runs in a first
  # container that is replaced once healthy. Its label differs, so a later plain
  # enable replaces it if that never happened.
  if [[ -n "$W_RESET_CONFIG" ]]; then
    webui_run_container "${config_hash}+reset" "$bind_host" \
      "${env_args[@]}" "${credential_args[@]}" "${proxy_args[@]}" -e RESET_CONFIG_ON_START=True
    if ! { command_exists curl && webui_wait_ready; }; then
      warn "Open WebUI was not confirmed healthy after the settings reset, so it still carries the
one-shot reset flag. Re-run $(webui_enable_command) to start it without it."
      return 0
    fi
    docker rm -f "$HARNESS_WEBUI_CONTAINER" >/dev/null \
      || error "Could not replace the Open WebUI container ${HARNESS_WEBUI_CONTAINER}."
  fi
  webui_run_container "$config_hash" "$bind_host" \
    "${env_args[@]}" "${credential_args[@]}" "${proxy_args[@]}"
  ensure_state_dir >/dev/null
  atomic_write_file "$(webui_state_file webui-agent-applied)" "$agent_applied"
  # Router mode: take down what an earlier agent mode left behind (the gateway and the .env block).
  if ! webui_agent_enabled; then webui_agent_teardown; fi
  webui_wait_ready || true
  ok "Open WebUI is running on port ${HARNESS_WEBUI_PORT}"
}

# The command that restarts Open WebUI in the mode that is recorded.
webui_enable_command() {
  if webui_agent_enabled; then
    printf './install.sh webui enable %s' "$(webui_agent_only_name)"
  else
    printf './install.sh webui enable router'
  fi
}

# webui_check_mode <router|agent|both> -- fails early where the mode cannot work.
webui_check_mode() {
  case "$1" in
    agent | both) webui_agent_validate_settings; webui_agent_check_exposure ;;
    router) ;;
    *) usage; error "Unknown Open WebUI mode '${1}' (expected router, agent or both)." ;;
  esac
}

# webui_record_mode <router|agent|both> -- router: Router only; agent: Hermes only; both: Router and Hermes.
webui_record_mode() {
  case "$1" in
    agent) webui_agent_record "$WEBUI_AGENT_NAME"; webui_agent_record_only 1 ;;
    both) webui_agent_record "$WEBUI_AGENT_NAME"; webui_agent_record_only "" ;;
    *) webui_agent_record ""; webui_agent_record_only "" ;;
  esac
}

# Used by the install flows: a no-op unless Open WebUI was enabled.
webui_ensure_if_enabled() {
  if webui_is_enabled; then
    webui_ensure
  fi
  return 0
}

# Removes the container only when this installer created it.
webui_remove() {
  command_exists docker || return 0
  webui_ownership
  case "$W_OWNER" in
    owned)
      docker rm -f "$HARNESS_WEBUI_CONTAINER" >/dev/null \
        || error "Could not remove the Open WebUI container ${HARNESS_WEBUI_CONTAINER}."
      ok "Open WebUI container removed" ;;
    foreign)
      warn "Not removing the container ${HARNESS_WEBUI_CONTAINER}: it was not created by this installer." ;;
  esac
}

# Deletes chat history and settings; only a volume this installer created.
webui_remove_data() {
  command_exists docker || return 0
  webui_volume_ownership
  case "$W_OWNER" in
    owned)
      docker volume rm "$HARNESS_WEBUI_VOLUME" >/dev/null \
        || error "Could not remove the volume ${HARNESS_WEBUI_VOLUME}."
      # A fresh volume gets a fresh account, so the recorded email goes with the data.
      rm -f -- "$(webui_state_file webui-admin-email)" "$(webui_state_file webui-agent-applied)"
      ok "Open WebUI data removed" ;;
    foreign)
      warn "Not removing the volume ${HARNESS_WEBUI_VOLUME}: it was not created by this installer." ;;
  esac
}

# Used by the uninstaller after every container is gone: with an external
# upstream the network exists only for Open WebUI, so it is not left behind.
webui_remove_network_if_unused() {
  local attached
  command_exists docker || return 0
  webui_ever_enabled || return 0
  webui_docker_has network "$HARNESS_BACKEND_NETWORK" || return 0
  attached="$(docker network inspect -f '{{len .Containers}}' "$HARNESS_BACKEND_NETWORK")" \
    || error "Cannot inspect the network ${HARNESS_BACKEND_NETWORK}."
  if [[ "$attached" == 0 ]]; then
    docker network rm "$HARNESS_BACKEND_NETWORK" >/dev/null \
      || error "Could not remove the private backend network."
  fi
}

webui_url() {
  local host
  host="$(resolve_advertised_host)" || return 1
  printf 'http://%s:%s' "$host" "$HARNESS_WEBUI_PORT"
}

# webui_print_access -- URL and admin email; the password is the one the operator set.
webui_print_access() {
  local url email
  url="$(webui_url)" || return 0
  email="$(webui_read_state webui-admin-email)"
  printf '\n%sOpen WebUI%s\n' "$C_BOLD" "$C_RESET"
  printf '  URL:       %s\n' "$url"
  printf '  Admin:     %s\n' "${email:-not recorded (the account in the kept data volume was created earlier)}"
  printf '  Password:  the HARNESS_WEBUI_ADMIN_PASSWORD you set before deploying\n'
  if webui_agent_enabled; then
    printf '  Agent:     the "hermes-agent" model runs Hermes with its tools and skills (they run on this host)\n'
  fi
  printf '\n'
}

# One status line for `./install.sh status`; silent when Open WebUI was never enabled.
webui_status_line() {
  local url
  webui_ever_enabled || return 0
  if ! webui_is_enabled; then
    info "Open WebUI is disabled"
    return 0
  fi
  if ! command_exists docker; then
    info "Open WebUI is enabled (Docker not installed)"
    return 0
  fi
  if [[ "$(docker inspect -f '{{.State.Running}}' "$HARNESS_WEBUI_CONTAINER" 2>/dev/null)" == true ]]; then
    if url="$(webui_url)"; then
      ok "Open WebUI running — ${url}"
    else
      warn "Open WebUI container is running, but its URL could not be resolved (see error above)."
    fi
  else
    warn "Open WebUI is enabled but its container is not running (${HARNESS_WEBUI_CONTAINER}); re-run $(webui_enable_command)"
  fi
  webui_agent_status_line
}

webui_show() {
  if ! webui_is_enabled; then
    info "Open WebUI is not enabled. Enable it with: ./install.sh webui enable"
    return 0
  fi
  webui_status_line
  webui_print_access
}

webui_parse_args() {
  local verb="$1"
  shift
  W_RESET_CONFIG="" W_DELETE_DATA="" W_MODE=""
  while [[ $# -gt 0 ]]; do
    case "$verb:$1" in
      enable:--reset-config) W_RESET_CONFIG=1 ;;
      enable:router | enable:agent | enable:both) W_MODE="$1" ;;
      disable:--delete-data) W_DELETE_DATA=1 ;;
      *) usage; error "Unknown option for 'webui ${verb}': $1" ;;
    esac
    shift
  done
}

run_webui_command() {
  local verb="${1:-}"
  [[ -n "$verb" ]] || { usage; error "webui requires a verb (enable/disable/show)."; }
  shift
  case "$verb" in
    enable | disable | show) ;;
    *) usage; error "Unknown webui verb: ${verb}" ;;
  esac
  webui_parse_args "$verb" "$@"
  case "$verb" in
    show) webui_show ;;
    enable)
      # Recorded first: a failed start is retried by the next install run, and a
      # Router recreated with an external upstream must still join the network.
      webui_validate_settings
      webui_require_credentials
      webui_check_mode "${W_MODE:-agent}"
      webui_record_enabled 1
      webui_record_mode "${W_MODE:-agent}"
      webui_ensure
      webui_print_access ;;
    disable)
      webui_remove
      # Nothing needs the agent's API server while the UI is off; enable writes it again.
      webui_agent_teardown
      webui_record_enabled 0
      if [[ -n "$W_DELETE_DATA" ]]; then webui_remove_data; fi
      ok "Open WebUI disabled" ;;
  esac
}
