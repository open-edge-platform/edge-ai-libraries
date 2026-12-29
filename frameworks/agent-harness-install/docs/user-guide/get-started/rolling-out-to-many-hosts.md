<!--
  Copyright (C) 2026 Intel Corporation
  SPDX-License-Identifier: Apache-2.0
-->

# Rolling Out to Many Hosts

Install the same deployment on many hosts. Use one base profile for the
settings that every host shares. Use one small host override file for each host
or group of hosts.

## Before You Start

- Make a base profile. Export it from the [Web UI](./deployment-web-ui.md), or
  write it as described in [Deployment Profiles](./deployment-profiles.md).
- Have `ssh` access to each host.
- Use a checkout of the installer on each host, or the
  [standalone bootstrap](./run-without-a-checkout.md).

## Example Profiles

The `examples/profiles` directory has a working set:

```text
examples/profiles/
├── base.profile                  # agent, model, observability
└── hosts/
    ├── edge-small.profile        # smaller model, LAN address
    └── edge-openclaw.profile     # OpenClaw instead of Hermes, local-store telemetry
```

The Web UI exports the base profile. Write the host override files by hand.

- Order matters. The later file wins, so put the host override file last.
- An empty value in a host override file removes a key. `HARNESS_OBS_BACKEND=`
  does this in `edge-openclaw.profile`.
- Profiles never hold secrets. Set `HF_TOKEN` and similar variables in the
  environment of each host. They also override a profile value.
- Each host finds profile errors before it installs anything. A mistake in the
  file of one host does not affect the other hosts.

## Roll Out a Profile

1. Check what a host would get. Run this on any machine. It installs nothing,
   and it reports format errors in either file:

   ```bash
   ./install.sh --config base.profile --config hosts/edge-small.profile --print-config
   ```

   > **Warning:** A re-run on a host that already has a deployment updates it.
   > Check the host list before you continue.

2. Copy the profiles to each host and install there. Each host runs its own
   installer, so list the hosts yourself. Do not loop over a pattern:

   ```bash
   scp base.profile hosts/edge-small.profile <user>@<host>:
   ssh <user>@<host> './install.sh --config base.profile --config edge-small.profile --non-interactive'
   ```

   Without a checkout on the host, use the
   [standalone bootstrap](./run-without-a-checkout.md). Pass the same options
   after `bash -s --`.

## Verify

Check each host:

```bash
./install.sh status
```

## Remove a Host

> **Warning:** Uninstall removes the containers and data of the installer on
> that host.

Use the same files, so that custom names, ports, and paths match:

```bash
./uninstall.sh --config base.profile --config edge-small.profile --yes
```
