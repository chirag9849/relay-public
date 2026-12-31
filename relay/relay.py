"""Relay core: send each request to the cheapest model that can handle it well.

Tiers, cheapest first:
  local  - Ollama on this PC (free, offline, private)
  cloud  - the free API tier (Groq), its models tried in order
  claude - never called automatically; Relay writes a ready-to-paste hand-off prompt

Python standard library only. API keys come from environment variables (or the
Windows user environment in the registry, so a key set with setx works at once).

CLI:
  python relay.py ask "your question" [--tier auto|local|cloud|claude] [--private] [--think]
  python relay.py status
  python relay.py doctor
"""
from __future__ import annotations

import argparse
import datetime as _dt
import http.client
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Iterator

if sys.platform == "darwin":   # python.org Python has no CA bundle: use the one the installer exported (no-op elsewhere)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import macos_ssl
        macos_ssl.ensure_ca()
    except Exception:
        pass


ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "usage.db"

TIERS = ("local", "cloud", "claude")
NEXT_TIER = {"local": "cloud", "cloud": "claude", "claude": None}


# --------------------------------------------------------------------------- errors

class ProviderError(Exception):
    """A model call failed. kind is one of: quota, auth, model, offline, error."""

    def __init__(self, message: str, kind: str = "error", retry_after: float | None = None):
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after


# --------------------------------------------------------------------------- config and keys

class ConfigError(json.JSONDecodeError):
    """config.json or config.local.json is not a readable settings object. The message names the file, the line and
    the usual fix, so the command line can print one line instead of a traceback."""


def _read_settings(path: Path) -> dict:
    text = path.read_text(encoding="utf-8-sig")       # utf-8-sig: Notepad may save a byte order mark
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        hint = ""
        if "escape" in e.msg:
            hint = (". In JSON a Windows path needs double backslashes (C:\\\\path\\\\to\\\\ollama.exe) "
                    "or forward slashes (C:/path/to/ollama.exe)")
        raise ConfigError(f"{path.name} is not valid JSON ({e.msg}{hint})", e.doc, e.pos) from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name} must hold one JSON object, {{...}}", text, 0)
    return data


def load_config(path: Path = CONFIG_PATH) -> dict:
    """config.json plus, if present, config.local.json beside it (git-ignored, this PC's own values) laid over it.
    Raises ConfigError (a json.JSONDecodeError) when either file is not a JSON object."""
    cfg = _read_settings(Path(path))
    local = Path(path).with_name("config.local.json")
    if local.is_file():
        for k, v in _read_settings(local).items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    return cfg


def _windows_user_env(name: str) -> str | None:
    """Read a user environment variable straight from the registry (Windows only). RELAY_NO_USER_ENV=1 turns it off
    (set in tests, so no test can read, and then print, a real stored key)."""
    if os.name != "nt" or os.environ.get("RELAY_NO_USER_ENV") == "1":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, name)
            return str(value).strip() or None
    except OSError:
        return None


KEYCHAIN_SERVICE = "Relay"
_keychain_run = subprocess.run      # tests swap in a fake runner
KEYCHAIN_WAIT_S = 2                 # macOS: longest wait for the Keychain (a normal read takes ~50 ms)
KEYCHAIN_SKIP_S = 120               # macOS: after a wait that ran out, skip the Keychain this long
KEYCHAIN_MARK_DIR = None            # where that note is kept (None = the temp folder); tests point it elsewhere


def key_hint(name: str) -> str:
    """Where to save an API key on this system (Windows user variable, macOS Keychain, else the shell)."""
    if sys.platform == "win32":
        return f"save it as the Windows user variable {name}"
    if sys.platform == "darwin":
        return f"save it in the Keychain: security add-generic-password -U -s Relay -a {name} -w"
    return f"export {name}=... in your shell profile"


def _keychain_key(name: str) -> str | None:
    """macOS only: the key from the login Keychain (service "Relay", account = the variable name). GUI apps and
    launchd agents do not see shell variables. RELAY_NO_KEYCHAIN=1 turns it off. The value is never printed or logged."""
    if sys.platform != "darwin" or os.environ.get("RELAY_NO_KEYCHAIN") == "1":
        return None
    # A locked keychain or an item macOS must ask about waits for the user. Claude Code gives a hook 5 seconds, so
    # wait at most KEYCHAIN_WAIT_S, and after one such wait skip the Keychain for KEYCHAIN_SKIP_S (a marker file,
    # since every hook is a new process). The installer's check.sh says what to do about it.
    mark = Path(KEYCHAIN_MARK_DIR or tempfile.gettempdir()) / ("relay-keychain-wait-%s" % os.getuid())
    try:
        if time.time() - mark.stat().st_mtime < KEYCHAIN_SKIP_S:
            return None
    except OSError:
        pass
    try:
        done = _keychain_run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", name, "-w"],
                             capture_output=True, text=True, timeout=KEYCHAIN_WAIT_S)
    except subprocess.TimeoutExpired:
        try:
            mark.touch()
        except OSError:
            pass
        return None
    except (OSError, subprocess.SubprocessError):
        return None
    if getattr(done, "returncode", 1) != 0:
        return None
    return (done.stdout or "").strip() or None


def get_key(name: str) -> str | None:
    """API key lookup: on Windows the saved user environment first, then this process's environment, then (macOS) the
    Keychain.

    The only Anthropic key Relay ever uses is RELAY_ANTHROPIC_API_KEY. The names ANTHROPIC_API_KEY (an old config
    may still say it) and RELAY_ANTHROPIC_API_KEY both mean that one variable. ANTHROPIC_API_KEY itself is never
    read: it may be a work or shared key that Relay was not given."""
    if not name:
        return None
    if name in ("ANTHROPIC_API_KEY", "RELAY_ANTHROPIC_API_KEY"):
        name = "RELAY_ANTHROPIC_API_KEY"
    # Windows: the saved value first. A process started before the key was changed (the server at sign-in, Claude
    # Code and its hooks) still carries the old value in its own environment, so a changed key would only work after
    # a restart (4 Dec 2026, "change the API key" in the Relay window).
    return _windows_user_env(name) or os.environ.get(name, "").strip() or _keychain_key(name)


def mask(text: str, secrets: list[str]) -> str:
    """Remove any API key that a provider echoes back in an error message."""
    for s in secrets:
        if s and len(s) > 6:
            text = text.replace(s, "***")
    return text


# --------------------------------------------------------------------------- usage store

def utc_day(ts: float | None = None) -> str:
    return _dt.datetime.fromtimestamp(ts if ts is not None else time.time(), _dt.timezone.utc).strftime("%Y-%m-%d")


def next_utc_midnight(ts: float | None = None) -> float:
    now = _dt.datetime.fromtimestamp(ts if ts is not None else time.time(), _dt.timezone.utc)
    tomorrow = (now + _dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return tomorrow.timestamp()


class UsageFileError(Exception):
    """data/usage.db cannot be read as a database. It holds only call counts and quota blocks, so the message says
    it is safe to rename and start fresh."""


class Usage:
    """Counts calls per provider and model per UTC day, and remembers exhausted quotas."""

    _lock = threading.Lock()

    def __init__(self, path: Path = DB_PATH, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._exec(
                """CREATE TABLE IF NOT EXISTS calls (
                     ts REAL, day TEXT, tier TEXT, provider TEXT, model TEXT, ok INTEGER,
                     note TEXT, in_tokens INTEGER, out_tokens INTEGER, seconds REAL)"""
            )
            self._exec(
                """CREATE TABLE IF NOT EXISTS blocked (
                     provider TEXT, model TEXT, until_ts REAL, reason TEXT,
                     PRIMARY KEY (provider, model))"""
            )
        except sqlite3.DatabaseError as e:      # "file is not a database": damaged or overwritten
            if isinstance(e, sqlite3.OperationalError) and ("locked" in str(e) or "busy" in str(e)):
                raise                           # another process holds it: the file is fine, so never say delete it
            raise UsageFileError(
                f"{self.path} cannot be read ({e}). It only holds call counts and quota blocks: rename or delete it "
                "and Relay starts a fresh one.") from None

    def _exec(self, sql: str, args: tuple = (), fetch: bool = False):
        with self._lock:
            con = sqlite3.connect(self.path, timeout=15)
            try:
                cur = con.execute(sql, args)
                rows = cur.fetchall() if fetch else None
                con.commit()
                return rows
            finally:
                con.close()

    def record(self, tier, provider, model, ok, note="", in_tokens=None, out_tokens=None, seconds=None):
        now = self.clock()
        self._exec(
            "INSERT INTO calls VALUES (?,?,?,?,?,?,?,?,?,?)",
            (now, utc_day(now), tier, provider, model, 1 if ok else 0, (note or "")[:300],
             in_tokens, out_tokens, seconds),
        )

    def count_today(self, provider: str, model: str | None = None) -> int:
        day = utc_day(self.clock())
        if model is None:
            rows = self._exec("SELECT COUNT(*) FROM calls WHERE day=? AND provider=? AND ok=1",
                              (day, provider), fetch=True)
        else:
            rows = self._exec("SELECT COUNT(*) FROM calls WHERE day=? AND provider=? AND model=? AND ok=1",
                              (day, provider, model), fetch=True)
        return int(rows[0][0])

    def block(self, provider: str, model: str, until_ts: float, reason: str):
        self._exec("INSERT OR REPLACE INTO blocked VALUES (?,?,?,?)", (provider, model, until_ts, reason[:300]))

    def blocked_reason(self, provider: str, model: str) -> str | None:
        rows = self._exec(
            "SELECT reason, until_ts FROM blocked WHERE provider=? AND model IN (?, '*') AND until_ts>?",
            (provider, model, self.clock()), fetch=True)
        return rows[0][0] if rows else None

    def unblock_all(self):
        self._exec("DELETE FROM blocked")

    def today(self) -> list[dict]:
        rows = self._exec(
            """SELECT tier, provider, model, SUM(ok), COUNT(*), SUM(COALESCE(in_tokens,0)),
                      SUM(COALESCE(out_tokens,0)) FROM calls WHERE day=?
               GROUP BY tier, provider, model ORDER BY tier, provider, model""",
            (utc_day(self.clock()),), fetch=True)
        return [dict(tier=r[0], provider=r[1], model=r[2], ok=r[3], calls=r[4], in_tokens=r[5], out_tokens=r[6])
                for r in rows]


# --------------------------------------------------------------------------- HTTP

MODEL_MISSING_RE = re.compile(
    r"model[^.\n]{0,100}?(not (found|supported|available)|does ?n[o']t exist|not exist)|"
    r"not a valid model|(invalid|unknown|unsupported|no such) model|model_not_found", re.I)
CONTEXT_RE = re.compile(r"context[ _]length|maximum context|too (long|many tokens)", re.I)
RETRY_IN_RE = re.compile(r"retry (?:in|after) ([0-9]+(?:\.[0-9]+)?) ?(s|sec|seconds|ms)\b", re.I)


def _retry_hint(headers, detail: str) -> float | None:
    """Seconds to wait, from a Retry-After header or a 'retry in 17s' style message body."""
    ra = headers.get("Retry-After") if headers else None
    if ra and re.fullmatch(r"\d+(\.\d+)?", ra.strip()):
        return float(ra)
    found = RETRY_IN_RE.search(detail or "")
    if found:
        value = float(found.group(1))
        return value / 1000 if found.group(2).lower() == "ms" else value
    return None


def _ask_once(url: str, timeout: float) -> None:
    """Windows tries a closed port on this PC again and again for 2 s, so every look at an Ollama that is off (the
    status page, the game watcher) took that long. One try without repeats (SIO_TCP_INITIAL_RTO) answers at once."""
    at = urllib.parse.urlsplit(url)
    if os.name != "nt" or at.hostname != "127.0.0.1" or not at.port:
        return
    import ctypes
    no_repeats = (ctypes.c_ubyte * 4)(0xFF, 0xFF, 0xFE, 0)
    with socket.socket() as s:
        s.settimeout(timeout)
        ctypes.WinDLL("ws2_32").WSAIoctl(ctypes.c_void_p(s.fileno()), ctypes.c_ulong(0x98000011), no_repeats, 4, None, 0,
                                         ctypes.byref(ctypes.c_ulong()), None, None)
        try:
            s.connect((at.hostname, at.port))
        except ConnectionRefusedError as e:
            raise urllib.error.URLError(e) from None
        except OSError:
            pass                    # anything else: the real request says what it is


def _open(url: str, body: dict | None, headers: dict, timeout: float):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url, data=data, method="POST" if body is not None else "GET",
        headers={"Content-Type": "application/json", "User-Agent": "relay/1.0", **headers})
    try:
        _ask_once(url, timeout)
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:600]
        except Exception:
            detail = ""
        if e.code in (429, 402):
            raise ProviderError(f"out of free quota (HTTP {e.code}): {detail}", "quota",
                                _retry_hint(e.headers, detail))
        if e.code in (401, 403):
            raise ProviderError(f"key rejected (HTTP {e.code}): {detail}", "auth")
        if e.code == 404:
            raise ProviderError(f"model not found (HTTP 404): {detail}", "model")
        if e.code == 400 and MODEL_MISSING_RE.search(detail) and not CONTEXT_RE.search(detail):
            raise ProviderError(f"model not available (HTTP 400): {detail}", "model")
        raise ProviderError(f"HTTP {e.code}: {detail}", "error")
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        raise ProviderError(f"cannot reach the server: {e}", "offline")


def get_json(url: str, headers: dict | None = None, timeout: float = 5) -> dict:
    with _open(url, None, headers or {}, timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def stream_openai(base_url: str, key: str, model: str, messages: list[dict], timeout: float = 120,
                  headers: dict | None = None, info: dict | None = None) -> Iterator[str]:
    """Stream text from any OpenAI-compatible /chat/completions endpoint."""
    body = {"model": model, "messages": messages, "stream": True}
    hdrs = {"Authorization": f"Bearer {key}", **(headers or {})}
    resp = _open(base_url.rstrip("/") + "/chat/completions", body, hdrs, timeout)
    finished = False
    with resp:
        try:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    finished = True
                    break
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if obj.get("error"):
                    err = obj["error"]
                    msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                    code = str(err.get("code", "")) if isinstance(err, dict) else ""
                    kind = "quota" if code in ("429", "402") or re.search(r"rate|quota|limit", msg, re.I) else "error"
                    raise ProviderError(msg, kind, _retry_hint(None, msg) if kind == "quota" else None)
                if info is not None and obj.get("usage"):
                    info["in_tokens"] = obj["usage"].get("prompt_tokens")
                    info["out_tokens"] = obj["usage"].get("completion_tokens")
                for choice in obj.get("choices") or []:
                    text = (choice.get("delta") or {}).get("content")
                    if text:
                        yield text
                    if choice.get("finish_reason"):
                        finished = True
        except (http.client.HTTPException, OSError) as e:
            raise ProviderError(f"connection lost mid-answer: {e or type(e).__name__}", "offline") from e
    if not finished:
        raise ProviderError("the stream ended before the answer was complete", "offline")


def stream_ollama(base_url: str, model: str, messages: list[dict], timeout: float = 600, think: bool = False,
                  num_ctx: int | None = None, max_tokens: int | None = None, keep_alive: str | None = None,
                  info: dict | None = None) -> Iterator[str]:
    """Stream text from Ollama's native /api/chat (lets us switch thinking on or off)."""
    body: dict = {"model": model, "messages": messages, "stream": True, "think": bool(think)}
    options = {}
    if num_ctx:
        options["num_ctx"] = int(num_ctx)
    if max_tokens:
        options["num_predict"] = int(max_tokens)
    if options:
        body["options"] = options
    if keep_alive:
        body["keep_alive"] = keep_alive
    resp = _open(base_url.rstrip("/") + "/api/chat", body, {}, timeout)
    finished = False
    with resp:
        try:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if obj.get("error"):
                    raise ProviderError(str(obj["error"]), "error")
                text = (obj.get("message") or {}).get("content")
                if text:
                    yield text
                if obj.get("done"):
                    finished = True
                    if info is not None:
                        info["in_tokens"] = obj.get("prompt_eval_count")
                        info["out_tokens"] = obj.get("eval_count")
        except (http.client.HTTPException, OSError) as e:
            raise ProviderError(f"connection lost mid-answer: {e or type(e).__name__}", "offline") from e
    if not finished:
        raise ProviderError("the stream ended before the answer was complete", "offline")


# --------------------------------------------------------------------------- routing

CLASSIFY_PROMPT = """You are a router. Decide who should handle the task below. Reply with exactly one word.

LOCAL  - a small offline model can do it well: rewriting, summarising or translating text that is provided, formatting, short factual questions, brainstorming, simple code or regex, explaining a common concept, casual chat.
CLOUD  - needs a stronger model or wider knowledge, but not expert work: longer essays or reports, moderate coding or debugging, multi-step maths, analysing long documents, questions about recent events.
CLAUDE - needs top-tier care: complex multi-file software work, subtle debugging, high-stakes legal, financial or medical accuracy, long careful reasoning, or the user asks for Claude.

Task:
\"\"\"{task}\"\"\"

Answer (LOCAL, CLOUD or CLAUDE):"""

HARD_RE = re.compile(
    r"\b(prove|proof|architect\w*|refactor\w*|codebase|multi-?file|production|security audit|"
    r"legal|contract|lawsuit|tax|valuation|dcf|investment memo|diagnos\w*|use claude|ask claude)\b", re.I)
MEDIUM_RE = re.compile(
    r"\b(code|coding|debug\w*|bug|function|script|program|essay|report|analy[sz]e|analysis|compare|"
    r"research|latest|news|today|this week|step by step|calculate|derive|plan|strategy)\b", re.I)


def rule_classify(text: str) -> tuple[str, str]:
    if HARD_RE.search(text):
        return "claude", "rules: looks like expert or high-stakes work"
    if MEDIUM_RE.search(text) or len(text) > 6000:
        return "cloud", "rules: needs a stronger model than the local one"
    return "local", "rules: simple enough for the local model"


def _text_of(content) -> str:
    """Flatten OpenAI-style content (string, list of parts or None) to plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return "" if content is None else str(content)


def _last_user(messages: list[dict]) -> str:
    for m in reversed(messages):
        if m.get("role") == "user":
            c = m.get("content")
            return c if isinstance(c, str) else json.dumps(c)
    return ""


def _total_chars(messages: list[dict]) -> int:
    return sum(len(m.get("content") or "") if isinstance(m.get("content"), str) else 0 for m in messages)


DEFAULT_OLLAMA_EXE = r"ollama.exe"
OLLAMA_ENV_VARS = ("OLLAMA_MODELS", "OLLAMA_KEEP_ALIVE", "OLLAMA_LOAD_TIMEOUT", "OLLAMA_FLASH_ATTENTION",
                   "OLLAMA_KV_CACHE_TYPE", "OLLAMA_GPU_OVERHEAD")


MAC_OLLAMA_PATHS = ("/opt/homebrew/bin/ollama", "/usr/local/bin/ollama",
                    "/Applications/Ollama.app/Contents/Resources/ollama")


def _find_ollama() -> str | None:
    """macOS/Linux: `ollama` from PATH, then the usual install places. Windows keeps its configured path."""
    found = shutil.which("ollama")
    if found:
        return found
    for candidate in MAC_OLLAMA_PATHS:
        if Path(candidate).exists():
            return candidate
    return None


def _optional_module(name: str):
    """Import a Relay add-on module (privacy, memory_pack, gaming) if it is there and works.
    A broken or missing add-on must never stop Relay from answering."""
    try:
        import importlib
        return importlib.import_module(name)
    except Exception:
        return None


def _ipv4_localhost(url: str) -> str:
    """'localhost' costs ~2 s per request on Windows: IPv6 ::1 is tried and refused first,
    and Ollama listens on IPv4 only."""
    return re.sub(r"^(https?://)localhost(?=[:/]|$)", r"\g<1>127.0.0.1", url or "", flags=re.I)


class Relay:
    def __init__(self, config: dict | None = None, usage: Usage | None = None, key_lookup=get_key,
                 config_path: Path = CONFIG_PATH, starter=None, killer=None,
                 memory_pack=None, sensitive_check=None, game_check=None):
        # Add-ons (Relay v2). Tests inject fakes; by default they load lazily on first use.
        # memory_pack: object with build(prompt, audience, budget_chars) -> str
        # sensitive_check: fn(text) -> list of finding kinds (empty = not sensitive)
        # game_check: fn() -> {"game": name, ...} or None
        self._memory_pack = memory_pack
        self._sensitive_check = sensitive_check
        self._game_check = game_check
        # Real add-ons load only for the real config (config=None). Tests that pass a config
        # dict never read the owner's memory, game state or private terms by accident.
        self._addons_default = config is None
        self._fixed_config = config
        self.config_path = config_path
        self.cfg = config if config is not None else load_config(config_path)
        self._normalise()
        self.usage = usage or Usage()
        self.key_lookup = key_lookup
        self.starter = starter  # test hook: replaces start_ollama's real process launch
        self.killer = killer    # test hook: replaces stop_local's real process kill

    def _normalise(self):
        lc = self.cfg.get("local", {})
        if lc.get("base_url"):
            lc["base_url"] = _ipv4_localhost(lc["base_url"])

    def reload(self):
        if self._fixed_config is None:
            try:
                self.cfg = load_config(self.config_path)
            except (OSError, json.JSONDecodeError):
                pass  # keep the last good config if the file is mid-edit
        self._normalise()

    # ---------------- the local AI only runs when asked (frees the graphics card for games)

    def ollama_running(self) -> bool:
        try:
            get_json(self.cfg["local"]["base_url"].rstrip("/") + "/api/version", timeout=2)
            return True
        except ProviderError:
            return False

    def start_ollama(self) -> tuple[bool, str]:
        """Start `ollama serve` in the background (no window) and wait until it answers."""
        if self.starter is not None:
            return self.starter()
        lc = self.cfg["local"]
        exe = lc.get("ollama_exe") or DEFAULT_OLLAMA_EXE
        if os.name != "nt" and not Path(exe).exists():
            exe = _find_ollama() or exe
        if not Path(exe).exists():
            if os.name != "nt" and exe == DEFAULT_OLLAMA_EXE:
                return False, ("Ollama is not installed (https://ollama.com). Without it, add a free cloud key "
                               "or let Claude answer")
            return False, f"Ollama not found at {exe}"
        env = os.environ.copy()
        for name in OLLAMA_ENV_VARS:  # this process may predate the user's latest settings
            value = _windows_user_env(name)
            if value:
                env[name] = value
        kw = {"env": env, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
              "stderr": subprocess.DEVNULL, "close_fds": True}
        if os.name == "nt":
            detached, new_group, breakaway = 0x00000008, 0x00000200, 0x01000000
            try:  # survive Claude or the web server closing
                subprocess.Popen([exe, "serve"], creationflags=detached | new_group | breakaway, **kw)
            except OSError:
                subprocess.Popen([exe, "serve"], creationflags=detached | new_group, **kw)
        else:
            subprocess.Popen([exe, "serve"], start_new_session=True, **kw)
        deadline = time.time() + float(lc.get("start_timeout", 180))
        while time.time() < deadline:
            if self.ollama_running():
                return True, "started"
            time.sleep(1)
        return False, f"it did not answer within {lc.get('start_timeout', 180)} seconds"

    def stop_local(self) -> list[str]:
        """Unload every model from the graphics card, then stop Ollama completely."""
        base = self.cfg["local"]["base_url"].rstrip("/")
        lines = []
        try:
            loaded = [m.get("name") or m.get("model") for m in get_json(base + "/api/ps", timeout=3).get("models", [])]
            for name in loaded:
                try:
                    with _open(base + "/api/generate", {"model": name, "keep_alive": 0}, {}, 30) as resp:
                        resp.read()
                    lines.append(f"Unloaded {name} from the graphics card.")
                except ProviderError as e:
                    lines.append(f"Could not unload {name}: {e}")
            if not loaded:
                lines.append("No model was loaded.")
        except ProviderError:
            lines.append("Ollama was not running.")
        if self.killer is not None:
            self.killer()
        elif os.name == "nt":
            for image in ("ollama app.exe", "ollama.exe", "llama-server.exe"):
                subprocess.run(["taskkill", "/F", "/IM", image], capture_output=True,
                               creationflags=0x08000000)  # CREATE_NO_WINDOW: gamewatch runs under pythonw
        elif sys.platform == "darwin":
            for cmd in (["osascript", "-e", 'quit app "Ollama"'], ["pkill", "-x", "ollama"]):
                try:
                    subprocess.run(cmd, capture_output=True, timeout=15)
                except (OSError, subprocess.SubprocessError):
                    pass
        lines.append("Ollama is stopped: the graphics card is free. It starts again by itself "
                     "the next time you ask for something local or private.")
        return lines

    # ---------------- availability

    def _all_keys(self) -> list[str]:
        return [k for p in self.cfg.get("cloud", []) for k in [self.key_lookup(p.get("key_env", ""))] if k]

    def local_status(self) -> dict:
        lc = self.cfg["local"]
        try:
            tags = get_json(lc["base_url"].rstrip("/") + "/api/tags", timeout=3)
        except ProviderError as e:
            return {"running": False, "model_installed": False, "detail": str(e)}
        names = [m.get("name", "") for m in tags.get("models", [])]
        want = lc["model"]
        installed = any(n == want or n == want + ":latest" or n.split(":")[0] == want and ":" not in want for n in names)
        return {"running": True, "model_installed": installed, "models": names}

    def local_loaded(self) -> bool:
        """True when the local model is already in memory (so classifying costs seconds, not a
        multi-minute cold load from disk)."""
        lc = self.cfg["local"]
        try:
            ps = get_json(lc["base_url"].rstrip("/") + "/api/ps", timeout=2)
        except ProviderError:
            return False
        want = lc["model"]
        return any(m.get("name") in (want, want + ":latest") or m.get("model") in (want, want + ":latest")
                   for m in ps.get("models", []))

    def cloud_models(self, prov: dict) -> list[dict]:
        """The provider's models. With the real config: the ones the monthly check chose (free_model_update.py), the
        same list the offload uses. Any trouble: the ones in config.json."""
        if self._addons_default:
            try:
                import offload
                import offload_catalog as oc
                same = next(p for p in offload.settings(self.cfg)["providers"] if p.get("name") == prov["name"])
                found = oc.models_for({**same, "models": prov.get("models", [])}, oc.load(oc.cache_path(DB_PATH.parent)),
                                      offload.settings(self.cfg).get("catalog") is not False)
                if found:
                    return found
            except Exception:
                pass
        return prov.get("models", [])

    def cloud_candidates(self) -> list[tuple[dict, dict, str]]:
        out = []
        for prov in self.cfg.get("cloud", []):
            if prov.get("enabled", True) is False:
                continue
            key = self.key_lookup(prov.get("key_env", ""))
            if not key:
                continue
            name = prov["name"]
            if self.usage.blocked_reason(name, "*"):
                continue
            plimit = prov.get("daily_limit")
            if plimit and self.usage.count_today(name) >= plimit:
                continue
            for m in self.cloud_models(prov):
                if m.get("enabled", True) is False or self.usage.blocked_reason(name, m["id"]):
                    continue
                mlimit = m.get("daily_limit")
                if mlimit and self.usage.count_today(name, m["id"]) >= mlimit:
                    continue
                out.append((prov, m, key))
        return out

    def _handle_failure(self, prov: dict, model: dict, err: ProviderError):
        name, mid, now = prov["name"], model["id"], self.usage.clock()
        msg = str(err)
        if err.kind == "quota":
            per_day = re.search(r"per[- ]?day|daily|free-models-per-day|RPD", msg, re.I)
            no_credit = "HTTP 402" in msg  # payment required: won't clear in minutes
            if per_day or no_credit:
                until = next_utc_midnight(now)
            elif err.retry_after is not None and err.retry_after < 3600:
                until = now + err.retry_after
            elif err.retry_after is not None:
                until = min(now + err.retry_after, next_utc_midnight(now))
            else:
                # No per-day signal and no wait time: usually a short burst limit
                # ("temporarily rate-limited upstream, retry shortly"), so back off briefly.
                until = now + float(self.cfg.get("router", {}).get("quota_backoff_seconds", 120))
            scope = "*" if (per_day and prov.get("daily_limit")) else mid
            self.usage.block(name, scope, until, "out of free quota")
        elif err.kind == "auth":
            self.usage.block(name, "*", now + 3600, "API key rejected")
        elif err.kind == "model":
            self.usage.block(name, mid, now + 24 * 3600, "model not available")
        if err.kind in ("model", "error"):       # a retired or failing model: free_model_update.py finds another
            try:
                import free_model_update
                free_model_update.note_failure(Path(self.usage.path).parent, name, mid, err.kind)
            except Exception:
                pass

    # ---------------- classification

    # ---------------- add-ons: privacy, memory, games (Relay v2)

    def sensitive_kinds(self, text: str) -> list[str]:
        """Kinds of sensitive data in text (empty list = fine to send to a cloud model)."""
        if not (self.cfg.get("privacy") or {}).get("enabled", True):
            return []
        # Rule 39: a missing or broken filter fails closed (treated as sensitive).
        check = self._sensitive_check
        if check is None and self._addons_default:
            mod = _optional_module("privacy")
            if mod is None:
                return ["filter_error"]

            gate = _optional_module("offload_gate")
            if gate is None:
                return ["filter_error"]

            def check(t, _m=mod, _g=gate):
                # privacy.py finds formats (a card number, an e-mail address); offload_gate finds a secret by its label
                # in any wording ("my ATM PIN is 4821", "password - Tiger$99"), as Free answer and the offload already do.
                terms = _m.load_terms()
                kinds = [f.get("kind", "?") for f in _m.scan(t, terms)]
                if not kinds:
                    why = _g.extreme_problem(t, terms, _m.scan, open_level=True)
                    kinds = [why] if why else []
                return kinds
            self._sensitive_check = check
        if check is None:
            return []  # injected test config without a check: no real add-ons load
        try:
            return sorted(set(check(text) or []))
        except Exception:
            return ["filter_error"]

    def game_running(self) -> dict | None:
        check = self._game_check
        if check is None and self._addons_default:
            mod = _optional_module("gaming")
            if mod is not None:
                check = self._game_check = mod.game_running
        if check is None:
            return None
        try:
            return check()
        except Exception:
            return None

    def _pack(self):
        if self._memory_pack is None and self._addons_default:
            mod = _optional_module("memory_pack")
            if mod is not None:
                try:
                    self._memory_pack = mod.MemoryPack()
                except Exception:
                    self._memory_pack = None
        return self._memory_pack

    def with_memory(self, messages: list[dict], audience: str) -> list[dict]:
        """Add the owner's memory pack as a system message. audience: local (personal memory),
        cloud_no_training (personal but never sensitive) or cloud (style rules only)."""
        mc = self.cfg.get("memory") or {}
        if not mc.get("enabled", True):
            return messages
        pack = self._pack()
        if pack is None:
            return messages
        budget = mc.get("local_budget_chars", 4000) if audience == "local" else mc.get("cloud_budget_chars", 2500)
        try:
            text = pack.build(_last_user(messages), audience=audience, budget_chars=budget)
        except Exception:
            return messages
        if not text or not text.strip():
            return messages
        if messages and messages[0].get("role") == "system":
            return [{"role": "system", "content": text + "\n\n" + messages[0]["content"]}] + messages[1:]
        return [{"role": "system", "content": text}] + messages

    def classify(self, messages: list[dict]) -> tuple[str, str]:
        text = _last_user(messages)
        rc = self.cfg.get("router", {})
        if _total_chars(messages) > rc.get("long_input_chars", 45000):
            return "cloud", "long input: cloud models have bigger context windows"
        lc = self.cfg["local"]
        mode = rc.get("classifier", "hybrid")
        rule_tier, rule_reason = rule_classify(text)
        if mode == "rules":
            return rule_tier, rule_reason
        # hybrid: keyword hits and short chat are decided instantly; only longer requests
        # with no clear signal are worth the few seconds a model judgement costs.
        if mode == "hybrid" and (rule_tier != "local" or len(text) < rc.get("hybrid_min_chars", 200)):
            return rule_tier, rule_reason
        if self.local_loaded():
            try:
                out = ""
                # Generous budget: some models reason silently before answering even with
                # thinking off. Stop reading as soon as a tier word appears.
                for chunk in stream_ollama(
                        lc["base_url"], lc["model"],
                        [{"role": "user", "content": CLASSIFY_PROMPT.format(task=text[:4000])}],
                        timeout=rc.get("classifier_timeout", 90), think=False,
                        max_tokens=rc.get("classifier_max_tokens", 400),
                        num_ctx=lc.get("num_ctx"), keep_alive=lc.get("keep_alive")):
                    out += chunk
                    found = re.search(r"\b(LOCAL|CLOUD|CLAUDE)\b", out.upper())
                    if found:
                        tier = found.group(1).lower()
                        return tier, f"the local model judged this a {tier} task"
            except ProviderError:
                pass
        return rule_tier, rule_reason

    # ---------------- hand-off

    def handoff(self, messages: list[dict]) -> str:
        convo = [m for m in messages if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)]
        if not convo:
            return ""
        users = [i for i, m in enumerate(convo) if m["role"] == "user"]
        cut = users[-1] if users else len(convo)
        last = convo[cut]["content"] if users else ""
        earlier = (convo[:cut] + convo[cut + 1:])[-8:]
        parts = []
        if earlier:
            parts.append("Context from an earlier chat with a free model (most recent last):")
            for m in earlier:
                c = m["content"]
                if len(c) > 1500:
                    c = c[:1500] + " [...]"
                parts.append(f"[{m['role']}] {c}")
            parts.append("")
            parts.append("Task:")
        parts.append(last)
        return "\n".join(parts)

    # ---------------- main entry

    def run(self, messages: list[dict], tier: str = "auto", private: bool = False,
            think: bool | None = None, system: str | None = None, memory: bool = True,
            source: str | None = None) -> Iterator[dict]:
        """Yield events: route, model, status, text, fallback, handoff, error, done.

        Relay v2: sensitive requests never go to a cloud model, a running game keeps the
        local AI off, and the owner's memory pack is added per audience (memory=False skips)."""
        self.reload()
        messages = [{**m, "content": _text_of(m.get("content"))} for m in messages
                    if isinstance(m, dict) and m.get("role") in ("system", "user", "assistant")]

        # A leading /local, /cloud or /claude in the message overrides everything else.
        for m in reversed(messages):
            if m["role"] == "user":
                hit = re.match(r"^\s*/(local|cloud|claude)\b[ \t]*", m["content"], re.I)
                if hit:
                    tier = hit.group(1).lower()
                    m["content"] = m["content"][hit.end():].lstrip("\r\n")
                break
        if not messages or not _last_user(messages).strip():
            yield {"type": "error", "message": "empty request"}
            yield {"type": "done", "tier": None}
            return
        if system:
            messages = [{"role": "system", "content": system}] + messages

        tier = (tier or "auto").lower()
        if tier not in TIERS + ("auto",):
            tier = "auto"
        # Rule 39: sensitive data never goes to a cloud model, not even as a fallback.
        sensitive = [] if private or tier == "claude" else self.sensitive_kinds(
            "\n".join(m["content"] for m in messages if m["role"] in ("user", "system", "assistant")))
        auto_chosen = tier == "auto" and not private and not sensitive  # only then may Relay switch tiers
        reason = "you picked this tier"
        if private:
            tier, reason = "local", "private mode: nothing leaves this PC"
        elif sensitive:
            what = ", ".join(k.replace("_", " ") for k in sensitive)
            if tier == "auto" and self.classify(messages)[0] == "claude":
                tier, reason = "claude", f"needs Claude; it holds sensitive details ({what}), so no free cloud model"
            else:
                tier, reason = "local", f"it holds sensitive details ({what}), so it stays on this PC"
                private = True
        elif tier == "auto":
            tier, reason = self.classify(messages)
            # Design decision: the local model is slow and weaker, so Auto uses the free
            # cloud when it can; the local model stays for Private, sensitive and offline use (if
            # the cloud fails, Auto still falls back to local below).
            if (tier == "local" and (self.cfg.get("router") or {}).get("prefer_cloud")
                    and self.cloud_candidates()):
                tier, reason = "cloud", "the free cloud is faster; your PC's model is kept for private and offline use"
        self._run_memory = memory

        lc = self.cfg["local"]
        if tier == "local" and not private and _total_chars(messages) > lc.get("max_input_chars", 45000):
            if self.cloud_candidates():
                tier, reason = "cloud", "too long for the local model's memory, so cloud"
        if tier == "cloud" and not self.cloud_candidates():
            tier, reason = "local", "no free cloud quota or keys available, so local"

        yield {"type": "route", "tier": tier, "reason": reason}

        if tier == "claude":
            self.usage.record("claude", "claude", "handoff", True, "hand-off prompt prepared")
            yield {"type": "handoff", "prompt": self.handoff(messages),
                   "url": self.cfg.get("router", {}).get("handoff_url", "https://claude.ai/new")}
            yield {"type": "done", "tier": "claude"}
            return

        tried_cloud = False
        if tier == "cloud":
            tried_cloud = True
            if (yield from self._cloud_attempts(messages)):
                return
            yield {"type": "route", "tier": "local", "fell_back": True,
                   "reason": "every free cloud option failed or is out of quota, so local"}

        game = self.game_running()
        if not self.ollama_running() or game:
            # The local AI is switched off (or a game is running). In Auto mode, don't wake the
            # graphics card for something the free cloud can answer; otherwise start it on demand.
            if game and auto_chosen and not tried_cloud and self.cloud_candidates():
                tried_cloud = True
                yield {"type": "route", "tier": "cloud", "fell_back": True,
                       "reason": f"a game is running ({(game.get('name') or game.get('game') or 'a game')}), so the free cloud "
                                 f"answered and your graphics card stays with the game"}
                if (yield from self._cloud_attempts(messages)):
                    return
            if game:
                self.usage.record("local", "ollama", lc["model"], False, "a game is running")
                yield {"type": "error", "message": f"the local AI is paused while your game runs "
                                                   f"({(game.get('name') or game.get('game') or 'a game')}), so your graphics card "
                                                   f"stays free. Ask again after the game, or use the cloud tier "
                                                   f"if it holds nothing private."}
                yield {"type": "done", "tier": "local", "provider": "ollama", "model": lc["model"]}
                return
            if auto_chosen and not tried_cloud and self.cloud_candidates():
                tried_cloud = True
                yield {"type": "route", "tier": "cloud", "fell_back": True,
                       "reason": "the local AI is switched off, so the free cloud answered and "
                                 "your graphics card stays free"}
                if (yield from self._cloud_attempts(messages)):
                    return
                yield {"type": "route", "tier": "local", "fell_back": True,
                       "reason": "every free cloud option failed, so starting the local AI"}
            if lc.get("autostart", True):
                yield {"type": "status", "message": "Starting the local AI on your graphics card "
                                                    "(up to a couple of minutes the first time)..."}
                ok, why = self.start_ollama()
                if not ok:
                    self.usage.record("local", "ollama", lc["model"], False, f"could not start Ollama: {why}")
                    yield {"type": "error", "message": f"local model failed: Ollama is not running and could "
                                                       f"not be started ({why}). Start it from the Start menu "
                                                       f"or run Start-Relay."}
                    yield {"type": "done", "tier": "local", "provider": "ollama", "model": lc["model"]}
                    return

        think_flag = lc.get("think_by_default", False) if think is None else bool(think)
        yield {"type": "model", "tier": "local", "provider": "ollama", "model": lc["model"]}
        info = {}
        t0 = time.time()
        got = False
        local_messages = self.with_memory(messages, "local") if memory else messages
        try:
            for chunk in stream_ollama(lc["base_url"], lc["model"], local_messages, timeout=lc.get("timeout", 900),
                                       think=think_flag, num_ctx=lc.get("num_ctx"),
                                       keep_alive=lc.get("keep_alive"), info=info):
                got = True
                yield {"type": "text", "text": chunk}
            self.usage.record("local", "ollama", lc["model"], got, "" if got else "empty answer",
                              info.get("in_tokens"), info.get("out_tokens"), time.time() - t0)
            if not got:
                yield {"type": "error", "message": "the local model returned nothing"}
        except ProviderError as e:
            self.usage.record("local", "ollama", lc["model"], False, str(e), seconds=time.time() - t0)
            hint = " Is Ollama running? Start it from the Start menu or run Start-Relay." if e.kind == "offline" else ""
            if e.kind == "model":
                hint = f" Run: ollama pull {lc['model']}"
            # Auto chose local and nothing was shown yet: try the free cloud instead of failing,
            # unless the cloud was already tried in this run or the user wanted local/private.
            if auto_chosen and not got and not tried_cloud and self.cloud_candidates():
                why = "Ollama is not running" if e.kind == "offline" else "the local model failed"
                if e.kind == "model":
                    why = f"local model {lc['model']} is not downloaded"
                yield {"type": "route", "tier": "cloud", "fell_back": True,
                       "reason": f"{why}, so the free cloud answered instead"}
                if (yield from self._cloud_attempts(messages)):
                    return
            yield {"type": "error", "message": f"local model failed: {e}.{hint}"}
        yield {"type": "done", "tier": "local", "provider": "ollama", "model": lc["model"]}

    def _cloud_attempts(self, messages: list[dict]):
        """Try each free cloud model in order. Yields events; returns True once one answered
        (or failed mid-answer, which also ends the run), False if every option failed first."""
        secrets = self._all_keys()
        for prov, model, key in self.cloud_candidates():
            if self.usage.blocked_reason(prov["name"], model["id"]):  # blocked earlier in this run
                continue
            yield {"type": "model", "tier": "cloud", "provider": prov["name"], "model": model["id"]}
            info: dict = {}
            started = False
            t0 = time.time()
            # Rule 39: personal (never sensitive) memory only for providers that do not
            # train on the data; the others get the non-personal style rules only.
            sent = messages
            if getattr(self, "_run_memory", True):
                sent = self.with_memory(messages, "cloud_no_training" if prov.get("no_training") else "cloud")
            minute = int(model.get("tokens_per_minute") or 0)
            if minute and _total_chars(sent) / 4 > minute:      # the provider would refuse it: say so, do not send it
                yield {"type": "fallback", "from": f"{prov['name']}/{model['id']}",
                       "error": f"too big for the free plan: it takes {minute:,} tokens a minute and this has about "
                                f"{_total_chars(sent) // 4:,}"}
                continue
            try:
                for chunk in stream_openai(prov["base_url"], key, model["id"], sent,
                                           timeout=prov.get("timeout", 120),
                                           headers=prov.get("headers"), info=info):
                    started = True
                    yield {"type": "text", "text": chunk}
                if not started:
                    raise ProviderError("empty answer", "error")
                self.usage.record("cloud", prov["name"], model["id"], True, "",
                                  info.get("in_tokens"), info.get("out_tokens"), time.time() - t0)
                yield {"type": "done", "tier": "cloud", "provider": prov["name"], "model": model["id"]}
                return True
            except ProviderError as e:
                note = mask(str(e), secrets)
                self.usage.record("cloud", prov["name"], model["id"], False, note, seconds=time.time() - t0)
                self._handle_failure(prov, model, e)
                if started:
                    yield {"type": "error", "message": f"{prov['name']} stopped mid-answer: {note[:200]}"}
                    yield {"type": "done", "tier": "cloud", "provider": prov["name"], "model": model["id"]}
                    return True
                yield {"type": "fallback", "from": f"{prov['name']}/{model['id']}", "error": note[:200]}
        return False

    def ask(self, prompt: str, tier: str = "auto", private: bool = False, think: bool | None = None,
            system: str | None = None, history: list[dict] | None = None, memory: bool = True,
            source: str | None = None) -> dict:
        """Non-streaming helper: returns {text, tier, provider, model, reason, events, handoff, errors}."""
        messages = list(history or []) + [{"role": "user", "content": prompt}]
        result = {"text": "", "tier": None, "provider": None, "model": None, "reason": "",
                  "handoff": None, "errors": [], "fallbacks": [], "fell_back_to_local": False,
                  "fell_back_to_cloud": False, "notes": []}
        parts = []
        for ev in self.run(messages, tier=tier, private=private, think=think, system=system,
                           memory=memory, source=source):
            t = ev["type"]
            if t == "route":
                result["tier"], result["reason"] = ev["tier"], ev["reason"]
                if ev.get("fell_back"):
                    result["fell_back_to_" + ("local" if ev["tier"] == "local" else "cloud")] = True
            elif t == "model":
                result["provider"], result["model"] = ev["provider"], ev["model"]
            elif t == "text":
                parts.append(ev["text"])
            elif t == "fallback":
                result["fallbacks"].append(ev)
            elif t == "handoff":
                result["handoff"] = ev["prompt"]
            elif t == "error":
                result["errors"].append(ev["message"])
            elif t == "status":
                result["notes"].append(ev["message"])
        result["text"] = "".join(parts)
        return result

    # ---------------- reporting

    def status(self) -> dict:
        self.reload()
        cloud = []
        for prov in self.cfg.get("cloud", []):
            name = prov["name"]
            has_key = bool(self.key_lookup(prov.get("key_env", "")))
            models = []
            for m in self.cloud_models(prov):
                models.append({"id": m["id"], "used_today": self.usage.count_today(name, m["id"]),
                               "daily_limit": m.get("daily_limit"),
                               "blocked": self.usage.blocked_reason(name, m["id"])})
            cloud.append({"name": name, "label": prov.get("label", name), "has_key": has_key,
                          "key_env": prov.get("key_env"), "signup": prov.get("signup"),
                          "enabled": prov.get("enabled", True) is not False,
                          "used_today": self.usage.count_today(name), "daily_limit": prov.get("daily_limit"),
                          "blocked": self.usage.blocked_reason(name, "*"), "models": models})
        return {"local": {**self.local_status(), "model": self.cfg["local"]["model"]},
                "cloud": cloud, "cloud_ready": len(self.cloud_candidates()), "today": self.usage.today()}

    def doctor(self) -> list[str]:
        """Check every configured model against what each provider really offers."""
        self.reload()
        lines = []
        ls = self.local_status()
        if not ls["running"]:
            lines.append(f"LOCAL  Ollama is not reachable at {self.cfg['local']['base_url']}")
        elif not ls["model_installed"]:
            lines.append(f"LOCAL  Ollama runs, but {self.cfg['local']['model']} is not downloaded")
        else:
            lines.append(f"LOCAL  ok: {self.cfg['local']['model']}")
        for prov in self.cfg.get("cloud", []):
            key = self.key_lookup(prov.get("key_env", ""))
            if not key:
                hint = (f"set user env var {prov.get('key_env')}" if sys.platform == "win32"     # the Windows wording as before
                        else key_hint(prov.get('key_env', '')))
                lines.append(f"CLOUD  {prov['name']}: no key ({hint}; get one at {prov.get('signup')})")
                continue
            try:
                data = get_json(prov["base_url"].rstrip("/") + "/models",
                                {"Authorization": f"Bearer {key}", **(prov.get("headers") or {})}, timeout=15)
                ids = {str(m.get("id", "")).removeprefix("models/") for m in data.get("data", [])}
                for m in self.cloud_models(prov):
                    ok = m["id"] in ids
                    lines.append(f"CLOUD  {prov['name']}: {m['id']} {'ok' if ok else 'NOT OFFERED (edit config.json)'}")
            except ProviderError as e:
                lines.append(f"CLOUD  {prov['name']}: {mask(str(e), [key])[:200]}")
        return lines


# --------------------------------------------------------------------------- documents

MARKITDOWN_EXTS = frozenset({".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".epub", ".html",
                             ".htm", ".msg", ".zip", ".csv", ".json", ".xml"})
BINARY_SNIFF_BYTES = 8192
CONVERT_TIMEOUT = 120.0
# Test hook: a path string or a list of args that replaces the converter lookup entirely.
MARKITDOWN_OVERRIDE: str | list[str] | None = None


def _as_command(value) -> list[str] | None:
    """A converter setting is a path string or a list of args; return it as an arg list."""
    if isinstance(value, str) and value.strip():
        return [value.strip().strip('"')]
    if isinstance(value, (list, tuple)) and value and all(isinstance(v, str) and v for v in value):
        return list(value)
    return None


def _command_exists(cmd: list[str]) -> bool:
    return bool(cmd) and (Path(cmd[0]).is_file() or shutil.which(cmd[0]) is not None)


def find_markitdown(cfg: dict | None = None) -> list[str] | None:
    """Locate the MarkItDown CLI: config tools.markitdown, PATH, then the usual install folders."""
    if MARKITDOWN_OVERRIDE is not None:
        return _as_command(MARKITDOWN_OVERRIDE)
    if cfg is None:
        try:
            cfg = load_config()
        except (OSError, ValueError):
            cfg = {}
    tools = cfg.get("tools") if isinstance(cfg, dict) else None
    configured = _as_command(tools.get("markitdown")) if isinstance(tools, dict) else None
    if configured and _command_exists(configured):
        return configured
    found = shutil.which("markitdown")
    if found:
        return [found]
    home = os.environ.get("USERPROFILE") or str(Path.home())
    candidates = [Path(home) / ".local" / "bin" / "markitdown.exe"]
    if os.environ.get("APPDATA"):
        candidates.append(Path(os.environ["APPDATA"]) / "uv" / "tools" / "markitdown" / "Scripts"
                          / "markitdown.exe")
    for c in candidates:
        if c.is_file():
            return [str(c)]
    return None


def _plain_text(path: Path, max_chars: int) -> tuple[str, str]:
    """UTF-8 (BOM aware) or UTF-16 text; files with NUL bytes in the first 8 KB are skipped."""
    try:
        with open(path, "rb") as fb:
            head = fb.read(BINARY_SNIFF_BYTES)
        if head.startswith((b"\xff\xfe", b"\xfe\xff")):
            encoding = "utf-16"
        elif b"\x00" in head:
            return "", "binary file"
        else:
            encoding = "utf-8-sig"
        with open(path, "r", encoding=encoding, errors="replace") as f:
            text = f.read(max_chars + 1)
    except PermissionError:
        return "", "permission denied"
    except OSError as e:
        return "", f"cannot read: {e.strerror or e}"
    if len(text) > max_chars:
        return text[:max_chars], f"truncated to {max_chars:,} characters"
    return text, ""


def _kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":  # the uv launcher starts the real converter as a child process
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=10,
                           creationflags=0x08000000)
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _convert(cmd: list[str], path: Path, timeout: float) -> tuple[str | None, str]:
    """Run the converter. Returns (markdown, "") or (None, reason)."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "env": env}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    try:
        proc = subprocess.Popen([*cmd, os.path.abspath(path)], **kw)
    except OSError as e:
        return None, f"conversion failed: cannot start the converter ({e.strerror or e})"
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            proc.communicate(timeout=5)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        return None, "conversion timed out"
    if proc.returncode != 0:
        lines = [ln.strip() for ln in err.decode("utf-8", "replace").splitlines() if ln.strip()]
        detail = lines[-1][:300] if lines else f"exit code {proc.returncode}"
        return None, f"conversion failed: {detail}"
    return out.decode("utf-8", "replace").lstrip("﻿"), ""


def document_text(path: str | Path, max_chars: int = 200_000, timeout: float | None = None,
                  converter: str | list[str] | None = None) -> tuple[str, str]:
    """Return (text, note) for a file. Never raises: a file that cannot be read gives ("", reason).

    PDF, Office, web, archive and data files are converted to Markdown with MarkItDown; other
    files are read as plain text. note says what happened ("" for a whole plain-text file).
    """
    try:
        p = Path(path)
        ext = p.suffix.lower()
        if ext not in MARKITDOWN_EXTS:
            return _plain_text(p, max_chars)
        label = ext[1:].upper()
        cmd = _as_command(converter) or find_markitdown()
        if not cmd:
            return "", f"MarkItDown is not installed, so this {label} was skipped"
        text, problem = _convert(cmd, p, CONVERT_TIMEOUT if timeout is None else timeout)
        if text is None:
            return "", problem
        if not text.strip():
            return "", f"MarkItDown found no text in this {label} (a scanned file needs OCR)"
        if len(text) > max_chars:
            return text[:max_chars], f"converted with MarkItDown, truncated to {max_chars:,} characters"
        return text, "converted with MarkItDown"
    except Exception as e:  # a bad file must never crash the caller
        return "", f"conversion failed: {type(e).__name__}: {e}"


# --------------------------------------------------------------------------- CLI

def status_text(st: dict, on_plan: bool = False) -> str:
    """relay.status() in plain English, for `relay status`. on_plan: smart_router.plan is on."""
    loc = st.get("local", {})
    model = loc.get("model", "?")
    if not loc.get("running"):
        lines = [f"Local: switched off, so the graphics card is free. It starts by itself when you ask "
                 f"for something local or private ({model})."]
    elif not loc.get("model_installed"):
        lines = [f"Local: running, but {model} is not downloaded. Fix: ollama pull {model}"]
    else:
        lines = [f"Local: ready ({model})"]
    lines.append(f"Cloud options ready now: {st.get('cloud_ready', 0)}")
    for p in st.get("cloud", []):
        if not p.get("enabled", True):
            lines.append(f"- {p.get('label', p['name'])}: switched off in config.json")
            continue
        if not p.get("has_key"):
            # on the Claude plan no key is needed, so a free model without one is not "missing" anything
            missing = "optional, not set up" if on_plan else "key: no"
            lines.append(f"- {p.get('label', p['name'])}: {missing} ({key_hint(p.get('key_env', ''))}; "
                         f"get one at {p.get('signup')})")
            continue
        used = f"used today {p.get('used_today', 0)}"
        if p.get("daily_limit"):
            used += f" of {p['daily_limit']}"
        head = f"- {p.get('label', p['name'])}: key: yes, {used}"
        if p.get("blocked"):
            head += f", blocked ({p['blocked']})"
        lines.append(head)
        for m in p.get("models", []):
            if m.get("blocked"):
                lines.append(f"    {m['id']}: blocked ({m['blocked']})")
            else:
                mu = f"used today {m.get('used_today', 0)}"
                if m.get("daily_limit"):
                    mu += f" of {m['daily_limit']}"
                lines.append(f"    {m['id']}: {mu}")
    return "\n".join(lines)


def _cli(argv=None) -> int:
    try:
        return _cli_run(argv)
    except (ConfigError, UsageFileError) as e:     # a broken settings or usage file: one clear line, not a traceback
        print(f"[relay] {e}", file=sys.stderr)
        return 2


def _cli_run(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="relay", description="Route a request to local, free cloud or Claude.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask", help="ask a question")
    a.add_argument("prompt", nargs="+")
    a.add_argument("--tier", default="auto", choices=["auto", "local", "cloud", "claude"])
    a.add_argument("--private", action="store_true", help="keep everything on this PC")
    a.add_argument("--think", action="store_true", help="let the local model reason first (slower, better)")
    a.add_argument("--system", default=None)
    a.add_argument("--file", action="append", default=[], metavar="PATH",
                   help="add a document (PDF, Word, PowerPoint, Excel, text...) to the prompt; repeatable")
    s = sub.add_parser("status", help="show tiers, keys and today's usage")
    s.add_argument("--json", action="store_true", help="raw data instead of plain English")
    sub.add_parser("start", help="start the local AI (Ollama) now, for example before using Open WebUI")
    sub.add_parser("doctor", help="check the configured models really exist")
    sub.add_parser("unblock", help="forget remembered quota blocks")
    c = sub.add_parser("cloud-settings", help="copy your cloud-safe Claude Code settings into a repo (for cloud chats)")
    c.add_argument("path", nargs="?", default=None, help="repo folder (default: current folder)")
    c.add_argument("--all", action="store_true", help="every repo under cloud_settings_roots in config")
    c.add_argument("--setup-script", action="store_true", help="print the setup script for the claude.ai cloud environment")
    c.add_argument("--check", action="store_true", help="report only; exit 1 if anything is missing or stale")
    sub.add_parser("stop", help="unload the local models and stop Ollama, freeing the graphics card")
    u = sub.add_parser("update", help="invite copies: get the newest signed Relay from the person who invited you")
    u.add_argument("--again", action="store_true", help="install even when this is already the newest version")
    o = sub.add_parser("offload", help="free model offload: status, on, off, test (one tiny live call per key), "
                                       "refresh (check for better free models now; by itself once a month) "
                                       "or log (what was offloaded, refused or failed; no text)")
    o.add_argument("action", nargs="?", default="status", choices=["status", "on", "off", "test", "refresh", "log"])
    o.add_argument("provider", nargs="?", default=None, help="test only this provider (name from config.json)")
    o.add_argument("--days", type=int, default=7, help="log only: the last N days (0 = all time; default 7)")
    sub.add_parser("keys", help="which provider keys are present or missing (never shows a key)")
    fr = sub.add_parser("free", help="free models (Groq) for simple messages and side tasks: on, off, status or models "
                                     "(which models are used, the last check for better ones; never shows a key)")
    fr.add_argument("action", nargs="?", default="status", choices=["status", "on", "off", "models"])
    st = sub.add_parser("startup", help="what starts with this computer: show it, or on / off")
    st.add_argument("what", nargs="?", choices=["on", "off"])
    st.add_argument("--asked", action="store_true", help="the person asked: also switch on what they switched off")
    st.add_argument("--json", action="store_true")
    k = sub.add_parser("key", help="Mac: a key an older Relay saved, or one you want to use (kept in the Keychain); "
                                   "'relay key plan' goes back to your own Claude plan; 'relay key remove' deletes the key")
    how = k.add_mutually_exclusive_group()
    how.add_argument("what", nargs="?", choices=["plan", "remove"],
                     help="plan: use your own Claude plan again instead of a key; remove: delete Relay's saved key")
    how.add_argument("--provider", choices=["groq", "gemini", "openrouter"], default=None,
                   help="instead: add or change the free models key (groq; the other two are no longer used)")
    sl = sub.add_parser("slim", help="optional: move long notes about single files out of CLAUDE.md into files Claude "
                                     "Code loads only when those files are opened (preview unless --apply; --undo)")
    sl.add_argument("folder", nargs="?", default=None, help="the project folder (default: this folder)")
    sl.add_argument("--apply", action="store_true", help="do it (a backup is kept; every line is checked first)")
    sl.add_argument("--undo", action="store_true", help="put the backup back and remove the files slim made")
    args = ap.parse_args(argv)
    if args.cmd == "slim":                     # owner's message 258 (13 Dec 2026): only when the person asks
        import slim
        return slim.cli(args.folder, args.apply, args.undo)
    if args.cmd == "startup":                  # rule 282: the installers call this too
        import startup_app
        return startup_app.main([x for x in (args.what, args.asked and "--asked", args.json and "--json") if x])
    if args.cmd == "update":                   # the same signed update as Update-Relay.cmd and the Relay window
        import updater
        return updater.main(["--again"] if args.again else [])
    if args.cmd == "key":                      # the Relay app's "Change API key" (4 Dec 2026)
        if args.provider:                      # a free-model key (13 Dec 2026): the Mac twin of the Relay window's card
            import free_keys
            return free_keys.run_add(args.provider)
        import key_change
        return {None: key_change.run_change, "plan": key_change.run_plan, "remove": key_change.run_remove}[args.what]()
    if args.cmd == "free":                     # the friend opt-in for free models (13 Dec 2026)
        import free_models
        return free_models.cli(args.action)
    if args.cmd == "keys":                     # free offload (2 Dec 2026)
        import offload
        print(offload.keys_text())
        return 0
    if args.cmd in ("ask", "offload") and (args.cmd == "ask" or args.action in ("test", "refresh")):  # sends work to a model
        import activation
        activation.refresh_if_lapsed()
        locked = activation.block_message(detached=True)
        if not locked:
            import pause
            locked = pause.PAUSED_TEXT if pause.is_paused() else None
        if locked:
            print("[relay] " + locked, file=sys.stderr)
            return 1
    if args.cmd == "offload":                  # free offload (2 Dec 2026)
        import offload
        return offload.cli(args.action, args.provider, days=args.days)
    if args.cmd == "cloud-settings":
        import cloud_settings
        return cloud_settings.cli(args.path, args.all, args.check, load_config().get("cloud_settings_roots") or [],
                                   args.setup_script)
    relay = Relay()

    if args.cmd == "stop":
        print("\n".join(relay.stop_local()))
        return 0
    if args.cmd == "status":
        st = relay.status()
        if args.json:
            print(json.dumps(st, indent=2))
        else:
            print(status_text(st, (relay.cfg.get("smart_router") or {}).get("plan") is True))
            try:                               # Chat Search: the desktop chat capture line
                import chatsearch_bridge
                cs = chatsearch_bridge.status_line()
                if cs:
                    print(cs)
            except Exception:
                pass
            try:                               # free offload: one line, only when switched on
                import offload
                line = offload.status_line()
                if line:
                    print(line)
            except Exception:
                pass
        return 0
    if args.cmd == "start":
        game = relay.game_running() if hasattr(relay, "game_running") else None
        if game:
            print(f"A game is running ({(game.get('name') or game.get('game') or 'a game')}), so the local AI stays off to keep "
                  f"your graphics card free. It can start again after the game.")
            return 1
        if relay.ollama_running():
            print("The local AI is already running.")
            return 0
        print("Starting the local AI (up to a couple of minutes the first time)...", flush=True)
        ok, why = relay.start_ollama()
        if not ok:
            print(f"The local AI could not start: {why}. Open Ollama from the Start menu and try again.")
            return 1
        print("The local AI is running. It uses the graphics card only while answering and frees it "
              "5 minutes after the last answer (or at once with Stop-AI).")
        return 0
    if args.cmd == "doctor":
        print("\n".join(relay.doctor()))
        return 0
    if args.cmd == "unblock":
        relay.usage.unblock_all()
        print("cleared")
        return 0

    prompt = " ".join(args.prompt)
    for f in args.file:
        name = Path(f).name or str(f)
        text, note = document_text(f)
        print(f"[relay] file {name}: {note or ('included' if text else 'empty')}", file=sys.stderr)
        if text or not note:
            prompt += f"\n\n===== FILE: {name} =====\n{text or '[this file is empty]'}\n===== END OF FILE: {name} ====="
    code = 0
    for ev in relay.run([{"role": "user", "content": prompt}], tier=args.tier, private=args.private,
                        think=args.think or None, system=args.system):
        t = ev["type"]
        if t == "route":
            print(f"[relay] tier: {ev['tier']} ({ev['reason']})", file=sys.stderr)
        elif t == "model":
            print(f"[relay] model: {ev['provider']}/{ev['model']}", file=sys.stderr)
        elif t == "fallback":
            print(f"[relay] {ev['from']} failed, trying the next one: {ev['error']}", file=sys.stderr)
        elif t == "status":
            print(f"[relay] {ev['message']}", file=sys.stderr)
        elif t == "text":
            print(ev["text"], end="", flush=True)
        elif t == "handoff":
            print("This needs Claude. Paste the text below into Claude:\n")
            print(ev["prompt"])
        elif t == "error":
            print(f"\n[relay] error: {ev['message']}", file=sys.stderr)
            code = 1
    print()
    return code


if __name__ == "__main__":
    sys.exit(_cli())
