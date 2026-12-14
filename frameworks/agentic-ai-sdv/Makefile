# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: LicenseRef-Intel

# Assigned with := rather than ?= so a stray NAME/PREFIX in the environment
# cannot rename the package; `make NAME=... ` on the command line still wins.
NAME := agentic-ai-sdv
BUILD_DIR := build/artifacts
PACKAGE_BUILD_DIR := $(BUILD_DIR)/package
PREFIX := /opt/intel
INSTALL_ROOT = $(DESTDIR)$(PREFIX)/$(NAME)
SDV_GROUP := agentic-ai-sdv

VERSION := $(shell cat VERSION)
COMMIT := $(shell git rev-parse --short HEAD 2>/dev/null || echo unknown)
ifneq (,$(findstring dev,$(VERSION)))
	PKG_VERSION = $(VERSION)-$(COMMIT)
else
	PKG_VERSION = $(VERSION)
endif

# Stage directories shipped verbatim into the install root. install.sh derives
# all of these from its own location, so they must stay together as one tree.
PAYLOAD_DIRS := 01-host-installer 02-local-inferencing 03-benchmarking 06-demo-retailer

# Top-level entry points, installed executable.
PAYLOAD_BINS := install.sh benchmark.sh

# Documentation and metadata shipped alongside the tree.
PAYLOAD_DOCS := README.md CHANGELOG.md VERSION architecture-diagram.png

# Subtrees the orchestrators write to at runtime; debian/postinst hands these
# to $(SDV_GROUP). Keep in sync with debian/postinst.
#
# 02-local-inferencing is here because check_p2p_support.sh caches the ze_peer
# binary next to itself and mktemps its extraction scratch there, and
# start.sh/start-ovms.sh `docker load -i $DIR/*.tar` for the offline-image
# path. 01-host-installer needs no write access -- its only mutable input is
# hermes-pinned.version, which is now a conffile under $(CONF_DIR).
STATE_DIRS := logs 02-local-inferencing 03-benchmarking 06-demo-retailer

# Operator-editable configuration. These ship to $(CONF_DIR) so debhelper
# registers them as dpkg conffiles -- edits survive package upgrades instead of
# being silently overwritten -- and are symlinked back into the tree, since the
# stage scripts source them by path relative to themselves. Placement into
# $(CONF_DIR) is done by debian/agentic-ai-sdv.install; this list only drives
# the symlinks. Keep the two in sync.
CONF_DIR := /etc/intel/agentic-ai-sdv
CONF_FILES := \
	01-host-installer/hermes-pinned.version \
	02-local-inferencing/deploy.conf \
	02-local-inferencing/deploy-ovms.conf \
	02-local-inferencing/deploy-sglang.conf \
	02-local-inferencing/hw-profiles.conf

# Developer-local runtime state that must never end up inside the .deb: venvs,
# node_modules, populated .env files (they hold the Hermes key and DB
# password), build output and per-run benchmark results.
PAYLOAD_EXCLUDES := \
	--exclude-vcs \
	--exclude=.venv \
	--exclude=node_modules \
	--exclude=.angular \
	--exclude=__pycache__ \
	--exclude=.claude \
	--exclude=.cursor \
	--exclude=.env \
	--exclude=.gitignore \
	--exclude=dist \
	--exclude=build \
	--exclude=logs \
	--exclude=runs \
	--exclude=results.json \
	--exclude=report.md \
	--exclude=agent_results.json \
	--exclude=agent_report.md \
	--exclude=agent_bench.yaml \
	--exclude=multi_model_bench.yaml \
	--exclude=*.pyc \
	--exclude=*.log \
	--exclude=*.tar

.PHONY: all build clean help install lint list package package_test

all: build lint
	@# Help: runs build and lint targets

clean:
	@# Help: deletes build directory
	rm -rf $(BUILD_DIR)/*

build:
	@# Help: validates that the shippable payload is present and executable
	@echo "---MAKEFILE BUILD---"
	@set -e; for d in $(PAYLOAD_DIRS); do \
		[ -d "$$d" ] || { echo "missing payload directory: $$d" >&2; exit 1; }; \
	done
	@set -e; for f in $(PAYLOAD_BINS); do \
		[ -x "$$f" ] || { echo "entry point not executable: $$f" >&2; exit 1; }; \
	done
	@set -e; for f in $(PAYLOAD_DOCS); do \
		[ -f "$$f" ] || { echo "missing payload file: $$f" >&2; exit 1; }; \
	done
	@echo "payload OK: $(NAME) $(PKG_VERSION)"
	@echo "---END MAKEFILE BUILD---"

lint:
	@# Help: shellcheck over the orchestrators and stage scripts
	@if ! command -v shellcheck >/dev/null 2>&1; then \
		echo "shellcheck not installed; skipping lint" >&2; \
	else \
		set -x; \
		shellcheck -S warning -e SC1090,SC1091 \
			$(PAYLOAD_BINS) \
			$(shell find $(PAYLOAD_DIRS) -name '*.sh' -type f 2>/dev/null | sort); \
	fi

install:
	@# Help: stages the payload into $(DESTDIR)$(PREFIX)/$(NAME)
	install -d $(INSTALL_ROOT)
	tar -cf - $(PAYLOAD_EXCLUDES) $(PAYLOAD_DIRS) | tar -xf - -C $(INSTALL_ROOT)
	install -m 0755 $(PAYLOAD_BINS) $(INSTALL_ROOT)/
	install -m 0644 $(PAYLOAD_DOCS) $(INSTALL_ROOT)/
	install -d $(INSTALL_ROOT)/logs
	# Replace the in-tree config copies with symlinks to the conffiles in
	# $(CONF_DIR). debian/agentic-ai-sdv.install puts the real files there;
	# the stage scripts source them by path relative to themselves, so the
	# symlink keeps that working while leaving one editable copy on disk.
	@set -e; for f in $(CONF_FILES); do \
		echo "ln -sf $(CONF_DIR)/$$(basename $$f) $(INSTALL_ROOT)/$$f"; \
		ln -sf "$(CONF_DIR)/$$(basename $$f)" "$(INSTALL_ROOT)/$$f"; \
	done
	# Media/data fixtures should not carry an execute bit
	find $(INSTALL_ROOT) -type f \
		\( -name '*.mp4' -o -name '*.png' -o -name '*.pdf' -o -name '*.csv' \) \
		-exec chmod 0644 {} +
	# Wrappers, not symlinks: install.sh/benchmark.sh derive every stage
	# directory from $$BASH_SOURCE, which bash does NOT resolve through a
	# symlink. A symlinked /usr/bin entry would set REPO_ROOT to /usr/bin and
	# break every path lookup, so exec the real location instead.
	install -d $(DESTDIR)/usr/bin
	printf '%s\n' '#!/bin/sh' \
		'# Generated by the $(NAME) Debian package - do not edit.' \
		'exec $(PREFIX)/$(NAME)/install.sh "$$@"' \
		> $(DESTDIR)/usr/bin/$(NAME)
	printf '%s\n' '#!/bin/sh' \
		'# Generated by the $(NAME) Debian package - do not edit.' \
		'exec $(PREFIX)/$(NAME)/benchmark.sh "$$@"' \
		> $(DESTDIR)/usr/bin/$(NAME)-benchmark
	chmod 0755 $(DESTDIR)/usr/bin/$(NAME) $(DESTDIR)/usr/bin/$(NAME)-benchmark

package:
	@# Help: builds the Debian package into $(BUILD_DIR)
	mkdir -p $(PACKAGE_BUILD_DIR)
	cp -r $(shell ls . | grep -v -e '^build$$' -e '^logs$$') $(PACKAGE_BUILD_DIR)
	cp -r .reuse $(PACKAGE_BUILD_DIR)
	sed -i "s#VERSION#$(PKG_VERSION)#" $(PACKAGE_BUILD_DIR)/debian/changelog
	cd $(PACKAGE_BUILD_DIR); debuild --preserve-env --preserve-envvar PATH -us -uc -b

package_test:
	@# Help: installs the built package, smoke tests it, then purges it
	sudo apt-get install -y ./$(BUILD_DIR)/$(NAME)_$(PKG_VERSION)_all.deb
	test -x /opt/intel/$(NAME)/install.sh
	getent group $(SDV_GROUP)
	agentic-ai-sdv --help
	agentic-ai-sdv-benchmark --help
	sudo apt-get purge -y $(NAME)

list: help
	@# Help: displays make targets

help:
	@printf "%-20s %s\n" "Target" "Description"
	@printf "%-20s %s\n" "------" "-----------"
	@make -pqR : 2>/dev/null \
		| awk -v RS= -F: '/^# File/,/^# Finished Make data base/ {if ($$1 !~ "^[#.]") {print $$1}}' \
		| sort \
		| egrep -v -e '^[^[:alnum:]]' -e '^$@$$' \
		| xargs -I _ sh -c 'printf "%-20s " _; make _ -nB | (grep -i "^# Help:" || echo "") | tail -1 | sed "s/^# Help: //g"'
