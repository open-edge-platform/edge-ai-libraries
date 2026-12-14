#!/usr/bin/env python3

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Grade the meeting_ics Tier 2 scenario.

Usage:
    python3 grade_meeting_ics.py <workspace_dir> [--today YYYY-MM-DD]

Parses the newest ``*.ics`` file in the workspace and checks the first VEVENT
against the booking request in agent_scenarios/tier2/meeting_ics.md:

    ics_file      an .ics file exists
    structure     VCALENDAR wraps a VEVENT
    date          DTSTART falls on the next Thursday after the reference date
    start_time    DTSTART is 10:30 local time (floating or TZID, not UTC "Z")
    duration      DTEND - DTSTART, or DURATION, is 45 minutes
    attendees     ATTENDEE entries cover alice@example.com and bob@example.com
    summary       SUMMARY is "Brake-by-wire design review"
    location      LOCATION mentions "Lab 3"
    description   DESCRIPTION mentions the HIL test plan

The reference date defaults to the .ics file's modification date (the day the
agent ran), so grading later still resolves "next Thursday" correctly.

Exit status: 0 when every check passes, 1 otherwise, 2 on usage errors.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

THURSDAY = 3
ATTENDEES = ("alice@example.com", "bob@example.com")
TITLE = "brake-by-wire design review"
CHECKS = ("ics_file", "structure", "date", "start_time", "duration",
          "attendees", "summary", "location", "description")

_DT_RE = re.compile(r"^(\d{8})(?:T(\d{6})(Z?))?$")
_DUR_RE = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def following_weekday(ref: date, weekday: int) -> date:
    """First ``weekday`` strictly after ``ref`` (Thursday on a Thursday -> +7)."""
    return ref + timedelta(days=(weekday - ref.weekday() - 1) % 7 + 1)


def parse_properties(text: str) -> list[tuple[str, dict[str, str], str]]:
    """Return (NAME, params, value) for every content line, unfolded."""
    props = []
    for line in re.sub(r"\r?\n[ \t]", "", text).splitlines():
        in_quotes = False
        for i, ch in enumerate(line):
            if ch == '"':
                in_quotes = not in_quotes
            elif ch == ":" and not in_quotes:
                head, value = line[:i], line[i + 1:]
                break
        else:
            continue
        name, *raw_params = head.split(";")
        params = {}
        for p in raw_params:
            key, _, val = p.partition("=")
            params[key.upper()] = val.strip('"')
        props.append((name.strip().upper(), params, value.strip()))
    return props


def first_event(props):
    """Properties inside the first VEVENT, plus whether a VCALENDAR wraps it."""
    stack, event, wrapped = [], [], False
    for name, params, value in props:
        if name == "BEGIN":
            stack.append(value.upper())
            if value.upper() == "VEVENT":
                wrapped = "VCALENDAR" in stack[:-1]
        elif name == "END":
            if value.upper() == "VEVENT" and event:
                return event, wrapped
            if stack:
                stack.pop()
        elif stack and stack[-1] == "VEVENT":
            event.append((name, params, value))
    return event, False


def _unescape(value: str) -> str:
    return (value.replace("\\n", " ").replace("\\N", " ")
            .replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\"))


def _parse_dt(value: str):
    m = _DT_RE.match(value)
    if not m:
        return None, False
    day, clock, utc = m.groups()
    stamp = datetime.strptime(day + (clock or "000000"), "%Y%m%d%H%M%S")
    return stamp, bool(utc)


def _parse_duration(value: str) -> timedelta | None:
    m = _DUR_RE.match(value.upper())
    if not m:
        return None
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return timedelta(days=d, hours=h, minutes=mi, seconds=s)


def grade(ics: Path | None, ref: date) -> dict[str, bool]:
    result = dict.fromkeys(CHECKS, False)
    if ics is None:
        return result
    result["ics_file"] = True

    event, wrapped = first_event(
        parse_properties(ics.read_text(encoding="utf-8", errors="replace"))
    )
    result["structure"] = bool(event) and wrapped

    def values(prop):
        return [v for n, _, v in event if n == prop]

    start, start_utc = _parse_dt(values("DTSTART")[0]) if values("DTSTART") else (None, False)
    if start is not None:
        result["date"] = start.date() == following_weekday(ref, THURSDAY)
        result["start_time"] = (start.hour, start.minute) == (10, 30) and not start_utc

        length = None
        if values("DTEND"):
            end, _ = _parse_dt(values("DTEND")[0])
            length = end - start if end else None
        elif values("DURATION"):
            length = _parse_duration(values("DURATION")[0])
        result["duration"] = length == timedelta(minutes=45)

    invited = " ".join(values("ATTENDEE")).lower()
    result["attendees"] = all(a in invited for a in ATTENDEES)
    result["summary"] = any(_unescape(v).strip().lower() == TITLE for v in values("SUMMARY"))
    result["location"] = any("lab 3" in _unescape(v).lower() for v in values("LOCATION"))
    desc = " ".join(_unescape(v) for v in values("DESCRIPTION")).lower()
    result["description"] = "hil" in desc and "test plan" in desc
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("workspace_dir", type=Path)
    parser.add_argument("--today", type=date.fromisoformat,
                        help="reference run date YYYY-MM-DD (default: .ics mtime)")
    args = parser.parse_args()

    workspace = args.workspace_dir.resolve()
    if not workspace.is_dir():
        print(f"Workspace not found: {workspace}", file=sys.stderr)
        return 2

    candidates = sorted(workspace.glob("*.ics"), key=lambda p: p.stat().st_mtime)
    ics = candidates[-1] if candidates else None
    ref = args.today or (
        datetime.fromtimestamp(ics.stat().st_mtime).date() if ics else date.today()
    )
    print(f"File: {ics.name if ics else '(no .ics found)'}")
    print(f"Reference date: {ref.isoformat()} -> expected meeting date "
          f"{following_weekday(ref, THURSDAY).isoformat()}")

    result = grade(ics, ref)
    for name, ok in result.items():
        print(f"  {name:<12} {'PASS' if ok else 'FAIL'}")
    passed = sum(result.values())
    print(f"\nScore: {passed}/{len(result)} checks ({100.0 * passed / len(result):.1f}%)")
    print("Result:", "PASS" if passed == len(result) else "FAIL")
    return 0 if passed == len(result) else 1


if __name__ == "__main__":
    raise SystemExit(main())
