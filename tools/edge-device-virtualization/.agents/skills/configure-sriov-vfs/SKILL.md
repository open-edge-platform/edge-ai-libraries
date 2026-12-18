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
5. **Confirm** before applying: changing the count removes the existing VFs, so containers or VMs using them lose their GPU (`docker ps` shows what is running).
6. **Apply** (root; check `sudo -n true` first and never ask for a password):
   - If current VFs > 0: `echo 0 | sudo tee <pf>/sriov_numvfs` (the kernel rejects changing one non-zero count to another).
   - `echo <N> | sudo tee <pf>/sriov_numvfs` (skip when `<N>` is 0).
7. **Verify:** `cat <pf>/sriov_numvfs` equals `<N>`, and `lspci -s 00:02` lists the iGPU plus `<N>` VFs. The CDI specs refresh by themselves within seconds; check with `show-cdi-sriov-status`.

## Notes
- The count is runtime only. At boot `intel-sriov-vf.service` enables the maximum (`sriov_totalvfs`) again; to keep a different count, disable it (`sudo systemctl disable intel-sriov-vf.service`) and set the count after each boot.
- On the out-of-tree `i915` SR-IOV driver, VFs also need auto-provisioning; use `sudo systemctl restart intel-sriov-vf.service` (maximum VFs) instead of step 6.
