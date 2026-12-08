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
    return $basePath
}
