Set-StrictMode -Version 2.0
$script:__openEdgeCliSourceFunctionNames = New-Object System.Collections.ArrayList

function ConvertTo-OpenEdgeArgumentList {
    param(
        [string]$Text
    )

    $items = New-Object System.Collections.ArrayList
    if ([string]::IsNullOrWhiteSpace($Text)) {
        return @()
    }

    $matches = [regex]::Matches($Text, '"((?:[^"\\]|\\.)*)"|''((?:[^''\\]|\\.)*)''|((?:\\.|\S)+)')
    foreach ($match in $matches) {
        if ($match.Groups[1].Success) {
            [void]$items.Add(($match.Groups[1].Value -replace '\\([\"\\])', '$1'))
        }
        elseif ($match.Groups[2].Success) {
            [void]$items.Add(($match.Groups[2].Value -replace "\\(['\\])", '$1'))
        }
        elseif ($match.Groups[3].Success) {
            $bareValue = $match.Groups[3].Value
            $bareValue = $bareValue -replace '\\(.)', '$1'
            [void]$items.Add($bareValue)
        }
    }

    return @($items)
}



function Get-EntryPointArguments {
    param(
        [string[]]$ScriptArgs,
        [string[]]$EnvArgs,
        [string]$ScriptPath,
        [string[]]$DefaultInstall,
        [string[]]$DefaultStart,
        [bool]$EnableImplicitDefaults
    )

    $finalArgs = New-Object System.Collections.ArrayList
    if ($EnableImplicitDefaults -and ($ScriptArgs.Count -eq 0) -and ($EnvArgs.Count -eq 0)) {
        [void]$finalArgs.Add('setup')
        if ($DefaultInstall.Count -gt 0) {
            [void]$finalArgs.Add('install')
            foreach ($item in $DefaultInstall) { [void]$finalArgs.Add($item) }
        }
        if ($DefaultStart.Count -gt 0) {
            [void]$finalArgs.Add('start')
            foreach ($item in $DefaultStart) { [void]$finalArgs.Add($item) }
        }
    }

    foreach ($item in @($ScriptArgs)) { [void]$finalArgs.Add($item) }
    foreach ($item in @($EnvArgs)) { [void]$finalArgs.Add($item) }
    return @($finalArgs)
}

function Get-CurrentScriptPath {
    param(
        [string]$PreferredPath,
        [string]$FunctionName
    )

    if (-not [string]::IsNullOrEmpty($PreferredPath)) {
        return $PreferredPath
    }

    $command = Get-Command -Name $FunctionName -ErrorAction SilentlyContinue
    if (($null -ne $command) -and ($null -ne $command.ScriptBlock) -and (-not [string]::IsNullOrEmpty($command.ScriptBlock.File))) {
        return $command.ScriptBlock.File
    }

    return ''
}

function Get-InstallerRoot {
    param(
        [string]$ScriptPath
    )

    if ([string]::IsNullOrEmpty($ScriptPath)) {
        return (Get-Location).Path
    }

    $scriptDirectory = Split-Path -Parent $ScriptPath
    if (Test-Path (Join-Path $scriptDirectory 'common/windows')) {
        return $scriptDirectory
    }

    $parentDirectory = Split-Path -Parent $scriptDirectory
    if (-not [string]::IsNullOrEmpty($parentDirectory) -and (Test-Path (Join-Path $parentDirectory 'common/windows'))) {
        return $parentDirectory
    }

    return $scriptDirectory
}

function Get-InstallerSourceScriptBlock {
    param(
        [string]$SourcePath
    )

    return [scriptblock]::Create([System.IO.File]::ReadAllText($SourcePath))
}

function Get-SubcommandSpecs {
    $commands = New-Object System.Collections.ArrayList
    foreach ($command in @(Get-Command -CommandType Function -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^Subcommand(.+)$' } | Sort-Object Name)) {
        $suffix = [string]$command.Name.Substring(10)
        if ([string]::IsNullOrEmpty($suffix)) {
            continue
        }

        if (Get-Command -Name 'ConvertFrom-ActFunctionSuffix' -CommandType Function -ErrorAction SilentlyContinue) {
            $commandName = ConvertFrom-ActFunctionSuffix -Name $suffix
        }
        else {
            $commandName = ([regex]::Replace($suffix, '([a-z0-9])([A-Z])', '$1_$2')).ToLowerInvariant()
        }
        [void]$commands.Add([pscustomobject]@{
            Name = [string]$commandName
            Function = [string]$command.Name
        })
    }

    return @($commands | Sort-Object Name, Function)
}



function Get-AvailableSubcommands {
    param(
        [string]$ScriptPath
    )

    $commands = New-Object System.Collections.ArrayList
    foreach ($entry in @(Get-SubcommandSpecs)) {
        if (-not [string]::IsNullOrEmpty([string]$entry.Name)) {
            [void]$commands.Add([string]$entry.Name)
        }
    }

    return @($commands | Sort-Object -Unique)
}

function Invoke-InstallerCommand {
    param(
        [scriptblock]$ScriptBlock,
        [object[]]$ArgumentList = @()
    )

    $results = @(& $ScriptBlock @ArgumentList)
    if ($results.Count -eq 1 -and (($results[0] -is [int]) -or ($results[0] -is [long]))) {
        return [int]$results[0]
    }

    $exitCode = 0
    $limit = $results.Count
    if (($results.Count -gt 0) -and (($results[-1] -is [int]) -or ($results[-1] -is [long]))) {
        $exitCode = [int]$results[-1]
        $limit = $results.Count - 1
    }

    for ($index = 0; $index -lt $limit; $index++) {
        if ($null -ne $results[$index]) {
            [Console]::Out.WriteLine([string]$results[$index])
        }
    }

    return $exitCode
}

function Show-MainHelp {
    param(
        [string[]]$Commands,
        $Context,
        [string]$ScriptPath
    )

    [Console]::Out.WriteLine(('Usage: <{0}> component [component...]' -f ($Commands -join '|')))
    [Console]::Out.WriteLine('common options:')
    [Console]::Out.WriteLine('  --help          this help message.')
    [Console]::Out.WriteLine('')
    $subcommandSpecs = @{}
    if (Get-Command -Name 'Get-SubcommandSpecs' -CommandType Function -ErrorAction SilentlyContinue) {
        foreach ($entry in @(Get-SubcommandSpecs)) {
            $subcommandSpecs[[string]$entry.Name] = [string]$entry.Function
        }
    }
    foreach ($commandName in $Commands) {
        if ($subcommandSpecs.ContainsKey($commandName)) {
            $subcommandFunction = [string]$subcommandSpecs[$commandName]
            [void](Invoke-InstallerCommand -ScriptBlock {
                param($FunctionName, $CurrentContext)
                & $FunctionName -Context $CurrentContext -Arguments @('--help')
            } -ArgumentList @($subcommandFunction, $Context))
        }
    }
}

function main {
    param(
        [Parameter(ValueFromRemainingArguments = $true)]
        [string[]]$Arguments,
        [string]$ScriptPath
    )

    $installerName = 'openedge-cli'
    $effectiveArguments = @($Arguments)
    $resolvedScriptPath = Get-CurrentScriptPath -PreferredPath $ScriptPath -FunctionName 'main'
    $commands = @(Get-AvailableSubcommands -ScriptPath $resolvedScriptPath)
    $subcommandSpecs = @{}
    if (Get-Command -Name 'Get-SubcommandSpecs' -CommandType Function -ErrorAction SilentlyContinue) {
        foreach ($entry in @(Get-SubcommandSpecs)) {
            $subcommandSpecs[[string]$entry.Name] = [string]$entry.Function
        }
    }
    $context = $null
    if (Get-Command -Name 'ActGet' -CommandType Function -ErrorAction SilentlyContinue) {
        $context = ActGet -Operation 'init'
    }
    $globalArgs = New-Object System.Collections.ArrayList
    $invocations = New-Object System.Collections.ArrayList
    $currentInvocation = $null

    for ($argumentIndex = 0; $argumentIndex -lt $effectiveArguments.Count; $argumentIndex++) {
        $value = $effectiveArguments[$argumentIndex]
        switch ($value) {
            '--help' {
                if ($invocations.Count -eq 0) {
                    Show-MainHelp -Commands $commands -Context $context -ScriptPath $resolvedScriptPath
                    return 0
                }
                [void]$currentInvocation.Args.Add($value)
            }
            '--dry-run' {
                [void]$globalArgs.Add($value)
            }
            '--continue' {
                [void]$globalArgs.Add($value)
            }
            default {
                if ($commands -contains $value) {
                    $currentInvocation = [ordered]@{
                        Command = $value
                        Args = (New-Object System.Collections.ArrayList)
                        OriginalIndex = $argumentIndex
                    }
                    [void]$invocations.Add($currentInvocation)
                }
                elseif ($invocations.Count -eq 0) {
                    [Console]::Error.WriteLine('Unknown command: {0}' -f $value)
                    return 3
                }
                else {
                    [void]$currentInvocation.Args.Add($value)
                }
            }
        }
    }

    if ($invocations.Count -eq 0) {
        Show-MainHelp -Commands $commands -Context $context -ScriptPath $resolvedScriptPath
        return 0
    }

    $hasLifecycleInvocation = $false
    foreach ($invocation in $invocations) {
        if ([string]$invocation.Command -in @('install', 'remove', 'start', 'stop')) {
            $hasLifecycleInvocation = $true
            break
        }
    }
    if ($hasLifecycleInvocation -and (-not ($globalArgs -contains '--dry-run')) -and (Get-Command -Name 'ActSaveResumeCommand' -CommandType Function -ErrorAction SilentlyContinue)) {
        ActSaveResumeCommand -Arguments $effectiveArguments
    }

    $result = 0
    $operationFailed = $false
    for ($index = 0; $index -lt $invocations.Count; $index++) {
        $invocation = $invocations[$index]
        $commandName = [string]$invocation.Command
        $commandArgs = @($globalArgs + $invocation.Args)

        if ($subcommandSpecs.ContainsKey($commandName)) {
            $subcommandFunction = [string]$subcommandSpecs[$commandName]
            try {
                $result = Invoke-InstallerCommand -ScriptBlock {
                    param($FunctionName, $CurrentContext, $CurrentArguments)
                    & $FunctionName -Context $CurrentContext -Arguments $CurrentArguments
                } -ArgumentList @($subcommandFunction, $context, $commandArgs)
            }
            catch {
                $loggerState = Get-Variable -Name 'ActLoggerConsoleState' -Scope Script -ErrorAction SilentlyContinue
                if (($null -eq $loggerState) -or ($null -eq $loggerState.Value)) { throw }
                $result = 130
                ActLoggerShowInterrupted -ProjectPath (EnsureProjectPath)
            }
            finally {
                $loggerState = Get-Variable -Name 'ActLoggerConsoleState' -Scope Script -ErrorAction SilentlyContinue
                if (($null -ne $loggerState) -and ($null -ne $loggerState.Value)) {
                    $result = 130
                    ActLoggerShowInterrupted -ProjectPath (EnsureProjectPath)
                }
            }
        }
        else {
            [Console]::Error.WriteLine('Unknown command: {0}' -f $commandName)
            return 3
        }

        if ($result -ne 0) {
            $operationFailed = $true
        }
        if (($result -ne 0) -and (-not ($globalArgs -contains '--continue'))) {
            break
        }
    }

    if ($hasLifecycleInvocation -and (Get-Command -Name 'ActClearResumeCommand' -CommandType Function -ErrorAction SilentlyContinue)) {
        if ($operationFailed) {
            ActSaveResumeCommand -Arguments $effectiveArguments
        }
        else {
            ActClearResumeCommand
        }
    }

    return $result
}


Set-StrictMode -Version 2.0

function SubcommandInstall {
    param(
        $Context,
        [string[]]$Arguments
    )

    return (ActHelper -Context $Context -ActDescriptor 'install,Installation,Installing,Installed' -SortOption '' -Arguments $Arguments)
}

function SubcommandRemove {
    param(
        $Context,
        [string[]]$Arguments
    )

    if ($Arguments -contains '--help') {
        return (ActHelper -Context $Context -ActDescriptor 'remove,Removal,Removing,Removed' -SortOption '-r' -Arguments $Arguments)
    }
    $resolvedArguments = @(ActResolveArgs -Context $Context -ActName 'remove' -Arguments $Arguments)
    if (-not ($resolvedArguments -contains '--continue')) {
        $resolvedArguments += '--continue'
    }
    return (ActHelper -Context $Context -ActDescriptor 'remove,Removal,Removing,Removed' -SortOption '-r' -Arguments $resolvedArguments)
}

function SubcommandStart {
    param(
        $Context,
        [string[]]$Arguments
    )

    return (ActHelper -Context $Context -ActDescriptor 'start,Start,Starting,Started' -SortOption '' -Arguments $Arguments)
}

function SubcommandStop {
    param(
        $Context,
        [string[]]$Arguments
    )

    if ($Arguments -contains '--help') {
        return (ActHelper -Context $Context -ActDescriptor 'stop,Stop,Stopping,Stopped' -SortOption '-r' -Arguments $Arguments)
    }

    $resolvedArguments = @(ActResolveArgs -Context $Context -ActName 'stop' -Arguments $Arguments)
    if (-not ($resolvedArguments -contains '--continue')) {
        $resolvedArguments += '--continue'
    }
    return (ActHelper -Context $Context -ActDescriptor 'stop,Stop,Stopping,Stopped' -SortOption '-r' -Arguments $resolvedArguments)
}

function SubcommandResume {
    param(
        $Context,
        [string[]]$Arguments
    )

    if ($Arguments -contains '--help') {
        Write-Output 'resume options:'
        Write-Output '  resume          rerun the last incomplete installer command.'
        Write-Output ''
        return 0
    }

    $savedArguments = @(ActGetResumeCommand)
    if ($savedArguments.Count -eq 0) {
        [Console]::Out.WriteLine('Nothing to resume')
        return 0
    }

    return (main -Arguments $savedArguments -ScriptPath (Get-CurrentScriptPath -PreferredPath $null -FunctionName 'main'))
}

function Get-FinalizedInstallerFunctionNames {
    param(
        [string]$ScriptPath
    )

    $functionNames = New-Object System.Collections.ArrayList
    $resolvedScriptPath = Get-CurrentScriptPath -PreferredPath $ScriptPath -FunctionName 'Get-FinalizedInstallerFunctionNames'
    $root = [System.IO.Path]::GetFullPath((Get-InstallerRoot -ScriptPath $resolvedScriptPath))
    $rootPrefix = $root.TrimEnd([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar) + [System.IO.Path]::DirectorySeparatorChar
    foreach ($command in @(Get-Command -CommandType Function -ErrorAction SilentlyContinue | Sort-Object Name)) {
        $name = [string]$command.Name
        if ($functionNames.Contains($name)) {
            continue
        }
        if (($null -eq $command.ScriptBlock) -or [string]::IsNullOrEmpty($command.ScriptBlock.File)) {
            continue
        }
        $commandPath = [System.IO.Path]::GetFullPath($command.ScriptBlock.File)
        if (-not ($commandPath.StartsWith($rootPrefix, [System.StringComparison]::OrdinalIgnoreCase))) {
            continue
        }
        [void]$functionNames.Add($name)
    }
    foreach ($name in @($script:__openEdgeCliSourceFunctionNames)) {
        if (-not $functionNames.Contains([string]$name)) {
            [void]$functionNames.Add([string]$name)
        }
    }
    return @($functionNames)
}

function SubcommandList {
    param(
        $Context,
        [string[]]$Arguments
    )

    if ($Arguments -contains '--help') {
        Write-Output 'list options:'
        Write-Output '  --sbom             show component SBOM items.'
        Write-Output '  --test-coverage    show a small set of profiles/components covering install handlers.'
        Write-Output '  --cli-version <v>  save CLI version in the SBOM header.'
        Write-Output '  --auto-completion[=<command>] emit completion metadata.'
        Write-Output ''
        return 0
    }

    $selectedNames = New-Object System.Collections.ArrayList
    $componentArguments = New-Object System.Collections.ArrayList
    $currentComponent = ''
    $sbom = $false
    $testCoverage = $false
    $cliVersion = ''
    $completionCommand = $null
    for ($index = 0; $index -lt $Arguments.Count; $index++) {
        $argument = [string]$Arguments[$index]
        if ($argument -eq '--sbom') {
            $sbom = $true
        }
        elseif ($argument -eq '--test-coverage') {
            $testCoverage = $true
        }
        elseif ($argument -like '--cli-version=*') {
            $cliVersion = $argument.Substring(14)
        }
        elseif ($argument -eq '--cli-version') {
            if (($index + 1) -ge $Arguments.Count) {
                [Console]::Error.WriteLine('Missing value for --cli-version')
                return 3
            }
            $index++
            $cliVersion = [string]$Arguments[$index]
        }
        elseif ($argument -eq '--auto-completion') {
            $completionCommand = ''
        }
        elseif ($argument -like '--auto-completion=*') {
            $completionCommand = $argument.Substring('--auto-completion='.Length)
        }
        elseif ($argument -like '--*' -and $argument.Length -gt 2 -and ($Context.Names -contains $argument.Substring(2))) {
            $name = $argument.Substring(2)
            if (-not $selectedNames.Contains($name)) { [void]$selectedNames.Add($name) }
            [void]$componentArguments.Add($argument)
            $currentComponent = $name
        }
        elseif (($Context.Names -contains $argument) -and (-not $selectedNames.Contains($argument))) {
            [void]$selectedNames.Add($argument)
        }
        elseif ($argument.StartsWith('-')) {
            if (-not [string]::IsNullOrEmpty($currentComponent)) {
                [void]$componentArguments.Add($argument)
            }
            continue
        }
        elseif (-not [string]::IsNullOrEmpty($currentComponent)) {
            [void]$componentArguments.Add($argument)
        }
        else {
            [Console]::Error.WriteLine('Unknown component: {0}' -f $argument)
            return 3
        }
    }

    $componentArgumentArray = [string[]]$componentArguments.ToArray()
    $allNames = @($Context.Names | Sort-Object -Unique)
    if ($null -ne $completionCommand) {
        if ([string]::IsNullOrEmpty($completionCommand)) {
            $completionCommands = @('install', 'remove', 'start', 'stop', 'list', 'setup', 'resume')
            Write-Output ('cmds {0}' -f ($completionCommands -join ' '))
            Write-Output ('names {0}' -f ($allNames -join ' '))
            return 0
        }

        $state = '-'
        switch ($completionCommand) {
            'install' { $flags = '--continue --dry-run --reinstall --validate' }
            'start' { $flags = '--continue --dry-run'; $state = 'installed' }
            'stop' { $flags = '--dry-run --stop-all'; $state = 'started' }
            'remove' { $flags = '--dry-run --remove-all'; $state = 'installed' }
            'list' { $flags = '--sbom --test-coverage --cli-version --auto-completion' }
            default { $flags = '--continue --dry-run' }
        }
        Write-Output ('flags {0} {1}' -f $completionCommand, $flags)
        Write-Output ('state {0} {1}' -f $completionCommand, $state)
        if ($state -eq 'installed') {
            Write-Output ('active {0}' -f ((ActGetStateNames -Context $Context -StateName 'installed') -join ' '))
        }
        elseif ($state -eq 'started') {
            Write-Output ('active {0}' -f ((ActGetStateNames -Context $Context -StateName 'states') -join ' '))
        }
        foreach ($name in $allNames) {
            if ($completionCommand -eq 'list') {
                Write-Output ('mod {0} {1}' -f $completionCommand, $name)
                continue
            }
            $expandedNames = @(ActExpandModules -Context $Context -ActName $completionCommand -Modules @($name) -Arguments @())
            foreach ($expandedName in $expandedNames) {
                if ($Context.Functions.ContainsKey($completionCommand + '_' + $expandedName)) {
                    Write-Output ('mod {0} {1}' -f $completionCommand, $name)
                    break
                }
            }
        }
        return 0
    }

    $requestedNames = @($selectedNames)
    if ($requestedNames.Count -eq 0) {
        $requestedNames = $allNames
    }

    if ($sbom) {
        $handles = @(ActFindDeps -Context $Context -ActName 'install' -Names $requestedNames -Arguments $componentArgumentArray)
        if ($handles.Count -eq 0) {
            [Console]::Error.WriteLine('No installable components from {0}' -f ($requestedNames -join ' '))
            return 3
        }

        $installNames = New-Object System.Collections.ArrayList
        foreach ($handler in $handles) {
            if ([string]$handler -match '^Windows\d+Install(.+)$') {
                $name = ConvertFrom-ActFunctionSuffix -Name $Matches[1]
                if (-not $installNames.Contains($name)) { [void]$installNames.Add($name) }
            }
        }
        Write-Output '---'
        EnsureSbomFormat -Key 'schema-version' -Values @('1')
        if (-not [string]::IsNullOrEmpty($cliVersion)) {
            EnsureSbomFormat -Key 'cli-version' -Values @($cliVersion)
        }
        EnsureSbomFormat -Key 'install-cmdline' -Values (@('openedge-cli', 'install') + $requestedNames + $componentArgumentArray)
        EnsureSbomFormat -Key 'module-list' -Values @($requestedNames)
        foreach ($handler in @($handles | Sort-Object)) {
            if ([string]$handler -match '^Windows\d+Install(.+)$') {
                $name = ConvertFrom-ActFunctionSuffix -Name $Matches[1]
                $sbomKey = 'sbom_' + $name
                if ($Context.Functions.ContainsKey($sbomKey)) {
                    $handlerArguments = @($installNames) + '--' + $componentArgumentArray
                    foreach ($line in @(& ([string]$Context.Functions[$sbomKey]) -Arguments $handlerArguments)) {
                        if ($null -ne $line) { [Console]::Out.WriteLine([string]$line) }
                    }
                }
                Write-Output '---'
            }
        }
        return 0
    }

    if ($testCoverage) {
        $closures = @{}
        $target = @{}
        foreach ($candidate in $requestedNames) {
            $closure = New-Object System.Collections.ArrayList
            foreach ($name in @(ActExpandModules -Context $Context -ActName 'install' -Modules @($candidate) -Arguments @())) {
                if ($Context.Functions.ContainsKey('install_' + $name)) {
                    [void]$closure.Add($name)
                    $target[$name] = $true
                }
            }
            if ($closure.Count -gt 0) { $closures[$candidate] = @($closure) }
        }
        if ($target.Count -eq 0) {
            [Console]::Error.WriteLine('No installable components')
            return 3
        }

        $picked = New-Object System.Collections.ArrayList
        $covered = @{}
        while ($covered.Count -lt $target.Count) {
            $best = ''
            $bestGain = 0
            $bestSize = [int]::MaxValue
            foreach ($candidate in @($closures.Keys | Sort-Object)) {
                if ($picked.Contains($candidate)) { continue }
                $gain = 0
                foreach ($name in $closures[$candidate]) { if (-not $covered.ContainsKey($name)) { $gain++ } }
                if (($gain -gt $bestGain) -or (($gain -eq $bestGain) -and ($gain -gt 0) -and ($closures[$candidate].Count -lt $bestSize))) {
                    $best = [string]$candidate
                    $bestGain = $gain
                    $bestSize = $closures[$candidate].Count
                }
            }
            if ([string]::IsNullOrEmpty($best)) { break }
            [void]$picked.Add($best)
            foreach ($name in $closures[$best]) { $covered[$name] = $true }
        }

        $counts = @{}
        foreach ($candidate in $picked) {
            foreach ($name in $closures[$candidate]) { $counts[$name] = 1 + [int]$counts[$name] }
        }
        foreach ($candidate in @($picked | Sort-Object { $closures[$_].Count } -Descending)) {
            $redundant = $true
            foreach ($name in $closures[$candidate]) { if ($counts[$name] -le 1) { $redundant = $false; break } }
            if ($redundant) {
                [void]$picked.Remove($candidate)
                foreach ($name in $closures[$candidate]) { $counts[$name]-- }
            }
        }

        $shown = @{}
        $coverageLines = New-Object System.Collections.ArrayList
        foreach ($candidate in $picked) {
            $newComponents = New-Object System.Collections.ArrayList
            foreach ($name in $closures[$candidate]) {
                if (-not $shown.ContainsKey($name)) {
                    $shown[$name] = $true
                    [void]$newComponents.Add($name)
                }
            }
            [void]$coverageLines.Add([pscustomobject]@{ Component = $candidate; Adds = ('+' + $newComponents.Count); Components = '[' + ($newComponents -join ' ') + ']' })
        }
        $coverageLines | EnsureColumns
        return 0
    }

    $profileLines = New-Object System.Collections.ArrayList
    $moduleLines = New-Object System.Collections.ArrayList
    $allCommands = @($Context.Commands)
    $allModules = @($Context.Modules | Sort-Object)
    $profileFunctions = @(ActGet -Operation 'prefix' -Prefix 'profile_' -Context $Context)
    $moduleCommandMap = @{}

    foreach ($moduleName in $allModules) {
        $moduleCommands = New-Object System.Collections.ArrayList
        foreach ($commandName in $allCommands) {
            $expandedNames = @(ActExpandModules -Context $Context -ActName $commandName -Modules @($moduleName) -Arguments @())
            foreach ($expandedName in $expandedNames) {
                if ($Context.Functions.ContainsKey($commandName + '_' + $expandedName)) {
                    if (-not $moduleCommands.Contains($commandName)) { [void]$moduleCommands.Add($commandName) }
                    break
                }
            }
        }
        $moduleCommandMap[$moduleName] = @($moduleCommands)
        if (($selectedNames.Count -gt 0) -and (-not $selectedNames.Contains($moduleName))) { continue }
        [void]$moduleLines.Add([pscustomobject]@{ Name = $moduleName; Commands = '[' + (($moduleCommandMap[$moduleName] -join ' ')) + ']' })
    }

    foreach ($profileFunction in $profileFunctions) {
        if ($profileFunction -match '^Windows\d+Profile(.+)$') {
            $profileName = ConvertFrom-ActFunctionSuffix -Name $Matches[1]
            if (($allModules -contains $profileName) -or (($selectedNames.Count -gt 0) -and (-not $selectedNames.Contains($profileName)))) { continue }

            $profileCommands = New-Object System.Collections.ArrayList
            foreach ($commandName in $allCommands) {
                foreach ($expandedName in @(& $profileFunction $commandName)) {
                    $expandedModule = [string]$expandedName
                    if ($moduleCommandMap.ContainsKey($expandedModule) -and ($moduleCommandMap[$expandedModule] -contains $commandName)) {
                        if (-not $profileCommands.Contains($commandName)) { [void]$profileCommands.Add($commandName) }
                        break
                    }
                }
            }
            [void]$profileLines.Add([pscustomobject]@{ Name = $profileName; Commands = '[' + (($profileCommands -join ' ')) + ']' })
        }
    }

    if ($profileLines.Count -gt 0) {
        Write-Output 'List of Profiles:'
        $profileLines | EnsureColumns
        Write-Output ''
    }
    if ($moduleLines.Count -gt 0) {
        Write-Output 'List of Components:'
        $moduleLines | Sort-Object Name | EnsureColumns
        Write-Output ''
    }
    return 0
}

function SubcommandSetup {
    param(
        $Context,
        [string[]]$Arguments
    )

    if ($Arguments -contains '--help') {
        [Console]::Out.WriteLine('setup options:')
        [Console]::Out.WriteLine('  setup           reconstruct the installer under the user profile.')
        [Console]::Out.WriteLine('')
        return 0
    }

    $localAppData = $env:LOCALAPPDATA
    if ([string]::IsNullOrEmpty($localAppData)) {
        $localAppData = Join-Path $env:HOME '.local/share'
    }
    $installerDirectory = Join-Path $localAppData 'Programs/openedge-cli'
    $installerPath = Join-Path $installerDirectory 'openedge-cli.ps1'
    if (-not (Test-Path $installerDirectory)) {
        [void](New-Item -ItemType Directory -Path $installerDirectory -Force)
    }

    $functionNames = @(Get-FinalizedInstallerFunctionNames -ScriptPath (Get-CurrentScriptPath -PreferredPath $null -FunctionName 'SubcommandSetup'))

    $builder = New-Object System.Collections.ArrayList
    [void]$builder.Add('Set-StrictMode -Version 2.0')
    foreach ($functionName in $functionNames) {
        $functionBody = [string]((Get-Item -LiteralPath ('Function:\' + $functionName)).ScriptBlock.ToString())
        [void]$builder.Add(('function {0} {{' -f $functionName))
        foreach ($functionLine in ($functionBody -split "`r?`n")) {
            [void]$builder.Add($functionLine)
        }
        [void]$builder.Add('}')
        [void]$builder.Add('')
    }
    [void]$builder.Add('$__openEdgeCliEnvArgs = ConvertTo-OpenEdgeArgumentList -Text ([Environment]::GetEnvironmentVariable(''OPENEDGE_CLI_ARGS''))')
    [void]$builder.Add('$__openEdgeCliScriptArgs = @($args)')
    [void]$builder.Add('$__openEdgeCliDefaultInstall = @()')
    [void]$builder.Add('$__openEdgeCliDefaultStart = @()')
    [void]$builder.Add('$__openEdgeCliInvocationPath = $null')
    [void]$builder.Add('if ($MyInvocation.MyCommand) { $__openEdgeCliInvocationPath = $MyInvocation.MyCommand.Path }')
    [void]$builder.Add('$__openEdgeCliEnableImplicitDefaults = [string]::IsNullOrEmpty($__openEdgeCliInvocationPath)')
    [void]$builder.Add('if ($MyInvocation.InvocationName -eq ''.'') { $__openEdgeCliEnableImplicitDefaults = $false }')
    [void]$builder.Add('$__openEdgeCliRegisteredExitCleanupEvent = $false')
    [void]$builder.Add('$__openEdgeCliExitCleanupEvent = Get-EventSubscriber -SourceIdentifier PowerShell.Exiting -ErrorAction SilentlyContinue | Where-Object { $_.Action -and $_.Action.ToString().Contains(''EnsureSudoStopSession'') } | Select-Object -First 1')
    [void]$builder.Add('if ($null -eq $__openEdgeCliExitCleanupEvent) {')
    [void]$builder.Add('    $__openEdgeCliExitCleanupEvent = Register-EngineEvent -SourceIdentifier PowerShell.Exiting -SupportEvent -Action { if (Get-Command -Name ''EnsureSudoStopSession'' -ErrorAction SilentlyContinue) { EnsureSudoStopSession } }')
    [void]$builder.Add('    $__openEdgeCliRegisteredExitCleanupEvent = $true')
    [void]$builder.Add('}')
    [void]$builder.Add('$__openEdgeCliFinalArgs = @(Get-EntryPointArguments -ScriptArgs $__openEdgeCliScriptArgs -EnvArgs $__openEdgeCliEnvArgs -ScriptPath $__openEdgeCliInvocationPath -DefaultInstall $__openEdgeCliDefaultInstall -DefaultStart $__openEdgeCliDefaultStart -EnableImplicitDefaults $__openEdgeCliEnableImplicitDefaults)')
    [void]$builder.Add('$__openEdgeCliExitCode = 1')
    [void]$builder.Add('try {')
    [void]$builder.Add('    $__openEdgeCliExitCode = main -Arguments @($__openEdgeCliFinalArgs) -ScriptPath $__openEdgeCliInvocationPath')
    [void]$builder.Add('}')
    [void]$builder.Add('finally {')
    [void]$builder.Add('    if ($__openEdgeCliRegisteredExitCleanupEvent -and ($null -ne $__openEdgeCliExitCleanupEvent)) {')
    [void]$builder.Add('        Unregister-Event -SubscriptionId $__openEdgeCliExitCleanupEvent.Id -ErrorAction SilentlyContinue')
    [void]$builder.Add('    }')
    [void]$builder.Add('    if (Get-Command -Name ''EnsureSudoStopSession'' -ErrorAction SilentlyContinue) {')
    [void]$builder.Add('        EnsureSudoStopSession')
    [void]$builder.Add('    }')
    [void]$builder.Add('}')
    [void]$builder.Add('if (-not [string]::IsNullOrEmpty($__openEdgeCliInvocationPath)) { exit $__openEdgeCliExitCode }')
    [System.IO.File]::WriteAllLines($installerPath, [string[]]$builder)
    Write-Output ('Installer reconstructed at {0}' -f $installerPath)

    $completionPath = Join-Path $installerDirectory 'openedge-cli-completion.ps1'
    $allNames = @($Context.Names | Sort-Object -Unique)
    $completionCommands = New-Object System.Collections.ArrayList
    foreach ($entry in @(Get-SubcommandSpecs)) {
        if (-not $completionCommands.Contains([string]$entry.Name)) {
            [void]$completionCommands.Add([string]$entry.Name)
        }
    }
    $escapedCommands = @($completionCommands | ForEach-Object { ($_ -replace "'", "''") })
    $escapedInstallerPath = $installerPath.Replace("'", "''")
    $completionScript = @(
        'Register-ArgumentCompleter -CommandName openedge-cli.ps1,openedge-cli -ScriptBlock {',
        '    param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)',
        ('    $commands = @(''{0}'')' -f ($escapedCommands -join ''',''')),
        ('    $installerPath = ''{0}''' -f $escapedInstallerPath),
        '    $words = @($commandAst.CommandElements | ForEach-Object { $_.Extent.Text })',
        '    $argumentWords = @($words | Select-Object -Skip 1)',
        '    if (($argumentWords.Count -eq 0) -or (($argumentWords.Count -eq 1) -and ($wordToComplete -eq $argumentWords[0]))) {',
        '        foreach ($item in $commands) { if ($item -like ($wordToComplete + ''*'')) { Write-Output (New-Object System.Management.Automation.CompletionResult ($item, $item, ''ParameterValue'', $item)) } }',
        '        return',
        '    }',
        '    $command = [string]$argumentWords[0]',
        '    if ($commands -notcontains $command) { return }',
        '    $metadata = @(& powershell.exe -NoProfile -File $installerPath list (''--auto-completion={0}'' -f $command) 2>$null)',
        '    $flags = @(); $state = ''-''; $active = @(); $names = @()',
        '    foreach ($line in $metadata) {',
        '        if ($line -match ''^flags\s+'') { $flags = @($line -split ''\s+'' | Select-Object -Skip 2) }',
        '        elseif ($line -match ''^state\s+'') { $state = ($line -split ''\s+'')[2] }',
        '        elseif ($line -match ''^active\s+'') { $active = @($line -split ''\s+'' | Select-Object -Skip 1) }',
        '        elseif ($line -match ''^mod\s+'') { $names += ($line -split ''\s+'')[2] }',
        '    }',
        '    if ($state -eq ''installed'' -or $state -eq ''started'') { $names = $active }',
        '    $candidates = @($flags + $names | Sort-Object -Unique)',
        '    foreach ($item in $candidates) { if ($item -like ($wordToComplete + ''*'')) { Write-Output (New-Object System.Management.Automation.CompletionResult ($item, $item, ''ParameterValue'', $item)) } }',
        '}'
    )
    [System.IO.File]::WriteAllLines($completionPath, [string[]]$completionScript)
    Write-Output ('PowerShell completion created at {0}' -f $completionPath)

    $commandShimPath = Join-Path $installerDirectory 'openedge-cli.cmd'
    $commandShim = @(
        '@echo off',
        'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0openedge-cli.ps1" %*'
    )
    [System.IO.File]::WriteAllLines($commandShimPath, [string[]]$commandShim)
    Write-Output ('Command shim created at {0}' -f $commandShimPath)

    $userPath = [Environment]::GetEnvironmentVariable('PATH', 'User')
    $pathEntries = New-Object System.Collections.ArrayList
    if (-not [string]::IsNullOrEmpty($userPath)) {
        foreach ($entry in ($userPath -split ';')) {
            if (-not [string]::IsNullOrEmpty($entry)) {
                [void]$pathEntries.Add($entry)
            }
        }
    }
    $normalizedTarget = $installerDirectory.TrimEnd('\')
    $alreadyOnPath = $false
    foreach ($entry in $pathEntries) {
        if ($entry.TrimEnd('\') -ieq $normalizedTarget) {
            $alreadyOnPath = $true
            break
        }
    }
    if (-not $alreadyOnPath) {
        [void]$pathEntries.Add($installerDirectory)
        [Environment]::SetEnvironmentVariable('PATH', ($pathEntries -join ';'), 'User')
        Write-Output ('Added {0} to your user PATH. Restart your terminal to use ''openedge-cli''.' -f $installerDirectory)
    }
    if (($env:PATH -split ';') -notcontains $installerDirectory) {
        $env:PATH = '{0};{1}' -f $env:PATH, $installerDirectory
    }
    return 0
}

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0
$script:ActLoggerConsoleState = $null
$script:ActLoggerInterrupted = $false

function ActLoggerShowInterrupted {
    [CmdletBinding()]
    param(
        [string]$ProjectPath
    )

    $terminalState = $script:ActLoggerConsoleState
    if ($null -ne $terminalState) {
        if ($terminalState.CancelHandlerRegistered) {
            try { [Console]::remove_CancelKeyPress($terminalState.CancelHandler) } catch { }
        }
        foreach ($streamObject in @($terminalState.RelayWriter, $terminalState.RelayStream, $terminalState.LogWriter, $terminalState.LogStream)) {
            if ($null -ne $streamObject) {
                try { $streamObject.Flush(); $streamObject.Dispose() } catch { }
            }
        }
        if ($terminalState.Interactive) {
            try {
                [Console]::CursorVisible = $terminalState.CursorVisible
            }
            catch { }
        }
    }

    $logFile = Join-Path $ProjectPath ((Get-Date).ToString('yyyy-MM-dd') + '.logs')
    $script:ActLoggerInterrupted = $true
    $tailLines = @(Get-Content -LiteralPath $logFile -Tail 12 -ErrorAction SilentlyContinue)
    if (($null -ne $terminalState) -and $terminalState.Interactive) {
        $dashboardTop = [int]$terminalState.DashboardTop
        $dashboardHeight = [Math]::Max(1, [Math]::Min([int]$terminalState.DashboardHeight, [Console]::WindowHeight - $dashboardTop - 2))
        $width = [Math]::Min([int]$terminalState.Width, [Console]::WindowWidth - 1)
        $paneTop = $dashboardTop + 3
        $paneBottom = $dashboardTop + $dashboardHeight - 3
        for ($row = $paneTop; $row -lt $paneBottom; $row++) {
            [Console]::SetCursorPosition(0, $row)
            [Console]::ForegroundColor = [ConsoleColor]::Gray
            [Console]::Write((' ' * $width))
        }

        $paneCapacity = [Math]::Max(0, $paneBottom - $paneTop - 2)
        if ($paneCapacity -gt 0) {
            [Console]::SetCursorPosition(0, $paneTop + 1)
            [Console]::ForegroundColor = [ConsoleColor]::Yellow
            [Console]::Write('Interrupted (Ctrl+C) | Last 12 log lines'.PadRight($width))
            $visibleCount = [Math]::Min($tailLines.Count, $paneCapacity)
            $tailStart = [Math]::Max(0, $tailLines.Count - $visibleCount)
            for ($index = 0; $index -lt $visibleCount; $index++) {
                $line = [string]$tailLines[$tailStart + $index]
                $color = [ConsoleColor]::Gray
                if ($line -match '^@@FAIL|^@@INTERRUPTED') { $color = [ConsoleColor]::Red }
                elseif ($line -match '^@@OK') { $color = [ConsoleColor]::Green }
                elseif ($line -match '^@@STEP') { $color = [ConsoleColor]::Cyan }
                elseif ($line -match '^@@HIGHLIGHT') { $color = [ConsoleColor]::Yellow }
                [Console]::SetCursorPosition(0, $paneTop + 2 + $index)
                [Console]::ForegroundColor = $color
                if ($line.Length -gt $width) { $line = $line.Substring(0, $width) }
                [Console]::Write($line.PadRight($width))
            }
        }
        [Console]::SetCursorPosition(0, [Math]::Min($dashboardTop + $dashboardHeight, [Console]::WindowHeight - 1))
        [Console]::CursorVisible = $terminalState.CursorVisible
        if ($null -ne $terminalState.OutputEncoding) {
            [Console]::OutputEncoding = $terminalState.OutputEncoding
        }
    }
    else {
        [Console]::Error.WriteLine('Installation interrupted (Ctrl+C). Last 12 log lines:')
        foreach ($line in $tailLines) {
            [Console]::Error.WriteLine([string]$line)
        }
    }

    $script:ActLoggerConsoleState = $null
}

function ActSequentialLogs {
    [CmdletBinding()]
    param(
        [Parameter(ValueFromPipeline = $true)]
        [string]$InputObject,
        [string]$ProjectPath,
        [string]$CommandLine
    )

    begin {
        if (-not (Test-Path -LiteralPath $ProjectPath)) {
            [void](New-Item -ItemType Directory -Path $ProjectPath -Force)
        }

        $logFile = Join-Path $ProjectPath ((Get-Date).ToString('yyyy-MM-dd') + '.logs')
        $logFileStream = New-Object System.IO.FileStream($logFile, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite)
        $logStreamWriter = New-Object System.IO.StreamWriter($logFileStream)
        $logStreamWriter.AutoFlush = $true
        $logStreamWriter.WriteLine(('========== {0} ==========' -f (Get-Date).ToString('s')))
        $logStreamWriter.WriteLine(('@@COMMAND {0}' -f $CommandLine))

        $relayLogFile = [Environment]::GetEnvironmentVariable('OPENEDGE_CLI_RELAY_LOG')
        $relayFileStream = $null
        $relayStreamWriter = $null
        if (-not [string]::IsNullOrEmpty($relayLogFile)) {
            $relayFileStream = New-Object System.IO.FileStream($relayLogFile, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite)
            $relayStreamWriter = New-Object System.IO.StreamWriter($relayFileStream)
            $relayStreamWriter.AutoFlush = $true
        }

        $statusByComponent = @{}
        $elapsedByComponent = @{}
        $startedByComponent = @{}
        $highlightsByComponent = @{}
        $lastDetailByComponent = @{}
        $componentOrder = New-Object System.Collections.ArrayList
        $failureLogLines = New-Object System.Collections.ArrayList
        $cancelState = [pscustomobject]@{ Requested = $false }
        $cancelKeyPressHandler = $null
        $cancelHandlerRegistered = $false
        $currentComponent = ''
        $currentStep = 'Preparing'
        $currentPercent = $null
        $renderState = [pscustomobject]@{ Frame = 0; Height = 0 }
        $wallStart = Get-Date
        $isInteractive = $false
        $dashboardTop = 0
        $dashboardHeight = 0
        $uiWidth = 0
        $cursorWasVisible = $true
        $originalOutputEncoding = $null
        $restoreOutputEncoding = $false
        $useUnicode = $false

        try {
            $isInteractive = -not ([Console]::IsOutputRedirected -or [Console]::IsErrorRedirected)
            if ($isInteractive) {
                $originalOutputEncoding = [Console]::OutputEncoding
                $restoreOutputEncoding = $true
                [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
                $useUnicode = ([Console]::OutputEncoding.CodePage -eq 65001)
                $cancelHandlerScript = {
                    param($sender, $eventArgs)
                    $eventArgs.Cancel = $true
                    $cancelState.Requested = $true
                }.GetNewClosure()
                $cancelKeyPressHandler = [System.ConsoleCancelEventHandler]$cancelHandlerScript
                [Console]::add_CancelKeyPress($cancelKeyPressHandler)
                $cancelHandlerRegistered = $true
                $windowWidth = [Console]::WindowWidth
                $windowHeight = [Console]::WindowHeight
                if (($windowWidth -lt 56) -or ($windowHeight -lt 14)) {
                    $isInteractive = $false
                }
                else {
                    $cursorWasVisible = [Console]::CursorVisible
                    $uiWidth = $windowWidth - 1
                    $dashboardHeight = $windowHeight - 2
                    [Console]::Clear()
                    $dashboardTop = [int][Math]::Floor(($windowHeight - $dashboardHeight) / 2)
                    [Console]::SetCursorPosition(0, $dashboardTop)
                    [Console]::CursorVisible = $false
                }
            }
        }
        catch {
            try { [Console]::CursorVisible = $cursorWasVisible } catch { }
            if ($restoreOutputEncoding -and ($null -ne $originalOutputEncoding)) {
                try { [Console]::OutputEncoding = $originalOutputEncoding } catch { }
                $restoreOutputEncoding = $false
            }
            $isInteractive = $false
        }
        $script:ActLoggerConsoleState = [pscustomobject]@{
            Interactive = $isInteractive
            CursorVisible = $cursorWasVisible
            OutputEncoding = $originalOutputEncoding
            DashboardTop = $dashboardTop
            DashboardHeight = $dashboardHeight
            Width = $uiWidth
            CancelHandler = $cancelKeyPressHandler
            CancelHandlerRegistered = $cancelHandlerRegistered
            CancelState = $cancelState
            LogWriter = $logStreamWriter
            LogStream = $logFileStream
            RelayWriter = $relayStreamWriter
            RelayStream = $relayFileStream
        }
        $script:ActLoggerInterrupted = $false

        function Format-Elapsed {
            param(
                [timespan]$Elapsed
            )

            if ($Elapsed.TotalHours -ge 1) {
                return ('{0:hh\:mm\:ss}' -f $Elapsed)
            }
            return ('{0:mm\:ss}' -f $Elapsed)
        }

        function Write-LogLine {
            param(
                [string]$Line
            )

            $logStreamWriter.WriteLine($Line)
            if ($null -ne $relayStreamWriter) {
                $relayStreamWriter.WriteLine($Line)
            }
        }

        function Write-DashboardAt {
            param(
                [int]$Row,
                [int]$Column,
                [int]$Width,
                [string]$Text,
                [ConsoleColor]$Foreground = [ConsoleColor]::Gray,
                [ConsoleColor]$Background = [ConsoleColor]::Black,
                [switch]$NoPad
            )

            if (-not $isInteractive -or ($Width -le 0)) { return }
            $absoluteRow = $dashboardTop + $Row
            if (($absoluteRow -lt 0) -or ($absoluteRow -ge [Console]::WindowHeight)) { return }
            $safeColumn = [Math]::Max(0, $Column)
            $availableWidth = [Math]::Min($Width, [Console]::WindowWidth - $safeColumn - 1)
            if ($availableWidth -le 0) { return }
            if ($Text.Length -gt $availableWidth) {
                $Text = $Text.Substring(0, $availableWidth)
            }
            $line = if ($NoPad) { $Text } else { $Text.PadRight($availableWidth) }
            $oldForeground = [Console]::ForegroundColor
            $oldBackground = [Console]::BackgroundColor
            try {
                [Console]::SetCursorPosition($safeColumn, $absoluteRow)
                [Console]::ForegroundColor = $Foreground
                [Console]::BackgroundColor = $Background
                [Console]::Write($line)
            }
            finally {
                [Console]::ForegroundColor = $oldForeground
                [Console]::BackgroundColor = $oldBackground
            }
        }

        function Render-Dashboard {
            if (-not $isInteractive) { return }

            try {
                $windowHeight = [Console]::WindowHeight
                $windowWidth = [Console]::WindowWidth
                $uiWidth = $windowWidth - 1
                $dashboardHeight = [Math]::Max(1, $windowHeight - $dashboardTop - 2)
                if (($dashboardHeight -lt 10) -or ($uiWidth -lt 48)) { return }
                if ($renderState.Height -gt $dashboardHeight) {
                    for ($staleRow = $dashboardHeight; $staleRow -lt $renderState.Height; $staleRow++) {
                        Write-DashboardAt -Row $staleRow -Column 0 -Width $uiWidth -Text ''
                    }
                }
                $renderState.Height = $dashboardHeight

                $now = Get-Date
                $elapsed = Format-Elapsed -Elapsed ($now - $wallStart)
                $doneCount = 0
                $failedCount = 0
                foreach ($component in $componentOrder) {
                    if ($statusByComponent[$component] -eq 'ok') { $doneCount++ }
                    elseif ($statusByComponent[$component] -eq 'failed') { $failedCount++ }
                }

                $rows = New-Object System.Collections.ArrayList
                $title = 'OEP INSTALLER   {0}' -f (($CommandLine -split '\s+')[0].ToUpperInvariant())
                [void]$rows.Add($title.PadRight([Math]::Max(0, $uiWidth - 22)) + ('{0}/{1} complete   {2} elapsed' -f $doneCount, $componentOrder.Count, $elapsed))
                $separator = if ($useUnicode) { [string][char]0x2500 } else { '=' }
                [void]$rows.Add(($separator * $uiWidth))
                [void]$rows.Add(('Components  {0}  |  {1} failed' -f $componentOrder.Count, $failedCount))

                $listTop = $rows.Count
                $footerRows = 3
                $listCapacity = [Math]::Max(1, $dashboardHeight - $listTop - $footerRows - 1)
                $viewStart = 0
                if ($failureLogLines.Count -gt 0) {
                    [void]$rows.Add('')
                    $tailHeading = if ($script:ActLoggerInterrupted) { 'Interrupted (Ctrl+C) | last 12 log lines' } else { 'Recent log lines (last 12)' }
                    [void]$rows.Add($tailHeading)
                    $tailCapacity = [Math]::Max(1, $listCapacity - 2)
                    $tailStart = [Math]::Max(0, $failureLogLines.Count - $tailCapacity)
                    for ($tailIndex = $tailStart; $tailIndex -lt $failureLogLines.Count; $tailIndex++) {
                        [void]$rows.Add((' {0}' -f [string]$failureLogLines[$tailIndex]))
                    }
                }
                else {
                    $visibleCount = [Math]::Min($componentOrder.Count, $listCapacity)
                    if (($visibleCount -gt 0) -and ($currentComponent -ne '')) {
                        $currentIndex = $componentOrder.IndexOf($currentComponent)
                        if ($currentIndex -ge 0) {
                            $viewStart = [Math]::Max(0, $currentIndex - [int][Math]::Floor($visibleCount / 2))
                            $viewStart = [Math]::Min($viewStart, [Math]::Max(0, $componentOrder.Count - $visibleCount))
                        }
                    }
                    for ($visibleIndex = 0; $visibleIndex -lt $visibleCount; $visibleIndex++) {
                        $component = [string]$componentOrder[$viewStart + $visibleIndex]
                        $status = [string]$statusByComponent[$component]
                        $icon = switch ($status) {
                            'ok' { '[OK]' }
                            'failed' { '[!!]' }
                            'running' { '[>>]' }
                            default { '[  ]' }
                        }
                        $componentElapsed = [timespan]::Zero
                        if ($elapsedByComponent.ContainsKey($component)) {
                            $componentElapsed = [timespan]$elapsedByComponent[$component]
                        }
                        elseif ($startedByComponent.ContainsKey($component)) {
                            $componentElapsed = $now - [datetime]$startedByComponent[$component]
                        }
                        $line = ' {0}  {1,-24} {2,-10} {3,6}' -f $icon, $component, $status, (Format-Elapsed -Elapsed $componentElapsed)
                        [void]$rows.Add($line)
                    }
                    if ($componentOrder.Count -gt $visibleCount) {
                        [void]$rows.Add(('Showing {0}-{1} of {2} components' -f ($viewStart + 1), ($viewStart + $visibleCount), $componentOrder.Count))
                    }
                }
                while ($rows.Count -lt ($dashboardHeight - $footerRows)) { [void]$rows.Add('') }

                $highlights = @()
                if (($currentComponent -ne '') -and $highlightsByComponent.ContainsKey($currentComponent)) {
                    $highlights = @($highlightsByComponent[$currentComponent])
                }
                if ($highlights.Count -eq 0 -and ($currentComponent -ne '') -and $lastDetailByComponent.ContainsKey($currentComponent) -and ($statusByComponent[$currentComponent] -eq 'failed')) {
                    $highlights = @('Failure: ' + $lastDetailByComponent[$currentComponent])
                }
                $highlights = @($highlights | Select-Object -Last 2)
                [void]$rows.Add(('Highlights  {0}' -f $(if ($highlights.Count -gt 0) { $highlights[0] } else { 'No highlights yet' })))
                if ($highlights.Count -gt 1) {
                    [void]$rows.Add(('            {0}' -f $highlights[1]))
                }
                else {
                    [void]$rows.Add(('Overall     {0} elapsed' -f $elapsed))
                }
                [void]$rows.Add(('Status      {0} ok  |  {1} failed' -f $doneCount, $failedCount))

                for ($rowIndex = 0; $rowIndex -lt [Math]::Min($dashboardHeight, $rows.Count); $rowIndex++) {
                    $color = [ConsoleColor]::Gray
                    $plainRow = ([string]$rows[$rowIndex]).TrimStart()
                    if ($rowIndex -eq 0) { $color = [ConsoleColor]::Cyan }
                    elseif ($rowIndex -eq 1) { $color = [ConsoleColor]::DarkGray }
                    elseif ([string]$rows[$rowIndex] -match '^ \[OK\]') { $color = [ConsoleColor]::Green }
                    elseif ([string]$rows[$rowIndex] -match '^ \[!!\]') { $color = [ConsoleColor]::Red }
                    elseif ([string]$rows[$rowIndex] -match '^ \[>>\]') { $color = [ConsoleColor]::Yellow }
                    elseif ([string]$rows[$rowIndex] -match '^Highlights') { $color = [ConsoleColor]::Cyan }
                    elseif ($plainRow -match '^(Recent log lines|Interrupted \(Ctrl\+C\))') { $color = [ConsoleColor]::Yellow }
                    elseif ($plainRow -match '^@@FAIL|^@@INTERRUPTED') { $color = [ConsoleColor]::Red }
                    elseif ($plainRow -match '^@@OK') { $color = [ConsoleColor]::Green }
                    elseif ($plainRow -match '^@@STEP') { $color = [ConsoleColor]::Cyan }
                    elseif ($plainRow -match '^@@HIGHLIGHT') { $color = [ConsoleColor]::Yellow }
                    Write-DashboardAt -Row $rowIndex -Column 0 -Width $uiWidth -Text ([string]$rows[$rowIndex]) -Foreground $color
                }

                if (($failureLogLines.Count -eq 0) -and ($currentComponent -ne '') -and $statusByComponent.ContainsKey($currentComponent)) {
                    $panelWidth = [Math]::Min(56, $uiWidth - 4)
                    $panelHeight = 5
                    $panelLeft = [int][Math]::Floor(($uiWidth - $panelWidth) / 2)
                    $panelTop = [Math]::Max(2, [int][Math]::Floor(($dashboardHeight - $panelHeight) / 2))
                    $percentText = if ($null -ne $currentPercent) { '{0,3}%' -f $currentPercent } else { ' ...' }
                    $innerWidth = $panelWidth - 4
                    $titleText = '{0}   {1}' -f $currentComponent.ToUpperInvariant(), $percentText
                    $titleText = (' ' * [Math]::Max(0, [int][Math]::Floor(($innerWidth - $titleText.Length) / 2))) + $titleText
                    $titleText = $titleText.PadRight($innerWidth)
                    $barWidth = [Math]::Min(34, $innerWidth - 4)
                    $filledGlyph = if ($useUnicode) { [string][char]0x2588 } else { '#' }
                    $emptyGlyph = if ($useUnicode) { [string][char]0x2591 } else { '-' }
                    if ($null -ne $currentPercent) {
                        $filled = [int][Math]::Floor(($barWidth * $currentPercent) / 100)
                        $bar = ($filledGlyph * $filled) + ($emptyGlyph * ($barWidth - $filled))
                    }
                    else {
                        $frameChars = @('|', '/', '-', '\')
                        $bar = ('{0}{1}' -f $frameChars[$renderState.Frame % $frameChars.Count], ($emptyGlyph * ($barWidth - 1)))
                    }
                    $stepPadding = [Math]::Max(0, [int][Math]::Floor(($innerWidth - $currentStep.Length) / 2))
                    $stepText = ((' ' * $stepPadding) + $currentStep).PadRight($innerWidth)
                    $barCore = '[{0}]' -f $bar
                    $barLeftPadding = [Math]::Max(0, [int][Math]::Floor(($innerWidth - $barCore.Length) / 2))
                    $barRightPadding = [Math]::Max(0, $innerWidth - $barLeftPadding - $barCore.Length)
                    $progressColor = if (($statusByComponent[$currentComponent] -eq 'ok') -or ($currentPercent -eq 100)) { [ConsoleColor]::Green } else { [ConsoleColor]::Cyan }
                    $borderHorizontal = if ($useUnicode) { [string][char]0x2500 } else { '-' }
                    $borderVertical = if ($useUnicode) { [string][char]0x2502 } else { '|' }
                    $borderTopLeft = if ($useUnicode) { [string][char]0x250C } else { '+' }
                    $borderTopRight = if ($useUnicode) { [string][char]0x2510 } else { '+' }
                    $borderBottomLeft = if ($useUnicode) { [string][char]0x2514 } else { '+' }
                    $borderBottomRight = if ($useUnicode) { [string][char]0x2518 } else { '+' }
                    $topBorder = $borderTopLeft + ($borderHorizontal * ($panelWidth - 2)) + $borderTopRight
                    $bottomBorder = $borderBottomLeft + ($borderHorizontal * ($panelWidth - 2)) + $borderBottomRight
                    Write-DashboardAt -Row $panelTop -Column $panelLeft -Width $panelWidth -Text $topBorder -Foreground ([ConsoleColor]::Cyan)
                    $titlePrefix = $borderVertical + ' '
                    $titleSuffix = ' ' + $borderVertical
                    Write-DashboardAt -Row ($panelTop + 1) -Column $panelLeft -Width $titlePrefix.Length -Text $titlePrefix -Foreground ([ConsoleColor]::Cyan) -NoPad
                    Write-DashboardAt -Row ($panelTop + 1) -Column ($panelLeft + $titlePrefix.Length) -Width $titleText.Length -Text $titleText -Foreground ([ConsoleColor]::Cyan) -NoPad
                    Write-DashboardAt -Row ($panelTop + 1) -Column ($panelLeft + $titlePrefix.Length + $titleText.Length) -Width $titleSuffix.Length -Text $titleSuffix -Foreground ([ConsoleColor]::Cyan) -NoPad
                    $stepPrefix = $borderVertical + ' '
                    $stepSuffix = ' ' + $borderVertical
                    Write-DashboardAt -Row ($panelTop + 2) -Column $panelLeft -Width $stepPrefix.Length -Text $stepPrefix -Foreground ([ConsoleColor]::Cyan) -NoPad
                    Write-DashboardAt -Row ($panelTop + 2) -Column ($panelLeft + $stepPrefix.Length) -Width $stepText.Length -Text $stepText -Foreground ([ConsoleColor]::Gray) -NoPad
                    Write-DashboardAt -Row ($panelTop + 2) -Column ($panelLeft + $stepPrefix.Length + $stepText.Length) -Width $stepSuffix.Length -Text $stepSuffix -Foreground ([ConsoleColor]::Cyan) -NoPad
                    $progressRow = $panelTop + 3
                    $progressPrefix = $borderVertical + ' ' + (' ' * $barLeftPadding) + '['
                    $progressSuffix = ']' + (' ' * $barRightPadding) + ' ' + $borderVertical
                    Write-DashboardAt -Row $progressRow -Column $panelLeft -Width $progressPrefix.Length -Text $progressPrefix -Foreground ([ConsoleColor]::Cyan) -NoPad
                    Write-DashboardAt -Row $progressRow -Column ($panelLeft + $progressPrefix.Length) -Width $bar.Length -Text $bar -Foreground $progressColor -NoPad
                    Write-DashboardAt -Row $progressRow -Column ($panelLeft + $progressPrefix.Length + $bar.Length) -Width $progressSuffix.Length -Text $progressSuffix -Foreground ([ConsoleColor]::Cyan) -NoPad
                    Write-DashboardAt -Row ($panelTop + 4) -Column $panelLeft -Width $panelWidth -Text $bottomBorder -Foreground ([ConsoleColor]::Cyan)
                }

                $renderState.Frame++
                [Console]::SetCursorPosition(0, [Math]::Min($dashboardTop + $dashboardHeight, [Console]::WindowHeight - 1))
            }
            catch {
                try { [Console]::CursorVisible = $cursorWasVisible } catch { }
                if ($cancelHandlerRegistered) {
                    try { [Console]::remove_CancelKeyPress($cancelKeyPressHandler) } catch { }
                    $cancelHandlerRegistered = $false
                }
                $isInteractive = $false
            }
        }

        function Write-CompactEvent {
            param(
                [string]$Text,
                [ConsoleColor]$Color = [ConsoleColor]::Gray
            )

            if ($isInteractive) { return }
            Write-Output $Text
        }
    }

    process {
        $line = ''
        if ($null -ne $InputObject) { $line = [string]$InputObject }
        Write-LogLine -Line $line

        if ($cancelState.Requested -and ($currentComponent -ne '') -and ($statusByComponent[$currentComponent] -eq 'running')) {
            $statusByComponent[$currentComponent] = 'failed'
            $currentStep = 'Interrupted'
            $currentPercent = $null
            if ($startedByComponent.ContainsKey($currentComponent)) {
                $elapsedByComponent[$currentComponent] = (Get-Date) - [datetime]$startedByComponent[$currentComponent]
            }
            Write-LogLine -Line ('@@FAIL {0} interrupted by Ctrl+C' -f $currentComponent)
            $failureLogLines.Clear()
            foreach ($logLine in @(Get-Content -LiteralPath $logFile -Tail 12 -ErrorAction SilentlyContinue)) {
                [void]$failureLogLines.Add([string]$logLine)
            }
            Write-CompactEvent -Text ('[!!] {0} interrupted' -f $currentComponent) -Color Red
            Render-Dashboard
            return
        }

        if ($line -match '^@@COMP\s+(.+)$') {
            $currentComponent = $Matches[1].Trim()
            if (-not $componentOrder.Contains($currentComponent)) {
                [void]$componentOrder.Add($currentComponent)
            }
            $statusByComponent[$currentComponent] = 'running'
            $startedByComponent[$currentComponent] = Get-Date
            $highlightsByComponent[$currentComponent] = New-Object System.Collections.ArrayList
            $currentStep = 'Starting'
            $currentPercent = $null
            Write-CompactEvent -Text ('[>>] {0} started' -f $currentComponent) -Color Yellow
            Render-Dashboard
            return
        }

        if ($line -match '^@@STEP\s+(?:(\d{1,3})\s+)?(.+)$') {
            if ($Matches[1] -ne '') {
                $currentPercent = [Math]::Max(0, [Math]::Min(100, [int]$Matches[1]))
                $currentStep = $Matches[2].Trim()
                Write-CompactEvent -Text ('{0,3}%  {1}' -f $currentPercent, $currentStep) -Color Cyan
            }
            else {
                $currentPercent = $null
                $currentStep = $Matches[2].Trim()
                Write-CompactEvent -Text ('...  {0}' -f $currentStep) -Color Cyan
            }
            Render-Dashboard
            return
        }

        if ($line -match '^@@HIGHLIGHT(?:\s+(.+))?$') {
            if (($currentComponent -ne '') -and $highlightsByComponent.ContainsKey($currentComponent)) {
                if ([string]::IsNullOrWhiteSpace($Matches[1])) {
                    $highlightsByComponent[$currentComponent].Clear()
                }
                else {
                    [void]$highlightsByComponent[$currentComponent].Add($Matches[1].Trim())
                    while ($highlightsByComponent[$currentComponent].Count -gt 2) { $highlightsByComponent[$currentComponent].RemoveAt(0) }
                }
            }
            if (-not [string]::IsNullOrWhiteSpace($Matches[1])) {
                Write-CompactEvent -Text ('  {0}' -f $Matches[1].Trim()) -Color Cyan
            }
            Render-Dashboard
            return
        }

        if ($line -match '^@@OK(?:\s+(.+))?$') {
            $component = $currentComponent
            if ($Matches[1] -and ($Matches[1].Trim() -ne '')) { $component = $Matches[1].Trim() }
            if (($component -ne '') -and $startedByComponent.ContainsKey($component)) {
                $elapsedByComponent[$component] = (Get-Date) - [datetime]$startedByComponent[$component]
            }
            if ($component -ne '') { $statusByComponent[$component] = 'ok' }
            if ($component -eq $currentComponent) { $currentPercent = 100; $currentStep = 'Complete' }
            $elapsedText = if ($elapsedByComponent.ContainsKey($component)) { Format-Elapsed -Elapsed $elapsedByComponent[$component] } else { '00:00' }
            Write-CompactEvent -Text ('[OK] {0}  {1}' -f $component, $elapsedText) -Color Green
            Render-Dashboard
            return
        }

        if ($line -match '^@@FAIL(?:\s+(.+))?$') {
            $component = $currentComponent
            if ($Matches[1] -and ($Matches[1].Trim() -ne '')) { $component = $Matches[1].Trim() }
            if (($component -ne '') -and $startedByComponent.ContainsKey($component)) {
                $elapsedByComponent[$component] = (Get-Date) - [datetime]$startedByComponent[$component]
            }
            if ($component -ne '') {
                $statusByComponent[$component] = 'failed'
                if (-not $highlightsByComponent.ContainsKey($component)) {
                    $highlightsByComponent[$component] = New-Object System.Collections.ArrayList
                }
                if ($lastDetailByComponent.ContainsKey($component) -and ($lastDetailByComponent[$component] -ne '')) {
                    [void]$highlightsByComponent[$component].Add(('Failure: {0}' -f $lastDetailByComponent[$component]))
                }
            }
            $currentStep = 'Failed'
            $currentPercent = $null
            $failureLogLines.Clear()
            foreach ($logLine in @(Get-Content -LiteralPath $logFile -Tail 12 -ErrorAction SilentlyContinue)) {
                [void]$failureLogLines.Add([string]$logLine)
            }
            Write-CompactEvent -Text ('[!!] {0} failed' -f $component) -Color Red
            Render-Dashboard
            return
        }

        if (($currentComponent -ne '') -and (-not [string]::IsNullOrWhiteSpace($line))) {
            $lastDetailByComponent[$currentComponent] = $line
            Render-Dashboard
        }
    }

    end {
        try {
            if ($cancelState.Requested) {
                $script:ActLoggerInterrupted = $true
                Write-LogLine -Line '@@INTERRUPTED Ctrl+C requested'
                $currentStep = 'Interrupted'
                $currentPercent = $null
            }
            foreach ($component in $componentOrder) {
                if ($statusByComponent[$component] -eq 'running') {
                    $statusByComponent[$component] = 'failed'
                    $currentStep = 'Interrupted'
                    $currentPercent = $null
                    if ($startedByComponent.ContainsKey($component)) {
                        $elapsedByComponent[$component] = (Get-Date) - [datetime]$startedByComponent[$component]
                    }
                    Write-LogLine -Line ('@@FAIL {0} interrupted' -f $component)
                }
            }

            $okCount = 0
            $failedCount = 0
            foreach ($component in $componentOrder) {
                if ($statusByComponent[$component] -eq 'ok') { $okCount++ }
                elseif ($statusByComponent[$component] -eq 'failed') { $failedCount++ }
            }
            if (($failedCount -gt 0) -or $cancelState.Requested) {
                $logStreamWriter.Flush()
                $failureLogLines.Clear()
                foreach ($logLine in @(Get-Content -LiteralPath $logFile -Tail 12 -ErrorAction SilentlyContinue)) {
                    [void]$failureLogLines.Add([string]$logLine)
                }
            }
            $overallElapsed = Format-Elapsed -Elapsed ((Get-Date) - $wallStart)
            $logStreamWriter.WriteLine(('@@SUMMARY {0} ok, {1} failed, overall {2}' -f $okCount, $failedCount, $overallElapsed))
            $logStreamWriter.Flush()
            if ($null -ne $relayStreamWriter) { $relayStreamWriter.Flush() }

            if ($isInteractive) {
                Render-Dashboard
                [Console]::CursorVisible = $cursorWasVisible
                [Console]::WriteLine('')
            }
            else {
                Write-Output ('Summary: {0} ok, {1} failed  |  {2}' -f $okCount, $failedCount, $overallElapsed)
                if ($cancelState.Requested) { Write-Output 'Installation interrupted (Ctrl+C).' }
                if ($failureLogLines.Count -gt 0) {
                    Write-Output 'Recent log lines (last 12):'
                    foreach ($logLine in $failureLogLines) { Write-Output ([string]$logLine) }
                }
            }
        }
        finally {
            if ($cancelHandlerRegistered) {
                try { [Console]::remove_CancelKeyPress($cancelKeyPressHandler) } catch { }
            }
            if ($restoreOutputEncoding -and ($null -ne $originalOutputEncoding)) {
                try { [Console]::OutputEncoding = $originalOutputEncoding } catch { }
            }
            $script:ActLoggerConsoleState = $null
            if ($null -ne $logStreamWriter) { $logStreamWriter.Dispose() }
            if ($null -ne $logFileStream) { $logFileStream.Dispose() }
            if ($null -ne $relayStreamWriter) { $relayStreamWriter.Dispose() }
            if ($null -ne $relayFileStream) { $relayFileStream.Dispose() }
        }
    }
}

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
                if ($command.Name -match '^Windows(\d+)(Install|Remove|Start|Stop|Profile|Sbom)(.+)$') {
                    $verb = $Matches[2].ToLowerInvariant()
                    $moduleName = ConvertFrom-ActFunctionSuffix -Name $Matches[3]
                    if ($verb -eq 'sbom') {
                        $functions['sbom_' + $moduleName] = $command.Name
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
            foreach ($expandedModule in @(& $profileFunction $ActName @($Arguments))) {
                $expandedName = [string]$expandedModule
                if (($expandedName -ne '') -and (-not $seen.ContainsKey($expandedName))) {
                    [void]$queue.Add($expandedName)
                }
            }
        }
    }

    return @($seen.Keys)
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

    $stateRoot = Join-Path (EnsureProjectPath) $StateName
    if (-not (Test-Path -LiteralPath $stateRoot -PathType Container)) {
        return @()
    }

    $names = New-Object System.Collections.ArrayList
    foreach ($directory in Get-ChildItem -LiteralPath $stateRoot -Directory -ErrorAction SilentlyContinue | Sort-Object Name) {
        if (($Context.Modules -contains $directory.Name) -and (-not $names.Contains($directory.Name))) {
            [void]$names.Add($directory.Name)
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
        [string]$ModuleName,
        [string[]]$RemovalSet
    )

    $parents = New-Object System.Collections.ArrayList
    foreach ($installedName in @(ActGetStateNames -Context $Context -StateName 'installed')) {
        if (($RemovalSet -contains $installedName) -or (-not $Context.Functions.ContainsKey('remove_' + $installedName))) {
            continue
        }

        $dependencies = @(ActExpandModules -Context $Context -ActName 'install' -Modules @($installedName) -Arguments @())
        if (($dependencies -contains $ModuleName) -and (-not $parents.Contains($installedName))) {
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
                foreach ($name in @(ActGetStateNames -Context $Context -StateName 'states')) { [void]$resolvedArgs.Add($name) }
            }
            else {
                foreach ($name in @(ActGetSavedModules -Context $Context)) { [void]$resolvedArgs.Add($name) }
                if ($resolvedArgs.Count -eq 0) {
                    foreach ($name in @(ActGetStateNames -Context $Context -StateName 'states')) { [void]$resolvedArgs.Add($name) }
                }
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

    $parts = $ActDescriptor.Split(',')
    $actName = $parts[0]

    if ($Arguments -contains '--help') {
        Write-Output ('{0} options:' -f $actName)
        Write-Output '  --dry-run       dry-run operations'
        Write-Output '  --continue      ignore errors and proceed to the end'
        if ($actName -eq 'remove') {
            Write-Output '  --remove-all    remove all previously installed components'
        }
        elseif ($actName -eq 'stop') {
            Write-Output '  --stop-all      stop all previously started components'
        }
        if ($actName -eq 'install') {
            $handlers = @(ActGet -Operation 'prefix' -Prefix ($actName + '_') -Context $Context)
            if ($handlers.Count -gt 0) {
                Write-Output '  --reinstall  force reinstallation of the component if present.'
                Write-Output '  --validate   validate component features if present.'
            }
        }
        Write-Output ''
        return 0
    }

    $explicitNames = @(ActGetExplicitNames -Context $Context -Arguments $Arguments)
    if (($actName -eq 'install') -and ($Arguments -contains '--reinstall')) {
        $explicitInstallNames = @($explicitNames | Where-Object { $Context.Functions.ContainsKey('install_' + $_) })
        if ($explicitInstallNames.Count -eq 0) {
            [Console]::Error.WriteLine('--reinstall requires at least one explicitly named component')
            return 3
        }
    }
    $resolvedArguments = @(ActResolveArgs -Context $Context -ActName $actName -Arguments $Arguments)
    $requestedNames = @(ActGetExplicitNames -Context $Context -Arguments $resolvedArguments)
    $removeAll = ($actName -eq 'remove') -and ($Arguments -contains '--remove-all')
    $stopAll = ($actName -eq 'stop') -and ($Arguments -contains '--stop-all')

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
    foreach ($handler in $handles) {
        if ([string]$handler -match '^Windows\d+(?:Install|Remove|Start|Stop)(.+)$') {
            $moduleName = ConvertFrom-ActFunctionSuffix -Name $Matches[1]
            if (-not $resolvedModuleNames.Contains($moduleName)) {
                [void]$resolvedModuleNames.Add($moduleName)
            }
        }
    }
    $removalSet = @(ActExpandModules -Context $Context -ActName 'remove' -Modules $requestedNames -Arguments $resolvedArguments)

    $continueOnError = $resolvedArguments -contains '--continue'
    $dryRun = $resolvedArguments -contains '--dry-run'
    $projectPath = EnsureProjectPath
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
            $argumentSplit = ActExtractArgs -Context $Context -ActName $actName -ModuleName $moduleName -ResolvedModules @($resolvedModuleNames) -Arguments $resolvedArguments
            $globalHandlerArgs = @($argumentSplit.GlobalArgs | Where-Object { $_ -ne '--reinstall' })
            $moduleHandlerArgs = @($argumentSplit.ModuleArgs)
            if (($actName -eq 'install') -and ($resolvedArguments -contains '--reinstall') -and ($explicitNames -contains $moduleName) -and ($moduleHandlerArgs -notcontains '--reinstall')) {
                $moduleHandlerArgs += '--reinstall'
            }
            $invokeArgs = @($globalHandlerArgs + @($resolvedModuleNames) + '--' + $moduleHandlerArgs)
            $statePath = Join-Path (Join-Path $projectPath 'states') $moduleName
            $installedPath = Join-Path (Join-Path $projectPath 'installed') $moduleName

            if (($actName -eq 'remove') -and (-not $removeAll)) {
                $installedParents = @(ActGetInstalledParents -Context $Context -ModuleName $moduleName -RemovalSet $removalSet)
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
                [void](New-Item -ItemType Directory -Path $statePath -Force)
            }

            Write-Output ('@@COMP {0}' -f $moduleName)
            $previousErrorActionPreference = $ErrorActionPreference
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
                if ($actName -eq 'install') {
                    [void](New-Item -ItemType Directory -Path $installedPath -Force)
                }
                if (($actName -eq 'stop') -or ($actName -eq 'remove')) {
                    if (Test-Path $statePath) {
                        Remove-Item -Path $statePath -Force -Recurse -ErrorAction SilentlyContinue
                    }
                }
                if ($actName -eq 'remove' -and (Test-Path $installedPath)) {
                    Remove-Item -Path $installedPath -Force -Recurse -ErrorAction SilentlyContinue
                }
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
                $ErrorActionPreference = $previousErrorActionPreference
            }
        }
    } | ActSequentialLogs -ProjectPath $projectPath -CommandLine $commandLine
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

Set-StrictMode -Version 2.0

function EnsureColumns {
    [CmdletBinding()]
    param(
        [Parameter(ValueFromPipeline = $true)]
        $InputObject
    )

    begin {
        $items = New-Object System.Collections.ArrayList
    }

    process {
        [void]$items.Add($InputObject)
    }

    end {
        if ($items.Count -eq 0) {
            return
        }

        if ($items[0] -is [string]) {
            foreach ($item in $items) {
                Write-Output $item
            }
            return
        }

        $items | Format-Table -AutoSize | Out-String -Width 4096 | ForEach-Object {
            foreach ($line in $_ -split "`r?`n") {
                if ($line -ne '') {
                    Write-Output $line.TrimEnd()
                }
            }
        }
    }
}

Set-StrictMode -Version 2.0

function EnsureDiskSpace {
    param(
        [string]$Drive = $env:SystemDrive,
        [double]$MinimumGigabytes = 1
    )

    $driveRoot = [System.IO.Path]::GetPathRoot($Drive)
    if ([string]::IsNullOrEmpty($driveRoot)) {
        $driveRoot = $Drive
    }
    $driveLetter = $driveRoot.TrimEnd('\\')
    $disk = Get-CimInstance -ClassName Win32_LogicalDisk -Filter ("DeviceID = '{0}'" -f $driveLetter) -ErrorAction Stop
    $freeGigabytes = [math]::Round(($disk.FreeSpace / 1GB), 2)
    if ($freeGigabytes -lt $MinimumGigabytes) {
        throw ('Insufficient disk space on {0}. Need {1} GB, found {2} GB.' -f $driveLetter, $MinimumGigabytes, $freeGigabytes)
    }

    return $freeGigabytes
}

Set-StrictMode -Version 2.0

function EnsureGitClone {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Repository,
        [Parameter(Mandatory = $true)]
        [string]$Destination,
        [string]$Branch
    )

    if (Test-Path $Destination) {
        Write-Output ('Git clone target already exists. Skipping clone: {0}' -f $Destination)
        return $Destination
    }

    $arguments = @('clone', $Repository, $Destination)
    if (-not [string]::IsNullOrEmpty($Branch)) {
        $arguments = @('clone', '--branch', $Branch, $Repository, $Destination)
    }

    & git @arguments
    if ($LASTEXITCODE -ne 0) {
        throw ('git clone failed for {0}' -f $Repository)
    }

    return $Destination
}

Set-StrictMode -Version 2.0

function EnsureHfToken {
    param(
        [string[]]$Models
    )

    if (-not [string]::IsNullOrEmpty($env:HF_TOKEN)) {
        return $env:HF_TOKEN
    }

    $secureToken = Read-Host -Prompt 'Enter HF_TOKEN' -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureToken)
    try {
        $env:HF_TOKEN = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    }
    finally {
        if ($bstr -ne [IntPtr]::Zero) {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
        }
    }
    if ([string]::IsNullOrEmpty($env:HF_TOKEN)) {
        throw 'HF_TOKEN is required.'
    }

    return $env:HF_TOKEN
}

Set-StrictMode -Version 2.0

function EnsureIp {
    $addresses = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike '169.254.*' -and $_.IPAddress -ne '127.0.0.1' }
    return @($addresses)
}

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

Set-StrictMode -Version 2.0

function EnsurePortsOpen {
    param(
        [int[]]$Ports
    )

    $listeners = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue
    $listenerPorts = @{}
    foreach ($listener in @($listeners)) {
        $listenerPorts[[int]$listener.LocalPort] = $true
    }

    foreach ($port in $Ports) {
        if (-not $listenerPorts.ContainsKey([int]$port)) {
            throw ('Port {0} is not listening.' -f $port)
        }
    }

    return $true
}

Set-StrictMode -Version 2.0

function EnsureProjectPath {
    $rootPath = $env:LOCALAPPDATA
    if ([string]::IsNullOrEmpty($rootPath)) {
        $rootPath = Join-Path $env:HOME '.local/share'
    }
    $basePath = Join-Path $rootPath 'openedge-cli'
    if (-not (Test-Path $basePath)) {
        [void](New-Item -ItemType Directory -Path $basePath -Force)
    }
    return $basePath
}

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function EnsureProp {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [ValidateSet('Get', 'Set', 'Remove')]
        [string]$Operation,
        [Parameter(Mandatory = $true)]
        [string]$Key,
        [string]$Value = ''
    )

    if ([string]::IsNullOrWhiteSpace($Key) -or [System.IO.Path]::IsPathRooted($Key)) {
        throw 'Property key must be a non-empty relative path.'
    }

    $segments = @($Key -split '[\\/]')
    if (@($segments | Where-Object { [string]::IsNullOrWhiteSpace($_) -or ($_ -eq '.') -or ($_ -eq '..') }).Count -gt 0) {
        throw 'Property key contains an invalid path segment.'
    }

    $basePath = [System.IO.Path]::GetFullPath((EnsureProjectPath))
    $propertyPath = [System.IO.Path]::GetFullPath((Join-Path $basePath ($segments -join [System.IO.Path]::DirectorySeparatorChar)))
    $basePrefix = $basePath.TrimEnd([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar) + [System.IO.Path]::DirectorySeparatorChar
    if (-not $propertyPath.StartsWith($basePrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw 'Property path must remain within the installer state directory.'
    }

    switch ($Operation) {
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
        }
    }
}

Set-StrictMode -Version 2.0

function EnsureRamSize {
    param(
        [double]$MinimumGigabytes = 1
    )

    $computerSystem = Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction Stop
    $totalGigabytes = [math]::Round(($computerSystem.TotalPhysicalMemory / 1GB), 2)
    if ($totalGigabytes -lt $MinimumGigabytes) {
        throw ('Insufficient RAM. Need {0} GB, found {1} GB.' -f $MinimumGigabytes, $totalGigabytes)
    }

    return $totalGigabytes
}

Set-StrictMode -Version 2.0

function EnsureSudoInvokeLocked {
    param(
        [scriptblock]$Action
    )

    $mutexName = 'Local\OpenEdgeCliSudo-{0}' -f $PID
    $mutex = New-Object System.Threading.Mutex($false, $mutexName)
    $lockTaken = $false
    try {
        $lockTaken = $mutex.WaitOne()
        if (-not $lockTaken) {
            throw 'Failed to acquire the EnsureSudo session lock.'
        }

        function EnsureSudoTestSessionDirectory {
            param(
                [string]$SessionDirectory
            )

            if ([string]::IsNullOrEmpty($SessionDirectory)) {
                return $false
            }

            $resolvedSessionDirectory = [System.IO.Path]::GetFullPath($SessionDirectory)
            $resolvedTempPath = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath())
            $leafName = Split-Path -Leaf $resolvedSessionDirectory
            if (-not $leafName.StartsWith('openedge-cli-elevated-', [System.StringComparison]::OrdinalIgnoreCase)) {
                return $false
            }
            return EnsureSudoTestPathWithinDirectory -BasePath $resolvedTempPath -CandidatePath $resolvedSessionDirectory
        }
        return (& $Action)
    }
    finally {
        if ($lockTaken) {
            [void]$mutex.ReleaseMutex()
        }
        $mutex.Dispose()
    }
}

function EnsureSudoGetLaunchSpec {
    param(
        [string]$Edition,
        [string]$EncodedCommand
    )

    if ([string]::IsNullOrEmpty($Edition)) {
        $Edition = $PSVersionTable.PSEdition
    }

    $hostExecutable = 'powershell.exe'
    $argumentList = @('-NoProfile')
    if ($Edition -eq 'Core') {
        $hostExecutable = Join-Path $PSHOME 'pwsh'
        if (-not (Test-Path $hostExecutable)) {
            $hostExecutable = 'pwsh.exe'
        }
    }
    else {
        $argumentList += @('-ExecutionPolicy', 'Bypass')
    }

    if (-not [string]::IsNullOrEmpty($EncodedCommand)) {
        $argumentList += @('-EncodedCommand', $EncodedCommand)
    }

    return [pscustomobject]@{
        FilePath = $hostExecutable
        ArgumentList = $argumentList
    }
}

function EnsureSudoGetRelayEncodedCommand {
    param(
        [string]$RelayLogPath,
        [string]$ReadyMarkerPath,
        [string]$StopMarkerPath,
        [string]$RequestDirectory,
        [string]$ReadyToken
    )

    $relayPathLiteral = $RelayLogPath.Replace("'", "''")
    $readyMarkerLiteral = $ReadyMarkerPath.Replace("'", "''")
    $stopMarkerLiteral = $StopMarkerPath.Replace("'", "''")
    $requestDirectoryLiteral = $RequestDirectory.Replace("'", "''")
    $readyTokenLiteral = $ReadyToken.Replace("'", "''")
    $commandTemplate = @'
Set-StrictMode -Version 2.0
[Environment]::SetEnvironmentVariable('OPENEDGE_CLI_RELAY_LOG', '__RELAY__', 'Process')
$relayStream = New-Object System.IO.FileStream('__RELAY__', [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite)
$relayWriter = New-Object System.IO.StreamWriter($relayStream)
$relayWriter.AutoFlush = $true
try {
    $relayWriter.WriteLine('@@HIGHLIGHT Elevated wrapper started')
    [System.IO.File]::WriteAllText('__READY__', '__READYTOKEN__')
    while ((Test-Path '__REQUESTDIR__') -and (-not (Test-Path '__STOP__'))) {
        $requestFiles = @(Get-ChildItem -LiteralPath '__REQUESTDIR__' -Filter 'request-*.json' -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -notlike '*.response.json' } | Sort-Object Name)
        if ($requestFiles.Count -eq 0) {
            Start-Sleep -Milliseconds 200
            continue
        }

        foreach ($requestFile in $requestFiles) {
            $exitCode = 0
            $commandSucceeded = $true
            $responsePath = ''
            try {
                $request = Get-Content -LiteralPath $requestFile.FullName -Raw | ConvertFrom-Json
                $targetFilePath = [string]$request.FilePath
                $responsePath = [string]$request.ResponsePath
                $responseToken = [string]$request.ResponseToken
                $requestWorkingDirectory = [string]$request.WorkingDirectory
                $resolvedRequestDirectory = [System.IO.Path]::GetFullPath('__REQUESTDIR__')
                $resolvedResponsePath = [System.IO.Path]::GetFullPath($responsePath)
                $resolvedResponseDirectory = [System.IO.Path]::GetDirectoryName($resolvedResponsePath)
                $expectedResponsePath = [System.IO.Path]::GetFullPath(($requestFile.FullName -replace '\.json$', '.response.json'))
                if ([string]::IsNullOrEmpty($resolvedResponseDirectory) -or ($resolvedResponseDirectory -ne $resolvedRequestDirectory)) {
                    throw 'Refusing to write elevated response outside the session request directory.'
                }
                if ($resolvedResponsePath -ne $expectedResponsePath) {
                    throw 'Refusing to write elevated response to an unexpected response file path.'
                }
                $requestDirectoryItem = Get-Item -LiteralPath $resolvedRequestDirectory -ErrorAction Stop
                if (($requestDirectoryItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                    throw 'Refusing to write elevated response through a reparse-point request directory.'
                }
                $isNative = $false
                if ($null -ne $request.PSObject.Properties['IsNative']) {
                    $isNative = [bool]$request.IsNative
                }
                $argumentList = @()
                if ($request.ArgumentList -is [System.Array]) {
                    $argumentList = @($request.ArgumentList)
                }
                elseif ($null -ne $request.ArgumentList) {
                    $argumentList = @([string]$request.ArgumentList)
                }
                $relayWriter.WriteLine(('@@HIGHLIGHT Launching {0}' -f $targetFilePath))
                $LASTEXITCODE = 0
                if (-not [string]::IsNullOrEmpty($requestWorkingDirectory)) {
                    Push-Location -LiteralPath $requestWorkingDirectory
                }
                try {
                    & $targetFilePath @argumentList 2>&1 | ForEach-Object {
                        $relayWriter.WriteLine([string]$_)
                    }
                    $commandSucceeded = $?
                }
                finally {
                    if (-not [string]::IsNullOrEmpty($requestWorkingDirectory)) {
                        Pop-Location
                    }
                }
                if ($isNative -and (($LASTEXITCODE -is [int]) -or ($LASTEXITCODE -is [long]))) {
                    $exitCode = [int]$LASTEXITCODE
                }
                elseif (-not $commandSucceeded) {
                    $exitCode = 1
                }
            }
            catch {
                if ($_.Exception -and $_.Exception.Message) {
                    [Console]::Error.WriteLine($_.Exception.Message)
                    $relayWriter.WriteLine($_.Exception.Message)
                }
                $exitCode = 1
            }
            finally {
                if (-not [string]::IsNullOrEmpty($responsePath)) {
                    [System.IO.File]::WriteAllText($responsePath, (@{ ExitCode = $exitCode; ResponseToken = $responseToken } | ConvertTo-Json -Compress))
                }
                Remove-Item -LiteralPath $requestFile.FullName -Force -ErrorAction SilentlyContinue
            }
        }
    }
}
finally {
    $relayWriter.Dispose()
    $relayStream.Dispose()
}
'@
    $commandText = $commandTemplate.Replace('__RELAY__', $relayPathLiteral).Replace('__READY__', $readyMarkerLiteral).Replace('__STOP__', $stopMarkerLiteral).Replace('__REQUESTDIR__', $requestDirectoryLiteral).Replace('__READYTOKEN__', $readyTokenLiteral)
    return [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($commandText))
}

function EnsureSudoReceiveRelayLines {
    param(
        [string]$RelayPath,
        [long]$Offset,
        [scriptblock]$EmitLine
    )

    if ([string]::IsNullOrEmpty($RelayPath) -or (-not (Test-Path $RelayPath))) {
        return [pscustomobject]@{
            Offset = $Offset
        }
    }

    $fileStream = $null
    $reader = $null
    try {
        $fileStream = New-Object System.IO.FileStream($RelayPath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
        if ($Offset -gt $fileStream.Length) {
            $Offset = $fileStream.Length
        }
        [void]$fileStream.Seek($Offset, [System.IO.SeekOrigin]::Begin)
        $reader = New-Object System.IO.StreamReader($fileStream)
        while (-not $reader.EndOfStream) {
            & $EmitLine $reader.ReadLine()
        }
        return [pscustomobject]@{
            Offset = $fileStream.Position
        }
    }
    finally {
        if ($null -ne $reader) {
            $reader.Dispose()
        }
        if ($null -ne $fileStream) {
            $fileStream.Dispose()
        }
    }
}

function EnsureSudoResolveCommandPath {
    param(
        [string]$FilePath
    )

    if ([string]::IsNullOrEmpty($FilePath)) {
        return [pscustomobject]@{
            Path = ''
            IsNative = $false
        }
    }

    $command = Get-Command -Name $FilePath -ErrorAction SilentlyContinue
    if ($null -ne $command) {
        if (($command.CommandType -in @('Application', 'ExternalScript')) -and (-not [string]::IsNullOrEmpty($command.Path))) {
            return [pscustomobject]@{
                Path = $command.Path
                IsNative = $true
            }
        }
        return [pscustomobject]@{
            Path = $FilePath
            IsNative = $false
        }
    }

    return [pscustomobject]@{
        Path = $FilePath
        IsNative = $false
    }
}

function EnsureSudoTestPathWithinDirectory {
    param(
        [string]$BasePath,
        [string]$CandidatePath
    )

    if ([string]::IsNullOrEmpty($BasePath) -or [string]::IsNullOrEmpty($CandidatePath)) {
        return $false
    }

    $resolvedBasePath = [System.IO.Path]::GetFullPath($BasePath).TrimEnd([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar)
    $resolvedCandidatePath = [System.IO.Path]::GetFullPath($CandidatePath).TrimEnd([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar)
    if ($resolvedCandidatePath -eq $resolvedBasePath) {
        return $true
    }
    return $resolvedCandidatePath.StartsWith($resolvedBasePath + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)
}

function EnsureSudoGetSessionInfo {
    $sessionDirectory = [Environment]::GetEnvironmentVariable('OPENEDGE_CLI_SUDO_DIR')
    $relayPath = [Environment]::GetEnvironmentVariable('OPENEDGE_CLI_SUDO_RELAY')
    $readyMarkerPath = [Environment]::GetEnvironmentVariable('OPENEDGE_CLI_SUDO_READY')
    $stopMarkerPath = [Environment]::GetEnvironmentVariable('OPENEDGE_CLI_SUDO_STOP')
    $requestDirectory = [Environment]::GetEnvironmentVariable('OPENEDGE_CLI_SUDO_REQUESTS')
    $processIdText = [Environment]::GetEnvironmentVariable('OPENEDGE_CLI_SUDO_PID')
    $processStartTimeText = [Environment]::GetEnvironmentVariable('OPENEDGE_CLI_SUDO_PROCESS_START')
    $readyToken = [Environment]::GetEnvironmentVariable('OPENEDGE_CLI_SUDO_READY_TOKEN')
    if ([string]::IsNullOrEmpty($sessionDirectory) -or [string]::IsNullOrEmpty($relayPath) -or [string]::IsNullOrEmpty($readyMarkerPath) -or [string]::IsNullOrEmpty($stopMarkerPath) -or [string]::IsNullOrEmpty($requestDirectory) -or [string]::IsNullOrEmpty($processIdText) -or [string]::IsNullOrEmpty($processStartTimeText) -or [string]::IsNullOrEmpty($readyToken)) {
        return $null
    }
    if (-not (Test-Path $sessionDirectory)) {
        return $null
    }
    if ((-not (EnsureSudoTestPathWithinDirectory -BasePath $sessionDirectory -CandidatePath $relayPath)) -or
        (-not (EnsureSudoTestPathWithinDirectory -BasePath $sessionDirectory -CandidatePath $readyMarkerPath)) -or
        (-not (EnsureSudoTestPathWithinDirectory -BasePath $sessionDirectory -CandidatePath $stopMarkerPath)) -or
        (-not (EnsureSudoTestPathWithinDirectory -BasePath $sessionDirectory -CandidatePath $requestDirectory))) {
        return $null
    }
    $processId = 0
    try {
        $processId = [int]$processIdText
    }
    catch {
        return $null
    }
    return [pscustomobject]@{
        SessionDirectory = $sessionDirectory
        RelayPath = $relayPath
        ReadyMarkerPath = $readyMarkerPath
        StopMarkerPath = $stopMarkerPath
        RequestDirectory = $requestDirectory
        ProcessId = $processId
        ProcessStartTime = $processStartTimeText
        ReadyToken = $readyToken
    }
}

function EnsureSudoSetSessionInfo {
    param(
        $Session,
        [long]$Offset
    )

    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_SUDO_DIR', $Session.SessionDirectory, 'Process')
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_SUDO_RELAY', $Session.RelayPath, 'Process')
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_SUDO_READY', $Session.ReadyMarkerPath, 'Process')
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_SUDO_STOP', $Session.StopMarkerPath, 'Process')
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_SUDO_REQUESTS', $Session.RequestDirectory, 'Process')
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_SUDO_PID', [string]$Session.ProcessId, 'Process')
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_SUDO_PROCESS_START', [string]$Session.ProcessStartTime, 'Process')
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_SUDO_READY_TOKEN', [string]$Session.ReadyToken, 'Process')
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_SUDO_OFFSET', [string]$Offset, 'Process')
}

function EnsureSudoClearSessionInfo {
    foreach ($name in @('OPENEDGE_CLI_SUDO_DIR', 'OPENEDGE_CLI_SUDO_RELAY', 'OPENEDGE_CLI_SUDO_READY', 'OPENEDGE_CLI_SUDO_STOP', 'OPENEDGE_CLI_SUDO_REQUESTS', 'OPENEDGE_CLI_SUDO_PID', 'OPENEDGE_CLI_SUDO_PROCESS_START', 'OPENEDGE_CLI_SUDO_READY_TOKEN', 'OPENEDGE_CLI_SUDO_OFFSET')) {
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
}

function EnsureSudoTestSessionAlive {
    param(
        $Session
    )

    if ($null -eq $Session) {
        return $false
    }

    try {
        $process = Get-Process -Id ([int]$Session.ProcessId) -ErrorAction Stop
        if (($null -eq $process) -or $process.HasExited) {
            return $false
        }
        $actualStartTime = $process.StartTime.ToUniversalTime().ToString('o')
        if ($actualStartTime -ne [string]$Session.ProcessStartTime) {
            return $false
        }
        if (-not (Test-Path $Session.ReadyMarkerPath)) {
            return $false
        }
        $readyContent = Get-Content -LiteralPath $Session.ReadyMarkerPath -Raw -ErrorAction SilentlyContinue
        return ($readyContent -eq [string]$Session.ReadyToken)
    }
    catch {
        return $false
    }
}

function EnsureSudoStopSession {
    param(
        [int]$TimeoutSeconds = 5
    )

    try {
        $session = EnsureSudoGetSessionInfo
        if ($null -eq $session) {
            EnsureSudoClearSessionInfo
            return
        }

        $isAlive = EnsureSudoTestSessionAlive -Session $session

        if ($isAlive) {
            try {
                [System.IO.File]::WriteAllText($session.StopMarkerPath, 'stop')
            }
            catch {
            }

            $deadline = (Get-Date).AddSeconds([Math]::Max(1, $TimeoutSeconds))
            while ((Get-Date) -lt $deadline) {
                if (-not (EnsureSudoTestSessionAlive -Session $session)) {
                    $isAlive = $false
                    break
                }
                Start-Sleep -Milliseconds 200
            }
        }

        if ($isAlive -and (EnsureSudoTestSessionAlive -Session $session)) {
            try {
                Stop-Process -Id ([int]$session.ProcessId) -Force -ErrorAction SilentlyContinue
            }
            catch {
            }
            try {
                Wait-Process -Id ([int]$session.ProcessId) -Timeout ([Math]::Max(1, $TimeoutSeconds)) -ErrorAction SilentlyContinue
            }
            catch {
            }
        }

        try {
            if ((Test-Path $session.SessionDirectory) -and
                (Get-Command -Name 'EnsureSudoTestSessionDirectory' -ErrorAction SilentlyContinue) -and
                (EnsureSudoTestSessionDirectory -SessionDirectory $session.SessionDirectory)) {
                EnsureTmpdir -Operation Destroy -Path $session.SessionDirectory | Out-Null
            }
        }
        catch {
        }
    }
    catch {
    }
    finally {
        EnsureSudoClearSessionInfo
    }
}

function EnsureSudoStartSession {
    param(
        [scriptblock]$EmitLine
    )

    $session = EnsureSudoGetSessionInfo
    if (($null -ne $session) -and (Test-Path $session.ReadyMarkerPath) -and (Test-Path $session.RequestDirectory) -and (EnsureSudoTestSessionAlive -Session $session)) {
        return $session
    }
    if (($null -ne $session) -and (Test-Path $session.SessionDirectory) -and (EnsureSudoTestSessionDirectory -SessionDirectory $session.SessionDirectory)) {
        EnsureTmpdir -Operation Destroy -Path $session.SessionDirectory | Out-Null
    }
    EnsureSudoClearSessionInfo

    $sessionDirectory = EnsureTmpdir -Operation Create -Prefix 'elevated' -AllowAdministrators
    $relayPath = Join-Path $sessionDirectory 'relay.log'
    $readyMarkerPath = Join-Path $sessionDirectory 'ready.marker'
    $stopMarkerPath = Join-Path $sessionDirectory 'stop.marker'
    $requestDirectory = Join-Path $sessionDirectory 'requests'
    $readyToken = [guid]::NewGuid().ToString('N')
    $workingDirectory = (Get-Location).Path
    [void](New-Item -ItemType Directory -Path $requestDirectory -Force)
    [System.IO.File]::WriteAllText($relayPath, '')
    EnsureTrap -CleanupPath $sessionDirectory | Out-Null

    $encodedCommand = EnsureSudoGetRelayEncodedCommand -RelayLogPath $relayPath -ReadyMarkerPath $readyMarkerPath -StopMarkerPath $stopMarkerPath -RequestDirectory $requestDirectory -ReadyToken $readyToken
    $launchSpec = EnsureSudoGetLaunchSpec -EncodedCommand $encodedCommand
    $elevatedProcess = Start-Process -FilePath $launchSpec.FilePath -Verb RunAs -WindowStyle Minimized -WorkingDirectory $workingDirectory -ArgumentList $launchSpec.ArgumentList -PassThru
    [Console]::Out.WriteLine('Waiting for elevation approval and installer output...')

    $offset = 0L
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline) {
        $state = EnsureSudoReceiveRelayLines -RelayPath $relayPath -Offset $offset -EmitLine $EmitLine
        $offset = [long]$state.Offset
        if ($elevatedProcess.HasExited) {
            EnsureSudoClearSessionInfo
            if (Test-Path $sessionDirectory) {
                EnsureTmpdir -Operation Destroy -Path $sessionDirectory | Out-Null
            }
            throw 'Elevated session startup was cancelled or exited before becoming ready.'
        }
        if (Test-Path $readyMarkerPath) {
            $readyMarkerContent = Get-Content -LiteralPath $readyMarkerPath -Raw -ErrorAction SilentlyContinue
            if ($readyMarkerContent -ne $readyToken) {
                Start-Sleep -Milliseconds 200
                continue
            }
            $processStartTime = ''
            try {
                $elevatedProcess.Refresh()
                if ($elevatedProcess.HasExited) {
                    throw 'Elevated session startup was cancelled or exited before becoming ready.'
                }
                $processStartTime = $elevatedProcess.StartTime.ToUniversalTime().ToString('o')
            }
            catch {
                try {
                    $elevatedProcessState = Get-Process -Id $elevatedProcess.Id -ErrorAction Stop
                    $processStartTime = $elevatedProcessState.StartTime.ToUniversalTime().ToString('o')
                }
                catch {
                    throw 'Elevated session startup was cancelled or exited before becoming ready.'
                }
            }
            $session = [pscustomobject]@{
                SessionDirectory = $sessionDirectory
                RelayPath = $relayPath
                ReadyMarkerPath = $readyMarkerPath
                StopMarkerPath = $stopMarkerPath
                RequestDirectory = $requestDirectory
                ProcessId = $elevatedProcess.Id
                ProcessStartTime = $processStartTime
                ReadyToken = $readyToken
            }
            EnsureSudoSetSessionInfo -Session $session -Offset $offset
            return $session
        }
        Start-Sleep -Milliseconds 200
    }

    EnsureSudoClearSessionInfo
    if (Test-Path $sessionDirectory) {
        EnsureTmpdir -Operation Destroy -Path $sessionDirectory | Out-Null
    }
    throw 'Timed out waiting for elevated session startup.'
}

function EnsureSudoWaitResponse {
    param(
        $Session,
        [string]$ResponsePath,
        [string]$ResponseToken,
        [scriptblock]$EmitLine,
        [int]$TimeoutSeconds
    )

    if ($TimeoutSeconds -le 0) {
        $TimeoutSeconds = 900
    }

    $offsetText = [Environment]::GetEnvironmentVariable('OPENEDGE_CLI_SUDO_OFFSET', 'Process')
    $offset = 0L
    if (-not [string]::IsNullOrEmpty($offsetText)) {
        try {
            $offset = [long]$offsetText
        }
        catch {
            $offset = 0L
        }
    }

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $state = EnsureSudoReceiveRelayLines -RelayPath $Session.RelayPath -Offset $offset -EmitLine $EmitLine
        $offset = [long]$state.Offset
        [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_SUDO_OFFSET', [string]$offset, 'Process')
        if (Test-Path $ResponsePath) {
            $response = Get-Content -LiteralPath $ResponsePath -Raw | ConvertFrom-Json
            Remove-Item -LiteralPath $ResponsePath -Force -ErrorAction SilentlyContinue
            if ([string]$response.ResponseToken -ne [string]$ResponseToken) {
                throw 'Received mismatched response token from elevated session.'
            }
            return [int]$response.ExitCode
        }
        if ((-not (Test-Path $Session.SessionDirectory)) -or (-not (EnsureSudoTestSessionAlive -Session $Session))) {
            [Console]::Error.WriteLine('Elevated session exited before returning a response.')
            break
        }
        Start-Sleep -Milliseconds 200
    }

    $state = EnsureSudoReceiveRelayLines -RelayPath $Session.RelayPath -Offset $offset -EmitLine $EmitLine
    $offset = [long]$state.Offset
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_SUDO_OFFSET', [string]$offset, 'Process')
    if ((Get-Date) -ge $deadline) {
        [Console]::Error.WriteLine('Timed out waiting for elevated command completion.')
    }
    return 1
}

function EnsureSudo {
    param(
        [string]$FilePath,
        [string[]]$ArgumentList,
        [switch]$CheckOnly
    )

    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    $isAdministrator = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

    if ($CheckOnly) {
        return $isAdministrator
    }

    if ([string]::IsNullOrEmpty($FilePath)) {
        throw 'Administrator elevation requires a file path.'
    }

    $resolvedCommand = EnsureSudoResolveCommandPath -FilePath $FilePath
    $resolvedFilePath = [string]$resolvedCommand.Path
    $commandDescription = $resolvedFilePath
    if ($ArgumentList.Count -gt 0) {
        $commandDescription = '{0} {1}' -f $resolvedFilePath, ($ArgumentList -join ' ')
    }

    if ($isAdministrator) {
        try {
            $LASTEXITCODE = 0
            & $resolvedFilePath @ArgumentList
            if ($resolvedCommand.IsNative -and (($LASTEXITCODE -is [int]) -or ($LASTEXITCODE -is [long]))) {
                return [int]$LASTEXITCODE
            }
            if (-not $?) {
                return 1
            }
            return 0
        }
        catch {
            if ($_.Exception -and $_.Exception.Message) {
                [Console]::Error.WriteLine($_.Exception.Message)
            }
            return 1
        }
    }

    try {
        return (EnsureSudoInvokeLocked -Action {
            $session = EnsureSudoStartSession -EmitLine {
                param($Line)
                [Console]::Out.WriteLine([string]$Line)
            }
            $requestId = [guid]::NewGuid().ToString('N')
            $responseToken = [guid]::NewGuid().ToString('N')
            $requestPath = Join-Path $session.RequestDirectory ('request-{0}.json' -f $requestId)
            $responsePath = Join-Path $session.RequestDirectory ('request-{0}.response.json' -f $requestId)
            if (Test-Path $responsePath) {
                Remove-Item -LiteralPath $responsePath -Force -ErrorAction SilentlyContinue
            }
            $requestPayload = @{
                FilePath = $resolvedFilePath
                ArgumentList = @($ArgumentList)
                ResponsePath = $responsePath
                ResponseToken = $responseToken
                WorkingDirectory = (Get-Location).Path
                IsNative = [bool]$resolvedCommand.IsNative
            } | ConvertTo-Json -Compress
            $requestTempPath = '{0}.tmp' -f $requestPath
            [System.IO.File]::WriteAllText($requestTempPath, $requestPayload)
            if (Test-Path $requestPath) {
                [System.IO.File]::Replace($requestTempPath, $requestPath, $null, $false)
            }
            else {
                [System.IO.File]::Move($requestTempPath, $requestPath)
            }
            return (EnsureSudoWaitResponse -Session $session -ResponsePath $responsePath -ResponseToken $responseToken -EmitLine {
                param($Line)
                [Console]::Out.WriteLine([string]$Line)
            } -TimeoutSeconds 900)
        })
    }
    catch {
        $message = 'Elevation failed for: {0}' -f $commandDescription
        if ($_.Exception -and $_.Exception.Message) {
            if ($_.Exception.Message -match 'canceled by the user|cancelled by the user') {
                $message = 'Elevation was cancelled for: {0}' -f $commandDescription
            }
            $message = '{0} ({1})' -f $message, $_.Exception.Message
        }
        [Console]::Error.WriteLine($message)
        return 1
    }
}

Set-StrictMode -Version 2.0

function EnsureTmpdir {
    param(
        [ValidateSet('Create', 'Destroy')]
        [string]$Operation,
        [string]$Path,
        [string]$Prefix,
        [switch]$AllowAdministrators
    )

    switch ($Operation) {
        'Create' {
            $basePath = [System.IO.Path]::GetTempPath()
            $leafName = 'openedge-cli'
            if (-not [string]::IsNullOrEmpty($Prefix)) {
                $leafName = '{0}-{1}' -f $leafName, $Prefix
            }
            $targetPath = Join-Path $basePath ('{0}-{1}' -f $leafName, [guid]::NewGuid().ToString('N'))
            [void](New-Item -ItemType Directory -Path $targetPath -Force)

            $acl = Get-Acl -Path $targetPath
            $acl.SetAccessRuleProtection($true, $false)
            foreach ($rule in @($acl.Access)) {
                [void]$acl.RemoveAccessRule($rule)
            }
            $currentIdentity = [Security.Principal.WindowsIdentity]::GetCurrent()
            $currentUserSid = $currentIdentity.User
            $acl.SetOwner($currentUserSid)
            $systemSid = New-Object Security.Principal.SecurityIdentifier([Security.Principal.WellKnownSidType]::LocalSystemSid, $null)
            $userRule = New-Object Security.AccessControl.FileSystemAccessRule($currentUserSid, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
            $systemRule = New-Object Security.AccessControl.FileSystemAccessRule($systemSid, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
            $acl.AddAccessRule($userRule)
            $acl.AddAccessRule($systemRule)
            if ($AllowAdministrators) {
                $administratorsSid = New-Object Security.Principal.SecurityIdentifier([Security.Principal.WellKnownSidType]::BuiltinAdministratorsSid, $null)
                $administratorsRule = New-Object Security.AccessControl.FileSystemAccessRule($administratorsSid, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
                $acl.AddAccessRule($administratorsRule)
            }
            Set-Acl -Path $targetPath -AclObject $acl
            return $targetPath
        }
        'Destroy' {
            if ((-not [string]::IsNullOrEmpty($Path)) -and (Test-Path $Path)) {
                Remove-Item -Path $Path -Force -Recurse -ErrorAction SilentlyContinue
            }
        }
    }
}

Set-StrictMode -Version 2.0

function EnsureTrap {
    param(
        [string]$CleanupPath
    )

    if ([string]::IsNullOrEmpty($CleanupPath)) {
        return $null
    }

    foreach ($subscriber in @(Get-EventSubscriber -SourceIdentifier 'PowerShell.Exiting' -ErrorAction SilentlyContinue)) {
        if ($subscriber.Action -and ($subscriber.Action.ToString() -like '*OpenEdgeCliCleanup*')) {
            Unregister-Event -SubscriptionId $subscriber.SubscriptionId -ErrorAction SilentlyContinue
        }
    }

    return (Register-EngineEvent -SourceIdentifier 'PowerShell.Exiting' -Action {
        # OpenEdgeCliCleanup
        if (Test-Path $event.MessageData) {
            Remove-Item -Path $event.MessageData -Force -Recurse -ErrorAction SilentlyContinue
        }
    } -MessageData $CleanupPath)
}

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function ConfigureOpenVino {
    param(
        [string[]]$Arguments
    )

    $version = EnsureParseValueOption -Name 'version' -DefaultValue '2026.3.0' -Arguments $Arguments

    if ($version -notmatch '^\d{4}\.\d+\.\d+$') {
        throw 'OpenVINO version must have the form YYYY.MM.PATCH.'
    }

    return [pscustomobject]@{
        Version = $version
        WingetVersion = '{0}.0' -f $version
        Id = 'Intel.OpenVINOToolkit.{0}' -f $version
        OwnershipKey = 'installed/openvino/{0}/owned' -f $version
    }
}

function VerifyOpenVino {
    param(
        $Package
    )

    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        return $false
    }

    $output = @(& winget.exe list --id $Package.Id --exact --source winget --accept-source-agreements --disable-interactivity 2>&1)
    if ($LASTEXITCODE -ne 0) {
        return $false
    }
    return (($output -join "`n") -match [regex]::Escape($Package.Id))
}

function Windows70InstallOpenvino {
    param(
        [string[]]$Arguments
    )

    $package = ConfigureOpenVino -Arguments $Arguments
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw 'winget is not available; install or update App Installer and retry.'
    }

    Write-Output '@@STEP 5 Checking installed OpenVINO version'
    $wasInstalled = VerifyOpenVino -Package $package
    $reinstall = EnsureParseReinstall -Arguments $Arguments
    if ($wasInstalled -and -not $reinstall) {
        Write-Output ('OpenVINO {0} is already installed. Skipping...' -f $package.Version)
        Write-Output '@@STEP 10 Existing installation found'
    }
    else {
        Write-Output ('@@HIGHLIGHT Installing OpenVINO {0} via Winget' -f $package.Version)
        $wingetArguments = @('install', '--id', $package.Id, '--exact', '--version', $package.WingetVersion, '--source', 'winget', '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
        if ($reinstall) {
            $wingetArguments += '--force'
        }
        Write-Output ('@@STEP 20 Installing OpenVINO {0} with Winget' -f $package.Version)
        & winget.exe @wingetArguments 2>&1 | ForEach-Object {
            if ($null -ne $_) { Write-Output ([string]$_) }
        }
        $installExitCode = $LASTEXITCODE
        if ($installExitCode -ne 0) {
            throw ('Winget failed to install OpenVINO {0}.' -f $package.Version)
        }
        Write-Output '@@STEP 60 Verifying OpenVINO installation'
        if (-not (VerifyOpenVino -Package $package)) {
            throw ('Winget completed but OpenVINO {0} was not detected.' -f $package.Version)
        }
        if (-not $wasInstalled) {
            EnsureProp -Operation Set -Key $package.OwnershipKey -Value $package.Id
        }
        Write-Output ('OpenVINO {0} installed successfully.' -f $package.Version)
    }
    Write-Output '@@STEP 100 Installation complete'
}

function Windows70RemoveOpenvino {
    param(
        [string[]]$Arguments
    )

    $package = ConfigureOpenVino -Arguments $Arguments
    if ((EnsureProp -Operation Get -Key $package.OwnershipKey) -ne $package.Id) {
        Write-Output ('OpenVINO {0} was not installed by the OEP installer. Leaving it unchanged.' -f $package.Version)
        return
    }
    if (-not (VerifyOpenVino -Package $package)) {
        EnsureProp -Operation Remove -Key $package.OwnershipKey
        Write-Output ('OpenVINO {0} is already absent.' -f $package.Version)
        return
    }
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw 'winget is not available; cannot remove OpenVINO installed by the OEP installer.'
    }

    $wingetArguments = @('uninstall', '--id', $package.Id, '--exact', '--source', 'winget', '--accept-source-agreements', '--disable-interactivity')
    $uninstallOutput = @(& winget.exe @wingetArguments 2>&1)
    foreach ($line in $uninstallOutput) {
        if ($null -ne $line) { Write-Output ([string]$line) }
    }
    if ($LASTEXITCODE -ne 0) {
        throw ('Winget failed to remove OpenVINO {0}.' -f $package.Version)
    }
    EnsureProp -Operation Remove -Key $package.OwnershipKey
}

function Windows70SbomOpenvino {
    param(
        [string[]]$Arguments
    )

    $package = ConfigureOpenVino -Arguments $Arguments
    EnsureSbomFormat -Key 'component' -Values @('openvino')
    EnsureSbomFormat -Key 'pkg-list' -Values @($package.Id)
}

Set-StrictMode -Version 2.0

function Windows05InstallGit {
    param(
        [string[]]$Arguments
    )

    $reinstall = EnsureParseReinstall -Arguments $Arguments
    $wasInstalled = [bool](Get-Command git.exe -ErrorAction SilentlyContinue)
    if ($wasInstalled -and -not $reinstall) {
        Write-Output 'Git is already installed. Skipping...'
        return
    }

    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        Write-Output 'winget is not available. Install Git for Windows manually from https://git-scm.com/download/win and rerun the installer.'
        throw 'Git installation failed because winget is unavailable.'
    }

    Write-Output '@@HIGHLIGHT Installing Git for Windows'
    $wingetArguments = @('install', '--id', 'Git.Git', '--exact', '--source', 'winget', '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
    if ($reinstall) {
        $wingetArguments += '--force'
    }
    $wingetExitCode = EnsureSudo -FilePath 'winget.exe' -ArgumentList $wingetArguments
    if ($wingetExitCode -ne 0) {
        throw 'winget failed to install Git.'
    }
    if (-not (Get-Command git.exe -ErrorAction SilentlyContinue)) {
        throw 'Winget completed but Git was not detected.'
    }
    if (-not $wasInstalled) {
        EnsureProp -Operation Set -Key 'installed/git/owned' -Value 'Git.Git'
    }
}

function Windows05RemoveGit {
    param(
        [string[]]$Arguments
    )

    if ((EnsureProp -Operation Get -Key 'installed/git/owned') -ne 'Git.Git') {
        Write-Output 'Git was not installed by the OEP installer. Leaving it unchanged.'
        return
    }

    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw 'winget is not available; cannot remove Git installed by the OEP installer.'
    }

    $wingetExitCode = EnsureSudo -FilePath 'winget.exe' -ArgumentList @('uninstall', '--id', 'Git.Git', '--exact', '--source', 'winget', '--accept-source-agreements', '--disable-interactivity')
    if ($wingetExitCode -ne 0) {
        throw 'winget failed to remove Git.'
    }
    EnsureProp -Operation Remove -Key 'installed/git/owned'
}

function Windows05SbomGit {
    param(
        [string[]]$Arguments
    )

    EnsureSbomFormat -Key 'component' -Values @('git')
    EnsureSbomFormat -Key 'pkg-list' -Values @('Git.Git')
}

$__openEdgeCliInvocationPath = $null
if ($MyInvocation.MyCommand) { $__openEdgeCliInvocationPath = $MyInvocation.MyCommand.Path }
$__openEdgeCliEnableImplicitDefaults = [string]::IsNullOrEmpty($__openEdgeCliInvocationPath)
if ($MyInvocation.InvocationName -eq '.') { $__openEdgeCliEnableImplicitDefaults = $false }
$__openEdgeCliRegisteredExitCleanupEvent = $false
$__openEdgeCliExitCleanupEvent = Get-EventSubscriber -SourceIdentifier PowerShell.Exiting -ErrorAction SilentlyContinue | Where-Object { $_.Action -and $_.Action.ToString().Contains('EnsureSudoStopSession') } | Select-Object -First 1
if ($null -eq $__openEdgeCliExitCleanupEvent) {
    $__openEdgeCliExitCleanupEvent = Register-EngineEvent -SourceIdentifier PowerShell.Exiting -SupportEvent -Action { if (Get-Command -Name 'EnsureSudoStopSession' -ErrorAction SilentlyContinue) { EnsureSudoStopSession } }
    $__openEdgeCliRegisteredExitCleanupEvent = $true
}
$__openEdgeCliEnvArgs = ConvertTo-OpenEdgeArgumentList -Text ([Environment]::GetEnvironmentVariable('OPENEDGE_CLI_ARGS'))
$__openEdgeCliScriptArgs = @($args)
$__openEdgeCliDefaultInstall = @()
$__openEdgeCliDefaultStart = @()
$__openEdgeCliFinalArgs = @(Get-EntryPointArguments -ScriptArgs $__openEdgeCliScriptArgs -EnvArgs $__openEdgeCliEnvArgs -ScriptPath $__openEdgeCliInvocationPath -DefaultInstall $__openEdgeCliDefaultInstall -DefaultStart $__openEdgeCliDefaultStart -EnableImplicitDefaults $__openEdgeCliEnableImplicitDefaults)
$__openEdgeCliExitCode = 1
try {
    $__openEdgeCliExitCode = main -Arguments @($__openEdgeCliFinalArgs) -ScriptPath $__openEdgeCliInvocationPath
}
finally {
    if ($__openEdgeCliRegisteredExitCleanupEvent -and ($null -ne $__openEdgeCliExitCleanupEvent)) {
        Unregister-Event -SubscriptionId $__openEdgeCliExitCleanupEvent.Id -ErrorAction SilentlyContinue
    }
    if (Get-Command -Name 'EnsureSudoStopSession' -ErrorAction SilentlyContinue) {
        EnsureSudoStopSession
    }
}
if (-not [string]::IsNullOrEmpty($__openEdgeCliInvocationPath)) { exit $__openEdgeCliExitCode }
