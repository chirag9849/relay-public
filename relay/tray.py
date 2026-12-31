"""Relay's icon beside the clock (Windows) or in the menu bar (Mac): Open Relay, Sign in to Claude (only while that is
needed), Pause or Resume, Close Relay.

It lives inside server.py, so it is there from sign-in, there is one per PC (the server's port), and it goes when the
server goes. Close Relay writes pause.close() (every hook then stays quiet), ends the chip helper, the Relay window,
the game watcher, the hidden Claude Code and the server. The next server start (opening Relay, or the next sign-in)
opens it again. Windows: ctypes only. Mac: a small osascript child that draws the menu and prints the choice.

`python tray.py --close` takes the icon of this folder's running server away (install and uninstall, before they end it).
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pause as pause_mod

HERE = Path(os.path.abspath(__file__)).parent      # not resolve(): setup stops the helpers by the path as written
CLOSE_ASK = ("Close Relay?\n\nIt will stop choosing the Claude model for you. It starts again when you open Relay "
             f"or restart your {'Mac' if sys.platform == 'darwin' else 'PC'}.")
NO_WINDOW = 0x08000000

WM_DESTROY, WM_CLOSE, WM_TIMER, WM_LBUTTONUP, WM_RBUTTONUP, WM_NULL = 0x2, 0x10, 0x113, 0x202, 0x205, 0x0
WM_TRAY = 0x8001                        # our own message: something happened on the icon
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
OPEN, TOGGLE, CLOSE, SIGN = 1, 2, 3, 4
UID = 0x524C        # not 1: Windows keeps "show this icon" per program and number, and other pythonw icons use 1
CLASS = "RelayTray"
TICK_MS = 5000


def tip_text(paused: bool, plan: dict) -> str:
    """Relay's state in a few words. `plan` is the "plan" field of GET /api/status (plan_calls.status has the words)."""
    if paused:
        return "Relay: paused"
    text = plan.get("text") if plan.get("on") else None
    if not text:
        return "Relay: on"
    return text if text.startswith("Relay") else f"Relay: {text}"


def open_window(port: int = 8765, popen=subprocess.Popen) -> None:
    """The Relay window (it brings an open one to the front by itself). Mac: the Relay app, else the page."""
    if sys.platform == "darwin":
        app = Path.home() / "Applications" / "Relay.app"
        popen(["/usr/bin/open", str(app) if app.is_dir() else f"http://127.0.0.1:{port}"])
        return
    windir = os.environ.get("WINDIR", r"C:\Windows")
    popen([rf"{windir}\System32\WindowsPowerShell\v1.0\powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy",
           "Bypass", "-WindowStyle", "Hidden", "-File", str(HERE / "app" / "RelayApp.ps1")],
          cwd=windir, creationflags=NO_WINDOW)


# The chip helper, the Relay window and the game watcher of this folder only (never another copy's).
_STOP = ("$f=$env:RELAY_STOP_DIR; $n='deskhelper\\DeskHelper.ps1','app\\RelayApp.ps1','gamewatch.py'; "
         "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe' or Name='pythonw.exe' or Name='python.exe'\" | "
         "Where-Object { $c=$_.CommandLine; $c -and @($n | Where-Object { $c.IndexOf($f+$_, "
         "[StringComparison]::OrdinalIgnoreCase) -ge 0 }).Count } | "
         "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")


def stop_helpers(run=subprocess.run) -> None:
    if sys.platform != "win32":
        return                          # a Mac has none of them
    try:
        run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _STOP], capture_output=True, timeout=30,
            env={**os.environ, "RELAY_STOP_DIR": str(HERE) + os.sep}, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        pass


def ask_yes(text: str, yes: str, run=subprocess.run) -> bool:
    if sys.platform == "darwin":        # the script's own dialog: macOS asks for no permission; Cancel exits 1
        return run(["osascript", "-e", "on run {t, y}", "-e",
                    'display dialog t with title "Relay" buttons {"Cancel", y} default button y '
                    'cancel button "Cancel"', "-e", "end run", text, yes], capture_output=True).returncode == 0
    # yes/no, question mark, in front, on top
    return ctypes.windll.user32.MessageBoxW(None, text, "Relay", 0x4 | 0x20 | 0x10000 | 0x40000) == 6


def say(text: str, run=subprocess.run) -> None:
    """One box with OK: for what has no page or icon to be said on."""
    if sys.platform == "darwin":
        run(["osascript", "-e", "on run {t}", "-e",
             'display dialog t with title "Relay" buttons {"OK"} default button "OK" with icon caution',
             "-e", "end run", text], capture_output=True)
    elif sys.platform != "win32":
        raise OSError("no message box here")
    else:       # warning sign, in front, on top
        ctypes.windll.user32.MessageBoxW(None, text, "Relay", 0x30 | 0x10000 | 0x40000)


def ask_close() -> bool:
    return ask_yes(CLOSE_ASK, "Close Relay")


class _Icon:
    """What both systems share. `tip()` gives the hover words; `stop()` ends the server."""

    def __init__(self, data_dir, tip, stop, port=8765, plan=dict, sign_in=None):
        self.data_dir, self._tip, self._stop, self.port = data_dir, tip, stop, port
        self._plan, self._sign_in = plan, sign_in
        self._asking = threading.Lock()

    def tip(self) -> str:
        try:
            return self._tip()
        except Exception:
            return "Relay"

    def sign_button(self) -> dict:
        """The plan while a sign-in is needed (its "button" and "ask"), else {}."""
        try:
            plan = self._plan()
            return plan if plan.get("button") and plan.get("state") not in ("ready", "full") else {}
        except Exception:
            return {}

    def sign(self, ask=ask_yes) -> None:
        plan = self.sign_button()
        if plan and (not plan.get("ask") or ask(plan["ask"], plan["button"])):
            self._sign_in()

    def paused(self) -> bool:
        return pause_mod.is_paused(data_dir=self.data_dir)

    def chosen(self, what: int) -> None:
        if what == OPEN:
            open_window(self.port)
        elif what == TOGGLE:
            pause_mod.toggle(self.data_dir)
            self.refresh()
        elif what == CLOSE:
            self.close()
        elif what == SIGN:
            self.sign()

    def close(self, ask=ask_close, stop_helpers=stop_helpers) -> None:
        if not self._asking.acquire(blocking=False):
            return                      # the question is already on the screen
        try:
            if not ask():
                return
            pause_mod.close(self.data_dir)      # first: if this cannot be saved, Relay stays
            self.remove()
            stop_helpers()
            self._stop()
        finally:
            self._asking.release()


# ---------------------------------------------------------------- Windows

def load_dlls():
    """(user32, shell32, kernel32) of our own, every call typed so 64-bit handles are not cut."""
    from ctypes import wintypes as wt
    user32, shell32, kernel32 = (ctypes.WinDLL(n) for n in ("user32", "shell32", "kernel32"))
    H, U, I, P = wt.HANDLE, wt.UINT, ctypes.c_int, ctypes.c_void_p
    for dll, name, res, args in (
            (kernel32, "GetModuleHandleW", H, [wt.LPCWSTR]),
            (shell32, "Shell_NotifyIconW", wt.BOOL, [wt.DWORD, P]),
            (user32, "RegisterWindowMessageW", U, [wt.LPCWSTR]),
            (user32, "RegisterClassW", wt.ATOM, [P]),
            (user32, "CreateWindowExW", H, [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, I, I, I, I, H, H, H, P]),
            (user32, "DefWindowProcW", wt.LPARAM, [H, U, wt.WPARAM, wt.LPARAM]),
            (user32, "FindWindowW", H, [wt.LPCWSTR, wt.LPCWSTR]),
            (user32, "SendMessageTimeoutW", wt.LPARAM, [H, U, wt.WPARAM, wt.LPARAM, U, U, P]),
            (user32, "PostMessageW", wt.BOOL, [H, U, wt.WPARAM, wt.LPARAM]),
            (user32, "PostQuitMessage", None, [I]),
            (user32, "SetTimer", P, [H, P, U, P]),
            (user32, "GetMessageW", I, [P, H, U, U]),
            (user32, "DispatchMessageW", wt.LPARAM, [P]),
            (user32, "GetSystemMetrics", I, [I]),
            (user32, "LoadImageW", H, [H, wt.LPCWSTR, U, I, I, U]),
            (user32, "CreatePopupMenu", H, []),
            (user32, "AppendMenuW", wt.BOOL, [H, U, ctypes.c_size_t, wt.LPCWSTR]),
            (user32, "GetCursorPos", wt.BOOL, [P]),
            (user32, "SetForegroundWindow", wt.BOOL, [H]),
            (user32, "TrackPopupMenu", I, [H, U, I, I, I, H, P]),
            (user32, "DestroyMenu", wt.BOOL, [H])):
        call = getattr(dll, name)
        call.restype, call.argtypes = res, args
    return user32, shell32, kernel32


class WindowsIcon(_Icon):
    """A hidden window (not message-only: only a real one hears "TaskbarCreated") and its icon, on one thread."""

    def __init__(self, data_dir, tip, stop, port=8765, dlls=None, title=str(HERE), **account):
        super().__init__(data_dir, tip, stop, port, **account)
        from ctypes import wintypes as wt
        self.user32, self.shell32, self.kernel32 = dlls or load_dlls()
        self.title, self.hwnd, self.added, self._reborn = title, None, False, 0

        class Data(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT),
                        ("uCallbackMessage", wt.UINT), ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128),
                        ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD), ("szInfo", wt.WCHAR * 256),
                        ("uVersion", wt.UINT), ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                        ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wt.HICON)]

        self.data = Data(cbSize=ctypes.sizeof(Data), uID=UID, uFlags=1 | 2 | 4, uCallbackMessage=WM_TRAY)

    def sync(self) -> None:
        """Adds the icon, or brings its hover words up to date. A refused add (no taskbar yet) is tried next tick."""
        tip = self.tip()[:127]
        if self.added and tip == self.data.szTip:
            return
        self.data.szTip = tip
        ref = ctypes.byref(self.data)
        # add, else modify: Windows also sends "TaskbarCreated" on a screen scale change, with the icon still there
        self.added = bool((not self.added and self.shell32.Shell_NotifyIconW(NIM_ADD, ref))
                          or self.shell32.Shell_NotifyIconW(NIM_MODIFY, ref))

    def refresh(self) -> None:
        self.user32.PostMessageW(self.hwnd, WM_TIMER, 0, 0)

    def proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                if lparam == WM_LBUTTONUP:
                    self._later(OPEN)
                elif lparam == WM_RBUTTONUP:
                    self.menu()
                return 0
            if msg == WM_TIMER:
                self.sync()
            elif msg == self._reborn and msg:       # Explorer started again: its icons are gone
                self.added = False
                self.sync()
            elif msg == WM_DESTROY:
                self.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.data))
                self.user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass                                    # one bad message must not end the icon
        return self.user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def menu(self) -> None:
        from ctypes import wintypes as wt
        u = self.user32
        menu = u.CreatePopupMenu()
        try:
            u.AppendMenuW(menu, 0, OPEN, "Open Relay")
            if button := self.sign_button().get("button"):
                u.AppendMenuW(menu, 0, SIGN, button)
            u.AppendMenuW(menu, 0, TOGGLE, "Resume" if self.paused() else "Pause")
            u.AppendMenuW(menu, 0x800, 0, None)     # a line
            u.AppendMenuW(menu, 0, CLOSE, "Close Relay")
            at = wt.POINT()
            u.GetCursorPos(ctypes.byref(at))
            u.SetForegroundWindow(self.hwnd)        # else a click elsewhere leaves the menu open
            what = u.TrackPopupMenu(menu, 0x2 | 0x100, at.x, at.y, 0, self.hwnd, None)    # right button, return the choice
            u.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        finally:
            u.DestroyMenu(menu)
        if what:
            self._later(what)

    def _later(self, what: int) -> None:
        threading.Thread(target=self.chosen, args=(what,), daemon=True, name="relay-tray-choice").start()

    def run(self) -> None:
        from ctypes import wintypes as wt
        u = self.user32
        try:
            ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))     # a sharp icon and menu
        except (AttributeError, OSError):
            pass
        proc_type = ctypes.WINFUNCTYPE(wt.LPARAM, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        self._proc_ref = proc_type(self.proc)       # kept alive as long as the window

        class WndClass(ctypes.Structure):
            _fields_ = [("style", wt.UINT), ("lpfnWndProc", proc_type), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HANDLE), ("hIcon", wt.HICON),
                        ("hCursor", wt.HANDLE), ("hbrBackground", wt.HANDLE), ("lpszMenuName", wt.LPCWSTR),
                        ("lpszClassName", wt.LPCWSTR)]

        instance = self.kernel32.GetModuleHandleW(None)
        self._reborn = u.RegisterWindowMessageW("TaskbarCreated")
        u.RegisterClassW(ctypes.byref(WndClass(lpfnWndProc=self._proc_ref, hInstance=instance, lpszClassName=CLASS)))
        self.hwnd = u.CreateWindowExW(0x80, CLASS, self.title, 0x80000000, 0, 0, 0, 0, None, None, instance, None)
        if not self.hwnd:
            return
        self.data.hWnd = self.hwnd
        self.data.hIcon = u.LoadImageW(None, str(HERE / "app" / "relay.ico"), 1, u.GetSystemMetrics(49),
                                       u.GetSystemMetrics(50), 0x10)     # the small icon size, from the file
        u.SetTimer(self.hwnd, 1, TICK_MS, None)
        self.sync()
        msg = wt.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.DispatchMessageW(ctypes.byref(msg))

    def remove(self) -> None:
        """Takes the icon away now, from any thread; the window and its thread end with it."""
        if self.hwnd:
            _close_window(self.user32, self.hwnd)


def _close_window(user32, hwnd) -> None:
    user32.SendMessageTimeoutW(hwnd, WM_CLOSE, 0, 0, 0x2, 3000, None)     # 0x2: give up on a hung program


def close_running(title: str = str(HERE), dlls=None) -> bool:
    user32 = (dlls or load_dlls())[0]
    hwnd = user32.FindWindowW(CLASS, title)
    if hwnd:
        _close_window(user32, hwnd)
    return bool(hwnd)


# ---------------------------------------------------------------- Mac

# The menu bar item, by osascript (JavaScript for Automation): no extra program and no permission question. It reads
# "paused or on <tab> hover words <tab> sign-in button or nothing" from the state file, prints the choice, and ends when
# the server has gone.
MAC_SCRIPT = """
ObjC.import('Cocoa'); ObjC.import('unistd');
function run(argv) {
  var app = $.NSApplication.sharedApplication, parent = $.getppid();
  app.setActivationPolicy(1);
  var item = $.NSStatusBar.systemStatusBar.statusItemWithLength(-1), menu = $.NSMenu.alloc.init, toggle, sign, target;
  function say(n) { $.NSFileHandle.fileHandleWithStandardOutput.writeData($(n + '\\n').dataUsingEncoding(4)); }
  function tick() {
    if ($.getppid() !== parent) { app.terminate(null); return; }
    var s = $.NSString.stringWithContentsOfFileEncodingError($(argv[0]), 4, null);
    if (s.isNil()) return;
    var p = ObjC.unwrap(s).split('\\t');
    toggle.title = p[0] === 'paused' ? 'Resume' : 'Pause';
    item.button.toolTip = p[1];
    sign.hidden = !p[2];
    if (p[2]) sign.title = p[2];
  }
  ObjC.registerSubclass({ name: 'RelayTarget', methods: {
    'pick:': { types: ['void', ['id']], implementation: function (sender) { say(Number(sender.tag)); } },
    'tick:': { types: ['void', ['id']], implementation: function () { tick(); } } } });
  target = $.RelayTarget.alloc.init;
  function add(title, n) {
    var m = $.NSMenuItem.alloc.initWithTitleActionKeyEquivalent(title, 'pick:', '');
    m.target = target; m.tag = n; menu.addItem(m); return m;
  }
  add('Open Relay', 1); sign = add('Sign in', 4); sign.hidden = true;
  toggle = add('Pause', 2); menu.addItem($.NSMenuItem.separatorItem); add('Close Relay', 3);
  item.button.title = 'R'; item.menu = menu;
  tick();
  $.NSTimer.scheduledTimerWithTimeIntervalTargetSelectorUserInfoRepeats(2, target, 'tick:', null, true);
  app.run;
}
"""


class MacIcon(_Icon):
    child = None

    def refresh(self) -> None:
        try:
            self.state.write_text(f"{'paused' if self.paused() else 'on'}\t{self.tip()}\t"
                                  f"{self.sign_button().get('button', '')}", encoding="utf-8")
        except OSError:
            pass

    def run(self, popen=subprocess.Popen) -> None:
        self.state = Path(self.data_dir) / "tray_state.txt"
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.refresh()
        self.child = popen(["/usr/bin/osascript", "-l", "JavaScript", "-e", MAC_SCRIPT, str(self.state)],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)

        child = self.child

        def tick():
            while self.child is child and child.poll() is None:
                time.sleep(TICK_MS / 1000)
                self.refresh()

        threading.Thread(target=tick, daemon=True, name="relay-tray-state").start()
        for line in child.stdout:
            if line.strip().isdigit():
                self.chosen(int(line))

    def remove(self) -> None:
        child, self.child = self.child, None
        if child:
            child.terminate()


def start(data_dir, tip, stop, port=8765, **account):
    """Shows the icon on its own thread. Returns it (call remove() before the process ends), or None."""
    kind = {"win32": WindowsIcon, "darwin": MacIcon}.get(sys.platform)
    if not kind:
        return None
    try:
        icon = kind(data_dir, tip, stop, port, **account)
    except Exception:
        return None
    threading.Thread(target=icon.run, daemon=True, name="relay-tray").start()
    return icon


if __name__ == "__main__" and sys.argv[1:] == ["--close"] and sys.platform == "win32":
    close_running()
