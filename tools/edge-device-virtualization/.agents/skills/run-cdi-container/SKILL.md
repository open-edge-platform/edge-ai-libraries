---
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
name: run-cdi-container
description: Run a Docker container with an Intel GPU, an iGPU SR-IOV VF, or an NPU attached via CDI (--device intel.com/gpu=<name> / intel.com/npu=<name>) or via the device's /dev/dri nodes. Use when asked to run a container on a VF or give a container the GPU/NPU.
---

## Steps
1. **Pick the device.** List the names: `grep -E '^\s+- name:' /etc/cdi/intel.com-gpu.yaml /etc/cdi/intel.com-npu.yaml`. If the user did not say which one, show the list and ask.
2. **Run** with the image and command the user gave:
   ```
   docker run --rm --device intel.com/gpu=<name> <image> <command>
   docker run --rm --device intel.com/npu=<name> <image> <command>
   ```
   Without CDI, pass that device's nodes directly (they are listed under its name in the spec):
   `docker run --rm --device /dev/dri/cardN --device /dev/dri/renderDM <image> <command>`
3. **Verify:** `docker run --rm --device intel.com/gpu=<name> ubuntu:24.04 ls -l /dev/dri` shows only that device's nodes.

## Notes
- The Intel specs have no `all` entry; add one `--device` per device.
- Non-root user inside the container: add `--group-add <gid>`, where `<gid>` is the group of `/dev/dri/renderDM` on the host (`stat -c %g /dev/dri/renderDM`).
- Do not use `--privileged` or `-v /dev:/dev`; they expose every GPU instead of the chosen one.
- `unresolvable CDI devices`: the name is not in the spec, or Docker does not read `/etc/cdi`. Check with `show-cdi-sriov-status`.
