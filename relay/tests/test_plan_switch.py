"""The switch between the person's Claude plan and the API key: POST /api/plan and the Relay page's line.

A temp config.local.json, a spare port, no network beyond 127.0.0.1. From the relay folder:
    python -m unittest tests.test_plan_switch -v
"""
from __future__ import annotations

import http.client
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import plan_calls  # noqa: E402
import server  # noqa: E402
import usage_index  # noqa: E402

NODE = shutil.which("node")


class SwitchRouteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="relay-plan-switch-")
        self.addCleanup(tmp.cleanup)
        self.local = Path(tmp.name) / "config.local.json"
        self.key = "saved"
        for patch in (mock.patch.object(server, "LOCAL_CONFIG", self.local),
                      mock.patch.object(server.relay_core, "get_key", lambda name: self.key)):   # never this PC's own key
            patch.start()
            self.addCleanup(patch.stop)
        self.httpd = server.make_server(object(), "127.0.0.1", 0)
        self.httpd.data_dir = Path(tmp.name)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def post(self, body, origin=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            headers = {"Content-Type": "application/json", **({"Origin": origin} if origin else {})}
            conn.request("POST", "/api/plan", json.dumps(body).encode("utf-8"), headers)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read())
        finally:
            conn.close()

    def saved(self):
        return json.loads(self.local.read_text(encoding="utf-8"))

    def test_the_switch_is_saved_and_the_other_settings_stay(self):
        self.assertEqual(self.post({"on": True}), (200, {"on": True}))     # no file yet
        self.assertEqual(self.saved(), {"smart_router": {"plan": True}})
        self.local.write_text('{"server": {"port": 9}, "smart_router": {"model": "m", "plan": true}}', encoding="utf-8-sig")
        self.assertEqual(self.post({"on": False})[0], 200)
        self.assertEqual(self.saved(), {"server": {"port": 9}, "smart_router": {"model": "m", "plan": False}})

    def test_bad_bodies_and_a_broken_file_write_nothing(self):
        for body in ({}, {"on": 1}, {"on": "true"}, [True]):
            with self.subTest(body=body):
                self.assertEqual(self.post(body)[0], 400)
        self.assertFalse(self.local.exists())
        for broken in ("{not json", "[1]", '{"smart_router": null}'):
            with self.subTest(broken=broken):
                self.local.write_text(broken, encoding="utf-8")
                self.assertEqual(self.post({"on": True})[0], 500)
                self.assertEqual(self.local.read_text(encoding="utf-8"), broken)

    def test_without_a_saved_key_the_plan_cannot_be_switched_off(self):
        self.key = None
        status, got = self.post({"on": False})
        self.assertEqual((status, got["error"]), (409, "No API key is saved on this PC, so Relay stays on your plan."))
        self.assertFalse(self.local.exists())
        self.assertEqual(self.post({"on": True})[0], 200)

    def test_status_says_only_yes_or_no_about_the_key(self):
        class Relay:
            def status(self):
                return {}

        self.httpd.relay = Relay()
        for self.key, want in (("sk-secret", True), (None, False)):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            conn.request("GET", "/api/status")
            raw = conn.getresponse().read().decode("utf-8")
            conn.close()
            self.assertIs(json.loads(raw)["plan"]["has_key"], want)
            self.assertNotIn("sk-secret", raw)

    def test_a_plan_pick_has_no_amount_and_a_key_pick_keeps_it(self):
        month = {"total_inr": 61.4}
        plan = usage_index.router_cost({"router": "haiku"}, 0.0, month, on_plan=True)
        self.assertEqual(plan["short"], "Relay cost: Rs 0, runs on local Claude")
        self.assertTrue(plan["text"].endswith("written, counts toward your Claude plan"), plan["text"])
        self.assertNotIn("inr", plan)
        key = usage_index.router_cost({"router": "haiku"}, 0.001, month)
        self.assertEqual(key["short"], "Relay cost: Rs 0.088 on the API (Rs 61.4 total)")
        self.assertEqual(usage_index.router_cost({"router": "rules"}, None, month, on_plan=True)["short"],
                         "Relay cost: Rs 0, picked without Claude")     # the rules picked: the plan did nothing

    def test_a_plan_that_cannot_pick_is_said_in_the_chips_line(self):
        def line(full=0.0, hidden=None, **pick):
            self.httpd.plan_hidden = SimpleNamespace(**{"sign_in": "plan", "missing": False, "old": "",
                                                        "broken": lambda: False, "signing": lambda: False,
                                                        **(hidden or {})})
            self.httpd.plan_queue = server.plan_calls.Queue()
            self.httpd.plan_queue._full = full
            plan = {"router": "rules", **pick}
            self.httpd._add_usage(plan, {"text": "hello"})
            return plan["router_cost"]["short"]

        self.httpd._v3_config = lambda: {"smart_router": {"plan": True}}
        words, why = server.plan_calls.WORDS, server.plan_calls.WHY
        settings = mock.patch.object(server.relay_core, "load_config", lambda: {"smart_router": {"plan": True}})
        settings.start()
        self.addCleanup(settings.stop)
        with mock.patch.object(server.relay_core, "load_config", mock.Mock(side_effect=ValueError("broken"))):
            self.assertEqual(line(), why["settings"])                # the chip says what the page says
        for got, want in (
                (line(hidden={"sign_in": "signed_out"}), words["signed_out"]),
                (line(hidden={"sign_in": "no_plan"}), why["pay_per_use"]),
                (line(full=time.time() + 3600), words["full"] + " until "),
                (line(hidden={"missing": True}), words["not_found"]),
                (line(hidden={"broken": lambda: True}), why["no_start"])):
            self.assertTrue(got.startswith(want), got)
        self.assertTrue(line().startswith("Relay cost: "))      # starting, nothing failed: nothing to say
        for reason in ("plan_not_ready", "timeout", "bad_answer"):      # it was asked and did not answer
            self.assertEqual(line(reason=reason), "Relay is choosing in a simpler way. Open Relay to see why.")
        self.assertTrue(line(reason="timeout", router="haiku").startswith("Relay cost: "))

    def test_the_relay_page_may_switch_and_a_website_may_not(self):
        for origin in ("https://example.com", f"http://127.0.0.1:{self.port + 1}", "null"):
            with self.subTest(origin=origin):
                self.assertEqual(self.post({"on": True}, origin)[0], 403)
        self.assertFalse(self.local.exists())
        self.assertEqual(self.post({"on": True}, f"http://127.0.0.1:{self.port}")[0], 200)


@unittest.skipIf(NODE is None, "node is not installed")
class PageLineTests(unittest.TestCase):
    def test_the_page_shows_the_servers_words(self):
        js = (ROOT / "web" / "index.html").read_text(encoding="utf-8").split("<script>")[1].split("</script>")[0]
        hidden = mock.Mock(sign_in="plan", old="", missing=False, **{"signing.return_value": False,
                                                                     "broken.return_value": False})
        queue = plan_calls.Queue()
        queue.listening = lambda: True
        words = [plan_calls.status(False, False, hidden, queue, True)["text"],
                 plan_calls.status(False, False, hidden, queue)["text"],
                 plan_calls.status(True, False, hidden, queue)["text"],
                 plan_calls.status(True, True, hidden, queue)["text"]]
        queue.full_until = lambda: datetime(2027, 1, 1, 9, 5).timestamp()
        words.append(plan_calls.status(True, False, hidden, queue)["text"])
        self.assertEqual(words[:4], ["Relay is using your API key to choose models",
                                     "Relay is choosing models by itself, in a simpler way",
                                     "Relay is using your Claude plan to choose models", "Relay is paused"])
        self.assertRegex(words[4], r"^Your Claude plan is used up until (Fri )?09:05\. Relay chooses by itself")
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "page.js"
            page.write_text(js, encoding="utf-8")
            run = ("globalThis.navigator ||= { platform: '' };const m = require(process.argv[1]);"
                   "console.log(JSON.stringify(JSON.parse(process.argv[2]).map(t => m.planView({on: true, state: 'x', text: t}).text)))")
            r = subprocess.run([NODE, "-e", run, str(page), json.dumps(words)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), words)


if __name__ == "__main__":
    unittest.main()
