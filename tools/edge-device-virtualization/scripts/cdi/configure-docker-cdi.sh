#!/usr/bin/env bash

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# configure-docker-cdi.sh — Enable CDI in the Docker daemon (/etc/docker/daemon.json)
#
# Usage: sudo ./configure-docker-cdi.sh

set -euo pipefail

DAEMON_JSON="/etc/docker/daemon.json"
mkdir -p "$(dirname "$DAEMON_JSON")"

result=$(python3 - "$DAEMON_JSON" <<'EOF'
import json, os, shutil, sys
path = sys.argv[1]
config = {}
if os.path.exists(path):
    with open(path) as f:
        config = json.load(f)
features = config.setdefault('features', {})
dirs = config.get('cdi-spec-dirs')
# Docker's default spec dirs already include /etc/cdi; only extend an explicit list.
if features.get('cdi') is True and (dirs is None or '/etc/cdi' in dirs):
    print('unchanged')
    sys.exit(0)
features['cdi'] = True
if dirs is not None and '/etc/cdi' not in dirs:
    dirs.append('/etc/cdi')
if os.path.exists(path):
    shutil.copy2(path, path + '.bak')
tmp = path + '.tmp'
with open(tmp, 'w') as f:
    json.dump(config, f, indent=2)
os.replace(tmp, path)
print('changed')
EOF
)

if [[ "$result" == changed ]]; then
    echo "Enabled CDI in ${DAEMON_JSON}; restarting Docker"
    systemctl restart docker
fi
