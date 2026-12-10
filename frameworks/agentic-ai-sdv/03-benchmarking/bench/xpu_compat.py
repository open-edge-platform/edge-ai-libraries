"""xpu-smi CLI compatibility shim.

Newer xpu-smi builds (the one shipped with the Arc Pro B70 stack) dropped the
legacy short flags ``-d/-m/-n`` and no longer accept ``--device -1`` to mean
"all devices". They expose ``--device/--metrics/--number`` instead and require
one device per invocation.

``dump()`` below emits the same CSV text the old ``dump -d -1`` produced, so the
existing parsers keep working.
"""
import re
import subprocess  # nosec B404 # required for local GPU telemetry

_devices_cache = None


def _discover(xpu_bin):
    """Return the list of device indices xpu-smi reports."""
    global _devices_cache
    if _devices_cache is not None:
        return _devices_cache
    devs = []
    try:
        out = subprocess.check_output([xpu_bin, "discovery"], text=True,  # nosec B603 # operator-selected tool; no shell
                                      timeout=15, stderr=subprocess.DEVNULL)
        for m in re.finditer(r"^\s*(\d+)\s+Device Name:", out, re.M):
            devs.append(int(m.group(1)))
    except Exception:  # noqa: BLE001  # nosec B110
        # Discovery is optional; probe fallback indices below.
        pass
    if not devs:
        # Fall back to probing the two most likely indices.
        for d in (0, 1):
            try:
                subprocess.check_output([xpu_bin, "stats", "--device", str(d)],  # nosec B603 # operator-selected tool; no shell
                                        text=True, timeout=10,
                                        stderr=subprocess.DEVNULL)
                devs.append(d)
            except Exception:  # noqa: BLE001  # nosec B110
                # An unavailable device must not prevent probing the next one.
                pass
    # _discover() reads this cache on later calls to avoid repeating device discovery.
    # codeql[py/unused-global-variable]
    _devices_cache = devs
    return devs


def dump(xpu_bin, metrics, count, timeout=15):
    """Legacy-compatible ``xpu-smi dump`` across all devices.

    The legacy ``dump -d -1`` sampled every device in one shot, so all devices
    shared a timestamp and callers could group rows by timestamp to get a
    per-instant, cross-device reading. Sampling per device breaks that, so rows
    are re-aligned here: the Nth sample of every device is rewritten to share
    the Nth timestamp. Callers grouping by timestamp keep working.

    Returns CSV text (one header line, then data rows), or "" when nothing
    could be sampled.
    """
    header = None
    per_dev = []  # [(dev, [(ts, rest), ...]), ...]
    for dev in _discover(xpu_bin):
        try:
            out = subprocess.check_output(  # nosec B603 # operator-selected tool and metric argv; no shell
                [xpu_bin, "dump", "--device", str(dev),
                 "--metrics", str(metrics), "--number", str(count)],
                text=True, timeout=timeout, stderr=subprocess.DEVNULL)
        except Exception:  # noqa: BLE001  # nosec B112
            # Preserve samples from other devices when one is unavailable.
            continue
        rows = []
        for line in out.splitlines():
            if not line.strip():
                continue
            if line.lower().lstrip().startswith("timestamp"):
                if header is None:
                    header = line
                continue
            parts = line.split(",", 1)
            if len(parts) != 2:
                continue
            rows.append((parts[0].strip(), parts[1]))
        if rows:
            per_dev.append((dev, rows))
    if not per_dev:
        return ""

    # Canonical timestamp per round, taken from the first device that has it.
    rounds = max(len(r) for _, r in per_dev)
    canon = []
    for i in range(rounds):
        canon.append(next((r[i][0] for _, r in per_dev if i < len(r)), None))

    lines = [header] if header else []
    for i in range(rounds):
        for _, rows in per_dev:
            if i < len(rows):
                lines.append("%s,%s" % (canon[i], rows[i][1]))
    return "\n".join(lines) + "\n"
