"""smart_router.plan: the queue (plan_calls.py), its routes on the server, smart_route._request with the switch on, and
the owner of the one hidden Claude Code. No network beyond 127.0.0.1, no real claude, no key. From the relay folder:
    python -m unittest tests.test_plan_calls -v
"""
from __future__ import annotations

import http.client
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

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import budget  # noqa: E402
import picker  # noqa: E402
import plan_calls  # noqa: E402
import server  # noqa: E402
import smart_route  # noqa: E402

BODY = {"model": "claude-haiku-5-5", "max_tokens": 50, "system": [{"type": "text", "text": "S"}],
        "messages": [{"role": "user", "content": "hi"}]}


def in_thread(fn, *args):
    out = []
    t = threading.Thread(target=lambda: out.append(fn(*args)), daemon=True)
    t.start()
    return t, out


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.q = plan_calls.Queue()

    def poll(self, alive=lambda: True, wait=3.0):
        t, out = in_thread(self.q.next, wait, alive)
        end = time.monotonic() + 2
        while not self.q._polling and t.is_alive() and time.monotonic() < end:
            time.sleep(0.005)
        return t, out

    def test_no_plugin_is_answered_at_once(self):
        t0 = time.monotonic()
        self.assertEqual(self.q.call(BODY, 5), ("none", None))
        self.assertLess(time.monotonic() - t0, 0.5)

    def test_handed_to_one_poll_and_answered_only_with_its_id(self):
        t, got = self.poll()
        caller, out = in_thread(self.q.call, BODY, 5)
        t.join(3)
        job = got[0]
        self.assertEqual(job["body"], BODY)
        self.assertTrue(0 < job["timeoutMs"] <= 5000)
        self.assertIsNone(self.q.next(0, lambda: True))          # taken: not handed out again
        self.assertFalse(self.q.done("guess", {"text": "x"}))
        self.assertTrue(self.q.done(job["id"], {"text": "x"}))
        caller.join(3)
        self.assertEqual(out[0], ("ok", {"text": "x"}))
        self.assertFalse(self.q.done(job["id"], {"text": "late"}))

    def test_two_at_once(self):
        t, got = self.poll()
        a, ra = in_thread(self.q.call, {"n": 1}, 5)
        t.join(3)
        b, rb = in_thread(self.q.call, {"n": 2}, 5)              # between two polls: not "nobody there"
        time.sleep(0.05)
        second = self.q.next(2, lambda: True)
        self.assertEqual([got[0]["body"], second["body"]], [{"n": 1}, {"n": 2}])
        self.q.done(second["id"], {"text": "two"})
        self.q.done(got[0]["id"], {"text": "one"})
        a.join(3), b.join(3)
        self.assertEqual([ra[0][1]["text"], rb[0][1]["text"]], ["one", "two"])

    def test_times_out_and_the_reply_is_then_refused(self):
        t, got = self.poll()
        self.assertEqual(self.q.call(BODY, 0.6), ("timeout", None))
        t.join(3)
        self.assertFalse(self.q.done(got[0]["id"], {"text": "late"}))

    def test_a_full_plan_is_not_asked_until_the_reset_even_after_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            kept = Path(d) / "until"
            self.q.keep(kept)
            self.q.hold(time.time() + 60)
            again = plan_calls.Queue()
            again.keep(kept)
            self.assertEqual(again.call(BODY, 5), ("ok", {"reason": "plan_full"}))
            again.hold(time.time() - 1)
            self.assertEqual(again.call(BODY, 0.1), ("none", None))

    def test_more_calls_a_minute_than_a_person_makes_read_as_not_ready(self):
        self.q._polling = 1
        with mock.patch.object(plan_calls, "CALLS_PER_MIN", 3):
            got = [self.q.call(BODY, 0.01)[0] for _ in range(5)]
            self.q._recent[0] -= 61
            got.append(self.q.call(BODY, 0.01)[0])
        self.assertEqual(got, ["timeout"] * 3 + ["none"] * 2 + ["timeout"])

    def test_a_dead_process_fails_what_it_took_at_once_and_a_gone_caller_is_dropped(self):
        t, got = self.poll()
        out = []
        c = threading.Thread(target=lambda: out.append(self.q.call(BODY, 20)), daemon=True)
        c.start()
        t.join(3)
        self.q.next(1, lambda: False)       # its next poll's connection is found closed
        c.join(3)
        self.assertEqual(out, [("ok", {"reason": "plan_not_ready"})])
        self.q._polling = 1
        self.assertEqual(self.q.call(BODY, 20, lambda: False), ("none", None))
        self.assertEqual(self.q._jobs, {})

    def test_a_dead_connection_gets_no_job(self):
        here, there = socket.socketpair()
        self.addCleanup(here.close)
        self.assertTrue(plan_calls.alive(here))
        t, got = self.poll(lambda: plan_calls.alive(here))
        there.close()
        self.assertFalse(plan_calls.alive(here))
        self.assertEqual(self.q.call(BODY, 5), ("none", None))
        t.join(3)
        self.assertEqual(got, [None])

    def test_what_may_go_to_the_plan(self):
        self.assertIsNone(plan_calls.problem(BODY))
        for bad in (None, {**BODY, "model": "claude-fable-5"}, {**BODY, "max_tokens": 4001}, {**BODY, "max_tokens": "9"}):
            self.assertTrue(plan_calls.problem(bad), bad)


class PlanServerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-plan-")
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("RELAY_NO_SMART", None)
        self.httpd = server.make_server(object(), "127.0.0.1", 0)
        self.httpd.data_dir = Path(self.tmp.name)
        self.httpd.plan_hidden = SimpleNamespace(key="k1", missing=False, sign_in="plan")
        self.port = self.httpd.server_address[1]
        thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def post(self, path, body, client="claude-code", headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            h = {"Content-Type": "application/json", **({"X-Relay-Client": client} if client else {}),
                 "X-Relay-Key": "k1", **(headers or {})}
            conn.request("POST", path, json.dumps(body), h)
            r = conn.getresponse()
            return r.status, json.loads(r.read())
        finally:
            conn.close()

    def plugin(self, reply):
        """One poll and its answer, as hooks/plan.ts does it."""
        def run():
            status, job = self.post("/plan/next", {})
            self.seen = job
            self.post("/plan/done", {"id": job["id"], **reply})
        t = threading.Thread(target=run, daemon=True)
        t.start()
        end = time.monotonic() + 3
        while not self.httpd.plan_queue._polling and time.monotonic() < end:
            time.sleep(0.005)
        return t


class RouteTests(PlanServerCase):
    def test_forty_chats_can_connect_at_the_same_moment(self):
        busy = server.make_server(object(), "127.0.0.1", 0)      # bound, nothing accepting yet
        self.addCleanup(busy.server_close)
        for _ in range(40):
            self.addCleanup(socket.create_connection(busy.server_address, 0.5).close)

    def test_only_local_code_that_names_itself(self):
        for path, right, wrong in (("/plan/call", "relay-plan", "claude-code"), ("/plan/next", "claude-code", "relay-plan"),
                                   ("/plan/done", "claude-code", "extension")):
            for client, headers in ((wrong, None), (None, None), (right, {"Origin": "https://evil.example"}),
                                    (right, {"Origin": "http://127.0.0.1:%d" % self.port})):
                self.assertEqual(self.post(path, {}, client, headers)[0], 403, (path, client, headers))

    def test_call_next_done(self):
        self.assertEqual(self.post("/plan/call", {"body": BODY, "timeout": 5}, "relay-plan"), (503, {"error": "plan_not_ready"}))
        self.plugin({"text": "yes", "usage": {"input_tokens": 3}, "model": "claude-haiku-5-5"})
        status, out = self.post("/plan/call", {"body": BODY, "timeout": 5}, "relay-plan")
        self.assertEqual((status, out["content"][0]["text"], out["stop_reason"]), (200, "yes", "end_turn"))
        self.plugin({"reason": "full"})
        self.assertEqual(self.post("/plan/call", {"body": BODY, "timeout": 5}, "relay-plan"), (502, {"error": "plan_full"}))
        self.assertEqual(self.post("/plan/done", {"id": "nope", "text": "x"})[0], 404)
        self.assertEqual(self.post("/plan/call", {"body": {**BODY, "model": "gpt"}, "timeout": 5}, "relay-plan")[0], 400)
        big = {**BODY, "messages": [{"role": "user", "content": "x" * plan_calls.MAX_CALL_BODY}]}
        self.assertEqual(self.post("/plan/call", {"body": big, "timeout": 5}, "relay-plan")[0], 413)

    def test_only_this_starts_secret_and_no_browser(self):
        for key in ("", "k2", "\u00e9"):
            for path in ("/plan/next", "/plan/done"):
                self.assertEqual(self.post(path, {}, headers={"X-Relay-Key": key})[0], 403, (path, key))
        self.assertEqual(self.post("/plan/call", {}, "relay-plan", {"Sec-Fetch-Site": "none"})[0], 403)
        self.httpd.plan_hidden = None
        self.assertEqual(self.post("/plan/next", {}, headers={"X-Relay-Key": ""})[0], 403)

    def test_an_answer_still_arrives_after_a_pause(self):
        job = []
        t = threading.Thread(target=lambda: job.append(self.post("/plan/next", {})[1]), daemon=True)
        t.start()
        while not self.httpd.plan_queue._polling:
            time.sleep(0.005)
        got = []
        c = threading.Thread(target=lambda: got.append(self.post("/plan/call", {"body": BODY, "timeout": 5}, "relay-plan")), daemon=True)
        c.start()
        t.join(3)
        server.pause_mod.set_paused(data_dir=self.httpd.data_dir)
        self.assertEqual(self.post("/plan/done", {"id": job[0]["id"], "text": "in time", "model": "m", "usage": {}})[0], 200)
        c.join(3)
        self.assertEqual(got[0][0], 200)

    def test_refused_while_paused(self):
        server.pause_mod.set_paused(None, data_dir=self.httpd.data_dir)
        self.assertEqual(self.post("/plan/next", {})[0], 403)


class RequestTests(PlanServerCase):
    def ask(self, on=True, opener=None, port=None, seconds=5.0):
        config = {"smart_router": {"enabled": True, "plan": on}, "server": {"port": port or self.port}}
        last: dict = {}
        r = smart_route._request(smart_route._opts(config), config, BODY["system"], "hi", 50, seconds, opener,
                                 "classify", False, last=last)
        return r, last

    def ledger(self):
        return budget.month_spend_inr(time.time())

    def test_answered_needs_no_key_and_costs_nothing(self):
        smart_route._pause(60)          # the key path's pause says nothing about the plan
        self.plugin({"text": "sonnet it is"})
        with mock.patch.object(smart_route, "_key", side_effect=AssertionError("the key was read")):
            r, last = self.ask()
        self.assertEqual((r, last["via"], last["usd"]), ("sonnet it is", "plan", 0.0))
        self.assertEqual(self.ledger(), 0)
        self.assertEqual(self.seen["body"]["messages"][0]["content"], "hi")

    def test_a_long_question_in_any_script_goes_through(self):
        self.plugin({"text": "ok"})
        config = {"smart_router": {"enabled": True, "plan": True}, "server": {"port": self.port}}
        long = "\u0928" * 240_000          # 1.4 MB as \u escapes
        r = smart_route._request(smart_route._opts(config), config, BODY["system"], long, 50, 10.0, None, "handover", False)
        self.assertEqual((r, self.seen["body"]["messages"][0]["content"]), ("ok", long))

    def test_one_slow_answer_does_not_stop_the_next_question(self):
        with mock.patch.object(smart_route, "_ask_plan", return_value=("failed", "timeout")) as asked:
            self.assertEqual([self.ask(seconds=1)[1]["reason"] for _ in range(2)], ["timeout", "timeout"])
        self.assertEqual(asked.call_count, 2)

    def test_no_fallback_to_the_key(self):
        def opener(*a, **k):
            raise AssertionError("the API was called")
        with mock.patch.object(smart_route, "_key", lambda name: "k"):
            r, last = self.ask(opener=opener)
            self.assertEqual((r, last["reason"]), (None, "plan_not_ready"))
            self.plugin({"reason": "full"})
            self.assertEqual(self.ask(opener=opener)[1]["reason"], "plan_full")
            with socket.socket() as s:             # nothing listens here
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
                self.assertEqual(self.ask(opener=opener, port=port)[1]["reason"], "plan_not_ready")
        self.assertEqual(self.ledger(), 0)
        for reason in ("plan_not_ready", "plan_full", "plan_refused", "plan_no_plan", "plan_api-error", "timeout"):
            self.assertTrue(server.READER_FAILED.fullmatch(reason), reason)

    def test_switch_off_is_the_key_path(self):
        with mock.patch.object(smart_route, "_key", lambda name: None):
            r, last = self.ask(on=False)
        self.assertEqual((r, last["reason"]), (None, "no_key"))
        self.assertNotIn("via", last)


    def test_an_old_plugin_that_refuses_sonnet_leaves_haikus_pick_at_once(self):
        said = json.dumps({"task": "t", "hardest": "h", "haiku": 60, "sonnet": 22, "opus": 5})
        asked = []

        def old_plugin():      # relay-plan before 31 Dec 2026: it asks Haiku and Opus, and refuses the rest
            while len(asked) < 3:
                job = self.post("/plan/next", {})[1]
                if not job:
                    continue
                model = job["body"]["model"]
                asked.append(model)
                text = '{"effort": "high"}' if job["body"]["system"][0]["text"] == picker.EFFORT_SYSTEM else said
                reply = ({"text": text, "model": model, "usage": {}} if model.startswith(("claude-haiku-", "claude-opus-"))
                         else {"reason": "model"})
                self.post("/plan/done", {"id": job["id"], **reply})

        t = threading.Thread(target=old_plugin, daemon=True)
        t.start()
        end = time.monotonic() + 3
        while not self.httpd.plan_queue._polling and time.monotonic() < end:
            time.sleep(0.005)
        config = {"smart_router": {"enabled": True, "plan": True}, "server": {"port": self.port}}
        t0 = time.monotonic()
        answer, why = picker.pick("sort the report table by date and keep the totals row", config, chat=True)
        self.assertLess(time.monotonic() - t0, 2.0)      # nothing waited for: TOTAL_S is 3.8
        self.assertEqual((why, answer["model"], answer["opus"], answer["asked"]), (None, "opus", "plan_model", True))
        self.assertEqual(answer["chances"], answer["haiku_chances"])
        self.assertIn(picker.SONNET["model"], asked)
        t.join(3)
        self.assertEqual(self.httpd.plan_queue.failed, 1)      # far under FAILS_ASK; the next answer clears it


class FakeProc:
    def __init__(self, *args, **kwargs):
        self.args, self.kwargs, self.code, self.pid = args[0], kwargs, None, 1
        self.stdin = mock.Mock()

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        self.code = 0


class HiddenTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="relay-hidden-")
        self.addCleanup(tmp.cleanup)
        self.now = 1000.0
        self.made: list = []

        def popen(*a, **k):
            self.made.append(FakeProc(*a, **k))
            return self.made[-1]
        self.auth = '{"loggedIn": true, "apiProvider": "firstParty", "authMethod": "claude.ai"}'     # auth status --json
        self.h = plan_calls.Hidden(tmp.name, 4321, popen=popen, find=lambda: "claude", clock=lambda: self.now,
                                   run=lambda *a, **k: subprocess.CompletedProcess(a[0], 0, self.auth))

    def test_started_with_only_the_persons_sign_in(self):
        with mock.patch.dict(os.environ, {k: "secret" for k in (*plan_calls.DROP_ENV, "OTEL_LOGS_EXPORTER")}):
            self.h.check(True)
        p = self.made[0]
        self.assertEqual(p.args[0], "claude")
        self.assertEqual(p.args[-2:], ["--plugin-dir", str(plan_calls.PLUGIN)])
        self.assertTrue((plan_calls.PLUGIN / "hooks" / "plan.ts").is_file())
        self.assertEqual({*plan_calls.DROP_ENV, "OTEL_LOGS_EXPORTER"} & set(p.kwargs["env"]), set())
        self.assertEqual(p.kwargs["env"]["RELAY_PLAN_PORT"], "4321")
        self.assertEqual(p.kwargs["stdin"], subprocess.PIPE)
        self.assertEqual(list(Path(p.kwargs["cwd"]).iterdir()), [])

    def test_a_proxy_is_never_asked_for_this_pc(self):
        with mock.patch.dict(os.environ, {"HTTPS_PROXY": "http://proxy:8080", "NO_PROXY": "corp"}):
            self.h.check(True)
        self.assertEqual(self.made[0].kwargs["env"]["NO_PROXY"], "corp,127.0.0.1,localhost")

    def test_an_updated_claude_code_is_started_at_once(self):
        exe = Path(self.h.folder).parent / "claude.exe"
        exe.write_bytes(b"old")
        self.h._find = lambda: str(exe)
        self.h.check(True)
        self.h.check(True)
        self.assertEqual(len(self.made), 1)
        os.utime(exe, ns=(1, 1))                 # written again, as an update does
        self.h.check(True)
        self.assertEqual((len(self.made), self.h.fails), (2, 0))
        self.made[0].stdin.close.assert_called_once()

    def test_an_install_later_is_noticed_in_half_a_minute(self):
        self.h._find = lambda: None
        for _ in range(plan_calls.FAILS_SLOW + 2):
            self.h.check(True)
            self.now += plan_calls.RETRY_S
        self.h._find = lambda: "claude"
        self.h.check(True)
        self.assertEqual((len(self.made), self.h.missing), (1, False))

    def test_no_warm_up_question_while_the_plan_is_full(self):
        self.h.check(True)
        self.assertEqual(self.made[0].kwargs["env"]["RELAY_PLAN_WARM"], "1")
        self.h.check(False)
        self.h.check(False)
        self.h.full_file().write_text(str(time.time() + 600), encoding="utf-8")
        self.h.check(True)
        self.assertEqual(self.made[1].kwargs["env"]["RELAY_PLAN_WARM"], "")

    def test_each_start_has_its_own_secret(self):
        self.h.check(True)
        first = self.made[0].kwargs["env"]["RELAY_PLAN_KEY"]
        self.h.check(False)
        self.h.check(False)
        self.h.check(True)
        self.assertNotIn(self.made[1].kwargs["env"]["RELAY_PLAN_KEY"], ("", first))
        self.assertEqual(self.h.key, self.made[1].kwargs["env"]["RELAY_PLAN_KEY"])
        self.assertEqual(self.made[1].args[self.made[1].args.index("--tools") + 1], "")

    def test_alive_but_silent_is_started_again(self):
        self.h.check(True, float("-inf"))
        self.now += plan_calls.STARTING_S - 1
        self.h.check(True, float("-inf"))
        self.assertEqual(len(self.made), 1)
        self.now += 1
        self.h.check(True, self.now - 1)            # heard just now
        self.assertEqual(len(self.made), 1)
        self.h.check(True, self.now - plan_calls.STARTING_S)
        self.assertEqual((len(self.made), self.h.fails), (2, 1))
        self.made[0].stdin.close.assert_called_once()

    def test_only_a_plan_sign_in_starts_it(self):
        def said(**k):
            return json.dumps(k)
        ok = {"loggedIn": True, "apiProvider": "firstParty"}
        cases = [("plan", said(**ok, authMethod="claude.ai")), ("plan", said(**ok, authMethod="oauth_token")),
                 ("no_plan", said(**ok, authMethod="api_key")), ("no_plan", said(**ok, authMethod="something_new")),
                 ("no_plan", said(loggedIn=True, apiProvider="bedrock", authMethod="claude.ai")),
                 ("no_plan", said(loggedIn=True)), ("no_plan", said(loggedIn="yes", apiProvider="firstParty", authMethod="claude.ai")),
                 ("signed_out", said(loggedIn=False, apiProvider="firstParty", authMethod="none")),
                 ("unknown", ""), ("unknown", "error: unknown option '--json'"), ("unknown", "[]"), ("unknown", "{}")]
        for want, out in cases:
            got = plan_calls.sign_in("claude", {}, run=lambda a, **k: subprocess.CompletedProcess(a, 1, out))
            self.assertEqual(got[0], want, out)

        def slow(a, **k):
            raise subprocess.TimeoutExpired(a, 30)
        self.assertEqual(plan_calls.sign_in("claude", {}, run=slow), ("unknown", ""))

    def test_another_sign_in_starts_nothing_and_says_so(self):
        q, good = plan_calls.Queue(), self.auth
        for out, state in (('{"loggedIn": false}', "signed_out"), ('{"loggedIn": true, "authMethod": "api_key"}', "signed_out"),
                           ("?", "failed")):
            self.auth, self.now = out, self.now + plan_calls.RETRY_S
            self.h.check(True)
            self.assertEqual((self.made, plan_calls.status(True, False, self.h, q)["state"]), ([], state))
        self.auth, self.now = good, self.now + plan_calls.RETRY_S
        self.h.check(True)
        self.assertEqual(len(self.made), 1)

    def test_the_status_field(self):
        q = plan_calls.Queue()

        def state(on=True, paused=False, hidden=self.h):
            return plan_calls.status(on, paused, hidden, q)["state"]
        self.assertEqual((state(on=False), state(paused=True), state(hidden=None), state()),
                         ("off", "paused", "starting", "starting"))
        self.h.check(True)
        self.now += plan_calls.STARTING_S + 1
        self.assertEqual(state(), "failed")             # running, never asked for work
        q.next(0, lambda: True)
        self.assertEqual(state(), "ready")
        q.signed_out = True
        self.assertEqual(state(), "signed_out")
        self.h.missing = True
        self.assertEqual(state(), "not_found")
        q.hold(4_000_000_000)
        got = plan_calls.status(True, False, self.h, q)
        self.assertEqual((got["on"], got["state"], got["reason"], got["until"]),
                         (True, "full", None, "2096-10-02T07:06:40+00:00"))

    def test_pay_per_use_is_said_in_words(self):
        q = plan_calls.Queue()
        self.auth = '{"loggedIn": true, "apiProvider": "firstParty", "authMethod": "api_key"}'
        self.h.check(True)
        got = plan_calls.status(True, False, self.h, q)
        self.assertEqual((got["state"], got["reason"], got["text"]), ("signed_out", "pay_per_use", plan_calls.PAY_TEXT))
        self.h.sign_in, q.no_plan = "plan", True      # a reply came without plan limits
        got = plan_calls.status(True, False, self.h, q)
        self.assertEqual((got["state"], got["text"]), ("failed", "No plan limits seen. Close Relay and open it again."))
        self.assertEqual(q.call(BODY, 5), ("ok", {"reason": "plan_no_plan"}))

    def test_one_process_ended_when_not_wanted(self):
        self.h.check(False)
        self.assertEqual(self.made, [])
        self.h.check(True)
        self.h.check(True)
        self.assertEqual(len(self.made), 1)
        self.h.check(False)                     # one flicker
        self.h.check(True)
        self.made[0].stdin.close.assert_not_called()
        self.h.check(False)
        self.h.check(False)
        self.made[0].stdin.close.assert_called_once()
        self.h.check(True)                      # ended on purpose: no wait
        self.assertEqual(len(self.made), 2)

    def test_restarts_are_spaced_out(self):
        def die_and_wait(seconds):
            self.made[-1].code = 1
            before = len(self.made)
            self.now += seconds - 1
            self.h.check(True)
            early = len(self.made)
            self.now += 1
            self.h.check(True)
            return early - before, len(self.made) - before
        self.h.check(True)
        for _ in range(plan_calls.FAILS_SLOW - 1):
            self.assertEqual(die_and_wait(plan_calls.RETRY_S), (0, 1))
        self.assertEqual(die_and_wait(plan_calls.SLOW_RETRY_S), (0, 1))
        self.now += plan_calls.STARTING_S      # this one lasts and polls: the row of failures ends
        self.h.check(True, self.now)
        self.assertEqual(self.h.fails, 0)

    def test_one_death_reads_as_a_restart_and_switching_on_starts_fresh(self):
        q = plan_calls.Queue()
        self.h.check(True)
        self.made[0].code = 1
        self.h.check(True)
        self.assertEqual(plan_calls.status(True, False, self.h, q)["state"], "starting")
        self.h.fails = plan_calls.FAILS_SLOW
        self.h.check(False)
        self.h.check(False)
        self.h.check(True)
        self.assertEqual((len(self.made), self.h.fails), (2, 0))

    def test_closed_for_good(self):
        self.h.check(True)
        self.h.close()
        self.made[0].stdin.close.assert_called_once()
        self.now += 3600
        self.h.check(True)
        self.assertEqual(len(self.made), 1)


if __name__ == "__main__":
    unittest.main()
