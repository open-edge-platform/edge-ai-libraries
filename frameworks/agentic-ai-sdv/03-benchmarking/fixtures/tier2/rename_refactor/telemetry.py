"""Helpers for turning raw CAN bus frames into engineering values."""

from collections import namedtuple

Signal = namedtuple("Signal", "name value unit")

# Arbitration IDs understood by parse_can_frame: id -> (name, scale, offset, unit)
_SIGNALS = {
    0x0C1: ("vehicle_speed", 0.01, 0.0, "km/h"),
    0x1A0: ("battery_soc", 0.5, 0.0, "%"),
    0x2F3: ("coolant_temp", 1.0, -40.0, "degC"),
}


def parse_can_frame(can_id, payload):
    """Decode one CAN frame into a Signal.

    The first two payload bytes carry the raw value, big-endian. The raw
    value is converted with ``raw * scale + offset``.

    Args:
        can_id: 11-bit arbitration ID.
        payload: Frame data as bytes.

    Returns:
        A Signal, or None when the ID is not known to parse_can_frame.
    """
    spec = _SIGNALS.get(can_id)
    if spec is None:
        return None
    name, scale, offset, unit = spec
    raw = int.from_bytes(payload[:2], "big")
    return Signal(name, round(raw * scale + offset, 2), unit)


__all__ = ["Signal", "parse_can_frame"]
