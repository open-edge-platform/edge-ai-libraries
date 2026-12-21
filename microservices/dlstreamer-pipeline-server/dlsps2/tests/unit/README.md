<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# DLSPS 2.0 unit tests

Fast tests of the dlsps2 source in `src/`. They need no running server and no GPU. Apart
from the publisher element tests, which run small CPU pipelines, they use no real pipelines: GStreamer workers, OpenVINO, the DL Streamer optimizer and the pipeline
and optimizer managers are replaced by fakes or mocks. REST routers are exercised with the
FastAPI `TestClient`.

## Running

```bash
make test       # unit tests, inside the dlsps2 image
make coverage   # same, plus a coverage report in /tmp/htmlcov-dlsps2
make lint       # pylint (errors only) on src and tests
```

The tests run inside the image (`IMAGE=dlsps2.0` by default) because `src/` imports
`gi` (GStreamer) and other packages that are only available there. `src/` and `tests/`
are mounted read-only, so no rebuild is needed after a code change.

## What is tested

### REST API (`src/api`)

| Test File Name | Checks |
|----------------|--------|
| `test_pipelines_router.py` | `/pipelines` routes with a mocked manager: start and the options passed through, empty pipeline rejected, status list, summary, status and stop (200, 404, 409), pipeline catalog, named-pipeline start (503, 404, 400, 200) and `config.json` autostart. |
| `test_pipelines_router_validation.py` | Path parameters: a non-UUID instance ID and invalid characters in name or version are rejected with 422 and never reach the handler. |
| `test_validate_router.py` | `/validate` routes: submit with the default and a custom timeout, empty pipeline, missing manager (503), status list, status by ID, unknown ID (404). |
| `test_validate_router_validation.py` | Validation ID path-parameter allowlist. |
| `test_optimize_router.py` | `/optimize` routes: start, empty pipeline (400), busy optimizer (409), shutting down (503), preprocess and its failure, status and result queries, cancel (200, 409, 404). |
| `test_optimize_router_validation.py` | Job ID path-parameter allowlist. |
| `test_elements.py` | `gst-inspect` output parsing and sorting, timeouts and failures, the fallback when details are unavailable, and the `/elements` router. |
| `test_openvino_devices.py` | OpenVINO device probing: only read-only properties are cached, enum values are converted to JSON, `/devices` serves the cache and returns 503 when discovery failed. |

### Legacy `config.json` support (`src/config`)

| Test File Name | Checks |
|----------------|--------|
| `test_config_models.py` | Pydantic models: publisher settings, pipeline parameters, pipeline entries, the full config and pipeline lookup by name. |
| `test_config_loader.py` | Loading and validating a `config.json` file. |
| `test_config_converter.py` | Building a pipeline string from a config entry and injecting request parameters as element properties. |
| `test_config_compat.py` | Applying `source` and `destination` from a request to a pipeline: metadata and frame destinations, fan-out to several sinks through a shared `tee`, and source replacement. |
| `test_path_validator.py` | Path traversal protection for `file://` sources and file destinations, and permission hardening of output files. |

### Pipeline engine (`src/core`)

| Test File Name | Checks |
|----------------|--------|
| `test_pipeline_manager.py` | State machine for stop and restart: stop of queued, running, stopping and restarting instances, a stop racing a failed start, error versus end of stream, restart only after teardown, `max_attempts`, and no restart after a cancel. |
| `test_validation_skip.py` | `validate_pipeline` on or off, with valid and invalid pipelines, and the initial `QUEUED` state. |
| `test_worker_recycle.py` | Idle recycling of the unpinned GStreamer worker: configured by environment, disabled by 0, not applied to busy workers, once per pipeline run. |
| `test_gst_worker.py` | FPS counting in the worker: buffer probes, polling, final FPS flushed at teardown, stop of an unknown instance, a failed start reported as stopped, and metric events. |
| `test_core_gst_validator.py` | The pipeline validator: logging setup, parsing, draining bus messages and the verdict for valid and invalid pipelines. |
| `test_audit.py` | The audit logger: name, no propagation to the root logger, no duplicate handlers. |

### User plugins (`user_plugins/python`)

| File | Checks |
|------|--------|
| `test_mqtt_publisher.py` | `mqttpublisherpy` on real GStreamer with a mocked MQTT client: broker host and port validation, frame conversion and JPEG encoding for each supported format and for padded rows, merging of GVA messages (including real `gvametaconvert` output), `frame_id`, `img_format` and `time`, pass-through of buffers, the disconnected broker, publish errors, TLS and protocol settings, and start failures on bad settings. |

`conftest.py` loads the plugin file and registers its `__gstelementfactory__` with the real
`gi`, before the other test modules replace `gi` with mocks. Its `real_gi` fixture restores
the real modules while these tests run.

### Optimizer (`src/core`)

| Test File Name | Checks |
|----------------|--------|
| `test_optimizer.py` | The `/optimize` request schema (defaults and invalid values), worker configuration for each profile and mode with a fake DL Streamer optimizer, the event stream, cancel and search budget, and preprocess. |
| `test_optimizer_manager.py` | Job lifecycle with a fake worker process: submit, busy and shutdown rules, cancel with the kill timer, worker I/O and unexpected exit, final states, and preprocess errors. |

### Metrics and telemetry (`src/core`)

| Test File Name | Checks |
|----------------|--------|
| `test_metrics.py` | The DL Streamer bus-message contract: latency windows, merging, distributions and GenAI values. |
| `test_telemetry.py` | OpenTelemetry export: which metrics are exported, retention of finished pipelines, flush when a pipeline finishes, the collection snapshot, and real OTLP JSON delivery to a local HTTP collector. |

## Not covered here

- `api/main.py` (startup and shutdown) and the publisher sinks in `core/publishers/`
  (`mqttsinkpy`, `opcuasinkpy`, `influxsinkpy`, `s3sinkpy`).
- Real GStreamer pipelines, inference, GPU and NPU. See the [functional tests](../functional/README.md)
  for tests against a deployed server.
