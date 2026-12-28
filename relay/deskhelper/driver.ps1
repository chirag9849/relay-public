<#
Test driver: talks to the chip window through UI Automation (no mouse, no keys).
  -Action stall    -> -Name <stand-in pid>: {"ms": n}: how long one UI Automation action call into the stand-in takes on this
                      desktop (Collapse on its closed model menu: nothing changes)
  -Action chatparts -> -Name <stand-in pid>: {"user": n, "claude": n, "stop": bool, "buttons": [...], "inside": [...], "url": "..."}:
                      what a Chat tab reader finds in the stand-in started with -Chat (message rows by name, the page
                      address, the Stop button, buttons inside a reply); read only
  -Action exists   -> {"exists": bool}   a top-level window with that name is on screen
  -Action invoke   -> presses the button named -Name (or starting with -Name and a space) inside that window (BM_CLICK posted to that button)
  -Action enabled  -> {"found": bool, "enabled": bool} for the button named -Name (greyed cells are disabled)
  -Action exstyle  -> {"noactivate": bool, "topmost": bool}
  -Action texts    -> names of all text and buttons in the window
  -Action colors   -> {"<button accessible name>": "#rrggbb"}: each button's painted background (PrintWindow, nothing shown)
  -Action paint    -> {"<button accessible name>": {"edge": "#rrggbb", "right_ink": n}} for the heat-map cells: the painted
                      colour of the second pixel in from the left edge (the second line of a 2 px border), and how many painted
                      pixels differ from the background in the strip at the cell's right end (where "now" is written)
  -Action ink      -> {"<cell accessible name>": [left, top, right, bottom, height]}: for each heat-map cell, the clear
                      pixels between each outer edge and the nearest light (text) pixel, and how tall the text is as painted
  -Action rect     -> {"window": [x,y,w,h], "area": [x,y,w,h]}: the chip window, and the working area of the screen that
                      holds the rectangle given as -Name "x,y,w,h" (the composer); physical pixels
  -Action shot -Name <png> -> saves a picture of the whole chip window (PrintWindow: it paints itself, nothing shows)
  -Action drag         -> -Name "dx,dy": left button down, move by (dx,dy), up, posted to one of the chip's text labels
  -Action dragform     -> the same, posted to the chip window itself (its background)
  -Action dragstart    -> down and move only (the button stays down)
  -Action dragend      -> the button up that ends a dragstart
  -Action doubleclick  -> down, up, double-click, up on a text label
                          (all of these are messages posted to the chip's own windows: the real mouse never moves)
  -Action captions     -> {"texts": [...]}: the text of the chip's visible controls, read without sending any message
                          (works while the helper's one thread is inside a /route call)
  -Action post         -> -Name "<message>,<wParam>": PostMessage to the top-level window named -Window, hidden ones too
                          (Relay Memory: 786,21069 = WM_HOTKEY id 0x524D to "<chip title> keys" opens the search window)
  -Action type         -> -Name <text>: WM_CHAR for each character, posted to the first edit box inside -Window (the search box)
  -Action key          -> -Name Up|Down|Enter|Escape: WM_KEYDOWN posted to that edit box
                          (only ever to the helper's own search window; nothing is sent to the stand-in or any other window)
#>
param(
    [Parameter(Mandatory = $true)][string]$Action,
    [string]$Window = 'Relay chip',
    [string]$Name = ''
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)   # chip names carry "(dot)"; the tests read UTF-8
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class DrvNative {
    [DllImport("user32.dll")] public static extern int GetWindowLong(IntPtr h, int i);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, System.Text.StringBuilder sb, int n);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr hdc, uint flags);
    public static string Text(IntPtr h) { var sb = new System.Text.StringBuilder(512); GetWindowText(h, sb, 512); return sb.ToString(); }
    // For -Action captions: none of these sends a message, so they work while the chip's one thread is busy.
    public delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindow(string cls, string title);
    [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc p, IntPtr l);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
    [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(POINT p);
    public static IntPtr[] Children(IntPtr top) {
        var list = new System.Collections.Generic.List<IntPtr>();
        EnumChildWindows(top, delegate(IntPtr h, IntPtr l) { list.Add(h); return true; }, IntPtr.Zero);
        return list.ToArray();
    }
    [DllImport("user32.dll")] static extern bool AttachThreadInput(uint from, uint to, bool on);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] static extern bool GetKeyboardState(byte[] keys);
    [DllImport("user32.dll")] static extern bool SetKeyboardState(byte[] keys);
    // WM_KEYDOWN without Alt, Ctrl or Shift. One he holds while the helper starts stays down for the helper's thread on the
    // hidden desktop (its release never comes there), and Enter then reads as Alt+Enter. The cleared key table lasts only
    // while the two threads are attached, so this stays attached until the key has been handled.
    public static void PostKey(IntPtr h, int vk) {
        uint pid, to = GetWindowThreadProcessId(h, out pid), me = GetCurrentThreadId();
        bool on = AttachThreadInput(me, to, true);
        byte[] keys = new byte[256];
        if (on && GetKeyboardState(keys)) {
            foreach (int k in new int[] { 0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5 }) keys[k] = 0;
            SetKeyboardState(keys);
        }
        PostMessage(h, 0x0100, (IntPtr)vk, (IntPtr)1);
        System.Threading.Thread.Sleep(500);
        if (on) AttachThreadInput(me, to, false);
    }
    // A mouse message's lParam: two signed 16-bit client coordinates.
    public static IntPtr Point(int x, int y) { return (IntPtr)unchecked((int)(((uint)(y & 0xFFFF) << 16) | (uint)(x & 0xFFFF))); }
    [DllImport("oleacc.dll")] static extern int AccessibleObjectFromWindow(IntPtr h, uint id, ref Guid iid, [MarshalAs(UnmanagedType.IUnknown)] out object o);
    // The MSAA name WinForms serves (its AccessibleName); UI Automation's Win32 button proxy shows only the window text.
    public static string AccName(IntPtr h) {
        try {
            Guid iid = new Guid("618736E0-3C3D-11CF-810C-00AA00389B71"); object o;
            if (AccessibleObjectFromWindow(h, 0xFFFFFFFC, ref iid, out o) != 0 || o == null) return "";
            string n = ((Accessibility.IAccessible)o).get_accName(0);
            return n ?? "";
        } catch { return ""; }
    }
}
'@ -ReferencedAssemblies Accessibility
if ($Action -eq 'foreground') {
    [uint32]$p = 0
    [void][DrvNative]::GetWindowThreadProcessId([DrvNative]::GetForegroundWindow(), [ref]$p)
    ('{"pid": ' + $p + '}'); exit 0
}
if ($Action -eq 'at') {
    # -Name "<x>,<y>": the title of the window a click at that screen point would go to
    [void][DrvNative]::SetProcessDPIAware()
    $n = @($Name.Split(',') | ForEach-Object { [int]$_ })
    $pt = New-Object DrvNative+POINT; $pt.X = $n[0]; $pt.Y = $n[1]
    @{ title = [DrvNative]::Text([DrvNative]::WindowFromPoint($pt)) } | ConvertTo-Json -Compress; exit 0
}
if ($Action -eq 'stall') {
    $A = [System.Windows.Automation.AutomationElement]; $S = [System.Windows.Automation.TreeScope]; $P = [System.Windows.Automation.PropertyCondition]
    $root = @($A::RootElement.FindAll($S::Children, $P::new($A::ProcessIdProperty, [int]$Name)) | Where-Object { $_.Current.Name -like 'Claude*' })[0]
    $mb = $null
    if ($root) {
        foreach ($e in $root.FindAll($S::Descendants, $P::new($A::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button))) {
            if ($e.Current.Name -like 'Model: *') { $mb = $e; break }
        }
    }
    if (-not $mb) { '{"error": "no model button"}'; exit 3 }
    $pat = $mb.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern)
    $sw = [System.Diagnostics.Stopwatch]::StartNew(); $pat.Collapse()
    ('{"ms": ' + $sw.ElapsedMilliseconds + '}'); exit 0
}
if ($Action -eq 'chatparts') {
    # -Name <stand-in pid>: what a Chat tab reader finds in the stand-in started with -Chat (read only, nothing is clicked):
    # {"user": n, "claude": n, "stop": bool, "buttons": [names], "inside": [button names inside a reply], "url": "..."}
    $A = [System.Windows.Automation.AutomationElement]; $S = [System.Windows.Automation.TreeScope]; $P = [System.Windows.Automation.PropertyCondition]
    $C = [System.Windows.Automation.ControlType]
    $root = @($A::RootElement.FindAll($S::Children, $P::new($A::ProcessIdProperty, [int]$Name)) | Where-Object { $_.Current.Name -like 'Claude*' })[0]
    if (-not $root) { '{"error": "no stand-in window"}'; exit 3 }
    $users = 0; $claudes = 0; $buttons = @(); $inside = @(); $url = ''
    foreach ($e in $root.FindAll($S::Descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
        $cls = [string]$e.Current.ClassName
        if ($cls -eq 'sr-only select-none' -and $e.Current.Name -like 'You said*') { $users++ }
        elseif ($cls -eq 'sr-only select-none' -and $e.Current.Name -like 'Claude responded*') { $claudes++ }
        elseif ([string]$e.Current.Name -match '^Message \d+ of \d+$') {
            foreach ($b in $e.FindAll($S::Descendants, $P::new($A::ControlTypeProperty, $C::Button))) { $inside += [string]$b.Current.Name }
        }
        $id = $e.Current.ControlType.Id
        if ($id -eq ($C::Button).Id) { $buttons += [string]$e.Current.Name }
        elseif ($id -eq ($C::Document).Id) {
            try { $url = [string]($e.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)).Current.Value } catch { }
        }
    }
    @{ user = $users; claude = $claudes; stop = (@($buttons) -contains 'Stop response'); buttons = @($buttons); inside = @($inside); url = $url } | ConvertTo-Json -Compress
    exit 0
}
if ($Action -eq 'captions') {
    $top = [DrvNative]::FindWindow([NullString]::Value, $Window)
    if ($top -eq [IntPtr]::Zero -or -not [DrvNative]::IsWindowVisible($top)) { '{"error": "window not found"}'; exit 2 }
    $texts = @([DrvNative]::Children($top) | Where-Object { [DrvNative]::IsWindowVisible($_) } | ForEach-Object { [DrvNative]::Text($_) })
    @{ texts = $texts } | ConvertTo-Json -Compress
    exit 0
}
if ($Action -eq 'post') {
    $top = [DrvNative]::FindWindow([NullString]::Value, $Window)
    if ($top -eq [IntPtr]::Zero) { '{"error": "window not found"}'; exit 2 }
    $n = @($Name.Split(',') | ForEach-Object { [int]$_ })
    $ok = [DrvNative]::PostMessage($top, [uint32]$n[0], [IntPtr]$n[1], [IntPtr]::Zero)
    ('{"posted": ' + $(if ($ok) { 'true' } else { 'false' }) + '}'); exit 0
}
if (@('colors', 'paint', 'ink', 'rect', 'shot', 'slide') -contains $Action) {
    [void][DrvNative]::SetProcessDPIAware()      # the helper is DPI aware too: same pixels
    Add-Type -AssemblyName System.Drawing, System.Windows.Forms
}
$AE = [System.Windows.Automation.AutomationElement]
$cond = [System.Windows.Automation.PropertyCondition]::new($AE::NameProperty, $Window)
$w = $AE::RootElement.FindFirst([System.Windows.Automation.TreeScope]::Children, $cond)
if (-not $w -or $w.Current.IsOffscreen) {
    if ($Action -eq 'exists') { '{"exists": false}'; exit 0 }
    '{"error": "window not found"}'; exit 2
}
if ($Action -eq 'slide') {
    # -Name "<x>,<y>,<dy>,<1: let go>": presses the window at that screen point, moves dy up or down, lets go there. Posted messages only.
    $n = @($Name.Split(',') | ForEach-Object { [int]$_ })
    $hwnd = [IntPtr]$w.Current.NativeWindowHandle
    $r = New-Object DrvNative+RECT
    [void][DrvNative]::GetWindowRect($hwnd, [ref]$r)
    $x = $n[0] - $r.L; $y = $n[1] - $r.T
    [void][DrvNative]::PostMessage($hwnd, 0x0201, [IntPtr]1, [DrvNative]::Point($x, $y))
    if ($n[2]) { [void][DrvNative]::PostMessage($hwnd, 0x0200, [IntPtr]1, [DrvNative]::Point($x, ($y + $n[2]))) }
    if ($n[3]) { [void][DrvNative]::PostMessage($hwnd, 0x0202, [IntPtr]0, [DrvNative]::Point($x, ($y + $n[2]))) }
    '{"posted": true}'; exit 0
}
if (@('drag', 'dragform', 'dragstart', 'dragend', 'doubleclick') -contains $Action) {
    $hwnd = [IntPtr]$w.Current.NativeWindowHandle
    if ($Action -ne 'dragform') {
        $hwnd = [IntPtr]::Zero
        foreach ($e in $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
            if ($e.Current.ClassName -like '*STATIC*' -and $e.Current.Name) { $hwnd = [IntPtr]$e.Current.NativeWindowHandle; break }
        }
        if ($hwnd -eq [IntPtr]::Zero) { '{"error": "no label"}'; exit 3 }
    }
    $dx = 0; $dy = 0
    if ($Name) { $n = @($Name.Split(',') | ForEach-Object { [int]$_ }); $dx = $n[0]; $dy = $n[1] }
    $at = 3      # the press is 3 px inside the control; lParam is in that control's client coordinates
    function Send-Mouse([uint32]$msg, [int]$keys, [int]$x, [int]$y) {
        [void][DrvNative]::PostMessage($hwnd, $msg, [IntPtr]$keys, [DrvNative]::Point($x, $y))
    }
    if (@('drag', 'dragform', 'dragstart') -contains $Action) {
        Send-Mouse 0x0201 1 $at $at                      # WM_LBUTTONDOWN
        Send-Mouse 0x0200 1 ($at + $dx) ($at + $dy)      # WM_MOUSEMOVE
    }
    if (@('drag', 'dragform', 'dragend') -contains $Action) { Send-Mouse 0x0202 0 $at $at }      # WM_LBUTTONUP
    if ($Action -eq 'doubleclick') {
        Send-Mouse 0x0201 1 $at $at; Send-Mouse 0x0202 0 $at $at
        Send-Mouse 0x0203 1 $at $at; Send-Mouse 0x0202 0 $at $at      # 0x0203 WM_LBUTTONDBLCLK
    }
    ('{"posted": true, "hwnd": ' + [long]$hwnd + '}'); exit 0
}
if ($Action -eq 'type' -or $Action -eq 'key') {
    $edit = [IntPtr]::Zero
    foreach ($e in $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
        if ($e.Current.ClassName -like '*EDIT*') { $edit = [IntPtr]$e.Current.NativeWindowHandle; break }
    }
    if ($edit -eq [IntPtr]::Zero) { '{"error": "no edit box"}'; exit 3 }
    if ($Action -eq 'type') {
        foreach ($ch in $Name.ToCharArray()) { [void][DrvNative]::PostMessage($edit, 0x0102, [IntPtr][int]$ch, [IntPtr]1) }   # WM_CHAR
    } else {
        $vk = @{ Up = 0x26; Down = 0x28; Enter = 0x0D; Escape = 0x1B }[$Name]
        if (-not $vk) { '{"error": "unknown key"}'; exit 3 }
        [DrvNative]::PostKey($edit, $vk)
    }
    '{"posted": true}'; exit 0
}
switch ($Action) {
    'exists' { '{"exists": true}' }
    'exstyle' {
        $ex = [DrvNative]::GetWindowLong([IntPtr]$w.Current.NativeWindowHandle, -20)
        $o = @{ noactivate = (($ex -band 0x08000000) -ne 0); topmost = (($ex -band 0x8) -ne 0) }
        $o | ConvertTo-Json -Compress
    }
    'texts' {
        $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
        $out = New-Object System.Collections.Generic.List[string]
        foreach ($e in $all) {
            $n = $e.Current.Name; if ($n) { $out.Add($n) }
            if ($e.Current.ClassName -like '*BUTTON*') {   # a heat-map cell also has a longer accessible name
                $a = [DrvNative]::AccName([IntPtr]$e.Current.NativeWindowHandle)
                if ($a -and $a -cne $n) { $out.Add($a) }
            }
        }
        @($out) | ConvertTo-Json -Compress
    }
    { @('colors', 'paint', 'ink') -contains $_ } {
        $out = @{}
        foreach ($e in $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
            if ($e.Current.ClassName -notlike '*BUTTON*') { continue }
            $h = [IntPtr]$e.Current.NativeWindowHandle
            $r = New-Object DrvNative+RECT
            if (-not [DrvNative]::GetWindowRect($h, [ref]$r) -or $r.R -le $r.L) { continue }
            $bmp = New-Object System.Drawing.Bitmap(($r.R - $r.L), ($r.B - $r.T))
            $g = [System.Drawing.Graphics]::FromImage($bmp)
            $hdc = $g.GetHdc()
            # 2 = PW_RENDERFULLCONTENT: with 0 the call fails on a child of the 1 percent test chip (all black)
            $ok = [DrvNative]::PrintWindow($h, $hdc, 2)
            $g.ReleaseHdc($hdc)
            if (-not $ok) { $g.Dispose(); $bmp.Dispose(); continue }
            $px = $bmp.GetPixel(3, 3)       # inside the border (1 px, 2 px on the pick), left of the centred text
            $name = [DrvNative]::AccName($h)
            if ($Action -eq 'colors') { $out[$name] = ('#{0:x2}{1:x2}{2:x2}' -f $px.R, $px.G, $px.B) }
            elseif ($Action -eq 'ink') {
                if ($name -match '^\w+ [\w ]+: ') {      # light pixels are text: no blue shade, gold or dim edge has all three
                    $x0 = $bmp.Width; $x1 = -1; $y0 = $bmp.Height; $y1 = -1
                    for ($ix = 0; $ix -lt $bmp.Width; $ix++) {
                        for ($iy = 0; $iy -lt $bmp.Height; $iy++) {
                            $q = $bmp.GetPixel($ix, $iy)
                            if ($q.R -gt 170 -and $q.G -gt 170 -and $q.B -gt 170) {
                                $x0 = [Math]::Min($x0, $ix); $x1 = [Math]::Max($x1, $ix)
                                $y0 = [Math]::Min($y0, $iy); $y1 = [Math]::Max($y1, $iy)
                            }
                        }
                    }
                    if ($x1 -ge 0) { $out[$name] = @($x0, $y0, ($bmp.Width - 1 - $x1), ($bmp.Height - 1 - $y1), ($y1 - $y0 + 1)) }
                }
            }
            elseif ($name -match '^\w+ [\w ]+: ') {      # a heat-map cell
                $ep = $bmp.GetPixel(1, [int]($bmp.Height / 2))
                $ink = 0
                for ($ix = [Math]::Max(4, $bmp.Width - 26); $ix -lt $bmp.Width - 4; $ix++) {
                    for ($iy = 4; $iy -lt $bmp.Height - 4; $iy++) { if ($bmp.GetPixel($ix, $iy).ToArgb() -ne $px.ToArgb()) { $ink++ } }
                }
                $out[$name] = @{ edge = ('#{0:x2}{1:x2}{2:x2}' -f $ep.R, $ep.G, $ep.B); right_ink = $ink }
            }
            $g.Dispose(); $bmp.Dispose()
        }
        $out | ConvertTo-Json -Compress
    }
    'rect' {
        $r = New-Object DrvNative+RECT
        [void][DrvNative]::GetWindowRect([IntPtr]$w.Current.NativeWindowHandle, [ref]$r)
        $n = @($Name.Split(',') | ForEach-Object { [int]$_ })
        $a = [System.Windows.Forms.Screen]::FromRectangle((New-Object System.Drawing.Rectangle($n[0], $n[1], $n[2], $n[3]))).WorkingArea
        @{ window = @($r.L, $r.T, ($r.R - $r.L), ($r.B - $r.T)); area = @($a.X, $a.Y, $a.Width, $a.Height) } | ConvertTo-Json -Compress
    }
    'shot' {
        $h = [IntPtr]$w.Current.NativeWindowHandle
        $r = New-Object DrvNative+RECT
        [void][DrvNative]::GetWindowRect($h, [ref]$r)
        $bmp = New-Object System.Drawing.Bitmap(($r.R - $r.L), ($r.B - $r.T))
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $hdc = $g.GetHdc()
        $ok = [DrvNative]::PrintWindow($h, $hdc, 2)
        $g.ReleaseHdc($hdc); $g.Dispose()
        $bmp.Save($Name, [System.Drawing.Imaging.ImageFormat]::Png)
        @{ saved = [bool]$ok; w = $bmp.Width; h = $bmp.Height } | ConvertTo-Json -Compress
        $bmp.Dispose()
    }
    'enabled' {
        # -Action enabled -Name "<exact or prefix>": {"found": bool, "enabled": bool} for that button
        $b = $null
        foreach ($e in $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
            if ($e.Current.ClassName -notlike '*BUTTON*') { continue }
            $a = [DrvNative]::AccName([IntPtr]$e.Current.NativeWindowHandle)
            if ($e.Current.Name -ceq $Name -or $e.Current.Name.StartsWith($Name + ' ') -or $a -ceq $Name) { $b = $e; break }
        }
        if (-not $b) { '{"found": false, "enabled": false}'; exit 0 }
        ('{"found": true, "enabled": ' + $(if ($b.Current.IsEnabled) { 'true' } else { 'false' }) + '}')
    }
    'invoke' {
        # Exact name first; a short name such as "Sonnet" also matches the button "Sonnet medium Rs 0.40".
        $b = $null; $pre = $null
        foreach ($e in $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
            if ($e.Current.ClassName -notlike '*BUTTON*') { continue }
            if ($e.Current.Name -ceq $Name) { $b = $e; break }
            if ([DrvNative]::AccName([IntPtr]$e.Current.NativeWindowHandle) -ceq $Name) { $b = $e; break }   # a heat-map cell by its accessible name
            if (-not $pre -and $e.Current.Name.StartsWith($Name + ' ')) { $pre = $e }
        }
        if (-not $b) { $b = $pre }
        if (-not $b) { '{"error": "button not found"}'; exit 3 }
        # The chip's buttons expose no UI Automation patterns, so press them the way a mouse click arrives:
        # BM_CLICK posted to that button's own window (nothing is sent to any other window).
        $hwnd = [IntPtr]$b.Current.NativeWindowHandle
        if ($hwnd -eq [IntPtr]::Zero) { '{"error": "no window handle"}'; exit 4 }
        # The chip may have been rebuilt since the search: a recycled window handle must still carry the same label.
        if ([DrvNative]::Text($hwnd) -cne $b.Current.Name) { '{"error": "button changed"}'; exit 5 }
        [void][DrvNative]::PostMessage($hwnd, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
        '{"invoked": true}'
    }
}
