# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Async streaming OpenAI-compatible client with timing instrumentation."""
import time
import json
import aiohttp

from . import config


class StreamResult:
    """Timing + token accounting for a single streamed completion."""
    def __init__(self):
        self.ok = False
        self.error = None
        self.status_code = None
        self.start = None
        self.first_token_at = None     # first emitted token (content or reasoning)
        self.first_content_at = None   # first content (answer) token
        self.end = None
        self.completion_tokens = 0      # from server usage if available
        self.streamed_chunks = 0        # counted content deltas (fallback)
        self.text_len = 0

    @property
    def ttft_ms(self):
        if self.first_token_at is None or self.start is None:
            return None
        return (self.first_token_at - self.start) * 1000.0

    @property
    def content_ttft_ms(self):
        """Time to first content (answer) token, excluding reasoning."""
        if self.first_content_at is None or self.start is None:
            return None
        return (self.first_content_at - self.start) * 1000.0

    @property
    def e2e_ms(self):
        if self.end is None or self.start is None:
            return None
        return (self.end - self.start) * 1000.0

    @property
    def output_tokens(self):
        return self.completion_tokens or self.streamed_chunks

    @property
    def decode_sec(self):
        """Time spent generating after the first token."""
        if self.first_token_at is None or self.end is None:
            return None
        return self.end - self.first_token_at

    @property
    def output_tps(self):
        """Output tokens/sec over the full request (incl. TTFT)."""
        e2e = self.e2e_ms
        if not e2e or self.output_tokens <= 0:
            return None
        return self.output_tokens / (e2e / 1000.0)


def _headers():
    return {"Content-Type": "application/json"}


async def stream_completion(session, prompt, max_tokens, model=None):
    """Fire one streaming chat completion; return a StreamResult."""
    r = StreamResult()
    payload = {
        "model": model or config.MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": config.TEMPERATURE,
        "top_p": config.TOP_P,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    url = f"{config.BASE_URL}/chat/completions"
    r.start = time.perf_counter()
    try:
        timeout = aiohttp.ClientTimeout(total=config.REQUEST_TIMEOUT_SEC)
        async with session.post(url, json=payload, headers=_headers(),
                                timeout=timeout) as resp:
            r.status_code = resp.status
            if resp.status != 200:
                body = await resp.text()
                r.error = f"HTTP {resp.status}: {body[:300]}"
                r.end = time.perf_counter()
                return r
            async for raw in resp.content:
                line = raw.decode("utf-8", "ignore").strip()
                if not line or not line.startswith("data:"):
                    continue
                data = line[len("data:"):].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                # usage frame (final, when include_usage)
                usage = obj.get("usage")
                if usage and usage.get("completion_tokens") is not None:
                    r.completion_tokens = usage["completion_tokens"]
                choices = obj.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                content = delta.get("content")
                reasoning = delta.get("reasoning_content") if config.COUNT_REASONING else None
                if content:
                    if r.first_content_at is None:
                        r.first_content_at = time.perf_counter()
                # Reasoning models stream thinking into `reasoning_content` and
                # leave `content` empty until the think block closes; fall back
                # to reasoning so availability/TTFT are not lost.
                piece = content if content else reasoning
                if piece:
                    if r.first_token_at is None:
                        r.first_token_at = time.perf_counter()
                    r.streamed_chunks += 1
                    r.text_len += len(piece)
            r.end = time.perf_counter()
            r.ok = r.first_token_at is not None
            if not r.ok and r.error is None:
                r.error = "no content tokens received"
            return r
    except Exception as e:  # noqa: BLE001 - record any failure mode
        r.end = time.perf_counter()
        r.error = f"{type(e).__name__}: {e}"
        return r
