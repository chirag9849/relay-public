"""UserPromptSubmit hook: suggest handing decided work to one Sonnet helper, or set the level 3 bar (rule 173).

On an Opus chat, asks level.read() what the message wants. When the work is long, checkable (level 1 or 2) and not risky,
adds a short note: once the rest is decided, hand it to one `builder` helper and check the result. The note suggests and
Claude decides (rule 121). On specified code Sonnet matched Opus at about half the cost; on open work it did not, so
open work (level 3) is never suggested and gets the BAR note instead (config `helpers.bar`). Skips messages that name a model
or ask for no helpers, short replies and slash commands. Logs counts only, no text. Config `helpers.handoff` (default true). Fails open: any error prints nothing.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

if sys.platform == "darwin":   # python.org Python has no CA bundle: use the one the installer exported (no-op elsewhere)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        import macos_ssl
        macos_ssl.ensure_ca()
    except Exception:
        pass


ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "hooks") not in sys.path:
    sys.path.insert(0, str(ROOT / "hooks"))

NOT_TYPED = ("Stop hook feedback", "Caveat:", "This session is being continued", "Message from another", "> ")
MIN_CHARS = 60                  # shorter messages are replies, questions or go-aheads
OWN_CHOICE = re.compile(r"\b(opus|sonnet|haiku|fable)\b|\b(no|without|don'?t use|do not use)\b[^.\n]{0,25}\b(sub-?agents?|helpers?)\b"
                        r"|\bdo it yourself\b", re.I)
NOTE = (
    "[Relay handoff] This message reads as long work whose result can be checked. Find the cause and make the decisions "
    "here. Once what is left is decided and would still take many steps, hand it to one `builder` helper (Sonnet) instead "
    "of doing every step here: give it the goal, the exact files and places, the decisions, the limits and how to check "
    "it, in a self-contained brief. Then read what it changed, run the check once and fix small faults yourself. Keep it "
    "here if few steps are left, if the brief would need most of this chat, if it is risky, or if how good it looks or "
    "reads is what matters. Ignore this if you are on Sonnet or Haiku. It is your call; do not mention this note."
)

# Rule 173, the 0 to 3 level: 3 means how good it is decides. Blind test on three open tasks (29 Nov): about +6 of 100
# with both judges, first in 5 of 6 rankings, 14% more cost; inside the noise of one run each.
BAR = (
    "[Relay level] Level 3 of 3: how good it looks or reads is what decides here. Before finishing, look at your result as "
    "the person asking would, name its two weakest points to yourself and fix them. Do not mention this note."
)


def typed_text(prompt: str) -> str:
    return re.sub(r"<system-reminder\b.*?</system-reminder>", "", str(prompt or ""), flags=re.S).strip()


def wanted(got: dict | None) -> bool:
    """Long, checkable, not risky. `specified` is not asked: most work gets specified only once the cause is found
    (3 to 7 of 204 real messages were specified when sent), and the note says to hand over at that point."""
    return bool(got and got.get("big") is True and got.get("risky") is False and int(got.get("level") or 3) <= 2)


def _case(event: dict, text: str):
    import followup
    path = Path(str(event.get("transcript_path") or ""))
    return followup.read_case(path, text, 0) if path.is_file() else None


def _log(row: dict) -> None:
    data = Path(os.environ.get("RELAY_DATA_DIR") or (ROOT / "data"))
    try:
        with open(data / "handoff.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass                                       # the note matters more than the count


def decide(event: dict, config: dict, read, case=_case, model=None) -> tuple[str | None, dict | None]:
    """(note or None, what level.read said). `read(text, case, config)` and `model` are passed in by the tests."""
    if (config.get("helpers") or {}).get("handoff") is False:
        return None, None
    text = typed_text(event.get("prompt"))
    if len(text) < MIN_CHARS or text.startswith(("/", "<", "[") + NOT_TYPED) or OWN_CHOICE.search(text):
        return None, None
    if model is None:
        from turn_done_hook import last_model
        model = last_model(event.get("transcript_path"), lean_is_none=True) or ""
    if model and "opus" not in model.lower():
        return None, None                          # on Sonnet or Haiku a Sonnet helper saves nothing
    got = read(text, case(event, text), config)
    if wanted(got):
        return NOTE, got
    if got and got.get("level") == 3 and (config.get("helpers") or {}).get("bar") is not False:
        return BAR, got
    return None, got


def _offload_may_be_on(config: dict) -> bool:
    """Cheap check before offload.py is imported: switched on in the settings, or `relay offload on|off` was used."""
    if ((config.get("offload") or {}).get("enabled")) is True:
        return True
    return (Path(os.environ.get("RELAY_DATA_DIR") or (ROOT / "data")) / "offload.json").is_file()


def full_reading(got) -> dict | None:
    """The hook's level reading when it is a real one (a whole-number level 1 to 3 and a true / false risky flag),
    else None. Anything else must not widen the offload note (offload_plan.allows)."""
    if (isinstance(got, dict) and type(got.get("level")) is int and got.get("level") in (1, 2, 3)
            and isinstance(got.get("risky"), bool)):
        return got
    return None


def offload_note(event: dict, config: dict | None = None, reading: dict | None = None) -> str | None:
    """The free-offload note (offload.hint), any chat model. None when offload is off or has no key, the message is
    a slash command or a reply, or shows no offloadable work. With the hook's config given, offload.py is not even
    imported while offload was never switched on (no cost on each message). `reading` is this hook's own level
    reading (Opus chats only); only a smaller plan (offload_plan.py) uses it, and no call is made for it. Without a
    full reading (a level and a risky flag) nothing is handed on, so a smaller plan then adds nothing: a Sonnet or
    Haiku chat, a named model, a sensitive message, no key, the budget used up or a timeout all behave as plan
    "max20". Never raises."""
    try:
        text = typed_text(event.get("prompt") or "")
        if not text or text.startswith(("/", "<", "[") + NOT_TYPED):
            return None
        if config is not None and not _offload_may_be_on(config):
            return None
        import offload
        return offload.hint(text, cfg=config, reading=full_reading(reading))
    except Exception:
        return None


def main() -> int:
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        import pause
        if pause.is_paused():
            return 0
        import config_file                       # config.json with config.local.json over it, as the server reads it
        config = config_file.load(ROOT, strict=False)
        import level
        note, got = decide(event, config, level.read)
        if got:
            _log({"ts": round(time.time()), "session": event.get("session_id"), "note": bool(note), "usd": got.get("usd"),
                  **{k: got.get(k) for k in ("level", "specified", "big", "risky")}})
        extra = offload_note(event, config, got)  # free offload (2 Dec 2026): None unless switched on with a key
        if extra:
            note = (note + "\n\n" + extra) if note else extra
        if note:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": note}}))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
