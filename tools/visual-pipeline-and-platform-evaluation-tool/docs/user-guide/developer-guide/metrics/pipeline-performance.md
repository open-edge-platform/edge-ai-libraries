# Pipeline Performance

This article describes how ViPPET collects and reports pipeline-level performance metrics: throughput (FPS),
end-to-end latency and VLM generation metrics.

## Throughput

Pipelines run on DL Streamer Pipeline Server 2.0 (DLSPS), one server instance per stream. The server counts the
frames of each instance at one element. In `GET /pipelines/{id}/status` it reports the frames counted since the
first frame as `frame_count`, read about every second also when no frames arrive, with the time of that reading as
`frame_count_time`. ViPPET names that element as `fps_element` when it starts an instance: the stream's
`gvafpscounter` if it has exactly one, given the name `vippet_fps_counter` if it has none, otherwise the stream's
main sink. A server that ignores `fps_element` counts at the sink parsed last, so ViPPET also moves one branch to
the end of the launch string: the branch with `gvafpscounter` if exactly one branch has it and ends in a sink,
otherwise the branch that ends in the stream's main sink. In a VLM pipeline whose `gvafpscounter` sits after
`gvagenai`, the FPS is therefore the rate of the VLM branch, not of the decode branch beside it.
`Dlsps2PipelineRunner` (`vippet/dlsps2_runner.py`) polls the status of each instance every
`DLSPS2_POLL_INTERVAL_S` seconds (default `1`). Density tests use a warm-up of `2` seconds after every stream has
reported its first frame, or `5` seconds when the first frames of the first and the last stream are more than `3`
seconds apart: streams that start that far apart need a few seconds more to reach full speed. A density run
lasts `max_runtime` seconds after its warm-up. Other normal-mode runs use `DLSPS2_WARMUP_S` seconds (default
`5`), which is part of `max_runtime` and at most half a timed run. A stream's FPS is the growth of its
`frame_count` divided by the time between the readings, for as long as every stream runs. The server reads the
count about once a second on its own schedule, so a reading taken before the first frame of the last stream to
start does not open a counted interval. The seconds in which a bursty stream, such as a VLM branch, or a stream
below 1 fps passes no frames count too. The mean FPS per stream judges a density run; the slowest stream is
reported separately. While the run lasts, the runner pushes the mean FPS per stream between the last two
readings to metrics-manager as the live **FPS** metric, tagged with the `job_id`. The same request carries a
`pipeline_run` measurement with the stream count (`streams`) and the `phase` of the run: `1` while streams
start, `2` during the warm-up, `3` once the live FPS of every stream comes from an interval that counts towards
the result, and `4` while the streams stop. The runner pushes FPS `0` with phase `1` before it starts the
streams and with phase `4` while it stops them, because it reads no frame counts then. The live FPS of phases
`1` and `2` also averages streams without two readings yet as `0`. A stream whose `frame_count` stops
growing for `inactivity_timeout` seconds fails the run, and a stream without two readings, such as in a run shorter
than the warm-up, reports its final `avg_fps`.

## Latency

Latency measurement uses DL Streamer's `latency_tracer`. It tracks how long each buffer takes to traverse the
pipeline, from the source element to the sink element.

### How latency_tracer is activated

GStreamer tracers are set per process, so the tracer runs in the server for every pipeline the server runs,
including tests that do not ask for latency metrics. It is on by default and set with environment variables of
the `vippet` and `dlstreamer-pipeline-server` services in `compose.yml`:

| Environment variable      | Value                                                            | Purpose                                                                |
| ------------------------- | ---------------------------------------------------------------- | ---------------------------------------------------------------------- |
| `DLSPS2_GST_TRACERS`      | `latency_tracer(flags=pipeline,interval=1000,post-metrics=true)` | Passed to the server as `GST_TRACERS` (default); empty turns it off    |
| `DLSPS2_OTEL`             | `true` (default)                                                 | Server exports its metrics over OpenTelemetry to metrics-manager       |
| `DLSPS2_OTEL_INTERVAL_MS` | `1000` (default)                                                 | Export interval of the server, in milliseconds                         |

- **`flags=pipeline`** — measures the total source-to-sink latency (as opposed to per-element latency).
- **`interval=1000`** — the tracer reports statistics accumulated during each 1 000 ms window.
- **`post-metrics=true`** — the tracer posts every window as a `dlstreamer/latency-window` element message on the
  pipeline bus. The last, partial window is posted at end-of-stream.

A test with latency metrics enabled runs without them when `DLSPS2_OTEL` is not `true` or `DLSPS2_GST_TRACERS`
does not run `latency_tracer` with `post-metrics=true`: a warning is logged and the job details say so. A tracer
that predates
`post-metrics` posts no messages, so no samples arrive, and the runner logs a warning after the run.

### Latency samples

The server merges the windows of each source-sink branch over one export period and exports them, tagged with the
instance's `pipeline_id`, `source` and `sink`, as the `pipeline_latency_avg`, `_min`, `_max`, `_window` and
`_frames` gauges. `Dlsps2PipelineRunner` reads these series from metrics-manager every `DLSPS2_METRICS_POLL_S`
seconds (default `1`), only for its own instances, and derives one sample per export period:

| Sample field  | Value                                               | Meaning                                                                              |
| ------------- | --------------------------------------------------- | ------------------------------------------------------------------------------------ |
| `interval_ms` | `pipeline_latency_window`                           | Total length of the windows in the export period                                     |
| `avg_ms`      | `pipeline_latency_avg`                              | Mean source-to-sink latency of a frame                                               |
| `min_ms`      | `pipeline_latency_min`                              | Minimum source-to-sink latency of a frame                                            |
| `max_ms`      | `pipeline_latency_max`                              | Maximum source-to-sink latency of a frame                                            |
| `latency_ms`  | `pipeline_latency_window / pipeline_latency_frames` | **Deprecated.** Frame period (`1000 / fps`), a throughput measure, **not** a latency |

A frame's source-to-sink latency runs from the moment the source element outputs the frame to the moment the frame
is pushed into the sink, so the sink's own work is excluded. `latency_ms` is the mean time between output frames in
the period: it falls as throughput rises and says nothing about how long a frame spends in the pipeline. It is
deprecated and kept only for API compatibility; use `avg_ms` for the mean latency and `max_ms` for the worst case.

After the instances stop, the runner keeps reading until their final export arrives, for at most
`DLSPS2_OTEL_INTERVAL_MS` plus two seconds.

### Data flow

```text
DL Streamer Pipeline Server 2.0 (one instance per stream)
   │  bus: dlstreamer/latency-window, dlstreamer/genai-request
   ▼
OpenTelemetry export (OTLP/JSON, every DLSPS2_OTEL_INTERVAL_MS)
   │
   ▼
metrics-manager  (series tagged with the server's pipeline_id)
   │
   ▼
Dlsps2PipelineRunner (reads its own instances every DLSPS2_METRICS_POLL_S)
   │
   ▼
pipeline_latency / vlm_metrics samples  ──▶  HTTP POST to metrics-manager:9090/api/v1/metrics
   │
   ▼
metrics-manager  ──▶  SSE stream at /metrics/stream
   │
   ▼
Browser (EventSource) → Redux store → Latency chart components
```

1. **DL Streamer Pipeline Server 2.0** — runs each stream as its own instance. With the setup above, it exports
   the latency windows and `gvagenai` requests of every instance to metrics-manager, tagged with the instance's
   `pipeline_id`.
1. **Dlsps2PipelineRunner** — reads only the series of its own instances, and republishes each export period as
   ViPPET's own `pipeline_latency` and `vlm_metrics` samples with the job's tags.
1. **metrics-manager** — receives an HTTP POST with a `pipeline_latency` measurement (fields: `avg_ms`,
   `min_ms`, `max_ms`, `latency_ms`; tags: `stream_id`, `job_id`). It stores the sample and pushes it
   to connected SSE clients.
1. **UI (browser)** — an `EventSource` connection to `/metrics/stream` dispatches incoming messages to
   the Redux store. The latency chart components render avg / min / max over time.

### Latency in benchmark suites

Benchmark suites do not show a live latency chart. Instead, each test case stores a fixed set of latency
statistics computed from all `pipeline_latency` samples of its run.

**Enabling.** `BenchmarkManager` (`vippet/managers/benchmark_manager.py`) runs every test case as a performance test
with `enable_latency_metrics` set from the `BENCHMARK_ENABLE_LATENCY_METRICS` environment variable of the `vippet`
service (`compose.yml`, default `true`; any value other than `true`, case-insensitive, turns it off). The flag only
makes the runner read and republish latency samples; whether the server produces them still depends on `DLSPS2_OTEL`
and `DLSPS2_GST_TRACERS`, as described in [How latency_tracer is activated](#how-latency_tracer-is-activated).

**Collecting.** `TestsManager.test_performance_sync()` is called with `collect_metrics=True`. For the duration of the
job, `_MetricsSSECollector` (`vippet/managers/tests_manager.py`) subscribes to the metrics-manager SSE stream
(`/metrics/stream`) and records every event; the result carries them as JSON text in `metrics`. Test cases run
sequentially within a suite, but the stream polls all exposed Prometheus series. Collection and aggregation do not
filter by `job_id` or deduplicate samples, so retained samples from earlier jobs, samples from overlapping runs, and
repeated values across polls can contribute to the statistics. Disabling latency collection or the server's tracer
stops new latency samples but does not exclude retained series from benchmark results. The latency fields appear as
`pipeline_latency_avg_ms`, `pipeline_latency_min_ms`, and `pipeline_latency_max_ms` in these snapshots.

**Aggregating.** `BenchmarkManager._persist_test_case_result()` parses the events with
`benchmark_metrics.parse_metrics_text()` and computes six values with the functions of
`vippet/managers/benchmark_metrics.py`. Samples of all streams of the test case are pooled:

| Column (`BenchmarkTestCaseRun`) | Source metric             | Aggregation                                                                                 |
|---------------------------------|---------------------------|---------------------------------------------------------------------------------------------|
| `latency_max_ms`                | `pipeline_latency_max_ms` | `max()` of all samples                                                                      |
| `latency_max_stddev_ms`         | `pipeline_latency_max_ms` | Population standard deviation (`statistics.pstdev`) of all samples                          |
| `latency_avg_ms`                | `pipeline_latency_avg_ms` | Mean after dropping the first and last `TRIM_FRACTION` (10%) of samples in order of arrival |
| `latency_avg_stddev_ms`         | `pipeline_latency_avg_ms` | Population standard deviation of all samples (not trimmed)                                  |
| `latency_min_ms`                | `pipeline_latency_min_ms` | `min()` of all samples                                                                      |
| `latency_min_stddev_ms`         | `pipeline_latency_min_ms` | Population standard deviation of all samples                                                |

Each value is `None` when no sample of its metric was recorded. The trimming of `latency_avg_ms` is the same as for
the averaged utilization metrics (CPU, GPU, memory, power) and drops warm-up and shutdown samples; it is skipped when
there are too few samples to trim. The raw events stay in the `metrics` column of the test case run.

**Storing and exposing.** The six values are nullable `Float` columns of the `BenchmarkTestCaseRun` ORM model
(`vippet/orm_models.py`) and fields of the `BenchmarkTestCaseRun` API schema (`vippet/api/api_schemas.py`). They are
returned by:

- `GET /api/v1/benchmarks/{suite_slug}/run/{run_id}` — every test case run of the suite run.
- `GET /api/v1/benchmarks/{suite_slug}/run/{run_id}/test/{test_run_id}` — a single test case run.
- `GET /api/v1/benchmarks/{suite_slug}/run/{run_id}/csv` — as the `latency_avg_ms`, `latency_avg_stddev_ms`,
  `latency_max_ms`, `latency_max_stddev_ms`, `latency_min_ms` and `latency_min_stddev_ms` columns of the test-case
  rows, empty when `None`.

Latency does not take part in the performance, efficiency or overall scores.

**Displaying.** In the UI, `BenchmarkSuiteRunDetailsTable.tsx` (`ui/src/features/benchmarks/`) renders the
**Latency** column of the test-case table with the `LatencyMetrics` component (`LatencyMetrics.tsx`). It shows
`latency_max_ms` and, in a `HoverCard` (`ui/src/components/ui/hover-card.tsx`, shadcn), the max / avg / min values
with their standard deviations. The column shows a spinner while the test case runs and `-` when `latency_max_ms` is
not a number. `BenchmarkWorkloadSummary.tsx` draws `latency_max_ms` per variant and stream count in the **Latency**
summary chart of a workload, with missing values drawn as `0`.

```text
BenchmarkManager ── enable_latency_metrics=BENCHMARK_ENABLE_LATENCY_METRICS ──▶ TestsManager (performance test)
                                                                                   │
metrics-manager /metrics/stream ──▶ _MetricsSSECollector ──▶ metrics (JSON text) ◀─┘
                                                                │
                                                                ▼
                         benchmark_metrics.latency_*() ──▶ BenchmarkTestCaseRun.latency_* (DB)
                                                                │
                                         ┌──────────────────────┼──────────────────────┐
                                         ▼                      ▼                      ▼
                              GET .../run/{run_id}    GET .../test/{test_run_id}   GET .../csv
                                         │
                                         ▼
                     UI: LatencyMetrics (column + hover card), Latency summary chart
```

## VLM generation metrics

Pipelines with a `gvagenai` element that runs with `metrics=true` report the performance of generation requests.
`Dlsps2PipelineRunner` asks the server for its `gvagenai` properties (`GET /elements/gvagenai`) and adds
`post-metrics=true` to such an element only when the server's `gvagenai` has the property, because an unknown
property fails parsing. The element then posts a `dlstreamer/genai-request` message per request, and the server
exports the `genai_ttft`, `genai_tpot` and `genai_generate_duration` histograms. The runner republishes them as a
`vlm_metrics` sample with `ttft_ms`, `tpot_ms` and `generate_duration_ms`, tagged with the element name as
`stream_id`. Each value is the mean over the requests of one export period.

Without the `post-metrics` property, a performance test falls back to the `metrics` block of the JSON answer each
`gvagenai` writes, read through the event files of `vippet/pipeline_events.py`, with one warning per run. That
block holds the means over every request since the element started, not per-period values. They are pushed as
`ttft_mean`, `tpot_mean` and `generate_duration_mean`.
