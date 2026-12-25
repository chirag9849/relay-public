"""UserPromptSubmit hook: suggest handing decided work to one Sonnet helper, or set the level 3 bar (rule 173).

On an Opus chat, asks level.read() what the message wants. When the work is long, checkable (level 1 or 2) and not risky,
adds a short note: once the rest is decided, hand it to one `builder` helper and check the result. The note suggests and
Claude decides (rule 121). On specified code Sonnet matched Opus at about half the cost; on open work it did not, so
open work (level 3) is never suggested and gets the BAR note instead (config `helpers.bar`). Skips messages that name a model
or ask for no helpers, short replies and slash commands. Logs counts only, no text. Config `helpers.handoff` (default true). Fails open: any error prints nothing.
Also (13 Dec 2026) the HABITS note, any model, once per chat and again after each compaction: write what is known into
helper briefs, combine checks, do not reopen files (config `helpers.habits`, default true).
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


# 13 Dec 2026 (owner: "the orchestrator gives a little more information, and the helper agent just does the job
# without much reading"): once per chat, and again after each compaction, any model. Config helpers.habits (default true).
HABITS = (
    "[Relay helpers] When you start a helper, put what you already know into its brief: the goal, the exact files "
    "and lines, what is decided and how to check it, so it reads little and does not search again. Combine independent "
    "checks into one step or one helper, and do not open again a file you already read in this chat. Do not mention "
    "this note."
)
HABITS_DIR = "helper_habits"
PUSH_DIR = "offload_push_note"      # which chats already hold the full push note
COMPACT_MARK = b'"isCompactSummary":true'
STATE_DAYS = 30


def _data_dir() -> Path:
    return Path(os.environ.get("RELAY_DATA_DIR") or (ROOT / "data"))


def _fresh(event: dict, name: str, now: float | None = None) -> bool | None:
    """True on the first call for a chat and on the first one after each compaction, else False; None without a chat id.
    One small file per chat (data/<name>/<session>.json: how far the transcript was read, no text), and only the
    transcript bytes added since are read. May raise: the callers decide what an error means."""
    sid = re.sub(r"[^\w.-]", "_", str(event.get("session_id") or ""))[:80]
    if not sid:
        return None
    folder = _data_dir() / name
    state = folder / (sid + ".json")
    path = Path(str(event.get("transcript_path") or ""))
    size = path.stat().st_size if path.is_file() else 0
    try:
        seen = int(json.loads(state.read_text(encoding="utf-8")).get("offset", 0))
    except (OSError, ValueError, AttributeError):
        seen = None
    due = seen is None
    if not due and size > seen:
        with path.open("rb") as f:
            f.seek(max(0, seen - len(COMPACT_MARK)))
            due = COMPACT_MARK in f.read().replace(b'": ', b'":')
    if seen is not None and size < seen:
        due = True                               # a new transcript under the same id: treat as a new chat
    folder.mkdir(parents=True, exist_ok=True)
    tmp = state.with_suffix(".tmp")
    tmp.write_text(json.dumps({"offset": size}), encoding="utf-8")
    os.replace(tmp, state)
    if due:
        _prune(folder, time.time() if now is None else now)
    return due


def habits_note(event: dict, config: dict, now: float | None = None) -> str | None:
    """HABITS on the first typed message of a chat and on the first one after each compaction (_fresh), else None.
    Never raises."""
    try:
        if ((config or {}).get("helpers") or {}).get("habits") is False:
            return None
        text = typed_text(event.get("prompt"))
        if not text or _app_text(text):
            return None
        due = _fresh(event, HABITS_DIR, now)
        return HABITS if due else None
    except Exception:
        return None


def _prune(folder: Path, now: float) -> None:
    for f in folder.glob("*.json"):
        try:
            if now - f.stat().st_mtime > STATE_DAYS * 86400:
                f.unlink()
        except OSError:
            pass


def typed_text(prompt: str) -> str:
    return re.sub(r"<system-reminder\b.*?</system-reminder>", "", str(prompt or ""), flags=re.S).strip()


def _app_text(text: str, heads: tuple = ("/", "<")) -> bool:
    """A slash command or something the app wrote. A message that begins with pasted text starts with "<" too, and it is
    his (as route_hook reads it)."""
    return text.startswith(heads) and not text.startswith("<pasted_content")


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
    if len(text) < MIN_CHARS or _app_text(text, ("/", "<", "[") + NOT_TYPED) or OWN_CHOICE.search(text):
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
        if not text or _app_text(text, ("/", "<", "[") + NOT_TYPED):
            return None
        if config is not None and not _offload_may_be_on(config):
            return None
        import offload
        brain = free_brain_note(text, config, offload)
        if brain:                                 # rule 238: the named pieces of THIS message, not the general list
            return brain
        note = offload.hint(text, cfg=config, reading=full_reading(reading))
        if note:                                  # the visible log (13 Dec 2026): which note, never the message
            kind = offload.note_kind(config)
            offload.log_event("note", note=kind)
            if kind == "push" and _already_said(event):
                return offload.NOTE_PUSH_AGAIN
        return note
    except Exception:
        return None


def _already_said(event: dict) -> bool:
    """True when this chat already holds the full push note (given before, no compaction since). An error or a missing
    chat id reads as no, so the full note is given."""
    try:
        return _fresh(event, PUSH_DIR) is False
    except Exception:
        return False


def free_brain_note(text: str, config: dict | None, offload_mod) -> str | None:
    """The free brain's directive note for this Code tab message (rule 238), or None: switched on, offload active
    and the message has a self-contained piece ("part") or is a whole standalone question ("free"). Pure CPU, no
    network; never raises. The generic offload note stays the fallback for every other message."""
    try:
        if not ((config or {}).get("free_brain") or {}).get("enabled") is True:
            return None
        import free_brain
        d = free_brain.decide(text, "code", cfg=config)
        note = free_brain.hook_note(d, config, offload_mod.active(config))
        if note:
            offload_mod.log_event("note", note="brain_" + d.get("verdict", ""))
        return note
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
        habits = habits_note(event, config)
        if habits:
            note = (habits + "\n\n" + note) if note else habits
        if note:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": note}}))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
