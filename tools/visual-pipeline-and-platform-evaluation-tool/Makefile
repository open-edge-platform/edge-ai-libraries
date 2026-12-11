# SPDX-FileCopyrightText: (C) 2025 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

SHELL := bash -eu -o pipefail

# default goal to show help
.DEFAULT_GOAL := help
.PHONY: all lint build mdlint ruff fix-linter format pyright run run-prebuilt build-dev run-dev test \
	shell shell-vippet shell-model-download shell-metrics-manager shell-videogenerator shell-dlsps stop clean clean-output-videos clean-output-audio help \
	build-videogenerator build-sensor-manager build-onvif-discovery docker-build env-setup build-test \
	test-smoke test-full test-performance build-experimental run-experimental stop-experimental clean-experimental \
	ui-e2e-setup ui-e2e-setup-cross-browser ui-lint ui-e2e db-migration

# Project Variables
PROJECT_NAME := vippet
PROJECT_DIR := $(shell pwd)

# Docker Compose Variables
COMPOSE_FILE := compose.yml
DEV_COMPOSE_FILE := compose.dev.yml
EXPERIMENTAL_COMPOSE_FILE := compose.experimental.yml
export AUDIO_ANALYZER_TAG ?= 2026.3.0-rc2
export TEXT_TO_SPEECH_TAG ?= 2026.3.0-rc2

define base-compose
	{ [[ ! -f .env ]] || . .env; } && \
	compose_files=(-f $(COMPOSE_FILE) $(2)) && \
	{ [[ -z "$${COMPOSE_PROFILES:-}" ]] || compose_files+=(-f compose.$$COMPOSE_PROFILES.yml); } && \
	$(if $(strip $(3)),$(3) &&) \
	docker compose "$${compose_files[@]}" $(1)
endef

define standard-compose
	$(call base-compose,$(1),$(MQTT_COMPOSE),$(if $(strip $(GIGE_COMPOSE)),compose_files+=($(GIGE_COMPOSE))))
endef

define experimental-compose
	$(call base-compose,$(1),-f $(EXPERIMENTAL_COMPOSE_FILE))
endef

# Pipelines run on DLSPS 2.0 (dlstreamer-pipeline-server in compose.yml), built from
# microservices/dlstreamer-pipeline-server/dlsps2 by default. With DLSPS2_IMAGE set (e.g. a
# published intel/dlstreamer-pipeline-server:<tag>), that image is used as is: `build`
# skips the server, so it never overwrites the tag; `run` pulls it.
BUILD_SERVICES := $(if $(DLSPS2_IMAGE),vippet vippet-ui sensor-manager)
# DLSPS 2.0 image used by `run-prebuilt` unless DLSPS2_IMAGE is set.
PREBUILT_DLSPS2_IMAGE ?= intel/dlstreamer-pipeline-server:2026.3.0-ubuntu26-2.0-rc3

# Set MQTT=1 to run a Mosquitto broker for gvametapublish method=mqtt (see compose.mqtt.yml).
MQTT ?= 0
MQTT_COMPOSE := $(if $(filter 1,$(MQTT)),-f compose.mqtt.yml)

# Set GIGE=1 to run vippet with host networking for GigE Vision camera streaming (see compose.gige.yml).
GIGE ?= 0
GIGE_COMPOSE := $(if $(filter 1,$(GIGE)),-f compose.gige.yml)

# Speed up `docker compose build` by skipping provenance/SBOM attestations
# (saves ~hundreds of ms per build on warm cache, more on cold).
export BUILDX_NO_DEFAULT_ATTESTATIONS := 1

# Python venv Target
VENV_DIR := .venv
VENV_SENTINEL := $(VENV_DIR)/.installed

# env-setup sentinel for the (slow-changing) directory layout. setup_env.sh
# is intentionally NOT gated by this sentinel — it must run on every
# invocation because its output (.env / COMPOSE_PROFILES) depends on the
# currently installed hardware drivers, which can change without any
# repo file changing.
ENV_DIRS_SENTINEL := shared/.env-dirs.done

# Test image build sentinel: re-build only when inputs that actually
# affect the test image change (Dockerfile or requirements files). All
# other source files are bind-mounted at run-time via --volume. Lives
# under shared/ so it sits next to other generated artifacts and is
# covered by the existing shared/* ignore patterns.
TEST_IMAGE_SENTINEL := shared/.vippet-test-image.stamp

# UI end-to-end (Playwright) setup sentinels. `ui-e2e-setup` targets are
# developer-facing helpers that install Node deps and Playwright browser
# binaries. Sentinels avoid re-running slow installs on every invocation.
UI_DIR := ui
UI_NPM_SENTINEL := shared/.ui-npm-install.stamp
UI_PW_CHROMIUM_SENTINEL := shared/.ui-playwright-chromium.stamp
UI_PW_CROSS_SENTINEL := shared/.ui-playwright-cross.stamp

# Create the dev venv only when requirements change. A sentinel file is
# used instead of the venv directory itself because the directory mtime
# is unstable across pip installs, which can cause the recipe
# to run on every invocation.
$(VENV_SENTINEL): $(PROJECT_NAME)/requirements.txt $(PROJECT_NAME)/requirements-dev.txt
	@if [ ! -d $(VENV_DIR) ]; then python3 -m venv $(VENV_DIR); fi
	set +u; . ./$(VENV_DIR)/bin/activate; set -u ;\
	python -m pip install -r $(PROJECT_NAME)/requirements-dev.txt
	@touch $@

all: lint build run test ## Run lint, build, run and test

lint: $(VENV_SENTINEL) mdlint ruff pyright ## Run all linters

# Limit the markdown file search to source-controlled docs only. Excluding
# generated/vendored trees (.venv, ui/node_modules, ui/dist, .pytest_cache)
# avoids both spurious lint errors and slow filesystem scans.
MD_FILES := $(shell find . -type f -name '*.md' \
	-not -path './.*' \
	-not -path './shared/*' \
	-not -path './.venv/*' \
	-not -path './ui/node_modules/*' \
	-not -path './ui/dist/*' \
	-not -path '*/.pytest_cache/*' \
	-not -path '*/__pycache__/*' \
	-print)
mdlint: ## Lint MD files
# download tool from https://github.com/igorshubovych/markdownlint-cli
	markdownlint --version
	markdownlint $(MD_FILES)

ruff: $(VENV_SENTINEL) ## Run ruff linter
	set +u; . ./$(VENV_DIR)/bin/activate; set -u ;\
	ruff --version ;\
	# Exclude shared/ — runtime-mounted volume, not source code ;\
	# Exclude Scenescape GStreamer plugins ;\
	ruff check --exclude shared/ --exclude 'vippet/gst_plugins/python/sscape_*.py' ;\
	ruff format --check --exclude shared/ --exclude 'vippet/gst_plugins/python/sscape_*.py'

fix-linter: $(VENV_SENTINEL) ## Fix linter issues using ruff
	set +u; . ./$(VENV_DIR)/bin/activate; set -u ;\
	# Exclude shared/ — runtime-mounted volume, not source code ;\
	# Exclude Scenescape GStreamer plugins ;\
	ruff check --fix --exclude shared/ --exclude 'vippet/gst_plugins/python/sscape_*.py'

format: $(VENV_SENTINEL) ## Format code using ruff
	set +u; . ./$(VENV_DIR)/bin/activate; set -u ;\
	# Exclude shared/ — runtime-mounted volume, not source code ;\
	# Exclude Scenescape GStreamer plugins ;\
	ruff format --exclude shared/ --exclude 'vippet/gst_plugins/python/sscape_*.py'

pyright: $(VENV_SENTINEL) ## Run pyright type checker
	set +u; . ./$(VENV_DIR)/bin/activate; set -u ;\
	pyright --version ;\
	# Include/exclude is configured in pyrightconfig.json. ;\
	pyright --threads=4

generate_openapi: $(VENV_SENTINEL) env-setup ## Generate OpenAPI schema file
	set +u; . ./$(VENV_DIR)/bin/activate; set -u ;\
	. ./.env ;\
	cd $(PROJECT_NAME) ;\
	PYTHONPATH=. AUTO_VIDEO_DIR=../shared/videos/input/auto UPLOADED_VIDEO_DIR=../shared/videos/input/uploaded VIPPET_VERSION="$$DOCKER_TAG" VIPPET_REVISION="docs" python ../generate_openapi.py

# Generates a migration in vippet/migrations/versions/ by comparing the ORM
# models with a throwaway SQLite database upgraded to the current head. Runs in
# the local venv so the new file belongs to the developer. NAME is passed
# through the environment, never through the shell command line. Only a NAME
# given on the make command line counts: some shells (e.g. WSL) export NAME.
db-migration: export DB_MIGRATION_NAME = $(if $(filter command line,$(origin NAME)),$(NAME))
db-migration: $(VENV_SENTINEL) ## Create a DB migration from ORM changes: make db-migration NAME="add foo column" [EMPTY=1 for data-only changes filled in manually]
	@if [[ ! "$$DB_MIGRATION_NAME" =~ [[:alnum:]] ]]; then \
		echo 'NAME is required, e.g. make db-migration NAME="add foo column"' >&2; exit 1; \
	fi
	set +u; . ./$(VENV_DIR)/bin/activate; set -u ;\
	cd $(PROJECT_NAME) ;\
	tmp_dir=$$(mktemp -d) ;\
	trap 'rm -rf "$$tmp_dir"' EXIT ;\
	export DATABASE_URL="sqlite+aiosqlite:///$$tmp_dir/app.db" ;\
	alembic upgrade head ;\
	alembic revision $(if $(filter 1,$(EMPTY)),,--autogenerate) -m "$$DB_MIGRATION_NAME"

# Directory layout for the shared/ runtime volumes. Cheap and idempotent
# but sentinel-gated so repeated invocations skip the chmod chatter.
$(ENV_DIRS_SENTINEL): Makefile
	mkdir -p shared/metadata && chmod o+w shared/metadata
	mkdir -p shared/db && chmod o+w shared/db
	mkdir -p shared/models/output && chmod o+w shared/models/output
	mkdir -p shared/model-download/cache && chmod o+w shared/model-download/cache
	for v in base huggingface ultralytics pipeline-zoo-models omz openvino geti hls; do \
		mkdir -p shared/model-download/venv-$$v && chmod o+w shared/model-download/venv-$$v ; \
	done
	mkdir -p shared/images/input && chmod o+w shared/images/input
	mkdir -p shared/images/output && chmod o+w shared/images/output
	mkdir -p shared/videos/input && chmod o+w shared/videos/input
	mkdir -p shared/videos/output && chmod o+w shared/videos/output
	mkdir -p shared/videos/video-generator && chmod o+w shared/videos/video-generator
	mkdir -p shared/audio/input/auto && chmod o+w shared/audio/input/auto
	mkdir -p shared/audio/output && chmod o+w shared/audio/output
	@touch $@

# env-setup must run on every invocation: setup_env.sh detects the
# currently installed hardware drivers (NPU/GPU/CPU) and rewrites .env
# with the matching COMPOSE_PROFILES. That can change without any
# tracked file changing, so we never cache the script's output.
env-setup: $(ENV_DIRS_SENTINEL) ## Create shared/ dirs and (always) re-run setup_env.sh
	./setup_env.sh

build: env-setup ## Build core images (vippet-app, vippet-ui, sensor-manager, DLSPS 2.0 unless DLSPS2_IMAGE is set)
	$(call standard-compose,build $(BUILD_SERVICES))

build-dev: env-setup ## Build core, Voice, and sensor-manager development images
	. .env && docker compose -f $(COMPOSE_FILE) -f compose.$$COMPOSE_PROFILES.yml -f $(DEV_COMPOSE_FILE) build

build-videogenerator: env-setup ## Build videogenerator image
	. .env && docker compose -f $(COMPOSE_FILE) -f compose.$$COMPOSE_PROFILES.yml build videogenerator

build-sensor-manager: env-setup ## Build sensor-manager image (from microservices/sensor-manager)
	. .env && docker compose -f $(COMPOSE_FILE) -f compose.$$COMPOSE_PROFILES.yml build sensor-manager

build-onvif-discovery: build-sensor-manager ## Deprecated alias of build-sensor-manager

docker-build: build build-videogenerator ## Build all images

run: env-setup ## Run ViPPET core, Voice, sensor-manager, and DLSPS 2.0; GIGE=1 enables GigE camera streaming
	$(call standard-compose,up -d)

run-prebuilt: env-setup ## Pull and run the published images tagged PREBUILT_TAG (latest on main) and PREBUILT_DLSPS2_IMAGE; never builds from source; GIGE=1 enables GigE camera streaming
	. .env && export DOCKER_TAG="$$PREBUILT_TAG" && export DLSPS2_IMAGE="$${DLSPS2_IMAGE:-$(PREBUILT_DLSPS2_IMAGE)}" && \
		echo "Running published images tagged $$DOCKER_TAG with $$DLSPS2_IMAGE" && \
		docker compose -f $(COMPOSE_FILE) -f compose.$$COMPOSE_PROFILES.yml $(GIGE_COMPOSE) pull vippet vippet-ui sensor-manager dlstreamer-pipeline-server && \
		docker compose -f $(COMPOSE_FILE) -f compose.$$COMPOSE_PROFILES.yml $(GIGE_COMPOSE) up -d --no-build

run-videogenerator: env-setup build-videogenerator ## Run only the videogenerator service
	. .env && docker compose -f $(COMPOSE_FILE) -f compose.$$COMPOSE_PROFILES.yml up -d videogenerator

run-dev: env-setup ## Run the docker compose services for development; MQTT=1 adds an MQTT broker; GIGE=1 enables GigE camera streaming
	. .env && docker compose -f $(COMPOSE_FILE) -f compose.$$COMPOSE_PROFILES.yml -f $(DEV_COMPOSE_FILE) $(MQTT_COMPOSE) $(GIGE_COMPOSE) up -d

build-experimental: env-setup ## Build core images for experimental timeseries setup
	$(call experimental-compose,build)

run-experimental: env-setup ## Run the docker compose services with experimental timeseries features
	$(call experimental-compose,up -d --remove-orphans)

stop-experimental: ## Stop experimental docker compose services
	$(call experimental-compose,down)

clean-experimental: ## Clean experimental setup artifacts
	$(call experimental-compose,down -v)

# Build the test image only when its inputs change. Source files are
# bind-mounted at run-time (see `test` target), so changing application
# code does not require an image rebuild.
#
# `env-setup` is an order-only prerequisite (after the `|`): it must
# run first so .env exists, but its always-changing timestamp must not
# invalidate this sentinel.
$(TEST_IMAGE_SENTINEL): $(PROJECT_NAME)/Dockerfile \
		$(PROJECT_NAME)/requirements.txt \
		$(PROJECT_NAME)/requirements-dev.txt \
		.dockerignore \
		| env-setup
	. .env && TARGET=test DOCKER_TAG="test" docker compose -f $(COMPOSE_FILE) -f compose.$$COMPOSE_PROFILES.yml build vippet
	@touch $@

build-test: $(TEST_IMAGE_SENTINEL) ## Build the vippet test image (with dev deps)

test: build-test ## Run unit tests and generate coverage report
    # Run tests using the cpu profile (tests are device agnostic)
    # Override DOCKER_TAG with '-test' suffix only for this docker compose run
    # NOTE: `--build` is intentionally omitted — image is built by the
    # `build-test` prerequisite, and only when its inputs change.
    # DATABASE_URL overrides the compose value (/db/app.db, mounted from
    # shared/db) so unit tests can never migrate or back up the dev database.
	. .env && TARGET=test DOCKER_TAG="test" docker compose -f $(COMPOSE_FILE) -f compose.$$COMPOSE_PROFILES.yml run \
	--rm --no-deps --volume $(PROJECT_DIR):/home/dlstreamer/vippet vippet bash -c "\
		cd $(PROJECT_NAME) && \
		DATABASE_URL=sqlite+aiosqlite:///:memory: \
		AUTO_VIDEO_DIR=/tmp/auto \
		UPLOADED_VIDEO_DIR=/tmp/uploaded \
		OUTPUT_VIDEO_DIR=/tmp \
		METADATA_DIR=/tmp \
		python -m coverage run --branch --source=./ --data-file=/tmp/.vippet-coverage -m unittest discover -v -s ./tests/unit -p '*_test.py' && \
		python -m coverage report --data-file=/tmp/.vippet-coverage --show-missing --skip-covered --omit=*/config-3.py,*/config.py,*_test.py && \
		python -m coverage html --data-file=/tmp/.vippet-coverage --directory=/tmp/.vippet-coverage-html --omit=*/config-3.py,*/config.py,*_test.py"

test-smoke: $(VENV_SENTINEL) ## Run smoke functional tests
	set +u; . ./$(VENV_DIR)/bin/activate; set -u ;\
	python -m pytest --junit-xml=report.xml --html=report.html --self-contained-html --log-cli-level=INFO -m smoke vippet/tests/functional/

test-full: $(VENV_SENTINEL) ## Run full functional tests
	set +u; . ./$(VENV_DIR)/bin/activate; set -u ;\
	python -m pytest --junit-xml=report.xml --html=report.html --self-contained-html --log-cli-level=INFO vippet/tests/functional/

test-performance: $(VENV_SENTINEL) ## Run performance benchmarks (PERF_CONFIG=default|quick|full|<result JSON or run dir>, PERF_ARGS="--dry-run ...", PERF_ARGS="--install-missing-models=yes --download-missing-videos=yes")
	set +u; . ./$(VENV_DIR)/bin/activate; set -u ;\
	PYTHONPATH=vippet/tests/performance PERF_CONFIG=$(or $(PERF_CONFIG),default) \
		python -m perf_helpers.cli $(PERF_ARGS)

# UI end-to-end setup — Playwright installs are slow, so both recipes are
# sentinel-gated. Re-runs are a no-op unless package-lock.json changes or
# the sentinel is removed. sudo is required by `install-deps` (system
# libraries and, for cross-browser, the real Chrome / Edge .deb packages).
$(UI_NPM_SENTINEL): $(UI_DIR)/package-lock.json $(UI_DIR)/package.json
	cd $(UI_DIR) && npm install
	@mkdir -p $(dir $@) && touch $@

$(UI_PW_CHROMIUM_SENTINEL): $(UI_NPM_SENTINEL)
	cd $(UI_DIR) && npx playwright install --with-deps chromium
	@touch $@

$(UI_PW_CROSS_SENTINEL): $(UI_NPM_SENTINEL)
	cd $(UI_DIR) && npx playwright install --with-deps chromium firefox webkit
	cd $(UI_DIR) && sudo npx playwright install-deps chrome msedge
	cd $(UI_DIR) && npx playwright install chrome msedge
	@touch $@

ui-e2e-setup: $(UI_PW_CHROMIUM_SENTINEL) ## Install UI e2e deps + bundled Chromium (regular smoke)

ui-e2e-setup-cross-browser: $(UI_PW_CROSS_SENTINEL) ## Install UI e2e deps + all engines and real Chrome/Edge

ui-lint: $(UI_NPM_SENTINEL) ## Lint and type-check the UI (same checks as the UI PR workflow)
	cd $(UI_DIR) && npm run lint
	cd $(UI_DIR) && npm run typecheck:e2e

# PLAYWRIGHT_WEB_SERVER=1 makes Playwright serve dist/ itself, so no running
# backend or `make run` is needed. This mirrors what CI does.
ui-e2e: $(UI_PW_CHROMIUM_SENTINEL) ## Build the UI and run the Chromium e2e suite against the built bundle
	cd $(UI_DIR) && npm run build
	cd $(UI_DIR) && PLAYWRIGHT_WEB_SERVER=1 npm run test:e2e -- --project=chromium

shell: env-setup ## Open shell in specified container (i.e. make shell SERVICE=vippet)
	docker exec -it $(SERVICE) bash

shell-vippet: ## Open shell in vippet container
	$(MAKE) shell SERVICE=vippet

shell-model-download: ## Open shell in model-download container
	$(MAKE) shell SERVICE=model-download

shell-metrics-manager: ## Open shell in metrics-manager container
	$(MAKE) shell SERVICE=metrics-manager

shell-videogenerator: ## Open shell in videogenerator container
	$(MAKE) shell SERVICE=videogenerator

shell-dlsps: ## Open shell in DLSPS 2.0 container
	$(MAKE) shell SERVICE=dlstreamer-pipeline-server

stop: ## Stop ViPPET core, Voice, sensor-manager, and DLSPS 2.0, preserving named volumes
	$(call standard-compose,down)

clean: clean-model-download clean-models clean-output-videos clean-output-audio ## Clean all build artifacts
	rm -rf shared/videos/input shared/videos/video-generator shared/audio/input
	rm -f $(ENV_DIRS_SENTINEL) $(TEST_IMAGE_SENTINEL) \
		$(UI_NPM_SENTINEL) $(UI_PW_CHROMIUM_SENTINEL) $(UI_PW_CROSS_SENTINEL)

clean-model-download: ## Clean only model-download artifacts
	docker run --rm -v "${PWD}"/shared/model-download/:/mnt/model-download/ python:3.12-slim sh -c 'rm -rf /mnt/model-download/cache/ /mnt/model-download/venv-*/'

clean-models: ## Clean only models
	docker run --rm -v "${PWD}"/shared/models/:/mnt/models/ python:3.12-slim sh -c 'rm -rf /mnt/models/output/'
	rm -f $(ENV_DIRS_SENTINEL)

clean-output-videos: ## Clean only output videos
	rm -rf shared/videos/output/*

clean-output-audio: ## Clean only output audio
	rm -rf shared/audio/output/*

help: ## Print help for each target
	@echo ViPPET make targets
	@echo "Target               Makefile:Line    Description"
	@echo "-------------------- ---------------- -----------------------------------------"
	@grep -H -n '^[[:alnum:]_-]*:.* ##' $(MAKEFILE_LIST) \
    | sort -t ":" -k 3 \
    | awk 'BEGIN  {FS=":"}; {sub(".* ## ", "", $$4)}; {printf "%-20s %-16s %s\n", $$3, $$1 ":" $$2, $$4};'
