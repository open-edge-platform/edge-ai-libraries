<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# DLSPS 2.0 functional tests

Black-box tests of a **deployed** dlsps2 server over its REST API. They start real GStreamer
pipelines in the container and check the responses, the pipeline states and, for the metrics
tests, what reaches Metrics Manager.

## Running

Start the server and Metrics Manager with the test overlay, then run the tests from the host:

```bash
cd docker
docker compose --env-file .env --env-file .env.metrics -f docker-compose.yml -f docker-compose.test.yml up -d --wait
cd ..
make test-functional PYTHON=/path/to/venv/bin/python
# Show per-test progress.
make test-functional PYTHON=/path/to/venv/bin/python FUNCTIONAL_ARGS="-v -ra --durations=10"
```

The overlay, `docker/docker-compose.test.yml`, starts the server without proxy variables, which
`gvametapublish method=mqtt` needs (see [Detection tests](#detection-tests)), adds a healthcheck for `--wait`,
and runs Metrics Manager without GPU telemetry, so it needs no GPU or privileges. CI starts the stack the same
way and runs the whole suite in one step. Without `--env-file .env.metrics` the metrics tests are skipped; with
the plain `docker-compose.yml` the MQTT test also fails.

The interpreter needs `pytest` and `httpx`, plus `paho-mqtt` (2.x) for the MQTT test and the dependencies of the
groundtruth comparator (versions as in CI).

```bash
python3 -m venv ~/.venvs/dlsps2-func && ~/.venvs/dlsps2-func/bin/pip install pytest httpx "paho-mqtt>=2" \
  numpy==2.3.5 tabulate==0.10.0 colorlog==6.10.1 tqdm==4.67.1
```

| Setting | Default | Purpose |
|---------|---------|---------|
| `DLSPS_BASE_URL` | `http://localhost:8080` | Server under test. The run aborts if it is not reachable. |
| `FUNCTIONAL_TESTS` | `tests/functional` | Files or directories to run, for example `tests/functional/test_validate.py`. |
| `FUNCTIONAL_ARGS` | `-q` | pytest output options. CI uses `-v -ra --durations=10 --color=yes`: a line per test with progress, a summary of failed, errored and skipped tests with the reason, and the 10 slowest tests. |
| `DLSPS_METRICS_URL` | `http://localhost:9090` | Metrics Manager, used by `test_metrics_export.py` only. |
| `DLSPS_METRICS_EXPORT_INTERVAL` | `10` | Export interval of the server in seconds. Must match `OTEL_EXPORT_INTERVAL_MILLIS`. |
| `DLSPS_METRICS_REQUIRED` | unset | When set, an unreachable Metrics Manager fails the metrics tests instead of skipping them. CI sets it. |
| `DLSPS_LEGACY_REQUIRED` | unset | When set, a server without the test `config.json` fails the legacy API tests instead of skipping them. CI sets it. |
| `DLSPS_MQTT_HOST` / `DLSPS_MQTT_PORT` | `localhost` / `1883` | Broker as reached from the tests, used by the MQTT detection test. |
| `DLSPS_MQTT_ADDRESS` | `mqtt:1883` | Broker as reached from the server, passed to `gvametapublish address=`. |
| `DLSPS_CONTAINER` | `dlsps2-pipeline-server` | Server container the file detection tests read their output from with `docker exec`. |
| `DLSTREAMER_TESTS_DIR` | `dl-streamer-tests` in the dlsps2 directory | Checkout of [dl-streamer-tests](https://github.com/open-edge-platform/dl-streamer-tests), which provides the groundtruth comparator. CI pins a commit. |
| `DLSPS_UPDATE_GT` | unset | When set, the groundtruth test writes the groundtruth file instead of comparing with it. |

### Detection tests

`test_detection_pipeline.py` runs `gvadetect` with the dlsps 1.0 sample model
(`resources/models/geti/pallet_defect_detection`) on `resources/videos/warehouse.avi`, which the compose file
mounts at `/home/pipeline-server/resources`. `identity eos-after=300` limits the run to about 300 frames; a few
more can pass because frames already in the decoder are still pushed after EOS.

- The file test writes to the server's `/tmp` and reads the output with `docker exec` (`/tmp` is a tmpfs mount,
  which `docker cp` cannot read). It is skipped when the `docker` CLI is missing.
- The MQTT test subscribes to the compose broker and is skipped when `paho-mqtt` is missing. The server must run
  without `http_proxy`: Paho C 1.3.13, used by `gvametapublish`, sends MQTT through that proxy, even an empty
  one, and ignores `no_proxy`. The test overlay takes care of that.
- The `mqttpublisherpy` tests run the same detection for 50 frames with `publish-frame=false` and `true`, and
  subscribe to the compose broker. The server needs `user_plugins` in its `GST_PLUGIN_PATH` (the image has it; for
  a stale image mount `user_plugins` and set `ADDITIONAL_GST_PLUGIN_PATH`, see `user_plugins/python/README.md`).
  They start with `validate_pipeline=false`, because validation prerolls the pipeline and publishes the first two
  frames twice.
- The groundtruth test compares the file output with `groundtruth/pallet_defect_detection_warehouse_cpu.jsonl`
  using `VideoGTComparator` from dl-streamer-tests, with the defaults of its `regression_test` runner (IoU 0.9,
  absolute and relative difference 0.08, at most 3% failed frames). Only frames with a timestamp below 300
  frames are compared, because the frames after that vary between runs. It is skipped when dl-streamer-tests or
  the comparator dependencies are missing.

Only the comparator is needed from dl-streamer-tests, which CI fetches with a sparse checkout. To do the same
locally (into the default `DLSTREAMER_TESTS_DIR`):

```bash
git clone --filter=blob:none --no-checkout https://github.com/open-edge-platform/dl-streamer-tests
cd dl-streamer-tests
git sparse-checkout set --no-cone /functional_tests/gt_compare/ \
  /functional_tests/pipeline_test/regression_test/__init__.py \
  /functional_tests/pipeline_test/regression_test/config_keys.py
git checkout 6d0bb476d4f7bf5a8ab2ea0d84e71761284f26cf
```

Regenerate the groundtruth after an intended change of the model, video or pipeline, and review the diff:

```bash
DLSPS_UPDATE_GT=1 make test-functional PYTHON=/path/to/venv/bin/python \
  FUNCTIONAL_TESTS="tests/functional/test_detection_pipeline.py -k groundtruth"
```

### Metrics tests

`test_metrics_export.py` needs the server to export to a Metrics Manager. `.env.metrics` starts Metrics Manager
(`metrics` profile) and turns the export on, as in the command under [Running](#running). Without Metrics
Manager these tests are skipped and the rest of the suite is unaffected.

## Conventions

- Pipelines use `videotestsrc`, `appsrc` and `fakesink`, except the detection tests, which use the sample model
  and video from the dlsps 1.0 `resources` directory.
- Every test stops the pipelines it started (the `start_pipeline` fixture), and the HTTP clients ignore
  proxy variables so calls to the server are never routed through a proxy.
- Tests that pin CPUs only use cores 0 and 1, so the host needs at least two cores available to the
  container.
- Waiting uses `wait_for`, which polls until a condition holds or a timeout passes. A state that
  never arrives fails on the assertion after the helper returns.

## What is tested

| Test File Name | Checks |
|----------------|--------|
| `test_pipelines.py` | The pipeline lifecycle: start, `RUNNING`, frames produced, summary and status, `DELETE` and `ABORTED`, a finite pipeline reaching `COMPLETED`, and `409` for a finished or already stopped pipeline. Failures: a missing element, validation message, a runtime error and a parse error without validation. Options: `warmup_frames`, `cpu_cores` (valid and unavailable core), `restart_config`, `fps_element` (valid and unknown). Input errors: empty or missing pipeline, unknown and malformed instance ID. |
| `test_pipelines_concurrency.py` | Several pipelines at once: a failing pipeline does not affect a running one, pipelines pinned to different cores run in parallel, stopping one leaves the other running, a pipeline pinned to both cores, and a failure on one pinned core. |
| `test_validate.py` | `POST /validate` for valid and invalid pipelines, the cause named in the message (element, property, syntax, caps, missing file), a timeout for a pipeline that never prerolls, the status list, and the error responses. |
| `test_optimize.py` | `/optimize/preprocess`, a job's status and result shape, the status list, `409` while a job runs, cancel (running and finished), invalid requests, and unknown or malformed job IDs. |
| `test_elements.py` | `/elements` lists core and DL Streamer elements, details for one element, and `404` for an unknown one. |
| `test_devices.py` | `/devices` returns devices with properties, including the CPU. |
| `test_detection_pipeline.py` | A decode, `gvadetect`, `gvametaconvert` and `gvametapublish` pipeline on the sample video reaches `COMPLETED` after about 300 frames, and the metadata published to a JSON Lines file and over MQTT has increasing timestamps, the video resolution, model labels, and valid confidences and bounding boxes. The file output also matches the groundtruth of the first 300 frames. `mqttpublisherpy` publishes one message per frame (about 50 frames) with the `metadata` and `blob` envelope, consecutive `frame_id`, `img_format`, the detection metadata, an empty `blob` for `publish-frame=false` and a JPEG of the video resolution for `true`. Stopping a running detection pipeline ends in `ABORTED` with complete JSON lines in the output file, and the worker runs the next pipeline. |
| `test_pipeline_restart.py` | `restart_config` with a source file that is missing at runtime (validation off): the pipeline is restarted `max_attempts` times with the backoff (counted from its distinct start times) and ends in `ERROR`; a pipeline failing validation is not restarted; a stop during the backoff ends in `ABORTED` and the scheduled restart does not run. |
| `test_legacy_api.py` | The named-pipeline API with `config/config.json` (the `pallet_defect_detection` pipeline of `configs/default/config.json`, limited to about 300 frames and writing metadata to `/dev/null`): the catalog (`GET /pipelines`), `POST /pipelines/user_defined_pipelines/pallet_defect_detection` with a `source` URI and `detection-properties` reaching `COMPLETED`, and the built launch command. Errors: unknown pipeline (404), missing source (400), and a source or metadata file path outside the resources directory (400). Skipped when the server runs without that `config.json`. |
| `test_metrics_export.py` | OpenTelemetry export to Metrics Manager: FPS and state metrics of a running pipeline, start and first-frame times equal to the REST status, final values exported at once when a pipeline stops, short-lived pipelines exported before the next interval, and a separate series per pipeline. |

## Not covered

- Legacy API source and destination types other than a file URI (RTSP, MQTT, OPC-UA, ...), and `auto_start`.
- Inference on GPU or NPU, and the publisher elements (`mqttsinkpy`, OPC-UA, InfluxDB, S3).
- A completed optimizer run, and a restart that succeeds after a source becomes reachable again.
