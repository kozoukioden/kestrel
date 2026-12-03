using System;
using System.Diagnostics;
using System.IO;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Threading;

namespace Kestrel.NativeHost;

internal static class Program
{
    private static readonly HttpClient Http = new() { Timeout = TimeSpan.FromSeconds(5) };

    private static void Main()
    {
        using var stdin = Console.OpenStandardInput();
        using var stdout = Console.OpenStandardOutput();

        while (true)
        {
            byte[] lenBuf = new byte[4];
            int read = ReadExact(stdin, lenBuf, 4);
            if (read < 4) break;
            int msgLen = BitConverter.ToInt32(lenBuf, 0);
            if (msgLen <= 0 || msgLen > 16 * 1024 * 1024) break;

            byte[] msgBytes = new byte[msgLen];
            if (ReadExact(stdin, msgBytes, msgLen) < msgLen) break;

            string jsonStr = Encoding.UTF8.GetString(msgBytes);
            string responseJson = HandleMessage(jsonStr);
            byte[] outBytes = Encoding.UTF8.GetBytes(responseJson);
            stdout.Write(BitConverter.GetBytes(outBytes.Length), 0, 4);
            stdout.Write(outBytes, 0, outBytes.Length);
            stdout.Flush();
        }
    }

    private static int ReadExact(Stream s, byte[] buf, int count)
    {
        int total = 0;
        while (total < count)
        {
            int n = s.Read(buf, total, count - total);
            if (n <= 0) break;
            total += n;
        }
        return total;
    }

    private static string HandleMessage(string jsonStr)
    {
        try
        {
            EnsureCoreStarted();
            using var doc = JsonDocument.Parse(jsonStr);
            string type = doc.RootElement.TryGetProperty("type", out var tp) ? tp.GetString() ?? "" : "";
            if (type == "CREATE_DOWNLOAD" && doc.RootElement.TryGetProperty("payload", out var payload))
            {
                var resp = Http.PostAsync(
                    "http://127.0.0.1:17920/api/downloads",
                    new StringContent(payload.GetRawText(), Encoding.UTF8, "application/json")
                ).GetAwaiter().GetResult();
                return JsonSerializer.Serialize(new { ok = resp.IsSuccessStatusCode, status = (int)resp.StatusCode });
            }
            return JsonSerializer.Serialize(new { ok = true, type });
        }
        catch (Exception ex)
        {
            return JsonSerializer.Serialize(new { ok = false, error = ex.Message });
        }
    }

    private static void EnsureCoreStarted()
    {
        try
        {
            var r = Http.GetAsync("http://127.0.0.1:17920/api/health").GetAwaiter().GetResult();
            if (r.IsSuccessStatusCode) return;
        }
        catch
        {
            // Launch core in background
        }
        string root = AppContext.BaseDirectory;
        string mainPy = Path.Combine(root, "core", "main.py");
        var probeDir = new DirectoryInfo(AppContext.BaseDirectory);
        while (probeDir != null)
        {
            string candidate = Path.Combine(probeDir.FullName, "core", "main.py");
            if (File.Exists(candidate))
            {
                root = probeDir.FullName;
                mainPy = candidate;
                break;
            }
            probeDir = probeDir.Parent;
        }
        if (File.Exists(mainPy))
        {
            foreach (var (exe, args) in new[] { ("python", $"\"{mainPy}\""), ("py", $"-3 \"{mainPy}\"") })
            {
                try
                {
                    var psi = new ProcessStartInfo
                    {
                        FileName = exe,
                        Arguments = args,
                        WorkingDirectory = root,
                        UseShellExecute = false,
                        CreateNoWindow = true,
                        RedirectStandardInput = true,
                        RedirectStandardOutput = true,
                        RedirectStandardError = true
                    };
                    psi.Environment["KESTREL_HOME"] = root;
                    var proc = Process.Start(psi);
                    if (proc != null)
                    {
                        // Close redirected pipe handles on NativeHost side without inheriting Chrome's stdio
                        proc.StandardInput.Close();
                        break;
                    }
                }
                catch
                {
                    // Try next Python launcher
                }
            }

            var deadline = DateTime.UtcNow.AddSeconds(8);
            while (DateTime.UtcNow < deadline)
            {
                try
                {
                    using var hr = Http.GetAsync("http://127.0.0.1:17920/api/health").GetAwaiter().GetResult();
                    if (hr.IsSuccessStatusCode) return;
                }
                catch
                {
                    // Waiting for FastAPI startup
                }
                Thread.Sleep(250);
            }
        }
    }
}
