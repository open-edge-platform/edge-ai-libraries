<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Build, Test, and Deployment Configuration

## Prerequisites

- Python >= 3.10.
- PyTorch (`torch`, `numpy` — base dependencies).
- A C++17 compiler. By default both the AVX2 and the AVX-512 (FP16/BF16) CPU kernels are built,
  and the one the running CPU supports is loaded at import time (see `KVWEAVE_ISA` below).
- Optional: the Intel oneAPI DPC++ compiler (`icpx`) — only needed for
  `KVWEAVE_COMPILER=icpx` or to build the XPU kernels (`KVWEAVE_XPU=1`). See
  [Building with `icpx`](#building-with-icpx-kvweave_compilericpx-or-kvweave_xpu1)
  for installation and `PATH`/`LD_LIBRARY_PATH` setup.
- Optional, for `KVWEAVE_XPU=1`: a PyTorch build with XPU support.
- Optional: the `lmcache` package (`pip install ".[lmcache]"`) — needed to use
  the LMCache serde plugin.
- Optional: Docker — needed to run the Docker-based vLLM + LMCache + KV quant offload
  deployment in [Quick Start](../README.md#quick-start).

## Build Environment Variables

Recognized by `setup.py` when building the `kvweave.kvweave_quant` extension
(and optionally `kvweave.kvweave_quant_xpu`):

| Variable | Default | Meaning |
|---|---|---|
| `KVWEAVE_ISA` | `all` | Which CPU kernel builds to produce: `all` builds both `kvweave._kvweave_quant_avx2` and `kvweave._kvweave_quant_avx512`; `avx2` or `avx512` builds only that one. With `all`, if the compiler cannot target AVX-512 FP16/BF16 only the AVX2 build is made (a message is printed). `kvweave.kvweave_quant` loads the best build the running CPU supports (AVX-512 needs `avx512f/bw/dq/fp16/bf16`, AVX2 needs `avx2/fma/f16c`); override with the runtime variable `KVWEAVE_CPU_ISA`. Loading is refused with a clear `ImportError` instead of crashing with "Illegal instruction" when the CPU lacks what a forced build needs. |
| `KVWEAVE_COMPILER` | `default` | Set `icpx` to build with the Intel oneAPI DPC++ compiler instead of the system default compiler. Requires `icpx` in `PATH`. |
| `KVWEAVE_MULTITHREAD` | `1` | Set `0` to disable OpenMP multithreading in the CPU kernels. |
| `KVWEAVE_XPU` | `0` | Set `1` to also build `kvweave.kvweave_quant_xpu`, the SYCL/DPC++ quantize/dequantize kernels for Intel GPUs. Requires the Intel oneAPI DPC++ compiler (`icpx`) in `PATH` and a PyTorch build with XPU support; forces `CC=icx`/`CXX=icpx` regardless of `KVWEAVE_COMPILER`. The LMCache integration Dockerfile (`integration/lmcache/vllm/docker/Dockerfile`) sets this by default so `LMCACHE_MP_KVWEAVE_QUANT_DEVICE=xpu` has a module to import; building `kvweave` standalone (e.g. via `pip install .` directly) still defaults to CPU-only unless you set this yourself. |
| `KVWEAVE_XPU_AOT` | unset | With `KVWEAVE_XPU=1`: comma-separated ocloc device names to also compile the XPU kernels ahead of time for, e.g. `ptl,bmg,bmg-g31` (Panther Lake Arc B390 / BMG-G21 Arc B580, Pro B60 / BMG-G31 Arc Pro B70). Without it the module carries only SPIR-V, and the driver JIT-compiles it on the first kernel launch of every process: on Arc B390 that took ~92 s, during which the engine was stalled. A binary only runs on the IP version it was built for (`ocloc ids <name>` lists them; `sycl-ls --verbose` shows a GPU's `intel_gpu_<name>`), so unlisted GPUs fall back to the SPIR-V image. The module grows from ~8 MB to ~120 MB and the build takes a few extra minutes. The LMCache integration Dockerfile defaults to `ptl,bmg,bmg-g31`. Do not use `SYCL_CACHE_PERSISTENT=1` as a substitute: with the 2026.1 runtime, concurrent first launches from LMCache's store threads crashed in the persistent cache. |

### Building with `icpx` (`KVWEAVE_COMPILER=icpx` or `KVWEAVE_XPU=1`)

If `icpx` is not already installed, add the Intel oneAPI apt repository and
install the DPC++/C++ compiler package (which provides `icpx`):

```bash
# Add the Intel repository GPG key
wget -qO- https://apt.repos.intel.com/intel-gpg-keys/GPG-PUB-KEY-INTEL-SW-PRODUCTS.PUB \
  | gpg --dearmor | sudo tee /usr/share/keyrings/oneapi-archive-keyring.gpg > /dev/null

# Add the repository
echo "deb [signed-by=/usr/share/keyrings/oneapi-archive-keyring.gpg] https://apt.repos.intel.com/oneapi all main" \
  | sudo tee /etc/apt/sources.list.d/oneAPI.list

# Install the 2026.1 compiler package (icpx is provided by this package). Build the XPU
# extension with 2026.1: an extension built with the 2025.3 compiler crashed (segfault)
# on torch 2.15.0+xpu.
sudo -E apt update
sudo -E apt install -y intel-oneapi-compiler-dpcpp-cpp-2026.1
```

Set up the compiler environment with `setvars.sh`:

```bash
source /opt/intel/oneapi/setvars.sh
```

`setvars.sh` puts the toolkit's own oneAPI runtime (`libur_loader`, ...) first on
`LD_LIBRARY_PATH`. With the torch XPU wheel installed in a venv, that runtime does not match the
`libsycl.so.9` shipped with torch, and `import torch` (which the build runs) fails with
`undefined symbol: urGraphGetIdExp` or similar. After sourcing `setvars.sh`, put the venv's
library directory (where pip installs the SYCL runtime) back in front:

```bash
export LD_LIBRARY_PATH="$VIRTUAL_ENV/lib:$LD_LIBRARY_PATH"   # conda: $CONDA_PREFIX/lib
```

Then prepare a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

If you want to build with `KVWEAVE_XPU=1`:

```bash
KVWEAVE_COMPILER=icpx KVWEAVE_XPU=1 pip install . --extra-index-url https://download.pytorch.org/whl/xpu
```


## Running Unit Tests

Create a virtual environment, install the package into it, and run the test
suite:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install . --extra-index-url https://download.pytorch.org/whl/xpu
pip install pytest
pytest ./tests
```

Performance benchmarks are marked `perf` and deselected by default; pass
`-m ""` to include them (e.g. `pytest ./tests -m ""`).

## Deployment Environment Variables (`integration/lmcache/vllm/vllm-start.sh`)

`vllm-start.sh` builds the Docker image (if needed) and starts the
`vllm-kvweave` container. All variables are optional:

| Variable | Default | Meaning |
|---|---|---|
| `IMAGE_NAME` | `kv-quant-offload-vllm-xpu:latest` | Docker image tag to build/run. |
| `CONTAINER_NAME` | `vllm-kvweave` | Name of the container `vllm-start.sh` starts (an existing container with this name is removed first). |
| `MODEL_PATH` | `/models` | Host directory (not a model file) mounted read-only at `/models` in the container. Use a plain directory path without a trailing `/`. |
| `MODEL` | `Qwen3.5-9B` | Model directory name under `MODEL_PATH`, passed to vLLM as `/models/${MODEL}`. Use the bare name, without a leading or trailing `/` and not an absolute path. |
| `SERVE` | same as `MODEL` | Served model name exposed by the OpenAI-compatible API. Use the bare name, without `/`; clients must send exactly this value as `model`. |
| `TP` | `1` | Tensor parallel size. |
| `GPU_MEM_UTIL` | `0.8` | vLLM `--gpu-memory-utilization`. |
| `MAX_MODEL_LEN` | `8192` | vLLM `--max-model-len`. |
| `DTYPE` | `float16` | vLLM `--dtype`. |
| `QUANTIZATION` | `fp8` | vLLM `--quantization` (model weight quantization, unrelated to KVWeave KV-cache quantization). |
| `KV_CACHE_DTYPE` | `auto` | vLLM `--kv-cache-dtype` (`auto` / `fp8` / `fp8_e4m3` / `fp8_e5m2`) for the **KV cache** (not the weights). It is also passed to `calc_vllm_block_size.py`, because an fp8 KV cache makes vLLM pick a larger hybrid block size (Qwen3.5-9B: 1024 with `auto`, 2048 with `fp8`). KVWeave reads the format from vLLM automatically (`LMCACHE_MP_KVWEAVE_KV_CACHE_DTYPE`, see `env_vars.md`). |
| `KV_CACHE_MEMORY_BYTES` | unset | Fixed KV cache size in GiB, passed as vLLM `--kv-cache-memory-bytes ${KV_CACHE_MEMORY_BYTES}G` (e.g. `4` → `4G`; do not include the `G` suffix). When unset the flag is not passed and vLLM sizes the KV cache from `GPU_MEM_UTIL`. |
| `DEBUG` | `False` | Enable vLLM `VLLM_SERVER_DEV_MODE`. |
| `VLLM_INITIAL_BLOCK_SIZE` | `64` | Initial block size passed to `calc_vllm_block_size.py`, which computes the block size vLLM will really use. |
| `VLLM_BLOCK_SIZE_OVERRIDE` | (unset) | Force LMCache `--chunk-size`, vLLM `--block-size` and `max_num_batched_tokens` (e.g. `256` for dense models). Unset: calculated automatically. |
| `MAX_NUM_BATCHED_TOKENS` | (unset) | vLLM `max_num_batched_tokens`. Unset: the block size. |
| `HOST_BIND_ADDRESS` | `127.0.0.1` | Host address the container ports are published on. |
| `HOST_PORT` | `8000` | Host port mapped to the container's vLLM API port (8000). |
| `LMCACHE_MP_HOST` | `grpc://127.0.0.1` | LMCache MP host URI inside the container. Use `grpc://`; `tcp://` selects LMCache's deprecated ZMQ transport, which the gRPC server does not speak. |
| `LMCACHE_MP_PORT` | `6555` | LMCache MP server port. |
| `LMCACHE_MP_HTTP_PORT` | `8090` | LMCache MP HTTP healthcheck port. |
| `LMCACHE_MP_HTTP_HOST` | `127.0.0.1` | Bind address of the LMCache MP HTTP server inside the container. |
| `LMCACHE_EXPOSE_HTTP` | `0` | `vllm-start.sh` only. `1` publishes the LMCache HTTP port on `HOST_BIND_ADDRESS` (required by `tests/vllm-bench-two-waves.sh`). The MP request port is never published. |
| `LMCACHE_MP_MQ_TIMEOUT` | `600` | LMCache MP message timeout, in seconds. |
| `LMCACHE_MP_HEARTBEAT_INTERVAL` | `15` | LMCache MP heartbeat interval, in seconds. |
| `LMCACHE_MP_L1_SIZE_GB` | `5` | LMCache L1 (host memory) tier size, in GB. The whole pool is always allocated in `/dev/shm` at start (`--no-l1-use-lazy` is always passed, not configurable), which enables the shared-memory engine-driven transport. It must fit in the host's free `/dev/shm` (the container uses `--ipc=host`); otherwise LMCache falls back to inline with a warning. |
| `LMCACHE_MP_L2_ENABLE` | `true` | Enable the LMCache L2 filesystem adapter (backed by `${MODEL_PATH}/lmcache_disk`). |
| `LMCACHE_MP_EVICTION_POLICY` | `LRU` | L1 eviction policy. |
| `LMCACHE_MP_EVICTION_TRIGGER_WATERMARK` | `0.7` | L1 eviction trigger watermark. |
| `LMCACHE_MP_EVICTION_RATIO` | `0.3` | L1 eviction ratio. |
| `LMCACHE_MP_SUPPORTED_TRANSFER_MODE` | `auto` | LMCache server transfer mode. |
| `LMCACHE_MP_TRANSFER_MODE` | `engine_driven` | LMCache transfer mode. |
| `LMCACHE_MP_SHM_NAME` | `lmcache_l1_pool_server` | LMCache server shared-memory pool name. |
| `LMCACHE_MP_L1_KVWEAVE_QUANT` | `1` | Master switch for KVWeave L1 quantization. |
| `LMCACHE_MP_KVWEAVE_QUANT_DEVICE` | `xpu` | Quantization hardware: `xpu` (SYCL kernels) or `cpu` (OpenMP kernels). `xpu` requires an image built with `KVWEAVE_XPU=1` (the Dockerfile sets it). |
| `LMCACHE_MP_KVWEAVE_NUM_THREADS` | `4` | Threads of the native CPU quantization kernels. |
| `LMCACHE_MP_KVWEAVE_QBIT` | `4` | Attention quantization bit width (`4` or `8`). |
| `LMCACHE_MP_KVWEAVE_SCALING_METHOD` | `per_channel` | Attention scaling method: `per_tensor` / `per_channel` / `per_token`. |
| `LMCACHE_MP_KVWEAVE_RH` / `LMCACHE_MP_KVWEAVE_ASYM` / `LMCACHE_MP_KVWEAVE_PRECOND` | `1` / `1` / `1` | Attention random Hadamard rotation, asymmetric quantization, Hadamard preconditioning. |
| `LMCACHE_MP_KVWEAVE_PRECOND_PATH` | (unset) | Host path of a kvbundle (`.safetensors`) with calibrated D&P tables for full attention. Mounted read-only into the container. Needs `RH=1`, `PRECOND=1` and `SCALING_METHOD` `per_token` or `per_channel`; the script checks this. |
| `LMCACHE_MP_KVWEAVE_LINEAR_QUANT_ENABLED` | `1` | Quantize linear-attention (Mamba) groups. |
| `LMCACHE_MP_KVWEAVE_LINEAR_MAX_SIZE_RATIO` | `1.20` | Largest allowed serialized/raw size ratio for a Mamba group. |
| `LMCACHE_MP_KVWEAVE_LINEAR_ASYM` | `0` | Asymmetric quantization for Mamba groups (default symmetric). |
| `LMCACHE_MP_KVWEAVE_CONV_QUANT_ENABLED` / `LMCACHE_MP_KVWEAVE_SSM_QUANT_ENABLED` | `1` / `1` | Quantize the Mamba `conv_state` / `ssm_state` (debug switches). |
| `LMCACHE_MP_KVWEAVE_CONV_SCALING_METHOD` / `LMCACHE_MP_KVWEAVE_SSM_SCALING_METHOD` | `per_token` / `per_token` | Scaling method of `conv_state` / `ssm_state`. |
| `LMCACHE_MP_KVWEAVE_CONV_QBIT` / `LMCACHE_MP_KVWEAVE_SSM_QBIT` | `4` / `4` | Bit width of `conv_state` / `ssm_state`. |
| `LMCACHE_MP_KVWEAVE_SSM_CODEC` | `default` | `ssm_state` codec: `default` or `svd`. |
| `LMCACHE_MP_KVWEAVE_SSM_SVD_BUDGET_BITS` / `LMCACHE_MP_KVWEAVE_SSM_SVD_R_MAX` | `1.5` / `96` | `svd` codec: bits per state value and the cap on kept SVD components per head. |
| `LMCACHE_MP_KVWEAVE_SSM_SVD_WEIGHTS` | `diag` | `svd` codec output-aware weights: `diag` or `none`. |
| `LMCACHE_MP_KVWEAVE_SSM_SVD_WEIGHTS_PATH` | (empty) | Weight-table file for `diag`. Empty: use a bundled table or generate one (see `GDN_CALIBRATION_CORPUS`). |
| `LMCACHE_MP_KVWEAVE_SSM_SVD_EPS_ABS` / `LMCACHE_MP_KVWEAVE_SSM_SVD_MAX_SWEEPS` | `1e-9` / `20` | `svd` codec Jacobi convergence tolerance and sweep limit. |
| `GDN_CALIBRATION_CORPUS` | (unset) | Host directory of `.txt` / `.md` / `.jsonl` documents. With `SSM_CODEC=svd`, `SVD_WEIGHTS=diag` and no weight table available, a table is generated from `MODEL` and this corpus before the servers start; without a corpus the script stops with an error. |
| `GDN_CALIBRATION_ARGS` | (empty) | Extra arguments of `python -m kvweave.gdn.calibrate` (e.g. `--pack --min-docs 3`). |
| `GDN_TABLE_DIR` | `${MODEL_PATH}/gdn_tables` | Host directory (mounted at `/gdn_tables`) that keeps generated tables; an existing table is reused. |
| `KVWEAVE_XPU_AOT` | Dockerfile's `ptl,bmg,bmg-g31` | ocloc device names the XPU kernels are compiled ahead of time for at image build; empty = SPIR-V only (JIT on first use). Only used when the image is built. |
| `FORCE_BUILD` | `0` | See [FORCE_BUILD](#force_build) below. |
| `DOCKER_BUILD_OPTS` | (empty) | Extra args appended to the `docker build` invocation. |
| `DOCKER_RUN_OPTS` | (empty) | Extra args appended to the `docker run` invocation. |

See [env_vars.md](env_vars.md) for what each `LMCACHE_MP_KVWEAVE_*` / `KVWEAVE_*` switch does. Switches not listed here (for example the default-on optimizations `KVWEAVE_QUANT_PC_TILE`, `KVWEAVE_SPECTRAL_DPAS`, `LMCACHE_MP_KVWEAVE_WARMUP`, `LMCACHE_MP_RETRIEVE_NONBLOCKING_DECODE`, `LMCACHE_MP_ENGINE_DRIVEN_EAGER_ENCODE`) can be passed with `DOCKER_RUN_OPTS="-e NAME=value"`.

#### `MODEL_PATH` / `MODEL` / `SERVE` format

`MODEL_PATH` is mounted as `/models`, and the model is loaded from
`/models/${MODEL}`. Do not add `/` to any of the three values: a leading `/`
in `MODEL` produces `/models//...`, an absolute path in `MODEL` points to a
non-existent location, and a `/` in `SERVE` changes the model name exposed
by the API.

For example, with the model stored in `/models/Qwen3.5-9B` on the host:

```bash
MODEL_PATH=/models MODEL=Qwen3.5-9B SERVE=Qwen3.5-9B bash integration/lmcache/vllm/vllm-start.sh
```

### `FORCE_BUILD`

By default, `vllm-start.sh` only runs `docker build` when `IMAGE_NAME` does
not already exist (checked via `docker image inspect`); otherwise it reuses
the existing image and prints `Using existing image ...`. This makes repeat
runs fast, but means the image silently goes stale if you've changed
`setup.py`, the kvweave sources, or the Dockerfile without changing
`IMAGE_NAME`.

Set `FORCE_BUILD=1` to always rebuild (with `--no-cache`), regardless of
whether an image with that tag already exists:

```bash
FORCE_BUILD=1 MODEL_PATH=/path/to/models bash integration/lmcache/vllm/vllm-start.sh
```
