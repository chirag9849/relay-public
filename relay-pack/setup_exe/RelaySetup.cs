// Relay-Setup.exe: the window in front of Install-Relay.ps1. It installs nothing itself: it runs the pack's own
// installer hidden, shows its questions as pages and passes the answers back (Installer.cs has the protocol).
// C# 5 and .NET Framework 4.8 only, so the compiler in every Windows can build it (build_exe.py).
using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows;

[assembly: AssemblyTitle("Relay Setup")]
[assembly: AssemblyDescription("Installs Relay on this PC")]
[assembly: AssemblyProduct("Relay")]
[assembly: AssemblyCompany("Relay")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]
// without this WPF runs with the switches of .NET 4.0 and does not follow the scaling of a second screen
[assembly: TargetFramework(".NETFramework,Version=v4.8")]

static class Program
{
    [STAThread]
    static int Main(string[] args)
    {
        string shots = null, contrast = null, script = null;
        var rest = new List<string>();
        for (int i = 0; i < args.Length; i++)
        {
            bool more = i + 1 < args.Length;
            if (args[i] == "--shots" && more) shots = args[++i];
            else if (args[i] == "--contrast" && more) contrast = args[++i];
            else if (args[i] == "--script" && more) script = args[++i];
            else rest.Add(args[i]);               // everything else is for Install-Relay.ps1
        }
        var app = new Application();
        app.ShutdownMode = ShutdownMode.OnExplicitShutdown;
        if (shots != null || contrast != null) return Checks.Run(shots, contrast);

        Mutex one = null;
        if (script == null)
        {
            bool first;
            one = new Mutex(true, "RelaySetupWindow", out first);
            if (!first)                            // a second double-click: show the window that is already there
            {
                IntPtr h = Native.FindWindow(null, Wizard.WindowTitle);
                if (h != IntPtr.Zero) { Native.ShowWindow(h, 9); Native.SetForegroundWindow(h); }
                return 0;
            }
        }
        var pack = Package.Find();
        var wizard = new Wizard(pack, rest, script == null ? null : new Script(script));
        app.DispatcherUnhandledException += (s, e) => { e.Handled = true; wizard.Broken(e.Exception); };
        int code = 2;
        wizard.Closed += c => { code = c; app.Shutdown(); };
        wizard.Show();
        app.Run();
        pack.Clean();
        if (one != null) one.Close();          // a problem report may still be going: it does not keep the next run out
        return code;
    }
}

static class Native
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindow(string cls, string title);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int how);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("kernel32.dll")] public static extern bool GetPhysicallyInstalledSystemMemory(out long kilobytes);
    [DllImport("dwmapi.dll")] public static extern int DwmSetWindowAttribute(IntPtr h, int what, ref int value, int size);
}

/// Where the installer is: beside this program, or inside it as exe + zip + 48-byte trailer.
class Package
{
    static readonly byte[] Magic = Encoding.ASCII.GetBytes("RELAYPK1");
    const int TrailerSize = 48;

    public string Dir;             // the folder that holds Install-Relay.ps1 (null until it is extracted)
    public string Problem;         // "", "damaged" or "alone": why there is nothing to run
    public bool IsPublic;
    byte[] zip;
    string temp;

    public static Package Find()
    {
        var p = new Package { Problem = "" };
        string exe = Assembly.GetExecutingAssembly().Location;
        try
        {
            if (p.ReadTrailer(exe)) return p;
        }
        catch (Exception) { p.Problem = "damaged"; return p; }
        string dir = Path.GetDirectoryName(exe);
        if (File.Exists(Path.Combine(dir, "Install-Relay.ps1")))
        {
            p.Dir = dir;
            p.IsPublic = SaysPublic(p.Text("Relay/edition.json"));
        }
        else p.Problem = "alone";
        return p;
    }

    bool ReadTrailer(string exe)
    {
        byte[] t = new byte[TrailerSize];
        using (var f = new FileStream(exe, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
        {
            if (f.Length < TrailerSize) return false;
            f.Seek(-TrailerSize, SeekOrigin.End);
            ReadAll(f, t);
            if (!t.Skip(40).SequenceEqual(Magic)) return false;
            long size = BitConverter.ToInt64(t, 0);
            if (size <= 0 || size > f.Length - TrailerSize) throw new InvalidDataException();
            zip = new byte[size];
            f.Seek(-TrailerSize - size, SeekOrigin.End);
            ReadAll(f, zip);
        }
        using (var sha = SHA256.Create())
            if (!sha.ComputeHash(zip).SequenceEqual(t.Skip(8).Take(32))) throw new InvalidDataException();
        using (var z = new ZipArchive(new MemoryStream(zip), ZipArchiveMode.Read))
            if (z.GetEntry("RelayPack/Install-Relay.ps1") == null) throw new InvalidDataException();
        IsPublic = SaysPublic(Text("Relay/edition.json"));
        return true;
    }

    /// A small file of the pack, from the zip inside the program (so also when unpacking failed) or the folder beside it.
    /// "" when there is none.
    public string Text(string name)
    {
        try
        {
            if (zip == null) return File.ReadAllText(Path.Combine(Dir, name));
            using (var z = new ZipArchive(new MemoryStream(zip), ZipArchiveMode.Read))
            using (var r = new StreamReader(z.GetEntry("RelayPack/" + name).Open())) return r.ReadToEnd();
        }
        catch (Exception) { return ""; }
    }

    /// Where a failed setup is reported: beside the activation address, which only a friend pack has.
    public string ReportUrl()
    {
        const string activate = "/activate";
        try
        {
            string url = Msg.Parse(Text("Relay/activation_policy.json")).S("url");
            return !IsPublic && url.EndsWith(activate) ? url.Substring(0, url.Length - activate.Length) + "/problem" : null;
        }
        catch (Exception) { return null; }
    }

    static void ReadAll(Stream s, byte[] into)
    {
        int at = 0;
        while (at < into.Length)
        {
            int n = s.Read(into, at, into.Length - at);
            if (n <= 0) throw new EndOfStreamException();
            at += n;
        }
    }

    static bool SaysPublic(string json)
    {
        try
        {
            object v;
            return Json.Parse(json).TryGetValue("edition", out v) && "public".Equals(v);
        }
        catch (Exception) { return false; }
    }

    /// Unpacks the inner zip once (runs on a worker thread). "Try again" uses the same folder.
    public void Extract()
    {
        if (Dir != null && temp == null) return;       // a folder given from outside is used as it is
        using (var z = new ZipArchive(new MemoryStream(zip), ZipArchiveMode.Read))
        {
            if (Dir == null)
            {
                temp = Path.Combine(Path.GetTempPath(), "relay-setup-" + Guid.NewGuid().ToString("N"));
                z.ExtractToDirectory(temp);
                Dir = Path.Combine(temp, "RelayPack");
                return;
            }
            foreach (var e in z.Entries)      // Try again: puts back a file an antivirus removed
            {
                var to = Path.Combine(temp, e.FullName);
                if (e.Name == "" || File.Exists(to)) continue;
                Directory.CreateDirectory(Path.GetDirectoryName(to));
                e.ExtractToFile(to);
            }
        }
    }

    public void Clean()
    {
        for (int i = 0; i < 10 && temp != null; i++)
        {
            try { if (Directory.Exists(temp)) Directory.Delete(temp, true); temp = null; }
            catch (Exception) { Thread.Sleep(300); }      // the installer that just ended may still hold a file
        }
    }
}
