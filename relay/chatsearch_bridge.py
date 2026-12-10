"""Relay <-> Chat Search (owner decision 4 Dec 2026): every finished Chat tab turn is also handed to Chat Search, so
every chat stays searchable for good, and Relay's server asks Chat Search to refresh every 5 minutes.

Hand-over: one JSON line appended to <Chat Search home>/inbox/relay_turns.jsonl (home = CHATSEARCH_HOME or
~/.chatsearch). Only when Chat Search is installed (its home folder exists). Never raises, never waits on anything
but one small append. Line: {"chat": sha256 of the chat id, "turn", "ts" (ISO, UTC), "surface", "prompt", "reply"}.

Refresh: `chatsearch capture --quiet` (desktop app cache, this inbox, Code tab, export zips in Downloads), run at
most once at a time, in the background with no window and low priority. It also runs while Relay is paused.
Status: the one line Chat Search keeps about the desktop capture. Python standard library only.

Search from the chip (J22): page_address() finds Chat Search's own page on this computer (127.0.0.1:8740 or one of
the next 10 ports, all asked at once), page_search() asks it once, page_ensure() starts it hidden when it is installed and not running.
The search words and the results are never written anywhere (no log, file or database) and go only to 127.0.0.1;
nothing here raises.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

EVERY_S = 300
FIRST_DELAY_S = 60
RUN_LIMIT_S = 20 * 60
_RUN_LOCK = threading.Lock()


def home() -> Path:
    env = os.environ.get("CHATSEARCH_HOME")
    return Path(env).expanduser() if env else Path.home() / ".chatsearch"


def hand_over(t: dict, now: float) -> bool:
    """Append one checked turn (chat_capture._read_body's dict) to the inbox. True when written."""
    try:
        h = home()
        if not h.is_dir() or t.get("temporary") is True:
            return False
        prompt, reply = str(t.get("prompt") or ""), str(t.get("reply") or "")
        if not prompt and not reply:
            return False
        line = json.dumps({"chat": t["chat"], "turn": t["turn"], "surface": t["surface"], "prompt": prompt,
                           "reply": reply, "ts": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds")},
                          ensure_ascii=False) + "\n"
        d = h / "inbox"
        d.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(d / "relay_turns.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)
        return True
    except Exception:
        return False


def _command() -> list[str] | None:
    exe = shutil.which("chatsearch")
    if exe:
        return [exe]
    try:
        import importlib.util
        if importlib.util.find_spec("chatsearch"):
            return [sys.executable, "-m", "chatsearch"]
    except Exception:
        pass
    return None


def refresh_once(runner=None) -> str | None:
    """One `chatsearch capture --quiet`. None when another one is running or Chat Search is not installed."""
    if not _RUN_LOCK.acquire(blocking=False):
        return None
    try:
        cmd = _command()
        if cmd is None:
            return None
        flags = 0
        if os.name == "nt":
            flags = 0x08000000 | 0x00004000          # no window, below normal priority
        run = runner or subprocess.run
        r = run(cmd + ["capture", "--quiet"], capture_output=True, text=True, timeout=RUN_LIMIT_S,
                creationflags=flags, stdin=subprocess.DEVNULL)
        return (r.stdout or "").strip().splitlines()[-1] if (r.stdout or "").strip() else ""
    except Exception:
        return None
    finally:
        _RUN_LOCK.release()


def status_line() -> str | None:
    """"Desktop chat capture: ..." from Chat Search, or None when Chat Search is not installed."""
    try:
        if not home().is_dir():
            return None
        p = home() / "archive" / "desktop" / "desktop_state.json"
        if not p.exists():
            return "Desktop chat capture: not run yet"
        line = json.loads(p.read_text(encoding="utf-8")).get("line")
        return str(line)[:300] if line else "Desktop chat capture: not run yet"
    except Exception:
        return "Desktop chat capture: status unreadable"


def start(blocked=lambda: False, every_s: float = EVERY_S, first_delay_s: float = FIRST_DELAY_S, sleep=None):
    """Background loop for Relay's server. Test runs (RELAY_NO_SHARED or RELAY_NO_SMART set) never start it."""
    if os.environ.get("RELAY_NO_SHARED") or os.environ.get("RELAY_NO_SMART"):
        return None
    wait = sleep or time.sleep

    def loop():
        wait(first_delay_s)
        while True:
            try:
                if not blocked():
                    refresh_once()
            except Exception:
                pass
            wait(every_s)

    t = threading.Thread(target=loop, name="relay-chatsearch", daemon=True)
    t.start()
    return t


# ---- Search from the chip (J22): Relay's server asks Chat Search's own page, server to server. The page refuses any
# request with an Origin from another site, so the extension cannot call it itself. Nothing below logs, stores or
# sends the words or the results anywhere but 127.0.0.1, and nothing raises.

PAGE_HOST = "127.0.0.1"
PAGE_PORT = 8740
PAGE_PORTS = 11                 # 8740 and the next 10
PROBE_S = 0.4                   # per port; all ports are asked at the same time
SCAN_SLACK_S = 0.1              # how much longer than one port's limit a whole scan may take
STATUS_S = 0.8                  # /memory/status never waits longer than this for the scan
REMEMBER_S = 60.0               # a found page is remembered this long, and forgotten when a call to it fails
SEARCH_S = 2.5
ENSURE_EVERY_S = 60.0           # `chatsearch page start` at most this often
ENSURE_WAIT_S = 6.0             # a request never waits longer than this for the page to start
LIMIT_DEFAULT, LIMIT_MAX = 8, 20
SNIPPET_MAX = 300
WORDS_MAX = 500
LABELS = {"claude-web": "Claude.ai", "claude-code": "Claude Code", "claude-desktop": "Desktop app",
          "cloud-code": "Cloud Code", "claude-code-web": "Cloud Code", "claude-code-cloud": "Cloud Code"}
START_MARK, END_MARK = "\x02", "\x03"
_PAGE_LOCK = threading.Lock()
_page = {"address": None, "chats": 0, "at": 0.0}
_ensure = {"at": None}
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # no proxy: the call stays on this computer
_SAID_RE = re.compile(r"http://127\.0\.0\.1:(\d{2,5})/")


def _base(port: int) -> str:
    return f"http://{PAGE_HOST}:{port}/"


def _get_json(url: str, timeout: float):
    """One GET to the page on 127.0.0.1, with no Origin header. Raises on any failure (the callers catch)."""
    if not url.startswith(f"http://{PAGE_HOST}:"):
        raise ValueError("only 127.0.0.1")
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with _OPENER.open(req, timeout=timeout) as r:
        raw = r.read(4_000_000)
    return json.loads(raw.decode("utf-8"))


def _count(v) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def forget() -> None:
    with _PAGE_LOCK:
        _page.update(address=None, chats=0, at=0.0)


def _ask(port: int, timeout: float) -> int | None:
    """The page's chat count when Chat Search's page answers on `port` within `timeout`, else None. Never raises."""
    try:
        stats = _get_json(_base(port) + "api/stats", timeout)
    except Exception:
        return None
    if not isinstance(stats, dict) or "conversations" not in stats:
        return None
    return _count(stats.get("conversations"))


def _remember(port: int, chats: int) -> str:
    with _PAGE_LOCK:
        _page.update(address=_base(port), chats=chats, at=time.monotonic())
    return _base(port)


def _probe(port: int, timeout: float) -> str | None:
    chats = _ask(port, timeout)
    return None if chats is None else _remember(port, chats)


def _scan(ports, timeout: float) -> tuple[int, int] | None:
    """All `ports` asked at once, each on its own thread with `timeout`; the first page that answers wins. Returns
    (port, chats) or None, never later than `timeout` plus a little: a port that is slow to refuse (Windows takes
    about 0.4 s per closed port) no longer adds up, so nothing listening costs one timeout, not eleven (J22 review)."""
    ports = list(ports)
    if not ports:
        return None
    lock = threading.Lock()
    done = threading.Event()
    found: list = []
    left = [len(ports)]

    def one(port: int) -> None:
        chats = _ask(port, timeout)
        with lock:
            if chats is not None and not found:
                found.append((port, chats))
            left[0] -= 1
            if found or left[0] <= 0:
                done.set()

    for port in ports:
        try:
            threading.Thread(target=one, args=(port,), name="relay-chatsearch-probe", daemon=True).start()
        except Exception:
            with lock:
                left[0] -= 1
                if left[0] <= 0:
                    done.set()
    done.wait(timeout + SCAN_SLACK_S)
    with lock:
        return found[0] if found else None


def page_address(deadline: float | None = None) -> str | None:
    """'http://127.0.0.1:<port>/' of the running page, or None. Asks 8740 and the next 10 ports at the same time
    (0.4 s at most, never past `deadline`, a time.monotonic() value); a found page is remembered for 60 s."""
    try:
        with _PAGE_LOCK:
            if _page["address"] and time.monotonic() - _page["at"] < REMEMBER_S:
                return _page["address"]
        left = PROBE_S if deadline is None else min(PROBE_S, deadline - time.monotonic() - SCAN_SLACK_S)
        if left <= 0.05:
            forget()
            return None
        hit = _scan(range(PAGE_PORT, PAGE_PORT + PAGE_PORTS), left)
        if hit:
            return _remember(*hit)
        forget()
        return None
    except Exception:
        return None


def installed() -> bool:
    try:
        return _command() is not None
    except Exception:
        return False


def _start_page(cmd: list[str], runner, said: dict) -> None:
    """`<command> page start`, hidden. It prints '<brand> is at <address>'; the port is kept in `said`."""
    try:
        run = runner or subprocess.run
        r = run(cmd + ["page", "start"], capture_output=True, text=True, timeout=60,
                creationflags=0x08000000 if os.name == "nt" else 0, stdin=subprocess.DEVNULL)
        m = _SAID_RE.search(str(getattr(r, "stdout", "") or ""))
        if m:
            said["port"] = int(m.group(1))
    except Exception:
        pass


def page_ensure(wait_s: float = ENSURE_WAIT_S, runner=None) -> str | None:
    """The page's address. When no page answers and Chat Search is installed, starts it hidden (at most once per
    60 s) and waits for it, never longer than `wait_s` in all. None when it is still not running."""
    try:
        deadline = time.monotonic() + wait_s
        addr = page_address(deadline)
        if addr:
            return addr
        cmd = _command()
        if cmd is None:
            return None
        with _PAGE_LOCK:
            now = time.monotonic()
            if _ensure["at"] is not None and now - _ensure["at"] < ENSURE_EVERY_S:
                return None
            _ensure["at"] = now
        said: dict = {}
        th = threading.Thread(target=_start_page, args=(cmd, runner, said), name="relay-chatsearch-page", daemon=True)
        th.start()
        th.join(max(0.0, deadline - time.monotonic() - 1.0))       # a second is kept for the check below
        port = said.get("port")
        if port and 1024 <= port <= 65535:
            left = min(PROBE_S, deadline - time.monotonic())
            if left > 0.05 and _probe(port, left):
                return _base(port)
        return page_address(deadline)
    except Exception:
        return None


def _limit(v) -> int:
    try:
        n = int(v) if not isinstance(v, bool) else LIMIT_DEFAULT
    except (TypeError, ValueError):
        n = LIMIT_DEFAULT
    return max(1, min(LIMIT_MAX, n))


def snippet_marks(text: str) -> tuple[str, list[list[int]]]:
    """The snippet without the two marker bytes, cut at 300 characters, and the [start, end] character ranges of
    the matched words inside it. A word left open at the end ends with the text; an empty one is dropped."""
    out: list[str] = []
    marks: list[list[int]] = []
    start = None
    for ch in text:
        if ch == START_MARK:
            if start is None:
                start = len(out)
        elif ch == END_MARK:
            if start is not None and len(out) > start:
                marks.append([start, len(out)])
            start = None
        else:
            out.append(ch)
    if start is not None and len(out) > start:
        marks.append([start, len(out)])
    snippet = "".join(out)[:SNIPPET_MAX]
    return snippet, [[a, min(b, SNIPPET_MAX)] for a, b in marks if a < SNIPPET_MAX]


def _result(r, addr: str) -> dict | None:
    """One result as the extension gets it. A field that is not a string is dropped (left empty)."""
    if not isinstance(r, dict):
        return None

    def s(k):
        v = r.get(k)
        return v if isinstance(v, str) else ""

    rid, source, url = s("id"), s("source"), s("url")
    snips = r.get("snippets")
    first = snips[0] if isinstance(snips, list) and snips and isinstance(snips[0], str) else ""
    snippet, marks = snippet_marks(first)
    return {"id": rid, "title": s("title"), "source": source, "label": LABELS.get(source, source),
            "when": s("updated_at"), "snippet": snippet, "marks": marks,
            "url": url if url.startswith("https://claude.ai/") else "", "resume_cmd": s("resume_cmd"),
            "page_url": addr + "?chat=" + urllib.parse.quote(rid, safe="") if rid else ""}


def _timed_out(e: Exception) -> bool:
    if isinstance(e, (socket.timeout, TimeoutError)):
        return True
    return isinstance(e, urllib.error.URLError) and isinstance(getattr(e, "reason", None), (socket.timeout, TimeoutError))


def page_search(q, limit=LIMIT_DEFAULT, ensure: bool = True, runner=None) -> dict:
    """GET /memory/search's answer: {"ok": true, "clear_match", "total", "results"} or {"ok": false, "why":
    "not_installed" | "not_running" | "timeout"}. Empty or one-character words: an empty list, no call."""
    try:
        words = q.strip()[:WORDS_MAX] if isinstance(q, str) else ""
        n = _limit(limit)
        if len(words) < 2:
            return {"ok": True, "clear_match": True, "total": 0, "results": []}
        addr = page_ensure(runner=runner) if ensure else page_address()
        if not addr:
            return {"ok": False, "why": "not_running" if installed() else "not_installed"}
        try:
            answer = _get_json(addr + "api/search?" + urllib.parse.urlencode({"q": words, "limit": n}), SEARCH_S)
        except Exception as e:      # only the kind of failure goes on, never the words
            forget()
            return {"ok": False, "why": "timeout" if _timed_out(e) else "not_running"}
        if not isinstance(answer, dict):
            forget()
            return {"ok": False, "why": "not_running"}
        raw = answer.get("results")
        rows = [x for x in (_result(r, addr) for r in (raw if isinstance(raw, list) else [])[:n]) if x]
        total = answer.get("total")
        clear = answer.get("clear_match")
        return {"ok": True, "clear_match": clear if isinstance(clear, bool) else True,
                "total": total if isinstance(total, int) and not isinstance(total, bool) and total >= 0 else len(rows),
                "results": rows}
    except Exception:
        return {"ok": False, "why": "not_running"}


def memory_status() -> dict:
    """GET /memory/status's answer. Never starts the page."""
    try:
        addr = page_address(time.monotonic() + STATUS_S)       # bounded: a slow port never holds the answer
        with _PAGE_LOCK:
            chats = _page["chats"] if addr else 0
        return {"ok": True, "installed": bool(addr) or installed(), "running": bool(addr), "chats": chats,
                "page": addr or _base(PAGE_PORT)}
    except Exception:
        return {"ok": True, "installed": False, "running": False, "chats": 0, "page": _base(PAGE_PORT)}
