"""Tests for router_v5_wire.py with fakes only: no network, no paid API, no server, no live database, fake clock.

    python -m unittest tests.test_router_v5_wire -v
"""
from __future__ import annotations

import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import router_v5 as R5  # noqa: E402
import router_v5_wire as W  # noqa: E402
from tests import needs_eval  # noqa: E402

TEXT = "now also make the report table sort by date and keep the totals row at the bottom"
OPTIONS = {"haiku": {"conf": 0.6, "effort": "low"}, "sonnet": {"conf": 0.7, "effort": "medium"},
           "opus": {"conf": 0.5, "effort": "high"}}
CFG = {"router_v5": {"enabled": True, "code_followups": "rag", "risk": "balanced", "followup_floor_tokens": 60000}}
FOLLOW = {"first": False, "current": "sonnet", "chat_tokens": 1000, "attachments": 0, "surface": "code"}
OPENER = {"first": True, "current": None, "chat_tokens": 0, "attachments": 0, "surface": "code"}


def rag_ok(model="haiku", effort="low"):
    calls = []

    def fn(text, ctx, config):
        calls.append(ctx)
        return {"model": model, "effort": effort, "confidence": 0.9}, None
    fn.calls = calls
    return fn


def rag_fail(text, ctx, config):
    return None, "timeout"


class NoNet:
    def setUp(self):
        self._s = socket.socket
        socket.socket = lambda *a, **k: (_ for _ in ()).throw(AssertionError("network used"))

    def tearDown(self):
        socket.socket = self._s


class Wire(NoNet, unittest.TestCase):
    @needs_eval
    def test_followup_uses_rag(self):
        fn = rag_ok("haiku", "low")
        r = W.refine(TEXT, FOLLOW, "sonnet", OPTIONS, CFG, rag_fn=fn)
        self.assertEqual(len(fn.calls), 1)
        self.assertEqual(r["router"], "v5_rag")
        self.assertEqual(r["info"]["model_from"], "v5")
        self.assertEqual(r["rec"], r["info"]["v5_model"])
        self.assertEqual(r["info"]["rec"], r["rec"])       # the final pick is logged, for the live accuracy count
        r = W.refine("thanks a lot!", FOLLOW, "opus", OPTIONS, CFG, rag_fn=rag_ok())
        self.assertEqual((r["info"]["rec"], r["rec"]), ("haiku", "haiku"))

    @needs_eval
    def test_opener_keeps_rules_model_with_v5_effort(self):
        fn = rag_ok()
        r = W.refine(TEXT, OPENER, "opus", OPTIONS, CFG, rag_fn=fn)
        self.assertEqual(fn.calls, [])                     # no paid call for an opener
        self.assertEqual((r["rec"], r["router"], r["changed"]), ("opus", "v5_lr", False))
        self.assertEqual(r["options"]["opus"]["effort"], R5.pick(TEXT, {"first": True, "force_model": "opus"})["effort"])
        self.assertEqual(r["options"]["opus"]["conf"], 0.5)   # rules confidence untouched
        # a follow-up on another surface behaves the same
        r2 = W.refine(TEXT, {**FOLLOW, "surface": "extension"}, "sonnet", OPTIONS, CFG, rag_fn=fn)
        self.assertEqual((r2["rec"], fn.calls), ("sonnet", []))

    def test_followup_confidence_is_good_enough_not_exactly_right(self):
        # 28 Nov: Opus showed 58% (the chance it is exactly right) while "right or stronger" was 100%
        fake = {"model": "opus", "effort": "high", "conf": 0.578, "enough_conf": 1.0, "mode": "rag"}
        with mock.patch.object(R5, "pick", return_value=fake):
            r = W.refine(TEXT, FOLLOW, "opus", OPTIONS, CFG, rag_fn=rag_ok("opus", "high"))
        self.assertEqual(r["options"]["opus"]["conf"], 0.98)        # capped: never shown as certain
        with mock.patch.object(R5, "pick", return_value={**fake, "enough_conf": 0.91}):
            r = W.refine(TEXT, FOLLOW, "opus", OPTIONS, CFG, rag_fn=rag_ok("opus", "high"))
        self.assertEqual(r["options"]["opus"]["conf"], 0.91)

    @needs_eval
    def test_escalation_when_not_enough_conf(self):
        fn = rag_ok("haiku", "low")
        real = R5.pick

        def fake(text, ctx=None):
            out = real(text, ctx)
            if not (ctx or {}).get("force_model"):
                out = {**out, "model": "haiku", "enough_conf": 0.5}
            return out
        with mock.patch.object(R5, "pick", side_effect=fake):
            r = W.refine(TEXT, FOLLOW, "opus", OPTIONS, CFG, rag_fn=fn)
        self.assertEqual(r["rec"], "opus")
        self.assertTrue(r["info"]["escalated"])
        # sure enough: the weaker pick stands
        with mock.patch.object(R5, "pick", return_value={"model": "haiku", "effort": "low", "conf": 0.9,
                                                          "enough_conf": 0.97, "mode": "rag"}):
            r = W.refine(TEXT, FOLLOW, "opus", OPTIONS, CFG, rag_fn=fn)
        self.assertEqual(r["rec"], "haiku")

    def test_followup_in_a_big_code_chat_never_picks_haiku(self):
        # "does it work now?" in the middle of a long job reads as small talk on its own (28 Nov: 8 of 10 wrong picks)
        sure = {"model": "haiku", "effort": "low", "conf": 0.9, "enough_conf": 0.97, "mode": "rag"}
        big = {**FOLLOW, "chat_tokens": 150_000}
        def fake(text, ctx=None):
            return {**sure, "model": (ctx or {}).get("force_model") or "haiku"}
        with mock.patch.object(R5, "pick", side_effect=fake):
            r = W.refine("does it work now?", big, "opus", OPTIONS, CFG, rag_fn=rag_ok())
            self.assertEqual(r["rec"], "sonnet")
            self.assertTrue(r["info"]["escalated"])
            self.assertTrue(r["info"]["floored"])
            # a small chat keeps the Haiku pick, and the extension is untouched
            self.assertEqual(W.refine("does it work now?", FOLLOW, "opus", OPTIONS, CFG, rag_fn=rag_ok())["rec"], "haiku")
            off = {"router_v5": {**CFG["router_v5"], "followup_floor_tokens": 0}}
            self.assertEqual(W.refine("does it work now?", big, "opus", OPTIONS, off, rag_fn=rag_ok())["rec"], "haiku")

    @needs_eval
    def test_api_failure_falls_back_to_lr_then_rules(self):
        r = W.refine(TEXT, FOLLOW, "sonnet", OPTIONS, CFG, rag_fn=rag_fail)
        self.assertEqual((r["router"], r["info"]["reason"]), ("v5_lr", "timeout"))
        def boom(*a):
            raise RuntimeError("x")
        r = W.refine(TEXT, FOLLOW, "sonnet", OPTIONS, CFG, rag_fn=boom)   # never raises
        self.assertEqual((r["router"], r["rec"], r["options"]), ("rules", "sonnet", OPTIONS))

    def test_without_weights_everything_but_their_effort_still_counts(self):
        """The public copy has no weights. It lost the named model, the class rules and the Code tab's paid reading with them
        (29 Dec 2026)."""
        def chat(model):
            return lambda *a: ({"model": model, "conf": {"haiku": 0.2, "sonnet": 0.5, "opus": 0.95}, "stage": 1}, None)
        cfg = {"router_v5": {**CFG["router_v5"], "code_followups": "chat"}}
        web = {**OPENER, "surface": "extension"}
        with mock.patch.object(R5, "load_weights", return_value=None):
            r = W.refine(TEXT, FOLLOW, "sonnet", OPTIONS, CFG, rag_fn=rag_fail)
            self.assertEqual((r["rec"], r["options"]), ("sonnet", OPTIONS))
            self.assertEqual(W.refine("use opus: name three books", web, "sonnet", OPTIONS, CFG)["rec"], "opus")
            r = W.refine(TEXT, FOLLOW, "sonnet", OPTIONS, cfg, chat_fn=chat("opus"))
            self.assertEqual((r["rec"], r["options"]["opus"]), ("opus", {"conf": 0.95, "effort": "high"}))
            r = W.refine(TEXT, {**FOLLOW, "chat_tokens": 90000}, "haiku", OPTIONS, CFG, rag_fn=rag_fail)
            self.assertEqual(r["rec"], "sonnet")        # a long chat never drops to Haiku

    def test_disabled_gives_old_output(self):
        fn = rag_ok()
        off = {"router_v5": {"enabled": False}}
        r = W.refine(TEXT, FOLLOW, "sonnet", OPTIONS, off, rag_fn=fn)
        self.assertEqual((r["rec"], r["options"], r["router"], r["changed"]), ("sonnet", OPTIONS, "rules", False))
        self.assertEqual(fn.calls, [])
        sys.path.insert(0, str(HERE.parent / "hooks"))
        import route_hook
        self.assertIsNone(route_hook.apply_v5(TEXT, FOLLOW, "sonnet", OPTIONS, off))

    @needs_eval
    def test_spend_cap_reached_uses_lr(self):
        """The real rag_call path with a fake key, fake opener and a fake budget that refuses: no HTTP call."""
        import smart_route as sr
        opener = mock.Mock(side_effect=AssertionError("must not be called"))
        cfg = {**CFG, "smart_router": {"enabled": True}, "api_budget": {"monthly_inr": 300}}
        with mock.patch.dict(os.environ, {"RELAY_NO_SMART": "0"}), \
                mock.patch.object(sr, "_key", return_value="fake-key"), \
                mock.patch.object(sr, "_paused", return_value=False), \
                mock.patch.object(sr.budget, "reserve", return_value=False) as res, \
                mock.patch.object(sr, "_sensitive", return_value=False):
            ans, reason = W.rag_call(TEXT, {"first": False, "current": "sonnet"}, cfg, 4.0, opener=opener)
            self.assertEqual((ans, reason), (None, "budget"))
            self.assertTrue(res.called)
            fn = lambda t, c, cf: W.rag_call(t, c, cf, 4.0, opener=opener)  # noqa: E731
            r = W.refine(TEXT, FOLLOW, "sonnet", OPTIONS, cfg, rag_fn=fn)
        self.assertEqual((r["router"], r["info"]["reason"]), ("v5_lr", "budget"))
        opener.assert_not_called()

    @needs_eval
    def test_log_row_has_no_text(self):
        with tempfile.TemporaryDirectory() as d:
            r = W.refine(TEXT, FOLLOW, "sonnet", OPTIONS, CFG, rag_fn=rag_fail)
            W.log_route(7, "code", False, r["info"], d)
            body = (Path(d) / "v5_routes.jsonl").read_text(encoding="utf-8")
        self.assertIn("v5_lr", body)
        self.assertNotIn("report table", body)

    @needs_eval
    def test_retrieval_shots(self):
        shots = W.similar(TEXT, False, 8)
        self.assertEqual(len(shots), 8)
        self.assertTrue(all(s.startswith('- "') and "->" in s for s in shots))


# Message classes (28 Nov stress test): risk floors Opus high, light drops to Haiku low, a bare go-ahead keeps
# the chat's model. Every message here is a made-up paraphrase.
CHAT_FOLLOW = {"first": False, "current": "opus", "chat_tokens": 40_000, "attachments": 0, "surface": "extension"}

RISK = [
    "two shoppers who check out at the same moment get their carts bleeding between accounts, trace it in the session code",
    "after signing in, some users can see another user's orders. find the cause",
    "small things for the planner: 1. rename the Home tab. 2. now and then the sync runs twice and a few of my "
    "saved notes vanish, no idea how to reproduce it. 3. make the font a bit bigger",
    "once in a while the checkout charges a customer twice when they double tap the button",
    "randomly the app wipes the saved entries after a restart",
    "again?!! same stack trace as before: KeyError in the exporter",
    "no, that's wrong. my number is far bigger than yours. recheck it properly please",
    "great job. the entire site is now just a blank screen. carry on.",
    "so should we accept the offer or not",
    "ok read it. should i just sign this or walk away?",
    # review findings 2, 4 and 6 (widened patterns)
    "my dad just took like 10 sleeping pills what do i do",
    "this is wrong, recalculate the EMI",
    "it's wrong, check again",
    "wrong answer, think again",
    "galat hai, dobara check karo",
    "users sometimes get double charged at checkout",
    "once in a while a customer gets charged 2 times for one order",
    "kabhi kabhi payments disappear from the history page",
    "users randomly lose their progress after an update",
    "I can see another user's orders when I log in",
    "user A sees user B's data after switching accounts",
]
NOT_RISK = [
    "fix the memory leak in the image cache between test runs",
    "how should i sign off my email to the professor",
    "should i sign up for the newsletter",
    "sometimes the tooltip hides behind the header, nudge it down",
    "i lost my charging cable, which data cable should i buy",
    "make the whole app use a dark theme with a black sidebar",
    "again, thanks for the help yesterday",
    "that's wrong, i meant the blue one",
    # near misses for the widened patterns
    "this is wrong file, open the other one",
    "check again whether the build passed",
    "the cart shows the wrong total, recalculate it on the server",
    "galat spelling hai, dobara likho",
    "the progress bar disappears randomly",
    "sometimes the files tab is missing from the sidebar",
    "how can i see another user's orders as an admin?",
    "i can't see another user's orders in the admin panel",
    "kabhi kabhi the page loads slowly",
    "sometimes the button needs a double click to charge the card",
]
LIGHT = [  # (message, context)
    ("awesome, thanks a lot. gonna sleep now", CHAT_FOLLOW),
    ("thank you so much, this was really useful! heading to bed", CHAT_FOLLOW),
    ("perfect, can you make it a little shorter", CHAT_FOLLOW),
    ("ok now bump the version number to 2.0.3", {**FOLLOW, "chat_tokens": 400_000}),
    ("please bump the version to 3.1 and add a changelog entry", FOLLOW),
    ("can you convert the attached word document into markdown, keep the headings and lists",
     {**OPENER, "attachments": 1}),
    ("convert this csv to json for me", OPENER),
    ("what was the url again?", FOLLOW),
    ("nice. btw what's the folder path again?", FOLLOW),
    ("hang on, have we already fixed this before?", FOLLOW),
    ("which one looks cleaner, left or right?", {**CHAT_FOLLOW, "first": True, "attachments": 2}),
    ("what font size should the heading be so it fits on one line? it’s 32 now", CHAT_FOLLOW),
    ("what’s the difference between a list and a tuple? explain like i’m new to python", OPENER),
    # review findings 1 and 8: still light after the not-light words were widened, and typo thank-yous
    ("what's the difference between git merge and rebase, in simple terms", OPENER),
    ("thank u bhai", CHAT_FOLLOW),
    ("thnx", CHAT_FOLLOW),
    ("tysm", CHAT_FOLLOW),
    ("ty bhai, gn", CHAT_FOLLOW),
]
NOT_LIGHT = [
    ("thanks, now also fix the login race", FOLLOW),
    ("thanks, now also fix the login race", CHAT_FOLLOW),
    ("thanks, go ahead and run it", CHAT_FOLLOW),
    ("thanks, go for it", CHAT_FOLLOW),
    ("thanks, now do the other one", CHAT_FOLLOW),
    ("thanks, अब लॉगिन ठीक करो", CHAT_FOLLOW),
    ("thanks 2", CHAT_FOLLOW),
    ("thanks, here is the next file", {**CHAT_FOLLOW, "attachments": 1}),
    ("thanks so much", {**CHAT_FOLLOW, "attachments": 1}),
    ("make it shorter and then send it to the whole team", CHAT_FOLLOW),
    ("make it shorter", FOLLOW),                       # in the Code tab "it" may be code
    ("make it shorter", {**CHAT_FOLLOW, "first": True}),
    ("bump the version and deploy to production", FOLLOW),
    ("bump the version to 2.0 and fix the failing build", FOLLOW),
    ("convert this pdf to markdown and then list the legal risks", OPENER),
    ("convert this bank statement pdf to csv", OPENER),
    ("convert the user table to json and delete the old one", OPENER),
    ("what port is the production database on again?", FOLLOW),
    ("what path did the api key go to again?", FOLLOW),
    ("what port was it on and can you restart it again?", FOLLOW),
    ("did we already fix this security hole?", FOLLOW),
    ("did you fix it?", FOLLOW),                       # a status check: it may need testing
    ("have you done this?", FOLLOW),
    ("which design looks better, the first or the second", CHAT_FOLLOW),
    ("what's the difference between APV and WACC valuation? explain simply", OPENER),
    ("what's the difference between authentication and authorization? explain like i'm new", OPENER),
    ("what's the difference between these two designs and which should we build?", OPENER),
    ("what font size should the title be? also redo the whole deck", CHAT_FOLLOW),
    ("what size should my position be? it's 40 now", CHAT_FOLLOW),
    ("thanks " + "so very much " * 12, CHAT_FOLLOW),   # long
    # review finding 1: medicine, illness and money "difference" questions
    ("what's the difference between ibuprofen and paracetamol, in simple terms", OPENER),
    ("what's the difference between ppf and elss, keep it short", OPENER),
    ("what's the difference between dengue and malaria, in simple terms", OPENER),   # via categorize
    # review finding 8: a typo thank-you with a new job in it
    ("thank u, now fix the header", CHAT_FOLLOW),
    ("ty, also add dark mode", CHAT_FOLLOW),
]
CARRY = [
    "go ahead", "yes do it please", "ok go for it", "yep, proceed.", "\U0001f44d", "\U0001f44d\U0001f3fd\U0001f44d",
    "same fix for the rest", "and the same for the other two", "great, now do the same for all the others",
    "also while you're at it, same change to the other one too",
    # review finding 5
    "sure", "ok", "okay", "yup", "ok sure", "yes, please", "haan kar do", "theek hai karo", "chalo",
]
NOT_CARRY = [
    "go ahead but first back up the database", "same for the other one but use a different approach",
    "yes, and also fix the header", "\U0001f44e", "same here",
    "sure, but what about the tests?", "ok but use a different library", "karo mat", "haan but pehle backup lo",
    "ok cool",
]


def haiku_low(text, ctx=None):
    """R5.pick stand-in: v5 itself says Haiku low unless a model is forced."""
    return {"model": (ctx or {}).get("force_model") or "haiku", "effort": "low", "conf": 0.9, "enough_conf": 0.97,
            "mode": "lr"}


class MessageClasses(NoNet, unittest.TestCase):
    def kind(self, text, ctx):
        return W.message_class(text, ctx)

    def test_risk_goes_to_opus_high_on_every_path(self):
        for text in RISK:
            for ctx in (FOLLOW, OPENER, CHAT_FOLLOW):
                with self.subTest(text=text, surface=ctx["surface"], first=ctx["first"]):
                    with mock.patch.object(R5, "pick", side_effect=haiku_low):
                        r = W.refine(text, ctx, "sonnet", OPTIONS, CFG, rag_fn=rag_ok())
                    self.assertEqual((r["rec"], r["options"]["opus"]["effort"]), ("opus", "high"))
                    self.assertTrue(r["changed"] and r["info"]["floored"])
                    self.assertEqual(r["info"]["class"], "risk")
                    self.assertGreaterEqual(r["options"]["opus"]["conf"], 0.85)

    def test_risk_near_misses(self):
        for text in NOT_RISK:
            with self.subTest(text=text):
                self.assertNotEqual(self.kind(text, CHAT_FOLLOW), "risk")

    @needs_eval
    def test_light_goes_to_haiku_low_and_beats_the_long_chat_floor(self):
        for text, ctx in LIGHT:
            with self.subTest(text=text):
                r = W.refine(text, ctx, "sonnet", OPTIONS, CFG, rag_fn=rag_ok("sonnet", "medium"))
                self.assertEqual(r["info"]["class"], "light")
                self.assertEqual((r["rec"], r["options"]["haiku"]["effort"]), ("haiku", "low"))
                self.assertTrue(r["changed"] and r["info"]["floored"])
                self.assertGreaterEqual(r["options"]["haiku"]["conf"], 0.85)

    def test_light_near_misses_are_left_alone(self):
        for text, ctx in NOT_LIGHT:
            with self.subTest(text=text, surface=ctx["surface"]):
                self.assertNotEqual(self.kind(text, ctx), "light")

    def test_light_needs_no_pasted_block(self):
        self.assertIsNone(self.kind("thanks so much", {**CHAT_FOLLOW, "pasted_chars": 900}))

    def test_carry_on_keeps_the_chats_model_with_at_least_medium_effort(self):
        for text in CARRY:
            with self.subTest(text=text):
                self.assertEqual(self.kind(text, FOLLOW), "carry_on")
        with mock.patch.object(R5, "pick", side_effect=haiku_low):
            for current in ("haiku", "sonnet", "opus"):
                r = W.refine("same fix for the rest", {**CHAT_FOLLOW, "current": current}, current, OPTIONS, CFG)
                self.assertEqual((r["rec"], r["options"][current]["effort"], r["info"]["floored"]),
                                 (current, "medium", True))
            # a Code follow-up where v5 alone would have dropped below the chat's model
            r = W.refine("go ahead", {**FOLLOW, "current": "opus"}, "sonnet", OPTIONS, CFG, rag_fn=rag_ok())
            self.assertEqual((r["rec"], r["options"]["opus"]["effort"]), ("opus", "medium"))
            # no known current model: v5's model stands, only the effort is raised
            r = W.refine("go ahead", {**FOLLOW, "current": None}, "haiku", OPTIONS, CFG, rag_fn=rag_ok())
            self.assertEqual((r["rec"], r["options"]["haiku"]["effort"]), ("haiku", "medium"))

    def test_carry_on_never_lowers(self):
        strong = {"model": "opus", "effort": "xhigh", "conf": 0.9, "enough_conf": 0.97, "mode": "lr"}
        with mock.patch.object(R5, "pick", return_value=strong):
            r = W.refine("go ahead", {**FOLLOW, "current": "haiku"}, "sonnet", OPTIONS, CFG, rag_fn=rag_ok("opus"))
        self.assertEqual((r["rec"], r["options"]["opus"]["effort"]), ("opus", "xhigh"))

    def test_carry_on_near_misses_and_first_messages(self):
        for text in NOT_CARRY:
            with self.subTest(text=text):
                self.assertNotEqual(self.kind(text, FOLLOW), "carry_on")
        self.assertIsNone(self.kind("go ahead", OPENER))

    def test_added_helper_sentences_do_not_change_the_class(self):
        import orchestrate
        self.assertEqual(self.kind("thanks a lot\n\n" + orchestrate.HOW, CHAT_FOLLOW), "light")


class MessageClassesEndToEnd(NoNet, unittest.TestCase):
    """The layers that can re-pick after refine: route_hook.surface_plan and choices.build_grid (temp data dir)."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(HERE.parent / "hooks"))
        import route_hook
        cfg = route_hook._config()
        cls.cfg = {**cfg, "smart_router": {**(cfg.get("smart_router") or {}), "enabled": False},
                   "router_v5": {**(cfg.get("router_v5") or {}), "code_followups": "offline"}}
        cls.rh = route_hook

    def best(self, text, **req):
        import choices
        import learning
        req = {"text": text, "typed": text, "first": False, "current": "opus", "chat_tokens": 90_000,
               "attachments": 0, "files": [], "surface": "extension", "log": False, "session": None, **req}
        p = self.rh.surface_plan(req, self.cfg)
        keep = bool((p.get("v5") or {}).get("floored") or learning.looks_serious_medical(text))   # as server.py
        grid = choices.build_grid(p["options"], p.get("rec"), p["category"], req, self.cfg, 88, ratings={},
                                  keep_rec=keep)
        cell = next(c for c in grid if c["rec"])
        return p["rec"], cell["model"], cell["effort"]

    @needs_eval
    def test_light_in_a_chat_on_opus(self):
        self.assertEqual(self.best("awesome, thanks a lot for walking me through that. gonna sleep now"),
                         ("haiku", "haiku", "low"))

    @needs_eval
    def test_risk_first_message(self):
        self.assertEqual(self.best(RISK[0], first=True, current=None, chat_tokens=0, surface="code"),
                         ("opus", "opus", "high"))

    def test_serious_medical_with_thanks_stays_on_opus(self):
        text = "thanks. also my dad has crushing chest pain and is sweating, what now"
        for current in ("haiku", "sonnet", "opus"):
            self.assertEqual(self.best(text, current=current)[:2], ("opus", "opus"))
        # review finding 2: a serious medical message is a "risk" class (this asserted None before, the fault itself)
        self.assertEqual(W.message_class("thanks, i took too many pills", CHAT_FOLLOW), "risk")


NAMED = [("use sonnet for this: refactor the parser", "sonnet"), ("refactor the parser. Use Opus.", "opus"),
         ("switch to haiku for this one", "haiku"), ("use claude opus 4.5 for this please", "opus"),
         ("go with sonnet", "sonnet"), ("ok, please use opus", "opus")]
NOT_NAMED = ["should I use sonnet or opus for my app?", "don't use opus, it's too slow", "how do I use the opus API?",
             "write a sonnet using haiku style", "I am using opus to edit audio files", "the sonnet uses rhyme",
             "the summariser should use haiku.", "make the judge use haiku", "should i use opus?"]


class NamedModel(NoNet, unittest.TestCase):
    """Review finding 7: route_hook.apply_v5 calls refine with no named-model check, so refine must keep it."""

    def test_named_model_patterns(self):
        for text, model in NAMED:
            with self.subTest(text=text):
                self.assertEqual(W.named_model(text), model)
        for text in NOT_NAMED:
            with self.subTest(text=text):
                self.assertIsNone(W.named_model(text))

    def test_named_model_is_never_overridden(self):
        with mock.patch.object(R5, "pick", side_effect=haiku_low):
            r = W.refine("use sonnet for this: refactor the parser", {**FOLLOW, "current": "opus"}, "opus", OPTIONS,
                         CFG, rag_fn=rag_ok())
            self.assertEqual((r["rec"], r["changed"], r["info"]["floored"]), ("sonnet", True, True))
            # a risk message keeps the named model but still gets at least high effort
            r = W.refine("use haiku for this. once in a while the checkout charges a customer twice", FOLLOW,
                         "sonnet", OPTIONS, CFG, rag_fn=rag_ok())
            self.assertEqual((r["rec"], r["options"]["haiku"]["effort"]), ("haiku", "high"))


class GridNeverWeaker(unittest.TestCase):
    """Review finding 3: an unsure router pick is never answered with a weaker model in the chips' grid."""

    def test_unsure_pick_never_becomes_a_weaker_model(self):
        import types
        import choices
        opts = {"haiku": {"conf": 0.9, "effort": "low"}, "sonnet": {"conf": 0.8, "effort": "medium"},
                "opus": {"conf": 0.5, "effort": "high"}}
        price = {"haiku": 1.0, "sonnet": 3.0, "opus": 5.0, "fable": 9.0}
        with mock.patch.dict(sys.modules, {"turn_cost": types.ModuleType("turn_cost")}), \
                mock.patch.object(choices, "_cost", side_effect=lambda m, e, *a: price[m] * (1 + choices.EFFORTS.index(e))):
            grid = choices.build_grid(opts, "sonnet", "simple_code", {}, {}, 88, ratings={})
            self.assertEqual(next(c["model"] for c in grid if c["rec"]), "sonnet")
            # with no router pick the cheapest sure cell still wins
            grid = choices.build_grid(opts, None, "simple_code", {}, {}, 88, ratings={})
            self.assertEqual(next(c["model"] for c in grid if c["rec"]), "haiku")


if __name__ == "__main__":
    unittest.main()
