Set-StrictMode -Version 2.0

function EnsureGitClone {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Repository,
        [Parameter(Mandatory = $true)]
        [string]$Destination,
        [string]$Branch,
        [string[]]$SparsePaths = @()
    )

    if (Test-Path $Destination) {
        Write-Output ('Git clone target already exists. Skipping clone: {0}' -f $Destination)
        return $Destination
    }

    $arguments = @('clone', $Repository, $Destination)
    if (-not [string]::IsNullOrEmpty($Branch)) {
        $arguments = @('clone', '--branch', $Branch, $Repository, $Destination)
    }
    if ($SparsePaths.Count -gt 0) {
        $arguments = @('clone', '--filter=blob:none', '--no-checkout')
        if (-not [string]::IsNullOrEmpty($Branch)) { $arguments += @('--branch', $Branch) }
        $arguments += @('--', $Repository, $Destination)
    }

    & git @arguments | Out-Host
    if ($LASTEXITCODE -ne 0) {
        throw ('git clone failed for {0}' -f $Repository)
    }
    if ($SparsePaths.Count -gt 0) {
        $sparseArguments = @('-C', $Destination, 'sparse-checkout', 'set', '--cone', '--') + $SparsePaths
        & git @sparseArguments | Out-Host
        if ($LASTEXITCODE -ne 0) { throw ('git sparse-checkout failed for {0}' -f $Destination) }
        & git -C $Destination checkout --detach HEAD | Out-Host
        if ($LASTEXITCODE -ne 0) { throw ('git checkout failed for {0}' -f $Destination) }
    }

    return $Destination
}
