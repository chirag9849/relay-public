"""Make the shortcuts show the current Relay icon after an update (13 Dec 2026).

The owner: "I tried updating my relay, but the logo and all didn't update." Windows files a shortcut's icon picture under
the icon file's name in its icon cache, and an update replaces app\\relay.ico under the same name, so the Desktop and Start
menu kept the old picture. app\\Refresh-Icons.ps1 points Relay's own "Relay" shortcuts at a copy named by the icon's
content and tells Explorer. The installer runs it after its shortcuts step (every friend update); this module runs it
when the server starts and the icon is not the one it last refreshed, which covers the owner's copy (updated by git pull
and a restart, no installer). Windows only; every problem is swallowed: it never stops the server.
RELAY_NO_ICON_REFRESH=1 turns it off (tests).
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import threading
from pathlib import Path

BASE = Path(__file__).resolve().parent
STAMP = "icon_stamp.txt"            # data/: the icon's SHA-256 (first 16 characters) at the last refresh
SCRIPT = Path("app") / "Refresh-Icons.ps1"
TIMEOUT_S = 90


def icon_hash(base: Path = BASE) -> str | None:
    try:
        return hashlib.sha256((Path(base) / "app" / "relay.ico").read_bytes()).hexdigest()[:16]
    except OSError:
        return None


def last_hash(data_dir: Path) -> str:
    try:
        return (Path(data_dir) / STAMP).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def needed(base: Path, data_dir: Path) -> bool:
    now = icon_hash(base)
    return bool(now) and now != last_hash(data_dir) and (Path(base) / SCRIPT).is_file()


def run(base: Path = BASE, data_dir: Path | None = None, *, runner=subprocess.run, platform: str | None = None,
        force: bool = False) -> str:
    """One of: 'skipped: ...', 'current', 'refreshed', 'failed: ...'. Never raises."""
    try:
        base = Path(base)
        data_dir = Path(data_dir) if data_dir else base / "data"
        if (platform or sys.platform) != "win32":
            return "skipped: not Windows"
        if os.environ.get("RELAY_NO_ICON_REFRESH") == "1":
            return "skipped: switched off"
        if not force and not needed(base, data_dir):
            return "current"
        cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
               "-File", str(base / SCRIPT), "-Target", str(base)]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        r = runner(cmd, capture_output=True, text=True, timeout=TIMEOUT_S, creationflags=flags)
        if getattr(r, "returncode", 1) != 0:
            return "failed: exit %s" % getattr(r, "returncode", "?")
        now = icon_hash(base)
        if now:
            data_dir.mkdir(parents=True, exist_ok=True)
            (data_dir / STAMP).write_text(now, encoding="utf-8")
        return "refreshed"
    except Exception as e:          # a missing PowerShell, a timeout, a locked file: the server goes on
        return "failed: %s" % type(e).__name__


def start(data_dir: Path, base: Path = BASE) -> threading.Thread | None:
    """In the server: look once, on a thread of its own, a few seconds after the start."""
    if sys.platform != "win32":
        return None

    def go():
        import time
        time.sleep(8)
        run(base, data_dir)

    t = threading.Thread(target=go, name="icon-refresh", daemon=True)
    t.start()
    return t
