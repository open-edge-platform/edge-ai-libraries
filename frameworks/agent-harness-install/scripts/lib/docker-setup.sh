# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# shellcheck shell=bash
# Docker install + daemon/group readiness, with Intel GPU device passthrough.
# Intel GPUs need no CDI spec: render nodes under /dev/dri are passed
# straight through to containers via --device.

# Known-good SHA-256 for Docker's apt-repo signing key (identical bytes on
# both the ubuntu and debian download.docker.com endpoints as pinned here).
# Every docker-ce package apt installs afterwards is signature-verified
# against this key by apt itself.
_DOCKER_APT_GPG_KEY_SHA256="1500c1f56fa9e26b9b8f42452a553675796ade0807cdce11975eb98170b3a570"

# install_docker_via_apt_repo distro_id — sets up Docker's official signed
# apt repository per docs.docker.com/engine/install/{ubuntu,debian}/, so
# Docker's package signature (not just this one download) backs every
# docker-ce install/upgrade from here on.
install_docker_via_apt_repo() {
  local distro_id="$1"
  info "Installing Docker via its official signed apt repository (sudo required)…"
  sudo apt-get update -qq
  sudo apt-get install -y -qq ca-certificates curl
  sudo install -m 0755 -d /etc/apt/keyrings

  local key_tmp
  key_tmp="$(mktemp)"
  fetch_and_verify "https://download.docker.com/linux/${distro_id}/gpg" "$key_tmp" \
    "Docker apt GPG key" "$_DOCKER_APT_GPG_KEY_SHA256"
  sudo install -m 0644 "$key_tmp" /etc/apt/keyrings/docker.asc
  rm -f "$key_tmp"

  local codename arch
  # Read the target host's distro metadata, not the runner's.
  # shellcheck disable=SC1091
  codename="$(. /etc/os-release && printf '%s' "${UBUNTU_CODENAME:-$VERSION_CODENAME}")"
  arch="$(dpkg --print-architecture)"
  sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/${distro_id}
Suites: ${codename}
Components: stable
Architectures: ${arch}
Signed-By: /etc/apt/keyrings/docker.asc
EOF

  sudo apt-get update -qq
  sudo apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin \
    || error "Docker install via the signed apt repository failed."
}

# assert_proxy_env_well_formed -- a stray quote or whitespace in a proxy URL
# (e.g. ALL_PROXY='http://host:1080"') is copied into the Docker daemon config
# and every container, and makes agent HTTP clients refuse to start. Reports
# only the variable name, since proxy URLs can embed credentials.
assert_proxy_env_well_formed() {
  local var value
  for var in HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy; do
    value="${!var:-}"
    [[ -n "$value" ]] || continue
    case "$value" in
      *[[:space:][:cntrl:]\"\']*)
        error "\$${var} contains a quote, whitespace or control character, so it is not a valid proxy URL.
Fix it (for example export ${var}=\"http://host:port\" with matching quotes, or unset it) and re-run.
/etc/environment, ~/.bashrc and any script you sourced are the usual places it comes from." ;;
    esac
  done
}

# ensure_docker_daemon_proxy -- docker_proxy_env_args_into forwards the proxy
# into containers, but the Docker daemon itself needs it as a systemd drop-in
# to pull images; without it every uncached pull times out on a proxied
# network. Keeps the drop-in in sync both ways: no-op if unchanged, and removes
# a stale one if the proxy was unset since an earlier run.
ensure_docker_daemon_proxy() {
  command_exists systemctl || return 0
  # systemctl exists on hosts without a running systemd (WSL1, containers);
  # nothing to configure there, and daemon-reload would fail.
  [[ -d /run/systemd/system ]] || return 0
  local http_proxy_val="${HTTP_PROXY:-${http_proxy:-}}"
  local https_proxy_val="${HTTPS_PROXY:-${https_proxy:-}}"
  local no_proxy_val="${NO_PROXY:-${no_proxy:-}}"
  local conf_dir="/etc/systemd/system/docker.service.d"
  local conf_file="${conf_dir}/http-proxy.conf"
  local marker="# Managed by agent-harness-install"

  if [[ -z "${http_proxy_val}${https_proxy_val}" ]]; then
    [[ -f "$conf_file" ]] || return 0
    # Only remove a drop-in this installer wrote, never someone else's.
    authorize_sudo || return 0
    _docker_proxy_dropin_is_ours "$conf_file" "$marker" || return 0
    info "No proxy set in this shell; removing the Docker daemon's previously configured proxy…"
    sudo rm -f "$conf_file"
    _restart_docker_daemon_for_proxy
    return 0
  fi

  # The values are written inside a double-quoted systemd Environment=
  # assignment, so a quote/backslash/newline would break out of it, and
  # systemd expands % specifiers there (a literal % must be written %%).
  local v
  for v in "$http_proxy_val" "$https_proxy_val" "$no_proxy_val"; do
    case "$v" in
      *'"'* | *\\* | *$'\n'*)
        warn "Skipping Docker daemon proxy setup: a proxy variable contains a quote, backslash, or newline."
        return 0 ;;
    esac
  done
  http_proxy_val="${http_proxy_val//%/%%}"
  https_proxy_val="${https_proxy_val//%/%%}"
  no_proxy_val="${no_proxy_val//%/%%}"

  local tmp
  tmp="$(mktemp)"
  {
    echo "$marker"
    echo "[Service]"
    [[ -z "$http_proxy_val" ]] || printf 'Environment="HTTP_PROXY=%s"\n' "$http_proxy_val"
    [[ -z "$https_proxy_val" ]] || printf 'Environment="HTTPS_PROXY=%s"\n' "$https_proxy_val"
    [[ -z "$no_proxy_val" ]] || printf 'Environment="NO_PROXY=%s"\n' "$no_proxy_val"
  } >"$tmp"

  # The drop-in is root-only (0600, may embed proxy credentials), so even the
  # unchanged-check needs sudo. Without sudo this is best-effort: Docker may
  # already be fine, so don't abort the install.
  if ! authorize_sudo; then
    rm -f "$tmp"
    warn "No sudo available; not configuring the Docker daemon's proxy. If image
pulls fail, configure it yourself (${conf_file})."
    return 0
  fi
  if sudo test -f "$conf_file"; then
    if ! _docker_proxy_dropin_is_ours "$conf_file" "$marker"; then
      rm -f "$tmp"
      warn "${conf_file} exists and was not created by this installer; leaving it as is."
      return 0
    fi
    if sudo cmp -s "$tmp" "$conf_file"; then
      rm -f "$tmp"
      return 0
    fi
  fi
  info "Configuring the Docker daemon's own proxy (for pulling images) from this shell's HTTP_PROXY/HTTPS_PROXY…"
  sudo mkdir -p "$conf_dir"
  sudo install -m 600 -o root -g root "$tmp" "$conf_file"
  rm -f "$tmp"
  _restart_docker_daemon_for_proxy
}

# _docker_proxy_dropin_is_ours FILE MARKER -- true only if FILE carries MARKER;
# an unmarked drop-in is never touched. Requires sudo (the file is root-only).
_docker_proxy_dropin_is_ours() {
  local file="$1" marker="$2"
  sudo grep -qxF "$marker" "$file" 2>/dev/null
}

# _restart_docker_daemon_for_proxy -- applies a changed proxy drop-in.
# Restarting dockerd stops running containers unless live-restore is on
# (--restart policies bring most back), so say so before doing it.
_restart_docker_daemon_for_proxy() {
  sudo systemctl daemon-reload
  if command_exists docker && [[ -n "$(docker ps -q 2>/dev/null)" ]]; then
    warn "Restarting the Docker daemon to apply the proxy change; running containers
will be restarted (those with a --restart policy come back automatically)."
  fi
  sudo systemctl restart docker 2>/dev/null || true
}

# docker_apt_distro — prints the distro whose Docker apt repo applies (ubuntu
# or debian), or nothing. Ubuntu derivatives (Mint, Pop!_OS) qualify through
# the UBUNTU_CODENAME the repo setup reads.
docker_apt_distro() {
  local os_release="${HARNESS_OS_RELEASE_FILE:-/etc/os-release}"
  if [[ ! -r "$os_release" ]]; then return 0; fi
  # shellcheck disable=SC1090
  ( . "$os_release"
    case "${ID:-}" in
      ubuntu | debian) printf '%s' "$ID" ;;
      *) if [[ " ${ID_LIKE:-} " == *" ubuntu "* && -n "${UBUNTU_CODENAME:-}" ]]; then printf ubuntu; fi ;;
    esac )
}

ensure_docker() {
  ensure_docker_daemon_proxy

  if docker info >/dev/null 2>&1; then
    return 0
  fi

  if ! command_exists docker; then
    info "Docker is not installed."
    local distro_id=""
    if command_exists apt-get; then distro_id="$(docker_apt_distro)"; fi
    case "$distro_id" in
      ubuntu | debian) install_docker_via_apt_repo "$distro_id" ;;
      *) error "Docker is not installed, and this installer can install it only on Ubuntu, Debian or an Ubuntu-based distribution.
Install Docker yourself, then re-run." ;;
    esac
  fi

  if command_exists systemctl && ! systemctl is-active --quiet docker 2>/dev/null; then
    info "Starting the Docker daemon."
    sudo systemctl enable --now docker 2>/dev/null || true
  fi

  if [[ "$(id -u)" -eq 0 ]]; then
    docker info >/dev/null 2>&1 || error "Docker is installed but not reachable."
    return 0
  fi

  local current_user
  current_user="$(id -un)"
  if ! id -nG "$current_user" 2>/dev/null | tr ' ' '\n' | grep -qx docker; then
    info "Adding '$current_user' to the docker group (sudo required)."
    warn "Docker group membership grants root-equivalent control of this host —
grant it only on trusted single-user machines."
    sudo usermod -aG docker "$current_user"
  fi

  docker info >/dev/null 2>&1 && return 0
  # Not reachable yet: either stale group credentials in this process, or a
  # real problem. ensure_docker_group_active (called next by every entry point)
  # tells them apart and re-execs under the new group for the former; a real
  # problem surfaces as this same error on the retry.
  return 2
}

# ensure_docker_group_active script_path [args...] -- call right after
# ensure_docker from every entry point (startup.sh, scripts/install.sh) with
# that script's own $0 and original "$@". If Docker is unreachable only because
# this process's group credentials predate a docker-group membership already
# granted, restarts script_path under the new group, with no new login needed.
# A genuine Docker problem is left to the caller's own `docker info` check.
# HARNESS_DOCKER_GROUP_REEXEC_DONE prevents a re-exec loop.
ensure_docker_group_active() {
  [[ -z "${SKIP_DOCKER:-}" ]] || return 0
  local script_path="$1"
  shift
  local docker_err
  docker_err="$(docker info 2>&1 >/dev/null)" && return 0
  # Only a permission error means stale group credentials; a stopped daemon
  # or a missing binary won't be fixed by re-running under the group.
  [[ "$docker_err" == *"permission denied"* ]] || return 0
  id -nG "$(id -un)" 2>/dev/null | tr ' ' '\n' | grep -qx docker || return 0
  [[ "${HARNESS_DOCKER_GROUP_REEXEC_DONE:-}" != "1" ]] || return 0

  info "Docker group membership was just granted -- restarting under the new group
instead of requiring a new terminal…"
  if command_exists sg; then
    HARNESS_DOCKER_GROUP_REEXEC_DONE=1 exec sg docker -c "$(printf '%q ' bash "$script_path" "$@")"
  fi
  # sg may be missing (even where usermod/sudo are present). `sudo -u <self>`
  # re-initializes the supplementary groups from /etc/group like a new login.
  # -E is needed because sudo resets the environment; a policy blocking -E
  # would be unusual, since this installer already needs unrestricted sudo.
  if command_exists sudo; then
    # sudo's secure_path would otherwise replace PATH, losing nvm/~/.local/bin
    # entries; re-pass it explicitly through env.
    HARNESS_DOCKER_GROUP_REEXEC_DONE=1 exec sudo -E -u "$(id -un)" -- env "PATH=$PATH" bash "$script_path" "$@"
  fi

  warn "Docker group membership was just granted but isn't active in this shell,
and neither 'sg' nor 'sudo' are available here to refresh it automatically."
  warn "Run: newgrp docker   (or log out and back in), then re-run this installer."
  exit 2
}

# Prints the Intel-vendor render nodes, one per line (never card nodes:
# containers need only render access). Cross-references /sys/class/drm's PCI
# vendor so another vendor's render node is never passed to a container.
intel_render_nodes() {
  local drm_dir vendor node
  for drm_dir in /sys/class/drm/renderD*; do
    [[ -e "${drm_dir}/device/vendor" ]] || continue
    vendor="$(cat "${drm_dir}/device/vendor" 2>/dev/null || true)"
    [[ "$vendor" == "0x${INTEL_PCI_VENDOR_ID}" ]] || continue
    node="/dev/dri/renderD${drm_dir##*/renderD}"
    [[ -e "$node" ]] || continue
    printf '%s\n' "$node"
  done
}

# Prints the --device args for the Intel render nodes.
intel_gpu_docker_device_args() {
  local node
  while IFS= read -r node; do
    printf ' --device=%s' "$node"
  done < <(intel_render_nodes)
}

# Prints --group-add=<gid> for each Intel render node's owning group
# (deduplicated), to pair with intel_gpu_docker_device_args. --device grants
# only the node; the kernel still checks its group bits (typically root:render,
# 660) against the container's uid/gid. OVMS's docs require --group-add too:
# the image's fixed uid 5000 does not share the host's render GID.
intel_gpu_docker_group_add_args() {
  local node gid seen=" "
  while IFS= read -r node; do
    gid="$(stat -c '%g' "$node" 2>/dev/null || true)"
    [[ -n "$gid" ]] || continue
    case "$seen" in *" ${gid} "*) continue ;; esac
    seen="${seen}${gid} "
    printf ' --group-add=%s' "$gid"
  done < <(intel_render_nodes)
}

# docker_container_exists NAME -- exits the installer, rather than reporting
# the container as absent, when Docker cannot be queried (denied, daemon down).
docker_container_exists() {
  local names
  names="$(docker container ls -a --format '{{.Names}}')" \
    || error "Cannot inspect Docker containers (is the daemon running, and are you in the docker group?)."
  grep -Fxq -- "$1" <<<"$names"
}

# docker_proxy_env_args_into arr_name -- appends -e KEY=VALUE docker args for
# any set proxy env var to the named array (nameref). Docker does not forward
# the host's proxy environment into containers, so without this an OVMS/Router
# container behind a proxy can't reach the network.
docker_proxy_env_args_into() {
  local -n _docker_proxy_target="$1"
  local var
  for var in HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY http_proxy https_proxy all_proxy no_proxy; do
    # Not `[[ ]] && ...`: its status 1 for an unset last var would abort callers under set -e.
    if [[ -n "${!var:-}" ]]; then
      _docker_proxy_target+=(-e "${var}=${!var}")
    fi
  done
}
