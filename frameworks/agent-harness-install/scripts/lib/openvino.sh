# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# shellcheck shell=bash
# OpenVINO Model Server (OVMS) — serves an OpenAI-compatible chat-completions
# endpoint on Intel Core Ultra iGPU and Arc (CRI) GPUs.

# Serving image: tracks a recent OVMS release. Models are fetched and converted
# by the Model Download microservice (export_model_via_model_download below),
# not by this image; it only serves them and writes graph.pbtxt for
# pre-converted OpenVINO/* repos that ship without one.
HARNESS_OVMS_IMAGE="${HARNESS_OVMS_IMAGE:-openvino/model_server:2026.4.1-gpu}"
HARNESS_OVMS_REST_PORT="${HARNESS_OVMS_REST_PORT:-8000}"
HARNESS_MODELS_DIR="${HARNESS_MODELS_DIR:-$HOME/.agent-harness-install/models}"
HARNESS_OVMS_CONTAINER="${HARNESS_OVMS_CONTAINER:-agent-harness-install-ovms}"
# Shared user-defined network joining OVMS and the Inference Router (IR), so IR
# reaches OVMS by container name and internal port (8000); the default bridge
# has no DNS-by-name and the host-published port is loopback-only. See
# ensure_backend_network.
HARNESS_BACKEND_NETWORK="${HARNESS_BACKEND_NETWORK:-agent-harness-install-backend}"
# Extra OVMS *server* flags (e.g. "--log_level DEBUG"). Per-model options such
# as --tool_parser do not belong here: OVMS rejects them with --config_path and
# the container crash-loops.
HARNESS_OVMS_EXTRA_ARGS="${HARNESS_OVMS_EXTRA_ARGS:-}"

# HARNESS_LLM_ROUTER_ENDPOINT points IR at an existing OpenAI-compatible server
# (LiteLLM, a corporate gateway, a cloud endpoint) instead of this installer's
# OVMS container. Agents still talk to IR; only IR's upstream changes. The
# installer then never starts, stops or health-checks OVMS.
# HARNESS_LLM_ROUTER_API_KEY, if set, is sent as a bearer token. The model name
# forwarded upstream comes from --model/HARNESS_HF_MODEL (or HARNESS_LLM_MODEL).
HARNESS_LLM_ROUTER_ENDPOINT="${HARNESS_LLM_ROUTER_ENDPOINT:-}"

# Ensures a valid (possibly empty) config.json exists. It must never overwrite
# an existing file or it would erase prior models.
ensure_ovms_config() {
  mkdir -p "$HARNESS_MODELS_DIR"
  local config_file="${HARNESS_MODELS_DIR}/config.json"
  [[ -f "$config_file" ]] || printf '{"model_config_list": [], "mediapipe_config_list": []}' >"$config_file"
}

# OVMS runs as the image's fixed uid (5000), not the host user, so a restrictive
# host umask (e.g. 077) leaves the model files unreadable to it.
ensure_ovms_models_readable() {
  [[ -d "$HARNESS_MODELS_DIR" ]] || return 0
  local resolved home_resolved
  resolved="$(realpath -m -- "$HARNESS_MODELS_DIR" 2>/dev/null || true)"
  home_resolved="$(realpath -m -- "$HOME" 2>/dev/null || true)"
  if [[ -z "$resolved" || -z "$home_resolved" || "$resolved" == "/" \
        || "$resolved" == "$home_resolved" || "$home_resolved" == "$resolved"/* ]]; then
    warn "Not changing permissions under HARNESS_MODELS_DIR='${HARNESS_MODELS_DIR}': it is, or contains, your home directory (or could not be resolved). Use a dedicated models directory."
    return 0
  fi
  # Trailing slash so chmod -R also descends when the directory is a symlink.
  chmod -R o+rX -- "${HARNESS_MODELS_DIR%/}/" 2>/dev/null \
    || warn "Could not make every file under ${HARNESS_MODELS_DIR} readable by OVMS (some may belong to another user); if the model fails to load, run: sudo chmod -R o+rX '${HARNESS_MODELS_DIR}/'"
}

# httpx (used by the export tooling) only understands http/https/socks5/socks5h
# proxies; a bare "socks://" fails deep inside it with a raw traceback. Checked
# before any install/export work so a bad proxy fails fast.
assert_proxy_scheme_supported() {
  local var_name value scheme
  for var_name in ALL_PROXY all_proxy HTTPS_PROXY https_proxy HTTP_PROXY http_proxy; do
    value="${!var_name:-}"
    [[ -n "$value" ]] || continue
    scheme="${value%%://*}"
    case "$scheme" in
      http | https | socks5 | socks5h) ;;
      socks)
        error "\$${var_name} uses proxy scheme 'socks://', which the Python
export tooling's HTTP client (httpx) does not support — it only understands
http/https/socks5/socks5h. Change ${var_name} to socks5h://${value#*://}
(or socks5://) and retry."
        ;;
      *)
        warn "\$${var_name} uses proxy scheme '${scheme}://', which the model
export step's HTTP client may not support (only http/https/socks5/socks5h are)."
        ;;
    esac
  done
}

# Some exported chat models (e.g. OpenVINO/Qwen3.5-9B-int4-ov) list only
# <|endoftext|> as eos_token_id although the tokenizer's eos_token is
# <|im_end|>; OVMS then never stops generating. Stdlib-only python, run by
# ensure_chat_end_token_stops with the model directory as argv[1].
_OVMS_EOS_FIX_PY='
import json, os, sys
d = sys.argv[1]
def load(name):
    path = os.path.join(d, name)
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)
tok_cfg, tok, gen = load("tokenizer_config.json"), load("tokenizer.json"), load("generation_config.json")
if not (tok_cfg and tok and isinstance(gen, dict)):
    sys.exit(0)
eos = tok_cfg.get("eos_token")
if isinstance(eos, dict):
    eos = eos.get("content")
ids = [t["id"] for t in tok.get("added_tokens", []) if t.get("content") == eos] if isinstance(eos, str) else []
if not ids:
    sys.exit(0)
cur = gen.get("eos_token_id")
cur = [] if cur is None else cur if isinstance(cur, list) else [cur]
if ids[0] in cur:
    sys.exit(0)
gen["eos_token_id"] = [ids[0]] + cur
tmp = os.path.join(d, "generation_config.json.tmp")
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(gen, f, indent=2)
    f.write("\n")
os.replace(tmp, os.path.join(d, "generation_config.json"))
print("added %s (id %d) to eos_token_id in generation_config.json" % (eos, ids[0]))
'

# ensure_chat_end_token_stops model_dir -- adds the tokenizer's eos_token id
# to generation_config.json's eos_token_id when missing. Idempotent; never
# fatal, since a model that already stops correctly needs nothing.
ensure_chat_end_token_stops() {
  local dir="$1" out
  [[ -f "${dir}/generation_config.json" && -f "${dir}/tokenizer_config.json" && -f "${dir}/tokenizer.json" ]] \
    || return 0
  command_exists python3 || return 0
  out="$(python3 -c "$_OVMS_EOS_FIX_PY" "$dir" 2>&1)" \
    || { warn "Could not check the stop tokens of ${dir}: ${out}"; return 0; }
  [[ -z "$out" ]] || info "$out"
  return 0
}

# export_model_via_model_download hf_model_id [model_name] -- runs edge-ai-
# libraries' "Model Download" microservice (get_model.sh) as a one-shot
# container, then registers the resulting graph.pbtxt with OVMS as a
# model_config_list entry (OVMS finds the graph.pbtxt inside base_path).
# get_model.sh is pinned to commit 45fa231a with its SHA-256, so the default
# verifies out of the box; a custom ref needs its own
# HARNESS_MODEL_DOWNLOAD_SCRIPT_SHA256 (or the explicit unverified opt-out).
_MODEL_DOWNLOAD_PINNED_REF="45fa231a51b63423b3698282aa83ccb1e5b4685a"
_MODEL_DOWNLOAD_PINNED_SHA256="7267ef551f1a4baba560982be7f1b5df33a557dc1849147a978cc00636db46dc"
HARNESS_MODEL_DOWNLOAD_SCRIPT_REF="${HARNESS_MODEL_DOWNLOAD_SCRIPT_REF:-$_MODEL_DOWNLOAD_PINNED_REF}"
HARNESS_MODEL_DOWNLOAD_IMAGE_TAG="${HARNESS_MODEL_DOWNLOAD_IMAGE_TAG:-}"
# get_model.sh converts with its own OVMS release (default v2025.4.1), which can
# differ from the serving image; set this to pass --ovms-release-tag.
HARNESS_MODEL_DOWNLOAD_OVMS_RELEASE_TAG="${HARNESS_MODEL_DOWNLOAD_OVMS_RELEASE_TAG:-}"
# --model-hub accepts every hub Model Download supports. "openvino" (default)
# means pull from Hugging Face and convert to OpenVINO IR, except OpenVINO/*
# repos, which are already IR and are fetched as-is. A model is registered with
# OVMS (and wired to IR) only if it contains a graph.pbtxt; anything else is
# downloaded and tracked for `models list/remove`, with a note that agents
# will not use it.
HARNESS_MODEL_HUB="${HARNESS_MODEL_HUB:-openvino}"
HARNESS_MODEL_TYPE="${HARNESS_MODEL_TYPE:-}"
HARNESS_MODEL_DOWNLOAD_REVISION="${HARNESS_MODEL_DOWNLOAD_REVISION:-}"
HARNESS_MODEL_PRECISION="${HARNESS_MODEL_PRECISION:-int8}"
# Empty means GPU when the Intel render nodes exist, otherwise CPU (model_target_device).
HARNESS_MODEL_DEVICE="${HARNESS_MODEL_DEVICE:-}"
HARNESS_MODEL_CONFIG_JSON="${HARNESS_MODEL_CONFIG_JSON:-}"
HARNESS_MODEL_PLUGINS="${HARNESS_MODEL_PLUGINS:-}"
# Space-separated list of model options given on the command line
# (type, device, revision, config, precision), so options that do not apply
# to a model can be reported instead of silently dropped.
HARNESS_MODEL_OPTS_GIVEN="${HARNESS_MODEL_OPTS_GIVEN:-}"

# model_target_device -- the device the generated OVMS graph targets.
model_target_device() {
  if [[ -n "$HARNESS_MODEL_DEVICE" ]]; then
    printf '%s' "$HARNESS_MODEL_DEVICE"
  elif [[ -n "$(intel_gpu_docker_device_args)" ]]; then
    printf 'GPU'
  else
    printf 'CPU'
  fi
}

_MODEL_HUBS="openvino huggingface ollama remote-url ultralytics geti pipeline-zoo-models omz hls"

# model_hub_is_known HUB -- true for a hub Model Download supports.
model_hub_is_known() {
  [[ " $_MODEL_HUBS " == *" $1 "* ]]
}

# model_hub_unserved_reason HUB -- the one place that says whether OVMS can
# serve what a hub produces. Prints nothing (and returns 0) for hubs that may
# produce a servable graph.pbtxt (checked after the download); otherwise
# prints why not and returns 1. Flip a hub here when OVMS gains support
# (e.g. Ollama).
model_hub_unserved_reason() {
  case "$1" in
    openvino | huggingface | remote-url) return 0 ;;
    ollama)
      printf 'Ollama-format models are not loadable by OVMS (yet)'
      return 1 ;;
    ultralytics | geti | pipeline-zoo-models | omz | hls)
      printf 'it is a vision/other-runtime model, not something an agent can use'
      return 1 ;;
    *)
      printf 'unknown hub'
      return 1 ;;
  esac
}

# model_dir_name MODEL_ID -- the on-disk/registry name for a model id: the
# last path component with anything outside [A-Za-z0-9._-] replaced by '-'.
model_dir_name() {
  local id="${1##*/}"
  printf '%s' "${id//[^A-Za-z0-9._-]/-}"
}

# validate_model_for_hub HUB MODEL_ID -- per-hub shape check of --model, run
# before anything touches disk (the exporter builds rm -rf cleanup paths from
# it). Prints the reason on failure.
validate_model_for_hub() {
  local hub="$1" id="$2"
  case "$hub" in
    openvino | huggingface)
      validate_hf_model_id "$id" \
        || { printf "expected a Hugging Face id like 'org/name' (letters, digits, '.', '_', '-'; no empty parts, '..' or trailing '/')"; return 1; } ;;
    ollama)
      # name[:tag], optionally namespaced (e.g. hf.co/user/Repo-GGUF:Q4_K_M)
      local ollama_re='^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*){0,2}(:[A-Za-z0-9._-]+)?$'
      [[ "$id" =~ $ollama_re && "$id" != *".."* ]] \
        || { printf "expected an Ollama name like 'name' or 'name:tag'"; return 1; } ;;
    remote-url)
      [[ "$id" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ && "$id" != *".."* ]] \
        || { printf "expected a plain model name (letters, digits, '.', '_', '-'), substituted for {name} in the URL"; return 1; }
      [[ "$HARNESS_MODEL_CONFIG_JSON" == *'"url"'* ]] \
        || { printf "remote-url needs the archive URL: --model-config '{\"url\":\"https://…/{name}.tar\"}'"; return 1; } ;;
    ultralytics | pipeline-zoo-models | omz)
      [[ "$id" =~ ^[A-Za-z0-9][A-Za-z0-9._,-]*$ && "$id" != *".."* ]] \
        || { printf "expected a model name (or a comma-separated list) of letters, digits, '.', '_', '-'"; return 1; } ;;
    geti)
      local geti_re='^[A-Za-z0-9][A-Za-z0-9 ._-]*$'
      [[ "$id" =~ $geti_re && "$id" != *".."* ]] \
        || { printf "expected a Geti project name"; return 1; }
      [[ -n "${GETI_HOST:-}" && -n "${GETI_TOKEN:-}" && -n "${GETI_WORKSPACE_ID:-}" ]] \
        || { printf "geti needs GETI_HOST, GETI_TOKEN and GETI_WORKSPACE_ID in the environment"; return 1; } ;;
    hls)
      [[ "$id" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ && "$id" != *".."* ]] \
        || { printf "expected a plain label (letters, digits, '.', '_', '-')"; return 1; }
      case "$HARNESS_MODEL_TYPE" in
        3d-pose | rppg | ai-ecg) ;;
        *) printf "hls needs --model-type 3d-pose, rppg or ai-ecg"; return 1 ;;
      esac ;;
    *)
      printf "unknown hub '%s' (supported: %s)" "$hub" "$_MODEL_HUBS"
      return 1 ;;
  esac
}

# apply_model_source_defaults -- called once after option parsing. Validates
# --model-hub, --model-precision and --model before anything is installed.
apply_model_source_defaults() {
  local hub="$HARNESS_MODEL_HUB"
  model_hub_is_known "$hub" \
    || error "Unknown model hub '${hub}'. Supported hubs: ${_MODEL_HUBS}."
  case "$HARNESS_MODEL_PRECISION" in
    int4 | int8 | fp16 | fp32) ;;
    *) error "Invalid model precision '${HARNESS_MODEL_PRECISION}' (expected int4, int8, fp16 or fp32)." ;;
  esac
  [[ -n "${HARNESS_HF_MODEL:-}" ]] || return 0

  # Fail fast, before startup.sh installs anything. With an external router
  # the name is the external endpoint's own model name, so it is not checked.
  if [[ -z "${HARNESS_LLM_ROUTER_ENDPOINT:-}" ]]; then
    local invalid_reason
    invalid_reason="$(validate_model_for_hub "$hub" "$HARNESS_HF_MODEL")" \
      || error "Invalid --model '${HARNESS_HF_MODEL}' for hub '${hub}': ${invalid_reason}."
  fi
}

# There is deliberately no default model. model_selection_satisfied reports
# whether one is chosen: --model/HARNESS_HF_MODEL, HARNESS_LLM_MODEL (external
# router), or a model already registered in config.json (local OVMS re-run).
# The last is a plain grep because this runs before Node.js is guaranteed.
model_selection_satisfied() {
  [[ -z "${HARNESS_HF_MODEL:-}" ]] || return 0
  if [[ -n "${HARNESS_LLM_ROUTER_ENDPOINT:-}" ]]; then
    [[ -n "${HARNESS_LLM_MODEL:-}" ]]
    return
  fi
  grep -q '"base_path"' "${HARNESS_MODELS_DIR}/config.json" 2>/dev/null
}

can_prompt_for_model() {
  [[ "${NON_INTERACTIVE:-}" != "1" ]] || return 1
  tty_available
}

# require_model_selection -- fail-fast check run before startup.sh installs
# anything: errors out when no model is selected and the user can't be asked.
require_model_selection() {
  model_selection_satisfied && return 0
  can_prompt_for_model && return 0
  error "No model selected. Re-run with --model <model-name> (default hub: a Hugging Face
id such as org/name; add --model-hub <hub> for another source). With
HARNESS_LLM_ROUTER_ENDPOINT set, --model (or HARNESS_LLM_MODEL) names the model that
endpoint serves."
}

# prompt_for_model_if_missing -- asks for the model on a TTY, then validates it
# like a --model given up front. Called after startup.sh (which may re-exec the
# installer under a new group and would otherwise ask twice).
prompt_for_model_if_missing() {
  model_selection_satisfied && return 0
  local reply=""
  prompt_tty "  Model to serve (e.g. a Hugging Face id such as org/name): " reply || true
  [[ -n "$reply" ]] || error "No model selected. Re-run with --model <model-name>."
  HARNESS_HF_MODEL="$reply"
  export HARNESS_HF_MODEL
  apply_model_source_defaults
}

# model_download_docker_config -- get_model.sh runs its container with a fixed
# `docker run` that forwards no proxy settings, so behind a proxy the service's
# start-up (uv/pip) times out. The Docker client injects the "proxies" section
# of its config.json into every container, so this builds a private copy of the
# user's client config with the proxy added (used via DOCKER_CONFIG) instead of
# touching ~/.docker. Prints the directory, or nothing when no proxy is set.
# The copy is owner-only (it may hold proxy credentials); contexts and CLI
# plugins are linked in so a non-default context keeps working.
model_download_docker_config() {
  local http="${HTTP_PROXY:-${http_proxy:-}}" https="${HTTPS_PROXY:-${https_proxy:-}}" no="${NO_PROXY:-${no_proxy:-}}"
  [[ -n "${http}${https}" ]] || return 0
  local src_dir="${DOCKER_CONFIG:-$HOME/.docker}" dir entry
  dir="$(ensure_state_dir)/model-download/docker-config"
  (umask 077 && mkdir -p "$dir")
  node -e '
    const fs = require("node:fs");
    const [src, dst, http, https, no] = process.argv.slice(1);
    let cfg = {};
    try { cfg = JSON.parse(fs.readFileSync(src, "utf8")); } catch {}
    const prev = (cfg.proxies && cfg.proxies.default) || {};
    cfg.proxies = { ...(cfg.proxies || {}), default: {
      ...prev,
      ...(http ? { httpProxy: http } : {}),
      ...(https ? { httpsProxy: https } : {}),
      ...(no ? { noProxy: no } : {}),
    } };
    fs.writeFileSync(dst, JSON.stringify(cfg, null, 2), { mode: 0o600 });
  ' "${src_dir}/config.json" "${dir}/config.json" "$http" "$https" "$no" || return 1
  chmod 600 "${dir}/config.json"
  for entry in contexts cli-plugins; do
    [[ -e "${src_dir}/${entry}" && ! -e "${dir}/${entry}" ]] && ln -s "${src_dir}/${entry}" "${dir}/${entry}"
  done
  printf '%s' "$dir"
}

# _preconverted_llm_dir DIR -- prints the directory under DIR holding complete
# OpenVINO LLM weights (model .xml with its .bin); fails when there are none.
_preconverted_llm_dir() {
  local xml
  while IFS= read -r xml; do
    if [[ -s "${xml%.xml}.bin" ]]; then
      dirname "$xml"
      return 0
    fi
  done < <(find "$1" -maxdepth 4 \( -name openvino_model.xml -o -name openvino_language_model.xml \) -print 2>/dev/null | sort)
  return 1
}

# _write_model_source_marker MODEL_DIR KEY DEVICE -- records what a model
# directory was downloaded for, so a rerun can tell a different model or
# setting from a cache hit. Lives beside graph.pbtxt, so removal takes it along.
_write_model_source_marker() {
  printf '%s\n%s\n' "$2" "$3" >"${1}/.harness-source" \
    || warn "Could not record the model source in ${1}; reruns will not detect a changed model."
}

export_model_via_model_download() {
  local hf_model_id="$1" model_name="${2:-$(model_dir_name "$1")}" script_url script out result_line
  local hub="$HARNESS_MODEL_HUB" plugins="$HARNESS_MODEL_PLUGINS" cached_dir preconverted=0
  local source_key device="" cached=0 marker saved_key saved_device refresh_marker=0
  case "$hf_model_id" in
    [Oo][Pp][Ee][Nn][Vv][Ii][Nn][Oo]/*) preconverted=1 ;;
  esac
  # OpenVINO/* repos are already converted and quantized: fetch them as-is
  # instead of sending them through the openvino hub's conversion path.
  if [[ "$hub" == openvino && "$preconverted" == 1 ]]; then
    hub=huggingface
    [[ " $HARNESS_MODEL_OPTS_GIVEN " != *" precision "* ]] \
      || warn "--model-precision is ignored for ${hf_model_id}: it is already quantized."
  fi
  # Already downloaded: skip the download and just (re-)register it. A
  # pre-converted repo whose graph step failed earlier has weights but no
  # graph.pbtxt; _finish_model_download regenerates it.
  cached_dir="${HARNESS_MODELS_DIR}/${model_name}"
  source_key="${hub}|${hf_model_id}|${HARNESS_MODEL_DOWNLOAD_REVISION}|"
  [[ "$hub" != openvino ]] || source_key+="$HARNESS_MODEL_PRECISION"
  if [[ "$hub" == openvino ]] ||
     [[ "$preconverted" == 1 && "${HARNESS_MODEL_TYPE:-llm}" == llm ]]; then
    device="$(model_target_device)"
  fi
  if [[ -n "$(find "$cached_dir" -maxdepth 4 -name graph.pbtxt -print -quit 2>/dev/null || true)" ]]; then
    cached=1
  elif [[ "$hub" == huggingface && "$preconverted" == 1 && "${HARNESS_MODEL_TYPE:-llm}" == llm ]] &&
       _preconverted_llm_dir "$cached_dir" >/dev/null; then
    cached=1
  fi
  if [[ "$cached" == 1 ]]; then
    marker="$(find "$cached_dir" -maxdepth 4 -name .harness-source -print -quit 2>/dev/null || true)"
    if [[ -n "$marker" ]]; then
      saved_key="" saved_device=""
      { IFS= read -r saved_key; IFS= read -r saved_device; } <"$marker" || true
      [[ "$saved_key" == "$source_key" ]] \
        || error "'${model_name}' already holds a different download (${saved_key//|/ }), not the requested ${hf_model_id}.
Run ./install.sh models remove ${model_name} first."
      if [[ "$saved_device" != "$device" ]]; then
        if [[ "$hub" == huggingface ]] && _preconverted_llm_dir "$(dirname "$marker")" >/dev/null; then
          info "Regenerating the OVMS graph of '${model_name}' for ${device} (was ${saved_device})."
          rm -f -- "$(dirname "$marker")/graph.pbtxt"
          refresh_marker=1
        else
          warn "'${model_name}' was converted for ${saved_device}; ignoring ${device}. Remove it first to convert again."
        fi
      fi
    fi
    info "Model '${model_name}' is already downloaded."
    ensure_ovms_config
    _finish_model_download "$hub" "$hf_model_id" "$model_name" "$cached_dir"
    if [[ "$refresh_marker" == 1 && "$HARNESS_LAST_MODEL_REGISTERED" == 1 ]]; then
      _write_model_source_marker "$(dirname "$marker")" "$source_key" "$device"
    fi
    return 0
  fi
  command_exists docker || error "Docker is required by the Model Download microservice's ephemeral container."
  command_exists python3 || error "python3 is required by get_model.sh (builds/parses its
request payloads) -- was it skipped via SKIP_PYTHON=1? Run ./startup.sh --skip-docker --skip-nodejs."
  assert_proxy_scheme_supported
  mkdir -p "$HARNESS_MODELS_DIR"
  script="$(harness_state_root)/model-download/get_model.sh"
  mkdir -p "$(dirname "$script")"
  script_url="https://raw.githubusercontent.com/open-edge-platform/edge-ai-libraries/${HARNESS_MODEL_DOWNLOAD_SCRIPT_REF}/microservices/model-download/scripts/get_model.sh"
  # Same fail-closed stance as the other downloaded installers: the default
  # ref is pinned above; any other ref needs a caller-supplied digest.
  local script_sha256="${HARNESS_MODEL_DOWNLOAD_SCRIPT_SHA256:-}"
  if [[ -z "$script_sha256" && "$HARNESS_MODEL_DOWNLOAD_SCRIPT_REF" == "$_MODEL_DOWNLOAD_PINNED_REF" ]]; then
    script_sha256="$_MODEL_DOWNLOAD_PINNED_SHA256"
  fi
  if [[ -z "$script_sha256" && "${HARNESS_ALLOW_UNVERIFIED_MODEL_DOWNLOAD_SCRIPT:-}" != "1" ]]; then
    error "HARNESS_MODEL_DOWNLOAD_SCRIPT_REF is set to a non-default ref
(${HARNESS_MODEL_DOWNLOAD_SCRIPT_REF}) with no known-good checksum. Download and
review ${script_url} yourself, then set
HARNESS_MODEL_DOWNLOAD_SCRIPT_SHA256=<sha256> to pin it (or
HARNESS_ALLOW_UNVERIFIED_MODEL_DOWNLOAD_SCRIPT=1 to accept the risk)."
  fi
  info "Fetching the Model Download microservice's get_model.sh (ref: ${HARNESS_MODEL_DOWNLOAD_SCRIPT_REF})…"
  fetch_and_verify "$script_url" "$script" "get_model.sh" "$script_sha256"
  assert_shell_script "$script" "get_model.sh"
  chmod +x "$script"

  local -a image_tag_args=()
  if [[ -n "$HARNESS_MODEL_DOWNLOAD_IMAGE_TAG" ]]; then
    image_tag_args=(--image-tag "$HARNESS_MODEL_DOWNLOAD_IMAGE_TAG")
  else
    warn "HARNESS_MODEL_DOWNLOAD_IMAGE_TAG is unset -- get_model.sh defaults to the
floating 'latest' tag for intel/model-download. Set it once you've picked a
known-good version for reproducible exports."
  fi

  [[ -n "$HARNESS_MODEL_DOWNLOAD_OVMS_RELEASE_TAG" ]] \
    && image_tag_args+=(--ovms-release-tag "$HARNESS_MODEL_DOWNLOAD_OVMS_RELEASE_TAG")

  # get_model.sh rejects a --hub not activated via --plugins. Activate the
  # requested hub, plus huggingface for "openvino" (its conversion needs that
  # plugin too), unless HARNESS_MODEL_PLUGINS overrides this.
  if [[ -z "$plugins" ]]; then
    case "$hub" in
      openvino) plugins="huggingface,openvino" ;;
      *) plugins="$hub" ;;
    esac
  fi

  local -a model_args=(--model-name "$hf_model_id" --hub "$hub")
  # --type is not universal across hubs; default it only for the hubs this
  # installer targets (HF-sourced LLM chat) and leave it unset otherwise so
  # get_model.sh applies its own per-hub default.
  local model_type="$HARNESS_MODEL_TYPE"
  if [[ -z "$model_type" ]]; then
    case "$hub" in
      openvino | huggingface) model_type="llm" ;;
    esac
  fi
  [[ -n "$model_type" ]] && model_args+=(--type "$model_type")
  [[ -n "$HARNESS_MODEL_DOWNLOAD_REVISION" ]] && model_args+=(--revision "$HARNESS_MODEL_DOWNLOAD_REVISION")
  [[ -n "$HARNESS_MODEL_CONFIG_JSON" ]] && model_args+=(--config-json "$HARNESS_MODEL_CONFIG_JSON")
  # --is-ovms (conversion to a servable graph.pbtxt) only applies to the
  # "openvino" hub; other hubs download formats OVMS cannot load.
  if [[ "$hub" == "openvino" ]]; then
    model_args+=(--is-ovms --precision "$HARNESS_MODEL_PRECISION" --device "$(model_target_device)")
  fi

  out="$(mktemp)"
  info "Downloading '${hf_model_id}' via the Model Download microservice (hub: ${hub}, ephemeral, experimental)…"
  # PIPESTATUS, not `if ! ... | tee`: the pipeline's status is tee's (always 0)
  # unless the caller set pipefail, which a sourcing caller may not have.
  # get_model.sh writes .model_download_logs/ into its working directory, so
  # run it from this installer's state directory (removed on uninstall), not
  # the caller's git checkout.
  local docker_config
  local -a docker_env=()
  docker_config="$(model_download_docker_config)" || error "Could not prepare the Docker client config used to forward proxy settings."
  if [[ -n "$docker_config" ]]; then
    info "Forwarding the proxy settings into the Model Download container (temporary Docker client config)."
    docker_env=(env "DOCKER_CONFIG=${docker_config}")
  fi
  ( cd "$(dirname "$script")" && "${docker_env[@]}" bash "$script" "${model_args[@]}" \
      --model-path "$HARNESS_MODELS_DIR" --download-path "$model_name" \
      --plugins "$plugins" "${image_tag_args[@]}" ) 2>&1 | tee "$out"
  if [[ "${PIPESTATUS[0]}" -ne 0 ]]; then
    rm -f "$out"
    error "get_model.sh failed to download '${hf_model_id}' (hub: ${hub}). See its output above."
  fi
  result_line="$(grep -o 'output: .*' "$out" | tail -1)"
  rm -f "$out"
  ok "Downloaded '${hf_model_id}' via the Model Download microservice${result_line:+ (${result_line})}."

  # get_model.sh reports the container's view of the output dir (it mounts
  # $HARNESS_MODELS_DIR at /opt/models); translate back to the host path.
  local container_output_dir host_output_dir
  container_output_dir="${result_line#output: }"
  host_output_dir="${HARNESS_MODELS_DIR}${container_output_dir#/opt/models}"
  [[ -n "$host_output_dir" && "$host_output_dir" != "$HARNESS_MODELS_DIR" ]] \
    || host_output_dir="${HARNESS_MODELS_DIR}/${model_name}"
  _finish_model_download "$hub" "$hf_model_id" "$model_name" "$host_output_dir"
  if [[ "$HARNESS_LAST_MODEL_REGISTERED" == 1 ]]; then
    marker="$(find "$host_output_dir" -maxdepth 4 -name graph.pbtxt -printf '%h\n' -quit 2>/dev/null || true)"
    [[ -z "$marker" ]] || _write_model_source_marker "$marker" "$source_key" "$device"
  fi
}

# _finish_model_download HUB MODEL_ID MODEL_NAME OUTPUT_DIR -- decides what a
# finished Model Download run means for OVMS. Sets HARNESS_LAST_MODEL_REGISTERED
# to 1 when the download was registered with OVMS (and so can be wired to the
# Inference Router), 0 when it was only downloaded and tracked.
_finish_model_download() {
  local hub="$1" hf_model_id="$2" model_name="$3" host_output_dir="$4"
  local graph_file="" relative_base_path reason model_dir
  HARNESS_LAST_MODEL_REGISTERED=0

  # OVMS serves a download iff it contains a graph.pbtxt, found within
  # base_path and registered as a model_config_list entry. The openvino hub's
  # output sits under <output_dir>/<hf_model_id>/; other hubs that may produce
  # one (pre-converted HF repo, remote-url tarball) are searched. Hubs OVMS can
  # never serve are not.
  if reason="$(model_hub_unserved_reason "$hub")"; then
    if [[ "$hub" == "openvino" && -f "${host_output_dir}/${hf_model_id}/graph.pbtxt" ]]; then
      graph_file="${host_output_dir}/${hf_model_id}/graph.pbtxt"
    else
      graph_file="$(find "$host_output_dir" -maxdepth 4 -name graph.pbtxt -print -quit 2>/dev/null || true)"
    fi
    # A pre-converted OpenVINO/* LLM repo may ship without an OVMS graph; the
    # pinned serving image writes one next to the weights, without reconversion.
    if [[ -z "$graph_file" && "$hub" == huggingface && "${HARNESS_MODEL_TYPE:-llm}" == llm ]]; then
      case "$hf_model_id" in
        [Oo][Pp][Ee][Nn][Vv][Ii][Nn][Oo]/*)
          model_dir="$(_preconverted_llm_dir "$host_output_dir" || true)"
          if [[ -n "$model_dir" ]]; then
            configure_ovms_text_generation_graph "$model_dir"
            graph_file="${model_dir}/graph.pbtxt"
          fi ;;
      esac
    fi
  fi

  if [[ -n "$graph_file" ]]; then
    ensure_chat_end_token_stops "$(dirname "$graph_file")"
    relative_base_path="$(dirname "$graph_file")"
    relative_base_path="${relative_base_path#"${HARNESS_MODELS_DIR}"/}"
    if with_state_lock ovms-config _add_model_config_entry_locked \
        "${HARNESS_MODELS_DIR}/config.json" "$model_name" "$relative_base_path"; then
      ok "Registered '${model_name}' with OVMS (base_path: ${relative_base_path})."
      HARNESS_LAST_MODEL_REGISTERED=1
    else
      warn "Downloaded ${hf_model_id} but could not update OVMS's config.json --
add a model_config_list entry for base_path '${relative_base_path}' manually."
    fi
    return 0
  fi

  if [[ "$hub" == "openvino" ]]; then
    warn "No graph.pbtxt found under ${host_output_dir} -- OVMS will not serve chat
completions for '${model_name}' until this is resolved (check the Model
Download microservice's logs above)."
    return 0
  fi

  [[ -n "$reason" ]] || reason="the download contains no graph.pbtxt (OVMS serving definition)"
  # Tracked separately from config.json (which holds only servable models) so
  # the download still shows in `models list/remove`; see list_exported_models.
  if with_state_lock model-download-registry _add_unregistered_download_entry_locked \
      "$model_name" "$hub" "$host_output_dir"; then
    info "Downloaded '${hf_model_id}' (hub: ${hub}) to ${host_output_dir}, but agents will
not use it: ${reason}. It is not registered with OVMS. Tracked for
'./install.sh models list' / 'models remove ${model_name}'."
  else
    warn "Downloaded '${hf_model_id}' (hub: ${hub}) to ${host_output_dir}, but agents will
not use it: ${reason}. It is not registered with OVMS and could not be tracked
for './install.sh models list/remove' -- remove it manually if needed."
  fi
}

# _rewrite_json_file FILE SCRIPT [ARG...] -- runs `node -e SCRIPT FILE ARG...`
# and, only if it succeeds, replaces FILE with its stdout. The temp file sits
# beside FILE so the final mv is an atomic rename, and is mode 644: the OVMS
# container (fixed uid 5000) reads these bind-mounted files as a user that never
# matches the host user, and mktemp's 0600 would crash-loop OVMS.
_rewrite_json_file() {
  local file="$1" script="$2" tmp
  shift 2
  tmp="$(mktemp "${file}.XXXXXX")" || return 1
  chmod 644 "$tmp"
  if ! node -e "$script" "$file" "$@" >"$tmp" || ! mv -f -- "$tmp" "$file"; then
    rm -f -- "$tmp"
    return 1
  fi
}

# unregistered_downloads_file -- tracks model-download fetches deliberately not
# registered with OVMS (hub != openvino), so `models list/remove` still sees
# them once config.json has entries (the directory-scan fallback in
# list_exported_models only runs when config.json has none).
unregistered_downloads_file() {
  printf '%s/unregistered-downloads.json' "$HARNESS_MODELS_DIR"
}

_add_unregistered_download_entry_locked() {
  _rewrite_json_file "$(unregistered_downloads_file)" '
    const fs = require("node:fs");
    const [regFile, name, hub, modelPath] = process.argv.slice(1);
    let data = {};
    try { data = JSON.parse(fs.readFileSync(regFile, "utf8")); } catch {}
    data[name] = { hub, path: modelPath };
    process.stdout.write(JSON.stringify(data, null, 2));
  ' "$1" "$2" "$3"
}

# _unregistered_download_field name field — prints one field ("hub" or
# "path") for a tracked unregistered download, empty if not found/no
# registry file yet.
_unregistered_download_field() {
  local name="$1" field="$2" reg_file
  reg_file="$(unregistered_downloads_file)"
  [[ -f "$reg_file" ]] || return 0
  node -e '
    try {
      const data = JSON.parse(require("node:fs").readFileSync(process.argv[1], "utf8"));
      const v = data[process.argv[2]]?.[process.argv[3]];
      if (v) process.stdout.write(String(v));
    } catch {}
  ' "$reg_file" "$name" "$field"
}

_remove_unregistered_download_entry_locked() {
  local reg_file
  reg_file="$(unregistered_downloads_file)"
  [[ -f "$reg_file" ]] || return 0
  _rewrite_json_file "$reg_file" '
    const fs = require("node:fs");
    const [regFile, name] = process.argv.slice(1);
    let data = {};
    try { data = JSON.parse(fs.readFileSync(regFile, "utf8")); } catch {}
    delete data[name];
    process.stdout.write(JSON.stringify(data, null, 2));
  ' "$1"
}

# configure_ovms_text_generation_graph model_dir -- has the pinned serving
# image write graph.pbtxt next to already-converted weights.
configure_ovms_text_generation_graph() {
  local out_dir="$1" target_device
  command_exists docker || error "Docker is required to configure the OVMS model graph."
  target_device="$(model_target_device)"
  # --configure writes metadata only: no model loading, GPU access or network is needed.
  spin "Configuring the downloaded OVMS text-generation graph (${target_device})" \
    docker run --rm --network none -u "$(id -u):$(id -g)" \
      -v "${out_dir}:/model:rw" "$HARNESS_OVMS_IMAGE" \
      --configure --model_path /model --task text_generation --target_device "$target_device" \
    || error "Could not configure the OVMS graph for ${out_dir}; downloaded weights were preserved."
  [[ -s "${out_dir}/graph.pbtxt" ]] \
    || error "OVMS graph configuration produced no graph.pbtxt in ${out_dir}."
}

# Lock-protected append/replace of a model_config_list entry -- mirrors
# _remove_model_from_ovms_config_locked's locked read-modify-write pattern.
_add_model_config_entry_locked() {
  _rewrite_json_file "$1" '
    const fs = require("node:fs");
    const [configFile, name, basePath] = process.argv.slice(1);
    let data = {};
    try { data = JSON.parse(fs.readFileSync(configFile, "utf8")); } catch {}
    data.model_config_list = Array.isArray(data.model_config_list) ? data.model_config_list : [];
    data.model_config_list = data.model_config_list.filter((e) => e?.config?.name !== name);
    data.model_config_list.push({ config: { name, base_path: basePath } });
    data.mediapipe_config_list = Array.isArray(data.mediapipe_config_list) ? data.mediapipe_config_list : [];
    process.stdout.write(JSON.stringify(data, null, 2));
  ' "$2" "$3"
}

# ensure_backend_network -- idempotent create of the user-defined network
# joining OVMS and the Router; the default bridge has no DNS-by-name.
ensure_backend_network() {
  docker network inspect "$HARNESS_BACKEND_NETWORK" >/dev/null 2>&1 \
    || docker network create "$HARNESS_BACKEND_NETWORK" >/dev/null \
    || error "Could not create backend network '${HARNESS_BACKEND_NETWORK}'."
}

ensure_openvino_model_server() {
  local gpu_args group_add_args bind_host
  local -a proxy_args=()
  # Per-model graph options on the server command line make OVMS exit at
  # startup under --config_path, and --restart unless-stopped then loops it.
  case " $HARNESS_OVMS_EXTRA_ARGS " in
    *" --tool_parser"* | *" --reasoning_parser"*)
      error "HARNESS_OVMS_EXTRA_ARGS contains a per-model option (--tool_parser/--reasoning_parser)
that OVMS rejects when started from --config_path. OVMS 2026.3 and later pick the tool
parser from the model's chat template by themselves." ;;
  esac
  ensure_ovms_config
  ensure_ovms_models_readable
  ensure_backend_network
  if docker inspect "$HARNESS_OVMS_CONTAINER" >/dev/null 2>&1; then
    # Recreated, not restarted: `docker restart` keeps the GPU/proxy/network/port
    # args from creation and would ignore changes in the current run. Every run
    # already restarts OVMS and reloads the model, so this costs nothing extra.
    docker rm -f "$HARNESS_OVMS_CONTAINER" >/dev/null 2>&1 || true
  fi
  gpu_args="$(intel_gpu_docker_device_args)"
  # --device alone grants no GPU access: the server runs as the image's fixed
  # non-root user, so the render node's group must be added too (OVMS's docs
  # require this flag for GPU containers).
  group_add_args="$(intel_gpu_docker_group_add_args)"
  docker_proxy_env_args_into proxy_args
  if ! bind_host="$(resolve_bind_host)" || [[ -z "$bind_host" ]]; then
    error "Could not resolve the address to publish OpenVINO Model Server on; refusing to publish on all interfaces."
  fi
  info "Starting OpenVINO Model Server on port ${HARNESS_OVMS_REST_PORT}…"
  local docker_run_output
  # shellcheck disable=SC2086
  if ! docker_run_output="$(docker run -d --name "$HARNESS_OVMS_CONTAINER" --restart unless-stopped \
    --network "$HARNESS_BACKEND_NETWORK" \
    -p "${bind_host}:${HARNESS_OVMS_REST_PORT}:8000" $gpu_args $group_add_args \
    "${proxy_args[@]}" \
    -v "${HARNESS_MODELS_DIR}:/models" \
    "$HARNESS_OVMS_IMAGE" \
    --rest_port 8000 --config_path /models/config.json $HARNESS_OVMS_EXTRA_ARGS 2>&1)"; then
    printf '%s\n' "$docker_run_output" >&2
    case "$docker_run_output" in
      *"429"* | *"Too Many Requests"* | *toomanyrequests*)
        error "Could not start OpenVINO Model Server -- Docker Hub rate-limited the
image pull (429 Too Many Requests), common on a shared/proxied IP. Try
'docker login' (raises the anonymous pull limit) or wait and retry." ;;
      *)
        error "Could not start OpenVINO Model Server -- a common cause is another
process already using port ${HARNESS_OVMS_REST_PORT} (check with 'docker ps -a'
and 'ss -tlnp | grep :${HARNESS_OVMS_REST_PORT}')." ;;
    esac
  fi
  ok "OpenVINO Model Server is running on port ${HARNESS_OVMS_REST_PORT}"
}

# wait_for_ovms_model_ready model_name -- polls OVMS's KServe v2 readiness
# endpoint. The container runs as soon as `docker run` returns but may still be
# loading the model; without this the onboarding smoke test can race it and get
# a spurious "graph definition not found".
wait_for_ovms_model_ready() {
  local model_name="$1" probe_host
  probe_host="$(resolve_probe_host)" || probe_host="127.0.0.1"
  wait_for_http_ok "http://${probe_host}:${HARNESS_OVMS_REST_PORT}/v2/models/${model_name}/ready" \
    "Model '${model_name}' did not report ready" loading
}

# ensure_inference_backend -- starts/health-checks the backend: the external
# router endpoint when HARNESS_LLM_ROUTER_ENDPOINT is set, otherwise OVMS.
# Requests always go through the Inference Router.
ensure_inference_backend() {
  if [[ -n "$HARNESS_LLM_ROUTER_ENDPOINT" ]]; then
    record_ovms_managed 0
    info "Routing through the Inference Router to external endpoint: ${HARNESS_LLM_ROUTER_ENDPOINT}"
    info "This installer will not start, stop, or health-check that endpoint itself."
    # Same name the agents use, so IR's provider `model` matches literally.
    local external_ir_model
    external_ir_model="$(served_model_name)"
    ensure_inference_router "$external_ir_model"
    return 0
  fi
  # Validated before anything touches disk: the exporter builds rm -rf
  # cleanup paths from this value.
  if [[ -n "${HARNESS_HF_MODEL:-}" ]]; then
    local model_invalid_reason
    model_invalid_reason="$(validate_model_for_hub "$HARNESS_MODEL_HUB" "$HARNESS_HF_MODEL")" \
      || error "Invalid --model '${HARNESS_HF_MODEL}' for hub '${HARNESS_MODEL_HUB}': ${model_invalid_reason}."
  fi
  record_ovms_managed 1
  ensure_openvino_model_server
  # export_model_via_model_download reports via HARNESS_LAST_MODEL_REGISTERED
  # whether OVMS serves the download (it has a graph.pbtxt). If not,
  # HARNESS_HF_MODEL is not an OVMS model name and must not be used as one
  # below (readiness poll, Router wiring).
  HARNESS_LAST_MODEL_REGISTERED=1
  local model_download_unregistered=0
  if [[ -n "${HARNESS_HF_MODEL:-}" ]]; then
    export_model_via_model_download "$HARNESS_HF_MODEL"
    [[ "$HARNESS_LAST_MODEL_REGISTERED" -eq 1 ]] || model_download_unregistered=1
    if [[ "${HARNESS_RUNTIME:-host}" == openshell && "$model_download_unregistered" == 0 ]]; then
      with_state_lock ovms-config _select_ovms_model_locked "$(model_dir_name "$HARNESS_HF_MODEL")"
    fi
    ensure_openvino_model_server
    # A bare return 1 here means "still loading"; its own warning is the
    # intended signal. Without `|| true` it would silently kill the installer
    # under set -e. Skipped when nothing was registered with OVMS.
    [[ "$model_download_unregistered" -eq 1 ]] \
      || wait_for_ovms_model_ready "$(model_dir_name "$HARNESS_HF_MODEL")" || true
  elif ! ovms_has_exported_models; then
    error "No model is exported yet and no --model was given. Re-run with
--model <model-name> (and --model-hub <hub> for a non-default source)."
  fi
  # The Router always sits in front of OVMS. Its model name must follow the same
  # precedence as run_agent_onboard (see served_model_name): IR matches a
  # client's request.model against this provider's `model` literally. An
  # unregistered download's HARNESS_HF_MODEL is skipped, so this falls back to
  # whatever is actually registered.
  local ir_model_name=""
  [[ "$model_download_unregistered" -eq 1 ]] || { [[ -n "${HARNESS_HF_MODEL:-}" ]] && ir_model_name="$(model_dir_name "$HARNESS_HF_MODEL")"; }
  [[ -n "$ir_model_name" ]] || ir_model_name="$(ovms_sole_registered_model_name 2>/dev/null || true)"
  [[ -n "$ir_model_name" ]] || ir_model_name="default"
  ir_model_name="${HARNESS_LLM_MODEL:-$ir_model_name}"
  if [[ "$model_download_unregistered" -eq 1 && -z "${HARNESS_LLM_MODEL:-}" ]]; then
    warn "'${HARNESS_HF_MODEL}' (hub: ${HARNESS_MODEL_HUB}) was downloaded but is not
served by OVMS -- the Inference Router is wired to '${ir_model_name}' instead
(whatever's already registered, or 'default'). Set HARNESS_LLM_MODEL
explicitly if you want the Router to target a different model."
  fi
  ensure_inference_router "$ir_model_name"
}

_select_ovms_model_locked() {
  _rewrite_json_file "${HARNESS_MODELS_DIR}/config.json" '
    const fs = require("node:fs");
    const [file, model] = process.argv.slice(1);
    const config = JSON.parse(fs.readFileSync(file, "utf8"));
    let found = false;
    for (const key of ["model_config_list", "mediapipe_config_list"]) {
      if (!Array.isArray(config[key])) continue;
      config[key] = config[key].filter(e => {
        const selected = (e?.config?.name ?? e?.name) === model;
        found ||= selected;
        return selected;
      });
    }
    if (!found) throw Error("Selected OVMS model \x27" + model + "\x27 is not registered");
    console.log(JSON.stringify(config, null, 2));
  ' "$1" || error "Could not select the requested OVMS model; existing configuration was preserved."
}

# ovms_has_exported_models -- true if config.json lists at least one servable,
# so a fresh install without --model can tell "nothing to serve yet" from
# "models from a prior export". model_config_list is what registration
# populates; mediapipe_config_list is checked too in case that changes.
ovms_has_exported_models() {
  local config_file="${HARNESS_MODELS_DIR}/config.json"
  [[ -f "$config_file" ]] || return 1
  node -e '
    try {
      const d = JSON.parse(require("node:fs").readFileSync(process.argv[1], "utf8"));
      const hasModels = Array.isArray(d.model_config_list) && d.model_config_list.length > 0;
      const hasGraphs = Array.isArray(d.mediapipe_config_list) && d.mediapipe_config_list.length > 0;
      process.exit(hasModels || hasGraphs ? 0 : 1);
    } catch { process.exit(1); }
  ' "$config_file"
}

# ovms_sole_registered_model_name -- the already-registered model's name, only
# when model_config_list has exactly one entry. The fallback for a standalone
# `./install.sh onboard` with neither --model nor HARNESS_LLM_MODEL: the literal
# "default" never matches a registered name and always 404s. Prints nothing for
# zero or several models; a silent wrong guess would be worse.
ovms_sole_registered_model_name() {
  local config_file="${HARNESS_MODELS_DIR}/config.json"
  [[ -f "$config_file" ]] || return 1
  node -e '
    try {
      const d = JSON.parse(require("node:fs").readFileSync(process.argv[1], "utf8"));
      const names = (Array.isArray(d.model_config_list) ? d.model_config_list : [])
        .map((e) => e?.config?.name)
        .filter(Boolean);
      if (names.length === 1) { process.stdout.write(names[0]); process.exit(0); }
      process.exit(1);
    } catch { process.exit(1); }
  ' "$config_file"
}

# ovms_model_registered NAME -- true if config.json's model_config_list has an
# entry with exactly this name, i.e. OVMS actually serves a model under it
# (as opposed to a download that was only tracked, not registered).
ovms_model_registered() {
  local config_file="${HARNESS_MODELS_DIR}/config.json" name="$1"
  [[ -n "$name" && -f "$config_file" ]] || return 1
  node -e '
    try {
      const d = JSON.parse(require("node:fs").readFileSync(process.argv[1], "utf8"));
      const list = Array.isArray(d.model_config_list) ? d.model_config_list : [];
      process.exit(list.some((e) => e?.config?.name === process.argv[2]) ? 0 : 1);
    } catch { process.exit(1); }
  ' "$config_file" "$name"
}

harness_llm_endpoint() {
  # Agents are always wired to the Inference Router, never directly to OVMS or
  # an external endpoint. One place derives that URL: inference_router_endpoint.
  inference_router_endpoint
}

# ovms_endpoint -- this installer's OVMS URL as reachable from the install host
# (see ovms_internal_endpoint for other containers). Used for status and
# diagnostics; agents use harness_llm_endpoint.
ovms_endpoint() {
  local host
  host="$(resolve_probe_host)" || return 1
  printf 'http://%s:%s/v3' "$host" "$HARNESS_OVMS_REST_PORT"
}

# ovms_internal_endpoint -- OVMS's URL from another container on
# HARNESS_BACKEND_NETWORK (container name, internal port). The Router's provider
# config must use this; a container cannot reach the host's published port.
ovms_internal_endpoint() {
  printf 'http://%s:8000/v3' "$HARNESS_OVMS_CONTAINER"
}

# Rejects path-traversal/empty/current-dir/hidden names before any
# model_dir/config.json touch — the leading-dot check also keeps this from
# targeting hidden internal dirs.
validate_model_name() {
  local name="$1"
  [[ -n "$name" && "$name" != .* && "$name" != *"/"* && "$name" != *".."* ]]
}

# Hugging Face model id: "name" or "org/name", each part starting with an
# alphanumeric and containing no "..".
validate_hf_model_id() {
  local id="$1"
  [[ "$id" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)?$ && "$id" != *".."* ]]
}

# list_exported_models -- reads registered models from config.json (the source
# remove_exported_model uses), since a raw directory scan would misreport nested
# export layouts ("org" instead of "name"). Also always lists downloads tracked
# in unregistered_downloads_file. Falls back to a directory scan only when both
# are empty, so models from an older version stay visible.
list_exported_models() {
  local dir="$HARNESS_MODELS_DIR" entry name found=0 line config_file reg_file
  config_file="${dir}/config.json"
  if [[ -f "$config_file" ]]; then
    while IFS= read -r line; do
      [[ -n "$line" ]] || continue
      found=1
      printf '  %s\n' "$line"
    done < <(node -e '
      try {
        const data = JSON.parse(require("node:fs").readFileSync(process.argv[1], "utf8"));
        const list = Array.isArray(data.model_config_list) ? data.model_config_list : [];
        for (const e of list) { if (e?.config?.name) console.log(e.config.name); }
      } catch {}
    ' "$config_file")
  fi
  reg_file="$(unregistered_downloads_file)"
  if [[ -f "$reg_file" ]]; then
    while IFS= read -r line; do
      [[ -n "$line" ]] || continue
      found=1
      printf '  %s\n' "$line"
    done < <(node - "$reg_file" <<'JS'
      try {
        const data = JSON.parse(require("node:fs").readFileSync(process.argv[2], "utf8"));
        for (const name of Object.keys(data)) {
          const hub = data[name]?.hub || "?";
          console.log(`${name}\t(hub: ${hub}, not served by OVMS)`);
        }
      } catch {}
JS
    )
  fi
  [[ "$found" -eq 1 ]] && return 0
  [[ -d "$dir" ]] || { info "No models exported yet (${dir})."; return 0; }
  for entry in "$dir"/*/; do
    [[ -d "$entry" ]] || continue
    name="$(basename "$entry")"
    [[ "$name" == .* ]] && continue
    found=1
    printf '  %s\n' "$name"
  done
  [[ "$found" -eq 1 ]] || info "No models exported yet (${dir})."
}

# remove_exported_model name -- deletes one exported model's directory, drops
# its config.json entry, and restarts OVMS so it stops serving it. Models
# tracked in unregistered_downloads_file (non-openvino hub) never touched
# config.json/OVMS, so only the directory and entry are removed.
remove_exported_model() {
  local name="$1" dir="${HARNESS_MODELS_DIR%/}" model_dir config_file base_path
  [[ -n "$name" ]] || error "Usage: ./install.sh models remove <name>"
  validate_model_name "$name" || error "Invalid model name: ${name}"

  local unregistered_path
  unregistered_path="$(_unregistered_download_field "$name" "path")"
  if [[ -n "$unregistered_path" ]]; then
    [[ -d "$unregistered_path" ]] || error "Model '${name}' is tracked but its directory
is missing (${unregistered_path}) -- edit $(unregistered_downloads_file) to drop
the stale entry."
    rm -rf -- "$unregistered_path"
    with_state_lock model-download-registry _remove_unregistered_download_entry_locked "$name" \
      || warn "Removed ${unregistered_path} but could not update
$(unregistered_downloads_file) -- it may still list '${name}'."
    ok "Removed downloaded model '${name}' (${unregistered_path}, was not served by OVMS)"
    return 0
  fi

  config_file="${dir}/config.json"
  # Prefer the base_path OVMS was registered with over a flat
  # <models-dir>/<name> layout (model-download nests under <name>/, the openvino
  # hub under the full HF id). Falls back to the flat guess for older models.
  base_path="$(_ovms_config_base_path_for "$config_file" "$name")"
  if [[ -n "$base_path" ]]; then
    [[ "$base_path" == *".."* ]] && error "Refusing a base_path containing '..' for '${name}' (${base_path})."
    [[ "$base_path" =~ ^[./]*$ ]] && error "Refusing an empty base_path for '${name}' (${base_path}); it would delete the whole models directory."
    model_dir="${dir}/${base_path}"
  else
    model_dir="${dir}/${name}"
  fi
  [[ -d "$model_dir" ]] || error "Model '${name}' is not exported (looked in ${model_dir})."
  if [[ -f "$config_file" ]]; then
    with_state_lock ovms-config _remove_model_from_ovms_config_locked "$config_file" "$name" \
      || error "Could not update ${config_file} to remove '${name}'; leaving the model
directory in place so OVMS's config and the exported files don't disagree.
Check disk space/permissions on ${config_file} and retry."
  fi
  rm -rf -- "$model_dir"
  # Nested base_paths leave empty parents behind; remove them so the directory
  # scan in list_exported_models doesn't report a phantom model. rmdir only
  # succeeds on an empty directory, so a flat layout is a no-op.
  local parent_dir
  parent_dir="$(dirname "$model_dir")"
  while [[ "$parent_dir" != "$dir" && "$parent_dir" != / ]]; do
    rmdir "$parent_dir" 2>/dev/null || break
    parent_dir="$(dirname "$parent_dir")"
  done
  ok "Removed exported model '${name}' (${model_dir})"
  if command_exists docker && docker inspect "$HARNESS_OVMS_CONTAINER" >/dev/null 2>&1; then
    docker restart "$HARNESS_OVMS_CONTAINER" >/dev/null 2>&1 \
      && info "Restarted ${HARNESS_OVMS_CONTAINER} so it stops serving the removed model."
  fi
}

# _ovms_config_base_path_for config_file name -- the base_path a model was
# registered under in model_config_list, empty if not found. The authoritative
# location of its files, since exporters don't share one layout.
_ovms_config_base_path_for() {
  local config_file="$1" name="$2"
  [[ -f "$config_file" ]] || return 0
  node -e '
    try {
      const data = JSON.parse(require("node:fs").readFileSync(process.argv[1], "utf8"));
      const list = Array.isArray(data.model_config_list) ? data.model_config_list : [];
      const entry = list.find((e) => e?.config?.name === process.argv[2]);
      if (entry?.config?.base_path) process.stdout.write(String(entry.config.base_path));
    } catch {}
  ' "$config_file" "$name"
}


# Lock-protected (with_state_lock) so a concurrent export/remove can't race
# on the same shared config.json read-modify-write.
_remove_model_from_ovms_config_locked() {
  _rewrite_json_file "$1" '
    const fs = require("node:fs");
    const [configFile, name] = process.argv.slice(1);
    let data;
    try { data = JSON.parse(fs.readFileSync(configFile, "utf8")); } catch { process.exit(1); }
    for (const key of ["model_config_list", "mediapipe_config_list"]) {
      if (Array.isArray(data[key])) {
        data[key] = data[key].filter((e) => e && e.name !== name && e.config?.name !== name);
      }
    }
    process.stdout.write(JSON.stringify(data, null, 2));
  ' "$2"
}

# ovms_managed_marker_file / record_ovms_managed / ovms_is_managed -- persist
# whether the last install manages OVMS locally (vs. an external endpoint), so
# uninstall reads that instead of the current HARNESS_LLM_ROUTER_ENDPOINT.
# Otherwise a changed endpoint could leave a harness-owned container behind or
# remove an unrelated one that shares its name.
ovms_managed_marker_file() {
  printf '%s/ovms-managed' "$(harness_state_root)"
}

record_ovms_managed() {
  ensure_state_dir >/dev/null
  atomic_write_file "$(ovms_managed_marker_file)" "$1"
}

# No marker means no install reached the backend, so there is nothing to remove.
ovms_is_managed() {
  local file
  file="$(ovms_managed_marker_file)"
  [[ -f "$file" ]] || return 1
  assert_state_path_safe "$file"
  assert_owned_by_current_user "$file"
  [[ "$(cat "$file" 2>/dev/null)" == "1" ]]
}
