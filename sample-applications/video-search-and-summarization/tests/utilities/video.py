# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import shutil
import subprocess  # nosec B404 - fixed argv, no shell

CLIP_DURATION_SEC = 60


def make_clip(source, destination, duration_sec=CLIP_DURATION_SEC):
    """Loop ``source`` into a ``duration_sec`` clip (video + audio) at ``destination``."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required to build the 60-second test clip but was not found in PATH.")
    cmd = [
        ffmpeg, "-y", "-v", "error",
        "-stream_loop", "-1", "-i", str(source),
        "-t", str(duration_sec),
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart",
        str(destination),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=300)  # nosec B603
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed to build {destination}: {result.stderr.strip()}")
    return destination
