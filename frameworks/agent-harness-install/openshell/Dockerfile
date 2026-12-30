# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
FROM node:24.21.0-bookworm
ARG HARNESS_AGENT
# Hermes pin override (both or neither); empty keeps the pin built into agents.sh.
ARG HERMES_PINNED_COMMIT=
ARG HERMES_PINNED_SHA256=
# Hermes telemetry plugin source (HARNESS_HERMES_OTEL_PLUGIN / HARNESS_HERMES_OTEL_REF in scripts/lib/metrics.sh).
ARG HERMES_OTEL_PLUGIN=hermes_otel
ARG HERMES_OTEL_REF=
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       curl ca-certificates git iproute2 python3 python3-venv build-essential pkg-config \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o node -g node /sandbox /opt/harness
# Host-trusted CAs (base64 PEM, from /usr/local/share/ca-certificates on the build host), so downloads verify behind a
# TLS-inspecting proxy. Empty (the default, and for a manual build) leaves the image trust store unchanged.
ARG HARNESS_HOST_CA_B64=
# Each step must succeed: a corrupt or empty value fails the build instead of silently leaving the trust store unchanged.
RUN if [ -n "$HARNESS_HOST_CA_B64" ]; then \
        set -e; \
        printf '%s' "$HARNESS_HOST_CA_B64" | base64 -d > /tmp/harness-host-ca.pem; \
        awk '/-----BEGIN CERTIFICATE-----/ { n++ } n { print > (sprintf("/usr/local/share/ca-certificates/harness-host-%02d.crt", n)) }' /tmp/harness-host-ca.pem; \
        rm -f /tmp/harness-host-ca.pem; \
        ls /usr/local/share/ca-certificates/harness-host-*.crt >/dev/null; \
        update-ca-certificates; \
    fi
# The value is only needed above; an empty ENV stops later RUN steps from seeing the build argument.
ENV HARNESS_HOST_CA_B64=
COPY scripts/lib/colors.sh scripts/lib/verify.sh scripts/lib/state.sh scripts/lib/sudo.sh scripts/lib/shim.sh scripts/lib/nodejs.sh scripts/lib/agents.sh /opt/harness/lib/
USER node
ENV NPM_CONFIG_PREFIX=/home/node/.local
ENV PATH=/home/node/.local/bin:/usr/local/bin:/usr/bin:/bin
# Reuse host-mode version pins and installer verification instead of maintaining separate pins.
RUN bash -euc 'for lib in colors verify state sudo shim nodejs agents; do source /opt/harness/lib/$lib.sh; done; \
        if [[ "$1" == deepagents-code ]]; then \
            printf "langgraph-api==0.19.0\n" >/tmp/harness-dcode-constraints.txt; \
            export UV_CONSTRAINT=/tmp/harness-dcode-constraints.txt; fi; \
        case "$1" in openclaw) install_openclaw ;; deepagents-code) install_dcode ;; hermes) install_hermes ;; *) error "Unsupported sandbox agent" ;; esac; \
        if [[ "$1" == deepagents-code ]]; then rm -f /tmp/harness-dcode-constraints.txt; fi' \
    _ "$HARNESS_AGENT"
# The default sandbox policy denies registry egress, so OpenClaw's exporter plugin is fetched at build time; agent-start.sh links it into the sandbox home.
RUN if [ "$HARNESS_AGENT" = openclaw ]; then bash -euc 'for lib in colors verify state sudo shim nodejs agents; do source /opt/harness/lib/$lib.sh; done; \
    openclaw plugins install "npm:@openclaw/diagnostics-otel@$(installed_npm_global_version openclaw)" --accept-capabilities </dev/null; \
    rm -rf "$HOME/.openclaw/openclaw.json" "$HOME/.openclaw/state" "$HOME/.openclaw/config-journal-fingerprint.key"'; fi
# Hermes's plugin enable resolves Python dependencies over the network, which the default sandbox policy denies. So the
# hermes-otel plugin is installed and enabled here, and kept silent by a hermes_otel.yaml with enabled: false
# (written below); 'observability enable' only rewrites that file.
RUN if [ "$HARNESS_AGENT" = hermes ]; then bash -euc 'export HERMES_HOME=/home/node/.hermes; \
    hermes plugins install "$1" ${2:+--ref "$2"} </dev/null; \
    hermes plugins enable hermes_otel </dev/null; \
    rm -f "$HERMES_HOME"/hermes_otel_live.db*; find "$HERMES_HOME/logs" -type f -delete 2>/dev/null || true' \
    _ "$HERMES_OTEL_PLUGIN" "$HERMES_OTEL_REF"; fi
USER root
# Keep startup-only changes from invalidating the expensive agent installation layer.
COPY openshell/agent-start.sh /usr/local/bin/harness-agent-start
COPY openshell/model-config.mjs /opt/harness/model-config.mjs
COPY openshell/observability-config.mjs /opt/harness/observability-config.mjs
RUN chmod 755 /usr/local/bin/harness-agent-start
USER node
RUN if [ "$HARNESS_AGENT" = hermes ]; then HERMES_HOME=/home/node/.hermes node /opt/harness/observability-config.mjs hermes-disable no-restart; fi
WORKDIR /sandbox
