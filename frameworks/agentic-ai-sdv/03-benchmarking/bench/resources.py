# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Background resource + power sampler.

Samples CPU utilisation and system memory from /proc, and CPU-package power
from Intel RAPL energy counters (if readable). Also polls xpu-smi for GPU
utilisation % and VRAM used (MiB) when available. Runs in threads; call
window() to summarise a labelled time window (e.g. 'idle', 'load').
"""
import os
import glob
import shutil
import time
import threading

from . import config
from . import xpu_compat


def _read_cpu_times():
    with open("/proc/stat") as f:
        parts = f.readline().split()[1:]
    vals = list(map(int, parts))
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)  # idle + iowait
    total = sum(vals)
    return total, idle


def _read_mem_used_gb():
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, _, v = line.partition(":")
            info[k] = int(v.split()[0])  # kB
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", 0)
    used_kb = total - avail
    return used_kb / (1024 * 1024), total / (1024 * 1024)


def _rapl_domains():
    """Return list of readable (name, energy_path, max_uj) RAPL domains."""
    domains = []
    for path in glob.glob(os.path.join(config.RAPL_BASE, "intel-rapl:*")):
        energy = os.path.join(path, "energy_uj")
        if not os.access(energy, os.R_OK):
            continue
        try:
            with open(os.path.join(path, "name")) as f:
                name = f.read().strip()
            with open(os.path.join(path, "max_energy_range_uj")) as f:
                max_uj = int(f.read().strip())
        except OSError:
            continue
        domains.append((name, energy, max_uj))
    return domains


def _read_energy_uj(path):
    try:
        with open(path) as f:
            return int(f.read().strip())
    except OSError:
        return None


def _parse_xpu_dump(text, metric_idx):
    """Parse one column (0-based after Timestamp,DeviceId) from xpu-smi CSV.

    Returns a dict {dev_id: float} for the most recent timestamp row."""
    by_ts = {}
    for line in (text or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3 or parts[0].lower().startswith("timestamp"):
            continue
        try:
            ts = parts[0]
            dev = int(parts[1])
            val = float(parts[2 + metric_idx])
        except (ValueError, IndexError):
            continue
        if ts not in by_ts:
            by_ts[ts] = {}
        by_ts[ts][dev] = val
    if not by_ts:
        return {}
    # Bucket by second so both GPUs (which may have slightly different
    # sub-millisecond timestamps) are always merged into one reading.
    # Sort lexicographically (HH:MM:SS format sorts correctly).
    last_ts = sorted(by_ts)[-1]
    merged = {}
    for ts, devs in by_ts.items():
        if ts.split(".")[0] == last_ts.split(".")[0]:
            merged.update(devs)
    return merged


class Sampler:
    def __init__(self):
        self._stop = threading.Event()
        self._thread = None
        self._xpu_thread = None
        self._lock = threading.Lock()
        # CPU/mem/power samples: (t, cpu_pct, mem_gb, power_w or None)
        self.samples = []
        # GPU util/VRAM samples: (t, gpu_util_pct_total, vram_used_mib_total,
        #                          per_dev_util, per_dev_vram)
        self.gpu_samples = []
        self.rapl = _rapl_domains()
        self.rapl_available = len(self.rapl) > 0
        self.mem_total_gb = _read_mem_used_gb()[1]
        xpu_bin = getattr(config, "XPU_SMI", "xpu-smi")
        self.xpu_available = shutil.which(xpu_bin) is not None
        self._xpu_bin = xpu_bin

    def _loop(self):
        last_total, last_idle = _read_cpu_times()
        last_energy = {p: _read_energy_uj(p) for _, p, _ in self.rapl}
        last_t = time.perf_counter()
        while not self._stop.is_set():
            time.sleep(config.SAMPLE_INTERVAL_SEC)
            now = time.perf_counter()
            total, idle = _read_cpu_times()
            dt_total = total - last_total
            dt_idle = idle - last_idle
            cpu_pct = 100.0 * (1 - dt_idle / dt_total) if dt_total > 0 else 0.0
            last_total, last_idle = total, idle

            mem_gb = _read_mem_used_gb()[0]

            power_w = None
            if self.rapl:
                elapsed = now - last_t
                watts = 0.0
                valid = elapsed > 0
                for name, path, max_uj in self.rapl:
                    e = _read_energy_uj(path)
                    prev = last_energy.get(path)
                    if e is None or prev is None:
                        valid = False
                        continue
                    de = e - prev
                    if de < 0:  # counter wrapped
                        de += max_uj + 1
                    watts += (de / 1e6) / elapsed
                    last_energy[path] = e
                if valid:
                    power_w = watts
            last_t = now

            with self._lock:
                self.samples.append((now, cpu_pct, mem_gb, power_w))

    def _xpu_loop(self):
        """Poll xpu-smi every ~2s for VRAM used (metric 18) and optionally
        GPU util% (metric 0, returns N/A on Arc B70 — silently skipped).
        Runs as a separate daemon thread so a slow xpu-smi call never blocks
        the CPU/mem sampler."""
        # Probe once at startup: does metric 0 (GPU util%) return real values?
        self._gpu_util_supported = False
        try:
            probe = xpu_compat.dump(self._xpu_bin, "0", 1, timeout=10)
            for line in probe.splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 3 and not parts[0].lower().startswith("timestamp"):
                    try:
                        v = float(parts[2])
                        if v >= 0:
                            self._gpu_util_supported = True
                    except ValueError:
                        pass  # N/A → not supported
        except Exception:  # noqa: BLE001  # nosec B110
            # Optional GPU probe; failure retains VRAM-only sampling.
            pass

        metrics = "0,18" if self._gpu_util_supported else "18"
        interval = max(2.0, config.SAMPLE_INTERVAL_SEC * 2)
        while not self._stop.is_set():
            time.sleep(interval)
            try:
                out = xpu_compat.dump(self._xpu_bin, metrics, 1, timeout=12)
            except Exception:  # noqa: BLE001  # nosec B112
                # Optional telemetry; retry at the next sampling interval.
                continue
            now = time.perf_counter()
            if self._gpu_util_supported:
                util_by_dev = _parse_xpu_dump(out, 0)  # col 0 → GPU util %
                vram_by_dev = _parse_xpu_dump(out, 1)  # col 1 → VRAM used MiB
            else:
                util_by_dev = {}
                vram_by_dev = _parse_xpu_dump(out, 0)  # col 0 → VRAM used MiB
            if not vram_by_dev:
                continue
            vram_total = sum(vram_by_dev.values())
            util_total = (sum(util_by_dev.values()) / max(len(util_by_dev), 1)
                          if util_by_dev else None)
            with self._lock:
                self.gpu_samples.append((now, util_total, vram_total,
                                         dict(util_by_dev), dict(vram_by_dev)))

    def start(self):
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        if self.xpu_available:
            self._xpu_thread = threading.Thread(target=self._xpu_loop, daemon=True)
            self._xpu_thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        if self._xpu_thread:
            self._xpu_thread.join(timeout=5)

    def mark(self):
        """Return current perf_counter for window boundaries."""
        return time.perf_counter()

    def window(self, t0, t1):
        """Summarise CPU/mem/power samples in [t0, t1]."""
        with self._lock:
            sel = [s for s in self.samples if t0 <= s[0] <= t1]
        if not sel:
            return {
                "cpu_avg_pct": None, "cpu_peak_pct": None,
                "mem_avg_gb": None, "mem_peak_gb": None,
                "power_avg_watts": None, "power_peak_watts": None,
                "samples": 0,
            }
        cpu = [s[1] for s in sel]
        mem = [s[2] for s in sel]
        pw = [s[3] for s in sel if s[3] is not None]
        return {
            "cpu_avg_pct": round(sum(cpu) / len(cpu), 1),
            "cpu_peak_pct": round(max(cpu), 1),
            "mem_avg_gb": round(sum(mem) / len(mem), 2),
            "mem_peak_gb": round(max(mem), 2),
            "power_avg_watts": round(sum(pw) / len(pw), 1) if pw else None,
            "power_peak_watts": round(max(pw), 1) if pw else None,
            "samples": len(sel),
        }

    def gpu_window(self, t0, t1):
        """Summarise GPU util% and VRAM used (MiB) for samples in [t0, t1].

        Returns avg/max across the window for total and per-device."""
        with self._lock:
            sel = [s for s in self.gpu_samples if t0 <= s[0] <= t1]
        null = {
            "gpu_util_avg_pct": None, "gpu_util_max_pct": None,
            "vram_used_avg_mib": None, "vram_used_max_mib": None,
            "vram_used_avg_gb": None, "vram_used_max_gb": None,
            "per_device_util_avg_pct": {}, "per_device_vram_avg_mib": {},
            "gpu_samples": 0,
        }
        if not sel:
            return null
        utils = [s[1] for s in sel if s[1] is not None]
        vrams = [s[2] for s in sel]

        # Per-device avg
        all_devs = set()
        for s in sel:
            all_devs.update(s[3].keys())  # util_by_dev keys
            all_devs.update(s[4].keys())  # vram_by_dev keys
        per_dev_util = {}
        per_dev_vram = {}
        for d in sorted(all_devs):
            u_vals = [s[3].get(d) for s in sel if d in s[3]]
            v_vals = [s[4].get(d) for s in sel if d in s[4]]
            per_dev_util[str(d)] = round(sum(u_vals) / len(u_vals), 1) if u_vals else None
            per_dev_vram[str(d)] = round(sum(v_vals) / len(v_vals), 1) if v_vals else None

        return {
            "gpu_util_avg_pct": round(sum(utils) / len(utils), 1) if utils else None,
            "gpu_util_max_pct": round(max(utils), 1) if utils else None,
            "vram_used_avg_mib": round(sum(vrams) / len(vrams), 1),
            "vram_used_max_mib": round(max(vrams), 1),
            "vram_used_avg_gb": round(sum(vrams) / len(vrams) / 1024, 2),
            "vram_used_max_gb": round(max(vrams) / 1024, 2),
            "per_device_util_avg_pct": per_dev_util,
            "per_device_vram_avg_mib": per_dev_vram,
            "gpu_samples": len(sel),
        }
