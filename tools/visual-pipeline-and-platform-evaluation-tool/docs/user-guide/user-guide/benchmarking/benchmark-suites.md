# Benchmark Suites

ViPPET is built with 3 predefined Benchmark Suites:

- Retail Suite: Retail benchmark suite covering retail analytics pipelines.
- Metro Suite: Metro benchmark suite covering city and transport analytics pipelines.
- Manufacturing Suite: Manufacturing benchmark suite covering defect detection.

Benchmark Suites are located on the left menu under "Benchmarks".

![Benchmark list](../../_assets/benchmarks_list_light.png)

A benchmark suite is a repeatable evaluation plan for a single workload category such as retail, metro, or manufacturing.
Each suite contains one or more workloads, and each workload defines a pipeline together with the concrete benchmark
configurations, including the selected pipeline variant and stream count for each test. This allows ViPPET to compare
the same use case across different hardware configurations and workload intensities.

Open the benchmark suite you want to run to see more details:

![Benchmark workloads](../../_assets/benchmark_workloads_light.png)

The suite detail view lists all pipelines (workloads) used in that benchmark, together with the variants selected for
performance testing and the stream counts used for each test. The table also includes the pipeline description, input
source, and model(s) used for the scenario. This view is useful for understanding not only what is being measured, but
also which pipeline configuration is expected to perform best under different concurrency levels.

To run the selected benchmark suite, press the **Run Benchmark** button. Only one benchmark run can be active at a
time. After the run starts, the button changes to **Stop Benchmark** so the execution can be interrupted manually if
needed. ViPPET evaluates the configured performance tests in order, moving from the first workload to the last and
executing each variant/stream-count combination in sequence.

![Benchmark running](../../_assets/benchmark_running_light.png)

During execution, the run details page lets you track progress and inspect the status of each active or completed
performance test. The page updates as each workload and test case is started, finished, failed, cancelled, or skipped.

In the *Actions* column there is an arrow icon that reveals the details page.

![Benchmark run details](../../_assets/benchmark_running_details_light.png)

Here you can inspect the live results of a particular performance test. Each row in the workload table reports:

- **Variant** - pipeline variant used for performance test
- **Streams** - number of streams passed to performance test payload
- **Duration** - time of execution. The test should loop the video (if short) and process it for about 30 seconds
- **Total FPS** - main result of the test, shows the FPS achieved for current setup
- **Per stream FPS** - total FPS divided per number of streams
- **Latency** - the highest end-to-end pipeline latency observed during the test, in milliseconds. Hover over the
  value to see the maximum, average, and minimum latency with their standard deviations. A dash (`-`) means no
  latency data was collected for the test. See [Latency in benchmark results](#latency-in-benchmark-results)
- **CPU** - CPU utilization during the test
- **GPU** - GPU utilization during the test
- **NPU** - NPU utilization during the test
- **Media** - Media utilization during the test
- **Memory** - Memory utilization during the test
- **Power** - Average power consumption during the test
- **Status** - one of: **Queued** (test waiting to be executed), **Running** (currently running), **Failed**
    (execution finished with an error), **Cancelled** (manually cancelled performance test execution), or **Skipped**
    (test was not able to execute because of hardware mismatch).

Running performance test can be cancelled by selecting *Cancel test* from actions menu of currently executed
performance test. The data collected will be returned and calculated and test will be marked as *cancelled*. If at
least one test is *cancelled* the workload will be set to *cancelled* and the whole benchmark run will also be marked
as *cancelled*.

When the benchmark run is *completed*, ViPPET calculates scores for each workload and for the full suite. A workload
score is derived from all completed test-case results for that workload, and a suite score is derived from all
completed workload results in that suite. This means the overall benchmark result reflects the full execution of the
configured test matrix, not just a single best run.

![Benchmark completed](../../_assets/benchmark_completed_light.png)

## Workload summary charts

When a workload is no longer running, its expanded row shows three bar charts above the test-case table. Each chart
groups the test cases by stream count (X axis) and draws one bar per pipeline variant, so you can compare variants at
the same load:

| Chart         | Value per bar                                                 | Better |
|---------------|---------------------------------------------------------------|--------|
| **Total FPS** | Total FPS of the test case                                    | Higher |
| **Latency**   | Highest end-to-end latency of the test case (`Latency` value) | Lower  |
| **Power**     | Average power consumption of the test case, in watts          | Lower  |

Variants whose test cases were all skipped (for example, because the device is not available) are not shown. A test
case without a value, such as a test without latency data, is drawn as `0`.

![Benchmark workload summary charts](../../_assets/benchmark_workload_summary_light.png)

## Latency in benchmark results

By default, every test case of a benchmark suite is run with latency metrics enabled, so besides FPS and resource
usage, the results also show how long a video frame takes to travel through the pipeline. Latency is measured by the
DL Streamer `latency_tracer` from the moment the source element outputs a frame to the moment the frame is pushed
into the sink. The tracer reports the average, minimum, and maximum frame latency for every reporting period
(1 second by default) of every stream; ViPPET collects these samples for the whole test and aggregates them into a
single result. For details on how the samples are produced, see
[Latency metrics](./performance-testing.md#latency-metrics).

### Reading the Latency column

The **Latency** column shows the **maximum** latency — the worst case observed during the test — because it is the
value that matters most when a pipeline must keep up with a real-time source. The value is underlined with a dotted
line; hover over it to open a card with the full set of statistics:

![Benchmark latency hover card](../../_assets/benchmark_latency_hover_light.png)

| Row in the card | Value                                                                                                                                                   | Standard deviation                                                        |
|-----------------|---------------------------------------------------------------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------|
| **Latency Max** | The highest per-period maximum latency observed during the test (worst case). Shown in bold; it is the same value as in the column.                     | How much the per-period maximum latency changed between reporting periods |
| **Latency Avg** | Mean of the per-period average latencies. The first and last 10% of the samples (warm-up and shutdown) are left out, as for the other averaged metrics. | How much the per-period average latency changed between reporting periods |
| **Latency Min** | The lowest per-period minimum latency observed during the test (best case).                                                                             | How much the per-period minimum latency changed between reporting periods |

All values are in milliseconds. The standard deviation is a population standard deviation calculated from all samples
collected during the test. When a value is not available, the card shows `-` for the value or `N/A` for its standard
deviation.

In a test with multiple streams, the samples of all streams are combined: **Latency Max** is the highest value seen
on any stream, **Latency Min** the lowest value on any stream, and **Latency Avg** the mean across all streams.

### Interpreting latency results

- **Compare Max with Avg.** A maximum close to the average means the pipeline processes frames at a steady pace.
  A maximum much higher than the average points to occasional stalls, for example on frames with many detected
  objects, or when the device is shared by many streams.
- **Check the standard deviation.** A low standard deviation of **Latency Avg** means the latency was stable for the
  whole test. A high standard deviation of **Latency Max** means that latency spikes appeared only in some reporting
  periods.
- **Watch how latency changes with the stream count.** More streams share the same devices, so latency usually
  grows with the load. Use the **Latency** summary chart to find the highest stream count at which a variant still
  meets the latency your use case requires.
- **Compare variants at the same stream count.** A variant with a higher FPS does not always have a lower latency,
  for example when it uses batching. Check both values when you choose a variant for a latency-sensitive use case.

Latency is reported for information only: it is **not** used to calculate the performance, efficiency, or overall
scores.

### When the Latency column shows a dash

The **Latency** column shows `-` when no latency samples were collected for a test case. Common reasons:

- The test case was **skipped**, **failed** before the pipeline started, or was **cancelled** before the first
  reporting period ended.
- Latency collection for benchmark suites is turned off with `BENCHMARK_ENABLE_LATENCY_METRICS=false`.
- The latency tracer is turned off on DL Streamer Pipeline Server (`DLSPS2_GST_TRACERS` is empty), or the server
  does not export its metrics (`DLSPS2_OTEL` is not `true`).

See [Latency and VLM metrics](../../get-started/installation/build-from-source.md#latency-and-vlm-metrics) for the
configuration.

> **Note:** The latency tracer runs for every pipeline on the server and adds a small overhead. To measure FPS without
> it, turn the tracer off as described in
> [Known limitations of pipeline execution on DL Streamer Pipeline Server 2.0](../../troubleshooting.md#16-known-limitations-of-pipeline-execution-on-dl-streamer-pipeline-server-20).
> The **Latency** column then shows `-` for every test case.

## Benchmark scoring

When a benchmark run is completed, ViPPET calculates three scores for each workload and for the full suite:

- Performance score
- Efficiency score
- Overall score

### Performance score

The performance score shows raw throughput: how many frames per second the pipeline can process.

Formula: performance = total_fps

Higher is better. This answers the question: “How much work is the system doing?”

### Efficiency score

The efficiency score shows how effectively the system converts compute and power into throughput.

When power data is available, the score is calculated as:

efficiency = total_fps / power_watts

If power is not available, ViPPET falls back to utilization-based efficiency:

efficiency = total_fps / average_utilization_percent

where the average utilization is computed from the non-zero values of CPU, GPU, NPU, and media usage.

This rewards not only raw speed, but also efficient use of resources.

### Overall score

The overall score combines performance and efficiency into a single balanced value:

overall = sqrt(performance * efficiency)

This is a geometric mean, which prevents a workload with very high FPS but poor efficiency from dominating the result.
It keeps the score balanced between throughput and resource efficiency.

### Aggregation

The same logic is used at all levels:

- Each test case produces a performance, efficiency, and overall score.
- A workload score is calculated from all passed test cases in that workload.
- A suite score is calculated from all passed workloads in that suite.

This makes the final suite score represent the combined result of all completed workload tests, while still preserving
the component scores for analysis.

### How to interpret the results

Use the score components together, not in isolation:

- A high performance score means the pipeline handles a large number of frames per second.
- A high efficiency score means it delivers that throughput without wasting compute or power.
- A high overall score means the pipeline is both fast and efficient.

When comparing different variants or hardware configurations, start with the overall score, then inspect the
performance and efficiency values to understand whether a result is driven by higher throughput, better resource
usage, or both.

## Exporting

Benchmark results can be exported as CSV/PDF for reporting, documentation, or offline analysis. The export includes
the run metadata and the per-workload, per-test-case results so you can inspect the full benchmark matrix outside the
UI. Read more in the [benchmark export guide](./benchmark-export.md).
