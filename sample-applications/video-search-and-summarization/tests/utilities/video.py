# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import os
import shutil
import subprocess  # nosec B404 - fixed argv, no shell

import requests

from utilities.logs import TESTS_DIR

CLIP_DURATION_SEC = 60

# Open-source sample video (H.264 + AAC) from open-edge-platform/edge-ai-resources.
SAMPLE_VIDEO_NAME = "ParkingVideo.mp4"
SAMPLE_VIDEO_URL = f"https://github.com/open-edge-platform/edge-ai-resources/raw/main/videos/{SAMPLE_VIDEO_NAME}"
SAMPLE_VIDEO_CACHE = os.path.join(TESTS_DIR, ".cache", SAMPLE_VIDEO_NAME)


def fetch_sample_video(destination=SAMPLE_VIDEO_CACHE, url=SAMPLE_VIDEO_URL):
    """Download the open-source sample video once and reuse the cached copy."""
    if os.path.isfile(destination) and os.path.getsize(destination) > 0:
        return destination
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    partial = destination + ".part"
    try:
        with requests.get(url, stream=True, timeout=60) as response:
            response.raise_for_status()
            with open(partial, "wb") as handle:
                for chunk in response.iter_content(chunk_size=1 << 20):
                    handle.write(chunk)
        os.replace(partial, destination)
    except requests.exceptions.RequestException as exc:
        raise RuntimeError(f"Could not download sample video from {url}: {exc}") from exc
    finally:
        if os.path.exists(partial):
            os.remove(partial)
    return destination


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
