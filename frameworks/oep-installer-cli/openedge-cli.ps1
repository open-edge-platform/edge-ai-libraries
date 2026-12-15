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

#### COLLECTION OF MODULES ####

function GetBootstrapCompletionModuleOptions {
    param([string[]]$FunctionNames, [hashtable]$FunctionAsts)

    $queue = New-Object System.Collections.ArrayList
    foreach ($functionName in $FunctionNames) { [void]$queue.Add($functionName) }
    $seen = @{}
    $options = @{}
    for ($index = 0; $index -lt $queue.Count; $index++) {
        $functionName = [string]$queue[$index]
        if ($seen.ContainsKey($functionName)) { continue }
        $seen[$functionName] = $true
        if (-not $FunctionAsts.ContainsKey($functionName)) { continue }
        $calls = @($FunctionAsts[$functionName].FindAll({ param($node) $node -is [System.Management.Automation.Language.CommandAst] }, $true))
        foreach ($call in $calls) {
            $calledName = $call.GetCommandName()
            if ([string]::IsNullOrEmpty($calledName)) { continue }
            if ($calledName -eq 'EnsureParseReinstall') {
                $options['--reinstall'] = $true
            }
            elseif (($calledName -eq 'EnsureParseOption') -or ($calledName -eq 'EnsureParseValueOption')) {
                $parameter = if ($calledName -eq 'EnsureParseOption') { 'Option' } else { 'Name' }
                $elements = @($call.CommandElements)
                for ($elementIndex = 1; $elementIndex -lt ($elements.Count - 1); $elementIndex++) {
                    if (($elements[$elementIndex] -is [System.Management.Automation.Language.CommandParameterAst]) -and
                        ($elements[$elementIndex].ParameterName -eq $parameter) -and
                        ($elements[$elementIndex + 1] -is [System.Management.Automation.Language.StringConstantExpressionAst])) {
                        $value = [string]$elements[$elementIndex + 1].Value
                        $flag = if ($calledName -eq 'EnsureParseValueOption') { '--' + $value } else { $value }
                        if ($flag -match '^--[A-Za-z0-9_-]+$') {
                            $options[$flag] = $true
                            if ($calledName -eq 'EnsureParseValueOption') { $options['@value:' + $flag] = $true }
                        }
                        break
                    }
                }
            }
            elseif (($calledName -notmatch '^(Ensure|Act|Subcommand)') -and $FunctionAsts.ContainsKey($calledName)) {
                [void]$queue.Add($calledName)
            }
        }
    }
    return @($options.Keys | Sort-Object)
}

function Get-RenderedCommonPaths {
    param(
        [string]$ScriptPath
    )

    $root = Get-InstallerRoot -ScriptPath $ScriptPath
    $resolvedPaths = New-Object System.Collections.ArrayList
    $commonRoot = Join-Path $root 'common/windows'
    if (Test-Path $commonRoot) {
        foreach ($item in @(Get-ChildItem -Path $commonRoot -Filter '*.ps1' -File -ErrorAction SilentlyContinue | Sort-Object Name)) {
            [void]$resolvedPaths.Add($item.FullName)
        }
    }
    $licenseRoot = Join-Path $root 'license/windows'
    if (Test-Path $licenseRoot) {
        foreach ($item in @(Get-ChildItem -Path $licenseRoot -Filter '*.ps1' -File -ErrorAction SilentlyContinue | Sort-Object Name)) {
            [void]$resolvedPaths.Add($item.FullName)
        }
    }

    return @($resolvedPaths)
}

function Get-CommonWindowsHelperPaths {
    param(
        [string]$ScriptPath
    )

    return @(Get-RenderedCommonPaths -ScriptPath $ScriptPath | Where-Object { [System.IO.Path]::GetFileName($_) -ne 'cli_cmds.ps1' })
}

function Get-BootstrapCommonPaths {
    param(
        [string]$ScriptPath
    )

    return @(Get-RenderedCommonPaths -ScriptPath $ScriptPath)
}

function Get-WindowsSourceFiles {
    param(
        [string]$Root,
        [ValidateSet('module', 'profile', 'package')]
        [string]$Kind
    )

    if ($Kind -eq 'package') {
        $directory = Join-Path $Root 'package/windows'
        if (-not (Test-Path -LiteralPath $directory -PathType Container)) { return }
        return @(Get-ChildItem -LiteralPath $directory -File -Force -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notlike '.*' -and -not ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint) } |
            Sort-Object FullName)
    }

    $directory = Join-Path $Root $Kind
    if (-not (Test-Path -LiteralPath $directory -PathType Container)) { return }
    $files = foreach ($component in @(Get-ChildItem -LiteralPath $directory -Directory -Force -ErrorAction SilentlyContinue | Sort-Object FullName)) {
        if ($component.Name -like '.*' -or ($component.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) { continue }
        $source = Get-Item -LiteralPath (Join-Path $component.FullName 'windows') -Force -ErrorAction SilentlyContinue
        if ($null -ne $source -and -not $source.PSIsContainer -and -not ($source.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            $source
        }
    }
    return @($files)
}

function Get-SourceEntrypointPaths {
    param(
        [string]$ScriptPath
    )

    $resolvedPaths = New-Object System.Collections.ArrayList
    foreach ($fullPath in @(Get-CommonWindowsHelperPaths -ScriptPath $ScriptPath)) {
        [void]$resolvedPaths.Add($fullPath)
    }

    $root = Get-InstallerRoot -ScriptPath $ScriptPath
    foreach ($kind in @('module', 'profile', 'package')) {
        foreach ($item in @(Get-WindowsSourceFiles -Root $root -Kind $kind)) {
            [void]$resolvedPaths.Add($item.FullName)
        }
    }

    return @($resolvedPaths)
}

function Assert-FunctionOnlySourceFile {
    param(
        [string]$Path
    )

    $tokens = $null
    $parseErrors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($Path, [ref]$tokens, [ref]$parseErrors)
    if ($parseErrors.Count -gt 0) {
        $parseError = $parseErrors[0]
        throw ("Invalid bootstrap source '{0}' at line {1}: {2}" -f $Path, $parseError.Extent.StartLineNumber, $parseError.Message)
    }
    if ($null -ne $ast.ParamBlock) {
        throw ("Invalid bootstrap source '{0}': script-level param blocks are not allowed." -f $Path)
    }
    if (@($ast.UsingStatements).Count -gt 0) {
        throw ("Invalid bootstrap source '{0}': script-level using statements are not allowed." -f $Path)
    }

    foreach ($block in @($ast.DynamicParamBlock, $ast.BeginBlock, $ast.ProcessBlock, $ast.EndBlock)) {
        if ($null -eq $block) { continue }
        foreach ($statement in $block.Statements) {
            if (($statement -is [System.Management.Automation.Language.FunctionDefinitionAst]) -and
                (-not $statement.IsFilter) -and (-not $statement.IsWorkflow)) {
                continue
            }
            if ($statement -is [System.Management.Automation.Language.PipelineAst]) {
                $pipelineElements = @($statement.PipelineElements)
                if (($pipelineElements.Count -eq 1) -and
                    ($pipelineElements[0] -is [System.Management.Automation.Language.CommandAst]) -and
                    ($pipelineElements[0].GetCommandName() -eq 'Set-StrictMode')) {
                    $commandElements = @($pipelineElements[0].CommandElements)
                    if (($commandElements.Count -eq 3) -and
                        ($commandElements[1] -is [System.Management.Automation.Language.CommandParameterAst]) -and
                        ($commandElements[1].ParameterName -eq 'Version') -and
                        ($commandElements[2] -is [System.Management.Automation.Language.ConstantExpressionAst]) -and
                        ($commandElements[2].Value -eq 2.0)) {
                        continue
                    }
                }
            }
            throw ("Invalid bootstrap source '{0}' at line {1}: top-level {2} statements are not allowed; source files may contain function definitions and Set-StrictMode -Version 2.0 only." -f $Path, $statement.Extent.StartLineNumber, $statement.GetType().Name)
        }
    }
}

function SubcommandBootstrap {
    param(
        $Context,
        [string[]]$Arguments
    )

    $resolvedScriptPath = Get-CurrentScriptPath -PreferredPath $null -FunctionName 'SubcommandBootstrap'
    $root = Get-InstallerRoot -ScriptPath $resolvedScriptPath

    if ($Arguments -contains '--help') {
        Write-Output 'bootstrap options:'
        Write-Output '  --install=<name>       set default installation component|profile.'
        Write-Output '  --start=<name>         set default start component|profile.'
        Write-Output '  --validate             validate dependency installation orders.'
        Write-Output '  --strict               treat unknown dependencies as errors.'
        Write-Output '  --output/-o/--output= specify the installer path to be created.'
        Write-Output '  --dry-run              show the bootstrap plan only.'
        Write-Output ''

        $profiles = @(Get-WindowsSourceFiles -Root $root -Kind 'profile' | ForEach-Object { $_.Directory.Name } | Sort-Object -Unique)
        $modules = @(Get-WindowsSourceFiles -Root $root -Kind 'module' | ForEach-Object { $_.Directory.Name } | Sort-Object -Unique)
        $packages = @(Get-WindowsSourceFiles -Root $root -Kind 'package' | ForEach-Object { $_.Name } | Sort-Object -Unique)

        if ($profiles.Count -gt 0) {
            Write-Output '  list of bootstrap profiles:'
            foreach ($profile in $profiles) {
                Write-Output ('    {0}' -f $profile)
            }
        }

        if ($modules.Count -gt 0) {
            Write-Output '  list of bootstrap components:'
            foreach ($module in $modules) {
                Write-Output ('    {0}' -f $module)
            }
        }
        if ($packages.Count -gt 0) {
            Write-Output '  list of bootstrap packages:'
            foreach ($package in $packages) {
                Write-Output ('    {0}' -f $package)
            }
        }

        if (($profiles.Count + $modules.Count + $packages.Count) -gt 0) {
            Write-Output ''
        }

        return 0
    }

    $sourcePaths = @(Get-SourceEntrypointPaths -ScriptPath $resolvedScriptPath)
    $guardPaths = @((@(Get-BootstrapCommonPaths -ScriptPath $resolvedScriptPath) + $sourcePaths) | Sort-Object -Unique)
    foreach ($sourcePath in $guardPaths) {
        Assert-FunctionOnlySourceFile -Path $sourcePath
    }

    foreach ($sourcePath in $sourcePaths) {
        if ([string]::IsNullOrEmpty([System.IO.Path]::GetExtension($sourcePath))) {
            . (Get-InstallerSourceScriptBlock -SourcePath $sourcePath)
        }
        else {
            . $sourcePath
        }
    }
    $Context = ActGet -Operation 'init'

    $installModules = New-Object System.Collections.ArrayList
    $startModules = New-Object System.Collections.ArrayList
    $selectedModules = New-Object System.Collections.ArrayList
    $renderedPath = ''
    $dryRun = $false
    $validate = $false
    $strict = $false

    for ($index = 0; $index -lt $Arguments.Count; $index++) {
        $value = $Arguments[$index]
        if ($value -like '--install=*') {
            [void]$installModules.Add($value.Substring(10))
            continue
        }
        if ($value -like '--start=*') {
            [void]$startModules.Add($value.Substring(8))
            continue
        }
        if ($value -eq '--output' -or $value -eq '-o') {
            if (($index + 1) -ge $Arguments.Count) {
                [Console]::Error.WriteLine('Missing value for {0}' -f $value)
                return 3
            }
            $index++
            $renderedPath = $Arguments[$index]
            continue
        }
        if ($value -like '--output=*') {
            $renderedPath = $value.Substring(9)
            continue
        }
        if ($value -eq '--dry-run') {
            $dryRun = $true
            continue
        }
        if ($value -eq '--validate') {
            $validate = $true
            continue
        }
        if ($value -eq '--strict') {
            $strict = $true
            continue
        }
        if ($value.StartsWith('-')) {
            [Console]::Error.WriteLine('Unknown bootstrap option: {0}' -f $value)
            return 3
        }
        $parts = [string]$value -split '[/\\]'
        [void]$selectedModules.Add($parts[-1])
    }

    if ($selectedModules.Count -eq 0) {
        $profileNames = @{}
        foreach ($item in @(Get-WindowsSourceFiles -Root $root -Kind 'profile')) {
            $profileNames[$item.Directory.Name] = $true
            [void]$selectedModules.Add($item.Directory.Name)
        }
        foreach ($item in @(Get-WindowsSourceFiles -Root $root -Kind 'module')) {
            if (-not $profileNames.ContainsKey($item.Directory.Name)) {
                [void]$selectedModules.Add($item.Directory.Name)
            }
        }
        foreach ($item in @(Get-WindowsSourceFiles -Root $root -Kind 'package')) {
            if (-not $profileNames.ContainsKey($item.Name)) {
                [void]$selectedModules.Add($item.Name)
            }
        }
    }

    if ($selectedModules.Count -eq 0) {
        foreach ($name in @($Context.Names)) {
            [void]$selectedModules.Add($name)
        }
    }

    $queue = New-Object System.Collections.ArrayList
    $hasUnknownSelection = $false
    foreach ($name in $selectedModules) {
        [void]$queue.Add($name)
    }

    $seenNames = @{}
    $selectedScripts = @{}
    for ($index = 0; $index -lt $queue.Count; $index++) {
        $name = [string]$queue[$index]
        if ([string]::IsNullOrEmpty($name) -or $seenNames.ContainsKey($name)) {
            continue
        }

        $seenNames[$name] = $true
        $profilePath = Join-Path $root (Join-Path 'profile' (Join-Path $name 'windows')).Replace('\', '/')
        $modulePath = Join-Path $root (Join-Path 'module' (Join-Path $name 'windows')).Replace('\', '/')
        $packagePath = Join-Path $root (Join-Path 'package/windows' $name).Replace('\', '/')

        if (Test-Path $profilePath) {
            $selectedScripts[$profilePath] = $true
            $expandedModules = @(ActExpandModules -Context $Context -ActName 'install' -Modules @($name))
            foreach ($expandedModule in $expandedModules) {
                if (-not $seenNames.ContainsKey($expandedModule)) {
                    [void]$queue.Add($expandedModule)
                }
            }
        }
        elseif (Test-Path $modulePath) {
            $selectedScripts[$modulePath] = $true
        }
        elseif (Test-Path $packagePath -PathType Leaf) {
            $selectedScripts[$packagePath] = $true
        }
        else {
            ActReportUnknownModule -Context $Context -Name $name
            $hasUnknownSelection = $true
        }
    }

    if ($hasUnknownSelection) {
        return 3
    }

    if ($validate) {
        $dependencyGraph = @{}
        $orders = @{}
        $validationQueue = New-Object System.Collections.ArrayList
        foreach ($name in $selectedModules) { [void]$validationQueue.Add([string]$name) }
        for ($queueIndex = 0; $queueIndex -lt $validationQueue.Count; $queueIndex++) {
            $name = [string]$validationQueue[$queueIndex]
            if ($dependencyGraph.ContainsKey($name)) { continue }
            if (-not ($Context.Names -contains $name)) {
                if ($strict) {
                    [Console]::Error.WriteLine('Unknown dependency: {0}' -f $name)
                    return 3
                }
                continue
            }

            $dependencies = @()
            $profileKey = 'profile_' + $name
            if ($Context.Functions.ContainsKey($profileKey)) {
                $profileFunction = [string]$Context.Functions[$profileKey]
                $dependencies = @(& $profileFunction 'install') | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) } | Sort-Object -Unique
            }
            $dependencyGraph[$name] = @($dependencies)
            foreach ($dependency in $dependencies) {
                if (-not $validationQueue.Contains([string]$dependency)) {
                    [void]$validationQueue.Add([string]$dependency)
                }
            }

            $installKey = 'install_' + $name
            if ($Context.Functions.ContainsKey($installKey)) {
                $handlerName = [string]$Context.Functions[$installKey]
                if ($handlerName -match '^Windows(\d+)Install') {
                    $orders[$name] = [int]$Matches[1]
                }
            }
        }

        $hasValidationErrors = $false
        foreach ($name in @($dependencyGraph.Keys | Sort-Object)) {
            foreach ($dependency in @($dependencyGraph[$name])) {
                if (-not $dependencyGraph.ContainsKey($dependency)) {
                    if ($strict) {
                        [Console]::Error.WriteLine('{0}: unknown dependency ''{1}''' -f $name, $dependency)
                        $hasValidationErrors = $true
                    }
                    continue
                }
                if (($orders.ContainsKey($name)) -and ($orders.ContainsKey($dependency)) -and ($dependency -ne 'reboot') -and ($orders[$dependency] -ne 99) -and ($orders[$dependency] -ge $orders[$name])) {
                    [Console]::Error.WriteLine('{0} ({1}) depends on {2} ({3}) which installs later' -f $name, $orders[$name], $dependency, $orders[$dependency])
                    $hasValidationErrors = $true
                }
            }
        }

        $resolvedNodes = @{}
        while ($resolvedNodes.Count -lt $dependencyGraph.Count) {
            $progress = $false
            foreach ($name in @($dependencyGraph.Keys | Sort-Object)) {
                if ($resolvedNodes.ContainsKey($name)) { continue }
                $dependenciesResolved = $true
                foreach ($dependency in @($dependencyGraph[$name])) {
                    if ($dependencyGraph.ContainsKey($dependency) -and (-not $resolvedNodes.ContainsKey($dependency))) {
                        $dependenciesResolved = $false
                        break
                    }
                }
                if ($dependenciesResolved) {
                    $resolvedNodes[$name] = $true
                    $progress = $true
                }
            }
            if (-not $progress) {
                [Console]::Error.WriteLine('Dependency cycle detected: {0}' -f ((@($dependencyGraph.Keys | Where-Object { -not $resolvedNodes.ContainsKey($_) } | Sort-Object)) -join ', '))
                $hasValidationErrors = $true
                break
            }
        }

        if ($hasValidationErrors) {
            Write-Output 'Failed'
            return 3
        }
        Write-Output 'Checking component installation orders...'
        Write-Output 'OK'
        return 0
    }

    if ($selectedScripts.Count -eq 0) {
        foreach ($fallbackModule in @($Context.Modules)) {
            $fallbackPath = Join-Path $root (Join-Path 'module' (Join-Path $fallbackModule 'windows')).Replace('\', '/')
            if (Test-Path $fallbackPath) {
                $selectedScripts[$fallbackPath] = $true
            }
            else {
                $fallbackPackagePath = Join-Path $root (Join-Path 'package/windows' $fallbackModule).Replace('\', '/')
                if (Test-Path $fallbackPackagePath -PathType Leaf) {
                    $selectedScripts[$fallbackPackagePath] = $true
                }
            }
        }
    }

    if ($selectedScripts.Count -eq 0) {
        [Console]::Error.WriteLine('No bootstrap component')
        return 3
    }

    $scriptDirectory = Split-Path -Parent $resolvedScriptPath
    if ((-not [string]::IsNullOrEmpty($scriptDirectory)) -and ($scriptDirectory -ne $root)) {
        [Console]::Error.WriteLine('bootstrap is only available from the source entrypoint')
        return 3
    }

    if ([string]::IsNullOrEmpty($renderedPath)) {
        $renderedPath = Join-Path $root 'rendered/openedge-cli.ps1'
    }
    elseif (-not [System.IO.Path]::IsPathRooted($renderedPath)) {
        $renderedPath = Join-Path $root $renderedPath
    }

    $orderedScripts = @($selectedScripts.Keys | Sort-Object)
    $requiresLicenses = $false
    foreach ($scriptFile in $orderedScripts) {
        $relativePath = $scriptFile.Substring($root.Length).TrimStart([char[]]@(92, 47))
        Write-Output ('==== bootstrapping {0} ====' -f $relativePath)
        $tokens = $null
        $parseErrors = $null
        $sourceAst = [System.Management.Automation.Language.Parser]::ParseFile($scriptFile, [ref]$tokens, [ref]$parseErrors)
        foreach ($statement in $sourceAst.EndBlock.Statements) {
            if ($statement -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $statement.Name -match '^Windows\d+License(.+)$') {
                $licenseModule = ConvertFrom-ActFunctionSuffix -Name $Matches[1]
                if ($seenNames.ContainsKey($licenseModule)) { $requiresLicenses = $true; break }
            }
        }
    }

    if ($dryRun) {
        return 0
    }

    $renderedDirectory = Split-Path -Parent $renderedPath
    if (-not (Test-Path $renderedDirectory)) {
        [void](New-Item -ItemType Directory -Path $renderedDirectory -Force)
    }

    $builder = New-Object System.Collections.ArrayList
    $scriptLines = @(Get-Content -LiteralPath $resolvedScriptPath)
    $markerIndex = -1
    for ($lineIndex = 0; $lineIndex -lt $scriptLines.Count; $lineIndex++) {
        if ($scriptLines[$lineIndex] -eq '#### COLLECTION OF MODULES ####') {
            $markerIndex = $lineIndex
            break
        }
    }
    if ($markerIndex -lt 0) {
        throw 'Bootstrap marker not found.'
    }
    foreach ($line in $scriptLines[0..($markerIndex - 1)]) {
        [void]$builder.Add($line)
    }
    [void]$builder.Add('')

    $commonPaths = @(Get-BootstrapCommonPaths -ScriptPath $resolvedScriptPath)
    if (-not $requiresLicenses) {
        $licenseDirectory = [System.IO.Path]::GetFullPath((Join-Path $root 'license/windows'))
        $commonPaths = @($commonPaths | Where-Object { [System.IO.Path]::GetDirectoryName($_) -ne $licenseDirectory })
    }
    foreach ($commonPath in $commonPaths) {
        foreach ($line in @(Get-Content -LiteralPath $commonPath)) {
            [void]$builder.Add($line)
        }
        [void]$builder.Add('')
    }

    foreach ($scriptFile in $orderedScripts) {
        foreach ($line in @(Get-Content -LiteralPath $scriptFile)) {
            [void]$builder.Add($line)
        }
        [void]$builder.Add('')
    }

    $completionFunctionAsts = @{}
    foreach ($sourcePath in @($commonPaths + $orderedScripts)) {
        $sourceTokens = $null
        $sourceErrors = $null
        $sourceAst = [System.Management.Automation.Language.Parser]::ParseFile($sourcePath, [ref]$sourceTokens, [ref]$sourceErrors)
        if ($sourceErrors.Count -gt 0) { throw ('Cannot parse completion source: {0}' -f $sourcePath) }
        foreach ($function in @($sourceAst.EndBlock.Statements | Where-Object { $_ -is [System.Management.Automation.Language.FunctionDefinitionAst] })) {
            $completionFunctionAsts[$function.Name] = $function
        }
    }
    $completionOptions = @{}
    foreach ($functionName in @($completionFunctionAsts.Keys | Where-Object { $_ -match '^Windows\d+(Install|Remove|Start|Stop).+' } | Sort-Object)) {
        $completionOptions[$functionName] = @(GetBootstrapCompletionModuleOptions -FunctionNames @($functionName) -FunctionAsts $completionFunctionAsts)
    }
    $completionEntries = foreach ($functionName in @($completionOptions.Keys | Sort-Object)) {
        $values = @($completionOptions[$functionName] | ForEach-Object { "'" + ([string]$_).Replace("'", "''") + "'" })
        "'" + $functionName.Replace("'", "''") + "'=@(" + ($values -join ',') + ')'
    }
    [void]$builder.Add('$script:__openEdgeCliCompletionOptions = @{' + ($completionEntries -join ';') + '}')
    $skillPath = Join-Path $root '.github/skills/openedge-cli-windows/SKILL.md'
    $skillBase64 = [Convert]::ToBase64String([System.IO.File]::ReadAllBytes($skillPath))
    [void]$builder.Add(('$script:__openEdgeCliWindowsSkillBase64 = ''{0}''' -f $skillBase64))

    $renderTokens = $null
    $renderErrors = $null
    $renderAst = [System.Management.Automation.Language.Parser]::ParseInput(($builder -join "`n"), [ref]$renderTokens, [ref]$renderErrors)
    if ($renderErrors.Count -gt 0) { throw 'Cannot parse rendered installer functions.' }
    $renderFunctionNames = @($renderAst.EndBlock.Statements | Where-Object { $_ -is [System.Management.Automation.Language.FunctionDefinitionAst] } | ForEach-Object { $_.Name } | Sort-Object -Unique)
    $renderFunctionLiterals = @($renderFunctionNames | ForEach-Object { "'" + $_.Replace("'", "''") + "'" })
    [void]$builder.Add('$script:__openEdgeCliSourceFunctionNames = @(' + ($renderFunctionLiterals -join ',') + ')')

    $defaultInstallModules = New-Object System.Collections.ArrayList
    foreach ($moduleName in $installModules) {
        $expandedModules = @(ActExpandModules -Context $Context -ActName 'install' -Modules @($moduleName))
        if ($expandedModules.Count -eq 0) {
            $expandedModules = @($moduleName)
        }
        foreach ($expandedModule in $expandedModules) {
            if (-not $defaultInstallModules.Contains($expandedModule)) {
                [void]$defaultInstallModules.Add($expandedModule)
            }
        }
    }
    $defaultStartModules = New-Object System.Collections.ArrayList
    foreach ($moduleName in $startModules) {
        $expandedModules = @(ActExpandModules -Context $Context -ActName 'start' -Modules @($moduleName))
        if ($expandedModules.Count -eq 0) {
            $expandedModules = @($moduleName)
        }
        foreach ($expandedModule in $expandedModules) {
            if (-not $defaultStartModules.Contains($expandedModule)) {
                [void]$defaultStartModules.Add($expandedModule)
            }
        }
    }

    $defaultInstallLiteral = '@(' + (($defaultInstallModules | ForEach-Object { '''{0}''' -f ($_.Replace("'", "''")) }) -join ', ') + ')'
    $defaultStartLiteral = '@(' + (($defaultStartModules | ForEach-Object { '''{0}''' -f ($_.Replace("'", "''")) }) -join ', ') + ')'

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
    [void]$builder.Add('$__openEdgeCliScriptArgs = @($args)')
    [void]$builder.Add((' $__openEdgeCliDefaultInstall = {0}' -f $defaultInstallLiteral).TrimStart())
    [void]$builder.Add((' $__openEdgeCliDefaultStart = {0}' -f $defaultStartLiteral).TrimStart())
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

    [System.IO.File]::WriteAllLines($renderedPath, [string[]]$builder)
    Write-Output ('Rendered to {0}' -f $renderedPath)
    return 0
}

$__openEdgeCliInvocationPath = $null
if ($MyInvocation.MyCommand -and $MyInvocation.MyCommand.PSObject.Properties['Path']) {
    $__openEdgeCliInvocationPath = $MyInvocation.MyCommand.Path
}
$__openEdgeCliEnableImplicitDefaults = [string]::IsNullOrEmpty($__openEdgeCliInvocationPath)
if ($MyInvocation.InvocationName -eq '.') {
    $__openEdgeCliEnableImplicitDefaults = $false
}
$__openEdgeCliRegisteredExitCleanupEvent = $false
$__openEdgeCliExitCleanupEvent = Get-EventSubscriber -SourceIdentifier PowerShell.Exiting -ErrorAction SilentlyContinue |
    Where-Object { $_.Action -and $_.Action.ToString().Contains('EnsureSudoStopSession') } |
    Select-Object -First 1
if ($null -eq $__openEdgeCliExitCleanupEvent) {
    $__openEdgeCliExitCleanupEvent = Register-EngineEvent -SourceIdentifier PowerShell.Exiting -SupportEvent -Action {
        if (Get-Command -Name 'EnsureSudoStopSession' -ErrorAction SilentlyContinue) {
            EnsureSudoStopSession
        }
    }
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
if (-not [string]::IsNullOrEmpty($__openEdgeCliInvocationPath)) {
    exit $__openEdgeCliExitCode
}
