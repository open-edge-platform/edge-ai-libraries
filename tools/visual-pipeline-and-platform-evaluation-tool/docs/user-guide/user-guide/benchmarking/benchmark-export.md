# Benchmark Export

You can export benchmark data only if the run is in status different than *running*.
For completed benchmarks, the run history table shows the option to export data as CSV in the row action menu:

![Benchmark export from table](../../_assets/benchmark_export_table_light.png)

The same export option is also available on the benchmark run details page when the run is completed.

![Benchmark export from details](../../_assets/benchmark_export_details_light.png)

This button also offers export to PDF. It is based on the current browser view, so for a deterministic layout the CSV
version is recommended. PDF output also follows the current light/dark mode.

## Latency in exported data

The CSV file contains the full set of latency statistics for every test case, in milliseconds, in the following
columns of the test-case rows (after `power`, before `status`):

| Column                  | Description                                                                          |
|-------------------------|--------------------------------------------------------------------------------------|
| `latency_avg_ms`        | Mean of the per-period average latencies (the value shown as **Latency Avg**)        |
| `latency_avg_stddev_ms` | Standard deviation of the per-period average latencies                               |
| `latency_max_ms`        | Highest latency observed during the test (the value shown in the **Latency** column) |
| `latency_max_stddev_ms` | Standard deviation of the per-period maximum latencies                               |
| `latency_min_ms`        | Lowest latency observed during the test (the value shown as **Latency Min**)         |
| `latency_min_stddev_ms` | Standard deviation of the per-period minimum latencies                               |

The cells are empty when no latency data was collected for the test case. For the meaning of the values, see
[Latency in benchmark results](./benchmark-suites.md#latency-in-benchmark-results).

The PDF export captures the page as displayed, so it contains only the **Latency** column (maximum latency) and the
**Latency** summary chart of the expanded workloads. The average and minimum values and the standard deviations from
the hover card are not included; use the CSV export to get them.

## Exported file name

Exported files use the same naming pattern for both CSV and PDF:
`<suite name>-results-<date YYYY-mm-dd-HH-MM-SS>-<run id>.<ext>`.
