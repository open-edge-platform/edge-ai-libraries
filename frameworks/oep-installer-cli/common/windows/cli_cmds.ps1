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
        Write-Output '---'
        foreach ($handler in @($handles | Sort-Object)) {
            if ([string]$handler -match '^Windows\d+Install(.+)$') {
                $name = ConvertFrom-ActFunctionSuffix -Name $Matches[1]
                $sbomKey = 'sbom_' + $name
                if ($Context.Functions.ContainsKey($sbomKey)) {
                    $handlerArguments = @($installNames) + '--' + $componentArgumentArray
                    foreach ($line in @(& ([string]$Context.Functions[$sbomKey]) -Arguments $handlerArguments)) {
                        if ($null -ne $line) { Write-Output ([string]$line) }
                    }
                    Write-Output '---'
                }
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