
function EnsureSbomFormat {
    param(
        [string]$Key,
        [string[]]$Values
    )

    $arrayKeys = @('pkg-list', 'module-list', 'install-cmdline')
    $scalarKeys = @('component', 'schema-version', 'cli-version', 'cli-url', 'cli-sha256')
    if ($arrayKeys -contains $Key) {
        $formattedValue = ConvertTo-Json -InputObject @($Values) -Compress
    }
    elseif ($scalarKeys -contains $Key) {
        $formattedValue = ConvertTo-Json -InputObject (($Values | ForEach-Object { [string]$_ }) -join ' ') -Compress
    }
    else {
        [Console]::Error.WriteLine('Unsupported SBOM key: {0}' -f $Key)
        return 3
    }

    Write-Output ('"{0}": {1}' -f $Key, $formattedValue)
}

