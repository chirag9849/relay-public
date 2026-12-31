"""The tour's start page (web/tour.html) in a headless browser, against a small stub of the three calls it makes.

Needs a Chromium browser (run_dom_tests.default_browser) and skips without one.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import importlib.util
import json
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

RELAY = Path(__file__).resolve().parent.parent
MAC = sys.platform == "darwin"


def dom_runner():
    spec = importlib.util.spec_from_file_location("relay_tour_page_dom_runner", RELAY / "ext" / "test" / "run_dom_tests.py")
    mod = importlib.util.module_from_spec(spec)
    old, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


class Stub(http.server.BaseHTTPRequestHandler):
    """GET /tour (the page, under the same kind of policy the server sends), POST /tour, GET /api/tour."""

    def log_message(self, *args):
        pass

    def reply(self, status, body, kind="application/json", **headers):
        self.send_response(status)
        for name, value in {"Content-Type": kind, "Content-Length": str(len(body)), **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/tour":
            self.reply(200, json.dumps(self.server.state).encode())
        elif self.path == "/tour":
            html = (RELAY / "web" / "tour.html").read_text(encoding="utf-8")
            code = re.search(r"<script>(.*?)</script>", html, re.S)[1]
            digest = base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()
            policy = f"default-src 'none'; script-src 'sha256-{digest}'; style-src 'unsafe-inline'; img-src data:; connect-src 'self'"
            self.reply(200, html.encode(), "text/html; charset=utf-8", **{"Content-Security-Policy": policy})
        else:
            self.reply(404, b"")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.posts.append((self.path, self.headers["Content-Type"], body))
        self.reply(self.server.post_status, b'{"ok": true}')


class TourPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dom = dom_runner()
        exe = cls.dom.default_browser()
        if not exe or not (Path(exe).is_file() or shutil.which(exe)):
            raise unittest.SkipTest("no Chromium browser here")
        cls.work = Path(tempfile.mkdtemp(prefix="relay-tour-page-"))
        cls.addClassCleanup(shutil.rmtree, cls.work, True)
        cls.debug = cls.dom.free_port()
        proc = None
        cls.addClassCleanup(lambda: cls.dom.stop_browser(proc, cls.work))
        proc = cls.dom.start_browser(exe, cls.work, cls.debug)

    def setUp(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        self.srv.state = {"seen": 100, "paused": False, "parts": None}
        self.srv.posts, self.srv.post_status = [], 200
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def open(self, width=1920, height=1080, dark=False):
        target = self.dom.http_json(f"http://127.0.0.1:{self.debug}/json/new?about:blank", method="PUT")
        self.ws = self.dom.WS(target["webSocketDebuggerUrl"])
        self.addCleanup(self.dom.http_json, f"http://127.0.0.1:{self.debug}/json/close/{target['id']}")
        self.addCleanup(self.ws.close)
        self.ws.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
        self.ws.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": "dark" if dark else "light"}]})
        self.ws.call("Page.enable")
        self.ws.call("Page.addScriptToEvaluateOnNewDocument", {"source":
            "window.TOUR_LATE = 1500; window.faults = []; addEventListener('error', function (e) { faults.push(e.message); });"
            "addEventListener('securitypolicyviolation', function (e) { faults.push('CSP ' + e.violatedDirective); });"})
        self.ws.call("Page.navigate", {"url": f"http://127.0.0.1:{self.srv.server_address[1]}/tour"})
        self.until("document.getElementById('status')", "the page loads")

    def js(self, code):
        r = self.ws.call("Runtime.evaluate", {"expression": code, "returnByValue": True})["result"]
        if "exceptionDetails" in r:
            raise AssertionError(f"{code}: {r['exceptionDetails']}")
        return r["result"].get("value")

    def until(self, code, what, seconds=15):
        end = time.time() + seconds
        while time.time() < end:
            if self.js(f"!!({code})"):
                return
            time.sleep(0.05)
        raise AssertionError(f"waited {seconds} s: {what}; the page says {self.js('document.body.innerText')!r}")

    def says(self, start):
        self.until(f"document.getElementById('status').textContent.startsWith({json.dumps(start)})", start)

    def shown(self, sel):
        return self.js(f"document.querySelector({json.dumps(sel)}).getClientRects().length > 0")

    def test_it_switches_the_tour_on_once_and_offers_claude(self):
        self.open()
        self.says("Waiting")
        time.sleep(2.5)                                    # another look at the server: still one switch-on
        self.ws.call("Page.reload")                         # a browser restart or a woken tab: he may have finished the tour
        self.until("performance.getEntriesByType('navigation')[0].type === 'reload' && document.getElementById('status')", "the reload")
        self.says("Waiting")
        self.assertEqual(self.srv.posts, [("/tour", "application/json", {"on": True})])
        self.assertTrue(self.shown("#open"))
        self.assertEqual(self.js("var a = document.getElementById('open'); [a.textContent, a.href, a.target, a.rel]"),
                         ["Open Claude", "https://claude.ai/new", "_blank", "noopener"])
        self.assertEqual(self.js("document.getElementById('close').getAttribute('href')"), "/")
        words = self.js("document.querySelector('.pic').textContent")
        for part in ("93%", "Confidence in a good answer", "Price: 0.5x is half of Opus High"):
            self.assertIn(part, words)
        self.assertEqual(self.js("faults"), [])

    def test_a_message_seen_after_the_page_opened_says_it_works(self):
        self.open()
        self.says("Waiting")                               # 100 was already there: old messages do not count
        self.srv.state["seen"] = 200
        self.says("It works. Go back to Claude: the tour is in Relay\u2019s box.")
        time.sleep(2)
        self.assertFalse(self.shown("#fix"))               # TOUR_LATE has passed
        self.assertEqual(self.js("faults"), [])

    def test_paused(self):
        self.srv.state["paused"] = True
        self.open()
        self.says("Relay is paused.")

    def test_a_switch_on_that_fails_is_said(self):
        self.srv.post_status = 500
        self.open()
        self.says("Relay does not answer. Open Check Relay.")

    def test_the_fixes_come_after_a_while_and_fit_both_widths(self):
        for width, height in ((1920, 1080), (390, 844)):
            self.open(width, height)
            self.says("Waiting")
            self.assertFalse(self.shown("#fix"))
            self.until("!document.getElementById('fix').hidden", "the fixes")
            self.assertEqual(self.js("document.querySelectorAll('#fix li').length"), 2 if MAC else 3)
            self.assertFalse(self.js("document.documentElement.scrollWidth > innerWidth"))
            self.assertEqual(self.js("faults"), [])

    @unittest.skipIf(MAC, "no desktop part on a Mac")
    def test_a_desktop_only_person_is_sent_to_the_app(self):
        self.srv.state["parts"] = {"desk": True, "browser": False}
        self.open()
        self.says("Waiting")
        self.assertEqual(self.js("document.getElementById('first').textContent"), "Open the Claude app.")
        self.assertFalse(self.shown("#open"))
        self.assertFalse(self.shown("#note"))

    def test_no_part_brings_the_box(self):
        self.srv.state["parts"] = {"code": True, "desk": False, "browser": False}
        self.open()
        self.says("Waiting")
        self.assertTrue(self.shown("#note"))
        self.assertIn("The box comes with the browser", self.js("document.getElementById('note').textContent"))


if __name__ == "__main__":
    unittest.main()
