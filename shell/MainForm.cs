using System;
using System.Drawing;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace Kestrel.Shell;

public sealed class MainForm : Form
{
    private readonly WebView2 _webView;
    private readonly NotifyIcon _trayIcon;
    private readonly DropPillForm _dropPill;
    private readonly System.Windows.Forms.Timer _trayTimer;
    private readonly HttpClient _http = new() { Timeout = TimeSpan.FromSeconds(2) };
    private bool _allowClose = false;

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

    public MainForm(string workspaceRoot)
    {
        Text = "Kestrel — Precision Download & Media Instrument";
        Width = 1340;
        Height = 840;
        MinimumSize = new Size(980, 620);
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(14, 15, 17);

        EnableDarkTitleBar();

        _webView = new WebView2
        {
            Dock = DockStyle.Fill,
            DefaultBackgroundColor = Color.FromArgb(14, 15, 17)
        };
        Controls.Add(_webView);

        _dropPill = new DropPillForm();

        var menu = new ContextMenuStrip();
        menu.Items.Add("Open Kestrel", null, (_, _) => ShowMainWindow());
        menu.Items.Add("Toggle Floating Drop Pill", null, (_, _) => ToggleDropPill());
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Exit Kestrel", null, (_, _) =>
        {
            _allowClose = true;
            if (!_dropPill.IsDisposed) _dropPill.ForceClose();
            Close();
        });

        string icoPath = Path.Combine(AppContext.BaseDirectory, "kestrel.ico");
        Icon appIcon = File.Exists(icoPath)
            ? new Icon(icoPath)
            : (Icon.ExtractAssociatedIcon(Application.ExecutablePath) ?? SystemIcons.Application);
        Icon = appIcon;

        _trayIcon = new NotifyIcon
        {
            Icon = appIcon,
            Text = "Kestrel Download Engine",
            ContextMenuStrip = menu,
            Visible = true
        };
        _trayIcon.DoubleClick += (_, _) => ShowMainWindow();

        _trayTimer = new System.Windows.Forms.Timer { Interval = 2000 };
        _trayTimer.Tick += async (_, _) => await UpdateTrayTooltipAsync();
        _trayTimer.Start();

        Load += async (_, _) => await InitWebViewAsync(workspaceRoot);
    }

    private void EnableDarkTitleBar()
    {
        try
        {
            int dark = 1;
            DwmSetWindowAttribute(Handle, 20, ref dark, sizeof(int)); // DWMWA_USE_IMMERSIVE_DARK_MODE
            int mica = 2;
            DwmSetWindowAttribute(Handle, 38, ref mica, sizeof(int)); // DWMWA_SYSTEMBACKDROP_TYPE
        }
        catch
        {
            // Fallback gracefully on older Windows builds
        }
    }

    private async System.Threading.Tasks.Task InitWebViewAsync(string workspaceRoot)
    {
        string userDataFolder = Path.Combine(Path.GetTempPath(), "KestrelWebView2");
        var env = await CoreWebView2Environment.CreateAsync(null, userDataFolder);
        await _webView.EnsureCoreWebView2Async(env);
        _webView.CoreWebView2.Settings.AreDefaultContextMenusEnabled = true;
        _webView.CoreWebView2.Settings.AreDevToolsEnabled = true;
        _webView.CoreWebView2.WebMessageReceived += (_, args) =>
        {
            var msg = args.TryGetWebMessageAsString();
            if (msg == "TOGGLE_DROP_PILL")
            {
                BeginInvoke(ToggleDropPill);
            }
        };
        _webView.Source = new Uri("http://127.0.0.1:17920/");
    }

    private void ShowMainWindow()
    {
        Show();
        WindowState = FormWindowState.Normal;
        Activate();
    }

    private void ToggleDropPill()
    {
        if (_dropPill.IsDisposed) return;
        if (_dropPill.Visible) _dropPill.Hide();
        else _dropPill.Show();
    }

    private async System.Threading.Tasks.Task UpdateTrayTooltipAsync()
    {
        try
        {
            using var resp = await _http.GetAsync("http://127.0.0.1:17920/api/state");
            if (!resp.IsSuccessStatusCode) return;
            using var doc = JsonDocument.Parse(await resp.Content.ReadAsStringAsync());
            double speed = doc.RootElement.GetProperty("total_speed_bps").GetDouble();
            int active = doc.RootElement.GetProperty("active_count").GetInt32();
            string spdStr = FormatSpeed(speed);
            string trayTxt = $"Kestrel · {active} active · {spdStr}";
            _trayIcon.Text = trayTxt.Length > 63 ? trayTxt[..63] : trayTxt;
            if (!_dropPill.IsDisposed) _dropPill.UpdateMetrics(active, spdStr);
        }
        catch
        {
            // Core offline or restarting
        }
    }

    private static string FormatSpeed(double bps)
    {
        if (bps <= 0) return "0 B/s";
        string[] u = ["B/s", "KB/s", "MB/s", "GB/s"];
        int i = 0;
        while (bps >= 1024 && i < u.Length - 1) { bps /= 1024; i++; }
        return $"{bps:0.0} {u[i]}";
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (!_allowClose && e.CloseReason == CloseReason.UserClosing)
        {
            e.Cancel = true;
            Hide();
            return;
        }
        _trayTimer.Stop();
        _trayTimer.Dispose();
        if (!_dropPill.IsDisposed) _dropPill.ForceClose();
        _trayIcon.Visible = false;
        _trayIcon.Dispose();
        _http.Dispose();
        base.OnFormClosing(e);
    }
}
