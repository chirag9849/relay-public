"""Rule 108: warn before a switch that makes Claude re-read a cached chat.

Each model keeps its own prompt cache. turn_cost.switch_cache says, for a chat whose current model is warm,
what switching to each other model costs once (in rupees) against staying, how much it saves per later
message, and whether it pays back within a few messages. A chat with no spotted cache gets nothing.
"""
import json
import unittest
from pathlib import Path

from tests.test_hook import HookBase  # first: it puts relay/ and hooks/ on the path

import route_hook  # noqa: E402
import turn_cost  # noqa: E402


def warm(model, tokens):
    return {"context": tokens, "last_model": model, "warm": {model: tokens}}


class SwitchCacheTests(unittest.TestCase):
    def test_no_cache_spotted_gives_nothing(self):
        self.assertEqual(turn_cost.switch_cache({"context": 0, "last_model": None, "warm": {}}), {})
        # a model answered, but more than an hour ago: its cache is cold
        self.assertEqual(turn_cost.switch_cache({"context": 150_000, "last_model": "sonnet", "warm": {}}), {})

    def test_owner_example_sonnet_to_opus(self):
        # 155,000 tokens warm on Sonnet: moving to Opus writes the chat into Opus's cache, about US$1.24 once
        c = turn_cost.switch_cache(warm("sonnet", 155_000))
        self.assertEqual(c["from"], "sonnet")
        self.assertEqual(c["tokens"], 155_000)
        o = c["to"]["opus"]
        self.assertAlmostEqual(o["switch_rs"] - o["steady_rs"], 155_000 * 8.0 / 1e6 * 88, delta=3)
        self.assertGreater(o["extra_rs"], 100)       # about Rs 109 more than staying, this message
        self.assertLess(o["stay_rs"], 5)             # staying reads the warm cache
        self.assertIsNone(o["payback"])              # Opus never costs less per message than Sonnet
        self.assertFalse(o["worth"])
        self.assertNotIn("sonnet", c["to"])          # staying is not a switch

    def test_switch_that_pays_back_in_a_few_messages_is_worth_it(self):
        # A short warm Opus chat: Haiku re-reads it once, then is far cheaper each message
        c = turn_cost.switch_cache(warm("opus", 25_000))
        h = c["to"]["haiku"]
        self.assertTrue(h["worth"])
        self.assertTrue(h["payback"] is None or h["payback"] <= turn_cost.REMAINING_TURNS)

    def test_slow_payback_is_not_worth_it(self):
        # A long warm Opus chat moving to Sonnet: the re-read takes more messages to win back than a few
        c = turn_cost.switch_cache(warm("opus", 400_000))
        s = c["to"]["sonnet"]
        self.assertGreater(s["extra_rs"], 0)
        self.assertIsNotNone(s["payback"])
        self.assertGreater(s["payback"], turn_cost.REMAINING_TURNS)
        self.assertFalse(s["worth"])

    def test_target_already_warm_needs_no_reread(self):
        u = {"context": 150_000, "last_model": "sonnet", "warm": {"sonnet": 150_000, "opus": 150_000}}
        self.assertNotIn("opus", turn_cost.switch_cache(u)["to"])

    def test_rupee_rate(self):
        a = turn_cost.switch_cache(warm("sonnet", 155_000))["to"]["opus"]["extra_rs"]
        b = turn_cost.switch_cache(warm("sonnet", 155_000), rs_per_usd=44)["to"]["opus"]["extra_rs"]
        self.assertAlmostEqual(a, 2 * b, delta=0.05)
        self.assertEqual(turn_cost.RS_PER_USD, 88)


class HookWritesCacheTests(HookBase):
    def _chat_on(self, model, tokens=90_000):
        t = Path(self.tmp.name) / "t.jsonl"
        t.write_text(json.dumps({"type": "assistant", "timestamp": "2099-01-01T00:00:00Z", "message": {
            "model": f"claude-{model}-5-5", "usage": {"input_tokens": 5, "cache_read_input_tokens": tokens}}})
            + chr(10), encoding="utf-8")
        return str(t)

    def test_switch_on_a_warm_chat_carries_the_cache_figures(self):
        path = self._chat_on("sonnet")
        self.send("build me a dashboard app for my tasks")
        route_hook.handle({"prompt": "It's still not opening the page, you have again broken the menu",
                           "session_id": "s1", "transcript_path": path})
        f = self.turn_file()
        self.assertEqual(f["model"], "opus")
        self.assertEqual(f["cache"]["from"], "sonnet")
        self.assertFalse(f["cache"]["to"]["opus"]["worth"])
        self.assertGreater(f["cache"]["to"]["opus"]["extra_rs"], 0)

    def test_new_chat_has_no_cache_figures(self):
        self.send("translate into hindi: good morning")
        self.assertEqual(self.turn_file().get("cache"), {})


if __name__ == "__main__":
    unittest.main()
