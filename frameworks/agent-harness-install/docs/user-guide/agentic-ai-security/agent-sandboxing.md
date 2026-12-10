<!--hide_directive
```{eval-rst}
.. meta::
   :description: Run OpenClaw, Hermes, or Deep Agents Code in an OpenShell sandbox with restricted filesystem and network access by using Agent Harness Installer.
   :keywords: agent sandboxing, OpenShell, sandbox policy, Inference Router, OpenClaw, Hermes, Deep Agents Code, Agent Harness Installer.
```
hide_directive-->

<!--
  Copyright (C) 2026 Intel Corporation
  SPDX-License-Identifier: Apache-2.0
-->

# Agent Sandboxing

## Introduction

Sandboxing separates an agent's tool execution from the host environment and
limits the files and network endpoints available to it. Agent Harness Installer
provides this capability through OpenShell for OpenClaw, Hermes, and Deep Agents
Code. This integration targets OpenShell 0.1.5 on Linux with Docker and is the
default runtime for fresh supported agent deployments. Use `--runtime host` to
explicitly opt out of sandboxing.

The `--runtime` option is not mandatory. Interactive and non-interactive
installation default to OpenShell; set `--runtime host` or `HARNESS_RUNTIME=host`
only when host mode is explicitly intended. The commands below specify OpenShell
for reproducible setup.

This is one layer of [Agentic AI Security](../agentic-ai-security.md), not prompt protection or
PII masking. A sandbox can still perform unwanted actions within its permitted
workspace and allowed services. Review tool effects, protect credentials, and
grant only the access needed for a task.

## Architecture and Security Boundaries

```mermaid
flowchart LR
    classDef client fill:#F3F3F3,stroke:#777,color:#222
    classDef sandbox fill:#EAF7EE,stroke:#2E7D32,color:#123D17
    classDef service fill:#EAF3FB,stroke:#0068B5,color:#0A2A43
    classDef store fill:#FFF6DD,stroke:#B38600,color:#4A3900
    classDef boundary fill:#FFF6DD,stroke:#B38600,color:#4A3900,stroke-dasharray:5 5

    USER["User workstation<br/>CLI or browser"]:::client
    FORWARD["OpenShell forwarding<br/>and SSH tunnel<br/>loopback only"]:::client

    subgraph HOST["Linux host"]
        direction LR
        GATEWAY["OpenShell local gateway<br/>sandbox lifecycle and policy"]:::service

        subgraph BOX["OpenShell sandbox · non-root"]
            direction TB
            AGENT["OpenClaw, Hermes<br/>or Deep Agents Code"]:::sandbox
            TOOLS["Agent tools and workspace<br/>sandbox filesystem policy"]:::sandbox
            AGENT --> TOOLS
        end

        subgraph INFERENCE["Shared inference · host loopback publication"]
            direction LR
            IR["Inference Router<br/>127.0.0.1:8010"]:::service
            subgraph BACKEND["Private Docker backend network"]
                direction LR
                OVMS["OpenVINO Model Server"]:::service
                MODEL[("Selected model<br/>GPU when available")]:::store
                OVMS --> MODEL
            end
            IR --> OVMS
        end

        EXT["Optional external inference endpoint<br/>configured on IR"]:::client
        IR -. "when externally configured" .-> EXT
    end

    USER -->|"OpenShell CLI"| AGENT
    USER -->|"OpenClaw UI or Hermes dashboard<br/>on-demand, forwarded privately"| FORWARD
    FORWARD --> AGENT
    GATEWAY -. "creates and controls sandbox" .-> BOX
    AGENT -->|"Attached provider<br/>host.openshell.internal:8010/v1"| IR

    WEB["Web search, external browsing,<br/>MCP and messaging services"]:::boundary
    AGENT -. "not permitted by default;<br/>requires additional policy" .-> WEB
```

Each agent has an independently owned profile under
`~/.agent-harness-install/openshell/<agent>/`. All installed sandboxes use shared
inference.
Existing host agent configuration is not imported or modified during sandbox
installation. External inference is configured on shared Inference Router (IR) using
`HARNESS_LLM_ROUTER_ENDPOINT`, not directly in the sandbox; in that case IR
routes to the external backend instead of managed OVMS.

Host mode already publishes IR/OVMS on loopback by default and connects them
through a private Docker backend network. OpenShell reuses that architecture
and additionally enforces loopback-only publication, validating actual service
bindings and the managed backend network before attaching a sandbox. Host-mode
LAN-publication options remain available; they are not supported in OpenShell
mode.

Sandbox images install the same pinned agent packages/installers as host mode,
run as a non-root user and do not mount host agent homes, model directories, or
the Docker socket. Runtime egress is limited to the attached inference provider.
Web search, external browsing, Model Context Protocol (MCP), package downloads,
updates, and messaging need explicit additional policy and any required tool
dependencies/credentials.
Working LLM inference does not establish external web-tool connectivity.
The host `mcp`/`skill` helpers reject OpenShell mode rather than modifying the
wrong agent.

The default policies require Landlock enforcement with `hard_requirement`.
Sandbox startup fails if OpenShell cannot enforce the filesystem rules, though
individual unavailable paths may be skipped. Existing sandboxes retain their
creation policy and must be recreated to apply a changed filesystem policy.
Desktop/computer-use workflows are not enabled.

## Prerequisites

- Linux with Docker and sufficient memory/disk for the chosen model and images.
- OpenShell **0.1.5**. A different installed version is rejected rather than
  upgraded or downgraded automatically.
- Automatic OpenShell CLI/gateway provisioning requires Debian/Ubuntu and a
  working systemd user service. On other Linux distributions, install and
  configure OpenShell 0.1.5 manually before running the installer.
- AHI-owned OpenShell install and uninstall currently require the default
  `XDG_CONFIG_HOME` and `XDG_STATE_HOME` locations so ownership and cleanup
  target the same gateway state.
- Host Node.js is required for installer configuration/profile handling.
  The installer runs its normal host prerequisite setup.
- Network access for initial package/image/model downloads, or suitable caches.
  Runtime sandbox egress restrictions do not describe the image-build environment.

`HARNESS_OPENSHELL_GATEWAY` selects the gateway when creating a new profile
(default: `openshell`); lifecycle commands use the recorded gateway. On a fresh
machine the checksum-pinned upstream installer provisions the CLI and local
gateway. Existing gateways must already be configured and authenticated.

### Process and file-descriptor limits

For fresh installs using the AHI-managed local gateway and Docker driver, AHI
creates `~/.config/openshell/gateway.toml` with this setting before creating
the first sandbox:

```toml
[openshell.drivers.docker]
sandbox_pids_limit = 256
```

AHI validates the base TOML with the pinned OpenShell binary and restarts its
owned gateway after creating the file. The setting is gateway-wide. AHI only
creates the file when no sandboxes exist; if the gateway already has sandboxes
or uses another config path, it will not rewrite the gateway configuration.
For a preconfigured shared local `openshell` gateway, set
`sandbox_pids_limit = 256` in its active Docker driver config; AHI verifies the
config without adopting or changing the gateway. Before accepting an existing
agent sandbox or creating a new one, AHI also creates a uniquely labelled
temporary sandbox and inspects its Docker PID limit. The probe is removed only
after its ownership label is verified. If cleanup cannot be confirmed, inspect
the named probe before retrying. Remote gateways and other
gateway names are rejected because AHI cannot verify the local Docker config.
Updating the limit does not change existing containers; update or recreate
those sandboxes separately.

AHI startup sets `RLIMIT_NOFILE` soft and hard limits to `1024` for the
harness process tree. Agent-launched child processes inherit these per-process
limits. The FD limit is not a shared sandbox-wide pool, and standalone
OpenShell `sandbox exec` commands are not covered unless they inherit the
harness process limits. LIVE-40 validates the OpenClaw agent `exec` path; other
harness execution paths require separate qualification.

When Docker's default build network is unavailable, an operator may set
`HARNESS_OPENSHELL_BUILD_NETWORK=host` for sandbox image builds. This uses the
host network during build steps, with less network isolation than the default.
It does not change the OpenShell workload's runtime network policy. Unset the
variable, or set it to `default`, to use Docker's default build network.

For a TLS-inspecting build proxy, set `HARNESS_OPENSHELL_BUILD_CA_CERT` to a
regular PEM file containing the organization-approved proxy root. The build
passes it only as a BuildKit secret, combines it with the image's standard CA
bundle for dependency downloads, keeps certificate verification enabled, and
removes the temporary bundle before the image layer is committed. Obtain the
root through the organization's trusted certificate-distribution process.

See [Get Started](../get-started.md) for general installer
prerequisites. Run the commands below from the Agent Harness Installer component
directory.

## Getting Started

### Default Sandbox Setup

The installer supplies sandbox policies, inference-provider configuration, and
agent-specific model configuration as a functional starting point. No initial
policy authoring is required, but the prerequisites above still apply.

- **Filesystem policy:** OpenClaw uses the [base agent policy](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/frameworks/agent-harness-install/openshell/policy.yaml).
  Hermes and Deep Agents Code use the [interactive policy](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/frameworks/agent-harness-install/openshell/interactive-policy.yaml),
  which also permits sandbox-local pseudo-terminal (PTY) devices for their terminal
  interfaces. The policies allow writes to the sandbox home, `/sandbox`, `/tmp`,
  and `/dev/null`; they do not mount the host home or Docker socket.
- **OpenClaw identity:** Its image and policy select UID/GID 1500 for the workload.
  Back up and recreate existing OpenClaw sandboxes to apply this change.
- **Inference access:** A separate attached provider policy permits access to
  the shared Inference Router. This is not general internet access: web search,
  external browsing, MCP, and messaging require additional policy, dependencies,
  and credentials as appropriate.
- **Model and configuration:** Fresh managed OpenShell deployments default to
  `OpenVINO/Qwen3.5-9B-int8-ov` with the default `openvino` model hub only when
  no explicit or reusable selection exists. Saved selections and explicit model,
  hub, and exporter choices take precedence. OpenClaw and Hermes receive the supported
  [Qwen tuning defaults](#qwen-local-model-defaults); Deep Agents Code receives
  provider/model configuration, not those same tuning settings.

These defaults apply to sandbox deployments. Host-mode model selection is
unchanged, and an external inference backend does not receive the fresh managed
model fallback. Default policies remain subject to the security limitations
described above; a working inference connection is not a guarantee of tool-use
correctness.

### Customize a Sandbox Policy

Start with the least privilege needed by your agent. The installer selects
`openshell/policy.yaml` for OpenClaw and
`openshell/interactive-policy.yaml` for Hermes and Deep Agents Code. The
interactive policy adds sandbox-local PTY device access required by those
agents. Keep inference-provider access separate from filesystem permissions;
adding filesystem paths does not grant network access.

#### Security-setting lifecycle

Use this table to plan when a security change reaches an existing deployment.
“Hot reload” means OpenShell acknowledges the policy revision; verify the
effective policy and the behavior from inside the sandbox. Back up workspace
data before removing or replacing a sandbox.

| Setting | When it takes effect | AHI operator action |
| --- | --- | --- |
| Network endpoints and rules changed with `openshell policy update` | Hot reload while the sandbox is running. | Use `--wait`, check `policy get --full` and `policy list`, then verify the allowed and denied requests. A gateway-global policy can affect every sandbox on that gateway. |
| Network section changed with `openshell policy set` | Hot reload after the sandbox acknowledges the new revision. | Save the current base policy first; `policy set` replaces it. Verify the resulting policy and traffic. |
| `filesystem_policy` and Landlock paths/requirements | Startup-bound; existing sandboxes can retain the creation policy or reject removals. | Back up required data and recreate the sandbox from the updated policy; verify protected and writable paths. |
| OpenShell `process` settings such as `run_as_user` and `run_as_group` | Take effect when the sandbox starts, not through a live network-policy update. | Restart the sandbox using the supported lifecycle and verify the resulting UID/GID; recreate it if the changed base policy is not applied on start. |
| Docker gateway `sandbox_pids_limit` | Gateway configuration controls the limit for newly created sandboxes; existing containers retain their current PID ceiling. | Restart the gateway after changing its config. For existing sandboxes, explicitly update the container limit or recreate the sandbox. This setting is gateway-wide. |
| AHI harness `RLIMIT_NOFILE` in `agent-start.sh` | Set when the harness process starts and inherited by its child processes. | Rebuild the AHI image and recreate the sandbox after changing the startup code or limit; verify the agent and an agent-launched tool process. Current qualified OpenClaw value: soft/hard `1024/1024`. |
| Agent packages, executables, or other image contents | Only present in sandboxes created from the rebuilt image. | Rebuild the image, back up needed sandbox data, and recreate the sandbox. Re-running install does not replace an existing owned sandbox. |
| Managed Inference Router port recorded in the sandbox provider | Locked for an existing profile; changing `HARNESS_IR_PORT` is rejected to avoid a stale provider/policy endpoint. | Plan a complete OpenShell teardown and reinstall for a port change. |

#### Static customization before installation

Edit the policy file in your checked-out `frameworks/agent-harness-install`
directory before provisioning. Modify `openshell/policy.yaml` for OpenClaw or
`openshell/interactive-policy.yaml` for Hermes and Deep Agents Code, then run
the normal installer command for that agent. For example:

```bash
# Edit the policy file for the selected agent, then:
./install.sh --runtime openshell --harness hermes --non-interactive
```

This changes the policy supplied when a sandbox is created. Re-running the
installer does not replace an already-owned sandbox or update its policy. To
recreate an existing sandbox from the edited file, first back up any workspace
data you need, then remove only that agent's sandbox and install it again:

```bash
./uninstall.sh --runtime openshell --harness hermes --sandbox-only --yes
./install.sh --runtime openshell --harness hermes --non-interactive
```

Use the matching `--harness` value for your agent. Sandbox removal deletes its
sandbox state; do not use this recreation path unless you have backed up data
you need to keep.

#### Dynamic policy changes

Use OpenShell commands to change a running sandbox's network access. For
example, the following grants only `curl` read-only access to the GitHub API;
replace the sandbox name, gateway, and binary with values for your setup:

```bash
SANDBOX_NAME=ahi-0123456789ab
GATEWAY_NAME=openshell
openshell policy update "$SANDBOX_NAME" \
  --rule-name github_readonly \
  --binary /usr/bin/curl \
  --add-endpoint api.github.com:443:read-only:rest:enforce \
  --wait --gateway "$GATEWAY_NAME"
openshell policy get "$SANDBOX_NAME" --gateway "$GATEWAY_NAME" --full
openshell policy list "$SANDBOX_NAME" --gateway "$GATEWAY_NAME"
```

`policy update` incrementally changes network endpoints/rules, and network
rules take effect while the sandbox is running. `--wait` waits for the sandbox
to report whether it loaded the new revision; `policy get --full` shows the
effective policy and `policy list` shows revision status. Verify the intended
request from inside the sandbox as well. This example changes one sandbox;
do not use a gateway-global policy unless you intend to change all sandboxes.

For complete policy YAML changes, first save the current base policy so the
replacement retains paths and rules OpenShell already added:

```bash
openshell policy get "$SANDBOX_NAME" --gateway "$GATEWAY_NAME" \
  --base --output json | jq -e '.policy' > ./custom-policy.json
# Edit ./custom-policy.json, then:
openshell policy set "$SANDBOX_NAME" --policy ./custom-policy.json \
  --gateway "$GATEWAY_NAME" --wait
```

`policy set` replaces the complete base policy. Network sections take effect
live, but `filesystem_policy`, Landlock, and process settings take effect only
when a sandbox starts. Adding filesystem paths does not grant access to an
already-running workload; removed paths and other startup-only changes may be
rejected. To apply filesystem changes, back up needed data, then recreate the
sandbox using the static customization steps above. See NVIDIA OpenShell's
[policy schema reference](https://docs.nvidia.com/openshell/v0.1.5/how-it-works/policies/schema),
[policy management guide](https://docs.nvidia.com/openshell/v0.1.5/how-it-works/policies/manage-policies),
and [live network policy tutorial](https://docs.nvidia.com/openshell/v0.1.5/tutorials/first-network-policy)
for YAML semantics, lifecycle, and additional examples. These links match the
OpenShell 0.1.5 CLI pinned by this installer.

The prepared-runner integration suite validates both workflows against a live
sandbox: its static boundary case checks workspace read/write plus allowed and
denied network requests; its dynamic-policy case checks that a live network
rule changes the request result without breaking filesystem access, and that
removing the rule restores network access. See the
[live integration test catalogue](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/frameworks/agent-harness-install/test/integration-tests.md#individual-cases-and-objectives).

### Install a Sandboxed Agent

On a fresh host, one command provisions installer-owned OVMS and IR, downloads
**OpenVINO/Qwen3.5-9B-int8-ov**, and installs OpenClaw in its sandbox:

```bash
./install.sh --runtime openshell --harness openclaw --non-interactive
```

For Hermes, use:

```bash
./install.sh --runtime openshell --harness hermes --non-interactive
```

For Deep Agents Code, use:

```bash
./install.sh --runtime openshell --harness deepagents-code --non-interactive
```

Run one command to install one agent, or multiple commands to create separate sandboxes
against the same shared model. The default is the **9B** model in the Qwen3.5
family, not a 3.5B model. Explicit `--model`, exporter, and hub choices remain
supported; host-mode model selection is unchanged.

The default model's preconverted OpenVINO weights are downloaded using the
existing `hf-snapshot` exporter. Its repository has no OVMS graph, so the pinned
serving image generates `graph.pbtxt` using `--configure --task text_generation`
before registration. Once the serving image is available, this metadata-only
container step needs no network/GPU access and does not reconvert weights.
No external OVMS container or local model-directory import is used.

With managed local inference, IR/OVMS are validated for the exact model,
readiness, private network, and loopback publication. With an external backend,
the local IR's loopback publication and advertised model are checked instead;
the installer does not manage that external backend.
An installed sandbox's OpenShell workspace is recorded with its ownership
profile and reused for later lifecycle and cleanup commands. Set
`OPENSHELL_WORKSPACE` before the first install to select a non-default
workspace. The Inference Router port is also recorded by the sandbox provider;
changing `HARNESS_IR_PORT` for an existing sandbox is rejected rather than
leaving its network policy pointed at a stale endpoint; a port change requires
a complete OpenShell teardown and reinstall.

To prepare or explicitly reconfigure shared inference separately:

```bash
./install.sh inference --runtime openshell --non-interactive
# Or choose another model explicitly:
./install.sh inference --runtime openshell --model <model-id> --non-interactive
```

Separate inference provisioning is optional, not a prerequisite for a fresh
managed sandbox install.

### Inspect and Connect

```bash
./install.sh status --runtime openshell --harness openclaw
./install.sh connect --runtime openshell --harness openclaw
```

For Hermes:

```bash
./install.sh status --runtime openshell --harness hermes
./install.sh connect --runtime openshell --harness hermes
```

For Deep Agents Code:

```bash
./install.sh status --runtime openshell --harness deepagents-code
./install.sh connect --runtime openshell --harness deepagents-code
```

The OpenShell gateway owns sandbox lifecycle and policy delivery. The OpenClaw
gateway runs **inside** its sandbox, binds to sandbox loopback, and uses a
generated authentication token. Hermes and Deep Agents Code run as interactive
terminal chat interfaces; messaging integrations are not enabled. Dcode's
interactive interface is a terminal UI, not a hosted browser UI. From a local
machine, open an SSH session with a PTY (for example, `ssh -t user@<host>`),
then run the Dcode `connect` command above. It forces a PTY for the sandbox
session so the chat interface can receive input and render interactively. Deep
Agents Code is configured with the shared OpenAI-compatible inference endpoint
and the selected local model as its default, so no model selection is needed.
The connector skips Dcode's first-run setup; Tavily web search remains
unconfigured unless the user supplies an API key later. `connect` supplies the non-secret
`HARNESS_DCODE_API_KEY=not-needed` placeholder only to the Dcode process; it is
not stored in the sandbox environment. `connect` uses OpenShell's authenticated
execution path and does not publish an agent UI on the LAN.
The connector disables Dcode's optional Wasmtime-backed JavaScript
interpreter, avoiding a nested execution runtime; the OpenShell sandbox remains
the execution boundary for agent work.

### Browser Access

Agent UIs must remain private: use OpenShell forwarding bound to host loopback
and an SSH tunnel to your laptop rather than LAN publication.

Hermes browser chat is available on demand through its built-in dashboard:
run `hermes dashboard --host 127.0.0.1 --port 9119 --skip-build --no-open`
inside the owned sandbox using `openshell sandbox exec`. Forward sandbox port
9119 with `openshell forward service`, then SSH-tunnel the host loopback port
to your laptop. The dashboard is not started by the installer and stops with
its process/sandbox; keep its launcher running during testing. No messaging
gateway is required for browser chat. Do not expose the loopback-only dashboard
on a LAN without configuring Hermes authentication.
This browser UI is separate from external web-search/browser tools: those tools
still need explicit egress policy and any required service configuration.

For example, read the sandbox `name` and `gateway` from
`~/.agent-harness-install/openshell/hermes/profile.json`. Substitute them below.
Run the dashboard on the installation host in one terminal:

```bash
openshell sandbox exec --name <sandbox-name> --no-tty --no-login-shell \
  -g <gateway-name> -- /home/node/.local/bin/hermes dashboard \
  --host 127.0.0.1 --port 9119 --skip-build --no-open
```

In a second terminal on that host, keep the forward running:

```bash
openshell forward service <sandbox-name> --target-port 9119 \
  --local 127.0.0.1:19119 -g <gateway-name>
```

On your laptop, substitute your SSH account/host and add your SSH identity
option if needed:

```text
ssh -N -T -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -L 127.0.0.1:19119:127.0.0.1:19119 <user>@<installation-host>
```

Open `http://127.0.0.1:19119/chat?profile=default` on the laptop. The example
uses loopback/tunnel access and does not require an OpenClaw token. A Hermes
"Gateway Status: Off" indication refers to its messaging gateway, not a failed
browser dashboard. Stop all three commands when finished.

Hermes and Deep Agents Code use [an interactive policy](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/frameworks/agent-harness-install/openshell/interactive-policy.yaml)
matching the [base agent policy](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/frameworks/agent-harness-install/openshell/policy.yaml) except for writable
`/dev/ptmx` and `/dev/pts` and the OpenClaw-specific UID/GID selector. These
sandbox-local pseudo-terminal devices are needed by their terminal interfaces. This does
not grant host filesystem, Docker socket, or additional network access. Existing
sandboxes must be recreated with the new policy after backing up needed data.

## Model Lifecycle and Repeated Installs

Repeated installs without `--model` reuse the saved shared model and preserve
sandbox data. The full source ID, hub, exporter, revision, and conversion options
are saved in `~/.agent-harness-install/openshell-model-source.json`; the served ID
is also recorded in `openshell-model`. Older installations fall back to their
shared selection, agent profile, or OVMS registry before the fresh-install default.

An explicit new `--model` checks the normal exporter cache, downloads/converts
when needed, reconfigures OVMS/IR, and synchronizes all installed sandbox agents.
Changing shared inference can interrupt active turns: finish those turns first.
The installer preserves sandbox identities, gateway tokens, history, and workspace.
It writes a durable selection inside each sandbox, restarts it without deletion,
and updates its host profile only after the restart/model check succeeds.
The durable selection takes precedence over the original sandbox creation
environment, so OpenClaw and Hermes keep the new model on later stop/start.

An interrupted switch leaves `openshell-model-pending.json`; rerun the install
without `--model` to resume that exact target before requesting another model.
This is recoverable sequencing, not an atomic all-service transaction: a failed
switch may temporarily leave inference or an agent unavailable. Old downloaded
models remain cached until full uninstall.
Only the selected model remains registered for serving in managed OpenShell
mode, avoiding simultaneous loading of previous large models into GPU memory.
A no-model rerun does not silently replace an existing route; incomplete
deployments require an explicit model selection to repair.

Existing images predating restart-safe startup fail preflight before inference
is modified. They require a separately planned image migration after backing
up needed data; the installer does not automate image upgrades, agent replacement,
or backup/restore and never deletes/recreates a legacy sandbox to change its model.

### Qwen Local-Model Defaults

New OpenShell images generate a responsiveness-oriented baseline for the exact
served model `Qwen3.5-9B-int8-ov`:

| Setting | OpenClaw | Hermes | Deep Agents Code |
| --- | --- | --- | --- |
| Context budget | `contextWindow: 65536` | `model.context_length: 65536` | Agent default; no additional context override |
| Reply cap | Catalog and model params `maxTokens: 4096` | Custom-provider `extra_body.max_tokens: 4096` | Managed provider `max_tokens: 4096` |
| Sampling | Model params `temperature: 0.2` | Custom-provider `extra_body.temperature: 0.2` | Managed provider `temperature: 0.2` |
| Thinking | `thinkingDefault: off` and `chat_template_kwargs.enable_thinking: false` | Model reasoning override `none` and custom-provider `chat_template_kwargs.enable_thinking: false` | Managed provider `chat_template_kwargs.enable_thinking: false` |
| Prompt/tool size | `localModelLean: true`, bootstrap limits 4000/12000 characters, `tools.profile: coding` | No unsupported OpenClaw prompt/tool settings are copied | No agent-specific prompt/tool overrides |

These are operational budgets, not model maximum capabilities or latency
guarantees. The previous 512-token cap could truncate answers and tool calls;
the default is now 4096 and can be tuned for the model and workload. Existing
explicit settings, including catalog values in older configurations, take
precedence; absent keys receive defaults. Startup preserves gateway tokens,
history, and workspace data. Hermes uses its bundled Python/YAML runtime and a
dedicated `custom:harness-ovms-qwen` provider through the same IR endpoint.
Deep Agents Code receives equivalent Qwen request tuning in its installer-managed
OpenAI-compatible provider block.

The sandbox's `.harness-local-defaults.json` tracks only installer-added values.
Restarts preserve user edits. Switching models removes unchanged installer-added
Qwen values before configuring the next model; user overrides remain. Other
models keep existing settings, or the previous generic OpenClaw catalog defaults
(32768 context / 4096 output) when none exist. Host mode is unchanged. Existing
images need rebuilding/migration to include this startup behavior; this is not
a live deployment migration or a chat acceptance gate.

## Validation and Troubleshooting

Onboarding checks inference connectivity, **not** agentic correctness. A Ready
sandbox or successful chat smoke test does not validate multi-step tool use.
Tool-use acceptance requires independently verifying generated files/content.
The 0.5B quickstart model is not a validated multi-step tool-use baseline.

| Symptom | Check |
| --- | --- |
| LLM responds but web search or browsing fails | External tools need explicit egress policy and service configuration; IR only supplies inference routing |
| Hermes dashboard opens but its terminal cannot allocate a PTY | Use the Hermes-specific policy; older sandboxes need backed-up recreation |
| OpenClaw SQLite temporary-storage errors | Current startup exports a private mode-700 `SQLITE_TMPDIR` before any Node process; older images need the updated startup |
| Installation reports a pending model transition | Rerun without `--model` to resume before selecting a different model |

Offline regression tests: `bash test/openshell-test.sh`. Agent-image build and
real sandbox tests require Docker, the pinned gateway, and a running shared IR.
See [OpenShell quality gates](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/frameworks/agent-harness-install/test/README.md)
for automated test cases, Test Anything Protocol (TAP) reports, opt-in lifecycle
tests, and CI runner setup.
PTY allocation tests are not automated browser chat acceptance tests.

## Uninstall

Back up needed chat/workspace data before uninstalling. Full uninstall deletes
all installer-owned sandboxes, shared IR, managed OVMS, downloaded models, and
installer state by default. An installer-owned OpenShell CLI/gateway is removed; a
pre-existing installation is preserved. An external inference backend is never
removed. If the same state directory records a host-installed agent, full
uninstall removes that agent too.

Use the [uninstall guide](../get-started/uninstall.md#openshell-profiles) for
full/scoped commands, ownership safeguards, retained prerequisites, and the
`--keep-models` option. Stop separately launched forwarding and SSH processes
after uninstall.

See [Known Limitations](../known-limitations.md) for remaining
runtime, model, network and migration restrictions.
