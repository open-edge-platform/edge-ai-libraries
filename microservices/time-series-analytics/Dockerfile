#
# Apache v2 license
# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#

ARG PYTHON_VERSION

FROM quay.io/influxdb/cross-builder:go1.27.3-latest AS kapacitor-build

ARG KAPACITOR_VERSION
RUN git clone --depth 1 --branch v${KAPACITOR_VERSION} \
    https://github.com/influxdata/kapacitor.git /tmp/kapacitor && \
    cd /tmp/kapacitor && \
    go get github.com/prometheus/client_golang@v1.11.1 && \
    go mod edit -replace=github.com/prometheus/common@v0.26.0=github.com/prometheus/common@v0.20.0 && \
    go get \
        golang.org/x/crypto@v0.58.0 \
        golang.org/x/net@v0.62.0 \
        github.com/go-jose/go-jose/v4@v4.1.6 \
        github.com/klauspost/compress@v1.18.7 \
        go.opentelemetry.io/otel/sdk@v1.45.0 && \
    go mod tidy && \
    python3 build.py --no-get --platform linux --arch amd64 \
        --version "${KAPACITOR_VERSION}" --outdir /tmp/kapacitor-bin && \
    strip --strip-unneeded /tmp/kapacitor-bin/kapacitord /tmp/kapacitor-bin/kapacitor

FROM python:${PYTHON_VERSION}-slim AS python-runtime
RUN python -m pip uninstall -y pip && \
    rm -f /usr/local/bin/pip /usr/local/bin/pip3 && \
    rm -rf "$(python -c 'import sysconfig; print(sysconfig.get_path("stdlib"))')/ensurepip"

FROM scratch AS runtime
COPY --from=python-runtime / /
COPY --from=ghcr.io/astral-sh/uv:0.12.9@sha256:8b940d3a9d65bed080436972241af2e21c84b5e8c9193f7014ed71479ee795ff /uv /usr/local/bin/uv
ENV LANG=C.UTF-8 UV_SYSTEM_CERTS=true UV_PYTHON_DOWNLOADS=never

# Security upgrades for known CVEs
RUN apt-get update && \
    apt-get upgrade -y --no-install-recommends \
        libsystemd0 libudev1 libcap2 \
        libc6 libc-bin \
        curl libcurl4t64 \
        libglib2.0-0t64 \
        sed && \
    apt-get install -y --no-install-recommends --only-upgrade zlib1g libc-bin libc6 && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install necessary runtime packages
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    intel-gpu-tools libgomp1 && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/* /root/.cache/pip

# Install the Kapacitor daemon and CLI without the Debian package
COPY --from=kapacitor-build /tmp/kapacitor-bin/kapacitord /tmp/kapacitor-bin/kapacitor /usr/bin/

# Copy the Python UDF agent from the Kapacitor source used for the binaries
COPY --from=kapacitor-build /tmp/kapacitor/udf/agent/py /app/kapacitor_python

# Install the Intel GPU driver stack from pinned .deb URLs (compute-runtime
# 26.27.39122 + matching IGC/libigdgmm releases). Bump all four version
# variables together when upgrading the driver.
RUN IGC_RELEASE_TAG="v2.38.2" && \
    IGC_DEB_VERSION="2.38.2+22051" && \
    COMPUTE_RUNTIME_RELEASE_TAG="26.27.39122.11" && \
    LIBIGDGMM_DEB_VERSION="22.10.0" && \
    apt-get update && \
    apt-get install -y --no-install-recommends libnuma1 ocl-icd-libopencl1 && \
    rm -rf /var/lib/apt/lists/* && \
    mkdir /tmp/gpu_deps && cd /tmp/gpu_deps && \
    curl --fail -L -O "https://github.com/intel/intel-graphics-compiler/releases/download/${IGC_RELEASE_TAG}/intel-igc-core-2_${IGC_DEB_VERSION}_amd64.deb" && \
    curl --fail -L -O "https://github.com/intel/intel-graphics-compiler/releases/download/${IGC_RELEASE_TAG}/intel-igc-opencl-2_${IGC_DEB_VERSION}_amd64.deb" && \
    curl --fail -L -O "https://github.com/intel/compute-runtime/releases/download/${COMPUTE_RUNTIME_RELEASE_TAG}/intel-ocloc_${COMPUTE_RUNTIME_RELEASE_TAG}-0_amd64.deb" && \
    curl --fail -L -O "https://github.com/intel/compute-runtime/releases/download/${COMPUTE_RUNTIME_RELEASE_TAG}/intel-opencl-icd_${COMPUTE_RUNTIME_RELEASE_TAG}-0_amd64.deb" && \
    curl --fail -L -O "https://github.com/intel/compute-runtime/releases/download/${COMPUTE_RUNTIME_RELEASE_TAG}/libigdgmm12_${LIBIGDGMM_DEB_VERSION}_amd64.deb" && \
    curl --fail -L -O "https://github.com/intel/compute-runtime/releases/download/${COMPUTE_RUNTIME_RELEASE_TAG}/libze-intel-gpu1_${COMPUTE_RUNTIME_RELEASE_TAG}-0_amd64.deb" && \
    dpkg -i ./*.deb && rm -rf /tmp/gpu_deps && \
    apt-get clean && rm -rf /var/lib/apt/lists/* /tmp/*

ARG TIMESERIES_UID
ARG TIMESERIES_USER_NAME

# Create non-root user and group in a single layer for smaller image and better caching
RUN groupadd --gid $TIMESERIES_UID $TIMESERIES_USER_NAME && \
    useradd --no-log-init --system --uid $TIMESERIES_UID --gid $TIMESERIES_UID --create-home $TIMESERIES_USER_NAME

COPY ./requirements.txt .

# Cleanup must happen in this same layer to actually reduce image size.
# Wheels ship soname aliases as full copies; hardlink stores them once.
#
# The oneAPI/DPC++ runtime wheels pulled in by scikit-learn-intelex-gpu also
# bundle components that duplicate the GPU driver stack installed above via
# the pinned .deb install above (intel-igc-core/opencl, intel-opencl-icd,
# libze-intel-gpu1), or that oneDAL/oneMKL GPU execution never exercises:
#   - intel_opencl_rt's CPU OpenCL runtime (libintelocl*) - GPU OpenCL ICD
#     already comes from the system driver; CPU paths use daal directly.
#   - the OpenMP GPU-offload runtime (libomptarget*, libpstloffload*) - GPU
#     offload here goes through SYCL/Level-Zero, not OpenMP `target` offload.
#   - the online JIT/AOT SYCL kernel compiler (libsycl-jit*, libcommon_clang*,
#     icx-lto.so, clbltfn*.rtl, libocl_svml_*, clang resource headers) -
#     oneDAL/oneMKL GPU kernels ship precompiled; the real device compiler
#     (intel-igc-*) is already installed system-wide.
RUN uv pip install --system --no-cache --link-mode copy -r requirements.txt && \
    find /usr/local/lib -maxdepth 1 \( \
        -name 'libintelocl.so*' -o \
        -name 'libomptarget.so*' -o -name 'libomptarget.sycl.wrap.so*' -o -name 'libpstloffload.so*' -o \
        -name 'libsycl-jit.so*' -o -name 'libcommon_clang.so*' -o -name 'icx-lto.so*' -o \
        -name 'clbltfn*.rtl' -o -name 'libocl_svml_*.so*' \
    \) -delete && \
    rm -rf /usr/local/lib/clang /usr/local/opt/compiler/lib/libomptarget-opencl*.bc && \
    hardlink --ignore-time /usr/local/lib && \
    find /usr/local/lib -maxdepth 1 -type f \( -name '*.dbg' -o -name '*.a' -o -name '*-gdb.py' \) -delete && \
    rm -rf /usr/local/lib/__pycache__

# Set environment variables in a single ENV instruction for better layer caching
ENV PYTHONPATH="$PYTHONPATH:/tmp/py_package:/app/kapacitor_python/"

# Adding classifier program
# Copy Python source files in a single layer for better caching
COPY ./src/classifier_startup.py ./src/opcua_alerts.py ./src/main.py ./src/common_utils.py /app/

COPY ./config/kapacitor*.conf /app/config/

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
        uv pip freeze --system | cut -d= -f1 | while read pkg; do \
            meta=$(python -c 'from importlib.metadata import metadata; import sys; print(metadata(sys.argv[1]).get("License", ""))' "$pkg"); \
            lic=$(printf '%s\n' "$meta" | grep -E 'MPL|GPL|General Public License|EPL|Eclipse Public License|CDDL|LGPL'); \
            if [ ! -z "$lic" ]; then \
                echo "Downloading source for $pkg with license: $lic"; \
                UV_CACHE_DIR=/tmp/copyleft-uv-cache uv tool run --python /usr/local/bin/python \
                    --from pip pip download --no-binary :all: "$pkg" || true; \
            fi; \
        done; \
        rm -rf /tmp/copyleft-uv-cache && \
        apt-get remove --purge -y gcc libffi-dev python3-dev; \
    fi

WORKDIR /app
# Remove git and clean up to reduce image size
# Clean up without breaking Intel GPU packages
RUN rm -rf /var/lib/apt/lists/* \
           /tmp/* \
           /var/tmp/* \
           /root/.cache/pip \
           /timeseries_user/.cache/pip || true

RUN python - <<'PY'
import json
import shutil
import sys
import sysconfig
from pathlib import Path
from zipfile import ZipFile
import pip

if sys.version_info < (3, 14):
    raise SystemExit("Removing pip's legacy metadata backend requires Python 3.14+")

legacy_requirement = "setuptools==70.3.0"
legacy_purl = "pkg:pypi/setuptools@70.3.0"
vendor = Path(pip.__file__).parent / "_vendor"
vendor_manifest = vendor / "vendor.txt"
requirements = vendor_manifest.read_text().splitlines(keepends=True)

if any(line.strip() == legacy_requirement for line in requirements):
    shutil.rmtree(vendor / "pkg_resources")
    vendor_manifest.write_text(
        "".join(
            line for line in requirements if line.strip() != legacy_requirement
        )
    )
    sbom_path = vendor / "bom.cdx.json"
    sbom = json.loads(sbom_path.read_text())
    sbom["components"] = [
        component for component in sbom["components"] if component.get("purl") != legacy_purl
    ]
    sbom["dependencies"] = [
        dependency for dependency in sbom["dependencies"] if dependency["ref"] != legacy_purl
    ]
    for dependency in sbom["dependencies"]:
        if "dependsOn" in dependency:
            dependency["dependsOn"] = [ref for ref in dependency["dependsOn"] if ref != legacy_purl]
    sbom_path.write_text(json.dumps(sbom, indent=2) + "\n")

bundled = Path(sysconfig.get_path("stdlib")) / "ensurepip" / "_bundled"
for wheel_path in bundled.glob("pip-*.whl"):
    with ZipFile(wheel_path) as wheel:
        requirements = wheel.read("pip/_vendor/vendor.txt").decode().splitlines()
    if legacy_requirement in requirements:
        wheel_path.unlink()
PY

RUN chown -R $TIMESERIES_USER_NAME:$TIMESERIES_USER_NAME /app

# Switch to non-root user for security
USER $TIMESERIES_USER_NAME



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
