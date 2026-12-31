# The glass over Stop (rule 262): while Claude answers, the app's Stop button sits where the voice button was. A small glass
# hatch lies on it: slide it up, then press Stop. The same look and timings as ext/stopguard.js and chip.css.
# Loaded by DeskHelper.ps1, which calls Watch each tick while Claude is in front with a message box, and Off when Relay is paused. Between
# those calls the glass looks after itself, so a slow tick or a fault of the chip changes nothing.
# Esc, the app's own stop key, is held while the glass is there: five presses open it, one more presses Stop. Nothing else presses it.
# With a draft in the box the app shows Send in its place, and Esc still stops Claude: then the same count runs with no glass ("bare"),
# and after the fifth press Esc is let go for a while, so that the next one is the app's own.
# Once there, the glass goes only on proof: the answer ended, Send took Stop's place, another window covers Stop, or Claude's window is away.
# A reading that failed is no proof, and neither is another program in front while Stop can still be seen and clicked (29 Dec 2026: the
# glass left on any doubt, and that was the flicker). Without one good reading for 5 seconds it goes, and Stop works as the app made it.
# Two threads of its own, so a slow tick or a busy app cannot freeze the glass over Stop: one reads the button's place, one draws.
# Split view (31 Dec 2026): each message box on the page is a Pane with its own Stop and its own glass. The page is searched once for all of
# them. The keys are held once, for the chat that has the keyboard: that is the one the app's own Esc stops.

Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase
Add-Type -ReferencedAssemblies PresentationFramework, PresentationCore, WindowsBase, System.Xaml, UIAutomationClient, UIAutomationTypes -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Threading;

// The drawing. Every point is given flat on the glass (x from its left, y down from the hinge) and turned round the hinge.
public class HatchGlass : FrameworkElement
{
    public const double Left = 16, Top = 66, Right = 16, Bottom = 12;      // room round the glass: it swings up
    public const double OpenAngle = 152;
    static DependencyProperty Dp(string n) { return DependencyProperty.Register(n, typeof(double), typeof(HatchGlass), new FrameworkPropertyMetadata(0.0, FrameworkPropertyMetadataOptions.AffectsRender)); }
    public static readonly DependencyProperty AngleProperty = Dp("Angle"), ShiftProperty = Dp("Shift"), GlowProperty = Dp("Glow");
    public double Angle { get { return (double)GetValue(AngleProperty); } set { SetValue(AngleProperty, value); } }
    double w, h;

    static Brush Solid(byte a, byte r, byte g, byte b) { Brush s = new SolidColorBrush(Color.FromArgb(a, r, g, b)); s.Freeze(); return s; }
    public static readonly Brush Dark = Solid(255, 0x16, 0x18, 0x1d), Yellow = Solid(255, 0xff, 0xd2, 0x1f), White = Solid(217, 255, 255, 255), Red = Solid(255, 0xff, 0x4a, 0x3d);

    Point At(double x, double y)
    {
        double a = Angle * Math.PI / 180, s = 190 / (190 - y * Math.Sin(a));      // chip.css: perspective 190px
        return new Point(Left + w / 2 + (x - w / 2) * s, Top + h / 2 + (y * Math.Cos(a) - h / 2) * s);
    }
    Geometry Shape(params double[] xy)
    {
        StreamGeometry g = new StreamGeometry();
        using (StreamGeometryContext c = g.Open())
            for (int i = 0; i < xy.Length; i += 2) if (i == 0) c.BeginFigure(At(xy[0], xy[1]), true, true); else c.LineTo(At(xy[i], xy[i + 1]), true, true);
        g.Freeze();
        return g;
    }
    Geometry Rounded(double x0, double y0, double x1, double y1, double r)
    {
        double[] p = new double[40]; int n = 0;
        for (int corner = 0; corner < 4; corner++)
        {
            double cx = corner == 0 || corner == 3 ? x1 - r : x0 + r, cy = corner < 2 ? y0 + r : y1 - r;
            for (int i = 0; i <= 4; i++) { double t = (corner * 90 + i * 22.5) * Math.PI / 180; p[n++] = cx + r * Math.Cos(t); p[n++] = cy - r * Math.Sin(t); }
        }
        return Shape(p);
    }

    protected override void OnRender(DrawingContext dc)
    {
        w = ActualWidth - Left - Right; h = ActualHeight - Top - Bottom;
        if (w < 10 || h < 10) return;
        double glow = (double)GetValue(GlowProperty);
        dc.DrawRectangle(Solid(1, 0, 0, 0), null, new Rect(Left, Top, w, h));      // cannot be seen, but keeps clicks off Stop while the glass is part way up
        if (glow > 0)      // round the free Stop button
        {
            Rect r = new Rect(Left + 4, Top + 4, w - 8, h - 8);
            dc.PushOpacity(0.3 * glow); dc.DrawRoundedRectangle(null, new Pen(Red, 6), r, 10, 10); dc.Pop();
            dc.PushOpacity(0.5 + 0.5 * glow); dc.DrawRoundedRectangle(null, new Pen(Red, 2), r, 9, 9); dc.Pop();
        }
        dc.PushTransform(new TranslateTransform((double)GetValue(ShiftProperty), 0));
        Geometry pane = Rounded(0, 0, w, h, 9);
        dc.DrawGeometry(new LinearGradientBrush(Color.FromArgb(77, 255, 72, 60), Color.FromArgb(41, 255, 40, 40), 90), null, pane);
        dc.PushClip(pane);
        double lean = h * 0.53;      // the glare leans as in chip.css (118 degrees)
        dc.DrawGeometry(Solid(84, 255, 255, 255), null, Shape(w * .30 + lean / 2, 0, w * .48 + lean / 2, 0, w * .48 - lean / 2, h, w * .30 - lean / 2, h));
        dc.DrawGeometry(Solid(46, 255, 255, 255), null, Shape(w * .62 + lean / 2, 0, w * .70 + lean / 2, 0, w * .70 - lean / 2, h, w * .62 - lean / 2, h));
        dc.DrawGeometry(Yellow, null, Shape(0, 0, w, 0, w, 7, 0, 7));
        for (double x = 0; x < w + 7; x += 14) dc.DrawGeometry(Dark, null, Shape(x, 0, x + 7, 0, x, 7, x - 7, 7));
        dc.Pop();
        dc.DrawGeometry(null, new Pen(Dark, 2), pane);
        dc.DrawGeometry(null, new Pen(Solid(110, 255, 255, 255), 1), Rounded(1.5, 1.5, w - 1.5, h - 1.5, 8));
        dc.DrawGeometry(White, null, Rounded(w / 2 - 7, h - 7, w / 2 + 7, h - 4, 1.5));
        dc.Pop();
    }
}

public class StopHatch
{
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool GetCursorPos(out POINT p);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(POINT p);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr h, int i);
    [DllImport("user32.dll")] static extern int SetWindowLong(IntPtr h, int i, int v);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int w, int hh, uint flags);
    [DllImport("user32.dll")] static extern IntPtr SetCapture(IntPtr h);
    [DllImport("user32.dll")] static extern bool ReleaseCapture();
    [DllImport("user32.dll")] static extern bool RegisterHotKey(IntPtr h, int id, uint mods, uint key);
    [DllImport("user32.dll")] static extern bool UnregisterHotKey(IntPtr h, int id);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr h, uint which);
    [DllImport("user32.dll")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr c);
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr h, int what, out int v, int size);
    [DllImport("user32.dll")] static extern IntPtr GetKeyboardLayout(uint thread);
    [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LASTINPUT i);
    [StructLayout(LayoutKind.Sequential)] struct POINT { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] struct RECT { public int L, T, R, B; }
    [StructLayout(LayoutKind.Sequential)] struct LASTINPUT { public int Size, At; }

    const double Pad = 6;                // px of glass round Stop
    const double Full = 34, LetGo = 0.55;      // px of upward drag that open it fully; let go past this part of the way and it opens
    const int Presses = 5, GapMs = 1500; // keys: so many in a row open it; a longer pause starts again
    const double Lift = 12;              // degrees per press: near 90 the glass is seen edge on and looks gone
    static readonly string[] Keys = { "Esc", "Enter", "Space" };      // the last two only while Stop itself has the keyboard
    static readonly uint[] Codes = { 0x1B, 0x0D, 0x20 };
    const int StaleMs = 5000;            // no good reading for this long: no glass
    static readonly uint Me = (uint)Process.GetCurrentProcess().Id;
    readonly string title;
    readonly int openMs;
    readonly bool tests;                 // the stand-in lets clicks through and may not be in front: those two looks are left out
    readonly object gate = new object();
    readonly ManualResetEvent on = new ManualResetEvent(false);
    AutomationElement box, page;
    IntPtr app;
    volatile int stirred;               // when the page last changed under it: for 3 s after that it is searched more often
    volatile bool dead;
    Dispatcher ui;
    volatile Pane[] panes = new Pane[0];      // left to right; replaced whole, never changed
    Pane aim;                            // the one whose Stop the keys are for
    int want;                            // how many of Keys to hold
    Pane toldAim; int told;              // both, as the drawing thread was last told
    // All that is read of one part, in one question to the app instead of one for each word of it.
    static readonly CacheRequest All = Ask(AutomationElement.NameProperty, AutomationElement.BoundingRectangleProperty, AutomationElement.HasKeyboardFocusProperty, AutomationElement.ControlTypeProperty, AutomationElement.IsOffscreenProperty);
    static readonly CacheRequest AllOfBox = Ask(AutomationElement.BoundingRectangleProperty, AutomationElement.HasKeyboardFocusProperty, ValuePattern.ValueProperty);
    static CacheRequest Ask(params AutomationProperty[] what) { CacheRequest q = new CacheRequest(); foreach (AutomationProperty p in what) q.Add(p); return q; }
    static readonly string[] StopNames = { "Stop", "Stop response" };      // exact: "Stop dictation", "Stop all" and "Stop this task" are others
    static System.Windows.Automation.Condition Called(string n) { return new PropertyCondition(AutomationElement.NameProperty, n); }
    static readonly System.Windows.Automation.Condition StopOrSend = new AndCondition(new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Button),
        new OrCondition(Called(StopNames[0]), Called(StopNames[1]), Called("Send"), Called("Send message")));
    static readonly System.Windows.Automation.Condition Recording = new OrCondition(Called("Stop dictation"), Called("Finish dictation"));      // the microphone button's name meanwhile
    const string Sign = "Claude is responding";      // the app's screen reader text while it answers
    static readonly string[] BoxNames = { "Write your prompt to Claude", "Prompt" };      // as in DeskHelper.ps1, Get-Composer
    static readonly System.Windows.Automation.Condition Parts = new OrCondition(StopOrSend,
        new AndCondition(new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Edit), new OrCondition(Called(BoxNames[0]), Called(BoxNames[1]))),
        new AndCondition(new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Text), Called(Sign)));
    int signAt;                          // when to search the page next; 0: now

    // With several glasses: their states from left to right, "closed|open"; their places one after the other.
    public string State
    {
        get
        {
            if (dead) return "dead";
            string s = string.Join("|", Array.ConvertAll(Array.FindAll(panes, delegate(Pane q) { return q.Shown; }), delegate(Pane q) { return q.State; }));
            return s == "" ? "hidden" : s;
        }
    }
    public int[] StopRect
    {
        get
        {
            List<int> all = new List<int>();
            lock (gate) foreach (Pane q in panes) if (!q.Stop.IsEmpty) all.AddRange(new int[] { (int)q.Stop.X, (int)q.Stop.Y, (int)q.Stop.Width, (int)q.Stop.Height });
            return dead || all.Count == 0 ? null : all.ToArray();
        }
    }
    public string Hint { get { foreach (Pane q in panes) if (q.Hint != "") return q.Hint; return ""; } }
    public int Held { get { int c = 0; foreach (Pane q in panes) c += q.Held; return c; } }

    public StopHatch(string title, int openMs, bool tests)
    {
        this.title = title; this.openMs = openMs; this.tests = tests;
        Thread look = new Thread(Look); look.IsBackground = true;
        Thread draw = new Thread(delegate()
        {
            try { RealPixels(); ui = Dispatcher.CurrentDispatcher; ui.UnhandledException += delegate(object s, DispatcherUnhandledExceptionEventArgs e) { e.Handled = true; Die(); }; look.Start(); Dispatcher.Run(); }
            catch (Exception) { dead = true; }
        });
        draw.SetApartmentState(ApartmentState.STA); draw.IsBackground = true; draw.Start();
    }

    // Each tick while Claude is in front: the message box, its page (or the window) and the window's handle.
    public void Watch(AutomationElement box, AutomationElement page, IntPtr app)
    {
        lock (gate) { this.box = box; this.page = page; this.app = app; }
        on.Set();
    }
    public void Off() { on.Reset(); Tell(); }
    void Stir() { stirred = Environment.TickCount; signAt = 0; }

    // When a search of the whole page that took ms may be done again: after times that long, or only soon times just after a change.
    int After(long ms, int soon, int times, int least, int most)
    {
        if (unchecked(Environment.TickCount - stirred) < 3000) { least = 150; times = soon; }
        return unchecked(Environment.TickCount + (int)Math.Max(Math.Min(times, 10) * ms, Math.Min(most, Math.Max(least, times * ms)))) | 1;
    }

    // ---- reading (never on the drawing thread: a busy app would hold it)

    // When he last touched the mouse or a key. The tests' clicks are no input of Windows: there, always now.
    int Touched()
    {
        LASTINPUT i = new LASTINPUT { Size = 8 };
        return tests || !GetLastInputInfo(ref i) ? Environment.TickCount : i.At;
    }
    // 0.1 s between two looks while he does something or the page has just changed, else up to 0.25 s: his next touch ends that wait.
    void Wait()
    {
        int t = Touched(), from = Environment.TickCount;
        bool calm = unchecked(from - t) > 1500 && unchecked(from - stirred) > 3000;
        Thread.Sleep(100);
        while (calm && Touched() == t && unchecked(Environment.TickCount - from) < 250) Thread.Sleep(50);
    }

    // The drawing thread hears of changes only.
    void Tell()
    {
        foreach (Pane q in panes) q.Report();
        bool change;
        lock (gate) { change = want != told || aim != toldAim; told = want; toldAim = aim; }
        if (change && !dead) ui.BeginInvoke(new Action(HoldKeys));
    }

    void Look()
    {
        AutomationElement known = null;            // the box as last given
        IntPtr where = IntPtr.Zero;                // and its window
        int recordAt = Environment.TickCount; bool records = false; // when to look for a recording again without a touch of his
        RealPixels();
        while (!dead)
        {
            on.WaitOne();
            int rest = 0;                          // 0: Wait's own pace
            try
            {
                AutomationElement b, p;
                IntPtr a;
                lock (gate) { b = box; p = page; a = app; }
                if (a != where) { Keep(new Pane[0]); where = a; known = null; }
                if (!There(a))      // nothing to see: the app is left alone
                {
                    foreach (Pane q in panes) q.Unseen();
                    Tell(); Wait(); continue;
                }
                if (!Array.Exists(panes, Answers) && !Front(a)) rest = 300;
                if (!Same(b, known))
                {
                    known = b;
                    if (!Array.Exists(panes, delegate(Pane q) { return Same(q.box, b); })) Stir();
                    if (panes.Length == 0) Keep(new Pane[] { new Pane(this, b) });
                }
                foreach (Pane q in panes) q.Read();
                if (signAt == 0 || unchecked(Environment.TickCount - signAt) >= 0) try { Scan(p, b); } catch (Exception) { }
                foreach (Pane q in panes) if (q.Settle(a)) rest = 60;
                // Its chat was closed. The last one stays: a question of Claude's may only have taken the box's place for a while.
                if (Array.Exists(panes, delegate(Pane q) { return !q.lost; })) Keep(Array.FindAll(panes, delegate(Pane q) { return !q.lost || Answers(q); }));

                Pane to = null; int hold = 0;
                // Only while a chat answers: it asks the app, and an idle look must cost nothing.
                if (Array.Exists(panes, Answers) && Front(a)) try { hold = KeysFor(p, out to); } catch (Exception) { }
                // It cannot be told which chat has the keyboard: the one that had it last, else one with a glass. That takes six presses too.
                if (to == null) to = aim != null && Answers(aim) ? aim : Array.Find(panes, delegate(Pane q) { return Answers(q) && !q.noGlass; }) ?? Array.Find(panes, Answers);
                int now = Environment.TickCount;
                if (to != aim) recordAt = now;
                if (to == null || !Answers(to)) hold = 0;
                // While he records, Esc is the app's own: it ends the recording, not the answer. A recording starts and ends with a touch.
                else if (unchecked(now - recordAt) >= 0)
                {
                    try { records = to.card != null && to.card.FindFirst(TreeScope.Descendants, Recording) != null; }
                    catch (Exception) { to.card = null; }      // gone stale while its Stop stayed: taken anew at the next look
                    recordAt = now + (unchecked(now - Touched()) < 1500 ? 250 : 1000);
                }
                lock (gate) { aim = to; want = records ? 0 : hold; }
            }
            catch (Exception) { }
            Tell();
            if (rest > 0) Thread.Sleep(rest); else Wait();
        }
    }
    static bool Answers(Pane q) { return !q.at.IsEmpty; }

    void Keep(Pane[] these)
    {
        foreach (Pane q in panes) if (Array.IndexOf(these, q) < 0) q.Drop();
        if (these.Length != panes.Length) last = null;      // whose chat has the keyboard is looked up anew
        panes = these;
    }

    // One question to the app for all glasses: the boxes, the buttons and the signs of the whole page (60 ms; a box's own card: 1 to 3).
    AutomationElementCollection Search(AutomationElement p)
    {
        Stopwatch sw = Stopwatch.StartNew();
        signAt = After(0, 0, 0, 1500, 5000);      // should the search fail
        AutomationElementCollection all;
        using (All.Activate()) all = p.FindAll(TreeScope.Descendants, Parts);
        signAt = unchecked(Environment.TickCount - stirred) < 15000 ? After(sw.ElapsedMilliseconds, 8, 100, 1500, 5000) : After(0, 0, 0, 30000, 30000);
        return all;
    }

    // Often just after Stop, a draft or a box's place changed, and each 30 s once nothing changed for 15 s: every way he starts an answer or
    // opens a chat beside this one is such a change, and on a slow PC one search holds Claude for 0.2 s.
    void Scan(AutomationElement p, AutomationElement b)
    {
        Stopwatch sw = Stopwatch.StartNew();
        List<AutomationElement> boxes = new List<AutomationElement>(), buttons = new List<AutomationElement>(), signs = new List<AutomationElement>();
        foreach (AutomationElement e in Search(p))
            if (e.Cached.ControlType == ControlType.Button) buttons.Add(e);
            else if (e.Cached.ControlType == ControlType.Text) signs.Add(e);
            else if (!e.Cached.BoundingRectangle.IsEmpty && (!e.Cached.IsOffscreen || e.Cached.HasKeyboardFocus || Same(e, b))) boxes.Add(e);
        boxes.Sort(delegate(AutomationElement x, AutomationElement y) { return x.Cached.BoundingRectangle.X.CompareTo(y.Cached.BoundingRectangle.X); });

        // A box that is new takes over the pane whose box went from the same place: that is another chat, or the app replaced its box.
        List<Pane> old = new List<Pane>(panes);
        Pane[] now = boxes.ConvertAll<Pane>(delegate(AutomationElement e) { return old.Find(delegate(Pane q) { return Same(q.box, e); }); }).ToArray();
        old.RemoveAll(delegate(Pane q) { return Array.IndexOf(now, q) >= 0; });
        for (int i = 0; i < now.Length; i++)
        {
            if (now[i] != null) { now[i].lost = false; now[i].r = boxes[i].Cached.BoundingRectangle; continue; }      // read with the buttons: while the chats are resized an older place would give one chat's Stop to the other
            Rect r = boxes[i].Cached.BoundingRectangle;
            now[i] = old.Find(delegate(Pane q) { return q.r.Left < r.Right && r.Left < q.r.Right; }) ?? new Pane(this, null);
            old.Remove(now[i]);
            now[i].Take(boxes[i], r);
            last = null;
        }
        foreach (Pane q in old) q.lost = true;
        old.InsertRange(0, now);
        Keep(old.ToArray());

        foreach (AutomationElement e in buttons)
        {
            Pane its = PaneAt(e.Cached.BoundingRectangle);
            if (its == null) continue;
            foreach (Pane q in panes) if (q != its && q.found != null && Same(q.found, e)) q.Unseen();      // taken for its own before this box was known
            if (!its.read) its.See(e);
        }
        if (panes.Length > 1) foreach (Pane q in now) q.Climb(p);
        foreach (AutomationElement e in signs)
        {
            Pane its = PaneOf(e);
            foreach (Pane q in panes) if (its == null || its == q) q.sign = e;
        }
        if (Array.Exists(panes, delegate(Pane q) { return q.card == null && q.stopAt.IsEmpty; }))      // no quick look there
        {
            int soon = After(sw.ElapsedMilliseconds, 3, 20, 250, 2000);
            if (unchecked(soon - signAt) < 0) signAt = soon;
        }
        foreach (Pane q in panes) if (!q.read) { q.read = true; if (q.stopAt.IsEmpty) q.Miss(); }
    }

    // The box a button belongs to: Stop and Send stand at the right end of their own, and a narrow pane's can be near the next box too.
    Pane PaneAt(Rect s)
    {
        Pane best = null; double least = 0;
        foreach (Pane q in panes)
        {
            if (!Beside(s, q.r)) continue;
            double far = Math.Abs(s.X + s.Width / 2 - q.r.Right) + Math.Abs(s.Y + s.Height / 2 - q.r.Bottom) + (q.lost ? 10000 : 0);
            if (best == null || far < least) { best = q; least = far; }
        }
        return best;
    }

    static string Id(AutomationElement e) { return string.Join(".", e.GetRuntimeId()); }
    // The pane e lies in: the first part above it that holds a box holds that one only. null: it holds several, or there is one pane.
    Pane PaneOf(AutomationElement e)
    {
        if (panes.Length < 2) return null;
        for (int i = 0; e != null && i < 60; i++, e = TreeWalker.RawViewWalker.GetParent(e))
        {
            string id = Id(e);
            Pane[] its = Array.FindAll(panes, delegate(Pane q) { return Array.IndexOf(q.above, id) >= 0; });
            if (its.Length > 0) return its.Length == 1 ? its[0] : null;
        }
        return null;
    }

    static bool Same(AutomationElement x, AutomationElement y)
    {
        try { return ReferenceEquals(x, y) || (x != null && y != null && Automation.Compare(x, y)); } catch (Exception) { return false; }
    }

    // His screens have different scales: this thread sees every place in the screen's own pixels.
    static void RealPixels() { try { SetThreadDpiAwarenessContext((IntPtr)(-4)); } catch (EntryPointNotFoundException) { } }

    // Read again; null: gone.
    static AutomationElement Fresh(AutomationElement e) { try { return e == null ? null : e.GetUpdatedCache(All); } catch (Exception) { return null; } }
    // Where the button is, as just read; Empty: gone, another button by now, or an odd size.
    static Rect Place(AutomationElement e)
    {
        if (e == null || Array.IndexOf(StopNames, e.Cached.Name) < 0) return Rect.Empty;
        Rect at = e.Cached.BoundingRectangle;
        return at.IsEmpty || at.Width < 12 || at.Width > 200 || at.Height < 12 || at.Height > 100 ? Rect.Empty : at;
    }
    // How many of Keys to hold, by where the keyboard is, and in which pane that is (null: cannot be told). A message box that was just
    // replaced, or whose place a question of Claude's took: none.
    int KeysFor(AutomationElement p, out Pane its)
    {
        foreach (Pane q in panes)
            if (q.seen != null && q.seen.Cached.HasKeyboardFocus)      // a "/" or "@" word at the end: its list closes with Esc
            {
                its = q;
                return Composes(app) || Regex.IsMatch(q.seen.GetCachedPropertyValue(ValuePattern.ValueProperty) as string ?? "", @"(^|\s)[/@]\S*$") ? 0 : 1;
            }
        its = null;
        int hold = 1;
        if (!p.Current.HasKeyboardFocus)
        {
            its = Array.Find(panes, delegate(Pane q) { return q.found != null && q.found.Cached.HasKeyboardFocus; });
            hold = its != null ? 3 : Elsewhere(p, out its);
        }
        return its != null ? (its.seen == null ? 0 : hold) : Array.Exists(panes, delegate(Pane q) { return q.seen == null; }) ? 0 : hold;
    }

    // The keyboard language may compose words (Chinese, Japanese, Korean, Vietnamese, Hindi and the other Indian ones): there Esc drops a
    // half typed word, and Windows does not tell whether one is open.
    static bool Composes(IntPtr a)
    {
        uint pid; int lang = (int)GetKeyboardLayout(GetWindowThreadProcessId(a, out pid)) & 0x3FF;
        return lang == 0x04 || lang == 0x11 || lang == 0x12 || lang == 0x2A || lang == 0x39 || (lang >= 0x45 && lang <= 0x4E);
    }

    // The keyboard is on something else: Esc is held there too (1), unless that thing or one it lies in, up to the page, has its own use
    // for Esc (0). Looked up once per change of focus (about 7 ms); a fault, a slow answer or a place outside the page: 0.
    static readonly ControlType[] OwnEsc = { ControlType.Menu, ControlType.MenuItem, ControlType.List, ControlType.ListItem, ControlType.ComboBox, ControlType.Edit, ControlType.Window, ControlType.Pane };
    AutomationElement last;
    int lastHold;
    Pane lastIn;
    int Elsewhere(AutomationElement p, out Pane its)
    {
        its = null;
        try
        {
            AutomationElement f = tests ? p.FindFirst(TreeScope.Descendants, new PropertyCondition(AutomationElement.HasKeyboardFocusProperty, true)) : AutomationElement.FocusedElement;
            if (last != null && Automation.Compare(f, last)) { its = lastIn; return lastHold; }
            want = lastHold = 0; last = f; lastIn = null;
            if (Array.IndexOf(BoxNames, f.Current.Name) >= 0 && f.Current.ControlType == ControlType.Edit) { signAt = 0; return 0; }      // a box not known yet: the page is searched once for it
            its = lastIn = PaneOf(f);
            CacheRequest q = new CacheRequest(); q.Add(AutomationElement.ControlTypeProperty);
            AutomationProperty dialog = AutomationProperty.LookupById(30174); if (dialog != null) q.Add(dialog);      // null before .NET 4.8
            Stopwatch sw = Stopwatch.StartNew();
            for (AutomationElement e = f.GetUpdatedCache(q); !Automation.Compare(e, p); e = TreeWalker.RawViewWalker.GetParent(e, q))
                if (sw.ElapsedMilliseconds > 300 || Array.IndexOf(OwnEsc, e.Cached.ControlType) >= 0 || (dialog != null && true.Equals(e.GetCachedPropertyValue(dialog)))) return 0;
            return lastHold = 1;
        }
        catch (Exception) { return 0; }
    }

    // The message box's own card, a few elements of the page's thousands: a look there takes 1 to 3 ms (the page: 45). null: none.
    public static AutomationElement CardOf(AutomationElement b, Rect r)
    {
        AutomationElement card = null, e = b;
        if (r.IsEmpty) return null;
        for (int i = 0; i < 14; i++)
        {
            e = TreeWalker.RawViewWalker.GetParent(e);
            if (e == null) break;
            Rect q = e.Current.BoundingRectangle;
            if (q.IsEmpty || q.Top < r.Top - 260 || q.Bottom > r.Bottom + 160) break;
            card = e;
        }
        return card;
    }
    static bool Beside(Rect s, Rect r)
    {
        if (s.IsEmpty || r.IsEmpty) return false;
        double x = s.X + s.Width / 2, y = s.Y + s.Height / 2;
        return x > r.Left - 60 && x < r.Right + 160 && y > r.Top - 60 && y < r.Bottom + 120;
    }

    // ---- drawing

    // Held once for all glasses: let go by the others first, or Windows would refuse them to the one they are for now.
    void HoldKeys()
    {
        Pane to; int count;
        lock (gate) { to = aim; count = Front(app) ? want : 0; }
        foreach (Pane q in panes) if (q != to) q.Aimed(null);
        if (to != null) to.Aimed(count);
    }
    void Die() { dead = true; foreach (Pane q in panes) try { q.Hide(); } catch (Exception) { } }

    bool Front(IntPtr a) { return tests || GetForegroundWindow() == a; }

    static bool There(IntPtr a) { return IsWindowVisible(a) && !IsIconic(a) && !Cloaked(a); }

    // Stop can be seen: Claude's window is on the screen, Stop lies inside it and no window above it, of another program, lies on Stop.
    static bool Clear(Rect r, IntPtr a)
    {
        if (!There(a)) return false;
        uint its = Owner(a);
        int x = (int)(r.X + r.Width / 2), y = (int)(r.Y + r.Height / 2), below = (int)r.Bottom + 12;      // below: clear of the glass itself
        RECT own;      // a chat of the split view can be pushed past the window's edge: a glass there would block what lies under it
        if (!GetWindowRect(a, out own) || x < own.L || x >= own.R || y < own.T || y >= own.B) return false;
        IntPtr z = a;
        for (int i = 0; i < 1000 && (z = GetWindow(z, 3)) != IntPtr.Zero; i++)      // 3: the next one up
        {
            RECT q;
            if (!IsWindowVisible(z) || !GetWindowRect(z, out q) || x < q.L || x >= q.R || y < q.T || y >= q.B || (GetWindowLong(z, -20) & 0x20) != 0 || Cloaked(z)) continue;
            uint pid = Owner(z);
            if (pid == Me || pid == its) continue;      // Claude's own small windows, such as a tooltip
            if (below < q.B && Owner(WindowFromPoint(new POINT { X = x, Y = below })) == its) continue;      // see-through, as the overlay of a graphics card is
            return false;
        }
        return true;
    }
    static uint Owner(IntPtr h) { uint pid; return GetWindowThreadProcessId(h, out pid) == 0 ? 0 : pid; }
    static bool Cloaked(IntPtr h) { int v; return DwmGetWindowAttribute(h, 14, out v, 4) == 0 && v != 0; }      // on another virtual desktop

    // One message box with its Stop and the glass over it.
    class Pane
    {
        readonly StopHatch all;

        // ---- the reading thread's

        public AutomationElement box, seen, card, found, sign;      // seen: the box as just read (null: it is gone); found: its Stop
        public string[] above = new string[0];      // every part of the page the box lies in
        public Rect r = Rect.Empty, at = Rect.Empty, stopAt, sendAt;      // the box and the glass, where they were last; Stop and Send as just read
        Rect was = Rect.Empty;                      // the box when its place last counted as changed
        public bool noGlass, read, lost;            // noGlass: Claude answers, but Send is where Stop was; read: looked for Stop this time; lost: the page has its box no more
        bool sending;
        int goodAt = Environment.TickCount, goneAt, missAt; // the last good reading; since when Stop is not found (0: it is there), and when that was last seen
        volatile AutomationElement current, press;  // the Stop button as last read; the one the reading thread is to press

        public Pane(StopHatch all, AutomationElement box) { this.all = all; this.box = box; all.ui.BeginInvoke(new Action(Build)); }

        public void Take(AutomationElement b, Rect place)
        {
            Shut();      // opened over one chat's Stop: not open over the next one's
            box = b; r = was = place; seen = card = found = sign = current = null; read = lost = false; stopAt = sendAt = Rect.Empty;
            all.stirred = Environment.TickCount;
        }
        public void Unseen() { current = found = null; at = stopAt = Rect.Empty; noGlass = false; goodAt = Environment.TickCount; }
        public void See(AutomationElement e)
        {
            if (!Place(e).IsEmpty) { found = e; stopAt = e.Cached.BoundingRectangle; } else if (Array.IndexOf(StopNames, e.Cached.Name) < 0) sendAt = e.Cached.BoundingRectangle;
        }

        // The quick look: Stop itself, the box, and without Stop the box's own card.
        public void Read()
        {
            read = false; stopAt = sendAt = Rect.Empty; seen = null;
            try
            {
                AutomationElement go = press; press = null;
                if (go != null && !Place(Fresh(go)).IsEmpty) ((InvokePattern)go.GetCurrentPattern(InvokePattern.Pattern)).Invoke();
                found = Fresh(found);
                stopAt = Place(found);
                bool had = card != null;
                try
                {
                    AutomationElement b = box.GetUpdatedCache(AllOfBox);
                    Rect q = b.Cached.BoundingRectangle;
                    if (q.IsEmpty) card = null; else { r = q; if (card == null) card = CardOf(b, r); }
                    seen = b;
                }
                catch (ElementNotAvailableException) { card = null; }
                if (had && card == null) { Shut(); all.Stir(); }      // another chat was opened
                if (was.IsEmpty) was = r;
                else if (Math.Abs(r.X - was.X) + Math.Abs(r.Width - was.Width) > 60)      // room was made for another chat, or one went: look once it stands still
                {
                    was = r; all.stirred = Environment.TickCount;
                    if (all.signAt != 0) all.signAt = unchecked(Environment.TickCount + 300) | 1;
                }
                if (stopAt.IsEmpty && card != null)
                {
                    found = null;
                    AutomationElementCollection parts;
                    using (All.Activate()) parts = card.FindAll(TreeScope.Descendants, StopOrSend);
                    foreach (AutomationElement e in parts) if (all.PaneAt(e.Cached.BoundingRectangle) == this) See(e);
                    read = true;
                    if (stopAt.IsEmpty) Miss();
                }
                else read = !stopAt.IsEmpty;
            }
            catch (Exception) { card = found = null; read = false; stopAt = Rect.Empty; }
        }

        // No Stop there. Whether Claude still answers (a draft waits, he dictates, or he has just sent) takes the sign; once found, only its
        // name is read again.
        public void Miss()
        {
            missAt = Environment.TickCount;
            if (goneAt == 0 || sending && sendAt.IsEmpty) { goneAt = missAt | 1; all.Stir(); }
            sending = !sendAt.IsEmpty;
            if (sending && !at.IsEmpty && !noGlass) { at = sendAt; noGlass = true; Report(); }      // Send is free at once, before any search
            if (sign == null) return;
            try { if (sign.Current.Name == Sign) return; } catch (Exception) { }
            sign = null; all.Stir();      // the app may only have replaced it
        }

        // What was read, made into the glass's place. True: Stop went just now, look again soon.
        public bool Settle(IntPtr a)
        {
            int now = Environment.TickCount;
            bool soon = false, answers = sign != null;
            if (!stopAt.IsEmpty) { at = stopAt; noGlass = false; goneAt = 0; }
            else if (read)
            {
                if (at.IsEmpty || noGlass || sending || unchecked(missAt - goneAt) > (answers ? 1000 : 200))      // not just the app redrawing its button; the search since then may have been slow
                {
                    noGlass = answers;
                    at = !answers ? Rect.Empty : sending ? sendAt : !at.IsEmpty || r.IsEmpty ? at : new Rect(r.Right - 35, r.Bottom, 35, 35);      // about where Send is
                }
                else soon = true;
            }
            else if (unchecked(now - goodAt) > StaleMs) { at = Rect.Empty; noGlass = false; }
            // Asked of the place just read, never of an old one: that one can stay covered long after Claude's window has moved.
            if (!at.IsEmpty && !Clear(at, a)) { at = Rect.Empty; noGlass = false; }
            if (read) { goodAt = now; current = found; }
            return soon;
        }

        public void Climb(AutomationElement p)
        {
            List<string> ids = new List<string>();
            try { for (AutomationElement e = box; e != null && ids.Count < 60; e = Automation.Compare(e, p) ? null : TreeWalker.RawViewWalker.GetParent(e)) ids.Add(Id(e)); } catch (Exception) { return; }
            above = ids.ToArray();
        }

        // The guard timer looks after a glass that is there; the drawing thread hears of changes only.
        public void Report()
        {
            Rect r = all.on.WaitOne(0) ? at : Rect.Empty;
            bool change;
            lock (all.gate) { change = r != Stop || noGlass != busy || (!shown && !r.IsEmpty); Stop = r; busy = noGlass; readAt = Environment.TickCount; }
            if (change && !all.dead) all.ui.BeginInvoke(new Action(Follow));
        }
        void Shut() { all.ui.BeginInvoke(new Action(delegate { if (shown) Rest(); })); }
        public void Drop() { Unseen(); all.ui.BeginInvoke(new Action(delegate { lock (all.gate) Stop = Rect.Empty; Hide(); win.Close(); })); }

        // ---- the drawing thread's; Stop, busy and readAt are handed over under the gate

        public Rect Stop = Rect.Empty;
        bool busy, bare;                     // busy: as read, bare: as shown
        int readAt;
        Window win;
        IntPtr hwnd;
        double k = 1;                        // physical pixels per WPF unit
        HatchGlass glass;
        Popup tip;                           // the hint: a window of its own, so that a click on it goes to the app
        TextBlock say;
        public volatile string Hint = "";
        DispatcherTimer guard, shut, mute;
        POINT mouse;                         // where the mouse was last, on the screen
        bool shown, open, drag, over;
        int startY, n;                       // n: presses so far
        readonly bool[] held = new bool[3];

        public bool Shown { get { return shown; } }
        public string State { get { return (bare ? "busy " : "") + (open ? "open" : drag ? "drag" : "closed"); } }
        public int Held { get { int c = 0; foreach (bool b in held) if (b) c++; return c; } }
        // The keys are for this Stop (count of them) or for another one's (null): what was counted here is void then.
        public void Aimed(int? count) { Hold(count != null && shown && !(bare && open) ? count.Value : 0); if (count == null && n > 0) Close(); }

        void Build()
        {
            glass = new HatchGlass();
            win = new Window { Title = all.title, WindowStyle = WindowStyle.None, AllowsTransparency = true, Background = null, ShowInTaskbar = false, ShowActivated = false,
                               Topmost = true, ResizeMode = ResizeMode.NoResize, Focusable = false, Content = glass, Cursor = System.Windows.Input.Cursors.Hand,
                               WindowStartupLocation = WindowStartupLocation.Manual, Width = 300, Height = 120 };
            hwnd = new WindowInteropHelper(win).EnsureHandle();
            SetWindowLong(hwnd, -20, GetWindowLong(hwnd, -20) | 0x08000000 | 0x80 | 0x8);      // no activation, tool window, topmost
            HwndSource src = HwndSource.FromHwnd(hwnd);
            k = src.CompositionTarget.TransformToDevice.M11;
            src.AddHook(Hook);
            say = new TextBlock { FontFamily = new FontFamily("Segoe UI"), FontSize = 12, Foreground = Brushes.White, Margin = new Thickness(8, 4, 8, 4) };
            // Above the glass and left of it, clear of its swing; a Popup keeps itself on the screen and never takes the focus.
            tip = new Popup { AllowsTransparency = true, StaysOpen = true, PlacementTarget = glass, Placement = PlacementMode.Left, PlacementRectangle = new Rect(HatchGlass.Left - 4, HatchGlass.Top - 32, 1, 1),
                              Child = new Border { Background = HatchGlass.Dark, BorderBrush = HatchGlass.Yellow, BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(7), Child = say } };
            tip.Opened += delegate { ClickThrough(((HwndSource)PresentationSource.FromVisual(tip.Child)).Handle, true); };
            guard = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(100) };
            guard.Tick += delegate { Follow(); };
            shut = new DispatcherTimer();
            shut.Tick += delegate { Close(); };
            mute = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(2600) };
            mute.Tick += delegate { Quiet(); };
        }

        void Follow()
        {
            Rect r; int age; IntPtr a; bool noGlass;
            lock (all.gate) { r = Stop; noGlass = busy; age = unchecked(Environment.TickCount - readAt); a = all.app; }
            if (all.dead || r.IsEmpty || age > StaleMs || !Clear(r, a)) { Hide(); all.HoldKeys(); return; }
            if (bare != noGlass) { bare = noGlass; if (shown) Rest(); glass.Opacity = bare ? 0 : 1; }
            double w = r.Width / k + 2 * Pad + HatchGlass.Left + HatchGlass.Right, h = r.Height / k + 2 * Pad + HatchGlass.Top + HatchGlass.Bottom;
            if (win.Width != w) win.Width = w;
            if (win.Height != h) win.Height = h;
            RECT was; int x = (int)Math.Round(r.X - (HatchGlass.Left + Pad) * k), y = (int)Math.Round(r.Y - (HatchGlass.Top + Pad) * k);
            if (!GetWindowRect(hwnd, out was) || was.L != x || was.T != y) SetWindowPos(hwnd, IntPtr.Zero, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010);      // place only
            if (!shown) { Rest(); win.Show(); shown = true; guard.Start(); }
            all.HoldKeys();
        }

        // Windows gives a held key to the glass, not to the app; one that another program owns stays with it. Tests take F22 to F24 with
        // Ctrl, Alt, Shift and Win instead: a hot key is taken for every desktop, his too.
        public void Hold(int count)
        {
            for (int i = 0; i < 3; i++)
                if (held[i] != (i < count)) held[i] = held[i] ? !UnregisterHotKey(hwnd, i) : RegisterHotKey(hwnd, i, all.tests ? 0x400Fu : 0x4000u, all.tests ? 0x87u - (uint)i : Codes[i]);
        }

        public void Hide() { guard.Stop(); Hold(0); if (!shown) return; shown = false; Rest(); win.Hide(); }

        // Flat and shut, with nothing moving.
        void Rest()
        {
            if (drag) { drag = false; ReleaseCapture(); }
            open = false; over = false; n = 0; press = null; shut.Stop(); ClickThrough(hwnd, bare); Quiet(); GetCursorPos(out mouse);
            foreach (DependencyProperty p in new DependencyProperty[] { HatchGlass.AngleProperty, HatchGlass.ShiftProperty, HatchGlass.GlowProperty }) glass.BeginAnimation(p, null);
            glass.Angle = 0;
        }
        static void ClickThrough(IntPtr h, bool yes) { int x = GetWindowLong(h, -20); SetWindowLong(h, -20, yes ? x | 0x20 : x & ~0x20); }      // every click goes to the app

        static Duration Ms(int ms) { return TimeSpan.FromMilliseconds(SystemParameters.ClientAreaAnimation ? ms : 1); }      // Windows' "animation effects" off
        void Turn(double to, int ms, IEasingFunction ease) { glass.BeginAnimation(HatchGlass.AngleProperty, new DoubleAnimation(to, Ms(ms)) { EasingFunction = ease }); }

        void ShutIn(int ms) { shut.Stop(); shut.Interval = TimeSpan.FromMilliseconds(ms); shut.Start(); }
        void Say(string s) { mute.Stop(); say.Text = Hint = s; tip.IsOpen = true; }
        void Quiet() { mute.Stop(); Hint = ""; tip.IsOpen = false; }
        void Ways() { mute.Stop(); Say("Slide up to stop" + (held[0] ? ", or press " + Keys[0] + " " + Presses + " times" : "")); mute.Start(); }      // goes by itself, mouse or no mouse
        void Over(bool yes)      // the mouse was moved on the glass or left it
        {
            bool same = over == yes;
            over = yes;
            if (!shown || open || drag || n > 0) return;
            if (!same) Turn(yes ? 13 : 0, 200, null);
            if (yes) Ways(); else Quiet();
        }

        void Open()
        {
            open = true; over = false; n = 0; ClickThrough(hwnd, true); Quiet();
            all.HoldKeys();
            Turn(HatchGlass.OpenAngle, 420, new BackEase { Amplitude = 0.5, EasingMode = EasingMode.EaseOut });
            glass.BeginAnimation(HatchGlass.GlowProperty, new DoubleAnimation(0.2, 1, Ms(900)) { AutoReverse = true, RepeatBehavior = RepeatBehavior.Forever });
            ShutIn(all.openMs);
        }
        void Close()
        {
            shut.Stop(); open = false; n = 0; ClickThrough(hwnd, bare); glass.BeginAnimation(HatchGlass.GlowProperty, new DoubleAnimation(0, Ms(150)));
            Quiet();
            Turn(0, 420, new BounceEase { Bounces = 2, Bounciness = 3.5, EasingMode = EasingMode.EaseOut });
        }
        void Refuse()
        {
            Turn(0, 100, null); Ways();
            DoubleAnimationUsingKeyFrames s = new DoubleAnimationUsingKeyFrames { Duration = Ms(340) };
            foreach (double v in new double[] { -3, 3, -3, 3, 0 }) s.KeyFrames.Add(new LinearDoubleKeyFrame(v));
            glass.BeginAnimation(HatchGlass.ShiftProperty, s);
        }
        void Key(int i)
        {
            if (open) { if (!bare) { press = current; Close(); } }      // shut at once: one more Esc must not stop the next answer
            else if (++n < Presses) { Turn(Lift * n, 150, null); Say(Keys[i] + " " + n + " of " + Presses); ShutIn(GapMs); }
            else { Open(); Say(Keys[i] + " once more to stop"); }
        }

        // The mouse as Windows sends it (y: pixels from the window's top), so the glass needs no focus.
        IntPtr Hook(IntPtr h, int msg, IntPtr wp, IntPtr lp, ref bool handled)
        {
            if (msg == 0x0312)      // WM_HOTKEY. He may have changed programs within the last 0.1 s; a test asks for that look with lp (Windows' own is never 0)
            {
                if ((!all.tests || lp != IntPtr.Zero) && GetForegroundWindow() != all.app) { Hold(0); if (!open) Close(); } else if (shown && !drag && all.aim == this) Key((int)wp);
                return IntPtr.Zero;
            }
            if (msg == 0x0021) { handled = true; return (IntPtr)3; }      // WM_MOUSEACTIVATE: MA_NOACTIVATE
            int y = unchecked((short)((long)lp >> 16));
            double part = Math.Max(0, Math.Min(1, (startY - y) / (Full * k)));
            if ((msg == 0x0201 || msg == 0x0203) && shown && !open) { drag = over = true; n = 0; shut.Stop(); startY = y; SetCapture(h); }
            else if (msg == 0x0200 && drag) { glass.BeginAnimation(HatchGlass.AngleProperty, null); glass.Angle = part * HatchGlass.OpenAngle; }
            else if (msg == 0x0200)      // Windows sends one too when the glass comes to a mouse left lying where Send was: that is no hover
            {
                RECT q; POINT was = mouse;
                GetWindowRect(h, out q); mouse.X = q.L + unchecked((short)(long)lp); mouse.Y = q.T + y;
                if (mouse.X != was.X || mouse.Y != was.Y) Over(true);
            }
            else if (msg == 0x02A3 && (!all.tests || wp != IntPtr.Zero)) Over(false);      // WM_MOUSELEAVE; Windows sends one after each posted move, the tests mark theirs
            else if (msg == 0x0202 && drag)
            {
                drag = false; ReleaseCapture();
                if (part >= LetGo) Open(); else if (part < 0.1) Refuse(); else Close();
            }
            else if (msg == 0x0215 && drag && lp != h) { drag = false; Close(); }      // the mouse was taken away in mid drag
            return IntPtr.Zero;
        }
    }
}
'@
