"""What starts with the computer (rule 282): the Claude app and Relay's own server. The one way to read it and to set it
back, for the installers, the Relay page, the Relay window and `relay startup`.

States: "on", "off" (switched off by the person), "missing" (never set), "no_app", "unknown". Only "off" and "missing"
are ever shown to the person: what cannot be read is never called removed. Standard library only.

    python startup_app.py [--json]          the state
    python startup_app.py on [--asked]      set it; without --asked (an installer) what the person switched off stays off
    python startup_app.py off               the uninstaller: take back the Claude entry that `on` added
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(os.path.abspath(__file__)).parent      # not resolve(): the task and setup keep a folder link as written
ON, OFF, MISSING, NO_APP, UNKNOWN = "on", "off", "missing", "no_app", "unknown"

TASK, LINK, AGENT = "Relay Server", "Relay Server.lnk", "com.relay.server"
PACKAGE = "Claude_pzs8sxrjxfjjc"             # the app's packaged (MSIX) install; the folder below is there while it is
PACKAGE_STATE = (r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel"
                 "\\SystemAppData\\" + PACKAGE + r"\ClaudeStartup")     # State: the manifest's StartupTask
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"    # odd first byte: switched off
SETTINGS_PAGE = "ms-settings:startupapps"
SETUP_AGAIN = "Relay could not be switched on. Run the Relay setup again."


class PC:
    """Everything that touches the computer, so the tests give a made-up one."""
    platform = sys.platform
    env = os.environ
    folder = HERE                             # the install folder
    home = Path.home()

    def reg(self, key: str, name: str):
        """The HKCU value, None when it is not there; OSError when it cannot be read."""
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                return winreg.QueryValueEx(k, name)[0]
        except FileNotFoundError:
            return None

    def reg_set(self, key: str, name: str, value: str) -> None:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)

    def reg_delete(self, key: str, name: str) -> None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, name)
        except FileNotFoundError:
            pass

    def run(self, command: list):
        """(exit code, output), or None when it could not run."""
        win = self.platform == "win32"
        try:
            done = subprocess.run(command, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
                                  encoding="oem" if win else "utf-8", errors="replace",
                                  creationflags=0x08000000 if win else 0)       # CREATE_NO_WINDOW
        except (OSError, subprocess.SubprocessError):
            return None
        return done.returncode, done.stdout or ""

    def open(self, command: str) -> None:
        try:
            os.startfile(command)        # Windows only: on a Mac nothing is opened (rule 293)
        except OSError:
            pass

    def uid(self) -> int:
        return os.getuid()


# ---- reading

def _switched_off(approved) -> bool:
    return bool(approved) and bool(approved[0] & 1)


def _classic_exe(pc) -> Path | None:
    base = pc.env.get("LOCALAPPDATA")
    exe = Path(base) / "AnthropicClaude" / "claude.exe" if base else None
    return exe if exe and exe.is_file() else None


def _packaged(pc) -> bool:
    base = pc.env.get("LOCALAPPDATA")
    return bool(base) and (Path(base) / "Packages" / PACKAGE).is_dir()


def _app_state(pc) -> str:
    if pc.platform == "darwin":
        # Only the app itself can read its login item; asking macOS from outside shows a permission prompt.
        apps = (Path("/Applications/Claude.app"), pc.home / "Applications" / "Claude.app")
        return UNKNOWN if any(a.is_dir() for a in apps) else NO_APP
    if pc.platform != "win32":
        return UNKNOWN
    if _packaged(pc):
        # Windows' StartupTaskState: 0 off, 1 switched off by the person, 2 on, 3 off by a company rule, 4 on by rule
        return {None: MISSING, 0: MISSING, 1: OFF, 2: ON, 4: ON}.get(pc.reg(PACKAGE_STATE, "State"), UNKNOWN)
    if not _classic_exe(pc):
        return NO_APP
    if _switched_off(pc.reg(APPROVED + r"\Run", "Claude")):
        return OFF
    return ON if pc.reg(RUN, "Claude") else MISSING


def _task(pc) -> str:
    got = pc.run(["schtasks", "/query", "/tn", TASK, "/xml"])
    if got and got[0] == 0:
        xml = got[1].lower()
        # anything inside this folder starts it: server.py, or an older install's .vbs
        if (str(pc.folder).lower() + os.sep).replace("&", "&amp;") not in xml:
            return UNKNOWN                    # another copy's task: not said to be removed, never overwritten
        return OFF if "<enabled>false</enabled>" in xml else ON
    # schtasks fails alike for "no such task" and "cannot ask": only a list that was read can say it is not there
    every = got and pc.run(["schtasks", "/query", "/fo", "csv", "/nh"])
    return MISSING if every and every[0] == 0 and f'"\\{TASK.lower()}"' not in every[1].lower() else UNKNOWN


def _relay_state(pc) -> str:
    if pc.platform == "darwin":
        if not (pc.home / "Library" / "LaunchAgents" / f"{AGENT}.plist").is_file():
            return MISSING
        listed = pc.run(["launchctl", "print-disabled", f"gui/{pc.uid()}"])
        if listed and re.search(re.escape(f'"{AGENT}"') + r"\s*=>\s*(disabled|true)", listed[1]):
            return OFF
        loaded = pc.run(["launchctl", "print", f"gui/{pc.uid()}/{AGENT}"])
        return ON if loaded and loaded[0] == 0 else UNKNOWN
    if pc.platform != "win32":
        return UNKNOWN
    task = _task(pc)
    if task == ON:
        return ON
    appdata = pc.env.get("APPDATA")           # the Startup shortcut is the installer's fallback
    link = bool(appdata) and (Path(appdata) / r"Microsoft\Windows\Start Menu\Programs\Startup" / LINK).is_file()
    if link and not _switched_off(pc.reg(APPROVED + r"\StartupFolder", LINK)):
        return ON
    if task == UNKNOWN:
        return UNKNOWN
    return OFF if link else task


def state(pc: PC | None = None) -> dict:
    pc = pc or PC()
    out = {}
    for name, read in (("app", _app_state), ("relay", _relay_state)):
        try:
            out[name] = read(pc)
        except OSError:
            out[name] = UNKNOWN
    return out


def report(pc: PC | None = None) -> dict:
    """state() plus the line the person reads ("" when nothing is to be said) and the words on its button."""
    pc = pc or PC()
    s = state(pc)
    off = [word for key, word in (("app", "Claude"), ("relay", "Relay")) if s[key] in (OFF, MISSING)]
    if not off:
        return {**s, "line": "", "button": ""}
    removed = OFF in s.values()
    many = len(off) > 1
    start = ("no longer " if removed else "do not " if many else "does not ") + ("start" if many or not removed else "starts")
    line = f"{' and '.join(off)} {start} with your {'Mac' if pc.platform == 'darwin' else 'PC'}."
    if "Claude" in off:
        line += " Relay is set up to work with " + ("Claude." if many else "it.")
    return {**s, "line": line, "button": "Turn it back on" if removed else "Turn it on"}


# ---- setting

def turn_on(asked: bool = False, pc: PC | None = None, data: Path | None = None) -> dict:
    """asked: the person pressed the button. Without it (an installer) nothing they switched off by hand is switched on.
    Returns state() plus done (nothing is left for the person) and the line to show."""
    pc = pc or PC()
    before = state(pc)
    lines = []
    if before["relay"] in (OFF, MISSING):
        lines.append(_relay_on(pc, before["relay"], asked))
    if pc.platform == "darwin" and before["app"] == UNKNOWN and not asked:
        lines.append("In Claude's settings, turn on Run on startup. Relay is set up to work with it.")
    elif before["app"] in (OFF, MISSING):
        lines.append(_app_on(pc, before["app"], asked, data or _data()))
    after = state(pc)
    lines = [x for x in lines if x]
    done = not lines and not any(v in (OFF, MISSING) for v in after.values())
    if done:
        have = [w for k, w in (("app", "Claude"), ("relay", "Relay")) if after[k] == ON]
        lines = [f"Done. {' and '.join(have)} {'start' if len(have) > 1 else 'starts'} with your "
                 f"{'Mac' if pc.platform == 'darwin' else 'PC'}." if have else "Done."]
    return {**after, "done": done, "line": " ".join(lines)}


def _data() -> Path:
    return Path(os.environ.get("RELAY_DATA_DIR") or HERE / "data")


def _app_on(pc, was: str, asked: bool, data: Path) -> str:
    """The app's own setting. "" when it is on now, else what the person has to do."""
    tell = "Turn on Claude in the list under Windows Settings, Apps, Startup."
    if was == OFF and not asked:
        return tell
    if _packaged(pc):      # Windows lets no outside program switch a packaged app's start on: the person does
        if not asked:      # an installer or update never opens a screen by itself (31 Dec 2026)
            return tell
        pc.open(SETTINGS_PAGE)
        return "Turn on Claude in the Startup apps list that opens."
    exe = str(_classic_exe(pc))
    value = (f'"{exe}"' if " " in exe else exe) + " --startup"       # what the app's "Run on startup" writes
    try:
        had = pc.reg(RUN, "Claude")
        if not had:
            pc.reg_set(RUN, "Claude", value)
            data.mkdir(parents=True, exist_ok=True)
            (data / "startup_added.json").write_text(json.dumps({"claude": value}), encoding="utf-8")
        if was == OFF:
            pc.reg_delete(APPROVED + r"\Run", "Claude")
    except OSError:
        if asked:
            pc.open(SETTINGS_PAGE)
        return tell
    return ""


def _relay_on(pc, was: str, asked: bool) -> str:
    if was == OFF and not asked:
        return "Relay's start is switched off. Open Relay and press Turn it back on."
    if pc.platform == "darwin":
        if was == MISSING:
            return SETUP_AGAIN
        got = pc.run(["launchctl", "enable", f"gui/{pc.uid()}/{AGENT}"])   # loads again at the next sign-in
        return "" if got and got[0] == 0 else "Allow Relay in System Settings, General, Login Items."
    quoted = lambda p: "'" + str(p).replace("'", "''") + "'"
    if _task(pc) == OFF:
        script = f"Enable-ScheduledTask -TaskName {quoted(TASK)} -ErrorAction Stop"
    else:            # the installer's own definition of the task, so there is one
        common = next((p for p in (pc.folder / "Relay-Common.ps1",
                                   pc.folder.parent / "relay-pack" / "src" / "Relay-Common.ps1") if p.is_file()), None)
        if not common:
            return SETUP_AGAIN
        script = (f"$ErrorActionPreference='Stop'; $Target={quoted(pc.folder)}; . {quoted(common)}; "
                  f"Register-RelayStartTask {quoted(TASK)} 'server'")
    got = pc.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script])
    return "" if got and got[0] == 0 else SETUP_AGAIN


def turn_off(pc: PC | None = None, data: Path | None = None) -> None:
    """Takes back the Claude entry turn_on added, only while it is unchanged. Relay's own start is the uninstaller's."""
    pc, record = pc or PC(), (data or _data()) / "startup_added.json"
    try:
        value = json.loads(record.read_text(encoding="utf-8"))["claude"]
        if pc.reg(RUN, "Claude") == value:
            pc.reg_delete(RUN, "Claude")
        record.unlink()
    except (OSError, ValueError, KeyError, TypeError):
        pass


# ---- the server's copy: never waited for

class Watch:
    """The last report(), read again in the background: every 3 minutes, every 5 s while something is off."""

    def __init__(self, look=report, clock=time.monotonic):
        self._look, self._clock = look, clock
        self._lock = threading.Lock()
        self._value, self._at, self.reading = None, float("-inf"), None

    def get(self) -> dict | None:
        """None until the first read is in."""
        with self._lock:
            old = self._clock() - self._at >= (5 if self._value and self._value["line"] else 180)
            if old and not (self.reading and self.reading.is_alive()):
                self.reading = threading.Thread(target=self.refresh, name="relay-startup", daemon=True)
                self.reading.start()
            return self._value

    def refresh(self) -> None:
        value = self._look()
        with self._lock:
            self._value, self._at = value, self._clock()


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    words = [a for a in argv if not a.startswith("--")]
    if words == ["on"]:
        out = turn_on("--asked" in argv)
    elif words == ["off"]:
        turn_off()
        out = {**report(), "line": ""}
    elif not words:
        out = report()
    else:
        print("usage: startup [on [--asked] | off] [--json]")
        return 2
    if "--json" in argv:
        print(json.dumps(out))
    else:
        print(f"Claude app: {out['app']}. Relay: {out['relay']}.")
        if out["line"]:
            print(out["line"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
