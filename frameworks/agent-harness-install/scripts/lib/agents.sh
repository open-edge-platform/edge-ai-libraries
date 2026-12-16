# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# shellcheck shell=bash
# Real agent catalog -- installs open-source agent projects from their public
# sources. HARNESS_AGENT selects one.
#   openclaw        -> npm package "openclaw" (github.com/openclaw/openclaw)
#   deepagents-code -> LangChain's "Deep Agents Code" CLI (dcode), installed via
#                      its official installer (github.com/langchain-ai/deepagents)
#   hermes          -> Nous Research's Hermes Agent, installed via its official
#                      shell installer (hermes-agent.nousresearch.com/install.sh)

canonical_agent_name() {
  local lowered
  lowered="$(printf '%s' "${1:-openclaw}" | tr '[:upper:]' '[:lower:]')"
  case "$lowered" in
    openclaw | open-claw) printf 'openclaw' ;;
    deepagents | deep-agents | deepagents-code | dcode | langgraph | langchain-deepagents) printf 'deepagents-code' ;;
    hermes) printf 'hermes' ;;
    # Lowercased (not raw) so downstream matches stay consistent and the
    # caller's "unknown agent" error echoes what failed to match.
    *) printf '%s' "$lowered" ;;
  esac
}

agent_display_name() {
  case "$1" in
    openclaw) printf 'OpenClaw' ;;
    deepagents-code) printf 'Deep Agents Code' ;;
    hermes) printf 'Hermes' ;;
    *) printf '%s' "$1" ;;
  esac
}

agent_cli_bin() {
  case "$1" in
    openclaw) printf 'openclaw' ;;
    deepagents-code) printf 'dcode' ;;
    hermes) printf 'hermes' ;;
    # Returns 1 rather than error(): callers assign this via `$(...)` under
    # set -e, where an exit would abort before an outer `|| ...` fallback runs
    # (e.g. print_status's graceful degrade). Callers wanting a hard failure add
    # `|| error "..."` themselves.
    *) return 1 ;;
  esac
}

# Refuses to trust a CLI that resolves outside the npm global bin or our own
# shim dir — catches PATH-hijack impersonation by an unrelated earlier entry.
agent_cli_is_trusted_path() {
  local cli_bin="$1" resolved npm_bin
  resolved="$(command -v "$cli_bin" 2>/dev/null)" || return 1
  npm_bin="$(resolve_npm_bin 2>/dev/null || true)"
  [[ "$resolved" == "${HARNESS_SHIM_DIR}/"* ]] && return 0
  [[ -n "$npm_bin" && "$resolved" == "${npm_bin}/"* ]] && return 0
  # dcode's upstream installer (uv-based, unaware of HARNESS_SHIM_DIR) always
  # installs here, so trust it independent of the configurable shim dir.
  [[ "$resolved" == "$HOME/.local/bin/"* ]] && return 0
  return 1
}

# Confirms the installed binary actually runs, not just that a file exists
# with the expected name (an install can silently fail and leave a stub).
verify_agent_cli() {
  local cli_bin="$1"
  command_exists "$cli_bin" || return 1
  agent_cli_is_trusted_path "$cli_bin" || error "'${cli_bin}' resolves to an untrusted
location ($(command -v "$cli_bin")); refusing to treat it as the installed agent."
  "$cli_bin" --version >/dev/null 2>&1 || "$cli_bin" --help >/dev/null 2>&1 \
    || { warn "'${cli_bin}' was installed but does not respond to --version/--help."; return 1; }
}

# Reads the version npm actually has installed globally for a package, empty
# if not installed — used to avoid downgrading a newer install to the pin.
installed_npm_global_version() {
  local pkg="$1" json
  command_exists npm || return 1
  json="$(npm list -g "$pkg" --depth=0 --json 2>/dev/null)" || return 1
  node -e '
    try {
      const data = JSON.parse(process.argv[1]);
      const v = data.dependencies?.[process.argv[2]]?.version;
      if (v) process.stdout.write(v);
    } catch {}
  ' "$json" "$pkg" 2>/dev/null
}

install_openclaw() {
  local version="${OPENCLAW_VERSION:-2026.9.5}" installed npm_ver
  local -a npm_args=(-g "openclaw@${version}")
  # Without `|| true`, a missing package (the normal fresh install) would kill
  # the `set -e` script via the assignment's exit status.
  installed="$(installed_npm_global_version openclaw || true)"
  if [[ -n "$installed" ]] && version_gte "$installed" "$version"; then
    info "OpenClaw already installed (openclaw@${installed}) — not downgrading to ${version}."
    return 0
  fi
  # npm 11.16+ blocks install-time lifecycle scripts unless allow-listed;
  # without this flag the OpenClaw CLI is silently left broken.
  npm_ver=""
  if command_exists npm; then
    if ! npm_ver="$(npm --version 2>/dev/null)"; then
      npm_ver=""
    fi
  fi
  if [[ -n "$npm_ver" ]] && version_gte "$npm_ver" "11.16.0"; then
    npm_args+=(--allow-scripts=openclaw)
  fi
  info "Installing OpenClaw (openclaw@${version}) from the public npm registry…"
  spin "npm install -g openclaw" npm install "${npm_args[@]}"
}

# Registers this installer's OpenAI-compatible endpoint as a custom OpenClaw
# model provider "ovms" (`models.providers`, see docs/gateway/config-tools/
# custom-providers.md in github.com/openclaw/openclaw) and selects it as the
# default model. Mirrors configure_dcode_provider. `openclaw config set` refuses
# to write while the local Gateway runs, so treat non-zero as "configure it
# manually".
configure_openclaw_provider() {
  local endpoint="$1" model_name="$2" endpoint_esc model_name_esc provider_json
  endpoint_esc="$(escape_dq_string "$endpoint")"
  model_name_esc="$(escape_dq_string "$model_name")"
  # contextWindow/maxTokens are needed catalog fields with no verifiable
  # per-model value; these generic defaults can be overridden afterwards with
  # `openclaw config set models.providers.ovms.models ...`.
  provider_json="{\"baseUrl\":\"${endpoint_esc}\",\"api\":\"openai-completions\",\"apiKey\":\"not-needed\",\"models\":[{\"id\":\"${model_name_esc}\",\"name\":\"${model_name_esc}\",\"reasoning\":false,\"input\":[\"text\"],\"cost\":{\"input\":0,\"output\":0,\"cacheRead\":0,\"cacheWrite\":0},\"contextWindow\":32768,\"maxTokens\":4096}]}"
  openclaw config set models.providers.ovms "$provider_json" --strict-json --merge \
    || { warn "'openclaw config set' failed -- if the OpenClaw Gateway daemon is running,
stop it first ('openclaw gateway stop'), then re-run: ./install.sh onboard."; return 1; }
  openclaw models set "ovms/${model_name}" \
    || { warn "Registered the 'ovms' provider but could not set it as the default model."; return 1; }
}

# dcode ("Deep Agents Code") is LangChain's official terminal coding agent CLI,
# installed via its official installer. It accepts an arbitrary OpenAI-compatible
# endpoint (see configure_dcode_provider), so no other wiring is needed.

# Default dcode installer: libs/code/scripts/install.sh at the commit tagged
# deepagents-code==0.1.86 (byte-identical to what https://langch.in/dcode
# served for that release), with its SHA-256. Bump all three together.
# OpenShell's dcode environment workaround was validated with 0.1.86 and
# LangGraph API 0.19.0; revalidate live sandbox inference when updating this pin.
DCODE_PINNED_VERSION="0.1.86"
DCODE_PINNED_COMMIT="577e3f1f2376f8522c47aedc9423de3805e9deb8"
DCODE_PINNED_SHA256="1961f5eb8d338e668b3f5afc34ad15e87e6602bdec56cfe261265462228d8639"

install_dcode() {
  local installer_url installer_sha256="${DCODE_INSTALL_SHA256:-}"
  local installer_tmp
  installer_tmp="$(mktemp)"
  if [[ -n "${DCODE_INSTALL_URL:-}" ]]; then
    installer_url="$DCODE_INSTALL_URL"
  else
    installer_url="https://raw.githubusercontent.com/langchain-ai/deepagents/${DCODE_PINNED_COMMIT}/libs/code/scripts/install.sh"
    installer_sha256="${installer_sha256:-$DCODE_PINNED_SHA256}"
    export DEEPAGENTS_CODE_VERSION="${DEEPAGENTS_CODE_VERSION:-$DCODE_PINNED_VERSION}"
  fi
  info "Installing Deep Agents Code (dcode) from ${installer_url}…"
  # A custom DCODE_INSTALL_URL has no built-in digest: fail closed unless the
  # caller pins DCODE_INSTALL_SHA256 or opts out explicitly.
  if [[ -z "$installer_sha256" && "${HARNESS_ALLOW_UNVERIFIED_DCODE_INSTALL:-}" != "1" ]]; then
    error "DCODE_INSTALL_SHA256 is not set, so refusing to run dcode's installer
unverified. Download and review ${installer_url} yourself, then set
DCODE_INSTALL_SHA256=<sha256> to pin it (or HARNESS_ALLOW_UNVERIFIED_DCODE_INSTALL=1
to accept the risk and proceed without pinning)."
  fi
  fetch_and_verify "$installer_url" "$installer_tmp" "dcode installer" "$installer_sha256"
  assert_shell_script "$installer_tmp" "dcode installer"
  spin "Installing dcode" bash "$installer_tmp"
  rm -f "$installer_tmp"
  export PATH="$HOME/.local/bin:$PATH"
}

# Writes dcode's [models.providers.openai] section (its "Compatible APIs"
# mechanism) to point at this installer's endpoint, inside BEGIN/END markers so
# a re-run replaces only this block and leaves other config.toml content alone.
# api_key_env names a harness-owned var (not OPENAI_API_KEY) so it never
# collides with a real OpenAI key; OVMS ignores the value but needs one.
configure_dcode_provider() {
  local endpoint="$1" model_name="$2" config_dir config_file tmp
  local endpoint_esc model_name_esc
  # An unescaped quote would break out of the TOML string and corrupt config.toml.
  endpoint_esc="$(escape_dq_string "$endpoint")"
  model_name_esc="$(escape_dq_string "$model_name")"
  config_dir="${DEEPAGENTS_HOME:-$HOME/.deepagents}"
  config_file="${config_dir}/config.toml"
  mkdir -p "$config_dir"
  tmp="$(mktemp)"
  if [[ -f "$config_file" ]]; then
    awk '
      /# BEGIN agent-harness-install managed provider/ { skip=1 }
      /# END agent-harness-install managed provider/ { skip=0; next }
      !skip
    ' "$config_file" >"$tmp"
  fi
  # A user-owned per-model table must not be duplicated by the Qwen defaults
  # writer. Reject before replacing the config so the valid file stays intact.
  if [[ "$model_name" == "Qwen3.5-9B-int8-ov" ]] && grep -qE "^[[:space:]]*\[models\.providers\.openai\.params\.(\"Qwen3\.5-9B-int8-ov\"|'Qwen3\.5-9B-int8-ov')\][[:space:]]*(#.*)?$" "$tmp"; then
    rm -f "$tmp"
    warn "${config_file} already defines Qwen3.5-9B-int8-ov model-specific params outside the installer-managed block; leaving it untouched to avoid a duplicate TOML table. Merge the OpenShell provider settings into this config manually."
    return 1
  fi
  # A second [models] (or provider) table would make the whole file invalid
  # TOML, so leave the operator's own tables alone and say what to add.
  if grep -qE '^[[:space:]]*\[models(\.providers\.openai(\.params)?)?\][[:space:]]*(#.*)?$' "$tmp"; then
    rm -f "$tmp"
    warn "${config_file} already defines [models] or [models.providers.openai] outside this
installer's managed block; leaving it untouched. To point dcode at this endpoint, merge into
those tables yourself:
  default = \"openai:${model_name_esc}\"
  [models.providers.openai]
  base_url = \"${endpoint_esc}\"
  api_key_env = \"HARNESS_DCODE_API_KEY\"
  models = [\"${model_name_esc}\"]
  [models.providers.openai.params]
  use_responses_api = false"
    return 1
  fi
  {
    cat "$tmp"
    cat <<EOF
# BEGIN agent-harness-install managed provider -- do not edit between markers
[models]
default = "openai:${model_name_esc}"

[models.providers.openai]
base_url = "${endpoint_esc}"
api_key_env = "HARNESS_DCODE_API_KEY"
models = ["${model_name_esc}"]

[models.providers.openai.params]
use_responses_api = false
# END agent-harness-install managed provider
EOF
  } >"${tmp}.new"
  mv -f "${tmp}.new" "$config_file"
  rm -f "$tmp"
}

# Default Hermes installer: scripts/install.sh at the commit tagged v0.23.0,
# with its SHA-256; --commit makes the installer check out that same commit.
# The hermes-agent.nousresearch.com URL is a moving target, so it is not used.
# Bump both together (test/verify-pins.sh checks the digest). A downstream can
# override both from the environment; which were set is captured before
# defaulting so install_hermes can reject a half override (it would just fail
# its digest check).
HERMES_PIN_OVERRIDE="${HERMES_PINNED_COMMIT:+commit}${HERMES_PINNED_SHA256:+sha256}"
HERMES_PINNED_COMMIT="${HERMES_PINNED_COMMIT:-2bd378ed1b8d6bf2192cb26e0a55ff3091e6bd19}"
HERMES_PINNED_SHA256="${HERMES_PINNED_SHA256:-abf338605dae6dd28d101673ac6aed7995c955745db46d47676bc591a7957209}"

# validate_hermes_pin -- an overridden pin must name a full commit SHA and the
# matching installer digest, and both halves must be given together.
validate_hermes_pin() {
  case "$HERMES_PIN_OVERRIDE" in
    "") return 0 ;;
    commitsha256) ;;
    *) error "HERMES_PINNED_COMMIT and HERMES_PINNED_SHA256 must be set together: the
digest belongs to scripts/install.sh at that exact hermes-agent commit." ;;
  esac
  [[ "$HERMES_PINNED_COMMIT" =~ ^[0-9a-f]{40}$ ]] \
    || error "HERMES_PINNED_COMMIT must be a full 40-character lowercase commit SHA, got '${HERMES_PINNED_COMMIT}'."
  [[ "$HERMES_PINNED_SHA256" =~ ^[0-9a-f]{64}$ ]] \
    || error "HERMES_PINNED_SHA256 must be a 64-character lowercase SHA-256, got '${HERMES_PINNED_SHA256}'."
}

install_hermes() {
  local installer_url installer_sha256="${HERMES_INSTALL_SHA256:-}"
  local -a installer_args=(--skip-setup --non-interactive)
  local installer_tmp
  validate_hermes_pin
  installer_tmp="$(mktemp)"
  if [[ -n "${HERMES_INSTALL_URL:-}" ]]; then
    installer_url="$HERMES_INSTALL_URL"
    # A mirror normally installs the installer's default channel; an explicit
    # pin still selects the hermes-agent commit to check out.
    [[ -z "$HERMES_PIN_OVERRIDE" ]] || installer_args+=(--commit "$HERMES_PINNED_COMMIT")
  else
    installer_url="https://raw.githubusercontent.com/NousResearch/hermes-agent/${HERMES_PINNED_COMMIT}/scripts/install.sh"
    installer_sha256="${installer_sha256:-$HERMES_PINNED_SHA256}"
    installer_args+=(--commit "$HERMES_PINNED_COMMIT")
  fi
  info "Installing Hermes Agent from ${installer_url}…"
  # A custom HERMES_INSTALL_URL has no built-in digest: fail closed unless the
  # caller pins HERMES_INSTALL_SHA256 or opts out explicitly.
  if [[ -z "$installer_sha256" && "${HERMES_ALLOW_UNVERIFIED_INSTALL:-}" != "1" ]]; then
    error "HERMES_INSTALL_SHA256 is not set, so refusing to run the Hermes installer
unverified. Download and review ${installer_url} yourself, then set
HERMES_INSTALL_SHA256=<sha256> to pin it (or HERMES_ALLOW_UNVERIFIED_INSTALL=1
to accept the risk and proceed without pinning)."
  fi
  fetch_and_verify "$installer_url" "$installer_tmp" "Hermes installer" "$installer_sha256"
  assert_shell_script "$installer_tmp" "Hermes installer"
  # Hermes's installer bootstraps Python via plain urllib, which behind a
  # TLS-inspecting corporate proxy needs a nudge towards the system CA bundle.
  # Skipped if the caller already set SSL_CERT_FILE.
  local system_ca_bundle="/etc/ssl/certs/ca-certificates.crt"
  if [[ -z "${SSL_CERT_FILE:-}" && -r "$system_ca_bundle" ]]; then
    export SSL_CERT_FILE="$system_ca_bundle"
  fi
  # Hermes's downloads (ffmpeg/node/python/ripgrep/uv) intermittently hit a
  # transient TLS blip on proxied networks, in a different place each run. Its
  # installer is incremental, so retry the whole install -- but only when the
  # output looks like a network/TLS problem; other failures fail immediately.
  local hermes_attempt hermes_installed="" hermes_log
  local transient_re='SSL|TLS|certificate|timed out|timeout|Connection (reset|refused|aborted)|Temporary failure|Could not resolve|Name or service not known|curl: \([0-9]+\)|URLError'
  hermes_log="$(mktemp)"
  for hermes_attempt in 1 2 3; do
    : >"$hermes_log"
    # tee into hermes_log so the failure can be classified; spin still
    # shows/prints the output as before.
    if spin "Installing Hermes" bash -c "$(cat <<'SH'
bash "$1" "${@:3}" 2>&1 | tee "$2"
exit "${PIPESTATUS[0]}"
SH
    )" \
      _ "$installer_tmp" "$hermes_log" "${installer_args[@]}"; then
      hermes_installed=1
      break
    fi
    if ! grep -Eqi "$transient_re" "$hermes_log"; then
      rm -f "$hermes_log" "$installer_tmp"
      error "Hermes install failed with a non-network error (see output above); not retrying."
    fi
    [[ "$hermes_attempt" -lt 3 ]] || break
    warn "Hermes install failed (attempt ${hermes_attempt}/3) -- retrying after a
transient-looking network/TLS blip…"
    sleep 5
  done
  rm -f "$installer_tmp" "$hermes_log"
  [[ -n "$hermes_installed" ]] || error "Hermes install failed after 3 attempts (see output above)."
  export PATH="$HOME/.local/bin:$PATH"
}

# resolve_recorded_agent — the agent install_selected_agent last recorded as
# actually installed (~/.agent-harness-install/installed-agent), falling back
# to openclaw only if nothing was ever recorded.
resolve_recorded_agent() {
  local installed_agent
  installed_agent="$(cat "$(harness_state_root)/installed-agent" 2>/dev/null || true)"
  canonical_agent_name "${installed_agent:-openclaw}"
}

# resolve_installed_agent -- the agent to operate on when HARNESS_AGENT is not
# set in this shell (otherwise onboard/status would assume openclaw after e.g.
# `--harness hermes` in an earlier session). Shared with uninstall.sh so
# install/onboard/status/uninstall agree.
resolve_installed_agent() {
  if [[ -n "${HARNESS_AGENT:-}" ]]; then
    canonical_agent_name "$HARNESS_AGENT"
    return
  fi
  resolve_recorded_agent
}

install_selected_agent() {
  local agent
  agent="$(canonical_agent_name "${HARNESS_AGENT:-openclaw}")"
  export HARNESS_AGENT="$agent"
  case "$agent" in
    openclaw) install_openclaw ;;
    deepagents-code) install_dcode ;;
    hermes) install_hermes ;;
    *) error "Unknown HARNESS_AGENT: $agent (expected openclaw, deepagents-code, or hermes)" ;;
  esac
  ensure_cli_shim "$(agent_cli_bin "$agent")" || true
  verify_agent_cli "$(agent_cli_bin "$agent")" \
    || error "$(agent_display_name "$agent") did not verify as runnable after install."
  atomic_write_file "$(ensure_state_dir)/installed-agent" "$agent"
  ok "$(agent_display_name "$agent") installed"
}

# remove_agent_package agent -- undoes install_selected_agent's package install
# (uninstall.sh removes the CLI shim separately). Each branch is best-effort so
# a missing tool (e.g. no npm) doesn't abort the rest of the uninstall.
remove_agent_package() {
  local agent
  agent="$(canonical_agent_name "$1")"
  case "$agent" in
    openclaw) remove_openclaw_package ;;
    deepagents-code) remove_dcode_package ;;
    hermes) remove_hermes_package ;;
    *) warn "No package-removal step known for agent '${agent}'; only its CLI shim (if any) was removed." ;;
  esac
}

remove_openclaw_package() {
  command_exists npm || return 0
  npm ls -g openclaw >/dev/null 2>&1 || return 0
  info "Removing OpenClaw (npm uninstall -g)…"
  if npm uninstall -g openclaw >/dev/null 2>&1; then
    ok "OpenClaw removed"
  else
    warn "Could not npm-uninstall openclaw; remove it manually if needed."
  fi
}

# safe_agent_data_dir PATH -- true only for an absolute, non-symlink path that
# is not "/", $HOME, or an ancestor of $HOME. Guards the rm -rf of an agent
# data directory against a mistyped or hostile DEEPAGENTS_HOME/HERMES_HOME.
safe_agent_data_dir() {
  local dir="${1%/}"
  [[ "$dir" == /* && -n "$dir" && ! -L "$dir" ]] || return 1
  [[ "$dir" != "${HOME%/}" ]] || return 1
  [[ "${HOME%/}/" != "${dir}/"* ]] || return 1
  return 0
}

# remove_agent_data_dir LABEL DIR -- deletes an agent's data directory unless
# KEEP_AGENT_DATA is set, refusing any path safe_agent_data_dir rejects.
remove_agent_data_dir() {
  local label="$1" dir="$2"
  if [[ -n "${KEEP_AGENT_DATA:-}" ]]; then
    info "Keeping ${label} data directory (KEEP_AGENT_DATA=1)."
    return 0
  fi
  if [[ -d "$dir" ]] && ! safe_agent_data_dir "$dir"; then
    warn "Refusing to delete '${dir}' (not an absolute, non-symlink path distinct
from \$HOME and its parents) -- remove it manually if intended."
    return 0
  fi
  if [[ -d "$dir" && ! -L "$dir" ]]; then
    info "Removing ${label} data directory (${dir})…"
    rm -rf -- "$dir"
    ok "Removed ${label} data directory (${dir})"
  fi
}

remove_dcode_package() {
  if command_exists uv; then
    if uv tool uninstall deepagents-code >/dev/null 2>&1; then
      ok "dcode removed"
    else
      warn "Could not uv-uninstall deepagents-code; remove it manually if needed."
    fi
  else
    warn "uv not found on PATH; could not uninstall dcode automatically."
  fi
  remove_agent_data_dir dcode "${DEEPAGENTS_HOME:-$HOME/.deepagents}"
}

# Removes Hermes's own command links and, unless KEEP_AGENT_DATA=1, its
# entire data directory (config, sessions, memories, skills).
remove_hermes_package() {
  local link_dir="${HARNESS_SHIM_DIR}" bin
  for bin in hermes hermes-agent hermes-acp; do
    if [[ -f "${link_dir}/${bin}" && ! -L "${link_dir}/${bin}" ]]; then
      rm -f -- "${link_dir}/${bin}"
    fi
  done
  remove_agent_data_dir Hermes "${HERMES_HOME:-$HOME/.hermes}"
}

# Hermes runs directly on the host, so "installing a skill" just places a
# SKILL.md directory under its native skills root; Hermes owns discovery. Not
# implemented for openclaw/deepagents-code, whose skill mechanisms differ.
hermes_skills_dir() {
  printf '%s/skills' "${HERMES_HOME:-$HOME/.hermes}"
}

# Rejects path-traversal/empty/current-dir names before any skills_dir touch.
validate_skill_name() {
  local name="$1"
  [[ -n "$name" && "$name" != "." && "$name" != *"/"* && "$name" != *".."* ]]
}

hermes_skill_install() {
  local local_path="$1" skills_dir skill_name dest
  [[ -n "$local_path" ]] || error "Usage: ./install.sh skill install <path>"
  [[ -d "$local_path" ]] || error "Skill path must be a directory containing SKILL.md
(got: ${local_path}) — Hermes discovers skills by directory, not a bare file."
  command_exists hermes || warn "Hermes CLI not found on PATH — installing a skill for
an agent that isn't installed yet."
  skill_name="$(basename "$local_path")"
  validate_skill_name "$skill_name" || error "Invalid skill name derived from '${local_path}'
(basename: '${skill_name}'). Pass a path that doesn't end in '.', '..', or '/'."
  skills_dir="$(hermes_skills_dir)"
  mkdir -p "$skills_dir" || error "Could not create ${skills_dir}."
  dest="${skills_dir}/${skill_name}"
  [[ -e "$dest" ]] && error "A skill named '${skill_name}' already exists at ${dest}; remove it first."
  cp -R "$local_path" "$dest" || error "Could not copy '${local_path}' to ${dest}."
  ok "Installed Hermes skill '${skill_name}' (${dest})"
  info "Hermes discovers skills natively — check 'hermes skills list', or restart
Hermes if it doesn't appear."
}

hermes_skill_list() {
  local skills_dir entry found=0
  skills_dir="$(hermes_skills_dir)"
  [[ -d "$skills_dir" ]] || { info "No Hermes skills installed yet (${skills_dir})."; return 0; }
  for entry in "$skills_dir"/*/; do
    [[ -d "$entry" ]] || continue
    found=1
    printf '  %s\n' "$(basename "$entry")"
  done
  [[ "$found" -eq 1 ]] || info "No Hermes skills installed yet (${skills_dir})."
}

hermes_skill_remove() {
  local name="$1" dest
  [[ -n "$name" ]] || error "Usage: ./install.sh skill remove <name>"
  validate_skill_name "$name" || error "Invalid skill name: ${name}"
  dest="$(hermes_skills_dir)/${name}"
  [[ -e "$dest" ]] || error "No skill named '${name}' at ${dest}."
  rm -rf -- "$dest"
  ok "Removed Hermes skill '${name}'"
}

# resolve_onboarding_model_hint -- the model name onboarding wires an agent to
# (before the HARNESS_LLM_MODEL override). With an external router the name
# belongs to that endpoint, so it is used exactly as given (minus any
# leading "org/"): sanitising it would break names such as "name:tag".
# With OVMS, HARNESS_HF_MODEL counts only if OVMS actually serves it under
# its on-disk name (model_dir_name); otherwise fall back to the one model
# OVMS has registered, else "default".
resolve_onboarding_model_hint() {
  local hint=""
  if [[ -n "${HARNESS_HF_MODEL:-}" ]]; then
    if [[ -n "${HARNESS_LLM_ROUTER_ENDPOINT:-}" ]]; then
      hint="${HARNESS_HF_MODEL##*/}"
    elif ovms_model_registered "$(model_dir_name "$HARNESS_HF_MODEL")"; then
      hint="$(model_dir_name "$HARNESS_HF_MODEL")"
    fi
  fi
  [[ -n "$hint" ]] || hint="$(ovms_sole_registered_model_name 2>/dev/null || true)"
  [[ -n "$hint" ]] || hint="default"
  printf '%s' "$hint"
}

# served_model_name -- the name the Router and every agent use: HARNESS_LLM_MODEL
# when set, else resolve_onboarding_model_hint. The Router matches it literally.
served_model_name() {
  printf '%s' "${HARNESS_LLM_MODEL:-$(resolve_onboarding_model_hint)}"
}

# announce_served_model_name -- the Router matches the requested model name
# literally, and the served name drops the Hugging Face org prefix, so a client
# configured with the --model value as typed gets "Unknown model".
announce_served_model_name() {
  local served
  served="$(served_model_name)"
  [[ -n "${HARNESS_HF_MODEL:-}" && "$served" != "$HARNESS_HF_MODEL" ]] || return 0
  info "Served model name is '${served}' (not '${HARNESS_HF_MODEL}'). Configure every client
with exactly '${served}'; the Inference Router rejects any other name."
}

# hermes_model_setting KEY -- value of KEY under the top-level 'model:' block of
# Hermes's config.yaml (empty if absent). Read-only awk, no YAML library needed.
hermes_model_setting() {
  local config
  config="$(hermes_config_path)"
  [[ -f "$config" ]] || return 0
  awk -v key="$1" '
    /^model:/ { in_model = 1; next }
    /^[^[:space:]#]/ { in_model = 0 }
    in_model && $1 == (key ":") {
      sub(/^[[:space:]]*[^:]+:[[:space:]]*/, "")
      sub(/[[:space:]]+#.*$/, "")
      gsub(/^["\047]|["\047]$/, "")
      print
      exit
    }' "$config" 2>/dev/null || true
}

# warn_if_hermes_model_mismatch ENDPOINT MODEL -- Hermes already pointed at this
# Router but with a different model name will fail every request.
warn_if_hermes_model_mismatch() {
  local endpoint="$1" model="$2" configured_model configured_url
  # 'default' is the unresolved fallback of resolve_onboarding_model_hint, not a served name.
  [[ "$model" != default ]] || return 0
  configured_url="$(hermes_model_setting base_url)"
  [[ "${configured_url%/}" == "${endpoint%/}" ]] || return 0
  configured_model="$(hermes_model_setting default)"
  [[ -n "$configured_model" && "$configured_model" != "$model" ]] || return 0
  warn "Hermes is configured with model '${configured_model}', but the Router serves '${model}',
so its requests will fail with 'Unknown model'. Fix it with:
  hermes config set model.default ${model}"
}

# run_agent_onboard — wires the installed agent to HARNESS_LLM_ENDPOINT and
# verifies it runs.
run_agent_onboard() {
  local agent endpoint cli_bin model_hint
  agent="$(resolve_installed_agent)"
  endpoint="${HARNESS_LLM_ENDPOINT:-$(harness_llm_endpoint)}"
  cli_bin="$(agent_cli_bin "$agent")" \
    || error "Unknown agent: '${agent}' (expected openclaw, deepagents-code, or hermes).
Check HARNESS_AGENT, or re-install with --harness <name>."

  # Precedence: an explicit --model/HARNESS_HF_MODEL, then the one model OVMS
  # has registered (a standalone `onboard` run), then HARNESS_LLM_MODEL over
  # both; see served_model_name. Must stay in sync with
  # ensure_inference_backend's ir_model_name.
  model_hint="$(served_model_name)"

  case "$agent" in
    openclaw)
      command_exists "$cli_bin" || error "openclaw CLI not found after install."
      if configure_openclaw_provider "$endpoint" "$model_hint"; then
        info "Smoke-testing OpenClaw against ${endpoint} (model: ovms/${model_hint})…"
        # The CLI can exit 0 with no output when the upstream call fails
        # after the HTTP 200 (e.g. a streaming error), so require output too.
        local openclaw_out=""
        if openclaw_out="$("$cli_bin" infer model run --prompt "Say hello." --model "ovms/${model_hint}" --thinking off --json 2>/dev/null)" \
          && [[ -n "${openclaw_out//[[:space:]]/}" ]]; then
          ok "OpenClaw smoke test passed"
        else
          warn "Smoke test failed — check that the model server at ${endpoint} is reachable and that
'${model_hint}' matches a model name registered with it."
        fi
      else
        warn "Could not configure OpenClaw's 'ovms' provider automatically. Configure it
manually instead: openclaw config set models.providers.ovms '{\"baseUrl\":\"${endpoint}\",
\"api\":\"openai-completions\",\"models\":[{\"id\":\"${model_hint}\", ...}]}' --strict-json --merge
(see github.com/openclaw/openclaw docs/gateway/config-tools/custom-providers.md)."
      fi
      ;;
    deepagents-code)
      command_exists "$cli_bin" || error "dcode not found after install."
      configure_dcode_provider "$endpoint" "$model_hint" || {
        info "Skipping the dcode smoke test: its config.toml was not updated (see the warning above)."
        return 0
      }
      info "Smoke-testing dcode against ${endpoint} (model: ${model_hint})…"
      # dcode starts a local LangGraph dev server and health-checks it over
      # plain HTTP. Behind a proxy that local check is routed through it and
      # rejected (403), so dcode times out after 60s. Neither that check nor the
      # OVMS call needs external access, so strip the proxy vars for this one
      # invocation.
      # dcode exits 0 even when its model call fails (it prints "[ERROR]"), so
      # the exit status alone can't be trusted.
      local dcode_log dcode_ok=1
      dcode_log="$(mktemp)"
      HARNESS_DCODE_API_KEY="${HARNESS_DCODE_API_KEY:-not-needed}" DEEPAGENTS_CODE_NO_UPDATE_CHECK=1 \
        env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy -u ALL_PROXY -u all_proxy \
        "$cli_bin" -n "Say hello." --model "openai:${model_hint}" 2>&1 | tee "$dcode_log" || dcode_ok=""
      grep -q '^\[ERROR\]' "$dcode_log" && dcode_ok=""
      rm -f "$dcode_log"
      [[ -n "$dcode_ok" ]] \
        || warn "Smoke test failed — check that the model server at ${endpoint} is reachable and that
'${model_hint}' matches a model name registered with it."
      info "To run dcode yourself, export HARNESS_DCODE_API_KEY=not-needed first (any non-empty value).
Behind a proxy, also run it as: env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY dcode …"
      ;;
    hermes)
      command_exists "$cli_bin" || warn "'${cli_bin}' was not found on PATH after install."
      info "Hermes is installed. Its own config lives at $(hermes_config_path).
Point it at ${endpoint} with:
  hermes config set model.provider custom
  hermes config set model.base_url ${endpoint}
  hermes config set model.default ${model_hint}
or choose 'Custom endpoint' in 'hermes model'. See github.com/NousResearch/hermes-agent for details."
      warn_if_hermes_model_mismatch "$endpoint" "$model_hint"
      ;;
    *) error "Unknown agent: $agent (expected openclaw, deepagents-code, or hermes)" ;;
  esac
}
