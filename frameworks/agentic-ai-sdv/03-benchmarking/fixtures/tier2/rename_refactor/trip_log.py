"""Trip logging: aggregate decoded signals over a drive."""

import logging

import telemetry

log = logging.getLogger(__name__)


def summarize(frames):
    """Return {signal_name: (min, max, samples)} for a list of frames."""
    stats = {}
    for can_id, payload in frames:
        # telemetry.parse_can_frame returns None for IDs we do not log
        signal = telemetry.parse_can_frame(can_id, payload)
        if signal is None:
            log.debug("parse_can_frame skipped unknown id 0x%03X", can_id)
            continue
        lo, hi, n = stats.get(signal.name, (signal.value, signal.value, 0))
        stats[signal.name] = (min(lo, signal.value), max(hi, signal.value), n + 1)
    return stats
