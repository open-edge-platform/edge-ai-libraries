# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function EnsureWingetRefreshPath {
    $entries = New-Object System.Collections.ArrayList
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($scope in @('Process', 'Machine', 'User')) {
        foreach ($entry in @([Environment]::GetEnvironmentVariable('Path', $scope) -split ';')) {
            if ([string]::IsNullOrWhiteSpace($entry)) { continue }
            $path = [Environment]::ExpandEnvironmentVariables($entry.Trim().Trim('"'))
            if ($path -ne '' -and $seen.Add($path.TrimEnd([char[]]@(92, 47)))) {
                [void]$entries.Add($path)
            }
        }
    }
    $env:Path = $entries -join ';'
}

function EnsureWinget {
    param(
        [Parameter(Mandatory = $true)]
        [string[]]$ArgumentList,
        [switch]$Elevated
    )

    EnsureWingetRefreshPath
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw 'winget is not available. Install or update Windows App Installer and retry.'
    }
    try {
        if ($Elevated) {
            return (EnsureSudo -FilePath 'winget.exe' -ArgumentList $ArgumentList)
        }
        $output = @(& winget.exe @ArgumentList 2>&1)
        $exitCode = $LASTEXITCODE
        return [pscustomobject]@{ ExitCode = $exitCode; Output = @($output | ForEach-Object { [string]$_ }) }
    }
    finally {
        EnsureWingetRefreshPath
    }
}