"""The first-use tour (web/tour.html): the page, the small GET behind its last step, and one run by real clicks.

The browser run needs a Chromium browser (run_dom_tests.default_browser) and skips without one. Nothing leaves this PC:
the server is this folder's own, on a free port, with an empty data folder and a made-up plan.
"""
from __future__ import annotations

import http.client
import importlib.util
import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import pause
import server

RELAY = Path(__file__).resolve().parent.parent


def dom_runner():
    spec = importlib.util.spec_from_file_location("relay_tour_dom_runner", RELAY / "ext" / "test" / "run_dom_tests.py")
    mod = importlib.util.module_from_spec(spec)
    old, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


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
    def test_the_page_carries_the_shipped_chip_and_only_its_own_scripts_may_run(self):
        r, html = self.ask("GET", "/tour")
        self.assertEqual(r.status, 200)
        self.assertNotIn("/*ext:", html)
        for name in ("content.js", "stopguard.js", "logic.js", "engine.js", "chip.css"):
            self.assertIn((RELAY / "ext" / name).read_text(encoding="utf-8"), html)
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


class Page:
    """One browser tab on the tour, driven by real mouse and key events."""

    def __init__(self, dom, port, url, width=1920, height=1080, dark=False, still=False):
        self.dom, self.port = dom, port
        self.target = dom.http_json(f"http://127.0.0.1:{port}/json/new?about:blank", method="PUT")
        self.ws = dom.WS(self.target["webSocketDebuggerUrl"])
        self.ws.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
        self.ws.call("Emulation.setEmulatedMedia", {"features": [
            {"name": "prefers-color-scheme", "value": "dark" if dark else "light"},
            {"name": "prefers-reduced-motion", "value": "reduce" if still else "no-preference"}]})
        self.ws.call("Page.enable")
        self.ws.call("Page.addScriptToEvaluateOnNewDocument", {"source":
            "window.TOUR_LATE = 1500; window.faults = []; addEventListener('error', function (e) { faults.push(e.message); });"
            "addEventListener('securitypolicyviolation', function (e) { faults.push('CSP ' + e.violatedDirective); });"})
        self.ws.call("Page.navigate", {"url": url})
        self.until("document.getElementById('head') && document.getElementById('head').textContent", "the tour starts")

    def js(self, code):
        r = self.ws.call("Runtime.evaluate", {"expression": code, "returnByValue": True, "awaitPromise": True})["result"]
        if "exceptionDetails" in r:
            raise AssertionError(f"{code}: {r['exceptionDetails'].get('exception', {}).get('description')}")
        return r["result"].get("value")

    def until(self, code, what, seconds=15):
        end = time.time() + seconds
        while time.time() < end:
            if self.js(f"!!({code})"):
                return
            time.sleep(0.05)
        raise AssertionError(f"waited {seconds} s: {what}; the guide says {self.js('document.body.innerText')[:300]!r}")

    def step(self, n):
        self.until(f"document.getElementById('count').textContent.startsWith('Step {n} ')", f"step {n}")

    def done(self):
        self.until("document.getElementById('count').textContent === 'Done'", "the tick")

    def next(self, n):
        """Done, then Next by hand: the tour never moves on by itself."""
        self.done()
        self.click("#skip")
        self.step(n)

    def middle(self, sel):
        """Its middle, once it stands still: a chip that has only just appeared is still being put in its place."""
        q, last = json.dumps(sel), None
        for _ in range(100):
            now = self.js(f"(function (e) {{ if (!e) return null; var r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})(document.querySelector({q}))")
            if now and now == last:
                return now
            last = now
            time.sleep(0.1)
        raise AssertionError(f"{sel} is not there or never stands still")

    def mouse(self, kind, x, y, down=False):
        self.ws.call("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left" if kind != "mouseMoved" or down else "none",
                                                  "buttons": 1 if down else 0, "clickCount": 0 if kind == "mouseMoved" else 1})

    def click(self, sel):
        x, y = self.middle(sel)
        self.mouse("mouseMoved", x, y)
        self.mouse("mousePressed", x, y, True)
        self.mouse("mouseReleased", x, y)

    def slide_up(self, sel):
        x, y = self.middle(sel)
        self.mouse("mousePressed", x, y, True)
        for d in range(4, 41, 4):
            self.mouse("mouseMoved", x, y - d, True)
        self.mouse("mouseReleased", x, y - 40)

    def write(self, text):
        self.ws.call("Input.insertText", {"text": text})

    def key(self, name, code=None, vk=0, text=None, shift=False):
        k = {"key": name, "code": code or name, "windowsVirtualKeyCode": vk, "modifiers": 8 if shift else 0}
        self.ws.call("Input.dispatchKeyEvent", {**k, "type": "keyDown", **({"text": text} if text else {})})
        self.ws.call("Input.dispatchKeyEvent", {**k, "type": "keyUp"})

    def tab_to(self, sel, most=60):
        self.until(f"document.querySelector({json.dumps(sel)})", sel)
        for _ in range(most):
            if self.js(f"!!document.activeElement && document.activeElement.matches({json.dumps(sel)})"):
                return
            self.key("Tab", vk=9)
        raise AssertionError(f"Tab never reached {sel}")

    def enter(self):
        self.key("Enter", vk=13, text="\r")

    def close(self):
        self.ws.close()
        self.dom.http_json(f"http://127.0.0.1:{self.port}/json/close/{self.target['id']}")


class ByHand(Base):
    """The whole tour as a new person does it: mouse on a wide window, then keys only on a phone-sized one."""

    @classmethod
    def setUpClass(cls):
        cls.dom = dom_runner()
        exe = cls.dom.default_browser()
        if not exe or not (Path(exe).is_file() or shutil.which(exe)):
            raise unittest.SkipTest("no Chromium browser here")
        cls.work = Path(tempfile.mkdtemp(prefix="relay-tour-browser-"))
        cls.addClassCleanup(shutil.rmtree, cls.work, True)
        cls.debug = cls.dom.free_port()
        proc = None
        cls.addClassCleanup(lambda: cls.dom.stop_browser(proc, cls.work))
        proc = cls.dom.start_browser(exe, cls.work, cls.debug)

    def open(self, **kw):
        p = Page(self.dom, self.debug, f"http://127.0.0.1:{self.port}/tour", **kw)
        self.addCleanup(p.close)
        return p

    def test_the_whole_tour_with_the_mouse(self):
        p = self.open()
        p.step(1)
        p.click("#draft")
        p.write("Write a short poem for my sister")
        p.next(2)
        p.click("#relay-chip .relay-rec")
        p.done()
        self.assertEqual(p.js("document.getElementById('picker').textContent"), "Haiku Medium")
        p.next(3)
        p.until("document.querySelector('#relay-chip .relay-rec') && PRACTICE.rec.model === 'opus'", "the pick moves to Opus")
        p.click("#relay-chip .relay-grid tr:nth-child(4) td:nth-child(3) button")
        p.done()
        self.assertEqual(p.js("document.getElementById('picker').textContent"), "Sonnet High")
        p.next(4)
        p.click('[data-testid="chat-input-send"]')
        p.click('[data-testid="stop-button"]')
        p.until("document.documentElement.getAttribute('data-relay-hatch') === 'shake'", "the glass shakes")
        self.assertTrue(p.js("PRACTICE.stopping()"))                 # a click never stopped the answer
        time.sleep(0.4)
        p.slide_up('[data-testid="stop-button"]')
        p.next(5)
        p.click(".relay-hz-btn")
        p.click("#relay-human .relay-human-main")
        p.until("!document.getElementById('gpt').hidden", "ChatGPT opens")
        p.click("#use")
        p.next(6)
        p.click(".relay-info-btn")
        p.next(7)
        p.until("!document.getElementById('fix').hidden", "the usual fixes when nothing arrives")
        self.assertGreaterEqual(p.js("document.querySelectorAll('#fix li').length"), 2)
        self.ask("POST", "/route", {"text": "hello there", "first": True})
        p.until("document.getElementById('head').textContent === 'It works'", "the page notices the message")
        self.assertEqual(p.js("JSON.parse(localStorage.relayTour).done"), True)
        self.assertEqual(p.js("faults"), [])

    def test_keys_only_back_skip_and_a_reload_on_a_phone(self):
        p = self.open(width=390, height=844, still=True)
        p.js("localStorage.clear()")
        p.ws.call("Page.reload")
        time.sleep(0.5)
        p.step(1)
        self.assertEqual(p.js("document.activeElement.id"), "draft")
        p.write("hello")
        p.done()
        p.tab_to("#skip")
        p.enter()
        p.step(2)
        p.tab_to("#relay-chip .relay-rec")
        p.enter()
        p.done()
        p.tab_to("#skip")
        p.enter()
        p.step(3)
        p.ws.call("Page.reload")                                     # in the middle: the same step again
        time.sleep(0.5)
        p.step(3)
        p.tab_to("#back")
        p.enter()
        p.step(2)
        for n in (3, 4):
            p.tab_to("#skip")
            p.enter()
            p.step(n)
        p.tab_to('[data-testid="chat-input-send"]')
        p.enter()
        p.until("PRACTICE.stopping()", "the answer runs")
        for _ in range(5):
            p.key("Escape", vk=27)
        p.done()
        p.tab_to("#skip")
        p.enter()
        p.step(5)
        p.tab_to(".relay-hz-btn")
        p.enter()
        p.tab_to("#relay-human .relay-human-main")
        p.enter()
        p.until("document.activeElement.id === 'use'", "the cursor goes to the ChatGPT page")
        p.enter()
        p.done()
        p.tab_to("#skip")
        p.enter()
        p.step(6)
        p.tab_to(".relay-info-btn")
        p.enter()
        p.done()
        self.assertFalse(p.js("document.documentElement.scrollWidth > innerWidth"))
        self.assertEqual(p.js("faults"), [])

    def test_the_box_steps_go_when_no_part_brings_the_box(self):
        (self.data / "parts.json").write_text(json.dumps({"parts": {"code": True, "desk": False, "browser": False}}), encoding="utf-8")
        p = self.open()
        self.assertEqual(p.js("document.querySelectorAll('#rail li').length"), 4)
        p.click("#quit")
        p.until("location.pathname === '/'", "Skip the tour leads to the Relay page")

    def test_a_message_that_needs_opus_does_not_get_stuck_on_the_pick(self):
        p = self.open()
        p.click("#draft")
        p.write("My landlord will not return my deposit. What are my rights, and what should I write to him?")
        p.next(2)
        self.assertEqual(p.js("PRACTICE.rec.model"), "opus")
        p.click("#relay-chip .relay-rec")
        p.done()
        self.assertEqual(p.js("document.getElementById('picker').textContent"), "Opus High")

    def test_the_last_step_sends_a_desktop_only_person_to_the_app(self):
        (self.data / "parts.json").write_text(json.dumps({"parts": {"desk": True, "browser": False}}), encoding="utf-8")
        p = self.open()
        p.js("localStorage.relayTour = JSON.stringify({step: 6})")
        p.ws.call("Page.reload")
        time.sleep(0.5)
        p.step(7)
        self.assertTrue(p.js("document.getElementById('claude').hidden"))
        self.assertIn("Claude app", p.js("document.getElementById('say').textContent"))


if __name__ == "__main__":
    unittest.main()
