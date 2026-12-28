"""Per-message stats for the owner's Relay page (his ask, 28 Nov 16:50): for his last messages since the new
version, Relay's pick against the model that actually answered.

- Each Code tab task in learning.db is matched to its turn in the Claude Code chat file (prompt hash, or the
  saved first 300 characters), in order within the session.
- Usage: the turn's real requests (input, cache read, cache write, output tokens) priced on the model used and on
  Relay's pick. pick_cost leaves out the re-read a switch costs (rule 108); pick_reread (4 Dec 2026, only when
  the pick is another model) is that re-read for the turn's first request, kept apart so pick_cost means what it did.
- Relay's pick (judge.code_pick): the one he could see (tasks.routed_to, or the chip's /route answer for that exact
  text), else the one Relay worked out as the message was sent (v5_routes.jsonl). That last kind has seen false: it is
  scored for accuracy and never counted as advice he took or ignored. None of these: pick null, verdict
  "pick unknown". tasks.suggested (learning.recommend) is never used.
- Accuracy (verdict per message):
    pick stronger than the model used, or Opus on Opus: "right" (no API call; a stronger model is no worse)
    otherwise judge.judge_one, only when judge.plan can say something about the pick: it answers the same message
      (or the stronger model does) and the judge (judge.judge_model) compares blind, with the tool results when the tools only read; a turn
      that changed things is reviewed from its trail, only when the pick is the model that ran
    a weaker pick on a turn that changed things: "unknown" (the pick never ran, so nothing can be claimed)
    sensitive text, a private chat, a short reply that led to no work, or a turn not found: "unknown" (never sent)
- used_verdict ("good" or "bad", only on some rows): when Relay's pick has no right or wrong (not recorded, or
  nothing could be said about it) but a check was bought about the model that really answered. It is that model's
  verdict, counted apart and never part of Relay's accuracy.
  Verdicts are learning.db outcomes (judge "auto", "evidence" or "outcome"; candidate = Relay's pick), so nothing is
  paid twice; "estimate" verdicts bought before 28 Nov evening are still read.
- clicked: true on a row when he clicked any Relay choice for that message, whether or not the model he used is
  the pick (he has taken its advice either way).
- The two paid weeks (judge.in_window; no check is ever bought after them) and the owner's remote switch
  (learning_switch.py): the same rules as judge.py, the same money limits, one lock (a pass is skipped while the other holds it) and one check a job between the two.
  Messages are read as judge.typed_text reads them.
- Writes data/msg_stats.json: rows {task, ts, pick, used, verdict, basis, used_cost, pick_cost, pick_reread}, every message since the
  new version (the newest LIMIT_ROWS of each kind are re-checked, and any older row still pending; the rest are
  carried over); Chat tab
  turns (chat_capture.py) are rows too, judged only by judge.run_once, with no costs; costs in US$ for this
  PC only (the public page gets only counts and a percentage, via relay_stats.py). Never any message text.
Not owner only: it ships in the friend pack (build_pack.py RELAY_FILES) because judge.py's worker runs it on each PC.
It writes data/msg_stats.json on that PC only; its judging calls go through judge.py on that PC's own key.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import random
import time
from datetime import datetime
from pathlib import Path

import budget
import judge
import pick_record
import turn_cost

RANK = {"haiku": 0, "sonnet": 1, "opus": 2}
PROJECTS = Path(os.path.expanduser("~")) / ".claude" / "projects"
OUT_NAME = "msg_stats.json"
LIMIT_ROWS = 200
CHAT_SOURCES = ("chat-web", "chat-desktop")
# a click on any Relay choice (the chips' events through server.save_event, and the Code tab mod's)
CLICK_EVENTS = ("switched", "chosen", "choice", "picked", "split_added", "cache_switch", "failed")
CLICK_SOURCE = {"code": "claude-code", "extension": "chat-web", "desktop": "chat-desktop"}     # no surface = the mod
CLICK_SLACK_S, CLICK_WINDOW_S = 5.0, 900.0     # a click goes to a message sent up to 15 minutes after it


_FOUND: dict = {}       # (projects, session) -> its chat file


def find_transcript(session: str, projects: Path = PROJECTS) -> Path | None:
    if not session:
        return None
    found = _FOUND.get((projects, session))
    if found is None or not found.is_file():             # looking through every project folder took 16 ms, 3 times a pick
        hits = sorted(Path(projects).glob(f"*/{session}.jsonl"))
        found = hits[0] if hits else None
        if found:
            _FOUND[projects, session] = found
    return found


def _real_prompt(d: dict) -> tuple[str, bool] | None:
    """The owner's typed text when this line is a real prompt (same filter as judge.read_turn), or a message he
    sent while Claude was working (stored as a queued_command attachment): (text, queued)."""
    if d.get("isSidechain"):                             # a helper's own prompt is not a job (judge.read_turn skips it)
        return None
    att = d.get("attachment") if d.get("type") == "attachment" else None
    if isinstance(att, dict) and att.get("type") == "queued_command":
        text = judge.typed_text(judge._queued(d) or "")  # not a helper's report (isMeta)
        return (text, True) if text else None
    text = judge._typed(d)
    return (text, False) if text else None


# One strength scale for model and effort (rule 161, 29 Nov): each model starts three steps above the one below,
# so Sonnet extra sits level with Opus low and next to Opus medium. A choice within NEAR_STEPS of Relay's counts as
# using Relay.
EFFORTS = ("low", "medium", "high", "xhigh", "max")
STEP_START = {"haiku": 0, "sonnet": 3, "opus": 6, "fable": 9}
NEAR_STEPS = 1


def followed(pick, pick_effort, used, used_effort) -> bool:
    """Did he use Relay's advice? With both efforts known: within NEAR_STEPS on the scale. Else: the same model."""
    if pick in STEP_START and used in STEP_START and pick_effort in EFFORTS and used_effort in EFFORTS:
        gap = (STEP_START[pick] + EFFORTS.index(pick_effort)) - (STEP_START[used] + EFFORTS.index(used_effort))
        return abs(gap) <= NEAR_STEPS
    return bool(used) and pick == used


def _route_efforts(data_dir) -> dict:
    """{(task id, model): the effort Relay suggested with that model}, the newest route of a task last. A row's effort
    belongs to its final pick (kept_model, else rec, as judge.route_pick reads it), not to v5_model: keyed by v5_model,
    a class, named, raised or kept pick found no effort and "followed" fell back to "same model" (fixed 4 Dec 2026)."""
    out = {}
    for r in judge._read_lines(judge._data_dir(data_dir) / "v5_routes.jsonl"):
        if isinstance(r, dict):
            out[(r.get("task"), judge.route_pick(r) or r.get("v5_model"))] = r.get("effort")
    return out


def _note_followed(data_dir, learn, rows: list) -> None:
    """pick_effort, used_effort (the Chat tab's is in its task row) and followed on each row with a pick and a model."""
    routes = _route_efforts(data_dir)
    for r in rows:
        if not (r.get("pick") and r.get("used")) or r.get("seen") is False:      # he cannot follow what he never saw
            continue
        if r.get("surface") == "chat":
            got = learn._exec("SELECT effort FROM tasks WHERE id=?", (r["task"],), fetch=True)
            r["used_effort"] = got[0][0] if got else None
        r["pick_effort"] = routes.get((r["task"], r["pick"]))
        r["followed"] = followed(r["pick"], r["pick_effort"], r["used"], r.get("used_effort"))


TOKENS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")
_CHATS: dict = {}       # chat file -> what was read of it so far (_chat); only the chats of the last pass


def turns(data: bytes) -> list[dict]:
    """[{prompts, start, end, model, requests, tools, stop}] for each job; end = where the next one starts. A message
    sent while Claude was working joins the job it was sent into (judging half a job saw an unfinished reply, 28 Nov).
    stop = the last reply line's stop_reason ("tool_use": Claude had not finished there)."""
    return _scan(io.BytesIO(data), _unread())["turns"]


def _unread() -> dict:
    """turns; pos: the next byte to read; size; mark: the last bytes read; lines read, timed: (line, time) of the last
    one with a time; private: where the chat became someone else's (judge.private_line)."""
    return {"turns": [], "pos": 0, "size": 0, "mark": b"", "lines": 0, "timed": None, "private": None}


def _chat(path: Path) -> dict:
    """What a chat file holds, without its text beyond his own messages. A pass every ten minutes read a gigabyte of
    chats whole and kept it in memory (28 Dec 2026), so: line by line, and only what was added since the last look.
    A file that was rewritten is read again from the start."""
    st = path.stat()
    now, chat = (st.st_size, st.st_mtime_ns), _CHATS.get(path)
    if chat and chat["seen"] == now:
        return chat
    with open(path, "rb") as f:
        if chat:
            f.seek(chat["pos"] - len(chat["mark"]))
            if f.read(len(chat["mark"])) != chat["mark"]:
                chat = None
        if not chat:
            chat = _unread()
            f.seek(0)
        _CHATS.pop(path, None)      # stored again only after a full scan: half of one breaks the next seek
        _scan(f, chat)
    chat["seen"] = now
    _CHATS[path] = chat
    return chat


def _quiet(chat: dict, now: float, quiet_s: float) -> bool:
    """judge.quiet, from what _scan noted."""
    n, when = chat["timed"] or (0, 0.0)
    return chat["lines"] - n >= 200 or now - when >= quiet_s


def _turn_text(path: Path, chat: dict, n: int, context_chars: int) -> dict | None:
    """judge.read_turn for job n, reading only that job and as many before it as the context needs."""
    jobs, back = chat["turns"], 1
    while True:
        first = max(0, n - back)
        got = judge.read_turn(path, context_chars, upto=jobs[n]["end"], start=jobs[first]["start"] if first else 0)
        if not got or not first or len(got["context"]) >= context_chars:
            break
        back *= 4
    if got and chat["private"] is not None and chat["private"] < jobs[n]["end"]:
        got["excluded"] = True
    return got


def _scan(lines, chat: dict) -> dict:
    """Adds the lines of an open file, from chat["pos"] on, to chat."""
    out, pos, raw = chat["turns"], chat["pos"], b""
    for raw in lines:
        try:
            d = json.loads(raw)
        except ValueError:
            if not raw.endswith(b"\n"):
                break                                    # still being written: read again next time
            d = None
        start, pos = pos, pos + len(raw)
        chat["lines"] += 1
        chat["mark"], raw = raw[-200:], b""
        if out:
            out[-1].pop("checks", None)                  # this job or what follows it changed
        if not isinstance(d, dict):
            continue
        try:
            chat["timed"] = chat["lines"], datetime.fromisoformat(d["timestamp"]).timestamp()
        except (ValueError, KeyError, TypeError):
            pass
        if chat["private"] is None and judge.private_line(d):
            chat["private"] = start
        got = _real_prompt(d)
        if got is not None:
            prompt, queued = got
            if queued and out:
                out[-1]["prompts"].append(prompt)
                continue
            if out:
                out[-1]["end"] = start
            out.append({"prompts": [prompt], "start": start, "end": None, "model": None, "requests": {}, "tools": 0,
                        "stop": None, "uuid": d.get("uuid")})
            continue
        msg = d.get("message")
        if not out or d.get("type") != "assistant" or d.get("isSidechain") or not isinstance(msg, dict):
            continue
        mid = str(msg.get("id") or "")
        if mid.startswith("msg_hook_"):
            continue
        out[-1]["stop"] = msg.get("stop_reason")
        fam = turn_cost.family(msg.get("model"))
        if fam:
            out[-1]["model"] = fam
            out[-1]["effort"] = d.get("effort")                  # Claude Code writes it on each reply line
        for b in msg.get("content") if isinstance(msg.get("content"), list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                out[-1]["tools"] += 1
        if msg.get("usage"):
            out[-1]["requests"][mid or f"line{start}"] = {k: msg["usage"].get(k) for k in TOKENS}   # the last line of a message wins
    chat["pos"], chat["size"] = pos, pos + len(raw)
    if out:
        out[-1]["end"] = chat["size"]
    return chat


def price(fam: str, requests: dict) -> float:
    usd = 0.0
    for u in requests.values():
        inp, read = int(u.get("input_tokens") or 0), int(u.get("cache_read_input_tokens") or 0)
        write, out = int(u.get("cache_creation_input_tokens") or 0), int(u.get("output_tokens") or 0)
        p = turn_cost.prices(fam, inp + read + write)
        usd += inp * p["in"] + read * p["read"] + write * p["write"] + out * p["out"]
    return round(usd / 1e6, 6)


def reread(fam: str, requests: dict) -> float:
    """What the pick would have paid on top of pick_cost to re-read the chat (rule 108): the turn's first request read
    a warm cache on the model used; on another model that part is written, not read. USD; 0 with no cache read."""
    first = next(iter(requests.values()), None) or {}
    read = int(first.get("cache_read_input_tokens") or 0)
    if not read:
        return 0.0
    inp, write = int(first.get("input_tokens") or 0), int(first.get("cache_creation_input_tokens") or 0)
    p = turn_cost.prices(fam, inp + read + write)
    return round(read * (p["write"] - p["read"]) / 1e6, 6)


def _matches(task: dict, prompt: str) -> bool:
    if task["hash"] and hashlib.sha256(prompt.encode("utf-8", "replace")).hexdigest() == task["hash"]:
        return True
    squash = lambda s: " ".join(str(s or "").split())[:120]       # noqa: E731  spacing differs between copies
    ex = squash(task["excerpt"])
    return len(ex) >= 8 and squash(prompt) == ex


def _tasks(learn, since: float, limit_rows: int) -> list[dict]:
    rows = learn._exec("SELECT id, ts, session, routed_to, sensitive, prompt_excerpt, prompt_hash FROM tasks "
                       "WHERE source='claude-code' AND ts>=? ORDER BY id DESC LIMIT ?", (since, limit_rows),
                       fetch=True)
    return [{"task": r[0], "ts": float(r[1]), "session": r[2] or "", "routed_to": r[3],
             "sensitive": bool(r[4]), "excerpt": r[5], "hash": r[6]} for r in reversed(rows)]


def _chat_rows(data_dir, learn, since: float, pending: dict) -> tuple[list[dict], int]:
    """(Chat tab rows, the first task id of the newest LIMIT_ROWS): the pick the chip showed against the model that
    answered. pending = older rows to check again. No API call here and no text: judge.run_once judges them while
    chat_capture still holds the text."""
    got = learn._exec(f"SELECT id, ts, routed_to, model FROM tasks WHERE source IN {CHAT_SOURCES} AND ts>=? "
                      "ORDER BY id DESC LIMIT ?", (since, -1 if pending else LIMIT_ROWS), fetch=True)
    floor = got[:LIMIT_ROWS][-1][0] if got else 0
    waiting = {q.get("task") for q in judge.load_queue(data_dir) if q.get("capture")}
    rows = []
    for task, ts, pick, used in reversed([g for g in got if g[0] >= floor or g[0] in pending]):
        pick = pick if pick in RANK else None
        used = used if used in RANK else None
        seen = True
        if pick is None:        # pick_record.py (4 Dec 2026): the pick worked out for it, marked as never seen
            rec = pick_record.get(learn, task) or {}
            if rec.get("pick") in RANK:
                pick, seen = rec["pick"], bool(rec.get("shown"))
        if pick is None:
            verdict = "pick unknown"
        elif used is None:
            verdict = "unknown"
        elif _by_rule(pick, used):
            verdict = "right"
        else:
            verdict = _verdict(learn, [task], pick) or ("pending" if task in waiting else "unknown")
        row = {"task": task, "ts": float(ts), "pick": pick, "used": used, "verdict": verdict,
               "used_cost": 0.0, "pick_cost": 0.0, "surface": "chat"}
        if not seen:
            row["seen"] = False
        _note_basis(row)
        _note_used(learn, row, [task])
        rows.append(row)
    return rows, floor


def _events(data_dir) -> list[dict]:
    """His clicks on a Relay choice: the log the route hook keeps, and the files it has not moved there yet.
    A dismissed dialog, a rating and an undo are not choices."""
    d = judge._data_dir(data_dir)
    rows = judge._read_lines(d / "mod_events.log")
    for p in sorted((d / "mod_events").glob("*.json")):
        try:
            rows.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return [r for r in rows if isinstance(r, dict) and r.get("event") in CLICK_EVENTS
            and not (r.get("event") == "failed" and r.get("value") == "undo")]


def _clicked(data_dir, learn, since: float) -> set:
    """Ids of the tasks he clicked a Relay choice for. An event that names its task (the mod's) is that task's. A
    chip's click belongs to the first message sent from its surface after it, within CLICK_WINDOW_S (he clicks while
    he types; a Chat tab message is logged when its reply ends), and in its session when both name one."""
    events = _events(data_dir)
    if not events:
        return set()
    tasks = learn._exec("SELECT id, ts, source, session FROM tasks WHERE source IN "
                        "('claude-code','chat-web','chat-desktop') AND ts>=? ORDER BY ts, id",
                        (since - CLICK_WINDOW_S,), fetch=True)
    out = set()
    for e in events:
        try:
            if e.get("task") not in (None, ""):
                out.add(int(e["task"]))
                continue
            at = float(e["ts"])
        except (TypeError, ValueError, KeyError):
            continue
        source = CLICK_SOURCE.get(str(e.get("surface") or "code"))
        hit = next((t for t, ts, src, session in tasks
                    if src == source and at - CLICK_SLACK_S <= float(ts) <= at + CLICK_WINDOW_S
                    and (not e.get("session") or not session or e["session"] == session)), None)
        if hit is not None:
            out.add(hit)
    return out


def _by_rule(pick: str, used: str) -> bool:
    """Right with no check: the model that ran was weaker than the pick, or both were Opus (nothing stronger to compare
    with). Such a pick can never be wrong, so it says nothing about over-picking."""
    return RANK[pick] > RANK[used] or pick == used == "opus"


def _note_basis(row: dict) -> None:
    """basis on a scored row (4 Dec 2026): "rule" (right with no check, _by_rule) or "tested" (a judge compared the
    answers). The page's headline mixes both; the tested share is the only real measure of cheap picks."""
    if row.get("verdict") in ("right", "wrong") and row.get("pick") in RANK and row.get("used") in RANK:
        row["basis"] = "rule" if _by_rule(row["pick"], row["used"]) else "tested"


def accuracy(rows: list) -> dict:
    """{"all": [right, scored], "tested": [right, scored, low %, high %]}: the headline and the tested part alone, with
    a 95% Wilson range (honest on small counts: 15 of 19 is 79%, somewhere between 57% and 92%)."""
    scored = [r for r in rows if r.get("verdict") in ("right", "wrong")]
    tested = [r for r in scored if r.get("basis") == "tested"
              or (r.get("basis") is None and r.get("pick") in RANK and r.get("used") in RANK
                  and not _by_rule(r["pick"], r["used"]))]
    right_t = sum(r["verdict"] == "right" for r in tested)
    low, high = wilson(right_t, len(tested))
    return {"all": [sum(r["verdict"] == "right" for r in scored), len(scored)],
            "tested": [right_t, len(tested), low, high]}


def wilson(k: int, n: int, z: float = 1.96) -> tuple:
    """95% range for k successes in n, in whole percent; (0, 100) when n is 0."""
    if n <= 0:
        return 0, 100
    p = k / n
    mid = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / (1 + z * z / n)
    return round(100 * max(0.0, mid - half)), round(100 * min(1.0, mid + half))


def _right(verdict: str) -> str:
    return "right" if verdict in ("same", "free_better", "good", "best") else "wrong"


def _verdict(learn, task_ids: list, pick: str, judges: str = "('auto','evidence','outcome','estimate')") -> str | None:
    marks = ",".join("?" * len(task_ids))
    rows = learn._exec(f"SELECT verdict FROM outcomes WHERE task_id IN ({marks}) AND "
                       f"judge IN {judges} AND candidate=? ORDER BY id DESC LIMIT 1",
                       (*task_ids, pick), fetch=True)
    return _right(rows[0][0]) if rows else None


def _note_used(learn, row: dict, task_ids: list) -> None:
    """used_verdict: what a check of its own work said about the model that answered (never an estimate), on a row
    where Relay's pick has no right or wrong. It is never counted in Relay's accuracy."""
    if row["used"] in RANK and row["verdict"] not in ("right", "wrong"):
        got = _verdict(learn, task_ids, row["used"], judge.DONE_JUDGES)
        if got:
            row["used_verdict"] = "good" if got == "right" else "bad"


def build(data_dir, learn, cfg, **kw) -> dict | None:
    """The stats rows; judges what still needs it, up to `limit` calls (none: the week's money decides). None
    when another judge pass holds the lock: this one is skipped."""
    with judge.only_one(data_dir) as free, learn.kept_open():
        return _build(data_dir, learn, cfg, **kw) if free else None


def _build(data_dir, learn, cfg, projects: Path = PROJECTS, post=None, now: float | None = None, rng=None,
           limit: int | None = None, since: float | None = None, hook_state: dict | None = None) -> dict:
    import datetime as _dt
    live = now is None                                  # no injected clock: each purchase reads the time again
    now = time.time() if now is None else now
    rng = rng or random.Random()
    base = judge.live_opts(data_dir, cfg)
    o = judge.in_window(data_dir, base, now)
    since = (_dt.datetime(2026, 11, 28, 3, 51, tzinfo=budget.IST).timestamp() if since is None else since)
    if not o["enabled"]:
        limit = 0                                       # also the owner's remote switch, whatever limit is passed
    elif limit is None:
        limit = float("inf")
    log_rows = judge.read_log(data_dir)
    # turns judge.run_once is about to take: it goes first, then its verdict is reused here
    queued = set() if o.get("over") else {q.get("task") for q in judge.load_queue(data_dir)}
    hook_state = judge._hook_state(data_dir) if hook_state is None else hook_state
    pool_cfg = judge.pool_cfg(o)
    post = post or judge.default_post(o)
    cache: dict[str, dict] = {}
    rows, assigned = [], []
    previous = _previous(data_dir)
    # an older row still pending is checked again, or it would stay pending for good. Then every message of the
    # sessions involved is matched, in order, so a repeated message finds its own turn
    stale = {r["task"]: r for r in previous if r.get("verdict") == "pending" and not r.get("surface")}
    every = _tasks(learn, since, -1 if stale else LIMIT_ROWS)
    newest = every[-LIMIT_ROWS:]
    wanted = {t["task"] for t in newest} | set(stale)
    sessions = {t["session"] for t in every if t["task"] in wanted}
    for t in (x for x in every if x["session"] in sessions):
        # before the turn is found: by the task id (4 Dec 2026: this lookup used no task id, so a message whose turn
        # was not found stayed "pick unknown" even when its pick was recorded)
        pick, source = judge.code_pick(data_dir, t["routed_to"], "", t["ts"], t["task"], learn)
        row = {"task": t["task"], "ts": t["ts"], "pick": pick, "used": None,
               "verdict": "unknown" if pick else "pick unknown", "used_cost": 0.0, "pick_cost": 0.0}
        if source in ("route", "unseen"):
            row["seen"] = False
        if t["task"] in stale:                          # as it was, in case its turn is gone
            row = {**stale[t["task"]], "verdict": "unknown"}
            pick = pick or row.get("pick")
        if t["task"] in wanted:
            rows.append(row)
        if t["session"] not in cache:
            path = find_transcript(t["session"], projects)
            chat = _chat(path) if path else _unread()
            tl = chat["turns"]
            cache[t["session"]] = {"tl": tl, "path": path, "cursor": 0, "size": chat["size"], "chat": chat,
                                   "quiet": _quiet(chat, now, float(o["quiet_s"])),
                                   "flat": [(i, p) for i, tn in enumerate(tl) for p in tn["prompts"]]}
        c = cache[t["session"]]
        hit = next((k for k in range(c["cursor"], len(c["flat"])) if _matches(t, c["flat"][k][1])), None)
        if hit is None:
            continue
        c["cursor"] = hit + 1
        if pick is None or row.get("seen") is False:     # the chip's answer is looked up by the message itself
            pick, source = judge.code_pick(data_dir, t["routed_to"], c["flat"][hit][1], t["ts"], t["task"], learn)
            row.pop("seen", None)
            if source in ("route", "unseen"):
                row["seen"] = False
        row["pick"] = t["pick"] = pick
        row["verdict"] = "unknown" if pick else "pick unknown"
        assigned.append((t, row, c["flat"][hit][0]))
    for path in set(_CHATS) - {c["path"] for c in cache.values()}:
        del _CHATS[path]
    # one job can hold several messages (sent while Claude worked): its cost is split, it is judged once per pick
    jobs: dict = {}
    for t, _row, ti in assigned:
        jobs.setdefault((t["session"], ti), []).append(t["task"])
    done: dict = {}
    settings = _settings(o)
    for t, row, ti in assigned:
        c = cache[t["session"]]
        turn, pick = c["tl"][ti], t["pick"]
        used = turn["model"]
        if used is None or t["task"] not in wanted:     # the others only take their turn and share its cost
            continue
        job = jobs[(t["session"], ti)]
        n = len(job)
        row.update(used=used, used_cost=round(price(used, turn["requests"]) / n, 6), used_effort=turn.get("effort"))
        if used == "fable" and ((cfg or {}).get("router_v5") or {}).get("fable_pick") is True:
            try:                                         # rule 221: a free evidence row for his own Fable use
                import fable_pick
                fable_pick.note_use(data_dir, t["task"], ts=t["ts"])
                row["evidence"] = "fable"
            except Exception:
                pass
        if pick is None:
            continue
        row["pick_cost"] = round(price(pick, turn["requests"]) / n, 6)
        if pick != used:
            row["pick_reread"] = round(reread(pick, turn["requests"]) / n, 6)
        if used not in RANK:                             # Fable: no replay or ranking for it, so no claim (as for chats)
            continue
        key = (t["session"], ti, pick)
        if _by_rule(pick, used):
            row["verdict"] = "right"
            continue
        if key in done:
            row["verdict"] = done[key]
            continue
        known = _verdict(learn, job, pick)              # any message of the job: the queue judges it under the last
        if known:
            row["verdict"] = done[key] = known
            continue
        running = turn["end"] == c["size"] and (turn["stop"] == "tool_use" or not c["quiet"])
        if running or queued.intersection(job):
            row["verdict"] = "pending"
            continue
        job_key = f"{t['session']}:{turn['uuid'] or turn['start']}"               # as judge.job_of names it
        if judge.asked(log_rows, job, pick, now) or job_key in judge.paid_jobs(log_rows):
            done[key] = row["verdict"] = "unknown"
            continue
        item = {"task": t["task"], "model": used, "session": t["session"]}
        rt, checks = None, turn.setdefault("checks", {})    # what can be checked, until the job or a setting changes
        excluded = ((hook_state.get("sessions") or {}).get(t["session"]) or {}).get("excluded")
        ask = (pick, t["sensitive"], bool(excluded), settings)
        if ask not in checks:
            rt = _turn_text(c["path"], c["chat"], ti, int(o["context_chars"]))
            task_row = {"category": None, "sensitive": t["sensitive"], "source": "claude-code"}
            checks[ask] = (None if judge.skip_reason(item, rt, task_row, hook_state, o)
                           else judge.plan(rt, used, pick, o))
        todo = checks[ask]
        if todo is None or todo[1] != pick:              # nothing grounded can be said about the pick
            done[key] = row["verdict"] = "unknown"
            continue
        if live and limit > 0:                          # a long pass: the window and week as they are now
            now = time.time()
            o = judge.in_window(data_dir, base, now)
            limit = limit if o["enabled"] else 0
        row["verdict"] = "unknown" if o.get("over") else "pending"     # after the two weeks nothing is bought
        if (limit <= 0 or not judge.log_writable(data_dir)
                or not judge.affordable(o, judge.worst_usd(o, todo[0], used, pick), now)):
            continue
        rt = rt or _turn_text(c["path"], c["chat"], ti, int(o["context_chars"]))
        spend = judge.spender(data_dir, pool_cfg, now, {"task": t["task"], "candidate": pick, "job": job_key,
                                                        "via": "msg_stats"})
        res = judge.judge_one(item, rt, o, post, rng, spend, pick=pick)
        if res["usd"] or res["verdict"]:
            limit -= 1
        entry = {"ts": now, "task": t["task"], "opus": used == "opus", "usd": res["usd"], "mode": res.get("mode"),
                 "verdict": res["verdict"], "candidate": pick, "via": "msg_stats", "job": job_key}
        judge.log_result(data_dir, entry)
        log_rows.append(entry)                          # one check a job, within this pass too
        if res["verdict"]:
            learn.record_outcome(int(t["task"]), judge.JUDGE_OF[res["mode"]], res["verdict"], candidate=pick,
                                 note=judge.note("msg_stats", res["mode"], res["reason"]))
            row["verdict"] = _right(res["verdict"])
        else:
            row["verdict"] = "unknown"                  # unclear or a failed call: nothing recorded
        done[key] = row["verdict"]
    for t, row, ti in assigned:
        _note_used(learn, row, jobs[(t["session"], ti)])
        _note_basis(row)
    # Only the newest LIMIT_ROWS of each kind (and older pending rows) are re-checked; the rest stay as last
    # written, so totals never shrink.
    chat, chat_floor = _chat_rows(data_dir, learn, since, {
        r["task"]: r for r in previous if r.get("verdict") == "pending" and r.get("surface") == "chat"})
    floors = {None: newest[0]["task"] if newest else 0, "chat": chat_floor}
    again = {(r.get("surface"), r["task"]) for r in rows + chat}
    older = [r for r in previous
             if r.get("task", 0) < floors.get(r.get("surface"), 0) and r.get("ts", 0) >= since
             and (r.get("surface"), r.get("task")) not in again]
    _note_followed(data_dir, learn, rows + chat)
    clicked = _clicked(data_dir, learn, since)
    for r in rows + chat:
        if r["task"] in clicked:
            r["clicked"] = True
    return {"since": _iso(since), "generated_at": _iso(now),
            "rows": sorted(older + rows + chat, key=lambda r: r.get("ts", 0))}


def _settings(o: dict) -> str:
    """Everything outside the chat that decides whether a job can be checked."""
    try:
        import privacy
        return repr((sorted(o.items()), privacy.load_terms()))
    except ImportError:
        return repr(sorted(o.items()))


def _previous(data_dir) -> list:
    try:
        return list(json.loads((judge._data_dir(data_dir) / OUT_NAME).read_text(encoding="utf-8"))["rows"])
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _iso(ts: float) -> str:
    import datetime as _dt
    return _dt.datetime.fromtimestamp(ts, budget.IST).isoformat(timespec="seconds")


def write(data_dir, stats: dict) -> Path:
    p = judge._data_dir(data_dir) / OUT_NAME
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(stats), encoding="utf-8")
    os.replace(tmp, p)
    return p


def update(data_dir, learn, cfg, **kw) -> dict | None:
    """One pass for the judge Worker: build (judging within the daily limit) and write the file. None, and nothing
    written, while another judge pass holds the lock."""
    with judge.only_one(data_dir) as free, learn.kept_open():
        if not free:
            return None
        stats = _build(data_dir, learn, cfg, **kw)
        write(data_dir, stats)
    return stats


if __name__ == "__main__":
    import argparse
    import learning
    import relay as relay_core
    ap = argparse.ArgumentParser(description="Per-message Relay stats for this PC.")
    ap.add_argument("--limit", type=int, default=0, help="API judgings allowed in this run (0 = none, a dry run)")
    a = ap.parse_args()
    d = judge._data_dir(None)
    s = update(d, learning.Learning(d / "learning.db"), relay_core.load_config(), limit=a.limit)
    if s is None:
        raise SystemExit("Another judge pass is running. Try again in a minute.")
    v = [r["verdict"] for r in s["rows"]]
    print(f"{len(v)} messages: "
          + ", ".join(f"{k} {v.count(k)}" for k in ("right", "wrong", "unknown", "pick unknown", "pending")))
    acc = accuracy(s["rows"])
    (ra, na), (rt, nt, lo, hi) = acc["all"], acc["tested"]
    print(f"Accuracy {ra} of {na}; of those, checked by a judge: {rt} right of {nt}"
          + (f" ({round(100 * rt / nt)}%, 95% range {lo}% to {hi}%)." if nt else ".")
          + f" The other {na - nt} were right by rule (the model that ran was weaker, or both Opus).")
