# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
Set-StrictMode -Version 2.0
$script:ActLoggerConsoleState = $null
$script:ActLoggerInterrupted = $false
$script:ActDashboardHeartbeatType = $null

function InitializeDashboardHeartbeat {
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

    public static void OverlayAttention(Frame frame, string[] lines, long until, int countdown, string format, long now)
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
                int start = left + (boxWidth - length) / 2;
                for (int column = 0; column < length; column++)
                {
                    text[start + column] = Char.IsControl(value[column]) ? ' ' : value[column];
                    frame.Colors[top + row][start + column] = ConsoleColor.Yellow;
                }
            }
            frame.Lines[top + row] = new string(text);
        }
    }

    public static void UpdateAttention(string[] lines, long until, int countdown, string format)
    {
        lock (Sync)
        {
            AttentionLines = lines;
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
                OverlayAttention(frame, AttentionLines, AttentionUntil, AttentionCountdown, AttentionFormat, DateTimeOffset.UtcNow.ToUnixTimeSeconds());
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
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_DASHBOARD_ACTIVE', $TerminalState.PreviousDashboardActive, 'Process')
    [Environment]::SetEnvironmentVariable('OPENEDGE_CLI_LOG_FILE', $TerminalState.PreviousDashboardLogFile, 'Process')
}

function ActLoggerShowInterrupted {
    [CmdletBinding()]
    param(
        [string]$ProjectPath
    )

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
        [string]$CommandLine
    )

    begin {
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
        $script:ActLoggerWriteLine = {
            param([string]$Line)
            $logStreamWriter.WriteLine($Line)
            $currentLogWriter.WriteLine($Line)
            if ($null -ne $relayStreamWriter) { $relayStreamWriter.WriteLine($Line) }
        }.GetNewClosure()

        $statusByComponent = @{}
        $elapsedByComponent = @{}
        $startedByComponent = @{}
        $highlightsByComponent = @{}
        $lastDetailByComponent = @{}
        $componentOrder = New-Object System.Collections.ArrayList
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
        $attentionUntil = 0L
        $attentionCountdown = -1
        $attentionFormat = ''
        $cancelState = [pscustomobject]@{ Requested = $false }
        $cancelKeyPressHandler = $null
        $cancelHandlerRegistered = $false
        $currentComponent = ''
        $currentStep = 'Preparing'
        $currentPercent = $null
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

            if ($isInteractive) { return }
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
            $attentionUntil = 0L
            $attentionCountdown = -1
            $attentionFormat = ''
            $renderState.LastFrame = @()
            if ($isInteractive -and ($null -ne $script:ActDashboardHeartbeatType)) {
                $script:ActDashboardHeartbeatType::UpdateAttention([string[]]@(), 0, -1, '')
            }
        }

        if ($line -match '^@@ATTENTION(?:\s+(.*))?$') {
            $payload = if ($Matches.ContainsKey(1)) { [string]$Matches[1] } else { '' }
            $payload = $payload -replace '[\x00-\x1f\x7f]', ''
            if ([string]::IsNullOrWhiteSpace($payload)) { return }
            if ($payload -eq '@@BR') {
                [void]$attentionLines.Add('')
                Write-CompactEvent -Text ''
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
                $remaining = [Math]::Max(0L, $attentionUntil - $attentionNow)
                $time = '{0}:{1:00}' -f [Math]::Floor($remaining / 60), ($remaining % 60)
                Write-CompactEvent -Text $attentionFormat.Replace('%s', $time)
            }
            else {
                [void]$attentionLines.Add($payload)
                Write-CompactEvent -Text $payload
            }
            if ($isInteractive) {
                InitializeDashboardHeartbeat
                $script:ActDashboardHeartbeatType::UpdateAttention([string[]]$attentionLines.ToArray(), $attentionUntil, $attentionCountdown, $attentionFormat)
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
