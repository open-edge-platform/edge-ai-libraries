> **DEMO ONLY — NOT FOR PRODUCTION USE.** These materials are for
> demonstration/evaluation only; use synthetic data in isolated test environments,
> and do not connect to live business/payment systems or use real sensitive data.

# Debian packaging

`agentic-ai-sdv` ships as a single architecture-independent Debian package that
installs the whole stack tree under `/opt/intel/agentic-ai-sdv`.

The layout and build method mirror
`frameworks.edge.one-intel-edge.edge-node.bma.platform-telemetry-agent`: a
`3.0 (native)` source package, a `VERSION`-driven version stamp, a thin
`debian/rules` that delegates to `make install`, and `make package` as the one
build entry point.

## Build

```sh
make package
```

That target:

1. copies the working tree into `build/artifacts/package` (skipping `build/`
   and `logs/`),
2. `sed`s the literal token `VERSION` in `debian/changelog` to the real package
   version,
3. runs `debuild --preserve-env --preserve-envvar PATH -us -uc -b` there.

The result lands in `build/artifacts/agentic-ai-sdv_<version>_all.deb`.

Build-time requirements: `debhelper` (compat 12), `devscripts`, `fakeroot`,
`build-essential`. `lintian` runs automatically as part of `debuild`.

### Versioning

`VERSION` is the single source of truth. When it contains `dev`, the Makefile
appends the short commit SHA:

| `VERSION` | package version |
|---|---|
| `0.1.0-dev` | `0.1.0-dev-fe10ab6` |
| `0.1.0` | `0.1.0` |

`debian/changelog` is never hand-edited for a version bump — it holds the
literal string `VERSION` and is stamped at build time. Human-readable release
notes go in `CHANGELOG.md`.

### Other targets

| Target | Does |
|---|---|
| `make build` | Validates the payload is present and the entry points are executable. Run by `dh_auto_build`; there is nothing to compile. |
| `make lint` | `shellcheck -S warning` over `install.sh`, `benchmark.sh` and every stage `*.sh`. Not wired into the package build, so a clean checkout builds without shellcheck present. **Currently exits non-zero** — see below. |
| `make install` | Stages the payload into `$(DESTDIR)$(PREFIX)/agentic-ai-sdv`. Called by `debian/rules`. |
| `make package_test` | Installs the built `.deb`, checks the entry points and group exist, then purges. Needs `sudo`. |
| `make clean` | Empties `build/artifacts`. |

`make lint` currently reports ~19 pre-existing shellcheck warnings across 8
stage scripts (mostly `SC2034` unused variables, `SC2207` unsafe
array-from-command-substitution, `SC2044` `for` over `find`, and `SC2148` for
the shebang-less `06-demo-retailer/lib/stack-common.sh`, which is sourced
rather than executed). These are existing code issues, not packaging ones.
They are deliberately **not** suppressed and **not** gating the package build —
clean them up in the stage scripts, don't paper over them in the Makefile.
`SC1090`/`SC1091` (non-constant / unresolvable `source`) are excluded, since
the orchestrators legitimately source paths computed at run time.

## What the package installs

```
/opt/intel/agentic-ai-sdv/
├── install.sh                 0755   unified stage orchestrator
├── benchmark.sh               0755   Tier 0/1/2 benchmark driver
├── README.md CHANGELOG.md VERSION architecture-diagram.png
├── 01-host-installer/                host + GPU + podman prep, Hermes install
├── 02-local-inferencing/             vLLM / OVMS deploy scripts
├── 03-benchmarking/                  bench harness, fixtures, requirements.txt
├── 06-demo-retailer/                 EdgeMart compose stack, backend, frontend
└── logs/                             install.sh / benchmark.sh run logs

/etc/intel/agentic-ai-sdv/
├── hermes-pinned.version      conffile, symlinked into 01-host-installer/
├── deploy.conf                conffile, symlinked into 02-local-inferencing/
├── deploy-ovms.conf           conffile, symlinked into 02-local-inferencing/
└── hw-profiles.conf           conffile, symlinked into 02-local-inferencing/

/usr/bin/agentic-ai-sdv            exec wrapper -> install.sh
/usr/bin/agentic-ai-sdv-benchmark  exec wrapper -> benchmark.sh
```

Nothing is placed in `/var`, and **no systemd unit is shipped** — this is an
orchestrator you invoke, not a daemon. `apt install` does not start anything.

### Configuration

The four operator-editable files live in `/etc/intel/agentic-ai-sdv` and are
**dpkg conffiles**: edit them in place, and your changes survive package
upgrades instead of being silently overwritten (dpkg will prompt on conflict).
The in-tree paths the stage scripts expect are absolute symlinks back to them,
because those scripts source config by path relative to themselves — e.g.
`hermes-hybrid-setup.sh` does `. "$SCRIPT_DIR/hermes-pinned.version"`.

```sh
sudoedit /etc/intel/agentic-ai-sdv/deploy.conf              # add/switch a model
sudoedit /etc/intel/agentic-ai-sdv/hermes-pinned.version    # bump the Hermes pin
```

`debian/agentic-ai-sdv.install` places the real files; `CONF_FILES` in the
Makefile creates the symlinks. **Keep those two lists in sync** — adding to one
without the other leaves a dangling symlink or an unreachable conffile.

## Things a maintainer needs to know

### The tree must stay together, and it must be writable

`install.sh` and `benchmark.sh` both compute
`REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"` and derive every
stage directory from it. That is why the package installs one tree under `/opt`
rather than splitting binaries into `/usr/bin` and data into `/usr/share` —
splitting it would break path resolution.

For the same reason the `/usr/bin` entries are **`exec` wrapper scripts, not
symlinks**. Bash does not resolve `BASH_SOURCE` through a symlink: invoking a
symlinked `/usr/bin/agentic-ai-sdv` sets `REPO_ROOT` to `/usr/bin` and every
stage lookup fails with `/usr/bin/06-demo-retailer/lib/stack-common.sh: No such
file or directory`. The wrappers are three lines:

```sh
#!/bin/sh
# Generated by the agentic-ai-sdv Debian package - do not edit.
exec /opt/intel/agentic-ai-sdv/install.sh "$@"
```

If you ever change this back to a symlink, that bug returns silently.

The stack also writes back into its own tree at runtime:

| Path | Written by |
|---|---|
| `logs/` | both orchestrators, every run |
| `06-demo-retailer/.env` | created and `sed -i`'d in place with the Hermes API key, DB password and frontend port |
| `03-benchmarking/.venv/` | `benchmark.sh setup` (`python3 -m venv` + `pip install`) |
| `03-benchmarking/results.json`, `report.md`, `agent_results.json`, `runs/` | benchmark runs |
| `02-local-inferencing/ze_peer` + `ze_peer_{tar,extract}_*` | `check_p2p_support.sh` caches the binary beside itself and mktemps its extraction scratch there |
| `02-local-inferencing/llm-scaler-vllm.tar`, `openvino-model-server.tar` | `start.sh` / `start-ovms.sh` `docker load -i "$DIR/*.tar"` for the offline-image path |

`debian/postinst` therefore creates the `agentic-ai-sdv` **system group** and
makes `logs/`, `02-local-inferencing/`, `03-benchmarking/` and
`06-demo-retailer/` group-writable and setgid. `01-host-installer/` stays
root-owned — its only mutable input is `hermes-pinned.version`, now a conffile.

`chgrp` there uses `-Rh` so the conffile symlinks are retargeted rather than
their `/etc` referents; `chmod` never alters symlink modes, so the conffiles
keep their own permissions.

This mirrors the reference's `bm-agents` group, but note the difference:
the reference creates a `nologin` *service user* because it runs a daemon. This
stack is explicitly designed to run as a normal user — `install.sh` de-escalates
via `SUDO_USER` so Hermes/podman state does not land in root's home — so the
package creates a group for operators rather than a user for a service.

**After installing, add yourself to the group:**

```sh
sudo usermod -aG agentic-ai-sdv "$USER"
newgrp agentic-ai-sdv          # or log out and back in
agentic-ai-sdv doctor
```

Running `sudo agentic-ai-sdv` also works and is what `install.sh host setup`
needs anyway for system packages.

### Runtime state is not tracked by dpkg

`.venv/`, `.env`, `logs/` and benchmark results are created after install, so
`apt remove` leaves them behind. `debian/postrm` `rm -rf`s
`/opt/intel/agentic-ai-sdv` on **purge** only. Use `apt purge` for a clean
removal.

### Excludes matter

`make install` pipes the payload through `tar` with an exclude list
(`PAYLOAD_EXCLUDES` in the Makefile) so a developer's local `.venv`,
`node_modules`, build output and — importantly — a populated
`06-demo-retailer/.env` (which holds the Hermes API key and DB password) can
never be baked into a `.deb` built on a working machine. `.env.example` is
deliberately kept. **Extend that list when a new stage starts writing runtime
state into the tree.**

`debian/postinst`'s group-writable list and the Makefile's `STATE_DIRS` describe
the same set of directories; keep them in sync.

### Dependencies

```
Depends:    python3, python3-venv, curl, git, ca-certificates, nodejs, npm
Recommends: podman | docker.io
```

`bash` is intentionally absent — it is an Essential package, and depending on it
unversioned is a lintian error
(`depends-on-essential-package-without-using-version`).

**`nodejs` and `npm` are hard dependencies, not Recommends.** They are needed on
the *host*, not just inside the demo containers:
`06-demo-retailer/register-mcp-servers.sh` resolves `command -v node`, requires
`npm` beside it, and runs `npm install` in `06-demo-retailer/backend` to build
the MCP server's dependencies before registering them with the Hermes gateway.
It hard-fails without them. Nothing else on the host supplies Node either —
`01-host-installer`'s `PACKAGES` list installs `tmux`, `podman-compose` and
`tesseract-ocr`, but no Node — so unlike podman there is no other mechanism that
would provide it. The `node:20-alpine` in the backend/frontend Dockerfiles is
the *container's* Node and is unrelated.

That `npm install` is also why `06-demo-retailer/` must be group-writable: it
creates `backend/node_modules/` inside the installed tree.

A container runtime stays a Recommends because `01-host-installer` installs and
configures podman itself during `agentic-ai-sdv host setup`; a hard dependency
would fight that and prevent installing onto a bare host before provisioning.

Everything genuinely heavier (Intel GPU stack, oneAPI, Hermes itself, model
weights) is deliberately **not** a package dependency — those are fetched by the
stage scripts at run time.

### Lintian

`debian/agentic-ai-sdv.lintian-overrides` silences `dir-or-file-in-opt` for the
tree. Other tags reported at build time are informational and left visible on
purpose.

### Not carried over from the reference

The reference also ships an RPM path (`rpm/SPECS/*.spec`, `make tarball`,
`make rpm_package`), a `Jenkinsfile` with Intel SDL scan stages, AppArmor
profiles and `sudoers.d` drop-ins. None of those are here: there is no RPM
requirement yet, CI is GitHub Actions (`.github/workflows/trivy-scan.yml`), and
the AppArmor/sudoers work in the reference confines a long-running daemon,
which this package does not install.
