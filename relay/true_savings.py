"""True savings (4 Dec 2026: a separate view that shows true
savings, the rest unchanged). Writes data/true_savings.json next to data/daily_savings.json; the dashboard file is
never changed. Read-only on the transcripts and data files; no model is called and nothing is sent.

    python true_savings.py          work it out now and print the totals (ignores every_min)

daily_savings.run calls refresh() after it has written its own file, so the true figure rides the same publishing
path (relay_stats.py runs daily_savings.py every 30 minutes and publishes both). Off: config
"true_savings": {"enabled": false}: nothing is computed and the file is not written.

The true figure starts from the dashboard's own replay (daily_savings.compute) and takes out, one step at a time:
  1. re-read   a mid-chat model switch re-reads the whole chat on the new model (savings_replay.sim full_reread).
               The dashboard assumes the first 49k (tools and system prompt) is already cached there from other chats.
  2. tests     helper runs that were tests: his hand list (data/savings_left_out.json, as on the dashboard) plus the
               scoreboard's rule (score.test_flags: test chats making up half a day's helper cost).
  3. redos     a cheaper turn that failed is not a saving: its Opus price comes out of the base (score.true_saving).
               "estimate" applies the checked failure rate to unchecked cheaper turns; "bound" counts only the failures
               a check found. With no checked cheaper turn the redo step cannot be worked out: missing["redo"].
Relay's own API spend is already taken off by the dashboard (relay_pts) and stays taken off here.
The steps' points sum: dashboard - reread_pts - tests_pts - redo_pts = true (saved_pct, the estimate).
A fifth, separate step sits after the true figure and is NOT part of it (13 Dec 2026, owner: free-model savings "as
extra savings, like a new thing in the waterfall chart"): offload_pts, the saving of tasks sent to free models
(offload.py), in points of the same base. It is the stored saved_usd of finished offloads (offload.saving_usd: what
Claude would have written, at turn_cost's price for the model, in full for an accepted answer, half for a fixed one,
nothing for a rejected one or one with no verdict yet), summed over the days the replay covers and divided by the
tests level's base. offload_tasks counts every finished offload, offload_checked those Claude kept (accepted or fixed).
No offload.db or an error: 0 and 0 and 0.
Kept in the file: percentages, request counts, US$ sums per day (this PC only; relay_stats.py publishes no money) and
dates. Never message text, paths or chat ids. Owner only: friends' copies are not replayed, so the page says the true
figure covers his PC only (missing["friends"]).
"""
from __future__ import annotations

import copy
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import budget  # noqa: E402

VERSION = 1
EVERY_MIN = 120          # a full refresh replays the transcripts twice more; at most this often unless asked
NAME = "true_savings.json"
LEVELS = ("dash", "reread", "tests")


def settings(cfg=None) -> dict:
    try:
        if cfg is None:
            import config_file
            cfg = config_file.load(ROOT, strict=False)
        got = cfg.get("true_savings") or {}
        return got if isinstance(got, dict) else {}
    except Exception:
        return {}


def enabled(cfg=None) -> bool:
    return settings(cfg).get("enabled") is True


def _pct(base, actual, relay):
    return round(100.0 * (base - actual - relay) / base, 2) if base > 0 else None


def union_skip(hand: dict, rule: dict) -> dict:
    """{day: tuple of chat id starts}: his hand list and the rule's test chats together (mark_days takes a tuple)."""
    out = {}
    for day in set(hand) | set(rule):
        parts = ([str(hand[day])] if hand.get(day) else []) + [str(c) for c in rule.get(day) or ()]
        if parts:
            out[day] = tuple(parts)
    return out


def day_rows(dash_days, reread_days, tests_days) -> list:
    """One row per day the tests-level replay has: the US$ sums of all three levels (re-read and tests from this run,
    dash from the dashboard file) and the factor US$ of the tests level."""
    dash = {d["date"]: d for d in dash_days}
    rr = {d["date"]: d for d in reread_days}
    out = []
    for d in tests_days:
        a, b = dash.get(d["date"]), rr.get(d["date"])
        if a is None or b is None:
            continue
        row = {"date": d["date"], "requests": d["requests"], "left_out": bool(d.get("left_out")),
               "test_day": bool(d.get("test_day"))}
        for name, src in (("dash", a), ("reread", b), ("tests", d)):
            for k in ("base_usd", "actual_usd", "relay_usd"):
                row[f"{name}_{k}"] = round(float(src.get(k) or 0.0), 6)
        for f in ("chat", "helpers", "window", "effort"):
            row[f + "_usd"] = round(float(d.get(f + "_usd") or 0.0), 6)
        out.append(row)
    return out


def merge(stored, fresh):
    """As daily_savings.merge: a stored day with more requests (transcripts since deleted) is kept."""
    days = {d["date"]: d for d in fresh}
    for d in stored:
        new = days.get(d["date"])
        if new is None or new["requests"] < d["requests"]:
            days[d["date"]] = d
    return [days[k] for k in sorted(days)]


def totals(days, weak) -> dict:
    """Every level's percentage on the same days, the steps between them, and the tests level's factor points."""
    import score
    s = {f"{n}_{k}": sum(d[f"{n}_{k}"] for d in days) for n in LEVELS for k in ("base_usd", "actual_usd", "relay_usd")}
    pct = {n: _pct(s[f"{n}_base_usd"], s[f"{n}_actual_usd"], s[f"{n}_relay_usd"]) for n in LEVELS}
    tests_rows = [{"date": d["date"], "base_usd": d["tests_base_usd"], "actual_usd": d["tests_actual_usd"],
                   "relay_usd": d["tests_relay_usd"], "saved_pct": None, "left_out": d["left_out"]} for d in days]
    ts = score.true_saving(tests_rows, weak)
    t = ts["total"]
    base = s["tests_base_usd"]
    pts = {f + "_pts": (round(100.0 * sum(d[f + "_usd"] for d in days) / base, 2) if base > 0 else 0.0)
           for f in ("chat", "helpers", "window", "effort")}
    relay_pts = round(100.0 * s["tests_relay_usd"] / base, 2) if base > 0 else 0.0
    est, bound = t["true_estimate_pct"], t["true_bound_pct"]

    def step(a, b):
        return round(a - b, 2) if a is not None and b is not None else None

    total = {"saved_pct": est, "bound_pct": bound, "dashboard_pct": pct["dash"],
             "reread_pts": step(pct["dash"], pct["reread"]), "tests_pts": step(pct["reread"], pct["tests"]),
             "redo_pts": step(pct["tests"], est), **pts, "relay_pts": relay_pts,
             "gross_pct": round(sum(pts.values()), 2),
             "requests": sum(d["requests"] for d in days), "checked_weak": t["checked_weak"],
             "failed_turns": t["failed_turns"], "weak_turns": sum(int((weak.get(d["date"]) or {}).get("weak") or 0)
                                                                   for d in days),
             "failure_rate_checked": t["failure_rate_checked"], "test_days": sum(d["test_day"] for d in days),
             "left_out_days": sum(d["left_out"] for d in days), **offload_step(days, base)}
    per = {r["date"]: r for r in ts["days"]}
    out_days = []
    for d in days:
        r = per.get(d["date"], {})
        out_days.append({"date": d["date"], "saved_pct": r.get("true_estimate_pct"),
                         "bound_pct": r.get("true_bound_pct"),
                         "dashboard_pct": _pct(d["dash_base_usd"], d["dash_actual_usd"], d["dash_relay_usd"]),
                         "requests": d["requests"], "test_day": d["test_day"], "left_out": d["left_out"]})
    return {"total": total, "days": out_days}


def offload_step(days, base_usd, path=None) -> dict:
    """The free-model offload step: points of the replay base, task count, tasks Claude kept. Counts and a percent
    only; fails open to zeros (no data/offload.db, a damaged one, offload.py missing)."""
    zero = {"offload_pts": 0.0, "offload_tasks": 0, "offload_checked": 0}
    try:
        path = Path(path or budget.data_dir() / "offload.db")
        if not path.exists():
            return zero
        import offload
        store = offload.Store(path)
        total = store.summary()
        seen = {d["date"] for d in days}
        usd = sum(float(r.get("saved_usd") or 0.0) for day, r in store.by_day().items() if day in seen)
        v = total.get("verdicts") or {}
        return {"offload_pts": round(100.0 * usd / base_usd, 2) if base_usd > 0 and usd > 0 else 0.0,
                "offload_tasks": int(total.get("done") or 0),
                "offload_checked": int(v.get("accepted") or 0) + int(v.get("fixed") or 0)}
    except Exception:
        return zero


def proof_summary(data: Path):
    try:
        got = json.loads((data / "proof_week.json").read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else None
    except (OSError, ValueError):
        return None


def compute(convs, dash_days, spend, base, hand, rule_skip, start, rows) -> dict:
    """The payload from already loaded conversations (the caller's copy is not changed)."""
    import daily_savings as DS
    import score
    reread, _ = DS.compute(copy.deepcopy(convs), spend, base, hand, start, full_reread=True)
    both = union_skip(hand, rule_skip)
    tests, _ = DS.compute(copy.deepcopy(convs), spend, base, both, start, full_reread=True)
    for d in tests:
        d["left_out"] = d["date"] in hand
        d["test_day"] = d["date"] in rule_skip
    return {"rows": day_rows(dash_days, reread, tests), "weak": score.weak_turns(rows),
            "accuracy": score.accuracy(rows)}


def payload(days, weak, accuracy, proof, base) -> dict:
    t = totals(days, weak)
    return {"generated_at": datetime.now(budget.IST).isoformat(timespec="seconds"), "version": VERSION,
            "base": {k: base[k] for k in ("main", "helpers", "window_k", "effort")},
            "total": t["total"], "days": t["days"], "store": days, "accuracy": accuracy, "proof": proof,
            "missing": {"redo": not t["total"]["checked_weak"], "accuracy": accuracy is None,
                        "proof": not (proof and proof.get("weeks")), "friends": True}}


def stored(out: Path) -> list:
    try:
        got = json.loads(out.read_text(encoding="utf-8")).get("store") or []
        return [d for d in got if isinstance(d, dict) and "date" in d and "requests" in d and "dash_base_usd" in d]
    except (OSError, ValueError, AttributeError):
        return []


def fresh_enough(out: Path, every_min: float, now: float) -> bool:
    try:
        return now - out.stat().st_mtime < every_min * 60
    except OSError:
        return False


def refresh(convs, dash_days, root=None, db=None, base=None, start=None, out=None, cfg=None, force=False,
            now=None) -> dict | None:
    """Called by daily_savings.run after it wrote its own file. Fails open: any error returns None and leaves the old
    true file as it was."""
    try:
        opts = settings(cfg)
        if opts.get("enabled") is not True:
            return None
        import daily_savings as DS
        import score
        data = budget.data_dir()
        out = Path(out or data / NAME)
        now = time.time() if now is None else now
        if not force and fresh_enough(out, float(opts.get("every_min") or EVERY_MIN), now):
            return None
        base = base or DS.BASE
        start = DS.start_time() if start is None else start
        try:
            rows = json.loads((data / "msg_stats.json").read_text(encoding="utf-8")).get("rows") or []
        except (OSError, ValueError, AttributeError):
            rows = []
        rule = score.test_flags(root, start)["skip"]
        got = compute(convs, dash_days, DS.relay_spend(db or budget.db_path(), start), base, DS.left_out(), rule,
                      start, rows)
        days = merge(stored(out), got["rows"])
        body = payload(days, got["weak"], got["accuracy"], proof_summary(data), base)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name("%s.%d.tmp" % (out.name, os.getpid()))
        tmp.write_text(json.dumps(body, indent=1), encoding="utf-8")
        os.replace(tmp, out)
        return body
    except Exception:
        return None


def main(argv=None) -> int:
    import daily_savings as DS
    data = budget.data_dir()
    try:
        dash = json.loads((data / "daily_savings.json").read_text(encoding="utf-8")).get("days") or []
    except (OSError, ValueError, AttributeError):
        print("No data/daily_savings.json yet: run daily_savings.py first.")
        return 1
    convs = DS.load()
    DS.mark_helper_types(convs, None, DS.BASE["haiku_helper_types"])
    got = refresh(convs, dash, force=True)
    if got is None:
        print('Off (config "true_savings": {"enabled": false}) or it failed.')
        return 1
    t = got["total"]
    print("true %s%% (bound %s%%) | dashboard %s%% - re-read %s - tests %s - redos %s | requests %d" % (
        t["saved_pct"], t["bound_pct"], t["dashboard_pct"], t["reread_pts"], t["tests_pts"], t["redo_pts"],
        t["requests"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
