# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# shellcheck shell=bash
# Inference Router (IR) -- a FastAPI/LiteLLM routing service that every
# inference request goes through; its single OpenAI-compatible endpoint is what
# agents are wired to (see harness_llm_endpoint in openvino.sh). Its one
# provider is this installer's OVMS or, when HARNESS_LLM_ROUTER_ENDPOINT is
# set, that external endpoint. The published intel/inference-router image is
# pulled unless HARNESS_IR_IMAGE names another.

HARNESS_IR_IMAGE="${HARNESS_IR_IMAGE:-intel/inference-router:2026.2.0}"
HARNESS_IR_CONTAINER="${HARNESS_IR_CONTAINER:-agent-harness-install-ir}"
# 8010, not IR's upstream default 8000, which this installer's OVMS
# (HARNESS_OVMS_REST_PORT) already claims on the same host.
HARNESS_IR_PORT="${HARNESS_IR_PORT:-8010}"
HARNESS_IR_WORKSPACE_DIR="${HARNESS_IR_WORKSPACE_DIR:-$HOME/.agent-harness-install/inference-router/workspace}"
# IR passes `type` through to LiteLLM as the `type/model` prefix. "hosted_vllm"
# is IR's documented type for a self-hosted OpenAI-compatible backend and works
# with auth scheme "none"; "openai" fails every request with "Missing
# credentials" because LiteLLM insists on an api_key. Override if needed.
HARNESS_IR_PROVIDER_TYPE="${HARNESS_IR_PROVIDER_TYPE:-hosted_vllm}"
# "Balanced" (single-provider passthrough), not "Intelligent": that loads an
# OpenVINO classifier onto the GPU just to choose between providers, which is
# pointless with one provider.
HARNESS_IR_ROUTING_POLICY="${HARNESS_IR_ROUTING_POLICY:-Balanced}"

inference_router_workspace_dir() {
  printf '%s' "$HARNESS_IR_WORKSPACE_DIR"
}

# validate_inference_router_options — rejects the removed source-build switch
# up front, rather than silently pulling a different image.
validate_inference_router_options() {
  [[ "${HARNESS_IR_BUILD_FROM_SOURCE:-}" != "1" ]] \
    || error "HARNESS_IR_BUILD_FROM_SOURCE is no longer supported. Build the Inference Router
yourself and point HARNESS_IR_IMAGE at it."
}

# ensure_inference_router_image — pulls the published image once; later runs
# reuse it.
ensure_inference_router_image() {
  validate_inference_router_options
  docker image inspect "$HARNESS_IR_IMAGE" >/dev/null 2>&1 && return 0
  [[ "$HARNESS_IR_IMAGE" != *:local ]] \
    || error "The locally built Inference Router image '${HARNESS_IR_IMAGE}' does not exist. Build it, or unset
HARNESS_IR_IMAGE to use the published image."
  spin "Pulling Inference Router image ${HARNESS_IR_IMAGE}" docker pull "$HARNESS_IR_IMAGE" \
    || error "Could not pull the Inference Router image '${HARNESS_IR_IMAGE}' -- check network
access and Docker Hub rate limits."
}

# write_inference_router_config model_name -- regenerates IR's
# workspace/config.yaml with a single provider pointed at this installer's OVMS
# (ovms_internal_endpoint) or, when HARNESS_LLM_ROUTER_ENDPOINT is set, that
# endpoint (HARNESS_LLM_ROUTER_API_KEY as bearer token if given). Overwritten on
# every run; use HARNESS_IR_PROVIDER_TYPE/HARNESS_IR_ROUTING_POLICY instead of
# editing. Lock-protected atomic mktemp+mv write: a plain `cat > config_file`
# would follow a symlink planted at that path (TOCTOU).
write_inference_router_config() {
  with_state_lock inference-router-config _write_inference_router_config_locked "$@"
}

# inference_router_telemetry_block — the config.yaml `telemetry:` section.
# In-memory by default; file-backed telemetry follows the persisted Router
# setting in metrics.json (see metrics.sh), so config regeneration preserves it.
inference_router_telemetry_block() {
  local persisted=""
  if declare -F metrics_state_get >/dev/null 2>&1; then
    persisted="$(metrics_state_get router.enabled)"
  fi
  if [[ "$persisted" == true ]]; then
    printf 'telemetry:\n  backend: "file"\n  file_path: "/app/ir_metrics.jsonl"\n  enabled: true'
  else
    printf 'telemetry:\n  backend: "memory"\n  enabled: true'
  fi
}

_write_inference_router_config_locked() {
  local model_name="$1" workspace_dir config_file tmp ovms_url ovms_url_esc model_esc
  local provider_name="ovms" auth_scheme="none" auth_key_line=""
  workspace_dir="$(inference_router_workspace_dir)"
  mkdir -p "$workspace_dir"
  config_file="${workspace_dir}/config.yaml"
  if [[ -n "${HARNESS_LLM_ROUTER_ENDPOINT:-}" ]]; then
    provider_name="external"
    ovms_url="$HARNESS_LLM_ROUTER_ENDPOINT"
    if [[ -n "${HARNESS_LLM_ROUTER_API_KEY:-}" ]]; then
      # The key itself never touches config.yaml: IR expands ${VAR} in its
      # config values from its own environment (the container gets
      # HARNESS_LLM_ROUTER_API_KEY via a by-name -e, see ensure_inference_router).
      auth_scheme="bearer"
      auth_key_line=$'\n        api_key: "${HARNESS_LLM_ROUTER_API_KEY}"'
    fi
  else
    # Container-to-container URL (container name + internal port), not the
    # host-facing ovms_endpoint: IR cannot reach OVMS via the host's loopback or
    # its published port. Both containers must be on HARNESS_BACKEND_NETWORK
    # (see ensure_backend_network).
    ovms_url="$(ovms_internal_endpoint)" || return 1
  fi
  # The file backend needs its JSONL file writable by the container's own uid.
  if declare -F metrics_router_prepare_file >/dev/null 2>&1 \
    && [[ "$(metrics_state_get router.enabled)" == true ]]; then
    metrics_router_prepare_file
  fi
  ovms_url_esc="$(escape_dq_string "$ovms_url")"
  model_esc="$(escape_dq_string "${model_name:-default}")"
  tmp="$(mktemp)"
  cat >"$tmp" <<EOF
# Managed by agent-harness-install -- regenerated on every run; manual edits
# here are overwritten. Routes IR's single provider at this installer's own
# OVMS, or at HARNESS_LLM_ROUTER_ENDPOINT when set. See
# HARNESS_IR_PROVIDER_TYPE/HARNESS_IR_ROUTING_POLICY to override.
log_level: "INFO"
providers:
  - name: "${provider_name}"
    type: "${HARNESS_IR_PROVIDER_TYPE}"
    model: "${model_esc}"
    enabled: true
    settings:
      endpoint: "${ovms_url_esc}"
      auth:
        scheme: "${auth_scheme}"${auth_key_line}
plugins:
  prerouting: []
  postrouting: []
  postresponse: []
routing:
  policy: "${HARNESS_IR_ROUTING_POLICY}"
$(inference_router_telemetry_block)
EOF
  # mktemp makes the file 0600, but IR runs as its image's fixed uid, which
  # rarely matches the host user, and a bind mount keeps host permissions. Same
  # fix as _rewrite_json_file's chmod 644 for OVMS's config.json.
  chmod 644 "$tmp"
  mv -f "$tmp" "$config_file"
}

# ensure_inference_router model_name -- starts/restarts IR, pointed at OVMS (or
# at HARNESS_LLM_ROUTER_ENDPOINT, in which case no OVMS or backend network is
# involved). Shares the GPU with OVMS via the docker-setup.sh device helpers.
ensure_inference_router() {
  local model_name="${1:-}" gpu_args group_add_args no_proxy_combined bind_host external_host="" telemetry_group=""
  local -a proxy_args=() network_args=() external_args=()
  # Lets the container's uid append to the group-writable telemetry file
  # (see metrics_router_prepare_file) without a world-writable mode.
  if declare -F metrics_router_file_group >/dev/null 2>&1; then
    telemetry_group="$(metrics_router_file_group)"
  fi
  ensure_inference_router_image
  if [[ -n "${HARNESS_LLM_ROUTER_ENDPOINT:-}" ]]; then
    external_host="${HARNESS_LLM_ROUTER_ENDPOINT#*://}"
    external_host="${external_host%%/*}"
    case "${external_host%%:*}" in
      localhost|127.*|"[::1]")
        warn "HARNESS_LLM_ROUTER_ENDPOINT points at ${external_host}, which from inside the
Inference Router container is the container itself, not this host. Use this host's
LAN address or host.docker.internal instead." ;;
    esac
    external_args=(--add-host=host.docker.internal:host-gateway)
    if [[ -n "${HARNESS_LLM_ROUTER_API_KEY:-}" ]]; then
      # A by-name -e only forwards exported variables; keeps the key out of argv.
      export HARNESS_LLM_ROUTER_API_KEY
      external_args+=(-e HARNESS_LLM_ROUTER_API_KEY)
    fi
  else
    ensure_backend_network
    network_args=(--network "$HARNESS_BACKEND_NETWORK")
  fi
  write_inference_router_config "$model_name" || error "Could not write
${HARNESS_IR_WORKSPACE_DIR}/config.yaml."
  if docker inspect "$HARNESS_IR_CONTAINER" >/dev/null 2>&1; then
    if [[ "$(docker inspect -f '{{.Config.Image}}' "$HARNESS_IR_CONTAINER" 2>/dev/null)" == agent-harness-install-ir:local \
      && "$HARNESS_IR_IMAGE" != agent-harness-install-ir:local ]]; then
      info "Replacing the locally built Inference Router (agent-harness-install-ir:local) with
${HARNESS_IR_IMAGE}; source builds are no longer supported."
    fi
    # Recreated, not restarted, to pick up changed GPU/proxy/network/port
    # settings; see ensure_openvino_model_server.
    docker rm -f "$HARNESS_IR_CONTAINER" >/dev/null 2>&1 || true
  fi
  gpu_args="$(intel_gpu_docker_device_args)"
  group_add_args=""
  [[ -n "$gpu_args" ]] && group_add_args="$(intel_gpu_docker_group_add_args)"
  docker_proxy_env_args_into proxy_args
  # docker_proxy_env_args_into forwards the host's NO_PROXY verbatim, without
  # HARNESS_OVMS_CONTAINER, so with a proxy set IR's call to OVMS by container
  # name would go through the proxy, which cannot resolve it. Appended after
  # that helper's -e flags so these win (the last -e per key applies). Skipped
  # when routing externally: no OVMS container, and the external endpoint
  # should follow the host's proxy settings.
  if [[ -z "${HARNESS_LLM_ROUTER_ENDPOINT:-}" ]]; then
    no_proxy_combined="${NO_PROXY:-}"
    no_proxy_combined="${no_proxy_combined:+${no_proxy_combined},}${no_proxy:-}"
    no_proxy_combined="${no_proxy_combined:+${no_proxy_combined},}${HARNESS_OVMS_CONTAINER}"
    proxy_args+=(-e "NO_PROXY=${no_proxy_combined}" -e "no_proxy=${no_proxy_combined}")
  fi
  info "Starting Inference Router on port ${HARNESS_IR_PORT}…"
  if ! bind_host="$(resolve_bind_host)" || [[ -z "$bind_host" ]]; then
    error "Could not resolve the address to publish the Inference Router on; refusing to publish on all interfaces."
  fi
  # shellcheck disable=SC2086
  docker run -d --name "$HARNESS_IR_CONTAINER" --restart unless-stopped \
    "${network_args[@]}" \
    -p "${bind_host}:${HARNESS_IR_PORT}:8000" $gpu_args $group_add_args \
    ${telemetry_group:+--group-add "$telemetry_group"} \
    -v "$(inference_router_workspace_dir):/app" \
    -e "GATEWAY_CONFIG=/app/config.yaml" \
    -e "IR_DEVICE=$([[ -n "$gpu_args" ]] && printf GPU || printf CPU)" \
    "${proxy_args[@]}" \
    "${external_args[@]}" \
    "$HARNESS_IR_IMAGE" \
    || error "Could not start the Inference Router -- a common cause is another
process already using port ${HARNESS_IR_PORT}."
  wait_for_inference_router_ready || true
  ok "Inference Router is running on port ${HARNESS_IR_PORT}"
}

# wait_for_inference_router_ready — polls IR's own /health endpoint (non-fatal).
wait_for_inference_router_ready() {
  local probe_host
  probe_host="$(resolve_probe_host)" || probe_host="127.0.0.1"
  wait_for_http_ok "http://${probe_host}:${HARNESS_IR_PORT}/health" \
    "Inference Router did not report healthy" starting
}

# inference_router_endpoint — the OpenAI-compatible URL agents are actually
# wired to (see harness_llm_endpoint in openvino.sh, which calls this).
inference_router_endpoint() {
  local host
  host="$(resolve_probe_host)" || return 1
  printf 'http://%s:%s/v1' "$host" "$HARNESS_IR_PORT"
}
