"""Tests for shared_learning.py. No internet: a local fake server on an ephemeral 127.0.0.1 port, temp dirs,
made-up rows. Run:  python -m unittest tests.test_shared_learning -v   (from the relay folder)
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shutil
import shutil as _sh
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "hooks"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import choices  # noqa: E402
import learning  # noqa: E402
import route_hook  # noqa: E402
import shared_learning as sl  # noqa: E402

DAY = 86400.0
MIN = 60.0
T0 = 1_800_000_000.0   # a fixed fake "now"
# A made-up activation token. The client only passes it on; the Worker checks the signature (cloud/test_worker.mjs).
PROOF = {"payload": '{"v":1,"kind":"activation","pc":"' + "ab" * 32 + '","invite":"' + "cd" * 16 + '","at":"2026-11-28T00:00:00Z"}',
         "sig": "c2ln"}


def proof():
    return PROOF


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


class FakeService:
    """A tiny stand-in for the Worker. mode: ok | down | refuse (401, a cancelled invite)."""

    def __init__(self):
        self.posts, self.mode = [], "ok"
        self.agents = []
        self.auths = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                outer.agents.append(self.headers.get("User-Agent", ""))
                outer.auths.append(self.headers.get("Authorization"))
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                outer.posts.append((self.path, json.loads(body)))
                self.send_response(503 if outer.mode == "down" else 401 if outer.mode == "refuse" else 200)
                self.end_headers()
                self.wfile.write(b"{}")

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def make_db(path: Path, extra_cols=False) -> None:
    con = sqlite3.connect(path)
    cols = ", effort TEXT, words INTEGER, has_attachment INTEGER" if extra_cols else ""
    con.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, source TEXT, session TEXT, "
                "category TEXT, suggested TEXT, routed_to TEXT, model TEXT, mode TEXT, sensitive INTEGER, "
                "shadow INTEGER, prompt_excerpt TEXT, prompt_hash TEXT" + cols + ")")
    con.execute("CREATE TABLE outcomes (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER, ts REAL, judge TEXT, "
                "verdict TEXT, candidate TEXT, weight REAL, note TEXT)")
    con.commit()
    con.close()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "learning.db"
        make_db(self.db, extra_cols=True)
        self.clock = Clock()


class TestWho(Base):
    """Who may send, and where: a friend's activation token, to the configured service only."""

    def setUp(self):
        super().setUp()
        self.svc = FakeService()
        self.addCleanup(self.svc.close)
        self.data = self.tmp / "data"
        self.data.mkdir()
        today = _dt.datetime.fromtimestamp(T0, _dt.timezone.utc).date().isoformat()
        (self.data / "daily_savings.json").write_text(json.dumps({"days": [
            {"date": today, "requests": 1, "base_usd": 2.0, "actual_usd": 1.0, "relay_usd": 0.1, "chat_usd": 1.0,
             "helpers_usd": 0.0, "window_usd": 0.0, "effort_usd": 0.0}]}), encoding="utf-8")

    def mk(self, endpoint=None, **kw):
        cfg = {"shared": {"enabled": True, "endpoint": self.svc.url if endpoint is None else endpoint}}
        kw.setdefault("savings_runner", lambda *a: None)
        return sl.SharedLearning(cfg, data_dir=self.data, db_path=self.db, clock=self.clock, **kw)

    def test_only_https_or_local_endpoints(self):
        self.assertFalse(self.mk(endpoint="http://example.com").enabled)
        self.assertFalse(self.mk(endpoint="ftp://x").enabled)
        self.assertTrue(self.mk(endpoint="https://relay.example.workers.dev").enabled)
        self.assertFalse(self.mk(endpoint="").enabled)

    def test_a_broken_proof_counts_as_none(self):
        def boom():
            raise RuntimeError("no registry")
        bad = [lambda got=got: got for got in ({"payload": 1, "sig": "x"}, {"payload": "x"}, "token", [], {}, None)]
        for proof_fn in (*bad, boom):
            self.assertEqual(self.mk(proof_fn=proof_fn).sync_savings()["status"], "no_proof")
        self.assertEqual(self.svc.posts, [])

    def test_timeout_and_the_token_goes_only_to_the_configured_service(self):
        seen = []

        def fake_open(req, timeout=None):
            seen.append((req.full_url, timeout))
            raise OSError("offline")
        c = self.mk(endpoint="https://learn.example.com/", urlopen=fake_open, proof_fn=proof)
        self.assertEqual(c.sync_savings()["status"], "failed")
        self.assertEqual(seen, [("https://learn.example.com/v1/savings", 5)])
        self.assertNotIn("Python-urllib", sl.USER_AGENT)    # Cloudflare answers the default agent with 403 (28 Nov)

    def test_the_default_proof_is_this_pcs_activation_token(self):
        import activation
        calls = []

        def fake(folder=None, data=None):
            calls.append(data)
            return PROOF
        with mock.patch.object(activation, "proof", fake):
            self.assertEqual(self.mk().sync_savings()["status"], "sent")
        self.assertEqual(calls, [self.data])
        self.assertEqual(self.svc.posts[0][1]["proof"], PROOF)

    def test_the_owner_copy_has_no_activation_so_it_sends_nothing(self):
        self.assertEqual(self.mk().sync_savings()["status"], "no_proof")
        self.assertEqual(self.svc.posts, [])

    def test_a_state_file_with_a_bom_is_still_read(self):
        c = self.mk(proof_fn=proof)
        self.assertEqual(c.sync_savings()["status"], "sent")
        state = self.data / "shared_state.json"
        state.write_bytes(bytes([0xEF, 0xBB, 0xBF]) + state.read_bytes())
        self.clock.t += 26 * MIN
        self.assertEqual(c.sync_savings()["status"], "unchanged")

    def test_tick_sends_counts_only_and_removes_what_older_versions_left(self):
        old = ("share_queue.jsonl", "share_queue.tmp", "shared_ratings.json", "effort_ratings_blended.json")
        for name in (*old, "effort_ratings.json"):
            (self.data / name).write_text("{}", encoding="utf-8")
        self.mk(proof_fn=proof).tick()
        self.assertEqual([p for p, _ in self.svc.posts], ["/v1/savings"])     # no ratings, no messages
        for name in old:
            self.assertFalse((self.data / name).exists(), name)
        self.assertTrue((self.data / "effort_ratings.json").exists())         # this PC's own ratings stay

    def test_excluded_sessions_read_from_hook_state(self):
        p = self.tmp / "hook_state.json"
        p.write_text(json.dumps({"sessions": {"a": {"excluded": True}, "b": {}}}), encoding="utf-8")
        self.assertEqual(sl.excluded_sessions_from_state(p), {"a"})
        self.assertEqual(sl.excluded_sessions_from_state(self.tmp / "missing.json"), set())

    def test_wrangler_vars_hold_the_invite_services_public_key_and_database(self):
        pack = ROOT.parent / "relay-pack"
        if not (ROOT / "cloud" / "wrangler.toml").is_file():
            self.skipTest("needs relay/cloud/wrangler.toml (owner's deployment file, git-ignored)")
        if not (pack / "activation_public.json").is_file():
            self.skipTest("no relay-pack next to this relay folder")
        toml = (ROOT / "cloud" / "wrangler.toml").read_text(encoding="utf-8")
        public = json.loads((pack / "activation_public.json").read_text(encoding="utf-8"))
        self.assertIn(f'ACTIVATION_N = "{public["n"]}"', toml)
        self.assertIn(f'ACTIVATION_E = "{public["e"]}"', toml)
        invite = (pack / "invite" / "wrangler.toml").read_text(encoding="utf-8")
        invite_id = re.search(r'database_id = "([0-9a-f-]+)"', invite).group(1)
        self.assertRegex(toml, r'binding = "INVITES"\s+database_name = "relay-invite"\s+database_id = "' + invite_id + '"')

    def test_set_owner_key_script_never_prints_the_key_and_the_key_never_ships(self):
        script = (ROOT / "cloud" / "Set-OwnerKey.ps1").read_text(encoding="utf-8")
        self.assertIn("npx --yes wrangler secret put OWNER_KEY --profile relay-invite", script)
        self.assertIn("learning_owner.key", script)
        self.assertNotRegex(script, r"(?i)(write-host|write-output|echo|out-host)[^\n]*\$key\b")
        pack = ROOT.parent / "relay-pack" / "build_pack.py"
        if pack.is_file():
            self.assertIn("learning_owner", pack.read_text(encoding="utf-8"))


class TestSavings(Base):
    """sync_savings: a friend PC posts its daily saving totals, numbers only, to /v1/savings."""

    def setUp(self):
        super().setUp()
        self.svc = FakeService()
        self.addCleanup(self.svc.close)
        self.data = self.tmp / "data"
        self.data.mkdir()
        self.runs = []
        self.today = _dt.datetime.fromtimestamp(T0, _dt.timezone.utc).date()

    def day(self, ago, **kw):
        row = {"date": (self.today - _dt.timedelta(days=ago)).isoformat(), "requests": 100, "base_usd": 10.0,
               "actual_usd": 6.0, "relay_usd": 0.2, "chat_usd": 2.0, "helpers_usd": 1.0, "window_usd": 0.5,
               "effort_usd": 0.5, "saved_pct": 38.0, "chat_pts": 20.0, "gross_pct": 40.0}
        row.update(kw)
        return row

    def write(self, days):
        (self.data / "daily_savings.json").write_text(
            json.dumps({"generated_at": "x", "total": {}, "days": days}), encoding="utf-8")

    def runner(self, days=None):
        def run(script, out):
            self.runs.append((Path(script).name, Path(out).name))
            if days is not None:
                Path(out).write_text(json.dumps({"days": days}), encoding="utf-8")
        return run

    def mk(self, proof_fn=proof, runner="default", **shared):
        cfg = {"shared": {"enabled": True, "endpoint": self.svc.url, **shared}}
        return sl.SharedLearning(cfg, data_dir=self.data, db_path=self.db, clock=self.clock, proof_fn=proof_fn,
                                 savings_runner=self.runner() if runner == "default" else runner)

    def sent(self):
        return [b for path, b in self.svc.posts if path == "/v1/savings"]

    def test_sends_the_whitelisted_last_40_days_with_the_proof_and_no_key(self):
        self.write([self.day(1), self.day(2), self.day(40), self.day(0, date="not a date"),
                    self.day(3, requests=-1), self.day(4, relay_usd=51.0), self.day(5, base_usd=float("nan")),
                    self.day(6, chat_usd=9.0), dict(self.day(7), project="C:/path/to/secret/thing")])
        self.assertEqual(self.mk().sync_savings(), {"status": "sent", "days": 3})
        (body,) = self.sent()
        self.assertEqual(set(body), {"version", "days", "proof"})
        self.assertEqual(body["proof"], PROOF)
        self.assertEqual([d["date"] for d in body["days"]],
                         sorted((self.today - _dt.timedelta(days=a)).isoformat() for a in (1, 2, 7)))
        for d in body["days"]:
            self.assertEqual(set(d), set(sl.SAVINGS_FIELDS))
        self.assertNotIn("secret", json.dumps(body))
        self.assertEqual(self.svc.auths, [None])
        self.assertEqual(self.svc.agents, [sl.USER_AGENT])

    def test_only_when_changed_and_at_most_every_25_minutes(self):
        self.write([self.day(1)])
        c = self.mk()
        self.assertEqual(c.sync_savings()["status"], "sent")
        self.assertEqual(c.sync_savings()["status"], "gated")
        self.clock.t += 26 * MIN
        self.assertEqual(c.sync_savings()["status"], "unchanged")
        self.write([self.day(1, requests=101)])
        self.clock.t += 26 * MIN
        self.assertEqual(c.sync_savings()["status"], "sent")
        self.assertEqual([b["days"][0]["requests"] for b in self.sent()], [100, 101])

    def test_a_failed_or_refused_post_is_not_recorded_and_is_tried_again(self):
        self.write([self.day(1)])
        c = self.mk()
        self.svc.mode = "down"
        self.assertEqual(c.sync_savings()["status"], "failed")
        self.svc.mode = "refuse"
        self.clock.t += 26 * MIN
        self.assertEqual(c.sync_savings()["status"], "refused")
        self.svc.mode = "ok"
        self.clock.t += 26 * MIN
        self.assertEqual(c.sync_savings()["status"], "sent")
        self.assertEqual(len(self.sent()), 3)

    def test_the_owner_pc_never_sends(self):
        self.write([self.day(1)])
        self.assertEqual(self.mk(proof_fn=lambda: None).sync_savings()["status"], "no_proof")
        self.assertEqual(self.svc.posts, [])

    def test_off_switches(self):
        self.write([self.day(1)])
        self.assertEqual(self.mk(savings=False).sync_savings()["status"], "disabled")
        self.assertEqual(self.mk(enabled=False).sync_savings()["status"], "disabled")
        self.assertEqual(self.svc.posts, [])
        # free totals, not learning: the owner's learning switch no longer stops them (rule 236)
        (self.data / "learning_switch.json").write_text(json.dumps({"state": "off"}), encoding="utf-8")
        self.assertEqual(self.mk(savings=True).sync_savings()["status"], "sent")

    def test_a_missing_or_old_file_is_made_first_a_fresh_one_is_not(self):
        c = self.mk(runner=self.runner([self.day(1)]))
        c.replay_ok = False                                  # the first round after a server start
        self.assertEqual((c.sync_savings()["status"], self.runs), ("nothing", []))
        c.replay_ok = True
        self.clock.t += 26 * MIN
        self.assertEqual(c.sync_savings()["status"], "sent")
        self.assertEqual(self.runs, [("daily_savings.py", "daily_savings.json")])
        self.clock.t += 26 * MIN
        c.sync_savings()
        self.assertEqual(len(self.runs), 1, "fresh: not run again")
        old = time.time() - 7 * 3600
        os.utime(self.data / "daily_savings.json", (old, old))
        self.clock.t += 26 * MIN
        c.sync_savings()
        self.assertEqual(len(self.runs), 2)

    def test_no_file_after_the_run_sends_nothing_and_a_crashing_runner_is_silent(self):
        self.assertEqual(self.mk().sync_savings()["status"], "nothing")
        def boom(script, out):
            raise RuntimeError("no")
        self.clock.t += 26 * MIN
        self.assertEqual(self.mk(runner=boom).sync_savings()["status"], "failed")
        self.assertEqual(self.svc.posts, [])

    def test_the_script_run_is_hidden_low_priority_and_timed(self):
        script = self.tmp / "daily_savings.py"
        script.write_text("", encoding="utf-8")
        with mock.patch.dict(os.environ, {}):
            os.environ.pop("RELAY_NO_SAVINGS_RUN", None)
            with mock.patch.object(sl.subprocess, "run") as run:
                sl.run_daily_savings(script, self.data / "daily_savings.json")
            args, kw = run.call_args
            self.assertEqual(args[0][-2:], ["--out", str(self.data / "daily_savings.json")])
            self.assertEqual(kw["timeout"], sl.SAVINGS_RUN_TIMEOUT_S)
            self.assertEqual(kw["stdout"], subprocess.DEVNULL)
            with mock.patch.object(sl.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 1)):
                sl.run_daily_savings(script, self.data / "x.json")      # a timeout is swallowed
        with mock.patch.object(sl.subprocess, "run") as run:             # a test run (the variable is set) runs nothing
            sl.run_daily_savings(script, self.data / "y.json")
        run.assert_not_called()


class TestRatingsLeaveThePickAlone(Base):
    """Until 6.6 ratings, his own and other PCs', moved the pick; it made the picks worse (learning.CONF_PRIOR)."""

    def test_neither_an_old_pooled_table_nor_own_ratings_move_the_pick(self):
        data = self.tmp / "pc"
        data.mkdir()
        learn = learning.Learning(data / "learning.db", clock=self.clock)

        def plan():
            usage = {"context": 0, "warm": {}, "last_model": None}
            return route_hook.plan_options("debugging", "why does it crash on start", usage, False, learn, learning, {})
        before = plan()
        self.assertEqual((before[0], before[1]["sonnet"]["conf"]), ("sonnet", 0.93))
        t = learn.log_task("claude-code", "debugging", "sonnet", "ask", "x")
        learn.record_outcome(t, "user", "bad", candidate="sonnet")
        (data / "shared_ratings.json").write_text(json.dumps({"debugging|sonnet": {"good": 2, "n": 16, "installs": 3}}),
                                                  encoding="utf-8")
        self.assertEqual(plan(), before)


@unittest.skipUnless(_sh.which("node"), "node not installed")
class TestWorkerJs(unittest.TestCase):
    def test_worker_js_tests_pass(self):
        r = subprocess.run(["node", "test_worker.mjs"], cwd=ROOT / "cloud", capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"(\d+)/\1 passed")      # every test passed, whatever their number


if __name__ == "__main__":
    unittest.main()
