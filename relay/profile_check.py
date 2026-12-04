"""Is Relay's text already in the Claude profile? (owner, 2 Dec 2026)

The setup asks a friend to paste Chat-Tab-Instructions.txt into claude.ai Settings, Profile, "What personal
preferences should Claude consider in responses?". The browser extension reads those preferences on claude.ai
(same origin, read only), compares them with the text here and tells the server one word:
  match  the text is there word for word (spaces and line breaks aside)
  old    a Relay text is there, but not this one (an older version, or edited)
Nothing of the profile leaves the page. The setup and Check Relay read data/profile_check.json and skip the
by-hand step on a match. "Not found" is never sent: the extension cannot tell an empty profile from a page it
could not read, so his own "done" is never overruled by it.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILE_NAME = "Chat-Tab-Instructions.txt"
STATE_FILE = "profile_check.json"
STATES = ("match", "old")
MARKER = "Model advice (Relay):"
DASHES = re.compile(r"^-{10,}[ \t]*$", re.M)


def expected(folder: Path | str | None = None) -> str | None:
    """The text to paste: the lines between the two rows of dashes in Chat-Tab-Instructions.txt. None when the
    file is missing (the owner's own copy has none) or not in the expected shape."""
    try:
        t = (Path(folder or HERE) / FILE_NAME).read_text(encoding="utf-8-sig")
    except OSError:
        return None
    parts = DASHES.split(t.replace("\r\n", "\n"))
    if len(parts) < 3:
        return None
    block = parts[1].strip()
    return block if block.startswith(MARKER) else None


def record(state, data_dir: Path | str, now: float) -> dict:
    """Keep what the extension found. Raises ValueError on anything but match or old."""
    if state not in STATES:
        raise ValueError("state must be match or old")
    row = {"state": state, "ts": float(now)}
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
    if not isinstance(row, dict) or row.get("state") not in STATES:
        return None
    return row
