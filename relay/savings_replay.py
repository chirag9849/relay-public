"""The replay that daily_savings.py prices with: Claude Code transcripts in, per request costs out. Read-only, standard
library only, and it ships to friends. Nothing from a transcript is kept except token counts, times, the model family
and the effort; message words are only looked at to count prompts and to spot a Relay test session.

A conversation is one main thread or one helper transcript: {"kind": "main" | "sub", "rs": [request, ...], "sid", "folder"}.
A request keeps t, fam, model, ctx (whole context), cr, c5, c1 (cache read and writes), out, think (thinking tokens),
effort and p (the prompt turn). sim() re-prices one conversation with a prefix cache per model family and an optional
compaction window (the levers_* replay this was copied from, cut to what daily_savings uses).

Filters: Relay's own test folders and test sessions are always left out. More can be named in data/savings_filters.json
(optional, not shipped): {"project_parts": ["..."], "mode_re": "..."}. A project folder whose name contains one of the
parts is skipped, and a session that starts with a prompt matching mode_re (a slash command) is skipped with its helpers.
"""
from __future__ import annotations

import contextlib
import glob
import hashlib
import json
import os
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path

import budget
from turn_cost import PRICES, HAIKU_LONG_AT, family, SHARED_PREFIX

ROOT = str(Path.home() / ".claude" / "projects")
FILTERS_FILE = "savings_filters.json"
# folders that Relay's own tests, judges and observers make
EXCLUDED_PROJECT_PARTS = ("claude-mem-observer", "relay-judge", "relay-lean", "relay-trimtest")
MIN_FULL = 20_000        # a smaller main-thread request is not a real full request (turn_cost.MIN_FULL_REQUEST)
SUMMARY = 6000           # compaction summary output tokens
MIN_SAVE = 20_000        # a compaction must shrink the context by at least this much
COLD_S = 3600            # 1-hour cache
# The ended Haiku-first test's own helpers, still in old transcripts: a
# "RELAY CHECK <id>:" or "SONNET REDO <id>:" brief. Only the kind and the id are kept, never the brief's words.
RELAY_TAG = re.compile(r"\A\s*(RELAY CHECK|SONNET REDO)\s+(h\d{8})\s*:", re.I)


def load_filters(path=None):
    """(project parts, compiled mode regex or None) from data/savings_filters.json; both empty when it is not there."""
    try:
        got = json.loads(Path(path or budget.data_dir() / FILTERS_FILE).read_text(encoding="utf-8-sig"))
        parts = tuple(str(p) for p in got.get("project_parts") or () if p)
        mode = got.get("mode_re")
        return parts, (re.compile(mode) if isinstance(mode, str) and mode else None)
    except (OSError, ValueError, AttributeError, TypeError, re.error):
        return (), None


def ts(v):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def price(fam, ctx):
    return PRICES["haiku_long" if fam == "haiku" and ctx > HAIKU_LONG_AT else fam]


def prompt_text(d):
    """Text of a real typed prompt, or None."""
    if d.get("isMeta"):
        return None
    c = (d.get("message") or {}).get("content")
    if isinstance(c, str):
        t = c.strip()
    elif isinstance(c, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
            return None
        t = " ".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text").strip()
    else:
        return None
    if not t or (t.startswith("<") and ("system-reminder" in t[:40] or "command-" in t[:20] or "local-command" in t[:30])):
        return None
    return t


# ------------------------------------------------------------------ light on the PC
LIGHT = False            # a background run (daily_savings.py --light) rests between pieces of work
REST_S = 0.05
_rested = 0.0


def breathe():
    """In a light run: after 50 ms of work, 50 ms off, so it never holds a whole core."""
    global _rested
    if LIGHT and time.monotonic() - _rested >= REST_S:
        time.sleep(REST_S)
        _rested = time.monotonic()


# ------------------------------------------------------------------ files already read
# One row per transcript: what parse_file got from it (numbers only), good while the file's size and time and this
# code stay the same. Any trouble with the cache just means the file is read again, so it holds nothing that cannot
# be computed again.
CACHE_NAME = "savings_cache.db"
REQUEST = ("t", "fam", "model", "c5", "c1", "cr", "ctx", "out", "think", "effort", "p")   # as _parse builds them
CODE = hashlib.sha256(b"".join(Path(__file__).with_name(n).read_bytes()
                               for n in ("savings_replay.py", "turn_cost.py"))).hexdigest()[:16]
_db = None
_saved = 0.0


def _open(path):
    """The cache, ready to use, or None for this run. A damaged file is put aside as .damaged and started again."""
    for _ in range(2):
        db = None
        try:
            db = sqlite3.connect(path, timeout=5)
            db.execute("CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, key TEXT, got TEXT)")
            # reads every page: damage past the table list would otherwise only fail row by row, on every run
            if db.execute("PRAGMA quick_check").fetchone()[0] == "ok":
                return db
        except sqlite3.Error as e:
            if type(e) is not sqlite3.DatabaseError:        # locked, disk full and the like are not damage
                if db:
                    db.close()
                return None
        db.close()
        try:
            os.replace(path, "%s.damaged" % path)
        except OSError:
            return None


@contextlib.contextmanager
def remember(path):
    """While open, parse_file does not read a file again that has not changed since the last run."""
    global _db
    _db = _open(path)
    try:
        yield
    finally:
        db, _db = _db, None
        if db:
            with contextlib.suppress(sqlite3.Error):
                gone = [(p,) for p, in db.execute("SELECT path FROM files") if not os.path.exists(p)]
                db.executemany("DELETE FROM files WHERE path=?", gone)
                db.commit()
            db.close()


# ------------------------------------------------------------------ parse
def parse_file(path, is_sub_file, mode_re=None):
    """(conversations, flags) of one transcript file. flags: mode (a mode_re session) and relaytest."""
    global _saved
    breathe()
    if _db is None:
        return _parse(path, is_sub_file, mode_re)
    path = os.path.normpath(path)
    st = os.stat(path)             # before reading: a file that grows meanwhile is read again next time
    key = "%d:%d:%d:%s:%s" % (st.st_size, st.st_mtime_ns, is_sub_file,          # a helper file has no mode flag
                              "" if is_sub_file or not mode_re else mode_re.pattern, CODE)
    try:
        row = _db.execute("SELECT got FROM files WHERE path=? AND key=?", (path, key)).fetchone()
        if row:
            convs, flags = json.loads(row[0])
            for c in convs:
                c["rs"] = [dict(zip(REQUEST, r)) for r in c["rs"]]
                if c.get("relay_tag"):
                    c["relay_tag"] = tuple(c["relay_tag"])
            return convs, flags
    except (sqlite3.Error, ValueError, TypeError, KeyError):
        pass
    res, flags = _parse(path, is_sub_file, mode_re)
    try:
        packed = [{**c, "rs": [[r[k] for k in REQUEST] for r in c["rs"]]} for c in res]
        _db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?)", (path, key, json.dumps([packed, flags])))
        if time.monotonic() - _saved >= 1:          # a run stopped half way keeps what it has read
            _db.commit()
            _saved = time.monotonic()
    except sqlite3.Error:
        pass
    return res, flags


def _parse(path, is_sub_file, mode_re):
    ids = {}            # message id -> the fullest record of it
    order = []
    pcount = 0
    flags = {"mode": False, "relaytest": False}
    brief = None        # a helper file's first user message: only its tag and length are kept
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            breathe()
            if '"type":"assistant"' not in line and '"type":"user"' not in line:
                continue
            if line.startswith('{"type":"api-request'):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            t = d.get("type")
            if t not in ("assistant", "user"):
                continue
            side = is_sub_file or bool(d.get("isSidechain"))
            if t == "user":
                if is_sub_file and brief is None:
                    brief = prompt_text(d) or ""
                pt = None if side else prompt_text(d)
                if pt is not None:
                    pcount += 1
                    if pcount == 1 and "[relay-test]" in pt:
                        flags["relaytest"] = True   # a session that Relay's own tests opened
                    if mode_re and mode_re.search(pt[:200]) and (pt.lstrip().startswith("/") or "<command-name>" in pt[:60]):
                        flags["mode"] = True
                continue
            m = d.get("message")
            if not isinstance(m, dict):
                continue
            u = m.get("usage")
            model = m.get("model")
            if not u or not model or model == "<synthetic>":
                continue
            mid = m.get("id") or ("noid_%d" % len(order))
            if mid.startswith("msg_hook_"):
                continue
            o = int(u.get("output_tokens") or 0)
            if mid not in ids:
                order.append(mid)
                ids[mid] = dict(o=-1, side=side, p=(0 if side else pcount))
            e = ids[mid]
            if o >= e["o"]:          # only the fields used below: the whole line can be megabytes of text
                e.update(o=o, t=d.get("timestamp"), effort=d.get("effort"), u=u, model=model)
    out = {False: [], True: []}
    for mid in order:
        e = ids[mid]
        u = e["u"]
        fam = family(e["model"])
        if not fam:
            continue
        inp = int(u.get("input_tokens") or 0)
        cc = int(u.get("cache_creation_input_tokens") or 0)
        det = u.get("cache_creation") or {}
        c5, c1 = det.get("ephemeral_5m_input_tokens"), det.get("ephemeral_1h_input_tokens")
        if c5 is None and c1 is None:
            c5, c1 = 0, cc
        else:
            c5, c1 = int(c5 or 0), int(c1 or 0)
        cr = int(u.get("cache_read_input_tokens") or 0)
        ctx = inp + c5 + c1 + cr
        if ctx <= 0:
            continue
        od = u.get("output_tokens_details") or {}
        out[e["side"]].append(dict(t=ts(e["t"]), fam=fam, model=e["model"], c5=c5, c1=c1, cr=cr, ctx=ctx,
                                   out=e["o"], think=int(od.get("thinking_tokens") or 0), effort=e["effort"],
                                   p=e["p"]))
    res = []
    for side in (False, True):
        rs = out[side]
        if rs:
            rs.sort(key=lambda r: r["t"] or 0)
            c = dict(kind=("sub" if side else "main"), rs=rs)
            if side and is_sub_file:
                m = RELAY_TAG.match(brief or "")
                c["relay_tag"] = (("check" if m.group(1).upper().startswith("RELAY") else "redo"), m.group(2)) if m \
                    else None
                c["brief_chars"] = len(brief or "")
            res.append(c)
    return res, flags


def parse_all(root=None, filters=None):
    """Every conversation under the transcripts folder, without the filtered ones. filters: (parts, mode_re)."""
    root = str(root or ROOT)
    parts, mode_re = filters if filters is not None else load_filters()
    skip_parts = EXCLUDED_PROJECT_PARTS + tuple(parts)
    convs, flags_of = [], {}
    if not os.path.isdir(root):
        return convs
    for folder in sorted(os.listdir(root)):
        fp = os.path.join(root, folder)
        if not os.path.isdir(fp) or any(x in folder for x in skip_parts):
            continue
        files = [(p, False, os.path.basename(p)[:-6]) for p in glob.glob(os.path.join(fp, "*.jsonl"))]
        for p in glob.glob(os.path.join(fp, "*", "subagents", "*.jsonl")):
            files.append((p, True, os.path.basename(os.path.dirname(os.path.dirname(p)))))
        files.sort(key=lambda x: (x[1], x[0]))      # main files first, so the session flags are known
        for p, is_sub, sid in files:
            try:
                cs, fl = parse_file(p, is_sub, mode_re)
            except FileNotFoundError:
                continue      # deleted since the folder was listed: a light run takes minutes
            if not is_sub:
                flags_of[(folder, sid)] = fl
            for c in cs:
                c.update(folder=folder, sid=sid)
                convs.append(c)
    keep = []
    for c in convs:
        fl = flags_of.get((c["folder"], c["sid"]), {})
        if not (fl.get("mode") or fl.get("relaytest")):
            keep.append(c)
    return keep


# ------------------------------------------------------------------ prepare
def prep(c):
    """Derived per-request fields (growth and reset) and the conversation's start-up size. Idempotent."""
    if c.get("_prep"):
        return
    rs = c["rs"]
    c["F"] = float(min(r["ctx"] for r in rs[:3]))
    w5 = sum(r["c5"] for r in rs)
    w1 = sum(r["c1"] for r in rs)
    c["wmul"] = (1.25 * w5 + 2.0 * w1) / (w5 + w1) if (w5 + w1) else 2.0
    for i, r in enumerate(rs):
        if i == 0:
            r["reset"] = False
            r["delta"] = r["ctx"]
        else:
            q = rs[i - 1]
            r["reset"] = r["ctx"] < 0.6 * q["ctx"]
            r["delta"] = r["ctx"] if r["reset"] else max(0, r["ctx"] - q["ctx"])
    c["_prep"] = True


def clean(convs):
    """Drop stray tiny main-thread requests (they would break the replay's start-up size), then prep."""
    out = []
    for c in convs:
        if c["kind"] == "main":
            c["rs"] = [r for r in c["rs"] if r["ctx"] >= MIN_FULL]
        if c["rs"]:
            prep(c)
            out.append(c)
    return out


# ------------------------------------------------------------------ replay
def sim(c, window, add, full_reread=False):
    """Replay one conversation. add(day, usd) takes each charge; a request with no _day is not charged. window: the
    compaction size in tokens or None. Returns how many compactions the replay made.
    full_reread (true_savings.py, 4 Dec 2026; off = exactly as before): a switch to a model this chat has no warm cache
    on, while another model's cache is warm, re-reads the whole context at the write price. Off, the replay assumes the
    SHARED_PREFIX (49k of tools and system prompt) is already cached on the new model from other chats."""
    prep(c)
    rs = c["rs"]
    kind = c["kind"]
    F = max(5000.0, c["F"])
    wmul = c.get("wmul", 2.0)
    first_valid = 0.0 if kind == "sub" else SHARED_PREFIX
    dl = [r["delta"] for r in rs]            # growth of the context at each request (tokens)
    cache = {}
    dyn = {}                                 # prompt turn -> the family that ran its first request
    ctx_prev = 0.0
    t_prev = None
    ncomp = 0

    def charge(fam, t, ctx_new, valid, out, win):
        cl, lt = cache.get(fam, (0.0, -1e18))
        warm = (t - lt) <= COLD_S
        fv = first_valid
        if full_reread and not warm and any(f != fam and (t - x[1]) <= COLD_S for f, x in cache.items()):
            fv = 0.0                         # a mid-chat switch: nothing of this chat is cached on the new model
        rd = min(cl if warm else fv, valid, ctx_new)
        if not warm:
            rd = max(rd, min(fv, valid, ctx_new))
        p = price(fam, ctx_new)
        add(win, rd * p["read"] / 1e6)
        add(win, (ctx_new - rd) * p["in"] * wmul / 1e6)
        add(win, out * p["out"] / 1e6)
        cache[fam] = (ctx_new, t)

    def charge_summary(fam, t, ctx_old, out_tokens, win):
        cl, lt = cache.get(fam, (0.0, -1e18))
        warm = (t - lt) <= COLD_S
        rd = min(cl if warm else first_valid, ctx_old)
        p = price(fam, ctx_old)
        add(win, rd * p["read"] / 1e6)
        add(win, (ctx_old - rd) * (p["in"] if not warm else p["in"] * wmul) / 1e6)
        add(win, out_tokens * p["out"] / 1e6)
        cache[fam] = (ctx_old, t)

    for i, r in enumerate(rs):
        win = r["_day"]
        t = r["t"] if r["t"] is not None else (t_prev or 0)
        p_ = r["p"]
        if p_ not in dyn:
            dyn[p_] = r["fam"]
        fam = dyn[p_]
        out = float(r["out"])
        if r["reset"] and i > 0:
            ctx_prev = max(F, r["ctx"])
            charge(fam, t, ctx_prev, SHARED_PREFIX, out, win)
            t_prev = t
            continue
        if ctx_prev == 0.0:
            ctx_prev = max(F, r["ctx"])
            charge(fam, t, ctx_prev, first_valid, out, win)
            t_prev = t
            continue
        delta = dl[i]
        newc = ctx_prev + delta
        valid = ctx_prev
        if window and newc > window and ctx_prev - (F + SUMMARY) >= MIN_SAVE:
            charge_summary(fam, t, ctx_prev, SUMMARY, win)
            ncomp += 1
            newc = F + SUMMARY + delta
            valid = SHARED_PREFIX   # measured: after a real compaction 49k to 58k tokens are read from cache
        charge(fam, t, newc, valid, out, win)
        ctx_prev = newc
        t_prev = t
    return ncomp
