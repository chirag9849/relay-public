"""The page's "does not start with your PC" line (web/index.html), in a headless browser against a stub server.

Needs a Chromium browser and skips without one. RELAY_SHOTS=folder also saves pictures at 1920 and 390 px.
"""
from __future__ import annotations

import base64
import http.server
import json
import os
import threading
import unittest
from pathlib import Path

import server
from tests.test_tour_page import TourPage

LINE = "Claude no longer starts with your PC. Relay is set up to work with it."
ASK = "Turn on Claude in the Startup apps list that opens."


class Stub(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, kind="application/json", **headers):
        self.send_response(200)
        for name, value in {"Content-Type": kind, "Content-Length": str(len(body)), **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.split("?")[0] == "/api/status":
            line = self.server.line
            self.reply(json.dumps({"startup": {"line": line, "button": "Turn it back on" if line else ""}}).encode())
        elif self.path == "/":
            html = server.INDEX_PATH.read_text(encoding="utf-8")
            self.reply(html.encode(), "text/html; charset=utf-8", **{"Content-Security-Policy": server.csp_for(html)})
        else:
            self.send_error(404)

    def do_POST(self):
        self.server.posts.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        self.reply(json.dumps({"done": False, "line": ASK}).encode())


class StartupLine(unittest.TestCase):
    setUpClass = classmethod(TourPage.__dict__["setUpClass"].__func__)
    js, until = TourPage.js, TourPage.until

    def setUp(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        self.srv.line, self.srv.posts = LINE, []
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def open(self, width):
        target = self.dom.http_json(f"http://127.0.0.1:{self.debug}/json/new?about:blank", method="PUT")
        self.ws = self.dom.WS(target["webSocketDebuggerUrl"])
        self.addCleanup(self.dom.http_json, f"http://127.0.0.1:{self.debug}/json/close/{target['id']}")
        self.addCleanup(self.ws.close)
        self.ws.call("Emulation.setDeviceMetricsOverride",
                     {"width": width, "height": 800, "deviceScaleFactor": 1, "mobile": False})
        self.ws.call("Page.enable")
        self.ws.call("Page.navigate", {"url": f"http://127.0.0.1:{self.srv.server_address[1]}/"})
        self.until("document.getElementById('startupBar') && !document.getElementById('startupBar').hidden", "the line")

    def picture(self, name):
        folder = os.environ.get("RELAY_SHOTS")
        if folder:
            data = self.ws.call("Page.captureScreenshot")["result"]["data"]
            Path(folder, name + ".png").write_bytes(base64.b64decode(data))

    def words(self):
        return self.js("document.getElementById('startupText').textContent")

    def test_one_click_then_done_by_itself(self):
        for width in (1920, 390):
            self.srv.line, self.srv.posts = LINE, []
            self.open(width)
            self.assertEqual(self.words(), LINE)
            self.assertLessEqual(self.js("document.documentElement.scrollWidth"), width)
            self.picture(f"off-{width}")
            self.js("document.getElementById('startupOn').click()")
            self.until(f"document.getElementById('startupText').textContent === {json.dumps(ASK)}", "what to do")
            self.assertEqual(self.srv.posts, [("/api/startup", {"on": True})])
            self.picture(f"asked-{width}")
            self.srv.line = ""      # the person switched it on in Windows
            self.until("document.getElementById('startupText').textContent === 'Done.'", "the line turns to Done", 20)
            self.picture(f"done-{width}")

    def test_not_now_lasts_until_the_next_opening(self):
        self.open(1920)
        self.js("document.getElementById('startupLater').click()")
        self.assertTrue(self.js("document.getElementById('startupBar').hidden"))
        self.ws.call("Page.reload")
        self.until("performance.getEntriesByType('navigation')[0].type === 'reload' && "
                   "document.getElementById('startupBar') && !document.getElementById('startupBar').hidden", "it is back")


if __name__ == "__main__":
    unittest.main()
