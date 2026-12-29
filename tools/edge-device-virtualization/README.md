<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Edge Device Virtualization

Device virtualization toolset for Intel edge platforms.
Use it to share the Intel iGPU (through SR-IOV virtual functions, VFs) and the NPU with containers via Container Device Interface (CDI) specs.

## What it produces

`make build-deb` builds a single Debian package, `dist/intel-edge-device-virtualization_<version>_amd64.deb`, containing:

- **Scripts** in `/opt/intel/edge/device-virtualization/scripts/`:
  - `container_setup_sriov.sh` – creates the maximum number of iGPU VFs and sets their scheduling parameters.
  - `provision-sriov/setup-sriov*.sh` – create 7 VFs, each script with a different `exec_quantum_ms` / `preempt_timeout_us` preset.
  - `provision-sriov/set-perf.sh` – sets the CPU governor to `performance` and tunes iGPU PF scheduling.
  - `cdi/intel-cdi-npu-generator.sh` – writes `/etc/cdi/intel.com-npu.yaml`.
  - `cdi/configure-docker-cdi.sh` – enables CDI in `/etc/docker/daemon.json`.
- **Bundled `intel-cdi-specs-generator-gpu`** from [intel-resource-drivers-for-kubernetes](https://github.com/intel/intel-resource-drivers-for-kubernetes); writes `/etc/cdi/intel.com-gpu.yaml`.
- **Agent skills** in `/opt/intel/edge/device-virtualization/.agents/skills/` to configure VFs, show CDI/SR-IOV status and run CDI containers.
- **systemd units and udev rule**:
  - `intel-sriov-vf.service` – creates the VFs at boot.
  - `intel-cdi-regenerate.service` / `.timer` – regenerate the CDI specs 30 s after boot and every 5 min.
  - `99-intel-cdi.rules` – regenerates the specs when an Intel GPU, VF or NPU appears or disappears.

Containers then request devices with `docker run --device intel.com/gpu=<name>` or `--device intel.com/npu=<name>`.

## Install, reboot, remove

- **Install** – enables the units, generates the CDI specs and, if Docker lacks `/etc/cdi`, enables CDI and restarts Docker. VFs are created only after a reboot; on SR-IOV capable hosts a notice is printed and a reboot is flagged (`/run/reboot-required`).
- **Reboot** – VFs are created and the specs regenerated.
- **Remove** – units are disabled; VFs stay until the next reboot, specs stay until purge.
- **Purge** – generated specs are deleted.

## Build and test

```bash
sudo make build-deps
make build-deb        # dev version; release: make build-deb PKG_VERSION=<semver>
make check-deb        # lintian
make test-container   # install/upgrade/remove/purge/reboot test in an Ubuntu 24.04 container
```

Run `make help` for all targets.
