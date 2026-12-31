"""smart_router.plan (off unless turned on): Relay's model questions answered on the person's own Claude plan.

Hidden keeps one hidden Claude Code running (their own unmodified `claude`, their own sign-in) with only the plugin
mod/relay-plan. smart_route._request posts a question to /plan/call; the plugin takes it with a long poll (/plan/next),
runs it with $.model.complete and sends the reply to /plan/done. Relay never sees a sign-in or a key. The text is held
in memory only: never on disk, never in a log.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import select
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

import claude_code_update

MODEL_RE = re.compile(r"haiku|sonnet|opus")
MAX_TOKENS = 4000
MAX_BODY = 300 * 1024               # a reply (/plan/done)
MAX_CALL_BODY = 1024 * 1024         # a question: a 240,000 character handover in any script is under it
CALLS_PER_MIN = 90                  # a pick is up to 5 calls and a draft is read 2 s after typing stops; more runs wild
MIN_LEFT_S = 0.3                    # a question with less time than this is not handed out: it could not be answered
ANSWER_S = 0.3                      # the server gives up this long before its caller, to say so in time
MAX_WAIT_S = 120.0       # the longest one question may wait for its reply
POLL_S = 25.0            # one long poll of the plugin
GAP_S = 2.0              # no poll open for this long: no plugin is there (less is the gap between two polls)
TICK_S = 0.25

PLUGIN = Path(__file__).resolve().parent / "mod" / "relay-plan"
FLAGS = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
         "--setting-sources", "local", "--strict-mcp-config", "--no-session-persistence", "--tools", ""]
# with these gone only the person's own sign-in is left, and no other plugin is loaded
DROP_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_PLUGIN_DIRS", "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "RELAY_ANTHROPIC_API_KEY", "ANTHROPIC_MODEL",
            "ANTHROPIC_CUSTOM_HEADERS", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
            "CLAUDE_CODE_ENABLE_TELEMETRY")      # and OTEL_*: no message text may leave that way
RETRY_S = 30             # one start per this long
FAILS_SLOW = 5           # after this many deaths in a row: one start per SLOW_RETRY_S
SLOW_RETRY_S = 600
STARTING_S = 60          # no poll for this long: failed. Alive and polling this long: the row of failures ends
LOOK_S = 60              # a running process: is the same account still signed in (one `claude auth status`, 0.15 s)
TRY_S = 1800             # a full plan that cannot spend extra usage is asked again after this long
FAILS_ASK = 3            # this many questions in a row without an answer: the plan is not answering
NOT_FAILURES = ("plan_full", "plan_opus_full", "plan_sonnet_full", "plan_no_plan")      # each has its own state
CLOCK_SLACK_S = 120      # a clock set back further than this makes a kept "full until" worthless
# the hidden process needs no connectors and no plugin marketplace
QUIET_ENV = {"ENABLE_CLAUDEAI_MCP_SERVERS": "false", "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1"}
UPDATE_EVERY_S = 3600    # a claude that is too old is updated at most this often
SIGN_WAIT_S = 600       # a sign-in window left open longer than this is not waited for
OPENING_S = 10           # Mac: Terminal needs a moment before its script says which process it is
# every word a person reads about the plan is here (status): the page, the window and the icon only show it
PAY_TEXT = "Claude Code is signed in to a paid API account. Relay needs a Claude plan."
FREE_TEXT = "Claude Code is signed in with a free account. Relay needs Pro, Max, Team or Enterprise."
SIGNING_TEXT = "Finish signing in in the window that opened."
SIMPLE = ". Until then, Relay chooses models in a simpler way."
KEY_TEXT = "Relay is using your API key to choose models"
OFF_TEXT = "Relay is choosing models by itself, in a simpler way"
WORDS = {"ready": "Relay is using your Claude plan to choose models", "full": "Your Claude plan is used up",
         "signed_out": "Sign in to Claude Code" + SIMPLE, "not_found": "Install Claude Code" + SIMPLE,
         "paused": "Relay is paused", "starting": "Connecting to Claude" + SIMPLE}
# why it is "failed" or "signed_out"
WHY = {"pay_per_use": PAY_TEXT, "free_account": FREE_TEXT,
       "too_old": "Your Claude Code is too old. Relay is updating it.",
       "no_start": "Claude Code did not start. Update it, then open Relay again.",
       "no_limits": "No plan limits seen. Close Relay and open it again.",
       "not_answering": "Your plan is not answering. Check your internet and Claude account.",
       "settings": "Relay's settings file is broken. Fix or delete config.local.json.",
       "port": "Another program is using Relay's port. Close it, then open Relay again."}
SIGN_IN, SIGN_OTHER = "Sign in to Claude", "Sign in with another account"
SIGN_ASK = "This also changes the account Claude Code uses on this computer."
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def problem(body) -> str | None:
    """Why this Messages body may not go to the plan, or None."""
    if not isinstance(body, dict):
        return "the body must be an object"
    if not isinstance(body.get("model"), str) or not MODEL_RE.search(body["model"]):
        return "only Haiku, Sonnet and Opus"
    n = body.get("max_tokens")
    if type(n) is not int or not 0 < n <= MAX_TOKENS:
        return f"max_tokens must be 1 to {MAX_TOKENS}"
    return None


def stamp(exe: str) -> tuple:
    """Which program this is: a new path or a new write time means Claude Code was updated."""
    try:
        return exe, os.stat(exe).st_mtime_ns
    except OSError:
        return exe, None


def alive(sock) -> bool:
    """False once the other end has closed: a poll that died must not be handed a question."""
    try:
        return not select.select([sock], [], [], 0)[0] or sock.recv(1, socket.MSG_PEEK) != b""
    except (OSError, ValueError):
        return False


def _read_full(path: Path) -> tuple[float, float]:
    """(resets at, said at) as Queue.hold wrote them; zeros when there is nothing."""
    try:
        until, *said = map(float, path.read_text(encoding="utf-8").split())
    except (OSError, ValueError):
        return 0.0, 0.0
    return until, said[0] if said else 0.0


def _still_full(until: float, said: float) -> float:
    """`until` while it is ahead, else 0. A clock now earlier than when it was said was set back: ignored."""
    return until if until > time.time() > said - CLOCK_SLACK_S else 0.0


class Queue:
    def __init__(self):
        self._cv = threading.Condition()
        self._jobs: dict[str, dict] = {}      # id -> job, oldest first
        self._polling = 0                     # polls open now
        self._polled = float("-inf")          # when a live poll last ended
        self._full, self._kept = 0.0, None    # epoch seconds the full plan resets; the file that remembers it
        self._set = 0.0                       # the clock's time when that was said
        self._try = float("inf")              # when a full plan may be tried before its reset (time.monotonic)
        self.signed_out = False               # refused for the sign-in, and no answer since
        self.refused = False                  # a refusal that no fresh claude has followed yet
        self.fresh = False                    # a new claude was started for the free try of a full plan
        self.good = float("-inf")             # when the last answer came (time.monotonic)
        self.no_plan = False                  # a reply came without plan limits: this sign-in pays per use
        self.failed = 0                       # questions in a row without an answer (kept while claude restarts)
        self._recent: deque = deque()         # when each question of the last minute was queued

    def full_until(self) -> float:
        return _still_full(self._full, self._set)

    def listening(self) -> bool:
        return not self._nobody()

    def heard(self) -> float:
        """When the plugin was last there (time.monotonic)."""
        return time.monotonic() if self._polling else self._polled

    def keep(self, path: Path) -> None:
        """Remembers the reset time in `path` (one file for each account), so no new process or server asks a plan that is
        still full."""
        self._kept, self._try, self.fresh = path, float("inf"), False
        self._full, self._set = _read_full(path)

    def hold(self, until: float, free: bool = False) -> None:
        """Full until then; 0: not full. free: no extra usage can be spent, so a try costs nothing. It is then tried every
        TRY_S (a plan can be renewed, upgraded or reset early) and not written down: a new server may try at once."""
        self._full, self._set, self.fresh = until, time.time(), False
        self._try = time.monotonic() + TRY_S if free else float("inf")
        if self._kept:
            try:
                self._kept.write_text(f"{0.0 if free else until} {self._set}", encoding="utf-8")
            except OSError:
                pass

    def may_try(self) -> bool:
        return bool(self.full_until()) and time.monotonic() >= self._try

    def _nobody(self) -> bool:
        return not self._polling and time.monotonic() - self._polled > GAP_S

    def call(self, body: dict, timeout: float, here=lambda: True) -> tuple[str, dict | None]:
        """("ok", what done() was given) | ("none", None): no plugin there | ("timeout", None). here(): False once
        the caller has gone, and then its question is dropped."""
        with self._cv:
            if self.full_until() and not (self.fresh and self.may_try()):
                return "ok", {"reason": "plan_full"}
            if self.no_plan:
                return "ok", {"reason": "plan_no_plan"}
            now = time.monotonic()
            while self._recent and now - self._recent[0] >= 60:
                self._recent.popleft()
            if self._nobody() or len(self._recent) >= CALLS_PER_MIN:      # over the limit reads as not ready
                return "none", None
            self._recent.append(now)
            jid = secrets.token_urlsafe(16)
            job = self._jobs[jid] = {"body": body, "until": time.monotonic() + timeout, "taken": False, "result": None}
            self._cv.notify_all()
            try:
                while job["result"] is None:
                    left = job["until"] - time.monotonic()
                    if left <= 0:
                        self.failed += 1
                        return "timeout", None
                    if not here() or (not job["taken"] and self._nobody()):
                        return "none", None
                    self._cv.wait(min(left, TICK_S))
                reason = job["result"].get("reason")
                self.failed = 0 if not reason else self.failed + (reason not in NOT_FAILURES)
                return "ok", job["result"]
            finally:
                del self._jobs[jid]

    def next(self, wait_s: float, is_alive) -> dict | None:
        """The oldest question nobody has taken and that still has time, or None after wait_s."""
        end = time.monotonic() + wait_s
        gone = False
        with self._cv:
            self._polling += 1
            try:
                while True:
                    if not is_alive():      # the plugin's process is gone: what it took will not be answered
                        gone = True
                        for job in self._jobs.values():
                            if job["taken"] and job["result"] is None:
                                job["result"] = {"reason": "plan_not_ready"}
                        self._cv.notify_all()
                        return None
                    now = time.monotonic()
                    for jid, job in self._jobs.items():
                        if not job["taken"] and job["until"] - now > MIN_LEFT_S:
                            job["taken"] = True
                            return {"id": jid, "body": job["body"], "timeoutMs": max(1, int((job["until"] - now) * 1000))}
                    if now >= end:
                        return None
                    self._cv.wait(min(end - now, TICK_S))
            finally:
                self._polling -= 1
                if not gone:
                    self._polled = time.monotonic()

    def done(self, jid, result: dict) -> bool:
        """The reply to a question that was taken and is still waited for."""
        with self._cv:
            job = self._jobs.get(jid) if isinstance(jid, str) else None
            if not job or not job["taken"] or job["result"] is not None:
                return False
            job["result"] = result
            if not result.get("reason"):        # an answer, and so the only proof that all is well again
                self.signed_out, self.good = False, time.monotonic()
                if self.fresh:
                    self.hold(0.0)
            elif result["reason"] == "plan_signed_out":
                self.signed_out = self.refused = True
            self._cv.notify_all()
            return True


def run_filed(cmd, **kw):
    """subprocess.run with the output in a file, not a pipe: a time limit ends only the program started (an old npm
    claude.cmd is cmd.exe), and its child would hold a pipe open and the wait with it."""
    kw.pop("capture_output", None)
    with tempfile.TemporaryFile() as out:
        done = subprocess.run(cmd, **{**kw, "stdout": out, "stderr": subprocess.DEVNULL})
        out.seek(0)
        return subprocess.CompletedProcess(cmd, done.returncode, out.read().decode("utf-8", "replace"), "")


def _auth(exe: str, env: dict, cwd: str | None, run) -> dict:
    """What `claude auth status --json` says, or {} when it cannot be read."""
    try:
        got = json.loads(run([exe, "auth", "status", "--json"], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30,
                             creationflags=NO_WINDOW).stdout)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return {}
    return got if isinstance(got, dict) else {}


def sign_in(exe: str, env: dict, cwd: str | None = None, run=run_filed) -> tuple[str, str]:
    """How `claude` is signed in: "plan", "signed_out", "free" (no Claude Code on that account), "no_plan" (pay per use:
    Console key, cloud provider) or "unknown" (unreadable, or a claude too old for --json). Only "plan" may be asked.
    With "plan" also whose it is, which names the person: only for Hidden._look, which keeps a salted hash."""
    got = _auth(exe, env, cwd, run)
    if "loggedIn" not in got:
        return "unknown", ""
    logged, provider, method = got["loggedIn"], got.get("apiProvider"), got.get("authMethod")
    if logged is False:
        return "signed_out", ""
    if logged is True and provider == "firstParty" and method in ("claude.ai", "oauth_token"):
        if str(got.get("subscriptionType")).lower() == "free":
            return "free", ""
        return "plan", json.dumps([got.get(k) for k in ("email", "orgId", "subscriptionType", "planTier")])
    return "no_plan", ""


class Hidden:
    """The one hidden Claude Code. check(wanted) starts, restarts or ends it: call it every few seconds. Its stdin is
    a pipe nobody writes to, so it ends when this process does, however that happens."""

    def __init__(self, data_dir, port: int, popen=subprocess.Popen, find=claude_code_update.find_claude,
                 clock=time.monotonic, run=run_filed):
        self.folder = Path(data_dir) / "plan-claude"      # an empty folder for it to work in
        self.who = ""          # a salted hash of the account and its plan: names nobody
        self._exe, self._looked = "", float("-inf")
        self.port = port
        self._popen, self._find, self._clock, self._run = popen, find, clock, run
        self.missing, self.sign_in = False, "plan"      # what the last start found
        self.old = ""          # claude is too old: "updating" or "stuck"
        self._updating, self._updated = None, float("-inf")
        self._window, self._clicked = None, float("-inf")      # the sign-in window a click opened
        self.proc = None
        self.key = ""          # a new secret for each start: /plan/next and /plan/done must send it back
        self.started = float("-inf")
        self.fails = 0
        self._unwanted = 0      # checks in a row that did not want it
        self._closed = False
        self._lock = threading.Lock()

    def _env(self) -> dict:
        return {k: v for k, v in os.environ.items() if k.upper() not in DROP_ENV and not k.upper().startswith("OTEL_")}

    def _look(self, env: dict) -> bool:
        """Reads the sign-in. True: another account, or another plan of the same one, than the last time (or the first)."""
        self._looked = self._clock()
        self.sign_in, who = sign_in(self._exe, env, str(self.folder), self._run)
        if self.sign_in != "plan":
            return False
        salt = self.folder.parent / "plan-salt"
        if not salt.is_file():
            salt.write_text(secrets.token_hex(16), encoding="utf-8")
        before = self.who
        self.who = hashlib.sha256((salt.read_text(encoding="utf-8") + who).encode("utf-8")).hexdigest()[:16]
        return self.who != before

    def full_file(self) -> Path:
        """Where Queue.keep remembers that this account's plan is full."""
        return self.folder.parent / f"plan-full-{self.who}"

    def open_sign_in(self, platform: str = sys.platform) -> bool:
        """Claude's own sign-in in a window the person sees, only for their click and never twice at once. Relay gets no
        password or code and does not wait for it. False: there is no claude."""
        with self._lock:
            if self.signing():
                return True
            exe = self._find()
            if not exe:
                return False
            self.folder.mkdir(parents=True, exist_ok=True)
            args = [exe, "auth", "login", "--claudeai"]
            if platform == "darwin":        # a .command file opens in Terminal with no permission question
                script, pid = self.folder / "sign-in.command", self.folder / "sign-in.pid"
                pid.unlink(missing_ok=True)
                script.write_text(f"#!/bin/sh\necho $$ > {shlex.quote(str(pid))}\nunset {' '.join(DROP_ENV)}\n"
                                  f"exec {shlex.join(args)}\n", encoding="utf-8", newline="\n")
                script.chmod(0o700)
                self._popen(["/usr/bin/open", "-a", "Terminal", str(script)])
                self._window = pid
            else:
                self._window = self._popen(args, cwd=str(self.folder), env=self._env(),
                                           creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            self._clicked = self._clock()
            return True

    def signing(self) -> bool:
        """Is Relay waiting for the sign-in window of the last click? Not for ever: it may be left open."""
        return self._clock() - self._clicked < SIGN_WAIT_S and self._open()

    def answered(self, at: float) -> None:
        """The plan answered at `at` (time.monotonic): a sign-in window opened before then is not waited for."""
        if at > self._clicked:
            self._window = None

    def signed_in(self) -> bool:
        """The sign-in window has closed after a sign-in. On a Mac: has closed, Terminal tells no more."""
        window = self._window
        return window is not None and not self._open() and (isinstance(window, Path) or window.poll() == 0)

    def _open(self) -> bool:
        window = self._window
        if window is None:
            return False
        if not isinstance(window, Path):
            return window.poll() is None
        try:
            os.kill(int(window.read_text(encoding="utf-8")), 0)
            return True
        except (OSError, ValueError):
            return not window.exists() and self._clock() - self._clicked < OPENING_S

    def email(self) -> str | None:
        """Whose sign-in Relay uses, asked of claude each time and never kept: for this PC's own page and window only."""
        if not self._exe or self.sign_in in ("signed_out", "unknown"):
            return None
        got = _auth(self._exe, self._env(), str(self.folder), self._run).get("email")
        return got if isinstance(got, str) else None

    def _update(self, exe: str) -> None:
        """An old claude is updated in its own thread (it takes minutes), and never with an admin question."""
        if self._updating and self._updating.is_alive():
            return
        if self._clock() - self._updated < UPDATE_EVERY_S:
            self.old = "stuck"
            return
        self.old, self._updated = "updating", self._clock()
        self._updating = threading.Thread(target=claude_code_update.ensure, daemon=True, name="relay-claude-update",
                                          kwargs={"say": lambda line: None, "runner": self._run,
                                                  "which": lambda name: exe, "elevate": lambda *a: "declined"})
        self._updating.start()

    def check(self, wanted: bool, heard: float | None = None) -> bool:
        """heard: when the plugin last polled (Queue.heard). Alive but silent for STARTING_S counts as failed.
        True: another account than before is signed in, so "full" is to be read again from full_file()."""
        with self._lock:
            return not self._closed and self._check(wanted, heard)

    def _check(self, wanted: bool, heard: float | None) -> bool:
        switched = False
        if self._window is not None and not self.signing():     # the sign-in window closed: read the sign-in at once
            self._window, self._looked, self.fails = None, float("-inf"), 0
            if not self.proc:
                self.started = float("-inf")
        if self.proc:
            age = self._clock() - self.started
            if self.proc.poll() is not None:        # it died by itself
                self.fails, self.proc = self.fails + 1, None
            elif heard is not None and self._clock() - max(heard, self.started) >= STARTING_S:
                self.fails, started = self.fails + 1, self.started
                self.stop()
                self.started = started      # not ended on purpose: the next start keeps its spacing
            elif heard is not None and heard > self.started and age >= STARTING_S:
                self.fails = 0
        if wanted and self.proc:
            if (new := self._find()) and stamp(new) != self.stamp:
                self.stop()         # updated: end the old one, which holds its files, and start the new one now
            elif self._clock() - self._looked >= LOOK_S:
                switched = self._look(self._env())
                if self.sign_in == "unknown":       # a busy PC: it was a plan at the start, and a running claude takes no key
                    self.sign_in = "plan"
                elif switched or self.sign_in != "plan":
                    self.stop()                     # its plugin remembers "full" too; the start below reads the sign-in again
        self._unwanted = 0 if wanted else self._unwanted + 1
        if not wanted:
            self.fails = 0                  # switching on starts fresh
            if self._unwanted >= 2:         # one flicker must not end it
                self.stop()
                self.started = float("-inf")
        elif not self.proc and self._clock() - self.started >= (SLOW_RETRY_S if self.fails >= FAILS_SLOW else RETRY_S):
            self.started = self._clock()
            exe = self._exe = self._find() or ""
            self.missing = not exe
            if not exe:
                return      # not a failure: asked again in RETRY_S, so an install is noticed soon
            version = claude_code_update.read_version(exe, self._run)
            if version and not claude_code_update.meets_minimum(version):
                self._update(exe)
                return switched
            self.old = ""
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                env = self._env()
                switched = self._look(env) or switched
                if self.sign_in != "plan":
                    return switched             # asked again in RETRY_S, so a later sign-in is noticed
                self.key = secrets.token_urlsafe(32)
                # its polls are for this PC: never through the person's proxy, which cannot reach it
                near = ",".join(filter(None, [env.get("NO_PROXY") or env.get("no_proxy"), "127.0.0.1,localhost"]))
                env.update(NO_PROXY=near, no_proxy=near)
                self.stamp = stamp(exe)
                # no warm-up question while this account's plan is known to be full (Queue.keep's file)
                full = _still_full(*_read_full(self.full_file()))
                self.proc = self._popen(
                    [exe, *FLAGS, "--plugin-dir", str(PLUGIN)], cwd=str(self.folder),
                    env={**env, **QUIET_ENV, "RELAY_PLAN_PORT": str(self.port), "RELAY_PLAN_KEY": self.key,
                         "RELAY_PLAN_WARM": "" if full else "1"}, stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
            except OSError:
                self.fails += 1
        return switched

    def broken(self) -> bool:
        """Said only while no plugin is listening: it failed twice in a row, or runs and never asked for work. One
        death is a restart, which reads as starting."""
        return self.fails >= 2 or bool(self.proc and self._clock() - self.started > STARTING_S)

    def close(self) -> None:
        """For good: the server is ending."""
        with self._lock:
            self._closed = True
            self.stop()

    def stop(self) -> None:
        """Ends this object's own process (and what it started), never another claude."""
        proc, self.proc = self.proc, None
        if not proc:
            return
        self.started = float("-inf")      # ended on purpose: the next start need not wait
        try:
            proc.stdin.close()
            proc.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            if os.name == "nt":      # an npm install is a .cmd: its node child must go too
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True,
                               creationflags=NO_WINDOW)
            else:
                proc.kill()
            try:
                proc.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                pass


def turn(hidden: Hidden, queue: Queue, wanted: bool) -> None:
    """One round of the server's loop (start_plan)."""
    hidden.answered(queue.good)
    if hidden.signed_in():
        queue.signed_out = False
        hidden.stop()       # it may still hold the old sign-in
    if queue.refused and hidden.proc and hidden._clock() - hidden.started >= STARTING_S:
        hidden.stop()       # a fresh start reads the sign-in again
        queue.refused = False
    if queue.may_try() and not queue.fresh:
        hidden.stop()       # its plugin remembers "full" too
        queue.fresh = True  # the next question is the try: "full" is said until an answer comes
    if hidden.check(wanted, queue.heard()):
        queue.keep(hidden.full_file())
        queue.no_plan, queue.signed_out, queue.failed = False, False, 0           # said of the account before
    if hidden.sign_in != "plan":
        queue.signed_out = False        # `auth status` says it now


def status(on: bool, paused: bool, hidden: Hidden | None, queue: Queue, has_key: bool = False,
           trouble: str | None = None) -> dict:
    """The "plan" field of GET /api/status. "text" is the line to show, "button" the sign-in button (None: none), "ask"
    what to say before the account that is signed in is replaced. trouble: "settings" (config.local.json is broken) or
    "port" (this server is not on Relay's port), which only the server can see."""
    account = hidden.sign_in if hidden else "plan"
    old = hidden.old if hidden else ""
    # "full" is said of the plan that is signed in, not of one the person has left
    until = 0.0 if account in ("signed_out", "no_plan", "free") else queue.full_until()
    state = ("off" if not on else "paused" if paused else "failed" if trouble else "full" if until else
             "starting" if not hidden else "not_found" if hidden.missing else
             "failed" if old or queue.no_plan or account == "unknown" else
             "signed_out" if account != "plan" or queue.signed_out else
             "failed" if queue.failed >= FAILS_ASK else
             "ready" if queue.listening() else "failed" if hidden.broken() else "starting")
    reason = None
    if state in ("failed", "signed_out"):
        reason = (trouble or ("too_old" if old == "updating" else "no_start" if old or account == "unknown" else
                  "pay_per_use" if account == "no_plan" else "free_account" if account == "free" else
                  "no_limits" if queue.no_plan else "not_answering" if queue.failed >= FAILS_ASK else
                  "no_start" if state == "failed" else None))
    text = (KEY_TEXT if has_key else OFF_TEXT) if state == "off" else WHY.get(reason) or WORDS[state]
    if state == "full":
        at = datetime.fromtimestamp(until)
        day = "" if at.date() == datetime.now().date() else f"{at:%a} "
        text += f" until {day}{at:%H:%M}. Relay chooses by itself, in a simpler way."
    other = state in ("ready", "full") or reason == "not_answering"     # an account is signed in
    button = (SIGN_OTHER if other else
              SIGN_IN if state == "signed_out" or reason in ("pay_per_use", "no_limits") else None)
    if button and hidden and hidden.signing():
        text, button = SIGNING_TEXT, None
    return {"on": on, "state": state, "reason": reason, "text": text, "button": button,
            "ask": SIGN_ASK if button and (other or reason or account == "plan") else None,      # "plan": replaced
            "until": datetime.fromtimestamp(until, timezone.utc).isoformat(timespec="seconds") if state == "full" else None}
