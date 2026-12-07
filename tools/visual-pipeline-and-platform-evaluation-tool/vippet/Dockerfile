# Copyright (C) 2025 Intel Corporation

# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at

# http://www.apache.org/licenses/LICENSE-2.0

# Unless required by applicable law or agreed to in writing,
# software distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions
# and limitations under the License.

# SPDX-License-Identifier: Apache-2.0

# syntax=docker/dockerfile:1.7

# Use DLStreamer as the base image
ARG DLSTREAMER_IMAGE=intel/dlstreamer:2026.3.0-ubuntu26-rc2

# Aravis GStreamer plugin (aravissrc, GigE Vision cameras) for DL Streamer Pipeline Server 2.0,
# whose image does not include it. The plugin and libaravis go to gst_plugins/aravis/, which the
# vippet-plugins service copies to the volume the server loads plugins from. The plugin's RUNPATH
# is set to $ORIGIN, so it finds libaravis next to it without changes to the server's
# LD_LIBRARY_PATH. Built in a separate stage so that patchelf does not end up in the image.
FROM ${DLSTREAMER_IMAGE} AS aravis
USER root
ENV DEBIAN_FRONTEND=noninteractive
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    rm -f /etc/apt/apt.conf.d/docker-clean && \
    apt-get update && \
    apt-get install --yes --no-install-recommends libaravis-0.8-0 patchelf && \
    mkdir -p /out/aravis && \
    cp -L /usr/lib/x86_64-linux-gnu/gstreamer-1.0/libgstaravis.0.8.so \
        /usr/lib/x86_64-linux-gnu/libaravis-0.8.so.0 /out/aravis/ && \
    patchelf --set-rpath '$ORIGIN' /out/aravis/libgstaravis.0.8.so

FROM ${DLSTREAMER_IMAGE} AS prod

# Switch to root user to install dependencies
USER root

# Set environment variable to non-interactive mode (avoids some prompts)
ENV DEBIAN_FRONTEND=noninteractive


# Install necessary dependencies
# BuildKit cache mounts keep apt downloads/metadata between builds. The
# cache lives outside the image layer, so runtime image size is unchanged.
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    rm -f /etc/apt/apt.conf.d/docker-clean && \
    apt-get update && \
    apt-get install --yes --no-install-recommends yq libaravis-0.8-0

# Expose only the Aravis plugin (aravissrc, GigE Vision cameras): the system GStreamer plugin
# directory also holds core plugins that would shadow the DLStreamer ones.
RUN mkdir -p /usr/local/lib/vippet-gst-plugins && \
    ln -s /usr/lib/x86_64-linux-gnu/gstreamer-1.0/libgstaravis.0.8.so /usr/local/lib/vippet-gst-plugins/

# Where the one-shot vippet-plugins service mounts the vippet-gst-plugins volume (see
# compose.yml). A new named volume takes the owner of the folder it is mounted on, so
# dlstreamer can copy the custom elements into it.
RUN install -d -o dlstreamer -g dlstreamer /plugins

# Remove kernel headers inherited from base image (not needed at runtime,
# source of CVE-2026-* critical vulnerabilities reported by Trivy).
RUN dpkg --purge --force-depends linux-libc-dev

# Switch to dlstreamer user
USER dlstreamer

# Set GStreamer plugin path (original GST_PLUGIN_PATH ends with a colon, so there is no need to add one here)
ENV GST_PLUGIN_PATH=$GST_PLUGIN_PATH/usr/lib/x86_64-linux-gnu/gstreamer-1.0/
ENV GST_PLUGIN_PATH=$GST_PLUGIN_PATH:/usr/local/lib/vippet-gst-plugins

# Set the working directory inside the container
WORKDIR /home/dlstreamer/vippet

# Create and activate a virtual environment for Python dependencies
ENV VIRTUAL_ENV=/home/dlstreamer/.venv
RUN python3 -m venv --system-site-packages $VIRTUAL_ENV
ENV PATH="$VIRTUAL_ENV/bin:$PATH"

# Copy the requirements files into the container
COPY --chown=dlstreamer:dlstreamer vippet/requirements.txt /home/dlstreamer/vippet/requirements.txt

# A BuildKit cache mount keeps pip's HTTP/wheel cache between builds. The
# cache lives outside the image layer, so runtime image size is unchanged.
# ``mode=0777`` lets the non-root ``dlstreamer`` user write to it without
# needing to know its uid/gid at build time.
RUN --mount=type=cache,target=/tmp/pip-cache,mode=0777,sharing=locked \
    PIP_CACHE_DIR=/tmp/pip-cache \
    pip3 install --disable-pip-version-check -r requirements.txt

# Copy the Python scripts and configuration files into the container
COPY --chown=dlstreamer:dlstreamer \
    vippet/*.py \
    vippet/alembic.ini \
    vippet/entrypoint.sh \
    /home/dlstreamer/vippet/

COPY --chown=dlstreamer:dlstreamer vippet/migrations/ /home/dlstreamer/vippet/migrations
COPY --chown=dlstreamer:dlstreamer vippet/pipelines/ /home/dlstreamer/vippet/pipelines
COPY --chown=dlstreamer:dlstreamer vippet/benchmarks/ /home/dlstreamer/vippet/benchmarks
COPY --chown=dlstreamer:dlstreamer vippet/models/ /home/dlstreamer/vippet/models
COPY --chown=dlstreamer:dlstreamer vippet/api/ /home/dlstreamer/vippet/api
COPY --chown=dlstreamer:dlstreamer vippet/managers/ /home/dlstreamer/vippet/managers
COPY --chown=dlstreamer:dlstreamer vippet/app_export/ /home/dlstreamer/vippet/app_export
COPY --chown=dlstreamer:dlstreamer vippet/gst_plugins/ /home/dlstreamer/vippet/gst_plugins
COPY --chown=dlstreamer:dlstreamer --from=aravis /out/aravis/ /home/dlstreamer/vippet/gst_plugins/aravis
COPY third_party_programs.txt /opt/third_party_programs.txt

# Build-time release identifiers. Injected via --build-arg (see compose.yml,
# which sources VIPPET_VERSION from DOCKER_TAG and VIPPET_REVISION from the
# git commit hash). Left empty when not provided; app_version.py falls back
# to "unknown" at runtime in that case.
ARG VIPPET_VERSION
ARG VIPPET_REVISION
ENV VIPPET_VERSION=${VIPPET_VERSION}
ENV VIPPET_REVISION=${VIPPET_REVISION}

# Make scripts executable
RUN chmod +x ./entrypoint.sh

# Set the entrypoint for the container to run the main Python script
CMD ["./entrypoint.sh"]

# Image for testing with dev dependencies
FROM prod AS test

# Copy the dev requirements file into the container
COPY --chown=dlstreamer:dlstreamer vippet/requirements-dev.txt /home/dlstreamer/vippet/requirements-dev.txt

# Install only dev requirements on top of prod image
RUN --mount=type=cache,target=/tmp/pip-cache,mode=0777,sharing=locked \
    PIP_CACHE_DIR=/tmp/pip-cache \
    pip3 install --disable-pip-version-check -r requirements-dev.txt
