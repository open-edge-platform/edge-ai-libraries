#!/usr/bin/env bash
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# Intel-platform installer payload -- the install flow, invoked by the thin
# bootstrap at the repo root (../install.sh). Runs ../startup.sh first to
# install/verify Docker/Node.js/Python. Stages: host prep (GPU), inference
# routing, agent install, onboarding (no CDI needed; Intel render nodes pass
# through to containers via --device).
set -euo pipefail

# Repo root is one level up from this payload script.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." && pwd)"
# shellcheck source=lib/colors.sh
. "${SCRIPT_DIR}/scripts/lib/colors.sh"
# shellcheck source=lib/verify.sh
. "${SCRIPT_DIR}/scripts/lib/verify.sh"
# shellcheck source=lib/state.sh
. "${SCRIPT_DIR}/scripts/lib/state.sh"
# shellcheck source=lib/sudo.sh
. "${SCRIPT_DIR}/scripts/lib/sudo.sh"
# shellcheck source=lib/shim.sh
. "${SCRIPT_DIR}/scripts/lib/shim.sh"
# shellcheck source=lib/gpu-intel.sh
. "${SCRIPT_DIR}/scripts/lib/gpu-intel.sh"
# shellcheck source=lib/docker-setup.sh
. "${SCRIPT_DIR}/scripts/lib/docker-setup.sh"
# shellcheck source=lib/nodejs.sh
. "${SCRIPT_DIR}/scripts/lib/nodejs.sh"
# shellcheck source=lib/python-setup.sh
. "${SCRIPT_DIR}/scripts/lib/python-setup.sh"
# shellcheck source=lib/openvino.sh
. "${SCRIPT_DIR}/scripts/lib/openvino.sh"
# shellcheck source=lib/inference-router.sh
. "${SCRIPT_DIR}/scripts/lib/inference-router.sh"
# shellcheck source=lib/agents.sh
. "${SCRIPT_DIR}/scripts/lib/agents.sh"
# shellcheck source=lib/harness-mcp.sh
. "${SCRIPT_DIR}/scripts/lib/harness-mcp.sh"
# shellcheck source=lib/metrics.sh
. "${SCRIPT_DIR}/scripts/lib/metrics.sh"
# shellcheck source=lib/openshell.sh
. "${SCRIPT_DIR}/scripts/lib/openshell.sh"

TOTAL_STEPS=3
NON_INTERACTIVE="${NON_INTERACTIVE:-}"
SKIP_GPU_CHECK="${SKIP_GPU_CHECK:-}"

usage() {
  cat <<EOF

  ${C_BOLD}agent-harness-install${C_RESET}

  Usage:
    ./install.sh [options]                      Run the full install + onboarding (host mode requires --model)
    ./install.sh models <list|remove> [name]     List or delete exported OpenVINO models
    ./install.sh mcp register <name> <url> [agent]  Register an arbitrary MCP endpoint URL
    ./install.sh skill <install|list|remove> [path|name]  Manage Hermes skills
    ./install.sh observability <enable|disable|show> [options]  Manage telemetry for the harness and the Inference Router
    ./install.sh status                          Show agent-harness-install/OVMS/agent health
    ./install.sh onboard                         Re-run onboarding only
    ./install.sh inference --model <model>        Provision shared inference without installing an agent
    ./install.sh connect --runtime openshell --harness <agent>  Connect to a sandboxed agent

  ./install.sh automatically runs startup.sh first to install/verify Docker,
  Node.js/npm, and Python -- no separate setup step needed. Run
  ./startup.sh --help for finer-grained control (e.g. --skip-docker) if
  you want to run just that step on its own.

  Options:
    --non-interactive                Skip prompts (uses env vars / defaults)
    --skip-gpu-check                  Skip Intel GPU detection/driver checks
    --harness <openclaw|deepagents-code|hermes>  Agent harness to install (sets HARNESS_AGENT)
    --runtime <host|openshell>         Execution runtime (default: host; OpenShell supports OpenClaw/Deep Agents Code/Hermes)
    --bind-host <address>              Address Docker publishes the Router and OVMS ports on: IPv4 or bracketed IPv6
                                       (default: 127.0.0.1; 0.0.0.0 = all interfaces). Neither service authenticates
                                       requests; OpenShell mode requires 127.0.0.1 (sets HARNESS_BIND_HOST)
    --model <model-name>              Model to serve (OpenShell default: OpenVINO/Qwen3.5-9B-int8-ov; host mode requires selection), named as its hub
                                       names it (default hub: Hugging Face id such as org/name; OpenVINO/* repos are used
                                       as-is, anything else is converted to OpenVINO IR).
                                       Sets HARNESS_HF_MODEL.
    --model-hub <hub>                  Source hub (default: openvino = Hugging Face + conversion). Hubs: openvino,
                                       huggingface, ollama, remote-url, ultralytics, geti, pipeline-zoo-models, omz, hls.
                                       Only results with an OVMS graph.pbtxt are served to agents; the rest are
                                       downloaded and tracked (sets HARNESS_MODEL_HUB)
    --model-config <json>              Hub-specific settings as JSON, e.g. '{"url":"https://…/{name}.tar"}' for remote-url
                                       (sets HARNESS_MODEL_CONFIG_JSON)
    --model-revision <rev>             Branch, tag or commit
    --model-type <type>                Model type, e.g. llm (hls needs 3d-pose|rppg|ai-ecg)
    --model-precision <int4|int8|fp16|fp32>  Weight precision for conversion (default: int8; ignored for OpenVINO/* models)
    --model-device <CPU|GPU|NPU|HETERO:…>    Target device of the generated OVMS graph (default: GPU if an Intel GPU is present, else CPU)
    --help, -h                        Show this help message and exit

  Observability options (./install.sh observability ...):
    --backend <sqlite|jaeger>          enable only; where the harness (Hermes or OpenClaw) sends telemetry. sqlite = local store
                                       only (default); jaeger = managed loopback Jaeger container, or your own Jaeger at --endpoint
    --endpoint <url>                   enable only; OTLP/HTTP traces URL of an existing Jaeger, e.g. http://host:4318/v1/traces
    --content <off|preview|full>       enable only; how much prompt/response text is recorded (default: off; OpenClaw: preview needs sqlite)
    --clean                            disable only; also delete the collected data (Router ir_metrics.jsonl, harness local store).
                                       disable always removes the managed Jaeger and its traces
    show prints a CLI summary (Router requests/tokens/latency per model; harness local-store span summary) and the Jaeger UI
    URL when Jaeger is the backend; Jaeger gives the full trace view.
    Router telemetry is persisted as a JSONL file and readable via /v1/metrics. Harness telemetry in an OpenShell sandbox
    (--runtime openshell) supports OpenClaw and Hermes and --endpoint (a collector the sandbox can reach by hostname or IPv4;
    not loopback; https unless it is host.openshell.internal). Sandbox egress is limited to POST on the traces path.

  Environment:
    HARNESS_AGENT               openclaw | deepagents-code | hermes (default: openclaw)
    HARNESS_RUNTIME             host (default) | openshell
    HARNESS_OPENSHELL_GATEWAY   OpenShell gateway name (default: openshell); profile records it
    HERMES_INSTALL_URL            Custom Hermes installer URL (default: scripts/install.sh at a pinned hermes-agent commit, checksum built in)
    HERMES_INSTALL_SHA256         Expected SHA-256 of the Hermes installer (required with HERMES_INSTALL_URL unless HERMES_ALLOW_UNVERIFIED_INSTALL=1)
    HERMES_ALLOW_UNVERIFIED_INSTALL  Run a custom Hermes installer without a pinned checksum (not recommended)
    HERMES_PINNED_COMMIT, HERMES_PINNED_SHA256  Install another hermes-agent release: its full commit SHA and the SHA-256 of scripts/install.sh
                                  at that commit (set both together; default: the release this installer was validated with)
    DCODE_INSTALL_URL             Custom dcode installer URL (default: libs/code/scripts/install.sh at a pinned deepagents commit, checksum built in)
    DCODE_INSTALL_SHA256          Expected SHA-256 of the dcode installer (required with DCODE_INSTALL_URL unless HARNESS_ALLOW_UNVERIFIED_DCODE_INSTALL=1)
    HARNESS_ALLOW_UNVERIFIED_DCODE_INSTALL  Run a custom dcode installer without a pinned checksum (not recommended)
    DEEPAGENTS_CODE_VERSION       Exact dcode version to install (default: the pinned version)
    DEEPAGENTS_HOME               Path to dcode's profile dir (default: ~/.deepagents)
    HARNESS_LLM_ENDPOINT         OpenAI-compatible endpoint (default: local OpenVINO Model Server)
    HARNESS_LLM_ROUTER_ENDPOINT  Point the Inference Router at an existing external OpenAI-compatible endpoint instead of OVMS
                                  (inference still goes through the Router; --model names the model that endpoint serves)
    HARNESS_LLM_ROUTER_API_KEY   Bearer token the Router sends to HARNESS_LLM_ROUTER_ENDPOINT (optional; passed to the container by name, never written to disk)
    HARNESS_HF_MODEL                Same as --model: the model to serve, named as its hub names it
                                    (default hub: a Hugging Face id such as org/name)
    HARNESS_OVMS_REST_PORT, HARNESS_MODELS_DIR
    HARNESS_OVMS_IMAGE            OVMS serving image (default: openvino/model_server:2026.4.1-gpu)
    HARNESS_BACKEND_NETWORK      Docker network joining OVMS + the Inference Router so they can reach each other by name (default: agent-harness-install-backend)
    MIN_NODE_VERSION
    HARNESS_OVMS_EXTRA_ARGS       Extra OVMS server flags (e.g. --log_level DEBUG); not for per-model options such as --tool_parser
    HARNESS_MODEL_DOWNLOAD_SCRIPT_REF, HARNESS_MODEL_DOWNLOAD_SCRIPT_SHA256, HARNESS_MODEL_DOWNLOAD_IMAGE_TAG, HARNESS_MODEL_DOWNLOAD_OVMS_RELEASE_TAG
    HARNESS_ALLOW_UNVERIFIED_MODEL_DOWNLOAD_SCRIPT  Skip pinning get_model.sh's checksum (not recommended)
    HARNESS_MODEL_HUB             Same as --model-hub: openvino (default, HF+convert) | huggingface | ollama | remote-url |
                                  ultralytics | geti | pipeline-zoo-models | omz | hls. Only downloads that contain an
                                  OVMS graph.pbtxt are served, the rest are downloaded and tracked (see Known limitations)
    HARNESS_MODEL_TYPE             Same as --model-type (default: llm for the openvino/huggingface hubs, unset otherwise)
    HARNESS_MODEL_DOWNLOAD_REVISION, HARNESS_MODEL_PRECISION, HARNESS_MODEL_DEVICE, HARNESS_MODEL_CONFIG_JSON  Same as the matching --model-* options
    HARNESS_MODEL_PLUGINS          Model Download plugins to enable (default: the hub, plus huggingface for openvino)
    GETI_HOST, GETI_TOKEN, GETI_WORKSPACE_ID  Required by --model-hub geti
    HF_TOKEN                       Hugging Face token for gated models (forwarded to Model Download)
    HARNESS_IR_IMAGE               Inference Router image (default: intel/inference-router:2026.2.0)
    HARNESS_IR_CONTAINER, HARNESS_IR_PORT, HARNESS_IR_WORKSPACE_DIR
    HARNESS_IR_PROVIDER_TYPE       LiteLLM provider-type prefix for the Router's provider entry (default: hosted_vllm)
    HARNESS_IR_ROUTING_POLICY      Balanced (default, only supported value today) | Intelligent — see Known limitations (Intelligent needs a classifier model this installer does not yet provision)
    HERMES_CONFIG                  Path to Hermes's config.yaml (default: ~/.hermes/config.yaml)
    HARNESS_HERMES_OTEL_PLUGIN     Plugin reference for 'hermes plugins install' (default: hermes_otel, the Hermes plugin catalog entry)
    HARNESS_HERMES_OTEL_REF        Pin the plugin install to this full 40-character commit SHA ('--ref'; default: v1.33.3 for hermes_otel; empty = the catalog's own pin)
    HARNESS_OPENCLAW_OTEL_PLUGIN   npm spec of OpenClaw's OTel plugin (default: @openclaw/diagnostics-otel at the installed OpenClaw version)
    HARNESS_OTLP_RECEIVER_PORT, HARNESS_OTLP_RECEIVER_MAX_ROWS  Loopback OTLP receiver for 'observability enable --backend sqlite' with OpenClaw (default: 4319, 200000 rows)
    HARNESS_IR_TELEMETRY_MAX_BYTES  Rotate the Router's ir_metrics.jsonl to ir_metrics.jsonl.1 at install/enable above this size (default: 20971520; 0 = never)
    HARNESS_IR_TELEMETRY_FILE_MODE  664 (default; Router joins your primary group) | 666 (world-writable; for rootless Docker or a Router created without your group)
    HARNESS_JAEGER_IMAGE, HARNESS_JAEGER_CONTAINER, HARNESS_JAEGER_UI_PORT, HARNESS_JAEGER_OTLP_PORT  Managed Jaeger for 'observability enable --backend jaeger' (default: jaegertracing/all-in-one:1.76.0, 16686, 4318; loopback only)
    HARNESS_MCP_REGISTER_CMD       Script to register an MCP endpoint with a non-Hermes agent
    HARNESS_BIND_HOST             Same as --bind-host: address Docker publishes the Router and OVMS ports on (default: 127.0.0.1)
    HTTP_PROXY, HTTPS_PROXY, ALL_PROXY, NO_PROXY  (either case) Forwarded into
                                   OVMS/Inference Router containers, and into
                                   the Docker daemon's own config so it can
                                   pull images through the same proxy
    NON_INTERACTIVE=1, SKIP_GPU_CHECK=1

EOF
}

# warn_removed_settings — removed variables would otherwise be ignored silently.
warn_removed_settings() {
  local var
  for var in HARNESS_ADVERTISED_HOST HARNESS_LLM_PROVIDER DOCKER_INSTALL_SHA256 DOCKER_ALLOW_UNVERIFIED_INSTALL; do
    [[ -z "${!var:-}" ]] || warn "${var} is no longer supported and is ignored."
  done
  [[ -z "${HARNESS_ADVERTISED_HOST:-}" ]] || warn "Use --bind-host to publish the Router and OVMS ports on another address."
}

# These values are written into generated YAML/TOML, where a newline would corrupt or inject keys.
validate_no_control_chars() {
  local var
  for var in HARNESS_LLM_MODEL HARNESS_LLM_ROUTER_ENDPOINT; do
    [[ ! "${!var:-}" =~ [[:cntrl:]] ]] || error "${var} must not contain control characters or newlines."
  done
}

prepare_installer_prerequisites() {
  # Docker/Node.js/Python prerequisites live in startup.sh but are invoked here
  # so the user runs only ./install.sh. Fast to re-run: satisfied checks
  # short-circuit. Runs before any prompt: if it must grant docker-group access
  # it restarts this script under the new group (see
  # ensure_docker_group_active), which would repeat an earlier prompt.
  local startup_script="${SCRIPT_DIR}/startup.sh" startup_rc=0
  [[ -f "$startup_script" ]] || error "Could not find startup.sh at ${startup_script}."
  bash "$startup_script" || startup_rc=$?
  if [[ "$startup_rc" -eq 2 ]]; then
    # ensure_docker_group_active could not self-heal via sg/sudo; its warning
    # explains a new login shell is needed. Stop instead of running docker
    # commands that fail with permission-denied.
    exit 0
  elif [[ "$startup_rc" -ne 0 ]]; then
    error "Prerequisite setup failed (see output above).
Re-run ./install.sh once resolved, or run ./startup.sh directly for finer-
grained control (--skip-docker/--skip-nodejs/--skip-python)."
  fi
  # startup.sh ran as a subprocess, so any docker-group refresh it did does not
  # reach this process. Self-heal here too so later docker commands don't fail
  # with permission-denied.
  ensure_docker_group_active "$0" "${original_args[@]}"
}

prepare_installer_host() {
  prompt_for_model_if_missing

  info "Checking Intel GPU…"
  if [[ -n "$SKIP_GPU_CHECK" ]]; then
    info "Skipping GPU check (--skip-gpu-check)."
  elif ! detect_intel_gpu; then
    warn "No Intel display/GPU PCI device detected. Continuing in CPU-only mode."
  else
    ok "Intel GPU detected"
    describe_intel_gpu | sed 's/^/    /'
    intel_gpu_kernel_driver_loaded || warn "Neither the i915 nor xe kernel driver appears
loaded. GPU acceleration may be unavailable."
    intel_gpu_render_nodes_available || warn "No /dev/dri render nodes found; containers
will not get GPU passthrough."
    if intel_compute_runtime_installed; then
      ok "Intel compute runtime already installed"
    else
      warn "Intel compute runtime (Level Zero + OpenCL) not detected. This installer
assumes GPU drivers/compute-runtime are already provisioned on the host (e.g.
via Edge Pack: github.com/open-edge-platform/edge-pack) rather than
installing them itself -- GPU acceleration may be unavailable until that's
done."
    fi
  fi

  # startup.sh installs Node.js in a subprocess, so its PATH change is not
  # inherited here (the same gap ensure_docker_group_active closes for Docker).
  # Node is a hard dependency of the state/config JSON handling whatever the
  # agent; this is also the safety net for SKIP_NODEJS=1.
  ensure_node_on_path
  command_exists node \
    || error "Node.js is required (used internally for state/config JSON
handling, independent of which agent is selected) but not found -- was it
skipped via SKIP_NODEJS=1? Run ./startup.sh --skip-docker --skip-python to
install just Node.js, then re-run ./install.sh."
}

print_done() {
  printf '\n%s%s=== Installation complete ===%s\n\n' "$C_GREEN" "$C_BOLD" "$C_RESET"
}

# print_status — combined health view: host/GPU, OVMS, the Inference Router,
# and the installed agent. Read-only; touches nothing.
print_status() {
  local agent cli_bin

  printf '\n%sHost%s\n' "$C_BOLD" "$C_RESET"
  if command_exists docker && docker info >/dev/null 2>&1; then
    ok "Docker is running"
  else
    warn "Docker is not running or not installed"
  fi
  if detect_intel_gpu; then
    ok "Intel GPU detected"
  else
    info "No Intel GPU detected (CPU-only)"
  fi

  printf '\n%sInference backend%s\n' "$C_BOLD" "$C_RESET"
  if [[ -n "${HARNESS_LLM_ROUTER_ENDPOINT:-}" ]]; then
    ok "Upstream routed externally — ${HARNESS_LLM_ROUTER_ENDPOINT} (not managed by this installer)"
  fi
  if ! command_exists docker; then
    info "Docker not installed"
  else
    # OVMS and the Router are reported separately: OVMS's health uses its own
    # URL (ovms_endpoint), agents use the Router's (harness_llm_endpoint). One
    # line would conflate "OVMS is up" with "the agent's endpoint is reachable".
    # OVMS is skipped when routing externally.
    if [[ -n "${HARNESS_LLM_ROUTER_ENDPOINT:-}" ]]; then
      :
    elif docker inspect "$HARNESS_OVMS_CONTAINER" >/dev/null 2>&1; then
      if [[ "$(docker inspect -f '{{.State.Running}}' "$HARNESS_OVMS_CONTAINER" 2>/dev/null)" == "true" ]]; then
        # Assigned via `if ...; then`, not inlined into ok's arguments, so a
        # failure is detected: status is read-only and must degrade gracefully
        # instead of aborting or printing a blank endpoint.
        local ovms_url
        if ovms_url="$(ovms_endpoint)"; then
          ok "OpenVINO Model Server running — ${ovms_url}"
        else
          warn "OVMS container is running, but its endpoint could not be resolved (see error above)."
        fi
      else
        warn "OpenVINO Model Server container exists but is not running (${HARNESS_OVMS_CONTAINER})"
      fi
    else
      info "OpenVINO Model Server not installed"
    fi

    if docker inspect "$HARNESS_IR_CONTAINER" >/dev/null 2>&1; then
      if [[ "$(docker inspect -f '{{.State.Running}}' "$HARNESS_IR_CONTAINER" 2>/dev/null)" == "true" ]]; then
        # Assigned via `if ...; then`, not inlined into ok's arguments, so a
        # failure is detected: status is read-only and must degrade gracefully.
        local endpoint
        if endpoint="$(harness_llm_endpoint)"; then
          ok "Inference Router running — ${endpoint} (what the agent is wired to)"
        else
          warn "Inference Router container is running, but its endpoint could not be resolved (see error above)."
        fi
      else
        warn "Inference Router container exists but is not running (${HARNESS_IR_CONTAINER})"
      fi
    else
      info "Inference Router not installed"
    fi
  fi

  printf '\n%sAgent%s\n' "$C_BOLD" "$C_RESET"
  local display
  agent="$(resolve_installed_agent)"
  # agent_cli_bin returns 1 on an unknown name. Status is read-only, so a stale
  # installed-agent marker degrades to "not installed". The fallback must sit
  # outside the substitution (see agent_cli_bin).
  cli_bin="$(agent_cli_bin "$agent")" || cli_bin=""
  display="$(agent_display_name "$agent")"
  if [[ -n "$cli_bin" ]] && command_exists "$cli_bin"; then
    ok "${display} installed ($(command -v "$cli_bin"))"
  elif [[ -n "$cli_bin" && -x "${HARNESS_SHIM_DIR}/${cli_bin}" ]]; then
    # Shim exists but isn't on this shell's PATH yet (e.g. .bashrc updated
    # after this terminal started); command -v alone would say not installed.
    warn "${display} installed (${HARNESS_SHIM_DIR}/${cli_bin}) but not on this
shell's PATH yet — open a new terminal, or re-source your shell profile."
  else
    info "${display} not installed"
  fi
  printf "\n"
}

run_models_command() {
  local verb="${1:-}" name="${2:-}"
  [[ -n "$verb" ]] || { usage; error "models requires a verb (list/remove)."; }
  ensure_node_on_path
  command_exists node \
    || warn "Node.js was not found; results may be incomplete. Run ./startup.sh --skip-docker --skip-python to install it."
  case "$verb" in
    list) list_exported_models ;;
    remove) remove_exported_model "$name" ;;
    *) usage; error "Unknown models verb: $verb" ;;
  esac
}

# run_mcp_command -- registers an arbitrary MCP endpoint URL with an agent via
# harness_register_mcp_endpoint (see harness-mcp.sh).
run_mcp_command() {
  local verb="${1:-}" name="${2:-}" url="${3:-}" agent="${4:-${HARNESS_AGENT:-hermes}}"
  [[ -n "$verb" ]] || { usage; error "mcp requires a verb (register)."; }
  case "$verb" in
    register)
      [[ -n "$name" && -n "$url" ]] || error "Usage: ./install.sh mcp register <name> <url> [agent]"
      harness_register_mcp_endpoint "$agent" "$name" "$url"
      ;;
    *) usage; error "Unknown mcp verb: $verb" ;;
  esac
}

# run_skill_command -- Hermes-only (see hermes_skill_install in agents.sh).
run_skill_command() {
  local verb="${1:-}" arg="${2:-}"
  [[ -n "$verb" ]] || { usage; error "skill requires a verb (install/list/remove)."; }
  case "$verb" in
    install) hermes_skill_install "$arg" ;;
    list) hermes_skill_list ;;
    remove) hermes_skill_remove "$arg" ;;
    *) usage; error "Unknown skill verb: $verb" ;;
  esac
}

main() {
  local -a original_args=("$@")
  local -a positional=()
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --non-interactive) NON_INTERACTIVE=1 ;;
      --skip-gpu-check) SKIP_GPU_CHECK=1 ;;
      --harness)
        [[ -n "${2:-}" ]] || { usage; error "--harness requires a value (openclaw|deepagents-code|hermes)."; }
        HARNESS_AGENT="$2"; shift ;;
      --runtime)
        [[ -n "${2:-}" ]] || { usage; error "--runtime requires host or openshell."; }
        HARNESS_RUNTIME="$2"; shift ;;
      --bind-host)
        [[ -n "${2:-}" && "$2" != -* ]] || { usage; error "--bind-host requires an address (e.g. 127.0.0.1 or 0.0.0.0)."; }
        HARNESS_BIND_HOST="$2"; shift ;;
      --model)
        [[ -n "${2:-}" ]] || { usage; error "--model requires a value (the model name as its hub names it, e.g. a Hugging Face id)."; }
        HARNESS_HF_MODEL="$2"
        HARNESS_LLM_MODEL=""
        shift ;;
      --model-hub)
        [[ -n "${2:-}" ]] || { usage; error "--model-hub requires a value (e.g. openvino, huggingface, ollama)."; }
        HARNESS_MODEL_HUB="$2"; shift ;;
      --model-config)
        [[ -n "${2:-}" ]] || { usage; error "--model-config requires a value (a JSON object)."; }
        HARNESS_MODEL_CONFIG_JSON="$2"; HARNESS_MODEL_OPTS_GIVEN+=" config"; shift ;;
      --model-revision)
        [[ -n "${2:-}" ]] || { usage; error "--model-revision requires a value (branch, tag or commit)."; }
        HARNESS_MODEL_DOWNLOAD_REVISION="$2"; HARNESS_MODEL_OPTS_GIVEN+=" revision"; shift ;;
      --model-type)
        [[ -n "${2:-}" ]] || { usage; error "--model-type requires a value (e.g. llm)."; }
        HARNESS_MODEL_TYPE="$2"; HARNESS_MODEL_OPTS_GIVEN+=" type"; shift ;;
      --model-precision)
        [[ -n "${2:-}" ]] || { usage; error "--model-precision requires a value (int4, int8, fp16 or fp32)."; }
        HARNESS_MODEL_PRECISION="$2"; HARNESS_MODEL_OPTS_GIVEN+=" precision"; shift ;;
      --model-device)
        [[ -n "${2:-}" ]] || { usage; error "--model-device requires a value (CPU, GPU, NPU or HETERO:…)."; }
        HARNESS_MODEL_DEVICE="$2"; HARNESS_MODEL_OPTS_GIVEN+=" device"; shift ;;
      --help | -h) usage; exit 0 ;;
      --) ;;
      *) positional+=("$1") ;;
    esac
    shift
  done
  # An unrecognised flag must fail before the deployment lock or any side effect; these commands take no arguments.
  case "${positional[0]:-}" in
    -*) usage; error "Unknown option: ${positional[0]}" ;;
    "" | inference | onboard | status | connect)
      if ((${#positional[@]} > 1)); then
        usage
        [[ "${positional[1]}" != -* ]] || error "Unknown option: ${positional[1]}"
        error "Unexpected argument: ${positional[1]}"
      fi ;;
  esac
  # docker -p takes the literal address, so a typo would otherwise surface as an obscure "docker run" failure.
  is_valid_bind_host "$(resolve_bind_host)" \
    || error "Invalid bind host '$(resolve_bind_host)': use an IPv4 address (127.0.0.1, 0.0.0.0) or a bracketed IPv6 address ([::1])."
  warn_removed_settings
  validate_no_control_chars
  export NON_INTERACTIVE
  validate_runtime
  export HARNESS_AGENT HARNESS_HF_MODEL HARNESS_MODEL_HUB HARNESS_MODEL_CONFIG_JSON HARNESS_MODEL_TYPE
  export HARNESS_MODEL_PRECISION HARNESS_MODEL_DEVICE HARNESS_MODEL_DOWNLOAD_REVISION
  apply_model_source_defaults

  # A half or malformed Hermes pin override must fail here, before prerequisite
  # setup or ensure_inference_backend can touch an existing deployment.
  case "${positional[0]:-}" in
    "" | inference | onboard) validate_hermes_pin ;;
  esac
  case "${positional[0]:-}" in
    "" | inference) validate_inference_router_options ;;
  esac

  # Group refresh may exec this script again. Do it before opening the
  # deployment lock, so the new process cannot inherit and reacquire that lock.
  case "${positional[0]:-}" in
    "" | inference) prepare_installer_prerequisites ;;
  esac
  case "${positional[0]:-}" in
    # Interactive connections must not hold a deployment-wide lock for a chat.
    status | connect) run_installer_command "${positional[@]}" ;;
    # Read-only: like status, it must work while a long install holds the lock.
    observability) if [[ "${positional[1]:-}" == show ]]; then
        run_installer_command "${positional[@]}"
      else
        with_deployment_lock run_installer_command "${positional[@]}"
      fi ;;
    *) with_deployment_lock run_installer_command "${positional[@]}" ;;
  esac
}

run_installer_command() {
  local -a positional=("$@")
  # Handled before the OpenShell branch: the Router is shared host infrastructure
  # and the harness check reports why a sandbox cannot be instrumented.
  if [[ "${positional[0]:-}" == "observability" ]]; then
    run_metrics_command "${positional[@]:1}"
    exit 0
  fi
  if [[ "${HARNESS_RUNTIME:-host}" == "openshell" ]]; then
    case "${positional[0]:-}" in
      status) status_openshell_agent; exit 0 ;;
      onboard) onboard_openshell_agent; exit 0 ;;
      connect) connect_openshell_agent; exit 0 ;;
      mcp | skill) error "Sandbox MCP/skill management is not yet supported by this command; configure it inside the sandbox." ;;
    esac
  elif [[ "${positional[0]:-}" == connect ]]; then
    error "connect requires --runtime openshell and --harness openclaw, deepagents-code or hermes."
  fi

  if [[ "${positional[0]:-}" == "models" ]]; then
    run_models_command "${positional[@]:1}"
    exit 0
  fi
  if [[ "${positional[0]:-}" == "mcp" ]]; then
    run_mcp_command "${positional[@]:1}"
    exit 0
  fi
  if [[ "${positional[0]:-}" == "skill" ]]; then
    run_skill_command "${positional[@]:1}"
    exit 0
  fi
  if [[ "${positional[0]:-}" == "status" ]]; then
    print_status
    exit 0
  fi
  if [[ "${positional[0]:-}" == "onboard" ]]; then
    ensure_node_on_path
    run_agent_onboard
    exit 0
  fi
  if [[ -n "${positional[0]:-}" && "${positional[0]}" != inference ]]; then
    usage
    error "Unknown command: ${positional[0]}"
  fi

  if [[ "${positional[0]:-}" != inference ]]; then
    select_runtime
  fi
  if [[ "${HARNESS_RUNTIME:-host}" == openshell ]]; then
    openshell_apply_model_defaults
    apply_model_source_defaults
  fi
  require_model_selection
  if [[ "${HARNESS_RUNTIME:-host}" == openshell ]]; then
    openshell_assert_loopback_inference
  fi

  printf '\n%s%sagent-harness-install%s\n\n' "$C_GREEN" "$C_BOLD" "$C_RESET"

  if [[ "${HARNESS_RUNTIME:-host}" == openshell ]]; then
    prepare_installer_host
    openshell_ensure_shared_inference
    if [[ "${positional[0]:-}" == inference ]]; then
      ok "Shared inference provisioned; installed sandboxes synchronized; no new agent was installed."
      exit 0
    fi
    install_openshell_agent
    onboard_openshell_agent
    print_done
    exit 0
  fi

  prepare_installer_host

  step 1 "$TOTAL_STEPS" "Inference routing"
  ensure_inference_backend
  # A plain assignment, not `export VAR="$(...)"`: set -e does not see a failing
  # substitution inside a builtin's arguments, so a failure here would leave
  # HARNESS_LLM_ENDPOINT empty and the agent onboarded against it.
  HARNESS_LLM_ENDPOINT="${HARNESS_LLM_ENDPOINT:-$(harness_llm_endpoint)}"
  export HARNESS_LLM_ENDPOINT
  ok "LLM endpoint: ${HARNESS_LLM_ENDPOINT}"
  announce_served_model_name
  if [[ "${positional[0]:-}" == inference ]]; then
    ok "Shared inference provisioned; no agent was installed."
    exit 0
  fi

  step 2 "$TOTAL_STEPS" "Agent install"
  # Only openclaw needs npm (dcode installs via uv, Hermes via its own shell
  # installer). startup.sh already installed Node.js unless SKIP_NODEJS=1; this
  # is a stricter check (version + writable npm global prefix).
  if [[ "$(canonical_agent_name "${HARNESS_AGENT:-openclaw}")" == "openclaw" ]] \
    && { ! node_meets_requirements || ! npm_global_prefix_writable; }; then
    error "Node.js >=${MIN_NODE_VERSION} (with a writable npm global prefix) is
required to install openclaw -- was it skipped via SKIP_NODEJS=1? Run
./startup.sh --skip-docker --skip-python to install just Node.js, then
re-run ./install.sh."
  fi
  install_selected_agent

  step 3 "$TOTAL_STEPS" "Onboarding"
  run_agent_onboard

  print_done
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
