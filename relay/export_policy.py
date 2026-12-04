"""Export Relay's routing policy to relay/ext/policy.json, for the JavaScript engine (ext/engine.js).

Python 3.14 standard library only. Nothing here calls a model or the network.

One source of routing truth: the category rules, follow-up / stuck / big / high-stakes patterns, effort rules,
confidence priors, the Claude prices and a snapshot of what the learning store has learned are all read from the
Python modules that the hook uses (learning.py, hooks/route_hook.py, turn_cost.py) and written to one JSON file.
The Python modules are never edited by this script.

Python regex syntax is converted to JavaScript (always the "u" flag, never "m" or "s": line anchors and dots are
rewritten so they behave exactly like Python's). Anything that cannot be converted raises ExportError and nothing
is written. If node is on PATH, every converted pattern is also compiled by node as a last check.

Usage:  python export_policy.py [STORE] [--out PATH] [--config PATH] [--no-node-check]
STORE is the learning store to snapshot (default relay/data/learning.db), opened read-only.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import learning  # noqa: E402
import orchestrate  # noqa: E402
import turn_cost  # noqa: E402

POLICY_VERSION = 1
DEFAULT_STORE = ROOT / "data" / "learning.db"
DEFAULT_OUT = ROOT / "ext" / "policy.json"
DEFAULT_CONFIG = ROOT / "config.json"


class ExportError(Exception):
    """The policy cannot be exported faithfully (a regex that cannot be converted, a missing constant, ...)."""


# --------------------------------------------------------------------------- regex conversion

# Python's \s on str is "isspace()". JavaScript's \s differs a little, so the set is written out.
SPACE_CODEPOINTS = [c for c in range(0x3100) if chr(c).isspace()]


def _ranges(cps: list[int]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for c in cps:
        if out and out[-1][1] == c - 1:
            out[-1] = (out[-1][0], c)
        else:
            out.append((c, c))
    return out


def _class_body(cps: list[int]) -> str:
    parts = []
    for a, b in _ranges(cps):
        parts.append(f"\\u{a:04x}" if a == b else f"\\u{a:04x}-\\u{b:04x}")
    return "".join(parts)


SPACE_BODY = _class_body(SPACE_CODEPOINTS)
WORD_BODY = r"\p{L}\p{N}_"      # Python \w (isalnum or "_"); differs only for characters newer than Python's Unicode
DIGIT_BODY = r"\p{Nd}"          # Python \d
_SYNTAX = set("^$\\.*+?()[]{}|/")
_SIMPLE_ESC = {"n": r"\n", "t": r"\t", "r": r"\r", "f": r"\f", "v": r"\v", "a": r"\x07"}
_HEX2 = re.compile(r"[0-9a-fA-F]{2}")
_HEX4 = re.compile(r"[0-9a-fA-F]{4}")
_BRACE = re.compile(r"\{(\d*)(?:(,)(\d*))?\}")
_WORD_BOUNDARY = (r"(?:(?<=[" + WORD_BODY + r"])(?![" + WORD_BODY + r"])|(?<![" + WORD_BODY + r"])(?=[" +
                  WORD_BODY + r"]))")


def _lit(ch: str, in_class: bool) -> str:
    """A literal character, written so that it is valid in a JavaScript unicode-mode pattern."""
    if ch in _SYNTAX or (in_class and ch == "-"):
        return "\\" + ch
    if ch.isalnum() or ch == "_" or ord(ch) > 0x7E or ch == " ":
        return ch
    return f"\\x{ord(ch):02x}"


def convert_regex(pattern: str, flags: int = 0, name: str = "?") -> tuple[str, str]:
    """Convert a Python (str) regex to (JavaScript source, JavaScript flags). Raises ExportError."""
    allowed = re.I | re.M | re.S | re.U
    if flags & ~allowed:
        raise ExportError(f"{name}: unsupported regex flags {flags & ~allowed}")
    multiline, dotall = bool(flags & re.M), bool(flags & re.S)
    js_flags = "iu" if flags & re.I else "u"
    out: list[str] = []
    i, n = 0, len(pattern)

    def fail(msg: str):
        raise ExportError(f"{name}: {msg} (at {i} in {pattern[:80]!r})")

    def escape(i: int, in_class: bool) -> tuple[str, int]:
        if i + 1 >= n:
            fail("pattern ends with a backslash")
        c = pattern[i + 1]
        if c == "w":
            return (WORD_BODY if in_class else "[" + WORD_BODY + "]"), i + 2
        if c == "d":
            return (DIGIT_BODY if in_class else r"\p{Nd}"), i + 2
        if c == "s":
            return (SPACE_BODY if in_class else "[" + SPACE_BODY + "]"), i + 2
        if c in "WDS":
            if in_class:
                fail(f"\\{c} inside a character class")
            body = {"W": WORD_BODY, "D": DIGIT_BODY, "S": SPACE_BODY}[c]
            return "[^" + body + "]", i + 2
        if c == "b":
            return (r"\x08" if in_class else _WORD_BOUNDARY), i + 2
        if c in _SIMPLE_ESC:
            return _SIMPLE_ESC[c], i + 2
        if c == "x":
            if not _HEX2.fullmatch(pattern[i + 2:i + 4]):
                fail("bad \\x escape")
            return "\\x" + pattern[i + 2:i + 4], i + 4
        if c == "u":
            if not _HEX4.fullmatch(pattern[i + 2:i + 6]):
                fail("bad \\u escape")
            return "\\u" + pattern[i + 2:i + 6], i + 6
        if c.isalnum() or c == "_":
            fail(f"escape \\{c} is not supported")
        return _lit(c, in_class), i + 2

    while i < n:
        c = pattern[i]
        if c == "\\":
            s, i = escape(i, False)
            out.append(s)
            continue
        if c == "[":
            j = i + 1
            body = ["["]
            if j < n and pattern[j] == "^":
                body.append("^")
                j += 1
            first = True
            while True:
                if j >= n:
                    fail("unterminated character class")
                ch = pattern[j]
                if ch == "]" and not first:
                    break
                first = False
                if ch == "\\":
                    i = j
                    s, j = escape(j, True)
                    body.append(s)
                elif ch in "[]^":
                    body.append("\\" + ch)
                    j += 1
                elif ch == "-":
                    body.append("-")
                    j += 1
                else:
                    body.append(_lit(ch, True))
                    j += 1
            body.append("]")
            out.append("".join(body))
            i = j + 1
            continue
        if c == "(":
            if pattern.startswith("(?", i):
                for ok in ("(?:", "(?=", "(?!", "(?<=", "(?<!"):
                    if pattern.startswith(ok, i):
                        out.append(ok)
                        i += len(ok)
                        break
                else:
                    fail("unsupported group syntax")
                continue
            out.append("(")
            i += 1
            continue
        if c in ")|":
            out.append(c)
            i += 1
            continue
        if c == ".":
            out.append(r"[\s\S]" if dotall else r"[^\n]")
            i += 1
            continue
        if c == "^":
            out.append(r"(?<![^\n])" if multiline else "^")
            i += 1
            continue
        if c == "$":
            out.append(r"(?=\n|(?![\s\S]))" if multiline else r"(?=\n?(?![\s\S]))")
            i += 1
            continue
        if c in "*+?":
            out.append(c)
            i += 1
            if i < n and pattern[i] == "?":
                out.append("?")  # lazy
                i += 1
            elif i < n and pattern[i] == "+":
                fail("possessive quantifier")
            continue
        if c == "{":
            m = _BRACE.match(pattern, i)
            if m and (m.group(1) or m.group(3)):
                lo, comma, hi = m.group(1), m.group(2), m.group(3)
                out.append("{" + (lo or "0") + ((",") + hi if comma else "") + "}")
                i = m.end()
                if i < n and pattern[i] == "?":
                    out.append("?")
                    i += 1
                elif i < n and pattern[i] == "+":
                    fail("possessive quantifier")
                continue
            out.append("\\{")
            i += 1
            continue
        if c == "}":
            out.append("\\}")
            i += 1
            continue
        out.append(_lit(c, False))
        i += 1
    return "".join(out), js_flags


def _rx(compiled: re.Pattern, name: str) -> dict:
    src, fl = convert_regex(compiled.pattern, compiled.flags, name)
    return {"src": src, "flags": fl}


def _rx_str(pattern: str, flags: int, name: str) -> dict:
    src, fl = convert_regex(pattern, flags, name)
    return {"src": src, "flags": fl}


# --------------------------------------------------------------------------- reading the Python policy

def _load_route_hook():
    path = ROOT / "hooks" / "route_hook.py"
    spec = importlib.util.spec_from_file_location("relay_route_hook_for_export", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _need(module, attr: str):
    if not hasattr(module, attr):
        raise ExportError(f"{module.__name__} has no {attr}: the exporter needs updating")
    return getattr(module, attr)


def _assert_const(func, value, what: str) -> None:
    """Strings and tuples that sit inside a Python function body cannot be imported. The exporter repeats them and
    checks the function still contains them, so a change to the function is noticed (parity then checks behaviour)."""
    consts = []
    for c in func.__code__.co_consts:
        consts.append(c)
        if isinstance(c, frozenset):
            consts.append(tuple(sorted(c)))
    probe = tuple(value) if isinstance(value, (list, tuple, set, frozenset)) else value
    ok = any(c == probe or (isinstance(probe, tuple) and isinstance(c, tuple) and set(c) == set(probe))
             for c in consts)
    if not ok:
        raise ExportError(f"{func.__name__} no longer contains {what} = {value!r}: update export_policy.py")


# Constants that live inside function bodies (learning.categorize / needs_context / looks_big / _effort_full,
# route_hook.lean_ok / decide_ask_mode / plan_options). Numbers (60, 150, 8, 1500, ...) are not reliably kept in a function's
# constants, so only the parity test guards those.
_NUMBER_RE = r"\d[\d,.]*"
_NC_DOC_RE = r"\b(this|that) (?:file|folder|doc|document|screenshot|image|error|code|script|repo)\b"
_NC_ACT_RE = r"\b(install|run|open|move|delete|fix|set up|restart|undo|turn (?:it )?(?:on|off)) "
_BIG_WORDS = 150
_BIG_CATEGORIES = ("coding_agentic", "planning_personal", "analysis_reasoning", "deliverable")


def _snapshot_evidence(store: Path) -> dict:
    """What the learning store has learned, as {"normal": {category: {model: [n, passes]}}, "lean": ...}."""
    store = Path(store)
    if not store.is_file():
        raise ExportError(f"learning store not found: {store}")

    class _ReadOnly(learning.Learning):
        def __init__(self, path: Path):  # no table creation, no WAL switch: the file is never written
            self.path = path
            self.clock = time.time
            self.config = {}
            self._cfg = {}

        def _connect(self):
            uri = store.resolve().as_uri() + "?mode=ro"
            return sqlite3.connect(uri, uri=True, timeout=5)

    ro = _ReadOnly(store)
    try:
        counts = ro._exec("SELECT (SELECT COUNT(*) FROM tasks), (SELECT COUNT(*) FROM outcomes)", fetch=True)[0]
        snap = {}
        for key, lean in (("normal", False), ("lean", True)):
            tally = ro._tally(None, lean=lean)
            snap[key] = {cat: {m: [slot.get(m, [0.0, 0.0])[0], slot.get(m, [0.0, 0.0])[1]]
                               for m in ("haiku", "sonnet")} for cat, slot in tally.items()}
    except sqlite3.Error as e:
        raise ExportError(f"cannot read the learning store {store}: {e}") from e
    return {"store": store.name, "tasks": counts[0], "outcomes": counts[1], **snap}


def _source_hash() -> str:
    h = hashlib.sha256()
    for p in (ROOT / "learning.py", ROOT / "hooks" / "route_hook.py", ROOT / "turn_cost.py"):
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


def build_policy(store: Path = DEFAULT_STORE, config: dict | None = None, now: _dt.datetime | None = None) -> dict:
    rh = _load_route_hook()
    L, T = learning, turn_cost
    config = config or {}
    names: list[tuple[str, str, int]] = []   # every converted pattern, for the node check

    def rx(compiled, name):
        d = _rx(compiled, name)
        names.append((name, d["src"], d["flags"]))
        return d

    def rxs(pattern, flags, name):
        d = _rx_str(pattern, flags, name)
        names.append((name, d["src"], d["flags"]))
        return d

    _assert_const(L.categorize, _NUMBER_RE, "the number pattern")
    _assert_const(L.needs_context, _NC_DOC_RE, "the this/that file pattern")
    _assert_const(L.needs_context, _NC_ACT_RE, "the install/run pattern")
    _assert_const(L.looks_big, _BIG_CATEGORIES, "the big categories")

    rules = {cat: [{"re": rxs(p, re.I, f"rule {cat}[{i}]"), "w": w} for i, (p, w) in enumerate(rs)]
             for cat, rs in L._RULES.items()}
    categorize = {
        "categories": list(L.CATEGORIES),
        "priority": list(L._PRIORITY),
        "rules": rules,
        "chat_words": sorted(L._CHAT_WORDS),
        "word_re": rx(L._WORD_RE, "_WORD_RE"),
        "dev_re": rx(L._DEV_RE, "_DEV_RE"),
        "weak_when_dev": sorted([c, i] for c, i in L._WEAK_WHEN_DEV),
        "skill_cmd_re": rx(L._SKILL_CMD_RE, "_SKILL_CMD_RE"),
        "light_for_skill": sorted(L._LIGHT_FOR_SKILL),
        "calc_re": rx(L._CALC_RE, "_CALC_RE"),
        "number_re": rxs(_NUMBER_RE, 0, "number pattern"),
        "fallback_pc_re": rx(L._FALLBACK_PC, "_FALLBACK_PC"),
        "med_word_re": rx(L._MED_WORD_RE, "_MED_WORD_RE"), "med_word_from": list(L._MED_WORD_FROM),
        "limits": {"chat_len": 60, "chat_words": 6, "word_scan": 200, "max_head": L._MAX_HEAD,
                   "max_tail": L._MAX_TAIL, "dev_scan": 1500, "calc_words": 40, "calc_numbers": 3,
                   "fallback_len": 60, "fallback_words": 12, "max_distinct_hits": 2},
    }
    needs_context = {
        "path_re": rx(L._PATH_RE, "_PATH_RE"), "err_re": rx(L._ERR_RE, "_ERR_RE"),
        "start_follow_re": rx(L._START_FOLLOW_RE, "_START_FOLLOW_RE"), "ref_re": rx(L._REF_RE, "_REF_RE"),
        "pc_re": rx(L._PC_RE, "_PC_RE"), "act_re": rx(L._ACT_RE, "_ACT_RE"),
        "act_personal_re": rx(L._ACT_PERSONAL_RE, "_ACT_PERSONAL_RE"),
        "inline_content_re": rx(L._INLINE_CONTENT_RE, "_INLINE_CONTENT_RE"),
        "doc_re": rxs(_NC_DOC_RE, re.I, "needs_context doc"), "act_verb_re": rxs(_NC_ACT_RE, re.I, "needs_context act"),
        "head": 600, "first_short_words": 4, "later_short_words": 12,
        "max_head": L._MAX_HEAD, "max_tail": L._MAX_TAIL,
    }
    effort = {
        "levels": list(L.EFFORT_LEVELS), "hard_types": sorted(L._HARD_TYPES), "light_types": sorted(L._LIGHT_TYPES),
        "lean_think_types": sorted(L._LEAN_THINK_TYPES), "think_re": rx(L._THINK_RE, "_THINK_RE"),
        "stuck_re": rx(L._STUCK_RE, "_STUCK_RE"), "long_words": 60, "huge_words": 300,
        "cap_haiku": 2, "cap_other": 3, "base": {"haiku": 0, "sonnet": 1, "opus": 2},
        "lean_level_think": 2, "lean_level_other": 1,
    }
    stakes = {"stakes_re": rx(L._STAKES_RE, "_STAKES_RE"), "attach_re": rx(L._ATTACH_RE, "_ATTACH_RE"),
              "attach_min": 3, "big_words": _BIG_WORDS, "big_categories": list(_BIG_CATEGORIES),
              "legal_re": rx(L._LEGAL_RE, "_LEGAL_RE"), "med_risk_re": rx(L._MED_RISK_RE, "_MED_RISK_RE"),
              "short_medical_words": L.SHORT_MEDICAL_WORDS,
              "crisis_re": rx(L._CRISIS_RE, "_CRISIS_RE"), "serious_re": rx(L._SERIOUS_RE, "_SERIOUS_RE"),
              "building_re": rx(L._BUILDING_RE, "_BUILDING_RE")}
    confidence = {
        "prior": L.CONF_PRIOR, "prior_weight": L.CONF_PRIOR_WEIGHT, "decider_defaults": L.DEFAULT_DECIDER,
        "models": list(L.CLAUDE_MODELS), "long_words": 250, "long_penalty": {"haiku": 0.10, "other": 0.03},
        "stakes_penalty": {"haiku": 0.30, "other": 0.15}, "floor": 0.05, "ceil": 0.99,
    }
    route = {
        "conf_ok": _need(rh, "CONF_OK"), "follow_re": rx(_need(rh, "FOLLOW_RE"), "FOLLOW_RE"),
        "follow_max_words": 8, "lean_types": sorted(_need(rh, "LEAN_TYPES")),
        "skill_work_re": rx(_need(rh, "SKILL_WORK_RE"), "SKILL_WORK_RE"), "lean_max_len": 8000,
        "why": dict(_need(rh, "WHY")), "default_why": "of the kind of task", "new_tokens_div": 3,
    }
    prices = {
        "table": T.PRICES, "families": list(T.FAMILIES), "haiku_long_at": T.HAIKU_LONG_AT,
        "new_chat_context": T.NEW_CHAT_CONTEXT, "shared_prefix": T.SHARED_PREFIX, "steps": T.STEPS,
        "output": T.OUTPUT, "lean_system_tokens": T.LEAN_SYSTEM_TOKENS,
        "overrides": config.get("prices") or {},
    }
    evidence = _snapshot_evidence(Path(store))
    now = now or _dt.datetime.now(_dt.timezone.utc)
    return {
        "version": POLICY_VERSION,
        "exported_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source_hash": _source_hash(),
        "space": SPACE_CODEPOINTS,
        "added": {"first": orchestrate.FIRST, "how": orchestrate.HOW},   # what "Add to my message" appends
        "categorize": categorize, "needs_context": needs_context, "effort": effort, "stakes": stakes,
        "confidence": confidence, "route": route, "prices": prices, "evidence": evidence,
        "_patterns": len(names),
    }, names


NODE_CHECK = (
    "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const bad=[];"
    "for(const [n,src,fl] of JSON.parse(s)){try{new RegExp(src,fl)}catch(e){bad.push(n+': '+e.message)}}"
    "if(bad.length){console.error(bad.join('\\n'));process.exit(3)}});"
)


def node_check(names: list[tuple[str, str, str]]) -> bool:
    """Compile every converted pattern with node. Returns False when node is not available."""
    node = shutil.which("node")
    if not node:
        return False
    r = subprocess.run([node, "-e", NODE_CHECK], input=json.dumps(names), capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise ExportError("node cannot compile the converted patterns:\n" + (r.stderr or r.stdout).strip())
    return True


def export(store: Path = DEFAULT_STORE, out: Path = DEFAULT_OUT, config_path: Path = DEFAULT_CONFIG,
           check_node: bool = True, now: _dt.datetime | None = None) -> dict:
    try:
        config = json.loads(Path(config_path).read_text(encoding="utf-8")) if config_path and \
            Path(config_path).is_file() else {}
    except ValueError as e:
        raise ExportError(f"config is not valid JSON: {config_path}: {e}") from e
    policy, names = build_policy(Path(store), config, now)
    if check_node:
        policy["_node_checked"] = node_check(names)
    else:
        policy["_node_checked"] = False
    text = json.dumps(policy, indent=1, ensure_ascii=True)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_text(text + "\n", encoding="utf-8")
    os.replace(tmp, out)
    return policy


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Export Relay's routing policy for the JavaScript engine.")
    ap.add_argument("store", nargs="?", default=str(DEFAULT_STORE), help="learning store to snapshot (read-only)")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--no-node-check", action="store_true")
    a = ap.parse_args(argv)
    try:
        p = export(Path(a.store), Path(a.out), Path(a.config), check_node=not a.no_node_check)
    except ExportError as e:
        print(f"export_policy: FAILED: {e}", file=sys.stderr)
        return 2
    ev = p["evidence"]
    print(f"wrote {a.out}: {p['_patterns']} patterns, snapshot of {ev['tasks']} tasks / {ev['outcomes']} outcomes "
          f"from {ev['store']}, node check {'ok' if p['_node_checked'] else 'skipped'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
