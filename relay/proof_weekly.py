"""The weekly proof job (4 Dec 2026): proof.py run once a week on his PC. No API call; reads learning.db, writes only
data/proof_ledger.jsonl, data/proof_frozen/ and data/proof_week.json (numbers and dates only, for the True savings page).

    python proof_weekly.py           the weekly run (Schedule-WeeklyProof.ps1 starts it every Thursday)
    python proof_weekly.py --show    print the ledger's results and whether it is intact; changes nothing

Each run does two things, in this order:
  1. score   the ISO week that ended at least GRACE_DAYS ago and has a rule but no result yet: its sealed judged
             messages (proof.is_sealed, never trained on) are picked by the router frozen when that week's rule was
             written ("old") and by the router as it is now ("new"), offline (router v5 "lr", no Haiku call), and
             proof.weekly scores them once, with always-Sonnet and a same-cost Sonnet/Opus mix beside them.
  2. freeze  the router as it is now is copied to data/proof_frozen/<week>.json for the NEXT week, and that week's
             rule is written to the ledger with the copy's sha256 before any of its messages exist.
A week is scored once: proof.weekly returns the stored result for a week already scored, and a frozen file whose
sha256 is not the one in the rule is refused. There is no option to pick a week, re-score one or score without writing
the result, so it cannot be run again until it looks good.

Money: none of its own. The truth for each message is a judged label (judge.training_labels: the auto-judge, paid from
the judge's weekly money, rules 138 and 201, and his own ratings). After the judge's two paid weeks only his ratings add
labels, so later weeks may have few or no sealed messages; such a week is still closed with n 0.
Off: config "proof": {"enabled": false}: nothing is sealed (nightly_improve trains on every label) and this exits 0.
Owner only, like nightly_improve.py (not in the friend pack).
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import config_file  # noqa: E402
import proof  # noqa: E402

GRACE_DAYS = 2                 # late verdicts: a week is scored only when it ended at least this long ago
                               # (Monday 00:00 UTC + 9 days = Wednesday 05:30 India time, so the task runs on Thursday)
STEP = {"haiku": 0, "sonnet": 1, "opus": 2}
SUMMARY_NAME = "proof_week.json"
FROZEN_DIR = "proof_frozen"


def data_dir() -> Path:
    return Path(os.environ.get("RELAY_DATA_DIR") or ROOT / "data")


def week_start(week: str) -> datetime.datetime:
    """Monday 00:00 UTC of an ISO week "YYYY-Www"."""
    y, w = week.split("-W")
    return datetime.datetime.fromisocalendar(int(y), int(w), 1).replace(tzinfo=datetime.timezone.utc)


def next_week(now: float) -> str:
    return proof.week_of(now + 7 * 86400)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def freeze(now: float, weights: Path, folder: Path, ledger: Path) -> dict:
    """Copy the router for next week and write next week's rule (once per week: a second run keeps the first)."""
    week = next_week(now)
    for row in proof.read(ledger):
        if row.get("kind") == "rule" and row.get("week") == week:
            return row
    folder.mkdir(parents=True, exist_ok=True)
    copy = folder / f"{week}.json"
    tmp = copy.with_name(copy.name + ".tmp")
    shutil.copyfile(weights, tmp)
    os.replace(tmp, copy)
    return proof.register(week, _sha(copy), ledger, now=now)


def task_times(db_path: Path) -> dict:
    """{task id: time} from a throwaway copy of learning.db (a read-only open still makes -wal files beside it)."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        copy = Path(tmp) / "learning.db"
        shutil.copyfile(db_path, copy)
        wal = Path(str(db_path) + "-wal")
        if wal.is_file():
            shutil.copyfile(wal, str(copy) + "-wal")
        with contextlib.closing(sqlite3.connect(copy)) as con:
            return {int(i): float(t) for i, t in con.execute("SELECT id, ts FROM tasks WHERE ts IS NOT NULL")}


def picks(weights: dict, rows: list) -> list:
    """Router v5's offline pick ("lr") for each row, with these weights, as model steps."""
    import nightly_improve as NI
    import router_v5 as R5
    out = []
    with NI._using(weights):
        for r in rows:
            p = R5.pick(r["text"], {**r["ctx"], "risk": NI.RISK})
            out.append(STEP.get(p["model"], 2))
    return out


def due_week(now: float, ledger: Path) -> str | None:
    """The oldest week with a rule, no result, and an end at least GRACE_DAYS ago."""
    rows = proof.read(ledger)
    done = {r.get("week") for r in rows if r.get("kind") == "result"}
    for r in rows:
        week = r.get("week")
        if r.get("kind") != "rule" or week in done:
            continue
        end = week_start(week) + datetime.timedelta(days=7 + GRACE_DAYS)
        if now >= end.timestamp():
            return week
    return None


def score(week: str, labels: list, times: dict, folder: Path, weights: Path, ledger: Path, salt: str) -> dict:
    rule = next(r for r in proof.read(ledger) if r.get("kind") == "rule" and r.get("week") == week)
    frozen = folder / f"{week}.json"
    if not frozen.is_file() or _sha(frozen) != rule.get("weights_sha"):
        raise ValueError("the frozen router for this week is missing or not the one its rule names")
    lo, hi = week_start(week).timestamp(), (week_start(week) + datetime.timedelta(days=7)).timestamp()
    rows = [r for r in labels if r["ideal"] in STEP and proof.is_sealed(r["id"], salt)
            and lo <= times.get(int(r["id"]), -1.0) < hi and times[int(r["id"])] >= rule["at"]]
    old = picks(json.loads(frozen.read_text(encoding="utf-8")), rows)
    new = picks(json.loads(weights.read_text(encoding="utf-8")), rows)
    return proof.weekly(week, [{"id": r["id"], "ts": times[int(r["id"])], "truth": STEP[r["ideal"]], "old": o, "new": n}
                               for r, o, n in zip(rows, old, new)], ledger)


def summary(ledger: Path) -> dict:
    """Numbers, dates and true / false only, for true_savings.py and the page. Percent of the week's sealed messages."""
    ok, _ = proof.verify(ledger)
    results = [r for r in proof.read(ledger) if r.get("kind") == "result"]
    rules = [r for r in proof.read(ledger) if r.get("kind") == "rule"]
    out = {"intact": ok, "weeks": len(results), "rules": len(rules), "last": None, "trend": None,
           "next_week": week_start(rules[-1]["week"]).date().isoformat() if rules else None}
    if results:
        r = results[-1]
        n = r["n"]
        pct = (lambda v: round(100.0 * v / n, 1) if n else None)      # noqa: E731
        mix = r["same_cost_mix"]
        out["last"] = {"week": week_start(r["week"]).date().isoformat(), "n": n,
                       "right_pct": pct(r["this_week"]["right"]), "weak_pct": pct(r["this_week"]["weak"]),
                       "last_week_right_pct": pct(r["last_week"]["right"]),
                       "sonnet_right_pct": pct(r["always_sonnet"]["right"]),
                       "sonnet_weak_pct": pct(r["always_sonnet"]["weak"]),
                       "mix_right_pct": pct(mix["right"]), "mix_weak_pct": pct(mix["weak"]),
                       "low_pct": round(100 * r["right_rate_95"][0], 1) if n else None,
                       "high_pct": round(100 * r["right_rate_95"][1], 1) if n else None,
                       "cost_vs_sonnet_pct": (round(100.0 * r["this_week"]["net_cost"] / r["always_sonnet"]["net_cost"], 1)
                                              if r["always_sonnet"]["net_cost"] else None),
                       "better": r["verdict"] == "better", "worse": r["verdict"] == "worse",
                       "p_better": r["p_better"]}
        t = proof.trend(ledger)
        out["trend"] = {"weeks": t["weeks"], "messages": t["messages"], "wins": t["wins"], "losses": t["losses"],
                        "p_better": t["p_better"], "better_weeks": t["verdicts"].count("better"),
                        "worse_weeks": t["verdicts"].count("worse")}
    return out


def write_summary(data: Path, ledger: Path) -> dict:
    s = summary(ledger)
    out = data / SUMMARY_NAME
    tmp = out.with_name(f"{out.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(s, indent=1), encoding="utf-8")
    os.replace(tmp, out)
    return s


def run(now: float | None = None, data: Path | None = None, weights: Path | None = None) -> dict:
    now = time.time() if now is None else now
    data = data or data_dir()
    if weights is None:
        import router_v5 as R5
        weights = R5.WEIGHTS_PATH
    weights = Path(weights)
    ledger = data / proof.ledger_path().name
    folder = data / FROZEN_DIR
    ok, why = proof.verify(ledger)
    if not ok:
        return {"result": "ledger_broken", "why": why}
    done = []
    week = due_week(now, ledger)
    if week:
        import nightly_improve as NI
        labels = NI.read_labels(data / "learning.db", keep_sealed=True)
        times = task_times(data / "learning.db")
        salt = proof.salt(data / "proof_salt.txt")
        res = score(week, labels, times, folder, weights, ledger, salt)
        done.append({"scored": week, "n": res["n"], "verdict": res["verdict"]})
    rule = freeze(now, weights, folder, ledger)
    s = write_summary(data, ledger)
    return {"result": "ok", "done": done, "rule_for": rule["week"], "weeks": s["weeks"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The weekly proof: score last week's sealed messages once, freeze the "
                                             "router for next week.")
    ap.add_argument("--show", action="store_true", help="print the results and the ledger check; change nothing")
    a = ap.parse_args(argv)
    data = data_dir()
    if a.show:
        ledger = data / proof.ledger_path().name
        print(json.dumps(summary(ledger), indent=1))
        return 0
    if not proof.enabled(config_file.load(ROOT, strict=False)):
        print(json.dumps({"result": "off"}))
        return 0
    import pause
    if pause.is_paused(data_dir=data):
        print(json.dumps({"result": "paused"}))
        return 0
    try:
        row = run(data=data)
    except Exception as e:  # the type only: a message could carry text
        row = {"result": "error", "error": type(e).__name__}
        print(json.dumps(row))
        return 1
    print(json.dumps(row, indent=1))
    return 0 if row["result"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
