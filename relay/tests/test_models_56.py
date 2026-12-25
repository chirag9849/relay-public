"""Opus 5.6 and Sonnet 5.6 (Dec 2026): every place that reads a model's name knows both the 5.5 and the 5.6 ids, a
transcript costs the same under either (same prices), and the paid calls fit what the 5.6 models accept.
Made-up transcripts and a fake API: no network, no key."""
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import audit_share
import code_rating
import fable_pick
import judge
import picker
import savings_replay
import shared_learning
import terminal
import turn_cost
from tests.test_daily_savings import Base as SavingsBase, ist
from tests.test_smart_route import KEY, SmartCase, USAGE, message, smart_route

RELAY = Path(__file__).resolve().parent.parent


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class NameTests(unittest.TestCase):
    def test_every_reader_knows_both_versions(self):
        statusline = _module("statusline_56", RELAY / "hooks" / "statusline.py")
        readers = {"turn_cost": turn_cost.family, "judge": judge.family, "code_rating": code_rating.family,
                   "fable_pick": fable_pick.family, "terminal": terminal.family, "audit_share": audit_share._family,
                   "savings_replay": savings_replay.family, "statusline": statusline._family,
                   "shared_learning": shared_learning.model_of}
        for fam in ("opus", "sonnet"):
            for version in ("5-5", "5-6"):
                for name, read in readers.items():
                    self.assertEqual(read(f"claude-{fam}-{version}"), fam, (name, version))

    def test_the_models_relay_calls(self):
        self.assertEqual(picker.OPUS["model"], "claude-opus-5-6")
        self.assertEqual(judge.MODEL_ID, {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-6",
                                          "opus": "claude-opus-5-6"})
        prices = picker.OPUS["price_per_mtok"]
        self.assertEqual((prices["input"], prices["output"]), judge.PRICE["opus"])
        self.assertAlmostEqual(prices["input"] * prices["cache_read_x"], turn_cost.PRICES["opus"]["read"])


class PriceTests(SavingsBase):
    def day(self, version):
        """One day of an Opus and a Sonnet chat with a Sonnet helper, all on `version`; the figures of that day."""
        self.setUp()
        self.chat([dict(t=ist(28, 10, i), ctx=150_000 + 1000 * i, effort="high", think=600) for i in range(4)], sid="s1")
        self.chat([dict(t=ist(28, 11, i), ctx=90_000, fam="sonnet") for i in range(3)], sid="s2")
        self.chat([dict(t=ist(28, 10, 2), ctx=40_000, fam="sonnet")], sid="s1", helper="agent-1")
        for f in Path(self.root).rglob("*.jsonl"):
            f.write_text(f.read_text(encoding="utf-8").replace("-5-5", "-" + version), encoding="utf-8")
        convs = savings_replay.parse_all(self.root, ((), None))
        requests = [r for c in convs for r in c["rs"]]
        self.assertEqual(len(requests), 8, version)            # none dropped as an unknown model
        self.assertTrue(all(r["model"].endswith(version) for r in requests))
        got = self.run_it()
        return json.dumps(got["days"], sort_keys=True), sorted((r["fam"], r["ctx"], r["out"]) for r in requests)

    def test_a_transcript_costs_the_same_on_5_6(self):
        old, new = self.day("5-5"), self.day("5-6")
        self.assertIn("base_usd", old[0])
        self.assertEqual(old, new)


class ReplyTests(SmartCase):
    def ask(self, stop):
        body = message({"hardest": "x", "haiku": 5, "sonnet": 5, "opus": 2}, USAGE, stop=stop)
        last = {}
        with mock.patch.object(smart_route, "_key", return_value=KEY), \
                mock.patch.object(smart_route, "_post", return_value=("ok", body)):
            o = {**smart_route._opts({"smart_router": {"enabled": True}}), **picker.OPUS}
            got = smart_route._request(o, {}, [{"type": "text", "text": "s"}], "u", 1000, 3.0, None, "classify-opus-10p", False,
                                       {"output_config": {"effort": "low"}}, last=last)
        return got, last

    def test_json_that_never_met_the_schema_is_not_read(self):
        got, last = self.ask("schema_enforcement_failed")
        self.assertEqual((got, last["reason"]), (None, "bad_answer"))
        self.assertGreater(last["usd"], 0)                     # it was billed, so it is counted
        self.assertIsNotNone(self.ask("end_turn")[0])


class CloudKitTests(unittest.TestCase):
    def test_the_haiku_check_reads_the_text_block(self):
        route = _module("cloud_route_56", RELAY / "cloud_kit" / "route.py")
        sent = []

        def urlopen(req, timeout=None):
            sent.append(json.loads(req.data))
            return io.BytesIO(json.dumps({"content": [{"type": "thinking", "thinking": ""},
                                                      {"type": "text", "text": "opus high"}]}).encode())
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(route, "_spent_path", return_value=os.path.join(d, "spend.json")), \
                mock.patch.dict(os.environ, {"RELAY_ANTHROPIC_API_KEY": "sk-ant-not-real"}), \
                mock.patch.object(route.urllib.request, "urlopen", urlopen):
            self.assertEqual(route.haiku_pick("a made-up message"), ("opus", "high"))
        self.assertEqual(sent[0]["thinking"], {"type": "disabled"})


if __name__ == "__main__":
    unittest.main()
