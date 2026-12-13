"""Fable as a real pick, only on his own evidence (owner, 4 Dec 2026: "why is Fable still not working on Relay?").

Relay's routers know three models, and the grid's Fable cells are an estimate (choices.FABLE_GAIN), which never wins by
itself (rule 131). This module adds the two free sources of real evidence and nothing else:

1. Stuck on Opus. In the same chat (a known chat key: the Code session, or the chat id the chip sends; never a
   guess) the last turn ran on Opus at high effort or above, within STUCK_WINDOW_S of this message by that turn's
   own time, and he marked it bad (the chip's "I didn't like it" or the Code tab's Bad, a user outcome in
   learning.db). Then Fable is recommended for the next message, at an effort no lower than the Opus effort that
   failed (and never below high). Words in his message alone are no evidence (4 Dec 2026 fix: the stuck-words
   source was removed; only the two agreed sources remain).
2. His own Fable turns. A Fable turn he did not mark bad counts for that kind of message (category only, never text).
   After MIN_USES clean uses (one bad mark resets the count), Fable is recommended for that kind when Relay's own pick
   is already Opus at high or above.
3. Hardest messages (owner's choice, 4 Dec 2026; only with router_v5.fable_top true as well). Relay's own pick is
   already Opus at high or above and the message is one of the hardest: the router's own effort is xhigh or max, its
   class is "risk", its category is in HARDEST_CATEGORIES (writing only over 25 words or with something attached, 13
   Dec 2026), or level.explicit (words only, no call) says level 3 or
   risky. Fable at the router's own effort (max only when that was max). Checked after sources 1 and 2.

Never over a Haiku or Sonnet pick, never for a light or simple message, never from the estimate. The chip never
switches to Fable by itself (rule 122): it is shown with the reason and what it costs against Opus, and he clicks.
No API call anywhere here. One switch: config router_v5.fable_pick (true for the owner). Anything else, including a
missing key, is off and leaves every pick and every file exactly as before.

The ledger, data/fable_evidence.json (no text): chats {key: last turn {model, effort, task, ts, bad}}, last
{surface: chat key}, tasks {task id: chat key}, kinds {category: {uses: [{task, ts, bad}], reset}}.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path

FILE = "fable_evidence.json"
STRONG = ("high", "xhigh", "max")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
FAMILIES = ("haiku", "sonnet", "opus", "fable")
FAIL = ("bad", "worst", "both_bad")    # his own marks only (judge "user"); never "claude_better", a comparison
                                       # verdict the model itself can send through the MCP tool
MCP_NOTE = "[mcp]"               # mcp_server.tool_feedback starts its outcome note with this (the model made the call)
MIN_USES = 3                     # clean Fable uses of a kind before it may be suggested for that kind
STUCK_WINDOW_S = 45 * 60         # a bad mark counts for the chat's next message within this long
KEEP_S = 90 * 86400              # older entries are dropped
MAX_CHATS = 400
MAX_USES = 50                    # per kind
MAX_KINDS = 60                   # kinds kept (the newest use wins); categories are a short fixed list, this is a cap
LIGHT_CLASSES = ("light",)       # router_v5_wire.message_class
# Source 3 ("hardest", router_v5.fable_top): what counts as one of the hardest messages, from what is already known.
HARDEST_CLASSES = ("risk",)                # router_v5_wire.message_class: money, data loss, binding, another user's data
HARDEST_EFFORTS = ("xhigh", "max")         # the router's own effort this high counts by itself
HARDEST_CATEGORIES = {                     # learning.categorize kinds where the quality decides, or it is risky
    "deliverable": "a deck, assignment or case answer",
    "writing_long": "a piece of writing",
    "finance_valuation": "finance or valuation work",
    "legal_medical": "legal or medical work",
    "analysis_reasoning": "a judgement or analysis question",     # his words: "advice, design, judgement"
    "planning_personal": "advice on a decision or plan",
}
# A short message (25 words or fewer, nothing attached) of these kinds is ordinary, not one of the hardest: every
# "write an email to ..." draft is writing_long (13 Dec 2026, message 250). Legal, finance and the rest still count:
# "Draft the indemnity clauses ..., we sign tomorrow" is short and hard.
SHORT_NOT_HARDEST = ("writing_long",)
SURFACE_OF_ROUTE = {"extension": "web", "desktop": "desktop", "code": "code"}   # /route surface -> ledger surface
NAMES = {"low": "Low", "medium": "Medium", "high": "High", "xhigh": "Extra", "max": "Max"}
_LOCK = threading.Lock()
_LOG = logging.getLogger("relay.fable_pick")


def enabled(cfg) -> bool:
    return isinstance(cfg, dict) and (cfg.get("router_v5") or {}).get("fable_pick") is True


def top_enabled(cfg) -> bool:
    """Source 3 ("hardest"): router_v5.fable_top exactly true, and fable_pick true as well."""
    return enabled(cfg) and (cfg.get("router_v5") or {}).get("fable_top") is True


def family(model) -> str | None:
    m = str(model or "").lower()
    return next((f for f in FAMILIES if f in m), None)


def effort_of(effort) -> str | None:
    e = str(effort or "").strip().lower()
    if e in EFFORTS:
        return e
    if e.startswith("extra") or e in ("x-high", "x high", "very high"):
        return "xhigh"
    return None


def _strong(effort) -> bool:
    return effort_of(effort) in STRONG


def _path(data_dir) -> Path:
    return Path(data_dir) / FILE


def _empty() -> dict:
    return {"chats": {}, "last": {}, "tasks": {}, "kinds": {}}


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _clean(d) -> tuple:
    """(state, dropped): only well-formed entries are kept, so one junk value can never break every later turn."""
    out, dropped = _empty(), 0
    if not isinstance(d, dict):
        return out, 1
    for name in out:
        sec = d.get(name, {})
        if not isinstance(sec, dict):
            dropped += 1
            continue
        for k, v in sec.items():
            k = str(k)
            if name == "chats":
                ok = isinstance(v, dict) and _num(v.get("ts") or 0)
            elif name in ("last", "tasks"):
                ok = isinstance(v, str)
            else:
                ok = (isinstance(v, dict) and isinstance(v.get("uses", []), list) and _num(v.get("reset") or 0)
                      and all(isinstance(u, dict) and _num(u.get("ts") or 0) for u in v.get("uses") or []))
            if ok:
                out[name][k] = v
            else:
                dropped += 1
    return out, dropped


def load(data_dir) -> dict:
    p = _path(data_dir)
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError:
        return _empty()
    try:
        d = json.loads(raw)
    except ValueError:
        d = None
    state, dropped = _clean(d)
    if dropped:          # repaired at once, so the log line is written once, not on every turn
        _LOG.warning("fable_pick: %s held %d bad entries; they were dropped", FILE, dropped)
        try:
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(state), encoding="utf-8")
            os.replace(tmp, p)
        except OSError:
            pass
    return state


def _save(data_dir, state: dict, now: float) -> None:
    cut = now - KEEP_S
    chats = {k: v for k, v in state["chats"].items() if float(v.get("ts") or 0) >= cut}
    if len(chats) > MAX_CHATS:
        chats = dict(sorted(chats.items(), key=lambda kv: kv[1].get("ts") or 0)[-MAX_CHATS:])
    state["chats"] = chats
    state["tasks"] = {t: k for t, k in state["tasks"].items() if k in chats}
    state["last"] = {s: k for s, k in state["last"].items() if k in chats}
    for kind in list(state["kinds"]):
        k = state["kinds"][kind]
        k["uses"] = [u for u in k.get("uses") or [] if float(u.get("ts") or 0) >= cut][-MAX_USES:]
        if not k["uses"] and float(k.get("reset") or 0) < cut:
            del state["kinds"][kind]
    if len(state["kinds"]) > MAX_KINDS:
        def newest(kv):
            return max([float(u.get("ts") or 0) for u in kv[1].get("uses") or []] + [float(kv[1].get("reset") or 0)])
        state["kinds"] = dict(sorted(state["kinds"].items(), key=newest)[-MAX_KINDS:])
    p = _path(data_dir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass


def _category_of(data_dir, task) -> str | None:
    try:
        con = sqlite3.connect(f"file:{(Path(data_dir) / 'learning.db').as_posix()}?mode=ro", uri=True, timeout=0.5)
        try:
            row = con.execute("SELECT category FROM tasks WHERE id=?", (int(task),)).fetchone()
            return row[0] if row and row[0] else None
        finally:
            con.close()
    except Exception:
        return None


def note_turn(data_dir, chat, model, effort, task=None, surface=None, category=None, now: float | None = None) -> bool:
    """A reply ended in this chat on this model. A Fable reply also counts as a use for its kind. Never raises."""
    try:
        fam, chat = family(model), str(chat or "")[:120]
        if not fam or not chat:
            return False
        now = time.time() if now is None else float(now)
        task = task if isinstance(task, int) and not isinstance(task, bool) else None
        if fam == "fable" and category is None and task is not None:
            category = _category_of(data_dir, task)
        with _LOCK:
            state = load(data_dir)
            state["chats"][chat] = {"model": fam, "effort": effort_of(effort), "task": task, "ts": now, "bad": False}
            if surface:
                state["last"][str(surface)[:20]] = chat
            if task is not None:
                state["tasks"][str(task)] = chat
            if fam == "fable" and category:
                k = state["kinds"].setdefault(str(category)[:40], {"uses": [], "reset": 0})
                if task is None or all(u.get("task") != task for u in k["uses"]):
                    k["uses"].append({"task": task, "ts": now, "bad": False})
            _save(data_dir, state, now)
        return True
    except Exception:
        return False


def note_use(data_dir, task, category=None, ts: float | None = None) -> bool:
    """A Fable reply found later (msg_stats reads the transcripts): counts as a use for its kind, once per task. It
    never changes the chat's last turn. Never raises."""
    try:
        if not isinstance(task, int) or isinstance(task, bool):
            return False
        category = category or _category_of(data_dir, task)
        if not category:
            return False
        ts = time.time() if ts is None else float(ts)
        with _LOCK:
            state = load(data_dir)
            k = state["kinds"].setdefault(str(category)[:40], {"uses": [], "reset": 0})
            if any(u.get("task") == task for u in k["uses"]):
                return False
            k["uses"].append({"task": task, "ts": ts, "bad": False})
            k["uses"].sort(key=lambda u: float(u.get("ts") or 0))
            _save(data_dir, state, max(ts, time.time()))
        return True
    except Exception:
        return False


def note_bad(data_dir, task=None, chat=None, model=None, effort=None, now: float | None = None) -> bool:
    """He marked a reply bad. Marks that chat's last turn (found by its task, or the chat key given) and, for a Fable
    reply, resets the count for its kind. Never raises."""
    try:
        now = time.time() if now is None else float(now)
        task = task if isinstance(task, int) and not isinstance(task, bool) else None
        with _LOCK:
            state = load(data_dir)
            key = state["tasks"].get(str(task)) if task is not None else None
            key = key or (str(chat)[:120] if chat else None)
            turn = state["chats"].get(key) if key else None
            if turn is None or (task is not None and turn.get("task") not in (None, task)):
                hit = False      # not that chat's last turn (or an unknown one): only a Fable use may still match
            else:
                hit = True
                turn["bad"], turn["bad_ts"] = True, now
                if not turn.get("effort") and effort_of(effort):
                    turn["effort"] = effort_of(effort)
                if family(model) and family(model) != turn.get("model") and turn.get("model") is None:
                    turn["model"] = family(model)
            for k in state["kinds"].values():
                for u in k.get("uses") or []:
                    if task is not None and u.get("task") == task and not u.get("bad"):
                        u["bad"] = True
                        k["reset"] = max(float(k.get("reset") or 0), float(u.get("ts") or now))
                        hit = True
            if hit:
                _save(data_dir, state, now)
            return hit
    except Exception:
        return False


def _user_bad(data_dir, tasks, own_only: bool = False) -> set:
    """Tasks with a bad mark of his own in learning.db (any way it was recorded: chip, Code tab question, a rating
    word he typed, MCP rating). own_only: a mark that came through the MCP `feedback` tool is left out (its note starts
    with MCP_NOTE). The model calls that tool, so such a row is not proof that he marked anything; a rating word he
    types himself is recorded by the route hook, with no such note."""
    ids = [int(t) for t in tasks if isinstance(t, int) and not isinstance(t, bool)]
    if not ids:
        return set()
    own = " AND COALESCE(note, '') NOT LIKE ?" if own_only else ""
    try:
        con = sqlite3.connect(f"file:{(Path(data_dir) / 'learning.db').as_posix()}?mode=ro", uri=True, timeout=0.5)
        try:
            marks = ",".join("?" * len(ids))
            fails = ",".join("?" * len(FAIL))
            rows = con.execute(f"SELECT task_id FROM outcomes WHERE judge='user' AND verdict IN ({fails}) "
                               f"AND task_id IN ({marks}){own}",
                               (*FAIL, *ids, *((MCP_NOTE + "%",) if own_only else ()))).fetchall()
            return {r[0] for r in rows}
        finally:
            con.close()
    except Exception:
        return set()


def clean_uses(data_dir, category, state: dict | None = None) -> int:
    """His Fable replies of this kind since the last bad one, none of them marked bad."""
    state = load(data_dir) if state is None else state
    k = (state.get("kinds") or {}).get(str(category or ""))
    if not k:
        return 0
    uses = k.get("uses") or []
    bad = _user_bad(data_dir, [u.get("task") for u in uses])
    reset = float(k.get("reset") or 0)
    for u in uses:
        if u.get("bad") or u.get("task") in bad:
            reset = max(reset, float(u.get("ts") or 0))
    return sum(1 for u in uses if float(u.get("ts") or 0) > reset and not u.get("bad") and u.get("task") not in bad)


def _chat_key(req: dict, data_dir) -> str | None:
    """This message's chat key, or None. Code: the session (given, or found as choices.real_steps finds it). A chat
    surface: only the chat id the sender gives (req["chat"]), hashed as chat_capture hashes it. Never the chat of the
    last reply on the surface: that could be another chat (4 Dec 2026 fix)."""
    surface = SURFACE_OF_ROUTE.get(str(req.get("surface") or "extension"), str(req.get("surface") or ""))
    if surface == "code":
        session = req.get("session")
        if not session:
            try:
                import followup
                got = (followup.session_of(req.get("typed", req.get("text")) or "", Path(data_dir))
                       or followup.draft_session(Path(data_dir)))
                session = got[0] if got else None
            except Exception:
                session = None
        return ("code:" + str(session)[:80]) if session else None
    chat = req.get("chat")
    if surface in ("web", "desktop") and isinstance(chat, str) and chat.strip():
        import hashlib
        return "chat:" + hashlib.sha256("\0".join((surface, chat)).encode("utf-8", "replace")).hexdigest()[:32]
    return None


def turn_time(data_dir, session, task=None) -> float | None:
    """The ledger's own time of a Code chat's last reply (the Stop hook notes it), when it is that task's. None if
    unknown."""
    try:
        turn = load(data_dir)["chats"].get("code:" + str(session)[:80]) if session else None
        if not turn or (task is not None and turn.get("task") not in (None, task)):
            return None
        ts = turn.get("ts")
        return float(ts) if _num(ts) else None
    except Exception:
        return None


def _in_window(ts, now: float) -> bool:
    """A turn counts only when it is in the past and at most STUCK_WINDOW_S old (a turn stamped later than now,
    after the clock moved back, never counts)."""
    try:
        age = now - float(ts)
    except (TypeError, ValueError):
        return False
    return ts is not None and 0 <= age <= STUCK_WINDOW_S


def decide(req: dict, rec_model, rec_effort, category, cfg: dict, data_dir, v5_class=None, now: float | None = None,
           last_turn: dict | None = None) -> dict | None:
    """{"source": "stuck_bad" | "your_fable" | "hardest", "effort", ...} when Fable has real evidence for this
    message, else None. "hardest" only with router_v5.fable_top true as well. last_turn: the chat's last reply when the caller already knows it (the Code hook; its "ts" is the reply's own
    time, never the time of this call)."""
    if not enabled(cfg) or rec_model != "opus":
        return None
    try:
        now = time.time() if now is None else float(now)
        text = req.get("typed", req.get("text")) or ""
        import choices
        if v5_class in LIGHT_CLASSES or v5_class == "named" or not text.strip():
            return None
        if category in choices.LIGHT:
            # A light kind never gets Fable, with one exception (source 3 only): the router itself marks the
            # message risky. "Should I sign this lease with an unlimited personal guarantee?" reads as a plain
            # question by kind, and is exactly the advice where the quality of the answer decides.
            if top_enabled(cfg) and v5_class in HARDEST_CLASSES and _strong(rec_effort):
                return _hardest(text, effort_of(rec_effort), None, v5_class)
            return None
        state = load(data_dir)
        first = bool(req.get("first"))
        turn = last_turn
        if turn is None and not first:
            key = _chat_key(req, data_dir)
            turn = state["chats"].get(key) if key else None
        # 1. stuck on Opus: his own bad mark on that chat's last Opus reply at high or above, within the window
        if turn and not first and turn.get("model") == "opus" and _in_window(turn.get("ts"), now):
            failed = effort_of(turn.get("effort"))
            # his own mark only: the ledger's flag (the dislike row) or a user outcome he made himself, never a row
            # the model wrote through the MCP feedback tool. (The clean-use count below still lets any bad mark,
            # MCP ones too, reset it: that direction only makes a Fable suggestion rarer.)
            bad = turn.get("bad") or (turn.get("task") in _user_bad(data_dir, [turn.get("task")], own_only=True))
            if bad and failed in STRONG:
                return {"source": "stuck_bad", "effort": _max_effort(rec_effort, failed), "failed": failed}
        # 2. his own clean Fable turns of this kind, when Relay's own pick is already Opus at high or above
        if _strong(rec_effort) and category:
            hooks = str(Path(__file__).resolve().parent / "hooks")
            if hooks not in sys.path:
                sys.path.insert(0, hooks)
            import route_hook
            if not route_hook.is_short_reply(text):
                n = clean_uses(data_dir, category, state)
                if n >= MIN_USES:
                    return {"source": "your_fable", "effort": effort_of(rec_effort), "uses": n}
        # 3. one of the hardest messages, when Relay's own pick is already Opus at high or above (router_v5.fable_top)
        if top_enabled(cfg) and _strong(rec_effort):
            return _hardest(text, effort_of(rec_effort), category, v5_class, short=_short(req, text))
        return None
    except Exception:
        return None


def _short(req: dict, text: str) -> bool:
    """A short message with nothing attached (the router's short-opener length, 25 words): a kind in
    SHORT_NOT_HARDEST alone does not make it one of the hardest (13 Dec 2026, message 250: "help write an email to my
    professor" got Fable because every write-an-email draft is writing_long)."""
    import router_v5_wire
    return (len(text.split()) <= router_v5_wire.SHORT_OPENER_WORDS and not req.get("attachments")
            and not req.get("pasted_chars") and not req.get("files"))


def _hardest(text: str, effort: str, category, v5_class, short: bool = False) -> dict | None:
    """Source 3 from what is already known (no API call, no network): the router's own effort, its class, the
    category and the free words check. None for a short reply or a model named in the message. short: a
    SHORT_NOT_HARDEST category does not count (risk, Extra / Max effort and the free words still do)."""
    hooks = str(Path(__file__).resolve().parent / "hooks")
    if hooks not in sys.path:
        sys.path.insert(0, hooks)
    import route_hook
    if route_hook.is_short_reply(text):
        return None
    import router_v5_wire
    if router_v5_wire.named_model(text):
        return None
    words = None
    try:
        import level
        words = level.explicit(text, None)
    except Exception:
        words = None
    if isinstance(words, dict) and words.get("skip"):
        return None                                   # a named model: the existing code's, never Fable
    matched = []
    if effort in HARDEST_EFFORTS:
        matched.append(f"Relay itself picked {NAMES[effort]} effort")
    if v5_class in HARDEST_CLASSES:
        matched.append("a risky message")
    if category in HARDEST_CATEGORIES and not (short and category in SHORT_NOT_HARDEST):
        matched.append(HARDEST_CATEGORIES[category])
    if isinstance(words, dict) and (words.get("level") == 3 or words.get("risky") is True):
        matched.append("your words ask for the best answer")
    if not matched:
        return None
    return {"source": "hardest", "effort": effort, "matched": matched}


def _max_effort(*efforts) -> str:
    got = [EFFORTS.index(e) for e in (effort_of(x) for x in efforts) if e]
    return EFFORTS[max(got + [EFFORTS.index("high")])]


def reason(ev: dict, category=None) -> str:
    if ev["source"] == "stuck_bad":
        return f"Opus at {NAMES[ev['failed']]} was tried in this chat and you marked it bad"
    if ev["source"] == "hardest":
        what = ", ".join(ev.get("matched") or []) or "Relay's own pick is Opus at High or above"
        return f"this is one of the hardest kinds of message ({what}), where the quality of the answer decides"
    kind = str(category or "this kind of work").replace("_", " ")
    return f"you used Fable for this kind of work ({kind}) {ev['uses']} times and never marked it bad"


def cost_line(fable_inr, opus_inr) -> str:
    try:
        f, o = float(fable_inr), float(opus_inr)
    except (TypeError, ValueError):
        return ""
    if f <= 0 or o <= 0:
        return ""
    return f"Fable costs about Rs {f:.1f} here against Rs {o:.1f} on Opus (about {f / o:.1f} times)"


def apply(plan: dict, req: dict, cfg: dict, data_dir, now: float | None = None) -> bool:
    """Moves the grid's pick from its Opus cell to a Fable cell when decide() finds evidence, and adds plan["fable"]
    {source, effort, why, cost_inr, opus_cost_inr, opus_effort}. The router's own plan["rec"] stays (its three models),
    and opus_effort keeps the effort of the Opus cell the grid had picked, for the shown log (server._route). Off:
    does nothing at all. Never raises."""
    if not enabled(cfg):
        return False
    try:
        grid = plan.get("grid") or []
        rec = next((c for c in grid if c.get("rec")), None)
        if not rec or rec.get("model") != "opus":
            return False
        v5 = plan.get("v5") or {}
        ev = decide(req, "opus", rec.get("effort"), plan.get("category"), cfg, data_dir, v5_class=v5.get("class"),
                    now=now)
        if not ev:
            return False
        cell = next((c for c in grid if c.get("model") == "fable" and c.get("effort") == ev["effort"]), None)
        if cell is None:
            return False
        opus = next((c for c in grid if c.get("model") == "opus" and c.get("effort") == ev["effort"]), rec)
        rec["rec"] = False
        cell["rec"] = True
        cost = cost_line(cell.get("cost_inr"), opus.get("cost_inr"))
        why = "Fable suggested: " + reason(ev, plan.get("category")) + (". " + cost if cost else "") + "."
        plan["fable"] = {"source": ev["source"], "effort": ev["effort"], "why": why,
                         "cost_inr": cell.get("cost_inr"), "opus_cost_inr": opus.get("cost_inr"),
                         "opus_effort": rec.get("effort")}
        plan["ask"] = True
        return True
    except Exception:
        return False


def _iso_ts(v) -> float | None:
    """Seconds since 1970 from a transcript's ISO timestamp ("2026-12-04T10:00:00.000Z"), else None."""
    if not isinstance(v, str) or not v.strip():
        return None
    try:
        from datetime import datetime, timezone
        d = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.timestamp()
    except ValueError:
        return None


def transcript_turn(path, tail_bytes: int = 200_000) -> dict | None:
    """{model, effort[, ts]} of the last assistant reply in a Claude Code transcript (read from its end); ts is the
    reply's own time when the line carries one. None if unknown."""
    try:
        p = Path(str(path))
        with p.open("rb") as f:
            size = p.stat().st_size
            f.seek(max(0, size - tail_bytes))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except Exception:
        return None
    for line in reversed(lines):
        if '"assistant"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        msg = d.get("message") or {}
        if msg.get("role") == "assistant" and msg.get("model"):
            if str(msg.get("id") or "").startswith("msg_hook_"):
                return None          # a lean answer of the mod: not the chat's model
            out = {"model": family(msg["model"]), "effort": effort_of(d.get("effort"))}
            ts = _iso_ts(d.get("timestamp"))
            if ts is not None:
                out["ts"] = ts
            return out
    return None
