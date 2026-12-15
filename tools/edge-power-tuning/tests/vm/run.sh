#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Runs tests/package/lifecycle.sh and a reboot check inside a throwaway
# Ubuntu 24.04 KVM virtual machine.
#
# Needs: qemu-system-x86, qemu-utils, cloud-image-utils, openssh-client, curl
#        and read/write access to /dev/kvm.
#
# Usage: tests/vm/run.sh dist/intel-edge-power-tuning_*.deb

set -euo pipefail

if [[ $# -ne 1 || ! -f "$1" ]]; then
	echo "Usage: $0 <package.deb>" >&2
	exit 2
fi
if [[ ! -r /dev/kvm || ! -w /dev/kvm ]]; then
	echo "ERROR: no access to /dev/kvm (add yourself to the kvm group)" >&2
	exit 2
fi
for cmd in qemu-system-x86_64 qemu-img cloud-localds ssh scp ssh-keygen curl sha256sum; do
	if ! command -v "$cmd" >/dev/null; then
		echo "ERROR: $cmd not found" >&2
		exit 2
	fi
done

DEB="$(realpath "$1")"
LIFECYCLE="$(realpath "$(dirname "$0")/../package/lifecycle.sh")"
IMAGE_URL=https://cloud-images.ubuntu.com/releases/24.04/release
IMAGE_NAME=ubuntu-24.04-server-cloudimg-amd64.img
CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/edge-power-tuning"
SSH_PORT="${VM_SSH_PORT:-2222}"

work="$(mktemp -d)"
cleanup() {
	if [[ -f "$work/qemu.pid" ]]; then
		kill "$(cat "$work/qemu.pid")" 2>/dev/null || true
	fi
	rm -rf "$work"
}
trap cleanup EXIT

vm() {
	ssh -F "$work/ssh_config" testvm "$@"
}

wait_for_ssh() {
	local _
	for _ in $(seq 120); do
		if vm true 2>/dev/null; then
			return 0
		fi
		sleep 5
	done
	echo "FAIL: VM did not come up; console log:" >&2
	tail -n 30 "$work/console.log" >&2
	exit 1
}

# ---- base image (downloaded once, verified against Ubuntu's SHA256SUMS) -----
mkdir -p "$CACHE_DIR"
if [[ ! -f "$CACHE_DIR/$IMAGE_NAME" ]]; then
	echo "=== Downloading $IMAGE_NAME"
	curl -fsSL -o "$CACHE_DIR/$IMAGE_NAME.part" "$IMAGE_URL/$IMAGE_NAME"
	curl -fsSL -o "$CACHE_DIR/SHA256SUMS" "$IMAGE_URL/SHA256SUMS"
	expected="$(grep " \*$IMAGE_NAME\$" "$CACHE_DIR/SHA256SUMS" | cut -d' ' -f1)"
	if ! echo "$expected  $CACHE_DIR/$IMAGE_NAME.part" | sha256sum -c --status -; then
		echo "FAIL: checksum mismatch for $IMAGE_NAME" >&2
		rm -f "$CACHE_DIR/$IMAGE_NAME.part"
		exit 1
	fi
	mv "$CACHE_DIR/$IMAGE_NAME.part" "$CACHE_DIR/$IMAGE_NAME"
fi

# ---- throwaway disk + cloud-init seed --------------------------------------
echo "=== Starting VM"
qemu-img create -q -f qcow2 -b "$CACHE_DIR/$IMAGE_NAME" -F qcow2 "$work/disk.qcow2" 10G
ssh-keygen -q -t ed25519 -N '' -f "$work/id"
cat > "$work/ssh_config" <<EOF
Host testvm
    HostName 127.0.0.1
    Port $SSH_PORT
    User tester
    IdentityFile $work/id
    StrictHostKeyChecking no
    UserKnownHostsFile /dev/null
    LogLevel ERROR
    ConnectTimeout 5
EOF
cat > "$work/user-data" <<EOF
#cloud-config
users:
  - name: tester
    sudo: ALL=(ALL) NOPASSWD:ALL
    shell: /bin/bash
    ssh_authorized_keys:
      - $(cat "$work/id.pub")
runcmd:
  # Background apt runs would hold the dpkg lock during the test
  - systemctl disable --now unattended-upgrades.service apt-daily.timer apt-daily-upgrade.timer
EOF
echo "instance-id: lifecycle-test" > "$work/meta-data"
cloud-localds "$work/seed.img" "$work/user-data" "$work/meta-data"

qemu-system-x86_64 -enable-kvm -cpu host -m 2048 -smp 2 \
	-drive file="$work/disk.qcow2",if=virtio \
	-drive file="$work/seed.img",if=virtio,format=raw \
	-netdev user,id=net0,hostfwd=tcp:127.0.0.1:"$SSH_PORT"-:22 \
	-device virtio-net-pci,netdev=net0 \
	-display none -serial file:"$work/console.log" \
	-daemonize -pidfile "$work/qemu.pid"

wait_for_ssh
vm sudo cloud-init status --wait >/dev/null

# ---- lifecycle test inside the VM ------------------------------------------
scp -F "$work/ssh_config" "$DEB" "$LIFECYCLE" testvm:
vm sudo bash ./lifecycle.sh "./$(basename "$DEB")"

# ---- reboot test -----------------------------------------------------------
echo "=== Reboot: an applied power profile must not survive"
vm "sudo DEBIAN_FRONTEND=noninteractive apt-get install -y ./$(basename "$DEB") </dev/null >/dev/null"
vm "sudo mkdir -p /run/intel-edge-power-tuning && echo '<Configuration/>' | sudo tee /run/intel-edge-power-tuning/intel_lpmd_config.xml >/dev/null"
vm sudo systemctl enable --runtime intel_lpmd.service
boot_id="$(vm cat /proc/sys/kernel/random/boot_id)"
vm sudo systemctl reboot || true
sleep 10
wait_for_ssh
if [[ "$(vm cat /proc/sys/kernel/random/boot_id)" == "$boot_id" ]]; then
	echo "FAIL: VM did not reboot" >&2
	exit 1
fi

enabled="$(vm systemctl is-enabled intel_lpmd.service || true)"
if [[ "$enabled" != disabled ]]; then
	echo "FAIL: intel_lpmd is-enabled after reboot: expected 'disabled', got '$enabled'" >&2
	exit 1
fi
active="$(vm systemctl is-active intel_lpmd.service || true)"
if [[ "$active" != inactive ]]; then
	echo "FAIL: intel_lpmd is-active after reboot: expected 'inactive', got '$active'" >&2
	exit 1
fi
if vm test -e /run/intel-edge-power-tuning; then
	echo "FAIL: /run/intel-edge-power-tuning survived the reboot" >&2
	exit 1
fi
if ! vm test -f /usr/lib/systemd/system/intel_lpmd.service.d/intel-edge-power-tuning.conf; then
	echo "FAIL: intel_lpmd drop-in missing after reboot" >&2
	exit 1
fi
show="$(vm sudo /opt/intel/edge/power-tuning/scripts/set_power_profile.sh --show)"
if ! grep -q 'Applied profile  : none' <<<"$show"; then
	echo "FAIL: --show after reboot does not report 'none':" >&2
	echo "$show" >&2
	exit 1
fi

echo
echo "All VM checks passed."
