# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0
$script:ActLoggerConsoleState = $null
$script:ActLoggerInterrupted = $false

function InitializeDashboardHeartbeat {
    if ($null -ne ('OepCliDashboardHeartbeat' -as [type])) { return }

    $source = @'
using System;
using System.Threading;

public static class OepCliDashboardHeartbeat
{
    private static readonly object Sync = new object();
    private static Timer Heartbeat;
    private static string[] Lines;
    private static ConsoleColor[][] Colors;
    private static int Top;
    private static int Width;
    private static bool Active;

    public static void EnterRender() { Monitor.Enter(Sync); }
    public static void ExitRender() { Monitor.Exit(Sync); }

    public static void UpdateFrame(string[] lines, ConsoleColor[][] colors, int top, int width)
    {
        lock (Sync)
        {
            Lines = lines;
            Colors = colors;
            Top = top;
            Width = width;
            Active = true;
            if (Heartbeat == null)
                Heartbeat = new Timer(Tick, null, 1000, 1000);
            else
                Heartbeat.Change(1000, 1000);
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
            Heartbeat.Change(1000, 1000);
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
        }
    }

    private static void Tick(object state)
    {
        lock (Sync)
        {
            if (!Active || Lines == null || Colors == null || Console.IsOutputRedirected) return;
            try
            {
                int height = Math.Min(Lines.Length, Console.WindowHeight - Top - 1);
                int width = Math.Min(Width, Console.WindowWidth - 1);
                if (height <= 0 || width <= 0) return;

                ConsoleColor oldForeground = Console.ForegroundColor;
                for (int row = 0; row < height; row++)
                {
                    string line = Lines[row] ?? String.Empty;
                    if (line.Length < width) line = line.PadRight(width);
                    else if (line.Length > width) line = line.Substring(0, width);

                    int column = 0;
                    while (column < width)
                    {
                        ConsoleColor color = Colors[row][column];
                        int end = column + 1;
                        while (end < width && Colors[row][end] == color) end++;
                        Console.SetCursorPosition(column, Top + row);
                        Console.ForegroundColor = color;
                        Console.Write(line.Substring(column, end - column));
                        column = end;
                    }
                }
                Console.ForegroundColor = oldForeground;
                Console.SetCursorPosition(0, Math.Min(Top + height, Console.WindowHeight - 1));
            }
            catch { }
        }
    }
}
'@
    Add-Type -TypeDefinition $source -ErrorAction Stop | Out-Null
}

function ActLoggerRestoreEnvironment {
    param(
        $TerminalState
    )

    if ($null -eq $TerminalState) { return }
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_DASHBOARD_ACTIVE', $TerminalState.PreviousDashboardActive, 'Process')
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_LOG_FILE', $TerminalState.PreviousDashboardLogFile, 'Process')
}

function ActLoggerShowInterrupted {
    [CmdletBinding()]
    param(
        [string]$ProjectPath
    )

    $terminalState = $script:ActLoggerConsoleState
    if ($null -ne ('OepCliDashboardHeartbeat' -as [type])) {
        [OepCliDashboardHeartbeat]::Stop()
    }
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
        ActLoggerRestoreEnvironment -TerminalState $terminalState
    }
    $script:ActLoggerWriteLine = $null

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
        $script:ActLoggerWriteLine = {
            param([string]$Line)
            $logStreamWriter.WriteLine($Line)
            if ($null -ne $relayStreamWriter) { $relayStreamWriter.WriteLine($Line) }
        }.GetNewClosure()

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
        $renderState = [pscustomobject]@{ Frame = 0; Height = 0; Width = 0; LastFrame = @() }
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
        if ($isInteractive) {
            [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_DASHBOARD_ACTIVE', '1', 'Process')
            [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_LOG_FILE', $logFile, 'Process')
        }
        $script:ActLoggerConsoleState = [pscustomobject]@{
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
            InitializeDashboardHeartbeat
            [OepCliDashboardHeartbeat]::EnterRender()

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
                $forceFullRender = ($renderState.Width -ne $uiWidth) -or ($renderState.LastFrame.Count -eq 0)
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

                    Write-DashboardAt -Row $rowIndex -Column 0 -Width $uiWidth -Text $frameRow.Text -Foreground $frameRow.Foreground
                    foreach ($segment in $frameRow.Segments) {
                        Write-DashboardAt -Row $rowIndex -Column $segment.Column -Width $segment.Text.Length -Text $segment.Text -Foreground $segment.Foreground -NoPad
                    }
                }
                $renderState.LastFrame = @($newFrame)
                $renderState.Width = $uiWidth

                $timerLines = New-Object System.Collections.ArrayList
                $timerColors = New-Object System.Collections.ArrayList
                foreach ($frameRow in $frameRows) {
                    $lineChars = [char[]](([string]$frameRow.Text).PadRight($uiWidth).Substring(0, $uiWidth))
                    $rowColors = New-Object 'ConsoleColor[]' $uiWidth
                    for ($column = 0; $column -lt $uiWidth; $column++) {
                        $rowColors[$column] = $frameRow.Foreground
                    }
                    foreach ($segment in $frameRow.Segments) {
                        for ($offset = 0; $offset -lt $segment.Text.Length; $offset++) {
                            $column = $segment.Column + $offset
                            if (($column -ge 0) -and ($column -lt $uiWidth)) {
                                $lineChars[$column] = $segment.Text[$offset]
                                $rowColors[$column] = $segment.Foreground
                            }
                        }
                    }
                    [void]$timerLines.Add((-join $lineChars))
                    [void]$timerColors.Add($rowColors)
                }
                [OepCliDashboardHeartbeat]::UpdateFrame(
                    [string[]]$timerLines.ToArray(),
                    [ConsoleColor[][]]$timerColors.ToArray(),
                    $dashboardTop,
                    $uiWidth
                )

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
            finally {
                [OepCliDashboardHeartbeat]::ExitRender()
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
            if ($null -ne ('OepCliDashboardHeartbeat' -as [type])) {
                [OepCliDashboardHeartbeat]::Stop()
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
            if ($null -ne $relayStreamWriter) { $relayStreamWriter.Dispose() }
            if ($null -ne $relayFileStream) { $relayFileStream.Dispose() }
        }
    }
}
