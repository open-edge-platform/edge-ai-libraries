Set-StrictMode -Version 2.0

function EnsureParseOption {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Option,
        [string[]]$Arguments
    )

    return (@($Arguments) -contains $Option)
}

function EnsureParseValueOption {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [Parameter(Mandatory = $true)]
        [string]$DefaultValue,
        [string[]]$Arguments
    )

    $option = if ($Name.StartsWith('--')) { $Name } else { '--{0}' -f $Name }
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

    return $DefaultValue
}

function EnsureParseReinstall {
    param(
        [string[]]$Arguments
    )

    return (EnsureParseOption -Option '--reinstall' -Arguments $Arguments)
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
