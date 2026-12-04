"""The Code tab dislike row, shown in the desk helper's chip (rule 68, changed by rule 109 on 28 Nov 2026).

The Stop hook (hooks/turn_done_hook.py) posts {session, model, effort, task} when a Code tab reply finishes. Every
reply becomes "due"; the desk helper reads GET /rating_due while the Code tab is in front and shows one optional
"I didn't like it" button, sent through /event (event "dislike", surface "code"), which clears it. Leaving it alone
means the answer was fine; Relay's own judge (judge.py) does the rest. A due row expires after DUE_SECONDS.
Never message text.
"""
from __future__ import annotations

import threading
import time

DUE_SECONDS = 10 * 60
FAMILIES = ("haiku", "sonnet", "opus", "fable")


def family(model) -> str | None:
    m = str(model or "").lower()
    return next((f for f in FAMILIES if f in m), None)


class CodeRating:
    def __init__(self, data_dir, clock=time.time):
        self.clock = clock
        self._lock = threading.Lock()
        self._due = None        # {session, model, effort, task, ts}

    def turn_done(self, session, model, effort, cfg: dict, task=None) -> bool:
        """A Code tab reply finished. Returns True when the dislike row is now due (every reply with a model)."""
        fam = family(model)
        sess = str(session or "")[:80]
        if not fam or not sess:
            return False
        task = task if isinstance(task, int) and not isinstance(task, bool) else None
        with self._lock:
            self._due = {"session": sess, "model": fam, "effort": str(effort or "")[:12] or None, "task": task,
                         "ts": self.clock()}
        return True

    def due(self) -> dict:
        now = self.clock()
        with self._lock:
            d = self._due
            if d is None or now - d["ts"] >= DUE_SECONDS:
                self._due = None
                return {"due": False}
            return {"due": True, "session": d["session"], "model": d["model"], "effort": d["effort"],
                    "task": d["task"], "age_s": round(now - d["ts"], 1)}

    def answered(self) -> None:
        """He sent a dislike (or the old rating): clear the row until the next reply."""
        with self._lock:
            self._due = None
