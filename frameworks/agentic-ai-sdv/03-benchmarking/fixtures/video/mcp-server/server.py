#!/usr/bin/env python3

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""MCP stdio server for video-analysis benchmarking.

Exposes one tool, ``analyze_video``, that samples frames from a video and sends
them to an OpenAI-compatible vision endpoint. It speaks the small subset of MCP
JSON-RPC needed by Hermes: initialize, tools/list, and tools/call.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

VIDEO_DIR = Path(__file__).resolve().parents[1]
BENCH_DIR = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(VIDEO_DIR))

from frames import extract_frames, probe_duration  # noqa: E402
from video_bench import (  # noqa: E402
    DEFAULT_PROMPT,
    SYSTEM_PROMPT,
    build_payload,
    run_once,
)

SERVER_INFO = {"name": "video-analysis-benchmark", "version": "0.1.0"}
PROTOCOL_VERSION = "2024-11-05"
TOOL_NAME = "analyze_video"


def _default_video() -> str:
    return str(VIDEO_DIR / "lion_480p.mp4")


def _abs_path(path: str) -> Path:
    p = Path(path).expanduser()
    if p.is_absolute():
        return p
    return (BENCH_DIR / p).resolve()


def _tool_schema() -> dict:
    return {
        "name": TOOL_NAME,
        "description": (
            "Extract frames from a video, send them to the configured vision "
            "model, and return a narrative description with benchmark metrics."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "video_path": {
                    "type": "string",
                    "description": "Absolute path or path relative to 03-benchmarking.",
                    "default": _default_video(),
                },
                "frames": {"type": "integer", "default": 8, "minimum": 1},
                "width": {"type": "integer", "default": 640, "minimum": 64},
                "max_tokens": {"type": "integer", "default": 512, "minimum": 1},
                "temperature": {"type": "number", "default": 0},
                "detail": {
                    "type": "string",
                    "enum": ["auto", "low", "high"],
                    "default": "auto",
                },
                "base_url": {
                    "type": "string",
                    "default": os.environ.get("BENCH_BASE_URL", "http://localhost:8000/v1"),
                },
                "model": {
                    "type": "string",
                    "default": os.environ.get("BENCH_MODEL", "Qwen3.6-35B-A3B"),
                },
                "prompt": {"type": "string", "default": DEFAULT_PROMPT},
                "timeout_sec": {"type": "number", "default": 600},
            },
        },
    }


def _send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _result(req_id, result: dict) -> None:
    _send({"jsonrpc": "2.0", "id": req_id, "result": result})


def _error(req_id, code: int, message: str) -> None:
    _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def _analyze_video(args: dict) -> dict:
    video = _abs_path(args.get("video_path") or _default_video())
    frames = int(args.get("frames", os.environ.get("VIDEO_BENCH_FRAMES", 8)))
    width = int(args.get("width", os.environ.get("VIDEO_BENCH_WIDTH", 640)))
    max_tokens = int(args.get("max_tokens", os.environ.get("VIDEO_BENCH_MAX_TOKENS", 512)))
    temperature = float(args.get("temperature", 0))
    detail = args.get("detail", os.environ.get("VIDEO_BENCH_DETAIL", "auto"))
    base_url = (args.get("base_url") or os.environ.get("BENCH_BASE_URL") or "http://localhost:8000/v1").rstrip("/")
    model = args.get("model") or os.environ.get("BENCH_MODEL") or "Qwen3.6-35B-A3B"
    prompt = args.get("prompt") or os.environ.get("VIDEO_BENCH_PROMPT") or DEFAULT_PROMPT
    timeout = float(args.get("timeout_sec", os.environ.get("VIDEO_BENCH_TIMEOUT", 600)))

    work = Path(tempfile.mkdtemp(prefix=f"mcp_video_{video.stem}_"))
    try:
        import time

        t0 = time.perf_counter()
        frame_paths = extract_frames(video, frames, width, work)
        extract_ms = (time.perf_counter() - t0) * 1000.0
        payload = build_payload(
            prompt,
            frame_paths,
            model,
            max_tokens,
            temperature,
            True,
            detail,
            SYSTEM_PROMPT,
            True,
        )
        payload_bytes = len(json.dumps(payload).encode("utf-8"))
        run = run_once(
            f"{base_url}/chat/completions",
            payload,
            timeout,
            True,
            len(frame_paths),
        )
        if not run.get("ok") and "HTTP 400" in run.get("error", "") and "chat_template_kwargs" in payload:
            payload.pop("chat_template_kwargs")
            payload_bytes = len(json.dumps(payload).encode("utf-8"))
            run = run_once(
                f"{base_url}/chat/completions",
                payload,
                timeout,
                True,
                len(frame_paths),
            )
        duration = probe_duration(video)
        if not run.get("ok"):
            raise RuntimeError(run.get("error", "video analysis failed"))
        metrics = {
            "video": str(video),
            "model": model,
            "base_url": base_url,
            "duration_sec": round(duration, 2),
            "frames": len(frame_paths),
            "frame_width": width,
            "frame_extract_ms": round(extract_ms, 2),
            "frame_extract_ms_per_frame": round(extract_ms / max(1, len(frame_paths)), 2),
            "request_mib": round(payload_bytes / (1024 * 1024), 2),
            "finish_reason": run.get("finish_reason"),
            "truncated": bool(run.get("truncated")),
            "ttft_ms": run.get("ttft_ms"),
            "decode_ms": run.get("decode_ms"),
            "e2e_ms": run.get("e2e_ms"),
            "prefill_tps": run.get("prefill_tps"),
            "decode_tps": run.get("decode_tps"),
            "output_tps": run.get("output_tps"),
            "prompt_tokens": run.get("prompt_tokens"),
            "completion_tokens": run.get("completion_tokens"),
            "prompt_tokens_per_frame": run.get("prompt_tokens_per_frame"),
        }
        wall_ms = extract_ms + (run.get("e2e_ms") or 0)
        metrics["wall_ms"] = round(wall_ms, 2)
        metrics["realtime_factor"] = round(duration / (wall_ms / 1000.0), 2) if duration and wall_ms else None
        return {"description": run.get("response", "").strip(), "metrics": metrics}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _tool_call(params: dict) -> dict:
    name = params.get("name")
    if name != TOOL_NAME:
        raise ValueError(f"unknown tool: {name}")
    result = _analyze_video(params.get("arguments") or {})
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(result, indent=2),
            }
        ]
    }


def handle(req: dict) -> None:
    method = req.get("method")
    req_id = req.get("id")
    if req_id is None:
        return
    try:
        if method == "initialize":
            _result(
                req_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                },
            )
        elif method == "tools/list":
            _result(req_id, {"tools": [_tool_schema()]})
        elif method == "tools/call":
            _result(req_id, _tool_call(req.get("params") or {}))
        else:
            _error(req_id, -32601, f"method not found: {method}")
    except Exception as e:  # noqa: BLE001
        traceback.print_exc(file=sys.stderr)
        _error(req_id, -32000, f"{type(e).__name__}: {e}")


def _read_messages():
    stream = sys.stdin.buffer
    while True:
        line = stream.readline()
        if not line:
            return
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(b"{"):
            yield json.loads(stripped.decode("utf-8"))
            continue

        headers = {}
        while stripped:
            key, _, val = stripped.decode("ascii", "replace").partition(":")
            headers[key.lower()] = val.strip()
            line = stream.readline()
            if not line:
                return
            stripped = line.strip()

        length = int(headers.get("content-length", "0"))
        if length <= 0:
            continue
        yield json.loads(stream.read(length).decode("utf-8"))


def main() -> int:
    for req in _read_messages():
        try:
            handle(req)
        except json.JSONDecodeError as e:
            _error(None, -32700, f"parse error: {e}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())