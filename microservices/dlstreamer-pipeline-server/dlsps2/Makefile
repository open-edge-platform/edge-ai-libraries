#
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#

IMAGE ?= dlsps2.0
COMPOSE_FILE ?= docker/docker-compose.yml
TEST_DEPS ?= pytest pytest-mock pytest-cov httpx2 httpx
# Checks that fire on C-extension and pydantic attributes (false positives)
PYLINT_DISABLE ?= no-member,unsubscriptable-object,no-name-in-module

RUN_IN_IMAGE = docker run --rm --user root --entrypoint /bin/bash \
	-v "$(CURDIR)/src:/home/pipeline-server/src:ro" \
	-v "$(CURDIR)/user_plugins:/home/pipeline-server/user_plugins:ro" \
	-v "$(CURDIR)/tests:/home/pipeline-server/tests:ro" \
	-v /tmp:/tmp:rw \
	$(IMAGE) -c

DLSPS_BASE_URL ?= http://localhost:8080
# Test files or directories run by test-functional
FUNCTIONAL_TESTS ?= tests/functional
# Output options for test-functional, e.g. "-v -ra --durations=10" for per-test progress
FUNCTIONAL_ARGS ?= -q
# Host interpreter with pytest and httpx installed
PYTHON ?= python3

.PHONY: all build lint test test-functional coverage help

all: build lint test

build:
	@# Help: Builds the dlsps2 image via docker compose
	docker compose -f $(COMPOSE_FILE) build dlstreamer-pipeline-server

lint:
	@# Help: Runs pylint (errors only) on src, user_plugins and tests inside the image
	$(RUN_IN_IMAGE) 'pip3 install -q pylint $(TEST_DEPS) >/dev/null 2>&1 && cd /home/pipeline-server && python3 -m pylint --errors-only --disable=$(PYLINT_DISABLE) src user_plugins/python tests'

test:
	@# Help: Runs the unit tests inside the image
	$(RUN_IN_IMAGE) 'pip3 install -q $(TEST_DEPS) >/dev/null 2>&1 && cd /home/pipeline-server && python3 -m pytest tests/unit -q -p no:cacheprovider --tb=short'

test-functional:
	@# Help: Runs functional tests from the host against a deployed server (DLSPS_BASE_URL, default http://localhost:8080)
	DLSPS_BASE_URL=$(DLSPS_BASE_URL) $(PYTHON) -m pytest $(FUNCTIONAL_TESTS) $(FUNCTIONAL_ARGS) -p no:cacheprovider --tb=short

coverage:
	@# Help: Runs the unit tests with coverage for src, emitting an HTML report to /tmp/htmlcov-dlsps2
	$(RUN_IN_IMAGE) 'pip3 install -q $(TEST_DEPS) >/dev/null 2>&1 && cd /home/pipeline-server && python3 -m pytest tests/unit -q -p no:cacheprovider --cov=src --cov-report=term-missing --cov-report=html:/tmp/htmlcov-dlsps2'

help:
	@# Help: Displays make targets
	@printf "%-20s %s\n" "Target" "Description"
	@printf "%-20s %s\n" "------" "-----------"
	@awk '/^[a-z-]+:/{t=$$1; sub(":","",t)} /^\t@# Help:/{sub(/.*# Help: /,""); printf "%-20s %s\n", t, $$0}' Makefile
