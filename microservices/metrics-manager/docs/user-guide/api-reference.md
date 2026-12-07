# API Reference

<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

**Version: 2026.3.0**

This document describes all REST API endpoints, request/response formats, and examples.

Custom metrics submitted through FastAPI are stored in memory and forwarded
asynchronously to Telegraf. Acceptance is not a durable-delivery acknowledgement.
Shutdown cancels pending debounce and HTTP push tasks before closing their
shared session; it does not flush outstanding metrics. The store rejects new
ingestion after shutdown begins.

Latest-value export retains one point per metric name and tag set. Distinct
pipelines or devices with the same metric name remain separate labeled series;
the newest timestamp wins only within the same series.

---

## Health Checks

### Basic Health Check

```bash
curl http://localhost:9090/health
```

```json
{
  "status": "healthy",
  "version": "2026.3.0",
  "uptime_seconds": 3600.5,
  "checks": { "store": true }
}
```

### Detailed Health Check

```bash
curl http://localhost:9090/api/health
```

```json
{
  "status": "healthy",
  "version": "2026.3.0",
  "uptime_seconds": 3600.5,
  "checks": { "store": true },
  "metrics_store": {
    "total_metrics": 42,
    "metric_names": ["fps", "cpu"],
    "retention_seconds": 300,
    "max_metrics": 100000,
    "telegraf_endpoint": "http://localhost:8186/write"
  },
  "sse_subscribers": 2
}
```

### Service Statistics

```bash
curl http://localhost:9090/api/v1/stats
```

```json
{
  "requests_total": 1523,
  "errors_total": 5,
  "metrics_received_total": 45000,
  "sse_events_sent": 3120,
  "uptime_seconds": 3600.5
}
```

---

## Platform and Device Capabilities

### Get Capabilities (Minimal Profile)

```bash
curl -s "http://localhost:9090/api/v1/capabilities?profile=minimal" | jq
```

Use `minimal` for a compact platform and device summary suitable for quick validation.

### Get Capabilities (Expanded Profile)

```bash
curl -s "http://localhost:9090/api/v1/capabilities?profile=expanded" | jq
```

Use `expanded` for full technical inventory.

### Endpoint and Query Parameter

- Endpoint: `GET /api/v1/capabilities`
- Query parameter: `profile`
  - `minimal` (default)
  - `expanded`

### CPU Core Types

Logical CPU membership is reported under the CPU device's `details.cores` in
the minimal profile and `specs.topology` in the expanded profile:

```json
{
  "p_cores": 6,
  "e_cores": 8,
  "lp_e_cores": 2,
  "p_core_cpus": [0, 1, 2, 3, 4, 5],
  "e_core_cpus": [6, 7, 8, 9, 10, 11, 12, 13],
  "lp_e_core_cpus": [14, 15]
}
```

The lists contain sorted logical CPU IDs, not physical core IDs. The type
counts are the lengths of these lists, including SMT threads where present.
P, E, and low-power E (LP-E) lists come from `/sys/devices/cpu_core/cpus`,
`/sys/devices/cpu_atom/cpus`, and `/sys/devices/cpu_lowpower/cpus`, respectively.
CPUs identified as LP-E are excluded from the E list, even if an Atom PMU
also includes them.

If a PMU list is unavailable or malformed, per-CPU `topology/core_type` values
provide a best-effort P/E fallback (`2` for P, `1` for E). LP-E is not inferred
from frequency or cache properties. An unavailable type is reported as `null`
for both its list and count; an available but empty PMU list is `[]` with count
`0`. The expanded profile's `core_type_metadata` retains the raw `core_type`
counts and identifies the discovery source(s).

### Example Response Shape

```json
{
  "generated_at": 1782833792,
  "profile": "minimal",
  "categories": {},
  "platform": {
    "hostname": "example-host",
    "system_memory": {
      "installed_gib": 30.91,
      "type": "DDR5"
    },
    "system_storage": {
      "total_capacity_gib": 931.51,
      "available_gib": 225.14
    },
    "device_summary": {
      "cpu": 1,
      "igpu": 1,
      "dgpu": 1,
      "npu": 0
    }
  },
  "devices": []
}
```

### Notes

- Hardware-enriched values are best-effort and depend on host visibility of `/sys`, `/proc`, and `/dev/dri` (when GPU devices are present).
- PCI branding/model naming uses `lspci` (`pciutils`) when available.

---

## Push Metrics

Four input formats are supported. All return `{"accepted": N, "message": "..."}`.

### A. Simple JSON - `POST /api/v1/metrics/simple`

The simplest format for single metrics.

```bash
# Single metric
curl -X POST http://localhost:9090/api/v1/metrics/simple \
  -H "Content-Type: application/json" \
  -d '{"name": "my_metric", "value": 42.5}'

# With tags
curl -X POST http://localhost:9090/api/v1/metrics/simple \
  -H "Content-Type: application/json" \
  -d '{
    "name": "fps",
    "value": 29.97,
    "tags": {"source": "camera1", "pipeline": "detection"}
  }'

# With explicit timestamp (optional)
curl -X POST http://localhost:9090/api/v1/metrics/simple \
  -H "Content-Type: application/json" \
  -d '{
    "name": "fps",
    "value": 29.97,
    "timestamp": 1776947971
  }'
```

**Fields:**

| Field       | Type         | Required | Description                                                                                                                           |
| ----------- | ------------ | -------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| `name`      | string       | yes      | Metric name (1–256 chars)                                                                                                             |
| `value`     | int \| float | yes      | Numeric value                                                                                                                         |
| `tags`      | object       | no       | Key-value labels (e.g. `{"source": "camera1"}`)                                                                                       |
| `timestamp` | int \| float | no       | Unix timestamp — seconds (`< 1e12`), milliseconds (`< 1e15`), or nanoseconds. Auto-detected. Defaults to current UTC time if omitted. |

---

### B. JSON Batch - `POST /api/v1/metrics`

Multiple metrics at once, with multiple fields per metric.

```bash
curl -X POST http://localhost:9090/api/v1/metrics \
  -H "Content-Type: application/json" \
  -d '{
    "metrics": [
      {
        "name": "cpu",
        "fields": {"usage_user": 45.2, "usage_system": 12.1},
        "tags": {"host": "server1"},
        "timestamp": 1704067200000000000
      },
      {
        "name": "inference",
        "fields": {"latency_ms": 23.5, "throughput": 42},
        "tags": {"model": "yolov8"},
        "metric_type": "gauge"
      }
    ]
  }'
```

**Response:**

```json
{ "accepted": 2, "message": "Accepted 2 metrics" }
```

---

### C. InfluxDB Line Protocol - `POST /api/v1/metrics/influx`

Standard InfluxDB text format, one metric per line.

```bash
curl -X POST http://localhost:9090/api/v1/metrics/influx \
  -H "Content-Type: text/plain" \
  -d 'cpu_usage,host=server1,cpu=cpu0 usage=45.2 1704067200000000000
memory,host=server1 used_percent=67.5 1704067200000000000
fps,pipeline=detection value=29.97'
```

**Format:**

```
measurement[,tag1=val1,tag2=val2] field1=val1[,field2=val2] [timestamp]
```

**Alternative endpoint (InfluxDB-compatible):**

```bash
curl -X POST http://localhost:9090/write \
  -H "Content-Type: text/plain" \
  -d 'cpu,host=server1 usage=45.2'
```

Returns `204 No Content`.

**Direct to Telegraf HTTP listener (bypasses FastAPI):**

```bash
curl -X POST http://localhost:8186/write \
  -H "Content-Type: text/plain" \
  -d 'cpu,host=server1 usage=45.2'
```

---

### D. OpenTelemetry (OTLP) - `POST /api/v1/metrics/otlp`

OpenTelemetry metrics format (protocol buffer or JSON).

```bash
curl -X POST http://localhost:9090/api/v1/metrics/otlp \
  -H "Content-Type: application/json" \
  -d '{
    "resourceMetrics": [{
      "resource": {
        "attributes": [
          {"key": "service.name", "value": {"stringValue": "my-service"}}
        ]
      },
      "scopeMetrics": [{
        "metrics": [{
          "name": "custom_metric",
          "gauge": {
            "dataPoints": [{
              "asDouble": 42.5,
              "attributes": [
                {"key": "host", "value": {"stringValue": "server1"}}
              ]
            }]
          }
        }]
      }]
    }]
  }'
```

How data points are stored:

| OTLP type | Stored fields | `temporality` tag |
| --------- | ------------- | ----------------- |
| `gauge` | `value` (from `asDouble`, or `asInt` stored as an integer) | none |
| `sum` | `value` (from `asDouble`, or `asInt` stored as an integer) | `delta` or `cumulative` |
| `histogram` | `count`; `sum`, `min` and `max` when the point carries them and they are finite; `avg` (= `sum / count`) when it has a `sum` and `count` is above 0. Bucket counts are not stored. | `delta` or `cumulative` |

Resource and data point attributes become tags. `stringValue`, `intValue`, `doubleValue`
and `boolValue` attributes are stored as text; `arrayValue`, `kvlistValue` and
`bytesValue` attributes are stored as an empty string.

The `temporality` tag comes from the metric's `aggregationTemporality`, given either as
the enum number (`1`, `2`) or its name (`AGGREGATION_TEMPORALITY_DELTA`). Delta points
can be summed over time; cumulative points are running totals. The tag is left out
when the temporality is unspecified.

A data point with a malformed number, such as an `asInt` or histogram `count` that is
not an integer, is skipped and logged as a warning; the other points in the request
are still stored.

---

## Query Metrics

### Get All Custom Metrics (JSON)

```bash
curl http://localhost:9090/api/v1/metrics
```

```json
{
  "metrics": {
    "fps": {
      "name": "fps",
      "fields": { "value": 29.97 },
      "tags": { "source": "camera1" },
      "timestamp": 1704067200
    },
    "cpu": {
      "name": "cpu",
      "fields": { "usage": 45.2 },
      "tags": { "host": "server1" },
      "timestamp": 1704067200
    }
  }
}
```

### Filter by Metric Name

```bash
curl "http://localhost:9090/api/v1/metrics?name=fps"
```

### Get Latest Value for Each Metric

```bash
curl http://localhost:9090/api/v1/metrics/latest
```

### Get Metric Names List

```bash
curl http://localhost:9090/api/v1/metrics/names
```

```json
{ "names": ["fps", "cpu", "mem"], "count": 3 }
```

### Prometheus Format (Custom Metrics Only)

```bash
curl http://localhost:9090/metrics
```

```
fps{source="camera1"} 29.97
cpu_usage{host="server1"} 45.2
```

### Telegraf Prometheus Endpoint (System + Custom Metrics)

```bash
curl http://localhost:9273/metrics
```

Returns all system metrics (CPU, memory, temperature, GPU, NPU) plus persisted custom metrics in Prometheus text format.

---

## Delete Metrics

### Clear All Metrics

```bash
curl -X DELETE http://localhost:9090/api/v1/metrics
```

```json
{ "cleared": 5, "message": "Cleared 5 metrics" }
```

### Clear a Specific Metric by Name

```bash
curl -X DELETE "http://localhost:9090/api/v1/metrics?name=my_metric"
```

---

## SSE Streaming

### Connect as Client (Python)

```python
import httpx

with httpx.stream("GET", "http://localhost:9090/metrics/stream",
                  headers={"Accept": "text/event-stream"}) as r:
    for line in r.iter_lines():
        if line.startswith("data:"):
            import json
            event = json.loads(line[5:])
            print(event)
```

### Connect as Client (JavaScript)

```javascript
const es = new EventSource("http://localhost:9090/metrics/stream");
es.onmessage = (event) => {
  const { metrics } = JSON.parse(event.data);
  console.log(metrics);
};
```

### Event Format

```json
{
  "timestamp": 1777461975860,
  "metrics": [
    {
      "name": "cpu_usage_user",
      "labels": { "cpu": "cpu-total", "host": "myhost" },
      "value": 0.14,
      "timestamp": 1777463430000
    },
    {
      "name": "memory_used_percent",
      "labels": { "host": "myhost" },
      "value": 67.5,
      "timestamp": 1777463430000
    }
  ]
}
```

Each event contains all metrics available at that moment (system + custom). The stream polls Telegraf every `PROMETHEUS_POLLER_INTERVAL_MS` milliseconds (default 500 ms).

### Browser / Live UI

Opening `http://localhost:9090/metrics/stream` in a browser serves an HTML page with an in-place updated table. Direct SSE access:

```bash
curl -N -H "Accept: text/event-stream" http://localhost:9090/metrics/stream
```

---

## Metric Types

Supported `metric_type` values in JSON Batch format (default: `gauge`):

| Type        | Description         | Example                         |
| ----------- | ------------------- | ------------------------------- |
| `gauge`     | Instantaneous value | temperature, FPS, CPU usage     |
| `counter`   | Monotonic counter   | request count, processed frames |
| `histogram` | Value distribution  | request latency                 |
| `summary`   | Statistical summary | response time percentiles       |

---

## System Metrics (Telegraf)

Collected every 1 second, available at `:9273/metrics` (Prometheus format).

### CPU (`cpu`)

| Field          | Description                     |
| -------------- | ------------------------------- |
| `usage_user`   | % CPU usage by user processes   |
| `usage_system` | % CPU usage by system processes |
| `usage_idle`   | % CPU in idle state             |

### RAM (`mem`)

| Field               | Description          |
| ------------------- | -------------------- |
| `used_percent`      | % memory used        |
| `available_percent` | % memory available   |
| `total`             | Total memory (bytes) |
| `used`              | Used memory (bytes)  |

### CPU Frequency (`cpu_freq`)

Collected by the `scripts/read_cpu_freq.sh` script in InfluxDB Line Protocol format.

### Temperature (`temp`)

Filtered to `coretemp_package_id_*` (CPU package temperature). Tag: `sensor`.

### Intel Arc GPU (via `qmassa`)

| Field                    | Description                  |
| ------------------------ | ---------------------------- |
| `engine_usage_compute`   | % compute engine usage       |
| `engine_usage_render`    | % render engine usage        |
| `engine_usage_copy`      | % copy engine usage          |
| `engine_usage_video`     | % video engine usage         |
| `engine_usage_video_enh` | % video-enhance engine usage |
| `frequency`              | GPU frequency                |
| `power`                  | GPU power consumption        |

### Intel NPU (`npu`) via `mm-plugin-npu`

| Prometheus Name | Field | Description |
|-----------------|-------|-------------|
| `npu_power_w` | `power_w` | NPU power in watts, derived from energy over the actual elapsed interval |
| `npu_frequency_hz` | `frequency_hz` | NPU DPU clock in Hz; divide by 1e6 to display MHz |
| `npu_temperature_c` | `temperature_c` | NPU SoC temperature in degrees Celsius |
| `npu_bandwidth_bytes_per_second` | `bandwidth_bytes_per_second` | Transfer rate in bytes/second; divide by 1e6 for decimal MB/s |
| `npu_tile_config` | `tile_config` | Active tile configuration |
| `npu_utilization` | `utilization` | Busy time as a percentage, 0–100; omitted when unavailable |
| `npu_memory_bytes` | `memory_bytes` | Driver-reported memory usage in bytes; divide by 1048576 for MiB |
| `npu_frequency_max_hz` | `frequency_max_hz` | Driver-reported frequency ceiling, when available |
| `npu_power_state` | `power_state` | D0=0, D1=1, D2=2, D3hot=3, D3cold=4; unknown=-1 |

Utilization and memory are omitted when their sysfs attributes are absent or
unreadable. Memory support is detected by attribute availability, not generation.
A measured zero is valid and must not be replaced with a missing value.

Incomplete PMT snapshots are rejected with a diagnostic and do not replace the
counter/time baseline. The next complete snapshot uses the actual elapsed time.
If the initial PMT read fails, the plugin retries at its configured sampling
interval without emitting a sample until a valid baseline is available.
If energy or busy time decreases, power, bandwidth and utilization are omitted
for that interval while the baseline is rebuilt. Instantaneous fields remain
available. A bandwidth decrease without another discontinuity signal is treated
as a single 32-bit wrap; a reset cannot always be distinguished from a wrap, and
multiple wraps between samples cannot be recovered.

MTL bandwidth uses 1000 bytes per counter tick. LNL/PTL use 1024 bytes per tick,
as specified by the Intel PMT schemas. PTL reads only `0xc18`: `0xc20` is a D0
entry counter, not additional bandwidth.

Omitting a field does not immediately remove its cached value from Telegraf.
The output TTL defaults to 60 seconds and is
[configurable](./get-started/environment-variables.md#telegraf-output-expiration).
Check sample timestamps when interpreting cached values; neither polling again
nor dropping just the first benchmark sample guarantees fresh measurements.

**Requirements:**

- Intel NPU present and the `intel_vpu` driver loaded (`ls /sys/bus/pci/drivers/intel_vpu/`)
- `/sys/class/intel_pmt/` accessible inside the container (provided by `privileged: true` + `/sys:/sys:ro`)
- Supported generations: Meteor Lake (MTL), Arrow Lake (ARL/ARL-H/ARL-S), Lunar Lake (LNL), Panther Lake (PTL).

---

## Endpoint Summary

### Input (POST)

| Format                 | Endpoint                      |
| ---------------------- | ----------------------------- |
| JSON Batch             | `POST /api/v1/metrics`        |
| Simple                 | `POST /api/v1/metrics/simple` |
| InfluxDB Line Protocol | `POST /api/v1/metrics/influx` |
| InfluxDB-compatible    | `POST /write`                 |
| OpenTelemetry (OTLP)   | `POST /api/v1/metrics/otlp`   |

### Output (GET)

| Format               | Endpoint                     |
| -------------------- | ---------------------------- |
| JSON metrics list    | `GET /api/v1/metrics`        |
| JSON latest per name | `GET /api/v1/metrics/latest` |
| Metric names list    | `GET /api/v1/metrics/names`  |
| Prometheus text      | `GET /metrics`               |
| Basic health         | `GET /health`                |
| Detailed health      | `GET /api/health`            |
| Service statistics   | `GET /api/v1/stats`          |

### Delete

| Action        | Endpoint                        |
| ------------- | ------------------------------- |
| Clear all     | `DELETE /api/v1/metrics`        |
| Clear by name | `DELETE /api/v1/metrics?name=X` |

### SSE

| Endpoint              | Description                                                             |
| --------------------- | ----------------------------------------------------------------------- |
| `GET /metrics/stream` | SSE stream (system + custom metrics, auto-negotiates HTML for browsers) |

---

## Response Models

| Endpoint                     | Response Model                 |
| ---------------------------- | ------------------------------ |
| `GET /health`                | `HealthResponse`               |
| `GET /api/health`            | `DetailedHealthResponse`       |
| `POST /api/v1/metrics*`      | `MetricsAcceptedResponse`      |
| `GET /api/v1/metrics`        | `MetricsListResponse`          |
| `GET /api/v1/metrics/latest` | `MetricsLatestResponse`        |
| `GET /api/v1/metrics/names`  | `MetricNamesResponse`          |
| `DELETE /api/v1/metrics`     | `MetricsClearedResponse`       |
| `GET /metrics`               | `str` (Prometheus text format) |

---

## HTTP Status Codes

| Code                        | Scenario                                                                |
| --------------------------- | ----------------------------------------------------------------------- |
| `200 OK`                    | Request successful                                                      |
| `201 Created`               | Metric created (if applicable)                                          |
| `204 No Content`            | Request successful, no body (e.g., `/write` endpoint)                   |
| `400 Bad Request`           | Invalid request format or missing required fields                       |
| `422 Unprocessable Entity`  | Validation error (Pydantic) — invalid metric type, malformed JSON, etc. |
| `429 Too Many Requests`     | Rate limit exceeded                                                     |
| `500 Internal Server Error` | Server error (unexpected exception)                                     |
| `503 Service Unavailable`   | Telegraf endpoint unreachable (for some operations)                     |

---

## Rate Limiting

Rate limiting is applied per client IP (unless `TRUST_FORWARDED_HEADERS=true`).

- **Limit**: `RATE_LIMIT_REQUESTS_PER_MINUTE` (default 1000 requests/minute)
- **Burst**: `RATE_LIMIT_BURST` (default 100 tokens available upfront)
- **Exempt paths**: `/health`, `/api/v1/stats`, SSE endpoints

**Response when rate limited:**

```
HTTP/1.1 429 Too Many Requests
X-RateLimit-Remaining: 0
X-RateLimit-Reset: 1704067260
```

## Supporting Resources

- [How It Works (Architecture)](./how-it-works.md)
- [Environment Variables](./get-started/environment-variables.md)
- [Troubleshooting](./troubleshooting.md)

## License

Copyright (C) 2025-2026 Intel Corporation

SPDX-License-Identifier: Apache-2.0
