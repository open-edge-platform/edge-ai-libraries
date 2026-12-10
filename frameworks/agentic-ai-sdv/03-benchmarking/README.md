> **DEMO ONLY — NOT FOR PRODUCTION USE.** These materials are for
> demonstration/evaluation only; use synthetic data in isolated test environments,
> and do not connect to live business/payment systems or use real sensitive data.

# vLLM Benchmark Harness

A self-contained benchmark for an OpenAI-compatible **vLLM** inference server.
It measures availability, latency (TTFT / output tok-per-sec / end-to-end),
throughput under concurrency, CPU/RAM utilisation, and CPU-package power (via
Intel RAPL), then emits both a machine-readable `results.json` and a
human-readable `report.md`.

The harness has **no external service dependencies** beyond the vLLM server
under test and a single Python package (`aiohttp`). It works on CPU-only hosts
and auto-detects the absence of a GPU (GPU metrics are reported as `N/A`).

> Run load tests only against systems you own or are authorized to test; generated
> load can affect service availability and performance. Benchmark results do not
> establish production suitability, reliability, security, or service-level guarantees.

---

## What it measures

| # | Metric group | Notes |
|---|---|---|
| 1 | Model availability status | Pass / Unsupported / OOM / Load Failure / Runtime Failure |
| 2 | Model load time | Best-effort (reads `/v1/models`; server is not restarted) |
| 3 | TTFT | Median + P95, from streaming responses (time to first token, reasoning or content) |
| 4 | Output token rate | avg / median / P95 tokens per second |
| 5 | End-to-end latency | Median + P95 |
| 6 | Throughput scaling | Concurrency 1→128: req/s, tok/s, success/fail, error rate, avg/P95 latency |
| — | Resource utilisation | CPU % and RAM (avg + peak), idle baseline vs. under load |
| — | Power | Idle / avg / peak CPU-package watts (Intel RAPL); GPU power `N/A` without an NVIDIA GPU |
| — | Accuracy | IFEval / BFCL v3 / MEP hooks present but `not_run` by default (see below) |

Full requirement definitions live in [`requirements.md`](./requirements.md).

**Reasoning models:** for models that emit a thinking stream (`reasoning_content`,
e.g. Qwen3 served with `--jinja`), availability, TTFT and fallback token counting
include reasoning tokens so the model is not mislabeled `Runtime Failure`. TTFT is
time-to-first-token (reasoning or content); the client also records
`content_ttft_ms` (time to first answer token) separately. This is a no-op for
content-only engines (typical vLLM / OVMS). Set `BENCH_COUNT_REASONING=0` to
restore content-only accounting for byte-for-byte reruns of older results.

**Agent E2E (Tier 2):** wall-clock timing from user prompt to final response through the
**Hermes gateway** (the harness is an HTTP client only — Hermes runs the agentic loop).
Step-by-step runbook: [**Agent E2E benchmark (Tier 2)**](#agent-e2e-benchmark-tier-2) below.
Deep reference: [`docs/agent-e2e-benchmark.md`](./docs/agent-e2e-benchmark.md) and
`./run_agent_bench.sh` (or `./benchmark.sh agent` from the repo root).

---

## Project layout

```
.
├── bench/                 # the harness package
│   ├── config.py          # ← all settings & env-var overrides live here
│   ├── client.py          # async streaming OpenAI-compatible client + timing
│   ├── prompts.py         # static prompt fixtures (~128 / 512 / 2048 in-tokens)
│   ├── resources.py       # background CPU / RAM / RAPL-power sampler
│   ├── latency.py         # availability, load-time, TTFT, tok/s, e2e (§1–5)
│   ├── throughput.py      # concurrency sweep (§6)
│   ├── report.py          # renders report.md
│   └── run_all.py         # orchestrator → results.json + report.md
├── requirements.txt       # Python deps (aiohttp)
├── requirements.md        # the benchmark spec this harness implements
├── results.json           # ← generated: machine-readable results
└── report.md              # ← generated: human-readable report
```

---

## Quickstart (human)

### 1. Prerequisites
- The distro's default `python3` (3.10+; tested on 3.12). The venv is built with
  plain `python3`, so install the generic `python3-venv` metapackage rather than a
  version-specific `python3.X-venv` (the `01-host-installer` host setup does this).
- A running vLLM server exposing an OpenAI-compatible API (default
  `http://localhost:8000/v1`)
- `curl` (only needed to bootstrap pip if your Python lacks it)

### 2. Set up the environment

```bash
cd /path/to/benchmarking
python3 -m venv .venv
# If `.venv/bin/pip` is missing (some distros strip ensurepip), bootstrap it:
curl -s https://bootstrap.pypa.io/get-pip.py | .venv/bin/python
.venv/bin/python -m pip install -r requirements.txt
```

### 3. Point it at your server

Defaults target `http://localhost:8000/v1` with model `Qwen3.6-35B-A3B`.
Override via environment variables (see the full list below):

> ⚠️ **Per-system values.** `BENCH_MODEL` and `BENCH_BASE_URL`
> are **specific to the host this project was first set up on**. When you
> copy this project to another system, expect these to differ — the served model
> name and port vary per deployment. These inference benchmarks require a local
> endpoint without authentication; they do not send bearer tokens. Always
> read the real values from `curl <base_url>/models` on the target host and set
> them accordingly, rather than assuming the defaults below.

```bash
export BENCH_BASE_URL="http://localhost:8000/v1"
export BENCH_MODEL="Qwen3.6-35B-A3B"
```

### 4. (Optional) enable power measurement

CPU-package power comes from Intel RAPL, whose energy counters are root-readable
only. Grant read access **once** (survives until reboot):

```bash
sudo chmod -R +r /sys/class/powercap/intel-rapl:*/energy_uj
```

If you skip this, everything still runs; power fields are reported as `null`
with an explanatory note.

### 5. Run

```bash
.venv/bin/python -m bench.run_all
```

Outputs are written to `results.json` and `report.md` in the project root.
Progress is printed to stdout.

> **Runtime note:** on a CPU-only host with a large model, the full run
> (especially the long-input / 1024-token cells and concurrency 64–128) can take
> 20–40+ minutes. Use the tuning knobs below to shorten it.

---

## Sweeping multiple models

To benchmark several models in one shot, describe them once in a YAML file and
let the sweep runner drive the whole pipeline. For each model it runs a
configurable **pre-benchmark action** (by default `./deploy.sh up <deploy_name>`),
waits until the API serves the model, then runs `bench.run_all` with the right
env vars — writing artifacts to `runs/<id>/results.json` and `runs/<id>/report.md`.

```bash
cp multi_model_bench.yaml.example multi_model_bench.yaml
# edit paths + models for your host

./run_sweep.sh --config multi_model_bench.yaml
```

Each model entry sets `base_url` (whose port matches the served model) and
`bench_model` (the id vLLM exposes at `/v1/models`), plus any fields your action
needs (e.g. `deploy_name`).

The **pre-benchmark action is not hardcoded** — it is defined in YAML so you can
swap `deploy.sh` for any other deployment method later:

```yaml
pre_benchmark:
  cwd: /path/to/frameworks.ai.agentic-ai-sdv/02-local-inferencing
  command: ["./deploy.sh", "up", "{deploy_name}"]   # list of args, or a shell string
```

- `command` may be a **list of argv tokens** or a **shell string** (run via
  `/bin/sh -c`, so `&&`-chaining works). `{placeholders}` are filled from the
  model entry (`{deploy_name}`, `{bench_model}`, `{base_url}`, `{id}`, ...).
- Define `pre_benchmark` once at the top level as the default; **any model can
  override it** with its own `pre_benchmark:` block, or set `pre_benchmark: null`
  to skip the action and benchmark an already-running server.

The default `deploy_name` maps to a `model` line in the deploy component's
[`deploy.conf`](../02-local-inferencing/deploy.conf); `base_url`
port should match that model's `VLLM_PORT`. See
[`multi_model_bench.yaml.example`](./multi_model_bench.yaml.example) for the full schema.

Useful flags: `--only id1,id2` runs a subset, `--dry-run` prints the planned
commands without running the action or benchmark, and `--continue-on-error`
keeps going past a failed model instead of stopping. A summary table (status +
avg tok/s per model) prints at the end, and the process exits non-zero if any
model failed.

Combine all per-model results into one spreadsheet afterwards:

```bash
.venv/bin/python -m bench.compile_xlsx --results-dir runs --output benchmark_report.xlsx
```

---

## Host platform baseline (Intel Arc)

The harness above is **Tier 1**: it benchmarks the deployed model over the vLLM
OpenAI API. A separate **Tier 0** layer benchmarks the *hardware and driver
stack* using Intel's llm-scaler
[platform evaluation](https://github.com/intel/llm-scaler/tree/main/vllm/tools/platform/evaluation)
(P2P / memory bandwidth, int8 GEMM, oneCCL). It never talks to the vLLM server
and is meant to be run **once per host** — after a driver, firmware, kernel, or
oneAPI change, or on new hardware.

Tier 0 needs the offline benchmark **payload** on the host (`./tools`, `./scripts`,
`ze_peak`, reference CSVs), normally staged by host setup at
`/opt/intel/multi-arc-bmg-offline-installer`. On Ubuntu 26.04+ the bundle `.debs`
are not installed; use host `intel-omix` plus `/opt/intel/oneapi/setvars.sh` for
`matrix_mul_mkl` / `1ccl_benchmark` when available on `PATH`.

```bash
./benchmark.sh baseline
```

The wrapper probes P2P support first. It uses the original vendor evaluator
when P2P is available and the repository-maintained P2P-aware evaluator when
P2P is unavailable. The vendor tarball is left unchanged, and the fallback
skips P2P-dependent `ze_peer` and oneCCL tests. To always use the original
vendor evaluator:

```bash
BENCH_PLATFORM_USE_VENDOR=1 ./run_platform_baseline.sh
```

This runs the microbenchmark battery and writes to `runs/platform/<host_id>/`:
the staged `benchmark_detail_log.txt` / `benchmark_report.csv`, a normalized
`platform_results.json` (with `delta_pct` and pass/warn/fail vs the reference
SKU), and a short `platform_report.md`. `bench.compile_xlsx` picks these up
automatically and adds a **Platform Baseline** sheet.

By default the wrapper skips `setup_perf.sh`, which locks the GPU clock and sets
the CPU governor to `performance`. To opt in to those host-wide changes, set
`BENCH_PLATFORM_RUN_SETUP_PERF=1`; it needs sudo and prompts for confirmation.
Skipped runs are flagged `calibrated: false`, so reference deltas may be lower
than expected.

Do not run Tier 0 and Tier 1 at the same time on one host — Tier 0 saturates the
GPU and would distort serving numbers. Full details, schema, and the operator
runbook are in [`docs/intel-platform-evaluation.md`](./docs/intel-platform-evaluation.md).

---

## Agent E2E benchmark (Tier 2)

Tier 2 answers: **does the deployed Hermes stack complete a realistic agent job end-to-end?**
Each matrix cell is one streaming `POST /v1/chat/completions` to the Hermes API server
(default `http://127.0.0.1:3001/v1`). Hermes may perform many LLM turns and tool calls
before the stream ends; the harness only measures timing and writes reports.

The harness does **not** embed LangChain, the OpenAI Python SDK, or its own tool loop.
It does **not** start Hermes or vLLM — bring up inference and the gateway first.

### Prerequisites

- **Inference** serving the model Hermes uses (see repo [`02-local-inferencing`](../02-local-inferencing/) or `./install.sh inference status`).
- **Hermes gateway** with API server on port **3001** (`API_SERVER_*` in `~/.hermes/.env`).
- From the **monorepo root**, `./install.sh agent setup` is the usual way to wire both.

Quick health check:

```bash
curl -fsS http://127.0.0.1:3001/health
```

### One-time: benchmark Python env

From the repo root (recommended):

```bash
./benchmark.sh setup
```

Or inside this directory: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`.

### Recommended first use case: `smoke_ping`

No MCP tools — one short reply (~seconds when the stack is healthy). All scenarios
live in the single config [`agent_bench.yaml.example`](./agent_bench.yaml.example);
`--scenario smoke_ping` runs just this one.

**1. Validate config (gateway can be down):**

```bash
./benchmark.sh agent --config agent_bench.yaml.example --dry-run
./benchmark.sh agent --config agent_bench.yaml.example --list-scenarios
```

**2. Preflight (gateway must be up):**

```bash
export BENCH_AGENT_API_KEY="$(grep '^API_SERVER_KEY=' ~/.hermes/.env | cut -d= -f2-)"
./benchmark.sh agent --config agent_bench.yaml.example --preflight-only
```

`benchmark.sh agent` also derives `BENCH_AGENT_API_KEY` from `~/.hermes/.env` when unset.

**3. Live E2E run:**

```bash
./benchmark.sh agent --config agent_bench.yaml.example --scenario smoke_ping
```

Equivalent from this directory:

```bash
./run_agent_bench.sh --config agent_bench.yaml.example --scenario smoke_ping
```

**4. Outputs** (written here in `03-benchmarking/`):

| File / directory | Purpose |
|------------------|---------|
| `agent_results.json` | Per-run timing, `ok`, errors, `response_artifact` paths |
| `agent_report.md` | Human-readable summary + artifact table |
| `runs/agent/<timestamp>/` | `*.assistant.txt` and matching `*.prompt.txt` for manual review (default on) |

Override summary paths with `BENCH_AGENT_RESULTS_JSON` and `BENCH_AGENT_REPORT_MD`.  
Disable saving response text with `BENCH_AGENT_SAVE_RESPONSE=0`.  
Change artifact root with `BENCH_AGENT_RESPONSE_DIR` (default `runs/agent/`).

### Full scenario matrix

All scenarios live in one config, [`agent_bench.yaml.example`](./agent_bench.yaml.example)
(copy to `agent_bench.yaml` to customize, or pass `--config agent_bench.yaml.example`).
**Omit `--scenario` to run everything in one shot; pass `--scenario <id>` (repeatable)
to run one or a subset.** Each scenario self-seeds via its own `setup:` hook, and results
aggregate into a single `agent_report.md` / `agent_results.json`.

Core scenarios:

| Id | Agentic work | Extra Hermes setup |
|----|----------------|-------------------|
| `smoke_ping` | Single-word reply, no tools | None |
| `ocr_batch` | Tesseract on `fixtures/ocr/images/` | Shell + tools / MCP |
| `code_repair` | Fix + test on a fresh local git repo (auto-reset each run) | Shell / git / pytest |

Tier 2 file scenarios (original fixtures under [`fixtures/tier2/`](./fixtures/tier2/);
each runs in a fresh `runs/tier2/<id>/` workspace rebuilt before every run):

| Id | Agentic work | Extra Hermes setup |
|----|----------------|-------------------|
| `csv_report` | Filter/aggregate a synthetic 1,000-row city CSV → Markdown report; reference answers via `fixtures/tier2/gen_cities_csv.py --answers` | Shell / file tools |
| `rename_refactor` | Rename a function across four Python modules (imports, aliases, attribute calls, comments, strings); score with `grade_rename_refactor.py` | Shell / file tools |
| `meeting_ics` | Book a meeting as an iCalendar file; score with `grade_meeting_ics.py` | Shell / file tools |
| `pdf_summary` | Explain a PDF research paper to a six-year-old (200-400 words) | `pdftotext` (poppler-utils) |
| `commit_message` | Write a Conventional Commit message for a diff; score with the [review rubric](./docs/commit-message-rubric.md) | Shell / file tools |

Video scenario (in [`agent_bench_video.yaml.example`](./agent_bench_video.yaml.example)):

| Id | Agentic work | Extra Hermes setup |
|----|----------------|-------------------|
| `task_video_analysis` | Analyze `fixtures/video/lion_480p.mp4` through a video MCP tool | `./register-video-mcp-server.sh` |

`code_repair` is self-resetting: a `setup:` hook rebuilds a throwaway local git
repo (seeded bug on `main`) before every run, and the agent fixes it on a new
branch — no manual cleanup, no remote/PR. See
[`docs/agent-e2e-benchmark.md`](./docs/agent-e2e-benchmark.md#code_repair-auto-reset).

`pdf_summary` requires **`pdftotext`** (poppler-utils) on the Hermes
host for PDF text extraction (a host prerequisite, like `tesseract` for
`ocr_batch`). Its PDF asset is a third-party arXiv paper ("Attention Is All You
Need"), attributed in [`fixtures/tier2/NOTICE.md`](./fixtures/tier2/NOTICE.md).

```bash
./run_agent_bench.sh --config agent_bench.yaml.example --scenario csv_report
./run_agent_bench.sh --config agent_bench_video.yaml.example --scenario task_video_analysis
```

Equivalent from the repository root:

```bash
./benchmark.sh agent --config agent_bench_video.yaml.example --scenario task_video_analysis
```

For `task_video_analysis`, `run_agent_bench.sh` automatically runs
`./register-video-mcp-server.sh` before contacting Hermes. If that changes
`~/.hermes/config.yaml`, it restarts the Hermes gateway in a `tmux` session so
Hermes can load the MCP server.

You can also run the setup manually:

```bash
./register-video-mcp-server.sh
hermes gateway stop
hermes gateway run
```

Set `BENCH_VIDEO_MCP_AUTO_SETUP=0` to skip this automatic setup, or
`BENCH_VIDEO_MCP_RESTART_GATEWAY=0` to require a manual restart when config changes.

**Run everything in one shot:** [`agent_bench_all.yaml.example`](./agent_bench_all.yaml.example)
aggregates every scenario above, so omitting `--scenario` runs them all sequentially
(each self-seeding via its own `setup:` hook) into a single aggregated report. Pass
`--scenario <id>` to run just one out of the combined config — individual runs work
exactly as before.

```bash
# all scenarios
BENCH_AGENT_SOCK_READ_SEC=300 ./benchmark.sh agent --config agent_bench_all.yaml.example
# just one, from the same config
./benchmark.sh agent --config agent_bench_all.yaml.example --scenario code_repair
# run everything in one shot
BENCH_AGENT_SOCK_READ_SEC=300 ./benchmark.sh agent --config agent_bench.yaml.example
# run just one (repeatable for a subset)
./benchmark.sh agent --config agent_bench.yaml.example --scenario code_repair
```

The generated `agent_report.md` opens with a **Results by case** table showing each
scenario's **Status** (Pass/Failed — execution success within timeout, not task
correctness) and **Time taken** (median E2E latency). Detailed per-run tables follow.

Heavy runs can take many minutes. If the SSE stream goes silent during long tool work,
raise `BENCH_AGENT_SOCK_READ_SEC` (default `120`) before re-running.

### Troubleshooting (Tier 2)

| Symptom | Fix |
|---------|-----|
| `benchmark venv missing` | `./benchmark.sh setup` |
| Exit `2`, `gateway_unavailable` | Start Hermes gateway; check `:3001/health` |
| Auth / stream errors | Match `BENCH_AGENT_API_KEY` to `API_SERVER_KEY` in `~/.hermes/.env` |
| `ocr_batch`: validation errors | Ensure PNGs exist under `fixtures/ocr/images/` (see [`fixtures/ocr/README.md`](./fixtures/ocr/README.md)) |

Full flag and env-var tables: [`docs/agent-e2e-benchmark.md`](./docs/agent-e2e-benchmark.md).

---

## Configuration & tuning

All defaults live in [`bench/config.py`](./bench/config.py) and can be overridden
with environment variables — no code edits required:

Rows marked 🖥️ are **per-system** — verify/override them on each host (see the
callout above).

| Env var | Default | Effect |
|---|---|---|
| 🖥️ `BENCH_BASE_URL` | `http://localhost:8000/v1` | Server base URL |
| 🖥️ `BENCH_MODEL` | `Qwen3.6-35B-A3B` | Model name sent in requests |
| `BENCH_LATENCY_REPS` | `5` | Repetitions per latency-matrix cell |
| `BENCH_REQS_PER_LEVEL` | `20` | Requests fired per concurrency level |
| `BENCH_IDLE_SEC` | `30` | Idle power/CPU baseline window (seconds) |
| `BENCH_TIMEOUT` | `600` | Per-request timeout (seconds) |
| `BENCH_COUNT_REASONING` | `1` | Count reasoning-model output (`reasoning_content`) toward availability/TTFT; set `0` for content-only accounting |
| `BENCH_RESULTS_JSON` | `<repo>/results.json` | Path for the machine-readable results (set per-model by the sweep) |
| `BENCH_REPORT_MD` | `<repo>/report.md` | Path for the human-readable report (set per-model by the sweep) |

To change the **concurrency levels** or the **latency matrix** (input buckets /
output caps), edit `CONCURRENCY_LEVELS`, `INPUT_BUCKETS`, and `OUTPUT_CAPS` in
`bench/config.py`, or override them inline:

```bash
# Example: faster run — fewer reps, cap concurrency at 32
BENCH_LATENCY_REPS=3 .venv/bin/python -c "
import asyncio
from bench import config
config.CONCURRENCY_LEVELS=[1,2,4,8,16,32]
config.OUTPUT_CAPS=[128,512]
from bench import run_all
asyncio.run(run_all.main())
"
```

### Accuracy suites (IFEval / BFCL v3 / MEP)

These are declared in the spec but ship **disabled** (`accuracy.status = "not_run"`)
because they require large dataset downloads and are very slow on CPU-only hosts.
The JSON keeps the schema slots (`ifeval`, `bfcl_v3`, `mep_tasks`) so a later pass
can fill them in.

---

## Outputs

- **`results.json`** — machine-readable, stable schema. Top-level keys include
  `status`, `ttft_median_ms`, `output_tps_avg`, `e2e_latency_*`, `throughput[]`,
  `resources`, `power`, and `accuracy`.
- **`report.md`** — human-readable executive summary + detailed tables.

Both output files are regenerated on every run and are **not** tracked in git.
For reference — to see the expected structure, the report layout, and how the
results visualize before running your own benchmark — check the committed
samples in the repo root:

- [`sample_results.json`](./sample_results.json) — an example results payload
- [`sample_report.md`](./sample_report.md) — the matching rendered report

These are a real run from the original host; your numbers will differ, but the
shape and tables will match.

---

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `No module named pip` in the venv | Distro stripped `ensurepip`; bootstrap with the `get-pip.py` line above. |
| Power fields are `null` | RAPL not readable — run the `chmod` step in §4, or accept that power is unavailable. |
| `status` = `Load Failure` / connection refused | vLLM server not reachable at `BENCH_BASE_URL`; verify with `curl $BENCH_BASE_URL/models`. |
| `status` = `Unsupported` | Model name mismatch; check `curl $BENCH_BASE_URL/models` and set `BENCH_MODEL`. |
| `status` = `Runtime Failure` on a reasoning model, sweep tok/s = 0 | The model streams thinking into `reasoning_content` with empty `content`; short `max_tokens` never reaches the answer. The client counts `reasoning_content` by default (`BENCH_COUNT_REASONING=1`). Set `BENCH_COUNT_REASONING=0` only to reproduce content-only numbers. |
| GPU metrics show `N/A` | Expected on hosts without an NVIDIA GPU; the harness auto-detects this. |
| Run takes too long | Lower `BENCH_LATENCY_REPS`, trim `CONCURRENCY_LEVELS`/`OUTPUT_CAPS` (see tuning). |

---

<!-- ================================================================= -->
<!-- AGENT SETUP GUIDE                                                  -->
<!-- The section below is written for an AI coding agent to execute     -->
<!-- deterministically when setting this project up on a new host.      -->
<!-- ================================================================= -->

## Agent setup guide (for AI assistants)

**Role:** You are helping a user deploy and run this vLLM benchmark harness on a
new host. Follow these steps in order. Do not restart the user's vLLM server.
Confirm before any `sudo` action. Report actual command output — do not assume
success.

### Preconditions to verify first
Run these read-only checks and adapt to their results before proceeding:

```bash
python3 --version                                   # need >= 3.10
curl -s -m 5 "${BENCH_BASE_URL:-http://localhost:8000/v1}/models"   # server reachable + model id
ls /dev/nvidia* 2>/dev/null || echo "no-nvidia-gpu"  # GPU present?
ls /sys/class/powercap/intel-rapl:* 2>/dev/null      # RAPL present?
```

- From `/models`, capture the exact model `id` → this is `BENCH_MODEL`. **Do not
  assume the default** (`Qwen3.6-35B-A3B`) or the default base URL/port carry over
  — these are per-system and were set for the original host. Use what `/models`
  reports on *this* host.
- If no NVIDIA GPU: GPU metrics will be `N/A` (expected, no action).
- If no RAPL and no GPU: power will be unavailable; tell the user, don't block.

### Setup steps

1. **Create venv & install deps.**
   ```bash
   cd <project-dir>
   python3 -m venv .venv
   .venv/bin/python -m pip --version || curl -s https://bootstrap.pypa.io/get-pip.py | .venv/bin/python
   .venv/bin/python -m pip install -r requirements.txt
   ```
   `pip` may be absent in the fresh venv (no `ensurepip`); the `get-pip.py`
   fallback handles that. Verify with
   `.venv/bin/python -c "import aiohttp; print(aiohttp.__version__)"`.

2. **Configure the target.** Set `BENCH_BASE_URL` and `BENCH_MODEL` to match the
   `/models` output. Only set the API-key env var if the server rejects
   unauthenticated requests (test with the `curl` above).

3. **Enable power (ask first).** If RAPL exists but `energy_uj` is not readable,
   propose exactly this command and wait for user approval (it needs sudo and may
   prompt for a password at the OS level):
   ```bash
   sudo chmod -R +r /sys/class/powercap/intel-rapl:*/energy_uj
   ```
   If the user declines, continue — power will be `null`.

4. **Smoke test before the full run.** Validate the pipeline cheaply first:
   ```bash
   BENCH_LATENCY_REPS=1 BENCH_REQS_PER_LEVEL=3 BENCH_IDLE_SEC=3 \
   .venv/bin/python -c "
   import asyncio
   from bench import config
   config.OUTPUT_CAPS=[32]; config.CONCURRENCY_LEVELS=[1,2]
   from bench import run_all; asyncio.run(run_all.main())
   "
   ```
   Expect `Status: Pass` and non-null `output_tps_avg`. If status is not `Pass`,
   diagnose via the Troubleshooting table before continuing.

5. **Full run.** Warn the user that on CPU-only hosts this can take 20–40+ min.
   Offer to trim (`CONCURRENCY_LEVELS`, `OUTPUT_CAPS`, `BENCH_LATENCY_REPS`) if
   they want it faster. For long runs, launch in the background and poll:
   ```bash
   .venv/bin/python -m bench.run_all
   ```

6. **Verify deliverables.** Confirm `results.json` and `report.md` have fresh
   timestamps and that `results.json` parses. Summarise status, avg tok/s, peak
   throughput + the concurrency it occurred at, and power figures. Explicitly
   note which metrics are `N/A`/`not_run` (GPU, accuracy) so gaps are visible.

### Invariants (do not violate)
- Never restart or reconfigure the vLLM server.
- Never fabricate metrics; if a phase fails, report it with the error.
- `sudo` only for the RAPL chmod, and only after explicit user approval.
- Keep `results.json` schema-complete even when values are `null`/`not_run`.
