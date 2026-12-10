# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Frame extraction for the video-analysis benchmark.

Prefers ffmpeg/ffprobe (no Python deps); falls back to OpenCV when absent.
"""
import base64
import json
import shutil
import subprocess  # nosec B404 # required for local ffmpeg/ffprobe frame extraction
import tempfile
from pathlib import Path

JPEG_QUALITY = 80


def _have(tool: str) -> bool:
    return shutil.which(tool) is not None


def probe_duration(video: Path) -> float:
    """Duration in seconds, or 0.0 when it cannot be determined."""
    if _have("ffprobe"):
        out = subprocess.run(  # nosec B603, B607 # fixed ffprobe argv; trusted host PATH; no shell
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "json", str(video)],
            capture_output=True, text=True, check=True,
        )
        try:
            return float(json.loads(out.stdout)["format"]["duration"])
        except (KeyError, ValueError, json.JSONDecodeError):
            return 0.0
    try:
        import cv2
    except ImportError:
        return 0.0
    cap = cv2.VideoCapture(str(video))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
        count = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0
        return count / fps if fps > 0 else 0.0
    finally:
        cap.release()


def _timestamps(duration: float, n: int) -> list:
    """n evenly spaced sample points, avoiding the exact first/last frame."""
    if duration <= 0:
        return [0.0] * n
    step = duration / (n + 1)
    return [round(step * (i + 1), 3) for i in range(n)]


def _extract_ffmpeg(video: Path, stamps: list, width: int, out_dir: Path) -> list:
    paths = []
    for i, ts in enumerate(stamps):
        dst = out_dir / f"frame_{i:03d}.jpg"
        subprocess.run(  # nosec B603, B607 # fixed ffmpeg argv; trusted host PATH; no shell
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", str(ts),
             "-i", str(video), "-frames:v", "1",
             "-vf", f"scale={width}:-2", "-q:v", "4", "-y", str(dst)],
            check=True,
        )
        paths.append(dst)
    return paths


def _extract_opencv(video: Path, stamps: list, width: int, out_dir: Path) -> list:
    import cv2

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise RuntimeError(f"cannot open video: {video}")
    paths = []
    try:
        for i, ts in enumerate(stamps):
            cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000.0)
            ok, frame = cap.read()
            if not ok:
                continue
            h, w = frame.shape[:2]
            if w > width:
                frame = cv2.resize(frame, (width, max(2, int(h * width / w))),
                                   interpolation=cv2.INTER_AREA)
            dst = out_dir / f"frame_{i:03d}.jpg"
            cv2.imwrite(str(dst), frame,
                        [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
            paths.append(dst)
    finally:
        cap.release()
    if not paths:
        raise RuntimeError(f"no frames decoded from {video}")
    return paths


def extract_frames(video: Path, num_frames: int, width: int, out_dir=None) -> list:
    """Return paths to `num_frames` evenly spaced JPEG frames.

    When `out_dir` is None the frames land in a temp dir that the caller owns.
    """
    video = Path(video)
    if not video.is_file():
        raise FileNotFoundError(video)
    out_dir = Path(out_dir) if out_dir else Path(tempfile.mkdtemp(prefix="vidbench_"))
    out_dir.mkdir(parents=True, exist_ok=True)

    stamps = _timestamps(probe_duration(video), num_frames)
    if _have("ffmpeg"):
        return _extract_ffmpeg(video, stamps, width, out_dir)
    return _extract_opencv(video, stamps, width, out_dir)


def to_data_url(path: Path) -> str:
    b64 = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"
