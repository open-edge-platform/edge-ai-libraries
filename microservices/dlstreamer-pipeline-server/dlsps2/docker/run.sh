#!/bin/bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

set -e

# ---------------------------------------------------------------------------
# GPU / VA-API prerequisites (mirrors original DLSPS)
# ---------------------------------------------------------------------------
gpu_execution_prerequisites() {
    export LIBVA_DRIVER_NAME=iHD
    export LIBVA_DRIVERS_PATH=/usr/lib/x86_64-linux-gnu/dri
    export GST_VAAPI_ALL_DRIVERS=1

    mkdir -p /var/tmp/.cl-cache
    export cl_cache_dir=/var/tmp/.cl-cache
}

gpu_execution_prerequisites

# ---------------------------------------------------------------------------
# Sanitize proxy environment variables. GIO's proxy resolver (used by e.g.
# rtspclientsink) segfaults on empty no_proxy entries and reports "proxy
# lookup failure" for empty-string proxies, so empty values are removed
# instead of passed through. Values are not logged as they may hold credentials.
# ---------------------------------------------------------------------------
sanitize_proxy_env() {
    local var entry cleaned
    local -a entries

    for var in http_proxy https_proxy HTTP_PROXY HTTPS_PROXY; do
        if [[ -v $var && -z "${!var//[[:space:]]/}" ]]; then
            echo "WARNING: $var is set but empty; unsetting it." >&2
            unset "$var"
        fi
    done

    for var in no_proxy NO_PROXY; do
        if [[ ! -v $var ]]; then
            continue
        fi
        cleaned=""
        IFS=',' read -ra entries <<< "${!var}"
        for entry in "${entries[@]}"; do
            entry="${entry//[[:space:]]/}"
            if [[ -n "$entry" ]]; then
                cleaned+="${cleaned:+,}${entry}"
            fi
        done
        if [[ -z "$cleaned" ]]; then
            echo "WARNING: $var is set but empty; unsetting it." >&2
            unset "$var"
        elif [[ "$cleaned" != "${!var}" ]]; then
            echo "WARNING: removed empty entries from $var." >&2
            export "$var=$cleaned"
        fi
    done
}

sanitize_proxy_env

# ---------------------------------------------------------------------------
# Append any additional GStreamer plugin path supplied at runtime (e.g. via
# the .env file / docker compose `environment:`) to the one baked into the
# base image.
# ---------------------------------------------------------------------------
if [ -n "${ADDITIONAL_GST_PLUGIN_PATH:-}" ]; then
    export GST_PLUGIN_PATH="${GST_PLUGIN_PATH}:${ADDITIONAL_GST_PLUGIN_PATH}"
fi

# ---------------------------------------------------------------------------
# Start the FastAPI server
# ---------------------------------------------------------------------------
PORT=${REST_SERVER_PORT:-8080}
LOG_LEVEL=${WEB_SERVER_LOG_LEVEL:-warning}

cd "$(dirname "$0")"

exec uvicorn api.main:app \
    --app-dir src \
    --host 0.0.0.0 \
    --port "${PORT}" \
    --log-level "${LOG_LEVEL,,}"
