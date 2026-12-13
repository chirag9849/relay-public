"""Relay router for Claude Code: a UserPromptSubmit hook (rules 28 to 32).

Runs before Claude reads each message the owner types. The rules answer in well under a
second and it fails open (prints nothing) on any error. Relay v3: for the first message of a
chat, or a message the rules are unsure about (default mode only, never sensitive text), it asks
Haiku 5.5 through the Anthropic API (smart_route.classify, 2.5 s limit, monthly budget cap);
if Haiku answers in time its model and effort become the pick and the turn file says
router "haiku", otherwise the rules stand and it says "rules".

What it adds to Claude's context, as a short note:
  - the routing mode for this chat: free (free models where good enough), decider (Claude
    only, Haiku or Sonnet) or claude (his selected model, no routing); a new chat asks him;
  - a task id, the task type, whether it holds sensitive data, Relay's learned suggestion;
  - whether the testing period is on (cheap answer and Claude's answer side by side).
It also catches mode commands ("mode free", "mode decider", "mode claude", "mode default
free") and one-word ratings ("good", "best", "worst", "same", "1" to "5") and records them.

Register in ~/.claude/settings.json under hooks.UserPromptSubmit (command type).
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

if sys.platform == "darwin":   # python.org Python has no CA bundle: use the one the installer exported (no-op elsewhere)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        import macos_ssl
        macos_ssl.ensure_ca()
    except Exception:
        pass


RELAY_DIR = Path(__file__).resolve().parent.parent
if str(RELAY_DIR) not in sys.path:
    sys.path.insert(0, str(RELAY_DIR))

DATA_DIR = Path(os.environ.get("RELAY_DATA_DIR") or (RELAY_DIR / "data"))
STATE_PATH = DATA_DIR / "hook_state.json"
MODES = ("free", "decider", "claude")
MODE_LABELS = {
    "free": "Cheapest good model (free cloud, Haiku or Sonnet)",
    "decider": "Claude decider (Haiku or Sonnet only)",
    "claude": "My selected Claude model only",
    "ask": "Ask me before each switch to Haiku, Sonnet or Opus (the default)",
}

MODE_RE = re.compile(r"^\s*(?:/?relay\s+)?mode\s*[:=]?\s*(default\s+)?(free|decider|claude|ask)\b", re.I)
RATING_WORDS = {
    "best": "best", "great": "best", "perfect": "best", "excellent": "best",
    "good": "good", "nice": "good", "fine": "good", "ok": "ok", "okay": "ok", "meh": "ok",
    "bad": "bad", "poor": "bad", "wrong": "bad", "worst": "worst", "terrible": "worst",
    "same": "same", "equal": "same", "free better": "free_better", "claude better": "claude_better",
    "both bad": "both_bad", "5": "best", "4": "good", "3": "ok", "2": "bad", "1": "worst",
}
# Same words as before (2 Dec 2026), written so no two whitespace runs sit side by side: the old form backtracked
# cubically on a long run of spaces and could hold the hook past its 5 s limit.
RATING_RE = re.compile(
    r"^\s*(?:(?:rate|rating|feedback)\s*)?(?:[:=]\s*)?(" + "|".join(sorted(map(re.escape, RATING_WORDS), key=len, reverse=True))
    + r")\s*(?:[.!]+\s*)?$", re.I)
RATING_ASKED_RE = re.compile(r"^\s*(?:rate|rating|feedback)\b", re.I)
# Measured 27 Nov 2026: a fresh subagent used about 70,000 tokens to answer one short question.
SUBAGENT_COST = ("A subagent costs about 70,000 tokens just to start, so for a short answer (a question, an "
                 "explanation, a rewrite) answer yourself instead; in the testing period that counts as no "
                 "comparison.")
PRIVATE_PERSON_RE =re.compile(r"/(asha|meera)-mode\b", re.I)


def load_state(path: Path | None = None) -> dict:
    path = path or STATE_PATH
    for _ in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except PermissionError:      # another chat is replacing it this instant
            time.sleep(0.02)
        except (OSError, ValueError):
            break
    return {"sessions": {}, "default_mode": None}


LOCK_WAIT_S = 0.5          # the longest a turn waits for another turn's write (then it writes anyway: fail open)


class _held:
    """One writer at a time for a state file, across processes (filelock: msvcrt on Windows, fcntl elsewhere). Waits at
    most LOCK_WAIT_S; if the lock cannot be had (busy, no filelock, an odd file system) the write goes on without it,
    as before 4 Dec 2026: a turn is never blocked or broken by the lock."""

    def __init__(self, path: Path, wait_s: float | None = None):
        self.lock_path = path.with_name(path.name + ".lock")
        self.wait_s = LOCK_WAIT_S if wait_s is None else wait_s
        self.handle = self.mod = None
        self.locked = False

    def __enter__(self):
        try:
            import filelock
            self.mod = filelock
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            self.handle = open(self.lock_path, "a+b")
            end = time.monotonic() + self.wait_s
            while True:
                try:
                    filelock.try_lock(self.handle)
                    self.locked = True
                    break
                except OSError:
                    if time.monotonic() >= end:
                        break
                    time.sleep(0.01)
        except Exception:
            pass
        return self

    def __exit__(self, *exc):
        try:
            if self.locked:
                self.mod.unlock(self.handle)
        except Exception:
            pass
        try:
            if self.handle is not None:
                self.handle.close()
        except Exception:
            pass
        return False


def _tmp_for(path: Path) -> Path:
    """A temp name no other process or thread uses at the same time."""
    import threading
    return path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")


def save_state(state: dict, path: Path | None = None, keep: int = 300, session: str | None = None,
               default: bool = False) -> None:
    """session: only this chat's part is written (and the default mode, when default), so chats used at the same time
    do not undo each other. The read, merge and write happen under one lock (4 Dec 2026: two turns that overlapped
    could each read the file, then the later write dropped the other chat's part)."""
    path = path or STATE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    with _held(path):
        _save_state(state, path, keep, session, default)


def _save_state(state: dict, path: Path, keep: int, session: str | None, default: bool) -> None:
    if session is not None:
        disk = load_state(path)
        disk.setdefault("sessions", {})[session] = state["sessions"][session]
        if default:
            disk["default_mode"] = state.get("default_mode")
        state = disk
    sessions = state.get("sessions", {})
    if len(sessions) > keep:  # forget the oldest chats
        for sid in sorted(sessions, key=lambda s: sessions[s].get("ts", 0))[: len(sessions) - keep]:
            sessions.pop(sid, None)
    tmp = _tmp_for(path)
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    for left in (4, 3, 2, 1, 0):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:      # another chat is reading it
            if not left:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.02)


def parse_mode(prompt: str):
    if len(prompt.strip()) > 40:           # checked first: the pattern is slow on a long run of spaces
        return None
    m = MODE_RE.match(prompt)
    if not m:
        return None
    return m.group(2).lower(), bool(m.group(1))


def parse_rating(prompt: str):
    m = RATING_RE.match(prompt)
    if not m:
        return None
    return RATING_WORDS[m.group(1).lower()]


def _learning(config: dict):
    import learning  # noqa: WPS433 (lazy: the hook must not die if it is missing)
    return learning, learning.Learning(DATA_DIR / "learning.db", config=config)


def _config() -> dict:
    try:
        if str(RELAY_DIR) not in sys.path:
            sys.path.insert(0, str(RELAY_DIR))
        import config_file                       # config.json with config.local.json over it, as the server reads it
        return config_file.load(RELAY_DIR, strict=False)
    except (OSError, ValueError):
        return {}


def _sensitive(text: str) -> list[str]:
    try:
        import privacy
        return sorted({f.get("kind", "?") for f in privacy.scan(text, privacy.load_terms())})
    except Exception:
        return []


def instructions(mode: str, task: int | None, category: str, rec: dict, sensitive: list[str],
                 shadow: bool, session: str) -> str:
    tid = task if task is not None else "none"
    target = rec.get("target", "claude")
    head = (f"[Relay router] task #{tid} | type: {category} | mode: {mode} | suggestion: {target} "
            f"({rec.get('reason', '')}) | sensitive: {', '.join(sensitive) if sensitive else 'no'} | "
            f"testing period: {'ON' if shadow else 'off'}")
    if mode == "claude":
        return head + "\nMode claude: do the task yourself with the current model. No delegation, no rating question."
    lines = [head, "How to act (the user's Relay rules; they chose this mode, so no permission question is needed):"]
    if mode == "free" and target not in ("local", "cloud"):
        lines += [
            (f"- Suggestion {target}: only for a heavy job (reading several files, long searches, multi-step "
             f"work, a long document) run it, or its self-contained part, with a subagent on that model "
             f"(Agent with model \"{target}\") and check it. {SUBAGENT_COST}" if target in ("haiku", "sonnet")
             else "- Suggestion claude: do it yourself."),
            "- If nothing is delegable (most follow-ups inside a build), just do it yourself; no Relay call needed.",
        ]
        if sensitive:
            lines.append("- It holds sensitive details: never use Relay's cloud tier; Claude models are fine.")
    elif mode == "free":
        lines += [
            f"- If the suggestion is local or cloud and the work is self-contained (answerable from the "
            f"text and files alone, without this chat's context or editing the user's repo), call relay `delegate` "
            f"with task_id={tid}, tier=\"{target if target in ('local', 'cloud') else 'cloud'}\", the complete "
            f"task in `prompt` and file paths in `files`. For a bigger job, delegate only the self-contained "
            f"parts (summaries, drafts, rewrites, explanations) and do the rest yourself.",
            "- If nothing is delegable (most follow-ups inside a build), just do it yourself; no Relay call "
            "and no mention of Relay needed.",
        ]
        if sensitive:
            lines.append("- It holds sensitive details: never use tier cloud; local only, or do it yourself.")
    else:  # decider
        lines += [
            f"- Claude models only, never local or cloud Relay tiers. If the suggestion is haiku or sonnet "
            f"and the work (or a clear part of it) is a heavy job that can be handed off, run it with a subagent "
            f"on that model (Agent with model \"{target if target in ('haiku', 'sonnet') else 'sonnet'}\": "
            f"Explore or quick-edit for haiku, builder for sonnet) and check the result. {SUBAGENT_COST} If the "
            f"suggestion is claude, do it yourself.",
            f"- When a subagent did the work, call relay `record_comparison` with task_id={tid}, candidate=the "
            f"model used, and your verdict on its work (same, claude_better, both_bad). Otherwise no Relay call.",
        ]
    if shadow:
        lines += [
            "- Testing period ON: whenever a free model or a cheaper Claude model answered, also write your own "
            "answer. Show both, under the headings \"Free model (<tier> <model>)\" (or \"<Haiku/Sonnet> answer\") "
            "and \"Claude (<your model>)\". Judge them yourself with relay `record_comparison` (verdict "
            "free_better, same, claude_better or both_bad, with a one-line reason). Then ask the user with "
            "AskUserQuestion \"Which answer was better?\" with options \"Free model\", \"About the same\", "
            "\"Claude\", \"Both bad\", and pass the user's pick to relay `feedback` (free_better, same, claude_better, "
            "both_bad) with the same task_id.",
        ]
    else:
        lines.append("- When a free or cheaper model answered, end with one line: \"Rate this: best, good, ok, bad "
                     "or worst (just reply with the word).\"")
    lines.append(f"- The user can type \"mode free\", \"mode decider\" or \"mode claude\" any time (session {session}).")
    return "\n".join(lines)


TURN_DIR_NAME = "turn_model"
EVENTS_DIR_NAME = "mod_events"
# A reply that only answers the last turn: it stays on the model that gave that turn.
FOLLOW_RE = re.compile(r"^\s*(yes|yeah|yep|yup|ok|okay|sure|go on|go ahead|do it|done|continue|next|proceed|"
                       r"sounds good|perfect|great|thanks|thank you|no|nope|the (first|second|third|other) one|"
                       r"option \d|haan|theek hai)\b", re.I)
MODEL_NAMES = {"haiku": "Haiku", "sonnet": "Sonnet", "opus": "Opus", "fable": "Fable", "top": "your top model"}
# Why Relay suggests a model, shown in the app's question to him (rule 45).
WHY = {
    "chat": "this is a short chat message", "factual_qa": "this looks like a quick question",
    "rewrite_edit": "this is a rewrite", "summarise_extract": "this is a summary or extraction",
    "translate": "this is a translation", "brainstorm": "this is a list of ideas",
    "writing_long": "this is a piece of writing", "simple_code": "this is a small piece of code",
    "explain_concept": "this is an explanation", "analysis_reasoning": "this needs some analysis",
    "research_current": "this needs research", "debugging": "this is debugging",
    "coding_agentic": "this is app building or PC work", "planning_personal": "this is planning",
    "file_document": "this works on a file", "deliverable": "this is a deck, assignment or case answer",
    "finance_valuation": "this is finance or valuation work", "legal_medical": "this is legal or medical",
}


# Rule 46: a self-contained simple message can be answered lean, with only the message and his style
# rules (about 1,000 tokens instead of Claude Code's 100,000). Not for work that needs tools, files, the
# web, the chat so far, or one of his skills (decks, job descriptions, LinkedIn posts, case work).
LEAN_TYPES = {"chat", "factual_qa", "translate", "rewrite_edit", "summarise_extract", "brainstorm",
              "simple_code", "explain_concept", "writing_long"}
SKILL_WORK_RE = re.compile(r"\b(linkedin|deck|slides?|jd|job description|case comp|case study|street read|"
                           r"newspaper|mock interview|cv|resume|cover letter|pitch|valuation|assignment)\b", re.I)


def lean_ok(category: str, text: str, needs_ctx: bool, model) -> bool:
    return (model in ("haiku", "sonnet") and not needs_ctx and category in LEAN_TYPES and len(text) < 8000
            and not SKILL_WORK_RE.search(text))


SERIOUS_WHY = "this sounds medically serious, so the strongest model is worth it"


def is_serious_medical(text: str) -> bool:
    """learning.looks_serious_medical (owner, 28 Nov 2026: such a message gets Opus on every path). Never raises."""
    try:
        import learning  # noqa: WPS433 (lazy: the hook must not die if it is missing)
        return bool(learning.looks_serious_medical(text))
    except (ImportError, AttributeError):
        return False


CONF_OK = 0.85  # the cheapest model at least this sure is recommended (rule 47)
CHIP_ALIVE_S = 30  # the desk helper writes data/deskhelper_alive.json every few seconds while it runs


def code_chip_active(config: dict, now: float | None = None) -> bool:
    """Phase 2 (rule 68): config code_tab.chip is on, the desk helper is running (fresh heartbeat) and it
    could read the Code tab's prompt box when it last looked (code_ok). Running is not enough: if it cannot
    see the box it shows no chip, so this is False and the pick goes to the relay-router mod as it does
    without a chip. The chip is drawn on the desktop app only, so a terminal chat (CLAUDE_CODE_ENTRYPOINT
    cli) never counts on it."""
    if not bool((config.get("code_tab") or {}).get("chip", False)):
        return False
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT", "claude-desktop") != "claude-desktop":
        return False
    now = time.time() if now is None else now
    try:
        beat = DATA_DIR / "deskhelper_alive.json"
        if now - beat.stat().st_mtime >= CHIP_ALIVE_S:
            return False
        data = json.loads(beat.read_text(encoding="utf-8-sig"))
        return isinstance(data, dict) and data.get("code_ok") is True
    except (OSError, ValueError):
        return False


def plan_options(category: str, text: str, usage: dict, needs_ctx: bool, learn, learning_mod,
                 config: dict) -> tuple[str, dict]:
    """Rule 47: for Haiku, Sonnet and Opus, how sure Relay is (learning.confidence), the effort it
    would use, the turn's cost (lean when allowed) and whether it would answer lean. The recommendation
    is the cheapest model at least CONF_OK sure, else the surest."""
    words = len(text.split())
    is_lean = lean_ok(category, text, needs_ctx, "haiku")
    try:  # lean evidence counts only for a message that would be answered lean
        stakes = bool(getattr(learning_mod, "looks_high_stakes", lambda t: False)(text))
        short_med = category == "legal_medical" and bool(
            getattr(learning_mod, "looks_short_medical", lambda t: False)(text))
        try:
            conf = learn.confidence(category, words, lean=is_lean, stakes=stakes, short_medical=short_med)
        except TypeError:  # learning.py without short_medical
            conf = learn.confidence(category, words, lean=is_lean, stakes=stakes)
    except TypeError:  # older learning.py
        conf = learn.confidence(category, words)
    costs = _costs(usage, text, config)
    options = {}
    for m in ("haiku", "sonnet", "opus"):
        lean = m != "opus" and lean_ok(category, text, needs_ctx, m)
        options[m] = {"conf": conf[m]["conf"], "checks": conf[m]["checks"],
                      "effort": learning_mod.effort_for(m, category, text, lean=lean),
                      "cost": costs.get(f"lean_{m}" if lean else m), "lean": lean}
    sure = [m for m in options if options[m]["conf"] >= CONF_OK]
    if sure:
        rec = min(sure, key=lambda m: options[m]["cost"] if options[m]["cost"] is not None else 9e9)
    else:
        rec = max(options, key=lambda m: options[m]["conf"])
    if is_serious_medical(text):  # whatever the learned evidence says
        rec = "opus"
    return rec, options


def decide_ask_mode(text: str, first: bool, needs_ctx: bool, usage: dict, sess: dict, plan_rec, options: dict,
                    learning_mod, category: str = "") -> tuple:
    """Default-mode policy, tuned on his 405 labelled history prompts (rules 45, 47, 48).
    Returns (model or None, ask him first, why or None).
    - A serious medical message is offered Opus, wherever in the chat it comes.
    - A short reply to the last answer stays on the model that gave it.
    - A message that leans on this chat continues on the chat's model, with no question: switching mid-chat
      makes the new model re-read the whole chat, and his labels wanted the chat's model for these. Two
      exceptions: he says an earlier fix failed (offer Opus), or the chat is on Haiku and Haiku is not sure
      enough for this kind of task (offer the three options).
    - Anything else (a chat's first message, or a new self-contained question) gets the three options."""
    if is_serious_medical(text):
        return "opus", True, SERIOUS_WHY
    last = usage.get("last_model") or sess.get("last_model")
    if not first and len(text.split()) <= 8 and FOLLOW_RE.match(text) and last:
        return last, False, "this continues the last answer"
    if not first and needs_ctx:
        if learning_mod.looks_stuck(text):
            return "opus", True, "an earlier fix did not work, so the strongest model is worth it"
        if learning_mod.looks_big(text, category):
            return "opus", True, "this is a big, many-part request"
        if last == "haiku" and options.get("haiku", {}).get("conf", 1.0) < CONF_OK:
            return plan_rec, bool(plan_rec), None
        if last:
            return last, False, "this continues the work in this chat"
        return None, False, None  # no record of the chat's model: leave it on his
    return plan_rec, bool(plan_rec), None


def is_short_reply(text: str) -> bool:
    return len(text.split()) <= 8 and bool(FOLLOW_RE.match(text))


def wants_haiku(text: str, first: bool, plan_rec, options: dict, ask: bool, turn_model) -> bool:
    """Relay v3 (rule 49, spec G1): the Haiku API router classifies the first message of every chat, and any
    message where the rules' own recommendation is under CONF_OK. Short replies, follow-ups that stay on the
    chat's model and failed-fix or big-request offers (already decided by rule 48) never call it."""
    if not plan_rec or not ask or turn_model != plan_rec or (not first and is_short_reply(text)) or is_serious_medical(text):
        return False
    return bool(first) or options.get(plan_rec, {}).get("conf", 1.0) < CONF_OK


def haiku_pick(text: str, ctx: dict, config: dict, smart=None) -> dict | None:
    """Ask Haiku (smart_route.classify, 2.5 s limit) and return its answer or None; never raises, and sensitive
    text is never sent (the classifier checks too)."""
    try:
        if smart is None:
            import smart_route as smart  # noqa: WPS433 (lazy: the hook must not die if it is missing)
        limit = float((config.get("smart_router") or {}).get("hook_timeout", 2.5))
        return smart.classify(text, ctx, config, timeout=limit)
    except Exception:
        return None


def apply_haiku(answer: dict, options: dict) -> tuple[dict, str, str | None]:
    """Haiku's model and effort become the recommendation. Returns (options, model, why)."""
    options = {m: dict(v) for m, v in options.items()}
    m = answer["model"]
    cur = options.get(m, {})
    options[m] = {**cur, "conf": answer["confidence"], "effort": answer["effort"],
                  "lean": bool(cur.get("lean")) and m != "opus"}
    return options, m, answer.get("why") or None


def log_haiku_answer(task, answer: dict, rules_rec, rules_conf, first: bool, surface: str = "code") -> None:
    """Every Haiku answer goes to data/smart_answers.jsonl (no message text) for the weekly comparison with
    the rules (spec G3)."""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        row = {"ts": time.time(), "task": task, "surface": surface, "first": bool(first),
               "haiku": answer.get("model"), "effort": answer.get("effort"), "conf": answer.get("confidence"),
               "category": answer.get("category"), "why": answer.get("why"), "rules": rules_rec,
               "rules_conf": rules_conf, "usd": answer.get("usd"), "seconds": answer.get("seconds")}
        with open(DATA_DIR / "smart_answers.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + chr(10))
    except OSError:
        pass


FLOOR_ORDER = ("low", "medium", "high")


def opus_floor_for(text: str, info: dict, config: dict) -> str:
    """The lowest effort v5 may give Opus. "high" unless config router_v5.opus_floor is "medium" (4 Dec 2026; the code
    default stays "high", the author's config set "medium" that day), and then still "high" for hard kinds of work (learning._HARD_TYPES: coding_agentic,
    debugging, legal_medical, planning ...), high stakes, a failed fix, or a risk class. Evidence for medium: the
    30 Nov blind test (72 first messages, two judges) found Opus medium, high and extra tied with no redo; it held no
    multi-step Code work, so hard kinds keep high."""
    want = str(((config or {}).get("router_v5") or {}).get("opus_floor") or "high")
    if want != "medium":
        return "high"
    try:
        import learning  # noqa: WPS433
        hard = (info.get("class") == "risk" or info.get("named") or learning.categorize(text) in learning._HARD_TYPES
                or learning.looks_high_stakes(text) or learning.looks_stuck(text) or learning.looks_serious_medical(text))
    except Exception:
        return "high"                       # unsure: the old floor
    return "high" if hard else "medium"


def apply_v5(text: str, req: dict, rec, options: dict, config: dict, sensitive: bool = False):
    """Router v5 layer (router_v5_wire.refine): None when it is off or fails, so the old output stands."""
    try:
        if is_serious_medical(text):  # the rules' Opus and effort stand
            return None
        if not (config or {}).get("router_v5", {"enabled": True}).get("enabled", True):
            return None
        import router_v5_wire
        res = router_v5_wire.refine(text, req, rec, options, config, sensitive=sensitive)
        if res["router"] == "rules":
            return None
        # v6 eval: his 315 labelled prompts hold no Opus pick below high, yet v5's effort model gave Opus "low" for a
        # legal notice and a database migration. When v5 sets the effort on Opus, Opus keeps at least high
        # (config router_v5.opus_floor, default "high"; "medium" keeps high only for hard work: opus_floor_for).
        was = (options or {}).get("opus", {}).get("effort")
        now_e = (res["options"].get("opus") or {}).get("effort")
        floor = opus_floor_for(text, res.get("info") or {}, config)
        if now_e in ("low", "medium") and now_e != was and FLOOR_ORDER.index(now_e) < FLOOR_ORDER.index(floor):
            res = {**res, "options": {**res["options"], "opus": {**res["options"]["opus"], "effort": floor}},
                   "info": {**res["info"], "opus_floor": now_e}}
            if res["rec"] == "opus":
                res["info"]["effort"] = floor
        keep = req.get("current")
        info = res["info"]
        ruled = info.get("named") or info.get("class") in ("risk", "light")      # he named a model, or a rule settled it
        if (keep in ("haiku", "sonnet", "opus") and not req.get("first") and not ruled and is_short_reply(text)
                and res["rec"] != keep):
            # "ok go ahead" stays on the model that answered last (decide_ask_mode), but the effort v5 chose
            # still counts: a "yes" usually starts the work he just approved.
            opts = {m: dict(v) for m, v in res["options"].items()}
            effort = (opts.get(res["rec"]) or {}).get("effort")
            if effort:
                opts[keep] = {**opts.get(keep, {}), "effort": effort}
            res = {**res, "rec": keep, "options": opts, "changed": False,
                   "info": {**info, "rec": keep, "kept_model": keep}}
        return res
    except Exception:
        return None


def effort_trial(text: str, session, task, rec, options: dict, info: dict | None, category: str, config: dict | None,
                 now: float | None, surface: str | None) -> None:
    """effort_test.py, the one-week measurement of router_v5.opus_floor "medium" (switched on 4 Dec 2026): note a
    possible redo of the chat's last measured turn, then record this turn when the rule lets its kind run at medium.
    Changes no pick. Never raises."""
    try:
        import effort_test
        if not effort_test.settings(config).get("enabled"):
            return
        if session:
            effort_test.note_message(DATA_DIR, session, text, now)
        test = effort_test.apply(text, rec, options, info, config, now, DATA_DIR, opus_floor_for)
        if test:
            effort_test.record(DATA_DIR, test, task, session, surface, category, text, now)
    except Exception:
        pass


def surface_plan(req: dict, config: dict | None = None, now: float | None = None, smart=None) -> dict:
    """The pick for a message typed in the Brave extension or the desktop app (through the local server):
    the same rules as the hook, then Haiku for a first or unsure message. Returns
    {rec, ask, options, why, category, router, task, haiku, reason}. Never raises: if the learning store is
    missing it answers from the current model."""
    now = time.time() if now is None else now
    config = config if config is not None else _config()
    text = str(req.get("text") or "")[:20000]
    first = bool(req.get("first"))
    current = req.get("current") if req.get("current") in ("haiku", "sonnet", "opus") else None
    try:
        tokens = max(0, int(req.get("chat_tokens") or 0))
    except (TypeError, ValueError):
        tokens = 0
    try:
        files = max(0, int(req.get("attachments") or 0))
    except (TypeError, ValueError):
        files = 0
    rules_conf = None
    out = {"rec": current, "ask": False, "options": {}, "why": None, "category": "unknown", "router": "rules",
           "task": None, "haiku": None, "reason": None}
    if not text.strip() and not files:  # nothing to route: stay on the current model and offer no switch
        out["reason"] = "empty message"
        return out
    try:
        learning_mod, learn = _learning(config)
    except Exception:
        out["reason"] = "learning store unavailable"
        return out
    sensitive = bool(_sensitive(text))
    category = learning_mod.categorize(text)
    try:
        nc = bool(learning_mod.needs_context(text, first))
    except Exception:
        nc = False
    usage = {"context": tokens, "last_model": current, "warm": {}}
    plan_rec, options = plan_options(category, text, usage, nc, learn, learning_mod, config)
    model, ask, why = decide_ask_mode(text, first, nc, usage, {}, plan_rec, options, learning_mod, category)
    out.update(category=category, options=options, rec=model or plan_rec or current, ask=ask,
               why=why or WHY.get(category, "of the kind of task"))
    if sensitive:
        out["reason"] = "sensitive text: rules only"
    elif wants_haiku(text, first, plan_rec, options, ask, model):
        ctx = {"first": first, "current": current, "chat_tokens": tokens, "attachments": files,
               "rules_rec": plan_rec}
        answer = haiku_pick(text, ctx, config, smart)
        rules_conf = options.get(plan_rec, {}).get("conf")
        if answer:
            options, picked, why_h = apply_haiku(answer, options)
            out.update(options=options, rec=picked, ask=True, router="haiku", haiku=answer,
                       why=why_h or out["why"])
        else:
            try:
                import smart_route as _sr
                out["reason"] = _sr.LAST.get("reason") if smart is None else getattr(smart, "LAST", {}).get("reason")
            except Exception:
                out["reason"] = None
    v5 = apply_v5(text, req, out["rec"], out["options"], config, sensitive)
    if v5:
        out.update(options=v5["options"], v5=v5["info"])
        if v5["changed"]:
            out.update(rec=v5["rec"], ask=True, router=v5["router"])
    if req.get("log"):
        try:
            out["task"] = learn.log_task("extension", category, out["rec"], "ask", text, session=req.get("session"),
                                         sensitive=sensitive, shadow=False)
            if out["router"] == "haiku":
                log_haiku_answer(out["task"], out["haiku"], plan_rec, rules_conf,
                                 first, str(req.get("surface") or "extension")[:20])
            if v5:
                import router_v5_wire
                router_v5_wire.log_route(out["task"], str(req.get("surface") or "extension")[:20], first,
                                         v5["info"], DATA_DIR)
        except Exception:
            pass
    if req.get("log") and req.get("surface") != "code":
        # The opus_floor "medium" measurement (effort_test.py) records a sent chat turn here; Code turns in the hook.
        effort_trial(text, req.get("session"), out["task"], out["rec"], out["options"], out.get("v5"), category, config,
                     now, str(req.get("surface") or "extension")[:20])
    return out


def _usage(transcript_path, now: float) -> dict:
    try:
        import turn_cost
        return turn_cost.read_usage(transcript_path, now)
    except Exception:
        return {"context": 0, "last_model": None, "warm": {}}


def _costs(usage: dict, text: str, config: dict) -> dict:
    try:
        import turn_cost
        return turn_cost.all_costs(usage, new_tokens=len(text) // 3, overrides=config.get("prices"))
    except Exception:
        return {}


def _cache(usage: dict, text: str, config: dict, transcript_path=None) -> dict:
    """Rule 108: what a switch costs once when this chat's model is warm ({} when no cache is spotted).
    Config "switch": {"real_steps": true} counts a turn as the requests this chat's turns really take
    (turn_cost.read_steps) instead of the fixed 2, so the pay-back fits a chat that uses tools."""
    try:
        import turn_cost
        steps = None
        if (config.get("switch") or {}).get("real_steps") is True and transcript_path:
            steps = turn_cost.read_steps(transcript_path)
        return turn_cost.switch_cache(usage, new_tokens=len(text) // 3, overrides=config.get("prices"),
                                      rs_per_usd=float((config.get("api_budget") or {}).get("inr_per_usd", 88)),
                                      steps=steps)
    except Exception:
        return {}


def import_mod_events(learn) -> int:
    """Record what he chose in the mod's questions: a declined switch counts against that model for
    that kind of task (so Relay stops suggesting it after a few), and a Good/OK/Bad rating is an outcome."""
    d = DATA_DIR / EVENTS_DIR_NAME
    done = 0
    if not d.is_dir():
        return 0
    log = DATA_DIR / "mod_events.log"
    for p in sorted(d.glob("*.json"))[:200]:
        try:
            ev = json.loads(p.read_text(encoding="utf-8"))
            with open(log, "a", encoding="utf-8") as f:  # every choice he made, for later analysis
                f.write(json.dumps(ev) + chr(10))
            verdict = {"declined": "declined", "good": "good", "ok": "ok", "bad": "bad"}.get(
                str(ev.get("value") or ev.get("event") or "").lower())
            if verdict and ev.get("task") and learn is not None:
                learn.record_outcome(int(ev["task"]), "user", verdict, candidate=ev.get("model"),
                                     note=f"relay-router {ev.get('event')}")
                done += 1
        except Exception:
            pass
        try:
            p.unlink()
        except OSError:
            pass
    return done


def choose_turn_model(mode, category, nc, text, sess, sensitive, learn, rec, shadow):
    """Which Claude model this turn should run on (the relay-router mod applies it), or None for
    his selected model. Rule 43: Haiku and Sonnet take the small and simple turns too, with
    no subagent start-up cost. Cache sense: a Haiku turn is always cheap (its cache write costs
    less than Opus reading its own), while Sonnet only pays off when it stays for the whole chat,
    so Sonnet is chosen at a chat's start and kept, never switched to in the middle."""
    words = len(text.split())
    if is_serious_medical(text):
        sess["last_model"] = "opus"
        return "opus"
    if words <= 8 and FOLLOW_RE.match(text):
        return sess.get("last_model")  # "yes do it", "go on": stay on the model that answered last
    try:
        import learning as _lm
        if _lm.looks_high_stakes(text):  # investment notes, cover letters, case comps: stay on his model
            sess["last_model"] = None
            return None
    except (ImportError, AttributeError):
        pass
    if mode == "free" and rec.get("target") == "cloud":
        # Haiku can drive the free-cloud hand-off; in the testing period his model writes the
        # comparison answer, so it keeps the turn.
        model = None if shadow else "haiku"
    else:
        t = learn.recommend(category, "decider", sensitive=sensitive).get("target")
        if t == "haiku":
            model = "haiku"
        elif t == "sonnet":
            model = "sonnet" if (sess.get("chat_model") == "sonnet" or int(sess.get("n") or 0) <= 1) else \
                sess.get("chat_model")
            if model == "sonnet":
                sess["chat_model"] = "sonnet"
        else:
            model = None
    sess["last_model"] = model
    return model


def write_turn_model(session: str, model, task, extra: dict | None = None) -> None:
    """Leave this turn's model for the relay-router mod (read at turn.start, ignored after 2 minutes).
    extra: ask (ask him first), allow_up (may move to a stronger model), why, costs (US$ per model for
    this turn, so the mod skips a switch that would cost more), shadow (testing period)."""
    try:
        d = DATA_DIR / TURN_DIR_NAME
        d.mkdir(parents=True, exist_ok=True)
        (DATA_DIR / EVENTS_DIR_NAME).mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session)[:120]
        body = {"model": model, "task": task, "ts": time.time(), **(extra or {})}
        target = d / f"{safe}.json"
        # 4 Dec 2026: written whole (temp file, then replace), so the mod never reads half a file, and under the
        # folder's one lock (no lock file per chat): when two turns of one chat overlap, a file a later turn already
        # wrote is never replaced.
        with _held(d / "turns"):
            try:
                if json.loads(target.read_text(encoding="utf-8")).get("ts", 0) > body["ts"]:
                    return
            except (OSError, ValueError, AttributeError):
                pass
            tmp = _tmp_for(target)
            tmp.write_text(json.dumps(body), encoding="utf-8")
            for left in (4, 3, 2, 1, 0):
                try:
                    os.replace(tmp, target)
                    break
                except PermissionError:      # the mod is reading it
                    if not left:
                        tmp.unlink(missing_ok=True)
                        raise
                    time.sleep(0.02)
    except OSError:
        pass


def ask_note(task, category, model, ask) -> str:
    name = MODEL_NAMES.get(model, model)
    return (f"[Relay router] task #{task} | type: {category} | Relay's pick: {name}"
            f"{' (the app lets the user choose the model and effort first)' if ask else ''}. Whichever model you are, "
            f"answer normally with no Relay calls, and do not suggest switching models.")


def switched_note(mode, task, category, model, rec, sensitive, shadow, session) -> str:
    name = MODEL_NAMES.get(model, model)
    lines = [f"[Relay router] task #{task} | type: {category} | mode: {mode} | Relay asked the app to run this "
             f"turn on {name} (it stays on the user's model when switching would cost more) | sensitive: "
             f"{', '.join(sensitive) if sensitive else 'no'} | testing period: {'ON' if shadow else 'off'}"]
    if mode == "free" and rec.get("target") == "cloud" and not sensitive:
        lines.append(f"- Self-contained work: call relay `delegate` with task_id={task}, tier=\"cloud\", and pass on "
                     f"its answer after checking it; otherwise answer yourself.")
    else:
        lines.append("- Answer directly yourself. Use a subagent only for a genuinely heavy job.")
    # 27 Nov live test: the app's system prompt still names his chosen model, so a Haiku turn told him to
    # "switch to Sonnet or Haiku with the model picker". Relay does the switching.
    lines.append("- Whichever model you are, do not suggest switching models.")
    if shadow:
        lines.append("- Testing period ON: the app asks the user to rate switched turns itself, so do not ask.")
    else:
        lines.append("- End with one line: \"Rate this: best, good, ok, bad or worst (just reply with the word).\"")
    lines.append(f"- The user can type \"mode free\", \"mode decider\" or \"mode claude\" any time (session {session}).")
    return "\n".join(lines)


_SPLIT: dict = {}


def split_line(advice: dict | None) -> str:
    """One line for Claude when the message splits well into parallel helpers (rule 77)."""
    if not advice:
        return ""
    return (f"\n- Splits well ({advice.get('parts')} independent parts): {advice.get('how')} Relay estimate: "
            f"Rs {advice['split']['cost_inr']:.1f} and {advice['split']['seconds']} s split, against "
            f"Rs {advice['single']['cost_inr']:.1f} and {advice['single']['seconds']} s on one model. Skip the "
            f"split if the parts turn out to depend on each other.")


# The app puts its own note in front of some of his messages; what follows it is what he sent.
APP_NOTES_RE = re.compile(r"\A(?:\s*<system-reminder>.*?</system-reminder>)+", re.S)


def typed_text(prompt: str) -> str:
    return APP_NOTES_RE.sub("", prompt).strip()


def handle(payload: dict, now: float | None = None) -> str | None:
    """Return the context text for Claude, or None to add nothing. Adds the split line when the message
    holds several independent parts."""
    _SPLIT.clear()
    note = _handle(payload, now)
    if note and _SPLIT.get("advice"):
        note += split_line(_SPLIT["advice"])
    return note


FREE_BRAIN_MAX_CHARS = 20_000     # the hook reads at most this much of a message for the free brain (time limit)


def record_free_brain(text: str, config: dict, now: float) -> None:
    """The free brain's decision for this Code tab message, stored as counts (data/free_brain.db; rule 238). Only with
    free_brain.enabled; no network, no model call. Never raises."""
    try:
        if not ((config or {}).get("free_brain") or {}).get("enabled") is True:
            return
        import free_brain
        t = text[:FREE_BRAIN_MAX_CHARS]
        d = free_brain.decide(t, "code", cfg=config)
        free_brain.record(d, "code", key=free_brain.text_key(t), source="hook", now=now, cfg=config,
                          data_dir_=DATA_DIR)
    except Exception:
        pass


def record_pick(learn, task, text, now, mode, turn_model, ask, plan_rec, options, config) -> None:
    """The pick shown for this Code message (pick_record.py, 4 Dec 2026), on every path that logged a task: the chip's
    answer when the chip serves the Code tab, else the mod's question, else a mode's own switch; a pick worked out but
    not put on screen is kept as unseen with the reason. Never raises."""
    try:
        import pick_record

        def eff(m):
            return (options.get(m) or {}).get("effort") if isinstance(options, dict) and m else None
        if mode not in MODES and code_chip_active(config):
            row, how = pick_record.chip_answer(DATA_DIR, text, now)
            if row and row.get("pick"):
                pick_record.record(learn, task, "code", row["pick"], row.get("effort"), True, how,
                                   pick_record.fable_why(row), now=now)
            else:
                pick_record.record(learn, task, "code", turn_model or plan_rec, eff(turn_model or plan_rec), False,
                                   "unseen", "the chip had no answer for it" if (turn_model or plan_rec) else
                                   "no pick worked out", now=now)
        elif mode in MODES:
            pick_record.record(learn, task, "code", turn_model, eff(turn_model), bool(turn_model), "mode",
                               "" if turn_model else "the mode kept the chat's model", now=now)
        else:
            pick_record.record(learn, task, "code", turn_model or plan_rec, eff(turn_model or plan_rec),
                               bool(ask and turn_model), "mod" if (ask and turn_model) else "unseen",
                               "" if (ask and turn_model) else ("the mod did not ask" if (turn_model or plan_rec)
                                                               else "no pick worked out"), now=now)
    except Exception:
        pass


def record_terminal_pick(payload: dict) -> bool:
    """A pick printed in the `claude` terminal counts as shown (pick_record.py, source "terminal"). Called right
    after terminal.shown_line returned a line for this hook run: data/terminal/<session>.json then holds this
    message's task with seen true. Only a named model counts: a "stay on your model" line names no pick, and a Fable
    line is left out so the learning rows keep the router's own three-model pick (rule 221). Never raises."""
    try:
        import pick_record
        import terminal
        if "[relay-test]" in typed_text(payload.get("prompt") or ""):
            return False
        st = terminal.read_state(str(payload.get("session_id") or "unknown"), base=DATA_DIR)
        if not st or st.get("seen") is not True or not st.get("task"):
            return False
        if st.get("model") not in ("haiku", "sonnet", "opus"):
            return False
        _, learn = _learning(_config())
        return pick_record.record(learn, int(st["task"]), "terminal" if st.get("surface") == "terminal" else "code",
                                  st["model"], st.get("effort"), True, "terminal")
    except Exception:
        return False


def _handle(payload: dict, now: float | None = None) -> str | None:
    now = time.time() if now is None else now
    prompt = payload.get("prompt") or ""
    session = str(payload.get("session_id") or "unknown")
    text = typed_text(prompt)
    # Automated tests put their instructions after a "[relay-test]" marker: route only the task
    # before it, and log it as a test so it never counts toward his learning.
    is_test = "[relay-test]" in text
    if is_test:
        text = text.split("[relay-test]", 1)[0].strip()
        # Chats the app starts wrap the task in a system note: the task is the line with the marker.
        text = text.splitlines()[-1].strip() if text else text
    # A message that is only a pasted block starts with "<" too, and it is his (rule 72).
    if not text or (text.startswith("<") and not text.startswith("<pasted_content")) or text.startswith("[SYSTEM"):
        return None  # automated events, system notes, task notifications
    try:
        import pause
        if pause.is_paused(now):
            return None  # Relay v4: paused ("pause Relay"), so no suggestion
    except Exception:
        pass
    state = load_state()
    sess = state.setdefault("sessions", {}).setdefault(session, {})
    sess["ts"] = now
    if PRIVATE_PERSON_RE.search(text) or sess.get("excluded"):
        sess["excluded"] = True  # someone else is using the account: keep it out of his learning
        save_state(state, session=session)
        return None

    config = _config()
    cloud_ok = bool(config.get("router", {}).get("claude_chats_cloud", False))
    mode_cmd = parse_mode(text)
    if mode_cmd:
        mode, as_default = mode_cmd
        if mode == "free" and not cloud_ok:
            # Design decision: no free cloud in his Claude chats; "free" means the automatic
            # Claude-only mode.
            mode = "decider"
        if mode == "ask":
            sess.pop("mode", None)
            if as_default:
                state["default_mode"] = None
        else:
            sess["mode"] = mode
            if as_default:
                state["default_mode"] = mode
        save_state(state, session=session, default=as_default)
        scope = "for all new chats" if as_default else "for this chat"
        return (f"[Relay router] Routing mode set to {mode} {scope}. Confirm it to the user in one short line "
                f"({MODE_LABELS.get(mode, MODE_LABELS['ask'])}).")

    rating = parse_rating(text)
    try:   # 4 Dec 2026 (terminal): the mod's hint says 'Send "bad"', so a bare "bad" / "relay bad" is his dislike
        import terminal
        disliked = terminal.dislike_word(text) and bool(sess.get("last_task"))
    except Exception:
        disliked = False
    if disliked:
        rating = "bad"
    # A bare "ok", "good" or "2" answers Claude's question unless Relay asked for a rating, which only the modes do.
    if rating and (disliked or RATING_ASKED_RE.match(text) or (sess.get("mode") or state.get("default_mode")) in MODES):
        try:
            _, learn = _learning(config)
            task = sess.get("last_task") or learn.last_task(session=session)
            if task:
                learn.record_outcome(task, "user", rating)
                save_state(state, session=session)
                return (f"[Relay router] That message was the user's rating \"{rating}\" for task #{task}; it is "
                        f"recorded. Reply with one short line only.")
        except Exception:
            pass
        return None

    if not is_test:
        record_free_brain(text, config, now)     # rule 238: counts only, pure CPU, never blocks the message
    try:
        learning_mod, learn = _learning(config)
    except Exception:
        learning_mod, learn = None, None
    import_mod_events(learn)
    usage = _usage(payload.get("transcript_path"), now)
    mode = sess.get("mode") or state.get("default_mode")
    if mode == "free" and not cloud_ok:
        mode = "decider"  # free cloud is off in his Claude chats (design decision)
    sensitive = _sensitive(text[:20000])
    category = learning_mod.categorize(text) if learning_mod else "unknown"
    first = not sess.get("n") and not usage.get("context")      # a chat Relay sees late (an update, a pause) is not new
    sess["n"] = int(sess.get("n") or 0) + 1
    try:
        nc = bool(learning_mod.needs_context(text, first)) if learning_mod else False
    except Exception:
        nc = False
    shadow = bool(learn.shadow_active()) if learn else False
    rec_mode = mode if mode in MODES else "decider"  # default mode: Claude models only (rule 45)

    def _rec(m):
        try:
            return learn.recommend(category, m, sensitive=bool(sensitive), needs_context=nc)
        except TypeError:  # older learning.py without needs_context
            return learn.recommend(category, m, sensitive=bool(sensitive))
    rec = _rec(rec_mode) if learn else {"target": "claude", "reason": "learning store unavailable"}
    serious = is_serious_medical(text)
    if serious:  # never handed to a free model or a cheaper subagent
        rec = {"target": "claude", "reason": "serious medical message"}
    task, prev_task = None, sess.get("last_task")
    if learn:
        try:
            task = learn.log_task("claude-code-test" if is_test else "claude-code", category, rec.get("target"), mode or "ask", text,
                                  session=session, sensitive=bool(sensitive), shadow=shadow and mode != "claude")
            sess["last_task"] = task
        except Exception:
            task = None
    turn_model, ask, options, plan_rec, why_ask = None, False, {}, None, None
    router, haiku, v5_info = "rules", None, {}
    switching = bool(learn) and learning_mod is not None and config.get("learning", {}).get("switch_models", True)
    if switching:
        try:
            plan_rec, options = plan_options(category, text, usage, nc, learn, learning_mod, config)
        except Exception:
            plan_rec, options = None, {}
    if mode in ("free", "decider") and switching:
        try:
            turn_model = choose_turn_model(mode, category, nc, text, sess, bool(sensitive), learn, rec, shadow)
        except Exception:
            turn_model = None
        if serious and turn_model == "opus":
            ask, why_ask = True, SERIOUS_WHY  # the mod moves up from his model only when it asks him
    elif mode not in MODES and switching:
        turn_model, ask, why_ask = decide_ask_mode(text, first, nc, usage, sess, plan_rec, options, learning_mod,
                                                    category)
        if (not is_test and not sensitive and config.get("smart_router", {}).get("enabled", False)
                and wants_haiku(text, first, plan_rec, options, ask, turn_model)):
            rules_conf = options.get(plan_rec, {}).get("conf")
            answer = haiku_pick(text, {"first": first, "current": usage.get("last_model") or sess.get("last_model"),
                                       "chat_tokens": usage.get("context") or 0, "attachments": 0,
                                       "rules_rec": plan_rec}, config)
            if answer:
                options, turn_model, why_h = apply_haiku(answer, options)
                ask, why_ask, router, haiku = True, why_h or why_ask, "haiku", answer
                log_haiku_answer(task, answer, plan_rec, rules_conf, first, "code")
        if not is_test and plan_rec and options:
            v5 = apply_v5(text, {"first": first, "current": usage.get("last_model") or sess.get("last_model"),
                                 "chat_tokens": usage.get("context") or 0, "attachments": 0, "surface": "code"},
                          turn_model or plan_rec, options, config, bool(sensitive))
            if v5:
                options = v5["options"]
                v5_info = v5["info"]
                if v5["changed"]:
                    turn_model, ask, router = v5["rec"], True, v5["router"]
                try:
                    import router_v5_wire
                    router_v5_wire.log_route(task, "code", first, v5["info"], DATA_DIR)
                except Exception:
                    pass
        if ask and turn_model:
            sess["last_model"] = turn_model
    try:
        import orchestrate
        top = str(turn_model or usage.get("last_model") or plan_rec or "").lower()
        top = next((f for f in ("fable", "opus", "sonnet", "haiku") if f in top), None)
        if top and options and mode != "claude" and not serious:   # mode claude: only the model he selected
            # The orchestrator is the model this chat runs on; helpers are cheaper ones.
            _SPLIT["advice"] = orchestrate.advise(text, category, options, top,
                                                  {"chat_tokens": usage.get("context") or 0}, config)
    except Exception:
        pass
    if not is_test and mode != "claude":
        # The opus_floor "medium" measurement (effort_test.py): his message may be a redo of the last measured turn,
        # and this turn may be one. Recorded here for every Code turn, so the chip's /route call never records it again.
        effort_trial(text, session, task, turn_model or plan_rec, options, v5_info, category, config, now, "code")
    if task and not is_test:
        record_pick(learn, task, text, now, mode, turn_model, ask, plan_rec, options, config)
    if mode not in MODES and code_chip_active(config):
        # He already picked in the chip; the model he sends with is the one that runs. No dialog, no switch,
        # no rating question in the mod (the chip asks that after the reply, through /rating_due).
        save_state(state, session=session)
        return None
    if turn_model and task:
        try:
            learn.update_task(task, routed_to=turn_model, model=turn_model)
        except Exception:
            pass
    if (mode not in MODES and switching and not is_test and turn_model == "opus"
            and (config.get("router_v5") or {}).get("fable_pick") is True):
        turn_model, ask, options, why_ask = fable_for_hook(text, first, category, options, v5_info, session,
                                                           payload.get("transcript_path"), prev_task, usage,
                                                           config, now, (turn_model, ask, options, why_ask))
    lean = (options.get(turn_model, {}).get("lean", False) if mode not in MODES
            else lean_ok(category, text, nc, turn_model) and not (mode == "free" and rec.get("target") == "cloud"))
    write_turn_model(session, turn_model, task, {
        "ask": ask, "allow_up": mode not in MODES, "shadow": shadow, "options": options,
        "lean": lean, "router": router,
        "haiku": ({k: haiku.get(k) for k in ("model", "effort", "confidence", "category", "why")}
                  if haiku else None),
        "why": why_ask or WHY.get(category, "of the kind of task"),
        "costs": _costs(usage, text, config) if turn_model else {},
        "cache": _cache(usage, text, config, payload.get("transcript_path")) if turn_model else {}})
    save_state(state, session=session)
    if mode not in MODES:
        return ask_note(task, category, turn_model or "top", ask) if turn_model else None
    if turn_model:
        return switched_note(mode, task, category, turn_model, rec, sensitive, shadow, session)
    if mode == "free" and nc and rec.get("target") == "claude":
        # Most of his Claude Code messages: follow-ups inside a build. Keep the note to one line.
        return (f"[Relay router] task #{task} | {category} | needs this chat's context or the user's PC, so you do it "
                f"(mode free). Delegate only a clearly self-contained sub-job (a summary, draft or rewrite) "
                f"with relay `delegate` task_id={task}; otherwise no Relay call.")
    if mode != "claude" and len(text) < 60 and category in ("chat", "unknown") and not sensitive:
        return (f"[Relay router] task #{task} | short follow-up | mode: {mode}. Carry on as usual; delegate only if "
                f"it is a self-contained job for a free model.")
    return instructions(mode, task, category, rec, sensitive, shadow, session)


def fable_for_hook(text, first, category, options, v5_info, session, transcript_path, prev_task, usage, config,
                   now, keep):
    """Rule 221 for the Code tab question (the mod; the chip asks the server instead): Fable as the asked pick when
    fable_pick finds real evidence. keep (turn_model, ask, options, why_ask) is returned unchanged otherwise. The
    learning row keeps the router's own pick, so the stats never see a Fable pick."""
    try:
        import fable_pick
        last = fable_pick.transcript_turn(transcript_path) if transcript_path else None
        if last is not None:
            # the reply's own time (the transcript line, else the ledger's note of it), never now: the 45-minute
            # window must apply (4 Dec 2026 fix). No time known: no stuck-on-Opus evidence.
            ts = last.get("ts")
            if ts is None:
                ts = fable_pick.turn_time(DATA_DIR, session, prev_task)
            last = {**last, "task": prev_task, "ts": ts}
        effort = (options.get("opus") or {}).get("effort")
        req = {"text": text, "typed": text, "first": first, "surface": "code", "session": session,
               "current": last.get("model") if last else None, "effort": last.get("effort") if last else None}
        ev = fable_pick.decide(req, "opus", effort, category, config, DATA_DIR, v5_class=(v5_info or {}).get("class"),
                               now=now, last_turn=last)
        if not ev:
            return keep
        costs = _costs(usage, text, config)
        rate = float((config.get("api_budget") or {}).get("inr_per_usd", 88))
        f, o = costs.get("fable"), costs.get("opus")
        line = fable_pick.cost_line(f * rate if f else None, o * rate if o else None)
        why = fable_pick.reason(ev, category) + (". " + line if line else "")
        opts = dict(options)
        opts["fable"] = {"conf": (options.get("opus") or {}).get("conf"), "effort": ev["effort"], "cost": f,
                         "lean": False, "why": why}
        return "fable", True, opts, keep[3]      # the reason goes with the Fable option (the mod shows it once)
    except Exception:
        return keep


HOOK_ERRORS = "route_hook_errors.log"
HOOK_ERRORS_MAX = 64_000     # bytes; the file is cut to its newer half when it grows past this


def log_failure(exc: BaseException, data_dir: Path | None = None) -> None:
    """Write one line to data/route_hook_errors.log: time, error type and the file:line where it was raised. No
    message text, no error message (it may quote his words). Never raises."""
    try:
        import traceback
        tb = traceback.extract_tb(exc.__traceback__)
        where = f"{Path(tb[-1].filename).name}:{tb[-1].lineno}" if tb else "?"
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {type(exc).__name__} at {where}\n"
        p = Path(data_dir or DATA_DIR) / HOOK_ERRORS
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > HOOK_ERRORS_MAX:
            keep = p.read_bytes()[-HOOK_ERRORS_MAX // 2:]
            p.write_bytes(keep[keep.find(b"\n") + 1:])
        with open(p, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def main() -> int:
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", "replace")
        payload = json.loads(raw.lstrip("﻿") or "{}")
        import activation   # inside the try: if the check cannot run, the hook stays quiet
        if activation.block_message(detached=True):   # never waits; a due check runs in its own process
            return 0
        started = time.time()
        note = handle(payload)
    except Exception as exc:
        log_failure(exc)   # one line: the kind of error and where, never his message
        return 0  # fail open: never block or break his message
    line = None
    try:   # 4 Dec 2026 (terminal): the one line he can see in the `claude` terminal (systemMessage)
        import terminal
        line = terminal.shown_line(payload, _config(), started, base=DATA_DIR)
    except Exception:
        line = None
    if line:
        record_terminal_pick(payload)      # the line is on his screen: the pick counts as shown
    if note or line:
        out = {}
        if note:
            out["hookSpecificOutput"] = {"hookEventName": "UserPromptSubmit", "additionalContext": note}
        if line:
            out["systemMessage"] = line
        sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
