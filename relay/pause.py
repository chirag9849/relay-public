"""Pause and resume Relay (Relay v4, contract 2).

State lives in <data dir>/pause.json as {"paused": true, "until": epoch seconds or null}. `until` null
means paused until resumed. The server (/api/pause, /api/resume) and the Code tab hook read it; a pause
that has run out counts as not paused, whether or not the file was cleaned up.

The data folder is RELAY_DATA_DIR when set (tests), else relay/data. Every function takes an optional
`data_dir` so the server can pass its own. Standard library only; never raises on a bad file.

`python pause.py` pauses Relay, or starts it again, and says which (rule 202). The Relay window does the same with toggle().
It works without the server. Nothing but a resume ends a pause without minutes, not even a restart of the PC.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

FILE_NAME = "pause.json"
PAUSED_TEXT = "Relay is paused. Open Relay on the desktop and press Start."
PAUSED_BOX = "Relay is paused.\n\nIt does nothing until you start it again: open Relay on the desktop and press Start."
STARTED_BOX = "Relay is on again."


def _dir(data_dir=None) -> Path:
    if data_dir is not None:
        return Path(data_dir)
    return Path(os.environ.get("RELAY_DATA_DIR") or (Path(__file__).resolve().parent / "data"))


def _path(data_dir=None) -> Path:
    return _dir(data_dir) / FILE_NAME


def _read(data_dir=None) -> tuple[bool, float | None]:
    """(paused flag, until) as stored; (False, None) for a missing or broken file."""
    try:
        d = json.loads(_path(data_dir).read_text(encoding="utf-8"))
        if not isinstance(d, dict) or d.get("paused") is not True:
            return False, None
        until = d.get("until")
        if isinstance(until, bool) or not isinstance(until, (int, float)):
            until = None
        return True, until
    except (OSError, ValueError):
        return False, None


def state(now: float | None = None, data_dir=None) -> dict:
    """{"paused": bool, "until": epoch seconds or None}. An expired pause reads as not paused."""
    now = time.time() if now is None else now
    flag, until = _read(data_dir)
    if flag and until is not None and now >= until:
        return {"paused": False, "until": None}
    return {"paused": flag, "until": until if flag else None}


def is_paused(now: float | None = None, data_dir=None) -> bool:
    return state(now, data_dir)["paused"]


def set_paused(minutes=None, now: float | None = None, data_dir=None) -> dict:
    """Pause for `minutes` (a positive number), or until resumed when minutes is None. Returns the new state."""
    now = time.time() if now is None else now
    until = None
    if minutes is not None:
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not minutes > 0 \
                or minutes != minutes or minutes > 60 * 24 * 365:
            raise ValueError("minutes must be a positive number or null")
        until = now + float(minutes) * 60
    d = _dir(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    p = _path(data_dir)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"paused": True, "until": until}), encoding="utf-8")
    os.replace(tmp, p)
    return {"paused": True, "until": until}


def resume(data_dir=None) -> dict:
    try:
        _path(data_dir).unlink()
    except FileNotFoundError:
        pass
    except OSError:
        # cannot delete: overwrite so it still reads as resumed
        try:
            _path(data_dir).write_text(json.dumps({"paused": False, "until": None}), encoding="utf-8")
        except OSError:
            pass
    return {"paused": False, "until": None}


def toggle(data_dir=None) -> bool:
    """Pause, or start again. True when Relay is paused afterwards."""
    if is_paused(data_dir=data_dir):
        resume(data_dir)
    else:
        set_paused(data_dir=data_dir)
    return is_paused(data_dir=data_dir)


def _box(text: str) -> None:
    if sys.platform == "darwin":
        # text and title go in as arguments, so no quote escaping is needed
        subprocess.run(["osascript", "-e", "on run {t, h}", "-e",
                        'display dialog t with title h buttons {"OK"} default button "OK" with icon note',
                        "-e", "end run", text, "Relay"], capture_output=True, timeout=600)
        return
    if sys.platform != "win32":
        return                          # Linux: no window
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, text, "Relay", 0x40 | 0x10000 | 0x40000)   # information, in front, on top


def main(show=_box, data_dir=None) -> int:
    was = is_paused(data_dir=data_dir)
    try:
        now_paused = toggle(data_dir)
    except OSError:
        now_paused = was
    if now_paused == was:
        show("Relay could not save the change. Please try again.")
        return 1
    show(PAUSED_BOX if now_paused else STARTED_BOX)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
