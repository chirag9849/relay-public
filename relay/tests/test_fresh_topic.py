"""A new, self-contained question in a small chat that is already running (claude.ai /chat/<id>) is routed like a
first message, so a chat left on Opus does not keep Opus for "Suggest some trip ideas for Goa" (29 Nov 2026 fault on
a friend's PC). Fakes only: no network, no key, a temp data folder (tests/__init__.py).
    python -m unittest tests.test_fresh_topic -v
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hooks"))

import learning  # noqa: E402
import route_hook  # noqa: E402
from tests.test_server_v3 import V3Case  # noqa: E402

OFFLINE = {"smart_router": {"enabled": False}, "router_v5": {"enabled": True, "code_followups": "offline"}}
TRIP = "Suggest some trip ideas for Goa, 3-4 days"
SIMPLE = [TRIP, "Suggest gift ideas for my mother's 60th birthday, budget around 5000 rupees",
          "Write a short email to my landlord asking him to fix the leaking tap in the kitchen",
          "Give me a simple dinner recipe with paneer and spinach that takes under 30 minutes",
          "Explain how compound interest works in simple words", "Make a packing list for a 4 day beach trip in December"]
LEANS = ["make it shorter", "ok go ahead", "why?", "and what about the second one", "try again with a smaller budget",
         "Suggest some other ideas instead", "fix this error", "that did not work, still broken"]
# no pronoun, but they point at something in the chat: the stronger model may be needed, so the chat's model stays
POINTS = ["find the mistake in step three", "solve question 4 with full working", "give me more details on the second option",
          "Can you compare both options for me", "make the second one cheaper please", "rewrite with a friendlier tone please",
          "explain the formula used in the model", "use a different font for the heading", "add two more days to the plan"]


class StandsAlone(unittest.TestCase):
    def test_simple_questions_stand_alone(self):
        for t in SIMPLE:
            self.assertTrue(learning.stands_alone(t), t)

    def test_follow_ups_and_failed_fixes_do_not(self):
        for t in LEANS + POINTS:
            self.assertFalse(learning.stands_alone(t), t)


class Routed(V3Case):
    def _plan(self, req):
        self.plans.append(req)
        return route_hook.surface_plan(req, OFFLINE)

    def ask(self, text, **kw):
        body = {"text": text, "first": False, "current": "opus", "chat_tokens": 3000, "surface": "extension"}
        body.update(kw)
        status, _, plan = self.post_json("/route", body)
        self.assertEqual(status, 200)
        return plan, self.plans[-1]

    def test_a_simple_prompt_in_a_small_opus_chat_does_not_keep_opus(self):
        for t in SIMPLE:
            plan, req = self.ask(t)
            self.assertTrue(req["first"], t)
            self.assertIn(plan["rec"], ("haiku", "sonnet"), t)

    def test_the_desk_helper_chat_tab_too(self):
        plan, req = self.ask(TRIP, surface="desk")
        self.assertIn(plan["rec"], ("haiku", "sonnet"))

    def test_follow_ups_still_continue_on_the_chat_model(self):
        for t in LEANS:
            plan, req = self.ask(t)
            self.assertFalse(req["first"], t)

    def test_a_big_chat_unknown_size_or_the_code_tab_is_left_alone(self):
        for kw in ({"chat_tokens": 60000}, {"chat_tokens": 0, "surface": "desk"}, {"surface": "code"}):
            plan, req = self.ask(TRIP, **kw)
            self.assertFalse(req["first"], kw)
        plan, req = self.ask(TRIP, chat_tokens=60000)
        self.assertEqual(plan["rec"], "opus")

    def test_the_instant_answer_before_the_page_read_its_size_does_not_say_opus_first(self):
        plan, req = self.ask(TRIP, chat_tokens=0)          # the extension sends 0 until it has read the chat
        self.assertTrue(req["first"])
        self.assertIn(plan["rec"], ("haiku", "sonnet"))

    def test_risky_prompts_still_go_to_the_stronger_model(self):
        plan, req = self.ask("I have chest pain and my left arm feels numb since morning, what should I do", chat_tokens=3000)
        self.assertEqual(plan["rec"], "opus")


if __name__ == "__main__":
    unittest.main()
