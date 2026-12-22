# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Source archive image for dlsps2 (DL Streamer Pipeline Server 2.0).
# Covers only what dlsps2/docker/Dockerfile adds on top of the intel/dlstreamer
# base image (a handful of apt packages plus the Python dependency closure from
# src/requirements.txt). The base image's own third-party sources are covered
# separately by https://github.com/open-edge-platform/dlstreamer/blob/main/docker/ubuntu/ubuntu-sources.Dockerfile.
#
# Build once for each runtime OS (dlsps2 supports 24.04 and 26.04 only), from
# the dlsps2/ directory so src/requirements.txt is in the build context:
#   docker build -f docker/sources.Dockerfile --build-arg UBUNTU_VERSION=24.04 -t dlsps2-sources:ubuntu24 .
#   docker build -f docker/sources.Dockerfile --build-arg UBUNTU_VERSION=26.04 -t dlsps2-sources:ubuntu26 .

ARG UBUNTU_VERSION=24.04
FROM ubuntu:${UBUNTU_VERSION} AS sources

ARG DEBIAN_FRONTEND=noninteractive
ARG UBUNTU_VERSION=24.04

SHELL ["/bin/bash", "-euo", "pipefail", "-c"]

RUN apt-get update && \
    apt-get install -y --no-install-recommends ca-certificates curl dpkg-dev python3 python3-venv python3-pip && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /sources
RUN mkdir -p /sources/apt /sources/pypi /sources/manifests

# Fetch source packages only for the OS packages the Dockerfile installs
# directly (python3-venv, python3-dev, libglib2.0-0). No Depends/Pre-Depends
# expansion and no re-fetch of the base image's own closure.
RUN <<'BASH'
set -euo pipefail
if [[ "${UBUNTU_VERSION}" == "24.04" || "${UBUNTU_VERSION}" == "26.04" ]]; then
    sed -i -E 's/^(Types:[[:space:]]*)deb([[:space:]]*)$/\1deb deb-src/' /etc/apt/sources.list.d/ubuntu.sources
else
    echo "Unsupported UBUNTU_VERSION=${UBUNTU_VERSION}; dlsps2 only ships 24.04 and 26.04 images" >&2
    exit 1
fi
apt-get update
cd /sources/apt
: > /sources/manifests/apt-sources.tsv
: > /sources/manifests/apt-sources-unavailable.tsv
for package in python3-venv python3-dev libglib2.0-0; do
    version="$(apt-cache policy "$package" | awk '/Candidate:/ {print $2; exit}')"
    [[ -n "$version" && "$version" != '(none)' ]] || continue
    fields="$(apt-cache show "$package=$version" | awk -F': ' '$1 == "Source" {source=$2} $1 == "Version" {version=$2} END {print source "\t" version}')"
    source_field="${fields%%$'\t'*}"
    source_name="${source_field%% *}"
    source_version="$(printf '%s\n' "$source_field" | sed -n 's/.*(\([^)]*\)).*/\1/p')"
    [[ -n "$source_version" ]] || source_version="${fields#*$'\t'}"
    [[ -n "$source_name" ]] || source_name="$package"
    if apt-get source --download-only "${source_name}=${source_version}"; then
        printf '%s\t%s\t%s\t%s\n' "$package" "$version" "$source_name" "$source_version" >> /sources/manifests/apt-sources.tsv
    else
        printf '%s\t%s\t%s\t%s\n' "$package" "$version" "$source_name" "$source_version" >> /sources/manifests/apt-sources-unavailable.tsv
    fi
done
rm -rf /var/lib/apt/lists/*
BASH

# Resolve the full pip dependency closure (direct + transitive) of dlsps2 with
# the same Python interpreter the target OS ships, then collect sdists for it.
COPY src/requirements.txt /tmp/requirements.txt
RUN python3 -m venv /tmp/resolve-venv && \
    /tmp/resolve-venv/bin/pip install --no-cache-dir --upgrade pip && \
    /tmp/resolve-venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt && \
    /tmp/resolve-venv/bin/pip freeze --all --exclude-editable > /tmp/python-sources.txt && \
    rm -rf /tmp/resolve-venv /tmp/requirements.txt

RUN python3 - <<'PY'
import hashlib
import json
import pathlib
import urllib.error
import urllib.request

out = pathlib.Path('/sources/pypi')
manifest = []
for entry in pathlib.Path('/tmp/python-sources.txt').read_text().splitlines():
    if not entry or '==' not in entry:
        continue
    name, version = entry.split('==', 1)
    try:
        with urllib.request.urlopen(f'https://pypi.org/pypi/{name}/{version}/json') as response:
            package = json.load(response)
    except (urllib.error.URLError, urllib.error.HTTPError) as exc:
        manifest.append({'package': name, 'version': version, 'status': f'metadata unavailable: {exc}'})
        continue
    sdists = [item for item in package['urls'] if item['packagetype'] == 'sdist']
    if not sdists:
        manifest.append({'package': name, 'version': version, 'status': 'no sdist published'})
        continue
    item = sdists[0]
    target = out / item['filename']
    try:
        with urllib.request.urlopen(item['url']) as response, target.open('wb') as stream:
            digest = hashlib.sha256()
            while chunk := response.read(1024 * 1024):
                stream.write(chunk)
                digest.update(chunk)
    except (urllib.error.URLError, urllib.error.HTTPError) as exc:
        manifest.append({'package': name, 'version': version, 'status': f'download failed: {exc}'})
        continue
    if digest.hexdigest() != item['digests']['sha256']:
        raise SystemExit(f"SHA256 mismatch for {item['filename']}")
    manifest.append({'package': name, 'version': version, 'filename': item['filename'], 'sha256': digest.hexdigest(), 'status': 'downloaded'})
pathlib.Path('/sources/manifests/pypi-sources.json').write_text(json.dumps(manifest, indent=2) + '\n')
PY

RUN printf '%s\n' \
    "Source archives for third-party components added by dlsps2/docker/Dockerfile for Ubuntu ${UBUNTU_VERSION}." \
    'Does not include intel/dlstreamer base image sources (see ubuntu-2026.3.0-sources.Dockerfile) or dlsps2 application source.' \
    'Direct Ubuntu source-package map: /sources/manifests/apt-sources.tsv' \
    'Python sdist availability and hashes (full pip freeze closure): /sources/manifests/pypi-sources.json' \
    > /sources/README.txt

WORKDIR /sources
CMD ["/bin/bash"]
