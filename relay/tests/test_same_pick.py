"""The same simple first message gets the same model on every copy, and never Opus (29 Nov 2026 fault: "I want to plan a
trip to Goa mid-December" got Sonnet on his PC and Opus on another device). Two causes, both tested here: the table
raised Haiku's "Sonnet, 75% sure" to Opus, and Haiku's own answer may say Opus on one run and Sonnet on the next.
Fakes only: no network, no key, a temp data folder.
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hooks"))

import followup  # noqa: E402
import learning  # noqa: E402
import route_hook  # noqa: E402
import router_v5_wire as W  # noqa: E402
import smart_route as sr  # noqa: E402
from tests.test_server_v3 import V3Case  # noqa: E402
from tests import needs_eval  # noqa: E402

CFG = {"smart_router": {"enabled": True}, "router_v5": {"enabled": True, "code_followups": "offline"}}
GOA = "I want to plan a trip to Goa mid-December"
LONG = ("Compare three ways to organise a community library catalogue. Cover how books are tagged, how volunteers find "
        "them, how loans are recorded, and what it costs to run each year, then say which one you would choose and why.")


def _fable_off(cfg: dict) -> dict:
    """The live config with the Fable step (rule 221) off: these tests are about the router's own pick, and the owner's
    config.json may switch router_v5.fable_pick / fable_top on, which would move an Opus pick to Fable."""
    cfg = dict(cfg or {})
    cfg["router_v5"] = {**(cfg.get("router_v5") or {}), "fable_pick": False, "fable_top": False}
    return cfg


class Same(V3Case):
    def setUp(self):
        super().setUp()
        live = type(self.httpd)._v3_config
        patcher = mock.patch.object(type(self.httpd), "_v3_config", lambda srv: _fable_off(live(srv)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _plan(self, req):
        self.plans.append(req)
        with mock.patch.object(sr, "classify", lambda *a, **k: self.classified(a[0])), \
                mock.patch.object(sr, "first_answer", lambda text, wait: self.second(wait)):
            return route_hook.surface_plan(req, CFG)

    def classified(self, text):
        return dict(self.said) if self.said else None

    def second(self, wait):
        return (dict(self.said), self.think if wait(self.said) else None) if self.said else None

    def ask(self, text=GOA, said=None, think=None, **kw):
        self.said = said and {"model": said[0], "effort": said[1], "confidence": said[2], "category": "planning_personal",
                              "why": "x", "usd": 0.0}
        self.think = think
        self.httpd.route_cache.clear()
        body = {"text": text, "first": True, "current": "sonnet", "effort": "medium", "chat_tokens": 0, "surface": "extension"}
        body.update(kw)
        status, _, plan = self.post_json("/route", body)
        self.assertEqual(status, 200)
        return plan

    def top(self, *a, **kw):
        return next(c for c in self.ask(*a, **kw)["grid"] if c["rec"])

    @needs_eval
    def test_a_simple_opener_is_never_opus_whatever_haiku_says(self):
        for said in (None, ("sonnet", "medium", 0.6), ("sonnet", "medium", 0.75), ("sonnet", "high", 0.9),
                     ("opus", "high", 0.7), ("opus", "high", 0.95)):
            for think in (None, "sonnet", "opus"):
                for text in (GOA, GOA + ". "):
                    for kw in ({}, {"surface": "desktop", "chat_tokens": 40}, {"current": "opus", "effort": "high"}):
                        c = self.top(text, said, think, **kw)
                        self.assertEqual((c["model"], c["effort"]), ("sonnet", "medium"), (said, think, text, kw))
                        self.assertEqual(c["conf"], 0.9)

    @needs_eval
    def test_the_table_never_turns_haikus_sonnet_into_opus(self):
        self.assertGreater(len(LONG.split()), W.SHORT_OPENER_WORDS)
        for conf in (0.6, 0.75, 0.84):
            self.assertEqual(self.top(LONG, ("sonnet", "medium", conf))["model"], "sonnet")
        self.assertEqual(self.top(LONG, ("opus", "high", 0.7))["model"], "opus")        # a real Opus answer stands
        self.assertEqual(self.top(LONG, ("sonnet", "medium", 0.7), "opus")["model"], "opus")

    def test_hard_or_risky_short_openers_can_still_be_opus(self):
        for text, kw in (("Should I sign this rental contract with a non refundable deposit?", {}),
                         ("Write a cover letter for a bank analyst job", {}), ("use opus, plan my trip to Goa", {}),
                         (GOA, {"attachments": 2}), (GOA, {"pasted": "x " * 400, "pasted_chars": 800})):
            self.assertEqual(self.top(text, ("opus", "high", 0.9), **kw)["model"], "opus", (text, kw))

    def test_code_openers_are_left_alone(self):
        self.assertEqual(self.top(GOA, ("opus", "high", 0.9), surface="code", chat_tokens=0)["model"], "opus")

    def test_every_chip_shows_the_same_costs_for_a_new_chat(self):
        def row(**kw):
            return [(c["model"], c["effort"], c["cost_inr"]) for c in self.ask(GOA, ("sonnet", "medium", 0.9), **kw)["grid"]]
        a, b = row(), row(surface="desktop", chat_tokens=40)
        self.assertEqual(a, b)
        cost = {(m, e): c for m, e, c in a}
        self.assertGreater(cost["opus", "high"], 1.3 * cost["opus", "low"])      # not a Code start: effort shows

    def test_haiku_is_asked_the_same_thing_on_every_device(self):
        heads = {sr._header({"first": True, "current": c, "chat_tokens": t, "attachments": 0})
                 for c in (None, "sonnet", "opus") for t in (0, 40, 3000)}
        self.assertEqual(len(heads), 1)
        self.assertIn("opus", sr._header({"first": False, "current": "opus", "chat_tokens": 40}))
