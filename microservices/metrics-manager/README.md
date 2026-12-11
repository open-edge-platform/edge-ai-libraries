<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Metrics Manager

This checkout targets **2026.3.0**, which is not yet released. Build locally
until the corresponding image is published; registry commands below show the
target release tag, not a guarantee that it is already available.

**Breaking native metric migration:** 2026.3.0 uses explicit base-unit fields
without legacy aliases. Upgrade collectors and custom queries together;
see the [conversion and configuration guide](./docs/user-guide/get-started/native-metric-migration.md).

A unified metrics collection, ingestion, and relay service that combines Telegraf-based system metrics with a flexible REST API for custom metrics. Supports multiple input formats including JSON, InfluxDB Line Protocol, and OpenTelemetry (OTLP).

- **Get Started:** [Get Started Guide](docs/user-guide/get-started.md) — install and run in 5 minutes
- **Full Documentation:** [Documentation](docs/user-guide/index.md)
- **Issues / feature requests:** [Edge AI Libraries Issues Page](https://github.com/open-edge-platform/edge-ai-libraries/issues) (use the `metrics-manager` label)
- **Container image (Docker Hub):** [`intel/metrics-manager`](https://hub.docker.com/r/intel/metrics-manager) - tagged `intel/metrics-manager:<VERSION>` (e.g. `intel/metrics-manager:2026.3.0`)
- **Helm chart (OCI):** `oci://registry-1.docker.io/intel/metrics-manager:<VERSION>-helm` (see [Helm Deployment Guide](./docs/user-guide/get-started/deploy-with-helm.md))

## Features

- **System Metrics Collection**: CPU, memory, temperature, GPU (Intel GPUs via qmassa), Intel NPU (via PMT sysfs)
- **Optional GPU exporter**: bundled `qmmd` Prometheus exporter (opt-in, see [Environment Variables](./docs/user-guide/get-started/environment-variables.md))
- **REST API**: Push custom metrics via JSON, InfluxDB Line Protocol, or OpenTelemetry format
- **SSE Streaming**: Real-time metrics streaming via Server-Sent Events (`GET /metrics/stream`)
- **Prometheus Compatible**: Metrics endpoint for Prometheus scraping
- **Terminal dashboard**: Responsive Overview, Trends, Details and Alerts with five-minute history, configurable thresholds and process limits. Build and run the standalone [TUI](./docs/user-guide/get-started/terminal-dashboard.md) against the same telemetry endpoint.
- **Native Debian package**: Install collectors, TUI and systemd services without Docker on the target host; see the [bare-metal guide](./docs/user-guide/get-started/bare-metal-package.md). REST API and SSE remain container-only.
- **Custom Telegraf Config**: Mount your own Telegraf configuration
- **Additional native Docker collectors**: Opt in to RAPL, per-CPU powerstat, Turbostat, temperature statistics, IRQ, network and storage with `ENABLE_*=true`; additions default off and mounted drop-ins are loaded at startup ([setup guide](./docs/user-guide/get-started/native-docker-collectors.md))
- **Rate Limiting**: IP-based request throttling with configurable limits
- **Correlation IDs**: Distributed tracing support with automatic ID propagation
- **Structured Logging**: JSON-formatted logs for log aggregators (ELK, Loki)
- **Memory Protection**: Automatic eviction when memory limits reached
- **Graceful Shutdown**: Clean handling of SIGTERM/SIGINT signals

## Data Flow

![Metrics Manager Runtime Dataflow](./docs/user-guide/_assets/metrics-mgr-runtime-topology-v2.drawio.svg "metrics manager runtime dataflow")

## Quick Start

### Prerequisites

```bash
cd siv-telemetry/metrics-manager

# (Optional) If behind a proxy, edit .env and uncomment proxy settings
```

> **Note:** The Docker build automatically resolves Python dependencies.
> No local `uv lock` or Python installation is required.

### Pulling the published image (no build required)

Released images are published to Docker Hub as `intel/metrics-manager`:

```bash
docker pull intel/metrics-manager:2026.3.0
```

Pick the run invocation that matches your hardware:

**Minimal — CPU + memory + temperature only:**

```bash
docker run --rm \
  -p 9090:9090 -p 9273:9273 \
  -v /sys:/sys:ro -v /run:/run:ro \
  --pid host \
  intel/metrics-manager:2026.3.0
```

**With Intel® GPU telemetry** (adds `--device /dev/dri` so qmassa can
enumerate render nodes):

```bash
docker run --rm \
  --device /dev/dri \
  -p 9090:9090 -p 9273:9273 \
  -v /sys:/sys:ro -v /run:/run:ro \
  --pid host \
  intel/metrics-manager:2026.3.0
```

**With Intel® NPU telemetry** (NPU readings come from the `intel_pmt`
sysfs interface, which requires `--privileged`):

```bash
docker run --rm --privileged \
  -p 9090:9090 -p 9273:9273 \
  -v /sys:/sys:ro -v /run:/run:ro \
  --pid host \
  intel/metrics-manager:2026.3.0
```

> **Note:** On hosts that have **both** an Intel® GPU and NPU, add `--device
> /dev/dri` to the NPU command above to enable qmassa as well.

On hosts without an Intel® GPU or NPU the corresponding readers detect
the missing hardware, log a single warning, and idle silently — other
metrics (CPU, memory, temperature) continue normally.

Then verify:

```bash
curl http://localhost:9090/health
curl -s http://localhost:9273/metrics | head
```

### Using Docker Compose

The default service uses bridge networking. For host NIC counters, use the
optional `metrics-manager-host-nic` service under `host-nic-telemetry`.
Stop the bridge service first and name the target service explicitly:
activating the profile alone selects both. See
[deployment variants, port settings and exposure](./docs/user-guide/get-started/native-docker-collectors.md#compose-deployment-variants).

```bash
docker compose up --build

# Run with custom Telegraf configuration
TELEGRAF_CONFIG=./my-telegraf.conf docker compose up

# Run in background
docker compose up -d
```

### Using Docker

```bash
docker build -t metrics-manager .

docker run -d \
  --name metrics-manager \
  --privileged \
  -p 9090:9090 \
  -p 9273:9273 \
  -v /sys:/sys \
  -v /dev:/dev \
  metrics-manager
```

### On Kubernetes (Helm)

The chart targets native Metrics Manager 2026.3.0 and uses the `-helm` suffix
for its OCI package version. Until release publication, validate the local chart
with an explicitly selected RC image:

```bash
helm install metrics-manager ./helm/metrics-manager \
  --set image.tag=2026.3.0-rc2 \
  --namespace observability --create-namespace
```

The chart exposes Telegraf and the REST/SSE API as a `Service`, supports
`Deployment` or `DaemonSet` mode, and integrates with Prometheus Operator
via an opt-in `ServiceMonitor`. See the [Helm Deployment Guide](./docs/user-guide/get-started/deploy-with-helm.md) for the
complete reference.

## Building the Image

The image version is the **single source of truth** in [`VERSION`](VERSION) (currently
`2026.3.0`). Locally-built images are tagged `metrics-manager:<VERSION>` (no
registry prefix); the **official released image** on Docker Hub is
`intel/metrics-manager:<VERSION>`. Neither tag is `:latest` by default.

### With Make (recommended)

```bash
make version            # → 2026.3.0
make build              # → metrics-manager:2026.3.0    (local build)
make up                 # docker compose up -d
make logs               # tail container logs
make down               # stop & remove
make test               # build test image and run pytest
make clean              # remove built images, volumes, orphaned containers

# Helm chart (requires the `helm` CLI)
make helm-lint          # helm lint helm/metrics-manager
make helm-template      # render the chart with default values
make helm-package       # use the chart's own version from Chart.yaml
make generate-helm      # alias: helm-lint + helm-package
make helm-push          # push the packaged chart to oci://registry-1.docker.io/intel

# Override the tag for a one-off local build (e.g. a feature branch image)
make build TAG=dev      # → metrics-manager:dev

# Build with the published Docker Hub naming (matches what we release)
REGISTRY=intel/ make build              # → intel/metrics-manager:2026.3.0
```

`make clean` removes volumes, including stored custom metrics scripts. Use
`make down` for routine shutdown; back up volume contents before cleanup.

### With Docker Compose directly

The Python build and runtime stages share the digest-pinned `PYTHON_IMAGE`
from `versions.env`, using Debian 13 (trixie). The runtime build applies
available Debian package updates. To refresh the base, update its verified
digest and run `make sync-versions`; to rerun package updates without cached
layers, use `docker compose build --no-cache metrics-manager`.

Build proxies use Docker's predefined proxy arguments without persisting their
values. Empty runtime defaults are preserved; runtime proxies are supplied explicitly
through Compose.

```bash
# Uses the TAG from .env (defaults to 2026.3.0)
docker compose build metrics-manager

# Override on the command line
TAG=2026.3.0-rc2 docker compose build metrics-manager

# Build and run in one step
docker compose up --build -d
```

### Building both release-candidate variants

Keep the project version at `2026.3.0` while validating RC images. Build the
two variants with distinct tags so that one does not overwrite the other:

```bash
# Default: telemetry collectors and API, without OpenVINO or media VA drivers
make build REGISTRY=intel/ TAG=2026.3.0-rc2 INSTALL_OPENVINO=false

# Extended: the same collectors/API plus OpenVINO GPU/NPU runtimes and VAAPI tools
make build REGISTRY=intel/ TAG=2026.3.0-extended-rc2 INSTALL_OPENVINO=true
```

The extended image includes checksum-pinned Intel OpenCL/Level Zero GPU and NPU
userspace packages, including the graphics and NPU compilers. These are official
Ubuntu-targeted vendor binaries compatibility-tested inside Debian 13; this is
not a claim of upstream Debian certification. System dependencies still come
from Debian repositories. No host kernel drivers or NPU firmware are installed.
The default image and bare-metal package do not acquire these dependencies.
See [accelerator requirements](./docs/user-guide/get-started/system-requirements.md#openvino-inference-in-the-extended-image)
and the [explicit hardware smoke test](./docs/user-guide/get-started/testing.md#openvino-accelerator-smoke-test).

The tag alone does not select the variant: always pass `INSTALL_OPENVINO`
explicitly. Both commands build locally and do not push anything. The image's
OCI version label, native collector versions, API version and structured log
version use the build tag. The checked-in project/package version stays
`2026.3.0`; a runtime `SERVICE_VERSION` override changes the API/log identity
only, not the OCI label or native binaries.

To run a locally built RC with Compose, use its matching tag and
`--no-build` (choose one deployment variant as described above):

```bash
REGISTRY=intel/ TAG=2026.3.0-rc2 docker compose up --no-build -d metrics-manager
```

After validation and authorization to publish, push each explicit tag;
do not publish the stable `2026.3.0` or `latest` tags for this RC:

The [release validation scope](./docs/user-guide/get-started/testing.md#release-validation-scope)
distinguishes functional checks from real-hardware validation.

```bash
docker push intel/metrics-manager:2026.3.0-rc2
docker push intel/metrics-manager:2026.3.0-extended-rc2
```

### Releasing a new version

1. **Align the current release mirrors** — update `VERSION`, `pyproject.toml`,
   `.env.example`, `compose.yaml`, both `ARG VERSION` defaults in `Dockerfile`,
   `app/settings.py`, `app/logging_config.py` and current documentation examples.
   Preserve historical release entries and third-party versions. Check your
   local `.env` for an intentional `TAG` override; it is not rewritten for you.
   Do not use the legacy
   `make bump` target for this change: it references old documentation paths
   and does not update every current mirror. Helm packaging reads its version
   from `Chart.yaml`, independently of the application `VERSION`.
2. Review the change: `git diff`.
3. `make build` — the image will be tagged `metrics-manager:2026.3.0` and the
   OCI label `org.opencontainers.image.version` will be stamped automatically
   from the `VERSION` build arg.
4. Verify the running service reports the new version:

   ```bash
   curl -s http://localhost:9090/health | jq .version
   ```

5. Stage only the reviewed changes and commit them. Create a stable release
   tag separately, only after final-release validation and authorization.
   Do not create the stable `v2026.3.0` tag for an RC-only publication.

#### Why so many files?

`VERSION` is the single source of truth, but Python and Docker tooling
needs the value duplicated in a handful of places because each format is
read at a different time:

| File                              | Used by                                                            | When read                                                |
| --------------------------------- | ------------------------------------------------------------------ | -------------------------------------------------------- |
| `VERSION`                         | `Makefile`, `app/__init__.py` (dynamic)                            | Build time and runtime                                   |
| `pyproject.toml`                  | `pip install .`, `python -m build`                                 | Packaging                                                |
| `.env` / `.env.example`           | `docker compose` (without Make)                                    | Build time                                               |
| `compose.yaml`                    | `${TAG:-...}` and `VERSION:` build-arg fallbacks                   | Build time when no `TAG` env is set                      |
| `Dockerfile`                      | Native collector version, OCI label and `SERVICE_VERSION` defaults | Image build; `VERSION` build argument overrides them     |
| `app/settings.py`                 | Pydantic default for `/health` `version` field                     | Runtime fallback when `SERVICE_VERSION` env var is unset |
| `app/logging_config.py`           | Default `version` field in JSON log records                        | Runtime fallback                                         |
| Current README and user guides   | Installation examples and API responses                            | Documentation                                            |
| `helm/metrics-manager/Chart.yaml` | Helm chart `version` (`<X.Y.Z>-helm`) and `appVersion` (`<X.Y.Z>`) | Build time when packaging the chart                      |

`tests/test_versions.py` guards the current non-Helm release mirrors and
third-party pins. Run it with the repository's Python test environment.
`TAG` still overrides Compose image tags/build arguments, and `SERVICE_VERSION`
still overrides the reported service version at runtime. Setting one does not
automatically set the other. Validate and update Helm metadata separately.

### Verify

```bash
# Health check
curl http://localhost:9090/health

# Push a metric
curl -X POST http://localhost:9090/api/v1/metrics/simple \
  -H "Content-Type: application/json" \
  -d '{"name": "my_metric", "value": 42.5}'

# Read it back
curl http://localhost:9090/api/v1/metrics/latest
```

## Integration Examples

### Python Client

```python
import httpx

httpx.post("http://localhost:9090/api/v1/metrics/simple", json={
    "name": "inference_latency_ms",
    "value": 23.5,
    "tags": {"model": "yolov8", "device": "GPU"}
})
```

### SSE Client (real-time streaming)

```python
import httpx

with httpx.stream("GET", "http://localhost:9090/metrics/stream",
                  headers={"Accept": "text/event-stream"}) as r:
    for line in r.iter_lines():
        if line.startswith("data:"):
            print(line[5:])
```

Or open `http://localhost:9090/metrics/stream` in a browser for a live HTML dashboard.

### OpenTelemetry Collector

```yaml
exporters:
  otlphttp:
    endpoint: "http://metrics-manager:9090/api/v1/metrics/otlp"
service:
  pipelines:
    metrics:
      exporters: [otlphttp]
```

## Grafana dashboard

The [dashboard JSON](./dashboards/metrics-manager-dashboard.json) contains exactly
11 Time series panels matching the titles, units, order and axis bounds in
`charts` in [tui-charts.json](./native/packaging/etc/tui-charts.json). It does not
include the additional TUI Details metrics. Devices appear as separate series,
not repeated panels or summed values.

These instructions assume Metrics Manager, Prometheus and Grafana are already
configured and running, and Prometheus is collecting Metrics Manager telemetry.
Importing the dashboard does not require redeploying any services or running the
local deployment helpers below.

Grafana requires a Prometheus server between the dashboard and Metrics Manager.
Telegraf's `:9273/metrics` endpoint exports samples; it is **not** a Prometheus
query API and must not be used as Grafana's data source URL.

```mermaid
flowchart LR
   MM["Metrics Manager / Telegraf :9273/metrics"] -->|scrape| Prometheus
   Prometheus -->|query API| Grafana
```

### Import into an existing Grafana instance

1. In Grafana, select **Dashboards > New > Import > Upload JSON** and upload
  [metrics-manager-dashboard.json](./dashboards/metrics-manager-dashboard.json).
2. Choose a dashboard folder and select **Import**.
3. At the top of the dashboard, select your existing Prometheus **Data source**
  and the **Job** used to scrape Metrics Manager. The default job name is
  `metrics-manager`; custom scrape job names are supported.
4. Leave **Host** and **Instance** set to **All**, or select a specific machine
  and instance. Optional device selectors also default to **All**.
5. Select **Last 5 minutes** and refresh. Available metrics should appear;
  unsupported or disabled collectors display **No data**, not zero utilization.

The dashboard uses a data source variable, not a hardcoded server address or
data source UID. Reuse your existing Prometheus data source; do not create a
duplicate just to import the JSON. Its configured scrape interval should match
Prometheus (1s for the supplied examples). Reimporting uses the stable dashboard
UID `metrics-manager-overview`; review any overwrite prompt for an existing copy.

Without `METRICS_MANAGER_HOSTNAME`, container telemetry uses a hostname that
can change when the container is recreated. **Host = All** matches the new label
without aggregating separate hosts. An explicitly selected host in a dashboard
URL overrides this default: select **All** or remove `var-host` from the URL if
the previous hostname no longer produces data.

### Metric semantics

CPU utilization follows `mm-tui`: subtract idle time from 100, rather than
adding user and system time.

```promql
clamp(100 - cpu_usage_idle{job="metrics-manager",host="myhost",cpu="cpu-total"}, 0, 100)
```

RAPL power, DRAM bandwidth and NPU readings are already gauges in watts or
bytes per second where applicable; do not apply `rate()` to them. Network and
disk I/O counters require `rate()` to obtain per-second activity.

Both Telegraf configurations use `metric_version = 1`, `string_as_label = true`
and `export_timestamp = true`. Cached metrics expire after 60 seconds by
default, configurable through `TELEGRAF_EXPIRATION_INTERVAL`; a cached value
does not imply a fresh measurement. The dashboard bounds gauge lookups to 10s
and filters rates whose latest counter sample is at least 10s old. This assumes
the default 1s collection and scrape cadence; slower deployments need a reviewed
freshness window, not just a different UI refresh interval. Missing measurements
are not replaced with zeros and lines are not connected across gaps.

### File provisioning (optional)

Instead of UI import, add the dashboard provider and JSON to your existing
Grafana configuration. For a container deployment, the relevant mounts are:

```yaml
grafana:
  volumes:
    - ./dashboards/provisioning/dashboards:/etc/grafana/provisioning/dashboards:ro
    - ./dashboards/metrics-manager-dashboard.json:/var/lib/grafana/dashboards/metrics-manager/metrics-manager-dashboard.json:ro
  environment:
    GF_DASHBOARDS_MIN_REFRESH_INTERVAL: 1s
```

This is a configuration fragment, not a complete Compose service. Keep your
existing Prometheus data source configuration; the supplied local data source
example is not required. [The dashboard provider](./dashboards/provisioning/dashboards/metrics-manager.yaml)
places the dashboard in **Dashboards > Metrics Manager**. Restart Grafana to
load provisioning configuration. The provider reloads JSON changes every 30s;
UI edits require saving a copy because `allowUiUpdates` is false.

For Grafana installed from DEB/RPM, copy the same files to the paths shown above
and ensure they are readable by Grafana. Optional home-page configuration is
`GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH=/var/lib/grafana/dashboards/metrics-manager/metrics-manager-dashboard.json`.
The dashboard defaults to a five-minute range and 5s refresh. Selecting 1s or 2s
requires `GF_DASHBOARDS_MIN_REFRESH_INTERVAL=1s`; UI refresh does not change
collection or scrape frequency. Select your existing data source and scrape job
after opening the provisioned dashboard.

### Optional collectors and troubleshooting

Enable network and storage telemetry using `ENABLE_NETWORK` and `ENABLE_STORAGE`
in the container's `.env`. The `host-nic-telemetry` profile sees host interfaces;
the standard bridge deployment sees its own network namespace. Check storage
mounts, filesystem filters and device filters for host telemetry. For the DEB
package, use `metrics-options.conf` and `configure-metrics.sh` as described in
[the package guide](./docs/user-guide/get-started/bare-metal-package.md).
GPU requires qmassa and compatible hardware; NPU requires PMT and its driver.
CPU temperature uses Telegraf's existing `temp` input and a package sensor.
RAPL, powerstat and DRAM bandwidth collectors are not dashboard prerequisites.

- **Target DOWN:** check the target address, loopback binding, firewall and
  `/metrics` reachability from Prometheus's network namespace.
- **Empty panels:** check collector availability, host/instance/device selectors,
  the data source scrape interval and enough history for `rate()`.
- **Missing devices:** check Telegraf filters, container network namespaces and
  host mounts. Missing hardware should produce No data, not zero utilization.
- **Wrong data source:** select the intended Prometheus server and check the
  underlying series in Grafana Explore, not the Telegraf endpoint.
- **Timestamp errors:** repeated scrapes of the same Telegraf timestamp do not
  add new points. Distinguish identical repeats from conflicting values at the
  same timestamp in Prometheus logs.

`rate()` averages over `$__rate_interval` (at least four scrape intervals),
handles counter resets and extrapolates to the window boundaries. TUI uses two
successive measurements, so transient peaks and post-restart values may differ.
CPU temperatures are shown per package without summation. Network panels show
MiB/s only and do not use the TUI link-speed override.

Ensure browser and server clocks agree. A browser clock behind the collector
can make Last 5 minutes miss current samples; an absolute time range matching
Prometheus's timestamps can confirm this before correcting clock synchronization.

### Local deployment for manual testing only

The [monitoring Compose file](./compose.dashboards.yaml),
[deployment script](./deploy_with_dashboards.sh) and their supporting
[Prometheus configuration](./dashboards/prometheus-compose-validation.yml) and
[data source provisioning](./dashboards/provisioning/datasources/prometheus.yaml)
are retained as local manual-testing helpers. They are not required to import
the dashboard into an existing environment.

To recreate a local Metrics Manager deployment followed by Prometheus and Grafana:

```bash
bash deploy_with_dashboards.sh
```

If `GF_SECURITY_ADMIN_PASSWORD` is unset or empty, the script prompts for a
Grafana administrator password. Set it beforehand for non-interactive use.
The script stops both existing Compose deployments, preserving named volumes,
then starts Metrics Manager and monitoring with `up -d --wait`. It checks
container health and fresh CPU telemetry, reports failures with a nonzero exit
status and prints the monitoring addresses. There is no automatic rollback;
run only when interruption of these local services is acceptable.

Defaults enable hardware telemetry, temperature, network, storage, RAPL and
interrupts, with a stable host label based on the machine hostname. Explicitly
exported environment variables override those defaults. Optional GPU/NPU data
still depends on the hardware; a successful CPU check does not validate every
panel or collector.

The monitoring Compose file uses Prometheus 2.53.5 and Grafana 11.6.0 and targets
the bridge-mode Metrics Manager container, not the DEB or host-networking
deployment. Default browser endpoints are `http://127.0.0.1:3000` (Grafana) and
`http://127.0.0.1:9091` (Prometheus). Use `MONITORING_GRAFANA_PORT` and
`MONITORING_PROMETHEUS_PORT` to choose other ports, and SSH port forwarding for
remote access. Existing Grafana credentials remain unchanged when reusing its
data volume. Do not commit passwords or print resolved configuration containing
them. Stopping with `down` preserves data; `down -v` deletes it.

## Project Structure

```
metrics-manager/
├── app/                     # Python FastAPI application
│   ├── main.py              # Application entry with middleware
│   ├── settings.py          # Pydantic Settings configuration
│   ├── models.py            # Pydantic data models
│   ├── store.py             # Metrics storage with async persistence
│   ├── routes.py            # REST API routes
│   ├── sse.py               # SSE streaming endpoint (/metrics/stream)
│   ├── rate_limit.py        # Rate limiting middleware
│   ├── metrics.py           # Internal service metrics
│   ├── logging_config.py    # Structured logging setup
│   └── responses.py         # API response models
├── tests/                   # Pytest test suite
├── dashboards/              # Eleven-panel Grafana dashboard and scrape example
│   └── provisioning/        # Example Grafana data source and dashboard provider
├── native/                  # Go telemetry plugins
│   ├── cmd/                 # Collector command-line entry points
│   │   ├── mm-plugin-cpu/   # CPU frequency and per-core-class utilisation
│   │   ├── mm-plugin-gpu/   # Intel GPU, parsed from the qmassa named pipe
│   │   └── mm-plugin-npu/   # Intel NPU, read via PMT sysfs
│   └── internal/            # Shared parsing and line-protocol packages
├── helm/                    # Helm chart published as oci://.../metrics-manager:<VERSION>-helm
│   └── metrics-manager/
│       ├── Chart.yaml       # Chart metadata (version, appVersion)
│       ├── values.yaml      # Default values - all tunables
│       ├── .helmignore
│       └── templates/       # Deployment/DaemonSet, Service, ConfigMap,
│                            # PVC, ServiceAccount, ServiceMonitor, NOTES.txt
├── docs/                    # Detailed documentation
│   ├── API.md               # Full API reference
│   ├── ARCHITECTURE.md      # Architecture and data flow
│   ├── CONFIGURATION.md     # Environment variables and Telegraf config
│   ├── HELM.md              # Kubernetes deployment via the Helm chart
│   ├── INSTALLATION.md      # Step-by-step host setup
│   ├── TESTING.md           # Testing guide and smoke tests
│   └── TROUBLESHOOTING.md   # Common issues and solutions
├── telegraf.conf            # Default Telegraf config
├── compose.yaml             # Docker Compose config
├── Dockerfile               # Multi-stage Docker build
├── Makefile                 # Build / run / test targets (reads VERSION)
├── VERSION                  # Image version (single source of truth)
├── entrypoint.sh            # Container entrypoint
├── supervisord.conf         # Process management
└── pyproject.toml           # Python project config
```

## Documentation

| Document                                                                        | Description                                                         |
| ------------------------------------------------------------------------------- | ------------------------------------------------------------------- |
| [Get Started](./docs/user-guide/get-started.md)                                 | Step-by-step setup on a new machine, variants, integration examples |
| [System Requirements](./docs/user-guide/get-started/system-requirements.md)     | Supported platforms and hardware requirements                       |
| [Build from Source](./docs/user-guide/get-started/build-from-source.md)         | Building the metrics manager from source code                       |
| [Environment Variables](./docs/user-guide/get-started/environment-variables.md) | Configuration through environment variables and Telegraf config     |
| [Custom Metrics](./docs/user-guide/get-started/custom-metrics.md)               | Using the REST API for custom metrics                               |
| [Deploy with Helm](./docs/user-guide/get-started/deploy-with-helm.md)           | Kubernetes deployment via the published OCI Helm chart              |
| [Testing](./docs/user-guide/get-started/testing.md)                             | Unit tests, smoke tests, development setup                          |
| [How It Works](./docs/user-guide/how-it-works.md)                               | Architecture, data flow, and component relationships                |
| [API Reference](./docs/user-guide/api-reference.md)                             | All endpoints, formats, examples, response models                   |
| [Troubleshooting](./docs/user-guide/troubleshooting.md)                         | Common issues and solutions                                         |
| [Release Notes](./docs/user-guide/release-notes.md)                             | Version history and changelog                                       |

## Reporting issues

Please open issues and feature requests in the upstream repository:
<https://github.com/open-edge-platform/edge-ai-libraries/issues>
(label them `metrics-manager`).

## License

Copyright (C) 2025-2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
