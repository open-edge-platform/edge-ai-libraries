> **DEMO ONLY — NOT FOR PRODUCTION USE.** These materials are for
> demonstration/evaluation only; use synthetic data in isolated test environments,
> and do not connect to live business/payment systems or use real sensitive data.

# vLLM Benchmark Report — Qwen3.6-35B-A3B @ localhost:8000

_Generated: 2026-08-03 14:00:13_

## Executive Summary

- **Overall status:** Pass
- **Serving engine:** vLLM (OpenAI-compatible API)
- **Hardware:** 16 CPU cores, 125.6 GiB RAM, GPU: none detected
- **Output throughput (single stream):** avg 72.44 tok/s, median 73.54 tok/s
- **TTFT:** median 131.6 ms, p95 355.8 ms
- **End-to-end latency:** median 6877.9 ms, p95 13924.3 ms
- **Peak aggregate throughput:** 583.7 tok/s at concurrency 32

### Key findings & bottlenecks

- Single-stream decode averages 72.44 tok/s on CPU-only hardware.
- Aggregate throughput peaks at 583.7 tok/s (concurrency 32); higher concurrency past this point mainly raises latency.

---

## Detailed Benchmark Report

### 1-2. Availability & Load Time

| Metric | Value |
|---|---|
| Model availability status | Pass |
| Model load time (sec) | N/A |
| Load-time note | server already running; cold-load time not directly measurable without restart |
| Verified input tokens (short/medium/long) | 149/533/2072 |

### 3-5. Latency (aggregate, single stream)

| Metric | Median | P95 |
|---|---|---|
| TTFT (ms) | 131.6 | 355.8 |
| E2E latency (ms) | 6877.9 | 13924.3 |
| Output tok/s | 73.54 | 75.38 |

Output tok/s average: **72.44**

#### Per-configuration matrix

| Input | Out cap | Out toks | TTFT med (ms) | TTFT p95 | tok/s avg | E2E med (ms) | E2E p95 | Errors |
|---|---|---|---|---|---|---|---|---|
| short (~128) | 128 | 128 | 79.4 | 79.7 | 72.86 | 1757.6 | 1759.2 | 0 |
| short (~128) | 512 | 512 | 79.6 | 80.4 | 74.8 | 6828.3 | 6889.6 | 0 |
| short (~128) | 1024 | 934.8 | 80.0 | 80.3 | 75.39 | 13562.6 | 13588.8 | 0 |
| medium (~512) | 128 | 128 | 131.6 | 132.5 | 71.28 | 1795.4 | 1799.0 | 0 |
| medium (~512) | 512 | 512 | 131.5 | 132.1 | 74.47 | 6874.1 | 6882.1 | 0 |
| medium (~512) | 1024 | 975.2 | 131.6 | 132.0 | 74.82 | 13655.3 | 13685.1 | 0 |
| long (~2048) | 128 | 128 | 354.3 | 356.0 | 63.05 | 2030.3 | 2032.7 | 0 |
| long (~2048) | 512 | 512 | 355.3 | 355.8 | 71.79 | 7134.9 | 7136.4 | 0 |
| long (~2048) | 1024 | 1024 | 353.5 | 354.2 | 73.52 | 13925.1 | 13939.4 | 0 |

### 6. Throughput Scaling by Concurrency

| Concurrency | Req/s | Tok/s | Success | Failed | Error rate | Avg lat (ms) | P95 lat (ms) |
|---|---|---|---|---|---|---|---|
| 1 | 0.145 | 74.33 | 20 | 0 | 0.0 | 6888.2 | 6941.3 |
| 2 | 0.248 | 126.81 | 20 | 0 | 0.0 | 8074.8 | 8103.5 |
| 4 | 0.479 | 245.11 | 20 | 0 | 0.0 | 8355.0 | 8378.1 |
| 8 | 0.701 | 358.94 | 20 | 0 | 0.0 | 9761.8 | 10301.4 |
| 16 | 0.826 | 422.97 | 20 | 0 | 0.0 | 14501.5 | 16216.2 |
| 32 | 1.14 | 583.7 | 32 | 0 | 0.0 | 27964.7 | 28058.1 |
| 64 | 1.117 | 571.75 | 64 | 0 | 0.0 | 44573.3 | 57298.1 |

### Resource Utilization

| Metric | Idle baseline | Under load |
|---|---|---|
| CPU avg % | 3.7 | 6.8 |
| CPU peak % | 8.6 | 9.7 |
| Memory avg (GiB) | 13.06 | 13.06 |
| Memory peak (GiB) | 13.08 | 13.08 |

#### GPU Metrics

- GPU metrics: N/A — no NVIDIA GPU present on host

### Power Usage

| Metric | Watts |
|---|---|
| Idle power | 10.8 |
| Avg benchmark power | 25.2 |
| Peak power | 29.7 |

_Intel RAPL CPU-package energy counters_


### Accuracy Evaluation

- Status: **not_run** — Accuracy evaluation deferred per configuration (CPU-only, large downloads).
- IFEval: N/A
- BFCL v3: N/A
- MEP tasks: N/A

---

Machine-readable results: `results.json`
