"""Tests for chat_capture.py: finished claude.ai and desktop Chat tab turns logged on this PC with no text.

No network and no API call: the pick function is a fake. Each test has its own data folder.
Run from relay/: python -m unittest tests.test_chat_capture -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import chat_capture  # noqa: E402
import judge  # noqa: E402
import learning  # noqa: E402
import pause  # noqa: E402

NOW = 1_795_800_000.0
CFG = {"judge": {"enabled": True}}
PROMPT = "Explain how a bubble sort works, step by step, for a beginner. ZEBRAPROMPT"
REPLY = "It compares neighbours and swaps them until nothing moves. ZEBRAREPLY"
CONTEXT = "User: We are studying sorting. ZEBRACONTEXT\n\nClaude: Understood."


def body(**kw):
    b = {"surface": "web", "chat": "c" * 64, "turn": "t" * 64, "prompt": PROMPT, "reply": REPLY,
         "context": CONTEXT, "model": "opus", "effort": "high", "attachments": [], "unread_attachments": False}
    b.update(kw)
    return b


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-chat-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.learn = learning.Learning(self.dir / "learning.db", clock=lambda: NOW)

    def send(self, b=None, cfg=CFG, now=NOW, **kw):
        return chat_capture.handle(b or body(**kw), self.dir, cfg, now=now, learn=self.learn,
                                   pick_fn=lambda req, c, t: "sonnet")

    def texts(self):
        d = self.dir / "chat_turns"
        return sorted(d.glob("*")) if d.is_dir() else []

    def tasks(self):
        return self.learn._exec("SELECT source, suggested, routed_to, model, prompt_excerpt, sensitive FROM tasks",
                                fetch=True)

    def outcomes(self):
        return self.learn._exec("SELECT judge, verdict, candidate, note FROM outcomes", fetch=True)

    def assert_no_text_kept(self):
        self.assertEqual(self.texts(), [])
        for p in self.dir.rglob("*"):
            if p.is_file():
                self.assertNotIn(b"ZEBRA", p.read_bytes(), p.name)

    def left_over(self, chat="c" * 64, turn="t" * 64, ts=NOW):
        """A text file an older version left waiting."""
        p = chat_capture._file(self.dir, chat_capture._hash("web", chat, turn))
        chat_capture._write_json(p, {"chat": chat_capture._hash("web", chat), "ts": ts, "prompt": "ZEBRA"})
        return p


class Validation(Case):
    def test_bodies_that_break_the_contract_are_refused(self):
        bad = [None, [], body(surface="phone"), body(surface=[]), body(surface={}), body(chat=""),
               body(chat="x" * 129), body(turn=5), body(turn="x" * 129), body(prompt=None), body(reply=3),
               body(context=[]), body(attachments="a.pdf"), body(attachments=["a"] * 51), body(attachments=[1]),
               body(unread_attachments="no")]
        for b in bad:
            with self.subTest(b=str(b)[:60]):
                with self.assertRaises(ValueError) as e:
                    chat_capture.handle(b, self.dir, CFG, now=NOW, learn=self.learn)
                self.assertNotIn("ZEBRA", str(e.exception))
        self.assertEqual(self.texts(), [])
        self.assertEqual(self.tasks(), [])

    def test_limits_at_the_edge_are_accepted(self):
        self.send(chat="x" * 128, turn="y" * 128, attachments=["a.txt"] * 50)
        self.assertEqual(len(self.tasks()), 1)


class Logged(Case):
    def test_a_turn_is_logged_with_no_text(self):
        out = self.send()
        self.assertEqual((out["ok"], out["stored"], out["why"]), (True, False, "counted only"))
        self.assertEqual(self.tasks(), [("chat-web", "sonnet", None, "opus", "", 0)])
        self.assert_no_text_kept()

    def test_the_task_keeps_the_size_effort_and_file_flag_but_no_text(self):
        # no prompt text is stored for a chat turn, so the pool takes its size from these (rule 126)
        self.send(attachments=["plan.pdf"])
        row = self.learn._exec("SELECT words, effort, has_attachment FROM tasks", fetch=True)
        self.assertEqual(row, [(len(PROMPT.split()), "high", 1)])
        self.send(chat="d" * 64, turn="v" * 64, effort=None, attachments=[])
        row = self.learn._exec("SELECT words, effort, has_attachment FROM tasks ORDER BY id DESC LIMIT 1", fetch=True)
        self.assertEqual(row, [(len(PROMPT.split()), None, 0)])

    def test_a_longer_copy_is_no_second_turn(self):
        self.send()
        for kw in ({}, {"reply": REPLY + " And then it stops."}, {"turn": "u", "reply": REPLY + "\n\nAnd then it stops."}):
            self.assertEqual(self.send(**kw)["why"], "already recorded", kw)
        self.assertEqual(len(self.tasks()), 1)

    def test_a_longer_copy_with_a_shortened_middle_is_the_same_turn(self):
        start = "step " * 6000
        self.send(reply=start + "end one")
        self.send(turn="u", reply=start + "[middle shortened] the real, later end")
        self.assertEqual(len(self.tasks()), 1)

    def test_a_retry_of_a_first_message_is_not_a_second_first_message(self):
        with mock.patch.object(judge, "shown_row", return_value={"pick": "sonnet", "picker": "10p", "first": True}):
            self.send(context="")
            self.send(context="", turn="u", reply="A different answer, written again from the start.")
        self.assertEqual(len(self.tasks()), 2)
        routes = (self.dir / "v5_routes.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(routes), 1)

    def test_a_read_that_is_not_a_dict_clears_the_old_one(self):
        chat_capture.note_read("k", {"picker": "17p"})
        chat_capture.note_read("k", None)
        self.assertNotIn("k", chat_capture._READS)

    def test_a_retry_or_another_message_is_a_new_turn(self):
        self.send()
        self.send(turn="u", reply="A different answer to the same message, written again from the start.")
        self.send(turn="v", prompt=PROMPT + " again", reply=REPLY + " more")
        self.send(turn="w", chat="d", reply=REPLY + " more")
        self.assertEqual(len(self.tasks()), 4)

    def test_the_pick_is_the_one_the_chip_showed(self):
        judge.note_shown(self.dir, PROMPT, "haiku", "extension", NOW - 20)
        self.send()
        self.assertEqual(self.tasks()[0][2], "haiku")

    def test_sensitive_text_is_not_kept_wherever_it_is(self):
        secret = "my email is someone@example.com"
        for key in ("prompt", "reply", "context"):
            with self.subTest(key=key):
                self.assertEqual(self.send(**{key: secret}, turn=key)["why"], "sensitive: nothing kept")
        self.assertEqual(self.send(attachments=["someone@example.com.txt"])["why"], "sensitive: nothing kept")
        self.assertEqual(self.tasks(), [])

    def test_a_private_term_from_his_list_is_not_kept(self):
        with mock.patch("privacy.load_terms", return_value=["Zorbulon"]):
            for key in ("prompt", "reply", "context"):
                with self.subTest(key=key):
                    self.assertEqual(self.send(**{key: "ask Zorbulon about it"}, turn=key)["why"], "sensitive: nothing kept")
        self.assertEqual(self.tasks(), [])
        with mock.patch("privacy.load_terms", return_value=[]):
            self.send(prompt=PROMPT + " ask Zorbulon", turn="free")
        self.assertEqual(len(self.tasks()), 1)

    def test_a_sensitive_longer_reply_deletes_the_shorter_copy(self):
        self.send()
        self.left_over()
        self.send(reply=REPLY + " Write to someone@example.com")
        self.assertEqual(self.texts(), [])

    def test_someone_elses_chat_keeps_nothing_from_then_on(self):
        self.left_over()
        self.assertEqual(self.send(prompt="/asha-mode", turn="2")["why"], "someone else's chat: nothing kept")
        self.assertEqual(self.texts(), [])
        self.send(turn="3", context="")
        self.assertEqual(self.tasks(), [])
        self.send(chat="other", turn="4")
        self.assertEqual(len(self.tasks()), 1)

    def test_the_command_in_the_context_excludes_the_chat(self):
        self.send(context="User: /meera-mode\n\nClaude: Hello")
        self.send(turn="2", context="")
        self.assertEqual(self.tasks(), [])

    def test_the_command_is_remembered_while_judging_is_off_or_paused(self):
        self.send(prompt="/asha-mode", cfg={})
        self.send(turn="2", context="")
        pause.set_paused(None, NOW, self.dir)
        self.send(chat="p", prompt="/asha-mode")
        pause.resume(self.dir)
        self.send(chat="p", turn="2", context="")
        self.assertEqual((self.texts(), self.tasks()), ([], []))

    def test_every_kind_of_turn_is_counted_and_keeps_no_text(self):
        for i, kw in enumerate(({"model": None}, {"model": "fable"}, {"unread_attachments": True}, {"prompt": "ok thanks"},
                                {"unfinished": True}, {"reply": "Half an answer ZEBRA. API Error: overloaded"})):
            with self.subTest(kw=kw):
                self.assertEqual(self.send(chat=str(i), turn=str(i), **kw)["why"], "counted only")
        self.assertEqual(len(self.tasks()), 6)
        self.assert_no_text_kept()

    def test_closed_learning_still_counts_the_turn_but_keeps_no_text(self):
        """Fault of 4 to 31 Dec 2026: with learning closed no Chat tab turn was logged at all, so the free use counts and
        "Fable after a bad Opus reply" saw none."""
        closed = {**CFG, "learning": {"closed": True}}
        friend = {"judge": {"enabled": False}, "learning": {"closed": True}}        # what every pack ships
        for i, cfg in enumerate((closed, friend, {})):
            with self.subTest(cfg=cfg):
                judge.note_shown(self.dir, PROMPT, "sonnet", "extension", NOW - 20, picker="10p", first=True)
                self.send(cfg=cfg, chat=str(i), context="")
                self.send(cfg=cfg, chat=str(i), context="", turn="u", reply=REPLY + " More.")
        self.assertEqual(self.tasks(), [("chat-web", "sonnet", "sonnet", "opus", "", 0)] * 3)     # the longer copy is no second turn
        self.assertEqual(len((self.dir / "v5_routes.jsonl").read_text(encoding="utf-8").splitlines()), 3)
        self.assert_no_text_kept()
        for kw in ({"prompt": "my email is someone@example.com"}, {"prompt": "/asha-mode"}):
            self.send(cfg=closed, chat="p", turn=str(kw), **kw)
        self.assertEqual(len(self.tasks()), 3)

    def test_paused_or_empty_keeps_nothing(self):
        self.assertEqual(self.send(reply="  ")["why"], "no message or no reply")
        pause.set_paused(None, NOW, self.dir)
        self.assertEqual(self.send()["why"], "Relay is paused")
        self.assertEqual((self.texts(), self.tasks()), ([], []))

    def test_the_sender_says_which_pick_was_on_screen(self):
        judge.note_shown(self.dir, PROMPT, "haiku", "extension", NOW - 20)
        self.send(shown="opus")
        self.assertEqual(self.tasks()[0][2], "opus")
        self.send(chat="d", turn="2", shown="none")             # no pick had appeared when he sent it
        self.assertIsNone(self.tasks()[1][2])
        self.send(chat="e", turn="3", shown="gpt")              # not an answer: the old way
        self.assertEqual(self.tasks()[2][2], "haiku")

    def test_the_senders_chat_size_is_used_for_the_computed_pick(self):
        seen = []

        def pick(req, cfg, now):
            seen.append(req["chat_tokens"])
            return "sonnet"
        for i, kw in enumerate(({"chat_tokens": 90000}, {}, {"chat_tokens": "many"}, {"chat_tokens": -5})):
            chat_capture.handle(body(chat=str(i), turn=str(i), **kw), self.dir, CFG, now=NOW, learn=self.learn,
                                pick_fn=pick)
        self.assertEqual(seen, [90000] + [len(CONTEXT) // 4] * 3)


class Deleted(Case):
    def test_nothing_an_older_version_left_stays_longer_than_three_days(self):
        self.left_over()
        (self.dir / "chat_turns" / "leftover.tmp").write_text("not json ZEBRA", encoding="utf-8")
        chat_capture.purge(self.dir, NOW + chat_capture.MAX_AGE_S - 1)
        self.assertEqual(len(self.texts()), 1)
        chat_capture.purge(self.dir, NOW + chat_capture.MAX_AGE_S)
        self.assertEqual(self.texts(), [])

    def test_the_worker_purges_even_with_judging_off(self):
        self.left_over()
        w = judge.Worker(self.dir, lambda: self.learn, lambda: {})
        w.last_stats = NOW + chat_capture.MAX_AGE_S
        w.tick({}, now=NOW + chat_capture.MAX_AGE_S)
        self.assertEqual(self.texts(), [])


class ComputedPick(Case):
    def test_it_makes_no_network_call(self):
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        req = {"text": PROMPT, "typed": PROMPT, "first": True, "current": "opus", "chat_tokens": 0,
               "attachments": 0, "files": [], "pasted_chars": 0, "surface": "extension", "log": False,
               "session": None, "effort": None, "fast": True}
        with mock.patch("socket.socket.connect", side_effect=AssertionError("network")) as conn, \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("network")) as url:
            pick = chat_capture.computed_pick(req, cfg, NOW)
        self.assertEqual((conn.call_count, url.call_count), (0, 0))
        self.assertIn(pick, ("haiku", "sonnet", "opus"))


if __name__ == "__main__":
    unittest.main()
