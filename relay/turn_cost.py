"""What one Claude Code turn would cost on each Claude model, from the chat's own token use.

Every request carries the whole chat (Claude Code's tools, instructions, the conversation). Each model
keeps its own prompt cache, so a model that has not served this chat in the last hour must write the
whole chat into its cache first (2x its input price for the 1-hour cache the app uses), while the model
already serving it only reads it (0.05x to 0.1x). Switching a long chat to a cheaper model can therefore
cost more than staying. These estimates let Relay suggest a switch only when it really saves.

Prices are US$ per million tokens (27 Nov 2026, from the claude-api reference; rechecked 28 Nov, Fable
moved to Fable 5.2's prices). config.json "prices" can override them.
"""
from __future__ import annotations

import json
import math
import os
import time
from datetime import datetime

PRICES = {
    # input, output, cache read, 1-hour cache write
    "haiku": {"in": 0.10, "out": 0.50, "read": 0.01, "write": 0.20},
    "haiku_long": {"in": 0.50, "out": 2.50, "read": 0.05, "write": 1.00},   # prompt over 100K tokens
    "sonnet": {"in": 2.00, "out": 10.0, "read": 0.10, "write": 4.00},
    "opus": {"in": 4.00, "out": 20.0, "read": 0.20, "write": 8.00},
    "fable": {"in": 8.00, "out": 40.0, "read": 0.20, "write": 16.0},     # Fable 5.2
}
FAMILIES = ("haiku", "sonnet", "opus", "fable")
HAIKU_LONG_AT = 100_000
NEW_CHAT_CONTEXT = 99_500    # measured 27 Nov: a new desktop Code tab chat sends about 99,500 tokens
SHARED_PREFIX = 49_000       # of which about 49,000 (tools, system prompt) a model reads from a cache shared
                             # across chats; measured first turns: Haiku $0.011, Opus $0.41
CACHE_TTL_S = 55 * 60        # the app writes 1-hour caches; keep a margin
STEPS = 2                    # a typical turn: one answer, or one tool call and an answer
MAX_STEPS = 60               # a measured figure (read_steps) is capped here
STEPS_TURNS = 8              # read_steps looks at this many finished turns
MIN_STEPS_TURNS = 3          # and says nothing with fewer
OUTPUT = 1_000               # typical output tokens, thinking included
TAIL_BYTES = 400_000
# A lean answer (rule 46): the relay-router mod sends only his message plus a short system prompt
# (his style rules), not Claude Code's 100,000-token context. Real Claude Code requests are never this
# small, so requests under MIN_FULL_REQUEST are lean ones and say nothing about the chat's cache.
LEAN_SYSTEM_TOKENS = 900
MIN_FULL_REQUEST = 20_000


def family(model: str | None) -> str | None:
    m = (model or "").lower()
    for f in FAMILIES:
        if f in m:
            return f
    return None


def _ts(value) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def read_usage(transcript_path: str | None, now: float | None = None) -> dict:
    """{"context": tokens of the last request (0 for a new chat), "last_model": family or None,
    "warm": {family: tokens that model last read or wrote within the cache TTL}}."""
    now = time.time() if now is None else now
    out = {"context": 0, "last_model": None, "warm": {}}
    if not transcript_path or not os.path.exists(transcript_path):
        return out
    with open(transcript_path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - TAIL_BYTES))
        tail = f.read().decode("utf-8", "replace").splitlines()
    for line in tail:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        msg = d.get("message") if isinstance(d, dict) else None
        if d.get("type") != "assistant" or not isinstance(msg, dict) or d.get("isSidechain"):
            continue
        if str(msg.get("id") or "").startswith("msg_hook_"):
            # A reply the relay-router mod made (a lean answer). The app labels it with the chat's own
            # model, not the one that answered, so the hook falls back to its own record of the pick.
            out["last_model"] = None
            continue
        fam = family(msg.get("model"))
        u = msg.get("usage") or {}
        total = int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0) + \
            int(u.get("cache_creation_input_tokens") or 0)
        if not fam or not total:
            continue
        out["last_model"] = fam
        if total < MIN_FULL_REQUEST:
            continue  # a lean answer: it used no chat cache
        out["context"] = total
        ts = _ts(d.get("timestamp"))
        if ts is None or now - ts < CACHE_TTL_S:
            out["warm"][fam] = total
    return out


def prices(fam: str, context: int, overrides: dict | None = None) -> dict:
    key = "haiku_long" if fam == "haiku" and context > HAIKU_LONG_AT else fam
    return {**PRICES[key], **((overrides or {}).get(key) or {})}


def _steps(steps) -> int:
    """How many model requests a turn is counted as: STEPS unless a measured figure is given (read_steps)."""
    try:
        n = int(round(float(steps)))
    except (TypeError, ValueError):
        return STEPS
    return max(1, min(MAX_STEPS, n))


def turn_cost(fam: str, usage: dict, new_tokens: int = 0, overrides: dict | None = None, steps=None) -> float:
    """Estimated US$ for one typical turn of this chat on model family `fam`. steps: the requests a turn of this chat
    really takes (read_steps), instead of the fixed STEPS; None keeps the old estimate exactly."""
    context = (usage.get("context") or NEW_CHAT_CONTEXT) + max(0, int(new_tokens))
    p = prices(fam, context, overrides)
    warm = int(usage.get("warm", {}).get(fam) or 0)
    if not usage.get("context"):
        warm = max(warm, SHARED_PREFIX)  # a new chat: the shared start of the context is already cached
    warm = min(warm, context)
    first = warm * p["read"] + (context - warm) * p["write"]
    rest = (_steps(steps) - 1) * context * p["read"]
    return round((first + rest + OUTPUT * p["out"]) / 1e6, 5)


def lean_cost(fam: str, prompt_tokens: int, overrides: dict | None = None) -> float:
    """US$ for a lean answer: his message and a short system prompt, nothing cached, a typical reply."""
    p = prices(fam, 0, overrides)
    return round(((max(0, int(prompt_tokens)) + LEAN_SYSTEM_TOKENS) * p["in"] + OUTPUT * p["out"]) / 1e6, 6)


def all_costs(usage: dict, new_tokens: int = 0, overrides: dict | None = None) -> dict:
    costs = {f: turn_cost(f, usage, new_tokens, overrides) for f in FAMILIES}
    for f in ("haiku", "sonnet"):
        costs[f"lean_{f}"] = lean_cost(f, new_tokens, overrides)
    return costs


# Rule 108: before a switch that makes Claude re-read a cached chat, say what it costs once against
# staying, and whether it pays back. RS_PER_USD is the rupee rate used everywhere in Relay (budget.py).
RS_PER_USD = 88
REMAINING_TURNS = 5          # "a few messages": a switch that wins its re-read back within this many is fine


def read_steps(transcript_path: str | None, last: int = STEPS_TURNS) -> int | None:
    """The median number of model requests in the last `last` finished turns of this chat (a turn = from one typed
    message to the next), or None when fewer than MIN_STEPS_TURNS turns can be read. Counts only, no text is kept.
    Research (2 Dec 2026): STEPS is 2, while a real Code turn with tools takes 10 or more requests, so a switch to a
    cheaper model wins its re-read back far sooner than the fixed figure says. Used only when asked for (config
    "switch": {"real_steps": true}); the default path never calls this."""
    if not transcript_path or not os.path.exists(transcript_path):
        return None
    try:
        with open(transcript_path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            tail = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    turns, seen, started = [], set(), False
    for line in tail:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("isSidechain"):
            continue
        msg = d.get("message") if isinstance(d.get("message"), dict) else {}
        if d.get("type") == "user":
            c = msg.get("content")
            typed = isinstance(c, str) or (isinstance(c, list) and not any(
                isinstance(b, dict) and b.get("type") == "tool_result" for b in c))
            if typed and not d.get("isMeta"):
                turns.append(0)
                started = True
            continue
        if d.get("type") != "assistant" or not started:
            continue
        mid = str(msg.get("id") or "")
        if mid.startswith("msg_hook_") or not msg.get("usage") or (mid and mid in seen):
            continue                      # one request is logged on several lines: count its id once
        seen.add(mid)
        turns[-1] += 1
    done = [n for n in turns[:-1] if n > 0] if len(turns) > 1 else []     # the last turn may still be running
    done = done[-max(1, int(last)):]
    if len(done) < MIN_STEPS_TURNS:
        return None
    done.sort()
    mid_i = len(done) // 2
    med = done[mid_i] if len(done) % 2 else (done[mid_i - 1] + done[mid_i]) / 2
    return _steps(med)


def switch_cache(usage: dict, new_tokens: int = 0, overrides: dict | None = None,
                 rs_per_usd: float = RS_PER_USD, remaining: int = REMAINING_TURNS, steps=None) -> dict:
    """{} unless the chat's current model has a warm cache. Otherwise {"from", "tokens", "to": {family: {
    stay_rs (this message, staying), switch_rs (this message, switching: the re-read), steady_rs (each later
    message on the new model), extra_rs (switch_rs - stay_rs), payback (later messages needed to win the
    extra back; None if never), worth (pays back within `remaining`)}}}. Targets already warm are left out.
    steps: the requests a turn of this chat really takes (read_steps); None = the fixed STEPS, the result as before."""
    cur = usage.get("last_model")
    warm = usage.get("warm") or {}
    if not cur or not warm.get(cur) or not usage.get("context"):
        return {}
    rs = lambda usd: round(usd * rs_per_usd, 2)  # noqa: E731
    stay = turn_cost(cur, usage, new_tokens, overrides, steps)
    out = {"from": cur, "tokens": int(warm[cur]), "to": {}}
    if steps is not None:
        out["steps"] = _steps(steps)
    for fam in FAMILIES:
        if fam == cur or warm.get(fam):
            continue
        first = turn_cost(fam, usage, new_tokens, overrides, steps)
        steady = turn_cost(fam, {**usage, "warm": {**warm, fam: usage["context"] + max(0, int(new_tokens))}},
                           new_tokens, overrides, steps)
        extra, save = first - stay, stay - steady
        payback = 0 if extra <= 0 else (math.ceil(extra / save) if save > 0 else None)
        out["to"][fam] = {"stay_rs": rs(stay), "switch_rs": rs(first), "steady_rs": rs(steady),
                          "extra_rs": rs(extra), "payback": payback,
                          "worth": payback is not None and payback <= remaining}
    return out
