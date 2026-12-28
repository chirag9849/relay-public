# The glass over Stop (rule 262): while Claude answers, the app's Stop button sits where the voice button was. A small glass
# hatch lies on it: slide it up, then press Stop. The same look and timings as ext/stopguard.js and chip.css.
# Loaded by DeskHelper.ps1, which calls Watch each tick while Claude is in front and Off otherwise.
# Esc, the app's own stop key, is held while the glass is there: five presses open it, one more presses Stop. Nothing else presses it.
# Any fault, an old reading, another window on top: no glass, and Stop works as the app made it.
# Two threads of its own, so a slow tick or a busy app cannot freeze the glass over Stop: one reads the button's place, one draws.

Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase
Add-Type -ReferencedAssemblies PresentationFramework, PresentationCore, WindowsBase, System.Xaml, UIAutomationClient, UIAutomationTypes -TypeDefinition @'
using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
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
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(POINT p);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr h, uint what);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr h, int i);
    [DllImport("user32.dll")] static extern int SetWindowLong(IntPtr h, int i, int v);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int w, int hh, uint flags);
    [DllImport("user32.dll")] static extern IntPtr SetCapture(IntPtr h);
    [DllImport("user32.dll")] static extern bool ReleaseCapture();
    [DllImport("user32.dll")] static extern bool RegisterHotKey(IntPtr h, int id, uint mods, uint key);
    [DllImport("user32.dll")] static extern bool UnregisterHotKey(IntPtr h, int id);
    [StructLayout(LayoutKind.Sequential)] struct POINT { public int X, Y; }

    const double Pad = 6;                // px of glass round Stop
    const double Full = 34, LetGo = 0.55;      // px of upward drag that open it fully; let go past this part of the way and it opens
    const int Presses = 5, GapMs = 1500; // keys: so many in a row open it; a longer pause starts again
    static readonly string[] Keys = { "Esc", "Enter", "Space" };      // the last two only while Stop itself has the keyboard
    static readonly uint[] Codes = { 0x1B, 0x0D, 0x20 };
    const int StaleMs = 1500;            // a reading older than this is not trusted: no glass
    static readonly uint Me = (uint)Process.GetCurrentProcess().Id;
    readonly int openMs;
    readonly bool tests;                 // the stand-in lets clicks through and may not be in front: those two looks are left out
    readonly object gate = new object();
    readonly ManualResetEvent on = new ManualResetEvent(false);
    AutomationElement box, page;
    IntPtr app;
    Rect stop = Rect.Empty;
    int readAt;
    Dispatcher ui;
    Window win;
    IntPtr hwnd;
    double k = 1;                        // physical pixels per WPF unit
    HatchGlass glass;
    Popup tip;                           // the hint: a window of its own, so that a click on it goes to the app
    TextBlock say;
    volatile string hint = "";
    DispatcherTimer guard, shut;
    bool shown, open, drag, over, dead;
    int startY, n;                       // n: presses so far
    readonly bool[] held = new bool[3];
    volatile int want;                   // how many of Keys to hold: 0 while the keyboard is anywhere but the message box, the page or Stop
    volatile bool press;                 // Stop is to be pressed, by the reading thread

    public string State { get { return dead ? "dead" : !shown ? "hidden" : open ? "open" : drag ? "drag" : "closed"; } }
    public int[] StopRect { get { lock (gate) { return stop.IsEmpty ? null : new int[] { (int)stop.X, (int)stop.Y, (int)stop.Width, (int)stop.Height }; } } }

    public string Hint { get { return hint; } }
    public int Held { get { int c = 0; foreach (bool b in held) if (b) c++; return c; } }

    public StopHatch(string title, int openMs, bool tests)
    {
        this.openMs = openMs; this.tests = tests;
        Thread draw = new Thread(delegate()
        {
            try { Build(title); ui.UnhandledException += delegate(object s, DispatcherUnhandledExceptionEventArgs e) { e.Handled = true; Die(); }; Dispatcher.Run(); }
            catch (Exception) { dead = true; }
        });
        draw.SetApartmentState(ApartmentState.STA); draw.IsBackground = true; draw.Start();
        Thread look = new Thread(Look); look.IsBackground = true; look.Start();
    }

    // Each tick while Claude is in front: the message box, its page (or the window) and the window's handle.
    public void Watch(AutomationElement box, AutomationElement page, IntPtr app)
    {
        lock (gate) { this.box = box; this.page = page; this.app = app; }
        on.Set();
    }
    public void Off() { on.Reset(); Report(Rect.Empty); }

    // ---- reading (never on the drawing thread: a busy app would hold it)

    void Report(Rect r)
    {
        bool change;
        lock (gate) { change = !r.IsEmpty || !stop.IsEmpty; stop = r; readAt = Environment.TickCount; }
        if (change && ui != null && !dead) ui.BeginInvoke(new Action(Follow));
    }

    void Look()
    {
        System.Windows.Automation.Condition stopName = new AndCondition(new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Button),
            new OrCondition(new PropertyCondition(AutomationElement.NameProperty, "Stop"), new PropertyCondition(AutomationElement.NameProperty, "Stop response")));
        AutomationElement known = null, card = null, found = null;
        while (!dead)
        {
            on.WaitOne();
            int rest = 120;
            try
            {
                bool go = press; press = false;
                AutomationElement b, p;
                lock (gate) { b = box; p = page; }
                if (!ReferenceEquals(b, known)) { known = b; card = null; found = null; }
                if (found == null)
                {
                    Stopwatch sw = Stopwatch.StartNew();
                    Rect r = b.Current.BoundingRectangle;
                    if (card == null) card = CardOf(b, r);
                    foreach (AutomationElement e in (card ?? p).FindAll(TreeScope.Descendants, stopName)) if (Beside(e.Current.BoundingRectangle, r)) { found = e; break; }
                    rest = Math.Max(250, (int)(20 * sw.ElapsedMilliseconds));
                }
                Rect at = Rect.Empty;
                if (found != null)
                {
                    rest = 120;
                    at = found.Current.BoundingRectangle;
                    if (!found.Current.Name.StartsWith("Stop") || at.IsEmpty || at.Width < 12 || at.Width > 200 || at.Height < 12 || at.Height > 100) { found = null; at = Rect.Empty; }
                    else
                    {
                        if (go) ((InvokePattern)found.GetCurrentPattern(InvokePattern.Pattern)).Invoke();
                        want = b.Current.HasKeyboardFocus || p.Current.HasKeyboardFocus ? 1 : found.Current.HasKeyboardFocus ? 3 : 0;      // a menu or dialog: its Esc stays its own
                    }
                }
                Report(on.WaitOne(0) ? at : Rect.Empty);
            }
            catch (Exception) { found = null; card = null; Report(Rect.Empty); }      // the button or the box went away
            Thread.Sleep(rest);
        }
    }

    // The message box's own card, a few elements of the page's thousands: a look there takes 1 to 3 ms (the page: 45). null: none.
    static AutomationElement CardOf(AutomationElement b, Rect r)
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

    void Build(string title)
    {
        glass = new HatchGlass();
        win = new Window { Title = title, WindowStyle = WindowStyle.None, AllowsTransparency = true, Background = null, ShowInTaskbar = false, ShowActivated = false,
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
        ui = Dispatcher.CurrentDispatcher;
    }

    void Follow()
    {
        Rect r; int age; IntPtr a;
        lock (gate) { r = stop; age = unchecked(Environment.TickCount - readAt); a = app; }
        if (dead || r.IsEmpty || age > StaleMs || !Clear(r, a)) { Hide(); return; }
        double w = r.Width / k + 2 * Pad + HatchGlass.Left + HatchGlass.Right, h = r.Height / k + 2 * Pad + HatchGlass.Top + HatchGlass.Bottom;
        if (win.Width != w) win.Width = w;
        if (win.Height != h) win.Height = h;
        SetWindowPos(hwnd, IntPtr.Zero, (int)Math.Round(r.X - (HatchGlass.Left + Pad) * k), (int)Math.Round(r.Y - (HatchGlass.Top + Pad) * k), 0, 0, 0x0001 | 0x0004 | 0x0010);      // place only
        if (!shown) { Rest(); win.Show(); shown = true; guard.Start(); }
        Hold(want);
    }

    // Claude in front, and nothing of another program on Stop. The glass itself hides what is under it, so a point just below it is looked at too.
    bool Clear(Rect r, IntPtr a)
    {
        if (tests) return true;
        return GetForegroundWindow() == a && !IsIconic(a) && Ours(r.X + r.Width / 2, r.Y + r.Height / 2, a) && Ours(r.X + r.Width / 2, r.Bottom + (Pad + 3) * k, a);
    }
    static bool Ours(double x, double y, IntPtr a)
    {
        IntPtr h = GetAncestor(WindowFromPoint(new POINT { X = (int)x, Y = (int)y }), 2);
        uint pid;
        return h == a || (GetWindowThreadProcessId(h, out pid) != 0 && pid == Me);
    }

    // Windows gives a held key to the glass, not to the app; one that another program owns stays with it. Tests take F22 to F24 with
    // Ctrl, Alt, Shift and Win instead: a hot key is taken for every desktop, his too.
    void Hold(int count)
    {
        for (int i = 0; i < 3; i++)
            if (held[i] != (i < count)) held[i] = held[i] ? !UnregisterHotKey(hwnd, i) : RegisterHotKey(hwnd, i, tests ? 0x400Fu : 0x4000u, tests ? 0x87u - (uint)i : Codes[i]);
    }

    void Hide() { guard.Stop(); Hold(0); if (!shown) return; shown = false; Rest(); win.Hide(); }
    void Die() { dead = true; try { Hold(0); win.Hide(); } catch (Exception) { } }

    // Flat and shut, with nothing moving.
    void Rest()
    {
        if (drag) { drag = false; ReleaseCapture(); }
        open = false; over = false; n = 0; press = false; shut.Stop(); ClickThrough(hwnd, false); Quiet();
        foreach (DependencyProperty p in new DependencyProperty[] { HatchGlass.AngleProperty, HatchGlass.ShiftProperty, HatchGlass.GlowProperty }) glass.BeginAnimation(p, null);
        glass.Angle = 0;
    }
    static void ClickThrough(IntPtr h, bool yes) { int x = GetWindowLong(h, -20); SetWindowLong(h, -20, yes ? x | 0x20 : x & ~0x20); }      // every click goes to the app

    static Duration Ms(int ms) { return TimeSpan.FromMilliseconds(SystemParameters.ClientAreaAnimation ? ms : 1); }      // Windows' "animation effects" off
    void Turn(double to, int ms, IEasingFunction ease) { glass.BeginAnimation(HatchGlass.AngleProperty, new DoubleAnimation(to, Ms(ms)) { EasingFunction = ease }); }

    void ShutIn(int ms) { shut.Stop(); shut.Interval = TimeSpan.FromMilliseconds(ms); shut.Start(); }
    void Say(string s) { say.Text = hint = s; tip.IsOpen = true; }
    void Quiet() { hint = ""; tip.IsOpen = false; }
    void Ways() { Say("Slide up to stop" + (held[0] ? ", or press " + Keys[0] + " " + Presses + " times" : "")); }
    void Over(bool yes)      // the mouse came onto the glass or left it
    {
        if (over == yes) return;
        over = yes;
        if (!shown || open || drag || n > 0) return;
        Turn(yes ? 13 : 0, 200, null);
        if (yes) Ways(); else Quiet();
    }

    void Open()
    {
        open = true; over = false; n = 0; ClickThrough(hwnd, true); Quiet();
        Turn(HatchGlass.OpenAngle, 420, new BackEase { Amplitude = 0.5, EasingMode = EasingMode.EaseOut });
        glass.BeginAnimation(HatchGlass.GlowProperty, new DoubleAnimation(0.2, 1, Ms(900)) { AutoReverse = true, RepeatBehavior = RepeatBehavior.Forever });
        ShutIn(openMs);
    }
    void Close()
    {
        shut.Stop(); open = false; n = 0; ClickThrough(hwnd, false); glass.BeginAnimation(HatchGlass.GlowProperty, new DoubleAnimation(0, Ms(150)));
        if (over) Ways(); else Quiet();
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
        if (open) press = true;
        else if (++n < Presses) { Turn(HatchGlass.OpenAngle * n / Presses, 150, null); Say(Keys[i] + " " + n + " of " + Presses); ShutIn(GapMs); }
        else { Open(); Say(Keys[i] + " once more stops Claude"); }
    }

    // The mouse as Windows sends it (y: pixels from the window's top), so the glass needs no focus.
    IntPtr Hook(IntPtr h, int msg, IntPtr wp, IntPtr lp, ref bool handled)
    {
        if (msg == 0x0312) { if (shown && !drag) Key((int)wp); return IntPtr.Zero; }      // WM_HOTKEY
        if (msg == 0x0021) { handled = true; return (IntPtr)3; }      // WM_MOUSEACTIVATE: MA_NOACTIVATE
        int y = unchecked((short)((long)lp >> 16));
        double part = Math.Max(0, Math.Min(1, (startY - y) / (Full * k)));
        if ((msg == 0x0201 || msg == 0x0203) && shown && !open) { drag = over = true; n = 0; shut.Stop(); startY = y; SetCapture(h); }
        else if (msg == 0x0200 && drag) { glass.BeginAnimation(HatchGlass.AngleProperty, null); glass.Angle = part * HatchGlass.OpenAngle; }
        else if (msg == 0x0200) Over(true);
        else if (msg == 0x02A3 && (!tests || wp != IntPtr.Zero)) Over(false);      // WM_MOUSELEAVE; Windows sends one after each posted move, the tests mark theirs
        else if (msg == 0x0202 && drag)
        {
            drag = false; ReleaseCapture();
            if (part >= LetGo) Open(); else if (part < 0.1) Refuse(); else Close();
        }
        else if (msg == 0x0215 && drag && lp != h) { drag = false; Close(); }      // the mouse was taken away in mid drag
        return IntPtr.Zero;
    }
}
'@
