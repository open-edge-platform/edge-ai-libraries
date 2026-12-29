---
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
name: run-cdi-container
description: Run a Docker container with an Intel GPU, an iGPU SR-IOV VF, or an NPU attached via CDI (--device intel.com/gpu=<name> / intel.com/npu=<name>) or via the device's /dev/dri nodes. Use when asked to run a container on a VF or give a container the GPU/NPU.
---

## Steps
1. **Check status.** Run the `show-cdi-sriov-status` skill first and report any problems it finds (with the fix from that skill's Notes). Stop if a VF was requested but SR-IOV is not supported or the enabled VF count is 0. In that case, point to `configure-sriov-vfs`.
2. **Pick the device.** Use the device names from the status output, plus any enabled VFs not in the spec (`lspci -s 00:02`). If the user did not say which one, show the list and ask.
3. **Run** with the image and command the user gave. Name the container (`--name <ctr>`) and do not use `--rm`, so that it can still be inspected after it exits; add `-d` for long-running services. Choose how to attach the device:
   - **Device is in the CDI spec** and Docker reads `/etc/cdi`: use its CDI name.
     ```
     docker run --name <ctr> --device intel.com/gpu=<name> <image> <command>
     docker run --name <ctr> --device intel.com/npu=<name> <image> <command>
     ```
   - **Device is not in the spec, but is an enabled iGPU VF** (`0000:00:02.N`, `N` ≥ 1): pass its DRM nodes by PCI path. Resolve the symlinks so that the container gets the real `/dev/dri/*` names:
     ```
     docker run --name <ctr> \
       --device $(readlink -f /dev/dri/by-path/pci-0000:00:02.N-card) \
       --device $(readlink -f /dev/dri/by-path/pci-0000:00:02.N-render) \
       <image> <command>
     ```
     Tell the user that the spec is stale (`sudo systemctl start intel-cdi-regenerate.service`).
   - **Anything else** (not in the spec and not a VF): fail. The device may need extra nodes, mounts, or environment variables that only its spec defines. Do not guess.
4. **Verify:** `docker inspect --format '{{json .HostConfig.DeviceRequests}} {{json .HostConfig.Devices}}' <ctr>`. CDI shows a request with driver `cdi` and the CDI name; the path fallback shows the device nodes. Afterwards, remove a one-shot container with `docker rm <ctr>`.

## Notes
- The Intel specs have no `all` entry; add one `--device` per device.
- Non-root user inside the container: add `--group-add <gid>` for each distinct group that owns an attached device node on the host. Take the nodes from the device's `deviceNodes` in the spec, or from the paths passed with `--device`. Examples: `/dev/dri/renderD*` for a GPU or VF, `/dev/accel/accel*` for the NPU. Get the group with `stat -c %g <node>`.
- Do not use `--privileged` or `-v /dev:/dev`; they expose every GPU instead of the chosen one.
- `unresolvable CDI devices`: the name is not in the spec, or Docker does not read `/etc/cdi`. Check with `show-cdi-sriov-status`.
