# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

SHELL := bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:
.DEFAULT_GOAL := help

# Staging tree packaged by nfpm
STAGE := build/stage

# Intel LPMD configuration
INTEL_LPMD_COMMIT ?= 9bf8b8de3ed11c301817814fef79b3161e6294b6
LPMD_SRC          := intel-lpmd
LPMD_BUILD_DEPS   := autoconf autoconf-archive automake libtool pkg-config gcc make git dpkg-dev \
	gtk-doc-tools libglib2.0-dev libdbus-1-dev libxml2-dev libnl-3-dev libnl-genl-3-dev \
	libsystemd-dev systemd-dev libupower-glib-dev

# Package version: derived from the first changelog entry
VERSION      := $(shell yq -r '.[0].semver' packaging/changelog.yaml)
BUILD_NUMBER ?= 0
GIT_SHA      := $(shell git rev-parse --short=8 HEAD)
PKG_VERSION  ?= $(VERSION)~dev+$(BUILD_NUMBER).g$(GIT_SHA)

SOURCE_DATE_EPOCH ?= $(shell git log -1 --format=%ct 2>/dev/null || date +%s)
export SOURCE_DATE_EPOCH

# Scripts
SCRIPTS       := $(wildcard scripts/*.sh)
MAINT_SCRIPTS := packaging/postinst packaging/prerm packaging/postrm

# nfpm configuration 
NFPM_VERSION := 2.49.0
NFPM_SHA256  := 2afaa5ffb5e3493402e31e7c67a5a1fb42133e3f66fc315ca0051934125561c7
NFPM_BIN     := build/nfpm/nfpm

.PHONY: help build-deps lint build-lpmd download-nfpm build-deb check-deb test-package test-container clean

help:
	@echo "Targets:"
	@echo "  build-deps     Install packages needed to build intel-lpmd (run as root)"
	@echo "  lint           shellcheck the scripts, checkbashisms the maintainer scripts"
	@echo "  build-lpmd     Build intel-lpmd $(INTEL_LPMD_COMMIT) in $(LPMD_SRC)/"
	@echo "  download-nfpm  Download nfpm $(NFPM_VERSION) into $(NFPM_BIN)"
	@echo "  build-deb      Build the .deb ($(PKG_VERSION)) into dist/ with nfpm"
	@echo "                 Release build: make build-deb PKG_VERSION=$(VERSION)"
	@echo "  check-deb      lintian-check the .deb in dist/"
	@echo "  test-package   Test of the .deb (run as root)"
	@echo "  test-container Test of the .deb in a throwaway ubuntu24.04 container"
	@echo "  clean          Remove build/, dist/ and $(LPMD_SRC)/"

build-deps:
	if [[ $$EUID -ne 0 ]]; then
		echo "ERROR: the build-deps target must be run as root" >&2
		exit 1
	fi
	apt-get update
	apt-get install -y $(LPMD_BUILD_DEPS) curl ca-certificates lintian devscripts yq

lint:
	shellcheck -S warning $(SCRIPTS) $(MAINT_SCRIPTS) tests/*/*.sh
	checkbashisms $(MAINT_SCRIPTS)

build-lpmd:
	rm -rf $(LPMD_SRC)
	git clone https://github.com/intel/intel-lpmd.git $(LPMD_SRC)
	git -C $(LPMD_SRC) checkout "$(INTEL_LPMD_COMMIT)" || { echo "ERROR: Failed to checkout intel-lpmd commit $(INTEL_LPMD_COMMIT)" >&2; exit 1; }
	ACTUAL_COMMIT=$$(git -C $(LPMD_SRC) rev-parse HEAD)
	if [[ "$$ACTUAL_COMMIT" != "$(INTEL_LPMD_COMMIT)" ]]; then
		echo "ERROR: intel-lpmd commit verification failed: expected $(INTEL_LPMD_COMMIT), got $$ACTUAL_COMMIT" >&2
		exit 1
	fi

	if [[ -z "$$(pkg-config --variable=systemdsystemunitdir systemd 2>/dev/null)" ]]; then
		echo "ERROR: pkg-config could not resolve systemd's systemdsystemunitdir (is systemd-dev installed?)." >&2
		exit 1
	fi

	cd $(LPMD_SRC)
	eval "$$(DEB_BUILD_MAINT_OPTIONS=hardening=+all dpkg-buildflags --export=sh)"
	LDFLAGS="$$LDFLAGS -s" ./autogen.sh --prefix=/usr --sysconfdir=/etc
	$(MAKE) -j"$$(nproc)"

download-nfpm:
	rm -rf build/nfpm
	mkdir -p build/nfpm
	cd build/nfpm
	curl -fsSL -o nfpm.tar.gz https://github.com/goreleaser/nfpm/releases/download/v$(NFPM_VERSION)/nfpm_$(NFPM_VERSION)_Linux_x86_64.tar.gz
	echo "$(NFPM_SHA256)  nfpm.tar.gz" | sha256sum -c -
	tar -xzf nfpm.tar.gz nfpm
	rm nfpm.tar.gz

build-deb: build-lpmd download-nfpm
	# Clean up previous build artifacts
	rm -rf $(STAGE) dist
	mkdir -p dist

	# Bundle intel-lpmd
	$(MAKE) -C $(LPMD_SRC) install DESTDIR="$(CURDIR)/$(STAGE)"

	# Compress man pages
	if [[ -d "$(STAGE)/usr/share/man" ]]; then
		find $(STAGE)/usr/share/man -type f -name '*.gz' -delete
		find $(STAGE)/usr/share/man -type f -exec gzip -9n {} +
	fi

	# Runtime library dependencies of the bundled binaries
	mkdir -p build/debian
	printf '%s\n' "Source: intel-edge-power-tuning" "" "Package: intel-edge-power-tuning" "Architecture: amd64" > build/debian/control
	LPMD_BINS=("$(CURDIR)/$(STAGE)"/usr/sbin/* "$(CURDIR)/$(STAGE)"/usr/bin/*)
	SHLIBS=$$(cd build && dpkg-shlibdeps -O "$${LPMD_BINS[@]/#/-e}")
	SHLIBS=$${SHLIBS#shlibs:Depends=}

	# Determine LPMD version
	LPMD_VERSION=$$(git -C $(LPMD_SRC) describe --tags --long --abbrev=8 | sed 's/^v//; s/-\([0-9]*\)-g/+git\1.g/')
	sed "s/@LPMD_COMMIT@/$(INTEL_LPMD_COMMIT)/" packaging/copyright.in > build/copyright
	sed '0,/^- semver: .*/s//- semver: $(PKG_VERSION)/' packaging/changelog.yaml > build/changelog.yaml

	# Build the Debian package using nfpm
	PKG_VERSION="$(PKG_VERSION)" LPMD_VERSION="$$LPMD_VERSION" SHLIBS="$$SHLIBS" \
		$(NFPM_BIN) package --packager deb --config packaging/nfpm.yaml --target dist/

check-deb:
	lintian --fail-on error,warning --suppress-tags dir-or-file-in-opt,maintainer-script-calls-systemctl,no-manual-page,groff-message dist/*.deb

test-package:
	if [[ $$EUID -ne 0 ]]; then
		echo "ERROR: the test-package target must be run as root" >&2
		exit 1
	fi
	tests/package/lifecycle.sh dist/*.deb

test-container:
	tests/container/run.sh dist/*.deb

clean:
	rm -rf build dist $(LPMD_SRC)

