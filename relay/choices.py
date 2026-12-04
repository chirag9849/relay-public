"""Relay v4.1: every model and every effort, each with a confidence and a cost (rules 71, 72 and 75).

build_grid() gives all 20 cells: Haiku, Sonnet, Opus and Fable, each at low, medium, high, extra and max, with
a confidence and a cost. Nothing is capped (rule 75): the chips show every cell he can pick and the recommendation
may land on any of them. pick_main() takes 4 to 6 of them as quick picks (rule 71). extra_tokens() counts what a
pasted block and attached files add, so cost and pick see them (rule 72).

How a confidence is found:
- The router gives a confidence for Haiku, Sonnet and Opus at that model's own effort (learning.effort_for).
  Fable has no router evidence yet: its estimate is the best of the other three plus FABLE_GAIN (basis "estimate").
- Each effort step below the model's own costs confidence, more for hard kinds of work; each step above adds a
  little (STEP_DOWN, STEP_UP). Estimates until his ratings for that kind of task, model and effort reach
  MIN_RATINGS (data/effort_ratings.json, written by training); then his good-rate is blended in ("your ratings").
- The recommendation: the router's own pick when that cell is at least CONF_OK sure; otherwise the cheapest cell
  at least CONF_OK sure that has real evidence (and, when the router named a model, no weaker than it): his ratings,
  or a router model at its own effort or below. A Fable
  estimate or extra effort alone never counts (28 Nov: both offered Fable max). When no cell qualifies, the router's
  own pick stands (with no router pick: the surest cell with real evidence).
Pure standard library; build_grid and pick_main never raise.
"""
from __future__ import annotations

import json
from pathlib import Path

MODELS = ("haiku", "sonnet", "opus", "fable")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
LABEL = {"low": "low", "medium": "medium", "high": "high", "xhigh": "extra", "max": "max"}
OUT_MULT = {"low": 0.5, "medium": 1.0, "high": 2.0, "xhigh": 3.0, "max": 4.0}   # thinking grows with effort
HARD = {"coding_agentic", "debugging", "deliverable", "analysis_reasoning", "finance_valuation",
        "legal_medical", "research_current", "planning_personal"}   # the same sets as learning.py
LIGHT = {"chat", "translate", "rewrite_edit", "factual_qa"}
STEP_DOWN = {"hard": 0.12, "normal": 0.06, "light": 0.03}
STEP_UP = {"hard": 0.04, "normal": 0.02, "light": 0.0}
FABLE_GAIN = 0.02
CONF_OK = 0.85
MIN_CONF = 0.5
MIN_RATINGS = 5
MAX_CHOICES = 6
MIN_CHOICES = 4
CONF_TOP = 0.98

# Tokens an attachment adds when its size is not known (a typical file of that kind).
FILE_TOKENS = {"image": 1600, "pdf": 6000, "text": 3000, "sheet": 4000, "doc": 4000, "other": 3000}
RATINGS_PATH = Path(__file__).resolve().parent / "data" / "effort_ratings.json"


def _kind_group(category: str) -> str:
    return "hard" if category in HARD else ("light" if category in LIGHT else "normal")


def file_kind(name: str) -> str:
    n = str(name or "").lower()
    ext = n.rsplit(".", 1)[-1] if "." in n else ""
    if ext in ("png", "jpg", "jpeg", "gif", "webp", "bmp", "heic"):
        return "image"
    if ext == "pdf":
        return "pdf"
    if ext in ("xlsx", "xls", "csv", "tsv"):
        return "sheet"
    if ext in ("docx", "doc", "pptx", "ppt", "epub"):
        return "doc"
    if ext in ("txt", "md", "py", "js", "ts", "json", "html", "css", "java", "c", "cpp", "go", "rs", "sql",
               "yaml", "yml", "toml", "xml", "log", "ps1", "sh"):
        return "text"
    return "other"


def extra_tokens(req: dict) -> int:
    """Tokens the pasted block(s) and attached files add to this message."""
    total = 0
    try:
        total += max(0, int(req.get("pasted_chars") or 0)) // 4
    except (TypeError, ValueError):
        pass
    files = req.get("files") if isinstance(req.get("files"), list) else []
    for f in files[:50]:
        if not isinstance(f, dict):
            continue
        kind = f.get("kind") if f.get("kind") in FILE_TOKENS else file_kind(f.get("name"))
        tokens = None
        try:
            size = int(f.get("bytes") or 0)
        except (TypeError, ValueError):
            size = 0
        if size > 0 and kind in ("text", "sheet"):
            tokens = size // 4
        elif size > 0 and kind in ("pdf", "doc"):
            tokens = size // 40            # PDFs and Office files are mostly not text: about 1 token per 40 bytes
        total += min(tokens if tokens is not None else FILE_TOKENS[kind], 200_000)
    # Thumbnails only counted (no names or sizes): a typical file each.
    try:
        counted = max(0, int(req.get("attachments") or 0)) - len(files) - (1 if req.get("pasted_chars") else 0)
    except (TypeError, ValueError):
        counted = 0
    total += max(0, counted) * FILE_TOKENS["other"]
    return min(total, 1_000_000)


def load_ratings(path: Path | None = None) -> dict:
    """{"category|model|effort": {"good": n, "n": n}} or {} (missing or broken file)."""
    try:
        data = json.loads(Path(path or RATINGS_PATH).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def effort_conf(base: float, model_effort: str, effort: str, category: str, model: str,
                ratings: dict) -> tuple[float, str]:
    group = _kind_group(category)
    step = EFFORTS.index(effort) - EFFORTS.index(model_effort)
    est = base - STEP_DOWN[group] * (-step) if step < 0 else base + STEP_UP[group] * step
    est = max(0.05, min(CONF_TOP, est))
    r = ratings.get(f"{category}|{model}|{effort}") if isinstance(ratings, dict) else None
    try:
        n, good = int(r["n"]), float(r["good"])
    except Exception:
        return round(est, 2), "estimate"
    if n < MIN_RATINGS:
        return round(est, 2), "estimate"
    blended = (est * MIN_RATINGS + good) / (MIN_RATINGS + n)
    return round(max(0.05, min(CONF_TOP, blended)), 2), "your ratings"


def _cost(model: str, effort: str, req: dict, cfg: dict, turn_cost, rate: float, extra: int) -> float:
    tokens = req.get("chat_tokens") or 0
    current = req.get("current")
    warm = {model: tokens} if tokens and current == model else {}
    usage = {"context": tokens, "last_model": current, "warm": warm}
    new = len(req.get("typed", req.get("text")) or "") // 3 + extra
    usd = turn_cost.turn_cost(model, usage, new_tokens=new, overrides=cfg.get("prices"))
    context = (tokens or turn_cost.NEW_CHAT_CONTEXT) + new
    p = turn_cost.prices(model, context, cfg.get("prices"))
    usd += (OUT_MULT[effort] - 1.0) * turn_cost.OUTPUT * p["out"] / 1e6
    return round(max(0.0, usd) * rate, 3)


def cost_text(inr: float) -> str:
    return f"about Rs {inr:.2f}" if inr < 1 else f"about Rs {inr:.1f}"


def _bases(options: dict) -> dict:
    """{model: (confidence, its own effort)} for the four models; Fable estimated when the router has none."""
    out = {}
    for m in MODELS:
        o = (options or {}).get(m)
        if isinstance(o, dict) and isinstance(o.get("conf"), (int, float)) and not isinstance(o.get("conf"), bool):
            e = o.get("effort") if o.get("effort") in EFFORTS else "medium"
            out[m] = (float(o["conf"]), e)
    if "fable" not in out and out:
        best = max(c for c, _ in out.values())
        e = out.get("opus", (0, "high"))[1]
        out["fable"] = (min(CONF_TOP, best + FABLE_GAIN), e)
    return out


def build_grid(options: dict, rec, category: str, req: dict, cfg: dict, rate: float,
               ratings: dict | None = None, keep_rec: bool = False) -> list:
    """All model and effort cells, Haiku to Fable and low to max, sorted, exactly one rec: true.
    Each: {model, effort, effort_label, conf, basis, cost_inr, cost_text, own, rec}. [] when it cannot tell.
    keep_rec: the router's model stands even when its cell looks unsure (a floor or a forced pick)."""
    try:
        import turn_cost
        ratings = load_ratings() if ratings is None else ratings
        extra = extra_tokens(req)
        bases = _bases(options)
        cells = []
        for m in MODELS:
            if m not in bases:
                continue
            base, own = bases[m]
            for e in EFFORTS:
                conf, basis = effort_conf(base, own, e, category, m, ratings)
                inr = _cost(m, e, req, cfg, turn_cost, rate, extra)
                cells.append({"model": m, "effort": e, "effort_label": LABEL[e], "conf": conf, "basis": basis,
                              "cost_inr": inr, "cost_text": cost_text(inr), "own": e == own, "rec": False})
        if not cells:
            return []
        pick = next((c for c in cells if c["model"] == rec and c["own"]), None)
        if pick is None or (pick["conf"] < CONF_OK and not keep_rec):
            real = [c for c in cells if c["basis"] == "your ratings"
                    or (c["model"] != "fable" and EFFORTS.index(c["effort"]) <= EFFORTS.index(bases[c["model"]][1]))]
            sure = [c for c in real if c["conf"] >= CONF_OK]
            if rec in MODELS:   # unsure the pick is strong enough: never answer that with a weaker model
                sure = [c for c in sure if MODELS.index(c["model"]) >= MODELS.index(rec)]
            if sure:
                pick = min(sure, key=lambda c: c["cost_inr"])
            elif pick is None:
                pick = max(real or cells, key=lambda c: (c["conf"], -c["cost_inr"]))
        pick["rec"] = True
        return cells
    except Exception:
        return []


# A chat this long (the chips' own count of its tokens) gets "should you switch?" when the pick is another model.
LONG_CHAT = 20_000


def switch_advice(grid: list, req: dict, cfg: dict, rate: float) -> dict | None:
    """{"from", "to", "verdict", "payback"} for a long chat whose pick is another model, else None. The chat's
    one-time re-read is always counted. verdict: "yes" (this message costs no more than staying on a sure enough
    level, or turn_cost.switch_cache says the re-read is won back within a few messages), "stronger" (a bigger
    model whose re-read is extra: switch only for its answer), "stay". Never raises."""
    try:
        import turn_cost
        tokens, cur = req.get("chat_tokens") or 0, req.get("current")
        to = next((c for c in grid if c.get("rec")), None)
        if not to or tokens < LONG_CHAT or cur not in MODELS or to["model"] == cur:
            return None
        new = len(req.get("typed", req.get("text")) or "") // 3 + extra_tokens(req)
        usage = {"context": tokens, "last_model": cur, "warm": {cur: tokens}}
        steps = real_steps(req, cfg)            # None unless config "switch": {"real_steps": true} (off by default)
        more = {"steps": steps} if steps is not None else {}
        cache = turn_cost.switch_cache(usage, new_tokens=new, overrides=cfg.get("prices"), rs_per_usd=rate, **more)
        s = (cache.get("to") or {}).get(to["model"]) or {}
        stay = [c["cost_inr"] for c in grid if c["model"] == cur and c["conf"] >= CONF_OK]
        if (stay and to["cost_inr"] <= min(stay)) or s.get("worth"):
            verdict = "yes"
        elif MODELS.index(to["model"]) > MODELS.index(cur):
            verdict = "stronger"
        else:
            verdict = "stay"
        out = {"from": cur, "to": to["model"], "verdict": verdict, "payback": s.get("payback")}
        if steps is not None:
            out["steps"] = cache.get("steps")
        return out
    except Exception:
        return None


def real_steps(req: dict, cfg: dict) -> int | None:
    """The requests a turn of this chat really takes, for the switch pay-back (sprint, 2 Dec 2026). None (the fixed
    turn_cost.STEPS, everything as before) unless config "switch": {"real_steps": true}. Then: the request's own
    "steps" when given, else the Code chat's transcript (the session the hook logged this text under, or the chat he
    focused last, read by turn_cost.read_steps). Counts only; any failure gives None."""
    try:
        if (cfg.get("switch") or {}).get("real_steps") is not True:
            return None
        given = req.get("steps")
        if isinstance(given, (int, float)) and not isinstance(given, bool) and given >= 1:
            return int(given)
        if req.get("surface") != "code":
            return None
        import budget
        import followup
        import msg_stats
        import turn_cost
        data = budget.data_dir()
        got = followup.session_of(req.get("typed", req.get("text")) or "", data) or followup.draft_session(data)
        path = msg_stats.find_transcript(got[0]) if got else None
        return turn_cost.read_steps(str(path)) if path else None
    except Exception:
        return None


def pick_main(grid: list) -> list:
    """4 to 6 quick picks from the grid: the recommended cell, each model's own effort, then the best of the
    rest (a cell that costs more and is no surer than another is left out). Sorted Haiku to Fable, low to max."""
    try:
        if not grid:
            return []
        keep = [c for c in grid if c["rec"]]
        own = sorted((c for c in grid if c["own"] and not c["rec"]), key=lambda c: (-c["conf"], c["cost_inr"]))
        for c in own:
            if len(keep) < MAX_CHOICES:
                keep.append(c)

        def dominated(c):
            return any(d is not c and d["conf"] >= c["conf"] and d["cost_inr"] < c["cost_inr"] for d in grid)
        rest = sorted((c for c in grid if c not in keep and c["conf"] >= MIN_CONF and not dominated(c)),
                      key=lambda c: (-c["conf"], c["cost_inr"]))
        for c in rest:
            if len(keep) >= MAX_CHOICES:
                break
            keep.append(c)
        if len(keep) < MIN_CHOICES:
            spare = sorted((c for c in grid if c not in keep), key=lambda c: (-c["conf"], c["cost_inr"]))
            keep += spare[:MIN_CHOICES - len(keep)]
        keep.sort(key=lambda c: (MODELS.index(c["model"]), EFFORTS.index(c["effort"])))
        return [dict(c) for c in keep]
    except Exception:
        return []
