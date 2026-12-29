<!--
  Copyright (C) 2026 Intel Corporation
  SPDX-License-Identifier: Apache-2.0
-->

# Web UI

Start the Web UI to build a profile, preview its settings, and run the
installer on this host. The [design notes](./deployment-ui-notes.md) explain
what the Web UI is for and what it does not do.

## Before You Start

- Use a checkout of the installer, or the
  [standalone bootstrap](./run-without-a-checkout.md).
- Install `python3`. The Web UI needs nothing else.
- For a gated Hugging Face model, get an `HF_TOKEN`. A token also removes the
  "unauthenticated requests to the HF Hub" warning and its lower rate limits.

## Start the Web UI

The Web UI has no field for secrets, and profiles never store them. Export the
token in the terminal before you start the Web UI. The installer that a run
starts inherits the environment. Environment variables still override profile
values, as with `--config`.

> **Warning:** A run needs passwordless `sudo`. When `sudo` asks for a
> password, the page shows a command that adds the rule
> `<user> ALL=(ALL) NOPASSWD:ALL` in `/etc/sudoers.d/ahi-ui`. The rule lets your
> user run every command with `sudo` without a password until you remove it.

1. Optional: export the token.

   ```bash
   export HF_TOKEN=<token>
   ```

2. Start the Web UI:

   ```bash
   ./install.sh ui [--port <n>] [--no-browser]
   ```

3. Open the single-use link that the server prints. The server listens on
   `127.0.0.1` only. To reach it from another machine, forward the port first:

   ```bash
   ssh -L <port>:127.0.0.1:<port> <user>@<host>
   ```

4. In the page, build a profile and preview the settings that the installer
   would apply.
5. Run install, status, or uninstall on this machine.
6. If the page shows a `sudo` command, run it in your terminal. A run cannot
   type a password, and it does not share the `sudo -v` ticket of your
   terminal.
7. To use the profile on other hosts, export the files as a zip.

The Web UI writes private profile files and starts the installer with
`--config`. It never builds a shell command line. It runs one job at a time.
Stop ends the process group of the run.

## Verify

When a run ends, a result card shows if the run succeeded, failed, or stopped.
After an install, the card lists the Inference Router and model server
addresses and the command that opens the agent in a terminal. Click "Check
status" to run the status check.

## Clean Up

When you are done, remove the `sudo` rule:

```bash
sudo rm /etc/sudoers.d/ahi-ui
```

## Next Steps

- [Rolling Out to Many Hosts](./rolling-out-to-many-hosts.md): copy
  `base.profile` from the zip to each host, and add a host override file for
  the settings that differ.
- [Deployment Profiles](./deployment-profiles.md): the profile format.
