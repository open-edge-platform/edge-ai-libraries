<!--
  Copyright (C) 2026 Intel Corporation
  SPDX-License-Identifier: Apache-2.0
-->

# Deployment Profiles

Save your install choices in a profile file and reuse it on many hosts. This
page covers the profile format and the install-time observability keys.

## Before You Start

- Use a checkout of the installer, or the
  [standalone bootstrap](./run-without-a-checkout.md).
- Decide which install options to save. `./install.sh --help` lists them.

## Profile Format

A profile is plain `KEY=VALUE` lines. The keys are the environment variable
names that `./install.sh --help` lists:

```text
# Base profile shared by every host
HARNESS_AGENT=hermes
HARNESS_HF_MODEL=Qwen/Qwen3-8B
HARNESS_MODEL_PRECISION=int4
HARNESS_OVMS_EXTRA_ARGS="--log_level DEBUG"
```

- You can repeat `--config`. A later file wins over an earlier one, so a host
  override file can follow the base profile.
- An empty value (`HARNESS_ADVERTISED_HOST=`) removes a key that an earlier file
  set.
- The order of precedence is: command-line flag, environment variable, profile,
  built-in default.
- The installer parses a profile as data. It never sources the file.
- Values are literal (no `$` or backticks), and values with spaces need quotes.
  The installer refuses unknown keys, duplicate keys, and malformed lines.
- A profile must be a regular file. It cannot be a symlink, and its group and
  other users cannot have write access. You or root must own it, and it must be
  under 64 KiB. Run `chmod 600 <file>` after you copy or unzip a profile.
- The installer does not accept secrets (tokens, API keys, credentials in
  URLs), installer-source overrides, or the `*_ALLOW_UNVERIFIED_*` switches.
  Keep them in the environment.

## Use a Profile

1. Preview the settings. This installs nothing. It shows the settings that the
   installer would apply and the file of each one:

   ```bash
   ./install.sh --config fleet.profile --print-config
   ```

2. Install with the profile:

   ```bash
   ./install.sh --config fleet.profile --non-interactive
   ```

## Observability in a Profile

A full install can turn on telemetry at its end, so a fleet comes up with
telemetry already running. These keys apply to `./install.sh` without a
subcommand:

```text
HARNESS_OBS_ENABLE=1
HARNESS_OBS_TARGET=all
HARNESS_OBS_BACKEND=jaeger
HARNESS_OBS_CONTENT=off
```

- `HARNESS_OBS_ENABLE=1` makes the installer run
  `./install.sh observability enable` after it installs the agent.
- `HARNESS_OBS_TARGET` (default `all`), `HARNESS_OBS_BACKEND`,
  `HARNESS_OBS_ENDPOINT`, and `HARNESS_OBS_CONTENT` map to the `--target`,
  `--backend`, `--endpoint`, and `--content` options. The installer refuses them
  without `HARNESS_OBS_ENABLE=1`.
- The installer finds these combinations before it installs anything, because
  the command would refuse them:
  - an endpoint without `HARNESS_OBS_BACKEND=jaeger`
  - harness options with `HARNESS_OBS_TARGET=router`
  - the harness target with dcode
  - a Jaeger preview with OpenClaw
- If enabling fails, the install has already finished. The error prints the
  `observability enable` command to retry.
- The Web UI shows these keys in its Observability group.

## Verify

Check the health of the deployment:

```bash
./install.sh status
```

The command is read-only. It reports the health of the host, OVMS and the
Router, and the agent.

## Remove a Deployment

> **Warning:** Uninstall removes the containers and data of the installer. Check
> the profile before you run it.

`uninstall.sh` accepts the same `--config` option, so custom container names,
ports, and paths still match:

```bash
./uninstall.sh --config fleet.profile --yes
```

## Next Steps

- [Web UI](./deployment-web-ui.md): build and run a profile in a browser.
- [Rolling Out to Many Hosts](./rolling-out-to-many-hosts.md): use one base
  profile and a host override file for each host.
- [Design Notes](./deployment-ui-notes.md): why profiles and the Web UI exist.
