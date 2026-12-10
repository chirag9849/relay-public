"""Chat tab turns on claude.ai and the desktop app (design decision: the Chat tab is audited too).

Those surfaces have no transcript on this PC, so the Brave extension and the desktop helper post each finished turn
to the local server (POST /chat_turn, which calls handle()). The turn is recorded in learning.db (source chat-web
or chat-desktop, no prompt text there), and when it can be judged its text waits in data/chat_turns/<id>.json for
judge.run_once, which checks it like a Code turn that used no tools. The text never leaves this PC except in the
judge's own API call (and, only once the sharing notice was shown, message_share.py), is deleted right after that, and after MAX_AGE_S at the latest.

Nothing at all is kept here (no text, no task) while Relay is paused or judging is off, for text privacy.py flags, and
for a chat someone else is using (/asha-mode, /meera-mode: the whole chat from then on). Separately, every turn that is not from a
temporary chat or a chat someone else uses is appended to Chat Search's inbox (chatsearch_bridge.py), judged or not.
Counted but not judged (a task, no text): a short acknowledgement, an unknown model or fable, a turn with a file
whose contents could not be read (a replay without the file would not be fair, so it must not move any pick), and a
reply that was stopped (the sender says unfinished) or ends in an error. A turn whose attachments were read must
carry their contents in prompt or context.

Relay's pick (tasks.routed_to) is the one on screen when he sent the message, which the sender says ("shown": a
model or "none"). A sender that does not say gets the one the chip showed for that exact message
(judge.shown_pick); without either the pick stays unknown. tasks.suggested holds what the same routing code picks
now, worked out without a paid call. A dislike carries no task id: dislike() records it on the turn that ended just
then. Python standard library only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

import judge

ROOT = Path(__file__).resolve().parent
SURFACES = {"web": ("chat-web", ("extension",)), "desktop": ("chat-desktop", ("desktop",))}  # source, /route names
MODELS = ("haiku", "sonnet", "opus", "fable")
DIR_NAME = "chat_turns"
STATE_NAME = "chat_capture.json"
MAX_AGE_S = 3 * 86400
SEEN_KEEP_S = 7 * 86400
SEEN_MAX, EXCLUDED_MAX = 5000, 500
DISLIKE_BEFORE_S, DISLIKE_AFTER_S = 5, 15   # a turn this close to when the dislike row appeared is the rated one
HEAD_CHARS = 20000          # a longer copy is matched on this much: the sender shortens the middle of a huge reply
ID_RE = re.compile(r"^[0-9a-f]{32}$")
# the chat text comes as "User: ..." and "Claude: ..." lines, so a typed command can follow that label
CONTEXT_PRIVATE_RE = re.compile(r"^(?:(?:User|Owner|You):\s*)?/(asha|meera)-mode\b", re.I | re.M)
_LOCK = threading.RLock()
_READS: dict = {}           # prompt key -> the 10p or 17p reader's answer for the message the chip showed (memory only, no text)


def note_read(key: str, read) -> None:
    """The server keeps the reader's numbers for the chat turn that will follow, so its row can say what was asked."""
    if not isinstance(read, dict):
        _READS.pop(key, None)      # a stale read of another picker must not reach this message's row
    else:
        _READS[key] = read
        while len(_READS) > 50:
            del _READS[next(iter(_READS))]


def _hash(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode("utf-8", "replace")).hexdigest()[:32]


def _write_json(p: Path, value) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(value), encoding="utf-8")
    os.replace(tmp, p)


def _read_json(p: Path) -> dict | None:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _state(data_dir) -> dict:
    s = _read_json(Path(data_dir) / STATE_NAME) or {}
    return {"seen": dict(s.get("seen") or {}), "excluded": list(s.get("excluded") or []),
            "last": dict(s.get("last") or {}), "pending": dict(s.get("pending") or {})}


def _save_state(data_dir, state: dict) -> None:
    _write_json(Path(data_dir) / STATE_NAME, state)


def _same_turn(seen: dict, key: str, flat: str, data_dir=None) -> str | None:
    """The recorded turn that this reply is a longer copy of: same chat and message, and it starts with that reply.
    The extension's turn id includes the reply, so such a copy arrives under a new id. A retry does not match."""
    for cid, v in seen.items():
        n = v.get("flat")
        if v.get("key") == key and n and len(flat) >= n and _hash(flat[:n]) == v.get("head"):
            return cid
        if data_dir and v.get("key") == key and n and len(flat) < n and v.get("state") == "waiting":
            stored = (_read_json(_file(data_dir, cid)) or {}).get("answer")      # a shorter, earlier copy arriving late
            if isinstance(stored, str) and " ".join(stored.split()).startswith(flat):
                return cid
    return None


def _file(data_dir, cid: str) -> Path:
    return Path(data_dir) / DIR_NAME / f"{cid}.json"


def load_turn(data_dir, cid) -> dict | None:
    """The waiting turn in the shape judge.read_turn gives, or None when its text is gone."""
    d = _read_json(_file(data_dir, str(cid))) if ID_RE.match(str(cid)) else None
    if d is None:
        return None
    return {"prompt": d["prompt"], "typed": d["prompt"], "answer": d["answer"], "context": d["context"],
            "tools": [], "calls": [], "files": [], "binary": False, "next": "", "excluded": False,
            "changed": float(d.get("changed") or d.get("ts") or 0)}     # when this text arrived (the latest copy)


def done(data_dir, cid) -> None:
    """Delete a turn's text (it was judged, or never will be) and remember that it was dealt with."""
    if not ID_RE.match(str(cid)):
        return
    with _LOCK:
        _file(data_dir, cid).unlink(missing_ok=True)
        state = _state(data_dir)
        if cid in state["seen"]:
            state["seen"][cid]["state"] = "done"
            _save_state(data_dir, state)


def purge(data_dir, now: float | None = None) -> None:
    """Delete every waiting text older than MAX_AGE_S (also a leftover that cannot be read)."""
    now = time.time() if now is None else now
    d = Path(data_dir) / DIR_NAME
    with _LOCK:
        for p in list(d.glob("*")) if d.is_dir() else []:
            row = _read_json(p)
            if row is None or now - float(row.get("ts") or 0) >= MAX_AGE_S:
                p.unlink(missing_ok=True)


def computed_pick(req: dict, cfg: dict, now: float) -> str | None:
    """What the chip's routing code picks for this message, with no paid router call (as the chip's first paint)."""
    hooks = str(ROOT / "hooks")
    if hooks not in sys.path:
        sys.path.insert(0, hooks)
    import route_hook
    cfg = {**cfg, "smart_router": {**(cfg.get("smart_router") or {}), "enabled": False},
           "router_v5": {**(cfg.get("router_v5") or {}), "code_followups": "offline"}}
    return route_hook.surface_plan(req, cfg, now).get("rec")


def _read_body(body) -> dict:
    """The fields of a /chat_turn body, checked. ValueError for a body that does not follow the contract."""
    if not isinstance(body, dict):
        raise ValueError("body must be an object")
    if not isinstance(body.get("surface"), str) or body["surface"] not in SURFACES:
        raise ValueError("surface must be web or desktop")
    for key in ("chat", "turn"):
        if not isinstance(body.get(key), str) or not 0 < len(body[key]) <= 128:
            raise ValueError(f"{key} must be a string of 1 to 128 characters")
    for key in ("prompt", "reply", "context"):
        if not isinstance(body.get(key), str):
            raise ValueError(f"{key} must be a string")
    names = body.get("attachments")
    if not isinstance(names, list) or len(names) > 50 or not all(isinstance(n, str) for n in names):
        raise ValueError("attachments must be a list of at most 50 names")
    if not isinstance(body.get("unread_attachments"), bool):
        raise ValueError("unread_attachments must be true or false")
    model = body.get("model")
    effort = body.get("effort")
    shown, tokens = body.get("shown"), body.get("chat_tokens")       # both optional
    return {"shown": shown if shown == "none" or shown in judge.FAMILIES else None,
            "chat_tokens": tokens if type(tokens) is int and tokens >= 0 else None,
            "unfinished": body.get("unfinished") is True, "temporary": body.get("temporary") is True,
            "surface": body["surface"], "chat": body["chat"], "turn": body["turn"],
            "prompt": body["prompt"].strip(), "reply": body["reply"].strip(), "context": body["context"],
            "attachments": [n[:200] for n in names], "unread": body["unread_attachments"],
            "model": model if model in MODELS else None,
            "effort": effort[:20] if isinstance(effort, str) else None}


def _record_dislike(data_dir, task, model, learn) -> None:
    import learning
    learn = learn or learning.Learning(Path(data_dir) / "learning.db")
    learn.record_outcome(int(task), "user", "bad", candidate=model, note="relay-router dislike")


def _turn_ended(data_dir, surface: str, now: float, task, learn) -> None:
    """Remember the turn that just ended on this surface (task None: nothing of it was kept), and give it the
    dislike that arrived first, if one is waiting for it."""
    state = _state(data_dir)
    state["last"][surface] = {"ts": now, "task": task}
    wait = state["pending"].pop(surface, None)
    _save_state(data_dir, state)
    if wait and task and -DISLIKE_BEFORE_S <= now - float(wait.get("shown") or 0) <= DISLIKE_AFTER_S:
        try:
            _record_dislike(data_dir, task, wait.get("model"), learn)
        except Exception:
            pass


def dislike(data_dir, surface: str, ago_ms, model, now: float | None = None, learn=None) -> bool:
    """"I didn't like it" on a Chat tab reply (surface web or desktop). ago_ms: how long its row had been on screen,
    which is when that reply ended. Recorded on that turn's task, or kept briefly for a turn that is about to
    arrive. Never on an older turn: when the rated turn was not kept, nothing is recorded. True when recorded."""
    now = time.time() if now is None else now
    ago = ago_ms / 1000.0 if type(ago_ms) in (int, float) and 0 <= ago_ms <= SEEN_KEEP_S * 1000 else 0.0
    shown, model = now - ago, judge.family(model)
    with _LOCK:
        state = _state(data_dir)
        last = state["last"].get(surface)
        if last and -DISLIKE_BEFORE_S <= float(last.get("ts") or 0) - shown <= DISLIKE_AFTER_S:
            if not last.get("task"):
                return False
            _record_dislike(data_dir, last["task"], model, learn)
            return True
        state["pending"][surface] = {"shown": shown, "model": model}
        _save_state(data_dir, state)
        return False


def handle(body, data_dir, cfg: dict | None, now: float | None = None, learn=None, pick_fn=None) -> dict:
    """One finished Chat tab turn. Returns {"ok": True, "stored": its text waits for the judge, "why": ...}."""
    t = _read_body(body)
    now = time.time() if now is None else now
    with _LOCK:
        out = _record(t, data_dir, cfg or {}, now, learn, pick_fn)
        _turn_ended(data_dir, t["surface"], now, out.pop("task", None), learn)
    return out


def _record(t: dict, data_dir, cfg: dict, now: float, learn, pick_fn) -> dict:
    o = judge.opts(cfg)

    def reply(stored: bool, why: str, task=None) -> dict:
        return {"ok": True, "stored": stored, "why": why, "task": task}

    purge(data_dir, now)
    chat_key = _hash(t["surface"], t["chat"])
    cid = _hash(t["surface"], t["chat"], t["turn"])
    with _LOCK:
        state = _state(data_dir)
        if (chat_key in state["excluded"] or judge.PRIVATE_RE.search(t["prompt"])
                or CONTEXT_PRIVATE_RE.search(t["context"])):
            if chat_key not in state["excluded"]:
                state["excluded"] = (state["excluded"] + [chat_key])[-EXCLUDED_MAX:]
                _save_state(data_dir, state)
                try:
                    import picker_shadow
                    picker_shadow.drop_chat(chat_key)      # and its turns waiting for the other pickers
                except Exception:
                    pass
                for p in (Path(data_dir) / DIR_NAME).glob("*.json"):    # its earlier turns still waiting
                    if (_read_json(p) or {}).get("chat") == chat_key:
                        p.unlink(missing_ok=True)
            return reply(False, "someone else's chat: nothing kept")
        try:      # owner decision 4 Dec: every other turn also goes to Chat Search, whatever judging or pause says
            import chatsearch_bridge
            chatsearch_bridge.hand_over(t, now)
        except Exception:
            pass
        # after the check above: someone else's chat is remembered also while judging is off or Relay is paused
        if not o["enabled"]:
            return reply(False, "judging is off")
        import pause
        if pause.is_paused(now, data_dir):
            return reply(False, "Relay is paused")
        if not t["prompt"] or not t["reply"]:
            return reply(False, "no message or no reply")
        prompt_key = _hash(chat_key, t["prompt"])
        flat = " ".join(t["reply"].split())                  # a re-read may differ in line breaks only
        cid = _same_turn(state["seen"], prompt_key, flat, data_dir) or cid
        context = t["context"][-int(o["context_chars"]):]
        try:
            import privacy
        except ImportError:
            return reply(False, "no privacy check: nothing kept")
        if privacy.is_sensitive("\n".join([t["prompt"], t["reply"], context] + t["attachments"]),
                                privacy.load_terms()):
            _file(data_dir, cid).unlink(missing_ok=True)     # also a shorter copy of this reply
            return reply(False, "sensitive: nothing kept")
        # not a whole reply: counted, never judged (an ordinary reply may also mention an API error near its end)
        cut = ("the reply broke off: counted only" if judge.ERROR_RE.search(t["reply"][-500:])
               else "the reply was stopped: counted only" if t["unfinished"] else None)
        text = {"prompt": judge._clip(t["prompt"], int(o["prompt_chars"])),
                "answer": judge._clip(t["reply"], int(o["answer_chars"])), "context": context}

        before = state["seen"].get(cid)
        if before:
            known = before.get("task")
            row = _read_json(_file(data_dir, cid)) if before.get("state") == "waiting" else None
            if row is None:
                return reply(False, "already judged" if before.get("state") == "done" else "already recorded", known)
            if cut:
                _file(data_dir, cid).unlink(missing_ok=True)
                before["state"] = "logged"
                _save_state(data_dir, state)
                return reply(False, cut, known)
            if len(t["reply"]) <= int(before.get("len") or 0):
                return reply(False, "already stored", known)
            _write_json(_file(data_dir, cid), {**row, **text, "changed": now})    # the judge's wait starts again
            before.update(len=len(t["reply"]), flat=len(flat[:HEAD_CHARS]), head=_hash(flat[:HEAD_CHARS]))
            _save_state(data_dir, state)
            return reply(True, "replaced with the longer reply", known)

        import learning
        learn = learn or learning.Learning(Path(data_dir) / "learning.db")
        source, route_names = SURFACES[t["surface"]]
        used = judge.family(t["model"])
        noted = judge.shown_row(data_dir, t["prompt"], route_names, now) or {}
        shown = (noted.get("pick") if t["shown"] is None
                 else None if t["shown"] == "none" else t["shown"])
        # A Fable suggestion (rule 221) is no pick the senders know, so both say "none" for it. The server's own shown
        # row is then the record: it keeps the router's Opus pick and names Fable in a field of its own.
        fable_on_chip = bool(t["shown"] == "none" and noted.get("fable") and noted.get("pick")
                             and (cfg.get("router_v5") or {}).get("fable_pick") is True)
        if fable_on_chip:
            shown = noted["pick"]
        # the context here is cut to a few thousand characters, so only the sender knows how long the chat is
        tokens = len(t["context"]) // 4 if t["chat_tokens"] is None else t["chat_tokens"]
        try:
            computed = (pick_fn or computed_pick)(
                {"text": t["prompt"][:20000], "typed": t["prompt"][:20000], "first": not context.strip(),
                 "current": used, "chat_tokens": tokens, "attachments": len(t["attachments"]),
                 "files": [], "pasted_chars": 0, "surface": route_names[0], "log": False, "session": None,
                 "effort": None, "fast": True}, cfg, now)
        except Exception:
            computed = None
        task = learn.log_task(source, learning.categorize(t["prompt"]), computed, "ask", "",
                              session=f"chat:{chat_key}", sensitive=False, shadow=False,
                              effort=str(t["effort"]).lower() if t["effort"] else None,
                              words=len(t["prompt"].split()), has_attachment=bool(t["attachments"] or t["unread"]))
        learn.update_task(task, routed_to=shown, model=used)
        if (cfg.get("router_v5") or {}).get("fable_pick") is True:
            try:        # rule 221: the chat's last reply (Fable too, which judge.family leaves out); no text
                import fable_pick
                fable_pick.note_turn(data_dir, f"chat:{chat_key}", t["model"], t["effort"], task,
                                     surface=t["surface"], category=learning.categorize(t["prompt"]), now=now)
            except Exception:
                pass
        try:        # pick_record.py (4 Dec 2026): the pick on screen for this turn, or the one worked out here
            import pick_record
            if shown:
                # a Fable suggestion on the chip (rule 221): the row keeps the router's own pick and names Fable in why
                on_chip = noted.get("pick") == shown
                pick_record.record(learn, task, t["surface"], shown, noted.get("effort") if on_chip else None, True,
                                   "sender" if t["shown"] not in (None, "none") else "chip",
                                   pick_record.fable_why(noted) if on_chip else "", now=now)
            else:
                pick_record.record(learn, task, t["surface"], computed, None, False, "computed",
                                   "the sender said no pick was shown" if t["shown"] == "none"
                                   else "no chip answer for these words" if computed else "no pick worked out",
                                   now=now)
        except Exception:
            pass
        # a Retry of the same first message is no second first message; a pasted block the shadow cannot see is not shadowed
        again = any(v.get("key") == prompt_key and v.get("first") for v in state["seen"].values())
        picked_by = noted.get("picker") if noted.get("first") and shown and not again else None
        if picked_by:        # so picker_stats can tell the pickers apart on chat turns too
            import router_v5_wire
            read = _READS.pop(judge.prompt_key(t["prompt"]), None)      # asked / opus, as in a Code row
            router_v5_wire.log_route(task, t["surface"], True, {"picker": picked_by, "rec": shown, **({"read": read} if read else {})}, data_dir)
            import picker_shadow                        # the other two pickers are worked out afterwards
            if not noted.get("pasted_chars"):
                picker_shadow.chat(task, t["prompt"][:20000], route_names[0], picked_by, len(t["attachments"]), now, {"chat": chat_key})
        elif context.strip() and not t["unfinished"]:
            import picker_shadow                        # a later message: recorded with its context
            picker_shadow.chat(task, t["prompt"][:20000], route_names[0], "later", len(t["attachments"]), now,
                               {"context": context, "reply": text["answer"], "pick": shown or computed,
                                "model": used, "effort": t["effort"], "chat": chat_key, "chat_tokens": tokens})
        try:        # only when this PC's person was shown the sharing notice (message_share.py); never raises
            import message_share
            message_share.queue_chat(data_dir, now, t["prompt"], computed, shown, used, t["effort"],
                                     learning.categorize(t["prompt"]), t["surface"], picked_by, task=task)
        except Exception:
            pass

        why = cut or ("model unknown or not judged: counted only" if used is None
               else "a file could not be read: counted only" if t["unread"]
               else "short reply: counted only" if judge._short_ack(t["prompt"]) else None)
        state["seen"] = {k: v for k, v in list(state["seen"].items())[-SEEN_MAX:]
                         if now - float(v.get("ts") or 0) < SEEN_KEEP_S}
        state["seen"][cid] = {"task": task, "len": len(t["reply"]), "ts": now,
                              "key": prompt_key, "first": bool(picked_by), "flat": len(flat[:HEAD_CHARS]), "head": _hash(flat[:HEAD_CHARS]),
                              "state": "logged" if why else "waiting"}
        _save_state(data_dir, state)
        if why:
            return reply(False, why, task)
        _write_json(_file(data_dir, cid), {"chat": chat_key, "ts": now, "effort": t["effort"], **text})
        judge.enqueue({"capture": cid, "task": task, "model": used, "ts": now, "pick": shown}, data_dir)
        return reply(True, "waiting for the judge", task)
