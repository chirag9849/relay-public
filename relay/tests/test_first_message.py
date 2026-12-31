"""The one first message the picker (picker.py) does not read: a friend's very long one with private words only in its middle.
The long prompt reads it, and an unsure Haiku pick becomes Sonnet. Fakes only, no network, no key."""
from __future__ import annotations

import unittest
from unittest import mock

import router_v5_wire as W
import smart_route as sr
from tests import needs_eval, test_picker  # noqa: E402

CFG = test_picker.FRIEND
TEXT = "word " * 6000 + test_picker.RAW + " word" * 6000          # both ends that are scanned and sent are clean


class First(test_picker.Base):
    def ask(self, model, conf, text=TEXT, cfg=CFG, first=True):
        self.haiku = '{"model":"%s","effort":"low","confidence":%s}' % (model, conf)
        with mock.patch.object(sr, "_post", side_effect=self.post):
            return sr.classify(text, {"first": first}, cfg)

    def refine(self, a, text=TEXT, cfg=CFG):
        return W.refine(text, {**test_picker.REQ, "surface": "code"}, a["model"], {m: dict(v) for m, v in test_picker.OPTIONS.items()}, cfg)

    def test_one_question_and_no_private_word_in_it(self):
        a = self.ask("opus", 0.8)
        self.assertEqual((a["model"], "picker" in a, self.sent), ("opus", False, ["haiku"]))
        self.assertNotIn("9876543210", str(self.body))

    @needs_eval
    def test_haiku_stands_only_when_sure(self):
        for conf, rec in ((0.91, "sonnet"), (0.92, "haiku"), (0.97, "haiku")):
            r = self.refine(self.ask("haiku", conf))
            self.assertEqual((r["rec"], r["changed"], r["info"]["picker"]), (rec, rec == "sonnet", "7p"), conf)
        off = {**CFG, "router_v5": {**CFG["router_v5"], "first_haiku_min": 0}}
        self.assertEqual(self.refine(self.ask("haiku", 0.5, cfg=off), cfg=off)["rec"], "haiku")

    def test_an_answer_is_used_once_and_never_for_another_message_or_a_follow_up(self):
        self.ask("haiku", 0.5, first=False)
        self.assertIsNone(sr.first_answer(TEXT))
        self.ask("haiku", 0.5)
        self.assertIsNone(sr.first_answer("another toy message"))
        self.assertIsNone(sr.first_answer(TEXT))


if __name__ == "__main__":
    unittest.main()
