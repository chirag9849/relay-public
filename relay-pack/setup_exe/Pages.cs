// The pages: what each one says and which buttons it has. The words are for a person who knows nothing about models or
// keys: short sentences, one thing at a time, one clear button.
using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.CompilerServices;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Shapes;
using System.Windows.Threading;

/// The small pieces every page is made of.
static class Ui
{
    public static Grid Root;                           // for the styles and colours in RelaySetup.xaml
    public static Brush Colour(string key) { return (Brush)Root.FindResource(key); }

    /// Text that wraps. **two stars** make a part bold.
    public static TextBlock T(string text, double size = 15, string colour = "Soft", bool strong = false)
    {
        var t = new TextBlock { TextWrapping = TextWrapping.Wrap, FontSize = size, Foreground = Colour(colour), LineHeight = Math.Round(size * 1.42) };
        if (strong) t.FontWeight = FontWeights.SemiBold;
        string[] parts = text.Split(new[] { "**" }, StringSplitOptions.None);
        for (int i = 0; i < parts.Length; i++)
        {
            if (parts[i] == "") continue;
            var r = new Run(parts[i]);
            if (i % 2 == 1) { r.FontWeight = FontWeights.SemiBold; r.Foreground = Colour(colour == "Soft" || colour == "Dim" ? "Text" : colour); }
            t.Inlines.Add(r);
        }
        return t;
    }
    public static TA At<TA>(this TA e, double left, double top, double right = 0, double bottom = 0) where TA : FrameworkElement
    {
        e.Margin = new Thickness(left, top, right, bottom);
        return e;
    }
    public static StackPanel Stack(params UIElement[] all)
    {
        var s = new StackPanel();
        foreach (var e in all) if (e != null) s.Children.Add(e);
        return s;
    }
    public static StackPanel Row(params UIElement[] all) { var s = Stack(all); s.Orientation = Orientation.Horizontal; return s; }
    public static Border Card(UIElement inside, string back = "Card", string line = "Line", double pad = 20)
    {
        return new Border { Background = Colour(back), BorderBrush = Colour(line), BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(12), Padding = new Thickness(pad, pad - 3, pad, pad - 2), Child = inside };
    }
    /// Columns of the given widths ("a" as wide as its content, else a share).
    public static Grid Columns(string widths, params UIElement[] all)
    {
        var g = new Grid();
        string[] w = widths.Split(' ');
        for (int i = 0; i < all.Length; i++)
        {
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = w[i] == "a" ? GridLength.Auto : new GridLength(double.Parse(w[i], System.Globalization.CultureInfo.InvariantCulture), GridUnitType.Star) });
            Grid.SetColumn(all[i], i);
            g.Children.Add(all[i]);
        }
        return g;
    }
    public static ContentControl Drawing(string key, double height, double width = double.NaN)
    {
        return new ContentControl { ContentTemplate = Root.TryFindResource(key) as DataTemplate, Height = height, Width = width, Focusable = false, IsTabStop = false };
    }
    public static Button Button(Btn b, string style)
    {
        var x = new Button { Content = b.Text, Tag = b.Name, Style = (Style)Root.FindResource(style) };
        x.Click += (s, e) => b.Go();
        return x;
    }
    /// A round number, as in a list of steps.
    public static Border Number(int n, string back = "Raised", string line = "LineStrong", string text = "Text")
    {
        var t = T(n.ToString(), 15, text, true);
        t.HorizontalAlignment = HorizontalAlignment.Center; t.VerticalAlignment = VerticalAlignment.Center;
        return new Border { Width = 30, Height = 30, CornerRadius = new CornerRadius(15), Background = Colour(back), BorderBrush = Colour(line), BorderThickness = new Thickness(1), Child = t, VerticalAlignment = VerticalAlignment.Top };
    }
    public static Path Tick(string colour, double size, double thick = 2.4)
    {
        return new Path { Data = Geometry.Parse("M1,8 L6,13 L15,2"), Stroke = Colour(colour), StrokeThickness = thick, Width = size, Height = size, Stretch = Stretch.Uniform,
            StrokeStartLineCap = PenLineCap.Round, StrokeEndLineCap = PenLineCap.Round, StrokeLineJoin = PenLineJoin.Round, VerticalAlignment = VerticalAlignment.Center };
    }
    /// A numbered line of text.
    public static Grid Numbered(int n, UIElement text, string back = "Raised", string line = "LineStrong", string ink = "Text")
    {
        ((FrameworkElement)text).At(14, 3);
        return Columns("a 1", Number(n, back, line, ink), text);
    }
    /// A box that says what is wrong (kind "bad"), what to know ("warn") or a hint ("info").
    public static Border Panel(string kind, string title, string text, UIElement more = null)
    {
        string back = kind == "bad" ? "PinkBg" : kind == "warn" ? "AmberBg" : "Card", line = kind == "bad" ? "PinkLine" : kind == "warn" ? "AmberLine" : "Line";
        string ink = kind == "bad" ? "Pink" : kind == "warn" ? "Amber" : "BlueLight";
        var sign = T(kind == "info" ? "i" : "!", 17, ink, true);
        sign.HorizontalAlignment = HorizontalAlignment.Center; sign.VerticalAlignment = VerticalAlignment.Center;
        var round = new Border { Width = 28, Height = 28, CornerRadius = new CornerRadius(14), BorderThickness = new Thickness(2), BorderBrush = Colour(ink), Child = sign, VerticalAlignment = VerticalAlignment.Top };
        var words = Stack(title == "" ? null : T(title, 16, "Text", true), text == "" ? null : T(text).At(0, title == "" ? 2 : 3), more).At(14, 1);
        return Card(Columns("a 1", round, words), back, line, 18);
    }
    /// A bar that moves, so a long step never looks stuck. `part` is how much is done (0 to 1).
    public static Border MovingBar(double height, double part)
    {
        var g = new Grid { ClipToBounds = true };
        if (part > 0) g.Children.Add(Columns(F(part) + " " + F(Math.Max(0.0001, 1 - part)), new Border { Background = Colour("Blue"), CornerRadius = new CornerRadius(height / 2) }, new Border()));
        var move = new TranslateTransform(60, 0);
        g.Children.Add(new Border { Width = 130, HorizontalAlignment = HorizontalAlignment.Left, Background = Colour("BlueLight"), Opacity = part > 0 ? 0.55 : 1, CornerRadius = new CornerRadius(height / 2), RenderTransform = move });
        var bar = new Border { Height = height, CornerRadius = new CornerRadius(height / 2), Background = Colour("Raised"), Child = g };
        bar.Loaded += (s, e) => move.BeginAnimation(TranslateTransform.XProperty, new DoubleAnimation(-140, Math.Max(200, bar.ActualWidth), TimeSpan.FromSeconds(1.9)) { RepeatBehavior = RepeatBehavior.Forever });
        return bar;
    }
    static string F(double d) { return d.ToString("0.####", System.Globalization.CultureInfo.InvariantCulture); }
}

/// The box for a key: dots, a Show button and a Paste button.
class KeyBox : StackPanel
{
    readonly PasswordBox dots = new PasswordBox();
    readonly TextBox plain = new TextBox { Visibility = Visibility.Collapsed };
    readonly TextBlock hint, wrong;
    readonly Button show, paste;
    public Action Entered;

    public KeyBox(string label, string placeholder, Func<string> clipboard)
    {
        hint = Ui.T(placeholder, 16, "Dim").At(16, 0);
        hint.VerticalAlignment = VerticalAlignment.Center; hint.HorizontalAlignment = HorizontalAlignment.Left; hint.IsHitTestVisible = false; hint.TextWrapping = TextWrapping.NoWrap;
        wrong = Ui.T("", 15, "Pink").At(2, 8);
        wrong.Visibility = Visibility.Collapsed;
        try { ReadAloud(wrong); } catch (Exception) { }       // .NET before 4.7.1 does not have it: only screen readers miss it
        AutomationProperties.SetName(dots, label); AutomationProperties.SetName(plain, label);
        show = Ui.Button(new Btn("show", "Show", Flip), "Secondary").At(10, 0); show.MinWidth = 84;
        paste = Ui.Button(new Btn("paste", "Paste", () => { string t = clipboard(); if (t.Trim() == "") Wrong("Nothing is copied yet. Copy your key first, then press Paste."); else { Value = t; Focus2(); } }), "Secondary").At(10, 0);
        dots.PasswordChanged += (s, e) => Changed(); plain.TextChanged += (s, e) => Changed();
        KeyEventHandler enter = (s, e) => { if (e.Key == Key.Enter && Entered != null) { e.Handled = true; Entered(); } };
        dots.KeyDown += enter; plain.KeyDown += enter;
        var box = new Grid(); box.Children.Add(dots); box.Children.Add(plain); box.Children.Add(hint);
        Children.Add(Ui.T(label, 15, "Text", true).At(2, 0, 0, 8));
        Children.Add(Ui.Columns("1 a a", box, paste, show));
        Children.Add(wrong);
    }
    // On its own: the failure on an older .NET comes when the method that holds this call is compiled.
    [MethodImpl(MethodImplOptions.NoInlining)]
    static void ReadAloud(UIElement e) { AutomationProperties.SetLiveSetting(e, AutomationLiveSetting.Assertive); }
    bool Plain { get { return plain.Visibility == Visibility.Visible; } }
    public string Value
    {
        get { return Regex.Replace(Plain ? plain.Text : dots.Password, @"[\s""'\u200b-\u200d\u2060\ufeff]", ""); }   // what a copy can bring along
        set { if (Plain) plain.Text = value.Trim(); else dots.Password = value.Trim(); }
    }
    void Changed() { hint.Visibility = (Plain ? plain.Text : dots.Password) == "" ? Visibility.Visible : Visibility.Collapsed; wrong.Visibility = Visibility.Collapsed; }
    public void Flip()
    {
        string v = Value;
        bool to = !Plain;
        plain.Visibility = to ? Visibility.Visible : Visibility.Collapsed; dots.Visibility = to ? Visibility.Collapsed : Visibility.Visible;
        plain.Text = to ? v : ""; dots.Password = to ? "" : v;
        show.Content = to ? "Hide" : "Show";
        Changed(); Focus2();
    }
    public void Wrong(string text) { wrong.Text = text; wrong.Visibility = Visibility.Visible; }
    public void Focus2() { if (Plain) plain.Focus(); else dots.Focus(); }
}

partial class Wizard
{
    const string KeyPage = "https://platform.claude.com/keys/api-keys", BillingPage = "https://platform.claude.com/spending/billing";
    const string ClaudeChat = "https://claude.ai/new", ClaudeSettings = "https://claude.ai/settings/profile";
    bool seenKeySteps;
    Button primaryButton;
    string Inviter { get { return isPublic ? "press **Copy details**, paste them into a chat with Claude and ask what to do." : "press **Copy details** and send them to the person who invited you."; } }

    // ---------------------------------------------------------------- showing a page

    void Show(Page p)
    {
        StopWatch();
        Ui.Root = Root;
        pageName = p.Name;
        railNow = p.Rail;
        full.Visibility = Visibility.Collapsed; full.Children.Clear();
        ((UIElement)Root.FindName("Frame")).Visibility = Visibility.Visible;
        rows = null; details = null;
        host.Children.Clear(); footLeft.Children.Clear(); footRight.Children.Clear();
        host.IsEnabled = footLeft.IsEnabled = footRight.IsEnabled = true;
        foreach (var e in p.Body) if (e != null) host.Children.Add(e);
        foreach (var b in p.Left) footLeft.Children.Add(Ui.Button(b, "Quiet"));
        foreach (var b in p.Right) footRight.Children.Add(Ui.Button(b, "Secondary").At(12, 0));
        primaryButton = null;
        if (p.Primary != null)
        {
            primaryButton = Ui.Button(p.Primary, "Primary").At(12, 0);
            primaryButton.IsDefault = true;
            primaryButton.IsEnabled = !p.Waiting;
            footRight.Children.Add(primaryButton);
        }
        Moving(p.Waiting);
        scroller.ScrollToTop();
        DrawRail();
        Root.Dispatcher.BeginInvoke(DispatcherPriority.Input, new Action(() =>
        {
            if (pageName != p.Name || window == null) return;
            if (p.Key != null) p.Key.Focus2(); else if (p.Box != null) p.Box.Focus(); else window.Focus();
        }));
        Announce();
    }
    void Announce() { if (Shown != null) Shown(pageName); }

    /// An answer was given: the same page stays, switched off, until the installer goes on.
    void Busy(string text)
    {
        StopWatch();
        host.IsEnabled = footLeft.IsEnabled = false;
        foreach (UIElement e in footRight.Children) e.IsEnabled = false;
        if (primaryButton != null) primaryButton.Content = text;
        Moving(true);
    }
    void Moving(bool on)
    {
        busyTrack.Child = on ? Ui.MovingBar(3, 0) : null;
        busyTrack.Visibility = on ? Visibility.Visible : Visibility.Collapsed;
    }
    /// A line at the top of the page that is already there.
    void Notice(string text)
    {
        if (host.Children.Count > 0) host.Children.Insert(1, Ui.Panel("warn", "", text).At(0, 0, 0, 18));
    }
    static List<UIElement> Head(string title, string lead)
    {
        var l = new List<UIElement> { Ui.T(title, 28, "Text", true) };
        l.Add(lead == "" ? (UIElement)new Border { Height = 18 } : Ui.T(lead, 16).At(0, 6, 0, 22));
        return l;
    }

    void DrawRail()
    {
        Ui.Root = Root;
        rail.Children.Clear();
        Func<string, bool> has = id => plan == null || plan.Any(s => s.S("id") == id);
        var ids = RailIds.Where(id => id == "pin" ? !isPublic : id == "choices" ? has("freemodels") || has("parts") || railNow == "choices" : id != "browser" || has("extension") || has("profile")).ToList();
        int now = ids.IndexOf(railNow);
        for (int i = 0; i < ids.Count; i++)
        {
            string name = RailNames[Array.IndexOf(RailIds, ids[i])];
            Border mark;
            if (i < now) mark = new Border { Child = Ui.Tick("Mint", 13), Background = Ui.Colour("Raised"), BorderBrush = Ui.Colour("LineStrong"), BorderThickness = new Thickness(1), Width = 30, Height = 30, CornerRadius = new CornerRadius(15) };
            else mark = Ui.Number(i + 1, i == now ? "Blue" : "RailBg", i == now ? "BlueLight" : "Line", i == now ? "Text" : "Dim");
            var t = Ui.T(name, 16, i == now ? "Text" : i < now ? "Soft" : "Dim", i == now).At(13, 0);
            t.VerticalAlignment = VerticalAlignment.Center;
            var row = Ui.Columns("a 1", mark, t);
            AutomationProperties.SetName(row, name + (i == now ? ", now" : i < now ? ", done" : ""));
            rail.Children.Add(row);
            if (i < ids.Count - 1) rail.Children.Add(new Border { Width = 2, Height = 18, HorizontalAlignment = HorizontalAlignment.Left, Background = Ui.Colour(i < now ? "LineStrong" : "Line"), Margin = new Thickness(14, 4, 0, 4) });
        }
    }

    // ---------------------------------------------------------------- 1. Welcome

    void ShowWelcome()
    {
        Ui.Root = Root;
        var title = Ui.Stack(Ui.T("Let's set up Relay", 30, "Text", true), Ui.T("Relay looks at each message you write to Claude and tells you which model to use. Your Claude plan then lasts longer.", 16).At(0, 4), Ui.T("Built by Chirag", 15, "Dim").At(0, 4)).At(20, 0);
        title.VerticalAlignment = VerticalAlignment.Center;
        var logo = Ui.Drawing("RelayLogo", 76, 76); logo.VerticalAlignment = VerticalAlignment.Top; logo.Margin = new Thickness(0, 4, 0, 0);
        var need = Ui.Stack(Ui.T("What you need", 17, "Text", true));
        var items = new List<string> { "**A Claude account.** The one you use on claude.ai or in the Claude app.", "**About 10 minutes.**" };
        if (!isPublic) items.Insert(1, "**Your PIN,** from the person who invited you.");
        items.Add("**An Anthropic key.** You do not have one? The next pages show you how to get it. It needs a card and 5 US dollars.");
        foreach (string s in items)
        {
            var tick = Ui.Tick("BlueLight", 13); tick.VerticalAlignment = VerticalAlignment.Top; tick.Margin = new Thickness(1, 5, 0, 0);
            need.Children.Add(Ui.Columns("a 1", tick, Ui.T(s).At(12, 0)).At(0, 8));
        }
        var p = new Page { Name = "welcome", Rail = "welcome", Primary = new Btn("primary", "Start", StartSetup) };
        p.Body.Add(Ui.Columns("a 1", logo, title));
        p.Body.Add(Ui.T("What are the models?", 17, "Text", true).At(0, 22, 0, 4));
        p.Body.Add(Ui.T("Claude comes in three strengths, called models. You choose one each time you write."));
        p.Body.Add(Ui.Columns("1 1 1", Model("ModelHaiku", "Haiku", "Small and quick. For simple questions.").At(0, 0, 9.4), Model("ModelSonnet", "Sonnet", "The everyday one. For most work.").At(4.7, 0, 4.7),
            Model("ModelOpus", "Opus", "The strongest. Uses up your plan fastest.").At(9.4, 0)).At(0, 12, 0, 12));
        p.Body.Add(Ui.T("**You do not have to know which one to use.** Relay tells you, on every message."));
        p.Body.Add(Ui.Card(need).At(0, 18));
        Show(p);
    }
    static Border Model(string drawing, string name, string text)
    {
        var d = Ui.Drawing(drawing, 46, 46); d.VerticalAlignment = VerticalAlignment.Top;
        return Ui.Card(Ui.Columns("a 1", d, Ui.Stack(Ui.T(name, 17, "Text", true), Ui.T(text)).At(12, 0)), "Card", "Line", 16);
    }

    void ShowPrepare()
    {
        var p = new Page { Name = "prepare", Rail = isPublic ? "key" : "pin", Waiting = true, Primary = new Btn("primary", "One moment...", () => { }) };
        p.Body = Head("Getting your PC ready", "This takes a moment.");
        p.Body.Add(Ui.Card(Ui.Stack(Ui.T("Relay needs a free program called Python", 17, "Text", true),
            Ui.T("If your PC does not have it yet, it is installed now. That takes about 2 minutes.").At(0, 6),
            Ui.T("**If Windows asks to allow an install, click Yes.**").At(0, 10), NowLines("python", true))));
        Show(p);
    }

    // ---------------------------------------------------------------- 2. PIN

    void ShowPin(string error, int left)
    {
        var box = new TextBox { FontSize = 26, FontWeight = FontWeights.SemiBold, CharacterCasing = CharacterCasing.Upper, MaxLength = 40, MinHeight = 62, Width = 300, HorizontalAlignment = HorizontalAlignment.Left };
        AutomationProperties.SetName(box, "Your PIN");
        var hint = Ui.T("ABCD-2345", 26, "Dim").At(16, 0);
        hint.VerticalAlignment = VerticalAlignment.Center; hint.HorizontalAlignment = HorizontalAlignment.Left; hint.IsHitTestVisible = false;
        var both = new Grid { Width = 300, HorizontalAlignment = HorizontalAlignment.Left }; both.Children.Add(box); both.Children.Add(hint);
        var wrong = Ui.Stack().At(0, 16);
        Action<string, string> say = (what, next) => { wrong.Children.Clear(); wrong.Children.Add(Ui.Panel("bad", what, next)); };
        box.TextChanged += (s, e) => { hint.Visibility = box.Text == "" ? Visibility.Visible : Visibility.Collapsed; };
        if (error != "")
        {
            string[] w = PinProblem(error);
            bool kept = lastPin != "" && error.ToLowerInvariant().Contains("could not reach");      // nothing was wrong with it
            if (kept) { box.Text = lastPin; box.CaretIndex = lastPin.Length; }
            if (w.Length > 2) left = 0;                         // "tomorrow" and "1 try left" do not go together
            say(w[0], w[1] + (kept ? " Your PIN is still in the box. Then press **Continue** again." : "") + (left == 1 ? " You have **1 try** left here." : left > 1 ? " You have **" + left + " tries** left here." : ""));
        }
        var p = new Page { Name = error == "" ? "pin" : "pin_error", Rail = "pin", Box = box };
        p.Primary = new Btn("primary", "Continue", () =>
        {
            string pin = Regex.Replace(box.Text, @"[\s\-\u2010-\u2015\u2212\u200b-\u200d\u2060\ufeff]", "").ToUpperInvariant();
            if (pin == "") say("Type your PIN first.", "It has 8 letters and numbers, like ABCD-2345.");
            else if (!Regex.IsMatch(pin, "^[0-9]+$") && Regex.IsMatch(pin, "[01IOL]")) say("One character cannot be right.", "A PIN never has 0, O, 1, I or L in it. Look at your PIN again. Nothing was sent.");
            else if (!Regex.IsMatch(pin, "^([2-9A-HJKMNP-Z]{8}|[0-9]{6})$")) say("This PIN has the wrong length.", "It has 8 letters and numbers, like ABCD-2345. You typed " + pin.Length + ". Nothing was sent.");
            else { lastPin = box.Text.Trim(); AnswerSecret(pin, "Checking your PIN..."); }
        });
        p.Body = Head("Type your PIN", "It is the same PIN you used to download Relay. The person who invited you gave it to you.");
        p.Body.Add(both); p.Body.Add(wrong);
        p.Body.Add(Ui.Card(Ui.Stack(Ui.T("Good to know", 16, "Text", true),
            Ui.T("Small letters are fine, and you can leave out the line in the middle. The PIN works on one PC only.").At(0, 6),
            Ui.T("Relay asks its invite service about once an hour if your access is still on. It sends your invite number, a scrambled ID of this PC and a random number. The person who invited you can switch your access off.").At(0, 10),
            Ui.T("Relay also shares numbers with that person: how often you use it, ratings and what you saved. **Never your words,** unless that person switches on message sharing. Relay then tells you first, and you can stop it.").At(0, 10))).At(0, 24));
        Show(p);
    }
    /// The service's own sentence, as one short line and one next step. A third entry: only waiting helps.
    static string[] PinProblem(string error)
    {
        string e = error.ToLowerInvariant();
        if (e.Contains("not accepted")) return new[] { "This PIN was not accepted.", "Compare each character. If it is right, the PIN is used up or too old: it works on one PC, for 7 days. Ask the person who invited you for a new one." };
        if (e.Contains("never uses")) return new[] { "One character cannot be right.", "A PIN never has 0, O, 1, I or L in it. Look at your PIN again." };
        if (e.Contains("could not reach")) return new[] { "Your PC could not reach the invite service.", "Check your internet connection." };
        if (e.Contains("too many") || e.Contains("paused"))
        {
            const string unused = "Your PIN was not used. ";
            if (e.Contains("tomorrow"))                         // the service's day ends at 00:00 UTC: said in this PC's own time
            {
                DateTime t = DateTime.UtcNow.Date.AddDays(1).ToLocalTime();
                return new[] { "Too many wrong PINs today.", unused + "Try again " + (t.Date == DateTime.Now.Date ? "today" : "tomorrow") + " after " + t.ToString("H:mm") + ".", "wait" };
            }
            if (e.Contains("hour")) return new[] { "Too many tries from your internet connection.", unused + "Wait an hour, then try again.", "wait" };
            if (e.Contains("minute")) return new[] { "Too many tries in a short time.", unused + "Wait a minute, then try again.", "wait" };
            return new[] { "Too many tries for now.", error, "wait" };
        }
        if (e.Contains("type the 8 characters")) return new[] { "This does not look like a PIN.", "It has 8 letters and numbers, like ABCD-2345." };
        return new[] { "That did not work.", error };
    }

    // ---------------------------------------------------------------- 3. Key

    static readonly string[] KeyTitles = { "Open the key page and sign in", "Add credit", "Make your key and copy it" };

    /// Getting a key, one numbered step at a time.
    void ShowKeyStep(int n)
    {
        seenKeySteps = true;
        var p = new Page { Name = "key_step" + n, Rail = "key" };
        p.Primary = new Btn("primary", n == 1 ? "Next" : n == 2 ? "Next" : "I copied my key", () => { if (n < 3) ShowKeyStep(n + 1); else ShowKey("key"); });
        if (n > 1) p.Right.Add(new Btn("back", "Back", () => ShowKeyStep(n - 1)));
        p.Left.Add(new Btn("have", "I already have a key", () => ShowKey("key")));
        if (n == 1)
        {
            p.Body = Head("Get your key", "");
            p.Body.Add(Ui.Card(Ui.Stack(Ui.T("What is a key?", 17, "Text", true),
                Ui.T("It is like a password. With it, Relay can ask Anthropic, the company that makes Claude, which model fits your message.").At(0, 5),
                Ui.T("You pay for it apart from your Claude plan: a few paise for each message. **Relay stops at Rs 300 a month.**").At(0, 6))).At(0, 0, 0, 20));
        }
        else p.Body = Head("Get your key", n == 2 ? "A key works only when its account has credit." : "The key is shown only once, so copy it right away.");
        p.Body.Add(Dots(n, 3));
        string drawing = n == 1 ? "KeyStep1SignIn" : n == 2 ? "KeyStep2Credit" : "KeyStep3Create";
        var words = Ui.Stack(Ui.T(KeyTitles[n - 1], 19, "Text", true)).At(24, 0);
        if (n == 1)
        {
            words.Children.Add(Ui.T("Press the button. A page opens in your browser. Sign in there with your email. No account yet? Make one there, it is free.").At(0, 8, 0, 14));
            words.Children.Add(LinkButton("open_key", "Open the key page", KeyPage));
        }
        else if (n == 2)
        {
            words.Children.Add(Ui.T("Open the billing page and press **Buy credits**. The smallest amount is 5 US dollars. That is enough to start.").At(0, 8, 0, 14));
            words.Children.Add(LinkButton("open_billing", "Open the billing page", BillingPage));
        }
        else
        {
            words.Children.Add(Ui.T("Go back to the key page and press **Create key**. Do you see other choices first? Press **Somewhere else**.").At(0, 8, 0, 14));
            words.Children.Add(LinkButton("open_key", "Open the key page", KeyPage));
        }
        var d = Ui.Drawing(drawing, 172); d.VerticalAlignment = VerticalAlignment.Top;
        p.Body.Add(Ui.Columns("1.2 1", d, words));
        if (n == 2) p.Body.Add(Ui.Panel("info", "", "You pay Anthropic, not Relay. The credit lasts one year and is not paid back. It is separate from your Claude plan.").At(0, 24));
        if (n == 3)
        {
            var list = Ui.Stack(Ui.T("The page asks a few things", 16, "Text", true));
            foreach (string s in new[] { "**Name:** type Relay.", "**Expires:** pick no end date, or one far away. Relay stops working on that day.", "**Anything else:** leave it as it is.", "**Copy** the long key. It starts with sk-ant. Then come back here." }) list.Children.Add(Ui.T(s).At(0, 7));
            p.Body.Add(Ui.Card(list).At(0, 22));
        }
        Show(p);
    }
    Button LinkButton(string name, string text, string url)
    {
        var b = Ui.Button(new Btn(name, text, () => Open(url)), "Secondary");
        b.HorizontalAlignment = HorizontalAlignment.Left;
        return b;
    }
    /// "Step 2 of 4" with a line of marks.
    static UIElement Dots(int n, int of)
    {
        var r = Ui.Row(Ui.T("Step " + n + " of " + of, 15, "BlueLight", true).At(0, 0, 12)).At(0, 0, 0, 14);
        for (int i = 1; i <= of; i++) r.Children.Add(new Border { Width = i == n ? 34 : 18, Height = 6, CornerRadius = new CornerRadius(3), Background = Ui.Colour(i == n ? "BlueLight" : i < n ? "Blue" : "Line"), Margin = new Thickness(0, 2, 6, 0), VerticalAlignment = VerticalAlignment.Center });
        return r;
    }

    static string KeyShape(string k)
    {
        if (k == "") return "Paste your key here first.";
        if (!k.StartsWith("sk-ant", StringComparison.Ordinal) || k.Length < 8 || k[6] != '-') return "This is not an Anthropic key. The key starts with sk-ant. Copy it again on the key page. Nothing was sent.";
        return "";
    }
    KeyBox NewKeyBox() { return new KeyBox("Your Anthropic key", "Paste it here. It starts with sk-ant", Paste); }

    void ShowKey(string name)
    {
        var box = NewKeyBox();
        var p = new Page { Name = name, Rail = "key", Key = box };
        Action test = () => { string k = box.Value, w = KeyShape(k); if (w != "") box.Wrong(w); else AnswerSecret(k, "Testing your key..."); };
        box.Entered = test;
        p.Primary = new Btn("primary", "Test my key", test);
        p.Left.Add(new Btn("steps", "Show me how to get a key", () => ShowKeyStep(1)));
        p.Body = Head("Paste your key", "Relay tests it with one tiny question. That costs almost nothing.");
        p.Body.Add(box);
        p.Body.Add(Ui.Card(Ui.Stack(Ui.T("Where your key goes", 16, "Text", true),
            Ui.T("Relay saves it on this PC, for your Windows account. It is sent only to Anthropic.").At(0, 6),
            Ui.T("To choose a model, Relay sends your message to Anthropic with this key. Anthropic also runs Claude.").At(0, 8))).At(0, 26));
        Show(p);
    }

    /// Anthropic did not say yes: what is wrong, and one next step.
    void ShowKeyProblem(string id, string reason)
    {
        var p = new Page { Name = id == "key_unreachable" && reason != "" ? id + "_" + reason : id, Rail = "key" };
        if (id == "key_refused")
        {
            var box = NewKeyBox();
            Action again = () => { string k = box.Value, w = KeyShape(k); if (w != "") box.Wrong(w); else { newKey = k; Answer("", "Testing your key..."); } };
            box.Entered = again; p.Key = box;
            p.Primary = new Btn("primary", "Test my key", again);
            p.Left.Add(new Btn("steps", "Open the key page", () => Open(KeyPage)));
            p.Body = Head("This key does not work", "");
            p.Body.Add(Ui.Panel("bad", "Anthropic does not know this key.", "Maybe a part of it is missing, or it was deleted. Copy the whole key again. If you cannot see it any more, make a new one on the key page.").At(0, 0, 0, 24));
            p.Body.Add(box);
        }
        else if (id == "key_unreachable")
        {
            p.Primary = new Btn("primary", "Test again", () => Answer("", "Testing your key..."));
            p.Right.Add(new Btn("save", "Save it and go on", () => Answer("s", "One moment...")));
            p.Body = Head("The key could not be tested", "");
            if (reason == "busy") p.Body.Add(Ui.Panel("warn", "Anthropic is busy right now.", "Your key is not the problem. Wait a minute, then press Test again."));
            else if (reason == "offline") p.Body.Add(Ui.Panel("warn", "Your PC could not reach Anthropic.", "Check that your internet works, then press Test again."));
            else p.Body.Add(Ui.Panel("warn", "Anthropic gave an answer that Relay does not know.", "This is most likely not your key. Wait a minute, then press Test again."));
            p.Body.Add(Ui.Card(Ui.Stack(Ui.T("Still no luck?", 16, "Text", true), Ui.T("Press **Save it and go on**. Relay is installed with this key, and you can test it later in **Check Relay** in the Start menu.").At(0, 6))).At(0, 18));
        }
        else
        {
            bool saved = id == "key_saved_nocredit";
            p.Primary = new Btn("primary", "Test again", () => Answer("", "Testing your key..."));
            p.Right.Add(new Btn("other", "Use another key", () => ShowOtherKey(id)));
            p.Body = Head("The key is right, but it has no credit", "");
            p.Body.Add(Ui.Panel("warn", saved ? "The key saved on this PC has no credit left." : "Your Anthropic account has no credit yet.", "Without credit Anthropic does not answer. Add credit, then press **Test again**. You do not have to paste the key again."));
            var words = Ui.Stack(Ui.T("Add credit", 19, "Text", true), Ui.T("Press **Buy credits** on the billing page. The smallest amount is 5 US dollars. It can take a minute until it counts.").At(0, 8, 0, 14), LinkButton("open_billing", "Open the billing page", BillingPage)).At(24, 0);
            var d = Ui.Drawing("KeyStep2Credit", 172); d.VerticalAlignment = VerticalAlignment.Top;
            p.Body.Add(Ui.Columns("1.2 1", d, words).At(0, 24));
        }
        Show(p);
    }
    /// The question that waits takes "n" for another key and then asks for it.
    void ShowOtherKey(string from)
    {
        var box = NewKeyBox();
        var p = new Page { Name = "key_other", Rail = "key", Key = box };
        Action test = () => { string k = box.Value, w = KeyShape(k); if (w != "") box.Wrong(w); else { newKey = k; Answer("n", "Testing your key..."); } };
        box.Entered = test;
        p.Primary = new Btn("primary", "Test my key", test);
        p.Right.Add(new Btn("back", "Back", () => ShowKeyProblem(from, "")));
        p.Left.Add(new Btn("steps", "Open the key page", () => Open(KeyPage)));
        p.Body = Head("Use another key", "Its account needs credit too.");
        p.Body.Add(box);
        Show(p);
    }

    // ---------------------------------------------------------------- 4. Choices

    static readonly string[][] Parts =
    {
        new[] { "code", "Claude Code", "Relay's advice in the Code tab." },
        new[] { "extras", "Helpers for Claude Code", "Four small helpers, two skills and Relay's rules." },
        new[] { "desk", "Claude desktop app", "Relay's advice in the Chat tab of the app." },
        new[] { "browser", "Browser", "Relay's advice on claude.ai in Brave, Chrome or Edge." }
    };
    bool InPlan(string id) { return plan == null || plan.Any(s => s.S("id") == id); }

    // claude-mem's three tiers. Which one fits this PC is decided by the installer (Get-PcSize) and comes with the plan.
    static readonly string[][] Tiers =
    {
        new[] { "full", "Full memory", "Also finds by meaning. About 1 GB of memory." },
        new[] { "light", "Light memory", "About 40% less memory, a third fewer Claude calls." },
        new[] { "off", "No memory", "Not installed. Relay works the same." }
    };
    static string TierName(string id) { return Tiers.First(t => t[0] == id)[1]; }
    StackPanel MemoryBlock(Dictionary<string, RadioButton> radios)
    {
        return Ui.Stack(Ui.T("This PC has " + pc.S("words") + ", so **" + TierName(pc.S("best")) + "** fits best.", 16),
            Ui.T("Memory (claude-mem) keeps notes of past sessions and uses a little of your Claude plan.").At(0, 2),
            TierList(radios).At(0, 12));
    }

    // Ticked first: the choice made before, the claude-mem that is there, or what fits this PC.
    Grid TierList(Dictionary<string, RadioButton> radios)
    {
        var g = new Grid();
        foreach (var x in Tiers)
        {
            bool best = x[0] == pc.S("best");
            var text = x[0] == "off" && pc.B("has") ? "Nothing is removed. The command that removes claude-mem is in the details." : x[2];
            var r = new RadioButton { GroupName = "mem", Tag = "mem_" + x[0], IsChecked = x[0] == pc.S("tier"), Margin = new Thickness(0, 0, x[0] == "off" ? 0 : 12, 0),
                Content = Ui.Stack(Ui.T(x[1], 16, "Text", true), best ? Ui.T("Best for this PC", 15, "GreenSoft", true) : null, Ui.T(text).At(0, 4)) };
            AutomationProperties.SetName(r, x[1] + (best ? ", best for this PC" : ""));
            g.ColumnDefinitions.Add(new ColumnDefinition());
            Grid.SetColumn(r, g.Children.Count);
            g.Children.Add(r); radios[x[0]] = r;
        }
        return g;
    }
    // What the person picked, only if it is another than the one ticked first: an untouched choice changes nothing.
    string Picked(Dictionary<string, RadioButton> radios)
    {
        string id = radios.FirstOrDefault(x => x.Value.IsChecked == true).Key;
        return id == null || id == pc.S("tier") ? null : id;
    }

    void ShowChoices()
    {
        var list = new Grid();
        list.ColumnDefinitions.Add(new ColumnDefinition()); list.ColumnDefinitions.Add(new ColumnDefinition());
        var boxes = new Dictionary<string, CheckBox>();
        Action<string, string, string, bool> add = (id, name, text, on) =>
        {
            var c = new CheckBox { Content = Ui.Stack(Ui.T(name, 16, "Text", true), Ui.T(text)), IsChecked = on, Margin = new Thickness(0, 0, 20, 16), Tag = id };
            AutomationProperties.SetName(c, name);
            int n = boxes.Count;
            if (n % 2 == 0) list.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            Grid.SetRow(c, n / 2); Grid.SetColumn(c, n % 2);
            boxes[id] = c; list.Children.Add(c);
        };
        if (InPlan("parts")) foreach (var x in Parts) add(x[0], x[1], x[2], !partsOff.Contains(x[0]));
        add("tools", "Free extra tools", "Git, Node.js, Claude Code and a few more.", wantTools);
        if (InPlan("freemodels")) add("free", "Free models", "Groq answers simple messages, with a free key from them. Private details are never sent.", wantFree);
        var tiers = new Dictionary<string, RadioButton>();
        var inside = Ui.Stack(list);
        string memory = "One tool, claude-mem, uses a little of your Claude plan.";
        if (pc != null)
        {
            var mem = MemoryBlock(tiers).At(0, 0, 10, 20);
            inside.Children.Insert(0, mem);                   // first, so it is seen without scrolling
            var tools = boxes["tools"];
            RoutedEventHandler show = (s, e) => mem.Visibility = tools.IsChecked == true ? Visibility.Visible : Visibility.Collapsed;
            tools.Checked += show; tools.Unchecked += show; show(null, null);
            memory = pc.B("has") ? "claude-mem (memory of past sessions) is already on this PC and stays as it is."
                : "This PC has " + pc.S("words") + (pc.S("tier") != pc.S("best") ? ". Memory stays as you chose before: **" + TierName(pc.S("tier")) + "**."
                : pc.S("tier") == "off" ? ", so **claude-mem is left out** (memory of past sessions). Relay works the same."
                : ", so you get **" + TierName(pc.S("tier")) + "** (claude-mem uses a little of your Claude plan).");
        }
        var card = Ui.Card(inside).At(0, 14);
        card.Padding = new Thickness(20, 18, 10, 2);

        var why = Ui.Stack(Ui.T("Relay everywhere you use Claude, and the free extra tools it works well with. **Best for most people.** Next: free models with one free key, which you can skip."),
            Ui.T(memory).At(0, 8)).At(0, 4);
        var easy = new RadioButton { GroupName = "how", Tag = "recommended", Content = Ui.Stack(Ui.T("Recommended", 18, "Text", true), why) };
        var own = new RadioButton { GroupName = "how", Tag = "custom", Margin = new Thickness(0, 14, 0, 0), Content = Ui.Stack(Ui.T("Let me choose", 18, "Text", true), Ui.T("Pick the parts and free models yourself.").At(0, 4)) };
        AutomationProperties.SetName(easy, "Recommended"); AutomationProperties.SetName(own, "Let me choose");
        RoutedEventHandler flip = (s, e) => { custom = own.IsChecked == true; card.Visibility = custom ? Visibility.Visible : Visibility.Collapsed; why.Visibility = custom ? Visibility.Collapsed : Visibility.Visible; };
        easy.Checked += flip; own.Checked += flip;
        easy.IsChecked = !custom; own.IsChecked = custom;

        var p = new Page { Name = custom ? "choices_own" : "choices", Rail = "choices" };
        p.Primary = new Btn("primary", "Continue", () =>
        {
            chosen = true;
            partsOff.Clear(); wantTools = true; wantFree = true;     // Recommended shows the free key page too; it has a Skip
            memPicked = null;
            if (custom)
            {
                foreach (var x in Parts) if (boxes.ContainsKey(x[0]) && boxes[x[0]].IsChecked != true) partsOff.Add(x[0]);
                wantTools = boxes["tools"].IsChecked == true;
                wantFree = boxes.ContainsKey("free") && boxes["free"].IsChecked == true;
                if (wantTools && pc != null) memPicked = Picked(tiers);
            }
            Ask(ask.S("id"), ask.M("data"), ask);          // the question that opened this page gets its answer now
        });
        p.Body = Head("What should Relay do for you?", "You can change all of this later in the Relay window.");
        p.Body.Add(easy); p.Body.Add(own); p.Body.Add(card);
        Show(p);
    }

    const string GroqPage = "https://console.groq.com/keys";

    // One provider, Groq, with a guided sign-up (28 Dec 2026). The words are the ones in relay\free_keys.py.
    void ShowFreeKey(string id, Msg d)
    {
        bool saved = d.B("saved") && id == "freekey", again = id == "freekey_failed", offline = d.S("reason") == "offline";
        var p = new Page { Name = (id == "freekey" && saved ? "freekey_saved" : id) + "_" + d.S("provider"), Rail = "choices" };
        p.Body = Head("Free models, from Groq", id != "freekey" ? "" : "Free, with no card. Simple tasks go to Groq instead of Claude, which saves your Claude usage.\nGroq does not train on what it gets. Relay never sends passwords, card or bank numbers or health details.");
        KeyBox box = null;
        TextBlock waiting = null;
        if (id == "freekey_refused") { pendingKey = null; p.Body.Add(Ui.Panel("bad", "Groq does not accept this key.", "It is wrong, cut short or deleted. Nothing was saved. Copy a new key.").At(0, 0, 0, 20)); }
        if (again) p.Body.Add(Ui.Panel("warn", offline ? "Could not reach Groq." : "Groq could not test the key right now.", (offline ? "Check this PC's internet connection" : "Wait a minute") + ", then press Test again. Or skip it and add the key later in the Relay window.").At(0, 0, 0, 20));
        if (saved) p.Body.Add(Ui.Panel("info", "A Groq key is already saved on this PC.", "Press Keep it to go on. Or paste a new one below.").At(0, -8, 0, 10));
        if (!again)
        {
            var open = Ui.Button(new Btn("open_free", "Open the sign-up page", () => Open(GroqPage)), "Primary");
            open.HorizontalAlignment = HorizontalAlignment.Left;
            p.Body.Add(Ui.Card(Ui.Stack(open,
                Ui.Numbered(1, Ui.T("Sign in, or make a free account with Google or your email address. The page says that continuing accepts Groq's Services Agreement, so read it there and decide for yourself.")).At(0, 14),
                Ui.Numbered(2, Ui.T("Press **Create API Key** and give it any name, for example Relay.")).At(0, 12),
                Ui.Numbered(3, Ui.T("Press **Copy**. Groq shows the key only once.")).At(0, 12))).At(0, 0, 0, 14));
            if (!saved) { waiting = Ui.T("**Waiting for the key you copy.** Relay takes it by itself (10 minutes at most). Anything else you copy is ignored and never kept.", 16); p.Body.Add(waiting.At(2, 0, 0, 16)); }
            box = new KeyBox("Or paste the key here", saved ? "Paste a new key, or leave this empty" : "It starts with gsk", Paste);
            p.Key = box;
            p.Body.Add(box);
        }
        string skip = id == "freekey" && !saved ? "" : "s";     // with a saved key an empty answer keeps it
        Action test = () =>
        {
            string k = box.Value;
            if (k == "" && saved) { Answer("", "One moment..."); return; }
            if (k == "") { box.Wrong("Paste the key here first, or press Skip."); return; }
            if (!k.StartsWith("gsk_", StringComparison.Ordinal)) { box.Wrong("This is not a Groq key. It starts with gsk. Nothing was sent."); return; }
            sentKey = pendingKey = k;
            if (id == "freekey") AnswerSecret(k, "Testing the key..."); else { newFreeKey = k; Answer("", "Testing the key..."); }
        };
        if (again) p.Primary = new Btn("primary", "Test again", () => Answer("", "Testing the key..."));
        else
        {
            box.Entered = test;
            p.Primary = new Btn("primary", saved ? "Keep it" : "Test and save", test);
        }
        p.Right.Add(new Btn("skip", "Skip", () => { pendingKey = null; Answer(skip, "One moment..."); }));   // as big as the other buttons: it is optional
        Show(p);
        if (window != null && !saved && !again)
            WatchForKey(k => { box.Value = k; test(); }, () => waiting.Text = "Relay stopped watching after 10 minutes. You can still paste the key below.");
    }

    // While those steps are on screen, and only then, a copied Groq key is taken by itself. Anything else that is copied
    // is looked at and dropped at once: never kept, shown or written down.
    static readonly Regex GroqKey = new Regex(@"\Agsk_[A-Za-z0-9]{20,}\z");
    DispatcherTimer watch;
    string sentKey = "", pendingKey;                  // the last key tried; and the one whose test is not answered yet

    void WatchForKey(Action<string> found, Action timedOut)
    {
        var end = DateTime.UtcNow.AddMinutes(10);
        watch = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(500) };
        watch.Tick += (s, e) =>
        {
            if (DateTime.UtcNow > end) { StopWatch(); timedOut(); return; }
            if (question.Visibility == Visibility.Visible) return;
            string t = Paste().Trim();
            if (t == sentKey || !GroqKey.IsMatch(t)) return;
            StopWatch();
            found(t);
        };
        watch.Start();
    }
    void StopWatch() { if (watch != null) watch.Stop(); watch = null; }

    /// Relay is already on this PC and only the tools question is left.
    void ShowTools(List<string> missing, bool memory)
    {
        var tiers = new Dictionary<string, RadioButton>();
        bool pick = memory && pc != null;
        if (pick) missing = missing.Where(s => !s.StartsWith("claude-mem ")).ToList();   // the three choices speak for it
        bool some = missing.Count > 0;
        Func<string> tier = () => pick && Picked(tiers) != null ? " " + Picked(tiers) : "";
        var p = new Page { Name = "tools", Rail = "install" };
        p.Primary = new Btn("primary", some ? "Install them" : "Continue", () => { triedTools = true; Answer("y" + tier(), "One moment..."); });
        if (some) p.Right.Add(new Btn("no", "Not now", () => Answer("n" + tier(), "One moment...")));
        p.Body = some ? Head("Install the free extra tools?", "Relay works well with them. All of them are free.") : Head("Memory for Claude", "The other free extra tools are already on this PC.");
        if (some)
        {
            var list = Ui.Stack(Ui.T("Not on this PC yet", 16, "Text", true));
            foreach (string s in missing) list.Children.Add(Ui.Columns("a 1", new Ellipse { Width = 7, Height = 7, Fill = Ui.Colour("BlueLight"), Margin = new Thickness(2, 2, 0, 0) }, Ui.T(s).At(12, 0)).At(0, 7));
            p.Body.Add(Ui.Card(list));
        }
        if (pick) p.Body.Add(MemoryBlock(tiers).At(0, 16));
        else if (missing.Any(s => s.ToLowerInvariant().Contains("claude-mem"))) p.Body.Add(Ui.Panel("info", "", "claude-mem uses a little of your Claude plan to write its notes.").At(0, 16));
        if (some) p.Body.Add(Ui.Panel("warn", "", "**If Windows asks to allow an install, click Yes.**").At(0, 16));
        Show(p);
    }

    // ---------------------------------------------------------------- 5. Installing

    static readonly Dictionary<string, string> Plain = new Dictionary<string, string>
    {
        { "python", "Get Python" }, { "key", "Save your key" }, { "freemodels", "Turn on free models" },
        { "copy", "Copy Relay to this PC" }, { "shortcuts", "Make the Relay icon" }, { "settings", "Connect Relay to Claude Code" }, { "agents", "Add four small helpers" },
        { "claudemd", "Add Relay's working rules" }, { "skills", "Add two skills" }, { "tools", "Get the free extra tools" }, { "start", "Start Relay" }
    };
    StackPanel rows;
    TextBox details;
    Border bar;

    void ShowInstall()
    {
        var p = new Page { Name = "install", Rail = "install", Waiting = true, Primary = new Btn("primary", "Installing...", () => { }) };
        p.Body = Head("Installing Relay", "This can take 10 minutes. You can keep using your PC.");
        bar = new Border();
        p.Body.Add(bar);
        var list = new StackPanel();
        p.Body.Add(Ui.Card(list).At(0, 18));
        p.Body.Add(Ui.Panel("warn", "", "**If Windows asks to allow an install, click Yes.**").At(0, 14));
        var box = new TextBox { IsReadOnly = true, FontFamily = new FontFamily("Consolas"), FontSize = 15, Height = 170, TextWrapping = TextWrapping.Wrap, AcceptsReturn = true, Foreground = Ui.Colour("Soft"),
            VerticalContentAlignment = VerticalAlignment.Top, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Padding = new Thickness(12, 8, 6, 8), Margin = new Thickness(0, 14, 0, 0), Visibility = Visibility.Collapsed };
        AutomationProperties.SetName(box, "Details");
        p.Body.Add(box);
        Btn b = null;
        b = new Btn("details", "Show details", () =>
        {
            bool on = box.Visibility != Visibility.Visible;
            box.Visibility = on ? Visibility.Visible : Visibility.Collapsed;
            ((Button)footLeft.Children[0]).Content = on ? "Hide details" : "Show details";
            if (on) { Root.UpdateLayout(); box.ScrollToEnd(); scroller.ScrollToEnd(); }
        });
        p.Left.Add(b);
        Show(p);
        rows = list; details = box;
        box.Text = string.Join("\r\n", log);
        DrawRows();
    }
    void AddDetail(string line)
    {
        if (details == null) return;
        details.AppendText((details.Text == "" ? "" : "\r\n") + line);
        details.ScrollToEnd();
    }
    void DrawRows()
    {
        if (rows == null) return;
        Ui.Root = Root;
        rows.Children.Clear();
        var mine = (plan ?? new List<Msg>()).Where(s => !OwnPage.Contains(s.S("id")) || now.ContainsKey(s.S("id"))).ToList();
        FrameworkElement working = null;
        int ready = mine.Count(s => done.Contains(s.S("id")));
        bar.Child = Ui.MovingBar(10, mine.Count == 0 ? 0 : (double)ready / mine.Count);
        foreach (var s in mine)
        {
            string id = s.S("id"), name;
            if (!Plain.TryGetValue(id, out name)) name = s.S("title");
            bool ok = done.Contains(id), active = !ok && id == step;
            var mark = new Grid { Width = 24, Height = 24 };
            if (ok) mark.Children.Add(Ui.Tick("Mint", 16));
            else mark.Children.Add(new Ellipse { Width = active ? 14 : 10, Height = active ? 14 : 10, Fill = active ? Ui.Colour("BlueLight") : null, Stroke = Ui.Colour(active ? "BlueLight" : "LineStrong"), StrokeThickness = 2 });
            var t = Ui.T(name + (active ? (id == "tools" && wantTools ? "... the longest step. If Windows asks, click Yes." : "...") : ""), 16, active ? "Text" : ok ? "Soft" : "Dim", active).At(12, 0);
            var row = Ui.Stack(Ui.Columns("a 1", mark, t), NowLines(id, active)).At(0, rows.Children.Count == 0 ? 0 : 9);
            rows.Children.Add(row);
            if (active) working = row;
        }
        if (working != null && details.Visibility != Visibility.Visible) { Root.UpdateLayout(); working.BringIntoView(); }
    }
    /// What the installer said it installed or changed in this step. The line it is busy with is the bright one.
    StackPanel NowLines(string id, bool active)
    {
        var box = Ui.Stack();
        List<string> lines;
        if (!now.TryGetValue(id, out lines)) return box;
        for (int i = 0; i < lines.Count; i++) box.Children.Add(Ui.T(lines[i], 15, active && i == lines.Count - 1 ? "Text" : "Dim").At(36, 4));
        return box;
    }
    void ShowLastCheck()
    {
        var p = new Page { Name = "check", Rail = "browser", Waiting = true, Primary = new Btn("primary", "Checking...", () => { }) };
        p.Body = Head("One last check", "Relay checks that everything works. This takes a moment.");
        Show(p);
    }

    // ---------------------------------------------------------------- 6. Browser and Claude profile

    static string Place(Msg d) { return d.S("label") != "" ? d.S("label") : d.S("browser"); }
    static string BrowserName(Msg d)
    {
        string b = d.S("browser");
        return b == "" ? "your browser" : char.ToUpper(b[0]) + b.Substring(1);
    }
    Btn Later(Action go) { return new Btn("skip", "Skip for now", go); }

    void ShowBrowserOffer(Msg d)
    {
        string name = BrowserName(d);
        var p = new Page { Name = "browser_offer", Rail = "browser" };
        p.Primary = new Btn("primary", "Add it to " + name, () => Answer("y", "Opening " + name + "..."));
        p.Right.Add(new Btn("no", "Not this one", () => Answer("n", "One moment...")));
        p.Left.Add(Later(() => { skipBrowser = true; Answer("s", "One moment..."); }));
        p.Body = Head("Add Relay to your browser?", "Relay is installed. This part makes its advice show on claude.ai too.");
        p.Body.Add(Ui.Card(Ui.Stack(Ui.T("Relay found this browser", 15, "Dim"), Ui.T(Place(d), 22, "Text", true).At(0, 4)), "Card", "LineStrong", 22));
        p.Body.Add(Ui.Card(Ui.Stack(Ui.T("What happens", 16, "Text", true), Ui.T(name + " opens on its Extensions page. You press three buttons there. This window shows you each one. It takes about 2 minutes."
            ).At(0, 6), Ui.T("Relay also copies the address of a folder for you. This replaces what you copied before.").At(0, 8), Ui.T("The extension may open claude.ai and chatgpt.com. chatgpt.com is used only when you click Humanize.").At(0, 8))).At(0, 16));
        Show(p);
    }

    void ShowExtIntro()
    {
        var p = new Page { Name = "ext_intro", Rail = "browser" };
        p.Primary = new Btn("primary", "Show me how", () => Answer("", "One moment..."));
        p.Left.Add(Later(() => { skipBrowser = true; Answer("l", ""); ShowMovingOn(); }));
        p.Body = Head("Add Relay to your browser", "Relay is installed. This part makes its advice show on claude.ai too.");
        p.Body.Add(Ui.Card(Ui.Stack(Ui.T("What happens", 16, "Text", true), Ui.T("You add Relay to Brave, Chrome or Edge yourself. It takes about 2 minutes, and this window shows you each step.").At(0, 6),
            Ui.T("Relay opens a folder and copies its address for you. This replaces what you copied before.").At(0, 8),
            Ui.T("The extension may open claude.ai and chatgpt.com. chatgpt.com is used only when you click Humanize.").At(0, 8))));
        Show(p);
    }

    /// The four steps in the browser, one at a time. The installer waits for one line at the end of them.
    void ShowBrowserStep(string id, Msg d, int n)
    {
        bool auto = id == "browser_card";
        string b = d.S("browser").ToLowerInvariant(), name = auto ? BrowserName(d) : "your browser", folder = d.S("folder");
        var p = new Page { Name = id + n, Rail = "browser" };
        p.Primary = new Btn("primary", n < 4 ? "Next" : "I see the card", () => { if (n < 4) ShowBrowserStep(id, d, n + 1); else { Answer("", "Looking for Relay..."); ShowBrowserWait(); } });
        if (n > 1) p.Right.Add(new Btn("back", "Back", () => ShowBrowserStep(id, d, n - 1)));
        p.Left.Add(Later(() => { skipBrowser = true; Answer(auto ? "s" : "l", ""); ShowMovingOn(); }));
        p.Body = Head("Add Relay to " + (auto ? Place(d) : name), "");
        p.Body.Add(Dots(n, 4));
        string drawing = null, what = null, how = null;
        Button more = null;
        if (n == 1)
        {
            drawing = "BrowserStep1Address";
            what = auto ? "Go to the " + name + " window that just opened" : "Open the Extensions page";
            how = auto ? "It shows a page called Extensions. You do not see it? Type **chrome://extensions** in the bar at the top and press Enter."
                : "Open Brave, Chrome or Edge. Type **chrome://extensions** in the bar at the top and press Enter. This works in all three.";
        }
        else if (n == 2)
        {
            drawing = "BrowserStep2Developer";
            what = "Switch on Developer mode";
            how = (b == "edge" ? "In Edge the switch is on the left side of the page." : auto ? "The switch is at the top right of the page." : "The switch is at the top right of the page. In Edge it is on the left.") + " Leave it on later too. Without it, the browser switches Relay off.";
        }
        else if (n == 3)
        {
            drawing = "BrowserStep3LoadUnpacked";
            what = "Press Load unpacked, then choose the folder";
            how = "A window opens. Click the bar at its top, press **Ctrl and V** together, then **Enter**. Then press **Select Folder**. The address of the folder is already copied.";
            more = Ui.Button(new Btn("copy_folder", "Copy the address again", () => { if (!Copy(folder)) Notice("It could not be copied. The folder is: " + folder); }), "SecondarySmall");
        }
        else
        {
            drawing = "BrowserStep4Card";
            what = "Look for the card Relay model picker";
            how = "Its switch must be on. You do not see the card? Press Back and try once more. Do not delete the Relay folder later: the browser needs it.";
        }
        p.Body.Add(Ui.Drawing(drawing, 236));
        p.Body.Add(Ui.T(what, 19, "Text", true).At(0, 16));
        p.Body.Add(Ui.T(how, 16).At(0, 5));
        if (more != null) { more.HorizontalAlignment = HorizontalAlignment.Left; p.Body.Add(more.At(0, 12)); }
        Show(p);
    }

    /// What to look for on claude.ai, with the words beside it.
    static UIElement LabelPicture(StackPanel words)
    {
        var d = Ui.Drawing("ClaudeLabel", 200); d.VerticalAlignment = VerticalAlignment.Top;
        return Ui.Columns("a 1", d, words.At(24, 0));
    }

    void ShowBrowserWait()
    {
        var p = new Page { Name = "browser_wait", Rail = "browser", Waiting = true, Primary = new Btn("primary", "Looking for Relay...", () => { }) };
        p.Body = Head("Now open claude.ai", "Relay looks for its label there. This takes up to a minute.");
        p.Body.Add(LabelPicture(Ui.Stack(Ui.Numbered(1, Ui.Stack(Ui.T("Open claude.ai in the browser where you added Relay."), LinkButton("open_claude", "Open claude.ai", ClaudeChat).At(0, 10))),
            Ui.Numbered(2, Ui.T("Start a new chat and type a few words. You do not have to send them.")).At(0, 14),
            Ui.Numbered(3, Ui.T("The Relay label shows just above the box where you type.")).At(0, 14))));
        Show(p);
    }

    /// Skipped: shown until the installer comes with its next line.
    void ShowMovingOn()
    {
        var p = new Page { Name = "moving_on", Rail = "browser", Waiting = true, Primary = new Btn("primary", "One moment...", () => { }) };
        p.Body = Head("Going on without it", "You can add Relay to your browser later.");
        Show(p);
    }

    void ShowExtLook(bool server)
    {
        var p = new Page { Name = server ? "ext_look" : "ext_look_ask", Rail = "browser" };
        p.Left.Add(Later(() => Answer("l", "One moment...")));
        string look = "It shows just above the box where you type. The yellow words are Relay's pick.";
        if (server)
        {
            p.Primary = new Btn("primary", "Look again", () => { Answer("", "Looking for Relay..."); ShowBrowserWait(); });
            p.Right.Add(new Btn("done", "I can see the label", () => Answer("d", "One moment...")));
            p.Body = Head("Relay does not see its label yet", "");
            p.Body.Add(Ui.Panel("warn", "Is claude.ai open in the browser where you added Relay?", "Press F5 there to load the page again, and type a few words in a new chat. Then press Look again.").At(0, 0, 0, 22));
        }
        else
        {
            p.Primary = new Btn("primary", "Yes, I see it", () => Answer("d", "One moment..."));
            p.Body = Head("Do you see the Relay label?", "Open claude.ai in your browser, start a new chat and type a few words.");
            look += "\n\nYou do not see it? Press F5 on claude.ai to load the page again. Still nothing? Press **Skip for now**. You can add it later.";
        }
        p.Body.Add(LabelPicture(Ui.Stack(Ui.T("The Relay label looks like this", 19, "Text", true),
            Ui.T(look).At(0, 8, 0, 14), LinkButton("open_claude", "Open claude.ai", ClaudeChat))));
        Show(p);
    }

    void ShowProfileIntro()
    {
        var p = new Page { Name = "profile_intro", Rail = "browser" };
        p.Primary = new Btn("primary", "Copy the text and open Claude", () => Answer("", "One moment..."));
        p.Left.Add(Later(() => { skipProfile = true; Answer("l", "One moment..."); }));
        p.Body = Head("Tell Claude about Relay", "This is the last thing. It takes about 1 minute.");
        p.Body.Add(Ui.Card(Ui.Stack(Ui.T("What happens", 16, "Text", true), Ui.T("Relay copies a short text for you and opens your Claude settings. You paste the text there once. The Claude app and claude.ai then use Relay's advice.").At(0, 6),
            Ui.T("This replaces what you copied before.").At(0, 8))));
        Show(p);
    }

    void ShowProfileSaved(Msg d)
    {
        string text = d.S("text");
        var p = new Page { Name = "profile_saved", Rail = "browser" };
        p.Primary = new Btn("primary", "I saved it", () => Answer("d", "Looking for the text..."));
        p.Left.Add(Later(() => Answer("l", "One moment...")));
        p.Body = Head("Paste the text into Claude", "");
        if (d.Has("copied") && !d.B("copied")) p.Body.Add(Ui.Panel("warn", "", "The text could not be copied by itself. Press **Copy the text** below.").At(0, 0, 0, 16));
        p.Body.Add(Ui.Drawing("ProfileStep", 214));
        var open = Ui.Button(new Btn("open_profile", d.B("opened") ? "Open the page again" : "Open Claude settings", () => Open(ClaudeSettings)), "SecondarySmall");
        var copy = Ui.Button(new Btn("copy_text", d.B("copied") ? "Copy the text again" : "Copy the text", () => { if (!Copy(text)) Notice("The text could not be copied. Another program holds the clipboard. Try once more."); }), "SecondarySmall").At(10, 0);
        p.Body.Add(Ui.Stack(
            Ui.Numbered(1, Ui.T("In your browser, find the box **Instructions**. It is in Settings, under **Your Claude**. In some accounts it is under Account and called **Instructions for Claude**.")),
            Ui.Numbered(2, Ui.T(d.B("old") ? "Mark the old Relay lines. They start with **Model advice (Relay)**. Then press **Ctrl and V** together to paste over them." : "Click in the box and press **Ctrl and V** together. Is your own text in there? Click at its end first, so it stays.")).At(0, 10),
            Ui.Numbered(3, Ui.T("Press **Save**.")).At(0, 10)).At(0, 18));
        p.Body.Add(Ui.Row(open, text == "" ? null : copy).At(44, 14));
        Show(p);
    }

    /// A question from a newer installer: its own words, and a box.
    void ShowPlainQuestion(string prompt, string kind)
    {
        var p = new Page { Name = "question_plain", Rail = railNow };
        p.Body = Head("One question", prompt.Trim());
        if (kind == "secret")
        {
            var k = new KeyBox("Your answer", "", Paste);
            p.Key = k; p.Body.Add(k);
            k.Entered = () => AnswerSecret(k.Value, "One moment...");
            p.Primary = new Btn("primary", "Continue", k.Entered);
        }
        else if (kind == "enter") p.Primary = new Btn("primary", "Continue", () => Answer("", "One moment..."));
        else
        {
            var t = new TextBox();
            AutomationProperties.SetName(t, "Your answer");
            p.Box = t; p.Body.Add(t);
            p.Primary = new Btn("primary", "Continue", () => Answer(t.Text.Trim(), "One moment..."));
        }
        Show(p);
    }

    // ---------------------------------------------------------------- 7. The two last pages: each fills the whole window

    void ShowFull(string name, string back, UIElement content, params Button[] buttons)
    {
        StopWatch();
        pageName = name;
        ((UIElement)Root.FindName("Frame")).Visibility = Visibility.Collapsed;
        rows = null; details = null; primaryButton = null;
        CloseQuestion();
        full.Children.Clear();
        full.Background = Ui.Colour(back);
        full.RowDefinitions.Clear();
        full.RowDefinitions.Add(new RowDefinition()); full.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        full.Children.Add(new ScrollViewer { VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false, Content = content });
        var foot = Ui.Row(buttons).At(56, 14, 56, 30);
        for (int i = 1; i < buttons.Length; i++) buttons[i].At(14, 0);
        Grid.SetRow(foot, 1);
        full.Children.Add(foot);
        full.Visibility = Visibility.Visible;
        if (window != null) window.Focus();
        Announce();
    }

    void ShowDone(Msg m)
    {
        Ui.Root = Root;
        string target = m.S("target");
        var head = Ui.Stack(Ui.T("Relay is installed", 42, "Text", true), Ui.T("You are finished. You can close this window.", 20, "GreenSoft").At(0, 2)).At(30, 0);
        head.VerticalAlignment = VerticalAlignment.Center;
        var how = Ui.Stack(Ui.T("How to use it", 18, "Text", true));
        var lines = new List<string>
        {
            m.B("claude_open") ? "**Close Claude fully and open it again.** Right-click its icon at the bottom right of the screen, next to the clock, and choose Quit." : "**Open Claude,** in the app or on claude.ai.",
            "**Write a message** as you always do.",
            "**Look for Relay's pick.** It says which model fits: Haiku, Sonnet or Opus."
        };
        for (int i = 0; i < lines.Count; i++) how.Children.Add(Ui.Numbered(i + 1, Ui.T(lines[i], 16, "GreenSoft"), "GreenBg", "GreenLine").At(0, 14));
        if (!partsOff.Contains("browser") || !partsOff.Contains("desk")) how.Children.Add(Ui.T("**Humanize:** click it under a Claude answer and your own ChatGPT makes it sound human.", 16, "GreenSoft").At(0, 16));
        if (m.Items("checks").Any(c => c.S("id") == "freemodels" && c.S("note").StartsWith("on"))) how.Children.Add(Ui.T("**Done. Free models are on.**", 16, "GreenSoft").At(0, 16));
        var left = LeftOver(m.Items("checks"));
        // the label shows on claude.ai only when the browser part is done
        bool seen = m.Items("checks").Any(c => c.S("id").StartsWith("extension") && c.S("status") == "OK");
        UIElement cards = Ui.Card(seen && left.Count == 0 ? Ui.Columns("1 a", how, Ui.Drawing("ClaudeLabel", 186, 345).At(28, 0)) : (UIElement)how, "GreenCard", "GreenLine", 24);
        if (left.Count > 0)
        {
            var list = Ui.Stack(Ui.T("When you have time", 18, "Text", true), Ui.T("Relay works already. These make it better.", 15, "GreenSoft").At(0, 3));
            foreach (var x in left) list.Children.Add(Ui.Columns("a 1", new Border { Width = 8, Height = 8, CornerRadius = new CornerRadius(4), Background = Ui.Colour("GreenSoft"), VerticalAlignment = VerticalAlignment.Top, Margin = new Thickness(2, 8, 0, 0) },
                Ui.Stack(Ui.T(x[0], 16, "Text", true), Ui.T(x[1], 15, "GreenSoft")).At(12, 0)).At(0, 11));
            list.Children.Add(Ui.T("**Check Relay** in the Start menu helps you with each of these.", 15, "GreenSoft").At(0, 14));
            cards = Ui.Columns("1 1", ((FrameworkElement)cards).At(0, 0, 9), Ui.Card(list, "GreenBg", "GreenLine", 24).At(9, 0));
        }
        var tick = Ui.Drawing("BigTick", 116, 116);
        var body = Ui.Stack(Ui.Columns("a 1", tick, head), ((FrameworkElement)cards)).At(56, 44, 56, 10);
        var wrong = m.Items("checks").Where(WentWrong).ToList();           // installed, but a part the setup tried failed
        if (wrong.Count > 0) head.Children.Add(Report(string.Join("; ", wrong.Select(c => c.S("label") + ": " + c.S("note"))), wrong[0].S("id"), true, target));
        if (left.Count > 0) ((FrameworkElement)cards).Margin = new Thickness(0, 34, 0, 0); else ((FrameworkElement)cards).At(0, 34);
        // the tour is for a first install with a part that shows Relay's box; Relay itself serves the page, so it must be running
        bool tour = !update && !(partsOff.Contains("browser") && partsOff.Contains("desk")) && !m.Items("checks").Any(c => c.S("id") == "server" && c.S("status") != "OK");
        var open = Ui.Button(new Btn("open_relay", "Open Relay", () => OpenRelay(target)), tour ? "EndSecondary" : "EndPrimary");
        var close = Ui.Button(new Btn("close", "Close", Close), "EndSecondary");
        if (!tour) { close.IsDefault = true; ShowFull("done", "GreenBg", body, open, close); return; }
        var take = Ui.Button(new Btn("tour", "Take the tour", () => Open("http://127.0.0.1:8765/tour")), "EndPrimary");
        take.IsDefault = true;
        ShowFull("done", "GreenBg", body, take, open, close);
    }

    /// What is not done yet, in plain words: name and next step. Nothing here changes the verdict.
    static List<string[]> LeftOver(List<Msg> checks)
    {
        var all = new List<string[]>();
        foreach (var c in checks)
        {
            string id = c.S("id"), status = c.S("status");
            if (status == "OK" || status == "") continue;
            string[] x;
            if (id == "key") x = new[] { "Test your key", "Your key is saved but was not tested. Do it when you are online." };
            else if (id == "extension") x = new[] { "Add Relay to your browser", "Then its advice shows on claude.ai too." };
            else if (id == "profile") x = new[] { "Tell Claude about Relay", "Paste Relay's short text into your Claude settings." };
            else if (id == "tools" || id == "plugins" || id == "claudecode") x = new[] { "Get the free extra tools", "Some are missing. Open this setup file again to install them." };
            else if (id.Contains("task") || id == "server") x = new[] { "Relay starts with Windows", "It starts by itself after you sign in to Windows again." };
            else x = new[] { c.S("label"), c.S("note") };
            if (!all.Any(a => a[0] == x[0])) all.Add(x);
        }
        return all;
    }

    void OpenRelay(string target)
    {
        if (script != null) { script.Opened.Add("relay:" + target); return; }
        string app = System.IO.Path.Combine(target, @"app\RelayApp.ps1");
        try
        {
            System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo
            {
                FileName = System.IO.Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
                Arguments = "-NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File " + Installer.Quote(app),
                WorkingDirectory = target, UseShellExecute = false, CreateNoWindow = true
            });
        }
        catch (Exception) { MessageBox.Show("Relay did not open. Double-click the Relay icon on your Desktop.", WindowTitle); return; }
        Close();
    }

    /// What went wrong, and one thing to do about it, by the step it stopped at.
    void ShowFailed(Msg m, string why)
    {
        Ui.Root = Root;
        bool there = done.Contains("copy");        // the files are in place, something after them failed
        var block = m.Items("checks").Where(c => c.B("blocking") && c.S("status") != "OK").ToList();
        string title = there ? "Relay is not finished yet" : "Relay is not installed yet", under = there ? "Its files are on this PC, but it does not work yet." : "Nothing is broken. You can try again.";
        string nothing = update ? "Nothing was changed." : "Nothing was installed.";
        if (update) { title = Copying() ? "The update is not finished" : "Relay is not updated yet"; under = Copying() ? "Relay may not work until it is. You can try again." : "Your Relay works as before. You can try again."; }
        string pinError = lastWord;                            // the activation's own last sentence, before the next line is logged
        // for the report: the reason as it was given. The window's own failures have logged their detail just before.
        string reason = m.S("t") == "" ? why + (log.Count > 0 ? " " + log[log.Count - 1] : "")
            : step == "activate" && pinError != "" ? pinError
            : why != "" ? why : string.Join("; ", block.Select(c => c.S("label") + ": " + c.S("note")));
        // not a fault: the person stopped (at the key or the parts too), or the PIN was refused
        bool theirs = stopping || why.StartsWith("The setup was stopped ") || (m.S("t") != "" && step == "activate" && PinRefused(pinError));
        if (why != "") Log(why);                               // word for word in the details, plain here
        if (why.StartsWith("The setup hit an error", StringComparison.OrdinalIgnoreCase)) why = "One step of the setup did not work.";
        string what = why == "" ? "The setup stopped before it was finished." : char.ToUpper(why[0]) + why.Substring(1);
        string todo = "Press **Try again**. What is done is kept. If it stops again, " + Inviter;
        var extra = new List<Button>();
        if (step == "python")
        {
            what = "Relay needs a free program called Python, and it could not be installed by itself.";
            todo = "Check your internet and press **Try again**. If that does not help: press **Get Python**, install it from that page and tick **Add python.exe to PATH**. Then press **Try again**.";
            extra.Add(Ui.Button(new Btn("python", "Get Python", () => Open("https://www.python.org/downloads/")), "EndSecondary"));
        }
        else if (step == "activate")
        {
            string[] w = PinProblem(pinError);
            bool known = w[0] != "That did not work.", words = pinError.EndsWith(".") && !pinError.Contains("Error");      // a sentence, not a program's error
            what = known ? w[0] + " " + nothing : words ? pinError + " " + nothing : "The PIN could not be checked. " + nothing;
            todo = !known ? "Press **Try again**. If it stops again, " + Inviter : w.Length > 2 ? w[1] + " You can close this window and open this file again then." : w[1] + " Then press **Try again**.";
        }
        else if (step == "key")
        {
            what = "The setup stopped at the key. Relay needs one to work.";
            todo = "Press **Try again**. The setup takes you back to the key.";
        }
        else if (block.Count > 0 && why == "")
        {
            what = "This does not work yet: " + string.Join(", ", block.Select(c => c.S("label"))) + ".";
            if (block.Any(c => c.S("id") == "server")) todo = "Restart your PC, then open this setup file again. If it stops again, " + Inviter;
        }
        var head = Ui.Stack(Ui.T(title, 38, "Text", true), Ui.T(under, 19, "RedSoft").At(0, 4)).At(30, 0);
        head.VerticalAlignment = VerticalAlignment.Center;
        if (!theirs) head.Children.Add(Report(reason.Trim() == "" ? what : reason, step, false, m.S("target")));
        var body = Ui.Stack(Ui.Columns("a 1", Ui.Drawing("BigCross", 108, 108), head),
            Ui.Card(Ui.Stack(Ui.T("What happened", 18, "Text", true), Ui.T(what, 17, "RedSoft").At(0, 6)), "RedCard", "RedLine", 24).At(0, 34),
            Ui.Card(Ui.Stack(Ui.T("What to do", 18, "Text", true), Ui.T(todo, 17, "RedSoft").At(0, 6)), "RedCard", "RedLine", 24).At(0, 16)).At(56, 44, 56, 10);
        var again = Ui.Button(new Btn("retry", "Try again", StartSetup), "EndPrimary");
        again.IsDefault = true;
        Button copy = null;
        copy = Ui.Button(new Btn("copy_details", "Copy details", () => { copy.Content = Copy(Details()) ? "Copied" : "Not copied. Try once more"; }), "EndSecondary");
        var all = new List<Button> { again }; all.AddRange(extra); all.Add(copy);
        all.Add(Ui.Button(new Btn("close", "Close", Close), "EndSecondary"));
        ShowFull("failed", "RedBg", body, all.ToArray());
    }

    /// The program is not complete: started from inside the zip, or cut short by the download.
    void ShowNoPack()
    {
        Ui.Root = Root;
        exitCode = 1;
        bool alone = pack.Problem == "alone";
        var head = Ui.Stack(Ui.T("This file is not complete", 38, "Text", true), Ui.T("Nothing was installed.", 19, "RedSoft").At(0, 4)).At(30, 0);
        head.VerticalAlignment = VerticalAlignment.Center;
        var body = Ui.Stack(Ui.Columns("a 1", Ui.Drawing("BigCross", 108, 108), head),
            Ui.Card(Ui.Stack(Ui.T("What happened", 18, "Text", true), Ui.T(alone ? "The files that belong to this program are not next to it." : "The download stopped too early, or the file was changed.", 17, "RedSoft").At(0, 6)), "RedCard", "RedLine", 24).At(0, 34),
            Ui.Card(Ui.Stack(Ui.T("What to do", 18, "Text", true), Ui.T(alone ? "Did you open it from inside a zip file? Close this window, right-click the zip file and choose **Extract All**. Then open Relay-Setup.exe in the new folder." : "Close this window, download Relay-Setup.exe again and open the new file.", 17, "RedSoft").At(0, 6)), "RedCard", "RedLine", 24).At(0, 16)).At(56, 44, 56, 10);
        var close = Ui.Button(new Btn("close", "Close", Close), "EndPrimary");
        close.IsDefault = true;
        ShowFull("no_pack_" + pack.Problem, "RedBg", body, close);
    }

    // ---------------------------------------------------------------- closing before the end

    void ShowQuestion()
    {
        Ui.Root = Root;
        string title = "Stop the setup?", text, keep = "";
        if (StartedRelay())
        {
            title = "Leave the rest for later?";
            text = "Relay is already installed. Only the browser and the Claude settings are left. You can do them any time with **Check Relay** in the Start menu.";
        }
        else if (update) text = Copying() ? "The update is not finished. If you stop now, Relay starts again, but parts of it are still the old version." : "The update has changed nothing yet. If you stop now, Relay keeps working as before.";
        else if (done.Contains("key") && !asking) text = "Relay is still being installed. If you stop now, it does not work yet.";
        else text = "Relay is not installed yet.";
        if (update && !StartedRelay()) keep = "To finish the update, open this file again.";
        else if (!StartedRelay())
        {
            if (done.Contains("copy")) keep = "What is done so far is kept.";
            else if (done.Contains("key")) keep = isPublic ? "Your key is saved." : "Your PIN and your key are saved. You do not need them again.";
            else if (done.Contains("activate") && !isPublic) keep = "Your PIN is saved. You do not need it again.";
            keep = (keep == "" ? "" : keep + " ") + "To go on later, open this file again.";
        }
        var stay = Ui.Button(new Btn("keep", "Keep going", CloseQuestion), "Primary");
        var stop = Ui.Button(new Btn("stop", StartedRelay() ? "Close, do it later" : "Stop the setup", Stop), "Secondary").At(12, 0);
        ShowCard(title, text, keep, Ui.Row(stay, stop));
        if (window != null) stay.Focus();
        if (Shown != null) Shown("question");
    }
    void ShowStopping() { ShowCard("Closing...", "This takes a few seconds.", "", null); }
    void ShowCard(string title, string text, string more, UIElement buttons)
    {
        var body = Ui.Stack(Ui.T(title, 24, "Text", true), Ui.T(text, 16).At(0, 10), more == "" ? null : Ui.T(more, 16).At(0, 10));
        if (buttons != null) { ((FrameworkElement)buttons).At(0, 24); body.Children.Add(buttons); }
        var card = Ui.Card(body, "Card", "LineStrong", 32);
        card.Width = 560; card.VerticalAlignment = VerticalAlignment.Center;
        question.Children.Clear(); question.Children.Add(card);
        question.Visibility = Visibility.Visible;
        KeyboardNavigation.SetTabNavigation(question, KeyboardNavigationMode.Cycle);
    }
    void CloseQuestion() { question.Visibility = Visibility.Collapsed; question.Children.Clear(); }
}
