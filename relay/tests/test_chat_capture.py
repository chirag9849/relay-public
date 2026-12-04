"""Tests for chat_capture.py: finished claude.ai and desktop Chat tab turns kept on this PC for the judge.

No network and no API call: the pick function and the judge's `post` are fakes. Each test has its own data folder.
Run from relay/: python -m unittest tests.test_chat_capture -v
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import random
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
# the judge buys checks only inside its two weeks; the start is long enough before NOW to be inside them
CFG = {"judge": {"enabled": True, "inr_per_usd": 88, "window_days": 14, "week_total_inr": [500, 250]}}
PROMPT = "Explain how a bubble sort works, step by step, for a beginner. ZEBRAPROMPT"
REPLY = "It compares neighbours and swaps them until nothing moves. ZEBRAREPLY"
CONTEXT = "User: We are studying sorting. ZEBRACONTEXT\n\nClaude: Understood."


def body(**kw):
    b = {"surface": "web", "chat": "c" * 64, "turn": "t" * 64, "prompt": PROMPT, "reply": REPLY,
         "context": CONTEXT, "model": "opus", "effort": "high", "attachments": [], "unread_attachments": False}
    b.update(kw)
    return b


def api_reply(text):
    return "ok", {"content": [{"type": "text", "text": text}],
                  "usage": {"input_tokens": 1000, "output_tokens": 500}}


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

    def assert_no_text_outside_the_waiting_file(self):
        for p in self.dir.rglob("*"):
            if p.is_file() and p.parent.name != "chat_turns":
                self.assertNotIn(b"ZEBRA", p.read_bytes(), p.name)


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
        self.assertTrue(self.send(chat="x" * 128, turn="y" * 128, attachments=["a.txt"] * 50)["stored"])

    def test_long_text_is_clipped_before_it_is_stored(self):
        self.send(prompt="word " * 20000, reply="more " * 40000, context="old " * 5000)
        row = json.loads(self.texts()[0].read_text(encoding="utf-8"))
        o = judge.opts(CFG)
        self.assertLessEqual(len(row["prompt"]), o["prompt_chars"] + 30)
        self.assertLessEqual(len(row["answer"]), o["answer_chars"] + 30)
        self.assertLessEqual(len(row["context"]), o["context_chars"])


class Stored(Case):
    def test_a_turn_is_stored_and_queued_with_no_text_elsewhere(self):
        out = self.send()
        self.assertEqual((out["ok"], out["stored"]), (True, True))
        self.assertEqual(len(self.texts()), 1)
        q = judge.load_queue(self.dir)
        self.assertEqual((len(q), q[0]["model"], q[0]["pick"]), (1, "opus", None))
        self.assertEqual(self.tasks(), [("chat-web", "sonnet", None, "opus", "", 0)])
        self.assert_no_text_outside_the_waiting_file()

    def test_the_task_keeps_the_size_effort_and_file_flag_but_no_text(self):
        # no prompt text is stored for a chat turn, so the pool takes its size from these (rule 126)
        self.send(attachments=["plan.pdf"])
        row = self.learn._exec("SELECT words, effort, has_attachment FROM tasks", fetch=True)
        self.assertEqual(row, [(len(PROMPT.split()), "high", 1)])
        self.send(chat="d" * 64, turn="v" * 64, effort=None, attachments=[])
        row = self.learn._exec("SELECT words, effort, has_attachment FROM tasks ORDER BY id DESC LIMIT 1", fetch=True)
        self.assertEqual(row, [(len(PROMPT.split()), None, 0)])

    def test_the_longer_reply_replaces_the_shorter_one(self):
        self.send()
        self.assertFalse(self.send()["stored"])
        self.assertFalse(self.send(reply="short")["stored"])
        self.assertTrue(self.send(reply=REPLY + " And then it stops.")["stored"])
        self.assertIn("then it stops", self.texts()[0].read_text(encoding="utf-8"))
        self.assertEqual((len(self.texts()), len(judge.load_queue(self.dir)), len(self.tasks())), (1, 1, 1))

    def test_a_longer_copy_under_a_new_turn_id_is_judged_once(self):
        self.send()
        self.assertTrue(self.send(turn="u", reply=REPLY + "\n\nAnd then it stops.")["stored"])
        self.assertEqual((len(self.texts()), len(judge.load_queue(self.dir)), len(self.tasks())), (1, 1, 1))
        chat_capture.done(self.dir, judge.load_queue(self.dir)[0]["capture"])
        self.assertEqual(self.send(turn="v", reply=REPLY + " And then it stops. Done.")["why"], "already judged")
        self.assertEqual((self.texts(), len(self.tasks())), ([], 1))

    def test_a_longer_copy_with_a_shortened_middle_is_the_same_turn(self):
        start = "step " * 6000
        self.send(reply=start + "end one")
        self.send(turn="u", reply=start + "[middle shortened] the real, later end")
        self.assertEqual((len(self.texts()), len(self.tasks())), (1, 1))

    def shadow_send(self, row, **kw):
        import picker_shadow
        self.addCleanup(picker_shadow._chats.clear)
        with mock.patch.object(judge, "shown_row", return_value=row):
            return self.send(shown=None, **kw)

    def test_a_shorter_earlier_copy_arriving_late_is_the_same_turn(self):
        self.send(reply=REPLY + " and a good deal more words after it")
        self.assertEqual(self.send(turn="u", reply=REPLY + " and a good")["why"], "already stored")
        self.assertEqual((len(self.texts()), len(self.tasks())), (1, 1))

    def test_a_retry_of_a_first_message_is_not_a_second_first_message(self):
        import picker_shadow
        row = {"pick": "sonnet", "picker": "17p", "first": True}
        picker_shadow._chats.clear()
        self.shadow_send(row, context="")
        self.shadow_send(row, context="", turn="u", reply="A different answer, written again from the start.")
        self.assertEqual(len(self.tasks()), 2)
        self.assertEqual(len(picker_shadow._chats), 1)
        routes = (self.dir / "v5_routes.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(routes), 1)

    def test_a_first_message_with_pasted_text_is_not_shadowed(self):
        import picker_shadow
        picker_shadow._chats.clear()
        self.shadow_send({"pick": "sonnet", "picker": "17p", "first": True, "pasted_chars": 900}, context="")
        self.assertEqual(picker_shadow._chats, [])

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
        self.assertEqual(judge.load_queue(self.dir)[0]["pick"], "haiku")

    def test_sensitive_text_is_not_kept_wherever_it_is(self):
        secret = "my email is someone@example.com"
        for key in ("prompt", "reply", "context"):
            with self.subTest(key=key):
                self.assertFalse(self.send(**{key: secret}, turn=key)["stored"])
        self.assertFalse(self.send(attachments=["someone@example.com.txt"])["stored"])
        self.assertEqual((self.texts(), self.tasks(), judge.load_queue(self.dir)), ([], [], []))

    def test_a_private_term_from_his_list_is_not_kept(self):
        with mock.patch("privacy.load_terms", return_value=["Zorbulon"]):
            for key in ("prompt", "reply", "context"):
                with self.subTest(key=key):
                    self.assertFalse(self.send(**{key: "ask Zorbulon about it"}, turn=key)["stored"])
        self.assertEqual((self.texts(), self.tasks(), judge.load_queue(self.dir)), ([], [], []))
        with mock.patch("privacy.load_terms", return_value=[]):
            self.assertTrue(self.send(prompt=PROMPT + " ask Zorbulon", turn="free")["stored"])

    def test_a_sensitive_longer_reply_deletes_the_shorter_copy(self):
        self.send()
        self.send(reply=REPLY + " Write to someone@example.com")
        self.assertEqual(self.texts(), [])

    def test_someone_elses_chat_keeps_nothing_from_then_on(self):
        self.send()
        self.assertFalse(self.send(prompt="/asha-mode", turn="2")["stored"])
        self.assertEqual(self.texts(), [])
        self.assertFalse(self.send(turn="3", context="")["stored"])
        self.assertTrue(self.send(chat="other", turn="4")["stored"])

    def test_the_command_in_the_context_excludes_the_chat(self):
        self.assertFalse(self.send(context="User: /meera-mode\n\nClaude: Hello")["stored"])
        self.assertFalse(self.send(turn="2", context="")["stored"])
        self.assertEqual(self.tasks(), [])

    def test_the_command_is_remembered_while_judging_is_off_or_paused(self):
        self.send(prompt="/asha-mode", cfg={})
        self.assertFalse(self.send(turn="2", context="")["stored"])
        pause.set_paused(None, NOW, self.dir)
        self.send(chat="p", prompt="/asha-mode")
        pause.resume(self.dir)
        self.assertFalse(self.send(chat="p", turn="2", context="")["stored"])
        self.assertEqual((self.texts(), self.tasks()), ([], []))

    def test_counted_only(self):
        for i, kw in enumerate(({"model": None}, {"model": "fable"}, {"unread_attachments": True},
                                {"prompt": "ok thanks"})):
            with self.subTest(kw=kw):
                self.assertFalse(self.send(chat=str(i), turn=str(i), **kw)["stored"])
        self.assertEqual(len(self.tasks()), 4)
        self.assertEqual((self.texts(), judge.load_queue(self.dir)), ([], []))
        self.assert_no_text_outside_the_waiting_file()

    def test_off_paused_or_empty_keeps_nothing(self):
        self.assertFalse(self.send(cfg={})["stored"])
        self.assertFalse(self.send(reply="  ")["stored"])
        pause.set_paused(None, NOW, self.dir)
        self.assertFalse(self.send()["stored"])
        self.assertEqual((self.texts(), self.tasks()), ([], []))


    def test_a_broken_off_or_stopped_reply_is_counted_but_never_judged(self):
        for i, kw in enumerate(({"reply": "Half an answer ZEBRA. API Error: overloaded"},
                                {"reply": "The log line you asked about reads API Error 529 ZEBRA."},
                                {"unfinished": True})):
            with self.subTest(kw=kw):
                self.assertFalse(self.send(chat=str(i), turn=str(i), **kw)["stored"])
        self.assertEqual(len(self.tasks()), 3)
        self.assertEqual((self.texts(), judge.load_queue(self.dir)), ([], []))
        self.assert_no_text_outside_the_waiting_file()

    def test_a_longer_copy_that_broke_off_drops_the_waiting_text(self):
        self.send()
        self.assertFalse(self.send(reply=REPLY + " More. API Error: overloaded")["stored"])
        self.assertEqual((self.texts(), len(self.tasks())), ([], 1))
        self.assertEqual(self.send(reply=REPLY + " More. API Error: overloaded, and again")["why"], "already recorded")
        self.assertEqual(self.texts(), [])

    def test_only_true_means_unfinished(self):
        self.assertTrue(self.send(unfinished="yes")["stored"])

    def test_the_sender_says_which_pick_was_on_screen(self):
        judge.note_shown(self.dir, PROMPT, "haiku", "extension", NOW - 20)
        self.send(shown="opus")
        self.assertEqual((self.tasks()[0][2], judge.load_queue(self.dir)[0]["pick"]), ("opus", "opus"))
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
    def judge(self, post, now=NOW + 120):
        # the judge spends nothing until the owner's switch has answered once (learning_switch.py)
        (self.dir / "learning_switch.json").write_text(json.dumps({"state": "on"}), encoding="utf-8")
        return judge.run_once(self.dir, self.learn, CFG, post=post, now=now, rng=random.Random(1))

    def good_post(self, req):
        if "output_config" in req and "format" in req["output_config"]:
            return api_reply(json.dumps({"better": "same", "reason": "ZEBRAREASON"}))
        return api_reply("Another answer.")

    def test_the_text_is_deleted_after_judging_and_not_copied_anywhere(self):
        self.send()
        said = io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            res = self.judge(self.good_post)
        self.assertEqual(len(res), 1)
        self.assertTrue(res[0]["verdict"], res)
        self.assertEqual(self.texts(), [])
        self.assertEqual(len(self.outcomes()), 1)
        self.assertNotIn("ZEBRA", said.getvalue())
        self.assert_no_text_outside_the_waiting_file()
        self.assertEqual(self.send()["why"], "already judged")
        self.assertEqual(self.texts(), [])

    def test_the_wait_counts_from_the_latest_longer_copy(self):
        # C1: a partial reply replaced by a longer one must not be judged before min_age_s after the replacement
        self.send()
        self.assertTrue(self.send(reply=REPLY + " And then it stops.", now=NOW + 100)["stored"])
        calls = []

        def post(req):
            calls.append(req)
            return self.good_post(req)
        self.assertEqual(self.judge(post, now=NOW + 120), [])              # 20 s after the longer copy
        self.assertEqual((calls, len(judge.load_queue(self.dir)), len(self.texts())), ([], 1, 1))
        self.assertEqual(len(self.judge(post, now=NOW + 161)), 1)          # 61 s after it
        self.assertIn("then it stops", calls[-1]["messages"][0]["content"])

    def test_too_old_to_judge_deletes_the_text(self):
        self.send()
        self.assertEqual(self.judge(self.good_post, now=NOW + 4 * 86400), [])      # a message waits 3 days
        self.assertEqual(self.texts(), [])

    def test_nothing_stays_longer_than_three_days(self):
        self.send()
        (self.dir / "chat_turns" / "leftover.tmp").write_text("not json ZEBRA", encoding="utf-8")
        chat_capture.purge(self.dir, NOW + chat_capture.MAX_AGE_S - 1)
        self.assertEqual(len(self.texts()), 1)
        chat_capture.purge(self.dir, NOW + chat_capture.MAX_AGE_S)
        self.assertEqual(self.texts(), [])

    def test_the_worker_purges_even_with_judging_off(self):
        self.send()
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
