"""Relay cloud kit, UserPromptSubmit: on an Opus chat, suggests handing long, checkable work to one Sonnet helper.

Runs only in Claude Code cloud chats (CLAUDE_CODE_REMOTE=true). Standard library only, no API call: a plain word
heuristic stands in for the level reader the desktop version uses. Fails open: any problem prints nothing.
"""
KIT_VERSION = 1
import json
import os
import re
import sys

APP_NOTES = re.compile(r"<system-reminder\b.*?</system-reminder>", re.S)
MIN_WORDS = 60
NOT_TYPED = ("Stop hook feedback", "Caveat:", "This session is being continued", "Message from another", "> ")
OWN_CHOICE = re.compile(r"\b(opus|sonnet|haiku|fable)\b|\b(no|without|don'?t use|do not use)\b[^.\n]{0,25}\b(sub-?agents?|helpers?)\b"
                        r"|\bdo it yourself\b", re.I)
WORK = re.compile(r"\b(build|implement|add|refactor|write|fix|migrate|create|convert|update|rename|port)\b", re.I)
RISKY = re.compile(r"\b(security|vulnerabilit\w+|secrets?|credentials?|passwords?|production|prod|delete all|drop table|"
                   r"force[- ]push)\b", re.I)
OPEN = re.compile(r"\b(design|look and feel|polish|beautiful|nicest|brainstorm|ideas?|tone|wording|copy)\b", re.I)
NOTE = ("[Relay handoff] This message reads as long work whose result can be checked. Find the cause and make the "
        "decisions here. Once what is left is decided and would still take many steps, hand it to one helper on Sonnet "
        "(Agent with model \"sonnet\") instead of doing every step here: give it the goal, the exact files and places, "
        "the decisions, the limits and how to check it, in a self-contained brief. Then read what it changed, run the "
        "check once and fix small faults yourself. Keep it here if few steps are left, if the brief would need most of "
        "this chat, if it is risky, or if how good it looks or reads is what matters. Ignore this if you are on Sonnet "
        "or Haiku. It is your call; do not mention this note.")


def last_model(path):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 400_000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except Exception:
        return ""
    for line in reversed(lines):
        if '"model"' not in line:
            continue
        try:
            m = (json.loads(line).get("message") or {}).get("model")
        except Exception:
            continue
        if m and not str(m).startswith("<"):
            return str(m)
    return ""


def wanted(text):
    return (len(text.split()) >= MIN_WORDS and bool(WORK.search(text)) and not RISKY.search(text)
            and not OPEN.search(text))


def main():
    if os.environ.get("CLAUDE_CODE_REMOTE") != "true":
        return
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        text = APP_NOTES.sub("", str(event.get("prompt") or "")).strip()
        if text.startswith(("/", "<", "[") + NOT_TYPED) or OWN_CHOICE.search(text) or not wanted(text):
            return
        model = last_model(event.get("transcript_path"))
        if model and "opus" not in model.lower():
            return
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": NOTE}}))
    except Exception:
        pass


if __name__ == "__main__":
    main()
