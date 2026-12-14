# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Operation, stage and native compute telemetry, separate from the legacy upload KPIs."""

import asyncio
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from time import perf_counter

from prometheus_client import Counter, Gauge, Histogram

from utils.metrics import AUDIO_BUCKETS, INFERENCE_BUCKETS, LABELS, QUEUE_BUCKETS
from utils.metrics import _PairedDurations, _register, _valid_seconds, build_labels
from utils.wav_header import read_pcm_wav_info

logger = logging.getLogger(__name__)
_warnings = set()
_warnings_lock = Lock()

OP_LABELS = ("operation", "mode")
DECODE_LABELS = OP_LABELS + ("pool", "provider", "runtime") + LABELS
LATENCY_BUCKETS = QUEUE_BUCKETS + (300., 600., 1800., 3600.)


def _collector(factory, name, help_text, labels, **kwargs):
    return _register(factory, f"audio_analyzer_{name}", help_text, labels, **kwargs)


OPERATIONS = _collector(Counter, "operations", "Logical operations by terminal outcome and reason.",
                        OP_LABELS + ("outcome", "reason"))
ACTIVE = _collector(Gauge, "operations_in_flight", "Active logical operations.", OP_LABELS)
LATENCY = _collector(Histogram, "operation_seconds", "Logical operation lifetime by outcome.",
                     OP_LABELS + ("outcome",), buckets=LATENCY_BUCKETS)
FIRST_TEXT = _collector(Histogram, "first_text_seconds", "Time from validated upload to first nonempty text frame.",
                        OP_LABELS, buckets=LATENCY_BUCKETS)
STAGES = _collector(Histogram, "stage_seconds", "Time per executed stage by outcome.",
                    OP_LABELS + ("stage", "outcome"), buckets=LATENCY_BUCKETS)
ATTEMPTS = _collector(Counter, "native_decode_attempts", "Actual ASR adapter compute calls by outcome.",
                      DECODE_LABELS + ("outcome",))
QUEUE = _collector(Histogram, "native_decode_queue_seconds", "Measured backend lock acquisition wait per attempt.",
                   DECODE_LABELS, buckets=QUEUE_BUCKETS)
_INFERENCE = "audio_analyzer_native_inference_seconds"
NATIVE_DURATIONS = _register(
    _PairedDurations, _INFERENCE, DECODE_LABELS,
    ((_INFERENCE, "Native ASR compute time per successful measured decode.", INFERENCE_BUCKETS),
     ("audio_analyzer_native_audio_seconds", "Input audio duration per paired native decode.", AUDIO_BUCKETS)),
)


def _warn_once(action):
    with _warnings_lock:
        if action in _warnings:
            return
        _warnings.add(action)
    logger.warning("Audio Analyzer metrics unavailable: %s", action)


def _update(collector, method, labels, *args):
    if collector is None:
        return None
    try:
        metric = collector.labels(**labels) if labels else collector
        getattr(metric, method)(*args)
        return metric
    except Exception:  # noqa: BLE001 - telemetry is not part of the service result
        _warn_once("metric update")
        return None


class Operation:
    """Track one logical operation. Only delivered text samples Realtime text latency."""

    def __init__(self, operation, mode):
        self.labels = {"operation": operation, "mode": mode}
        self.started = perf_counter()
        self.finished = False
        self._gauge = _update(ACTIVE, "inc", self.labels)

    def set_mode(self, mode):
        if self.labels["mode"] != mode:
            _update(self._gauge, "dec", {})
            self.labels = {**self.labels, "mode": mode}
            self._gauge = _update(ACTIVE, "inc", self.labels)

    def finish(self, outcome, reason, *, observe_duration=True):
        if self.finished:
            return
        self.finished = True
        elapsed = perf_counter() - self.started
        _update(self._gauge, "dec", {})
        labels = {**self.labels, "outcome": outcome}
        _update(OPERATIONS, "inc", {**labels, "reason": reason})
        if observe_duration:
            _update(LATENCY, "observe", labels, elapsed)

    def first_text(self, accepted_at):
        _update(FIRST_TEXT, "observe", self.labels, perf_counter() - accepted_at)


@contextmanager
def measure_stage(labels, stage):
    """Time one actual call; callers can mark non-raising failures on its result."""
    if labels is None:
        yield None
        return
    started = perf_counter()
    result = StageResult()
    try:
        yield result
    except asyncio.CancelledError:
        result.outcome = "cancelled"
        raise
    except Exception:
        result.outcome = "error"
        raise
    finally:
        _update(STAGES, "observe", {**labels, "stage": stage, "outcome": result.outcome},
                perf_counter() - started)


class StageResult:
    outcome = "ok"

    def fail(self):
        self.outcome = "error"


_decode_context = ContextVar("audio_analyzer_decode_context", default=None)


def native_labels(operation, pool, provider, runtime, model, device, weight_format):
    if operation is None:
        return None
    try:
        return {
            **operation,
            "pool": pool,
            "provider": provider,
            "runtime": runtime,
            **build_labels(model, device, weight_format, provider),
        }
    except Exception:  # noqa: BLE001 - optional metadata must not interfere with model load
        _warn_once("native labels")
        return None


@contextmanager
def decode_context(labels, chunk_path):
    """Keep the one native call's timings independent of its adapter's result."""
    if labels is None:
        yield
        return
    decode = DecodeResult()
    token = _decode_context.set(decode)
    try:
        yield
    finally:
        _decode_context.reset(token)
        if decode.timing is not None:
            try:
                _record_decode(labels, chunk_path, *decode.timing)
            except Exception:  # noqa: BLE001 - preserve the transcription result/exception
                _warn_once("native recorder")


class DecodeResult:
    timing = None


def _record_decode(labels, chunk_path, outcome, inference, audio, queue):
    _update(ATTEMPTS, "inc", {**labels, "outcome": outcome})
    try:
        if (queue := _valid_seconds(queue)) is not None:
            _update(QUEUE, "observe", labels, queue)
        if outcome != "ok" or NATIVE_DURATIONS is None:
            return
        if audio is None:
            info = read_pcm_wav_info(chunk_path)
            audio = info.duration_seconds if info is not None else None
        if (inference := _valid_seconds(inference)) is not None and (audio := _valid_seconds(audio)) is not None:
            NATIVE_DURATIONS.observe(labels, inference, audio)
    except Exception:  # noqa: BLE001
        _warn_once("paired native durations")


class NativeDecode:
    """Measure only the native block, not preprocessing or result shaping."""

    def __init__(self, *, audio=None, wait_start=None):
        self.audio = audio
        self.wait_start = wait_start
        self.result = _decode_context.get()

    def __enter__(self):
        self.started = perf_counter()
        return self

    def __exit__(self, exc_type, *_):
        self.inference_s = perf_counter() - self.started
        self.queue_wait_s = self.started - self.wait_start if self.wait_start is not None else None
        if self.result is not None:
            self.result.timing = ("ok" if exc_type is None else "error", self.inference_s,
                                  self.audio, self.queue_wait_s)
