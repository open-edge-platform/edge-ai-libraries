# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

<#
.SYNOPSIS
Runs DL Streamer Pipeline Server 2.0 natively on Windows.

.DESCRIPTION
Creates the Python venv if needed, installs requirements, sets the GStreamer and
DL Streamer environment, checks the bindings, and starts the uvicorn server.
Run from any folder:
  .\scripts\run_dlsps2_windows.ps1 -VenvPath C:\dlsps2\venv313

.EXAMPLE
.\scripts\run_dlsps2_windows.ps1 -Port 8080 -LogLevel DEBUG
#>
[CmdletBinding()]
param(
    [string]$VenvPath = 'C:\dlsps2\venv313',
    [string]$PythonVersion = '3.13',
    [string]$BindAddress = '0.0.0.0',
    [ValidateRange(1, 65535)]
    [int]$Port = 8080,
    [ValidateSet('DEBUG', 'INFO', 'WARNING', 'ERROR')]
    [string]$LogLevel = 'INFO',
    [switch]$SkipInstall
)

# Native commands write warnings to stderr; exit codes are checked explicitly below.
$ErrorActionPreference = 'Continue'

$ServiceRoot = Split-Path -Parent $PSScriptRoot
$DlsDir = if ($env:DLSTREAMER_DIR) { $env:DLSTREAMER_DIR } else { 'C:\Program Files\Intel\dlstreamer' }
$GstRoot = if ($env:GSTREAMER_1_0_ROOT_MSVC_X86_64) { $env:GSTREAMER_1_0_ROOT_MSVC_X86_64 } else { 'C:\Program Files\gstreamer\1.0\msvc_x86_64' }
$AppMain = Join-Path $ServiceRoot 'src\api\main.py'
$Requirements = Join-Path $ServiceRoot 'src\requirements.txt'

foreach ($path in @($DlsDir, $GstRoot, $AppMain)) {
    if (-not (Test-Path $path)) {
        throw "Required path not found: $path"
    }
}

if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    throw "Port $Port is already in use. Use -Port to choose another."
}

$VenvPython = Join-Path $VenvPath 'Scripts\python.exe'
if (-not (Test-Path $VenvPython)) {
    Write-Host "Creating venv at $VenvPath with Python $PythonVersion"
    & py "-$PythonVersion" -m venv --system-site-packages $VenvPath
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $VenvPython)) {
        throw "Could not create venv. Install Python $PythonVersion first, e.g. winget install -e --id Python.Python.$PythonVersion"
    }
}

# Clear values from earlier sessions before setting the new ones.
Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
$env:GSTREAMER_1_0_ROOT_MSVC_X86_64 = $GstRoot
$env:DLSTREAMER_DIR = $DlsDir
$env:PYTHONPATH = "$GstRoot\lib\site-packages;$DlsDir\python"
$env:PATH = "$VenvPath\Scripts;$GstRoot\bin;$DlsDir\bin;$env:PATH"
$env:GI_TYPELIB_PATH = "$DlsDir\lib\girepository-1.0"
$env:APP_LOG_LEVEL = $LogLevel

if (-not $SkipInstall) {
    & $VenvPython -c "import uvicorn, fastapi" *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Host 'Installing requirements'
        & $VenvPython -m pip install --upgrade pip
        & $VenvPython -m pip install -r $Requirements
        if ($LASTEXITCODE -ne 0) { throw 'pip install failed. Check the output above.' }
    }
}

Write-Host 'Checking GStreamer bindings'
& $VenvPython -c "import gi; gi.require_version('Gst','1.0'); from gi.repository import Gst; Gst.init(None); print('GStreamer', Gst.version_string())"
if ($LASTEXITCODE -ne 0) { Write-Warning 'gi/GStreamer import failed. Pipelines will not run.' }

& $VenvPython -c "import gstgva; print('gstgva OK')"
if ($LASTEXITCODE -ne 0) { Write-Warning 'gstgva Python package failed to import. Native elements such as gvadetect still work; gvapython and Python metadata helpers will not.' }

Write-Host "Starting DLSPS 2.0 on http://$BindAddress`:$Port (Ctrl+C to stop)"
Write-Host "Remote access needs an inbound firewall rule for TCP $Port (admin PowerShell):"
Write-Host "  New-NetFirewallRule -DisplayName 'DLSPS2 $Port' -Direction Inbound -Protocol TCP -LocalPort $Port -Action Allow"

Push-Location $ServiceRoot
try {
    & $VenvPython -m uvicorn api.main:app --app-dir src --host $BindAddress --port $Port --log-level $LogLevel.ToLower()
}
finally {
    Pop-Location
}
