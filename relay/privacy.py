"""Privacy scan for Relay: find personal or secret details in text before it can leave the PC.

Python standard library only. Pure functions, no network, no file writes.

  scan(text, extra_terms=None)         -> [{"kind": "email", "sample": "c***@g***"}, ...]
  is_sensitive(text, extra_terms=None) -> bool
  redact(text, extra_terms=None)       -> text with every finding replaced by [hidden]
  load_terms(path=DATA/"private_terms.txt") -> names or places he marks private

Kinds: email, phone, aadhaar, pan, card, ifsc, bank_account, upi, passport, api_key,
password, otp, address, health, money, private_term.

The aim is few false positives: ordinary code, versions, dates, small prices and generic
finance questions are not flagged. A sample is always masked, never the full value.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
HIDDEN = "[hidden]"

_I = re.IGNORECASE

# Amount, as in "Rs 85,000", "12 lakh", "$5k", "780".
_AMT = r"(?:rs\.?|inr|₹|us\$|\$|usd)?\s*\d[\d,]*(?:\.\d+)?(?:\s?(?:k|lakhs?|lpa|cr|crores?|million|mn)\b)?"
_GAP = r"(?:\s+(?:is|was|of|at|about|around|from|stands\s+at))?\s*[:=]?\s*"
_GAP2 = r"(?:\s+(?:is|are|was|were|of|about|around))?\s*[:=]?\s*"
# Amount that is clearly money: a currency sign, a unit (lakh, k, cr), thousands commas or 4+ digits.
_BIG = (r"(?:(?:rs\.?|inr|₹|us\$|\$|usd)\s*\d[\d,]*(?:\.\d+)?(?:\s?(?:k|lakhs?|lpa|cr|crores?|million|mn)\b)?"
        r"|\d[\d,]*(?:\.\d+)?\s?(?:k|lakhs?|lpa|cr|crores?|million|mn)\b|\d{1,3}(?:,\d{2,3})+|\d{4,})")
# Words before a key or password: also the end of a longer name (DB_PASSWORD, client_secret, "api_key").
_PRE = r"\b\w*?"
_POSS = r"(?:my|his|her|our|their)"

_UPI_HANDLES = (
    "okicici|okhdfcbank|okaxis|oksbi|ybl|ibl|axl|paytm|upi|apl|fbl|icici|hdfcbank|axisbank|sbi|"
    "pnb|barodampay|ikwik|airtel|jio|freecharge|postbank|kotak|idfcbank|waicici|abfspay|yesbank|rbl|"
    "okbizaxis|ptyes|pthdfc|ptsbi|pingpay|yapl|cnrb|boi|unionbank|aubank|"
    "ptaxis|axisb|kbl|idbi|federal|jupiteraxis|naviaxis|superyes|amazonpay|okhdfc|indus"
)

_PW_STOP = {
    "required", "incorrect", "wrong", "invalid", "too", "not", "empty", "correct", "set", "hashed",
    "stored", "encrypted", "expired", "missing", "weak", "strong", "valid", "case", "the", "a", "an",
    "your", "my", "at", "to", "in", "for", "and", "or", "must", "should", "reset", "changed",
    # code: "self.password = password", "password: str = None"
    "password", "passwd", "pwd", "passcode", "none", "null", "true", "false", "str",
}


class _Rule:
    def __init__(self, kind: str, pattern: str, flags: int = 0, group: int = 0, check=None):
        self.kind = kind
        self.rx = re.compile(pattern, flags)
        self.group = group
        self.check = check


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = ord(ch) - 48
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def _card_ok(m: re.Match) -> bool:
    digits = re.sub(r"\D", "", m.group(0))
    return 13 <= len(digits) <= 19 and (digits[0] in "23456" or digits[:2] in ("81", "82")) and _luhn(digits)


def _digits_9_18(m: re.Match) -> bool:
    return 9 <= len(re.sub(r"\D", "", m.group(1))) <= 18


def _url_password_ok(m: re.Match) -> bool:
    val = m.group(1)
    return val.lower() not in ("password", "pass", "passwd", "pwd", "secret", "xxx", "changeme") and val[0] not in "<${*"


def _aadhaar_ok(m: re.Match) -> bool:
    return re.sub(r"\D", "", m.group(0))[0] in "23456789"


def _email_ok(m: re.Match) -> bool:
    return m.group(0).lower() != "git@github.com"


def _phone_intl_ok(m: re.Match) -> bool:
    return 8 <= len(re.sub(r"\D", "", m.group(0))) <= 15


def _password_ok(m: re.Match) -> bool:
    val = m.group(1).strip("'\".,;)")
    if val.lower() in _PW_STOP or len(val) < 3:
        return False
    # Code, not a value: a call or subscript (getpass(), request.form[...]), a dotted name
    # (self.password) or a path (PWD=/home/x).
    if (re.match(r"[A-Za-z_][\w.]*[(\[]", val) or re.fullmatch(r"[A-Za-z_]+(?:\.[A-Za-z_]+)+", val)
            or re.match(r"(?:[A-Za-z]:)?[\\/~]", val)):
        return False
    return len(val) >= 8 or bool(re.search(r"[\d\W_]", val))


def _key_value_ok(m: re.Match) -> bool:
    val = m.group(1)
    return bool(re.search(r"\d", val)) and bool(re.search(r"[A-Za-z]", val))


# Higher priority first: when two findings overlap, the earlier rule wins.
_RULES: list[_Rule] = [
    _Rule("api_key", r"-----BEGIN [A-Z ]*PRIVATE KEY[A-Z ]*-----(?:[\s\S]*?-----END [A-Z ]*PRIVATE KEY[A-Z ]*-----)?"),
    _Rule("api_key", r"\bsk-[A-Za-z0-9_-]{20,}"),
    _Rule("api_key", r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}"),
    _Rule("api_key", r"\bAIza[0-9A-Za-z_-]{35}(?![0-9A-Za-z_-])"),
    _Rule("api_key", r"\bAQ\.[0-9A-Za-z_-]{40,}"),          # Google's newer keys (28 Dec 2026): "AQ." and about 50 more
    _Rule("api_key", r"\bgsk_[A-Za-z0-9]{20,}"),
    _Rule("api_key", r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    _Rule("api_key", r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    _Rule("api_key", r"\bhf_[A-Za-z0-9]{30,}"),
    _Rule("api_key", r"\b(?:csk|nvapi)-[A-Za-z0-9_-]{30,}"),
    _Rule("api_key", r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    _Rule("api_key", r"\bAKIA[0-9A-Z]{16}\b"),
    _Rule("api_key", r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]*"),
    _Rule("api_key", r"\bbearer\s+([A-Za-z0-9._~+/=-]{20,})", _I, 1, _key_value_ok),
    _Rule("api_key",
          _PRE + r"(?:api[_ -]?key|apikey|token|secret|access[_ -]?key)['\"]?\s*(?:is\b|[:=])\s*['\"]?"
          r"([A-Za-z0-9_\-+/=]{20,})",
          _I, 1, _key_value_ok),
    _Rule("password", r"\b[a-z][a-z0-9+.-]{0,63}://[^\s:@/]+:([^\s@/]+)@", _I, 1, _url_password_ok),
    _Rule("email", r"[A-Za-z0-9._%+-]{1,254}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", 0, 0, _email_ok),
    _Rule("upi", r"(?<![\w.])[A-Za-z0-9._-]{2,254}@(?:" + _UPI_HANDLES + r")(?!\w|\.\w)", _I),
    _Rule("upi", r"\bupi(?:\s+id)?\s*(?:is|[:=-])\s*([A-Za-z0-9._-]{2,}@[A-Za-z]{2,})\b", _I, 1),
    _Rule("password", _PRE + r"(?:password|passwd|pwd|passcode)['\"]?\s*(?:is\b|=|:)\s*['\"]?(\S{3,})",
          _I, 1, _password_ok),
    _Rule("otp", r"\b(?:otp|one[- ]time (?:password|code)|verification code)(?:\s+(?:for|to)(?:\s+\w+){1,3}?)?"
                 r"\s*(?:is|:|=|-)?\s*(\d{4,8})\b", _I, 1),
    _Rule("otp", r"(?<![\w.-])(\d{4,8})\s+is\s+(?:your|the)\s+(?:\w+\s+){0,2}"
                 r"(?:otp|one[- ]time (?:password|code)|verification code)\b", _I, 1),
    _Rule("bank_account", r"\b(?:account|acct|a/c|acc)\b[^\d\n]{0,25}?(?<![\d])(\d{9,18})(?!\d)", _I, 1),
    _Rule("bank_account", r"\b(?:account|acct|a/c|acc)\b[^\d\n]{0,25}?(?<![\d])(\d{4}(?:[ -]\d{4}){1,3}(?:[ -]\d{1,3})?)(?![\d-])",
          _I, 1, _digits_9_18),
    _Rule("bank_account", r"(?<![\w.-])(\d{9,18})\s+is\s+" + _POSS + r"\s+(?:\w+\s+)?(?:bank\s+)?(?:account|acct|a/c)\b",
          _I, 1),
    _Rule("bank_account", r"(?:खाता|अकाउंट)[^\d\n]{0,25}?(?<!\d)(\d{9,18})(?!\d)", 0, 1),
    _Rule("card", r"(?<![\d-])(?:\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{1,7}|\d{4}[ -]\d{6}[ -]\d{4,5})(?![\d-])", 0, 0, _card_ok),
    _Rule("pan", r"\b\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]\b", _I),  # GSTIN: holds a PAN
    _Rule("pan", r"\b[A-Z]{5} ?\d{4} ?[A-Z]\b"),
    _Rule("pan", r"\bpan(?:\s*(?:card|no\.?|number|#))*\s*(?:is|[:=-])?\s*([A-Za-z]{5}\d{4}[A-Za-z])\b", _I, 1),
    _Rule("ifsc", r"\b[A-Z]{4}0[A-Z0-9]{6}\b"),
    _Rule("ifsc", r"\bifsc(?:\s*code)?\s*(?:is|[:=-])?\s*([A-Za-z]{4}0[A-Za-z0-9]{6})\b", _I, 1),
    _Rule("aadhaar", r"(?<![\w-])[2-9]\d{3}[ -]\d{4}[ -]\d{4}(?![\w-])"),
    _Rule("aadhaar", r"(?<![\w-])[2-9]\d{11}(?![\w-])", 0, 0, _aadhaar_ok),
    _Rule("passport", r"\bpassport\b[^\n\d]{0,25}?\b([A-Za-z]\d{7})\b", _I, 1),
    # Indian mobile: optional +91 / 91 / 0, then 5+5, 4+6 or 3+3+4 digits. A comma or dot is fine
    # before it after a letter ("Ravi,98...", "tel.98..."), not after a digit (lists, decimals).
    _Rule("phone", r"(?<![\w-])(?<!\d[.,])(?:\+91[\s-]?|91[\s-]|0)?"
                   r"(?:[6-9]\d{3}(?:\d[\s-]?|[\s-]\d)\d{5}|[6-9]\d{2}[\s-]\d{3}[\s-]\d{4})(?![\w-]|\.\d)"),
    _Rule("phone", r"(?<![\w])\+(?!91\b)\d{1,3}[\s-]?\(?\d{1,4}\)?(?:[\s-]?\d{2,4}){2,4}(?!\d)", 0, 0, _phone_intl_ok),
    _Rule("address", r"\b(?:flat|house|plot|door)\s*(?:no\.?|number|#)\s*\w+", _I),
    _Rule("address",
          r"\b(?:road|rd|street|nagar|colony|lane|apartments?|society|marg|layout|village|district)\b"
          r"[^\n]{0,60}?(?<![\d,.])([1-9]\d{5})(?![\d,.])", _I, 1),
    _Rule("address",
          r"\b\d{1,4}[A-Za-z]?,?\s+(?:[A-Z][\w.]*\s+){1,3}(?:Road|Rd|Street|St|Lane|Nagar|Marg|Avenue|Ave)\b"),
    # "Flat 402, Lotus Heights", "Sector 21, Dwarka": a house word, a number, a comma, a capitalised name.
    _Rule("address", r"\b(?i:flat|sector|plot|house)\s+(?:(?i:no)\.?\s*)?[A-Z]?-?\d{1,4}[A-Za-z]?,\s*[A-Z][a-z]+"),
    _Rule("health",
          r"\b(?:i|he|she|they|my\s+\w+)(?:'ve\s+been|'s\s+been|\s+(?:was|am|is|got|were|has\s+been|have\s+been))?"
          r"\s+diagnosed\s+(?:with|as\s+having)(?:\s+[\w-]+){1,3}", _I),
    _Rule("health",
          r"\b(?:i|my\s+(?:mother|father|mom|mum|dad|wife|husband|son|daughter|brother|sister|friend|partner|"
          r"grandmother|grandfather|grandma|grandpa|uncle|aunt|child|boyfriend|girlfriend))"
          r"\s+(?:have|has|had|am|is|was)\s+(?:stage\s+\d\s+)?(?:[\w-]+\s+)?"
          r"(?:cancer|diabetes|hiv|aids|pcos|pcod|tuberculosis|epilepsy|bipolar|schizophrenia|hepatitis|"
          r"asthma|hypothyroidism|hyperthyroidism|ptsd|adhd|dementia|parkinson'?s|alzheimer'?s)\b"
          r"(?!\s+(?:data|dataset|detection|prediction|model|classifier|project|records?))", _I),
    _Rule("health", r"\bhiv[\s-]+positive\b", _I),
    _Rule("health", r"\bi(?:\s+am|'m)?\s+tak(?:e|ing)\s+[A-Za-z]+\s+\d+\s?mg\b", _I),
    _Rule("health",
          r"\b" + _POSS + r"\s+(?:prescription|medication|medications|medicines?|therapy|therapist|"
          r"psychiatrist|psychologist|blood\s+test|blood\s+report|lab\s+report|medical\s+report|"
          r"mental\s+health|symptoms|diagnosis)\b(?:\s+[\w-]+){0,3}", _I),
    _Rule("health",
          r"\b(?:i(?:'m|\s+am)\s+)?(?:on|taking)\s+(?:\d+\s?mg|medication|antidepressants?|insulin|painkillers?)\b", _I),
    _Rule("health",
          r"\bsymptoms\s+of\s+(?:\w+\s+){0,2}(?:diabetes|cancer|asthma|depression|anxiety|hiv|covid|thyroid|"
          r"arthritis|migraine|ptsd|adhd|epilepsy|hypertension|tuberculosis|dengue|malaria)\b", _I),
    _Rule("health", r"\b(?:going\s+to|attending|started|in)\s+therapy\b|\btherapy\s+sessions?\b", _I),
    _Rule("money", r"\b" + _POSS + r"\s+(?:(?:monthly|annual|current)\s+)?(?:salary|ctc|stipend|income)\b" + _GAP + _AMT, _I),
    _Rule("money", r"\b" + _POSS + r"\s+(?:(?:bank|account)\s+)?balance\b" + _GAP + _AMT, _I),
    _Rule("money", r"\b" + _POSS + r"\s+(?:\w+\s+)?loan\b" + _GAP + _AMT, _I),
    _Rule("money", r"\b" + _POSS + r"\s+(?:cibil|credit)\s+score\b" + _GAP + r"\d{3}\b", _I),
    _Rule("money", r"\b" + _POSS + r"\s+net\s+worth\b" + _GAP + _AMT, _I),
    _Rule("money", r"\b(?:salary|ctc)\s*[:=]\s*" + _AMT, _I),
    _Rule("money", r"\bi\s+(?:earn|get\s+paid)\b(?:\s+(?:about|around|roughly|nearly))?\s*" + _BIG, _I),
    _Rule("money", r"\b" + _POSS + r"\s+(?:monthly\s+)?(?:emi|savings|rent)\b" + _GAP2 + _BIG, _I),
    _Rule("money", r"\bi\s+(?:have|took|got|owe)\s+(?:a\s+)?(?:[\w-]+\s+)?(?:loan|debt)\b" + _GAP + _BIG, _I),
]


def _mask(value: str) -> str:
    v = value.strip()
    if "@" in v and not v.startswith("@") and v.count("@") == 1 and "." in v.split("@")[1]:
        local, dom = v.split("@")
        return f"{local[:1]}***@{dom[:1]}***"
    if len(v) <= 3:
        return "***"
    if len(v) <= 8:
        return v[0] + "***"
    return v[:2] + "***" + v[-2:]


class _Unreadable(str):
    """The term load_terms gives when private_terms.txt exists but cannot be read: it matches all of any text."""


UNREADABLE = _Unreadable("\0private_terms.txt could not be read")


def _term_rules(extra_terms) -> list[tuple[str, re.Pattern]]:
    out = []
    for t in extra_terms or []:
        if isinstance(t, _Unreadable):                  # fail closed: every non-empty text is sensitive
            out.append(("private_term", re.compile(r".+", re.S)))
            continue
        t = (t or "").strip()
        if t:
            out.append(("private_term", re.compile(r"(?<!\w)" + re.escape(t) + r"(?!\w)", _I)))
    return out


def _ascii_digits(text: str) -> str:
    """Devanagari, full-width and other decimal digits -> 0-9, one character for one, so the
    spans still fit the original text."""
    if text.isascii():
        return text
    table = {ord(ch): str(unicodedata.decimal(ch)) for ch in set(text) if not ch.isascii() and ch.isdecimal()}
    return text.translate(table) if table else text


def _spans(text: str, extra_terms) -> list[tuple[int, int, str]]:
    text = _ascii_digits(text)
    found: list[tuple[int, int, str]] = []

    def add(start: int, end: int, kind: str) -> None:
        for s, e, _k in found:
            if start < e and s < end:
                return
        found.append((start, end, kind))

    for rule in _RULES:
        for m in rule.rx.finditer(text):
            if rule.check and not rule.check(m):
                continue
            g = rule.group
            add(m.start(g), m.end(g), rule.kind)
    for kind, rx in _term_rules(extra_terms):
        for m in rx.finditer(text):
            add(m.start(), m.end(), kind)
    found.sort()
    return found


def scan(text, extra_terms=None) -> list[dict]:
    if not text:
        return []
    return [{"kind": k, "sample": _mask(text[s:e])} for s, e, k in _spans(text, extra_terms)]


def is_sensitive(text, extra_terms=None) -> bool:
    return bool(text) and bool(_spans(text, extra_terms))


def redact(text, extra_terms=None) -> str:
    if not text:
        return text or ""
    out, pos = [], 0
    for s, e, _k in _spans(text, extra_terms):
        out.append(text[pos:s])
        out.append(HIDDEN)
        pos = e
    out.append(text[pos:])
    return "".join(out)


def load_terms(path: Path = DATA / "private_terms.txt") -> list[str]:
    # utf-8-sig drops a Notepad/PowerShell BOM; a UTF-16 file (PowerShell 5 ">") is read as such;
    # a bad byte becomes U+FFFD instead of raising, so one broken line never loses every term.
    # No file means no terms; a file that cannot be read (locked, no access) gives [UNREADABLE], which makes
    # is_sensitive and scan flag every non-empty text, so no caller can take the error for "not sensitive".
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        return []
    except OSError:
        return [UNREADABLE]
    enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    lines = raw.decode(enc, errors="replace").splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]
