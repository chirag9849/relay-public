"""Tests for level.py (what level of output a message needs): fakes only, no network, no real data."""
from __future__ import annotations

import json
import os
import unittest
from unittest import mock

import level as L
import smart_route as sr

CFG = {"smart_router": {"enabled": True}, "router_v5": {"enabled": True}}
CASE = {"text": "make it better", "goal": "build a landing page", "summary": "", "turn": 4, "complaints": 0,
        "turns": [{"him": "build a landing page", "tools": 5, "errors": 0, "reply": "Here is the page."}]}


def answer(level=2, specified=True, big=False, risky=False):
    return {"content": [{"type": "text", "text": json.dumps({"level": level, "specified": specified, "big": big, "risky": risky})}],
            "usage": {"input_tokens": 900, "output_tokens": 20}}


class Read(unittest.TestCase):
    def setUp(self):
        self.sent = []
        for p in (mock.patch.dict(os.environ, {"RELAY_NO_SMART": "0"}), mock.patch.object(sr, "_key", return_value="fake-key"),
                  mock.patch.object(sr, "_paused", return_value=False), mock.patch.object(sr.budget, "reserve", return_value=True),
                  mock.patch.object(sr.budget, "record")):
            p.start()
            self.addCleanup(p.stop)

    def go(self, reply, text="rename the variable foo to bar in utils.py", case=None, cfg=CFG):
        def post(o, key, body, timeout, opener):
            self.sent.append((body, timeout))
            return reply if isinstance(reply, tuple) else ("ok", reply)
        with mock.patch.object(sr, "_post", side_effect=post):
            return L.read(text, case, cfg)

    def test_reads_the_answer_and_asks_like_followup(self):
        got = self.go(answer(3, False, True, True), "design me the best logo")
        self.assertEqual({k: got[k] for k in ("level", "specified", "big", "risky", "source")},
                         {"level": 3, "specified": False, "big": True, "risky": True, "source": "haiku"})
        self.assertGreater(got["usd"], 0)
        body, timeout = self.sent[0]
        self.assertEqual(timeout, 2.5)
        self.assertEqual(body["model"], "claude-haiku-5-5")
        self.assertEqual(body["output_config"]["effort"], "low")
        self.assertEqual(body["output_config"]["format"]["type"], "json_schema")
        self.assertIn("<message>", body["messages"][0]["content"])

    def test_the_chat_is_sent_with_the_message(self):
        self.go(answer(3), "make it better", CASE)
        sent = self.sent[0][0]["messages"][0]["content"]
        self.assertIn("build a landing page", sent)
        self.assertIn("Here is the page.", sent)
        self.assertIn("make it better", sent)

    def test_named_model_is_left_to_existing_code(self):
        for t in ("use opus for this", "please run it on sonnet", "switch to haiku"):
            self.assertIsNone(self.go(answer(), t))
        self.assertEqual(self.sent, [])

    def test_short_best_words_need_no_call_but_are_not_called_safe(self):
        got = self.go(answer(), "think hard")
        self.assertEqual((got["level"], got["source"], got["usd"], got["risky"]), (3, "words", 0.0, True))
        self.assertEqual(self.sent, [])
        self.go(answer(), "think hard", CASE)                  # with a chat to read, it is asked
        self.assertEqual(len(self.sent), 1)
        self.go(answer(), "think hard about how to word the notice to staff, and then " + "x " * 20)   # long: asked
        self.assertEqual(len(self.sent), 2)

    def test_failures_are_none(self):
        for bad in (("timeout", None), ("http", (500, None)), ("error", None), ("ok", {"content": []}),
                    ("ok", {"content": [{"type": "text", "text": "not json"}]}),
                    ("ok", answer(level=0)), ("ok", answer(level=4)),
                    ("ok", {"content": [{"type": "text", "text": json.dumps({"level": 2, "specified": "yes", "big": False, "risky": False})}]})):
            self.assertIsNone(self.go(bad), bad)

    def test_off_switches_send_nothing(self):
        with mock.patch.dict(os.environ, {"RELAY_NO_SMART": "1"}):
            self.assertIsNone(self.go(answer()))
        self.assertIsNone(self.go(answer(), cfg={}))
        with mock.patch.object(sr, "_key", return_value=None):
            self.assertIsNone(self.go(answer()))
        with mock.patch.object(sr.budget, "reserve", return_value=False):
            self.assertIsNone(self.go(answer()))
        self.assertEqual(self.sent, [])

    def test_private_chat_is_never_sent_and_a_friend_copy_holds_back_the_message(self):
        with mock.patch.object(sr, "_sensitive", return_value=True):
            self.assertIsNone(self.go(answer(), "make it better", CASE))
            self.assertEqual(self.sent, [])
            self.assertIsNotNone(self.go(answer(), "plain message"))          # his own copy sends a private new message
            friend = {**CFG, "router_v5": {"enabled": True, "send_private": False}}
            n = len(self.sent)
            self.assertIsNone(self.go(answer(), "plain message", cfg=friend))
            self.assertEqual(len(self.sent), n)

    def test_only_the_relay_key_is_used(self):
        self.assertEqual(sr._opts(CFG)["key_env"], "ANTHROPIC_API_KEY")        # mapped to RELAY_ANTHROPIC_API_KEY by relay.get_key
        import relay
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "other", "RELAY_ANTHROPIC_API_KEY": ""}, clear=False), \
                mock.patch.object(relay, "_windows_user_env", return_value=None):
            self.assertIsNone(relay.get_key("ANTHROPIC_API_KEY"))

    def test_a_number_at_the_start_of_a_line_in_the_chat_stops_the_call(self):
        case = {**CASE, "turns": [{"him": "My details:\n9876543210\nthanks", "tools": 0, "errors": 0, "reply": "ok"}]}
        self.assertIsNone(self.go(answer(2), "make it better", case))
        self.assertEqual(self.sent, [])

    def test_the_level_reader_has_thinking_off(self):
        self.go(answer(2), "make it better", CASE)
        self.assertEqual(self.sent[0][0]["thinking"], {"type": "disabled"})


if __name__ == "__main__":
    unittest.main()
