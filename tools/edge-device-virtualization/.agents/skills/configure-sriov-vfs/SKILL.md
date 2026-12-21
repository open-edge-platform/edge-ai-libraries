---
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
name: configure-sriov-vfs
description: Set the number of SR-IOV virtual functions (VFs) on the Intel iGPU. Checks that the CPU has an iGPU and how many VFs it supports, asks the user how many to enable (default the maximum, invalid value fails), applies it and verifies. Use when asked to enable, change, or disable iGPU VFs.
---

## Steps
`<pf>` = `/sys/bus/pci/devices/0000:00:02.0`.

1. **iGPU:** `lspci -nn -s 00:02.0`. Expect an Intel (`8086`) VGA/Display controller. If there is none, stop: no iGPU.
2. **Supported VFs:** `cat <pf>/sriov_totalvfs`. If the file is missing, stop: SR-IOV not available (enable SR-IOV and VT-d in BIOS, boot with `intel_iommu=on`, use a driver with SR-IOV support).
3. **Current VFs:** `cat <pf>/sriov_numvfs`.
4. **Ask the user** how many VFs they want (`1`–`<totalvfs>`, or `0` to disable).
   - No number / "don't know": use `<totalvfs>`.
   - Not an integer, or outside `0`–`<totalvfs>`: fail and change nothing.
5. **Check VF users** (when current VFs > 0): the kernel cannot remove a VF that is still open and fails with `Device or resource busy`. Find users with `docker ps` and `sudo lsof /dev/dri/* /dev/vfio/* 2>/dev/null` (VMs hold VFs through `/dev/vfio`). List them and ask the user to stop them, or to confirm that you may stop them. Do not stop anything without confirmation. If anything is still running, stop and change nothing.
6. **Apply** (root; check `sudo -n true` first and never ask for a password). Each write can take tens of seconds, so use a long command timeout (at least 120 s) and do not cancel it early:
   - If current VFs > 0: `echo 0 | sudo tee <pf>/sriov_numvfs` (the kernel rejects changing one non-zero count to another).
   - `echo <N> | sudo tee <pf>/sriov_numvfs` (skip when `<N>` is 0).
   - On `Device or resource busy`: a VF is still in use. Repeat step 5, then retry. Do not force it (for example, by unbinding drivers).
7. **Verify:** `cat <pf>/sriov_numvfs` equals `<N>`, and `lspci -s 00:02` lists the iGPU plus `<N>` VFs. The CDI specs refresh by themselves within seconds; check with `show-cdi-sriov-status`.

## Notes
- The count is runtime only. At boot `intel-sriov-vf.service` enables the maximum (`sriov_totalvfs`) again; to keep a different count, disable it (`sudo systemctl disable intel-sriov-vf.service`) and set the count after each boot.
- On the out-of-tree `i915` SR-IOV driver, VFs also need auto-provisioning; use `sudo systemctl restart intel-sriov-vf.service` (maximum VFs) instead of step 6.
