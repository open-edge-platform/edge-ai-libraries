> **DEMO ONLY — NOT FOR PRODUCTION USE.** These materials are for
> demonstration/evaluation only; use synthetic data in isolated test environments,
> and do not connect to live business/payment systems or use real sensitive data.

# Intel platform baseline (Tier 0) vs the vLLM serving benchmark (Tier 1)

This document explains how the Intel llm-scaler
[platform evaluation](https://github.com/intel/llm-scaler/tree/main/vllm/tools/platform/evaluation)
fits into this repository, and how to run it.

## Two independent layers

The benchmark now has two layers that answer different questions:

| Tier | Question it answers | Command | Frequency |
|------|--------------------|---------|-----------|
| Tier 0 — platform baseline | Is the Arc GPU / Level Zero / oneAPI / oneCCL stack healthy and at expected bandwidth and compute? | `./run_platform_baseline.sh` | Once per host (after driver / firmware / kernel / oneAPI changes or new hardware) |
| Tier 1 — serving benchmark | Does the deployed model hit TTFT, tok/s, concurrency, and power targets over the vLLM OpenAI API? | `python -m bench.run_all` / `./run_sweep.sh` | Any time you benchmark a model |

Tier 0 is a **hardware microbenchmark**. It never calls `/v1/chat/completions`,
does not measure TTFT or tok/s, and does not need the vLLM server running. It is
unrelated to `vllm bench serve` (see [vllm-benchmark-comparison.md](./vllm-benchmark-comparison.md)).

## What Tier 0 measures

The upstream `platform_basic_evaluation.sh` runs a fixed battery and logs to
`results/<timestamp>/benchmark_detail_log.txt`; `gen_evaluation_report.py`
compares it to a baseline SKU CSV. Our wrapper stages that output and normalizes
it. Before running the evaluation, the wrapper probes GPU P2P support. It uses
the original evaluator from the package when P2P is available and the
repository-maintained `scripts/platform_basic_evaluation-detect-p2p.sh` when
P2P is unavailable. The vendor tarball is never modified. The P2P-aware
evaluator skips P2P and oneCCL when the GPUs do not support it. Categories:

- P2P bandwidth (device 0 to device 1), uni/bi-directional read/write at 128 MB / 256 MB (only when 2+ GPUs are present and the P2P probe succeeds).
- GPU memory bandwidth: host-to-device (H2D), device-to-host (D2H), device-to-device (D2D, float8 / float16).
- int8 GEMM: large-matrix average performance in TFLOPS via `matrix_mul_mkl`.
- oneCCL bus bandwidth: allreduce / allgather / alltoall at the 128 MB message size (2 MPI ranks, GPU USM, only when the P2P probe succeeds).

## Prerequisites

Tier 0 requires the Intel offline installation **payload** on the host (staged by
`01-host-installer/agent-install-omix.sh` when a matching GPU is present — on Ubuntu
26.04+ the bundle `.debs` are not installed, but `tools/` and `scripts/` are extracted).
It is not just the three scripts from GitHub. The package root must contain:

- `./tools` and `./scripts` directories,
- `tools/level-zero-tests/ze_peak` (and `ze_peer`),
- `matrix_mul_mkl` and `1ccl_benchmark` on `PATH` (provided by oneAPI / the package),
- `/opt/intel/oneapi/setvars.sh`,
- `xpu-smi` on `PATH`,
- optionally `results/reference_perf.csv` as the target SKU baseline (without it, `delta_pct` and pass/warn/fail are `N/A`).

If the evaluation script cannot be located under the package root, the wrapper
fails fast with a clear error — it never downloads anything (these hosts are
often air-gapped, and the scripts are useless without the package binaries).

## Running it

```bash
./benchmark.sh baseline
# Default package root: /opt/intel/multi-arc-bmg-offline-installer when present
# export BENCH_PLATFORM_PACKAGE_ROOT=/path/to/intel-offline-package
```

The wrapper runs the selected evaluator from the extracted package root, so the
package's tools, references, and report generator remain unchanged. To always
use the original vendor evaluator without probing, run:

```bash
BENCH_PLATFORM_USE_VENDOR=1 ./run_platform_baseline.sh
```

Artifacts are written to `runs/platform/<host_id>/`:

```
runs/platform/<host_id>/
  benchmark_detail_log.txt   # raw upstream log (staged copy)
  benchmark_report.csv       # upstream side-by-side CSV (staged copy)
  platform_results.json      # normalized, schema-stable, with delta_pct + status
  platform_report.md         # short human summary with highlights
```

`host_id` defaults to `<hostname>-<short hash of xpu-smi discovery>`; override with
`BENCH_HOST_ID`.

### Preconditioning (setup_perf.sh) is OFF by default

`setup_perf.sh` locks the GPU clock (~2400 MHz) and sets the CPU governor to
`performance`. **This is part of the baseline methodology** — Intel's
`reference_perf.csv` numbers are captured with the clock/governor locked, so
skipping it makes the measured-vs-baseline deltas misleading (measured values
can read low purely due to DVFS/clock scaling).

Because it needs sudo and mutates host-wide state until reboot, preconditioning
is opt-in. Enable it explicitly; the wrapper asks for confirmation before applying it:

```bash
BENCH_PLATFORM_RUN_SETUP_PERF=1 ./run_platform_baseline.sh
```

```
[WARN] setup_perf.sh locks the GPU clock (~2400 MHz) and sets the CPU governor to 'performance'.
[WARN] This needs sudo and changes host-wide power/thermal behavior until reboot.
Apply /path/to/setup_perf.sh now? [Y/n]
```

On a shared or production host, leave it disabled (the default), or explicitly skip it:

```bash
BENCH_PLATFORM_RUN_SETUP_PERF=0 ./run_platform_baseline.sh
```

When skipped (either via the env var or by declining the prompt), the run is
recorded with `"calibrated": false` in `platform_results.json` and
`platform_report.md` prints a warning that deltas may be understated.

### Configuration

| Env var | Default | Effect |
|---|---|---|
| `BENCH_PLATFORM_PACKAGE_ROOT` | `/opt/intel/multi-arc-bmg-offline-installer` if staged | Root of the Intel offline install package |
| `BENCH_PLATFORM_RUN_SETUP_PERF` | `0` | Set `1` to run `setup_perf.sh` (sudo, with confirm). Skipped runs are marked `calibrated: false` |
| `BENCH_PLATFORM_OUTPUT` | `runs/platform/<host_id>` | Output directory |
| `BENCH_HOST_ID` | `<hostname>-<hw hash>` | Stable id correlating the baseline with model runs |
| `BENCH_PLATFORM_EVAL_SCRIPT` | automatic P2P selection | Override evaluator path |
| `BENCH_PLATFORM_USE_VENDOR` | `0` | Set to `1` to always use the original evaluator from the package |
| `BENCH_PLATFORM_SETUP_SCRIPT` | auto-located | Override path to `setup_perf.sh` |
| `BENCH_PLATFORM_REFERENCE` | auto-detected `reference_perf_{b60,b70}.csv` or fallback | Baseline SKU CSV |
| `BENCH_PLATFORM_WARN_PCT` | `10` | Warn when measured is below baseline by more than this % |
| `BENCH_PLATFORM_FAIL_PCT` | `20` | Fail when measured is below baseline by more than this % |

## `platform_results.json` schema

```json
{
  "kind": "intel_platform_basic_evaluation",
  "generated_at": "2026-08-18 09:31:26",
  "host_id": "arc-host-1a2b3c4d",
  "hostname": "arc-host",
  "calibrated": true,
  "source_log": "/abs/path/benchmark_detail_log.txt",
  "reference_file": "/abs/path/reference_perf.csv",
  "reference_sha256": "…",
  "metrics": [
    {
      "category": "gemm",
      "subcategory": "int8",
      "size": "",
      "measured": 512.34,
      "reference": 600.0,
      "unit": "TF",
      "delta_pct": -14.6,
      "status": "warn"
    }
  ],
  "status": "complete | partial | failed",
  "notes": []
}
```

- `calibrated` records whether `setup_perf.sh` was applied. `false` means the clock/governor were not locked; treat deltas as a lower bound.
- `delta_pct = (measured - reference) / reference * 100` (negative means below baseline).
- Per-row `status`: `pass`, `warn` (below baseline by more than `BENCH_PLATFORM_WARN_PCT`), `fail` (below by more than `BENCH_PLATFORM_FAIL_PCT`), or `n/a` (no baseline).
- Overall `status`: `complete` when GPU memory bandwidth + GEMM + oneCCL are all present, `partial` when some are missing, `failed` when nothing parsed. P2P is expected only on 2+ GPU hosts and is not required for `complete`.

## Rolling it into the spreadsheet

`bench/compile_xlsx.py` auto-discovers `runs/platform/**/platform_results.json`
and adds a **Platform Baseline** sheet (one row per metric, keyed by `host_id`,
including a `Calibrated` column). The sheet is only added when at least one
baseline exists.

```bash
python -m bench.compile_xlsx --results-dir runs --output benchmark_report.xlsx
# or point at a specific baseline location:
python -m bench.compile_xlsx --results results.json --platform-dir runs/platform
```

`compile_xlsx` requires `pandas` and `openpyxl` (optional extras for that tool;
`pip install pandas openpyxl`).

## Operator runbook

1. On a fresh host, or after a driver / firmware / kernel / oneAPI change, run Tier 0:
  `BENCH_PLATFORM_PACKAGE_ROOT=… ./run_platform_baseline.sh`. To apply host-wide
  performance settings, set `BENCH_PLATFORM_RUN_SETUP_PERF=1` and confirm the prompt.
2. Review `runs/platform/<host_id>/platform_report.md`. Any `warn`/`fail` row means
   the hardware/stack is below the baseline SKU — fix that before trusting Tier 1 numbers.
   If `calibrated` is `false`, re-run with tuning applied before drawing conclusions.
3. Run the serving benchmark (Tier 1) as usual: `python -m bench.run_all` or `./run_sweep.sh`.
4. Optionally compile everything into one workbook with `bench.compile_xlsx`.

Do not run Tier 0 and Tier 1 concurrently on the same host — the GEMM and MPI
stages of Tier 0 saturate the GPU and will distort serving measurements.
