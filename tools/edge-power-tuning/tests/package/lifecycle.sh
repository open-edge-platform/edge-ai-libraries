#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Install / upgrade / remove / purge test for the intel-edge-power-tuning .deb.
# Needs root and a systemd host; it changes the
# host's packages and services, so do not run it on a production machine.
#
# Usage: sudo tests/package/lifecycle.sh dist/intel-edge-power-tuning_*.deb

set -euo pipefail

if [[ $# -ne 1 || ! -f "$1" ]]; then
	echo "Usage: $0 <package.deb>" >&2
	exit 2
fi
if [[ $EUID -ne 0 ]]; then
	echo "ERROR: must run as root" >&2
	exit 2
fi
if [[ ! -d /run/systemd/system ]]; then
	echo "ERROR: needs a systemd host" >&2
	exit 2
fi

DEB="$(realpath "$1")"
PKG=intel-edge-power-tuning
OPT=/opt/intel/edge/power-tuning
DROPIN=/usr/lib/systemd/system/intel_lpmd.service.d/intel-edge-power-tuning.conf
RUN_DIR=/run/intel-edge-power-tuning
FAKE_LPMD=/run/systemd/system/intel_lpmd.service.d/zz-lifecycle-test.conf
THERMAL_CONF=/etc/thermald/thermal-conf.xml
THERMAL_OVERRIDE=/etc/systemd/system/thermald.service.d/override.conf
export DEBIAN_FRONTEND=noninteractive

work="$(mktemp -d)"
cleanup() {
	rm -rf "$work"
	rm -f "$FAKE_LPMD"
	systemctl daemon-reload || true
}
trap cleanup EXIT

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

# ---- fresh install ---------------------------------------------------------
echo "=== Install $(basename "$DEB")"
apt-get update -qq
apt-get install -y "$DEB" </dev/null
if ! dpkg-query -W -f='${Status}\n' "$PKG" | grep -qx 'install ok installed'; then
	echo "FAIL: not installed" >&2
	exit 1
fi
if [[ ! -x "$OPT/scripts/set_power_profile.sh" ]]; then
	echo "FAIL: scripts missing under $OPT" >&2
	exit 1
fi
if [[ ! -f "$DROPIN" ]]; then
	echo "FAIL: missing $DROPIN" >&2
	exit 1
fi
if ! systemctl cat intel_lpmd.service | grep -qF -- "--config $RUN_DIR/intel_lpmd_config.xml"; then
	echo "FAIL: intel_lpmd.service does not load the generated config" >&2
	exit 1
fi
expect_eq "intel_lpmd is-enabled after install" "$(systemctl is-enabled intel_lpmd.service || true)" disabled
expect_eq "intel_lpmd is-active after install" "$(systemctl is-active intel_lpmd.service || true)" inactive
dpkg_verify_clean

# ---- simulate an applied profile -------------------------------------------
echo "=== Simulate an applied power profile"
mkdir -p "$(dirname "$FAKE_LPMD")" "$RUN_DIR"
printf '%s\n' '[Unit]' 'ConditionVirtualization=' '[Service]' 'Type=simple' 'ExecStart=' 'ExecStart=/bin/sleep infinity' > "$FAKE_LPMD"
echo '<Configuration/>' > "$RUN_DIR/intel_lpmd_config.xml"
systemctl daemon-reload
systemctl enable --runtime intel_lpmd.service
systemctl start intel_lpmd.service
expect_eq "intel_lpmd is-enabled after apply" "$(systemctl is-enabled intel_lpmd.service || true)" enabled-runtime
expect_eq "intel_lpmd is-active after apply" "$(systemctl is-active intel_lpmd.service || true)" active

# ---- upgrade ----------------------------------------------------------------
echo "=== Upgrade to a newer version"
dpkg-deb -R "$DEB" "$work/new"
new_ver="$(dpkg-deb -f "$DEB" Version)+lifecycle1"
sed -i "s/^Version: .*/Version: $new_ver/" "$work/new/DEBIAN/control"
echo '<!-- lifecycle upgrade test -->' >> "$work/new/etc/intel_lpmd/intel_lpmd_config.xml"
(cd "$work/new" && find . -type f ! -path './DEBIAN/*' -printf '%P\0' | sort -z | xargs -0 md5sum > DEBIAN/md5sums)
dpkg-deb --root-owner-group -b "$work/new" "$work/new.deb" >/dev/null
dpkg -i "$work/new.deb" </dev/null
expect_eq "version after upgrade" "$(dpkg-query -W -f='${Version}' "$PKG")" "$new_ver"
if ! grep -q 'lifecycle upgrade test' /etc/intel_lpmd/intel_lpmd_config.xml; then
	echo "FAIL: new conffile not delivered" >&2
	exit 1
fi
expect_eq "intel_lpmd is-active after upgrade" "$(systemctl is-active intel_lpmd.service || true)" active
expect_eq "intel_lpmd is-enabled after upgrade" "$(systemctl is-enabled intel_lpmd.service || true)" enabled-runtime
if [[ ! -f "$RUN_DIR/intel_lpmd_config.xml" ]]; then
	echo "FAIL: upgrade removed the generated config" >&2
	exit 1
fi
dpkg_verify_clean

# ---- simulate an applied thermal profile -----------------------------------
echo "=== Simulate an applied thermal profile over an admin's own config"
mkdir -p "$(dirname "$THERMAL_CONF")" "$(dirname "$THERMAL_OVERRIDE")"
if [[ -e "$THERMAL_CONF" ]]; then
	cp -a "$THERMAL_CONF" "$work/thermal-conf.orig"
fi
echo '<!-- admin config -->' > "$THERMAL_CONF.bak"
printf '%s\n' '<?xml version="1.0"?>' '<Name>Strict 85C (warm)</Name>' > "$THERMAL_CONF"
printf '%s\n' '[Service]' '# Managed by set_thermal_profile.sh' > "$THERMAL_OVERRIDE"
systemctl daemon-reload

# ---- remove -----------------------------------------------------------------
echo "=== Remove"
apt-get remove -y "$PKG" </dev/null
expect_eq "intel_lpmd is-active after remove" "$(systemctl is-active intel_lpmd.service || true)" inactive
expect_absent "$OPT" "$DROPIN" /usr/sbin/intel_lpmd "$RUN_DIR" "$THERMAL_OVERRIDE" "$THERMAL_CONF.bak"
if ! grep -q 'admin config' "$THERMAL_CONF"; then
	echo "FAIL: admin thermald config not restored" >&2
	exit 1
fi
if [[ ! -d /etc/intel_lpmd ]]; then
	echo "FAIL: conffiles removed before purge" >&2
	exit 1
fi

# ---- purge ------------------------------------------------------------------
echo "=== Purge"
apt-get purge -y "$PKG" </dev/null
expect_absent /etc/intel_lpmd
status="$(dpkg-query -W -f='${db:Status-Status}' "$PKG" 2>/dev/null || true)"
if [[ -n "$status" && "$status" != not-installed ]]; then
	echo "FAIL: package state after purge: $status" >&2
	exit 1
fi

rm -f "$THERMAL_CONF"
if [[ -e "$work/thermal-conf.orig" ]]; then
	cp -a "$work/thermal-conf.orig" "$THERMAL_CONF"
fi

echo
echo "All package lifecycle checks passed."
