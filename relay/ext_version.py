"""Which version of the browser extension is running, and after an update, whether it still needs a reload (4 Dec 2026).

The extension's worker posts {"version": "..."} to /ext_hello once per browser session and version, after it has
reloaded itself to the files on disk. The server keeps the newest answer in data/ext_version.json. After an update,
updater.py compares it with the version in ext/manifest.json on disk to tell the Relay window whether the browser
already runs the new extension or still needs one manual reload. Only a version number is kept, nothing from a page.

`python ext_version.py --after-update --target <Relay folder>` is run by the installer at the end of an update (the
new installer runs even when the updater and the Relay window are the old ones). It prints one line
"EXTENSION: <state>" that the Relay window reads, a plain sentence, and when the browser still runs the old extension
it shows a message box (Windows) or a dialog (Mac) with the steps, so nobody misses it. States:
  reloaded        the extension reloaded itself to the new version (it says hello from the new version)
  needs_reload    the browser runs, and the new version did not say hello within WAIT_S (or the running extension
                  is from before 4 Dec 2026 and cannot reload itself)
  browser_closed  no Brave, Chrome or Edge is running: it loads the new files when it opens
  not_used        the extension never talked to Relay on this PC
  unknown         no readable ext/manifest.json
RELAY_NO_POPUP=1 turns the box off (tests).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

STATE_FILE = "ext_version.json"
VERSION_RE = re.compile(r"\d{1,5}(\.\d{1,5}){0,3}")      # Chrome's own rule: one to four whole numbers
SHOWN_FILE = "shown_picks.json"                       # judge.py: a row per pick shown on a chip (surface, ts, no text)
WAIT_S = 150             # the extension checks every 30 s and waits 10 s more so a half-copied folder never loads
POLL_S = 2
USED_WITHIN_S = 30 * 24 * 3600   # a hello or a chip pick this recent means the extension is in use
MARK = "EXTENSION: "
BROWSERS = {"windows": ("brave.exe", "chrome.exe", "msedge.exe"),
            "mac": ("Brave Browser", "Google Chrome", "Microsoft Edge")}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PLATFORM = "mac" if sys.platform == "darwin" else "windows" if os.name == "nt" else "other"

TITLE = "Relay: one step left"
STEPS = ("Relay was updated, but your browser still runs the old Relay extension. Do this once now:\n\n"
         "1. Open Brave (or Chrome).\n"
         "2. Type brave://extensions (or chrome://extensions) in the address bar and press Enter.\n"
         "3. Find \"Relay model picker\" and press its round reload arrow.\n"
         "4. If it is switched off, switch it on. Keep Developer mode (top right) on.\n"
         "5. Reload any claude.ai tab that is open.\n\n"
         "Later updates reload the extension by themselves.")
SAY = {
    "reloaded": "The browser extension reloaded itself to the new version. Nothing to do.",
    "needs_reload": "ACTION NEEDED: your browser still runs the old Relay extension. Open brave://extensions (or "
                    "chrome://extensions), press the reload arrow on Relay model picker, then reload any claude.ai tab.",
    "browser_closed": "Your browser is closed. The extension starts with the new version when you open it.",
    "not_used": "",
    "unknown": "If you use the browser extension, reload it once on brave://extensions (or chrome://extensions).",
}


def record(version, data_dir: Path | str, now: float) -> dict:
    """Keep the running version. Raises ValueError on anything that is not a Chrome version number."""
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise ValueError("version must be one to four numbers joined by dots")
    row = {"version": version, "ts": float(now)}
    d = Path(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (STATE_FILE + ".tmp")
    tmp.write_text(json.dumps(row), encoding="utf-8")
    os.replace(tmp, d / STATE_FILE)
    return row


def read(data_dir: Path | str) -> dict | None:
    try:
        row = json.loads((Path(data_dir) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(row, dict) or not isinstance(row.get("version"), str) or not VERSION_RE.fullmatch(row["version"]):
        return None
    return row


def disk_version(ext_dir: Path | str) -> str | None:
    """The version in ext/manifest.json on disk, or None."""
    try:
        v = json.loads((Path(ext_dir) / "manifest.json").read_text(encoding="utf-8-sig")).get("version")
    except (OSError, ValueError, AttributeError):
        return None
    return v if isinstance(v, str) and VERSION_RE.fullmatch(v) else None


def extension_used(data_dir: Path | str, now: float) -> bool:
    """True when the extension talked to Relay here in the last 30 days: a hello, or a pick shown on its chip.
    A removed extension therefore stops causing the reload box after a month."""
    since = now - USED_WITHIN_S
    row = read(data_dir)
    if row and row["ts"] >= since:
        return True
    try:
        rows = json.loads((Path(data_dir) / SHOWN_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(rows, list) and any(isinstance(r, dict) and r.get("surface") == "extension"
                                          and isinstance(r.get("ts"), (int, float)) and r["ts"] >= since for r in rows)


def browser_running(platform: str = PLATFORM, run=subprocess.run) -> bool | None:
    """Whether Brave, Chrome or Edge runs now. None when it cannot be told (then the check waits as if it ran)."""
    try:
        if platform == "windows":
            out = run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=20, check=False,
                      creationflags=NO_WINDOW).stdout or ""
            names = {line.split('","')[0].strip('"').lower() for line in out.splitlines() if line.startswith('"')}
            return any(b in names for b in BROWSERS["windows"])
        if platform == "mac":
            out = run(["/bin/ps", "-axo", "comm="], capture_output=True, text=True, timeout=20, check=False).stdout or ""
            names = {line.strip().rsplit("/", 1)[-1] for line in out.splitlines()}
            return any(b in names for b in BROWSERS["mac"])
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return None


def clear_reserved(ext_dir: Path) -> list[str]:
    """Remove a Python cache folder from the extension's top folder. Chromium refuses to load or reload an unpacked
    extension with a top-level name starting with "_" (found in a live test on 4 Dec 2026: the self-reload failed
    while ext/__pycache__ existed). Only __pycache__ is touched; the names removed are returned."""
    gone = []
    cache = Path(ext_dir) / "__pycache__"
    if cache.is_dir() and not cache.is_symlink():
        shutil.rmtree(cache, ignore_errors=True)
        if not cache.exists():
            gone.append(cache.name)
    return gone


def ext_folder(folder: Path) -> Path:
    """Where the browser loads the extension from: Relay's own ext, or "extension": {"folder": ...} in config.local.json."""
    try:        # read here, not through config_file: the installers run this file with python -I, which finds no neighbours
        return Path(json.loads((folder / "config.local.json").read_text(encoding="utf-8-sig"))["extension"]["folder"])
    except (OSError, ValueError, KeyError, TypeError):
        return folder / "ext"


def after_update(folder: Path | str, data_dir: Path | str | None = None, *, wait_s: float = WAIT_S,
                 sleep=time.sleep, clock=time.time, running=browser_running, say=lambda text: None) -> str:
    """One of the states in the module text."""
    folder = Path(folder)
    data_dir = Path(data_dir) if data_dir else folder / "data"
    ext = ext_folder(folder)
    want = disk_version(ext)
    if not want:
        return "unknown"
    clear_reserved(ext)               # before the extension's own reload, which waits at least 10 seconds
    if not extension_used(data_dir, clock()):
        return "not_used"
    row = read(data_dir)
    if row and row["version"] == want:
        return "reloaded"
    if running() is False:
        return "browser_closed"
    if not row:                       # it has never said hello: an extension from before 4 Dec 2026 cannot reload itself
        return "needs_reload"
    say("Checking that your browser picked up the new extension (up to %d seconds)..." % wait_s)
    deadline = clock() + wait_s
    while clock() < deadline:
        sleep(POLL_S)
        row = read(data_dir)
        if row and row["version"] == want:
            return "reloaded"
    return "needs_reload"


def popup(text: str, platform: str = PLATFORM, run=subprocess.run) -> bool:
    """A message box on top of every window (Windows) or a dialog (Mac). False when none could be shown."""
    if os.environ.get("RELAY_NO_POPUP"):
        return False
    try:
        if platform == "windows":
            import ctypes
            # MB_OK | MB_ICONWARNING | MB_SETFOREGROUND | MB_TOPMOST: the updater runs hidden, so it must come to the front
            ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x0 | 0x30 | 0x10000 | 0x40000)
            return True
        if platform == "mac":
            script = ["on run argv", "display dialog (item 1 of argv) with title (item 2 of argv) buttons {\"OK\"} "
                      "default button \"OK\" with icon caution giving up after 3600", "end run"]
            command = ["/usr/bin/osascript"] + [a for line in script for a in ("-e", line)] + [text, TITLE]
            run(command, capture_output=True, timeout=3700, check=False)
            return True
    except (OSError, AttributeError, subprocess.SubprocessError):
        return False
    return False


def report(state: str, out=print, tty: bool | None = None, show=popup) -> None:
    """The line the Relay window reads, the sentence, and the box when a reload is needed."""
    out(MARK + state)
    line = SAY.get(state, "")
    if line:
        if tty is None:
            tty = PLATFORM != "windows" and sys.stdout.isatty()    # colour only where the terminal shows it (Mac)
        out("\033[1;31m" + line + "\033[0m" if tty and state == "needs_reload" else line)
    if state == "needs_reload":
        show(STEPS)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ext_version.py", allow_abbrev=False,
                                 description="After an update: does the browser run the new Relay extension?")
    ap.add_argument("--after-update", action="store_true", required=True)
    ap.add_argument("--target", required=True, help="the Relay folder")
    ap.add_argument("--data", default=None, help="Relay's data folder (default: data in the Relay folder)")
    ap.add_argument("--wait", type=float, default=WAIT_S, help="seconds to wait for the extension to reload itself")
    args = ap.parse_args(argv)
    try:
        state = after_update(args.target, args.data, wait_s=args.wait, say=lambda t: print(t, flush=True))
    except Exception:                  # noqa: BLE001 - never fail an update over this check
        state = "unknown"
    report(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
