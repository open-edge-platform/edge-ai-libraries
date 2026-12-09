Set-StrictMode -Version 2.0

function EnsureContainerNamespace {
    param(
        [Parameter(Mandatory = $true)]
        [ValidateSet('install', 'start')]
        [string]$Operation,
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [string[]]$Resources
    )

    foreach ($resource in $Resources) {
        if ($resource -notmatch '^port:([0-9]{1,5})$' -or [int]$Matches[1] -lt 1 -or [int]$Matches[1] -gt 65535) {
            throw ('Unsupported container resource: {0}' -f $resource)
        }
    }

    $getOccupiedPorts = {
        $occupiedPorts = @{}
        foreach ($listener in @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue)) {
            $occupiedPorts[[int]$listener.LocalPort] = $true
        }
        foreach ($endpoint in @(Get-NetUDPEndpoint -ErrorAction SilentlyContinue)) {
            $occupiedPorts[[int]$endpoint.LocalPort] = $true
        }
        return $occupiedPorts
    }

    $occupiedPorts = @{}
    if ($null -ne $Resources -and $Resources.Count -gt 0) {
        $occupiedPorts = & $getOccupiedPorts
    }
    foreach ($resource in $Resources) {
        $port = [int]$resource.Substring(5)
        if (-not $occupiedPorts.ContainsKey($port)) {
            continue
        }

        [Console]::Error.WriteLine('{0} is in conflict' -f $resource)
        $context = ActGet -Operation 'init'
        $stopped = @{}
        foreach ($stateName in @('installed', 'started')) {
            foreach ($moduleName in @(EnsureProp -Operation 'Find' -Key ($stateName + '/*'))) {
                $ownedResources = [string](EnsureProp -Operation 'Get' -Key ('{0}/{1}/containers' -f $stateName, $moduleName))
                $stopper = $context.Functions['stop_' + $moduleName]
                if (($ownedResources -split '\s+') -notcontains $resource -or -not $stopper -or $stopped.ContainsKey($moduleName)) {
                    continue
                }

                $stopped[$moduleName] = $true
                [Console]::Error.WriteLine(('Stopping {0} to release {1}' -f $moduleName, $resource))
                try {
                    & $stopper -Arguments @($moduleName, '--') | Out-Null
                }
                catch {
                    [Console]::Error.WriteLine($_.Exception.Message)
                }
            }
        }

        $occupiedPorts = & $getOccupiedPorts
        if ($occupiedPorts.ContainsKey($port)) {
            throw ('Port {0} is occupied.' -f $port)
        }
    }

    $state = if ($Operation -eq 'install') { 'installed' } else { 'started' }
    $property = '{0}/{1}/containers' -f $state, $Name
    $existing = [string](EnsureProp -Operation 'Get' -Key $property)
    $registered = @($existing -split '\s+' | Where-Object { $_ })
    foreach ($resource in $Resources) {
        if ($registered -notcontains $resource) {
            $registered += $resource
        }
    }
    EnsureProp -Operation 'Set' -Key $property -Value ($registered -join ' ')

    return $true
}