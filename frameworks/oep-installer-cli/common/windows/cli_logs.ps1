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
