# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function EnsureProp {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [ValidateSet('Get', 'Set', 'Remove', 'Create', 'Find')]
        [string]$Operation,
        [Parameter(Mandatory = $true)]
        [string]$Key,
        [string]$Value = ''
    )

    $hasTrailingSeparator = $Key.EndsWith('/') -or $Key.EndsWith('\')
    $normalizedKey = $Key.TrimEnd([char[]]@('/', '\'))
    if ([string]::IsNullOrWhiteSpace($normalizedKey) -or [System.IO.Path]::IsPathRooted($Key)) {
        throw 'Property key must be a non-empty relative path.'
    }

    $segments = @($normalizedKey -split '[\\/]')
    if (@($segments | Where-Object { [string]::IsNullOrWhiteSpace($_) -or ($_ -eq '.') -or ($_ -eq '..') }).Count -gt 0) {
        throw 'Property key contains an invalid path segment.'
    }
    $hasWildcard = $segments -contains '*'
    if ($hasWildcard -and (($Operation -ne 'Find') -or ($segments[-1] -ne '*') -or (@($segments | Where-Object { $_ -eq '*' }).Count -ne 1))) {
        throw 'Property wildcard is only allowed as the final segment of a find key.'
    }

    $basePath = [System.IO.Path]::GetFullPath((EnsureProjectPath))
    $pathSegments = @($segments | Where-Object { $_ -ne '*' })
    $propertyPath = [System.IO.Path]::GetFullPath((Join-Path $basePath ($pathSegments -join [System.IO.Path]::DirectorySeparatorChar)))
    $basePrefix = $basePath.TrimEnd([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar) + [System.IO.Path]::DirectorySeparatorChar
    if (-not $propertyPath.StartsWith($basePrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw 'Property path must remain within the installer state directory.'
    }
    if ($hasWildcard) {
        $propertyPath = Join-Path $propertyPath '*'
    }

    switch ($Operation) {
        'Find' {
            return @(Get-ChildItem -Path $propertyPath -Directory -ErrorAction SilentlyContinue | Sort-Object Name | ForEach-Object { $_.Name })
        }
        'Create' {
            [void](New-Item -ItemType Directory -Path $propertyPath -Force)
        }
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
            elseif ($hasTrailingSeparator -and (Test-Path -LiteralPath $propertyPath -PathType Container)) {
                Remove-Item -LiteralPath $propertyPath -Force -Recurse
            }
        }
    }
}