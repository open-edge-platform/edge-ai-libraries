# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function EnsureProp {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [ValidateSet('Get', 'Set', 'Remove')]
        [string]$Operation,
        [Parameter(Mandatory = $true)]
        [string]$Key,
        [string]$Value = ''
    )

    if ([string]::IsNullOrWhiteSpace($Key) -or [System.IO.Path]::IsPathRooted($Key)) {
        throw 'Property key must be a non-empty relative path.'
    }

    $segments = @($Key -split '[\\/]')
    if (@($segments | Where-Object { [string]::IsNullOrWhiteSpace($_) -or ($_ -eq '.') -or ($_ -eq '..') }).Count -gt 0) {
        throw 'Property key contains an invalid path segment.'
    }

    $basePath = [System.IO.Path]::GetFullPath((EnsureProjectPath))
    $propertyPath = [System.IO.Path]::GetFullPath((Join-Path $basePath ($segments -join [System.IO.Path]::DirectorySeparatorChar)))
    $basePrefix = $basePath.TrimEnd([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar) + [System.IO.Path]::DirectorySeparatorChar
    if (-not $propertyPath.StartsWith($basePrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw 'Property path must remain within the installer state directory.'
    }

    switch ($Operation) {
        'Get' {
            if (Test-Path -LiteralPath $propertyPath -PathType Leaf) {
                return [System.IO.File]::ReadAllText($propertyPath)
            }
            return ''
        }
        'Set' {
            $parentPath = Split-Path -Parent $propertyPath
            [void](New-Item -ItemType Directory -Path $parentPath -Force)
            $temporaryPath = '{0}.{1}.tmp' -f $propertyPath, $PID
            try {
                [System.IO.File]::WriteAllText($temporaryPath, $Value, (New-Object System.Text.UTF8Encoding($false)))
                Move-Item -LiteralPath $temporaryPath -Destination $propertyPath -Force
            }
            finally {
                if (Test-Path -LiteralPath $temporaryPath) {
                    Remove-Item -LiteralPath $temporaryPath -Force -ErrorAction SilentlyContinue
                }
            }
        }
        'Remove' {
            if (Test-Path -LiteralPath $propertyPath -PathType Leaf) {
                Remove-Item -LiteralPath $propertyPath -Force
            }
        }
    }
}