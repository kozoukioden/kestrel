using System;
using System.Diagnostics;
using System.IO;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace Kestrel.Shell;

internal static class Program
{
    private static Process? _coreProcess;
    private static Mutex? _singleInstanceMutex;
    private static readonly HttpClient Http = new() { Timeout = TimeSpan.FromSeconds(2) };

    [STAThread]
    private static void Main()
    {
        bool createdNew;
        _singleInstanceMutex = new Mutex(true, "Local\\KestrelDownloadEngineSingleInstance", out createdNew);
        if (!createdNew)
        {
            MessageBox.Show("Kestrel is already running. Check the system tray.", "Kestrel", MessageBoxButtons.OK, MessageBoxIcon.Information);
            return;
        }

        ApplicationConfiguration.Initialize();

        string rootDir = ResolveWorkspaceRoot();
        EnsureCoreRunning(rootDir);

        using var mainForm = new MainForm(rootDir);
        Application.ApplicationExit += (_, _) => StopCoreProcess();
        Application.Run(mainForm);

        _singleInstanceMutex?.ReleaseMutex();
        _singleInstanceMutex?.Dispose();
    }

    internal static string ResolveWorkspaceRoot()
    {
        string? envRoot = Environment.GetEnvironmentVariable("KESTREL_HOME");
        if (!string.IsNullOrWhiteSpace(envRoot) && Directory.Exists(Path.Combine(envRoot, "core")))
            return envRoot;

        var cur = new DirectoryInfo(AppContext.BaseDirectory);
        for (int i = 0; i < 6 && cur != null; i++)
        {
            if (File.Exists(Path.Combine(cur.FullName, "core", "main.py")))
                return cur.FullName;
            cur = cur.Parent;
        }
        return Environment.CurrentDirectory;
    }

    private static void EnsureCoreRunning(string rootDir)
    {
        if (IsCoreHealthy()) return;

        string mainPy = Path.Combine(rootDir, "core", "main.py");
        if (!File.Exists(mainPy)) return;

        foreach (var (exe, args) in new[] { ("python", $"\"{mainPy}\""), ("py", $"-3 \"{mainPy}\"") })
        {
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = exe,
                    Arguments = args,
                    WorkingDirectory = rootDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden
                };
                psi.Environment["KESTREL_HOME"] = rootDir;
                _coreProcess = Process.Start(psi);
                if (_coreProcess != null) break;
            }
            catch
            {
                // Try next Python launcher
            }
        }

        var sw = Stopwatch.StartNew();
        while (sw.ElapsedMilliseconds < 15000)
        {
            if (IsCoreHealthy()) break;
            Thread.Sleep(300);
        }
    }

    internal static bool IsCoreHealthy()
    {
        try
        {
            using var resp = Http.GetAsync("http://127.0.0.1:17920/api/health").GetAwaiter().GetResult();
            return resp.IsSuccessStatusCode;
        }
        catch
        {
            return false;
        }
    }

    private static void StopCoreProcess()
    {
        try
        {
            if (_coreProcess is { HasExited: false })
            {
                _coreProcess.Kill(entireProcessTree: true);
                _coreProcess.Dispose();
            }
        }
        catch
        {
            // Ignore shutdown races
        }
    }
}
