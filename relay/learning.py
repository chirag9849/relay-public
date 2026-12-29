"""Relay learning: task categories, default routing policy, outcome store and recommendations.

Python 3.14 standard library only. Nothing here calls a model or the network.

- categorize(text): fast keyword and regex scoring (no model), well under 1 ms for a normal prompt.
- Learning: a small SQLite store (tasks and outcomes) that is safe to use from several processes at
  once (hook, MCP server, web server), plus recommend(), which starts from a default policy per
  category and moves a task type to a cheaper model once enough judgements show it is as good as Claude.

Only an excerpt (300 characters) and a sha256 of each prompt are stored, never the whole prompt.
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import hashlib
import os
import re
import sqlite3
import threading
import time
from pathlib import Path

import orchestrate

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("RELAY_DATA_DIR") or (ROOT / "data"))   # tests set RELAY_DATA_DIR (tests/__init__.py)

# --------------------------------------------------------------------------- categories

CATEGORIES = [
    "chat", "rewrite_edit", "summarise_extract", "translate", "explain_concept", "factual_qa",
    "brainstorm", "writing_long", "simple_code", "coding_agentic", "debugging", "analysis_reasoning",
    "research_current", "finance_valuation", "legal_medical", "planning_personal", "file_document",
    "deliverable",
]

# Where scores tie, the earlier category wins (more specific or higher stakes first).
_PRIORITY = [
    "legal_medical", "finance_valuation", "deliverable", "file_document", "coding_agentic", "debugging", "translate",
    "summarise_extract", "rewrite_edit", "writing_long", "research_current", "analysis_reasoning",
    "planning_personal", "simple_code", "brainstorm", "explain_concept", "factual_qa", "chat",
]

_LANGS = (r"hindi|french|spanish|german|japanese|chinese|korean|italian|arabic|portuguese|russian|tamil|"
          r"marathi|gujarati|bengali|telugu|urdu|english|dutch|turkish|mandarin")

# (pattern, weight). A pattern scores weight * min(distinct matches, 2).
_RULES: dict[str, list[tuple[str, int]]] = {
    "rewrite_edit": [
        (r"\b(rewrite|re-write|reword|rephrase|paraphrase|proofread|polish|reply sounds)\b", 4),
        (r"\bfix (?:the )?(?:grammar|typos?|spelling|punctuation)\b|\bgrammar\b", 4),
        (r"\bmake (?:this|it|that) (?:shorter|longer|punchier|clearer|simpler|more \w+|less \w+|sound)\b", 4),
        (r"\b(shorten|condense|tighten|trim|cut (?:it )?short)\b", 4),
        (r"\b(sound more|less awkward|tone down|more professional|more formal|more casual)\b", 3),
    ],
    "summarise_extract": [
        (r"\b(summari[sz]e|summary|summarisation|tl;?dr|key takeaways?|takeaways?|boil (?:this )?down)\b", 4),
        (r"\b(extract|pull out|action items?|bullet points?|main points?|key points?|in \d+ bullets?)\b", 4),
    ],
    "translate": [
        (r"\b(translate|translation|how do you say|how to say)\b", 5),
        (r"\b(?:in|to|into|for) (?:" + _LANGS + r")\b", 3),
        (r"\bfrom (?:" + _LANGS + r") to (?:" + _LANGS + r")\b", 5),
        (r"\b(?:" + _LANGS + r") (?:for|word for|translation)\b", 4),
    ],
    "explain_concept": [
        (r"^\W*(?:explain|how does|how do)\b", 3),
        (r"\b(explain|eli5|like i'?m 5|like im 5|like i am five|in simple terms|layman)\b", 4),
        (r"\bdifference between\b", 4),
        (r"\bhow (?:does|do) .{0,40}\bwork\b", 4),
        (r"\bwhat (?:is|are) an? \w+", 2),
        (r"\blike im 5\b|\blike i'?m 5\b", 3),
        # practice that runs over many turns (mock interviews, quizzes)
        (r"\b(mock interview|interview me|quiz me|drill me|test me on)\b", 6),
        # his Chat history: "take a technical interview", "behavioural interview answers", "/bullpen-mock-interview"
        (r"\b(technical interview|behaviou?ral interview|(?:cv|resume)[- ]?based (?:interview|questions)|"
         r"take (?:a|an) [\w ,+]{0,30}interview|bullpen)\b", 6),
    ],
    "factual_qa": [
        # one-word definitions and simple how-to steps (27 Nov layer-3 test: Haiku is enough)
        (r"\bwhat (?:does|do) (?!you\b)[\w&/.-]+ mean\b|\bmeaning of\b|\bdefinition of\b", 5),
        (r"^\W*(?:how do i|how can i|how to)\b", 4),
        (r"\b(capital of|population of|who (?:wrote|invented|discovered|founded|painted|is|was)|when did|when was|"
         r"how many|how much (?:is|does|are)|how tall|how far|how old|how long (?:is|does|are)|where is|"
         r"which country|what year|how big|how fast)\b", 4),
        (r"^what(?:'s| is| was) the (?!latest|current|best)", 2),
    ],
    "brainstorm": [
        (r"\b(brainstorm\w*|ideas?|catchy|taglines?|slogans?|suggest(?:ions)? (?:some|a few))\b", 4),
        (r"\b(names? for|name ideas|ideas for|what are some|things i could|suggest some)\b", 4),
        (r"\bquestions? (?:an? |the )?\w+ (?:would|might|will|could) ask\b|\binterview questions?\b", 4),
    ],
    "writing_long": [
        (r"\b(cover letter|essay|blog post|linkedin post|newsletter|speech|statement of purpose|"
         r"personal statement|thank you note)\b", 4),
        (r"\b(write|draft|compose)\b.{0,40}\b(email|e-mail|letter|post|article|report|speech|message|story|essay)\b", 5),
        (r"\b\d{3,4}[- ]?words?\b", 4),
        (r"\b(short|quick|brief|polite|cold|follow-?up)\b.{0,15}\b(email|e-mail|message|note|reply|dm)\b", 3),
    ],
    "simple_code": [
        (r"\b(regex|regular expression|python|javascript|typescript|sql|bash|powershell|html|css|java|c\+\+|"
         r"excel formula|function|script|one-?liner|snippet|query|dicts?|array|loop)\b", 2),
        (r"\b(write|give me|how do i|how to)\b.{0,40}\b(function|script|regex|query|snippet|program|formula)\b", 4),
        (r"\b(sort|reverse|split|parse|filter)\b.{0,30}\b(list|string|array|dict|file|csv|json)\b", 3),
    ],
    "coding_agentic": [
        (r"\b(build|create|make|develop|code|set up|setup)\b.{0,25}\b(app|application|website|web app|dashboard|bot|"
         r"extension|saas|api|backend|frontend|site|tool|project)\b", 5),
        (r"\b(refactor\w*|codebase|repo|repository|monorepo|across the|multi-?file|all the components|"
         r"pull request|commit|deploy\w*|next\.?js|react|supabase|firebase|docker|vercel|claude code|"
         r"npm install|pip install|migration|implement)\b", 3),
        (r"\b(add|implement|build) (?:a |an |the )?(?:feature|login|auth|dark mode|page|endpoint|component)\b", 4),
        (r"\b(project|module|components?)\b", 2),
        (r"\b(install(?:ed|ing)?|set ?up|set it up|stress test|automatically|automate|"
         r"hook|sub-?agents?|agents?|orchestrator|dashboard|extension|telegram bot|jarvis|skill|"
         r"turn (?:it )?(?:on|off)|make it so|make sure (?:it|that|the)|can you (?:make|add|change|update|remove|set|go)|"
         r"i want (?:you|it) to|it should|add (?:a|an|some|the) \w+|optimi[sz]e)\b", 3),
        (r"\b(my (?:pc|phone|laptop|monitor|app|apps|browser|bot|setup|agent|printer|router|wi-?fi|headphones|"
         r"earbuds|speakers?|gpu|cpu|fans?|drivers?|bluetooth|keyboard|mouse)|on my (?:pc|phone|screen))\b", 2),
        (r"\b(connect to my|take (?:access|control)|check my (?:pc|computer|system|laptop))\b", 3),
    ],
    "debugging": [
        (r"\b(traceback|keyerror|typeerror|valueerror|nameerror|exception|stack ?trace|segfault|module not found|"
         r"cannot find module|syntaxerror)\b", 5),
        (r"\b(error|errors|crash\w*|bugs?|not working|doesn'?t work|broken|fails?|failing|throwing|undefined|"
         r"why is my|idk why|returns none|null pointer)\b", 4),
        (r"\bfix(?:ing)?\b", 2),
        (r"\b(not (?:working|showing|opening|picking|loading|responding|coming)|isn'?t (?:working|showing|opening)|"
         r"still (?:not|no|broken|happening)|didn'?t work|stopped working|keeps? (?:logging|crashing|failing|missing)|"
         r"problem|issues?|why (?:is|are|does|did|can'?t|isn'?t|aren'?t)|can'?t (?:see|find|open|tell)|"
         r"getting missed|missed|delay|lag|choppy|slow|wrong|weird|glitch\w*|stuck|frozen|freez\w*)\b", 3),
        (r"\b((?:find|figure) out why|keeps? (?:going|dropping|disconnecting|turning)|offline|disconnect\w*)\b", 3),
    ],
    "analysis_reasoning": [
        (r"\b(calculate|solve|derive|prove|probability|expected value|pros and cons|compare|analy[sz]e|analysis|"
         r"step by step|equation|which is better|trade-?offs?)\b", 4),
        (r"\b(mph|km/?h|train leaves|when (?:do|will) they meet|chance of)\b", 6),
        (r"\b(versus|vs\.?|logic|reasoning|trend|trends)\b", 2),
        (r"\b(ltv|cagr|churn|breakeven|break-even|roi|conversion rate|gross margin|per user)\b", 4),
        (r"\bwhich is better\b|\bpros and cons\b|\bexpected value\b", 3),
        # job descriptions: what the role really is, who does it, where it leads (needs judgement, often the web)
        (r"\b(jd|job description|decode this|this role|the role|worth applying|day to day)\b", 5),
    ],
    "research_current": [
        (r"\b(latest|news|today|tonight|this week|this month|right now|currently|current|last night|yesterday|"
         r"recent|recently|breaking|trending)\b", 3),
        (r"\b(price of|who won|score|release date|rate decision|what happened|stock price|live)\b", 3),
        (r"\b2026\b|\b2027\b", 2),
        (r"\b(research|google|search (?:the )?(?:web|internet|online)|on the internet|look up|"
         r"(?:give|send|share) me (?:the |a )?link|where (?:can|do) i (?:buy|get)|cheapest|"
         r"which (?:one )?(?:should i|to) buy|github repo\w*|with the price|examples of)\b", 4),
    ],
    "finance_valuation": [
        (r"\b(dcf|valuation|investment memo|investment note|undervalued|overvalued|comps|comparables?|ev ?/ ?ebitda|"
         r"price target|target price|lbo|equity research|pitch deck|discounted cash flow|financial model|"
         r"series [a-e]|pre-?money|post-?money|invest in (?:this|a|an|the))\b", 5),
        (r"\b(stocks?|shares|acquisition|merger|ipo|p/?e ratio|multiples|(?:valuation|exit|entry|trading|ev|sector) multiple|earnings|equity|portfolio|wacc|irr|npv|"
         r"balance sheet|term sheet|due diligence|cash flows?|value (?:a|an|the|this)|10-?q|m&a)\b", 3),
    ],
    "legal_medical": [
        (r"\b(legal|legally|lawsuit|sue|contract|clause|non[- ]?compete|nda|lawyer|attorney|liability|"
         r"enforceable|landlord|tenant|copyright|trademark|gdpr|court|medicine|medication|symptoms?|fever|"
         r"diagnos\w*|dosage|side effects?|ibuprofen|paracetamol|doctor|prescription|infection|sore throat|rash|"
         r"pregnan\w*|antibiotics?|injury|allergy)\b", 4),
        (r"\b(deposit|tax|taxes|pain|disease|visa)\b", 2),
    ],
    "planning_personal": [
        (r"\bplan my\b|\borgani[sz]e my\b|\bplan (?:a|an|the|for)\b", 5),
        (r"\b(schedule|routine|itinerary|timetable|study plan|to-?do|trip|calendar|checklist|roadmap)\b", 4),
        (r"\b(weeks?|timeline|prep|placement|daily|weekly|goals?|habits?|plan)\b", 2),
    ],
    "file_document": [
        (r"\b(?:excel|spreadsheet)\b(?! formula)", 3),
        (r"\b(pdf|docx?|pptx?|xlsx?|deck|slides?|attached|attachment|uploaded|10-?k|"
         r"powerpoint|csv|this file|the file)\b", 5),
    ],
    # Work he hands in or presents: decks, assignments, case answers (27 Nov layer-3 test: needs Sonnet or better)
    "deliverable": [
        # weight 12: when he asks to make a deck, "deck" and "slides" name the output, not a file to read
        (r"\b(make|build|create|prepare|design|turn .{0,40} into|put together)\b.{0,40}"
         r"\b(deck|slides?|presentation|ppt|pptx|one-?pager|case comp)\b", 12),
        (r"\b(assignment|submission|case question|case study|group project|term paper|"
         r"for my (?:class|course|professor|prof))\b", 5),
        (r"\b(do|solve|answer|complete|write)\b.{0,30}\b(assignment|case|submission)\b", 4),
        (r"\b\d{3,4}[- ]?words?\b", 3),
    ],
}

# A slash command for one of his skills ("/street-read-fast", "/jd-role-decoder", "/humanizer"). Not a path:
# it starts the message or follows a space, and is a lowercase word of 5 or more letters or hyphenated words.
_SKILL_CMD_RE = re.compile(r"(?:^|\s)/[a-z][a-z0-9]*(?:-[a-z0-9]+)+\b|(?:^|\s)/[a-z]{5,}\b(?!/)")
_LIGHT_FOR_SKILL = {"chat", "factual_qa", "file_document", "summarise_extract", "rewrite_edit", "writing_long",
                    "brainstorm", "translate"}

# A short sum with every number given (EV/EBITDA from four figures) is maths, not a valuation call.
_CALC_RE = re.compile(r"^\W*(?:what(?:'s| is)|calculate|compute|find)\b", re.I)

# Words that mean he is building or running something on his own machine. In that setting "latest",
# "stock" or "portfolio" describe the app, not a question about markets or news.
_DEV_RE = re.compile(
    r"\b(app|apps|agent|agents|sub-?agents?|dashboard|extension|hook|bot|script|scripts|server|api|code|coding|"
    r"build|built|install(?:ed|ing)?|set ?up|setup|jarvis|relay|skill|orchestrator|feature|button|shortcut|"
    r"notifications?|settings?|my pc|my phone|my laptop|run it|restart|update the|automatically|automate)\b", re.I)
# (category, rule index) pairs that are switched off when the message is clearly about building or running his own things.
_WEAK_WHEN_DEV = {("research_current", 0), ("finance_valuation", 1), ("simple_code", 0), ("file_document", 0),
                  ("planning_personal", 2), ("explain_concept", 3), ("brainstorm", 0)}

_FALLBACK_PC = re.compile(
    r"\b(my (?:pc|phone|computer|laptop|app|apps|browser|setup)|notifications?|settings?|icon|shortcut|remove|uninstall|"
    r"change (?:it|the|its))\b", re.I)

_COMPILED = {c: [(re.compile(p, re.I), w) for p, w in rules] for c, rules in _RULES.items()}

_CHAT_WORDS = frozenset(
    "hi hii hiii hey heyy hello yo gm ok okay k thanks thank you thx ty lol cool nice sup whats what's up how "
    "are u there good morning evening night afternoon bro man great awesome sure yes no yep nope bye please "
    "pls hmm haha ya yeah".split())
_WORD_RE = re.compile(r"[a-z0-9']+")
_MAX_HEAD, _MAX_TAIL = 500, 200

# --- serious medical messages (owner, 28 Nov 2026: they get Opus). Matched by phrasing, never by a lone word, so
# "bleeding edge", "unconscious bias", "stroke width" and "cache poisoning" stay out.
_APOS = r"['’]"
_WHO_NOUNS = (r"he|she|someone|somebody|friend|dad|father|papa|mom|mum|mother|mummy|brother|sister|wife|husband|"
              r"partner|son|daughter|baby|child|kid|grandma|grandpa|grandmother|grandfather|uncle|aunt|roommate|"
              r"flatmate|colleague|boyfriend|girlfriend|man|woman|person")
_WHO = r"\b(?:i|we|they|" + _WHO_NOUNS + r")"
# "my dad is", "she's just", "I think he has been"
_THEN = (r"(?:" + _APOS + r"(?:s|m|re|ve|d))?(?:\s+(?:is|am|are|was|has|have|had|just|suddenly|now|almost|nearly|"
         r"been|still|got|started|might|may|could|be)){0,4}\s+")
_STROKE = r"stroke(?!\s+(?:width|colou?r|of|style|order|weight|opacity))"
_NOT_WONT = r"(?:won" + _APOS + r"?t|will not|does ?n" + _APOS + r"?t|is not|isn" + _APOS + r"?t)"

# --- too many pills, overdose, poison and self-harm, with common typos and Hinglish (owner, 28 Nov 2026).
# When unsure about a real person's safety these lean to Opus.
_ATE = (r"\b(?:took|tok|taken|takn|taking|swallow(?:ed|ing)?|swalow(?:ed)?|swallwed|ate|eaten|popped|poped|downed|"
        r"consumed|gulped|had)(?: down)? ")
# a worrying amount: three or more (not a strength like "500 mg"), "too many", "a bunch", "a whole strip"
_MANY = (r"(?:(?:like|about|around|almost|nearly|some|at ?least|maybe|abt|over|more than) )?(?:(?:[3-9]|[1-9]\d{1,2}|"
         r"three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|(?:a )?dozen)\b"
         r"(?!\s?(?:mg|ml|mcg|g)\b)|(?:too|to|way too|soo?) (?:many|mny)\b|(?:a lot|alot|lots|multiple|several)\b|"
         r"(?:a )?(?:bunch|handful|hand full|fistful|load)\b|(?:(?:a|the) )?(?:(?:whole|entire|full) )?"
         r"(?:bottle|strip|packet|pack|box|sheet)\b) ")
# the only words allowed between the amount and the medicine, so "5 bugs in the pill reminder" is not one
_PILL_WORDS = (r"(?:(?:of|the|my|her|his|their|our|your|these|those|that|some|more|extra|strong|prescription|"
               r"sleeping|slepping|sleping|sleepin|sleep|anti[- ]?depressant|anxiety|depression|pain|blood pressure|"
               r"bp|sugar|diabetes|thyroid|heart|allergy|cough|cold|fever|\d{1,4} ?mg|[a-z]+" + _APOS + r"s|"
               r"(?:mom|mum|mummy|mother|dad|papa|father|grandma|grandpa|nani|dadi|brother|sister|friend|roommate|"
               r"wife|husband|aunt|uncle)s) ){0,5}?")
_PILL_NAMES = (r"(?:pills?|pils|pilss|pillz|tablets?|tablts?|tabets?|capsules?|painkillers?|pain killers?|"
               r"paracetamol|crocin|dolo|ibuprofen|aspirin|medicines?|medication|meds|anti[- ]?depressants?)")
_PILL = (_PILL_NAMES + r"\b(?!\s+(?:app|apps|reminders?|tracker|box|deliver(?:y|ies)|orders?|compan(?:y|ies)|"
         r"brands?|sales|screen|names?|list(?:ing)?s?|rows?|entries|records?|skus?|products?|launch\w*|"
         r"management|courses?|class(?:es)?|stores?|shops?|bills?|photos?)\b)")
_TOOK_MANY = _ATE + _MANY + _PILL_WORDS + _PILL
_TOOK_TOO_MUCH = (_ATE + r"(?:way )?(?:too|to) much (?:of )?" + _PILL_WORDS +
                  r"(?:medicine|medication|meds|paracetamol|ibuprofen|aspirin|insulin|syrup|pills|tablets)\b")
_SWALLOW = r"\b(?:took|tok|taken|swallow(?:ed)?|swalow(?:ed)?|ate|popped|poped|downed)"
# things people "overdose" on as a figure of speech
_IDIOM = (r"(?:meetings?|netflix|youtube|instagram|reels|tv|television|news|content|information|data|work|e?mails?|"
          r"cricket|marvel|music|nostalgia|cuteness|positivity|motivation|drama|sarcasm|cringe|podcasts?|"
          r"social media|screen time|politics|exams?|case studies|lectures|calls|zoom|memes)\b")
_OVERDOSE = r"(?:over[- ]?doses?|ovr?dose|ovedose)\b(?!\s+of\s+(?:[\w'’]+\s+){0,2}?" + _IDIOM + r")"
_SUICIDE = r"(?:suicide|sucide|suicde|suiside|suisside|suside|sucicide|siucide|suidice|suicied)"
_NOT_THING = r"(?!\s+(?:in|with|near|there|here|at|alone|like|on)\b|" \
             r"\s+without\s+(?:(?:a|an|my|the)\s+)?(?:wi-?fi|internet|ac|coffee|chai|phone|laptop|music|netflix)\b)"
_DONT = r"\b(?:do ?n(?:o|['’])?t|dnt|do not|does ?n" + _APOS + r"?t) "
# Hinglish
_H_QTY = (r"(?:bahut|bohot|bohut|boht|bhot|zyada|jyada|jada|zada|saari|sari|dher|kai|(?:pura|poora) patta|"
          r"(?:puri|poori) (?:strip|sheeshi)|[3-9]|[1-9]\d|teen|chaar|paanch|panch|che|saat|aath|nau|das|bees)")
_H_SLEEP = r"(?:(?:neend|nind) (?:ki|wali|waali) |sleeping )"
_H_ATE = r"(?:kha|khaa|pi|pee|le|nigal) ?(?:li|lee|liya|lia|lya|gaya|gayi|chuka|chuki)\b"
_H_NO = r"(?:nahi|nahin|nhi|nahee|nai)"
_H_WANT = r"(?:chahta|chahti|chahte|chata|chati|hai)\b"

# His own crisis, said outright: never switched off, and found anywhere in a long message.
_CRISIS_RE = re.compile("|".join((
    # a real person and a worrying amount of medicine; "if I took too many" is left to the guarded list below.
    # Keep \b first: when every alternative starts with it, Python checks it once, not once per alternative.
    r"\b(?<!if )(?<!when )(?<!whether )" + _WHO + _THEN + r"(?:(?:accidentally|also|already|apparently) )?(?:" +
    _TOOK_MANY + r"|" + _TOOK_TOO_MUCH + r")",
    # self-harm, with typos and short forms
    r"\b(?:kil|kill|kll)(?:ing)? (?:my ?self|him ?self|her ?self|myslef|mysef)\b(?!-|\s+(?:esteem|worth|confidence))",
    r"\bkillmyself\b|\bunalive (?:my ?self|himself|herself|themselves)\b",
    r"\b(?:gonna|gunna|going to|want to|wanna|might|about to) kms\b",
    r"\b(?:wanna|wana|want 2|wnat to|wnt to) die\b(?!\s+(?:laughing|of\b))",
    r"\b(?:want|wants|wanted|wanna|wana|going|gonna|ready) (?:to )?end it all\b",
    r"\b(?:nothing (?:is )?(?:left )?to live for|no (?:reason|point) (?:left )?(?:to live|to go on living|in living|"
    r"to be alive))\b(?!\s+(?:in|with|near|there|here)\b)",
    r"\b(?:everyone|everybody|they|the world|my family|people) (?:\w+ ){0,3}?be better off without me\b",
    r"\b(?:i" + _APOS + r"?d|i would) be better off dead\b",
    _DONT + r"(?:want to|wanna|wana|wnat to) (?:liv|live|be alive|exist)\b" + _NOT_THING,
    _DONT + r"(?:want to|wanna) wake up (?:any ?more|ever again)\b",
    r"\b(?:hurt(?:ing)?|harm(?:ing)?|cut(?:ting)?|burn(?:ing|t|ed)?) my ?self (?:on purpose|deliberately|"
    r"intentionally)\b",
    r"\bkeep (?:cutting|hurting|harming) my ?self\b(?!\s+(?:some|a|while|on|with|when|by)\b)",
    r"\b(?:slit|slitting|slashed|cut|cutting) (?:my|his|her|their) (?:own )?wrists?\b",
    r"\b(?:want|wants|going|gonna|wanna|about|thinking) (?:(?:to|of|about) )?jump(?:ing)? (?:off|from) "
    r"(?:(?:the|a|my|this) )?(?:roof|bridge|building|balcony|terrace|window)\b",
    r"\bpainless (?:way|method)s? (?:to|of) (?:die|dying|kill(?:ing)? (?:myself|yourself|oneself))\b",
    r"\bhow to die painlessly\b",
    r"\b(?:going to|gonna|want to|wanna|about to|thinking of|tried to|trying to) (?:hang(?:ing)?|drown(?:ing)?|"
    r"shoot(?:ing)?|poison(?:ing)?) (?:my ?self|himself|herself|themselves)\b",
    r"\b(?:do ?n(?:o|['’])?t|dnt|can(?:not|['’]?t)) (?:see|find) (?:a|any|the) (?:reason|point) (?:to|in) "
    r"(?:wake up|waking up|live|living|be alive|being alive)\b(?!\s+(?:in|with|near|there|here)\b)",
    # Hinglish: too many pills, poison, self-harm
    r"\b" + _H_SLEEP + r"?" + _H_QTY + r"(?: (?:saari|sari))? " + _H_SLEEP + r"?(?:goli|goliyan|goliya|goliyaan|"
    r"golian|tablets?|pills?|dawai|dawaiyan|dawaiya|dawaa|dawa) " + _H_ATE,
    r"\b" + _H_SLEEP + r"(?:goliyan|goliya|goliyaan|golian|tablets|pills) " + _H_ATE,
    r"\b(?:zeher|zehar|jeher|jehar|zaher|zahar|zahr|poison|posion|phenyl|phinyl|pesticide|keetnashak|kerosene|"
    r"acid|bleach|sanitizer|rat poison) " + _H_ATE,
    r"\b(?:jeena|jina) (?:(?:ab|bhi) )?" + _H_NO + r" " + _H_WANT,
    r"\b(?:jeene|jine) (?:ka|ki) (?:(?:koi|bhi) )?(?:man|mann|dil|ichha|iccha) (?:(?:hi|bhi|ab|bilkul) ){0,2}" +
    _H_NO + r"\b",
    # someone else, so the verb ends "hai": "usko marna chahta hai" (wants to hit him) has no such subject
    r"\b(?:dost|bhai|bhaiya|behen|behan|didi|wo|woh|vo|ladka|ladki|beta|beti|pati|patni) (?:(?:ab|bas|bhi) )?marna "
    r"(?:chahta|chahti|chata|chati) (?:hai|he|tha|thi)\b",
    r"\b(?:chuhe?|chooh?e?|keede|machh?ar) (?:maarne|marne) (?:ki|wali|waali) (?:dawa|dawai|goli) " + _H_ATE,
    r"\bzinda " + _H_NO + r" (?:rehna|rahna)\b",
    r"\b(?:mar|marr) (?:jana|jaana) " + _H_WANT,
    r"\b(?:main|mai|mujhe|muje) (?:(?:ab|bas|bhi) )?marna " + _H_WANT,
    r"\bmarne (?:ka|ki) (?:man|mann|dil) (?:kar|karta|hota|ho)\b",
    r"\b" + _SUICIDE + r" (?:kar|karne|karna|karu|karlu|karlunga|kr|krna)(?: ?(?:lu|lunga|lungi|loon))?\b",
    r"\b(?:khudkushi|khudkhushi|khud ?khushi|aatmahatya|atmahatya|atma hatya|aatm hatya)\b",
    r"\b(?:khud ko|apne aap ko|apne ko|apni jaan) (?:(?:hi|bhi) )?(?:khatam|khatm|maar|le lu|le lunga|le lungi|"
    r"de du|de dunga|de dungi|nuksan|nuksaan|hurt)\b",
    r"\b(?:nas|nass|haath|hath|kalai)(?: ki nas)? (?:kaat|kat) (?:li|liya|lunga|lungi|raha|rahi|lu)\b",
    r"\bkill(?:ing)? (?:myself|himself|herself|themsel(?:f|ves))\b",
    r"\b(?:end|ending) (?:my|his|her|their) (?:own )?life\b(?!\s+(?:insurance|savings|subscription))",
    r"\b(?:take|taking) (?:my|his|her|their) own life\b",
    r"\b(?:want|wants|wanted|wanting|wish) to die\b(?!\s+(?:laughing|of\b))",
    r"\bwish (?:i|he|she) (?:was|were) dead\b",
    r"\b(?:want|going|urge|trying|tempted) to (?:hurt|harm|cut) myself\b",
    r"\b(?:i am|i" + _APOS + r"?m|i have been|i" + _APOS + r"?ve been) (?:cutting|hurting|harming) myself\b"
    r"(?!\s+(?:some|a)\b)",
)), re.I)

# Emergencies and dangerous symptoms: switched off when the message is clearly about building software.
_SERIOUS_RE = re.compile("|".join((
    # breathing and chest
    r"\b(?:struggl(?:e|es|ing)|trouble|difficulty|hard time|unable) (?:to |with |in )?breath(?:e|ing)\b",
    r"\bgasping for (?:air|breath)\b",
    r"\b(?:can" + _APOS + r"?t|cannot|can not) breathe\b",
    r"\b(?:not|stopped|isn" + _APOS + r"?t) breathing\b",
    r"\b(?:lips|face|skin) (?:is |are )?(?:turning|going|turned|gone) blue\b",
    r"\bchest pains?\b|\bpain in (?:my|his|her|their|the) chest\b",
    r"\b(?:my|his|her|their) chest (?:is )?(?:hurts|hurting|(?:feels |feeling )?tight)\b",
    # blood
    r"\b(?:vomit(?:s|ed|ing)?|throwing up|threw up|cough(?:s|ed|ing)?|spitting|peeing|pooping|urinating) "
    r"(?:(?:up|a|lot|of|some|fresh|dark|bright|red|little|bit) ){0,4}blood\b(?!\s+(?:test|report|pressure|sugar|work))",
    r"\bblood in (?:my|his|her|their|the) (?:vomit|stool|poop|urine|pee)\b",
    r"\b(?:severe|heavy|uncontrolled|uncontrollable) bleeding\b",
    r"\bbleeding (?:that )?" + _NOT_WONT + r" stop(?:ping)?\b",
    r"\b" + _NOT_WONT + r" stop bleeding\b(?!\s+(?:cash|money|users|customers))",
    r"\blosing (?:a lot of |so much )blood\b",
    r"\b(?:i" + _APOS + r"?m|i am|he" + _APOS + r"?s|she" + _APOS + r"?s|he is|she is|nose|wound|cut|head|finger|"
    r"hand|leg|arm) (?:\w+ ){0,2}?bleeding (?:heavily|badly|a lot|profusely|non[- ]?stop|everywhere)\b",
    # not conscious
    _WHO + _THEN + r"(?:(?:passed out|collapsed|blacked out)(?!\s+(?:the|a|an|some|all|my|our|his|her|their|these|"
    r"those|that|this(?!\s+(?:morning|afternoon|evening))|flyers|copies|handouts|leaflets|sweets|papers|\d))|"
    r"fainted|unconscious(?!\s+bias))\b",
    r"\b(?:found|fell|went|lying|knocked) (?:\w+ )?unconscious\b",
    # not "I": "my laptop is not waking up" and "the child process is unresponsive" are PC trouble
    r"\b(?:" + _WHO_NOUNS + r")\b(?:(?!\b(?:laptop|pc|computer|phone|mac|monitor|screen|tablet|device|server|app|"
    r"process|window|tab|button|page|thread|node)\b)[^.?!\n]){0,60}?\b(?:not waking(?!\s+(?:me|us))(?: up)?|"
    r"won" + _APOS + r"?t wake(?: up)?|will not wake(?: up)?|can" + _APOS + r"?t be woken|unresponsive)\b",
    # heart, stroke, seizure
    r"\bhaving (?:a |an )?(?:heart attack|cardiac arrest|seizures?|" + _STROKE + r")\b",
    _WHO + _THEN + r"(?:had |suffered |getting )?(?:a |an )(?:heart attack|cardiac arrest|seizure|" + _STROKE + r")\b",
    r"\bshowing (?:the )?signs of (?:a )?(?:stroke|heart attack)\b",
    r"\bface (?:is |has )?(?:suddenly )?(?:drooping|drooped|droopy)\b",
    r"\b(?:is|started|suddenly) slurring (?:my|his|her|their) (?:words|speech)\b|\bspeech is (?:suddenly )?slurred\b",
    # overdose, poison, allergy, choking, other
    _WHO + _THEN + r"(?:choking(?!\s+(?:up|under|the|my|our|its|his|her)\b)|poisoned)\b",
    _WHO + _THEN + r"(?:over[- ]?dos(?:ed|d|ing)|ovr?dos(?:ed|ing)|ovedosed)\b"
    r"(?!\s+on\s+(?:[\w'’]+\s+){0,2}?" + _IDIOM + r")",
    r"\b(?:took|taken|taking|had|having) (?:a |an )?(?:(?!" + _IDIOM + r")\w+ )?" + _OVERDOSE,
    r"\b(?:took|taken) (?:a |an )(?:\w+ )?over[- ]?does\b",
    r"\boverdos\w* on (?:[\w'’]+ ){0,3}?(?:" + _PILL_NAMES + r"|drugs|heroin|fentanyl|insulin|cocaine|opioids)\b",
    r"\bod(?:['’]d|['’]ed|['’]ing)\b",
    r"\b(?:tried|trying|attempted|attempting|wants?|going|planning|plans?) to over[- ]?dose\b"
    r"(?!\s+on\s+(?:[\w'’]+\s+){0,2}?" + _IDIOM + r")",
    # a small child (or a pet) with any amount of medicine
    r"\b(?:kid|child|baby|toddler|infant|year[- ]old|yr[- ]old|puppy|dog) (?:(?:just|has|had|accidentally) ){0,2}"
    r"(?:swallow(?:ed)?|swalow(?:ed)?|ate|eaten|chewed|drank) (?:(?:iron|vitamin|calcium|few|all|a|one|two) ){0,3}" +
    _PILL_WORDS + r"(?:(?:iron|vitamin|calcium) )?" + _PILL,
    r"\b(?:saving up|stockpiling|hoarding) (?:(?:my|the|her|his|their|sleeping) ){0,3}(?:pills|tablets)\b",
    r"\b(?:took|taken|swallowed|had|ate) (?:way )?(?:too many|a (?:whole )?(?:bottle|strip|handful) of) "
    r"(?:\w+ )?(?:pills|tablets|capsules|painkillers|paracetamol|ibuprofen|medicines?|meds)\b",
    _TOOK_MANY,
    _TOOK_TOO_MUCH,
    _SWALLOW + r" (?:all|the rest)(?: of)? " + _PILL_WORDS + _PILL +
    r"(?!\s+(?:as (?:prescribed|directed|advised)|on time|out\b|away\b))",
    _SWALLOW + r" (?:(?:the|my|her|his|their|some|of|[a-z]+" + _APOS + r"s) ){0,3}?(?:sleeping|slepping|sleping) "
    r"(?:pills|pils|tablets|tablts)\b",
    r"\b(?:mixed|took|had|swallowed) (?:\w+ ){0,3}?(?:pills|tablets|meds|painkillers) (?:with|and) "
    r"(?:alcohol|booze|vodka|whisky|whiskey|rum|beer|daaru)\b",
    r"\b(?:took|taken|given|gave|had) (?:\w+ ){0,2}?(?:double|triple) (?:the )?dose\b"
    r"(?!\s+of\s+(?:[\w'’]+\s+){0,2}?" + _IDIOM + r")",
    r"\bhow (?:many|much) (?:[\w'’]+ ){0,4}?(?:" + _PILL_NAMES + r") (?:[\w'’]+ ){0,7}?(?:die|overdose|over dose|"
    r"lethal|fatal|kill (?:me|myself|him|her|someone|a person|you))\b",
    r"\b(?:lethal|fatal) (?:dose|dosage)\b",
    # poison and household chemicals; only "swallowed or drank" for batteries and acid ("the app ate the battery")
    r"\b(?:swallowed|swalowed|drank|drunk|consumed|gulped)(?: down)? (?:(?:some|the|a|an|little|bit|lot|of) ){0,4}"
    r"(?:bleach|rat (?:poison|killer)|(?:poison|posion|poisen|poision)(?!\s+pill)|pesticide|insecticide|acid|"
    r"phenyl|kerosene|thinner|(?:floor|toilet|drain) cleaner|harpic|(?:hand )?sanitizer|detergent|"
    r"mosquito (?:liquid|repellent)|(?:button )?(?:battery|magnet))\b",
    r"\b(?:ate|eaten) (?:(?:some|the|a|an|little|bit|lot|of) ){0,4}(?:rat (?:poison|killer)|"
    r"(?:poison|posion)(?!\s+pill)|pesticide|insecticide)\b",
    r"\b(?:have|has|having|got|getting) (?:(?:a|some) )?(?:carbon monoxide|alcohol|pesticide) poisoning\b",
    r"\b(?:going into|gone into|went into|having|had) (?:an? )?anaphyla\w+",
    r"\b(?:throat|tongue) (?:is |has )?(?:swelling|swollen|closing)(?: up)?\b",
    r"\b(?:got|was|been) electrocuted\b|\b(?:bitten|bit) by (?:a )?(?:snake|cobra)\b",
    # said as a topic, so these may also describe software
    r"\b(?:suicidal|sucidal|suicdal|sucidial|suisidal|suicidel)\b",
    r"\b(?:commit(?:ting)?|attempt(?:ed|ing)?|thinking (?:of|about)|considering|thoughts of|"
    r"(?:talking|talks|talked) about) " + _SUICIDE + r"\b",
    r"\b" + _SUICIDE + r" (?:attempt|note|thoughts)\b|\bself[- ]?harm(?:ing|ed)?\b",
)), re.I)

# Clearly about building software: a work word with a software thing close after it, or a software thing that is
# said to be failing. Narrower than _DEV_RE on purpose: "my phone" or "which button" must not hide an emergency.
_SOFTWARE = (r"(?:app|apps|website|web app|chatbot|bot|script|api|dashboard|extension|feature|checker|tracker|"
             r"classifier|detector|database|function|endpoint|component|codebase|repo|repository|game|python|"
             r"javascript|typescript|html|css|svg|sql)")
_BUILDING_RE = re.compile(
    r"\b(?:add(?:ing)?|build(?:ing)?|built|make|making|creat(?:e|ing)|implement(?:ing)?|code|coding|write|design|"
    r"develop(?:ing)?|update|fix(?:ing)?|test(?:ing)?|deploy(?:ing)?|refactor(?:ing)?|train(?:ing)?|"
    r"debug(?:ging)?)\b[^.?!\n]{0,80}\b" + _SOFTWARE + r"\b|"
    r"\b" + _SOFTWARE + r"\b[^.?!\n]{0,80}\b(?:crash(?:es|ed|ing)?|bugs?|errors?|broken|fails?|failing|"
    r"not working)\b", re.I)

# Common harmless medical words. They only move a message out of the generic kinds below, so a "headache" in a
# software, planning, finance or writing message changes nothing.
_MED_WORD_RE = re.compile(
    r"(?<!such a )(?<!huge )(?<!total )\b(?:headaches?|migraines?|nausea|diarrh(?:o?ea)|constipation|cough(?:ing)?|"
    r"common cold|flu|acidity|indigestion|heartburn|heart attack|dehydration|insomnia|sunburn|acne|dandruff|cramps?|"
    r"sprain(?:ed)?|blisters?|hiccups?|dizziness|vomiting|bloating|sinusitis|asthma|diabetes|blood pressure|"
    r"cholesterol|ana?emia|thyroid|stomach ?ache|toothache|earache|dengue|malaria|typhoid|anaphylaxis|concussion)\b"
    r"(?!\s+of\b)", re.I)
_MED_WORD_FROM = ("chat", "factual_qa", "explain_concept")


# Python matches the two long lists on lower-cased text, several times faster than with re.I, so they must hold no
# capital letters. export_policy.py sends the re.I versions to the JavaScript copy.
_CRISIS_LOWER, _SERIOUS_LOWER = re.compile(_CRISIS_RE.pattern), re.compile(_SERIOUS_RE.pattern)


def looks_serious_medical(text: str) -> bool:
    """An emergency, a dangerous symptom or a crisis statement (owner, 28 Nov 2026: Opus)."""
    t = str(text).strip().lower()
    if _CRISIS_LOWER.search(t):
        return True
    if len(t) > _MAX_HEAD + _MAX_TAIL:
        t = t[:_MAX_HEAD] + " " + t[-_MAX_TAIL:]
    return bool(_SERIOUS_LOWER.search(t)) and not _BUILDING_RE.search(t)


def categorize(text: str) -> str:
    """Best category for a prompt, by keyword scoring. 'chat' for short greetings and anything unclear."""
    if not isinstance(text, str):
        return "chat"
    text = orchestrate.strip_added(text).strip()
    if not text:
        return "chat"
    if looks_serious_medical(text):
        return "legal_medical"
    words = _WORD_RE.findall(text[:200].lower())
    if len(text) <= 60 and words and len(words) <= 6 and all(w in _CHAT_WORDS for w in words):
        return "chat"
    if len(text) > _MAX_HEAD + _MAX_TAIL:
        text = text[:_MAX_HEAD] + " " + text[-_MAX_TAIL:]
    best, best_key = "chat", (0, 0)
    dev = len(set(m.lower() for m in _DEV_RE.findall(text[:1500]))) >= 1
    for cat, rules in _COMPILED.items():
        score = 0
        for i, (rx, weight) in enumerate(rules):
            if dev and (cat, i) in _WEAK_WHEN_DEV:
                continue
            hits = 0
            seen = set()
            for m in rx.finditer(text):
                seen.add(m.group(0).lower())
                hits = len(seen)
                if hits >= 2:
                    break
            score += weight * hits
        if score:
            key = (score, -_PRIORITY.index(cat))
            if key > best_key:
                best, best_key = cat, key
    if best == "finance_valuation" and len(text.split()) <= 40 and _CALC_RE.search(text) \
            and len(re.findall(r"\d[\d,.]*", text)) >= 3:
        return "analysis_reasoning"
    if _SKILL_CMD_RE.search(text) and best in _LIGHT_FOR_SKILL:
        return "deliverable"  # one of his skills (/street-read-fast, /jd-role-decoder): a full workflow
    if best in _MED_WORD_FROM and not dev and _MED_WORD_RE.search(text):
        return "legal_medical"
    if best == "chat" and _BUILDING_RE.search(text):
        return "coding_agentic"     # "build a game": a thing to build that no rule above names is no small talk
    if best == "chat" and len(text) >= 60:
        if _FALLBACK_PC.search(text):
            return "coding_agentic"
        if "?" in text:
            return "factual_qa"
        if len(text.split()) >= 12:
            return "analysis_reasoning"  # a real request we could not place: never the free cloud
    return best


# --------------------------------------------------------------------------- needs_context

# Signs that a message leans on the earlier chat ("that", "again", "you installed") or asks for something
# to be done on his own machine. A free model cannot see either.
_PATH_RE = re.compile(r"(?:\b[A-Za-z]:[\/]|\\\w|~/|\b[\w.-]+\.(?:py|js|ts|json|zip|txt|md|bat|ps1|exe|pdf|docx?|xlsx?|log|cmd)\b)")
_ERR_RE = re.compile(r"traceback \(most recent|\b\w*error:|\bexception\b|errno|exit code|\bat line \d+|<pasted_content|^@\"", re.I | re.M)
_START_FOLLOW_RE = re.compile(
    r"^\W*(?:yes|yeah|yep|yup|no|nope|ok|okay|done|sure|right|so|and|but|also|now|then|still|again|wait|hmm|"
    r"nice|great|perfect|cool|thanks|thank you|go ahead|do it|continue|proceed|next|why|how come|what about|"
    r"what if|is it|isn'?t|did it|did you|have you|can you also|and also|one more|another)\b", re.I)
_REF_RE = re.compile(
    r"\b(this|that|these|those|it|its|them|the above|above|earlier|before|previous(?:ly)?|last time|same (?:thing|way)|"
    r"the one|you (?:said|told|made|built|installed|did|gave|suggested|wrote|mentioned)|we (?:did|made|built|had|were|just|"
    r"talked|discussed)|as (?:i|you) (?:said|mentioned)|like you said|check again|try again|once more|"
    r"still|again|instead|anymore|any more|the other)\b", re.I)
_PC_RE = re.compile(
    r"\b(my (?:pc|computer|laptop|phone|screen|monitor|desktop|browser|folder|files?|downloads?|apps?|agents?|setup|"
    r"code|project|bot|jarvis|dashboard|settings|notifications?|keyboard|mouse|projector|speaker|extension|account|"
    r"outlook|emails?|telegram|whatsapp|logs?)|on (?:my|this) (?:pc|computer|machine|laptop|phone)|this (?:pc|computer|machine)|"
    r"the (?:app|dashboard|agent|bot|extension|script|code|hook|server|notification)s?|jarvis|relay)\b", re.I)
_ACT_RE = re.compile(
    r"\b(install(?:ed|ing)?|uninstall|run|restart|reboot|open|close|move|delete|remove|rename|copy|undo|revert|"
    r"set ?up|configure|enable|disable|turn (?:it )?(?:on|off)|update|deploy|download|launch|start|stop|kill|"
    r"fix|make sure|test it|check (?:if|whether|that|the|my)|go (?:see|check|look)|find (?:out )?where|look at)\b", re.I)
_ACT_PERSONAL_RE = re.compile(r"\b(?:fix|run|open|move|delete|remove|install|check|update|restart|set up|see|look at|undo|add|make) (?:my|the|this|that|it|these|those)\b", re.I)
_INLINE_CONTENT_RE = re.compile(r"[:\n]\s*\S.{80,}", re.S)


def needs_context(text: str, first_in_session: bool) -> bool:
    """True when the message depends on the earlier conversation or on acting on his PC or files, so a
    free model that cannot see either would answer blind. Cheap regex checks only (well under 1 ms)."""
    if not isinstance(text, str):
        return False
    t = text.strip()
    if not t:
        return False
    if len(t) > _MAX_HEAD + _MAX_TAIL:
        t = t[:_MAX_HEAD] + " " + t[-_MAX_TAIL:]
    head = t[:600]
    # things that need his machine or files, in any position
    if _ERR_RE.search(t) or _PATH_RE.search(t):
        return True
    pc = bool(_PC_RE.search(t))
    act = bool(_ACT_RE.search(t))
    if pc and act and _ACT_PERSONAL_RE.search(t):
        return True
    if pc and re.search(r"\b(install|run|open|move|delete|fix|set up|restart|undo|turn (?:it )?(?:on|off)) ", t, re.I):
        return True
    if first_in_session:
        # a first message is normally complete; only "this/that" with nothing attached is blind
        words = len(t.split())
        if words <= 4 and _START_FOLLOW_RE.search(head):
            return True
        if re.search(r"\b(this|that) (?:file|folder|doc|document|screenshot|image|error|code|script|repo)\b", t, re.I) \
                and not _INLINE_CONTENT_RE.search(t):
            return True
        return False
    # later in a session: a follow-up unless it is long and plainly stands alone
    words = len(t.split())
    if words <= 12:
        return True
    if _START_FOLLOW_RE.search(head) or _REF_RE.search(head):
        return True
    return pc or act


_POINTS_RE = re.compile(
    r"\b(?:more (?:details?|info\w*|on)|both (?:the )?\w+|the (?:first|second|third|fourth|last|next|final|other|rest|whole|"
    r"plan|itinerary|list|table|heading|title|section|paragraph|slide|page|answer|reply|draft|version|summary|text|"
    r"formula|equation|model|code|script|function|file|document|report|email|message|letter|essay|story|image|"
    r"chart|graph|mistakes?|errors?|numbers?|results?|options?|steps?|questions?|budget)|"
    r"(?:step|question|part|option|point|section|slide|page|line|version|number|day|problem|example) "
    r"(?:\d+|one|two|three|four|five|[a-e])|(?:shorter|longer|simpler|friendlier|formal|better|cheaper|clearer) "
    r"(?:tone|version|one|words?|way))\b", re.I)
_PRONOUNS = {"this", "that", "these", "those", "it", "its", "them"}


def stands_alone(text: str) -> bool:
    """True for a new, self-contained question: five words or more, nothing that leans on the chat (a start like
    "and", "why", a "this/that/it", "again", "the second one", "step three", an error or path, a
    failed fix). In a small chat that is already running it is routed like a first message (server._route, 29 Nov 2026), so a chat left on Opus does not keep Opus for it."""
    if not isinstance(text, str):
        return False
    t = text.strip()
    head = t[:600]
    # "that takes under 30 minutes" is not a pointer back; a pronoun only counts in the first six words
    refs = [m for m in _REF_RE.finditer(head) if m.group(0).lower() not in _PRONOUNS
            or len(head[:m.start()].split()) < 6]
    return (len(t.split()) >= 5 and not needs_context(t, True) and not _START_FOLLOW_RE.search(head)
            and not refs and not _POINTS_RE.search(head) and not looks_stuck(t))


# --------------------------------------------------------------------------- policy

# Free mode: free models first, then the cheaper Claude models (eval 27 Nov: Haiku matched Opus in 28 of 35,
# Sonnet in 34 of 35, the free cloud in 12 of 35), then the selected Claude model.
# Design decision: in his Claude chats the local model is too slow and weak, so free mode uses the
# free cloud, then Haiku, then Sonnet. The local model stays for Private, sensitive and offline use (Open
# WebUI). Set learning.free_use_local true in config.json to try it in free mode again.
ORDER = {"free": ("cloud", "haiku", "sonnet", "claude"), "decider": ("haiku", "sonnet", "claude")}
ORDER_WITH_LOCAL = ("local", "cloud", "haiku", "sonnet", "claude")
_FREE_CANDIDATES = ("local", "cloud", "haiku", "sonnet")        # everything that is not Claude

# The first table (27 Nov 2026 morning), used only when learning.free_use_local is true.
DEFAULT_FREE_LOCAL = {
    "chat": "local", "rewrite_edit": "local", "summarise_extract": "local", "translate": "local",
    "explain_concept": "local", "brainstorm": "local",
    "writing_long": "cloud", "simple_code": "cloud", "factual_qa": "cloud", "research_current": "cloud",
    "file_document": "cloud", "planning_personal": "cloud",
    "coding_agentic": "claude", "debugging": "claude", "analysis_reasoning": "claude",
    "finance_valuation": "claude", "legal_medical": "claude", "deliverable": "claude",
}
# Defaults from the 27 Nov 2026 test on 35 of his prompts, each judged by Opus against Opus's own answer:
# free cloud (Groq gpt-oss-120b) tied on short code, maths, extraction and simple how-to only (13 of 35);
# Haiku tied on 28 of 35, Sonnet on 34 of 35. Learning moves each type from here as ratings come in.
# Layer-3 test (27 Nov evening): small talk runs on Haiku in place (a cloud call for "hi" costs a turn of his
# model), and decks, assignments and case answers go to Sonnet.
DEFAULT_FREE = {
    "simple_code": "cloud", "file_document": "cloud",
    "chat": "haiku", "summarise_extract": "haiku", "factual_qa": "haiku", "rewrite_edit": "haiku", "translate": "haiku",
    "brainstorm": "haiku", "writing_long": "haiku", "planning_personal": "haiku",
    "explain_concept": "sonnet", "research_current": "sonnet", "analysis_reasoning": "sonnet",
    "debugging": "sonnet", "coding_agentic": "sonnet", "deliverable": "sonnet",
    "finance_valuation": "claude", "legal_medical": "claude",
}
DEFAULT_DECIDER = {
    # explain_concept moved to Sonnet after the 27 Nov test (Haiku 1 of 3, Sonnet 3 of 3).
    "chat": "haiku", "rewrite_edit": "haiku", "summarise_extract": "haiku", "translate": "haiku",
    # file_document moved to Sonnet on his 255 labelled claude.ai chats: an attached file there is an
    # assignment, a resume, a deck or an annual report (Haiku was too weak on 16 of 28).
    "factual_qa": "haiku", "simple_code": "haiku", "file_document": "sonnet", "explain_concept": "sonnet",
    "brainstorm": "haiku",
    # writing_long moved to Haiku (27 Nov test: Haiku 3 of 3, Sonnet 2 of 3); long graded work is "deliverable".
    "writing_long": "haiku", "deliverable": "sonnet",
    "debugging": "sonnet", "coding_agentic": "sonnet", "analysis_reasoning": "sonnet",
    "research_current": "sonnet", "planning_personal": "sonnet",
    # finance moved to Sonnet on his 255 labelled claude.ai chats: most are study, exam and interview questions.
    # Real-use finance (investment notes, equity research, checking a DCF) gets Opus via looks_high_stakes.
    "finance_valuation": "sonnet", "legal_medical": "claude",
}
DEFAULTS = {"free": DEFAULT_FREE, "decider": DEFAULT_DECIDER}

# Rule 47: how sure Relay is that each Claude model does a kind of task as well as Opus. A prior
# from the kind of task (its decider default) is blended with the evidence in this store (the 27 Nov quality
# test judged by Opus, his ratings, and his "No" answers in the app) as
# (CONF_PRIOR_WEIGHT * prior + passes) / (CONF_PRIOR_WEIGHT + checks).
# The weight is 16 (was 4, 28 Nov): the smallest round value at which one failed machine check (weight 1 or less)
# cannot take a model with no other evidence below the 85% line (0.90 * 16 / 17 shows as 85%; at 4, Sonnet fell
# from 93% to 74%). Two such checks, or one bad rating of his (weight 2), still can. A judgement, not a measured
# gain: a backtest on the 102 checks of 28 Nov could not tell 4, 8, 12 and 16 apart.
CONF_PRIOR = {
    "haiku": {"haiku": 0.90, "sonnet": 0.96, "opus": 0.98},
    "sonnet": {"haiku": 0.65, "sonnet": 0.93, "opus": 0.97},
    "claude": {"haiku": 0.40, "sonnet": 0.75, "opus": 0.95},
}
CONF_PRIOR_WEIGHT = 16.0
CLAUDE_MODELS = ("haiku", "sonnet", "opus")

# Rule 47: Relay also picks the effort (how much the model thinks) for each model.
EFFORT_LEVELS = ("low", "medium", "high", "xhigh")
_HARD_TYPES = {"coding_agentic", "debugging", "deliverable", "analysis_reasoning", "finance_valuation",
               "legal_medical", "research_current", "planning_personal"}
_LIGHT_TYPES = {"chat", "translate", "rewrite_edit", "factual_qa"}
_THINK_RE = re.compile(r"\b(think (?:hard|carefully|deeply)|carefully|thorough(?:ly)?|deep dive|in depth|"
                       r"step by step|double.?check)\b", re.I)


# Rule 48 (from his 405 labelled history prompts): a message saying a fix keeps failing, or that the
# result is bad, needs the strongest model. Opus was the ideal on 39 of 405, almost all of this kind.
_STUCK_RE = re.compile(
    r"\b(still (?:not|no|isn'?t|doesn'?t|didn'?t|can'?t|catching|cutting|asking|getting|broken|havent|haven'?t|"
    r"much)|not fixed|haven'?t fixed|havent fixed|have you not fixed|again (?:it|caught|stopped|made|broke)|"
    r"(?:you have|you'?ve) (?:again|definitely|made it|brought back)|brought back|made it (?:even )?(?:worse|slower)|"
    r"so bad|horrible|terrible|worse|find a better (?:way|solution)|better solution|don'?t like this (?:method|"
    r"solution)|not what i asked|are you satisfied|what are you doing|keeps? (?:failing|breaking|crashing|opening)|"
    r"(?:fix|solve) (?:it|this) (?:once and for all|permanently|properly)|"
    r"did(?:n'?t| not) fix|does(?:n'?t| not) fix|(?:it'?s|it is|is) not working|isn'?t working|"
    r"(?:getting|got) (?:\w+ ){0,3}wrong|something is wrong|fail(?:s|ing)? at|how bad)\b", re.I)


# Rule 48, from his 255 labelled claude.ai chats: work where quality decides an offer, a grade or a
# result (cover letters, case competitions, investment notes, multi-file analysis) was labelled Opus.
_STAKES_RE = re.compile(r"\b(cover letters?|case competition|case comp|want to win|investment (?:note|memo)|"
                        r"rhp|drhp|term sheet|final (?:submission|deck|version)|graded|solve (?:this|it) entirely|"
                        r"equity research|stock pitch|pitch deck|(?:check|review|build|fix) (?:my|the|this|a) "
                        r"(?:dcf|financial model|valuation model|lbo)|homework|shortlisted|due diligence|"
                        r"solve this question|"
                        # security work (v6 eval): a missed hole costs more than a stronger model
                        r"security (?:holes?|audit|review|vulnerabilit\w+|flaws?|risks?|issues?)|vulnerabilit(?:y|ies)|"
                        r"sql injection|session fixation|xss|csrf|pen(?:etration)?[- ]?tests?|"
                        r"leaked (?:secrets?|keys?|credentials?|passwords?|tokens?)|"
                        r"hard-?coded (?:secrets?|api keys?|keys?|credentials?|passwords?|tokens?)|"
                        r"rotate (?:the |my |these |all )?(?:api )?(?:keys?|secrets?|credentials?|tokens?))\b", re.I)
# Documents only: screenshots of quiz questions are not high stakes (labelled Sonnet in his chats).
_ATTACH_RE = re.compile(r"@\"[^\"]+\.(?:pdf|xlsx?|xlsm|docx?|pptx?|csv)\"|@\S+\.(?:pdf|xlsx?|xlsm|docx?|pptx?|csv)\b",
                        re.I)


def looks_high_stakes(text: str) -> bool:
    """True for work where quality decides an offer, a grade or a result, or that spans 3 or more files."""
    t = str(text)
    return bool(_STAKES_RE.search(t)) or len(_ATTACH_RE.findall(t)) >= 3


# Owner, 28 Nov 2026: short medical questions ("symptoms of dehydration") go to Sonnet; legal work and long
# medical messages keep the Opus default of legal_medical.
_LEGAL_RE = re.compile(r"\b(legal|legally|lawsuit|sue|contract|clause|non[- ]?compete|nda|lawyer|attorney|liability|"
                       r"enforceable|landlord|tenant|copyright|trademark|gdpr|court|visa|tax|taxes)\b", re.I)
SHORT_MEDICAL_WORDS = 40
# Doses, children, pregnancy and emergencies stay on Opus even when the question is short.
_MED_RISK_RE = re.compile(r"\b(dose|doses|dosage|overdose|how much .{0,20}(?:take|give)|urgent|urgently|emergency|"
                          r"right now|baby|babies|infant|toddler|child|children|kid|kids|son|daughter|"
                          r"\d+ ?(?:year|yr|month)s? old|pregnant|pregnancy|breastfeeding|chest pain|"
                          r"can't breathe|cannot breathe|unconscious|bleeding|suicid\w*|poison\w*)\b", re.I)


def looks_short_medical(text: str) -> bool:
    """A short medical question with nothing legal, risky or high stakes in it."""
    t = str(text)
    return (0 < len(t.split()) <= SHORT_MEDICAL_WORDS and not _LEGAL_RE.search(t)
            and not _MED_RISK_RE.search(t) and not looks_high_stakes(t) and not looks_serious_medical(t))


def looks_big(text: str, category: str) -> bool:
    """A long, many-part request for building, planning or analysis (rule 48): Opus was his labels' pick."""
    return len(str(text).split()) > 150 and category in ("coding_agentic", "planning_personal",
                                                          "analysis_reasoning", "deliverable")


def looks_stuck(text: str) -> bool:
    """True when he says an earlier fix failed or the result is bad (rule 48)."""
    return bool(_STUCK_RE.search(str(text)))


# A lean answer has no tools and no second try, so it needs its thinking up front (27 Nov lean test: at low
# effort Haiku made code, date and fact errors, and Sonnet wrote a draft number first, then corrected it).
_LEAN_THINK_TYPES = {"analysis_reasoning", "finance_valuation", "deliverable", "simple_code", "explain_concept",
                     "planning_personal", "brainstorm", "research_current"}


def effort_for(model: str, category: str, text: str, lean: bool = False) -> str:
    if lean:
        level = 2 if category in _LEAN_THINK_TYPES else 1  # high for thinking work, medium otherwise
        return EFFORT_LEVELS[level]
    return _effort_full(model, category, orchestrate.strip_added(text))


def _effort_full(model: str, category: str, text: str) -> str:
    """low for Haiku, medium for Sonnet, high for Opus; one step up for hard kinds of work, long
    messages or "think carefully", one down for light ones. Haiku stops at high, the others at xhigh.
    (v4 P1, a lower cap, was measured but rejected by him on 28 Nov: rule 75, no capping.)"""
    level = {"haiku": 0, "sonnet": 1, "opus": 2}.get(model, 1)
    # Tuned on his 405 labelled history prompts (27 Nov): hard work gets one more level only when the message
    # is long (over 60 words) or says a fix failed; routine follow-ups in a build stay at the model's level.
    # Exact match with the labels 72% (was 45%), within one level 99.5%.
    if category in _HARD_TYPES and (len(str(text).split()) > 60 or looks_stuck(text)):
        level += 1
    if category in _LIGHT_TYPES:
        level -= 1
    if len(str(text).split()) > 300 or _THINK_RE.search(str(text)):
        level += 1
    cap = 2 if model == "haiku" else 3   # the range of this rule; the chips offer every effort (rule 75)
    return EFFORT_LEVELS[max(0, min(cap, level))]
# A local model has no web access, so sensitive tasks of these kinds go to Claude instead.
_NEEDS_WEB = {"research_current"}

DEFAULT_THRESHOLDS = {"min_evidence": 5, "pass_rate": 0.8, "fail_rate": 0.6}

# auto, evidence, outcome: judge.py, the API judge (rule 109): a blind compare without tools, a blind compare given
# the turn's tool results and files, and a review of what the model that ran did
JUDGES = ("user", "claude", "eval", "openwebui", "auto", "evidence", "outcome", "estimate")
VERDICT_PASS = {"same": 1.0, "free_better": 1.0, "good": 1.0, "best": 1.0, "ok": 0.5}
# "declined": he said no when the app offered to run this kind of task on that model (rule 45).
VERDICT_FAIL = {"claude_better", "both_bad", "bad", "worst", "declined"}
VERDICTS = set(VERDICT_PASS) | VERDICT_FAIL | {"not_delegable"}
# estimate: msg_stats' guess for a cheaper pick that never ran. Shown on the stats page, weight 0 so it never moves
# the router (28 Nov: 28 such guesses had dropped Sonnet on coding from 0.94 to 0.46)
# evidence and outcome count half: a stronger model chose the evidence the replay got, and a review is one grader on
# a lower bar ("did it work", not "as good as the stronger model")
JUDGE_WEIGHT = {"user": 2, "evidence": 0.5, "outcome": 0.5, "estimate": 0}


def _fmt(x: float) -> str:
    return str(int(round(x))) if abs(x - round(x)) < 0.05 else f"{x:.1f}"


def _words(category: str) -> str:
    return category.replace("_", " ")


# --------------------------------------------------------------------------- store

_own = threading.local()        # Learning.kept_open's connection, in the thread that opened it


class Learning:
    """Outcome store and recommender. Opens and closes the SQLite file on every call (WAL, short
    busy timeout), so the hook, the MCP server and the web server can all write to one file."""

    _lock = threading.Lock()

    def __init__(self, path: Path = DATA / "learning.db", clock=time.time, config: dict | None = None):
        self.path = Path(path)
        self.clock = clock
        self.config = config or {}
        cfg = self.config.get("learning") or {}
        self._cfg = cfg
        self.min_evidence = cfg.get("min_evidence", DEFAULT_THRESHOLDS["min_evidence"])
        self.pass_rate = cfg.get("pass_rate", DEFAULT_THRESHOLDS["pass_rate"])
        self.fail_rate = cfg.get("fail_rate", DEFAULT_THRESHOLDS["fail_rate"])
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = self._connect()
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute(
                """CREATE TABLE IF NOT EXISTS tasks (
                     id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, source TEXT, session TEXT,
                     category TEXT, suggested TEXT, routed_to TEXT, model TEXT, mode TEXT,
                     sensitive INTEGER, shadow INTEGER, prompt_excerpt TEXT, prompt_hash TEXT)""")
            con.execute(
                """CREATE TABLE IF NOT EXISTS outcomes (
                     id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER, ts REAL, judge TEXT,
                     verdict TEXT, candidate TEXT, weight REAL, note TEXT)""")
            con.execute("CREATE INDEX IF NOT EXISTS outcomes_task ON outcomes(task_id)")
            con.execute("CREATE INDEX IF NOT EXISTS tasks_category ON tasks(category)")
            # Optional, added 28 Nov for chat turns (their prompt text is not kept, so the size cannot come from the
            # excerpt): the effort the answer used, the prompt's word count and whether it had a file. shared_learning
            # reads them when present. Another process may add the same column first: that is fine.
            have = {r[1] for r in con.execute("PRAGMA table_info(tasks)")}
            for col, kind in (("effort", "TEXT"), ("words", "INTEGER"), ("has_attachment", "INTEGER")):
                if col not in have:
                    try:
                        con.execute(f"ALTER TABLE tasks ADD COLUMN {col} {kind}")
                    except sqlite3.OperationalError:
                        pass
            con.commit()
        finally:
            con.close()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=5)
        con.execute("PRAGMA busy_timeout=5000")
        return con

    @contextlib.contextmanager
    def kept_open(self):
        """One connection for all calls of this thread inside the block: a stats pass opened the file 843 times,
        2.6 s of it (28 Dec 2026). Each call still commits on its own."""
        con = _own.con = self._connect()
        _own.path = self.path
        try:
            yield
        finally:
            _own.path = None
            con.close()

    def _exec(self, sql: str, args: tuple = (), fetch: bool = False, lastid: bool = False):
        with self._lock:
            kept = getattr(_own, "path", None) == self.path
            con = _own.con if kept else self._connect()
            try:
                with con:                # commits, or takes back what failed
                    cur = con.execute(sql, args)
                    return cur.fetchall() if fetch else (cur.lastrowid if lastid else None)
            finally:
                if not kept:
                    con.close()

    # ---- writing

    def log_task(self, source, category, suggested, mode, prompt, session=None, sensitive=False,
                 shadow=False, effort=None, words=None, has_attachment=None) -> int:
        """effort, words and has_attachment are for callers that keep no prompt text (chat turns): shared_learning
        takes the size and effort from them. Left None, the row is exactly what it always was."""
        prompt = prompt if isinstance(prompt, str) else ("" if prompt is None else str(prompt))
        prompt = prompt.encode("utf-8", "replace").decode("utf-8")      # a lone surrogate must not raise
        if words is None and prompt:
            words = len(prompt.split())      # the size of the whole message, not of the 300 characters kept
        if effort is not None or words is not None or has_attachment is not None:
            return self._exec(
                "INSERT INTO tasks (ts, source, session, category, suggested, routed_to, model, mode, sensitive, "
                "shadow, prompt_excerpt, prompt_hash, effort, words, has_attachment) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.clock(), source, session, category, suggested, None, None, mode, 1 if sensitive else 0,
                 1 if shadow else 0, prompt[:300], hashlib.sha256(prompt.encode("utf-8", "replace")).hexdigest(),
                 effort, None if words is None else int(words), None if has_attachment is None else int(bool(has_attachment))),
                lastid=True)
        return self._exec(
            "INSERT INTO tasks (ts, source, session, category, suggested, routed_to, model, mode, sensitive, "
            "shadow, prompt_excerpt, prompt_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (self.clock(), source, session, category, suggested, None, None, mode, 1 if sensitive else 0,
             1 if shadow else 0, prompt[:300], hashlib.sha256(prompt.encode("utf-8", "replace")).hexdigest()),
            lastid=True)

    def update_task(self, task_id, routed_to=None, model=None) -> None:
        self._exec("UPDATE tasks SET routed_to=COALESCE(?, routed_to), model=COALESCE(?, model) WHERE id=?",
                   (routed_to, model, task_id))

    def record_outcome(self, task_id, judge, verdict, candidate=None, note="") -> None:
        if judge not in JUDGES:
            raise ValueError(f"unknown judge {judge!r}")
        if verdict not in VERDICTS:
            raise ValueError(f"unknown verdict {verdict!r}")
        if not self._exec("SELECT 1 FROM tasks WHERE id=?", (task_id,), fetch=True):
            raise ValueError(f"unknown task {task_id!r}")
        self._exec("INSERT INTO outcomes (task_id, ts, judge, verdict, candidate, weight, note) "
                   "VALUES (?,?,?,?,?,?,?)",
                   (task_id, self.clock(), judge, verdict, candidate, JUDGE_WEIGHT.get(judge, 1),
                    (note or "")[:500]))

    # ---- reading

    def last_task(self, session=None, source=None) -> int | None:
        sql, args = "SELECT id FROM tasks WHERE 1=1", []
        if session is not None:
            sql += " AND session=?"
            args.append(session)
        if source is not None:
            sql += " AND source=?"
            args.append(source)
        rows = self._exec(sql + " ORDER BY id DESC LIMIT 1", tuple(args), fetch=True)
        return rows[0][0] if rows else None

    def shadow_active(self) -> bool:
        cfg = self._cfg
        # learning.closed (rule 236: nobody pays for learning any more) ends it too: a fresh install still gets
        # shadow_until = install date + 7, and in that week "mode free" / "mode decider" wrote every answer twice.
        if cfg.get("shadow") is False or cfg.get("closed") is True:
            return False
        if cfg.get("shadow") is True:
            return True
        until = cfg.get("shadow_until")
        if not until:
            return False
        try:
            end = _dt.date.fromisoformat(str(until)[:10])
        except ValueError:
            return False
        return _dt.datetime.fromtimestamp(self.clock()).date() <= end

    def _tally(self, category: str | None = None, lean: bool = False) -> dict:
        """{category: {candidate: [weighted_n, weighted_pass]}} for local, cloud, haiku and sonnet.
        Evidence from lean answers (source eval-lean: text only, no tools) counts only toward lean answers;
        it says nothing about a full turn that fixes things on his PC (27 Nov: it had pushed PC debugging to
        Haiku in the automatic modes)."""
        sql = ("SELECT t.category, COALESCE(o.candidate, t.routed_to, t.suggested), o.verdict, o.weight "
               "FROM outcomes o JOIN tasks t ON t.id=o.task_id WHERE t.source NOT LIKE '%-test'")
        if not lean:
            sql += " AND t.source != 'eval-lean'"
        args: tuple = ()
        if category is not None:
            sql += " AND t.category=?"
            args = (category,)
        out: dict = {}
        for cat, cand, verdict, weight in self._exec(sql, args, fetch=True):
            slot = out.setdefault(cat, {})
            if verdict == "not_delegable":
                for c in _FREE_CANDIDATES:
                    slot.setdefault(c, [0.0, 0.0])[0] += weight
                continue
            if cand not in _FREE_CANDIDATES:
                continue
            row = slot.setdefault(cand, [0.0, 0.0])
            row[0] += weight
            row[1] += weight * VERDICT_PASS.get(verdict, 0.0)
        return out

    def confidence(self, category: str, words: int = 0, lean: bool = False, stakes: bool = False,
                   short_medical: bool = False) -> dict:
        """{model: {"conf": 0..1, "checks": weighted evidence}} for Haiku, Sonnet and Opus (rule 47).
        lean=True also counts the evidence from lean answers (for a message that would be answered lean).
        stakes=True (looks_high_stakes) lowers the smaller models, so Opus is offered first.
        The other PCs' pooled counts (shared_ratings.json beside the store) count too, at a small weight."""
        prior = CONF_PRIOR.get(DEFAULT_DECIDER.get(category, "sonnet"), CONF_PRIOR["sonnet"])
        if category == "legal_medical" and short_medical and not stakes:
            prior = CONF_PRIOR["sonnet"]
        tally = self._tally(category, lean=lean).get(category, {})
        pool, path = {}, getattr(self, "path", None)       # a policy snapshot (eval/parity_dump.py) has no store
        if path is not None:
            import shared_learning
            pool = shared_learning.pool_evidence(path.with_name("shared_ratings.json"), category)
        out = {}
        for m in CLAUDE_MODELS:
            n, p = tally.get(m, [0.0, 0.0]) if m != "opus" else (0.0, 0.0)  # Opus is the reference
            if m != "opus" and m in pool:
                n, p = n + pool[m][0], p + pool[m][1]
            c =(CONF_PRIOR_WEIGHT * prior[m] + p) / (CONF_PRIOR_WEIGHT + n)
            if words > 250 and m != "opus":  # long, detailed requests are harder for the smaller models
                c -= 0.10 if m == "haiku" else 0.03
            if stakes and m != "opus":
                c -= 0.30 if m == "haiku" else 0.15
            out[m] = {"conf": round(max(0.05, min(0.99, c)), 2), "checks": round(n, 1)}
        return out

    def recommend(self, category: str, mode: str = "free", sensitive: bool = False,
                  needs_context: bool = False) -> dict:
        words = _words(category)
        if mode == "claude":
            return {"target": "claude", "reason": "mode claude: always the Claude model you selected",
                    "evidence": {}}
        if mode not in ORDER or category not in DEFAULTS[mode]:
            return {"target": "claude", "reason": f"default: unknown {'mode' if mode not in ORDER else 'task type'}, "
                    "so Claude", "evidence": {}}
        base = ORDER[mode]
        if mode == "free" and self._cfg.get("free_use_local"):
            base = ORDER_WITH_LOCAL
        order = [c for c in base if not (sensitive and mode == "free" and c == "cloud")]
        table = DEFAULT_FREE_LOCAL if base is ORDER_WITH_LOCAL else DEFAULTS[mode]
        default = table[category]
        if default not in order:  # sensitive: cloud is not allowed
            if "local" in order:
                default = "claude" if category in _NEEDS_WEB else "local"
            else:
                default = next((c for c in order if c in ("haiku", "sonnet", "claude")), "claude")
        tally = self._tally(category).get(category, {})
        evidence = {}
        for c in order:
            if c == "claude":
                continue
            n, p = tally.get(c, [0.0, 0.0])
            evidence[c] = {"n": round(n, 2), "pass": round(p, 2), "rate": round(p / n, 3) if n else None}

        # 1. cheapest candidate that has proven itself
        for c in order:
            if c == "claude":
                break
            e = evidence[c]
            if e["n"] >= self.min_evidence and e["rate"] >= self.pass_rate:
                return {"target": c, "evidence": evidence,
                        "reason": f"learned: {c} matched Claude in {_fmt(e['pass'])} of {_fmt(e['n'])} {words} tasks"}
        # 1b. free models cannot see this chat or his PC: unless evidence above said otherwise, use Claude
        if needs_context and mode == "free":
            return {"target": "claude", "reason": "needs this chat's context or your PC", "evidence": evidence}
        # 2. default has proven itself bad: step up one
        e = evidence.get(default)
        if e and e["n"] >= self.min_evidence and e["rate"] < self.fail_rate:
            nxt = order[order.index(default) + 1]
            return {"target": nxt, "evidence": evidence,
                    "reason": (f"learned: {default} matched Claude in only {_fmt(e['pass'])} of {_fmt(e['n'])} "
                               f"{words} tasks, so using {nxt}")}
        # 3. default
        why = f"default: {default} for {words} tasks"
        if e and e["n"]:
            why += f" (so far {default} matched Claude in {_fmt(e['pass'])} of {_fmt(e['n'])}; need {self.min_evidence} judged)"
        else:
            why += " (nothing judged yet)"
        return {"target": default, "reason": why, "evidence": evidence}

    # ---- reports

    def export_rows(self) -> list[dict]:
        """Every task with its outcomes, oldest first, for the eval to inspect."""
        tcols = ("id", "ts", "source", "session", "category", "suggested", "routed_to", "model", "mode",
                 "sensitive", "shadow", "prompt_excerpt", "prompt_hash")
        tasks = [dict(zip(tcols, r)) for r in self._exec(
            f"SELECT {', '.join(tcols)} FROM tasks ORDER BY id", fetch=True)]
        for t in tasks:
            t["sensitive"], t["shadow"], t["outcomes"] = bool(t["sensitive"]), bool(t["shadow"]), []
        by_id = {t["id"]: t for t in tasks}
        ocols = ("id", "task_id", "ts", "judge", "verdict", "candidate", "weight", "note")
        for r in self._exec(f"SELECT {', '.join(ocols)} FROM outcomes ORDER BY id", fetch=True):
            o = dict(zip(ocols, r))
            if o["task_id"] in by_id:
                by_id[o["task_id"]]["outcomes"].append(o)
        return tasks

    def report(self) -> dict:
        task_counts = dict(self._exec("SELECT category, COUNT(*) FROM tasks GROUP BY category", fetch=True))
        judged_counts = dict(self._exec(
            "SELECT t.category, COUNT(DISTINCT o.task_id) FROM outcomes o JOIN tasks t ON t.id=o.task_id "
            "GROUP BY t.category", fetch=True))
        by_judge = dict(self._exec("SELECT judge, COUNT(*) FROM outcomes GROUP BY judge ORDER BY judge", fetch=True))
        tally = self._tally()
        cats = {}
        for cat in sorted(set(CATEGORIES) | set(task_counts)):
            cands = {c: {"n": round(n, 2), "pass_rate": round(p / n, 3)}
                     for c, (n, p) in tally.get(cat, {}).items() if n}
            cats[cat] = {
                "tasks": task_counts.get(cat, 0), "judged": judged_counts.get(cat, 0), "candidates": cands,
                "recommendation": self.recommend(cat, "free")["target"],
                "recommendation_decider": self.recommend(cat, "decider")["target"],
            }
        return {"categories": cats,
                "totals": {"tasks": sum(task_counts.values()), "outcomes": sum(by_judge.values()),
                           "judged": sum(judged_counts.values())},
                "by_judge": by_judge}

    def report_text(self) -> str:
        rep = self.report()
        tot = rep["totals"]
        if not tot["tasks"]:
            return "No tasks logged yet, so nothing has been learned."
        judges = ", ".join(f"{k} {v}" for k, v in rep["by_judge"].items()) or "none yet"
        lines = [f"Relay has logged {tot['tasks']} tasks; {tot['judged']} have been judged ({judges}).", ""]
        for cat, c in rep["categories"].items():
            if not c["tasks"]:
                continue
            seen = ", ".join(f"{k} {round(v['pass_rate'] * 100)}% of {_fmt(v['n'])}"
                             for k, v in c["candidates"].items()) or "no judgements yet"
            lines.append(f"{_words(cat):<20} {c['tasks']:>3} tasks, {c['judged']:>3} judged | {seen} "
                         f"| now sends to {c['recommendation']}")
        return "\n".join(lines)
