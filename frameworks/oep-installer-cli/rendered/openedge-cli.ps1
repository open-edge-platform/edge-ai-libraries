Set-StrictMode -Version 2.0
$script:__openEdgeCliSourceFunctionNames = New-Object System.Collections.ArrayList

function Get-EntryPointArguments {
    param(
        [string[]]$ScriptArgs,
        [string]$ScriptPath,
        [string[]]$DefaultInstall,
        [string[]]$DefaultStart,
        [bool]$EnableImplicitDefaults
    )

    $finalArgs = New-Object System.Collections.ArrayList
    if ($EnableImplicitDefaults) {
        $firstCommand = @($ScriptArgs | Where-Object { $_ -notin @('--dry-run', '--continue') } | Select-Object -First 1)
        if (($ScriptArgs -notcontains '--dry-run') -and (($firstCommand.Count -eq 0) -or ($firstCommand[0] -ne 'setup'))) {
            [void]$finalArgs.Add('setup')
        }
        if (($ScriptArgs.Count -eq 0) -and ($DefaultInstall.Count -gt 0)) {
            [void]$finalArgs.Add('install')
            foreach ($item in $DefaultInstall) { [void]$finalArgs.Add($item) }
        }
        if (($ScriptArgs.Count -eq 0) -and ($DefaultStart.Count -gt 0)) {
            [void]$finalArgs.Add('start')
            foreach ($item in $DefaultStart) { [void]$finalArgs.Add($item) }
        }
    }

    foreach ($item in @($ScriptArgs)) { [void]$finalArgs.Add($item) }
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
    $ownsRunLock = $false
    $existingLock = Get-Variable -Name 'OpenEdgeCliRunLock' -Scope Script -ErrorAction SilentlyContinue
    if ((($null -eq $existingLock) -or ($null -eq $existingLock.Value)) -and
        (Get-Command -Name 'EnsureProjectPath' -CommandType Function -ErrorAction SilentlyContinue)) {
        $lockPath = Join-Path (EnsureProjectPath) '.run.lock'
        try {
            $script:OpenEdgeCliRunLock = New-Object System.IO.FileStream($lockPath, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
            $script:OpenEdgeCliCurrentLogInitialized = $false
            $ownsRunLock = $true
        }
        catch [System.IO.IOException] {
            [Console]::Error.WriteLine('Another openedge-cli operation is already running, or its lock cannot be acquired.')
            return 1
        }
    }
    try {
    if ($hasLifecycleInvocation -and (-not ($globalArgs -contains '--dry-run')) -and (Get-Command -Name 'ActSaveResumeCommand' -CommandType Function -ErrorAction SilentlyContinue)) {
        ActSaveResumeCommand -Arguments $effectiveArguments
    }

    $result = 0
    $operationFailed = $false
    for ($index = 0; $index -lt $invocations.Count; $index++) {
        $invocation = $invocations[$index]
        $commandName = [string]$invocation.Command
        $commandArgs = @($globalArgs + $invocation.Args)
        $openEdgeOptionScope = @{ Arguments = @($commandArgs); Names = @() }
        if ($null -ne $context) { $openEdgeOptionScope.Names = @($context.Names) }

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

    if ($hasLifecycleInvocation -and (-not ($globalArgs -contains '--dry-run')) -and (Get-Command -Name 'ActClearResumeCommand' -CommandType Function -ErrorAction SilentlyContinue)) {
        if ($operationFailed) {
            ActSaveResumeCommand -Arguments $effectiveArguments
        }
        else {
            ActClearResumeCommand
        }
    }

    return $result
    }
    finally {
        if ($ownsRunLock) {
            $script:OpenEdgeCliRunLock.Dispose()
            $script:OpenEdgeCliRunLock = $null
            $script:OpenEdgeCliCurrentLogInitialized = $false
        }
    }
}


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

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function InitializeActLoggerState {
    if ($null -eq (Get-Variable -Name ActLoggerConsoleState -Scope Script -ErrorAction SilentlyContinue)) {
        $script:ActLoggerConsoleState = $null
    }
    if ($null -eq (Get-Variable -Name ActLoggerInterrupted -Scope Script -ErrorAction SilentlyContinue)) {
        $script:ActLoggerInterrupted = $false
    }
    if ($null -eq (Get-Variable -Name ActDashboardHeartbeatType -Scope Script -ErrorAction SilentlyContinue)) {
        $script:ActDashboardHeartbeatType = $null
    }
}

function NewActProgressSnapshot {
    param(
        [string[]]$Components = @(),
        [hashtable]$Statuses = @{},
        [string]$CurrentComponent = '',
        [string]$Step = 'Preparing',
        $Percent = $null,
        [string[]]$Highlights = @(),
        [string[]]$Attention = @(),
        [bool[]]$AttentionCentered = @(),
        [long]$AttentionUntil = 0,
        [int]$AttentionCountdown = -1,
        [string]$AttentionFormat = '',
        [datetime]$StartedAt = [datetime]::UtcNow,
        [bool]$Completed = $false
    )

    $rows = @(
        foreach ($component in $Components) {
            $status = if ($Statuses.ContainsKey($component)) { [string]$Statuses[$component] } else { 'pending' }
            [pscustomobject]@{ Name = $component; Status = $status }
        }
    )
    $boundedPercent = if ($null -eq $Percent) { $null } else { [Math]::Max(0, [Math]::Min(100, [int]$Percent)) }
    return [pscustomobject]@{
        Components = $rows
        CurrentComponent = $CurrentComponent
        Step = $Step
        Percent = $boundedPercent
        Highlights = @($Highlights | Select-Object -Last 2)
        Attention = @($Attention)
        AttentionCentered = @($AttentionCentered)
        AttentionUntil = $AttentionUntil
        AttentionCountdown = $AttentionCountdown
        AttentionFormat = $AttentionFormat
        StartedAt = $StartedAt
        Completed = $Completed
        UpdatedAt = [datetime]::UtcNow
    }
}

function InitializeActProgressWindow {
    if ($null -ne (Get-Variable -Name ActProgressWindowType -Scope Script -ErrorAction SilentlyContinue) -and $null -ne $script:ActProgressWindowType) { return }
    Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
    Add-Type -AssemblyName System.Drawing -ErrorAction Stop
    $source = @'
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

public sealed class OepCliProgressWindow
{
    private sealed class ProgressForm : Form
    {
        protected override CreateParams CreateParams
        {
            get {
                CreateParams parameters = base.CreateParams;
                parameters.ClassStyle |= 0x0200;
                return parameters;
            }
        }
    }

    public sealed class Frame
    {
        public string[] Names = new string[0];
        public string[] Statuses = new string[0];
        public string Step = "Preparing";
        public string Component = "";
        public int Percent = -1;
        public string[] Highlights = new string[0];
        public string[] Attention = new string[0];
        public bool[] AttentionCentered = new bool[0];
        public long AttentionUntil;
        public int AttentionCountdown = -1;
        public string AttentionFormat = "";
        public DateTime StartedAt = DateTime.UtcNow;
        public DateTime UpdatedAt = DateTime.UtcNow;
        public bool Completed;
    }

    private sealed class AttentionTextLabel : Label
    {
        private bool[] centeredLines = new bool[0];

        public bool[] CenteredLines
        {
            get { return centeredLines; }
            set { centeredLines = value ?? new bool[0]; Invalidate(); }
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaintBackground(e);
            Rectangle bounds = new Rectangle(
                ClientRectangle.Left + Padding.Left,
                ClientRectangle.Top + Padding.Top,
                ClientRectangle.Width - Padding.Horizontal,
                ClientRectangle.Height - Padding.Vertical);
            if (bounds.Width <= 0 || bounds.Height <= 0) return;

            string[] paragraphs = (Text ?? "").Split(new string[] { Environment.NewLine }, StringSplitOptions.None);
            TextFormatFlags flags = TextFormatFlags.WordBreak | TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix;
            int[] heights = new int[paragraphs.Length];
            int totalHeight = 0;
            for (int i = 0; i < paragraphs.Length; i++)
            {
                heights[i] = paragraphs[i].Length == 0 ? Font.Height :
                    TextRenderer.MeasureText(paragraphs[i], Font, new Size(bounds.Width, 0), flags).Height;
                totalHeight += heights[i];
            }

            int y = bounds.Top + Math.Max(0, (bounds.Height - totalHeight) / 2);
            for (int i = 0; i < paragraphs.Length && y < bounds.Bottom; i++)
            {
                int height = Math.Min(heights[i], bounds.Bottom - y);
                if (paragraphs[i].Length > 0 && height > 0)
                {
                    bool centered = i < centeredLines.Length && centeredLines[i];
                    TextFormatFlags alignment = centered ? TextFormatFlags.HorizontalCenter : TextFormatFlags.Left;
                    TextRenderer.DrawText(e.Graphics, paragraphs[i], Font,
                        new Rectangle(bounds.Left, y, bounds.Width, height), ForeColor, flags | alignment);
                }
                y += heights[i];
            }
        }
    }

    private readonly object gate = new object();
    private readonly Queue<string> lines = new Queue<string>();
    private readonly ManualResetEventSlim ready = new ManualResetEventSlim(false);
    public readonly ManualResetEventSlim Rendered = new ManualResetEventSlim(false);
    public readonly ManualResetEventSlim Exited = new ManualResetEventSlim(false);
    private Frame latest = new Frame();
    private Form form;
    private bool finished;
    private bool closed;
    private bool restoreRequested;
    private uint uiThreadId;
    private IntPtr desktopSwitchHook;
    private WinEventDelegate desktopSwitchCallback;
    private string error = "";
    public string Error { get { lock (gate) { return error; } } }
    public bool Closed { get { lock (gate) { return closed; } } }
    public bool Finished { get { lock (gate) { return finished; } } }

    private delegate void WinEventDelegate(IntPtr hook, uint eventType, IntPtr window, int objectId, int childId, uint eventThread, uint eventTime);
    [DllImport("user32.dll")] private static extern IntPtr SetWinEventHook(uint eventMin, uint eventMax, IntPtr module, WinEventDelegate callback, uint process, uint thread, uint flags);
    [DllImport("user32.dll")] private static extern bool UnhookWinEvent(IntPtr hook);
    [DllImport("user32.dll")] private static extern IntPtr OpenInputDesktop(uint flags, bool inherit, uint access);
    [DllImport("user32.dll")] private static extern bool CloseDesktop(IntPtr desktop);
    [DllImport("user32.dll")] private static extern IntPtr GetThreadDesktop(uint thread);
    [DllImport("kernel32.dll")] private static extern uint GetCurrentThreadId();
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern bool GetUserObjectInformation(IntPtr handle, int index, StringBuilder value, int length, out int needed);

    private static string DesktopName(IntPtr desktop)
    {
        if (desktop == IntPtr.Zero) return "";
        StringBuilder name = new StringBuilder(256);
        int needed;
        return GetUserObjectInformation(desktop, 2, name, name.Capacity * 2, out needed) ? name.ToString() : "";
    }

    private void OnDesktopSwitch(IntPtr hook, uint eventType, IntPtr window, int objectId, int childId, uint eventThread, uint eventTime)
    {
        IntPtr inputDesktop = OpenInputDesktop(0, false, 1);
        if (inputDesktop == IntPtr.Zero) return;
        try {
            string inputName = DesktopName(inputDesktop);
            if (inputName.Length == 0 || !String.Equals(inputName, DesktopName(GetThreadDesktop(uiThreadId)), StringComparison.Ordinal)) return;
            lock (gate) { if (!closed && !finished) restoreRequested = true; }
            Rendered.Reset();
        }
        finally { CloseDesktop(inputDesktop); }
    }

    public bool Start(string command, string logPath)
    {
        Thread thread = new Thread(delegate() {
            try { Show(command, logPath); }
            catch (Exception exception) { lock (gate) { error = exception.Message; } }
            finally { lock (gate) { closed = true; } ready.Set(); Exited.Set(); }
        });
        thread.IsBackground = true;
        thread.SetApartmentState(ApartmentState.STA);
        thread.Start();
        return ready.Wait(5000) && Error.Length == 0 && !Closed;
    }

    public void Update(Frame frame)
    {
        lock (gate) { latest = frame; if (frame.Completed) finished = true; }
        Rendered.Reset();
    }

    public void AppendLog(string line)
    {
        if (line == null) return;
        lock (gate) {
            while (lines.Count >= 1000) lines.Dequeue();
            lines.Enqueue(line.Length > 4096 ? line.Substring(0, 4096) : line);
        }
    }

    public void Finish()
    {
        lock (gate) {
            finished = true;
            if (!latest.Completed) {
                for (int index = 0; index < latest.Statuses.Length; index++)
                    if (latest.Statuses[index] == "running") latest.Statuses[index] = "failed";
                latest.Step = "Interrupted";
                latest.Percent = -1;
                latest.Completed = true;
                latest.UpdatedAt = DateTime.UtcNow;
            }
        }
    }

    public void Close()
    {
        if (!Finished || form == null || form.IsDisposed) return;
        try { form.BeginInvoke((MethodInvoker)delegate { form.Close(); }); }
        catch (InvalidOperationException) { }
    }

    public void Capture(string path)
    {
        if (form == null || form.IsDisposed) throw new InvalidOperationException("Progress window is not open.");
        form.Invoke((MethodInvoker)delegate {
            using (Bitmap image = new Bitmap(form.Width, form.Height)) {
                form.DrawToBitmap(image, new Rectangle(Point.Empty, image.Size));
                image.Save(path, System.Drawing.Imaging.ImageFormat.Png);
            }
        });
    }

    public void InvokeControl(string name)
    {
        if (name != "Theme" && name != "Details") throw new ArgumentException("Unsupported progress control.");
        if (form == null || form.IsDisposed) throw new InvalidOperationException("Progress window is not open.");
        form.Invoke((MethodInvoker)delegate {
            Control[] controls = form.Controls.Find(name, true);
            if (controls.Length != 1) throw new InvalidOperationException("Progress control was not found.");
            ((Button)controls[0]).PerformClick();
        });
    }

    private void Show(string command, string logPath)
    {
        uiThreadId = GetCurrentThreadId();
        form = new ProgressForm();
        form.Text = "Open Edge Platform Installer";
        form.Name = "OepProgressWindow";
        form.Icon = SystemIcons.Application;
        form.StartPosition = FormStartPosition.CenterScreen;
        form.AutoScaleMode = AutoScaleMode.Dpi;
        form.ClientSize = new Size(640, 500);
        form.MinimumSize = new Size(560, 450);
        Font bodyFont = new Font("Segoe UI", 10);
        Font headingFont = new Font("Segoe UI Semibold", 20);
        Font monoFont = new Font("Consolas", 9);
        Font iconFont = new Font("Segoe MDL2 Assets", 12);
        form.Font = bodyFont;
        TableLayoutPanel layout = new TableLayoutPanel();
        layout.Dock = DockStyle.Fill;
        layout.Padding = new Padding(30, 22, 30, 20);
        layout.ColumnCount = 1;
        layout.RowCount = 9;
        float[] heights = { 48, 42, 38, 6, 34, 0, 44, 34, 0 };
        for (int index = 0; index < heights.Length; index++)
            layout.RowStyles.Add(new RowStyle(index == 5 ? SizeType.Percent : SizeType.Absolute, index == 5 ? 100 : heights[index]));
        form.Controls.Add(layout);

        Panel header = new Panel { Dock = DockStyle.Fill };
        Label brand = new Label { Text = "Open Edge Platform", Font = headingFont, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft };
        Button theme = new Button { Name = "Theme", Text = ((char)0xE706).ToString(), Font = iconFont, Dock = DockStyle.Right, Width = 36, FlatStyle = FlatStyle.Flat, AccessibleName = "Switch theme" };
        theme.FlatAppearance.BorderSize = 0;
        header.Controls.Add(brand);
        header.Controls.Add(theme);
        layout.Controls.Add(header, 0, 0);
        string[] commandParts = (command ?? "").Split(new char[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
        string operation = commandParts.Length == 0 ? "Working" : commandParts[0];
        switch (operation) { case "install": operation = "Installing"; break; case "remove": operation = "Removing"; break; case "start": operation = "Starting"; break; case "stop": operation = "Stopping"; break; }
        string activeStatus = operation == "Installing" || operation == "Removing" || operation == "Starting" || operation == "Stopping" ? operation : "Running";
        List<string> targets = new List<string>();
        for (int index = 1; index < commandParts.Length && !commandParts[index].StartsWith("-"); index++) targets.Add(commandParts[index]);
        Label operationLabel = new Label { Text = operation + " " + String.Join(", ", targets.ToArray()), Dock = DockStyle.Fill, TextAlign = ContentAlignment.TopLeft, AutoEllipsis = true };
        layout.Controls.Add(operationLabel, 0, 1);
        Panel stepPanel = new Panel { Dock = DockStyle.Fill };
        Label step = new Label { Name = "CurrentStep", Text = "Preparing", Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft, AutoEllipsis = true };
        Label percent = new Label { Name = "CurrentPercent", Dock = DockStyle.Right, Width = 65, TextAlign = ContentAlignment.MiddleRight };
        stepPanel.Controls.Add(step);
        stepPanel.Controls.Add(percent);
        layout.Controls.Add(stepPanel, 0, 2);
        Panel track = new Panel { Dock = DockStyle.Fill, Margin = Padding.Empty };
        Panel fill = new Panel { Height = 6, Width = 0 };
        track.Controls.Add(fill);
        layout.Controls.Add(track, 0, 3);
        Panel summaryPanel = new Panel { Dock = DockStyle.Fill };
        Label summary = new Label { Name = "Summary", Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft };
        Label elapsed = new Label { Dock = DockStyle.Right, Width = 75, TextAlign = ContentAlignment.MiddleRight };
        summaryPanel.Controls.Add(summary);
        summaryPanel.Controls.Add(elapsed);
        layout.Controls.Add(summaryPanel, 0, 4);
        ListView components = new ListView { Name = "Components", Dock = DockStyle.Fill, View = View.Details, HeaderStyle = ColumnHeaderStyle.None, BorderStyle = BorderStyle.None, FullRowSelect = true, MultiSelect = false, HideSelection = true };
        components.Margin = new Padding(3, 15, 3, 3);
        components.Columns.Add("Component", 400);
        components.Columns.Add("Status", 130, HorizontalAlignment.Right);
        components.Resize += delegate { if (components.ClientSize.Width > 150) components.Columns[0].Width = components.ClientSize.Width - 145; };
        layout.Controls.Add(components, 0, 5);
        AttentionTextLabel attention = new AttentionTextLabel { Name = "Attention", Dock = DockStyle.Fill };
        layout.Controls.Add(attention, 0, 6);
        Panel footer = new Panel { Dock = DockStyle.Fill };
        Button details = new Button { Name = "Details", AccessibleName = "Details", Text = "Details", Dock = DockStyle.Left, Width = 95, FlatStyle = FlatStyle.Flat, TextAlign = ContentAlignment.MiddleLeft, ImageAlign = ContentAlignment.MiddleLeft, TextImageRelation = TextImageRelation.ImageBeforeText };
        details.FlatAppearance.BorderSize = 0;
        Button openLog = new Button { Name = "OpenLog", Text = ((char)0xE8E5).ToString(), Font = iconFont, Dock = DockStyle.Right, Width = 36, FlatStyle = FlatStyle.Flat, AccessibleName = "Open full log" };
        openLog.FlatAppearance.BorderSize = 0;
        footer.Controls.Add(details);
        footer.Controls.Add(openLog);
        layout.Controls.Add(footer, 0, 7);
        TextBox log = new TextBox { Name = "Logs", Dock = DockStyle.Fill, Multiline = true, ReadOnly = true, WordWrap = false, ScrollBars = ScrollBars.Both, BorderStyle = BorderStyle.FixedSingle, Font = monoFont, Visible = false };
        layout.Controls.Add(log, 0, 8);
        ToolTip tips = new ToolTip();
        tips.SetToolTip(theme, "Switch light/dark theme");
        tips.SetToolTip(openLog, "Open full log");
        bool expanded = false;
        bool dark = false;
        Color foreground = Color.Empty, muted = Color.Empty, accent = Color.Empty, success = Color.Empty, failure = Color.Empty;
        Action updateDetailsIcon = delegate {
            Bitmap image = new Bitmap(16, 16);
            using (Graphics graphics = Graphics.FromImage(image)) {
                System.Windows.Forms.VisualStyles.VisualStyleElement glyph = expanded
                    ? System.Windows.Forms.VisualStyles.VisualStyleElement.TreeView.Glyph.Opened
                    : System.Windows.Forms.VisualStyles.VisualStyleElement.TreeView.Glyph.Closed;
                if (System.Windows.Forms.VisualStyles.VisualStyleRenderer.IsSupported && System.Windows.Forms.VisualStyles.VisualStyleRenderer.IsElementDefined(glyph)) {
                    System.Windows.Forms.VisualStyles.VisualStyleRenderer renderer = new System.Windows.Forms.VisualStyles.VisualStyleRenderer(glyph);
                    Size size = renderer.GetPartSize(graphics, System.Windows.Forms.VisualStyles.ThemeSizeType.True);
                    renderer.DrawBackground(graphics, new Rectangle((16 - size.Width) / 2, (16 - size.Height) / 2, size.Width, size.Height));
                }
                else {
                    using (Pen pen = new Pen(muted)) {
                        graphics.DrawRectangle(pen, 3, 3, 9, 9);
                        graphics.DrawLine(pen, 5, 7, 10, 7);
                        if (!expanded) graphics.DrawLine(pen, 7, 5, 7, 10);
                    }
                }
            }
            Image previous = details.Image;
            details.Image = image;
            if (previous != null) previous.Dispose();
        };
        Action applyTheme = delegate {
            Color background = ColorTranslator.FromHtml(dark ? "#242528" : "#FFFFFF");
            foreground = ColorTranslator.FromHtml(dark ? "#FFFFFF" : "#242528");
            muted = ColorTranslator.FromHtml(dark ? "#AEAEAE" : "#6A6D75");
            accent = ColorTranslator.FromHtml(dark ? "#00C7FD" : "#0054AE");
            success = ColorTranslator.FromHtml(dark ? "#9FD541" : "#008A00");
            failure = ColorTranslator.FromHtml("#DA2E56");
            form.BackColor = background;
            form.ForeColor = foreground;
            components.BackColor = background;
            components.ForeColor = foreground;
            log.BackColor = ColorTranslator.FromHtml(dark ? "#3C3E42" : "#F4F5F5");
            log.ForeColor = foreground;
            track.BackColor = ColorTranslator.FromHtml(dark ? "#3C3E42" : "#E9E9E9");
            fill.BackColor = accent;
            operationLabel.ForeColor = muted;
            summary.ForeColor = muted;
            elapsed.ForeColor = muted;
            percent.ForeColor = muted;
            foreach (Button button in new Button[] { theme, details, openLog }) { button.BackColor = background; button.ForeColor = muted; }
            updateDetailsIcon();
        };
        Action<bool> expand = delegate(bool value) {
            if (expanded == value) return;
            expanded = value;
            log.Visible = expanded;
            layout.RowStyles[8].Height = expanded ? 150 : 0;
            form.ClientSize = new Size(form.ClientSize.Width, form.ClientSize.Height + (expanded ? 150 : -150));
            updateDetailsIcon();
        };
        theme.Click += delegate { Rendered.Reset(); dark = !dark; applyTheme(); };
        details.Click += delegate { expand(!expanded); };
        openLog.Click += delegate {
            try {
                System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo("notepad.exe", "\"" + logPath + "\"") { UseShellExecute = false });
            }
            catch (Exception) { attention.Text = "The log could not be opened."; attention.ForeColor = failure; }
        };
        form.FormClosing += delegate(object sender, FormClosingEventArgs arguments) {
            if (!Finished) { arguments.Cancel = true; attention.Text = "Operation still running."; attention.ForeColor = accent; }
        };
        int animation = 0;
        bool showedFailure = false;
        System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer { Interval = 150 };
        timer.Tick += delegate {
            Frame frame;
            bool restore;
            List<string> batch = new List<string>();
            lock (gate) {
                frame = latest;
                restore = restoreRequested;
                restoreRequested = false;
                for (int count = 0; count < 150 && lines.Count > 0; count++) batch.Add(lines.Dequeue());
            }
            if (restore && !Finished) {
                if (!form.Visible) form.Show();
                if (form.WindowState == FormWindowState.Minimized) form.WindowState = FormWindowState.Normal;
                form.BringToFront();
                form.Activate();
                form.Invalidate(true);
            }
            foreach (string line in batch) log.AppendText(line + Environment.NewLine);
            if (log.TextLength > 120000) log.Text = log.Text.Substring(log.TextLength - 80000);
            if (batch.Count > 0) { log.SelectionStart = log.TextLength; log.ScrollToCaret(); }
            int done = 0, failed = 0;
            bool componentsChanged = components.Items.Count != frame.Names.Length;
            for (int index = 0; index < frame.Names.Length; index++) {
                string state = frame.Statuses[index];
                if (state == "ok") done++;
                if (state == "failed") failed++;
                string status = state == "ok" ? "Complete" : state == "failed" ? "Failed" : state == "running" ? activeStatus : "Pending";
                Color color = state == "failed" ? failure : state == "ok" ? success : state == "running" ? accent : muted;
                if (index >= components.Items.Count || components.Items[index].Text != frame.Names[index] ||
                    components.Items[index].SubItems[1].Text != status || components.Items[index].ForeColor != color) componentsChanged = true;
            }
            if (componentsChanged) {
                components.BeginUpdate();
                while (components.Items.Count > frame.Names.Length) components.Items.RemoveAt(components.Items.Count - 1);
                for (int index = 0; index < frame.Names.Length; index++) {
                    string state = frame.Statuses[index];
                    string status = state == "ok" ? "Complete" : state == "failed" ? "Failed" : state == "running" ? activeStatus : "Pending";
                    Color color = state == "failed" ? failure : state == "ok" ? success : state == "running" ? accent : muted;
                    if (components.Items.Count <= index) components.Items.Add(new ListViewItem(new string[] { "", "" }));
                    ListViewItem item = components.Items[index];
                    if (item.Text != frame.Names[index]) item.Text = frame.Names[index];
                    if (item.SubItems[1].Text != status) item.SubItems[1].Text = status;
                    if (item.ForeColor != color) item.ForeColor = color;
                }
                components.EndUpdate();
            }
            step.Text = frame.Completed ? (failed > 0 ? "Completed with errors" : "Complete") : frame.Step;
            step.ForeColor = failed > 0 ? failure : foreground;
            percent.Text = frame.Percent < 0 ? "" : frame.Percent.ToString() + "%";
            if (frame.Percent >= 0) { fill.Left = 0; fill.Width = track.ClientSize.Width * frame.Percent / 100; }
            else if (!frame.Completed) { fill.Width = Math.Min(90, track.ClientSize.Width); animation = (animation + 12) % Math.Max(1, track.ClientSize.Width + fill.Width); fill.Left = animation - fill.Width; }
            else { fill.Left = 0; fill.Width = failed == 0 ? track.ClientSize.Width : 0; }
            summary.Text = done.ToString() + " of " + frame.Names.Length.ToString() + " components complete" + (failed > 0 ? "  |  " + failed.ToString() + " failed" : "");
            TimeSpan duration = (frame.Completed ? frame.UpdatedAt : DateTime.UtcNow) - frame.StartedAt.ToUniversalTime();
            elapsed.Text = duration.TotalHours >= 1 ? duration.ToString(@"hh\:mm\:ss") : duration.ToString(@"mm\:ss");
            string message = String.Join("  ", frame.Highlights);
            bool[] centeredNotices = new bool[0];
            bool attentionActive = frame.Attention.Length > 0 && (frame.AttentionUntil == 0 || DateTimeOffset.UtcNow.ToUnixTimeSeconds() < frame.AttentionUntil);
            if (attentionActive) {
                string[] notices = (string[])frame.Attention.Clone();
                if (frame.AttentionUntil > 0 && frame.AttentionCountdown >= 0 && frame.AttentionCountdown < notices.Length) {
                    long seconds = Math.Max(0, frame.AttentionUntil - DateTimeOffset.UtcNow.ToUnixTimeSeconds());
                    notices[frame.AttentionCountdown] = frame.AttentionFormat.Replace("%s", TimeSpan.FromSeconds(seconds).ToString(@"mm\:ss"));
                }
                List<string> visibleNotices = new List<string>();
                List<bool> visibleCentered = new List<bool>();
                for (int i = 0; i < notices.Length; i++) {
                    if (!String.IsNullOrWhiteSpace(notices[i])) {
                        visibleNotices.Add(notices[i]);
                        visibleCentered.Add(frame.AttentionCentered != null && i < frame.AttentionCentered.Length && frame.AttentionCentered[i]);
                    }
                }
                centeredNotices = visibleCentered.ToArray();
                message = String.Join(Environment.NewLine, visibleNotices.ToArray());
            }
            int attentionHeight = 44;
            if (attentionActive) {
                Size measured = TextRenderer.MeasureText(message, attention.Font, new Size(Math.Max(100, attention.ClientSize.Width - 24), 0), TextFormatFlags.WordBreak);
                attentionHeight = Math.Min(300, Math.Max(96, measured.Height + 24));
            }
            int heightChange = attentionHeight - (int)layout.RowStyles[6].Height;
            if (heightChange != 0) {
                layout.RowStyles[6].Height = attentionHeight;
                form.ClientSize = new Size(form.ClientSize.Width, form.ClientSize.Height + heightChange);
            }
            attention.Padding = attentionActive ? new Padding(12) : Padding.Empty;
            attention.BackColor = attentionActive ? ColorTranslator.FromHtml(dark ? "#3C3E42" : "#FFF8E6") : Color.Transparent;
            attention.CenteredLines = attentionActive ? centeredNotices : new bool[0];
            attention.Text = message;
            attention.ForeColor = failed > 0 ? failure : accent;
            tips.SetToolTip(attention, message);
            tips.SetToolTip(step, frame.Component.Length == 0 ? frame.Step : frame.Component + ": " + frame.Step);
            openLog.Enabled = System.IO.File.Exists(logPath);
            if (failed > 0 && !showedFailure) { showedFailure = true; expand(true); }
            Rendered.Set();
        };
        applyTheme();
        desktopSwitchCallback = OnDesktopSwitch;
        desktopSwitchHook = SetWinEventHook(0x0020, 0x0020, IntPtr.Zero, desktopSwitchCallback, 0, 0, 0);
        form.Shown += delegate { ready.Set(); if (Finished) form.Close(); else timer.Start(); };
        form.FormClosed += delegate { timer.Stop(); timer.Dispose(); tips.Dispose(); };
        try { Application.Run(form); }
        finally {
            if (desktopSwitchHook != IntPtr.Zero) { UnhookWinEvent(desktopSwitchHook); desktopSwitchHook = IntPtr.Zero; }
            desktopSwitchCallback = null;
            if (details.Image != null) details.Image.Dispose();
            form.Dispose(); bodyFont.Dispose(); headingFont.Dispose(); monoFont.Dispose(); iconFont.Dispose();
        }
    }
}
'@
    $hashProvider = [System.Security.Cryptography.SHA256]::Create()
    try { $hash = ([BitConverter]::ToString($hashProvider.ComputeHash([Text.Encoding]::UTF8.GetBytes($source)))).Replace('-', '').Substring(0, 16) }
    finally { $hashProvider.Dispose() }
    $typeName = 'OepCliProgressWindow_' + $hash
    $script:ActProgressWindowType = $typeName -as [type]
    if ($null -eq $script:ActProgressWindowType) {
        $script:ActProgressWindowType = Add-Type -TypeDefinition ($source.Replace('OepCliProgressWindow', $typeName)) -ReferencedAssemblies System.Windows.Forms, System.Drawing -PassThru -ErrorAction Stop | Where-Object { $_.Name -eq $typeName }
    }
}

function StartActProgressWindow {
    param([string]$CommandLine, [string]$LogFile)

    if ($env:OPENEDGE_CLI_GUI -eq '0' -or -not [Environment]::UserInteractive) { return $null }
    try {
        InitializeActProgressWindow
        $previous = Get-Variable -Name ActProgressWindow -Scope Script -ErrorAction SilentlyContinue
        if ($null -ne $previous -and $null -ne $previous.Value) { $previous.Value.Close() }
        $window = [Activator]::CreateInstance($script:ActProgressWindowType)
        if (-not $window.Start($CommandLine, $LogFile)) { $window.Finish(); $window.Close(); throw 'The progress window could not be opened.' }
        $script:ActProgressWindow = $window
        return $window
    }
    catch { Write-Warning 'The progress window is unavailable; continuing with console output.'; return $null }
}

function UpdateActProgressWindow {
    param($Window, $Snapshot)

    if ($null -eq $Window -or $Window.Closed) { return }
    $frame = [Activator]::CreateInstance($script:ActProgressWindowType.GetNestedType('Frame'))
    $frame.Names = [string[]]@($Snapshot.Components | ForEach-Object { $_.Name })
    $frame.Statuses = [string[]]@($Snapshot.Components | ForEach-Object { $_.Status })
    $frame.Step = $Snapshot.Step
    $frame.Component = $Snapshot.CurrentComponent
    $frame.Percent = if ($null -eq $Snapshot.Percent) { -1 } else { $Snapshot.Percent }
    $frame.Highlights = [string[]]$Snapshot.Highlights
    $frame.Attention = [string[]]$Snapshot.Attention
    $frame.AttentionCentered = [bool[]]$Snapshot.AttentionCentered
    $frame.AttentionUntil = $Snapshot.AttentionUntil
    $frame.AttentionCountdown = $Snapshot.AttentionCountdown
    $frame.AttentionFormat = $Snapshot.AttentionFormat
    $frame.StartedAt = $Snapshot.StartedAt.ToUniversalTime()
    $frame.UpdatedAt = $Snapshot.UpdatedAt
    $frame.Completed = $Snapshot.Completed
    $Window.Update($frame)
}

function InitializeDashboardHeartbeat {
    InitializeActLoggerState
    if ($null -ne $script:ActDashboardHeartbeatType) { return }

    $source = @'
using System;
using System.Runtime.InteropServices;
using System.Threading;

public static class OepCliDashboardHeartbeat
{
    public sealed class Frame
    {
        public string[] Lines;
        public ConsoleColor[][] Colors;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct Coord { public short X; public short Y; }
    [StructLayout(LayoutKind.Sequential)]
    private struct SmallRect { public short Left; public short Top; public short Right; public short Bottom; }
    [StructLayout(LayoutKind.Explicit, CharSet = CharSet.Unicode)]
    private struct CharInfo
    {
        [FieldOffset(0)] public char Character;
        [FieldOffset(2)] public ushort Attributes;
    }
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr GetStdHandle(int handle);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetConsoleMode(IntPtr handle, out uint mode);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetConsoleMode(IntPtr handle, uint mode);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool WriteConsoleOutputW(IntPtr handle, CharInfo[] buffer, Coord size, Coord origin, ref SmallRect region);

    private static readonly object Sync = new object();
    private static Timer Heartbeat;
    private static string[] Lines;
    private static ConsoleColor[][] Colors;
    private static string[] PanelLines;
    private static ConsoleColor[][] PanelColors;
    private static string[] AttentionLines;
    private static bool[] AttentionCentered;
    private static long AttentionUntil;
    private static int AttentionCountdown = -1;
    private static string AttentionFormat;
    private static int Top;
    private static bool Active;
    private static int LastWindowWidth;
    private static int LastWindowHeight;
    private static int LastPaintAt;
    public static long ResizeGeneration;

    public static int SourceRow(int row, int height, int sourceHeight)
    {
        if (row < 0 || row >= height || sourceHeight <= 0) return -1;
        int footer = Math.Min(3, Math.Min(height, sourceHeight));
        if (row >= height - footer) return sourceHeight - (height - row);
        return row < sourceHeight - footer ? row : -1;
    }

    public static Frame Reflow(string[] lines, ConsoleColor[][] colors, string[] panelLines, ConsoleColor[][] panelColors, int width, int height)
    {
        Frame frame = new Frame { Lines = new string[height], Colors = new ConsoleColor[height][] };
        for (int row = 0; row < height; row++)
        {
            int source = SourceRow(row, height, lines.Length);
            char[] text = new string(' ', width).ToCharArray();
            ConsoleColor[] rowColors = new ConsoleColor[width];
            for (int column = 0; column < width; column++) rowColors[column] = ConsoleColor.Gray;
            if (source >= 0)
            {
                int count = Math.Min(width, lines[source].Length);
                lines[source].CopyTo(0, text, 0, count);
                Array.Copy(colors[source], rowColors, Math.Min(count, colors[source].Length));
                if (row == 1 && count > 0)
                    for (int column = count; column < width; column++) { text[column] = text[0]; rowColors[column] = rowColors[0]; }
            }
            frame.Lines[row] = new string(text);
            frame.Colors[row] = rowColors;
        }

        if (panelLines != null && panelLines.Length == 5 && height >= 10 && width >= 20)
        {
            int panelWidth = Math.Min(panelLines[0].Length, width - 4);
            int panelTop = Math.Max(2, (height - 5) / 2);
            int panelLeft = (width - panelWidth) / 2;
            for (int row = 0; row < 5; row++)
            {
                char[] text = frame.Lines[panelTop + row].ToCharArray();
                int sourceWidth = panelLines[row].Length;
                for (int column = 0; column < panelWidth; column++)
                {
                    int sourceColumn = column == 0 ? 0 : (column == panelWidth - 1 ? sourceWidth - 1 : column + (sourceWidth - panelWidth) / 2);
                    text[panelLeft + column] = panelLines[row][sourceColumn];
                    frame.Colors[panelTop + row][panelLeft + column] = panelColors[row][sourceColumn];
                }
                frame.Lines[panelTop + row] = new string(text);
            }
        }
        return frame;
    }

    public static void OverlayAttention(Frame frame, string[] lines, bool[] centered, long until, int countdown, string format, long now)
    {
        if (lines == null || lines.Length == 0 || (until > 0 && now >= until)) return;
        int height = frame.Lines.Length;
        int width = height == 0 ? 0 : frame.Lines[0].Length;
        if (height < 3 || width < 6) return;
        int visible = Math.Min(lines.Length, height - 2);
        string[] body = new string[visible];
        int contentWidth = 0;
        for (int row = 0; row < visible; row++)
        {
            string text = lines[row] ?? "";
            if (row == countdown && until > 0)
            {
                long remaining = Math.Max(0, until - now);
                string time = String.Format("{0}:{1:00}", remaining / 60, remaining % 60);
                text = (format ?? "Closing in %s").Replace("%s", time);
            }
            body[row] = text;
            contentWidth = Math.Max(contentWidth, text.Length);
        }
        int boxWidth = Math.Min(width - 2, contentWidth + 6);
        int boxHeight = visible + 2;
        int top = (height - boxHeight) / 2;
        int left = (width - boxWidth) / 2;
        for (int row = 0; row < boxHeight; row++)
        {
            char[] text = frame.Lines[top + row].ToCharArray();
            for (int column = 0; column < boxWidth; column++)
            {
                char character = ' ';
                if (row == 0 || row == boxHeight - 1)
                    character = column == 0 ? (row == 0 ? '\u250c' : '\u2514') :
                        column == boxWidth - 1 ? (row == 0 ? '\u2510' : '\u2518') : '\u2500';
                else if (column == 0 || column == boxWidth - 1) character = '\u2502';
                text[left + column] = character;
                frame.Colors[top + row][left + column] = ConsoleColor.Red;
            }
            if (row > 0 && row < boxHeight - 1)
            {
                string value = body[row - 1];
                int length = Math.Min(value.Length, boxWidth - 4);
                bool centerLine = centered != null && row - 1 < centered.Length && centered[row - 1];
                int start = centerLine ? left + (boxWidth - length) / 2 : left + 2;
                for (int column = 0; column < length; column++)
                {
                    text[start + column] = Char.IsControl(value[column]) ? ' ' : value[column];
                    frame.Colors[top + row][start + column] = ConsoleColor.Yellow;
                }
            }
            frame.Lines[top + row] = new string(text);
        }
    }

    public static void UpdateAttention(string[] lines, bool[] centered, long until, int countdown, string format)
    {
        lock (Sync)
        {
            AttentionLines = lines;
            AttentionCentered = centered;
            AttentionUntil = until;
            AttentionCountdown = countdown;
            AttentionFormat = format;
        }
    }

    public static void EnterRender() { Monitor.Enter(Sync); }
    public static void ExitRender() { Monitor.Exit(Sync); }
    public static void Repaint() { Paint(true); }

    private static void ClearViewport()
    {
        IntPtr handle = GetStdHandle(-11);
        uint mode;
        if (!GetConsoleMode(handle, out mode) || !SetConsoleMode(handle, mode | 4))
        {
            Console.Clear();
            return;
        }
        try { Console.Write("\x1b[2J\x1b[H"); }
        finally { if ((mode & 4) == 0) SetConsoleMode(handle, mode); }
    }

    public static void WriteAt(int row, int column, string text, ConsoleColor foreground, ConsoleColor background)
    {
        if (String.IsNullOrEmpty(text) || row < 0 || column < 0) return;
        int width = Math.Min(text.Length, Math.Max(0, Console.WindowWidth - column));
        if (width <= 0 || row >= Console.WindowHeight) return;
        CharInfo[] cells = new CharInfo[width];
        ushort attributes = (ushort)((int)foreground | ((int)background << 4));
        for (int index = 0; index < width; index++)
            cells[index] = new CharInfo { Character = text[index], Attributes = attributes };
        SmallRect region = new SmallRect { Left = (short)column, Top = (short)row, Right = (short)(column + width - 1), Bottom = (short)row };
        WriteConsoleOutputW(GetStdHandle(-11), cells, new Coord { X = (short)width, Y = 1 }, new Coord(), ref region);
    }

    private static void WriteFrame(Frame frame, int top, int width, int height)
    {
        CharInfo[] cells = new CharInfo[width * height];
        for (int row = 0; row < height; row++)
            for (int column = 0; column < width; column++)
                cells[row * width + column] = new CharInfo { Character = frame.Lines[row][column], Attributes = (ushort)frame.Colors[row][column] };
        SmallRect region = new SmallRect { Left = 0, Top = (short)top, Right = (short)(width - 1), Bottom = (short)(top + height - 1) };
        WriteConsoleOutputW(GetStdHandle(-11), cells, new Coord { X = (short)width, Y = (short)height }, new Coord(), ref region);
    }

    public static void UpdateFrame(string[] lines, ConsoleColor[][] colors, string[] panelLines, ConsoleColor[][] panelColors, int top)
    {
        lock (Sync)
        {
            Lines = lines;
            Colors = colors;
            PanelLines = panelLines;
            PanelColors = panelColors;
            Top = top;
            Active = true;
            if (Heartbeat == null)
            {
                LastWindowWidth = Console.WindowWidth;
                LastWindowHeight = Console.WindowHeight;
                LastPaintAt = Environment.TickCount;
                Heartbeat = new Timer(Tick, null, 200, 200);
            }
        }
    }

    public static void Pause()
    {
        lock (Sync)
        {
            Active = false;
            if (Heartbeat != null) Heartbeat.Change(Timeout.Infinite, Timeout.Infinite);
        }
    }

    public static void Resume()
    {
        lock (Sync)
        {
            if (Lines == null || Heartbeat == null) return;
            Active = true;
            Heartbeat.Change(200, 200);
        }
    }

    public static void Stop()
    {
        lock (Sync)
        {
            Active = false;
            if (Heartbeat != null)
            {
                Heartbeat.Dispose();
                Heartbeat = null;
            }
            Lines = null;
            Colors = null;
            PanelLines = null;
            PanelColors = null;
            AttentionLines = null;
            AttentionCentered = null;
        }
    }

    private static void Tick(object state)
    {
        Paint(false);
    }

    private static void Paint(bool force)
    {
        lock (Sync)
        {
            if (!Active || Lines == null || Colors == null || Console.IsOutputRedirected) return;
            try
            {
                int windowHeight = Console.WindowHeight;
                int windowWidth = Console.WindowWidth;
                bool resized = windowWidth != LastWindowWidth || windowHeight != LastWindowHeight;
                if (!force && !resized && unchecked((uint)(Environment.TickCount - LastPaintAt)) < 1000) return;
                if (resized)
                {
                    ResizeGeneration++;
                    LastWindowWidth = windowWidth;
                    LastWindowHeight = windowHeight;
                }
                int height = windowHeight - Top - 2;
                int width = windowWidth;
                if (height <= 0 || width <= 0) return;

                Frame frame = Reflow(Lines, Colors, PanelLines, PanelColors, width, height);
                OverlayAttention(frame, AttentionLines, AttentionCentered, AttentionUntil, AttentionCountdown, AttentionFormat, DateTimeOffset.UtcNow.ToUnixTimeSeconds());
                if (resized) ClearViewport();
                WriteFrame(frame, Top, width, height);
                Console.SetCursorPosition(0, Math.Min(Top + height, Console.WindowHeight - 1));
                LastPaintAt = Environment.TickCount;
            }
            catch { }
        }
    }
}
'@
    $hasher = [System.Security.Cryptography.SHA256]::Create()
    try {
        $hash = [BitConverter]::ToString($hasher.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($source))).Replace('-', '')
    }
    finally {
        $hasher.Dispose()
    }
    $typeName = 'OepCliDashboardHeartbeat_' + $hash.Substring(0, 16)
    $script:ActDashboardHeartbeatType = $typeName -as [type]
    if ($null -eq $script:ActDashboardHeartbeatType) {
        $typeSource = $source.Replace('public static class OepCliDashboardHeartbeat', ('public static class ' + $typeName))
        $script:ActDashboardHeartbeatType = Add-Type -TypeDefinition $typeSource -PassThru -ErrorAction Stop | Where-Object { $_.Name -eq $typeName }
    }
}

function ActLoggerRestoreEnvironment {
    param(
        $TerminalState
    )

    if ($null -eq $TerminalState) { return }
    if ($TerminalState.PSObject.Properties['GuiWindow'] -and $null -ne $TerminalState.GuiWindow) {
        $TerminalState.GuiWindow.Finish()
        $TerminalState.GuiWindow.Close()
    }
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_DASHBOARD_ACTIVE', $TerminalState.PreviousDashboardActive, 'Process')
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_LOG_FILE', $TerminalState.PreviousDashboardLogFile, 'Process')
}

function ActLoggerShowInterrupted {
    [CmdletBinding()]
    param(
        [string]$ProjectPath
    )

    InitializeActLoggerState
    $terminalState = $script:ActLoggerConsoleState
    if ($null -ne $script:ActDashboardHeartbeatType) {
        $script:ActDashboardHeartbeatType::Stop()
    }
    if ($null -ne $terminalState) {
        foreach ($component in $terminalState.ComponentOrder) {
            if ($terminalState.StatusByComponent[$component] -eq 'running') {
                $terminalState.StatusByComponent[$component] = 'failed'
                if ($terminalState.StartedByComponent.ContainsKey($component)) {
                    $terminalState.ElapsedByComponent[$component] = (Get-Date) - [datetime]$terminalState.StartedByComponent[$component]
                }
            }
        }
        & $terminalState.WriteSummary
        if ($terminalState.CancelHandlerRegistered) {
            try { [Console]::remove_CancelKeyPress($terminalState.CancelHandler) } catch { }
        }
        foreach ($streamObject in @($terminalState.RelayWriter, $terminalState.RelayStream, $terminalState.CurrentLogWriter, $terminalState.CurrentLogStream, $terminalState.LogWriter, $terminalState.LogStream)) {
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
        ActLoggerRestoreEnvironment -TerminalState $terminalState
    }
    $script:ActLoggerWriteLine = $null

    $logFile = if ($null -ne $terminalState) { $terminalState.CurrentLogFile } else { $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath((Join-Path $ProjectPath 'current.logs')) }
    $script:ActLoggerInterrupted = $true
    $tailLines = @(Get-Content -LiteralPath $logFile -Tail 12 -ErrorAction SilentlyContinue)
    if (($null -ne $terminalState) -and $terminalState.Interactive) {
        $dashboardTop = [int]$terminalState.DashboardTop
        $dashboardHeight = [Math]::Max(1, [Console]::WindowHeight - $dashboardTop - 2)
        $width = [Math]::Max(0, [Console]::WindowWidth - 1)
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
        [Console]::WriteLine("Detailed log: $logFile")
        [Console]::CursorVisible = $terminalState.CursorVisible
        if ($null -ne $terminalState.OutputEncoding) {
            [Console]::OutputEncoding = $terminalState.OutputEncoding
        }
    }
    else {
        [Console]::Error.WriteLine('Installation interrupted (Ctrl+C). Last 12 log lines:')
        [Console]::Error.WriteLine("Detailed log: $logFile")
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
        [string]$CommandLine,
        [string[]]$Components = @()
    )

    begin {
        InitializeActLoggerState
        if (-not (Test-Path -LiteralPath $ProjectPath)) {
            [void](New-Item -ItemType Directory -Path $ProjectPath -Force)
        }

        $ProjectPath = (Resolve-Path -LiteralPath $ProjectPath).ProviderPath
        $runStarted = Get-Date
        $startedAt = $runStarted.ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
        $logFile = Join-Path $ProjectPath ($runStarted.ToString('yyyy-MM-dd') + '.logs')
        $currentLogFile = Join-Path $ProjectPath 'current.logs'
        $logFileStream = $null
        $logStreamWriter = $null
        $currentLogStream = $null
        $currentLogWriter = $null
        $relayFileStream = $null
        $relayStreamWriter = $null
        try {
        $logFileStream = New-Object System.IO.FileStream($logFile, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite)
        $logStreamWriter = New-Object System.IO.StreamWriter($logFileStream)
        $logStreamWriter.AutoFlush = $true
        $runLock = Get-Variable -Name 'OpenEdgeCliRunLock' -Scope Script -ErrorAction SilentlyContinue
        $currentLogState = Get-Variable -Name 'OpenEdgeCliCurrentLogInitialized' -Scope Script -ErrorAction SilentlyContinue
        $currentLogMode = if (($null -ne $runLock) -and ($null -ne $runLock.Value) -and ($null -ne $currentLogState) -and $currentLogState.Value) {
            [System.IO.FileMode]::Append
        } else { [System.IO.FileMode]::Create }
        $currentLogStream = New-Object System.IO.FileStream($currentLogFile, $currentLogMode, [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite)
        if (($null -ne $runLock) -and ($null -ne $runLock.Value)) { $script:OpenEdgeCliCurrentLogInitialized = $true }
        $currentLogWriter = New-Object System.IO.StreamWriter($currentLogStream)
        $currentLogWriter.AutoFlush = $true
        foreach ($header in @(('========== {0} ==========' -f $startedAt), ('@@COMMAND {0}' -f $CommandLine))) {
            $logStreamWriter.WriteLine($header)
            $currentLogWriter.WriteLine($header)
        }

        $relayLogFile = [Environment]::GetEnvironmentVariable('OPENEDGE_CLI_RELAY_LOG')
        if (-not [string]::IsNullOrEmpty($relayLogFile)) {
            $relayFileStream = New-Object System.IO.FileStream($relayLogFile, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite)
            $relayStreamWriter = New-Object System.IO.StreamWriter($relayFileStream)
            $relayStreamWriter.AutoFlush = $true
        }
        }
        catch {
            foreach ($streamObject in @($relayStreamWriter, $relayFileStream, $currentLogWriter, $currentLogStream, $logStreamWriter, $logFileStream)) {
                if ($null -ne $streamObject) { $streamObject.Dispose() }
            }
            throw
        }
        $guiWindow = StartActProgressWindow -CommandLine $CommandLine -LogFile $currentLogFile
        $script:ActLoggerWriteLine = {
            param([string]$Line)
            $logStreamWriter.WriteLine($Line)
            $currentLogWriter.WriteLine($Line)
            if ($null -ne $relayStreamWriter) { $relayStreamWriter.WriteLine($Line) }
            if ($null -ne $guiWindow) { $guiWindow.AppendLog($Line) }
        }.GetNewClosure()

        $statusByComponent = @{}
        $elapsedByComponent = @{}
        $startedByComponent = @{}
        $highlightsByComponent = @{}
        $lastDetailByComponent = @{}
        $componentOrder = New-Object System.Collections.ArrayList
        foreach ($component in $Components) {
            if (-not $componentOrder.Contains($component)) {
                [void]$componentOrder.Add($component)
                $statusByComponent[$component] = 'pending'
            }
        }
        $statusPath = Join-Path $ProjectPath 'status.json'
        $writeSummary = {
            $components = @(
                foreach ($component in $componentOrder) {
                    $elapsedMilliseconds = if ($elapsedByComponent.ContainsKey($component)) {
                        [long][Math]::Max(0, [Math]::Round($elapsedByComponent[$component].TotalMilliseconds))
                    } else { 0L }
                    [ordered]@{
                        name = [string]$component
                        status = [string]$statusByComponent[$component]
                        elapsed_ms = $elapsedMilliseconds
                    }
                }
            )
            $summary = [ordered]@{ log_file = $logFile; started_at = $startedAt; components = $components }
            $json = ConvertTo-Json -InputObject $summary -Depth 4 -Compress
            $temporaryPath = '{0}.{1}.tmp' -f $statusPath, [guid]::NewGuid().ToString('N')
            try {
                [System.IO.File]::WriteAllText($temporaryPath, $json, (New-Object System.Text.UTF8Encoding($false)))
                if ([System.IO.File]::Exists($statusPath)) {
                    [System.IO.File]::Replace($temporaryPath, $statusPath, [System.Management.Automation.Language.NullString]::Value)
                }
                else {
                    [System.IO.File]::Move($temporaryPath, $statusPath)
                }
            }
            finally {
                if ([System.IO.File]::Exists($temporaryPath)) { [System.IO.File]::Delete($temporaryPath) }
            }
        }.GetNewClosure()
        $failureLogLines = New-Object System.Collections.ArrayList
        $attentionLines = New-Object System.Collections.ArrayList
        $attentionCentered = New-Object System.Collections.ArrayList
        $attentionUntil = 0L
        $attentionCountdown = -1
        $attentionFormat = ''
        $cancelState = [pscustomobject]@{ Requested = $false }
        $cancelKeyPressHandler = $null
        $cancelHandlerRegistered = $false
        $currentComponent = ''
        $currentStep = 'Preparing'
        $currentPercent = $null
        $guiCompleted = $false
        $renderState = [pscustomobject]@{ Frame = 0; Height = 0; Width = 0; ResizeGeneration = 0; LastFrame = @() }
        $wallStart = Get-Date
        $isInteractive = $false
        $dashboardTop = 0
        $dashboardHeight = 0
        $uiWidth = 0
        $cursorWasVisible = $true
        $originalOutputEncoding = $null
        $restoreOutputEncoding = $false
        $useUnicode = $false
        $previousDashboardActive = [Environment]::GetEnvironmentVariable('OPENEDGE_CLI_DASHBOARD_ACTIVE', 'Process')
        $previousDashboardLogFile = [Environment]::GetEnvironmentVariable('OPENEDGE_CLI_LOG_FILE', 'Process')

        try {
            $isInteractive = ($null -eq $guiWindow) -and -not ([Console]::IsOutputRedirected -or [Console]::IsErrorRedirected)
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
        if ($isInteractive) {
            [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_DASHBOARD_ACTIVE', '1', 'Process')
            [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_LOG_FILE', $logFile, 'Process')
        }
        $script:ActLoggerConsoleState = [pscustomobject]@{
            GuiWindow = $guiWindow
            Interactive = $isInteractive
            CursorVisible = $cursorWasVisible
            OutputEncoding = $originalOutputEncoding
            DashboardTop = $dashboardTop
            DashboardHeight = $dashboardHeight
            Width = $uiWidth
            PreviousDashboardActive = $previousDashboardActive
            PreviousDashboardLogFile = $previousDashboardLogFile
            CancelHandler = $cancelKeyPressHandler
            CancelHandlerRegistered = $cancelHandlerRegistered
            CancelState = $cancelState
            LogFile = $logFile
            CurrentLogFile = $currentLogFile
            LogWriter = $logStreamWriter
            LogStream = $logFileStream
            CurrentLogWriter = $currentLogWriter
            CurrentLogStream = $currentLogStream
            RelayWriter = $relayStreamWriter
            RelayStream = $relayFileStream
            ComponentOrder = $componentOrder
            StatusByComponent = $statusByComponent
            StartedByComponent = $startedByComponent
            ElapsedByComponent = $elapsedByComponent
            WriteSummary = $writeSummary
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

            & $script:ActLoggerWriteLine $Line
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
            $availableWidth = [Math]::Min($Width, [Console]::WindowWidth - $safeColumn)
            if ($availableWidth -le 0) { return }
            if ($Text.Length -gt $availableWidth) {
                $Text = $Text.Substring(0, $availableWidth)
            }
            $line = if ($NoPad) { $Text } else { $Text.PadRight($availableWidth) }
            $script:ActDashboardHeartbeatType::WriteAt($absoluteRow, $safeColumn, $line, $Foreground, $Background)
        }

        function Render-Dashboard {
            if ($null -ne $guiWindow) {
                try {
                    $currentHighlights = if ($highlightsByComponent.ContainsKey($currentComponent)) { @($highlightsByComponent[$currentComponent]) } else { @() }
                    $snapshot = NewActProgressSnapshot -Components @($componentOrder) -Statuses $statusByComponent -CurrentComponent $currentComponent -Step $currentStep -Percent $currentPercent -Highlights $currentHighlights -Attention @($attentionLines) -AttentionCentered @($attentionCentered) -AttentionUntil $attentionUntil -AttentionCountdown $attentionCountdown -AttentionFormat $attentionFormat -StartedAt $wallStart -Completed $guiCompleted
                    UpdateActProgressWindow -Window $guiWindow -Snapshot $snapshot
                }
                catch {
                    $guiWindow.Finish()
                    $guiWindow.Close()
                    $guiWindow = $null
                    Write-Warning 'The progress window could not be updated; continuing with console output.'
                }
            }
            if (-not $isInteractive) { return }
            InitializeDashboardHeartbeat
            $script:ActDashboardHeartbeatType::EnterRender()

            try {
                $windowHeight = [Console]::WindowHeight
                $windowWidth = [Console]::WindowWidth
                $compactViewport = (($windowHeight - $dashboardTop - 2) -lt 10) -or ($windowWidth -lt 48)
                $uiWidth = [Math]::Max(48, $windowWidth)
                $dashboardHeight = [Math]::Max(10, $windowHeight - $dashboardTop - 2)
                $heightChanged = $renderState.Height -ne $dashboardHeight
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
                $titleSuffix = '{0}/{1} complete   {2} elapsed' -f $doneCount, $componentOrder.Count, $elapsed
                $titleWidth = [Math]::Max(0, $uiWidth - $titleSuffix.Length)
                if ($title.Length -gt $titleWidth) { $title = $title.Substring(0, $titleWidth) }
                [void]$rows.Add($title.PadRight($titleWidth) + $titleSuffix)
                $separator = if ($useUnicode) { [string][char]0x2500 } else { '=' }
                [void]$rows.Add(($separator * $uiWidth))
                [void]$rows.Add(('Components  {0}  |  {1} failed' -f $componentOrder.Count, $failedCount))

                $listTop = $rows.Count
                $footerRows = 3
                $listCapacity = [Math]::Max(1, $dashboardHeight - $listTop - $footerRows - 1)
                $viewStart = 0
                if ($failureLogLines.Count -gt 0) {
                    [void]$rows.Add('')
                    $pathRowCount = [int][Math]::Ceiling($currentLogFile.Length / $uiWidth)
                    if ($pathRowCount -le ($listCapacity - 3)) {
                        [void]$rows.Add('Detailed log:')
                        for ($offset = 0; $offset -lt $currentLogFile.Length; $offset += $uiWidth) {
                            [void]$rows.Add($currentLogFile.Substring($offset, [Math]::Min($uiWidth, $currentLogFile.Length - $offset)))
                        }
                    }
                    $tailHeading = if ($script:ActLoggerInterrupted) { 'Interrupted (Ctrl+C) | last 12 log lines' } else { 'Recent log lines (last 12)' }
                    [void]$rows.Add($tailHeading)
                    $tailCapacity = [Math]::Max(1, $dashboardHeight - $footerRows - $rows.Count)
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

                $frameRows = New-Object System.Collections.ArrayList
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
                    [void]$frameRows.Add([pscustomobject]@{
                        Text = [string]$rows[$rowIndex]
                        Foreground = $color
                        Segments = (New-Object System.Collections.ArrayList)
                    })
                }

                $addFrameSegment = {
                    param(
                        [int]$Row,
                        [int]$Column,
                        [string]$Text,
                        [ConsoleColor]$Foreground
                    )
                    if (($Row -ge 0) -and ($Row -lt $frameRows.Count)) {
                        [void]$frameRows[$Row].Segments.Add([pscustomobject]@{
                            Column = $Column
                            Text = $Text
                            Foreground = $Foreground
                        })
                    }
                }.GetNewClosure()

                $panelTop = -1
                $panelLeft = 0
                $panelWidth = 0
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
                    & $addFrameSegment $panelTop $panelLeft $topBorder ([ConsoleColor]::Cyan)
                    $titlePrefix = $borderVertical + ' '
                    $titleSuffix = ' ' + $borderVertical
                    & $addFrameSegment ($panelTop + 1) $panelLeft $titlePrefix ([ConsoleColor]::Cyan)
                    & $addFrameSegment ($panelTop + 1) ($panelLeft + $titlePrefix.Length) $titleText ([ConsoleColor]::Cyan)
                    & $addFrameSegment ($panelTop + 1) ($panelLeft + $titlePrefix.Length + $titleText.Length) $titleSuffix ([ConsoleColor]::Cyan)
                    $stepPrefix = $borderVertical + ' '
                    $stepSuffix = ' ' + $borderVertical
                    & $addFrameSegment ($panelTop + 2) $panelLeft $stepPrefix ([ConsoleColor]::Cyan)
                    & $addFrameSegment ($panelTop + 2) ($panelLeft + $stepPrefix.Length) $stepText ([ConsoleColor]::Gray)
                    & $addFrameSegment ($panelTop + 2) ($panelLeft + $stepPrefix.Length + $stepText.Length) $stepSuffix ([ConsoleColor]::Cyan)
                    $progressRow = $panelTop + 3
                    $progressPrefix = $borderVertical + ' ' + (' ' * $barLeftPadding) + '['
                    $progressSuffix = ']' + (' ' * $barRightPadding) + ' ' + $borderVertical
                    & $addFrameSegment $progressRow $panelLeft $progressPrefix ([ConsoleColor]::Cyan)
                    & $addFrameSegment $progressRow ($panelLeft + $progressPrefix.Length) $bar $progressColor
                    & $addFrameSegment $progressRow ($panelLeft + $progressPrefix.Length + $bar.Length) $progressSuffix ([ConsoleColor]::Cyan)
                    & $addFrameSegment ($panelTop + 4) $panelLeft $bottomBorder ([ConsoleColor]::Cyan)
                }

                $newFrame = New-Object System.Collections.ArrayList
                $forceFullRender = $heightChanged -or ($renderState.Width -ne $uiWidth) -or ($renderState.ResizeGeneration -ne $script:ActDashboardHeartbeatType::ResizeGeneration) -or ($renderState.LastFrame.Count -eq 0)
                for ($rowIndex = 0; $rowIndex -lt $frameRows.Count; $rowIndex++) {
                    $frameRow = $frameRows[$rowIndex]
                    $segmentSignature = @($frameRow.Segments | ForEach-Object {
                        '{0},{1},{2}' -f $_.Column, $_.Foreground, $_.Text
                    }) -join ';'
                    $signature = '{0}|{1}|{2}' -f $frameRow.Text, $frameRow.Foreground, $segmentSignature
                    [void]$newFrame.Add($signature)
                    if (-not $forceFullRender -and ($rowIndex -lt $renderState.LastFrame.Count) -and ($renderState.LastFrame[$rowIndex] -ceq $signature)) {
                        continue
                    }
                    if ($compactViewport) { continue }

                    Write-DashboardAt -Row $rowIndex -Column 0 -Width $uiWidth -Text $frameRow.Text -Foreground $frameRow.Foreground
                    foreach ($segment in $frameRow.Segments) {
                        Write-DashboardAt -Row $rowIndex -Column $segment.Column -Width $segment.Text.Length -Text $segment.Text -Foreground $segment.Foreground -NoPad
                    }
                }
                $renderState.LastFrame = @($newFrame)
                $renderState.Width = if ($compactViewport) { 0 } else { $uiWidth }
                $renderState.ResizeGeneration = $script:ActDashboardHeartbeatType::ResizeGeneration

                $timerLines = New-Object System.Collections.ArrayList
                $timerColors = New-Object System.Collections.ArrayList
                $timerPanelLines = New-Object System.Collections.ArrayList
                $timerPanelColors = New-Object System.Collections.ArrayList
                $timerRow = 0
                foreach ($frameRow in $frameRows) {
                    $lineChars = [char[]](([string]$frameRow.Text).PadRight($uiWidth).Substring(0, $uiWidth))
                    $rowColors = New-Object 'ConsoleColor[]' $uiWidth
                    for ($column = 0; $column -lt $uiWidth; $column++) {
                        $rowColors[$column] = $frameRow.Foreground
                    }
                    [void]$timerLines.Add((-join $lineChars))
                    [void]$timerColors.Add($rowColors.Clone())
                    foreach ($segment in $frameRow.Segments) {
                        for ($offset = 0; $offset -lt $segment.Text.Length; $offset++) {
                            $column = $segment.Column + $offset
                            if (($column -ge 0) -and ($column -lt $uiWidth)) {
                                $lineChars[$column] = $segment.Text[$offset]
                                $rowColors[$column] = $segment.Foreground
                            }
                        }
                    }
                    if (($panelTop -ge 0) -and ($timerRow -ge $panelTop) -and ($timerRow -lt ($panelTop + 5))) {
                        [void]$timerPanelLines.Add((-join $lineChars[$panelLeft..($panelLeft + $panelWidth - 1)]))
                        [void]$timerPanelColors.Add([ConsoleColor[]]$rowColors[$panelLeft..($panelLeft + $panelWidth - 1)])
                    }
                    $timerRow++
                }
                $script:ActDashboardHeartbeatType::UpdateFrame(
                    [string[]]$timerLines.ToArray(),
                    [ConsoleColor[][]]$timerColors.ToArray(),
                    [string[]]$timerPanelLines.ToArray(),
                    [ConsoleColor[][]]$timerPanelColors.ToArray(),
                    $dashboardTop
                )

                $renderState.Frame++
                if ($compactViewport -or ($attentionLines.Count -gt 0)) {
                    $script:ActDashboardHeartbeatType::Repaint()
                }
                else {
                    [Console]::SetCursorPosition(0, [Math]::Min($dashboardTop + $dashboardHeight, [Console]::WindowHeight - 1))
                }
            }
            catch {
                $script:ActDashboardHeartbeatType::Stop()
                try { [Console]::CursorVisible = $cursorWasVisible } catch { }
                if ($cancelHandlerRegistered) {
                    try { [Console]::remove_CancelKeyPress($cancelKeyPressHandler) } catch { }
                    $cancelHandlerRegistered = $false
                }
                $isInteractive = $false
            }
            finally {
                $script:ActDashboardHeartbeatType::ExitRender()
            }
        }

        function Write-CompactEvent {
            param(
                [string]$Text,
                [ConsoleColor]$Color = [ConsoleColor]::Gray
            )

            if ($isInteractive -or ($null -ne $guiWindow -and -not $guiWindow.Closed)) { return }
            Write-Output $Text
        }
    }

    process {
        $line = ''
        if ($null -ne $InputObject) { $line = [string]$InputObject }
        Write-LogLine -Line $line

        $attentionNow = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        if (($attentionUntil -gt 0) -and ($attentionNow -ge $attentionUntil)) {
            $attentionLines.Clear()
            $attentionCentered.Clear()
            $attentionUntil = 0L
            $attentionCountdown = -1
            $attentionFormat = ''
            $renderState.LastFrame = @()
            if ($isInteractive -and ($null -ne $script:ActDashboardHeartbeatType)) {
                $script:ActDashboardHeartbeatType::UpdateAttention([string[]]@(), [bool[]]@(), 0, -1, '')
            }
        }

        if ($line -match '^@@ATTENTION(?:\s+(.*))?$') {
            $payload = if ($Matches.ContainsKey(1)) { [string]$Matches[1] } else { '' }
            $payload = $payload -replace '[\x00-\x1f\x7f]', ''
            $centered = $false
            if ($payload.StartsWith('@@CENTER ')) {
                $centered = $true
                $payload = $payload.Substring(9).TrimStart()
            }
            if ([string]::IsNullOrWhiteSpace($payload)) { return }
            if ($payload -eq '@@BR') {
                [void]$attentionLines.Add('')
                [void]$attentionCentered.Add($centered)
                Write-CompactEvent -Text ''
            }
            elseif ($payload -eq '@@LEFT') {
                # Left alignment is the default; ignore the legacy marker.
                return
            }
            elseif ($payload.StartsWith('@@UNTIL ')) {
                $untilMatch = [regex]::Match($payload, '^@@UNTIL\s+(\+?\d+)(?:\s+(.*))?$')
                $seconds = 0L
                if (-not $untilMatch.Success -or -not [long]::TryParse($untilMatch.Groups[1].Value.TrimStart('+'), [ref]$seconds)) { return }
                if ($untilMatch.Groups[1].Value.StartsWith('+')) {
                    if ($seconds -gt ([long]::MaxValue - $attentionNow)) { return }
                    $seconds += $attentionNow
                }
                $attentionUntil = $seconds
                $attentionCountdown = $attentionLines.Count
                $attentionFormat = if ($untilMatch.Groups[2].Success) { $untilMatch.Groups[2].Value } else { 'Closing in %s' }
                [void]$attentionLines.Add('')
                [void]$attentionCentered.Add($centered)
                $remaining = [Math]::Max(0L, $attentionUntil - $attentionNow)
                $time = '{0}:{1:00}' -f [Math]::Floor($remaining / 60), ($remaining % 60)
                Write-CompactEvent -Text $attentionFormat.Replace('%s', $time)
            }
            else {
                [void]$attentionLines.Add($payload)
                [void]$attentionCentered.Add($centered)
                Write-CompactEvent -Text $payload
            }
            if ($isInteractive) {
                InitializeDashboardHeartbeat
                $script:ActDashboardHeartbeatType::UpdateAttention([string[]]$attentionLines.ToArray(), [bool[]]$attentionCentered.ToArray(), $attentionUntil, $attentionCountdown, $attentionFormat)
            }
            Render-Dashboard
            return
        }

        if ($cancelState.Requested -and ($currentComponent -ne '') -and ($statusByComponent[$currentComponent] -eq 'running')) {
            $statusByComponent[$currentComponent] = 'failed'
            $currentStep = 'Interrupted'
            $currentPercent = $null
            if ($startedByComponent.ContainsKey($currentComponent)) {
                $elapsedByComponent[$currentComponent] = (Get-Date) - [datetime]$startedByComponent[$currentComponent]
            }
            Write-LogLine -Line ('@@FAIL {0} interrupted by Ctrl+C' -f $currentComponent)
            $failureLogLines.Clear()
            foreach ($logLine in @(Get-Content -LiteralPath $currentLogFile -Tail 12 -ErrorAction SilentlyContinue)) {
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
            $currentStep = switch -Regex ($CommandLine) {
                '^install(?:\s|$)' { 'Installing'; break }
                '^remove(?:\s|$)' { 'Removing'; break }
                '^start(?:\s|$)' { 'Starting'; break }
                '^stop(?:\s|$)' { 'Stopping'; break }
                default { 'Working' }
            }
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
            foreach ($logLine in @(Get-Content -LiteralPath $currentLogFile -Tail 12 -ErrorAction SilentlyContinue)) {
                [void]$failureLogLines.Add([string]$logLine)
            }
            Write-CompactEvent -Text ('[!!] {0} failed' -f $component) -Color Red
            Render-Dashboard
            return
        }

        if (($currentComponent -ne '') -and (-not [string]::IsNullOrWhiteSpace($line))) {
            $lastDetailByComponent[$currentComponent] = $line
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
                foreach ($logLine in @(Get-Content -LiteralPath $currentLogFile -Tail 12 -ErrorAction SilentlyContinue)) {
                    [void]$failureLogLines.Add([string]$logLine)
                }
            }
            $overallElapsed = Format-Elapsed -Elapsed ((Get-Date) - $wallStart)
            $summaryLine = '@@SUMMARY {0} ok, {1} failed, overall {2}' -f $okCount, $failedCount, $overallElapsed
            $logStreamWriter.WriteLine($summaryLine)
            $currentLogWriter.WriteLine($summaryLine)
            & $writeSummary
            $logStreamWriter.Flush()
            if ($null -ne $relayStreamWriter) { $relayStreamWriter.Flush() }
            $guiCompleted = $true
            Render-Dashboard

            if ($isInteractive) {
                Render-Dashboard
                [Console]::CursorVisible = $cursorWasVisible
                if (($failedCount -gt 0) -or $cancelState.Requested) {
                    [Console]::WriteLine('Detailed log:')
                    [Console]::WriteLine($currentLogFile)
                }
                [Console]::WriteLine('')
            }
            else {
                Write-Output ('Summary: {0} ok, {1} failed  |  {2}' -f $okCount, $failedCount, $overallElapsed)
                if ($cancelState.Requested) { Write-Output 'Installation interrupted (Ctrl+C).' }
                if (($failedCount -gt 0) -or $cancelState.Requested) { Write-Output 'Detailed log:'; Write-Output $currentLogFile }
                if ($failureLogLines.Count -gt 0) {
                    Write-Output 'Recent log lines (last 12):'
                    foreach ($logLine in $failureLogLines) { Write-Output ([string]$logLine) }
                }
            }
        }
        finally {
            if ($null -ne $script:ActDashboardHeartbeatType) {
                $script:ActDashboardHeartbeatType::Stop()
            }
            if ($cancelHandlerRegistered) {
                try { [Console]::remove_CancelKeyPress($cancelKeyPressHandler) } catch { }
            }
            if ($restoreOutputEncoding -and ($null -ne $originalOutputEncoding)) {
                try { [Console]::OutputEncoding = $originalOutputEncoding } catch { }
            }
            ActLoggerRestoreEnvironment -TerminalState $script:ActLoggerConsoleState
            $script:ActLoggerConsoleState = $null
            $script:ActLoggerWriteLine = $null
            if ($null -ne $logStreamWriter) { $logStreamWriter.Dispose() }
            if ($null -ne $logFileStream) { $logFileStream.Dispose() }
            if ($null -ne $currentLogWriter) { $currentLogWriter.Dispose() }
            if ($null -ne $currentLogStream) { $currentLogStream.Dispose() }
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

Set-StrictMode -Version 2.0

function EnsureDiskSize {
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

function EnsureParseModuleOptions {
    param([string]$Module, [string[]]$Arguments = @())

    $prefix = New-Object System.Collections.ArrayList
    foreach ($argument in $Arguments) {
        if ($argument -eq '--') { break }
        [void]$prefix.Add($argument)
    }
    $scope = Get-Variable -Name 'openEdgeOptionScope' -ValueOnly -ErrorAction SilentlyContinue
    $moduleArguments = @()
    if ($null -ne $scope) {
        $parts = ActExtractArgs -Context $scope -ModuleName $Module -ResolvedModules @() -Arguments @($scope.Arguments)
        $moduleArguments = @($parts.ModuleArgs)
    }
    return @($prefix) + @('--') + @($moduleArguments)
}

function EnsureParseOption {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Option,
        [string[]]$Arguments = @()
    )

    return (@($Arguments) -contains $Option)
}

function EnsureParseValueOption {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [Parameter(Mandatory = $true)]
        [string]$DefaultValue,
        [string[]]$Arguments = @()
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

function EnsureProjectPath {
    param(
        [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9_-]*$')]
        [string]$Name = 'openedge-cli'
    )

    $rootPath = $env:LOCALAPPDATA
    if ([string]::IsNullOrEmpty($rootPath)) {
        $rootPath = Join-Path $env:HOME '.local/share'
    }
    $basePath = Join-Path (Join-Path $rootPath 'open-edge-platform') $Name
    if (-not (Test-Path -LiteralPath $basePath)) {
        [void](New-Item -ItemType Directory -Path $basePath -Force -ErrorAction Stop)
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
        [ValidateSet('Get', 'Set', 'Remove', 'Create', 'Find')]
        [string]$Operation,
        [Parameter(Mandatory = $true)]
        [string]$Key,
        [string]$Value = ''
    )

    $hasTrailingSeparator = $Key.EndsWith('/') -or $Key.EndsWith('\')
    $normalizedKey = $Key.TrimEnd([char[]]@('/', '\'))
    if ([string]::IsNullOrWhiteSpace($normalizedKey) -or [System.IO.Path]::IsPathRooted($Key)) {
        throw 'Property key must be a non-empty relative path.'
    }

    $segments = @($normalizedKey -split '[\\/]')
    if (@($segments | Where-Object { [string]::IsNullOrWhiteSpace($_) -or ($_ -eq '.') -or ($_ -eq '..') }).Count -gt 0) {
        throw 'Property key contains an invalid path segment.'
    }
    $hasWildcard = $segments -contains '*'
    if ($hasWildcard -and (($Operation -ne 'Find') -or ($segments[-1] -ne '*') -or (@($segments | Where-Object { $_ -eq '*' }).Count -ne 1))) {
        throw 'Property wildcard is only allowed as the final segment of a find key.'
    }

    $basePath = [System.IO.Path]::GetFullPath((EnsureProjectPath))
    $pathSegments = @($segments | Where-Object { $_ -ne '*' })
    $propertyPath = [System.IO.Path]::GetFullPath((Join-Path $basePath ($pathSegments -join [System.IO.Path]::DirectorySeparatorChar)))
    $basePrefix = $basePath.TrimEnd([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar) + [System.IO.Path]::DirectorySeparatorChar
    if (-not $propertyPath.StartsWith($basePrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw 'Property path must remain within the installer state directory.'
    }
    if ($hasWildcard) {
        $propertyPath = Join-Path $propertyPath '*'
    }

    switch ($Operation) {
        'Find' {
            return @(Get-ChildItem -Path $propertyPath -Directory -ErrorAction SilentlyContinue | Sort-Object Name | ForEach-Object { $_.Name })
        }
        'Create' {
            [void](New-Item -ItemType Directory -Path $propertyPath -Force)
        }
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
            elseif ($hasTrailingSeparator -and (Test-Path -LiteralPath $propertyPath -PathType Container)) {
                Remove-Item -LiteralPath $propertyPath -Force -Recurse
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
                Remove-Item -LiteralPath $session.SessionDirectory -Force -Recurse -ErrorAction SilentlyContinue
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
        Remove-Item -LiteralPath $session.SessionDirectory -Force -Recurse -ErrorAction SilentlyContinue
    }
    EnsureSudoClearSessionInfo

    $sessionDirectory = EnsureTmpdir -Prefix 'elevated' -AllowAdministrators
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
    & $EmitLine 'Waiting for elevation approval and installer output...'

    $offset = 0L
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline) {
        $state = EnsureSudoReceiveRelayLines -RelayPath $relayPath -Offset $offset -EmitLine $EmitLine
        $offset = [long]$state.Offset
        if ($elevatedProcess.HasExited) {
            EnsureSudoClearSessionInfo
            if (Test-Path $sessionDirectory) {
                Remove-Item -LiteralPath $sessionDirectory -Force -Recurse -ErrorAction SilentlyContinue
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
        Remove-Item -LiteralPath $sessionDirectory -Force -Recurse -ErrorAction SilentlyContinue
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
            & $EmitLine 'Elevated session exited before returning a response.'
            break
        }
        Start-Sleep -Milliseconds 200
    }

    $state = EnsureSudoReceiveRelayLines -RelayPath $Session.RelayPath -Offset $offset -EmitLine $EmitLine
    $offset = [long]$state.Offset
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_SUDO_OFFSET', [string]$offset, 'Process')
    if ((Get-Date) -ge $deadline) {
        & $EmitLine 'Timed out waiting for elevated command completion.'
    }
    return 1
}

function EnsureSudo {
    param(
        [string]$FilePath,
        [string[]]$ArgumentList,
        [switch]$CheckOnly
    )

    $outputLines = New-Object System.Collections.ArrayList
    $emitLine = {
        param($Line)
        if ($null -ne $Line) { [void]$outputLines.Add([string]$Line) }
    }.GetNewClosure()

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
        $exitCode = 0
        try {
            $LASTEXITCODE = 0
            $commandOutput = @(& $resolvedFilePath @ArgumentList 2>&1)
            $commandSucceeded = $?
            foreach ($line in $commandOutput) {
                & $emitLine $line
            }
            if ($resolvedCommand.IsNative -and (($LASTEXITCODE -is [int]) -or ($LASTEXITCODE -is [long]))) {
                $exitCode = [int]$LASTEXITCODE
            }
            elseif (-not $commandSucceeded) {
                $exitCode = 1
            }
        }
        catch {
            if ($_.Exception -and $_.Exception.Message) {
                & $emitLine $_.Exception.Message
            }
            $exitCode = 1
        }
        return [pscustomobject]@{ ExitCode = $exitCode; Output = @($outputLines) }
    }

    try {
        $exitCode = EnsureSudoInvokeLocked -Action {
            $session = EnsureSudoStartSession -EmitLine $emitLine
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
            return (EnsureSudoWaitResponse -Session $session -ResponsePath $responsePath -ResponseToken $responseToken -EmitLine $emitLine -TimeoutSeconds 900)
        }
        return [pscustomobject]@{ ExitCode = [int]$exitCode; Output = @($outputLines) }
    }
    catch {
        $message = 'Elevation failed for: {0}' -f $commandDescription
        if ($_.Exception -and $_.Exception.Message) {
            if ($_.Exception.Message -match 'canceled by the user|cancelled by the user') {
                $message = 'Elevation was cancelled for: {0}' -f $commandDescription
            }
            $message = '{0} ({1})' -f $message, $_.Exception.Message
        }
        & $emitLine $message
        return [pscustomobject]@{ ExitCode = 1; Output = @($outputLines) }
    }
}

Set-StrictMode -Version 2.0

function EnsureTmpSetAccess {
    param(
        [string]$Path,
        [switch]$Directory,
        [switch]$AllowAdministrators
    )

    $acl = Get-Acl -Path $Path
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($rule in @($acl.Access)) {
        [void]$acl.RemoveAccessRule($rule)
    }
    $currentIdentity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $currentUserSid = $currentIdentity.User
    $acl.SetOwner($currentUserSid)
    $systemSid = New-Object Security.Principal.SecurityIdentifier([Security.Principal.WellKnownSidType]::LocalSystemSid, $null)
    $inheritance = if ($Directory) { 'ContainerInherit,ObjectInherit' } else { 'None' }
    $userRule = New-Object Security.AccessControl.FileSystemAccessRule($currentUserSid, 'FullControl', $inheritance, 'None', 'Allow')
    $systemRule = New-Object Security.AccessControl.FileSystemAccessRule($systemSid, 'FullControl', $inheritance, 'None', 'Allow')
    $acl.AddAccessRule($userRule)
    $acl.AddAccessRule($systemRule)
    if ($AllowAdministrators) {
        $administratorsSid = New-Object Security.Principal.SecurityIdentifier([Security.Principal.WellKnownSidType]::BuiltinAdministratorsSid, $null)
        $administratorsRule = New-Object Security.AccessControl.FileSystemAccessRule($administratorsSid, 'FullControl', $inheritance, 'None', 'Allow')
        $acl.AddAccessRule($administratorsRule)
    }
    Set-Acl -Path $Path -AclObject $acl
}

function EnsureTmpdir {
    param(
        [Parameter(Position = 0)]
        [string]$Prefix,
        [Parameter(Position = 1)]
        [switch]$AllowAdministrators,
        [Parameter(Position = 2)]
        [string]$ParentPath
    )

    if ([string]::IsNullOrWhiteSpace($ParentPath)) {
        $ParentPath = Join-Path (EnsureProjectPath) 'tmp'
    }
    [void](New-Item -ItemType Directory -Path $ParentPath -Force -ErrorAction Stop)
    $leafName = 'openedge-cli'
    if (-not [string]::IsNullOrEmpty($Prefix)) {
        $leafName = '{0}-{1}' -f $leafName, $Prefix
    }
    $targetPath = Join-Path $ParentPath ('{0}-{1}' -f $leafName, [guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory -Path $targetPath -Force)
    EnsureTmpSetAccess -Path $targetPath -Directory -AllowAdministrators:$AllowAdministrators
    return $targetPath
}

function EnsureTmpfile {
    param(
        [Parameter(Position = 0)]
        [string]$Prefix,
        [Parameter(Position = 1)]
        [string]$Suffix,
        [Parameter(Position = 2)]
        [switch]$AllowAdministrators,
        [Parameter(Position = 3)]
        [string]$ParentPath
    )

    if ([string]::IsNullOrWhiteSpace($ParentPath)) {
        $ParentPath = Join-Path (EnsureProjectPath) 'tmp'
    }
    [void](New-Item -ItemType Directory -Path $ParentPath -Force -ErrorAction Stop)
    $leafName = 'openedge-cli-{0}' -f $Prefix
    $targetPath = Join-Path $ParentPath ('{0}.{1}{2}' -f $leafName, [guid]::NewGuid().ToString('N'), $Suffix)
    [void](New-Item -ItemType File -Path $targetPath)
    try {
        EnsureTmpSetAccess -Path $targetPath -AllowAdministrators:$AllowAdministrators
        return $targetPath
    }
    catch {
        Remove-Item -LiteralPath $targetPath -Force -ErrorAction SilentlyContinue
        throw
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

function EnsureWingetRefreshPath {
    $entries = New-Object System.Collections.ArrayList
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($scope in @('Process', 'Machine', 'User')) {
        foreach ($entry in @([Environment]::GetEnvironmentVariable('Path', $scope) -split ';')) {
            if ([string]::IsNullOrWhiteSpace($entry)) { continue }
            $path = [Environment]::ExpandEnvironmentVariables($entry.Trim().Trim('"'))
            if ($path -ne '' -and $seen.Add($path.TrimEnd([char[]]@(92, 47)))) {
                [void]$entries.Add($path)
            }
        }
    }
    $env:Path = $entries -join ';'
}

function EnsureWinget {
    param(
        [Parameter(Mandatory = $true)]
        [string[]]$ArgumentList,
        [switch]$Elevated
    )

    EnsureWingetRefreshPath
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw 'winget is not available. Install or update Windows App Installer and retry.'
    }
    try {
        if ($Elevated) {
            return (EnsureSudo -FilePath 'winget.exe' -ArgumentList $ArgumentList)
        }
        $output = @(& winget.exe @ArgumentList 2>&1)
        $exitCode = $LASTEXITCODE
        return [pscustomobject]@{ ExitCode = $exitCode; Output = @($output | ForEach-Object { [string]$_ }) }
    }
    finally {
        EnsureWingetRefreshPath
    }
}

function EnsureWingetGetInstalledScope {
    param([Parameter(Mandatory = $true)][string]$Id)

    $scopes = @()
    foreach ($scope in @('user', 'machine')) {
        $check = EnsureWinget -ArgumentList @('list', '--id', $Id, '--exact', '--scope', $scope, '--source', 'winget', '--accept-source-agreements', '--disable-interactivity')
        if ($check.ExitCode -eq 0) { $scopes += $scope }
        elseif ($check.ExitCode -ne -1978335212) {
            throw ('winget failed to check {0} {1} scope with exit code {2}: {3}' -f $Id, $scope, $check.ExitCode, ($check.Output -join ' '))
        }
    }
    if ($scopes.Count -ne 1) {
        throw ('Cannot determine a unique installation scope for {0}. Ownership was retained for retry.' -f $Id)
    }
    return $scopes[0]
}

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function GetAiTeachingAssistantConfiguration {
    $workspace = EnsureProjectPath -Name 'ai_teaching_assistant'
    $repositoryPath = Join-Path $workspace 'education-ai-suite'
    $applicationPath = Join-Path $repositoryPath 'ai-teaching-assistant'
    return [pscustomobject]@{
        Version = 'release-2026.3.0'
        Repository = 'https://github.com/open-edge-platform/education-ai-suite.git'
        Workspace = $workspace
        RepositoryPath = $repositoryPath
        ApplicationPath = $applicationPath
        MarkerPath = Join-Path $applicationPath '.oep-install-complete'
        Ports = @(7860, 8010, 8011, 8012, 8020, 9000)
    }
}

function TestAiTeachingAssistantInstalled {
    param($Configuration)

    if (-not (Test-Path -LiteralPath $Configuration.MarkerPath -PathType Leaf)) { return $false }
    if ((Get-Content -LiteralPath $Configuration.MarkerPath -Raw -ErrorAction SilentlyContinue).Trim() -ne $Configuration.Version) { return $false }

    $requiredPaths = @(
        'setup_windows.ps1',
        'start_ata.ps1',
        'stop_ata.ps1',
        'uninstall_ata.ps1',
        '.env',
        'assistant-react-ui/dist/index.html',
        'edge-ai-libraries/microservices/audio-analyzer/venv/Scripts/python.exe',
        'edge-ai-libraries/microservices/text-to-speech/venv/Scripts/python.exe',
        'voice-enabled-interactions/smart-kiosk-assistant/venv/Scripts/python.exe',
        'voice-enabled-interactions/smart-kiosk-assistant/rag-service/venv/Scripts/python.exe'
    )
    foreach ($relativePath in $requiredPaths) {
        if (-not (Test-Path -LiteralPath (Join-Path $Configuration.ApplicationPath $relativePath) -PathType Leaf)) { return $false }
    }

    return $true
}

function TestAiTeachingAssistantServicesReady {
    $healthUrls = @(
        'http://127.0.0.1:8010/health',
        'http://127.0.0.1:8011/health',
        'http://127.0.0.1:8012/health',
        'http://127.0.0.1:8020/health',
        'http://127.0.0.1:7860/healthz'
    )
    foreach ($healthUrl in $healthUrls) {
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri $healthUrl -TimeoutSec 2 -ErrorAction Stop
            if ($response.StatusCode -ne 200) { return $false }
        }
        catch {
            return $false
        }
    }
    return $true
}

function GetAiTeachingAssistantListenerProcesses {
    $ports = @(GetAiTeachingAssistantConfiguration).Ports
    $processIds = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
        Where-Object { $ports -contains [int]$_.LocalPort } |
        Select-Object -ExpandProperty OwningProcess -Unique)
    $identities = @()
    foreach ($processId in $processIds) {
        if ([int]$processId -le 4) { continue }
        $process = Get-Process -Id $processId -ErrorAction SilentlyContinue
        if ($null -ne $process) {
            $identities += [pscustomobject]@{
                Id = [int]$process.Id
                Started = [long]$process.StartTime.ToUniversalTime().Ticks
            }
        }
    }
    return @($identities)
}

function StopAiTeachingAssistantProcessTree {
    param($Identity)

    if ($null -eq $Identity -or [int]$Identity.Id -le 4) { return }
    $process = Get-Process -Id ([int]$Identity.Id) -ErrorAction SilentlyContinue
    if ($null -eq $process) { return }
    try {
        if ($process.StartTime.ToUniversalTime().Ticks -ne [long]$Identity.Started) { return }
    }
    catch { return }

    $taskkill = Join-Path $env:SystemRoot 'System32/taskkill.exe'
    & $taskkill /PID ([int]$Identity.Id) /T /F *> $null
}

function Windows90ProfileAiTeachingAssistant {
    param(
        [string]$ActName,
        [string[]]$Arguments
    )

    Write-Output @('git', 'python3', 'ffmpeg', 'nodejs')
}

function Windows90InstallAiTeachingAssistant {
    param([string[]]$Arguments)

    $configuration = GetAiTeachingAssistantConfiguration
    $reinstall = EnsureParseReinstall -Arguments $Arguments
    if ((TestAiTeachingAssistantInstalled -Configuration $configuration) -and -not $reinstall) {
        Write-Output 'AI Teaching Assistant is already installed. Skipping...'
        return
    }

    EnsureRamSize -MinimumGigabytes 16 | Out-Null
    EnsureDiskSpace -Drive $configuration.Workspace -MinimumGigabytes 50 | Out-Null
    if ($reinstall) { Windows90StopAiTeachingAssistant -Arguments $Arguments }
    EnsureContainerNamespace -Operation install -Name 'ai_teaching_assistant' -Resources @($configuration.Ports | ForEach-Object { 'port:{0}' -f $_ }) | Out-Null

    if (Test-Path -LiteralPath $configuration.RepositoryPath) {
        if (-not (Test-Path -LiteralPath (Join-Path $configuration.RepositoryPath '.git'))) {
            throw ('Refusing to overwrite an existing non-Git path: {0}' -f $configuration.RepositoryPath)
        }
    }
    else {
        EnsureGitClone -Repository $configuration.Repository -Destination $configuration.RepositoryPath -Branch $configuration.Version -SparsePaths @('ai-teaching-assistant') | Out-Null
    }

    $setupScript = Join-Path $configuration.ApplicationPath 'setup_windows.ps1'
    if (-not (Test-Path -LiteralPath $setupScript -PathType Leaf)) {
        throw ('AI Teaching Assistant setup script not found: {0}' -f $setupScript)
    }
    Remove-Item -LiteralPath $configuration.MarkerPath -Force -ErrorAction SilentlyContinue
    Write-Output ('@@STEP Setting up AI Teaching Assistant {0}' -f $configuration.Version)
    Push-Location $configuration.ApplicationPath
    try {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $setupScript -Silent
        if ($LASTEXITCODE -ne 0) {
            throw ('AI Teaching Assistant setup failed with exit code {0}.' -f $LASTEXITCODE)
        }
    }
    finally {
        Pop-Location
    }

    if (-not (TestAiTeachingAssistantInstalled -Configuration $configuration)) {
        throw 'AI Teaching Assistant setup completed without producing all required services, UI assets, and environments.'
    }
    Set-Content -LiteralPath $configuration.MarkerPath -Value $configuration.Version -NoNewline -ErrorAction Stop
    EnsureProp -Operation Set -Key 'installed/ai_teaching_assistant/owned' -Value 'true'
    Write-Output '@@STEP 100 AI Teaching Assistant setup complete'
}

function Windows90StartAiTeachingAssistant {
    param([string[]]$Arguments)

    $configuration = GetAiTeachingAssistantConfiguration
    if (-not (TestAiTeachingAssistantInstalled -Configuration $configuration)) {
        throw 'Install AI Teaching Assistant before starting it.'
    }
    if (TestAiTeachingAssistantServicesReady) {
        Write-Output 'AI Teaching Assistant services are already healthy.'
        return
    }

    EnsureContainerNamespace -Operation start -Name 'ai_teaching_assistant' -Resources @($configuration.Ports | ForEach-Object { 'port:{0}' -f $_ }) | Out-Null
    $startScript = Join-Path $configuration.ApplicationPath 'start_ata.ps1'
    $logDirectory = Join-Path $configuration.ApplicationPath '.logs'
    [void](New-Item -ItemType Directory -Path $logDirectory -Force -ErrorAction Stop)
    $logTag = [guid]::NewGuid().ToString('N')
    $stdoutPath = Join-Path $logDirectory ('oep-start-{0}.stdout.log' -f $logTag)
    $stderrPath = Join-Path $logDirectory ('oep-start-{0}.stderr.log' -f $logTag)
    $powershell = (Get-Command powershell.exe -ErrorAction Stop).Source
    $argumentLine = '-NoProfile -ExecutionPolicy Bypass -File "{0}" -Silent -NoBrowser -StartupTimeoutSeconds 600' -f $startScript
    $process = Start-Process -FilePath $powershell -ArgumentList $argumentLine -WorkingDirectory $configuration.ApplicationPath -WindowStyle Hidden -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath -PassThru -ErrorAction Stop
    $state = [pscustomobject]@{
        Id = [int]$process.Id
        Started = [long]$process.StartTime.ToUniversalTime().Ticks
        ListenerProcesses = @()
    }
    EnsureProp -Operation Set -Key 'started/ai_teaching_assistant/process' -Value ($state | ConvertTo-Json -Compress -Depth 4)

    $deadline = (Get-Date).AddSeconds(600)
    try {
        while ((Get-Date) -lt $deadline) {
            if (TestAiTeachingAssistantServicesReady) {
                $state.ListenerProcesses = @(GetAiTeachingAssistantListenerProcesses)
                EnsureProp -Operation Set -Key 'started/ai_teaching_assistant/process' -Value ($state | ConvertTo-Json -Compress -Depth 4)
                Write-Output '@@HIGHLIGHT AI Teaching Assistant is ready at http://127.0.0.1:7860'
                return
            }
            $process.Refresh()
            if ($process.HasExited) {
                $tail = @(Get-Content -LiteralPath $stderrPath -Tail 30 -ErrorAction SilentlyContinue)
                throw ('AI Teaching Assistant launcher exited with code {0}. {1}' -f $process.ExitCode, ($tail -join ' '))
            }
            Start-Sleep -Seconds 2
        }
        throw 'AI Teaching Assistant did not become healthy within 600 seconds.'
    }
    catch {
        Windows90StopAiTeachingAssistant -Arguments $Arguments
        throw
    }
}

function Windows90StopAiTeachingAssistant {
    param([string[]]$Arguments)

    $stateText = EnsureProp -Operation Get -Key 'started/ai_teaching_assistant/process'
    if ([string]::IsNullOrWhiteSpace($stateText)) {
        Write-Output 'No tracked AI Teaching Assistant launcher is running.'
        return
    }
    $state = $stateText | ConvertFrom-Json -ErrorAction Stop
    foreach ($identity in @($state.ListenerProcesses)) {
        StopAiTeachingAssistantProcessTree -Identity $identity
    }
    StopAiTeachingAssistantProcessTree -Identity ([pscustomobject]@{ Id = $state.Id; Started = $state.Started })
    EnsureProp -Operation Remove -Key 'started/ai_teaching_assistant/process'
    EnsureProp -Operation Remove -Key 'started/ai_teaching_assistant/containers'
    Write-Output 'AI Teaching Assistant services stopped. Uploaded course materials were preserved.'
}

function GetAiTeachingAssistantUninstallTargets {
    param($Configuration)

    $serviceDirectories = @(
        'edge-ai-libraries/microservices/audio-analyzer',
        'edge-ai-libraries/microservices/text-to-speech',
        'voice-enabled-interactions/smart-kiosk-assistant/rag-service',
        'voice-enabled-interactions/smart-kiosk-assistant'
    )
    $folders = @('venv', 'models', 'storage', '.cache')
    $targets = @()
    foreach ($serviceDirectory in $serviceDirectories) {
        foreach ($folder in $folders) {
            $path = Join-Path $Configuration.ApplicationPath (Join-Path $serviceDirectory $folder)
            if (Test-Path -LiteralPath $path) { $targets += $path }
        }
    }
    return @($targets)
}

function Windows90RemoveAiTeachingAssistant {
    param([string[]]$Arguments)

    $configuration = GetAiTeachingAssistantConfiguration
    Windows90StopAiTeachingAssistant -Arguments $Arguments
    if ((EnsureProp -Operation Get -Key 'installed/ai_teaching_assistant/owned') -ne 'true') {
        Write-Output 'AI Teaching Assistant was not installed by this module. Leaving it unchanged.'
        return
    }

    $uninstallScript = Join-Path $configuration.ApplicationPath 'uninstall_ata.ps1'
    if (-not (Test-Path -LiteralPath $uninstallScript -PathType Leaf)) {
        throw ('AI Teaching Assistant uninstaller not found: {0}' -f $uninstallScript)
    }
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $uninstallScript
    if ($LASTEXITCODE -ne 0) {
        throw ('AI Teaching Assistant uninstaller failed with exit code {0}.' -f $LASTEXITCODE)
    }
    if ((GetAiTeachingAssistantUninstallTargets -Configuration $configuration).Count -gt 0) {
        Write-Output 'Uninstall was cancelled or incomplete; installation ownership and course data were retained.'
        return
    }

    Remove-Item -LiteralPath $configuration.MarkerPath -Force -ErrorAction SilentlyContinue
    EnsureProp -Operation Remove -Key 'installed/ai_teaching_assistant/owned'
    EnsureProp -Operation Remove -Key 'installed/ai_teaching_assistant/containers'
    Write-Output 'AI Teaching Assistant environments and data were removed after confirmation. The source checkout was preserved.'
}

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function ConfigureDlstreamer {
    param(
        [string[]]$Arguments
    )

    $version = EnsureParseValueOption -Name 'version' -DefaultValue '2026.2.0' -Arguments $Arguments
    $releases = @{
        '2026.2.0' = @{
            Url = 'https://github.com/open-edge-platform/dlstreamer/releases/download/v2026.2.0/dlstreamer-2026.2.0-win64.exe'
            Sha256 = 'b9ac4401682b71f330aa48e73044b768e5d7f4d12ccc096a7f080a88f15118f6'
        }
    }
    if (-not $releases.ContainsKey($version)) {
        throw ('DL Streamer {0} has no verified Windows release asset. Supported versions: {1}' -f $version, (($releases.Keys | Sort-Object) -join ', '))
    }

    return [pscustomobject]@{
        Version = $version
        InstallerUrl = $releases[$version].Url
        InstallerSha256 = $releases[$version].Sha256
        InstallDirectory = Join-Path $env:ProgramFiles 'Intel/dlstreamer'
        OwnershipKey = 'installed/dlstreamer/{0}/owned' -f $version
        ModelRepo = 'https://raw.githubusercontent.com/dlstreamer/pipeline-zoo-models/ee73878abc6fb6d864e59a5cd80016de4fc1d194'
        ObjectDetectionModel = 'yolov5m-640_INT8/FP16-INT8/yolov5m-640_INT8'
        ObjectDetectionModelProc = 'yolov5m-640_INT8/yolo-v5.json'
        ObjectClassificationModel = 'efficientnet-b0_INT8/FP16-INT8/efficientnet-b0'
    }
}

function VerifyDlstreamer {
    param(
        $Package
    )

    $registryPath = 'HKLM:\SOFTWARE\Intel\dlstreamer'
    if (-not (Test-Path -LiteralPath $registryPath)) {
        return $false
    }

    try {
        $installed = Get-ItemProperty -LiteralPath $registryPath -ErrorAction Stop
    }
    catch {
        return $false
    }

    if ([string]$installed.Version -ne $Package.Version) {
        return $false
    }
    if ([string]::IsNullOrWhiteSpace([string]$installed.InstallDir)) {
        return $false
    }

    $Package.InstallDirectory = [string]$installed.InstallDir
    return (Test-Path -LiteralPath (Join-Path $Package.InstallDirectory 'scripts/setup_dls_env.ps1') -PathType Leaf)
}

function TestDlstreamerPipeline {
    param(
        [string[]]$Arguments,
        $Package
    )

    if (-not (EnsureParseOption -Option '--validate' -Arguments $Arguments)) {
        return
    }
    if (-not (VerifyDlstreamer -Package $Package)) {
        throw ('DL Streamer {0} must be installed before validation.' -f $Package.Version)
    }

    $gstreamerRoot = [Environment]::GetEnvironmentVariable('GSTREAMER_1_0_ROOT_MSVC_X86_64', 'Process')
    if ([string]::IsNullOrWhiteSpace($gstreamerRoot)) {
        $gstreamerRoot = [Environment]::GetEnvironmentVariable('GSTREAMER_1_0_ROOT_MSVC_X86_64', 'Machine')
    }
    if ([string]::IsNullOrWhiteSpace($gstreamerRoot)) {
        $gstreamerRoot = [Environment]::GetEnvironmentVariable('GSTREAMER_1_0_ROOT_MSVC_X86_64', 'User')
    }
    if ([string]::IsNullOrWhiteSpace($gstreamerRoot)) {
        $gstreamerRegistryPath = 'HKLM:\SOFTWARE\GStreamer1.0\x86_64'
        if (Test-Path -LiteralPath $gstreamerRegistryPath) {
            $gstreamerRoot = [string](Get-ItemProperty -LiteralPath $gstreamerRegistryPath -Name InstallDir -ErrorAction SilentlyContinue).InstallDir
        }
    }
    if ([string]::IsNullOrWhiteSpace($gstreamerRoot)) {
        throw 'GStreamer MSVC x64 was not found. Reinstall DL Streamer with the GStreamer component enabled.'
    }

    $gstreamerBin = Join-Path $gstreamerRoot 'bin'
    $dlstreamerBin = Join-Path $Package.InstallDirectory 'bin'
    $gstLaunch = Join-Path $gstreamerBin 'gst-launch-1.0.exe'
    if (-not (Test-Path -LiteralPath $gstLaunch -PathType Leaf)) {
        throw ('GStreamer launcher not found: {0}' -f $gstLaunch)
    }

    $env:DLSTREAMER_DIR = $Package.InstallDirectory
    $env:GST_PLUGIN_PATH = $dlstreamerBin
    $env:PATH = (@($dlstreamerBin, $gstreamerBin) + @($env:PATH -split ';' | Where-Object { $_ })) -join ';'

    $workspace = EnsureProjectPath -Name 'dlstreamer'
    $modelsRoot = Join-Path $workspace 'models'
    $objectDetectionModel = $Package.ObjectDetectionModel -replace '/', [System.IO.Path]::DirectorySeparatorChar
    $objectClassificationModel = $Package.ObjectClassificationModel -replace '/', [System.IO.Path]::DirectorySeparatorChar
    $objectDetectionPath = Join-Path $modelsRoot $objectDetectionModel
    $objectDetectionProcPath = '{0}.json' -f $objectDetectionPath
    $objectClassificationPath = Join-Path $modelsRoot $objectClassificationModel
    $objectDetectionPipelinePath = $objectDetectionPath -replace '\\', '/'
    $objectDetectionProcPipelinePath = $objectDetectionProcPath -replace '\\', '/'
    $objectClassificationPipelinePath = $objectClassificationPath -replace '\\', '/'

    $modelFiles = @(
        [pscustomobject]@{ RelativeUrl = 'storage/yolov5m-640_INT8/FP16-INT8/yolov5m-640_INT8.bin'; Destination = '{0}.bin' -f $objectDetectionPath },
        [pscustomobject]@{ RelativeUrl = 'storage/yolov5m-640_INT8/FP16-INT8/yolov5m-640_INT8.xml'; Destination = '{0}.xml' -f $objectDetectionPath },
        [pscustomobject]@{ RelativeUrl = 'storage/yolov5m-640_INT8/yolo-v5.json'; Destination = $objectDetectionProcPath },
        [pscustomobject]@{ RelativeUrl = 'storage/efficientnet-b0_INT8/FP16-INT8/efficientnet-b0.bin'; Destination = '{0}.bin' -f $objectClassificationPath },
        [pscustomobject]@{ RelativeUrl = 'storage/efficientnet-b0_INT8/FP16-INT8/efficientnet-b0.xml'; Destination = '{0}.xml' -f $objectClassificationPath }
    )

    $modelProgress = 10
    foreach ($modelFile in $modelFiles) {
        if (Test-Path -LiteralPath $modelFile.Destination -PathType Leaf) { continue }
        [void](New-Item -ItemType Directory -Path (Split-Path -Parent $modelFile.Destination) -Force)
        Write-Output ('@@STEP {0} Downloading {1}' -f $modelProgress, (Split-Path -Leaf $modelFile.Destination))
        $previousProgressPreference = $ProgressPreference
        try {
            $ProgressPreference = 'SilentlyContinue'
            Invoke-WebRequest -Uri ('{0}/{1}' -f $Package.ModelRepo, $modelFile.RelativeUrl) -OutFile $modelFile.Destination -UseBasicParsing -ErrorAction Stop
        }
        finally {
            $ProgressPreference = $previousProgressPreference
        }
        if (-not (Test-Path -LiteralPath $modelFile.Destination -PathType Leaf) -or ((Get-Item -LiteralPath $modelFile.Destination).Length -eq 0)) {
            throw ('Failed to download DL Streamer validation asset: {0}' -f $modelFile.RelativeUrl)
        }
        $modelProgress = [Math]::Min(40, $modelProgress + 6)
    }

    $devices = New-Object System.Collections.ArrayList
    [void]$devices.Add('CPU')
    if (@(EnsureParseDevice -Pattern 'Intel').Count -gt 0) {
        [void]$devices.Add('GPU')
    }
    if (@(Get-CimInstance -ClassName Win32_PnPEntity -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '\bNPU\b|AI Boost|Neural Processing' }).Count -gt 0) {
        [void]$devices.Add('NPU')
    }

    $validated = New-Object System.Collections.ArrayList
    for ($deviceIndex = 0; $deviceIndex -lt $devices.Count; $deviceIndex++) {
        $device = [string]$devices[$deviceIndex]
        $deviceProgress = 45 + [int][Math]::Floor(50 * $deviceIndex / $devices.Count)
        Write-Output ('@@STEP {0} Validating pipeline on {1}' -f $deviceProgress, $device)
        Write-Output ('Validating DL Streamer detection and classification on {0}...' -f $device)
        $pipelineArguments = @(
            '-e',
            'videotestsrc', 'num-buffers=150', '!',
            'video/x-raw,format=BGRx,width=640,height=640', '!',
            'gvadetect', ('model={0}.xml' -f $objectDetectionPipelinePath), ('model_proc={0}' -f $objectDetectionProcPipelinePath), ('device={0}' -f $device), '!',
            'gvainference', ('model={0}.xml' -f $objectClassificationPipelinePath), ('device={0}' -f $device), '!',
            'gvafpscounter', '!', 'fakesink', 'sync=false'
        )
        $pipelineState = [pscustomobject]@{ SawFps = $false }
        & $gstLaunch @pipelineArguments 2>&1 | ForEach-Object {
            $line = [string]$_
            if ($line -match 'FpsCounter\(last.*sec\): total=') { $pipelineState.SawFps = $true }
            Write-Output $line
        }
        $pipelineExitCode = $LASTEXITCODE
        if (($pipelineExitCode -eq 0) -and $pipelineState.SawFps) {
            [void]$validated.Add(('{0} ok' -f $device))
        }
        else {
            [void]$validated.Add(('{0} failed' -f $device))
        }
    }

    Write-Output ('@@HIGHLIGHT Validation: {0}' -f ($validated -join ' '))
    if (@($validated | Where-Object { $_ -like '* failed' }).Count -gt 0) {
        throw 'DL Streamer pipeline validation failed on one or more devices.'
    }
    Write-Output '@@STEP 100 Validation complete'
}

function Windows75InstallDlstreamer {
    param(
        [string[]]$Arguments
    )

    $package = ConfigureDlstreamer -Arguments $Arguments
    EnsureDiskSpace -MinimumGigabytes 15 | Out-Null
    $wasInstalled = VerifyDlstreamer -Package $package
    $reinstall = EnsureParseReinstall -Arguments $Arguments

    if ($wasInstalled -and -not $reinstall) {
        Write-Output ('DL Streamer {0} is already installed. Skipping...' -f $package.Version)
    }
    else {
        $temporaryDirectory = EnsureTmpdir -Prefix 'dlstreamer' -AllowAdministrators
        try {
            $installerPath = Join-Path $temporaryDirectory ('dlstreamer-{0}-win64.exe' -f $package.Version)
            Write-Output ('@@HIGHLIGHT Installing DL Streamer {0} from the official release' -f $package.Version)
            Write-Output ('@@STEP 10 Downloading DL Streamer {0}' -f $package.Version)
            $previousProgressPreference = $ProgressPreference
            try {
                $ProgressPreference = 'SilentlyContinue'
                Invoke-WebRequest -Uri $package.InstallerUrl -OutFile $installerPath -UseBasicParsing -ErrorAction Stop
            }
            finally {
                $ProgressPreference = $previousProgressPreference
            }
            if (-not (Test-Path -LiteralPath $installerPath -PathType Leaf)) {
                throw 'DL Streamer installer download did not produce a file.'
            }
            $actualHash = (Get-FileHash -LiteralPath $installerPath -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
            if ($actualHash -ne $package.InstallerSha256) {
                throw ('DL Streamer installer SHA-256 mismatch. Expected {0}, got {1}.' -f $package.InstallerSha256, $actualHash)
            }

            Write-Output ('@@STEP 45 Installing DL Streamer {0}' -f $package.Version)
            $installerArguments = @('/S', '/TYPE=Typical', ('/D={0}' -f $package.InstallDirectory))
            EnsureProp -Operation Set -Key $package.OwnershipKey -Value $package.InstallDirectory
            $installerResult = EnsureSudo -FilePath $installerPath -ArgumentList $installerArguments
            foreach ($line in $installerResult.Output) { Write-Output ([string]$line) }
            if ($installerResult.ExitCode -ne 0) {
                throw ('DL Streamer installer failed with exit code {0}.' -f $installerResult.ExitCode)
            }
            Write-Output '@@STEP 85 Verifying DL Streamer installation'
            if (-not (VerifyDlstreamer -Package $package)) {
                throw ('DL Streamer {0} did not register a valid installation.' -f $package.Version)
            }
        }
        finally {
            Remove-Item -LiteralPath $temporaryDirectory -Force -Recurse -ErrorAction SilentlyContinue
        }
        Write-Output ('DL Streamer {0} installed successfully.' -f $package.Version)
    }

    TestDlstreamerPipeline -Arguments $Arguments -Package $package
    if (-not (EnsureParseOption -Option '--validate' -Arguments $Arguments)) {
        Write-Output '@@STEP 100 Installation complete'
    }
    Write-Output ('@@HIGHLIGHT shell env @{0}/scripts/setup_dls_env.ps1' -f $package.InstallDirectory)
    Write-Output ('@@HIGHLIGHT samples @{0}/samples' -f $package.InstallDirectory)
}

function Windows75RemoveDlstreamer {
    param(
        [string[]]$Arguments
    )

    $package = ConfigureDlstreamer -Arguments $Arguments
    $ownedInstallDirectory = EnsureProp -Operation Get -Key $package.OwnershipKey
    if ([string]::IsNullOrWhiteSpace($ownedInstallDirectory)) {
        Write-Output ('DL Streamer {0} was not installed by the OEP installer. Leaving it unchanged.' -f $package.Version)
        return
    }

    $uninstallerPath = Join-Path $ownedInstallDirectory 'Uninstall.exe'
    if (-not (Test-Path -LiteralPath $uninstallerPath -PathType Leaf)) {
        throw ('DL Streamer uninstaller was not found: {0}' -f $uninstallerPath)
    }
    $uninstallerResult = EnsureSudo -FilePath $uninstallerPath -ArgumentList @('/S')
    foreach ($line in $uninstallerResult.Output) { Write-Output ([string]$line) }
    if ($uninstallerResult.ExitCode -ne 0) {
        throw ('DL Streamer uninstaller failed with exit code {0}.' -f $uninstallerResult.ExitCode)
    }
    EnsureProp -Operation Remove -Key $package.OwnershipKey
}

function Windows75SbomDlstreamer {
    param(
        [string[]]$Arguments
    )

    $package = ConfigureDlstreamer -Arguments $Arguments
    EnsureSbomFormat -Key 'component' -Values @('dlstreamer')
    EnsureSbomFormat -Key 'pkg-list' -Values @('dlstreamer-{0}-win64.exe' -f $package.Version)
}

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function Windows99ProfileEdgeBase {
    param(
        [string]$ActName,
        [string[]]$Arguments
    )

    Write-Output @('npu_accel', 'dlstreamer')
}

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function ConfigureNpuAccel {
    param(
        [string[]]$Arguments
    )

    $version = EnsureParseValueOption -Name 'version' -DefaultValue '32.0.100.5600' -Arguments $Arguments
    if ($version -ne '32.0.100.5600') {
        throw ('Intel NPU driver {0} has no verified Windows package. Supported version: 32.0.100.5600.' -f $version)
    }

    return [pscustomobject]@{
        Version = $version
        OwnershipKey = 'installed/npu_accel/owned'
        InstallerUrl = 'https://downloadmirror.intel.com/933079/npu_win_32.0.100.5600.exe'
        InstallerSha512 = 'ae4d0a1823c3de78bca6b048fe44db3afda8be1a73e2d60a0d2a91ebc1646c88b33b4f99a5016fb72cc08aefd516db59980b7b088369b55150a90e30adca6a07'
    }
}

function VerifyNpuAccel {
    param(
        $Package
    )

    $drivers = @(Get-CimInstance -ClassName Win32_PnPSignedDriver -ErrorAction Stop | Where-Object {
        ($_.Manufacturer -match 'Intel') -and
        ($_.DeviceName -match '\bNPU\b|Neural Processing|AI Boost|\bVPU\b')
    })
    foreach ($driver in $drivers) {
        $installedVersion = $null
        if ([version]::TryParse([string]$driver.DriverVersion, [ref]$installedVersion) -and
            ($installedVersion -ge [version]$Package.Version) -and $driver.IsSigned) {
            return $true
        }
    }
    return $false
}

function Windows40InstallNpuAccel {
    param(
        [string[]]$Arguments
    )

    $package = ConfigureNpuAccel -Arguments $Arguments
    if ((VerifyNpuAccel -Package $package) -and -not (EnsureParseReinstall -Arguments $Arguments)) {
        Write-Output ('Intel NPU driver {0} or newer is already installed. Skipping...' -f $package.Version)
        return
    }

    EnsureDiskSpace -MinimumGigabytes 2 | Out-Null
    $temporaryDirectory = EnsureTmpdir -Prefix 'npu_accel' -AllowAdministrators
    try {
        $installerPath = Join-Path $temporaryDirectory ('npu_win_{0}.exe' -f $package.Version)
        Write-Output ('@@STEP 10 Downloading Intel NPU driver {0}' -f $package.Version)
        $previousProgressPreference = $ProgressPreference
        try {
            $ProgressPreference = 'SilentlyContinue'
            Invoke-WebRequest -Uri $package.InstallerUrl -OutFile $installerPath -UseBasicParsing -ErrorAction Stop
        }
        finally {
            $ProgressPreference = $previousProgressPreference
        }
        $actualHash = (Get-FileHash -LiteralPath $installerPath -Algorithm SHA512 -ErrorAction Stop).Hash.ToLowerInvariant()
        if ($actualHash -ne $package.InstallerSha512) {
            throw ('Intel NPU driver installer SHA-512 mismatch. Expected {0}, got {1}.' -f $package.InstallerSha512, $actualHash)
        }

        Write-Output ('@@STEP 45 Installing Intel NPU driver {0}' -f $package.Version)
        EnsureProp -Operation Set -Key $package.OwnershipKey -Value 'true'
        $installerResult = EnsureSudo -FilePath $installerPath -ArgumentList @('-s')
        foreach ($line in $installerResult.Output) { Write-Output ([string]$line) }
        if ($installerResult.ExitCode -notin @(0, 3010)) {
            throw ('Intel NPU driver installer failed with exit code {0}.' -f $installerResult.ExitCode)
        }
        if ($installerResult.ExitCode -eq 3010) {
            throw 'Intel NPU driver installation requires a restart. Restart Windows and rerun the install command before continuing with dependent modules.'
        }
        Write-Output '@@STEP 85 Verifying Intel NPU driver installation'
        if (-not (VerifyNpuAccel -Package $package)) {
            throw ('Intel NPU driver {0} or newer was not detected. A supported Intel NPU and a Windows restart may be required. Restart and rerun the install command.' -f $package.Version)
        }
        Write-Output '@@STEP 100 Intel NPU driver installation complete'
    }
    finally {
        Remove-Item -LiteralPath $temporaryDirectory -Force -Recurse -ErrorAction SilentlyContinue
    }
}

function Windows40RemoveNpuAccel {
    param(
        [string[]]$Arguments
    )

    $package = ConfigureNpuAccel -Arguments $Arguments
    if ((EnsureProp -Operation Get -Key $package.OwnershipKey) -ne 'true') {
        Write-Output 'Intel NPU driver was not installed by npu_accel. Leaving it unchanged.'
        return
    }

    $drivers = @(Get-CimInstance -ClassName Win32_PnPSignedDriver -ErrorAction Stop | Where-Object {
        ($_.Manufacturer -match 'Intel') -and
        ($_.DeviceName -match '\bNPU\b|Neural Processing|AI Boost|\bVPU\b') -and
        ($_.DriverVersion -eq $package.Version) -and $_.IsSigned
    })
    $infNames = @($drivers | Select-Object -ExpandProperty InfName -Unique)
    if ($infNames.Count -eq 0) {
        Write-Output ('No owned Intel NPU driver {0} is currently bound to a device. Other driver versions and the ownership marker were left unchanged.' -f $package.Version)
        return
    }
    foreach ($infName in $infNames) {
        if ($infName -notmatch '^oem[0-9]+\.inf$') {
            throw ('Unexpected Intel NPU driver INF name: {0}' -f $infName)
        }
    }
    foreach ($infName in $infNames) {
        $result = EnsureSudo -FilePath (Join-Path $env:SystemRoot 'System32/pnputil.exe') -ArgumentList @('/delete-driver', $infName, '/uninstall')
        foreach ($line in $result.Output) { Write-Output ([string]$line) }
        if ($result.ExitCode -notin @(0, 3010)) {
            throw ('Intel NPU driver removal failed with exit code {0}.' -f $result.ExitCode)
        }
        if ($result.ExitCode -eq 3010) {
            Write-Output '@@HIGHLIGHT Restart Windows to complete Intel NPU driver removal.'
        }
    }
    EnsureProp -Operation Remove -Key $package.OwnershipKey
    Write-Output ('Intel NPU driver {0} removed.' -f $package.Version)
}

function Windows40SbomNpuAccel {
    param(
        [string[]]$Arguments
    )

    $package = ConfigureNpuAccel -Arguments $Arguments
    EnsureSbomFormat -Key 'component' -Values @('npu_accel')
    EnsureSbomFormat -Key 'pkg-list' -Values @('npu_win_{0}.exe' -f $package.Version)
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

    $result = EnsureWinget -ArgumentList @('list', '--id', $Package.Id, '--exact', '--source', 'winget', '--accept-source-agreements', '--disable-interactivity')
    if ($result.ExitCode -ne 0) {
        return $false
    }
    return (($result.Output -join "`n") -match [regex]::Escape($Package.Id))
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
        $wingetArguments = @('install', '--id', $package.Id, '--exact', '--version', $package.WingetVersion, '--scope', 'user', '--source', 'winget', '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
        if ($reinstall) {
            $wingetArguments += '--force'
        }
        Write-Output ('@@STEP 20 Installing OpenVINO {0} with Winget' -f $package.Version)
        if (-not $wasInstalled) {
            EnsureProp -Operation Set -Key $package.OwnershipKey -Value $package.Id
        }
        $result = EnsureWinget -ArgumentList $wingetArguments
        foreach ($line in $result.Output) { Write-Output ([string]$line) }
        $installExitCode = $result.ExitCode
        if ($installExitCode -ne 0) {
            throw ('Winget failed to install OpenVINO {0}.' -f $package.Version)
        }
        Write-Output '@@STEP 60 Verifying OpenVINO installation'
        if (-not (VerifyOpenVino -Package $package)) {
            throw ('Winget completed but OpenVINO {0} was not detected.' -f $package.Version)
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
    $result = EnsureWinget -ArgumentList $wingetArguments
    foreach ($line in $result.Output) {
        if ($null -ne $line) { Write-Output ([string]$line) }
    }
    if ($result.ExitCode -ne 0) {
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

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function ConfigureReboot {
    param([string[]]$Arguments)

    EnsureProp -Operation Set -Key 'installed/reboot/requested' -Value 'true'
    $messages = @()
    $existingMessages = [string](EnsureProp -Operation Get -Key 'installed/reboot/messages')
    if (-not [string]::IsNullOrEmpty($existingMessages)) {
        $messages += @($existingMessages -split "\r?\n" | Where-Object { $_.Length -gt 0 })
    }
    $messages += @($Arguments)
    EnsureProp -Operation Set -Key 'installed/reboot/messages' -Value ($messages -join "`n")
}

function Windows29InstallReboot {
    param([string[]]$Arguments)

    if ((EnsureProp -Operation Get -Key 'installed/reboot/requested') -ne 'true') { return }
    EnsureProp -Operation Remove -Key 'installed/reboot/requested'
    if (@(ActGetResumeCommand).Count -eq 0) { throw 'Nothing to resume? Reboot deferred!' }

    foreach ($line in @(SubcommandSetup -Context $null -Arguments @())) {
        if ($line -is [int]) {
            if ($line -ne 0) { throw 'Installer setup failed. Reboot deferred.' }
        }
        else { Write-Output ([string]$line) }
    }
    $localAppData = $env:LOCALAPPDATA
    if ([string]::IsNullOrWhiteSpace($localAppData)) { $localAppData = Join-Path $env:HOME '.local/share' }
    $installerPath = Join-Path $localAppData 'Programs/openedge-cli/openedge-cli.ps1'
    if (-not (Test-Path -LiteralPath $installerPath -PathType Leaf)) { throw 'Installed CLI was not found. Reboot deferred.' }
    $delaySeconds = 120

    Write-Output '@@ATTENTION @@BR'
    Write-Output '@@ATTENTION @@CENTER SYSTEM REBOOT REQUIRED'
    Write-Output '@@ATTENTION @@BR'

    $existingMessages = [string](EnsureProp -Operation Get -Key 'installed/reboot/messages')
    EnsureProp -Operation Remove -Key 'installed/reboot/messages'
    if (-not [string]::IsNullOrEmpty($existingMessages)) {
        foreach ($message in @($existingMessages -split "\r?\n" | Where-Object { $_.Length -gt 0 })) {
            Write-Output ('@@ATTENTION {0}' -f $message)
        }
    }

    Write-Output ('@@ATTENTION RERUN ''{0} resume'' AFTER SYSTEM IS BACK.' -f $installerName)
    Write-Output '@@ATTENTION @@BR'
    Write-Output ('@@ATTENTION @@CENTER @@UNTIL +{0} Rebooting in %s (cancel: shutdown /a)' -f $delaySeconds)
    Write-Output '@@ATTENTION @@BR'

    Write-Output ('@@HIGHLIGHT RERUN {0} resume' -f $installerName)

    $shutdownPath = Join-Path $env:SystemRoot 'System32/shutdown.exe'
    $result = EnsureSudo -FilePath $shutdownPath -ArgumentList @('/r', '/t', [string]$delaySeconds)
    foreach ($line in $result.Output) { Write-Output ([string]$line) }
    if ($result.ExitCode -ne 0) { throw ('Windows reboot scheduling failed with exit code {0}.' -f $result.ExitCode) }

    $pending = New-Object System.Threading.ManualResetEventSlim($false)
    try { while (-not $pending.Wait(1000)) { } }
    finally { $pending.Dispose() }
}

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function ConfigureSmartClassroom {
    param([string[]]$Arguments)

    $version = EnsureParseValueOption -Name 'version' -DefaultValue '2026.3.0-rc3' -Arguments $Arguments
    if ($version -ne '2026.3.0-rc3') { throw 'No verified Windows Smart Classroom installer is configured for this version. Supported version: 2026.3.0-rc3.' }
    $installDirectory = Join-Path $env:LOCALAPPDATA 'Programs/Smart Classroom'
    return [pscustomobject]@{
        Version = $version
        ApplicationVersion = '2026.3.0'
        InstallerUrl = 'https://github.com/open-edge-platform/education-ai-suite/releases/download/v2026.3.0-rc3/SmartClassroom-2026.3.0-rc3-setup.exe'
        InstallerSha256 = 'ff49a6afb4be547fe57c2aa236839d4240da03aef37760cc18a4884aa31e3695'
        InstallDirectory = $installDirectory
        Executable = Join-Path $installDirectory 'Smart Classroom.exe'
        Uninstaller = Join-Path $installDirectory 'Uninstall Smart Classroom.exe'
    }
}

function VerifySmartClassroom {
    param($Package)

    if (-not (Test-Path -LiteralPath $Package.Executable -PathType Leaf)) { return $false }
    $version = (Get-Item -LiteralPath $Package.Executable -ErrorAction Stop).VersionInfo.ProductVersion
    return ([string]$version -split '\+')[0] -in @($Package.Version, $Package.ApplicationVersion)
}

function GetSmartClassroomProcess {
    $state = EnsureProp -Operation Get -Key 'started/smart_classroom/process'
    if ([string]::IsNullOrWhiteSpace($state)) { return $null }
    $identity = $state | ConvertFrom-Json -ErrorAction Stop
    $processId = [int]$identity.Id
    if ($processId -le 0) { throw 'Invalid saved Smart Classroom process ID.' }
    $process = Get-Process -Id $processId -ErrorAction SilentlyContinue
    if ($null -ne $process -and $process.StartTime.ToUniversalTime().Ticks -eq [long]$identity.Started) {
        return $process
    }
    EnsureProp -Operation Remove -Key 'started/smart_classroom/process'
    return $null
}

function Windows90ProfileSmartClassroom {
    param([string]$ActName, [string[]]$Arguments)

    Write-Output @('edge_base', 'python3', 'ffmpeg')
}

function Windows90InstallSmartClassroom {
    param([string[]]$Arguments)

    $package = ConfigureSmartClassroom -Arguments $Arguments
    $reinstall = EnsureParseReinstall -Arguments $Arguments
    $wasInstalled = Test-Path -LiteralPath $package.Executable -PathType Leaf
    if ((VerifySmartClassroom -Package $package) -and -not $reinstall) {
        Write-Output 'Smart Classroom is installed.'
    }
    else {
        if ($null -ne (GetSmartClassroomProcess)) { throw 'Stop Smart Classroom before installing or reinstalling it.' }
        EnsureDiskSpace -Drive $package.InstallDirectory -MinimumGigabytes 50 | Out-Null
        EnsureRamSize -MinimumGigabytes 30 | Out-Null
        $temporaryDirectory = EnsureTmpdir -Prefix 'smart_classroom'
        try {
            $installerPath = Join-Path $temporaryDirectory ('SmartClassroom-{0}-setup.exe' -f $package.Version)
            Write-Output ('@@STEP 10 Downloading Smart Classroom {0}' -f $package.Version)
            $previousProgressPreference = $ProgressPreference
            try {
                $ProgressPreference = 'SilentlyContinue'
                Invoke-WebRequest -Uri $package.InstallerUrl -OutFile $installerPath -UseBasicParsing -ErrorAction Stop
            }
            finally { $ProgressPreference = $previousProgressPreference }
            $actualHash = (Get-FileHash -LiteralPath $installerPath -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
            if ($actualHash -ne $package.InstallerSha256) { throw 'Smart Classroom installer SHA-256 mismatch.' }
            Write-Output '@@STEP 45 Installing Smart Classroom for the current user'
            if (-not $wasInstalled) { EnsureProp -Operation Set -Key 'installed/smart_classroom/owned' -Value 'true' }
            $result = Start-Process -FilePath $installerPath -ArgumentList @('/S', '/currentuser') -Wait -PassThru -ErrorAction Stop
            if ($result.ExitCode -ne 0) { throw ('Smart Classroom installer failed with exit code {0}.' -f $result.ExitCode) }
            if (-not (VerifySmartClassroom -Package $package)) { throw 'Smart Classroom installation verification failed.' }
        }
        finally { Remove-Item -LiteralPath $temporaryDirectory -Force -Recurse -ErrorAction SilentlyContinue }
        Write-Output '@@STEP 100 Smart Classroom installation complete'
    }
    Write-Output '@@HIGHLIGHT First launch prepares the Python environment and models. Complete any remaining actions in the app Setup screen.'
    Write-Output '@@HIGHLIGHT start smart_classroom'
}

function Windows90StartSmartClassroom {
    param([string[]]$Arguments)

    $package = ConfigureSmartClassroom -Arguments $Arguments
    if ($null -ne (GetSmartClassroomProcess)) { Write-Output 'Smart Classroom is already running.'; return }
    if (-not (VerifySmartClassroom -Package $package)) {
        throw 'Install Smart Classroom before starting it.'
    }
    Write-Output '@@STEP Starting Smart Classroom desktop and backend services'
    $process = Start-Process -FilePath $package.Executable -WorkingDirectory $package.InstallDirectory -PassThru -ErrorAction Stop
    $identity = @{ Id = $process.Id; Started = $process.StartTime.ToUniversalTime().Ticks } | ConvertTo-Json -Compress
    EnsureProp -Operation Set -Key 'started/smart_classroom/process' -Value $identity
    Write-Output '@@HIGHLIGHT Smart Classroom desktop launched; services are managed by the app.'
    Write-Output '@@HIGHLIGHT stop smart_classroom | remove smart_classroom'
}

function Windows90StopSmartClassroom {
    param([string[]]$Arguments)

    $process = GetSmartClassroomProcess
    if ($null -eq $process) { Write-Output 'Smart Classroom is not running.'; return }
    & (Join-Path $env:SystemRoot 'System32/taskkill.exe') /PID $process.Id /T /F | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'Failed to stop the Smart Classroom process tree.' }
    EnsureProp -Operation Remove -Key 'started/smart_classroom/process'
}

function Windows90RemoveSmartClassroom {
    param([string[]]$Arguments)

    $package = ConfigureSmartClassroom -Arguments $Arguments
    if ((EnsureProp -Operation Get -Key 'installed/smart_classroom/owned') -ne 'true') {
        Write-Output 'Smart Classroom was not installed by this module. Leaving it unchanged.'
        return
    }
    Windows90StopSmartClassroom -Arguments $Arguments
    if (-not (Test-Path -LiteralPath $package.Uninstaller -PathType Leaf)) { throw 'Smart Classroom uninstaller was not found.' }
    $result = Start-Process -FilePath $package.Uninstaller -ArgumentList @('/S', '/currentuser') -Wait -PassThru -ErrorAction Stop
    if ($result.ExitCode -ne 0) { throw ('Smart Classroom uninstaller failed with exit code {0}.' -f $result.ExitCode) }
    if (Test-Path -LiteralPath $package.Executable -PathType Leaf) {
        throw 'Smart Classroom is still installed. Ownership was retained for retry.'
    }
    EnsureProp -Operation Remove -Key 'installed/smart_classroom/owned'
    Write-Output 'Smart Classroom removed. User settings, models, and sessions were preserved.'
}

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function GetFfmpegDirectory {
    $directories = @()
    $command = Get-Command ffmpeg.exe -ErrorAction SilentlyContinue
    if ($null -ne $command) { $directories += Split-Path -Parent $command.Source }
    foreach ($scope in @('User', 'Machine')) {
        $directories += @([Environment]::GetEnvironmentVariable('Path', $scope) -split ';' | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | ForEach-Object { [Environment]::ExpandEnvironmentVariables($_.Trim().Trim('"')) })
    }
    $directories += Join-Path $env:LOCALAPPDATA 'Microsoft/WinGet/Links'
    foreach ($directory in @($directories | Select-Object -Unique)) {
        $valid = $true
        foreach ($tool in @('ffmpeg', 'ffprobe')) {
            $executable = Join-Path $directory ($tool + '.exe')
            if (-not (Test-Path -LiteralPath $executable -PathType Leaf)) { $valid = $false; break }
            $output = @(& $executable -version 2>&1)
            if ($LASTEXITCODE -ne 0 -or ($output -join "`n") -notmatch ('(?m)^{0} version ' -f $tool)) { $valid = $false; break }
        }
        if ($valid) { return $directory }
    }
    return $null
}

function Windows70InstallFfmpeg {
    param([string[]]$Arguments)

    $directory = GetFfmpegDirectory
    $wasInstalled = -not [string]::IsNullOrWhiteSpace($directory)
    if ($wasInstalled -and -not (EnsureParseReinstall -Arguments $Arguments)) {
        Write-Output 'FFmpeg and ffprobe are already installed. Skipping...'
    }
    else {
        if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
            throw 'winget is not available. Install or update Windows App Installer and retry installing ffmpeg.'
        }
        Write-Output '@@HIGHLIGHT Installing FFmpeg 9.1 for the current user'
        $wingetArguments = @('install', '--id', 'Gyan.FFmpeg', '--exact', '--version', '9.1', '--architecture', 'x64', '--scope', 'user', '--source', 'winget', '--silent', '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
        if (EnsureParseReinstall -Arguments $Arguments) { $wingetArguments += '--force' }
        if (-not $wasInstalled) { EnsureProp -Operation Set -Key 'installed/ffmpeg/owned' -Value 'true' }
        $result = EnsureWinget -ArgumentList $wingetArguments
        foreach ($line in $result.Output) { Write-Output ([string]$line) }
        if ($result.ExitCode -ne 0) { throw ('winget failed to install FFmpeg with exit code {0}.' -f $result.ExitCode) }
        $directory = GetFfmpegDirectory
        if ([string]::IsNullOrWhiteSpace($directory)) { throw 'winget completed but FFmpeg and ffprobe were not detected.' }
    }
    $env:Path = (@($directory) + @($env:Path -split ';' | Where-Object { $_ -and $_ -ne $directory })) -join ';'
}

function Windows70RemoveFfmpeg {
    param([string[]]$Arguments)

    if ((EnsureProp -Operation Get -Key 'installed/ffmpeg/owned') -ne 'true') {
        Write-Output 'FFmpeg was not installed by this module. Leaving it unchanged.'
        return
    }
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) { throw 'winget is not available; cannot remove FFmpeg.' }
    $result = EnsureWinget -ArgumentList @('uninstall', '--id', 'Gyan.FFmpeg', '--exact', '--scope', 'user', '--source', 'winget', '--silent', '--accept-source-agreements', '--disable-interactivity')
    foreach ($line in $result.Output) { Write-Output ([string]$line) }
    if ($result.ExitCode -ne 0) { throw ('winget failed to remove FFmpeg with exit code {0}.' -f $result.ExitCode) }
    EnsureProp -Operation Remove -Key 'installed/ffmpeg/owned'
}

function Windows70SbomFfmpeg {
    param([string[]]$Arguments)

    EnsureSbomFormat -Key 'component' -Values @('ffmpeg')
    EnsureSbomFormat -Key 'pkg-list' -Values @('Gyan.FFmpeg')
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
    $wingetArguments = @('install', '--id', 'Git.Git', '--exact', '--scope', 'user', '--source', 'winget', '--silent', '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
    if ($reinstall) {
        $wingetArguments += '--force'
    }
    if (-not $wasInstalled) {
        EnsureProp -Operation Set -Key 'installed/git/owned' -Value 'Git.Git'
    }
    $wingetResult = EnsureWinget -ArgumentList $wingetArguments
    foreach ($line in $wingetResult.Output) { Write-Output ([string]$line) }
    if ($wingetResult.ExitCode -ne 0) {
        throw 'winget failed to install Git.'
    }
    if (-not (Get-Command git.exe -ErrorAction SilentlyContinue)) {
        throw 'Winget completed but Git was not detected.'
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

    $scope = EnsureWingetGetInstalledScope -Id 'Git.Git'
    $wingetResult = EnsureWinget -Elevated:($scope -eq 'machine') -ArgumentList @('uninstall', '--id', 'Git.Git', '--exact', '--scope', $scope, '--source', 'winget', '--accept-source-agreements', '--disable-interactivity')
    foreach ($line in $wingetResult.Output) { Write-Output ([string]$line) }
    if ($wingetResult.ExitCode -ne 0) {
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

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function TestNodejsVersion {
    param([string]$Details)

    if ($Details -notmatch '^(\d+)\.(\d+)\.(\d+) x64$') { return $false }
    $major = [int]$Matches[1]
    $minor = [int]$Matches[2]
    return ($major -eq 20 -and $minor -ge 19) -or ($major -eq 22 -and $minor -ge 12) -or $major -gt 22
}

function GetNodejsInstallation {
    $candidates = @()
    $installation = Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Node.js' -Name InstallPath -ErrorAction SilentlyContinue
    if ($null -ne $installation -and -not [string]::IsNullOrWhiteSpace($installation.InstallPath)) {
        $candidates += Join-Path $installation.InstallPath 'node.exe'
    }
    $command = Get-Command node.exe -ErrorAction SilentlyContinue
    if ($null -ne $command) { $candidates += $command.Source }
    foreach ($executable in @($candidates | Select-Object -Unique)) {
        if (-not (Test-Path -LiteralPath $executable -PathType Leaf)) { continue }
        $details = @(& $executable --print 'process.versions.node + String.fromCharCode(32) + process.arch' 2>&1)
        if ($LASTEXITCODE -ne 0 -or ($details -join '').Trim() -notmatch '^(\d+)\.(\d+)\.(\d+) (x64|ia32|arm64)$') { continue }
        $compatible = TestNodejsVersion -Details ($details -join '').Trim()
        $npmPath = Join-Path (Split-Path -Parent $executable) 'npm.cmd'
        return [pscustomobject]@{
            Executable = $executable
            Compatible = $compatible -and (Test-Path -LiteralPath $npmPath -PathType Leaf)
        }
    }
    return $null
}

function Windows05InstallNodejs {
    param(
        [string[]]$Arguments
    )

    $installation = GetNodejsInstallation
    $wasInstalled = $null -ne $installation
    $reinstall = EnsureParseReinstall -Arguments $Arguments
    if ($wasInstalled -and $installation.Compatible -and -not $reinstall) {
        Write-Output 'Compatible Node.js (64-bit) and npm are already installed. Skipping...'
    }
    else {
        if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
            throw 'winget is not available. Install or update Windows App Installer and retry installing nodejs.'
        }
        Write-Output '@@HIGHLIGHT Installing Node.js LTS 26.14.0 (64-bit) and npm'
        $wingetArguments = @('install', '--id', 'OpenJS.NodeJS.LTS', '--exact', '--version', '26.14.0', '--architecture', 'x64', '--scope', 'machine', '--source', 'winget', '--silent', '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
        if ($reinstall) { $wingetArguments += '--force' }
        if (-not $wasInstalled) {
            EnsureProp -Operation Set -Key 'installed/nodejs/owned' -Value 'true'
        }
        $result = EnsureWinget -Elevated -ArgumentList $wingetArguments
        foreach ($line in $result.Output) { Write-Output ([string]$line) }
        if ($result.ExitCode -ne 0) {
            throw ('winget failed to install Node.js LTS with exit code {0}.' -f $result.ExitCode)
        }
        $installation = GetNodejsInstallation
        if ($null -eq $installation -or -not $installation.Compatible) {
            throw 'winget completed but compatible Node.js (64-bit) and npm were not detected.'
        }
    }
    $nodeDirectory = Split-Path -Parent $installation.Executable
    $env:Path = (@($nodeDirectory) + @($env:Path -split ';' | Where-Object { $_ -and $_ -ne $nodeDirectory })) -join ';'
}

function Windows05RemoveNodejs {
    param(
        [string[]]$Arguments
    )

    if ((EnsureProp -Operation Get -Key 'installed/nodejs/owned') -ne 'true') {
        Write-Output 'Node.js was not installed by nodejs. Leaving it unchanged.'
        return
    }
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw 'winget is not available; cannot remove Node.js installed by nodejs.'
    }
    $result = EnsureWinget -Elevated -ArgumentList @('uninstall', '--id', 'OpenJS.NodeJS.LTS', '--exact', '--scope', 'machine', '--source', 'winget', '--silent', '--accept-source-agreements', '--disable-interactivity')
    foreach ($line in $result.Output) { Write-Output ([string]$line) }
    if ($result.ExitCode -ne 0) {
        throw ('winget failed to remove Node.js LTS with exit code {0}.' -f $result.ExitCode)
    }
    EnsureProp -Operation Remove -Key 'installed/nodejs/owned'
}

function Windows05SbomNodejs {
    param(
        [string[]]$Arguments
    )

    EnsureSbomFormat -Key 'component' -Values @('nodejs')
    EnsureSbomFormat -Key 'pkg-list' -Values @('OpenJS.NodeJS.LTS')
}

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function GetPython3Executable {
    foreach ($registryRoot in @('HKCU:', 'HKLM:')) {
        $registryPath = '{0}\Software\Python\PythonCore\3.12\InstallPath' -f $registryRoot
        $installation = Get-ItemProperty -LiteralPath $registryPath -Name ExecutablePath -ErrorAction SilentlyContinue
        if ($null -eq $installation) { continue }
        $executable = [string]$installation.ExecutablePath
        if (-not (Test-Path -LiteralPath $executable -PathType Leaf)) { continue }
        $details = @(& $executable -I -c "import struct, sys; print('%d.%d.%d %d' % (*sys.version_info[:3], struct.calcsize('P') * 8))" 2>&1)
        if ($LASTEXITCODE -eq 0 -and ($details -join '').Trim() -match '^3\.12\.\d+ 64$') {
            return $executable
        }
    }
    return $null
}

function Windows05InstallPython3 {
    param(
        [string[]]$Arguments
    )

    $executable = GetPython3Executable
    $wasInstalled = -not [string]::IsNullOrWhiteSpace($executable)
    $reinstall = EnsureParseReinstall -Arguments $Arguments
    if ($wasInstalled -and -not $reinstall) {
        Write-Output 'Python 3.12 (64-bit) is already installed. Skipping...'
    }
    else {
        if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
            throw 'winget is not available. Install or update Windows App Installer and retry installing python3.'
        }
        Write-Output '@@HIGHLIGHT Installing Python 3.12.10 (64-bit)'
        $wingetArguments = @('install', '--id', 'Python.Python.3.12', '--exact', '--version', '3.12.10', '--architecture', 'x64', '--scope', 'user', '--source', 'winget', '--silent', '--override', '/quiet InstallAllUsers=0 Include_launcher=0', '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
        if ($reinstall) { $wingetArguments += '--force' }
        if (-not $wasInstalled) {
            EnsureProp -Operation Set -Key 'installed/python3/owned' -Value 'true'
        }
        $result = EnsureWinget -ArgumentList $wingetArguments
        foreach ($line in $result.Output) { Write-Output ([string]$line) }
        if ($result.ExitCode -ne 0) {
            throw ('winget failed to install Python 3.12.10 with exit code {0}.' -f $result.ExitCode)
        }
        $executable = GetPython3Executable
        if ([string]::IsNullOrWhiteSpace($executable)) {
            throw 'winget completed but Python 3.12 (64-bit) was not detected.'
        }
    }
    $pythonDirectory = Split-Path -Parent $executable
    $entries = @($pythonDirectory, (Join-Path $pythonDirectory 'Scripts'))
    $env:Path = (@($entries) + @($env:Path -split ';' | Where-Object { $_ -and $_ -notin $entries })) -join ';'
}

function Windows05RemovePython3 {
    param(
        [string[]]$Arguments
    )

    if ((EnsureProp -Operation Get -Key 'installed/python3/owned') -ne 'true') {
        Write-Output 'Python 3.12 was not installed by python3. Leaving it unchanged.'
        return
    }
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw 'winget is not available; cannot remove Python installed by python3.'
    }
    $scope = EnsureWingetGetInstalledScope -Id 'Python.Python.3.12'
    $result = EnsureWinget -Elevated:($scope -eq 'machine') -ArgumentList @('uninstall', '--id', 'Python.Python.3.12', '--exact', '--scope', $scope, '--source', 'winget', '--silent', '--accept-source-agreements', '--disable-interactivity')
    foreach ($line in $result.Output) { Write-Output ([string]$line) }
    if ($result.ExitCode -ne 0) {
        throw ('winget failed to remove Python 3.12 with exit code {0}.' -f $result.ExitCode)
    }
    EnsureProp -Operation Remove -Key 'installed/python3/owned'
}

function Windows05SbomPython3 {
    param(
        [string[]]$Arguments
    )

    EnsureSbomFormat -Key 'component' -Values @('python3')
    EnsureSbomFormat -Key 'pkg-list' -Values @('Python.Python.3.12')
}

Set-StrictMode -Version 2.0

function Windows99ProfileComputerVision {
    param(
        [string]$CommandName
    )

    if ($CommandName -ne 'start') {
        Write-Output 'git'
    }
}

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0

function Windows99ProfileEducationAiSuite {
    param(
        [string]$ActName,
        [string[]]$Arguments
    )

    if ($ActName -ne 'start') {
        Write-Output 'smart_classroom'
        Write-Output 'ai_teaching_assistant'
    }
}

$script:__openEdgeCliCompletionOptions = @{'Windows05InstallGit'=@('--reinstall');'Windows05InstallNodejs'=@('--reinstall');'Windows05InstallPython3'=@('--reinstall');'Windows05RemoveGit'=@();'Windows05RemoveNodejs'=@();'Windows05RemovePython3'=@();'Windows29InstallReboot'=@();'Windows40InstallNpuAccel'=@('--reinstall','--version','@value:--version');'Windows40RemoveNpuAccel'=@('--version','@value:--version');'Windows70InstallFfmpeg'=@('--reinstall');'Windows70InstallOpenvino'=@('--reinstall','--version','@value:--version');'Windows70RemoveFfmpeg'=@();'Windows70RemoveOpenvino'=@('--version','@value:--version');'Windows75InstallDlstreamer'=@('--reinstall','--validate','--version','@value:--version');'Windows75RemoveDlstreamer'=@('--version','@value:--version');'Windows90InstallAiTeachingAssistant'=@('--reinstall');'Windows90InstallSmartClassroom'=@('--reinstall','--version','@value:--version');'Windows90RemoveAiTeachingAssistant'=@();'Windows90RemoveSmartClassroom'=@('--version','@value:--version');'Windows90StartAiTeachingAssistant'=@();'Windows90StartSmartClassroom'=@('--version','@value:--version');'Windows90StopAiTeachingAssistant'=@();'Windows90StopSmartClassroom'=@()}
$script:__openEdgeCliWindowsSkillBase64 = 'LS0tCm5hbWU6IG9wZW5lZGdlLWNsaS13aW5kb3dzCmRlc2NyaXB0aW9uOiAiVXNlIG9ubHkgb24gbmF0aXZlIFdpbmRvd3MgdG8gbGlzdCwgaW5zdGFsbCwgc3RhcnQsIHN0b3AsIG9yIHJlbW92ZSBzdXBwb3J0ZWQgT3BlbiBFZGdlIFBsYXRmb3JtIGNvbXBvbmVudHMgd2l0aCB0aGUgV2luZG93cyBvcGVuZWRnZS1jbGkgaW5zdGFsbGVyLCBpbmNsdWRpbmcgT3BlblZJTk8gYW5kIERMIFN0cmVhbWVyLiBGb3IgTGludXggb3IgV1NMLCB1c2UgdGhlIExpbnV4IG9wZW5lZGdlLWNsaSBza2lsbCBpbnN0ZWFkLiIKbGljZW5zZTogQXBhY2hlLTIuMAotLS0KCjwhLS0KU1BEWC1GaWxlQ29weXJpZ2h0VGV4dDogKEMpIDIwMjYgSW50ZWwgQ29ycG9yYXRpb24KU1BEWC1MaWNlbnNlLUlkZW50aWZpZXI6IEFwYWNoZS0yLjAKLS0+CgojIE9wZW4gRWRnZSBQbGF0Zm9ybSBDTEkgSW5zdGFsbGVyIGZvciBXaW5kb3dzCgpVc2UgdGhpcyBza2lsbCBvbmx5IGluIG5hdGl2ZSBXaW5kb3dzIFBvd2VyU2hlbGwuIEZvciBMaW51eCBvciBXU0wsIHVzZSB0aGUKTGludXggYG9wZW5lZGdlLWNsaWAgc2tpbGwgYW5kIGl0cyBpbnN0YWxsZXIgaW5zdGVhZC4KCiMjIFdvcmtmbG93CgoxLiBMb2NhdGUgdGhlIGluc3RhbGxlZCBgb3BlbmVkZ2UtY2xpYCBjb21tYW5kIHdpdGggYEdldC1Db21tYW5kIG9wZW5lZGdlLWNsaWAuCiAgIElmIGl0IGlzIHVuYXZhaWxhYmxlLCBvYnRhaW4gYGZyYW1ld29ya3Mvb2VwLWluc3RhbGxlci1jbGkvcmVuZGVyZWQvb3BlbmVkZ2UtY2xpLnBzMWAKICAgZnJvbSB0aGUgb2ZmaWNpYWwgYG9wZW4tZWRnZS1wbGF0Zm9ybS9lZGdlLWFpLWxpYnJhcmllc2AgcmVwb3NpdG9yeSBvdmVyIEhUVFBTLgogICBVc2UgYSBzcGVjaWZpZWQgcmVsZWFzZSBvciBjb21taXQgd2hlbiByZXF1aXJlZDsgZG8gbm90IGRlc2NyaWJlIHRoZSBkb3dubG9hZAogICBhcyBjcnlwdG9ncmFwaGljYWxseSB2ZXJpZmllZCB1bmxlc3MgYSB0cnVzdGVkIGNoZWNrc3VtIG9yIHNpZ25hdHVyZSB3YXMgY2hlY2tlZC4KICAgUnVuIHRoZSBkb3dubG9hZGVkIHNjcmlwdCB3aXRoIGBzZXR1cGAgdG8gaW5zdGFsbCB0aGUgY29tbWFuZDsgc2V0dXAgdXBkYXRlcwogICB0aGUgdXNlciBQQVRIIGFuZCBQb3dlclNoZWxsIGNvbXBsZXRpb24gcHJvZmlsZXMuIERvIG5vdCBieXBhc3MgZXhlY3V0aW9uCiAgIHBvbGljaWVzIG9yIG9yZ2FuaXphdGlvbmFsIGNvbnRyb2xzLgoyLiBSdW4gYG9wZW5lZGdlLWNsaSBsaXN0YCBhbmQgY2hvb3NlIGFuIGV4YWN0IHN1cHBvcnRlZCBjb21wb25lbnQgb3IgcHJvZmlsZS4KICAgRG8gbm90IGFzc3VtZSBMaW51eCBjb21wb25lbnRzIGFyZSBhdmFpbGFibGUgb24gV2luZG93cy4KMy4gU2hvdyB0aGUgZXhhY3QgY29tbWFuZCBhbmQgc2NvcGUgYmVmb3JlIGEgc3RhdGUtY2hhbmdpbmcgb3BlcmF0aW9uIGFuZCBvYnRhaW4KICAgYXBwcm92YWwgdW5sZXNzIHRoZSB1c2VyIGhhcyBhbHJlYWR5IGV4cGxpY2l0bHkgcmVxdWVzdGVkIHRoYXQgZXhhY3QgYWN0aW9uLgogICBBbHdheXMgZXhwbGFpbiB0aGUgc2NvcGUgYW5kIGdldCBleHBsaWNpdCBjb25maXJtYXRpb24gZm9yIGByZW1vdmUgLS1yZW1vdmUtYWxsYC4KICAgUnVuIGFzIHRoZSBjdXJyZW50IHVzZXI7IGlmIGVsZXZhdGlvbiBpcyByZXF1ZXN0ZWQsIGdldCBhcHByb3ZhbCBiZWZvcmUgcHJvY2VlZGluZy4KNC4gSW5zdGFsbCB3aXRoIGBvcGVuZWRnZS1jbGkgaW5zdGFsbCA8Y29tcG9uZW50PmAgYW5kIHBhc3MgY29tcG9uZW50LXNwZWNpZmljCiAgIG9wdGlvbnMgYWZ0ZXIgYC0tPGNvbXBvbmVudD5gLiBVc2UgYC0tZHJ5LXJ1bmAgdG8gaW5zcGVjdCB0aGUgcGxhbiBmaXJzdC4KNS4gQ2hlY2sgdGhlIGNvbW1hbmQgcmVzdWx0IGFuZCwgd2hlbiBhcHBsaWNhYmxlLCBydW4KICAgYG9wZW5lZGdlLWNsaSBsaXN0IC0tc2JvbSA8Y29tcG9uZW50PmAuIFJlcG9ydCB0aGUgcmVzdWx0IGFuZCByZWxldmFudCBwYXRocy4KCiMjIENvbW1hbmRzCgpgYGBwb3dlcnNoZWxsCm9wZW5lZGdlLWNsaSBsaXN0Cm9wZW5lZGdlLWNsaSBpbnN0YWxsIG9wZW52aW5vIC0tb3BlbnZpbm8gLS12ZXJzaW9uIDIwMjYuMy4wCm9wZW5lZGdlLWNsaSBpbnN0YWxsIGRsc3RyZWFtZXIgLS1kbHN0cmVhbWVyIC0tdmFsaWRhdGUKb3BlbmVkZ2UtY2xpIHN0YXJ0IHNtYXJ0X2NsYXNzcm9vbQpvcGVuZWRnZS1jbGkgc3RvcCBzbWFydF9jbGFzc3Jvb20Kb3BlbmVkZ2UtY2xpIHN0b3AgLS1zdG9wLWFsbApvcGVuZWRnZS1jbGkgcmVtb3ZlIG9wZW52aW5vCmBgYAoKVXNlIGBsaXN0YCBhbmQgdGhlIGNvbXBvbmVudCBkb2N1bWVudGF0aW9uIHRvIHZlcmlmeSBhdmFpbGFibGUgdmVyc2lvbnMgYW5kCm9wdGlvbnMuIFdpbmRvd3MgT3BlblZJTk8gZG9lcyBub3QgcHJvdmlkZSBgLS12YWxpZGF0ZWAgdGhyb3VnaCB0aGlzIGluc3RhbGxlci4KUmVtb3ZhbCBkb2VzIG5vdCBhdXRvbWF0aWNhbGx5IHJlbW92ZSBhIGNvbXBvbmVudCdzIGRlcGVuZGVuY2llcy4gV2luZG93cyBhbHNvCnJlZnVzZXMgdG8gcmVtb3ZlIGEgY29tcG9uZW50IHRoYXQgaXMgc3RpbGwgcmVxdWlyZWQgYnkgaW5zdGFsbGVkIGFwcHM7IGluY2x1ZGUKdGhvc2UgZGVwZW5kZW50IGFwcHMgaW4gdGhlIHNhbWUgYHJlbW92ZWAgY29tbWFuZCwgb3IgdXNlIGAtLXJlbW92ZS1hbGxgIG9ubHkKYWZ0ZXIgZXhwbGFpbmluZyBpdHMgc2NvcGUgYW5kIGdldHRpbmcgZXhwbGljaXQgY29uZmlybWF0aW9uLiBgc3RvcCAtLXN0b3AtYWxsYApzdG9wcyBhbGwgcHJldmlvdXNseSBzdGFydGVkIGNvbXBvbmVudHMuCgojIyBMb2NhdGlvbnMgYW5kIHRyb3VibGVzaG9vdGluZwoKLSBJbnN0YWxsZXIgc3RhdGUgYW5kIGxvZ3M6IGAkZW52OkxPQ0FMQVBQREFUQVxvcGVuLWVkZ2UtcGxhdGZvcm1cb3BlbmVkZ2UtY2xpYC4gICAKLSBDdXJyZW50IGludm9jYXRpb24gbG9nOiBgJGVudjpMT0NBTEFQUERBVEFcb3Blbi1lZGdlLXBsYXRmb3JtXG9wZW5lZGdlLWNsaVxjdXJyZW50LmxvZ3NgLiAgIAotIExhdGVzdCBvcGVyYXRpb24gcmVzdWx0czogYCRlbnY6TE9DQUxBUFBEQVRBXG9wZW4tZWRnZS1wbGF0Zm9ybVxvcGVuZWRnZS1jbGlcc3RhdHVzLmpzb25gLiAgIAotIENvbXBvbmVudCB3b3Jrc3BhY2VzOiBgJGVudjpMT0NBTEFQUERBVEFcb3Blbi1lZGdlLXBsYXRmb3JtXDxjb21wb25lbnQ+YC4gICAKLSBJbnN0YWxsZWQgQ0xJOiBgJGVudjpMT0NBTEFQUERBVEFcUHJvZ3JhbXNcb3BlbmVkZ2UtY2xpYC4gICAKICBEbyBub3QgcmV0cnkgd2l0aCBhZGRpdGlvbmFsIGZsYWdzIHdpdGhvdXQgYXBwcm92YWwuCi0gRG8gbm90IGJ5cGFzcyBQb3dlclNoZWxsIGV4ZWN1dGlvbiBwb2xpY2llcyBvciBvcmdhbml6YXRpb25hbCBjb250cm9scy4KClNlZSB0aGUgY29tcG9uZW50IFJFQURNRSBmb3IgY3VycmVudCByZXF1aXJlbWVudHMgYW5kIHN1cHBvcnRlZCBvcHRpb25zLiAgCg=='
$script:__openEdgeCliSourceFunctionNames = @('ActClearResumeCommand','ActExpandModules','ActExtractArgs','ActExtractModules','ActFindDeps','ActGet','ActGetExplicitNames','ActGetInstalledParents','ActGetResumeCommand','ActGetSavedModules','ActGetStateNames','ActHelper','ActLevenshtein','ActLoggerRestoreEnvironment','ActLoggerShowInterrupted','ActReadStateArray','ActReportUnknownModule','ActResolveArgs','ActSaveResumeCommand','ActSequentialLogs','ActSuggestModules','ActValidateModules','ActWriteStateArray','ConfigureDlstreamer','ConfigureNpuAccel','ConfigureOpenVino','ConfigureReboot','ConfigureSmartClassroom','ConvertFrom-ActFunctionSuffix','ConvertToCompletionOptionsLiteral','EnsureColumns','EnsureContainerNamespace','EnsureDiskSize','EnsureGitClone','EnsureHfToken','EnsureIp','EnsureParseDevice','EnsureParseModuleOptions','EnsureParseOption','EnsureParseReinstall','EnsureParseValueOption','EnsureProjectPath','EnsureProp','EnsureRamSize','EnsureSbomFormat','EnsureSudo','EnsureSudoClearSessionInfo','EnsureSudoGetLaunchSpec','EnsureSudoGetRelayEncodedCommand','EnsureSudoGetSessionInfo','EnsureSudoInvokeLocked','EnsureSudoReceiveRelayLines','EnsureSudoResolveCommandPath','EnsureSudoSetSessionInfo','EnsureSudoStartSession','EnsureSudoStopSession','EnsureSudoTestPathWithinDirectory','EnsureSudoTestSessionAlive','EnsureSudoWaitResponse','EnsureTmpdir','EnsureTmpfile','EnsureTmpSetAccess','EnsureTrap','EnsureWinget','EnsureWingetGetInstalledScope','EnsureWingetRefreshPath','Get-AvailableSubcommands','Get-CurrentScriptPath','Get-EntryPointArguments','Get-FinalizedInstallerFunctionNames','Get-InstallerRoot','Get-InstallerSourceScriptBlock','Get-SubcommandSpecs','GetAiTeachingAssistantConfiguration','GetAiTeachingAssistantListenerProcesses','GetAiTeachingAssistantUninstallTargets','GetFfmpegDirectory','GetNodejsInstallation','GetPython3Executable','GetSmartClassroomProcess','InitializeActLoggerState','InitializeActProgressWindow','InitializeDashboardHeartbeat','InstallPowerShellCompletionProfile','Invoke-InstallerCommand','main','NewActProgressSnapshot','RemoveInstallerDirectory','Show-MainHelp','StartActProgressWindow','StopAiTeachingAssistantProcessTree','SubcommandInstall','SubcommandList','SubcommandRemove','SubcommandResume','SubcommandSetup','SubcommandStart','SubcommandStop','TestAiTeachingAssistantInstalled','TestAiTeachingAssistantServicesReady','TestDlstreamerPipeline','TestNodejsVersion','UpdateActProgressWindow','VerifyDlstreamer','VerifyNpuAccel','VerifyOpenVino','VerifySmartClassroom','Windows05InstallGit','Windows05InstallNodejs','Windows05InstallPython3','Windows05RemoveGit','Windows05RemoveNodejs','Windows05RemovePython3','Windows05SbomGit','Windows05SbomNodejs','Windows05SbomPython3','Windows29InstallReboot','Windows40InstallNpuAccel','Windows40RemoveNpuAccel','Windows40SbomNpuAccel','Windows70InstallFfmpeg','Windows70InstallOpenvino','Windows70RemoveFfmpeg','Windows70RemoveOpenvino','Windows70SbomFfmpeg','Windows70SbomOpenvino','Windows75InstallDlstreamer','Windows75RemoveDlstreamer','Windows75SbomDlstreamer','Windows90InstallAiTeachingAssistant','Windows90InstallSmartClassroom','Windows90ProfileAiTeachingAssistant','Windows90ProfileSmartClassroom','Windows90RemoveAiTeachingAssistant','Windows90RemoveSmartClassroom','Windows90StartAiTeachingAssistant','Windows90StartSmartClassroom','Windows90StopAiTeachingAssistant','Windows90StopSmartClassroom','Windows99ProfileComputerVision','Windows99ProfileEdgeBase','Windows99ProfileEducationAiSuite')
$__openEdgeCliInvocationPath = $null
if ($MyInvocation.MyCommand -and $MyInvocation.MyCommand.PSObject.Properties['Path']) { $__openEdgeCliInvocationPath = $MyInvocation.MyCommand.Path }
$__openEdgeCliEnableImplicitDefaults = [string]::IsNullOrEmpty($__openEdgeCliInvocationPath)
if ($MyInvocation.InvocationName -eq '.') { $__openEdgeCliEnableImplicitDefaults = $false }
$__openEdgeCliRegisteredExitCleanupEvent = $false
$__openEdgeCliExitCleanupEvent = Get-EventSubscriber -SourceIdentifier PowerShell.Exiting -ErrorAction SilentlyContinue | Where-Object { $_.Action -and $_.Action.ToString().Contains('EnsureSudoStopSession') } | Select-Object -First 1
if ($null -eq $__openEdgeCliExitCleanupEvent) {
    $__openEdgeCliExitCleanupEvent = Register-EngineEvent -SourceIdentifier PowerShell.Exiting -SupportEvent -Action { if (Get-Command -Name 'EnsureSudoStopSession' -ErrorAction SilentlyContinue) { EnsureSudoStopSession } }
    $__openEdgeCliRegisteredExitCleanupEvent = $true
}
$__openEdgeCliScriptArgs = @($args)
$__openEdgeCliDefaultInstall = @()
$__openEdgeCliDefaultStart = @()
$__openEdgeCliFinalArgs = @(Get-EntryPointArguments -ScriptArgs $__openEdgeCliScriptArgs -ScriptPath $__openEdgeCliInvocationPath -DefaultInstall $__openEdgeCliDefaultInstall -DefaultStart $__openEdgeCliDefaultStart -EnableImplicitDefaults $__openEdgeCliEnableImplicitDefaults)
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
