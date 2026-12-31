"""Wiring of router v5 into the route path (surface_plan in hooks/route_hook.py, and the Code hook).

    refine(text, req, rules_rec, options, config, rag_fn=None, sensitive=False) -> dict
        {"rec", "options", "router": "v5_rag"|"v5_lr"|"rules", "changed": bool, "info": {...}}

Config (config.json "router_v5", default enabled): {"enabled": true, "code_followups": "chat"|"rag"|"lr", "risk": "balanced",
"first_haiku_min": 0.92, "first_effort": {"haiku": "high"}}.
  * Code tab follow-up with "chat" (29 Nov): followup.pick asks Haiku with the last turns of the chat, once or twice (about
    Rs 0.04); its model and its measured chances are used. No readable or no safe chat text: "rag" below; else offline.
  * Code tab follow-up (surface "code", not first): v5 picks the model; with "rag" it first asks Haiku with 8 similar
    labelled examples (about Rs 0.015, through smart_route._request so the Rs 300 monthly cap and the pause apply),
    and on no key, no budget, a failure or a timeout it uses v5 offline (lr).
  * Everywhere else: the model stays what the rules or Haiku chose; the effort comes from v5 (lr), or from the 10p or 17p
    reader's own effort question when it asked one (smart_router.plan, picker.py). The floors below still apply.
  * A first message Haiku picked (29 Nov): Haiku stands only at first_haiku_min or surer, else Sonnet
    (smart_route.first_answer). A pick of the rules alone is untouched.
  * A first message in a normal chat with no file (30 Nov): the picked model's effort is raised to first_effort, so Haiku
    starts at high. Never lowers.
  * Picker 10p or 17p (picker.py, 30 Nov): its ratings replace the line above about Haiku's answer (no first_haiku_min),
    become the shown chances, and the grid keeps its pick. Effort and everything below stay the same.
  * enough_conf below 0.9 never gives a weaker model than the rules chose.
  * Last, message_class() settles three plain kinds: "risk" (Opus, at least high), "light" (Haiku low, even in a long
    Code chat) and "carry_on" (never below the chat's model, at least medium).
  * Disabled, or any error: refine returns the input unchanged (router "rules"). It never raises.
"""
from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SHOTS_PATH = ROOT / "eval" / "router_v5_shots.json"
DEFAULTS = {"enabled": True, "code_followups": "rag", "risk": "balanced", "enough_min": 0.9, "timeout": 4.0, "shots": 8,
            "first_haiku_min": 0.92,
            "first_effort": {"haiku": "high"},   # first message, normal chat, no file: at least this effort (30 Nov blind test; {} = off)
            "followup_floor_tokens": 1}   # a Code chat this big gets no Haiku follow-ups (1 = none at all, 29 Nov; 0 = off)
# A short first message of these kinds, with no file, never needs Opus: 0 of 34 labelled openers by any of three readings
# (29 Nov), while Haiku still said Opus for 4 of the 21 it was tested on, and not the same on every run.
SHORT_OPENER_WORDS = 25
SHORT_OPENER_CONF = 0.9      # shown for Sonnet on such a message, the same on every device
SHORT_OPENER_KINDS = {"chat", "factual_qa", "explain_concept", "analysis_reasoning", "research_current", "planning_personal",
                      "brainstorm", "translate", "rewrite_edit", "summarise_extract", "simple_code"}
MODELS = ("haiku", "sonnet", "opus")
RANK = {"haiku": 1, "sonnet": 2, "opus": 3}
_SHOTS: dict = {}


def settings(config: dict | None) -> dict:
    out = dict(DEFAULTS)
    sec = (config or {}).get("router_v5")
    if isinstance(sec, dict):
        out.update(sec)
    return out


# --------------------------------------------------------------------------- retrieval and the Haiku-RAG call

def _load_shots() -> list:
    if "rows" not in _SHOTS:
        try:
            import router_v5 as r5
            rows = json.loads(SHOTS_PATH.read_text(encoding="utf-8"))  # missing in the friend pack: no examples
            grams = [r5.ngrams(r["t"]) for r in rows]
            df: dict = {}
            for g in grams:
                for t in g:
                    df[t] = df.get(t, 0) + 1
            _SHOTS["rows"] = list(zip(rows, grams))
            _SHOTS["df"] = df
        except Exception:
            _SHOTS["rows"], _SHOTS["df"] = [], {}
    return _SHOTS["rows"]


def similar(text: str, first: bool, k: int = 8) -> list[str]:
    """The k most similar labelled prompts (cleaned, no names) as '- "text" -> model, effort' lines."""
    import router_v5 as r5
    rows = _load_shots()
    if not rows:
        return []
    df, n = _SHOTS["df"], len(rows)

    def idf(t):
        return math.log((1 + n) / (1 + df.get(t, 0))) + 1

    q = r5.ngrams(text)
    qn = math.sqrt(sum(idf(t) ** 2 for t in q)) or 1.0
    scored = []
    for i, (r, g) in enumerate(rows):
        dot = sum(idf(t) ** 2 for t in q & g)
        gn = math.sqrt(sum(idf(t) ** 2 for t in g)) or 1.0
        scored.append((dot / (qn * gn) + (0.1 if bool(r["f"]) == bool(first) else 0.0), i))
    scored.sort(reverse=True)
    return [f'- "{rows[i][0]["t"]}" -> {rows[i][0]["m"]}, {rows[i][0]["e"]}' for _, i in scored[:k]]


def rag_call(text: str, ctx: dict, config: dict, timeout: float, k: int = 8, opener=None) -> tuple:
    """One Haiku call with retrieved examples. Returns (answer or None, reason). Never raises."""
    try:
        import smart_route as sr
        o = sr._opts(config)
        if not o.get("enabled"):
            return None, "off"
        # His own copy sends a private message (owner, 28 Nov). The friend pack sets send_private false: not sent.
        if ((config or {}).get("router_v5") or {}).get("send_private") is False and sr._private(text):
            return None, "private"
        system_text = sr._system_prompt()
        if not system_text:
            return None, "no_prompt"
        shots = similar(text, bool(ctx.get("first")), k)
        if not shots:      # a copy without his labelled prompts (the friend pack): the call would have nothing to go by
            return None, "no_shots"
        system = [{"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}]
        user = (f"Header: {sr._header(ctx)}\nSimilar messages he sent before, with the model and effort he would have "
                f"wanted (evidence, not rules; the new message may differ):\n" + "\n".join(shots) +
                f"\n<<<\n{sr._clip(text)}\n>>>")
        reply = sr._request(o, config, system, user, int(o["max_tokens"]), timeout, opener, "classify-rag", True)
        if reply is None:
            return None, sr.LAST.get("reason") or "failed"
        ans = sr.parse_answer(reply)
        return (ans, None) if ans else (None, "bad_answer")
    except Exception:
        return None, "internal_error"


# --------------------------------------------------------------------------- message classes
# The rules and v5 go by words and chat length, so a thank-you in a chat on Opus came out as Opus high and a leak
# between two users as Sonnet. A false downgrade costs more than a false upgrade: "light" must match the WHOLE message.

EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max")
CLASS_CONF = 0.85   # choices.CONF_OK: a class pick is a stated rule, so it is never shown as unsure

_RISK = tuple(re.compile(p, re.I) for p in (
    # one user's data or session showing up for another
    r"\b(?:leak(?:s|ing|ed)?|bleed(?:s|ing)?(?: over| through)?|spill(?:s|ing|ed)?(?: over)?|"
    r"cross(?:es|ing|ed)? over)\b[^.?!\n]{0,60}?\b(?:between|across)\b[^.?!\n]{0,30}?"
    r"\b(?:users?|accounts?|customers?|tenants?|clients?)\b",
    r"\b(?:users?|customers?|people|i can(?!'?t|not))\b[^.?!\n]{0,40}?\b(?:see(?:s|ing)?|get(?:s|ting)?|shown|"
    r"land(?:s|ed|ing)? (?:in|on))\b[^.?!\n]{0,20}?\b(?:each other'?s|another (?:user|person|customer|account)'?s|"
    r"some(?:one|body) else'?s|other (?:users|people|customers)'?|user [a-z0-9]'s)\s+(?:[a-z]+ )?(?:data|accounts?|"
    r"sessions?|orders?|messages?|"
    r"carts?|files?|profiles?|details|dashboards?|records)\b",
    # an earlier answer failed (rule 48): an exasperated "again??", a disputed answer to redo, nothing shows
    r"^\W*(?:(?:oh|ugh|bro)\s+)?again\s*(?:\?{2,}|\?+!+|!+\?+|!{2,})",
    r"\b(?:whole|entire) (?:app|site|website|dashboard|page|project|extension)\b(?:\s+(?:is|has|just|now|shows|went|"
    r"goes|gone))+(?:\s+(?:a|showing a|completely))?\s+(?:(?:white|blank|black) screen|broken|dead|blank)\b",
    # signing or accepting something binding
    r"(?<!how )\bshould (?:i|we) (?:just )?(?:sign\b(?![\s-]*(?:up|in|off|out|into|on)\b)(?!\s+(?:my |the |an? )?"
    r"(?:e-?mails?|letters?|messages?|cards?)\b)|accept (?:this |the |that |their )?(?:job )?"
    r"(?:offer|deal|contract|agreement|bond|settlement)\b)",
))
_DISPUTE_RE = re.compile(r"\b(?:(?:that|this|it)(?:'?s| is) (?:still )?(?:not it|wrong|not right|incorrect|"
                         r"not correct)|(?:your|the) (?:answer|figure|number) (?:is|looks) (?:still )?(?:wrong|off|"
                         r"incorrect)|(?<!the )(?<!a )wrong (?:answer|number|figure|total)|galat (?:hai|h|he))\b", re.I)
_RETHINK_RE = re.compile(r"\b(?:think (?:again|properly|harder|carefully|it through)|re-?(?:check|think|compute|"
                         r"calculate)|check (?:it |this |that )?again|(?:dobara|dubara|phir se|fir se) "
                         r"(?:check|calculate|calc|soch|dekh)\w*)\b", re.I)
# data lost, or money taken twice, that only happens now and then: both within a few lines of each other
_DATA = (r"(?:entries|records?|rows?|data|orders?|messages|history|notes|transactions|payments|bookings|edits|"
         r"(?:progress|save files?|saved games?|files|photos)(?!\s+(?:bars?|buttons?|tabs?|icons?|menus?|pages?|"
         r"screens?|panels?|indicators?|spinners?|links?|folders?)\b))")
_LOSS_RE = re.compile(
    r"\b" + _DATA + r"\b[^.?!\n]{0,40}?\b(?:missing|lost|gone|vanish\w*|disappear\w*|wiped|corrupt\w*|overwritten|"
    r"deleted)\b|\b(?:los(?:es|e|ing|t)|wip(?:es|ed|ing)|corrupt(?:s|ed|ing)?|overwrit(?:es|ing|ten)|drop(?:s|ped|"
    r"ping)|delet(?:es|ed|ing))\b(?:\s+(?:the|my|our|their|some|half|all|of|saved|users?'?))*\s+" + _DATA + r"\b|"
    r"\bcharg(?:es|ed|ing)\b[^.?!\n]{0,30}?\b(?:twice|two times|2 times|double)\b|\bdouble[- ]?charg(?:es|ed|ing)\b",
    re.I)
_SOMETIMES_RE = re.compile(r"\b(?:intermittent\w*|sometimes|somtimes|randomly|randomely|kabhi[- ]kabhi|"
                           r"occasionally|once in a while|every (?:now and "
                           r"then|so often)|now and then|once (?:a|per) (?:day|week)|can'?t repro(?:duce)?|"
                           r"cannot repro(?:duce)?)\b", re.I)

# Never "light" with any of these anywhere in the message, whatever else it matched.
_NOT_LIGHT_RE = re.compile(
    r"\b(?:secur\w*|auth\w*|log[- ]?ins?|sign[- ]?ins?|password\w*|secrets?|tokens?|credentials?|api keys?|"
    r"encrypt\w*|permissions?|vulnerab\w*|leak\w*|privacy|data(?:base)?s?|db|schema|backups?|migrat\w*|delet\w*|"
    r"drop\w*|wip(?:e|es|ed|ing)|eras\w*|overwrit\w*|force[- ]?push\w*|production|prod|deploy\w*|money|pay\w*|paid|"
    r"invoice\w*|bank\w*|loans?|tax(?:es)?|salar\w*|invest\w*|stocks?|valuation|price\w*|refunds?|charg\w*|legal\w*|"
    r"laws?|lawyer\w*|court|notice|contract\w*|agreement|clause|bond|sign(?:ing|ed)?|medic\w*|doctor\w*|dose\w*|"
    r"pills?|symptom\w*|pain|blood|pregnan\w*|health|urgent\w*|race condition|crash\w*|"
    r"fever|rash|infection|ibuprofen|paracetamol|mutual funds?|sip|ppf|elss|ira|401k)\b", re.I)
LIGHT_MAX_WORDS = 30
_OPENER = (r"(?:(?:ok(?:ay)?|cool|nice|great|awesome|perfect|thanks|thank you|thx|wait|hang on|hmm|hey|bro|yeah|yes|"
           r"so|also|now|btw|quick one|that'?s (?:good|great|perfect|fine)|looks good|"
           r"use haiku (?:for )?this(?: one)?)\b[\s,.!:;-]*)*")
_END = r"(?:[\s,]*\b(?:please|pls|plz|thanks|for me)\b)*[\s.!?]*"
_SLOT = r"(?:(?!\b(?:and|also|then|but|plus)\b)[^.?!,;:\n])"   # free words that cannot start a second job
_KEEP = r"(?:headings?|tables?|formatting|layout|links?|lists?)"
_SIDE = r"(?:the )?(?:first|second|left|right|a|b|1|2)(?: one)?"


def _light(body: str) -> re.Pattern:
    return re.compile(_OPENER + r"(?:please |pls )?(?:(?:can|could|would) (?:you|u) )?(?:please )?(?:just )?(?:" + body
                      + r")" + _END, re.I)


_LIGHT_EDIT = _light(      # a small edit of the last answer: follow-ups outside the Code tab only ("it" may be code)
    r"make (?:it|that|this) (?:a (?:bit|little|tad) |slightly |much )?(?:shorter|longer|punchier|crisper|friendlier|"
    r"more (?:casual|formal|polite|concise)|less (?:formal|stiff))|(?:shorten|trim) (?:it|that|this)"
    r"(?: (?:a (?:bit|little)|down|slightly))?")
_LIGHT_ALONE = (           # complete without a new file
    _light(r"bump (?:the )?(?:app )?version(?: number)?(?: to v?\d+(?:\.\d+)*)?(?:,? and (?:add|write) (?:a |the )?"
           r"(?:short )?(?:changelog|release note)s? (?:line|entry)(?: for it)?)?"),
    # something already said in this chat or in memory
    _light(r"(?:what|which)(?:'s)?(?: (?:was|is))?(?: the)? (?:port|url|link|address|path|folder|file ?name|command|"
           r"branch)(?: (?:number|name))?(?: " + _SLOT + r"{1,60}?)? again"),
    # only with "already" or "before": "did you fix it?" alone is a status check that may need testing
    _light(r"(?:did|have) (?:we|i|you) (?=[^?]*\b(?:already|before|earlier)\b)(?:already )?(?:solved?|fix(?:ed)?|do|"
           r"done|tried|try|sort(?:ed)?(?: out)?|decided?|discuss(?:ed)?|cover(?:ed)?|handled?) (?:this|that|it)"
           r"(?: (?:one|problem|issue))?(?: (?:already|before|earlier))?"),
)
_LIGHT_ANY = (             # these may come with the file or screenshot they are about
    _light(r"convert (?:this|the|that|my|these)(?: attached)? (?:pdf|docx?|word (?:doc(?:ument)?|file)|csv|json|yaml|"
           r"html(?: (?:file|page))?|excel(?: (?:file|sheet))?|spreadsheet|text file|markdown(?: file)?|file) "
           r"(?:in)?to (?:markdown|md|csv|json|yaml|pdf|html|plain text|txt|text)(?: (?:file|format))?(?: for me)?"
           r"(?:[,.]? (?:and )?(?:keep|preserve)(?:ing)? (?:the )?" + _KEEP + r"(?:(?:,| and) (?:the )?" + _KEEP + r")*)?"),
    # a quick look-and-size question
    _light(r"(?:see (?:these|the) (?:two )?(?:screenshots?|images?|pics?|options)[,.:]? )?which (?:one |font |colou?r |"
           r"layout |logo |icon )?looks? (?:better|nicer|cleaner)(?:[,:]? " + _SIDE + r" or " + _SIDE + r")?"),
    _light(r"what (?:font(?: size)?|text size|colou?r) should " + _SLOT + r"{1,60}?(?: so (?:that )?it fits (?:in|on) "
           r"(?:one|a single|1) line)?(?:\?+(?: (?:it'?s|it is|currently) [\w ]{0,15})?)?"),
    # a beginner's explanation, only when he asks for it at that level
    _light(r"(?:what(?:'s| is) the difference between " + _SLOT + r"{1,40}? and " + _SLOT + r"{1,40}?|how (?:does|do|is) "
           + _SLOT + r"{1,40}? differ(?:ent)? from " + _SLOT + r"{1,40}?)[?,.]*\s*(?:please )?(?:explain(?: it)? )?"
           r"(?:(?:like|as if) i(?:'m| am|'ve| have)(?: [\w']+){1,8}|in (?:simple|plain|easy) (?:terms|words|english|"
           r"language)|(?:keep it )?(?:short|simple)|simply|short version|eli5)"),
)

# a thank-you or sign-off: nothing in it but these words
_BYE_PHRASES_RE = re.compile(r"\b(?:(?:gonna |going to |i'?ll |i'?m |off to |heading to )(?:go (?:to )?)?(?:sleep|bed)"
                             r"(?: now)?|see (?:you|ya)(?: later)?|for (?:all )?(?:the|your) help|for now)\b", re.I)
_THANKS_RE = re.compile(r"\b(?:thanks|thank you|thank u|thx|thnx|thanx|tysm|ty|bye|good ?night)\b", re.I)
_BYE_WORDS = frozenset(
    "thanks thank you u thx thnx thanx tysm ty bhai gn so very much a lot cool nice great awesome perfect amazing brilliant ok okay that that's "
    "this it it's was is really super helpful useful clear helped made makes sense got all done today tonight bro man "
    "mate yaar buddy bye good night goodnight appreciate appreciated i me walking through explaining for the".split())

# a bare go-ahead, or "the same for the others": the work is the one already on the table
_GO_RE = re.compile(r"(?:(?:ok(?:ay)?|yes|yeah|yep|yup|sure|cool|great|perfect|haan|han|haa|theek hai|thik hai|"
                    r"chalo)\b[\s,.!]*)*(?:go ahead|go for it|do it|proceed|continue|carry on|run it|go on|yes|yeah|"
                    r"yep|ok(?:ay)?|sure|yup|haan|han|theek hai|thik hai|kar do|karo|chalo)"
                    r"(?:[\s,]+(?:please|pls|then))?[\s.!]*", re.I)
_SAME_RE = re.compile(
    r"(?:(?:ok(?:ay)?|yes|yeah|great|perfect|cool|nice|now|and|also|then|so|please|while you(?:'re| are) at it)\b"
    r"[\s,.!]*)*(?:(?:do|apply|make) )?(?:the )?same(?: (?:thing|fix|change|treatment))? (?:for|to|on|in|with) "
    r"(?:all )?(?:the |of the )?(?:other(?: (?:one|ones|two|three))?|others|rest|remaining(?: ones?)?)"
    r"(?:[\s,]+(?:too|as well|please))*[\s.!?]*", re.I)
_THUMBS_RE = re.compile("(?:[\U0001F44D\U0001F44C✅][\U0001F3FB-\U0001F3FF️\\s]*)+")


def _sign_off(text: str) -> bool:
    if not _THANKS_RE.search(text):
        return False
    rest = _BYE_PHRASES_RE.sub(" ", text.lower())
    words = re.findall(r"[a-z']+", rest)
    # any other letter or digit left over (Hindi, a number) means there is more to it than goodbye
    return all(w in _BYE_WORDS for w in words) and not any(c.isalnum() for c in re.sub(r"[a-z']+", "", rest))


def message_class(text: str, context: dict | None) -> str | None:
    """"risk", "light", "carry_on" or None, from this message alone (context: first, surface, attachments,
    pasted_chars). No earlier chat is read."""
    import learning
    import orchestrate
    ctx = context or {}
    t = orchestrate.strip_added(str(text or "")).replace("’", "'").strip()
    if not t:
        return None
    head = t[:4000]
    if (any(r.search(head) for r in _RISK) or (_DISPUTE_RE.search(head) and _RETHINK_RE.search(head))
            or learning.looks_serious_medical(head)
            or any(_SOMETIMES_RE.search(head[max(0, m.start() - 250):m.end() + 250])
                   for m in _LOSS_RE.finditer(head))):
        return "risk"
    first = ctx.get("first") is not False
    if not first and (_GO_RE.fullmatch(t) or _SAME_RE.fullmatch(t) or _THUMBS_RE.fullmatch(t)):
        return "carry_on"
    if (len(t.split()) > LIGHT_MAX_WORDS or ctx.get("pasted_chars") or _NOT_LIGHT_RE.search(t)
            or learning.looks_serious_medical(t) or learning.looks_high_stakes(t) or learning.looks_stuck(t)
            or learning.categorize(t) in ("legal_medical", "finance_valuation")):
        return None
    if any(r.fullmatch(t) for r in _LIGHT_ANY):
        return "light"
    if int(ctx.get("attachments") or 0):
        return None
    if any(r.fullmatch(t) for r in _LIGHT_ALONE) or _sign_off(t):
        return "light"
    if not first and ctx.get("surface") != "code" and _LIGHT_EDIT.fullmatch(t):
        return "light"
    return None


# A model he names for this message ("use sonnet for this", "... Use Opus."): never overridden.
# Only as an instruction that opens a sentence: "should i use sonnet or opus?", "don't use opus", "the opus api"
# and a job about another program ("the summariser should use haiku.") do not count.
_NAMED_RE = re.compile(
    r"(?:^\s*|[.!?;]\s*|\n[^\S\n]*)(?:(?:please|pls|plz|ok(?:ay)?|and|also|but|just|now|then|so|bro|this time|can you|"
    r"could you)\b[\s,]+)*(?:use|switch to|go with|stick with|stay on)\s+(?:claude\s+)?"
    r"(haiku|sonnet|opus)\b(?:\s*\d+(?:\.\d+)*)?(?=\s*(?:$|[.!?,:;)\-]|(?:for|on) (?:this|it|that|now|the rest|"
    r"these|all)\b|this\b|here\b|please\b|pls\b|only\b|instead\b))", re.I)


def named_model(text: str) -> str | None:
    """The model named as an instruction in the message, or None (the last one when several are named)."""
    found = _NAMED_RE.findall(str(text or "").replace("’", "'"))
    return found[-1].lower() if found else None


def _class_pick(kind: str, model: str, effort: str, current) -> tuple[str, str]:
    if kind == "light":
        return "haiku", "low"
    least = "high" if kind == "risk" else "medium"
    if kind == "risk":
        model = "opus"
    elif current and RANK[current] > RANK[model]:
        model = current
    return model, max(effort, least, key=EFFORT_ORDER.index)


# --------------------------------------------------------------------------- the decision

def simple_opener(text: str, req: dict) -> bool:
    """A short, ordinary first message in a normal chat (not Code), with nothing attached: never Opus."""
    import learning
    if (not req.get("first") or req.get("surface") == "code" or req.get("attachments") or req.get("pasted_chars")
            or len(text.split()) > SHORT_OPENER_WORDS or learning.looks_high_stakes(text)):
        return False
    category = learning.categorize(text)
    return category in SHORT_OPENER_KINDS and not learning.looks_big(text, category)


def _first_answer(text: str):
    try:
        import smart_route as sr
        return sr.first_answer(text)
    except Exception:      # the effort below still counts
        return None


def _picked(text: str):
    try:
        import smart_route as sr
        return sr.picked(text)
    except Exception:
        return None


def refine(text: str, req: dict, rules_rec, options: dict, config: dict | None, rag_fn=None,
           sensitive: bool = False, chat_fn=None) -> dict:
    options = {m: dict(v) for m, v in (options or {}).items() if isinstance(v, dict)}
    same = {"rec": rules_rec, "options": options, "router": "rules", "changed": False,
            "info": {"router": "rules", "picker": None}}
    try:
        cfg = settings(config)
        if not cfg.get("enabled"):
            return same
        import orchestrate
        import router_v5 as r5
        raw, text = text, orchestrate.strip_added(text)
        if not text.strip():
            return same
        first = bool(req.get("first"))
        current = req.get("current") if req.get("current") in MODELS else None
        files = int(req.get("attachments") or 0)
        risk = cfg.get("risk") if cfg.get("risk") in r5.RISKS else "balanced"
        followup = (req.get("surface") == "code") and not first
        rules_model = was = rules_rec if rules_rec in MODELS else None
        reason = None
        kind = message_class(text, {"first": first, "surface": req.get("surface"), "attachments": files,
                                    "pasted_chars": req.get("pasted_chars")})
        named = named_model(text)
        simple = not kind and not named and simple_opener(text, req)
        got = None
        read = _picked(text) if first else None      # the 10p or 17p picker's own ratings (picker.py)
        if read and read["model"] != rules_model:
            read = None
        if first and rules_model and not read:
            got = _first_answer(text)
            if (got and not kind and not named and got["model"] == rules_model == "haiku"
                    and got["confidence"] < float(cfg["first_haiku_min"])):
                rules_model = "sonnet"
        if simple and rules_model == "opus":
            rules_model = "sonnet"
        raised = rules_model != was and RANK[rules_model] > RANK[was]
        ans = None
        chat, how = None, cfg.get("code_followups")
        if (followup or req.get("history")) and how == "chat":
            import followup as fu
            chat, reason = (chat_fn or fu.pick)(text, {**req, "raw": raw}, config or {})
            if not chat and reason in ("no_chat", "private_chat"):
                how = "rag"
        followup = followup or bool(chat)      # a claude.ai chat that was read is treated like a Code follow-up from here on
        if followup and how == "rag":
            fn = rag_fn or (lambda t, c, cf: rag_call(t, c, cf or {}, float(cfg["timeout"]), int(cfg["shots"])))
            ans, reason = fn(text, {"first": first, "current": current, "chat_tokens": int(req.get("chat_tokens") or 0),
                                    "attachments": files}, config)
            if ans and ans.get("model") not in MODELS:
                ans, reason = None, "bad_answer"
        ctx = {"first": first, "current": current, "attachments": files, "risk": risk}
        if ans:
            ctx.update(haiku={"model": ans["model"], "effort": ans.get("effort")}, haiku_rag=True)
        if chat:
            ctx["force_model"] = chat["model"]
        if not followup and rules_model:
            ctx["force_model"] = rules_model

        def choose(ctx):
            v = r5.pick(text, ctx)
            if v["mode"] != "none":
                return v
            # the public copy has no weights: the model asked for or read, with the rules' effort and sureness for it
            m = ctx.get("force_model") or (ans or {}).get("model") or rules_model or v["model"]
            o = options.get(m, {})
            return {**v, "model": m, "effort": (ans or {}).get("effort") or o.get("effort") or v["effort"],
                    "conf": o.get("conf") or 0.0, "enough_conf": o.get("conf") or 0.0, "mode": "rag" if ans else "lr"}
        v5 = choose(ctx)
        escalated = False
        if (followup and not chat and rules_model and v5["enough_conf"] < float(cfg["enough_min"])
                and RANK[v5["model"]] < RANK[rules_model]):
            v5 = choose({**ctx, "force_model": rules_model})
            escalated = True
        # the router sees only the short message: "does it work now?" inside a long job is not small talk
        floor = int(cfg.get("followup_floor_tokens") or 0)
        if followup and floor and v5["model"] == "haiku" and int(req.get("chat_tokens") or 0) >= floor:
            v5 = choose({**ctx, "force_model": "sonnet"})
            escalated = True
        if chat:
            v5 = {**v5, "enough_conf": chat["conf"][chat["model"]], "conf": chat["conf"][chat["model"]]}
        label = "chat" if chat else "v5_rag" if v5["mode"] == "rag" else "v5_lr"
        model = v5["model"] if (followup or not rules_model) else rules_model
        effort = (read or {}).get("read_effort") or v5["effort"]
        step = (cfg.get("first_effort") or {}).get(named or model)
        if first and req.get("surface") != "code" and not files and step in EFFORT_ORDER:
            effort = max(effort, step, key=EFFORT_ORDER.index)
        if kind:
            model, effort = _class_pick(kind, model, effort, current)
        if named:   # a named model is never overridden; the effort above still counts
            model = named
        if chat and not kind:   # how often each model really was enough after such an answer
            for m in set(options) & set(chat["conf"]):
                options[m]["conf"] = chat["conf"][m]
        if read and not kind and not named:
            for m, redo in read["chances"].items():
                options[m] = {**options.get(m, {}), "conf": round(min(0.98, max(0.02, 1 - redo / 100)), 3)}
            if req.get("surface") != "code" and model != "haiku":
                # passed over: the reader rated Haiku thinking hard, so its number sits at high and never looks enough
                options["haiku"].update(effort="high", conf=min(options["haiku"]["conf"], CLASS_CONF - 0.01))
        cur = options.get(model, {})
        options[model] = {**cur, "effort": effort, **({"conf": min(0.98, chat["conf"][model] if chat else v5["enough_conf"])} if followup else {})}   # right or stronger
        if raised:   # the stronger model is at least as sure as the one it replaces
            options[model]["conf"] = max(cur.get("conf") or 0, options.get(was, {}).get("conf") or 0)
        if kind:   # never lean: a recall or a go-ahead answered without the chat would be answered blind
            options[model].update(conf=max(cur.get("conf") or 0, CLASS_CONF), lean=False)
        if simple and model == "sonnet":
            options[model]["conf"] = SHORT_OPENER_CONF
            if read and "opus" in options:      # the stronger model is never shown as less sure
                options["opus"]["conf"] = max(options["opus"].get("conf") or 0, SHORT_OPENER_CONF)
        info = {"router": label, "model_from": "v5" if followup else "rules", "v5_model": v5["model"], "rec": model,
                "effort": effort, "enough_conf": v5["enough_conf"], "conf": v5["conf"], "escalated": escalated,
                "rules": rules_rec, "reason": reason, "risk": risk, "stage": chat and chat["stage"], "class": kind, "named": named,
                "raised": was if raised else None,
                # a class pick, a named model, a raised first message, or the long-chat floor on a pick that is not Haiku: the grid keeps it
                "simple": simple,
                # a picker is named only when it really answered: the 10p or 17p reader, or 7p's Haiku on a first message
                "picker": read["picker"] if read else "7p" if got else None,
                **({"read": {k: read.get(k) for k in ("picker", "m", "asked", "opus", "chances", "haiku_chances", "usd", "seconds",
                                                      "kept", "haiku_s", "opus_s")}} if read else {}),
                "floored": bool(read or kind or named or raised or (simple and model == "sonnet") or (followup and floor and model != "haiku"
                                                  and int(req.get("chat_tokens") or 0) >= floor))}
        return {"rec": model, "options": options, "router": "haiku" if rules_model != was else label,      # raised by Haiku's own answers
                "changed": bool((was or named) and model != was), "info": info}
    except Exception:
        return same


def log_route(task, surface: str, first: bool, info: dict, data_dir) -> None:
    """One row per routed message in data/v5_routes.jsonl (no message text), so savings can be measured later."""
    try:
        d = Path(data_dir)
        d.mkdir(parents=True, exist_ok=True)
        row = {"ts": time.time(), "task": task, "surface": surface, "first": bool(first), **info}
        with open(d / "v5_routes.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + chr(10))
    except OSError:
        pass
