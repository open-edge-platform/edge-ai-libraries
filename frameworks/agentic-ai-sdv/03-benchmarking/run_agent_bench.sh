#!/bin/bash

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

# run_agent_bench.sh — Tier 2 agent E2E benchmark (Hermes gateway).
#
#   ./run_agent_bench.sh --config agent_bench.yaml
#   ./run_agent_bench.sh --config agent_bench.yaml.example --dry-run
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON="${BENCH_PYTHON:-$DIR/.venv/bin/python}"

needs_video_mcp() {
	local config="" saw_scenario=0 video_selected=0 arg next
	while [[ $# -gt 0 ]]; do
		arg="$1"
		case "$arg" in
			--config)
				shift
				config="${1:-}"
				;;
			--config=*)
				config="${arg#--config=}"
				;;
			--scenario)
				saw_scenario=1
				shift
				next="${1:-}"
				[[ "$next" == "task_video_analysis" ]] && video_selected=1
				;;
			--scenario=*)
				saw_scenario=1
				[[ "${arg#--scenario=}" == "task_video_analysis" ]] && video_selected=1
				;;
		esac
		shift || true
	done

	[[ "$video_selected" -eq 1 ]] && return 0
	[[ "$saw_scenario" -eq 1 ]] && return 1

	[[ -z "$config" ]] && config="${BENCH_AGENT_CONFIG:-$DIR/agent_bench.yaml}"
	[[ "$config" != /* ]] && config="$DIR/$config"
	[[ -f "$config" ]] && grep -q 'id:[[:space:]]*task_video_analysis' "$config"
}

gateway_healthy() {
	curl -fsS --max-time 3 "${BENCH_AGENT_GATEWAY_ORIGIN:-http://127.0.0.1:3001}/health" >/dev/null 2>&1
}

restart_gateway_for_mcp() {
	if [[ "${BENCH_VIDEO_MCP_RESTART_GATEWAY:-1}" != "1" ]]; then
		echo "[agent-bench] video MCP config changed; restart Hermes gateway before running" >&2
		return 1
	fi
	command -v hermes >/dev/null 2>&1 || { echo "[agent-bench] hermes not on PATH" >&2; return 1; }
	command -v tmux >/dev/null 2>&1 || {
		echo "[agent-bench] tmux not on PATH; restart Hermes gateway manually after MCP registration" >&2
		return 1
	}
	echo "[agent-bench] restarting Hermes gateway so it can load video MCP"
	hermes gateway stop >/dev/null 2>&1 || true
	tmux kill-session -t hermes >/dev/null 2>&1 || true
	tmux new-session -d -s hermes "bash -lc 'exec hermes gateway run'"
	for _ in {1..15}; do
		gateway_healthy && return 0
		sleep 2
	done
	echo "[agent-bench] Hermes gateway did not become healthy after restart" >&2
	return 1
}

ensure_video_mcp() {
	[[ "${BENCH_VIDEO_MCP_AUTO_SETUP:-1}" == "1" ]] || return 0
	needs_video_mcp "$@" || return 0
	local registrar="$DIR/register-video-mcp-server.sh" rc=0 dry_flag=""
	[[ -x "$registrar" ]] || { echo "[agent-bench] missing executable: $registrar" >&2; return 1; }
	for arg in "$@"; do
		[[ "$arg" == "--dry-run" ]] && dry_flag="--dry-run"
	done
	echo "[agent-bench] ensuring video-analysis MCP server is registered"
	set +e
	"$registrar" ${dry_flag:+$dry_flag}
	rc=$?
	set -e
	case "$rc" in
		0) restart_gateway_for_mcp ;;
		3)
			if [[ -n "$dry_flag" ]]; then
				echo "[agent-bench] video-analysis MCP dry-run complete"
			else
				echo "[agent-bench] video-analysis MCP server already registered"
			fi
			;;
		*) echo "[agent-bench] video MCP registration failed (exit $rc)" >&2; return "$rc" ;;
	esac
}

ensure_video_mcp "$@"
exec "$PYTHON" -m bench.agent_run "$@"
