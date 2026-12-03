using System;
using System.Drawing;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Windows.Forms;

namespace Kestrel.Shell;

public sealed class DropPillForm : Form
{
    private readonly Label _titleLabel;
    private readonly Label _statsLabel;
    private readonly HttpClient _http = new() { Timeout = TimeSpan.FromSeconds(3) };
    private Point _dragCursorStart;
    private Point _dragFormStart;
    private bool _allowClose;

    public DropPillForm()
    {
        FormBorderStyle = FormBorderStyle.None;
        TopMost = true;
        ShowInTaskbar = false;
        AllowDrop = true;
        Width = 236;
        Height = 46;
        BackColor = Color.FromArgb(14, 15, 17);

        var screen = Screen.PrimaryScreen?.WorkingArea ?? new Rectangle(0, 0, 1280, 720);
        Location = new Point(screen.Right - Width - 20, screen.Bottom - Height - 20);

        var accentBar = new Panel
        {
            Dock = DockStyle.Left,
            Width = 4,
            BackColor = Color.FromArgb(232, 85, 32)
        };

        _titleLabel = new Label
        {
            Text = "KESTREL DROP PILL",
            ForeColor = Color.FromArgb(236, 238, 240),
            Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
            Location = new Point(12, 6),
            AutoSize = true
        };

        _statsLabel = new Label
        {
            Text = "Drop URL / Magnet · 0 B/s",
            ForeColor = Color.FromArgb(139, 146, 158),
            Font = new Font("Consolas", 8.5f),
            Location = new Point(12, 23),
            AutoSize = true
        };

        Controls.Add(_titleLabel);
        Controls.Add(_statsLabel);
        Controls.Add(accentBar);

        AttachDrag(this);
        AttachDrag(_titleLabel);
        AttachDrag(_statsLabel);
        AttachDrag(accentBar);
        DragEnter += (_, e) =>
        {
            if (e.Data?.GetDataPresent(DataFormats.Text) == true || e.Data?.GetDataPresent(DataFormats.FileDrop) == true)
                e.Effect = DragDropEffects.Copy;
        };
        DragDrop += async (_, e) => await HandleDropAsync(e);
    }

    private void AttachDrag(Control c)
    {
        c.MouseDown += (_, e) =>
        {
            if (e.Button == MouseButtons.Left)
            {
                _dragCursorStart = Cursor.Position;
                _dragFormStart = Location;
            }
        };
        c.MouseMove += (_, e) =>
        {
            if (e.Button == MouseButtons.Left)
            {
                Point cur = Cursor.Position;
                Location = new Point(_dragFormStart.X + (cur.X - _dragCursorStart.X), _dragFormStart.Y + (cur.Y - _dragCursorStart.Y));
            }
        };
    }

    public void ForceClose()
    {
        _allowClose = true;
        Close();
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (!_allowClose && e.CloseReason == CloseReason.UserClosing)
        {
            e.Cancel = true;
            Hide();
            return;
        }
        _http.Dispose();
        base.OnFormClosing(e);
    }

    public void UpdateMetrics(int activeCount, string speedText)
    {
        if (InvokeRequired) { BeginInvoke(() => UpdateMetrics(activeCount, speedText)); return; }
        _statsLabel.Text = $"{activeCount} active · {speedText}";
    }

    private async System.Threading.Tasks.Task HandleDropAsync(DragEventArgs e)
    {
        try
        {
            if (e.Data?.GetDataPresent(DataFormats.Text) == true)
            {
                string raw = (e.Data.GetData(DataFormats.Text) as string ?? "").Trim();
                if (!string.IsNullOrEmpty(raw))
                {
                    string endpoint = raw.StartsWith("magnet:", StringComparison.OrdinalIgnoreCase)
                        ? "http://127.0.0.1:17920/api/torrents"
                        : "http://127.0.0.1:17920/api/downloads";
                    string json = raw.StartsWith("magnet:", StringComparison.OrdinalIgnoreCase)
                        ? JsonSerializer.Serialize(new { magnet_or_path = raw, sequential = true })
                        : JsonSerializer.Serialize(new { url = raw });
                    await _http.PostAsync(endpoint, new StringContent(json, Encoding.UTF8, "application/json"));
                }
            }
            else if (e.Data?.GetDataPresent(DataFormats.FileDrop) == true)
            {
                if (e.Data.GetData(DataFormats.FileDrop) is string[] files)
                {
                    foreach (var f in files)
                    {
                        if (f.EndsWith(".torrent", StringComparison.OrdinalIgnoreCase))
                        {
                            string json = JsonSerializer.Serialize(new { magnet_or_path = f, sequential = true });
                            await _http.PostAsync("http://127.0.0.1:17920/api/torrents", new StringContent(json, Encoding.UTF8, "application/json"));
                        }
                    }
                }
            }
        }
        catch
        {
            // Ignore transient drop failure
        }
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        base.OnPaint(e);
        using var pen = new Pen(Color.FromArgb(52, 56, 66), 1);
        e.Graphics.DrawRectangle(pen, 0, 0, Width - 1, Height - 1);
    }
}
