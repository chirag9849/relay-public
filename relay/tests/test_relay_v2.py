"""Relay v2 core rules: sensitive data never reaches a cloud model, a running game keeps the
local AI off, and the memory pack goes to each provider with the right audience.
No real network, memory files or game state: everything is injected."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import relay  # noqa: E402
from tests.fakes import FakeServer, http_error, json_resp  # noqa: E402
from tests.test_relay import KEYS, T0, FakeClock, make_config, of_type, text_of  # noqa: E402


class FakePack:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def build(self, prompt, audience="local", budget_chars=4000):
        self.calls.append((prompt, audience, budget_chars))
        if self.fail:
            raise RuntimeError("broken pack")
        return f"PACK-{audience}"


def system_of(req):
    msgs = (req.get("body") or {}).get("messages") or []
    return msgs[0]["content"] if msgs and msgs[0].get("role") == "system" else None


class V2Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = FakeServer().start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def setUp(self):
        self.srv.reset()
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-v2-")
        self.addCleanup(self.tmp.cleanup)
        self.cfg = make_config(self.srv.base)
        self.cfg["router"]["classifier"] = "rules"
        for p in self.cfg["cloud"]:
            if p["name"] == "groq":
                p["no_training"] = True
        self.usage = relay.Usage(Path(self.tmp.name) / "usage.db", clock=FakeClock(T0))
        self.start_calls = []
        self.sensitive_calls = []
        self.sensitive_result = []
        self.game = None
        self.pack = FakePack()
        self.make()

    def make(self):
        def check(text):
            self.sensitive_calls.append(text)
            return list(self.sensitive_result)
        self.relay = relay.Relay(config=self.cfg, usage=self.usage, key_lookup=lambda n: KEYS.get(n),
                                 starter=lambda: (self.start_calls.append(1), (False, "test"))[1],
                                 killer=lambda: None, memory_pack=self.pack,
                                 sensitive_check=check, game_check=lambda: self.game)

    def run_relay(self, text, **kw):
        evs = list(self.relay.run([{"role": "user", "content": text}], **kw))
        self.assertEqual(evs[-1]["type"], "done", evs)
        return evs

    def cloud_calls(self):
        return [r for r in self.srv.chat_requests() if r["route"] != "ollama"]


class TestSensitive(V2Base):
    def test_auto_sensitive_stays_local(self):
        self.sensitive_result = ["phone"]
        evs = self.run_relay("summarise my notes, call me on the number above")
        self.assertEqual(evs[0]["tier"], "local")
        self.assertIn("sensitive", evs[0]["reason"])
        self.assertIn("phone", evs[0]["reason"])
        self.assertEqual(self.cloud_calls(), [])
        self.assertEqual(text_of(evs), "local answer")

    def test_explicit_cloud_sensitive_goes_local(self):
        self.sensitive_result = ["card_number"]
        evs = self.run_relay("write a script", tier="cloud")
        self.assertEqual(evs[0]["tier"], "local")
        self.assertEqual(self.cloud_calls(), [])

    def test_sensitive_never_falls_back_to_cloud(self):
        self.sensitive_result = ["email"]
        self.srv.on("ollama", "chat", http_error(500, "boom"))
        evs = self.run_relay("rewrite this note")
        self.assertEqual(self.cloud_calls(), [])
        self.assertTrue(of_type(evs, "error"))

    def test_sensitive_with_ollama_off_does_not_use_cloud(self):
        self.sensitive_result = ["bank_account"]
        self.srv.default("ollama", "api/version", http_error(503, "down"))
        evs = self.run_relay("rewrite this")
        self.assertEqual(self.cloud_calls(), [])
        self.assertEqual(self.start_calls, [1])  # it may start the local AI instead
        self.assertTrue(of_type(evs, "error"))

    def test_sensitive_hard_task_goes_to_claude_handoff(self):
        self.sensitive_result = ["pan"]
        evs = self.run_relay("draft a legal contract for my flat")
        self.assertEqual(evs[0]["tier"], "claude")
        self.assertTrue(of_type(evs, "handoff"))
        self.assertEqual(self.cloud_calls(), [])

    def test_private_and_claude_skip_the_scan(self):
        self.run_relay("hello", private=True)
        self.run_relay("hello", tier="claude")
        self.assertEqual(self.sensitive_calls, [])

    def test_not_sensitive_routes_normally(self):
        evs = self.run_relay("write a python function for fizzbuzz")
        self.assertEqual(evs[0]["tier"], "cloud")
        self.assertTrue(self.cloud_calls())

    def test_scan_sees_system_text_too(self):
        self.run_relay("hi", system="my phone is in here")
        self.assertTrue(any("my phone is in here" in t for t in self.sensitive_calls))

    def test_broken_check_fails_closed_and_stays_local(self):
        def boom(text):
            raise RuntimeError("x")
        self.relay._sensitive_check = boom
        evs = self.run_relay("write a python function")
        self.assertEqual(evs[0]["tier"], "local")
        self.assertIn("filter error", evs[0]["reason"])
        self.assertEqual(self.cloud_calls(), [])

    def test_missing_privacy_module_fails_closed(self):
        self.relay._addons_default = True
        self.relay._sensitive_check = None
        orig = relay._optional_module
        relay._optional_module = lambda name: None
        self.addCleanup(setattr, relay, "_optional_module", orig)
        self.assertEqual(self.relay.sensitive_kinds("write a python function"), ["filter_error"])

    def real_check(self):
        self.relay._addons_default = True
        self.relay._sensitive_check = None

    def test_a_labelled_secret_in_any_wording_never_reaches_a_free_model(self):
        """privacy.py alone let these through to the free cloud (chat page, Open WebUI, `delegate`): it knows formats,
        not "a label and a secret-like value". Free answer and the offload already held them."""
        self.real_check()
        for text in ("my ATM PIN is 4821, make this sentence polite", "cvv 123 expiry 09/27, rewrite this line",
                     "password - Tiger$99, is it strong", "my login pass is Sunny#22, rewrite this line",
                     "mera password Tiger99 hai, isko translate karo", "ssn 123-45-6789, format this",
                     "seed phrase: apple river stone cloud tiger moon leaf glass road cup sun lake"):
            with self.subTest(text=text):
                self.srv.reset()
                evs = self.run_relay(text, tier="cloud")
                self.assertIn("sensitive", evs[0]["reason"])
                self.assertEqual(self.cloud_calls(), [])

    def test_a_label_in_one_message_and_its_value_in_the_next(self):
        self.real_check()
        list(self.relay.run([{"role": "user", "content": "I want to change my netbanking password"},
                             {"role": "assistant", "content": "What is it now?"},
                             {"role": "user", "content": "Sundar@123xyz"}], tier="cloud"))
        self.assertEqual(self.cloud_calls(), [])

    def test_ordinary_questions_still_go_to_the_free_cloud(self):
        self.real_check()
        for text in ("How do I hash a password in Python with bcrypt?", "Explain what an OTP is",
                     "What is the difference between a CVV and a PIN?", "What is the pin code of Bandra?",
                     "Suggest a 3 day itinerary for Goa in December under Rs 20000",
                     "Revenue grew 14% to Rs 2,300 crore and EBITDA margin was 21%. Summarise."):
            self.assertEqual(self.relay.sensitive_kinds(text), [], text)

    def test_scan_sees_assistant_text_too(self):
        msgs = [{"role": "user", "content": "what is her number"},
                {"role": "assistant", "content": "it is in your notes: ASSISTANT-SAID"},
                {"role": "user", "content": "thanks, write a python function"}]
        list(self.relay.run(msgs))
        self.assertTrue(any("ASSISTANT-SAID" in t for t in self.sensitive_calls))

    def test_privacy_disabled_in_config(self):
        self.cfg["privacy"] = {"enabled": False}
        self.sensitive_result = ["phone"]
        evs = self.run_relay("write a python function")
        self.assertEqual(evs[0]["tier"], "cloud")


class TestMemory(V2Base):
    def test_local_gets_local_pack(self):
        self.run_relay("rewrite: hello there", tier="local")
        req = self.srv.chat_requests("ollama")[-1]
        self.assertEqual(system_of(req), "PACK-local")

    def test_cloud_audience_per_provider(self):
        # gemini (may train) fails, openrouter fails, groq (no training) answers
        for name in ("gemini", "openrouter"):
            self.srv.default(name, "chat", http_error(500, "down"))
        self.run_relay("write a python function", tier="cloud")
        sys_by_route = {r["route"]: system_of(r) for r in self.cloud_calls()}
        self.assertEqual(sys_by_route["gemini"], "PACK-cloud")
        self.assertEqual(sys_by_route["openrouter"], "PACK-cloud")
        self.assertEqual(sys_by_route["groq"], "PACK-cloud_no_training")

    def test_memory_false_sends_no_pack(self):
        self.run_relay("rewrite: hello", tier="local", memory=False)
        self.assertIsNone(system_of(self.srv.chat_requests("ollama")[-1]))
        self.run_relay("write a python function", tier="cloud", memory=False)
        self.assertIsNone(system_of(self.cloud_calls()[-1]))

    def test_existing_system_message_is_kept_after_pack(self):
        self.run_relay("rewrite: hi", tier="local", system="Be brief.")
        self.assertEqual(system_of(self.srv.chat_requests("ollama")[-1]), "PACK-local\n\nBe brief.")

    def test_memory_disabled_in_config(self):
        self.cfg["memory"] = {"enabled": False}
        self.run_relay("rewrite: hi", tier="local")
        self.assertIsNone(system_of(self.srv.chat_requests("ollama")[-1]))

    def test_broken_pack_still_answers(self):
        self.pack = FakePack(fail=True)
        self.make()
        evs = self.run_relay("rewrite: hi", tier="local")
        self.assertEqual(text_of(evs), "local answer")

    def test_budget_from_config(self):
        self.cfg["memory"] = {"enabled": True, "local_budget_chars": 1234, "cloud_budget_chars": 567}
        self.run_relay("rewrite: hi", tier="local")
        self.run_relay("write a python function", tier="cloud")
        budgets = {aud: b for _, aud, b in self.pack.calls}
        self.assertEqual(budgets["local"], 1234)
        self.assertEqual(budgets["cloud"], 567)

    def test_classifier_prompt_has_no_memory(self):
        self.cfg["router"]["classifier"] = "local"
        self.srv.on("ollama", "chat", json_resp({}))  # replaced below by a real stream
        self.srv.reset()
        self.run_relay("tell me something nice about the weather today please " * 6)
        first = self.srv.chat_requests("ollama")[0]
        self.assertIsNone(system_of(first))

    def test_injected_config_never_loads_real_addons(self):
        r = relay.Relay(config=self.cfg, usage=self.usage, key_lookup=lambda n: None)
        self.assertFalse(r._addons_default)
        self.assertEqual(r.sensitive_kinds("my phone 9876543210"), [])
        self.assertIsNone(r.game_running())
        self.assertIsNone(r._pack())


class TestPreferCloud(V2Base):
    def test_auto_prefers_cloud_when_configured(self):
        self.cfg["router"]["prefer_cloud"] = True
        evs = self.run_relay("rewrite: hi there")
        self.assertEqual(evs[0]["tier"], "cloud")
        self.assertIn("private and offline", evs[0]["reason"])
        self.assertEqual(self.srv.chat_requests("ollama"), [])

    def test_offline_still_falls_back_to_local(self):
        self.cfg["router"]["prefer_cloud"] = True
        for name in ("gemini", "openrouter", "groq"):
            self.srv.default(name, "chat", http_error(500, "down"))
        evs = self.run_relay("rewrite: hi there")
        self.assertEqual(text_of(evs), "local answer")

    def test_sensitive_and_private_never_prefer_cloud(self):
        self.cfg["router"]["prefer_cloud"] = True
        self.sensitive_result = ["phone"]
        self.run_relay("rewrite my note")
        self.run_relay("hi", private=True)
        self.assertEqual(self.cloud_calls(), [])

    def test_off_by_default(self):
        evs = self.run_relay("rewrite: hi there")
        self.assertEqual(evs[0]["tier"], "local")


class TestGames(V2Base):
    def test_auto_uses_cloud_while_gaming(self):
        self.game = {"name": "FortniteClient-Win64-Shipping.exe", "since": T0}
        evs = self.run_relay("rewrite: hi there")
        routes = of_type(evs, "route")
        self.assertTrue(any("game is running" in r["reason"] for r in routes))
        self.assertIn("Fortnite", " ".join(r["reason"] for r in routes))
        self.assertEqual(self.srv.chat_requests("ollama"), [])
        self.assertEqual(self.start_calls, [])
        self.assertTrue(self.cloud_calls())

    def test_explicit_local_refused_while_gaming(self):
        self.game = {"name": "cs2.exe"}
        evs = self.run_relay("rewrite: hi", tier="local")
        self.assertEqual(self.start_calls, [])
        self.assertEqual(self.srv.chat_requests("ollama"), [])
        self.assertIn("game", of_type(evs, "error")[0]["message"])

    def test_private_refused_while_gaming_and_never_cloud(self):
        self.game = {"name": "cs2.exe"}
        evs = self.run_relay("my notes", private=True)
        self.assertEqual(self.cloud_calls(), [])
        self.assertTrue(of_type(evs, "error"))

    def test_sensitive_while_gaming_never_cloud(self):
        self.game = {"name": "cs2.exe"}
        self.sensitive_result = ["phone"]
        evs = self.run_relay("rewrite my note")
        self.assertEqual(self.cloud_calls(), [])
        self.assertTrue(of_type(evs, "error"))

    def test_no_game_local_works(self):
        evs = self.run_relay("rewrite: hi", tier="local")
        self.assertEqual(text_of(evs), "local answer")


if __name__ == "__main__":
    unittest.main()
