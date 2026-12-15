Set-StrictMode -Version 2.0

function ConvertFrom-ActFunctionSuffix {
    param(
        [string]$Name
    )

    if ([string]::IsNullOrEmpty($Name)) {
        return ''
    }

    return ([regex]::Replace($Name, '([a-z0-9])([A-Z])', '$1_$2')).ToLowerInvariant()
}

function EnsureSbomFormat {
    param(
        [string]$Key,
        [string[]]$Values
    )

    $arrayKeys = @('pkg-list', 'apt-pref', 'yum-repo-conf', 'kernel-cmdline', 'module-list', 'install-cmdline')
    $scalarKeys = @('component', 'repo-name', 'gpg-key', 'gpg-key-fingerprint', 'key-file', 'apt-source', 'apt-src-source', 'apt-list-file', 'apt-pref-file', 'apt-repository', 'yum-repo-file', 'schema-version', 'cli-version', 'cli-url', 'cli-sha256')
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

function ActGet {
    param(
        [ValidateSet('init', 'prefix')]
        [string]$Operation,
        [string]$Prefix,
        $Context
    )

    switch ($Operation) {
        'init' {
            $commands = @('install', 'remove', 'start', 'stop')
            $modules = New-Object System.Collections.ArrayList
            $names = New-Object System.Collections.ArrayList
            $functions = @{}

            foreach ($command in Get-Command -CommandType Function -Name 'Windows[0-9][0-9]*' -ErrorAction SilentlyContinue | Sort-Object Name) {
                if ($command.Name -match '^Windows(\d+)(Install|Remove|Start|Stop|Profile|Sbom|License)(.+)$') {
                    $verb = $Matches[2].ToLowerInvariant()
                    $moduleName = ConvertFrom-ActFunctionSuffix -Name $Matches[3]
                    if ($verb -in @('sbom', 'license')) {
                        $functions[$verb + '_' + $moduleName] = $command.Name
                    }
                    elseif ($verb -eq 'profile') {
                        $functions['profile_' + $moduleName] = $command.Name
                        if (-not $names.Contains($moduleName)) {
                            [void]$names.Add($moduleName)
                        }
                    }
                    else {
                        $functions[$verb + '_' + $moduleName] = $command.Name
                        if (-not $modules.Contains($moduleName)) {
                            [void]$modules.Add($moduleName)
                        }
                        if (-not $names.Contains($moduleName)) {
                            [void]$names.Add($moduleName)
                        }
                    }
                }
            }

            return [ordered]@{
                Commands = $commands
                Modules = @($modules)
                Names = @($names)
                Functions = $functions
            }
        }
        'prefix' {
            $matches = New-Object System.Collections.ArrayList
            if ($null -eq $Context) {
                return @()
            }
            foreach ($key in ($Context.Functions.Keys | Sort-Object)) {
                if ($key.StartsWith($Prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
                    [void]$matches.Add([string]$Context.Functions[$key])
                }
            }
            return @($matches)
        }
    }
}

function ActExpandModules {
    param(
        $Context,
        [string]$ActName,
        [string[]]$Modules,
        [string[]]$Arguments
    )

    $queue = New-Object System.Collections.ArrayList
    $seen = @{}
    foreach ($moduleName in @($Modules)) {
        if (-not [string]::IsNullOrEmpty($moduleName)) {
            [void]$queue.Add($moduleName)
        }
    }

    for ($index = 0; $index -lt $queue.Count; $index++) {
        $name = [string]$queue[$index]
        if ($seen.ContainsKey($name)) {
            continue
        }

        $seen[$name] = $true
        $profileKey = 'profile_' + $name
        if ($Context.Functions.ContainsKey($profileKey)) {
            $profileFunction = [string]$Context.Functions[$profileKey]
            $parts = ActExtractArgs -Context $Context -ActName $ActName -ModuleName $name -ResolvedModules @($queue) -Arguments $Arguments
            $profileArguments = @($parts.GlobalArgs) + @($parts.Modules) + @('--') + @($parts.ModuleArgs)
            foreach ($expandedModule in @(& $profileFunction $ActName $profileArguments)) {
                $expandedName = [string]$expandedModule
                if (($expandedName -ne '') -and (-not $seen.ContainsKey($expandedName))) {
                    [void]$queue.Add($expandedName)
                }
            }
        }
    }

    return @($seen.Keys)
}

function ActLevenshtein {
    param([string]$Left, [string]$Right)

    $previous = [int[]]::new($Right.Length + 1)
    for ($column = 0; $column -le $Right.Length; $column++) { $previous[$column] = $column }
    for ($row = 1; $row -le $Left.Length; $row++) {
        $current = [int[]]::new($Right.Length + 1)
        $current[0] = $row
        for ($column = 1; $column -le $Right.Length; $column++) {
            $cost = if ($Left[$row - 1] -ceq $Right[$column - 1]) { 0 } else { 1 }
            $current[$column] = [Math]::Min([Math]::Min($previous[$column] + 1, $current[$column - 1] + 1), $previous[$column - 1] + $cost)
        }
        $previous = $current
    }
    return $previous[$Right.Length]
}

function ActSuggestModules {
    param($Context, [string]$Name)

    $matches = New-Object System.Collections.ArrayList
    $length = $Name.Length
    $maxFull = if ($length -le 6) { 1 } else { 2 }
    foreach ($module in @($Context.Names)) {
        $module = [string]$module
        $tier = -1
        $distance = 0
        if ($module.StartsWith($Name, [StringComparison]::Ordinal)) {
            $tier = 0
        }
        elseif ($module.IndexOf($Name, [StringComparison]::Ordinal) -ge 0 -or $Name.IndexOf($module, [StringComparison]::Ordinal) -ge 0) {
            $tier = 1
        }
        else {
            $common = 0
            while ($common -lt $length -and $common -lt $module.Length -and $Name[$common] -ceq $module[$common]) { $common++ }
            $maxPrefix = [Math]::Min(3, [Math]::Max(1, [Math]::Floor(($length - $common) / 2)))
            if ($module.Length -gt $length) {
                $distance = [Math]::Min((ActLevenshtein $Name $module.Substring(0, $length)), (ActLevenshtein $Name $module.Substring(0, $length + 1)))
                if ($distance -le $maxPrefix) { $tier = 2 }
            }
            if ($tier -lt 0) {
                $distance = ActLevenshtein $Name $module
                if ($distance -le $maxFull) { $tier = 3 }
            }
        }
        if ($tier -ge 0) {
            [void]$matches.Add([pscustomobject]@{ Tier = $tier; Distance = $distance; Name = $module })
        }
    }
    $ordered = @($matches | Sort-Object Tier, Distance, Name)
    if ($ordered.Count -gt 0) {
        $best = $ordered[0]
        $ordered | Where-Object { $_.Tier -eq $best.Tier -and $_.Distance -eq $best.Distance } | Select-Object -First 3 | ForEach-Object { $_.Name }
    }
}

function ActReportUnknownModule {
    param($Context, [string]$Name)

    [Console]::Error.WriteLine("Unknown component '{0}'." -f $Name)
    $suggestions = @(ActSuggestModules -Context $Context -Name $Name)
    if ($suggestions.Count -gt 0) {
        [Console]::Error.WriteLine('Did you mean: {0}?' -f ($suggestions -join ', '))
    }
}

function ActValidateModules {
    param($Context, [string[]]$Arguments)

    $valid = $true
    foreach ($argument in @($Arguments)) {
        if ($argument.StartsWith('--') -and ($Context.Names -contains $argument.Substring(2))) { break }
        if ($argument.StartsWith('-') -or ($Context.Names -contains $argument)) { continue }
        ActReportUnknownModule -Context $Context -Name $argument
        $valid = $false
    }
    return $valid
}

function ActExtractModules {
    param(
        $Context,
        [string]$ActName,
        [string[]]$Arguments
    )

    $modules = New-Object System.Collections.ArrayList
    foreach ($argument in @($Arguments)) {
        if (($argument -like '--*') -and ($argument.Length -gt 2)) {
            $candidate = $argument.Substring(2)
            if ($Context.Names -contains $candidate) {
                if (-not $modules.Contains($candidate)) {
                    [void]$modules.Add($candidate)
                }
            }
        }
    }

    return @($modules)
}

function ActGetExplicitNames {
    param(
        $Context,
        [string[]]$Arguments
    )

    $names = New-Object System.Collections.ArrayList
    foreach ($argument in @($Arguments)) {
        if ($argument -like '--*' -and $argument.Length -gt 2) {
            $candidate = $argument.Substring(2)
            if (($Context.Names -contains $candidate) -and (-not $names.Contains($candidate))) {
                [void]$names.Add($candidate)
            }
        }
        elseif (($Context.Names -contains $argument) -and (-not $names.Contains($argument))) {
            [void]$names.Add($argument)
        }
    }

    return @($names)
}

function ActReadStateArray {
    param(
        [string]$FileName
    )

    $path = Join-Path (EnsureProjectPath) $FileName
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        return @()
    }

    try {
        $json = Get-Content -LiteralPath $path -Raw -ErrorAction Stop
        $values = ConvertFrom-Json -InputObject $json -ErrorAction Stop
        foreach ($value in @($values)) {
            if ($value -is [string]) {
                Write-Output $value
            }
        }
    }
    catch {
        [Console]::Error.WriteLine('Could not read installer state file: {0}' -f $path)
        return @()
    }
}

function ActWriteStateArray {
    param(
        [string]$FileName,
        [string[]]$Values
    )

    $path = Join-Path (EnsureProjectPath) $FileName
    $temporaryPath = '{0}.{1}.tmp' -f $path, $PID
    try {
        $json = ConvertTo-Json -InputObject @($Values) -Compress
        Set-Content -LiteralPath $temporaryPath -Value $json -Encoding UTF8
        Move-Item -LiteralPath $temporaryPath -Destination $path -Force
    }
    finally {
        if (Test-Path -LiteralPath $temporaryPath) {
            Remove-Item -LiteralPath $temporaryPath -Force -ErrorAction SilentlyContinue
        }
    }
}

function ActGetStateNames {
    param(
        $Context,
        [string]$StateName
    )

    $names = New-Object System.Collections.ArrayList
    foreach ($name in @(EnsureProp -Operation 'Find' -Key ($StateName + '/*'))) {
        if (($Context.Modules -contains $name) -and (-not $names.Contains($name))) {
            [void]$names.Add($name)
        }
    }
    return @($names)
}

function ActGetSavedModules {
    param(
        $Context
    )

    $names = New-Object System.Collections.ArrayList
    foreach ($name in @(ActReadStateArray -FileName 'modules.json')) {
        if (($Context.Names -contains $name) -and (-not $names.Contains($name))) {
            [void]$names.Add($name)
        }
    }
    return @($names)
}

function ActGetInstalledParents {
    param(
        $Context,
        [string]$ModuleName
    )

    $parents = New-Object System.Collections.ArrayList
    foreach ($installedName in @(ActGetStateNames -Context $Context -StateName 'installed')) {
        if (-not $Context.Functions.ContainsKey('remove_' + $installedName)) {
            continue
        }

        $dependencies = @(ActExpandModules -Context $Context -ActName 'install' -Modules @($installedName) -Arguments @())
        if (($installedName -ne $ModuleName) -and ($dependencies -contains $ModuleName) -and (-not $parents.Contains($installedName))) {
            [void]$parents.Add($installedName)
        }
    }
    return @($parents)
}

function ActGetResumeCommand {
    return @(ActReadStateArray -FileName 'resume.json')
}

function ActSaveResumeCommand {
    param(
        [string[]]$Arguments
    )

    ActWriteStateArray -FileName 'resume.json' -Values $Arguments
}

function ActClearResumeCommand {
    $path = Join-Path (EnsureProjectPath) 'resume.json'
    if (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
    }
}

function ActExtractArgs {
    param(
        $Context,
        [string]$ActName,
        [string]$ModuleName,
        [string[]]$ResolvedModules,
        [string[]]$Arguments
    )

    $globalArgs = New-Object System.Collections.ArrayList
    $moduleArgs = New-Object System.Collections.ArrayList
    $currentModule = ''

    foreach ($argument in @($Arguments)) {
        if ([string]::IsNullOrEmpty($argument) -or ($argument -eq '--')) {
            continue
        }

        if (($argument -like '--*') -and ($argument.Length -gt 2)) {
            $candidate = $argument.Substring(2)
            if ($Context.Names -contains $candidate) {
                $currentModule = $candidate
                continue
            }
        }

        if (($Context.Names -contains $argument) -and (-not $argument.StartsWith('-'))) {
            continue
        }

        if ($currentModule -eq $ModuleName) {
            [void]$moduleArgs.Add($argument)
        }
        elseif ([string]::IsNullOrEmpty($currentModule)) {
            [void]$globalArgs.Add($argument)
        }
    }

    return [ordered]@{
        GlobalArgs = @($globalArgs)
        ModuleArgs = @($moduleArgs)
        Modules = @($ResolvedModules)
    }
}

function ActFindDeps {
    param(
        $Context,
        [string]$ActName,
        [string[]]$Names,
        [string[]]$Arguments
    )

    $handlers = New-Object System.Collections.ArrayList
    foreach ($name in @(ActExpandModules -Context $Context -ActName $ActName -Modules $Names -Arguments $Arguments)) {
        $key = $ActName + '_' + $name
        if ($Context.Functions.ContainsKey($key)) {
            $handler = [string]$Context.Functions[$key]
            if (-not $handlers.Contains($handler)) {
                [void]$handlers.Add($handler)
            }
        }
    }

    return @($handlers)
}

function ActResolveArgs {
    param(
        $Context,
        [string]$ActName,
        [string[]]$Arguments
    )

    if (@(ActGetExplicitNames -Context $Context -Arguments $Arguments).Count -gt 0) {
        return @($Arguments)
    }

    $resolvedArgs = New-Object System.Collections.ArrayList
    switch ($ActName) {
        'remove' {
            if ($Arguments -contains '--remove-all') {
                foreach ($name in @(ActGetStateNames -Context $Context -StateName 'installed')) { [void]$resolvedArgs.Add($name) }
            }
            else {
                foreach ($name in @(ActGetSavedModules -Context $Context)) { [void]$resolvedArgs.Add($name) }
            }
        }
        'stop' {
            if ($Arguments -contains '--stop-all') {
                foreach ($name in @(ActGetStateNames -Context $Context -StateName 'started')) { [void]$resolvedArgs.Add($name) }
            }
            else {
                foreach ($name in @(ActGetSavedModules -Context $Context)) { [void]$resolvedArgs.Add($name) }
            }
        }
        default {
            foreach ($name in @(ActGetSavedModules -Context $Context)) { [void]$resolvedArgs.Add($name) }
        }
    }
    foreach ($argument in @($Arguments)) {
        [void]$resolvedArgs.Add($argument)
    }

    return @($resolvedArgs)
}

function ActHelper {
    param(
        $Context,
        [string]$ActDescriptor,
        [string]$SortOption,
        [string[]]$Arguments
    )

    InitializeActLoggerState
    $parts = $ActDescriptor.Split(',')
    $actName = $parts[0]

    if ($Arguments -contains '--help') {
        Write-Output ('{0} options:' -f $actName)
        Write-Output '  --dry-run       dry-run operations'
        if ($actName -in @('install', 'start')) {
            Write-Output '  --continue      ignore errors and proceed to the end'
        }
        if ($actName -eq 'remove') {
            Write-Output '  --remove-all    remove all previously installed components'
            Write-Output '  --remove-me     remove the openedge-cli installation'
        }
        elseif ($actName -eq 'stop') {
            Write-Output '  --stop-all      stop all previously started components'
        }
        if ($actName -eq 'install') {
            $handlers = @(ActGet -Operation 'prefix' -Prefix ($actName + '_') -Context $Context)
            if ($handlers.Count -gt 0) {
                Write-Output '  --reinstall  force reinstallation of the component if present.'
                Write-Output '  --validate   validate component features if present.'
                Write-Output '  --accept-license[=ID,...]  accept all licenses or the specified license IDs.'
                Write-Output '  --reset-license            request acceptance again.'
            }
        }
        Write-Output ''
        return 0
    }

    if (-not (ActValidateModules -Context $Context -Arguments $Arguments)) { return 3 }

    $explicitNames = @(ActGetExplicitNames -Context $Context -Arguments $Arguments)
    $resolvedArguments = @(ActResolveArgs -Context $Context -ActName $actName -Arguments $Arguments)
    $openEdgeOptionScope = @{
        Arguments = @($resolvedArguments)
        Names = @($Context.Names)
    }
    $requestedNames = @(ActGetExplicitNames -Context $Context -Arguments $resolvedArguments)
    $removeAll = ($actName -eq 'remove') -and ($Arguments -contains '--remove-all') -and ($explicitNames.Count -eq 0)
    $stopAll = ($actName -eq 'stop') -and ($Arguments -contains '--stop-all') -and ($explicitNames.Count -eq 0)

    $handles = @(ActFindDeps -Context $Context -ActName $actName -Names $requestedNames -Arguments $resolvedArguments)
    if ($handles.Count -eq 0) {
        [Console]::Error.WriteLine('Component not found')
        return 3
    }

    if ($SortOption -eq '-r') {
        $orderedHandles = @($handles | Sort-Object @{ Expression = { if ($_ -match '^Windows(\d+)') { [int]$Matches[1] } else { 9999 } }; Descending = $true }, @{ Expression = { $_ } })
    }
    else {
        $orderedHandles = @($handles | Sort-Object @{ Expression = { if ($_ -match '^Windows(\d+)') { [int]$Matches[1] } else { 9999 } } }, @{ Expression = { $_ } })
    }

    $resolvedModuleNames = New-Object System.Collections.ArrayList
    foreach ($handler in $orderedHandles) {
        if ([string]$handler -match '^Windows\d+(?:Install|Remove|Start|Stop)(.+)$') {
            $moduleName = ConvertFrom-ActFunctionSuffix -Name $Matches[1]
            if (-not $resolvedModuleNames.Contains($moduleName)) {
                [void]$resolvedModuleNames.Add($moduleName)
            }
        }
    }
    $modules = New-Object System.Collections.ArrayList
    foreach ($moduleName in $resolvedModuleNames) {
        [void]$modules.Add([string]$moduleName)
    }
    if (($actName -eq 'stop') -or ($actName -eq 'remove')) {
        if (-not ($stopAll -or $removeAll)) {
            $modules.Clear()
            foreach ($requestedName in $requestedNames) {
                if ($resolvedModuleNames.Contains($requestedName)) {
                    [void]$modules.Add([string]$requestedName)
                }
            }
            if (($modules.Count -eq 0) -and ($resolvedModuleNames.Count -gt 0)) {
                [void]$modules.Add([string]$resolvedModuleNames[0])
            }
        }
    }
    $continueOnError = $resolvedArguments -contains '--continue'
    $dryRun = $resolvedArguments -contains '--dry-run'
    $projectPath = EnsureProjectPath
    if ($actName -eq 'install' -and -not $dryRun) {
        $licenseRecords = New-Object System.Collections.ArrayList
        try {
            foreach ($moduleName in $resolvedModuleNames) {
                $licenseKey = 'license_' + $moduleName
                if (-not $Context.Functions.ContainsKey($licenseKey)) { continue }
                $argumentSplit = ActExtractArgs -Context $Context -ActName $actName -ModuleName $moduleName -ResolvedModules @($resolvedModuleNames) -Arguments $resolvedArguments
                $invokeArgs = @($argumentSplit.GlobalArgs + @($resolvedModuleNames) + '--' + $argumentSplit.ModuleArgs)
                $licenseHandler = [string]$Context.Functions[$licenseKey]
                $record = @(& $licenseHandler -Arguments $invokeArgs) -join "`n"
                if (-not [string]::IsNullOrWhiteSpace($record)) {
                    $record = $record -replace '(?m)^(@@LICENSE-ID[^\r\n]*)', ('$1' + "`n@@LICENSE-COMPONENT " + $moduleName)
                    [void]$licenseRecords.Add($record)
                }
            }
            if ($licenseRecords.Count -gt 0) {
                $licenseResult = EnsureLicenseGate -Bundle ($licenseRecords -join "`n") -Arguments $resolvedArguments -HistoryDirectory (Join-Path $projectPath 'licenses')
                if ($licenseResult -ne 0) {
                    if ($licenseResult -eq 1) { [Console]::Error.WriteLine('License declined') }
                    else { [Console]::Error.WriteLine('License gate failed') }
                    return 3
                }
            }
        }
        catch {
            [Console]::Error.WriteLine('License gate failed: {0}', $_.Exception.Message)
            return 3
        }
    }
    $commandLine = ($actName + ' ' + (($resolvedArguments | ForEach-Object { [string]$_ }) -join ' ')).Trim()
    $operationResult = [pscustomobject]@{ ExitCode = 0 }

    try {
    try {
    & {
        foreach ($handler in $orderedHandles) {
            if ($handler -notmatch '^Windows(\d+)(Install|Remove|Start|Stop)(.+)$') {
                continue
            }

            $moduleName = ConvertFrom-ActFunctionSuffix -Name $Matches[3]
            if (($actName -in @('stop', 'remove')) -and (-not $modules.Contains($moduleName))) {
                continue
            }
            $argumentSplit = ActExtractArgs -Context $Context -ActName $actName -ModuleName $moduleName -ResolvedModules @($resolvedModuleNames) -Arguments $resolvedArguments
            $invokeArgs = @($argumentSplit.GlobalArgs + @($resolvedModuleNames) + '--' + $argumentSplit.ModuleArgs)
            if (($actName -eq 'remove') -and (-not $removeAll)) {
                $installedParents = @(ActGetInstalledParents -Context $Context -ModuleName $moduleName)
                if ($installedParents.Count -gt 0) {
                    Write-Output ('@@COMP {0}' -f $moduleName)
                    [Console]::Error.WriteLine('Required by {0}. Remove the dependent components in the same command, or use --remove-all.' -f ($installedParents -join ', '))
                    Write-Output ('@@FAIL {0}' -f $moduleName)
                    $operationResult.ExitCode = 1
                    if (-not $continueOnError) { break }
                    continue
                }
            }

            if ($dryRun) {
                Write-Output ('@@COMP {0}' -f $moduleName)
                Write-Output ('Invoke {0} with {1}' -f $handler, (($invokeArgs | ForEach-Object { [string]$_ }) -join ' '))
                Write-Output ('@@OK {0}' -f $moduleName)
                continue
            }

            if ($actName -eq 'start') {
                EnsureProp -Operation 'Create' -Key ('started/{0}/' -f $moduleName)
            }
            if ($actName -eq 'install') {
                EnsureProp -Operation 'Create' -Key ('installed/{0}/' -f $moduleName)
            }

            Write-Output ('@@COMP {0}' -f $moduleName)
            $previousErrorActionPreference = $ErrorActionPreference
            $handlerSucceeded = $false
            try {
                $ErrorActionPreference = 'Stop'
                $handlerResult = [pscustomobject]@{ ExitCode = 0 }
                & $handler -Arguments $invokeArgs | ForEach-Object {
                    if (($_ -is [int]) -or ($_ -is [long])) {
                        $handlerResult.ExitCode = [int]$_
                    }
                    elseif ($null -ne $_) {
                        Write-Output ([string]$_)
                    }
                }
                $handlerExitCode = $handlerResult.ExitCode
                if ($handlerExitCode -ne 0) {
                    throw ('Component handler exited with code {0}.' -f $handlerExitCode)
                }
                $handlerSucceeded = $true
                Write-Output ('@@OK {0}' -f $moduleName)
            }
            catch {
                if ($_.Exception -is [System.Management.Automation.PipelineStoppedException]) {
                    throw
                }
                if ($_.Exception -and $_.Exception.Message) {
                    Write-Output $_.Exception.Message
                }
                Write-Output ('@@FAIL {0}' -f $moduleName)
                $operationResult.ExitCode = 1
                if (-not $continueOnError) {
                    break
                }
            }
            finally {
                if ($actName -eq 'stop') {
                    $followOnModules = [string](EnsureProp -Operation 'Get' -Key ('started/{0}/stops' -f $moduleName))
                    foreach ($followOnModule in ($followOnModules -split '\s+')) {
                        if (-not [string]::IsNullOrWhiteSpace($followOnModule)) {
                            [void]$modules.Add($followOnModule)
                        }
                    }
                    if ($handlerSucceeded) {
                        EnsureProp -Operation 'Remove' -Key ('started/{0}/' -f $moduleName)
                    }
                }
                elseif ($actName -eq 'remove') {
                    $followOnModules = [string](EnsureProp -Operation 'Get' -Key ('installed/{0}/removes' -f $moduleName))
                    foreach ($followOnModule in ($followOnModules -split '\s+')) {
                        if (-not [string]::IsNullOrWhiteSpace($followOnModule)) {
                            [void]$modules.Add($followOnModule)
                        }
                    }
                    EnsureProp -Operation 'Remove' -Key ('started/{0}/' -f $moduleName)
                    if ($handlerSucceeded) {
                        EnsureProp -Operation 'Remove' -Key ('installed/{0}/' -f $moduleName)
                    }
                }
                $ErrorActionPreference = $previousErrorActionPreference
            }
        }
    } | ActSequentialLogs -ProjectPath $projectPath -CommandLine $commandLine -Components @($resolvedModuleNames)
    }
    catch {
        if ($_.Exception -isnot [System.Management.Automation.PipelineStoppedException]) {
            throw
        }
        $operationResult.ExitCode = 130
        ActLoggerShowInterrupted -ProjectPath $projectPath
    }

    if ($script:ActLoggerInterrupted) {
        $operationResult.ExitCode = 130
    }
    }
    catch {
        if ($_.Exception -isnot [System.Management.Automation.PipelineStoppedException]) {
            throw
        }
        $operationResult.ExitCode = 130
        ActLoggerShowInterrupted -ProjectPath $projectPath
    }

    if (-not $dryRun) {
        if ($explicitNames.Count -gt 0) {
            ActWriteStateArray -FileName 'modules.json' -Values $explicitNames
        }
        if ($removeAll -and ($operationResult.ExitCode -eq 0)) {
            ActWriteStateArray -FileName 'modules.json' -Values @()
        }
    }

    return $operationResult.ExitCode
}
