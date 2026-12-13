"""Relay's status line for the `claude` terminal (rule 102, 4 Dec 2026).

Claude Code runs this after each reply and passes a JSON object on stdin (session_id, model.display_name,
effort.level; code.claude.com/docs/en/statusline.md). It prints one line:

    Relay: Sonnet high for the last message · you: Opus high          (or "· paused")

It reads only Relay's small files (data/terminal/<session>.json, data/pause.json), uses the standard
library only, never writes, and always exits 0. Any error prints the plainest line it can.

Wrapping (when he already had a status line): relay_setup.py statusline-add --wrap saves his old command
in data/statusline_next.json {"command": "..."}; this script runs it with the same stdin, prints its
output first and Relay's line under it (each printed line is a row, statusline.md "Multiple lines").
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

RELAY_DIR = Path(__file__).resolve().parent.parent
NAMES = {"haiku": "Haiku", "sonnet": "Sonnet", "opus": "Opus", "fable": "Fable"}
NEXT_FILE = "statusline_next.json"
NEXT_TIMEOUT_S = 2.0
STALE_S = 6 * 3600          # a pick older than this is not shown


def data_dir() -> Path:
    return Path(os.environ.get("RELAY_DATA_DIR") or (RELAY_DIR / "data"))


def _family(model) -> str | None:
    s = str(model or "").lower()
    return next((f for f in ("fable", "opus", "sonnet", "haiku") if f in s), None)


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def paused(base: Path, now: float) -> bool:
    body = _read(base / "pause.json")
    if not isinstance(body, dict) or not body.get("paused"):
        return False
    until = body.get("until")
    return not (isinstance(until, (int, float)) and until and now >= until)


def relay_line(info: dict, base: Path | None = None, now: float | None = None) -> str:
    base = base or data_dir()
    now = time.time() if now is None else now
    model = info.get("model") if isinstance(info.get("model"), dict) else {}
    cur = _family(model.get("id")) or _family(model.get("display_name"))
    eff = info.get("effort") if isinstance(info.get("effort"), dict) else {}
    cur_effort = eff.get("level") if isinstance(eff.get("level"), str) else None
    you = "you: " + (NAMES.get(cur, cur) if cur else str(model.get("display_name") or "?"))
    if cur_effort:
        you += f" {cur_effort}"
    if paused(base, now):
        return f"Relay: paused · {you}"
    session = re.sub(r"[^A-Za-z0-9_.-]", "_", str(info.get("session_id") or "unknown"))[:120]
    st = _read(base / "terminal" / f"{session}.json")
    if not isinstance(st, dict) or now - float(st.get("ts") or 0) > STALE_S:
        return f"Relay: no pick yet · {you}"
    pick = _family(st.get("model"))
    effort = st.get("effort") if isinstance(st.get("effort"), str) else None
    if pick:
        text = f"Relay: {NAMES[pick]}" + (f" {effort}" if effort else "")
        same = pick == cur and (not effort or not cur_effort or effort == cur_effort)
    else:
        text = "Relay: stay" + (f", {effort}" if effort else "")
        same = not effort or not cur_effort or effort == cur_effort
    text += " for the last message · " + you
    if not same:
        text += " · /model, s"
    return text


def relay_on(config_path: Path | None = None) -> bool:
    """Off switch: config.json "terminal": {"statusline": false} hides Relay's line (a wrapped line still shows)."""
    cfg = _read(config_path or (RELAY_DIR / "config.json"))
    t = cfg.get("terminal") if isinstance(cfg, dict) else None
    return not (isinstance(t, dict) and t.get("statusline") is False)


def shell_args(cmd: str, env=None, which=None) -> list:
    """Run his command the way Claude Code would: on Windows through Git Bash when it is there, else PowerShell
    (statusline.md, Windows configuration); elsewhere through sh."""
    env = os.environ if env is None else env
    if os.name != "nt":
        return ["/bin/sh", "-c", cmd]
    import shutil
    which = which or shutil.which
    bash = env.get("CLAUDE_CODE_GIT_BASH_PATH") or which("bash")
    if bash:
        return [bash, "-c", cmd]
    return [which("powershell") or "powershell", "-NoProfile", "-Command", cmd]


def wrapped(raw: bytes, base: Path) -> str | None:
    """His own status line's output, when Relay wraps it."""
    nxt = _read(base / NEXT_FILE)
    cmd = nxt.get("command") if isinstance(nxt, dict) else None
    if not isinstance(cmd, str) or not cmd.strip():
        return None
    try:
        out = subprocess.run(shell_args(cmd), input=raw, capture_output=True, timeout=NEXT_TIMEOUT_S)
        text = out.stdout.decode("utf-8", "replace").rstrip("\r\n")
        return text if out.returncode == 0 and text else None
    except Exception:
        return None


def main() -> int:
    raw = b""
    try:
        raw = sys.stdin.buffer.read()
        info = json.loads(raw.decode("utf-8", "replace").lstrip("﻿") or "{}")
        info = info if isinstance(info, dict) else {}
    except Exception:
        info = {}
    base = data_dir()
    lines = []
    show = relay_on()
    try:
        theirs = wrapped(raw, base)
        if theirs:
            lines.append(theirs)
    except Exception:
        pass
    if show:
        try:
            lines.append(relay_line(info, base))
        except Exception:
            lines.append("Relay")
    if not lines:
        return 0
    try:
        # Always UTF-8 bytes: on Windows a piped stdout uses the ANSI code page, and the
        # "·" came out as byte 0xb7, which Claude Code reads as a broken character (13 Dec 2026).
        sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf-8"))
        sys.stdout.flush()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
