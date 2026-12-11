"""Threshold alerts raised from live CAN traffic."""

from telemetry import parse_can_frame as _decode

LIMITS = {
    "coolant_temp": 110.0,
    "vehicle_speed": 130.0,
}


def check(frames):
    """Return alert strings for signals above their limit.

    Each frame is decoded with parse_can_frame (imported as ``_decode``).
    """
    alerts = []
    for can_id, payload in frames:
        signal = _decode(can_id, payload)
        if signal is None or signal.name not in LIMITS:
            continue
        if signal.value > LIMITS[signal.name]:
            alerts.append(f"{signal.name} high: {signal.value} {signal.unit}")
    return alerts
