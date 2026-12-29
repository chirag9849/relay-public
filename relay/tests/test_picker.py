"""Tests for the picker choice (picker.py: 7p, 10p, 17p) and its counts (picker_stats.py). Fakes only, no network, no key."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import budget
import chat_capture
import judge
import message_share
import picker
import picker_stats
import router_v5_wire as W
import server as srv
import smart_route as sr
from tests import needs_eval  # noqa: E402

CFG = {"router_v5": {"enabled": True, "code_followups": "chat", "risk": "balanced", "first_effort": {"haiku": "high"}},
       "smart_router": {"enabled": True}, "api_budget": {"monthly_inr": 300, "inr_per_usd": 88}}
REQ = {"first": True, "current": None, "chat_tokens": 0, "attachments": 0, "surface": "extension"}
OPTIONS = {"haiku": {"conf": 0.6, "effort": "low"}, "sonnet": {"conf": 0.7, "effort": "medium"}, "opus": {"conf": 0.5, "effort": "high"}}
TEXT = ("make the report table in the toy app sort by date and keep the totals row at the bottom, then explain to me how the "
        "sorting works on rows with the same date and what happens to the hidden ones")


def said(h, s, o) -> str:
    return json.dumps({"task": "t", "hardest": "the dates", "haiku": h, "sonnet": s, "opus": o})


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for p in (mock.patch.dict(os.environ, {"RELAY_DATA_DIR": tmp.name, "RELAY_NO_SMART": "0"}),
                  mock.patch.object(budget, "CONFIG_OVERRIDE", None), mock.patch.object(sr, "_key", lambda name: "fake"),
                  mock.patch.object(budget, "_reserved_usd", 0.0)):
            p.start()
            self.addCleanup(p.stop)
        # A reader's thread (think-first, a late Opus) is waited for before the test ends, so on a slower machine it
        # cannot post into the next test's fake (seen on GitHub's Mac, 2 Dec 2026).
        before = set(threading.enumerate())
        self.addCleanup(lambda: [t.join(10) for t in threading.enumerate()
                                 if t not in before and t.name in ("first_think", "picker_opus")])
        self.haiku, self.opus, self.sent, self.bodies = said(60, 30, 5), said(50, 12, 3), [], {}

    def post(self, o, key, body, timeout, opener):
        who = "opus" if "opus" in body["model"] else "haiku"
        self.sent.append(who)
        self.body = self.bodies[who] = body
        got = self.opus if who == "opus" else self.haiku
        if got is None:
            return "timeout", None
        return "ok", {"content": [{"type": "text", "text": got}], "usage": {"input_tokens": 1000, "output_tokens": 100}}

    def run_(self, kind=None, text=TEXT, cfg=CFG, rules="sonnet", req=REQ):
        if kind:
            picker.choose(kind)
        with mock.patch.object(sr, "_post", side_effect=self.post):
            a = self.answer = sr.classify(text, {"first": True}, cfg, timeout=2.5)
            return W.refine(text, req, a["model"] if a else rules, {m: dict(v) for m, v in OPTIONS.items()}, cfg)


class Choice(Base):
    def test_default_choice_and_bad_values(self):
        self.assertEqual(picker.current(), "7p")
        for kind in picker.KINDS:
            self.assertEqual((picker.choose(kind), picker.current()), (kind, kind))
        for bad in ("24p", "", None, 7, ["7p"], {}):
            with self.assertRaises((ValueError, TypeError)):
                picker.choose(bad)
        self.assertEqual(picker.current(), "17p")
        for broken in ("", "[]", '{"picker": "9p"}', "{"):
            (self.dir / picker.FILE_NAME).write_text(broken, encoding="utf-8")
            self.assertEqual(picker.current(), "7p")

    @needs_eval
    def test_7p_never_reaches_the_new_code(self):
        with mock.patch.object(picker, "pick", side_effect=AssertionError("7p must not use it")):
            self.haiku = '{"model":"sonnet","effort":"medium","confidence":0.9}'
            r = self.run_()
        self.assertEqual((r["info"]["picker"], "read" in r["info"]), ("7p", False))
        self.assertNotIn("opus", self.sent)

    def test_follow_ups_stay_as_they_are(self):
        picker.choose("17p")
        with mock.patch.object(picker, "pick", side_effect=AssertionError("first messages only")), \
                mock.patch.object(sr, "_post", side_effect=self.post):
            self.haiku = '{"model":"sonnet","effort":"medium","confidence":0.9}'
            sr.classify(TEXT, {"first": False}, CFG, timeout=2.5)

    def test_private_text_on_a_friends_pc_stays_on_the_7p_path(self):
        picker.choose("17p")
        cfg = {**CFG, "router_v5": {**CFG["router_v5"], "send_private": False}}
        with mock.patch.object(sr, "_sensitive", return_value=True):
            self.assertIsNone(sr._other_picker(cfg, TEXT))
            self.assertEqual(sr._other_picker(CFG, TEXT), "17p")


class Reading(Base):
    def test_10p_asks_opus_when_a_number_is_close_to_the_line(self):
        for haiku, asked in ((said(14, 4, 2), []), (said(15, 8, 2), ["opus"]), (said(25, 8, 2), ["opus"]), (said(26, 8, 2), []),
                             (said(60, 14, 3), []), (said(60, 15, 3), ["opus"]), (said(60, 25, 3), ["opus"]), (said(80, 45, 8), [])):
            self.haiku, self.sent = haiku, []
            (self.dir / picker.KEPT).unlink(missing_ok=True)
            self.run_("10p")
            self.assertEqual(self.sent, ["haiku", *asked], haiku)

    def test_17p_asks_opus_unless_haiku_finds_it_easy(self):
        for haiku, asked in ((said(25, 9, 2), []), (said(26, 9, 2), ["opus"]), (said(80, 45, 8), ["opus"])):
            self.haiku, self.sent = haiku, []
            (self.dir / picker.KEPT).unlink(missing_ok=True)
            self.run_("17p")
            self.assertEqual(self.sent, ["haiku", *asked], haiku)

    @needs_eval
    def test_opus_decides_the_model_and_the_shown_chances_while_the_effort_rules_stay(self):
        self.opus = said(12, 6, 2)
        r = self.run_("17p")
        self.assertEqual((r["rec"], r["options"]["haiku"]["effort"], r["info"]["floored"]), ("haiku", "high", True))
        self.assertEqual([r["options"][m]["conf"] for m in picker.MODELS], [0.88, 0.94, 0.98])
        read = r["info"]["read"]
        self.assertEqual((read["picker"], read["asked"], read["opus"], read["haiku_chances"]["haiku"]), ("17p", True, "ok", 60))
        self.opus = said(80, 45, 4)
        (self.dir / picker.KEPT).unlink()
        self.assertEqual(self.run_("17p")["rec"], "opus")
        self.assertEqual(sr.picked(TEXT), None)                     # used once

    @needs_eval
    def test_a_late_opus_leaves_haikus_rating_and_never_pauses_haiku(self):
        self.opus = None
        with mock.patch.object(sr, "_pause", side_effect=AssertionError("Opus must not pause Haiku")):
            r = self.run_("17p")
        self.assertEqual((r["rec"], r["info"]["read"]["opus"]), ("opus", "timeout"))      # haiku said sonnet 30, over the limit
        self.assertFalse((self.dir / picker.KEPT).exists())                               # tried again on the send
        self.sent = []
        self.run_("17p")
        self.assertEqual(self.sent, ["haiku", "opus"])

    @needs_eval
    def test_no_time_left_skips_opus(self):
        with mock.patch.object(picker, "TOTAL_S", 1.0):
            r = self.run_("17p")
        self.assertEqual((self.sent, r["info"]["read"]["opus"]), (["haiku"], "no_time"))

    def test_a_slow_haiku_does_not_leave_the_next_message_to_the_rules(self):
        """29 Dec 2026: one timeout paused the reader for a minute, and a friend's next message got the rules' guess."""
        self.haiku = None
        self.run_("10p")
        self.assertEqual((self.answer, sr.LAST["reason"]), (None, "timeout"))
        self.haiku, self.sent = said(12, 4, 2), []
        self.run_("10p", text=TEXT + " again")
        self.assertEqual((self.sent, self.answer["model"]), (["haiku"], "haiku"))

    def test_haiku_failing_leaves_the_rules(self):
        self.haiku = "not json"
        r = self.run_("10p", rules="sonnet")
        self.assertEqual((self.answer, r["rec"], "read" in r["info"], r["info"]["picker"]), (None, "sonnet", False, None))   # nobody answered

    @needs_eval
    def test_the_draft_is_paid_once(self):
        self.run_("17p")
        self.sent = []
        r = self.run_("17p")
        self.assertEqual((self.sent, r["info"]["read"]["kept"], r["info"]["read"]["usd"], r["rec"]), ([], True, 0.0, "sonnet"))
        self.assertNotIn("the dates", (self.dir / picker.KEPT).read_text(encoding="utf-8"))
        self.assertNotIn("report table", (self.dir / picker.KEPT).read_text(encoding="utf-8"))
        self.run_("10p")                                           # another picker asks for itself
        self.assertTrue(self.sent)

    def test_the_kept_answers_expire(self):
        self.run_("17p")
        self.assertEqual(picker._kept(picker.time.time() + picker.KEEP_S + 1), {})

    def test_the_opus_call_is_cheap_shaped_and_priced_as_opus(self):
        self.run_("17p")
        self.assertEqual((self.body["model"], self.body["output_config"]["effort"], "thinking" in self.body, "tool_choice" in self.body),
                         ("claude-opus-5-6", "low", False, False))
        with sqlite3.connect(self.dir / "usage.db") as con:
            spent = dict(con.execute("SELECT kind, usd FROM api_spend").fetchall())
        con.close()
        self.assertAlmostEqual(spent["classify-opus-17p"], (1000 * 4 + 100 * 20) / 1e6)
        self.assertAlmostEqual(self.answer["usd"], sum(spent.values()))

    def test_over_the_budget_nothing_is_called(self):
        r = self.run_("17p", cfg={**CFG, "api_budget": {"monthly_inr": 0.001, "inr_per_usd": 88}}, rules="sonnet")
        self.assertEqual((self.sent, r["rec"]), ([], "sonnet"))

    def test_odd_replies(self):
        for bad in (None, "", "[]", "5", '{"haiku": 5}', said(101, 5, 1), said(-1, 5, 1), '{"haiku":"x","sonnet":1,"opus":1}',
                    '{"haiku":true,"sonnet":1,"opus":1}', '{"haiku":12.5,"sonnet":1,"opus":1}', '{"haiku":Infinity,"sonnet":1,"opus":1}',
                    '{"haiku":NaN,"sonnet":1,"opus":1}', '{"haiku":1e999,"sonnet":1,"opus":1}'):
            self.assertIsNone(picker.chances(bad), bad)
        self.assertEqual([picker.chances(said(5, 20, 9))[m] for m in picker.MODELS], [20, 20, 9])     # never lower for a weaker model

    def test_prompts_name_their_role_and_hold_no_leftover(self):
        for reader in ("haiku", "opus"):
            got = {k: picker.prompt(reader, k) for k in ("10p", "17p")}
            self.assertNotEqual(got["10p"], got["17p"])
            for text in got.values():
                self.assertNotIn("{role}", text)
                self.assertNotIn("—", text)

    @needs_eval
    def test_simple_openers_stay_capped_at_sonnet(self):
        self.haiku = self.opus = said(90, 70, 40)
        r = self.run_("17p", text="which is better for a first trip to goa, north or south")
        self.assertEqual(r["rec"], "sonnet")


class Server(Base):
    def test_get_set_and_refusals(self):
        s = srv.make_server(mock.Mock(), "127.0.0.1", 0)
        s.data_dir = self.dir
        t = threading.Thread(target=s.serve_forever, daemon=True)
        t.start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        url = f"http://127.0.0.1:{s.server_address[1]}/api/picker"

        def call(body=None):
            req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                e.close()
                return e.code, None
        self.assertEqual(call(), (200, {"picker": "7p", "choices": ["7p", "10p", "17p"]}))
        self.assertEqual(call({"picker": "10p"})[1]["picker"], "10p")
        self.assertEqual([call(b)[0] for b in ({"picker": "9p"}, {}, [], {"picker": ["7p"]})], [400] * 4)
        self.assertEqual(call()[1]["picker"], "10p")


class Counts(Base):
    def test_counts_by_picker_and_nothing_without_one(self):
        self.assertEqual(picker_stats.counts(self.dir), {})
        rows = [{"ts": 100.0, "task": 1, "first": True, "picker": "7p", "rec": "sonnet"},
                {"ts": 101.0, "task": 2, "first": True, "picker": "17p", "rec": "haiku", "read": {"picker": "17p", "asked": True, "opus": "ok"}},
                {"ts": 102.0, "task": 3, "first": True, "picker": "17p", "rec": "opus", "read": {"picker": "17p", "asked": True, "opus": "timeout"}},
                {"ts": 103.0, "task": 4, "first": False, "picker": "17p", "rec": "opus"},
                {"ts": 104.0, "task": 5, "first": True, "rec": "opus"}]
        (self.dir / "v5_routes.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\nbroken\n", encoding="utf-8")
        (self.dir / "msg_stats.json").write_text(json.dumps({"rows": [
            {"task": 1, "pick": "sonnet", "used": "sonnet", "verdict": "right"},
            {"task": 2, "pick": "haiku", "used": "opus", "verdict": "wrong"},
            {"task": 3, "pick": "opus", "used": "sonnet", "verdict": "right"}]}), encoding="utf-8")
        import learning
        learn = learning.Learning(self.dir / "learning.db")
        for _ in range(3):
            learn.log_task("claude-code", "general", "sonnet", "ask", "x")
        learn.record_outcome(2, "user", "bad", candidate="opus")
        budget.record(0.01, "classify-17p", now=150.0)
        budget.record(0.02, "classify-opus-17p", now=151.0)
        budget.record(5.0, "classify-chat", now=152.0)
        got = picker_stats.counts(self.dir)
        self.assertEqual(set(got), {"7p", "17p"})
        self.assertEqual({k: v for k, v in got["17p"].items() if v},
                         {"n": 2, "asked": 2, "failed": 1, "haiku": 1, "opus": 1, "weaker": 1, "stronger": 1,
                          "right": 1, "wrong": 1, "paise": 264})
        self.assertEqual({k: v for k, v in got["7p"].items() if v}, {"n": 1, "sonnet": 1, "same": 1, "right": 1})
        self.assertIn("17p", picker_stats.table(got))

    def test_the_chip_note_carries_the_picker_to_the_shared_message(self):
        judge.note_shown(self.dir, TEXT, "haiku", "extension", 1000.0, picker="10p", first=True)
        row = judge.shown_row(self.dir, TEXT, ("extension",), 1001.0)
        self.assertEqual((row["picker"], row["first"], judge.shown_pick(self.dir, TEXT, ("extension",), 1001.0)), ("10p", True, "haiku"))
        with mock.patch.object(message_share, "active", return_value=True), \
                mock.patch.object(message_share, "_is_friend", return_value=True):
            message_share.queue_chat(self.dir, 1002.0, "hello", "haiku", "haiku", "opus", "high", "chat", "web", "10p")
        item = json.loads((self.dir / message_share.QUEUE_NAME).read_text(encoding="utf-8"))
        self.assertEqual(item["picker"], "10p")

    def test_a_chat_turn_is_counted_under_the_picker_the_chip_used(self):
        import learning
        text = "Explain how a bubble sort works, step by step, for a beginner."
        judge.note_shown(self.dir, text, "sonnet", "extension", 1000.0, picker="17p", first=True)
        chat_capture.note_read(judge.prompt_key(text), {"picker": "17p", "asked": False, "opus": None})
        learn = learning.Learning(self.dir / "learning.db", clock=lambda: 1010.0)
        got = chat_capture.handle(
            {"surface": "web", "chat": "c" * 64, "turn": "t" * 64, "prompt": text, "reply": "It swaps neighbours.", "context": "",
             "model": "opus", "effort": "high", "attachments": [], "unread_attachments": False},
            self.dir, {"judge": {"enabled": True, "inr_per_usd": 88, "window_days": 14, "week_total_inr": [500, 250]}}, now=1010.0, learn=learn, pick_fn=lambda req, c, t: "sonnet")
        rows = [json.loads(r) for r in (self.dir / "v5_routes.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(r["picker"], r["rec"], r["first"]) for r in rows], [("17p", "sonnet", True)], got)
        self.assertEqual(picker_stats.counts(self.dir)["17p"]["n"], 1)


RAW = "My details:\n9876543210\nthanks"      # a number at the start of a line: json.dumps writes it behind a backslash n
FRIEND = {**CFG, "router_v5": {**CFG["router_v5"], "send_private": False}}


class Fixes(Base):
    def test_flat_joins_every_string_with_real_newlines(self):
        self.assertEqual(sr.flat(["a", ["b", {"k": "c", "n": 5}, ("d",)], 7, None, ""]), "a\nb\nc\nd")
        self.assertTrue(sr._sensitive(sr.flat([{"him": RAW}])))
        self.assertFalse(sr._sensitive(json.dumps([{"him": RAW}])))        # the miss this replaces

    def test_a_friends_private_message_goes_nowhere_whatever_the_picker(self):
        long = "word " * 60_000 + "\n" + RAW                               # 300 KB, the number past the 20,000 the hook scans
        for kind in picker.KINDS:
            picker.choose(kind)
            for text in (RAW, long):
                with mock.patch.object(sr, "_post", side_effect=AssertionError("nothing may be sent")):
                    self.assertIsNone(sr.classify(text, {"first": True}, FRIEND), (kind, text[:9]))
                self.assertEqual(sr.LAST["reason"], "private")
        picker.choose("7p")
        started = time.monotonic()
        sr._sensitive(long.strip())                                         # what a scan of all 300 KB costs on this machine
        whole = time.monotonic() - started
        started = time.monotonic()
        sr.classify(long, {"first": True}, FRIEND)
        self.assertLess(time.monotonic() - started, whole / 3)              # a scan of both ends, not of 300 KB (about 1/8 here)
        self.haiku = '{"model":"sonnet","effort":"medium","confidence":0.9}'
        with mock.patch.object(sr, "_post", side_effect=self.post):         # his own copy still sends it (rule 89)
            self.assertEqual(sr.classify(RAW, {"first": True}, CFG)["model"], "sonnet")
            sr.first_answer(RAW, lambda a: True)                            # its think-first call ends inside the fake

    def test_files_are_named_in_the_reading_and_part_of_its_key(self):
        picker.choose("17p")
        user = lambda: self.bodies["haiku"]["messages"][0]["content"]
        with mock.patch.object(sr, "_post", side_effect=self.post):
            sr.classify(TEXT, {"first": True, "attachments": 0}, CFG)
            self.assertTrue(user().endswith("</message>"))
            sr.classify(TEXT, {"first": True, "attachments": 2}, CFG)           # not the kept answer for no files
            self.assertTrue(user().endswith("</message>\n(2 file(s) attached, not shown)"))
            self.assertEqual(self.sent.count("haiku"), 2)
            sr.classify(TEXT, {"first": True, "attachments": 2}, CFG)
            self.assertEqual(self.sent.count("haiku"), 2)
        for reader in ("haiku", "opus"):
            self.assertIn("files are attached and not shown", picker.prompt(reader, "17p"))

    @needs_eval
    def test_haiku_reads_with_thinking_off_and_every_reader_is_timed(self):
        self.opus = said(12, 6, 2)
        self.run_("17p")
        self.assertEqual(self.bodies["haiku"]["thinking"], {"type": "disabled"})
        self.assertNotIn("thinking", self.bodies["opus"])
        a = self.answer
        self.assertTrue(isinstance(a["haiku_s"], float) and isinstance(a["opus_s"], float), a)
        r = self.run_("10p", rules="sonnet")
        self.assertIsNone(self.answer["opus_s"])
        self.assertEqual(self.answer["asked"], False)
        self.run_("17p")
        self.assertIn("haiku_s", self.answer)
        (self.dir / picker.KEPT).unlink(missing_ok=True)
        r = self.run_("17p")
        self.assertEqual(set(("haiku_s", "opus_s")) - set(r["info"]["read"]), set())

    @needs_eval
    def test_a_picker_is_named_only_when_it_answered(self):
        r = self.run_("10p")
        self.assertEqual(r["info"]["picker"], "10p")
        self.haiku = None
        (self.dir / picker.KEPT).unlink(missing_ok=True)
        self.assertIsNone(self.run_("17p")["info"]["picker"])
        self.haiku = '{"model":"sonnet","effort":"medium","confidence":0.9}'
        self.assertEqual(self.run_("7p")["info"]["picker"], "7p")
        self.assertIsNone(W.refine(TEXT, {**REQ, "first": False}, "sonnet", {}, CFG)["info"]["picker"])      # a follow-up
        self.assertIsNone(W.refine(TEXT, REQ, "sonnet", {}, {"router_v5": {"enabled": False}})["info"]["picker"])

    def test_pinned_names_the_picker_without_making_it_a_shadow_call(self):
        picker.choose("10p")
        with picker.pinned("17p"):
            self.assertEqual((picker.current(), picker.shadowing()), ("17p", False))
            with picker.forced("7p"):
                self.assertEqual((picker.current(), picker.shadowing()), ("7p", True))
        self.assertEqual((picker.current(), picker.shadowing()), ("10p", False))

    def test_a_chat_row_carries_what_the_reader_asked(self):
        import learning
        text = "Explain how a merge sort works, step by step, for a beginner."
        read = {"picker": "17p", "asked": True, "opus": "ok", "haiku_s": 1.2, "opus_s": 2.1}
        judge.note_shown(self.dir, text, "sonnet", "extension", 1000.0, picker="17p", first=True)
        chat_capture.note_read(judge.prompt_key(text), read)
        chat_capture.handle(
            {"surface": "web", "chat": "c" * 64, "turn": "t" * 64, "prompt": text, "reply": "It splits.", "context": "",
             "model": "opus", "effort": "high", "attachments": [], "unread_attachments": False},
            self.dir, {"judge": {"enabled": True, "inr_per_usd": 88, "window_days": 14, "week_total_inr": [500, 250]}},
            now=1010.0, learn=learning.Learning(self.dir / "learning.db", clock=lambda: 1010.0), pick_fn=lambda req, c, t: "sonnet")
        row = json.loads((self.dir / "v5_routes.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(row["read"], read)
        self.assertEqual(picker_stats.counts(self.dir)["17p"]["asked"], 1)
        self.assertEqual(picker_stats.counts(self.dir)["17p"]["failed"], 0)


if __name__ == "__main__":
    unittest.main()
