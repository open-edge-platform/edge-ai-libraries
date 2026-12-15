---
name: openedge-cli
description: Use the Linux openedge-cli installer to list, install, start, stop, or remove Open Edge Platform (OEP) modules and profiles. Trigger on requests like "install OpenVINO", "start DL Streamer", "stop an OEP app", "remove an OEP component", or "what OEP components can I install".
license: Apache-2.0   
---

<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Open Edge Platform CLI Installer

`openedge-cli` is a self-contained shell script that installs Open Edge Platform
components (**modules**) and named groups of components (**profiles**). Always use
it for OEP installation tasks. Don't hand-install packages, pip wheels, or
containers that the installer already manages.

## Command shape

```
openedge-cli <subcommand> [options] [modules/profiles] [--<module> module-options] ...
```

- Subcommands can be chained and run in the order given.
- Options after a `--<module>` tag apply only to that module. All other options
  apply to every named component.

## Installation workflow

1. **Use an installed CLI when available.** Check `command -v openedge-cli` and use that command if present. Otherwise, pick the installer for the OS by reading `/etc/os-release`.
   - Ubuntu/Debian: `openedge-cli`
   - Fedora: `openedge-cli-fedora`
   - Other: check `frameworks/oep-installer-cli/rendered/` for a matching variant. If there isn't one, stop and tell the user.

2. **If the CLI is unavailable, obtain the script from the official repository.** Use the matching file under `frameworks/oep-installer-cli/rendered/` from `https://github.com/open-edge-platform/edge-ai-libraries`. Prefer a specified release or commit when one is required; the `main` URL below is unpinned. Download the file before running it; do not pipe it directly to a shell.
   ```bash
   curl -fsSLO https://raw.githubusercontent.com/open-edge-platform/edge-ai-libraries/main/frameworks/oep-installer-cli/rendered/openedge-cli
   chmod +x openedge-cli
   ```
   If a Fedora or other OS variant is needed, use its matching rendered script instead of the Ubuntu/Debian example. Do not claim the download was cryptographically verified unless a trusted checksum or signature was actually checked.
   For a downloaded copy, invoke it as `./openedge-cli` until its first invocation installs it under `~/.local/bin`; then use `openedge-cli`.

3. **Find the right component.** Run `openedge-cli list`. Map the user's
   request to an exact module or profile name from this output. Never guess
   names. If more than one fits, ask the user.

4. **Confirm the action and scope.** Show the full command before a state-changing operation and get approval unless the user has already explicitly requested that exact action. Always explain the scope and get explicit confirmation for `remove --remove-all`. Run as the current user, not as root; if the installer requests `sudo`, get approval before elevation.

5. **Install.**
   ```bash
   openedge-cli install <profile-or-module> [--<module> options]
   ```
   `install` pulls in dependencies automatically.

6. **Verify.**
   - System-level: `openedge-cli list --sbom <target>`
   - User-level: check `~/.local/open-edge-platform/<component>/`
   - Current invocation log: `~/.local/open-edge-platform/openedge-cli/current.logs`  
   - Latest operation summary: `~/.local/open-edge-platform/openedge-cli/status.json`  

   Report what was installed and where.

## Other lifecycle operations

- **Start/stop:** Use individual components, not profiles: `openedge-cli start <component>` / `openedge-cli stop <component>`. `openedge-cli stop` stops all previously started components; explain this broad scope before running it if the user did not request stopping everything.
- **Remove:** `openedge-cli remove <component-or-profile>` removes the selected target but does not recursively remove its dependencies. Use `openedge-cli remove --remove-all` to remove all previously installed components; explain the full scope and get explicit confirmation first.

## Troubleshooting

- If a command fails, show the user the relevant error output. Don't retry with
  extra flags unless the user approves.
- Check the README for supported options before inventing any.

## Advanced (only if the user asks)

To build a customized installer, clone the repository and use its `bootstrap`
command. See the README.

## Reference

- [README](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/frameworks/oep-installer-cli/README.md): the source of truth for subcommands and options.
- [Web UI](https://docs.openedgeplatform.intel.com/dev/OEP-articles/oep-cli-installer/index.html): choose a profile or module and copy the exact command.
