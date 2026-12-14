> **DEMO ONLY — NOT FOR PRODUCTION USE.** These materials are for
> demonstration/evaluation only; use synthetic data in isolated test environments,
> and do not connect to live business/payment systems or use real sensitive data.

# agent-install-omix

Host provisioning for **Ubuntu 24.04 LTS and later (26.04 LTS recommended)** for **Intel GPUs**
(Arc Pro, Battlemage, **future silicon such as CRI**, and other `xe`/`i915` devices) to run
**OMIX / XPU containers** and, by default, install **native host `intel-omix`**.

When PCI device IDs match (Arc Pro B60/B70, etc.), the **GPU offline bundle** is
**downloaded and extracted** for Tier 0 baseline (`tools/`, `scripts/`, reference CSVs).
The bundle’s **`installer.sh` (.deb packages)** runs only on **Ubuntu 24.04.3 or 24.04.4**.
On **26.04+**, host `intel-omix` provides the driver stack; bundle `.debs` stay on disk
uninstalled. All configs still get podman + `intel-omix`.

## Usage

```bash
sudo ./agent-install-omix.sh
sudo FORCE=0 ./agent-install-omix.sh
sudo AGENT_INSTALL_APT_ONLY=1 ./agent-install-omix.sh   # PACKAGES only (no Intel/bundle steps)
```

When the host was prepared earlier, `./install.sh` (bootstrap / `agent setup` / `demo setup`)
re-runs **apt-only sync** automatically so new entries in the installer's `PACKAGES` list
(e.g. `yq`) are installed without a full host setup. Set `INSTALL_SKIP_HOST_APT_SYNC=1` to disable.

## What it installs

- **Default (Ubuntu 24.04+):** `intel-omix` ([Intel guide](https://dgpu-docs.intel.com/installation-guides/installing-omix.html))
- **Container runtime:** podman stack, `linux-firmware`, `git`
- **Podman short names:** drop-in under `/etc/containers/registries.conf.d/` so `intel/…` images resolve via `docker.io` (needed for `podman-docker` / `02-local-inferencing/deploy.sh`)
- **Agent E2E benchmark deps:** `tesseract-ocr` plus `python3-venv` — the generic metapackage that enables `python3 -m venv` for the distro's default `python3` (no per-version `python3.X-venv` pin). `../03-benchmarking` builds its `.venv` with that same `python3`.
- **Optional GPU offline bundle:** matching GPU PCI ID — benchmark payload on 24.04+; full `.deb` installer on 24.04.3/24.04.4 only

**Reboot** recommended after `intel-omix` and/or GPU offline bundle kernel packages.

## GPU offline benchmark bundle

Built-in PCI IDs for the current vendor bundle include **8086:e211 / e223** (Arc Pro B60/B70).
For **future GPUs** (e.g. CRI):

```bash
sudo INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS="abcd,ef01" ./agent-install-omix.sh

sudo INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS_OVERRIDE=1 \
  INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS="abcd" ./agent-install-omix.sh
```

Legacy env names **`INTEL_PLATFORM_GPU_PCI_DEVICE_IDS`** and **`FORCE_BMG_REINSTALL`** still work.

```mermaid
flowchart TD
    A["agent-install-omix.sh"] --> B["podman + intel-omix"]
    B --> C["GPU PCI ID match?"]
    C -->|"GPU match"| D["Extract benchmark payload"]
    D -->|"24.04.3/24.04.4"| E["Run installer.sh debs"]
    D -->|"else e.g. 26.04"| F["Skip debs; intel-omix only"]
    E --> G["Readiness verify"]
    F --> G
```

```bash
./benchmark.sh baseline
# or: BENCH_PLATFORM_PACKAGE_ROOT=/opt/intel/multi-arc-bmg-offline-installer ./benchmark.sh baseline
```

## Options

| Variable | Default | Purpose |
|----------|---------|---------|
| `SETUP_PODMAN_UNQUALIFIED_REGISTRIES` | `1` | Write `docker.io` into Podman `unqualified-search-registries` |
| `INSTALL_NATIVE_OMIX` | `1` | Host `intel-omix` on Ubuntu 24.04+ |
| `INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS` | (none) | Extra PCI dev IDs for GPU offline bundle |
| `INTEL_GPU_OFFLINE_BUNDLE_PCI_DEVICE_IDS_OVERRIDE` | `0` | Use only env IDs, not built-in defaults |
| `FORCE_GPU_OFFLINE_BUNDLE_REINSTALL` | `0` | Re-run bundle (aliases: `FORCE_PLATFORM_*`, `FORCE_BMG_*`) |
| `INSTALL_NATIVE_OMIX=0` | — | Container-only host |
| See script header | — | OMIX dev pkg, legacy UMD, proxy, render group, … |

## GPU container

```bash
podman run --device /dev/dri \
  -v /dev/dri/by-path:/dev/dri/by-path \
  --group-add keep-groups \
  ... <omix-image>
```

## Hermes

Install vanilla Hermes and point it at your local vLLM model. See
[`hermes-install-intel.md`](./hermes-install-intel.md).
