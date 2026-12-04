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
    """A tiny stand-in for the Worker's /v1/sync. mode: ok | down | junk | refuse (401, a cancelled invite)."""

    def __init__(self, table=None):
        self.posts, self.mode = [], "ok"
        self.agents = []
        self.auths = []
        self.table = table if table is not None else {}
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
                self.wfile.write(b"<html>not json" if outer.mode == "junk"
                                 else json.dumps({"table": outer.table}).encode())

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


def add(path, verdict="good", category="debugging", source="claude-code", model="sonnet", effort="medium",
        words=50, attach=0, session="s1", sensitive=0, judge="user", ts=T0 - DAY, excerpt="SECRET-PROMPT-TEXT here",
        note="NOTE-TEXT", weight=1):
    con = sqlite3.connect(path)
    cur = con.execute(
        "INSERT INTO tasks (ts, source, session, category, suggested, model, mode, sensitive, shadow, prompt_excerpt, "
        "prompt_hash, effort, words, has_attachment) VALUES (?,?,?,?,?,?,?,?,0,?,?,?,?,?)",
        (ts, source, session, category, model, model, "ask", sensitive, excerpt, "HASHVALUE", effort, words, attach))
    con.execute("INSERT INTO outcomes (task_id, ts, judge, verdict, candidate, weight, note) VALUES (?,?,?,?,?,?,?)",
                (cur.lastrowid, ts, judge, verdict, model, weight, note))
    con.commit()
    con.close()
    return cur.lastrowid


def verdict(path, task, value, judge="user", model="sonnet", ts=T0 - DAY + 60, note="", weight=1):
    con = sqlite3.connect(path)
    con.execute("INSERT INTO outcomes (task_id, ts, judge, verdict, candidate, weight, note) VALUES (?,?,?,?,?,?,?)",
                (task, ts, judge, value, model, weight, note))
    con.commit()
    con.close()


def counts(rows):
    """{model: (good, ok, bad)} summed over rows."""
    out = {}
    for r in rows:
        g, o, b = out.get(r["model"], (0, 0, 0))
        out[r["model"]] = (g + r["good"], o + r["ok"], b + r["bad"])
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "learning.db"
        make_db(self.db, extra_cols=True)
        self.clock = Clock()


class TestBatch(Base):
    def test_rows_have_only_counts_and_buckets(self):
        add(self.db, "good", words=10)
        add(self.db, "ok", words=10)
        add(self.db, "bad", words=10)
        add(self.db, "good", words=150, attach=1, source="claude-chat")
        rows = sl.build_batch(self.db)
        self.assertEqual(len(rows), 2)
        for r in rows:
            self.assertEqual(tuple(r), sl.ROW_FIELDS)
            self.assertEqual(r["good"] + r["ok"] + r["bad"], r["n"])
        small = next(r for r in rows if r["size"] == "<20")
        self.assertEqual((small["good"], small["ok"], small["bad"], small["n"], small["surface"]), (1, 1, 1, 3, "code"))
        big = next(r for r in rows if r["size"] == "100-400")
        self.assertEqual((big["has_attachment"], big["surface"]), (True, "chat"))
        blob = json.dumps(rows)
        for leak in ("SECRET-PROMPT-TEXT", "HASHVALUE", "NOTE-TEXT", "s1"):
            self.assertNotIn(leak, blob)

    def test_chat_tab_verdicts_are_pooled_with_their_stored_size(self):
        # claude.ai and desktop Chat turns keep no prompt text: their size comes from the words column (rule 126)
        add(self.db, "good", source="chat-web", words=150, excerpt="")
        add(self.db, "bad", source="chat-desktop", words=5, excerpt="", model="haiku")
        con = sqlite3.connect(self.db)               # an old chat row, logged before the size was kept
        cur = con.execute("INSERT INTO tasks (ts, source, category, model, sensitive, effort, has_attachment) "
                          "VALUES (?, 'chat-web', 'debugging', 'sonnet', 0, 'medium', 0)", (T0 - DAY,))
        con.execute("INSERT INTO outcomes (task_id, ts, judge, verdict, candidate, weight) "
                    "VALUES (?,?,'user','good','sonnet',2)", (cur.lastrowid, T0 - DAY))
        con.commit()
        con.close()
        rows = sl.build_batch(self.db)
        self.assertEqual(sorted((r["surface"], r["size"], r["model"]) for r in rows),
                         [("chat", "100-400", "sonnet"), ("chat", "<20", "haiku")])

    def test_size_buckets(self):
        self.assertEqual([sl.size_bucket(w) for w in (0, 19, 20, 99, 100, 399, 400, 5000)],
                         ["<20", "<20", "20-100", "20-100", "100-400", "100-400", "400+", "400+"])

    def test_private_sensitive_excluded_test_and_eval_rows_are_dropped(self):
        add(self.db, category="private")
        add(self.db, sensitive=1)
        add(self.db, session="bad-session")
        add(self.db, source="claude-code-test")
        add(self.db, source="eval-lean")
        add(self.db, source="mcp")
        add(self.db, judge="claude")
        add(self.db, verdict="not_delegable")
        add(self.db, model="local")
        add(self.db, effort="ultra", words=5)       # unknown effort and no fallback: dropped
        add(self.db, category="Bad Category!")
        add(self.db, verdict="good")                # the only keeper
        rows = sl.build_batch(self.db, excluded_sessions={"bad-session"}, effort_fn=None)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["n"], 1)

    def test_since_filters_by_rating_time(self):
        add(self.db, ts=T0 - 3 * DAY)
        add(self.db, ts=T0 - 1 * DAY)
        rows = sl.build_batch(self.db, since=T0 - 2 * DAY)
        self.assertEqual(sum(r["n"] for r in rows), 1)

    def test_big_bucket_is_split_to_n_200(self):
        con = sqlite3.connect(self.db)
        for i in range(1, 451):
            con.execute("INSERT INTO tasks (ts, source, category, model, sensitive, words, effort, has_attachment) "
                        "VALUES (?, 'claude-code', 'debugging', 'sonnet', 0, 50, 'medium', 0)", (T0,))
            con.execute("INSERT INTO outcomes (task_id, ts, judge, verdict, candidate, weight) "
                        "VALUES (?,?,'user','good','sonnet',2)", (i, T0 - DAY))
        con.commit()
        con.close()
        rows = sl.build_batch(self.db)
        self.assertEqual([r["n"] for r in rows], [200, 200, 50])
        self.assertTrue(all(r["n"] <= sl.MAX_N for r in rows))

    def test_the_auto_judge_counts_only_where_the_model_really_ran(self):
        for note in ("judge rubric: fine", "judge pair: fine", "msg_stats rubric: fine", "msg_stats pair: fine"):
            add(self.db, "same", judge="auto", note=note)
        add(self.db, "claude_better", judge="auto", note="judge pair: weaker", model="haiku")
        add(self.db, "same", judge="evidence", note="judge evidence: replay", model="haiku", weight=0.5)
        add(self.db, "bad", judge="outcome", note="msg_stats outcome: failed", weight=0.5)
        add(self.db, "good", judge="evidence", note="no kind named", weight=0.5)
        # never run, or a kind nobody has said ran: not evidence
        for note in ("judge rubric_pick: guess", "msg_stats rubric_pick: guess", "judge new_kind: x", "", None):
            add(self.db, "same", judge="auto", note=note)
        add(self.db, "same", judge="estimate", note="msg_stats rubric_pick: guess", weight=0)
        add(self.db, "same", judge="auto", note="judge pair: weighs nothing", weight=0)
        add(self.db, "declined")                                  # he said no: that model never ran
        self.assertEqual(counts(sl.build_batch(self.db)), {"sonnet": (4, 0, 1), "haiku": (1, 0, 1)})

    def test_a_verdict_must_name_the_model_it_is_about(self):
        t = add(self.db, "good", model="sonnet")
        con = sqlite3.connect(self.db)
        con.execute("UPDATE outcomes SET candidate=NULL WHERE task_id=?", (t,))   # only the task's pick is known
        con.commit()
        con.close()
        self.assertEqual(sl.build_batch(self.db), [])
        verdict(self.db, t, "bad", model="claude-haiku-5-5")
        self.assertEqual(counts(sl.build_batch(self.db)), {"haiku": (0, 0, 1)})

    def test_one_answer_counts_once_and_the_latest_word_stands(self):
        a = add(self.db, "same", judge="auto", note="judge pair: x")
        verdict(self.db, a, "bad")                                       # he disliked it: his word, not the judge's
        verdict(self.db, a, "same", judge="auto", note="msg_stats pair: x", ts=T0 - 10)
        b = add(self.db, "good")
        verdict(self.db, b, "good")                                      # rated twice
        verdict(self.db, b, "bad", ts=T0 - 10)                           # then changed his mind
        self.assertEqual(counts(sl.build_batch(self.db)), {"sonnet": (0, 0, 2)})
        # the same job also replayed on a weaker model: that is a second, different run
        verdict(self.db, a, "same", judge="auto", model="haiku", note="judge pair: replay")
        self.assertEqual(counts(sl.build_batch(self.db)), {"sonnet": (0, 0, 2), "haiku": (1, 0, 0)})

    def test_the_row_limit_drops_the_rarest_rows(self):
        add(self.db, category="writing_long")
        add(self.db, category="writing_long")
        add(self.db, category="chat")
        with mock.patch.object(sl, "MAX_ROWS", 1):
            self.assertEqual([r["category"] for r in sl.build_batch(self.db)], ["writing_long"])

    def test_works_with_the_real_learning_db_and_derives_effort(self):
        real = self.tmp / "real.db"
        lr = learning.Learning(real, clock=self.clock)
        t = lr.log_task("claude-code", "debugging", "sonnet", "ask", "why does this crash on start " * 3)
        lr.update_task(t, model="sonnet")
        lr.record_outcome(t, "user", "good", candidate="sonnet")
        t2 = lr.log_task("claude-code-test", "debugging", "sonnet", "ask", "x")
        lr.record_outcome(t2, "user", "good", candidate="sonnet")
        rows = sl.build_batch(real)
        self.assertEqual(len(rows), 1)
        self.assertIn(rows[0]["effort"], sl.EFFORTS)
        self.assertEqual(rows[0]["model"], "sonnet")

    def test_excluded_sessions_read_from_hook_state(self):
        p = self.tmp / "hook_state.json"
        p.write_text(json.dumps({"sessions": {"a": {"excluded": True}, "b": {}}}), encoding="utf-8")
        self.assertEqual(sl.excluded_sessions_from_state(p), {"a"})
        self.assertEqual(sl.excluded_sessions_from_state(self.tmp / "missing.json"), set())


class TestClient(Base):
    def setUp(self):
        super().setUp()
        self.svc = FakeService({"debugging|sonnet": {"good": 6, "n": 8, "installs": 2}})
        self.addCleanup(self.svc.close)
        self.data = self.tmp / "data"
        add(self.db)

    def mk(self, enabled=True, endpoint=None):
        cfg = {"shared": {"enabled": enabled, "endpoint": self.svc.url if endpoint is None else endpoint}}
        return sl.SharedLearning(cfg, data_dir=self.data, db_path=self.db, clock=self.clock, proof_fn=proof)

    def saved(self):
        return json.loads((self.data / "shared_ratings.json").read_text("utf-8"))

    def test_disabled_by_default_sends_nothing_and_stops_using_the_table(self):
        c = sl.SharedLearning({}, data_dir=self.data, db_path=self.db, clock=self.clock)
        self.assertEqual(c.sync()["status"], "disabled")
        self.mk().sync()
        self.assertTrue((self.data / "shared_ratings.json").exists())
        self.assertEqual(self.mk(enabled=False).sync()["status"], "disabled")
        self.assertFalse((self.data / "shared_ratings.json").exists())
        self.assertEqual(len(self.svc.posts), 1)

    def test_learning_switched_off_sends_nothing_and_keeps_the_table_routing_reads(self):
        self.mk().sync()
        (self.data / "learning_switch.json").write_text(json.dumps({"state": "off"}), encoding="utf-8")
        self.clock.t += DAY
        self.assertEqual(self.mk().sync()["status"], "learning_off")
        self.assertEqual(self.mk().tick(), {"sync": "learning_off"})
        self.assertEqual(len(self.svc.posts), 1)
        self.assertTrue((self.data / "shared_ratings.json").exists())

    def test_only_https_or_local_endpoints(self):
        self.assertFalse(self.mk(endpoint="http://example.com").enabled)
        self.assertFalse(self.mk(endpoint="ftp://x").enabled)
        self.assertTrue(self.mk(endpoint="https://relay.example.workers.dev").enabled)
        self.assertFalse(self.mk(endpoint="").enabled)

    def test_install_id_is_random_uuid_saved_and_stable(self):
        a = self.mk().install_id()
        self.assertRegex(a, r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
        self.assertEqual(self.mk().install_id(), a)
        other = sl.SharedLearning({"shared": {}}, data_dir=self.tmp / "d2", db_path=self.db).install_id()
        self.assertNotEqual(other, a)

    def test_every_sync_sends_the_whole_snapshot_every_half_hour(self):
        c = self.mk()
        self.assertEqual(c.sync(), {"status": "synced", "rows": 1, "cells": 1})
        path, body = self.svc.posts[0]
        self.assertEqual(path, "/v1/sync")
        self.assertEqual(set(body), {"install_id", "version", "day", "rows", "proof"})
        self.assertEqual(body["proof"], PROOF)
        self.assertIsNone(self.svc.auths[0])                     # a friend's PC sends the token, never a key
        self.assertEqual(body["install_id"], c.install_id())
        self.assertEqual(tuple(body["rows"][0]), sl.ROW_FIELDS)
        for leak in ("SECRET-PROMPT-TEXT", "HASHVALUE", "NOTE-TEXT", "s1"):
            self.assertNotIn(leak, json.dumps(body))
        self.clock.t += 24 * MIN
        self.assertEqual(c.sync()["status"], "gated")
        add(self.db, ts=self.clock.t - 10)
        self.clock.t += 6 * MIN                                  # 30 minutes after the first
        self.assertEqual(c.sync()["status"], "synced")
        # a snapshot, not what is new: the service replaces the old one, so nothing can count twice
        self.assertEqual(sum(r["n"] for r in self.svc.posts[1][1]["rows"]), 2)
        self.clock.t += (sl.WINDOW_DAYS + 1) * DAY               # old outcomes leave the snapshot
        self.assertEqual(c.sync(), {"status": "synced", "rows": 0, "cells": 1})
        self.assertEqual(self.svc.posts[2][1]["rows"], [])

    def test_a_new_pc_with_no_store_still_gets_the_table(self):
        c = sl.SharedLearning({"shared": {"enabled": True, "endpoint": self.svc.url}}, data_dir=self.tmp / "new",
                              clock=self.clock, proof_fn=proof)
        self.assertEqual(c.sync(), {"status": "synced", "rows": 0, "cells": 1})
        self.assertFalse((self.tmp / "new" / "learning.db").exists())

    def test_failures_are_silent_keep_the_old_table_and_retry(self):
        c = self.mk()
        c.sync()
        before = self.saved()
        for mode in ("down", "junk"):
            self.svc.mode = mode
            self.clock.t += 30 * MIN
            self.assertEqual(c.sync()["status"], "failed")        # no exception
            self.assertEqual(c.sync()["status"], "gated")         # no hammering
            self.assertEqual(self.saved(), before)
        self.svc.mode, self.svc.table = "ok", {}
        self.clock.t += 30 * MIN
        self.assertEqual(c.sync()["status"], "synced")
        self.assertEqual(self.saved(), {})                        # the others took theirs back: so is the table

    def test_unreachable_server_is_silent(self):
        dead = FakeService()
        url = dead.url
        dead.close()
        c = self.mk(endpoint=url)
        self.assertEqual(c.sync()["status"], "failed")
        self.assertEqual(c.tick(), {"sync": "gated"})

    def test_a_redirect_never_carries_the_owner_key_to_another_address(self):
        other, seen = FakeService(), []

        class Redirect(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                seen.append(self.headers.get("Authorization"))
                self.send_response(302)
                self.send_header("Location", other.url + "/v1/sync")
                self.end_headers()

        class Other(other.httpd.RequestHandlerClass):
            def do_GET(self):                                    # urllib turns a redirected POST into a GET
                other.auths.append(self.headers.get("Authorization"))
                self.send_response(404)
                self.end_headers()

        other.httpd.RequestHandlerClass = Other
        self.addCleanup(other.close)
        first = HTTPServer(("127.0.0.1", 0), Redirect)
        threading.Thread(target=first.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(first.server_close)
        self.addCleanup(first.shutdown)
        self.data.mkdir(exist_ok=True)
        key = "k" * 43
        (self.data / "learning_owner.key").write_text(key, encoding="ascii")
        c = sl.SharedLearning({"shared": {"enabled": True, "endpoint": f"http://127.0.0.1:{first.server_address[1]}"}},
                              data_dir=self.data, db_path=self.db, clock=self.clock, proof_fn=lambda *a, **k: None)
        self.assertEqual(c.sync()["status"], "failed")
        self.assertEqual(seen, ["Bearer " + key])                # the real address gets it
        self.assertEqual(other.auths, [None])                    # the address it redirects to does not

    def test_timeout_is_five_seconds(self):
        seen = []

        def fake_open(req, timeout=None):
            seen.append(timeout)
            raise OSError("offline")
        c = sl.SharedLearning({"shared": {"enabled": True, "endpoint": "https://x.example.com"}},
                              data_dir=self.data, db_path=self.db, clock=self.clock, urlopen=fake_open, proof_fn=proof)
        c.sync()
        self.assertEqual(seen, [5])

    def test_state_file_with_a_bom_keeps_the_install_id(self):
        c = self.mk()
        iid = c.install_id()
        raw = (self.data / "shared_state.json").read_text("utf-8")
        (self.data / "shared_state.json").write_bytes(bytes([0xEF, 0xBB, 0xBF]) + raw.encode("utf-8"))
        self.assertEqual(self.mk().install_id(), iid)

    def test_every_call_names_its_user_agent(self):
        # Cloudflare answers the default "Python-urllib/3.x" agent with 403 error 1010 (found live 28 Nov).
        self.assertEqual(self.mk().sync()["status"], "synced")
        self.assertEqual(self.svc.agents, [sl.USER_AGENT])
        self.assertNotIn("Python-urllib", sl.USER_AGENT)

    # ---- who may share (28 Nov 2026): a friend's activation token, or the owner's key, else nothing

    def test_without_proof_or_key_nothing_is_sent_and_the_old_table_goes(self):
        self.mk().sync()
        self.assertTrue((self.data / "shared_ratings.json").exists())
        sent = len(self.svc.posts)
        c = sl.SharedLearning({"shared": {"enabled": True, "endpoint": self.svc.url}}, data_dir=self.data,
                              db_path=self.db, clock=self.clock, proof_fn=lambda: None)
        self.assertEqual(c.sync(), {"status": "no_proof"})
        self.assertEqual(c.tick(), {"sync": "no_proof"})
        self.assertEqual(len(self.svc.posts), sent)
        self.assertFalse((self.data / "shared_ratings.json").exists())

    def test_a_broken_proof_counts_as_none(self):
        for bad in ({"payload": 1, "sig": "x"}, {"payload": "x"}, "token", [], {}):
            c = sl.SharedLearning({"shared": {"enabled": True, "endpoint": self.svc.url}}, data_dir=self.data,
                                  db_path=self.db, clock=self.clock, proof_fn=lambda bad=bad: bad)
            self.assertEqual(c.sync()["status"], "no_proof")

        def boom():
            raise RuntimeError("no registry")
        c = sl.SharedLearning({"shared": {"enabled": True, "endpoint": self.svc.url}}, data_dir=self.data,
                              db_path=self.db, clock=self.clock, proof_fn=boom)
        self.assertEqual(c.sync()["status"], "no_proof")
        self.assertEqual(self.svc.posts, [])

    def test_the_owner_pc_sends_its_key_as_a_bearer_token_and_no_proof(self):
        key = "k" * 43
        self.data.mkdir(parents=True)
        (self.data / sl.OWNER_KEY_FILE).write_bytes(bytes([0xEF, 0xBB, 0xBF]) + (key + "\r\n").encode())
        c = sl.SharedLearning({"shared": {"enabled": True, "endpoint": self.svc.url}}, data_dir=self.data,
                              db_path=self.db, clock=self.clock, proof_fn=lambda: None)
        self.assertEqual(c.sync()["status"], "synced")
        self.assertEqual(self.svc.auths, ["Bearer " + key])
        self.assertEqual(set(self.svc.posts[0][1]), {"install_id", "version", "day", "rows"})
        self.assertNotIn(key, json.dumps(self.svc.posts[0][1]))

    def test_a_bad_key_file_is_no_key(self):
        self.data.mkdir(parents=True)
        for text in ("", "short", "has space " + "k" * 40, "k" * 200, "k" * 40 + "\n" + "k" * 40):
            (self.data / sl.OWNER_KEY_FILE).write_text(text, encoding="utf-8")
            c = sl.SharedLearning({"shared": {"enabled": True, "endpoint": self.svc.url}}, data_dir=self.data,
                                  db_path=self.db, clock=self.clock, proof_fn=lambda: None)
            self.assertEqual(c.sync()["status"], "no_proof", text[:20])
        self.assertEqual(self.svc.posts, [])

    def test_a_friend_sends_the_token_never_the_owner_key(self):
        self.data.mkdir(parents=True)
        (self.data / sl.OWNER_KEY_FILE).write_text("k" * 43, encoding="utf-8")
        self.assertEqual(self.mk().sync()["status"], "synced")
        self.assertEqual(self.svc.auths, [None])
        self.assertNotIn("k" * 43, json.dumps(self.svc.posts[0][1]))

    def test_the_token_goes_only_to_the_configured_service(self):
        seen = []

        def fake_open(req, timeout=None):
            seen.append(req.full_url)
            raise OSError("offline")
        c = sl.SharedLearning({"shared": {"enabled": True, "endpoint": "https://learn.example.com/"}},
                              data_dir=self.data, db_path=self.db, clock=self.clock, urlopen=fake_open, proof_fn=proof)
        c.sync()
        self.assertEqual(seen, ["https://learn.example.com/v1/sync"])

    def test_a_refusal_stops_the_pool_on_this_pc_and_is_not_hammered(self):
        self.mk().sync()
        self.assertTrue((self.data / "shared_ratings.json").exists())
        self.svc.mode = "refuse"
        self.clock.t += 30 * MIN
        self.assertEqual(self.mk().sync()["status"], "refused")        # the invite was cancelled
        self.assertFalse((self.data / "shared_ratings.json").exists())
        self.assertEqual(self.mk().sync()["status"], "gated")

    def test_the_default_proof_is_this_pcs_activation_token(self):
        import activation
        calls = []

        def fake(folder=None, data=None):
            calls.append(data)
            return PROOF
        c = sl.SharedLearning({"shared": {"enabled": True, "endpoint": self.svc.url}}, data_dir=self.data,
                              db_path=self.db, clock=self.clock)
        with mock.patch.object(activation, "proof", fake):
            self.assertEqual(c.sync()["status"], "synced")
        self.assertEqual(calls, [self.data])
        self.assertEqual(self.svc.posts[0][1]["proof"], PROOF)

    def test_the_owner_copy_has_no_activation_so_without_a_key_it_shares_nothing(self):
        c = sl.SharedLearning({"shared": {"enabled": True, "endpoint": self.svc.url}}, data_dir=self.data,
                              db_path=self.db, clock=self.clock)
        self.assertEqual(c.sync()["status"], "no_proof")
        self.assertEqual(self.svc.posts, [])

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

    def test_malformed_cells_are_dropped_and_each_pc_counts_at_most_8(self):
        self.svc.table = {"debugging|sonnet": {"good": 300, "n": 400, "installs": 2},     # 75% good
                          "debugging|sonnet|medium": {"good": 4, "n": 10, "installs": 7},  # the old table's key
                          "bad key": {"good": 1, "n": 2, "installs": 9},
                          "chat|haiku": {"good": "x", "n": 10, "installs": 9},
                          "chat|sonnet": {"good": 1, "n": 2, "installs": 0},
                          "chat|opus": "nope"}
        self.assertEqual(self.mk().sync()["cells"], 1)
        self.assertEqual(self.saved(), {"debugging|sonnet": {"good": 12.0, "n": 16, "installs": 2}})

    def test_tick_removes_the_old_blend_so_nothing_counts_twice(self):
        self.data.mkdir(parents=True)
        old = self.data / "effort_ratings_blended.json"
        old.write_text(json.dumps({"debugging|sonnet|medium": {"good": 20, "n": 25}}), encoding="utf-8")
        own = self.data / "effort_ratings.json"
        own.write_text(json.dumps({"debugging|sonnet|medium": {"good": 3, "n": 4}}), encoding="utf-8")
        self.assertEqual(self.mk().tick(), {"sync": "synced"})
        self.assertFalse(old.exists())
        self.assertEqual(choices.load_ratings(own)["debugging|sonnet|medium"]["n"], 4)   # his own: untouched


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
        (self.data / sl.OWNER_KEY_FILE).write_text("k" * 40, encoding="utf-8")
        self.assertEqual(self.mk(proof_fn=lambda: None).sync_savings()["status"], "no_proof")
        self.assertEqual(self.svc.posts, [])

    def test_off_switches(self):
        self.write([self.day(1)])
        self.assertEqual(self.mk(savings=False).sync_savings()["status"], "disabled")
        self.assertEqual(self.mk(enabled=False).sync_savings()["status"], "disabled")
        (self.data / "learning_switch.json").write_text(json.dumps({"state": "off"}), encoding="utf-8")
        self.assertEqual(self.mk().sync_savings()["status"], "learning_off")
        self.assertEqual(self.svc.posts, [])
        os.remove(self.data / "learning_switch.json")
        self.assertEqual(self.mk(savings=True).sync_savings()["status"], "sent")      # and on when it says so

    def test_a_missing_or_old_file_is_made_first_a_fresh_one_is_not(self):
        c = self.mk(runner=self.runner([self.day(1)]))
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

    def test_tick_does_both_and_keeps_its_old_answer(self):
        self.write([self.day(1)])
        self.assertEqual(self.mk().tick(), {"sync": "synced"})
        self.assertEqual([p for p, _ in self.svc.posts], ["/v1/sync", "/v1/savings"])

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


class TestPoolEvidence(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.path = self.dir / "shared_ratings.json"

    def write(self, table):
        self.path.write_text(json.dumps(table), encoding="utf-8")

    def test_half_weight_and_at_most_12_checks(self):
        self.write({"debugging|sonnet": {"good": 6, "n": 8, "installs": 1},
                    "debugging|haiku": {"good": 60, "n": 80, "installs": 10},
                    "chat|haiku": {"good": 1, "n": 2, "installs": 1}})
        self.assertEqual(sl.pool_evidence(self.path, "debugging"),
                         {"sonnet": [4.0, 3.0], "haiku": [12, 9.0]})

    def test_missing_or_broken_table_adds_nothing(self):
        self.assertEqual(sl.pool_evidence(self.path, "debugging"), {})
        self.path.write_bytes(b"\xff not json")
        self.assertEqual(sl.pool_evidence(self.path, "debugging"), {})
        self.write([1, 2])
        self.assertEqual(sl.pool_evidence(self.path, "debugging"), {})


class TestThePoolChangesThePick(Base):
    """The proof: what another PC learned, fetched by a sync, moves the confidence and the pick this PC shows."""

    def setUp(self):
        super().setUp()
        self.data = self.tmp / "pc"
        self.data.mkdir()
        self.learn = learning.Learning(self.data / "learning.db", clock=self.clock)
        self.svc = FakeService()
        self.addCleanup(self.svc.close)
        self.shared = sl.SharedLearning({"shared": {"enabled": True, "endpoint": self.svc.url}}, data_dir=self.data,
                                        clock=self.clock, proof_fn=proof)

    def plan(self):
        usage = {"context": 0, "warm": {}, "last_model": None}
        return route_hook.plan_options("debugging", "why does it crash on start", usage, False, self.learn,
                                       learning, {})

    def grid_rec(self, options, rec):
        grid = choices.build_grid(options, rec, "debugging", {"text": "why does it crash on start"}, {}, 88.0,
                                  ratings={})
        return next(c["model"] for c in grid if c["rec"])

    def test_a_synced_table_moves_the_confidence_the_pick_and_the_grid(self):
        rec, options = self.plan()
        self.assertEqual((rec, options["sonnet"]["conf"]), ("sonnet", 0.93))
        self.assertEqual(self.grid_rec(options, rec), "sonnet")
        self.svc.table = {"debugging|sonnet": {"good": 2, "n": 16, "installs": 3}}   # others: Sonnet falls short
        self.assertEqual(self.shared.tick(), {"sync": "synced"})
        rec, options = self.plan()
        # prior 16 checks at 0.93, plus 16 ratings at half weight (8 checks, 1 pass): (14.88 + 1) / 24
        self.assertEqual((options["sonnet"]["conf"], options["sonnet"]["checks"]), (0.66, 8.0))
        self.assertEqual(rec, "opus")
        self.assertEqual(self.grid_rec(options, rec), "opus")
        self.assertEqual(options["opus"]["conf"], 0.97)              # Opus is the reference: the pool leaves it
        self.assertEqual(self.learn.confidence("chat")["sonnet"]["checks"], 0.0)     # other kinds unmoved
        # the next sync takes it back (the others changed their mind): so does the pick
        self.clock.t += 30 * MIN
        self.svc.table = {}
        self.shared.tick()
        self.assertEqual(self.plan()[0], "sonnet")

    def test_own_evidence_still_counts_fully_beside_the_pool(self):
        t = self.learn.log_task("claude-code", "debugging", "sonnet", "ask", "x")
        self.learn.record_outcome(t, "user", "good", candidate="sonnet")             # weight 2
        (self.data / "shared_ratings.json").write_text(
            json.dumps({"debugging|sonnet": {"good": 0, "n": 4, "installs": 1}}), encoding="utf-8")
        got = self.learn.confidence("debugging")["sonnet"]
        self.assertEqual(got, {"conf": 0.84, "checks": 4.0})                          # (14.88 + 2) / 20

    def test_this_pcs_own_upload_is_not_read_back_into_its_numbers(self):
        """The service leaves the caller out of the table, so what this PC sent counts once: from its own store."""
        t = self.learn.log_task("claude-code", "debugging", "sonnet", "ask", "why does it crash")
        self.learn.record_outcome(t, "user", "bad", candidate="sonnet")
        before = self.learn.confidence("debugging")
        self.assertEqual(self.shared.sync()["rows"], 1)                              # sent; the others have none
        self.assertEqual(self.learn.confidence("debugging"), before)


@unittest.skipUnless(_sh.which("node"), "node not installed")
class TestWorkerJs(unittest.TestCase):
    def test_worker_js_tests_pass(self):
        r = subprocess.run(["node", "test_worker.mjs"], cwd=ROOT / "cloud", capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"(\d+)/\1 passed")      # every test passed, whatever their number


if __name__ == "__main__":
    unittest.main()
