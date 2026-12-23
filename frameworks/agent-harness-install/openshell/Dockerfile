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
RUN if [ "$HARNESS_AGENT" = openclaw ]; then \
      /usr/sbin/groupmod -g 1500 node && /usr/sbin/usermod -u 1500 -g 1500 node \
      && chown -R node:node /home/node /sandbox /opt/harness; \
    fi
COPY scripts/lib/colors.sh scripts/lib/verify.sh scripts/lib/state.sh scripts/lib/sudo.sh scripts/lib/shim.sh scripts/lib/nodejs.sh scripts/lib/agents.sh /opt/harness/lib/
USER node
ENV NPM_CONFIG_PREFIX=/home/node/.local
ENV PATH=/home/node/.local/bin:/usr/local/bin:/usr/bin:/bin
# The default sandbox policy denies registry egress, so OpenClaw's exporter plugin is fetched at build time; agent-start.sh links it into the sandbox home.
# Hermes's plugin enable resolves Python dependencies over the network, which the default sandbox policy denies. So the
# hermes-otel plugin is installed and enabled here, and kept silent by a hermes_otel.yaml with enabled: false
# (written below); 'observability enable' only rewrites that file.
# Reuse host-mode version pins and installer verification instead of maintaining separate pins.
RUN --mount=type=secret,id=harness-build-ca,target=/run/secrets/harness-build-ca,required=false,mode=0444 \
    bash -euc 'ca_bundle=""; \
    if [[ "$1" == deepagents-code ]]; then \
      printf "langgraph-api==0.19.0\n" >/tmp/harness-dcode-constraints.txt; \
      export UV_CONSTRAINT=/tmp/harness-dcode-constraints.txt; \
    fi; \
    if [[ -s /run/secrets/harness-build-ca ]]; then \
      ca_bundle="$(mktemp)"; \
      cat /etc/ssl/certs/ca-certificates.crt /run/secrets/harness-build-ca >"$ca_bundle"; \
      chmod 644 "$ca_bundle"; \
      export CURL_CA_BUNDLE="$ca_bundle" SSL_CERT_FILE="$ca_bundle" \
        REQUESTS_CA_BUNDLE="$ca_bundle" NODE_EXTRA_CA_CERTS="$ca_bundle" GIT_SSL_CAINFO="$ca_bundle"; \
      trap '\''rm -f -- "$ca_bundle"'\'' EXIT; \
    fi; \
    for lib in colors verify state sudo shim nodejs agents; do source /opt/harness/lib/$lib.sh; done; \
    case "$1" in \
      openclaw) install_openclaw; \
        openclaw plugins install "npm:@openclaw/diagnostics-otel@$(installed_npm_global_version openclaw)" --accept-capabilities </dev/null; \
        rm -rf "$HOME/.openclaw/openclaw.json" "$HOME/.openclaw/state" "$HOME/.openclaw/config-journal-fingerprint.key" ;; \
      deepagents-code) install_dcode; rm -f -- /tmp/harness-dcode-constraints.txt ;; \
      hermes) install_hermes; export HERMES_HOME=/home/node/.hermes; \
        hermes plugins install "$2" ${3:+--ref "$3"} </dev/null; \
        hermes plugins enable hermes_otel </dev/null; \
        rm -f "$HERMES_HOME"/hermes_otel_live.db*; find "$HERMES_HOME/logs" -type f -delete 2>/dev/null || true ;; \
      *) error "Unsupported sandbox agent" ;; \
    esac' _ "$HARNESS_AGENT" "$HERMES_OTEL_PLUGIN" "$HERMES_OTEL_REF"
USER root
# Keep startup-only changes from invalidating the expensive agent installation layer.
COPY openshell/agent-start.sh /usr/local/bin/harness-agent-start
COPY openshell/model-config.mjs /opt/harness/model-config.mjs
COPY openshell/observability-config.mjs /opt/harness/observability-config.mjs
RUN chmod 755 /usr/local/bin/harness-agent-start
USER node
RUN if [ "$HARNESS_AGENT" = hermes ]; then HERMES_HOME=/home/node/.hermes node /opt/harness/observability-config.mjs hermes-disable no-restart; fi
WORKDIR /sandbox
