"""Tests for the Relay v3 endpoints of server.py: POST /route, /handover and /event, the origin rule and CORS.

Every server here runs on a stand-in Relay with injected plan and handover functions and its own temp data
folder: no network beyond 127.0.0.1, no API key, no real learning store. Run from the relay folder:
    python -m unittest tests.test_server_v3 -v
"""
from __future__ import annotations

import contextlib
import http.client
import io
import json
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "hooks"))

import server  # noqa: E402

EXT = "abcdefghijklmnopabcdefghijklmnop"
EXT_ORIGIN = f"chrome-extension://{EXT}"
PLAN = {"rec": "sonnet", "ask": True, "options": {"sonnet": {"conf": 0.9, "effort": "medium"}},
        "why": "this is app building", "router": "haiku", "category": "coding_agentic", "task": None}


class V3Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-v3-")
        self.addCleanup(self.tmp.cleanup)
        self.httpd = server.make_server(object(), "127.0.0.1", 0)
        self.httpd.data_dir = Path(self.tmp.name)
        self.httpd.ext_id = EXT
        self.plans = []
        self.convos = []
        self.next_plan = dict(PLAN)
        self.httpd.plan_fn = self._plan
        self.httpd.handover_fn = self._handover
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)

    def _plan(self, req):
        self.plans.append(req)
        plan = self.next_plan
        if isinstance(plan, Exception):
            raise plan
        return dict(plan)

    def _handover(self, convo):
        self.convos.append(convo)
        return "Task and goal\nBuild it." if "ok" in convo else None

    def call(self, method, path, body=None, headers=None, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else None)
            hdrs = {"Content-Type": "application/json"} if data is not None else {}
            hdrs.update(headers or {})
            conn.putrequest(method, path, skip_host="Host" in hdrs)
            if data is not None:
                hdrs["Content-Length"] = str(len(data))
            for k, v in hdrs.items():
                conn.putheader(k, v)
            conn.endheaders(data)
            resp = conn.getresponse()
            payload = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, payload
        finally:
            conn.close()

    def post_json(self, path, body, origin=None, **kw):
        headers = dict(kw.pop("headers", {}))
        if origin is not None:
            headers["Origin"] = origin
        status, hdrs, payload = self.call("POST", path, body, headers, **kw)
        return status, hdrs, (json.loads(payload) if payload else None)


class TestUnreadBody(V3Case):
    """An answer sent without reading the body must still reach the client: closing with the body unread, or
    before it arrives, makes Windows reset the connection (WinError 10053)."""

    def raw_post(self, line, headers, length, body):
        """Send the headers, then the body a moment later, as a busy PC does; return all the server sent."""
        head = f"{line} HTTP/1.1\r\nHost: 127.0.0.1\r\n{headers}Content-Length: {length}\r\n\r\n"
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as s:
            s.sendall(head.encode("ascii"))
            time.sleep(0.2)
            s.sendall(body)
            time.sleep(0.1)
            return b"".join(iter(lambda: s.recv(65536), b""))

    def test_the_answer_survives_a_body_that_arrives_late(self):
        foreign = "Origin: https://claude.ai\r\n"
        for line, headers, status in (("POST /route", foreign, 403), ("POST /api/chat", foreign, 403),
                                      ("POST /free_brain", "", 403), ("POST /nope", "", 404),
                                      ("PUT /route", "", 405), ("POST /api/resume", "", 200)):
            with self.subTest(line=line):
                reply = self.raw_post(line, headers, 2, b"{}")
                self.assertTrue(reply.startswith(f"HTTP/1.0 {status} ".encode("ascii")), reply[:80])
        self.assertEqual(self.plans, [])

    def test_a_length_that_never_arrives_does_not_hold_the_answer(self):
        start = time.monotonic()
        reply = self.raw_post("POST /route", "Origin: https://claude.ai\r\n", 1000, b"{}")
        self.assertTrue(reply.startswith(b"HTTP/1.0 403 "), reply[:80])
        self.assertLess(time.monotonic() - start, 8)


class TestRoute(V3Case):
    ROUTE = {"text": "build me a small app", "first": True, "current": "opus", "chat_tokens": 1200,
             "attachments": 1}

    def test_local_helper_without_origin_gets_the_plan(self):
        status, hdrs, body = self.post_json("/route", self.ROUTE)
        self.assertEqual(status, 200)
        self.assertEqual(body["rec"], "sonnet")
        self.assertEqual(body["router"], "haiku")
        self.assertIn("options", body)
        self.assertNotIn("access-control-allow-origin", hdrs)
        req = self.plans[0]
        self.assertEqual((req["text"], req["first"], req["current"], req["chat_tokens"], req["attachments"]),
                         ("build me a small app", True, "opus", 0, 1))

    def test_the_extension_origin_is_served_with_cors_for_that_origin_only(self):
        status, hdrs, body = self.post_json("/route", self.ROUTE, origin=EXT_ORIGIN)
        self.assertEqual(status, 200)
        self.assertEqual(hdrs["access-control-allow-origin"], EXT_ORIGIN)
        self.assertEqual(hdrs["vary"], "Origin")
        self.assertEqual(body["rec"], "sonnet")

    def test_any_other_origin_is_refused_on_every_v3_endpoint(self):
        bad = ["https://claude.ai", "https://evil.example", "http://127.0.0.1:8765", "http://localhost:8765",
               "null", "chrome-extension://zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz", EXT_ORIGIN + "x", "moz-extension://" + EXT]
        bodies = {"/route": self.ROUTE, "/handover": {"conversation": "ok chat"}, "/event": {"event": "good"}}
        for origin in bad:
            for path, body in bodies.items():
                status, hdrs, payload = self.post_json(path, body, origin=origin)
                self.assertEqual(status, 403, (origin, path))
                self.assertNotIn("access-control-allow-origin", hdrs, (origin, path))
        self.assertEqual(self.plans, [])
        self.assertEqual(self.convos, [])
        self.assertFalse((Path(self.tmp.name) / "mod_events").exists())

    def test_no_extension_id_in_config_means_no_extension_is_served(self):
        self.httpd.ext_id = ""
        status, _, _ = self.post_json("/route", self.ROUTE, origin="chrome-extension://")
        self.assertEqual(status, 403)
        status, _, _ = self.post_json("/route", self.ROUTE, origin=EXT_ORIGIN)
        self.assertEqual(status, 403)
        status, _, _ = self.post_json("/route", self.ROUTE)           # a local helper still works
        self.assertEqual(status, 200)

    def test_the_extension_id_is_read_from_config_json_when_not_injected(self):
        self.httpd.ext_id = None
        with mock.patch.object(server.relay_core, "load_config", lambda *a, **k: {"extension": {"ext_id": EXT}}):
            self.assertEqual(self.post_json("/route", self.ROUTE, origin=EXT_ORIGIN)[0], 200)
        with mock.patch.object(server.relay_core, "load_config", lambda *a, **k: {}):
            self.assertEqual(self.post_json("/route", self.ROUTE, origin=EXT_ORIGIN)[0], 403)

    def test_a_foreign_host_name_is_refused_even_without_an_origin(self):
        status, _, _ = self.call("POST", "/route", self.ROUTE, {"Host": "evil.example:8765"})
        self.assertEqual(status, 403)
        self.assertEqual(self.plans, [])

    def test_a_peer_that_is_not_this_pc_is_refused(self):
        h = server.RelayHandler.__new__(server.RelayHandler)
        h.server = self.httpd
        h.headers = {"Host": "127.0.0.1:8765"}
        h.client_address = ("192.168.1.20", 5555)
        self.assertIsNone(h._v3_origin())
        h.client_address = ("127.0.0.1", 5555)
        self.assertEqual(h._v3_origin(), "")
        h.headers = {"Host": "127.0.0.1:8765", "Origin": EXT_ORIGIN}
        self.assertEqual(h._v3_origin(), EXT_ORIGIN)

    def test_preflight_for_the_extension_only(self):
        status, hdrs, _ = self.call("OPTIONS", "/route", None,
                                    {"Origin": EXT_ORIGIN, "Access-Control-Request-Method": "POST"})
        self.assertEqual(status, 204)
        self.assertEqual(hdrs["access-control-allow-origin"], EXT_ORIGIN)
        self.assertIn("POST", hdrs["access-control-allow-methods"])
        self.assertIn("Content-Type", hdrs["access-control-allow-headers"])
        status, hdrs, _ = self.call("OPTIONS", "/route", None, {"Origin": "https://claude.ai"})
        self.assertEqual(status, 403)
        self.assertNotIn("access-control-allow-origin", hdrs)
        status, _, _ = self.call("OPTIONS", "/api/chat", None, {})
        self.assertEqual(status, 405)                                 # the old pages are unchanged
        status, _, _ = self.call("OPTIONS", "/api/chat", None, {"Origin": EXT_ORIGIN})
        self.assertEqual(status, 403)                                 # and still refuse foreign origins

    def test_bad_requests(self):
        self.assertEqual(self.post_json("/route", {"first": True})[0], 400)
        self.assertEqual(self.post_json("/route", {"text": 5})[0], 400)
        self.assertEqual(self.post_json("/route", None, raw=b"not json")[0], 400)
        self.assertEqual(self.post_json("/route", None, raw=b"{}", headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.post_json("/route", ["x"])[0], 400)
        self.assertEqual(self.plans, [])

    def test_odd_fields_are_cleaned(self):
        self.post_json("/route", {"text": "hi", "first": "yes", "current": "gpt", "chat_tokens": "many",
                                  "attachments": -4, "log": 1})
        req = self.plans[0]
        self.assertEqual((req["first"], req["current"], req["chat_tokens"], req["attachments"], req["log"]),
                         (False, None, 0, 0, False))

    def test_the_same_message_is_answered_from_a_short_cache(self):
        self.post_json("/route", self.ROUTE)
        self.post_json("/route", self.ROUTE)
        self.assertEqual(len(self.plans), 1)
        self.post_json("/route", {**self.ROUTE, "text": "something else"})
        self.assertEqual(len(self.plans), 2)
        self.post_json("/route", {**self.ROUTE, "log": True})        # a send is always computed and logged
        self.assertEqual(len(self.plans), 3)

    def test_the_cache_expires(self):
        clock = [1000.0]
        self.httpd.clock = lambda: clock[0]
        self.post_json("/route", self.ROUTE)
        clock[0] += server.ROUTE_CACHE_SECONDS + 1
        self.post_json("/route", self.ROUTE)
        self.assertEqual(len(self.plans), 2)

    def test_a_failing_planner_still_answers_with_the_rules_fallback(self):
        self.next_plan = RuntimeError("boom")
        status, _, body = self.post_json("/route", self.ROUTE)
        self.assertEqual(status, 200)
        self.assertEqual(body["router"], "rules")
        self.assertEqual(body["rec"], "opus")

    def shown(self):
        p = Path(self.tmp.name) / "shown_picks.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []

    def test_a_failed_plan_is_not_cached_or_recorded_as_a_pick(self):
        for bad in (RuntimeError("boom"),
                    {"rec": "opus", "options": {}, "router": "rules", "reason": "learning store unavailable"}):
            with self.subTest(bad=str(bad)[:40]):
                self.httpd.route_cache.clear()
                (Path(self.tmp.name) / "shown_picks.json").unlink(missing_ok=True)
                self.next_plan = bad
                self.post_json("/route", self.ROUTE)
                self.assertEqual(self.shown(), [])
                self.next_plan = dict(PLAN)
                _, _, body = self.post_json("/route", self.ROUTE)
                self.assertEqual(body["rec"], "sonnet")
                self.assertEqual(len(self.shown()), 1)

    def test_a_plan_whose_reader_failed_is_not_cached(self):
        for reason, haiku, cached in (("timeout", None, False), ("server_529", None, False), ("auth_401", None, False), ("rate_limit", None, False),
                                      ("bad_answer", None, False), ("budget", None, False), ("paused", None, False),
                                      (None, {"model": "sonnet", "opus": "timeout"}, False), (None, {"model": "sonnet", "opus": "budget"}, False),
                                      ("sensitive text: rules only", None, True), ("private", None, True), ("off", None, True),
                                      (None, {"model": "sonnet", "opus": "ok"}, True), (None, {"model": "sonnet"}, True)):
            with self.subTest(reason=reason, haiku=haiku):
                self.httpd.route_cache.clear()
                self.plans.clear()
                self.next_plan = {**PLAN, "reason": reason, "haiku": haiku}
                self.post_json("/route", self.ROUTE)
                self.post_json("/route", self.ROUTE)
                self.assertEqual(len(self.plans), 1 if cached else 2)

    def test_the_picker_is_read_once_and_named_only_when_it_answered(self):
        import picker
        picker.choose("10p", self.tmp.name)
        seen = []

        def plan(req):
            seen.append(picker.current(self.tmp.name))
            picker.choose("17p", self.tmp.name)             # changed while this request is being worked out
            return dict(PLAN, haiku={"model": "sonnet", "picker": "10p"})
        self.httpd.plan_fn = plan
        _, _, body = self.post_json("/route", self.ROUTE)
        self.assertEqual((seen, body["picker"], self.shown()[-1]["picker"]), (["10p"], "10p", "10p"))
        self.httpd.plan_fn = self._plan                     # the next request reads 17p, another cache key
        for haiku, label in ((None, None), ({"model": "sonnet"}, "7p"), ({"model": "sonnet", "picker": "17p"}, "17p")):
            self.httpd.route_cache.clear()
            self.next_plan = dict(PLAN, haiku=haiku)
            _, _, body = self.post_json("/route", self.ROUTE)
            self.assertEqual((body["picker"], self.shown()[-1]["picker"]), ("17p", label))

    def test_a_long_message_is_recorded_whole_so_its_pick_is_found(self):
        import judge
        text = "word " * 6000                                          # 30,000 characters
        self.post_json("/route", {"text": text, "surface": "extension"})
        self.assertIn(judge.shown_pick(self.tmp.name, text, ("extension",), self.httpd.clock()), judge.FAMILIES)
        self.assertEqual(len(self.plans[0]["text"]), 20000)            # routing still reads the first 20,000

    def test_the_cache_key_covers_surface_files_and_effort(self):
        base = {**self.ROUTE, "surface": "extension", "effort": "low", "files": [{"name": "a.txt", "bytes": 5}]}
        for change in ({}, {"surface": "code"}, {"effort": "high"}, {"files": [{"name": "b.pdf", "bytes": 5}]}):
            self.post_json("/route", {**base, **change})
        self.assertEqual(len(self.plans), 4)
        self.post_json("/route", base)
        self.assertEqual(len(self.plans), 4)

    def test_an_almost_empty_code_screen_is_a_first_message(self):
        for surface, tokens, first in (("code", 20, True), ("code", 99, True), ("code", 100, False), ("code", 0, False),
                                       ("desktop", 20, False)):
            # a follow-up on the other surfaces: only the Code tab reads a tiny screen as a new chat (a standalone
            # question in a small chat page is routed as first: tests.test_fresh_topic)
            text = "build me a toy app" if surface == "code" else "make it bigger"
            self.post_json("/route", {"text": text, "surface": surface, "chat_tokens": tokens, "first": False})
            self.assertEqual(self.plans[-1]["first"], first, (surface, tokens))
            self.httpd.route_cache.clear()

    def test_budget_reached_says_so_for_the_chip(self):
        self.next_plan = {"rec": "sonnet", "options": {}, "router": "rules", "reason": "budget"}
        _, _, body = self.post_json("/route", self.ROUTE)
        self.assertEqual(body["note"], "API budget reached, rules only")

    def test_the_default_planner_is_the_hooks_surface_plan(self):
        self.httpd.plan_fn = None
        import route_hook
        seen = {}

        def fake(req, config=None, **kw):
            seen["req"] = req
            return {"rec": "haiku", "router": "rules", "options": {}}

        with mock.patch.object(route_hook, "surface_plan", fake), \
                mock.patch.object(server.relay_core, "load_config", lambda *a, **k: {"x": 1}):
            _, _, body = self.post_json("/route", self.ROUTE)
        self.assertEqual(body["rec"], "haiku")
        self.assertEqual(seen["req"]["text"], "build me a small app")


class TestHandover(V3Case):
    def test_returns_the_note(self):
        status, hdrs, body = self.post_json("/handover", {"conversation": "User: ok go\nAssistant: done"},
                                            origin=EXT_ORIGIN)
        self.assertEqual(status, 200)
        self.assertEqual(body, {"text": "Task and goal\nBuild it."})
        self.assertEqual(hdrs["access-control-allow-origin"], EXT_ORIGIN)
        self.assertEqual(self.convos, ["User: ok go\nAssistant: done"])

    def test_no_note_says_why(self):
        _, _, body = self.post_json("/handover", {"conversation": "nothing useful here"})
        self.assertIsNone(body["text"])
        self.assertEqual(body["reason"], "unavailable")

    def test_the_reason_from_the_router_is_passed_on(self):
        self.httpd.handover_fn = None
        import smart_route
        # the reason belongs to the thread of the request, so the stand-in sets it there
        with mock.patch.object(smart_route, "handover", lambda c, cfg, **k: smart_route.LAST.update(reason="budget")), \
                mock.patch.object(server.relay_core, "load_config", lambda *a, **k: {}):
            _, _, body = self.post_json("/handover", {"conversation": "x" * 50})
        self.assertEqual(body, {"text": None, "reason": "budget"})

    def test_a_crash_is_reported_not_raised(self):
        self.httpd.handover_fn = mock.Mock(side_effect=ValueError("bad"))
        status, _, body = self.post_json("/handover", {"conversation": "hello there"})
        self.assertEqual(status, 200)
        self.assertIsNone(body["text"])
        self.assertTrue(body["reason"].startswith("error"))

    def test_bad_requests(self):
        self.assertEqual(self.post_json("/handover", {})[0], 400)
        self.assertEqual(self.post_json("/handover", {"conversation": "   "})[0], 400)
        self.assertEqual(self.post_json("/handover", {"conversation": 7})[0], 400)

    def test_the_chat_text_is_never_kept_on_disk(self):
        secret = "UNIQUE-CHAT-TEXT-12345 ok"
        self.post_json("/handover", {"conversation": secret})
        for p in Path(self.tmp.name).rglob("*"):
            if p.is_file():
                self.assertNotIn("UNIQUE-CHAT-TEXT", p.read_text(encoding="utf-8", errors="replace"))


class TestEvent(V3Case):
    def events(self):
        d = Path(self.tmp.name) / "mod_events"
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("*.json"))] if d.is_dir() else []

    def test_event_is_saved_with_only_the_allowed_short_fields(self):
        status, hdrs, body = self.post_json("/event", {
            "event": "declined", "task": 41, "model": "opus", "text": "my private message", "conversation": "x",
            "value": "y" * 500, "surface": "brave", "nested": {"a": 1}}, origin=EXT_ORIGIN)
        self.assertEqual((status, body), (200, {"ok": True}))
        self.assertEqual(hdrs["access-control-allow-origin"], EXT_ORIGIN)
        ev = self.events()[0]
        self.assertEqual((ev["event"], ev["task"], ev["model"], ev["surface"]), ("declined", 41, "opus", "brave"))
        self.assertEqual(len(ev["value"]), 40)
        for dropped in ("text", "conversation", "nested"):
            self.assertNotIn(dropped, ev)

    def test_the_hook_imports_it_as_an_outcome(self):
        self.post_json("/event", {"event": "declined", "task": 7, "model": "sonnet"})
        import route_hook
        recorded = []

        class Learn:
            def record_outcome(self, task, judge, verdict, candidate=None, note=""):
                recorded.append((task, judge, verdict, candidate))

        with mock.patch.object(route_hook, "DATA_DIR", Path(self.tmp.name)):
            n = route_hook.import_mod_events(Learn())
        self.assertEqual(n, 1)
        self.assertEqual(recorded, [(7, "user", "declined", "sonnet")])

    def test_an_empty_event_is_accepted_and_ignored(self):
        self.assertEqual(self.post_json("/event", {"text": "only text"})[0], 200)
        self.assertEqual(self.events(), [])

    def full_folder(self):
        d = Path(self.tmp.name) / "mod_events"
        d.mkdir()
        for i in range(server.MAX_EVENT_FILES):
            (d / f"e{i:04d}.json").write_text('{"event": "pick"}', encoding="utf-8")
        return d

    def test_a_full_folder_is_drained_and_the_new_event_is_kept(self):
        import route_hook
        d = self.full_folder()
        self.httpd.learning = None
        with mock.patch.object(route_hook, "DATA_DIR", Path(self.tmp.name)):
            self.post_json("/event", {"event": "good"})
        left = [json.loads(p.read_text(encoding="utf-8")) for p in d.glob("*.json")]
        self.assertLess(len(left), server.MAX_EVENT_FILES)
        self.assertIn("good", [e.get("event") for e in left])
        log = (Path(self.tmp.name) / "mod_events.log").read_text(encoding="utf-8")
        self.assertGreaterEqual(len(log.splitlines()), 200)             # the drained events are not lost

    def test_the_folder_stays_capped_when_it_cannot_be_drained(self):
        import route_hook
        d = self.full_folder()
        with mock.patch.object(route_hook, "import_mod_events", side_effect=RuntimeError("busy")):
            self.post_json("/event", {"event": "good"})
        names = sorted(p.name for p in d.glob("*.json"))
        self.assertEqual(len(names), server.MAX_EVENT_FILES)
        self.assertTrue(any(n.startswith("ext-") for n in names))

    def test_bad_body(self):
        self.assertEqual(self.post_json("/event", ["x"])[0], 400)


class TestChatTurn(V3Case):
    TURN = {"surface": "web", "chat": "c1", "turn": "t1",
            "prompt": "Explain how a bubble sort works, step by step, for a beginner. ZEBRA",
            "reply": "It compares neighbours and swaps them. ZEBRA", "context": "", "model": "opus",
            "effort": None, "attachments": [], "unread_attachments": False}

    def setUp(self):
        super().setUp()
        import chat_capture
        self.httpd._v3_config = lambda: {"judge": {"enabled": True}}
        patch = mock.patch.object(chat_capture, "computed_pick", lambda req, cfg, now: "sonnet")
        patch.start()
        self.addCleanup(patch.stop)

    def waiting(self):
        return list((Path(self.tmp.name) / "chat_turns").glob("*.json"))

    def test_the_extension_and_local_helpers_can_post(self):
        status, hdrs, body = self.post_json("/chat_turn", self.TURN, origin=EXT_ORIGIN)
        self.assertEqual((status, body["ok"], body["stored"]), (200, True, True))
        self.assertEqual(hdrs.get("access-control-allow-origin"), EXT_ORIGIN)
        status, _, body = self.post_json("/chat_turn", dict(self.TURN, surface="desktop", turn="t2"))
        self.assertEqual((status, body["stored"]), (200, True))
        self.assertEqual(len(self.waiting()), 2)

    def test_web_pages_cannot_post(self):
        for origin in ("https://claude.ai", "https://evil.example", "http://localhost:3000", "null",
                       "chrome-extension://" + "z" * 32):
            with self.subTest(origin=origin):
                self.assertEqual(self.post_json("/chat_turn", self.TURN, origin=origin)[0], 403)
        self.assertEqual(self.post_json("/chat_turn", self.TURN, headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.post_json("/chat_turn", self.TURN, headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.call("OPTIONS", "/chat_turn", headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.waiting(), [])

    def test_a_bad_or_too_large_body_stores_nothing(self):
        self.assertEqual(self.post_json("/chat_turn", ["x"])[0], 400)
        self.assertEqual(self.post_json("/chat_turn", dict(self.TURN, surface=[]))[0], 400)
        big = dict(self.TURN, reply="a" * server.CHAT_TURN_MAX_BODY)
        self.assertEqual(self.post_json("/chat_turn", big)[0], 413)
        self.assertEqual(self.waiting(), [])

    def test_a_failure_answers_500_and_prints_no_chat_text(self):
        import chat_capture
        said = io.StringIO()
        with mock.patch.object(chat_capture, "handle", side_effect=RuntimeError("ZEBRA")),                 contextlib.redirect_stderr(said), contextlib.redirect_stdout(said):
            status, _, body = self.post_json("/chat_turn", self.TURN)
        self.assertEqual(status, 500)
        self.assertNotIn("ZEBRA", json.dumps(body) + said.getvalue())

    def test_the_pick_route_showed_is_recorded_and_used(self):
        self.assertEqual(self.post_json("/route", {"text": self.TURN["prompt"], "surface": "extension"})[0], 200)
        shown = (Path(self.tmp.name) / "shown_picks.json").read_text(encoding="utf-8")
        self.assertNotIn("ZEBRA", shown)
        self.post_json("/chat_turn", self.TURN)
        import judge
        self.assertEqual(judge.load_queue(self.tmp.name)[0]["pick"], judge.shown_pick(
            self.tmp.name, self.TURN["prompt"], ("extension",), self.httpd.clock()))
        self.assertIn(judge.load_queue(self.tmp.name)[0]["pick"], judge.FAMILIES)


class TestChatDislike(V3Case):
    """A dislike on claude.ai or in the desktop Chat tab carries no task id: the server ties it to that turn."""
    TURN = TestChatTurn.TURN

    def setUp(self):
        super().setUp()
        import chat_capture
        import learning
        self.httpd._v3_config = lambda: {"judge": {"enabled": True}}
        self.clock = [time.time()]
        self.httpd.clock = lambda: self.clock[0]
        patch = mock.patch.object(chat_capture, "computed_pick", lambda req, cfg, now: "sonnet")
        patch.start()
        self.addCleanup(patch.stop)
        self.learn = learning.Learning(Path(self.tmp.name) / "learning.db")

    def outcomes(self):
        return self.learn._exec("SELECT task_id, judge, verdict, candidate, note FROM outcomes", fetch=True)

    def turn(self, **kw):
        self.assertEqual(self.post_json("/chat_turn", dict(self.TURN, **kw))[0], 200)

    def dislike(self, surface="extension", ago_ms=2000, **kw):
        ev = {"event": "dislike", "value": "bad", "model": "opus", "surface": surface, "ago_ms": ago_ms, **kw}
        self.assertEqual(self.post_json("/event", ev)[0], 200)

    def test_it_is_recorded_on_the_turn_that_just_ended(self):
        self.turn()
        self.clock[0] += 40
        self.dislike(ago_ms=40000)                                       # the row appeared when the turn was sent
        self.assertEqual(self.outcomes(), [(1, "user", "bad", "opus", "relay-router dislike")])
        events = list((Path(self.tmp.name) / "mod_events").glob("*.json"))
        self.assertNotIn("task", json.loads(events[0].read_text(encoding="utf-8")))   # the hook adds no second one

    def test_it_waits_for_a_turn_that_arrives_just_after(self):
        self.dislike("desktop", ago_ms=1000)
        self.assertEqual(self.outcomes(), [])
        self.clock[0] += 3
        self.turn(surface="desktop")
        self.assertEqual([o[1:4] for o in self.outcomes()], [("user", "bad", "opus")])
        self.clock[0] += 2
        self.turn(surface="desktop", chat="c2", turn="t2")
        self.assertEqual(len(self.outcomes()), 1)

    def test_an_older_turn_is_not_blamed(self):
        self.turn()
        self.clock[0] += 60
        self.dislike(ago_ms=2000)                                        # a later reply, whose turn never came
        self.clock[0] += 30
        self.turn(chat="c2", turn="t2")                                  # too late to be that reply
        self.assertEqual(self.outcomes(), [])

    def test_a_turn_that_was_not_kept_takes_no_dislike(self):
        self.turn()
        self.clock[0] += 20
        self.turn(turn="t2", prompt="my email is someone@example.com")
        self.dislike(ago_ms=500)
        self.assertEqual(self.outcomes(), [])

    def test_the_other_surface_is_not_blamed(self):
        self.turn()
        self.dislike("desktop")
        self.dislike("code")
        self.assertEqual(self.outcomes(), [])


class TestSent(V3Case):
    """POST /sent: the desk helper says which pick was on screen when he sent a Code tab message."""
    TEXT = "Please fix the login bug in the settings page of my app ZEBRA"

    def setUp(self):
        super().setUp()
        import judge
        import learning
        self.judge = judge
        self.clock = [1_795_800_000.0]
        self.httpd.clock = lambda: self.clock[0]
        self.httpd.sent_inline = True
        self.learn = learning.Learning(Path(self.tmp.name) / "learning.db", clock=lambda: self.clock[0])
        self.httpd.learning = self.learn
        for name, value in (("SENT_WAIT_S", 3.0), ("SENT_POLL_S", 0.05)):
            patch = mock.patch.object(server, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def task(self, prompt=None, source="claude-code", routed=None):
        tid = self.learn.log_task(source, "debugging", "claude", "ask", self.TEXT if prompt is None else prompt)
        if routed:
            self.learn.update_task(tid, routed_to=routed)
        return tid

    def send(self, pick="haiku", ago_ms=1000, text=None, **kw):
        body = {"surface": "code", "text": self.TEXT if text is None else text, "pick": pick, "ago_ms": ago_ms}
        return self.post_json("/sent", {**body, **kw})

    def rows(self):
        p = Path(self.tmp.name) / "shown_picks.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []

    def routed(self, tid):
        return self.learn._exec("SELECT routed_to FROM tasks WHERE id=?", (tid,), fetch=True)[0][0]

    def code_pick(self, tid, text=None):
        return self.judge.code_pick(self.tmp.name, self.routed(tid), self.TEXT if text is None else text,
                                    self.clock[0])[0]

    def test_the_pick_on_screen_goes_to_the_message_just_logged(self):
        tid = self.task()
        status, _, body = self.send()
        self.assertEqual((status, body), (200, {"ok": True}))
        self.assertEqual(self.routed(tid), "haiku")
        self.assertEqual(self.code_pick(tid), "haiku")
        self.assertNotIn("ZEBRA", (Path(self.tmp.name) / "shown_picks.json").read_text(encoding="utf-8"))

    def test_the_sent_pick_wins_over_an_earlier_draft_answer(self):
        self.judge.note_shown(self.tmp.name, self.TEXT, "opus", "code", self.clock[0] - 30)
        tid = self.task()
        self.send("sonnet")
        self.assertEqual(self.code_pick(tid), "sonnet")

    def test_no_pick_shown_is_recorded_and_an_earlier_answer_does_not_count(self):
        self.judge.note_shown(self.tmp.name, self.TEXT, "opus", "code", self.clock[0] - 30)
        tid = self.task()
        self.send("none")
        self.assertIsNone(self.routed(tid))
        self.assertIsNone(self.code_pick(tid))
        self.assertEqual((self.rows()[-1]["pick"], self.rows()[-1]["sent"]), (None, True))

    def test_the_text_may_differ_a_little_from_what_was_logged(self):
        # the app adds the pasted block to the message; his typed words in the box are only the start of it
        tid = self.task(self.TEXT + "\n\n<pasted_content>" + "x" * 500 + "</pasted_content>")
        self.send()
        self.assertEqual(self.routed(tid), "haiku")

    def test_a_cleared_draft_records_nothing(self):
        with mock.patch.object(server, "SENT_WAIT_S", 0.2):
            self.assertEqual(self.send()[0], 200)
        self.assertEqual(self.rows(), [])

    def test_only_this_message_from_these_few_seconds_is_linked(self):
        self.clock[0] -= 100
        old = self.task()
        self.clock[0] += 100
        other = self.task("Summarise the quarterly report for me")
        chat = self.task(source="chat-web")
        hooked = self.task(routed="opus")
        short = self.task("yes please go ahead with the whole second plan")
        with mock.patch.object(server, "SENT_WAIT_S", 0.2):
            self.send()
            self.send(text="yes")
        self.assertEqual([self.routed(t) for t in (old, other, chat, hooked, short)],
                         [None, None, None, "opus", None])
        self.assertEqual(self.rows(), [])

    def test_it_waits_for_a_message_logged_a_moment_later(self):
        self.httpd.sent_inline = False
        before = set(threading.enumerate())
        self.assertEqual(self.send()[0], 200)
        time.sleep(0.2)
        tid = self.task()
        end = time.time() + 5
        while time.time() < end and not self.rows():
            time.sleep(0.02)
        for t in set(threading.enumerate()) - before:    # the linking thread still holds learning.db; Windows cannot delete an open file
            t.join(5)
        self.assertEqual((self.routed(tid), len(self.rows())), ("haiku", 1))

    def test_a_late_route_answer_for_that_draft_does_not_replace_it(self):
        tid = self.task()

        def slow(req):
            self.httpd.link_sent(self.TEXT, "haiku", self.clock[0] - 1)   # he sends while the pick is worked out
            return dict(PLAN)

        self.httpd.plan_fn = slow
        self.post_json("/route", {"text": self.TEXT, "surface": "code"})
        self.assertEqual(self.code_pick(tid), "haiku")
        self.assertEqual(len(self.rows()), 1)

    def test_paused_refuses_every_other_post(self):
        import pause
        pause.set_paused(None, self.clock[0], self.tmp.name)
        for path in ("/handover", "/event", "/api/picker"):
            with self.subTest(path=path):
                self.assertEqual(self.post_json(path, {"picker": "7p"})[0], 403)
        pause.resume(self.tmp.name)
        self.assertEqual(self.post_json("/api/picker", {"picker": "7p"})[0], 200)

    def test_paused_records_nothing(self):
        import pause
        tid = self.task()
        pause.set_paused(None, self.clock[0], self.tmp.name)
        self.assertEqual(self.send()[0], 200)
        self.assertEqual((self.routed(tid), self.rows()), (None, []))

    def test_web_pages_and_bad_bodies_are_refused(self):
        body = {"surface": "code", "text": self.TEXT, "pick": "haiku", "ago_ms": 0}
        self.assertEqual(self.post_json("/sent", body, origin="https://claude.ai")[0], 403)
        for bad in (["x"], {**body, "surface": "desktop"}, {**body, "text": "  "}, {**body, "text": 5},
                    {**body, "pick": "fable"}, {**body, "pick": None}, {**body, "ago_ms": "soon"},
                    {**body, "ago_ms": 10 ** 7}):
            with self.subTest(bad=str(bad)[:60]):
                self.assertEqual(self.post_json("/sent", bad)[0], 400)
        self.assertEqual(self.rows(), [])


class TestFiles(unittest.TestCase):
    def test_no_dashes_or_control_characters(self):
        for p in (ROOT / "server.py", Path(__file__)):
            text = p.read_text(encoding="utf-8")
            self.assertNotIn(chr(0x2013), text, p.name)
            self.assertNotIn(chr(0x2014), text, p.name)
            self.assertEqual([c for c in text if ord(c) < 32 and c not in "\n\r\t"], [], p.name)


if __name__ == "__main__":
    unittest.main()
