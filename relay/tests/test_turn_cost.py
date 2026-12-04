"""Turn cost estimates: when switching a chat to a cheaper model really saves (rule 45)."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import turn_cost

NOW = 1_800_000_000.0


def iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def transcript(rows):
    """rows: (model, context tokens, seconds ago)."""
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8")
    f.write(json.dumps({"type": "user", "message": {"content": "hi"}}) + "\n")
    for model, ctx, ago in rows:
        f.write(json.dumps({"type": "assistant", "timestamp": iso(NOW - ago), "message": {
            "model": model, "usage": {"input_tokens": 2, "cache_read_input_tokens": ctx - 1002,
                                      "cache_creation_input_tokens": 1000, "output_tokens": 50}}}) + "\n")
    f.write("not json\n")
    f.close()
    return f.name


class ReadUsageTests(unittest.TestCase):
    def test_new_chat_has_no_usage(self):
        self.assertEqual(turn_cost.read_usage(None, NOW), {"context": 0, "last_model": None, "warm": {}})
        self.assertEqual(turn_cost.read_usage("missing.jsonl", NOW)["context"], 0)

    def test_last_request_and_warm_models(self):
        path = transcript([("claude-haiku-5-5", 101_000, 3 * 3600), ("claude-opus-5-5", 150_000, 60)])
        self.addCleanup(Path(path).unlink)
        u = turn_cost.read_usage(path, NOW)
        self.assertEqual(u["context"], 150_000)
        self.assertEqual(u["last_model"], "opus")
        self.assertEqual(u["warm"], {"opus": 150_000})   # Haiku's cache expired after an hour

    def test_lean_answers_do_not_count_as_chat_cache(self):
        path = transcript([("claude-opus-5-5", 120_000, 120), ("claude-haiku-5-5", 1_500, 60)])
        self.addCleanup(Path(path).unlink)
        u = turn_cost.read_usage(path, NOW)
        self.assertEqual(u["context"], 120_000)
        self.assertEqual(u["last_model"], "haiku")   # the lean answer still answered last
        self.assertEqual(u["warm"], {"opus": 120_000})

    def test_mod_made_reply_does_not_claim_the_chat_model(self):
        # Live 27 Nov: the app labels a lean answer with the chat's model (Opus) under a msg_hook_ id
        path = transcript([("claude-opus-5-5", 120_000, 120)])
        self.addCleanup(Path(path).unlink)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "assistant", "timestamp": iso(NOW - 30), "message": {
                "id": "msg_hook_abc", "model": "claude-opus-5-5",
                "usage": {"input_tokens": 1488, "output_tokens": 39}}}) + chr(10))
        u = turn_cost.read_usage(path, NOW)
        self.assertIsNone(u["last_model"])
        self.assertEqual(u["context"], 120_000)

    def test_family(self):
        self.assertEqual(turn_cost.family("claude-haiku-5-5"), "haiku")
        self.assertEqual(turn_cost.family("sonnet"), "sonnet")
        self.assertIsNone(turn_cost.family("gpt-oss-120b"))


class CostTests(unittest.TestCase):
    def test_new_chat_cheaper_on_smaller_models(self):
        c = turn_cost.all_costs({"context": 0, "warm": {}})
        self.assertLess(c["haiku"] * 20, c["opus"])
        self.assertLess(c["sonnet"], c["opus"])

    def test_long_warm_opus_chat_is_cheaper_to_keep_than_cold_haiku(self):
        # 27 Nov finding: a long Opus chat would have to be written into Haiku's cache first
        u = {"context": 150_000, "warm": {"opus": 150_000}}
        c = turn_cost.all_costs(u)
        self.assertGreater(c["haiku"], c["opus"])
        self.assertGreater(c["sonnet"], c["opus"])

    def test_short_chat_still_saves_on_haiku(self):
        u = {"context": 40_000, "warm": {"opus": 40_000}}
        c = turn_cost.all_costs(u)
        self.assertLess(c["haiku"], c["opus"])

    def test_warm_haiku_stays_cheap(self):
        u = {"context": 150_000, "warm": {"opus": 120_000, "haiku": 150_000}}
        c = turn_cost.all_costs(u)
        self.assertLess(c["haiku"], c["opus"])

    def test_haiku_price_step_above_100k(self):
        self.assertEqual(turn_cost.prices("haiku", 100_000)["in"], 0.10)
        self.assertEqual(turn_cost.prices("haiku", 100_001)["in"], 0.50)

    def test_config_overrides(self):
        c = turn_cost.turn_cost("opus", {"context": 10_000, "warm": {}}, overrides={"opus": {"write": 0.0,
                                                                                     "read": 0.0, "out": 0.0}})
        self.assertEqual(c, 0.0)


if __name__ == "__main__":
    unittest.main()
