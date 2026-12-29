"""Relay in the terminal (the `claude` command line), rule 102 (4 Dec 2026).

A UserPromptSubmit hook's context note never shows in the terminal; its `systemMessage` does
(code.claude.com/docs/en/hooks.md, "To surface a message to the user on any platform, return
systemMessage"). After route_hook decides, `shown_line` builds one short line he can see:

    Relay: Sonnet, high effort (this is debugging). Relay cost: Rs 0 this message (Rs 61.4 total).
    To use it: /model, pick Sonnet, press s; /effort, high, s.

It never switches anything. "press s" keeps the choice for this chat only; typing `/model sonnet`
would save it as the default for new chats (code.claude.com/docs/en/model-config.md).

It also leaves `data/terminal/<session>.json` (the pick, the line, seen or not) for the status line
(hooks/statusline.py) and for the shown-pick record: surface "terminal", seen True only when the line
was really printed. Standard library only; every function fails quietly.

Config "terminal" (all optional): {"line": "cli" | "always" | "off", "statusline": true}.
"cli" (default) prints the line only when CLAUDE_CODE_ENTRYPOINT is "cli", so the desktop app's
Code tab keeps its own dialog and chip. RELAY_TERMINAL_LINE=1 forces it on, =0 off.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

RELAY_DIR = Path(__file__).resolve().parent
DIR_NAME = "terminal"
NAMES = {"haiku": "Haiku", "sonnet": "Sonnet", "opus": "Opus", "fable": "Fable"}
EFFORTS = ("low", "medium", "high", "xhigh", "max")
KEEP_S = 30 * 86400            # old session files are removed after 30 days
# A typed dislike (rule 109): "bad"; "relay bad" and "didn't like it" count too.
DISLIKE_RE = re.compile(r"^\s*(?:/?relay\s*[:,]?\s*)?(?:bad|dislike|(?:i\s+)?did\s*n[o']?t\s+like\s+(?:it|this|that)"
                        r"(?:\s+answer)?)\s*[.!]*\s*$", re.I)


def data_dir() -> Path:
    return Path(os.environ.get("RELAY_DATA_DIR") or (RELAY_DIR / "data"))


def settings(config: dict | None) -> dict:
    t = (config or {}).get("terminal") if isinstance(config, dict) else None
    t = t if isinstance(t, dict) else {}
    line = t.get("line", "cli")
    return {"line": line if line in ("cli", "always", "off") else "cli",
            "statusline": t.get("statusline", True) is not False}


def is_terminal(env=None) -> bool:
    """True in the `claude` command line. CLAUDE_CODE_ENTRYPOINT is "claude-desktop" in the desktop app
    (route_hook.code_chip_active relies on it); "cli" for the terminal is not in the docs, so
    RELAY_TERMINAL_LINE overrides it."""
    env = os.environ if env is None else env
    force = str(env.get("RELAY_TERMINAL_LINE", "")).strip()
    if force in ("0", "1"):
        return force == "1"
    return str(env.get("CLAUDE_CODE_ENTRYPOINT", "")).strip().lower() == "cli"


def wants_line(config: dict | None, env=None) -> bool:
    env = os.environ if env is None else env
    force = str(env.get("RELAY_TERMINAL_LINE", "")).strip()
    if force in ("0", "1"):
        return force == "1"
    mode = settings(config)["line"]
    return mode == "always" or (mode == "cli" and is_terminal(env))


def dislike_word(text: str) -> bool:
    return bool(text) and len(text) <= 40 and bool(DISLIKE_RE.match(text))


def family(model) -> str | None:
    s = str(model or "").lower()
    return next((f for f in ("fable", "opus", "sonnet", "haiku") if f in s), None)


def _rs(v: float) -> str:
    return f"Rs {v:.3f}" if v < 0.1 else (f"Rs {v:.2f}" if v < 10 else f"Rs {v:.1f}")


def cost_line(usd, total_inr, rate: float = 88.0) -> str:
    """The chips' footer, word for word: 'Relay cost: Rs 0.015 this message (Rs 61.4 total)'."""
    now = _rs(float(usd) * float(rate)) if isinstance(usd, (int, float)) and not isinstance(usd, bool) and usd > 0 \
        else "Rs 0"
    s = f"Relay cost: {now} this message"
    if isinstance(total_inr, (int, float)) and not isinstance(total_inr, bool):
        s += f" ({_rs(float(total_inr))} total)"
    return s


def pick_line(plan: dict, current: str | None, current_effort: str | None = None, cost: str = "") -> str:
    """One line: the pick, effort, reason, cost and the exact keys to use it. Never switches."""
    model = family(plan.get("model"))
    opts = plan.get("options") if isinstance(plan.get("options"), dict) else {}
    cur = family(current)
    if not model:                       # no switch suggested: his model stays
        shown = cur or "your model"
        head = f"Relay: stay on {NAMES.get(shown, shown)}"
        effort = (opts.get(cur) or {}).get("effort") if cur else None
    else:
        effort = (opts.get(model) or {}).get("effort")
        head = f"Relay: {NAMES[model]}"
    effort = effort if effort in EFFORTS else None
    if effort:
        head += f", {effort} effort"
    # an option that carries its own reason (the Fable suggestion, rule 221: his own evidence and the cost against
    # Opus) shows that one; every other pick shows the turn's reason
    own = str((opts.get(model) or {}).get("why") or "").strip() if model else ""
    why = own or str(plan.get("why") or "").strip()
    if why:
        head += f" ({why[:200] if own else why[:80]})"
    parts = [head + "."]
    if cost:
        parts.append(cost + ".")
    steps = []
    if model and model != cur:
        steps.append(f"/model, pick {NAMES[model]}, press s")
    if effort and (effort != (current_effort or "").lower() or (model and model != cur)):
        steps.append(f"/effort, {effort}, s")
    if steps:
        parts.append("To use it: " + "; ".join(steps) + " (this chat only).")
    elif model or cur:
        parts.append("You are on it.")
    parts.append("Built by Chirag.")
    return " ".join(parts)


def _safe(session: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(session or "unknown"))[:120]


def read_plan(session: str, base: Path | None = None) -> dict | None:
    """The turn file route_hook just wrote for this session (data/turn_model/<session>.json)."""
    try:
        p = (base or data_dir()) / "turn_model" / f"{_safe(session)}.json"
        body = json.loads(p.read_text(encoding="utf-8"))
        return body if isinstance(body, dict) else None
    except (OSError, ValueError):
        return None


def router_usd() -> float | None:
    """What this hook's own Haiku call cost, if it made one (smart_route.LAST, same thread, no message text)."""
    import sys
    sr = sys.modules.get("smart_route")
    try:
        usd = sr.LAST.get("usd") if sr is not None else None
    except Exception:
        return None
    return usd if isinstance(usd, (int, float)) and not isinstance(usd, bool) else None


def total_inr() -> float | None:
    try:
        import budget
        return budget.total_spend_inr()
    except Exception:
        return None


def save_state(session: str, body: dict, base: Path | None = None, now: float | None = None) -> None:
    try:
        d = (base or data_dir()) / DIR_NAME
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{_safe(session)}.json"
        tmp = p.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(body), encoding="utf-8")
        os.replace(tmp, p)
        now = time.time() if now is None else now
        for old in d.glob("*.json"):
            try:
                if now - old.stat().st_mtime > KEEP_S:
                    old.unlink()
            except OSError:
                pass
    except OSError:
        pass


def read_state(session: str, base: Path | None = None) -> dict | None:
    try:
        body = json.loads(((base or data_dir()) / DIR_NAME / f"{_safe(session)}.json").read_text(encoding="utf-8"))
        return body if isinstance(body, dict) else None
    except (OSError, ValueError):
        return None


def shown_line(payload: dict, config: dict | None, started: float, env=None, now: float | None = None,
               usd=None, total=None, base: Path | None = None) -> str | None:
    """After route_hook.handle: the line to show (or None), and the state file for the status line.
    Only a turn file written by this very hook run counts (its ts is at or after `started`)."""
    try:
        session = str(payload.get("session_id") or "unknown")
        plan = read_plan(session, base)
        if not plan or float(plan.get("ts") or 0) < started - 0.001:
            return None
        cur_model = family(plan.get("current"))
        usage_model = None
        try:
            import turn_cost
            usage_model = turn_cost.read_usage(payload.get("transcript_path"), now).get("last_model")
        except Exception:
            pass
        current = cur_model or family(usage_model)
        rate = float(((config or {}).get("api_budget") or {}).get("inr_per_usd", 88))
        cost = cost_line(router_usd() if usd is None else usd, total_inr() if total is None else total, rate)
        line = pick_line(plan, current, None, cost)
        show = wants_line(config, env)
        model = family(plan.get("model"))
        opts = plan.get("options") if isinstance(plan.get("options"), dict) else {}
        effort = (opts.get(model or current or "") or {}).get("effort")
        save_state(session, {"ts": time.time() if now is None else now, "task": plan.get("task"),
                             "model": model, "effort": effort if effort in EFFORTS else None,
                             "why": plan.get("why"), "current": current, "cost": cost, "line": line,
                             "surface": "terminal" if is_terminal(env) else "code",
                             "seen": bool(show)}, base)
        return line if show else None
    except Exception:
        return None


def is_paused(base: Path | None = None, now: float | None = None) -> bool:
    """data/pause.json {"paused": true, "until": <epoch or null>} without importing pause.py (fast)."""
    try:
        body = json.loads(((base or data_dir()) / "pause.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(body, dict) or not body.get("paused"):
        return False
    until = body.get("until")
    now = time.time() if now is None else now
    return not (isinstance(until, (int, float)) and until and now >= until)
