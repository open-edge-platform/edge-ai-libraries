<!--hide_directive
```{eval-rst}
.. meta::
   :description: Overview of the agentic AI security features available in Agent Harness Installer, starting with agent sandboxing in OpenShell.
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

Agent Harness Installer starts with agent sandboxing. This documentation
will grow as additional security capabilities are implemented.

## Available Security Features

| Feature | Scope | Status |
| --- | --- | --- |
| [Agent Sandboxing](./agentic-ai-security/agent-sandboxing.md) | Run OpenClaw, Hermes, or Deep Agents Code in an OpenShell sandbox with restricted filesystem and network access | Available; OpenShell 0.1.5 on Linux with Docker |

Start with the [Agent Sandboxing getting started guide](./agentic-ai-security/agent-sandboxing.md#getting-started)
to install an agent, connect it to inference and verify its sandbox.
OpenShell sandboxing is the default for fresh supported agent deployments.
Host mode remains available only as an explicit `--runtime host` opt-out and
does not provide OpenShell's filesystem and network boundaries. The installer
supplies initial sandbox policies and inference configuration so users do not
need to author a policy to get started.

OpenShell is a security baseline, not a claim that every security requirement
is met. The qualification still identifies open decisions for read-only mount
semantics and gateway privilege, plus unimplemented or unassessed controls such
as restricted build tools, inference mTLS, hardware encryption, and PII
protection. Review the [Known Limitations](./known-limitations.md) before
deployment.

## Future Areas

Potential future areas include prompt protection and PII masking. They are not
implemented security features of this integration today, and no delivery
schedule is implied.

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
