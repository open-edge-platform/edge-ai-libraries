# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

SHELL := bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:
.DEFAULT_GOAL := help

PKG_NAME    := edge-power-tuning
ARCH        := amd64
VERSION     ?= 0.1.0
REVISION    ?= 1
DEB         := $(PKG_NAME)_$(VERSION)-$(REVISION)_$(ARCH).deb
INSTALL_DIR := /opt/intel/edge/power-tuning
STAGE       := build/stage
MAINTAINER  ?= Karol Puczynski <karol.puczynski@intel.com>

INTEL_LPMD_COMMIT ?= 9bf8b8de3ed11c301817814fef79b3161e6294b6
LPMD_SRC          := build/intel-lpmd
LPMD_ROOT         := build/lpmd-root
LPMD_BUILD_DEPS   := autoconf autoconf-archive automake libtool pkg-config gcc make git dpkg-dev \
	gtk-doc-tools libglib2.0-dev libdbus-1-dev libxml2-dev libnl-3-dev libnl-genl-3-dev \
	libsystemd-dev systemd-dev libupower-glib-dev
LPMD_BINS         := $(STAGE)/usr/sbin/intel_lpmd $(STAGE)/usr/bin/intel_lpmd_control $(STAGE)/usr/bin/intel_lpmd_focus_helper
SCRIPTS       := $(wildcard scripts/*.sh)
MAINT_SCRIPTS := packaging/postinst packaging/prerm packaging/postrm

.PHONY: help build-deps lint lpmd deb check-deb clean

help:
	@echo "Targets:"
	@echo "  build-deps     Install packages needed to build intel-lpmd (run as root)"
	@echo "  lint           shellcheck the scripts"
	@echo "  lpmd           Build intel-lpmd $(INTEL_LPMD_COMMIT) into $(LPMD_ROOT)"
	@echo "  deb            Build dist/$(DEB)"
	@echo "  check-deb      Inspect and lintian-check dist/$(DEB)"
	@echo "  clean          Remove build/ and dist/"

build-deps:
	if [[ $$EUID -ne 0 ]]; then
		echo "ERROR: the build-deps target must be run as root" >&2
		exit 1
	fi
	apt-get update
	apt-get install -y $(LPMD_BUILD_DEPS) lintian

lint:
	shellcheck -S warning $(SCRIPTS) $(MAINT_SCRIPTS)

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

deb: lpmd
	# Start from a clean staging tree
	rm -rf $(STAGE) dist
	mkdir -p $(STAGE)/DEBIAN $(STAGE)$(INSTALL_DIR)/scripts dist

	# Bundle intel-lpmd: strip binaries and keep one reproducible gzip per man page
	cp -a $(LPMD_ROOT)/. $(STAGE)/
	strip --strip-unneeded $(LPMD_BINS)
	if [[ -d "$(STAGE)/usr/share/man" ]]; then
		find $(STAGE)/usr/share/man -type f -name '*.gz' -delete
		find $(STAGE)/usr/share/man -type f -exec gzip -9n {} +
	fi

	# Toolset: scripts and agent skills
	install -m 0755 $(SCRIPTS) $(STAGE)$(INSTALL_DIR)/scripts/
	cp -r .agents $(STAGE)$(INSTALL_DIR)/

	# Maintainer scripts
	install -m 0755 $(MAINT_SCRIPTS) $(STAGE)/DEBIAN/

	# Debian docs: copyright and changelog
	mkdir -p $(STAGE)/usr/share/doc/$(PKG_NAME)
	install -m 0644 packaging/copyright $(STAGE)/usr/share/doc/$(PKG_NAME)/copyright
	printf '%s\n' \
		"$(PKG_NAME) ($(VERSION)-$(REVISION)) UNRELEASED; urgency=medium" \
		"" \
		"  * Power and thermal tuning toolset for Intel edge platforms." \
		"" \
		" -- $(MAINTAINER)  $$(date -R)" \
		| gzip -9n > $(STAGE)/usr/share/doc/$(PKG_NAME)/changelog.Debian.gz
	chmod 0644 $(STAGE)/usr/share/doc/$(PKG_NAME)/changelog.Debian.gz

	# Normalize modes
	find $(STAGE) -type d -exec chmod 0755 {} +
	find $(STAGE)$(INSTALL_DIR)/.agents -type f -exec chmod 0644 {} +

	# Files under /etc are configuration: keep local changes across upgrades
	(cd $(STAGE) && find etc -type f | sed 's|^|/|') > $(STAGE)/DEBIAN/conffiles

	# Runtime library dependencies of the bundled binaries 
	mkdir -p build/debian
	printf '%s\n' "Source: $(PKG_NAME)" "" "Package: $(PKG_NAME)" "Architecture: $(ARCH)" > build/debian/control
	SHLIBS=$$(cd build && dpkg-shlibdeps -O $(addprefix -e ../,$(LPMD_BINS)))
	SHLIBS=$${SHLIBS#shlibs:Depends=}

	# Package metadata
	printf '%s\n' \
		"Package: $(PKG_NAME)" \
		"Version: $(VERSION)-$(REVISION)" \
		"Maintainer: $(MAINTAINER)" \
		"Section: utils" \
		"Priority: optional" \
		"Architecture: $(ARCH)" \
		"Depends: thermald, dbus, $$SHLIBS" \
		"Recommends: stress-ng, linux-tools-generic, msr-tools" \
		"Provides: intel-lpmd" \
		"Conflicts: intel-lpmd" \
		"Replaces: intel-lpmd" \
		"Description: Power and thermal tuning toolset for Intel edge platforms" \
		" Scripts and agent skills to set power/thermal profiles, monitor and" \
		" stress the platform. Bundles intel-lpmd." \
		> $(STAGE)/DEBIAN/control

	# Build the package
	dpkg-deb --root-owner-group --build $(STAGE) dist/$(DEB)

check-deb:
	dpkg-deb --info dist/$(DEB)
	dpkg-deb --contents dist/$(DEB)

	lintian --suppress-tags dir-or-file-in-opt,maintainer-script-calls-systemctl,dbus-policy-in-etc,no-manual-page dist/$(DEB)

clean:
	rm -rf build dist

