
function EnsureSbomFormat {
    param(
        [string]$Key,
        [string[]]$Values
    )

    $arrayKeys = @('pkg-list', 'apt-pref', 'yum-repo-conf', 'kernel-cmdline', 'module-list', 'install-cmdline', 'apt-source')
    $scalarKeys = @('component', 'repo-name', 'gpg-key', 'gpg-key-fingerprint', 'key-file', 'apt-src-source', 'apt-list-file', 'apt-source-file', 'apt-pref-file', 'apt-repository', 'yum-repo-file', 'schema-version', 'cli-version', 'cli-url', 'cli-sha256')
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

