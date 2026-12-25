"""Shared learning for Relay (rules 78 and 84). Pure standard library.

When shared.enabled is true, the Relay server calls tick() in a loop. At most every SYNC_EVERY_MIN minutes it sends
this PC's anonymous rating COUNTS and gets back the combined counts of the OTHER PCs. No prompt text, no hash of text,
no file names and no times finer than the day ever leave the PC here. The one exception is message_share.py, which
sends messages only when the PC's person said yes (tick() calls it).

Config (a dict passed in, normally config.json "shared"):
    {"enabled": false, "endpoint": "https://...", "install_id": ""}
The values that change (install_id, last_sync) are kept in data/shared_state.json, so this module never has to edit
config.json.

Who may share (28 Nov 2026): only a real Relay PC. A friend's PC adds its activation token (activation.proof(): the invite
service's signed {payload, sig}: invite id and hash of the Windows ID, never the PIN) as "proof"; the owner's PC, which has
no activation, sends the key in data/learning_owner.key as "Authorization: Bearer". Neither: nothing is sent and the saved
table is removed. The Worker ignores install_id and derives its own from the invite.
Sent: {install_id, version, day, rows, proof}, rows {category, size, has_attachment, surface, model, effort, good, ok, bad, n}.
The rows are the whole count for the last WINDOW_DAYS, not only what is new: the service keeps one snapshot a PC, so a
repeat, a retry or a verdict that changed can never count twice.
Back: {"table": {"category|model": {"good": n, "n": n, "installs": k}}}, made without this PC's own rows, saved as
data/shared_ratings.json. learning.confidence adds it through pool_evidence().

Saving totals (29 Nov 2026, friends' PCs only, sync_savings): when the numbers of data/daily_savings.json changed, Relay
posts them for the last SAVINGS_DAYS days to /v1/savings: per day the request count and US$ at list prices with and
without Relay (and the four parts of the difference). No text, path, chat id or name. It is off when shared.savings is
false, and under the same conditions as the counts above, except the owner's learning switch (since 13 Dec 2026, rule 236:
free totals, not learning). daily_savings.py is run first, hidden and at low priority,
when its file is missing or older than SAVINGS_MAX_AGE_S.

Daily use counts (4 Dec 2026, rule 117, friends' PCs only, sync_friend_stats): per local day since this PC's activation,
for the last FRIEND_DAYS days, posted to /v1/friend_stats with the Relay version (label or build stamp): messages routed
(Code tab and Chat tab turns in learning.db), how many had Relay's pick on screen (pick_record.py), of those how many
have a known model and how many followed it (msg_stats.followed), and the picks by model. Counts only: no text, hash,
path, chat id, time finer than the day or name. Off when shared.friend_stats is false, and under the same conditions as
the counts above, except the owner's learning switch (rule 236). The owner reads them per invite on /v1/friend_stats (his key only).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

if sys.platform == "darwin":   # python.org Python has no CA bundle: use the one the installer exported (no-op elsewhere)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import macos_ssl
        macos_ssl.ensure_ca()
    except Exception:
        pass


VERSION = "2"
DATA = Path(__file__).resolve().parent / "data"

TIMEOUT = 5                     # seconds, for every network call
USER_AGENT = "relay-learning-client/" + VERSION   # Cloudflare refuses the default Python-urllib one (error 1010)
SYNC_EVERY_MIN = 25             # the server loop should wake every 30 to 60 minutes, so that each wake syncs
WINDOW_DAYS = 90                # outcomes this old are in the snapshot (the service keeps 90 days too)
MAX_ROWS = 300                  # the service rejects more
MAX_N = 200                     # the service rejects a row with a bigger n
MAX_PULL_BYTES = 1_000_000
SAVINGS_DAYS = 40               # the service takes at most 40 days a post
SAVINGS_MAX_AGE_S = 6 * 3600    # an older daily_savings.json is made again before it is sent
FRIEND_DAYS = 40                # the service takes at most 40 days a post
FRIEND_SOURCES = ("claude-code", "chat-web", "chat-desktop")   # messages Relay routed (tests and Relay's own left out)
FRIEND_PICKS = ("haiku", "sonnet", "opus", "fable")
SAVINGS_RUN_TIMEOUT_S = 300
SAVINGS_FIELDS = ("date", "requests", "base_usd", "actual_usd", "relay_usd",
                  "chat_usd", "helpers_usd", "window_usd", "effort_usd")

SHARED_WEIGHT = 0.5             # one rating from another PC counts as half of one here
SHARED_CAP = 12                 # the other PCs together weigh at most this much for one category and model
PER_PC_CAP = 8                  # one PC's ratings in one category and model (the service caps it too)
# not "claude" (it grades itself), "eval" (test runs) or "estimate"; the last three are judge.py's checks
API_JUDGES = ("auto", "evidence", "outcome")
JUDGES = ("user", "openwebui") + API_JUDGES
# How the note of a judge.py verdict starts when the model it is about really ran (pair and evidence: the weaker
# model answered; outcome: a review of the model that ran). Anything else is left out, so a new kind is pooled only
# once it is added here (an estimate for a model that never ran never is). rubric: verdicts from before 28 Nov.
RUN_NOTES = tuple(f"{by} {kind}:" for by in ("judge", "msg_stats")
                  for kind in ("rubric", "pair", "evidence", "outcome"))

EFFORTS = ("low", "medium", "high", "xhigh", "max")
SURFACES = ("code", "chat")
KNOWN_MODELS = ("haiku", "sonnet", "opus", "fable")
SIZES = ("<20", "20-100", "100-400", "400+")
ROW_FIELDS = ("category", "size", "has_attachment", "surface", "model", "effort", "good", "ok", "bad", "n")

_CAT_RE = re.compile(r"^[a-z_]{1,40}$")
_KEY_RE = re.compile(r"^[a-z_]{1,40}\|[a-z0-9._-]{1,32}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
OWNER_KEY_FILE = "learning_owner.key"      # data/ only: made by cloud/Set-OwnerKey.ps1, never in the friend pack
_OWNER_KEY_RE = re.compile(r"^[0-9A-Za-z_-]{32,128}$")

_GOOD = {"good", "best", "same", "free_better"}
_OK = {"ok"}
_BAD = {"bad", "worst", "claude_better", "both_bad"}      # not "declined": that model never ran


# --------------------------------------------------------------------------- helpers

def size_bucket(words: int) -> str:
    if words < 20:
        return "<20"
    if words < 100:
        return "20-100"
    if words < 400:
        return "100-400"
    return "400+"


def model_of(candidate, models=KNOWN_MODELS) -> str | None:
    """"sonnet" for "sonnet" or any "claude-sonnet-..." id; None for anything else."""
    c = str(candidate or "").lower()
    if c in models:
        return c
    return next((m for m in models if c.startswith(f"claude-{m}")), None)


def surface_of(source: str) -> str | None:
    """code for Claude Code, chat for the chat surfaces; None for anything else (eval, tests, mcp)."""
    s = str(source or "")
    if s == "claude-code":
        return "code"
    if s in ("claude-chat", "extension", "openwebui", "chat-web", "chat-desktop"):   # the last two: chat_capture.py (rule 126)
        return "chat"
    return None


def _fallback_effort(model: str, category: str, text: str) -> str | None:
    try:
        import learning  # relay/learning.py
        return learning.effort_for(model, category, text)
    except Exception:
        return None


def excluded_sessions_from_state(path: Path | None = None) -> set:
    """Sessions the hook marked excluded (someone else using the account), from data/hook_state.json."""
    try:
        state = json.loads(Path(path or DATA / "hook_state.json").read_text(encoding="utf-8"))
        return {s for s, v in (state.get("sessions") or {}).items() if isinstance(v, dict) and v.get("excluded")}
    except Exception:
        return set()


# --------------------------------------------------------------------------- the batch

def build_batch(db_path, since=None, excluded_sessions=(), effort_fn=_fallback_effort,
                judges=JUDGES, models=KNOWN_MODELS) -> list[dict]:
    """Aggregate rows from learning.db. Counts only: nothing that could carry text goes into a row.

    Only a verdict about a model that really ran is counted: the outcome must name that model (candidate) and weigh
    more than 0, and one from the auto-judge must be of a kind in RUN_NOTES. One answer (task and model) counts
    once: his own rating beats a blind compare, which beats an evidence replay or an outcome review, and among equals
    the latest verdict wins. A pooled rating weighs SHARED_WEIGHT (0.5) elsewhere, never more than at home.
    since: epoch seconds (verdicts given at or after it) or None for all.
    Skips: private category, sensitive tasks, excluded sessions, Relay test and eval tasks, other judges,
    verdicts that are not a rating (not_delegable, declined), unknown models and efforts.
    Uses the optional tasks columns effort, words and has_attachment when learning.db has them; otherwise the
    effort is worked out by effort_fn(model, category, text) and the size comes from the stored excerpt."""
    excluded = set(excluded_sessions or ())
    con = sqlite3.connect(str(db_path), timeout=5)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(tasks)")}
        sel = ["o.task_id", "o.judge", "o.note", "o.candidate", "o.verdict",
               "t.category", "t.source", "t.session", "t.sensitive", "t.prompt_excerpt"]
        for c in ("effort", "words", "has_attachment"):
            sel.append(f"t.{c}" if c in cols else "NULL")
        sql = ("SELECT " + ", ".join(sel) + " FROM outcomes o JOIN tasks t ON t.id=o.task_id "
               "WHERE o.weight > 0 AND o.judge IN (" + ",".join("?" * len(judges)) + ")")
        args: list = list(judges)
        if since is not None:
            sql += " AND o.ts >= ?"
            args.append(float(since))
        rows = con.execute(sql + " ORDER BY o.ts, o.id", args).fetchall()
    finally:
        con.close()

    best: dict[tuple, tuple] = {}        # (task, model) -> (rank, verdict, the task's fields): what counts for it
    for task, judge, note, candidate, verdict, *fields in rows:
        model = model_of(candidate, models)
        if model is None or verdict not in _GOOD | _OK | _BAD:
            continue
        if judge in API_JUDGES and not str(note or "").startswith(RUN_NOTES):
            continue
        rank = {"auto": 1, "evidence": 0, "outcome": 0}.get(judge, 2)
        if (task, model) not in best or rank >= best[(task, model)][0]:
            best[(task, model)] = (rank, verdict, fields)

    agg: dict[tuple, list[int]] = {}
    for (_task, model), (_rank, verdict, fields) in best.items():
        category, source, session, sensitive, excerpt, effort, words, attach = fields
        category = str(category or "")
        source = str(source or "")
        if not _CAT_RE.match(category) or category == "private":
            continue
        if sensitive or session in excluded or source.endswith("-test") or source.startswith("eval"):
            continue
        surface = surface_of(source)
        if surface is None:
            continue
        if source in ("chat-web", "chat-desktop") and words is None:
            continue         # logged before the size was kept (no prompt text is stored for chat turns): not poolable
        slot = 0 if verdict in _GOOD else 1 if verdict in _OK else 2
        if effort not in EFFORTS:
            effort = effort_fn(model, category, excerpt or "") if effort_fn else None
            if effort not in EFFORTS:
                continue
        try:
            w = int(words) if words is not None else len(str(excerpt or "").split())
        except (TypeError, ValueError):
            w = len(str(excerpt or "").split())
        key = (category, size_bucket(w), bool(attach), surface, model, effort)
        agg.setdefault(key, [0, 0, 0])[slot] += 1

    out: list[dict] = []
    # biggest buckets first, so the MAX_ROWS cut drops the rarest ones
    for (category, size, attach, surface, model, effort), (g, o, b) in sorted(
            agg.items(), key=lambda kv: (-sum(kv[1]), kv[0])):
        # split a big bucket so every row has n <= MAX_N (the service sums rows with the same key)
        while g + o + b > 0:
            tg, to, tb = min(g, MAX_N), 0, 0
            to = min(o, MAX_N - tg)
            tb = min(b, MAX_N - tg - to)
            g, o, b = g - tg, o - to, b - tb
            n = tg + to + tb
            if n < 1:
                break
            out.append({"category": category, "size": size, "has_attachment": attach, "surface": surface,
                        "model": model, "effort": effort, "good": tg, "ok": to, "bad": tb, "n": n})
    return out[:MAX_ROWS]


# --------------------------------------------------------------------------- the other PCs' table

def clean_table(data) -> dict:
    """The well-formed cells of a pooled table. Whatever the table says, each PC counts at most PER_PC_CAP ratings
    in a cell (the share that were good is kept)."""
    out = {}
    if not isinstance(data, dict):
        return out
    for key, r in data.items():
        if not (isinstance(key, str) and _KEY_RE.match(key) and isinstance(r, dict)):
            continue
        try:
            n, good, installs = int(r["n"]), float(r["good"]), int(r["installs"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if n <= 0 or installs < 1 or good != good:
            continue
        used = min(n, PER_PC_CAP * installs)
        good = max(0.0, min(float(n), good)) * used / n
        out[key] = {"good": round(good, 2), "n": used, "installs": installs}
    return out


def pool_evidence(path, category: str) -> dict:
    """{model: [weighted checks, weighted passes]} that the other PCs add for one category, in the shape of
    learning._tally. {} without a readable table."""
    try:
        table = clean_table(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}
    out = {}
    for key, c in table.items():
        cat, model = key.split("|")
        if cat == category:
            checks = min(SHARED_WEIGHT * c["n"], SHARED_CAP)
            out[model] = [checks, checks * c["good"] / c["n"]]
    return out


# --------------------------------------------------------------------------- saving totals

def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def savings_day(row):
    """The whitelisted day {SAVINGS_FIELDS}, or None when the row is not one the service would take (same bounds)."""
    if not isinstance(row, dict) or not all(k in row for k in SAVINGS_FIELDS):
        return None
    day = {k: row[k] for k in SAVINGS_FIELDS}
    if not (isinstance(day["date"], str) and _DATE_RE.match(day["date"])):
        return None
    n = day["requests"]
    if not (isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= 20000):
        return None
    nums = [day[k] for k in SAVINGS_FIELDS[2:]]
    if not all(_num(v) for v in nums):
        return None
    base, actual, relay, *parts = nums
    if not (0 <= base <= 2000 and 0 <= actual <= 2000 and 0 <= relay <= 50 and all(abs(p) <= 2000 for p in parts)):
        return None
    if abs(sum(parts) - (base - actual)) > max(0.05, 0.01 * base):
        return None
    return day


def savings_days(path, today) -> list:
    """The days of the last SAVINGS_DAYS (oldest first) in a daily_savings.json, as whitelisted day dicts."""
    try:
        rows = json.loads(Path(path).read_text(encoding="utf-8"))["days"]
        oldest = (today - _dt.timedelta(days=SAVINGS_DAYS - 1)).isoformat()
        days = [savings_day(r) for r in rows if isinstance(r, dict)]
        return sorted((d for d in days if d and d["date"] >= oldest), key=lambda d: d["date"])
    except (OSError, ValueError, KeyError, TypeError):
        return []


def run_daily_savings(script, out) -> None:
    """Make `out` (daily_savings.json) with daily_savings.py: no window, low priority, a time limit. Never raises.
    A test run (RELAY_NO_SAVINGS_RUN) does not run it unless SharedLearning is given a runner."""
    if os.environ.get("RELAY_NO_SAVINGS_RUN") or not Path(script).exists():
        return
    exe = Path(sys.executable).with_name("python.exe") if sys.platform == "win32" else Path(sys.executable)
    quiet = subprocess.DEVNULL
    try:
        subprocess.run([str(exe) if exe.exists() else sys.executable, "-B", str(script), "--out", str(out)],
                       stdin=quiet, stdout=quiet, stderr=quiet, timeout=SAVINGS_RUN_TIMEOUT_S,
                       cwd=str(Path(script).parent),
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                       | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
    except (OSError, subprocess.SubprocessError):
        pass


# --------------------------------------------------------------------------- the client

def _followed(pick, pick_effort, used, used_effort) -> bool:
    try:
        import msg_stats                   # the one definition of "used Relay" (rule 161)
        return msg_stats.followed(pick, pick_effort, used, used_effort)
    except Exception:
        return bool(used) and pick == used


def friend_days(db_path, since: float, today: _dt.date, tz=None) -> list:
    """Per local day (oldest first, the last FRIEND_DAYS days up to today, none before `since`): {date, messages, shown,
    followed, followed_of, haiku, sonnet, opus, fable}. Counts only. Days with no message are left out. Reads only."""
    oldest = today - _dt.timedelta(days=FRIEND_DAYS - 1)
    start = max(float(since or 0), _dt.datetime.combine(oldest, _dt.time(), tz).timestamp())
    try:
        con = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return []
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(tasks)")}
        if not cols:
            return []
        effort = "t.effort" if "effort" in cols else "NULL"
        have = con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='pick_shown'").fetchall()
        marks = ",".join("?" * len(FRIEND_SOURCES))
        if have:
            rows = con.execute(f"SELECT t.ts, t.model, {effort}, p.pick, p.effort, p.shown FROM tasks t "
                               f"LEFT JOIN pick_shown p ON p.task=t.id WHERE t.source IN ({marks}) AND t.ts>=?",
                               (*FRIEND_SOURCES, start)).fetchall()
        else:
            rows = [(*r, None, None, None) for r in con.execute(
                f"SELECT t.ts, t.model, {effort} FROM tasks t WHERE t.source IN ({marks}) AND t.ts>=?",
                (*FRIEND_SOURCES, start)).fetchall()]
    except sqlite3.Error:
        return []
    finally:
        con.close()
    days: dict = {}
    for ts, used, used_effort, pick, pick_effort, shown in rows:
        try:
            day = _dt.datetime.fromtimestamp(float(ts), tz).date()
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        if not oldest <= day <= today:
            continue
        d = days.setdefault(day.isoformat(), {"date": day.isoformat(), "messages": 0, "shown": 0, "followed": 0,
                                               "followed_of": 0, **{k: 0 for k in FRIEND_PICKS}})
        d["messages"] += 1
        used = model_of(used)
        if pick in FRIEND_PICKS:
            d[pick] += 1
        if shown and pick in FRIEND_PICKS:
            d["shown"] += 1
            if used:
                d["followed_of"] += 1
                d["followed"] += 1 if _followed(pick, pick_effort, used, used_effort) else 0
    return [days[k] for k in sorted(days)]


def relay_version(folder=None) -> str | None:
    """The version people see (the pack's label), else its build stamp; None for a copy with neither (his own)."""
    try:
        import updater
        v = updater.shown(updater.local_version(folder), updater._installed(folder).get("label"))
    except Exception:
        return None
    return v if isinstance(v, str) and re.fullmatch(r"[0-9A-Za-z._-]{1,32}", v) else None


class SharedLearning:
    def __init__(self, config: dict | None = None, data_dir=DATA, db_path=None, clock=time.time,
                 urlopen=None, effort_fn=_fallback_effort, proof_fn=None, savings_runner=None,
                 activated_fn=None, version_fn=None):
        cfg = config or {}
        self._activated_fn = activated_fn  # tests; normally activation.activated_at() for this PC's data folder
        self._version_fn = version_fn      # tests; normally relay_version()
        self._proof_fn = proof_fn          # tests; normally activation.proof() for this PC's data folder
        self._savings_runner = savings_runner   # tests; normally run_daily_savings
        self.cfg = cfg.get("shared", cfg) if isinstance(cfg.get("shared", cfg), dict) else {}
        # learning.closed (judge.learning_closed, rule 236): message_share sends nothing. The free counts below stay.
        self.closed = isinstance(cfg.get("learning"), dict) and cfg["learning"].get("closed") is True
        self.data_dir = Path(data_dir)
        self.db_path = Path(db_path) if db_path else self.data_dir / "learning.db"
        self.clock = clock
        self._urlopen = urlopen or urllib.request.urlopen
        self.effort_fn = effort_fn
        self.state_path = self.data_dir / "shared_state.json"
        self.shared_path = self.data_dir / "shared_ratings.json"
        self.savings_path = self.data_dir / "daily_savings.json"

    # ---- settings and state

    @property
    def enabled(self) -> bool:
        return self.cfg.get("enabled") is True and bool(self._endpoint())

    def _endpoint(self) -> str:
        url = str(self.cfg.get("endpoint") or "").strip()
        p = urllib.parse.urlparse(url)
        if p.scheme == "https" and p.netloc:
            return url
        if p.scheme == "http" and p.hostname in ("127.0.0.1", "localhost", "::1"):
            return url          # plain http only for a service on this PC (tests)
        return ""

    def _load_state(self) -> dict:
        try:
            s = json.loads(self.state_path.read_text(encoding="utf-8-sig"))   # a BOM must not reset the id
            return s if isinstance(s, dict) else {}
        except Exception:
            return {}

    def _save_state(self, state: dict) -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
            os.replace(tmp, self.state_path)
        except OSError:
            pass

    def install_id(self) -> str:
        """A random UUID made on first use. Not derived from a name, machine or account."""
        state = self._load_state()
        iid = state.get("install_id") or self.cfg.get("install_id")
        if not (isinstance(iid, str) and _UUID_RE.match(iid)):
            iid = str(uuid.uuid4())
        if state.get("install_id") != iid:
            state["install_id"] = iid
            self._save_state(state)
        return iid

    # ---- who may share

    def _proof(self):
        """The activation token of a friend's PC, {"payload", "sig"}, or None (no activation: the owner's PC)."""
        try:
            if self._proof_fn:
                got = self._proof_fn()
            else:
                import activation  # relay/activation.py
                got = activation.proof(data=self.data_dir)
            if isinstance(got, dict) and isinstance(got.get("payload"), str) and isinstance(got.get("sig"), str):
                return {"payload": got["payload"], "sig": got["sig"]}
        except Exception:
            pass
        return None

    def _owner_key(self):
        """The owner's key from data/learning_owner.key, or None."""
        try:
            key = (self.data_dir / OWNER_KEY_FILE).read_text(encoding="utf-8-sig").strip()
        except (OSError, ValueError):
            return None
        return key if _OWNER_KEY_RE.match(key) else None

    # ---- sync

    def sync(self) -> dict:
        """Send this PC's counts and save the other PCs' table, at most every SYNC_EVERY_MIN minutes. When sharing
        is off, or this PC has no proof it may share (or the service refuses it), the saved table is removed too.
        With learning switched off (learning_switch.py) nothing is sent or fetched and the saved table stays.
        Never raises. Returns {"status": ...}."""
        try:
            if not self.enabled:
                self.shared_path.unlink(missing_ok=True)
                return {"status": "disabled"}
            import learning_switch
            if not learning_switch.is_on(self.data_dir):   # the owner's remote switch; the saved table stays
                return {"status": "learning_off"}
            proof = self._proof()
            owner_key = None if proof else self._owner_key()
            if not proof and not owner_key:             # fail closed: no proof, nothing is sent
                self.shared_path.unlink(missing_ok=True)
                return {"status": "no_proof"}
            now = self.clock()
            try:
                waited = now - float(self._load_state().get("last_sync_attempt"))
            except (TypeError, ValueError):
                waited = None
            if waited is not None and 0 <= waited < SYNC_EVERY_MIN * 60:
                return {"status": "gated"}
            iid = self.install_id()                      # saves the id first, so the state below keeps it
            state = self._load_state()
            state["last_sync_attempt"] = now
            self._save_state(state)
            batch = []
            if self.db_path.exists():                    # a new PC has nothing to send but still gets the table
                batch = build_batch(self.db_path, now - WINDOW_DAYS * 86400,
                                    excluded_sessions_from_state(self.data_dir / "hook_state.json"), self.effort_fn)
            day = _dt.datetime.fromtimestamp(now, _dt.timezone.utc).date().isoformat()
            fields = {"install_id": iid, "version": VERSION, "day": day, "rows": batch}
            try:                                         # numbers only: how each picker did here (picker_stats.py)
                import picker_stats
                for name, got in (("pickers", picker_stats.counts(self.data_dir)), ("shadow", picker_stats.paired(self.data_dir))):
                    if got:
                        fields[name] = got
            except Exception:
                pass
            headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
            if proof:
                fields["proof"] = proof                 # the Worker derives the stored id from the invite in it
            body = json.dumps(fields, separators=(",", ":")).encode("utf-8")
            try:
                req = urllib.request.Request(self._endpoint().rstrip("/") + "/v1/sync", data=body, method="POST",
                                             headers=headers)
                if not proof:  # unredirected: a redirect must never carry his key to another address
                    req.add_unredirected_header("Authorization", "Bearer " + owner_key)
                with self._urlopen(req, timeout=TIMEOUT) as resp:
                    raw = resp.read(MAX_PULL_BYTES + 1)
                if len(raw) > MAX_PULL_BYTES:
                    raise ValueError("too big")
                data = json.loads(raw.decode("utf-8"))["table"]
                if not isinstance(data, dict):
                    raise ValueError("no table")
            except urllib.error.HTTPError as err:
                err.close()
                if err.code in (401, 403):               # refused (a cancelled invite): stop using the pool
                    self.shared_path.unlink(missing_ok=True)
                    return {"status": "refused", "rows": len(batch)}
                return {"status": "failed", "rows": len(batch)}
            except Exception:                            # the last good table stays
                return {"status": "failed", "rows": len(batch)}
            table = clean_table(data)
            tmp = self.shared_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(table, indent=1, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.shared_path)
            state["last_sync"] = now
            self._save_state(state)
            return {"status": "synced", "rows": len(batch), "cells": len(table)}
        except Exception:
            return {"status": "failed"}

    def sync_savings(self) -> dict:
        """Send this friend PC's saving totals (see the top of this file). Friend PCs only: the owner's PC has no
        activation proof and is never asked. At most every SYNC_EVERY_MIN minutes, and only when the days differ from
        the last ones the service accepted. Never raises. Returns {"status": ...}."""
        try:
            if not self.enabled or self.cfg.get("savings") is False:
                return {"status": "disabled"}
            # free counts, not learning: the owner's learning switch no longer stops them (rule 236, 13 Dec 2026)
            proof = self._proof()
            if not proof:                                # activation not ok, or the owner's PC
                return {"status": "no_proof"}
            now = self.clock()
            state = self._load_state()
            try:
                waited = now - float(state.get("savings_attempt"))
            except (TypeError, ValueError):
                waited = None
            if waited is not None and 0 <= waited < SYNC_EVERY_MIN * 60:
                return {"status": "gated"}
            state["savings_attempt"] = now
            self._save_state(state)
            try:
                age = time.time() - self.savings_path.stat().st_mtime
            except OSError:
                age = None
            if age is None or not 0 <= age <= SAVINGS_MAX_AGE_S:
                (self._savings_runner or run_daily_savings)(Path(__file__).resolve().parent / "daily_savings.py",
                                                            self.savings_path)
            today = _dt.datetime.fromtimestamp(now, _dt.timezone.utc).date()
            days = savings_days(self.savings_path, today)
            if not days:
                return {"status": "nothing"}
            digest = hashlib.sha256(json.dumps(days, sort_keys=True).encode("utf-8")).hexdigest()
            if state.get("savings_sent") == digest:
                return {"status": "unchanged"}
            body = json.dumps({"version": VERSION, "days": days, "proof": proof},
                              separators=(",", ":")).encode("utf-8")
            req = urllib.request.Request(self._endpoint().rstrip("/") + "/v1/savings", data=body, method="POST",
                                         headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
            try:
                with self._urlopen(req, timeout=TIMEOUT) as resp:
                    resp.read(MAX_PULL_BYTES + 1)
            except urllib.error.HTTPError as err:
                err.close()
                return {"status": "refused" if err.code in (401, 403) else "failed", "days": len(days)}
            except Exception:
                return {"status": "failed", "days": len(days)}
            state = self._load_state()
            state["savings_sent"] = digest
            self._save_state(state)
            return {"status": "sent", "days": len(days)}
        except Exception:
            return {"status": "failed"}

    def sync_friend_stats(self) -> dict:
        """Send this friend PC's daily use counts (see the top of this file). Friend PCs only, like sync_savings: the
        owner's PC has no proof and sends nothing. Counts start at this PC's activation. At most every SYNC_EVERY_MIN
        minutes, and only when the days differ from the last ones the service accepted. Never raises."""
        try:
            if not self.enabled or self.cfg.get("friend_stats") is False:
                return {"status": "disabled"}
            # free counts, not learning: the owner's learning switch no longer stops them (rule 236, 13 Dec 2026)
            proof = self._proof()
            if not proof:
                return {"status": "no_proof"}
            now = self.clock()
            state = self._load_state()
            try:
                waited = now - float(state.get("friend_stats_attempt"))
            except (TypeError, ValueError):
                waited = None
            if waited is not None and 0 <= waited < SYNC_EVERY_MIN * 60:
                return {"status": "gated"}
            state["friend_stats_attempt"] = now
            self._save_state(state)
            if self._activated_fn:
                since = self._activated_fn()
            else:
                import activation
                since = activation.activated_at(data=self.data_dir)
            if not since:
                return {"status": "no_proof"}
            version = (self._version_fn or relay_version)()
            if not version:
                return {"status": "nothing"}
            today = _dt.datetime.fromtimestamp(now).date()
            days = friend_days(self.db_path, float(since), today)
            if not days:
                return {"status": "nothing"}
            digest = hashlib.sha256(json.dumps([version, days], sort_keys=True).encode("utf-8")).hexdigest()
            if state.get("friend_stats_sent") == digest:
                return {"status": "unchanged"}
            body = json.dumps({"version": version, "days": days, "proof": proof},
                              separators=(",", ":")).encode("utf-8")
            req = urllib.request.Request(self._endpoint().rstrip("/") + "/v1/friend_stats", data=body, method="POST",
                                         headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
            try:
                with self._urlopen(req, timeout=TIMEOUT) as resp:
                    resp.read(MAX_PULL_BYTES + 1)
            except urllib.error.HTTPError as err:
                err.close()
                return {"status": "refused" if err.code in (401, 403) else "failed", "days": len(days)}
            except Exception:
                return {"status": "failed", "days": len(days)}
            state = self._load_state()
            state["friend_stats_sent"] = digest
            self._save_state(state)
            return {"status": "sent", "days": len(days)}
        except Exception:
            return {"status": "failed"}

    def tick(self) -> dict:
        """Call from a background loop or at start-up. Cheap when nothing is due."""
        result = self.sync()
        self.sync_savings()
        self.sync_friend_stats()
        try:
            import message_share            # friends' messages, only with the owner's switch and this PC's own yes
            message_share.sync(self)
        except Exception:
            pass
        try:
            # until 28 Nov the table was mixed into this file for the chips' grid; it now counts in
            # learning.confidence, so a leftover would count it twice
            (self.data_dir / "effort_ratings_blended.json").unlink(missing_ok=True)
        except OSError:
            pass
        return {"sync": result["status"]}
