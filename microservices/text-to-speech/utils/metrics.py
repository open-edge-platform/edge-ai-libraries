# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Best-effort Prometheus metrics, exported on ``GET /metrics``.

Native measurements are scoped to calls from speech endpoints, not startup
warm-up. Keep the request measurements separate from the backend timings.

Labels are bounded: ``model`` and ``precision`` come from config, ``device``
is the resolved inference device (``unknown`` if resolution never finished),
and ``outcome`` is ``ok``, ``error`` or ``timeout`` on the request counter.

Multiple uvicorn workers (``TEXT_TO_SPEECH_WORKERS > 1``): set
``PROMETHEUS_MULTIPROC_DIR`` to an empty, writable directory (e.g. a tmpfs)
before the service starts; ``/metrics`` then aggregates all workers and the
in-flight gauge reports the sum over live workers (``livesum``).
"""
import logging
import math
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    REGISTRY,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    disable_created_metrics,
    generate_latest,
)

from utils.config_loader import config
from utils.ensure_model import openvino_precision


logger = logging.getLogger(__name__)

_MULTIPROC_DIR = os.environ.get("PROMETHEUS_MULTIPROC_DIR", os.environ.get("prometheus_multiproc_dir"))
_BAD_STORAGE = _MULTIPROC_DIR is not None and not (
    os.path.isdir(_MULTIPROC_DIR) and os.access(_MULTIPROC_DIR, os.R_OK | os.W_OK | os.X_OK)
)
if _BAD_STORAGE:
    logger.warning("Prometheus multiprocess storage is unusable; TTS metrics are disabled")

try:
    # No *_created series: they carry no measurement and double the payload.
    disable_created_metrics()
except Exception:
    logger.warning("Failed to configure Prometheus exposition")


class _DisabledMetric:
    def labels(self, **labels):
        return self

    def update(self, *_):
        pass

    inc = dec = observe = update


def _metric(factory, name, *args, **kwargs):
    if not _BAD_STORAGE:
        try:
            return factory(name, *args, **kwargs)
        except Exception:
            logger.warning("Failed to register TTS metric %s", name)
    return _DisabledMetric()

UNKNOWN_DEVICE = "unknown"
OUTCOMES = ("ok", "error", "timeout")
_LABELS = ("model", "device", "precision")

# Request-level latency: warm CPU replies take well under a second, a cold
# iGPU compiling a new input shape takes 40-75 s, so the buckets reach 300 s.
_LATENCY_BUCKETS = (
    0.05, 0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 5.0, 7.5, 10.0,
    15.0, 20.0, 30.0, 45.0, 60.0, 90.0, 120.0, 180.0, 300.0,
)
# Real-time factor (generate seconds per second of audio); < 1 is faster
# than real time.
_RTF_BUCKETS = (
    0.025, 0.05, 0.075, 0.1, 0.15, 0.2, 0.3, 0.5, 0.75, 1.0,
    1.5, 2.0, 3.0, 5.0, 7.5, 10.0, 20.0, 30.0, 50.0, 100.0,
)
_QUEUE_WAIT_BUCKETS = (
    0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0,
    10.0, 20.0, 30.0, 60.0, 120.0, 300.0,
)

TIME_TO_FIRST_AUDIO = _metric(
    Histogram,
    "tts_time_to_first_audio_seconds",
    "Request start to the first playable audio encoded and ready to send.",
    _LABELS,
    buckets=_LATENCY_BUCKETS,
)
GENERATE = _metric(
    Histogram,
    "tts_generate_seconds",
    "Request start to the final encoded audio.",
    _LABELS,
    buckets=_LATENCY_BUCKETS,
)
RTF = _metric(
    Histogram,
    "tts_rtf",
    "Real-time factor: tts_generate_seconds divided by the synthesized audio duration.",
    _LABELS,
    buckets=_RTF_BUCKETS,
)
QUEUE_WAIT = _metric(
    Histogram,
    "tts_queue_wait_seconds",
    "Time spent waiting for the backend inference lock (summed over phrases).",
    _LABELS,
    buckets=_QUEUE_WAIT_BUCKETS,
)
REQUESTS = _metric(
    Counter,
    "tts_requests",
    "Speech requests by outcome. Caller-input rejections and client disconnects are not counted.",
    _LABELS + ("outcome",),
)
IN_FLIGHT = _metric(
    Gauge,
    "tts_requests_in_flight",
    "Speech requests currently being synthesized.",
    _LABELS,
    multiprocess_mode="livesum",
)

SYNTHESIS_DURATION = _metric(
    Histogram,
    "tts_synthesis_request_duration_seconds", "Speech operation handler entry to termination.",
    ("mode", "outcome"), buckets=_LATENCY_BUCKETS,
)
ENCODING = _metric(
    Histogram,
    "tts_synthesis_encoding_seconds", "Response audio encoding attempts, including response packaging.",
    ("mode", "outcome"), buckets=_QUEUE_WAIT_BUCKETS,
)
_NATIVE_LABELS = ("mode", "model", "runtime", "device", "precision")
NATIVE_SYNTHESIS = _metric(
    Histogram,
    "tts_native_synthesis_seconds", "Wall time inside the backend synthesis call.",
    _NATIVE_LABELS + ("outcome",), buckets=_LATENCY_BUCKETS,
)
NATIVE_RTF = _metric(
    Histogram,
    "tts_native_synthesis_rtf", "Backend call seconds per second of audio from that call.",
    _NATIVE_LABELS, buckets=_RTF_BUCKETS,
)


def _labels(device: str | None) -> dict:
    tts_cfg = config.models.tts
    model = str(getattr(tts_cfg, "name", "unknown"))
    return {
        "model": model,
        "device": str(device) if device else UNKNOWN_DEVICE,
        "precision": "default" if "kokoro" in model.strip().lower() else str(getattr(tts_cfg, "dtype", "unknown")),
    }


def _preinitialise() -> None:
    """Expose zero-valued series for the configured device before any traffic."""
    try:
        labels = _labels(str(config.models.tts.device).strip().upper())
        for outcome in OUTCOMES:
            REQUESTS.labels(outcome=outcome, **labels)
        IN_FLIGHT.labels(**labels)
    except Exception:
        logger.warning("Failed to pre-initialise TTS metrics")


_preinitialise()


def _warn_if_unaggregated() -> None:
    try:
        workers = int(os.environ.get("TEXT_TO_SPEECH_WORKERS", "1") or 1)
    except ValueError:
        return
    if workers > 1 and not os.environ.get("PROMETHEUS_MULTIPROC_DIR", os.environ.get("prometheus_multiproc_dir")):
        logger.warning(
            "TEXT_TO_SPEECH_WORKERS=%d but PROMETHEUS_MULTIPROC_DIR is unset: "
            "/metrics reports only the worker that answers the scrape",
            workers,
        )


_warn_if_unaggregated()

_LIVE_GAUGE_FILE = re.compile(r"^gauge_live\w*_(\d+)\.db$")


def _process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _mark_dead_workers(multiproc_dir: str) -> None:
    """Drop live-gauge files of exited workers so their in-flight is not kept."""
    from prometheus_client import multiprocess

    dead = set()
    for name in os.listdir(multiproc_dir):
        match = _LIVE_GAUGE_FILE.match(name)
        if match and not _process_alive(int(match.group(1))):
            dead.add(int(match.group(1)))
    for pid in dead:
        try:
            multiprocess.mark_process_dead(pid, multiproc_dir)
        except Exception:
            logger.warning("Failed to clean up metrics of exited worker %d", pid, exc_info=True)


def render() -> tuple[bytes, str]:
    """Return the Prometheus exposition payload and its content type."""
    if _BAD_STORAGE:
        raise RuntimeError("Prometheus multiprocess storage is unusable")
    if _MULTIPROC_DIR:
        from prometheus_client import multiprocess

        _mark_dead_workers(_MULTIPROC_DIR)
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry, path=_MULTIPROC_DIR)
        return generate_latest(registry), CONTENT_TYPE_LATEST
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST


def audio_duration_seconds(audio, sampling_rate) -> float:
    """Duration from the raw samples (not the rounded ``duration`` field)."""
    try:
        rate = float(sampling_rate or 0)
        return len(audio) / rate if math.isfinite(rate) and rate > 0 else 0.0
    except Exception:
        logger.warning("Failed to compute TTS audio duration for metrics", exc_info=True)
        return 0.0


class SpeechRequestMetrics:
    """Per-request recorder. One outcome per request; never observes twice.

    ``ok()`` / ``error()`` set the outcome (first call wins); ``reject()``
    marks a caller-input rejection that is not counted. A request that ends
    without any of them (client disconnect) is counted neither ok nor error.
    ``close()`` must run in a ``finally`` and releases the in-flight gauge.
    """

    def __init__(self, device: str | None = None, *, mode: str | None = None):
        self.start = time.perf_counter()
        self.device = device or UNKNOWN_DEVICE
        self.mode = mode
        self._active = False
        self._gauge = None
        self._first_audio_seen = False
        self._last_audio_elapsed_s = None
        self._finished = False

    def set_device(self, device: str | None) -> None:
        if device:
            self.device = device

    def begin(self) -> None:
        """Mark the request in flight (labelled with the current device)."""
        if self._active or self._finished:
            return
        self._active = True
        self._gauge = _update_request(IN_FLIGHT, "inc", self.device)

    def audio_ready(self) -> None:
        """Timestamp each encoded chunk, observing first-audio latency once."""
        if self._finished:
            return
        elapsed_s = time.perf_counter() - self.start
        self._last_audio_elapsed_s = elapsed_s
        if self._first_audio_seen:
            return
        self._first_audio_seen = True
        _update_request(TIME_TO_FIRST_AUDIO, "observe", self.device, elapsed_s)

    def ok(self, audio_duration_s: float, queue_wait_s: float | None = None) -> None:
        if self._finished:
            return
        self._finished = True
        generate_s = self._last_audio_elapsed_s
        if generate_s is None:
            generate_s = time.perf_counter() - self.start
        self._record_outcome("ok")
        if not self._first_audio_seen:
            _update_request(TIME_TO_FIRST_AUDIO, "observe", self.device, generate_s)
        _update_request(GENERATE, "observe", self.device, generate_s)
        if math.isfinite(audio_duration_s) and audio_duration_s > 0:
            _update_request(RTF, "observe", self.device, generate_s / audio_duration_s)
        if _valid_queue_wait(queue_wait_s):
            _update_request(QUEUE_WAIT, "observe", self.device, queue_wait_s)
        _update_request(REQUESTS, "inc", self.device, outcome="ok")

    def error(self) -> None:
        if self._finished:
            return
        self._finished = True
        self._record_outcome("error")
        _update_request(REQUESTS, "inc", self.device, outcome="error")

    def reject(self) -> None:
        """Caller-input rejection (HTTP 400 or its in-stream equivalent): not counted."""
        if not self._finished:
            self._finished = True
            self._record_outcome("rejected")

    def cancelled(self) -> None:
        if not self._finished:
            self._finished = True
            self._record_outcome("cancelled")

    def close(self) -> None:
        if not self._active:
            return
        self._active = False
        if self.mode:
            self.cancelled()
        if self._gauge is not None:
            _apply(self._gauge, "dec")

    def _record_outcome(self, outcome):
        if self.mode:
            labels = {"mode": self.mode, "outcome": outcome}
            _update(SYNTHESIS_DURATION, "observe", labels, time.perf_counter() - self.start)

    @contextmanager
    def encoding(self):
        start = time.perf_counter()
        outcome = "error"
        try:
            yield
            outcome = "ok"
        finally:
            if self.mode:
                _update(ENCODING, "observe", {"mode": self.mode, "outcome": outcome}, time.perf_counter() - start)

    @contextmanager
    def track_native(self):
        token = _speech_mode.set(self.mode)
        try:
            yield
        finally:
            _speech_mode.reset(token)

    def native_chunks(self, generate, **kwargs):
        with self.track_native():
            chunks = iter(generate(**kwargs))
        while True:
            # Starlette may pull each chunk on a different worker thread.
            with self.track_native():
                try:
                    chunk = next(chunks)
                except StopIteration:
                    return
            yield chunk


@lru_cache(maxsize=8)
def _warn_update_once(method):
    logger.warning("Failed to %s a TTS metric; check Prometheus storage and registration", method)


def _apply(metric, method, *args):
    try:
        getattr(metric, method)(*args)
        return metric
    except Exception:
        _warn_update_once(method)
        return None


def _update(metric, method, labels, *args):
    try:
        return _apply(metric.labels(**labels), method, *args)
    except Exception:
        _warn_update_once(method)
        return None


def _update_request(metric, method, device, *args, **extra):
    try:
        return _update(metric, method, {**_labels(device), **extra}, *args)
    except Exception:
        _warn_update_once(method)
        return None


_speech_mode = ContextVar("tts_speech_mode", default=None)


class NativeSynthesis:
    """Capture one backend call; publish only after leaving the inference lock."""

    def __init__(self, config, *, runtime=None, precision=None):
        self.mode = _speech_mode.get()
        self.config = config
        self.runtime = runtime or config.runtime
        self.precision = precision
        self.elapsed = self.audio_s = None
        self.outcome = "error"

    def __enter__(self):
        return self

    def call(self, generate, *args, **kwargs):
        if self.mode is None:
            return generate(*args, **kwargs)
        start = time.perf_counter()
        try:
            result = generate(*args, **kwargs)
            self.outcome = "ok"
            return result
        finally:
            self.elapsed = time.perf_counter() - start

    def audio_ready(self, audio, sampling_rate):
        if self.elapsed is not None:
            self.audio_s = audio_duration_seconds(audio, sampling_rate)

    def __exit__(self, *_):
        if self.elapsed is None:
            return
        try:
            labels = {
                "mode": self.mode,
                "model": self.config.model_name,
                "device": self.config.device,
                "runtime": self.runtime,
                "precision": self.precision or openvino_precision(self.config.dtype),
            }
            _update(NATIVE_SYNTHESIS, "observe", {**labels, "outcome": self.outcome}, self.elapsed)
            if self.audio_s:
                _update(NATIVE_RTF, "observe", labels, self.elapsed / self.audio_s)
        except Exception:
            _warn_update_once("record native synthesis")


def queue_wait_from(result) -> float | None:
    try:
        value = result.get("queue_wait_s")
    except Exception:
        return None
    return value if _valid_queue_wait(value) else None


def _valid_queue_wait(value) -> bool:
    try:
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
            and value >= 0
        )
    except (OverflowError, TypeError, ValueError):
        return False
