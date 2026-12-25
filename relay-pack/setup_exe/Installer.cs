// The hidden installer and the two-way talk with it.
//   installer to window: a stdout line "##relay {json}" is a message; every other line is plain log text
//   window to installer: one line on stdin per question, in the words the console version takes
// The key and the PIN go only through stdin: never on a command line, in the environment, in a file or in the log.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

static class Json
{
    public static Dictionary<string, object> Parse(string text)
    {
        return new JavaScriptSerializer { MaxJsonLength = 16 << 20 }.Deserialize<Dictionary<string, object>>(text);
    }
    public static string Write(object o) { return new JavaScriptSerializer { MaxJsonLength = 16 << 20 }.Serialize(o); }
}

/// One message, read without surprises: a missing or odd value is "", false, 0 or an empty list.
class Msg
{
    readonly Dictionary<string, object> d;
    public Msg(Dictionary<string, object> from) { d = from ?? new Dictionary<string, object>(); }
    public static Msg Parse(string json) { return new Msg(Json.Parse(json)); }
    object Get(string k) { object v; return d.TryGetValue(k, out v) ? v : null; }
    public string S(string k) { object v = Get(k); return v == null ? "" : Convert.ToString(v); }
    public bool B(string k) { return true.Equals(Get(k)); }
    public int N(string k) { int n; return int.TryParse(S(k), out n) ? n : 0; }
    public bool Has(string k) { return Get(k) != null; }
    public Msg M(string k) { return new Msg(Get(k) as Dictionary<string, object>); }
    System.Collections.IEnumerable List(string k)
    {
        object v = Get(k);
        if (v is string || v == null) return v == null ? new object[0] : new[] { v };   // PowerShell writes a list of one as the one
        return v is Dictionary<string, object> ? new[] { v } : (v as System.Collections.IEnumerable) ?? new object[0];
    }
    public List<Msg> Items(string k) { return List(k).OfType<Dictionary<string, object>>().Select(x => new Msg(x)).ToList(); }
    public List<string> Words(string k) { return List(k).Cast<object>().Where(x => x != null).Select(Convert.ToString).ToList(); }
}

interface IInstaller
{
    void Send(string line);
    void CloseInput();
    void Kill(bool tree);
}

class Installer : IInstaller
{
    const string Mark = "##relay ";
    readonly Action<Action> post;              // runs something on the window's thread
    Process p;

    public Action<Msg> OnMessage;
    public Action<string> OnLog;
    public Action<int> OnEnd;                  // once, after the last message

    public Installer(Action<Action> post) { this.post = post; }

    public void Start(string dir, IEnumerable<string> args)
    {
        var utf8 = new UTF8Encoding(false);
        var line = new StringBuilder("-NoProfile -ExecutionPolicy Bypass -File ").Append(Quote(Path.Combine(dir, "Install-Relay.ps1")));
        foreach (string a in args) line.Append(' ').Append(Quote(a));
        var info = new ProcessStartInfo
        {
            FileName = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
            Arguments = line.ToString(),
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = utf8, StandardErrorEncoding = utf8
        };
        info.EnvironmentVariables["RELAY_SETUP_UI"] = "1";
        NoByteOrderMark(utf8);
        p = new Process { StartInfo = info, EnableRaisingEvents = true };
        p.OutputDataReceived += (s, e) => { if (e.Data != null) post(() => Line(e.Data)); };
        p.ErrorDataReceived += (s, e) => { if (e.Data != null) post(() => { if (OnLog != null) OnLog(e.Data); }); };
        p.Exited += (s, e) =>
        {
            // Relay's own server may hold the output pipe open, so its end is not waited for: a short pause lets the
            // last lines through.
            int code = -1;
            try { code = ((Process)s).ExitCode; } catch (Exception) { }
            Thread.Sleep(500);
            post(() => { if (OnEnd != null) OnEnd(code); });
        };
        p.Start();
        p.BeginOutputReadLine();
        p.BeginErrorReadLine();
    }

    /// Process.StandardInput is made with Console.InputEncoding and, when that is UTF-8 (a Windows switched to it for the
    /// whole system), writes a byte order mark in front of the first answer, which would then be a wrong PIN. A program
    /// without a console cannot set that property, so the value it would read is put in its place.
    static void NoByteOrderMark(Encoding utf8)
    {
        var f = typeof(Console).GetField("_inputEncoding", BindingFlags.Static | BindingFlags.NonPublic);
        if (f != null) f.SetValue(null, utf8);
    }

    void Line(string text)
    {
        if (!text.StartsWith(Mark, StringComparison.Ordinal)) { if (OnLog != null) OnLog(text); return; }
        Msg m;
        try { m = Msg.Parse(text.Substring(Mark.Length)); }
        catch (Exception) { if (OnLog != null) OnLog("(a message from the installer could not be read)"); return; }
        if (OnMessage != null) OnMessage(m);
    }

    public void Send(string text)
    {
        byte[] b = new UTF8Encoding(false).GetBytes(text + "\n");
        try { p.StandardInput.BaseStream.Write(b, 0, b.Length); p.StandardInput.BaseStream.Flush(); }
        catch (Exception) { }                  // it ended a moment ago: OnEnd tells the window
    }

    public void CloseInput() { try { p.StandardInput.Close(); } catch (Exception) { } }

    /// tree: also what it started (winget and so on). Not after "Starting Relay": the running server stays.
    public void Kill(bool tree)
    {
        try
        {
            if (p.HasExited) return;
            if (!tree) { p.Kill(); return; }
            using (var k = Process.Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "taskkill.exe"), "/PID " + p.Id + " /T /F")
                { UseShellExecute = false, CreateNoWindow = true }))
                k.WaitForExit(8000);
            if (!p.HasExited) p.Kill();
        }
        catch (Exception) { }
    }

    /// One argument as CommandLineToArgvW reads it back.
    public static string Quote(string a)
    {
        if (a.Length > 0 && a.IndexOfAny(new[] { ' ', '\t', '"' }) < 0) return a;
        var sb = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in a)
        {
            if (c == '\\') { slashes++; continue; }
            sb.Append('\\', c == '"' ? slashes * 2 + 1 : slashes).Append(c);
            slashes = 0;
        }
        return sb.Append('\\', slashes * 2).Append('"').ToString();
    }
}
