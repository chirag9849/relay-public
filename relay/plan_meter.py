"""What Relay itself takes of the person's Claude plan (smart_router.plan): one row per answered plan call in
data/usage.db, table plan_calls. Its own table, so nothing here counts toward the money caps. Time, kind, model, the
four token counts and what the reply's headers said of the week: no text, nothing about the account.
shortcut: a call Relay gave up waiting for has no token counts and is not in here; count those if they grow common.
"""
from __future__ import annotations

import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

import budget

FABLE_FILE = "fable_week.txt"       # "used reset": the Fable week, as the last reply that carried it said

DAY, WEEK, KEEP_S = 86400, 7 * 86400, 60 * 86400
TOKENS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
# API-price dollars that fill 100% of one week, per offload.plan. Only the owner's own plan has been measured
# (31 Dec 2026: his week's use at API prices against the used share in the reply headers), so no other gets a share
WEEK_USD = {"max20": 4270.0}
MONDAY = 4 * DAY - 19800      # a Monday 00:00 in India: the week starts there until a reply gives the reset time


@contextmanager
def _db():
    """The table, committed and closed on the way out."""
    p = budget.db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    # a pick matters more than its count: never wait long for the file
    with closing(sqlite3.connect(p, timeout=0.2)) as con, con:
        con.execute("CREATE TABLE IF NOT EXISTS plan_calls (ts REAL, kind TEXT, model TEXT, inp INT, cw INT, cr INT, "
                    "out INT, week_used REAL, week_reset REAL)")
        yield con


def fable_full(data_dir, now: float) -> bool:
    """True while the plan's weekly Fable limit is used up. Nothing said, or a reset that has passed: False.
    shortcut: a plan with no Fable at all sends no such window, so it reads as open; check it when a source says so."""
    try:
        used, reset = map(float, (Path(data_dir) / FABLE_FILE).read_text(encoding="utf-8").split())
    except (OSError, ValueError):
        return False
    return used >= 1 and now < reset


def record(kind: str, reply: dict, now: float | None = None) -> None:
    """One answered call. Never raises."""
    try:
        u = reply.get("usage") or {}
        said = [float(v) if isinstance(v, (int, float)) else None for v in (u.get("week_used"), u.get("week_reset"))]
        now = time.time() if now is None else now
        fable = u.get("fable_used"), u.get("fable_reset")
        with _db() as con:
            if all(isinstance(v, (int, float)) for v in fable):
                budget.db_path().with_name(FABLE_FILE).write_text(f"{fable[0]} {fable[1]}", encoding="utf-8")
            con.execute("DELETE FROM plan_calls WHERE ts < ?", (now - KEEP_S,))
            con.execute("INSERT INTO plan_calls VALUES (?,?,?,?,?,?,?,?,?)",
                        (now, str(kind)[:40], str(reply.get("model") or "")[:40], *(int(u.get(k) or 0) for k in TOKENS), *said))
    except Exception:
        pass


def _week_usd(config: dict) -> float | None:
    """What fills this person's week, only where it was measured: the owner's own copy, on a plan in WEEK_USD."""
    import offload_plan
    plan = ((config or {}).get("offload") or {}).get("plan", offload_plan.DEFAULT)
    return WEEK_USD.get(plan) if offload_plan.owners_copy() else None


def summary(config: dict, now: float | None = None) -> dict | None:
    """The "plan_use" field of GET /api/status, or None when it cannot be read. The week runs from the plan's weekly
    reset. questions and tokens: Relay's own this week. week_percent: its share of the weekly limit, an estimate, None
    without a measured figure for this plan. used_percent: the whole plan's, as the last reply's headers said it."""
    try:
        import picker
        import smart_route as sr
        now = time.time() if now is None else now
        with _db() as con:
            rows = con.execute("SELECT ts, kind, model, inp, cw, cr, out, week_used, week_reset FROM plan_calls "
                               "WHERE ts > ? ORDER BY ts", (now - WEEK,)).fetchall()
        anchor = next((r[8] for r in reversed(rows) if r[8]), MONDAY)
        start = now - (now - anchor) % WEEK
        week = [r for r in rows if r[0] >= start]
        haiku, full = sr._opts(config), _week_usd(config)
        usd = sum(sr.actual_usd(dict(zip(TOKENS, r[3:7])), haiku if "haiku" in r[2] else picker.OPUS if "opus" in r[2] else picker.SONNET) for r in week)
        used = next((r[7] for r in reversed(week) if r[7] is not None), None)
        return {"questions": len(week), "tokens": sum(sum(r[3:7]) for r in week),
                "week_percent": usd / full * 100 if full else None,
                "used_percent": None if used is None else round(used * 100)}
    except Exception:
        return None
