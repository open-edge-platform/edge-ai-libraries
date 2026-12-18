# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

SHELL := bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:
.DEFAULT_GOAL := help

# Intel CDI GPU spec generator (https://github.com/intel/intel-resource-drivers-for-kubernetes)
GPU_GENERATOR_TAG ?= gpu-v0.10.1
GPU_GENERATOR_BIN := scripts/cdi/intel-cdi-specs-generator-gpu

VERSION      := $(shell yq -r '.[0].semver' packaging/changelog.yaml)
BUILD_NUMBER ?= 0
GIT_SHA      := $(shell git rev-parse --short=8 HEAD)
PKG_VERSION  ?= $(VERSION)~dev+$(BUILD_NUMBER).g$(GIT_SHA)

SOURCE_DATE_EPOCH ?= $(shell git log -1 --format=%ct 2>/dev/null || date +%s)
export SOURCE_DATE_EPOCH

# Scripts
SCRIPTS       := $(wildcard scripts/*.sh scripts/provision-sriov/*.sh scripts/cdi/*.sh)
MAINT_SCRIPTS := packaging/postinst packaging/prerm packaging/postrm

# nfpm configuration
NFPM_VERSION := 2.49.0
NFPM_SHA256  := 2afaa5ffb5e3493402e31e7c67a5a1fb42133e3f66fc315ca0051934125561c7
NFPM_BIN     := build/nfpm/nfpm

.PHONY: help build-deps lint build-gpu-generator download-nfpm build-deb check-deb test-package test-container clean

help:
	@echo "Targets:"
	@echo "  build-deps           Install packages needed to build the package (run as root)"
	@echo "  lint                 shellcheck the scripts, checkbashisms the maintainer scripts"
	@echo "  build-gpu-generator  Build the Intel CDI GPU spec generator $(GPU_GENERATOR_TAG) (uses Docker)"
	@echo "  download-nfpm        Download nfpm $(NFPM_VERSION) into $(NFPM_BIN)"
	@echo "  build-deb            Build the .deb ($(PKG_VERSION)) into dist/ with nfpm"
	@echo "                       Release build: make build-deb PKG_VERSION=$(VERSION)"
	@echo "  check-deb            lintian-check the .deb in dist/"
	@echo "  test-package         Test of the .deb (run as root)"
	@echo "  test-container       Test of the .deb in a throwaway ubuntu24.04 container"
	@echo "  clean                Remove build/, dist/ and $(GPU_GENERATOR_BIN)"

build-deps:
	if [[ $$EUID -ne 0 ]]; then
		echo "ERROR: the build-deps target must be run as root" >&2
		exit 1
	fi
	apt-get update
	apt-get install -y curl ca-certificates lintian devscripts yq

lint:
	shellcheck -S warning $(SCRIPTS) $(MAINT_SCRIPTS) tests/*/*.sh
	checkbashisms $(MAINT_SCRIPTS)

build-gpu-generator:
	TAG="$(GPU_GENERATOR_TAG)" scripts/cdi/build-in-docker.sh

download-nfpm:
	rm -rf build/nfpm
	mkdir -p build/nfpm
	cd build/nfpm
	curl -fsSL -o nfpm.tar.gz https://github.com/goreleaser/nfpm/releases/download/v$(NFPM_VERSION)/nfpm_$(NFPM_VERSION)_Linux_x86_64.tar.gz
	echo "$(NFPM_SHA256)  nfpm.tar.gz" | sha256sum -c -
	tar -xzf nfpm.tar.gz nfpm
	rm nfpm.tar.gz

build-deb: build-gpu-generator download-nfpm
	# Clean up previous build artifacts
	rm -rf dist build/copyright build/changelog.yaml
	mkdir -p dist

	# Prepare changelog and copyright files
	sed "s/@GPU_GENERATOR_TAG@/$(GPU_GENERATOR_TAG)/" packaging/copyright.in > build/copyright
	yq -y --arg v "$(PKG_VERSION)" '.[0].semver = $$v' packaging/changelog.yaml > build/changelog.yaml

	# Build the Debian package using nfpm
	PKG_VERSION="$(PKG_VERSION)" $(NFPM_BIN) package \
		--packager deb \
		--config packaging/nfpm.yaml \
		--target dist/

check-deb:
	lintian \
		--fail-on error,warning \
		--suppress-tags dir-or-file-in-opt \
		--suppress-tags statically-linked-binary \
		--suppress-tags maintainer-script-calls-systemctl \
		dist/*.deb

test-package:
	if [[ $$EUID -ne 0 ]]; then
		echo "ERROR: the test-package target must be run as root" >&2
		exit 1
	fi
	tests/package/lifecycle.sh dist/*.deb

test-container:
	tests/container/run.sh dist/*.deb

clean:
	rm -rf build dist $(GPU_GENERATOR_BIN)
