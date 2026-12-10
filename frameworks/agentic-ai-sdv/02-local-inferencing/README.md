> **DEMO ONLY — NOT FOR PRODUCTION USE.** These materials are for
> demonstration/evaluation only; use synthetic data in isolated test environments,
> and do not connect to live business/payment systems or use real sensitive data.

# vLLM on Intel XPU (Arc)

This directory runs [Intel llm-scaler-vllm](https://github.com/intel/llm-scaler) in Docker on **Intel Arc (XPU)** with an OpenAI-compatible API.

**Start here: `./deploy.sh`.** It manages a small set of models you declare once in **`deploy.conf`** (name, Hugging Face id, port, any overrides) and switches between them — download-if-missing, start, stop, status — one active model at a time so each gets the whole GPU. This is the recommended way to drive the server day to day.

Under the hood `deploy.sh` calls two lower-level scripts, which you can also run directly when you need full control over a single launch:

- **`start.sh`** — loads the image (if needed), downloads the model **once** into a persistent cache, clears any old container, and serves it. Everything is tuned via environment variables (see [Environment reference](#environment-reference)).
- **`stop.sh`** — stops and removes the container (the model cache is left intact) and verifies the port was freed.

**Default models in `deploy.conf`:** `qwen3.6-35b-a3b` (`Qwen/Qwen3.6-35B-A3B` MoE, `sym_int4`, ~8k context, port 8000) and `gemma4-e4b` (`google/gemma-4-E4B-it`, port 8001). Add your own with one line each — see [Managing models with deploy.sh](#managing-models-with-deploysh).

**Big model won't fit vLLM?** For models that OOM under vLLM's single-GPU online quantization, there is a parallel [OpenVINO Model Server (OVMS)](#openvino-model-server-ovms-alternative) stack (`deploy-ovms.sh`) that serves pre-converted INT4/INT8 OpenVINO IR with the same command surface.

**Lightweight GGUF on Vulkan?** For pre-quantized **GGUF** models via **llama.cpp** (Vulkan on `/dev/dri`, same Intel Arc host), use the parallel [llama.cpp Vulkan](#llamacpp-vulkan-gguf-alternative) stack (`deploy-llamacpp.sh`).

**Official SGLang on Intel XPU?** Use the parallel
[SGLang stack](#sglang-intel-xpu-alternative) (`deploy-sglang.sh`).

### Local-only network access

The vLLM, OVMS and llama.cpp launchers publish their API ports on
`127.0.0.1` only, not on all host interfaces. Use the API locally; a container
that calls it must share the host network, as the EdgeMart backend does.
The model server may listen on `0.0.0.0` inside its isolated container network;
the published host socket is still loopback-only. Do not use
`VLLM_PODMAN_NETWORK=host`, which bypasses port publishing and is rejected.
Existing containers retain their previous bindings until recreated with the
appropriate `deploy*.sh up <model>` command. Check the host bindings with
`docker ps` and `ss -ltnp`.

## SGLang Intel XPU alternative

This backend uses Intel's published
[`docker.io/intel/sglang-dev:latest`](https://hub.docker.com/r/intel/sglang-dev)
image, which packages SGLang with Intel XPU support. The image is a rolling
development tag; set `SGLANG_IMAGE` to override it when reproducibility or a
different Intel image revision is required. Intel XPU support and the Docker
installation route are documented by
[SGLang](https://docs.sglang.io/docs/hardware-platforms/xpu.md); its
[XPU kernels](https://github.com/sgl-project/sgl-kernel-xpu) use SYCL.

The documented optimized hardware is **Intel Arc B-Series and Arc Pro
B-Series**, on Linux/amd64, with a compatible host GPU driver and accessible
`/dev/dri` nodes. Treat other generations, Data Center GPU Max, and Gaudi/HPU
as unverified rather than assuming all Intel accelerators share this backend.
The host `xe` driver must support the specific card and the image's compute
runtime. A successful image pull alone does not establish hardware support.

```bash
cd 02-local-inferencing
./deploy-sglang.sh pull sglang-qwen3-0.6b
./deploy-sglang.sh up sglang-qwen3-0.6b
./deploy-sglang.sh status
./deploy-sglang.sh logs sglang-qwen3-0.6b
```

Wait for API readiness, then send a request:

```bash
curl --noproxy '*' --fail-with-body http://127.0.0.1:8300/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"Qwen3-0.6B","messages":[{"role":"user","content":"Hello"}],"max_tokens":64,"chat_template_kwargs":{"enable_thinking":false}}'
./deploy-sglang.sh down sglang-qwen3-0.6b
```

The API is published on **127.0.0.1 only**; the isolated container listens
on port 30000. GPU access uses device passthrough and supplementary groups,
including `keep-groups` for rootless Podman, rather than host networking.
`up` switches only between configured SGLang models. It must not stop other
backends or kill an unrelated process occupying the requested port.
Keep enough GPU memory free; a running vLLM model may already occupy it.

### SGLang models and settings

Declare models in `deploy-sglang.conf`, with backend-prefixed names to avoid
colliding with existing containers:

```bash
model sglang-qwen3-0.6b HF_MODEL_ID=Qwen/Qwen3-0.6B SGLANG_PORT=8300 SGLANG_CONTEXT_LENGTH=8192 SGLANG_TOOL_CALL_PARSER=qwen SGLANG_REASONING_PARSER=qwen3
model sglang-qwen3.5-4b HF_MODEL_ID=Qwen/Qwen3.5-4B SGLANG_PORT=8301 SGLANG_CONTEXT_LENGTH=65536 SGLANG_TOOL_CALL_PARSER=qwen SGLANG_REASONING_PARSER=qwen3
```

| Variable | Purpose |
|---|---|
| `SGLANG_IMAGE` | Override the default Intel `sglang-dev:latest` image |
| `SGLANG_CONTAINER_NAME`, `SGLANG_PORT` | Container identity and loopback host port |
| `HF_MODEL_ID`, `HF_MODEL_CACHE_ROOT` | Hugging Face model and persistent cache root |
| `HF_TOKEN` | Optional gated-model access; passed through without printing |
| `SGLANG_CONTEXT_LENGTH` | Context limit; must fit both the model and available GPU memory |
| `SGLANG_TP_SIZE` | Tensor parallel degree; default 1 |
| `SGLANG_MEM_FRACTION_STATIC` | SGLang static memory budget |
| `SGLANG_PAGE_SIZE` | `intel_xpu` page size: 32, 64 or 128; default 64 |
| `SGLANG_DTYPE` | Model dtype, for example `bfloat16` |
| `SGLANG_CHUNKED_PREFILL_SIZE`, `SGLANG_MAX_RUNNING_REQUESTS` | Prefill and request-concurrency limits |
| `SGLANG_MAX_TOTAL_TOKENS` | Optional absolute KV token-pool cap; unset uses automatic sizing |
| `SGLANG_DISABLE_RADIX_CACHE` | Set to `1` to disable prefix caching; default `0` leaves SGLang's cache policy unchanged |
| `SGLANG_PORT_WAIT_SECS` | Bounded port-release wait after scoped container removal; default 25 seconds |
| `SGLANG_TOOL_CALL_PARSER`, `SGLANG_REASONING_PARSER` | Model-specific OpenAI tool/reasoning parsers; empty disables |
| `SGLANG_MOE_RUNNER_BACKEND` | Optional `auto` or `triton` MoE backend selection |
| `DOCKER_BIN` | Docker-compatible runtime command, including Podman |

Use `DEPLOY_CONF` to select another model configuration. An optional
`sglang-xpu.tar` beside the scripts supports offline image loading.
`pull` caches weights without launching an inference server; `down` keeps
the cache. Model names sent to the API are Hugging Face ID basenames.
SGLang snapshots live in a repository-specific directory under
`HF_MODEL_CACHE_ROOT/sglang/`, avoiding collisions between repositories with
the same basename.
Downloads inherit proxy settings. On a directly connected host with a stale
proxy, use the existing [per-command proxy bypass](#bypassing-http-proxy-for-downloads)
with `deploy-sglang.sh`; do not change another user's proxy or system settings.

The installer accepts `--sglang`, `--backend sglang`, or
`INFER_BACKEND=sglang`. Agent/demo setup defaults to `sglang-qwen3.5-4b`:
its native context supports the configured 65536 tokens required by Hermes.
The 8192-token smoke profile is deliberately rejected by agent setup.
These are different profiles; basic generation does not establish reliable
agent tool calling or long-context capacity on a particular GPU.

On a shared GPU, use a small, isolated validation configuration instead of
starting the default profile against an already-full device. For example,
after checking free GPU memory, a low-budget profile can use context 512,
chunked prefill 256, one running request, and a 1024-token KV pool cap.
`SGLANG_MEM_FRACTION_STATIC` in the pinned image budgets against initially
available GPU memory; it is not a reservation enforced against other processes.
Leave headroom and do not stop another backend merely to run a smoke test.

Do not copy vLLM `sym_int4`, FP8, GGUF, or CPU-offload settings into SGLang.
Quantization support depends on the checkpoint format and XPU implementation;
it cannot be inferred from the precision name alone. Upstream documents native
MXFP4 MoE on Xe2/Battlemage for GPT-OSS-20B, which is not an INT4 format.

### AutoRound INT4 experiment

**Blocked on both `lmsysorg/sglang:v0.5.23-xpu` and Intel's
`sglang-dev:latest`, tested on Intel Arc Pro B70 on 2026-11-10.** The AutoRound
profile is deliberately commented out in `deploy-sglang.conf`; it is not a
supported default or an agent-ready profile.

The [official AutoRound/SGLang announcement](https://www.lmsys.org/blog/2025-11-13-AutoRound/)
includes general INT4 and MoE support. Intel publishes the exact model family
as [`Intel/Qwen3.6-35B-A3B-int4-mixed-AutoRound`](https://huggingface.co/Intel/Qwen3.6-35B-A3B-int4-mixed-AutoRound):
4-bit weights, group size 128, `auto_round:auto_gptq` packing, with selected
layers retained at higher precision. Its model card also warns about potentially
unresolved generation loops.

An actual `./install.sh inference --sglang pull sglang-qwen3.6-35b-a3b-autoround`
completed successfully while the experimental profile was enabled. The matching
`up` test used 2K context, TP 1, FP16 activations, memory fraction 0.90,
page size 64, chunked prefill 2048, one request, and a 4096-token pool cap.
Prefix caching was disabled, matching the vLLM MoE profile and avoiding a
hybrid-model `no_buffer`/page-size conflict.

Startup then failed while constructing a dense linear-attention projection:

```text
RuntimeError: The non-Marlin GPTQ CUDA kernel has been removed.
Use quantization='gptq_marlin' (or a Marlin-compatible checkpoint) instead.
```

AutoRound selected generic `GPTQConfig`/`GPTQLinearScheme` for this layer,
not the XPU-specific scheme. A separate allocation-free dispatch check on XPU
reproduced the same failure. MoE method selection alone did succeed, but does
not establish that the expert kernels execute. No ready API, generation,
streaming, tool-call, or 64K-context success was established for this model.
This result applies to this checkpoint/image combination, not every INT4 MoE
implementation. Do not select the CUDA Marlin backend as an Intel XPU workaround.

### FenomAI compressed-tensors INT4 MoE experiment

**Basic end-to-end generation passed** on Intel Arc Pro B70 with
[`FenomAI/Qwen3.6-35B-A3B-AWQ-4bit`](https://huggingface.co/FenomAI/Qwen3.6-35B-A3B-AWQ-4bit)
in Intel's `docker.io/intel/sglang-dev:latest` image (digest
`sha256:250636780f02d188614d02b6f4660f11c4ea8739fa29f51f18e61c7bc01a0156`).
The test used SGLang 0.5.24.dev1122, PyTorch 2.14.0+xpu, FP16, 2K context,
one request, a 4096-token pool cap, and the Triton MoE runner. The API became
ready and returned a non-empty chat completion. The profile is included in
`deploy-sglang.conf` with those conservative settings.

This is a community checkpoint, not an Intel-published or Intel-certified
model. Only basic generation at 2K context was tested; longer contexts,
concurrency, tool calling, and output quality remain unverified. Increase the
profile limits only after testing on the target GPU.

The existing OpenAI-compatible benchmark requests can target SGLang:

```bash
BENCH_BASE_URL=http://127.0.0.1:8300/v1 BENCH_MODEL=Qwen3-0.6B \
  BENCH_CONCURRENCY_LEVELS=1 BENCH_REQS_PER_LEVEL=2 ./benchmark.sh run
```

Run that command from the repository root. Start with low concurrency on
shared hardware. Some benchmark container/log metrics remain vLLM-specific;
API compatibility does not imply those metrics describe SGLang correctly.

## Prerequisites

- Docker (or Podman with compatible `docker` CLI)
- Intel Arc GPU with `/dev/dri` available on the host
- Image `intel/llm-scaler-vllm:latest` locally (or whichever image you set in `VLLM_IMAGE`), or `llm-scaler-vllm.tar` in this directory (loaded automatically)
- Enough **disk** under `HF_MODEL_CACHE_ROOT` for the chosen model
- For gated models: `HF_TOKEN` set on first download
- First Hub download only: outbound network; hosts with **direct** external access may need to [unset corporate proxy](#bypassing-http-proxy-for-downloads) for `pull`/`up` (serve stays offline afterward)

Default image tag in script: `intel/llm-scaler-vllm:latest` (override with `VLLM_IMAGE`). The image is never pulled from a registry — `start.sh` only `docker load`s a local `llm-scaler-vllm.tar` or uses an already-loaded image, then runs everything offline.

## Quick start

```bash
cd 02-local-inferencing          # from the repo root
chmod +x deploy.sh start.sh stop.sh

export HF_TOKEN=hf_...          # only needed for gated models (e.g. gemma), first download

./deploy.sh                     # show configured models + their state
./deploy.sh pull                # download every configured model into the cache (no serve)
./deploy.sh up gemma4-e4b       # make gemma the active model (serves on port 8001)
./deploy.sh status              # wait until it shows ready(200)
```

Then hit the API (the model name is the last segment of the Hugging Face id):

```bash
no_proxy=127.0.0.1 curl -s http://127.0.0.1:8001/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"gemma-4-E4B-it","messages":[{"role":"user","content":"Hello in one sentence."}],"max_tokens":64}' \
  | python3 -m json.tool
```

Switch models any time — `up` stops the others first so the new one gets the whole GPU:

```bash
./deploy.sh up qwen3.6-35b-a3b  # stops gemma, serves the 35B MoE on port 8000
```

First startup of the **35B MoE** can take **20–40+ minutes** (loading shards, quantizing on XPU); later restarts are faster once weights are on disk. Small dense models (8B and below) load in a minute or two.

---

## Managing models with `deploy.sh`

`deploy.sh` reads **`deploy.conf`** and gives you a single command surface. Only **one model runs at a time**: `up <name>` stops every other configured model first, freeing GPU VRAM for the one you activate.

### Commands

| Command | What it does |
|---------|--------------|
| `./deploy.sh` | Print usage + a status table of all configured models (safe no-op). |
| `./deploy.sh pull [name...]` | Download model(s) into the cache **without serving**. Sequential; continues on failure and reports a summary. |
| `./deploy.sh up <name>` | Make `<name>` the active model: stop the others, remove any existing container for `<name>`, then recreate it via `start.sh --force` (picks up `deploy.conf` / env changes). |
| `./deploy.sh down [name...]` | Stop model(s). No name = all configured. |
| `./deploy.sh status` | Show each model's container state and API readiness (`ready(200)` vs `loading(...)`). |
| `./deploy.sh logs <name>` | Follow the container logs (`docker logs -f`). |

Readiness note: `up` does **not** block until the model finishes loading — it starts the container and returns. Poll `./deploy.sh status` until the model shows `ready(200)`; the API refuses connections (`loading(000)`) until the load completes.

### Configuring models — `deploy.conf`

One `model` line per model:

```bash
#     name              env vars passed straight to start.sh
model qwen3.6-35b-a3b   HF_MODEL_ID=Qwen/Qwen3.6-35B-A3B  VLLM_PORT=8000
model gemma4-e4b        HF_MODEL_ID=google/gemma-4-E4B-it VLLM_PORT=8001 VLLM_QUANTIZATION=
```

For multi-GPU models, add the GPU-selection variables on the same line. `ZE_AFFINITY_MASK` is optional: if you leave it unset, the container can see all GPUs and vLLM will use as many as `VLLM_TENSOR_PARALLEL_SIZE` requests. Example for two pinned GPUs:

```bash
model qwen3.6-35b-a3b-tp2 HF_MODEL_ID=Qwen/Qwen3.6-35B-A3B VLLM_PORT=8004 VLLM_TENSOR_PARALLEL_SIZE=2 ZE_AFFINITY_MASK=0,1
```

- **`name`** is a handle you invent. It is **both** the argument you type (`up <name>`) **and** the container name in `docker ps`, so make it unique and descriptive — encode family + size + any differentiator so variants don't clash, e.g. `qwen3-8b`, `qwen3.6-35b-a3b`, `gemma4-e4b-fp8`. Allowed characters: letters, digits, `.`, `-`, `_`.
- **`KEY=VALUE`** pairs are any [environment variables `start.sh` understands](#environment-reference), passed through verbatim. Set at least `HF_MODEL_ID` and a **unique `VLLM_PORT`** per model. `deploy.sh` refuses to load a config with duplicate names or ports.
- **Multi-GPU:** set `VLLM_TENSOR_PARALLEL_SIZE` to the number of GPUs the model should use. Set `ZE_AFFINITY_MASK` only when you want to pin specific GPU indices, for example `VLLM_TENSOR_PARALLEL_SIZE=2 ZE_AFFINITY_MASK=0,1` for GPUs 0 and 1. If `ZE_AFFINITY_MASK` is unset, all visible GPUs remain available and vLLM uses the count requested by `VLLM_TENSOR_PARALLEL_SIZE`. `start.sh` defaults `VLLM_TENSOR_PARALLEL_SIZE` to `1`, so you must override it for multi-GPU launches.
- **P2P auto-detection for multi-GPU:** when `VLLM_TENSOR_PARALLEL_SIZE>1` and `VLLM_HW_PROFILE` is unset, `start.sh` automatically runs `check_p2p_support.sh` to detect if the selected GPUs support peer-to-peer access. If P2P is **not** supported, `start.sh` applies the `non-P2P` hardware profile, which sets:
  `CCL_SYCL_ALLREDUCE_SIMPLE_THRESHOLD=4294967296`
  `CCL_SYCL_REDUCE_SCATTER_SIMPLE_THRESHOLD=4294967296`
  `CCL_SYCL_ALLGATHERV_SIMPLE_THRESHOLD=4294967296`
  `CCL_SYCL_ALLTOALL_TMP_BUF=1`
  If P2P **is** supported, no profile is applied and CCL uses the optimized P2P path. You can override this auto-detection by setting `VLLM_HW_PROFILE` explicitly in `deploy.conf`/env.
- **GPU memory:** because only one model runs at a time, leave `VLLM_GPU_MEMORY_UTILIZATION` unset so each active model gets the full-GPU profile default. Only set it (e.g. `=0.45` on every model) if you deliberately want two models resident at once — expect OOM on a single ~32 GiB Arc with large models.
- **Gated models** (e.g. `google/gemma-*`) need `HF_TOKEN` exported before `pull`/`up`.

When you need a launch that isn't worth a config entry — a throwaway experiment, an unusual flag combination — call `start.sh` directly instead (next section). `deploy.sh` and `start.sh` are fully interoperable: `deploy.sh up` is essentially `VLLM_CONTAINER_NAME=<name> <config env vars> ./start.sh`.

---

## Running `start.sh` directly (full control)

`deploy.sh` covers the common workflow; drop to `start.sh` when you want to launch a single model with an arbitrary set of overrides. All tuning is via environment variables (see [Environment reference](#environment-reference)):

```bash
export HF_TOKEN=hf_...   # first download only, if the repo requires it
HF_MODEL_ID=Qwen/Qwen3-8B VLLM_PORT=8000 ./start.sh

docker logs -f vllm
no_proxy=127.0.0.1 curl -s http://127.0.0.1:8000/v1/models
```

`start.sh` **stops and replaces** the existing container named `vllm` (or whatever you set `VLLM_CONTAINER_NAME` to) — in both the rootless and rootful container stores — and waits for the host port to be released, so you do not need to stop before re-running. To stop it deliberately, run **`./stop.sh`** (respecting the same `VLLM_CONTAINER_NAME`/`VLLM_PORT`). If a port stays stuck, see [Rootless vs rootful](#rootless-vs-rootful-why-the-port-can-stay-busy).

Flags:

- `./start.sh --force` — free a stuck port (kill a leaked container-runtime listener) before starting.
- `./start.sh --pull-only` — download the model into the cache, then exit without serving. This is exactly what `./deploy.sh pull` calls per model.

The recipes below give explicit, copy-pasteable env blocks for each model size. Any of them can equally become a `deploy.conf` line.

---

## Serving for Hermes Agent (or any tool-calling agent)

Hermes requires a small-dense 64k profile (for example `HF_MODEL_ID=Qwen/Qwen3-8B`). Two requirements drive that profile:

- **Context >= 64k.** Hermes Agent rejects any model reporting less than **64,000 tokens** at startup. Qwen3-8B's native window is `40960`, so `start.sh` extends it to `65536` via YaRN (`VLLM_ROPE_SCALING`). Verify with `/v1/models` → `max_model_len: 65536`.
- **Tool calling flags.** vLLM only emits structured tool calls with `--enable-auto-tool-choice --tool-call-parser hermes`; otherwise tool calls come back as plain text. `start.sh` sets both by default.

### Point Hermes at this server

Run the Hermes setup wizard (`hermes setup`, or `sh /home/aibox/hermes-deploy/run-hermes.sh setup`) and use:

| Hermes `model` setting | Value |
|------------------------|-------|
| Provider | Custom endpoint (self-hosted / vLLM) |
| `base_url` | `http://127.0.0.1:8000/v1` (or `http://<HOST_IP>:8000/v1`) |
| `api_key` | any non-empty string (vLLM does not check it) |
| `default` (model name) | `Qwen3-8B` (matches `--served-model-name`) |
| `context_length` | `65536` |
| **`max_tokens`** | `8192` |

**`max_tokens` is required.** Without it Hermes sends `max_tokens == context_length` (65536), leaving no room for input tokens, and vLLM returns `HTTP 400: 'max_tokens' ... is too large`. `max_tokens` caps *output only*; `context_length` is the total window. See [10-hermes/README.md](../10-hermes/README.md).

---

## Recipes by model size

Use **one command block** that matches your model. The API model name is the last segment of `HF_MODEL_ID` (e.g. `Qwen3-8B`, `Qwen3.5-35B-A3B`). Set the same name in `measurement.sh` via `MODEL=`.

Each block runs standalone via `./start.sh`. To make one a managed model, drop the same `KEY=VALUE` overrides onto a `deploy.conf` line (with a unique `name` and `VLLM_PORT`) — see [Configuring models](#configuring-models--deployconf).

### Qwen3-8B (dense, single Arc), 64k context

Fits in FP16 on one GPU without quantization. Use this profile explicitly for Hermes-ready 64k context.

```bash
HF_MODEL_ID=Qwen/Qwen3-8B \
VLLM_QUANTIZATION= \
VLLM_DTYPE=float16 \
VLLM_MAX_MODEL_LEN=65536 \
VLLM_GPU_MEMORY_UTILIZATION=0.95 \
VLLM_TENSOR_PARALLEL_SIZE=1 \
VLLM_ROPE_SCALING='{"rope_type":"yarn","factor":1.6,"original_max_position_embeddings":40960}' \
./start.sh
```

| Variable | Value | Why |
|----------|--------|-----|
| `HF_MODEL_ID` | `Qwen/Qwen3-8B` | Model to download/serve |
| `VLLM_QUANTIZATION` | *(empty)* | No online quant needed at 8B |
| `VLLM_DTYPE` | `float16` | Full-precision weights |
| `VLLM_MAX_MODEL_LEN` | `65536` | 64k window (meets Hermes' minimum) |
| `VLLM_GPU_MEMORY_UTILIZATION` | `0.95` | Squeeze the large KV cache onto one card |
| `VLLM_ROPE_SCALING` | YaRN JSON | Extend native `40960` → `65536`; injected via `--hf-overrides` |
| `VLLM_TENSOR_PARALLEL_SIZE` | `1` | One GPU |

Levers if the 64k KV cache OOMs at the end of load, or you don't need long context:

```bash
# Halve weights with online FP8 to free VRAM for the KV cache:
HF_MODEL_ID=Qwen/Qwen3-8B VLLM_QUANTIZATION=fp8 ./start.sh

# Or drop back to the native window (no YaRN) — note this is < 64k, so NOT valid for Hermes:
HF_MODEL_ID=Qwen/Qwen3-8B VLLM_MAX_MODEL_LEN=40960 VLLM_ROPE_SCALING= ./start.sh
```

---

### Do **not** use `Qwen/Qwen3.5-35B-A3B-FP8` on Intel XPU

Hugging Face **pre-quantized FP8** checkpoints (`*-FP8`) are **not supported** for Qwen3.5 **MoE** on this stack. vLLM fails during layer init with:

```text
AssertionError: assert not quant_config.is_checkpoint_fp8_serialized
```

Intel XPU MoE only implements **online FP8** from full BF16/FP16 weights (`--quantization fp8`), not serialized FP8 safetensors. `start.sh` blocks `*-FP8` model ids unless you set `VLLM_ALLOW_PREQUANT_FP8=1`.

---

### Qwen3.5-35B-A3B (MoE, single Arc ~32 GiB) — highest quality (`sym_int4`)

Best quality on one GPU, but only ~8k context (too small for Hermes). Selected automatically when `HF_MODEL_ID` matches the 35B MoE. Online FP8 from BF16 on one card often OOMs; Intel’s fit-for-one-GPU path is **online `sym_int4`**.

```bash
# Run the default 35B MoE profile explicitly:
HF_MODEL_ID=Qwen/Qwen3.6-35B-A3B \
VLLM_QUANTIZATION=sym_int4 \
VLLM_OFFLOAD_WEIGHTS_BEFORE_QUANT=1 \
VLLM_DTYPE=float16 \
VLLM_GPU_MEMORY_UTILIZATION=0.90 \
VLLM_TENSOR_PARALLEL_SIZE=1 \
VLLM_MAX_MODEL_LEN=8192 \
VLLM_PREFIX_CACHING=0 \
./start.sh
```

| Variable | Default (35B MoE, 1 GPU) | Why |
|----------|---------------------------|-----|
| `VLLM_QUANTIZATION` | `sym_int4` | Fits ~32 GiB VRAM |
| `VLLM_OFFLOAD_WEIGHTS_BEFORE_QUANT` | `1` | Host RAM during quant load |
| `VLLM_MAX_MODEL_LEN` | `8192` | Leaves headroom for KV cache (lower to `4096` if OOM) |
| `VLLM_PREFIX_CACHING` | `0` | Saves VRAM |

`start.sh` sets `VLLM_QUANTIZE_Q40_LIB` inside the container for `sym_int4`.

---

### Qwen3.5-35B-A3B (MoE, full BF16 + online FP8, single Arc) — optional

**Not the default.** Often **OOMs on ~32 GiB XPU** after all shards load. Prefer the default **`sym_int4`** recipe or **two GPUs** below.

```bash
HF_MODEL_ID=Qwen/Qwen3.5-35B-A3B \
VLLM_QUANTIZATION=fp8 \
VLLM_OFFLOAD_WEIGHTS_BEFORE_QUANT=1 \
VLLM_DTYPE=float16 \
VLLM_GPU_MEMORY_UTILIZATION=0.82 \
VLLM_TENSOR_PARALLEL_SIZE=1 \
VLLM_MAX_MODEL_LEN=4096 \
VLLM_MAX_NUM_BATCHED_TOKENS=2048 \
VLLM_BLOCK_SIZE=64 \
VLLM_ENFORCE_EAGER=1 \
VLLM_CPU_OFFLOAD_GB=0 \
VLLM_PREFIX_CACHING=0 \
./start.sh
```

| Variable | Value | Why |
|----------|--------|-----|
| `VLLM_QUANTIZATION` | `fp8` | Shrink weights for one GPU |
| `VLLM_OFFLOAD_WEIGHTS_BEFORE_QUANT` | `1` | CPU RAM during online quant |
| `VLLM_MAX_MODEL_LEN` | `4096` | Less KV reservation (may still OOM on 32 GiB) |
| `VLLM_CPU_OFFLOAD_GB` | `0` | **Do not** use vLLM CPU offload on this stack |

If you still see **XPU OOM** at end of load, try **`VLLM_TENSOR_PARALLEL_SIZE=2`** or lower `VLLM_MAX_MODEL_LEN`.

---

### Qwen3.5-35B-A3B (MoE, two Arc GPUs)

Intel’s reference uses **tensor parallel = 2** across two cards.

```bash
HF_MODEL_ID=Qwen/Qwen3.5-35B-A3B \
VLLM_QUANTIZATION=fp8 \
VLLM_OFFLOAD_WEIGHTS_BEFORE_QUANT=1 \
VLLM_DTYPE=float16 \
VLLM_GPU_MEMORY_UTILIZATION=0.90 \
VLLM_TENSOR_PARALLEL_SIZE=2 \
ZE_AFFINITY_MASK=0,1 \
VLLM_MAX_MODEL_LEN=16384 \
VLLM_MAX_NUM_BATCHED_TOKENS=8192 \
VLLM_BLOCK_SIZE=64 \
VLLM_ENFORCE_EAGER=1 \
./start.sh
```

Set `VLLM_TENSOR_PARALLEL_SIZE` to however many GPUs you want vLLM to split across. Set `ZE_AFFINITY_MASK` only if you want to limit the container to specific GPU indices; otherwise leave it unset and the default visible GPU set is used. For example:

- `VLLM_TENSOR_PARALLEL_SIZE=2 ZE_AFFINITY_MASK=0,1` uses GPUs 0 and 1.
- `VLLM_TENSOR_PARALLEL_SIZE=3 ZE_AFFINITY_MASK=0,1,2` uses GPUs 0, 1, and 2.
- `VLLM_TENSOR_PARALLEL_SIZE=2` with no `ZE_AFFINITY_MASK` uses any two GPUs from the default visible set.

When `VLLM_TENSOR_PARALLEL_SIZE>1`, `start.sh` runs **`check_p2p_support.sh`** to detect P2P capability (it tests GPU peer-to-peer via `ze_peer` between the selected GPUs). Based on the result:

- **P2P supported:** No hardware profile is applied; CCL uses the optimized peer-to-peer path.
- **P2P not supported:** The `non-P2P` hardware profile is automatically applied, which sets these CCL thresholds:
  ```bash
  CCL_SYCL_ALLREDUCE_SIMPLE_THRESHOLD=4294967296 \
  CCL_SYCL_REDUCE_SCATTER_SIMPLE_THRESHOLD=4294967296 \
  CCL_SYCL_ALLGATHERV_SIMPLE_THRESHOLD=4294967296 \
  CCL_SYCL_ALLTOALL_TMP_BUF=1
  ```
  These force CCL to use a safer collective communication path that does not rely on P2P.

You can see the P2P detection output in the `start.sh` startup logs. To skip auto-detection and force a specific profile, set `VLLM_HW_PROFILE` explicitly.

| Variable | Value | Why |
|----------|--------|-----|
| `VLLM_TENSOR_PARALLEL_SIZE` | `2` | Split model across 2 XPUs |
| `ZE_AFFINITY_MASK` | `0,1` | Bind to first two Arc devices |
| `CCL_SYCL_*` fallback block | set only when P2P is unavailable | Forces the safer collective path on systems without GPU peer-to-peer |
| `VLLM_MAX_MODEL_LEN` | higher (e.g. `16384`–`40000`) | More KV cache possible with 2 GPUs |

Adjust `ZE_AFFINITY_MASK` to match your `renderD*` / GPU indices, and keep its GPU count aligned with `VLLM_TENSOR_PARALLEL_SIZE`.

---

### Other sizes (14B / 32B dense, 30B-A3B MoE)

Use the **closest recipe** and tune VRAM:

| Approx. size | Starting point |
|--------------|----------------|
| ≤ 8B dense | 8B recipe, no quant |
| 14B–32B dense | 8B recipe; add `VLLM_QUANTIZATION=fp8` if OOM |
| 30B-A3B / 35B-A3B MoE | 35B recipe; `tp=1` or `tp=2` |
| 122B-A10B MoE | Intel docs: FP8, often `tp≥2`, newer image tag |

Always set `HF_MODEL_ID` to the full Hugging Face id (e.g. `Qwen/Qwen3-14B`).

---

## Environment reference

All variables are optional unless noted. Export them **before** `./start.sh`.

### Model and cache

| Variable | Default | Description |
|----------|---------|-------------|
| `HF_MODEL_ID` | `Qwen/Qwen3.6-35B-A3B` | Hugging Face model id |
| `HF_GGUF_FILE` | *(unset)* | If set, download/serve a single `.gguf` file instead of full safetensors |
| `HF_MODEL_CACHE_ROOT` | `/home/aibox/models/huggingface` | Host directory mounted at `/models` in the container |
| `HF_TOKEN` | *(unset)* | Token for gated downloads (first run) |

Cache path: `$HF_MODEL_CACHE_ROOT/$(basename "$HF_MODEL_ID")`.

### Container and image

| Variable | Default | Description |
|----------|---------|-------------|
| `VLLM_IMAGE` | `intel/llm-scaler-vllm:latest` | Docker image (loaded locally, never pulled) |
| `VLLM_CONTAINER_NAME` | `vllm` | Container name |
| `VLLM_PORT` | `8000` | Host port → API `8000` |
| `VLLM_IPC` | `host` | `host` → `--ipc=host`; else use `VLLM_SHM_SIZE` (default `16g`) |
| `VLLM_PODMAN_NETWORK` | *(auto)* | Podman only: network mode for `docker run` (download + serve). If unset, uses `slirp4netns` when the `pasta` binary is missing; set to `pasta`, `slirp4netns`, or empty to skip extra flags |
| `VLLM_LD_LIBRARY_PATH` | `/opt/intel/oneapi/ccl/latest/lib:/opt/intel/oneapi/2025.3/lib` | Value used when injecting `LD_LIBRARY_PATH` into container |
| `VLLM_SET_LD_LIBRARY_PATH` | `auto` | `auto`: disable for scaler images, enable for regular vllm images; `1` force on; `0` force off |

### Memory and quantization (XPU)

| Variable | Default | Description |
|----------|---------|-------------|
| `VLLM_QUANTIZATION` | `sym_int4` for 35B MoE (1 GPU) | Online quant: `sym_int4`, `fp8`, etc. Set **empty** for no quant |
| `VLLM_OFFLOAD_WEIGHTS_BEFORE_QUANT` | `1` | Use host RAM during FP8/INT4 load (only if quant enabled) |
| `VLLM_GPU_MEMORY_UTILIZATION` | `0.90` for TP×PP=1; `0.75` for TP×PP≥2 | Fraction of XPU memory for weights + KV cache. Auto-selected after TP detection; set explicitly to override |
| `VLLM_XPU_SMI` | `xpu-smi` | Command used by `detect_vram_xpu_smi.sh` to read `memory.total` passively |
| `VLLM_VRAM_MIB` | `32768` | Per-GPU fallback used when `xpu-smi --display=MEMORY` is unavailable or cannot be parsed |
| `VLLM_CPU_OFFLOAD_GB` | `auto` | vLLM `--cpu-offload-gb` (per GPU). **Auto-computed on discrete GPUs only**: `0` when the model fits VRAM; otherwise the per-GPU overflow (after the TP split) is offloaded to host RAM. Integrated GPUs never auto-offload (shared memory). Set an explicit value (including `0`) to override; still **experimental for Qwen3.5 MoE on XPU** |
| `VLLM_CPU_OFFLOAD_AUTO` | `1` | Set `0` to disable the auto-offload calc and keep `VLLM_CPU_OFFLOAD_GB=0` unless you set it explicitly |
| `VLLM_TENSOR_PARALLEL_SIZE` | `1` | Number of XPUs (`--tensor-parallel-size`) |
| `VLLM_PIPELINE_PARALLEL_SIZE` | *(unset)* | When set, use `--pipeline-parallel-size` instead of tensor parallelism; set `VLLM_TENSOR_PARALLEL_SIZE` to the same GPU count for sizing and detection |
| `VLLM_HW_PROFILE` | *(unset)* | Hardware profile from `hw-profiles.conf`. If unset and `VLLM_TENSOR_PARALLEL_SIZE>1`, `start.sh` auto-detects P2P capability and selects a profile accordingly |
| `ZE_AFFINITY_MASK` | *(unset)* | Optional GPU pinning mask; leave unset to use the default visible GPU set |
| `CCL_SYCL_ALLREDUCE_SIMPLE_THRESHOLD` | *(profile/env)* | Applied by `non-P2P` profile when P2P is not detected (TP>1); set explicitly to override |
| `CCL_SYCL_REDUCE_SCATTER_SIMPLE_THRESHOLD` | *(profile/env)* | Applied by `non-P2P` profile when P2P is not detected (TP>1); set explicitly to override |
| `CCL_SYCL_ALLGATHERV_SIMPLE_THRESHOLD` | *(profile/env)* | Applied by `non-P2P` profile when P2P is not detected (TP>1); set explicitly to override |
| `CCL_SYCL_ALLTOALL_TMP_BUF` | *(profile/env)* | Applied by `non-P2P` profile when P2P is not detected (TP>1); set explicitly to override |

### vLLM serve tuning

| Variable | Default | Description |
|----------|---------|-------------|
| `VLLM_DTYPE` | `float16` | `float16`, `bfloat16`, etc. |
| `VLLM_MAX_MODEL_LEN` | `8192` (large MoE) / `65536` (small dense) | Max context length; profile-dependent |
| `VLLM_MAX_NUM_BATCHED_TOKENS` | `2048` (large MoE) / `8192` (others) | Chunked prefill batch cap |
| `VLLM_BLOCK_SIZE` | `64` | KV block size |
| `VLLM_ENFORCE_EAGER` | `1` | `1` → `--enforce-eager`; `0` to disable |
| `VLLM_PREFIX_CACHING` | `1` or profile | `0` → `--no-enable-prefix-caching` (large MoE / tight VRAM) |
| `VLLM_DISABLE_SLIDING_WINDOW` | `0` | `1` → `--disable-sliding-window` |
| `VLLM_ROPE_SCALING` | YaRN JSON (small dense profile) | rope_scaling dict injected via `--hf-overrides`; set empty to disable |
| `VLLM_ENABLE_AUTO_TOOL_CHOICE` | `1` | `1` → `--enable-auto-tool-choice` (needed by agents); `0` to disable |
| `VLLM_TOOL_CALL_PARSER` | `hermes` | `--tool-call-parser` value (e.g. `hermes`, `llama3_json`, `mistral`) |
| `VLLM_EXTRA_ARGS` | *(unset)* | Extra flags passed to `vllm serve` (shell word-split), e.g. `--reasoning-parser qwen3` |

### Intel worker env (set inside container by script)

| Variable | Default | Description |
|----------|---------|-------------|
| `VLLM_ALLOW_LONG_MAX_MODEL_LEN` | `1` | Allow long `max_model_len` when supported |
| `VLLM_WORKER_MULTIPROC_METHOD` | `spawn` | Multiprocessing start method |

`VLLM_TARGET_DEVICE=xpu` is always set by the script.

`start.sh` picks defaults from the model id: **small dense** (`8B/7B/2B/0.6B`) gets fp16 + 64k YaRN, **large MoE** (`35B/30B-A3B/122B`) gets `sym_int4` at ~8k, and `*-FP8` ids are blocked (see above). Current script default model id is `Qwen/Qwen3.6-35B-A3B`. Export a variable before `./start.sh` to override any of it.

---

## Why not `--cpu-offload-gb` for 35B on XPU?

Generic vLLM **CPU weight offload** (`VLLM_CPU_OFFLOAD_GB` / `--cpu-offload-gb`) targets a different path than Intel’s Arc stack. For **Qwen3.5 MoE** on XPU it often fails with **engine core initialization failed** before loading finishes.

The supported way to use **both host RAM and GPU** here is:

1. **`--quantization fp8`** (or INT4) so weights fit on XPU at inference time  
2. **`VLLM_OFFLOAD_WEIGHTS_BEFORE_QUANT=1`** so **CPU RAM** is used while shards are loaded and quantized  

That is what the default `start.sh` settings implement for the 35B model.

**Auto CPU offload.** `start.sh` auto-computes `VLLM_CPU_OFFLOAD_GB` from detected VRAM and model size, but only on **discrete** GPUs and only when the model does not fit even after the tensor-parallel split — then it offloads just the per-GPU overflow into host RAM. On an **integrated GPU** (like the Arc B390 iGPU here) it stays `0`, because the "VRAM" is already shared system RAM so offload would add overhead for no capacity gain (and is flaky on XPU MoE). It is fully overridable: set `VLLM_CPU_OFFLOAD_GB` explicitly (including `0`) to pin it, or `VLLM_CPU_OFFLOAD_AUTO=0` to turn the auto calc off entirely. For the 35B MoE, prefer multi-GPU TP or the pre-quantized OVMS path over relying on offload.

---

## Operations

**Status of all configured models**

```bash
./deploy.sh status
```

**Logs**

```bash
./deploy.sh logs <name>       # e.g. ./deploy.sh logs gemma4-e4b
docker logs -f <container>    # equivalent; container == the model name
```

**Health / model list**

```bash
no_proxy=127.0.0.1 curl -s http://127.0.0.1:8001/v1/models | python3 -m json.tool
```

**Stop a model**

```bash
./deploy.sh down              # stop all configured models
./deploy.sh down gemma4-e4b   # stop just one

# Or drop to stop.sh directly (respects VLLM_CONTAINER_NAME / VLLM_PORT):
./stop.sh                     # stop + rm of $VLLM_CONTAINER_NAME (default: vllm); cache untouched
./stop.sh --force             # also kill a leaked runtime process still holding the port
```

`deploy.sh down` calls `stop.sh` per model. `stop.sh` removes the container from
**both** container stores (see below), then **verifies port `$VLLM_PORT` was
actually released**. It exits non-zero and names the process still holding the
port instead of reporting a success that did not happen. `start.sh` runs the
same cleanup as a preflight and refuses to launch (rather than failing on the
bind) if the port cannot be freed.

### Rootless vs rootful: why the port can stay busy

On hosts where `docker` is a **Podman** shim, Podman keeps two *independent*
container stores: one for your user (rootless) and one for root (rootful). A
`vllm` container started with `sudo` is **invisible to `docker ps` as your user**
but still holds the published port. The old scripts only looked at the rootless
store, so `./stop.sh` printed `vllm stopped` while a root-owned container kept
port 8000, and the next `./start.sh` failed with:

```
Error: rootlessport listen tcp 0.0.0.0:8000: bind: address already in use
```

Both scripts now check the root store too, via **passwordless `sudo` only** — if
`sudo -n` needs a password they say so and tell you to run `sudo ./stop.sh`.
`--force` kills a leaked listener only when it is a container-runtime process
(`conmon`, `rootlessport`, `pasta`, `slirp4netns`, `docker-proxy`); anything else
is reported and left alone.

**Benchmark** (after the server is ready; `MODEL` must match `--served-model-name`):

```bash
MODEL=Qwen3.6-35B-A3B RUNS=3 ./measurement.sh
```

**Monitor GPU utilization in real-time**

Use this tutorial to watch GPU utilization spike while the model is processing requests — useful to confirm the XPU is active and to spot memory or compute bottlenecks.

**Step 1 — Find out how many devices are present**

```bash
xpu-smi discovery
```

Note the device indices listed (typically `0` for one GPU, `0` and `1` for two). Adjust the loop below to match.

**Step 2 — Start the live monitor in a dedicated terminal**

Open a terminal and run the loop below. It prints a timestamped line every second with the GPU utilization percentage of each device. Edit `for d in 0 1` to match your actual device indices (e.g. `for d in 0` for a single GPU):

```bash
while true; do
    printf "%(%H:%M:%S)T  " -1
    for d in 0 1; do
        util=$(xpu-smi stats -d "$d" | awk -F"|" '/GPU Utilization/{gsub(/ /,"",$3); print $3}')
        printf "GPU%d: %3s%%  " "$d" "$util"
    done
    echo
    sleep 1
done
```

Example output while idle:

```
14:02:01  GPU0:   2%  GPU1:   1%
14:02:02  GPU0:   2%  GPU1:   1%
```

**Step 3 — Generate load from a second terminal**

Open a second terminal and send a request to the model (or start [Hermes](../10-hermes) and ask it a question). For example:

```bash
curl -s http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "Qwen3-8B",
    "messages": [{"role": "user", "content": "Explain quantum entanglement in detail."}],
    "max_tokens": 512,
    "temperature": 0
  }' | python3 -m json.tool
```

**Step 4 — Expected result**

Switch back to the monitor terminal. While tokens are being generated you should see GPU utilization climb — typically **40–95 %** on the active card(s):

```
14:02:15  GPU0:  78%  GPU1:   1%
14:02:16  GPU0:  91%  GPU1:   2%
14:02:17  GPU0:  85%  GPU1:   1%
```

After the response completes, utilization returns to idle levels. If it stays at 0 % the request did not reach the XPU (check `docker logs vllm`).

---

**Quick tokens/sec measurement** (single request, no extra tooling needed):

Set `TOKENS` to the number of output tokens you want generated, replace the model name if needed, then run:

```bash
TOKENS=1000

TIME=$(curl -s -o /dev/null \
  -w "%{time_total}" \
  http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d "{
    \"model\":\"Qwen3-8B\",
    \"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],
    \"max_tokens\":$TOKENS,
    \"temperature\":0
  }")

echo "Time: $TIME s"
echo "Tokens/sec: $(awk "BEGIN {print $TOKENS/$TIME}")"
```

This measures **end-to-end wall time** for the full response, then divides by `TOKENS` to get a rough generation throughput. For the 35B MoE substitute `\"model\":\"Qwen3.5-35B-A3B\"`. Note: the first request after startup may be slower due to warm-up; run it twice and use the second result for a fairer number.

---

## Troubleshooting

| Symptom | Things to try |
|---------|----------------|
| `Engine core initialization failed` | Remove `VLLM_CPU_OFFLOAD_GB`; use FP8 recipe for 35B; check `docker logs` lines *above* the RuntimeError |
| Stuck at `Loading safetensors checkpoint shards` | Normal for first FP8 load; wait until 14/14 completes |
| OOM on GPU at end of load (`~30 GiB allocated`, +1 GiB fails) — traceback ends in KV-cache/profiling, *after* the `Available KV cache memory` line | KV cache too big for the VRAM. Default is already `sym_int4`; lower `VLLM_MAX_MODEL_LEN` (e.g. `8192`/`4096`), `VLLM_GPU_MEMORY_UTILIZATION`, or use **`VLLM_TENSOR_PARALLEL_SIZE=2`** on multi-GPU. See [Single-GPU / low-VRAM overrides](#single-gpu--low-vram-overrides) |
| `RuntimeError: level_zero backend failed with error: 39 (UR_RESULT_ERROR_OUT_OF_DEVICE_MEMORY)` / `20 (UR_RESULT_ERROR_DEVICE_LOST)` **during weight load** (traceback in `sym_int4.py` `process_weights_after_loading` / `_quantize_moe_int4_side_inplace`, *before* any `Available KV cache memory` line), then `Engine core initialization failed` and a restart loop | The model + **online sym_int4 quantization working set** does not fit in device memory. This is a capacity problem, **not** a context one — lowering `VLLM_MAX_MODEL_LEN` does **not** help (the 35B MoE OOMs identically at 65536 and 8192). Use **`VLLM_TENSOR_PARALLEL_SIZE=2`** across ≥2 GPUs, free host RAM (the fp16 checkpoint is staged in RAM before quant), or run a smaller model. On a single low-VRAM GPU the 35B MoE may not fit at all. See [Single-GPU / low-VRAM overrides](#single-gpu--low-vram-overrides) |
| `AssertionError` / `checkpoint_fp8_serialized` | Do not use HF `*-FP8` MoE checkpoints on XPU; use full `Qwen3.5-35B-A3B` + online quant |
| OOM on GPU during inference | Lower `VLLM_MAX_MODEL_LEN`, `VLLM_GPU_MEMORY_UTILIZATION`, or `VLLM_PREFIX_CACHING=0` |
| OOM on host during load | `VLLM_OFFLOAD_WEIGHTS_BEFORE_QUANT=0` (Intel doc tradeoff) or more free RAM |
| Download fails | Set `HF_TOKEN` for gated models; ensure network on first run (download container only). If you see `Local entry not found` / `Name or service not known`, see [Bypassing HTTP proxy for downloads](#bypassing-http-proxy-for-downloads) |
| Image not found | Place `llm-scaler-vllm.tar` here or `docker load -i ...` |
| `bind: address already in use` after `./stop.sh` | A container in the *other* Podman store (usually root) holds the port. Run `./stop.sh` (now checks both), then `sudo ./stop.sh --force` if it persists. See [Rootless vs rootful](#rootless-vs-rootful-why-the-port-can-stay-busy) |
| `docker ps` shows nothing but the port is busy | Same rootless/rootful split — check with `sudo docker ps -a` |
| `could not find pasta` / `network namespace can't be configured` | Podman expects the **passt** package (`pasta` in `$PATH`). `start.sh` auto-falls back to `--network slirp4netns` when `slirp4netns` is installed; or `apt install passt` / `dnf install passt`. Override with `VLLM_PODMAN_NETWORK=slirp4netns` |
| Server never answers `/v1/models`, log stops after `Loading weights took ...` | Not hung: `sym_int4`/fp8 **online quantization** of a 67 GiB MoE checkpoint runs on CPU for many minutes. Confirm progress with `ps -o %cpu,rss -p $(pgrep -f VLLM::EngineCore)` — high CPU means it is working |
| Log stops at `Encoder cache will be initialized ... profiled with N video items` and the API never comes up (looks like a permanent hang) | Multimodal (e.g. Gemma) **encoder memory profiling** (a dummy image/video forward) can make engine init exit *before* the API binds on some XPU/kernel combos; `--restart unless-stopped` then restarts it, so each ~20+ min load repeats and stalls at this line. Check `docker inspect <name> --format '{{.RestartCount}}'` — a rising count confirms the loop. Fix: add `VLLM_EXTRA_ARGS=--skip-mm-profiling` to that model's line in `deploy.conf` (skips only the profiling step, not multimodal capability). See [Single-GPU / low-VRAM overrides](#single-gpu--low-vram-overrides) |

### Single-GPU / low-VRAM overrides

The defaults in [`deploy.conf`](deploy.conf) target a **dual-GPU** host: the 35B MoE (`qwen3.6-35b-a3b`) is meant to be split across two Arc-class GPUs. `deploy.conf` is the intended place to adapt for other hardware — `start.sh` is left generic on purpose. Which knob you need depends on **where** the crash happens, so read the traceback in `docker logs <name>` before changing anything.

**Gemma (or other multimodal) restart-loops at the encoder-cache profiling line** — skip the multimodal memory profiling:

```
model gemma4-e4b  HF_MODEL_ID=google/gemma-4-E4B-it VLLM_PORT=8001 VLLM_QUANTIZATION= VLLM_TENSOR_PARALLEL_SIZE=1 VLLM_TOOL_CALL_PARSER=gemma4 VLLM_EXTRA_ARGS=--skip-mm-profiling
```

**35B MoE OOMs at the *end* of load** (after the `Available KV cache memory` line) — the KV cache is too big; cap the context window:

```
model qwen3.6-35b-a3b  HF_MODEL_ID=Qwen/Qwen3.6-35B-A3B  VLLM_PORT=8000 VLLM_TENSOR_PARALLEL_SIZE=1 VLLM_TOOL_CALL_PARSER=qwen3_coder VLLM_MAX_MODEL_LEN=8192
```

Lower `VLLM_MAX_MODEL_LEN` further (e.g. `4096`) if 8192 still OOMs at that stage.

**35B MoE OOMs *during* weight load** (`UR_RESULT_ERROR_OUT_OF_DEVICE_MEMORY` with the traceback in `sym_int4.py` `_quantize_moe_int4_side_inplace`, *before* any `Available KV cache memory` line) — this is a **capacity** limit, not a context one. Lowering `VLLM_MAX_MODEL_LEN` will **not** help: the online sym_int4 quantization of the MoE experts needs more device memory than a single low-VRAM GPU has (verified: the 35B OOMs identically at 65536 and 8192). Your options:

- Split across **≥2 GPUs**: `VLLM_TENSOR_PARALLEL_SIZE=2` (and expose both, e.g. `ZE_AFFINITY_MASK=0,1`) — this is what the shipped default assumes.
- Ensure plenty of **free host RAM** — the ~67 GiB fp16 checkpoint is staged in RAM before quantization.
- Run a **smaller model** that fits. On a single iGPU / low-VRAM card the 35B MoE may not fit at all.

To test any of these without editing `deploy.conf`, pass the variables as a one-off — they flow through `deploy.sh` into `start.sh`:

```bash
VLLM_EXTRA_ARGS=--skip-mm-profiling ./deploy.sh up gemma4-e4b
VLLM_MAX_MODEL_LEN=8192 ./deploy.sh up qwen3.6-35b-a3b   # only helps KV-stage OOM, not the quant-stage OOM
```

### Bypassing HTTP proxy for downloads

The first-time Hugging Face download runs a short-lived container (`hf download` in `start.sh`). That container **inherits** `http_proxy`, `https_proxy`, and related variables from your shell and from system-wide settings (e.g. `/etc/environment` on Intel-managed hosts). **`start.sh` does not clear them** — many sites require the corporate proxy to reach the Hub.

Some machines sit on a **direct outbound** subnet: they reach the internet without a proxy, but still inherit proxy variables from the image of a standard install. If the proxy hostname is unreachable from that subnet, the download fails with errors such as:

- `Error: Local entry not found`
- `[Errno -2] Name or service not known`

**What to do (direct-access host, proxy must be bypassed for this run only):**

Unset proxy in the same shell before `pull` or `up`, then run as usual:

```bash
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY all_proxy
export HF_TOKEN=hf_...   # if the model is gated

./deploy.sh pull gemma4-e4b
# or
./deploy.sh up gemma4-e4b
```

One-shot without changing your shell:

```bash
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
    -u ALL_PROXY -u all_proxy \
    HF_TOKEN=hf_... ./deploy.sh up gemma4-e4b
```

After weights are cached, the serve container runs with `HF_HUB_OFFLINE=1` and does not need Hub access or proxy tuning for normal operation.

**What to do (proxy required):** leave `http_proxy` / `https_proxy` set as your site expects; ensure the proxy hostname resolves and allows `huggingface.co`. Use `HF_TOKEN` for gated models.

---

## OpenVINO Model Server (OVMS) alternative

Some models cannot be served by the vLLM path on a single low-VRAM GPU. The 35B
MoE (`Qwen3.6-35B-A3B`), for example, OOMs during vLLM's **online** `sym_int4`
quantization: the fp16 experts are quantized on the device at load time, and
that transient working set exceeds the GPU regardless of context length (it
fails identically at 65536 and 8192 — see [Troubleshooting](#troubleshooting)).

**OVMS sidesteps this by serving weights that are already quantized on disk.**
It runs [OpenVINO Model Server](https://github.com/openvinotoolkit/model_server)
and loads **pre-converted OpenVINO IR** (INT4/INT8) pulled straight from the
Hugging Face [OpenVINO/ collection](https://huggingface.co/collections/OpenVINO/llm)
— there is no local conversion and no online-quant memory spike.

> **Drive it from the top-level orchestrator.** `install.sh` is backend-aware:
> `./install.sh agent setup --ovms` (or `--backend ovms`) runs the whole
> deploy → readiness → Hermes-wiring flow against OVMS instead of vLLM, and
> `./install.sh inference --ovms <pull|up|down|status|logs>` targets this stack.
> vLLM is the default on discrete GPUs; OVMS is auto-selected on iGPU-only hosts.

This is a **separate, parallel stack** that mirrors the vLLM scripts one-for-one,
so the command surface is identical:

| vLLM | OVMS | Purpose |
|------|------|---------|
| `deploy.sh` | `deploy-ovms.sh` | Primary entrypoint: `pull` / `up` / `down` / `status` / `logs`, one active model at a time |
| `deploy.conf` | `deploy-ovms.conf` | Model registry — one `model <name> KEY=VALUE...` line per model |
| `start.sh` | `start-ovms.sh` | Pull IR once into the cache + serve; `--pull-only`, `--force` |
| `stop.sh` | `stop-ovms.sh` | Stop/remove the container (keeps the cache); verify port freed |
| `vllm-common.sh` | *(shared)* | The OVMS scripts reuse the same rootless/rootful port-cleanup helpers |

### Quick start

```bash
cd 02-local-inferencing
chmod +x deploy-ovms.sh start-ovms.sh stop-ovms.sh

./deploy-ovms.sh                          # show configured OVMS models + state
./deploy-ovms.sh pull qwen3.6-35b-a3b-int4  # DEFAULT: download the 35B MoE INT4 IR (~20 GB)
./deploy-ovms.sh up   qwen3.6-35b-a3b-int4  # serve it (port 8100)
./deploy-ovms.sh status                   # wait until it shows ready(AVAILABLE)
```

The default `qwen3.6-35b-a3b-int4` is `OpenVINO/Qwen3.6-35B-A3B-int4-ov` — a
**public** MoE on HF (~20 GB INT4, ~3B active params), so it pulls with no
`HF_TOKEN`. It is an ideal fit for a memory-rich Intel client iGPU (e.g. Arc
B390): large capacity, few active params, so it stays fast.

OVMS exposes an **OpenAI-compatible** API, but on **different paths** than vLLM —
chat/completions live under `/v3`, and model readiness is on `/v1/config`. The
served model name is the `OVMS_MODEL_ID` string (check `/v1/config` for the exact
name):

```bash
# readiness (look for "state": "AVAILABLE") — also shows the served model name
no_proxy=127.0.0.1 curl -s http://127.0.0.1:8100/v1/config | python3 -m json.tool

# chat (default 35B MoE on port 8100)
no_proxy=127.0.0.1 curl -s http://127.0.0.1:8100/v3/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"OpenVINO/Qwen3.6-35B-A3B-int4-ov","messages":[{"role":"user","content":"Hello in one sentence."}],"max_tokens":64}' \
  | python3 -m json.tool
```

### The big-model payoff

The 35B MoE that OOMs on vLLM runs on OVMS from pre-converted INT4 IR. The
`qwen3.6-35b-a3b-int4` entry in `deploy-ovms.conf` mirrors this proven serve
command:

```bash
docker run -d --name ovms --restart unless-stopped \
  --user "$(id -u):$(id -g)" \
  --device /dev/dri \
  --group-add "$(stat -c '%g' /dev/dri/render* | head -n 1)" \
  -p 127.0.0.1:8100:8000 \
  -v "$HOME/models/ovms:/models:rw" \
  openvino/model_server:2026.4.1-gpu \
  --source_model OpenVINO/Qwen3.6-35B-A3B-int4-ov \
  --model_repository_path /models \
  --task text_generation \
  --rest_port 8000 \
  --target_device GPU \
  --tool_parser qwen3coder --reasoning_parser qwen3 --max_num_batched_tokens 4096
```

### Configuring models — `deploy-ovms.conf`

One `model` line per model; keys are `OVMS_*` env vars passed straight to
`start-ovms.sh`. `OVMS_MODEL_ID` must point at a **pre-converted OpenVINO IR**
repo (a `*-ov` repo) — either a HF id to pull, or the name of a dir you have
already placed under `OVMS_MODEL_REPO_ROOT`:

```bash
#     name                  env vars passed to start-ovms.sh
model qwen3.6-35b-a3b-int4  OVMS_MODEL_ID=OpenVINO/Qwen3.6-35B-A3B-int4-ov OVMS_PORT=8100 OVMS_TARGET_DEVICE=GPU OVMS_TOOL_PARSER=qwen3coder OVMS_REASONING_PARSER=qwen3 OVMS_MAX_NUM_BATCHED_TOKENS=4096
model qwen2.5-7b-int4       OVMS_MODEL_ID=OpenVINO/Qwen2.5-7B-Instruct-int4-ov OVMS_PORT=8101 OVMS_TARGET_DEVICE=GPU
```

Key knobs:

| Variable | Default | Purpose |
|----------|---------|---------|
| `OVMS_MODEL_ID` | `OpenVINO/Qwen3.6-35B-A3B-int4-ov` | Pre-converted OpenVINO IR repo (HF id to pull, or a local dir name under the repo root). Also the served model name |
| `OVMS_PORT` | `8000` | Host REST port (conf ships **8100+** to coexist with vLLM's 8000/8001) |
| `OVMS_TARGET_DEVICE` | `GPU` | OpenVINO device: `GPU`, `CPU`, or `NPU` |
| `OVMS_MODEL_REPO_ROOT` | `$HOME/models/ovms` | Persistent IR cache / model repository root |
| `OVMS_TASK` | `text_generation` | OVMS generative task |
| `OVMS_TOOL_PARSER` | *(unset)* | Enable OpenAI tool-calling parsing, e.g. `qwen3coder` |
| `OVMS_REASONING_PARSER` | *(unset)* | Enable reasoning parsing, e.g. `qwen3` |
| `OVMS_MAX_NUM_BATCHED_TOKENS` | *(unset)* | Cap batched tokens (memory/throughput tuning) |
| `OVMS_MAX_NUM_SEQS` | *(unset)* | Max concurrent sequences |
| `OVMS_CACHE_SIZE` | *(unset)* | KV cache size in GB (0 = dynamic) |
| `OVMS_IMAGE` | `openvino/model_server:2026.4.1-gpu` | Container image (OpenVINO 2026.4.1; offline: drop `openvino-model-server.tar` here) |
| `OVMS_EXTRA_ARGS` | *(empty)* | Extra args appended to the OVMS serve command |

The container runs as your host `uid:gid` with the `render` group added and
`/dev/dri` exposed (matching the proven manual invocation), and mounts the repo
`:rw` so OVMS can write the generated `graph.pbtxt`.

Notes:

- **Pre-converted only.** `OVMS_MODEL_ID` must already be OpenVINO IR. Full HF
  transformer checkpoints are not converted by these scripts (that is the
  deliberate difference from the vLLM path).
- **Big models** that failed under vLLM should be pointed at their INT4 IR
  equivalent from the OpenVINO/ collection (uncomment the `qwen2.5-32b-int4`
  example in `deploy-ovms.conf` once you have validated a smaller one).
- Whether a given architecture (e.g. an MoE) is supported depends on the
  OpenVINO GenAI runtime in the image, not on these scripts.

---

## llama.cpp (GGUF alternative)

Serves **pre-quantized GGUF** with [llama.cpp](https://github.com/ggml-org/llama.cpp) **`llama-server`** from a pinned **b11960 (v0.8.0)** server image. Two backends are available via `LLAMACPP_BACKEND`: the default **Vulkan** backend (`GGML_VULKAN`) and an **OpenVINO** backend (`GGML_OPENVINO`, bundling OpenVINO 2026.4.1). Intended as a lighter path on the same Intel Arc host when you want predictable GGUF VRAM (no vLLM online quant) or to experiment outside the llm-scaler / OpenVINO Model Server stacks. **Not** a drop-in replacement for the sample Qwen3.6-35B agent demo (tool parsers, MoE throughput).

Parallel scripts (same CLI as vLLM/OVMS):

| vLLM | llama.cpp | Purpose |
|------|-----------|---------|
| `deploy.sh` | `deploy-llamacpp.sh` | `pull` / `up` / `down` / `status` / `logs` |
| `deploy.conf` | `deploy-llamacpp.conf` | Model registry |
| `start.sh` | `start-llamacpp.sh` | Download GGUF once + serve |
| `stop.sh` | `stop-llamacpp.sh` | Stop container; keep cache |

**Container image:** pinned to llama.cpp **b11960 (v0.8.0)** and chosen by `LLAMACPP_BACKEND`: `ghcr.io/ggml-org/llama.cpp:server-vulkan-b11960` (default, `vulkan`) or `ghcr.io/ggml-org/llama.cpp:server-openvino-b11960` (`openvino`, bundles OpenVINO 2026.4.1). Override the exact tag with `LLAMACPP_IMAGE`. Offline: on a connected machine run `docker pull ghcr.io/ggml-org/llama.cpp:server-vulkan-b11960 && docker save ghcr.io/ggml-org/llama.cpp:server-vulkan-b11960 -o llama-cpp-vulkan.tar`, then place `llama-cpp-vulkan.tar` in this directory (do the same with `server-openvino-b11960` for the OpenVINO backend). Image resolution matches vLLM/OVMS: load tar if present, else use a local image, else `docker pull`.

**Backend (`LLAMACPP_BACKEND`):** `vulkan` (default) runs Vulkan device detection, layer split across discrete GPUs, and the `--device`/`--split-mode`/`--tensor-split` flags documented below. `openvino` serves the same GGUF through the OpenVINO backend: it skips `check_vulkan_gpu.sh` and the Vulkan detector, passes no GPU-split flags, and lets OpenVINO select devices via `/dev/dri`. Set it per model in `deploy-llamacpp.conf`, e.g. `LLAMACPP_BACKEND=openvino`.

**Ports:** defaults use **8200+** so vLLM (8000+) and OVMS (8100+) can coexist. Only one **llama.cpp** model runs at a time; vLLM/OVMS containers are **not** stopped automatically.

### Quick start

```bash
cd 02-local-inferencing
chmod +x deploy-llamacpp.sh start-llamacpp.sh stop-llamacpp.sh check_vulkan_gpu.sh

./check_vulkan_gpu.sh
./deploy-llamacpp.sh pull qwen25-7b-q4    # ~4–5 GB GGUF into ~/models/llamacpp
./deploy-llamacpp.sh up qwen25-7b-q4      # serve on port 8200
./deploy-llamacpp.sh status                 # wait for ready(200)
```

OpenAI-compatible API under **`/v1`** (same path as vLLM):

```bash
no_proxy=127.0.0.1 curl -s http://127.0.0.1:8200/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"Qwen2.5-7B-Instruct-Q4_K_M","messages":[{"role":"user","content":"Hello in one sentence."}],"max_tokens":64}' \
  | python3 -m json.tool
```

Use the **`model`** name from `LLAMACPP_MODEL_NAME` in config (defaults to the GGUF basename without `.gguf`). List models: `curl -s http://127.0.0.1:8200/v1/models`.

### Configuring models — `deploy-llamacpp.conf`

```bash
model qwen25-7b-q4 HF_MODEL_ID=bartowski/Qwen2.5-7B-Instruct-GGUF \
  GGUF_FILE=Qwen2.5-7B-Instruct-Q4_K_M.gguf LLAMACPP_PORT=8200 LLAMACPP_CTX=8192
```

| Variable | Default | Purpose |
|----------|---------|---------|
| `HF_MODEL_ID` | *(required)* | Hugging Face repo containing the GGUF |
| `GGUF_FILE` | *(required)* | Single `.gguf` filename within that repo |
| `LLAMACPP_PORT` | `8200` | Host port (maps to 8080 in the container) |
| `LLAMACPP_MODEL_NAME` | GGUF basename | OpenAI `model` field / `--alias` |
| `LLAMACPP_CTX` | `8192` | Context length (`-c`) |
| `LLAMACPP_N_GPU_LAYERS` | `999` | GPU layers (`-ngl`; reduce if VRAM tight) |
| `LLAMACPP_MODEL_CACHE_ROOT` | `$HOME/models/llamacpp` | Persistent GGUF cache |
| `LLAMACPP_BACKEND` | `vulkan` | Acceleration backend: `vulkan` or `openvino` (selects the matching b11960 server image) |
| `LLAMACPP_IMAGE` | `server-vulkan-b11960` / `server-openvino-b11960` | Server image (default follows `LLAMACPP_BACKEND`; both under `ghcr.io/ggml-org/llama.cpp`) |
| `LLAMACPP_HF_IMAGE` | `intel/llm-scaler-vllm:0.26.0-b2` | HF download helper when host has no `hf` CLI |
| `LLAMACPP_EXTRA_ARGS` | *(empty)* | Extra args appended to `llama-server` |
| `LLAMACPP_SKIP_VULKAN_CHECK` | `0` | Set `1` to skip `./check_vulkan_gpu.sh` |
| `VK_ICD_FILENAMES` | *(unset)* | Pin Vulkan ICD if multiple GPUs confuse selection |
| `LLAMACPP_GPU_AUTO` | `1` | Auto-detect Vulkan GPUs and split when 2+ present |
| `LLAMACPP_DEVICES` | `auto` | `auto` → detector; or comma list e.g. `Vulkan0,Vulkan1` |
| `LLAMACPP_SPLIT_MODE` | `auto` | `auto` → `none` for 1 GPU, `layer` for 2+; or `none`/`layer`/`row`/`tensor` |
| `LLAMACPP_TENSOR_SPLIT` | `auto` | `auto` → equal split; or explicit proportions e.g. `3,1` |
| `LLAMACPP_MAIN_GPU` | `0` | Main GPU index (`--main-gpu`; passed only when non-default) |
| `LLAMACPP_SKIP_GPU_DETECT` | `0` | Set `1` to skip the detector (explicit env only) |

### Multi-GPU (Vulkan layer split)

On a host with two or more **discrete** GPUs, `start-llamacpp.sh` runs [`detect_llamacpp_gpus.sh`](detect_llamacpp_gpus.sh) before serving. It counts discrete render nodes (excluding the Intel iGPU at PCI `00:02.0`), queries the container's own `llama-server --list-devices` for the authoritative `Vulkan0`, `Vulkan1`, ... names, filters out any integrated GPU, and passes `--device`, `--split-mode layer`, and an equal `--tensor-split` to `llama-server`. A single-GPU host serves with `--split-mode none`.

This is a Vulkan **layer split** (pipelined across GPUs), not vLLM tensor parallelism. For a large MoE GGUF it mainly buys VRAM headroom; per-token speedup over one GPU is not guaranteed and may trail the vLLM Level Zero path.

Override per model in `deploy-llamacpp.conf`, for example `LLAMACPP_DEVICES=Vulkan0 LLAMACPP_SPLIT_MODE=none` (force single) or `LLAMACPP_DEVICES=Vulkan0,Vulkan1` (pin the set). Verify device names any time:

```bash
docker exec <container> /app/llama-server --list-devices
```

**Prerequisites:** `/dev/dri/renderD*`, Mesa ANV (container image includes `mesa-vulkan-drivers`; host drivers should match a working Arc Vulkan setup). Optional: `vulkan-tools` on the host for `./check_vulkan_gpu.sh`.

**Hermes:** wire manually: `hermes config set model.base_url http://127.0.0.1:8200/v1` and set `model.default` to `LLAMACPP_MODEL_NAME`. Tool-calling quality depends on the GGUF and llama.cpp templates — not parity with vLLM `VLLM_TOOL_CALL_PARSER`.

### Troubleshooting (llama.cpp)

| Symptom | Things to try |
|---------|----------------|
| Container exits immediately | `docker logs <name>` — Vulkan init / wrong GGUF path / OOM |
| `loading(000)` forever | Model still loading; watch logs; first Vulkan load can take minutes |
| Permission denied on `/dev/dri` | Rootless Podman: user in `render`/`video`; compare with working OVMS GPU launch |
| Download fails, no `hf` on host | Install `huggingface_hub` CLI or ensure `LLAMACPP_HF_IMAGE` is pullable |
| Image not found offline | `docker load -i llama-cpp-vulkan.tar` (create it on a connected host with `docker pull ... && docker save ... -o llama-cpp-vulkan.tar`) |

---

## Files

| File | Purpose |
|------|---------|
| `deploy.sh` | **Primary entrypoint (vLLM).** Manage/switch the models in `deploy.conf` (`pull` / `up` / `down` / `status` / `logs`); one active at a time |
| `deploy.conf` | Model registry read by `deploy.sh` — one `model <name> KEY=VALUE...` line per model |
| `start.sh` | Download (once) + run one vLLM server; frees a stuck port first. `--pull-only` downloads without serving; `--force` frees a stuck port |
| `stop.sh` | Stop and remove a vLLM container (keeps the model cache); verifies the port is released |
| `vllm-common.sh` | Shared container/port cleanup helpers sourced by the vLLM **and** OVMS scripts |
| `deploy-ovms.sh` | **Primary entrypoint (OVMS).** Same command surface as `deploy.sh`, reads `deploy-ovms.conf` |
| `deploy-ovms.conf` | OVMS model registry — one `model <name> OVMS_KEY=VALUE...` line per model |
| `start-ovms.sh` | Pull pre-converted OpenVINO IR (once) + run one OVMS server; `--pull-only`, `--force` |
| `stop-ovms.sh` | Stop and remove an OVMS container (keeps the IR cache); verifies the port is released |
| `deploy-llamacpp.sh` | **Primary entrypoint (llama.cpp Vulkan).** Same command surface as `deploy.sh`, reads `deploy-llamacpp.conf` |
| `deploy-llamacpp.conf` | llama.cpp model registry — GGUF repos and ports (8200+) |
| `start-llamacpp.sh` | Download GGUF (once) + run `llama-server` with Vulkan; `--pull-only`, `--force` |
| `stop-llamacpp.sh` | Stop llama.cpp container (keeps GGUF cache); verifies port freed |
| `check_vulkan_gpu.sh` | Preflight render nodes / optional `vulkaninfo` before serve |
| `detect_llamacpp_gpus.sh` | Resolve which Vulkan devices to use (discrete-only) for auto multi-GPU |
| `measurement.sh` | Simple throughput test against `/v1/chat/completions` |
| `llm-scaler-vllm.tar` | Optional offline image load (vLLM) |
| `openvino-model-server.tar` | Optional offline image load (OVMS) |
| `llama-cpp-vulkan.tar` | Optional offline image load (llama.cpp Vulkan) |

Further model matrix and flags: [Intel llm-scaler vLLM README](https://github.com/intel/llm-scaler/blob/main/vllm/README.md)
and the [OpenVINO Model Server docs](https://docs.openvino.ai/2025/model-server/ovms_what_is_openvino_model_server.html).
