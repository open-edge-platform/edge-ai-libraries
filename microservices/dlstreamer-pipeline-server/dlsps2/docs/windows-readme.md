<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Running DL Streamer Pipeline Server 2.0 on Windows

This guide runs DLSPS 2.0 natively on Windows, without Docker. The server runs in a Python
venv and uses the DL Streamer Windows install for GStreamer and the DL Streamer plugins.

## Prerequisites

1. Install DL Streamer for Windows, including the **Runtime** and **Python Bindings**
   components. Follow the
   [DL Streamer Windows install guide](https://github.com/open-edge-platform/dlstreamer/blob/main/docs/user-guide/install/install_guide_windows.md).
   Install the GPU and NPU drivers first.
2. Install Python 3.13 (recommended version):

   ```powershell
   winget install -e --id Python.Python.3.13
   ```

> **Tested:** Python 3.13.7 (Windows x64) with the DL Streamer Windows install. Other Python
> versions have not been tested. The GStreamer install ships `gi` builds for Python 3.10 through
> 3.14, so the core server may also work on those versions.

## Start the server

From the `dlsps2` folder, run the helper script:

```powershell
.\scripts\run_dlsps2_windows.ps1 -VenvPath C:\dlsps2\venv313
```

The script creates the venv if it is missing, installs `src\requirements.txt`, sets the
GStreamer and DL Streamer paths, and starts the server on port 8080. Options:

| Option | Default | Purpose |
|--------|---------|---------|
| `-VenvPath` | `C:\dlsps2\venv313` | Location of the venv |
| `-Port` | `8080` | Listening port |
| `-BindAddress` | `0.0.0.0` | Listening address |
| `-LogLevel` | `INFO` | `DEBUG`, `INFO`, `WARNING`, or `ERROR` |
| `-SkipInstall` | off | Skip the pip install check |

If PowerShell blocks the script, run this once in the same window:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
```

## Check the server

From the same machine:

```powershell
curl.exe http://localhost:8080/health
```

To list the GStreamer elements and the OpenVINO devices the server sees:

```powershell
curl.exe http://localhost:8080/elements/gvadetect
curl.exe http://localhost:8080/devices
```

The `/devices` endpoint needs the OpenVINO Python bindings (the `openvino` package) to be
available in the venv. Without them, the device list is not returned.

## Allow access from another machine

Open TCP port 8080 in an admin PowerShell:

```powershell
New-NetFirewallRule -DisplayName "DLSPS2 8080" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow
```

## Notes

- Write Windows media and model paths with forward slashes (`C:/videos/clip.mp4`) in JSON
  request bodies. Backslashes must be escaped.
- Pipelines that use `gvapython` need Python 3.12 according to the DL Streamer Windows install
  guide. Check this for your DL Streamer version: `gvapython` is scheduled for deprecation at the
  end of Q4 2026. The Python `gstgva` helpers need Python 3.10 or newer.
- Native GStreamer elements such as `gvadetect` do not need the Python `gstgva` helpers.
- A pipeline that sets `cpu_cores` runs unpinned if CPU pinning fails on Windows. The server
  logs a warning in that case.
- DLSPS 2.0 is in alpha. APIs and configuration may change.
