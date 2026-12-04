"""Before and after table for the switch pay-back (sprint, 2 Dec 2026). No model call, no file written.

    python tools/switch_table.py [--steps 10 20 40]

"before" is choices.switch_advice as it runs today (a turn = turn_cost.STEPS = 2 requests). "after" is the same call
with config "switch": {"real_steps": true} and the chat's real requests per turn. Each row: a chat of that size on
one model whose pick is another; the grid's own cells are the turn costs, so the verdict comes from the pay-back.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import choices      # noqa: E402
import turn_cost    # noqa: E402

SIZES = (50_000, 100_000, 150_000, 300_000, 500_000)
MOVES = (("opus", "sonnet"), ("opus", "haiku"), ("sonnet", "haiku"), ("sonnet", "opus"))
RATE = 88.0


def advice(tokens, cur, to, steps):
    usage = {"context": tokens, "last_model": cur, "warm": {cur: tokens}}
    stay = turn_cost.turn_cost(cur, usage, 300, None, steps) * RATE
    go = turn_cost.turn_cost(to, usage, 300, None, steps) * RATE
    grid = [{"model": cur, "conf": 0.9, "cost_inr": round(stay, 2)},
            {"model": to, "conf": 0.9, "cost_inr": round(go, 2), "rec": True}]
    req = {"chat_tokens": tokens, "current": cur, "text": "x" * 900}
    cfg = {"switch": {"real_steps": True}} if steps else {}
    if steps:
        req["steps"] = steps
    return choices.switch_advice(grid, req, cfg, RATE) or {}


def table(steps_list=(10, 20, 40)) -> list:
    rows = []
    for cur, to in MOVES:
        for tokens in SIZES:
            before = advice(tokens, cur, to, None)
            after = {n: advice(tokens, cur, to, n) for n in steps_list}
            rows.append({"from": cur, "to": to, "tokens": tokens,
                         "before": (before.get("verdict"), before.get("payback")),
                         "after": {n: (a.get("verdict"), a.get("payback")) for n, a in after.items()}})
    return rows


def show(rows, steps_list) -> str:
    head = "%-15s %8s  %-18s" % ("switch", "chat", "before (2 steps)") + "".join(
        "  %-18s" % ("after, %d steps" % n) for n in steps_list)
    out = [head, "-" * len(head)]
    for r in rows:
        cell = lambda v: "%s, pays back %s" % (v[0], "now" if v[1] == 0 else ("never" if v[1] is None else v[1]))  # noqa: E731
        out.append("%-15s %7dk  %-18s" % (r["from"] + " > " + r["to"], r["tokens"] // 1000, cell(r["before"]))
                   + "".join("  %-18s" % cell(r["after"][n]) for n in steps_list))
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, nargs="+", default=[10, 20, 40])
    a = ap.parse_args(argv)
    print(show(table(a.steps), a.steps))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
