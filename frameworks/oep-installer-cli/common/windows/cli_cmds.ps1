Set-StrictMode -Version 2.0

function SubcommandInstall {
    param(
        $Context,
        [string[]]$Arguments = @()
    )

    if (($Arguments -contains '--help') -or ($Arguments -notcontains '--reinstall')) {
        return (ActHelper -Context $Context -ActDescriptor 'install,Installation,Installing,Installed' -SortOption '' -Arguments $Arguments)
    }

    $normalizedArguments = New-Object System.Collections.ArrayList
    $reinstallTargets = New-Object System.Collections.ArrayList
    $reinstallProfiles = New-Object System.Collections.ArrayList
    $globalReinstall = $false
    $scoped = $false
    foreach ($argument in @($Arguments)) {
        if ($argument.StartsWith('--') -and ($Context.Names -contains $argument.Substring(2))) {
            $scoped = $true
        }
        elseif (-not $scoped) {
            if ($argument -eq '--reinstall') {
                $globalReinstall = $true
                continue
            }
            if (-not $argument.StartsWith('-') -and $Context.Functions.ContainsKey('install_' + $argument) -and -not $reinstallTargets.Contains($argument)) {
                [void]$reinstallTargets.Add($argument)
            }
            elseif (-not $argument.StartsWith('-') -and ($Context.Names -contains $argument) -and -not $Context.Functions.ContainsKey('install_' + $argument)) {
                [void]$reinstallProfiles.Add($argument)
            }
        }
        [void]$normalizedArguments.Add($argument)
    }
    foreach ($profile in $reinstallProfiles) {
        [Console]::Error.WriteLine("note: --reinstall skipped for profile '{0}'" -f $profile)
    }
    if ($globalReinstall -and ($reinstallTargets.Count -eq 0)) {
        [Console]::Error.WriteLine('--reinstall requires at least one explicitly named component')
        return 3
    }
    if ($globalReinstall) {
        foreach ($target in $reinstallTargets) {
            [void]$normalizedArguments.Add('--' + $target)
            [void]$normalizedArguments.Add('--reinstall')
        }
    }

    return (ActHelper -Context $Context -ActDescriptor 'install,Installation,Installing,Installed' -SortOption '' -Arguments @($normalizedArguments))
}

function RemoveInstallerDirectory {
    [CmdletBinding()]
    param([Parameter(Mandatory = $true)][string]$Path)

    if (-not (Test-Path -LiteralPath $Path)) { return }
    $directory = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    if (-not $directory.PSIsContainer -or ($directory.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
        throw ('Refusing to recursively remove a non-directory or linked path: {0}' -f $Path)
    }
    foreach ($item in Get-ChildItem -LiteralPath $Path -Force -Recurse -ErrorAction Stop) {
        if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            throw ('Refusing to recursively remove a directory containing a linked path: {0}' -f $item.FullName)
        }
    }
    Remove-Item -LiteralPath $Path -Force -Recurse -ErrorAction Stop
}

function SubcommandRemove {
    param(
        $Context,
        [string[]]$Arguments
    )

    if ($Arguments -contains '--help') {
        return (ActHelper -Context $Context -ActDescriptor 'remove,Removal,Removing,Removed' -SortOption '-r' -Arguments $Arguments)
    }
    $removeMe = $Arguments -contains '--remove-me'
    $operationArguments = @($Arguments | Where-Object { $_ -ne '--remove-me' })
    if (-not ($operationArguments -contains '--continue')) {
        $operationArguments += '--continue'
    }
    if (-not $removeMe) {
        return (ActHelper -Context $Context -ActDescriptor 'remove,Removal,Removing,Removed' -SortOption '-r' -Arguments $operationArguments)
    }

    $operationResults = @(ActHelper -Context $Context -ActDescriptor 'remove,Removal,Removing,Removed' -SortOption '-r' -Arguments $operationArguments)
    $result = 0
    $outputCount = $operationResults.Count
    if (($outputCount -gt 0) -and (($operationResults[-1] -is [int]) -or ($operationResults[-1] -is [long]))) {
        $result = [int]$operationResults[-1]
        $outputCount--
    }
    for ($index = 0; $index -lt $outputCount; $index++) {
        if ($null -ne $operationResults[$index]) {
            Write-Output ([string]$operationResults[$index])
        }
    }

    if ($removeMe) {
        $localAppData = $env:LOCALAPPDATA
        if ([string]::IsNullOrEmpty($localAppData)) {
            $localAppData = Join-Path $env:HOME '.local/share'
        }
        $installerDirectory = Join-Path $localAppData 'Programs/openedge-cli'
        $userProfile = $env:USERPROFILE
        if ([string]::IsNullOrEmpty($userProfile)) { $userProfile = $HOME }
        $skillDirectory = Join-Path (Join-Path $userProfile '.agents/skills') 'openedge-cli-windows'
        $cleanupFailed = $false
        foreach ($path in @($installerDirectory, $skillDirectory)) {
            try {
                RemoveInstallerDirectory -Path $path
            }
            catch {
                [Console]::Error.WriteLine('Could not remove {0}: {1}' -f $path, $_.Exception.Message)
                $cleanupFailed = $true
            }
        }

        $normalizedInstallerDirectory = $installerDirectory.TrimEnd([char[]]@('\', '/'))
        foreach ($scope in @('User', 'Process')) {
            $pathValue = [Environment]::GetEnvironmentVariable('PATH', $scope)
            if ([string]::IsNullOrEmpty($pathValue)) { continue }
            $removedPath = $false
            $pathEntries = @($pathValue -split ';' | Where-Object {
                if (-not [string]::IsNullOrWhiteSpace($_) -and [string]::Equals($_.TrimEnd([char[]]@('\', '/')), $normalizedInstallerDirectory, [System.StringComparison]::OrdinalIgnoreCase)) {
                    $removedPath = $true
                    return $false
                }
                return $true
            })
            if ($removedPath) {
                try {
                    [Environment]::SetEnvironmentVariable('PATH', ($pathEntries -join ';'), $scope)
                }
                catch {
                    [Console]::Error.WriteLine('Could not update the {0} PATH: {1}' -f $scope, $_.Exception.Message)
                    $cleanupFailed = $true
                }
            }
        }

        Write-Output 'openedge-cli removed'
        $projectPath = EnsureProjectPath
        if ($Arguments -contains '--remove-all') {
            try {
                RemoveInstallerDirectory -Path $projectPath
            }
            catch {
                [Console]::Error.WriteLine('Could not remove installer state {0}: {1}' -f $projectPath, $_.Exception.Message)
                $cleanupFailed = $true
            }
            Write-Output 'openedge-cli state removed'
        }
        else {
            Write-Output ('openedge-cli state left unchanged at {0}' -f $projectPath)
        }
        if ($cleanupFailed -and ($result -eq 0)) { $result = 1 }
    }

    return $result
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

    $operationArguments = @($Arguments)
    if (-not ($operationArguments -contains '--continue')) {
        $operationArguments += '--continue'
    }
    return (ActHelper -Context $Context -ActDescriptor 'stop,Stop,Stopping,Stopped' -SortOption '-r' -Arguments $operationArguments)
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

    if ($script:__openEdgeCliSourceFunctionNames.Count -gt 0) {
        return @($script:__openEdgeCliSourceFunctionNames)
    }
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

function ConvertToCompletionOptionsLiteral {
    param([hashtable]$Options)

    $entries = foreach ($name in @($Options.Keys | Sort-Object)) {
        $values = @($Options[$name] | ForEach-Object { "'" + ([string]$_).Replace("'", "''") + "'" })
        "'" + $name.Replace("'", "''") + "'=@(" + ($values -join ',') + ')'
    }
    return '@{' + ($entries -join ';') + '}'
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
    $globalArguments = New-Object System.Collections.ArrayList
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
            else {
                [void]$globalArguments.Add($argument)
            }
            continue
        }
        elseif (-not [string]::IsNullOrEmpty($currentComponent)) {
            [void]$componentArguments.Add($argument)
        }
        else {
            ActReportUnknownModule -Context $Context -Name $argument
            return 3
        }
    }

    $componentArgumentArray = [string[]]$componentArguments.ToArray()
    $allNames = @($Context.Names | Sort-Object -Unique)
    if ($null -ne $completionCommand) {
        if ([string]::IsNullOrEmpty($completionCommand)) {
            $completionCommands = @(@(Get-SubcommandSpecs | ForEach-Object { [string]$_.Name }) + '--help' | Sort-Object -Unique)
            Write-Output ('cmds {0}' -f ($completionCommands -join ' '))
            Write-Output ('names {0}' -f ($allNames -join ' '))
            return 0
        }
        if (@(Get-SubcommandSpecs | Where-Object { $_.Name -eq $completionCommand }).Count -eq 0) { return 0 }

        $state = '-'
        switch ($completionCommand) {
            'install' { $flags = '--continue --dry-run --reinstall --validate' }
            'start' { $flags = '--continue --dry-run'; $state = 'installed' }
            'stop' { $flags = '--dry-run --stop-all'; $state = 'started' }
            'remove' { $flags = '--dry-run --remove-all --remove-me'; $state = 'installed' }
            'list' { $flags = '--sbom --test-coverage --cli-version --auto-completion' }
            default { $flags = '--continue --dry-run' }
        }
        Write-Output ('flags {0} {1}' -f $completionCommand, $flags)
        Write-Output ('state {0} {1}' -f $completionCommand, $state)
        if ($state -eq 'installed') {
            Write-Output ('active {0}' -f ((ActGetStateNames -Context $Context -StateName 'installed') -join ' '))
        }
        elseif ($state -eq 'started') {
            Write-Output ('active {0}' -f ((ActGetStateNames -Context $Context -StateName 'started') -join ' '))
        }
        foreach ($name in $allNames) {
            if ($completionCommand -eq 'list') {
                Write-Output ('mod {0} {1}' -f $completionCommand, $name)
                continue
            }
            $expandedNames = @(ActExpandModules -Context $Context -ActName $completionCommand -Modules @($name) -Arguments @())
            $handlers = New-Object System.Collections.ArrayList
            foreach ($expandedName in $expandedNames) {
                if ($Context.Functions.ContainsKey($completionCommand + '_' + $expandedName)) {
                    [void]$handlers.Add([string]$Context.Functions[$completionCommand + '_' + $expandedName])
                }
            }
            if ($handlers.Count -gt 0) {
                $moduleOptions = @()
                foreach ($handler in $handlers) {
                    if ($script:__openEdgeCliCompletionOptions.ContainsKey($handler)) {
                        $moduleOptions += @($script:__openEdgeCliCompletionOptions[$handler])
                    }
                }
                $moduleOptions = @($moduleOptions | Sort-Object -Unique)
                Write-Output (('mod {0} {1} {2}' -f $completionCommand, $name, ($moduleOptions -join ' ')).TrimEnd())
            }
        }
        return 0
    }

    $requestedNames = @($selectedNames)
    if ($requestedNames.Count -eq 0) {
        $requestedNames = $allNames
    }

    if ($sbom) {
        $sbomArguments = @($globalArguments) + @($requestedNames) + $componentArgumentArray
        $openEdgeOptionScope = @{ Arguments = @($sbomArguments); Names = @($Context.Names) }
        $handles = @(ActFindDeps -Context $Context -ActName 'install' -Names $requestedNames -Arguments $sbomArguments)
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
        EnsureSbomFormat -Key 'install-cmdline' -Values (@('openedge-cli', 'install') + $sbomArguments)
        EnsureSbomFormat -Key 'module-list' -Values @($requestedNames)
        Write-Output '---'
        foreach ($handler in @($handles | Sort-Object)) {
            if ([string]$handler -match '^Windows\d+Install(.+)$') {
                $name = ConvertFrom-ActFunctionSuffix -Name $Matches[1]
                $sbomKey = 'sbom_' + $name
                if ($Context.Functions.ContainsKey($sbomKey)) {
                    $parts = ActExtractArgs -Context $Context -ActName 'sbom' -ModuleName $name -ResolvedModules @($installNames) -Arguments $sbomArguments
                    $handlerArguments = @($parts.GlobalArgs) + @($parts.Modules) + @('--') + @($parts.ModuleArgs)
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

function InstallPowerShellCompletionProfile {
    param([string[]]$ProfilePaths)

    $profileSnippet = @'
$openEdgeCompletionRoot = $env:LOCALAPPDATA
if ([string]::IsNullOrEmpty($openEdgeCompletionRoot)) { $openEdgeCompletionRoot = Join-Path $env:HOME '.local/share' }
$openEdgeCompletionPath = Join-Path $openEdgeCompletionRoot 'Programs/openedge-cli/openedge-cli-completion.ps1'
if (Test-Path -LiteralPath $openEdgeCompletionPath -PathType Leaf) { . $openEdgeCompletionPath }
'@
    foreach ($profilePath in @($ProfilePaths | Select-Object -Unique)) {
        try {
            $profileDirectory = Split-Path -Parent $profilePath
            if (-not (Test-Path -LiteralPath $profileDirectory -PathType Container)) {
                [void](New-Item -ItemType Directory -Path $profileDirectory -Force -ErrorAction Stop)
            }
            if (Test-Path -LiteralPath $profilePath -PathType Leaf) {
                $content = [System.IO.File]::ReadAllText($profilePath)
                if ($content.Contains($profileSnippet)) { continue }
            }
            Add-Content -LiteralPath $profilePath -Value ("`r`n" + $profileSnippet) -ErrorAction Stop
            Write-Output ('PowerShell completion enabled in {0}' -f $profilePath)
        }
        catch {
            Write-Warning ('Could not enable completion in {0}: {1}' -f $profilePath, $_.Exception.Message)
        }
    }
}

function SubcommandSetup {
    param(
        $Context,
        [string[]]$Arguments
    )

    if ($Arguments -contains '--help') {
        [Console]::Out.WriteLine('setup options:')
        [Console]::Out.WriteLine('  setup           reconstruct the installer under the user profile.')
        [Console]::Out.WriteLine('  --dry-run       show the setup plan without making changes.')
        [Console]::Out.WriteLine('')
        return 0
    }

    if ($Arguments -contains '--dry-run') {
        Write-Output 'Dry run: setup skipped.'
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
    $functionNamesLiteral = '@(' + (($functionNames | ForEach-Object { "'" + ([string]$_).Replace("'", "''") + "'" }) -join ',') + ')'
    [void]$builder.Add(('$script:__openEdgeCliSourceFunctionNames = {0}' -f $functionNamesLiteral))
    [void]$builder.Add((' $script:__openEdgeCliCompletionOptions = {0}' -f (ConvertToCompletionOptionsLiteral -Options $script:__openEdgeCliCompletionOptions)).TrimStart())
    [void]$builder.Add(('$script:__openEdgeCliWindowsSkillBase64 = ''{0}''' -f $script:__openEdgeCliWindowsSkillBase64))
    [void]$builder.Add('$__openEdgeCliScriptArgs = @($args)')
    [void]$builder.Add('$__openEdgeCliDefaultInstall = @()')
    [void]$builder.Add('$__openEdgeCliDefaultStart = @()')
    [void]$builder.Add('$__openEdgeCliInvocationPath = $null')
    [void]$builder.Add('if ($MyInvocation.MyCommand -and $MyInvocation.MyCommand.PSObject.Properties[''Path'']) { $__openEdgeCliInvocationPath = $MyInvocation.MyCommand.Path }')
    [void]$builder.Add('$__openEdgeCliEnableImplicitDefaults = [string]::IsNullOrEmpty($__openEdgeCliInvocationPath)')
    [void]$builder.Add('if ($MyInvocation.InvocationName -eq ''.'') { $__openEdgeCliEnableImplicitDefaults = $false }')
    [void]$builder.Add('$__openEdgeCliRegisteredExitCleanupEvent = $false')
    [void]$builder.Add('$__openEdgeCliExitCleanupEvent = Get-EventSubscriber -SourceIdentifier PowerShell.Exiting -ErrorAction SilentlyContinue | Where-Object { $_.Action -and $_.Action.ToString().Contains(''EnsureSudoStopSession'') } | Select-Object -First 1')
    [void]$builder.Add('if ($null -eq $__openEdgeCliExitCleanupEvent) {')
    [void]$builder.Add('    $__openEdgeCliExitCleanupEvent = Register-EngineEvent -SourceIdentifier PowerShell.Exiting -SupportEvent -Action { if (Get-Command -Name ''EnsureSudoStopSession'' -ErrorAction SilentlyContinue) { EnsureSudoStopSession } }')
    [void]$builder.Add('    $__openEdgeCliRegisteredExitCleanupEvent = $true')
    [void]$builder.Add('}')
    [void]$builder.Add('$__openEdgeCliFinalArgs = @(Get-EntryPointArguments -ScriptArgs $__openEdgeCliScriptArgs -ScriptPath $__openEdgeCliInvocationPath -DefaultInstall $__openEdgeCliDefaultInstall -DefaultStart $__openEdgeCliDefaultStart -EnableImplicitDefaults $__openEdgeCliEnableImplicitDefaults)')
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
    $completionScript = @'
$installerPath = Join-Path $PSScriptRoot 'openedge-cli.ps1'
$commandShimPath = Join-Path $PSScriptRoot 'openedge-cli.cmd'
$metadataCache = @{}
$prefetch = $null
if (Test-Path -LiteralPath $installerPath -PathType Leaf) {
    $prefetchPipeline = $null
    try {
        $prefetchFile = Get-Item -LiteralPath $installerPath -ErrorAction Stop
        $prefetchPipeline = [PowerShell]::Create()
        [void]$prefetchPipeline.AddCommand('powershell.exe').AddArgument('-NoProfile').AddArgument('-ExecutionPolicy').AddArgument('Bypass').AddArgument('-File').AddArgument($installerPath).AddArgument('list').AddArgument('--auto-completion=install')
        $prefetch = [pscustomobject]@{
            Path = $prefetchFile.FullName
            Modified = $prefetchFile.LastWriteTimeUtc.Ticks
            Length = $prefetchFile.Length
            Pipeline = $prefetchPipeline
            Async = $prefetchPipeline.BeginInvoke()
            Used = $false
        }
    }
    catch {
        if ($null -ne $prefetchPipeline) { $prefetchPipeline.Dispose() }
    }
}
$completeOpenEdge = {
    param([string]$wordToComplete, $commandAst)

    $words = @($commandAst.CommandElements | Select-Object -Skip 1 | ForEach-Object { $_.Extent.Text })
    $resolvedCommand = Get-Command -Name $commandAst.GetCommandName() -CommandType Application,ExternalScript -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $resolvedCommand) { return }
    $cacheable = $resolvedCommand.CommandType -eq 'ExternalScript'
    $sources = @($resolvedCommand.Source)
    if ($resolvedCommand.Source -like '*.cmd') {
        $siblingScript = Join-Path (Split-Path -Parent $resolvedCommand.Source) 'openedge-cli.ps1'
        $shimLines = @(Get-Content -LiteralPath $resolvedCommand.Source -ErrorAction SilentlyContinue | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
        if (($shimLines.Count -eq 2) -and ($shimLines[0].Trim() -ieq '@echo off') -and
            ($shimLines[1].Trim() -ieq 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0openedge-cli.ps1" %*') -and
            (Test-Path -LiteralPath $siblingScript -PathType Leaf)) {
            $cacheable = $true
            $sources += $siblingScript
        }
    }
    $sourceSignature = @($sources | ForEach-Object {
        $file = Get-Item -LiteralPath $_ -ErrorAction SilentlyContinue
        if ($null -ne $file) { '{0}|{1}|{2}' -f $file.FullName, $file.LastWriteTimeUtc.Ticks, $file.Length }
    }) -join '|'
    $stateSignature = foreach ($stateName in @('installed', 'started')) {
        $names = @(EnsureProp -Operation 'Find' -Key ($stateName + '/*') | Sort-Object)
        '{0}={1}' -f $stateName, ($names -join ',')
    }
    $readMetadata = {
        param([string]$option)
        $cacheKey = '{0}|{1}|{2}' -f $sourceSignature, ($stateSignature -join '|'), $option
        if ($cacheable -and $metadataCache.ContainsKey($cacheKey)) { return $metadataCache[$cacheKey] }
        if ($cacheable -and ($option -eq '--auto-completion=install') -and ($null -ne $prefetch) -and (-not $prefetch.Used)) {
            $currentFile = Get-Item -LiteralPath $prefetch.Path -ErrorAction SilentlyContinue
            $usesPrefetchedCli = ($resolvedCommand.Source -ieq $prefetch.Path) -or
                (($resolvedCommand.Source -ieq $commandShimPath) -and ($siblingScript -ieq $prefetch.Path))
            if ($usesPrefetchedCli -and ($null -ne $currentFile) -and
                ($currentFile.LastWriteTimeUtc.Ticks -eq $prefetch.Modified) -and ($currentFile.Length -eq $prefetch.Length)) {
                $prefetch.Used = $true
                try {
                    $result = @($prefetch.Pipeline.EndInvoke($prefetch.Async) | ForEach-Object { [string]$_ })
                    if (-not $prefetch.Pipeline.HadErrors -and @($result | Where-Object { $_ -match '^flags\s+install(?:\s|$)' }).Count -gt 0) {
                        $metadataCache[$cacheKey] = $result
                        return $result
                    }
                }
                catch { }
                finally { $prefetch.Pipeline.Dispose() }
            }
        }
        if ($resolvedCommand.CommandType -eq 'ExternalScript') {
            $result = @(& powershell.exe -NoProfile -File $resolvedCommand.Source list $option 2>$null)
        }
        else {
            $result = @(& $resolvedCommand.Source list $option 2>$null)
        }
        if ($cacheable -and ($LASTEXITCODE -eq 0)) { $metadataCache[$cacheKey] = $result }
        return $result
    }.GetNewClosure()
    if (($words.Count -eq 0) -or (($words.Count -eq 1) -and ($wordToComplete -eq $words[0]))) {
        $metadata = @(& $readMetadata '--auto-completion')
        $candidates = @()
        foreach ($line in $metadata) {
            if ($line -match '^cmds(?:\s+|$)') { $candidates = @($line -split '\s+' | Select-Object -Skip 1) }
        }
    }
    else {
        $command = [string]$words[0]
        if ($command -notmatch '^[A-Za-z0-9_][A-Za-z0-9_-]*$') { return }
        $metadata = @(& $readMetadata ('--auto-completion={0}' -f $command))
        $flags = @(); $state = '-'; $active = @(); $names = @(); $moduleOptions = @{}
        foreach ($line in $metadata) {
            $fields = @($line -split '\s+')
            if ($fields.Count -lt 2) { continue }
            switch ($fields[0]) {
                'flags' { if ($fields[1] -eq $command) { $flags = @($fields | Select-Object -Skip 2) } }
                'state' { if (($fields.Count -ge 3) -and ($fields[1] -eq $command)) { $state = $fields[2] } }
                'active' { $active = @($fields | Select-Object -Skip 1) }
                'mod' {
                    if (($fields.Count -ge 3) -and ($fields[1] -eq $command)) {
                        $names += $fields[2]
                        $moduleOptions[$fields[2]] = @($fields | Select-Object -Skip 3)
                    }
                }
            }
        }
        if (($state -eq 'installed') -or ($state -eq 'started')) {
            $names = @($names | Where-Object { $active -contains $_ })
        }
        $options = @()
        foreach ($word in @($words | Select-Object -Skip 1)) {
            $moduleName = if ($word.StartsWith('--')) { $word.Substring(2) } else { $word }
            if ($moduleOptions.ContainsKey($moduleName)) {
                $options += $moduleOptions[$moduleName]
            }
        }
        $candidates = @($flags + $names + $options | Sort-Object -Unique)
    }

    foreach ($item in $candidates) {
        if (($item -match '^[A-Za-z0-9_:=.,-]+$') -and $item.StartsWith($wordToComplete, [StringComparison]::OrdinalIgnoreCase)) {
            [System.Management.Automation.CompletionResult]::new($item, $item, 'ParameterValue', $item)
        }
    }
}.GetNewClosure()

$nativeCompleter = {
    param($wordToComplete, $commandAst, $cursorPosition)
    & $completeOpenEdge $wordToComplete $commandAst
}.GetNewClosure()
Register-ArgumentCompleter -Native -CommandName @('openedge-cli', 'openedge-cli.cmd', 'openedge-cli.ps1', $commandShimPath, $installerPath) -ScriptBlock $nativeCompleter
'@
    [System.IO.File]::WriteAllText($completionPath, $completionScript)
    Write-Output ('PowerShell completion created at {0}' -f $completionPath)

    $skillDirectory = Join-Path (Join-Path $HOME '.agents/skills') 'openedge-cli-windows'
    if (-not (Test-Path -LiteralPath $skillDirectory -PathType Container)) {
        [void](New-Item -ItemType Directory -Path $skillDirectory -Force -ErrorAction Stop)
    }
    $skillPath = Join-Path $skillDirectory 'SKILL.md'
    [System.IO.File]::WriteAllBytes($skillPath, [Convert]::FromBase64String($script:__openEdgeCliWindowsSkillBase64))
    Write-Output ('Windows agent skill written to {0}' -f $skillPath)

    $profileDirectory = Split-Path -Parent $PROFILE.CurrentUserAllHosts
    $documentsDirectory = Split-Path -Parent $profileDirectory
    $profilePaths = @(
        $PROFILE.CurrentUserAllHosts,
        (Join-Path (Join-Path $documentsDirectory 'WindowsPowerShell') 'profile.ps1'),
        (Join-Path (Join-Path $documentsDirectory 'PowerShell') 'profile.ps1')
    )
    InstallPowerShellCompletionProfile -ProfilePaths $profilePaths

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