# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Bounded operation, pipeline stage, and native generation measurements."""

import math
import time
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from copy import copy

from prometheus_client import Counter, Histogram

from .config import config
from .logger import logger

_OP = ("operation", "runtime", "mode", "sources")
_GEN = ("runtime", "mode", "sources", "model", "device", "purpose")
_SECONDS = (.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10, 30, 60, 120, 300)
_RATES = (1, 2, 5, 10, 20, 30, 50, 75, 100, 150, 200)


def register(factory, *args, **kwargs):
    try:
        return factory(*args, **kwargs)
    except Exception:
        logger.warning("Could not register a Prometheus metric.")
        return None


def _histogram(name, description, labels, buckets=_SECONDS):
    return register(Histogram, "chatqna_" + name, description, labels, buckets=buckets)


def _counter(name, description, labels):
    return register(Counter, "chatqna_" + name, description, labels)


OPERATION_SECONDS = _histogram(
    "operation_seconds", "Matched HTTP operation start to completion, failure or disconnect.",
    _OP + ("outcome",),
)
FIRST_TEXT = _histogram("first_stream_text_seconds", "Validated chat to first answer text sent.", _OP)
STAGES = _histogram(
    "stage_seconds", "Elapsed time of actual pipeline stage attempts.", _OP + ("stage", "outcome"),
)
INDEXED = _counter("indexed_items", "Documents and chunks successfully indexed.", ("runtime", "unit"))
GENERATION_ATTEMPTS = _histogram(
    "generation_attempt_seconds", "Elapsed time at the runtime generation boundary.", _GEN + ("outcome",),
)
TOKENS = _counter("native_tokens", "Runtime-reported input and output tokens.", _GEN + ("direction",))
TTFT = _histogram("native_ttft_seconds", "Time to first generated token, excluding queue wait.", _GEN)
DECODE = _histogram(
    "native_decode_tokens_per_second", "Tokens after the first divided by the first-to-last token interval.",
    _GEN, _RATES,
)
OLLAMA_EVAL_SECONDS = _histogram("ollama_evaluation_seconds", "Ollama output evaluation duration.", _GEN)
OLLAMA_EVAL_RATE = _histogram(
    "ollama_evaluation_tokens_per_second", "Ollama eval_count / eval_duration; not first-to-last decode.",
    _GEN, _RATES,
)


def _update(metric, labels, method, *args):
    if metric is not None:
        try:
            getattr(metric.labels(**labels), method)(*args)
            return True
        except Exception:
            logger.debug("Recording a service metric failed.")
    return False


def _runtime():
    return config.MODEL_RUNTIME if config.MODEL_RUNTIME in ("openvino", "ollama") else "unknown"


_operation = ContextVar("chatqna_operation", default=None)


class Operation:
    def __init__(self, name):
        self.started = time.perf_counter()
        self.accepted = None
        self.labels = dict(operation=name, runtime=_runtime(), mode="na", sources="na")
        if name == "chat":
            self.labels.update(mode="unknown", sources="on" if config.RETURN_SOURCES else "off")

    def sent(self, message):
        if self.accepted is None or self.labels["mode"] != "stream":
            return
        body = message.get("body", b"")
        if body.startswith(b"data:") and any(
            line[5:].strip() for line in body.splitlines() if line.startswith(b"data:")
        ):
            _update(FIRST_TEXT, self.labels, "observe", time.perf_counter() - self.accepted)
            self.accepted = None

    def finish(self, outcome, finished):
        labels = {**self.labels, "outcome": outcome}
        _update(OPERATION_SECONDS, labels, "observe", finished - self.started)

    def bind(self):
        return _operation.set(self)

    @staticmethod
    def reset(token):
        _operation.reset(token)


def set_chat_mode(stream):
    if (operation := _operation.get()) is not None:
        operation.labels["mode"] = "stream" if stream else "buffered"


def accept_chat():
    if (operation := _operation.get()) is not None:
        operation.accepted = time.perf_counter()


class Attempt:
    def __init__(self):
        self.outcome = "ok"
        self.elapsed = None


@contextmanager
def _attempt(metric, labels):
    attempt = Attempt()
    started = time.perf_counter()
    try:
        yield attempt
    except BaseException as exc:
        attempt.outcome = "error" if isinstance(exc, Exception) else "cancelled"
        raise
    finally:
        attempt.elapsed = time.perf_counter() - started
        _update(metric, {**labels, "outcome": attempt.outcome}, "observe", attempt.elapsed)


def stage(name):
    operation = _operation.get()
    labels = operation.labels if operation else dict(operation="startup", runtime=_runtime(), mode="na", sources="na")
    return _attempt(STAGES, {**labels, "stage": name})


def indexed(chunks):
    for unit, count in (("document", 1), ("chunk", chunks)):
        _update(INDEXED, {"runtime": _runtime(), "unit": unit}, "inc", count)


def read_number(read, *, integer=False, positive=False):
    """Return only a known, finite runtime value; an unavailable field is not zero."""
    try:
        value = read()
        numeric = isinstance(value, int) if integer else isinstance(value, (int, float))
        if numeric and not isinstance(value, bool) and math.isfinite(value):
            if value > 0 or value == 0 and not positive:
                return value
    except Exception:
        pass
    return None


class NativeGeneration:
    def __init__(self, labels, purpose):
        self.labels = {key: labels[key] for key in ("runtime", "mode", "sources")}
        device = config.LLM_DEVICE if self.labels["runtime"] == "openvino" else None
        self.labels.update(model=str(config.LLM_MODEL_ID or "unknown"), device=str(device or "unknown"), purpose=purpose)

    def attempt(self):
        return _attempt(GENERATION_ATTEMPTS, self.labels)

    def timing(self, metric, value):
        if read_number(lambda: value) is not None:
            _update(metric, self.labels, "observe", value)

    def tokens(self, read_input, read_output):
        for direction, read in (("input", read_input), ("output", read_output)):
            count = read_number(read, integer=True)
            if count is not None:
                _update(TOKENS, {**self.labels, "direction": direction}, "inc", count)

    def decode(self, tokens, seconds):
        if tokens is not None and tokens >= 2 and seconds is not None and seconds > 0:
            self.timing(DECODE, (tokens - 1) / seconds)

    def ollama(self, info):
        if not isinstance(info, Mapping) or info.get("done") is not True:
            return
        count = read_number(lambda: info["eval_count"], integer=True)
        self.tokens(lambda: info["prompt_eval_count"], lambda: count)
        duration = read_number(lambda: info["eval_duration"], integer=True, positive=True)
        if duration is not None:
            seconds = duration / 1_000_000_000
            self.timing(OLLAMA_EVAL_SECONDS, seconds)
            if count is not None and count > 0:
                self.timing(OLLAMA_EVAL_RATE, count / seconds)

    def ollama_attempt(self, started, outcome):
        if started is not None:
            _update(GENERATION_ATTEMPTS, {**self.labels, "outcome": outcome},
                    "observe", time.perf_counter() - started)


def native_generation(purpose="answer"):
    operation = _operation.get()
    if operation is not None and operation.labels["operation"] == "chat":
        return NativeGeneration(operation.labels, purpose)
    return None


def measure_hf_forward(pipeline, native, *, stream_stats=None, cancel=None):
    """Wrap the pinned Transformers text-generation forward path on a per-call copy."""
    if native is None:
        return pipeline
    try:
        forward = pipeline._forward
        if not callable(forward):
            return pipeline
        local = copy(pipeline)
        if local is pipeline:
            return pipeline

        def measured(*args, **kwargs):
            with native.attempt() as attempt:
                output = forward(*args, **kwargs)
                if cancel is not None and cancel.is_set():
                    attempt.outcome = "cancelled"
                    return output
            if stream_stats is None:
                # The single-prompt, decoder-only OpenVINO pipeline returns prompt-prefixed IDs.
                def counts():
                    sequence, inputs = output["generated_sequence"], output["input_ids"]
                    if sequence.shape[:2] == (1, 1) and inputs.shape[0] == 1:
                        return inputs.shape[-1], sequence.shape[-1] - inputs.shape[-1]
                    return None, None

                try:
                    input_tokens, output_tokens = counts()
                    native.tokens(lambda: input_tokens, lambda: output_tokens)
                except Exception:
                    logger.debug("OpenVINO generated IDs unavailable.")
            else:
                stats = stream_stats
                native.tokens(lambda: stats.input_tokens, lambda: stats.output_tokens)
                if stats.first is not None and stats.started is not None:
                    native.timing(TTFT, stats.first - stats.started)
                    if stats.last is not None:
                        native.decode(stats.output_tokens, stats.last - stats.first)
            return output

        local._forward = measured
        return local
    except Exception:
        logger.debug("OpenVINO generation instrumentation unavailable.")
        return pipeline
