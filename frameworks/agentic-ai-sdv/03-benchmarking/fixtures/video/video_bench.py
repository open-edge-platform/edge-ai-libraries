#!/usr/bin/env python3

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Video-analysis benchmark: sample frames from a video and time a VLM's answer.

Frames are extracted locally and sent as base64 image_url parts to any
OpenAI-compatible /v1/chat/completions endpoint (vLLM, OVMS, Hermes gateway).

Example:
    python3 video_bench.py --video clips/demo.mp4 \
        --base-url http://localhost:8000/v1 --model Qwen3.6-35B-A3B \
        --frames 8 --runs 3 --json results.json
"""
import argparse
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from frames import extract_frames, probe_duration, to_data_url

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
SYSTEM_PROMPT = (
    "You are a video analyst. Reply with the final answer only: no reasoning, "
    "no outlines, no headings, no bullet points, and no per-frame breakdown."
)
DEFAULT_PROMPT = (
    "The images are frames sampled in chronological order from a single video. "
    "Write one flowing narrative paragraph describing the video as a continuous "
    "scene: the setting, the main subjects, and how the action develops from "
    "beginning to end. Do not mention frames, images, or that you are analysing "
    "stills. Do not use lists or section headings. Answer in under 150 words."
)


def build_payload(prompt, frame_paths, model, max_tokens, temperature, stream, detail,
                  system=SYSTEM_PROMPT, disable_thinking=True):
    parts = [{"type": "text", "text": prompt}]
    for p in frame_paths:
        parts.append({
            "type": "image_url",
            "image_url": {"url": to_data_url(p), "detail": detail},
        })
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": parts})
    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if stream:
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}
    if disable_thinking:
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    return payload


# Local inference endpoints must not be routed through a corporate proxy.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def use_env_proxies():
    global _OPENER
    _OPENER = urllib.request.build_opener()


def _request(url, payload, timeout):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    return _OPENER.open(req, timeout=timeout)


def call_stream(url, payload, timeout):
    start = time.perf_counter()
    first = None
    text = []
    chunks = 0
    usage = {}
    finish = None
    with _request(url, payload, timeout) as resp:
        for raw in resp:
            line = raw.decode("utf-8").strip()
            if not line.startswith("data:"):
                continue
            body = line[5:].strip()
            if body == "[DONE]":
                break
            try:
                obj = json.loads(body)
            except json.JSONDecodeError:
                continue
            if obj.get("usage"):
                usage = obj["usage"]
            for ch in obj.get("choices", []):
                if ch.get("finish_reason"):
                    finish = ch["finish_reason"]
                piece = (ch.get("delta") or {}).get("content")
                if piece:
                    if first is None:
                        first = time.perf_counter()
                    chunks += 1
                    text.append(piece)
    end = time.perf_counter()
    return {
        "start": start, "first": first, "end": end, "finish": finish,
        "text": "".join(text), "chunks": chunks, "usage": usage,
    }


def call_blocking(url, payload, timeout):
    start = time.perf_counter()
    with _request(url, payload, timeout) as resp:
        obj = json.loads(resp.read().decode("utf-8"))
    end = time.perf_counter()
    choices = obj.get("choices") or [{}]
    text = (choices[0].get("message") or {}).get("content") or ""
    return {
        "start": start, "first": None, "end": end,
        "finish": choices[0].get("finish_reason"),
        "text": text, "chunks": 0, "usage": obj.get("usage") or {},
    }


def run_once(url, payload, timeout, stream, frames):
    call = call_stream if stream else call_blocking
    try:
        r = call(url, payload, timeout)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:400]
        return {"ok": False, "error": f"HTTP {e.code}: {detail}"}
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    usage = r["usage"] or {}
    out_tokens = usage.get("completion_tokens") or r["chunks"]
    prompt_tokens = usage.get("prompt_tokens")
    e2e_ms = (r["end"] - r["start"]) * 1000.0
    ttft_ms = (r["first"] - r["start"]) * 1000.0 if r["first"] else None
    decode_ms = e2e_ms - ttft_ms if ttft_ms is not None else None

    out = {
        "ok": True,
        "finish_reason": r["finish"],
        "truncated": r["finish"] == "length",
        "ttft_ms": round(ttft_ms, 2) if ttft_ms is not None else None,
        "decode_ms": round(decode_ms, 2) if decode_ms is not None else None,
        "e2e_ms": round(e2e_ms, 2),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": out_tokens or None,
        "total_tokens": usage.get("total_tokens"),
        "output_tps": round(out_tokens / (e2e_ms / 1000.0), 2) if out_tokens else None,
        "response": r["text"],
    }
    # Decode-only rate isolates generation speed from multimodal prefill cost.
    if out_tokens and decode_ms and decode_ms > 0:
        out["decode_tps"] = round(out_tokens / (decode_ms / 1000.0), 2)
    if prompt_tokens and frames:
        out["prompt_tokens_per_frame"] = round(prompt_tokens / frames, 1)
    if ttft_ms is not None and frames:
        out["ttft_ms_per_frame"] = round(ttft_ms / frames, 2)
    if prompt_tokens and ttft_ms:
        out["prefill_tps"] = round(prompt_tokens / (ttft_ms / 1000.0), 2)
    return out


def _pct(vals, q):
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((len(s) - 1) * q))))
    return s[idx]


def summarize(runs):
    ok = [r for r in runs if r["ok"]]
    if not ok:
        return {"runs": len(runs), "ok": 0,
                "errors": [r["error"] for r in runs if not r["ok"]]}

    def agg(key):
        vals = [r[key] for r in ok if r.get(key) is not None]
        if not vals:
            return None
        return {
            "mean": round(statistics.fmean(vals), 2),
            "median": round(statistics.median(vals), 2),
            "p90": round(_pct(vals, 0.9), 2),
            "min": round(min(vals), 2),
            "max": round(max(vals), 2),
            "stdev": round(statistics.stdev(vals), 2) if len(vals) > 1 else 0.0,
        }

    return {
        "runs": len(runs),
        "ok": len(ok),
        "truncated": sum(1 for r in ok if r.get("truncated")),
        "ttft_ms": agg("ttft_ms"),
        "ttft_ms_per_frame": agg("ttft_ms_per_frame"),
        "decode_ms": agg("decode_ms"),
        "e2e_ms": agg("e2e_ms"),
        "prefill_tps": agg("prefill_tps"),
        "decode_tps": agg("decode_tps"),
        "output_tps": agg("output_tps"),
        "prompt_tokens": agg("prompt_tokens"),
        "prompt_tokens_per_frame": agg("prompt_tokens_per_frame"),
        "completion_tokens": agg("completion_tokens"),
    }


def collect_videos(target: Path):
    if target.is_dir():
        return sorted(p for p in target.iterdir() if p.suffix.lower() in VIDEO_EXTS)
    return [target]


_METRIC_ROWS = [
    ("TTFT (prefill)", "ttft_ms", "ms"),
    ("TTFT per frame", "ttft_ms_per_frame", "ms"),
    ("Decode time", "decode_ms", "ms"),
    ("E2E latency", "e2e_ms", "ms"),
    ("Prefill throughput", "prefill_tps", "tok/s"),
    ("Decode throughput", "decode_tps", "tok/s"),
    ("Output throughput", "output_tps", "tok/s"),
    ("Prompt tokens", "prompt_tokens", "tok"),
    ("Prompt tok/frame", "prompt_tokens_per_frame", "tok"),
    ("Completion tokens", "completion_tokens", "tok"),
]


def print_report(result, args):
    name = Path(result["video"]).name
    s = result["summary"]
    print(f"\n=== {name} ===")
    if not s.get("ok"):
        print(f"all {s['runs']} run(s) failed")
        for e in s.get("errors", [])[:1]:
            print(f"  {e}")
        return

    print(f"video       : {result['duration_sec']}s | {result['frames']} frames "
          f"@ {result['frame_width']}px "
          f"({result['frames_per_video_sec']} frames/video-sec)")
    print(f"request     : {result['request_mib']} MiB payload | "
          f"frame extract {result['frame_extract_ms']}ms "
          f"({result['frame_extract_ms_per_frame']}ms/frame)")
    print(f"runs        : {s['ok']}/{s['runs']} ok | truncated {s['truncated']} "
          f"(max_tokens={args.max_tokens})")
    if result.get("realtime_factor") is not None:
        print(f"pipeline    : wall {result['wall_ms_median']}ms/video | "
              f"realtime factor {result['realtime_factor']}x")

    print(f"\n{'metric':<20}{'median':>11}{'mean':>11}{'p90':>11}"
          f"{'min':>11}{'max':>11}  unit")
    print("-" * 82)
    for label, key, unit in _METRIC_ROWS:
        a = s.get(key)
        if not a:
            continue
        print(f"{label:<20}{a['median']:>11}{a['mean']:>11}{a['p90']:>11}"
              f"{a['min']:>11}{a['max']:>11}  {unit}")

    if args.print_response:
        first_ok = next(x for x in result["runs"] if x["ok"])
        print(f"\n--- response (run 1, finish_reason="
              f"{first_ok.get('finish_reason')}) ---\n{first_ok['response']}\n")


def bench_video(video, args, url):
    work = Path(args.frame_dir) / video.stem if args.frame_dir else \
        Path(tempfile.mkdtemp(prefix=f"vidbench_{video.stem}_"))
    t0 = time.perf_counter()
    frame_paths = extract_frames(video, args.frames, args.width, work)
    extract_ms = (time.perf_counter() - t0) * 1000.0

    payload = build_payload(args.prompt, frame_paths, args.model, args.max_tokens,
                            args.temperature, not args.no_stream, args.detail,
                            "" if args.no_system else args.system,
                            not args.thinking)
    payload_bytes = len(json.dumps(payload).encode("utf-8"))

    runs = []
    for i in range(args.runs):
        print(f"  run {i + 1}/{args.runs} ...", end=" ", flush=True)
        r = run_once(url, payload, args.timeout, not args.no_stream,
                     len(frame_paths))
        # Not every server accepts chat_template_kwargs; drop it and retry once.
        if not r["ok"] and "HTTP 400" in r["error"] and "chat_template_kwargs" in payload:
            payload.pop("chat_template_kwargs")
            payload_bytes = len(json.dumps(payload).encode("utf-8"))
            print("(server rejected enable_thinking=false, retrying without it)",
                  end=" ", flush=True)
            r = run_once(url, payload, args.timeout, not args.no_stream,
                         len(frame_paths))
        if r["ok"]:
            ttft = f"{r['ttft_ms']}ms" if r["ttft_ms"] is not None else "n/a"
            trunc = " [truncated]" if r.get("truncated") else ""
            print(f"e2e={r['e2e_ms']}ms ttft={ttft} "
                  f"in={r['prompt_tokens']} out={r['completion_tokens']}{trunc}")
        else:
            print(f"FAILED: {r['error']}")
        runs.append(r)

    if not args.keep_frames and not args.frame_dir:
        shutil.rmtree(work, ignore_errors=True)

    duration = probe_duration(video)
    summary = summarize(runs)
    result = {
        "video": str(video),
        "duration_sec": round(duration, 2),
        "frames": len(frame_paths),
        "frame_width": args.width,
        "frames_per_video_sec": round(len(frame_paths) / duration, 3) if duration else None,
        "frame_extract_ms": round(extract_ms, 2),
        "frame_extract_ms_per_frame": round(extract_ms / max(1, len(frame_paths)), 2),
        "request_bytes": payload_bytes,
        "request_mib": round(payload_bytes / (1024 * 1024), 2),
        "thinking_disabled": "chat_template_kwargs" in payload,
        "summary": summary,
        "runs": runs,
    }
    if summary.get("ok") and summary.get("e2e_ms"):
        wall_ms = extract_ms + summary["e2e_ms"]["median"]
        result["wall_ms_median"] = round(wall_ms, 2)
        if duration:
            # >1 means the pipeline analyses faster than the clip plays.
            result["realtime_factor"] = round(duration / (wall_ms / 1000.0), 2)
    return result


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--video", required=True,
                   help="video file or directory of videos")
    p.add_argument("--base-url", default=os.environ.get("BENCH_BASE_URL",
                                                        "http://localhost:8000/v1"))
    p.add_argument("--model", default=os.environ.get("BENCH_MODEL", "Qwen3.6-35B-A3B"))
    p.add_argument("--frames", type=int, default=8, help="frames sampled per video")
    p.add_argument("--width", type=int, default=640, help="frame width in px")
    p.add_argument("--detail", default="auto", choices=["auto", "low", "high"])
    p.add_argument("--prompt", default=DEFAULT_PROMPT)
    p.add_argument("--system", default=SYSTEM_PROMPT)
    p.add_argument("--no-system", action="store_true",
                   help="omit the system message (models that reject one)")
    p.add_argument("--thinking", action="store_true",
                   help="keep model reasoning on; by default the request sends "
                        "chat_template_kwargs.enable_thinking=false")
    p.add_argument("--max-tokens", type=int, default=512)
    p.add_argument("--temperature", type=float, default=0.0)
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--timeout", type=float, default=600.0, help="per-request seconds")
    p.add_argument("--no-stream", action="store_true",
                   help="blocking request; TTFT is not measured")
    p.add_argument("--use-proxy", action="store_true",
                   help="honour http_proxy/https_proxy (bypassed by default)")
    p.add_argument("--frame-dir", help="keep extracted frames under this directory")
    p.add_argument("--keep-frames", action="store_true")
    p.add_argument("--json", dest="json_out", help="write full results here")
    p.add_argument("--print-response", action="store_true")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.use_proxy:
        use_env_proxies()
    url = args.base_url.rstrip("/") + "/chat/completions"

    videos = collect_videos(Path(args.video))
    if not videos:
        print(f"no videos found under {args.video}", file=sys.stderr)
        return 2

    results = []
    for v in videos:
        print(f"[{v.name}] extracting {args.frames} frames -> {args.model}")
        results.append(bench_video(v, args, url))

    report = {
        "model": args.model,
        "base_url": args.base_url,
        "frames_per_video": args.frames,
        "frame_width": args.width,
        "max_tokens": args.max_tokens,
        "temperature": args.temperature,
        "stream": not args.no_stream,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "videos": results,
    }

    for r in results:
        print_report(r, args)

    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2))
        print(f"wrote {args.json_out}")

    return 0 if any(r["summary"].get("ok") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
