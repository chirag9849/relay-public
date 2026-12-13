"""Free brain (rule 238, 13 Dec 2026): one decision, used by every surface, on what may go to a free model.

The owner, 13 Dec 2026: Relay should send to free models (Groq, Gemini, OpenRouter free, Cerebras; never a paid one)
whatever it safely can, in the claude.ai chat, the desktop app's Chat tab and the Code tab. A replay on his PC found
0 of 228 messages eligible for the Free answer button (rule 237): 211 were Code tab, which it never covered, and the
chats were refused for attachments, follow-ups, reasoning and the web.

decide(text, surface, files=, prior_turns=, cfg=) gives one of three verdicts:
  "free"    the whole message can be answered by a free model (a chat draft, or a Code tab question that needs no
            project, files or tools);
  "part"    a Code tab job that needs Claude and the project, but holds pieces a free model can do (explain an error,
            summarise a log, write tests, a regex, SQL, docs, a commit message, a function from a spec, a conversion);
            the route hook's note tells Claude to hand those pieces to the offload tool first;
  "claude"  everything else, with the reason.

Order (privacy first, fail closed): the privacy check on the message, every inlined file and every earlier turn
(offload_gate.extreme_problem on the owner's copy, which keeps passwords, keys, codes, card, bank and id numbers,
health and money details and his private terms on the PC; the strict scan with personal wording everywhere else).
Any error is "claude" with private true. Then size, high stakes, attachments, the web, follow-ups and the kind.

Widened from rule 237, with the reasons:
  - a follow-up may go free when its earlier turns are supplied and none of them is private (the free model then
    sees what Claude would see);
  - a text attachment whose text is supplied is inlined (files=[{"name", "text"}]); a file with no text stays Claude;
  - step-by-step reasoning, stable facts, brainstorming and small code questions may go free (gpt-oss-120b and the
    Gemini flash models reason well; the study in eval/free_reach_study.py checks each kind);
  - Code tab: "free" for a standalone question, "part" for a job with a self-contained piece.
Never: private or sensitive text, secrets, anything needing his files or tools as a whole, web-required asks (no
free provider here searches the web; settings web_free stays false).

Pure CPU, regex rules only, no network, no paid call: a free-model classifier was not added (it could not stay under
a second on every prompt).

record() keeps counts only in data/free_brain.db: surface, verdict, kind, reason code, piece labels (fixed words),
two flags and the rupee fields. Never any text.

Off by default (config "free_brain": {"enabled": false}); his config turns it on, every pack and the public copy carry
it off (build_pack.make_config, .publicreplace, .publiccheck). Tests: tests/test_free_brain.py.
"""
from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from pathlib import Path

DB_NAME = "free_brain.db"
INR_PER_USD = 88.0

DEFAULTS = {
    "enabled": False,
    "max_chars": 24_000,          # message, inlined files and earlier turns together, for a whole free answer
    "prior_turns_max": 6,         # earlier turns kept (the newest)
    "prior_chars_max": 16_000,
    "min_words": 3,
    "explain_max_words": 150,     # rule 237 stopped at 60; a longer explanation is still fine for gpt-oss-120b
    "followups": True,            # a follow-up with its earlier turns supplied may go free
    "inline_text_files": True,    # a text file whose text is supplied is part of the message
    "reasoning": True,            # step-by-step reasoning may go to a free reasoning model
    "code_parts": True,           # Code tab jobs with a self-contained piece are "part"
    "web_free": False,            # no free provider here searches the web
    "kinds_off": [],              # kinds the study found weak (eval/free_reach_study.py); they stay Claude
    "hook_note": True,            # the route hook's directive note for "part" (needs offload active)
    "keep_days": 400,
}

SURFACES = ("chat", "desktop_chat", "code")
_SURFACE_ALIASES = {"chat": "chat", "extension": "chat", "browser": "chat", "claude.ai": "chat",
                    "desktop_chat": "desktop_chat", "desktop": "desktop_chat", "deskhelper": "desktop_chat",
                    "code": "code", "terminal": "code", "code_tab": "code"}
VERDICTS = ("free", "part", "claude")

# The pieces a Code tab job may hand to a free model: (kind, label). Labels are fixed words, never message text.
PIECES = (
    ("explain_error", "explain error"),
    ("summarise_log", "summarise log"),
    ("write_tests", "write tests"),
    ("regex", "write regex"),
    ("sql", "write SQL"),
    ("docs", "write docs"),
    ("commit_message", "write commit message"),
    ("function_spec", "function from spec"),
    ("convert", "convert data"),
    ("translate_text", "translate text"),
    ("explain_code", "explain code"),
)
PIECE_LABELS = dict(PIECES)

# Whole-message kinds that may be "free".
FREE_KINDS = ("format", "rewrite", "summary", "translate", "define", "explain", "email",     # rule 237's kinds
              "fact", "brainstorm", "reasoning", "code_question", "explain_error", "followup")
CLAUDE_KINDS = ("empty", "private", "attachment", "too_long", "high_stakes", "web", "follow_up", "judgement",
                "long_writing", "finance", "personal", "deliverable", "file", "agentic", "repo", "small_talk",
                "other", "error", "kind_off", "too_short")
KINDS = FREE_KINDS + tuple(k for k, _ in PIECES) + CLAUDE_KINDS

REASONS = {
    # free and part
    "free": "A self-contained task a free model does well.",
    "free_followup": "Self-contained once the earlier turns are added.",
    "free_files": "Self-contained with the attached text inlined.",
    "free_reasoning": "Step-by-step reasoning a free reasoning model can do.",
    "free_code_question": "A coding question that needs no project files or tools.",
    "part": "Claude needs the project, but some pieces can go to a free model.",
    # claude
    "empty": "Nothing to decide yet.",
    "too_short": "Too short to tell what is wanted.",
    "private": "It holds private or sensitive details, so it stays on Claude.",
    "check_failed": "The privacy check could not run, so it stays on Claude.",
    "too_long": "Too long for a free model.",
    "high_stakes": "Medical, legal or other high-stakes text stays with Claude.",
    "attachment": "It has an attached file whose text Relay does not have.",
    "needs_web": "It needs the web, and no free model here searches it.",
    "follow_up": "It leans on earlier turns that were not supplied.",
    "follow_up_off": "It leans on earlier turns, and follow-ups are switched off.",
    "judgement": "It asks for a judgement about the user's own work.",
    "long_writing": "Long writing where quality decides.",
    "finance": "Finance and valuation work stays with Claude.",
    "personal": "Personal planning stays with Claude.",
    "deliverable": "A finished deliverable stays with Claude.",
    "needs_file": "It needs a document Relay cannot read.",
    "needs_tools": "It needs tools or files on the computer.",
    "needs_repo": "It needs the project's files and tools as a whole.",
    "small_talk": "Small talk: nothing worth moving.",
    "kind_off": "This kind failed the free-model check, so it stays on Claude.",
    "reasoning_off": "Reasoning is switched off for free models.",
    "other": "Not a kind free models do well.",
    "error": "The decision could not be made, so it stays on Claude.",
}

# --------------------------------------------------------------------------- the text rules

_TRACE_RE = re.compile(
    r"Traceback \(most recent call last\)|^\s*(?:[\w.]+\.)?\w*(?:Error|Exception|Warning)\b\s*[:(]|"
    r"^\s*at [\w.$<>]+ ?\(.*:\d+(?::\d+)?\)|\berror\[E\d{3,4}\]|^npm ERR!|^\s*E\s{2,}\w|"
    r"\b(?:Segmentation fault|panicked at|fatal error:|SyntaxError:|undefined reference to)\b|"
    r"^\s*File \"[^\"]+\", line \d+", re.M)
_LOG_LINE_RE = re.compile(
    r"^\s*(?:\[?\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}|\[?\d{2}:\d{2}:\d{2}|\[?(?:INFO|WARN(?:ING)?|ERROR|DEBUG|TRACE|FATAL)\b)",
    re.M | re.I)
_PIECE_RX = {
    "write_tests": re.compile(r"\b(?:write|add|create|generate|draft|need|make)\b[^.\n]{0,40}?\b(?:unit |integration |"
                              r"property |regression )?tests?\b(?! (?:run|suite|pass|fail))|\btest cases?\b|"
                              r"\btests? for (?:the |this |a |an )?\w+", re.I),
    "regex": re.compile(r"\bregex(?:es|p)?\b|\bregular expressions?\b", re.I),
    "sql": re.compile(r"\bsql\b|\bselect\b[^;]{0,80}\bfrom\b\s+\w|\b(?:write|draft)\b[^.\n]{0,20}\bquery\b", re.I),
    "docs": re.compile(r"\bdocstrings?\b|\bjsdoc\b|\b(?:write|draft|add|generate)\b[^.\n]{0,30}\b(?:docs|"
                       r"documentation|api reference|usage guide|code comments)\b", re.I),
    "commit_message": re.compile(r"\b(?:write|draft|suggest|give me|propose)\b[^.\n]{0,20}\b(?:commit messages?|"
                                 r"changelog(?: entry)?|release notes|pr description|pull request description)\b",
                                 re.I),
    "function_spec": re.compile(r"\b(?:write|implement|create|make|code)\b[^.\n]{0,30}\b(?:a |an )?(?:small |pure |"
                                r"helper |utility |simple )?(?:function|helper|method|one-?liner)\b[^.\n]{0,40}"
                                r"\b(?:that|which|to|for)\b", re.I),
    "convert": re.compile(r"\bconvert\b[^.\n]{0,60}\b(?:json|yaml|csv|toml|xml|markdown table|ini)\b", re.I),
    "translate_text": re.compile(r"\btranslat(?:e|ion)\b[^.\n]{0,60}\b(?:hindi|french|spanish|german|japanese|"
                                 r"chinese|korean|italian|arabic|portuguese|russian|tamil|marathi|gujarati|bengali)\b",
                                 re.I),
    "explain_code": re.compile(r"\bexplain (?:what |how )?(?:this|the following|the) (?:code|snippet|function|regex|"
                               r"query|script)\b", re.I),
}
_CODE_BLOCK_RE = re.compile(r"```|^(?: {4}|\t)\S", re.M)

# The project, files or tools as a whole (Code tab).
_REPO_RE = re.compile(
    r"\b(?:repo|repository|codebase|worktree|"
    r"this (?:project|app|code|file|folder|function|module|class|test|page|script|hook|endpoint|bug|chat|session)|"
    r"the (?:project|app|code|codebase|tests|test suite|build|server|hook|endpoint|page|config|pack|installer|"
    r"extension|notes|rules)|our (?:code|app|project)|my (?:code|app|project|repo|tests|server|pc|computer|site)|"
    r"run (?:the |it|this|tests?)|deploy|install|publish|release|build (?:it|the|a fix)|set up|"
    r"fix (?:it|this|the|that|these)|refactor|implement (?:it|this|the)|add (?:it|this|a|an|the) |"
    r"update (?:the|it|this|my)|change (?:the|it|this)|edit|rename|delete|remove|move|wire|hook up)\b|"
    r"[\w-]+\.(?:py|js|ts|tsx|jsx|ps1|md|json|toml|yaml|yml|html|css|sh|cmd|vbs|kt|java|go|rs|sql|cs)\b|"
    r"(?:^|\s)/[a-z][\w-]*(?:\s|$)",   # a slash command
    re.I | re.M)
# Git actions: the project, unless the message is a plain question about git itself.
_GIT_RE = re.compile(r"\b(?:branch|commit|push|merge|rebase|pull request|PR|checkout|cherry-pick)\b", re.I)
_QUESTION_RE = re.compile(r"^\s*(?:what|how|why|when|which|who|is|are|can|does|do|should|could|would|explain|"
                          r"tell me|define|difference|compare|give me an example)\b|\?\s*$", re.I)
_WEB_RE = re.compile(
    r"\b(?:latest|today'?s|this week'?s|current|right now|live|breaking|yesterday'?s)\b[^.\n]{0,30}\b(?:news|price|"
    r"prices|score|weather|rate|rates|results?|version|release|stock|market)\b|\b(?:search|google|look up|browse)\b"
    r"[^.\n]{0,20}\b(?:the web|online|internet|for me)\b|https?://", re.I)
_FINANCE_HEAVY_RE = re.compile(r"\b(?:dcf|valuation model|build (?:a|the) model|lbo|wacc calculation|"
                               r"three[- ]statement|cap table)\b", re.I)


def _allowed(config_on: bool) -> bool:
    """The owner's copy: the config's switch, as before. A friend copy, the public edition, any pack: only the copy's
    own opt-in with a free key (free_models.py, 13 Dec 2026). Any error is off."""
    try:
        import free_models
        return free_models.allowed(config_on)
    except Exception:
        return False


def settings(cfg: dict | None) -> dict:
    raw = (cfg or {}).get("free_brain") if isinstance(cfg, dict) else None
    out = dict(DEFAULTS)
    if isinstance(raw, dict):
        out.update({k: v for k, v in raw.items() if not str(k).startswith("_")})
    out["enabled"] = _allowed(out.get("enabled") is True)
    if not isinstance(out.get("kinds_off"), list):
        out["kinds_off"] = []
    return out


def enabled(cfg: dict | None) -> bool:
    return settings(cfg)["enabled"]


def norm_surface(surface) -> str:
    return _SURFACE_ALIASES.get(str(surface or "").strip().lower(), "chat")


def _out(verdict: str, kind: str, code: str, pieces=(), context_needed: bool = False, private: bool = False) -> dict:
    return {"verdict": verdict, "kind": kind, "reason": REASONS.get(code, REASONS["other"]), "code": code,
            "pieces": [PIECE_LABELS[p] for p in pieces if p in PIECE_LABELS], "context_needed": bool(context_needed),
            "private": bool(private)}


def _prior_texts(prior_turns, s) -> list[str]:
    """The earlier turns as plain strings (newest last), at most prior_turns_max and prior_chars_max."""
    if not isinstance(prior_turns, (list, tuple)):
        return []
    out = []
    for t in list(prior_turns)[-int(s["prior_turns_max"]):]:
        if isinstance(t, str):
            text, role = t, ""
        elif isinstance(t, dict):
            text = t.get("text") if isinstance(t.get("text"), str) else t.get("content")
            role = str(t.get("role") or "")
            if not isinstance(text, str):
                continue
        else:
            continue
        if text.strip():
            out.append((role + ": " if role in ("user", "assistant") else "") + text.strip())
    total, kept = 0, []
    for t in reversed(out):                          # the newest turns are kept first
        total += len(t)
        if total > int(s["prior_chars_max"]):
            break
        kept.append(t)
    return list(reversed(kept))


def _files(files, s) -> tuple[list[tuple[str, str]], int]:
    """([(name, text)] that can be inlined, the number of files with no text)."""
    if isinstance(files, bool):
        return [], 0
    if isinstance(files, int):
        return [], max(0, files)
    inline, blind = [], 0
    for f in files if isinstance(files, (list, tuple)) else []:
        text = f.get("text") if isinstance(f, dict) else None
        if isinstance(text, str) and text.strip() and s["inline_text_files"]:
            inline.append((str(f.get("name") or "file")[:120], text))
        else:
            blind += 1
    return inline, blind


def privacy_level(cfg: dict | None) -> str:
    try:
        import free_answer
        return free_answer.privacy_level(cfg)
    except Exception:
        return "strict"


def private_why(texts, level: str) -> str | None:
    """Why any of these texts may not leave the PC, or None. Fails closed (an error is a reason)."""
    try:
        import offload
        import offload_gate as og
        import privacy
        terms = offload.private_terms()
        if any(not isinstance(t, str) or t.startswith("\0") for t in terms):
            return "check_failed"
        for text in texts:
            if not text:
                continue
            if level in ("loose", "open"):
                if og.extreme_problem(text, terms, privacy.scan, open_level=(level == "open")):
                    return "private"
                continue
            if og.extreme_problem(text, terms, privacy.scan):
                return "private"
            n = og.normalise(text)
            for t in (text, n):
                if privacy.scan(t, terms):
                    return "private"
            if offload._PERSONAL_RE.search(n):
                return "private"
        return None
    except Exception:
        return "check_failed"


def pieces_in(text: str) -> list[str]:
    """The self-contained pieces a Code tab job holds (kinds from PIECES), in PIECES order."""
    t = text or ""
    found = []
    if _TRACE_RE.search(t):
        found.append("explain_error")
    if len(_LOG_LINE_RE.findall(t)) >= 8:
        found.append("summarise_log")
    for kind, rx in _PIECE_RX.items():
        if kind == "explain_code" and not _CODE_BLOCK_RE.search(t):
            continue
        if rx.search(t):
            found.append(kind)
    order = [k for k, _ in PIECES]
    return sorted(set(found), key=order.index)


def needs_repo(text: str) -> bool:
    """True when the message needs the project, its files or tools as a whole. Git words count unless the whole
    message is a plain question ("what is the difference between rebase and merge?")."""
    import offload
    t = text or ""
    if _REPO_RE.search(t) or offload._PATH_RE.search(t) or offload._CONTEXT_RE.search(t):
        return True
    return bool(_GIT_RE.search(t)) and not (_QUESTION_RE.search(t) and len(t.split()) <= 40)


_POLITE_RE = re.compile(r"\b(?:can|could|would|will) you\b|\bdo you know\b|\bplease\b", re.I)
_TALKS_RE = re.compile(
    r"\b(?:you|your|yours|you'?ve|you'?re|we|we'?re|we'?ve|our|ours|us|this|these|those|there|here|now|still|left|"
    r"pending|already|done|that'?s|that \w+ (?:thing|stuff))\b", re.I)
_GUESSED_KINDS = ("fact", "brainstorm", "reasoning")
GUESSED_MAX_WORDS = 40


def _talks_about_chat(text: str) -> bool:
    """A question about the work or the chat itself ("where are we on it", "is there anything still pending"): it
    points at things only the chat knows. Polite openers ("can you") do not count."""
    return bool(_TALKS_RE.search(_POLITE_RE.sub(" ", text)))


def _chat_kind(text: str, given: str, s: dict) -> tuple[str | None, str]:
    """(free kind, reason code) or (None, the reason code). A kind guessed from the topic alone (a fact, ideas,
    reasoning) is held when the message talks about the work or the chat, or runs past GUESSED_MAX_WORDS, unless a
    file brings its text: the 13 Dec 2026 study found every such Code tab question was about the session (13 of 13)."""
    kind, code = _chat_kind_raw(text, given, s)
    if kind in _GUESSED_KINDS and not given:
        if _talks_about_chat(text):
            return None, "follow_up"
        if len(text.split()) > GUESSED_MAX_WORDS:    # a long message guessed from its topic: not a plain question
            return None, "other"
    return kind, code


def _chat_kind_raw(text: str, given: str, s: dict) -> tuple[str | None, str]:
    """(free kind, reason code) or (None, the reason code) for a message that has already passed privacy, size, high
    stakes, attachments, the web and follow-ups."""
    import free_answer
    import learning
    import offload
    words = len(text.split())
    kind, why = free_answer.kind_of(text, given, free_answer.settings({}))
    if kind:
        return kind, "free"
    if offload._DECISION_RE.search(text):
        return None, "judgement"
    cat = learning.categorize(text + ("\n\n" + given if given else ""))
    if why == "not_simple" and cat == "explain_concept":
        return ("explain", "free") if words <= int(s["explain_max_words"]) else (None, "long_writing")
    if cat == "analysis_reasoning":
        if not _REASONING_RE.search(text):           # learning's fallback for a request it could not place
            return None, "other"
        if not s["reasoning"]:
            return None, "reasoning_off"
        return "reasoning", "free_reasoning"
    if cat == "factual_qa":
        return "fact", "free"
    if cat == "brainstorm":
        return "brainstorm", "free"
    if cat == "simple_code":
        return "code_question", "free_code_question"
    if cat == "debugging":
        if _TRACE_RE.search(text + "\n" + given) and not needs_repo(text):
            return "explain_error", "free"
        return None, "needs_repo"
    if cat == "finance_valuation":
        if _FINANCE_HEAVY_RE.search(text):
            return None, "finance"
        return ("explain", "free") if words <= int(s["explain_max_words"]) else (None, "finance")
    mapping = {"writing_long": "long_writing", "planning_personal": "personal", "deliverable": "deliverable",
               "file_document": "needs_file", "coding_agentic": "needs_tools", "research_current": "needs_web",
               "legal_medical": "high_stakes", "chat": "small_talk"}
    return None, mapping.get(cat, why if why in REASONS else "other")


_REASONING_RE = re.compile(                        # a real reasoning cue, not learning.categorize's fallback
    r"\b(?:calculate|solve|derive|prove|probability|expected value|pros and cons|compare|analy[sz]e|step by step|"
    r"equation|which is better|trade-?offs?|train leaves|when (?:do|will) they meet|chance of|reason (?:it )?out|"
    r"think step by step|how much|how many|breakeven|break-even|cagr)\b", re.I)


_CODE_FOR = {"follow_up": "follow_up", "long_writing": "long_writing", "finance": "finance", "personal": "personal",
             "deliverable": "deliverable", "needs_file": "file", "needs_tools": "agentic", "needs_web": "web",
             "high_stakes": "high_stakes", "small_talk": "small_talk", "judgement": "judgement",
             "needs_repo": "repo", "reasoning_off": "other", "no_text": "other"}


def decide(text, surface, *, files=0, prior_turns=None, cfg=None) -> dict:
    """The one decision every surface uses (see the module note). Never raises: any error is "claude", private."""
    try:
        return _decide(text, surface, files, prior_turns, cfg)
    except Exception:
        return _out("claude", "error", "error", private=True)


def _decide(text, surface, files, prior_turns, cfg) -> dict:
    import free_answer
    import learning
    s = settings(cfg)
    surface = norm_surface(surface)
    text = text if isinstance(text, str) else ""
    text = text.strip()[:200_000]
    inline, blind = _files(files, s)
    prior = _prior_texts(prior_turns, s)
    if not text and not inline:
        return _out("claude", "empty", "empty")
    # 1. privacy first, on everything that would leave the PC
    why = private_why([text] + [t for _, t in inline] + prior, privacy_level(cfg))
    if why:
        return _out("claude", "private", why, private=True)
    given = "\n\n".join(t for _, t in inline)
    whole = text + ("\n\n" + given if given else "")
    if blind and surface != "code":
        return _out("claude", "attachment", "attachment", context_needed=True)
    if len(text.split()) < int(s["min_words"]) and not inline:
        return _out("claude", "too_short", "too_short", context_needed=bool(prior))
    if learning.looks_high_stakes(whole[:20_000]) or learning.looks_serious_medical(whole[:20_000]):
        return _out("claude", "high_stakes", "high_stakes")
    if surface == "code":
        return _code(text, whole, given, inline, blind, prior, s)
    # 2. chat surfaces
    if len(whole) + sum(len(p) for p in prior) > int(s["max_chars"]):
        return _out("claude", "too_long", "too_long")
    if _WEB_RE.search(text) and not s["web_free"]:
        return _out("claude", "web", "needs_web")
    if prior:
        context = not free_answer._alone_later(text, given)
    else:
        context = learning.needs_context(text, True) or (
            _short_followup(text) and bool(free_answer._PRONOUN_RE.search(text)) and not given
            and not _carries_text(text))
    if context and not prior:
        return _out("claude", "follow_up", "follow_up", context_needed=True)
    if context and not s["followups"]:
        return _out("claude", "follow_up", "follow_up_off", context_needed=True)
    kind, code = _chat_kind(text, given, s)
    if kind is None and context:
        # a follow-up that only makes sense with its turns ("shorter", "now in Hindi"): the kind of the earlier ask
        kind, code = ("followup", "free_followup") if _short_followup(text) else (None, code)
    if kind is None:
        return _out("claude", _CODE_FOR.get(code, "other"), code, context_needed=context or code == "follow_up")
    if kind in s["kinds_off"]:
        return _out("claude", "kind_off", "kind_off", context_needed=context)
    if context:
        code = "free_followup"
    elif inline and code == "free":
        code = "free_files"
    return _out("free", kind, code, context_needed=context)


_FOLLOW_ASK_RE = re.compile(
    r"\b(?:shorter|longer|simpler|more (?:formal|casual|polite|detail|examples?)|less formal|in (?:hindi|french|spanish|"
    r"german|bullets?|points|a table|one line|two lines)|another (?:one|version|example|option)|again|rephrase|"
    r"reword|summari[sz]e|translate|explain (?:it|that|this)|why|how so|example|elaborate|continue|go on|expand)\b",
    re.I)


_CARRIES_RE = re.compile(r"[:\n]\s*\S+(?:\s+\S+){3,}|[\"\u201c'][^\"\u201d']*\s\S+\s\S+\s[^\"\u201d']*[\"\u201d']")


def _carries_text(text: str) -> bool:
    """The message brings its own material (after a colon or a line break, or in quotes), so "it" points inside it."""
    return bool(_CARRIES_RE.search(text))


def _short_followup(text: str) -> bool:
    """A short follow-up that asks for a change to the last answer, which a free model can do with the turns."""
    return len(text.split()) <= 40 and bool(_FOLLOW_ASK_RE.search(text))


def _code(text, whole, given, inline, blind, prior, s) -> dict:
    """The Code tab: free for a standalone question, part for a job with a self-contained piece, else Claude."""
    import learning
    repo = needs_repo(text) or bool(blind)
    first_ok = not learning.needs_context(text, True) if not prior else learning.stands_alone(text)
    small = len(whole) + sum(len(p) for p in prior) <= int(s["max_chars"])
    if not repo and first_ok and small and not _WEB_RE.search(text) and (_QUESTION_RE.search(text) or inline):
        kind, code = _chat_kind(text, given, s)
        if kind and kind not in s["kinds_off"]:
            return _out("free", kind, code if code != "free" else ("free_files" if inline else "free"))
    pieces = [p for p in pieces_in(whole) if p not in s["kinds_off"]] if s["code_parts"] else []
    if pieces:
        return _out("part", pieces[0], "part", pieces=pieces, context_needed=True)
    if _WEB_RE.search(text) and not repo:
        return _out("claude", "web", "needs_web")
    return _out("claude", "repo", "needs_repo", context_needed=True)


# --------------------------------------------------------------------------- the hook's note

NOTE_PART = (
    "[Relay free brain] This job needs you and the project, but these pieces are self-contained: {pieces}. "
    "Hand each one to relay `offload` (mcp__relay__offload; load it with ToolSearch if needed) BEFORE you write it "
    "yourself: give a short instruction plus the exact text or code it needs (an error, a log, a spec, a function), "
    "several at once in `tasks`, each with a `check`. Never put passwords, keys, codes, card, bank or id numbers, "
    "health or money details in a task. Check each answer, use it or fix it, then call record_comparison. Do the rest "
    "of the job yourself. Do not mention this note.")
NOTE_FREE = (
    "[Relay free brain] This question needs no project files or tools. Send it to relay `offload` "
    "(mcp__relay__offload; load it with ToolSearch if needed) first, with a `check`, and give its answer if it is "
    "right; answer yourself only if it is wrong. Then call record_comparison. Do not mention this note.")


def hook_note(decision: dict, cfg: dict | None, offload_active: bool) -> str | None:
    """The directive note for the Code tab hook, or None. Only with the switch on, offload active, and a "part" (or a
    whole "free" question) that is not private."""
    try:
        s = settings(cfg)
        if not (s["enabled"] and s["hook_note"] and offload_active) or not isinstance(decision, dict):
            return None
        if decision.get("private"):
            return None
        if decision.get("verdict") == "part" and decision.get("pieces"):
            return NOTE_PART.format(pieces=", ".join(decision["pieces"]))
        if decision.get("verdict") == "free":
            return NOTE_FREE
        return None
    except Exception:
        return None


def offer(decision: dict, cfg: dict | None, keys_ready: bool) -> bool:
    """True when a surface may offer a free answer for the whole message: switch on, verdict free, a free key."""
    return bool(enabled(cfg) and keys_ready and isinstance(decision, dict) and decision.get("verdict") == "free"
                and not decision.get("private"))


# --------------------------------------------------------------------------- counts (no text)

def data_dir() -> Path:
    env = os.environ.get("RELAY_DATA_DIR")
    return Path(env) if env else Path(__file__).resolve().parent / "data"


def ist_day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts + 5.5 * 3600))


_LOCK = threading.Lock()
_SCHEMA = ("CREATE TABLE IF NOT EXISTS decisions (id INTEGER PRIMARY KEY, ts REAL, day TEXT, surface TEXT, "
           "verdict TEXT, kind TEXT, code TEXT, pieces TEXT, context_needed INTEGER, private INTEGER, "
           "claude_inr REAL, free_inr_saved REAL, acted INTEGER, source TEXT, key TEXT)")
SOURCES = ("hook", "route", "free_brain", "free_answer", "study", "other")


def text_key(text: str) -> str:
    """A short one-way hash of the message (16 hex characters), so the same message seen by the chip, the hook and
    the button counts once. Never the text itself."""
    import hashlib
    t = re.sub(r"\s+", " ", text if isinstance(text, str) else "").strip().lower()
    return hashlib.sha256(("free_brain:" + t).encode("utf-8", "replace")).hexdigest()[:16] if t else ""


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=2)
    con.execute(_SCHEMA)
    return con


def _money(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return round(f, 4) if 0 <= f < 1e7 else None


def record(decision, surface, claude_inr=None, free_inr_saved=None, acted=False, *, key="", source="other",
           now=None, data_dir_=None, cfg=None) -> bool:
    """Append one decision's counts to data/free_brain.db. Only fixed words, numbers and the hash from text_key() are
    stored: a kind, code, piece or source not in this module's own tables is stored as "other". Never raises; False
    when nothing was kept."""
    try:
        if not isinstance(decision, dict):
            return False
        now = time.time() if now is None else float(now)
        verdict = decision.get("verdict") if decision.get("verdict") in VERDICTS else "claude"
        kind = decision.get("kind") if decision.get("kind") in KINDS else "other"
        code = decision.get("code") if decision.get("code") in REASONS else "other"
        labels = set(PIECE_LABELS.values())
        pieces = ",".join(p for p in (decision.get("pieces") or []) if p in labels)
        key = key if isinstance(key, str) and re.fullmatch(r"[0-9a-f]{16}", key or "") else ""
        source = source if source in SOURCES else "other"
        path = Path(data_dir_ or data_dir()) / DB_NAME
        keep = int(settings(cfg)["keep_days"])
        with _LOCK:
            con = _connect(path)
            try:
                con.execute("INSERT INTO decisions (ts, day, surface, verdict, kind, code, pieces, context_needed, "
                            "private, claude_inr, free_inr_saved, acted, source, key) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (now, ist_day(now), norm_surface(surface), verdict, kind, code, pieces,
                             1 if decision.get("context_needed") else 0, 1 if decision.get("private") else 0,
                             _money(claude_inr), _money(free_inr_saved), 1 if acted is True else 0, source, key))
                con.execute("DELETE FROM decisions WHERE ts < ?", (now - keep * 86400,))
                con.commit()
            finally:
                con.close()
        return True
    except Exception:
        return False


def _empty_surface() -> dict:
    return {"seen": 0, "free": 0, "part": 0, "claude": 0, "asked": 0, "answered": 0, "good": 0, "bad": 0,
            "saved_inr": 0.0}


def _rows(path: Path, sql: str, args) -> list:
    if not path.exists():
        return []
    try:
        con = sqlite3.connect(str(path), timeout=2)
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return []


def summary(days=30, *, now=None, data_dir_=None, offload=True) -> dict:
    """The one summary the site can use alone (numbers only):
    {days, saved_inr, claude_inr, by_surface: {surface: {seen, free, part, claude, asked, answered, good, bad,
    saved_inr}}, verdicts: {free, part, claude}, reasons: {reason code: count}}.

    seen and the verdicts: decisions of the last `days` days, one per message (the same message seen by the chip, the
    hook and the button has one hash and counts once; its latest decision wins). asked, answered, good and bad: Free
    answer button answers (data/free_answer.db, on every surface; good = copied and not marked Not good) plus offload
    pieces on the Code tab (data/offload.db; good = accepted or fixed, bad = rejected). saved_inr: the button's saved
    rupees plus the offload pieces' saved dollars at Rs 88. claude_inr: what Claude would have cost for the messages
    decided free. offload=False leaves the offload pieces out (daily_savings passes it while offload is off).
    Never raises."""
    now = time.time() if now is None else float(now)
    since = now - float(days) * 86400
    base = Path(data_dir_ or data_dir())
    out = {"days": int(days), "saved_inr": 0.0, "claude_inr": 0.0,
           "by_surface": {s: _empty_surface() for s in SURFACES}, "verdicts": {v: 0 for v in VERDICTS}, "reasons": {}}
    latest: dict = {}
    for ts, surface, verdict, code, cinr, key, rid in _rows(
            base / DB_NAME, "SELECT ts, surface, verdict, code, claude_inr, key, id FROM decisions WHERE ts >= ? "
            "AND COALESCE(source, '') != 'study' ORDER BY ts, id", (since,)):
        surface = surface if surface in SURFACES else "chat"
        latest[(surface, key) if key else ("_row", rid)] = (surface, verdict, code, cinr)
    for surface, verdict, code, cinr in latest.values():
        verdict = verdict if verdict in VERDICTS else "claude"
        by = out["by_surface"][surface]
        by["seen"] += 1
        by[verdict] += 1
        out["verdicts"][verdict] += 1
        code = code if code in REASONS else "other"
        out["reasons"][code] = out["reasons"].get(code, 0) + 1
        if verdict == "free" and cinr:
            out["claude_inr"] += float(cinr)
    for surface, status, copied, verdict, inr in _rows(
            base / "free_answer.db", "SELECT " + _fa_surface(base) + ", status, copied, verdict, "
            "COALESCE(claude_inr, 0) FROM asks WHERE ts >= ?", (since,)):
        by = out["by_surface"][norm_surface(surface)]
        by["asked"] += 1
        if status == "answered":
            by["answered"] += 1
            if verdict == "not_good":
                by["bad"] += 1
            elif copied:
                by["good"] += 1
                by["saved_inr"] += float(inr or 0)
    for status, verdict, saved in (_rows(base / "offload.db", "SELECT status, verdict, COALESCE(saved_usd, 0) FROM "
                                         "offload WHERE ts >= ?", (since,)) if offload else ()):
        by = out["by_surface"]["code"]
        by["asked"] += 1
        if status == "done":
            by["answered"] += 1
            if verdict in ("accepted", "fixed"):
                by["good"] += 1
                by["saved_inr"] += float(saved or 0) * INR_PER_USD
            elif verdict == "rejected":
                by["bad"] += 1
    for by in out["by_surface"].values():
        by["saved_inr"] = round(by["saved_inr"], 2)
        out["saved_inr"] += by["saved_inr"]
    out["saved_inr"] = round(out["saved_inr"], 2)
    out["claude_inr"] = round(out["claude_inr"], 2)
    return out


def _fa_surface(base: Path) -> str:
    """free_answer.db's surface column, or 'chat' for a database made before it had one."""
    cols = {r[1] for r in _rows(base / "free_answer.db", "PRAGMA table_info(asks)", ())}
    return "COALESCE(surface, 'chat')" if "surface" in cols else "'chat'"


# --------------------------------------------------------------------------- the messages a free model would get

SYSTEM = ("You answer one request well and briefly. Earlier turns of the chat, when given, are context only. "
          "Answer in the language of the request. Never ask for or repeat secrets.")


def gated(text: str, prior_turns=None, files=None, cfg=None, system=None, sensitive_check=None):
    """(ok, why, messages, ticket) for the whole message, through the offload privacy gate (offload.gated_messages):
    the typed text is the task; earlier turns and inlined files go as file blocks, which the gate reads for secrets.
    Only the loose and open levels take them (the strict gate refuses any)."""
    import offload
    s = settings(cfg)
    inline, blind = _files(files if files is not None else 0, s)
    if blind:
        return False, "an attached file has no text", None, None
    prior = _prior_texts(prior_turns, s)
    blocks = list(inline)
    if prior:
        blocks.insert(0, ("earlier turns of this chat", "\n\n".join(prior)))
    return offload.gated_messages(text, "", sensitive_check=sensitive_check, privacy=privacy_level(cfg),
                                  system=system or SYSTEM, files=blocks or None, max_chars=int(s["max_chars"]) + 2000)
