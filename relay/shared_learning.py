"""The free counts a friend's Relay sends (rules 78, 84 and 117). Pure standard library.

When shared.enabled is true, the Relay server calls tick() in a loop. No prompt text, no hash of text, no file names and
no times finer than the day ever leave the PC here.

Config (a dict passed in, normally config.json "shared"):
    {"enabled": false, "endpoint": "https://..."}
What was sent is remembered in data/shared_state.json, so this module never has to edit config.json.

Who may send (28 Nov 2026): only a friend's PC, which adds its activation token (activation.proof(): the invite service's
signed {payload, sig}: invite id and hash of the Windows ID, never the PIN) as "proof". No proof: nothing is sent.

Saving totals (29 Nov 2026, friends' PCs only, sync_savings): when the numbers of data/daily_savings.json changed, Relay
posts them for the last SAVINGS_DAYS days to /v1/savings: per day the request count and US$ at list prices with and
without Relay (and the four parts of the difference). No text, path, chat id or name. It is off when shared.savings is
false. The owner's learning switch does not stop it (since 13 Dec 2026, rule 236: free totals, not learning).
daily_savings.py is run first, hidden and at low priority,
when its file is missing or older than SAVINGS_MAX_AGE_S.

Daily use counts (4 Dec 2026, rule 117, friends' PCs only, sync_friend_stats): per local day since this PC's activation,
for the last FRIEND_DAYS days, posted to /v1/friend_stats with the Relay version (label or build stamp): messages routed
(Code tab and Chat tab turns in learning.db), how many had Relay's pick on screen (pick_record.py), of those how many
have a known model and how many followed it (msg_stats.followed), and the picks by model. Counts only: no text, hash,
path, chat id, time finer than the day or name. Off when shared.friend_stats is false; the owner's learning switch does not
stop it either (rule 236). The owner reads them per invite on /v1/friend_stats (his key only).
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
MAX_PULL_BYTES = 1_000_000
SAVINGS_DAYS = 40               # the service takes at most 40 days a post
SAVINGS_MAX_AGE_S = 6 * 3600    # an older daily_savings.json is made again before it is sent
FRIEND_DAYS = 40                # the service takes at most 40 days a post
FRIEND_SOURCES = ("claude-code", "chat-web", "chat-desktop")   # messages Relay routed (tests and Relay's own left out)
FRIEND_PICKS = ("haiku", "sonnet", "opus", "fable")
SAVINGS_RUN_TIMEOUT_S = 1800
SAVINGS_FIELDS = ("date", "requests", "base_usd", "actual_usd", "relay_usd",
                  "chat_usd", "helpers_usd", "window_usd", "effort_usd")

KNOWN_MODELS = ("haiku", "sonnet", "opus", "fable")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# --------------------------------------------------------------------------- helpers

def model_of(candidate, models=KNOWN_MODELS) -> str | None:
    """"sonnet" for "sonnet" or any "claude-sonnet-..." id; None for anything else."""
    c = str(candidate or "").lower()
    if c in models:
        return c
    return next((m for m in models if c.startswith(f"claude-{m}")), None)


def excluded_sessions_from_state(path: Path | None = None) -> set:
    """Sessions the hook marked excluded (someone else using the account), from data/hook_state.json."""
    try:
        state = json.loads(Path(path or DATA / "hook_state.json").read_text(encoding="utf-8"))
        return {s for s, v in (state.get("sessions") or {}).items() if isinstance(v, dict) and v.get("excluded")}
    except Exception:
        return set()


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
        subprocess.run([str(exe) if exe.exists() else sys.executable, "-B", str(script), "--light", "--out", str(out)],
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
                 urlopen=None, proof_fn=None, savings_runner=None,
                 activated_fn=None, version_fn=None):
        cfg = config or {}
        self._activated_fn = activated_fn  # tests; normally activation.activated_at() for this PC's data folder
        self._version_fn = version_fn      # tests; normally relay_version()
        self._proof_fn = proof_fn          # tests; normally activation.proof() for this PC's data folder
        self._savings_runner = savings_runner   # tests; normally run_daily_savings
        self.replay_ok = True                   # server.py: False in the first round after a start
        self.cfg = cfg.get("shared", cfg) if isinstance(cfg.get("shared", cfg), dict) else {}
        self.data_dir = Path(data_dir)
        self.db_path = Path(db_path) if db_path else self.data_dir / "learning.db"
        self.clock = clock
        self._urlopen = urlopen or urllib.request.urlopen
        self.state_path = self.data_dir / "shared_state.json"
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

    # ---- who may share

    def _proof(self):
        """The activation token of a friend's PC, {"payload", "sig"}, or None: not activated, or the owner's PC (also an
        activated one: his own page counts it already, so it never sends like a friend's)."""
        try:
            if self._proof_fn:
                got = self._proof_fn()
            else:
                import activation  # relay/activation.py
                import admin
                got = None if admin.is_owner(data=self.data_dir) else activation.proof(data=self.data_dir)
            if isinstance(got, dict) and isinstance(got.get("payload"), str) and isinstance(got.get("sig"), str):
                return {"payload": got["payload"], "sig": got["sig"]}
        except Exception:
            pass
        return None

    # ---- sync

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
            if self.replay_ok and (age is None or not 0 <= age <= SAVINGS_MAX_AGE_S):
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

    def tick(self) -> None:
        """Call from a background loop or at start-up. Cheap when nothing is due."""
        # what older versions left: texts queued for message sharing, the pooled ratings and the blend made from them
        for name in ("share_queue.jsonl", "share_queue.tmp", "shared_ratings.json", "effort_ratings_blended.json"):
            try:
                (self.data_dir / name).unlink(missing_ok=True)
            except OSError:
                pass
        self.sync_savings()
        self.sync_friend_stats()
