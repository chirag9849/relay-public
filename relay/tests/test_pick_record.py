"""Tests for pick_record.py: the pick shown for each message is recorded on every surface (4 Dec 2026, 248 of 346
messages had none). The guard: a surface that shows a pick and writes no row fails here.

Temp data folders only, no network, no key."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
RELAY = HERE.parent
sys.path.insert(0, str(RELAY))
sys.path.insert(0, str(RELAY / "hooks"))

import judge  # noqa: E402
import learning  # noqa: E402
import pick_record  # noqa: E402
import route_hook  # noqa: E402
import smart_route  # noqa: E402

from tests.test_server_v3 import V3Case  # noqa: E402


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-pick-")
        self.addCleanup(self.tmp.cleanup)
        self.learn = learning.Learning(Path(self.tmp.name) / "learning.db")

    def task(self, source="claude-code"):
        return self.learn.log_task(source, "debugging", "claude", "ask", "fix it")

    def test_a_row_per_task_with_no_text(self):
        t = self.task()
        self.assertTrue(pick_record.record(self.learn, t, "code", "Sonnet", "HIGH", True, "chip", now=5.0))
        self.assertEqual(pick_record.get(self.learn, t),
                         {"task": t, "ts": 5.0, "surface": "code", "pick": "sonnet", "effort": "high", "shown": True,
                          "source": "chip", "why": ""})
        cols = [r[1] for r in self.learn._exec("PRAGMA table_info(pick_shown)", fetch=True)]
        self.assertNotIn("text", " ".join(cols))
        self.assertNotIn("hash", " ".join(cols))

    def test_a_shown_pick_is_not_replaced_by_an_unshown_one_except_by_sent(self):
        t = self.task()
        pick_record.record(self.learn, t, "code", "opus", None, True, "chip")
        self.assertFalse(pick_record.record(self.learn, t, "code", "haiku", None, False, "unseen"))
        self.assertEqual(pick_record.get(self.learn, t)["pick"], "opus")
        self.assertTrue(pick_record.record(self.learn, t, "code", None, None, False, "sent", "nothing on the chip"))
        self.assertEqual((pick_record.get(self.learn, t)["pick"], pick_record.get(self.learn, t)["shown"]), (None, False))

    def test_bad_values_are_cleaned_and_nothing_raises(self):
        t = self.task()
        pick_record.record(self.learn, t, "code", "gpt", "turbo", True, "whatever")
        r = pick_record.get(self.learn, t)
        self.assertEqual((r["pick"], r["effort"], r["shown"], r["source"]), (None, None, False, "unseen"))
        self.assertFalse(pick_record.record(None, t, "code", "opus"))
        self.assertFalse(pick_record.record(object(), t, "code", "opus"))

    def test_health_counts_messages_without_a_pick(self):
        now = time.time()
        a, b, c = self.task(), self.task("chat-desktop"), self.task()
        self.task("claude-code-test")               # a test message: not counted
        pick_record.record(self.learn, a, "code", "opus", None, True, "mod")
        pick_record.record(self.learn, b, "desktop", "haiku", None, False, "computed")
        h = pick_record.health(self.learn, now + 1)
        self.assertEqual((h["messages"], h["with_pick"], h["shown"], h["no_record"], h["no_pick"]), (3, 2, 1, 1, 1))
        self.assertEqual(h["share_no_pick"], round(1 / 3, 3))

    def test_the_health_cli_reads_only_and_prints_counts(self):
        t = self.task()
        pick_record.record(self.learn, t, "code", "opus", None, True, "mod")
        db = Path(self.tmp.name) / "learning.db"
        before = db.read_bytes()
        out = subprocess.run([sys.executable, "-I", str(RELAY / "pick_record.py"), "--health", "--db", str(db)],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["messages"], 1)
        self.assertEqual(db.read_bytes(), before)
        # an old database with no table: every message counts as missing
        old = Path(self.tmp.name) / "old.db"
        con = sqlite3.connect(old)
        con.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY, ts REAL, source TEXT)")
        con.execute("INSERT INTO tasks (ts, source) VALUES (?, 'claude-code')", (time.time(),))
        con.commit()
        con.close()
        out = subprocess.run([sys.executable, "-I", str(RELAY / "pick_record.py"), "--health", "--db", str(old)],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(json.loads(out.stdout)["no_record"], 1)

    def test_judge_code_pick_reads_the_record_first(self):
        t = self.task()
        pick_record.record(self.learn, t, "code", "sonnet", None, True, "chip")
        self.assertEqual(judge.code_pick(self.tmp.name, None, "", time.time(), t, self.learn), ("sonnet", "record"))
        u = self.task()
        pick_record.record(self.learn, u, "code", "haiku", None, False, "unseen")
        self.assertEqual(judge.code_pick(self.tmp.name, "opus", "", time.time(), u, self.learn), ("opus", "hook"))
        self.assertEqual(judge.code_pick(self.tmp.name, None, "", time.time(), u, self.learn), ("haiku", "unseen"))


class HookSurface(unittest.TestCase):
    """The Code tab: every path in route_hook._handle that logs a task writes a row."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-pick-hook-")
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.cfg = {"learning": {"shadow_until": "2099-01-01"}, "router_v5": {"enabled": False}}
        for p in (mock.patch.object(route_hook, "DATA_DIR", d),
                  mock.patch.object(route_hook, "STATE_PATH", d / "hook_state.json"),
                  mock.patch.object(route_hook, "_config", lambda: self.cfg),
                  mock.patch.object(route_hook, "_sensitive", lambda t: []),
                  mock.patch.object(smart_route, "_key", lambda name: None)):
            p.start()
            self.addCleanup(p.stop)
        self.learn = learning.Learning(d / "learning.db", config=self.cfg)

    def send(self, prompt, session="s1", now=None):
        return route_hook.handle({"prompt": prompt, "session_id": session}, now)

    def last(self):
        tid = self.learn._exec("SELECT max(id) FROM tasks WHERE source='claude-code'", fetch=True)[0][0]
        return tid, pick_record.get(self.learn, tid)

    def test_the_mod_s_question_is_recorded_as_shown(self):
        self.send("rewrite this paragraph to sound more formal: hello team")
        tid, row = self.last()
        self.assertIsNotNone(row, "the hook logged a task and recorded no pick")
        self.assertEqual((row["pick"], row["shown"], row["source"]), ("haiku", True, "mod"))

    def test_with_the_chip_on_the_chip_s_answer_is_recorded(self):
        now = time.time()
        text = "rewrite this paragraph to sound more formal: hello team"
        judge.note_shown(self.tmp.name, text, "sonnet", "code", now - 4, effort="low")
        with mock.patch.object(route_hook, "code_chip_active", lambda *a, **k: True):
            self.send(text, now=now)
        tid, row = self.last()
        self.assertEqual((row["pick"], row["effort"], row["shown"], row["source"]), ("sonnet", "low", True, "chip"))
        self.assertIsNone(self.learn._exec("SELECT routed_to FROM tasks WHERE id=?", (tid,), fetch=True)[0][0])

    def test_with_the_chip_on_other_words_take_the_nearest_answer(self):
        now = time.time()
        judge.note_shown(self.tmp.name, "rewrite this", "opus", "code", now - 20)
        with mock.patch.object(route_hook, "code_chip_active", lambda *a, **k: True):
            self.send("rewrite this\n\n<pasted_content>a long block</pasted_content>", now=now)
        row = self.last()[1]
        self.assertEqual((row["pick"], row["shown"], row["source"]), ("opus", True, "chip-nearest"))

    def test_with_the_chip_on_and_no_answer_the_worked_out_pick_is_kept_unseen(self):
        with mock.patch.object(route_hook, "code_chip_active", lambda *a, **k: True):
            self.send("rewrite this paragraph to sound more formal: hello team")
        row = self.last()[1]
        self.assertIsNotNone(row)
        self.assertEqual((row["shown"], row["source"], row["why"]), (False, "unseen", "the chip had no answer for it"))
        self.assertIn(row["pick"], pick_record.FAMILIES)

    def test_with_the_chip_on_no_model_is_asked(self):
        self.cfg["smart_router"] = {"enabled": True}
        for active, asked in ((True, False), (False, True)):
            with mock.patch.object(route_hook, "code_chip_active", lambda *a, **k: active), \
                    mock.patch.object(route_hook, "wants_haiku", return_value=True), \
                    mock.patch.object(route_hook, "haiku_pick", return_value=None) as haiku, \
                    mock.patch.object(route_hook, "apply_v5", return_value=None) as v5:
                self.send("rewrite this paragraph to sound more formal: hello team", session="chip-%s" % active)
            self.assertEqual((haiku.called, v5.called), (asked, asked), "chip on: %s" % active)

    def test_a_mode_s_switch_is_recorded(self):
        self.send("mode decider")
        self.send("Build a DCF valuation for a listed food delivery company with WACC and terminal value")
        row = self.last()[1]
        self.assertIsNotNone(row)
        self.assertEqual(row["source"], "mode")

    def test_every_logged_code_message_has_a_row(self):
        for p in ("fix the login bug", "write a regex for emails", "mode decider", "summarise this text please",
                  "mode claude", "explain recursion"):
            self.send(p)
        tasks = [r[0] for r in self.learn._exec("SELECT id FROM tasks WHERE source='claude-code'", fetch=True)]
        self.assertTrue(tasks)
        self.assertEqual([t for t in tasks if pick_record.get(self.learn, t) is None], [])


class ServerSurface(V3Case):
    """/route notes the effort, /sent records the pick at the send."""
    TEXT = "Please fix the login bug in the settings page of my app ZEBRA"

    def setUp(self):
        super().setUp()
        self.clock = [1_795_800_000.0]
        self.httpd.clock = lambda: self.clock[0]
        self.httpd.sent_inline = True
        self.learn = learning.Learning(Path(self.tmp.name) / "learning.db", clock=lambda: self.clock[0])
        self.httpd.learning = self.learn
        import server
        for name, value in (("SENT_WAIT_S", 0.3), ("SENT_POLL_S", 0.05)):
            p = mock.patch.object(server, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_route_then_sent_records_the_pick_and_its_effort(self):
        self.post_json("/route", {"text": self.TEXT, "surface": "code"})
        rows = json.loads((Path(self.tmp.name) / judge.SHOWN_NAME).read_text(encoding="utf-8"))
        self.assertEqual(rows[-1]["effort"], "medium")
        tid = self.learn.log_task("claude-code", "debugging", "claude", "ask", self.TEXT)
        self.post_json("/sent", {"surface": "code", "text": self.TEXT, "pick": "sonnet", "ago_ms": 500})
        row = pick_record.get(self.learn, tid)
        self.assertIsNotNone(row, "/sent linked the message and recorded no pick")
        self.assertEqual((row["pick"], row["effort"], row["shown"], row["source"]), ("sonnet", "medium", True, "sent"))
        self.assertNotIn("ZEBRA", json.dumps(row))

    def test_sent_with_no_pick_records_that(self):
        tid = self.learn.log_task("claude-code", "debugging", "claude", "ask", self.TEXT)
        self.post_json("/sent", {"surface": "code", "text": self.TEXT, "pick": "none", "ago_ms": 500})
        row = pick_record.get(self.learn, tid)
        self.assertEqual((row["pick"], row["shown"], row["source"]), (None, False, "sent"))

    def test_sent_links_the_one_message_by_time_when_the_words_differ(self):
        tid = self.learn.log_task("claude-code", "debugging", "claude", "ask", "something the hook saw differently")
        self.post_json("/sent", {"surface": "code", "text": self.TEXT, "pick": "opus", "ago_ms": 500})
        row = pick_record.get(self.learn, tid)
        self.assertEqual((row["pick"], row["source"], row["why"]), ("opus", "sent", "matched by time only"))

    def test_two_messages_in_the_window_are_not_guessed(self):
        a = self.learn.log_task("claude-code", "debugging", "claude", "ask", "first different words here")
        b = self.learn.log_task("claude-code", "debugging", "claude", "ask", "second different words here")
        self.post_json("/sent", {"surface": "code", "text": self.TEXT, "pick": "opus", "ago_ms": 500})
        self.assertEqual([pick_record.get(self.learn, t) for t in (a, b)], [None, None])


class ChatSurface(unittest.TestCase):
    """chat_capture.handle: the sender's pick, the chip's answer, or the worked-out one (unseen)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-pick-chat-")
        self.addCleanup(self.tmp.cleanup)
        self.learn = learning.Learning(Path(self.tmp.name) / "learning.db")

    def turn(self, shown, prompt="Suggest some trip ideas for Goa in December", cid="c1"):
        import chat_capture
        body = {"surface": "desktop", "chat": "c" * 64, "turn": cid * 32, "prompt": prompt,
                "reply": "Here are some ideas for the trip, with places to stay and things to do.", "context": "",
                "model": "sonnet", "effort": "medium", "attachments": [], "unread_attachments": False, "shown": shown}
        cfg = {"judge": {"enabled": True, "inr_per_usd": 88, "window_days": 14, "week_total_inr": [500, 250]}}
        return chat_capture.handle(body, self.tmp.name, cfg, time.time(), self.learn,
                                   pick_fn=lambda *a, **k: "haiku")

    def only(self):
        tid = self.learn._exec("SELECT max(id) FROM tasks", fetch=True)[0][0]
        return pick_record.get(self.learn, tid)

    def test_the_sender_s_pick_is_recorded_as_shown(self):
        self.turn("opus")
        row = self.only()
        self.assertIsNotNone(row, "a chat turn was logged and no pick recorded")
        self.assertEqual((row["pick"], row["shown"], row["source"]), ("opus", True, "sender"))

    def test_no_shown_pick_keeps_the_worked_out_one_unseen(self):
        self.turn("none")
        row = self.only()
        self.assertEqual((row["pick"], row["shown"], row["source"]), ("haiku", False, "computed"))
        self.assertEqual(row["why"], "the sender said no pick was shown")

    def test_msg_stats_uses_the_recorded_pick_for_a_chat_row(self):
        import msg_stats
        self.turn("none")
        rows, _ = msg_stats._chat_rows(self.tmp.name, self.learn, 0, {})
        self.assertEqual((rows[-1]["pick"], rows[-1].get("seen")), ("haiku", False))
        self.assertNotEqual(rows[-1]["verdict"], "pick unknown")


class Recovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-recover-")
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        if not (RELAY / "eval" / "recover_picks.py").exists():
            self.skipTest("eval/recover_picks.py is private (not in the public copy)")
        self.learn = learning.Learning(self.d / "learning.db")
        sys.path.insert(0, str(RELAY / "eval"))
        self.addCleanup(sys.path.remove, str(RELAY / "eval"))
        import recover_picks
        self.rp = recover_picks

    def test_counts_then_apply_with_a_backup(self):
        now = time.time()
        hooked = self.learn.log_task("claude-code", "x", "claude", "ask", "a")
        self.learn.update_task(hooked, routed_to="opus")
        routed = self.learn.log_task("claude-code", "x", "claude", "ask", "b")
        (self.d / "v5_routes.jsonl").write_text(json.dumps({"task": routed, "surface": "code", "rec": "sonnet"}) + "\n")
        worded = self.learn.log_task("claude-code", "x", "claude", "ask", "fix  the bug")
        judge.note_shown(self.d, "fix the bug", "haiku", "code", now)
        timed = self.learn.log_task("claude-code", "x", "claude", "ask", "z" * 400)
        chat = self.learn.log_task("chat-desktop", "x", "sonnet", "ask", "")
        nothing = self.learn.log_task("chat-desktop", "x", None, "ask", "")
        done = self.learn.log_task("claude-code", "x", "claude", "ask", "c")
        pick_record.record(self.learn, done, "code", "opus", None, True, "mod")
        db = self.d / "learning.db"
        before = db.read_bytes()
        out = subprocess.run([sys.executable, "-I", str(RELAY / "eval" / "recover_picks.py"), "--data", str(self.d)],
                             capture_output=True, text=True, timeout=30)
        c = json.loads(out.stdout)
        self.assertEqual(db.read_bytes(), before)
        self.assertEqual((c["messages"], c["already_recorded"], c["missing"], c["by_task"], c["by_route"],
                          c["by_chip_words"], c["time_only"], c["none"]), (7, 1, 6, 2, 1, 1, 1, 1))
        out = subprocess.run([sys.executable, "-I", str(RELAY / "eval" / "recover_picks.py"), "--data", str(self.d),
                              "--apply"], capture_output=True, text=True, timeout=30)
        c = json.loads(out.stdout)
        self.assertEqual(c["written"], 4)
        self.assertTrue((self.d / c["backup"]).exists())
        self.assertEqual({t: (pick_record.get(self.learn, t) or {}).get("pick")
                          for t in (hooked, routed, worded, timed, chat, nothing, done)},
                         {hooked: "opus", routed: "sonnet", worded: "haiku", timed: None, chat: "sonnet",
                          nothing: None, done: "opus"})
        self.assertEqual(pick_record.get(self.learn, routed)["shown"], False)
        self.assertEqual(pick_record.get(self.learn, done)["source"], "mod")


class PackShipsIt(unittest.TestCase):
    def test_pick_record_is_on_the_pack_allow_list(self):
        if not (RELAY.parent / "relay-pack" / "build_pack.py").exists():
            self.skipTest("build_pack.py is private (not in the public copy)")
        sys.path.insert(0, str(RELAY.parent / "relay-pack"))
        self.addCleanup(sys.path.remove, str(RELAY.parent / "relay-pack"))
        import build_pack
        self.assertIn("pick_record.py", build_pack.RELAY_MODULES)


if __name__ == "__main__":
    unittest.main()
