"""Relay cloud kit, UserPromptSubmit: adds a short "[Relay router]" note with the model Relay would pick.

Runs only in Claude Code cloud chats (CLAUDE_CODE_REMOTE=true); local chats already have the full Relay.
Standard library only. Fails open: any problem prints nothing. It cannot switch models (that needs the desktop mod).
Optional Haiku check for unclear messages, only if RELAY_ANTHROPIC_API_KEY is set (ANTHROPIC_API_KEY is never read),
with a small spend cap kept in a temp file.
"""
KIT_VERSION = 2
import json
import os
import re
import sys
import tempfile
import urllib.request

APP_NOTES = re.compile(r"\A(?:\s*<system-reminder>.*?</system-reminder>)+", re.S)
CHAT_WORDS = frozenset("hi hello hey thanks thank you ok okay yes no yep sure cool great nice done continue go ahead "
                       "next please sorry good morning".split())
DEV = re.compile(r"\b(code|coding|bug|debug\w*|function|script|refactor\w*|implement\w*|build|repo|test|tests|commit|"
                 r"error|traceback|stack trace|api|class|module|compile|deploy\w*|migration|sql|python|javascript|"
                 r"typescript|html|css|json|config|install)\b", re.I)
STAKES = re.compile(r"\b(security (?:holes?|audit|review|vulnerabilit\w+|flaws?|risks?|issues?)|vulnerabilit(?:y|ies)|"
                    r"sql injection|xss|csrf|pen(?:etration)?[- ]?tests?|leaked (?:secrets?|keys?|credentials?|tokens?)|"
                    r"hard-?coded (?:secrets?|api keys?|keys?|credentials?|passwords?|tokens?)|rotate (?:the |my |all )?"
                    r"(?:api )?(?:keys?|secrets?|credentials?|tokens?)|due diligence|term sheet|final submission|"
                    r"graded|cover letters?|investment (?:note|memo))\b", re.I)
MEDICAL = re.compile(r"\b(chest pain|can'?t breathe|cannot breathe|overdose|suicid\w*|unconscious|severe bleeding|"
                     r"poison\w*|stroke symptoms|allergic reaction)\b", re.I)
LIGHT = re.compile(r"^\W*(translate|rewrite|reword|proofread|summari[sz]e|what is|what's|who is|define|spell)\b", re.I)
NAMES = {"haiku": "Haiku", "sonnet": "Sonnet", "opus": "Opus"}
CAP_USD = 0.25          # per container
CALL_USD = 0.003        # worst case per Haiku call


def typed(prompt):
    return APP_NOTES.sub("", str(prompt or "")).strip()


def rules(text):
    """(category, model, effort, why)"""
    words = re.findall(r"[a-z']+", text[:200].lower())
    n = len(text.split())
    if MEDICAL.search(text):
        return "medical", "opus", "high", "this sounds medically serious"
    if STAKES.search(text):
        return "high_stakes", "opus", "high", "quality or security decides"
    if len(text) <= 60 and words and len(words) <= 6 and all(w in CHAT_WORDS for w in words):
        return "chat", "haiku", "low", "short reply"
    dev = bool(DEV.search(text[:1500]))
    if dev and n > 150:
        return "coding_big", "opus", "high", "long many-part build or analysis"
    if dev:
        return "coding", "sonnet", "medium", "code work"
    if LIGHT.search(text) and n <= 80:
        return "light", "haiku", "low", "simple rewrite or lookup"
    if n <= 25:
        return "chat", "sonnet", "low", "short question"
    return "other", "sonnet", "medium", "general request"


def _spent_path():
    return os.path.join(tempfile.gettempdir(), "relay_cloud_spend.json")


def haiku_pick(text):
    """Ask Haiku about an unclear message. Only with RELAY_ANTHROPIC_API_KEY and under the container cap."""
    key = os.environ.get("RELAY_ANTHROPIC_API_KEY", "").strip()
    if not key:
        return None
    try:
        spent = float(json.load(open(_spent_path())).get("usd", 0))
    except Exception:
        spent = 0.0
    if spent + CALL_USD > CAP_USD:
        return None
    # Haiku 5.5 thinks unless told not to, and 30 tokens leave no room for it
    body = {"model": "claude-haiku-5-5", "max_tokens": 30, "thinking": {"type": "disabled"},
            "system": "Pick the cheapest Claude model that can do the user's request well. Answer only: "
                      "<haiku|sonnet|opus> <low|medium|high>",
            "messages": [{"role": "user", "content": "<request>\n" + text[:2000] + "\n</request>"}]}
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", json.dumps(body).encode(),
                                 {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with open(_spent_path(), "w") as f:
            json.dump({"usd": spent + CALL_USD}, f)
        with urllib.request.urlopen(req, timeout=2.5) as r:
            blocks = json.load(r)["content"]
        out = "".join(b.get("text", "") for b in blocks if b.get("type") == "text").lower()
    except Exception:
        return None
    m = re.search(r"\b(haiku|sonnet|opus)\b\W+(low|medium|high)", out)
    return (m.group(1), m.group(2)) if m else None


def note(text):
    cat, model, effort, why = rules(text)
    if cat == "other" and len(text) >= 200:
        got = haiku_pick(text)
        if got:
            model, effort, why = got[0], got[1], "Haiku check"
    extra = ""
    if model in ("haiku", "sonnet"):
        extra = (f" If part of the work is heavy and self-contained, run that part with a subagent on {NAMES[model]} "
                 f"(Agent with model \"{model}\") and check it; otherwise do it yourself.")
    return (f"[Relay router] task #cloud | type: {cat} | Relay's pick: {NAMES[model]}, effort {effort} ({why}). "
            f"Whichever model you are, answer normally with no Relay calls, and do not suggest switching models.{extra}")


def main():
    if os.environ.get("CLAUDE_CODE_REMOTE") != "true":
        return
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        text = typed(event.get("prompt"))
        if not text or text.startswith(("<", "[", "/")):
            return
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": note(text)}}))
    except Exception:
        pass


if __name__ == "__main__":
    main()
