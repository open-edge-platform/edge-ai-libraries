# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

FROM intel/omix:0.5.0-devel-ubuntu24.04 AS builder

ARG http_proxy
ARG https_proxy
ARG no_proxy

ENV VIRTUAL_ENV=/opt/buildenv \
    PATH="/root/.local/bin:/opt/buildenv/bin:${PATH}" \
    UV_HTTP_TIMEOUT=500 \
    PIP_EXTRA_INDEX_URL="https://download.pytorch.org/whl/xpu" \
    UV_EXTRA_INDEX_URL="https://download.pytorch.org/whl/xpu" \
    UV_INDEX_STRATEGY="unsafe-best-match" \
    UV_LINK_MODE="copy" \
    VLLM_TARGET_DEVICE=xpu \
    WHEELS=/wheels

SHELL ["bash", "-c"]


# --- build tooling (the oneAPI DPC++ compiler is already in the OMIX devel base) ---
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    apt-get update -y && \
    apt-get install -y --no-install-recommends --fix-missing \
        git curl ca-certificates \
        python3-dev python3-venv python3-pip \
        ninja-build cmake pkg-config numactl

# --- isolated build venv (avoid OMIX system-python PEP 668 block; clean resolution) ---
RUN python3 -m venv ${VIRTUAL_ENV}

# --- uv for fast, deterministic installs ---
# Installed as a pinned package from PyPI instead of piping a remote install
# script into sh, so the build does not execute unverified downloaded code.
ARG UV_VERSION=0.13.9
RUN pip install --no-cache-dir "uv==${UV_VERSION}"

# --- torch MUST match the runtime base (2.15.0+xpu) so SyclExtension .so files link
#     against the same libtorch ABI the runtime ships (rpath $ORIGIN/../../torch/lib) ---
RUN --mount=type=cache,target=/root/.cache/uv \
    pip install --upgrade pip wheel setuptools && \
    uv pip install torch==2.15.0+xpu torchaudio torchvision \
        --index-url https://download.pytorch.org/whl/xpu

COPY . /src/kvweave

RUN mkdir -p ${WHEELS}

# GPUs the XPU kernels are compiled ahead of time for (ocloc device names):
# Panther Lake (Arc B390), BMG-G21 (Arc B580 / Pro B60), BMG-G31 (Arc Pro B70).
# Other GPUs still work through the generic SPIR-V image (JIT on first use).
# Pass --build-arg KVWEAVE_XPU_AOT= for a SPIR-V-only (faster to build) image.
ARG KVWEAVE_XPU_AOT=ptl,bmg,bmg-g31

# setvars.sh puts the base image's own oneAPI runtime (libur_loader, ...) first on
# LD_LIBRARY_PATH. It does not match the libsycl.so.9 that the torch wheel installs into the
# venv, so `import torch` fails ("undefined symbol: urKernelSetArgLocal" with omix 0.5.0,
# urGraphGetIdExp / urDeviceWaitExp with the older bases). After sourcing it, the venv's lib
# directory goes back in front.

# 1a Build KVWeave wheel
RUN cp -r /src/kvweave /tmp/kvweave_quant_build
WORKDIR /tmp/kvweave_quant_build
RUN --mount=type=cache,target=/root/.cache/uv \
    set -eo pipefail && \
    source /opt/intel/oneapi/setvars.sh --force && \
    export LD_LIBRARY_PATH="${VIRTUAL_ENV}/lib:${LD_LIBRARY_PATH}" && \
    KVWEAVE_XPU=1 KVWEAVE_XPU_AOT="${KVWEAVE_XPU_AOT}" KVWEAVE_COMPILER=icpx pip wheel --no-build-isolation --no-deps . -w ${WHEELS} && \
    rm -rf build

# 1b Build LMCache wheel
# The tag is verified against a pinned commit SHA so a moved/re-tagged
# upstream ref cannot silently change what gets built and patched.
ARG LMCACHE_REF=v0.5.9
ARG LMCACHE_COMMIT=1f3b3a4732d912fb91d93828f83f2e374a234671
RUN git clone --branch "${LMCACHE_REF}" https://github.com/LMCache/LMCache.git /src/LMCache && \
    actual="$(git -C /src/LMCache rev-parse HEAD)" && \
    if [ "${actual}" != "${LMCACHE_COMMIT}" ]; then \
        echo "ERROR: LMCache ${LMCACHE_REF} resolved to ${actual}, expected ${LMCACHE_COMMIT}" >&2; \
        exit 1; \
    fi
WORKDIR /src/LMCache
RUN --mount=type=cache,target=/root/.cache/uv \
    set -eo pipefail && \
    source /opt/intel/oneapi/setvars.sh --force && \
    export LD_LIBRARY_PATH="${VIRTUAL_ENV}/lib:${LD_LIBRARY_PATH}" && \
    uv  pip install -r requirements/common.txt && \
    uv  pip install "grpcio==1.78.0" "grpcio-tools==1.78.0" "protobuf>=6.31.1,<7" && \
    git apply /src/kvweave/integration/lmcache/patches/lmcache-v0.5.9-to-kvweave.patch && \
    BUILD_WITH_SYCL=1 pip wheel --no-build-isolation --no-deps . -w ${WHEELS} && \
    rm -rf build

RUN ls -la ${WHEELS}/

FROM vllm/vllm-openai-xpu:v0.34.0

ARG http_proxy
ARG https_proxy
ARG no_proxy

# The base already exports PATH=/opt/venv/bin:... and DEVICE=xpu.
ENV PIP_EXTRA_INDEX_URL="https://download.pytorch.org/whl/xpu" \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    LD_LIBRARY_PATH="/opt/venv/lib:${LD_LIBRARY_PATH}" \
    VLLM_OFFLOAD_WEIGHTS_BEFORE_QUANT=1 \
    TORCH_LLM_ALLREDUCE=1 \
    VLLM_USE_V1=1 \
    W_LONG_MAX_MODEL_LEN=1 \
    VLLM_ALLOW_LONG_MAX_MODEL_LEN=1 \
    VLLM_WORKER_MULTIPROC_METHOD=spawn \
    LMCACHE_LOG_LEVEL=INFO \
    MODEL=Qwen3.5-9B \
    SERVE=Qwen3.5-9B \
    TP=1 \
    GPU_MEM_UTIL=0.5 \
    MAX_MODEL_LEN=8192 \
    DTYPE=float16 \
    QUANTIZATION=fp8 \
    KV_CACHE_DTYPE=auto \
    DEBUG=False \
    LMCACHE_MP_HOST=grpc://127.0.0.1 \
    LMCACHE_MP_PORT=6555 \
    LMCACHE_MP_HTTP_PORT=8090 \
    LMCACHE_MP_HTTP_HOST=127.0.0.1 \
    LMCACHE_MP_MQ_TIMEOUT=600 \
    LMCACHE_MP_HEARTBEAT_INTERVAL=15 \
    LMCACHE_MP_L2_ENABLE=true \
    LMCACHE_MP_L1_SIZE_GB=5 \
    LMCACHE_MP_EVICTION_POLICY=LRU \
    LMCACHE_MP_EVICTION_TRIGGER_WATERMARK=0.7 \
    LMCACHE_MP_EVICTION_RATIO=0.3 \
    LMCACHE_MP_SUPPORTED_TRANSFER_MODE=auto \
    LMCACHE_MP_SHM_NAME=lmcache_l1_pool_server \
    LMCACHE_MP_TRANSFER_MODE=engine_driven \
    LMCACHE_MP_L1_KVWEAVE_QUANT=1 \
    LMCACHE_MP_KVWEAVE_QUANT_DEVICE=xpu \
    LMCACHE_MP_KVWEAVE_NUM_THREADS=4 \
    LMCACHE_MP_KVWEAVE_QBIT=4 \
    LMCACHE_MP_KVWEAVE_SCALING_METHOD=per_channel \
    LMCACHE_MP_KVWEAVE_RH=1 \
    LMCACHE_MP_KVWEAVE_ASYM=1 \
    LMCACHE_MP_KVWEAVE_PRECOND=1 \
    LMCACHE_MP_KVWEAVE_LINEAR_QUANT_ENABLED=1 \
    LMCACHE_MP_KVWEAVE_LINEAR_MAX_SIZE_RATIO=1.20 \
    LMCACHE_MP_KVWEAVE_LINEAR_ASYM=0 \
    LMCACHE_MP_KVWEAVE_CONV_QUANT_ENABLED=1 \
    LMCACHE_MP_KVWEAVE_CONV_SCALING_METHOD=per_token \
    LMCACHE_MP_KVWEAVE_CONV_QBIT=4 \
    LMCACHE_MP_KVWEAVE_SSM_QUANT_ENABLED=1 \
    LMCACHE_MP_KVWEAVE_SSM_SCALING_METHOD=per_token \
    LMCACHE_MP_KVWEAVE_SSM_CODEC=default \
    LMCACHE_MP_KVWEAVE_SSM_QBIT=4

WORKDIR /opt/kvweave
COPY --from=builder /src/kvweave ./kvweave
COPY --from=builder /src/LMCache ./LMCache

RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,from=builder,source=/wheels,target=/wheels \
    pip install --no-deps /wheels/kvweave*.whl && \
    pip install --no-deps /wheels/lmcache*.whl && \
    pip install -r /opt/kvweave/LMCache/requirements/common.txt && \
    pip install "grpcio==1.78.0" "grpcio-tools==1.78.0" "protobuf>=6.31.1,<7"

RUN cat <<'EOF' > /usr/local/bin/start-lmcache-vllm.sh
#!/usr/bin/env bash
set -euo pipefail

cleanup() {
    if [[ -n "${lmcache_pid:-}" ]]; then
        kill "${lmcache_pid}" 2>/dev/null || true
    fi
}
trap cleanup EXIT INT TERM

if block_size_output="$(python3 /opt/kvweave/kvweave/tests/calc_vllm_block_size.py \
    "${MODEL:-Qwen3.5-9B}" \
    --dtype "${DTYPE:-float16}" \
    --tp-size "${TP:-1}" \
    --block-size "${VLLM_INITIAL_BLOCK_SIZE:-64}" \
    --ma-mode align \
    --kv-cache-dtype "${KV_CACHE_DTYPE:-auto}" \
    --enable-prefix-caching)"; then
    block_size="$(printf '%s\n' "${block_size_output}" \
        | awk -F': ' '/^vLLM block size[[:space:]]*:/ {print $2}' \
        | awk '{print $1}')"
else
    block_size=""
fi
if [[ ! "${block_size}" =~ ^[0-9]+$ ]] || (( block_size <= 0 )); then
    echo "WARNING: failed to obtain vLLM block size; using default 1024" >&2
    printf '%s\n' "${block_size_output:-}" >&2
    block_size=1024
fi
echo "Using calculated vLLM block size: ${block_size} tokens"
if [[ -n "${VLLM_BLOCK_SIZE_OVERRIDE:-}" ]]; then
    block_size="${VLLM_BLOCK_SIZE_OVERRIDE}"
    echo "Overriding block size via VLLM_BLOCK_SIZE_OVERRIDE: ${block_size} tokens (lmcache chunk size / vllm block size / max_num_batched_tokens)"
fi

lmcache_chunk_size="${block_size}"
if [[ "${MODEL,,}" == *gemma* ]]; then
    lmcache_chunk_size=$(( block_size * 2 ))
    echo "Detected gemma model (${MODEL}); using lmcache chunk size: ${lmcache_chunk_size} tokens"
fi

lmcache_args=(
    --port "${LMCACHE_MP_PORT:-6555}"
    --http-host "${LMCACHE_MP_HTTP_HOST:-127.0.0.1}"
    --http-port "${LMCACHE_MP_HTTP_PORT:-8090}"
    --l1-size-gb "${LMCACHE_MP_L1_SIZE_GB:-1}"
    --eviction-policy "${LMCACHE_MP_EVICTION_POLICY:-LRU}"
    --eviction-trigger-watermark "${LMCACHE_MP_EVICTION_TRIGGER_WATERMARK:-0.7}"
    --eviction-ratio "${LMCACHE_MP_EVICTION_RATIO:-0.3}"
    --chunk-size "${lmcache_chunk_size}"
    --supported-transfer-mode "${LMCACHE_MP_SUPPORTED_TRANSFER_MODE:-auto}"
    --shm-name "${LMCACHE_MP_SHM_NAME:-lmcache_l1_pool_server}"
    # Always allocate the whole L1 pool up front. A lazily allocated L1 cannot be shared
    # with the workers, so LMCache would silently disable the SHM engine-driven transport
    # and fall back to inline transfers.
    --no-l1-use-lazy
)
l2_enable="${LMCACHE_MP_L2_ENABLE:-true}"
if [[ "${l2_enable,,}" == "true" ]]; then
    lmcache_args+=(--l2-adapter '{"type": "fs", "base_path": "/lmcache_disk"}')
fi

vllm_env=()
debug_enabled="${DEBUG:-False}"
if [[ "${debug_enabled,,}" == "true" ]]; then
    vllm_env+=(VLLM_SERVER_DEV_MODE=1)
fi

kv_cache_memory_args=()
if [[ -n "${KV_CACHE_MEMORY_BYTES:-}" ]]; then
    kv_cache_memory_args+=(--kv-cache-memory-bytes "${KV_CACHE_MEMORY_BYTES}G")
fi

# SSM_CODEC=svd with SVD_WEIGHTS=diag needs a weight table.  Use WEIGHTS_PATH or a bundled table when there is one; otherwise generate
# one from the served model and the corpus in GDN_CALIBRATION_CORPUS (once; it is reused on restarts so that stored payloads stay
# decodable) before any server starts, and abort with a clear message when there is no corpus.
if [[ "${LMCACHE_MP_KVWEAVE_SSM_CODEC:-default}" == "svd" && "${LMCACHE_MP_KVWEAVE_SSM_SVD_WEIGHTS:-diag}" == "diag" ]]; then
    if [[ -n "${LMCACHE_MP_KVWEAVE_SSM_SVD_WEIGHTS_PATH:-}" ]]; then
        if [[ ! -f "${LMCACHE_MP_KVWEAVE_SSM_SVD_WEIGHTS_PATH}" ]]; then
            echo "ERROR: LMCACHE_MP_KVWEAVE_SSM_SVD_WEIGHTS_PATH does not exist: ${LMCACHE_MP_KVWEAVE_SSM_SVD_WEIGHTS_PATH}" >&2
            exit 1
        fi
    elif ! python3 -c "import os,sys; from kvweave.gdn.weights import default_table_path; sys.exit(0 if os.path.isfile(default_table_path()) else 1)"; then
        gdn_table="${GDN_TABLE_DIR:-/gdn_tables}/$(basename "${MODEL}" | tr 'A-Z' 'a-z')_diag_eps0.01.pt"
        if [[ ! -f "${gdn_table}" ]]; then
            if [[ -z "${GDN_CALIBRATION_CORPUS:-}" || -z "$(ls -A "${GDN_CALIBRATION_CORPUS}" 2>/dev/null)" ]]; then
                echo "ERROR: SSM_CODEC=svd with SVD_WEIGHTS=diag needs a weight table for ${MODEL}, but none was found" \
                     "and GDN_CALIBRATION_CORPUS is unset or empty (${GDN_CALIBRATION_CORPUS:-<unset>})." >&2
                echo "       Set GDN_CALIBRATION_CORPUS to a directory of .txt/.md/.jsonl documents, or set" \
                     "LMCACHE_MP_KVWEAVE_SSM_SVD_WEIGHTS_PATH, or use LMCACHE_MP_KVWEAVE_SSM_SVD_WEIGHTS=none." >&2
                exit 1
            fi
            echo "No weight table for ${MODEL}; generating ${gdn_table} from ${GDN_CALIBRATION_CORPUS} (takes minutes)"
            # shellcheck disable=SC2086
            python3 -m kvweave.gdn.calibrate --model "${MODEL}" --corpus "${GDN_CALIBRATION_CORPUS}" \
                --out "${gdn_table}" --eps 0.01 ${GDN_CALIBRATION_ARGS:-}
        fi
        export LMCACHE_MP_KVWEAVE_SSM_SVD_WEIGHTS_PATH="${gdn_table}"
        echo "Using weight table ${gdn_table}"
    fi
fi

# Remove a stale pool file: with --ipc=host the container shares the host's /dev/shm.
rm -f "/dev/shm/${LMCACHE_MP_SHM_NAME:-lmcache_l1_pool_server}" 2>/dev/null || true
LMCACHE_LOG_LEVEL="${LMCACHE_LOG_LEVEL:-INFO}" \
lmcache server "${lmcache_args[@]}" &
lmcache_pid=$!

ready=0
for _ in $(seq 1 60); do
    if python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${LMCACHE_MP_HTTP_PORT:-8090}/healthcheck', timeout=1).read()" >/dev/null 2>&1; then
        ready=1
        break
    fi
    sleep 1
done

if [[ "${ready}" != "1" ]]; then
    echo "ERROR: LMCache MP server did not become healthy" >&2
    exit 1
fi

exec env \
    "${vllm_env[@]}" \
    VLLM_OFFLOAD_WEIGHTS_BEFORE_QUANT="${VLLM_OFFLOAD_WEIGHTS_BEFORE_QUANT:-1}" \
    TORCH_LLM_ALLREDUCE="${TORCH_LLM_ALLREDUCE:-1}" \
    VLLM_USE_V1="${VLLM_USE_V1:-1}" \
    W_LONG_MAX_MODEL_LEN="${W_LONG_MAX_MODEL_LEN:-1}" \
    VLLM_WORKER_MULTIPROC_METHOD="${VLLM_WORKER_MULTIPROC_METHOD:-spawn}" \
    LMCACHE_LOG_LEVEL="${LMCACHE_LOG_LEVEL:-INFO}" \
    python3 -m vllm.entrypoints.openai.api_server \
        --model "${MODEL:-Qwen3.5-9B}" \
        --dtype "${DTYPE:-float16}" \
        --enforce-eager \
        --port 8000 \
        --block-size "${block_size}" \
        --gpu-memory-util "${GPU_MEM_UTIL:-0.5}" \
        --trust-remote-code \
        --enable-prefix-caching \
        --enable-prompt-tokens-details \
        --mamba-cache-mode align \
        --max_num_batched_tokens="${MAX_NUM_BATCHED_TOKENS:-${block_size}}" \
        --max_model_len "${MAX_MODEL_LEN:-8192}" \
        -tp="${TP:-1}" \
        --quantization "${QUANTIZATION:-fp8}" \
        --kv-cache-dtype "${KV_CACHE_DTYPE:-auto}" \
        "${kv_cache_memory_args[@]}" \
        --served-model-name "${SERVE:-Qwen3.5-9B}" \
        --kv-transfer-config "{\"kv_connector\":\"LMCacheMPConnector\",\"kv_role\":\"kv_both\",\"kv_connector_extra_config\":{\"lmcache.mp.host\":\"${LMCACHE_MP_HOST:-grpc://127.0.0.1}\",\"lmcache.mp.port\":${LMCACHE_MP_PORT:-6555},\"lmcache.mp.use_vmm_api\":false}}"
EOF

RUN chmod +x /usr/local/bin/start-lmcache-vllm.sh

# UID/GID 1000 already exists in the base image (Ubuntu 24.04's default
# non-root user); reuse it by numeric ID instead of creating a new one.
RUN chown -R 1000:1000 /opt/kvweave

USER 1000

# Model load can take several minutes; the vLLM OpenAI server exposes /health
# on the in-container port 8000 once it is ready to serve.
HEALTHCHECK --interval=30s --timeout=5s --start-period=900s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)" || exit 1

ENTRYPOINT ["/usr/local/bin/start-lmcache-vllm.sh"]
