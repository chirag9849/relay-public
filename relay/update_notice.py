"""Telling the person that a new Relay is here (rules 111, 167, 216; owner, 28 Dec 2026).

info() is what the Relay page and the extension show (GET /api/update), tick() sends the system notification and
start_update() is the page's "Update now". Where the news comes from depends on the copy:
  friend copy    the newest pack named by the hourly signed check answer already on disk (updater.offered_pack)
  public copy    the newest release of the public GitHub repository, asked at most once a day, nothing sent
  anything else  (the owner's own copy) shows nothing
A notification that cannot be shown is simply not shown.

    pythonw -I update_notice.py --open     what a click on the Windows notification runs: opens the Relay window
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))     # python -I does not add this folder by itself
import pause  # noqa: E402
import updater  # noqa: E402

activation = updater.activation
clock = time.time                                            # tests move it

# The public repository by its number: the copy names nobody, and a renamed repository is still found.
RELEASE_API = "https://api.github.com/repositories/1480832497/releases/latest"
PAGE_RE = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/releases/tag/[\w.-]+")     # the only address it may open
BUILD_RE = re.compile(r"Relay (\d{1,3}\.\d{1,3}), build (\d{8}\.\d{6})")    # one line of the release notes
MAX_RELEASE = 256 * 1024
DAY_S = 24 * 3600
RELEASE_FILE = "public_release.json"      # the last answer from GitHub
SAID_FILE = "update_toast.json"           # which version was announced, and when
SEEN_FILE = "update_seen.json"            # the build that ran last, to know a first start after an update
RUN_LOG = "update_run.log"
SCHEME = "relay-window"                   # the notification's click: opens the Relay window, takes no argument

# Single quotes only, and every word comes through the environment: nothing from the network is on a command line.
TOAST_PS = (
    "$ErrorActionPreference = 'Stop'; "
    "$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]; "
    "$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]; "
    "$x = New-Object Windows.Data.Xml.Dom.XmlDocument; "
    "$x.LoadXml('<toast><visual><binding template=''ToastGeneric''><text/><text/></binding></visual></toast>'); "
    "$t = $x.GetElementsByTagName('text'); "
    "$null = $t.Item(0).AppendChild($x.CreateTextNode($env:RELAY_NOTE_TITLE)); "
    "$null = $t.Item(1).AppendChild($x.CreateTextNode($env:RELAY_NOTE_BODY)); "
    "if ($env:RELAY_NOTE_LAUNCH) { $x.DocumentElement.SetAttribute('activationType', 'protocol'); "
    "$x.DocumentElement.SetAttribute('launch', $env:RELAY_NOTE_LAUNCH) }; "
    "$n = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Relay.App'); "
    "$n.Show([Windows.UI.Notifications.ToastNotification]::new($x)); "
    "if (([string]$n.Setting).StartsWith('Disabled')) { exit 3 }")   # notifications off: nothing was seen
MAC_SCRIPT = ('display notification (system attribute "RELAY_NOTE_BODY") '
              'with title (system attribute "RELAY_NOTE_TITLE")')


def _read(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _save(path: Path, value: dict) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
    except OSError:
        return False
    return True


def _kind(folder: Path) -> str:
    if activation._needs_policy(folder):
        return "friend"
    return "public" if updater._installed(folder).get("edition") == "public" else ""


def _label(version: str, label) -> str:
    return updater.shown(version, str(label or "").split("-")[0])      # the public build stamps "5.3-public"


# ---------------------------------------------------------------- what there is to say

def _look(folder: Path, data: Path) -> tuple[dict, str]:
    """(info(), the newer build's stamp or ""). Reads files only."""
    mine = updater.local_version(folder)
    out = {"installed": _label(mine, updater._installed(folder).get("label")) if mine else "",
           "newest": "", "whats_new": [], "can_update": False, "page": ""}
    kind = _kind(folder)
    if not mine or not kind:
        return out, ""
    if kind == "friend":
        pack = updater.offered_pack(folder, data)
        lines = pack.get("notes")          # there only once the invite service puts the notes in its check answer
    else:
        pack = _read(data / RELEASE_FILE)
        lines = pack.get("whats_new")
    newer = pack.get("version")
    if not updater.is_newer(newer, mine):
        return out, ""
    out["newest"] = _label(newer, pack.get("label"))
    out["whats_new"] = updater.plain_lines(lines)
    if kind == "friend":
        out["can_update"] = activation.status(folder, data) == "ok"
    else:
        page = str(pack.get("page") or "")
        out["page"] = page if PAGE_RE.fullmatch(page) else ""
    return out, newer


def updating(data: Path) -> bool:
    """updater.py holds this lock while it works, whoever started it."""
    try:
        return clock() - (data / updater.LOCK_FILE).stat().st_mtime < updater.LOCK_STALE_S
    except OSError:
        return False


def info(folder=None, data=None) -> dict:
    """{installed, newest, whats_new, can_update, page, updating}. newest "" means there is nothing to say.
    can_update: Update can install it from here; page: where to download it instead (public copy)."""
    folder, data = activation._places(folder, data)
    return dict(_look(folder, data)[0], updating=updating(data))


def _bullets(body: str) -> list:
    """The "- " items of the release notes, their wrapped lines joined."""
    items, open_item = [], False
    for line in body.splitlines():
        if line.startswith("- "):
            items.append(line[2:].strip())
            open_item = True
        elif open_item and line.startswith("  ") and line.strip():
            items[-1] += " " + line.strip()
        else:
            open_item = False
    return items


def check_public(folder: Path, data: Path, opener=None) -> None:
    """The public copy's news: the newest release on GitHub, at most once a day. Sends nothing about the person."""
    if _kind(folder) != "public":
        return
    path = data / RELEASE_FILE
    saved = _read(path)
    now = clock()
    asked = saved.get("asked_at")
    if isinstance(asked, (int, float)) and abs(now - asked) < DAY_S:
        return
    saved["asked_at"] = now
    if not _save(path, saved):      # noted first: a failing network is not asked again until tomorrow
        return
    request = urllib.request.Request(RELEASE_API, headers={"User-Agent": "update-check",
                                                           "Accept": "application/vnd.github+json"})
    with (opener or urllib.request.urlopen)(request, timeout=15) as reply:
        release = json.loads(reply.read(MAX_RELEASE))
    body = str(release.get("body") or "")
    build = BUILD_RE.search(body)
    if build:       # a release without that line cannot be compared, so it is never announced
        _save(path, {"asked_at": now, "label": build[1], "version": build[2], "page": str(release.get("html_url") or ""),
                     "whats_new": updater.plain_lines(_bullets(body))})


# ---------------------------------------------------------------- the notification

def _powershell() -> str:
    return os.path.join(os.environ.get("WINDIR") or "C:\\Windows", "System32", "WindowsPowerShell", "v1.0",
                        "powershell.exe")


def _register(folder: Path) -> None:
    """Windows shows a notification under a registered name only, and a click needs an address it can open. Both
    are two keys under this user's own registry; no administrator, no new program."""
    import winreg

    def put(key: str, name: str, value: str) -> None:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Software\\Classes\\" + key) as handle:
            winreg.SetValueEx(handle, name, 0, winreg.REG_SZ, value)

    put("AppUserModelId\\Relay.App", "DisplayName", "Relay")
    put("AppUserModelId\\Relay.App", "IconUri", str(folder / "app" / "relay.ico"))
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")       # a program with no console: the click flashes nothing
    put(SCHEME, "", "URL:Relay")
    put(SCHEME, "URL Protocol", "")
    put(SCHEME + "\\shell\\open\\command", "",
        f'"{windowless if windowless.is_file() else python}" -I "{folder / "update_notice.py"}" --open')


def notify(title: str, body: str, launch: str, folder: Path, run=subprocess.run, register=_register) -> bool:
    """One system notification. False when it could not be shown; never raises."""
    env = dict(os.environ, RELAY_NOTE_TITLE=title[:100], RELAY_NOTE_BODY=body[:200], RELAY_NOTE_LAUNCH=launch)
    try:
        if sys.platform == "win32":
            register(folder)
            command = [_powershell(), "-NoProfile", "-NonInteractive", "-Command", TOAST_PS]
        elif sys.platform == "darwin":
            command = ["/usr/bin/osascript", "-e", MAC_SCRIPT]
        else:
            return False
        done = run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return done.returncode == 0
    except Exception:
        return False


def tick(folder=None, data=None, *, show=notify, opener=None) -> None:
    """One look: say "updated" on the first start after an update, and "ready" for a newer version (once a day for
    each). Nothing while paused, and nothing on the owner's own copy."""
    folder, data = activation._places(folder, data)
    mine = updater.local_version(folder)
    kind = _kind(folder)
    if not mine or not kind or updating(data) or pause.is_paused(data_dir=data):
        return
    try:
        check_public(folder, data, opener)
    except Exception:
        pass
    seen = _read(data / SEEN_FILE).get("version")
    # noted before it is shown: whatever cannot be noted is never shown, so it cannot repeat every ten minutes
    if seen != mine and _save(data / SEEN_FILE, {"version": mine}) and updater.valid_version(seen) and mine > seen:
        saved = _read(data / updater.NOTES_FILE)
        lines = updater.plain_lines(saved.get("whats_new")) if saved.get("version") == mine else []
        show(f"Relay is updated to {_label(mine, updater._installed(folder).get('label'))}",
             lines[0] if lines else "The new version is running.", "", folder)
    out, newer = _look(folder, data)
    if not (out["can_update"] or out["page"]):
        return
    last = _read(data / SAID_FILE)
    now = clock()
    at = last.get("at")
    if last.get("version") == newer and isinstance(at, (int, float)) and abs(now - at) < DAY_S:
        return
    if not _save(data / SAID_FILE, {"version": newer, "at": now}):
        return
    if sys.platform == "darwin":        # a Mac notification has no click here
        body, launch = ("Open Relay to update. It takes about a minute." if out["can_update"] else
                        "Open Relay to get the download page."), ""
    elif out["can_update"]:
        body, launch = "Click to update. It takes about a minute.", SCHEME + ":open"
    else:
        body, launch = "Click to open the download page.", out["page"]
    show(f"Relay {out['newest']} is ready", body, launch, folder)


# ---------------------------------------------------------------- doing it

def start_update(folder=None, data=None, popen=subprocess.Popen):
    """The same run as the Relay app's own Update, on its own, so it lives on when the installer stops this server.
    Windows: updater.py hidden, its words in data/update_run.log. Mac: in Terminal, as the app does it."""
    folder, data = activation._places(folder, data)
    if sys.platform != "win32":
        return popen(["/usr/bin/open", "-a", "Terminal", str(folder / "bin" / "Update Relay.command")], close_fds=True)
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe" and python.with_name("python.exe").is_file():
        python = python.with_name("python.exe")      # with a hidden console the installer's own programs stay hidden
    command = [str(python), "-I", "-u", str(folder / "updater.py"), "--data", str(data)]
    data.mkdir(parents=True, exist_ok=True)
    with open(data / RUN_LOG, "wb") as log:
        options = dict(stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                       cwd=os.environ.get("WINDIR") or None, close_fds=True)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            return popen(command, creationflags=flags | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0), **options)
        except OSError:                 # a job that does not allow leaving it
            return popen(command, creationflags=flags, **options)


def open_window(folder=None, popen=subprocess.Popen) -> None:
    """The Relay window, started as its shortcut starts it (Get-RelayLaunch 'app'), with no console."""
    folder = Path(folder or activation.HERE)
    popen([_powershell(), "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File",
           str(folder / "app" / "RelayApp.ps1")], cwd=os.environ.get("WINDIR") or None, close_fds=True,
          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


if __name__ == "__main__":
    if sys.argv[1:] == ["--open"]:
        open_window()
