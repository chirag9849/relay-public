"""Relay web server: serves the chat page and streams Relay answers to it.

Python standard library only. Listens on 127.0.0.1 only (never on the network).

  python server.py                 start on the host and port in config.json and open the browser
  python server.py --port 8766     use another port
  python server.py --no-browser    do not open the browser

Endpoints:
  GET  /            the chat page (web/index.html)
  GET  /tour        the tour's page (web/tour.html)
  GET  /api/tour    {seen, paused, parts}: seen = when /route last gave a pick (0 = not since the start)
  POST /tour        JSON {on: true|false} -> {on}: the tour inside the message box (rule 274). While on, a /route reply
                    with a grid also carries `tour`, the cards. The extension, the desk helper or the Relay page.
  GET  /api/status  JSON from Relay.status()
  POST /api/chat    JSON {messages, tier, private, think}; answer streamed as Server-Sent Events
  GET  /v1/models   OpenAI-compatible model list (relay-auto, relay-private) for Open WebUI
  POST /v1/chat/completions   OpenAI-compatible chat, streaming (SSE) or not
  GET  /api/learning/import   import Open WebUI thumbs up/down into Relay's learning now
  POST /route      Relay v3: JSON {text, first, current, chat_tokens, attachments} -> the model pick (rules, then
                   Haiku through the API for a first or unsure message): {rec, ask, options, why, router, ...}
  POST /handover   JSON {conversation} -> {text} (a handover note of at most 600 words) or {text: null, reason}
  POST /event      JSON {event, value, task, model, ...} -> {ok: true}; what he chose, for the learning store.
                   A Chat tab dislike (no task id) also sends ago_ms, how long its row was on screen.
  POST /sent       JSON {surface: "code", text, pick, ago_ms} -> {ok: true}; the desk helper: the message box
                   emptied, and this pick ("none" when no pick had appeared) was on the chip. It is linked only to
                   a Code message logged within a few seconds, so a draft he cleared records nothing.
  GET, POST /api/picker -> {picker: "10p", choices: ["10p"], fixed: true}: for older chips; there is one picker and nothing to save.
  GET  /memory/status, /memory/search?q=&limit=   Relay Memory (Chat Search) for the extension's search panel; read-only,
                   also while paused; the words and results are never logged (chatsearch_bridge.py). Only the
                   extension (its Origin) or a local helper sending "X-Relay-Client: deskhelper" (or "extension"),
                   never a request marked Sec-Fetch-Site cross-site / same-site without the extension's Origin.
  Humanize (humanize.py, rule 247: text for ChatGPT, memory only, the ids are never logged):
  POST /humanize/job {text, chat?} -> {id, url, message}; GET /humanize/result?id= -> {state, text, n};
  POST /humanize/close {id}: the desk helper.
  GET  /humanize/job?id= -> {text, chat}; POST /humanize/state {id, state}; POST /humanize/result {id, text}: the extension.
  GET  /api/update -> {installed, newest, whats_new, can_update, page, updating} (update_notice.py): the Relay
       page or the extension, gated as GET /api/pause.
  POST /api/update  install it, as the Relay window's Update button does: the Relay page only.
  POST /load/pre, /load/post   Claude Code's own http hooks around a shell command (pc_load.py, rule 269): always 200, never
       a decision; a heavy command may wait here while the PC is full. GET /load/status -> settings, load, last 7 days.
  POST /api/plan {on}  the switch between the person's Claude plan and the API key (smart_router.plan), written to
        config.local.json: the Relay page, the Relay window and the extension. Off is refused without a saved API key.
  POST /api/signin  opens Claude Code's own sign-in in a window on this PC (plan_calls.Hidden.open_sign_in). Same guards
                    as /api/plan. GET /api/status?account=1 adds the signed-in e-mail, for this PC's page and window only.
  POST /api/startup {on: true}  sets back what starts with the computer (startup_app.py); GET /api/status "startup"
       says what is off. The Relay page only.
  POST /plan/call, /plan/next, /plan/done   smart_router.plan: a question for Relay's hidden Claude Code and its
  reply (plan_calls.py). No Origin, and X-Relay-Client "relay-plan" (call) or "claude-code" (next, done).
  The three v3 endpoints answer only requests from 127.0.0.1 whose Origin is absent (a local helper) or is
  chrome-extension://<config extension.ext_id> (the Brave extension); any other Origin gets 403. CORS headers
  are sent for that one origin only.
"""
from __future__ import annotations

import argparse
import base64
import errno
import hashlib
import hmac
import json
import os
import re
import socket
import socketserver
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import activation
import pause as pause_mod
import picker
import plan_calls
import plan_meter
import tray
import startup_app
import profile_check
import ext_installs
import ext_version
import relay as relay_core
import usage_index

if sys.platform == "darwin":   # python.org Python has no CA bundle: use the one the installer exported (no-op elsewhere)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import macos_ssl
        macos_ssl.ensure_ca()
    except Exception:
        pass


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
picker.TOTAL_S = 4.8             # the chips wait 6 s for /route; the hooks' own process keeps the shorter limit
picker.HAIKU_S = 4.6             # a slow Haiku answer beats the rules' guess; 3.2 cut some off (its slowest took 3.16)
picker.LATE_S = 12.0             # a second reader's answer too late for the chip is kept for its next ask
INDEX_PATH = ROOT / "web" / "index.html"
TOUR_PATH = ROOT / "web" / "tour.html"

MAX_BODY = 2 * 1024 * 1024          # requests larger than this are refused
DRAIN_LIMIT = 16 * 1024 * 1024      # read and discard up to this much of a refused body
DRAIN_SECONDS = 2                    # and wait no longer than this for it, whatever Content-Length says
MAX_MESSAGES = 500
TIERS = ("auto", "local", "cloud", "claude")
ROLES = ("user", "assistant", "system")
LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1"}
DISCONNECT_ERRORS = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)


# Which install is answering: two Windows users share port 8765, and setup must not take the other one's Relay for its own.
# abspath, not resolve(): setup (Get-InstallId, Stop-RelayProcesses) keeps a Windows folder link as written
INSTALL_ID = hashlib.sha256(os.path.dirname(os.path.abspath(__file__)).lower().encode("utf-8")).hexdigest()[:16]

V3_PATHS = {"/route": "_route", "/handover": "_handover", "/event": "_event",
            "/draft": "_draft_post", "/api/pause": "_pause_post", "/api/resume": "_resume_post",
            "/turn_done": "_turn_done", "/chat_turn": "_chat_turn", "/sent": "_sent", "/api/picker": "_picker_get",
            "/profile_check": "_profile_check_post", "/ext_hello": "_ext_hello_post",
            "/free_answer": "_free_answer",       # rule 237: refused while paused (not in PAUSED_OK)
            "/free_brain": "_free_brain",         # rule 238: the free brain's decision; refused while paused too
            "/humanize/job": "_humanize_job_post", "/humanize/state": "_humanize_state",     # rule 247
            "/humanize/result": "_humanize_result_post", "/humanize/close": "_humanize_close",
            "/load/pre": "_load_pre", "/load/post": "_load_post",   # rule 269: the start gate (pc_load.py)
            "/plan/call": "_plan_call", "/plan/next": "_plan_next", "/plan/done": "_plan_done",   # plan_calls.py
            "/api/update": "_update_post", "/tour": "_tour_post", "/api/plan": "_plan_switch", "/api/signin": "_plan_sign_in",
            "/api/startup": "_startup_post"}      # startup_app.py, rule 282
V3_GET_PATHS = {"/api/update": "_update_get",     # the gate of /api/pause: the Relay page or the extension
                "/draft": "_draft_get", "/api/pause": "_pause_get", "/rating_due": "_rating_due",
                "/api/picker": "_picker_get", "/api/profile_text": "_profile_text_get",   # v4: same origin rule as the POSTs
                "/memory/status": "_memory_status", "/memory/search": "_memory_search",   # J22: Relay Memory from the chip
                "/humanize/job": "_humanize_job_get", "/humanize/result": "_humanize_result_get",
                "/load/status": "_load_status"}
MEMORY_MISSING = {"ok": False, "why": "not_installed"}       # no chatsearch_bridge.py here (a friend pack)
# The search words (and Humanize job ids) never reach a log line: everything after "?" up to the request line's " HTTP/" or its closing
# quote is hidden, apostrophes and quotes inside the words included (the J22 review: it stopped at an apostrophe).
_MEMORY_QUERY = re.compile(r"(/(?:memory|humanize)/[A-Za-z_]*)\?.*?(?=\sHTTP/|\"\s|\"$|$)")
# Who may ask /memory/*: the extension (its Origin) or a local helper that says who it is in this header. A website
# cannot send a custom header to another site without a preflight, and the preflight is refused for every Origin
# but the extension's, so a page can no longer start a search or Chat Search's page with a plain GET (an <img>,
# a link or a no-cors fetch). Browsers also mark such requests Sec-Fetch-Site cross-site / same-site: refused too.
MEMORY_CLIENT_HEADER = "X-Relay-Client"
MEMORY_CLIENTS = {"extension", "deskhelper", "code-tab"}   # code-tab: the Code tab mod's Free answer (rule 237)
CROSS_SITE = {"cross-site", "same-site"}
CHAT_TURN_MAX_BODY = 512 * 1024     # one finished Chat tab turn
# While paused these POSTs still get their own quiet answer; every other one is refused (rule 202).
PAUSED_OK = {"/route", "/api/pause", "/api/resume", "/draft", "/sent", "/turn_done", "/chat_turn", "/ext_hello",
             "/load/pre", "/load/post",  # paused: the command runs at once
             "/api/update",             # his own click, as the Relay window's Update button, which pause does not stop
             "/tour",                   # his own click too: the tour can be skipped while paused
             "/plan/done",              # an answer already asked for: the caller is waiting for it
             "/api/startup"}            # his own click too: setting the start back is not Relay working
LOCAL_CONFIG = ROOT / "config.local.json"     # this PC's own settings, over config.json
DRAFT_SECONDS = 120                  # a draft expires after this long (memory only, never written anywhere)
DRAFT_MAX_CHARS = 20000
DEFAULT_INR_PER_USD = 88
EVENT_KEYS = ("event", "value", "task", "model", "effort", "surface", "router")
MAX_EVENT_FILES = 500
ROUTE_CACHE_SECONDS = 300
FRESH_TOPIC_TOKENS = 20_000      # a chat smaller than this (choices.LONG_CHAT) is cheap to switch models in
FAILED_PLAN = ("error:", "learning store unavailable")   # no real pick: never cached or recorded as one
# the reader did not answer (smart_route.LAST reasons): the pick is the rules' own, so the next ask tries again
READER_FAILED = re.compile(r"timeout|network|rate_limit|bad_answer|bad_reply|empty|budget|paused|plan_[a-z_-]+|(?:server|http|auth)_\d+")
CHAT_EVENT_SURFACES = {"extension": "web", "desktop": "desktop"}   # an /event surface -> its /chat_turn surface
SENT_PICKS = ("haiku", "sonnet", "opus", "none")
SENT_BEFORE_S, SENT_WINDOW_S = 2, 15  # a task logged this close to when the box last held the message is that message
SENT_WAIT_S, SENT_POLL_S = 18.0, 0.5  # how long to wait for the Code hook to log it
SENT_MAX_AGE_MS = 120_000
BUDGET_NOTE = "API budget reached, rules only"


def _has_key() -> bool:
    return bool(relay_core.get_key("RELAY_ANTHROPIC_API_KEY"))


def _history(v) -> list:
    """The last exchange the extension sends with a later message, as [{"role", "text"}], oldest first. Anything odd is
    dropped, and [] is a request without it. It lives in the request only: never logged, stored or answered back."""
    from followup import clip
    return [{"role": t["role"], "text": clip(t["text"], 2000)} for t in (v[-4:] if isinstance(v, list) else [])
            if isinstance(t, dict) and t.get("role") in ("user", "assistant")
            and isinstance(t.get("text"), str) and t["text"].strip()]


def _failed(plan: dict) -> bool:
    return str(plan.get("reason") or "").startswith(FAILED_PLAN)


def _unread(plan: dict) -> bool:
    """The reader failed (or the second reader was asked and did not answer in time or could not be paid): not worth keeping."""
    h, v5 = plan.get("haiku"), plan.get("v5")
    chat = str(v5.get("reason") or "") if isinstance(v5, dict) else ""      # a Code follow-up's own readers (followup.py)
    if chat.startswith("second answer") or READER_FAILED.fullmatch(chat):
        return True
    return bool(READER_FAILED.fullmatch(str(plan.get("reason") or ""))) or (isinstance(h, dict) and h.get("opus") not in (None, "ok"))


def _same_message(logged: str, box: str) -> bool:
    """Is the logged message (its first 300 characters) the one that was in the box? The same words at the start
    (the app may add a pasted block or change line breaks). A very short one must match whole."""
    def squash(s):
        return "".join(c for c in str(s or "").lower() if c.isalnum())
    a, b = squash(logged), squash(box[:600])
    if not b:
        return " ".join(str(logged or "").split()) == " ".join(box.split())
    if min(len(a), len(b)) < 12:
        return a == b
    n = min(len(a), len(b), 120)
    return a[:n] == b[:n] or (len(b) >= 30 and b[:60] in a)


def _small_int(v) -> int:
    try:
        return max(0, min(int(v), 10_000_000))
    except (TypeError, ValueError, OverflowError):
        return 0


class BadRequest(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- helpers

def validate_chat(body) -> dict:
    """Check the /api/chat body and return clean arguments for Relay.run()."""
    if not isinstance(body, dict):
        raise BadRequest("the request body must be a JSON object")
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise BadRequest("messages must be a non-empty list")
    if len(messages) > MAX_MESSAGES:
        raise BadRequest(f"too many messages (at most {MAX_MESSAGES})")
    clean = []
    for i, m in enumerate(messages):
        if not isinstance(m, dict):
            raise BadRequest(f"messages[{i}] must be an object")
        role, content = m.get("role"), m.get("content")
        if not isinstance(role, str) or role not in ROLES:
            raise BadRequest(f"messages[{i}].role must be one of: {', '.join(ROLES)}")
        if not isinstance(content, str):
            raise BadRequest(f"messages[{i}].content must be a string")
        clean.append({"role": role, "content": content})
    if not any(m["role"] == "user" and m["content"].strip() for m in clean):
        raise BadRequest("there is no user message with text")

    tier = body.get("tier", "auto")
    if tier is None:
        tier = "auto"
    if not isinstance(tier, str) or tier.lower() not in TIERS:
        raise BadRequest(f"tier must be one of: {', '.join(TIERS)}")
    private = body.get("private", False)
    if private is None:
        private = False
    if not isinstance(private, bool):
        raise BadRequest("private must be true or false")
    think = body.get("think")
    if think is not None and not isinstance(think, bool):
        raise BadRequest("think must be true, false or null")
    system = body.get("system")
    if system is not None and not isinstance(system, str):
        raise BadRequest("system must be a string or null")
    return {"messages": clean, "tier": tier.lower(), "private": private, "think": think,
            "system": system or None}


def csp_for(html: str) -> str:
    """A strict Content-Security-Policy that allows only the page's own inline scripts."""
    hashes = []
    for code in re.findall(r"<script>(.*?)</script>", html, re.S):
        code = code.replace("\r\n", "\n").replace("\r", "\n")
        digest = base64.b64encode(hashlib.sha256(code.encode("utf-8")).digest()).decode("ascii")
        hashes.append(f"'sha256-{digest}'")
    script_src = " ".join(hashes) if hashes else "'none'"
    return ("default-src 'none'; "
            f"script-src {script_src}; "
            "style-src 'unsafe-inline'; img-src data:; connect-src 'self'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def tour_on(data_dir) -> bool:
    """data/tour.json {"on": true}. A missing or broken file is off, so an update never switches the tour on."""
    try:
        return json.loads((Path(data_dir) / "tour.json").read_text(encoding="utf-8-sig"))["on"] is True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def tour_cards(cell: dict, effort: str) -> list:
    """Rule 274: the four cards the box draws one at a time; card 1 has the pick's own two numbers.
    `effort`: what 100 stands for, Opus at the effort the person has set."""
    from choices import LABEL
    pct = int(cell["conf"] * 100 + 0.5)     # rounds as the box's Math.round does
    return [
        {"head": "What the two numbers mean",
         "rows": [[f"{pct}%", f"Relay is {pct}% sure this gives a good answer."],
                  [usage_index.times(cell["idx"]), f"The price. Opus {LABEL[effort].capitalize()} is 1x, so 0.5x costs half."]]},
        {"head": "Choose a box",
         "rows": [["Gold", "Relay's pick for this message."], ["Higher %", "Safer, for work that matters."],
                  ["Lower x", "Cheaper: your usage lasts longer."]]},
        {"head": "Stop has a cover",
         "rows": [["\u2191", "It is there while Claude answers. Slide it up, then press Stop."]]},
        {"head": "Two more buttons",
         "rows": [["Humanize", "Under an answer: rewrites it in your ChatGPT to sound human."], ["Info", "Cost, pause and settings."]]},
    ]


def _host_name(value: str) -> str:
    """'127.0.0.1:8765' -> '127.0.0.1', '[::1]:8765' -> '::1', 'http://localhost:1' -> 'localhost'."""
    if "//" not in value:
        value = "//" + value
    try:
        return (urlsplit(value).hostname or "").lower()
    except ValueError:
        return ""


_LONE_SURROGATE = re.compile("[\ud800-\udfff]")
_SURROGATE_ESCAPE = re.compile(rb"\\u[dD][89a-fA-F]")   # only JSON escapes can carry one in


def well_formed(value):
    """The body with every lone UTF-16 surrogate (a JSON "\\ud83d" with no partner, as when a browser cuts a
    string in the middle of an emoji) replaced by U+FFFD. Python cannot write such a character as UTF-8, so one
    left in would break every answer, log line or file that repeats the text."""
    if isinstance(value, str):
        return _LONE_SURROGATE.sub("\ufffd", value)
    if isinstance(value, list):
        return [well_formed(v) for v in value]
    if isinstance(value, dict):
        return {well_formed(k): well_formed(v) for k, v in value.items()}
    return value


def sse(event: dict) -> bytes:
    return b"data: " + json.dumps(event, ensure_ascii=False, default=str).encode("utf-8") + b"\n\n"


# --------------------------------------------------------------------------- OpenAI-compatible helpers

V1_MODELS = {
    "relay-auto": "Relay Auto: free models first",
    "relay-private": "Relay Private: stays on this PC",
}
TASK_MARKER = "### Task:"          # Open WebUI's own title, tag and follow-up generation prompts
IMPORT_EVERY = 60                  # seconds between automatic feedback imports
_AUTO = object()                   # "load it lazily" marker for the learning object


def _flatten(content) -> str:
    """Message content as plain text (OpenAI allows a list of parts)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content
                       if isinstance(p, dict) and isinstance(p.get("text"), str))
    return ""


def validate_v1(body) -> dict:
    """Check an OpenAI chat request and return {model, stream, messages}."""
    if not isinstance(body, dict):
        raise BadRequest("the request body must be a JSON object")
    model = body.get("model") or "relay-auto"
    if not isinstance(model, str) or model not in V1_MODELS:
        raise BadRequest(f"unknown model {model!r}; use one of: {', '.join(V1_MODELS)}", 404)
    raw = body.get("messages")
    if not isinstance(raw, list) or not raw:
        raise BadRequest("messages must be a non-empty list")
    if len(raw) > MAX_MESSAGES:
        raise BadRequest(f"too many messages (at most {MAX_MESSAGES})")
    messages = []
    for m in raw:
        if not isinstance(m, dict):
            continue
        role = "system" if m.get("role") == "developer" else m.get("role")
        if role in ROLES:
            messages.append({"role": role, "content": _flatten(m.get("content"))})
    if not any(m["role"] == "user" and m["content"].strip() for m in messages):
        raise BadRequest("there is no user message with text")
    return {"model": model, "stream": body.get("stream") is True, "messages": messages}


def is_openwebui_task(messages) -> bool:
    return any(TASK_MARKER in m["content"] for m in messages)


def _italic(text: str, limit: int = 200) -> str:
    text = re.sub(r"\s+", " ", str(text)).replace("*", "").strip()
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def _pretty_model(name: str) -> str:
    base, sep, tag = str(name).partition(":")
    words = [w.capitalize() for w in re.split(r"[-_]+", base) if w]
    return " ".join(words) + (sep + tag if sep else "")


class Narrator:
    """Turns Relay events into pieces of reply text for Open WebUI."""

    def __init__(self, task: bool = False):
        self.task = task
        self.route = None
        self.model = None
        self.header_done = False
        self.body = False      # some reply text was already produced

    def _header(self) -> str:
        """The one line saying who answered; written once, just before the first real output."""
        if self.task or self.header_done or not self.route:
            return ""
        self.header_done = True
        tier = (self.model or self.route).get("tier")
        if tier == "claude":
            who = "Claude hand-off"
        elif self.model and tier == "cloud":
            who = f"cloud ({self.model.get('provider')}/{self.model.get('model')})"
        elif self.model:
            who = f"{tier} ({_pretty_model(self.model.get('model', ''))})"
        else:
            who = str(tier)
        return f"*Relay: {_italic(who, 120)}. Reason: {_italic(self.route.get('reason') or 'n/a')}*\n\n"

    def _lead(self) -> str:
        return "\n\n" if self.body else ""

    def feed(self, ev: dict) -> list[str]:
        t = ev.get("type")
        out: list[str] = []
        if t == "route":
            self.route = ev
        elif t == "model":
            self.model = ev
        elif t == "status" and not self.task and ev.get("message"):
            out = [f"{self._lead()}*{_italic(ev['message'])}*\n\n"]
            self.body = False
        elif t == "text" and isinstance(ev.get("text"), str):
            out = [self._header(), ev["text"]]
            self.body = True
        elif t == "handoff" and not self.task:
            prompt = str(ev.get("prompt", ""))
            fence = "`" * max(3, max((len(r) for r in re.findall(r"`+", prompt)), default=0) + 1)
            url = ev.get("url") or "https://claude.ai/new"
            text = (f"This one needs Claude. Relay prepared a ready prompt: open {url} and paste it.\n\n"
                    f"{fence}\n{prompt}\n{fence}")
            out = [self._header(), self._lead() + text]
            self.body = True
        elif t == "error" and not self.task:
            out = [self._header(), f"{self._lead()}Relay error: {ev.get('message', 'unknown error')}"]
            self.body = True
        elif t == "done":
            out = [self._header()]
        return [x for x in out if x]


# --------------------------------------------------------------------------- request handler

class RelayHandler(BaseHTTPRequestHandler):
    server_version = "Relay/1.0"
    protocol_version = "HTTP/1.0"   # one request per connection, so streams end cleanly
    timeout = 60                    # per socket operation, so a stuck client cannot hold a thread
    _body_read = False              # one request per connection, so one body per handler

    # ---- plumbing

    def log_message(self, format, *args):  # noqa: A002 (name fixed by the base class)
        if getattr(self.server, "verbose", False):
            line = _MEMORY_QUERY.sub(r"\1?(hidden)", format % args)
            sys.stderr.write("[relay] %s %s\n" % (self.address_string(), line))

    def _send_json(self, status: int, obj) -> None:
        self._drain()
        data = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        origin = getattr(self, "_cors_origin", None)
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers()
        self.wfile.write(data)

    def _error(self, status: int, message: str) -> None:
        self._send_json(status, {"error": message})

    def _origin_ok(self) -> bool:
        """Refuse requests from other websites (DNS rebinding or cross-site posts)."""
        host = self.headers.get("Host", "")
        if _host_name(host) not in LOOPBACK_NAMES:
            return False
        origin = self.headers.get("Origin")
        if origin and origin != "null" and _host_name(origin) not in LOOPBACK_NAMES:
            return False
        return True

    def _locked(self) -> bool:
        """The pack copy before activation (activation.py): say how to activate and do nothing else. Paused: no work."""
        message = self.server.activation_gate()
        if not message:
            if (self.command != "POST" or urlsplit(self.path).path in PAUSED_OK
                    or not pause_mod.is_paused(self.server.clock(), self.server.data_dir)):
                return False
            message = pause_mod.PAUSED_TEXT
        if urlsplit(self.path).path in ("/route", "/api/pause"):
            # "paused" keeps both chips quiet; without it the extension would fall back to its own rules
            self._send_json(200, {"paused": True, "activated": False, "error": message})
        else:
            self._error(403, message)
        return True

    def _safely(self, fn) -> None:
        try:
            if not self._origin_ok():
                self._error(403, "requests from other websites are not allowed")
                return
            if self._locked():
                return
            fn()
        except DISCONNECT_ERRORS:
            self.close_connection = True
        except BadRequest as e:
            try:
                self._error(e.status, str(e))
            except DISCONNECT_ERRORS:
                pass

    def _v3_origin(self) -> str | None:
        """The accepted Origin for a v3 request ('' when it has none), or None when it must be refused:
        the peer must be 127.0.0.1, the Host a loopback name, and the Origin absent or exactly the extension's.
        /api/update, /api/plan, /api/signin, /api/startup and /tour also take the Relay page: exactly this server's own address, never another loopback port."""
        peer = (self.client_address or ("",))[0]
        if peer not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            return None
        if _host_name(self.headers.get("Host", "")) not in LOOPBACK_NAMES:
            return None
        origin = self.headers.get("Origin")
        if origin is None:
            return ""
        ext_id = (self.server.get_ext_id() or "").strip()
        if ext_id and origin == f"chrome-extension://{ext_id}":
            return origin
        port = self.server.server_address[1]
        path = urlsplit(self.path).path
        if (path in ("/api/update", "/api/plan", "/api/signin", "/api/startup", "/tour")
                and origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")):
            return origin
        return None

    def _safely_v3(self, fn) -> None:
        try:
            origin = self._v3_origin()
            if origin is None:
                self._cors_origin = None
                self._error(403, "this request is not allowed (only the Relay extension and local helpers)")
                return
            self._cors_origin = origin or None
            if self.command != "OPTIONS" and self._locked():   # a preflight carries nothing
                return
            fn()
        except DISCONNECT_ERRORS:
            self.close_connection = True
        except BadRequest as e:
            try:
                self._error(e.status, str(e))
            except DISCONNECT_ERRORS:
                pass

    def _preflight(self):
        self.send_response(204)
        origin = getattr(self, "_cors_origin", None)
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, " + MEMORY_CLIENT_HEADER)
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Vary", "Origin")
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ---- Relay v3: the model pick, the handover note and the events (extension and local helpers)

    def _route(self):
        body = self._read_json_body()
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            raise BadRequest("text must be a string")
        typed = body["text"][:20000]
        pasted = body.get("pasted") if isinstance(body.get("pasted"), str) else ""
        files = []
        for f in (body.get("files") if isinstance(body.get("files"), list) else [])[:50]:
            if isinstance(f, dict):
                name = str(f.get("name") or "")
                name = name if len(name) <= 120 else name[:100] + "..." + name[-17:]   # keep the extension
                files.append({"name": name, "kind": str(f.get("kind") or "")[:10],
                              "bytes": _small_int(f.get("bytes"))})
        # v4.1 (rule 72): a pasted block is part of what he asks, so the pick reads it too (the privacy check
        # runs on all of it); the cost counts it once, through pasted_chars.
        from followup import NEW_SCREEN_TOKENS
        surface, chat_tokens = str(body.get("surface") or "extension")[:20], _small_int(body.get("chat_tokens"))
        # The desk helper never marks a Code chat as new. Almost no text on screen is a new one, with no chat to read,
        # so it is routed as a first message (0 is a screen it could not read).
        first = body.get("first") is True or (surface == "code" and 0 < chat_tokens < NEW_SCREEN_TOKENS)
        # A chat page is /chat/<id> from its first reply on, so a new question typed there is "not first" and used to
        # continue on the chat's model (Opus left on: "Suggest some trip ideas for Goa" got Opus High). In a small chat
        # (re-reading it costs next to nothing) a self-contained question is routed like a first message.
        # The extension sends 0 until it has read the chat; counting that as small keeps the instant answer from saying Opus.
        if not first and surface != "code" and (0 if surface == "extension" else 1) <= chat_tokens < FRESH_TOPIC_TOKENS:
            try:
                import learning
                first = learning.stands_alone(typed)
            except Exception:
                pass
        elif first and surface != "code" and chat_tokens < FRESH_TOPIC_TOKENS:
            chat_tokens = 0     # a new chat: the desk helper counts the greeting, the extension sends 0
        pick_text = (typed + ("\n\n" + pasted[:8000] if pasted.strip() else ""))[:20000]
        req = {"text": pick_text, "typed": typed, "first": first,
               "pasted_chars": _small_int(body.get("pasted_chars")) or len(pasted), "files": files,
               "current": body.get("current") if body.get("current") in ("haiku", "sonnet", "opus", "fable") else None,
               "chat_tokens": chat_tokens, "attachments": _small_int(body.get("attachments")),
               "log": body.get("log") is True, "session": str(body.get("session") or "")[:80] or None,
               "surface": surface,
               # v6: the effort he has set (the usage index baseline) and "fast" (rules and v5 offline only, no API call)
               "effort": body.get("effort") if body.get("effort") in usage_index.EFFORTS else None,
               "fast": body.get("fast") is True, "history": _history(body.get("history"))}
        # Join 5.2: the extension names the chat (a 64-character hash of its id, the same one /chat_turn carries), so
        # fable_pick can find this chat's own last reply. Anything else is dropped; the desk helper sends none.
        if isinstance(body.get("chat"), str) and re.fullmatch(r"[0-9a-f]{64}", body["chat"]):
            req["chat"] = body["chat"]
        sent_before = self.server.sent_seq
        # a pasted block whose whole text is here is read, so it is no file the readers cannot see
        readable = 1 if pasted.strip() and len(pasted) >= req["pasted_chars"] and req["attachments"] else 0
        with picker.unseen(req["attachments"] - readable):
            plan = self.server.route_plan(req)
        if not plan.get("paused"):
            self.server.last_route = self.server.clock()
        try:
            import judge          # the pick he was shown (a hash of the typed text), so the judge can check it later
            import chat_capture
            cell = next((c for c in plan.get("grid") or [] if c.get("rec")), None)
            top = cell["model"] if cell else plan.get("rec")
            top_effort = (cell or {}).get("effort") or ((plan.get("options") or {}).get(top) or {}).get("effort")
            # A Fable suggestion on the chip (rule 221) is written too, or the sent message finds no shown row and its
            # pick is recorded as never seen. The row keeps the router's own Opus pick, which Fable was shown in place
            # of, and says Fable in a field of its own: the three-model figures read the row as with the switch off.
            fable_effort = None
            fb = plan.get("fable")
            if (top == "fable" and isinstance(fb, dict)
                    and (self.server._v3_config().get("router_v5") or {}).get("fable_pick") is True):
                fable_effort = top_effort or fb.get("effort")
                top = "opus"                     # fable_pick.apply only ever moves the pick from an Opus cell
                top_effort = fb.get("opus_effort") or ((plan.get("options") or {}).get("opus") or {}).get("effort")
            # the note names the picker only when it answered; "7p" is Haiku on the long prompt (smart_route.classify_ex)
            h = plan.get("haiku")
            label = (h.get("picker") if h.get("picker") in picker.KINDS else "7p") if isinstance(h, dict) else None
            # the whole text, as the hooks and the judge hash it; not when he sent it while this was worked out
            if not _failed(plan) and self.server.sent_keys.get(judge.prompt_key(body["text"]), 0) <= sent_before:
                judge.note_shown(self.server.data_dir, body["text"], top, req["surface"], self.server.clock(),
                                 picker=label, first=req["first"], pasted_chars=req["pasted_chars"],
                                 effort=top_effort, fable=fable_effort)
                chat_capture.note_read(judge.prompt_key(body["text"]), (plan.get("v5") or {}).get("read"))
        except Exception:
            pass
        if not plan.get("paused") and not _failed(plan):
            try:                  # rule 237: may this draft get a free answer? (no field while the switch is off)
                # the whole draft, not the pick's first 20,000 characters: a free answer on a cut text would be wrong
                offer = self.server.free_offer(req, body["text"], pasted, plan)
                if offer is not None:
                    plan["free_answer"] = offer
            except Exception:
                pass
            self.server.free_brain_note(req, body["text"], pasted, plan)   # rule 238: counts only, never raises
        cell = next((c for c in plan.get("grid") or [] if c.get("rec")), None)
        if cell and "idx" in cell and tour_on(self.server.data_dir):     # no idx: card 1 would have no number
            plan["tour"] = tour_cards(cell, usage_index.base_effort(req))
        self._send_json(200, plan)

    def _free_brain(self):
        """Rule 238: the free brain's one decision for a draft, for the desk helper and the Code tab chip.
        {text, pasted, pasted_chars, attachments, surface: chat | desktop_chat | code, files, prior_turns} -> the decision {verdict, kind, reason,
        pieces, context_needed, private} plus offer (a free answer may be offered now) and enabled. The extension or
        the desk helper only (the /memory rule); refused while paused. Counts only are kept, never the text."""
        if not self._memory_caller_ok():
            return
        body = self._read_json_body()
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            raise BadRequest("send {text, surface, files, prior_turns}")
        self._send_json(200, self.server.free_brain_decide(body))

    def _free_answer(self):
        """Rule 237: a free cloud model answers the draft on his click. The extension or the desk helper only (the
        /memory rule); refused while paused (_locked). Nothing is sent to Claude, typed into the box or logged as
        text. op "answer": {text, pasted, first, chat_tokens, attachments, current, surface};
        op "verdict": {id, verdict: "copied" | "not_good"}."""
        if not self._memory_caller_ok():
            return
        body = self._read_json_body()
        if not isinstance(body, dict) or body.get("op") not in ("answer", "verdict"):
            raise BadRequest('send {op: "answer", text} or {op: "verdict", id, verdict}')
        fa = self.server.free_answerer()
        if body["op"] == "verdict":
            self._send_json(200, fa.verdict(body.get("id"), body.get("verdict")))
            return
        if not isinstance(body.get("text"), str):
            raise BadRequest("text must be a string")
        self._send_json(200, fa.answer(body))

    def _sent(self):
        """The desk helper: he sent a Code tab message, and this pick was on the chip. Nothing is printed or logged."""
        body = self._read_json_body()
        ago = body.get("ago_ms") if isinstance(body, dict) else None
        if (not isinstance(body, dict) or body.get("surface") != "code" or not isinstance(body.get("text"), str)
                or not body["text"].strip() or body.get("pick") not in SENT_PICKS
                or type(ago) is not int or not 0 <= ago <= SENT_MAX_AGE_MS):
            raise BadRequest('send {surface: "code", text, pick: a model or "none", ago_ms: 0 to 120000}')
        srv = self.server
        if not pause_mod.is_paused(srv.clock(), srv.data_dir):
            args = (body["text"], None if body["pick"] == "none" else body["pick"], srv.clock() - ago / 1000.0)
            if srv.sent_inline:
                srv.link_sent(*args)
            else:                       # the hook may log the message a moment after the box empties
                threading.Thread(target=srv.link_sent, args=args, daemon=True).start()
        self._send_json(200, {"ok": True})

    def _chat_turn(self):
        """A finished claude.ai or desktop Chat tab turn, logged on this PC with no text (chat_capture.py).
        Nothing from the body is ever printed or logged here."""
        body = self._read_json_body(CHAT_TURN_MAX_BODY)
        try:
            import chat_capture
        except ImportError:
            self._send_json(200, {"ok": True, "stored": False, "why": "chat capture is not installed"})
            return
        try:
            out = chat_capture.handle(body, self.server.data_dir, self.server._v3_config(), now=self.server.clock())
        except ValueError as e:
            raise BadRequest(str(e))
        except Exception:           # no traceback: its message could quote the chat
            self._error(500, "this turn could not be recorded")
            return
        self._send_json(200, out)

    def _handover(self):
        body = self._read_json_body()
        if (not isinstance(body, dict) or not isinstance(body.get("conversation"), str)
                or not body["conversation"].strip()):
            raise BadRequest("conversation must be a non-empty string")
        text, reason = self.server.make_handover(body["conversation"])
        out = {"text": text}
        if text is None:
            out["reason"] = reason or "unavailable"
        self._send_json(200, out)

    def _event(self):
        body = self._read_json_body()
        if not isinstance(body, dict):
            raise BadRequest("the body must be a JSON object")
        self.server.save_event(body)
        self._send_json(200, {"ok": True})

    # ---- Relay v4: pause, resume and the draft the chips send to Second Brain

    def _pause_get(self):
        self._send_json(200, {**pause_mod.state(self.server.clock(), self.server.data_dir), "install": INSTALL_ID})

    def _picker_get(self):
        self._send_json(200, {"picker": picker.KIND, "choices": [picker.KIND], "fixed": True})

    def _plan_switch(self):
        body = self._read_json_body()
        if not isinstance(body, dict) or not isinstance(body.get("on"), bool):
            raise BadRequest("send {on: true or false}")
        if not body["on"] and not _has_key():
            raise BadRequest("No API key is saved on this PC, so Relay stays on your plan.", 409)
        try:        # a file that cannot be read is left as it is, never written over
            local = json.loads(LOCAL_CONFIG.read_text(encoding="utf-8-sig")) if LOCAL_CONFIG.exists() else {}
            local.setdefault("smart_router", {})["plan"] = body["on"]
            tmp = LOCAL_CONFIG.with_name(f"{LOCAL_CONFIG.name}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(local, indent=2), encoding="utf-8")
            os.replace(tmp, LOCAL_CONFIG)
        except (OSError, ValueError, TypeError, AttributeError):
            raise BadRequest("could not save the switch", 500)
        self._send_json(200, {"on": body["on"]})

    def _plan_sign_in(self):
        self._read_json_body()
        hidden = self.server.plan_hidden
        if not hidden:
            raise BadRequest("not available here", 404)
        try:
            opened = hidden.open_sign_in()
        except OSError:
            raise BadRequest("could not open the sign-in window", 500)
        if not opened:
            raise BadRequest(plan_calls.WORDS["not_found"], 409)
        self._send_json(200, {"ok": True})

    # ---- is Relay's text in his Claude profile? (profile_check.py, 2 Dec 2026)

    def _profile_text_get(self):
        self._send_json(200, {"text": profile_check.expected()})

    def _profile_check_post(self):
        body = self._read_json_body()
        try:
            row = profile_check.record(body.get("state") if isinstance(body, dict) else None,
                                       self.server.data_dir, self.server.clock())
        except ValueError as e:
            raise BadRequest(str(e))
        except OSError:
            raise BadRequest("could not save the profile check", 500)
        self._send_json(200, {"ok": True, "state": row["state"]})

    # ---- which extension version runs (ext_version.py, 4 Dec 2026): updater.py reads it after an update

    def _ext_hello_post(self):
        body = self._read_json_body()
        try:
            row = ext_version.record(body.get("version") if isinstance(body, dict) else None,
                                     self.server.data_dir, self.server.clock())
        except ValueError as e:
            raise BadRequest(str(e))
        except OSError:
            raise BadRequest("could not save the extension version", 500)
        try:     # which browser and install said it (13 Dec 2026): never fails the hello
            ext_installs.record(body, self.server.data_dir, self.server.clock())
        except Exception:      # noqa: BLE001
            pass
        self._send_json(200, {"ok": True, "version": row["version"]})

    def _pause_post(self):
        body = self._read_json_body()
        if not isinstance(body, dict):
            raise BadRequest("the body must be a JSON object")
        try:
            st = pause_mod.set_paused(body.get("minutes"), self.server.clock(), self.server.data_dir)
        except ValueError as e:
            raise BadRequest(str(e))
        except OSError:
            raise BadRequest("could not save the pause", 500)
        self.server.clear_draft()
        self._send_json(200, st)

    def _resume_post(self):
        self._send_json(200, pause_mod.resume(self.server.data_dir))

    def _draft_post(self):
        body = self._read_json_body()
        if not isinstance(body, dict) or not isinstance(body.get("text"), str) or not body["text"].strip():
            raise BadRequest("text must be a non-empty string")
        if pause_mod.is_paused(self.server.clock(), self.server.data_dir):
            self.server.clear_draft()
            self._send_json(200, {"ok": False, "paused": True})   # refused: nothing is stored
            return
        self.server.set_draft({
            "text": body["text"][:DRAFT_MAX_CHARS],
            "surface": str(body.get("surface") or "")[:20],
            "model": body.get("model") if body.get("model") in ("haiku", "sonnet", "opus") else None,
            "effort": str(body.get("effort") or "")[:12] or None,
            "chat_tokens": _small_int(body.get("chat_tokens"))})
        self._send_json(200, {"ok": True})

    def _draft_get(self):
        self._send_json(200, self.server.get_draft())

    # ---- Relay v4 phase 2: a Code tab reply finished

    def _turn_done(self):
        body = self._read_json_body()
        if not isinstance(body, dict):
            raise BadRequest("the body must be a JSON object")
        if pause_mod.is_paused(self.server.clock(), self.server.data_dir):
            self._send_json(200, {"due": False, "paused": True})
            return
        cfg = self.server._v3_config()
        if (cfg.get("router_v5") or {}).get("fable_pick") is True and isinstance(body.get("session"), str):
            import fable_pick      # the chat's last reply, for the stuck-on-Opus check (rule 221)
            fable_pick.note_turn(self.server.data_dir, "code:" + body["session"][:80], body.get("model"),
                                 body.get("effort"), body.get("task"), surface="code", now=self.server.clock())
        self._send_json(200, {"due": False})

    def _rating_due(self):       # nothing is ever due; older extensions may still ask
        self._send_json(200, {"due": False})

    # ---- Relay Memory (Chat Search) from the chip, J22. Read-only, so it also answers while Relay is paused (rule 202
    # stops Relay's own work, not his own search). The words and the results are never logged, stored or kept.

    def _memory_caller_ok(self) -> bool:
        """After _v3_origin (peer, Host and an Origin that is absent or the extension's): the extension's own Origin
        passes; with no Origin the request must name a known client in X-Relay-Client and must not be a browser's
        cross-site request (Sec-Fetch-Site). Otherwise 403, and nothing is searched or started."""
        origin = self.headers.get("Origin")
        ext_id = (self.server.get_ext_id() or "").strip()
        if origin is not None and ext_id and origin == f"chrome-extension://{ext_id}":
            return True
        client = (self.headers.get(MEMORY_CLIENT_HEADER) or "").strip().lower()
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if origin is None and client in MEMORY_CLIENTS and site not in CROSS_SITE:
            return True
        self._error(403, "this request is not allowed (only the Relay extension and the desk helper)")
        return False

    def _memory_status(self):
        b = _memory_bridge()
        if not self._memory_caller_ok():
            return
        self._send_json(200, b.memory_status() if b else dict(MEMORY_MISSING))

    def _memory_search(self):
        if not self._memory_caller_ok():
            return
        b = _memory_bridge()
        if not b:
            self._send_json(200, dict(MEMORY_MISSING))
            return
        qs = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        q, limit = (qs.get("q") or [""])[0], (qs.get("limit") or [""])[0]
        self._send_json(200, b.page_search(q, limit if limit else b.LIMIT_DEFAULT))

    # ---- Humanize (rule 247): the text goes to ChatGPT in a browser tab. Jobs live in memory only (humanize.py).

    def _caller_ok(self, *allowed) -> bool:
        """After _v3_origin, so an Origin here is the extension's or this server's own page. With no Origin: a local
        helper naming itself in X-Relay-Client. Otherwise 403."""
        origin = self.headers.get("Origin")
        ext_id = (self.server.get_ext_id() or "").strip()
        client = (self.headers.get(MEMORY_CLIENT_HEADER) or "").strip().lower()
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if origin is not None:
            caller = "extension" if ext_id and origin == f"chrome-extension://{ext_id}" else "page"
        elif site not in CROSS_SITE and client in ("extension", "deskhelper"):
            caller = client
        else:
            caller = ""
        if caller in allowed:
            return True
        self._error(403, "this request is not allowed")
        return False

    def _humanize_body(self, limit=None) -> dict:
        """The JSON body; with `limit`, its "text" must be a non-empty string of at most that many characters."""
        import humanize
        body = self._read_json_body()
        if not isinstance(body, dict):
            raise BadRequest("the body must be a JSON object")
        if limit:
            status = humanize.size_problem(body.get("text"), limit)
            if status:
                raise BadRequest(f"the text must be 1 to {limit:,} characters", status)
        return body

    def _query_id(self) -> str:
        return (parse_qs(urlsplit(self.path).query).get("id") or [""])[0]

    def _humanize_job_post(self):
        if not self._caller_ok("deskhelper"):
            return
        import humanize
        body = self._humanize_body(humanize.MAX_CHARS)
        text = humanize.clean(body["text"])
        try:
            message = humanize.message(text)
        except OSError:
            self._error(500, "the Humanize request file is missing; update or reinstall Relay")
            return
        job_id = self.server.humanize_jobs().add(text, str(body.get("chat") or "")[:80])
        self._send_json(200, {"id": job_id, "url": f"https://chatgpt.com/?model=instant#relay-humanize={job_id}",
                              "message": message})

    def _humanize_job_get(self):
        if not self._caller_ok("extension"):
            return
        todo = self.server.humanize_jobs().todo(self._query_id())
        if todo is None:
            self._error(404, "this request has expired or was already sent")
        else:
            self._send_json(200, todo)

    def _humanize_state(self):
        if not self._caller_ok("extension"):
            return
        import humanize
        body = self._humanize_body()
        if body.get("state") not in humanize.STATES:
            raise BadRequest(f"state must be one of: {', '.join(humanize.STATES)}")
        self._humanize_done(self.server.humanize_jobs().set_state(body.get("id"), body["state"]))

    def _humanize_close(self):
        if self._caller_ok("deskhelper"):
            self._humanize_done(self.server.humanize_jobs().close(self._humanize_body().get("id")))

    def _humanize_result_post(self):
        if not self._caller_ok("extension"):
            return
        import humanize
        body = self._humanize_body(humanize.MAX_RESULT_CHARS)
        self._humanize_done(self.server.humanize_jobs().set_result(body.get("id"), body["text"]))

    def _humanize_done(self, found: bool):
        if found:
            self._send_json(200, {"ok": True})
        else:
            self._error(404, "this request has expired")

    def _humanize_result_get(self):
        if not self._caller_ok("deskhelper"):
            return
        got = self.server.humanize_jobs().result(self._query_id())
        if got is None:
            self._error(404, "this request has expired")
        else:
            self._send_json(200, got)

    # ---- a new version (update_notice.py): the strip on the Relay page and the extension's line

    def _update_get(self):
        self._send_json(200, self.server.update_info())

    def _update_post(self):
        if not self._caller_ok("page"):
            return
        if self.server.start_update():
            self._send_json(200, {"ok": True})
        else:
            self._error(409, "there is nothing to update from here")

    # ---- the start gate (pc_load.py, rule 269): Claude Code's http hooks ask before and after a shell command. Every
    # answer is 200 with {} or a note, never a decision, so a command is never blocked and his permission rules stand.

    def _only(self, name: str, who: str) -> bool:
        """For local code alone: it names itself in X-Relay-Client and sends no Origin. Otherwise 403."""
        client = (self.headers.get(MEMORY_CLIENT_HEADER) or "").strip().lower()
        if (client == name and self.headers.get("Origin") is None
                and not (self.path.startswith("/plan/") and self.headers.get("Sec-Fetch-Site") is not None)):
            return True
        self._error(403, f"this request is not allowed (only {who})")
        return False

    def _load_call(self, what: str):
        if not self._only("claude-code", "Claude Code's own hooks"):
            return
        body = self._read_json_body(DRAIN_LIMIT)     # the "after" call carries the command's whole output
        answer = {}
        try:
            if isinstance(body, dict) and not pause_mod.is_paused(self.server.clock(), self.server.data_dir):
                answer = getattr(self.server.load_gate(), what)(body)
        except Exception:
            answer = {}                 # a fault here must never hold a command back
        self._send_json(200, answer)

    def _load_pre(self):
        self._load_call("pre")

    def _load_post(self):
        self._load_call("post")

    def _load_status(self):
        try:
            self._send_json(200, self.server.load_gate().status())
        except ImportError:             # a copy without pc_load.py (a friend pack)
            self._send_json(200, {"settings": {"mode": "off"}, "why": "not_installed"})

    # ---- smart_router.plan (plan_calls.py): Relay queues a question, its hidden Claude Code takes it and sends the reply

    def _plan_call(self):
        if not self._only("relay-plan", "Relay's own code"):
            return
        body = self._read_json_body(plan_calls.MAX_CALL_BODY)
        ask, wait = (body.get("body"), body.get("timeout")) if isinstance(body, dict) else (None, None)
        why = plan_calls.problem(ask)
        if why or type(wait) not in (int, float) or not wait > 0:
            raise BadRequest(why or "timeout must be a number of seconds")
        status, got = self.server.plan_queue.call(ask, max(0.05, min(wait, plan_calls.MAX_WAIT_S) - plan_calls.ANSWER_S),
                                                  lambda: plan_calls.alive(self.connection))
        if status == "none":
            self._error(503, "plan_not_ready")
        elif status == "timeout":
            self._error(504, "timeout")
        elif "reason" in got:
            self._error(502, got["reason"])
        else:     # as the Messages API answers, so smart_route reads both the same way
            self._send_json(200, {"content": [{"type": "text", "text": got["text"]}], "model": got["model"],
                                  "usage": got["usage"], "stop_reason": "end_turn"})

    def _plan_plugin(self) -> bool:
        """The hidden Claude Code this server started, and no other program: it sends its start's secret."""
        if not self._only("claude-code", "Relay's Claude Code plugin"):
            return False
        key = getattr(self.server.plan_hidden, "key", "")
        if key and hmac.compare_digest((self.headers.get("X-Relay-Key") or "").encode("utf-8"), key.encode("utf-8")):
            return True
        self._error(403, "this request is not allowed (only Relay's Claude Code plugin)")
        return False

    def _plan_next(self):
        if not self._plan_plugin():
            return
        self._read_json_body()      # unread, it would hide a closed connection from plan_calls.alive
        job = self.server.plan_queue.next(plan_calls.POLL_S, lambda: plan_calls.alive(self.connection))
        self._send_json(200, job or {})

    def _plan_done(self):
        if not self._plan_plugin():
            return
        body = self._read_json_body(plan_calls.MAX_BODY)
        if not isinstance(body, dict):
            raise BadRequest("the body must be a JSON object")
        if isinstance(body.get("text"), str):
            result = {"text": body["text"], "usage": body.get("usage"), "model": body.get("model")}
        else:      # a short code, never a message
            result = {"reason": "plan_" + (re.sub(r"[^a-z_-]", "", str(body.get("reason") or ""))[:40] or "failed")}
        if type(body.get("until")) in (int, float):      # milliseconds: the plan is full until then
            self.server.plan_queue.hold(body["until"] / 1000, body.get("free") is True)
        if body.get("noPlan") is True:
            self.server.plan_queue.no_plan = True
        if self.server.plan_queue.done(body.get("id"), result):
            self._send_json(200, {"ok": True})
        else:
            self._error(404, "this request has expired")

    # ---- routes

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/", "/index.html"):
            self._safely(lambda: self._page(self.server.index_path))
        elif path == "/tour":
            self._safely(lambda: self._page(TOUR_PATH))
        elif path == "/api/tour":
            self._safely(self._tour_state)
        elif path == "/api/status":
            self._safely(self._status)
        elif path == "/v1/models":
            self._safely(self._v1_models)
        elif path == "/api/learning/import":
            self._safely(self._learning_import)
        elif path in V3_GET_PATHS:
            self._safely_v3(getattr(self, V3_GET_PATHS[path]))
        elif path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
        else:
            self._safely(lambda: self._error(404, "not found"))

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/api/chat":
            self._safely(self._chat)
        elif path == "/v1/chat/completions":
            self._safely(self._v1_chat)
        elif path in V3_PATHS:
            self._safely_v3(getattr(self, V3_PATHS[path]))
        else:
            self._safely(lambda: self._error(404, "not found"))

    def do_PUT(self):
        self._safely(lambda: self._error(405, "method not allowed"))

    do_DELETE = do_PATCH = do_PUT

    def do_OPTIONS(self):
        """CORS preflight: only for the v3 endpoints and only for the extension's origin."""
        if urlsplit(self.path).path in V3_PATHS or urlsplit(self.path).path in V3_GET_PATHS:
            self._safely_v3(self._preflight)
        else:
            self._safely(lambda: self._error(405, "method not allowed"))

    def _page(self, file):
        try:
            html = Path(file).read_text(encoding="utf-8")
        except OSError as e:
            self._error(500, f"cannot read the page file: {e}")
            return
        data = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", csp_for(html))
        self.end_headers()
        self.wfile.write(data)

    def _tour_state(self):
        try:
            parts = json.loads((Path(self.server.data_dir) / "parts.json").read_text(encoding="utf-8-sig"))["parts"]
        except (OSError, ValueError, KeyError, TypeError):
            parts = None                 # an install without the file has every part
        self._send_json(200, {"seen": self.server.last_route, "parts": parts if isinstance(parts, dict) else None,
                              "paused": pause_mod.is_paused(self.server.clock(), self.server.data_dir)})

    def _tour_post(self):
        body = self._read_json_body()
        if not isinstance(body, dict) or not isinstance(body.get("on"), bool):
            raise BadRequest("send {on: true or false}")
        try:
            ext_installs._atomic(Path(self.server.data_dir) / "tour.json", {"on": body["on"]})
        except OSError:
            raise BadRequest("could not save the tour", 500)
        self._send_json(200, {"on": body["on"]})

    def _status(self):
        try:
            data = self.server.relay.status()
        except Exception as e:  # report, do not crash the server
            self._error(500, f"status failed: {type(e).__name__}: {e}")
            return
        if isinstance(data, dict):
            has_key = _has_key()
            data["plan"] = _plan_status(self.server, self.server.data_dir, _stopped(self.server.data_dir), has_key)
            data["plan"]["has_key"] = has_key        # yes or no only: the API key button shows only where one is saved
            # the e-mail: asked for by the page and the window of this PC (the switch's guard), never by the extension
            if (data["plan"]["on"] and self.server.plan_hidden and "account" in parse_qs(urlsplit(self.path).query)
                    and self._v3_origin() == ""
                    and (self.headers.get("Sec-Fetch-Site") or "").strip().lower() not in CROSS_SITE):
                data["plan"]["email"] = self.server.plan_hidden.email()
            data["plan_use"] = plan_meter.summary(self.server._v3_config())
            if self.server.startup:
                data["startup"] = self.server.startup.get()      # None until the first read is in
        self._send_json(200, data)

    def _startup_post(self):
        body = self._read_json_body()
        if not isinstance(body, dict) or body.get("on") is not True:
            raise BadRequest("send {on: true}")
        watch = self.server.startup
        if not watch:
            raise BadRequest("not available here", 404)
        got = startup_app.turn_on(asked=True, data=Path(self.server.data_dir))
        watch.refresh()
        self._send_json(200, got)

    # ---- OpenAI-compatible API (Open WebUI talks to this; any Authorization header is ignored)

    def _v1_error(self, status: int, message: str) -> None:
        kind = "not_found_error" if status == 404 else "invalid_request_error"
        self._send_json(status, {"error": {"message": message, "type": kind}})

    def _v1_models(self):
        self.server.maybe_import_feedback()
        data = [{"id": mid, "object": "model", "created": 0, "owned_by": "relay", "name": name}
                for mid, name in V1_MODELS.items()]
        self._send_json(200, {"object": "list", "data": data})

    def _learning_import(self):
        try:
            n = self.server.run_feedback_import()
        except Exception as e:
            self._error(500, f"import failed: {type(e).__name__}: {e}")
            return
        self._send_json(200, {"imported": n})

    def _v1_chat(self):
        try:
            req = validate_v1(self._read_json_body())
        except BadRequest as e:
            self._v1_error(e.status, str(e))
            return
        srv = self.server
        srv.maybe_import_feedback()
        messages, model_id = req["messages"], req["model"]
        private = model_id == "relay-private"
        task = is_openwebui_task(messages)
        prompt = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")

        run_kw = {"tier": "auto", "private": private}
        skip = False
        if task:
            # Open WebUI's own title/tag/follow-up prompts: never wake the graphics card for them.
            local_up = bool(getattr(srv.relay, "ollama_running", lambda: False)())
            has_cloud = bool(getattr(srv.relay, "cloud_candidates", lambda: [])())
            if local_up:
                run_kw["tier"] = "local"
            elif has_cloud and not private:
                run_kw["tier"] = "cloud"
            else:
                skip = True
        elif private:
            run_kw["tier"] = "local"
        source = "openwebui-task" if task else "openwebui"

        narrator = Narrator(task=task)
        pieces: list[str] = []
        completion_id = "chatcmpl-relay-" + uuid.uuid4().hex[:16]
        created = int(time.time())

        def chunk(delta, finish=None):
            return {"id": completion_id, "object": "chat.completion.chunk", "created": created, "model": model_id,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}

        streaming = req["stream"]
        if streaming:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.close_connection = True
            self.wfile.write(sse(chunk({"role": "assistant", "content": ""})))
            self.wfile.flush()

        def emit(texts):
            for t in texts:
                pieces.append(t)
                if streaming:
                    self.wfile.write(sse(chunk({"content": t})))
                    self.wfile.flush()

        events = None
        done_ev = {}
        finished = False
        try:
            if not skip:
                try:
                    events = iter(self._start_run(messages, run_kw, source))
                    for ev in events:
                        if not isinstance(ev, dict):
                            continue
                        if ev.get("type") == "done":
                            done_ev = ev
                        emit(narrator.feed(ev))
                except DISCONNECT_ERRORS:
                    raise
                except Exception as e:  # a bug in Relay: tell the chat, keep the server alive
                    emit(narrator.feed({"type": "error",
                                        "message": f"Relay hit an internal error: {type(e).__name__}: {e}"}))
            finished = True
        finally:
            close = getattr(events, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:
                    pass
            # a browser that went away mid-answer must not lose the task: the model has already answered
            if not task and (finished or narrator.model):
                srv.log_openwebui_task(prompt, "".join(pieces), narrator, done_ev, private)

        answer = "".join(pieces)
        if streaming:
            self.wfile.write(sse(chunk({}, "stop")))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        else:
            self._send_json(200, {
                "id": completion_id, "object": "chat.completion", "created": created, "model": model_id,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": answer},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}})

    def _start_run(self, messages, run_kw, source):
        """Relay.run(..., source=...) when this Relay knows `source`; plain run() on an older Relay."""
        run = self.server.relay.run
        try:
            return run(messages, source=source, **run_kw)
        except TypeError:
            return run(messages, **run_kw)

    def _read_json_body(self, limit: int = MAX_BODY):
        if self.headers.get("Transfer-Encoding"):
            raise BadRequest("send the body with a Content-Length header", 411)
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            raise BadRequest("a Content-Length header is required", 411)
        try:
            length = int(raw_len)
        except ValueError:
            raise BadRequest("bad Content-Length header")
        if length < 0:
            raise BadRequest("bad Content-Length header")
        if length > limit:
            raise BadRequest(f"the request is too large (limit {limit // 1024} KB)", 413)
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        self._body_read = True
        data = self.rfile.read(length) if length else b""
        if ctype != "application/json":
            raise BadRequest("Content-Type must be application/json", 415)
        try:
            body = json.loads(data.decode("utf-8"))
            return well_formed(body) if _SURROGATE_ESCAPE.search(data) else body
        except (ValueError, RecursionError) as e:      # ValueError: bad UTF-8, bad JSON, or a number with too many digits
            raise BadRequest(f"the body is not valid JSON: {e}")

    def _drain(self) -> None:
        """Before an answer, read and throw away a body nobody read: closing with it unread (or still on its way)
        makes Windows reset the connection and the client loses the answer (WinError 10053)."""
        if self._body_read:
            return
        self._body_read = True
        raw = self.headers.get("Content-Length") or ""
        left = int(raw) if raw.isdecimal() and len(raw) < 20 else 0
        if not 0 < left <= DRAIN_LIMIT:
            return
        self.close_connection = True
        end = time.monotonic() + DRAIN_SECONDS
        try:
            while left > 0 and (wait := end - time.monotonic()) > 0:
                self.connection.settimeout(wait)
                chunk = self.rfile.read1(min(65536, left))
                if not chunk:
                    break
                left -= len(chunk)
        except OSError:
            pass                    # too slow or gone: answer anyway
        self.connection.settimeout(self.timeout)

    def _chat(self):
        args = validate_chat(self._read_json_body())
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.close_connection = True
        self.wfile.write(b": relay stream\n\n")
        self.wfile.flush()

        events = None
        saw_done = False
        try:
            try:
                events = iter(self.server.relay.run(args["messages"], tier=args["tier"], private=args["private"],
                                                    think=args["think"], system=args["system"]))
                for ev in events:
                    if not isinstance(ev, dict):
                        continue
                    if ev.get("type") == "done":
                        saw_done = True
                    self.wfile.write(sse(ev))
                    self.wfile.flush()
            except DISCONNECT_ERRORS:
                raise
            except Exception as e:  # a bug in Relay: tell the page, keep the server alive
                self.wfile.write(sse({"type": "error", "message": f"Relay hit an internal error: {type(e).__name__}: {e}"}))
                self.wfile.flush()
            if not saw_done:
                self.wfile.write(sse({"type": "done", "tier": None}))
                self.wfile.flush()
        finally:
            # Closing the generator also closes any model stream it holds open.
            close = getattr(events, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:
                    pass


class RelayHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128      # 40 chats ask at the same moment; the default 5 turns some away
    # On Windows SO_REUSEADDR lets two programs share a port, so use exclusive binding there.
    allow_reuse_address = os.name != "nt"

    def __init__(self, address, relay, index_path=INDEX_PATH, verbose=False):
        self.relay = relay
        self.index_path = Path(index_path)
        self.verbose = verbose
        self.activation_gate = activation.block_message   # None = may run (always, without a policy file)
        # Open WebUI link. Tests replace these; None means "feature off", _AUTO means "load lazily".
        self.data_dir = DATA_DIR
        self.learning = _AUTO
        self.feedback_import = None      # callable returning how many ratings were imported
        self.import_inline = False       # run the automatic import in the request thread (tests)
        self.clock = time.time
        self._last_import = None
        self._import_lock = threading.Lock()
        # Relay v3: None means "use the real thing"; tests inject these.
        self.plan_fn = None              # callable(req) -> plan dict
        self.handover_fn = None          # callable(conversation) -> str | None
        self.ext_id = None               # the extension's id; None = read config.json
        self.last_route = 0              # when /route last gave a pick, for the tour's page: a time, never the text
        self.route_cache = {}
        self._route_lock = threading.Lock()
        self.sent_inline = False         # link a /sent pick in the request thread (tests)
        self.sent_seq = 0                # counts linked messages; sent_keys[message hash] = its number
        self.sent_keys = {}
        self._events_lock = threading.Lock()
        # Relay v4: the latest draft from a chip, in memory only (never logged, saved or cached on disk).
        self._draft = None
        self._draft_lock = threading.Lock()
        self.update_folder = None        # None = the folder Relay runs from; tests point it at a made-up copy
        self.update_popen = None         # None = subprocess.Popen
        self._update_run = None          # the updater started from the page
        self.free_answer = None          # rule 237: a free_answer.Answerer; None = made on first use (tests inject)
        self._free_lock = threading.Lock()
        self._gate = None                # rule 269: a pc_load.Gate, made on first use (tests inject)
        self._gate_lock = threading.Lock()
        self.plan_queue = plan_calls.Queue()
        self.plan_hidden = None          # start_plan
        self.port_taken = False          # start_plan: this server is not on Relay's port
        self.startup = None              # main: startup_app.Watch (never in tests: it reads the real computer)
        super().__init__(address, RelayHandler)

    def load_gate(self):
        with self._gate_lock:
            if self._gate is None:
                import pc_load
                self._gate = pc_load.Gate(self.data_dir)
            return self._gate

    def free_answerer(self):
        with self._free_lock:
            if self.free_answer is None:
                import free_answer
                self.free_answer = free_answer.Answerer(self._v3_config, self.data_dir, clock=self.clock)
            return self.free_answer

    def free_offer(self, req: dict, typed: str, pasted: str, plan: dict):
        """The plan's "free_answer" field, or None while the switch is off. Fails closed (None)."""
        try:
            import free_answer
            if not free_answer.enabled(self._v3_config()):
                return None
            return self.free_answerer().offer(req, typed, pasted, plan)
        except Exception:
            return None

    def free_brain_decide(self, body: dict) -> dict:
        """POST /free_brain (rule 238). Fails closed: an error is a "claude" decision with offer false."""
        try:
            import free_brain
            cfg = self._v3_config()
            import free_answer
            pasted = body.get("pasted") if isinstance(body.get("pasted"), str) else ""
            text = free_answer.task_text(body["text"], pasted)[:200_000]     # as /route and the button read the draft
            surface = free_brain.norm_surface(body.get("surface"))
            files = body.get("files")
            if not (isinstance(files, (int, list)) and not isinstance(files, bool)):
                files = 0
            # what is attached but not named in files (a pasted block shown only in part, a picture with no name)
            blind = free_answer.blind_files(body.get("attachments"), 0, pasted, body.get("pasted_chars"))
            if isinstance(files, int):
                files = max(files, blind)
            else:
                files = files + [{}] * max(0, min(blind, 50) - len(files))
            prior = body.get("prior_turns") if isinstance(body.get("prior_turns"), list) else None
            d = free_brain.decide(text, surface, files=files, prior_turns=prior, cfg=cfg)
            on = free_brain.enabled(cfg)
            keys = False
            if on and d.get("verdict") == "free":
                try:
                    fa = self.free_answerer()
                    keys = free_answer.enabled(cfg) and fa.keys_ready(cfg, free_brain.privacy_level(cfg) == "strict")
                except Exception:
                    keys = False
            out = {k: d[k] for k in ("verdict", "kind", "reason", "pieces", "context_needed", "private")}
            out["code"] = d.get("code")
            out["offer"] = free_brain.offer(d, cfg, keys)
            out["enabled"] = on
            if on:
                free_brain.record(d, surface, key=free_brain.text_key(text), source="free_brain", cfg=cfg,
                                  now=self.clock(), data_dir_=self.data_dir)
            return out
        except Exception:
            return {"verdict": "claude", "kind": "other", "reason": "Relay could not decide; Claude answers.",
                    "pieces": [], "context_needed": False, "private": True, "code": "error", "offer": False,
                    "enabled": False}

    def free_brain_note(self, req: dict, typed: str, pasted: str, plan: dict) -> None:
        """/route records the free brain's decision for the draft (counts only; the same hash as the hook and the
        button, so a message counts once). Only with free_brain.enabled. Never raises."""
        try:
            import free_brain
            cfg = self._v3_config()
            if not free_brain.enabled(cfg):
                return
            import free_answer
            whole = free_answer.task_text(typed, pasted)      # the same text, so the same hash, as the button
            files = free_answer.blind_files(req.get("attachments"), len(req.get("files") or []), pasted,
                                            req.get("pasted_chars"))
            surface = free_brain.norm_surface(req.get("surface"))
            d = free_brain.decide(whole, surface, files=files, cfg=cfg)
            fa = plan.get("free_answer") if isinstance(plan.get("free_answer"), dict) else {}
            free_brain.record(d, surface, claude_inr=fa.get("claude_inr"), key=free_brain.text_key(whole),
                              source="route", cfg=cfg, now=self.clock(), data_dir_=self.data_dir)
        except Exception:
            pass

    # ---- learning hooks (all optional: a missing or broken piece never breaks a chat)

    def get_learning(self):
        if self.learning is _AUTO:
            try:
                from learning import Learning  # written by another part of Relay v2
                self.learning = Learning()
            except Exception:
                self.learning = None
        return self.learning

    def run_feedback_import(self) -> int:
        if self.feedback_import is not None:
            return int(self.feedback_import() or 0)
        learning = self.get_learning()
        if learning is None:
            return 0
        from openwebui_feedback import import_feedback
        return import_feedback(learning=learning, data_dir=self.data_dir)

    def maybe_import_feedback(self) -> None:
        """Import thumbs up/down at most once a minute, triggered by incoming requests."""
        now = self.clock()
        with self._import_lock:
            if self._last_import is not None and now - self._last_import < IMPORT_EVERY:
                return
            self._last_import = now

        def work():
            try:
                self.run_feedback_import()
            except Exception:
                pass
        if self.import_inline:
            work()
        else:
            threading.Thread(target=work, daemon=True).start()

    def log_openwebui_task(self, prompt, answer, narrator, done_ev, private) -> None:
        """Log a real Open WebUI chat for learning and remember which answer it produced."""
        try:
            learning = self.get_learning()
            if learning is None:
                return
            try:
                from learning import categorize
                category = categorize(prompt)
            except Exception:
                category = "other"
            route = narrator.route or {}
            suggested = route.get("tier") or "local"
            try:
                import privacy      # a sensitive message is marked as such also outside the private model
                sensitive = bool(private) or bool(privacy.is_sensitive(prompt, privacy.load_terms()))
            except Exception:
                sensitive = True    # cannot tell: treat it as sensitive
            task_id = learning.log_task("openwebui", category, suggested, "free", prompt, sensitive=sensitive)
            model = (narrator.model or {}).get("model")
            routed = (narrator.model or route).get("tier") or done_ev.get("tier")
            try:
                learning.update_task(task_id, routed_to=routed, model=model)
            except Exception:
                pass
            from openwebui_feedback import record_task_answer
            record_task_answer(self.data_dir, task_id, answer)
        except Exception:
            pass

    # ---- Relay v3 pieces (tests replace plan_fn, handover_fn, ext_id and data_dir)

    def update_info(self) -> dict:
        try:
            import update_notice
            out = update_notice.info(self.update_folder, self.data_dir)
        except Exception:       # a copy without the file, or a broken one: nothing to say
            out = {"installed": "", "newest": "", "whats_new": [], "can_update": False, "page": "", "updating": False}
        if self._update_run is not None and self._update_run.poll() is None:
            out["updating"] = True
        return out

    def start_update(self) -> bool:
        """True when the updater runs now (started here, or already running)."""
        with self._free_lock:
            got = self.update_info()
            if got["updating"]:
                return True
            if not got["can_update"]:
                return False
            import subprocess
            import update_notice
            try:
                self._update_run = update_notice.start_update(self.update_folder, self.data_dir,
                                                              popen=self.update_popen or subprocess.Popen)
            except OSError:
                return False
            return True

    def humanize_jobs(self):
        import humanize      # lazy, as the other add-ons: a copy without the file still serves everything else
        return (self.__dict__.get("_humanize")           # setdefault is atomic: two first calls share one store
                or self.__dict__.setdefault("_humanize", humanize.Jobs(clock=lambda: self.clock())))

    def get_ext_id(self) -> str:
        if self.ext_id is not None:
            return self.ext_id
        try:
            return str((relay_core.load_config().get("extension") or {}).get("ext_id") or "")
        except (OSError, ValueError):
            return ""

    def _v3_config(self) -> dict:
        try:
            return relay_core.load_config()
        except (OSError, ValueError):
            return {}

    def route_plan(self, req: dict) -> dict:
        """The pick for a message plus what it costs on each model (v4). Paused: no pick, no cost, no model
        call. Never raises."""
        if pause_mod.is_paused(self.clock(), self.data_dir):
            return {"rec": None, "ask": False, "options": {}, "why": None, "router": "paused",
                    "category": "unknown", "task": None, "paused": True}
        plan = dict(self._pick(req))
        plan["paused"] = False
        if req.get("first") and req.get("surface") != "code" and not req.get("chat_tokens"):
            req = {**req, "chat_tokens": 1}   # a new normal chat: turn_cost's 99,500 token start is the Code tab's
        real = self._code_chat_tokens(req)    # after the router's pick: only the costs and the switch line use it
        if real:
            req = {**req, "chat_tokens": real}
        plan["options"] = self._with_costs(plan.get("options"), req)
        try:
            import choices
            plan["grid"] = grid = self._grid(plan, req)
            cfg = self._v3_config()
            # The Fable step runs on every call, after the cached router plan (_pick) and never into it: a dislike
            # pressed after a draft was routed shows on the next /route for that draft, with no second router call
            # (tests/test_final52.py). Keep it out of the cache.
            if (cfg.get("router_v5") or {}).get("fable_pick") is True:   # off: not even imported (rule 221)
                import fable_pick
                if fable_pick.apply(plan, req, cfg, self.data_dir, now=self.clock()):
                    choices.cap_weaker(grid)      # the pick moved up: Opus is now a weaker model
            plan["extra_tokens"] = choices.extra_tokens(req)
            plan["switch"] = choices.switch_advice(grid, req, self._v3_config(), self._inr_rate())
        except Exception:
            plan["grid"] = []
            plan["switch"] = None
        self._add_usage(plan, req)
        try:
            import orchestrate   # v4.2: split advice, Opus plans, cheaper helpers do the parts at once (rule 77)
            top = next((c["model"] for c in plan["grid"] if c.get("rec")), plan.get("rec"))
            plan["split"] = orchestrate.advise(req.get("text") or "", plan.get("category") or "", plan["options"],
                                               top, req, self._v3_config(), self._inr_rate())
        except Exception:
            plan["split"] = None
        return plan

    def _code_chat_tokens(self, req: dict) -> int:
        """The real size of the Code chat the chip is on: what the last request in its transcript took. The chip only
        counts the text on screen (characters / 4). The chat is the one that logged this message, else the one he
        focused last. 0 (the chip's count stands) outside the Code tab, on a new or unread screen, for a chat
        under turn_cost.MIN_FULL_REQUEST, or on any failure."""
        try:
            import followup
            if req.get("surface") != "code" or (req.get("chat_tokens") or 0) < followup.NEW_SCREEN_TOKENS:
                return 0
            import msg_stats
            import turn_cost
            got = followup.chat_of(req, self.data_dir)
            path = msg_stats.find_transcript(got[0], msg_stats.PROJECTS) if got else None
            return turn_cost.read_usage(str(path), self.clock())["context"] if path else 0
        except Exception:
            return 0

    def _grid(self, plan: dict, req: dict) -> list:
        import choices
        import learning
        keep = bool((plan.get("v5") or {}).get("floored")
                    or learning.looks_serious_medical(req.get("text") or "")     # never swapped for a weaker cell
                    # Haiku said Sonnet: its own "75% sure" is no reason for Opus (the Goa prompt, 29 Nov). What may
                    # raise it is the second answer, in router_v5_wire.
                    or (plan.get("router") == "haiku" and plan.get("rec") == "sonnet"))
        return choices.build_grid(plan["options"], plan.get("rec"), plan.get("category") or "",
                                  req, self._v3_config(), self._inr_rate(), keep_rec=keep)

    def _add_usage(self, plan: dict, req: dict) -> None:
        """v6: the usage index on every option, the running score, and what the router itself cost. New fields
        only; never raises."""
        try:
            plan["grid"] = [dict(c) for c in plan.get("grid") or []]
            plan["options"] = {m: dict(o) for m, o in (plan.get("options") or {}).items() if isinstance(o, dict)}
            base = usage_index.annotate(plan, req)
            plan["base"] = base
            maps = getattr(self, "_idx_maps", None)
            if maps is None:
                maps = self._idx_maps = {}
            maps[req.get("surface") or "extension"] = usage_index.index_map(plan)
        except Exception:
            plan["base"] = None
        try:
            plan["score"] = usage_index.running_score(self.data_dir)
        except Exception:
            plan["score"] = None
        try:
            usd = None
            h = plan.get("haiku")
            if isinstance(h, dict) and isinstance(h.get("usd"), (int, float)):
                usd = float(h["usd"])
            v5u = plan.get("v5_usd")
            if (plan.get("v5") or {}).get("router") in ("v5_rag", "chat") and isinstance(v5u, (int, float)):
                usd = (usd or 0.0) + float(v5u)
            import budget
            month = budget.status()
            cached = bool(plan.pop("from_cache", False))
            try:
                import smart_route
                sys_chars = len(smart_route._system_prompt() or "")   # the router's own instructions (mostly cached)
            except Exception:
                sys_chars = 0
            in_chars = min(len(req.get("text") or ""), 6000) + sys_chars
            out_chars = len(json.dumps(h)) if isinstance(h, dict) else 0
            on_plan = (self._v3_config().get("smart_router") or {}).get("plan") is True    # then no call used the key
            plan["router_cost"] = usage_index.router_cost(plan, usd, month, cached, self._inr_rate(), in_chars,
                                                          out_chars, on_plan)
            if why := self._plan_trouble(plan):
                plan["router_cost"]["short"] = why      # the line both chips show under the pick
        except Exception:
            plan["router_cost"] = None

    def _plan_trouble(self, plan: dict) -> str:
        """Why the person's plan is not picking, in words for the chip; '' while it is, or nothing has failed."""
        got = _plan_status(self, self.data_dir, _stopped(self.data_dir), False)
        if not got["on"]:
            return ""
        if got["state"] in ("full", "signed_out", "not_found", "failed"):
            return got["text"]
        asked = plan.get("router") != "haiku" and READER_FAILED.fullmatch(str(plan.get("reason") or ""))
        return "Relay is choosing in a simpler way. Open Relay to see why." if asked else ""

    def _inr_rate(self) -> float:
        try:
            return float((self._v3_config().get("api_budget") or {}).get("inr_per_usd") or DEFAULT_INR_PER_USD)
        except (TypeError, ValueError, AttributeError):
            return float(DEFAULT_INR_PER_USD)

    def _with_costs(self, options, req: dict) -> dict:
        """Add cost_inr and cost_text to haiku, sonnet and opus (on copies; the cached plan never changes).

        Assumptions (a typical turn, from turn_cost.py): the whole chat is sent as context; the model already
        serving this chat (req current, chat_tokens above 0) reads it from its prompt cache, any other model
        writes it first (1-hour cache write price); a new Code chat (chat_tokens 0) counts the measured 99,500
        token start with its shared 49,000 token prefix cached; plus the new text (about 3 characters a
        token), 2 model steps (STEPS) and a typical answer of 1,000 tokens (OUTPUT, thinking included).
        US$ becomes rupees at config api_budget.inr_per_usd (88)."""
        out = {m: dict(o) for m, o in (options or {}).items() if isinstance(o, dict)}
        cfg = self._v3_config()
        try:
            rate = float((cfg.get("api_budget") or {}).get("inr_per_usd") or DEFAULT_INR_PER_USD)
        except (TypeError, ValueError):
            rate = float(DEFAULT_INR_PER_USD)
        tokens = req.get("chat_tokens") or 0
        current = req.get("current")
        try:
            import turn_cost
            import choices
            new = len(req.get("typed", req.get("text")) or "") // 3 + choices.extra_tokens(req)
            for m in ("haiku", "sonnet", "opus"):
                warm = {m: tokens} if tokens and current == m else {}
                usd = turn_cost.turn_cost(m, {"context": tokens, "last_model": current, "warm": warm},
                                          new_tokens=new, overrides=cfg.get("prices"))
                inr = usd * rate
                o = out.setdefault(m, {})
                o["cost_inr"] = round(inr, 3)
                o["cost_text"] = f"about Rs {inr:.2f}" if inr < 1 else f"about Rs {inr:.1f}"
        except Exception:
            pass
        return out

    def _pick(self, req: dict) -> dict:
        """The pick for a message: cached for a few minutes (a page asks again as he types), never raises."""
        fast = bool(req.get("fast"))
        key = hashlib.sha1(json.dumps([req["text"], req["first"], req["current"], req["chat_tokens"] // 5000,
                                       req["attachments"], fast, req.get("surface"), req.get("files"),
                                       req.get("effort"), req.get("chat"), req.get("history")]).encode("utf-8")).hexdigest()
        now = self.clock()
        with self._route_lock:
            hit = self.route_cache.get(key)
            if hit and now - hit[0] < ROUTE_CACHE_SECONDS and not req.get("log"):
                return {**hit[1], "from_cache": True}     # v6: the router cost line says no new call was made
        try:
            if self.plan_fn is not None:
                plan = self.plan_fn(req)
            else:
                hooks = str(ROOT / "hooks")
                if hooks not in sys.path:
                    sys.path.insert(0, hooks)
                import route_hook
                cfg = self._v3_config()
                if fast:    # v6: the first paint. Rules and offline v5 only: no Haiku call, so it answers at once and costs nothing
                    cfg = {**cfg, "smart_router": {**(cfg.get("smart_router") or {}), "enabled": False},
                           "router_v5": {**(cfg.get("router_v5") or {}), "code_followups": "offline"}}
                plan = dict(route_hook.surface_plan(req, cfg))
                if fast and plan.get("reason") == "off":
                    plan["reason"] = None
                if (plan.get("v5") or {}).get("router") in ("v5_rag", "chat"):
                    try:
                        import smart_route
                        plan["v5_usd"] = smart_route.LAST.get("usd")   # what the v5 example call cost
                    except Exception:
                        pass
        except Exception as e:
            plan = {"rec": req.get("current"), "ask": False, "options": {}, "why": None, "router": "rules",
                    "reason": f"error: {type(e).__name__}"}
        if plan.get("reason") == "budget":
            plan["note"] = BUDGET_NOTE
        elif plan.get("router") == "rules" and not plan.get("note") and " " in str(plan.get("reason") or ""):   # never a code
            plan["note"] = str(plan["reason"])[:80]
        if not _failed(plan) and not _unread(plan):            # a failure is tried again next time
            with self._route_lock:
                if len(self.route_cache) > 200:
                    self.route_cache.clear()
                self.route_cache[key] = (now, plan)
        return plan

    def make_handover(self, conversation: str) -> tuple:
        """(note or None, reason). The chat text is never logged or kept."""
        try:
            if self.handover_fn is not None:
                return self.handover_fn(conversation), None
            import smart_route
            text = smart_route.handover(conversation, self._v3_config())
            return text, (None if text else smart_route.LAST.get("reason"))
        except Exception as e:
            return None, f"error: {type(e).__name__}"

    def set_draft(self, d: dict) -> None:
        try:
            import privacy
            d["sensitive"] = bool(privacy.is_sensitive(d["text"], privacy.load_terms()))
        except Exception:
            d["sensitive"] = True   # cannot tell: treat it as sensitive
        d["ts"] = self.clock()
        with self._draft_lock:
            self._draft = d

    def clear_draft(self) -> None:
        with self._draft_lock:
            self._draft = None

    def get_draft(self) -> dict:
        now = self.clock()
        if pause_mod.is_paused(now, self.data_dir):
            self.clear_draft()
            return {"text": None}
        with self._draft_lock:
            d = self._draft
            if d is None:
                return {"text": None}
            age = now - d["ts"]
            if age >= DRAFT_SECONDS:
                self._draft = None
                return {"text": None}
            return {"text": d["text"], "surface": d["surface"], "model": d["model"], "effort": d["effort"],
                    "sensitive": d["sensitive"], "age_s": round(max(0.0, age), 1)}

    def save_event(self, body: dict) -> None:
        """Keep what he chose in the extension as a small file the hook imports into learning
        (route_hook.import_mod_events): only a few short fields, never message text."""
        ev = {}
        for k in EVENT_KEYS:
            v = body.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                ev[k] = v
            elif isinstance(v, str):
                ev[k] = v[:40]
        if not ev:
            return
        ev["ts"] = self.clock()
        if ev.get("event") == "dislike" and not ev.get("task") and ev.get("surface") in CHAT_EVENT_SURFACES:
            try:                          # the page has no task id: chat_capture records it on that turn's task
                import chat_capture
                chat_capture.dislike(self.data_dir, CHAT_EVENT_SURFACES[ev["surface"]], body.get("ago_ms"),
                                     ev.get("model"), ev["ts"])
            except Exception:
                pass
        if ev.get("event") == "switched" and ev.get("model"):
            # v6: the running score looks at what each switch was worth, from the grid of the last pick on that surface
            try:
                idx = (getattr(self, "_idx_maps", None) or {}).get(ev.get("surface") or "extension", {}).get(
                    (ev["model"], ev.get("effort")))
                if idx is not None:
                    usage_index.record_pick(self.data_dir, ev["model"], ev.get("effort"), idx, ev.get("surface"), ev["ts"])
            except Exception:
                pass
        d = Path(self.data_dir) / "mod_events"
        try:
            d.mkdir(parents=True, exist_ok=True)
            with self._events_lock:
                if sum(1 for _ in d.glob("*.json")) >= MAX_EVENT_FILES:
                    self._make_room(d)
                name = f"ext-{int(ev['ts'] * 1000)}-{uuid.uuid4().hex[:8]}.json"
                (d / name).write_text(json.dumps(ev), encoding="utf-8")
        except OSError:
            pass

    def _make_room(self, d: Path) -> None:
        """Only the Code tab hook empties this folder, so without Code tab use it filled up. Import it here as the
        hook does; if that fails, drop the oldest so that the new event is still kept."""
        try:
            hooks = str(ROOT / "hooks")
            if hooks not in sys.path:
                sys.path.insert(0, hooks)
            import route_hook
            route_hook.import_mod_events(self.get_learning())
        except Exception:
            pass
        files = sorted(d.glob("*.json"), key=lambda f: f.stat().st_mtime)
        for f in files[:max(0, len(files) - MAX_EVENT_FILES + 1)]:
            f.unlink(missing_ok=True)

    # ---- the pick that was on screen when a Code tab message was sent (POST /sent)

    def link_sent(self, text: str, pick: str | None, last_seen: float) -> bool:
        """Tie that pick (None: no pick had appeared) to the Code message logged within seconds of last_seen, when
        the box last held it. No such message (a draft he cleared): nothing is written. Never raises."""
        for _ in range(int(SENT_WAIT_S / SENT_POLL_S) + 1):
            try:
                learning = self.get_learning()
                if learning is None:
                    return False
                rows = learning._exec(
                    "SELECT id, ts, prompt_excerpt FROM tasks WHERE source='claude-code' AND routed_to IS NULL "
                    "AND ts>=? AND ts<=? ORDER BY ts, id",
                    (last_seen - SENT_BEFORE_S, last_seen + SENT_WINDOW_S), fetch=True)
                hit = next((r for r in rows if _same_message(r[2], text)), None)
                why = ""
                if hit is None and _ == int(SENT_WAIT_S / SENT_POLL_S) and len(rows) == 1:
                    # last try (4 Dec 2026): the one Code message logged in the window, when the hook saw its words
                    # differently from the box (a pasted block, an app note); the record says so
                    hit, why = rows[0], "matched by time only"
                if hit:
                    if pick:
                        learning.update_task(hit[0], routed_to=pick)
                    self._note_sent(text, pick, hit[1])
                    self._record_sent(learning, hit[0], text, pick, hit[1], why)
                    return True
            except Exception:
                pass
            time.sleep(SENT_POLL_S)
        return False

    def _record_sent(self, learning, task, text: str, pick: str | None, ts: float, why: str = "") -> None:
        """pick_record.py: what was on the chip at the send, with the effort of the chip's answer for these words when
        there was one. Never raises."""
        try:
            import judge
            import pick_record
            key = judge.prompt_key(text)
            row = next((r for r in reversed(judge._shown_rows(self.data_dir)) if pick and isinstance(r, dict)
                        and r.get("k") == key and not r.get("sent") and r.get("surface") == "code"
                        and ts - judge.SHOWN_BEFORE_S <= float(r.get("ts") or 0) <= ts + judge.SHOWN_AFTER_S), None)
            effort = row.get("effort") if row and row.get("pick") == pick else None
            pick_record.record(learning, task, "code", pick, effort, bool(pick), "sent",
                               why or ("" if pick else "no pick was on the chip at the send"), now=ts)
        except Exception:
            pass

    def _note_sent(self, text: str, pick: str | None, ts: float) -> None:
        """The same record judge.note_shown writes, which judge.shown_pick reads newest first; pick None says that
        no pick was on screen, so an answer for an earlier draft of the same words does not count."""
        import judge
        key = judge.prompt_key(text)
        with judge._SHOWN_LOCK:
            rows = judge._shown_rows(self.data_dir)
            rows.append({"k": key, "pick": pick, "surface": "code", "ts": ts, "sent": True})
            judge._write_shown(self.data_dir, rows)
            self.sent_seq += 1
            self.sent_keys[key] = self.sent_seq

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # not HTTPServer's own: it looks this computer's name up, for which macOS asks "find devices on local networks?"
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, DISCONNECT_ERRORS) or isinstance(exc, OSError) and getattr(exc, "winerror", None) in (10053, 10054):
            return  # the browser went away; nothing to report
        super().handle_error(request, client_address)


class RelayHTTPServer6(RelayHTTPServer):
    address_family = socket.AF_INET6


def make_server(relay, host: str = "127.0.0.1", port: int = 8765, index_path=INDEX_PATH,
                verbose: bool = False) -> RelayHTTPServer:
    """Create (and bind) the server. Port 0 picks a free port; see server.server_address."""
    if host not in LOOPBACK_NAMES:
        raise ValueError("Relay only listens on this PC (127.0.0.1)")
    if host == "localhost":
        host = "127.0.0.1"
    cls = RelayHTTPServer6 if host == "::1" else RelayHTTPServer
    return cls((host, port), relay, index_path=index_path, verbose=verbose)


def _stopped(data_dir) -> bool:
    """True while the background loops must do nothing: access switched off, or Relay paused."""
    return bool(activation.block_message()) or pause_mod.is_paused(data_dir=data_dir)


SHARED_EVERY_S = 30 * 60       # how often the shared-learning loop wakes and syncs (it allows one sync per 25 min)


def start_shared_learning(data_dir, every_s: float = SHARED_EVERY_S, load_config=None, sleep=None):
    """Background loop for shared learning (rule 78). Reads config.json each round, so turning shared.enabled on
    or off needs no restart. Off: tick() sends nothing.
    Any error is swallowed: this must never stop the server. Test runs (RELAY_NO_SMART or RELAY_NO_SHARED set)
    never start it, so no test data can reach the live service."""
    if os.environ.get("RELAY_NO_SHARED") or os.environ.get("RELAY_NO_SMART"):
        return None
    load = load_config or relay_core.load_config
    wait = sleep or time.sleep

    def loop():
        first = True
        while True:
            try:
                if not _stopped(data_dir):      # switched off or paused: nothing is uploaded
                    import shared_learning
                    shared = shared_learning.SharedLearning(load(), data_dir=data_dir)
                    shared.replay_ok = not first    # no history replay right after a start or an install
                    shared.tick()
            except Exception:
                pass
            first = False
            wait(every_s)

    t = threading.Thread(target=loop, name="relay-shared-learning", daemon=True)
    t.start()
    return t


def start_judge(data_dir):
    """judge.Worker: deletes old Chat tab texts, reads the owner's switch and rewrites the message stats.
    Test runs (RELAY_NO_SMART or RELAY_NO_SHARED set) never start it."""
    if os.environ.get("RELAY_NO_SHARED") or os.environ.get("RELAY_NO_SMART"):
        return None
    try:
        import judge
        import learning
        w = judge.Worker(data_dir, lambda: learning.Learning(Path(data_dir) / "learning.db"),
                         relay_core.load_config, gate=lambda: _stopped(data_dir))   # cancelled or paused: no rounds
        w.start()
        return w
    except Exception:
        return None


def start_claude_mem(data_dir, every_s: float = 6 * 3600):
    """Keeps claude-mem saving until the limit is really used up (claude_mem_full.py). Test runs never start it."""
    if os.environ.get("RELAY_NO_SHARED") or os.environ.get("RELAY_NO_SMART"):
        return None

    def loop():
        while True:
            try:
                if not _stopped(data_dir):
                    import claude_mem_full
                    claude_mem_full.apply(data_dir, config=relay_core.load_config())
            except Exception:
                pass
            time.sleep(every_s)

    t = threading.Thread(target=loop, name="relay-claude-mem", daemon=True)
    t.start()
    return t


def start_keep_settings(data_dir, every_s: float = 300):
    """Puts Relay's Claude Code settings back when an update dropped one (keep_settings.py). Test runs never start it."""
    if os.environ.get("RELAY_NO_SHARED") or os.environ.get("RELAY_NO_SMART"):
        return None

    def loop():
        while True:
            try:
                if not _stopped(data_dir):
                    import keep_settings
                    back = keep_settings.apply(data_dir, config=relay_core.load_config())
                    if back:
                        print("Put back in Claude Code's settings: " + ", ".join(back), flush=True)
            except Exception:
                pass
            time.sleep(every_s)

    t = threading.Thread(target=loop, name="relay-keep-settings", daemon=True)
    t.start()
    return t


def start_update_notices(data_dir, first_s: float = 20, every_s: float = 120):
    """"A new Relay is ready" and "Relay is updated" as system notifications (update_notice.py): shortly after the
    server starts, then every two minutes (it reads a few files). Test runs never start it."""
    if os.environ.get("RELAY_NO_SHARED") or os.environ.get("RELAY_NO_SMART"):
        return None

    def loop():
        time.sleep(first_s)
        while True:
            try:
                if not _stopped(data_dir):
                    import update_notice
                    update_notice.tick(data=data_dir)
            except Exception:
                pass
            time.sleep(every_s)

    t = threading.Thread(target=loop, name="relay-update-notice", daemon=True)
    t.start()
    return t


def _memory_bridge():
    """chatsearch_bridge, or None where it is not shipped (a friend pack) or cannot load."""
    try:
        import chatsearch_bridge
        return chatsearch_bridge
    except Exception:
        return None


def start_chatsearch(data_dir):
    """Every 5 minutes: Chat Search reads the desktop app cache, Relay's inbox, the Code tab and export zips
    (chatsearch_bridge.py). Also while Relay is paused (owner decision 4 Dec); only a cancelled access stops it."""
    try:
        import chatsearch_bridge
        return chatsearch_bridge.start(blocked=lambda: bool(activation.block_message()))
    except Exception:
        return None


def purge_later_turns(data_dir) -> None:
    """Delete data/later_turns.jsonl (message texts of the picker comparison, closed 5 Dec 2026) once its newest row is 21 days
    old; until then look again every day. A file with no readable time goes at once."""
    f, now = Path(data_dir) / "later_turns.jsonl", time.time()
    try:
        (Path(data_dir) / "later_part.tmp").unlink(missing_ok=True)      # a transcript piece a stopped pass left behind
        if not f.exists():
            return
        newest = max((float(x) for x in re.findall(rb'"ts": ?([0-9.]+)', f.read_bytes())), default=0.0)
        if now >= newest + 21 * 86400:
            return f.unlink()
    except (OSError, ValueError):
        pass                            # in use just now: tomorrow again
    t = threading.Timer(86400, purge_later_turns, (data_dir,))
    t.daemon = True
    t.start()


PLAN_CHECK_S = 5.0


def _plan_status(httpd, data_dir, paused: bool, has_key: bool) -> dict:
    """plan_calls.status from the settings as they are now."""
    try:
        on, trouble = (relay_core.load_config().get("smart_router") or {}).get("plan") is True, None
    except (OSError, ValueError):
        on, trouble = True, "settings"      # as config_file.load says it to the hooks: the plan, so no key is used
    return plan_calls.status(on, paused, httpd.plan_hidden, httpd.plan_queue, has_key,
                             trouble or ("port" if httpd.port_taken else None))


def _main_copy(httpd) -> bool:
    """True for the one real server of this PC: not a test run, and on the port the settings name."""
    return _main_port(httpd.server_address[1])


def _main_port(asked: int) -> bool:
    if os.environ.get("RELAY_NO_SHARED") or os.environ.get("RELAY_NO_SMART"):
        return False
    try:
        port = int((relay_core.load_config().get("server") or {}).get("port") or 8765)
    except (OSError, ValueError):
        port = 8765
    return asked == port


def start_tray(httpd, data_dir):
    """Relay's icon beside the clock (tray.py): its state, Pause, and Close Relay, which ends this server."""
    if not _main_copy(httpd):
        return None

    def plan():
        if activation.block_message():
            return {}
        return _plan_status(httpd, data_dir, pause_mod.is_paused(data_dir=data_dir), False)      # no key look-up every 5 s: the icon shows no key

    def tip():
        if activation.block_message():
            return "Relay: switched off"
        return tray.tip_text(pause_mod.is_paused(data_dir=data_dir), plan())

    return tray.start(data_dir, tip, httpd.shutdown, httpd.server_address[1],
                      plan=plan, sign_in=lambda: httpd.plan_hidden and httpd.plan_hidden.open_sign_in())


def start_plan(httpd, data_dir):
    """smart_router.plan: keeps Relay's one hidden Claude Code running while the switch is on and Relay is not paused
    (plan_calls.Hidden). Its stdin is a pipe from this process, so it ends with the server. Test runs never start it."""
    if not _main_copy(httpd):     # a test run, or a second server on another port: one hidden Claude Code per PC
        httpd.port_taken = not (os.environ.get("RELAY_NO_SHARED") or os.environ.get("RELAY_NO_SMART"))
        return None
    hidden = plan_calls.Hidden(data_dir, httpd.server_address[1])
    httpd.plan_hidden = hidden

    def loop():
        while True:
            try:
                on = (relay_core.load_config().get("smart_router") or {}).get("plan") is True
                queue = httpd.plan_queue
                if not on:
                    queue.no_plan = queue.signed_out = False     # switching on again starts fresh
                    queue.failed = 0
                plan_calls.turn(hidden, queue, on and not _stopped(data_dir))
            except Exception:
                pass
            time.sleep(PLAN_CHECK_S)

    threading.Thread(target=loop, name="relay-plan", daemon=True).start()
    return hidden


PORT_TAKEN_TEXT = ("Relay could not start: another program, or another person on this PC, is using its port. "
                   "Close it or sign them out, then open Relay again.")
_RUNNING_LOCK = []      # the open, locked data/server.lock of this process


def _already_running(data_dir) -> bool:
    """True while another server of this folder holds data/server.lock. Held until the process ends."""
    try:
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        lock = open(Path(data_dir) / "server.lock", "a+b")
    except OSError:
        return False
    try:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return True
    _RUNNING_LOCK.append(lock)
    return False


def _not_started(shown: bool, why: str) -> int:
    """The exit code when the server cannot start. shown (the one real server): said in a box, because at sign-in its
    error text goes nowhere. It then ends with 0, or --keep (Mac: launchd) would start it and show the box again."""
    while _RUNNING_LOCK:      # the box may stay open for hours: a second start must not be blocked by it
        _RUNNING_LOCK.pop().close()
    if shown:
        try:
            tray.say(why)
        except OSError:
            shown = False
    return 0 if shown else 1


def _port_in_use(err: OSError) -> bool:
    return err.errno in (errno.EADDRINUSE, errno.EACCES) or getattr(err, "winerror", None) in (10048, 10013)


def _load_hooks(port) -> None:
    """Rule 269: the start gate's hooks stand in Claude Code's settings only while this server runs (pc_load.py)."""
    try:
        import pc_load
        pc_load.follow_server(port, DATA_DIR)
    except Exception as e:              # a copy without pc_load.py, or a settings file that cannot be changed
        if not isinstance(e, ImportError):
            print(f"Start gate: hooks left as they are ({type(e).__name__}).", file=sys.stderr)


def keep_running(argv, run=None, sleep=time.sleep, clock=time.monotonic) -> int:
    """--keep, how Windows starts Relay: the server runs as a child and is started again when it ends with an error.
    "Close Relay" ends it with 0, which ends this too. Gives up after 3 quick deaths in a row (and 3 more)."""
    if run is None:
        import subprocess
        run = subprocess.call
    deaths = 0
    while True:
        began = clock()
        code = run([sys.executable, os.path.abspath(__file__), *argv])
        deaths = 1 if clock() - began > 600 else deaths + 1
        if code == 0 or deaths > 3:
            return code
        sleep(10)


def main(argv=None, relay_factory=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="server.py", description="Relay chat page on this PC.")
    ap.add_argument("--port", type=int, default=None, help="port to listen on (default from config.json)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser")
    ap.add_argument("--verbose", action="store_true", help="log every request")
    ap.add_argument("--keep", action="store_true", help="start the server again if it stops with an error")
    args = ap.parse_args(argv)
    if args.keep:
        return keep_running([a for a in (sys.argv[1:] if argv is None else argv) if a != "--keep"])

    other = "Relay could not start. Open Relay and press Check again."
    try:
        cfg = relay_core.load_config().get("server", {})
    except (OSError, ValueError) as e:
        print(f"Cannot read the settings ({e}); using 127.0.0.1:8765.", file=sys.stderr)
        cfg, other = {}, "Relay could not start. " + plan_calls.WHY["settings"]
    host = str(cfg.get("host") or "127.0.0.1")
    if host not in LOOPBACK_NAMES:
        print(f"config.json asks for host {host}; Relay only listens on 127.0.0.1.", file=sys.stderr)
        host = "127.0.0.1"
    port = args.port if args.port is not None else int(cfg.get("port") or 8765)
    if not 0 <= port <= 65535:
        print(f"Port {port} is not valid (use 1 to 65535).", file=sys.stderr)
        return 2

    mine = _main_port(port)
    running = mine and _already_running(DATA_DIR)       # Relay opened twice: nothing to say

    # Bind first, so a busy port is reported before anything else starts.
    try:
        httpd = make_server(None, host, port, verbose=args.verbose)
    except OSError as e:
        if _port_in_use(e):
            print(f"Port {port} is already in use. Relay may already be running: open "
                  f"http://127.0.0.1:{port} in your browser, or start with --port {port + 1}.", file=sys.stderr)
            if running:     # opened twice: 0, or --keep tries again and reopens Relay after "Close Relay"
                return 0
        else:
            print(f"Cannot listen on {host}:{port}: {e}", file=sys.stderr)
        return _not_started(mine and not running, PORT_TAKEN_TEXT if _port_in_use(e) else other)

    try:
        httpd.relay = (relay_factory or relay_core.Relay)()
    except Exception as e:
        httpd.server_close()
        print(f"Relay could not start: {type(e).__name__}: {e}", file=sys.stderr)
        return _not_started(mine, other)

    locked = activation.block_message()
    if locked:
        print(locked, flush=True)
    start_shared_learning(DATA_DIR)     # it asks the activation gate before every round
    start_judge(DATA_DIR)
    start_claude_mem(DATA_DIR)
    start_keep_settings(DATA_DIR)
    start_chatsearch(DATA_DIR)
    start_update_notices(DATA_DIR)
    purge_later_turns(DATA_DIR)
    if _main_copy(httpd):
        pause_mod.reopen(DATA_DIR)      # "Close Relay" lasts until Relay is opened or the PC starts again: this start
    hidden = start_plan(httpd, DATA_DIR)
    icon = start_tray(httpd, DATA_DIR)
    if _main_copy(httpd):
        httpd.startup = startup_app.Watch()
        httpd.startup.get()               # the first read starts now, so the first page has it
    try:
        import free_model_update
        free_model_update.start()         # monthly: is there a better free model? Its own thread
    except Exception:
        pass
    try:
        import icon_refresh
        icon_refresh.start(DATA_DIR)      # 13 Dec 2026: the shortcuts show the current icon after an update (Windows only)
    except Exception:
        pass

    real_port = httpd.server_address[1]
    url = f"http://127.0.0.1:{real_port}"
    print(f"Relay is running at {url}  (press Ctrl+C to stop)", flush=True)
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    _load_hooks(real_port)
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("Relay stopped.")
    finally:
        if hidden:
            hidden.close()
        if icon:
            icon.remove()
        _load_hooks(None)
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
