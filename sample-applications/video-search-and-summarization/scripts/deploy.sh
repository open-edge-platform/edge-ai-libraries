#!/bin/bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Deployment and lifecycle orchestrator invoked by Makefile targets.
# Never meant to be sourced: runs in a clean subprocess and loads environment
# configuration via scripts/env.sh.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}/.." || exit 1

# shellcheck source=scripts/env.sh
source "${SCRIPT_DIR}/env.sh"

# Color codes for terminal output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
BLUE='\033[0;34m'
GRAY='\033[0;90m'
NC='\033[0m' # No Color

# ==============================================================================
# Docker Preflight & Lifecycle Helpers
# ==============================================================================

docker_preflight() {
    if ! timeout 15 docker info >/dev/null 2>&1; then
        echo "ERROR: Docker is unavailable or its daemon is not reachable." >&2
        return 1
    fi
    if ! docker compose version >/dev/null 2>&1; then
        echo "ERROR: Docker Compose v2 is required." >&2
        return 1
    fi
}

compose_project_name() {
    printf '%s' "${COMPOSE_PROJECT_NAME:-vss}"
}

md_project_label() {
    printf 'org.openedgeplatform.vss.model-download-project=%s' "$(compose_project_name)"
}

stop_containers() {
    local project ids id
    project=$(compose_project_name)
    echo -e "${YELLOW}Stopping VSS project ${project}...${NC}"
    ids=$(docker ps -aq --no-trunc --filter "label=$(md_project_label)") || return 1
    while IFS= read -r id; do
        [ -z "$id" ] || docker rm -f "$id" >/dev/null || return 1
    done <<< "$ids"
    if ! docker compose --env-file /dev/null -p "$project" \
        -f docker/compose.base.yaml \
        -f docker/compose.summary.yaml \
        -f docker/compose.vllm.yaml \
        -f docker/compose.vllm.xpu.yaml \
        -f docker/compose.search.yaml \
        -f docker/compose.search.vdms.yaml \
        -f docker/compose.search.milvus.yaml \
        -f docker/compose.ui.yaml \
        -f docker/compose.metrics-manager.yaml \
        -f docker/compose.mcp.yaml \
        --profile ovms --profile vlm-ov --profile vllm --profile vllm-xpu \
        --profile dual_ui --profile singleton_unified_ui \
        --profile singleton_summary_ui \
        --profile singleton_search_ui \
        --profile mcp \
        down; then
        echo -e "${RED}ERROR: Failed to stop and remove containers.${NC}" >&2
        return 1
    fi
    echo -e "${GREEN}All containers were successfully stopped and removed. ${NC}"
    return 0
}

remove_volumes() {
    echo -e "${YELLOW}Removing Docker volumes... ${NC}"
    # Keep model-cache volumes across data resets to avoid downloading models again.
    local project
    project=$(compose_project_name)
    local user_data_volumes=(
        "${project}_minio_data"
        "${project}_pg_data"
        "${project}_vdms-db"
        "${project}_milvus-db"
        "${project}_milvus-etcd"
        "${project}_data-prep"
    )

    local removed="" failed="" vol owned
    owned=$(docker volume ls -q --filter "label=com.docker.compose.project=$project") || return 1
    for vol in "${user_data_volumes[@]}"; do
        if ! grep -Fxq -- "$vol" <<< "$owned"; then
            continue
        fi
        if docker volume rm "$vol" >/dev/null 2>&1; then
            removed="$removed $vol"
        else
            failed="$failed $vol"
        fi
    done

    if [ -n "$failed" ]; then
        echo -e "${YELLOW}Note: These volumes exist but could not be removed (likely still in use by a running container):${failed}${NC}" >&2
        echo -e "${YELLOW}Stop the containers first (make stop) and retry.${NC}" >&2
        return 1
    fi
    if [ -z "$removed" ]; then
        echo -e "${GREEN}No project-owned user-data volumes to remove.${NC}"
        return 0
    fi
    echo -e "${GREEN}Removed project-owned user-data volumes:${removed}${NC}"
    return 0
}

# Inspect running project containers and return the first failed/unhealthy
# service name (if any) as "<service>\t<name>\t<state>\t<health>\t<exit>".
find_unhealthy_service() {
    local project="$1"
    docker compose --env-file /dev/null -p "$project" ps --all --format json 2>/dev/null \
        | python3 -c '
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        c = json.loads(line)
    except Exception:
        continue
    state = (c.get("State") or "").lower()
    health = (c.get("Health") or "").lower()
    code = c.get("ExitCode", 0)
    bad = (
        health == "unhealthy"
        or state in ("restarting", "dead")
        or (state == "exited" and code != 0)
    )
    if bad:
        svc = c.get("Service") or c.get("Name") or "unknown"
        name = c.get("Name") or svc
        print(f"{svc}\t{name}\t{state}\t{health}\t{code}")
        break
'
}

wait_for_health() {
    local base="http://${HOST_IP:-localhost}:${APP_HOST_PORT:-12345}"
    local timeout="${HEALTH_TIMEOUT:-300}" deadline project bad svc name state health code
    if [[ ! "$timeout" =~ ^[1-9][0-9]*$ ]]; then
        echo "ERROR: HEALTH_TIMEOUT must be a positive integer in seconds." >&2
        return 1
    fi
    project=$(compose_project_name)
    deadline=$((SECONDS + timeout))
    until curl -sf --max-time 5 "$base/manager/health" >/dev/null; do
        bad=$(find_unhealthy_service "$project")
        if [ -n "$bad" ]; then
            IFS=$'\t' read -r svc name state health code <<< "$bad"
            echo -e "${RED}ERROR: Container ${name} (${svc}) failed (state=${state}, health=${health:-none}, exit=${code}).${NC}" >&2
            echo -e "${YELLOW}Last 40 log lines from ${svc}:${NC}" >&2
            docker compose --env-file /dev/null -p "$project" logs --tail 40 "$svc" >&2 || true
            return 1
        fi
        if [ "$SECONDS" -ge "$deadline" ]; then
            echo "ERROR: VSS health check timed out: $base/manager/health" >&2
            show_status >&2 || true
            return 1
        fi
        sleep 5
    done
    echo "Pipeline Manager is healthy: $base/manager/health"
    echo "API documentation: $base/manager/docs"
}

show_status() {
    local project
    project=$(compose_project_name)
    docker compose --env-file /dev/null -p "$project" ps
}

show_logs() {
    local service="${1:-}" project
    local -a args=(logs)
    project=$(compose_project_name)
    # FOLLOW=false prints a snapshot and exits (for scripts/CI); default follows.
    [ "${FOLLOW:-true}" = false ] || args+=(-f)
    [ -n "$service" ] && args+=("$service")
    docker compose --env-file /dev/null -p "$project" "${args[@]}"
}

# ==============================================================================
# Validation & Device Helpers
# ==============================================================================

require_env() {
    [ -n "${!1:-}" ] && return 0
    echo -e "${RED}ERROR: $1 is not set.${NC}" >&2
    [ -n "${2:-}" ] && echo -e "${YELLOW}  $2${NC}" >&2
    return 1
}

is_openvino_namespace_model() {
    [[ "$1" == OpenVINO/* ]]
}

enforce_npu_int4_weight_format() {
    local model_type="$1" target_device="$2" weight_format_variable="$3"
    local weight_format="${!weight_format_variable}"

    if [[ "${target_device^^}" == "NPU" && "$weight_format" != "int4" ]]; then
        echo -e "[ovms-service] ${YELLOW}NPU supports only int4; overriding ${model_type} weight format ${weight_format} → int4.${NC}"
        export "${weight_format_variable}=int4"
    fi
}

use_openvino_model_weight_format() {
    local model_type="$1" model="$2" weight_format_variable="$3"
    local weight_format="${!weight_format_variable}"
    local short_name="${model##*/}"

    is_openvino_namespace_model "$model" || return 0
    [[ "${short_name,,}" =~ -(int4|int8|fp16|fp32|nf4)(-|$) ]] || return 0
    local repo_weight_format="${BASH_REMATCH[1]}"

    if [[ "$repo_weight_format" == "nf4" ]]; then
        echo -e "[ovms-service] ${RED}ERROR: ${model_type} ${model} is pre-converted as nf4, which model-download cannot fetch. Use an int4/int8/fp16 variant of this model.${NC}" >&2
        return 1
    fi

    if [[ "$weight_format" != "$repo_weight_format" ]]; then
        echo -e "[ovms-service] ${YELLOW}${model_type} ${model} is pre-converted as ${repo_weight_format}; using ${repo_weight_format} instead of ${weight_format:-default}.${NC}"
        export "${weight_format_variable}=${repo_weight_format}"
    fi
}

configure_device() {
    local accel="$1"
    if [[ "${accel}" == GPU* ]]; then
        echo -e "${YELLOW}GPU acceleration requested for one or more components...${NC}"
        if ! lspci | grep -i "vga.*intel" >/dev/null 2>&1; then
            echo -e "${RED}Warning: No Intel GPU detected. GPU mode may not work properly.${NC}" >&2
        else
            echo -e "${GREEN}Intel GPU detected${NC}"
        fi
        if [[ ! -d "/dev/dri" ]]; then
            echo -e "${RED}Warning: /dev/dri not found. GPU acceleration may not be available.${NC}" >&2
        else
            echo -e "${GREEN}DRI devices found for GPU acceleration${NC}"
        fi
        export SDK_USE_OPENVINO=true
    elif [[ "${accel}" == NPU* ]]; then
        echo -e "${YELLOW}NPU acceleration requested for one or more components...${NC}"
        if [[ ! -e "/dev/accel/accel0" ]]; then
            echo -e "${RED}Warning: /dev/accel/accel0 not found. NPU acceleration may not be available.${NC}" >&2
        else
            echo -e "${GREEN}NPU device found for acceleration${NC}"
        fi
        export SDK_USE_OPENVINO=true
    else
        echo -e "${BLUE}CPU mode configured for all components${NC}"
    fi
}

# ==============================================================================
# Model Download Microservice & OVMS Configuration Helpers
# ==============================================================================

md_curl() {
    curl -s --noproxy '*' --max-time 60 "$@"
}

md_fmt_elapsed() {
    local total_seconds=$1
    printf '%dm%02ds' $((total_seconds / 60)) $((total_seconds % 60))
}

md_json_field() {
    python3 -c 'import sys, json; print(json.load(sys.stdin).get(sys.argv[1]) or "")' "$1" 2>/dev/null
}

md_progress_line() {
    [ -t 1 ] && printf '\r\033[K%b' "${1:-}"
}

md_container_running() {
    [ "$(docker inspect -f '{{.State.Running}}' "$MD_CONTAINER_ID" 2>/dev/null)" = "true" ]
}

md_start_service() {
    local plugins="$1"
    local env_args=(
        -e "MODEL_PATH=/opt/models"
        -e "HF_HUB_ENABLE_HF_TRANSFER=1"
        -e "OVMS_RELEASE_TAG=${MODEL_DOWNLOAD_OVMS_TAG}"
        -e "UV_CACHE_DIR=/tmp/model-download-cache/uv"
        -e "no_proxy=${no_proxy:-}"
        -e "http_proxy=${http_proxy:-}"
        -e "https_proxy=${https_proxy:-}"
    )
    local hf_token="${HUGGINGFACE_TOKEN:-${HUGGINGFACEHUB_API_TOKEN:-}}"
    if [ -n "$hf_token" ]; then
        env_args+=(-e "HF_TOKEN=${hf_token}")
    fi

    local pull_args=()
    [ "$vss_pull_always" = true ] && pull_args=(--pull always)

    mkdir -p "${OV_MODELS_ROOT}"
    # Repair ownership left by an earlier (possibly failed) container run so the
    # container's group-add access can create destination directories.
    fix_model_dir_ownership "${OV_MODELS_ROOT}"
    echo -e "[model-download] ${BLUE}Starting model-download container (plugins: ${YELLOW}${plugins}${BLUE})${NC}"
    local name
    name="$(compose_project_name)-${MODEL_DOWNLOAD_CTR_NAME:-vss-model-download}"
    if ! MD_CONTAINER_ID=$(docker run -d "${pull_args[@]}" \
        --name "$name" --label "$(md_project_label)" \
        -p "127.0.0.1:${MODEL_DOWNLOAD_HOST_PORT}:8000" \
        "${env_args[@]}" \
        -v "${OV_MODELS_ROOT}:/opt/models" \
        --group-add "$(id -g)" \
        "${MODEL_DOWNLOAD_IMAGE}" \
        --plugins "${plugins}"); then
        echo -e "${RED}ERROR: Could not start the model-download container.${NC}" >&2
        echo "If a previous download was interrupted, run 'make stop' for this project before retrying." >&2
        echo -e "${YELLOW}If port ${MODEL_DOWNLOAD_HOST_PORT} is busy, set MODEL_DOWNLOAD_HOST_PORT to a free port and re-run.${NC}" >&2
        return 1
    fi
    echo -e "[model-download] ${GRAY}API: ${MD_API_URL} ; follow detailed logs with: docker logs -f ${name}${NC}"
    return 0
}

md_wait_healthy() {
    local started_at=$SECONDS
    echo -e "[model-download] ${YELLOW}Waiting for container to become healthy...${NC}"
    while true; do
        if md_curl -f "${MD_API_URL}/health" >/dev/null 2>&1; then
            md_progress_line ""
            echo -e "[model-download] ${GREEN}Container healthy ($(md_fmt_elapsed $((SECONDS - started_at))))${NC}"
            return 0
        fi
        if ! md_container_running; then
            md_progress_line ""
            echo -e "${RED}ERROR: model-download container exited before becoming healthy.${NC}" >&2
            return 1
        fi
        if [ $((SECONDS - started_at)) -ge 900 ]; then
            md_progress_line ""
            echo -e "${RED}ERROR: model-download container did not become healthy within 900s.${NC}" >&2
            return 1
        fi
        md_progress_line "[model-download] ${YELLOW}Waiting for container... ($(md_fmt_elapsed $((SECONDS - started_at))))${NC}"
        sleep 5
    done
}

md_payload_od() {
    printf '{"models":[{"name":"%s","hub":"huggingface"}]}' "$1"
}

md_payload_ovms() {
    local model="$1" model_type="$2" device="$3" precision="$4" cache_size="$5" max_num_seqs="$6"
    local extra_config=""
    [ "$model_type" = "vlm" ] && extra_config=',"pipeline_type":"VLM_CB"'
    printf '{"models":[{"name":"%s","hub":"openvino","type":"%s","is_ovms":true,"config":{"precision":"%s","device":"%s","cache_size":%s,"max_num_seqs":%s%s}}]}' \
        "$model" "$model_type" "$precision" "$device" "$cache_size" "$max_num_seqs" "$extra_config"
}

md_submit_job() {
    local download_path="$1" payload="$2"
    local body_file http_code job_id

    body_file=$(mktemp)
    http_code=$(md_curl -o "$body_file" -w '%{http_code}' \
        -X POST "${MD_API_URL}/models/download?download_path=${download_path}" \
        -H 'Content-Type: application/json' \
        -d "$payload")
    if [ "$http_code" != "200" ]; then
        echo -e "${RED}ERROR: model-download job submission failed (HTTP ${http_code}): $(cat "$body_file")${NC}" >&2
        rm -f "$body_file"
        return 1
    fi

    job_id=$(python3 -c 'import sys, json; print(json.load(open(sys.argv[1]))["job_ids"][0])' "$body_file" 2>/dev/null)
    rm -f "$body_file"
    if [ -z "$job_id" ]; then
        echo -e "${RED}ERROR: model-download returned an unexpected response (no job id).${NC}" >&2
        return 1
    fi
    echo "$job_id"
}

md_wait_job() {
    local job_id="$1" label="$2"
    local state="queued" started_at=$SECONDS
    local job_json job_status job_error elapsed
    while true; do
        sleep 5
        if ! md_container_running; then
            md_progress_line ""
            echo -e "${RED}ERROR: model-download container stopped while a job was running.${NC}" >&2
            return 1
        fi

        if [ "${MODEL_DOWNLOAD_JOB_TIMEOUT}" -gt 0 ] 2>/dev/null && \
           [ $((SECONDS - started_at)) -ge "${MODEL_DOWNLOAD_JOB_TIMEOUT}" ]; then
            md_progress_line ""
            echo -e "[model-download] ${RED}${label}: TIMED OUT after $(md_fmt_elapsed $((SECONDS - started_at))) (last status: ${state:-unknown}).${NC}" >&2
            echo -e "${YELLOW}Increase MODEL_DOWNLOAD_JOB_TIMEOUT if this model legitimately needs longer.${NC}" >&2
            return 1
        fi

        job_json=$(md_curl "${MD_API_URL}/jobs/${job_id}")
        job_status=$(printf '%s' "$job_json" | md_json_field status)
        elapsed=$(md_fmt_elapsed $((SECONDS - started_at)))

        if [ "$job_status" = "completed" ]; then
            md_progress_line ""
            echo -e "[model-download] ${GREEN}${label}: completed (${elapsed})${NC}"
            return 0
        elif [ "$job_status" = "failed" ]; then
            job_error=$(printf '%s' "$job_json" | md_json_field error)
            md_progress_line ""
            echo -e "[model-download] ${RED}${label}: FAILED : ${job_error:-unknown error}${NC}" >&2
            return 1
        elif [ -n "$job_status" ] && [ "$job_status" != "$state" ]; then
            md_progress_line ""
            echo -e "[model-download] ${YELLOW}${label}: ${job_status} (${elapsed})${NC}"
            state="$job_status"
        elif [ -n "$job_status" ]; then
            md_progress_line "[model-download] ${YELLOW}${label}: ${job_status} (${elapsed})${NC}"
        fi
    done
}

md_download_model() {
    local download_path="$1" payload="$2" label="$3"
    local job_id
    job_id=$(md_submit_job "$download_path" "$payload") || return 1
    echo -e "[model-download] ${BLUE}${label}: queued${NC}"
    md_wait_job "$job_id" "$label"
}

md_download_ovms_model() {
    local model_type="$1" model="$2" device="$3" weight_format="$4"
    local cache_size max_num_seqs
    cache_size=$(get_ovms_cache_size "$device") || return 1
    max_num_seqs=$(get_ovms_max_num_seqs)
    if [[ "${device^^}" == "NPU" ]]; then
        echo -e "[ovms-service] ${BLUE}Device ${YELLOW}NPU${BLUE}: cache size and max_num_seqs do not apply${NC}"
    else
        echo -e "[ovms-service] ${BLUE}Cache size: ${YELLOW}${cache_size} GB${NC} for device ${YELLOW}${device}${NC}, max_num_seqs: ${YELLOW}${max_num_seqs}${NC}"
    fi
    md_download_model "${OVMS_MS_DOWNLOAD_PATH}" \
        "$(md_payload_ovms "$model" "$model_type" "$device" "$weight_format" "$cache_size" "$max_num_seqs")" \
        "${model_type^^} (${model})"
}

md_teardown() {
    local rc=$1
    if [ "$rc" -ne 0 ]; then
        local log_file
        log_file="${OV_MODELS_ROOT}/model-download-$(date -u +%Y%m%dT%H%M%S.%NZ).log"
        docker logs "$MD_CONTAINER_ID" >"$log_file" 2>&1 || true
        echo -e "${RED}ERROR: model download failed. Last log lines:${NC}" >&2
        tail -n 20 "$log_file" >&2 2>/dev/null || true
        echo -e "${YELLOW}Full log persisted at: ${log_file}${NC}" >&2
    fi
    docker rm -f "$MD_CONTAINER_ID" >/dev/null || return 1
    # Failed runs skip the post-download ownership fix; do it here.
    fix_model_dir_ownership "${OV_MODELS_ROOT}"
    return "$rc"
}

fix_model_dir_ownership() {
    local host_dir="$1"
    [ -d "$host_dir" ] || return 0
    local real_dir
    real_dir=$(realpath -- "$host_dir") || return 1
    if [ "$real_dir" != "$OV_MODELS_ROOT" ] && [[ "$real_dir" != "$OV_MODELS_ROOT/"* ]]; then
        echo "ERROR: Refusing to change ownership outside the model cache." >&2
        return 1
    fi
    docker run --rm -u root \
        -v "${host_dir}:/target" \
        busybox sh -c "chown -R $(id -u):$(id -g) /target && chmod -R g+w /target && find /target -type d -exec chmod g+x {} +" 2>/dev/null || {
        echo -e "${YELLOW}WARNING: Could not fix ownership of ${host_dir}. Cache-size patching may fail.${NC}" >&2
    }
}

od_find_model_xml() {
    local xml
    for xml in "${OD_MODEL_OUTPUT_DIR}"/*.xml; do
        [ -f "$xml" ] && [ -f "${xml%.xml}.bin" ] && { printf '%s' "$xml"; return 0; }
    done
    return 1
}

set_evam_detection_model_path() {
    local host_xml
    host_xml=$(od_find_model_xml) || return 1
    export EVAM_DETECTION_MODEL_PATH="/home/pipeline-server/models/${host_xml#"${OV_MODELS_ROOT}"/}"
}

apply_ovms_concurrency_defaults() {
    local vlm_device="${VLM_TARGET_DEVICE^^}" llm_device="${LLM_TARGET_DEVICE^^}"
    if [ "$PM_VLM_CONCURRENT_DEFAULTED" = true ]; then
        case "$vlm_device" in
            CPU) export PM_VLM_CONCURRENT=2 ;;
            *GPU*) export PM_VLM_CONCURRENT=8 ;;
        esac
    fi
    if [ "$PM_LLM_CONCURRENT_DEFAULTED" = true ]; then
        case "$llm_device" in
            CPU|NPU) export PM_LLM_CONCURRENT=1 ;;
        esac
    fi
    if [ "$PM_MULTI_FRAME_COUNT_DEFAULTED" = true ] && [[ "$vlm_device" != "CPU" ]]; then
        export PM_MULTI_FRAME_COUNT=6
    fi
    echo -e "[ovms-service] ${BLUE}Concurrency - VLM: ${YELLOW}${PM_VLM_CONCURRENT}${BLUE}, LLM: ${YELLOW}${PM_LLM_CONCURRENT}${BLUE}, frames per caption: ${YELLOW}${PM_MULTI_FRAME_COUNT}${NC}"
}

md_verify_od_model() {
    if set_evam_detection_model_path; then
        echo -e "[video-ingestion] ${GREEN}Object detection model ${OD_MODEL_NAME} ready at $(od_find_model_xml)${NC}"
    else
        echo -e "${RED}ERROR: No OpenVINO IR (.xml + .bin) for ${OD_MODEL_NAME} found under ${OD_MODEL_OUTPUT_DIR} after download.${NC}" >&2
        return 1
    fi
}

get_ovms_cache_size() {
    local target_device="$1"
    if [[ -n "${OVMS_CACHE_SIZE_GB:-}" ]]; then
        echo -e "[ovms-service] ${YELLOW}OVMS_CACHE_SIZE_GB is set, overriding dynamic cache size with ${OVMS_CACHE_SIZE_GB} GB${NC}" >&2
        echo "$OVMS_CACHE_SIZE_GB"
        return 0
    fi

    local total_ram_gb cache_gb
    total_ram_gb=$(awk '/MemTotal/ {printf "%d", $2/1024/1024}' /proc/meminfo)

    case "$target_device" in
        *GPU*)
            local vram_bytes=0
            if [[ -r /sys/fs/cgroup/dmem.capacity ]]; then
                vram_bytes=$(awk '$1 ~ /\/vram/ && $2 > max { max = $2 } END { print max + 0 }' \
                    /sys/fs/cgroup/dmem.capacity)
            fi

            local lmem_file v
            for lmem_file in /sys/class/drm/card*/lmem_total_bytes \
                             /sys/class/drm/card*/device/tile*/physical_vram_size_bytes; do
                [[ -f "$lmem_file" ]] || continue
                v=$(cat "$lmem_file" 2>/dev/null)
                if [[ -n "$v" && "$v" -gt "$vram_bytes" ]] 2>/dev/null; then
                    vram_bytes="$v"
                fi
            done

            if [[ "$vram_bytes" -gt 0 ]] 2>/dev/null; then
                local dgpu_vram_gb=$((vram_bytes / 1073741824))
                cache_gb=$((dgpu_vram_gb * 33 / 100))
                cache_gb=$(( cache_gb < 2 ? 2 : cache_gb > 16 ? 16 : cache_gb ))
            else
                local card card_dev unknown_gpu=false
                for card in /sys/class/drm/card*; do
                    [[ "${card##*/}" == *-* ]] && continue
                    card_dev=$(readlink -f "${card}/device" 2>/dev/null) || continue
                    [[ "$(cat "${card_dev}/vendor" 2>/dev/null)" == "0x8086" ]] || continue
                    [[ "${card_dev##*/}" == "0000:00:02.0" ]] || unknown_gpu=true
                done
                if [[ "$unknown_gpu" == true ]]; then
                    echo -e "[ovms-service] ${YELLOW}WARNING: Found a non-integrated Intel GPU but could not read its VRAM from sysfs; using the iGPU cache size.${NC}" >&2
                    echo -e "[ovms-service] ${YELLOW}         If '${target_device}' is a discrete GPU, set OVMS_CACHE_SIZE_GB to the correct value.${NC}" >&2
                fi
                cache_gb=$((total_ram_gb * 25 / 100))
                cache_gb=$(( cache_gb < 2 ? 2 : cache_gb > 6 ? 6 : cache_gb ))
            fi
            ;;
        *)
            cache_gb=$((total_ram_gb * 25 / 100))
            cache_gb=$(( cache_gb < 2 ? 2 : cache_gb > 16 ? 16 : cache_gb ))
            ;;
    esac

    echo "$cache_gb"
}

get_ovms_max_num_seqs() {
    if [[ -n "${OVMS_MAX_NUM_SEQS:-}" ]]; then
        echo "$OVMS_MAX_NUM_SEQS"
        return 0
    fi
    local pm_total=$(( ${PM_VLM_CONCURRENT:-0} + ${PM_LLM_CONCURRENT:-0} ))
    echo $(( pm_total > 16 ? pm_total : 16 ))
}

get_ovms_weight_format() {
    local target_device="$1"
    case "$target_device" in
        *NPU*|*GPU*) echo "int4" ;;
        *) echo "int8" ;;
    esac
}

sanitize_ovms_metadata_name() {
    printf '%s' "$1" | sed 's#[^A-Za-z0-9_.-]#_#g'
}

get_ovms_storage_model_name() {
    local source_model="$1" target_device="$2" weight_format="$3" sanitized
    sanitized=$(sanitize_ovms_metadata_name "$source_model")
    if is_openvino_namespace_model "$source_model"; then
        printf '%s_%s' "$sanitized" "$target_device"
    else
        printf '%s_%s_%s' "$sanitized" "$target_device" "$weight_format"
    fi
}

reset_ovms_config() {
    local ovms_model_config="${OV_MODELS_ROOT}/${OVMS_MS_DOWNLOAD_PATH}/config.json"
    local models_to_keep=("$@")

    if [ ! -f "${ovms_model_config}" ]; then
        return 0
    fi

    python3 - "$ovms_model_config" "${models_to_keep[@]}" <<'PY'
import json
import sys

config_path = sys.argv[1]
models_to_keep = set(sys.argv[2:])

try:
    with open(config_path, encoding="utf-8") as config_file:
        config = json.load(config_file)
except Exception:
    raise SystemExit(0)

if "model_config_list" not in config:
    raise SystemExit(0)

original_count = len(config["model_config_list"])
config["model_config_list"] = [
    entry for entry in config["model_config_list"]
    if entry.get("config", {}).get("name") in models_to_keep
]
filtered_count = len(config["model_config_list"])

if filtered_count < original_count:
    with open(config_path, "w", encoding="utf-8") as config_file:
        json.dump(config, config_file, indent=4)
    removed = original_count - filtered_count
    print(f"Removed {removed} stale model(s) from OVMS config")

raise SystemExit(0)
PY
}

ovms_ms_model_dir() {
    local source_model="$1" target_device="$2" weight_format="$3"
    local device_lc format_lc
    device_lc=$(printf '%s' "$target_device" | sed -E 's/[^A-Za-z0-9._-]+/_/g' | tr '[:upper:]' '[:lower:]')
    format_lc=$(printf '%s' "$weight_format" | tr '[:upper:]' '[:lower:]')
    printf '%s/%s/openvino_models/%s/%s/%s' \
        "${OV_MODELS_ROOT}" "${OVMS_MS_DOWNLOAD_PATH}" "${device_lc}" "${format_lc}" "${source_model}"
}

ovms_model_present() {
    local model_dir
    model_dir=$(ovms_ms_model_dir "$1" "$2" "$3")
    [ -f "${model_dir}/graph.pbtxt" ] || return 1
    # Require exported OpenVINO IR weights (not just graph.pbtxt + raw chkpt/).
    # Text LLMs export openvino_model.{xml,bin}; VLMs export openvino_language_model.{xml,bin}
    # plus openvino_vision_embeddings_model.xml.
    if [ -f "${model_dir}/openvino_model.xml" ] && [ -f "${model_dir}/openvino_model.bin" ]; then
        :
    elif [ -f "${model_dir}/openvino_language_model.xml" ] && [ -f "${model_dir}/openvino_language_model.bin" ]; then
        :
    else
        return 1
    fi
    if grep -q 'VLM_CB' "${model_dir}/graph.pbtxt" 2>/dev/null; then
        ovms_model_is_vlm "$model_dir" || return 1
    fi
    return 0
}

ovms_model_is_vlm() {
    [ -f "$1/openvino_vision_embeddings_model.xml" ]
}

ovms_npu_plugin_config() {
    python3 - "$1" "$2" "$OVMS_NPU_MAX_PROMPT_LEN" "$OVMS_NPU_MIN_RESPONSE_LEN" <<'PY'
import json, re, sys

path, mode, max_prompt, min_response = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
with open(path) as f:
    text = f.read()
match = re.search(r"plugin_config:\s*'([^']*)'", text)
if not match:
    print(f"plugin_config not found in {path}", file=sys.stderr)
    sys.exit(1)
try:
    current = json.loads(match.group(1) or "{}")
except json.JSONDecodeError as exc:
    print(f"plugin_config in {path} is not valid JSON: {exc}", file=sys.stderr)
    sys.exit(1)

limits = {"MAX_PROMPT_LEN": max_prompt, "MIN_RESPONSE_LEN": min_response}
updated = json.loads(json.dumps(current))
updated.update(limits)
npu_props = updated.get("DEVICE_PROPERTIES", {}).get("NPU")
if isinstance(npu_props, dict):
    npu_props.update(limits)
if updated == current:
    sys.exit(0)
if mode == "check":
    sys.exit(10)
with open(path, "w") as f:
    f.write(text[:match.start(1)] + json.dumps(updated, separators=(", ", ": ")) + text[match.end(1):])
PY
}

patch_ovms_npu_plugin_config() {
    local model_dir="$1" rc=0
    ovms_npu_plugin_config "${model_dir}/graph.pbtxt" check || rc=$?
    [ "$rc" -eq 0 ] && return 0
    if [ "$rc" -eq 10 ]; then
        fix_model_dir_ownership "${model_dir}"
        ovms_npu_plugin_config "${model_dir}/graph.pbtxt" write && rc=0 || rc=1
    fi
    if [ "$rc" -ne 0 ]; then
        echo -e "${RED}ERROR: Failed to set NPU prompt limits in ${model_dir}/graph.pbtxt${NC}" >&2
        return 1
    fi
    echo -e "[ovms-service] ${BLUE}Set NPU limits: ${YELLOW}MAX_PROMPT_LEN=${OVMS_NPU_MAX_PROMPT_LEN}, MIN_RESPONSE_LEN=${OVMS_NPU_MIN_RESPONSE_LEN}${NC} in graph.pbtxt"
}

apply_ovms_npu_llm_limits() {
    local derived_chars=$(( (OVMS_NPU_MAX_PROMPT_LEN - 256) * 2 ))
    if [ "$PM_LLM_MAX_CONTEXT_LENGTH_DEFAULTED" = true ]; then
        export PM_LLM_MAX_CONTEXT_LENGTH=$derived_chars
    elif ! [[ "$PM_LLM_MAX_CONTEXT_LENGTH" =~ ^[0-9]+$ ]] || (( PM_LLM_MAX_CONTEXT_LENGTH > derived_chars )); then
        echo -e "[ovms-service] ${YELLOW}WARNING: PM_LLM_MAX_CONTEXT_LENGTH=${PM_LLM_MAX_CONTEXT_LENGTH} exceeds the ~${derived_chars} chars that fit OVMS_NPU_MAX_PROMPT_LEN=${OVMS_NPU_MAX_PROMPT_LEN}; NPU may reject long summary prompts.${NC}" >&2
    fi
    if [ "$PM_SUMMARIZATION_MAX_COMPLETION_TOKENS_DEFAULTED" = true ]; then
        export PM_SUMMARIZATION_MAX_COMPLETION_TOKENS=$OVMS_NPU_MIN_RESPONSE_LEN
    elif ! [[ "$PM_SUMMARIZATION_MAX_COMPLETION_TOKENS" =~ ^[0-9]+$ ]] || (( PM_SUMMARIZATION_MAX_COMPLETION_TOKENS > OVMS_NPU_MIN_RESPONSE_LEN )); then
        echo -e "[ovms-service] ${YELLOW}WARNING: PM_SUMMARIZATION_MAX_COMPLETION_TOKENS=${PM_SUMMARIZATION_MAX_COMPLETION_TOKENS} exceeds OVMS_NPU_MIN_RESPONSE_LEN=${OVMS_NPU_MIN_RESPONSE_LEN}; NPU output may be cut short without notice.${NC}" >&2
    fi
    echo -e "[ovms-service] ${BLUE}NPU LLM limits - prompt: ${YELLOW}${OVMS_NPU_MAX_PROMPT_LEN}${BLUE} tokens (PM budget ${YELLOW}${PM_LLM_MAX_CONTEXT_LENGTH}${BLUE} chars), response: ${YELLOW}${PM_SUMMARIZATION_MAX_COMPLETION_TOKENS}${BLUE} tokens${NC}"
}

add_model_to_ovms_config() {
    local config_path="$1" model_name="$2" model_path="$3" relative_path
    relative_path=$(realpath --relative-to="$(dirname "$config_path")" "$model_path")

    python3 - "$config_path" "$model_name" "$relative_path" <<'PY'
import json
import os
import sys

config_path, model_name, base_path = sys.argv[1:4]

if os.path.exists(config_path):
    with open(config_path, 'r') as f:
        config = json.load(f)
else:
    config = {"model_config_list": []}

for model in config.get("model_config_list", []):
    if model.get("config", {}).get("name") == model_name:
        print(f"Model {model_name} already in config")
        sys.exit(0)

config.setdefault("model_config_list", []).append({
    "config": {"name": model_name, "base_path": base_path}
})

with open(config_path, 'w') as f:
    json.dump(config, f, indent=2)
print(f"Added {model_name} to config")
PY
}

finalize_ovms_model() {
    local model="$1" target_device="$2" weight_format="$3"
    local model_dir storage_model_name desired_cache_size existing_cache_size
    local desired_max_num_seqs existing_max_num_seqs

    model_dir=$(ovms_ms_model_dir "$model" "$target_device" "$weight_format")
    if [ ! -f "${model_dir}/graph.pbtxt" ]; then
        echo -e "${RED}ERROR: Converted OVMS model not found at ${model_dir} (missing graph.pbtxt).${NC}" >&2
        return 1
    fi

    desired_cache_size=$(get_ovms_cache_size "$target_device") || return 1
    existing_cache_size=$(sed -nE 's/.*cache_size:[[:space:]]*([0-9]+).*/\1/p' "${model_dir}/graph.pbtxt" 2>/dev/null | head -n 1)
    if [[ -n "$existing_cache_size" && "$existing_cache_size" -ne "$desired_cache_size" ]]; then
        fix_model_dir_ownership "${model_dir}"
        sed -i -E "s/cache_size:[[:space:]]*${existing_cache_size}/cache_size: ${desired_cache_size}/" "${model_dir}/graph.pbtxt" || {
            echo -e "${RED}ERROR: Failed to patch cache_size in ${model_dir}/graph.pbtxt${NC}" >&2
            return 1
        }
        echo -e "[ovms-service] ${BLUE}Updated cache size: ${YELLOW}${existing_cache_size} → ${desired_cache_size} GB${NC} in graph.pbtxt"
    fi

    desired_max_num_seqs=$(get_ovms_max_num_seqs)
    existing_max_num_seqs=$(sed -nE 's/.*max_num_seqs:[[:space:]]*([0-9]+).*/\1/p' "${model_dir}/graph.pbtxt" 2>/dev/null | head -n 1)
    if [[ -n "$existing_max_num_seqs" && "$existing_max_num_seqs" -ne "$desired_max_num_seqs" ]]; then
        fix_model_dir_ownership "${model_dir}"
        sed -i -E "s/max_num_seqs:[[:space:]]*${existing_max_num_seqs}/max_num_seqs: ${desired_max_num_seqs}/" "${model_dir}/graph.pbtxt" || {
            echo -e "${RED}ERROR: Failed to patch max_num_seqs in ${model_dir}/graph.pbtxt${NC}" >&2
            return 1
        }
        echo -e "[ovms-service] ${BLUE}Updated max_num_seqs: ${YELLOW}${existing_max_num_seqs} → ${desired_max_num_seqs}${NC} in graph.pbtxt"
    fi

    if [[ "${target_device^^}" == "NPU" ]]; then
        if ovms_model_is_vlm "$model_dir"; then
            if [[ "$model" == "$LLM_MODEL_NAME" && "$target_device" == "$LLM_TARGET_DEVICE" && \
                  "$weight_format" == "$LLM_COMPRESSION_WEIGHT_FORMAT" ]]; then
                echo -e "${RED}ERROR: LLM_TARGET_DEVICE=NPU needs a text-only LLM, but ${model} is a vision-language model.${NC}" >&2
                echo -e "${YELLOW}Set OVMS_LLM_MODEL_NAME to a text-only model (e.g. OpenVINO/Phi-3.5-mini-instruct-int4-cw-ov) or set LLM_TARGET_DEVICE to GPU or CPU.${NC}" >&2
                return 1
            fi
        else
            patch_ovms_npu_plugin_config "$model_dir" || return 1
        fi
    fi

    storage_model_name=$(get_ovms_storage_model_name "$model" "$target_device" "$weight_format")
    add_model_to_ovms_config "${OV_MODELS_ROOT}/${OVMS_MS_DOWNLOAD_PATH}/config.json" "${storage_model_name}" "${model_dir}"
}

check_openvino_repo_device() {
    local model="$1" device="$2"
    is_openvino_namespace_model "$model" || return 0
    local short_name="${model##*/}"
    if [[ "${device^^}" == "NPU" && "${short_name,,}" != *cw* ]]; then
        echo -e "[ovms-service] ${RED}ERROR: ${model} cannot be downloaded for NPU. For OpenVINO/* repos on NPU, model-download only pulls NPU-optimized channel-wise repos (name contains '-cw-'), for example OpenVINO/Phi-3.5-mini-instruct-int4-cw-ov or OpenVINO/Qwen3-8B-int4-cw-ov.${NC}" >&2
        return 1
    fi
    if [[ "${device^^}" != "NPU" && "${short_name,,}" == *cw* ]]; then
        echo -e "[ovms-service] ${RED}ERROR: ${model} is an NPU-optimized channel-wise repo and cannot be downloaded for ${device}. Use the same model without '-cw-' (for example ${model/-cw-/-}), or target NPU.${NC}" >&2
        return 1
    fi
}

md_finalize_or_queue_ovms() {
    local model="$1" device="$2" weight_format="$3" storage_name="$4" need_flag_var="$5"
    if ovms_model_present "$model" "$device" "$weight_format"; then
        echo -e "[ovms-service] ${GREEN}Model ${YELLOW}${storage_name}${GREEN} already exists. Skipping export.${NC}"
        finalize_ovms_model "$model" "$device" "$weight_format"
    else
        check_openvino_repo_device "$model" "$device" || return 1
        echo -e "[ovms-service] ${YELLOW}Model ${RED}${storage_name}${YELLOW} not found. Queueing download...${NC}"
        printf -v "$need_flag_var" '%s' true
    fi
}

md_run_od_download() {
    md_start_service huggingface || return 1
    md_wait_healthy || { md_teardown 1; return 1; }
    md_download_model "${OD_MODEL_DOWNLOAD_PATH}" "$(md_payload_od "$OD_MODEL_NAME")" \
        "Object Detection (${OD_MODEL_NAME})" || { md_teardown 1; return 1; }

    local rc=0
    fix_model_dir_ownership "${OV_MODELS_ROOT}/${OD_MODEL_DOWNLOAD_PATH}" || rc=1
    md_verify_od_model || rc=1
    md_teardown "$rc"
}

md_run_ovms_downloads() {
    md_start_service "openvino" || return 1
    md_wait_healthy || { md_teardown 1; return 1; }
    if [ "$MD_NEED_VLM" = true ]; then
        md_download_ovms_model vlm "${VLM_MODEL_NAME:-}" "$VLM_TARGET_DEVICE" \
            "$VLM_COMPRESSION_WEIGHT_FORMAT" || { md_teardown 1; return 1; }
    fi
    if [ "$MD_NEED_LLM" = true ]; then
        md_download_ovms_model llm "$LLM_MODEL_NAME" "$LLM_TARGET_DEVICE" \
            "$LLM_COMPRESSION_WEIGHT_FORMAT" || { md_teardown 1; return 1; }
    fi

    local rc=0
    fix_model_dir_ownership "${OV_MODELS_ROOT}/${OVMS_MS_DOWNLOAD_PATH}" || rc=1
    if [ "$rc" -eq 0 ] && [ "$MD_NEED_VLM" = true ]; then
        finalize_ovms_model "$VLM_MODEL_NAME" "$VLM_TARGET_DEVICE" "$VLM_COMPRESSION_WEIGHT_FORMAT" || rc=1
    fi
    if [ "$rc" -eq 0 ] && [ "$MD_NEED_LLM" = true ]; then
        finalize_ovms_model "$LLM_MODEL_NAME" "$LLM_TARGET_DEVICE" "$LLM_COMPRESSION_WEIGHT_FORMAT" || rc=1
    fi
    md_teardown "$rc"
}

md_run_downloads() {
    local rc=0
    if [ "$MD_NEED_OD" = true ]; then
        md_run_od_download || rc=1
    fi
    if [ "$MD_NEED_VLM" = true ] || [ "$MD_NEED_LLM" = true ]; then
        md_run_ovms_downloads || rc=1
    fi
    return "$rc"
}

# ==============================================================================
# Deploy & Config Orchestration
# ==============================================================================

run_stack() {
    local action="$1" mode="$2"
    local nginx_config_dir="${PWD}/config/nginx"
    local is_config=false
    [ "$action" = config ] && is_config=true

    vss_pull_always=false
    case "${PULL_ALWAYS:-false}" in
        true|TRUE|True|1) vss_pull_always=true ;;
        false|FALSE|False|0) ;;
        *)
            echo -e "${RED}ERROR: PULL_ALWAYS must be true or false (got '${PULL_ALWAYS}').${NC}" >&2
            return 1
            ;;
    esac
    if [ "$vss_pull_always" = true ] && [ "$is_config" = true ]; then
        echo -e "${YELLOW}Note: PULL_ALWAYS only applies when deploying; ignored for config.${NC}"
    fi

    # Base configuration
    # Compose resolves relative bind paths from docker/, not the application root.
    OV_MODELS_ROOT=$(realpath -m -- "${OV_MODELS_ROOT:-ov_models}") || return 1
    if [[ "$OV_MODELS_ROOT" == / || "$OV_MODELS_ROOT" == *:* ]]; then
        echo "ERROR: OV_MODELS_ROOT must be a dedicated model directory without colons." >&2
        return 1
    fi
    export OV_MODELS_ROOT
    export APP_HOST_PORT="${APP_HOST_PORT:-12345}"
    export HOST_IP="${HOST_IP:-$(ip route get 1 | awk '{print $7}')}"
    export VSS_IP="${VSS_IP:-${HOST_IP}}"
    export PM_PUBLIC_BASE_URL="${PM_PUBLIC_BASE_URL:-http://${HOST_IP}:${APP_HOST_PORT}}"

    resolve_image_env
    echo -e "${GREEN}Using registry: ${YELLOW}${REGISTRY} ${NC}"

    export VLM_COMPRESSION_WEIGHT_FORMAT="${VLM_COMPRESSION_WEIGHT_FORMAT:-}"
    export VLM_TARGET_DEVICE="${VLM_TARGET_DEVICE:-CPU}"
    export ENABLE_VLLM="${ENABLE_VLLM:-false}"
    export ENABLE_VLLM_GPU="${ENABLE_VLLM_GPU:-false}"
    USER_GROUP_ID=$(id -g)
    VIDEO_GROUP_ID=$(getent group video | awk -F: '{printf "%s\n", $3}')
    RENDER_GROUP_ID=$(getent group render | awk -F: '{printf "%s\n", $3}')
    export USER_GROUP_ID VIDEO_GROUP_ID RENDER_GROUP_ID

    # Pipeline Manager tuning (track defaulted flags for vLLM/NPU auto-adjustments)
    PM_SUMMARIZATION_MAX_COMPLETION_TOKENS_DEFAULTED=false
    if [[ -z "${PM_SUMMARIZATION_MAX_COMPLETION_TOKENS:-}" ]]; then
        export PM_SUMMARIZATION_MAX_COMPLETION_TOKENS=4000
        PM_SUMMARIZATION_MAX_COMPLETION_TOKENS_DEFAULTED=true
    fi
    PM_CAPTIONING_MAX_COMPLETION_TOKENS_DEFAULTED=false
    if [[ -z "${PM_CAPTIONING_MAX_COMPLETION_TOKENS:-}" ]]; then
        export PM_CAPTIONING_MAX_COMPLETION_TOKENS=1024
        PM_CAPTIONING_MAX_COMPLETION_TOKENS_DEFAULTED=true
    fi
    PM_LLM_MAX_CONTEXT_LENGTH_DEFAULTED=false
    if [[ -z "${PM_LLM_MAX_CONTEXT_LENGTH:-}" ]]; then
        export PM_LLM_MAX_CONTEXT_LENGTH=90000
        PM_LLM_MAX_CONTEXT_LENGTH_DEFAULTED=true
    fi
    PM_LLM_CONCURRENT_DEFAULTED=false
    if [[ -z "${PM_LLM_CONCURRENT:-}" ]]; then
        export PM_LLM_CONCURRENT=2
        PM_LLM_CONCURRENT_DEFAULTED=true
    fi
    PM_VLM_CONCURRENT_DEFAULTED=false
    if [[ -z "${PM_VLM_CONCURRENT:-}" ]]; then
        export PM_VLM_CONCURRENT=4
        PM_VLM_CONCURRENT_DEFAULTED=true
    fi
    PM_MULTI_FRAME_COUNT_DEFAULTED=false
    if [[ -z "${PM_MULTI_FRAME_COUNT:-}" ]]; then
        export PM_MULTI_FRAME_COUNT=12
        PM_MULTI_FRAME_COUNT_DEFAULTED=true
    fi

    # OVMS service
    LLM_TARGET_DEVICE_DEFAULTED=false
    if [[ -z "${LLM_TARGET_DEVICE:-}" ]]; then
        export LLM_TARGET_DEVICE=CPU
        LLM_TARGET_DEVICE_DEFAULTED=true
    fi
    export LLM_COMPRESSION_WEIGHT_FORMAT="${LLM_COMPRESSION_WEIGHT_FORMAT:-}"
    export OVMS_NPU_MAX_PROMPT_LEN="${OVMS_NPU_MAX_PROMPT_LEN:-8192}"
    export OVMS_NPU_MIN_RESPONSE_LEN="${OVMS_NPU_MIN_RESPONSE_LEN:-1024}"

    # Audio Analyzer
    export ASR_DEVICE="${ASR_DEVICE:-CPU}"
    export ASR_WEIGHT_FORMAT="${ASR_WEIGHT_FORMAT:-fp32}"
    export ASR_DIARIZATION="${ASR_DIARIZATION:-false}"
    export AUDIO_SENTIMENT_ENABLED="${AUDIO_SENTIMENT_ENABLED:-false}"

    # MinIO / OVMS allowed media domains
    export OVMS_ALLOWED_MEDIA_DOMAINS="${OVMS_ALLOWED_MEDIA_DOMAINS:-${MINIO_HOST:-minio-service},localhost}"

    # Vector DB & Multimodal Embedding
    export VDMS_VDB_HOST_PORT="${VDMS_VDB_HOST_PORT:-55555}"
    export VDMS_VDB_HOST="${VDMS_VDB_HOST:-vdms-vector-db}"
    export MULTIMODAL_EMBEDDING_HOST="${MULTIMODAL_EMBEDDING_HOST:-multimodal-embedding-serving}"
    export MULTIMODAL_EMBEDDING_ENDPOINT="${MULTIMODAL_EMBEDDING_ENDPOINT:-http://${MULTIMODAL_EMBEDDING_HOST}:8000/embeddings}"

    export VECTORDB_BACKEND="${VECTORDB_BACKEND:-milvus}"
    if [ "$VECTORDB_BACKEND" != "vdms" ] && [ "$VECTORDB_BACKEND" != "milvus" ]; then
        echo -e "${RED}ERROR: VECTORDB_BACKEND must be 'vdms' or 'milvus' (got '${VECTORDB_BACKEND}').${NC}" >&2
        return 1
    fi
    export RETRIEVER_BACKEND="${VECTORDB_BACKEND}"
    export VECTOR_RETRIEVER_HOST_PORT="${VECTOR_RETRIEVER_HOST_PORT:-6008}"
    export VDB_METRIC_TYPE="${VDB_METRIC_TYPE:-IP}"
    export VDB_INDEX_TYPE="${VDB_INDEX_TYPE:-FLAT}"
    export VS_RETRIEVER_ENDPOINT="${VS_RETRIEVER_ENDPOINT:-http://vector-retriever:8000/query}"
    if [ "$VECTORDB_BACKEND" = "milvus" ]; then
        export MILVUS_HOST_PORT="${MILVUS_HOST_PORT:-19530}"
        export MILVUS_METRICS_HOST_PORT="${MILVUS_METRICS_HOST_PORT:-9091}"
        export MILVUS_URI="${MILVUS_URI:-http://milvus-standalone:19530}"
    fi

    # Multimodal DataPrep
    export MM_DATAPREP_HOST_PORT="${MM_DATAPREP_HOST_PORT:-6016}"
    export MM_DATAPREP_HOST="${MM_DATAPREP_HOST:-multimodal-dataprep}"
    export MM_DATAPREP_ENDPOINT="${MM_DATAPREP_ENDPOINT:-http://${MM_DATAPREP_HOST}:8000}"
    export VIDEO_UPLOAD_ENDPOINT="${VIDEO_UPLOAD_ENDPOINT:-http://pipeline-manager:3000}"
    export DEFAULT_BUCKET_NAME="${DEFAULT_BUCKET_NAME:-video-summary}"
    export DETECTION_MODELS_MOUNT_PATH="${DETECTION_MODELS_MOUNT_PATH:-/app/models/object-detection}"

    export FRAME_INTERVAL="${FRAME_INTERVAL:-15}"
    export ENABLE_OBJECT_DETECTION="${ENABLE_OBJECT_DETECTION:-true}"
    export DATAPREP_DETECTION_MODEL="${DATAPREP_DETECTION_MODEL:-}"
    export DATAPREP_DETECTION_CLASSES="${DATAPREP_DETECTION_CLASSES-}"
    export DETECTION_CONFIDENCE="${DETECTION_CONFIDENCE:-0.85}"
    export ROI_CONSOLIDATION_ENABLED="${ROI_CONSOLIDATION_ENABLED:-false}"
    export ROI_CONSOLIDATION_IOU_THRESHOLD="${ROI_CONSOLIDATION_IOU_THRESHOLD:-0.2}"
    export ROI_CONSOLIDATION_CLASS_AWARE="${ROI_CONSOLIDATION_CLASS_AWARE:-false}"
    export ROI_CONSOLIDATION_CONTEXT_SCALE="${ROI_CONSOLIDATION_CONTEXT_SCALE:-0.2}"
    export FRAMES_TEMP_DIR="${FRAMES_TEMP_DIR:-/tmp/dataprep}"

    export MM_DATAPREP_LOG_LEVEL="${MM_DATAPREP_LOG_LEVEL:-INFO}"
    export MM_DATAPREP_ALLOW_DUPLICATE_UPLOADS="${MM_DATAPREP_ALLOW_DUPLICATE_UPLOADS:-true}"
    export MAX_PARALLEL_WORKERS="${MAX_PARALLEL_WORKERS:-}"
    export EMBEDDING_BATCH_SIZE="${EMBEDDING_BATCH_SIZE:-32}"
    export ALLOW_ORIGINS="${ALLOW_ORIGINS:-*}"
    export ALLOW_METHODS="${ALLOW_METHODS:-*}"
    export ALLOW_HEADERS="${ALLOW_HEADERS:-*}"

    export EMBEDDING_SERVER_PORT="${EMBEDDING_SERVER_PORT:-9777}"
    export DEFAULT_START_OFFSET_SEC="${DEFAULT_START_OFFSET_SEC:-0}"
    export DEFAULT_CLIP_DURATION="${DEFAULT_CLIP_DURATION:--1}"
    export DEFAULT_NUM_FRAMES="${DEFAULT_NUM_FRAMES:-64}"
    export SDK_USE_OPENVINO="${SDK_USE_OPENVINO:-true}"
    export DATAPREP_EMBEDDING_DEVICE="${DATAPREP_EMBEDDING_DEVICE:-CPU}"
    export DATAPREP_DETECTION_DEVICE="${DATAPREP_DETECTION_DEVICE:-CPU}"
    export MME_EMBEDDING_DEVICE="${MME_EMBEDDING_DEVICE:-CPU}"

    if [ "${ENABLE_EMBEDDING_GPU:-false}" = true ]; then
        export DATAPREP_EMBEDDING_DEVICE=GPU
    fi

    if [[ "${DATAPREP_EMBEDDING_DEVICE}" == GPU* ]] || [[ "${DATAPREP_DETECTION_DEVICE}" == GPU* ]] || [[ "${MME_EMBEDDING_DEVICE}" == GPU* ]]; then
        configure_device "GPU"
    elif [[ "${DATAPREP_EMBEDDING_DEVICE}" == NPU* ]] || [[ "${DATAPREP_DETECTION_DEVICE}" == NPU* ]] || [[ "${MME_EMBEDDING_DEVICE}" == NPU* ]]; then
        configure_device "NPU"
    else
        configure_device "CPU"
    fi

    export EMBEDDING_USE_OV="${EMBEDDING_USE_OV:-$SDK_USE_OPENVINO}"
    if [[ "${MME_EMBEDDING_DEVICE}" == GPU* ]] || [[ "${MME_EMBEDDING_DEVICE}" == NPU* ]]; then
        export EMBEDDING_USE_OV=true
    fi
    if [[ "${MME_EMBEDDING_DEVICE}" == GPU* ]]; then
        export VIDEO_FRAME_BATCH_SIZE="${VIDEO_FRAME_BATCH_SIZE:-256}"
    fi

    if [ "$mode" != "summary" ]; then
        local embedding_model_display embedding_endpoint_display
        if [ "$mode" = "unified" ]; then
            embedding_model_display="${TEXT_EMBEDDING_MODEL:-"(not provided)"}"
        else
            embedding_model_display="${MULTIMODAL_EMBEDDING_MODEL:-"(not provided)"}"
        fi
        embedding_endpoint_display="${MULTIMODAL_EMBEDDING_ENDPOINT:-"(not configured)"}"

        echo -e "[multimodal-dataprep] ${BLUE}Runtime Summary (per-component devices, default CPU):${NC}"
        echo -e "  • [multimodal-dataprep] Embedding Device: ${YELLOW}${DATAPREP_EMBEDDING_DEVICE}${NC} (in-process SDK embedding)."
        echo -e "  • [multimodal-dataprep] Detection Device: ${YELLOW}${DATAPREP_DETECTION_DEVICE}${NC}"
        if [ "$mode" = "unified" ]; then
            echo -e "  • [multimodal-dataprep] Object Detection: ${YELLOW}disabled${NC} (unified mode embeds summary text only)."
        else
            echo -e "  • [multimodal-dataprep] Detection Model: ${YELLOW}${DATAPREP_DETECTION_MODEL:-"(not set)"}${NC} (object detection enabled: ${ENABLE_OBJECT_DETECTION})"
        fi
        echo -e "  • [multimodal-embedding-serving] Embedding Device: ${YELLOW}${MME_EMBEDDING_DEVICE}${NC} (used by video-search at ${embedding_endpoint_display})."
        echo -e "  • [multimodal-embedding-serving] Embedding Model: ${YELLOW}${embedding_model_display}${NC}"
    fi

    # Video Search & UI
    export VS_WATCHER_DIR="${VS_WATCHER_DIR:-$PWD/data}"
    export VS_DELETE_PROCESSED_FILES="${VS_DELETE_PROCESSED_FILES:-false}"
    export VS_INITIAL_DUMP="${VS_INITIAL_DUMP:-false}"
    export VS_WATCH_DIRECTORY_RECURSIVE="${VS_WATCH_DIRECTORY_RECURSIVE:-false}"
    export VS_DEBOUNCE_TIME="${VS_DEBOUNCE_TIME:-10}"
    export VS_WATCH_BATCH_SIZE="${VS_WATCH_BATCH_SIZE:-10}"
    export VS_BATCH_JOB_POLL_INTERVAL_SECONDS="${VS_BATCH_JOB_POLL_INTERVAL_SECONDS:-0.5}"
    export VS_BATCH_JOB_TIMEOUT_SECONDS="${VS_BATCH_JOB_TIMEOUT_SECONDS:-3600}"
    export VS_HOST="${VS_HOST:-video-search}"
    export VS_ENDPOINT="${VS_ENDPOINT:-http://${VS_HOST}:8000}"

    export UI_PM_ENDPOINT="${UI_PM_ENDPOINT:-/manager}"
    export UI_ASSETS_ENDPOINT="${UI_ASSETS_ENDPOINT:-/datastore}"
    export ENABLE_METRICS_MANAGER="${ENABLE_METRICS_MANAGER:-true}"

    # Object detection model (video-ingestion)
    unset LLM_MODEL_NAME VLM_STORAGE_MODEL_NAME LLM_STORAGE_MODEL_NAME
    if [ "$mode" != "search" ]; then
        if [[ -n "${OD_MODEL_NAME:-}" && ! "$OD_MODEL_NAME" =~ ^OpenVINO/[a-zA-Z0-9_][a-zA-Z0-9_.-]*$ ]]; then
            echo "ERROR: OD_MODEL_NAME must be an OpenVINO/<repo> detection model." >&2
            return 1
        fi
        export OD_MODEL_DOWNLOAD_PATH="object-detection"
        export EVAM_DETECTION_MODEL="${OD_MODEL_NAME:-}"
        export OD_MODEL_OUTPUT_DIR="${OV_MODELS_ROOT}/${OD_MODEL_DOWNLOAD_PATH}/huggingface/${EVAM_DETECTION_MODEL//\//_}"
        export EVAM_DETECTION_MODEL_PATH=""
        echo -e "[video-ingestion] ${GREEN}Object detection model: ${YELLOW}${OD_MODEL_NAME:-}${GREEN} (output: ${YELLOW}${OD_MODEL_OUTPUT_DIR}${GREEN})${NC}"
    fi

    # Required environment validation (deploy only; config allows dry-run inspection)
    if [ "$is_config" = false ]; then
        local required_var npu_limit_var missing_required=false env_file="${ENV_FILE:-.env}"
        for required_var in MINIO_ROOT_USER MINIO_ROOT_PASSWORD POSTGRES_USER POSTGRES_PASSWORD RABBITMQ_USER RABBITMQ_PASSWORD; do
            require_env "$required_var" "Run 'make init-env' or export it in your shell." || missing_required=true
        done
        if [ "$mode" != "search" ]; then
            for required_var in VLM_MODEL_NAME ASR_MODEL OD_MODEL_NAME; do
                require_env "$required_var" "Required for ${mode} mode." || missing_required=true
            done
        fi
        if [ "$mode" = "search" ] || [ "$mode" = "dual" ]; then
            require_env MULTIMODAL_EMBEDDING_MODEL "Required for Video Search embedding (${mode} mode)." || missing_required=true
        fi
        if { [ "$mode" = "search" ] || [ "$mode" = "dual" ]; } && [[ ! "${ENABLE_OBJECT_DETECTION,,}" =~ ^(false|0|no|off)$ ]]; then
            require_env DATAPREP_DETECTION_MODEL "Set a Hugging Face OpenVINO detection model (OpenVINO/<repo>; see https://huggingface.co/OpenVINO) or set ENABLE_OBJECT_DETECTION=false." || missing_required=true
        fi
        if [ "$mode" = "unified" ]; then
            require_env TEXT_EMBEDDING_MODEL "Required for unified mode." || missing_required=true
        fi
        if [ "$missing_required" = true ]; then
            echo -e "${YELLOW}Configure missing values in ${env_file} (see docs/user-guide/get-started.md for supported models), export them in your shell, or pass non-secret overrides to make (e.g. make deploy-${mode} VLM_MODEL_NAME=...).${NC}" >&2
            return 1
        fi

        if [[ -n "${OVMS_CACHE_SIZE_GB:-}" ]] && ! [[ "$OVMS_CACHE_SIZE_GB" =~ ^[1-9][0-9]*$ ]]; then
            echo -e "${RED}ERROR: OVMS_CACHE_SIZE_GB must be a positive integer (got '${OVMS_CACHE_SIZE_GB}').${NC}" >&2
            echo -e "${YELLOW}This value sets the OVMS KV cache size in GB (e.g., 4, 8, 10).${NC}" >&2
            return 1
        fi
        if [[ -n "${OVMS_MAX_NUM_SEQS:-}" ]] && ! [[ "$OVMS_MAX_NUM_SEQS" =~ ^[1-9][0-9]*$ ]]; then
            echo -e "${RED}ERROR: OVMS_MAX_NUM_SEQS must be a positive integer (got '${OVMS_MAX_NUM_SEQS}').${NC}" >&2
            echo -e "${YELLOW}This value caps how many sequences OVMS batches together (e.g., 16, 32).${NC}" >&2
            return 1
        fi
        for npu_limit_var in OVMS_NPU_MAX_PROMPT_LEN OVMS_NPU_MIN_RESPONSE_LEN; do
            if ! [[ "${!npu_limit_var}" =~ ^[1-9][0-9]*$ ]]; then
                echo -e "${RED}ERROR: ${npu_limit_var} must be a positive integer (got '${!npu_limit_var}').${NC}" >&2
                return 1
            fi
        done
        if (( OVMS_NPU_MAX_PROMPT_LEN <= 512 )); then
            echo -e "${RED}ERROR: OVMS_NPU_MAX_PROMPT_LEN must be greater than 512 (got '${OVMS_NPU_MAX_PROMPT_LEN}').${NC}" >&2
            return 1
        fi
    fi

    # Host accelerator device mounts
    if [ -d /dev/dri ] && [ -n "$(ls -A /dev/dri 2>/dev/null)" ]; then
        export DRI_MOUNT_PATH="/dev/dri"
        echo -e "${GREEN}/dev/dri found and not empty. Will mount.${NC}"
    else
        export DRI_MOUNT_PATH="/dev/null"
        echo -e "${YELLOW}/dev/dri not found or empty, will mount /dev/null instead.${NC}"
    fi
    if [ -e /dev/accel/accel0 ]; then
        export ACCEL_MOUNT_PATH="/dev/accel/accel0"
        echo -e "${GREEN}/dev/accel/accel0 found. NPU device available and will be mounted.${NC}"
    else
        export ACCEL_MOUNT_PATH="/dev/null"
        echo -e "${YELLOW}/dev/accel/accel0 not found, NPU not available. Will mount /dev/null instead.${NC}"
    fi

    # Model-download settings
    export MODEL_DOWNLOAD_IMAGE="${MODEL_DOWNLOAD_IMAGE:-intel/model-download:${MODEL_DOWNLOAD_TAG:-latest}}"
    export MODEL_DOWNLOAD_OVMS_TAG="${MODEL_DOWNLOAD_OVMS_TAG:-v2026.5.1}"
    export OVMS_MS_DOWNLOAD_PATH="${OVMS_MS_DOWNLOAD_PATH:-ovms}"
    export MODEL_DOWNLOAD_HOST_PORT="${MODEL_DOWNLOAD_HOST_PORT:-8640}"
    export MODEL_DOWNLOAD_JOB_TIMEOUT="${MODEL_DOWNLOAD_JOB_TIMEOUT:-5400}"
    MD_API_URL="http://127.0.0.1:${MODEL_DOWNLOAD_HOST_PORT}"
    MD_NEED_OD=false
    MD_NEED_VLM=false
    MD_NEED_LLM=false

    # Compose file & mode assembly
    local compose_args=(-f docker/compose.base.yaml)
    local deployment_label="" ui_profile="" vectordb_backend_label=""
    export EMBEDDING_MODEL_NAME="${MULTIMODAL_EMBEDDING_MODEL:-}"

    case "$mode" in
        summary)
            unset VS_INDEX_NAME
            export NGINX_UI_CONFIG="${nginx_config_dir}/singleton_ui.conf"
            export APP_FEATURE_MUX="ATOMIC"
            export APP_SUMMARY_FEATURE="FEATURE_ON"
            export APP_SEARCH_FEATURE="FEATURE_OFF"
            export UI_LIVE_STREAMS_FEATURE="FEATURE_OFF"
            deployment_label="Summary-only UI deployment. For summarizing video content."
            ui_profile="singleton_summary_ui"
            compose_args+=(-f docker/compose.summary.yaml)
            ;;
        search)
            export VS_INDEX_NAME="video_frame_embeddings"
            export NGINX_UI_CONFIG="${nginx_config_dir}/singleton_ui.conf"
            export APP_FEATURE_MUX="ATOMIC"
            export APP_SUMMARY_FEATURE="FEATURE_OFF"
            export APP_SEARCH_FEATURE="FEATURE_ON"
            export UI_LIVE_STREAMS_FEATURE="FEATURE_ON"
            export LIVE_STREAM_ENABLED="true"
            export DATAPREP_ENABLE_OBJECT_DETECTION="${ENABLE_OBJECT_DETECTION}"
            deployment_label="Search-only UI deployment. For searching over video frame embeddings."
            ui_profile="singleton_search_ui"
            compose_args+=(-f docker/compose.search.yaml)
            ;;
        unified)
            export EMBEDDING_MODEL_NAME="${TEXT_EMBEDDING_MODEL:-}"
            export VS_INDEX_NAME="video_summary_embeddings"
            export NGINX_UI_CONFIG="${nginx_config_dir}/singleton_ui.conf"
            export APP_FEATURE_MUX="SUMMARY_SEARCH"
            export APP_SUMMARY_FEATURE="FEATURE_ON"
            export APP_SEARCH_FEATURE="FEATURE_ON"
            export UI_LIVE_STREAMS_FEATURE="FEATURE_OFF"
            export LIVE_STREAM_ENABLED="false"
            export DATAPREP_ENABLE_OBJECT_DETECTION="false"
            deployment_label="Unified single UI for summarization and searching. For searching over text embeddings of summaries."
            ui_profile="singleton_unified_ui"
            compose_args+=(-f docker/compose.summary.yaml -f docker/compose.search.yaml)
            ;;
        dual)
            export VS_INDEX_NAME="video_frame_embeddings"
            export NGINX_UI_CONFIG="${nginx_config_dir}/dual_ui.conf"
            export UI_LIVE_STREAMS_FEATURE="FEATURE_ON"
            export LIVE_STREAM_ENABLED="true"
            export DATAPREP_ENABLE_OBJECT_DETECTION="${ENABLE_OBJECT_DETECTION}"
            deployment_label="Dual UI (Separate Summary and Search UI) deployment. For summarizing video content and searching over video frame embeddings."
            ui_profile="dual_ui"
            compose_args+=(-f docker/compose.summary.yaml -f docker/compose.search.yaml)
            ;;
    esac

    compose_args+=(-f docker/compose.ui.yaml -f docker/compose.mcp.yaml)

    if [ "$mode" != "summary" ]; then
        if [ "$VECTORDB_BACKEND" = "milvus" ]; then
            compose_args+=(-f docker/compose.search.milvus.yaml)
            vectordb_backend_label="Milvus"
        else
            compose_args+=(-f docker/compose.search.vdms.yaml)
            vectordb_backend_label="VDMS"
        fi
    fi

    mkdir -p "${VS_WATCHER_DIR}" || return 1

    echo -e "[pipeline-manager] ${GREEN}Setting up: ${deployment_label}${NC}"
    if [ -n "${VS_INDEX_NAME:-}" ]; then
        echo -e "[video-search] ${GREEN}Using vector-DB index: ${YELLOW}${VS_INDEX_NAME}${NC}"
    fi
    if [ -n "$vectordb_backend_label" ]; then
        echo -e "[multimodal-dataprep] ${GREEN}Vector-DB backend: ${YELLOW}${vectordb_backend_label}${GREEN} (video-search delegates search to vector-retriever at ${YELLOW}${VS_RETRIEVER_ENDPOINT}${GREEN}).${NC}"
    fi
    echo -e "[nginx] ${GREEN}Using UI routing config: ${YELLOW}${NGINX_UI_CONFIG}${NC}"
    export UI_METRICS_FEATURE=FEATURE_OFF
    if [ "$ENABLE_METRICS_MANAGER" = true ]; then
        if [ "$mode" != "summary" ]; then
            export UI_METRICS_FEATURE=FEATURE_ON
            compose_args+=(-f docker/compose.metrics-manager.yaml)
            echo -e "[metrics-manager] ${GREEN}Metrics Manager enabled ${NC}"
        else
            echo -e "[metrics-manager] ${YELLOW}Metrics Manager requires a search-enabled mode; ignoring ENABLE_METRICS_MANAGER for summary-only mode${NC}"
        fi
    else
        echo -e "[metrics-manager] ${YELLOW}Metrics Manager disabled (ENABLE_METRICS_MANAGER=false)${NC}"
    fi

    if [ "$mode" != "search" ] && [ -n "$EVAM_DETECTION_MODEL" ]; then
        if set_evam_detection_model_path; then
            echo "[video-ingestion] Using cached detection model: ${EVAM_DETECTION_MODEL_PATH}"
        elif [ "$is_config" = false ]; then
            mkdir -p "${OD_MODEL_OUTPUT_DIR}"
            MD_NEED_OD=true
        else
            echo "[video-ingestion] EVAM_DETECTION_MODEL_PATH will be resolved on deploy."
        fi
    fi

    local configured_ovms_llm_model="${OVMS_LLM_MODEL_NAME:-}"
    local backend_profile="ovms"

    if [ "$mode" != "search" ]; then
        if [ "$ENABLE_VLLM_GPU" = true ]; then
            echo -e "[vllm-xpu-service] ${BLUE}Using vLLM on XPU/GPU for both chunk captioning and final summary${NC}"
            echo -e "[vllm-xpu-service] ${YELLOW}Disabling OVMS because ENABLE_VLLM_GPU=true${NC}"
            backend_profile="vllm-xpu"
            if [ -n "$configured_ovms_llm_model" ] && [ "$configured_ovms_llm_model" != "${VLM_MODEL_NAME:-}" ]; then
                echo -e "[pipeline-manager] ${YELLOW}Ignoring separate OVMS LLM model in vLLM-only mode; summarization will use VLM_MODEL_NAME=${VLM_MODEL_NAME:-}${NC}"
            fi
            export LLM_MODEL_NAME="${VLM_MODEL_NAME:-}"
            [ "$PM_VLM_CONCURRENT_DEFAULTED" = true ] && export PM_VLM_CONCURRENT=1
            [ "$PM_LLM_CONCURRENT_DEFAULTED" = true ] && export PM_LLM_CONCURRENT=1
            [ "$PM_CAPTIONING_MAX_COMPLETION_TOKENS_DEFAULTED" = true ] && export PM_CAPTIONING_MAX_COMPLETION_TOKENS=256
            compose_args+=(-f docker/compose.vllm.xpu.yaml)
        elif [ "$ENABLE_VLLM" = true ]; then
            echo -e "[vllm-cpu-service] ${BLUE}Using vLLM for both chunk captioning and final summary${NC}"
            backend_profile="vllm"
            if [ -n "$configured_ovms_llm_model" ] && [ "$configured_ovms_llm_model" != "${VLM_MODEL_NAME:-}" ]; then
                echo -e "[pipeline-manager] ${YELLOW}Ignoring separate OVMS LLM model in vLLM-only mode; summarization will use VLM_MODEL_NAME=${VLM_MODEL_NAME:-}${NC}"
            fi
            export LLM_MODEL_NAME="${VLM_MODEL_NAME:-}"
            [ "$PM_VLM_CONCURRENT_DEFAULTED" = true ] && export PM_VLM_CONCURRENT=1
            [ "$PM_LLM_CONCURRENT_DEFAULTED" = true ] && export PM_LLM_CONCURRENT=1
            [ "$PM_CAPTIONING_MAX_COMPLETION_TOKENS_DEFAULTED" = true ] && export PM_CAPTIONING_MAX_COMPLETION_TOKENS=256
            compose_args+=(-f docker/compose.vllm.yaml)
        else
            echo -e "[ovms-service] ${BLUE}Using OVMS for both chunk captioning and final summary${NC}"
            compose_args+=(-f docker/compose.ovms.yaml)
            export LLM_MODEL_NAME="${configured_ovms_llm_model:-${VLM_MODEL_NAME:-}}"

            if [ -z "$configured_ovms_llm_model" ]; then
                if [ "$LLM_TARGET_DEVICE_DEFAULTED" = true ]; then
                    export LLM_TARGET_DEVICE="$VLM_TARGET_DEVICE"
                fi
                if [ -z "$LLM_COMPRESSION_WEIGHT_FORMAT" ] && [ -n "$VLM_COMPRESSION_WEIGHT_FORMAT" ]; then
                    export LLM_COMPRESSION_WEIGHT_FORMAT="$VLM_COMPRESSION_WEIGHT_FORMAT"
                fi
            fi

            export VLM_COMPRESSION_WEIGHT_FORMAT="${VLM_COMPRESSION_WEIGHT_FORMAT:-$(get_ovms_weight_format "$VLM_TARGET_DEVICE")}"
            export LLM_COMPRESSION_WEIGHT_FORMAT="${LLM_COMPRESSION_WEIGHT_FORMAT:-$(get_ovms_weight_format "$LLM_TARGET_DEVICE")}"

            use_openvino_model_weight_format "VLM" "${VLM_MODEL_NAME:-}" "VLM_COMPRESSION_WEIGHT_FORMAT" || return 1
            use_openvino_model_weight_format "LLM" "${LLM_MODEL_NAME:-}" "LLM_COMPRESSION_WEIGHT_FORMAT" || return 1

            enforce_npu_int4_weight_format "VLM" "$VLM_TARGET_DEVICE" "VLM_COMPRESSION_WEIGHT_FORMAT"
            enforce_npu_int4_weight_format "LLM" "$LLM_TARGET_DEVICE" "LLM_COMPRESSION_WEIGHT_FORMAT"

            echo -e "[ovms-service] ${BLUE}Target device - VLM: ${YELLOW}${VLM_TARGET_DEVICE}${BLUE} (${VLM_COMPRESSION_WEIGHT_FORMAT}), LLM: ${YELLOW}${LLM_TARGET_DEVICE}${BLUE} (${LLM_COMPRESSION_WEIGHT_FORMAT})${NC}"

            if [[ "${LLM_TARGET_DEVICE^^}" == "NPU" ]]; then
                apply_ovms_npu_llm_limits
            fi

            apply_ovms_concurrency_defaults

            if [[ "$VLM_TARGET_DEVICE" == *"GPU"* ]] || [[ "$LLM_TARGET_DEVICE" == *"GPU"* ]]; then
                echo -e "[ovms-service] ${BLUE}Using GPU-capable OVMS image${NC}"
                compose_args+=(-f docker/compose.gpu_ovms.yaml)
            elif [[ "${VLM_TARGET_DEVICE^^}" == *"NPU"* ]] || [[ "${LLM_TARGET_DEVICE^^}" == *"NPU"* ]]; then
                echo -e "[ovms-service] ${BLUE}Using NPU-capable OVMS image${NC}"
                compose_args+=(-f docker/compose.npu_ovms.yaml)
            fi

            local ovms_split_model=false
            if [ -n "$LLM_MODEL_NAME" ] && {
                [ "$LLM_MODEL_NAME" != "${VLM_MODEL_NAME:-}" ] || \
                [ "$LLM_TARGET_DEVICE" != "$VLM_TARGET_DEVICE" ] || \
                [ "$LLM_COMPRESSION_WEIGHT_FORMAT" != "$VLM_COMPRESSION_WEIGHT_FORMAT" ];
            }; then
                ovms_split_model=true
                echo -e "[ovms-service] ${BLUE}Using split-model OVMS mode: VLM=${VLM_MODEL_NAME:-} (${VLM_TARGET_DEVICE}, ${VLM_COMPRESSION_WEIGHT_FORMAT}), LLM=${LLM_MODEL_NAME} (${LLM_TARGET_DEVICE}, ${LLM_COMPRESSION_WEIGHT_FORMAT})${NC}"
            else
                echo -e "[ovms-service] ${BLUE}Using shared single-model OVMS mode with VLM=${VLM_MODEL_NAME:-}${NC}"
            fi

            VLM_STORAGE_MODEL_NAME=$(get_ovms_storage_model_name "${VLM_MODEL_NAME:-}" "$VLM_TARGET_DEVICE" "$VLM_COMPRESSION_WEIGHT_FORMAT")
            export VLM_STORAGE_MODEL_NAME
            if [ "$ovms_split_model" = true ]; then
                LLM_STORAGE_MODEL_NAME=$(get_ovms_storage_model_name "$LLM_MODEL_NAME" "$LLM_TARGET_DEVICE" "$LLM_COMPRESSION_WEIGHT_FORMAT")
                export LLM_STORAGE_MODEL_NAME
            else
                export LLM_STORAGE_MODEL_NAME="$VLM_STORAGE_MODEL_NAME"
            fi

            echo -e "[ovms-service] ${GREEN}Storage models - VLM: ${YELLOW}${VLM_STORAGE_MODEL_NAME}${GREEN}, LLM: ${YELLOW}${LLM_STORAGE_MODEL_NAME}${NC}"

            if [ "$is_config" = false ]; then
                if [ "$ovms_split_model" = true ]; then
                    reset_ovms_config "$VLM_STORAGE_MODEL_NAME" "$LLM_STORAGE_MODEL_NAME"
                else
                    reset_ovms_config "$VLM_STORAGE_MODEL_NAME"
                fi
                md_finalize_or_queue_ovms "$VLM_MODEL_NAME" "$VLM_TARGET_DEVICE" \
                    "$VLM_COMPRESSION_WEIGHT_FORMAT" "$VLM_STORAGE_MODEL_NAME" MD_NEED_VLM || return 1
                if [ "$ovms_split_model" = true ]; then
                    md_finalize_or_queue_ovms "$LLM_MODEL_NAME" "$LLM_TARGET_DEVICE" \
                        "$LLM_COMPRESSION_WEIGHT_FORMAT" "$LLM_STORAGE_MODEL_NAME" MD_NEED_LLM || return 1
                fi
            fi
        fi
    fi

    local project
    project=$(compose_project_name)
    if [ "$is_config" = false ]; then
        if [ ! -f "${NGINX_UI_CONFIG}" ]; then
            echo -e "${RED}ERROR: Missing nginx UI config file: ${NGINX_UI_CONFIG}${NC}" >&2
            return 1
        fi
        if docker volume inspect "${project}_pg_data" >/dev/null 2>&1; then
            echo -e "${YELLOW}Note: Existing Postgres volume '${project}_pg_data' found; ensure POSTGRES_USER/POSTGRES_PASSWORD match.${NC}"
        fi
        md_run_downloads || return 1
    fi

    local final_args=(up -d)
    [ "$vss_pull_always" = true ] && final_args+=(--pull always)
    [ "$is_config" = true ] && final_args=(config)

    local docker_command=(
        docker compose --env-file /dev/null -p "$project"
        "${compose_args[@]}"
        --profile "$backend_profile" --profile "$ui_profile" --profile mcp
        "${final_args[@]}"
    )

    echo -e "${GREEN}Running Docker command: ${docker_command[*]} ${NC}"
    if ! "${docker_command[@]}"; then
        echo -e "\n${RED}Failed: Some error occurred while setting up one or more containers.${NC}" >&2
        return 1
    fi

    if [ "$is_config" = false ]; then
        echo -e "\n${GREEN}Setup completed successfully!${NC}"
        case "$mode" in
            dual)
                echo -e "Two UI instances are now available:"
                echo -e "  • ${BLUE}VSS Summary UI:${NC} ${YELLOW}http://${HOST_IP}:${APP_HOST_PORT}/summary/${NC}"
                echo -e "  • ${BLUE}VSS Search UI: ${NC} ${YELLOW}http://${HOST_IP}:${APP_HOST_PORT}/search/${NC}"
                echo -e "${GRAY}Note: Root URL http://${HOST_IP}:${APP_HOST_PORT}/ redirects to Summary UI.${NC}"
                ;;
            unified)
                echo -e "VSS UI (Unified) is now available at: ${YELLOW}http://${HOST_IP}:${APP_HOST_PORT}/${NC}"
                ;;
            summary)
                echo -e "VSS UI is now available at: ${YELLOW}http://${HOST_IP}:${APP_HOST_PORT}/${NC}"
                ;;
            search)
                echo -e "VSS UI is now available at: ${YELLOW}http://${HOST_IP}:${APP_HOST_PORT}/${NC}"
                ;;
        esac
        echo -e "VSS MCP server (Streamable HTTP): ${YELLOW}http://${HOST_IP}:${APP_HOST_PORT}/mcp${NC}"
    fi
}

# ==============================================================================
# Entrypoint Dispatch
# ==============================================================================

main() {
    local action="${1:-}"
    shift || true

    case "$action" in
        deploy|config)
            local mode="${1:-}"
            case "$mode" in
                summary|search|dual|unified) ;;
                *)
                    echo "ERROR: Invalid mode '${mode}'. Expected: summary, search, dual, or unified." >&2
                    return 1
                    ;;
            esac
            if [ "${ENV_FILE:-.env}" = .env ]; then
                init_env || return 1
            fi
            load_env || return 1
            if [ "$action" = deploy ]; then
                docker_preflight || return 1
            fi
            run_stack "$action" "$mode"
            return $?
            ;;
        stop|clean-data|status|logs)
            docker_preflight || return 1
            # A missing default .env is fine, but never silently target another project.
            if [ "${ENV_FILE:-.env}" != .env ] || [ -e .env ]; then
                load_env || return 1
            fi
            case "$action" in
                status) show_status; return $? ;;
                logs) show_logs "${1:-}"; return $? ;;
            esac
            stop_containers || return 1
            if [ "$action" = clean-data ]; then
                remove_volumes || return 1
                echo -e "${GREEN}Clean operation completed successfully!${NC}"
            fi
            return 0
            ;;
        health-check)
            if [ "${ENV_FILE:-.env}" = .env ]; then
                init_env || return 1
            fi
            load_env || return 1
            wait_for_health
            return $?
            ;;
        *)
            echo "ERROR: Unknown VSS operation: ${action}" >&2
            return 1
            ;;
    esac
}

main "$@"
