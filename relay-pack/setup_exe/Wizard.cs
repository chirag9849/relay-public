// The window and what happens when: it reads the installer's messages, shows the page that fits (Pages.cs) and sends the
// answers back. Answers from the Choices page are kept and given when the installer asks for them.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

/// One button of a page. Name is what the tests press.
class Btn
{
    public string Name, Text;
    public Action Go;
    public Btn(string name, string text, Action go) { Name = name; Text = text; Go = go; }
}

class Page
{
    public string Name, Rail;
    public List<UIElement> Body = new List<UIElement>();
    public Btn Primary;                              // the one clear next step
    public bool Waiting;                             // no next step now: the button is shown switched off, with the moving bar
    public List<Btn> Right = new List<Btn>();        // beside it
    public List<Btn> Left = new List<Btn>();         // quiet ones: skip, back
    public KeyBox Key;                               // where the cursor goes
    public TextBox Box;
}

partial class Wizard
{
    public const string WindowTitle = "Relay Setup";
    // steps that have their own page or none; every other step is a row on the Installing page
    static readonly string[] OwnPage = { "python", "activate", "plan", "freemodels", "parts", "extension", "profile" };
    static readonly string[] RailIds = { "welcome", "pin", "plan", "choices", "install", "browser", "done" };
    static readonly string[] RailNames = { "Welcome", "PIN", "Claude plan", "Choices", "Installing", "Browser", "Done" };

    public readonly Grid Root;
    public event Action<int> Closed;
    public Action<string> Shown;                      // a page came up (tests and the script)

    readonly Package pack;
    readonly List<string> args;
    readonly Script script;
    readonly Grid full, question;
    readonly StackPanel rail, host, footLeft, footRight;
    readonly ScrollViewer scroller;
    readonly Border busyTrack;
    Window window;

    IInstaller inst;
    bool isPublic;
    List<Msg> plan;                                   // null until the installer sent it
    readonly HashSet<string> done = new HashSet<string>();
    readonly Dictionary<string, List<string>> now = new Dictionary<string, List<string>>();      // step: what it installed or changed
    readonly List<string> log = new List<string>();
    readonly List<string> secrets = new List<string>();
    string lastPin = "";                                        // kept for a second try without internet, only here
    string lastWord = "";                             // the last line of the activation itself: why the PIN did not work
    bool activationOver;                              // it gave up; the lines after that are the installer's own
    string step = "", railNow = "welcome", pageName = "";
    bool running, asking, stopping, ended, update;
    Msg ask;                                          // the question that waits for an answer
    string newFreeKey;                                // typed on an error page: given when the installer asks again
    bool skipBrowser, skipProfile;

    // the Choices page
    bool chosen, custom, wantTools = true, wantFree;
    Msg pc;                                           // from the plan: this PC's memory and claude-mem's tier
    string memPicked;                                 // a tier the person picked themselves
    readonly HashSet<string> partsOff = new HashSet<string>();

    public Wizard(Package pack, List<string> args, Script script)
    {
        this.pack = pack; this.args = args; this.script = script;
        isPublic = pack.IsPublic;
        Root = (Grid)Load("RelaySetup.xaml");
        var drawings = Load("Drawings.xaml") as ResourceDictionary;
        if (drawings != null) Root.Resources.MergedDictionaries.Add(drawings);
        full = (Grid)Root.FindName("FullPage"); question = (Grid)Root.FindName("Question");
        rail = (StackPanel)Root.FindName("Rail"); host = (StackPanel)Root.FindName("PageHost");
        footLeft = (StackPanel)Root.FindName("FooterLeft"); footRight = (StackPanel)Root.FindName("FooterRight");
        scroller = (ScrollViewer)Root.FindName("Scroller"); busyTrack = (Border)Root.FindName("BusyTrack");
        ((ContentControl)Root.FindName("RailLogo")).ContentTemplate = Root.TryFindResource("RelayLogo") as DataTemplate;
        if (pack.Problem != "") ShowNoPack(); else ShowWelcome();
    }

    static object Load(string name)
    {
        using (var s = Assembly.GetExecutingAssembly().GetManifestResourceStream(name)) return s == null ? null : XamlReader.Load(s);
    }

    // ---------------------------------------------------------------- the window

    public void Show()
    {
        var area = SystemParameters.WorkArea;
        var holder = new Grid();
        holder.Children.Add(Root);
        holder.SizeChanged += (s, e) => Scale(holder.ActualWidth, holder.ActualHeight);
        window = new Window
        {
            Title = WindowTitle, Content = holder, Background = (Brush)Root.FindResource("Bg"),
            Width = Math.Min(1000, area.Width - 16), Height = Math.Min(716, area.Height - 16), MinWidth = 720, MinHeight = 460,
            WindowStartupLocation = WindowStartupLocation.CenterScreen
        };
        using (var s = Assembly.GetExecutingAssembly().GetManifestResourceStream("relay.ico"))
            window.Icon = BitmapFrame.Create(s, BitmapCreateOptions.None, BitmapCacheOption.OnLoad);
        window.SourceInitialized += (s, e) => DarkFrame(new WindowInteropHelper(window).Handle);
        window.Closing += OnClosing;
        if (script != null)                          // a test run stays out of the way
        {
            window.WindowStartupLocation = WindowStartupLocation.Manual; window.Left = -20000; window.Top = -20000;
            window.Width = 1000; window.Height = 716; window.ShowInTaskbar = false; window.ShowActivated = false;
            script.Attach(this);
        }
        window.Show();
        if (Shown != null) Shown(pageName);
    }

    /// A big window shows everything bigger instead of leaving empty sides.
    public void Scale(double w, double h)
    {
        double s = Math.Max(1, Math.Min(2.2, Math.Min(w / 1000, h / 680)));
        Root.LayoutTransform = s > 1.01 ? new ScaleTransform(s, s) : null;
    }

    static void DarkFrame(IntPtr h)
    {
        int on = 1, back = 0x001b100b, text = 0x00fcf6f4;             // colours are 0x00BBGGRR
        try
        {
            Native.DwmSetWindowAttribute(h, 20, ref on, 4);           // dark title bar (Windows 10 2004 and later)
            Native.DwmSetWindowAttribute(h, 35, ref back, 4);         // its colour and its text (Windows 11)
            Native.DwmSetWindowAttribute(h, 36, ref text, 4);
        }
        catch (Exception) { }
    }

    void Post(Action a) { Root.Dispatcher.BeginInvoke(a); }

    void OnClosing(object sender, CancelEventArgs e)
    {
        if (!running) { Finish(); return; }
        e.Cancel = true;
        if (!stopping) ShowQuestion();
    }
    public void Close() { if (window != null) window.Close(); }

    void Finish()
    {
        StopWatch();
        if (ended) return;
        ended = true;
        if (Closed != null) Closed(exitCode);
    }
    int exitCode = 2;                                 // 0 installed, 1 not finished, 2 closed before the end

    /// "Stop the setup" was pressed. On a question the installer hears "nobody can answer" and ends by itself, so what it
    /// started is left tidy; in the middle of its work it is ended. So it is at the choices: there "nobody can answer"
    /// means the usual choice, and the installer would go on and install Relay. Nothing is installed yet at that point.
    void Stop()
    {
        stopping = true;
        ShowStopping();
        string q = ask == null ? "" : ask.S("id");
        bool choices = step == "freemodels" || step == "parts" || q == "free" || q == "parts" || q.StartsWith("freekey");
        if (asking && !choices)
        {
            inst.CloseInput();
            var t = new DispatcherTimer { Interval = TimeSpan.FromSeconds(20) };
            t.Tick += (s, e) => { t.Stop(); EndInstaller(); Leave(); };
            t.Start();
        }
        else { EndInstaller(); Leave(); }
    }
    public void EndInstaller()
    {
        if (inst == null) return;
        inst.Kill(!StartedRelay());
        if (running && update && Copying() && !done.Contains("start")) StartOldRelay();
    }
    bool Copying() { return step == "copy" || done.Contains("copy"); }

    /// An update stops the running Relay before it copies, and starts it again at its end. Ended in between, that is done
    /// here, with the sign-in tasks the first install made (the names are the ones in Install-Relay.ps1). Only for a plain
    /// double-click: a script run only notes it, and with arguments the setup may be about another folder than the tasks.
    void StartOldRelay()
    {
        foreach (string task in new[] { "Relay Server", "Relay Desk Helper" })
        {
            if (script != null) { script.Started.Add(task); continue; }
            if (args.Count > 0 || !(inst is Installer)) return;
            try
            {
                System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(System.IO.Path.Combine(Environment.SystemDirectory, "schtasks.exe"), "/Run /TN " + Installer.Quote(task))
                    { UseShellExecute = false, CreateNoWindow = true });
            }
            catch (Exception) { }                     // Windows starts it at the next sign-in
        }
    }
    bool StartedRelay() { return step == "start" || done.Contains("start"); }
    void Leave() { running = false; Close(); if (window == null) Finish(); }

    /// Something in this window went wrong: say so, never vanish.
    public void Broken(Exception e)
    {
        Log("Window error: " + e);
        EndInstaller();
        running = asking = false;
        exitCode = 1;
        ShowFailed(new Msg(null), "Something went wrong in the setup window.");
    }

    // ---------------------------------------------------------------- the installer

    void StartSetup()
    {
        plan = null; pc = null; ask = null; step = lastPin = lastWord = ""; newFreeKey = pendingKey = null; sentKey = ""; done.Clear(); now.Clear();
        asking = stopping = skipBrowser = skipProfile = update = activationOver = triedTools = false;
        inst = null; polling = false; held = null; planSeen = "";      // nothing of a run that died may reach this one
        exitCode = 2;
        running = true;
        ShowPrepare();
        ThreadPool.QueueUserWorkItem(_ =>
        {
            string wrong = null;
            try { pack.Extract(); } catch (Exception e) { wrong = e.Message; }
            Post(() =>
            {
                if (stopping || ended) return;
                if (wrong != null) { NoStart("The setup files could not be unpacked. Is the disk full?", wrong); return; }
                var i = new Installer(Post);
                i.OnMessage = m => { if (inst == i) Feed(m); };
                i.OnLog = l => { if (inst == i) Log(l); };
                i.OnEnd = c => { if (inst == i) Ended(c); };
                inst = i;
                try { i.Start(pack.Dir, args); } catch (Exception e) { NoStart("Windows did not let the setup start.", e.Message); }
            });
        });
    }
    void NoStart(string why, string detail)
    {
        Log(detail);
        running = false; exitCode = 1;
        ShowFailed(new Msg(null), why);
    }

    void Ended(int code)
    {
        if (stopping) { Leave(); return; }
        if (!running) return;                         // the last page is already there
        running = asking = false;
        exitCode = 1;
        Log("The installer ended early (code " + code + ").");
        ShowFailed(new Msg(null), plan == null ? "This PC did not let the setup run. A company rule can do that. Use your own PC or ask your IT team."
            : "The setup stopped before it was finished.");
    }

    static readonly Regex KeyLike = new Regex(@"(sk-ant|sk-or|sk-proj|csk-|nvapi-|ghp_|gsk_|AIza)[A-Za-z0-9_\-]{6,}");
    void Log(string line)
    {
        foreach (string s in secrets) line = line.Replace(s, "(hidden)");
        line = KeyLike.Replace(line, "(hidden)");
        log.Add(line);
        if (step == "activate" && line.Trim() != "" && !activationOver)
        {
            activationOver = line.Trim().StartsWith("Relay was not activated");      // Stop-Install; then come the check list and the verdict
            if (!activationOver) lastWord = line.Trim();
        }
        AddDetail(line);
    }

    /// Gives the waiting question its answer. `busy` is what the button says until the next page.
    void Answer(string text, string busy)
    {
        if (polling) { held = text; Busy(busy); return; }      // goes out with the question that is coming
        asking = false; ask = null;
        Busy(busy);
        inst.Send(text);
    }
    void AnswerSecret(string text, string busy)
    {
        if (text.Length > 0 && !secrets.Contains(text)) secrets.Add(text);
        Answer(text, busy);
    }

    public void Pretend(IInstaller fake) { inst = fake; running = true; }      // the page pictures and their tests

    public void Feed(Msg m)
    {
        switch (m.S("t"))
        {
            case "plan":
                isPublic = m.S("edition") == "public";
                update = m.B("update");
                plan = m.Items("steps");
                pc = m.Has("pc") ? m.M("pc") : null;
                DrawRail();
                break;
            case "step":
                step = m.S("id");
                if (stopping) break;
                if (!OwnPage.Contains(step)) { if (pageName != "install") ShowInstall(); else DrawRows(); }
                break;
            case "result":
                done.Add(m.S("id"));
                if (m.S("id") == "plan") { polling = false; held = null; }
                if (m.S("id") == "activate") lastPin = "";
                if (m.S("id") == "freemodels" && pendingKey != null) { ClearCopied(pendingKey); pendingKey = null; }   // the key worked and is saved
                if (stopping) break;
                if (pageName == "install") DrawRows();
                else if (plan != null && plan.Count > 0 && plan[plan.Count - 1].S("id") == m.S("id")) ShowLastCheck();
                break;
            case "now":                               // what is being installed or changed, shown under its step
                if (!now.ContainsKey(step)) now[step] = new List<string>();
                now[step].Add(m.S("text"));
                if (stopping) break;
                if (pageName == "prepare") ShowPrepare();
                else if (pageName == "install") DrawRows();
                else if (!OwnPage.Contains(step)) ShowInstall();
                break;
            case "ask":
                ask = m; asking = true;
                if (!stopping) Ask(m.S("id"), m.M("data"), m);
                break;
            case "final":
                bool ok = m.N("code") == 0 && m.B("installed");
                asking = false;
                if (stopping) break;
                running = false;
                exitCode = ok ? 0 : 1;
                CloseQuestion();
                if (ok) ShowDone(m); else ShowFailed(m, m.S("why"));
                break;
        }
    }

    void Ask(string id, Msg d, Msg m)
    {
        switch (id)
        {
            case "pin": ShowPin(d.S("error"), d.Has("tries_left") ? d.N("tries_left") : -1); break;
            case "plan":
                bool again = polling; polling = false;
                if (again && held != null) { string h = held; held = null; Answer(h, "One moment..."); }
                else if (!again || planSeen != d.S("state") + d.S("error") + d.S("email")) ShowPlan(d);
                break;
            case "free":
                if (!chosen) ShowChoices(); else Answer(wantFree ? "y" : "n", "One moment...");
                break;
            case "freekey": case "freekey_refused": case "freekey_failed":
                if (id == "freekey" && newFreeKey != null) { string k = newFreeKey; newFreeKey = null; AnswerSecret(k, "Testing the key..."); }
                else ShowFreeKey(id, d);
                break;
            case "parts":
                if (!chosen) { ShowChoices(); break; }
                // the installer shows the list again after a change: the same list back means Enter
                var on = d.Items("parts").Where(p => p.B("on")).Select(p => p.S("id")).ToList();
                var want = d.Items("parts").Select(p => p.S("id")).Where(p => !partsOff.Contains(p)).ToList();
                Answer(on.SequenceEqual(want) ? "" : want.Count == 0 ? "none" : string.Join(" ", want), "One moment...");
                break;
            case "tools":
                if (!chosen) ShowTools(d.Words("missing"), d.B("memory")); else { triedTools = wantTools; asking = false; ask = null; inst.Send((wantTools ? "y" : "n") + (d.B("memory") && memPicked != null ? " " + memPicked : "")); }
                break;
            case "browser_offer": if (skipBrowser) { asking = false; ask = null; inst.Send("s"); } else ShowBrowserOffer(d); break;
            case "browser_card": ShowBrowserStep(id, d, 1); break;
            case "ext_intro": ShowExtIntro(); break;
            case "ext_card": if (skipBrowser) { asking = false; ask = null; inst.Send("l"); } else ShowBrowserStep(id, d, 1); break;
            case "ext_look": if (skipBrowser) { asking = false; ask = null; inst.Send("l"); } else ShowExtLook(d.B("server")); break;
            case "profile_intro": ShowProfileIntro(); break;
            case "profile_saved": if (skipProfile) Answer("l", "One moment..."); else ShowProfileSaved(d); break;
            default: ShowPlainQuestion(m.S("prompt"), m.S("kind")); break;    // a question this program does not know yet
        }
    }

    // ---------------------------------------------------------------- outside this window

    void Open(string url)
    {
        if (script != null) { script.Opened.Add(url); return; }
        try { System.Diagnostics.Process.Start(url); }
        catch (Exception) { Notice("Your browser did not open. Open it yourself and go to: " + url); }
    }
    bool Copy(string text)
    {
        if (script != null) { script.Copied.Add(text); return true; }
        for (int i = 0; i < 5; i++)                   // another program may hold the clipboard for a moment
        {
            try { Clipboard.SetDataObject(text, true); return true; } catch (Exception) { Thread.Sleep(60); }
        }
        return false;
    }
    string Paste()
    {
        if (script != null) return script.Clip;       // a test run never reads the person's clipboard
        try { return Clipboard.ContainsText() ? Clipboard.GetText() : ""; } catch (Exception) { return ""; }
    }
    void ClearCopied(string key)                      // only when the clipboard still holds that key
    {
        if (Paste().Trim() != key) return;
        if (script != null) { script.Clip = ""; script.Cleared++; return; }
        try { Clipboard.Clear(); } catch (Exception) { }
    }

    string Details()
    {
        var sb = new StringBuilder("Relay Setup, details\r\n");
        sb.Append("Windows: ").Append(Environment.OSVersion.Version).Append("\r\nLast step: ").Append(step == "" ? "none" : step).Append("\r\n\r\n");
        foreach (string l in log) sb.Append(l).Append("\r\n");
        return sb.ToString();
    }
}
