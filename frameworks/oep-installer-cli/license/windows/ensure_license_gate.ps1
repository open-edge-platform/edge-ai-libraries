function ConvertFromLicenseBundle {
    param([string]$Bundle)

    $licenses = New-Object System.Collections.ArrayList
    $byId = New-Object 'System.Collections.Generic.Dictionary[string,object]' ([System.StringComparer]::Ordinal)
    $current = $null
    $duplicate = $false
    foreach ($line in ($Bundle -split "`n")) {
        $line = $line.TrimEnd("`r")
        if ($line -match '^\s*@@LICENSE-ID\s*(.*?)\s*$') {
            $id = $Matches[1]
            if ([string]::IsNullOrWhiteSpace($id)) { throw '@@LICENSE-ID requires an id' }
            $duplicate = $byId.ContainsKey($id)
            if ($duplicate) { $current = $byId[$id] }
            else {
                $current = [pscustomobject]@{ Id = $id; Title = ''; Components = (New-Object System.Collections.ArrayList); Lines = (New-Object System.Collections.ArrayList); Text = ''; Hash = '' }
                $byId.Add($id, $current)
                [void]$licenses.Add($current)
            }
        }
        elseif ($null -ne $current -and $line -match '^\s*@@LICENSE-TITLE\s*(.*?)\s*$') { $current.Title = $Matches[1] }
        elseif ($null -ne $current -and $line -match '^\s*@@LICENSE-COMPONENT\s*(.*?)\s*$') {
            foreach ($component in ($Matches[1] -split ',')) {
                $component = $component.Trim()
                if ($component -and -not $current.Components.Contains($component)) { [void]$current.Components.Add($component) }
            }
        }
        elseif ($null -ne $current -and -not $duplicate) { [void]$current.Lines.Add($line.Replace("`t", '    ')) }
    }

    foreach ($license in $licenses) {
        while ($license.Lines.Count -gt 0 -and [string]::IsNullOrWhiteSpace($license.Lines[0])) { $license.Lines.RemoveAt(0) }
        while ($license.Lines.Count -gt 0 -and [string]::IsNullOrWhiteSpace($license.Lines[$license.Lines.Count - 1])) { $license.Lines.RemoveAt($license.Lines.Count - 1) }
        if ($license.Lines.Count -eq 0) { throw ("license '{0}' has no text body" -f $license.Id) }
        $license.Text = $license.Lines -join "`n"
        if (-not $license.Title) { $license.Title = $license.Id }
        $sha = [System.Security.Cryptography.SHA256]::Create()
        try { $license.Hash = ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($license.Text)))).Replace('-', '').ToLowerInvariant() }
        finally { $sha.Dispose() }
    }
    return @($licenses)
}

function ShowLicenseDialog {
    param([object[]]$Licenses)

    Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
    Add-Type -AssemblyName System.Drawing -ErrorAction Stop
    if (-not ('OpenEdgeLicenseDialog' -as [type])) {
        Add-Type -ReferencedAssemblies System.Windows.Forms, System.Drawing -TypeDefinition @'
using System;
using System.Diagnostics;
using System.Drawing;
using System.Text;
using System.Windows.Forms;

public sealed class OpenEdgeLicenseReader : RichTextBox {
    public event EventHandler ViewChanged;
    protected override void WndProc(ref Message message) {
        base.WndProc(ref message);
        if ((message.Msg == 0x115 || message.Msg == 0x20A || message.Msg == 0x101) && IsHandleCreated)
            BeginInvoke((MethodInvoker)delegate { if (ViewChanged != null) ViewChanged(this, EventArgs.Empty); });
    }
}

public sealed class OpenEdgeLicenseDialog : Form {
    private static readonly Color Ink = ColorTranslator.FromHtml("#242528");
    private static readonly Color Muted = ColorTranslator.FromHtml("#606873");
    private static readonly Color Accent = ColorTranslator.FromHtml("#0054AE");
    private static readonly Color Surface = ColorTranslator.FromHtml("#F4F6F7");
    private readonly OpenEdgeLicenseReader reader = new OpenEdgeLicenseReader();
    private readonly ListBox contents = new ListBox();
    private readonly Button accept = new Button();
    private readonly Label status = new Label();
    private readonly string[] titles;
    private readonly int[] starts, ends;
    private readonly bool[] seen;
    private int previousFirst = -1, previousLast = -1;
    private bool accepted;

    public OpenEdgeLicenseDialog(string[] titles, string[] texts, string[] components) {
        this.titles = titles;
        starts = new int[titles.Length]; ends = new int[titles.Length];
        Text = "License Agreement"; StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(1000, 680); MinimumSize = new Size(660, 440);
        AutoScaleMode = AutoScaleMode.Dpi; BackColor = Color.White; ForeColor = Ink;
        Font = new Font("Segoe UI", 10);
        var layout = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 3, Padding = new Padding(30, 22, 30, 20) };
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 80));
        layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 68));
        var heading = new Panel { Dock = DockStyle.Fill, Margin = Padding.Empty };
        var headingTitle = new Label { Text = "License agreements", Font = new Font("Segoe UI Semibold", 20), Dock = DockStyle.Top, Height = 40, ForeColor = Ink };
        var headingDetail = new Label { Text = "Open Edge Platform Installer", Dock = DockStyle.Bottom, Height = 28, ForeColor = Muted };
        heading.Controls.Add(headingTitle); heading.Controls.Add(headingDetail);
        layout.Controls.Add(heading, 0, 0);
        var body = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = titles.Length > 1 ? 2 : 1, RowCount = 1, Margin = Padding.Empty };
        if (titles.Length > 1) {
            body.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 220));
            body.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            var sidebar = new Panel { Dock = DockStyle.Fill, BackColor = Surface, Padding = new Padding(14, 14, 14, 10), Margin = new Padding(0, 0, 12, 0) };
            var sidebarTitle = new Label { Text = "LICENSES", Font = new Font("Segoe UI Semibold", 9), ForeColor = Muted, Dock = DockStyle.Top, Height = 32 };
            contents.Dock = DockStyle.Fill; contents.IntegralHeight = false; contents.BorderStyle = BorderStyle.None;
            contents.BackColor = Surface; contents.ForeColor = Ink; contents.DrawMode = DrawMode.OwnerDrawFixed; contents.ItemHeight = 42;
            contents.DrawItem += delegate(object sender, DrawItemEventArgs e) {
                if (e.Index < 0) return;
                bool selected = (e.State & DrawItemState.Selected) != 0;
                using (var background = new SolidBrush(selected ? ColorTranslator.FromHtml("#E3EDF7") : Surface)) e.Graphics.FillRectangle(background, e.Bounds);
                using (var foreground = new SolidBrush(selected ? Accent : Ink)) {
                    var bounds = new Rectangle(e.Bounds.X + 10, e.Bounds.Y, e.Bounds.Width - 16, e.Bounds.Height);
                    TextRenderer.DrawText(e.Graphics, contents.Items[e.Index].ToString(), contents.Font, bounds, foreground.Color, TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.SingleLine);
                }
                e.DrawFocusRectangle();
            };
            sidebar.Controls.Add(contents); sidebar.Controls.Add(sidebarTitle); body.Controls.Add(sidebar, 0, 0);
        } else body.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        reader.Dock = DockStyle.Fill; reader.ReadOnly = true; reader.DetectUrls = true;
        reader.BackColor = Surface; reader.ForeColor = Ink; reader.BorderStyle = BorderStyle.None; reader.HideSelection = false;
        reader.LinkClicked += delegate(object sender, LinkClickedEventArgs e) {
            Uri uri;
            if (Uri.TryCreate(e.LinkText, UriKind.Absolute, out uri) && (uri.Scheme == Uri.UriSchemeHttp || uri.Scheme == Uri.UriSchemeHttps)) {
                try { Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true }); } catch { }
            }
        };
        var document = new StringBuilder();
        for (int index = 0; index < titles.Length; index++) {
            starts[index] = document.Length;
            document.AppendFormat("{0}/{1}  {2}\n", index + 1, titles.Length, titles[index]);
            if (!String.IsNullOrEmpty(components[index])) document.Append("Required by: ").Append(components[index]).Append('\n');
            document.Append('\n').Append(texts[index].Replace("\n", "\r\n")).Append("\r\n\r\n");
            ends[index] = document.Length;
            contents.Items.Add(titles[index]);
        }
        reader.Text = document.ToString();
        int position = 0;
        for (int index = 0; index < titles.Length; index++) {
            starts[index] = position;
            string prefix = String.Format("{0}/{1}  {2}\n", index + 1, titles.Length, titles[index]);
            if (!String.IsNullOrEmpty(components[index])) prefix += "Required by: " + components[index] + "\n";
            position += (prefix + "\n" + texts[index] + "\n\n").Length;
            ends[index] = Math.Min(position, reader.TextLength);
        }
        seen = new bool[reader.TextLength];
        var readerPanel = new Panel { Dock = DockStyle.Fill, BackColor = Surface, Padding = new Padding(18), Margin = Padding.Empty };
        readerPanel.Controls.Add(reader);
        body.Controls.Add(readerPanel, titles.Length > 1 ? 1 : 0, 0);
        var actions = new FlowLayoutPanel { Dock = DockStyle.Right, AutoSize = true, Padding = new Padding(0, 17, 0, 0), WrapContents = false, FlowDirection = FlowDirection.RightToLeft };
        accept.Text = "Accept all " + titles.Length + (titles.Length == 1 ? " license" : " licenses");
        accept.AutoSize = true; accept.Enabled = false; StyleButton(accept, true);
        var decline = new Button { Text = "Decline and exit", AutoSize = true };
        StyleButton(decline, false);
        status.Dock = DockStyle.Fill; status.ForeColor = Muted; status.TextAlign = ContentAlignment.MiddleLeft; status.AutoEllipsis = true;
        actions.Controls.Add(accept); actions.Controls.Add(decline);
        var footer = new Panel { Dock = DockStyle.Fill, Margin = Padding.Empty };
        footer.Controls.Add(status); footer.Controls.Add(actions);
        layout.Controls.Add(body, 0, 1); layout.Controls.Add(footer, 0, 2); Controls.Add(layout);
        contents.SelectedIndexChanged += delegate {
            if (contents.SelectedIndex < 0) return;
            previousFirst = previousLast = -1;
            reader.Select(starts[contents.SelectedIndex], 0); reader.ScrollToCaret(); reader.Focus(); UpdateReadState();
        };
        reader.ViewChanged += delegate { UpdateReadState(); };
        Shown += delegate { if (titles.Length > 1) contents.SelectedIndex = 0; UpdateReadState(); reader.Focus(); };
        ResizeEnd += delegate { UpdateReadState(); };
        accept.Click += delegate { if (ConfirmAcceptance()) { accepted = true; DialogResult = DialogResult.OK; Close(); } };
        decline.Click += delegate { Close(); };
        FormClosing += delegate(object sender, FormClosingEventArgs e) {
            if (!accepted && MessageBox.Show(this, "Decline the licenses and exit without installing?", "Decline", MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.Yes) e.Cancel = true;
        };
    }

    private static void StyleButton(Button button, bool primary) {
        button.FlatStyle = FlatStyle.Flat; button.UseVisualStyleBackColor = false;
        button.FlatAppearance.BorderSize = primary ? 0 : 1;
        button.FlatAppearance.BorderColor = ColorTranslator.FromHtml("#C9D0D6");
        button.BackColor = primary ? Accent : Color.White;
        button.ForeColor = primary ? Color.White : Ink;
        button.Height = 38; button.Padding = new Padding(12, 0, 12, 0);
        button.Margin = new Padding(8, 0, 0, 0);
        button.Cursor = Cursors.Hand;
        if (primary) {
            EventHandler update = delegate {
                button.BackColor = button.Enabled ? Accent : ColorTranslator.FromHtml("#E3E8EB");
                button.ForeColor = button.Enabled ? Color.White : Muted;
            };
            button.EnabledChanged += update;
            update(button, EventArgs.Empty);
        }
    }

    private void UpdateReadState() {
        if (seen.Length == 0 || reader.ClientSize.Height <= 0) return;
        int first = reader.GetCharIndexFromPosition(new Point(1, 1));
        int last = reader.GetCharIndexFromPosition(new Point(reader.ClientSize.Width - 2, reader.ClientSize.Height - 2));
        int page = last - first + 1;
        if (previousLast >= 0 && first > previousLast && first - previousLast <= page) first = previousLast + 1;
        else if (previousFirst >= 0 && last < previousFirst && previousFirst - last <= page) last = previousFirst - 1;
        for (int index = Math.Max(0, first); index <= last && index < seen.Length; index++) seen[index] = true;
        previousFirst = reader.GetCharIndexFromPosition(new Point(1, 1));
        previousLast = reader.GetCharIndexFromPosition(new Point(reader.ClientSize.Width - 2, reader.ClientSize.Height - 2));
        int complete = 0;
        for (int license = 0; license < titles.Length; license++) {
            bool done = true;
            for (int index = starts[license]; index < ends[license]; index++) if (!seen[index]) { done = false; break; }
            if (done) complete++;
        }
        accept.Enabled = complete == titles.Length;
        status.Text = accept.Enabled ? "All licenses read - ready to accept" : String.Format("{0} of {1} licenses read", complete, titles.Length);
    }

    private bool ConfirmAcceptance() {
        using (var dialog = new Form { Text = "Confirm acceptance", StartPosition = FormStartPosition.CenterParent, ClientSize = new Size(480, 260), MinimumSize = new Size(400, 260), Font = Font, BackColor = Color.White, ForeColor = Ink, AutoScaleMode = AutoScaleMode.Dpi, ShowInTaskbar = false }) {
            var layout = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(24, 20, 24, 20), ColumnCount = 1, RowCount = 3 };
            layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100)); layout.RowStyles.Add(new RowStyle(SizeType.AutoSize)); layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            var label = new Label { Text = "Type accept to confirm acceptance of " + titles.Length + " license(s):\r\n\r\n" + String.Join("\r\n", titles), Dock = DockStyle.Fill, AutoEllipsis = true };
            var input = new TextBox { Dock = DockStyle.Top };
            var buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, AutoSize = true, FlowDirection = FlowDirection.RightToLeft };
            var confirm = new Button { Text = "Confirm", AutoSize = true, Enabled = false, DialogResult = DialogResult.OK };
            var cancel = new Button { Text = "Cancel", AutoSize = true, DialogResult = DialogResult.Cancel };
            StyleButton(confirm, true); StyleButton(cancel, false);
            input.TextChanged += delegate { confirm.Enabled = input.Text == "accept"; };
            buttons.Controls.Add(confirm); buttons.Controls.Add(cancel);
            layout.Controls.Add(label, 0, 0); layout.Controls.Add(input, 0, 1); layout.Controls.Add(buttons, 0, 2);
            dialog.Controls.Add(layout); dialog.AcceptButton = confirm; dialog.CancelButton = cancel;
            return dialog.ShowDialog(this) == DialogResult.OK;
        }
    }
}
'@ -ErrorAction Stop
    }
    $titles = [string[]]@($Licenses | ForEach-Object { $_.Title })
    $texts = [string[]]@($Licenses | ForEach-Object { $_.Text })
    $components = [string[]]@($Licenses | ForEach-Object { $_.Components -join ', ' })
    $dialog = New-Object OpenEdgeLicenseDialog -ArgumentList @($titles, $texts, $components)
    try { return ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) }
    finally { $dialog.Dispose() }
}

function EnsureLicenseGate {
    param([string]$Bundle, [string[]]$Arguments, [string]$HistoryDirectory)

    try {
        $licenses = @(ConvertFromLicenseBundle -Bundle $Bundle)
        if ($licenses.Count -eq 0) { return 0 }
        $pending = New-Object System.Collections.ArrayList
        foreach ($license in $licenses) {
            $markerName = '{0}.{1}' -f ($license.Id -creplace '[^A-Za-z0-9._-]', '_'), $license.Hash.Substring(0, 16)
            $license | Add-Member -NotePropertyName MarkerName -NotePropertyValue $markerName
            if (($Arguments -contains '--reset-license') -or -not $HistoryDirectory -or -not (Test-Path -LiteralPath (Join-Path $HistoryDirectory $markerName) -PathType Leaf)) { [void]$pending.Add($license) }
        }
        if ($pending.Count -eq 0) { [Console]::Out.WriteLine('All {0} license(s) already accepted. Skipping.', $licenses.Count); return 0 }
        $acceptOption = @($Arguments | Where-Object { $_ -eq '--accept-license' -or $_ -like '--accept-license=*' } | Select-Object -Last 1)
        if ($acceptOption.Count -gt 0) {
            if ($acceptOption[0] -ne '--accept-license') {
                $allowed = @($acceptOption[0].Substring('--accept-license='.Length) -split ',' | ForEach-Object { $_.Trim() })
                $missing = @($pending | Where-Object { $allowed -cnotcontains $_.Id } | ForEach-Object { $_.Id })
                if ($missing.Count -gt 0) { throw ('--accept-license does not cover: ' + ($missing -join ', ')) }
            }
        }
        elseif (-not [Environment]::UserInteractive) { throw 'no interactive desktop; re-run with --accept-license to accept' }
        elseif (-not (ShowLicenseDialog -Licenses @($pending))) { return 1 }
        if ($HistoryDirectory) {
            try {
                [void](New-Item -ItemType Directory -Path $HistoryDirectory -Force -ErrorAction Stop)
                foreach ($license in $pending) {
                    $record = '{0}`t{1}`t{2}`t{3}' -f $license.Id, $license.Title, $license.Hash, [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')
                    [System.IO.File]::WriteAllText((Join-Path $HistoryDirectory $license.MarkerName), $record.Replace('`t', "`t"))
                }
            }
            catch { [Console]::Error.WriteLine('license-gate: acceptance not recorded: {0}', $_.Exception.Message) }
        }
        if ($acceptOption.Count -gt 0) { [Console]::Out.WriteLine('Accepted licenses: {0}', (($pending | ForEach-Object { $_.Id }) -join ', ')) }
        return 0
    }
    catch { [Console]::Error.WriteLine('license-gate: {0}', $_.Exception.Message); return 2 }
}