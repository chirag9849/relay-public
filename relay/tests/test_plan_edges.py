"""smart_router.plan, the edges test_plan_calls.py leaves out: many callers at once, an answer that comes after its caller
gave up, the hidden Claude Code dying (with a question open, and many times in a row), the server closing with a question
open, oversized and non-JSON bodies, callers that must be refused, and "plan full" followed by "allowed again".
No network beyond 127.0.0.1, no real claude, no key. From the relay folder:
    python -m unittest tests.test_plan_edges -v
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import sys
import subprocess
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

import plan_calls  # noqa: E402
import server  # noqa: E402
import smart_route  # noqa: E402

BODY = {"model": "claude-haiku-5-5", "max_tokens": 50, "system": [{"type": "text", "text": "S"}],
        "messages": [{"role": "user", "content": "hi"}]}


def ask_body(tag: str) -> dict:
    return {**BODY, "messages": [{"role": "user", "content": tag}]}


def in_thread(fn, *args):
    out = []
    t = threading.Thread(target=lambda: out.append(fn(*args)), daemon=True)
    t.start()
    return t, out


def post(port, path, body, client="claude-code", headers=None, timeout=15):
    """(status, parsed JSON or None). body: an object, or bytes sent as they are."""
    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    h = {"Content-Type": "application/json", "X-Relay-Key": "k1", **({"X-Relay-Client": client} if client else {}),
         **(headers or {})}
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("POST", path, data, h)
        r = conn.getresponse()
        raw = r.read()
        try:
            return r.status, json.loads(raw)
        except ValueError:
            return r.status, None
    finally:
        conn.close()


def raw_status(port, head: str) -> int:
    """Send these header lines as they are (no body) and return the status of the answer."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(f"POST /plan/call HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-Relay-Client: relay-plan\r\n"
                  f"Content-Type: application/json\r\n{head}\r\n".encode("ascii"))
        got = b""
        while b"\r\n" not in got:
            chunk = s.recv(4096)
            if not chunk:
                break
            got += chunk
    return int(got.split(b" ")[1])


class QueueEdgeTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(plan_calls, "GAP_S", 0.5)      # "nobody is polling" is decided sooner
        patch.start()
        self.addCleanup(patch.stop)
        self.q = plan_calls.Queue()

    def open_poll(self, wait=3.0, alive=lambda: True):
        t, out = in_thread(self.q.next, wait, alive)
        end = time.monotonic() + 2
        while not self.q._polling and t.is_alive() and time.monotonic() < end:
            time.sleep(0.005)
        return t, out

    def test_forty_callers_five_pollers_each_get_their_own_answer(self):
        stop, handed = threading.Event(), []

        def poller():
            while not stop.is_set():
                job = self.q.next(0.2, lambda: True)
                if job:
                    handed.append(job["body"]["n"])
                    time.sleep(0.001 * (job["body"]["n"] % 4))
                    self.q.done(job["id"], {"text": f"re:{job['body']['n']}"})
        pollers = [threading.Thread(target=poller, daemon=True) for _ in range(5)]
        for p in pollers:
            p.start()
        end = time.monotonic() + 2
        while not self.q._polling and time.monotonic() < end:
            time.sleep(0.005)
        callers = [in_thread(self.q.call, {"n": i}, 10) for i in range(40)]
        for t, _ in callers:
            t.join(10)
        stop.set()
        for p in pollers:
            p.join(3)
        self.assertEqual([out[0] for _, out in callers], [("ok", {"text": f"re:{i}"}) for i in range(40)])
        self.assertEqual(sorted(handed), list(range(40)))        # every question handed out exactly once
        self.assertEqual(self.q._jobs, {})

    def test_a_late_answer_is_dropped_and_the_next_caller_is_not_harmed(self):
        t, got = self.open_poll()
        self.assertEqual(self.q.call({"n": "A"}, 0.8), ("timeout", None))
        t.join(3)
        job_a = got[0]
        self.assertEqual(self.q._jobs, {})
        t2, got2 = self.open_poll()
        caller, out = in_thread(self.q.call, {"n": "B"}, 5)
        t2.join(3)
        job_b = got2[0]
        self.assertEqual(job_b["body"], {"n": "B"})
        self.assertFalse(self.q.done(job_a["id"], {"text": "late for A"}))      # dropped, and not given to B
        time.sleep(0.1)
        self.assertTrue(caller.is_alive())
        self.assertTrue(self.q.done(job_b["id"], {"text": "for B"}))
        caller.join(3)
        self.assertEqual(out[0], ("ok", {"text": "for B"}))
        self.assertFalse(self.q.done(job_a["id"], {"text": "late again"}))

    def test_child_dies_while_the_question_waits_to_be_taken(self):
        t, _ = self.open_poll(wait=0.05)          # the plugin's last poll ends, and then it is gone
        t.join(3)
        t0 = time.monotonic()
        self.assertEqual(self.q.call(BODY, 30), ("none", None))      # not 30 s of waiting
        self.assertLess(time.monotonic() - t0, plan_calls.GAP_S + 1.5)
        self.assertEqual(self.q._jobs, {})

    def test_child_dies_after_taking_the_question(self):
        t, got = self.open_poll()
        t0 = time.monotonic()
        caller, out = in_thread(self.q.call, BODY, 1.0)
        t.join(3)
        job = got[0]                    # taken, and then the child dies: nobody will ever answer
        caller.join(5)
        self.assertEqual(out[0], ("timeout", None))
        self.assertLess(time.monotonic() - t0, 1.0 + 1.5)      # it ends by its own timeout at the latest
        self.assertFalse(self.q.done(job["id"], {"text": "from a dead child"}))
        self.assertEqual(self.q._jobs, {})
        time.sleep(plan_calls.GAP_S + 0.2)
        t1 = time.monotonic()
        self.assertEqual(self.q.call(BODY, 5), ("none", None))      # the dead child's question holds nobody back
        self.assertLess(time.monotonic() - t1, 0.4)
        t2, got2 = self.open_poll()                                 # a new child
        caller2, out2 = in_thread(self.q.call, ask_body("new"), 5)
        t2.join(3)
        self.assertTrue(self.q.done(got2[0]["id"], {"text": "alive"}))
        caller2.join(3)
        self.assertEqual(out2[0], ("ok", {"text": "alive"}))


def signed_in(*a, **k):
    """A fake `claude auth status` of a plan sign-in."""
    return subprocess.CompletedProcess(a, 0, '{"loggedIn": true, "apiProvider": "firstParty", "authMethod": "claude.ai"}')


class ChildDeathTests(unittest.TestCase):
    def simulate(self, mode, life=0.0, span=7200, step=5):
        """Hidden.check(True) every `step` s for `span` s, as server.start_plan does. The times of every start: of a process, or of looking for one that is not there."""
        tmp = tempfile.TemporaryDirectory(prefix="relay-hidden-")
        self.addCleanup(tmp.cleanup)
        now, attempts = [1000.0], []

        class Proc:
            def __init__(self):
                self.born, self.stdin, self.pid = now[0], mock.Mock(), 1

            def poll(self):
                return 1 if now[0] - self.born >= life else None

            def wait(self, timeout=None):
                return 0

        def find():
            if mode == "missing":
                attempts.append(now[0])
                return None
            return "claude"

        def popen(*a, **k):
            attempts.append(now[0])
            if mode == "refused":
                raise OSError("cannot start")
            return Proc()
        hidden = plan_calls.Hidden(tmp.name, 4321, popen=popen, find=find, clock=lambda: now[0], run=signed_in)
        end = now[0] + span
        while now[0] <= end:
            hidden.check(True)
            now[0] += step
        return attempts

    def test_a_child_that_keeps_dying_is_not_restarted_in_a_storm(self):
        for mode, life in (("dies", 0.0), ("dies", 10.0), ("refused", 0.0), ("missing", 0.0)):
            with self.subTest(mode=mode, life=life):
                starts = self.simulate(mode, life)
                gaps = [b - a for a, b in zip(starts, starts[1:])]
                if mode == "missing":      # not a failure: looked for every RETRY_S, so an install is noticed soon
                    self.assertEqual(set(gaps), {plan_calls.RETRY_S})
                    continue
                fast = plan_calls.FAILS_SLOW - 1
                self.assertTrue(all(g >= plan_calls.RETRY_S for g in gaps[:fast]), gaps)
                self.assertTrue(all(g >= plan_calls.SLOW_RETRY_S for g in gaps[fast:]), gaps)
                self.assertGreater(len(starts), fast)             # it does keep trying
                self.assertLessEqual(len(starts), 20)             # two hours: a few tries, not hundreds

    def test_a_child_that_died_is_not_restarted_before_the_wait_and_then_is(self):
        tmp = tempfile.TemporaryDirectory(prefix="relay-hidden-")
        self.addCleanup(tmp.cleanup)
        now, made = [1000.0], []

        class Proc:
            code = None
            stdin = mock.Mock()
            pid = 1

            def poll(self):
                return self.code

            def wait(self, timeout=None):
                return 0

        def popen(*a, **k):
            made.append(Proc())
            return made[-1]
        hidden = plan_calls.Hidden(tmp.name, 1, popen=popen, find=lambda: "claude", clock=lambda: now[0], run=signed_in)
        hidden.check(True)
        made[0].code = -9                                   # killed while a question may be open
        now[0] += 1
        hidden.check(True)
        self.assertEqual(len(made), 1)
        now[0] += plan_calls.RETRY_S
        hidden.check(True)
        self.assertEqual(len(made), 2)


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-plan-")
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("RELAY_NO_SMART", None)
        gap = mock.patch.object(plan_calls, "GAP_S", 1.0)
        gap.start()
        self.addCleanup(gap.stop)
        self.httpd = server.make_server(object(), "127.0.0.1", 0)
        self.httpd.data_dir = Path(self.tmp.name)
        self.httpd.plan_hidden = SimpleNamespace(key="k1", missing=False, sign_in="plan")     # the started process
        self.port = self.httpd.server_address[1]
        self.closed = False
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        if not self.closed:
            self.closed = True
            self.httpd.shutdown()
            self.httpd.server_close()

    def post(self, path, body, client="claude-code", headers=None):
        return post(self.port, path, body, client, headers)

    def call(self, tag, seconds=5):
        return self.post("/plan/call", {"body": ask_body(tag), "timeout": seconds}, "relay-plan")

    def wait_polling(self):
        end = time.monotonic() + 3
        while not self.httpd.plan_queue._polling and time.monotonic() < end:
            time.sleep(0.005)
        self.assertTrue(self.httpd.plan_queue._polling, "no poll arrived")

    def take(self):
        """One poll of the plugin, open at the server. (thread, [(status, job)])"""
        t, out = in_thread(self.post, "/plan/next", {})
        self.wait_polling()
        return t, out

    def plugin_once(self, reply):
        def run():
            status, job = self.post("/plan/next", {})
            self.post("/plan/done", {"id": job["id"], **reply})
        t = threading.Thread(target=run, daemon=True)
        t.start()
        self.wait_polling()
        return t


class ManyAndLateTests(ServerCase):
    def test_many_callers_at_once_each_get_their_own_answer(self):
        poll = mock.patch.object(plan_calls, "POLL_S", 0.3)      # idle polls end soon, so the workers can stop
        poll.start()
        self.addCleanup(poll.stop)
        stop = threading.Event()

        def worker():
            while not stop.is_set():
                try:
                    status, job = self.post("/plan/next", {})
                    if not job or not job.get("id"):
                        continue
                    tag = job["body"]["messages"][0]["content"]
                    time.sleep(0.003 * (int(tag[1:]) % 5))
                    self.post("/plan/done", {"id": job["id"], "text": "echo:" + tag, "model": "m" + tag,
                                             "usage": {"input_tokens": int(tag[1:])}})
                except OSError:
                    return
        workers = [threading.Thread(target=worker, daemon=True) for _ in range(3)]
        for w in workers:
            w.start()
        self.wait_polling()
        callers = [in_thread(self.call, f"q{i}") for i in range(12)]
        for t, _ in callers:
            t.join(15)
        stop.set()
        for w in workers:
            w.join(3)
        for i, (_, out) in enumerate(callers):
            status, got = out[0]
            self.assertEqual(status, 200, i)
            self.assertEqual((got["content"][0]["text"], got["model"], got["usage"]), (f"echo:q{i}", f"mq{i}", {"input_tokens": i}))
        self.assertEqual(self.httpd.plan_queue._jobs, {})

    def test_an_answer_after_the_caller_timed_out_is_dropped_and_the_next_caller_is_fine(self):
        t, got = self.take()
        a, ra = in_thread(self.post, "/plan/call", {"body": ask_body("A"), "timeout": 1.0}, "relay-plan")
        t.join(3)
        job_a = got[0][1]
        self.assertEqual(job_a["body"]["messages"][0]["content"], "A")
        a.join(5)
        self.assertEqual(ra[0], (504, {"error": "timeout"}))
        t2, got2 = self.take()
        b, rb = in_thread(self.call, "B")
        t2.join(3)
        job_b = got2[0][1]
        self.assertNotEqual(job_a["id"], job_b["id"])
        self.assertEqual(self.post("/plan/done", {"id": job_a["id"], "text": "late for A"})[0], 404)
        time.sleep(0.1)
        self.assertTrue(b.is_alive())                       # B was not answered with A's text
        self.assertEqual(self.post("/plan/done", {"id": job_b["id"], "text": "for B"})[0], 200)
        b.join(3)
        self.assertEqual((rb[0][0], rb[0][1]["content"][0]["text"]), (200, "for B"))
        self.assertEqual(self.post("/plan/done", {"id": job_a["id"], "text": "late again"})[0], 404)

    def test_the_server_closes_while_a_question_is_open(self):
        t, got = self.take()
        caller, out = in_thread(self.post, "/plan/call", {"body": ask_body("open"), "timeout": 1.0}, "relay-plan")
        t.join(3)
        job = got[0][1]
        t0 = time.monotonic()
        self.stop_server()
        caller.join(5)
        self.assertFalse(caller.is_alive())                  # it does not wait for ever
        self.assertLess(time.monotonic() - t0, 1.0 + 3)
        self.assertNotEqual(out[0][0], 200)                  # and it is never told it was answered
        with self.assertRaises(OSError):                     # nothing is listening for a late answer
            self.post("/plan/done", {"id": job["id"], "text": "too late"})
        end = time.monotonic() + 2
        while self.httpd.plan_queue._jobs and time.monotonic() < end:
            time.sleep(0.02)
        self.assertEqual(self.httpd.plan_queue._jobs, {})


class BodyTests(ServerCase):
    def assertQueueUntouched(self):
        self.assertEqual(self.httpd.plan_queue._jobs, {})
        self.assertEqual(self.httpd.plan_queue._polling, 0)

    def test_oversized_bodies(self):
        pad = b'{"pad":"' + b"x" * plan_calls.MAX_CALL_BODY + b'"}'
        self.assertGreater(len(pad), plan_calls.MAX_CALL_BODY)
        self.assertEqual(self.post("/plan/call", pad, "relay-plan")[0], 413)
        self.assertEqual(self.post("/plan/done", pad)[0], 413)     # over a reply's own, smaller limit
        exact = b'{"pad":"' + b"x" * (plan_calls.MAX_CALL_BODY - 10) + b'"}'
        self.assertEqual(len(exact), plan_calls.MAX_CALL_BODY)
        self.assertEqual(self.post("/plan/call", exact, "relay-plan")[0], 400)     # read, then refused for what it lacks
        self.assertEqual(raw_status(self.port, "Content-Length: 1000000000\r\n"), 413)     # a claim alone is enough
        self.assertQueueUntouched()

    def test_bodies_that_are_not_json(self):
        deep = b"[" * 50000
        for path, client in (("/plan/call", "relay-plan"), ("/plan/done", "claude-code")):
            for raw in (b"not json", b"", b"\xff\xfe\x00", b"{", deep):
                self.assertEqual(self.post(path, raw, client)[0], 400, (path, raw[:20]))
            for raw in (b"[]", b"null", b'"text"', b"5", b"true"):
                self.assertEqual(self.post(path, raw, client)[0], 400, (path, raw))
            self.assertEqual(self.post(path, b"{}", client, {"Content-Type": "text/plain"})[0], 415, path)
        self.assertEqual(raw_status(self.port, ""), 411)                                   # no Content-Length
        self.assertEqual(raw_status(self.port, "Content-Length: abc\r\n"), 400)
        self.assertEqual(raw_status(self.port, "Content-Length: -5\r\n"), 400)
        self.assertEqual(raw_status(self.port, "Transfer-Encoding: chunked\r\n"), 411)
        self.assertQueueUntouched()

    def test_a_bad_question_is_refused_before_it_is_queued(self):
        for wait in (0, -1, "5", True, None, float("nan")):
            self.assertEqual(self.post("/plan/call", {"body": BODY, "timeout": wait}, "relay-plan")[0], 400, wait)
        for bad in ({**BODY, "max_tokens": True}, {**BODY, "max_tokens": 0}, {**BODY, "model": 5}, [BODY], "x"):
            self.assertEqual(self.post("/plan/call", {"body": bad, "timeout": 5}, "relay-plan")[0], 400, bad)
        self.assertQueueUntouched()

    def test_a_reply_is_only_ever_a_text_or_a_short_code(self):
        for reply, want in (({"text": 5}, "plan_failed"), ({}, "plan_failed"),
                            ({"reason": "Rate limit!! \n<script>"}, "plan_atelimitscript"),
                            ({"reason": "a" * 100}, "plan_" + "a" * 40)):
            t = self.plugin_once(reply)
            self.assertEqual(self.call("x"), (502, {"error": want}), reply)
            t.join(3)
        self.assertEqual(self.post("/plan/done", {"text": "x"})[0], 404)          # no id
        self.assertEqual(self.post("/plan/done", {"id": 5, "text": "x"})[0], 404)
        self.assertEqual(self.post("/plan/done", {"id": ["a"], "text": "x"})[0], 404)
        self.assertQueueUntouched()


class RefusalTests(ServerCase):
    PATHS = (("/plan/call", "relay-plan", lambda job: {"body": ask_body("evil"), "timeout": 5}),
             ("/plan/next", "claude-code", lambda job: {}),
             ("/plan/done", "claude-code", lambda job: {"id": job["id"], "text": "hijacked"}))

    def refusals(self, job):
        origins = ("null", "", "https://evil.example", "http://localhost:%d" % self.port, "chrome-extension://abcdefghijklmnop")
        for path, right, payload in self.PATHS:
            wrong = "extension" if right == "relay-plan" else "relay-plan"
            tries = [(None, None), (wrong, None), ("", None), (right, {"Host": "evil.example"})]
            tries += [(right, {"Origin": o}) for o in origins]
            for client, headers in tries:
                self.assertEqual(self.post(path, payload(job), client, headers)[0], 403, (path, client, headers))
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)      # a GET is no way in either
            try:
                conn.request("GET", path, headers={"X-Relay-Client": right})
                self.assertEqual(conn.getresponse().status, 404, path)
            finally:
                conn.close()

    def test_a_refused_poll_is_not_a_plugin(self):
        self.httpd.ext_id = "abcdefghijklmnop"
        self.refusals({"id": "x"})
        self.assertEqual(self.call("nobody"), (503, {"error": "plan_not_ready"}))

    def test_refused_callers_cannot_ask_poll_or_answer(self):
        self.httpd.ext_id = "abcdefghijklmnop"        # even the extension itself is not let in
        t, got = self.take()
        caller, out = in_thread(self.call, "real")
        t.join(3)
        job = got[0][1]
        queue = self.httpd.plan_queue
        self.refusals(job)
        self.assertEqual((queue._polling, len(queue._jobs)), (0, 1))
        self.assertTrue(caller.is_alive())                     # still waiting for the real answer
        self.assertEqual(self.post("/plan/done", {"id": job["id"], "text": "real answer"})[0], 200)
        caller.join(3)
        self.assertEqual(out[0][1]["content"][0]["text"], "real answer")


class FullThenAllowedTests(ServerCase):
    def test_full_is_not_remembered(self):
        for n in range(3):
            t = self.plugin_once({"reason": "full"})
            self.assertEqual(self.call(f"f{n}"), (502, {"error": "plan_full"}))
            t.join(3)
            self.assertEqual(self.httpd.plan_queue._jobs, {})
            t = self.plugin_once({"text": f"ok{n}", "usage": {"input_tokens": 1}, "model": "claude-haiku-5-5"})
            status, got = self.call(f"a{n}")
            self.assertEqual((status, got["content"][0]["text"], got["stop_reason"]), (200, f"ok{n}", "end_turn"))
            t.join(3)

    def test_the_router_asks_again_after_full(self):
        config = {"smart_router": {"enabled": True, "plan": True}, "server": {"port": self.port}}

        def ask():
            last: dict = {}
            r = smart_route._request(smart_route._opts(config), config, BODY["system"], "hi", 50, 5.0, None,
                                     "classify", False, last=last)
            return r, last
        t = self.plugin_once({"reason": "full"})
        r, last = ask()
        self.assertEqual((r, last["reason"]), (None, "plan_full"))
        t.join(3)
        t = self.plugin_once({"text": "sonnet it is"})
        r, last = ask()
        self.assertEqual((r, last["via"], last["usd"]), ("sonnet it is", "plan", 0.0))
        t.join(3)


if __name__ == "__main__":
    unittest.main()
