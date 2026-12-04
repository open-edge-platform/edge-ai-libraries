Set-StrictMode -Version 2.0

function EnsureParseModuleArgs {
    param([string]$Module)

    $scope = Get-Variable -Name 'openEdgeOptionScope' -ValueOnly -ErrorAction SilentlyContinue
    if ($null -eq $scope) { return }
    $active = $false
    foreach ($argument in @($scope.Arguments)) {
        if ($argument.StartsWith('--') -and ($scope.Names -contains $argument.Substring(2))) {
            $active = ($argument -eq ('--' + $Module))
        }
        elseif ($active) {
            Write-Output $argument
        }
    }
}

function EnsureParseOption {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Option,
        [string[]]$Arguments = @(),
        [string]$FromModule = ''
    )

    if (-not [string]::IsNullOrEmpty($FromModule)) {
        $Arguments = @($Arguments) + @(EnsureParseModuleArgs -Module $FromModule)
    }
    return (@($Arguments) -contains $Option)
}

function EnsureParseValueOption {
    [CmdletBinding(DefaultParameterSetName = 'Unscoped')]
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [Parameter(Mandatory = $true, ParameterSetName = 'Unscoped')]
        [Parameter(ParameterSetName = 'Scoped')]
        [AllowEmptyString()]
        [string]$DefaultValue,
        [string[]]$Arguments = @(),
        [Parameter(Mandatory = $true, ParameterSetName = 'Scoped')]
        [string]$FromModule = ''
    )

    $option = if ($Name.StartsWith('--')) { $Name } else { '--{0}' -f $Name }
    if (-not [string]::IsNullOrEmpty($FromModule)) {
        $moduleArguments = @(EnsureParseModuleArgs -Module $FromModule)
        $moduleValue = $null
        $found = $false
        for ($index = 0; $index -lt $moduleArguments.Count; $index++) {
            $argument = [string]$moduleArguments[$index]
            if ($argument.StartsWith($option + '=', [System.StringComparison]::Ordinal)) {
                $moduleValue = $argument.Substring($option.Length + 1)
                $found = $true
            }
            elseif ($argument -eq $option) {
                if (($index + 1) -ge $moduleArguments.Count) {
                    throw ('Missing value for {0}.' -f $option)
                }
                $moduleValue = [string]$moduleArguments[$index + 1]
                $found = $true
            }
        }
        if ($found) { return $moduleValue }
    }
    for ($index = 0; $index -lt $Arguments.Count; $index++) {
        $argument = [string]$Arguments[$index]
        if ($argument.StartsWith($option + '=', [System.StringComparison]::Ordinal)) {
            return $argument.Substring($option.Length + 1)
        }
        if ($argument -eq $option) {
            if (($index + 1) -ge $Arguments.Count) {
                throw ('Missing value for {0}.' -f $option)
            }
            return [string]$Arguments[$index + 1]
        }
    }

    if (-not $PSBoundParameters.ContainsKey('DefaultValue')) { return $null }
    return $DefaultValue
}

function EnsureParseReinstall {
    param(
        [string[]]$Arguments,
        [string]$FromModule = ''
    )

    return (EnsureParseOption -Option '--reinstall' -Arguments $Arguments -FromModule $FromModule)
}

function EnsureParseDevice {
    param(
        [string]$Pattern = ''
    )

    $devices = @(Get-CimInstance -ClassName Win32_VideoController -ErrorAction SilentlyContinue)
    if ([string]::IsNullOrEmpty($Pattern)) {
        return $devices
    }

    return @($devices | Where-Object { $_.Name -match $Pattern })
}
