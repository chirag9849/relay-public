"""The server's part of the tour (rule 274): the switch, the cards on /route and the small GET behind the page.

Nothing leaves this PC: the server is this folder's own, on a free port, with an empty data folder and a made-up plan.
"""
from __future__ import annotations

import http.client
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

import pause
import server
import usage_index

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="relay-tour-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.data = self.tmp / "data"
        self.data.mkdir()
        self.srv = server.make_server(object(), "127.0.0.1", 0)
        self.srv.data_dir = self.data
        self.srv.activation_gate = lambda: None
        self.srv.plan_fn = lambda req: {"rec": "haiku", "options": {}, "router": "rules"}
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def ask(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        c.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json", **headers})
        r = c.getresponse()
        text = r.read().decode("utf-8")
        c.close()
        return r, text

    def state(self):
        r, text = self.ask("GET", "/api/tour")
        self.assertEqual(r.status, 200)
        return json.loads(text)


class ServerPart(Base):
    def test_the_page_is_served_as_it_is_and_only_its_own_scripts_may_run(self):
        r, html = self.ask("GET", "/tour")
        self.assertEqual(r.status, 200)
        self.assertEqual(html, server.TOUR_PATH.read_text(encoding="utf-8"))
        self.assertEqual(r.getheader("Content-Security-Policy"), server.csp_for(html))
        self.assertEqual(html.count("<script"), server.csp_for(html).count("sha256-"))

    def test_it_says_when_a_message_box_last_asked_and_nothing_about_it(self):
        self.assertEqual(self.state(), {"seen": 0, "parts": None, "paused": False})
        self.srv.clock = lambda: 1234.5
        self.ask("POST", "/route", {"text": 5})                      # not a message
        self.assertEqual(self.state()["seen"], 0)
        self.ask("POST", "/route", {"text": "a private line", "first": True})
        self.assertEqual(self.state(), {"seen": 1234.5, "parts": None, "paused": False})

    def test_paused_and_the_installed_parts(self):
        (self.data / "parts.json").write_text(json.dumps({"parts": {"desk": False, "browser": True}}), encoding="utf-8")
        pause.set_paused(data_dir=self.data)
        self.ask("POST", "/route", {"text": "hello", "first": True})      # paused: no pick, so nothing to report
        self.assertEqual(self.state(), {"seen": 0, "parts": {"desk": False, "browser": True}, "paused": True})

    def test_other_websites_get_nothing(self):
        for path in ("/tour", "/api/tour"):
            self.assertEqual(self.ask("GET", path, Origin="https://example.com")[0].status, 403)


class Switch(Base):
    def setUp(self):
        super().setUp()
        self.srv.plan_fn = lambda req: {"rec": "sonnet", "options": {"sonnet": {"effort": "medium", "conf": 0.93},
                                                                    "opus": {"effort": "high", "conf": 0.97}},
                                        "category": "writing", "router": "rules"}

    def route(self):
        r, text = self.ask("POST", "/route", {"text": "write a short note", "first": True})
        self.assertEqual(r.status, 200)
        return json.loads(text)

    def switch(self, on, **headers):
        r, text = self.ask("POST", "/tour", {"on": on}, **headers)
        return r.status, json.loads(text)

    def test_off_until_it_is_switched_on_and_a_broken_file_is_off(self):
        self.assertNotIn("tour", self.route())
        for broken in ("{", "[]", "true", '{"on": "true"}', '{"on": 1}'):
            (self.data / "tour.json").write_text(broken, encoding="utf-8")
            self.assertNotIn("tour", self.route(), broken)

    def test_on_gives_four_cards_with_the_picks_own_numbers_then_off_again(self):
        self.assertEqual(self.switch(True), (200, {"on": True}))
        plan = self.route()
        cell = next(c for c in plan["grid"] if c["rec"])
        self.assertEqual(plan["tour"], server.tour_cards(cell, "high"))
        self.assertEqual([c["head"] for c in plan["tour"]],
                         ["What the two numbers mean", "Choose a box", "Stop has a cover", "Two more buttons"])
        self.assertEqual([row[0] for row in plan["tour"][0]["rows"]], [f"{round(cell['conf'] * 100)}%", usage_index.times(cell["idx"])])
        self.assertEqual(self.switch(False), (200, {"on": False}))
        self.assertNotIn("tour", self.route())

    def test_the_effort_has_the_name_the_table_shows(self):
        self.assertIn("Opus Extra is 1x", server.tour_cards({"conf": 0.9, "idx": 5}, "xhigh")[0]["rows"][1][1])

    def test_no_grid_no_cards(self):
        self.switch(True)
        self.srv.plan_fn = lambda req: {"rec": "haiku", "options": {}, "router": "rules"}
        self.assertNotIn("tour", self.route())

    def test_only_true_or_false(self):
        for body in ({}, {"on": 1}, {"on": "true"}, {"on": None}, [True]):
            self.assertEqual(self.ask("POST", "/tour", body)[0].status, 400, body)
        self.assertFalse((self.data / "tour.json").exists())

    def test_the_relay_page_and_the_extension_may_switch_it_other_websites_may_not(self):
        self.srv.ext_id = "a" * 32
        for origin in (f"http://127.0.0.1:{self.port}", "chrome-extension://" + "a" * 32):
            self.assertEqual(self.switch(True, Origin=origin), (200, {"on": True}), origin)
        self.switch(False)
        for origin in ("https://example.com", "http://127.0.0.1:1", "null"):
            self.assertEqual(self.switch(True, Origin=origin)[0], 403, origin)
        self.assertFalse(server.tour_on(self.data))

    def test_it_works_while_paused(self):
        pause.set_paused(data_dir=self.data)
        self.assertEqual(self.switch(True), (200, {"on": True}))
        self.assertNotIn("tour", self.route())            # no pick while paused, so no cards
        self.assertEqual(self.switch(False), (200, {"on": False}))


if __name__ == "__main__":
    unittest.main()
