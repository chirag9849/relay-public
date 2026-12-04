"""Tests for the first message of a chat: the sure-Haiku cutoff and the think-first raise. Fakes only, no network, no key."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import budget
import followup as F
import router_v5_wire as W
import smart_route as sr
from tests import needs_eval  # noqa: E402

CFG = {"router_v5": {"enabled": True, "code_followups": "chat", "risk": "balanced"}, "smart_router": {"enabled": True},
       "api_budget": {"monthly_inr": 300, "inr_per_usd": 88}}
REQ = {"first": True, "current": None, "chat_tokens": 0, "attachments": 0, "surface": "code"}
OPTIONS = {"haiku": {"conf": 0.6, "effort": "low"}, "sonnet": {"conf": 0.7, "effort": "medium"}, "opus": {"conf": 0.5, "effort": "high"}}
TEXT = "make the report table in the toy app sort by date and keep the totals row at the bottom"


class First(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for p in (mock.patch.dict(os.environ, {"RELAY_DATA_DIR": tmp.name, "RELAY_NO_SMART": "0"}),
                  mock.patch.object(budget, "CONFIG_OVERRIDE", None), mock.patch.object(sr, "_key", lambda name: "fake"),
                  mock.patch.object(budget, "_reserved_usd", 0.0)):
            p.start()
            self.addCleanup(p.stop)
        self.quick, self.think, self.sent = '{"model":"sonnet","effort":"medium","confidence":0.9}', '{"model":"sonnet"}', []
        self.hold = threading.Event()       # set: the think-first call may answer
        self.hold.set()
        self.addCleanup(self.settle)

    def post(self, o, key, body, timeout, opener):
        second = body["system"][0]["text"] == F.FIRST_THINK
        self.sent.append("think" if second else "quick")
        if second:
            self.body = body
            self.hold.wait(5)
        text = self.think if second else self.quick
        if text is None:
            return "timeout", None
        if isinstance(text, int):
            return "http", (text, None)
        return "ok", {"content": [{"type": "text", "text": text}], "usage": {"input_tokens": 1000, "output_tokens": 100}}

    def run_(self, text=TEXT, cfg=CFG, rules="sonnet"):
        """As the hook does: Haiku's pick, then refine. The options carry Haiku's confidence."""
        with mock.patch.object(sr, "_post", side_effect=self.post):
            a = self.answer = sr.classify(text, {"first": True}, cfg, timeout=2.5)
            opts = {m: dict(v) for m, v in OPTIONS.items()}
            if a:
                opts[a["model"]]["conf"] = a["confidence"]
            t0 = time.monotonic()
            r = W.refine(text, REQ, a["model"] if a else rules, opts, cfg)
            self.waited = time.monotonic() - t0
            return r

    def settle(self):
        """Let a think-first call that a test left running finish."""
        self.hold.set()
        for t in threading.enumerate():
            if "first_think" in t.name:
                t.join(5)

    def rows(self):
        self.settle()
        con = sqlite3.connect(self.dir / "usage.db")
        try:
            return dict(con.execute("SELECT kind, usd FROM api_spend").fetchall())
        finally:
            con.close()

    def haiku(self, conf):
        self.quick = '{"model":"haiku","effort":"low","confidence":%s}' % conf

    @needs_eval
    def test_think_first_opus_raises_the_pick_and_every_cost_counts(self):
        self.think = '{"model":"opus"}'
        r = self.run_()
        self.assertEqual((r["rec"], r["changed"], r["router"], r["info"]["raised"], r["info"]["think"]),
                         ("opus", True, "haiku", "sonnet", "opus"))
        self.assertTrue(r["info"]["floored"])
        self.assertEqual(r["options"]["opus"]["conf"], 0.9)                 # never less sure than the model it replaces
        self.assertEqual(sorted(self.sent), ["quick", "think"])
        self.assertIn(TEXT, self.body["messages"][0]["content"])
        self.assertEqual(self.body["output_config"]["effort"], "low")
        rows = self.rows()
        self.assertEqual(set(rows), {"classify", "classify-first"})
        self.assertAlmostEqual(self.answer["usd"], sum(rows.values()))
        self.assertAlmostEqual(sr.LAST["usd"], rows["classify"])            # the second call does not touch LAST

    @needs_eval
    def test_think_first_only_raises(self):
        for think in ("haiku", "sonnet"):
            self.think = '{"model":"%s"}' % think
            self.assertEqual((self.run_()["rec"], self.run_()["changed"]), ("sonnet", False))
        self.haiku(0.95)
        self.assertEqual(self.run_()["rec"], "haiku")
        self.think = '{"model":"opus"}'
        self.assertEqual(self.run_()["rec"], "opus")

    @needs_eval
    def test_haiku_stands_only_when_sure(self):
        for conf, rec in ((0.91, "sonnet"), (0.92, "haiku"), (0.97, "haiku")):
            self.haiku(conf)
            r = self.run_()
            self.assertEqual((r["rec"], r["changed"], r["info"]["floored"]), (rec, rec == "sonnet", rec == "sonnet"), conf)
        self.haiku(0.5)
        off = {**CFG, "router_v5": {**CFG["router_v5"], "first_haiku_min": 0}}
        self.assertEqual(self.run_(cfg=off)["rec"], "haiku")

    @needs_eval
    def test_a_pick_of_the_rules_alone_is_untouched_and_nothing_is_waited_for(self):
        self.quick, self.think = None, '{"model":"opus"}'
        self.hold.clear()
        with mock.patch.object(sr, "_pause"):
            r = self.run_(rules="haiku")
        self.assertEqual((r["rec"], r["changed"], r["info"]["raised"]), ("haiku", False, None))
        self.assertLess(self.waited, 1.0)
        con = sqlite3.connect(self.dir / "usage.db")        # in the ledger before its answer, so a hook that ends now counts it
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM api_spend WHERE kind='classify-first-pending' AND usd>0").fetchone()[0], 1)
        finally:
            con.close()
        self.assertIn("classify-first", self.rows())

    @needs_eval
    def test_a_late_or_failed_second_answer_leaves_the_pick(self):
        self.think = '{"model":"opus"}'
        self.hold.clear()
        with mock.patch.object(F, "FIRST_S", 0.2):
            r = self.run_()
        self.assertEqual((r["rec"], r["info"]["think"]), ("sonnet", None))
        self.assertLess(self.waited, 1.0)
        self.rows()
        self.think = 400
        self.assertEqual(self.run_()["rec"], "sonnet")
        self.assertEqual(self.rows()["classify-first-failed"], 0.0)
        self.think = None
        self.assertEqual(self.run_()["rec"], "sonnet")
        self.assertIn("classify-first-timeout", self.rows())
        self.assertFalse(sr._paused())                                      # a slow second answer pauses nothing

    @needs_eval
    def test_no_wait_when_the_second_answer_cannot_matter(self):
        self.hold.clear()
        self.quick = '{"model":"opus","effort":"high","confidence":0.9}'
        self.assertEqual(self.run_()["rec"], "opus")
        self.assertLess(self.waited, 1.0)
        self.quick = '{"model":"sonnet","effort":"medium","confidence":0.9}'
        self.assertEqual(self.run_("use haiku for this. rename the toy file")["rec"], "haiku")     # his named model stands
        self.assertLess(self.waited, 1.0)
        self.assertEqual(self.run_("thanks a lot!")["rec"], "haiku")        # a plain light message
        self.assertLess(self.waited, 1.0)

    def test_a_friends_copy_never_sends_a_private_message(self):
        self.think = '{"model":"opus"}'
        theirs = {**CFG, "router_v5": {**CFG["router_v5"], "send_private": False}}
        with mock.patch.object(sr, "_sensitive", return_value=True):
            r = self.run_(cfg=theirs)
        self.assertEqual((r["rec"], self.sent), ("sonnet", []))      # nothing at all: not even the first Haiku answer (30 Nov)

    def test_off_switches_and_the_budget(self):
        self.think = '{"model":"opus"}'
        off = {**CFG, "router_v5": {**CFG["router_v5"], "first_think": False}}
        self.assertEqual((self.run_(cfg=off)["rec"], self.sent), ("sonnet", ["quick"]))
        self.sent.clear()
        with mock.patch.dict(os.environ, {"RELAY_NO_SMART": "1"}):
            self.assertEqual((self.run_()["rec"], self.sent), ("sonnet", []))
        with mock.patch.object(budget, "reserve", return_value=False):
            self.assertEqual((self.run_()["rec"], self.sent), ("sonnet", []))

    def test_a_follow_up_asks_no_second_question_and_old_answers_are_not_reused(self):
        with mock.patch.object(sr, "_post", side_effect=self.post):
            sr.classify(TEXT, {"first": False}, CFG)
        self.assertEqual(self.sent, ["quick"])
        self.haiku(0.5)
        with mock.patch.object(sr, "_post", side_effect=self.post):
            sr.classify(TEXT, {"first": True}, CFG)
        other = W.refine("another toy message about the totals row", REQ, "haiku", OPTIONS, CFG)
        self.assertEqual(other["rec"], "haiku")
        self.assertIsNone(sr.first_answer(TEXT, lambda a: True))


if __name__ == "__main__":
    unittest.main()
