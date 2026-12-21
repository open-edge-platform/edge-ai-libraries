# SPDX-FileCopyrightText: Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# ==============================================================================
# Video Search & Summarization - Makefile
# ==============================================================================
#
# Primary operational entrypoint for building, deploying, testing, and scanning
# the Video Search & Summarization (VSS) application.
#
# Quick Start:
#   make help              - Show all available commands
#   make init-env          - Create owner-only .env from .env.example
#   Set the required model IDs in .env before deploying (see README.md).
#   make deploy-summary    - Deploy summarization pipeline + summary UI
#   make config-search     - Render resolved Compose config for search mode
#   make status            - Show running VSS containers
#   make logs              - Follow VSS container logs (SERVICE=<name> optional)
#   make stop              - Stop and remove all VSS containers
#   make build             - Build all application Docker images
#   make test              - Run all component unit tests
#   make test-functional   - Run CI functional tests against a running stack
#
# Precedence (highest to lowest):
#   Make CLI args > exported shell env > non-empty ENV_FILE (.env) > defaults
# ==============================================================================

SHELL := bash -eu -o pipefail
.DEFAULT_GOAL := help

# ==============================================================================
# Project & Component Configuration
# ==============================================================================

SERVICE_NAME := vss
PYTHON_VERSION := ^3.11,<3.14
NODE_VERSION := 24
GO_VERSION := 1.23

COMPONENTS := pipeline-manager vss-ui video-search video-ingestion mcp
TEST_COMPONENTS := pipeline-manager vss-ui video-search video-ingestion

# Build contexts, Dockerfiles, and per-component image names
pipeline-manager_CONTEXT_DIR := ./pipeline-manager
pipeline-manager_DOCKERFILE := ./pipeline-manager/Dockerfile

vss-ui_CONTEXT_DIR := ./ui/react
vss-ui_DOCKERFILE := ./ui/react/Dockerfile

video-search_CONTEXT_DIR := ./search-ms
video-search_DOCKERFILE := ./search-ms/docker/Dockerfile

video-ingestion_CONTEXT_DIR := ./video-ingestion
video-ingestion_DOCKERFILE := ./video-ingestion/docker/Dockerfile

mcp_CONTEXT_DIR := ./mcp
mcp_DOCKERFILE := ./mcp/Dockerfile
mcp_IMAGE_NAME := vss-mcp-server

# Image name for a component (without registry/tag)
component_name = $(if $($(1)_IMAGE_NAME),$($(1)_IMAGE_NAME),$(1))

# External dependency microservices
DEP_COMPONENTS := multimodal-dataprep multimodal-embedding-serving
USERVICES_DIR := ../../microservices
VECTOR_RETRIEVER_DIR := $(USERVICES_DIR)/vector-retriever/vector-retriever
VECTOR_RETRIEVER_BACKENDS := vdms milvus
VECTOR_RETRIEVER_BUILD_ARGS := $(foreach b,$(VECTOR_RETRIEVER_BACKENDS),--backend $(b))

# Build-dep source directories included in trivy-scan-fs
DEP_SCAN_DIRS := \
	$(USERVICES_DIR)/visual-data-preparation-for-retrieval \
	$(USERVICES_DIR)/multimodal-embedding-serving \
	$(USERVICES_DIR)/vector-retriever

# Resolve flags in the recipe after env-exec loads ENV_FILE. Docker inherits
# proxy values by name, so they do not appear in the command line.
DOCKER_BUILD_ARGS = \
	build_args=(); \
	if [[ -n "$${http_proxy:-}" ]]; then build_args+=(--build-arg http_proxy); fi; \
	if [[ -n "$${https_proxy:-}" ]]; then build_args+=(--build-arg https_proxy); fi; \
	if [[ -n "$${no_proxy:-}" ]]; then build_args+=(--build-arg no_proxy); fi; \
	if [[ "$${ADD_COPYLEFT_SOURCES:-}" == true ]]; then build_args+=(--build-arg COPYLEFT_SOURCES=true); fi; \
	if [[ "$${NO_CACHE:-}" == true ]]; then build_args+=(--no-cache); fi

TEST_TARGETS := $(addprefix test-,$(TEST_COMPONENTS))

.PHONY: check-docker build build-deps push \
        init-env deploy-summary deploy-search deploy-dual deploy-unified \
        config-summary config-search config-dual config-unified \
        stop clean-data health-check status logs \
        test $(TEST_TARGETS) test-functional test-setup \
        shellcheck pylint eslint \
        trivy-scan trivy-scan-fs trivy-scan-image trivy-scan-config \
        clamav-scan bandit-scan gitleaks-scan codeql-scan \
        list clean help

# ==============================================================================
# Build & Push Targets
# ==============================================================================

check-docker:
	@command -v docker >/dev/null 2>&1 || \
	  { echo "docker is not installed or not in PATH."; \
	    echo "   Install: https://docs.docker.com/get-docker/"; exit 1; }

build: check-docker
	@bash scripts/env.sh env-exec bash -eu -o pipefail -c ' \
	  $(DOCKER_BUILD_ARGS); \
	  [ -n "$$REGISTRY" ] || echo "Warning: No registry prefix set. Images will be tagged without a registry prefix."; \
	  echo "Building all application services..."; \
	  $(foreach component,$(COMPONENTS), \
	    echo "  → Building $(component): $${REGISTRY}$(call component_name,$(component)):$${TAG}"; \
	    docker build "$${build_args[@]}" \
	      -t "$${REGISTRY}$(call component_name,$(component)):$${TAG}" \
	      -f "$($(component)_DOCKERFILE)" "$($(component)_CONTEXT_DIR)"; \
	  ) \
	  echo "All application services built successfully."'

build-deps: check-docker
	@bash scripts/env.sh env-exec bash -eu -o pipefail -c ' \
	  $(DOCKER_BUILD_ARGS); \
	  [ -n "$$REGISTRY" ] || echo "Warning: No registry prefix set. Images will be tagged without a registry prefix."; \
	  echo "Building dependency microservices..."; \
	  echo "  → Building multimodal-dataprep via upstream build.sh..."; \
	  if [ -x "$(USERVICES_DIR)/visual-data-preparation-for-retrieval/multimodal-dataprep/build.sh" ]; then \
	    (cd "$(USERVICES_DIR)/visual-data-preparation-for-retrieval/multimodal-dataprep" && \
	     REGISTRY_URL="$$REGISTRY" PROJECT_NAME="" TAG="$$TAG" ./build.sh); \
	  else \
	    echo "multimodal-dataprep build.sh not found or not executable: $(USERVICES_DIR)/visual-data-preparation-for-retrieval/multimodal-dataprep/build.sh"; \
	    exit 1; \
	  fi; \
	  echo "  → Building multimodal-embedding-serving..."; \
	  if [ -f "$(USERVICES_DIR)/multimodal-embedding-serving/docker/compose.yaml" ]; then \
	    (cd "$(USERVICES_DIR)/multimodal-embedding-serving" && \
	     docker build "$${build_args[@]}" \
	       -t "$${REGISTRY}multimodal-embedding-serving:$${TAG}" \
	       -f docker/Dockerfile .); \
	  else \
	    echo "Dockerfile/compose.yaml not found for multimodal-embedding-serving."; \
	    exit 1; \
	  fi; \
	  echo "  → Building vector-retriever ($(VECTOR_RETRIEVER_BACKENDS)) via upstream build.sh..."; \
	  if [ -x "$(VECTOR_RETRIEVER_DIR)/build.sh" ]; then \
	    retriever_args=($(VECTOR_RETRIEVER_BUILD_ARGS)); \
	    if [[ "$${ADD_COPYLEFT_SOURCES:-}" == true ]]; then retriever_args+=(--copyleft); fi; \
	    (cd "$(VECTOR_RETRIEVER_DIR)" && \
	     REGISTRY_URL="$$REGISTRY" PROJECT_NAME="" TAG="$$TAG" \
	       ./build.sh "$${retriever_args[@]}"); \
	  else \
	    echo "vector-retriever build.sh not found or not executable: $(VECTOR_RETRIEVER_DIR)/build.sh"; \
	    exit 1; \
	  fi; \
	  echo "All dependency microservices built successfully."'

push: check-docker
	@bash scripts/env.sh env-exec bash -eu -o pipefail -c ' \
	  if [ -z "$$REGISTRY" ]; then \
	    echo "REGISTRY is empty. Refusing to push un-namespaced images to docker.io. Set REGISTRY or REGISTRY_URL+PROJECT_NAME."; \
	    exit 1; \
	  fi; \
	  echo "Pushing images to registry..."; \
	  all_images=( \
	    "$${REGISTRY}multimodal-dataprep:$${TAG}" \
	    "$${REGISTRY}multimodal-embedding-serving:$${TAG}" \
	    $(foreach b,$(VECTOR_RETRIEVER_BACKENDS),"$${REGISTRY}vector-retriever-$(b):$${TAG}") \
	    $(foreach c,$(COMPONENTS),"$${REGISTRY}$(call component_name,$(c)):$${TAG}") \
	  ); \
	  pids=(); \
	  for image in "$${all_images[@]}"; do \
	    if docker image inspect "$$image" >/dev/null 2>&1; then \
	      ( echo "  → Pushing $$image..."; \
	        if docker push "$$image"; then \
	          echo "  Pushed $$image"; \
	        else \
	          echo "  Failed to push $$image"; \
	          exit 1; \
	        fi \
	      ) & \
	      pids+=($$!); \
	    else \
	      echo "Image $$image not found locally, skipping."; \
	    fi; \
	  done; \
	  push_ok=true; \
	  for pid in "$${pids[@]}"; do \
	    wait "$$pid" || push_ok=false; \
	  done; \
	  $$push_ok && echo "All images pushed successfully." || { echo "Some images failed to push."; exit 1; }'

# ==============================================================================
# Lifecycle & Deployment Targets
# ==============================================================================

init-env:
	@bash scripts/env.sh init-env

deploy-summary deploy-search deploy-dual deploy-unified:
	@bash scripts/deploy.sh deploy "$(@:deploy-%=%)"

config-summary config-search config-dual config-unified:
	@bash scripts/deploy.sh config "$(@:config-%=%)"

stop:
	@bash scripts/deploy.sh stop

clean-data:
	@bash scripts/deploy.sh clean-data

health-check:
	@bash scripts/deploy.sh health-check

status:
	@bash scripts/deploy.sh status

logs:
	@bash scripts/deploy.sh logs "$(SERVICE)"

# ==============================================================================
# Test Targets
# ==============================================================================

test: $(TEST_TARGETS)
	@echo "All component unit tests completed."

TEST_VENV ?= $(CURDIR)/tests/.venv

test-functional:
	@echo "Running VSS functional tests (pytest)..."
	@bash scripts/env.sh env-exec bash -eu -c 'venv="$$1"; shift; cd tests && mkdir -p reports && \
	  { [ -x "$$venv/bin/python" ] || python3 -m venv "$$venv"; } && \
	  "$$venv/bin/python" -m pip install --quiet -r requirements.txt && \
	  "$$venv/bin/python" -m pytest "$$@"' _ "$(TEST_VENV)" $(PYTEST_ARGS)

test-setup:
	@bash scripts/test_vss.sh

test-pipeline-manager:
	@echo "Running pipeline-manager tests (NestJS/Jest)..."
	@cd $(pipeline-manager_CONTEXT_DIR) && npm install && npm run test:cov
	@echo "pipeline-manager tests complete."

test-vss-ui:
	@echo "Running UI tests (Vite/Vitest)..."
	@cd $(vss-ui_CONTEXT_DIR) && npm install && npm run coverage
	@echo "UI tests complete."

test-video-search:
	@echo "Running video-search tests (pytest)..."
	@cd $(video-search_CONTEXT_DIR) && \
	python3 -m venv .test-venv && \
	source .test-venv/bin/activate && \
	pip install poetry && \
	poetry install --no-root --with dev 2>/dev/null && \
	poetry run pytest \
		--verbose \
		--cov=src \
		--cov-report=html:coverage-video-search \
		--cov-report=term-missing \
		--cov-branch && \
	deactivate && \
	rm -rf .test-venv
	@echo "video-search tests complete."

test-video-ingestion:
	@echo "Running video-ingestion tests (pytest)..."
	@cd $(video-ingestion_CONTEXT_DIR) && \
	python3 -m venv .test-venv && \
	source .test-venv/bin/activate && \
	pip install -r requirements-test.txt && \
	pytest tests/ \
		--verbose \
		--cov=src \
		--cov-report=html:coverage-video-ingestion \
		--cov-report=term-missing \
		--cov-branch && \
	deactivate && \
	rm -rf .test-venv
	@echo "video-ingestion tests complete."

# ==============================================================================
# Code Quality Targets
# ==============================================================================

shellcheck:
	@echo "Running ShellCheck..."
	@mkdir -p security-results
	@find . -type f \( -name "*.sh" -o -name "*.bash" \) -print0 | xargs -0 -r \
		shellcheck --format=json > security-results/shellcheck-report-$(SERVICE_NAME).json 2>/dev/null || true
	@echo "Report: security-results/shellcheck-report-$(SERVICE_NAME).json"

pylint:
	@echo "Running Pylint..."
	@mkdir -p security-results
	@echo "  → Linting search-ms..."
	@cd $(video-search_CONTEXT_DIR) && \
	python3 -m venv .pylint-venv && \
	source .pylint-venv/bin/activate && \
	pip install poetry && \
	poetry install --no-root --with dev 2>/dev/null || true && \
	poetry add --group dev pylint 2>/dev/null || true && \
	( \
		echo "[MESSAGES CONTROL]"; \
		echo "disable=C0111,C0103,R0903,R0913,W0613,W0622,R0801,R0902,R0914,R0915,R0912,C0301,C0302"; \
		echo ""; \
		echo "[FORMAT]"; \
		echo "max-line-length=120"; \
		echo ""; \
		echo "[REPORTS]"; \
		echo "output-format=json"; \
		echo "reports=yes"; \
	) > .pylintrc && \
	( find src/ -type f -name "*.py" -exec poetry run pylint --rcfile=.pylintrc {} + ; \
	  poetry run pylint --rcfile=.pylintrc server.py 2>/dev/null || true ) \
		> ../security-results/pylint-report-search-ms.json 2>/dev/null || true && \
	deactivate && \
	rm -rf .pylint-venv .pylintrc
	@echo "search-ms: security-results/pylint-report-search-ms.json"
	@echo "  → Linting video-ingestion..."
	@cd $(video-ingestion_CONTEXT_DIR) && \
	python3 -m venv .pylint-venv && \
	source .pylint-venv/bin/activate && \
	pip install -r requirements.txt pylint && \
	( \
		echo "[MESSAGES CONTROL]"; \
		echo "disable=C0111,C0103,R0903,R0913,W0613,W0622,R0801,R0902,R0914,R0915,R0912,C0301,C0302"; \
		echo ""; \
		echo "[FORMAT]"; \
		echo "max-line-length=120"; \
		echo ""; \
		echo "[REPORTS]"; \
		echo "output-format=json"; \
		echo "reports=yes"; \
	) > .pylintrc && \
	find src/ -type f -name "*.py" -exec pylint --rcfile=.pylintrc {} + \
		> ../security-results/pylint-report-video-ingestion.json 2>/dev/null || true && \
	deactivate && \
	rm -rf .pylint-venv .pylintrc
	@echo "video-ingestion: security-results/pylint-report-video-ingestion.json"

eslint:
	@echo "Running ESLint..."
	@mkdir -p security-results
	@echo "  → Linting pipeline-manager..."
	@cd $(pipeline-manager_CONTEXT_DIR) && \
	npm install && \
	npx eslint . --format json --output-file ../security-results/eslint-report-pipeline-manager.json || true
	@echo "pipeline-manager: security-results/eslint-report-pipeline-manager.json"
	@echo "  → Linting vss-ui..."
	@cd $(vss-ui_CONTEXT_DIR) && \
	npm install && \
	npx eslint . --format json --output-file ../../security-results/eslint-report-vss-ui.json || true
	@echo "vss-ui: security-results/eslint-report-vss-ui.json"

# ==============================================================================
# Security Scan Targets
# ==============================================================================

trivy-scan: trivy-scan-fs trivy-scan-image trivy-scan-config
	@echo "Creating security scan archive..."
	@cd security-results && zip -r trivy-scan-$(SERVICE_NAME)-$$(date +%Y%m%d-%H%M%S).zip trivy-* 2>/dev/null || true
	@echo "All Trivy scans complete. Reports: security-results/trivy-*"

TRIVY_HTML_TPL_URL := https://raw.githubusercontent.com/aquasecurity/trivy/main/pkg/report/templates/html.tpl
TRIVY_HTML_TPL_LOCAL := security-results/.trivy-html.tpl

define ENSURE_TRIVY_HTML_TPL
	if [ -f "/usr/local/share/trivy/templates/html.tpl" ]; then \
		TRIVY_HTML_TPL="/usr/local/share/trivy/templates/html.tpl"; \
	elif [ -f "/usr/share/trivy/templates/html.tpl" ]; then \
		TRIVY_HTML_TPL="/usr/share/trivy/templates/html.tpl"; \
	else \
		echo "  → Trivy HTML template not found locally, downloading..."; \
		mkdir -p security-results; \
		curl -sSL -o $(TRIVY_HTML_TPL_LOCAL) $(TRIVY_HTML_TPL_URL) || \
			wget -qO $(TRIVY_HTML_TPL_LOCAL) $(TRIVY_HTML_TPL_URL) || \
			{ echo "Could not download HTML template. HTML reports will be skipped."; TRIVY_HTML_TPL=""; }; \
		TRIVY_HTML_TPL="$(TRIVY_HTML_TPL_LOCAL)"; \
	fi
endef

trivy-scan-fs:
	@echo "Running Trivy Filesystem Scan..."
	@mkdir -p security-results
	@$(ENSURE_TRIVY_HTML_TPL); \
	scan_dir() { \
		local dir="$$1"; local suffix="$$2"; \
		echo "  → Scanning $$dir ..."; \
		trivy fs --severity HIGH,CRITICAL --ignore-unfixed --format json \
			--output security-results/trivy-fs-$(SERVICE_NAME)$$suffix.json "$$dir"; \
		trivy fs --format spdx-json \
			--output security-results/trivy-fs-$(SERVICE_NAME)$$suffix.spdx.json "$$dir"; \
		if [ -n "$$TRIVY_HTML_TPL" ] && [ -f "$$TRIVY_HTML_TPL" ]; then \
			trivy fs --severity HIGH,CRITICAL --ignore-unfixed --format template \
				--template "@$$TRIVY_HTML_TPL" \
				--output security-results/trivy-fs-$(SERVICE_NAME)$$suffix.html "$$dir"; \
		fi; \
	}; \
	scan_dir "." ""; \
	for d in $(DEP_SCAN_DIRS); do \
		if [ -d "$$d" ]; then \
			suffix="-$$(basename $$d)"; \
			scan_dir "$$d" "$$suffix"; \
		else \
			echo "build-dep dir not found, skipping: $$d"; \
		fi; \
	done; \
	echo "Filesystem scan complete: security-results/trivy-fs-$(SERVICE_NAME)*.{json,spdx.json,html}"

trivy-scan-image: build
	@echo "Running Trivy Image Scans..."
	@mkdir -p security-results
	@bash scripts/env.sh env-exec bash -eu -o pipefail -c ' \
	  $(ENSURE_TRIVY_HTML_TPL); \
	  for component in $(COMPONENTS) $(DEP_COMPONENTS); do \
	    image_name="$$component"; \
	    [ "$$component" = mcp ] && image_name="vss-mcp-server"; \
	    echo "  → Scanning $$component image..."; \
	    if [ -z "$$(docker images -q "$${REGISTRY}$${image_name}:$${TAG}" 2>/dev/null)" ]; then \
	      echo "Image '\''$${REGISTRY}$${image_name}:$${TAG}'\'' not found, skipping."; \
	    else \
	      trivy image --severity HIGH,CRITICAL --ignore-unfixed --format json \
	        --output "security-results/trivy-image-$(SERVICE_NAME)-$$component.json" \
	        "$${REGISTRY}$${image_name}:$${TAG}"; \
	      trivy image --format spdx-json \
	        --output "security-results/trivy-image-$(SERVICE_NAME)-$$component.spdx.json" \
	        "$${REGISTRY}$${image_name}:$${TAG}"; \
	      if [ -n "$$TRIVY_HTML_TPL" ] && [ -f "$$TRIVY_HTML_TPL" ]; then \
	        trivy image --severity HIGH,CRITICAL --ignore-unfixed --format template \
	          --template "@$$TRIVY_HTML_TPL" \
	          --output "security-results/trivy-image-$(SERVICE_NAME)-$$component.html" \
	          "$${REGISTRY}$${image_name}:$${TAG}"; \
	      fi; \
	    fi; \
	  done; \
	  for backend in $(VECTOR_RETRIEVER_BACKENDS); do \
	    component="vector-retriever-$$backend"; \
	    echo "  → Scanning $$component image..."; \
	    if [ -z "$$(docker images -q "$${REGISTRY}$${component}:$${TAG}" 2>/dev/null)" ]; then \
	      echo "Image '\''$${REGISTRY}$${component}:$${TAG}'\'' not found, skipping."; \
	    else \
	      trivy image --severity HIGH,CRITICAL --ignore-unfixed --format json \
	        --output "security-results/trivy-image-$(SERVICE_NAME)-$$component.json" \
	        "$${REGISTRY}$${component}:$${TAG}"; \
	      trivy image --format spdx-json \
	        --output "security-results/trivy-image-$(SERVICE_NAME)-$$component.spdx.json" \
	        "$${REGISTRY}$${component}:$${TAG}"; \
	      if [ -n "$$TRIVY_HTML_TPL" ] && [ -f "$$TRIVY_HTML_TPL" ]; then \
	        trivy image --severity HIGH,CRITICAL --ignore-unfixed --format template \
	          --template "@$$TRIVY_HTML_TPL" \
	          --output "security-results/trivy-image-$(SERVICE_NAME)-$$component.html" \
	          "$${REGISTRY}$${component}:$${TAG}"; \
	      fi; \
	    fi; \
	  done'
	@echo "Image scans complete: security-results/trivy-image-*.{json,spdx.json,html}"

trivy-scan-config:
	@echo "Running Trivy Config Scans..."
	@mkdir -p security-results
	@$(ENSURE_TRIVY_HTML_TPL); \
	$(foreach component,$(COMPONENTS), \
		echo "  → Scanning $(component) Dockerfile..."; \
		trivy config --severity HIGH,CRITICAL --format json \
			--output security-results/trivy-config-$(SERVICE_NAME)-$(component).json \
			--file-patterns "dockerfile:Dockerfile" $($(component)_CONTEXT_DIR); \
		if [ -n "$$TRIVY_HTML_TPL" ] && [ -f "$$TRIVY_HTML_TPL" ]; then \
			trivy config --severity HIGH,CRITICAL --format template \
				--template "@$$TRIVY_HTML_TPL" \
				--output security-results/trivy-config-$(SERVICE_NAME)-$(component).html \
				--file-patterns "dockerfile:Dockerfile" $($(component)_CONTEXT_DIR); \
		fi; \
	)
	@echo "Config scans complete: security-results/trivy-config-*.{json,html}"

clamav-scan:
	@echo "Running ClamAV Antivirus Scan..."
	@mkdir -p security-results
	@clamscan -r . \
		--exclude-dir=.git \
		--exclude-dir=node_modules \
		--exclude-dir=venv \
		--exclude-dir=chart \
		--exclude-dir=cli \
		> security-results/clamav-$(SERVICE_NAME)-$$(date +%Y%m%d-%H%M%S).txt 2>&1 || true
	@echo "ClamAV scan complete: security-results/clamav-*"

bandit-scan:
	@echo "Running Bandit Security Scan..."
	@mkdir -p security-results
	@python3 -m venv bandit-venv && \
	source bandit-venv/bin/activate && \
	pip install --upgrade pip && \
	pip install bandit[toml] && \
	CONFIG_OPT=""; \
	if [ -f "pyproject.toml" ]; then CONFIG_OPT="-c pyproject.toml"; fi; \
	bandit $$CONFIG_OPT --severity-level low --confidence-level low -r search-ms/ video-ingestion/ \
		-f txt -o security-results/bandit-report-$(SERVICE_NAME).txt || true && \
	bandit $$CONFIG_OPT --severity-level low --confidence-level low -r search-ms/ video-ingestion/ \
		-f json -o security-results/bandit-report-$(SERVICE_NAME).json || true && \
	bandit $$CONFIG_OPT --severity-level low --confidence-level low -r search-ms/ video-ingestion/ \
		-f html -o security-results/bandit-report-$(SERVICE_NAME).html || true && \
	deactivate && \
	rm -rf bandit-venv
	@echo "Bandit scan complete. Check security-results/ for txt, json, and html reports."

gitleaks-scan:
	@echo "Running Gitleaks Secrets Scan..."
	@mkdir -p security-results
	@gitleaks dir . -v \
		-r security-results/gitleaks-$(SERVICE_NAME)-$$(date +%Y%m%d-%H%M%S).json || true
	@echo "Gitleaks scan complete: security-results/gitleaks-*"

codeql-scan:
	@echo "Running CodeQL Security Analysis..."
	@if ! command -v codeql >/dev/null 2>&1; then \
		echo "CodeQL CLI is not installed: https://github.com/github/codeql-cli-binaries/releases"; \
		exit 1; \
	fi
	@mkdir -p security-results
	@if ! codeql resolve qlpacks 2>/dev/null | grep -q 'codeql/python-queries'; then \
		codeql pack download codeql/python-queries; \
	fi
	@if ! codeql resolve qlpacks 2>/dev/null | grep -q 'codeql/javascript-queries'; then \
		codeql pack download codeql/javascript-queries; \
	fi
	@for pair in "python:search-ms:search-ms" "python:video-ingestion:video-ingestion" \
	             "javascript:pipeline-manager:pipeline-manager" "javascript:vss-ui:ui/react"; do \
		IFS=: read -r lang name root <<< "$$pair"; \
		prefix="$$lang"; [ "$$lang" = javascript ] && prefix="js"; \
		echo "→ Analyzing $$name ($$lang)..."; \
		codeql database create "security-results/codeql-db-$${prefix}-$${name}" \
			--language="$$lang" --source-root="$$root" --build-mode=none --overwrite 2>&1 | tail -5; \
		codeql database analyze "security-results/codeql-db-$${prefix}-$${name}" \
			"codeql/$${lang}-queries" --format=sarif-latest --sarif-add-snippets \
			--output="security-results/codeql-$${prefix}-$${name}.sarif" || true; \
		codeql database analyze "security-results/codeql-db-$${prefix}-$${name}" \
			"codeql/$${lang}-queries" --format=csv \
			--output="security-results/codeql-$${prefix}-$${name}.csv" || true; \
	done
	@echo "CodeQL scan complete: security-results/codeql-*.{sarif,csv}"

# ==============================================================================
# Info & Utility Targets
# ==============================================================================

list:
	@bash scripts/env.sh env-exec bash -eu -o pipefail -c ' \
	  echo "══════════════════════════════════════════════════"; \
	  echo "Configuration - $(SERVICE_NAME)"; \
	  echo "══════════════════════════════════════════════════"; \
	  echo ""; \
	  echo "Project:"; \
	  echo "  Service Name:     $(SERVICE_NAME)"; \
	  echo "  Tag:              $$TAG"; \
	  echo "  Registry:         $${REGISTRY:-(none — local images)}"; \
	  echo "  Python:           $(PYTHON_VERSION)"; \
	  echo "  Node:             $(NODE_VERSION)"; \
	  echo "  Go:               $(GO_VERSION)"; \
	  echo ""; \
	  echo "Application Images:"; \
	  $(foreach component,$(COMPONENTS), echo "  • $${REGISTRY}$(call component_name,$(component)):$${TAG}";) \
	  echo ""; \
	  echo "Dependency Images:"; \
	  echo "  • $${REGISTRY}multimodal-dataprep:$${TAG}"; \
	  echo "  • $${REGISTRY}multimodal-embedding-serving:$${TAG}"; \
	  $(foreach b,$(VECTOR_RETRIEVER_BACKENDS), echo "  • $${REGISTRY}vector-retriever-$(b):$${TAG}";) \
	  echo ""; \
	  echo "Test Components:"; \
	  $(foreach component,$(TEST_COMPONENTS), echo "  • $(component)";)'

clean:
	@bash scripts/env.sh env-exec bash -eu -o pipefail -c ' \
	  echo "Removing Docker images..."; \
	  $(foreach component,$(COMPONENTS), \
	    docker rmi -f "$${REGISTRY}$(call component_name,$(component)):$${TAG}" 2>/dev/null || true; \
	  ) \
	  echo "Cleanup complete."'

# ==============================================================================
# Help
# ==============================================================================

help:
	@echo ""
	@echo "╔══════════════════════════════════════════════════════════════════╗"
	@echo "║        Video Search & Summarization - Makefile                   ║"
	@echo "╚══════════════════════════════════════════════════════════════════╝"
	@echo ""
	@echo "Usage: make <target> [VAR=value ...]"
	@echo ""
	@echo "LIFECYCLE & DEPLOY"
	@echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
	@echo "  init-env         Create ENV_FILE with local credentials; never overwrite it"
	@echo "                   Set the required model IDs before deploying (see README.md)."
	@echo "  deploy-summary   Deploy summarization pipeline + summary UI"
	@echo "  deploy-search    Deploy embedding/index/search + search UI"
	@echo "  deploy-dual      Deploy both pipelines with two separate UIs"
	@echo "  deploy-unified   Deploy search over summary text in one UI"
	@echo "  config-summary   Render resolved Compose config for summary mode"
	@echo "  config-search    Render resolved Compose config for search mode"
	@echo "  config-dual      Render resolved Compose config for dual mode"
	@echo "  config-unified   Render resolved Compose config for unified mode"
	@echo "  status           Show running VSS containers (docker compose ps)"
	@echo "  logs             Follow VSS logs (optional: SERVICE=<name>)"
	@echo "  health-check     Wait for /manager/health (HEALTH_TIMEOUT=300)"
	@echo "  stop             Stop and remove all VSS containers"
	@echo "  clean-data       Stop containers and remove user-data volumes (keeps models)"
	@echo ""
	@echo "  Options: ENV_FILE=<path> (default: .env) | PULL_ALWAYS=true | HEALTH_TIMEOUT=300"
	@echo "  Precedence: Make CLI args > exported shell env > non-empty ENV_FILE > defaults"
	@echo "  Config previews can include credentials; do not share unredacted output."
	@echo "  Secrets: export credentials in your shell or CI; never pass on CLI."
	@echo ""
	@echo "BUILD & TEST"
	@echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
	@echo "  build            Build all application service images"
	@echo "  build-deps       Build dependency microservice images"
	@echo "  push             Push all built images to the configured registry"
	@echo "  test             Run all component unit tests"
	@echo "  test-functional  Run CI functional tests against a running stack (PYTEST_ARGS=...)"
	@echo "  test-setup       Run offline precedence & config verification tests"
	@echo "  test-pipeline-manager / test-vss-ui / test-video-search / test-video-ingestion"
	@echo ""
	@echo "  Options: TAG=<tag> | REGISTRY=<prefix>/ or REGISTRY_URL=<url> PROJECT_NAME=<proj>"
	@echo "           NO_CACHE=true | ADD_COPYLEFT_SOURCES=true | http_proxy/https_proxy/no_proxy"
	@echo ""
	@echo "CODE QUALITY & SECURITY"
	@echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
	@echo "  shellcheck | pylint | eslint"
	@echo "  trivy-scan | trivy-scan-fs | trivy-scan-image | trivy-scan-config"
	@echo "  clamav-scan | bandit-scan | gitleaks-scan | codeql-scan"
	@echo ""
	@echo "UTILITIES"
	@echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
	@echo "  list             Show resolved image configuration"
	@echo "  clean            Remove built application Docker images"
	@echo "  help             Show this help message"
	@echo ""
