#!/usr/bin/env python3

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Generate a synthetic fixture clip under fixtures/video/clips/.

Scene: a box slides left-to-right while a counter and a colour-coded phase
label change, so a VLM has verifiable temporal content to describe.
"""
import argparse
from pathlib import Path

import cv2
import numpy as np

OUT = Path(__file__).resolve().parent / "clips"
PHASES = [
    ("LOADING", (60, 160, 240)),
    ("SCANNING", (80, 200, 120)),
    ("PACKING", (200, 140, 60)),
    ("SHIPPING", (80, 90, 220)),
]


def generate(path: Path, seconds: int, fps: int, width: int, height: int):
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps,
                             (width, height))
    if not writer.isOpened():
        raise RuntimeError(f"cannot open video writer for {path}")
    total = seconds * fps
    try:
        for i in range(total):
            t = i / total
            frame = np.full((height, width, 3), 245, dtype=np.uint8)
            label, color = PHASES[min(int(t * len(PHASES)), len(PHASES) - 1)]

            cv2.rectangle(frame, (0, 0), (width, 70), color, -1)
            cv2.putText(frame, f"Warehouse Line - {label}", (20, 46),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)

            belt_y = height - 120
            cv2.rectangle(frame, (0, belt_y), (width, belt_y + 40), (120, 120, 120), -1)
            x = int(40 + t * (width - 160))
            cv2.rectangle(frame, (x, belt_y - 70), (x + 100, belt_y), color, -1)
            cv2.rectangle(frame, (x, belt_y - 70), (x + 100, belt_y), (40, 40, 40), 2)

            cv2.putText(frame, f"t={i / fps:5.2f}s  count={i:04d}", (20, height - 30),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (30, 30, 30), 2)
            writer.write(frame)
    finally:
        writer.release()
    return path


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--name", default="warehouse_line.mp4")
    p.add_argument("--seconds", type=int, default=12)
    p.add_argument("--fps", type=int, default=15)
    p.add_argument("--width", type=int, default=960)
    p.add_argument("--height", type=int, default=540)
    a = p.parse_args()
    out = generate(OUT / a.name, a.seconds, a.fps, a.width, a.height)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
