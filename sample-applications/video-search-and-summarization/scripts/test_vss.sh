#!/bin/bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Offline verification suite for the VSS Makefile and scripts/deploy.sh.
# Tests target surface, 4-tier env precedence, edge cases, secret hygiene,
# and 4-mode Compose config rendering without starting containers or pushing images.

set -euo pipefail

APP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$APP_ROOT"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

PASS=0
FAIL=0

pass() {
    PASS=$((PASS + 1))
    printf '  [PASS] %s\n' "$1"
}

fail() {
    FAIL=$((FAIL + 1))
    printf '  [FAIL] %s\n' "$1" >&2
}

assert_contains() {
    local haystack="$1" needle="$2" label="$3"
    if grep -Fq -- "$needle" <<< "$haystack"; then
        pass "$label"
    else
        fail "$label (expected to find: $needle)"
    fi
}

assert_not_contains() {
    local haystack="$1" needle="$2" label="$3"
    if ! grep -Fq -- "$needle" <<< "$haystack"; then
        pass "$label"
    else
        fail "$label (did not expect to find: $needle)"
    fi
}

# Clean minimal environment for hermetic subprocess tests
clean_env() {
    env -i PATH="$PATH" HOME="$HOME" HOST_IP=127.0.0.1 \
        MINIO_ROOT_USER=testuser MINIO_ROOT_PASSWORD=testpass \
        POSTGRES_USER=testuser POSTGRES_PASSWORD=testpass \
        RABBITMQ_USER=testuser RABBITMQ_PASSWORD=testpass \
        "$@"
}

echo "=== 1. Makefile Target Surface & Parse-Time Hygiene ==="
if make -n help list init-env stop clean-data health-check status logs \
    test-functional test-setup build build-deps \
    deploy-summary deploy-search deploy-dual deploy-unified \
    config-summary config-search config-dual config-unified >/dev/null 2>&1; then
    pass "All kept Makefile targets dry-run cleanly"
else
    fail "One or more kept Makefile targets failed make -n"
fi

make_db=$(make -p -n help 2>/dev/null || true)
removed_ok=true
for t in deploy config deploy-config down deploy-stop deploy-clean \
         setenv build-mcp get-service-name get-component-names \
         get-image-tags get-context-dirs get-python-version \
         get-node-version get-go-version get-scan-matrix-json; do
    if grep -qE "^${t}:" <<< "$make_db"; then
        fail "Removed target '$t' still defined in Makefile"
        removed_ok=false
    fi
done
[ "$removed_ok" = true ] && pass "All 16 removed targets are absent from Makefile"

if grep -qE '^_env_' <<< "$make_db"; then
    fail "Parse-time _env_ grep variables still present in Makefile"
else
    pass "No parse-time .env grep variables in Makefile"
fi

echo "=== 2. 4-Tier Precedence (Make CLI > Exported Env > Non-Empty .env > Defaults) ==="
cat > "$TMP_DIR/prec.env" <<'EOF'
REGISTRY_URL=file-reg.io/
PROJECT_NAME=file-proj
TAG=from-file
APP_HOST_PORT=15555
VLM_MODEL_NAME=Qwen/Qwen3-VL-4B-Instruct
ASR_MODEL=whisper-base
OD_MODEL_NAME=OpenVINO/yolox_s-int8-ov
MM_DATAPREP_HOST_PORT=7777
VDMS_VDB_HOST_PORT=55556
VS_INDEX_NAME=video_frame_embeddings
POSTGRES_PASSWORD=
EOF

# Tier 3 (.env) wins over defaults
out=$(clean_env make config-summary ENV_FILE="$TMP_DIR/prec.env" 2>&1)
assert_contains "$out" "image: file-reg.io/file-proj/pipeline-manager:from-file" "Tier 3: .env TAG/REGISTRY_URL/PROJECT_NAME applied"
assert_contains "$out" 'published: "15555"' "Tier 3: .env APP_HOST_PORT applied"

# Tier 2 (exported shell env) beats Tier 3 (.env)
out=$(clean_env TAG=from-env APP_HOST_PORT=23456 make config-summary ENV_FILE="$TMP_DIR/prec.env" 2>&1)
assert_contains "$out" "image: file-reg.io/file-proj/pipeline-manager:from-env" "Tier 2 > Tier 3: exported TAG beats .env"
assert_contains "$out" 'published: "23456"' "Tier 2 > Tier 3: exported APP_HOST_PORT beats .env"

# Tier 1 (Make CLI) beats Tier 2 (exported env) and Tier 3 (.env)
out=$(clean_env TAG=from-env APP_HOST_PORT=23456 make config-summary ENV_FILE="$TMP_DIR/prec.env" TAG=from-make APP_HOST_PORT=34567 2>&1)
assert_contains "$out" "image: file-reg.io/file-proj/pipeline-manager:from-make" "Tier 1 > Tier 2 > Tier 3: Make CLI TAG beats exported env and .env"
assert_contains "$out" 'published: "34567"' "Tier 1 > Tier 2 > Tier 3: Make CLI APP_HOST_PORT beats exported env and .env"

# Decision #7: previously hardcoded ports honor .env and exported env
out=$(clean_env make config-search ENV_FILE="$TMP_DIR/prec.env" VECTORDB_BACKEND=vdms 2>&1)
assert_contains "$out" 'published: "7777"' "Decision #7: MM_DATAPREP_HOST_PORT from .env is respected"
assert_contains "$out" 'published: "55556"' "Decision #7: VDMS_VDB_HOST_PORT from .env is respected"

echo "=== 3. Exported-But-Empty & REGISTRY Normalization ==="
out=$(clean_env REGISTRY_URL="" PROJECT_NAME="" make list ENV_FILE="$TMP_DIR/prec.env" 2>&1)
assert_contains "$out" "• pipeline-manager:from-file" "Exported empty REGISTRY_URL/PROJECT_NAME beats .env in make list"

out=$(clean_env REGISTRY_URL="" PROJECT_NAME="" make config-summary ENV_FILE="$TMP_DIR/prec.env" 2>&1)
assert_contains "$out" "image: pipeline-manager:from-file" "Exported empty REGISTRY_URL/PROJECT_NAME beats .env in make config-summary"

out=$(clean_env REGISTRY="custom.io/team" make list ENV_FILE="$TMP_DIR/prec.env" 2>&1)
assert_contains "$out" "• custom.io/team/pipeline-manager:from-file" "Explicit REGISTRY beats .env REGISTRY_URL/PROJECT_NAME in make list"

out=$(clean_env REGISTRY="custom.io/team" make config-summary ENV_FILE="$TMP_DIR/prec.env" 2>&1)
assert_contains "$out" "image: custom.io/team/pipeline-manager:from-file" "Explicit REGISTRY beats .env REGISTRY_URL/PROJECT_NAME in make config-summary"

out=$(clean_env REGISTRY="" make list ENV_FILE="$TMP_DIR/prec.env" 2>&1)
assert_contains "$out" "• pipeline-manager:from-file" "Explicit empty REGISTRY produces bare local tags"

echo "=== 4. Secret Hygiene & Special Characters ==="
# shellcheck disable=SC2016
secret_val='p$ss#1=+/test'
out=$(env -i PATH="$PATH" HOME="$HOME" HOST_IP=127.0.0.1 \
    MINIO_ROOT_USER=u MINIO_ROOT_PASSWORD=p \
    POSTGRES_USER=u POSTGRES_PASSWORD="$secret_val" \
    RABBITMQ_USER=u RABBITMQ_PASSWORD=p \
    make config-summary ENV_FILE="$TMP_DIR/prec.env" 2>&1)
# Docker Compose config escapes literal '$' as '$$' in rendered YAML.
# shellcheck disable=SC2016
assert_contains "$out" 'POSTGRES_PASSWORD: p$$ss#1=+/test' "Blank .env secret does not clobber exported secret and preserves literal \$ # = + /"

echo "=== 5. Parser Rules (Quotes, Comments, Export, CRLF, Errors) ==="
printf 'export TAG="quoted-tag" # inline comment\r\nAPP_HOST_PORT='\''19999'\''\r\nREGISTRY_URL=  unquoted.io/  # trailing comment\r\nVLM_MODEL_NAME=Qwen/Qwen3-VL-4B-Instruct\r\nASR_MODEL=whisper-base\r\nOD_MODEL_NAME=OpenVINO/yolox_s-int8-ov\r\n' > "$TMP_DIR/syntax.env"
out=$(clean_env make config-summary ENV_FILE="$TMP_DIR/syntax.env" 2>&1)
assert_contains "$out" "image: unquoted.io/pipeline-manager:quoted-tag" "Parser handles export, quotes, inline comments, and CRLF"
assert_contains "$out" 'published: "19999"' "Parser strips single quotes properly"

printf 'BAD_QUOTE="unclosed\n' > "$TMP_DIR/bad_quote.env"
if clean_env make config-summary ENV_FILE="$TMP_DIR/bad_quote.env" >/dev/null 2>&1; then
    fail "Unclosed quote in ENV_FILE should fail"
else
    pass "Unclosed quote in ENV_FILE fails fast"
fi

printf 'NOT A VALID LINE\n' > "$TMP_DIR/bad_line.env"
if clean_env make config-summary ENV_FILE="$TMP_DIR/bad_line.env" >/dev/null 2>&1; then
    fail "Malformed line in ENV_FILE should fail"
else
    pass "Malformed line in ENV_FILE fails fast"
fi

echo "=== 6. Missing Custom ENV_FILE & init-env Permissions ==="
if clean_env make config-summary ENV_FILE="$TMP_DIR/does-not-exist.env" >/dev/null 2>&1; then
    fail "Missing custom ENV_FILE should fail"
elif [ -e "$TMP_DIR/does-not-exist.env" ]; then
    fail "Missing custom ENV_FILE must not be auto-created"
else
    pass "Missing custom ENV_FILE fails fast without creating a file"
fi

clean_env make init-env ENV_FILE="$TMP_DIR/new.env" >/dev/null 2>&1
perm=$(stat -c '%a' "$TMP_DIR/new.env")
if [ "$perm" = "600" ]; then
    pass "make init-env creates ENV_FILE with 0600 permissions"
else
    fail "make init-env permissions were $perm (expected 600)"
fi

if grep -qE '^POSTGRES_PASSWORD=[0-9a-f]{32}$' "$TMP_DIR/new.env" && \
   grep -qE '^MINIO_ROOT_PASSWORD=[0-9a-f]{32}$' "$TMP_DIR/new.env" && \
   grep -qE '^RABBITMQ_PASSWORD=[0-9a-f]{32}$' "$TMP_DIR/new.env" && \
   grep -qE '^POSTGRES_USER=postgres$' "$TMP_DIR/new.env" && \
   grep -qE '^MINIO_ROOT_USER=minioadmin$' "$TMP_DIR/new.env" && \
   grep -qE '^RABBITMQ_USER=rabbitmq$' "$TMP_DIR/new.env"; then
    pass "make init-env generates 32-char hex service credentials in ENV_FILE"
else
    fail "make init-env did not populate expected generated credentials"
fi

# Exported shell secret still overrides generated .env credential
out=$(env -i PATH="$PATH" HOME="$HOME" HOST_IP=127.0.0.1 \
    POSTGRES_PASSWORD="exported-override-pw" \
    make config-summary ENV_FILE="$TMP_DIR/new.env" 2>&1)
assert_contains "$out" "POSTGRES_PASSWORD: exported-override-pw" "Exported shell credential overrides auto-generated .env credential"

echo "# sentinel" >> "$TMP_DIR/new.env"
clean_env make init-env ENV_FILE="$TMP_DIR/new.env" >/dev/null 2>&1
if grep -Fq "# sentinel" "$TMP_DIR/new.env"; then
    pass "make init-env never overwrites an existing file"
else
    fail "make init-env overwrote an existing file"
fi

echo "=== 7. Mode and Vector Database Selection ==="
assert_restart_policies() {
    local missing
    missing=$(awk '
        /^services:$/ {active=1; next}
        /^[^ ]/ {active=0}
        active && /^  [^ ]+:$/ {service=$1; pending[service]=1}
        active && /^    restart: unless-stopped$/ {delete pending[service]}
        END {for (name in pending) print name}
    ' <<< "$1")
    if [ -z "$missing" ]; then
        pass "$2 services use restart: unless-stopped"
    else
        fail "$2 services missing restart: unless-stopped: $missing"
    fi
}

for mode in summary search dual unified; do
    out=$(clean_env make "config-$mode" ENV_FILE="$TMP_DIR/new.env" 2>&1)
    assert_contains "$out" "name: vss_pg_data" "$mode uses the default VSS project for persistent data"
    assert_not_contains "$out" "    container_name:" "$mode uses Compose-generated container names"
    assert_restart_policies "$out" "$mode"
    services=$(awk '/^services:$/ {active=1; next} /^[^ ]/ {active=0} active && /^  [^ ]+:$/ {print $1}' <<< "$out")
    assert_contains "$services" "pipeline-manager:" "$mode includes Pipeline Manager"
    if [ "$mode" = search ]; then
        assert_not_contains "$services" "ovms-service:" "Search excludes OVMS"
    else
        assert_contains "$services" "ovms-service:" "$mode includes OVMS"
    fi
    if [ "$mode" = summary ]; then
        assert_not_contains "$services" "video-search:" "Summary excludes video search"
    else
        assert_contains "$services" "video-search:" "$mode includes video search"
        assert_contains "$services" "milvus-standalone:" "$mode defaults to Milvus"
        assert_contains "$services" "milvus-etcd:" "$mode default Milvus includes etcd"
        assert_not_contains "$services" "vdms-vector-db:" "$mode excludes VDMS by default"
    fi
    if [ "$mode" = dual ]; then
        assert_contains "$services" "vss-search-ui:" "Dual includes search UI"
        assert_contains "$services" "vss-summary-ui:" "Dual includes summary UI"
        assert_not_contains "$services" "vss-singleton-ui:" "Dual excludes singleton UI"
    else
        assert_contains "$services" "vss-singleton-ui:" "$mode uses singleton UI"
    fi
done
out=$(clean_env make config-search ENV_FILE="$TMP_DIR/new.env" VECTORDB_BACKEND=milvus ENABLE_METRICS_MANAGER=true 2>&1)
assert_contains "$out" "  metrics-manager:" "Metrics Manager enabled"
assert_contains "$out" 'APP_METRICS_FEATURE: FEATURE_ON' "Search UI exposes enabled metrics"
assert_not_contains "$out" "    container_name:" "Metrics Manager and Milvus use Compose-generated names"
assert_restart_policies "$out" "Milvus with Metrics Manager"
assert_contains "$out" "  milvus-standalone:" "Milvus selected"
assert_contains "$out" "  milvus-etcd:" "Milvus includes etcd"
assert_not_contains "$out" "  vdms-vector-db:" "Milvus excludes VDMS"
assert_contains "$out" "name: vss_dataprep-detection-models" "Detection cache follows the default VSS project"
out=$(clean_env make config-search ENV_FILE="$TMP_DIR/new.env" VECTORDB_BACKEND=vdms 2>&1)
assert_contains "$out" "  vdms-vector-db:" "Explicit VDMS selects VDMS"
assert_contains "$out" "vector-retriever-vdms:" "Explicit VDMS uses the VDMS retriever image"
assert_not_contains "$out" "  milvus-standalone:" "Explicit VDMS excludes Milvus"
out=$(clean_env make config-search ENV_FILE="$TMP_DIR/new.env" COMPOSE_PROJECT_NAME=docker 2>&1)
assert_contains "$out" "name: docker_pg_data" "Explicit legacy project reuses existing PostgreSQL data"
assert_contains "$out" "name: docker_dataprep-detection-models" "Legacy project retains its detection cache"
out=$(clean_env make config-dual ENV_FILE="$TMP_DIR/new.env" COMPOSE_PROJECT_NAME=qa_vss \
    OV_MODELS_ROOT="cache/qa models" DETECTION_MODELS_VOLUME_NAME=qa-models 2>&1)
for target in /workspace /home/pipeline-server/models; do
    assert_contains "$out" "source: $APP_ROOT/cache/qa models"$'\n'"        target: $target" \
        "$target uses application-relative model root"
done
assert_contains "$out" "name: qa-models" "Custom physical detection cache name"
assert_contains "$out" "source: dataprep-detection-models" "Detection cache uses declared Compose key"
out=$(clean_env make config-search ENV_FILE="$TMP_DIR/new.env" COMPOSE_PROJECT_NAME=qa_vss 2>&1)
assert_contains "$out" "name: qa_vss_dataprep-detection-models" "Default detection cache follows Compose project"

echo "=== 8. Backend Defaults with Generated Configuration ==="
summary_config() {
    clean_env make config-summary ENV_FILE="$TMP_DIR/new.env" \
        VLM_MODEL_NAME=Qwen/Qwen3-VL-4B-Instruct "$@" 2>&1
}
out=$(summary_config)
assert_contains "$out" 'VLM_MODEL_NAME: Qwen_Qwen3-VL-4B-Instruct_CPU_int8' "OVMS CPU uses INT8"
assert_contains "$out" 'MULTI_FRAME_COUNT: "12"' "CPU uses 12 frames"
assert_contains "$out" 'VLM_CONCURRENT: "2"' "OVMS CPU caption concurrency"
assert_contains "$out" 'LLM_CONCURRENT: "1"' "OVMS CPU summary concurrency"
od_dir="$TMP_DIR/od/object-detection/huggingface/OpenVINO_yolox_s-int8-ov"
mkdir -p "$od_dir"
touch "$od_dir/incomplete.xml" "$od_dir/model.xml" "$od_dir/model.bin"
out=$(summary_config OV_MODELS_ROOT="$TMP_DIR/od" OD_MODEL_NAME=OpenVINO/yolox_s-int8-ov)
assert_contains "$out" 'EVAM_DETECTION_MODEL_PATH: /home/pipeline-server/models/object-detection/huggingface/OpenVINO_yolox_s-int8-ov/model.xml' "Ingestion uses the cached XML with matching weights"
if summary_config OD_MODEL_NAME=unsupported >/dev/null; then
    fail "Unsupported detection model accepted"
else
    pass "Unsupported detection model rejected"
fi
out=$(summary_config VLM_TARGET_DEVICE=GPU)
assert_contains "$out" 'VLM_CONCURRENT: "8"' "OVMS GPU caption concurrency"
for role in VLM LLM; do
    assert_contains "$out" "${role}_MODEL_NAME: Qwen_Qwen3-VL-4B-Instruct_GPU_int4" "$role shares GPU INT4 model"
done
assert_contains "$out" 'MULTI_FRAME_COUNT: "6"' "OVMS GPU reduces frame count"
out=$(summary_config LLM_TARGET_DEVICE=NPU OVMS_LLM_MODEL_NAME=OpenVINO/Phi-3.5-mini-instruct-int4-cw-ov)
assert_contains "$out" 'MAX_CONTEXT_LENGTH: "15872"' "NPU derives context budget"
assert_contains "$out" 'SUMMARIZATION_MAX_COMPLETION_TOKENS: "1024"' "NPU reserves response budget"
for backend in cpu xpu; do
    toggle=ENABLE_VLLM
    if [ "$backend" = xpu ]; then toggle=ENABLE_VLLM_GPU; fi
    out=$(summary_config "$toggle=true")
    assert_restart_policies "$out" "vLLM $backend"
    assert_contains "$out" "  vllm-$backend-service:" "vLLM $backend service selected"
    assert_not_contains "$out" "  ovms-service:" "vLLM $backend excludes OVMS"
    assert_contains "$out" 'VLM_CONCURRENT: "1"' "vLLM $backend VLM concurrency"
    assert_contains "$out" 'LLM_CONCURRENT: "1"' "vLLM $backend LLM concurrency"
    assert_contains "$out" 'CAPTIONING_MAX_COMPLETION_TOKENS: "256"' "vLLM $backend caption budget"
done
out=$(summary_config ENABLE_VLLM=true PM_VLM_CONCURRENT=3)
assert_contains "$out" 'VLM_CONCURRENT: "3"' "Explicit tuning beats backend defaults"

echo "=== 9. Isolated Lifecycle and Deployment Validation ==="
mkdir "$TMP_DIR/bin"
cat > "$TMP_DIR/bin/docker" <<'EOF'
#!/bin/bash
echo "${0##*/} $*" >> "$CALL_LOG"
case "$*" in
    'ps -aq --no-trunc --filter label=org.openedgeplatform.vss.model-download-project=qa_vss')
        echo qa-downloader-id ;;
    'volume ls -q --filter label=com.docker.compose.project=qa_vss')
        printf '%s\n' qa_vss_pg_data qa_vss_ov-models ;;
    'run -d '*) echo new-downloader-id ;;
    *' -f '*'/health') exit 1 ;;
esac
EOF
cp "$TMP_DIR/bin/docker" "$TMP_DIR/bin/curl"
mkdir -p "$TMP_DIR/venv/bin"
cat > "$TMP_DIR/venv/bin/python" <<'EOF'
#!/bin/bash
echo "python $* project=$COMPOSE_PROJECT_NAME port=$APP_HOST_PORT" >> "$CALL_LOG"
EOF
chmod +x "$TMP_DIR/bin/"{docker,curl} "$TMP_DIR/venv/bin/python"
printf 'COMPOSE_PROJECT_NAME=qa_vss\nAPP_HOST_PORT=18080\n' > "$TMP_DIR/project.env"
mock_make() {
    clean_env PATH="$TMP_DIR/bin:$PATH" CALL_LOG="$TMP_DIR/calls" \
        DOCKER_HOST="unix://$TMP_DIR/no-daemon.sock" make ENV_FILE="$TMP_DIR/project.env" "$@"
}
mock_make status logs health-check clean-data SERVICE=pipeline-manager >/dev/null
calls=$(cat "$TMP_DIR/calls")
assert_contains "$calls" "-p qa_vss ps" "Status uses configured project"
assert_contains "$calls" "-p qa_vss logs -f pipeline-manager" "Logs use configured project"
assert_contains "$calls" "http://127.0.0.1:18080/manager/health" "Health uses configured port"
assert_contains "$calls" "-p qa_vss -f docker/compose.base.yaml" "Shutdown uses configured project"
assert_contains "$calls" "docker rm -f qa-downloader-id" "Shutdown selects the project's downloader by label"
assert_not_contains "$calls" "docker rm -f vss-" "Shutdown leaves globally named containers alone"
assert_contains "$calls" "volume rm qa_vss_pg_data" "Cleanup removes project data"
assert_not_contains "$calls" "volume rm qa_vss_minio_data" "Cleanup skips volumes without project ownership"
assert_not_contains "$calls" "volume rm vss_" "Cleanup leaves default project untouched"
assert_not_contains "$calls" "volume rm docker_" "Cleanup leaves legacy project untouched"
assert_not_contains "$calls" "volume rm qa_vss_ov-models" "Cleanup preserves model cache"
for file in missing bad_line; do
    if mock_make clean-data ENV_FILE="$TMP_DIR/$file.env" >/dev/null 2>&1; then
        fail "Cleanup accepted $file configuration"
    else
        pass "Cleanup rejects $file configuration"
    fi
done
: > "$TMP_DIR/calls"
if out=$(mock_make deploy-summary 2>&1); then
    fail "Deployment accepted missing models"
else
    assert_contains "$out" "VLM_MODEL_NAME is not set" "Missing model fails validation"
    assert_not_contains "$(cat "$TMP_DIR/calls")" "docker run " "No model download before validation"
fi

: > "$TMP_DIR/calls"
if mock_make deploy-summary ENABLE_VLLM=true VLM_MODEL_NAME=Qwen/Qwen3-VL-4B-Instruct \
    ASR_MODEL=whisper-base OD_MODEL_NAME=OpenVINO/yolox_s-int8-ov OV_MODELS_ROOT="$TMP_DIR/models" \
    VS_WATCHER_DIR="$TMP_DIR/watch" >/dev/null 2>&1; then
    fail "Deployment accepted a failed model download"
fi
calls=$(cat "$TMP_DIR/calls")
assert_contains "$calls" "--name qa_vss-vss-model-download --label org.openedgeplatform.vss.model-download-project=qa_vss" \
    "Downloader name and ownership follow the selected project"
assert_contains "$calls" "docker rm -f new-downloader-id" "Download failure removes only the container started by this run"
assert_not_contains "$calls" "docker rm -f qa_vss-vss-model-download" "Downloader never removes a container by name"

echo "=== 10. Build and Functional Test Configuration ==="
printf 'NO_CACHE=true\nADD_COPYLEFT_SOURCES=true\nhttp_proxy=http://proxy.example:8080\n' > "$TMP_DIR/build.env"
: > "$TMP_DIR/calls"
mock_make build ENV_FILE="$TMP_DIR/build.env" >/dev/null
calls=$(cat "$TMP_DIR/calls")
assert_contains "$calls" "--no-cache" "Build honors NO_CACHE from file"
assert_contains "$calls" "--build-arg COPYLEFT_SOURCES=true" "Build honors copyleft flag from file"
assert_contains "$calls" "--build-arg http_proxy" "Build forwards configured proxy by name"
: > "$TMP_DIR/calls"
clean_env PATH="$TMP_DIR/bin:$PATH" CALL_LOG="$TMP_DIR/calls" ADD_COPYLEFT_SOURCES=false \
    DOCKER_HOST="unix://$TMP_DIR/no-daemon.sock" make build ENV_FILE="$TMP_DIR/build.env" NO_CACHE=false >/dev/null
calls=$(cat "$TMP_DIR/calls")
assert_not_contains "$calls" "--no-cache" "CLI overrides build cache setting"
assert_not_contains "$calls" "COPYLEFT_SOURCES=true" "Environment overrides copyleft setting"
mock_make test-functional TEST_VENV="$TMP_DIR/venv" PYTEST_ARGS=--collect-only >/dev/null
assert_contains "$(cat "$TMP_DIR/calls")" "python -m pytest --collect-only project=qa_vss port=18080" \
    "Functional tests inherit project and port from ENV_FILE"

echo "=== 11. Active Deployment Instructions ==="
if grep -rEn --include='*.md' --include='*.json' --include='*.sh' \
    --exclude-dir=benchmark --exclude-dir=release-notes --exclude=release-notes.md \
    'setup\.sh|make deploy MODE=|source scripts/deploy\.sh|--(summary(-and-search)?|search|dual|unified|setenv)([^[:alnum:]_-]|$)' \
    README.md docs/user-guide mcp/README.md .github/skills; then
    fail "Obsolete deployment instructions in active documentation"
else
    pass "Active documentation uses Make deployment targets"
fi

echo ""
echo "Results: ${PASS} passed, ${FAIL} failed."
[ "$FAIL" -eq 0 ]
