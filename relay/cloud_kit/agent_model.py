"""Relay cloud kit, PreToolUse (matcher Agent): a helper started with no model, or "inherit", gets Sonnet instead of Opus.

Runs only in Claude Code cloud chats (CLAUDE_CODE_REMOTE=true). Leaves alone: a helper whose definition in the repo's
.claude/agents pins a model, built-in helpers, plugin helpers, a model already named, and anything when the user's
recent messages name a model. Gives updatedInput only (no permission decision). Fails open: any problem prints nothing.
"""
KIT_VERSION = 1
import json
import os
import re
import sys

BUILTIN_PINNED = {"explore", "web-fetch", "claude-code-guide", "statusline-setup"}
APP_NOTES = re.compile(r"\A(?:\s*<system-reminder>.*?</system-reminder>)+", re.S)
MODEL_WORD = re.compile(r"\b(opus|sonnet|haiku)\b", re.I)
NOT_TYPED = ("<system-reminder", "<command-", "<local-command", "<task-notification", "<user-prompt-submit-hook",
             "[Relay router]", "Caveat:", "[SYSTEM NOTIFICATION", "Stop hook feedback", "[Request", "<ide_",
             "<cross-session", "This session is being")


def agent_dirs(event):
    dirs = []
    for base in (os.environ.get("CLAUDE_PROJECT_DIR"), event.get("cwd")):
        if base:
            dirs.append(os.path.join(str(base), ".claude", "agents"))
    return dirs


def pinned(stype, event):
    t = (stype or "").strip()
    low = t.lower()
    if low == "fork" or low in BUILTIN_PINNED or ":" in low:
        return True
    if not t or not re.fullmatch(r"[\w.\-]+", t):
        return False
    for d in agent_dirs(event):
        try:
            text = open(os.path.join(d, t + ".md"), encoding="utf-8").read()
        except OSError:
            continue
        head = text.split("---")[1] if text.lstrip().startswith("---") and text.count("---") >= 2 else text[:2000]
        if re.search(r"^\s*model\s*:\s*\S+", head, re.M):
            return True
    return False


def recent_typed(path, count=10):
    found = []
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 600_000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except Exception:
        return ""
    for line in reversed(lines):
        if '"user"' not in line:
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if rec.get("type") != "user" or rec.get("isMeta") or rec.get("isSidechain") or rec.get("isCompactSummary"):
            continue
        c = (rec.get("message") or {}).get("content")
        if isinstance(c, list):
            if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
                continue
            c = "\n".join(str(b.get("text") or "") for b in c if isinstance(b, dict) and b.get("type") == "text")
        if not isinstance(c, str):
            continue
        c = APP_NOTES.sub("", c).strip()
        if c and not c.startswith(NOT_TYPED):
            found.append(c)
            if len(found) == count:
                break
    return "\n".join(found)


def decide(event):
    if event.get("tool_name") != "Agent":
        return None
    ti = event.get("tool_input")
    if not isinstance(ti, dict) or pinned(str(ti.get("subagent_type") or ""), event):
        return None
    model = str(ti.get("model") or "").strip().lower()
    if model and model != "inherit":
        return None
    if MODEL_WORD.search(recent_typed(event.get("transcript_path"))):
        return None
    new = dict(ti)
    new["model"] = "sonnet"
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": new}}


def main():
    if os.environ.get("CLAUDE_CODE_REMOTE") != "true":
        return
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        out = decide(event)
        if out:
            print(json.dumps(out))
    except Exception:
        pass


if __name__ == "__main__":
    main()
