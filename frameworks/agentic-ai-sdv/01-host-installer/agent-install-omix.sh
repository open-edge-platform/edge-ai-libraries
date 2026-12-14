#!/bin/bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# dash/sh do not support "set -o pipefail"; re-exec with bash if needed.
case "${BASH_VERSION:-}" in
'') exec /bin/bash "$0" "$@" ;;
esac

# Host prep for Intel OMIX / XPU on Ubuntu 24.04 LTS and later (including 26.04).
# Target: x86_64 with Intel discrete or integrated GPUs (set INTEL_APT_ARCH=arm64 on aarch64).
# Supports current and future Intel GPUs under the xe/i915 kernel driver (Arc Pro B-series,
# Battlemage, CRI, and later GPU generations) via native intel-omix + container passthrough.
#
# Installs by default: native host intel-omix (Intel Open Middleware Xe apt bundle),
# podman, linux-firmware, and /dev/dri group access. GPU compute inside containers still
# uses the image stack; the host OMIX install is for baremetal / future host-side use.
# Container minimum on the host remains: kernel xe/i915 + /dev/dri + podman.
#
# Goal: "OMIX container ready" plus host intel-omix installed. Verifies kernel driver,
# /dev/dri render node, podman, group access, and prints podman run flags for GPU images.
#
# Intel OMIX install guide: https://dgpu-docs.intel.com/installation-guides/installing-omix.html
#
# Usage (must run under bash — not "sh agent-install-omix.sh"), from 01-host-installer/:
#   sudo ./agent-install-omix.sh
#   sudo bash ./agent-install-omix.sh
#   sudo FORCE=0 ./agent-install-omix.sh   # skip stamped steps if already done
# Optional: sudo install -m 0755 ./agent-install-omix.sh /opt/agent/
#
# Optional env (defaults):
#   INSTALL_NATIVE_OMIX=1          # apt install intel-omix on Ubuntu 24.04+ (set 0 for container-only host)
#   INTEL_OMIX_REPO_VERSION=0.3    # intel-omix repo path segment on repositories.intel.com/gpu
#   INSTALL_INTEL_OMIX_DEV=0       # also install intel-omix-dev
#   INSTALL_HOST_INTEL_UMD=0       # legacy unified-repo libze* (jammy or INSTALL_NATIVE_OMIX=0 only)
#   INSTALL_INTEL_GPU_REPO=1       # legacy unified repo when INSTALL_NATIVE_OMIX=0
#   INTEL_GPU_REPO_COMPONENT=unified  # Intel GPU repo component (unified | client)
#   INTEL_ALLOW_LEGACY_JAMMY=0     # on 22.04, allow legacy unified repo + UMD when OMIX is skipped
#   INTEL_UBUNTU_CODENAME=         # override VERSION_CODENAME for Intel apt URLs
#   SETUP_RENDER_GROUP=1           # add the invoking (SUDO_USER) user to render/video for /dev/dri
#   RENDER_GROUP_USER=<SUDO_USER>  # override which user gets added to render/video
#   SETUP_PODMAN_UNQUALIFIED_REGISTRIES=1  # docker.io short-name resolution for podman / podman-docker
#   VERIFY_OMIX_READY=1            # after install, verify host can run an OMIX/XPU container
#   OMIX_READY_STRICT=0            # 1 = exit non-zero if the readiness check finds a blocker
#   FORCE_GPU_OFFLINE_BUNDLE_REINSTALL=0  # 1 = reinstall GPU offline bundle (aliases: FORCE_PLATFORM_BUNDLE_REINSTALL, FORCE_BMG_REINSTALL)
#   INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS= # extra PCI dev IDs for offline bundle match, e.g. future CRI
#   INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS_OVERRIDE=0  # 1 = use only env IDs, not built-in defaults
#   AGENT_INSTALL_PROXY_MODE=auto   # auto | on | off — see configure_network_proxy
#   AGENT_INSTALL_HTTP_PROXY=http://proxy-dmz.intel.com:911
#   AGENT_INSTALL_HTTPS_PROXY=http://proxy-dmz.intel.com:912
#   AGENT_INSTALL_APT_ONLY=1         # only apt-get install PACKAGES (no Intel/bundle stamps); used by install.sh
#
# Rerunnable: apt-get update/install every run; stamped custom steps every run (FORCE=1 default).
# Set FORCE=0 to skip completed stamp steps. Requires: network, root, writable apt/dpkg.

set -euo pipefail

readonly SCRIPT_NAME="${0##*/}"
readonly SCRIPT_REV="2026-10-28-pasta-apparmor-v12"
readonly LOG_TAG="agent-install-omix"
readonly STAMP_DIR="/var/lib/agent-install-omix/done"
readonly LOG_FILE="/var/log/agent-install-omix.log"

readonly INTEL_APT_ARCH="${INTEL_APT_ARCH:-amd64}"

INSTALL_NATIVE_OMIX="${INSTALL_NATIVE_OMIX:-1}"
INTEL_OMIX_REPO_VERSION="${INTEL_OMIX_REPO_VERSION:-0.3}"
INSTALL_INTEL_OMIX_DEV="${INSTALL_INTEL_OMIX_DEV:-0}"
INTEL_ALLOW_LEGACY_JAMMY="${INTEL_ALLOW_LEGACY_JAMMY:-0}"

# Legacy unified-repo UMD (libze1, …). Default off; native intel-omix supersedes on Ubuntu 24.04+.
INSTALL_HOST_INTEL_UMD_EXPLICIT="${INSTALL_HOST_INTEL_UMD+1}"
INSTALL_HOST_INTEL_UMD="${INSTALL_HOST_INTEL_UMD:-0}"
INSTALL_INTEL_GPU_REPO="${INSTALL_INTEL_GPU_REPO:-1}"
readonly INTEL_GPU_REPO_COMPONENT="${INTEL_GPU_REPO_COMPONENT:-unified}"

NATIVE_OMIX_INSTALLED=0
REBOOT_RECOMMENDED=0

# Add the invoking user to render/video so containers/tools can reach /dev/dri.
SETUP_RENDER_GROUP="${SETUP_RENDER_GROUP:-1}"
RENDER_GROUP_USER="${RENDER_GROUP_USER:-${SUDO_USER:-}}"
# Podman does not default short names (e.g. intel/…) to Docker Hub; podman-docker needs this for deploy.sh pulls.
SETUP_PODMAN_UNQUALIFIED_REGISTRIES="${SETUP_PODMAN_UNQUALIFIED_REGISTRIES:-1}"
readonly PODMAN_REGISTRIES_DROPIN="/etc/containers/registries.conf.d/000-agent-install-omix-docker-io.conf"

# After install, verify the host can actually run an Intel OMIX/XPU container
# (kernel GPU driver bound, /dev/dri render node present, podman usable, group access).
VERIFY_OMIX_READY="${VERIFY_OMIX_READY:-1}"
# Set 1 to hard-fail (exit 1) when the readiness check finds a blocker; default warns only.
OMIX_READY_STRICT="${OMIX_READY_STRICT:-0}"

AGENT_INSTALL_PROXY_MODE="${AGENT_INSTALL_PROXY_MODE:-auto}"
AGENT_INSTALL_HTTP_PROXY="${AGENT_INSTALL_HTTP_PROXY:-http://proxy-dmz.intel.com:911}"
AGENT_INSTALL_HTTPS_PROXY="${AGENT_INSTALL_HTTPS_PROXY:-http://proxy-dmz.intel.com:912}"
AGENT_INSTALL_NO_PROXY="${AGENT_INSTALL_NO_PROXY:-}"
AGENT_INSTALL_PROXY_PROBE_URL="${AGENT_INSTALL_PROXY_PROBE_URL:-https://repositories.intel.com/gpu/intel-graphics.key}"

# Optional Intel GPU offline bundle (vendor benchmark stack; archive name retains "bmg").
# When PCI device ID matches: always stage tools/scripts for Tier 0 baseline (Ubuntu 24.04+).
# Run installer.sh (.debs) only on Ubuntu 24.04.3/24.04.4; newer releases use intel-omix + staged tools.
# Extend matching for future silicon (e.g. CRI) via INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS.
OFFLINE_INSTALLER_URL="${OFFLINE_INSTALLER_URL:-https://cdrdv2.intel.com/v1/dl/getContent/919991/919992?filename=multi-arc-bmg-offline-installer-26.18.8.2-combo.tar.xz}"
OFFLINE_INSTALLER_ROOT="${OFFLINE_INSTALLER_ROOT:-/opt/intel/multi-arc-bmg-offline-installer}"
OFFLINE_INSTALLER_ARCHIVE_CACHE="${OFFLINE_INSTALLER_ARCHIVE_CACHE:-/tmp/agent-install-omix-cache}"
OFFLINE_INSTALLER_ARCHIVE_REFRESH="${OFFLINE_INSTALLER_ARCHIVE_REFRESH:-0}"
OFFLINE_INSTALLER_CHECKSUM="${OFFLINE_INSTALLER_CHECKSUM:-}"
# GPU_OFFLINE_BENCHMARK_PAYLOAD: download/extract tarball (Tier 0 tools/scripts) when GPU PCI matches.
# GPU_OFFLINE_BUNDLE_DETECTED: additionally run installer.sh (24.04.3/24.04.4 .debs only).
GPU_OFFLINE_BENCHMARK_PAYLOAD=0
GPU_OFFLINE_BUNDLE_DETECTED=0
FORCE_GPU_OFFLINE_BUNDLE_REINSTALL="${FORCE_GPU_OFFLINE_BUNDLE_REINSTALL:-${FORCE_PLATFORM_BUNDLE_REINSTALL:-${FORCE_BMG_REINSTALL:-0}}}"
# Built-in PCI device IDs for GPUs the current offline bundle targets (8086:xxxx).
readonly DEFAULT_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS=("e211" "e223")
INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS="${INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS:-${INTEL_PLATFORM_GPU_PCI_DEVICE_IDS:-}}"
INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS_OVERRIDE="${INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS_OVERRIDE:-${INTEL_PLATFORM_GPU_PCI_DEVICE_IDS_OVERRIDE:-0}}"
# Ubuntu point releases the offline bundle ships packages for.
readonly GPU_OFFLINE_BUNDLE_SUPPORTED_UBUNTU_VERSIONS=("24.04.3" "24.04.4")

PACKAGES=(
	ca-certificates
	curl
	wget
	gnupg
	apt-transport-https

	git
	jq
	yq

	# Keeps `hermes gateway run` alive in a background session (see
	# 06-demo-retailer/lib/stack-common.sh gateway_up and 03-benchmarking).
	tmux

	podman
	podman-docker
	# Compose provider for the EdgeMart demo stack. deploy.sh / compose_bin()
	# prefer podman-compose on podman-docker hosts (see install.sh doctor check).
	podman-compose
	uidmap
	slirp4netns
	passt
	fuse-overlayfs
	# netavark's DNS helper for container name resolution (backend -> postgres/
	# mqtt on the compose network). A podman "Recommends", so --no-install-
	# recommends skips it; without it podman warns "aardvark-dns binary not found".
	aardvark-dns

	# Host GPU firmware for the kernel xe/i915 driver (GuC/HuC/DMC); required for
	# the container to reach a working /dev/dri render node.
	linux-firmware

	# for E2E Agent Benchmarking
	tesseract-ocr
	# Generic venv support for the distro's default python3 (pulls the matching
	# python3.X-venv). The 03-benchmarking harness builds its .venv with `python3`,
	# so this avoids pinning a specific python3.X-venv package per Ubuntu release.
	python3-venv

)

# Host-side Intel Level Zero UMD; appended only when INSTALL_HOST_INTEL_UMD=1.
INTEL_UMD_PACKAGES=(
	libze1
	libze-intel-gpu1
	xpu-smi
)

log() {
	echo "[${LOG_TAG}] $(date -u +%Y-%m-%dT%H:%M:%SZ) $*" | tee -a "${LOG_FILE}" >&2
}

require_root() {
	if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
		echo "${SCRIPT_NAME}: run as root (e.g. sudo ${SCRIPT_NAME})" >&2
		exit 1
	fi
}

proxy_env_already_set() {
	[[ -n "${http_proxy:-${HTTP_PROXY:-}}" || -n "${https_proxy:-${HTTPS_PROXY:-}}" ]]
}

sync_proxy_env_from_existing() {
	local h="${http_proxy:-${HTTP_PROXY:-}}"
	local s="${https_proxy:-${HTTPS_PROXY:-}}"
	local n="${no_proxy:-${NO_PROXY:-}}"

	if [[ -n "${h}" ]]; then
		export http_proxy="${h}" HTTP_PROXY="${h}"
	fi
	if [[ -n "${s}" ]]; then
		export https_proxy="${s}" HTTPS_PROXY="${s}"
	fi
	if [[ -n "${n}" ]]; then
		export no_proxy="${n}" NO_PROXY="${n}"
	fi
}

apply_agent_install_default_proxy() {
	export http_proxy="${AGENT_INSTALL_HTTP_PROXY}"
	export https_proxy="${AGENT_INSTALL_HTTPS_PROXY}"
	export HTTP_PROXY="${http_proxy}"
	export HTTPS_PROXY="${https_proxy}"
	if [[ -n "${AGENT_INSTALL_NO_PROXY}" ]]; then
		export no_proxy="${AGENT_INSTALL_NO_PROXY}"
		export NO_PROXY="${no_proxy}"
	fi
}

network_https_reachable() {
	local url="$1"
	local direct="$2"

	if ! command -v curl >/dev/null 2>&1; then
		return 0
	fi
	if [[ "${direct}" == "1" ]]; then
		curl -fsSL --connect-timeout 8 --max-time 20 --noproxy '*' -o /dev/null "${url}" 2>/dev/null
	else
		curl -fsSL --connect-timeout 8 --max-time 20 -o /dev/null "${url}" 2>/dev/null
	fi
}

configure_network_proxy() {
	local mode="${AGENT_INSTALL_PROXY_MODE}"
	local probe="${AGENT_INSTALL_PROXY_PROBE_URL}"

	sync_proxy_env_from_existing
	if proxy_env_already_set; then
		log "Network proxy: using existing env (http_proxy=${http_proxy:-<unset>}, https_proxy=${https_proxy:-<unset>})"
		return 0
	fi

	case "${mode}" in
	off)
		log "Network proxy: AGENT_INSTALL_PROXY_MODE=off (not setting http_proxy/https_proxy)"
		return 0
		;;
	on)
		apply_agent_install_default_proxy
		log "Network proxy: mode=on — set http_proxy=${http_proxy}, https_proxy=${https_proxy}"
		return 0
		;;
	auto)
		;;
	*)
		log "WARN: unknown AGENT_INSTALL_PROXY_MODE=${mode}; treating as auto"
		;;
	esac

	if network_https_reachable "${probe}" "1"; then
		log "Network proxy: direct HTTPS OK; not setting proxy (AGENT_INSTALL_PROXY_MODE=auto)"
		return 0
	fi

	if ! command -v curl >/dev/null 2>&1; then
		log "Network proxy: curl unavailable for probe; not auto-setting proxy"
		return 0
	fi

	log "Network proxy: direct probe failed for ${probe}; trying default Intel DMZ proxy"
	apply_agent_install_default_proxy
	if network_https_reachable "${probe}" "0"; then
		log "Network proxy: using defaults (http_proxy=${http_proxy}, https_proxy=${https_proxy})"
		return 0
	fi

	log "WARN: HTTPS still failing via default proxy; unsetting auto-proxy (set http_proxy/https_proxy manually)"
	unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY no_proxy NO_PROXY
}

get_os_version_id() {
	# shellcheck disable=SC1091
	source /etc/os-release
	echo "${VERSION_ID:-}"
}

get_os_version_codename() {
	if [[ -n "${INTEL_UBUNTU_CODENAME:-}" ]]; then
		echo "${INTEL_UBUNTU_CODENAME}"
		return 0
	fi
	# shellcheck disable=SC1091
	source /etc/os-release
	echo "${VERSION_CODENAME:-}"
}

ubuntu_version_ge_2404() {
	local ver_id
	ver_id="$(get_os_version_id)"
	[[ -n "${ver_id}" ]] && dpkg --compare-versions "${ver_id}" ge "24.04" 2>/dev/null
}

# Intel online repo / OMIX: Ubuntu 24.04+ or jammy with INTEL_ALLOW_LEGACY_JAMMY=1.
intel_online_stack_supported() {
	if ubuntu_version_ge_2404; then
		return 0
	fi
	if [[ "${INTEL_ALLOW_LEGACY_JAMMY:-0}" == "1" ]]; then
		[[ "$(get_os_version_codename)" == "jammy" ]] && return 0
	fi
	return 1
}

detect_intel_gpu_codename() {
	local cn
	cn="$(get_os_version_codename)"
	[[ -n "${cn}" ]] || return 1
	echo "${cn}"
}

intel_apt_list_path() {
	local codename="$1"
	echo "/etc/apt/sources.list.d/intel-gpu-${codename}.list"
}

install_intel_graphics_gpg_key() {
	install -d -m 0755 /usr/share/keyrings
	curl -fsSL https://repositories.intel.com/gpu/intel-graphics.key \
		| gpg --batch --yes --dearmor -o /usr/share/keyrings/intel-graphics.gpg
}

# repo_kind: omix | unified
intel_apt_sources_ok() {
	local repo_kind="$1"
	local codename suite_grep list_path

	codename="$(detect_intel_gpu_codename)" || return 1
	list_path="$(intel_apt_list_path "${codename}")"
	[[ -f "${list_path}" ]] || return 1

	case "${repo_kind}" in
	omix)
		suite_grep="gpu/ubuntu ${codename}/intel-omix/${INTEL_OMIX_REPO_VERSION} unified"
		;;
	unified)
		suite_grep="gpu/ubuntu ${codename} ${INTEL_GPU_REPO_COMPONENT}"
		;;
	*)
		return 1
		;;
	esac
	grep -qF "${suite_grep}" "${list_path}" || return 1
	return 0
}

write_intel_apt_source() {
	local repo_kind="$1"
	local codename deb_suite list_path

	codename="$(detect_intel_gpu_codename)" || return 1
	list_path="$(intel_apt_list_path "${codename}")"
	install_intel_graphics_gpg_key

	case "${repo_kind}" in
	omix)
		deb_suite="${codename}/intel-omix/${INTEL_OMIX_REPO_VERSION}"
		;;
	unified)
		deb_suite="${codename}"
		;;
	*)
		log "ERROR: unknown Intel repo kind ${repo_kind}"
		return 1
		;;
	esac

	# Drop legacy single-file list if present.
	rm -f /etc/apt/sources.list.d/intel-gpu.list

	cat >"${list_path}" <<EOF
deb [arch=${INTEL_APT_ARCH} signed-by=/usr/share/keyrings/intel-graphics.gpg] https://repositories.intel.com/gpu/ubuntu ${deb_suite} ${INTEL_GPU_REPO_COMPONENT}
EOF
	log "Intel apt: wrote ${list_path} (${repo_kind}, codename=${codename})"
}

warn_intel_package_conflicts() {
	local found=0
	if grep -rsnH intel /etc/apt/sources.list.d/*.list 2>/dev/null \
		| grep -vF "repositories.intel.com/gpu" | grep -qi intel; then
		log "WARN: other Intel apt sources detected — may conflict with intel-omix (see Intel OMIX install guide)"
		found=1
	fi
	if apt list --installed 2>/dev/null | grep -Eiq "intel|igc|igsc|metee|xpu|level-zero"; then
		log "WARN: existing Intel GPU packages installed — mixed stacks can cause apt conflicts"
		found=1
	fi
	if [[ "${found}" -eq 1 && "${OMIX_READY_STRICT}" == "1" ]]; then
		log "ERROR: OMIX_READY_STRICT=1 and Intel package/source conflicts suspected"
		exit 1
	fi
}

apply_intel_install_defaults() {
	if [[ "${INSTALL_NATIVE_OMIX}" == "1" ]] && ubuntu_version_ge_2404; then
		if [[ -z "${INSTALL_HOST_INTEL_UMD_EXPLICIT}" ]]; then
			INSTALL_HOST_INTEL_UMD=0
		fi
	fi
}

run_once_step_native_intel_omix() {
	local stamp="${STAMP_DIR}/native-intel-omix-v1"
	local codename omix_pkgs=()

	if [[ "${INSTALL_NATIVE_OMIX}" != "1" ]]; then
		return 0
	fi

	if ! ubuntu_version_ge_2404; then
		if [[ "$(get_os_version_codename)" == "jammy" ]]; then
			log "Native intel-omix: skipped on 22.04 (not in Intel OMIX 0.3 matrix); set INSTALL_NATIVE_OMIX=0 and INTEL_ALLOW_LEGACY_JAMMY=1 for legacy unified repo"
		else
			log "Native intel-omix: skipped (need Ubuntu 24.04+; VERSION_ID=$(get_os_version_id))"
		fi
		if [[ "${OMIX_READY_STRICT}" == "1" ]]; then
			log "ERROR: OMIX_READY_STRICT=1 and native OMIX not applicable on this OS"
			exit 1
		fi
		return 0
	fi

	if [[ "${INSTALL_INTEL_GPU_REPO}" != "1" ]]; then
		log "INSTALL_INTEL_GPU_REPO=0 — skipping native intel-omix apt repo"
		return 0
	fi

	codename="$(detect_intel_gpu_codename || true)"
	if [[ -z "${codename}" ]]; then
		log "WARN: VERSION_CODENAME unset — cannot configure intel-omix repo"
		return 0
	fi

	warn_intel_package_conflicts

	if [[ -f "${stamp}" && "${FORCE:-1}" != "1" ]] && intel_apt_sources_ok omix; then
		log "Skip step 'native-intel-omix-v1' (repo OK; set FORCE=1 to refresh)"
		if dpkg-query -W -f='${Status}' intel-omix 2>/dev/null | grep -q "install ok installed"; then
			NATIVE_OMIX_INSTALLED=1
		fi
		return 0
	fi

	log "Step 'native-intel-omix-v1' start (intel-omix/${INTEL_OMIX_REPO_VERSION} on ${codename})"
	write_intel_apt_source omix

	export DEBIAN_FRONTEND=noninteractive
	export DEBCONF_NONINTERACTIVE_SEEN=true
	apt-get update -y
	omix_pkgs=(intel-omix)
	if [[ "${INSTALL_INTEL_OMIX_DEV}" == "1" ]]; then
		omix_pkgs+=(intel-omix-dev)
	fi
	apt-get install -y --no-install-recommends "${omix_pkgs[@]}"

	touch "${stamp}"
	NATIVE_OMIX_INSTALLED=1
	REBOOT_RECOMMENDED=1
	log "Step 'native-intel-omix-v1' ok — reboot recommended to activate kernel/driver components (Intel OMIX guide)"
}

run_once_step_legacy_unified_repo() {
	local stamp="${STAMP_DIR}/intel-gpu-apt-unified-v1"
	local codename

	if [[ "${INSTALL_NATIVE_OMIX}" == "1" ]] && ubuntu_version_ge_2404; then
		return 0
	fi

	if [[ "${INSTALL_INTEL_GPU_REPO}" != "1" ]]; then
		log "INSTALL_INTEL_GPU_REPO=0 — skipping legacy Intel GPU unified apt repo"
		return 0
	fi

	if ! intel_online_stack_supported; then
		log "WARN: Intel online GPU repo skipped (need Ubuntu 24.04+, or 22.04 with INTEL_ALLOW_LEGACY_JAMMY=1)"
		if [[ "${OMIX_READY_STRICT}" == "1" && "${INSTALL_HOST_INTEL_UMD}" == "1" ]]; then
			log "ERROR: OMIX_READY_STRICT=1 and legacy Intel repo unavailable on this OS"
			exit 1
		fi
		return 0
	fi

	codename="$(detect_intel_gpu_codename || true)"
	if [[ -z "${codename}" ]]; then
		log "WARN: could not determine VERSION_CODENAME; skipping legacy unified Intel GPU repo"
		return 0
	fi

	log "Intel GPU legacy unified repo: repositories.intel.com/gpu/ubuntu ${codename} ${INTEL_GPU_REPO_COMPONENT}"

	if [[ -f "${stamp}" && "${FORCE:-1}" != "1" ]] && intel_apt_sources_ok unified; then
		log "Skip step 'intel-gpu-apt-unified-v1' (repo OK)"
		return 0
	fi

	log "Step 'intel-gpu-apt-unified-v1' start"
	write_intel_apt_source unified
	touch "${stamp}"
	log "Step 'intel-gpu-apt-unified-v1' ok"
}

run_once_step_intel_online() {
	run_once_step_native_intel_omix
	run_once_step_legacy_unified_repo
}

RESOLVED_PACKAGES=()

install_apt_packages() {
	export DEBIAN_FRONTEND=noninteractive
	export DEBCONF_NONINTERACTIVE_SEEN=true

	RESOLVED_PACKAGES=()
	local pkg
	local want_packages=("${PACKAGES[@]}")

	log "apt-get update (base packages)"
	apt-get update -y

	for pkg in "${want_packages[@]}"; do
		if apt-cache show "${pkg}" >/dev/null 2>&1; then
			RESOLVED_PACKAGES+=("${pkg}")
		else
			log "WARN: skipping unavailable package ${pkg}"
		fi
	done

	if [[ ${#RESOLVED_PACKAGES[@]} -eq 0 ]]; then
		log "ERROR: no installable packages resolved from PACKAGES list"
		exit 1
	fi

	log "apt-get install base (${#RESOLVED_PACKAGES[@]} packages)"
	apt-get install -y --no-install-recommends "${RESOLVED_PACKAGES[@]}"

	local line
	while IFS= read -r line; do
		[[ -n "${line}" ]] && log "Installed: ${line}"
	done < <(dpkg-query -W -f='${Package} ${Version}\n' 'git' 'podman' 2>/dev/null || true)
}

install_legacy_intel_umd_packages() {
	if [[ "${INSTALL_HOST_INTEL_UMD}" != "1" ]]; then
		log "INSTALL_HOST_INTEL_UMD=0 — skipping legacy host Level Zero UMD (${INTEL_UMD_PACKAGES[*]})"
		return 0
	fi
	if [[ "${INSTALL_NATIVE_OMIX}" == "1" ]] && ubuntu_version_ge_2404; then
		log "Native intel-omix installed — skipping separate ${INTEL_UMD_PACKAGES[*]}"
		return 0
	fi

	local pkg resolved=()
	export DEBIAN_FRONTEND=noninteractive
	export DEBCONF_NONINTERACTIVE_SEEN=true

	log "apt-get update (legacy Intel UMD)"
	apt-get update -y
	for pkg in "${INTEL_UMD_PACKAGES[@]}"; do
		if apt-cache show "${pkg}" >/dev/null 2>&1; then
			resolved+=("${pkg}")
		else
			log "WARN: skipping unavailable package ${pkg}"
		fi
	done
	if [[ ${#resolved[@]} -eq 0 ]]; then
		log "WARN: no legacy Intel UMD packages available (Intel repo configured?)"
		return 0
	fi
	log "apt-get install legacy UMD (${#resolved[@]} packages)"
	apt-get install -y --no-install-recommends "${resolved[@]}"
}

# Add the invoking user to render/video so containers and host tools can open /dev/dri.
# Requires re-login (or newgrp) to take effect in the current shell.
setup_render_video_groups() {
	if [[ "${SETUP_RENDER_GROUP}" != "1" ]]; then
		return 0
	fi

	local user="${RENDER_GROUP_USER}"
	if [[ -z "${user}" || "${user}" == "root" ]]; then
		log "Render group: no non-root target user (set RENDER_GROUP_USER=…); skipping /dev/dri group setup"
		return 0
	fi
	if ! id "${user}" >/dev/null 2>&1; then
		log "WARN: RENDER_GROUP_USER=${user} does not exist; skipping /dev/dri group setup"
		return 0
	fi

	local grp
	for grp in render video; do
		if ! getent group "${grp}" >/dev/null 2>&1; then
			log "Render group: group '${grp}' not present; skipping"
			continue
		fi
		if id -nG "${user}" | tr ' ' '\n' | grep -qx "${grp}"; then
			log "Render group: ${user} already in ${grp}"
		else
			usermod -aG "${grp}" "${user}"
			log "Render group: added ${user} to ${grp} (re-login or 'newgrp ${grp}' to apply)"
		fi
	done
}

# Match Docker Hub short names (intel/foo, openvino/bar) when using podman or podman-docker.
setup_podman_unqualified_search_registries() {
	if [[ "${SETUP_PODMAN_UNQUALIFIED_REGISTRIES}" != "1" ]]; then
		log "Podman registries: SETUP_PODMAN_UNQUALIFIED_REGISTRIES=0 — skipping short-name registry drop-in"
		return 0
	fi
	if ! command -v podman >/dev/null 2>&1; then
		log "Podman registries: podman not installed; skipping short-name registry drop-in"
		return 0
	fi

	local stamp="${STAMP_DIR}/podman-unqualified-registries-v1"
	local desired='unqualified-search-registries = ["docker.io"]'

	if [[ -f "${PODMAN_REGISTRIES_DROPIN}" ]] && grep -qF 'docker.io' "${PODMAN_REGISTRIES_DROPIN}" 2>/dev/null; then
		log "Podman registries: ${PODMAN_REGISTRIES_DROPIN} already configures docker.io for short names"
		touch "${stamp}"
		return 0
	fi

	if [[ -f "${stamp}" && "${FORCE:-1}" != "1" ]]; then
		log "Podman registries: skip step (stamp present; set FORCE=1 to refresh ${PODMAN_REGISTRIES_DROPIN})"
		return 0
	fi

	log "Podman registries: writing ${PODMAN_REGISTRIES_DROPIN} (${desired})"
	install -d -m 0755 /etc/containers/registries.conf.d
	install -m 0644 /dev/null "${PODMAN_REGISTRIES_DROPIN}.tmp"
	printf '%s\n' "${desired}" >"${PODMAN_REGISTRIES_DROPIN}.tmp"
	mv "${PODMAN_REGISTRIES_DROPIN}.tmp" "${PODMAN_REGISTRIES_DROPIN}"
	touch "${stamp}"
	log "Podman registries: short names like intel/llm-scaler-vllm resolve via docker.io (podman-docker / deploy.sh)"
}

# Ubuntu ships an AppArmor profile named "mosquitto" (/etc/apparmor.d/mosquitto)
# even when no host mosquitto service is installed. AppArmor attaches it by
# executable path, so the EdgeMart demo's eclipse-mosquitto:2 container gets
# confined by it and is denied /mosquitto/config/mosquitto.conf — the broker
# then crash-loops ("Unable to open config file"). Container-level
# security_opt (apparmor=unconfined) does NOT stop path-based attachment, so we
# unload the host profile and mark it disabled (idempotent; nothing on the host
# uses it). See 06-demo-retailer/docker-compose.yml mqtt service.
disable_conflicting_mosquitto_apparmor() {
	local profile="/etc/apparmor.d/mosquitto"
	[[ -f "${profile}" ]] || return 0
	if ! command -v apparmor_parser >/dev/null 2>&1; then
		log "AppArmor: apparmor_parser not found; skipping mosquitto profile disable"
		return 0
	fi
	if [[ -L /etc/apparmor.d/disable/mosquitto ]] \
		&& ! aa-status 2>/dev/null | grep -qx '   mosquitto'; then
		log "AppArmor: mosquitto profile already disabled"
		return 0
	fi
	log "AppArmor: disabling stray host 'mosquitto' profile (conflicts with EdgeMart mqtt container)"
	mkdir -p /etc/apparmor.d/disable
	ln -sf "${profile}" /etc/apparmor.d/disable/
	apparmor_parser -R "${profile}" 2>/dev/null \
		|| log "AppArmor: profile was not loaded (or already removed)"
}

# Ubuntu's pasta profile (/etc/apparmor.d/usr.bin.pasta, passt package) has no
# signal rules, while the podman package labels podman with its own "podman"
# profile. Rootless podman then can't SIGTERM pasta when tearing down a network
# ("rootless netns: kill network process: permission denied"; kernel log shows
# apparmor="DENIED" operation="signal" profile="pasta" peer="podman"), which
# breaks container removal and `compose up --force-recreate`. Add the rule plus
# a local include, and reload (idempotent).
allow_podman_signals_in_pasta_apparmor() {
	local profile="/etc/apparmor.d/usr.bin.pasta"
	local rule="signal (receive) peer=podman,"
	[[ -f "${profile}" ]] || return 0
	if ! command -v apparmor_parser >/dev/null 2>&1; then
		log "AppArmor: apparmor_parser not found; skipping pasta signal rule"
		return 0
	fi
	if grep -qF "${rule}" "${profile}"; then
		log "AppArmor: pasta profile already accepts signals from podman"
		return 0
	fi
	if ! grep -qE '^[[:space:]]*include <abstractions/pasta>' "${profile}"; then
		log "AppArmor: WARN unexpected ${profile} layout; add '${rule}' manually"
		return 0
	fi
	log "AppArmor: allowing podman to signal pasta (rootless network teardown)"
	cp -a "${profile}" "${profile}.agent-install-omix.bak"
	sed -i "s|^\([[:space:]]*\)include <abstractions/pasta>$|&\n\1${rule}\n\1include if exists <local/usr.bin.pasta>|" "${profile}"
	apparmor_parser -r "${profile}" \
		|| log "AppArmor: WARN failed to reload ${profile} (backup: ${profile}.agent-install-omix.bak)"
}

# Confirm the host can actually run an Intel OMIX/XPU container. Checks the pieces
# that live OUTSIDE apt packages (kernel driver, /dev/dri, group access) plus podman,
# then prints the podman run flags a container needs to reach the GPU.
verify_omix_container_ready() {
	if [[ "${VERIFY_OMIX_READY}" != "1" ]]; then
		return 0
	fi

	local problems=0
	log "OMIX readiness: checking host prerequisites for GPU containers"

	# 1) Kernel GPU driver bound (xe for modern Intel discrete GPUs, i915 for older Intel GPUs).
	# Read the actual bound driver from sysfs (robust; avoids pipefail+grep -q SIGPIPE
	# on lsmod's large output).
	local kmd="" dpath drv
	for dpath in /sys/class/drm/renderD*/device/driver /sys/class/drm/card*/device/driver; do
		[[ -e "${dpath}" ]] || continue
		drv="$(basename "$(readlink -f "${dpath}")")"
		case "${drv}" in
		xe | i915)
			kmd="${drv}"
			break
			;;
		esac
	done
	if [[ -z "${kmd}" ]] && [[ -e /sys/bus/pci/drivers/xe ]]; then
		kmd="xe"
	fi
	if [[ -n "${kmd}" ]]; then
		log "OMIX readiness: [OK] kernel GPU driver bound (${kmd})"
	else
		log "OMIX readiness: [FAIL] no Intel GPU kernel driver (xe/i915) bound — check hardware/BIOS/kernel"
		problems=$((problems + 1))
	fi

	# 2) DRI render node(s) present (what --device /dev/dri exposes to the container).
	local render_nodes
	render_nodes=$(ls -1 /dev/dri/renderD* 2>/dev/null | wc -l | tr -d ' ')
	if [[ "${render_nodes}" -ge 1 ]]; then
		log "OMIX readiness: [OK] /dev/dri render node(s) present (${render_nodes}: $(ls -m /dev/dri/renderD* 2>/dev/null | tr -d ' '))"
	else
		log "OMIX readiness: [FAIL] no /dev/dri/renderD* node — GPU not exposed to userspace"
		problems=$((problems + 1))
	fi

	# 3) Container runtime usable.
	if command -v podman >/dev/null 2>&1; then
		log "OMIX readiness: [OK] podman present ($(podman --version 2>/dev/null))"
	else
		log "OMIX readiness: [FAIL] podman not found"
		problems=$((problems + 1))
	fi

	# 4) Group access to the render node for the target (non-root) user.
	local user="${RENDER_GROUP_USER}"
	if [[ -n "${user}" && "${user}" != "root" ]] && id "${user}" >/dev/null 2>&1; then
		local rnode rgrp
		rnode=$(ls -1 /dev/dri/renderD* 2>/dev/null | head -1)
		if [[ -n "${rnode}" ]]; then
			rgrp=$(stat -c '%G' "${rnode}" 2>/dev/null)
			if [[ " $(id -nG "${user}" 2>/dev/null) " == *" ${rgrp} "* ]]; then
				log "OMIX readiness: [OK] ${user} in '${rgrp}' (can open ${rnode})"
			else
				log "OMIX readiness: [WARN] ${user} not yet in '${rgrp}' for ${rnode} — re-login or 'newgrp ${rgrp}' (containers can also use --group-add keep-groups)"
			fi
		fi
	else
		log "OMIX readiness: [INFO] no non-root user checked (root or RENDER_GROUP_USER unset); containers run by root already have access"
	fi

	# Run recipe for whoever launches the container.
	log "OMIX readiness: run GPU containers with: podman run --device /dev/dri -v /dev/dri/by-path:/dev/dri/by-path --group-add keep-groups ... <omix-image>"

	if [[ "${problems}" -eq 0 ]]; then
		log "OMIX readiness: RESULT ready — host can run Intel OMIX/XPU containers"
	else
		log "OMIX readiness: RESULT NOT ready — ${problems} blocker(s) above"
		if [[ "${OMIX_READY_STRICT}" == "1" ]]; then
			log "ERROR: OMIX_READY_STRICT=1 and host not ready"
			exit 1
		fi
		return 0
	fi

	if [[ "${NATIVE_OMIX_INSTALLED}" == "1" ]] || dpkg-query -W -f='${Status}' intel-omix 2>/dev/null | grep -q "install ok installed"; then
		log "OMIX readiness: [OK] host intel-omix installed (baremetal stack; containers still use the image)"
	fi
	if [[ "${REBOOT_RECOMMENDED}" == "1" ]]; then
		log "OMIX readiness: [INFO] reboot recommended after intel-omix and/or GPU offline bundle kernel packages — then re-run readiness if needed"
	fi
	return 0
}

log_reboot_reminder() {
	if [[ "${REBOOT_RECOMMENDED}" == "1" ]]; then
		log "Reminder: reboot the system to activate kernel/GPU components from intel-omix and/or the GPU offline bundle"
	fi
}

# UKI from image-composer lands at ESP/EFI/Linux/linux.efi (see internal/image/imageos).
find_linux_uki_efi() {
	local esp candidate
	for esp in "$(bootctl --print-esp-path 2>/dev/null || true)" /boot/efi /efi; do
		[[ -z "${esp}" || ! -d "${esp}" ]] && continue
		candidate="${esp%/}/EFI/Linux/linux.efi"
		if [[ -f "${candidate}" ]]; then
			echo "${candidate}"
			return 0
		fi
	done
	return 1
}

# Point systemd-boot at the unified kernel image (linux.efi) when present on the ESP.
set_systemd_boot_default_linux_efi() {
	local uki_path
	if ! command -v bootctl >/dev/null 2>&1; then
		log "systemd-boot: bootctl not found; skip set-default"
		return 0
	fi
	if ! uki_path="$(find_linux_uki_efi)"; then
		log "systemd-boot: skip set-default (EFI/Linux/linux.efi not found on ESP)"
		return 0
	fi
	log "systemd-boot: ${uki_path} present; set default entry to linux.efi"
	bootctl set-default linux.efi
}

# Build PCI device IDs (8086:xxxx) that trigger the GPU offline bundle.
gpu_offline_bundle_pci_device_ids() {
	local ids=() extra id
	if [[ "${INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS_OVERRIDE}" == "1" ]]; then
		ids=()
	else
		ids=("${DEFAULT_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS[@]}")
	fi
	if [[ -n "${INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS}" ]]; then
		# shellcheck disable=SC2206
		extra=(${INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS//,/ })
		for id in "${extra[@]}"; do
			id="${id,,}"
			id="${id#0x}"
			[[ -n "${id}" ]] && ids+=("${id}")
		done
	fi
	printf '%s\n' "${ids[@]}" | awk '!seen[$0]++'
}

pci_id_matches_gpu_offline_bundle() {
	local dev_id="$1"
	local known
	dev_id="${dev_id,,}"
	dev_id="${dev_id#0x}"
	while read -r known; do
		[[ -z "${known}" ]] && continue
		[[ "${dev_id}" == "${known,,}" ]] && return 0
	done < <(gpu_offline_bundle_pci_device_ids)
	return 1
}

# Any Intel discrete/integrated GPU on the xe stack (8086: + VGA/3D class).
intel_gpu_lspci_device_ids() {
	if ! command -v lspci >/dev/null 2>&1; then
		return 1
	fi
	lspci -nn -d 8086: 2>/dev/null \
		| grep -E '\[03(00|02|80)\]' \
		| grep -oE '\[8086:[0-9a-fA-F]{4}\]' \
		| cut -d: -f2 \
		| tr -d ']' \
		| awk '!seen[$0]++'
}

detect_intel_discrete_gpu() {
	local dev_id
	while read -r dev_id; do
		[[ -n "${dev_id}" ]] || continue
		log "GPU offline bundle: detected Intel GPU [8086:${dev_id,,}]"
		return 0
	done < <(intel_gpu_lspci_device_ids)
	return 1
}

# PCI IDs that match the vendor offline .deb installer (B60/B70 bundle matrix).
detect_gpu_offline_bundle() {
	local dev_id
	while read -r dev_id; do
		if pci_id_matches_gpu_offline_bundle "${dev_id}"; then
			log "GPU offline bundle: matched bundle .deb matrix GPU [8086:${dev_id,,}]"
			return 0
		fi
	done < <(intel_gpu_lspci_device_ids)
	return 1
}

is_gpu_offline_bundle_os_supported() {
	local version_full ver
	# shellcheck disable=SC1091
	version_full="$(. /etc/os-release && echo "${VERSION%% *}")"

	for ver in "${GPU_OFFLINE_BUNDLE_SUPPORTED_UBUNTU_VERSIONS[@]}"; do
		[[ "${version_full}" == "${ver}" ]] && return 0
	done

	return 1
}

gpu_benchmark_payload_ready() {
	[[ -d "${OFFLINE_INSTALLER_ROOT}/tools" && -d "${OFFLINE_INSTALLER_ROOT}/scripts" ]]
}

configure_gpu_offline_bundle() {
	GPU_OFFLINE_BENCHMARK_PAYLOAD=0
	GPU_OFFLINE_BUNDLE_DETECTED=0

	if detect_intel_discrete_gpu && ubuntu_version_ge_2404; then
		GPU_OFFLINE_BENCHMARK_PAYLOAD=1
	elif detect_intel_discrete_gpu; then
		log "GPU offline bundle: Intel GPU detected but Ubuntu $(get_os_version_id) — Tier 0 payload staging needs 24.04+"
	else
		log "GPU offline bundle: no Intel 8086 VGA/3D device via lspci — skipping benchmark payload"
	fi

	if ! detect_gpu_offline_bundle; then
		if [[ "${GPU_OFFLINE_BENCHMARK_PAYLOAD}" == "1" ]]; then
			log "GPU offline bundle: GPU not in bundle .deb matrix (e211/e223 + extras) — staging tools-only on this OS"
		fi
		return 0
	fi

	if is_gpu_offline_bundle_os_supported; then
		GPU_OFFLINE_BUNDLE_DETECTED=1
		log "GPU offline bundle: enabled — will run vendor offline installer (kernel/UMD/oneAPI .debs) for GPU benchmarks"
		if [[ -z "${INSTALL_HOST_INTEL_UMD_EXPLICIT}" ]]; then
			INSTALL_HOST_INTEL_UMD=0
			log "GPU offline bundle: disabling legacy host UMD (bundle or intel-omix provides stack); override with INSTALL_HOST_INTEL_UMD=1"
		fi
		return 0
	fi

	if [[ "${GPU_OFFLINE_BENCHMARK_PAYLOAD}" == "1" ]]; then
		# shellcheck disable=SC1091
		local version_full
		version_full="$(. /etc/os-release && echo "${VERSION%% *}")"
		log "GPU offline bundle: Ubuntu ${version_full:-unknown} — skipping vendor .deb installer (supported: ${GPU_OFFLINE_BUNDLE_SUPPORTED_UBUNTU_VERSIONS[*]})"
		log "GPU offline bundle: will stage benchmark tools/scripts at ${OFFLINE_INSTALLER_ROOT} for Tier 0 baseline (host intel-omix stack unchanged)"
	fi
}

# Idempotent staging for hosts that skipped extract (e.g. already provisioned on 26.04).
ensure_gpu_benchmark_payload_if_needed() {
	configure_gpu_offline_bundle
	[[ "${GPU_OFFLINE_BENCHMARK_PAYLOAD}" != "1" ]] && return 0
	if gpu_benchmark_payload_ready && [[ "${OFFLINE_INSTALLER_ARCHIVE_REFRESH}" != "1" ]]; then
		log "GPU offline bundle: benchmark payload already at ${OFFLINE_INSTALLER_ROOT}"
		return 0
	fi
	log "GPU offline bundle: staging benchmark payload ..."
	download_and_extract_bmg_bundle || return 1
	validate_bmg_bundle || return 1
	return 0
}

# Determine the bundle's Ubuntu variant subdirectory (e.g. 24.04.4-desktop), mirroring
# the AUTO directory-selection logic in the bundle's own generated `install` script:
# prefer the point-release dir, fall back to the short VERSION_ID dir if absent.
get_ubuntu_variant() {
	local root="$1"
	local version version_full variant candidate

	# shellcheck disable=SC1091
	version="$(. /etc/os-release && echo "${VERSION_ID:-}")"
	# shellcheck disable=SC1091
	version_full="$(. /etc/os-release && echo "${VERSION%% *}")"

	if command -v systemctl >/dev/null 2>&1 && systemctl is-active -q display-manager; then
		variant="desktop"
	else
		variant="server"
	fi

	candidate="${version_full}-${variant}"
	if [[ -d "${root}/ubuntu-${candidate}" ]]; then
		echo "${candidate}"
		return 0
	fi

	echo "${version}-${variant}"
}

download_and_extract_bmg_bundle() {
	local archive_name="multi-arc-bmg-offline-installer-26.18.8.2-combo.tar.xz"
	local archive_cache="${OFFLINE_INSTALLER_ARCHIVE_CACHE}/${archive_name}"
	local extract_dir
	local final_root="${OFFLINE_INSTALLER_ROOT}"

	log "GPU offline bundle: GPU_OFFLINE_BENCHMARK_PAYLOAD=${GPU_OFFLINE_BENCHMARK_PAYLOAD} GPU_OFFLINE_BUNDLE_DETECTED=${GPU_OFFLINE_BUNDLE_DETECTED}"
	[[ "${GPU_OFFLINE_BENCHMARK_PAYLOAD}" != "1" ]] && return 0

	if gpu_benchmark_payload_ready && [[ "${OFFLINE_INSTALLER_ARCHIVE_REFRESH}" != "1" ]]; then
		log "GPU offline bundle: benchmark payload present at ${final_root}; skip extract (set OFFLINE_INSTALLER_ARCHIVE_REFRESH=1 to re-fetch)"
		return 0
	fi

	mkdir -p "${OFFLINE_INSTALLER_ARCHIVE_CACHE}"

	# Check if we already have a cached archive
	if [[ -f "${archive_cache}" && "${OFFLINE_INSTALLER_ARCHIVE_REFRESH}" != "1" ]]; then
		log "GPU offline bundle: using cached archive at ${archive_cache}"
	else
		log "GPU offline bundle: downloading from ${OFFLINE_INSTALLER_URL} ..."
		if ! curl -fsSL -o "${archive_cache}.tmp" "${OFFLINE_INSTALLER_URL}"; then
			log "GPU offline bundle: ERROR downloading archive"
			return 1
		fi
		mv "${archive_cache}.tmp" "${archive_cache}"
		log "GPU offline bundle: downloaded ${archive_cache}"
	fi

	# Validate checksum if provided
	if [[ -n "${OFFLINE_INSTALLER_CHECKSUM}" ]]; then
		local actual_checksum
		actual_checksum=$(sha256sum "${archive_cache}" | awk '{print $1}')
		if [[ "${actual_checksum}" != "${OFFLINE_INSTALLER_CHECKSUM}" ]]; then
			log "GPU offline bundle: ERROR checksum mismatch (expected ${OFFLINE_INSTALLER_CHECKSUM}, got ${actual_checksum})"
			return 1
		fi
		log "GPU offline bundle: checksum valid"
	fi

	# Extract to temporary directory
	extract_dir=$(mktemp -d /tmp/agent-install-bmg-XXXXXX)
	log "GPU offline bundle: extracting to ${extract_dir} ..."
	if ! tar -xf "${archive_cache}" -C "${extract_dir}" 2>&1 | tee -a "${LOG_FILE}"; then
		log "GPU offline bundle: ERROR extracting archive"
		rm -rf "${extract_dir}"
		return 1
	fi

	# Validate bundle structure
	local expected_root
	expected_root="${extract_dir}/multi-arc-bmg-offline-installer-26.18.8.2-combo"
	if [[ ! -d "${expected_root}" ]]; then
		log "GPU offline bundle: ERROR expected directory not found in archive"
		rm -rf "${extract_dir}"
		return 1
	fi

	# Check for required files
	if [[ ! -f "${expected_root}/installer.sh" || ! -f "${expected_root}/install" ]]; then
		log "GPU offline bundle: ERROR required installer files not found"
		rm -rf "${extract_dir}"
		return 1
	fi

	# Platform .deb directories are required only when installer.sh will run on this host.
	if [[ "${GPU_OFFLINE_BUNDLE_DETECTED}" == "1" ]]; then
		local ubuntu_variant platform_dir
		ubuntu_variant=$(get_ubuntu_variant "${expected_root}")
		platform_dir="ubuntu-${ubuntu_variant}"
		if [[ ! -d "${expected_root}/${platform_dir}" ]]; then
			log "GPU offline bundle: ERROR platform directory ${platform_dir} not found in bundle"
			rm -rf "${extract_dir}"
			return 1
		fi
	fi

	if [[ ! -d "${expected_root}/tools" || ! -d "${expected_root}/scripts" ]]; then
		log "GPU offline bundle: ERROR missing tools/ or scripts/ in archive (Tier 0 payload)"
		rm -rf "${extract_dir}"
		return 1
	fi

	# Check for required evaluation scripts
	if [[ ! -f "${expected_root}/scripts/evaluation/platform_basic_evaluation.sh" ]]; then
		log "GPU offline bundle: WARNING evaluation script not found at expected path"
	fi

	# Atomically move extracted bundle to final location
	log "GPU offline bundle: finalizing at ${final_root} ..."
	rm -rf "${final_root}"
	mv "${expected_root}" "${final_root}"
	rm -rf "${extract_dir}"

	log "GPU offline bundle: extraction and validation complete"
	return 0
}

validate_bmg_bundle() {
	[[ "${GPU_OFFLINE_BENCHMARK_PAYLOAD}" != "1" ]] && return 0

	local root="${OFFLINE_INSTALLER_ROOT}"
	log "GPU offline bundle: validating benchmark payload at ${root}"

	if [[ ! -d "${root}" ]]; then
		log "GPU offline bundle: ERROR bundle directory not found at ${root}"
		return 1
	fi

	if [[ ! -f "${root}/installer.sh" || ! -f "${root}/install" ]]; then
		log "GPU offline bundle: ERROR required installer files not found"
		return 1
	fi

	log "GPU offline bundle: validation complete"
	return 0
}

run_offline_installer() {
	[[ "${GPU_OFFLINE_BUNDLE_DETECTED}" != "1" ]] && return 0

	local root="${OFFLINE_INSTALLER_ROOT}"
	local ubuntu_variant
	local stamp="${STAMP_DIR}/bmg-bundle-installed-v1"

	if [[ -f "${stamp}" && "${FORCE_GPU_OFFLINE_BUNDLE_REINSTALL}" != "1" ]]; then
		log "GPU offline bundle: already installed (${stamp} present); set FORCE_GPU_OFFLINE_BUNDLE_REINSTALL=1 to reinstall"
		return 0
	fi

	log "GPU offline bundle: running offline installer"

	if [[ ! -d "${root}" ]]; then
		log "GPU offline bundle: ERROR bundle directory not found at ${root}"
		return 1
	fi

	ubuntu_variant=$(get_ubuntu_variant "${root}")
	log "GPU offline bundle: detected Ubuntu variant: ${ubuntu_variant}"

	cd "${root}" || {
		log "GPU offline bundle: ERROR failed to cd to ${root}"
		return 1
	}

	# Let installer.sh auto-detect components (native host includes "kernel"); the
	# kernel packages only take effect after a reboot, which is the operator's choice.
	local install_log
	install_log="$(mktemp)"
	if ! ./installer.sh 2>&1 | tee "${install_log}"; then
		# oneAPI/oneCCL's sub-installer errors if a component is already installed at
		# the same version; that's a benign no-op, not a real failure.
		if grep -q "It is already installed" "${install_log}"; then
			log "GPU offline bundle: installer reported components already installed at current version; treating as up to date"
			rm -f "${install_log}"
			touch "${stamp}"
			REBOOT_RECOMMENDED=1
			return 0
		fi
		log "GPU offline bundle: ERROR installer.sh failed"
		rm -f "${install_log}"
		return 1
	fi
	rm -f "${install_log}"

	touch "${stamp}"
	REBOOT_RECOMMENDED=1
	log "GPU offline bundle: offline installer completed"
	return 0
}

verify_gpu_offline_bundle_ready() {
	[[ "${GPU_OFFLINE_BENCHMARK_PAYLOAD}" != "1" ]] && return 0

	log "GPU offline bundle: verifying GPU readiness (Tier 0 baseline)"

	# Check xe driver binding
	if [[ ! -d "/sys/bus/pci/drivers/xe" ]]; then
		log "GPU offline bundle: WARNING xe driver not bound; check kernel"
	fi

	# Verify /dev/dri render nodes
	if ! ls /dev/dri/renderD* >/dev/null 2>&1; then
		log "GPU offline bundle: WARNING /dev/dri/renderD* not found"
	fi

	# Run xpu-smi discovery if available
	if command -v xpu-smi >/dev/null 2>&1; then
		log "GPU offline bundle: xpu-smi discovery output:"
		xpu-smi discovery 2>&1 | tee -a "${LOG_FILE}"
	else
		log "GPU offline bundle: WARNING xpu-smi not found in PATH"
	fi

	log "GPU offline bundle: verification complete"
	log "GPU offline bundle: Tier 0 baseline from repo root:"
	log "  ./benchmark.sh baseline"
	return 0
}

main() {
	require_root
	mkdir -p "$(dirname "${LOG_FILE}")" "${STAMP_DIR}" /opt/agent
	: >> "${LOG_FILE}"

	configure_network_proxy

	if [[ "${AGENT_INSTALL_APT_ONLY:-0}" == "1" ]]; then
		log "=== ${SCRIPT_NAME} apt-only sync (AGENT_INSTALL_APT_ONLY=1, rev=${SCRIPT_REV}) ==="
		install_apt_packages
		disable_conflicting_mosquitto_apparmor
		allow_podman_signals_in_pasta_apparmor
		ensure_gpu_benchmark_payload_if_needed || log "GPU offline bundle: WARN benchmark payload staging failed (Tier 0 baseline may be unavailable)"
		log "=== ${SCRIPT_NAME} apt-only complete ==="
		log "git: $(command -v git || echo missing)"
		log "jq: $(command -v jq || echo missing)"
		log "yq: $(command -v yq || echo missing)"
		log "podman: $(command -v podman || echo missing)"
		return 0
	fi

	configure_gpu_offline_bundle
	apply_intel_install_defaults

	log "=== ${SCRIPT_NAME} start (FORCE=${FORCE:-1}, rev=${SCRIPT_REV}, Ubuntu $(get_os_version_id)/$(get_os_version_codename)) ==="

	install_apt_packages
	setup_podman_unqualified_search_registries
	disable_conflicting_mosquitto_apparmor
	allow_podman_signals_in_pasta_apparmor
	run_once_step_intel_online
	install_legacy_intel_umd_packages

	download_and_extract_bmg_bundle
	validate_bmg_bundle
	setup_render_video_groups
	run_offline_installer
	set_systemd_boot_default_linux_efi
	verify_omix_container_ready
	verify_gpu_offline_bundle_ready
	log_reboot_reminder

	log "=== ${SCRIPT_NAME} complete ==="
	log "git: $(command -v git || echo missing)"
	log "jq: $(command -v jq || echo missing)"
	log "yq: $(command -v yq || echo missing)"
	log "podman: $(command -v podman || echo missing)"
	if [[ "${NATIVE_OMIX_INSTALLED}" == "1" ]] || dpkg-query -W -f='${Package} ${Version}\n' intel-omix 2>/dev/null | grep -q .; then
		while read -r line; do
			[[ -n "${line}" ]] && log "Host OMIX: ${line}"
		done < <(dpkg-query -W -f='${Package} ${Version}\n' intel-omix intel-omix-dev 2>/dev/null || true)
	elif [[ "${INSTALL_HOST_INTEL_UMD}" == "1" ]]; then
		log "Legacy Level Zero UMD: dpkg -l libze1 libze-intel-gpu1 (unified Intel repo)"
	else
		log "Host Intel stack: container-only (INSTALL_NATIVE_OMIX=0, INSTALL_HOST_INTEL_UMD=0)"
	fi
}

main "$@"
