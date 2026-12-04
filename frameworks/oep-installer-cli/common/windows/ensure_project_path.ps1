Set-StrictMode -Version 2.0

function EnsureProjectPath {
    param(
        [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9_-]*$')]
        [string]$Name = 'openedge-cli'
    )

    $rootPath = $env:LOCALAPPDATA
    if ([string]::IsNullOrEmpty($rootPath)) {
        $rootPath = Join-Path $env:HOME '.local/share'
    }
    $basePath = Join-Path (Join-Path $rootPath 'open-edge-platform') $Name
    if (-not (Test-Path -LiteralPath $basePath)) {
        [void](New-Item -ItemType Directory -Path $basePath -Force -ErrorAction Stop)
    }

    $legacyPath = Join-Path $rootPath 'openedge-cli'
    $migrationMarker = Join-Path $basePath '.legacy-state-migrated'
    if (($Name -eq 'openedge-cli') -and (Test-Path -LiteralPath $legacyPath -PathType Container) -and (-not (Test-Path -LiteralPath $migrationMarker))) {
        foreach ($directory in @($legacyPath, $basePath)) {
            if (((Get-Item -LiteralPath $directory -Force -ErrorAction Stop).Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw ('Cannot migrate linked installer state directory: {0}' -f $directory)
            }
        }
        function CopyLegacyInstallerState {
            param([string]$Source, [string]$Destination)

            $item = Get-Item -LiteralPath $Source -Force -ErrorAction Stop
            if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw ('Cannot migrate linked installer state: {0}' -f $Source)
            }
            if ($item.PSIsContainer) {
                if (Test-Path -LiteralPath $Destination) {
                    $existing = Get-Item -LiteralPath $Destination -Force -ErrorAction Stop
                    if (-not $existing.PSIsContainer -or (($existing.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0)) {
                        throw ('Invalid installer state destination: {0}' -f $Destination)
                    }
                }
                else {
                    [void](New-Item -ItemType Directory -Path $Destination -Force -ErrorAction Stop)
                }
                foreach ($child in @(Get-ChildItem -LiteralPath $Source -Force -ErrorAction Stop)) {
                    CopyLegacyInstallerState -Source $child.FullName -Destination (Join-Path $Destination $child.Name)
                }
            }
            elseif (-not (Test-Path -LiteralPath $Destination)) {
                [System.IO.File]::Copy($Source, $Destination, $false)
            }
        }

        foreach ($entry in @('installed', 'states', 'modules.json', 'resume.json')) {
            $source = Join-Path $legacyPath $entry
            if (Test-Path -LiteralPath $source) {
                CopyLegacyInstallerState -Source $source -Destination (Join-Path $basePath $entry)
            }
        }
        [void](New-Item -ItemType File -Path $migrationMarker -Force -ErrorAction Stop)
    }
    return $basePath
}
