"""The pick he was shown, one row per message (4 Dec 2026: 248 of 346 judged messages could never be judged, because the
pick on screen was not recorded on every path).

Every surface that works out a pick for a message writes one row here, keyed by the message's task id in learning.db (the
join key that every path already has: the route hook, /sent and /chat_turn all log or find that task):

    task     the tasks.id of the message
    ts       when the row was written (seconds)
    surface  code | terminal | desktop | extension | claude.ai | ...
    pick     the model Relay picked (haiku / sonnet / opus / fable), or None when no pick was worked out
    effort   the effort that went with it, when known
    shown    1: it was on his screen (the chip, the mod's question, the terminal line, the sender says so); 0: worked
             out, never shown
    source   which path wrote it (SOURCES)
    why      for a row with no pick or not shown: the reason, in a few words

No message text is stored here, not even a hash. The table lives in learning.db next to tasks; it is made here with
CREATE TABLE IF NOT EXISTS, so learning.py's schema is unchanged.

A later row for the same task replaces an earlier one, except that a shown pick is never replaced by an unshown one
(only /sent, which reports what was on screen at the send, may say "nothing was shown").

CLI (read only):  python pick_record.py --health [--db PATH] [--days 7]   -> JSON counts, no text
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

TABLE = "pick_shown"
FAMILIES = ("haiku", "sonnet", "opus", "fable")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# who wrote the row: the hook's own answer to the mod, a free / decider mode switch, the Code tab chip found by the exact
# message or by the nearest answer in time, /sent (the chip at the send), the Chat tab sender, the chip's /route row for
# a chat turn, a pick worked out but never on screen, a recovered old row (recover_picks.py), and the line printed in
# the `claude` terminal (terminal.py: data/terminal/<session>.json says the line was really printed)
SOURCES = ("mod", "mode", "chip", "chip-nearest", "sent", "sender", "computed", "unseen", "recovered", "terminal")
AUTHORITATIVE = ("sent",)            # may replace a shown row with an unshown one
CODE_SOURCES = ("claude-code",)
CHAT_SOURCES = ("chat-web", "chat-desktop")      # as msg_stats.CHAT_SOURCES
NEAREST_BEFORE_S, NEAREST_AFTER_S = 180, 5     # the chip's answer nearest in time: asked while he typed, before the send

_made: set = set()


def ensure(learn) -> None:
    key = str(getattr(learn, "path", id(learn)))
    if key in _made:
        return
    learn._exec(f"CREATE TABLE IF NOT EXISTS {TABLE} (task INTEGER PRIMARY KEY, ts REAL, surface TEXT, pick TEXT, "
                "effort TEXT, shown INTEGER, source TEXT, why TEXT)")
    _made.add(key)


def get(learn, task) -> dict | None:
    if learn is None or task is None:
        return None
    try:
        ensure(learn)
        rows = learn._exec(f"SELECT task, ts, surface, pick, effort, shown, source, why FROM {TABLE} WHERE task=?",
                           (int(task),), fetch=True)
    except Exception:
        return None
    if not rows:
        return None
    r = rows[0]
    return {"task": r[0], "ts": r[1], "surface": r[2], "pick": r[3], "effort": r[4], "shown": bool(r[5]),
            "source": r[6], "why": r[7]}


def record(learn, task, surface: str, pick, effort=None, shown: bool = False, source: str = "unseen", why: str = "",
           now: float | None = None) -> bool:
    """Writes the row for this task. Never raises (a failure here must not break a hook or a request). Returns whether
    a row was written."""
    if learn is None or task is None:
        return False
    try:
        pick = str(pick).lower() if pick else None
        pick = pick if pick in FAMILIES else None
        effort = str(effort).lower() if effort else None
        effort = effort if effort in EFFORTS else None
        shown = bool(shown and pick)
        source = source if source in SOURCES else "unseen"
        old = get(learn, task)
        if old and old["shown"] and not shown and source not in AUTHORITATIVE:
            return False
        if old and old["pick"] and not pick and source not in AUTHORITATIVE:
            return False
        ensure(learn)
        learn._exec(f"INSERT OR REPLACE INTO {TABLE} (task, ts, surface, pick, effort, shown, source, why) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (int(task), time.time() if now is None else float(now), str(surface or "")[:20], pick, effort,
                     1 if shown else 0, source, str(why or "")[:80]))
        return True
    except Exception:
        return False


def fable_why(row) -> str:
    """The `why` text for a chip answer that showed a Fable suggestion (rule 221), else "". The row's pick stays the
    router's own Opus pick, so every three-model figure reads it as it would with the Fable switch off; Fable is named
    only here and in the shown log's own "fable" field."""
    eff = row.get("fable") if isinstance(row, dict) else None
    return f"the chip suggested Fable ({eff}) over this pick" if eff else ""


def chip_answer(data_dir, text, at: float, surfaces=("code",)) -> tuple[dict | None, str | None]:
    """(The chip's /route row for this message, "chip" or "chip-nearest"), or (None, None). Exact: the same words
    (spacing aside). Nearest: the newest answer for that surface from NEAREST_BEFORE_S before the send to just after,
    for a message whose words the hook sees differently from the box (a pasted block, an app note)."""
    import judge
    row = judge.shown_row(data_dir, text, tuple(surfaces), at)
    if row is not None:
        return row, "chip"
    best = None
    for r in judge._shown_rows(data_dir):
        if (isinstance(r, dict) and r.get("surface") in surfaces and not r.get("sent")
                and at - NEAREST_BEFORE_S <= float(r.get("ts") or 0) <= at + NEAREST_AFTER_S):
            if best is None or float(r.get("ts") or 0) >= float(best.get("ts") or 0):
                best = r
    return (best, "chip-nearest") if best else (None, None)


def health(learn, now: float | None = None, days: float = 7) -> dict:
    """Counts only: of the messages logged in the last `days`, how many have a recorded pick, how many were shown, and
    how many have no row at all (the share Check-Relay reports). Reads only; a database without the table counts every
    message as having no row."""
    now = time.time() if now is None else now
    srcs = CODE_SOURCES + CHAT_SOURCES
    marks = ",".join("?" * len(srcs))
    have = learn._exec("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (TABLE,), fetch=True)
    if have:
        rows = learn._exec(f"SELECT t.source, p.pick, p.shown, p.task FROM tasks t LEFT JOIN {TABLE} p ON p.task=t.id "
                           f"WHERE t.source IN ({marks}) AND t.ts>=?", (*srcs, now - days * 86400), fetch=True)
    else:
        rows = [(r[0], None, None, None) for r in learn._exec(
            f"SELECT source FROM tasks WHERE source IN ({marks}) AND ts>=?", (*srcs, now - days * 86400), fetch=True)]
    n = len(rows)
    no_row = sum(1 for r in rows if r[3] is None)
    no_pick = sum(1 for r in rows if not r[1])
    shown = sum(1 for r in rows if r[2])
    return {"days": days, "messages": n, "with_pick": n - no_pick, "shown": shown, "no_record": no_row,
            "no_pick": no_pick, "share_no_pick": round(no_pick / n, 3) if n else None}


class _ReadOnly:
    """learning.db opened read only, with the one method health() uses (the CLI runs under python -I, with no
    imports from this folder)."""

    def __init__(self, path: Path):
        import sqlite3
        self.con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)

    def _exec(self, sql, args=(), fetch=False):
        return self.con.execute(sql, args).fetchall()


def _main(argv: list) -> int:
    if "--health" not in argv:
        print("usage: python pick_record.py --health [--db PATH] [--days 7]")
        return 2
    import os
    db = Path(os.environ.get("RELAY_DATA_DIR") or (Path(__file__).resolve().parent / "data")) / "learning.db"
    days = 7.0
    if "--db" in argv:
        db = Path(argv[argv.index("--db") + 1])
    if "--days" in argv:
        days = float(argv[argv.index("--days") + 1])
    if not db.exists():
        print(json.dumps({"error": "no learning.db"}))
        return 1
    try:
        print(json.dumps(health(_ReadOnly(db), days=days)))
    except Exception as exc:
        print(json.dumps({"error": type(exc).__name__}))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
