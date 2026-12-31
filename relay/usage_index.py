"""Relay v6 usage index: how much of an Opus reply each model and effort uses, and what the router itself cost.

He is on a Claude subscription, so rupees per message mean nothing to him. Instead every model and effort option
gets an index against a baseline:

  baseline (index 100) = answering this message with Opus at the effort he would otherwise use
  index                = 100 * (the option's estimated cost) / (the baseline's estimated cost)

The estimated costs are the ones choices.build_grid already makes from turn_cost.py (cache state, chat size,
effort thinking multiplier), so the ratios are right and the extension and the desk helper agree: this is the one
place the maths lives and both only print what the server sends (idx and idx_text on every cell and option).
People read it as a price (owner, 31 Dec 2026): idx 100 is shown as 1x, 50 as 0.5x.

The running score is the average index of his last 50 switches (data/pick_index.jsonl, one small row each, no
message text): "saving about N%" is 100 minus that average.

The only rupees left in the chips are the router's own: router_cost() says which router answered (rules, v5
offline, or Haiku) and, when Haiku was asked, the rupees that one call cost and this month's router spend
against the monthly cap.

Python standard library only.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

EFFORTS = ("low", "medium", "high", "xhigh", "max")
BASE_MODEL = "opus"
DEFAULT_BASE_EFFORT = "high"     # when the page did not say which effort he has set
KEEP = 50                        # the score looks at this many of his latest picks
LOG_NAME = "pick_index.jsonl"
LOG_MAX_BYTES = 200_000          # the log is trimmed to its newest rows past this size


def base_effort(req: dict) -> str:
    e = (req or {}).get("effort")
    return e if e in EFFORTS else DEFAULT_BASE_EFFORT


def _cell(grid, model: str, effort: str):
    for c in grid or []:
        if c.get("model") == model and c.get("effort") == effort:
            return c
    return None


def baseline(plan: dict, effort: str) -> dict | None:
    """{"model", "effort", "inr"}: Opus at `effort` from the grid, else Opus's own per-model cost, else None."""
    c = _cell(plan.get("grid"), BASE_MODEL, effort)
    inr = c.get("cost_inr") if c else None
    if not isinstance(inr, (int, float)) or inr <= 0:
        o = (plan.get("options") or {}).get(BASE_MODEL) or {}
        inr = o.get("cost_inr")
    if not isinstance(inr, (int, float)) or isinstance(inr, bool) or inr <= 0:
        return None
    return {"model": BASE_MODEL, "effort": effort, "inr": float(inr)}


def index_of(cost, base) -> int | None:
    """100 * cost / base, a whole number, never below 1 for a real cost. None when either is unknown."""
    try:
        cost, base = float(cost), float(base)
    except (TypeError, ValueError):
        return None
    if base <= 0 or cost != cost or cost < 0:
        return None
    return max(1, int(round(100.0 * cost / base)))


def times(idx: int) -> str:
    """The index as a price: 25 -> 0.25x, 100 -> 1x, 191 -> 1.9x. The same rule as timesText (ext/logic.js) and
    Get-Times (DeskHelper.ps1)."""
    return f"{idx / 100 if idx < 100 else (idx + 5) // 10 / 10:g}x"


def label(idx) -> str:
    """The short sentence under an index: 'costs 0.38x an Opus reply'."""
    if not isinstance(idx, (int, float)) or isinstance(idx, bool):
        return ""
    i = int(idx)
    if i == 100:
        return "costs the same as an Opus reply"
    return f"costs {times(i)} an Opus reply"


def annotate(plan: dict, req: dict | None = None) -> dict | None:
    """Add idx and idx_text to every grid cell, quick pick and per-model option of `plan` (in place) and
    return the baseline that was used (None, nothing added, when it cannot be worked out)."""
    base = baseline(plan, base_effort(req or {}))
    if not base:
        return None
    for c in plan.get("grid") or []:
        idx = index_of(c.get("cost_inr"), base["inr"])
        if idx is not None:
            c["idx"] = idx
            c["idx_text"] = label(idx)
    opts = plan.get("options") or {}
    for m, o in opts.items():
        if not isinstance(o, dict):
            continue
        cell = _cell(plan.get("grid"), m, o.get("effort")) if o.get("effort") else None
        idx = index_of((cell or o).get("cost_inr"), base["inr"])
        if idx is not None:
            o["idx"] = idx
            o["idx_text"] = label(idx)
    return base


def index_map(plan: dict) -> dict:
    """{(model, effort): idx} for the grid, to look up what a later switch to that cell was worth."""
    return {(c.get("model"), c.get("effort")): c["idx"] for c in plan.get("grid") or [] if "idx" in c}


# ---- the running score

def log_path(data_dir) -> Path:
    return Path(data_dir) / LOG_NAME


def record_pick(data_dir, model: str, effort: str, idx: int, surface: str, ts: float | None = None) -> None:
    """Append one row for a switch he made (or Relay made for him). Never raises."""
    try:
        p = log_path(data_dir)
        p.parent.mkdir(parents=True, exist_ok=True)
        row = {"ts": time.time() if ts is None else ts, "model": str(model)[:12], "effort": str(effort or "")[:8],
               "idx": int(idx), "surface": str(surface or "")[:12]}
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        if p.stat().st_size > LOG_MAX_BYTES:
            rows = p.read_text(encoding="utf-8").splitlines()[-KEEP * 4:]
            p.write_text("\n".join(rows) + "\n", encoding="utf-8")
    except (OSError, ValueError, TypeError):
        pass


def running_score(data_dir, n: int = KEEP) -> dict | None:
    """{"n", "avg", "saving_pct", "text"} over his last n picks, or None before the first one."""
    try:
        lines = log_path(data_dir).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    vals = []
    for line in lines[-n:]:
        try:
            v = json.loads(line).get("idx")
        except ValueError:
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            vals.append(float(v))
    if not vals:
        return None
    avg = sum(vals) / len(vals)
    saving = int(round(100 - avg))
    return {"n": len(vals), "avg": round(avg, 1), "saving_pct": saving, "text": score_text(len(vals), avg)}


def score_text(n: int, avg: float) -> str:
    saving = int(round(100 - avg))
    word = "pick" if n == 1 else "picks"
    if saving > 0:
        return f"saving about {saving}% (average index {int(round(avg))} over your last {n} {word})"
    return f"no saving yet (average index {int(round(avg))} over your last {n} {word})"


# ---- the router's own cost (the only rupees left)

ROUTER_NAMES = {"rules": "simple rules", "v5_rag": "Relay offline", "v5_lr": "Relay offline", "haiku": "Haiku 5.5", "chat": "Haiku 5.5", "paused": "paused"}


def est_tokens(chars: int) -> int:
    return max(1, int(round(max(0, int(chars)) / 3.5)))


def router_cost(plan: dict, usd, month: dict | None, cached: bool = False, rate: float = 88.0,
                in_chars: int = 0, out_chars: int = 0, on_plan: bool = False) -> dict:
    """What deciding the pick cost. `usd` is what the Haiku call(s) really cost (None when none was made),
    `month` is budget.status(). Rupees here are real money from his monthly router cap. on_plan: the call ran on the
    person's Claude plan, so it has no amount."""
    router = plan.get("router") if isinstance(plan.get("router"), str) else "rules"
    called = isinstance(usd, (int, float)) and not isinstance(usd, bool) and usd >= 0
    out = {"router": router, "name": ROUTER_NAMES.get(router, router), "called_api": bool(called),
           "cached": bool(cached and called)}
    if called:
        out["tokens_in_est"] = est_tokens(in_chars)
        out["tokens_out_est"] = est_tokens(out_chars)
        if on_plan:
            out["plan"] = True
        else:
            out["usd"] = round(float(usd), 6)
            out["inr"] = round(float(usd) * float(rate), 4)
            if cached:
                out["inr_this_time"] = 0.0
    if isinstance(month, dict):
        out["month_inr"] = month.get("spent_inr")
        out["cap_inr"] = month.get("cap_inr")
        out["total_inr"] = month.get("total_inr")
    out["text"] = router_text(out)
    out["short"] = cost_short(out, on_plan)
    return out


def cost_short(rc: dict, on_plan: bool = False) -> str:
    """The one cost line the chips and the terminal show; it says whether the pick ran on local Claude or the API."""
    if on_plan:
        return "Relay cost: Rs 0, " + ("runs on local Claude" if rc.get("called_api") else "picked without Claude")
    paid = rc.get("called_api") and not rc.get("cached")
    s = f"Relay cost: {_rs(rc['inr'])} on the API" if paid else "Relay cost: Rs 0 this message"
    if isinstance(rc.get("total_inr"), (int, float)):
        s += f" ({_rs(float(rc['total_inr']))} total)"
    return s


def _rs(v: float) -> str:
    return f"Rs {v:.3f}" if v < 0.1 else (f"Rs {v:.2f}" if v < 10 else f"Rs {v:.1f}")


def router_text(rc: dict) -> str:
    """The detail for the chips' Info part, worded like the extension's routerLine: 'Chosen by: Haiku 5.5, ...'."""
    parts = [f"Chosen by: {rc.get('name') or rc.get('router')}"]
    if rc.get("called_api"):
        parts.append(f"about {rc.get('tokens_in_est')} tokens read (mostly stored already) and {rc.get('tokens_out_est')} written")
        if rc.get("plan"):
            parts.append("counts toward your Claude plan")
        elif rc.get("cached"):
            parts.append(f"answer kept from a minute ago, Rs 0 this time (it cost {_rs(rc['inr'])})")
        else:
            parts.append(f"{_rs(rc['inr'])} for this call")
    elif rc.get("router") in ("rules", "v5_rag", "v5_lr", "chat"):
        parts.append("no cost")
    return ", ".join(parts)
