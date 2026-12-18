#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Runs tests/package/lifecycle.sh and a reboot check inside a throwaway
# Ubuntu 24.04 container booted with systemd.
#
# Usage: tests/container/run.sh dist/intel-edge-power-tuning_*.deb

set -euo pipefail

if [[ $# -ne 1 || ! -f "$1" ]]; then
	echo "Usage: $0 <package.deb>" >&2
	exit 2
fi
if ! command -v docker >/dev/null; then
	echo "ERROR: docker not found" >&2
	exit 2
fi

DEB="$(realpath "$1")"
LIFECYCLE="$(dirname "$0")/../package/lifecycle.sh"
IMAGE=intel-edge-power-tuning-test
CONTAINER="intel-edge-power-tuning-test-$$"

cleanup() {
	docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
}
trap cleanup EXIT

wait_for_boot() {
	local _ state
	for _ in $(seq 60); do
		state="$(docker exec "$CONTAINER" systemctl is-system-running 2>/dev/null || true)"
		if [[ "$state" == running || "$state" == degraded ]]; then
			return 0
		fi
		sleep 2
	done
	echo "FAIL: systemd did not finish booting (state: '$state'); log:" >&2
	docker logs --tail 30 "$CONTAINER" >&2
	exit 1
}


# ---- build and start container ---------------------------------------------
echo "=== Building test image"
docker build -t "$IMAGE" "$(dirname "$0")"

echo "=== Starting container"
# SYS_ADMIN + unconfined AppArmor only to remount the private cgroup tree rw
docker run \
	-d \
	--name "$CONTAINER" \
	--cgroupns=private \
	--cap-add SYS_ADMIN \
	--security-opt apparmor=unconfined \
	--tmpfs /run:exec \
	--tmpfs /run/lock \
	--tmpfs /tmp:exec \
	"$IMAGE" >/dev/null
	
wait_for_boot

# ---- lifecycle test inside the container -----------------------------------
docker cp "$DEB" "$CONTAINER":/root/
docker cp "$LIFECYCLE" "$CONTAINER":/root/
docker exec "$CONTAINER" bash /root/lifecycle.sh "/root/$(basename "$DEB")"

# ---- reboot test -----------------------------------------------------------
echo "=== Reboot: an applied power profile must not survive"
docker exec "$CONTAINER" bash -c "DEBIAN_FRONTEND=noninteractive apt-get install -y /root/$(basename "$DEB") </dev/null >/dev/null"
docker exec "$CONTAINER" bash -c "mkdir -p /run/intel-edge-power-tuning && echo '<Configuration/>' > /run/intel-edge-power-tuning/intel_lpmd_config.xml"
docker exec "$CONTAINER" systemctl enable --runtime intel_lpmd.service
started="$(docker inspect -f '{{.State.StartedAt}}' "$CONTAINER")"
docker exec "$CONTAINER" systemctl reboot || true
# A reboot inside a PID namespace stops the container instead of the kernel
timeout 120 docker wait "$CONTAINER" >/dev/null
docker start "$CONTAINER" >/dev/null
wait_for_boot
if [[ "$(docker inspect -f '{{.State.StartedAt}}' "$CONTAINER")" == "$started" ]]; then
	echo "FAIL: container did not reboot" >&2
	exit 1
fi

enabled="$(docker exec "$CONTAINER" systemctl is-enabled intel_lpmd.service || true)"
if [[ "$enabled" != disabled ]]; then
	echo "FAIL: intel_lpmd is-enabled after reboot: expected 'disabled', got '$enabled'" >&2
	exit 1
fi
active="$(docker exec "$CONTAINER" systemctl is-active intel_lpmd.service || true)"
if [[ "$active" != inactive ]]; then
	echo "FAIL: intel_lpmd is-active after reboot: expected 'inactive', got '$active'" >&2
	exit 1
fi
if docker exec "$CONTAINER" test -e /run/intel-edge-power-tuning; then
	echo "FAIL: /run/intel-edge-power-tuning survived the reboot" >&2
	exit 1
fi
if ! docker exec "$CONTAINER" test -f /usr/lib/systemd/system/intel_lpmd.service.d/intel-edge-power-tuning.conf; then
	echo "FAIL: intel_lpmd drop-in missing after reboot" >&2
	exit 1
fi
show="$(docker exec "$CONTAINER" /opt/intel/edge/power-tuning/scripts/set_power_profile.sh --show)"
if ! grep -q 'Applied profile  : none' <<<"$show"; then
	echo "FAIL: --show after reboot does not report 'none':" >&2
	echo "$show" >&2
	exit 1
fi

echo
echo "All container checks passed."
