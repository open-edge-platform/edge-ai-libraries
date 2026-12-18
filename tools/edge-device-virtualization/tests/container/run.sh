#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Runs tests/package/lifecycle.sh inside a throwaway
# Ubuntu 24.04 container booted with systemd. 
#
# Usage: tests/container/run.sh dist/intel-edge-device-virtualization_*.deb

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
IMAGE=intel-edge-device-virtualization-test
CONTAINER="intel-edge-device-virtualization-test-$$"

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
docker build -q -t "$IMAGE" "$(dirname "$0")"

echo "=== Starting container"
docker run -d --name "$CONTAINER" --cgroupns=private \
	--cap-add SYS_ADMIN --security-opt apparmor=unconfined \
	--tmpfs /run:exec --tmpfs /run/lock --tmpfs /tmp:exec \
	--tmpfs /sys/class/drm:ro \
	"$IMAGE"
wait_for_boot

# ---- lifecycle test inside the container -----------------------------------
docker cp "$DEB" "$CONTAINER":/root/
docker cp "$LIFECYCLE" "$CONTAINER":/root/
docker exec "$CONTAINER" bash /root/lifecycle.sh "/root/$(basename "$DEB")"

# ---- reboot test -----------------------------------------------------------
echo "=== Reboot"
docker exec "$CONTAINER" bash /root/lifecycle.sh --reboot-setup "/root/$(basename "$DEB")"
started="$(docker inspect -f '{{.State.StartedAt}}' "$CONTAINER")"
docker exec "$CONTAINER" systemctl reboot || true
timeout 120 docker wait "$CONTAINER"
docker start "$CONTAINER"
wait_for_boot
if [[ "$(docker inspect -f '{{.State.StartedAt}}' "$CONTAINER")" == "$started" ]]; then
	echo "FAIL: container did not reboot" >&2
	exit 1
fi
docker exec "$CONTAINER" bash /root/lifecycle.sh --reboot-check

echo
echo "All container checks passed."
