#!/bin/bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# Hermes reads MCP servers from /opt/pos_mcp_simulation (see ~/.hermes/config.yaml).
# Run this after changing backend MCP or vision code in the repo.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/backend"
DST=/opt/pos_mcp_simulation/backend

mkdir -p "$DST/src/services" "$DST/src/config" "$DST/src/routes"

cp "$SRC/src/mcp-table-status.js" "$SRC/src/mcp-server.js" "$DST/src/"
cp "$SRC/src/services/table-status.js" "$SRC/src/services/vision-analysis.js" "$DST/src/services/"
cp "$SRC/src/config/table-snapshots.json" "$DST/src/config/"
cp "$SRC/src/db.js" "$DST/src/"
for f in products categories transactions metrics settings staff simulator chat mcp; do
  [ -f "$SRC/src/routes/${f}.js" ] && cp "$SRC/src/routes/${f}.js" "$DST/src/routes/"
done

echo "Synced MCP backend to $DST"
echo "Restart Hermes gateway so MCP children reload: hermes gateway restart (or pkill + hermes gateway run)"
