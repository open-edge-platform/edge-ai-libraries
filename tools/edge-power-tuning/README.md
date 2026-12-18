<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Edge Power Tuning

Power and thermal tuning toolset for Intel edge platforms (tuned for Panther Lake).
Use it to set power/thermal profiles, generate load, and watch the result.

## What it produces

`make build-deb` builds a single Debian package, `dist/intel-edge-power-tuning_<version>_amd64.deb`, containing:

- **Scripts** in `/opt/intel/edge/power-tuning/scripts/`:
  - `set_power_profile.sh` – applies an intel_lpmd profile and a RAPL power cap (`LowPower` … `MaxPerformance`, or custom watts).
  - `set_thermal_profile.sh` – generates and applies a thermald config (`cool`, `warm`, `hot`, `thermal-max`, `custom`).
  - `pt_mon.sh` – turbostat-based power/temperature monitor.
  - `stress_gen.sh` – CPU/iGPU load via stress-ng.
  - `openvino_stress.sh` – AI inference load on CPU/GPU/NPU via OpenVINO `benchmark_app`.
- **Agent skills** in `/opt/intel/edge/power-tuning/.agents/skills/` that drive the scripts.
- **Bundled [intel-lpmd](https://github.com/intel/intel-lpmd)** with its systemd service, D-Bus config and man pages.

## Build and test

```bash
sudo make build-deps
make build-deb        # dev version; release: make build-deb PKG_VERSION=<semver>
make check-deb        # lintian
make test-container   # install/remove test in an Ubuntu 24.04 container
```

Run `make help` for all targets.
