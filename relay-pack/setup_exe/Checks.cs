// The program checks itself, for the tests and for whoever changes a page. No installer runs in the first two:
//   --shots DIR      every page and state as a PNG, in three sizes
//   --contrast FILE  the lowest text contrast of every page, in every button state, as JSON
//   --script FILE    a full run without clicks: answers per page, a report at the end
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Documents;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

static class Checks
{
    class NoInstaller : IInstaller
    {
        public void Send(string line) { }
        public void CloseInput() { }
        public void Kill(bool tree) { }
    }

    const string Folder = @"%LOCALAPPDATA%\Relay\ext";
    static string Ask(string id, string data = "{}", string kind = "text") { return "{\"t\":\"ask\",\"id\":\"" + id + "\",\"kind\":\"" + kind + "\",\"prompt\":\"\",\"data\":" + data + "}"; }
    static string Plan(string edition) { return Plan(edition, "python activate key freemodels parts copy shortcuts settings agents claudemd skills tools start extension profile"); }
    static string Plan(string edition, string ids)
    {
        return "{\"t\":\"plan\",\"edition\":\"" + edition + "\",\"update\":false,\"steps\":[" + string.Join(",", ids.Split(' ').Select(i => "{\"id\":\"" + i + "\",\"title\":\"" + i + "\"}")) + "]}";
    }
    // a plan from a PC of this size, as Get-PcSize words and ranks it
    static string Pc(int gb, string best, bool has, string tier) { var p = Plan("friend"); return p.Substring(0, p.Length - 1) + ",\"pc\":{\"words\":\"" + gb + " GB of memory\",\"best\":\"" + best + "\",\"tier\":\"" + tier + "\",\"has\":" + (has ? "true" : "false") + "}}"; }
    static string Final(bool ok, string why, bool open, string checks) { return "{\"t\":\"final\",\"code\":" + (ok ? 0 : 1) + ",\"installed\":" + (ok ? "true" : "false") + ",\"line\":\"\",\"why\":\"" + why + "\",\"claude_open\":" + (open ? "true" : "false") + ",\"target\":\"x\",\"checks\":[" + checks + "]}"; }
    static string Check(string id, string label, string status) { return "{\"id\":\"" + id + "\",\"label\":\"" + label + "\",\"status\":\"" + status + "\",\"note\":\"made up for the picture\",\"fix\":\"\",\"blocking\":false}"; }
    static string Step(string id) { return "{\"t\":\"step\",\"id\":\"" + id + "\"}"; }
    static string Now(string text) { return Json.Write(new Dictionary<string, object> { { "t", "now" }, { "text", text } }); }
    static string Result(string id) { return "{\"t\":\"result\",\"id\":\"" + id + "\",\"text\":\"\"}"; }

    class Shot { public string Name; public bool Public; public string Problem = ""; public List<string> Feed = new List<string>(); public Action<Wizard> Then; }

    /// Every page and every state that matters, reached with made-up messages through the same code as a real run.
    static List<Shot> All()
    {
        var l = new List<Shot>();
        Func<string, Shot> add = name => { var s = new Shot { Name = name }; s.Feed.Add(Plan("friend")); l.Add(s); return s; };
        Action<string, string> ask = (name, q) => add(name).Feed.Add(q);
        l.Add(new Shot { Name = "01_welcome" });
        l.Add(new Shot { Name = "01_welcome_public", Public = true });
        add("02_prepare").Then = w => w.ForPicture("prepare");
        ask("03_pin", Ask("pin", "{\"error\":\"\",\"tries_left\":3}"));
        add("03_pin_typed").Then = w => { w.Feed(Msg.Parse(Ask("pin", "{\"error\":\"\",\"tries_left\":3}"))); w.Type("ABCD-2345"); w.Press("primary"); };
        add("03_pin_letters").Then = w => { w.Feed(Msg.Parse(Ask("pin", "{\"error\":\"\",\"tries_left\":3}"))); w.Type("ABCO-2345"); w.Press("primary"); };
        add("03_pin_length").Then = w => { w.Feed(Msg.Parse(Ask("pin", "{\"error\":\"\",\"tries_left\":3}"))); w.Type("ABC"); w.Press("primary"); };
        ask("03_pin_refused", Ask("pin", "{\"error\":\"That PIN was not accepted. Check its characters.\",\"tries_left\":2}"));
        add("03_pin_offline").Then = w => { w.Feed(Msg.Parse(Ask("pin", "{\"error\":\"\",\"tries_left\":3}"))); w.Type("ABCD-2345"); w.Press("primary"); w.Feed(Msg.Parse(Ask("pin", "{\"error\":\"Could not reach the activation service.\",\"tries_left\":2}"))); };
        ask("03_pin_hour", Ask("pin", "{\"error\":\"Too many tries from this network. Wait an hour and try again.\",\"tries_left\":1}"));
        ask("03_pin_paused", Ask("pin", "{\"error\":\"Too many wrong PINs from this network today. Try again tomorrow (after 00:00 UTC).\",\"tries_left\":1}"));
        ask("04_key_step1", Ask("key"));
        add("04_key_step2").Then = w => { w.Feed(Msg.Parse(Ask("key"))); w.Press("primary"); };
        add("04_key_step3").Then = w => { w.Feed(Msg.Parse(Ask("key"))); w.Press("primary"); w.Press("primary"); };
        add("04_key_paste").Then = w => { w.Feed(Msg.Parse(Ask("key"))); w.Press("have"); };
        add("04_key_not_a_key").Then = w => { w.Feed(Msg.Parse(Ask("key"))); w.Press("have"); w.Type("hello"); w.Press("show"); w.Press("primary"); };
        add("04_key_testing").Then = w => { w.Feed(Msg.Parse(Ask("key"))); w.Press("have"); w.Type(string.Join("-", "sk-ant", "made-up-for-the-picture")); w.Press("primary"); };
        ask("05_key_refused", Ask("key_refused"));
        ask("05_key_nocredit", Ask("key_nocredit"));
        ask("05_key_saved_nocredit", Ask("key_saved_nocredit"));
        add("05_key_other").Then = w => { w.Feed(Msg.Parse(Ask("key_nocredit"))); w.Press("other"); };
        foreach (string r in new[] { "busy", "offline", "unknown" }) ask("05_key_" + r, Ask("key_unreachable", "{\"reason\":\"" + r + "\"}"));
        ask("06_choices", Ask("free"));
        add("06_choices_own").Then = w => { w.Feed(Msg.Parse(Ask("free"))); w.Press("custom"); };
        foreach (var t in new[] { new { Gb = 6, Best = "off" }, new { Gb = 8, Best = "light" }, new { Gb = 32, Best = "full" } })
        {
            var x = t;
            add("06_choices_" + x.Gb + "gb").Then = w => { w.Feed(Msg.Parse(Pc(x.Gb, x.Best, false, x.Best))); w.Feed(Msg.Parse(Ask("free"))); };
            add("06_choices_own_" + x.Gb + "gb").Then = w => { w.Feed(Msg.Parse(Pc(x.Gb, x.Best, false, x.Best))); w.Feed(Msg.Parse(Ask("free"))); w.Press("custom"); };
        }
        add("08_tools_8gb").Then = w => { w.Feed(Msg.Parse(Pc(8, "light", false, "light"))); w.Feed(Msg.Parse(Ask("tools", "{\"missing\":[\"Git (keeps versions of your files)\",\"Node.js\",\"claude-mem plugin (remembers past work)\"],\"memory\":true}"))); };
        add("08_tools_memory_only").Then = w => { w.Feed(Msg.Parse(Pc(32, "full", true, "full"))); w.Feed(Msg.Parse(Ask("tools", "{\"missing\":[],\"memory\":true}"))); };
        const string groq = "\"provider\":\"groq\",\"label\":\"Groq\"";
        ask("07_free_groq", Ask("freekey", "{" + groq + ",\"saved\":false}"));
        ask("07_free_groq_saved", Ask("freekey", "{" + groq + ",\"saved\":true}"));
        ask("07_free_groq_refused", Ask("freekey_refused", "{" + groq + "}"));
        ask("07_free_groq_offline", Ask("freekey_failed", "{" + groq + ",\"reason\":\"offline\"}"));
        ask("08_tools", Ask("tools", "{\"missing\":[\"Git (keeps versions of your files)\",\"Node.js\",\"Plugin claude-mem (memory for Claude)\"]}"));
        var go = add("09_installing");
        foreach (string s in new[] { "copy", "shortcuts", "settings", "agents", "claudemd", "skills" }) { go.Feed.Add(Step(s)); go.Feed.Add(Result(s)); }
        go.Feed.Insert(1, Step("key")); go.Feed.Insert(2, Now("Set the environment variable RELAY_ANTHROPIC_API_KEY (only for your Windows user)")); go.Feed.Insert(3, Result("key"));
        go.Feed.Add(Step("tools"));
        foreach (string s in new[] { "Installing Git (downloads the plugins)", @"Added to your PATH (environment variable): C:\Program Files\Git\cmd", "Installing Node.js 20.12 or newer (runs plugin code)" }) go.Feed.Add(Now(s));
        var more = add("09_installing_details");
        more.Feed.AddRange(go.Feed.Skip(1));
        more.Then = w => { for (int i = 1; i < 14; i++) w.ForPicture("log"); w.Press("details"); };
        ask("10_browser_offer", Ask("browser_offer", "{\"browser\":\"brave\",\"profile\":\"Default\",\"label\":\"Brave - Personal\",\"folder\":\"Default\"}"));
        for (int n = 1; n <= 4; n++)
        {
            int k = n;
            add("11_browser_step" + n).Then = w => { w.Feed(Msg.Parse(Ask("browser_card", "{\"browser\":\"brave\",\"profile\":\"Default\",\"label\":\"Brave - Personal\",\"folder\":" + Json.Write(Folder) + "}"))); for (int i = 1; i < k; i++) w.Press("primary"); };
        }
        add("12_browser_wait").Then = w => w.ForPicture("browser_wait");
        add("12_moving_on").Then = w => { w.Feed(Msg.Parse(Ask("ext_intro"))); w.Press("skip"); };
        ask("12_ext_intro", Ask("ext_intro"));
        ask("12_ext_card", Ask("ext_card", "{\"folder\":" + Json.Write(Folder) + "}"));
        ask("12_ext_look", Ask("ext_look", "{\"server\":true}"));
        ask("12_ext_look_ask", Ask("ext_look", "{\"server\":false}"));
        ask("13_profile_intro", Ask("profile_intro"));
        ask("13_profile_saved", Ask("profile_saved", "{\"copied\":true,\"opened\":true,\"old\":false,\"text\":\"x\"}"));
        ask("13_profile_not_copied", Ask("profile_saved", "{\"copied\":false,\"opened\":false,\"old\":true,\"text\":\"x\"}"));
        add("13_last_check").Then = w => w.ForPicture("check");
        add("14_unknown_question").Feed.Add("{\"t\":\"ask\",\"id\":\"new_one\",\"kind\":\"text\",\"prompt\":\"A question from a newer version:\",\"data\":{}}");
        ask("20_done", Final(true, "", false, Check("key", "Your Anthropic key", "OK") + "," + Check("extension", "Browser extension", "OK")));
        ask("20_done_no_browser", Final(true, "", false, Check("key", "Your Anthropic key", "OK")));
        ask("20_done_left_over", Final(true, "", true, Check("extension", "Browser extension", "NOT YET") + "," + Check("profile", "Profile text", "NOT YET") + "," + Check("tools", "Tools", "NOT YET") + "," + Check("plugins", "Plugins", "NOT YET")));
        ask("20_done_key_not_tested", Final(true, "", true, Check("key", "Your Anthropic key", "NOT TESTED")));
        var f = add("21_not_finished"); f.Feed.Add(Step("copy")); f.Feed.Add(Final(false, "The setup hit an error: made up for the picture.", false, ""));
        f = add("21_not_finished_python"); f.Feed.Add(Step("python")); f.Feed.Add(Final(false, "Python 3.11 or newer is missing.", false, ""));
        f = add("21_not_finished_pin"); f.Feed.Add(Step("activate")); f.Then = w => { w.ForPicture("pinlog"); w.Feed(Msg.Parse(Final(false, "x", false, ""))); };
        f = add("21_not_finished_hour"); f.Feed.Add(Step("activate")); f.Then = w => { w.ForPicture("hourlog"); w.Feed(Msg.Parse(Final(false, "x", false, ""))); };
        l.Add(new Shot { Name = "22_file_damaged", Problem = "damaged" });
        l.Add(new Shot { Name = "22_file_alone", Problem = "alone" });
        add("23_close_at_key").Then = w => { w.Feed(Msg.Parse(Ask("key"))); w.ForPicture("question"); };
        f = add("23_close_installing"); foreach (string s in new[] { "activate", "key", "copy" }) f.Feed.Add(Result(s)); f.Feed.Add(Step("tools")); f.Then = w => w.ForPicture("question");
        f = add("23_close_update"); f.Feed.Add("{\"t\":\"plan\",\"edition\":\"friend\",\"update\":true,\"steps\":[]}"); f.Feed.Add(Result("copy")); f.Feed.Add(Step("tools")); f.Then = w => w.ForPicture("question");
        f = add("23_close_at_browser"); f.Feed.Add(Step("start")); f.Feed.Add(Result("start")); f.Feed.Add(Ask("ext_intro")); f.Then = w => w.ForPicture("question");
        return l;
    }

    static Wizard Make(Shot s)
    {
        var w = new Wizard(new Package { Problem = s.Problem, IsPublic = s.Public }, new List<string>(), null);
        w.Pretend(new NoInstaller());
        foreach (string f in s.Feed) w.Feed(Msg.Parse(f));
        if (s.Then != null) s.Then(w);
        return w;
    }

    public static int Run(string shots, string contrast)
    {
        try
        {
            var report = new List<object>();
            foreach (var s in All())
            {
                if (shots != null)
                    foreach (var size in new[] { new { D = "normal", W = 984.0, H = 677.0 }, new { D = "1366x768", W = 1366.0, H = 697.0 }, new { D = "small", W = 1077.0, H = 535.0 }, new { D = "least", W = 720.0, H = 460.0 } })
                    {
                        if (size.D == "least" && !s.Name.EndsWith("gb")) continue;      // the smallest window the setup allows
                        var w = Make(s);
                        w.Scale(size.W, size.H);
                        Settle(w.Root, size.W, size.H);
                        Directory.CreateDirectory(Path.Combine(shots, size.D));
                        Save(w.Root, size.W, size.H, Path.Combine(shots, size.D, s.Name + ".png"));
                    }
                if (contrast != null) report.Add(Contrast.Page(s.Name, Make(s).Root));
            }
            if (contrast != null) File.WriteAllText(contrast, Json.Write(report), new UTF8Encoding(false));
            return 0;
        }
        catch (Exception e)
        {
            string where = contrast ?? Path.Combine(shots, "error.txt");
            File.WriteAllText(where + (contrast != null ? ".error.txt" : ""), e.ToString());
            return 3;
        }
    }

    public static void Settle(FrameworkElement e, double w, double h)
    {
        for (int i = 0; i < 2; i++)
        {
            e.Measure(new Size(w, h)); e.Arrange(new Rect(0, 0, w, h)); e.UpdateLayout();
            e.Dispatcher.Invoke(DispatcherPriority.ContextIdle, new Action(() => { }));
        }
    }
    public static BitmapSource Draw(FrameworkElement e, double w, double h, double scale)
    {
        var v = new DrawingVisual();
        using (var c = v.RenderOpen()) c.DrawRectangle(new VisualBrush(e) { Stretch = Stretch.None, AlignmentX = AlignmentX.Left, AlignmentY = AlignmentY.Top, ViewboxUnits = BrushMappingMode.Absolute, Viewbox = new Rect(0, 0, w, h) }, null, new Rect(0, 0, w, h));
        var b = new RenderTargetBitmap((int)(w * scale), (int)(h * scale), 96 * scale, 96 * scale, PixelFormats.Pbgra32);
        b.Render(v);
        return b;
    }
    public static void Save(FrameworkElement e, double w, double h, string file)
    {
        var png = new PngBitmapEncoder();
        png.Frames.Add(BitmapFrame.Create(Draw(e, w, h, 1)));
        using (var f = File.Create(file)) png.Save(f);
    }
}

/// Measured on the drawn page, not on what the styles say: every text is made invisible, the page is drawn, and each
/// text's colour is held against every pixel that lies behind it.
static class Contrast
{
    class Row { public FrameworkElement El; public string Text; public Color Ink; public double Size; public bool Drawing; }

    public static object Page(string name, Grid root)
    {
        double low = 99, small = 99; string lowText = "", smallText = "", lowState = "";
        foreach (string state in new[] { "normal", "hover", "pressed", "off" })
        {
            Force(root, state);
            Checks.Settle(root, 984, 1700);                  // tall, so nothing is scrolled out of sight
            var rows = new List<Row>();
            var question = (Grid)root.FindName("Question");
            Collect(question.Visibility == Visibility.Visible ? question : root, rows, 1, false);
            var hidden = rows.Select(r => new { r.El, Old = r.El.Opacity }).ToList();
            foreach (var h in hidden) h.El.Opacity = 0;
            Checks.Settle(root, 984, 1700);
            var picture = Checks.Draw(root, 984, 1700, 1);
            foreach (var h in hidden) h.El.Opacity = h.Old;
            byte[] px = new byte[984 * 1700 * 4];
            picture.CopyPixels(px, 984 * 4, 0);
            foreach (var r in rows)
            {
                Rect box = r.El.TransformToAncestor(root).TransformBounds(new Rect(r.El.RenderSize));
                for (int y = (int)Math.Max(0, box.Top + 1); y < Math.Min(1700, box.Bottom - 1); y++)
                    for (int x = (int)Math.Max(0, box.Left + 1); x < Math.Min(984, box.Right - 1); x++)
                    {
                        int i = (y * 984 + x) * 4;
                        double c = Ratio(r.Ink, px[i + 2], px[i + 1], px[i]);
                        if (c < low) { low = c; lowText = r.Text; lowState = state; }
                    }
                if (!r.Drawing && r.Size < small) { small = r.Size; smallText = r.Text; }
            }
        }
        return new Dictionary<string, object> { { "page", name }, { "contrast", Math.Round(low, 2) }, { "text", lowText }, { "state", lowState }, { "smallest", Math.Round(small, 1) }, { "smallest_text", smallText } };
    }

    /// Puts every button, box and choice into one state through the same properties the mouse sets.
    static void Force(DependencyObject at, string state)
    {
        for (int i = 0; i < VisualTreeHelper.GetChildrenCount(at); i++) Force(VisualTreeHelper.GetChild(at, i), state);
        if (!(at is ButtonBase || at is TextBox || at is PasswordBox)) return;
        var el = (UIElement)at;
        el.SetValue(KeyOf(typeof(UIElement), "IsMouseOverPropertyKey"), state == "hover" || state == "pressed");
        if (at is ButtonBase) el.SetValue(KeyOf(typeof(ButtonBase), "IsPressedPropertyKey"), state == "pressed");
        if (state == "off") el.IsEnabled = false;
    }
    static DependencyPropertyKey KeyOf(Type t, string field)
    {
        return (DependencyPropertyKey)t.GetField(field, BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public).GetValue(null);
    }

    static void Collect(DependencyObject at, List<Row> rows, double opacity, bool drawing)
    {
        var el = at as UIElement;
        if (el != null) { if (el.Visibility != Visibility.Visible) return; opacity *= el.Opacity; }
        if (at is Viewbox) drawing = true;
        var t = at as TextBlock;
        if (t != null)
        {
            if (t.ActualWidth < 1 || opacity <= 0) return;
            string all = new TextRange(t.ContentStart, t.ContentEnd).Text.Trim();
            if (all == "") return;
            foreach (Color c in Inks(t.Inlines).Concat(new[] { Of(t.Foreground) }).Distinct()) rows.Add(new Row { El = t, Text = all, Ink = Fade(c, opacity), Size = t.FontSize, Drawing = drawing });
            return;
        }
        var box = at as Control;
        if (at is TextBox || at is PasswordBox)
        {
            var inner = Find(at);                             // the part that holds the text, without the box's edge
            string text = at is TextBox ? ((TextBox)at).Text : "(dots)";
            if (inner != null && inner.ActualWidth > 0) rows.Add(new Row { El = inner, Text = "box: " + text, Ink = Of(box.Foreground), Size = box.FontSize });
            return;
        }
        for (int i = 0; i < VisualTreeHelper.GetChildrenCount(at); i++) Collect(VisualTreeHelper.GetChild(at, i), rows, opacity, drawing);
    }
    static FrameworkElement Find(DependencyObject at)
    {
        for (int i = 0; i < VisualTreeHelper.GetChildrenCount(at); i++)
        {
            var c = VisualTreeHelper.GetChild(at, i);
            if (c is ScrollContentPresenter) return (FrameworkElement)c;
            var f = Find(c);
            if (f != null) return f;
        }
        return null;
    }
    static IEnumerable<Color> Inks(InlineCollection all)
    {
        foreach (var i in all)
        {
            yield return Of(i.Foreground);
            var s = i as Span;
            if (s != null) foreach (var c in Inks(s.Inlines)) yield return c;
        }
    }
    static Color Of(Brush b) { return ((SolidColorBrush)b).Color; }
    static Color Fade(Color c, double o) { c.A = (byte)(c.A * o); return c; }
    static double Ratio(Color ink, byte r, byte g, byte b)
    {
        double a = ink.A / 255.0;
        double x = Light(ink.R * a + r * (1 - a), ink.G * a + g * (1 - a), ink.B * a + b * (1 - a)), y = Light(r, g, b);
        return (Math.Max(x, y) + 0.05) / (Math.Min(x, y) + 0.05);
    }
    static double Light(double r, double g, double b) { return 0.2126 * Lin(r) + 0.7152 * Lin(g) + 0.0722 * Lin(b); }
    static double Lin(double c) { c /= 255; return c <= 0.04045 ? c / 12.92 : Math.Pow((c + 0.055) / 1.055, 2.4); }
}

/// A run without hands. The file is JSON:
///   {"pages": {"pin": ["type:ABCD-2345"], "ext_intro": ["click:skip"], "install": ["close"]}, "report": "out.json",
///    "shots": "dir", "timeout": 120}
/// Each time a page shows, its next entry is used: "type:x" fills the box and presses the main button, "click:name"
/// presses that button, "a|b" does one after the other, "wait:3" waits that many seconds, "close" closes the window,
/// "break" is an error in the window. Without an entry the main button is pressed. Web pages, the clipboard, Relay itself
/// and its sign-in tasks are only noted, never opened.
class Script
{
    readonly Dictionary<string, List<string>> pages = new Dictionary<string, List<string>>();
    readonly string report, shots;
    readonly int timeout;
    readonly List<object> seen = new List<object>();
    public readonly List<string> Opened = new List<string>(), Copied = new List<string>(), Started = new List<string>();
    public readonly List<object> Reports = new List<object>();      // the problem reports it would send
    public string Clip = "";                          // stands in for the clipboard
    public int Cleared;
    Wizard w;
    int serial;

    public Script(string file)
    {
        var m = Msg.Parse(File.ReadAllText(file));
        var all = Json.Parse(File.ReadAllText(file));
        object o;
        if (all.TryGetValue("pages", out o))
            foreach (var k in (Dictionary<string, object>)o) pages[k.Key] = ((System.Collections.IEnumerable)k.Value).Cast<object>().Select(Convert.ToString).ToList();
        report = m.S("report"); shots = m.S("shots");
        timeout = m.N("timeout") == 0 ? 120 : m.N("timeout");
    }

    public void Attach(Wizard wizard)
    {
        w = wizard;
        w.Shown = name =>
        {
            int mine = ++serial;
            w.Root.Dispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle, new Action(() => { if (mine == serial) Act(name); }));
        };
        w.Closed += c => Write(c);
        var t = new DispatcherTimer { Interval = TimeSpan.FromSeconds(timeout) };
        t.Tick += (s, e) => { t.Stop(); w.EndInstaller(); Write(4); Environment.Exit(4); };
        t.Start();
    }

    void Act(string name)
    {
        seen.Add(new Dictionary<string, object> { { "page", name }, { "text", w.AllText() } });
        if (shots != "")
        {
            Directory.CreateDirectory(shots);
            Checks.Save(w.Root, 984, 677, Path.Combine(shots, seen.Count.ToString("00") + "_" + name + ".png"));
        }
        List<string> todo;
        string next = pages.TryGetValue(name, out todo) && todo.Count > 0 ? todo[0] : null;
        if (next != null) todo.RemoveAt(0);
        else next = name == "done" || name == "failed" || name.StartsWith("no_pack") ? "click:close" : "click:primary";
        Do(next.Split('|').ToList());
    }
    void Do(List<string> all)
    {
        while (all.Count > 0)
        {
            string one = all[0];
            all.RemoveAt(0);
            if (one.StartsWith("wait:"))
            {
                var t = new DispatcherTimer { Interval = TimeSpan.FromSeconds(int.Parse(one.Substring(5))) };
                t.Tick += (s, e) => { t.Stop(); Do(all); };
                t.Start();
                return;
            }
            if (one == "close") w.Close();
            else if (one.StartsWith("type:")) { w.Type(one.Substring(5)); w.Press("primary"); }
            else if (one.StartsWith("click:")) w.Press(one.Substring(6));
            else if (one.StartsWith("clip:")) Clip = one.Substring(5);
            else if (one == "break") throw new InvalidOperationException("made up by the script");      // a window error
        }
    }

    void Write(int code)
    {
        if (report == "") return;
        File.WriteAllText(report, Json.Write(new Dictionary<string, object> { { "code", code }, { "pages", seen }, { "opened", Opened }, { "copied", Copied }, { "started", Started }, { "cleared", Cleared }, { "reports", Reports }, { "details", w.DetailText() } }), new UTF8Encoding(false));
    }
}

/// What the checks may do to the window: the same as a person, plus reading it.
partial class Wizard
{
    public void Type(string text)
    {
        foreach (var e in Everything(Root))
        {
            if (e is KeyBox) { ((KeyBox)e).Value = text; return; }
            if (e is TextBox && !((TextBox)e).IsReadOnly) { ((TextBox)e).Text = text; return; }
        }
    }
    /// Presses a button that is there and switched on. Nothing happens otherwise, as for a person.
    public bool Press(string name)
    {
        foreach (var e in Everything(question.Visibility == Visibility.Visible ? question : Root))
        {
            var b = e as ButtonBase;
            if (b == null || !b.IsEnabled || !name.Equals(b.Tag)) continue;
            var t = b as ToggleButton;
            if (t != null) t.IsChecked = !(t is RadioButton) && t.IsChecked == true ? false : true;
            else b.RaiseEvent(new RoutedEventArgs(ButtonBase.ClickEvent));
            return true;
        }
        return false;
    }
    public string AllText()
    {
        return string.Join("\n", Everything(question.Visibility == Visibility.Visible ? question : Root).OfType<TextBlock>().Select(t => new TextRange(t.ContentStart, t.ContentEnd).Text)
            .Concat(Everything(Root).OfType<Button>().Select(b => "[" + b.Content + "]")));
    }
    public string DetailText() { return Details(); }
    public void ForPicture(string what)
    {
        if (what == "prepare") ShowPrepare();
        else if (what == "browser_wait") ShowBrowserWait();
        else if (what == "check") ShowLastCheck();
        else if (what == "question") ShowQuestion();
        else if (what == "log") Log("  A line the installer wrote.");
        else if (what == "hourlog") { Log("  Too many tries from this network. Wait an hour and try again."); Log("  Relay was not activated, so I stopped. Nothing was installed or changed."); Log("Relay is NOT installed yet."); }
        else if (what == "pinlog") Log("  That PIN was not accepted. Check its characters.");
    }
    static IEnumerable<DependencyObject> Everything(DependencyObject at)
    {
        foreach (object o in LogicalTreeHelper.GetChildren(at))
        {
            var d = o as DependencyObject;
            if (d == null || (d is UIElement && ((UIElement)d).Visibility != Visibility.Visible)) continue;
            yield return d;
            foreach (var x in Everything(d)) yield return x;
        }
    }
}
