"""The honest scoreboard (sprint, 2 Dec 2026). Read-only; nothing is sent anywhere and no model is called.

    python score.py            plain text, numbers only (the same as `relay score`)
    python score.py --json     the same as data

It sits next to the dashboard saving (daily_savings.py) and replaces nothing. Three things it adds:

1. A true saving. The dashboard replays the day against default Claude Code (Opus). A turn that ran on a cheaper
   model and failed is counted there as a saving twice over: its own base is priced at Opus, and the redo that
   followed is priced at Opus too. With Opus from the start the failed turn would not have happened, so its Opus
   price is taken out of the base:
       true = (base - failed_opus_usd - actual - relay) / (base - failed_opus_usd)
   "bound" counts only the failures a check found. "estimate" adds the unchecked cheaper turns at the failure rate
   of the checked ones. Checks pick turns with hints of trouble first, so that rate (and the estimate) leans high.
2. An accuracy that always-Opus cannot game: over_pick (a cheaper model was shown to be enough), under_pick (the pick
   was judged too weak: the judge counts his next message correcting it, a redo), next to strong_enough (today's
   figure), and how many "right" picks were really checked against right by rule alone (picker_stats.live_card).
3. Test days, by one automatic rule: a helper is a test helper when its brief or description names a test (TEST_RE);
   a chat is a test chat when test helpers are at least HALF of its helper cost; a day is flagged when test chats'
   helpers are at least HALF of that day's helper cost. The true figure leaves out the test chats' helpers on flagged
   days only, and every flag is listed. data/savings_left_out.json (his hand list) is shown next to it, unchanged.

daily_savings.py writes this under a new "score" key only while config "score": {"enabled": true}; off, its file is
exactly as before. Every step fails open: a missing or damaged input gives None for that part, never an error.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import budget

IST = budget.IST
RANK = {"haiku": 0, "sonnet": 1, "opus": 2}
# What the same tokens cost on Opus against the model that ran (turn_cost.PRICES). Sonnet is exactly half of Opus at
# every price. Haiku above 100k tokens of context (where his Code turns are) is a quarter of Opus for cache reads and an
# eighth for the rest; below 100k far less. 4, the smallest of these, keeps the cut (and so the bound) on the low side.
OPUS_TIMES = {"sonnet": 2.0, "haiku": 4.0}
SHARE = 0.5
TEST_RE = re.compile(r"\[relay-test\]|\bjudg(?:e|es|ed|ing)\b|\bgrad(?:e|er|es|ing)\b|\bscor(?:e|es|ing)\b.*\b(?:answer|"
                     r"reply|replies|response|turn)s?\b|\bblind\b|\btest[ -]?(?:set|arm|run|case)s?\b|\bbenchmark",
                     re.I | re.S)
TEXT_CAP = 4000


def enabled(cfg) -> bool:
    try:
        return (cfg.get("score") or {}).get("enabled") is True
    except AttributeError:
        return False


def _day(ts) -> str | None:
    try:
        return datetime.fromtimestamp(float(ts), IST).date().isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


# --------------------------------------------------------------------------------------------- 1. failed cheap turns
def opus_equivalent(row) -> float:
    """US$ the turn's own tokens would have cost on Opus. 0 when it cannot be said."""
    try:
        if row.get("pick") == "opus" and row.get("pick_cost") is not None:
            return max(0.0, float(row["pick_cost"]))
        return max(0.0, float(row.get("used_cost") or 0) * OPUS_TIMES[row.get("used")])
    except (KeyError, TypeError, ValueError):
        return 0.0


def weak_turns(rows) -> dict:
    """{day: counts and US$} of Code turns that ran on Haiku or Sonnet. A turn failed when the check of the pick that
    ran said wrong, or the check of the model that ran said bad."""
    out = defaultdict(lambda: dict.fromkeys(("weak", "checked", "failed", "failed_opus_usd", "unchecked_opus_usd"), 0))
    for r in rows or ():
        if not isinstance(r, dict) or r.get("surface") or r.get("used") not in OPUS_TIMES:
            continue
        day = _day(r.get("ts"))
        if not day:
            continue
        d = out[day]
        d["weak"] += 1
        eq = opus_equivalent(r)
        failed = (r.get("verdict") == "wrong" and r.get("pick") == r.get("used")) or r.get("used_verdict") == "bad"
        checked = failed or r.get("used_verdict") == "good" or (r.get("pick") == r.get("used")
                                                                  and r.get("verdict") == "right")
        if failed:
            d["failed"] += 1
            d["failed_opus_usd"] += eq
        if checked:
            d["checked"] += 1
        else:
            d["unchecked_opus_usd"] += eq
    return dict(out)


def true_saving(days, weak, rate=None) -> dict:
    """Per day and in total: dashboard saved_pct, true bound and true estimate. days: daily_savings rows."""
    tot_checked = sum(w["checked"] for w in weak.values())
    tot_failed = sum(w["failed"] for w in weak.values())
    rate = (tot_failed / tot_checked if tot_checked else 0.0) if rate is None else rate
    rows, sums = [], defaultdict(float)
    for d in days or ():
        w = weak.get(d.get("date"), {})
        base, actual, relay = float(d["base_usd"]), float(d["actual_usd"]), float(d.get("relay_usd") or 0)
        bound_cut = float(w.get("failed_opus_usd") or 0)
        est_cut = bound_cut + rate * float(w.get("unchecked_opus_usd") or 0)
        row = {"date": d.get("date"), "dashboard_pct": d.get("saved_pct"),
               "true_bound_pct": _pct(base - bound_cut, actual, relay),
               "true_estimate_pct": _pct(base - est_cut, actual, relay),
               "failed_turns": int(w.get("failed") or 0), "weak_turns": int(w.get("weak") or 0),
               "checked_weak": int(w.get("checked") or 0), "failed_opus_usd": round(bound_cut, 6)}
        if d.get("left_out"):
            row["left_out"] = True
        rows.append(row)
        for k, v in (("base", base), ("actual", actual), ("relay", relay), ("bound", bound_cut), ("est", est_cut)):
            sums[k] += v
    total = {"dashboard_pct": _pct(sums["base"], sums["actual"], sums["relay"]),
             "true_bound_pct": _pct(sums["base"] - sums["bound"], sums["actual"], sums["relay"]),
             "true_estimate_pct": _pct(sums["base"] - sums["est"], sums["actual"], sums["relay"]),
             "failure_rate_checked": round(100 * rate, 1), "failed_turns": tot_failed, "checked_weak": tot_checked}
    return {"total": total, "days": rows}


def _pct(base, actual, relay):
    return round(100.0 * (base - actual - relay) / base, 2) if base > 0 else None


# --------------------------------------------------------------------------------------------- 2. honest accuracy
def accuracy(rows) -> dict | None:
    """Code rows only (the Chat tab has no model that ran). Shares in percent of the rows with a pick and a model."""
    try:
        import picker_stats
        code = [r for r in rows or () if isinstance(r, dict) and not r.get("surface")]
        card = picker_stats.live_card(code)
        n = card["n"]
        if not n:
            return None
        rule = card["unchecked_rule"]
        right = card["checked_right"] + card["stronger_needed"] + rule
        enough = n - card["too_weak"] - card["unchecked"]
        judged = n - card["unchecked"]
        pct = lambda v, base: round(100.0 * v / base, 1) if base else None      # noqa: E731
        # Over-picks are seen only where he ran a cheaper model than the pick. The share of those where it was enough
        # (q) stands for every pick above Haiku: always-Opus scores badly on it as soon as a cheaper run is ever good.
        ran_cheaper = card["too_strong_shown"] + card["stronger_needed"]
        q = card["too_strong_shown"] / ran_cheaper if ran_cheaper else None
        above = sum(1 for r in code if r.get("pick") in ("sonnet", "opus") and r.get("used") in RANK
                    and r.get("verdict") not in ("unknown", "pending", "pick unknown", None)) if q is not None else 0
        return {"rows": n, "judged": judged,
                "strong_enough": pct(enough, judged),
                "over_pick": pct(q * above, judged) if q is not None else None,
                "over_pick_shown": pct(card["too_strong_shown"], judged), "ran_cheaper": ran_cheaper,
                "under_pick": pct(card["too_weak"], judged),
                "right_checked": card["checked_right"] + card["stronger_needed"], "right_by_rule": rule,
                "right_total": right, "checked_accuracy": card["checked_accuracy"],
                "needless_usd": card["needless_usd"]}
    except Exception:
        return None


def truth_card(pairs) -> dict:
    """The same shares from (pick, needed) pairs where the truth is known (the made-up month). Over and under in
    percent of all pairs."""
    n = over = under = 0
    for pick, need in pairs:
        if pick in RANK and need in RANK:
            n += 1
            over += RANK[pick] > RANK[need]
            under += RANK[pick] < RANK[need]
    pct = lambda v: round(100.0 * v / n, 1) if n else None      # noqa: E731
    return {"rows": n, "over_pick": pct(over), "under_pick": pct(under), "strong_enough": pct(n - under)}


# --------------------------------------------------------------------------------------------- 3. test days
def _brief(path) -> str:
    """The first user message of a helper file (its brief) plus its meta description, at most TEXT_CAP characters.
    Only searched for test words, never kept."""
    text = ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"type":"user"' not in line:
                    continue
                c = (json.loads(line).get("message") or {}).get("content")
                if isinstance(c, list):
                    c = " ".join(str(p.get("text") or "") for p in c if isinstance(p, dict))
                text = str(c or "")[:TEXT_CAP]
                break
    except (OSError, ValueError, AttributeError):
        pass
    try:
        meta = json.loads(Path(path[:-len(".jsonl")] + ".meta.json").read_text(encoding="utf-8"))
        text += " " + str(meta.get("description") or "")[:500]
    except (OSError, ValueError, AttributeError):
        pass
    return text


def test_flags(root=None, start=None) -> dict:
    """{"days": {day: {helper_usd, test_usd, share, flagged, chats}}, "skip": {flagged day: tuple of test chat ids}}.
    Helper cost is the Opus price of its requests (the base), from the request records only."""
    import savings_replay as SR
    root = str(root or SR.ROOT)
    start = float(start if start is not None else 0)
    per_chat = defaultdict(lambda: [0.0, 0.0])              # sid -> [test helper usd, all helper usd]
    per_day_chat = defaultdict(lambda: defaultdict(float))  # day -> sid -> helper usd
    per_day = defaultdict(float)
    parts = SR.EXCLUDED_PROJECT_PARTS + SR.load_filters()[0]
    for path in sorted(glob.glob(os.path.join(root, "*", "*", "subagents", "*.jsonl"))):
        if any(x in path for x in parts):
            continue
        sid = os.path.basename(os.path.dirname(os.path.dirname(path)))
        try:
            convs = SR.parse_file(path, True)[0]
        except (OSError, ValueError):
            continue
        is_test = bool(TEST_RE.search(_brief(path)))
        for c in convs:
            for r in c["rs"]:
                if r["t"] is None or r["t"] < start:
                    continue
                p = SR.price("opus", r["ctx"])
                usd = (r["ctx"] * p["read"] + r["out"] * p["out"]) / 1e6
                day = _day(r["t"])
                per_chat[sid][1] += usd
                per_chat[sid][0] += usd if is_test else 0.0
                per_day_chat[day][sid] += usd
                per_day[day] += usd
    tests = {sid for sid, (t, a) in per_chat.items() if a > 0 and t / a >= SHARE}
    days, skip = {}, {}
    for day in sorted(per_day):
        test_usd = sum(v for sid, v in per_day_chat[day].items() if sid in tests)
        share = test_usd / per_day[day] if per_day[day] else 0.0
        chats = sorted(sid for sid in per_day_chat[day] if sid in tests)
        flagged = share >= SHARE
        days[day] = {"helper_usd": round(per_day[day], 4), "test_usd": round(test_usd, 4),
                     "share": round(100 * share, 1), "flagged": flagged, "chats": [c[:8] for c in chats]}
        if flagged:
            skip[day] = tuple(chats)
    return {"days": days, "skip": skip}


def compare_hand(flags, hand) -> list:
    """Each day his hand list or the rule names: hand, rule, and whether the rule names his chat on a day both name."""
    out = []
    for day in sorted(set(hand) | {d for d, v in flags.items() if v.get("flagged")}):
        auto = flags.get(day, {})
        rule = bool(auto.get("flagged"))
        chat = str(hand.get(day, ""))[:8]
        agree = day in hand and rule and any(chat and (c.startswith(chat) or chat.startswith(c))
                                             for c in auto.get("chats", ()))
        out.append({"date": day, "hand": day in hand, "rule": rule, "agree": bool(agree)})
    return out


# --------------------------------------------------------------------------------------------- together
def build(days, rows, flags=None, hand=None, auto_days=None) -> dict:
    """The score block. days: the dashboard's day rows; rows: msg_stats rows; flags: test_flags()["days"]; auto_days:
    day rows replayed with the rule's test days left out (None: the dashboard's own rows are used)."""
    weak = weak_turns(rows)
    out = {"version": 1, "true": None, "accuracy": None, "test_days": None}
    try:
        use = list(days or ())
        if auto_days is not None:
            have = {d["date"]: d for d in auto_days}
            use = [have.get(d["date"], d) for d in use] + [d for d in auto_days
                                                            if d["date"] not in {x["date"] for x in use}]
            use.sort(key=lambda d: d["date"])
        out["true"] = true_saving(use, weak)
        out["true"]["days_source"] = "rule" if auto_days is not None else "dashboard"
    except Exception:
        out["true"] = None
    out["accuracy"] = accuracy(rows)
    if flags is not None:
        out["test_days"] = {"rule": "a day is flagged when chats whose helpers are mostly test helpers make up at least "
                                    "half of that day's helper cost",
                            "days": flags, "hand_list": compare_hand(flags, hand or {})}
    return out


def live(data_dir=None, root=None, db=None, replay=True) -> dict:
    """The score from his own files: data/daily_savings.json, data/msg_stats.json, the transcripts. Read-only."""
    import daily_savings as DS
    data = Path(data_dir or budget.data_dir())
    try:
        dash = json.loads((data / "daily_savings.json").read_text(encoding="utf-8"))
        days = dash.get("days") or []
    except (OSError, ValueError, AttributeError):
        days = []
    try:
        rows = json.loads((data / "msg_stats.json").read_text(encoding="utf-8")).get("rows") or []
    except (OSError, ValueError, AttributeError):
        rows = []
    flags = auto = None
    hand = {}
    if replay:
        try:
            start = DS.start_time()
            got = test_flags(root, start)
            flags = got["days"]
            hand = DS.left_out()
            convs = DS.load(root)
            DS.mark_helper_types(convs, root, DS.BASE["haiku_helper_types"])
            auto, _ = DS.compute(convs, DS.relay_spend(db or budget.db_path(), start), DS.BASE, got["skip"], start)
            for d in auto:
                if d["date"] in got["skip"]:
                    d["left_out"] = True
        except Exception:
            auto = None
    return build(days, rows, flags, hand, auto)


def text(score) -> str:
    """Plain text, numbers only."""
    lines = ["Relay score (replaces nothing; the dashboard figure is shown beside it)"]
    t = (score or {}).get("true")
    if t:
        tot = t["total"]
        lines.append("Saving, all days: dashboard %s%% | true, checked failures only %s%% | true, estimate %s%%" % (
            tot["dashboard_pct"], tot["true_bound_pct"], tot["true_estimate_pct"]))
        lines.append("Cheaper turns checked %d, failed %d (rate %s%%; checks favour turns with signs of trouble)" % (
            tot["checked_weak"], tot["failed_turns"], tot["failure_rate_checked"]))
        for d in t["days"]:
            lines.append("  %s  dashboard %6s  bound %6s  estimate %6s  failed %d/%d%s" % (
                d["date"], d["dashboard_pct"], d["true_bound_pct"], d["true_estimate_pct"], d["failed_turns"],
                d["checked_weak"], "  (test runs left out)" if d.get("left_out") else ""))
    else:
        lines.append("Saving: no dashboard days yet")
    a = (score or {}).get("accuracy")
    if a:
        lines.append("Picks judged %d of %d: strong enough %s%% | over-pick %s%% | under-pick %s%%" % (
            a["judged"], a["rows"], a["strong_enough"], a["over_pick"], a["under_pick"]))
        lines.append("Right picks: %d checked, %d right by rule alone (no check)" % (a["right_checked"],
                                                                                    a["right_by_rule"]))
    else:
        lines.append("Accuracy: no judged Code messages yet")
    td = (score or {}).get("test_days")
    if td:
        flagged = [d for d, v in td["days"].items() if v["flagged"]]
        lines.append("Test days by the rule: %s" % (", ".join(flagged) or "none"))
        for h in td["hand_list"]:
            lines.append("  %s  hand list %s, rule %s%s" % (h["date"], "yes" if h["hand"] else "no",
                                                            "yes" if h["rule"] else "no",
                                                            ", same chat" if h["agree"] else ""))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The honest scoreboard: true saving, over and under picks, test days.")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-replay", action="store_true", help="skip the transcript replay (faster; no test-day rule)")
    args = ap.parse_args(argv)
    s = live(replay=not args.no_replay)
    print(json.dumps(s, indent=1) if args.json else text(s))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
