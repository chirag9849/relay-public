"""UserPromptSubmit hook: bring changes to the global CLAUDE.md into chats that were already open.

Claude Code reads ~/.claude/CLAUDE.md only when a chat starts, but hooks reload live. So on each prompt this
checks whether CLAUDE.md changed since the chat last saw it; if so it adds the current text once as context.
A chat with no record yet counts as having seen the version that existed when its transcript was created.
Fails open: any error prints nothing and exits 0. Standard library only.
"""
import hashlib
import json
import os
import sys
from pathlib import Path

HOME = Path(os.path.expanduser("~")) / ".claude"
RULES = HOME / "CLAUDE.md"
STATE = HOME / "hooks" / "live_rules_state.json"
MAX_SESSIONS = 300


def load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(path: Path, state: dict) -> None:
    if len(state) > MAX_SESSIONS:
        for key in sorted(state, key=lambda k: state[k].get("t", 0))[: len(state) - MAX_SESSIONS]:
            state.pop(key, None)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, path)


def decide(event: dict, rules_path: Path, state: dict, now: float) -> str | None:
    """The context to add for this prompt, or None. Updates `state` in place."""
    sid = str(event.get("session_id") or "")
    if not sid or not rules_path.exists():
        return None
    text = rules_path.read_text(encoding="utf-8")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    rec = state.get(sid)
    if rec is None:
        started = None
        tp = event.get("transcript_path")
        if tp:
            try:
                started = os.path.getctime(tp)
            except OSError:
                started = None
        changed_after_start = started is not None and rules_path.stat().st_mtime > started
        state[sid] = {"h": digest, "t": now}
        if not changed_after_start:
            return None
    elif rec.get("h") == digest:
        rec["t"] = now
        return None
    state[sid] = {"h": digest, "t": now}
    return ("Your global instructions (~/.claude/CLAUDE.md) changed after this chat started. "
            "Follow this current version from now on; it replaces the copy loaded at the start:\n\n" + text)


def main() -> None:
    try:
        event = json.loads(sys.stdin.read() or "{}")
        state = load_state(STATE)
        import time
        ctx = decide(event, RULES, state, time.time())
        save_state(STATE, state)
        if ctx:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": ctx}}))
    except Exception:
        pass


if __name__ == "__main__":
    main()
