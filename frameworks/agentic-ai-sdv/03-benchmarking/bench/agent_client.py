# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Hermes gateway streaming client with agent-oriented timing."""
import json
import time

import aiohttp

from . import agent_config as cfg


class AgentStreamResult:
    """Timing and agent loop signals for one gateway request."""

    def __init__(self):
        self.ok = False
        self.error = None
        self.status_code = None
        self.start = None
        self.first_content_at = None
        self.end = None
        self.completion_tokens = 0
        self.prompt_tokens = 0
        self.content_chunks = 0
        self.tool_call_deltas = 0
        self.tool_results = 0
        self.text_len = 0
        self.response_text = ""
        self.failed = False

    @property
    def first_content_ms(self):
        if self.first_content_at is None or self.start is None:
            return None
        return (self.first_content_at - self.start) * 1000.0

    @property
    def e2e_ms(self):
        if self.end is None or self.start is None:
            return None
        return (self.end - self.start) * 1000.0


def _headers():
    if not cfg.API_KEY:
        raise ValueError(
            "BENCH_AGENT_API_KEY is required; set it to the operator-provided "
            "Hermes API_SERVER_KEY"
        )
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg.API_KEY}",
    }


def health_url():
    return f"{cfg.GATEWAY_ORIGIN.rstrip('/')}/health"


async def check_health(session):
    """Return (ok, detail). Does not raise."""
    try:
        timeout = aiohttp.ClientTimeout(total=15)
        async with session.get(health_url(), timeout=timeout) as resp:
            body = await resp.text()
            if resp.status == 200:
                return True, body[:200] or "ok"
            return False, f"HTTP {resp.status}: {body[:300]}"
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


async def list_models(session):
    """Return (ok, model_ids or error string)."""
    url = f"{cfg.GATEWAY_BASE}/models"
    try:
        timeout = aiohttp.ClientTimeout(total=30)
        async with session.get(url, headers=_headers(), timeout=timeout) as resp:
            if resp.status != 200:
                body = await resp.text()
                return False, f"HTTP {resp.status}: {body[:300]}"
            data = await resp.json()
            ids = [m.get("id") for m in data.get("data", []) if m.get("id")]
            return True, ids
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


async def stream_agent_completion(session, messages, timeout_sec=None):
    """POST /v1/chat/completions with streaming; wait until final response."""
    r = AgentStreamResult()
    payload = {
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if cfg.MODEL:
        payload["model"] = cfg.MODEL

    url = f"{cfg.GATEWAY_BASE}/chat/completions"
    r.start = time.perf_counter()
    total = timeout_sec if timeout_sec is not None else cfg.TIMEOUT_SEC
    try:
        timeout = aiohttp.ClientTimeout(
            total=total,
            sock_read=cfg.SOCK_READ_SEC,
        )
        async with session.post(
            url, json=payload, headers=_headers(), timeout=timeout
        ) as resp:
            r.status_code = resp.status
            if resp.status != 200:
                body = await resp.text()
                r.error = f"HTTP {resp.status}: {body[:500]}"
                r.end = time.perf_counter()
                return r

            buffer = ""
            async for chunk in resp.content.iter_any():
                buffer += chunk.decode("utf-8", "ignore")
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    line = line.strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[len("data:") :].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue

                    if obj.get("type") == "tool_result":
                        r.tool_results += 1

                    usage = obj.get("usage")
                    if usage:
                        if usage.get("completion_tokens") is not None:
                            r.completion_tokens = usage["completion_tokens"]
                        if usage.get("prompt_tokens") is not None:
                            r.prompt_tokens = usage["prompt_tokens"]

                    hermes = obj.get("hermes") or {}
                    if hermes.get("failed"):
                        r.failed = True
                        r.error = hermes.get("error") or "hermes.failed"

                    if obj.get("error"):
                        r.failed = True
                        err = obj["error"]
                        r.error = (
                            err.get("message") if isinstance(err, dict) else str(err)
                        )

                    choices = obj.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0]
                    fr = choice.get("finish_reason")
                    if fr == "error":
                        r.failed = True
                        msg = (choice.get("message") or {}).get("content")
                        if msg:
                            r.error = msg

                    delta = choice.get("delta") or {}
                    content = delta.get("content")
                    if content:
                        if r.first_content_at is None:
                            r.first_content_at = time.perf_counter()
                        r.content_chunks += 1
                        r.text_len += len(content)
                        r.response_text += content
                    if delta.get("tool_calls"):
                        r.tool_call_deltas += 1

            r.end = time.perf_counter()
            r.ok = (
                not r.failed
                and r.error is None
                and r.status_code == 200
                and (r.first_content_at is not None or r.tool_results > 0)
            )
            if not r.ok and r.error is None and r.first_content_at is None:
                r.error = "no content or tool results in stream"
            return r
    except Exception as e:  # noqa: BLE001
        r.end = time.perf_counter()
        r.error = f"{type(e).__name__}: {e}"
        return r
