"""Text dashboard for the instrument cluster simulator."""

from telemetry import parse_can_frame


def render_gauges(frames):
    """Return one display line per decodable frame.

    Frames are (can_id, payload) pairs; anything parse_can_frame cannot
    decode is left off the dashboard.
    """
    lines = []
    for can_id, payload in frames:
        signal = parse_can_frame(can_id, payload)
        if signal is None:
            continue
        lines.append(f"{signal.name:>14}: {signal.value:8.2f} {signal.unit}")
    return "\n".join(lines)
