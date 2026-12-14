> **DEMO ONLY — NOT FOR PRODUCTION USE.** These materials are for
> demonstration/evaluation only; use synthetic data in isolated test environments,
> and do not connect to live business/payment systems or use real sensitive data.

# intel-aipc-benchmark vs. vLLM upstream benchmarks

A detailed comparison of the benchmarking approach implemented in this repository
(`intel-aipc-benchmark`) against the benchmarking tooling shipped by the vLLM
project at [vllm-project/vllm/tree/main/benchmarks](https://github.com/vllm-project/vllm/tree/main/benchmarks).

The two toolsets look similar on the surface (both fire OpenAI-compatible
requests and report latency/throughput), but they exist for different reasons.
This document explains what each measures, how the metrics are defined, where
they overlap, and where this harness intentionally does more or less than
upstream.

---

## 1. Two different purposes

```mermaid
flowchart LR
  subgraph intel [intel-aipc-benchmark]
    Spec[requirements.md product spec]
    Harness[bench/* aiohttp client]
    Server[Running vLLM OpenAI API]
    Spec --> Harness --> Server
    Harness --> JSON[results.json + report.md]
  end
  subgraph vllm [vLLM upstream]
    CLI["vllm bench latency | throughput | serve"]
    Scripts[benchmarks/* specialized tools]
    CLI --> Engine[In-process engine or HTTP backend]
    Scripts --> Engine
  end
```

| Dimension | intel-aipc-benchmark | vLLM upstream benchmarks |
|-----------|----------------------|--------------------------|
| Primary goal | Product acceptance of an already-deployed server on a fixed Intel Arc host: availability, latency matrix, concurrency scaling, power, and a stakeholder report | Engine performance tuning and regression testing: serving throughput, offline batch throughput, kernel/feature microbenchmarks |
| Spec source | [`requirements.md`](../requirements.md) (references Dell MEP and aiperf) | [Benchmark CLI docs](https://docs.vllm.ai/en/latest/cli/bench/serve.html) plus the repo README |
| Coupling to the server | Never restarts or reconfigures vLLM; strictly read-only against a live deployment (see [`bench/run_all.py`](../bench/run_all.py)) | `bench latency` / `bench throughput` load the model in-process; `bench serve` is an HTTP client like this harness |
| Dependencies | `aiohttp` only ([`requirements.txt`](../requirements.txt)) | A full vLLM install, plus HuggingFace datasets/tokenizers and tqdm; the serve client itself can run without a GPU |
| Legacy scripts | Not applicable (greenfield harness) | `benchmark_serving.py`, `benchmark_latency.py`, `benchmark_throughput.py` are now deprecated stubs that print a redirect to `vllm bench serve|latency|throughput` |

The single most important difference: this harness benchmarks **a product on a
specific machine**, while vLLM's tooling benchmarks **the engine**. That framing
explains almost every divergence below.

---

## 2. Traceability matrix — spec section to implementation to vLLM equivalent

Each requirement in [`requirements.md`](../requirements.md) maps to a module here
and, where one exists, to a vLLM equivalent.

| requirements.md section | Implemented in | vLLM upstream equivalent |
|-------------------------|----------------|--------------------------|
| 1. Model availability status (Pass / Unsupported / OOM / Load / Runtime failure) | [`latency.check_availability`](../bench/latency.py) | None. vLLM assumes a working engine and does not classify deployment health. |
| 2. Model load time | [`latency.get_model_load_time`](../bench/latency.py) + [`system_metrics`](../bench/system_metrics.py) (reads container logs) | Partially `vllm bench latency` (measures in-process load) but only when vLLM starts the engine itself. |
| 3. TTFT (median, p95) | [`client.StreamResult.ttft_ms`](../bench/client.py), aggregated in [`latency.run_latency_matrix`](../bench/latency.py) | `vllm bench serve` TTFT. |
| 4. Output token rate (avg / median / p95) | [`client.StreamResult.output_tps`](../bench/client.py) | `vllm bench serve` output throughput, but defined via TPOT/ITL rather than an end-to-end ratio (see section 4). |
| 5. End-to-end latency (median, p95) | [`client.StreamResult.e2e_ms`](../bench/client.py) | `vllm bench serve` request latency. |
| 6. Throughput scaling by concurrency | [`throughput.run_sweep`](../bench/throughput.py) | `vllm bench serve --max-concurrency` / request-rate sweeps. Spec says aiperf is preferred; this harness uses a custom generator instead. |
| Accuracy: IFEval / BFCL v3 / MEP | Placeholder only — `accuracy.status = "not_run"` in [`run_all.py`](../bench/run_all.py) | Not part of vLLM benchmarks; these are external eval suites (lm-eval-harness, BFCL, Dell MEP). |
| Resource utilization (CPU %, memory, peaks) | [`resources.Sampler`](../bench/resources.py) | None. Out of scope for vLLM benchmarks. |
| GPU metrics (util, VRAM, temp, power) | [`system_metrics`](../bench/system_metrics.py) via `xpu-smi` (spec asks for `nvidia-smi`) | None. |
| Power usage (idle / avg / peak) | RAPL in [`resources.Sampler`](../bench/resources.py); GPU power in [`system_metrics`](../bench/system_metrics.py) | None. |
| Structured JSON + human report | [`run_all.py`](../bench/run_all.py) writes `results.json`; [`report.py`](../bench/report.py) writes `report.md`; [`compile_xlsx.py`](../bench/compile_xlsx.py) optional spreadsheet | CLI prints to stdout / optional JSON, no narrative report. |

Key takeaways:

- Sections 1 through 6 (performance and readiness) are fully implemented.
- Accuracy (IFEval, BFCL v3, MEP) is specified but deliberately deferred — the
  code carries the JSON shape but returns `not_run` with a note that large
  downloads are required.
- Everything around resource/power/thermal telemetry is unique to this harness
  and has no upstream counterpart.

---

## 3. What each side actually runs

### 3.1 intel-aipc-benchmark run flow

Orchestrated by [`bench/run_all.py`](../bench/run_all.py):

1. Idle baseline — sample CPU, RAM, and RAPL power for `BENCH_IDLE_SEC` (default 30 s).
2. Availability — one streamed `"Reply with: OK"` request, classified into the Pass/OOM/Unsupported/Failure taxonomy.
3. Load time — best-effort; reads the `created` timestamp from `/v1/models` and (via container logs) weights/engine init times. This is not a true cold start because the server is already running.
4. Prompt-token verification — one non-streaming request per bucket to record the server's real `usage.prompt_tokens`.
5. Latency matrix — the cross product of input buckets and output caps, run sequentially.
6. Throughput sweep — a concurrency ladder against a single fixed prompt.
7. One-shot system metrics — CPU temperature, GPU power under a single stream, model size on disk, KV-cache geometry, all sampled outside the concurrency sweep.
8. Accuracy — currently a placeholder.

Fixed configuration (from [`bench/config.py`](../bench/config.py)):

- Input buckets: `short` / `medium` / `long`, targeting ~128 / 512 / 2048 input tokens.
- Output caps: `[128, 512, 1024]`.
- Latency reps: `BENCH_LATENCY_REPS`, default 5 per matrix cell (so 3 x 3 x 5 = 45 single-stream requests).
- Concurrency ladder: `[1, 2, 4, 8, 16, 32, 64]` by default (128 is in the spec but dropped from the default because it wedged the Arc i915/Xe driver — see the comment in [`config.py`](../bench/config.py)).
- Requests per level: `max(BENCH_REQS_PER_LEVEL, concurrency)`, default floor 20.
- Sampling: `temperature=0`, `top_p=1.0`, streaming with `stream_options.include_usage`.

The workload itself ([`bench/prompts.py`](../bench/prompts.py)) is a single neutral
English paragraph repeated 1x / 4x / 16x behind a task instruction. It is
deterministic and self-contained so runs are reproducible and comparable across
hosts. Actual token counts are verified at runtime rather than assumed.

### 3.2 vLLM upstream structure

Per the [benchmarks README](https://github.com/vllm-project/vllm/blob/main/benchmarks/README.md),
the tree splits into:

- Online serving → `vllm bench serve` (the successor to `benchmark_serving.py`).
- Offline throughput → `vllm bench throughput` (in-process batched generation).
- Offline latency → `vllm bench latency` (single-batch latency inside the engine).
- Specialized tools not mirrored here: prefix caching, structured output,
  long-document QA, multi-turn, `replayssm`, plus kernel/CUTLASS/attention
  microbenchmarks and `auto_tune`.

The closest analog to this harness is `vllm bench serve`, which is also an
OpenAI-compatible HTTP client. Confirmed against the `intel/llm-scaler-vllm`
image, its client (`backend_request_func.py` upstream) records TTFT, a list of
inter-token latencies (ITL), average time-per-output-token (TPOT), prompt and
output lengths, and success/error state. Its load is dataset-driven: ShareGPT,
arbitrary HuggingFace datasets, sonnet, SPEED-Bench, prefix-repetition,
multimodal buckets, and a synthetic `random` generator with tokenizer-accurate
`--random-input-len` / `--random-output-len` (default input length 1024, output
128) and range ratios.

---

## 4. Metric glossary — and why the numbers will not match

This is the crux of any cross-comparison. The two toolsets define "tokens per
second" differently.

### intel-aipc-benchmark definitions

From [`bench/client.py`](../bench/client.py):

- TTFT = `first_token_at - start` (client wall clock to the first content delta).
- E2E = `end - start` (POST start to end of stream).
- Single-stream output tok/s:

```
output_tps = output_tokens / e2e_seconds
```

  Note the denominator is the full end-to-end time, so it **includes the prefill
  / TTFT phase**. There is a `decode_sec` property (`end - first_token_at`) in
  the code, but `output_tps` does not use it — so this is not a decode-only rate.

From [`bench/throughput.py`](../bench/throughput.py):

- Aggregate tok/s (sweep) = `sum(output_tokens over successful requests) / wall_time` for a burst of N requests at a given concurrency.
- Requests/s (sweep) = `successful_requests / wall_time`.

Token counts come from `usage.completion_tokens` when present, falling back to a
count of streamed content chunks.

### vLLM definitions

- TTFT — same idea (time to first token).
- TPOT (time per output token) — average inter-token latency during decode, i.e. excluding prefill.
- ITL — the full list of inter-token gaps, enabling percentile analysis of decode smoothness.
- Output throughput — typically total generated tokens over benchmark wall time, but decode speed is reported as TPOT/ITL that exclude prefill.

### Why they diverge

| Cause | Effect on comparison |
|-------|----------------------|
| Prefill included vs excluded | This harness's single-stream `output_tps` is lower than vLLM's decode rate (TPOT-derived), especially for the `long` (~2048 input) bucket where prefill is a large share of E2E. |
| Fixed prose vs random tokens | Repeated prose is highly cacheable and compresses differently than random tokens; prefix caching and tokenizer behavior shift both TTFT and throughput. |
| Closed-loop reps vs arrival process | Sequential matrix reps and burst-then-cooldown sweeps differ from vLLM's request-rate / concurrency-pool patterns, changing queueing latency. |
| Token accounting | Chunk-count fallback (when `usage` is absent) is a proxy, not true BPE tokens. |

Practical rule: never compare this harness's `output_tps_avg` directly to a
`vllm bench serve` throughput number. They are different quantities. To align,
you would need matching input/output lengths, the same concurrency model, and a
decode-only tok/s definition on this side.

---

## 5. Workload comparison

| Topic | intel-aipc-benchmark | vLLM `bench serve` |
|-------|----------------------|--------------------|
| Prompts | 3 fixed deterministic texts | Many datasets plus synthetic random tokens |
| Input lengths | short/medium/long matrix (~128/512/2048) | Configurable per dataset; random default 1024 |
| Output lengths | 128/512/1024 matrix; sweep fixed at 128 | Per-dataset or `--random-output-len` |
| Concurrency | Ladder 1..64 (env-tunable; 128 dropped for Arc stability) | `--max-concurrency`, request count, and request rate |
| Request pattern | Sequential reps in the matrix; sweep is a burst of N then cooldown | Async pool, often with a Poisson/constant arrival rate |
| Decode metric | Single `output_tps` (E2E-based) | TPOT, ITL list, separate TTFT |
| Multimodal / tools / structured output | Not covered | Dedicated datasets and specialized scripts |
| Power / thermals | RAPL plus xpu-smi | Not part of standard output |
| Deliverable | `results.json` + `report.md` (+ optional xlsx) | CLI stdout / optional JSON |

The design trade-off: fixed prose maximizes reproducibility and removes external
dependencies (important for a portable product acceptance tool), at the cost of
not stressing the engine the way variable-length, less-cacheable datasets do.
vLLM's random and dataset workloads are better for finding engine hotspots but
are less deterministic across runs and hosts.

---

## 6. Conceptual alignment

```mermaid
flowchart TB
  subgraph overlap [Overlapping concerns]
    A[OpenAI-compatible HTTP]
    B[Streaming TTFT]
    C[Concurrency throughput]
  end
  subgraph intel_only [intel-aipc only]
    P[Power RAPL and xpu-smi]
    Q[Acceptance status taxonomy]
    R[Fixed prompt matrix for reproducibility]
    S[Accuracy hooks MEP]
  end
  subgraph vllm_only [vLLM upstream only]
    O[Offline bench latency and throughput]
    K[Kernel and feature microbenches]
    D[Rich datasets ShareGPT HF multimodal]
    M[TPOT and ITL decode metrics]
  end
  overlap --- intel_only
  overlap --- vllm_only
```

The genuine overlap is small and confined to online serving: HTTP transport,
TTFT, and concurrency throughput. Everything else is complementary rather than
competing.

---

## 7. Prioritized gaps

Ordered by how much they affect the value of the harness for its stated purpose.

1. Accuracy suites not run (high). IFEval, BFCL v3, and MEP are in the spec and
   the JSON shape exists, but `run_all.py` returns `not_run`. Performance without
   accuracy only tells half the acceptance story. These are external suites
   (lm-eval-harness, BFCL, Dell MEP), not vLLM benchmarks.
2. Decode-only tok/s missing (medium). The single-stream rate folds prefill into
   the denominator, so it understates decode speed and is not directly
   comparable to vLLM TPOT. `decode_sec` already exists in
   [`client.py`](../bench/client.py) and could back a TPOT-style metric.
3. No request-rate (open-loop) sweep (medium). Only closed-loop fixed
   concurrency is measured, which does not reveal behavior under a target QPS the
   way `vllm bench serve` request-rate runs do.
4. Cold-load time is approximate (medium). Because the server is never
   restarted, true cold-start is inferred from logs rather than measured.
5. aiperf not used (low/spec-deviation). The spec names aiperf as the preferred
   throughput tool; the harness ships a custom generator instead. Reasonable, but
   worth documenting as an intentional deviation.
6. NVIDIA vs Intel telemetry (low, by design). The spec asks for `nvidia-smi`;
   the harness correctly uses `xpu-smi` for Arc. Not a defect, just a platform
   substitution to note.

vLLM-only capabilities not covered here (and generally out of scope for a product
acceptance tool): offline `bench latency`/`bench throughput`, kernel and
attention microbenchmarks, prefix-caching and structured-output benchmarks,
multimodal, and multi-turn.

---

## 8. Interpretation for the Arc + llm-scaler deployment

There are three distinct layers here; keep them separate:

- **Platform microbenchmark (Tier 0)** — Intel llm-scaler
  [platform evaluation](https://github.com/intel/llm-scaler/tree/main/vllm/tools/platform/evaluation):
  bandwidth / int8 GEMM / oneCCL on the raw Arc + oneAPI stack. Run once per host
  via `./run_platform_baseline.sh`; see
  [intel-platform-evaluation.md](./intel-platform-evaluation.md). It does not use
  the vLLM API at all.
- **This harness (Tier 1)** — `intel-aipc-benchmark`: does the already-deployed
  Qwen/Gemma container hit TTFT, tok/s, concurrency, and power targets on this
  AIPC? It is read-only, portable, and produces a shareable report.
- **vLLM's own benchmarks** — how fast is this vLLM build/kernel/config, and did a
  change regress performance? Prefer `vllm bench serve` when you want a second,
  independent load generator against the same endpoint.
- Running Tier 1 and vLLM's benchmarks together is valid, but their numbers will
  not line up unless you deliberately align input length, output length,
  concurrency model, and the tok/s definition (E2E ratio here vs TPOT/ITL
  upstream).

---

## 9. Optional roadmap (no code changes made)

If a future task wants tighter alignment with vLLM, the lowest-risk steps are:

1. Add a decode-only tok/s alongside the existing metric in
   [`client.py`](../bench/client.py), using the already-present `decode_sec`, to
   make single-stream results comparable to vLLM TPOT.
2. Document a side-by-side runbook: run the harness, then run
   `vllm bench serve` against the same endpoint with matched input/output lengths
   for one cell (for example medium input, 128 output) as a cross-check.
3. Optionally wrap `vllm bench serve` as an alternative throughput backend for
   section 6, keeping the current generator as the default so there is no new
   hard dependency.
4. Wire in one accuracy suite (start with IFEval) behind an opt-in flag so the
   `not_run` placeholder can become a real score without forcing large downloads
   on every run.

Illustrative cross-check (run on the Arc host with the server up; exact flags
depend on the vLLM version):

```bash
vllm bench serve --help

vllm bench serve \
  --backend openai \
  --base-url http://127.0.0.1:8000/v1 \
  --model Qwen3.6-35B-A3B \
  --dataset-name random \
  --random-input-len 512 \
  --random-output-len 128 \
  --max-concurrency 8
```

---

## 10. Key file references

| Area | File |
|------|------|
| Spec | [`requirements.md`](../requirements.md) |
| Orchestrator | [`bench/run_all.py`](../bench/run_all.py) |
| Config and defaults | [`bench/config.py`](../bench/config.py) |
| Timing and metrics | [`bench/client.py`](../bench/client.py) |
| Latency matrix (sections 1-5) | [`bench/latency.py`](../bench/latency.py) |
| Throughput sweep (section 6) | [`bench/throughput.py`](../bench/throughput.py) |
| Prompts | [`bench/prompts.py`](../bench/prompts.py) |
| Resource / power sampling | [`bench/resources.py`](../bench/resources.py) |
| One-shot system / GPU metrics | [`bench/system_metrics.py`](../bench/system_metrics.py) |
| Report renderer | [`bench/report.py`](../bench/report.py) |
| Spreadsheet export | [`bench/compile_xlsx.py`](../bench/compile_xlsx.py) |

External references: [vLLM benchmarks tree](https://github.com/vllm-project/vllm/tree/main/benchmarks),
[bench serve docs](https://docs.vllm.ai/en/latest/cli/bench/serve.html),
[bench latency docs](https://docs.vllm.ai/en/latest/cli/bench/latency.html),
[bench throughput docs](https://docs.vllm.ai/en/latest/cli/bench/throughput.html).
