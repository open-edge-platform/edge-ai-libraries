# Copyright (C) 2024 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
FROM python:3.11-slim AS python-base

ARG UID=1000
ARG GID=1000

# Install the Intel GPU user-space stack: the compute-runtime Level Zero GPU driver and
# OpenCL ICD, the graphics compiler (IGC) and gmmlib, from their GitHub releases.
ARG GPU_COMPUTE_RUNTIME_VERSION="26.40.40196.8"
ARG GPU_IGC_VERSION="2.42.6"
ARG GPU_IGC_BUILD="23070"
ARG GPU_GMMLIB_VERSION="22.10.2"

RUN mkdir -p /tmp/gpu_deps && cd /tmp/gpu_deps && \
    apt-get update && apt-get install -y --no-install-recommends libnuma1 ocl-icd-libopencl1 curl ca-certificates && \
    curl -fL --retry 5 --retry-delay 5 --retry-all-errors -O https://github.com/intel/intel-graphics-compiler/releases/download/v${GPU_IGC_VERSION}/intel-igc-core-2_${GPU_IGC_VERSION}+${GPU_IGC_BUILD}_amd64.deb && \
    curl -fL --retry 5 --retry-delay 5 --retry-all-errors -O https://github.com/intel/intel-graphics-compiler/releases/download/v${GPU_IGC_VERSION}/intel-igc-opencl-2_${GPU_IGC_VERSION}+${GPU_IGC_BUILD}_amd64.deb && \
    curl -fL --retry 5 --retry-delay 5 --retry-all-errors -O https://github.com/intel/compute-runtime/releases/download/${GPU_COMPUTE_RUNTIME_VERSION}/intel-ocloc_${GPU_COMPUTE_RUNTIME_VERSION}-0_amd64.deb && \
    curl -fL --retry 5 --retry-delay 5 --retry-all-errors -O https://github.com/intel/compute-runtime/releases/download/${GPU_COMPUTE_RUNTIME_VERSION}/intel-opencl-icd_${GPU_COMPUTE_RUNTIME_VERSION}-0_amd64.deb && \
    curl -fL --retry 5 --retry-delay 5 --retry-all-errors -O https://github.com/intel/compute-runtime/releases/download/${GPU_COMPUTE_RUNTIME_VERSION}/libigdgmm12_${GPU_GMMLIB_VERSION}_amd64.deb && \
    curl -fL --retry 5 --retry-delay 5 --retry-all-errors -O https://github.com/intel/compute-runtime/releases/download/${GPU_COMPUTE_RUNTIME_VERSION}/libze-intel-gpu1_${GPU_COMPUTE_RUNTIME_VERSION}-0_amd64.deb && \
    dpkg -i ./*.deb && cd / && rm -Rf /tmp/gpu_deps && \
    ldconfig && \
    test -e /usr/lib/x86_64-linux-gnu/libze_intel_gpu.so.1 && \
    test -e /etc/OpenCL/vendors/intel.icd && \
    apt-get purge -y curl && apt-get autoremove -y && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Install the Intel NPU user-space stack: the NPU
# driver/compiler/firmware plus the oneAPI Level Zero loader (libze1). The
# loader is mandatory — without libze_loader.so.1 the NPU plugin cannot
# enumerate the device. The final test fails the build if it is missing.
ARG NPU_DRIVER_VERSION="1.39.1"
ARG NPU_DRIVER_BUILD="v1.39.1.20261119-44517102376-ubuntu2404"
ARG LEVEL_ZERO_VERSION="1.34.0-1~24.04~ppa1"
ARG LEVEL_ZERO_PPA_SNAPSHOT="20261110T100000Z"

RUN mkdir -p /tmp/npu_deps && cd /tmp/npu_deps \
    && echo "Installing Intel NPU driver version ${NPU_DRIVER_VERSION}" \
    && apt-get update && apt-get install -y --no-install-recommends curl ca-certificates libtbb12 \
    && curl -L --retry 5 --retry-delay 5 --retry-all-errors -O https://github.com/intel/linux-npu-driver/releases/download/v${NPU_DRIVER_VERSION}/linux-npu-driver-${NPU_DRIVER_BUILD}.tar.gz \
    && tar -xf linux-npu-driver-${NPU_DRIVER_BUILD}.tar.gz \
    && curl -L --retry 5 --retry-delay 5 --retry-all-errors -O https://snapshot.ppa.launchpadcontent.net/kobuk-team/intel-graphics/ubuntu/${LEVEL_ZERO_PPA_SNAPSHOT}/pool/main/l/level-zero-loader/libze1_${LEVEL_ZERO_VERSION}_amd64.deb \
    && dpkg -i ./*.deb \
    && ldconfig \
    && test -e /usr/lib/x86_64-linux-gnu/libze_loader.so.1 \
    && rm -rf /tmp/npu_deps /var/lib/apt/lists/*

# Setting env vars for python and pip
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=off \
    PIP_DISABLE_PIP_VERSION_CHECK=on \
    PIP_DEFAULT_TIMEOUT=100 \
    # Location where packages gets installed
    SETUP_PATH="/opt/projsetup" \
    # Location where virtual env is created
    VENV_PATH="/opt/projsetup/.venv"

# Add venv to path
ENV PATH="$VENV_PATH/bin:$PATH"

# Upgrade pip and setuptools to the latest version to fix vuln
RUN /usr/local/bin/pip install --upgrade --no-cache-dir pip==26.1.2 setuptools wheel

# Create a non-root user
RUN groupadd -g ${GID} appuser && \
    useradd -m -s /bin/bash -u ${UID} -g ${GID} appuser && \
    chown -R appuser:appuser $HOME


FROM python-base AS builder-base
RUN apt-get update && apt-get install --no-install-recommends -y curl build-essential

# Install uv from official image
COPY --from=ghcr.io/astral-sh/uv:0.11.21 /uv /usr/local/bin/uv

WORKDIR $SETUP_PATH
COPY pyproject.toml uv.lock ./
RUN uv venv "$VENV_PATH"
ENV UV_PROJECT_ENVIRONMENT="$VENV_PATH"
# Install runtime deps from pyproject dependency groups.
RUN uv sync --no-dev --group openvino --no-install-project

# `dev` image is used during development / testing
FROM python-base AS dev
ENV FASTAPI_ENV=development

WORKDIR $SETUP_PATH

# Copy uv and the virtual env to current image
COPY --from=builder-base /usr/local/bin/uv /usr/local/bin/uv
COPY --from=builder-base $SETUP_PATH $SETUP_PATH

ENV UV_PROJECT_ENVIRONMENT="$VENV_PATH"

# Install test/openvino/ollama groups on top of runtime/openvino deps.
RUN uv sync --group openvino --group test --group ollama --no-install-project

# Source code will be mounted here
WORKDIR /app

USER appuser

EXPOSE 8888

CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8888", "--reload"]


# `prod` image used for runtime
FROM python-base AS prod
ENV FASTAPI_ENV=production

WORKDIR /my-app

RUN apt-get update && apt-get install --no-install-recommends --fix-missing -y \
    libmagic-dev && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Copy the virtual env and dependency metadata
COPY --from=builder-base $SETUP_PATH $SETUP_PATH


# Prepare directories for model cache and config
RUN mkdir -p /tmp/model_cache /tmp/model_config

# Copy application code and model config
COPY app ./app
COPY model_config/sample/openvino_template.yaml /tmp/model_config/default_model.yaml

# Set ownership to appuser
RUN chown -R appuser:appuser /my-app /tmp/model_cache /tmp/model_config

# Optionally download copyleft sources if requested
ARG COPYLEFT_SOURCES=false
RUN if [ "$COPYLEFT_SOURCES" = "true" ]; then \
    apt-get update && \
    # Get list of installed deb packages with copyleft licenses \
    sed -Ei 's/# deb-src /deb-src /' /etc/apt/sources.list && \
    apt-get update && \
    mkdir -p /copyleft_sources/deb && cd /copyleft_sources/deb && \
    echo -n $null > copyleft_package_list.txt && \
    for package in $(dpkg -l | awk '/^ii/ {print $2}' | cut -d: -f1); do \
    grep -l 'Copyleft\|GPL\|LGPL\|EPL\|MPL\|CDDL' /usr/share/doc/${package}/copyright; \
    exit_status=$?; \
    if [ $exit_status -eq 0 ]; then \
    echo $package >> copyleft_package_list.txt; \
    apt-get source -q --download-only $package; \
    fi; \
    done; \
    # Get source code for installed Python packages with copyleft licenses \
    mkdir -p /copyleft_sources/python && \
    cd /copyleft_sources/python && \
    apt-get update && apt-get install -y --no-install-recommends gcc build-essential libffi-dev python3-dev && \
    # Download python package sources with relevant licenses \
    $VENV_PATH/bin/pip freeze | cut -d= -f1 | while read pkg; do \
    meta=$($VENV_PATH/bin/pip show $pkg 2>/dev/null); \
    lic=$(echo "$meta" | grep -i '^License:' | grep -E 'MPL|GPL|General Public License|EPL|Eclipse Public License|CDDL|LGPL'); \
    if [ ! -z "$lic" ]; then \
    echo "Downloading source for $pkg with license: $lic"; \
    $VENV_PATH/bin/pip download --no-binary :all: $pkg || true; \
    fi; \
    done; \
    apt-get remove --purge -y gcc build-essential libffi-dev python3-dev; \
    fi

USER appuser

EXPOSE 8888

CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8888"]
