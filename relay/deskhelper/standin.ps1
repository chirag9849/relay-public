<#
Test stand-in for the Claude desktop app window (WPF, so it has real UI Automation patterns).
Exposes the same UI Automation names the helper relies on:
  RadioButton "Claude" and "Code" (SelectionItem), a decoy Text "Claude",
  Edit "Write your prompt to Claude" (Value),
  Button "Model: Opus 5.5 High" (ExpandCollapse) whose menu has RadioButtons "Opus 5.5 For complex ...",
  MenuItem "More models" (ExpandCollapse, holds Sonnet and Haiku unless -Flat), MenuItem "Effort High" with the
  RadioButtons Low, Medium, High, "Extra ..." and Max, and the decoy "Extra usage".
Test controls (no keystrokes are ever sent): it polls <dir>\draft.txt and <dir>\tab.txt, and writes <dir>\standin.json
with the model button name, tab, key and mouse counts, whether it is the active window and the composer rectangle.
Reply simulation: <dir>\cmd.txt "<n> send|stream|done" (empties the box / adds reply text / adds Copy and Retry buttons).
Chat capture stand-in (-Chat, tests of ChatCapture.ps1; the shape ChatCapture.ps1's header describes, seen live 30 Nov 2026):
  a Document element whose Value is the page address (-Url, or "https://claude.ai/chat/<guid>"), and messages as Groups
  named "Message N of M", each with a first Text of class "sr-only select-none" ("You said: ..."). <dir>\chat.txt holds
  "<n> <verb> <text>" (n changes with every command): user <text> / claude <text> (a whole message), begin (an empty reply
  and the Stop button), append <text> (one more paragraph in the last reply: it streams), block <name> (a button named
  like a thinking or tool block inside the last reply), status <text> / statusopen <text> (the thinking line, folded or
  unfolded, at the top of the last reply), file <name> (a file tile in the last message), bar (the row of buttons at the end of the
  last reply, scrolled into view), scroll top|end, stop on|off (the Stop button), url <address>, private on|off (a
  button named "Incognito chat"), select <text> (with -SidePage: what is selected on the page; nothing for no selection). cmd.txt "done" still adds Copy and Retry below the messages. Nothing is ever typed.
Run with: powershell -STA -File standin.ps1 -Dir <dir> [-Missing Sonnet] [-Flat] [-KeepOpen] [-NoActivate] [-Invisible]
          [-Fable (the menu also has Fable)] [-OnFable (and the chat starts on it)]
          [-Messages N -MessageChars C] [-Width W] [-Height H] [-Chat [-Url <address>]]
#>
param(
    [Parameter(Mandatory = $true)][string]$Dir,
    [string]$Missing = '',
    [switch]$Flat,
    [switch]$Fable,          # the menu also offers Fable
    [switch]$OnFable,        # with -Fable: the chat starts on Fable
    [switch]$KeepOpen,
    [switch]$NoActivate,
    [switch]$Invisible,      # tests: borderless, fully see-through, no taskbar button (still a real window for UI Automation)
    [int]$Messages = 0,
    [int]$MessageChars = 200,
    [string]$Attach = '',    # "name|size,name|size": attached-file thumbnails above the composer ("" name = no readable name)
    [string]$Paste = '',     # "120 lines|first preview line": a pasted-block thumbnail
    [switch]$SidePage,       # a second page (Document) beside the app's own, as its browser pane: 40,000 characters and a file tile over the chat's column
    [switch]$Stop,           # a "Stop" button beside the box, as while Claude answers; cmd.txt "stopgone" / "stopback" / "focusbox|focusstop|focusplain|focusmenu|focusdialog|focussheet|focussearch": where it says the keyboard is; "stopother": the same button becomes "Stop dictation"; "busy" / "idle": the text "Claude is responding"; "stopswap": 12 new Stop buttons, one each 75 ms; "boxswap": a new message box; "chatswap": a new row with a new box, its Stop 150 ms later
    [switch]$Split,          # with -Stop: a second chat right of the first, as in the app's split view: its own box and Stop. The verbs above with a 2 (stopgone2, stopback2, idle2, focusbox2, focusstop2, focusplain2) are for it; focusplain0: a button of neither chat; "draft2": Send in Stop's place and the sign; "wide<n>": the first chat is n wide; "close2" / "open2"
    [switch]$ReadOnlyBox,    # the box refuses SetValue (tests the copy fallback of "Add to my message")
    [switch]$Send,           # with -Chat: a "Send message" button beside the box, usable while the box has words: it empties the box and shows them as his message (standin.json: sends, sent)
    [switch]$NoTabs,         # the app layout seen 28 Nov: no Claude / Code radio buttons, the Code tab box is "Prompt"
    [int]$Left = 120,        # window position (placement tests move the composer near a screen edge)
    [int]$Top = 120,
    [switch]$Chat,           # tests of Chat tab capture: a page address (Document) and message blocks with the app's class names
    [int]$Width = 760,       # window width
    [int]$Height = 640,      # window height
    [string]$Url = 'https://claude.ai/chat/0f3a9c1e-1111-4222-8333-444455556666'
)
$ErrorActionPreference = 'Stop'
Add-Type -ReferencedAssemblies PresentationFramework, PresentationCore, WindowsBase, System.Xaml, UIAutomationProvider, UIAutomationTypes -TypeDefinition @'
using System;
using System.IO;
using System.Text;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Automation;
using System.Windows.Automation.Peers;
using System.Windows.Automation.Provider;
using System.Windows.Threading;
using System.Runtime.InteropServices;

public class ExpBtn : Button
{
    public FrameworkElement Target;
    public string TypeName = "Button";
    public bool IsOpen { get { return Target != null && Target.Visibility == Visibility.Visible; } }
    public void SetOpen(bool v) { if (Target != null) Target.Visibility = v ? Visibility.Visible : Visibility.Collapsed; }
    protected override AutomationPeer OnCreateAutomationPeer() { return new ExpBtnPeer(this); }
}

public class ExpBtnPeer : ButtonAutomationPeer, IExpandCollapseProvider
{
    private ExpBtn b;
    public ExpBtnPeer(ExpBtn o) : base(o) { b = o; }
    protected override AutomationControlType GetAutomationControlTypeCore()
    {
        return b.TypeName == "MenuItem" ? AutomationControlType.MenuItem : AutomationControlType.Button;
    }
    public override object GetPattern(PatternInterface pi)
    {
        if (pi == PatternInterface.ExpandCollapse) return this;
        return base.GetPattern(pi);
    }
    public void Expand() { StandIn.actions++; b.SetOpen(true); }
    public void Collapse() { StandIn.actions++; b.SetOpen(false); }
    public ExpandCollapseState ExpandCollapseState
    {
        get { return b.IsOpen ? ExpandCollapseState.Expanded : ExpandCollapseState.Collapsed; }
    }
}

public static class StandInWin
{
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, IntPtr pid);
    [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool attach);
    [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] public static extern int GetWindowLong(IntPtr h, int i);
    [DllImport("user32.dll")] public static extern int SetWindowLong(IntPtr h, int i, int v);
    // Click-through (WS_EX_TRANSPARENT): a real mouse click on the see-through window goes to whatever is under it.
    // No-activate (WS_EX_NOACTIVATE): Windows never hands it his keyboard, so his typing cannot go into an unseen window.
    public static void ClickThrough(IntPtr h) { SetWindowLong(h, -20, GetWindowLong(h, -20) | 0x20 | 0x08000000); }
    public static void Front(IntPtr h)
    {
        IntPtr fg = GetForegroundWindow();
        uint fgThread = GetWindowThreadProcessId(fg, IntPtr.Zero);
        uint me = GetCurrentThreadId();
        if (fgThread != me) AttachThreadInput(me, fgThread, true);
        SetForegroundWindow(h);
        if (fgThread != me) AttachThreadInput(me, fgThread, false);
    }
}

// One message of the page (-Chat): a panel whose UI Automation ClassName is the HTML class the real app gives it.
public class ChatMsg : StackPanel
{
    public string ClassText = "";
    public string NameText = "";
    protected override AutomationPeer OnCreateAutomationPeer() { return new ChatMsgPeer(this); }
}

public class ChatMsgPeer : FrameworkElementAutomationPeer
{
    private ChatMsg m;
    public ChatMsgPeer(ChatMsg o) : base(o) { m = o; }
    protected override string GetClassNameCore() { return m.ClassText; }
    protected override string GetNameCore() { return m.NameText; }
    protected override AutomationControlType GetAutomationControlTypeCore() { return AutomationControlType.Group; }
    protected override bool IsControlElementCore() { return true; }
    protected override bool IsContentElementCore() { return true; }
}

// The screen-reader heading of a message (-Chat): a Text whose ClassName is the HTML class.
public class SrText : TextBlock
{
    protected override AutomationPeer OnCreateAutomationPeer() { return new SrTextPeer(this); }
}

public class SrTextPeer : TextBlockAutomationPeer
{
    public SrTextPeer(SrText o) : base(o) { }
    protected override string GetClassNameCore() { return "sr-only select-none"; }
}

// Words only the raw view has, as the app's page keeps those of a list or a table.
public class RawText : TextBlock
{
    protected override AutomationPeer OnCreateAutomationPeer() { return new RawTextPeer(this); }
    class RawTextPeer : TextBlockAutomationPeer { public RawTextPeer(RawText o) : base(o) { } protected override bool IsControlElementCore() { return false; } }
}

// The page address (-Chat): a Document element with a read-only Value, as the app's page shows one.
public class DocBox : Border
{
    public string Url = "";
    public TextBox Sel;      // its selection is the page's
    protected override AutomationPeer OnCreateAutomationPeer() { return new DocBoxPeer(this); }
}

public class DocBoxPeer : FrameworkElementAutomationPeer, IValueProvider
{
    private DocBox d;
    public DocBoxPeer(DocBox o) : base(o) { d = o; }
    protected override string GetClassNameCore() { return "DocBox"; }
    protected override AutomationControlType GetAutomationControlTypeCore() { return AutomationControlType.Document; }
    protected override bool IsControlElementCore() { return true; }
    protected override bool IsContentElementCore() { return true; }
    public override object GetPattern(PatternInterface pi)
    {
        if (pi == PatternInterface.Value) return this;
        if (pi == PatternInterface.Text && d.Sel != null) return new TextBoxAutomationPeer(d.Sel).GetPattern(pi);
        return base.GetPattern(pi);
    }
    public string Value { get { return d.Url; } }
    public bool IsReadOnly { get { return true; } }
    public void SetValue(string v) { throw new InvalidOperationException("read only"); }
}

// These say they have the keyboard when a test says so: a hidden desktop gives no window the focus.
public class PromptBox : TextBox
{
    public string Key = "box";
    protected override AutomationPeer OnCreateAutomationPeer() { return new PromptPeer(this); }
    class PromptPeer : TextBoxAutomationPeer { public PromptPeer(TextBox o) : base(o) { } protected override bool HasKeyboardFocusCore() { return StandIn.Focus == ((PromptBox)Owner).Key; } }
}
public class KeyBtn : Button
{
    public string Key = "stop";
    protected override AutomationPeer OnCreateAutomationPeer() { return new KeyPeer(this); }
    class KeyPeer : ButtonAutomationPeer { public KeyPeer(Button o) : base(o) { } protected override bool HasKeyboardFocusCore() { return StandIn.Focus == ((KeyBtn)Owner).Key; } }
}
public class SendBtn : Button
{
    protected override AutomationPeer OnCreateAutomationPeer() { return new SendPeer(this); }
    class SendPeer : ButtonAutomationPeer { public SendPeer(Button o) : base(o) { } protected override bool IsEnabledCore() { StandIn.Raced(); return base.IsEnabledCore(); } }
}
// A menu or a dialog of the page, with one button in it.
public class KindPanel : StackPanel
{
    public AutomationControlType Kind;
    public bool Dialog;
    public KindPanel(AutomationControlType kind, string key) { Kind = kind; if (key != "") Children.Add(new KeyBtn { Key = key, Content = key }); }
    protected override AutomationPeer OnCreateAutomationPeer() { return new KindPeer(this); }
    class KindPeer : FrameworkElementAutomationPeer { public KindPeer(KindPanel o) : base(o) { } protected override AutomationControlType GetAutomationControlTypeCore() { return ((KindPanel)Owner).Kind; } protected override bool IsDialogCore() { return ((KindPanel)Owner).Dialog; } }
}

public class StandIn
{
    public static string Focus = "box";
    static int stopPresses = 0, stopPresses2 = 0, stopBack = 0;      // stopBack: the tick count when Stop last came back
    static Button NewStop(string key = "stop")
    {
        Button b = new KeyBtn { Key = key }; b.Content = "Stop"; SetName(b, "Stop"); b.Click += delegate { if (key == "stop") stopPresses++; else stopPresses2++; }; b.Width = 35; b.Height = 35;
        return b;
    }
    public static string dir;
    public static int actions = 0;   // UI Automation action calls that reached this window (expand, collapse, pick)
    static Window win;
    public static int WinLeft = 120, WinTop = 120;
    static TextBox box;
    static ExpBtn modelBtn, moreBtn, effortBtn;
    static StackPanel menu, morePanel, effortPanel, conv;
    static ScrollViewer sv;
    static KindPanel bar, chat2;      // chat2: the second chat (-Split)
    static Grid chats;
    static ChatMsg proText;      // the text of a project's answer
    static string lastCmd = "";
    static string model = "Opus 5.5", effort = "High";
    static int keys = 0, clicks = 0, deact = 0;
    static string tab = "chat";
    static string lastDraft = "", lastTab = "", lastJson = "", lastChat = "";
    public static bool SidePage, Stop, Split, Send;
    static int sends = 0; static string sent = "";
    // "race <address or words>": what he does in the moment between the helper's look at the chat and its press on Send
    static string Race = "";
    public static void Raced()
    {
        if (Race == "" || box.Text == "") return;
        string r = Race; Race = "";
        if (r.StartsWith("https:")) doc.Url = r; else box.Text += r;
    }
    static TextBox sel = new TextBox { AcceptsReturn = true };
    public static bool Chat;
    public static string ChatUrl = "";
    public static int WinWidth = 760, WinHeight = 640;
    public static bool Fable, OnFable;
    static DocBox doc;
    static Button stopBtn, incognitoBtn;
    static StackPanel chatBar;
    // A button that is only Collapsed is still read by UI Automation; a real page's hidden button is not. So take it out.
    static void Shown(Button b, bool on)
    {
        if (b == null || chatBar == null) return;
        if (on) { if (!chatBar.Children.Contains(b)) chatBar.Children.Add(b); }
        else chatBar.Children.Remove(b);
    }
    static ChatMsg lastReply;
    static ChatMsg Part(string cls, params UIElement[] kids) { ChatMsg m = new ChatMsg(); m.ClassText = cls; foreach (UIElement u in kids) m.Children.Add(u); return m; }
    static StackPanel Row(params UIElement[] kids) { StackPanel p = Part("", kids); p.Orientation = Orientation.Horizontal; return p; }

    static System.Collections.Generic.List<ChatMsg> msgs = new System.Collections.Generic.List<ChatMsg>();

    // One message of the page.
    static ChatMsg Msg(string who, string text)
    {
        ChatMsg m = new ChatMsg();
        m.ClassText = "rounded-lg";
        SrText h = new SrText(); h.Text = who + ": " + text; m.Children.Add(h);
        if (text != "") m.Children.Add(Tb(text));
        conv.Children.Add(m);
        msgs.Add(m);
        for (int i = 0; i < msgs.Count; i++) msgs[i].NameText = "Message " + (i + 1) + " of " + msgs.Count;
        return m;
    }

    // The row under a finished answer.
    static KindPanel Bar()
    {
        bar = new KindPanel(AutomationControlType.ToolBar, ""); SetName(bar, "Message actions"); bar.Orientation = Orientation.Horizontal;
        foreach (string n in new string[] { "Copy", "Give positive feedback", "Give negative feedback", "Retry" }) bar.Children.Add(Btn(n));
        return bar;
    }

    static string Place(Button b, string next)      // where it is on the screen, then the next one's place
    {
        if (PresentationSource.FromVisual(b) == null) return next;
        Point t = b.PointToScreen(new Point(0, 0)), e = b.PointToScreen(new Point(b.ActualWidth, b.ActualHeight));
        return (int)t.X + "," + (int)t.Y + "," + (int)(e.X - t.X) + "," + (int)(e.Y - t.Y) + (next == "" ? "" : "," + next);
    }

    static string BarRect()      // up to its last button; in a project the answer's text
    {
        if (proText != null) { Point t = proText.PointToScreen(new Point(0, 0)), e = proText.PointToScreen(new Point(proText.ActualWidth, proText.ActualHeight)); return (int)t.X + "," + (int)t.Y + "," + (int)(e.X - t.X) + "," + (int)(e.Y - t.Y); }
        if (bar == null || !bar.IsVisible) return "";
        FrameworkElement last = (FrameworkElement)bar.Children[bar.Children.Count - 1];
        Point a = bar.PointToScreen(new Point(0, 0)), b = last.PointToScreen(new Point(last.ActualWidth, last.ActualHeight));
        return (int)a.X + "," + (int)a.Y + "," + (int)(b.X - a.X) + "," + (int)(b.Y - a.Y);
    }

    static void StatusLine(string text, bool open)
    {
        ChatMsg s = new ChatMsg(); s.ClassText = "group/status-line flex";
        StackPanel body = new StackPanel(); body.Visibility = open ? Visibility.Visible : Visibility.Collapsed;
        body.Children.Add(Tb("the thinking itself"));
        ExpBtn b = new ExpBtn(); b.Content = ">"; SetName(b, ">"); b.Target = body;
        s.Children.Add(Tb(text)); s.Children.Add(b);
        lastReply.Children.Insert(1, s);
        if (open) lastReply.Children.Insert(2, body);   // a folded part is not on the page (Collapsed alone would still be read)
    }

    // chat.txt: "<n> <verb> <text>" (see the header). Only changes what the window shows; nothing is typed or sent.
    static void ChatCommand(string c)
    {
        string[] p = c.Split(new char[] { ' ' }, 3);
        if (p.Length < 2) return;
        string verb = p[1];
        string arg = p.Length > 2 ? p[2] : "";
        if (verb == "user") Msg("You said", arg);
        else if (verb == "claude") lastReply = Msg("Claude responded", arg);
        else if (verb == "begin")
        {
            lastReply = Msg("Claude responded", "");
            Shown(stopBtn, true);
        }
        else if (verb == "append") { if (lastReply != null) lastReply.Children.Add(Tb(arg)); }
        else if (verb == "item")      // "<bold> <rest>|<cell>|<cell>": a list item and a table row
        {
            string[] q = arg.Split('|'); int at = q[0].IndexOf(' ');
            StackPanel li = Row(Tb(q[0].Substring(0, at)), new RawText { Text = q[0].Substring(at) }), tr = Row();
            foreach (string c1 in new string[] { q[1], q[2] }) { KindPanel cell = new KindPanel(AutomationControlType.DataItem, ""); cell.Children.Add(new RawText { Text = c1 }); tr.Children.Add(cell); }
            lastReply.Children.Add(li); lastReply.Children.Add(tr);
        }
        else if (verb == "feed" || verb == "feedcut")      // the Code tab's message list: one finished answer in several parts; feedcut: its start is not on the page
        {
            ChatMsg list = new ChatMsg(); ChatMsg feed = Part("", list); feed.NameText = "Chat messages";
            if (verb == "feed")
            {
                SrText h = new SrText(); h.Text = "Claude responded: x";
                ChatMsg first = Part("relative", h, Part("group/message-row flex", Tb("First words."))); first.NameText = "Message 4"; list.Children.Add(first);
            }
            list.Children.Add(Part("relative", Part("group/message-row flex", Part("group/status flex", Btn("Ran a command"), Tb("TOOL LINE")))));
            list.Children.Add(Part("", Tb("A CARD")));
            list.Children.Add(Part("relative", Part("group/message-row flex", Row(Tb("See "), Btn("notes.txt"), Tb(" for the rest.")))));
            list.Children.Add(Bar());
            conv.Children.Clear(); conv.Children.Add(feed);
        }
        else if (verb == "project")      // a project's list: a tall answer with its row of buttons, time and date at its top
        {
            SrText h = new SrText(); h.Text = "Claude responded: x";
            proText = Part("group/message-row relative flex", h, Tb("First words."), new Border { Height = 900 }, Tb("Last words."));
            StackPanel top = Row(Tb("4m ago"), Tb("Tuesday"), Bar()); top.VerticalAlignment = VerticalAlignment.Top;
            Grid both = new Grid(); both.Children.Add(proText); both.Children.Add(top);
            ChatMsg m = Part("relative", Part("group/msg group/message-row relative", both)); m.NameText = "Message 7";
            ChatMsg feed = Part("", Part("", m, new Border { Height = 50 })); feed.NameText = "Chat messages";
            conv.Children.Clear(); conv.Children.Add(feed); sv.ScrollToEnd();
        }
        else if (verb == "block") { if (lastReply != null) lastReply.Children.Add(Btn(arg)); }
        else if (verb == "status") { if (lastReply != null) StatusLine(arg, false); }
        else if (verb == "statusopen") { if (lastReply != null) StatusLine(arg, true); }
        else if (verb == "file") { ChatMsg f = new ChatMsg(); f.ClassText = "group/tile relative"; f.Children.Add(Tb(arg)); msgs[msgs.Count - 1].Children.Add(f); }
        else if (verb == "bar")
        {
            if (bar != null && bar.Parent == lastReply) lastReply.Children.Remove(bar);
            lastReply.Children.Add(Bar()); sv.ScrollToEnd();
        }
        else if (verb == "scroll") { if (arg == "top") sv.ScrollToTop(); else sv.ScrollToEnd(); }
        else if (verb == "stop") Shown(stopBtn, arg != "off");
        else if (verb == "url") { if (doc != null) doc.Url = arg; }
        else if (verb == "race") Race = arg;
        else if (verb == "private") Shown(incognitoBtn, arg == "on");
        else if (verb == "select") { sel.Text = arg; sel.SelectAll(); }
    }

    static void SetName(DependencyObject d, string n) { AutomationProperties.SetName(d, n); }

    static RadioButton Radio(string group, string name, string desc, Action<string> onPick)
    {
        RadioButton r = new RadioButton();
        r.GroupName = group;
        string full = desc == null ? name : name + " " + desc;
        r.Content = full;
        SetName(r, full);
        r.Checked += delegate { actions++; onPick(name); };
        return r;
    }

    static void Refresh()
    {
        string n = "Model: " + model + " " + effort;
        SetName(modelBtn, n);
        modelBtn.Content = n;
        SetName(effortBtn, "Effort " + effort);
        effortBtn.Content = "Effort " + effort;
    }

    static void AfterPick()
    {
        Refresh();
        if (!KeepOpen) { menu.Visibility = Visibility.Collapsed; morePanel.Visibility = Visibility.Collapsed; effortPanel.Visibility = Visibility.Collapsed; }
    }
    public static bool KeepOpen;
    public static bool NoTabs;

    static Button Btn(string name)
    {
        Button b = new Button(); b.Content = name; SetName(b, name); return b;
    }

    static TextBlock Tb(string t)
    {
        TextBlock x = new TextBlock(); x.Text = t; x.TextWrapping = TextWrapping.NoWrap; return x;
    }

    public static void Run(string d, string missing, bool flat, bool keepOpen, bool noActivate, bool invisible, int messages, int msgChars,
                           string attach, string paste, bool readOnlyBox)
    {
        dir = d; KeepOpen = keepOpen;
        Application app = new Application();
        win = new Window();
        win.Title = "Claude (stand-in)";
        if (invisible)
        {
            win.WindowStyle = WindowStyle.None; win.AllowsTransparency = true; win.Background = System.Windows.Media.Brushes.White;
            win.Opacity = 0; win.ShowInTaskbar = false; win.ResizeMode = ResizeMode.NoResize;   // 0: 1% white showed as a faint box
        }
        win.Left = WinLeft; win.Top = WinTop; win.Width = WinWidth; win.Height = WinHeight;
        win.ShowActivated = !noActivate;
        win.PreviewKeyDown += delegate { keys++; };
        win.PreviewTextInput += delegate { keys++; };
        win.PreviewMouseDown += delegate { clicks++; };
        win.Deactivated += delegate { deact++; };

        StackPanel root = new StackPanel();
        if (SidePage)
        {
            DocBox page = new DocBox(); page.Child = root; page.Sel = sel;
            StackPanel other = new StackPanel(); other.VerticalAlignment = VerticalAlignment.Top;
            other.Children.Add(Tb(new string('s', 40000)));
            other.Children.Add(Tb("other.pdf")); other.Children.Add(Btn("Remove other.pdf"));
            DocBox side = new DocBox(); side.Child = other;
            Grid both = new Grid(); both.Children.Add(page); both.Children.Add(side);
            win.Content = both;
        }
        else if (Split)
        {
            KindPanel first = new KindPanel(AutomationControlType.Group, ""); first.Children.Add(root);
            chat2 = new KindPanel(AutomationControlType.Group, "");
            chats = new Grid(); chats.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(760) }); chats.ColumnDefinitions.Add(new ColumnDefinition());
            Grid.SetColumn(chat2, 1); chats.Children.Add(first); chats.Children.Add(chat2);
            chats.Children.Add(new KeyBtn { Key = "plain0", Content = "of neither chat", VerticalAlignment = VerticalAlignment.Bottom });
            win.Content = chats;
        }
        else win.Content = root;

        StackPanel tabs = new StackPanel(); tabs.Orientation = Orientation.Horizontal;
        RadioButton tClaude = new RadioButton(); tClaude.Content = "Claude"; SetName(tClaude, "Claude"); tClaude.GroupName = "tabs"; tClaude.IsChecked = true;
        RadioButton tCode = new RadioButton(); tCode.Content = "Code"; SetName(tCode, "Code"); tCode.GroupName = "tabs";
        TextBlock decoy = new TextBlock(); decoy.Text = "Claude"; SetName(decoy, "Claude");
        if (!NoTabs) { tabs.Children.Add(tClaude); tabs.Children.Add(tCode); }
        tabs.Children.Add(decoy);
        root.Children.Add(tabs);

        if (Chat)
        {
            doc = new DocBox(); doc.Url = ChatUrl; doc.Width = 40; doc.Height = 4;
            root.Children.Add(doc);
            StackPanel bar = new StackPanel(); bar.Orientation = Orientation.Horizontal;
            chatBar = bar;
            stopBtn = Btn("Stop response");
            incognitoBtn = Btn("Incognito chat");
            root.Children.Add(bar);
        }

        sv = new ScrollViewer(); sv.Height = Chat ? 380 : 200;
        conv = new StackPanel(); sv.Content = conv;
        TextBlock greet = new TextBlock(); greet.Text = "Good evening"; conv.Children.Add(greet);
        for (int i = 0; i < messages; i++)
        {
            TextBlock t = new TextBlock();
            t.Text = new string((char)('a' + (i % 26)), msgChars); t.TextWrapping = TextWrapping.NoWrap;
            conv.Children.Add(t);
        }
        if (messages > 0)
        {
            Button copy = new Button(); copy.Content = "Copy"; SetName(copy, "Copy"); conv.Children.Add(copy);
            Button retry = new Button(); retry.Content = "Retry"; SetName(retry, "Retry"); conv.Children.Add(retry);
        }
        root.Children.Add(sv);

        // Thumbnails above the composer: attach = "name|size,name|size" (empty name: a thumbnail with no readable name),
        // paste = "<count text>|<preview text>" (a pasted block). Names are the ones the helper's config expects, not verified live.
        StackPanel thumbs = new StackPanel(); thumbs.Orientation = Orientation.Horizontal;
        if (!string.IsNullOrEmpty(paste))
        {
            string[] pp = paste.Split('|');
            StackPanel sp = new StackPanel(); sp.Width = 170;
            sp.Children.Add(Tb("Pasted text"));
            if (pp.Length > 1 && pp[1] != "") sp.Children.Add(Tb(pp[1]));
            if (pp[0] != "") sp.Children.Add(Tb(pp[0]));
            sp.Children.Add(Btn("Remove attachment"));
            thumbs.Children.Add(sp);
        }
        if (!string.IsNullOrEmpty(attach))
        {
            foreach (string item in attach.Split(','))
            {
                string[] ap = item.Split('|');
                StackPanel sp = new StackPanel(); sp.Width = 170;
                if (ap[0] != "") sp.Children.Add(Tb(ap[0]));
                if (ap.Length > 1 && ap[1] != "") sp.Children.Add(Tb(ap[1]));
                sp.Children.Add(Btn("Remove attachment"));
                thumbs.Children.Add(sp);
            }
        }
        root.Children.Add(thumbs);

        box = new PromptBox(); box.Width = 600; box.Height = 60; box.AcceptsReturn = true; box.IsReadOnly = readOnlyBox;
        SetName(box, NoTabs ? "Prompt" : "Write your prompt to Claude");
        modelBtn = new ExpBtn(); modelBtn.Width = 200;
        menu = new StackPanel(); menu.Visibility = Visibility.Collapsed;
        modelBtn.Target = menu;
        KindPanel row2 = new KindPanel(AutomationControlType.Group, "");
        StackPanel row = Stop ? new KindPanel(AutomationControlType.Group, "") : new StackPanel(); row.Orientation = Orientation.Horizontal;      // with Stop: a group round the box, as in the app
        row.Children.Add(box);
        if (Stop) root.LayoutUpdated += delegate      // else UI Automation shows a new button up to 0.7 s late
        {
            foreach (UIElement u in Split ? new UIElement[] { win, row, chats.Children[0], chat2, row2 } : new UIElement[] { win, row }) { AutomationPeer e = UIElementAutomationPeer.FromElement(u); if (e != null) e.ResetChildrenCache(); }
        };
        Button boxStop = NewStop();
        TextBlock busySign = Tb("Claude is responding"), busySign2 = Tb("Claude is responding");
        Button boxStop2 = NewStop("stop2"), send2 = Btn("Send");
        send2.Width = send2.Height = 35;
        TextBox box2 = new PromptBox { Key = "box2", Width = 400, Height = 60 }; SetName(box2, AutomationProperties.GetName(box));
        if (Split)
        {
            box2.Margin = new Thickness(20, 0, 0, 0);
            row2.Orientation = Orientation.Horizontal; row2.Children.Add(box2); if (Stop) row2.Children.Add(boxStop2);
            chat2.Children.Add(new Border { Height = 220 }); chat2.Children.Add(row2); chat2.Children.Add(new KeyBtn { Key = "plain2", Content = "plain" });
        }
        Button dictation = Btn("Dictate"); dictation.Width = 28;
        if (Stop)
        {
            row.Children.Add(dictation);
            row.Children.Add(boxStop);
            conv.Children.Add(Btn("Stop all")); conv.Children.Add(Btn("Stop this task"));
        }
        row.Children.Add(modelBtn);
        root.Children.Add(row);
        if (Send)
        {
            Button send = new SendBtn(); send.Content = "Send message"; SetName(send, "Send message"); send.Width = 60; send.IsEnabled = false; row.Children.Insert(1, send); box.Width = 460;
            box.TextChanged += delegate { send.IsEnabled = box.Text.Trim() != ""; };
            send.Click += delegate { sends++; sent = box.Text; Msg("You said", box.Text); box.Text = ""; sv.ScrollToEnd(); };
        }
        if (Stop)      // not in conv: its scroll area is a Pane, where Esc is left alone
        {
            root.Children.Add(new KeyBtn { Key = "plain", Content = "plain" });
            root.Children.Add(new KindPanel(AutomationControlType.Menu, "menu"));
            root.Children.Add(new KindPanel(AutomationControlType.Window, "dialog"));
            root.Children.Add(new KindPanel(AutomationControlType.Group, "sheet") { Dialog = true });
            root.Children.Add(new PromptBox { Key = "search" });
        }

        morePanel = new StackPanel(); morePanel.Visibility = Visibility.Collapsed;
        effortPanel = new StackPanel(); effortPanel.Visibility = Visibility.Collapsed;
        Action<string> pickModel = delegate(string n)
        {
            model = n == "Opus" ? "Opus 5.5" : n == "Sonnet" ? "Sonnet 5.5" : n == "Fable" ? "Fable 5.5" : "Haiku 5.5";
            effort = n == "Opus" ? "High" : "Medium";
            AfterPick();
        };
        string[] list = new string[] { "Opus", "Sonnet", "Haiku" };
        string[] desc = new string[] { "For complex work and everyday tasks", "For everyday tasks", "Fastest for quick answers" };
        if (Fable) { list = new string[] { "Opus", "Sonnet", "Haiku", "Fable" }; desc = new string[] { desc[0], desc[1], desc[2], "For the hardest problems" }; }
        if (OnFable) model = "Fable 5.5";
        for (int i = 0; i < list.Length; i++)
        {
            if (missing != null && missing.Split(',').Length > 0 && Array.IndexOf(missing.Split(','), list[i]) >= 0) continue;
            RadioButton r = Radio("models", list[i] == "Opus" ? "Opus 5.5" : list[i] + " 5.5", desc[i],
                delegate(string nm) { pickModel(nm.Split(' ')[0]); });
            if (list[i] == "Opus" || flat) menu.Children.Add(r); else morePanel.Children.Add(r);
        }
        if (!flat)
        {
            moreBtn = new ExpBtn(); moreBtn.Content = "More models"; SetName(moreBtn, "More models");
            moreBtn.TypeName = "MenuItem"; moreBtn.Target = morePanel;
            menu.Children.Add(moreBtn); menu.Children.Add(morePanel);
        }
        effortBtn = new ExpBtn(); effortBtn.TypeName = "MenuItem"; effortBtn.Target = effortPanel;
        menu.Children.Add(effortBtn); menu.Children.Add(effortPanel);
        // The real app's item is "Extra" (here with a description, as other items have). "Extra usage" is a decoy that
        // comes first: a helper that picks it shows up in the model button. -Missing can name an effort too.
        effortPanel.Children.Add(Radio("effort", "Extra usage", null, delegate(string e) { effort = e; AfterPick(); }));
        string[] efs = new string[] { "Low", "Medium", "High", "Extra", "Max" };
        for (int i = 0; i < efs.Length; i++)
        {
            if (missing != null && Array.IndexOf(missing.Split(','), efs[i]) >= 0) continue;
            effortPanel.Children.Add(Radio("effort", efs[i], efs[i] == "Extra" ? "Thinks longer for hard tasks" : null,
                delegate(string e) { effort = e; AfterPick(); }));
        }
        root.Children.Add(menu);
        Refresh();

        DispatcherTimer timer = new DispatcherTimer();
        timer.Interval = TimeSpan.FromMilliseconds(80);
        timer.Tick += delegate
        {
            try
            {
                string pd = Path.Combine(dir, "draft.txt");
                if (File.Exists(pd))
                {
                    string t = File.ReadAllText(pd, Encoding.UTF8);
                    if (t != lastDraft) { lastDraft = t; box.Text = t; }
                }
                string pt = Path.Combine(dir, "tab.txt");
                if (File.Exists(pt))
                {
                    string t = File.ReadAllText(pt, Encoding.UTF8).Trim();
                    if (t != lastTab) { lastTab = t; if (t == "code") tCode.IsChecked = true; else tClaude.IsChecked = true; }
                }
                // Reply simulation (no keystrokes ever sent): cmd.txt holds "<n> <verb>". send = the box is emptied as if the
                // message was sent; stream = reply text appears; done = the message action buttons (Copy, Retry) appear.
                string pc = Path.Combine(dir, "cmd.txt");
                if (File.Exists(pc))
                {
                    string c = File.ReadAllText(pc, Encoding.UTF8).Trim();
                    if (c != lastCmd)
                    {
                        lastCmd = c;
                        string verb = c.Substring(c.LastIndexOf(' ') + 1);
                        if (verb == "send") { box.Text = ""; }
                        else if (verb.StartsWith("focus")) Focus = verb.Substring(5);
                        else if (verb == "record" || verb == "recorded") SetName(dictation, verb == "record" ? "Stop dictation" : "Dictate");
                        else if (verb == "stopother") SetName(boxStop, "Stop dictation");
                        else if (verb == "busy") { busySign.Text = "Claude is responding"; conv.Children.Insert(0, busySign); }
                        else if (verb == "idle") { busySign.Text = ""; conv.Children.Remove(busySign); }
                        else if (verb == "idle2") { busySign2.Text = ""; chat2.Children.Remove(busySign2); }
                        else if (verb == "draft2") { chat2.Children.Insert(0, busySign2); row2.Children.Remove(boxStop2); row2.Children.Add(send2); }
                        else if (verb == "stopgone2") row2.Children.Remove(boxStop2);
                        else if (verb == "stopback2") { row2.Children.Remove(send2); row2.Children.Add(boxStop2); }
                        else if (verb == "close2" || verb == "open2")
                        {
                            bool open = verb == "open2";
                            if (open) chats.Children.Add(chat2); else chats.Children.Remove(chat2);
                            chats.ColumnDefinitions[0].Width = new GridLength(open ? 760 : win.Width); box.Width = (open ? 760 : win.Width) - 160;
                        }
                        else if (verb.StartsWith("wide")) { double w = double.Parse(verb.Substring(4)); chats.ColumnDefinitions[0].Width = new GridLength(w); box.Width = w - 160; }
                        else if (verb == "stopgone") row.Children.Remove(boxStop);
                        else if (verb == "stopback") { row.Children.Insert(2, boxStop); stopBack = Environment.TickCount; }
                        else if (verb == "stopswap")
                        {
                            int left = 12;
                            DispatcherTimer swap = new DispatcherTimer(); swap.Interval = TimeSpan.FromMilliseconds(75);
                            swap.Tick += delegate
                            {
                                int at = row.Children.IndexOf(boxStop);
                                row.Children.RemoveAt(at); boxStop = NewStop(); row.Children.Insert(at, boxStop);
                                if (--left == 0) swap.Stop();
                            };
                            swap.Start();
                        }
                        else if (verb == "boxswap" || verb == "chatswap")
                        {
                            TextBox b = new PromptBox(); b.Width = box.Width; b.Height = box.Height; b.AcceptsReturn = true; b.Text = box.Text;
                            SetName(b, AutomationProperties.GetName(box));
                            int at = row.Children.IndexOf(box); row.Children.RemoveAt(at); row.Children.Insert(at, b); box = b;
                            if (verb == "chatswap")
                            {
                                StackPanel old = row; row = new KindPanel(AutomationControlType.Group, ""); row.Orientation = Orientation.Horizontal;
                                old.Children.Remove(boxStop); boxStop = NewStop();
                                while (old.Children.Count > 0) { UIElement u = old.Children[0]; old.Children.RemoveAt(0); row.Children.Add(u); }
                                int place = root.Children.IndexOf(old); root.Children.RemoveAt(place); root.Children.Insert(place, row);
                                DispatcherTimer late = new DispatcherTimer(); late.Interval = TimeSpan.FromMilliseconds(150);
                                late.Tick += delegate { late.Stop(); row.Children.Insert(2, boxStop); stopBack = Environment.TickCount; };
                                late.Start();
                            }
                        }
                        else if (verb == "stream") { TextBlock r = new TextBlock(); r.Text = "streaming"; conv.Children.Add(r); }
                        else if (verb == "done")
                        {
                            Button cp = new Button(); cp.Content = "Copy"; SetName(cp, "Copy"); conv.Children.Add(cp);
                            Button rt = new Button(); rt.Content = "Retry"; SetName(rt, "Retry"); conv.Children.Add(rt);
                        }
                    }
                }
                string pch = Path.Combine(dir, "chat.txt");
                if (File.Exists(pch))
                {
                    string cc = File.ReadAllText(pch, Encoding.UTF8).Trim();
                    if (cc != lastChat) { lastChat = cc; ChatCommand(cc); }
                }
                tab = tCode.IsChecked == true ? "code" : "chat";
                Point p = box.PointToScreen(new Point(0, 0));
                Point ba = box.PointToScreen(new Point(0, 0)), bz = box.PointToScreen(new Point(box.ActualWidth, box.ActualHeight));
                string json = "{\"model_button\":\"" + "Model: " + model + " " + effort + "\",\"tab\":\"" + tab + "\",\"keys\":" + keys +
                    ",\"clicks\":" + clicks + ",\"sends\":" + sends + ",\"sent\":" + Json(sent) + ",\"stop_presses\":" + stopPresses + ",\"stop_presses2\":" + stopPresses2 + ",\"stops\":[" + Place(boxStop, Place(boxStop2, "")) + "],\"stop_back\":" + stopBack + ",\"deactivated\":" + deact + ",\"active\":" + (win.IsActive ? "true" : "false") + ",\"actions\":" + actions +
                    ",\"opacity\":" + win.Opacity.ToString(System.Globalization.CultureInfo.InvariantCulture) +
                    ",\"url\":" + Json(doc != null ? doc.Url : "") + ",\"conv\":" + conv.Children.Count +
                    ",\"stop\":" + ((chatBar != null && chatBar.Children.Contains(stopBtn)) ? "true" : "false") +
                    ",\"draft\":" + Json(box.Text) + ",\"menu_open\":" + (menu.Visibility == Visibility.Visible ? "true" : "false") +
                    ",\"box\":[" + (int)ba.X + "," + (int)ba.Y + "," + (int)bz.X + "," + (int)bz.Y + "]" +
                    ",\"bar\":[" + BarRect() + "]" +
                    ",\"composer\":[" + (int)p.X + "," + (int)p.Y + "," + (int)box.ActualWidth + "," + (int)box.ActualHeight + "]}";
                if (json != lastJson)
                {
                    lastJson = json;
                    string tmp = Path.Combine(dir, "standin.json.tmp");
                    File.WriteAllText(tmp, json, new UTF8Encoding(false));
                    string dst = Path.Combine(dir, "standin.json");
                    if (File.Exists(dst)) File.Delete(dst);
                    File.Move(tmp, dst);
                }
            }
            catch (Exception) { }
        };
        timer.Start();
        win.Loaded += delegate
        {
            if (invisible) StandInWin.ClickThrough(new System.Windows.Interop.WindowInteropHelper(win).Handle);
            if (!noActivate)
            {
                win.Activate();
                StandInWin.Front(new System.Windows.Interop.WindowInteropHelper(win).Handle);
            }
        };
        app.Run(win);
    }

    static string Json(string s)
    {
        return "\"" + s.Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", "\\r").Replace("\n", "\\n") + "\"";
    }
}
'@
[StandIn]::WinLeft = $Left; [StandIn]::WinTop = $Top; [StandIn]::NoTabs = [bool]$NoTabs
[StandIn]::WinWidth = $Width; [StandIn]::WinHeight = $Height
[StandIn]::SidePage = [bool]$SidePage; [StandIn]::Stop = [bool]$Stop; [StandIn]::Send = [bool]$Send; [StandIn]::Split = [bool]$Split; [StandIn]::Chat = [bool]$Chat; [StandIn]::ChatUrl = $Url
[StandIn]::Fable = [bool]($Fable -or $OnFable); [StandIn]::OnFable = [bool]$OnFable
[StandIn]::Run($Dir, $Missing, [bool]$Flat, [bool]$KeepOpen, [bool]$NoActivate, [bool]$Invisible, $Messages, $MessageChars, $Attach, $Paste, [bool]$ReadOnlyBox)
