"""How each picker (picker.py: 7p, 10p, 17p) does on this PC's real first messages. Counts only, no text, no API call.

counts(data_dir) reads v5_routes.jsonl (first messages that name their picker), msg_stats.json (the model that
answered and the verdict on the pick), the dislikes in learning.db and what the calls cost (budget's api_spend).
shared_learning sends the same numbers with its snapshot, so the owner can compare pickers over every PC.

  n messages · asked Opus was asked · failed it gave no usable answer in time · haiku, sonnet, opus picks
  weaker, same, stronger the model that answered, against the pick · disliked "I didn't like it" on that message
  right, wrong the checked picks · paise what the picker's answered calls cost, drafts too (7p: some follow-up chats as well)

Read it with care: each person chooses when to use which picker, so the messages differ between them.
`python picker_stats.py` prints the table.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import budget
import picker

RANK = {m: i for i, m in enumerate(picker.MODELS)}
KEYS = ("n", "asked", "failed", *picker.MODELS, "weaker", "same", "stronger", "disliked", "right", "wrong", "paise")
LABELS = {"7p": ("classify", "classify-first"), "10p": ("classify-10p", "classify-opus-10p"),
          "17p": ("classify-17p", "classify-opus-17p")}


def _lines(p: Path) -> list:
    out = []
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return [r for r in out if isinstance(r, dict)]


def _query(db: Path, sql: str, args=()) -> list:
    try:
        with closing(sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=5)) as con:
            return con.execute(sql, args).fetchall()
    except sqlite3.Error:
        return []


def answered(kind: str, route) -> bool:
    """A first-message row that really came from picker `kind`. Older rows carry the switched-on picker's name though nobody
    answered, and 10p used another rule before 4.20 (picker.py writes "m": 2 into the read from then on)."""
    if kind == "7p":
        return True
    read = route.get("read") if isinstance(route, dict) and isinstance(route.get("read"), dict) else {}
    return read.get("picker") == kind and (kind != "10p" or (read.get("m") or 0) >= 2)


def counts(data_dir=None) -> dict:
    """{"7p": {each of KEYS: int}, ...} for the pickers that have a message."""
    d = Path(data_dir) if data_dir is not None else budget.data_dir()
    routes = {r["task"]: r for r in _lines(d / "v5_routes.jsonl")
              if r.get("first") is True and r.get("picker") in picker.KINDS and isinstance(r.get("task"), int)
              and answered(r["picker"], r)}
    if not routes:
        return {}
    try:
        stats = {r.get("task"): r for r in json.loads((d / "msg_stats.json").read_text(encoding="utf-8"))["rows"]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        stats = {}
    disliked = {r[0] for r in _query(d / "learning.db",
                                     "SELECT task_id FROM outcomes WHERE judge='user' AND verdict='bad'")}
    out: dict = {}
    for task, r in routes.items():
        c = out.setdefault(r["picker"], dict.fromkeys(KEYS, 0))
        s = stats.get(task) or {}
        pick, used = s.get("pick") or r.get("rec"), s.get("used")
        read = r.get("read") if isinstance(r.get("read"), dict) else {}
        c["n"] += 1
        c["asked"] += bool(read.get("asked"))
        c["failed"] += bool(read.get("asked")) and read.get("opus") != "ok"
        if pick in RANK:
            c[pick] += 1
            if used in RANK:
                gap = RANK[used] - RANK[pick]
                c["same" if gap == 0 else "stronger" if gap > 0 else "weaker"] += 1
        c["disliked"] += task in disliked
        c["right"] += s.get("verdict") == "right"
        c["wrong"] += s.get("verdict") == "wrong"
    start = min(float(r.get("ts") or 0) for r in routes.values())
    for kind, c in out.items():
        marks = ",".join("?" * len(LABELS[kind]))
        got = _query(d / "usage.db", f"SELECT SUM(inr) FROM api_spend WHERE kind IN ({marks}) AND ts >= ?",
                     (*LABELS[kind], start))
        c["paise"] = round(100 * float((got[0][0] if got else 0) or 0))
    return out


PAIR_KEYS = ("n", "failed", "weaker", "same", "stronger", *(f"{v}_{g}" for v in ("right", "wrong") for g in ("weaker", "same", "stronger")))


def paired(data_dir=None) -> dict:
    """{"7p>10p": {each of PAIR_KEYS: int}}: on messages 7p picked for, was 10p's pick (picker_shadow.py) weaker, the
    same or stronger, and how many of those had a 7p pick found right or wrong. "later>10p": the same for later messages,
    where Relay's own later-message method picks."""
    import picker_shadow
    d = Path(data_dir) if data_dir is not None else budget.data_dir()
    shadow = picker_shadow.rows(d)
    if not shadow:
        return {}
    firsts = _lines(d / "v5_routes.jsonl")
    recs = {r.get("task"): r.get("rec") for r in firsts}
    firsts = {r.get("task"): r for r in firsts if r.get("first") is True}
    try:
        stats = {r.get("task"): r for r in json.loads((d / "msg_stats.json").read_text(encoding="utf-8"))["rows"]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        stats = {}
    out: dict = {}
    for r in shadow:
        s = stats.get(r["task"]) or {}
        pick = s.get("pick") or recs.get(r["task"]) or r.get("pick")
        for kind, other in r["others"].items():
            if pick not in RANK or r.get("on") not in (*picker.KINDS, "later") or kind not in picker.KINDS or not isinstance(other, dict):
                continue
            if r["on"] in picker.KINDS and not answered(r["on"], firsts.get(r["task"])):
                continue
            c = out.setdefault(f"{r['on']}>{kind}", dict.fromkeys(PAIR_KEYS, 0))
            c["n"] += 1
            if other.get("model") not in RANK:
                c["failed"] += 1
                continue
            gap = RANK[other["model"]] - RANK[pick]
            side = "same" if gap == 0 else "stronger" if gap > 0 else "weaker"
            c[side] += 1
            if s.get("verdict") in ("right", "wrong"):
                c[f"{s['verdict']}_{side}"] += 1
    return out


# --------------------------------------------------------------------------- scores that over-picking cannot win
# Research, 2 Dec 2026. "Strong enough" (the share of picks at least as strong as needed) is 100% for "always Opus", and
# the saving replay counts a too-weak pick as a saving. These two put a number on both mistakes at once. Nothing calls
# them but `python picker_stats.py --honest` and the tests; nothing is sent anywhere.
COST = {"haiku": 0.05, "sonnet": 1.0, "opus": 2.0}      # list prices of the same tokens, Sonnet = 1 (turn_cost.PRICES)


def scorecard(pairs, cost: dict | None = None, redo: float | None = None, hassle: float = 0.0) -> dict:
    """pairs: (pick, needed) or (pick, needed, weight) with model names; rows with an unknown model are skipped.
    Shares in percent of the weight: exact, one_over (one model stronger than needed), too_strong (any stronger),
    too_weak, strong_enough (today's accuracy), exact_or_one_step (exact or one model stronger).
    regret: what the picks cost above a perfect picker, in percent of the perfect picker's cost. A stronger pick costs
    the price gap; a weaker pick costs its own answer, a redo on the strongest model (redo, default its cost) and
    `hassle`, in the same unit as cost. regret_over + regret_under = regret. Always Opus: strong_enough 100, regret large."""
    cost = {**COST, **(cost or {})}
    top = max(cost.values())
    again = top if redo is None else float(redo)
    tot = dict.fromkeys(("n", "w", "exact", "one_over", "too_strong", "too_weak", "ideal", "over", "under"), 0.0)
    for row in pairs or ():
        try:
            pick, need = row[0], row[1]
            w = float(row[2]) if len(row) > 2 else 1.0
        except (TypeError, IndexError, ValueError):
            continue
        if pick not in RANK or need not in RANK or pick not in cost or need not in cost or w <= 0:
            continue
        gap = RANK[pick] - RANK[need]
        tot["n"] += 1
        tot["w"] += w
        tot["ideal"] += w * cost[need]
        if gap == 0:
            tot["exact"] += w
        elif gap > 0:
            tot["too_strong"] += w
            tot["one_over"] += w * (gap == 1)
            tot["over"] += w * (cost[pick] - cost[need])
        else:
            tot["too_weak"] += w
            tot["under"] += w * (cost[pick] + again + float(hassle) - cost[need])
    if not tot["w"]:
        return {}
    pct = lambda v, base=tot["w"]: round(100.0 * v / base, 1) if base else 0.0      # noqa: E731
    return {"n": int(tot["n"]), "exact": pct(tot["exact"]), "one_over": pct(tot["one_over"]),
            "too_strong": pct(tot["too_strong"]), "too_weak": pct(tot["too_weak"]),
            "strong_enough": pct(tot["exact"] + tot["too_strong"]),
            "exact_or_one_step": pct(tot["exact"] + tot["one_over"]),
            "regret": pct(tot["over"] + tot["under"], tot["ideal"]),
            "regret_over": pct(tot["over"], tot["ideal"]), "regret_under": pct(tot["under"], tot["ideal"])}


def live_card(rows) -> dict:
    """msg_stats rows read without the free pass. msg_stats marks a pick "right" with no check when it is stronger than
    the model that ran, or Opus on Opus. Here each row with a pick and a model that ran lands in exactly one group:
      checked_right     the pick ran and a check found it good
      too_weak          a check found the pick not enough (verdict wrong)
      too_strong_shown  the pick was stronger than the model that ran, and that weaker model's own check came out good
      stronger_needed   the pick was stronger, the weaker model ran and its check came out bad (the pick had a point)
      unchecked_rule    "right" by the rule alone: stronger than what ran, or Opus on Opus, with no check of any kind
      unchecked         no verdict yet
    checked_accuracy = checked_right + stronger_needed over all checked rows: the accuracy that counts needless strength
    as a miss. needless_usd: what the too_strong_shown picks would have cost above the model that did the job, the re-read of
    the switch (msg_stats pick_reread) included."""
    keys = ("n", "checked_right", "too_weak", "too_strong_shown", "stronger_needed", "unchecked_rule", "unchecked")
    out = dict.fromkeys(keys, 0)
    needless = 0.0
    for r in rows or ():
        if not isinstance(r, dict) or r.get("pick") not in RANK or r.get("used") not in RANK:
            continue
        out["n"] += 1
        gap = RANK[r["pick"]] - RANK[r["used"]]
        verdict, used = r.get("verdict"), r.get("used_verdict")
        if verdict == "wrong":
            out["too_weak"] += 1
        elif gap > 0 and used == "good":
            out["too_strong_shown"] += 1
            try:
                needless += max(0.0, float(r.get("pick_cost") or 0) + float(r.get("pick_reread") or 0)
                                - float(r.get("used_cost") or 0))
            except (TypeError, ValueError):
                pass
        elif gap > 0 and used == "bad":
            out["stronger_needed"] += 1
        elif verdict == "right" and (gap > 0 or r["pick"] == r["used"] == "opus"):
            out["unchecked_rule"] += 1
        elif verdict == "right":
            out["checked_right"] += 1
        else:
            out["unchecked"] += 1
    checked = out["checked_right"] + out["too_weak"] + out["too_strong_shown"] + out["stronger_needed"]
    out["checked"] = checked
    out["checked_accuracy"] = round(100.0 * (out["checked_right"] + out["stronger_needed"]) / checked, 1) if checked else None
    out["needless_usd"] = round(needless, 4)
    return out


def table(data: dict) -> str:
    rows = [("picker", *KEYS)] + [(k, *(str(data[k][x]) for x in KEYS)) for k in picker.KINDS if k in data]
    return "\n".join("  ".join(f"{v:>8}" for v in r) for r in rows)


if __name__ == "__main__":
    import sys
    if "--honest" in sys.argv[1:]:      # read-only: the same rows, scored without the free pass
        try:
            _rows = json.loads((budget.data_dir() / "msg_stats.json").read_text(encoding="utf-8"))["rows"]
        except (OSError, ValueError, KeyError, TypeError):
            _rows = []
        for _k, _v in live_card(_rows).items():
            print(f"{_k:>18}  {_v}")
        sys.exit(0)
    data = counts()
    print(table(data) if data else "No first message has been picked since the choice was added.")
    for pair, c in paired().items():
        print(pair, "  ".join(f"{k} {v}" for k, v in c.items() if v))
