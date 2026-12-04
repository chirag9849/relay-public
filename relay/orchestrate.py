"""Relay v4.2: split advice (rule 77). When a message looks like it holds several independent pieces of work,
suggest helpers in open words (rule 121). Whether to suggest at all is judged by comparing two estimates:
- one model does every part in turn (the usual way), and
- a stronger orchestrator (Opus, or Fable when that was picked) plans the parts and checks the results, while
  cheaper helpers (Sonnet, or Haiku for mechanical work) do the parts at the same time.
Helpers only exist in the Code tab (Claude Code subagents), so a Chat tab card says "in the Code tab".

Every number here is an estimate from the constants below and turn_cost's prices. advise() never raises and
returns None when splitting would not help (too few parts, parts that depend on each other, helpers not sure
enough, or no saving and no speed-up).
"""
from __future__ import annotations

import math
import re

ELIGIBLE = {"coding_agentic", "debugging", "deliverable", "analysis_reasoning", "finance_valuation",
            "research_current", "rewrite_edit", "translate", "factual_qa", "planning_personal", "unknown"}
MECHANICAL = {"rewrite_edit", "translate", "factual_qa"}   # Haiku helpers are enough when it is sure
MIN_PARTS = 3
MAX_PARTS = 8          # an estimate past this many parts is guesswork
PARALLEL = 4           # helpers running at once
HELPER_OK = 0.75       # a helper below this confidence would hurt the result
MIN_SAVING = 0.15      # worth showing at 15% cheaper, or
MIN_SPEEDUP = 1.5      # 1.5 times faster

# Rough sizes of one part (estimates, owner can tune in config "split").
PART_READ = 6_000      # tokens a part reads (files, docs)
PART_OUT = 2_500       # tokens a part writes (code or text, thinking included)
PART_STEPS = 4         # tool-call steps a part takes
HELPER_BASE = 30_000   # a helper's own start (system prompt, tools), not cached on its first step; measured
                       # 27 Nov: a fresh subagent used about 70,000 tokens in all for one short question
PLAN_OUT = 1_500
REVIEW_OUT = 1_000
SUMMARY = 600          # tokens each helper's report adds to the orchestrator's context
SPEED = {"haiku": 160, "sonnet": 90, "opus": 55, "fable": 40}   # output tokens a second, rough
STEP_S = 3.0           # seconds of overhead per step

# What he sees and what "Add to my message" appends (rule 121). Left open on purpose: Relay sees only this one
# message, so it must not fix how many helpers, which models or who plans. Claude, with the whole chat, decides.
TITLE = "Helpers could speed this up"
GAIN = "Subagents may do parts of it at the same time"
ADDS = "Adds: ask Claude to use subagents where they fit."
HOW = ("Run multiple subagents, on whichever models fit, to complement this where it helps, and check what they "
       "return. Split only the parts that are truly independent and each real work, and give each subagent the "
       "shared brief and my test rule (run each test once, twice at most).")
FIRST = "Answer the questions and do any research first, then split the building."   # put before HOW when it applies

ADDED_RE = re.compile("(?:" + r"\s+".join(map(re.escape, FIRST.split())) + r"\s+)?"
                      + r"\s+".join(map(re.escape, HOW.split())))


def strip_added(text):
    """The message without the sentences "Add to my message" appends, so Relay never routes on its own words
    (28 Nov: they turned the suggestion into Fable max). Their spacing may have changed. Anything that is not a
    string comes back as it is."""
    if not isinstance(text, str) or "subagents" not in text:   # one word of HOW: skips the search on most messages
        return text
    out, found = ADDED_RE.subn("", text)
    return out.rstrip() if found else text


LIST_RE = re.compile(r"\s*(\d{1,2}[.)]|[-*•])\s+(\S.*)")
# A bullet is a job when it starts with an action verb (also after "please", "can you" or "Page name:"), or says
# early on what something should do or how it is broken. Other bullets are mostly fields or details of one thing.
ACTION_RE = re.compile(
    r"(?:^|:\s)\s*(?:(?:please|also|and|then|now|first|next|(?:can|could|would) (?:you|we)|we (?:need|want|have) to|"
    r"i (?:need|want|would like) (?:you )?to|let['’]?s)[\s,]+)*"
    r"(?:add|allow|analy[sz]e|answer|audit|build|calculate|change|check|clean|collect|compare|connect|convert|"
    r"create|debug|delete|deploy|design|disable|document|draft|enable|ensure|explain|export|find|fix|generate|"
    r"give|handle|hide|highlight|implement|import|improve|include|install|integrate|investigate|keep|let|list|"
    r"make|measure|merge|move|plan|prepare|proofread|publish|put|read|redo|refactor|remove|rename|replace|"
    r"research|review|rewrite|run|save|send|set|show|sort|split|stop|summari[sz]e|support|test|tidy|track|"
    r"translate|update|use|verify|write)\b", re.I)
CUE_RE = re.compile(r"\b(?:should(?:n['’]?t)?|must|needs?|has to|have to|crash(?:es|ed)?|fails?|failing|broken|breaks|"
                    r"not working|does (?:not|nothing)|doesn['’]?t|won['’]?t|can(?:not|['’]t)|is(?: not|n['’]t))\b",
                    re.I)
# Research or a base that the building depends on. Only counts when the message also asks for something to be built.
BASE_RE = re.compile(r"\b(?:research|find out|investigate|base ?line|base ?point|"
                     r"before (?:you |we )?(?:build|start|cod|writ|chang|mak)\w*|"
                     r"compare\b[^.?!\n]{0,40}?\b(?:against|(?:with|to) (?:it|that)))\b", re.I)
QUESTION_RE = re.compile(r"(?:^|(?<=[.?!:]))[\s*•\d.)-]*(?:(?:and|so|also|but) )?(?:what|which|why|how|where|who|when|"
                         r"is|are|does|do|did|has|have|should)\b[^.?!\n]*\?", re.I | re.M)
BUILD_RE = re.compile(r"\b(?:build|building|make|create|add|implement|write|fix|design|change|update|improve|develop|"
                      r"redo|rewrite|set up)\b", re.I)
FILE_RE = re.compile(r"\b[\w./\\-]{1,200}\.(?:py|js|ts|tsx|jsx|md|json|html|css|ps1|sql|java|go|rs|cs|cpp|c|yaml|yml|"
                     r"toml|txt|csv|xlsx|docx|pptx|pdf)\b", re.I)
EACH_RE = re.compile(r"\b(?:for each|each of|every one of|all (?:the |of the )?\d+|across all|in bulk|batch)\b", re.I)
PARALLEL_RE = re.compile(r"\b(?:in parallel|at the same time|simultaneously|sub-?agents?|split (?:it|this|the work))\b",
                         re.I)
SEQUENCE_RE = re.compile(r"\b(?:then|after that|afterwards|once (?:that|it|this)|based on (?:that|the result)|"
                         r"depending on|step by step)\b", re.I)


def _is_job(item: str) -> bool:
    body = re.sub(r"^(?:\[[ xX]?\]\s*)?[*_`\"']*", "", item)
    return bool(ACTION_RE.search(" ".join(body.split()[:8])) or CUE_RE.search(" ".join(body.split()[:12])))


def count_list_parts(text: str) -> int:
    """Numbered items and job bullets count one each; a run of other bullets counts as one together."""
    parts, in_run = 0, False
    for line in text.splitlines():
        if not line.strip():
            continue
        m = LIST_RE.match(line)
        plain = bool(m) and not m.group(1)[0].isdigit() and not _is_job(m.group(2))
        if m and not (plain and in_run):
            parts += 1
        in_run = plain
    return parts


def needs_answers_first(text: str) -> bool:
    """True when building waits on research, a base to compare against, or two or more real questions."""
    t = str(text or "")[:20_000]
    return bool(BUILD_RE.search(t)) and (bool(BASE_RE.search(t)) or len(QUESTION_RE.findall(t)) >= 2)


def count_parts(text: str, files: int = 0) -> tuple[int, bool, bool]:
    """(parts, said_parallel, sequence_words) found in the message."""
    t = str(text or "")[:20_000]
    listed = count_list_parts(t)
    named = len({m.group(0).lower() for m in FILE_RE.finditer(t)})
    parts = max(listed, named, int(files or 0))
    if parts < MIN_PARTS and EACH_RE.search(t):
        parts = max(parts, MIN_PARTS)
    said = bool(PARALLEL_RE.search(t))
    seq = len(SEQUENCE_RE.findall(t))
    return parts, said, seq >= 2 or (seq == 1 and not said and listed < MIN_PARTS)


def _p(turn_cost, model, context, cfg):
    return turn_cost.prices(model, context, (cfg or {}).get("prices"))


def single_usd(model: str, n: int, context: int, turn_cost, cfg=None) -> float:
    total = 0.0
    for i in range(n):
        ctx = context + i * (PART_READ + PART_OUT)
        p = _p(turn_cost, model, ctx, cfg)
        total += PART_STEPS * ctx * p["read"] + PART_READ * p["write"] + PART_OUT * p["out"]
    return total / 1e6


def split_usd(orch: str, helper: str, n: int, context: int, turn_cost, cfg=None) -> float:
    p = _p(turn_cost, orch, context, cfg)
    plan = 2 * context * p["read"] + PLAN_OUT * p["out"]
    after = context + PLAN_OUT + n * SUMMARY
    p2 = _p(turn_cost, orch, after, cfg)
    review = 2 * after * p2["read"] + n * SUMMARY * p2["write"] + REVIEW_OUT * p2["out"]
    h_ctx = HELPER_BASE + PART_READ + PART_OUT
    h = _p(turn_cost, helper, h_ctx, cfg)
    one = (HELPER_BASE * h["write"] + (PART_STEPS - 1) * h_ctx * h["read"] + PART_READ * h["write"]
           + PART_OUT * h["out"])
    return (plan + review + n * one) / 1e6


def part_seconds(model: str) -> float:
    return PART_OUT / SPEED[model] + PART_STEPS * STEP_S


def single_seconds(model: str, n: int) -> float:
    return n * part_seconds(model)


def split_seconds(orch: str, helper: str, n: int) -> float:
    return (PLAN_OUT / SPEED[orch] + STEP_S) + math.ceil(n / PARALLEL) * part_seconds(helper) \
        + (REVIEW_OUT / SPEED[orch] + STEP_S)


def _conf(options: dict, model: str) -> float:
    o = (options or {}).get(model)
    c = o.get("conf") if isinstance(o, dict) else None
    return float(c) if isinstance(c, (int, float)) and not isinstance(c, bool) else 0.0


def pick_team(category: str, options: dict, rec) -> tuple[str, str] | None:
    """(orchestrator, helper) or None when no helper is sure enough. The orchestrator is the model the message
    would run on anyway (Sonnet, Opus or Fable); helpers are never dearer than it."""
    if rec not in ("sonnet", "opus", "fable"):
        return None
    if (category in MECHANICAL or _conf(options, "haiku") >= 0.85) and _conf(options, "haiku") >= HELPER_OK:
        return rec, "haiku"
    if _conf(options, "sonnet") >= HELPER_OK:
        return rec, "sonnet"
    return None


def advise(text: str, category: str, options: dict, rec, req: dict | None = None, cfg: dict | None = None,
           rate: float = 88.0) -> dict | None:
    """Split advice for this message, or None when splitting would not help."""
    try:
        import turn_cost
        req = req or {}
        if category not in ELIGIBLE:
            return None
        if strip_added(text) != text:
            return None   # helpers are already asked for
        files = len(req.get("files")) if isinstance(req.get("files"), list) else 0
        n, said, seq = count_parts(text, files)
        if n < MIN_PARTS and not (said and n >= 2):
            return None
        if seq and not said:
            return None   # the parts depend on each other: one model in turn is right
        team = pick_team(category, options, rec)
        if not team:
            return None
        orch, helper = team
        if orch == helper and n < MIN_PARTS:
            return None   # the same model gains nothing but time, so "in parallel" alone is not enough for 2 parts
        n = min(n, MAX_PARTS)
        context = int(req.get("chat_tokens") or 0) or turn_cost.NEW_CHAT_CONTEXT
        one = single_usd(orch, n, context, turn_cost, cfg) * rate
        two = split_usd(orch, helper, n, context, turn_cost, cfg) * rate
        t1, t2 = single_seconds(orch, n), split_seconds(orch, helper, n)
        saving = (one - two) / one if one > 0 else 0.0
        speedup = t1 / t2 if t2 > 0 else 1.0
        if saving < MIN_SAVING and speedup < MIN_SPEEDUP and not said:
            return None
        return {"parts": n, "orchestrator": orch, "helper": helper,
                "single": {"model": orch, "cost_inr": round(one, 2), "seconds": round(t1)},
                "split": {"cost_inr": round(two, 2), "seconds": round(t2)},
                "saving_pct": round(saving * 100), "speedup": round(speedup, 1),
                "title": TITLE, "gain": GAIN, "adds": ADDS, "text": f"{TITLE}. {GAIN}.",
                "how": f"{FIRST} {HOW}" if needs_answers_first(text) else HOW,
                "where": "code_tab", "basis": "estimate"}
    except Exception:
        return None
