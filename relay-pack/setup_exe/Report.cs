// A setup that went wrong is told to the person who invited you: one POST beside the activation address, so only a
// friend pack can send anything. A complete install, a stop by the person and a refused PIN send nothing, and what is
// personal is taken out before anything leaves this PC.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows;
using System.Windows.Controls;

partial class Wizard
{
    static readonly Regex Email = new Regex(@"[\w.%+\-]+@[\w\-]+(\.[\w\-]+)*\.[A-Za-z]{2,}");
    readonly Dictionary<string, bool> reports = new Dictionary<string, bool>();      // error text -> it went out (false: on its way)
    string reportFor;                                   // the error of the page that is up
    TextBlock reportLine;                               // its "was sent" line, shown only once that is true
    bool triedTools;                                    // the person said yes to the free extra tools

    /// In a finished install: a row that is not OK because something the setup itself tried has failed. Not what the
    /// person does by hand (key, browser extension, Claude text) and not the extra tools they did not ask for.
    bool WentWrong(Msg c)
    {
        string id = c.S("id");
        if (c.S("status") != "NOT YET" || id == "plan" || id == "profile" || id.StartsWith("extension")) return false;
        if (id == "claudecode" && c.S("note").Contains("is older than")) return true;      // the setup ran its update
        if (id == "tools" || id == "plugins" || id == "claudecode") return triedTools;
        return id != "server";         // a server that does not answer blocks the install; here it was not started (-NoStart)
    }

    static bool PinRefused(string said)
    {
        return PinProblem(said)[0] != "That did not work." && !said.ToLowerInvariant().Contains("could not reach");
    }

    // Lines that name a browser profile ("Brave - Priya") say nothing about a failure, so they stay on this PC.
    static readonly Regex BrowserLine = new Regex(@"Browser: |Add Relay to |Relay (already saw|saw|did not hear)|in profile """);

    /// Keys and PIN (however written), the profile folder, the person's and the PC's name, email addresses.
    string Clean(string text)
    {
        foreach (string s in secrets) text = Regex.Replace(text, string.Join(@"[\s\-]*", s.Select(c => Regex.Escape(c.ToString()))), "(hidden)", RegexOptions.IgnoreCase);
        text = KeyLike.Replace(text, "(hidden)");
        string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        if (home.Length > 3) text = Regex.Replace(text, Regex.Escape(home).Replace(@"\\", @"[\\/]+") + @"(?!\w)", "~", RegexOptions.IgnoreCase);
        text = Regex.Replace(text, @"(?<=[\\/]Users[\\/]+)[^\\/\s]*~\d+", "(name)", RegexOptions.IgnoreCase);      // the short form, as in %TEMP%
        text = Email.Replace(text, "(hidden)");
        foreach (string name in new[] { Environment.UserName, Environment.MachineName, Path.GetFileName(home) })
            if (name.Length >= 3) text = Regex.Replace(text, @"(?<!\w)" + Regex.Escape(name) + @"(?!\w)", "(name)", RegexOptions.IgnoreCase);
        return text;
    }

    static string Cut(string s, int most) { return s.Length > most ? s.Substring(0, most) : s; }

    static string SystemLine()
    {
        var v = Environment.OSVersion.Version;
        string s = "Windows " + v.Major + "." + v.Minor + "." + v.Build;
        try { s += ", " + (new DriveInfo(Path.GetPathRoot(Environment.SystemDirectory)).AvailableFreeSpace >> 30) + " GB free"; } catch (Exception) { }
        long kb;
        if (Native.GetPhysicallyInstalledSystemMemory(out kb)) s += ", " + (kb >> 20) + " GB memory";
        return s;
    }

    string VersionLine()
    {
        try
        {
            var v = Msg.Parse(pack.Text("Relay/pack_version.json"));
            return v.S("label") == "" ? "" : v.S("label") + " (" + v.S("version") + ")";
        }
        catch (Exception) { return ""; }
    }

    /// The invite number of a PC that is already activated (where activation.py keeps it), else null.
    string Invite(string target)
    {
        try
        {
            if (target == "")
            {
                int i = args.FindIndex(a => a.Equals("-Target", StringComparison.OrdinalIgnoreCase));
                target = i >= 0 && i + 1 < args.Count ? args[i + 1] : Path.Combine(Environment.GetEnvironmentVariable("LOCALAPPDATA"), "Relay");
            }
            string id = Msg.Parse(Msg.Parse(File.ReadAllText(Path.Combine(target, @"data\activation.json"))).S("payload")).S("invite");
            return Regex.IsMatch(id, "^[0-9a-f]{32}$") ? id : null;
        }
        catch (Exception) { return null; }
    }

    /// Sends the report on its own thread, once per error text, and gives back the page's "was sent" line. Nothing in
    /// here may change or delay anything else.
    TextBlock Report(string error, string failedStep, bool installed, string target)
    {
        var line = Ui.T("What went wrong was sent to the person who invited you, without your keys or PIN.", 15).At(0, 6);
        line.Visibility = Visibility.Collapsed;
        reportLine = line;
        try
        {
            string url = isPublic ? null : pack.ReportUrl();
            if (url == null) return line;
            error = reportFor = Cut(Clean(Regex.Replace(error, @"\s+", " ").Trim()), 500);
            bool went;
            if (reports.TryGetValue(error, out went)) { if (went) line.Visibility = Visibility.Visible; return line; }
            string all = Clean(string.Join("\n", log.Where(l => !BrowserLine.IsMatch(l))));
            var body = new Dictionary<string, object> { { "platform", "windows" }, { "version", Cut(VersionLine(), 40) }, { "step", Cut(failedStep, 60) },
                { "error", error }, { "system", Cut(Clean(SystemLine()), 200) }, { "log", all.Substring(Math.Max(0, all.Length - 8000)) }, { "installed", installed } };
            string invite = Invite(target);
            if (invite != null) body["invite"] = invite;
            // the service refuses over 12000, and JSON writes < > & ' as six characters: the log gives way from the front
            for (int over; (over = Json.Write(body).Length - 12000) > 0 && (string)body["log"] != ""; )
                body["log"] = ((string)body["log"]).Substring(Math.Min((over + 5) / 6, ((string)body["log"]).Length));
            byte[] bytes = Encoding.UTF8.GetBytes(Json.Write(body));
            reports[error] = false;
            if (script != null)
            {
                script.Reports.Add(body);                    // a test run sends only to a server of its own
                if (!url.StartsWith("http://127.0.0.1:")) { Went(error, true); return line; }
            }
            new Thread(() => { bool ok = SendReport(url, bytes); Post(() => Went(error, ok)); }).Start();
        }
        catch (Exception) { }
        return line;
    }

    void Went(string error, bool ok)
    {
        if (!ok) { reports.Remove(error); return; }          // not sent: the same failure may try again
        reports[error] = true;
        if (error == reportFor) reportLine.Visibility = Visibility.Visible;
    }

    static bool SendReport(string url, byte[] body)
    {
        try
        {
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
            var r = (HttpWebRequest)WebRequest.Create(url);
            r.Method = "POST"; r.ContentType = "application/json; charset=utf-8"; r.UserAgent = "Relay-Setup";
            r.Timeout = r.ReadWriteTimeout = 10000;
            r.AllowAutoRedirect = false; r.ServicePoint.Expect100Continue = false;
            using (var s = r.GetRequestStream()) s.Write(body, 0, body.Length);
            using (var a = (HttpWebResponse)r.GetResponse())
            using (var t = new StreamReader(a.GetResponseStream()))
                return a.StatusCode == HttpStatusCode.OK && Msg.Parse(t.ReadToEnd()).B("ok");
        }
        catch (Exception) { return false; }
    }
}
