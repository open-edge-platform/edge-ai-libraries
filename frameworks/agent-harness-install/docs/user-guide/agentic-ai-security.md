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
| [Built-in Harness Safeguards](#built-in-harness-safeguards) | Security safeguards provided by the selected agent | OpenClaw safeguards are documented below; Hermes and Deep Agents Code safeguards are not yet documented in this guide |
| [Agent Sandboxing](./agentic-ai-security/agent-sandboxing.md) | Run OpenClaw, Hermes, or Deep Agents Code in an OpenShell sandbox with restricted filesystem and network access | Available; OpenShell 0.1.5 on Linux with Docker |

### Built-in Harness Safeguards

#### Built-in OpenClaw Safeguards

AHI installs OpenClaw 2026.9.5 with the following built-in safeguards. Their
effective coverage depends on the runtime, active tool, input path, and
configuration. AHI configures gateway authentication for a fresh OpenShell
deployment, requires a localhost Gateway binding during host onboarding, and
enables tool-loop detection and workspace-only file tools by default; the other
safeguards below are provided by OpenClaw defaults.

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

Workspace-only file tools restrict supported file operations such as `read`,
`write` and `edit` to the configured workspace, with OpenClaw's applicable
read-root and session-policy exceptions. A fresh AHI OpenShell deployment
uses `/sandbox/workspace` as the OpenClaw workspace and stores its state under
`/sandbox/.openclaw`, outside that workspace. With `tools.fs.workspaceOnly`
enabled, supported file tools can normally read, create, and edit files in
`/sandbox/workspace` but cannot access that state.

Existing configurations are preserved and may still use `/sandbox` as their
workspace, placing `/sandbox/.openclaw` inside it. The new default does not
automatically migrate existing workspaces. Before changing one, back up needed
files and test your workflow: the agent will use the new workspace instead of
the old one.

This setting does not confine shell commands, plugins, or every other access
path; those may still reach state outside the workspace. Explicitly setting
`tools.fs.workspaceOnly` to `false` opts out; per-agent settings can override
the global setting.

Existing OpenShell sandboxes whose images predate these defaults do not receive
them automatically; see the [sandbox guide](./agentic-ai-security/agent-sandboxing.md) for image
migration and data-preservation considerations.

Wrapping does not cover every input or plugin path and is not a guarantee that
a model will ignore malicious instructions. Secret redaction is not complete
secret or PII protection. The `web_fetch` check does not govern shell commands
or other tools; hostname exceptions can change its behavior. OpenShell adds a
separate runtime boundary and its default network policy does not grant general
web access. See the [OpenClaw prompt-injection guidance](https://github.com/openclaw/openclaw/blob/v2026.9.5/docs/gateway/security/prompt-injection.md).

The installed OpenClaw version and configuration may differ on existing or
customized deployments. Run `openclaw --version` and `openclaw security audit`
in the agent's runtime to inspect the installed version and security posture.
Run `openclaw secrets audit --check` in the same runtime to inspect supported
credential locations for plaintext values, unresolved references, and other
secret configuration issues. This audit is read-only and runs on demand; review
its findings, including non-secret placeholders, before making changes.

Neither audit verifies prompt-injection resistance. OpenShell sandbox
deployments require running these commands inside the agent sandbox. For
example, read `name` and `gateway` from the OpenClaw profile at
`~/.agent-harness-install/openshell/openclaw/profile.json`, then substitute
them in the following command:

```bash
openshell sandbox exec --name <sandbox-name> --no-tty --no-login-shell \
  -g <gateway-name> -- openclaw security audit
```

Use the same command with `openclaw --version` to check the sandbox's version.

#### Built-in Hermes Safeguards

Hermes safeguards and their enablement status in AHI are not yet documented in this guide.

#### Built-in Deep Agents Code Safeguards

Deep Agents Code safeguards and their enablement status in AHI are not yet documented in this guide.

### Agent Sandboxing

Start with the [Agent Sandboxing getting started guide](./agentic-ai-security/agent-sandboxing.md#getting-started)
to install an agent, connect it to inference and verify its sandbox.
Sandboxing is opt-in through runtime selection; host deployment remains the
default. The installer supplies initial sandbox policies and inference
configuration so users do not need to author a policy to get started.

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
