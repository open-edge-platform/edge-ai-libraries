#!/bin/bash
# Host-side preconditioning for Tier 0 baseline (CPU governor + optional GPU clock lock).
# Vendor setup_perf.sh targets legacy xpu-smi table output; newer stacks (e.g. Panther Lake
# Arc B390) use a different discovery layout and can pass device id -1. This script parses
# both formats and never fails the baseline when GPU frequency lock is unsupported.
set -uo pipefail

VERBOSE=0
for arg in "$@"; do
	case "$arg" in
	--verbose) VERBOSE=1 ;;
	esac
done

log() {
	if [[ "$VERBOSE" -eq 1 ]]; then
		echo "$@"
	fi
}

declare -A BDF2DEV=()
dev_index=""

map_xpu_smi_discovery() {
	local line bdf short_bdf
	while read -r line; do
		# New discovery layout (2026+): "  0             Device Name: ..."
		if [[ "$line" =~ ^[[:space:]]*([0-9]+)[[:space:]]+Device[[:space:]]+Name: ]]; then
			dev_index="${BASH_REMATCH[1]}"
			log "[DISCOVERY] device index $dev_index (Device Name line)"
		fi
		# Legacy table layout: "| 0 | Device Name |"
		if [[ "$line" =~ \|[[:space:]]*([0-9]+)[[:space:]]*\|[[:space:]]*Device[[:space:]]+Name ]]; then
			dev_index="${BASH_REMATCH[1]}"
			log "[DISCOVERY] device index $dev_index (table header)"
		fi
		if [[ "$line" =~ PCI\ BDF\ Address:[[:space:]]*([0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-9]) ]]; then
			bdf="${BASH_REMATCH[1]}"
			short_bdf="${bdf#0000:}"
			if [[ -n "$dev_index" ]]; then
				BDF2DEV["$bdf"]="$dev_index"
				BDF2DEV["$short_bdf"]="$dev_index"
				log "[DISCOVERY] PCI $bdf -> xpu-smi device $dev_index"
			fi
		fi
	done < <(xpu-smi discovery 2>/dev/null || true)
}

gpu_freq_configured=0
configure_gpu_clocks() {
	local maxf freqdir tile bdf dev key max_freq found_any=0
	map_xpu_smi_discovery

	while IFS= read -r -d '' maxf; do
		found_any=1
		freqdir=$(dirname "$maxf")
		tile=$(basename "$(dirname "$(dirname "$freqdir")")" | sed 's/tile//')
		bdf=$(echo "$maxf" | grep -oE '[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-9]' | tail -n 1)
		[[ -n "$bdf" ]] || continue

		dev="${BDF2DEV[$bdf]:-}"
		if [[ -z "$dev" ]]; then
			short="${bdf#0000:}"
			dev="${BDF2DEV[$short]:-}"
		fi
		if [[ -z "$dev" || ! "$dev" =~ ^[0-9]+$ ]]; then
			log "[SKIP] PCI $bdf — no xpu-smi device id"
			continue
		fi

		key="${dev}-${tile}"
		[[ -n "${CONFIGURED[$key]:-}" ]] && continue
		CONFIGURED["$key"]=1

		if [[ -f "$freqdir/rp0_freq" ]]; then
			max_freq=$(cat "$freqdir/rp0_freq")
		else
			max_freq=$(cat "$maxf")
		fi

		# Newer xpu-smi builds dropped the short -d flag (use --device) and
		# reject a zero-width range: min must be strictly less than max. Try
		# the exact pin first, then the narrowest band that still ends at
		# max_freq, which pins the clock to the top bin in practice.
		min_band=$(( max_freq - 50 ))
		[[ "$min_band" -lt 0 ]] && min_band=0
		if sudo xpu-smi config --device "$dev" -t "$tile" --frequencyrange "${max_freq},${max_freq}" 2>/dev/null; then
			echo "SET: PCI=$bdf, card=$dev, tile=$tile, frequency=${max_freq} MHz"
			gpu_freq_configured=1
		elif sudo xpu-smi config --device "$dev" -t "$tile" --frequencyrange "${min_band},${max_freq}" 2>/dev/null; then
			echo "SET: PCI=$bdf, card=$dev, tile=$tile, frequency=${min_band}-${max_freq} MHz (narrow band; exact pin rejected)"
			gpu_freq_configured=1
		else
			echo "[WARN] xpu-smi config failed for PCI=$bdf card=$dev tile=$tile; GPU clock not locked." >&2
			echo "[WARN]   Retry manually to see the error: sudo xpu-smi config --device $dev -t $tile --frequencyrange ${min_band},${max_freq}" >&2
		fi
	done < <(find /sys/devices -type f -name max_freq -path "*tile*/gt*/freq*" -print0 2>/dev/null)

	if [[ "$found_any" -eq 0 ]]; then
		echo "[INFO] No GPU frequency sysfs nodes found; GPU clock lock not applied." >&2
	fi
}

declare -A CONFIGURED=()
configure_gpu_clocks

echo "Set CPU to performance mode"
echo performance | sudo tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor >/dev/null
echo 0 | sudo tee /sys/devices/system/cpu/cpu*/power/energy_perf_bias >/dev/null 2>&1 || true

if [[ "$gpu_freq_configured" -eq 0 ]]; then
	echo "[WARN] GPU frequency was not locked; baseline will be flagged calibrated=false for GPU clock." >&2
	exit 2
fi
exit 0
