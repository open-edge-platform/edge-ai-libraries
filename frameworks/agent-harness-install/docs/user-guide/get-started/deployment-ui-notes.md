<!--
  Copyright (C) 2026 Intel Corporation
  SPDX-License-Identifier: Apache-2.0
-->

# Deployment Profiles and Web UI: Design Notes

These notes explain why the deployment profile format and `./install.sh ui`
exist, what they do, and what they do not do. For usage, see
[Deployment Profiles](./deployment-profiles.md), [Web UI](./deployment-web-ui.md),
and [Rolling Out to Many Hosts](./rolling-out-to-many-hosts.md).

## Intent

The installer takes flags and environment variables. This works for one host.
It is hard to write down, review, and reuse a setup on many hosts this way. The
Web UI is a second front end to the same installer. It is not a second
installer.

- The user opens the Web UI from a clone, or through the standalone `curl`
  bootstrap. The user picks the deployment options and gets a **profile file**
  that records the choices.
- The profile is the input for any number of systems. The user applies it in
  the Web UI, or passes it to the installer script with `--config`. A profile
  from the Web UI and a profile written by hand work the same way.
- For a fleet, a **base profile** holds the settings that every host shares. A
  small **host override file** holds what differs on one host. Write the host
  override files by hand.

The Web UI helps you build and apply profiles. The script and a text editor can
do everything that the Web UI does.

## Architecture

The Web UI has two parts: the UI Server and the Browser Page. The diagram shows
them with the installer and the profile files.

![Architecture of the Web UI: the user starts the UI Server or the Installer, and both use Profile Files](../_assets/deployment-ui-architecture.drawio.svg)

Blue boxes do the work. Aqua boxes are the page and the files. The gray box is
the user, outside the product.

- **User.** The user runs `./install.sh ui`. Scripts and CI skip the Web UI and
  run `./install.sh --config <file>`.
- **UI Server.** A Python server that listens on loopback only. It serves the
  Browser Page, answers its requests, and streams the output of a run. It
  starts the installer and writes the profile files.
- **Browser Page.** Static HTML, CSS, and JavaScript, with no framework and no
  build step. The user opens the single-use link that the UI Server prints.
- **Installer.** The bash scripts `install.sh` and `uninstall.sh`. The loader
  in `scripts/lib/config.sh` reads the profiles. The UI Server uses `--config`
  to run it and `--print-config` to preview the settings.
- **Profile Files.** A base profile and optional host override files, as
  `KEY=VALUE` lines on the file system. The UI Server writes them and exports
  them as a zip. The Installer reads them.

## Design Decisions

- **One source of truth.** The loader of the installer (`scripts/lib/config.sh`)
  reads the profiles. The Web UI does not repeat the install logic. It writes
  profiles and starts `install.sh` with `--config`. The real loader checks each
  preview, so the Web UI shows what the installer applies.
- **Data, not code.** A profile is plain `KEY=VALUE` lines. The installer parses
  it and never sources it, so a shared profile cannot run commands.
- **No secrets in profiles.** The installer refuses tokens, API keys, and
  credentials in URLs. It also refuses installer-source overrides and the
  `*_ALLOW_UNVERIFIED_*` switches. Users copy and share profiles, so secrets
  stay in the environment of each host.
  - The Web UI has no token field.
  - For a gated model, export `HF_TOKEN` before `./install.sh ui`. The installer
    that a run starts inherits it.
- **Same precedence everywhere.** The order is: command-line flag, environment,
  later profile, earlier profile, built-in default. A host override file is a
  later profile.
- **Loader before libraries.** The libraries set their defaults from the
  environment when the shell sources them. The installer loads profiles before
  that step, so a profile applies to every setting in the same way.
- **Standard library only.** The Web UI needs `python3` and nothing else. It
  runs on a fresh host without a package install.
- **Local and single-user.** The UI Server listens on loopback only.
  - It uses a single-use login link and checks the Host and Origin headers.
  - It serves a fixed set of static files and starts only argument lists that it
    builds.
  - It runs one job at a time.
  - To use it on a remote host, forward the port over `ssh`.
- **Hardware at a glance.** The header shows what the host has.
  - It shows the CPU, and if an Intel GPU and an Intel NPU are present. It also
    shows the Docker and Python checks.
  - The Web UI reads the hardware from `/sys`, as the installer does when it
    finds the GPU render nodes.
  - The installer serves the model on the GPU when it finds one. Otherwise it
    uses the CPU. It does not use the NPU yet, and the chip says so.
- **Quick Setup first.** The form always shows the three settings that most
  deployments need: agent harness, agent isolation, and model.
  - Isolation is the choice between the host and an OpenShell sandbox. The
    settings of the sandbox are in a "Security options" section. Later security
    options will go there.
  - One "Show advanced settings" button hides everything else, in short
    sections.
  - A field that applies to one option only appears for that option. An example
    is the download settings for a remote model hub. The profile never holds a
    hidden field.
  - The advanced area opens by itself when an imported profile sets an advanced
    value, or when a validation error is inside it.
- **Mistakes are caught early.** The Web UI and the installer both check the
  rules that cross fields before the install starts. One example is that an
  observability endpoint needs the Jaeger backend. Such a rule blocks an
  install and an export only. Status and Uninstall still work for a deployment
  with inconsistent settings.
- **The Web UI shows what the installer recorded.** The deployment chip reads
  the state directory of the installer.
  - It shows every host agent that the installer installed (`host-agents`).
  - It shows each OpenShell sandbox that has provider and profile records and
    whose creation finished. A `sandbox-pending` marker exists from before the
    provider record is written until the create succeeds, so a failed create
    never counts as installed.
  - A command with the same name on `PATH` does not count.
  - Uninstall from the Web UI keeps the downloaded models, unless you clear
    "Keep downloaded models". This is safer than the default of the command
    line, which deletes them.
- **A finished run says what happened.** When a run ends, the Run section shows
  a result card.
  - The card says if the run succeeded, failed, or stopped. For a failed run, it
    shows the first `[ERROR]` line.
  - After an install, the card shows these items:
    - the agent, the isolation, and the model
    - the addresses of the Inference Router and the model server
    - a Jaeger UI link, when the profile starts Jaeger
  - To check the deployment, select Status and run it. The result of a status
    check for the same deployment joins the install card. The addresses come
    from the profile, the environment of the UI Server, and the host that an
    earlier install saved. The installer resolves them in the same way.
  - The card is not a health check. Use Status for that. The card also appears
    again after a page reload.
- **Help stays out of the way.** The explanation for a setting or a section is
  behind its (i) button.
  - It appears on hover or keyboard focus. The same text is the accessible name
    of the button.
  - Errors, warnings, the reasons for required settings, and the `sudo` command
    stay on screen.
  - When you change the action (Install, Status, or Uninstall), the Web UI
    clears the previous output and result card. It keeps them while a run is
    still going.

## Scope

In scope:

- Build, import, and export a profile.
- Preview the effective settings.
- Run install, status, and uninstall on the machine that runs the Web UI.
- Set the install-time observability keys (`HARNESS_OBS_*`).

Not in scope:

- Driving other hosts. The Web UI does not connect to remote machines. Copy the
  export to each host and apply it there. See
  [Rolling Out to Many Hosts](./rolling-out-to-many-hosts.md).
- Storing or managing secrets.
- A multi-user service, or a service that is open to the network.
- Replacing the command line. New installer options appear in profiles first.
  The Web UI follows through a schema. A test keeps the schema equal to the
  allowed keys of the loader.

Possible later work:

- User-defined OpenShell sandbox egress rules (network and file access) in the
  Web UI and in profiles.
- A button on the result card that opens a browser chat page for the installed
  agent.

## Keeping It Consistent

- The list of profile keys is in `scripts/lib/config-keys`, one key on each line.
  A trailing `flag` marks a switch that accepts only `1`. The shell loader and
  the UI Server both read that file.
- The field schema of the Web UI in `scripts/ui/server.py` must list the same
  keys. The UI Server refuses to start when the lists differ, and
  `test/ui-test.py` fails.
- Tests cover the rules that exist in both the shell and the Web UI
  (observability combinations) on both sides.
- The example profiles are in `examples/profiles`. The runtime tests and the Web
  UI tests load them, so they cannot drift from the format.
