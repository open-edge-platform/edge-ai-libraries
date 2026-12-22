#
# Apache v2 license
# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#

FROM influxdb:3.12.3-core AS influxdb3

FROM debian:trixie-slim

USER root

ARG TIMESERIES_UID=2999
ARG TIMESERIES_USER_NAME=timeseries_user

RUN groupadd --gid "${TIMESERIES_UID}" "${TIMESERIES_USER_NAME}" && \
    useradd --no-log-init --system --uid "${TIMESERIES_UID}" \
        --gid "${TIMESERIES_UID}" --create-home "${TIMESERIES_USER_NAME}"

COPY --from=influxdb3 /usr/bin/influxdb3 /usr/bin/influxdb3
COPY --from=influxdb3 /usr/bin/entrypoint.sh /usr/bin/entrypoint.sh
COPY --from=influxdb3 /usr/lib/influxdb3 /usr/lib/influxdb3

ENV INFLUXDB_VERSION=3.12.3 \
    INFLUXDB3_PLUGIN_DIR=/plugins \
    INFLUXDB3_DATA_DIR=/home/influxdb3/.influxdb3 \
    INFLUXDB3_SERVE_INVOCATION_METHOD=docker-hub \
    INFLUXDB_IOX_DB_DIR=/var/lib/influxdb3 \
    INFLUXDB3_LOG_FILTER=info

WORKDIR /app

RUN apt-get update && \
    apt-get upgrade -y --no-install-recommends && \
    apt-get install -y --no-install-recommends \
    bash ca-certificates gettext-base hardlink python3 python3-venv curl intel-gpu-tools libgomp1 libnuma1 ocl-icd-libopencl1 && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/* /root/.cache/pip

RUN IGC_RELEASE_TAG="v2.38.2" && \
    IGC_DEB_VERSION="2.38.2+22051" && \
    COMPUTE_RUNTIME_RELEASE_TAG="26.27.39122.11" && \
    LIBIGDGMM_DEB_VERSION="22.10.0" && \
    mkdir /tmp/gpu_deps && cd /tmp/gpu_deps && \
    curl --fail -L -O "https://github.com/intel/intel-graphics-compiler/releases/download/${IGC_RELEASE_TAG}/intel-igc-core-2_${IGC_DEB_VERSION}_amd64.deb" && \
    curl --fail -L -O "https://github.com/intel/intel-graphics-compiler/releases/download/${IGC_RELEASE_TAG}/intel-igc-opencl-2_${IGC_DEB_VERSION}_amd64.deb" && \
    curl --fail -L -O "https://github.com/intel/compute-runtime/releases/download/${COMPUTE_RUNTIME_RELEASE_TAG}/intel-ocloc_${COMPUTE_RUNTIME_RELEASE_TAG}-0_amd64.deb" && \
    curl --fail -L -O "https://github.com/intel/compute-runtime/releases/download/${COMPUTE_RUNTIME_RELEASE_TAG}/intel-opencl-icd_${COMPUTE_RUNTIME_RELEASE_TAG}-0_amd64.deb" && \
    curl --fail -L -O "https://github.com/intel/compute-runtime/releases/download/${COMPUTE_RUNTIME_RELEASE_TAG}/libigdgmm12_${LIBIGDGMM_DEB_VERSION}_amd64.deb" && \
    curl --fail -L -O "https://github.com/intel/compute-runtime/releases/download/${COMPUTE_RUNTIME_RELEASE_TAG}/libze-intel-gpu1_${COMPUTE_RUNTIME_RELEASE_TAG}-0_amd64.deb" && \
    apt-get install -y --no-install-recommends ./*.deb && \
    rm -rf /tmp/gpu_deps && \
    apt-get clean && rm -rf /var/lib/apt/lists/* /tmp/*

COPY ./requirements.txt .

RUN python3 -m venv /opt/tsam-venv && \
    /opt/tsam-venv/bin/pip install --no-cache-dir --upgrade pip && \
    /opt/tsam-venv/bin/pip install --no-cache-dir -r requirements.txt && \
    find /opt/tsam-venv/lib -maxdepth 1 \( \
        -name 'libintelocl.so*' -o \
        -name 'libomptarget.so*' -o -name 'libomptarget.sycl.wrap.so*' -o -name 'libpstloffload.so*' -o \
        -name 'libsycl-jit.so*' -o -name 'libcommon_clang.so*' -o -name 'icx-lto.so*' -o \
        -name 'clbltfn*.rtl' -o -name 'libocl_svml_*.so*' \
    \) -delete && \
    rm -rf /opt/tsam-venv/lib/clang /opt/tsam-venv/opt/compiler/lib/libomptarget-opencl*.bc && \
    hardlink --ignore-time /opt/tsam-venv/lib && \
    find /opt/tsam-venv/lib -maxdepth 1 -type f \( -name '*.dbg' -o -name '*.a' -o -name '*-gdb.py' \) -delete && \
    rm -rf /opt/tsam-venv/lib/__pycache__
ENV PATH="/opt/tsam-venv/bin:${PATH}"

COPY ./src/opcua_alerts.py ./src/mqtt_alerts.py ./src/influxdb3_backend.py ./src/common_utils.py ./src/main.py /app/

#Copying for Core Pinning
COPY ./docker/run.sh /app/
COPY ./docker/detect-cores.sh /app/
RUN chmod +x /app/run.sh /app/detect-cores.sh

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
        apt-get update && apt-get install -y --no-install-recommends gcc libffi-dev python3-dev && \
        # Download python package sources with relevant licenses \
        pip freeze | cut -d= -f1 | while read pkg; do \
            meta=$(pip show $pkg 2>/dev/null); \
            lic=$(echo "$meta" | grep -i '^License:' | grep -E 'MPL|GPL|General Public License|EPL|Eclipse Public License|CDDL|LGPL'); \
            if [ ! -z "$lic" ]; then \
                echo "Downloading source for $pkg with license: $lic"; \
                pip download --no-binary :all: $pkg || true; \
            fi; \
        done; \
        apt-get remove --purge -y gcc libffi-dev python3-dev; \
    fi

WORKDIR /app
# Remove git and clean up to reduce image size
# Clean up without breaking Intel GPU packages
RUN rm -rf /var/lib/apt/lists/* \
           /root/.cache/pip

RUN chown -R "${TIMESERIES_USER_NAME}:${TIMESERIES_USER_NAME}" /app
USER ${TIMESERIES_USER_NAME}



# Simple healthcheck to verify container is running
HEALTHCHECK --interval=5m CMD exit 0

# Optional CPU core pinning behavior:
# - Set CORE_PINNING to control which CPU cores the service should prefer.
# - Supported values:
#     * "e-cores"  : prefer efficiency cores
#     * "p-cores"  : prefer performance cores
#     * "lp-cores" : prefer low-power cores (if available)
# - If CORE_PINNING is unset or empty, no explicit core pinning policy is applied.
# The run.sh script uses detect-cores.sh together with CORE_PINNING (if set)
# to determine and apply the appropriate core affinity at container startup.
ENTRYPOINT ["./run.sh"]
CMD []
