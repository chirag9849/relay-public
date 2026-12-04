"""Is a game running right now? Reads data/gaming.json written by gamewatch.py.

Stale (watcher died, heartbeat older than 30 s), missing or unreadable means "no game".
"""
from __future__ import annotations

import json
import time
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
STATE_FILE = DATA / "gaming.json"
STALE_SECONDS = 30


def game_running(path=None, clock=time.time) -> dict | None:
    """{"name": exe name, "since": ts} while a game runs, else None."""
    try:
        data = json.loads(Path(path or STATE_FILE).read_text("utf-8"))
        beat = float(data["heartbeat"])
        if clock() - beat > STALE_SECONDS:
            return None
        return {"name": str(data.get("game", "")), "since": data.get("since"), "pid": data.get("pid")}
    except (OSError, ValueError, KeyError, TypeError):
        return None
