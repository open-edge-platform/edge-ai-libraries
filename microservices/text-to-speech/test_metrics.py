# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Tests for the Prometheus metrics on the speech endpoints and ``/metrics``."""
import asyncio
import threading
import unittest
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import anyio
import numpy as np
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect
from prometheus_client import REGISTRY
from prometheus_client.parser import text_string_to_metric_families

import main
from api import streaming_endpoints
from components.tts.errors import SpeechInputError
from components.tts.kokoro.kokoro_tts import KokoroTTSService
from dto.speech_dto import SpeechRequest
from utils import metrics

SAMPLE_RATE = 16000


def _sample(name, **labels):
    return REGISTRY.get_sample_value(f"tts_{name}", labels) or 0


class _Snapshot:
    """Reads every request series once so tests can assert deltas."""

    SERIES = (
        ("ttfa_count", "tts_time_to_first_audio_seconds_count", {}),
        ("ttfa_sum", "tts_time_to_first_audio_seconds_sum", {}),
        ("generate_count", "tts_generate_seconds_count", {}),
        ("generate_sum", "tts_generate_seconds_sum", {}),
        ("rtf_count", "tts_rtf_count", {}),
        ("rtf_sum", "tts_rtf_sum", {}),
        ("queue_count", "tts_queue_wait_seconds_count", {}),
        ("queue_sum", "tts_queue_wait_seconds_sum", {}),
        ("ok", "tts_requests_total", {"outcome": "ok"}),
        ("error", "tts_requests_total", {"outcome": "error"}),
        ("timeout", "tts_requests_total", {"outcome": "timeout"}),
        ("in_flight", "tts_requests_in_flight", {}),
    )

    def __init__(self, device="CPU"):
        self.device = device
        self.values = self._read()

    def _read(self):
        labels = metrics._labels(self.device)
        return {
            key: REGISTRY.get_sample_value(name, {**labels, **extra}) or 0.0
            for key, name, extra in self.SERIES
        }

    def delta(self):
        now = self._read()
        return {key: now[key] - self.values[key] for key in now}


def _result(seconds=1.0, queue_wait_s=None):
    return {
        "audio": [0.0] * int(seconds * SAMPLE_RATE),
        "sampling_rate": SAMPLE_RATE,
        "duration": round(seconds, 3),
        "model": "test-model",
        "variant": "default",
        "speaker": "af_heart",
        "language": "English",
        "instructions": None,
        "session_id": "test-session",
        "output_path": None,
        "queue_wait_s": queue_wait_s,
    }


def _chunk(index, seconds=0.5, queue_wait_s=None):
    return {**_result(seconds, queue_wait_s), "index": index}


def _scope(spec_version):
    return {"type": "http", "asgi": {"version": "3.0", "spec_version": spec_version}}


@contextmanager
def _real_stream(events):
    """The production SSE response over ``events`` (a list or a generator).

    Synthesis runs lazily inside the response, so the patches stay active
    until the caller has driven it.
    """
    with patch("api.streaming_endpoints.resolve_tts_device", return_value="CPU"), \
            patch("api.streaming_endpoints.Pipeline") as pipeline:
        pipeline.return_value.synthesize_stream.return_value = events
        yield streaming_endpoints.stream_speech(SpeechRequest(input="hello"))


class _Patched:
    """Starts the app with model download, preload and warm-up patched out."""

    def __init__(self, resolve_error=None):
        self.resolve = {"side_effect": resolve_error} if resolve_error else {"return_value": "CPU"}
        self._stack = ExitStack()

    def __enter__(self):
        stack = self._stack
        stack.enter_context(patch("main.ensure_model"))
        stack.enter_context(patch("main.preload_models"))
        stack.enter_context(patch("main.Pipeline")).return_value.synthesize.return_value = _result()
        stack.enter_context(patch("api.openai_endpoints.resolve_tts_device", **self.resolve))
        stack.enter_context(patch("api.streaming_endpoints.resolve_tts_device", **self.resolve))
        self.speech = stack.enter_context(patch("api.openai_endpoints.Pipeline"))
        self.stream = stack.enter_context(patch("api.streaming_endpoints.Pipeline"))
        self.client = stack.enter_context(TestClient(main.app, raise_server_exceptions=False))
        return self

    def __exit__(self, *exc_info):
        return self._stack.__exit__(*exc_info)


class SpeechMetricsTests(unittest.TestCase):
    def test_metrics_endpoint_exposes_contract_names(self):
        with _Patched() as app:
            app.speech.return_value.synthesize.return_value = _result(1.0, queue_wait_s=0.1)
            app.client.post("/v1/audio/speech", json={"input": "hello"})
            response = app.client.get("/metrics")
        self.assertEqual(response.status_code, 200)
        families = {f.name: f.samples for f in text_string_to_metric_families(response.text)}
        request = (
            "tts_time_to_first_audio_seconds", "tts_generate_seconds", "tts_rtf",
            "tts_queue_wait_seconds", "tts_requests", "tts_requests_in_flight",
        )
        for name in request:
            self.assertTrue(families.get(name), name)
        self.assertIn("tts_requests_total{", response.text)
        for name in (
            "tts_synthesis_request_duration_seconds", "tts_synthesis_encoding_seconds",
            "tts_native_synthesis_seconds", "tts_native_synthesis_rtf",
        ):
            self.assertIn(name, families)

    def test_success_records_once_per_mode(self):
        for mode in ("wav", "sse"):
            requests = _sample("synthesis_request_duration_seconds_count", mode=mode, outcome="ok")
            encoding = _sample("synthesis_encoding_seconds_count", mode=mode, outcome="ok")
            with self.subTest(mode=mode), _Patched() as app:
                app.speech.return_value.synthesize.return_value = _result(2.0, queue_wait_s=0.25)
                app.stream.return_value.synthesize_stream.return_value = [
                    _chunk(0, 1.0, queue_wait_s=0.125), _chunk(1, 1.0, queue_wait_s=0.125),
                ]
                before = _Snapshot()
                path = "/v1/audio/speech" if mode == "wav" else "/v1/audio/speech/stream"
                response = app.client.post(path, json={"input": "hello"})
                self.assertEqual(response.status_code, 200)
                delta = before.delta()
                for key in ("ok", "ttfa_count", "generate_count", "rtf_count", "queue_count"):
                    self.assertEqual(delta[key], 1, key)
                for key in ("error", "timeout", "in_flight"):
                    self.assertEqual(delta[key], 0, key)
                self.assertAlmostEqual(delta["queue_sum"], 0.25)
                self.assertAlmostEqual(delta["rtf_sum"], delta["generate_sum"] / 2.0)  # raw 2 s of samples
                self.assertEqual(
                    _sample("synthesis_request_duration_seconds_count", mode=mode, outcome="ok") - requests, 1
                )
                # SSE encodes each chunk; WAV encodes once.
                self.assertEqual(
                    _sample("synthesis_encoding_seconds_count", mode=mode, outcome="ok") - encoding,
                    1 if mode == "wav" else 2,
                )

    def test_caller_4xx_is_not_counted(self):
        cases = {
            "wav 400": ("/v1/audio/speech", {"input": "hello"}, None, 400),
            "wav 422": ("/v1/audio/speech", {"input": "hello", "response_format": "mp3"}, None, 422),
            "sse 400": ("/v1/audio/speech/stream", {"input": "hello"}, ValueError("bad device"), 400),
        }
        for name, (path, body, resolve_error, status) in cases.items():
            with self.subTest(name), _Patched(resolve_error) as app:
                app.speech.return_value.synthesize.side_effect = SpeechInputError("bad voice")
                before, unknown = _Snapshot(), _Snapshot(device=metrics.UNKNOWN_DEVICE)
                self.assertEqual(app.client.post(path, json=body).status_code, status)
                self.assertFalse(any(before.delta().values()), before.delta())
                self.assertFalse(any(unknown.delta().values()), unknown.delta())

    def test_stream_encoding_failure_counts_error(self):
        requests = _sample("synthesis_request_duration_seconds_count", mode="sse", outcome="error")
        with _Patched() as app, patch("api.streaming_endpoints._wav_bytes", side_effect=ValueError("bad WAV")):
            app.stream.return_value.synthesize_stream.return_value = [_chunk(0)]
            before = _Snapshot()
            response = app.client.post("/v1/audio/speech/stream", json={"input": "hello"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("Speech synthesis failed", response.text)
        delta = before.delta()
        self.assertEqual((delta["error"], delta["ok"], delta["in_flight"]), (1, 0, 0))
        self.assertEqual(_sample("synthesis_request_duration_seconds_count", mode="sse", outcome="error") - requests, 1)

    def test_client_disconnect_counts_neither_and_releases_gauge(self):
        # The real response, with http.disconnect arriving while the second
        # phrase is still being synthesized.
        cancelled = _sample("synthesis_request_duration_seconds_count", mode="sse", outcome="cancelled")
        resume = threading.Event()

        def phrases():
            yield _chunk(0)
            resume.wait(5)
            yield _chunk(1)

        before = _Snapshot()

        async def drive(response):
            audio_sent = asyncio.Event()

            async def receive():
                await audio_sent.wait()
                asyncio.get_running_loop().call_later(0.05, resume.set)
                return {"type": "http.disconnect"}

            async def send(message):
                if b"audio_base64" in message.get("body", b""):
                    self.assertEqual(before.delta()["in_flight"], 1)
                    audio_sent.set()

            await response(_scope("2.0"), receive, send)

        with _real_stream(phrases()) as response:
            asyncio.run(drive(response))
        delta = before.delta()
        self.assertEqual((delta["ok"], delta["error"], delta["in_flight"]), (0, 0, 0))
        self.assertEqual(_sample("synthesis_request_duration_seconds_count", mode="sse", outcome="cancelled") - cancelled, 1)

    def test_failed_error_event_send_keeps_error_and_releases_gauge(self):
        def phrases():
            yield _chunk(0)
            raise RuntimeError("device lost")

        before = _Snapshot()

        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            if b'"error"' in message.get("body", b""):
                raise OSError("client gone")

        with _real_stream(phrases()) as response, self.assertRaises(ClientDisconnect):
            asyncio.run(response(_scope("2.4"), receive, send))
        delta = before.delta()
        self.assertEqual((delta["error"], delta["ok"], delta["in_flight"]), (1, 0, 0))

    def test_disconnect_after_done_counts_ok(self):
        before = _Snapshot()

        async def drive(response):
            with anyio.CancelScope() as scope:
                async def receive():
                    return {"type": "http.disconnect"}

                async def send(message):
                    # The client leaves right after [DONE]: the generator is
                    # closed before it is resumed again.
                    if message.get("body") == b"data: [DONE]\n\n":
                        scope.cancel()

                await response(_scope("2.4"), receive, send)

        with _real_stream([_chunk(0)]) as response:
            asyncio.run(drive(response))
        delta = before.delta()
        self.assertEqual((delta["ok"], delta["error"], delta["generate_count"], delta["in_flight"]), (1, 0, 1, 0))

    def test_backend_value_error_counts_error(self):
        cases = {
            "wav": ("/v1/audio/speech", "synthesize", 400),
            "sse": ("/v1/audio/speech/stream", "synthesize_stream", 200),
        }
        for name, (path, method, status) in cases.items():
            with self.subTest(name), _Patched() as app:
                target = app.speech if name == "wav" else app.stream
                getattr(target.return_value, method).side_effect = ValueError("checkpoint type mismatch")
                before = _Snapshot()
                self.assertEqual(app.client.post(path, json={"input": "hello"}).status_code, status)
                delta = before.delta()
                self.assertEqual((delta["error"], delta["ok"], delta["in_flight"]), (1, 0, 0))

    def test_adapter_input_error_in_stream_is_not_counted(self):
        with _Patched() as app:
            app.stream.return_value.synthesize_stream.side_effect = SpeechInputError("bad voice")
            before = _Snapshot()
            response = app.client.post("/v1/audio/speech/stream", json={"input": "hello"})
        self.assertIn("bad voice", response.text)
        self.assertFalse(any(before.delta().values()), before.delta())

    def test_metrics_scrape_failure_logs_cause(self):
        with _Patched() as app, patch.object(metrics, "render", side_effect=RuntimeError("storage unusable")), \
                self.assertLogs("api.custom_endpoints", "WARNING") as logs:
            response = app.client.get("/metrics")
        self.assertEqual(response.status_code, 503)
        self.assertIn("storage unusable", "\n".join(logs.output))

    def test_native_time_excludes_queue_and_encoding(self):
        labels = dict(mode="wav", model="isolated-model", device="CPU", precision="fp32", runtime="openvino")
        config = SimpleNamespace(model_name=labels["model"], device="CPU", runtime="openvino", dtype="float32")
        clock = SimpleNamespace(now=0.0)

        def generate():
            clock.now += 2
            return _result(seconds=0.5)

        with patch.object(metrics, "time", SimpleNamespace(perf_counter=lambda: clock.now)):
            request = metrics.SpeechRequestMetrics(mode="wav")
            with request.track_native(), metrics.NativeSynthesis(config) as native:
                clock.now += 5  # queue wait
                result = native.call(generate)
                clock.now += 3
                native.audio_ready(result["audio"], result["sampling_rate"])
            with request.encoding():
                clock.now += 11
        self.assertEqual(_sample("native_synthesis_seconds_sum", **labels, outcome="ok"), 2)
        self.assertEqual(_sample("native_synthesis_rtf_sum", **labels), 4)

    def test_metrics_failure_never_breaks_synthesis(self):
        with _Patched() as app, patch.object(metrics, "GENERATE") as broken, \
                patch.object(metrics, "ENCODING") as broken_encoding:
            broken.labels.side_effect = RuntimeError("registry broken")
            broken_encoding.labels.side_effect = OSError("metrics storage unavailable")
            app.speech.return_value.synthesize.return_value = _result(1.0)
            before = _Snapshot()
            response = app.client.post("/v1/audio/speech", json={"input": "hello"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "audio/wav")
        self.assertEqual(before.delta()["ok"], 1)

    def test_kokoro_reports_fixed_precision_and_onnx_runtime(self):
        audio = np.zeros(12000, dtype=np.float32)
        synthesizer = SimpleNamespace(create=lambda *a, **kw: (audio, 24000), get_voices=lambda: ["af_heart"])
        tts_cfg = metrics.config.models.tts
        labels = dict(mode="sse", model="kokoro", device="CPU", precision="default", runtime="onnxruntime")
        for runtime in ("openvino", "pytorch", "kokoro"):
            calls = _sample("native_synthesis_seconds_count", **labels, outcome="ok")
            with (
                self.subTest(runtime=runtime),
                patch.object(tts_cfg, "name", "kokoro"),
                patch.object(tts_cfg, "runtime", runtime),
                patch.object(tts_cfg, "dtype", "int8"),
                patch.object(tts_cfg, "device", "CPU"),
                patch.object(KokoroTTSService, "_models", {}),
                patch.object(KokoroTTSService, "_load_model", return_value=synthesizer),
                patch("main.ensure_model"),
                patch("main.preload_models"),
                TestClient(main.app) as client,
            ):
                response = client.post("/v1/audio/speech/stream", json={"input": "Hello. Goodbye."})
                exposition = client.get("/metrics").text
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn('device="CPU",model="kokoro",precision="default"', exposition)
            self.assertNotIn('model="kokoro",precision="int8"', exposition)
            # One native observation per phrase.
            self.assertEqual(_sample("native_synthesis_seconds_count", **labels, outcome="ok") - calls, 2)


if __name__ == "__main__":
    unittest.main()
