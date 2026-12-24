<!--hide_directive
```{eval-rst}
.. meta::
   :description: Overview of built-in agent security safeguards and OpenShell sandboxing in Agent Harness Installer.
   :keywords: agentic AI security, agent sandboxing, OpenShell, OpenClaw, Hermes, Deep Agents Code, Agent Harness Installer.
```
hide_directive-->

<!--
  Copyright (C) 2026 Intel Corporation
  SPDX-License-Identifier: Apache-2.0
-->

# Agentic AI Security

AI agents combine model-generated decisions with tools that can read data,
write files, and interact with services. Securing an agent deployment therefore
requires controls across inputs, tool execution, data handling, and network
access, not just the inference endpoint.

Agent Harness Installer (AHI) deployments inherit security safeguards from the
selected agent. OpenShell can add a separate sandbox boundary around the agent.

## Available Security Features

| Feature | Scope | Status |
| --- | --- | --- |
| [Built-in Harness Safeguards](#built-in-harness-safeguards) | Security safeguards provided by the selected agent | OpenClaw and Hermes safeguards are documented below; Deep Agents Code safeguards are not yet documented in this guide |
| [Agent Sandboxing](./agentic-ai-security/agent-sandboxing.md) | Run OpenClaw, Hermes, or Deep Agents Code in an OpenShell sandbox with restricted filesystem and network access | Available; OpenShell 0.1.5 on Linux with Docker |

### Built-in Harness Safeguards

#### Built-in OpenClaw Safeguards

AHI installs OpenClaw 2026.9.5 with the following built-in safeguards. Their
effective coverage depends on the runtime, active tool, input path, and
configuration. AHI configures gateway authentication for a fresh OpenShell
deployment, requires a localhost Gateway binding during host onboarding, and
enables tool-loop detection and workspace-only file tools by default; the other
safeguards below are provided by OpenClaw defaults.

Existing OpenShell sandboxes require an updated image to receive these startup
defaults. Restarting or rerunning the installer does not upgrade an existing
sandbox's image. Back up state and workspace data before planning an image
migration; existing workspace paths are preserved.

| Safeguard | AHI status | Security value |
| --- | --- | --- |
| [Gateway token authentication](https://github.com/openclaw/openclaw/blob/v2026.9.5/docs/gateway/security/network-exposure.md#gateway-websocket-auth) | For a fresh OpenShell configuration, AHI generates a token and binds the Gateway to sandbox localhost. Host onboarding requires a localhost Gateway binding; host authentication depends on the existing configuration. | Requires clients to authenticate before using protected Gateway functions such as chat. |
| [Authentication rate limiting](https://github.com/openclaw/openclaw/blob/v2026.9.5/docs/gateway/security/rate-limiting.md#authentication-attempts-pre-auth) | OpenClaw defaults apply unless configured otherwise; ordinary loopback clients are exempt from lockout by default. | Throttles failed Gateway authentication attempts, reducing the rate of credential guessing. |
| [Tool-loop detection](https://github.com/openclaw/openclaw/blob/v2026.9.5/docs/tools/loop-detection.md) | AHI enables rolling-history detection in host and OpenShell configurations when unset; explicit global settings and per-agent overrides are preserved. | Warns and can block repeated no-progress tool-call patterns, reducing runaway actions and resource use. |
| [Workspace-only file tools](https://github.com/openclaw/openclaw/blob/v2026.9.5/docs/gateway/security/tool-permissions.md) | AHI enables `tools.fs.workspaceOnly` when unset. Fresh OpenClaw configurations in OpenShell use `/sandbox/workspace`; existing configurations are preserved. Host workspace and per-agent settings may differ. | Normally limits supported file tools to reading, creating, and editing files inside the configured workspace, subject to the exceptions below. |
| Untrusted-content wrapping | Enabled by default by OpenClaw for supported external-content paths unless an applicable unsafe override is set. | Marks supported web fetch results, hook payloads, and other covered content as untrusted model input. |
| Special-token sanitization | Enabled by default by OpenClaw for content passing through the external-content wrapping path. | Removes recognized chat-template control tokens that could otherwise forge model role boundaries. |
| Output sanitization | Enabled by default by OpenClaw on supported delivery paths. | Removes certain internal scaffolding from user-visible responses. |
| [Secret redaction](https://github.com/openclaw/openclaw/blob/v2026.9.5/docs/gateway/logging.md#redaction) | Enabled for OpenClaw's documented logs, transcript text, and tool-result paths. | Masks recognized secrets before they reach these paths. |
| [`web_fetch` SSRF protection](https://github.com/openclaw/openclaw/blob/v2026.9.5/docs/tools/web-fetch.md#limits-and-safety) | Enabled by default when `web_fetch` is available and used; configuration overrides can change this. | Blocks private and other restricted destinations for `web_fetch`. |

When token authentication is configured, a user or process must authenticate
to use protected Gateway functions, such as sending chat prompts. Keep the
token private: anyone who obtains it may be able to use the Gateway. Browser
clients may also need device approval.

Where the Gateway listens determines which clients can reach it:

- **Host runtime:** AHI onboarding sets `gateway.bind` to `loopback` when it
  is unset. If it is already set differently, onboarding stops without changing
  that setting. A localhost Gateway is reachable on the host, but remote
  machines cannot connect directly. This checks saved configuration during
  onboarding; a running Gateway may need a restart, and later changes or
  command-line overrides can change its binding.
- **OpenShell runtime:** A fresh AHI configuration makes the Gateway listen on
  the sandbox's localhost, not the host's. The host or remote machines need an
  available access or forwarding path to reach it. Existing configuration is
  preserved.

A tunnel or proxy can make a localhost Gateway reachable from elsewhere, so
protect forwarding paths as well as the token. Token authentication protects
that Gateway; it does not prevent someone with sufficient system access from
starting a separate OpenClaw instance.

OpenClaw's default authentication limit is 10 failures in 60 seconds, followed
by a five-minute lockout. Ordinary localhost clients are exempt from lockout,
although failed attempts may be delayed. Browser-origin WebSocket connections
are not exempt, even on localhost. This limit does not block someone with a
valid token or replace network access controls.

Tool-loop detection uses OpenClaw's default thresholds and may interrupt
legitimate repetitive workflows. It is not a prompt-injection detector or an
authorization boundary. Explicitly setting `tools.loopDetection.enabled` to
`false` disables both rolling-history detection and OpenClaw's post-compaction
guard; per-agent settings can override the global setting.

In a new AHI OpenShell deployment, OpenClaw uses `/sandbox/workspace` for its
working files and `/sandbox/.openclaw` for its state. AHI enables
`tools.fs.workspaceOnly` by default, so supported file tools normally read,
create, and edit files only inside the workspace. OpenClaw may allow reads
from some other locations, such as skill files or attachments. Changing a
session's permissions can also change this restriction.

Shell commands, plugins, and other access paths are not confined by this
setting and may still reach files outside the workspace.

These safeguards reduce risk, but they have limits:

- **Untrusted content:** OpenClaw marks some external content as untrusted,
  but the agent may still follow malicious instructions. Not all content is covered.
- **Secrets:** Redaction masks some secrets; it does not remove all secrets or
  personal information.
- **Web access:** `web_fetch` blocks private and other restricted addresses by
  default. It does not restrict shell commands or other tools, and configured
  hostname exceptions can change what it allows.
- **OpenShell:** When used, it adds a separate isolation layer. Its default
  network policy does not allow general web access.

See the [OpenClaw prompt-injection guidance](https://github.com/openclaw/openclaw/blob/v2026.9.5/docs/gateway/security/prompt-injection.md).

Run the OpenClaw security audit to check your deployment. Review its findings
and address the warnings that apply to your setup.

For a host deployment, run:

```bash
openclaw security audit
```

For an OpenShell deployment, find the sandbox name and run the audit inside it:

```bash
openshell sandbox list
openshell sandbox exec --name YOUR_SANDBOX_NAME --no-tty --no-login-shell \
  -- /home/node/.local/bin/openclaw security audit
```

#### Built-in Hermes Safeguards

Hermes provides built-in safeguards in both host and OpenShell deployments.
Their behavior depends on the Hermes version and configuration. AHI adds a
file-write limit in both host and OpenShell deployments.

| Safeguard | AHI status | Security value |
| --- | --- | --- |
| Dangerous-command checks | Enabled by Hermes defaults. Approval settings can change the behavior. | Flags recognized risky commands for approval or denial; some destructive patterns are blocked. |
| Sensitive-file protection | Enabled by Hermes defaults for its file tools. | Blocks direct file-tool reads of recognized credential files and some writes to protected paths. |
| Project context checks | Enabled by Hermes for supported project context files. | Blocks known suspicious patterns in files such as `AGENTS.md` before loading them. |
| Web URL checks | Enabled by Hermes defaults for supported fetches. | Blocks private and other restricted destinations; local browsers and shell commands have different behavior. |
| MCP environment filtering | Enabled by Hermes for MCP subprocesses. | Limits inherited environment variables; explicitly configured values can still be passed. |
| File-write limit | By default, AHI uses the user's home directory (`$HOME`) on the host and `/sandbox` in a new OpenShell sandbox. | Normally limits the `write_file` and `patch` tools to files inside that directory. |

These safeguards reduce risk but do not prevent every unsafe action or prompt
injection. The file-write limit applies only to Hermes file tools; it does not
restrict reads, shell commands, or plugins. OpenShell adds a separate filesystem
and network isolation layer; filesystem enforcement depends on host support.
See the [Hermes security guide](https://github.com/NousResearch/hermes-agent/blob/2bd378ed1b8d6bf2192cb26e0a55ff3091e6bd19/website/docs/user-guide/security.md).

In testing with Hermes 0.23.0 and OpenShell 0.1.5, Hermes's fallback for
cleaning up child processes after an unexpected exit could not start because
process-group checks were denied. If Hermes exits unexpectedly, check for
remaining processes or stop the sandbox.

#### Built-in Deep Agents Code Safeguards

Deep Agents Code provides safeguards in both host and OpenShell deployments.
For a new Deep Agents Code profile, AHI adds these defaults:

- `startup.read_project_dotenv = false` prevents the project `.env` from
  changing the agent's environment. The profile's `~/.deepagents/.env` still
  loads. Projects that need their `.env` must opt in explicitly.
- `startup.yolo_switcher = false` removes YOLO from the keyboard approval-mode
  cycle. It does not prevent an explicit YOLO selection.

AHI does not add these settings to an existing `config.toml` or overwrite
existing choices. The operator can change them in the profile configuration;
environment variables and administrator policy can take precedence. Check the
effective settings with `dcode config get startup.read_project_dotenv` and
`dcode config get startup.yolo_switcher`.

Deep Agents Code also enables these protections by default:

- Interactive Manual mode asks for approval for configured sensitive actions,
  such as shell execution, file changes and URL fetching. Not every read needs
  approval; Auto and YOLO have different approval behavior.
- Non-interactive runs do not ask for human approval. Shell execution is
  disabled without an allow-list, but file changes and permitted network calls
  can run unattended. Permission hooks and configuration can change this behavior.
- `fetch_url` blocks private and other restricted destinations and rechecks
  redirects. It does not prevent disclosure to public sites or restrict shell
  commands and MCP servers.
- Project MCP servers and hooks require trust under their respective rules.
  Review them before approving; trusted tools and hooks can execute code.

These safeguards do not confine host file access to the project or reliably
prevent prompt injection. On the host, the agent has the user's OS permissions;
its local LangGraph server binds to loopback without authentication, so other
local processes may reach it. Protect local session data and use a separate user
or OpenShell for untrusted work. OpenShell adds a separate isolation layer;
AHI's OpenShell connect and onboarding commands also disable the interpreter.
See the [Deep Agents Code threat model](https://github.com/langchain-ai/deepagents/blob/577e3f1f2376f8522c47aedc9423de3805e9deb8/libs/code/THREAT_MODEL.md).

### Agent Sandboxing

Start with the [Agent Sandboxing getting started guide](./agentic-ai-security/agent-sandboxing.md#getting-started)
to install an agent, connect it to inference and verify its sandbox.
Sandboxing is opt-in through runtime selection; host deployment remains the
default. The installer supplies initial sandbox policies and inference
configuration so users do not need to author a policy to get started.

#### Applying security updates to an existing OpenShell sandbox

Rerunning onboarding or restarting an existing sandbox does not replace its
image or apply startup defaults that were introduced after it was created.
To apply new installer security defaults, remove only the affected sandbox and
reinstall it with the same agent:

```bash
./uninstall.sh --runtime openshell --harness <agent> --sandbox-only --yes
./install.sh --runtime openshell --harness <agent> --non-interactive
```

Use `openclaw`, `deepagents-code`, or `hermes` for `<agent>`. This recreates the
sandbox and provider for that agent while preserving shared inference and model
data. Sandbox removal deletes the sandbox state.

## Future Areas

Potential future areas include a dedicated prompt-protection integration and
PII masking. These are not implemented by AHI today, and no delivery schedule
is implied. They are distinct from the OpenClaw safeguards described above.

Sandboxing, prompt protection, and PII masking address different security
concerns and are intended to complement one another.

## Related Documentation

- [Agent Harness Installer](./index.md)
- [Known limitations](./known-limitations.md)
- [Uninstall and data removal](./get-started/uninstall.md)

<!--hide_directive
:::{toctree}
:hidden:

./agentic-ai-security/agent-sandboxing.md

:::
hide_directive-->
