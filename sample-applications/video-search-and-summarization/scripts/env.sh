#!/bin/bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Shared environment loader and image-tag resolver for VSS Makefile targets.
# Can be sourced by scripts/deploy.sh or executed directly by Make:
#   bash scripts/env.sh init-env
#   bash scripts/env.sh env-exec <command> [args...]
#
# Precedence (highest to lowest):
#   Make CLI args > exported shell env > non-empty ENV_FILE (.env) > defaults.

_generate_secret() {
    if command -v openssl >/dev/null 2>&1; then
        openssl rand -hex 16
    elif command -v python3 >/dev/null 2>&1; then
        python3 -c 'import secrets; print(secrets.token_hex(16))'
    else
        echo "ERROR: openssl or python3 is required to generate random credentials." >&2
        return 1
    fi
}

init_env() {
    local file="${ENV_FILE:-.env}"
    if [ ! -e "$file" ]; then
        local pg_pass minio_pass rmq_pass
        pg_pass=$(_generate_secret) || return 1
        minio_pass=$(_generate_secret) || return 1
        rmq_pass=$(_generate_secret) || return 1
        (
            umask 077
            set -C
            sed \
                -e 's/^POSTGRES_USER=$/POSTGRES_USER=postgres/' \
                -e "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=${pg_pass}/" \
                -e 's/^MINIO_ROOT_USER=$/MINIO_ROOT_USER=minioadmin/' \
                -e "s/^MINIO_ROOT_PASSWORD=$/MINIO_ROOT_PASSWORD=${minio_pass}/" \
                -e 's/^RABBITMQ_USER=$/RABBITMQ_USER=rabbitmq/' \
                -e "s/^RABBITMQ_PASSWORD=$/RABBITMQ_PASSWORD=${rmq_pass}/" \
                .env.example > "$file"
        ) || return 1
        echo "Created $file (0600) with generated local service credentials." >&2
    fi
}

# Parse KEY=value assignments from ENV_FILE without eval or $ expansion.
# Precedence: already-set env vars (even if empty, e.g. REGISTRY_URL="") win
# over ENV_FILE; blank values in ENV_FILE are skipped so secret placeholders
# never clear exported credentials.
load_env() {
    local file="${ENV_FILE:-.env}" line key value number=0
    if [ ! -f "$file" ]; then
        echo "ERROR: Environment file not found: $file. Run make init-env ENV_FILE=$file first." >&2
        return 1
    fi
    while IFS= read -r line || [ -n "$line" ]; do
        number=$((number + 1))
        line="${line%$'\r'}"
        [[ "$line" =~ ^[[:space:]]*(#|$) ]] && continue
        if [[ ! "$line" =~ ^[[:space:]]*(export[[:space:]]+)?([a-zA-Z_][a-zA-Z0-9_]*)[[:space:]]*=(.*)$ ]]; then
            echo "ERROR: Invalid environment assignment at $file:$number." >&2
            return 1
        fi
        key="${BASH_REMATCH[2]}"
        value="${BASH_REMATCH[3]}"
        value="${value#"${value%%[![:space:]]*}"}"
        if [[ "$value" =~ ^\"(.*)\"[[:space:]]*(#.*)?$ ]] ||
           [[ "$value" =~ ^\'(.*)\'[[:space:]]*(#.*)?$ ]]; then
            value="${BASH_REMATCH[1]}"
        elif [[ "$value" == \"* || "$value" == \'* ]]; then
            echo "ERROR: Unclosed quoted value at $file:$number." >&2
            return 1
        else
            value="${value%%[[:space:]]#*}"
            value="${value%"${value##*[![:space:]]}"}"
        fi
        if [[ -v "$key" ]]; then
            export "$key=${!key}" || return 1
        elif [ -n "$value" ]; then
            export "$key=$value" || return 1
        fi
    done < "$file"
}

# Resolve TAG and REGISTRY consistently for build, push, list, deploy, and config.
# Explicit REGISTRY (even if empty) wins; otherwise compose from REGISTRY_URL + PROJECT_NAME.
resolve_image_env() {
    export TAG="${TAG:-${VERSION:-latest}}"
    if [[ -v REGISTRY ]]; then
        if [ -n "$REGISTRY" ]; then
            export REGISTRY="${REGISTRY%/}/"
        else
            export REGISTRY=""
        fi
    else
        local reg_url="${REGISTRY_URL:-}"
        local prj_name="${PROJECT_NAME:-}"
        [ -n "$reg_url" ] && reg_url="${reg_url%/}/"
        [ -n "$prj_name" ] && prj_name="${prj_name%/}/"
        export REGISTRY_URL="$reg_url"
        export PROJECT_NAME="$prj_name"
        export REGISTRY="${reg_url}${prj_name}"
    fi
}

_env_main() {
    cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
    local action="${1:-}"
    shift || true

    case "$action" in
        init-env)
            init_env
            return $?
            ;;
        env-exec)
            if [ "$#" -lt 1 ]; then
                echo "ERROR: env-exec requires a command to run." >&2
                return 1
            fi
            if [ "${ENV_FILE:-.env}" = .env ]; then
                init_env || return 1
            fi
            load_env || return 1
            resolve_image_env
            exec "$@"
            ;;
        *)
            echo "ERROR: Unknown env operation: ${action} (expected init-env or env-exec)." >&2
            return 1
            ;;
    esac
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    _env_main "$@"
fi
