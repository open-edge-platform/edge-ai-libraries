<!--hide_directive
```{eval-rst}
.. meta::
   :description: Install an agent harness on Intel hardware with the Agent Harness Installer, wire it to a local OpenAI-compatible inference endpoint, and choose a model source.
   :keywords: Agent Harness Installer, install.sh, OpenClaw, Deep Agents Code, Hermes, OpenVINO Model Server, Inference Router, model sources
```
hide_directive-->

<!--
  Copyright (C) 2026 Intel Corporation
  SPDX-License-Identifier: Apache-2.0
-->

# Get Started

## Prerequisites

`./install.sh` automatically runs `./startup.sh` first, which
installs/verifies `curl`/`git`, Docker, Node.js/npm (via `nvm`), and Python
(venv + PyYAML) — there is only one script to run. `startup.sh` is idempotent
(safe to re-run; skips whatever is already present) and can also be run on
its own if you want finer-grained control (`--skip-base`, `--skip-docker`,
`--skip-nodejs`, `--skip-python`) or want to pre-provision a host before
installing anything:

```bash
./startup.sh --help
```

Notes on what it does with Docker:

- If `HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY` (either case) are set, it also
  writes them into the Docker daemon's own systemd configuration
  (`/etc/systemd/system/docker.service.d/http-proxy.conf`, root-only) so the
  daemon can pull images through the proxy, and restarts the daemon when that
  changes. This needs sudo; without it the step is skipped with a warning.
- Before installing anything, it rejects an `HTTP_PROXY`, `HTTPS_PROXY` or
  `ALL_PROXY` value (either case) that contains a quote, whitespace or a
  control character, for example a stray trailing `"`. Such a value is
  forwarded into the containers, and agent HTTP clients refuse to start with
  it. The error names the variable, never its value.
- If it just added your user to the `docker` group, it restarts itself under
  that group automatically, so no new terminal is needed. Only if that cannot
  be done (`sg` and `sudo` both unavailable) does it exit with code `2` and
  ask you to open a new terminal (or run `newgrp docker`) and re-run.

## What It Does

> [!NOTE]
> **Models are downloaded by the installer.** You do not download or place a
> model beforehand: `--model` makes the installer fetch it into
> `~/.agent-harness-install/models` and register it with OpenVINO™ Model Server (OVMS). The
> model download size is large, and `./uninstall.sh` deletes the models by default; pass
> `--keep-models` to retain the models and avoid re-downloading them on the
> next install (see [Uninstall](./get-started/uninstall.md)).

1. **Host prep** — runs `startup.sh` (curl/git, Docker, Node.js, Python),
   then an Intel GPU check (PCI vendor `8086`, `i915`/`xe` driver,
   `/dev/dri` render nodes, Level-Zero/OpenCL compute runtime readiness —
   assumed already provisioned, e.g., via an Edge Pack, not installed by this
   step). Host users and groups are not modified: containers get render-node
   access through `--device` and `--group-add`.
2. **Inference backend** — requires a model: pass `--model` (the installer
   prompts for it on a terminal and fails otherwise, unless a model is already
   exported from an earlier run). Starts OpenVINO™ Model Server (Docker, GPU
   passthrough) and fetches that model from its hub
   (see [Model sources](#model-sources)). By default a Hugging Face id such
   as `org/name` is converted to OpenVINO™ IR via OVMS's own "-py" Docker image
   in `--pull` mode — unlike plain `optimum-cli`, that also generates the
   MediaPipe graph OVMS's `/v3/chat/completions` endpoint needs. Pre-converted
   `OpenVINO/*` models are only downloaded, by the same OVMS image that serves
   them. For gated
   Hugging Face models, export `HF_TOKEN` first. Set
   `HARNESS_OVMS_EXPORTER=export-model-py` or `=hf-snapshot` (a plain
   download, no conversion, for Hugging Face repositories already published as ready-to-serve
   OpenVINO™ IR) for alternate exporters (see
   [Known limitations](known-limitations.md)). Always also starts the
   **Inference Router** (IR) — every inference request goes through it. The
   router is the published `intel/inference-router` image, pulled once
   (set `HARNESS_IR_BUILD_FROM_SOURCE=1` to build it from a pinned commit of
   `microservices/inference-router` in `open-edge-platform/edge-ai-libraries`
   instead). By default IR's one configured provider is the local OVMS. Set
   `HARNESS_LLM_ROUTER_ENDPOINT` (and, if it needs one,
   `HARNESS_LLM_ROUTER_API_KEY`) to point IR at an existing external
   OpenAI-compatible endpoint instead; OVMS is then not started, and
   `--model` names the model that endpoint serves.
3. **Agent install** — installs the selected agent harness via its own official
   installer/package (`openclaw`, `dcode`, or Hermes's installer), wired to
   the Inference Router's endpoint.
4. **Onboarding** — wires the installed agent to that endpoint and checks it:
   - **OpenClaw:** registers the endpoint as a custom `ovms` model provider
     (`openclaw config set models.providers.ovms …`), sets it as the default
     model, and runs a smoke test. If `openclaw config set` fails (e.g., its
     Gateway daemon is running), it prints the exact manual command instead.
   - **Deep Agents Code (`dcode`):** writes its provider configuration and runs a
     smoke test; the smoke test is reported as failed if dcode prints an
     error, even when it exits 0.
   - **Hermes:** prints the endpoint and where to point a provider in its
     own configuration (`~/.hermes/config.yaml`); there is no automated smoke test.
     If Hermes already points at this endpoint with a different model name
     than the one served, it warns and prints the
     `hermes config set model.default <name>` fix.

Published ports (OVMS and the Router) bind to loopback
(`127.0.0.1`) by default, so nothing is reachable from other machines unless
you opt in with `HARNESS_ADVERTISED_HOST` (or the prompt that sets it) or
`HARNESS_BIND_HOST`.

## Usage

```bash
./install.sh --harness openclaw --model <org/name>
```

For example, with a small Hugging Face model (any supported model works):

```bash
./install.sh --harness openclaw --model Qwen/Qwen2.5-0.5B-Instruct
```

The model is served under its name without the organization prefix, so the
command above serves `Qwen2.5-0.5B-Instruct`. The Inference Router matches
model names exactly: a client that requests `Qwen/Qwen2.5-0.5B-Instruct` gets
`Unknown model`. The installer prints the served name after the install, and
`curl http://<host>:8010/v1/models` (default port) lists it.

```bash
./install.sh --harness deepagents-code --model <org/name> --non-interactive
```

Or configure via environment variables:

```bash
export HARNESS_AGENT=openclaw
export HARNESS_HF_MODEL=<org/name>
./install.sh --non-interactive
```

For example:

```bash
export HARNESS_AGENT=openclaw
export HARNESS_HF_MODEL=Qwen/Qwen2.5-0.5B-Instruct
./install.sh --non-interactive
```

Options: `--non-interactive`, `--skip-gpu-check`, `--harness <name>`,
`--model <model-name>`, `--model-hub <hub>`, `--model-config <json>`,
`--model-revision <rev>`, `--model-type <type>`,
`--model-precision <int4|int8|fp16|fp32>`, `--model-device <device>`; run
`./install.sh --help` for the full list of options and environment variables.

### Reinstalling

Running `./install.sh` again skips work that is already done:

- **Agents:** OpenClaw, Deep Agents Code (dcode) and Hermes are not
  reinstalled when the pinned version is already present.
- **Inference services:** OVMS and the Inference Router are kept when the
  container is running and its configuration (image, ports, GPU/proxy
  settings, model files) is unchanged. The Router is also recreated when OVMS
  is recreated or its health check fails.
- **Changes:** a different model, port, image or exported model file recreates
  only the affected container. With `--model`, OVMS is started once rather
  than twice.

To bypass these checks for Hermes, dcode and the inference containers, set
`HARNESS_FORCE_REINSTALL=1` (OpenClaw is only reinstalled when its version is
below the pin):

```bash
HARNESS_FORCE_REINSTALL=1 ./install.sh --harness hermes --model <org/name>
```

### Tool calls

Agents that call tools need OVMS to parse the model's tool-call output into
OpenAI-style `tool_calls`. OVMS 2026.3 and later detect the right parser from
the model's chat template at startup, so nothing needs to be set for
recognised model families; the OVMS log shows which one it chose:

```bash
docker logs agent-harness-install-ovms 2>&1 | grep -i parser
# ... Auto-detected tool_parser: hermes3
```

The default `HARNESS_OVMS_IMAGE` is such a release. An older image has no
auto-detection and returns tool calls as plain text. Passing `--tool_parser`
through `HARNESS_OVMS_EXTRA_ARGS` is rejected: OVMS does not accept it when
started from `--config_path`, and the container would crash-loop.

## Deployment Profiles

A profile is a saved set of install choices that can be reused on any number
of hosts. Pass it with `--config`; `uninstall.sh` accepts the same option so
custom container names, ports and paths still match:

```bash
./install.sh --config fleet.profile --non-interactive
./uninstall.sh --config fleet.profile --yes
```

A profile is plain `KEY=VALUE` lines, led by `version=1`, using the
environment variable names listed by `./install.sh --help`:

```text
version=1
# Base profile shared by every host
HARNESS_AGENT=hermes
HARNESS_HF_MODEL=Qwen/Qwen3-8B
HARNESS_MODEL_PRECISION=int4
HARNESS_OVMS_EXTRA_ARGS="--log_level DEBUG"
```

- `--config` can be repeated. A later file wins over an earlier one, so a
  per-host override file can follow the base profile; an empty value
  (`HARNESS_ADVERTISED_HOST=`) removes a key set earlier.
- Precedence is command-line flag, then environment variable, then profile,
  then the built-in default.
- `./install.sh --config fleet.profile --print-config` shows what would be
  applied and from which file, without installing anything.
- Files are parsed as data, never sourced: values are literal (no `$` or
  backticks), values with spaces must be quoted, and unknown keys, duplicate
  keys and malformed lines are rejected. A profile must be a regular file, not
  a symlink, not world-writable, owned by you or root, and under 64 KiB.
- Secrets (tokens, API keys, credentials in URLs), installer-source overrides
  and the `*_ALLOW_UNVERIFIED_*` switches are not accepted. Keep them in the
  environment.

### Web UI

`./install.sh ui` starts a local web page that builds a base profile and
per-host override files, shows what the installer would apply, runs install,
status or uninstall on this machine, and exports the files as a zip. It needs
`python3` only. The intent and boundaries of the UI are described in the
[design notes](get-started/deployment-ui-notes.md).

```bash
./install.sh ui [--port <n>] [--no-browser]
```

- The server listens on `127.0.0.1` only. Open the single-use link it prints;
  to reach it from another machine, forward the port first
  (`ssh -L <port>:127.0.0.1:<port> <user>@<host>`).
- The UI writes private profile files and starts the installer with
  `--config`; it never builds a shell command line. One run at a time; Stop
  ends the run's process group.
- A run needs passwordless `sudo`, or run `sudo -v` in the terminal first.
  Secrets are not stored in profiles, and environment variables still override
  them, as with `--config`.
- To install many hosts, download the zip, copy `base.profile` and
  `hosts/<name>.profile` to each host, and run
  `./install.sh --config base.profile --config <name>.profile --non-interactive`.

### Observability in a profile

A full install can switch telemetry on at its end, so a fleet comes up with it
already running. These keys apply to `./install.sh` without a subcommand:

```text
HARNESS_OBS_ENABLE=1
HARNESS_OBS_TARGET=all
HARNESS_OBS_BACKEND=jaeger
HARNESS_OBS_CONTENT=off
```

- `HARNESS_OBS_ENABLE=1` runs `./install.sh observability enable` after the
  agent is installed. `HARNESS_OBS_TARGET` (default `all`), `HARNESS_OBS_BACKEND`,
  `HARNESS_OBS_ENDPOINT` and `HARNESS_OBS_CONTENT` map to the `--target`,
  `--backend`, `--endpoint` and `--content` options and are refused without
  `HARNESS_OBS_ENABLE=1`.
- Combinations the command would refuse are caught before anything is
  installed: an endpoint without `HARNESS_OBS_BACKEND=jaeger`, harness options
  with `HARNESS_OBS_TARGET=router`, the harness target with dcode, and a Jaeger
  preview with OpenClaw.
- If enabling fails, the install has already finished; the error prints the
  `observability enable` command to retry.
- The UI shows these keys in its Observability group.

### Rolling out to many hosts

Keep what every host shares in one base profile and what differs in one small
override file per host (or per group of hosts). The `examples/profiles`
directory has a working set:

```text
examples/profiles/
├── base.profile                  # agent, model, observability
└── hosts/
    ├── edge-small.profile        # smaller model, LAN address
    └── edge-openclaw.profile     # OpenClaw instead of Hermes, local-store telemetry
```

The Web UI produces the same layout in its zip export. To roll it out:

1. Check what a host would get, on any machine, before installing anything.
   Nothing is installed, and format errors in either file are reported here:

   ```bash
   ./install.sh --config base.profile --config hosts/edge-small.profile --print-config
   ```

2. Copy the profiles to each host and install there. Each host runs its own
   installer, so list the hosts explicitly rather than looping over a pattern:

   ```bash
   scp base.profile hosts/edge-small.profile <user>@<host>:
   ssh <user>@<host> './install.sh --config base.profile --config edge-small.profile --non-interactive'
   ```

   Without a checkout on the host, use the
   [standalone bootstrap](get-started/run-without-a-checkout.md) and pass the
   same options after `bash -s --`.

3. Check each host with `./install.sh status`.

4. Remove a host with the same files, so custom names, ports and paths match:

   ```bash
   ./uninstall.sh --config base.profile --config edge-small.profile --yes
   ```

- Order matters: the later file wins, so put the override last. Setting a key
  to an empty value in an override removes it, as `HARNESS_OBS_BACKEND=` does in
  `edge-openclaw.profile`.
- Profiles never hold secrets. Set `HF_TOKEN` and similar variables in each
  host's environment; they also override a profile value.
- Profile errors are found on each host before it installs anything, so a
  mistake in one host's file does not affect the others. Re-running on a host
  that already has a deployment updates it, and uninstall removes the
  installer's containers and data, so check the host list first.

## Observability

`observability` turns telemetry on or off for the Inference Router and the
harness, and shows their state:

```bash
./install.sh observability enable [--backend sqlite|jaeger] [--endpoint <url>] [--content off|preview|full]
./install.sh observability disable [--clean | --keep-jaeger]
./install.sh observability show
```

| Verb | Arguments | What it controls |
| --- | --- | --- |
| `enable` | `--backend`, `--endpoint`, `--content` | How telemetry is collected (`--content`), and where it is stored or visualized (`--backend`, `--endpoint`) |
| `disable` | `--clean`, `--keep-jaeger` | Stops collection. `--clean` also deletes the collected data; `--keep-jaeger` leaves the managed Jaeger and its traces running |
| `show` | None | A CLI summary of what was collected, and the Jaeger UI address when Jaeger is the backend (Jaeger is the full trace view) |

- The Inference Router telemetry backend switches to a JSONL file
  (`ir_metrics.jsonl` in the router workspace), restarts the router, and
  `show` reads `/v1/metrics`. `disable` reverts to the in-memory backend.
  The restart interrupts any request in flight, so run these between agent
  sessions, not during one.
  The setting persists across model changes. The file is group-writable
  (mode 664): the router container runs as another uid, so the installer starts
  it with `--group-add <your primary group id>` instead of making the file
  world-writable. It holds counters and latencies, not prompt text. When the
  account's primary group is root (gid 0) there is no private group to share,
  so `enable` fails instead of silently making the file world-writable; set
  `HARNESS_IR_TELEMETRY_FILE_MODE=666` to accept that. Rootless
  Docker and user-namespace remapping do not map group ids that way
  (`observability enable` warns when it detects them); set
  `HARNESS_IR_TELEMETRY_FILE_MODE=666` there. A router container created by an
  earlier installer version lacks that group: re-run `./install.sh` once to
  recreate it before enabling. The choice is saved only after the file is
  ready, so a failed `enable` leaves the previous setting in place.
- `harness` (the installed agent: Hermes or OpenClaw; host
  runtime): turns on the agent's own OpenTelemetry exporter, see
  [Harness agents](#harness-agents). For a fresh setup, the
  backend defaults to `sqlite`, which keeps records in the local store only;
  `jaeger` exports OTLP traces to a Jaeger
  all-in-one container managed by the installer (loopback only), or to your
  own Jaeger at `--endpoint` when given. `--content` controls
  prompt/response capture and defaults to `off`. `disable` turns the exporter
  off and removes the managed config and any managed Jaeger. If the exporter
  cannot be turned off (the agent CLI missing from `PATH`, or its command
  fails), `disable` fails and changes nothing, so the state never claims
  collection is off while it is on.
- The managed Jaeger container carries the label
  `io.agent-harness-install.managed-by=metrics-jaeger`. A container with the
  same name but without that label is never reused or removed (`enable` and
  `disable` refuse; uninstall leaves it with a warning), and an owned one is
  reused only while it publishes exactly `127.0.0.1:<UI port>` and
  `127.0.0.1:<OTLP port>`. A container created by an earlier unreleased build
  has no label: remove it with `docker rm -f agent-harness-install-jaeger`
  (or your `HARNESS_JAEGER_CONTAINER` name) first.
- An unsupported harness is skipped with a notice. Everything that can be
  checked in advance (Hermes CLI, Jaeger
  ownership and ports, the Router file settings and container) is checked
  before telemetry settings are changed. If the harness still fails during
  enable, the Router change made by that command is reverted.
- Re-running `enable` keeps the saved harness `--backend`, `--endpoint` and
  `--content` unless you name them again, so `observability enable`
  later does not reset a Jaeger setup to `sqlite`. Naming only `--endpoint`
  keeps the saved backend; a saved endpoint is reused only for the backend it
  was saved with.

### Harness agents

`observability` follows the agent selected with `--harness` (or the one last
installed). Each agent keeps its own exporter; the installer only configures it.

| Agent | Exporter | What `enable` changes | Local store (`--backend sqlite`) |
| --- | --- | --- | --- |
| Hermes | `hermes-otel` plugin | Installs and enables the plugin, writes `$HERMES_HOME/hermes_otel.yaml` | `$HERMES_HOME/hermes_otel_live.db`, written by the plugin |
| OpenClaw | `@openclaw/diagnostics-otel` plugin | Installs (or re-enables) the plugin at the installed OpenClaw's version and merges `diagnostics` into the OpenClaw config | `$OPENCLAW_STATE_DIR/openclaw_otel_live.db` (default `~/.openclaw`), written by the OTLP receiver |

- **Hermes:** run `hermes gateway restart` and start a new session. A Hermes
  process that was already running (the gateway, or the plugin host it
  relaunches) picks up the plugin's Python dependencies only after a restart,
  and until then every turn logs
  `[hermes-otel] OpenTelemetry packages not available` and records nothing.
  `observability show` reports that condition from Hermes's error log.
- **OpenClaw:** only the running Gateway exports spans (`openclaw agent --local`
  does not). `enable` and `disable` change the OpenClaw config and plugins,
  which OpenClaw refuses while the Gateway is running, so stop the Gateway
  first (`openclaw gateway stop`) and start it again afterwards. An existing
  `diagnostics.otel` exporter that is enabled and that this installer did not
  configure is not overwritten; a disabled one has its settings replaced. `disable` sets `diagnostics.otel.enabled` to `false` and disables
  the plugin; the plugin stays installed. It only does so for an exporter this
  installer enabled, and `./uninstall.sh` turns that exporter off too.
- **One exporter at a time:** the installer records which agent owns the
  exporter. `enable` for another agent is refused until `disable`, and `show`
  and `disable` act on the recorded agent whichever one is selected.
- **`--backend sqlite` for OpenClaw (and Hermes in OpenShell):** the agents export
  OTLP, so the installer starts a small loopback-only receiver
  (`scripts/lib/metrics-otlp-receiver.py`, Python 3.8+, standard library only)
  on `127.0.0.1:4319` (`HARNESS_OTLP_RECEIVER_PORT`) that writes the same
  `events` table Hermes uses; `show` and `--clean` work alike. `disable` and
  switching to `jaeger` stop it. It does not survive a reboot: run
  `observability enable` again. Only the spans that matter are stored (OpenClaw
  run, model, tool and usage spans). Jaeger receives everything the agent
  exports.
- **`--content`:** `preview` (a short excerpt) exists for Hermes and for
  `--backend sqlite` with OpenClaw. With `--backend jaeger` OpenClaw accepts
  only `off` or `full`, since its exporter has no preview mode.
  For Hermes, `off` also turns off the plugin's `capture_tool_command`,
  `capture_tool_target` and `capture_error_message`, so tool command lines,
  paths and error text are not recorded either; the receiver drops the same
  attributes. A `hermes-otel` plugin that predates those settings cannot honour
  `off` on its own, so `enable` refuses it (host runtime, or OpenShell with a
  collector other than the local receiver): update the plugin, or pin a newer
  one with `HARNESS_HERMES_OTEL_REF`.
- The receiver's store directory is private to your user (mode 700 for
  directories the installer owns) and the store file is mode 600; symlinks and
  files owned by another user are refused.
- OpenClaw spans carry no session id, so `show` reports `sessions: 0` for them.

### Cleaning collected data and keeping Jaeger

`disable` keeps what was collected unless you ask otherwise:

| Command | Router `ir_metrics.jsonl` | Harness local store (for example `hermes_otel_live.db`) | Managed Jaeger and its traces |
| --- | --- | --- | --- |
| `observability disable` | Kept | Kept | Removed |
| `observability disable --clean` | Emptied | Emptied | Removed |
| `observability disable --keep-jaeger` | Kept | Kept | Kept running |

- `--clean` and `--keep-jaeger` conflict, since cleaning removes Jaeger's traces.
  `--keep-jaeger` applies to the harness. A later `observability disable`
  (or uninstall) removes the kept container; a later
  `observability enable` that does not use Jaeger leaves it running.
- The harness store is emptied in place, not deleted, so a running Hermes
  gateway keeps working. A Hermes session that is still running keeps adding
  records until it is restarted. The Hermes plugin keeps at most 4000 rows per
  kind and, by default, drops rows older than 7 days by itself; the receiver
  keeps at most `HARNESS_OTLP_RECEIVER_MAX_ROWS` (default 200000) rows.
- If a clean cannot run (no `python3`, a locked store, or a symlinked file),
  the command says so and does not report the data as cleaned. When another
  process (a running Hermes) keeps the store open, the deleted rows may stay in
  the write-ahead log; the command then reports that, and you should close
  Hermes and run the clean again.
- Traces already exported to your own `--endpoint` Jaeger are not removed;
  clear them in that Jaeger.
- The Router restarts when it is disabled, which also resets its in-memory
  counters.

### Reading the data

`observability show` is the CLI view:

- **Router:** whether file collection is on, the events file, and live totals
  from `/v1/metrics` (requests, tokens, latency), followed by a per
  provider/model breakdown.
- **Harness:** the agent's exporter and config state (and the receiver, for
  OpenClaw), then a summary of the local store
  (record counts by kind, sessions, error spans, time window, and the busiest
  spans with count, average and maximum duration). The store is opened
  read-only. This needs `python3`; without it the summary is skipped. With
  `--backend jaeger` the store is not written, so the summary is replaced by a
  note that spans go to the endpoint.
- **Jaeger:** `show` prints the UI address (`http://127.0.0.1:16686` for the
  managed container). Use it for the full trace view, which the CLI summary
  does not replace.

Harness telemetry also works inside an OpenShell sandbox for OpenClaw and Hermes:
pass `--runtime openshell` (and `--harness <agent>`)
to `observability`; otherwise the runtime defaults to `host`. The sandbox's
default policy does not allow egress to a collector or to package registries, so
the exporter is built into the sandbox image and
`enable` adds one policy rule that lets the agent reach only the host collector
(the receiver for `sqlite`, the managed Jaeger for `jaeger`) through
`host.openshell.internal`; `disable` removes it. The collected data stays on the
host. Enabling or disabling OpenClaw restarts its sandbox so the gateway reloads
its settings. For Hermes the
`hermes-otel` plugin is installed and enabled in the image (enabling downloads
Python dependencies, which the default policy does not allow) but kept silent by a `hermes_otel.yaml` with `enabled: false`; `enable`
rewrites that file inside the sandbox and stops the Hermes gateway process there,
which the next turn starts again with the new settings. With `--backend sqlite`
the host receiver stores Hermes's spans in
`openshell-telemetry/hermes_otel_live.db` (the plugin's own local store inside
the sandbox is not read). With `--backend jaeger --endpoint <url>` the sandbox
exports to your own collector instead of the managed Jaeger: `enable` allows
sandbox egress to exactly that host and port (port 80/443 by scheme when the URL
has none), and only for `POST` to the exporter's traces path, from the agent's
own executables (Node for OpenClaw, Python for Hermes); `GET`, `HEAD` and
`OPTIONS` are denied, and `disable` removes the rule. A collector other than
`host.openshell.internal` must use `https://`, since plain http would leave this
machine unencrypted. The collector must be reachable from the
sandbox by hostname or IPv4 address; loopback and IPv6 literals are refused (use
`host.openshell.internal` for a collector on the same machine, or omit
`--endpoint` for the managed Jaeger). A sandbox created before this support
must be removed and installed again to gain the exporter or to accept an
external `--endpoint`. Router telemetry
works in both
runtimes. The Router's `ir_metrics.jsonl` is append-only while the Router runs;
the installer rotates it once it exceeds `HARNESS_IR_TELEMETRY_MAX_BYTES` (see
[Router telemetry file](#router-telemetry-file)).
Overrides:
`HARNESS_HERMES_OTEL_PLUGIN`, `HARNESS_HERMES_OTEL_REF`,
`HARNESS_OPENCLAW_OTEL_PLUGIN` (an npm spec, default
`@openclaw/diagnostics-otel@<installed OpenClaw version>`),
`HARNESS_OTLP_RECEIVER_PORT`, `HARNESS_OTLP_RECEIVER_MAX_ROWS`,
`HARNESS_IR_TELEMETRY_MAX_BYTES`, `HARNESS_IR_TELEMETRY_FILE_MODE`,
`HARNESS_JAEGER_IMAGE`, `HARNESS_JAEGER_CONTAINER`,
`HARNESS_JAEGER_UI_PORT`, `HARNESS_JAEGER_OTLP_PORT`.

By default the plugin is installed from Hermes's plugin catalog
(`hermes plugins install hermes_otel`) at v1.33.3
(`ead500947cffdfc8307ec55fb150d9fbc720e781`), the first release that supports
`capture_tool_command` and so honours `--content off`. To pin another commit,
set `HARNESS_HERMES_OTEL_REF` to a full 40-character SHA; set it empty to
install the commit pinned in the catalog instead. It is passed as `--ref` and
applies to a fresh plugin install only (an installed plugin is left as is). The
default applies to the catalog plugin only; with another
`HARNESS_HERMES_OTEL_PLUGIN` source no ref is passed unless you set one.

### Harness backends

`--backend` applies to the harness only; the Router has its own `memory`/`file`
backend (see [Router telemetry file](#router-telemetry-file)). Trace export
always uses OTLP/HTTP; `jaeger` names where the traces go, and the installer
can start and manage that Jaeger for you.

| `--backend` | Where the data goes | `--endpoint` |
| --- | --- | --- |
| `sqlite` (default) | The agent's local store (see [Harness agents](#harness-agents); for Hermes `$HERMES_HOME/hermes_otel_live.db`, default `~/.hermes`). Nothing leaves the machine. | Not allowed |
| `jaeger` | Without `--endpoint`: a managed `jaegertracing/all-in-one` container (`agent-harness-install-jaeger`), published on `127.0.0.1` only (UI `16686`, OTLP `4318`). With `--endpoint`: your own Jaeger's OTLP/HTTP traces URL (for example `http://host:4318/v1/traces`), which the installer does not manage. | Optional |

- The `--endpoint` URL must be plain `http(s)://host[:port][/path]` (host: a
  name, IPv4 address or bracketed IPv6 such as `[::1]`; port 1 to 65535), with
  no credentials or query string. Repeating a flag is an error.
- With `--endpoint`, the plugin exports traces only (no metrics or logs) and
  expects that Jaeger's query API on port `16686` of the same host for its own
  dashboard and skill; `observability show` does not read it. Any OTLP/HTTP
  receiver accepts the traces, but only a Jaeger gives the plugin a read path.
  OpenClaw appends `/v1/traces` itself, so the
  installer passes them the base URL of the endpoint.
- The managed Jaeger container is removed by `observability disable`, by
  switching to `sqlite` or to an external `--endpoint`, and by uninstall.
- `--content` is independent of `--backend`: with `preview` or `full`,
  prompt/response text is sent to whichever backend you chose, including an
  external Jaeger. `enable` warns when the endpoint is not on this
  machine (`127.0.0.1` or `localhost`).

### Router telemetry file

The Inference Router supports exactly two telemetry backends, `memory` and
`file`; `observability enable` selects `file`. Nothing leaves
the machine: the Router appends to a local file and does not export telemetry.

| | `memory` (default) | `file` (after `observability enable`) |
| --- | --- | --- |
| Storage | Router process memory | `ir_metrics.jsonl`, bind-mounted from the container's `/app/ir_metrics.jsonl` to `~/.agent-harness-install/inference-router/workspace/ir_metrics.jsonl` |
| `GET /v1/metrics` | Reads the in-process counters | Re-reads and re-parses the whole file |
| Router restart | Counters reset to zero | History is kept; a restart never truncates the file |

Each completed request adds one JSON line (`request_completed`) with the
provider, model, input/output token counts, total latency and TTFT/TPOT when
available. It holds no prompt or response text.

What clears the file:

- `./install.sh observability disable --clean`
  empties it after switching the Router back to `memory`.
- `POST /v1/metrics/reset` on the Router truncates it.
- Deleting it by hand is safe; the next `observability enable`
  recreates it with the right permissions.
- Rotation: when the installer next prepares the file (an install, or
  `observability enable`) and it is larger than
  `HARNESS_IR_TELEMETRY_MAX_BYTES` (default 20 MiB; `0` turns rotation off),
  it is moved to `ir_metrics.jsonl.1` (mode 600) and a fresh file is started.
  Only one previous generation is kept, and `/v1/metrics` counts only the new
  file. `observability show` warns when the file is over the limit, and
  `--clean` removes the rotated file too.
- `./uninstall.sh` removes it with the rest of the state directory, including
  with `--keep-models`, which only retains the models.

`observability disable` switches back to `memory` and restarts the
Router, so the live counters read zero, but it leaves the file in place unless
you pass `--clean`. The kept file is restricted to owner-only (mode 600) since
nothing writes it any more; a later `enable` reopens it as configured. If you
enable again, the old events are counted with the
new ones; clean the file first for a clean session.

The file is a Router design choice, not an installer one: the Router has no
database backend. It needs no extra service and is easy to inspect, ship or
delete, and appends are serialised with an exclusive file lock. The cost is
that reads slow down as the file grows, the installer rotates it only when it
runs (not while the Router is serving), and you
only get the totals and time-window filtering the Router exposes. A database
backend would need a new `Telemetry` implementation and a new `backend:`
value in `microservices/inference-router`.

## Model Sources

`--model` is the model's name as its hub names it, and `--model-hub` says
which hub to fetch it from. Without `--model-hub` the hub is `openvino`: a
Hugging Face id that is converted to OpenVINO™ IR. Any other hub selects the
Model Download service's ephemeral container (`get_model.sh`, pinned and
checksum-verified) on its own — there is no need to set
`HARNESS_OVMS_EXPORTER`.

| `--model-hub` | `--model` is | Extra input | Served to agents |
| --- | --- | --- | --- |
| `openvino` (default) | Hugging Face id, `org/name` | `--model-precision`, `--model-device`; `HF_TOKEN` for gated models | yes |
| `huggingface` | Hugging Face id, `org/name` | `--model-revision`; `HF_TOKEN` for gated models | only if the repository already contains an OVMS `graph.pbtxt` |
| `remote-url` | plain name substituted for `{name}` | `--model-config '{"url":"https://…/{name}.tar"}'`; the URL must match Model Download's allowlist | only if the tarball contains a `graph.pbtxt` |
| `ollama` | `name`, `name:tag`, or a namespaced reference such as `hf.co/user/repo:tag` | | no (OVMS cannot load Ollama models yet) |
| `ultralytics` | model name or a comma-separated list | `--model-config '{"quantize":"coco128"}'` for INT8 | no |
| `geti` | Geti™ project name | `GETI_HOST`, `GETI_TOKEN`, `GETI_WORKSPACE_ID` | no |
| `pipeline-zoo-models`, `omz` | model name or a comma-separated list | | no |
| `hls` | any label | `--model-type 3d-pose`, `rppg`, or `ai-ecg` | no |

A model is served — registered with OVMS and wired to the Inference Router
— only when the download contains an OVMS `graph.pbtxt`. Everything else is
downloaded and tracked (`./install.sh models list` shows it as "not served by
OVMS"), and the installer says why agents will not use it. The router stays
on whatever OVMS already serves, so one model is served at a time.

```bash
# default: Hugging Face id, converted to OpenVINO IR
./install.sh --harness openclaw --model <org/name>

# Ollama: downloaded and tracked, not served by OVMS yet
./install.sh --harness openclaw --model-hub ollama --model <name:tag>

# a model tarball from an allowed URL
./install.sh --harness openclaw --model-hub remote-url --model <name> \
  --model-config '{"url":"https://github.com/open-edge-platform/edge-ai-resources/raw/main/{name}.tar"}'
```

Options that an exporter does not use (for example `--model-device` with the
default exporter) are reported as ignored.

Other commands:

```bash
./install.sh status                                # host, OVMS/Router and agent health (read-only)
./install.sh onboard                               # re-run onboarding only
./install.sh models list                           # exported/downloaded models
./install.sh models remove <name>                  # delete one (and its OVMS config entry)
./install.sh mcp register <name> <url> [agent]     # register an MCP endpoint (Hermes, OpenClaw, or HARNESS_MCP_REGISTER_CMD)
./install.sh skill <install|list|remove> [path|name]   # Hermes skills only
```

See [Run Without a Checkout](./get-started/run-without-a-checkout.md)
and [Uninstall](./get-started/uninstall.md) for the rest of the usage surface.

<!--hide_directive
:::{toctree}
:hidden:

./get-started/run-without-a-checkout.md
./get-started/uninstall.md

:::
hide_directive-->
