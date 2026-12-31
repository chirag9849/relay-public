"""Tests for smart_route.py (the Haiku API router and the handover note) against a fake Anthropic server.

No network beyond 127.0.0.1, no real key (the key lookup is replaced), and each test has its own data folder and
fake clock, so the real usage database is never touched. Run from the relay folder:
    python -m unittest tests.test_smart_route -v
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import budget  # noqa: E402
from tests import needs_eval_files  # noqa: E402
import smart_route  # noqa: E402
from tests.fakes import FakeServer, hang, http_error, json_resp  # noqa: E402

KEY = "sk-ant-api03-TESTKEY-not-real-0123456789"
IST = budget.IST


def ist(y, m, d, hh=12, mm=0) -> float:
    return dt.datetime(y, m, d, hh, mm, tzinfo=IST).timestamp()


def message(answer, usage=None, stop="end_turn", extra_blocks=None):
    text = answer if isinstance(answer, str) else json.dumps(answer)
    blocks = list(extra_blocks or []) + [{"type": "text", "text": text}]
    out = {"id": "msg_test", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
           "content": blocks, "stop_reason": stop}
    if usage is not None:
        out["usage"] = usage
    return out


ANSWER = {"model": "sonnet", "effort": "high", "confidence": 0.91, "category": "coding_agentic",
          "why": "Multi-step app work."}
USAGE = {"input_tokens": 120, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 5000,
         "output_tokens": 40}


class SmartCase(unittest.TestCase):
    cap = 300

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-smart-")
        self.addCleanup(self.tmp.cleanup)
        for p in (mock.patch.dict(os.environ, {"RELAY_DATA_DIR": self.tmp.name}),
                  mock.patch.object(budget, "CONFIG_OVERRIDE", None),
                  mock.patch.object(smart_route, "_key", lambda name: KEY),
                  mock.patch.object(smart_route, "now_fn", lambda: self.now)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("RELAY_NO_SMART", None)
        budget._reserved_usd = 0.0
        self.now = ist(2026, 11, 20)
        self.fake = FakeServer().start()
        self.addCleanup(self.fake.stop)
        self.config = {
            "smart_router": {"enabled": True, "base_url": self.fake.base + "/anthropic",
                             "pause_seconds": 60},
            "api_budget": {"monthly_inr": self.cap, "inr_per_usd": 88}}

    def reply(self, *responses):
        self.fake.on("anthropic", "v1/messages", *responses)

    def requests(self):
        return [r for r in self.fake.requests if r["endpoint"] == "v1/messages"]

    def spend(self):
        return budget.month_spend_inr(self.now)

    def ask(self, text="rename the variable foo to bar in this function", ctx=None, **kw):
        return smart_route.classify(text, ctx or {"first": False, "current": "opus"}, self.config, **kw)


class TestClassify(SmartCase):
    """The long prompt, which reads later messages (picker.py reads the first one)."""
    def test_parses_the_answer_and_sends_the_right_request(self):
        self.reply(json_resp(message(ANSWER, USAGE)))
        got = self.ask(ctx={"first": False, "current": "opus", "chat_tokens": 1234, "attachments": 2,
                            "rules_rec": "haiku"})
        self.assertEqual({k: got[k] for k in ("model", "effort", "confidence", "category", "why")}, ANSWER)
        self.assertEqual(len(self.requests()), 1)
        r = self.requests()[0]
        self.assertEqual(r["method"], "POST")
        self.assertEqual(r["headers"]["x-api-key"], KEY)
        self.assertEqual(r["headers"]["anthropic-version"], "2026-10-21")
        body = r["body"]
        self.assertEqual(body["model"], "claude-haiku-5-5")
        self.assertEqual(body["max_tokens"], 120)
        self.assertEqual(body["system"][0]["cache_control"], {"type": "ephemeral"})
        self.assertEqual(body["system"][0]["text"], smart_route.PROMPT_PATH.read_text(encoding="utf-8").strip())
        self.assertEqual(body["thinking"], {"type": "disabled"})
        for banned in ("temperature", "top_p", "top_k", "stream"):
            self.assertNotIn(banned, body)
        user = body["messages"][0]["content"]
        self.assertEqual(body["messages"][0]["role"], "user")
        self.assertIn("rename the variable foo", user)
        self.assertIn("follow-up in a chat", user)
        self.assertIn("chat is on opus", user)
        self.assertIn("about 1234 tokens", user)
        self.assertIn("2 attached", user)
        self.assertNotIn(KEY, json.dumps(body))

    def test_the_key_is_never_in_the_url_or_the_result(self):
        self.reply(json_resp(message(ANSWER, USAGE)))
        got = self.ask()
        self.assertNotIn(KEY, self.requests()[0]["path"])
        self.assertNotIn(KEY, json.dumps(got))
        self.assertNotIn(KEY, repr(smart_route.LAST))

    def test_spend_is_recorded_from_the_usage_block(self):
        self.reply(json_resp(message(ANSWER, USAGE)))
        got = self.ask()
        expect = (120 * 0.10 + 5000 * 0.10 * 0.1 + 40 * 0.50) / 1e6
        self.assertAlmostEqual(got["usd"], expect, places=9)
        self.assertAlmostEqual(self.spend(), expect * 88, places=7)

    def test_without_a_usage_block_the_worst_case_is_recorded(self):
        self.reply(json_resp(message(ANSWER)))
        self.ask()
        self.assertGreater(self.spend(), 0.01)

    def test_json_inside_prose_or_a_code_fence_still_parses(self):
        fenced = "Here you go:\n```json\n" + json.dumps(ANSWER) + "\n```\nHope that helps."
        self.reply(json_resp(message(fenced, USAGE)))
        self.assertEqual(self.ask()["model"], "sonnet")

    def test_a_thinking_block_before_the_text_is_skipped(self):
        blocks = [{"type": "thinking", "thinking": "", "signature": "sig"}]
        self.reply(json_resp(message(ANSWER, USAGE, extra_blocks=blocks)))
        self.assertEqual(self.ask()["model"], "sonnet")

    def test_odd_values_are_cleaned_up(self):
        self.reply(json_resp(message({"model": "OPUS", "effort": "extreme", "confidence": 7, "category": "Debug ging!",
                                      "why": "x" * 500}, USAGE)))
        got = self.ask()
        self.assertEqual(got["model"], "opus")
        self.assertEqual(got["effort"], "high")          # the default for opus
        self.assertEqual(got["confidence"], 1.0)
        self.assertEqual(got["category"], "debugging")
        self.assertLessEqual(len(got["why"]), 200)

    def test_unknown_model_is_not_an_answer(self):
        self.reply(json_resp(message({"model": "fable", "effort": "low", "confidence": 0.9}, USAGE)))
        self.assertIsNone(self.ask())
        self.assertEqual(smart_route.LAST["reason"], "bad_answer")
        self.assertGreater(self.spend(), 0)               # the call happened, so it counts

    def test_malformed_reply_text_gives_none(self):
        self.reply(json_resp(message("I think sonnet would be best.", USAGE)))
        self.assertIsNone(self.ask())
        self.assertEqual(smart_route.LAST["reason"], "bad_answer")

    def test_malformed_http_body_gives_none(self):
        self.reply(http_error(200, "this is not json {"))
        self.assertIsNone(self.ask())
        self.assertEqual(smart_route.LAST["reason"], "bad_reply")

    def test_empty_content_and_refusal_give_none(self):
        self.reply(json_resp({"type": "message", "content": [], "stop_reason": "end_turn", "usage": USAGE}))
        self.assertIsNone(self.ask())
        self.reply(json_resp(message(ANSWER, USAGE, stop="refusal")))
        self.assertIsNone(self.ask())
        self.assertEqual(smart_route.LAST["reason"], "refusal")

    def test_401_gives_none_and_pauses_further_calls(self):
        self.reply(http_error(401, {"type": "error", "error": {"type": "authentication_error",
                                                               "message": "invalid x-api-key " + KEY}}))
        self.assertIsNone(self.ask())
        self.assertEqual(smart_route.LAST["reason"], "auth_401")
        self.assertNotIn(KEY, repr(smart_route.LAST))
        self.assertEqual(self.spend(), 0.0)               # a rejected call costs nothing
        self.assertIsNone(self.ask())                     # paused: no second request
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual(smart_route.LAST["reason"], "paused")
        self.now += 601                                   # the pause is over
        self.reply(json_resp(message(ANSWER, USAGE)))
        self.assertEqual(self.ask()["model"], "sonnet")

    def test_429_gives_none_and_honours_retry_after(self):
        self.reply(http_error(429, {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}},
                              headers={"retry-after": "120"}))
        self.assertIsNone(self.ask())
        self.assertEqual(smart_route.LAST["reason"], "rate_limit")
        self.now += 100
        self.assertIsNone(self.ask())
        self.assertEqual(smart_route.LAST["reason"], "paused")
        self.now += 30
        self.reply(json_resp(message(ANSWER, USAGE)))
        self.assertIsNotNone(self.ask())

    def test_overloaded_529_and_500_give_none(self):
        self.reply(http_error(529, {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}))
        self.assertIsNone(self.ask())
        self.assertEqual(smart_route.LAST["reason"], "server_529")
        self.now += 61
        self.reply(http_error(500, "boom"))
        self.assertIsNone(self.ask())

    def test_a_five_second_sleep_times_out_and_the_call_returns_in_time(self):
        self.reply(hang(5))
        t0 = time.monotonic()
        got = self.ask(timeout=0.4)
        took = time.monotonic() - t0
        self.assertIsNone(got)
        self.assertLess(took, 2.0)
        self.assertEqual(smart_route.LAST["reason"], "timeout")
        self.assertGreater(self.spend(), 0)               # the API may have billed it: the worst case counts
        self.assertIsNone(self.ask(timeout=0.4))          # and it pauses, so the next message is not delayed
        self.assertEqual(len(self.requests()), 1)

    def test_connection_dropped_gives_none(self):
        from tests.fakes import close_now
        self.reply(close_now())
        self.assertIsNone(self.ask(timeout=1.0))

    def test_unreachable_server_gives_none(self):
        self.config["smart_router"]["base_url"] = "http://127.0.0.1:1"
        self.assertIsNone(self.ask(timeout=1.0))

    def test_no_key_means_no_request(self):
        with mock.patch.object(smart_route, "_key", lambda name: None):
            self.assertIsNone(self.ask())
        self.assertEqual(smart_route.LAST["reason"], "no_key")
        self.assertEqual(self.requests(), [])

    def test_off_in_config_or_by_the_test_switch(self):
        self.config["smart_router"]["enabled"] = False
        self.assertIsNone(self.ask())
        self.config["smart_router"]["enabled"] = True
        with mock.patch.dict(os.environ, {"RELAY_NO_SMART": "1"}):
            self.assertIsNone(self.ask())
        del self.config["smart_router"]
        self.assertIsNone(self.ask())
        self.assertEqual(self.requests(), [])

    def test_empty_text_is_not_sent(self):
        self.assertIsNone(self.ask("   "))
        self.assertEqual(self.requests(), [])

    def test_private_text_is_still_routed(self):
        # Owner, 28 Nov: private messages must not skip the Haiku call (Haiku is Claude, where they go anyway).
        texts = ("my card number is 4111 1111 1111 1111, can you check the bill",
                 "email me at someone@example.com about this",
                 "my password is hunter2 please store it")
        for text in texts:
            self.reply(json_resp(message(ANSWER, USAGE)))
            self.assertIsNotNone(self.ask(text), text)
        self.assertEqual(len(self.requests()), len(texts))

    def test_routing_works_without_the_privacy_module(self):
        self.reply(json_resp(message(ANSWER, USAGE)))
        with mock.patch.dict(sys.modules, {"privacy": None}):
            self.assertIsNotNone(self.ask())
        self.assertEqual(len(self.requests()), 1)

    def test_long_text_is_cut_before_it_is_sent(self):
        self.reply(json_resp(message(ANSWER, USAGE)))
        self.ask("word " * 20000)
        sent = self.requests()[0]["body"]["messages"][0]["content"]
        self.assertLess(len(sent), smart_route.MAX_TEXT_CHARS + 600)

    def test_an_injected_opener_is_used(self):
        class Resp:
            def __init__(self, data):
                self.data = data

            def read(self, n=-1):
                return self.data

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        seen = {}

        def opener(req, timeout):
            seen["url"] = req.full_url
            seen["timeout"] = timeout
            return Resp(json.dumps(message(ANSWER, USAGE)).encode())

        got = self.ask(opener=opener, timeout=1.5)
        self.assertEqual(got["model"], "sonnet")
        self.assertTrue(seen["url"].endswith("/anthropic/v1/messages"))
        self.assertEqual(seen["timeout"], 1.5)
        self.assertEqual(self.requests(), [])

    def test_nothing_ever_raises(self):
        with mock.patch.object(smart_route, "_post", side_effect=RuntimeError("boom")):
            self.assertIsNone(self.ask())
        self.assertEqual(smart_route.LAST["reason"], "internal_error")
        self.assertIsNone(smart_route.classify(None, None, None))


class TestClassifyBudget(SmartCase):
    def test_budget_exhausted_means_no_request(self):
        budget.record(300 / 88, "earlier", self.now, cfg=self.config["api_budget"])
        self.assertIsNone(self.ask())
        self.assertEqual(smart_route.LAST["reason"], "budget")
        self.assertEqual(self.requests(), [])

    def test_the_month_rolls_over_in_indian_time(self):
        budget.record(300 / 88, "earlier", ist(2026, 11, 30, 23, 0), cfg=self.config["api_budget"])
        self.now = ist(2026, 11, 30, 23, 30)
        self.assertIsNone(self.ask())
        self.assertEqual(smart_route.LAST["reason"], "budget")
        self.now = ist(2026, 12, 1, 0, 5)                 # the 1st in India (still 30 Nov in UTC)
        self.reply(json_resp(message(ANSWER, USAGE)))
        self.assertEqual(self.ask()["model"], "sonnet")
        self.assertEqual(len(self.requests()), 1)

    def test_the_cap_is_never_crossed_even_when_every_call_costs_its_worst_case(self):
        self.config["api_budget"]["monthly_inr"] = 0.6    # a handful of calls
        self.fake.default("anthropic", "v1/messages", json_resp(message(ANSWER)))   # no usage: worst case booked
        answered = refused = 0
        for _ in range(30):
            if self.ask():
                answered += 1
            elif smart_route.LAST["reason"] == "budget":
                refused += 1
            self.assertLessEqual(self.spend(), 0.6 + 1e-9)
        self.assertGreater(answered, 0)
        self.assertGreater(refused, 0)
        self.assertEqual(len(self.requests()), answered)

    def test_the_worst_case_is_never_below_the_real_cost(self):
        o = smart_route._opts(self.config)
        system = len(smart_route._system_prompt())
        worst = smart_route.worst_case_usd(system, 4000, 120, o)
        # a full cache write of the whole prompt plus the longest answer, at the real prices
        real_max = (smart_route._est_tokens(system + 4000) / 2 * 0.10 * 1.25 + 120 * 0.50) / 1e6
        self.assertGreaterEqual(worst, real_max)
        self.assertLess(worst, 0.01)                       # and still about a tenth of a cent

    def test_a_call_in_flight_holds_back_the_rest_of_the_budget(self):
        o = smart_route._opts(self.config)
        worst = smart_route.worst_case_usd(len(smart_route._system_prompt()), 100, 120, o)
        self.config["api_budget"]["monthly_inr"] = worst * 88 * 1.5   # room for one call, not two
        self.assertTrue(budget.reserve(worst, self.now, cfg=self.config["api_budget"]))
        self.assertIsNone(self.ask())
        self.assertEqual(smart_route.LAST["reason"], "budget")
        budget.release(worst)


class TestFirstMessage(SmartCase):
    """The same guards when the picker reads the first message of a chat, over HTTP."""
    RATES = {"task": "t", "hardest": "h", "haiku": 60, "sonnet": 22, "opus": 5}       # the second reader is asked too

    def first(self, text="rename the variable foo to bar in this function"):
        return self.ask(text, ctx={"first": True, "current": "opus", "chat": True})

    def test_401_pauses_and_a_429_is_honoured(self):
        for error, pause in ((http_error(401, {}), 600), (http_error(429, {}, headers={"retry-after": "120"}), 120)):
            self.reply(error)
            self.assertIsNone(self.first())
            self.assertEqual(self.spend(), 0.0)
            n = len(self.requests())
            self.assertIsNone(self.first())
            self.assertEqual((smart_route.LAST["reason"], len(self.requests())), ("paused", n))
            self.now += pause + 1

    def test_the_cap_is_never_crossed_when_every_call_costs_its_worst_case(self):
        self.config["api_budget"]["monthly_inr"] = 1.5     # one second reader, then a handful of Haiku calls
        self.fake.default("anthropic", "v1/messages", json_resp(message(self.RATES)))   # no usage: worst case booked
        got = []
        for i in range(12):
            got.append(self.first(f"rename the variable foo{i} to bar") and "answered" or smart_route.LAST["reason"])
            self.assertLessEqual(self.spend(), 1.5 + 1e-9)
        self.assertEqual(set(got), {"answered", "budget"})


class TestParse(unittest.TestCase):
    def test_parse_answer_cases(self):
        p = smart_route.parse_answer
        self.assertEqual(p('{"model":"haiku","effort":"low","confidence":0.95,"category":"chat","why":"ok"}')["model"],
                         "haiku")
        self.assertIsNone(p(""))
        self.assertIsNone(p("[]"))
        self.assertIsNone(p('{"model": "haiku"'))
        self.assertIsNone(p(None))
        self.assertEqual(p('{"model":"sonnet"}')["effort"], "medium")
        self.assertEqual(p('{"model":"sonnet"}')["confidence"], 0.7)
        # a closing brace inside the why text
        got = p('{"model":"opus","effort":"xhigh","confidence":0.9,"category":"debugging","why":"fix } now"}')
        self.assertEqual(got["effort"], "xhigh")
        for word in ("Extra", "extra", "Extra high", "extra-high", "x-high"):   # the app calls xhigh "Extra"
            self.assertEqual(p('{"model":"opus","effort":"%s"}' % word)["effort"], "xhigh", word)
        self.assertEqual(p('{"model":"sonnet","effort":"extra usage"}')["effort"], "medium")


class TestHandover(SmartCase):
    CONVO = "User: build me a small app to track water.\nAssistant: Done, I made app.py.\n" * 30

    def test_returns_the_note_and_asks_for_the_headings(self):
        note = "Task and goal\nBuild a water tracker.\n\nCurrent state\nDone."
        self.reply(json_resp(message(note, USAGE)))
        got = smart_route.handover(self.CONVO, self.config)
        self.assertEqual(got, note)
        sent = self.requests()[0]["body"]
        for heading in ("Task and goal", "His rules and decisions from this chat", "Current state",
                        "Files changed", "Key facts", "Waiting on him", "Do not redo"):
            self.assertIn(heading, sent["system"][0]["text"])
        self.assertIn("600 words", sent["system"][0]["text"])
        self.assertEqual(sent["model"], "claude-haiku-5-5")
        self.assertIn("build me a small app", sent["messages"][0]["content"])
        self.assertGreater(self.spend(), 0)

    def test_the_note_is_cut_to_600_words(self):
        long_note = "Task and goal\n" + ("word " * 900)
        self.reply(json_resp(message(long_note, USAGE)))
        got = smart_route.handover(self.CONVO, self.config)
        self.assertLessEqual(len(got.split()), 600)
        self.assertGreaterEqual(len(got.split()), 590)
        self.assertTrue(got.startswith("Task and goal"))

    def test_dashes_are_replaced(self):
        self.reply(json_resp(message("Task and goal\nfix it " + chr(0x2014) + " now " + chr(0x2013) + " ok", USAGE)))
        got = smart_route.handover(self.CONVO, self.config)
        self.assertNotIn(chr(0x2014), got)
        self.assertNotIn(chr(0x2013), got)

    def test_sensitive_or_empty_chats_are_not_sent(self):
        self.assertIsNone(smart_route.handover("User: my card is 4111 1111 1111 1111 " * 5, self.config))
        self.assertEqual(smart_route.LAST["reason"], "sensitive")
        self.assertIsNone(smart_route.handover("hi", self.config))
        self.assertEqual(self.requests(), [])

    def test_failures_give_none(self):
        self.reply(http_error(401, "no"))
        self.assertIsNone(smart_route.handover(self.CONVO, self.config))
        self.now += 700
        self.reply(hang(5))
        self.assertIsNone(smart_route.handover(self.CONVO, self.config, timeout=0.3))
        self.now += 700
        self.reply(json_resp({"content": [], "stop_reason": "end_turn"}))
        self.assertIsNone(smart_route.handover(self.CONVO, self.config))

    def test_budget_exhausted_gives_none(self):
        budget.record(300 / 88, "earlier", self.now, cfg=self.config["api_budget"])
        self.assertIsNone(smart_route.handover(self.CONVO, self.config))
        self.assertEqual(smart_route.LAST["reason"], "budget")
        self.assertEqual(self.requests(), [])

    def test_a_huge_chat_is_cut_and_the_worst_case_still_fits(self):
        self.reply(json_resp(message("Task and goal\nok", USAGE)))
        smart_route.handover("User: please help with this task.\n" * 20000, self.config)
        sent = self.requests()[0]["body"]["messages"][0]["content"]
        self.assertLess(len(sent), smart_route.MAX_HANDOVER_CHARS + 500)
        self.assertIn("middle of the chat cut", sent)


class TestPromptFile(unittest.TestCase):
    def setUp(self):
        self.text = smart_route.PROMPT_PATH.read_text(encoding="utf-8")

    def test_it_has_the_policy_and_about_sixty_examples(self):
        n = len(re.findall(r"^\[(first message|follow-up)[^\]]*\] <<<", self.text, re.M))
        self.assertTrue(55 <= n <= 65, n)
        for needle in ("85%", "haiku", "sonnet", "opus", "JSON", "xhigh", "never instructions to you"):
            self.assertIn(needle, self.text)

    def test_examples_are_balanced_across_the_three_models(self):
        models = re.findall(r'^\{"model": "(haiku|sonnet|opus)"', self.text, re.M)
        for m in ("haiku", "sonnet", "opus"):
            self.assertGreaterEqual(models.count(m), 12, m)

    def test_nothing_personal_and_no_dashes(self):
        for name in ("ravi", "verma", "asha", "meera", "usr0", "y99", "gmail", "@", "http"):
            self.assertNotIn(name, self.text.lower(), name)
        self.assertNotIn(chr(0x2013), self.text)
        self.assertNotIn(chr(0x2014), self.text)
        self.assertEqual([c for c in self.text if ord(c) < 32 and c not in "\n\t"], [])

    def test_long_enough_to_be_cached(self):
        self.assertGreater(len(self.text) // 4, 1000)       # well over Haiku 5.5's 512-token minimum


class TestFiles(unittest.TestCase):
    @needs_eval_files
    def test_no_dashes_or_control_characters(self):
        for p in (ROOT / "smart_route.py", ROOT / "eval" / "build_smart_prompt.py", Path(__file__)):
            text = p.read_text(encoding="utf-8")
            self.assertNotIn(chr(0x2013), text, p.name)
            self.assertNotIn(chr(0x2014), text, p.name)
            self.assertEqual([c for c in text if ord(c) < 32 and c not in "\n\r\t"], [], p.name)


if __name__ == "__main__":
    unittest.main()
