<!--
  Copyright (C) 2026 Intel Corporation
  SPDX-License-Identifier: Apache-2.0
-->

# Deployment Profiles and Web UI: Design Notes

These notes record why the deployment profile format and `./install.sh ui`
exist, what they are meant to do, and what they deliberately do not do. For
usage, see [Deployment Profiles](../get-started.md#deployment-profiles).

## Intent

The installer is driven by flags and environment variables. That works for one
host, but it makes a repeatable setup hard to write down, review and reuse on
many hosts. The UI is an alternative front end to the same installer, not a
second installer:

- A user opens the UI (from a clone, or through the standalone `curl`
  bootstrap), picks the deployment options they want, and gets a **profile
  file** that records those choices.
- The profile is the input for installing on any number of systems, either
  from the UI or by passing it to the installer script with `--config`. A
  profile built in the UI and one written by hand are interchangeable.
- For a fleet, a **base profile** holds what every host shares, and a small
  **override file per host** (written by hand) holds what differs.

The UI is a convenience for building and applying profiles. Everything it can
do is also possible with the script and a text editor.

## Design decisions

- **One source of truth.** The installer's own loader (`scripts/lib/config.sh`)
  reads profiles. The UI never re-implements install logic; it writes profiles
  and starts `install.sh` with `--config`. Its previews are checked by the
  real loader, so what the UI shows is what the installer applies.
- **Data, not code.** A profile is plain `KEY=VALUE` lines.
  It is parsed, never sourced, so a shared profile cannot run commands.
- **No secrets in profiles.** Tokens, API keys and credentials in URLs are
  refused, as are installer-source overrides and the `*_ALLOW_UNVERIFIED_*`
  switches. Profiles are meant to be copied and shared; secrets stay in each
  host's environment, so the UI has no token field (export `HF_TOKEN` before
  `./install.sh ui` for gated models; the installer a run starts inherits it).
- **Same precedence everywhere.** Command-line flag, then environment, then a
  later profile, then an earlier profile, then the built-in default. A
  per-host file is just a later profile.
- **Loader before libraries.** The libraries fix their defaults from the
  environment when they are sourced, so profiles are loaded before that
  happens. This is why the profile applies to every setting uniformly.
- **Standard library only.** The UI needs `python3` and nothing else, so it
  can run on a fresh host without a package install.
- **Local and single-user.** The server listens on loopback only, uses a
  single-use login link, checks Host and Origin, serves a fixed set of static
  files and starts only argument lists it builds itself. It runs one job at a
  time. To use it on a remote host, forward the port over `ssh`.
- **Hardware at a glance.** The header shows the CPU and whether an Intel GPU
  and an Intel NPU are present, next to the Docker and Python checks. They are
  read from `/sys` the way the installer finds its GPU render nodes. The
  installer serves the model on the GPU when one is found and on the CPU
  otherwise; it does not use the NPU yet, and the chip says so.
- **Quick Setup first.** The form always shows the three settings most
  deployments need (agent harness, agent isolation and model). Isolation is
  the choice between running the agent on the host and in an OpenShell
  sandbox; the sandbox's own settings sit in a "Security options" section, where
  later security options will go. Everything else sits behind one "Show
  advanced settings" button, in short sections, and a field
  that only applies to a chosen option (for example the model download
  settings for a remote model hub) appears only then. Hidden fields are never
  written to the profile. The advanced area opens by itself when an imported
  profile sets an advanced value or when a validation error is inside it.
- **Mistakes are caught early.** Cross-field rules, such as an observability
  endpoint needing the Jaeger backend, are checked in the UI and again by the
  installer, before anything is installed. Such a rule blocks an install and
  an export only; Status and Uninstall still work for a deployment whose
  settings are inconsistent.
- **What is shown as installed is what the installer recorded.** The
  deployment chip reads the installer's state directory: every host agent the
  installer installed (`host-agents`), and each OpenShell sandbox whose
  provider and profile records exist and whose creation finished (a
  `sandbox-pending` marker is present only while a create is running or after
  it failed). A command of the same name on `PATH` does not count. Uninstall
  from the UI keeps downloaded models unless "Keep downloaded models" is
  cleared, which is safer than the command line default of deleting them.
- **A finished run says what happened.** When a run ends, the Run section
  shows a result card: succeeded, failed or stopped, the first `[ERROR]` line
  of a failed run, and, after an install, the agent, the isolation, the model,
  the Inference Router and model server addresses, a Jaeger UI link when the
  profile starts Jaeger, and the command that opens the agent in a terminal
  (`connect` for an OpenShell sandbox). A "Check status" button runs the status
  check. The addresses come from the profile, the server's environment and the
  host saved by an earlier install, the same way the installer resolves them;
  the card is not a health check, which is what Status is for. The card is
  also shown again after a page reload.
- **Help stays out of the way.** The explanation for a setting or a section
  is behind its (i) button and appears on hover or keyboard focus; the same
  text is the button's accessible name. Errors, warnings, the required-setting
  reasons and the sudo command stay on screen. Changing the action
  (Install, Status, Uninstall) clears the previous output and result card,
  unless a run is still going.

## Scope

In scope:

- Building, importing and exporting a profile.
- Previewing the effective settings.
- Running install, status and uninstall on the machine the UI runs on.
- Install-time observability settings (`HARNESS_OBS_*`).

Not in scope:

- Driving other hosts. The UI does not connect to remote machines; the export
  is copied to each host and applied there (see
  [Rolling out to many hosts](../get-started.md#rolling-out-to-many-hosts)).
- Storing or managing secrets.
- A multi-user or network-exposed service.
- Replacing the command line. New installer options appear in profiles first;
  the UI follows through a schema that a test keeps equal to the loader's
  allowed keys.

Possible later work: user-defined OpenShell sandbox egress rules (network and
file access) in the UI and in profiles, and a button on the result card that
opens a browser chat UI for the installed agent.

## Keeping it consistent

- The list of profile keys lives in `scripts/lib/config-keys`, one key per
  line (a trailing `flag` marks a switch that accepts only `1`). The shell
  loader and the UI server both read that file. The UI's field schema in
  `scripts/ui/server.py` must list the same keys: the server refuses to start
  when they differ, and `test/ui-test.py` fails too.
- Rules that exist in both the shell and the UI (observability combinations)
  are tested on both sides.
- Example profiles live in `examples/profiles` and are loaded by the runtime
  tests and the UI tests, so they cannot drift from the format.
