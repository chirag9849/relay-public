"""Free answer (rule 237, 13 Dec 2026): a normal Claude chat draft answered by a free cloud model, on his click.

The owner, 13 Dec 2026: "Normal Claude chats, even in browsers, should shift some of the stuff to free Cloud models
after I've installed Relay. That's the whole point."

How it works:
  1. /route (server.py) adds "free_answer" to the plan: whether this draft is eligible, its kind, and the reason when
     it is not (offer()). The chip lights a "Free answer" button for an eligible draft.
  2. His click posts the draft to /free_answer (the extension's Origin or the X-Relay-Client header only, refused while
     paused). eligible() runs again here (the chip's word is never trusted), then the offload privacy gate, then the
     free chain of offload.py (free providers only: offload.send refuses anything paid, PaidRefused).
  3. The answer is shown in a panel beside the composer: Copy, "Ask Claude instead", "Not good". Relay never sends
     the message to Claude, never types into the composer and never presses Enter.

Eligible means: a normal chat (not the Code tab), self-contained (a first message, or one that stands alone), no
attached file, not high stakes, not private (the gate), and a kind free models do well: format, rewrite, summary,
translate, define, a simple explanation, a short email or message. Anything else stays with Claude.

Stored (data/free_answer.db): counts only, never any text. Offers per day and kind; per ask: kind, status, code,
provider, model, tokens, ms, the Claude pick and effort it replaced, the rupees Claude would have cost, copied, verdict.
Saving: the rupees of the Claude reply it replaced, counted when he copies the answer and does not mark it Not good.

Off by default (config "free_answer": {"enabled": false}); every pack and the public copy carry it off.
Python standard library only. Tests: tests/test_free_answer.py (fake provider caller, temp data folder).
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import threading
import time
from pathlib import Path

import offload

DB_NAME = "free_answer.db"
INR_PER_USD = 88.0

DEFAULTS = {
    "enabled": False,
    "max_chars": 12_000,          # typed and pasted text together
    "min_words": 3,
    "explain_max_words": 60,      # a longer "explain" is a lesson or an analysis, not a simple explanation
    "email_max_words": 120,       # the request for a short email or message, not the material pasted into it
    "translate_bare_words": 25,   # "how do you say thank you in French" needs no text to work on
    "timeout": 25,
    "max_attempts": 3,
    "max_tokens": 1500,
    "kind_min_verdicts": 5,       # a kind with this many marks ...
    "kind_min_rate": 0.5,         # ... and fewer good than this stops being offered
    "keys_cache_s": 300,
}

KINDS = ("format", "rewrite", "summary", "translate", "define", "explain", "email")

REASONS = {
    "off": "Free answers are switched off.",
    "empty": "Nothing to answer yet.",
    "too_short": "Too short to tell what you want.",
    "code_surface": "Free answers are for normal chats, not the Code tab.",
    "attachments": "It has a file the free model cannot see.",
    "too_long": "Too long for a free answer.",
    "follow_up": "It leans on earlier messages in this chat.",
    "high_stakes": "This one matters, so Claude should answer it.",
    "needs_web": "It needs the web or current facts.",
    "judgement": "It asks for a judgement call, which Claude keeps.",
    "private": "It holds private details, which stay on this PC.",
    "personal": "It speaks about people, which the strict privacy level keeps on this PC.",
    "not_self_contained": "The free model would not have all it needs.",
    "code": "Code questions stay with Claude.",
    "reasoning": "It needs careful reasoning.",
    "long_writing": "Longer writing stays with Claude.",
    "facts": "A free model can get facts wrong.",
    "not_simple": "Not a simple explanation.",
    "no_text": "There is no text in it to work on.",
    "brainstorm": "Ideas and plans stay with Claude.",
    "chat": "Not a task a free model does well.",
    "other": "Not a task a free model does well.",
    "kind_failing": "Free answers of this kind were often not good enough.",
    "no_key": "No free model key is set up.",
    "paused": "Relay is paused.",
}

ELIGIBLE_TEXT = {
    "format": "A free model can reformat this.",
    "rewrite": "A free model can rewrite this.",
    "summary": "A free model can summarise this.",
    "translate": "A free model can translate this.",
    "define": "A free model can define this.",
    "explain": "A free model can explain this.",
    "email": "A free model can write this short message.",
}

SYSTEM = ("You answer one message for a person. Everything you need is in the message. Reply with the answer only: "
          "no preamble, no note about yourself, no follow-up questions. Keep the person's language unless asked to "
          "translate. For a rewrite, a summary or a reformat, use only what the given text says and add no new facts, "
          "names or numbers. Keep it as short as the task allows. Plain text or simple Markdown.")

_FORMAT_RE = re.compile(
    r"\b(convert|reformat|re-format|format|turn|put|arrange|organi[sz]e)\b.{0,60}\b(table|bullet(?:ed)? points?|bullets|"
    r"bulleted list|numbered list|markdown|json|csv|yaml|columns?)\b", re.I | re.S)
_DEFINE_RE = re.compile(
    r"\bwhat does .{1,60}\b(mean|stand for)\b|\bmeaning of\b|\bdefine\b|\bdefinition of\b|\bwhat is meant by\b|"
    r"\b(full form|abbreviation) of\b", re.I | re.S)
_SHORT_WHAT_RE = re.compile(r"^\s*what(?:'s| is| are)\s+(?:a |an )?([\w./&'-]+(?:\s+[\w./&'-]+)?)\s*\??\s*$", re.I)
_NOT_A_TERM = re.compile(r"\b(time|date|day|weather|price|rate|score|news|today|now|latest|it|this|that|my|your|"
                         r"the|best|next|happening|up|wrong)\b", re.I)
_PRACTICE_RE = re.compile(r"\b(mock|interview|quiz|test me|practi[cs]e|drill|exam|viva|grill me|ask me)\b", re.I)
_MESSAGE_RE = re.compile(
    r"\b(e-?mail|mail|message|msg|note|reply|response|text|whatsapp|dm|linkedin (message|note)|slack message|"
    r"wish|greeting|caption|thank[- ]you note)\b", re.I)
_LONG_FORM_RE = re.compile(r"\b(cover letter|sop|statement of purpose|essay|report|article|blog|proposal|speech|"
                           r"resume|cv|thesis|chapter|story|script|post)\b", re.I)
_WRITE_RE = re.compile(r"\b(write|draft|compose|reply|respond|send|frame|prepare)\b", re.I)
_GIVEN_RE = re.compile(r"[:\n]\s*\S+(?:\s+\S+){3,}|[\"“‘'].{12,}[\"”’']", re.S)

_CATEGORY_CODE = {
    "simple_code": "code", "coding_agentic": "code", "debugging": "code",
    "analysis_reasoning": "reasoning", "finance_valuation": "reasoning",
    "research_current": "needs_web", "legal_medical": "high_stakes",
    "planning_personal": "brainstorm", "brainstorm": "brainstorm",
    "deliverable": "long_writing", "file_document": "attachments",
    "chat": "chat", "factual_qa": "facts",
}


def _allowed(config_on: bool) -> bool:
    """The owner's copy: the config's switch, as before. A friend copy, the public edition, any pack: only the copy's
    own opt-in with a free key (free_models.py, 13 Dec 2026). Any error is off."""
    try:
        import free_models
        return free_models.allowed(config_on)
    except Exception:
        return False


def settings(cfg: dict | None) -> dict:
    raw = (cfg or {}).get("free_answer") if isinstance(cfg, dict) else None
    out = dict(DEFAULTS)
    if isinstance(raw, dict):
        out.update({k: v for k, v in raw.items() if not str(k).startswith("_")})
    out["enabled"] = _allowed(out.get("enabled") is True)
    return out


def enabled(cfg: dict | None) -> bool:
    return settings(cfg)["enabled"]


def privacy_level(cfg: dict | None) -> str:
    """The offload privacy level on the owner's own copy ("loose" there), "strict" everywhere else."""
    try:
        import offload_plan
        if offload_plan.owners_copy():
            level = offload.settings(cfg or {}).get("privacy")
            return level if level in ("loose", "open") else "strict"
    except Exception:
        pass
    return "strict"


def task_text(typed: str, pasted: str = "") -> str:
    typed = (typed or "").strip()
    pasted = (pasted or "").strip()
    return typed + ("\n\n" + pasted if pasted else "")


def unread_paste(pasted: str, pasted_chars=0) -> bool:
    """A pasted block the page shows only in part: fewer characters are here than the block holds, so a free model
    would work on a cut text without knowing it. The same rule as server._route's "readable"."""
    return _int(pasted_chars) > len(pasted or "")


def _gate_code(why: str) -> str:
    w = (why or "").lower()
    if "too long" in w:
        return "too_long"
    if "chat or the user's project" in w:
        return "follow_up"
    if "tools, the web" in w:
        return "needs_web"
    if "judgement" in w:
        return "judgement"
    if "speaks of a person" in w:
        return "personal"
    if ("never go" in w or "sensitive" in w or "private" in w or "own life" in w or "names files" in w
            or "could not check" in w or "could not be read" in w):
        return "private"
    if "empty" in w:
        return "empty"
    return "not_self_contained"


def _has_given_text(typed: str, pasted: str) -> bool:
    return bool((pasted or "").strip()) or bool(_GIVEN_RE.search(typed or ""))


_BACK_RE = re.compile(
    r"\b(again|above|earlier|before|previous(?:ly)?|last (?:one|answer|reply|message|version)|"
    r"you (?:just|said|wrote|gave|made|told)|same (?:one|thing)|the (?:first|second|third|other) one|that one|"
    r"as i said|instead)\b", re.I)
_PRONOUN_RE = re.compile(r"\b(it|this|that|they|them|these|those|he|she|him|her)\b", re.I)


def _alone_later(typed: str, pasted: str) -> bool:
    """A draft in a running chat that still carries all it needs: it plainly stands alone, or it gives its own text
    to work on ("Rewrite this: ..."), or it asks what a named term means. Anything that points back is a follow-up."""
    import learning
    given = _has_given_text(typed, pasted)
    head = re.split(r"[:\n]", typed, maxsplit=1)[0] if given else typed
    if _BACK_RE.search(head) or learning.needs_context(typed, True):
        return False
    if learning.stands_alone(typed) or given:
        return True
    words = len(typed.split())
    if (_DEFINE_RE.search(typed) or _SHORT_WHAT_RE.match(typed)) and words <= 12:
        return not _PRONOUN_RE.search(typed)
    return False


def kind_of(typed: str, pasted: str, s: dict | None = None) -> tuple[str | None, str]:
    """(kind, "") for a task free models do well, else (None, the reason code). Text rules only (no network)."""
    import learning
    s = s or DEFAULTS
    words = len(typed.split())
    if _FORMAT_RE.search(typed):
        return ("format", "") if _has_given_text(typed, pasted) else (None, "no_text")
    if _DEFINE_RE.search(typed) and words <= 30:
        return "define", ""
    short = _SHORT_WHAT_RE.match(typed)
    if short and not _NOT_A_TERM.search(short.group(1)):
        return "define", ""                         # "what is EBITDA", "what is a hedge fund"
    cat = learning.categorize(task_text(typed, pasted))
    if cat == "rewrite_edit":
        return ("rewrite", "") if _has_given_text(typed, pasted) else (None, "no_text")
    if cat == "summarise_extract":
        return ("summary", "") if _has_given_text(typed, pasted) else (None, "no_text")
    if cat == "translate":
        if _has_given_text(typed, pasted) or words <= int(s["translate_bare_words"]):
            return "translate", ""
        return None, "no_text"
    if cat == "explain_concept":
        if _PRACTICE_RE.search(typed) or words > int(s["explain_max_words"]):
            return None, "not_simple"
        return "explain", ""
    if cat == "writing_long":
        if (_MESSAGE_RE.search(typed) and _WRITE_RE.search(typed) and not _LONG_FORM_RE.search(typed)
                and words <= int(s["email_max_words"])):
            return "email", ""
        return None, "long_writing"
    return None, _CATEGORY_CODE.get(cat, "other")


def classify(typed: str, pasted: str = "", first: bool = True, attachments: int = 0, files: int = 0,
             surface: str = "extension", cfg: dict | None = None, privacy: str | None = None,
             gate=None, pasted_chars: int = 0) -> tuple[str | None, str]:
    """(kind, "") when the draft may get a free answer, else (None, reason code). No switch, key or store checks:
    the replay (eval/free_answer_replay.py) uses this on his past messages. gate: offload.gate by default."""
    import learning
    s = settings(cfg)
    typed = typed if isinstance(typed, str) else ""
    pasted = pasted if isinstance(pasted, str) else ""
    if not typed.strip() and not pasted.strip():
        return None, "empty"
    if len(typed.split()) < int(s["min_words"]) and not pasted.strip():
        return None, "too_short"
    if surface == "code":
        return None, "code_surface"
    if blind_files(attachments, files, pasted, pasted_chars) > 0:
        return None, "attachments"
    whole = task_text(typed, pasted)
    if len(whole) > int(s["max_chars"]):
        return None, "too_long"
    if first:
        if learning.needs_context(typed, True):
            return None, "follow_up"
    elif not _alone_later(typed, pasted):
        return None, "follow_up"
    if learning.looks_high_stakes(whole) or learning.looks_serious_medical(whole):
        return None, "high_stakes"
    level = privacy or privacy_level(cfg)          # the privacy gate first: a held message says so, whatever its kind
    ok, gwhy = (gate or offload.gate)(whole, "", None, int(s["max_chars"]) + 1000, privacy=level)
    if not ok:
        return None, _gate_code(gwhy)
    kind, why = kind_of(typed, pasted, s)
    if kind is None:
        return None, why
    return kind, ""


def verdict_text(kind: str | None, code: str) -> str:
    if kind:
        return ELIGIBLE_TEXT.get(kind, "A free model can answer this.")   # the free brain's wider kinds (rule 238)
    return REASONS.get(code, REASONS["other"])


def text_key(text: str) -> str:
    return hashlib.sha256((text or "").strip().encode("utf-8", "replace")).hexdigest()


def ist_day(ts: float) -> str:
    return offload.ist_day(ts)


# --------------------------------------------------------------------------- the store (counts only, no text)

_lock = threading.Lock()


class Store:
    def __init__(self, path: Path, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _lock:
            con = sqlite3.connect(self.path, timeout=15)
            try:
                con.execute("""CREATE TABLE IF NOT EXISTS asks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, day TEXT, kind TEXT, status TEXT, code TEXT,
                    provider TEXT, model TEXT, in_tokens INTEGER, out_tokens INTEGER, ms INTEGER, pick TEXT,
                    effort TEXT, claude_inr REAL, copied INTEGER DEFAULT 0, verdict TEXT, verdict_ts REAL)""")
                con.execute("""CREATE TABLE IF NOT EXISTS offers (
                    day TEXT, kind TEXT, n INTEGER, PRIMARY KEY (day, kind))""")
                if "surface" not in {r[1] for r in con.execute("PRAGMA table_info(asks)")}:
                    con.execute("ALTER TABLE asks ADD COLUMN surface TEXT")   # rule 238: old rows read as chat
                con.commit()
            finally:
                con.close()

    def _exec(self, sql, args=(), fetch=False, lastid=False):
        with _lock:
            con = sqlite3.connect(self.path, timeout=15)
            try:
                cur = con.execute(sql, args)
                out = cur.fetchall() if fetch else (cur.lastrowid if lastid else cur.rowcount)
                con.commit()
                return out
            finally:
                con.close()

    def offered(self, kind: str) -> None:
        day = ist_day(self.clock())
        self._exec("INSERT INTO offers (day, kind, n) VALUES (?, ?, 1) ON CONFLICT(day, kind) DO UPDATE SET n=n+1",
                   (day, kind))

    def add(self, **row) -> int:
        now = self.clock()
        cols = ("kind", "status", "code", "provider", "model", "in_tokens", "out_tokens", "ms", "pick", "effort",
                "claude_inr", "surface")
        return self._exec(f"INSERT INTO asks (ts, day, {', '.join(cols)}) VALUES (?, ?, {', '.join('?' * len(cols))})",
                          (now, ist_day(now), *[row.get(c) for c in cols]), lastid=True)

    def mark(self, aid: int, verdict: str) -> bool:
        """verdict "copied" sets copied; "not_good" sets the verdict. Only on an answered row."""
        now = self.clock()
        if verdict == "copied":
            n = self._exec("UPDATE asks SET copied=1 WHERE id=? AND status='answered'", (int(aid),))
        else:
            n = self._exec("UPDATE asks SET verdict=?, verdict_ts=? WHERE id=? AND status='answered'",
                           (verdict, now, int(aid)))
        return bool(n)

    def kind_rate(self, kind: str) -> tuple[int, float | None]:
        """(marks, good share): a copy without Not good is good, Not good is bad."""
        rows = self._exec("SELECT copied, verdict FROM asks WHERE kind=? AND status='answered' AND "
                          "(copied=1 OR verdict IS NOT NULL)", (kind,), fetch=True)
        if not rows:
            return 0, None
        good = sum(1 for c, v in rows if v != "not_good" and c)
        return len(rows), good / len(rows)

    def provider_rate(self, provider: str, kind: str) -> tuple[int, float | None]:
        rows = self._exec("SELECT copied, verdict FROM asks WHERE provider=? AND kind=? AND status='answered' AND "
                          "(copied=1 OR verdict IS NOT NULL)", (provider, kind.replace("free_", "")), fetch=True)
        if not rows:
            return 0, None
        return len(rows), sum(1 for c, v in rows if v != "not_good" and c) / len(rows)

    def summary(self, day: str | None = None) -> dict:
        where, args = ("WHERE day=?", (day,)) if day else ("", ())
        out = {"offered": 0, "asked": 0, "answered": 0, "refused": 0, "failed": 0, "copied": 0, "not_good": 0,
               "saved_inr": 0.0, "possible_inr": 0.0, "free_tokens": 0}
        for (n,) in self._exec(f"SELECT COALESCE(SUM(n),0) FROM offers {where}", args, fetch=True):
            out["offered"] = int(n or 0)
        rows = self._exec(f"SELECT status, copied, verdict, COALESCE(claude_inr,0), COALESCE(in_tokens,0)+"
                          f"COALESCE(out_tokens,0) FROM asks {where}", args, fetch=True)
        for status, copied, verdict, inr, toks in rows:
            out["asked"] += 1
            if status == "answered":
                out["answered"] += 1
                out["possible_inr"] += float(inr)
                out["free_tokens"] += int(toks)
                if verdict == "not_good":
                    out["not_good"] += 1
                elif copied:
                    out["copied"] += 1
                    out["saved_inr"] += float(inr)
            elif status == "refused":
                out["refused"] += 1
            else:
                out["failed"] += 1
        out["saved_inr"] = round(out["saved_inr"], 3)
        out["possible_inr"] = round(out["possible_inr"], 3)
        return out

    def by_day(self) -> dict:
        days = sorted({d for (d,) in self._exec("SELECT DISTINCT day FROM asks", fetch=True)}
                      | {d for (d,) in self._exec("SELECT DISTINCT day FROM offers", fetch=True)})
        out = {}
        for d in days:
            s = self.summary(d)
            out[d] = {k: s[k] for k in ("offered", "answered", "copied", "not_good", "saved_inr", "possible_inr")}
        return out


class _ChainStore:
    """What offload.Offloader.chain reads (provider_rate), from this store: a provider weak on a kind goes last."""

    def __init__(self, store: Store):
        self.store = store

    def provider_rate(self, provider, kind):
        return self.store.provider_rate(provider, kind)


# --------------------------------------------------------------------------- the answerer (server.py holds one)

def ask_free(cfg: dict, ticket, messages: list, kind: str, level: str, usage, key_lookup, caller=None,
             sensitive_check=None, chain_store=None) -> dict:
    """Ask the free chain once (offload's providers, free models only, PaidRefused for anything paid), messages
    already gated (offload.gated_messages). {ok: True, text, name, label, model, ms, in_tokens, out_tokens} or
    {ok: False, code: no_provider | too_big | all_failed}. Used by Answerer and the replay's judge."""
    s = settings(cfg)
    off = offload.Offloader(cfg, usage=usage, key_lookup=key_lookup, sensitive_check=sensitive_check,
                            store=chain_store, caller=caller or offload.call)
    max_tokens = max(64, min(int(s["max_tokens"]), 8000))
    need = offload.est_tokens(SYSTEM + messages[-1]["content"]) + max_tokens
    return off.first_free_answer(ticket, messages, kind, need, private=(level == "strict"), max_tokens=max_tokens,
                                 max_attempts=int(s["max_attempts"]), timeout=float(s["timeout"]))


class Answerer:
    """One per server. cfg_fn returns the current config. Tests pass key_lookup, usage, caller and clock."""

    OFFER_KEEP_S = 1800
    OFFER_MAX = 300

    def __init__(self, cfg_fn, data_dir, key_lookup=None, usage=None, caller=None, clock=time.time,
                 sensitive_check=None, owners_privacy=None):
        self.cfg_fn = cfg_fn
        self.data_dir = Path(data_dir)
        self.key_lookup = key_lookup
        self.usage = usage
        self.caller = caller
        self.clock = clock
        self.sensitive_check = sensitive_check
        self.owners_privacy = owners_privacy          # tests fix the privacy level; None = privacy_level(cfg)
        self._store = None
        self._offers: dict[str, dict] = {}            # text hash -> {kind, pick, effort, claude_inr, at}; memory only
        self._olock = threading.Lock()
        self._keys = (None, 0.0, False)

    @property
    def store(self) -> Store:
        if self._store is None:
            self._store = Store(self.data_dir / DB_NAME, clock=self.clock)
        return self._store

    def _lookup(self):
        if self.key_lookup is not None:
            return self.key_lookup
        return offload._key_lookup()

    def keys_ready(self, cfg, private: bool = False) -> bool:
        """A free provider with a key (no_training only when private). Cached a few minutes."""
        ok, at, was = self._keys
        now = self.clock()
        if ok is not None and was == private and now - at < float(settings(cfg)["keys_cache_s"]):
            return ok
        try:
            ok = any(offload.is_free(p) and (not private or p.get("no_training"))
                     for p in offload.providers_with_key(cfg, self._lookup()))
        except Exception:
            ok = False
        self._keys = (ok, now, private)
        return ok

    def _level(self, cfg) -> str:
        return self.owners_privacy or privacy_level(cfg)

    def check(self, typed, pasted="", first=True, attachments=0, files=0, surface="extension",
              cfg=None, prior_turns=None, pasted_chars=0) -> tuple[str | None, str]:
        """classify() plus the switch, the kind's record and a key."""
        cfg = self.cfg_fn() if cfg is None else cfg
        s = settings(cfg)
        if not s["enabled"]:
            return None, "off"
        if brain_on(cfg):         # rule 238: the free brain's one decision, on every surface
            d = brain_decision(typed, pasted, attachments, files, surface, cfg, prior_turns, pasted_chars)
            if d.get("verdict") != "free":
                return None, d.get("code") or "other"
            kind = d["kind"]
        else:
            kind, why = classify(typed, pasted, first, attachments, files, surface, cfg, privacy=self._level(cfg),
                                 pasted_chars=pasted_chars)
            if kind is None:
                return None, why
        n, rate = self.store.kind_rate(kind)
        if n >= int(s["kind_min_verdicts"]) and rate is not None and rate < float(s["kind_min_rate"]):
            return None, "kind_failing"
        if not self.keys_ready(cfg, self._level(cfg) == "strict"):
            return None, "no_key"
        return kind, ""

    # ---- /route

    def offer(self, req: dict, typed: str, pasted: str, plan: dict) -> dict | None:
        """The plan's "free_answer" field, or None when the feature is off (the plan then has no such field)."""
        cfg = self.cfg_fn()
        if not enabled(cfg) or plan.get("paused"):
            return None
        files = len(req.get("files") or [])
        kind, code = self.check(typed, pasted, bool(req.get("first")), int(req.get("attachments") or 0), files,
                                str(req.get("surface") or "extension"), cfg,
                                pasted_chars=req.get("pasted_chars"))
        out = {"eligible": kind is not None, "kind": kind, "code": code,
               "reason": verdict_text(kind, code) if kind else reason_text(code)}
        if kind is None:
            return out
        cell = next((c for c in plan.get("grid") or [] if isinstance(c, dict) and c.get("rec")), None)
        pick = (cell or {}).get("model") or plan.get("rec")
        effort = (cell or {}).get("effort") or (((plan.get("options") or {}).get(pick) or {}).get("effort"))
        inr = (cell or {}).get("cost_inr")
        if not isinstance(inr, (int, float)) or isinstance(inr, bool):
            inr = claude_inr(pick, effort, req, cfg)
        out["claude_inr"] = round(float(inr or 0.0), 3)
        key = text_key(task_text(typed, pasted))
        now = self.clock()
        with self._olock:
            new = key not in self._offers
            self._offers[key] = {"kind": kind, "pick": pick, "effort": effort, "claude_inr": out["claude_inr"],
                                 "at": now}
            if len(self._offers) > self.OFFER_MAX:
                for k in sorted(self._offers, key=lambda k: self._offers[k]["at"])[:len(self._offers) - self.OFFER_MAX]:
                    self._offers.pop(k, None)
        if new:
            try:
                self.store.offered(kind)
            except Exception:
                pass
        return out

    def _remembered(self, key: str) -> dict | None:
        with self._olock:
            o = self._offers.get(key)
        if o and self.clock() - o["at"] <= self.OFFER_KEEP_S:
            return o
        return None

    # ---- /free_answer

    def answer(self, body: dict) -> dict:
        """{ok, answer, kind, provider, model, ms, tokens, id, claude_inr} or {ok: False, code, reason}. Never raises."""
        try:
            return self._answer(body)
        except Exception as e:
            return {"ok": False, "code": "error", "reason": f"Relay error ({type(e).__name__})."}

    def _answer(self, body: dict) -> dict:
        cfg = self.cfg_fn()
        s = settings(cfg)
        typed = body.get("text") if isinstance(body.get("text"), str) else ""
        pasted = body.get("pasted") if isinstance(body.get("pasted"), str) else ""
        pasted_chars = max(_int(body.get("pasted_chars")), len(pasted))
        req = {"text": typed, "typed": typed, "first": body.get("first") is True,
               "chat_tokens": _int(body.get("chat_tokens")), "attachments": _int(body.get("attachments")),
               "pasted_chars": pasted_chars, "current": body.get("current") if body.get("current") in
               ("haiku", "sonnet", "opus", "fable") else None, "files": []}
        surface = str(body.get("surface") or "extension")[:20]
        prior = body.get("prior_turns") if isinstance(body.get("prior_turns"), list) else None
        kind, code = self.check(typed, pasted, req["first"], req["attachments"], _int(body.get("files")),
                                surface, cfg, prior_turns=prior, pasted_chars=pasted_chars)
        where = _surface_name(surface)
        brain = brain_on(cfg)
        if brain:
            _brain_record(typed, pasted, req["attachments"], _int(body.get("files")), surface, cfg, prior,
                          self.data_dir, self.clock(), pasted_chars)
        if kind is None:
            if code not in ("off",):
                self.store.add(status="refused", code=code, surface=where)
            return {"ok": False, "code": code, "reason": reason_text(code)}
        whole = task_text(typed, pasted)
        level = self._level(cfg)
        if brain:                 # the earlier turns go as a file block the gate reads for secrets (rule 238)
            import free_brain
            system = SYSTEM + (" Earlier turns of the chat, when given, are context only." if prior else "")
            ok, why, messages, ticket = free_brain.gated(whole, prior, None, cfg, system=system,
                                                         sensitive_check=self.sensitive_check)
        else:
            ok, why, messages, ticket = offload.gated_messages(whole, "", None, self.sensitive_check,
                                                               int(s["max_chars"]) + 1000, system=SYSTEM,
                                                               privacy=level)
        if not ok:
            code = _gate_code(why)
            self.store.add(status="refused", code=code, kind=kind, surface=where)
            return {"ok": False, "code": code, "reason": reason_text(code)}
        remembered = self._remembered(text_key(whole)) or {}
        pick = remembered.get("pick") or (body.get("pick") if body.get("pick") in ("haiku", "sonnet", "opus", "fable")
                                          else None)
        effort = remembered.get("effort") or (body.get("effort") if isinstance(body.get("effort"), str) else None)
        inr = remembered.get("claude_inr")
        if inr is None:
            inr = claude_inr(pick, effort, req, cfg)
        usage = self.usage
        if usage is None:
            import relay as relay_core
            usage = relay_core.Usage(self.data_dir / "usage.db")
        got = ask_free(cfg, ticket, messages, "free_" + kind, level, usage, self._lookup(), self.caller,
                       self.sensitive_check, _ChainStore(self.store))
        if got.get("code") == "too_big":
            self.store.add(status="refused", code="too_long", kind=kind, surface=where)
            return {"ok": False, "code": "too_long", "reason": reason_text("too_long")}
        if got.get("code") == "no_provider":
            self.store.add(status="failed", code="no_provider", kind=kind, pick=pick, effort=effort, claude_inr=inr,
                           surface=where)
            return {"ok": False, "code": "no_provider",
                    "reason": "No free model is ready (no key, or today's free quota is used)."}
        if got.get("ok"):
            aid = self.store.add(status="answered", kind=kind, provider=got["name"], model=got["model"],
                                 in_tokens=got["in_tokens"], out_tokens=got["out_tokens"], ms=got["ms"], pick=pick,
                                 effort=effort, claude_inr=round(float(inr or 0.0), 3), surface=where)
            return {"ok": True, "answer": got["text"], "kind": kind, "provider": got["label"], "model": got["model"],
                    "ms": got["ms"], "tokens": {"in": got["in_tokens"], "out": got["out_tokens"]}, "id": aid,
                    "claude_inr": round(float(inr or 0.0), 3), "pick": pick}
        self.store.add(status="failed", code="all_failed", kind=kind, pick=pick, effort=effort, claude_inr=inr,
                       surface=where)
        return {"ok": False, "code": "all_failed",
                "reason": "The free models did not answer this time. Ask Claude instead."}

    def verdict(self, aid, verdict: str) -> dict:
        if verdict not in ("copied", "not_good") or not isinstance(aid, int) or isinstance(aid, bool):
            return {"ok": False}
        return {"ok": bool(self.store.mark(aid, verdict))}


def brain_on(cfg) -> bool:
    """The free brain (free_brain.py, rule 238) decides for the button when its own switch is on."""
    try:
        import free_brain
        return free_brain.enabled(cfg)
    except Exception:
        return False


def blind_files(attachments, files, pasted, pasted_chars=0) -> int:
    """How many attached things the free model would not see. A pasted block whose whole text is here is no file; one
    that is here only in part is (unread_paste)."""
    if unread_paste(pasted, pasted_chars):
        return max(1, _int(attachments)) + _int(files)
    readable = 1 if (pasted or "").strip() and attachments else 0
    return max(0, _int(attachments) - readable) + _int(files)


def brain_decision(typed, pasted, attachments, files, surface, cfg, prior_turns=None, pasted_chars=0) -> dict:
    import free_brain
    return free_brain.decide(task_text(typed, pasted), surface,
                             files=blind_files(attachments, files, pasted, pasted_chars),
                             prior_turns=prior_turns, cfg=cfg)


def _brain_record(typed, pasted, attachments, files, surface, cfg, prior_turns, data_dir=None, now=None,
                  pasted_chars=0) -> None:
    """The /free_answer path records its decision too (the same message hash as /route, so it counts once)."""
    try:
        import free_brain
        d = brain_decision(typed, pasted, attachments, files, surface, cfg, prior_turns, pasted_chars)
        free_brain.record(d, surface, key=free_brain.text_key(task_text(typed, pasted)), source="free_answer",
                          acted=True, cfg=cfg, now=now, data_dir_=data_dir)
    except Exception:
        pass


def _surface_name(surface) -> str:
    try:
        import free_brain
        return free_brain.norm_surface(surface)
    except Exception:
        return "chat"


def reason_text(code: str) -> str:
    if code in REASONS:
        return REASONS[code]
    try:
        import free_brain
        return free_brain.REASONS.get(code, REASONS["other"])
    except Exception:
        return REASONS["other"]


def _int(v) -> int:
    try:
        return max(0, min(int(v), 10_000_000)) if not isinstance(v, bool) else 0
    except (TypeError, ValueError):
        return 0


def claude_inr(pick, effort, req: dict, cfg: dict | None) -> float:
    """What the Claude reply would have cost in rupees, priced as the chip's grid prices it (choices._cost). No pick
    known: Sonnet at medium."""
    try:
        import choices
        import turn_cost
        model = pick if pick in ("haiku", "sonnet", "opus", "fable") else "sonnet"
        effort = effort if effort in choices.EFFORTS else "medium"
        rate = float(((cfg or {}).get("api_budget") or {}).get("inr_per_usd") or INR_PER_USD)
        r = dict(req)
        if r.get("first") and not r.get("chat_tokens"):
            r["chat_tokens"] = 1                        # a new normal chat, as server.route_plan prices it
        return choices._cost(model, effort, r, cfg or {}, turn_cost, rate, choices.extra_tokens(r))
    except Exception:
        return 0.0


def savings(path: Path) -> dict | None:
    """daily_savings' "free_answer" block, or None when nothing was ever offered or asked (no file: None)."""
    path = Path(path)
    if not path.exists():
        return None
    try:
        store = Store(path)
        total = store.summary()
        if not (total["offered"] or total["asked"]):
            return None
        total["days"] = store.by_day()
        return total
    except Exception:
        return None
