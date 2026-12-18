# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""
Prometheus metrics of the chat service, served on `GET /metrics`.

- The `/chat` request series are defined here, labelled only with bounded `model`, `device`,
  `precision` and `outcome`. Operation, stage and native series are in `service_metrics`.
- Requests are counted by `ChatRequestMetrics`, a pure ASGI wrapper around `/chat` and
  `/documents`. `/chat` request series are counted once per request: `ok` on the last
  byte of a successful response, `error` for a 5xx response or a failure before or after
  HTTP 200. Caller rejections (4xx) and client disconnects are not counted. `timeout`
  stays 0 (the service has no request timeout).
- Model timings use a per-request `GenerationStats`, so concurrent requests never share
  timers. Recording never raises into inference.
"""

import asyncio
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

from langchain_core.callbacks import BaseCallbackHandler
from prometheus_client import Counter, Gauge, Histogram

from .config import config
from .logger import logger
from . import service_metrics

OUTCOMES = ("ok", "error", "timeout")

_LABELS = ("model", "device", "precision")


def _precision() -> str:
    # Weight format the backend exports: int4 for the LLM on NPU, int8 on CPU/GPU.
    if str(config.MODEL_RUNTIME).lower() != "openvino":
        return "unknown"
    return "int4" if str(config.LLM_DEVICE).upper().startswith("NPU") else "int8"


LABEL_VALUES = {
    "model": str(config.LLM_MODEL_ID or "unknown"),
    "device": str(config.LLM_DEVICE or "unknown"),
    "precision": _precision(),
}

_SHORT_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)

TTFT_SECONDS = service_metrics.register(Histogram,
    "chatqna_ttft_seconds",
    "LLM call start to the first generated token (retrieval and queue wait excluded).",
    _LABELS,
    buckets=(0.05, 0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 5.0, 7.5, 10.0, 15.0, 20.0, 30.0, 60.0),
)
QUEUE_WAIT_SECONDS = service_metrics.register(Histogram,
    "chatqna_queue_wait_seconds",
    "Wait for the LLM: the generation lock (RETURN_SOURCES) and, with the LLM on NPU, the NPU lock.",
    _LABELS,
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 30.0, 60.0, 120.0),
)
DECODE_TOKENS_PER_SECOND = service_metrics.register(Histogram,
    "chatqna_decode_tokens_per_second",
    "(output tokens - 1) / (last token time - first token time), for answers of 2 or more tokens.",
    _LABELS,
    buckets=(1.0, 2.0, 5.0, 7.5, 10.0, 15.0, 20.0, 25.0, 30.0, 40.0, 50.0, 75.0, 100.0, 150.0, 200.0),
)
REQUEST_SECONDS = service_metrics.register(Histogram,
    "chatqna_request_seconds",
    "Successful /chat request: received to last byte sent, including retrieval and queue wait.",
    _LABELS,
    buckets=(0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 7.5, 10.0, 15.0, 20.0, 30.0, 45.0, 60.0, 90.0, 120.0, 180.0, 300.0),
)
REQUESTS_TOTAL = service_metrics.register(Counter,
    "chatqna_requests",
    "/chat requests by outcome (ok, error, timeout).",
    _LABELS + ("outcome",),
)
REQUESTS_IN_FLIGHT = service_metrics.register(Gauge,
    "chatqna_requests_in_flight",
    "/chat requests being processed.",
    _LABELS,
)
RETRIEVAL_SECONDS = service_metrics.register(Histogram,
    "chatqna_retrieval_seconds",
    "Question embedding and vector search.",
    _LABELS,
    buckets=_SHORT_BUCKETS,
)
RERANK_SECONDS = service_metrics.register(Histogram,
    "chatqna_rerank_seconds",
    "Reranking of the retrieved documents (when reranking is enabled).",
    _LABELS,
    buckets=_SHORT_BUCKETS,
)
INPUT_TOKENS = service_metrics.register(Counter,
    "chatqna_input_tokens",
    "Rendered prompt tokens of streamed answers (model tokenizer).",
    _LABELS,
)
OUTPUT_TOKENS = service_metrics.register(Counter,
    "chatqna_output_tokens",
    "Generated tokens of streamed answers (model tokenizer).",
    _LABELS,
)

def _initialize() -> bool:
    # A misconfigured Prometheus backing store must not stop application import.
    try:
        for metric in (
            TTFT_SECONDS, QUEUE_WAIT_SECONDS, DECODE_TOKENS_PER_SECOND, REQUEST_SECONDS,
            REQUESTS_IN_FLIGHT, RETRIEVAL_SECONDS, RERANK_SECONDS, INPUT_TOKENS, OUTPUT_TOKENS,
        ):
            metric.labels(**LABEL_VALUES)
        for outcome in OUTCOMES:
            REQUESTS_TOTAL.labels(**LABEL_VALUES, outcome=outcome)
    except Exception:
        logger.warning("Prometheus metrics are unavailable", exc_info=True)
        return False
    return True


AVAILABLE = _initialize()


def _safe(func, *args) -> None:
    if not AVAILABLE:
        return
    try:
        func(*args)
    except Exception:  # Metrics must never break inference.
        logger.debug("Recording a metric failed.")


def observe(histogram: Histogram, value: Optional[float]) -> None:
    """Observes `value` (seconds or rate); `None` and negative values are dropped."""

    if value is not None and math.isfinite(value) and value >= 0:
        _safe(lambda: histogram.labels(**LABEL_VALUES).observe(value))


def observe_since(histogram: Histogram, start: float) -> None:
    observe(histogram, time.perf_counter() - start)


# One worker: token recounts run off the event loop, in submission order.
_recorder = ThreadPoolExecutor(max_workers=1, thread_name_prefix="chatqna-metrics")
_recorder_slots = threading.BoundedSemaphore(64)


def record_later(func: Callable[[], None]) -> None:
    """Runs `func` (a metrics recording) on the metrics thread, without waiting for it."""

    if not AVAILABLE or not _recorder_slots.acquire(blocking=False):
        return
    try:
        future = _recorder.submit(_safe, func)
    except Exception:
        _recorder_slots.release()
        logger.debug("Scheduling a metrics recording failed.")
    else:
        future.add_done_callback(lambda _: _recorder_slots.release())


def flush(timeout: float = 5.0) -> None:
    """Waits until the recordings scheduled so far are done (used by tests)."""

    _recorder.submit(lambda: None).result(timeout=timeout)


class GenerationStats:
    """
    Timings and token counts of one generation.

    A step source with `engine=True` (the generation thread or OpenVINO GenAI) owns the
    record: once it reports, steps from LangChain callbacks are ignored.
    """

    def __init__(self, native=None, *, request_kpis=True) -> None:
        self.native = native
        self.request_kpis = request_kpis
        self.started: Optional[float] = None
        self.first: Optional[float] = None
        self.last: Optional[float] = None
        self.ttft: Optional[float] = None
        self.decode_seconds: Optional[float] = None
        self.input_tokens: Optional[int] = None
        self.output_tokens: Optional[int] = None
        self.queue_started: Optional[float] = None
        self.engine = False
        self.perf = False

    def queue_acquired(self, started: Optional[float] = None) -> None:
        """Observes the wait for the LLM, from `queue_started` (or `started`) to now."""

        start = self.queue_started if self.queue_started is not None else started
        if self.request_kpis and start is not None:
            observe_since(QUEUE_WAIT_SECONDS, start)

    def start(self, engine: bool = False) -> None:
        if engine:
            self.engine = True
        elif self.engine:
            return
        self.started = time.perf_counter()
        self.first = self.last = None

    def step(self, tokens: int = 0, engine: bool = False) -> None:
        if self.engine and not engine:
            return
        now = time.perf_counter()
        if self.first is None:
            self.first = now
        self.last = now
        if tokens:
            self.output_tokens = (self.output_tokens or 0) + tokens

    def from_perf_metrics(self, perf: Any, *, record_native: bool = False) -> None:
        if perf is None:
            return
        self.perf = True

        def seconds(read):
            value = service_metrics.read_number(read, positive=True)
            return value / 1_000 if value is not None else None

        def token_interval_ms():
            times = perf.raw_metrics.m_new_token_times
            if len(times) >= 2:
                return times[-1] - times[0]

        self.ttft = seconds(lambda: perf.get_ttft().mean)
        self.output_tokens = service_metrics.read_number(lambda: perf.get_num_generated_tokens(), integer=True)
        self.input_tokens = service_metrics.read_number(lambda: perf.get_num_input_tokens(), integer=True)
        self.decode_seconds = seconds(token_interval_ms)
        if record_native and self.native is not None:
            self.native.tokens(lambda: self.input_tokens, lambda: self.output_tokens)
            if self.output_tokens != 0:
                self.native.timing(service_metrics.TTFT, self.ttft)
            self.native.decode(self.output_tokens, self.decode_seconds)

    def record(self) -> None:
        """Observes TTFT, decode rate and token totals of a completed generation."""

        try:
            self._record()
        except Exception:
            logger.debug("Recording generation metrics failed.")

    def _record(self) -> None:
        ttft = self.ttft
        if ttft is None and self.started is not None and self.first is not None:
            ttft = self.first - self.started
        if self.output_tokens != 0:
            observe(TTFT_SECONDS, ttft)

        tokens = self.output_tokens
        duration = self.decode_seconds
        if not self.perf and self.first is not None and self.last is not None:
            duration = self.last - self.first
        if tokens is not None and tokens >= 2 and duration is not None and duration > 0:
            observe(DECODE_TOKENS_PER_SECOND, (tokens - 1) / duration)
        if tokens:
            _safe(lambda: OUTPUT_TOKENS.labels(**LABEL_VALUES).inc(tokens))
        if self.input_tokens:
            _safe(lambda: INPUT_TOKENS.labels(**LABEL_VALUES).inc(self.input_tokens))


def count_tokens(tokenizer: Any, text: Optional[str]) -> Optional[int]:
    """Counts `text` with a Hugging Face tokenizer, without special tokens; None if unknown."""

    if tokenizer is None or text is None:
        return None
    try:
        return len(tokenizer.encode(text, add_special_tokens=False))
    except Exception:
        logger.debug("Token count failed.")
        return None


def count_steps(streamer, stats) -> None:
    """Count prompt IDs, then generated IDs, before the streamer buffers decoded text."""

    put = getattr(streamer, "put", None)
    if put is None:
        return
    prompt_seen = False

    def counted_put(value):
        nonlocal prompt_seen
        try:
            tokens = int(value.numel()) if hasattr(value, "numel") else int(getattr(value, "size", 1))
            if prompt_seen:
                if tokens > 0:
                    stats.step(tokens=tokens, engine=True)
            else:
                prompt_seen = True
                stats.input_tokens = tokens
        except Exception:
            logger.debug("Token step not recorded.")
        put(value)

    streamer.put = counted_put


def generation_stats(run_manager):
    """Find this request's metrics callback without depending on its concrete manager."""

    for handler in getattr(run_manager, "handlers", None) or ():
        stats = getattr(handler, "generation_stats", None)
        if stats is not None:
            return stats
    return None


class GenerationCallback(BaseCallbackHandler):
    """
    LangChain callback that times one LLM run of a chain: `on_llm_start` is the LLM call
    start, each `on_llm_new_token` a text callback. OpenVINO backends report token IDs or
    performance metrics directly into `generation_stats`, without recounting text.
    """

    run_inline = True
    raise_error = False

    def __init__(self, tokenizer: Any = None, *, request_kpis=True) -> None:
        self.generation_stats = GenerationStats(service_metrics.native_generation(), request_kpis=request_kpis)
        self.tokenizer = tokenizer
        self.prompt: Optional[str] = None
        self.text: Optional[str] = None

    def on_llm_start(self, serialized, prompts, **kwargs) -> None:
        self.generation_stats.start()
        if self.generation_stats.request_kpis:
            self.prompt = prompts[0] if prompts else None

    def on_llm_new_token(self, token, **kwargs) -> None:
        if token and self.generation_stats.request_kpis:
            self.generation_stats.step()

    def on_llm_end(self, response, **kwargs) -> None:
        stats = self.generation_stats
        try:
            if stats.native is not None and stats.native.labels["runtime"] == "ollama":
                stats.native.ollama_attempt(stats.started, "ok")
                stats.native.ollama(response.generations[0][0].generation_info)
        except Exception:
            logger.debug("Ollama generation metadata unavailable.")
        if not stats.request_kpis:
            return
        try:
            self.text = "".join(g.text for g in response.generations[0])
        except Exception:
            self.text = None

    def on_llm_error(self, error, **kwargs) -> None:
        stats = self.generation_stats
        if stats.native is not None and stats.native.labels["runtime"] == "ollama":
            outcome = "error" if isinstance(error, Exception) else "cancelled"
            stats.native.ollama_attempt(stats.started, outcome)

    def record(self) -> None:
        stats = self.generation_stats
        if not stats.engine:
            # Counted after generation, off the path to the first token.
            stats.input_tokens = count_tokens(self.tokenizer, self.prompt)
            stats.output_tokens = count_tokens(self.tokenizer, self.text)
        stats.record()


class ChatRequestMetrics:
    """
    ASGI wrapper for the `/chat` route: in-flight gauge, request outcome and duration
    (request received to the last body byte). The gauge is decremented in this wrapper,
    which the server always awaits to the end, so it cannot leak.
    """

    def __init__(self, app, operation=None, *, request_kpis=True, methods=None) -> None:
        self.app = app
        self.operation = operation
        self.request_kpis = request_kpis
        self.methods = methods

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http" or (self.methods and scope.get("method") not in self.methods):
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        state = {"status": None, "finished": None, "disconnected": None}
        disconnect_probe = None
        operation = service_metrics.Operation(self.operation) if self.operation is not None else None
        token = operation.bind() if operation is not None else None
        outcome = "error"

        def disconnected():
            if state["disconnected"] is None:
                state["disconnected"] = time.perf_counter()

        async def read_message():
            message = await receive()
            if message["type"] == "http.disconnect" and state["finished"] is None:
                disconnected()
            return message

        async def tracked_receive():
            nonlocal disconnect_probe
            if disconnect_probe is not None:
                return await asyncio.shield(disconnect_probe)
            message = await read_message()
            if message["type"] == "http.request" and not message.get("more_body", False):
                # After the final request chunk, there is only a disconnect to
                # read. Share the read with SSE; JSON handlers never ask for it.
                disconnect_probe = asyncio.create_task(read_message())
            return message

        async def tracked_send(message) -> None:
            try:
                await send(message)
            except OSError:
                # ASGI 2.4 servers may raise on sends to a disconnected client.
                disconnected()
                raise
            if message["type"] == "http.response.start":
                state["status"] = message["status"]
            elif message["type"] == "http.response.body":
                if operation is not None and not state["disconnected"]:
                    operation.sent(message)
                if not message.get("more_body", False):
                    state["finished"] = time.perf_counter()

        gauge = None
        if self.request_kpis:
            try:
                gauge = REQUESTS_IN_FLIGHT.labels(**LABEL_VALUES)
                gauge.inc()
            except Exception:
                gauge = None
                logger.debug("In-flight gauge not updated.")
        try:
            await self.app(scope, tracked_receive, tracked_send)
        except Exception as exc:
            if state["disconnected"] or _is_disconnect(exc):
                disconnected()
                outcome = "disconnected"
            elif self.request_kpis:
                _count("error")
            raise
        except asyncio.CancelledError:
            outcome = "disconnected" if state["disconnected"] else "cancelled"
            raise
        else:
            status = state["status"]
            if state["disconnected"]:
                outcome = "disconnected"
                return
            if status is None or state["finished"] is None:
                outcome = "incomplete"
                return  # Client went away before the last byte.
            if status >= 500:
                if self.request_kpis:
                    _count("error")
            elif status < 400:
                outcome = "ok"
                if self.request_kpis:
                    _count("ok")
                    observe(REQUEST_SECONDS, state["finished"] - started)
            else:
                outcome = "rejected"
        finally:
            if operation is not None:
                operation.reset(token)
                finished = state["disconnected"] if outcome == "disconnected" else state["finished"]
                operation.finish(outcome, finished or time.perf_counter())
            if gauge is not None:
                _safe(gauge.dec)
            if disconnect_probe is not None:
                disconnect_probe.cancel()
                result, = await asyncio.gather(disconnect_probe, return_exceptions=True)
                if isinstance(result, Exception):
                    logger.debug("Chat disconnect monitoring failed", exc_info=result)


def _is_disconnect(exc: BaseException) -> bool:
    from starlette.requests import ClientDisconnect

    return isinstance(exc, ClientDisconnect)


def _count(outcome: str) -> None:
    _safe(lambda: REQUESTS_TOTAL.labels(**LABEL_VALUES, outcome=outcome).inc())


def instrument_route(app, path: str, method: str = "POST", *, operation=None, request_kpis=True) -> None:
    """Wraps the matched route handler without inspecting client-supplied paths."""

    if not AVAILABLE:
        return

    def find(router):
        for route in router.routes:
            if getattr(route, "path", None) == path and method in (getattr(route, "methods", None) or ()):
                return route
            # Recent FastAPI versions retain included routers instead of flattening them.
            if (included := getattr(route, "original_router", None)) is not None:
                if (found := find(included)) is not None:
                    return found
        return None

    try:
        route = find(app.router)
        if route is None:
            raise ValueError(f"No {method} {path} route to instrument.")
        route.handle = ChatRequestMetrics(route.handle, operation, request_kpis=request_kpis, methods=route.methods)
    except Exception:
        if operation is None:
            raise
        logger.warning("Could not instrument Chat Q&A operation %s.", operation)
