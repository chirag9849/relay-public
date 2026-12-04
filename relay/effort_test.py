"""Measuring Opus at medium effort on simple kinds of work for one week (owner, 4 Dec 2026).

The owner switched router_v5.opus_floor to "medium" on 4 Dec 2026: Opus may run at medium effort on
simple kinds of work, and route_hook.opus_floor_for keeps high for hard kinds, high stakes, stuck, risk class, a named
model and serious medical messages. Rule 155 (accuracy before usage) is read as: this measurement can send it back to
high. This module changes nothing about a pick; it only records, so the 11 Dec check has numbers.

What it records
  * Every Opus pick whose kind opus_floor_for lets run at medium (the switched-on rule, asked with his own config):
    arm "medium" when Relay suggested Opus at medium, arm "high" when it still suggested high for the same simple kind
    (v5 chose high itself). Hard kinds are not recorded: they keep high under the rule.
  * Rows go to data/effort_test.jsonl (no message text): {"ts", "day", "arm", "task", "surface", "category", "words"},
    and {"redo": task, "arm"} when his next message in that chat, within 30 minutes, says it failed or asks again.
  * Outcome signals are read later from learning.db: his dislike or a bad rating (judge "user") and the auto-judge's
    review of the model that ran (judge "outcome": good or bad). tasks.effort shows the effort a chat turn really used;
    the Code tab does not report its effort, so those show as "unknown".
  * It starts with the first recorded turn and stops recording after `days` (7) calendar days, Indian time.

Switches: config "effort_test": {"enabled": true} turns the measuring on (missing = off; friends' packs carry no such
section). router_v5.opus_floor "high" undoes the change itself. Report with a verdict line: python
eval/effort_test_report.py (or python -m effort_test from relay/).
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import os
import re
import sqlite3
import time
from pathlib import Path

IST = _dt.timezone(_dt.timedelta(hours=5, minutes=30), "IST")
ROOT = Path(__file__).resolve().parent
STATE_FILE = "effort_test.json"
ROWS_FILE = "effort_test.jsonl"
DEFAULTS = {"enabled": False, "days": 7}
REDO_WINDOW_S = 30 * 60
SESSION_KEEP_S = 24 * 3600

# level.py's "risky": money, deleting or overwriting, security or credentials, publishing or sending, legal, medical.
# Used by haiku_helpers.py (with CAREFUL_RE) to keep risky or careful helper briefs off Haiku.
RISKY_RE = re.compile(
    r"\b(?:pay(?:ment|ments)?|invoice|bank|money|rupees?|rs\.?\s?\d|\$\s?\d|price|refund|tax|invest\w*|stocks?|trade|"
    r"delet\w*|remov(?:e|ing) (?:all|every)|drop (?:the )?table|truncate|overwrit\w*|wipe|rm -rf|force[- ]push|"
    r"reset --hard|migrat\w*|production|prod\b|deploy\w*|release|publish\w*|send (?:it|this|the|an?) |email|"
    r"secrets?|passwords?|credentials?|tokens?|api keys?|keys? (?:file|value)|auth\w*|permissions?|encrypt\w*|"
    r"legal|contract|lawyer|medical|doctor|dose|symptom\w*)\b", re.I)
# Words that ask for the best or a careful look (level 3, or effort he wants kept).
CAREFUL_RE = re.compile(r"\b(?:think (?:really |very )?(?:hard|carefully|deeply)|ultrathink|carefully|thorough(?:ly)?|"
                        r"deep dive|in depth|step by step|double.?check|as good as (?:you can|possible)|the best you can|"
                        r"make it (?:beautiful|stunning|gorgeous|perfect)|your very best|polish)\b", re.I)
# His next message says the turn failed or asks for it again.
REDO_RE = re.compile(r"\b(?:try again|redo|re-do|do it again|that'?s (?:wrong|not right|incorrect)|it'?s wrong|"
                     r"wrong again|revert (?:it|that|this)|undo (?:it|that|this)|did(?:n'?t| not) work|"
                     r"does(?:n'?t| not) work|not working|isn'?t working|(?:you )?broke|still (?:broken|failing|wrong))\b",
                     re.I)


# --------------------------------------------------------------------------- settings and dates

def settings(config: dict | None) -> dict:
    s = (config or {}).get("effort_test")
    out = dict(DEFAULTS)
    if isinstance(s, dict):
        out.update({k: s[k] for k in ("enabled", "days", "start") if k in s})
    return out


def ist_day(now: float) -> _dt.date:
    return _dt.datetime.fromtimestamp(now, IST).date()


def _dir(data_dir) -> Path:
    return Path(data_dir or os.environ.get("RELAY_DATA_DIR") or (ROOT / "data"))


def load_state(data_dir) -> dict:
    try:
        d = json.loads((_dir(data_dir) / STATE_FILE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(data_dir, state: dict) -> None:
    d = _dir(data_dir)
    try:
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / (STATE_FILE + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp, d / STATE_FILE)
    except OSError:
        pass


def _append(data_dir, row: dict) -> None:
    d = _dir(data_dir)
    try:
        d.mkdir(parents=True, exist_ok=True)
        with open(d / ROWS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + chr(10))
    except OSError:
        pass


def read_rows(data_dir) -> list:
    rows = []
    try:
        with open(_dir(data_dir) / ROWS_FILE, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict):
                    rows.append(r)
    except OSError:
        pass
    return rows


# --------------------------------------------------------------------------- which turns

def measured_arm(text: str, rec, options: dict, info: dict | None, config: dict | None = None,
                 floor_for=None) -> str | None:
    """"medium" or "high" for an Opus pick of a kind the switched-on rule lets run at medium, else None."""
    if rec != "opus":
        return None
    effort = ((options or {}).get("opus") or {}).get("effort")
    if effort not in ("medium", "high"):
        return None
    if floor_for is None:                   # route_hook passes its own opus_floor_for; else load it from hooks/
        import sys
        hooks = str(ROOT / "hooks")
        if hooks not in sys.path:
            sys.path.append(hooks)
        import route_hook
        floor_for = route_hook.opus_floor_for
    if floor_for(text, info or {}, config or {}) != "medium":
        return None                         # a hard kind, or the rule is off: high by the rule, not measured
    return effort


def apply(text: str, rec, options: dict, info: dict | None, config: dict | None, now: float | None = None,
          data_dir=None, floor_for=None) -> dict | None:
    """{"arm", "day", "start"} for a turn the week measures, else None. Changes nothing. Never raises."""
    try:
        s = settings(config)
        if not s.get("enabled"):
            return None
        arm = measured_arm(text, rec, options, info, config, floor_for)
        if not arm:
            return None
        now = time.time() if now is None else now
        today = ist_day(now)
        state = load_state(data_dir)
        start = s.get("start") or state.get("start")
        if not start:
            start = today.isoformat()
            state["start"] = start
            save_state(data_dir, state)
        day = (today - _dt.date.fromisoformat(str(start))).days
        if day < 0 or day >= int(s.get("days") or 7):
            if day >= int(s.get("days") or 7) and not state.get("ended"):
                state["ended"] = today.isoformat()
                save_state(data_dir, state)
            return None
        return {"arm": arm, "day": day, "start": str(start)}
    except Exception:
        return None


# --------------------------------------------------------------------------- what happened

def record(data_dir, test: dict | None, task, session, surface: str, category: str, text: str,
           now: float | None = None) -> None:
    """One row for a measured turn, and remember it per chat so his next message can count as a redo."""
    if not test:
        return
    now = time.time() if now is None else now
    row = {"ts": round(now, 1), "day": test.get("day"), "arm": test.get("arm"), "task": task,
           "surface": str(surface or "")[:20], "category": category, "words": len(str(text or "").split())}
    _append(data_dir, row)
    if session and test.get("arm") in ("medium", "high"):
        state = load_state(data_dir)
        last = {k: v for k, v in (state.get("last") or {}).items()
                if isinstance(v, dict) and now - float(v.get("ts") or 0) < SESSION_KEEP_S}
        last[str(session)[:80]] = {"task": task, "arm": test.get("arm"), "ts": now}
        state["last"] = last
        save_state(data_dir, state)


def note_message(data_dir, session, text: str, now: float | None = None) -> bool:
    """Call for every new message he sends, before record(): when the chat's last turn was in the test and this
    message, sent within 30 minutes, says it failed or asks for it again, a redo row is written. Returns True then."""
    try:
        if not session:
            return False
        state = load_state(data_dir)
        last = state.get("last") or {}
        prev = last.pop(str(session)[:80], None)
        if prev is None:
            return False
        now = time.time() if now is None else now
        state["last"] = last
        save_state(data_dir, state)
        import learning
        t = str(text or "")
        if now - float(prev.get("ts") or 0) <= REDO_WINDOW_S and (REDO_RE.search(t) or learning.looks_stuck(t)):
            _append(data_dir, {"ts": round(now, 1), "redo": prev.get("task"), "arm": prev.get("arm")})
            return True
        return False
    except Exception:
        return False


FAIL_USER = {"bad", "worst", "claude_better", "both_bad"}


def outcomes(data_dir, tasks: set) -> dict:
    """{task: {"dislike": bool, "judge_bad": bool, "judge_good": bool, "effort": str | None}} from learning.db."""
    out = {t: {"dislike": False, "judge_bad": False, "judge_good": False, "effort": None} for t in tasks}
    ids = [t for t in tasks if isinstance(t, int)]
    if not ids:
        return out
    db = _dir(data_dir) / "learning.db"
    if not db.exists():
        return out
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
        try:
            marks = ",".join("?" * len(ids))
            for task, judge, verdict, cand in con.execute(
                    f"SELECT task_id, judge, verdict, candidate FROM outcomes WHERE task_id IN ({marks})", ids):
                o = out.get(task)
                if o is None:
                    continue
                if judge == "user" and verdict in FAIL_USER:
                    o["dislike"] = True
                elif judge == "outcome" and (cand in (None, "", "opus")):
                    if verdict == "bad":
                        o["judge_bad"] = True
                    elif verdict == "good":
                        o["judge_good"] = True
            try:
                for task, effort in con.execute(f"SELECT id, effort FROM tasks WHERE id IN ({marks})", ids):
                    if task in out and effort:
                        out[task]["effort"] = effort
            except sqlite3.OperationalError:
                pass
        finally:
            con.close()
    except sqlite3.Error:
        pass
    return out


def summary(data_dir) -> dict:
    """Per arm: turns, failed turns (any of dislike, judge bad, redo), each signal, judged, and the efforts that ran."""
    rows = read_rows(data_dir)
    turns = [r for r in rows if r.get("arm") in ("medium", "high") and "task" in r and "redo" not in r]
    redo = {r.get("redo") for r in rows if "redo" in r}
    res = outcomes(data_dir, {r["task"] for r in turns if r.get("task") is not None})
    arms = {}
    for arm in ("medium", "high"):
        mine = [r for r in turns if r["arm"] == arm]
        a = {"turns": len(mine), "failed": 0, "dislike": 0, "judge_bad": 0, "redo": 0, "judged": 0, "judge_good": 0,
             "days": len({r.get("day") for r in mine}), "ran": {}}
        for r in mine:
            o = res.get(r.get("task")) or {}
            d, j, rd = bool(o.get("dislike")), bool(o.get("judge_bad")), r.get("task") in redo
            a["dislike"] += d
            a["judge_bad"] += j
            a["redo"] += rd
            a["judged"] += bool(o.get("judge_bad") or o.get("judge_good"))
            a["judge_good"] += bool(o.get("judge_good"))
            a["failed"] += bool(d or j or rd)
            e = o.get("effort") or "unknown"
            a["ran"][e] = a["ran"].get(e, 0) + 1
        a["fail_rate"] = round(a["failed"] / a["turns"], 3) if a["turns"] else None
        arms[arm] = a
    return arms


def clear_rise(medium: tuple, high: tuple) -> bool:
    """(turns, failed) per arm. A clear rise needs at least 10 medium turns with 3 or more failed and a medium failure
    rate at least 10 points over high's. With 10 or more high turns it must also pass a one-sided two-proportion z test
    at 5% (z >= 1.645); with fewer high turns the medium rate must be 30% or more."""
    nm, fm = medium
    nh, fh = high
    if nm < 10 or fm < 3:
        return False
    rm = fm / nm
    rh = fh / nh if nh else 0.0
    if rm - rh < 0.10:
        return False
    if nh >= 10:
        p = (fm + fh) / (nm + nh)
        se = math.sqrt(p * (1 - p) * (1 / nm + 1 / nh)) if 0 < p < 1 else 0
        return se > 0 and (rm - rh) / se >= 1.645
    return rm >= 0.30


def judge_bad_share(a: dict) -> float | None:
    return round(a["judge_bad"] / a["judged"], 3) if a["judged"] else None


def verdict(arms: dict) -> tuple[str, str]:
    """("keep medium" | "go back to high", the numbers behind it). Go back when the failures (dislike, judge bad,
    redo) show a clear rise over high-effort Opus turns of the same kinds (clear_rise), or when both arms have 5 or
    more judged turns and the judge's bad share is 10 points or more higher at medium. With fewer than 10 medium turns
    it says so and keeps medium for now."""
    m, h = arms["medium"], arms["high"]
    pct = (lambda f, n: f"{f}/{n} = {100 * f / n:.1f}%" if n else f"{f}/0")
    nums = (f"failed: medium {pct(m['failed'], m['turns'])}, high {pct(h['failed'], h['turns'])}; "
            f"judge bad: medium {pct(m['judge_bad'], m['judged'])}, high {pct(h['judge_bad'], h['judged'])}")
    if clear_rise((m["turns"], m["failed"]), (h["turns"], h["failed"])):
        return "go back to high", "clear rise in failures at medium; " + nums
    jm, jh = judge_bad_share(m), judge_bad_share(h)
    if m["judged"] >= 5 and h["judged"] >= 5 and jm - jh >= 0.10:
        return "go back to high", "the judge scored medium 10 points or more worse; " + nums
    if m["turns"] < 10:
        return "keep medium", f"only {m['turns']} medium turns, too few to judge: look again later; " + nums
    return "keep medium", "no clear rise in failures and no worse judge score at medium; " + nums


def report(data_dir=None, now: float | None = None, config: dict | None = None) -> str:
    now = time.time() if now is None else now
    state = load_state(data_dir)
    s = settings(config)
    floor = str((((config or {}).get("router_v5") or {}).get("opus_floor")) or "high")
    start = s.get("start") or state.get("start")
    lines = ["Opus at medium effort on simple kinds: one-week measurement",
             f"measuring enabled: {bool(s.get('enabled'))}; router_v5.opus_floor now: {floor}",
             f"start: {start or 'not started'}"]
    if start:
        day = (ist_day(now) - _dt.date.fromisoformat(str(start))).days
        lines.append(f"today is day {day + 1} of {int(s.get('days') or 7)}" if 0 <= day < int(s.get("days") or 7)
                     else "the week is over")
    arms = summary(data_dir)
    lines.append("arm     turns  failed  rate    dislike  judge_bad  judge_good  redo  days  effort that ran")
    for arm in ("medium", "high"):
        a = arms[arm]
        rate = "-" if a["fail_rate"] is None else f"{100 * a['fail_rate']:.1f}%"
        ran_s = ", ".join(f"{k} {v}" for k, v in sorted(a["ran"].items()))
        lines.append(f"{arm:<7} {a['turns']:>5}  {a['failed']:>6}  {rate:>6}  {a['dislike']:>7}  {a['judge_bad']:>9}  "
                     f"{a['judge_good']:>10}  {a['redo']:>4}  {a['days']:>4}  {ran_s}")
    lines.append("high = Opus turns of the same simple kinds that still ran at high (v5 chose high itself).")
    v, why = verdict(arms)
    lines.append(f"Verdict: {v} ({why})")
    if v == "go back to high":
        lines.append('To go back: set router_v5.opus_floor to "high" in config.json.')
    return "\n".join(lines)


if __name__ == "__main__":
    try:
        import config_file
        cfg = config_file.load(ROOT, strict=False)
    except Exception:
        cfg = {}
    print(report(None, config=cfg))
