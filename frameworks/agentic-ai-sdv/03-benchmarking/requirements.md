> **DEMO ONLY — NOT FOR PRODUCTION USE.** These materials are for
> demonstration/evaluation only; use synthetic data in isolated test environments,
> and do not connect to live business/payment systems or use real sensitive data.

# vLLM Benchmarking Requirements

## Objective

Benchmark the existing vLLM deployment running on the local host and generate a comprehensive performance, accuracy, and resource utilization report.

The benchmark process must evaluate inference performance, throughput scalability, model readiness, accuracy, and power consumption.

---

# Target Endpoint

## Inference Server

```yaml
local:
  provider: Local (localhost:8000)
  model: Qwen3.6-35B-A3B
  base_url: http://localhost:8000/v1
```

## Model Under Test

| Property | Value |
|-----------|---------|
| Model Name | Qwen3.6-35B-A3B |
| Serving Engine | vLLM |
| Endpoint | http://localhost:8000/v1 |
| API Compatibility | OpenAI Compatible API |

---

# Benchmark Scope

The AI Agent shall benchmark the existing running vLLM instance without restarting or reconfiguring the service unless required for validation purposes.

The benchmark must collect:

1. Model loading metrics
2. Inference latency metrics
3. Throughput metrics
4. Concurrency scaling metrics
5. Accuracy metrics
6. Resource consumption metrics
7. Power consumption metrics
8. Pass / Fail status

---

# Required Measurements

## 1. Model Availability Status

Determine whether the model can be successfully used on the current host.

Possible statuses:

- Pass
- Unsupported
- Out of Memory (OOM)
- Load Failure
- Runtime Failure

### Output

```json
{
  "status": "Pass"
}
```

---

## 2. Model Load Time

Measure:

- Time from model initialization request until model becomes ready for inference.
- If the model is already loaded, gather available startup timestamps from logs when possible.

### Output

```json
{
  "model_load_time_sec": 0
}
```

---

## 3. TTFT (Time To First Token)

Measure streaming generation performance.

Calculate:

- Median TTFT
- P95 TTFT

### Output

```json
{
  "ttft_median_ms": 0,
  "ttft_p95_ms": 0
}
```

---

## 4. Output Token Generation Rate

Measure token generation speed.

Calculate:

- Average output tokens per second
- Median output tokens per second
- P95 output tokens per second

### Output

```json
{
  "output_tps_avg": 0,
  "output_tps_median": 0,
  "output_tps_p95": 0
}
```

---

## 5. End-to-End Latency

Measure complete request execution time.

Calculate:

- Median latency
- P95 latency

### Output

```json
{
  "e2e_latency_median_ms": 0,
  "e2e_latency_p95_ms": 0
}
```

---

## 6. Throughput Scaling

Measure throughput under varying concurrency levels.

Preferred benchmark tool:

- aiperf

Alternative tools acceptable if unavailable:

- GenAI-Perf
- vLLM benchmark suite
- Custom OpenAI-compatible load generator

### Required Concurrency Levels

```text
1
2
4
8
16
32
64
128
```

### Metrics

For each concurrency level capture:

- Requests/sec
- Tokens/sec
- Successful requests
- Failed requests
- Error rate
- Average latency
- P95 latency

### Output Example

```json
{
  "concurrency": 32,
  "requests_per_sec": 0,
  "tokens_per_sec": 0,
  "avg_latency_ms": 0,
  "p95_latency_ms": 0,
  "success": 0,
  "failed": 0
}
```

---

# Accuracy Evaluation

## Evaluation Framework

Use Dell Model Evaluation Platform (MEP) tasks where available.

Required benchmark suites:

### 1. IFEval

Measure instruction-following capability.

Output:

```json
{
  "ifeval_score": 0
}
```

---

### 2. BFCL v3

Measure function calling capability.

Output:

```json
{
  "bfcl_v3_score": 0
}
```

---

### 3. Additional MEP Tasks

Execute all available and compatible MEP evaluation tasks.

Examples include:

- General reasoning
- Math
- Coding
- Retrieval
- Agentic workflows
- Tool usage

Output:

```json
{
  "task_name": "example",
  "score": 0
}
```

---

# Resource Utilization

Capture resource consumption throughout benchmark execution.

## CPU Metrics

Collect:

- CPU utilization %
- Peak CPU utilization %

---

## Memory Metrics

Collect:

- System memory usage
- Peak memory usage

---

## GPU Metrics

Collect when GPUs are present:

- GPU utilization %
- GPU memory usage
- Peak GPU memory usage
- GPU temperature
- GPU power draw

Preferred source:

```bash
nvidia-smi
```

---

# Power Usage

Measure power consumption during benchmarking.

Preferred methods:

1. NVIDIA GPU power telemetry
2. System power instrumentation
3. IPMI/BMC telemetry
4. External power meter (if available)

Capture:

- Idle power
- Average benchmark power
- Peak power

### Output

```json
{
  "idle_power_watts": 0,
  "avg_power_watts": 0,
  "peak_power_watts": 0
}
```

---

# Test Configuration

Unless otherwise specified, use:

```yaml
temperature: 0
top_p: 1.0
max_tokens: 512
stream: true
```

Benchmark prompt lengths:

- Short (~128 input tokens)
- Medium (~512 input tokens)
- Long (~2048 input tokens)

Output lengths:

- 128 tokens
- 512 tokens
- 1024 tokens

---

# Final Deliverables

The AI Agent shall produce:

## 1. Executive Summary

Including:

- Overall status
- Key findings
- Bottlenecks
- Performance highlights

---

## 2. Detailed Benchmark Report

For the model-host combination:

```text
Qwen3.6-35B-A3B @ localhost:8000
```

Include all required metrics.

---

## 3. Structured JSON Output

Provide machine-readable results.

Example:

```json
{
  "host": "localhost:8000",
  "model": "Qwen3.6-35B-A3B",
  "status": "Pass",
  "model_load_time_sec": 0,
  "ttft_median_ms": 0,
  "ttft_p95_ms": 0,
  "output_tps_avg": 0,
  "e2e_latency_median_ms": 0,
  "e2e_latency_p95_ms": 0,
  "throughput": [],
  "accuracy": {
    "ifeval": 0,
    "bfcl_v3": 0,
    "mep_tasks": []
  },
  "power": {
    "idle_power_watts": 0,
    "avg_power_watts": 0,
    "peak_power_watts": 0
  }
}
```

---

# Acceptance Criteria

A benchmark run is considered complete only when the following metrics have been captured:

- ✅ Pass / Unsupported / OOM status
- ✅ Model load time
- ✅ TTFT Median and P95
- ✅ Output Tokens per Second
- ✅ End-to-End Latency Median and P95
- ✅ Throughput by Concurrency (aiperf)
- ✅ IFEval score
- ✅ BFCL v3 score
- ✅ Additional MEP task scores
- ✅ Power usage metrics
- ✅ Structured JSON results
- ✅ Human-readable benchmark report
