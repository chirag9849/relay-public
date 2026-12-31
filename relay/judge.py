"""What is left of Relay's answer judge (rule 109). The paid checks are over for good (learning.closed): nothing
here calls an API or spends.

Kept: the record of the pick shown on a chip (note_shown, shown_pick, code_pick: a hash of the text, never the text),
which lines he typed (typed_text), and the Relay server's Worker, which deletes waiting
Chat tab texts after 3 days, reads the owner's remote switch and rewrites the per-message stats (msg_stats.py).
Python standard library only.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

import budget
import filelock
import learning_switch

if sys.platform == "darwin":   # python.org Python has no CA bundle: use the one the installer exported (no-op elsewhere)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import macos_ssl
        macos_ssl.ensure_ca()
    except Exception:
        pass


LOCK_NAME = "judge.lock"             # held by the one stats pass that may run
DEFAULTS = {"tick_s": 30, "interval_s": 600}
FAMILIES = ("haiku", "sonnet", "opus")
# an invoked or typed command only, never a mention of one (a summary quoting it marked a chat private, 28 Nov)
PRIVATE_RE = re.compile(r"(?:^|<command-name>)\s*/(asha|meera)-mode\b", re.I | re.M)
SHOWN_NAME = "shown_picks.json"
SHOWN_MAX = 2000
SHOWN_BEFORE_S, SHOWN_AFTER_S = 3600, 60             # the chip asks while he types; the task is logged when he sends
_SHOWN_LOCK = threading.Lock()
_KEPT: dict = {}
# the app puts its own note in front of some of his messages (the same pattern as hooks/route_hook.py, tested)
APP_NOTES_RE = re.compile(r"\A(?:\s*<system-reminder>.*?</system-reminder>)+", re.S)


def opts(cfg: dict | None) -> dict:
    out = dict(DEFAULTS)
    out.update(((cfg or {}).get("judge") or {}))
    return out


def _data_dir(data_dir=None) -> Path:
    return Path(data_dir) if data_dir is not None else budget.data_dir()


def family(model) -> str | None:
    m = str(model or "").lower()
    return next((f for f in FAMILIES if f in m), None)


@contextlib.contextmanager
def only_one(data_dir, name: str = LOCK_NAME):
    """True for the one process that holds this lock file now, so two passes never write the stats at once. Windows
    releases the lock if that process dies."""
    folder = _data_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / name, "a+b") as f:
        f.seek(0)
        try:
            filelock.try_lock(f)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            filelock.unlock(f)


def _read_lines(p: Path) -> list[dict]:
    """The dict on each line of a .jsonl file; [] when it cannot be read."""
    try:
        rows = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for r in rows:
        try:
            d = json.loads(r)
            if isinstance(d, dict):
                out.append(d)
        except ValueError:
            pass
    return out


def _texts(content) -> tuple[list[str], bool]:
    """(text parts, has a tool result) of a message's content."""
    if isinstance(content, str):
        return [content], False
    texts, tool = [], False
    for b in content if isinstance(content, list) else []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "text" and b.get("text"):
            texts.append(str(b["text"]))
        elif b.get("type") == "tool_result":
            tool = True
    return texts, tool


def _queued(d: dict) -> str | None:
    """A message he sent while Claude was still working (a queued_command attachment); not a helper's report."""
    att = d.get("attachment") if d.get("type") == "attachment" else None
    if (not isinstance(att, dict) or att.get("type") != "queued_command" or att.get("isMeta")
            or att.get("commandMode", "prompt") != "prompt"):
        return None
    p = att.get("prompt")
    text = "\n".join(_texts(p)[0]) if isinstance(p, list) else str(p or "")
    return text.strip() or None                          # raw: the private-chat check must see all of it


def typed_text(text: str) -> str:
    """What he typed in a user message, "" for an app line: the rule of hooks/route_hook.py. The app's leading notes
    are cut off; a message that is only a pasted block starts with "<" too, and it is his."""
    text = APP_NOTES_RE.sub("", text).strip()
    if text.startswith("[SYSTEM") or (text.startswith("<") and not text.startswith("<pasted_content")):
        return ""
    return text


def _typed(d: dict) -> str | None:
    """The text of a line he typed as a new message, or None. The app's summary of a long chat is not one."""
    msg = d.get("message")
    if (d.get("type") != "user" or d.get("isMeta") or d.get("isSidechain") or d.get("isCompactSummary")
            or not isinstance(msg, dict)):
        return None
    texts, tool = _texts(msg.get("content"))
    return None if tool else typed_text("\n".join(texts)) or None


def prompt_key(text) -> str:
    return hashlib.sha256(" ".join(str(text or "").split()).encode("utf-8", "replace")).hexdigest()


def _kept(p: Path, read) -> list:
    """read(p), kept until the file changes: a stats pass asks for the same rows once per message. Callers add to the
    list they get, never change a row in it."""
    try:
        st = p.stat()
    except OSError:
        return []
    now = (st.st_mtime_ns, st.st_size, st.st_ino)
    got = _KEPT.get(p)
    if got and got[0] == now:
        return list(got[1])
    rows = read(p)
    if rows:                                    # an empty answer may be a file that was busy: asked again
        _KEPT[p] = (now, rows)
    return list(rows)


def _shown_rows(data_dir) -> list:
    def read(p):
        try:
            rows = json.loads(p.read_text(encoding="utf-8"))
            return rows if isinstance(rows, list) else []
        except (OSError, ValueError):
            return []
    return _kept(_data_dir(data_dir) / SHOWN_NAME, read)


def _write_shown(data_dir, rows: list) -> None:
    """Under _SHOWN_LOCK. What was written is kept as read, so the next answer does not parse 370 KB again."""
    rows = rows[-SHOWN_MAX:]
    p = _data_dir(data_dir) / SHOWN_NAME
    tmp = p.with_suffix(".tmp")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(json.dumps(rows), encoding="utf-8")
    st = tmp.stat()                              # the same time, size and file number after the rename
    os.replace(tmp, p)
    _KEPT[p] = ((st.st_mtime_ns, st.st_size, st.st_ino), rows)


def note_shown(data_dir, text, pick, surface: str, now: float, picker=None, first: bool = False, pasted_chars=0,
               effort=None, fable=None) -> None:
    """The server calls this with each /route answer: a hash of the typed text, the pick the chip got (and its effort,
    from 4 Dec 2026), and the picker in use.

    `fable` (4 Dec 2026, rule 221): the effort of a Fable suggestion that was on the chip. `pick` and `effort` are then
    still the router's own Opus pick, the one Fable was shown in place of. So "pick" is always one of the three
    FAMILIES, every reader of this log counts the row exactly as it would with the Fable switch off, and only the
    extra field says that Fable was on screen."""
    if pick not in FAMILIES or not str(text or "").strip():
        return
    with _SHOWN_LOCK:
        rows = _shown_rows(data_dir)
        row = {"k": prompt_key(text), "pick": pick, "surface": str(surface), "ts": now, "picker": picker, "first": first}
        if effort:
            row["effort"] = str(effort)
        if fable:
            row["fable"] = str(fable)
        if pasted_chars and pasted_chars > 0:
            row["pasted_chars"] = int(pasted_chars)
        rows.append(row)
        _write_shown(data_dir, rows)


def shown_row(data_dir, text, surfaces: tuple, at: float) -> dict | None:
    """note_shown's last row for exactly this message (spacing aside) around the time it was sent, or None."""
    key = prompt_key(text)
    for r in reversed(_shown_rows(data_dir)):
        if (isinstance(r, dict) and r.get("k") == key and r.get("surface") in surfaces
                and at - SHOWN_BEFORE_S <= float(r.get("ts") or 0) <= at + SHOWN_AFTER_S):
            return r
    return None


def shown_pick(data_dir, text, surfaces: tuple, at: float) -> str | None:
    """The chip's last pick for exactly this message around the time it was sent, or None."""
    return (shown_row(data_dir, text, surfaces, at) or {}).get("pick")


def route_pick(row) -> str | None:
    """What a v5_routes.jsonl row says was picked: kept_model (a short reply kept on the chat's model, what the person
    really got) first, then rec (what v5 picked)."""
    for key in ("kept_model", "rec"):
        if isinstance(row, dict) and row.get(key) in FAMILIES:
            return row[key]
    return None


def code_pick(data_dir, routed_to, text, at: float, task=None, learn=None) -> tuple[str | None, str | None]:
    """(Relay's pick for a Code turn, where it was recorded), or (None, None) when unknown. "hook" and "chip": he saw
    it. "route": he did not, but Relay worked it out as the message was sent, before the reply ran (v5_routes.jsonl,
    only rows that log the final pick, "rec"). With learn, the pick_shown row (pick_record.py, 4 Dec 2026) comes first:
    "record" when it was on screen, "unseen" when it was only worked out."""
    if learn is not None and task is not None:
        try:
            import pick_record
            rec = pick_record.get(learn, task)
        except Exception:
            rec = None
        if rec and rec.get("pick") in FAMILIES and rec.get("shown"):
            return rec["pick"], "record"
    else:
        rec = None
    if routed_to in FAMILIES:
        return routed_to, "hook"
    got = shown_pick(data_dir, text, ("code",), at)
    if got:
        return got, "chip"
    if rec and rec.get("pick") in FAMILIES:
        return rec["pick"], "unseen"
    if task is not None:
        for r in reversed(_kept(_data_dir(data_dir) / "v5_routes.jsonl", _read_lines)):
            if r.get("task") == task and r.get("surface") == "code" and route_pick(r):
                return route_pick(r), "route"
    return None, None


MODEL_ID = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-6", "opus": "claude-opus-5-6"}


def _chats():
    import chat_capture                                 # it imports judge, so not at the top
    return chat_capture


class Worker(threading.Thread):
    """In the Relay server: every tick_s it deletes old Chat tab texts, and every interval_s it rewrites the
    per-message stats (msg_stats.py reads every chat file, about 7 s on 28 Nov). run() never raises."""

    def __init__(self, data_dir, learn_factory, config_fn, gate=None):
        super().__init__(daemon=True, name="relay-judge")
        self.data_dir, self.learn_factory, self.config_fn = data_dir, learn_factory, config_fn
        self.gate = gate                    # returns a reason when Relay is switched off (activation): no round then
        self.stop = threading.Event()
        self.last_stats = float("-inf")

    def purge_chats(self, now: float | None = None) -> None:
        if (Path(self.data_dir) / "chat_turns").is_dir():
            _chats().purge(self.data_dir, time.time() if now is None else now)   # never longer than 3 days

    def tick(self, cfg, now: float | None = None) -> None:
        now = time.time() if now is None else now
        self.purge_chats(now)
        if now - self.last_stats >= float(opts(cfg)["interval_s"]):
            self.last_stats = now
            try:
                import msg_stats                   # the per-message stats for his Relay page
            except ImportError:
                return                             # a friend's pack has no stats page
            msg_stats.update(self.data_dir, self.learn_factory())

    def run(self):
        delay = float(DEFAULTS["tick_s"])
        self.last_stats = time.time()       # the first stats pass reads every logged chat: not right after a start
        while not self.stop.wait(delay):
            try:
                cfg = self.config_fn()
                delay = float(opts(cfg)["tick_s"])
                self.purge_chats()                      # also while switched off: no round runs then
                if not (self.gate and self.gate()):
                    learning_switch.refresh(self.data_dir)      # at most one fetch an hour, in this thread
                    self.tick(cfg)
            except Exception:
                pass
