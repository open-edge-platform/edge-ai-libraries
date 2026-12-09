---
name: openedge-cli-windows
description: "Use only on native Windows to list, install, start, stop, or remove supported Open Edge Platform components with the Windows openedge-cli installer, including OpenVINO and DL Streamer. For Linux or WSL, use the Linux openedge-cli skill instead."
license: Apache-2.0
---

<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Open Edge Platform CLI Installer for Windows

Use this skill only in native Windows PowerShell. For Linux or WSL, use the
Linux `openedge-cli` skill and its installer instead.

## Workflow

1. Locate the installed `openedge-cli` command with `Get-Command openedge-cli`.
   If it is unavailable, obtain `frameworks/oep-installer-cli/rendered/openedge-cli.ps1`
   from the official `open-edge-platform/edge-ai-libraries` repository over HTTPS.
   Use a specified release or commit when required; do not describe the download
   as cryptographically verified unless a trusted checksum or signature was checked.
   Run the downloaded script with `setup` to install the command; setup updates
   the user PATH and PowerShell completion profiles. Do not bypass execution
   policies or organizational controls.
2. Run `openedge-cli list` and choose an exact supported component or profile.
   Do not assume Linux components are available on Windows.
3. Show the exact command and scope before a state-changing operation and obtain
   approval unless the user has already explicitly requested that exact action.
   Always explain the scope and get explicit confirmation for `remove --remove-all`.
   Run as the current user; if elevation is requested, get approval before proceeding.
4. Install with `openedge-cli install <component>` and pass component-specific
   options after `--<component>`. Use `--dry-run` to inspect the plan first.
5. Check the command result and, when applicable, run
   `openedge-cli list --sbom <component>`. Report the result and relevant paths.

## Commands

```powershell
openedge-cli list
openedge-cli install openvino --openvino --version 2026.3.0
openedge-cli install dlstreamer --dlstreamer --validate
openedge-cli start smart_classroom
openedge-cli stop smart_classroom
openedge-cli stop --stop-all
openedge-cli remove openvino
```

Use `list` and the component documentation to verify available versions and
options. Windows OpenVINO does not provide `--validate` through this installer.
Removal does not automatically remove a component's dependencies. Windows also
refuses to remove a component that is still required by installed apps; include
those dependent apps in the same `remove` command, or use `--remove-all` only
after explaining its scope and getting explicit confirmation. `stop --stop-all`
stops all previously started components.

## Locations and troubleshooting

- Installer state and logs: `$env:LOCALAPPDATA\open-edge-platform\openedge-cli`.   
- Current invocation log: `$env:LOCALAPPDATA\open-edge-platform\openedge-cli\current.logs`.   
- Latest operation results: `$env:LOCALAPPDATA\open-edge-platform\openedge-cli\status.json`.   
- Component workspaces: `$env:LOCALAPPDATA\open-edge-platform\<component>`.   
- Installed CLI: `$env:LOCALAPPDATA\Programs\openedge-cli`.   
  Do not retry with additional flags without approval.
- Do not bypass PowerShell execution policies or organizational controls.

See the component README for current requirements and supported options.  
