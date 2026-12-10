# AI Agentic SDV

An evaluation stack for running an **agentic AI assistant on the Intel platform, fully on-prem**.
Its core is **local LLM inference plus agentic orchestration**: models served on-device on the
Intel platform, with agent and tool orchestration layered on top via the
[Hermes Gateway](https://github.com/nousresearch/hermes-agent). Around that core it adds a
benchmark harness to validate performance and a sample demo application (an agent-integrated
point-of-sale system) that shows the whole thing working end to end.

Everything is wired together by one orchestrator, **`install.sh`**, but each piece also works
standalone — use as much or as little of the stack as you need.

> [!WARNING]
> **DEMO AND EVALUATION ONLY — NOT FOR PRODUCTION USE.** This repository is a reference
> demonstration, not a production-ready retail, point-of-sale, payment, or AI system. Do not
> connect it to live business or payment systems, deploy it for real operations, or use real
> customer, payment, or other sensitive data or credentials. Run it in an isolated test
> environment with synthetic data, keep its UI and APIs off public networks, and review and
> verify agent-generated responses and actions. Local inference alone does not guarantee
> security, privacy, or correctness.

## Components

| Dir | What it is |
|---|---|
| [`01-host-installer`](01-host-installer/) | Host provisioning for **Ubuntu 24.04+ (26.04 LTS recommended)** on the Intel platform (Arc Pro, Battlemage, etc.) — installs `intel-omix` + Podman, and installs vanilla Hermes pointed at your local model. |
| [`02-local-inferencing`](02-local-inferencing/) | **Core inference layer.** Runs [Intel llm-scaler-vllm](https://github.com/intel/llm-scaler) in a container on the Intel platform (Arc XPU), serving an OpenAI-compatible API. Models are declared once in `deploy.conf` and switched with one command. Ships a parallel **OVMS** ([OpenVINO Model Server](https://github.com/openvinotoolkit/model_server)) stack (`deploy-ovms.sh`) with the same command surface, for big models that OOM under vLLM's online quantization — it serves pre-converted OpenVINO INT4/INT8 IR instead. |
| Hermes Gateway | **Core agentic layer.** Vanilla [Hermes](https://github.com/nousresearch/hermes-agent) pointed at the local inference endpoint, adding agent reasoning and MCP tool calling on top — installed and wired up by `01-host-installer` / `install.sh`. |
| [`03-benchmarking`](03-benchmarking/) | Self-contained benchmark harness: availability, latency (TTFT / tok/s), throughput under concurrency, CPU/GPU utilization and power, plus an agent-level end-to-end benchmark through the Hermes gateway. |
| [`06-demo-retailer`](06-demo-retailer/) | **EdgeMart** — a sample Point-of-Sale demo (Grocery + Café experiences) with a 3D floor simulator, an MCP server exposing POS data to an LLM agent, and an **Agent Chat** UI backed by the Hermes gateway. |

Each of the above has its own README with full detail; this file covers how they fit together
and how to bring the whole stack up.

## How it fits together

![Architecture diagram: 01-host-installer provisions the host; 06-demo-retailer's Agent Chat UI and MCP servers talk to the Agent Gateway (Hermes), which serves inference from 02-local-inferencing's model engine (vLLM or OVMS) and LLM weights; 03-benchmarking validates the stack across three tiers.](architecture-diagram.png)

Everything runs on the **Intel platform**, on-prem. `01-host-installer` gets a bare Intel
machine ready, and `02-local-inferencing` then serves a large language model directly on that
hardware. This private, on-device model serving is the foundation the rest of the stack builds
on — model inference runs locally on the host. This does not by itself guarantee security or
privacy; follow the demo-only guidance above.

On top of the model sits the **Agent Gateway (Hermes)**, which turns raw model serving into an
assistant that can reason and call tools. Together, local inference and this agentic layer are
the heart of the project: an AI assistant demonstrated on your own Intel hardware.

The other two pieces put that core to use. `03-benchmarking` measures how well it performs —
from hardware health to inference speed to full agent conversations. `06-demo-retailer`
(**EdgeMart**) is a ready-made example application: a retail point-of-sale experience where the
on-device agent answers questions and acts on simulated store data — a showcase of what the stack
makes possible, not something you need in order to run it.

Inference backends include vLLM, **OVMS**, **llama.cpp Vulkan**, and
**SGLang on Intel XPU**. Automatic selection remains vLLM on discrete GPUs and
OVMS otherwise. SGLang is opt-in and uses the
[official upstream XPU container](https://docs.sglang.io/docs/hardware-platforms/xpu.md),
not a community build.

### SGLang on Intel XPU

The parallel `02-local-inferencing/deploy-sglang.sh` stack provides the same
`pull`, `up`, `down`, `status`, and `logs` commands as the other backends.
It targets Intel Arc B-Series / Arc Pro B-Series with upstream SGLang's
`intel_xpu` attention backend and SYCL kernels. Other Intel GPU generations
and Gaudi/HPU are not claimed supported by this integration.

```bash
# Lightweight inference smoke test; does not reconfigure Hermes.
./install.sh inference --sglang pull sglang-qwen3-0.6b
./install.sh inference --sglang up sglang-qwen3-0.6b
./install.sh inference --sglang status
./install.sh inference --sglang down sglang-qwen3-0.6b

# Full agent setup, using a separate native long-context model profile.
./install.sh agent setup --backend sglang
```

The agent default is `sglang-qwen3.5-4b` on port **8301**, configured for
65536 tokens and tool/reasoning parsers. The small smoke-test profile uses
port **8300** and is inference-only: it does not meet Hermes' 64K context
requirement. SGLang does not stop vLLM, OVMS, or llama.cpp containers; ensure
enough GPU memory is available before starting it alongside another backend.
See the [SGLang configuration and hardware notes](02-local-inferencing/README.md#sglang-intel-xpu-alternative).

## Getting Started

### Choose an isolated demo host

- Use a **disposable VM or dedicated demo host**, not a shared or production
  system. Host setup persistently disables Mosquitto AppArmor, even in
  package-only mode; don't run it where a host broker relies on that profile.
- Services use plaintext HTTP, anonymous unencrypted MQTT/WebSockets, and
  unauthenticated inference. Use synthetic data, unique credentials, restrict
  `06-demo-retailer/.env` (e.g. `chmod 600`), and verify loopback listeners.
  Other local users/processes can still access loopback.
- Vision frames go to `VISION_MODEL_URL`; non-loopback endpoints and redirects
  aren't blocked. Use synthetic frames and trusted local inference.

### Prerequisites

- Ubuntu 24.04 LTS minimum; **26.04 LTS recommended**
  - The GPU offline bundle’s **`.deb` installer** runs only on 24.04.3/24.04.4; on **26.04+** host setup still **stages** the benchmark tree at `/opt/intel/multi-arc-bmg-offline-installer` and uses online **`intel-omix`** for drivers (Tier 0: `./benchmark.sh baseline`)
- An Intel GPU (Arc Pro, Battlemage, or other `xe`/`i915` device) with `/dev/dri` available
- `sudo` access for the one-time host setup step (you stay a normal user; the script invokes `sudo` when it needs to install system packages)
- Docker or Podman (installed for you by `host setup` if missing)
- `export HF_TOKEN=hf_...` before the first model pull **only for gated models** (e.g. `google/gemma-*`); the default `qwen3.6-35b-a3b` needs no token
- Hermes is installed at a **pinned release** ([`01-host-installer/hermes-pinned.version`](01-host-installer/hermes-pinned.version)); `./install.sh doctor` shows whether your machine matches that tag

### 1. Clone and run (recommended)

Run as your **normal user**; the installer requests `sudo` only when needed.

```bash
git clone <this-repo-url>
cd frameworks.ai.agentic-ai-sdv
chmod +x install.sh

./install.sh doctor       # optional: docker/podman, GPU, Hermes pin
./install.sh              # full bootstrap; prompts for sudo password only if host setup is needed
```

`./install.sh` runs an **idempotent bootstrap**: installs the Intel GPU/Podman host stack when missing, then brings up inference, the Hermes gateway, and the demo UI. Running the script is treated as consent, so host setup proceeds automatically (after a warning) without an extra confirmation prompt. It **auto-selects vLLM on discrete GPU** systems and **OVMS on iGPU-only** hosts (override with `--vllm` or `--ovms`). Safe to re-run on an already-provisioned machine (already-prepared hosts usually skip host setup and may not ask for `sudo` at all).

The demo is local-only: open `http://localhost:8088` on the demo host.
Hermes, inference and published demo ports bind to `127.0.0.1`, not the LAN.
The Linux backend/frontend containers use host networking with explicit
loopback listeners. See [loopback-only networking](06-demo-retailer/README.md#loopback-only-networking)
for existing-install migration, verification and the optional voice-service caveat.

A **reboot is recommended** after the first host setup; then run `./install.sh` again.

### 2. Manual steps (optional)

Host check only:

```bash
./install.sh host check   # read-only: OS version, Intel GPU, /dev/dri
```

Host setup only (same pattern — your user; `sudo` is invoked inside the script):

```bash
./install.sh host setup
```

Demo without automatic host setup (machine already provisioned):

```bash
./install.sh demo setup --model qwen3.6-35b-a3b
```

That path auto-selects vLLM or OVMS from your GPU (same as bootstrap without host setup).

Open the frontend URL printed at the end, switch to the **Agent Chat** tab, and try a prompt.

### 3. Agent layer only (inference + gateway, no demo UI)

```bash
./install.sh agent setup --model gemma4-e4b
./install.sh status
```

### Alternative: OVMS for big models that won't fit vLLM

Some models OOM under vLLM's **online** quantization — the 35B MoE (`Qwen3.6-35B-A3B`),
for example, exceeds a single low-VRAM GPU while quantizing to `sym_int4` at load time.
The OVMS stack sidesteps this by serving **pre-converted OpenVINO INT4/INT8 IR** (no
online-quant memory spike), pulled straight from the Hugging Face `OpenVINO/` collection.

The easiest way to force OVMS on a discrete-GPU machine is `--ovms` on setup.
On **iGPU-only** hosts, `install.sh` selects OVMS automatically when you do not
pass `--vllm` or `--backend`:

```bash
./install.sh agent setup --ovms                       # force OVMS on any hardware
./install.sh agent setup --ovms --model qwen3.6-35b-a3b-int4
./install.sh demo setup --ovms                        # agent + EdgeMart on OVMS
hermes config get model.base_url                       # -> http://localhost:8100/v3
```

Or drive `02-local-inferencing/` directly, with the same `pull` / `up` / `down` /
`status` surface as vLLM:

```bash
cd 02-local-inferencing
./deploy-ovms.sh pull qwen3.6-35b-a3b-int4   # download the 35B MoE INT4 IR (~20 GB, public)
./deploy-ovms.sh up   qwen3.6-35b-a3b-int4   # serve it on port 8100
./deploy-ovms.sh status                      # wait for ready(AVAILABLE)
```

OVMS serves on port **8100** and exposes chat under **`/v3`** (vs vLLM's `/v1`), with
readiness on `/v1/config`. The `inference` stage also takes the flag
(`./install.sh inference --ovms status`). See
[02-local-inferencing/README.md](02-local-inferencing/README.md#openvino-model-server-ovms-alternative)
for the full model registry, tuning, and API details.

### 4. Benchmark it

```bash
./benchmark.sh setup                                         # create venv, install deps
BENCH_BASE_URL=http://localhost:8000/v1 BENCH_MODEL=qwen3.6-35b-a3b \
  ./benchmark.sh run                                         # Tier 1: single-model perf
./benchmark.sh agent --config agent_bench.yaml                # Tier 2: agent E2E via the gateway
```

### Useful day-to-day commands

```bash
./install.sh inference up qwen3-8b     # switch active model (exclusive GPU use)
./install.sh status                    # aggregate host + agent + demo status
./install.sh demo logs backend         # follow logs for one service
./install.sh demo down                 # stop the demo stack
./install.sh --dry-run demo setup      # preview actions without executing them
```

Run `./install.sh --help` or `./install.sh <stage> --help` (e.g. `./install.sh demo --help`) for the full
command reference.

## Repo layout notes

- Stage numbering (`01`, `02`, `03`, `06`) reflects setup order in the underlying sub-projects;
  `04`/`05` are reserved for future stages.
- `logs/` holds `install.sh` debug logs (one per run, timestamped); override with `--log-file` or
  disable with `--no-log`.
