# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

SHELL := bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:
.DEFAULT_GOAL := help

# Package metadata
PKG_NAME    := edge-power-tuning
ARCH        := amd64
VERSION     ?= 0.1.0
REVISION    ?= 1
DEB         := $(PKG_NAME)_$(VERSION)-$(REVISION)_$(ARCH).deb
INSTALL_DIR := /opt/intel/edge/power-tuning
STAGE       := build/stage
MAINTAINER  ?= Karol Puczynski <karol.puczynski@intel.com>

# Intel LPMD configuration
INTEL_LPMD_COMMIT ?= 9bf8b8de3ed11c301817814fef79b3161e6294b6
LPMD_SRC          := build/intel-lpmd
LPMD_ROOT         := build/lpmd-root
LPMD_BUILD_DEPS   := autoconf autoconf-archive automake libtool pkg-config gcc make git dpkg-dev \
	gtk-doc-tools libglib2.0-dev libdbus-1-dev libxml2-dev libnl-3-dev libnl-genl-3-dev \
	libsystemd-dev systemd-dev libupower-glib-dev
LPMD_BINS         := $(STAGE)/usr/sbin/intel_lpmd $(STAGE)/usr/bin/intel_lpmd_control $(STAGE)/usr/bin/intel_lpmd_focus_helper

# Scripts
SCRIPTS       := $(wildcard scripts/*.sh)
MAINT_SCRIPTS := packaging/postinst packaging/prerm packaging/postrm

# nfpm configuration 
NFPM_VERSION := 2.49.0
NFPM_SHA256  := 2afaa5ffb5e3493402e31e7c67a5a1fb42133e3f66fc315ca0051934125561c7
NFPM_BIN     := build/nfpm/nfpm
NFPM_CFG     := build/nfpm.yaml

.PHONY: help build-deps lint lpmd deb check-deb clean

help:
	@echo "Targets:"
	@echo "  build-deps     Install packages needed to build intel-lpmd (run as root)"
	@echo "  lint           shellcheck the scripts"
	@echo "  lpmd           Build intel-lpmd $(INTEL_LPMD_COMMIT) into $(LPMD_ROOT)"
	@echo "  deb            Build dist/$(DEB) with nfpm $(NFPM_VERSION)"
	@echo "  check-deb      Inspect and lintian-check dist/$(DEB)"
	@echo "  clean          Remove build/ and dist/"

build-deps:
	if [[ $$EUID -ne 0 ]]; then
		echo "ERROR: the build-deps target must be run as root" >&2
		exit 1
	fi
	apt-get update
	apt-get install -y $(LPMD_BUILD_DEPS) curl ca-certificates lintian

lint:
	@shellcheck -S warning $(SCRIPTS) $(MAINT_SCRIPTS)

lpmd:
	rm -rf $(LPMD_SRC) $(LPMD_ROOT)
	mkdir -p build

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
	./autogen.sh --prefix=/usr --sysconfdir=/etc
	make -j"$$(nproc)"
	make install DESTDIR="$(CURDIR)/$(LPMD_ROOT)"

$(NFPM_BIN):
	rm -rf build/nfpm
	mkdir -p build/nfpm
	cd build/nfpm
	curl -fsSL -o nfpm.tar.gz https://github.com/goreleaser/nfpm/releases/download/v$(NFPM_VERSION)/nfpm_$(NFPM_VERSION)_Linux_x86_64.tar.gz
	echo "$(NFPM_SHA256)  nfpm.tar.gz" | sha256sum -c -
	tar -xzf nfpm.tar.gz nfpm
	rm nfpm.tar.gz

deb: lpmd $(NFPM_BIN)
	# Start from a clean staging tree
	rm -rf $(STAGE) dist
	mkdir -p $(STAGE)$(INSTALL_DIR) dist

	# Bundle intel-lpmd
	cp -a $(LPMD_ROOT)/. $(STAGE)/
	strip --strip-unneeded $(LPMD_BINS)
	if [[ -d "$(STAGE)/usr/share/man" ]]; then
		find $(STAGE)/usr/share/man -type f -name '*.gz' -delete
		find $(STAGE)/usr/share/man -type f -exec gzip -9n {} +
	fi

	# Agent skills 
	cp -r .agents $(STAGE)$(INSTALL_DIR)/

	# Debian changelog
	mkdir -p $(STAGE)/usr/share/doc/$(PKG_NAME)
	printf '%s\n' \
		"$(PKG_NAME) ($(VERSION)-$(REVISION)) UNRELEASED; urgency=medium" \
		"" \
		"  * Power and thermal tuning toolset for Intel edge platforms." \
		"" \
		" -- $(MAINTAINER)  $$(date -R)" \
		| gzip -9n > $(STAGE)/usr/share/doc/$(PKG_NAME)/changelog.Debian.gz

	# Runtime library dependencies of the bundled binaries
	mkdir -p build/debian
	printf '%s\n' "Source: $(PKG_NAME)" "" "Package: $(PKG_NAME)" "Architecture: $(ARCH)" > build/debian/control
	SHLIBS=$$(cd build && dpkg-shlibdeps -O $(addprefix -e ../,$(LPMD_BINS)))
	SHLIBS=$${SHLIBS#shlibs:Depends=}

	# Render the nfpm config; files under /etc are configuration (kept across upgrades)
	{
		cat packaging/nfpm.yaml
		(cd $(STAGE) && find etc -type f | sort) | while read -r f; do
			printf '  - src: $(STAGE)/%s\n    dst: /%s\n    type: config|noreplace\n' "$$f" "$$f"
		done
	} > $(NFPM_CFG)

	# Build the package
	ARCH="$(ARCH)" VERSION="$(VERSION)" REVISION="$(REVISION)" MAINTAINER="$(MAINTAINER)" SHLIBS="$$SHLIBS" \
		$(NFPM_BIN) package --packager deb --config $(NFPM_CFG) --target dist/$(DEB)

check-deb:
	dpkg-deb --info dist/$(DEB)
	dpkg-deb --contents dist/$(DEB)

	lintian --suppress-tags dir-or-file-in-opt,maintainer-script-calls-systemctl,dbus-policy-in-etc,no-manual-page dist/$(DEB)

clean:
	rm -rf build dist

