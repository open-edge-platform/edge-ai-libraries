# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""GET /metrics and the per-path transcription KPIs."""
import threading
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from fastapi.testclient import TestClient
from prometheus_client import REGISTRY
from prometheus_client.parser import text_string_to_metric_families

import main
from utils import metrics, preload_models
from utils.service_metrics import NativeDecode

UPLOAD_LABELS = {"model", "device", "precision"}
# mode -> (operation, path, form data, counted by the upload KPIs)
PATHS = {
    "buffered": ("upload", "/v1/audio/transcriptions", {}, True),
    "sse": ("upload", "/v1/audio/transcriptions", {"stream": "true"}, True),
    "ndjson": ("upload", "/v1/audio/transcriptions/stream", {}, False),
    "file": ("vss_transcription", "/transcriptions", {"include_timestamps": "false"}, False),
}


class FakePipeline:
    POOL_FINAL = "final"
    fail_after_first_text = False

    def __init__(self, *args, request_stats=None, **kwargs):
        self.request_stats = request_stats
        self.session_id = "sess"
        self.asr_model_name = "whisper-base"

    def stream_transcribe(self, request, language=None):
        if self.request_stats is not None:
            self.request_stats.add_chunk({"inference_s": 0.5, "audio_duration_s": 2.0, "queue_wait_s": 0.1}, 0.5)
        yield {"event": "transcription.chunk", "text": "hello", "segments": []}
        if self.fail_after_first_text:
            raise RuntimeError("late failure")
        yield {"event": "transcription.completed", "text": "hello", "language": "en", "segments": []}

    def transcribe(self, request, language=None):
        list(self.stream_transcribe(request, language))
        return {"text": "hello", "language": "en", "duration": 2.0, "segments": []}


@contextmanager
def _service():
    with (
        patch("main.ensure_model"),
        patch("main.preload_models"),
        patch("main.provision_at_startup"),
        patch("api.openai_endpoints.resolve_asr_device", side_effect=lambda p, m, d: str(d).upper()),
        patch("api.openai_endpoints.save_audio_file", return_value=("clip.wav", __file__)),
        patch("api.custom_endpoints.save_audio_file", return_value=("clip.wav", __file__)),
        patch("api.openai_endpoints.Pipeline", FakePipeline),
        patch("api.custom_endpoints.Pipeline", FakePipeline),
        TestClient(main.app, raise_server_exceptions=False) as client,
    ):
        yield client


def _post(client, mode, **data):
    _, path, form, _ = PATHS[mode]
    return client.post(path, data={**form, **data}, files={"file": ("clip.wav", b"audio", "audio/wav")})


def _sample(name, **labels):
    return REGISTRY.get_sample_value(f"audio_analyzer_{name}", labels) or 0


def _snapshot(mode):
    op = {"operation": PATHS[mode][0], "mode": mode}
    upload = metrics.default_labels()
    return {
        "ok": _sample("operations_total", **op, outcome="ok", reason="response"),
        "late_error": _sample("operations_total", **op, outcome="error", reason="incomplete_response"),
        "rejected": _sample("operations_total", **op, outcome="rejected", reason="response"),
        "first_text": _sample("first_text_seconds_count", **op),
        "upload_ok": _sample("requests_total", **upload, outcome="ok"),
        "upload_error": _sample("requests_total", **upload, outcome="error"),
        "upload_inference": _sample("inference_seconds_count", **upload),
        "in_flight": _sample("operations_in_flight", **op) + _sample("requests_in_flight", **upload),
    }


def _delta(before, mode):
    after = _snapshot(mode)
    return {key: after[key] - before[key] for key in after if after[key] != before[key]}


class MetricsTests(unittest.TestCase):
    def setUp(self):
        FakePipeline.fail_after_first_text = False

    def test_scrape_runs_on_its_own_executor(self):
        # Neither Starlette's worker pool nor the default executor (MinIO
        # downloads) may hold up a scrape.
        threads = []

        def exposition(registry):
            threads.append(threading.current_thread().name)
            return b""

        with _service() as client, patch("main.generate_latest", side_effect=exposition):
            self.assertEqual(client.get("/metrics").status_code, 200)
        self.assertEqual(len(threads), 1)
        self.assertTrue(threads[0].startswith("metrics-scrape"), threads)

    def test_legacy_openvino_whisper_loads_the_requested_model(self):
        # Native metric labels name the pool's model; the backend must load it.
        from components.asr.openvino import whisper as ov_whisper

        with patch.object(ov_whisper, "get_asr_model_path", side_effect=RuntimeError("stop")) as model_path, \
                self.assertRaises(RuntimeError):
            ov_whisper.Whisper("whisper-tiny", "CPU")
        model_path.assert_called_once_with("whisper-tiny")

    def test_scrape_failure_returns_503_and_logs_cause(self):
        with _service() as client, patch("main.generate_latest", side_effect=RuntimeError("collector broken")), \
                self.assertLogs("main", "WARNING") as logs:
            response = client.get("/metrics")
        self.assertEqual(response.status_code, 503)
        self.assertIn("collector broken", "\n".join(logs.output))

    def test_scrape_keeps_upload_series_and_labels_and_adds_new_families(self):
        with _service() as client:
            self.assertEqual(_post(client, "buffered").status_code, 200)
            response = client.get("/metrics")

        self.assertEqual(response.status_code, 200)
        families = {f.name: f for f in text_string_to_metric_families(response.text)}
        upload = {
            "audio_analyzer_inference_seconds": UPLOAD_LABELS,
            "audio_analyzer_audio_duration_seconds": UPLOAD_LABELS,
            "audio_analyzer_queue_wait_seconds": UPLOAD_LABELS,
            "audio_analyzer_requests": UPLOAD_LABELS | {"outcome"},  # exposed as requests_total
            "audio_analyzer_requests_in_flight": UPLOAD_LABELS,
        }
        for name, labels in upload.items():
            with self.subTest(name=name):
                self.assertEqual({k for s in families[name].samples for k in s.labels} - {"le"}, labels)
        for name in ("operations", "operations_in_flight", "operation_seconds", "first_text_seconds",
                     "stage_seconds", "native_decode_attempts", "native_decode_queue_seconds",
                     "native_inference_seconds", "native_audio_seconds"):
            self.assertIn(f"audio_analyzer_{name}", families)

    def test_each_path_records_one_ok_operation(self):
        with _service() as client:
            for mode, (_, _, _, counted) in PATHS.items():
                with self.subTest(mode=mode):
                    before = _snapshot(mode)
                    self.assertEqual(_post(client, mode).status_code, 200)
                    expected = {"ok": 1}
                    if mode in ("sse", "ndjson"):
                        expected["first_text"] = 1
                    if counted:
                        expected.update(upload_ok=1, upload_inference=1)
                    self.assertEqual(_delta(before, mode), expected)

    def test_stream_failure_after_200_counts_as_error(self):
        FakePipeline.fail_after_first_text = True
        with _service() as client:
            for mode in ("sse", "ndjson"):
                with self.subTest(mode=mode):
                    before = _snapshot(mode)
                    self.assertEqual(_post(client, mode).status_code, 200)
                    expected = {"late_error": 1, "first_text": 1}
                    if mode == "sse":
                        expected["upload_error"] = 1
                    self.assertEqual(_delta(before, mode), expected)

    def test_caller_rejection_is_not_an_error_or_an_upload_request(self):
        with _service() as client:
            before = _snapshot("buffered")
            self.assertEqual(_post(client, "buffered", response_format="xml").status_code, 400)
        self.assertEqual(_delta(before, "buffered"), {"rejected": 1})

    def test_warmup_is_not_recorded(self):
        def counters():
            return sum(s.value for f in REGISTRY.collect() if f.name.startswith("audio_analyzer_")
                       for s in f.samples if s.name.endswith(("_total", "_count")))

        def transcribe(*args, **kwargs):
            with NativeDecode(audio=1.0):
                return {"text": ""}

        before = counters()
        with patch("utils.preload_models.ASRComponent") as component:
            component.return_value.asr.transcribe.side_effect = transcribe
            preload_models.preload_models()
        component.return_value.asr.transcribe.assert_called_once()
        self.assertEqual(counters(), before)

    def test_metric_failure_never_breaks_transcription(self):
        with _service() as client, \
             patch("prometheus_client.metrics.MetricWrapperBase.labels", side_effect=RuntimeError("broken")), \
             patch.object(metrics._PairedDurations, "observe", side_effect=RuntimeError("broken")):
            for mode in PATHS:
                with self.subTest(mode=mode):
                    response = _post(client, mode)
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("hello" if mode != "file" else "completed", response.text)


if __name__ == "__main__":
    unittest.main()
