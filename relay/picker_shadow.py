"""What the pickers that are NOT switched on would have picked, and what later messages needed (rules 197, 198).

The switched-on picker (picker.py) alone makes the suggestion; everything here happens afterwards, so nobody waits.
Rows without message text in data/picker_shadow.jsonl:

  first message  {task, ts, on: "17p", surface, others: {"10p": {model, effort, usd, reason, ...}, ...}}
  later message  {task, ts, on: "later", surface, pick, others: {"10p": ..., "17p": ...}, read: {haiku, opus}, route, turn}

First message: the whole pick is run again with the other picker, so the rules after it count.
Later message (the chat is already running): one Haiku and one Opus answer see the chat and rate the redo chance of each
model; what 10p and 17p would have picked follows from the two (later_pick). "turn" is how it went: the model and effort
that answered, tokens, cache, cost on each model, tools, errors, time, the pause before it. A message sent while Claude
was working joins that job, where no model can be chosen: recorded, not rated.
Only on the owner's own PC (no activation policy) data/later_turns.jsonl also keeps the text: what the chat looked like,
the message, the reply, the work done and his next message, for KEEP_DAYS days, so any new picker can be tried on it. It
never leaves that PC. Private messages and chats, and chats that are not his, are never recorded.

Money: the learning money (judge.py's two weeks and weekly totals), never the picking money, with no
daily limit (rule 201); kinds "judge-shadow-...". Without money left, the record is written without ratings. It ends with the two weeks.
picker_stats.paired() compares them; message_share sends the other picks beside a friend's message.
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

import budget
import picker

FILE_NAME = "picker_shadow.jsonl"
TEXT_NAME, KEEP_DAYS = "later_turns.jsonl", 21
FRESH_S = 24 * 3600.0   # an older message is left alone
PART_NAME = "later_part.tmp"       # used by _later_code only: a leftover of a pass that stopped is deleted at the next one
EVERY_S, LATER_S = 60.0, 900.0      # transcripts are large: later Code messages are looked for four times an hour
SETTLE_S, QUIET_S = 120.0, 3 * 3600.0      # a turn is over when he sent the next message, or after this long
READ_S = 40.0
HOOK_TOTAL_S, HOOK_HAIKU_S = 3.8, 2.5      # the limits of picker.py's own defaults: the Code hook, not the server's longer ones
FAILS = 2               # a turn that failed this often is dropped, so nothing is bought again and again
_LOCK = threading.RLock()      # around every change of _chats
_chats: list = []       # chat turns waiting (memory only)
_fails: dict = {}       # task -> how many times its turn failed
_tried: set = set()     # later messages already looked at, also when nothing could be kept
_last_later = 0.0


def rows(data_dir) -> list:
    out = []
    try:
        with open(Path(data_dir) / FILE_NAME, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and isinstance(r.get("task"), int) and isinstance(r.get("others"), dict):
                    out.append(r)
    except OSError:
        pass
    return out


def picks(data_dir) -> dict:
    """{task: {"10p": "sonnet", ...}}: the models the other pickers chose."""
    return {r["task"]: {k: v["model"] for k, v in r["others"].items()
                        if k in picker.KINDS and isinstance(v, dict) and v.get("model") in picker.MODELS} for r in rows(data_dir)}


def chat(task: int, text: str, surface: str, on: str, files: int, now: float, later: dict | None = None) -> None:
    """A finished turn of a normal chat (chat_capture): a first message that had a pick on the chip, or a later one
    ("later": its context, reply, pick, model, effort, chat and chat_tokens)."""
    with _LOCK:
        _chats.append({"task": task, "text": text, "surface": surface, "on": on, "files": files, "ts": now, **(later or {})})
        del _chats[:-50]


def drop_chat(chat_key: str) -> None:
    """A chat became private (someone else is using the account): its turns still waiting for the other pickers are forgotten."""
    with _LOCK:
        _chats[:] = [c for c in _chats if c.get("chat") != chat_key]


def _typed(path, prompt_hash: str) -> str | None:
    import judge
    for line in judge._read_lines(path):
        text = judge._typed(line) if isinstance(line, dict) else None
        if text and hashlib.sha256(text.encode("utf-8", "replace")).hexdigest() == prompt_hash:
            return text
    return None


def _code(data_dir, done: set, now: float, projects=None) -> list:
    """New first messages of Claude Code chats, with their whole text from the transcript."""
    import judge
    import msg_stats
    import picker_stats
    import shared_learning
    data_dir = Path(data_dir)
    out, excluded = [], shared_learning.excluded_sessions_from_state(data_dir / "hook_state.json")
    for r in picker_stats._lines(data_dir / "v5_routes.jsonl"):
        task, ts = r.get("task"), r.get("ts")
        if (r.get("first") is not True or r.get("surface") != "code" or r.get("picker") not in picker.KINDS or task in done
                or not isinstance(task, int) or not isinstance(ts, (int, float)) or not 0 <= now - ts < FRESH_S
                or r.get("pasted_chars")):      # pasted text is not in the transcript's typed words: the shadow would rate another message
            continue
        got = picker_stats._query(data_dir / "learning.db", "SELECT session, prompt_hash, sensitive FROM tasks WHERE id=?", (task,))
        if not got or not got[0][1] or got[0][2] or got[0][0] in excluded:
            continue
        path = msg_stats.find_transcript(got[0][0], projects or msg_stats.PROJECTS)
        text = _typed(path, got[0][1]) if path else None
        if text and not judge.PRIVATE_RE.search(text):
            done.add(task)
            out.append({"task": task, "text": text, "surface": "code", "on": r["picker"], "files": 0, "ts": ts})
    return out


def one(kind: str, req: dict, plan_fn) -> dict:
    """What picker `kind` would have picked. plan_fn(req): (plan, the model it shows, its effort)."""
    hook = req.get("surface") == "code" and hasattr(picker, "limits")      # the Code tab's pick had the hook's short limits
    with picker.forced(kind), picker.limits(HOOK_TOTAL_S, HOOK_HAIKU_S) if hook else contextlib.nullcontext():
        plan, model, effort = plan_fn(dict(req))
    h = plan.get("haiku") if isinstance(plan.get("haiku"), dict) else {}
    v5 = plan.get("v5") if isinstance(plan.get("v5"), dict) else {}
    unpaid = h.get("opus") == "budget"      # Opus was asked and could not be paid: Haiku's own rating is not this picker's pick
    out = {"model": None if plan.get("reason") or unpaid else model, "effort": effort, "reason": plan.get("reason"), "usd": h.get("usd")}
    for k in ("asked", "opus", "chances", "haiku_chances", "confidence", "haiku_s", "opus_s"):
        if h.get(k) is not None:
            out[k] = h[k]
    return {**out, "think": v5["think"]} if v5.get("think") else out


# --------------------------------------------------------------------------- the money

def _learning(data_dir, config: dict, now: float) -> dict:
    """judge.py's settings at `now`: "window" is there only inside its two paid weeks."""
    import judge
    return judge.in_window(data_dir, judge.live_opts(data_dir, config), now)


def may_spend(usd: float, config: dict, now: float) -> bool:
    """True when a call whose worst case is usd fits this week's learning money."""
    import judge
    return judge.affordable(_learning(budget.data_dir(), config, now), usd, now)


# --------------------------------------------------------------------------- later messages

def _waiting(data_dir, done: set, now: float) -> dict:
    """{session: [(route row, task row)]} for the later Code messages whose turn should be over."""
    import picker_stats
    import shared_learning
    data_dir = Path(data_dir)
    out: dict = {}
    excluded = shared_learning.excluded_sessions_from_state(data_dir / "hook_state.json")
    for r in picker_stats._lines(data_dir / "v5_routes.jsonl"):
        task, ts = r.get("task"), r.get("ts")
        if (r.get("first") is not False or r.get("surface") != "code" or not isinstance(task, int) or task in done or task in _tried
                or not isinstance(ts, (int, float)) or not SETTLE_S <= now - ts < 2 * FRESH_S):
            continue
        got = picker_stats._query(data_dir / "learning.db", "SELECT session, prompt_hash, sensitive, prompt_excerpt, category FROM tasks WHERE id=?", (task,))
        if not got or not got[0][0] or got[0][2] or got[0][0] in excluded:
            continue
        nxt = picker_stats._query(data_dir / "learning.db", "SELECT MIN(ts) FROM tasks WHERE session=? AND id>?", (got[0][0], task))
        if (nxt and nxt[0][0] and now - float(nxt[0][0]) >= SETTLE_S) or now - ts >= QUIET_S:
            out.setdefault(got[0][0], []).append((r, got[0]))
    return out


def _when(raw: bytes) -> float | None:
    m = re.search(rb'"timestamp": ?"([0-9T:.Z-]+)"', raw)
    try:
        return _dt.datetime.fromisoformat(m.group(1).decode().replace("Z", "+00:00")).timestamp() if m else None
    except ValueError:
        return None


def _span(whole: bytes, job: dict) -> tuple:
    """(when his message came, when Claude wrote its last line) in a job."""
    lines = whole[job["start"]:job["end"]].splitlines()
    last = next((x for x in reversed(lines) if re.search(rb'"type": ?"assistant"', x)), b"")
    return _when(lines[0]) if lines else None, _when(last)


def _numbers(whole: bytes, job: dict, before: dict | None, turn: dict) -> dict:
    """How the turn went, no text."""
    import msg_stats
    reqs = list(job["requests"].values())
    keys = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")
    total = {k: sum(int(u.get(k) or 0) for u in reqs) for k in keys}
    first = reqs[0] if reqs else {}
    began, ended = _span(whole, job)
    earlier = _span(whole, before)[1] if before else None
    tools: dict = {}
    for c in turn["calls"]:
        tools[c["name"]] = tools.get(c["name"], 0) + 1
    return {"model": job["model"], "models": turn["models"], "effort": job.get("effort"), "requests": len(reqs), **total,
            "context": sum(int(first.get(k) or 0) for k in keys[:3]), "context_cached": int(first.get(keys[1]) or 0),
            "usd": {m: msg_stats.price(m, job["requests"]) for m in picker.MODELS} if reqs else None,
            "tools": tools, "errors": sum(bool(c["error"]) for c in turn["calls"]), "joined": len(job["prompts"]) - 1,
            "seconds": round(ended - began) if began and ended else None,
            "pause_s": round(began - earlier) if began and earlier else None,
            "reply_chars": len(turn["answer"]), "stop": job["stop"], "previous_model": (before or {}).get("model")}


def _later_code(data_dir, done: set, now: float, projects=None):
    """(record, text record) for each later Code message that is over. Transcripts are read one at a time."""
    import followup
    import judge
    import msg_stats
    o = judge.opts(None)
    for session, items in _waiting(data_dir, done, now).items():
        path = msg_stats.find_transcript(session, projects or msg_stats.PROJECTS)
        if not path:
            _tried.update(r["task"] for r, _t in items)
            continue
        whole = path.read_bytes()
        quiet = now - path.stat().st_mtime >= QUIET_S
        jobs = msg_stats.turns(whole)
        starts = [_span(whole, j)[0] for j in jobs]
        taken: set = set()      # a job answers one message: the same words sent twice are matched to their own turns
        for route, (_s, prompt_hash, _x, excerpt, category) in items:
            want = {"hash": prompt_hash, "excerpt": excerpt}
            near = [(abs(starts[n] - route["ts"]) if starts[n] else float("inf"), -n, n, i)
                    for n in range(len(jobs)) for i, q in enumerate(jobs[n]["prompts"])
                    if (n, i) not in taken and msg_stats._matches(want, q)]
            hit = min(near)[2:] if near else None
            if hit is None:
                _tried.add(route["task"])
                continue
            n, i = hit
            if (n == len(jobs) - 1 or jobs[n]["stop"] == "tool_use") and not quiet:
                continue      # Claude may still be working: looked at again next time
            _tried.add(route["task"])
            taken.add(hit)
            try:      # one message's trouble leaves the others alone
                job, text = jobs[n], jobs[n]["prompts"][i]
                part = Path(data_dir) / PART_NAME      # this turn alone, for judge's reader
                try:
                    part.write_bytes(whole[job["start"]:job["end"]])
                    turn = judge.read_turn(part, 0)
                finally:
                    part.unlink(missing_ok=True)
                case = followup.read_case(path, text, n + 1, upto=job["start"])
                if not turn or turn["excluded"] or not case:
                    continue
                row = {"task": route["task"], "ts": route["ts"], "on": "later", "surface": "code", "pick": route.get("rec"),
                       "category": category, "turn_no": n + 1, "queued": i > 0, "others": {}, "read": {},
                       "route": {k: route.get(k) for k in ("effort", "stage", "rules", "conf", "class", "named", "raised", "floored",
                                                           "reason", "picker")},
                       "words": len(text.split()), "files": len(turn["files"]), "image": turn["binary"],
                       "turn": _numbers(whole, job, jobs[n - 1] if n else None, turn)}
            except Exception:
                continue
            yield row, {"task": row["task"], "ts": row["ts"], "session": session, "start": job["start"], "end": job["end"],
                        "case": case, "reply": turn["answer"][-6000:], "work": judge.trail(turn, o),
                        "joined": job["prompts"][1:], "next": (jobs[n + 1]["prompts"][0] if n + 1 < len(jobs) else "")[:3000]}


def _rules(text: str, context: dict) -> dict:
    """class and named: what Relay's rules after the pick would have said about this message alone."""
    try:
        import router_v5_wire
        return {"class": router_v5_wire.message_class(text, context), "named": router_v5_wire.named_model(text)}
    except Exception:
        return {}


def _later_chat(c: dict) -> tuple:
    row = {"task": c["task"], "ts": c["ts"], "on": "later", "surface": c["surface"], "pick": c["pick"], "queued": False,
           "others": {}, "read": {}, "words": len(c["text"].split()), "files": c["files"],
           "route": _rules(c["text"], {"first": False, "surface": c["surface"], "attachments": c["files"]}),
           "turn": {"model": c["model"], "effort": c["effort"], "context": c["chat_tokens"], "reply_chars": len(c["reply"])}}
    return row, {"task": c["task"], "ts": c["ts"], "session": c["chat"], "case": {"text": c["text"], "context": c["context"]},
                 "reply": c["reply"], "work": "", "joined": [], "next": ""}


def _shown(case: dict) -> str:
    import followup
    if "context" not in case:
        return followup.rich(case)
    from smart_route import fence
    return f"<chat>\n{fence(case['context'])}\n</chat>\n<message>\n{fence(followup.clip(case['text'], 3000))}\n</message>"


def _ask(reader: str, user: str, config: dict) -> dict:
    """{chances or None, usd, reason, why} from the later-message prompt."""
    import smart_route as sr
    o, last = {**sr._opts(config), **(picker.OPUS if reader == "opus" else {})}, {}
    prompt = (picker.ROOT / "context" / f"picker_{reader}_later.md").read_text(encoding="utf-8").strip()
    extra = {"output_config": {"effort": "low", "format": {
        "type": "json_schema", "schema": picker.S_OPUS if reader == "opus" else picker.S_HAIKU}}}
    if reader == "haiku":      # as picker.py: thinking off is faster; Opus 5.5 refuses "disabled"
        extra = {"thinking": {"type": "disabled"}, **extra}
    t0 = time.monotonic()
    with picker.forced(picker.DEFAULT):      # marks the call as tracking
        c = picker.chances(sr._request(o, config, [{"type": "text", "text": prompt}], user, 1000, READ_S, None, "later-" + reader, False,
                                       extra, last=last))
    return {"chances": c and {m: c[m] for m in picker.MODELS}, "usd": last.get("usd"), "seconds": round(time.monotonic() - t0, 2),
            "reason": last.get("reason") or (None if c else "bad_answer"), "why": (c or {}).get("why", "")}


def later_pick(kind: str, haiku: dict | None, opus: dict | None, floor: bool) -> dict:
    """What 10p or 17p would pick from the two ratings. A needed Opus rating that is missing: no pick."""
    if not haiku:
        return {"model": None, "reason": "no_haiku"}
    asked = picker.asks(haiku, kind)
    if asked and not opus:
        return {"model": None, "reason": "no_opus", "asked": True}
    raw = picker.cheapest(opus if asked else haiku, kind)
    return {"model": "sonnet" if floor and raw == "haiku" else raw, "raw": raw, "asked": asked}


def _later(data_dir, config: dict, row: dict, text: dict, mine: bool, alive=None) -> int:
    """Rate one later message and write it. Private: nothing is written. alive(): False once the chat turned private."""
    import smart_route as sr
    alive = alive or (lambda: True)
    if sr._sensitive(sr.flat([text[k] for k in ("case", "reply", "work", "joined", "next")])):
        return 0
    why = {}
    route = row.get("route") or {}
    ruled = "named" if route.get("named") else "class" if route.get("class") else None
    if ruled and not row["queued"]:      # a rule after the pick decided: no other picker's pick applies
        row["others"] = {k: {"model": None, "reason": ruled} for k in ("10p", "17p")}
    elif not row["queued"]:
        user = _shown(text["case"])
        for reader in ("haiku", "opus"):
            if not alive():
                return 0
            row["read"][reader] = got = _ask(reader, user, config)
            why[reader] = got.pop("why")
        floor = row["surface"] == "code" and route.get("class") != "light"      # Relay's own floor
        row["others"] = {k: later_pick(k, row["read"]["haiku"]["chances"], row["read"]["opus"]["chances"], floor)
                         for k in ("10p", "17p")}
    with _LOCK:
        if not alive():
            return 0
        _append(data_dir, FILE_NAME, row)      # the row first: a failed text write must not buy the ratings again
        if mine:
            _append(data_dir, TEXT_NAME, {**text, "why": why})
    return 1


def _append(data_dir, name: str, row: dict) -> None:
    with open(Path(data_dir) / name, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def _purge(data_dir, now: float) -> None:
    """Delete recorded text older than KEEP_DAYS."""
    import picker_stats
    p = Path(data_dir) / TEXT_NAME
    if not p.exists():
        return
    old = picker_stats._lines(p)
    keep = [r for r in old if now - float(r.get("ts") or 0) < KEEP_DAYS * 86400]
    if len(keep) < len(old):
        p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in keep), encoding="utf-8")


def _forget(c: dict) -> None:
    with _LOCK:
        _chats[:] = [x for x in _chats if x is not c]


def _alive(c: dict) -> bool:
    """A turn is still wanted: a Code one always, a chat one until its chat turned private or it was dropped."""
    with _LOCK:
        return c.get("surface") == "code" or any(x is c for x in _chats)


def _failed(task) -> None:
    _fails[task] = _fails.get(task, 0) + 1


def _owner() -> bool:
    import activation
    return not os.path.lexists(picker.ROOT / activation.POLICY_NAME)


# --------------------------------------------------------------------------- one pass

def run_once(data_dir, config: dict, plan_fn, now: float | None = None, projects=None) -> int:
    """Works out every message that waits. Returns how many rows were written."""
    global _last_later
    import learning_switch
    import pause
    import smart_route as sr
    now = time.time() if now is None else now
    try:
        (Path(data_dir) / PART_NAME).unlink(missing_ok=True)
    except OSError:
        pass
    slow = now - _last_later >= LATER_S
    if slow:
        _purge(data_dir, now)
        _last_later = now      # also when the pass ends below: the text file is not reread every minute
    if (not sr._opts(config).get("enabled") or pause.is_paused(now, data_dir) or not learning_switch.is_on(data_dir) or sr._paused()
            or not _learning(data_dir, config, now).get("window")):
        return 0
    done = {r["task"] for r in rows(data_dir)} | {t for t, k in _fails.items() if k >= FAILS}
    with _LOCK:      # what is done, failed twice or too old is forgotten; a turn added at this instant stays
        todo = [c for c in _chats if c["task"] not in done and 0 <= now - c["ts"] < FRESH_S]
        _chats[:] = todo
    n, mine = 0, _owner()
    for c in [c for c in todo if c["on"] != "later"] + _code(data_dir, set(done), now, projects):
        try:
            if sr._sensitive(c["text"]):
                _forget(c)
                continue
            text = sr._clip(c["text"]) if c["surface"] == "code" and len(c["text"]) > 20000 else c["text"]
            req = {"text": text, "typed": text, "raw": text, "first": True, "current": None, "chat_tokens": 0,
                   "attachments": c["files"], "files": [], "pasted_chars": 0, "surface": c["surface"], "log": False,
                   "session": None, "effort": None}
            others = {}
            for k in picker.KINDS:
                if k != c["on"] and _alive(c):
                    others[k] = one(k, req, plan_fn)
            with _LOCK:
                if not _alive(c):
                    continue
                _append(data_dir, FILE_NAME, {"task": c["task"], "ts": c["ts"], "on": c["on"], "surface": c["surface"], "others": others})
            n += 1
            _forget(c)
        except Exception:
            _failed(c["task"])
    for c in todo:
        if c["on"] == "later":
            try:
                n += _later(data_dir, config, *_later_chat(c), mine, lambda c=c: _alive(c))
                _forget(c)
            except Exception:
                _failed(c["task"])
    if slow:
        for row, text in _later_code(data_dir, done, now, projects):
            try:
                n += _later(data_dir, config, row, text, mine)
            except Exception:
                _failed(row["task"])
    return n
