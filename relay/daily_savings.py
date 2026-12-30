"""How much his setup with Relay saves against DEFAULT Claude Code, per IST day and in total.

    python daily_savings.py [--out PATH]

Read-only on the Claude Code transcripts; writes data/daily_savings.json (percentages, USD at model prices, request
counts and dates: no message text, paths or chat ids). It is a REPLAY ESTIMATE, not a bill: it assumes the default
setup would have taken the same steps, with the same words, tool results and visible output.

Method (the replay in savings_replay.py, which was copied from eval/levers_engine.sim):
  - every conversation (main thread or helper) is replayed whole, so its context builds across days; each request's
    cost goes to its own IST day, and only requests from START count. A request copied into a forked chat counts once.
  - "actual" and "base" are priced by the same replay, from the same records, so with nothing re-priced the
    difference is zero. Both add the compaction summary call, which the transcripts do not log, for every recorded
    compaction they keep.
  - base = BASE below. Four changes are added one after another, so their points sum to the gross saving: chat
    (main thread on BASE main), helpers (subagents on BASE helpers), window (compaction only at window_k), effort.
    Only cheaper models are moved up; anything dearer stays. A built-in helper that defaults to Haiku and ran on it
    stays on Haiku (its type comes from its .meta.json). The split depends on this order.
  - the Haiku-first test (4 Dec 2026; its code went on 29 Dec, past rows still count): a "RELAY CHECK" or "SONNET REDO" helper is dropped from the
    base (default Claude would not have run it) and keeps its real cost on Relay's side; the Haiku first pass counts
    once, as one helper on BASE helpers (mark_relay_helpers). The saving on such a task can be below zero.
  - window: a recorded compaction that fired below KEEP_FRACTION of the base window is one the default would not
    have made: it is undone (that request adds the median context growth instead) and the replay compacts at
    window_k. A recorded compaction at or above that size is kept.
  - relay: what Relay itself spent on the API that day (usage.db, api_spend; rupees at 88 per US$), taken off.

Effort is the weakest number. The thinking tokens of a request made at another effort are multiplied by
(mean thinking tokens per Opus request at the base effort) / (mean at its effort), measured on all his Opus requests
still on disk; with fewer than MIN_EFFORT_SAMPLES requests at either effort the factor is 1. It is badly
confounded: he picked each effort for different tasks, in different weeks, so the means differ by task as much as by
setting. Only output is changed: not the number of steps, tool use or quality. A request at a higher effort than the
base counts against the saving.

Claude Code deletes old transcripts, so a stored day is kept when a new run sees fewer requests for it, and the
total is the sum of the stored days. A kept day keeps the BASE and effort factors it was computed with.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent

import activation                # noqa: E402
import budget                    # noqa: E402
import savings_replay as SR      # noqa: E402

IST = budget.IST
START = datetime(2026, 11, 28, 3, 51, tzinfo=IST).timestamp()

# DEFAULT Claude Code, the thing his setup is compared with (official docs, 28 Nov 2026). The one exception is
# window_k: he set it to 750 (28 Nov); Claude Code's own default is about 967. haiku_helper_types are
# the built-in helpers that use Haiku by default (Explore does not): one that ran on Haiku stays there.
# keep_haiku_helpers leaves every Haiku helper on Haiku.
BASE = {"main": "opus", "helpers": "opus", "window_k": 750, "effort": "medium",
        "haiku_helper_types": ("web-fetch", "claude-code-guide"), "keep_haiku_helpers": False}

FACTORS = ("chat", "helpers", "window", "effort")      # the order they are added in
RANK = {"haiku": 0, "sonnet": 1, "opus": 2, "fable": 3}
INR_PER_USD = 88.0
KEEP_FRACTION = 0.8      # real compactions at his 300k window fired at 249k to 268k, 83% to 89% of it
MIN_EFFORT_SAMPLES = 100
WINDOW_NOW_K = 300       # used when settings.json does not say


# ------------------------------------------------------------------ load
def start_time():
    """START; on a friend PC (activation_policy.json is there) the moment Relay was activated, when that is later. If that
    moment cannot be found, infinity: nothing counts."""
    if not os.path.lexists(ROOT / activation.POLICY_NAME):
        return START
    at = activation.activated_at(ROOT, budget.data_dir())
    return max(START, at) if at else float("inf")


def load(root=None):
    """Every transcript still on disk, as the replay's conversations (Relay test and observer ones left out)."""
    return SR.clean(SR.parse_all(root))


def mark_helper_types(convs, root, types):
    """Sets r["_haiku_default"] on the requests of built-in helpers of `types`, read from their meta files.
    A helper without a meta file, or whose meta does not say, is treated like any other."""
    keys = set()
    for path in Path(root or SR.ROOT).glob("*/*/subagents/*.meta.json"):
        try:
            meta = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        transcript = path.with_name(path.name[:-len(".meta.json")] + ".jsonl")
        if meta.get("isBuiltIn") and meta.get("agentType") in types and transcript.exists():
            keys.update(_key(r) for c in SR.parse_file(str(transcript), True)[0] for r in c["rs"])
    for c in convs:
        for r in c["rs"]:
            r["_haiku_default"] = c["kind"] == "sub" and _key(r) in keys


HAIKU_FIRST_MATCH_S = 600   # a Haiku-first helper's first request comes this soon after the hook recorded it


def haiku_rows():
    """The ended Haiku-first test's records (haiku_helpers.jsonl: time, id, event, length; no brief text); [] when
    none."""
    rows = []
    try:
        with open(budget.data_dir() / "haiku_helpers.jsonl", encoding="utf-8") as f:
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


def mark_relay_helpers(convs, rows=None):
    """The Haiku-first test's helpers (owner, 4 Dec 2026), for the default-Claude replay:
      * c["_relay_extra"]: a "RELAY CHECK <id>:" or "SONNET REDO <id>:" helper. Default Claude would never have run it,
        so the base drops it; its real cost stays on Relay's side (the actual replay).
      * c["_haiku_first"]: the Haiku first pass. It stands for exactly one helper on the model default Claude would have
        used (BASE helpers), so the base prices it there once, even where Haiku helpers are otherwise left alone.
    A Haiku first pass is matched to the hook's "haiku" record by the brief's length and its first request's time."""
    rows = haiku_rows() if rows is None else rows
    starts = [(float(r.get("t") or 0), int(r.get("chars") or 0)) for r in rows if r.get("event") == "haiku"]
    used = set()
    for c in convs:
        c["_relay_extra"] = bool(c.get("kind") == "sub" and c.get("relay_tag"))
        c["_haiku_first"] = False
    for c in sorted(convs, key=lambda c: c["rs"][0]["t"] or 0):
        if c["kind"] != "sub" or c["_relay_extra"] or c["rs"][0]["fam"] != "haiku" or c["rs"][0]["t"] is None:
            continue
        t0, n = c["rs"][0]["t"], c.get("brief_chars")
        for i, (t, chars) in enumerate(starts):
            if i not in used and 0 <= t0 - t <= HAIKU_FIRST_MATCH_S and n is not None and abs(n - chars) <= 2:
                used.add(i)
                c["_haiku_first"] = True
                break


def _key(r):
    """What makes two recorded requests the same one (a fork's transcript copies its parent's history)."""
    return r["t"], r["model"], r["ctx"], r["out"], r["cr"]


def left_out():
    """{IST day: start of the chat id} whose helper runs are not counted that day (data/savings_left_out.json, owner only)."""
    try:
        got = json.loads((budget.data_dir() / "savings_left_out.json").read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in got.items() if v}
    except (OSError, ValueError, AttributeError):
        return {}


def mark_days(convs, skip=None, start=START):
    """Sets r["_day"]: the IST date a request's cost counts on; None before `start`, for a forked copy, or for a helper
    run in `skip` ({day: start of the chat id}: test runs he left out)."""
    skip = skip or {}
    seen = set()
    for c in convs:
        for r in c["rs"]:
            counts = r["t"] is not None and r["t"] >= start and _key(r) not in seen
            seen.add(_key(r))
            day = datetime.fromtimestamp(r["t"], IST).date().isoformat() if counts else None
            chat = skip.get(day)
            r["_day"] = None if chat and c["kind"] == "sub" and str(c.get("sid", "")).startswith(chat) else day


def effort_stats(convs):
    """{effort: (requests, mean thinking tokens)} over his Opus requests, forked copies counted once."""
    seen, got = set(), defaultdict(list)
    for c in convs:
        for r in c["rs"]:
            if r["fam"] == "opus" and r["effort"] and _key(r) not in seen:
                got[r["effort"]].append(r["think"])
            seen.add(_key(r))
    return {e: (len(v), statistics.mean(v)) for e, v in got.items()}


def effort_factors(stats, base_effort):
    """{effort: multiplier for its thinking tokens}; an effort with no entry keeps them (factor 1)."""
    n0, mean0 = stats.get(base_effort, (0, 0))
    if n0 < MIN_EFFORT_SAMPLES:
        return {}
    return {e: mean0 / mean for e, (n, mean) in stats.items()
            if e != base_effort and n >= MIN_EFFORT_SAMPLES and mean > 0}


# ------------------------------------------------------------------ replay
def reprice(c, on, base, factors, growth):
    """The conversation's requests with the factors in `on` set to the base."""
    window = base["window_k"] * 1000
    rs = []
    for i, r in enumerate(c["rs"]):
        r2 = dict(r)
        factor = "chat" if c["kind"] == "main" else "helpers"
        if factor in on:
            to = base["main" if factor == "chat" else "helpers"]
            kept = (factor == "helpers" and r["fam"] == "haiku" and not c.get("_haiku_first")
                    and (base["keep_haiku_helpers"] or r["_haiku_default"]))
            if RANK[r["fam"]] < RANK[to] and not kept:
                r2["fam"] = to
        if "effort" in on:
            r2["out"] = max(0.0, r["out"] + r["think"] * (factors.get(r["effort"], 1.0) - 1.0))
        if "window" in on and i and r["reset"] and c["rs"][i - 1]["ctx"] < KEEP_FRACTION * window:
            r2["reset"], r2["delta"] = False, growth
        rs.append(r2)
    out = {k: v for k, v in c.items() if k not in ("rs", "_turns")}
    out["rs"] = rs
    return out


def replay(convs, on, base, factors, growth, full_reread=False):
    """({day: US$}, compactions the replay itself made) with the factors in `on` set to the base. full_reread: see
    savings_replay.sim (true_savings.py only; the dashboard never sets it)."""
    days, made = defaultdict(float), 0
    window = base["window_k"] * 1000 if "window" in on else None

    def add(day, usd):
        if day:
            days[day] += usd

    for c in convs:
        SR.breathe()
        if "helpers" in on and c.get("_relay_extra"):
            continue          # a RELAY CHECK / SONNET REDO helper: not in the base, its cost stays on Relay's side
        c2 = reprice(c, on, base, factors, growth)
        made += SR.sim(c2, window, add, full_reread) if full_reread else SR.sim(c2, window, add)
        rs = c2["rs"]
        for i in range(1, len(rs)):
            r = rs[i]
            if r["reset"] and r["_day"]:      # the unlogged summary call, priced as the engine prices its own
                before = rs[i - 1]["ctx"]
                # a request with no time counts at the time of the one before it (none before it: as warm)
                prev_t = next((rs[k]["t"] for k in range(i - 1, -1, -1) if rs[k]["t"] is not None), r["t"])
                read = before if r["t"] - prev_t <= SR.COLD_S else min(SR.SHARED_PREFIX, before)
                p = SR.price(r["fam"], before)
                days[r["_day"]] += (read * p["read"] + (before - read) * p["in"] + SR.SUMMARY * p["out"]) / 1e6
    return days, made


# ------------------------------------------------------------------ rows
def relay_spend(db, start=START):
    """{IST day: US$ Relay itself spent on the API} from `start`."""
    if not os.path.exists(db):
        return {}
    con = sqlite3.connect(db, timeout=15)
    try:
        rows = con.execute("SELECT ts, inr FROM api_spend WHERE ts >= ?", (start,)).fetchall()
    except sqlite3.OperationalError as e:
        if "no such table" not in str(e):
            raise
        rows = []
    finally:
        con.close()
    out = defaultdict(float)
    for t, inr in rows:
        out[datetime.fromtimestamp(t, IST).date().isoformat()] += (inr or 0.0) / INR_PER_USD
    return out


def make_row(requests, base_usd, actual_usd, relay_usd, factor_usd):
    def pct(usd):
        return round(100 * usd / base_usd, 2) if base_usd else 0.0

    pts = {f + "_pts": pct(factor_usd[f]) for f in FACTORS}
    gross = round(sum(pts.values()), 2)
    relay = pct(relay_usd)
    return {"saved_pct": round(gross - relay, 2), "gross_pct": gross, **pts, "relay_pts": relay,
            "requests": requests, "base_usd": round(base_usd, 6), "actual_usd": round(actual_usd, 6),
            "relay_usd": round(relay_usd, 6)}


def day_row(date, requests, base_usd, actual_usd, relay_usd, factor_usd):
    row = make_row(requests, base_usd, actual_usd, relay_usd, factor_usd)
    row.update({f + "_usd": round(factor_usd[f], 6) for f in FACTORS})
    row["date"] = date
    return row


def total_row(days):
    def add(key):
        return sum(d[key] for d in days)

    return make_row(add("requests"), add("base_usd"), add("actual_usd"), add("relay_usd"),
                    {f: add(f + "_usd") for f in FACTORS})


def compute(convs, spend, base, skip=None, start=START, full_reread=False):
    """(day rows, details for the printed summary) for the requests from `start`. full_reread: true_savings.py only."""
    mark_days(convs, skip, start)
    if any("_relay_extra" not in c for c in convs):
        mark_relay_helpers(convs)
    stats = effort_stats(convs)
    factors = effort_factors(stats, base["effort"])
    grown = [r["delta"] for c in convs for i, r in enumerate(c["rs"]) if i and not r["reset"]]
    growth = statistics.median(grown) if grown else 0
    live = [c for c in convs if any(r["_day"] for r in c["rs"])]
    requests = defaultdict(int)
    for c in live:
        for r in c["rs"]:
            if r["_day"]:
                requests[r["_day"]] += 1
    steps, made = [], 0
    for n in range(len(FACTORS) + 1):            # actual, then one more factor each time
        days, ncomp = replay(live, FACTORS[:n], base, factors, growth, full_reread)
        steps.append(days)
        made = ncomp if n == len(FACTORS) else made
    rows = []
    for day in sorted(set(requests) | set(spend)):
        v = [s.get(day, 0.0) for s in steps]
        rows.append(day_row(day, requests.get(day, 0), v[-1], v[0], spend.get(day, 0.0),
                            {f: v[i + 1] - v[i] for i, f in enumerate(FACTORS)}))
    details = {"effort_stats": stats, "effort_factors": factors, "growth": growth, "live": live,
               "base_compactions": made, "conversations": len(live)}
    return rows, details


# ------------------------------------------------------------------ file
def merge(stored, fresh):
    """Fresh day rows, except that a stored day with more requests (transcripts since deleted) is kept. A day with runs
    left out never takes a row stored before they were."""
    days = {d["date"]: d for d in fresh}
    for d in stored:
        new = days.get(d["date"])
        if new and bool(new.get("left_out")) != bool(d.get("left_out")):
            continue
        if new is None or new["requests"] < d["requests"]:
            days[d["date"]] = d
    return [days[k] for k in sorted(days)]


def window_now():
    try:
        path = Path.home() / ".claude" / "settings.json"
        return int(json.loads(path.read_text(encoding="utf-8"))["autoCompactWindow"]) // 1000
    except (OSError, ValueError, KeyError, TypeError):
        return WINDOW_NOW_K


def stored_days(out: Path) -> list:
    """The day rows written before; a damaged file is set aside and the days are worked out again."""
    if not out.exists():
        return []
    try:
        days = json.loads(out.read_text(encoding="utf-8"))["days"]
        return [d for d in days if isinstance(d, dict) and "date" in d and "requests" in d]
    except (ValueError, KeyError, TypeError):
        out.replace(out.with_suffix(".damaged.json"))
        return []


def offload_savings(path=None):
    """Free offload (offload.py, 2 Dec 2026): tasks Claude sent to free models, kept apart from the replay figures.
    The replay prices Claude's own transcripts, which never held the offloaded answers, so adding this to saved_pct
    would not double count, but it is a different estimate (the output Claude did not write), so it stays its own
    block. None when offload never ran (no data/offload.db): the file is then exactly as before."""
    path = Path(path or budget.data_dir() / "offload.db")
    if not path.exists():
        return None
    try:
        import offload
        store = offload.Store(path)
        total = store.summary()
        if not total["done"]:
            return None
        return {"tasks": total["done"], "answer_tokens": total["answer_tokens"], "free_tokens": total["free_tokens"],
                "saved_usd": round(total["saved_usd"], 6), "saved_inr": total["saved_inr"],
                "verdicts": total.get("verdicts") or {}, "days": store.by_day()}
    except Exception:
        return None


def free_answer_savings(path=None):
    """Free answers on the chip (free_answer.py, rule 237): the Claude replies a free model wrote in their place, kept
    apart from the replay figures like offload's. saved_inr counts answers he copied and did not mark Not good;
    possible_inr every answer given. None when the button never offered anything (no data/free_answer.db): the file
    is then exactly as before."""
    path = Path(path or budget.data_dir() / "free_answer.db")
    try:
        import free_answer
        return free_answer.savings(path)
    except Exception:
        return None


FREE_ESTIMATE_NAME = "free_estimate.json"
SURFACE_RX = re.compile(r"^[a-z][a-z0-9_]{0,23}$")


def _num(v, lo=0.0, hi=1e9):
    return round(float(v), 4) if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi else None


def _by_surface(v, keys):
    """{surface: {key: number}} for the named keys only, surface names a short lowercase id, at most 8; numbers only."""
    out = {}
    for name, row in (v.items() if isinstance(v, dict) else []):
        if len(out) < 8 and isinstance(name, str) and SURFACE_RX.match(name) and isinstance(row, dict):
            out[name] = {k: _num(row.get(k)) for k in keys}
    return out


def _flat(v, hi):
    """{surface: number} with short lowercase surface ids, at most 8, numbers up to hi."""
    return {n: _num(x, 0, hi) for n, x in list((v or {}).items())[:8]
            if isinstance(v, dict) and isinstance(n, str) and SURFACE_RX.match(n) and _num(x, 0, hi) is not None}


def free_estimate_block(path=None):
    """The sample study's rough estimate (data/free_estimate.json, written by another helper): numbers and a date only,
    rebuilt from a whitelist, never text. None when the file is missing or has no estimate."""
    path = Path(path or budget.data_dir() / FREE_ESTIMATE_NAME)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    est = _num(raw.get("estimate_inr_after_haircut"))
    if est is None:
        return None
    gen = raw.get("generated_at")
    return {"generated_at": gen if isinstance(gen, str) and len(gen) <= 40 else None,
            "samples": _flat(raw.get("samples"), 10**7), "free_share": _flat(raw.get("free_share"), 1),
            "part_share": _flat(raw.get("part_share"), 1),
            "pass_rate": _num(raw.get("pass_rate"), 0, 1),
            "monthly_inr_avoidable": _num(raw.get("monthly_inr_avoidable")),
            "haircut": _num(raw.get("haircut"), 0, 1),
            "estimate_pct_after_haircut": _num(raw.get("estimate_pct_after_haircut"), 0, 100),
            "estimate_inr_after_haircut": est,
            "basis": raw.get("basis") if raw.get("basis") in ("sample", "measured") else "sample"}


def free_brain_block(days=30):
    """free_brain.summary(days) when that module exists (guarded import: it is built on another branch). Numbers only:
    counts by surface and verdict and the rupees saved. None when absent, all zero or failing; offload pieces only
    while offload is on, so the file keeps its old shape with nothing switched on."""
    try:
        import free_brain
        raw = free_brain.summary(days, offload=offload_on())
    except Exception:
        return None
    if not isinstance(raw, dict):
        return None
    ver = ("good", "fixed", "bad", "accepted", "rejected", "asked", "answered")
    out = {"days": _num(raw.get("days", days), 0, 3650), "saved_inr": _num(raw.get("saved_inr")),
           "by_surface": _by_surface(raw.get("by_surface"), ("asked", "answered", "saved_inr") + ver),
           "verdicts": {k: _num((raw.get("verdicts") or {}).get(k)) for k in ver} if isinstance(raw.get("verdicts"), dict) else {}}
    if not (out["saved_inr"] or any(x for row in out["by_surface"].values() for x in row.values())
            or any(out["verdicts"].values())):
        return None
    return out


def offload_on() -> bool:
    """True only while free offload is switched on (offload.enabled). Off, or offload.py missing: False."""
    try:
        import offload
        return offload.enabled()
    except Exception:
        return False


def score_on() -> bool:
    """True only while config "score": {"enabled": true} (score.py, sprint 2 Dec 2026). Off, missing or unreadable:
    False, and the file is exactly as before."""
    try:
        import config_file
        import score
        return score.enabled(config_file.load(ROOT))
    except Exception:
        return False


def score_block(days, convs, root, db, start, base=None):
    """The honest scoreboard under its own key; None on any failure (fails open: the rest of the file is written)."""
    try:
        import copy
        import score
        try:
            rows = json.loads((budget.data_dir() / "msg_stats.json").read_text(encoding="utf-8")).get("rows") or []
        except (OSError, ValueError, AttributeError):
            rows = []
        got = score.test_flags(root, start)
        auto, _ = compute(copy.deepcopy(convs), relay_spend(db or budget.db_path(), start), base or BASE, got["skip"], start)
        for d in auto:
            if d["date"] in got["skip"]:
                d["left_out"] = True
        return score.build(days, rows, got["days"], left_out(), auto)
    except Exception:
        return None


def run(root=None, db=None, out=None, base=None, window_now_k=None, details=None):
    """Replays, merges with the stored days, writes the file atomically and returns what it wrote."""
    out = Path(out or budget.data_dir() / "daily_savings.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    with SR.remember(out.with_name(SR.CACHE_NAME)):
        return _run(root, db, out, base or BASE, window_now_k, details)


def _run(root, db, out, base, window_now_k, details):
    stored = stored_days(out)
    convs = load(root)
    mark_helper_types(convs, root, base["haiku_helper_types"])
    skip = left_out()
    start = start_time()
    fresh, info = compute(convs, relay_spend(db or budget.db_path(), start), base, skip, start)
    for d in fresh:
        if d["date"] in skip:
            d["left_out"] = True
    if details is not None:
        details.update(info)
    days = merge(stored, fresh)
    payload = {"generated_at": datetime.now(IST).isoformat(timespec="seconds"),
               "base": {k: base[k] for k in ("main", "helpers", "window_k", "effort")},
               "window_now_k": window_now() if window_now_k is None else window_now_k,
               "total": total_row(days), "days": days}
    off = offload_savings() if offload_on() else None   # the file keeps its old shape while offload is off
    if off:
        payload["offload"] = off
    fa = free_answer_savings()                           # rule 237: only once the Free answer button was used
    if fa:
        payload["free_answer"] = fa
    fe = free_estimate_block()                           # rough estimate from the sample study, labelled as one
    if fe:
        payload["free_estimate"] = fe
    fb = free_brain_block(30)
    if fb:
        payload["free_brain"] = fb
    sc = score_block(days, convs, root, db, start, base) if score_on() else None   # sprint: only with "score" on
    if sc:
        payload["score"] = sc
    tmp = out.with_name("%s.%d.tmp" % (out.name, os.getpid()))
    tmp.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    os.replace(tmp, out)
    try:                       # true savings (4 Dec 2026): its own file, after this one; off = config true_savings
        import true_savings
        true_savings.refresh(convs, fresh, root, db, base, start, out=out.with_name(true_savings.NAME))
    except Exception:
        pass
    try:                       # what claude-mem costs (counts only), his PC only; never changes the savings file
        if not os.path.lexists(ROOT / activation.POLICY_NAME):
            import plugin_effects
            plugin_effects.write(out.with_name(plugin_effects.NAME), projects_dir=root)
    except Exception:
        pass
    return payload


def summary(row, name):
    return ("%-10s saved %6.2f%% | gross %6.2f = chat %6.2f, helpers %6.2f, window %6.2f, effort %6.2f | relay %5.2f"
            " | requests %d | base $%.2f, actual $%.2f, relay $%.2f" % (
                name, row["saved_pct"], row["gross_pct"], row["chat_pts"], row["helpers_pts"], row["window_pts"],
                row["effort_pts"], row["relay_pts"], row["requests"], row["base_usd"], row["actual_usd"],
                row["relay_usd"]))


def low_priority():
    """Windows background mode for this thread (processor, disk and memory come after everything else; thread, not
    process: the process kind caps memory and makes a large run swap). Elsewhere: nice 10."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32")
            k.GetCurrentThread.restype = wintypes.HANDLE
            k.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
            k.SetThreadPriority(k.GetCurrentThread(), 0x00010000)       # THREAD_MODE_BACKGROUND_BEGIN
        else:
            os.nice(10)
    except (OSError, AttributeError):
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="Saving of this setup against default Claude Code (replay estimate).")
    ap.add_argument("--out", help="where to write (default: data/daily_savings.json)")
    ap.add_argument("--light", action="store_true", help="slow and at the lowest priority (Relay's own background run)")
    args = ap.parse_args(argv)
    if args.light:
        SR.LIGHT = True
        low_priority()
    res = run(out=args.out)
    print("Default Claude = %s; compaction window now %dk. Replay estimate at model prices." % (res["base"], res["window_now_k"]))
    print(summary(res["total"], "TOTAL"))
    for d in res["days"]:
        print(summary(d, d["date"]))


if __name__ == "__main__":
    main()
