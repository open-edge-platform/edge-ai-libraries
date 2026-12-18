---
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
name: show-cdi-sriov-status
description: Show the current CDI and iGPU SR-IOV configuration (read-only) - which CDI spec dirs Docker reads, the Intel specs in /etc/cdi and their device names, whether the CPU has an iGPU, and how many SR-IOV VFs are enabled vs supported. Use when asked what CDI devices or VFs are configured.
---

## Steps
All read-only; no `sudo` needed.

### CDI
1. Docker: `docker info --format '{{json .CDISpecDirs}}'` (should include `/etc/cdi`).
2. Specs: `ls -l /etc/cdi/`, then `cat /etc/cdi/intel.com-gpu.yaml /etc/cdi/intel.com-npu.yaml`.
   Each `- name:` entry is a device a container can request as `intel.com/gpu=<name>` / `intel.com/npu=<name>`.

### SR-IOV
1. iGPU: `lspci -nn -s 00:02.0`. Expect an Intel (`8086`) VGA/Display controller. If there is none, report "no iGPU" and stop.
2. Supported VFs: `cat /sys/bus/pci/devices/0000:00:02.0/sriov_totalvfs`. If the file is missing, SR-IOV is not available (BIOS SR-IOV/VT-d off, no `intel_iommu=on`, or the driver lacks SR-IOV).
3. Enabled VFs: `cat /sys/bus/pci/devices/0000:00:02.0/sriov_numvfs`.

## Report

| Item | Value |
|---|---|
| Docker CDI dirs | `<list>` / Docker not installed |
| Spec files | `<files in /etc/cdi>` |
| GPU devices | `intel.com/gpu=<name>` → `<nodes>` |
| NPU devices | `intel.com/npu=<name>` → `<nodes>` / none |
| iGPU | `<lspci line>` / none |
| VFs enabled / supported | `<numvfs> / <totalvfs>` / not supported |

## Notes
- The GPU spec should list the iGPU plus one entry per enabled VF. If it does not, refresh it: `sudo systemctl start intel-cdi-regenerate.service`.
- Docker without `/etc/cdi` in its spec dirs is older than 28.3: run `sudo /opt/intel/edge/device-virtualization/scripts/cdi/configure-docker-cdi.sh`.
