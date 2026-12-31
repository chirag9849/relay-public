"""Rule 304: what fits a message is one factor. The others (a long chat's re-read, a short go-ahead, files, stuck, medical, a model
he names, Fable, the effort) still decide after a pick by Haiku, on the real path: POST /route and the Code hook. Fakes only."""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "hooks")]
import route_hook  # noqa: E402
import smart_route as sr  # noqa: E402
from tests.test_server_v3 import V3Case  # noqa: E402

CFG = {"smart_router": {"enabled": True, "plan": True}, "api_budget": {"monthly_inr": 300, "inr_per_usd": 88},
       "router_v5": {"enabled": True, "code_followups": "chat", "risk": "balanced", "first_effort": {"haiku": "high"}}}
EASY = "please put these four names in alphabetical order for the seating list and number them"
SAID = [{"role": "user", "text": "plan the dinner"}, {"role": "assistant", "text": "Here is the plan, with four guests."}]


class Factors(V3Case):
    def setUp(self):
        super().setUp()
        for p in (mock.patch.dict(os.environ, {"RELAY_DATA_DIR": self.tmp.name, "RELAY_NO_SMART": "0"}),
                  mock.patch.object(route_hook, "DATA_DIR", Path(self.tmp.name)), mock.patch.object(sr, "_request", side_effect=self.reader),
                  mock.patch.object(self.httpd, "_v3_config", return_value=CFG)):
            p.start()
            self.addCleanup(p.stop)
        self.rates, self.says, self.asked = (5, 2, 1), "sonnet", []

    def _plan(self, req):
        return route_hook.surface_plan(req, CFG)

    def reader(self, o, config, system, user, tokens, timeout, opener, label, *a, **k):
        self.asked.append((label, system[0]["text"], user))
        h, s, o = self.rates
        return json.dumps({"task": "t", "hardest": "x", "haiku": h, "sonnet": s, "opus": o, "model": self.says, "effort": "low",
                           "confidence": 0.9, "category": "other", "why": "x"})

    def ask(self, text=EASY, tokens=0, current="opus", **kw):
        """(the model shown, its effort, the switch advice, the whole answer)"""
        body = {"text": text, "first": not tokens, "current": current, "chat_tokens": tokens, "surface": "extension", **kw}
        if tokens and body["surface"] == "extension":
            body.setdefault("history", SAID)
        status, _, plan = self.post_json("/route", body)
        self.assertEqual(status, 200)
        cell = next((c for c in plan["grid"] if c.get("rec")), {})
        return cell.get("model"), cell.get("effort"), plan["switch"], plan

    # what fits the message: the rates of 31 Dec 2026, normal chats only

    def test_a_chat_has_its_own_rates_and_goes_to_haiku_only_when_haiku_is_surer(self):
        for haiku, chat, code in ((10, "haiku", "haiku"), (13, "sonnet", "haiku")):
            self.rates = (haiku, 4, 2)
            self.assertEqual(self.ask(f"{EASY} {haiku}")[0], chat)
            self.assertIn("haiku 47, sonnet 5, opus 2", self.asked[-1][1] + self.asked[-2][1])
            self.asked.clear()
            self.assertEqual(self.ask(f"{EASY} {haiku}", surface="code")[0], code)
            self.assertNotIn("sonnet 5, opus 2", "".join(a[1] for a in self.asked))

    def test_the_second_reader_is_sonnet_in_a_chat_and_opus_in_code(self):
        def reader(o, config, system, user, tokens, timeout, opener, label, *a, **k):
            self.rates = (70, 6, 2) if "opus" in label else first
            self.model = o["model"]
            return self.reader(o, config, system, user, tokens, timeout, opener, label)
        first = (70, 23, 5)              # alone: Opus, with Sonnet's number close to the line
        with mock.patch.object(sr, "_request", side_effect=reader):
            self.assertEqual(self.ask(EASY + " a")[0], "sonnet")
            self.assertEqual(self.model, "claude-sonnet-5-6")
            self.assertEqual((self.ask(EASY + " b", surface="code")[0], self.model), ("sonnet", "claude-opus-5-6"))
            first = (12, 5, 2)
            self.assertEqual(self.ask(EASY + " c", surface="code")[0], "haiku")

    def test_code_picks_as_before_when_opus_reads_haiku_62_24_6_as_62_14_4(self):
        def reader(o, config, system, user, tokens, timeout, opener, label, *a, **k):
            self.rates = (62, 14, 4) if "opus" in label else (62, 24, 6)
            return self.reader(o, config, system, user, tokens, timeout, opener, label)
        with mock.patch.object(sr, "_request", side_effect=reader):
            self.assertEqual(self.ask(surface="code")[0], "sonnet")

    def test_a_passed_over_haiku_never_looks_better_than_the_pick(self):
        self.rates = (13, 4, 2)
        model, _, _, plan = self.ask()
        shown = {(c["model"], c["effort"]): c["conf"] for c in plan["grid"]}
        self.assertEqual(model, "sonnet")
        self.assertLess(shown["haiku", "high"], 0.85)
        self.assertLessEqual(shown["haiku", "high"], plan["options"]["sonnet"]["conf"])

    # what decides beside it

    def test_an_easy_message_in_a_long_opus_chat_stays_and_says_why(self):
        self.rates = (40, 5, 2)
        for tokens in (50_000, 150_000, 400_000):
            for surface in ("extension", "desk"):
                model, _, switch, _ = self.ask(f"{EASY} {tokens}{surface}", tokens, surface=surface)
                self.assertEqual((model, switch["from"], switch["to"], switch["verdict"]), ("sonnet", "opus", "sonnet", "stay"))
                self.assertGreater(switch["payback"], 5)

    def test_the_same_in_a_small_chat_switches_without_a_word(self):
        model, _, switch, _ = self.ask(tokens=3000)
        self.assertEqual((model, switch), ("sonnet", None))

    def test_a_too_weak_model_still_moves_up_in_a_long_chat(self):
        self.says = "opus"
        model, _, switch, _ = self.ask(tokens=60_000, current="haiku")
        self.assertEqual((model, switch["verdict"]), ("opus", "stronger"))

    def test_a_short_go_ahead_keeps_the_chats_model_at_any_size(self):
        self.says = "haiku"
        for tokens in (3000, 50_000, 150_000, 400_000):
            for surface in ("extension", "desk", "code"):
                for current in ("opus", "sonnet", "haiku"):
                    model, _, switch, _ = self.ask("ok go ahead", tokens, current, surface=surface)
                    self.assertEqual((model, switch), (current, None), (tokens, surface))

    def test_the_mod_gets_the_re_read_only_for_a_warm_chat(self):
        for stamp, warm in (("2099-01-01T00:00:00Z", True), ("2020-01-01T00:00:00Z", False)):
            path = Path(self.tmp.name) / f"{warm}.jsonl"
            path.write_text(json.dumps({"type": "assistant", "timestamp": stamp, "message": {"model": "claude-opus-5-6", "usage": {
                "input_tokens": 5, "cache_read_input_tokens": 150_000}}}) + "\n", encoding="utf-8")
            cache = route_hook._cache(route_hook._usage(str(path), route_hook.time.time()), EASY, CFG)
            self.assertEqual("sonnet" in cache.get("to", {}), warm)
            if warm:
                self.assertFalse(cache["to"]["sonnet"]["worth"])      # cacheGate asks him before the switch

    def test_medical_a_named_model_and_files_outrank_an_easy_reading(self):
        self.assertEqual(self.ask("I have chest pain and my left arm feels numb since morning, what should I do")[0], "opus")
        self.assertEqual(self.ask("use opus for this: " + EASY)[0], "opus")
        self.rates = (80, 45, 5)
        self.assertEqual(self.ask("use haiku for this: " + EASY)[0], "haiku")
        self.ask(EASY + " again", attachments=2)
        self.assertIn("2 file(s) attached", self.asked[-1][2])

    def test_a_failed_fix_goes_to_opus_when_no_reader_answers(self):
        with mock.patch.object(sr, "_request", return_value=None):
            self.assertEqual(self.ask("that did not work, it is still broken after your last fix", 60_000, "sonnet")[0], "opus")

    def test_the_effort_asked_for_counts_and_haiku_opens_a_chat_at_high(self):
        self.assertEqual(self.ask()[:2], ("haiku", "high"))
        self.assertEqual(self.ask(surface="code")[:2], ("haiku", "low"))


if __name__ == "__main__":
    unittest.main()
