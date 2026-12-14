# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Prometheus metrics for ``POST /v1/audio/transcriptions``.

Exported on ``GET /metrics`` (see ``main.py``):

* ``audio_analyzer_inference_seconds`` (histogram): model time for one
  recording, summed over its chunks.
* ``audio_analyzer_audio_duration_seconds`` (histogram): decoded audio length of
  the recording (samples / sample rate), summed over its chunks.
* ``audio_analyzer_queue_wait_seconds`` (histogram): time spent waiting for the
  backend's transcribe lock, summed over chunks. Only for backends with a lock.
* ``audio_analyzer_requests_total{outcome}`` (counter): ``ok`` | ``error`` |
  ``timeout``.
* ``audio_analyzer_requests_in_flight`` (gauge).

Labels are bounded: ``model``, ``device``, ``precision`` (plus ``outcome`` on
the counter). Values come from configuration only, never from request data.

Recording is explicit: the endpoint creates a :class:`TranscriptionMetrics`,
passes its :class:`RequestStats` through ``Pipeline`` to ``ASRComponent``, and
finishes it once with one outcome. Warm-up, VSS, Realtime and NDJSON do not
contribute to these upload series. See ``utils.service_metrics`` for operation
and native compute telemetry. Metric failures never break a transcription.
"""

from __future__ import annotations

import logging
import math
import threading
from bisect import bisect_left
from itertools import accumulate

from prometheus_client import REGISTRY, Counter, Gauge, Histogram, disable_created_metrics
from prometheus_client.core import HistogramMetricFamily
from prometheus_client.utils import floatToGoString

logger = logging.getLogger(__name__)

# Drop the per-series ``*_created`` timestamps: they double the series count
# and are not part of the exported contract.
disable_created_metrics()

OUTCOME_OK = "ok"
OUTCOME_ERROR = "error"
OUTCOME_TIMEOUT = "timeout"
OUTCOMES = (OUTCOME_OK, OUTCOME_ERROR, OUTCOME_TIMEOUT)

LABELS = ("model", "device", "precision")

# Model time per recording: short utterances on GPU/NPU (tens of ms) up to long
# uploads on CPU (minutes).
INFERENCE_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 7.5, 10.0, 15.0, 20.0, 30.0, 60.0, 120.0, 300.0, 600.0)
# Audio per recording: one-word utterances up to an hour of upload.
AUDIO_BUCKETS = (0.5, 1.0, 2.0, 3.0, 5.0, 7.5, 10.0, 15.0, 20.0, 30.0, 60.0, 120.0, 300.0, 600.0, 1800.0, 3600.0)
# Lock wait: zero when idle, whole transcriptions of other callers when busy.
QUEUE_BUCKETS = (0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0)


def _register(factory, name: str, *args, **kwargs):
    """Create a collector, reusing an existing one if the module is re-imported."""
    try:
        return factory(name, *args, **kwargs)
    except ValueError:
        # Same name already registered (module imported twice, e.g. by tests
        # that reset sys.modules). Reuse it so the series stay continuous.
        existing = REGISTRY._names_to_collectors.get(name)  # pylint: disable=protected-access
        if existing is not None:
            return existing
        logger.warning("Could not register metric %s", name)
    except Exception:  # noqa: BLE001 - unavailable metrics must not prevent startup
        logger.warning("Could not register metric %s", name)
    return None


def _updated_histogram(bounds, value, current):
    total = (current[0] if current else 0.0) + value
    if not math.isfinite(total):
        raise ValueError("Non-finite ASR histogram sum")
    counts = list(current[1]) if current else [0] * (len(bounds) + 1)
    counts[bisect_left(bounds, value)] += 1
    return total, tuple(counts)


class _PairedDurations:
    """Publish inference and audio histograms from one snapshot of matching requests."""

    def __init__(self, inference_name, label_names=LABELS, families=None):
        self._label_names = label_names
        self._families = families or (
            (inference_name, "ASR model time for one transcription request, summed over its audio chunks.",
             INFERENCE_BUCKETS),
            ("audio_analyzer_audio_duration_seconds",
             "Decoded audio duration of one request in seconds, summed over its chunks.", AUDIO_BUCKETS),
        )
        self._rows = {}
        self._lock = threading.Lock()
        REGISTRY.register(self)

    def observe(self, labels, inference, audio):
        key = tuple(labels[name] for name in self._label_names)
        with self._lock:
            previous_inference, previous_audio = self._rows.get(key, (None, None))
            self._rows[key] = (
                _updated_histogram(INFERENCE_BUCKETS, inference, previous_inference),
                _updated_histogram(AUDIO_BUCKETS, audio, previous_audio),
            )

    def describe(self):
        for name, help_text, _ in self._families:
            yield HistogramMetricFamily(name, help_text, labels=self._label_names)

    def collect(self):
        with self._lock:
            rows = tuple(self._rows.items())
        for index, (name, help_text, bounds) in enumerate(self._families):
            family = HistogramMetricFamily(name, help_text, labels=self._label_names)
            bucket_labels = [floatToGoString(bound) for bound in (*bounds, math.inf)]
            for labels, pair in rows:
                total, counts = pair[index]
                family.add_metric(labels, list(zip(bucket_labels, accumulate(counts))), total)
            yield family


DURATIONS = _register(_PairedDurations, "audio_analyzer_inference_seconds")
QUEUE_WAIT_SECONDS = _register(
    Histogram,
    "audio_analyzer_queue_wait_seconds",
    "Time one transcription request waited for the ASR backend lock, summed over its chunks.",
    LABELS,
    buckets=QUEUE_BUCKETS,
)
REQUESTS_TOTAL = _register(
    Counter,
    "audio_analyzer_requests",
    "Transcription requests by outcome (ok, error, timeout).",
    LABELS + ("outcome",),
)
REQUESTS_IN_FLIGHT = _register(
    Gauge,
    "audio_analyzer_requests_in_flight",
    "Transcription requests currently being processed.",
    LABELS,
)

# Providers whose model loading ignores models.asr.weight_format. whispercpp
# uses it (it selects the quantized ggml file), openvino uses it for export.
_PROVIDERS_WITHOUT_WEIGHT_FORMAT = frozenset({"openai", "funasr"})

_initialised_labels: set[tuple[str, str, str]] = set()
_initialised_lock = threading.Lock()


def _valid_seconds(value) -> float | None:
    """Return ``value`` as a finite, non-negative float, else ``None``."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number) or number < 0:
        return None
    return number


def build_labels(model_name, device, weight_format, provider=None) -> dict[str, str]:
    """Build the bounded label set for a transcription request.

    Args:
        model_name: Configured ASR model name (``Pipeline.asr_model_name``).
        device: Resolved ASR device; upper-cased.
        weight_format: Configured weight format; ``None`` becomes ``"default"``.
            Also ``"default"`` for providers that ignore ``weight_format``
            (``openai``, ``funasr``).
        provider: ASR provider. ``whispercpp`` always runs on CPU.

    Returns:
        ``{"model": ..., "device": ..., "precision": ...}``.
    """
    provider_name = str(provider or "").strip().lower()
    device_label = str(device or "unknown").strip().upper() or "UNKNOWN"
    if provider_name == "whispercpp":
        device_label = "CPU"
    if provider_name in _PROVIDERS_WITHOUT_WEIGHT_FORMAT:
        weight_format = None
    precision = str(weight_format).strip().lower() if weight_format else "default"
    return {
        "model": str(model_name or "unknown"),
        "device": device_label,
        "precision": precision or "default",
    }


def default_labels(device=None) -> dict[str, str]:
    """Labels of the configured final ASR pool, optionally for another device."""
    from utils.asr_pool_config import POOL_FINAL, resolve_pool_config

    pool_cfg = resolve_pool_config(POOL_FINAL, device_override=device)
    return build_labels(pool_cfg.name, pool_cfg.device, pool_cfg.weight_format, pool_cfg.provider)


def initialise_labels(labels: dict[str, str]) -> None:
    """Create every outcome series (at 0) and the gauge for ``labels``.

    So ``/metrics`` lists all outcomes before the first error or timeout, and
    an error rate has a denominator from the first scrape.
    """
    key = (labels["model"], labels["device"], labels["precision"])
    with _initialised_lock:
        if key in _initialised_labels:
            return
        for outcome in OUTCOMES:
            REQUESTS_TOTAL.labels(**labels, outcome=outcome)
        REQUESTS_IN_FLIGHT.labels(**labels)
        _initialised_labels.add(key)


def initialise_default_labels() -> None:
    """Pre-initialise the series of the configured model and device."""
    try:
        initialise_labels(default_labels())
    except Exception:  # noqa: BLE001 - metrics must never break the service
        logger.warning("Could not pre-initialise transcription metrics", exc_info=True)


class RequestStats:
    """Per-request ASR timings, summed over chunks.

    Created by the endpoint and passed explicitly through ``Pipeline`` to
    ``ASRComponent``, which calls :meth:`add_chunk` after each backend call.
    Never shared between requests.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.chunks = 0
        self.inference_s = 0.0
        self.audio_duration_s = 0.0
        self.queue_wait_s = 0.0
        self._complete = True
        self._queue_chunks = 0

    def add_chunk(self, timings, wall_s, chunk_start=None, chunk_end=None) -> None:
        """Add one chunk's timings.

        Args:
            timings: ``{"inference_s", "queue_wait_s", "audio_duration_s"}`` as
                returned by the backend under ``"timings"``; missing or
                ``None`` values use the fallbacks below.
            wall_s: Wall time of the backend ``transcribe()`` call; used as
                inference time when the backend measures none.
            chunk_start: Chunk start in the recording (seconds).
            chunk_end: Chunk end in the recording (seconds). ``end - start`` is
                the audio duration when the backend reports none.
        """
        try:
            timings = timings if isinstance(timings, dict) else {}
            inference = _valid_seconds(timings.get("inference_s"))
            if inference is None:
                inference = _valid_seconds(wall_s)
            audio = _valid_seconds(timings.get("audio_duration_s"))
            if audio is None and chunk_start is not None and chunk_end is not None:
                audio = _valid_seconds(float(chunk_end) - float(chunk_start))
            queue_wait = _valid_seconds(timings.get("queue_wait_s"))
            with self._lock:
                self.chunks += 1
                self._complete = self._complete and inference is not None and audio is not None
                if inference is not None:
                    self.inference_s += inference
                if audio is not None:
                    self.audio_duration_s += audio
                if queue_wait is not None:
                    self.queue_wait_s += queue_wait
                    self._queue_chunks += 1
        except Exception:  # noqa: BLE001 - metrics must never break transcription
            with self._lock:
                self._complete = False
            logger.warning("Could not record ASR chunk timings", exc_info=True)


class TranscriptionMetrics:
    """Lifecycle of one counted transcription request.

    :meth:`start` increments the in-flight gauge; :meth:`finish` decrements it
    once and records the outcome. ``finish(None)`` (client disconnect before
    the final ``[DONE]`` frame) counts no outcome and observes nothing. Histograms are observed only for ``ok``
    and only when at least one chunk was transcribed, so a failure never
    creates a sample.
    """

    def __init__(self, labels: dict[str, str]) -> None:
        self.labels = labels
        self.stats = RequestStats()
        self._started = False
        self._finished = False
        self._gauge = None
        self._lock = threading.Lock()

    @classmethod
    def for_device(cls, device) -> "TranscriptionMetrics":
        """Tracker labelled with the configured final pool on ``device``."""
        try:
            labels = default_labels(device)
        except Exception:  # noqa: BLE001
            logger.warning("Could not resolve transcription metric labels", exc_info=True)
            labels = build_labels("unknown", device, None)
        return cls(labels)

    def start(self) -> None:
        with self._lock:
            if self._started or self._finished:
                return
            self._started = True
            try:
                initialise_labels(self.labels)
                gauge = REQUESTS_IN_FLIGHT.labels(**self.labels)
                gauge.inc()
                self._gauge = gauge
            except Exception:  # noqa: BLE001
                logger.warning("Could not update in-flight metric", exc_info=True)

    def finish(self, outcome: str | None) -> None:
        """Record the request once.

        Args:
            outcome: ``"ok"``, ``"error"``, ``"timeout"``, or ``None`` to count
                nothing (client disconnect, caller rejection).
        """
        with self._lock:
            if self._finished:
                return
            self._finished = True
            gauge = self._gauge
        if gauge is not None:
            try:
                gauge.dec()
            except Exception:  # noqa: BLE001
                logger.warning("Could not release in-flight metric", exc_info=True)
        if outcome not in OUTCOMES:
            return
        try:
            initialise_labels(self.labels)
            REQUESTS_TOTAL.labels(**self.labels, outcome=outcome).inc()
        except Exception:  # noqa: BLE001
            logger.warning("Could not record transcription outcome", exc_info=True)
        if outcome == OUTCOME_OK:
            self._observe()

    def _observe(self) -> None:
        stats = self.stats
        with stats._lock:  # pylint: disable=protected-access
            if stats.chunks == 0:
                return
            # Inference and audio are observed together or not at all, so
            # both histograms keep the same _count and RTFx (audio _sum /
            # inference _sum) always pairs matching requests.
            if not stats._complete:
                return
            inference = stats.inference_s
            audio = stats.audio_duration_s
            queue_wait = stats.queue_wait_s if stats._queue_chunks == stats.chunks else None
        try:
            DURATIONS.observe(self.labels, inference, audio)
        except Exception:  # noqa: BLE001
            logger.warning("Could not record paired ASR durations", exc_info=True)
        if queue_wait is not None:
            try:
                QUEUE_WAIT_SECONDS.labels(**self.labels).observe(queue_wait)
            except Exception:  # noqa: BLE001
                logger.warning("Could not record ASR queue wait", exc_info=True)


initialise_default_labels()
