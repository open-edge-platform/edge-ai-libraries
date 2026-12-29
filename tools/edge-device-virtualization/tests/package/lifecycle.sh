#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Install / upgrade / remove / purge test for the intel-edge-device-virtualization .deb.
# Needs root and a systemd host; it changes the
# host's packages and services, so do not run it on a production machine.
#
# Usage: sudo tests/package/lifecycle.sh dist/intel-edge-device-virtualization_*.deb
#        sudo tests/package/lifecycle.sh --reboot-setup <package.deb>   # install, then reboot
#        sudo tests/package/lifecycle.sh --reboot-check                 # verify units after the reboot

set -euo pipefail

usage() {
	echo "Usage: $0 [--reboot-setup] <package.deb> | $0 --reboot-check" >&2
	exit 2
}

if [[ $EUID -ne 0 ]]; then
	echo "ERROR: must run as root" >&2
	exit 2
fi
if [[ ! -d /run/systemd/system ]]; then
	echo "ERROR: needs a systemd host" >&2
	exit 2
fi

mode=lifecycle
case "${1:-}" in
--reboot-setup) mode=reboot-setup; shift ;;
--reboot-check) mode=reboot-check; shift ;;
esac
if [[ $mode == reboot-check ]]; then
	[[ $# -eq 0 ]] || usage
else
	[[ $# -eq 1 && -f "$1" ]] || usage
fi

PKG=intel-edge-device-virtualization
OPT=/opt/intel/edge/device-virtualization
UNIT_DIR=/usr/lib/systemd/system
UDEV_RULE=/usr/lib/udev/rules.d/99-intel-cdi.rules
CDI_DIR=/etc/cdi
NPU_SPEC=$CDI_DIR/intel.com-npu.yaml
UNITS=(intel-sriov-vf.service intel-cdi-regenerate.service intel-cdi-regenerate.timer)
export DEBIAN_FRONTEND=noninteractive

expect_eq() {
	if [[ "$2" != "$3" ]]; then
		echo "FAIL: $1: expected '$3', got '$2'" >&2
		exit 1
	fi
}

expect_absent() {
	local p
	for p in "$@"; do
		if [[ -e "$p" ]]; then
			echo "FAIL: left behind: $p" >&2
			exit 1
		fi
	done
}

dpkg_verify_clean() {
	local out
	out="$(dpkg -V "$PKG" || true)"
	if [[ -n "$out" ]]; then
		echo "FAIL: package files modified on disk:"$'\n'"$out" >&2
		exit 1
	fi
}

# ---- reboot test ---------------
if [[ $mode == reboot-setup ]]; then
	echo "=== Install $(basename "$1") for the reboot check"
	apt-get install -y "$(realpath "$1")" </dev/null
	exit 0
fi

if [[ $mode == reboot-check ]]; then
	echo "=== Units after reboot"
	for unit in "${UNITS[@]}"; do
		expect_eq "$unit is-enabled after reboot" "$(systemctl is-enabled "$unit")" enabled
		if systemctl is-failed --quiet "$unit"; then
			echo "FAIL: $unit failed after reboot:" >&2
			journalctl -b -u "$unit" --no-pager >&2 || true
			exit 1
		fi
	done
	expect_eq "intel-cdi-regenerate.timer is-active after reboot" "$(systemctl is-active intel-cdi-regenerate.timer)" active

	if compgen -G '/sys/class/drm/card[0-9]*/device/sriov_totalvfs' >/dev/null; then
		sriov_state=active
	else
		sriov_state=inactive
	fi
	expect_eq "intel-sriov-vf.service is-active after reboot" "$(systemctl is-active intel-sriov-vf.service)" "$sriov_state"
	echo
	echo "All reboot checks passed."
	exit 0
fi

DEB="$(realpath "$1")"
work="$(mktemp -d)"
cdi_backup=""
cleanup() {
	if [[ -n "$cdi_backup" ]]; then
		rm -rf "$CDI_DIR"
		mv "$cdi_backup" "$CDI_DIR"
	fi
	rm -rf "$work"
}
trap cleanup EXIT

if [[ -e "$CDI_DIR" ]]; then
	cdi_backup="$work/cdi"
	cp -a "$CDI_DIR" "$cdi_backup"
fi

# ---- fresh install ---------------------------------------------------------
echo "=== Install $(basename "$DEB")"
apt-get update -qq
apt-get install -y "$DEB" </dev/null
if ! dpkg-query -W -f='${Status}\n' "$PKG" | grep -qx 'install ok installed'; then
	echo "FAIL: not installed" >&2
	exit 1
fi
for f in "$OPT/scripts/container_setup_sriov.sh" \
	"$OPT/scripts/cdi/intel-cdi-npu-generator.sh" \
	"$OPT/scripts/cdi/intel-cdi-specs-generator-gpu"; do
	if [[ ! -x "$f" ]]; then
		echo "FAIL: missing or not executable: $f" >&2
		exit 1
	fi
done
for f in "$UNIT_DIR/intel-sriov-vf.service" "$UNIT_DIR/intel-cdi-regenerate.service" \
	"$UNIT_DIR/intel-cdi-regenerate.timer" "$UDEV_RULE"; do
	if [[ ! -f "$f" ]]; then
		echo "FAIL: missing $f" >&2
		exit 1
	fi
done
if [[ ! -d "$CDI_DIR" ]]; then
	echo "FAIL: $CDI_DIR not created" >&2
	exit 1
fi
expect_eq "intel-sriov-vf is-enabled after install" "$(systemctl is-enabled intel-sriov-vf.service)" enabled
expect_eq "intel-cdi-regenerate.service is-enabled after install" "$(systemctl is-enabled intel-cdi-regenerate.service)" enabled
expect_eq "intel-cdi-regenerate.timer is-enabled after install" "$(systemctl is-enabled intel-cdi-regenerate.timer)" enabled
expect_eq "intel-cdi-regenerate.timer is-active after install" "$(systemctl is-active intel-cdi-regenerate.timer)" active
dpkg_verify_clean

# ---- admin disables a unit -------------------------------------------------
echo "=== Admin disables intel-sriov-vf.service"
systemctl disable intel-sriov-vf.service

# ---- upgrade ----------------------------------------------------------------
echo "=== Upgrade to a newer version"
dpkg-deb -R "$DEB" "$work/new"
new_ver="$(dpkg-deb -f "$DEB" Version)+lifecycle1"
sed -i "s/^Version: .*/Version: $new_ver/" "$work/new/DEBIAN/control"
echo '# lifecycle upgrade test' >> "$work/new$UDEV_RULE"
(cd "$work/new" && find . -type f ! -path './DEBIAN/*' -printf '%P\0' | sort -z | xargs -0 md5sum > DEBIAN/md5sums)
dpkg-deb --root-owner-group -b "$work/new" "$work/new.deb"
dpkg -i "$work/new.deb" </dev/null
expect_eq "version after upgrade" "$(dpkg-query -W -f='${Version}' "$PKG")" "$new_ver"
if ! grep -q 'lifecycle upgrade test' "$UDEV_RULE"; then
	echo "FAIL: new files not delivered" >&2
	exit 1
fi
expect_eq "intel-sriov-vf is-enabled after upgrade (admin choice kept)" "$(systemctl is-enabled intel-sriov-vf.service)" disabled
expect_eq "intel-cdi-regenerate.service is-enabled after upgrade" "$(systemctl is-enabled intel-cdi-regenerate.service)" enabled
expect_eq "intel-cdi-regenerate.timer is-enabled after upgrade" "$(systemctl is-enabled intel-cdi-regenerate.timer)" enabled
expect_eq "intel-cdi-regenerate.timer is-active after upgrade" "$(systemctl is-active intel-cdi-regenerate.timer)" active
dpkg_verify_clean

# ---- simulate a generated spec ---------------------------------------------
echo "=== Simulate a generated CDI spec"
for _ in $(seq 60); do
	[[ "$(systemctl is-active intel-cdi-regenerate.service)" != activating ]] && break
	sleep 1
done
printf '%s\n' '---' 'cdiVersion: "0.5.0"' 'kind: intel.com/npu' 'devices: []' > "$NPU_SPEC"

# ---- remove -----------------------------------------------------------------
echo "=== Remove"
apt-get remove -y "$PKG" </dev/null
expect_absent "$OPT" "$UDEV_RULE" "$UNIT_DIR/intel-sriov-vf.service" \
	"$UNIT_DIR/intel-cdi-regenerate.service" "$UNIT_DIR/intel-cdi-regenerate.timer"
expect_eq "intel-cdi-regenerate.timer is-active after remove" "$(systemctl is-active intel-cdi-regenerate.timer)" inactive
if [[ ! -f "$NPU_SPEC" ]]; then
	echo "FAIL: generated CDI spec removed before purge" >&2
	exit 1
fi

# ---- purge ------------------------------------------------------------------
echo "=== Purge"
apt-get purge -y "$PKG" </dev/null
expect_absent "$NPU_SPEC" "$CDI_DIR/intel.com-gpu.yaml"
status="$(dpkg-query -W -f='${db:Status-Status}' "$PKG" 2>/dev/null || true)"
if [[ -n "$status" && "$status" != not-installed ]]; then
	echo "FAIL: package state after purge: $status" >&2
	exit 1
fi

echo
echo "All package lifecycle checks passed."
