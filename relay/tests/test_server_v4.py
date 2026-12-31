"""Tests for the Relay v4 endpoints of server.py: /route costs and paused, /api/pause, /api/resume, /draft.

Same stand-in pattern as test_server_v3: injected plan function, temp data folder, fake clock, no network,
no API key (RELAY_NO_SMART=1). Run from the relay folder:
    python -m unittest tests.test_server_v4 -v
"""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

os.environ.setdefault("RELAY_NO_SMART", "1")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import server  # noqa: E402
import turn_cost  # noqa: E402
from tests.test_server_v3 import EXT_ORIGIN, V3Case  # noqa: E402

T0 = 1_800_000_000.0
CONFIG = {"api_budget": {"inr_per_usd": 88}}
ROUTE = {"text": "build me a small app", "first": True, "current": "sonnet", "chat_tokens": 50_000}


class V4Case(V3Case):
    def setUp(self):
        super().setUp()
        self.now = [T0]
        self.httpd.clock = lambda: self.now[0]
        p = mock.patch.object(self.httpd, "_v3_config", lambda: CONFIG)
        p.start()
        self.addCleanup(p.stop)

    def get_json(self, path, origin=None, headers=None):
        headers = dict(headers or {})
        if origin:
            headers["Origin"] = origin
        status, hdrs, payload = self.call("GET", path, headers=headers)
        return status, hdrs, (json.loads(payload) if payload else None)


class TestRouteCosts(V4Case):
    def usd(self, model, req=ROUTE):
        warm = {model: req["chat_tokens"]} if req["current"] == model and req["chat_tokens"] else {}
        return turn_cost.turn_cost(model, {"context": req["chat_tokens"], "warm": warm},
                                   new_tokens=len(req["text"]) // 3)

    def test_every_option_has_a_cost_in_rupees_and_text(self):
        status, _, body = self.post_json("/route", ROUTE)
        self.assertEqual(status, 200)
        self.assertIs(body["paused"], False)
        self.assertEqual(body["rec"], "sonnet")
        for m in ("haiku", "sonnet", "opus"):
            o = body["options"][m]
            self.assertAlmostEqual(o["cost_inr"], self.usd(m) * 88, places=3)
            self.assertRegex(o["cost_text"], r"^about Rs \d+\.\d{1,2}$")
        self.assertEqual(body["options"]["sonnet"]["effort"], "medium")   # the plan's own fields stay

    def test_the_current_model_reads_the_cache_so_it_is_cheaper_than_a_switch(self):
        _, _, body = self.post_json("/route", ROUTE)
        o = body["options"]
        # sonnet is mid-chat (cache read); opus would write the 50,000 tokens first
        self.assertLess(o["sonnet"]["cost_inr"], o["opus"]["cost_inr"])
        _, _, opus_now = self.post_json("/route", dict(ROUTE, current="opus"))
        self.assertLess(opus_now["options"]["opus"]["cost_inr"], body["options"]["opus"]["cost_inr"])

    def test_text_format_two_decimals_under_one_rupee_else_one_decimal(self):
        _, _, small = self.post_json("/route", {"text": "hi", "current": "haiku", "chat_tokens": 1000})
        txt = small["options"]["haiku"]["cost_text"]
        self.assertLess(small["options"]["haiku"]["cost_inr"], 1)
        self.assertRegex(txt, r"^about Rs 0\.\d\d$")
        _, _, big = self.post_json("/route", {"text": "hi", "current": "haiku", "chat_tokens": 400_000})
        opus = big["options"]["opus"]
        self.assertGreaterEqual(opus["cost_inr"], 1)
        self.assertRegex(opus["cost_text"], r"^about Rs \d+\.\d$")
        self.assertEqual(opus["cost_text"], f"about Rs {opus['cost_inr']:.1f}")

    def test_rate_comes_from_config(self):
        _, _, a = self.post_json("/route", ROUTE)
        with mock.patch.object(self.httpd, "_v3_config", lambda: {"api_budget": {"inr_per_usd": 44}}):
            self.httpd.route_cache.clear()
            _, _, b = self.post_json("/route", ROUTE)
        self.assertAlmostEqual(a["options"]["opus"]["cost_inr"], 2 * b["options"]["opus"]["cost_inr"], delta=0.002)

    def test_new_chat_costs_still_work_and_missing_options_are_filled(self):
        self.next_plan = {"rec": "haiku", "ask": False, "options": {}, "router": "rules"}
        _, _, body = self.post_json("/route", {"text": "hello there", "first": True})
        self.assertEqual(set(body["options"]), {"haiku", "sonnet", "opus"})
        for o in body["options"].values():
            self.assertGreater(o["cost_inr"], 0)

    def test_costs_do_not_leak_into_the_cached_plan(self):
        self.post_json("/route", ROUTE)
        cached = next(iter(self.httpd.route_cache.values()))[1]
        self.assertNotIn("cost_inr", json.dumps(cached))
        self.assertNotIn("paused", cached)

    def test_a_failing_plan_still_gets_costs(self):
        self.next_plan = RuntimeError("boom")
        status, _, body = self.post_json("/route", ROUTE)
        self.assertEqual(status, 200)
        self.assertIn("cost_text", body["options"]["haiku"])


class TestPauseEndpoints(V4Case):
    def state(self):
        body = self.get_json("/api/pause")[2]
        self.assertRegex(body.pop("install"), r"^[0-9a-f]{16}$")     # GET also says which installed copy answers
        return body

    def test_default_state(self):
        self.assertEqual(self.get_json("/api/pause")[0], 200)
        self.assertEqual(self.state(), {"paused": False, "until": None})

    def test_pause_for_minutes_then_expiry_on_the_fake_clock(self):
        status, _, body = self.post_json("/api/pause", {"minutes": 15})
        self.assertEqual((status, body), (200, {"paused": True, "until": T0 + 900}))
        self.assertTrue((Path(self.tmp.name) / "pause.json").exists())
        self.assertEqual(self.state(), {"paused": True, "until": T0 + 900})
        self.now[0] = T0 + 901
        self.assertEqual(self.state(), {"paused": False, "until": None})

    def test_pause_until_resumed_with_null_or_missing_minutes(self):
        for body in ({"minutes": None}, {}):
            self.post_json("/api/resume", {})
            status, _, out = self.post_json("/api/pause", body)
            self.assertEqual((status, out), (200, {"paused": True, "until": None}))
            self.now[0] += 10 ** 6
            self.assertTrue(self.get_json("/api/pause")[2]["paused"])

    def test_resume(self):
        self.post_json("/api/pause", {})
        status, _, out = self.post_json("/api/resume", {})
        self.assertEqual((status, out), (200, {"paused": False, "until": None}))
        self.assertEqual(self.state(), {"paused": False, "until": None})

    def test_bad_minutes_give_400(self):
        for bad in (0, -1, "soon", True):
            status, _, out = self.post_json("/api/pause", {"minutes": bad})
            self.assertEqual(status, 400, bad)
        self.assertEqual(self.post_json("/api/pause", [1])[0], 400)
        self.assertFalse(self.get_json("/api/pause")[2]["paused"])

    def test_foreign_origins_are_refused(self):
        for origin in ("https://claude.ai", "https://evil.example", "null"):
            self.assertEqual(self.post_json("/api/pause", {}, origin=origin)[0], 403)
            self.assertEqual(self.post_json("/api/resume", {}, origin=origin)[0], 403)
            self.assertEqual(self.get_json("/api/pause", origin=origin)[0], 403)
        self.assertFalse(self.get_json("/api/pause")[2]["paused"])

    def test_the_extension_origin_may_read_the_state(self):
        status, hdrs, _ = self.get_json("/api/pause", origin=EXT_ORIGIN)
        self.assertEqual(status, 200)
        self.assertEqual(hdrs["access-control-allow-origin"], EXT_ORIGIN)

    def test_route_while_paused(self):
        self.post_json("/api/pause", {"minutes": 5})
        status, _, body = self.post_json("/route", ROUTE)
        self.assertEqual(status, 200)
        self.assertIs(body["paused"], True)
        self.assertIsNone(body["rec"])
        self.assertIs(body["ask"], False)
        self.assertEqual(self.plans, [])           # the router was not even asked
        self.post_json("/api/resume", {})
        _, _, body = self.post_json("/route", ROUTE)
        self.assertIs(body["paused"], False)
        self.assertEqual(body["rec"], "sonnet")

    def test_route_after_a_timed_pause_runs_out(self):
        self.post_json("/api/pause", {"minutes": 1})
        self.now[0] = T0 + 61
        _, _, body = self.post_json("/route", ROUTE)
        self.assertIs(body["paused"], False)
        self.assertEqual(body["rec"], "sonnet")


class TestDraft(V4Case):
    DRAFT = {"text": "write me a plan for next week's team offsite agenda please", "surface": "brave",
             "model": "sonnet", "effort": "medium", "chat_tokens": 1234}

    def test_empty_by_default(self):
        self.assertEqual(self.get_json("/draft")[2], {"text": None})

    def test_store_and_read_back(self):
        status, _, out = self.post_json("/draft", self.DRAFT)
        self.assertEqual((status, out), (200, {"ok": True}))
        self.now[0] = T0 + 7.25
        _, _, got = self.get_json("/draft")
        self.assertEqual(got, {"text": self.DRAFT["text"], "surface": "brave", "model": "sonnet",
                               "effort": "medium", "sensitive": False, "age_s": 7.2})

    def test_only_the_latest_draft_is_kept(self):
        self.post_json("/draft", self.DRAFT)
        self.post_json("/draft", dict(self.DRAFT, text="a newer draft that replaces the first one entirely"))
        self.assertEqual(self.get_json("/draft")[2]["text"], "a newer draft that replaces the first one entirely")

    def test_expires_after_120_seconds(self):
        self.post_json("/draft", self.DRAFT)
        self.now[0] = T0 + 119
        self.assertEqual(self.get_json("/draft")[2]["text"], self.DRAFT["text"])
        self.now[0] = T0 + 120
        self.assertEqual(self.get_json("/draft")[2], {"text": None})
        self.now[0] = T0 + 5
        self.assertEqual(self.get_json("/draft")[2], {"text": None})   # it was dropped, not just hidden

    def test_sensitive_draft_is_flagged(self):
        text = "my card is 4111 1111 1111 1111 and my phone is +91 98765 43210, please book it"
        self.post_json("/draft", dict(self.DRAFT, text=text))
        got = self.get_json("/draft")[2]
        self.assertIs(got["sensitive"], True)

    def test_a_privacy_failure_counts_as_sensitive(self):
        with mock.patch("privacy.is_sensitive", side_effect=RuntimeError("x")):
            self.post_json("/draft", self.DRAFT)
        self.assertIs(self.get_json("/draft")[2]["sensitive"], True)

    def test_refused_while_paused_and_nothing_is_stored(self):
        self.post_json("/api/pause", {})
        status, _, out = self.post_json("/draft", self.DRAFT)
        self.assertEqual((status, out), (200, {"ok": False, "paused": True}))
        self.post_json("/api/resume", {})
        self.assertEqual(self.get_json("/draft")[2], {"text": None})

    def test_pausing_drops_a_stored_draft(self):
        self.post_json("/draft", self.DRAFT)
        self.post_json("/api/pause", {"minutes": 5})
        self.assertEqual(self.get_json("/draft")[2], {"text": None})
        self.post_json("/api/resume", {})
        self.assertEqual(self.get_json("/draft")[2], {"text": None})

    def test_bad_bodies(self):
        for body in ({}, {"text": ""}, {"text": "   "}, {"text": 5}, [1]):
            self.assertEqual(self.post_json("/draft", body)[0], 400, body)
        self.assertEqual(self.get_json("/draft")[2], {"text": None})

    def test_unknown_model_and_long_text_are_cleaned(self):
        self.post_json("/draft", dict(self.DRAFT, model="gpt", text="x" * 30000, effort="e" * 50, surface="s" * 50))
        got = self.get_json("/draft")[2]
        self.assertIsNone(got["model"])
        self.assertEqual(len(got["text"]), server.DRAFT_MAX_CHARS)
        self.assertEqual(len(got["effort"]), 12)
        self.assertEqual(len(got["surface"]), 20)

    def test_foreign_origins_are_refused_both_ways(self):
        for origin in ("https://claude.ai", "https://evil.example"):
            self.assertEqual(self.post_json("/draft", self.DRAFT, origin=origin)[0], 403)
            self.assertEqual(self.get_json("/draft", origin=origin)[0], 403)
        self.assertEqual(self.get_json("/draft")[2], {"text": None})

    def test_the_extension_may_post_a_draft_with_cors(self):
        status, hdrs, _ = self.post_json("/draft", self.DRAFT, origin=EXT_ORIGIN)
        self.assertEqual(status, 200)
        self.assertEqual(hdrs["access-control-allow-origin"], EXT_ORIGIN)

    def test_preflight_for_the_new_paths(self):
        for path in ("/draft", "/api/pause", "/api/resume"):
            status, hdrs, _ = self.call("OPTIONS", path, headers={"Origin": EXT_ORIGIN})
            self.assertEqual(status, 204, path)
            self.assertIn("GET", hdrs["access-control-allow-methods"])

    def test_the_text_is_never_written_to_disk_or_logs(self):
        secret = "ZEBRA-" + "QUOKKA-9917 draft text that must never be logged anywhere"
        self.httpd.verbose = True
        err = io.StringIO()
        with redirect_stderr(err):
            self.post_json("/draft", dict(self.DRAFT, text=secret))
            self.get_json("/draft")
            self.post_json("/draft", {"text": 5})
        self.assertNotIn("ZEBRA-QUOKKA", err.getvalue())
        for p in Path(self.tmp.name).rglob("*"):
            if p.is_file():
                self.assertNotIn(b"ZEBRA-QUOKKA", p.read_bytes(), str(p))
        self.assertEqual(self.httpd.route_cache, {})


HELPER = {"X-Relay-Client": "deskhelper"}     # what the desk helper sends with every request


class TestMemoryRoutes(V4Case):
    """J22: /memory/status and /memory/search for the extension's Relay Memory panel. Made-up chat text only."""

    def get_json(self, path, origin=None, headers=None):
        """A local call without an Origin is the desk helper here, so it names itself unless the test says otherwise."""
        if origin is None and headers is None:
            headers = HELPER
        return super().get_json(path, origin=origin, headers=headers)

    def setUp(self):
        super().setUp()
        import chatsearch_bridge as bridge
        from tests.test_chatsearch_bridge import made_up_result, page_on_second_port
        self.bridge = bridge
        bridge.forget()
        bridge._ensure["at"] = None
        self.addCleanup(bridge.forget)
        hold, p, self.page = page_on_second_port(results=[made_up_result(title="ZEBRAQUOKKA travel plans")])
        self.addCleanup(hold.close)
        self.addCleanup(self.page.close)
        self.command = mock.Mock(return_value=None)
        for name, value in (("PAGE_PORT", p), ("PAGE_PORTS", 2), ("_command", self.command)):
            patch = mock.patch.object(bridge, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_without_the_bridge_both_routes_say_not_installed(self):
        with mock.patch.dict(sys.modules, {"chatsearch_bridge": None}):   # a friend pack: the module is not there
            for path in ("/memory/status", "/memory/search?q=okapi+notes"):
                status, _, body = self.get_json(path)
                self.assertEqual((status, body), (200, {"ok": False, "why": "not_installed"}), path)
        self.assertEqual(self.page.seen, [])

    def test_search_answers_and_the_words_are_never_logged_or_stored(self):
        self.httpd.verbose = True
        err = io.StringIO()
        with redirect_stderr(err):
            status, _, body = self.get_json("/memory/search?q=ZEBRAQUOKKA%20okapi&limit=50", origin=EXT_ORIGIN)
            self.get_json("/memory/status", origin=EXT_ORIGIN)
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["results"][0]["title"], "ZEBRAQUOKKA travel plans")
        self.assertEqual(self.page.queries[-1]["limit"], ["20"])
        self.assertIn("/memory/search?(hidden)", err.getvalue())      # the request line was written, without the words
        self.assertNotIn("ZEBRAQUOKKA", err.getvalue())
        self.assertNotIn("okapi", err.getvalue())
        for p in Path(self.tmp.name).rglob("*"):
            if p.is_file():
                self.assertNotIn(b"ZEBRAQUOKKA", p.read_bytes(), str(p))
        self.assertEqual(self.httpd.route_cache, {})

    def test_status_and_search_work_while_paused(self):
        self.post_json("/api/pause", {})
        status, _, st = self.get_json("/memory/status")
        self.assertEqual(status, 200)
        self.assertEqual((st["ok"], st["installed"], st["running"], st["chats"]), (True, True, True, 3))
        status, _, body = self.get_json("/memory/search?q=okapi")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["results"][0]["url"], "https://claude.ai/chat/a1")

    def test_one_character_makes_no_call(self):
        _, _, body = self.get_json("/memory/search?q=o")
        self.assertEqual(body, {"ok": True, "clear_match": True, "total": 0, "results": []})
        self.assertEqual(self.page.queries, [])

    def test_other_websites_are_refused(self):
        for origin in ("https://claude.ai", "https://evil.example", "null"):
            self.assertEqual(self.get_json("/memory/search?q=okapi", origin=origin)[0], 403)
            self.assertEqual(self.get_json("/memory/status", origin=origin)[0], 403)
        self.assertEqual(self.page.queries, [])

    # ---- J22 review: a GET with no Origin was enough, so a website could start a search or the page (an <img>,
    # a link, a no-cors fetch). Now only the extension's Origin or a named local helper, never a cross-site request.

    def assert_refused(self, **kw):
        self.command.reset_mock()
        for path in ("/memory/search?q=okapi+notes", "/memory/status"):
            status, _, body = self.get_json(path, **kw)
            self.assertEqual(status, 403, (path, kw))
            self.assertIn("error", body)
        self.assertEqual(self.page.queries, [], kw)          # nothing searched
        self.command.assert_not_called()                     # and nothing looked up to start the page

    def test_a_plain_get_without_origin_or_client_header_is_refused(self):
        self.assert_refused(headers={})
        self.assert_refused(headers={"X-Relay-Client": "someone-else"})
        self.assert_refused(headers={"X-Relay-Client": ""})

    def test_a_cross_site_browser_request_is_refused_even_with_the_header(self):
        for site in ("cross-site", "same-site", "Cross-Site"):
            self.assert_refused(headers={"X-Relay-Client": "deskhelper", "Sec-Fetch-Site": site})
            self.assert_refused(headers={"Sec-Fetch-Site": site, "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image"})

    def test_another_origin_is_refused_even_with_the_header(self):
        for origin in ("https://evil.example", "http://127.0.0.1:8765", "chrome-extension://" + "x" * 32, "null"):
            self.assert_refused(origin=origin, headers={"X-Relay-Client": "extension"})

    def test_the_desk_helper_and_the_extension_are_allowed(self):
        for kw in ({"headers": HELPER},
                   {"headers": {"X-Relay-Client": "extension", "Sec-Fetch-Site": "none"}},
                   {"headers": {"X-Relay-Client": "deskhelper", "Sec-Fetch-Site": "same-origin"}},
                   {"origin": EXT_ORIGIN, "headers": {}},
                   {"origin": EXT_ORIGIN, "headers": {"Sec-Fetch-Site": "cross-site", "X-Relay-Client": "extension"}}):
            status, _, body = self.get_json("/memory/search?q=okapi", **kw)
            self.assertEqual((status, body["ok"]), (200, True), kw)
            status, _, st = self.get_json("/memory/status", **kw)
            self.assertEqual((status, st["running"]), (200, True), kw)

    def test_the_preflight_names_the_client_header_for_the_extension_only(self):
        status, hdrs, _ = self.call("OPTIONS", "/memory/search?q=okapi", headers={
            "Origin": EXT_ORIGIN, "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-relay-client"})
        self.assertEqual(status, 204)
        self.assertIn("X-Relay-Client", hdrs["access-control-allow-headers"])
        status, hdrs, _ = self.call("OPTIONS", "/memory/search?q=okapi", headers={
            "Origin": "https://evil.example", "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-relay-client"})
        self.assertEqual(status, 403)
        self.assertNotIn("access-control-allow-headers", hdrs)
        self.assertEqual(self.page.queries, [])

    def test_words_with_an_apostrophe_or_a_quote_are_hidden_in_full(self):
        self.httpd.verbose = True
        err = io.StringIO()
        with redirect_stderr(err):
            self.get_json("/memory/search?q=don't%20ZEBRAQUOKKA&limit=5")
            self.get_json("/memory/search?q=it's\"OKAPIWORD\"x")
            self.get_json("/memory/search?q='LEADINGWORD")
        log = err.getvalue()
        self.assertEqual(log.count("/memory/search?(hidden)"), 3, log)
        for word in ("ZEBRAQUOKKA", "OKAPIWORD", "LEADINGWORD", "limit", "don"):
            self.assertNotIn(word, log)
        self.assertIn('?(hidden) HTTP/1.1"', log)                # the rest of the request line stays readable

    def test_the_log_pattern_on_its_own(self):
        hide = lambda line: server._MEMORY_QUERY.sub(r"\1?(hidden)", line)
        self.assertEqual(hide('"GET /memory/search?q=don\'t%20go&limit=8 HTTP/1.1" 200 -'),
                         '"GET /memory/search?(hidden) HTTP/1.1" 200 -')
        self.assertEqual(hide('"GET /memory/search?q=a\'b" 400 -'), '"GET /memory/search?(hidden)" 400 -')
        self.assertEqual(hide('"GET /memory/status HTTP/1.1" 200 -'), '"GET /memory/status HTTP/1.1" 200 -')



class TestMemoryClientsMatchTheServer(unittest.TestCase):
    """J23 (the desk helper's Search chats) never goes out without J22 (the server's /memory routes): the pack copies
    server.py, DeskHelper.ps1 and the extension from the same tree, so this checks that tree agrees with itself."""

    def test_every_memory_path_a_client_asks_is_served_and_each_client_names_itself(self):
        import re
        clients = {"deskhelper/DeskHelper.ps1": "'X-Relay-Client', 'deskhelper'",
                   "ext/background.js": "'X-Relay-Client': 'extension'"}
        for rel, header in clients.items():
            src = (ROOT / rel).read_text(encoding="utf-8")
            paths = set(re.findall(r"/memory/[a-z_]+", src))
            self.assertTrue(paths, rel)
            self.assertLessEqual(paths, set(server.V3_GET_PATHS), rel)
            self.assertIn(header, src, rel)
            name = header.split("'")[-2]
            self.assertIn(name, server.MEMORY_CLIENTS, rel)


if __name__ == "__main__":
    unittest.main()
