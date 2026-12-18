#!/usr/bin/env bash

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# configure-docker-cdi.sh — Enable CDI in the Docker daemon (/etc/docker/daemon.json)
#
# Usage: sudo ./configure-docker-cdi.sh

set -euo pipefail

DAEMON_JSON="/etc/docker/daemon.json"
if [ -f "$DAEMON_JSON" ] && ! grep -q '"cdi"' "$DAEMON_JSON" 2>/dev/null; then
    cp "$DAEMON_JSON" "${DAEMON_JSON}.bak"
    python3 -c "
import json
with open('$DAEMON_JSON') as f:
    config = json.load(f)
config.setdefault('features', {})['cdi'] = True
config.setdefault('cdi-spec-dirs', [])
if '/etc/cdi' not in config['cdi-spec-dirs']:
    config['cdi-spec-dirs'].append('/etc/cdi')
with open('$DAEMON_JSON', 'w') as f:
    json.dump(config, f, indent=2)
" 2>/dev/null || echo "WARNING: Could not configure Docker for CDI (python3 unavailable)"
    systemctl restart docker || true
fi
