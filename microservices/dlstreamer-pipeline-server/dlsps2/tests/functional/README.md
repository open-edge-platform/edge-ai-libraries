<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# DLSPS 2.0 functional tests

Black-box tests of a **deployed** dlsps2 server over its REST API. They start real GStreamer
pipelines in the container and check the responses, the pipeline states and, for the metrics
tests, what reaches Metrics Manager.

## Running

Start the server first, then run the tests from the host:

```bash
cd docker && docker compose up -d && cd ..
make test-functional PYTHON=/path/to/venv/bin/python
```

The interpreter needs `pytest` and `httpx`.

```bash
python3 -m venv ~/.venvs/dlsps2-func && ~/.venvs/dlsps2-func/bin/pip install pytest httpx
```

| Setting | Default | Purpose |
|---------|---------|---------|
| `DLSPS_BASE_URL` | `http://localhost:8080` | Server under test. The run aborts if it is not reachable. |
| `FUNCTIONAL_TESTS` | `tests/functional` | Files or directories to run, for example `tests/functional/test_validate.py`. |
| `DLSPS_METRICS_URL` | `http://localhost:9090` | Metrics Manager, used by `test_metrics_export.py` only. |
| `DLSPS_METRICS_EXPORT_INTERVAL` | `10` | Export interval of the server in seconds. Must match `OTEL_EXPORT_INTERVAL_MILLIS`. |
| `DLSPS_METRICS_REQUIRED` | unset | When set, an unreachable Metrics Manager fails the metrics tests instead of skipping them. CI sets it. |

### Metrics tests

`test_metrics_export.py` needs the server to export to a Metrics Manager. Start the stack with the
`metrics` profile; `.env.metrics` turns the export on:

```bash
cd docker
docker compose --env-file .env --env-file .env.metrics up -d
```

Without Metrics Manager these tests are skipped and the rest of the suite is unaffected.

## Conventions

- Pipelines only use `videotestsrc`, `appsrc` and `fakesink`, so no models or media files are needed.
- Every test stops the pipelines it started (the `start_pipeline` fixture), and the HTTP clients ignore
  proxy variables so calls to the server are never routed through a proxy.
- Tests that pin CPUs only use cores 0 and 1, so the host needs at least two cores available to the
  container.
- Waiting uses `wait_for`, which polls until a condition holds or a timeout passes. A state that
  never arrives fails on the assertion after the helper returns.

## What is tested

| File | Checks |
|------|--------|
| `test_pipelines.py` | The pipeline lifecycle: start, `RUNNING`, frames produced, summary and status, `DELETE` and `ABORTED`, a finite pipeline reaching `COMPLETED`, and `409` for a finished or already stopped pipeline. Failures: a missing element, validation message, a runtime error and a parse error without validation. Options: `warmup_frames`, `cpu_cores` (valid and unavailable core), `restart_config`, `fps_element` (valid and unknown). Input errors: empty or missing pipeline, unknown and malformed instance ID. |
| `test_pipelines_concurrency.py` | Several pipelines at once: a failing pipeline does not affect a running one, pipelines pinned to different cores run in parallel, stopping one leaves the other running, a pipeline pinned to both cores, and a failure on one pinned core. |
| `test_validate.py` | `POST /validate` for valid and invalid pipelines, the cause named in the message (element, property, syntax, caps, missing file), a timeout for a pipeline that never prerolls, the status list, and the error responses. |
| `test_optimize.py` | `/optimize/preprocess`, a job's status and result shape, the status list, `409` while a job runs, cancel (running and finished), invalid requests, and unknown or malformed job IDs. |
| `test_elements.py` | `/elements` lists core and DL Streamer elements, details for one element, and `404` for an unknown one. |
| `test_devices.py` | `/devices` returns devices with properties, including the CPU. |
| `test_metrics_export.py` | OpenTelemetry export to Metrics Manager: FPS and state metrics of a running pipeline, start and first-frame times equal to the REST status, final values exported at once when a pipeline stops, short-lived pipelines exported before the next interval, and a separate series per pipeline. |

## Not covered

- The legacy named API (`POST /pipelines/{name}/{version}`), which needs a `config.json`.
- Inference pipelines with real models, GPU or NPU, and publishers (MQTT, OPC-UA, InfluxDB, S3).
- A completed optimizer run and the behaviour of automatic restarts.
