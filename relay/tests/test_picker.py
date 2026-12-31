"""Tests for the 10p picker (picker.py) and its counts (picker_stats.py). Fakes only, no network, no key."""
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
        # A reader's thread (a late Opus) is waited for before the test ends, so on a slower machine it
        # cannot post into the next test's fake (seen on GitHub's Mac, 2 Dec 2026).
        before = set(threading.enumerate())
        self.addCleanup(lambda: [t.join(10) for t in threading.enumerate()
                                 if t not in before and t.name in ("picker_opus", "picker_effort")])
        self.haiku, self.opus, self.sent, self.bodies = said(60, 22, 5), said(50, 12, 3), [], {}

    def post(self, o, key, body, timeout, opener):
        who = "haiku" if "haiku" in body["model"] else "opus"      # "opus": the second reader, Sonnet in a chat, Opus in Code
        self.sent.append(who)
        self.body = self.bodies[who] = body
        got = self.opus if who == "opus" else self.haiku
        if got is None:
            return "timeout", None
        return "ok", {"content": [{"type": "text", "text": got}], "usage": {"input_tokens": 1000, "output_tokens": 100}}

    def run_(self, text=TEXT, cfg=CFG, rules="sonnet", req=REQ):
        with mock.patch.object(sr, "_post", side_effect=self.post):
            a = self.answer = sr.classify(text, {"first": True, "chat": True}, cfg, timeout=2.5)
            return W.refine(text, req, a["model"] if a else rules, {m: dict(v) for m, v in OPTIONS.items()}, cfg)


class Reached(Base):
    def test_an_old_saved_choice_or_config_section_still_gives_10p(self):
        for saved in ('{"picker": "7p"}', '{"picker": "17p"}', "[]", "{"):
            (self.dir / "picker.json").write_text(saved, encoding="utf-8")
            for section in ({"default": "7p", "fixed": True}, {"default": "17p"}, "odd", None):
                (self.dir / picker.KEPT).unlink(missing_ok=True)
                self.run_(cfg={**CFG, "picker": section})
                self.assertEqual((self.answer["picker"], self.answer["model"]), ("10p", "sonnet"), (saved, section))

    def test_follow_ups_stay_as_they_are(self):
        with mock.patch.object(picker, "pick", side_effect=AssertionError("first messages only")), \
                mock.patch.object(sr, "_post", side_effect=self.post):
            self.haiku = '{"model":"sonnet","effort":"medium","confidence":0.9}'
            sr.classify(TEXT, {"first": False}, CFG, timeout=2.5)

class AskedOnce(Base):
    """One draft asked by three at once (typing pause, send, follow-up), on the person's plan."""

    def three(self, reader):
        cfg = {**CFG, "smart_router": {"enabled": True, "plan": True}}
        got = []

        def ask():
            try:
                a, why = picker.pick(TEXT, cfg, chat=True)
                got.append((a and a["model"], why))
            except RuntimeError:
                got.append("raised")
        with mock.patch.object(sr, "_ask_plan", side_effect=reader):
            threads = [threading.Thread(target=ask, daemon=True) for _ in range(3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(3)          # under TOTAL_S: a follower left hanging is missed here
        self.assertEqual((len(got), picker._running), (3, {}))
        return got

    def reader(self, haiku_fails=False):
        def read(config, body, timeout):
            effort = body["system"][0]["text"] == picker.EFFORT_SYSTEM
            who = "effort" if effort else "haiku" if "haiku" in body["model"] else "opus"
            self.sent.append(who)
            time.sleep(0.3)
            if haiku_fails and who == "haiku":
                return "failed", "timeout"
            return "ok", {"content": [{"type": "text", "text": self.opus if who == "opus" else self.haiku}]}
        return read

    def test_each_reader_is_asked_once_and_all_three_get_the_answer(self):
        self.assertEqual(self.three(self.reader()), [("sonnet", None)] * 3)
        self.assertEqual(sorted(self.sent), ["effort", "haiku", "opus"])

    def test_a_failed_first_call_answers_the_others_and_the_next_ask_tries_again(self):
        self.assertEqual(self.three(self.reader(haiku_fails=True)), [(None, "timeout")] * 3)
        self.assertEqual(sorted(self.sent), ["effort", "haiku"])
        self.sent = []
        self.three(self.reader())
        self.assertEqual(sorted(self.sent), ["effort", "haiku", "opus"])

    def test_a_first_call_that_raises_leaves_nobody_waiting(self):
        def broken(config, body, timeout):
            time.sleep(0.3)
            if body["system"][0]["text"] == picker.EFFORT_SYSTEM:
                return "failed", "timeout"
            raise RuntimeError("cancelled")
        with mock.patch.object(picker, "TOTAL_S", 30.0):
            self.assertCountEqual(self.three(broken), ["raised", (None, "timeout"), (None, "timeout")])


class Reading(Base):
    def test_opus_is_asked_when_a_number_is_close_to_the_line(self):
        for haiku, asked in ((said(14, 4, 2), []), (said(15, 8, 2), ["opus"]), (said(25, 8, 2), ["opus"]), (said(26, 8, 2), []),
                             (said(60, 14, 3), []), (said(60, 15, 3), ["opus"]), (said(60, 25, 3), ["opus"]), (said(80, 45, 8), [])):
            self.haiku, self.sent = haiku, []
            (self.dir / picker.KEPT).unlink(missing_ok=True)
            self.run_()
            self.assertEqual(self.sent, ["haiku", *asked], haiku)

    @needs_eval
    def test_opus_decides_the_model_and_the_shown_chances_while_the_effort_rules_stay(self):
        self.opus = said(9, 6, 2)
        r = self.run_()
        self.assertEqual((r["rec"], r["options"]["haiku"]["effort"], r["info"]["floored"]), ("haiku", "high", True))
        self.assertEqual([r["options"][m]["conf"] for m in picker.MODELS], [0.91, 0.94, 0.98])
        read = r["info"]["read"]
        self.assertEqual((read["picker"], read["asked"], read["opus"], read["haiku_chances"]["haiku"]), ("10p", True, "ok", 60))
        self.opus = said(80, 45, 4)
        (self.dir / picker.KEPT).unlink()
        self.assertEqual(self.run_()["rec"], "opus")
        self.assertEqual(sr.picked(TEXT), None)                     # used once

    @needs_eval
    def test_a_late_opus_leaves_haikus_rating_and_never_pauses_haiku(self):
        self.opus = None
        with mock.patch.object(sr, "_pause", side_effect=AssertionError("Opus must not pause Haiku")):
            r = self.run_()
        self.assertEqual((r["rec"], r["info"]["read"]["opus"]), ("opus", "timeout"))      # haiku said sonnet 22, over the limit
        self.assertFalse((self.dir / picker.KEPT).exists())                               # tried again on the send
        self.sent = []
        self.run_()
        self.assertEqual(self.sent, ["haiku", "opus"])

    @needs_eval
    def test_no_time_left_skips_opus(self):
        with mock.patch.object(picker, "TOTAL_S", 1.0):
            r = self.run_()
        self.assertEqual((self.sent, r["info"]["read"]["opus"]), (["haiku"], "no_time"))

    def test_a_slow_haiku_does_not_leave_the_next_message_to_the_rules(self):
        """29 Dec 2026: one timeout paused the reader for a minute, and a friend's next message got the rules' guess."""
        self.haiku = None
        self.run_()
        self.assertEqual((self.answer, sr.LAST["reason"]), (None, "timeout"))
        self.haiku, self.sent = said(9, 4, 2), []
        self.run_(text=TEXT + " again")
        self.assertEqual((self.sent, self.answer["model"]), (["haiku"], "haiku"))

    def test_haiku_failing_leaves_the_rules(self):
        self.haiku = "not json"
        r = self.run_(rules="sonnet")
        self.assertEqual((self.answer, r["rec"], "read" in r["info"], r["info"]["picker"]), (None, "sonnet", False, None))   # nobody answered

    @needs_eval
    def test_the_draft_is_paid_once(self):
        self.run_()
        self.sent = []
        r = self.run_()
        self.assertEqual((self.sent, r["info"]["read"]["kept"], r["info"]["read"]["usd"], r["rec"]), ([], True, 0.0, "sonnet"))
        self.assertNotIn("the dates", (self.dir / picker.KEPT).read_text(encoding="utf-8"))
        self.assertNotIn("report table", (self.dir / picker.KEPT).read_text(encoding="utf-8"))

    def test_the_kept_answers_expire(self):
        self.run_()
        self.assertEqual(picker._kept(picker.time.time() + picker.KEEP_S + 1), {})

    def test_the_second_call_is_cheap_shaped_and_priced_as_sonnet(self):
        self.run_()
        self.assertEqual((self.body["model"], self.body["output_config"]["effort"], "thinking" in self.body, "tool_choice" in self.body),
                         ("claude-sonnet-5-6", "low", False, False))
        with sqlite3.connect(self.dir / "usage.db") as con:
            spent = dict(con.execute("SELECT kind, usd FROM api_spend").fetchall())
        con.close()
        self.assertAlmostEqual(spent["classify-opus-10p"], (1000 * 2 + 100 * 10) / 1e6)
        self.assertAlmostEqual(self.answer["usd"], sum(spent.values()))

    def test_over_the_budget_nothing_is_called(self):
        r = self.run_(cfg={**CFG, "api_budget": {"monthly_inr": 0.001, "inr_per_usd": 88}}, rules="sonnet")
        self.assertEqual((self.sent, r["rec"]), ([], "sonnet"))

    def test_odd_replies(self):
        for bad in (None, "", "[]", "5", '{"haiku": 5}', said(101, 5, 1), said(-1, 5, 1), '{"haiku":"x","sonnet":1,"opus":1}',
                    '{"haiku":true,"sonnet":1,"opus":1}', '{"haiku":12.5,"sonnet":1,"opus":1}', '{"haiku":Infinity,"sonnet":1,"opus":1}',
                    '{"haiku":NaN,"sonnet":1,"opus":1}', '{"haiku":1e999,"sonnet":1,"opus":1}'):
            self.assertIsNone(picker.chances(bad), bad)
        self.assertEqual([picker.chances(said(5, 20, 9))[m] for m in picker.MODELS], [20, 20, 9])     # never lower for a weaker model

    def test_prompts_name_their_role_and_hold_no_leftover(self):
        for reader in ("haiku", "opus"):
            for text in (picker.prompt(reader), picker.prompt(reader, chat=True)):
                self.assertIn(picker.ROLE[reader], text)
                self.assertNotIn("{role}", text)
                self.assertNotIn("—", text)

    @needs_eval
    def test_simple_openers_stay_capped_at_sonnet(self):
        self.haiku = self.opus = said(90, 70, 40)
        r = self.run_(text="which is better for a first trip to goa, north or south")
        self.assertEqual(r["rec"], "sonnet")

    def plan_run(self, effort_reply, h=60, s=12):
        """On the person's own plan: the rating and the effort question, side by side."""
        asked = []

        def plan(config, body, timeout):
            effort = body["system"][0]["text"] == picker.EFFORT_SYSTEM
            asked.append("effort" if effort else "rating")
            text = effort_reply if effort else said(h, s, 3)
            return "ok", {"content": [{"type": "text", "text": text}]}

        with mock.patch.object(sr, "_ask_plan", side_effect=plan):
            res = self.run_(cfg={**CFG, "smart_router": {"enabled": True, "plan": True}})
        self.assertEqual(sorted(asked), ["effort", "rating"])
        self.assertEqual(self.sent, [])       # no key is used
        return res

    def test_on_the_plan_the_effort_asked_for_is_the_one_shown(self):
        res = self.plan_run('{"effort": "xhigh"}')
        self.assertEqual((res["rec"], res["options"]["sonnet"]["effort"]), ("sonnet", "xhigh"))
        self.assertEqual(self.answer["effort"], "xhigh")

    def test_an_asked_effort_keeps_the_haiku_floor(self):
        res = self.plan_run('{"effort": "low"}', h=10, s=5)
        self.assertEqual((res["rec"], res["options"]["haiku"]["effort"]), ("haiku", "high"))

    def test_no_usable_effort_leaves_the_old_way(self):
        res = self.plan_run('{"effort": "lots"}')
        self.assertNotIn("read_effort", self.answer)
        self.assertEqual(self.answer["effort"], sr.DEFAULT_EFFORT["sonnet"])
        self.assertEqual(res["rec"], "sonnet")


class Server(Base):
    def test_an_older_chip_gets_a_harmless_answer_and_nothing_is_saved(self):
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
        for b in (None, {"picker": "7p"}, {"picker": "9p"}, {}, []):
            self.assertEqual(call(b), (200, {"picker": "10p", "choices": ["10p"], "fixed": True}), b)
        self.assertFalse((self.dir / "picker.json").exists())

    def test_the_old_comparisons_message_texts_go_21_days_after_the_newest(self):
        f, part, day = self.dir / "later_turns.jsonl", self.dir / "later_part.tmp", 86400
        for ages, kept in (((30, 20), True), ((30, 21.1), False), ((), False)):
            f.write_text("".join(json.dumps({"task": 1, "ts": time.time() - d * day, "case": {"text": 'he wrote "ts": 9876543210'}}) + "\n"
                                 for d in ages) or "broken\n", encoding="utf-8")
            part.write_text("x", encoding="utf-8")
            with mock.patch.object(srv.threading, "Timer") as again:
                srv.purge_later_turns(self.dir)
                self.assertEqual((f.exists(), part.exists(), again.called), (kept, False, kept), ages)
        with mock.patch.object(srv.threading, "Timer") as again:
            srv.purge_later_turns(self.dir)
            self.assertFalse(again.called)          # no file: no timer


class Counts(Base):
    def test_counts_by_picker_and_nothing_without_one(self):
        self.assertEqual(picker_stats.counts(self.dir), {})
        rows = [{"ts": 100.0, "task": 1, "first": True, "picker": "7p", "rec": "sonnet"},
                {"ts": 101.0, "task": 2, "first": True, "picker": "17p", "rec": "haiku", "read": {"picker": "17p", "m": picker.METHOD, "asked": True, "opus": "ok"}},
                {"ts": 102.0, "task": 3, "first": True, "picker": "17p", "rec": "opus", "read": {"picker": "17p", "m": picker.METHOD, "asked": True, "opus": "timeout"}},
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

    def test_the_chip_note_carries_the_picker(self):
        judge.note_shown(self.dir, TEXT, "haiku", "extension", 1000.0, picker="10p", first=True)
        row = judge.shown_row(self.dir, TEXT, ("extension",), 1001.0)
        self.assertEqual((row["picker"], row["first"], judge.shown_pick(self.dir, TEXT, ("extension",), 1001.0)), ("10p", True, "haiku"))

    def test_a_chat_turn_is_counted_under_the_picker_the_chip_used(self):
        import learning
        text = "Explain how a bubble sort works, step by step, for a beginner."
        judge.note_shown(self.dir, text, "sonnet", "extension", 1000.0, picker="17p", first=True)
        chat_capture.note_read(judge.prompt_key(text), {"picker": "17p", "m": picker.METHOD, "asked": False, "opus": None})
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

    def test_a_friends_private_message_goes_nowhere(self):
        long = "word " * 60_000 + "\n" + RAW                               # 300 KB, the number past the 20,000 the hook scans
        for text in (RAW, long):
            with mock.patch.object(sr, "_post", side_effect=AssertionError("nothing may be sent")):
                self.assertIsNone(sr.classify(text, {"first": True}, FRIEND), text[:9])
            self.assertEqual(sr.LAST["reason"], "private")
        started = time.monotonic()
        sr._sensitive(long.strip())                                         # what a scan of all 300 KB costs on this machine
        whole = time.monotonic() - started
        started = time.monotonic()
        sr.classify(long, {"first": True}, FRIEND)
        self.assertLess(time.monotonic() - started, whole / 3)              # a scan of both ends, not of 300 KB (about 1/8 here)
        with mock.patch.object(sr, "_post", side_effect=self.post):         # his own copy still sends it (rule 89)
            self.assertEqual(sr.classify(RAW, {"first": True}, CFG)["model"], "sonnet")

    def test_files_are_named_in_the_reading_and_part_of_its_key(self):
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
            self.assertIn("files are attached and not shown", picker.prompt(reader))

    @needs_eval
    def test_haiku_reads_with_thinking_off_and_every_reader_is_timed(self):
        self.opus = said(9, 6, 2)
        self.run_()
        self.assertEqual(self.bodies["haiku"]["thinking"], {"type": "disabled"})
        self.assertNotIn("thinking", self.bodies["opus"])
        a = self.answer
        self.assertTrue(isinstance(a["haiku_s"], float) and isinstance(a["opus_s"], float), a)
        (self.dir / picker.KEPT).unlink(missing_ok=True)
        r = self.run_()
        self.assertEqual(set(("haiku_s", "opus_s")) - set(r["info"]["read"]), set())
        self.haiku = said(60, 12, 3)
        self.run_(text=TEXT + " again")
        self.assertEqual((self.answer["opus_s"], self.answer["asked"]), (None, False))

    @needs_eval
    def test_a_picker_is_named_only_when_it_answered(self):
        r = self.run_()
        self.assertEqual(r["info"]["picker"], "10p")
        self.haiku = None
        (self.dir / picker.KEPT).unlink(missing_ok=True)
        self.assertIsNone(self.run_()["info"]["picker"])
        self.assertIsNone(W.refine(TEXT, {**REQ, "first": False}, "sonnet", {}, CFG)["info"]["picker"])      # a follow-up
        self.assertIsNone(W.refine(TEXT, REQ, "sonnet", {}, {"router_v5": {"enabled": False}})["info"]["picker"])

    def test_a_chat_row_carries_what_the_reader_asked(self):
        import learning
        text = "Explain how a merge sort works, step by step, for a beginner."
        read = {"picker": "17p", "m": picker.METHOD, "asked": True, "opus": "ok", "haiku_s": 1.2, "opus_s": 2.1}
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
