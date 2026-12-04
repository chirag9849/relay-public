"""First messages in a normal chat: a model's effort is raised to the configured step (30 Nov blind test). No network."""
from __future__ import annotations

import unittest

import router_v5_wire as W
from tests import needs_eval  # noqa: E402

REQ = {"first": True, "current": None, "chat_tokens": 0, "attachments": 0, "surface": "extension"}
OPTIONS = {"haiku": {"conf": 0.95, "effort": "low"}, "sonnet": {"conf": 0.7, "effort": "medium"}, "opus": {"conf": 0.5, "effort": "high"}}
TEXT = "what is the difference between gross margin and contribution margin for a small bakery, with one worked example"


def pick(req=None, text=TEXT, rec="haiku", v5=None):
    cfg = {"router_v5": {"enabled": True, "first_think": False, **(v5 or {})}, "smart_router": {"enabled": False}}
    r = W.refine(text, {**REQ, **(req or {})}, rec, OPTIONS, cfg)
    return r["rec"], r["options"][r["rec"]]["effort"], r["info"]["effort"]


class FirstEffort(unittest.TestCase):
    @needs_eval
    def test_haiku_starts_at_high_on_a_first_message(self):
        self.assertEqual(pick(), ("haiku", "high", "high"))
        self.assertEqual(pick({"surface": "desktop"}), ("haiku", "high", "high"))

    @needs_eval
    def test_sonnet_and_opus_keep_their_effort(self):
        for m in ("sonnet", "opus"):
            self.assertEqual(pick(rec=m), pick(rec=m, v5={"first_effort": {}}))

    @needs_eval
    def test_only_what_was_tested_changes(self):
        for req in ({"surface": "code"}, {"attachments": 1}, {"first": False, "chat_tokens": 9000, "current": "haiku"}):
            self.assertEqual(pick(req), pick(req, v5={"first_effort": {}}), req)

    @needs_eval
    def test_a_thank_you_stays_low(self):
        self.assertEqual(pick(text="thanks")[:2], ("haiku", "low"))

    @needs_eval
    def test_config_turns_it_off_or_moves_the_step_and_never_lowers(self):
        self.assertEqual(pick(v5={"first_effort": {}})[1], "low")
        self.assertEqual(pick(v5={"first_effort": {"haiku": "xhigh"}})[1], "xhigh")
        self.assertEqual(pick(rec="opus", v5={"first_effort": {"opus": "low"}}), pick(rec="opus", v5={"first_effort": {}}))
        self.assertEqual(pick(v5={"first_effort": {"haiku": "silly"}})[1], "low")
        self.assertEqual(pick(v5={"first_effort": None})[1], "low")


if __name__ == "__main__":
    unittest.main()
