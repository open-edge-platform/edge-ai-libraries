#!/usr/bin/env bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

#
# mcp-config.sh — Enable/reconcile EdgeMart MCP server entries in ~/.hermes/config.yaml
#
# Subcommands:
#   enable <cfg> <name>                          flip `enabled: false` -> true; exit 0 if changed
#   sync   <cfg> <name> <cmd> <script> [K=V...]  reconcile command/args/env; exit 0 if changed
#

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATE_PATH="${MCP_SERVER_TEMPLATE:-$SCRIPT_DIR/mcp-server.template.yaml}"

# Check for yq installation
if ! command -v yq &>/dev/null; then
    echo "Error: yq is not installed or not available on PATH." >&2
    exit 1
fi

usage() {
    cat << 'EOF' >&2
usage: mcp-config.sh {enable <cfg> <name> | sync <cfg> <name> <cmd> <script> [K=V...]}
EOF
    exit 2
}

if [[ $# -lt 2 ]]; then
    usage
fi

cmd="$1"

case "$cmd" in
    enable)
        if [[ $# -ne 3 ]]; then
            usage
        fi
        cfg_path="$2"
        server_name="$3"

        if [[ ! -f "$cfg_path" ]]; then
            exit 1
        fi

        tmp_out="$(mktemp)"
        if yq -y -e --arg name "$server_name" '
          if .mcp_servers[$name] then
            if .mcp_servers[$name].enabled == true then
              error("no_change")
            else
              .mcp_servers[$name].enabled = true
            end
          elif .[$name] then
            if .[$name].enabled == true then
              error("no_change")
            else
              .[$name].enabled = true
            end
          else
            error("not_found")
          end
        ' "$cfg_path" > "$tmp_out" 2>/dev/null; then
            mv "$tmp_out" "$cfg_path"
            exit 0
        else
            rm -f "$tmp_out"
            exit 1
        fi
        ;;

    sync)
        if [[ $# -lt 5 ]]; then
            usage
        fi
        cfg_path="$2"
        server_name="$3"
        server_cmd="$4"
        server_script="$5"
        shift 5
        env_args=("$@")

        if [[ ! -f "$cfg_path" ]]; then
            exit 1
        fi

        if [[ ! -f "$TEMPLATE_PATH" ]]; then
            echo "Error: YAML template file not found at $TEMPLATE_PATH" >&2
            exit 1
        fi

        tpl_json="$(yq . "$TEMPLATE_PATH")"
        script_base="$(basename "$server_script")"

        # Build JSON dictionary for environment variables
        env_json="{}"
        if [[ ${#env_args[@]} -gt 0 ]]; then
            env_json="$(jq -n '
              reduce $ARGS.positional[] as $item ({};
                ($item | index("=")) as $idx |
                if $idx != null and $idx > 0 then
                  .[$item[0:$idx]] = $item[$idx+1:]
                else
                  .
                end
              )
            ' --args "${env_args[@]}")"
        fi

        tmp_out="$(mktemp)"
        if yq -y -e \
          --argjson tmpl "$tpl_json" \
          --arg name "$server_name" \
          --arg cmd "$server_cmd" \
          --arg script "$server_script" \
          --arg script_base "$script_base" \
          --argjson env "$env_json" '
          if .mcp_servers then
            .mcp_servers as $parent |
            if $parent[$name] then
              .mcp_servers[$name] as $old |
              ($parent[$name] |
                .command = $cmd |
                .args = (
                  (.args // []) as $args |
                  if ($args | any(. | tostring | split("/")[-1] == $script_base)) then
                    [$args[] | if (. | tostring | split("/")[-1]) == $script_base then $script else . end]
                  else
                    $args + [$script]
                  end
                ) |
                .env = ((.env // {}) * $env)
              ) as $new |
              if $old == $new then error("no_change") else .mcp_servers[$name] = $new end
            else
              .mcp_servers[$name] = ($tmpl | .command = $cmd | .args = [$script] | .env = $env)
            end
          elif .[$name] then
            .[$name] as $old |
            (.[$name] |
              .command = $cmd |
              .args = (
                (.args // []) as $args |
                if ($args | any(. | tostring | split("/")[-1] == $script_base)) then
                  [$args[] | if (. | tostring | split("/")[-1]) == $script_base then $script else . end]
                else
                  $args + [$script]
                end
              ) |
              .env = ((.env // {}) * $env)
            ) as $new |
            if $old == $new then error("no_change") else .[$name] = $new end
          else
            .mcp_servers[$name] = ($tmpl | .command = $cmd | .args = [$script] | .env = $env)
          end
        ' "$cfg_path" > "$tmp_out" 2>/dev/null; then
            mv "$tmp_out" "$cfg_path"
            exit 0
        else
            rm -f "$tmp_out"
            exit 1
        fi
        ;;

    *)
        usage
        ;;
esac
