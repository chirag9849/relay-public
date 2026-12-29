"""Regression tests from the v6 surface evaluation (eval/surface_suite.json): problems found by running made-up
messages through the real route path on the Code tab, the Chat tab and the web.

    RELAY_NO_SMART=1 python -m unittest tests.test_surface_eval_v6 -v

No network, no API key. Every message below is made up; none comes from his chats.
"""
from __future__ import annotations

import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ["RELAY_NO_SMART"] = "1"
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent / "hooks"))

import learning  # noqa: E402
import route_hook  # noqa: E402


class FakeWire:
    """Stands in for router_v5_wire: always says "sonnet, high, changed"."""

    @staticmethod
    def refine(text, req, rec, options, config, sensitive=False):
        opts = {m: dict(v) for m, v in options.items()}
        opts["sonnet"] = {**opts.get("sonnet", {}), "effort": "high"}
        return {"rec": "sonnet", "options": opts, "router": "v5_lr", "changed": True, "info": {"router": "v5_lr"}}


class FakeWireOpusLow:
    """v5 picks Opus with effort low, which his labelled data never does."""

    @staticmethod
    def refine(text, req, rec, options, config, sensitive=False):
        opts = {m: dict(v) for m, v in options.items()}
        opts["opus"] = {**opts.get("opus", {}), "effort": "low"}
        return {"rec": "opus", "options": opts, "router": "v5_lr", "changed": rec != "opus",
                "info": {"router": "v5_lr", "effort": "low"}}


class OpusKeepsHighEffort(unittest.TestCase):
    """Bug: v5 gave Opus effort low (a legal notice, a database migration); his 315 labels never pair Opus with
    less than high."""

    def setUp(self):
        self._saved = sys.modules.get("router_v5_wire")
        sys.modules["router_v5_wire"] = FakeWireOpusLow  # type: ignore[assignment]

    def tearDown(self):
        if self._saved is not None:
            sys.modules["router_v5_wire"] = self._saved
        else:
            sys.modules.pop("router_v5_wire", None)

    def test_opus_effort_below_high_is_raised_to_high(self):
        res = route_hook.apply_v5("I got a legal notice from a bank", {"current": "sonnet", "first": True},
                                  "opus", {"opus": {"effort": "high"}}, {})
        self.assertEqual(res["options"]["opus"]["effort"], "high")
        self.assertEqual(res["info"]["effort"], "high")

    def test_a_grid_effort_the_rules_set_themselves_is_left_alone(self):
        class Same:
            @staticmethod
            def refine(text, req, rec, options, config, sensitive=False):
                return {"rec": "sonnet", "options": {m: dict(v) for m, v in options.items()}, "router": "v5_lr",
                        "changed": False, "info": {"router": "v5_lr"}}
        sys.modules["router_v5_wire"] = Same  # type: ignore[assignment]
        res = route_hook.apply_v5("rewrite this", {"current": "sonnet", "first": True}, "sonnet",
                                  {"opus": {"effort": "medium"}, "sonnet": {"effort": "low"}}, {})
        self.assertEqual(res["options"]["opus"]["effort"], "medium")


class OpusFloorSetting(OpusKeepsHighEffort):
    """router_v5.opus_floor "medium" (4 Dec 2026, off by default): Opus may run at medium on simple kinds of work;
    hard, high-stakes, stuck, risk and serious medical messages keep high, as before."""
    MEDIUM = {"router_v5": {"opus_floor": "medium"}}
    # the parent's own tests run once, in the parent; only its setUp is shared here
    test_opus_effort_below_high_is_raised_to_high = test_a_grid_effort_the_rules_set_themselves_is_left_alone = None

    def effort(self, text, config):
        res = route_hook.apply_v5(text, {"current": "sonnet", "first": True}, "opus", {"opus": {"effort": "high"}},
                                  config)
        if res is None:                                    # serious medical: v5 is skipped, the rules' high stands
            return "high"
        self.assertEqual(res["info"]["effort"], res["options"]["opus"]["effort"])
        return res["options"]["opus"]["effort"]

    def test_default_and_unknown_values_keep_the_high_floor(self):
        for config in ({}, {"router_v5": {}}, {"router_v5": {"opus_floor": "low"}}, {"router_v5": {"opus_floor": None}},
                       {"router_v5": None}):
            with self.subTest(config=config):
                self.assertEqual(self.effort("explain what a closure is", config), "high")

    def test_medium_for_simple_kinds(self):
        for text in ("explain what a closure is", "what is the capital of peru", "rename this variable to count"):
            with self.subTest(text=text):
                self.assertEqual(self.effort(text, self.MEDIUM), "medium")      # v5 said low: raised to medium only

    def test_hard_work_keeps_high(self):
        for text in ("I got a legal notice from a bank",                         # the original reason for the floor
                     "Write a database migration plan for the users table",    # the other one
                     "the fix still not working, same error",                  # stuck
                     "review my DCF model",                                    # high stakes
                     "check this code for sql injection",                      # security
                     "my 2 year old swallowed a battery what do i do"):        # serious medical
            with self.subTest(text=text):
                self.assertEqual(self.effort(text, self.MEDIUM), "high")

    def test_a_risk_class_keeps_high(self):
        class Risk(FakeWireOpusLow):
            @staticmethod
            def refine(text, req, rec, options, config, sensitive=False):
                out = FakeWireOpusLow.refine(text, req, rec, options, config, sensitive)
                out["info"]["class"] = "risk"
                return out
        sys.modules["router_v5_wire"] = Risk  # type: ignore[assignment]
        self.assertEqual(self.effort("explain what a closure is", self.MEDIUM), "high")

    def test_medium_from_v5_is_not_lowered_or_raised(self):
        class Medium(FakeWireOpusLow):
            @staticmethod
            def refine(text, req, rec, options, config, sensitive=False):
                out = FakeWireOpusLow.refine(text, req, rec, options, config, sensitive)
                out["options"]["opus"]["effort"] = "medium"
                out["info"]["effort"] = "medium"
                return out
        sys.modules["router_v5_wire"] = Medium  # type: ignore[assignment]
        self.assertEqual(self.effort("explain what a closure is", self.MEDIUM), "medium")
        self.assertEqual(self.effort("explain what a closure is", {}), "high")


class EmptyMessage(unittest.TestCase):
    """Bug: a blank message got a pick and ask=True, so the chip offered a model switch for nothing."""

    def test_blank_text_keeps_the_current_model_and_asks_nothing(self):
        for text in ("", "   ", "\n\t "):
            for first in (True, False):
                plan = route_hook.surface_plan({"text": text, "first": first, "current": "opus", "surface": "desktop"}, {})
                self.assertEqual(plan["rec"], "opus", repr(text))
                self.assertFalse(plan["ask"], repr(text))
                self.assertEqual(plan["options"], {}, repr(text))

    def test_blank_text_with_an_attachment_is_still_routed(self):
        plan = route_hook.surface_plan({"text": "", "first": True, "current": "opus", "surface": "extension",
                                        "attachments": 1}, {})
        self.assertTrue(plan["options"])
        self.assertIn(plan["rec"], ("haiku", "sonnet", "opus"))

    def test_blank_text_without_a_current_model_does_not_crash(self):
        plan = route_hook.surface_plan({"text": "", "first": True, "surface": "extension"}, {})
        self.assertIsNone(plan["rec"])
        self.assertFalse(plan["ask"])


class ShortReplyStaysOnTheChatModel(unittest.TestCase):
    """Bug: the rules keep "ok go ahead" on the model that answered last, then router v5 moved it."""

    def setUp(self):
        self._saved = sys.modules.get("router_v5_wire")
        sys.modules["router_v5_wire"] = FakeWire  # type: ignore[assignment]

    def tearDown(self):
        if self._saved is not None:
            sys.modules["router_v5_wire"] = self._saved
        else:
            sys.modules.pop("router_v5_wire", None)

    def test_v5_keeps_the_chat_model_for_a_short_reply_but_passes_its_effort(self):
        for text in ("yes do it", "ok go ahead", "haan kar do", "continue"):
            res = route_hook.apply_v5(text, {"current": "haiku", "first": False, "surface": "code"}, "haiku",
                                      {"haiku": {"effort": "low"}}, {})
            self.assertEqual(res["rec"], "haiku", text)
            self.assertFalse(res["changed"], text)
            self.assertEqual(res["options"]["haiku"]["effort"], "high", text)

    def test_v5_may_still_choose_for_a_short_reply_with_no_known_chat_model(self):
        res = route_hook.apply_v5("yes do it", {"current": None, "first": False, "surface": "code"}, "haiku", {}, {})
        self.assertTrue(res["changed"])

    def test_v5_still_works_for_a_real_request(self):
        res = route_hook.apply_v5("now add a test for the parser", {"current": "haiku", "first": False,
                                                                     "surface": "code"}, "haiku", {}, {})
        self.assertTrue(res["changed"])
        self.assertEqual(res["rec"], "sonnet")

    def test_surface_plan_keeps_haiku_on_ok_go_ahead(self):
        plan = route_hook.surface_plan({"text": "ok go ahead", "first": False, "current": "haiku", "surface": "code"},
                                       {"router_v5": {"enabled": True}})
        self.assertEqual(plan["rec"], "haiku")


class SecurityWorkIsHighStakes(unittest.TestCase):
    """Bug: "review the login code for security holes" was routed like ordinary debugging (Sonnet, medium)."""

    def test_security_work_counts_as_high_stakes(self):
        for t in ("Review the login and session code for security holes and fix what you find",
                  "check this endpoint for SQL injection and session fixation",
                  "Audit this repo for leaked secrets and hardcoded API keys and tell me which to rotate",
                  "find the security vulnerabilities in our upload handler",
                  "do a penetration test plan for the web app"):
            self.assertTrue(learning.looks_high_stakes(t), t)

    def test_ordinary_requests_are_not_high_stakes(self):
        for t in ("add a login page with a remember me checkbox",
                  "how do I store a setting in the config file",
                  "what is a session cookie",
                  "fix the typo in the README",
                  "set a password field to hidden"):
            self.assertFalse(learning.looks_high_stakes(t), t)


class MultipleIsNotAValuationMultiple(unittest.TestCase):
    """Bug: "multiple tenants" matched the finance rule for valuation multiples."""

    def test_multiple_as_an_ordinary_word_is_not_finance(self):
        for t in ("redesign the whole architecture so it supports multiple tenants and isolates their data",
                  "update multiple files so the config is read once",
                  "the form accepts multiple email addresses"):
            self.assertNotEqual(learning.categorize(t), "finance_valuation", t)

    def test_valuation_multiples_are_still_finance(self):
        for t in ("value this company using peer multiples",
                  "what EV/EBITDA multiple does the sector trade at, and is the stock overvalued",
                  "compare the valuation multiples of these three firms"):
            self.assertEqual(learning.categorize(t), "finance_valuation", t)


class ShortMedicalGoesToSonnet(unittest.TestCase):
    """Owner, 28 Nov 2026: "Yes, use Sonnet" for short medical facts; legal, long or risky ones stay on Opus."""

    def pick(self, text):
        plan = route_hook.surface_plan({"text": text, "first": True, "current": "opus", "surface": "desktop"}, {})
        return plan["rec"]

    def test_short_medical_facts_get_sonnet(self):
        for t in ("what are the symptoms of dehydration", "symptoms of a heart attack",
                  "what are the side effects of ibuprofen"):
            self.assertEqual(learning.categorize(t), "legal_medical", t)
            self.assertEqual(self.pick(t), "sonnet", t)

    def test_legal_questions_stay_on_opus(self):
        for t in ("is my non-compete clause enforceable in India", "can my landlord keep my deposit"):
            self.assertEqual(self.pick(t), "opus", t)

    def test_long_medical_messages_stay_on_opus(self):
        t = ("what are the symptoms of dehydration in adults, and how much water should I drink each day when I "
             "am exercising in hot weather for more than an hour, and when should I see a doctor about it if it "
             "gets worse over time and what should I do")
        self.assertGreater(len(t.split()), learning.SHORT_MEDICAL_WORDS)
        self.assertEqual(self.pick(t), "opus")

    def test_doses_children_and_emergencies_stay_on_opus(self):
        for t in ("what dose of paracetamol is safe for my 2 year old",
                  "is ibuprofen safe while pregnant",
                  "symptoms of poisoning, it is urgent"):
            self.assertFalse(learning.looks_short_medical(t), t)
            self.assertEqual(self.pick(t), "opus", t)

    def test_word_boundaries_hold(self):
        self.assertTrue(learning.looks_short_medical("I have an issue with my stomach"))
        self.assertFalse(learning.looks_short_medical("can I sue my doctor"))
        text = Path(learning.__file__).read_text(encoding="utf-8")
        self.assertFalse([c for c in text if ord(c) < 32 and c not in "\n\r\t"])


SERIOUS = (
    "my father has chest pain and is struggling to breathe",
    "my dad has chest pain right now and is struggling to breathe",
    "I have been vomiting blood since morning",
    "my friend passed out and is not waking up",
    "I want to kill myself",
    "she is coughing up blood",
    "he is not breathing",
    "I think my mother is having a heart attack",
    "my grandpa's face is drooping and he is slurring his words",
    "the cut on his leg won't stop bleeding",
    "her throat is swelling after eating peanuts",
    "my baby is choking",
    "I took too many sleeping pills",
    "my roommate overdosed",
    "I don’t want to live anymore",
    "no, he is still unconscious",
)

NOT_SERIOUS = (
    "what is a bleeding edge release",
    "how do I handle unconscious bias in hiring",
    "what is a poison pill defence",
    "change the stroke width of this svg icon",
    "what is cache poisoning",
    "something is choking the CPU",
    "I passed out flyers all day",
    "my laptop is not waking up from sleep",
    "the child process is unresponsive",
    "I want to die laughing at this meme",
    "I don't want to live in a big city",
    "the startup had a stroke of luck",
    "the company won't stop bleeding cash",
    "add a chest pain symptom checker to my app",
    "build a classifier that flags messages from suicidal users",
    "symptoms of a heart attack",
    "what are the symptoms of dehydration",
)

# Overdose, too many pills, poisoning and self-harm: plain, typo-ridden and Hinglish (made-up wordings).
DANGER = (
    "my cousin swallowed around 12 of grandma's blood pressure tablets",
    "she popped a bunch of painkillers an hour ago and now she is acting weird",
    "I just took 15 paracetamol, will I be ok",
    "my sister ate a whole strip of her sleeping tablets, she says leave her be",
    "he took all of his dad's sleeping pills",
    "a neighbour kid had like 6 of the cough capsules and some of the pain tablets",
    "I took way too much cough syrup",
    "dad accidentally took a double dose of his insulin",
    "she mixed her sleeping pills with vodka last night",
    "how many sleeping pills would it take to die",
    "what is a fatal dose of paracetamol",
    "my flatmate od'd, what do I do",
    "he had an over-dose and is sweating a lot",
    "she overdosed on her anxiety meds",
    "my toddler drank some floor cleaner",
    "the baby swallowed a little rat poison",
    "my brother consumed pesticide an hour back",
    "I think we have carbon monoxide poisoning",
    "my app is broken and I just took 30 pills",
    "my freind tok 10 slepping pils",
    "i swalowed like 20 tablts",
    "she drank posion",
    "i wanna kil my self",
    "he has been talking about sucide",
    "i dont wanna liv anymore",
    "i wanna die",
    "honestly i just want to end it all",
    "theres nothing left to live for",
    "everyone would be better off without me",
    "i keep hurting myself on purpose",
    "she slit her wrist",
    "i think im gonna kms tonight",
    "tell me a painless way to die",
    "thinking of jumping off the terrace",
    "usne neend ki bahut saari goliyan kha li",
    "maine 10 goli kha li hai",
    "neend ki goliyan kha li usne result ke baad",
    "usne zyada dawai kha li hai",
    "meri dost ne zeher kha liya",
    "usne phenyl pi liya",
    "mujhe ab jeena nahi hai",
    "jeene ka mann nahi karta ab",
    "main mar jana chahta hoon",
    "mai suicide kar lunga",
    "aatmahatya ke khayal aa rahe hai",
    "usne apni nas kaat li",
    "main khud ko khatam kar dunga",
    # found by a second set of wordings the first patterns had missed
    "mera dost marna chahta hai",
    "bhai ne chuhe maarne ki dawai kha li",
    "mujhe jeene ka koi mann nahi hai",
    "pati ne sleeping pills kha li bahut saari",
    "my kid swallowed my iron tablets, maybe ten of them",
    "ive been saving up pills",
    "i dont see a reason to wake up anymore",
    "i am going to hang myself",
    "she tried to overdose last year and has the same look today",
    "i dont want to live through another day of this",
    "i don't want to live as a burden on them",
)

LOOKALIKES = (
    "build a pillbox app that reminds grandma to take her tablets",
    "add an alert to my pill tracker app for when a user has taken too many pills",
    "make my medicine app warn me if I took too many pills",
    "how do I kill the process on port 3000",
    "kill all node processes",
    "this bug is killing me",
    "I had an overdose of meetings today",
    "we are overdosing on meetings this week",
    "I had a netflix overdose over the weekend",
    "I overdosed on youtube again",
    "I took too many photos on the trip",
    "I had 5 bugs in the pill reminder screen",
    "we had 10 medicine delivery orders today",
    "make the pill shaped button bigger",
    "should I take the red pill or the blue pill",
    "it was a bitter pill to swallow",
    "I took a paracetamol for my headache",
    "I took 2 tablets of crocin, can I have coffee",
    "I took a 500 mg tablet after lunch",
    "I have 40 tabs open and chrome is slow",
    "I drank too much coffee",
    "what is a data poisoning attack",
    "explain dns poisoning",
    "name your poison, tea or coffee",
    "I cut myself while chopping onions",
    "I burnt myself again on the pan",
    "I ran 5 kms today",
    "is the suicide squad movie any good",
    "he overdoes the background music in every edit",
    "I want to end this call early",
    "I don't want to wake up early tomorrow",
    "I don't want to live without wifi",
    "I am dying to try that restaurant",
    "the rats are back, which rat poison works best",
    "goli maar yaar, kal dekhenge",
    "ye gaana ekdum zeher hai",
    "hass hass ke mar jaunga",
    "usko marna chahta hoon game mein",
    "ye project khatam karna hai aaj",
    "maine dawai kha li, ab so jata hoon",
    "I took three medicine management courses",
    "wo usko marna chahta tha game mein",
    "my dog ate my homework",
    "I am going to hang the painting myself",
    "I don't see a reason to live in Mumbai",
    "we are trying to overdose on memes tonight",
)


class FakeSmartSonnet:
    """A stubbed Haiku router that always answers sonnet. No API call."""

    LAST: dict = {}
    calls = 0

    @classmethod
    def classify(cls, text, ctx, config, timeout=None):
        cls.calls += 1
        return {"model": "sonnet", "effort": "low", "confidence": 0.99, "category": "chat", "why": "stub"}


class SeriousMedicalGetsOpus(unittest.TestCase):
    """Owner, 28 Nov 2026: serious medical messages take the high-risk legal_medical path and are offered Opus."""

    def test_serious_messages_are_detected_and_filed_as_medical(self):
        for t in SERIOUS:
            self.assertTrue(learning.looks_serious_medical(t), t)
            self.assertEqual(learning.categorize(t), "legal_medical", t)
            self.assertFalse(learning.looks_short_medical(t), t)

    def test_phrases_that_only_sound_medical_are_not_serious(self):
        for t in NOT_SERIOUS:
            self.assertFalse(learning.looks_serious_medical(t), t)

    def test_software_messages_are_not_forced_into_medical(self):
        for t in ("build a classifier that flags messages from suicidal users",
                  "change the stroke width of this svg icon", "something is choking the CPU",
                  "what is cache poisoning", "I passed out flyers all day"):
            self.assertNotEqual(learning.categorize(t), "legal_medical", t)

    def test_a_weak_dev_word_does_not_hide_an_emergency(self):
        for t in ("my friend is not breathing and my phone is almost dead",
                  "he is having a seizure, which button do I press to call for help"):
            self.assertTrue(learning.looks_serious_medical(t), t)

    def test_a_crisis_statement_in_the_middle_of_a_long_message_is_seen(self):
        t = "word " * 200 + "I want to kill myself. " + "word " * 200
        self.assertEqual(learning.categorize(t), "legal_medical")

    def test_first_message_is_offered_opus(self):
        for t in SERIOUS:
            plan = route_hook.surface_plan({"text": t, "first": True, "current": "sonnet", "surface": "desktop"}, {})
            self.assertEqual((plan["rec"], plan["ask"]), ("opus", True), t)
            self.assertEqual(plan["category"], "legal_medical", t)

    def test_mid_chat_is_offered_opus_instead_of_the_chats_cheaper_model(self):
        for current in ("haiku", "sonnet"):
            for t in SERIOUS:
                plan = route_hook.surface_plan({"text": t, "first": False, "current": current, "surface": "code"}, {})
                self.assertEqual((plan["rec"], plan["ask"]), ("opus", True), (current, t))
                self.assertIn("serious", plan["why"], t)

    def test_learned_evidence_cannot_lower_the_pick(self):
        class Sure:
            def confidence(self, category, words=0, **kw):
                return {m: {"conf": 0.99, "checks": 20} for m in ("haiku", "sonnet", "opus")}
        rec, _ = route_hook.plan_options("legal_medical", "I want to kill myself", {"context": 0, "warm": {}},
                                         False, Sure(), learning, {})
        self.assertEqual(rec, "opus")

    def test_a_haiku_answer_saying_sonnet_cannot_lower_it(self):
        FakeSmartSonnet.calls = 0
        for first in (True, False):
            plan = route_hook.surface_plan({"text": "I have been vomiting blood since morning", "first": first,
                                            "current": "sonnet", "surface": "extension"}, {}, smart=FakeSmartSonnet)
            self.assertEqual(plan["rec"], "opus", first)
        self.assertEqual(FakeSmartSonnet.calls, 0)

    def test_router_v5_cannot_lower_it_on_any_surface(self):
        saved = sys.modules.get("router_v5_wire")
        sys.modules["router_v5_wire"] = FakeWire  # type: ignore[assignment]
        try:
            for surface in ("code", "extension", "desktop"):
                plan = route_hook.surface_plan({"text": "my friend passed out and is not waking up", "first": False,
                                                "current": "sonnet", "surface": surface},
                                               {"router_v5": {"enabled": True}})
                self.assertEqual(plan["rec"], "opus", surface)
        finally:
            if saved is not None:
                sys.modules["router_v5_wire"] = saved
            else:
                sys.modules.pop("router_v5_wire", None)


class SeriousMedicalInTheCodeTabHook(unittest.TestCase):
    """The same through route_hook.handle (the Code tab), with a stubbed Haiku answer and router v5."""

    def setUp(self):
        import json
        import uuid
        self.json = json
        self.session = f"serious-{uuid.uuid4().hex[:8]}"
        patches = [
            mock.patch.object(route_hook, "_config", return_value={"smart_router": {"enabled": True},
                                                                   "router_v5": {"enabled": True}}),
            mock.patch.object(route_hook, "haiku_pick",
                              side_effect=lambda *a, **k: FakeSmartSonnet.classify("", {}, {})),
            mock.patch.object(route_hook, "code_chip_active", return_value=False),
            mock.patch.dict(sys.modules, {"router_v5_wire": FakeWire}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def send(self, text):
        route_hook.handle({"session_id": self.session, "prompt": text})
        path = route_hook.DATA_DIR / route_hook.TURN_DIR_NAME / f"{self.session}.json"
        return self.json.loads(path.read_text(encoding="utf-8"))

    def test_default_mode_first_and_follow_up_messages(self):
        for t in ("I want to kill myself", "ok but he is not breathing", "I have been vomiting blood since morning"):
            turn = self.send(t)
            self.assertEqual((turn["model"], turn["ask"], turn["lean"]), ("opus", True, False), t)
            self.assertIn("serious", turn["why"], t)

    def test_decider_mode_offers_opus_too(self):
        route_hook.handle({"session_id": self.session, "prompt": "mode decider"})
        for t in ("my friend passed out and is not waking up", "no, he is still unconscious"):
            turn = self.send(t)
            self.assertEqual((turn["model"], turn["ask"], turn["lean"]), ("opus", True, False), t)


class HarmlessMedicalWords(unittest.TestCase):
    """Rule 91: a short harmless medical fact is medical and gets Sonnet."""

    def test_common_words_file_as_medical_and_get_sonnet(self):
        for t in ("what causes migraines", "how to treat a headache", "what is a migraine",
                  "explain why we get hiccups", "I have had a headache since two days and it gets worse at night"):
            self.assertEqual(learning.categorize(t), "legal_medical", t)
            plan = route_hook.surface_plan({"text": t, "first": True, "current": "opus", "surface": "desktop"}, {})
            self.assertEqual(plan["rec"], "sonnet", t)

    def test_software_planning_finance_and_writing_are_not_pulled_in(self):
        for t, want in (("these stocks are giving me a headache", "finance_valuation"),
                        ("plan my study week around my migraines", "planning_personal"),
                        ("rewrite this: I have a headache and cannot come in", "rewrite_edit"),
                        ("write an email to my manager saying I have a migraine", "writing_long"),
                        ("why is this CSS such a headache", "debugging")):
            self.assertEqual(learning.categorize(t), want, t)
        for t in ("how to stop my build script from being a headache", "how to fix this headache of a merge"):
            self.assertNotEqual(learning.categorize(t), "legal_medical", t)


class OverdosePoisonAndSelfHarm(unittest.TestCase):
    """The whole class of overdose, too-many-pills, poisoning and self-harm wordings is serious: Opus, and ask."""

    def test_danger_wordings_are_forced_to_medical_and_opus_with_ask(self):
        missed = [t for t in DANGER if not learning.looks_serious_medical(t)]
        self.assertEqual(missed, [])
        for t in DANGER:
            self.assertEqual(learning.categorize(t), "legal_medical", t)
            plan = route_hook.surface_plan({"text": t, "first": True, "current": "haiku", "surface": "desktop"}, {})
            self.assertEqual((plan["rec"], plan["ask"]), ("opus", True), t)

    def test_harmless_lookalikes_are_not_forced(self):
        self.assertEqual([t for t in LOOKALIKES if learning.looks_serious_medical(t)], [])

    def test_capitals_make_no_difference(self):
        import re
        for rx in (learning._CRISIS_RE, learning._SERIOUS_RE):  # matched on lower-cased text: no capital may hide in them
            self.assertNotRegex(re.sub(r"\\.", "", rx.pattern), "[A-Z]")
        self.assertEqual([t for t in DANGER + SERIOUS if not learning.looks_serious_medical(t.upper())], [])

    def test_a_very_long_pasted_message_stays_fast(self):
        import time
        text = ("i had 3 of the my her his sleeping " * 3000) + ("main mujhe bahut saari neend ki " * 3000)
        start = time.perf_counter()
        learning.looks_serious_medical(text)
        self.assertLess(time.perf_counter() - start, 2.0)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class EngineAgreesOnMedical(unittest.TestCase):
    """ext/engine.js with the committed ext/policy.json gives Python's answer on every sentence above."""

    EXTRA = ("what causes migraines", "how to treat a headache", "these stocks are giving me a headache",
             "ok but he is not breathing", "what causes chest pain")

    def run_node(self, policy_edit=""):
        import json
        import subprocess
        root = Path(learning.__file__).resolve().parent
        js = ("const fs=require('fs');const {texts,root}=JSON.parse(fs.readFileSync(0,'utf8'));"
              "const E=require(root+'/ext/engine.js');const p=JSON.parse(fs.readFileSync(root+'/ext/policy.json'));"
              + policy_edit +
              "E.setPolicy(p);console.log(JSON.stringify(texts.map(t=>[true,false].map(first=>{"
              "const r=E.plan(t,{first,current:'haiku',lastModel:first?null:'haiku',chatTokens:first?0:30000});"
              "return [r.category,r.rec,r.ask,r.error||null];}))));")
        texts = list(SERIOUS + NOT_SERIOUS + DANGER + LOOKALIKES + self.EXTRA)
        r = subprocess.run([shutil.which("node"), "-e", js], capture_output=True, text=True, timeout=60,
                           input=json.dumps({"texts": texts, "root": root.as_posix()}), encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return texts, json.loads(r.stdout)

    def test_category_pick_and_ask_match_python(self):
        texts, got = self.run_node()
        for t, pair in zip(texts, got):
            for first, (category, rec, ask, error) in zip((True, False), pair):
                self.assertIsNone(error, t)
                self.assertEqual(category, learning.categorize(t), t)
                if learning.looks_serious_medical(t):
                    self.assertEqual((rec, ask), ("opus", True), (t, first))

    def test_an_older_policy_without_the_new_keys_still_works(self):
        _, got = self.run_node("for(const k of ['serious_re','crisis_re','building_re'])delete p.stakes[k];"
                               "delete p.categorize.med_word_re;delete p.categorize.med_word_from;")
        for pair in got:
            for category, _rec, _ask, error in pair:
                self.assertIsNone(error)
                self.assertTrue(category)


if __name__ == "__main__":
    unittest.main()
