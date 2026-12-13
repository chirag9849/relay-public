"""Relay API budget guard: a hard monthly cap on what the Anthropic API router may spend.

Python standard library only. The month is the calendar month in Indian time (UTC+05:30, no daylight
saving), the rate is config `api_budget` (default 300 rupees a month, 88 rupees per US$). Spend is kept in the
`api_spend` table of data/usage.db (the data folder is RELAY_DATA_DIR when set, as in tests).

  can_spend(usd, now=None)       True when this month's spend plus usd (a call's worst case) stays at or
                                 under the cap. Checked before each call, so no call can cross it.
  record(usd, kind, now=None)    add what a call really cost
  month_spend_inr(now=None)      this month's spend in rupees
  day_spend_inr(now=None)        today's spend in rupees (Indian time)
A cfg with "daily_inr" makes can_spend check today against it instead of the month: the judge's first 7 days
(judge.py), when the monthly cap must not stop learning.

Two pools, each with its own cap (owner, 28 Nov 2026): "router" (config api_budget, Rs 300) and "judge" (config
judge.monthly_inr, Rs 500: the automatic answer judge, judge.py). A spend row belongs to the judge pool when its kind
starts with "judge"; every function takes pool="router" by default, so the router's checks are unchanged.
A third pool "text" (kinds starting "text-learning", 5 Dec 2026): the one-time eval/text_learning.py run, capped by its
own --max-usd; it is not in the Rs 300 router sum, but total_spend_inr() (all spend) counts it.

`reserve(usd)` / `release(usd)` hold the worst case of a call that is in flight inside one process, so two
threads cannot both pass the check on the last rupee. `now` is epoch seconds or a datetime.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IST = _dt.timezone(_dt.timedelta(hours=5, minutes=30), "IST")
DEFAULTS = {"monthly_inr": 300.0, "inr_per_usd": 88.0}

# Tests set this to a dict to override config.json's api_budget.
CONFIG_OVERRIDE: dict | None = None

_lock = threading.Lock()
_reserved_usd = 0.0
_reserved_judge_usd = 0.0
JUDGE_DEFAULTS = {"monthly_inr": 500.0, "inr_per_usd": 88.0}


TEXT_KIND = "text-learning"      # eval/text_learning.py, the one-time last learning round: its own pool (5 Dec 2026)
FINAL_KIND = "picker-final"      # eval/picker_final.py, the one-time picker test (13 Dec 2026, rule 236): its own pool


def pool_of(kind) -> str:
    k = str(kind or "")
    return ("judge" if k.startswith("judge") else "text" if k.startswith(TEXT_KIND)
            else "final" if k.startswith(FINAL_KIND) else "router")


def _pool_sql(pool: str) -> str:
    if pool == "judge":
        return " AND kind LIKE 'judge%'"
    if pool == "text":
        return f" AND kind LIKE '{TEXT_KIND}%'"
    if pool == "final":
        return f" AND kind LIKE '{FINAL_KIND}%'"
    return f" AND kind NOT LIKE 'judge%' AND kind NOT LIKE '{TEXT_KIND}%' AND kind NOT LIKE '{FINAL_KIND}%'"


def data_dir() -> Path:
    return Path(os.environ.get("RELAY_DATA_DIR") or (ROOT / "data"))


def db_path() -> Path:
    return data_dir() / "usage.db"


def settings(cfg: dict | None = None, pool: str = "router") -> dict:
    """{"monthly_inr", "inr_per_usd"} from cfg (a config's api_budget, or its judge section for the judge pool),
    the override, or config.json."""
    raw = cfg if cfg is not None else (CONFIG_OVERRIDE if pool == "router" else None)
    if raw is None:
        try:
            import config_file                   # config.json with config.local.json over it, as the server reads it
            full = config_file.load(ROOT, strict=False)
            raw = (full.get("judge") if pool == "judge" else full.get("api_budget")) or {}
        except (OSError, ValueError):
            raw = {}
    out = dict(JUDGE_DEFAULTS if pool == "judge" else DEFAULTS)
    for k in out:
        try:
            v = float(raw.get(k))
            if v > 0 or (k == "monthly_inr" and v == 0):      # a cap of 0 means no calls, not the default
                out[k] = v
        except (TypeError, ValueError):
            pass
    return out


def _ts(now) -> float:
    if now is None:
        return time.time()
    if isinstance(now, _dt.datetime):
        if now.tzinfo is None:
            now = now.replace(tzinfo=IST)
        return now.timestamp()
    return float(now)


def month_key(now=None) -> str:
    """'2026-11' for the calendar month in Indian time that `now` falls in."""
    return _dt.datetime.fromtimestamp(_ts(now), IST).strftime("%Y-%m")


def _connect() -> sqlite3.Connection:
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=15)
    con.execute("CREATE TABLE IF NOT EXISTS api_spend (ts REAL, month TEXT, kind TEXT, usd REAL, inr REAL)")
    con.execute("CREATE INDEX IF NOT EXISTS api_spend_month ON api_spend(month)")
    return con


def month_spend_inr(now=None, cfg: dict | None = None, pool: str = "router") -> float:
    with _lock:
        con = _connect()
        try:
            row = con.execute("SELECT COALESCE(SUM(inr), 0) FROM api_spend WHERE month=?" + _pool_sql(pool),
                              (month_key(now),)).fetchone()
        finally:
            con.close()
    return float(row[0] or 0.0)


def day_spend_inr(now=None, pool: str = "router") -> float:
    """Today's spend, midnight to midnight in India."""
    start = _dt.datetime.fromtimestamp(_ts(now), IST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    with _lock:
        con = _connect()
        try:
            row = con.execute("SELECT COALESCE(SUM(inr), 0) FROM api_spend WHERE ts>=? AND ts<?" + _pool_sql(pool),
                              (start, start + 86400)).fetchone()
        finally:
            con.close()
    return float(row[0] or 0.0)


def total_spend_inr() -> float:
    """Everything the API has cost, all months together, router and judge checks both (no pool filter)."""
    with _lock:
        con = _connect()
        try:
            row = con.execute("SELECT COALESCE(SUM(inr), 0) FROM api_spend").fetchone()
        finally:
            con.close()
    return float(row[0] or 0.0)


def pool_total_inr(pool: str) -> float:
    """One pool's spend over all months (eval/picker_final.py counts its Rs 400 ceiling with pool "final")."""
    with _lock:
        con = _connect()
        try:
            row = con.execute("SELECT COALESCE(SUM(inr), 0) FROM api_spend WHERE 1=1" + _pool_sql(pool)).fetchone()
        finally:
            con.close()
    return float(row[0] or 0.0)


def can_spend(usd: float, now=None, cfg: dict | None = None, pool: str = "router") -> bool:
    """True when this month's spend (with cfg "daily_inr": today's), calls in flight and `usd` together stay at or
    under the cap."""
    try:
        usd = float(usd)
    except (TypeError, ValueError):
        return False
    if usd < 0 or usd != usd:
        return False
    s = settings(cfg, pool)
    held = _reserved_judge_usd if pool == "judge" else _reserved_usd
    daily = (cfg or {}).get("daily_inr")
    spent = day_spend_inr(now, pool) if daily else month_spend_inr(now, pool=pool)
    return spent + (held + usd) * s["inr_per_usd"] <= float(daily or s["monthly_inr"]) + 1e-9


def record(usd: float, kind: str, now=None, cfg: dict | None = None, row: int | None = None) -> int:
    """Add a spend row and return its id. With row (the id of a row whose kind ends in "-pending": a worst case
    written before the call), set that row to this cost and kind instead; it keeps its time."""
    s = settings(cfg, pool_of(kind))
    usd = max(0.0, float(usd))
    ts = _ts(now)
    with _lock:
        con = _connect()
        try:
            if row is None:
                row = con.execute("INSERT INTO api_spend VALUES (?,?,?,?,?)",
                                  (ts, month_key(ts), str(kind)[:40], usd, usd * s["inr_per_usd"])).lastrowid
            else:       # no match (the row is gone or not pending): the worst case stays, so it can only over-count
                con.execute("UPDATE api_spend SET kind=?, usd=?, inr=? WHERE rowid=? AND kind LIKE '%-pending'",
                            (str(kind)[:40], usd, usd * s["inr_per_usd"], int(row)))
            con.commit()
        finally:
            con.close()
    return row


def reserve(usd: float, now=None, cfg: dict | None = None) -> bool:
    """can_spend and hold `usd` until release(); False (nothing held) when the cap would be crossed."""
    global _reserved_usd
    with _lock:
        s = settings(cfg)
        con = _connect()
        try:
            row = con.execute("SELECT COALESCE(SUM(inr), 0) FROM api_spend WHERE month=?" + _pool_sql("router"),
                              (month_key(now),)).fetchone()
        finally:
            con.close()
        total = float(row[0] or 0.0) + (_reserved_usd + float(usd)) * s["inr_per_usd"]
        if usd < 0 or not total <= s["monthly_inr"] + 1e-9:      # "not <=": NaN is refused too
            return False
        _reserved_usd += float(usd)
        return True


def release(usd: float) -> None:
    global _reserved_usd
    with _lock:
        _reserved_usd = max(0.0, _reserved_usd - float(usd))


def status(now=None, cfg: dict | None = None) -> dict:
    s = settings(cfg)
    spent = month_spend_inr(now)
    return {"month": month_key(now), "spent_inr": round(spent, 4), "total_inr": round(total_spend_inr(), 4),
            "cap_inr": s["monthly_inr"],
            "left_inr": round(max(0.0, s["monthly_inr"] - spent), 4), "inr_per_usd": s["inr_per_usd"]}
