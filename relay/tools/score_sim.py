"""A made-up month with a known truth, to show the scoreboard (score.py) recovers it. Temp folders only; nothing of
his is read; no model call.

    python tools/score_sim.py [--days 30] [--checked 0.6] [--seed 5]

The month: one Code chat a day, about 12 turns. Each turn NEEDS a model (Haiku, Sonnet or Opus). Relay picks with
known mistakes (some picks too strong, some too weak); he runs the pick, or now and then one model cheaper. A turn on
a model weaker than it needed fails, and he redoes it on Opus. Two helpers a day do ordinary work; on three days a
test chat sends many judging helpers. Relay spends a little each day.

The truth, built from three folders of transcripts:
  real          everything that happened
  no_tests      real without the test chats' helpers on the test days      -> actual and Relay's spend
  default       no_tests without the failed cheaper turns (Opus would have done them in one go) -> the true base
  true saving = (default base - actual - relay) / default base, replayed by the same daily_savings code.
The scoreboard sees only the real folder and msg_stats-shaped rows, where a share `checked` of the turns has a
verdict. It must find the test days by its own rule, and land on the true saving and the true over and under picks.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import budget                    # noqa: E402
import daily_savings as DS       # noqa: E402
import msg_stats                 # noqa: E402
import score                     # noqa: E402

MODELS = ("haiku", "sonnet", "opus")
NEED_MIX = (0.25, 0.45, 0.30)
TEST_DAYS = (6, 13, 20)


def _ts(day0, day, hour, minute):
    return day0 + (day * 86400) + hour * 3600 + minute * 60


def _line(t, fam, ctx, out, n):
    return {"type": "assistant", "effort": "medium", "timestamp": datetime.fromtimestamp(t, timezone.utc).isoformat(),
            "message": {"id": "msg_%d" % n, "model": "claude-%s-5-5" % fam, "content": [{"type": "text", "text": "x"}],
                        "usage": {"input_tokens": 0, "cache_read_input_tokens": ctx, "output_tokens": out,
                                  "output_tokens_details": {"thinking_tokens": 100}}}}


def _user(t, text):
    return {"type": "user", "timestamp": datetime.fromtimestamp(t, timezone.utc).isoformat(),
            "message": {"role": "user", "content": text}}


def make_month(days=30, checked=0.6, seed=5, follow=0.75, over=0.2, under=0.08):
    """(world, rows, truth pairs): world = {name: list of (relative path, lines)} for real, no_tests and default."""
    rng = random.Random(seed)
    day0 = datetime(2026, 11, 29, 0, 0, tzinfo=budget.IST).timestamp()
    n = 0
    files = {"real": {}, "no_tests": {}, "default": {}}
    rows, pairs, spend = [], [], []

    def add(worlds, path, line):
        for w in worlds:
            files[w].setdefault(path, []).append(line)

    for d in range(days):
        sid = "chat%03d-0000-0000-0000-000000000000" % d
        main = "proj-a/%s.jsonl" % sid
        ctx, minute = 110_000, 0
        for k in range(12):
            need = rng.choices(MODELS, NEED_MIX)[0]
            r = rng.random()
            i = MODELS.index(need)
            if r < over and i < 2:
                pick = MODELS[i + 1]
            elif r < over + under and i > 0:
                pick = MODELS[i - 1]
            else:
                pick = need
            used = pick if rng.random() < follow or pick == "haiku" else MODELS[MODELS.index(pick) - 1]
            failed = MODELS.index(used) < MODELS.index(need)
            pairs.append((pick, need))
            t = _ts(day0, d, 10, minute)
            reqs = {}
            worlds = ("real", "no_tests") if failed else ("real", "no_tests", "default")
            add(worlds, main, _user(t, "make the change %d" % k))
            for s in range(3):
                n += 1
                line = _line(t + 20 * s, used, ctx, 900, n)
                add(worlds, main, line)
                reqs["msg_%d" % n] = line["message"]["usage"]
                ctx += 3000
            minute += 8
            used_cost = msg_stats.price(used, reqs)
            row = {"task": d * 100 + k, "ts": t, "pick": pick, "used": used, "used_cost": used_cost,
                   "pick_cost": msg_stats.price(pick, reqs), "verdict": "unknown"}
            if MODELS.index(pick) > MODELS.index(used) or pick == used == "opus":
                row["verdict"] = "right"                       # msg_stats: right by rule, no check
            look = rng.random() < checked
            if look:
                if pick == used:
                    row["verdict"] = "wrong" if failed else "right"
                elif MODELS.index(pick) > MODELS.index(used):
                    row["used_verdict"] = "bad" if failed else "good"
                else:
                    row["verdict"] = "wrong" if MODELS.index(pick) < MODELS.index(need) else "right"
            rows.append(row)
            if failed:                                         # his correction, then the redo on Opus
                t2 = _ts(day0, d, 10, minute)
                add(("real", "no_tests", "default"), main, _user(t2, "no, that is wrong, do it again"))
                for s in range(3):
                    n += 1
                    add(("real", "no_tests", "default"), main, _line(t2 + 20 * s, "opus", ctx, 900, n))
                    ctx += 3000
                minute += 8
                rows.append({"task": d * 100 + 50 + k, "ts": t2, "pick": "opus", "used": "opus", "verdict": "right",
                             "used_cost": 0.0, "pick_cost": 0.0})
                pairs.append(("opus", "opus"))
        for h in range(2):                                     # ordinary helpers
            path = "proj-a/%s/subagents/agent-w%d.jsonl" % (sid, h)
            add(("real", "no_tests", "default"), path, _user(_ts(day0, d, 11, h), "Find where the parser reads dates"))
            for s in range(4):
                n += 1
                add(("real", "no_tests", "default"), path, _line(_ts(day0, d, 11, h) + 10 * s, "sonnet",
                                                                 30_000 + 2000 * s, 600, n))
        if d in TEST_DAYS:                                     # a test chat full of judging helpers
            tsid = "test%03d-0000-0000-0000-000000000000" % d
            for h in range(12):
                path = "proj-b/%s/subagents/agent-j%d.jsonl" % (tsid, h)
                add(("real",), path, _user(_ts(day0, d, 15, h), "You are judging two blind answers. Score each "
                                                                 "reply from 1 to 10."))
                for s in range(4):
                    n += 1
                    add(("real",), path, _line(_ts(day0, d, 15, h) + 10 * s, "sonnet", 40_000 + 3000 * s, 800, n))
        spend.append((_ts(day0, d, 12, 0), 4.0 + rng.random()))
    return files, rows, pairs, spend


def _write(root, files):
    for rel, lines in files.items():
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("".join(json.dumps(x, separators=(",", ":")) + "\n" for x in lines), encoding="utf-8")


def _db(path, spend):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE IF NOT EXISTS api_spend (ts REAL, month TEXT, kind TEXT, usd REAL, inr REAL)")
    for t, inr in spend:
        con.execute("INSERT INTO api_spend VALUES (?,?,?,?,?)", (t, "2026-12", "classify", inr / 88.0, inr))
    con.commit()
    con.close()


def _replay(root, db):
    convs = DS.load(root)
    DS.mark_helper_types(convs, root, DS.BASE["haiku_helper_types"])
    rows, _ = DS.compute(convs, DS.relay_spend(db, DS.START), DS.BASE, {}, DS.START)
    return rows, convs


def run(days=30, checked=0.6, seed=5) -> dict:
    tmp = tempfile.mkdtemp(prefix="relay-score-sim-")
    try:
        files, rows, pairs, spend = make_month(days, checked, seed)
        db = os.path.join(tmp, "usage.db")
        _db(db, spend)
        out = {}
        for name in files:
            _write(os.path.join(tmp, name), files[name])
        real_days, convs = _replay(os.path.join(tmp, "real"), db)
        no_tests, _ = _replay(os.path.join(tmp, "no_tests"), db)
        default, _ = _replay(os.path.join(tmp, "default"), db)
        A = sum(d["actual_usd"] for d in no_tests)
        R = sum(d["relay_usd"] for d in no_tests)
        B = sum(d["base_usd"] for d in default)
        dash = DS.total_row(real_days)["saved_pct"]
        truth_true = round(100 * (B - A - R) / B, 2)
        root = os.path.join(tmp, "real")
        flags = score.test_flags(root, DS.START)
        auto, _ = DS.compute(DS.load(root), DS.relay_spend(db, DS.START), DS.BASE, flags["skip"], DS.START)
        got = score.build(real_days, rows, flags["days"], {}, auto)
        test_days = sorted(d for d, v in flags["days"].items() if v["flagged"])
        day0 = datetime(2026, 11, 29, tzinfo=budget.IST)
        want_days = sorted(datetime.fromtimestamp(day0.timestamp() + k * 86400, budget.IST).date().isoformat()
                           for k in TEST_DAYS if k < days)
        out = {"dashboard_pct": dash,
               "dashboard_without_tests_pct": DS.total_row(no_tests)["saved_pct"],
               "true_truth_pct": truth_true,
               "score_bound_pct": got["true"]["total"]["true_bound_pct"],
               "score_estimate_pct": got["true"]["total"]["true_estimate_pct"],
               "test_days_truth": want_days, "test_days_found": test_days,
               "accuracy_truth": score.truth_card(pairs),
               "accuracy_score": got["accuracy"]}
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--checked", type=float, nargs="+", default=[1.0, 0.6, 0.3])
    ap.add_argument("--seed", type=int, default=5)
    a = ap.parse_args(argv)
    for c in a.checked:
        r = run(a.days, c, a.seed)
        print("checked %3d%%: %s" % (round(100 * c), json.dumps(r)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
