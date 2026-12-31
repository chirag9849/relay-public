"""What a person sees of each plan state, and "Sign in to Claude": a fake claude and fake windows, no real sign-in.
The page test needs a Chromium browser and skips without one; RELAY_SHOTS=folder saves its pictures. From relay/:
    python -m unittest tests.test_plan_state -v
"""
from __future__ import annotations

import base64
import http.client
import http.server
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import config_file
import plan_calls
import server
import tray
from tests.test_plan_calls import FakeProc
from tests.test_tour_page import TourPage

RELAY = Path(__file__).resolve().parents[1]


def auth(tier="max", method="claude.ai", logged=True):
    return json.dumps({"loggedIn": logged, "apiProvider": "firstParty", "authMethod": method,
                       "email": "a@example.com", "orgId": "org-a", "subscriptionType": tier})


class Claude:
    """A Hidden with a fake claude: what `auth status` and `--version` say, and every process it starts."""
    def __init__(self, folder):
        self.auth, self.version, self.made, self.ran = auth(), "2.1.300", [], []
        self.now = time.monotonic() - 1e6      # always behind the queue's real clock, also on a computer just started
        self.h = plan_calls.Hidden(folder, 4321, popen=self.popen, find=lambda: "/opt/the claude/claude",
                                   clock=lambda: self.now, run=self.run)
        self.q = plan_calls.Queue()

    def popen(self, *a, **k):
        self.made.append(FakeProc(*a, **k))
        return self.made[-1]

    def run(self, cmd, **k):
        self.ran.append(cmd[1:])
        out = f"{self.version} (Claude Code)" if cmd[1] == "--version" else self.auth
        return subprocess.CompletedProcess(cmd, 0, out, "")

    def turn(self, seconds=0):
        self.now += seconds
        self.q._polled = time.monotonic()
        plan_calls.turn(self.h, self.q, True)

    def status(self):
        return plan_calls.status(True, False, self.h, self.q)


class StateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="relay-state-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.c = Claude(self.dir)

    def test_pay_per_use_says_so_and_offers_the_sign_in(self):       # D2
        self.c.auth = auth(method="api_key")
        self.c.turn()
        got = self.c.status()
        self.assertEqual((got["state"], got["text"], got["button"], got["ask"]),
                         ("signed_out", plan_calls.PAY_TEXT, "Sign in to Claude", plan_calls.SIGN_ASK))
        self.assertEqual(tray.tip_text(False, got), "Relay: " + plan_calls.PAY_TEXT)
        self.assertEqual(plan_calls.PAY_TEXT, "Claude Code is signed in to a paid API account. Relay needs a Claude plan.")

    def test_the_sign_in_opens_once_in_a_window_and_is_waited_for_by_nobody(self):       # D3
        self.c.auth = auth(logged=False)
        self.c.turn()
        self.assertEqual((self.c.status()["button"], self.c.status()["ask"]), ("Sign in to Claude", None))
        self.assertTrue(self.c.h.open_sign_in("win32"))
        self.assertTrue(self.c.h.open_sign_in("win32"))          # never twice at once
        [window] = self.c.made
        self.assertEqual(window.args, ["/opt/the claude/claude", "auth", "login", "--claudeai"])
        self.assertEqual(window.kwargs["creationflags"], getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        self.assertNotIn("stdin", window.kwargs)                 # the window's own: the person can paste a code
        self.assertNotIn("ANTHROPIC_API_KEY", window.kwargs["env"])
        got = self.c.status()
        self.assertEqual((got["text"], got["button"]), (plan_calls.SIGNING_TEXT, None))
        window.code, self.c.auth = 0, auth()                     # signed in, the window closed
        self.c.turn(1)                                           # no 30 s wait
        self.assertEqual(len(self.c.made), 2)
        self.assertEqual(self.c.status()["state"], "ready")

    def test_on_a_mac_the_sign_in_runs_in_terminal(self):            # D3
        self.assertTrue(self.c.h.open_sign_in("darwin"))
        [opened] = self.c.made
        script = self.c.h.folder / "sign-in.command"
        self.assertEqual(opened.args, ["/usr/bin/open", "-a", "Terminal", str(script)])
        self.assertIn("exec '/opt/the claude/claude' auth login --claudeai", script.read_text(encoding="utf-8"))
        self.assertTrue(self.c.h.signing())                      # Terminal has not run it yet
        self.c.now += plan_calls.OPENING_S
        self.assertFalse(self.c.h.signing())

    def test_a_failed_state_is_not_shown_as_on(self):                # D4
        self.c.auth = ""
        self.c.turn()
        self.assertEqual(tray.tip_text(False, self.c.status()),
                         "Relay: Claude Code did not start. Update it, then open Relay again.")

    def test_a_free_account_is_refused_in_plain_words(self):         # D5
        self.c.auth = auth("free")
        self.c.turn()
        got = self.c.status()
        self.assertEqual((got["state"], got["text"], got["button"], self.c.made),
                         ("signed_out", plan_calls.FREE_TEXT, "Sign in to Claude", []))
        self.c.auth = auth("pro")                                # paid later: it starts by itself
        self.c.turn(plan_calls.RETRY_S)
        self.assertEqual(self.c.status()["state"], "ready")

    def test_the_mac_app_starts_a_closed_server(self):               # D1
        script = (RELAY.parent / "relay-pack" / "mac" / "RelayApp.applescript").read_text(encoding="utf-8")
        self.assertIn('if choice is "Start Relay" and not isAnswering() then', script)
        self.assertIn("launchctl kickstart gui/$(/usr/bin/id -u)/com.relay.server", script)

    def test_the_icon_offers_the_sign_in_and_asks_before_another_account(self):       # D3, D7
        signed, asked = [], []
        self.c.auth = auth(method="api_key")
        self.c.turn()
        icon = tray._Icon(self.dir, None, None, plan=self.c.status, sign_in=lambda: signed.append(1))
        icon.sign(ask=lambda text, yes: asked.append(text))      # says no
        self.assertEqual((signed, asked), ([], [plan_calls.SIGN_ASK]))
        icon.sign(ask=lambda text, yes: True)
        self.assertEqual(signed, [1])
        self.c.auth = auth()
        self.c.turn(plan_calls.RETRY_S)
        self.assertEqual(icon.sign_button(), {})                 # signed in: no item in the menu

    def answer(self, result, wait=0.5):
        """One question, answered by a stand-in plugin with `result` (None: not answered in time)."""
        def plugin():
            job = self.c.q.next(2, lambda: True)
            if result and job:
                self.c.q.done(job["id"], result)
        t = threading.Thread(target=plugin, daemon=True)
        t.start()
        time.sleep(0.05)
        before = self.c.q.good
        got = self.c.q.call({}, wait)
        t.join(3)
        self.c.q._polled = time.monotonic()
        if self.c.q.good != before:
            self.c.q.good = self.c.now          # stamped with the test's clock, as the window's click is
        return got

    def test_the_servers_round_keeps_the_count_of_unanswered_questions(self):
        class Stop(BaseException):
            pass

        def rounds(on):
            httpd = mock.Mock(server_address=("127.0.0.1", 1), plan_queue=plan_calls.Queue())
            httpd.plan_queue.failed = 8
            seen, loops = [], []

            def sleep(_):
                if len(seen) == 2:
                    raise Stop

            with mock.patch.object(server, "_main_copy", lambda h: True), \
                    mock.patch.object(server.plan_calls, "Hidden"), \
                    mock.patch.object(server.plan_calls, "turn", lambda h, q, wanted: seen.append(q.failed)), \
                    mock.patch.object(server.relay_core, "load_config", lambda: {"smart_router": {"plan": on}}), \
                    mock.patch.object(server, "time", SimpleNamespace(sleep=sleep)), \
                    mock.patch.object(server.threading, "Thread",
                                      lambda target, **k: SimpleNamespace(start=lambda: loops.append(target))):
                server.start_plan(httpd, self.dir)
                with self.assertRaises(Stop):
                    loops[0]()
            return seen

        self.assertEqual(rounds(True), [8, 8])
        self.assertEqual(rounds(False), [0, 0])          # switched off and on again starts fresh

    def test_a_refused_sign_in_is_said_until_an_answer_comes(self):
        refused = {"reason": "plan_signed_out"}           # `auth status` still says signed in

        def shown():
            got = self.c.status()
            return got["state"], got["button"], got["ask"]

        said = ("signed_out", plan_calls.SIGN_IN, plan_calls.SIGN_ASK)
        self.c.turn()
        self.answer(refused)
        self.c.turn(plan_calls.STARTING_S)               # a fresh claude, which cannot know yet
        self.assertEqual((shown(), len(self.c.made)), (said, 2))
        self.c.turn(plan_calls.STARTING_S)
        self.assertEqual(len(self.c.made), 2)            # once for each refusal, not for ever
        self.answer({"reason": "plan_api-error"})
        self.assertEqual(shown(), said)
        self.answer({"text": "ok"})
        self.assertEqual(shown()[0], "ready")
        self.answer(refused)
        self.c.h.open_sign_in("win32")
        window = self.c.made[-1]
        window.code = 1                                  # closed without signing in
        self.c.turn(1)
        self.assertEqual(shown(), said)
        self.c.h.open_sign_in("win32")
        self.c.made[-1].code = 0
        self.c.turn(1)
        self.assertEqual(shown()[0], "ready")

    def test_a_sign_in_window_left_open_is_not_waited_for(self):
        self.c.turn()
        self.answer({"text": "ok"})                      # before the click: says nothing of the new sign-in
        self.c.turn(1)
        self.c.h.open_sign_in("win32")
        self.c.turn(1)
        self.assertEqual(self.c.status()["text"], plan_calls.SIGNING_TEXT)
        self.c.turn(600)
        got = self.c.status()
        self.assertEqual((got["state"], got["button"]), ("ready", plan_calls.SIGN_OTHER))
        self.c.h.open_sign_in("win32")
        self.assertEqual(self.c.status()["text"], plan_calls.SIGNING_TEXT)
        self.c.turn(1)
        self.answer({"text": "ok"})
        self.c.turn(1)
        self.assertEqual(self.c.status()["button"], plan_calls.SIGN_OTHER)

    def test_three_questions_unanswered_in_a_row_is_not_ready(self):
        self.c.turn()

        def ask(result):
            def plugin():
                job = self.c.q.next(2, lambda: True)
                if result:
                    self.c.q.done(job["id"], result)
            t = threading.Thread(target=plugin, daemon=True)
            t.start()
            time.sleep(0.05)
            self.c.q.call({}, 0.5 if result else 0.4)
            t.join(3)

        failed = {"reason": "plan_api-error"}
        for result in (failed, None, {"reason": "plan_sonnet_full"}):       # a time limit counts, "full" does not
            ask(result)
        self.c.q._polled = time.monotonic()
        self.assertEqual(self.c.status()["state"], "ready")
        ask(failed)
        self.c.q._polled = time.monotonic()
        got = self.c.status()
        self.assertEqual((got["state"], got["reason"], got["text"], got["button"]),
                         ("failed", "not_answering", plan_calls.WHY["not_answering"], plan_calls.SIGN_OTHER))
        self.c.h.stop()                                  # a restart of the hidden claude keeps the count
        self.c.turn(plan_calls.RETRY_S)
        self.assertEqual(self.c.status()["state"], "failed")
        ask({"text": "ok"})                              # one good answer: healed
        self.c.q._polled = time.monotonic()
        self.assertEqual(self.c.status()["state"], "ready")

    def test_a_reply_without_plan_limits_says_so_and_is_not_retried(self):
        self.c.turn()
        self.c.q.no_plan = True
        got = self.c.status()
        self.assertEqual((got["state"], got["text"]), ("failed", "No plan limits seen. Close Relay and open it again."))
        self.c.turn(plan_calls.LOOK_S)
        self.assertEqual(self.c.q.call({}, 0.2), ("ok", {"reason": "plan_no_plan"}))

    def test_full_shows_the_day_and_a_clock_set_back_ends_it(self):
        self.c.turn()
        at = time.time()
        self.c.q.hold(at + 2 * 86400)
        day = plan_calls.datetime.fromtimestamp(at + 2 * 86400)
        self.assertIn(f"used up until {day:%a %H:%M}", tray.tip_text(False, self.c.status()))
        kept = self.c.h.full_file()
        with mock.patch.object(plan_calls.time, "time", lambda: at - 86400):       # the PC clock went back a day
            self.assertEqual(self.c.q.full_until(), 0.0)
            fresh = plan_calls.Queue()
            fresh.keep(kept)
            self.assertEqual(fresh.full_until(), 0.0)
        fresh = plan_calls.Queue()
        fresh.keep(kept)
        self.assertEqual(fresh.full_until(), at + 2 * 86400)

    @unittest.skipUnless(os.name == "nt", "a .cmd file")
    def test_a_time_limit_ends_an_old_npm_claude(self):
        cmd = self.dir / "claude.cmd"           # its child holds what cmd.exe was given, long after cmd.exe is ended
        cmd.write_text(f'@"{sys.executable}" -c "import time; time.sleep(8)"\n', encoding="ascii")
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            plan_calls.run_filed([str(cmd)], timeout=1, creationflags=plan_calls.NO_WINDOW)
        self.assertLess(time.monotonic() - started, 5)

    def test_a_broken_settings_file_spends_no_key_and_says_so(self):
        (self.dir / "config.json").write_text('{"smart_router": {"enabled": true}}', encoding="utf-8")
        (self.dir / "config.local.json").write_text("{ broken", encoding="utf-8")
        self.assertIs(config_file.load(self.dir, strict=False)["smart_router"]["plan"], True)
        broken = mock.Mock(side_effect=ValueError("broken"))
        httpd = mock.Mock(plan_hidden=None, plan_queue=plan_calls.Queue(), port_taken=False)
        with mock.patch.object(server.relay_core, "load_config", broken):
            got = server._plan_status(httpd, self.dir, False, True)
        self.assertEqual((got["state"], got["text"]),
                         ("failed", "Relay's settings file is broken. Fix or delete config.local.json."))

    def test_a_server_that_is_not_on_relays_port_says_so(self):
        httpd = mock.Mock(server_address=("127.0.0.1", 1), plan_queue=plan_calls.Queue(), plan_hidden=None)
        with mock.patch.dict(os.environ), mock.patch.object(server.relay_core, "load_config",
                                                             lambda: {"smart_router": {"plan": True}}):
            os.environ.pop("RELAY_NO_SHARED", None)
            os.environ.pop("RELAY_NO_SMART", None)
            self.assertIsNone(server.start_plan(httpd, self.dir))
            got = server._plan_status(httpd, self.dir, False, False)
        self.assertEqual((got["state"], got["text"]),
                         ("failed", "Another program is using Relay's port. Close it, then open Relay again."))

    def test_a_start_that_fails_is_said_on_screen_once_and_not_for_a_second_opening(self):
        busy = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(busy.close)
        port = busy.getsockname()[1]

        def start(mine=True):
            said = []

            def say(why):                                  # the box is open: the lock must be free by now
                self.assertFalse(server._already_running(self.dir))
                server._RUNNING_LOCK.pop().close()
                said.append(why)

            with mock.patch.object(tray, "say", say), mock.patch.object(server, "DATA_DIR", self.dir), \
                    mock.patch.object(server, "_main_port", lambda asked: mine), \
                    mock.patch.object(server.sys, "stderr", io.StringIO()):
                code = server.main(["--port", str(port), "--no-browser"])
            return code, said

        self.assertEqual(start(False), (1, []))      # a failed start is not 0: --keep tries again
        self.assertEqual(start(), (0, [server.PORT_TAKEN_TEXT]))      # something else holds the port
        self.assertFalse(server._already_running(self.dir))          # now this folder's server runs
        self.addCleanup(lambda: server._RUNNING_LOCK.pop().close())
        self.assertEqual(start(), (0, []))     # a second opening: --keep must not try again after Close Relay

    def test_an_old_claude_is_updated_and_said_so(self):             # D8
        self.c.version = "2.0.1"
        done = threading.Event()
        with mock.patch.object(plan_calls.claude_code_update, "ensure",
                               side_effect=lambda **k: done.wait(5)) as ensure:
            self.c.turn()
            got = self.c.status()
            self.assertEqual((got["state"], got["text"], self.c.made), ("failed", plan_calls.WHY["too_old"], []))
            done.set()
            self.c.h._updating.join(5)
            self.c.turn(plan_calls.RETRY_S)
            self.assertEqual(self.c.status()["text"], plan_calls.WHY["no_start"])   # it did not help
            self.assertEqual(ensure.call_count, 1)
            self.assertEqual(ensure.call_args.kwargs["elevate"]("x", None), "declined")    # never an admin question
            self.c.version = "2.1.300"
            self.c.turn(plan_calls.RETRY_S)
        self.assertEqual(self.c.status()["state"], "ready")


class RouteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="relay-state-route-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for patch in (mock.patch.object(server.relay_core, "get_key", lambda name: None),
                      mock.patch.object(server.relay_core, "load_config", lambda: {"smart_router": {"plan": True}})):
            patch.start()
            self.addCleanup(patch.stop)

        class Relay:
            def status(self):
                return {}

        self.httpd = server.make_server(Relay(), "127.0.0.1", 0)
        self.httpd.data_dir = self.dir
        self.httpd.get_ext_id = lambda: "abc"
        self.port = self.httpd.server_address[1]
        self.page = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def ask(self, method, path, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, b"{}" if method == "POST" else None,
                         {"Content-Type": "application/json", **{k.replace("_", "-"): v for k, v in headers.items()}})
            resp = conn.getresponse()
            return resp.status, resp.read().decode("utf-8")
        finally:
            conn.close()

    def test_only_this_pcs_own_page_may_open_the_sign_in(self):      # D3
        self.assertEqual(self.ask("POST", "/api/signin")[0], 404)    # a second server: no hidden claude, no window
        c = Claude(self.dir)
        self.httpd.plan_hidden = c.h
        for origin in ("https://example.com", f"http://127.0.0.1:{self.port + 1}", "null"):
            self.assertEqual(self.ask("POST", "/api/signin", Origin=origin)[0], 403)
        self.assertEqual(c.made, [])
        self.assertEqual(self.ask("POST", "/api/signin", Origin=self.page)[0], 200)
        self.assertEqual(len(c.made), 1)

    def test_the_email_reaches_this_pcs_page_and_window_only(self):       # D7
        c = Claude(self.dir)
        c.turn()
        self.httpd.plan_hidden = c.h

        def email(path="/api/status?account=1", **headers):
            status, raw = self.ask("GET", path, **headers)
            return status, "a@example.com" in raw

        self.assertEqual(email(), (200, True))
        self.assertEqual(email(Sec_Fetch_Site="same-origin"), (200, True))
        self.assertEqual(email("/api/status"), (200, False))                  # everyone else who reads the status
        for headers in ({"Origin": "chrome-extension://abc"}, {"Origin": "https://example.com"},
                        {"Sec_Fetch_Site": "cross-site"}, {"Host": "evil.example"}):
            with self.subTest(headers):
                self.assertFalse(email(**headers)[1])
        kept = "".join(p.read_text(encoding="utf-8") for p in self.dir.rglob("*") if p.is_file())
        self.assertNotIn("a@example.com", kept + repr(vars(c.h)))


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
        if self.path.startswith("/api/status"):
            self.reply(json.dumps({"plan": self.server.plan}).encode())
        elif self.path == "/":
            html = server.INDEX_PATH.read_text(encoding="utf-8")
            self.reply(html.encode(), "text/html; charset=utf-8", **{"Content-Security-Policy": server.csp_for(html)})
        else:
            self.send_error(404)

    def do_POST(self):
        self.server.posts.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        self.reply(b"{}")


class PageTests(unittest.TestCase):
    setUpClass = classmethod(TourPage.__dict__["setUpClass"].__func__)
    js, until = TourPage.js, TourPage.until

    def setUp(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        self.srv.posts = []
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def open(self, width, plan):
        self.srv.plan = plan
        target = self.dom.http_json(f"http://127.0.0.1:{self.debug}/json/new?about:blank", method="PUT")
        self.ws = self.dom.WS(target["webSocketDebuggerUrl"])
        self.addCleanup(self.dom.http_json, f"http://127.0.0.1:{self.debug}/json/close/{target['id']}")
        self.addCleanup(self.ws.close)
        self.ws.call("Emulation.setDeviceMetricsOverride",
                     {"width": width, "height": 500, "deviceScaleFactor": 1, "mobile": False})
        self.ws.call("Page.enable")
        self.ws.call("Page.navigate", {"url": f"http://127.0.0.1:{self.srv.server_address[1]}/"})
        self.until("document.getElementById('planBar') && !document.getElementById('planBar').hidden", "the line")
        self.assertTrue(self.js("document.documentElement.scrollWidth <= innerWidth"), "sideways scroll")
        folder = os.environ.get("RELAY_SHOTS")
        if folder:
            data = self.ws.call("Page.captureScreenshot")["result"]["data"]
            Path(folder, f"plan-{width}-{plan['state']}.png").write_bytes(base64.b64decode(data))

    def bar(self):
        return self.js("[...document.querySelectorAll('#planBar p, #planBar span, #planBar button')]"
                       ".filter(e => e.offsetParent).map(e => e.textContent)")

    def test_off_without_a_key_shows_use_my_plan(self):              # D6
        for width in (1920, 390):
            self.open(width, {"on": False, "state": "off", "has_key": False, "text": "Relay's own rules", "button": None})
            self.assertEqual(self.bar(), ["Relay's own rules", "Use my plan"])
        self.js("document.getElementById('planOn').click()")
        end = time.time() + 5
        while not self.srv.posts and time.time() < end:
            time.sleep(0.05)
        self.assertEqual(self.srv.posts, [("/api/plan", {"on": True})])

    def test_the_email_and_another_account(self):                    # D3, D7
        plan = {"on": True, "state": "ready", "has_key": False, "text": "Relay is using your Claude plan to choose models",
                "button": plan_calls.SIGN_OTHER, "ask": plan_calls.SIGN_ASK, "email": "a@example.com"}
        for width in (390, 1920):
            self.open(width, plan)
            self.assertEqual(self.bar(), ["Relay is using your Claude plan to choose models", "a@example.com", "Sign in with another account"])
        self.js("window.confirm = t => (window.asked = t, false); document.getElementById('planSign').click()")
        self.assertEqual((self.js("window.asked"), self.srv.posts), (plan_calls.SIGN_ASK, []))
        self.js("window.confirm = () => true; document.getElementById('planSign').click()")
        end = time.time() + 5
        while not self.srv.posts and time.time() < end:
            time.sleep(0.05)
        self.assertEqual(self.srv.posts, [("/api/signin", {})])


if __name__ == "__main__":
    unittest.main()
