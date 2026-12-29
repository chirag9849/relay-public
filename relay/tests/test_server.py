"""Tests for server.py and web/index.html.

Run from the relay folder:
    python -m unittest tests.test_server -v
or  python tests/test_server.py

No network beyond 127.0.0.1, no Ollama, no API keys, and the real Relay (with its usage
database in relay/data) is never created: every server here runs on a FakeRelay.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import server  # noqa: E402

INDEX = ROOT / "web" / "index.html"
MY_FILES = [ROOT / "server.py", ROOT / "openwebui_feedback.py", ROOT / "Start-RelayServer.vbs", INDEX, ROOT / "Start-Relay.ps1", ROOT / "Start-Relay.bat", Path(__file__)]
DASHES = (chr(0x2013), chr(0x2014))  # en dash, em dash

_real_relay_class = None


def _forbidden_relay(*a, **k):
    raise AssertionError("the real Relay must not be created in these tests")


def setUpModule():
    global _real_relay_class
    _real_relay_class = server.relay_core.Relay
    server.relay_core.Relay = _forbidden_relay


def tearDownModule():
    server.relay_core.Relay = _real_relay_class


# --------------------------------------------------------------------------- fakes and helpers

STATUS = {
    "local": {"running": True, "model_installed": True, "model": "qwen3.8:27b", "models": ["qwen3.8:27b"]},
    "cloud": [{"name": "gemini", "label": "Google Gemini (free tier)", "has_key": True, "key_env": "GEMINI_API_KEY",
               "signup": "https://aistudio.google.com/apikey", "enabled": True, "used_today": 3,
               "daily_limit": None, "blocked": None,
               "models": [{"id": "gemini-3.8-flash", "used_today": 3, "daily_limit": 20, "blocked": None}]}],
    "cloud_ready": 2,
    "today": [{"tier": "cloud", "provider": "gemini", "model": "gemini-3.8-flash", "ok": 3, "calls": 4,
               "in_tokens": 10, "out_tokens": 20}],
}

SCRIPT = [
    {"type": "route", "tier": "cloud", "reason": "rules: needs a stronger model than the local one"},
    {"type": "model", "tier": "cloud", "provider": "gemini", "model": "gemini-3.8-flash"},
    {"type": "fallback", "from": "gemini/gemini-3.8-flash", "error": "out of free quota (HTTP 429): x"},
    {"type": "model", "tier": "cloud", "provider": "openrouter", "model": "openrouter/free"},
    {"type": "text", "text": "Hello "},
    {"type": "text", "text": "w" + chr(0xF6) + "rld " + chr(0x1F600)},
    {"type": "done", "tier": "cloud", "provider": "openrouter", "model": "openrouter/free"},
]


class FakeRelay:
    def __init__(self, events=None, status=None, delay=0.0, forever=False, fail=False, status_fail=False):
        self.events = list(SCRIPT if events is None else events)
        self._status = STATUS if status is None else status
        self.delay = delay
        self.forever = forever
        self.fail = fail
        self.status_fail = status_fail
        self.calls = []
        self.closed = threading.Event()
        self.started = threading.Event()

    def run(self, messages, tier="auto", private=False, think=None, system=None):
        self.calls.append({"messages": messages, "tier": tier, "private": private, "think": think, "system": system})
        return self._gen()

    def _gen(self):
        self.started.set()
        try:
            for ev in self.events:
                if self.delay:
                    time.sleep(self.delay)
                yield ev
            while self.forever:
                time.sleep(0.005)
                yield {"type": "text", "text": "x" * 200}
            if self.fail:
                raise RuntimeError("boom")
        finally:
            self.closed.set()

    def status(self):
        if self.status_fail:
            raise RuntimeError("status broke")
        return self._status


class ServerCase(unittest.TestCase):
    relay_kwargs: dict = {}

    def start(self, **kwargs):
        self.fake = FakeRelay(**kwargs)
        self.httpd = server.make_server(self.fake, "127.0.0.1", 0)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def request(self, path, data=None, headers=None, method=None):
        req = urllib.request.Request(self.url(path), data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read()

    def chat(self, body, headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        hdrs = {"Content-Type": "application/json"}
        hdrs.update(headers or {})
        return self.request("/api/chat", data=data, headers=hdrs)

    def raw(self, data: bytes, timeout=10) -> bytes:
        s = socket.create_connection(("127.0.0.1", self.port), timeout=timeout)
        chunks = []
        try:
            s.sendall(data)
            while True:
                try:
                    b = s.recv(65536)
                except ConnectionResetError:
                    break
                if not b:
                    break
                chunks.append(b)
        finally:
            s.close()
        return b"".join(chunks)


def parse_sse(body: bytes) -> list[dict]:
    events = []
    for block in body.decode("utf-8").split("\n\n"):
        lines = [ln[5:].lstrip(" ") for ln in block.split("\n") if ln.startswith("data:")]
        if lines:
            events.append(json.loads("\n".join(lines)))
    return events


def user(text="hi"):
    return {"messages": [{"role": "user", "content": text}]}


# --------------------------------------------------------------------------- server tests

class TestPages(ServerCase):
    def setUp(self):
        self.start()

    def test_index_is_served_with_strict_csp(self):
        status, headers, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        self.assertIn("charset=utf-8", headers["Content-Type"])
        self.assertEqual(body, INDEX.read_text(encoding="utf-8").encode("utf-8"))   # as the server reads it (CRLF checkouts)
        csp = headers["Content-Security-Policy"]
        self.assertIn("default-src 'none'", csp)
        self.assertIn("connect-src 'self'", csp)
        self.assertNotIn("unsafe-inline' ;", csp)
        self.assertNotRegex(csp.split("script-src", 1)[1].split(";")[0], r"unsafe-inline")
        # the hash in the header matches the page's inline script, computed independently
        html = INDEX.read_text(encoding="utf-8")
        scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
        self.assertEqual(len(scripts), 1)
        digest = base64.b64encode(hashlib.sha256(scripts[0].replace("\r\n", "\n").encode("utf-8")).digest()).decode()
        self.assertIn(f"'sha256-{digest}'", csp)
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")

    def test_index_alias_and_favicon(self):
        self.assertEqual(self.request("/index.html")[0], 200)
        self.assertEqual(self.request("/?x=1")[0], 200)
        self.assertEqual(self.request("/favicon.ico")[0], 204)

    def test_status_returns_relay_status(self):
        status, headers, body = self.request("/api/status")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("application/json"))
        self.assertEqual(json.loads(body), STATUS)

    def test_unknown_path_and_method(self):
        status, _, body = self.request("/nope")
        self.assertEqual(status, 404)
        self.assertIn("error", json.loads(body))
        self.assertEqual(self.request("/api/chat", method="GET")[0], 404)
        self.assertEqual(self.request("/api/status", data=b"{}", method="POST",
                                      headers={"Content-Type": "application/json"})[0], 404)
        self.assertEqual(self.request("/api/chat", data=b"{}", method="PUT")[0], 405)
        self.assertEqual(self.request("/", method="DELETE")[0], 405)

    def test_other_websites_are_refused(self):
        status, _, _ = self.request("/api/status", headers={"Host": "evil.example:8765"})
        self.assertEqual(status, 403)
        status, _, _ = self.chat(user(), headers={"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(self.fake.calls, [])
        status, _, _ = self.chat(user(), headers={"Origin": f"http://127.0.0.1:{self.port}"})
        self.assertEqual(status, 200)
        status, _, _ = self.request("/", headers={"Host": f"localhost:{self.port}"})
        self.assertEqual(status, 200)


class TestStatusFailure(ServerCase):
    def test_status_exception_gives_500_and_server_lives(self):
        self.start(status_fail=True)
        status, _, body = self.request("/api/status")
        self.assertEqual(status, 500)
        self.assertIn("status broke", json.loads(body)["error"])
        self.assertEqual(self.request("/")[0], 200)


class TestChat(ServerCase):
    def test_streams_events_in_order(self):
        self.start()
        status, headers, body = self.chat(user("hello"))
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/event-stream"))
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(parse_sse(body), SCRIPT)
        # every event is its own "data: <json>" block
        blocks = [b for b in body.split(b"\n\n") if b]
        self.assertEqual(blocks[0], b": relay stream")
        self.assertEqual(len(blocks), len(SCRIPT) + 1)
        self.assertTrue(all(b.startswith(b"data: ") and b"\n" not in b for b in blocks[1:]))
        self.assertEqual(self.fake.calls, [{"messages": [{"role": "user", "content": "hello"}], "tier": "auto",
                                            "private": False, "think": None, "system": None}])

    def test_options_are_passed_and_cleaned(self):
        self.start()
        msgs = [{"role": "system", "content": "be brief"},
                {"role": "user", "content": "q1", "extra": "dropped"},
                {"role": "assistant", "content": "a1"},
                {"role": "user", "content": "q2"}]
        status, _, _ = self.chat({"messages": msgs, "tier": "CLOUD", "private": True, "think": False,
                                  "system": "sys"})
        self.assertEqual(status, 200)
        call = self.fake.calls[0]
        self.assertEqual(call["tier"], "cloud")
        self.assertIs(call["private"], True)
        self.assertIs(call["think"], False)
        self.assertEqual(call["system"], "sys")
        self.assertEqual(call["messages"][1], {"role": "user", "content": "q1"})
        self.assertEqual(len(call["messages"]), 4)

    def test_nulls_mean_defaults(self):
        self.start()
        status, _, _ = self.chat({"messages": [{"role": "user", "content": "x"}], "tier": None,
                                  "private": None, "think": None, "system": None})
        self.assertEqual(status, 200)
        self.assertEqual(self.fake.calls[0]["tier"], "auto")
        self.assertIs(self.fake.calls[0]["private"], False)

    def test_handoff_event_passes_through(self):
        events = [{"type": "route", "tier": "claude", "reason": "you picked this tier"},
                  {"type": "handoff", "prompt": "Task:\n<b>x</b>", "url": "https://claude.ai/new"},
                  {"type": "done", "tier": "claude"}]
        self.start(events=events)
        _, _, body = self.chat({"messages": [{"role": "user", "content": "x"}], "tier": "claude"})
        self.assertEqual(parse_sse(body), events)

    def test_exception_inside_relay_becomes_error_event(self):
        self.start(events=[{"type": "route", "tier": "local", "reason": "r"}, {"type": "text", "text": "par"}],
                   fail=True)
        status, _, body = self.chat(user())
        self.assertEqual(status, 200)
        events = parse_sse(body)
        self.assertEqual(events[:2], [{"type": "route", "tier": "local", "reason": "r"}, {"type": "text", "text": "par"}])
        self.assertEqual(events[2]["type"], "error")
        self.assertIn("boom", events[2]["message"])
        self.assertEqual(events[3], {"type": "done", "tier": None})
        self.assertEqual(self.request("/api/status")[0], 200)

    def test_missing_done_is_added(self):
        self.start(events=[{"type": "text", "text": "a"}])
        events = parse_sse(self.chat(user())[2])
        self.assertEqual(events, [{"type": "text", "text": "a"}, {"type": "done", "tier": None}])

    def test_bad_input_gets_400(self):
        self.start()
        bad = [
            b"not json",
            b"\xff\xfe\x00",
            b"[]",
            b'"text"',
            b"{}",
            {"messages": []},
            {"messages": "hi"},
            {"messages": ["hi"]},
            {"messages": [{"role": "robot", "content": "x"}]},
            {"messages": [{"role": "user"}]},
            {"messages": [{"role": "user", "content": 5}]},
            {"messages": [{"role": "user", "content": ["x"]}]},
            {"messages": [{"role": "assistant", "content": "only me"}]},
            {"messages": [{"role": "user", "content": "   \n"}]},
            {"messages": [{"role": "user", "content": "x"}], "tier": "fast"},
            {"messages": [{"role": "user", "content": "x"}], "tier": 3},
            {"messages": [{"role": "user", "content": "x"}], "private": "yes"},
            {"messages": [{"role": "user", "content": "x"}], "private": 1},
            {"messages": [{"role": "user", "content": "x"}], "think": "true"},
            {"messages": [{"role": "user", "content": "x"}], "system": 5},
            {"messages": [{"role": "user", "content": "x"}] * (server.MAX_MESSAGES + 1)},
        ]
        for body in bad:
            with self.subTest(body=str(body)[:80]):
                status, headers, data = self.chat(body)
                self.assertEqual(status, 400)
                self.assertTrue(headers["Content-Type"].startswith("application/json"))
                self.assertIsInstance(json.loads(data)["error"], str)
        self.assertEqual(self.fake.calls, [])

    def test_wrong_content_type_gets_415(self):
        self.start()
        status, _, body = self.request("/api/chat", data=json.dumps(user()).encode(),
                                       headers={"Content-Type": "text/plain"})
        self.assertEqual(status, 415)
        self.assertIn("application/json", json.loads(body)["error"])
        self.assertEqual(self.fake.calls, [])

    def test_oversize_body_is_rejected(self):
        self.start()
        big = json.dumps({"messages": [{"role": "user", "content": "x" * (server.MAX_BODY + 10)}]}).encode()
        status, _, body = self.chat(big)
        self.assertEqual(status, 413)
        self.assertIn("too large", json.loads(body)["error"])
        self.assertEqual(self.fake.calls, [])
        # a body just under the limit is fine
        ok = json.dumps({"messages": [{"role": "user", "content": "x" * (server.MAX_BODY - 100)}]}).encode()
        self.assertLessEqual(len(ok), server.MAX_BODY)
        self.assertEqual(self.chat(ok)[0], 200)

    def test_huge_declared_length_is_refused_without_reading(self):
        self.start()
        req = (b"POST /api/chat HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
               b"Content-Length: 900000000\r\n\r\n{}")
        resp = self.raw(req)
        self.assertTrue(resp.startswith(b"HTTP/1.0 413"), resp[:80])

    def test_length_header_problems(self):
        self.start()
        resp = self.raw(b"POST /api/chat HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n\r\n")
        self.assertTrue(resp.startswith(b"HTTP/1.0 411"), resp[:80])
        resp = self.raw(b"POST /api/chat HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
                        b"Content-Length: -5\r\n\r\n")
        self.assertTrue(resp.startswith(b"HTTP/1.0 400"), resp[:80])
        resp = self.raw(b"POST /api/chat HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
                        b"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n")
        self.assertTrue(resp.startswith(b"HTTP/1.0 411"), resp[:80])
        self.assertEqual(self.fake.calls, [])

    def test_disconnect_mid_stream_is_quiet_and_server_survives(self):
        self.start(events=[{"type": "route", "tier": "local", "reason": "r"}], forever=True)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            body = json.dumps(user()).encode()
            req = (b"POST /api/chat HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
                   b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
            s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
            s.sendall(req)
            got = b""
            while b"data:" not in got:
                got += s.recv(4096)
            s.close()
            self.assertTrue(self.fake.closed.wait(10), "the Relay generator was not closed after the disconnect")
            time.sleep(0.1)
            status, _, data = self.request("/api/status")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), STATUS)
        self.assertNotIn("Traceback", err.getvalue())

    def test_parallel_streams(self):
        # 0.1 s per chunk: one stream takes about 0.7 s, three in a row 2.1 s. Machine overhead (seen 0.4 s on a
        # shared macOS test machine) then cannot hide whether they ran side by side.
        self.start(delay=0.1)
        results = [None, None, None]

        def go(i):
            results[i] = parse_sse(self.chat(user(f"q{i}"))[2])

        threads = [threading.Thread(target=go, args=(i,)) for i in range(3)]
        t0 = time.time()
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        for r in results:
            self.assertEqual(r, SCRIPT)
        # they ran at the same time, not one after another
        # (a slow macOS CI machine needs some room: 1.46 s against 1.4 s was seen on GitHub's Intel Mac)
        self.assertLess(time.time() - t0, 0.1 * len(SCRIPT) * (3 if sys.platform == "darwin" else 2))


class TestStartup(unittest.TestCase):
    def test_start_looks_no_name_up(self):
        """macOS answers a name lookup with "Allow Python to find devices on local networks?" (seen 29 Dec 2026)."""
        with unittest.mock.patch("socket.getfqdn", side_effect=AssertionError("looked a name up")):
            httpd = server.make_server(FakeRelay(), "127.0.0.1", 0)
        self.addCleanup(httpd.server_close)
        self.assertEqual((httpd.server_name, httpd.server_port), httpd.server_address[:2])

    def test_only_loopback(self):
        with self.assertRaises(ValueError):
            server.make_server(FakeRelay(), "0.0.0.0", 0)

    def test_port_in_use(self):
        first = server.make_server(FakeRelay(), "127.0.0.1", 0)
        try:
            port = first.server_address[1]
            with self.assertRaises(OSError):
                server.make_server(FakeRelay(), "127.0.0.1", port).server_close()
            err, out = io.StringIO(), io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                code = server.main(["--port", str(port), "--no-browser"], relay_factory=FakeRelay)
            self.assertNotEqual(code, 0)
            self.assertIn(f"Port {port} is already in use", err.getvalue())
            self.assertNotIn("Relay is running", out.getvalue())
        finally:
            first.server_close()

    def test_main_serves_and_prints_url(self):
        # Run main() on a free port in a thread, then stop it through the server it built.
        built = {}
        real_make = server.make_server

        def spy(*a, **k):
            built["httpd"] = real_make(*a, **k)
            return built["httpd"]

        out = io.StringIO()
        server.make_server = spy
        try:
            with contextlib.redirect_stdout(out):
                t = threading.Thread(target=server.main, args=(["--port", "0", "--no-browser"],),
                                     kwargs={"relay_factory": FakeRelay}, daemon=True)
                t.start()
                deadline = time.time() + 5
                while "Relay is running" not in out.getvalue() and time.time() < deadline:
                    time.sleep(0.02)
                port = built["httpd"].server_address[1]
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5) as r:
                    self.assertEqual(json.loads(r.read()), STATUS)
                built["httpd"].shutdown()
                t.join(5)
        finally:
            server.make_server = real_make
        self.assertIn(f"Relay is running at http://127.0.0.1:{port}", out.getvalue())
        self.assertFalse(t.is_alive())

    def test_validate_chat_direct(self):
        args = server.validate_chat({"messages": [{"role": "user", "content": "x"}], "tier": "Local"})
        self.assertEqual(args, {"messages": [{"role": "user", "content": "x"}], "tier": "local",
                                "private": False, "think": None, "system": None})


# --------------------------------------------------------------------------- OpenAI endpoint tests

LOCAL_SCRIPT = [
    {"type": "route", "tier": "local", "reason": "rules: short and simple"},
    {"type": "model", "tier": "local", "provider": "ollama", "model": "inkling-2-mini"},
    {"type": "text", "text": "Hi "},
    {"type": "text", "text": "there"},
    {"type": "done", "tier": "local", "provider": "ollama", "model": "inkling-2-mini"},
]


class V1Relay(FakeRelay):
    """FakeRelay with the extra bits the OpenAI endpoint looks at; tolerates a `source` argument."""

    def __init__(self, *a, ollama=True, cloud=True, accept_source=True, **k):
        super().__init__(*a, **k)
        self.ollama, self.cloud, self.accept_source = ollama, cloud, accept_source

    def ollama_running(self):
        return self.ollama

    def cloud_candidates(self):
        return [("p", "m", "k")] if self.cloud else []

    def run(self, messages, tier="auto", private=False, think=None, system=None, source=None):
        if source is not None and not self.accept_source:
            raise TypeError("run() got an unexpected keyword argument 'source'")
        gen = super().run(messages, tier=tier, private=private, think=think, system=system)
        self.calls[-1]["source"] = source
        return gen


class FakeLearningLog:
    def __init__(self):
        self.logged, self.updated = [], []

    def log_task(self, source, category, suggested, mode, prompt, session=None, sensitive=False, shadow=False):
        self.logged.append({"source": source, "suggested": suggested, "mode": mode, "prompt": prompt,
                            "sensitive": sensitive})
        return 40 + len(self.logged)

    def update_task(self, task_id, routed_to=None, model=None):
        self.updated.append((task_id, routed_to, model))


class V1Case(ServerCase):
    def start_v1(self, events=None, learning=None, relay_kw=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name)
        self.fake = V1Relay(LOCAL_SCRIPT if events is None else events, **(relay_kw or {}))
        self.learning = learning
        self.imports = []
        self.now = [1000.0]
        self.httpd = server.make_server(self.fake, "127.0.0.1", 0)
        self.httpd.data_dir = self.data_dir
        self.httpd.learning = learning
        self.httpd.feedback_import = lambda: self.imports.append(1) or 2
        self.httpd.import_inline = True
        self.httpd.clock = lambda: self.now[0]
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def complete(self, model="relay-auto", text="hello", stream=False, messages=None, headers=None, **extra):
        body = {"model": model, "stream": stream,
                "messages": messages or [{"role": "user", "content": text}], **extra}
        hdrs = {"Content-Type": "application/json"}
        hdrs.update(headers or {})
        return self.request("/v1/chat/completions", data=json.dumps(body).encode(), headers=hdrs)

    def content(self, **kw):
        status, _, body = self.complete(**kw)
        self.assertEqual(status, 200, body)
        return json.loads(body)["choices"][0]["message"]["content"]


TASK_PROMPT = "### Task:\nGenerate a concise title for the chat history.\n\n<chat_history>USER: hi</chat_history>"
HEADER = "*Relay: local (Inkling 2 Mini). Reason: rules: short and simple*\n\n"


class TestV1Models(V1Case):
    def test_lists_the_two_relay_models(self):
        self.start_v1()
        status, headers, body = self.request("/v1/models", headers={"Authorization": "Bearer anything"})
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("application/json"))
        data = json.loads(body)
        self.assertEqual(data["object"], "list")
        names = {m["id"]: m["name"] for m in data["data"]}
        self.assertEqual(names, {"relay-auto": "Relay Auto: free models first",
                                 "relay-private": "Relay Private: stays on this PC"})


class TestV1Completions(V1Case):
    def test_non_stream_has_relay_line_then_text(self):
        self.start_v1()
        status, _, body = self.complete()
        self.assertEqual(status, 200)
        obj = json.loads(body)
        self.assertEqual(obj["object"], "chat.completion")
        self.assertEqual(obj["model"], "relay-auto")
        choice = obj["choices"][0]
        self.assertEqual(choice["message"]["role"], "assistant")
        self.assertEqual(choice["finish_reason"], "stop")
        self.assertEqual(choice["message"]["content"], HEADER + "Hi there")
        call = self.fake.calls[0]
        self.assertEqual((call["tier"], call["private"], call["source"]), ("auto", False, "openwebui"))

    def test_private_model_sets_private(self):
        self.start_v1()
        self.content(model="relay-private")
        self.assertTrue(self.fake.calls[0]["private"])

    def test_unknown_model_is_a_clean_404(self):
        self.start_v1()
        status, _, body = self.complete(model="gpt-4")
        self.assertEqual(status, 404)
        self.assertIn("message", json.loads(body)["error"])
        self.assertEqual(self.fake.calls, [])

    def test_bad_json_and_missing_messages_are_400(self):
        self.start_v1()
        status, _, _ = self.request("/v1/chat/completions", data=b"{nope", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        status, _, _ = self.complete(messages=[{"role": "assistant", "content": "x"}])
        self.assertEqual(status, 400)

    def test_list_content_parts_are_flattened(self):
        self.start_v1()
        self.content(messages=[{"role": "user", "content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}])
        self.assertEqual(self.fake.calls[0]["messages"], [{"role": "user", "content": "ab"}])

    def test_authorization_header_is_ignored(self):
        self.start_v1()
        for auth in ("Bearer relay-local", "x", ""):
            status, _, _ = self.complete(headers={"Authorization": auth})
            self.assertEqual(status, 200)

    def test_other_websites_are_refused(self):
        self.start_v1()
        status, _, _ = self.request("/v1/models", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)
        status, _, _ = self.complete(headers={"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(self.fake.calls, [])

    def test_older_relay_without_source_still_works(self):
        self.start_v1(relay_kw={"accept_source": False})
        self.assertIn("Hi there", self.content())
        self.assertIsNone(self.fake.calls[0]["source"])

    def test_stream_chunks_and_done(self):
        self.start_v1()
        status, headers, body = self.complete(stream=True)
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/event-stream"))
        lines = [b for b in body.decode().split("\n\n") if b.startswith("data: ")]
        self.assertEqual(lines[-1], "data: [DONE]")
        chunks = [json.loads(b[6:]) for b in lines[:-1]]
        self.assertTrue(all(c["object"] == "chat.completion.chunk" and c["model"] == "relay-auto" for c in chunks))
        self.assertEqual(chunks[0]["choices"][0]["delta"].get("role"), "assistant")
        text = "".join(c["choices"][0]["delta"].get("content") or "" for c in chunks)
        self.assertEqual(text, HEADER + "Hi there")
        self.assertEqual(chunks[-1]["choices"][0]["finish_reason"], "stop")
        self.assertEqual([c["choices"][0]["delta"].get("content") for c in chunks[-3:-1]], ["Hi ", "there"])

    def test_header_uses_final_route_and_model_after_fallback(self):
        self.start_v1(events=[
            {"type": "route", "tier": "cloud", "reason": "needs a stronger model"},
            {"type": "model", "tier": "cloud", "provider": "gemini", "model": "gemini-3.8-flash"},
            {"type": "fallback", "from": "gemini/gemini-3.8-flash", "error": "quota"},
            {"type": "model", "tier": "cloud", "provider": "groq", "model": "llama"},
            {"type": "text", "text": "ok"}, {"type": "done", "tier": "cloud"}])
        text = self.content()
        self.assertTrue(text.startswith("*Relay: cloud (groq/llama). Reason: needs a stronger model*\n\nok"), text)
        self.assertEqual(text.count("*Relay:"), 1)

    def test_header_is_one_line_even_with_newlines_in_reason(self):
        self.start_v1(events=[{"type": "route", "tier": "local", "reason": "line one\nline two * star"},
                              {"type": "model", "tier": "local", "provider": "ollama", "model": "inkling-2-mini"},
                              {"type": "text", "text": "x"}, {"type": "done", "tier": "local"}])
        first = self.content().split("\n\n", 1)[0]
        self.assertNotIn("\n", first)
        self.assertEqual(first.count("*"), 2)

    def test_handoff_explains_and_fences_the_prompt(self):
        self.start_v1(events=[{"type": "route", "tier": "claude", "reason": "you picked this tier"},
                              {"type": "handoff", "prompt": "Do the thing\n```py\nx\n```", "url": "https://claude.ai/new"},
                              {"type": "done", "tier": "claude"}])
        text = self.content()
        self.assertIn("*Relay: Claude hand-off.", text)
        self.assertIn("needs Claude", text)
        self.assertIn("````\nDo the thing\n```py\nx\n```\n````", text)

    def test_error_event_becomes_text(self):
        self.start_v1(events=[{"type": "route", "tier": "local", "reason": "r"},
                              {"type": "error", "message": "local model failed: boom"},
                              {"type": "done", "tier": "local"}])
        self.assertIn("Relay error: local model failed: boom", self.content())

    def test_status_event_is_an_italic_line(self):
        self.start_v1(events=[{"type": "route", "tier": "local", "reason": "r"},
                              {"type": "status", "message": "Privacy: switched to local"},
                              {"type": "model", "tier": "local", "provider": "ollama", "model": "inkling-2-mini"},
                              {"type": "text", "text": "ans"}, {"type": "done", "tier": "local"}])
        text = self.content()
        self.assertIn("*Privacy: switched to local*\n\n", text)
        self.assertTrue(text.endswith("ans"))

    def test_relay_crash_midway_is_reported_not_fatal(self):
        self.start_v1(relay_kw={"fail": True})
        text = self.content()
        self.assertIn("Hi there", text)
        self.assertIn("Relay error:", text)
        self.assertEqual(self.request("/v1/models")[0], 200)

    def test_no_memory_pack_is_added_by_the_server(self):
        self.start_v1()
        self.content()
        self.assertEqual(self.fake.calls[0]["messages"], [{"role": "user", "content": "hello"}])


class TestV1Tasks(V1Case):
    def test_task_uses_local_when_ollama_is_running_and_has_no_relay_line(self):
        log = FakeLearningLog()
        self.start_v1(learning=log)
        text = self.content(messages=[{"role": "user", "content": TASK_PROMPT}])
        self.assertEqual(text, "Hi there")
        call = self.fake.calls[0]
        self.assertEqual((call["tier"], call["private"], call["source"]), ("local", False, "openwebui-task"))
        self.assertEqual(log.logged, [])
        self.assertFalse((self.data_dir / "openwebui_tasks.jsonl").exists())

    def test_task_uses_cloud_when_ollama_is_off(self):
        self.start_v1(relay_kw={"ollama": False})
        self.content(messages=[{"role": "user", "content": TASK_PROMPT}])
        self.assertEqual(self.fake.calls[0]["tier"], "cloud")

    def test_task_never_wakes_the_gpu(self):
        self.start_v1(relay_kw={"ollama": False, "cloud": False})
        self.assertEqual(self.content(messages=[{"role": "user", "content": TASK_PROMPT}]), "")
        self.assertEqual(self.fake.calls, [])

    def test_private_task_never_goes_to_cloud(self):
        self.start_v1(relay_kw={"ollama": False})
        self.assertEqual(self.content(model="relay-private", messages=[{"role": "user", "content": TASK_PROMPT}]), "")
        self.assertEqual(self.fake.calls, [])
        self.fake.ollama = True
        self.content(model="relay-private", messages=[{"role": "user", "content": TASK_PROMPT}])
        self.assertEqual((self.fake.calls[0]["tier"], self.fake.calls[0]["private"]), ("local", True))

    def test_task_detected_in_system_message(self):
        self.start_v1()
        self.content(messages=[{"role": "system", "content": TASK_PROMPT}, {"role": "user", "content": "x"}])
        self.assertEqual(self.fake.calls[0]["source"], "openwebui-task")

    def test_task_stream_has_no_relay_line(self):
        self.start_v1()
        status, _, body = self.complete(stream=True, messages=[{"role": "user", "content": TASK_PROMPT}])
        self.assertEqual(status, 200)
        self.assertNotIn("Relay:", body.decode())


class TestV1Learning(V1Case):
    def test_real_chat_is_logged_and_answer_hash_stored(self):
        log = FakeLearningLog()
        self.start_v1(learning=log)
        text = self.content(text="write a poem")
        self.assertEqual(len(log.logged), 1)
        row = log.logged[0]
        self.assertEqual((row["source"], row["prompt"], row["suggested"]), ("openwebui", "write a poem", "local"))
        self.assertEqual(log.updated, [(41, "local", "inkling-2-mini")])
        lines = (self.data_dir / "openwebui_tasks.jsonl").read_text(encoding="utf-8").splitlines()
        saved = json.loads(lines[0])
        self.assertEqual(saved["task_id"], 41)
        self.assertEqual(saved["sha256"], hashlib.sha256(text.strip().encode("utf-8")).hexdigest())

    def test_stream_is_logged_with_the_same_hash(self):
        log = FakeLearningLog()
        self.start_v1(learning=log)
        status, _, body = self.complete(stream=True, text="hello")
        chunks = [json.loads(b[6:]) for b in body.decode().split("\n\n") if b.startswith("data: {")]
        text = "".join(c["choices"][0]["delta"].get("content") or "" for c in chunks)
        saved = json.loads((self.data_dir / "openwebui_tasks.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(saved["sha256"], hashlib.sha256(text.strip().encode("utf-8")).hexdigest())

    def test_private_model_is_logged_as_sensitive(self):
        log = FakeLearningLog()
        self.start_v1(learning=log)
        self.content(model="relay-private")
        self.assertTrue(log.logged[0]["sensitive"])

    def test_a_sensitive_message_is_logged_as_sensitive_on_any_model(self):
        log = FakeLearningLog()
        self.start_v1(learning=log)
        self.content(text="write a note to someone@example.com")
        self.content(text="write a poem")
        self.assertEqual([r["sensitive"] for r in log.logged], [True, False])

    def test_a_browser_that_goes_away_mid_answer_still_logs_the_task(self):
        class Leaves(V1Relay):
            def _gen(self):
                yield from LOCAL_SCRIPT[:3]
                raise ConnectionResetError("the browser went away")
        log = FakeLearningLog()
        self.start_v1(learning=log)
        self.httpd.relay = Leaves(LOCAL_SCRIPT)
        try:
            self.complete(stream=True, text="hello")
        except OSError:
            pass                                                # the connection just ends
        end = time.time() + 3
        while time.time() < end and not log.updated:
            time.sleep(0.02)
        self.assertEqual([r["prompt"] for r in log.logged], ["hello"])
        self.assertEqual(log.updated, [(41, "local", "inkling-2-mini")])

    def test_learning_failure_never_breaks_the_answer(self):
        class Broken(FakeLearningLog):
            def log_task(self, *a, **k):
                raise RuntimeError("disk full")
        self.start_v1(learning=Broken())
        self.assertIn("Hi there", self.content())

    def test_works_without_learning(self):
        self.start_v1(learning=None)
        self.assertIn("Hi there", self.content())
        self.assertFalse((self.data_dir / "openwebui_tasks.jsonl").exists())


class TestV1FeedbackImport(V1Case):
    def test_import_runs_at_most_once_a_minute(self):
        self.start_v1()
        self.request("/v1/models")
        self.request("/v1/models")
        self.assertEqual(len(self.imports), 1)
        self.now[0] += 61
        self.complete()
        self.assertEqual(len(self.imports), 2)

    def test_import_failure_is_swallowed(self):
        self.start_v1()
        self.httpd.feedback_import = lambda: 1 / 0
        self.assertEqual(self.request("/v1/models")[0], 200)

    def test_manual_import_endpoint(self):
        self.start_v1()
        status, _, body = self.request("/api/learning/import")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"imported": 2})
        self.request("/api/learning/import")
        self.assertEqual(len(self.imports), 2)  # manual runs are not throttled

    def test_manual_import_reports_errors(self):
        self.start_v1()
        self.httpd.feedback_import = lambda: 1 / 0
        status, _, body = self.request("/api/learning/import")
        self.assertEqual(status, 500)
        self.assertIn("error", json.loads(body))


class TestStartRelayServerVbs(unittest.TestCase):
    def test_runs_pythonw_hidden_without_browser(self):
        text = (ROOT / "Start-RelayServer.vbs").read_text(encoding="utf-8")
        self.assertIn("pythonw.exe", text)
        self.assertIn("server.py", text)
        self.assertIn("--no-browser", text)
        self.assertIn("sh.Run cmd, 0, False", text)  # window style 0 = hidden, do not wait


# --------------------------------------------------------------------------- page tests

def page_script() -> str:
    html = INDEX.read_text(encoding="utf-8")
    scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
    assert len(scripts) == 1
    return scripts[0]


class TestPageFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")

    def test_no_external_resources(self):
        h = self.html
        self.assertNotRegex(h, r"(?i)<script[^>]*\bsrc\s*=")
        for href in re.findall(r"(?i)<link[^>]*\bhref\s*=\s*[\"']([^\"']*)", h):
            self.assertTrue(href.startswith("data:"), href)
        self.assertNotRegex(h, r"(?i)@import")
        self.assertNotRegex(h, r"(?i)url\(\s*[\"']?\s*(https?:)?//")
        self.assertNotRegex(h, r"(?i)<(iframe|img|object|embed|audio|video|source)\b")
        self.assertNotIn("fonts.googleapis", h)

    def test_ids_used_by_script_exist(self):
        script = page_script()
        used = set(re.findall(r"\$\(\"([A-Za-z][\w-]*)\"\)", script))
        used |= set(re.findall(r"getElementById\([\"']([\w-]+)[\"']\)", script))
        must = {"log", "thread", "empty", "input", "composer", "send", "stop", "tier", "private", "think", "newChat",
                "setup", "setupBody", "setupClose", "setupRefresh", "chipLocal", "chipCloud", "chipClaude",
                "chipLocalValue", "chipCloudValue", "chipClaudeValue", "statusNote"}
        self.assertTrue(must <= used, must - used)
        ids = re.findall(r'\bid="([\w-]+)"', self.html)
        self.assertEqual(len(ids), len(set(ids)), "duplicate ids")
        for i in used:
            self.assertIn(i, ids)

    def test_page_basics(self):
        h = self.html
        self.assertIn('<meta charset="utf-8">', h)
        self.assertIn('name="viewport"', h)
        self.assertIn("prefers-color-scheme: dark", h)
        self.assertIn("aria-live", page_script())
        self.assertIn("localStorage", page_script())
        self.assertIn("AbortController", page_script())
        self.assertIn(":focus-visible", h)
        # no inline event handlers (the CSP would block them)
        self.assertNotRegex(h, r"(?i)\son[a-z]+\s*=\s*[\"']")
        # every localStorage access is inside a try block helper
        self.assertEqual(page_script().count("window.localStorage"), 2)

    def test_no_dashes_in_my_files(self):
        for p in MY_FILES:
            text = p.read_text(encoding="utf-8")
            for d in DASHES:
                self.assertNotIn(d, text, f"{p.name} contains a long dash")


NODE = shutil.which("node")

HARNESS = r"""
globalThis.navigator ||= { platform: "" };   // node 20 has none, every browser does
const path = process.argv[2];
const md = require(path);
const cases = JSON.parse(require("fs").readFileSync(process.argv[3], "utf8"));
const out = cases.map(c => md.renderMarkdown(c));
process.stdout.write(JSON.stringify(out));
"""

ALLOWED_TAGS = {"p", "br", "strong", "em", "code", "pre", "a", "ul", "ol", "li", "h3", "h4", "h5", "hr", "div",
                "span", "button"}


@unittest.skipIf(NODE is None, "node is not installed")
class TestPageScriptWithNode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="relay test "))  # a space on purpose
        cls.js = cls.tmp / "page script.js"
        cls.js.write_text(page_script(), encoding="utf-8")
        cls.harness = cls.tmp / "harness.js"
        cls.harness.write_text(HARNESS, encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def render(self, cases):
        f = self.tmp / "cases.json"
        f.write_text(json.dumps(cases), encoding="utf-8")
        r = subprocess.run([NODE, str(self.harness), str(self.js), str(f)], capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        return json.loads(r.stdout.decode("utf-8"))

    def assert_safe(self, html, src=""):
        for tag in re.findall(r"<\s*/?\s*([a-zA-Z][a-zA-Z0-9]*)", html):
            self.assertIn(tag.lower(), ALLOWED_TAGS, f"tag {tag} from {src!r}: {html}")
        self.assertNotRegex(html, r"<[^>]*\son\w+\s*=", f"event attribute from {src!r}")
        for href in re.findall(r'href="([^"]*)"', html):
            self.assertRegex(href, r"^https?://", f"bad link from {src!r}")
        for attrs in re.findall(r"<[a-zA-Z0-9]+(\s[^>]*)?>", html):
            for name in re.findall(r'\s([\w-]+)=', attrs or ""):
                self.assertIn(name, {"href", "target", "rel", "class", "type", "aria-label", "start"}, html)

    def test_syntax(self):
        r = subprocess.run([NODE, "--check", str(self.js)], capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))

    def test_markdown_output(self):
        cases = {
            "<script>alert(1)</script>": "<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>",
            "**bold** and *it*": "<p><strong>bold</strong> and <em>it</em></p>",
            "# Title": "<h3>Title</h3>",
            "## Sub": "<h4>Sub</h4>",
            "### Small": "<h5>Small</h5>",
            "- a\n- b": "<ul><li>a</li><li>b</li></ul>",
            "1. a\n2. b": "<ol><li>a</li><li>b</li></ol>",
            "3. x\n4. y": '<ol start="3"><li>x</li><li>y</li></ol>',
            "line1\nline2\n\npara2": "<p>line1<br>line2</p><p>para2</p>",
            "use `<b>` here": "<p>use <code>&lt;b&gt;</code> here</p>",
            "`**not bold**`": "<p><code>**not bold**</code></p>",
            "[ok](https://example.com/a?b=1&c=2)":
                '<p><a href="https://example.com/a?b=1&amp;c=2" target="_blank" rel="noopener noreferrer">ok</a></p>',
            "[x](javascript:alert(1))": "<p>[x](javascript:alert(1))</p>",
            "2 * 3 * 4": "<p>2 * 3 * 4</p>",
            "---": "<hr>",
        }
        got = self.render(list(cases))
        for (src, want), html in zip(cases.items(), got):
            with self.subTest(src=src):
                self.assertEqual(html, want)
                self.assert_safe(html, src)

    def test_code_fences(self):
        src = ['```python\nprint("<b>")\n  x = 1 * 2 * 3\n```\nafter',
               "```js\nunterminated <i>",
               '```"><img src=x onerror=alert(1)>\ncode\n```',
               "```\n```"]
        got = self.render(src)
        self.assertIn('<span>python</span>', got[0])
        self.assertIn("<pre><code>print(&quot;&lt;b&gt;&quot;)\n  x = 1 * 2 * 3</code></pre>", got[0])
        self.assertTrue(got[0].endswith("<p>after</p>"))
        self.assertIn("<pre><code>unterminated &lt;i&gt;</code></pre>", got[1])
        for s, h in zip(src, got):
            self.assert_safe(h, s)

    def test_xss_and_fuzz(self):
        attacks = [
            "<img src=x onerror=alert(1)>",
            "[x](https://e.com/\"onmouseover=\"alert(1))",
            "[x](https://e.com/'onmouseover='alert(1))",
            "[<img src=x>](https://e.com)",
            "[a](https://e.com/*x*y*)",
            "**<svg onload=alert(1)>**",
            "`a` \u00010\u0002 \u00011\u0002",
            "# <iframe src=//evil>",
            "- <a href=javascript:alert(1)>x</a>",
            "&lt;script&gt; &amp; &#39;",
            "[x](data:text/html,<script>alert(1)</script>)",
            "</code></pre><script>alert(1)</script>",
        ]
        rnd = random.Random(1234)
        alphabet = list("ab <>\"'`*_[]()#-1.\n&;/:=") + ["https://", "javascript:", "```", "**", "\u0001", "\u0002"]
        fuzz = ["".join(rnd.choice(alphabet) for _ in range(rnd.randint(1, 60))) for _ in range(400)]
        got = self.render(attacks + fuzz)
        for s, h in zip(attacks + fuzz, got):
            self.assert_safe(h, s)
        self.assertNotIn("\u0001", "".join(got))
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", got[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
