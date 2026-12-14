#!/usr/bin/env bash
# Reverse host prep from agent-install-omix.sh / install.sh host setup (for testing).
# Does NOT remove Hermes, demo containers, or inference models — host layer only.
#
# Usage: sudo ./01-host-installer/host-reset-installed.sh [--dry-run] [--purge-apt-cache]
#   --purge-apt-cache  apt-get clean after remove (re-download on next install; slower repro)
set -euo pipefail

DRY=0
PURGE_CACHE=0
for arg in "$@"; do
	case "$arg" in
	--dry-run) DRY=1 ;;
	--purge-apt-cache) PURGE_CACHE=1 ;;
	esac
done

run() {
	if [[ "$DRY" -eq 1 ]]; then
		printf '[dry-run] %s\n' "$*"
	else
		"$@"
	fi
}

if [[ "${EUID:-0}" -ne 0 ]]; then
	echo "Run as root: sudo $0" >&2
	exit 1
fi

export DEBIAN_FRONTEND=noninteractive

PACKAGES=(
	podman podman-docker uidmap slirp4netns passt fuse-overlayfs
	tesseract-ocr python3-venv yq jq
)

echo "==> Removing intel-omix (large dependency tree; may take a minute)"
if dpkg-query -W -f='${Status}' intel-omix 2>/dev/null | grep -q 'install ok installed'; then
	run apt-get remove -y --purge intel-omix || true
fi

echo "==> Removing base PACKAGES from agent-install-omix.sh"
to_remove=()
for pkg in "${PACKAGES[@]}"; do
	if dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q 'install ok installed'; then
		to_remove+=("$pkg")
	fi
done
if [[ ${#to_remove[@]} -gt 0 ]]; then
	run apt-get remove -y --purge "${to_remove[@]}"
fi
run apt-get autoremove -y

if [[ "$PURGE_CACHE" -eq 1 ]]; then
	echo "==> Purging apt package cache (next host setup re-downloads debs)"
	run apt-get clean
fi

echo "==> Removing installer artifacts"
run rm -f /etc/apt/sources.list.d/intel-gpu.list /etc/apt/sources.list.d/intel-gpu-*.list
run rm -f /etc/containers/registries.conf.d/000-agent-install-omix-docker-io.conf
run rm -rf /var/lib/agent-install-omix
run rm -rf /opt/intel/multi-arc-bmg-offline-installer
run rm -rf /tmp/agent-install-omix-cache /tmp/agent-install-bmg-*

cat <<'EOF'
==> Done. host_environment_ready should be false.

Reproduce first-run "silent apt" (default install.sh logging):
  ./install.sh host setup
  # other terminal: sudo tail -f /var/log/apt/term.log

See live apt in the install terminal (avoids the hang illusion):
  ./install.sh --no-log host setup

Full bootstrap after reset:
  ./install.sh
EOF
