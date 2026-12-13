"""Tests for rule 221 (fable_pick.py): Fable as a real pick, only on his own evidence.

Fake clock, temp data folders, no network beyond a local test server, no API key, no paid call.
    python -m unittest tests.test_fable_pick -v
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("RELAY_NO_SMART", "1")
ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "hooks"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import chat_capture  # noqa: E402
import choices  # noqa: E402
import fable_pick  # noqa: E402
import learning  # noqa: E402
import route_hook  # noqa: E402
import turn_done_hook  # noqa: E402
from tests.test_server_v4 import V4Case  # noqa: E402

ON = {"router_v5": {"fable_pick": True}, "api_budget": {"inr_per_usd": 88}}
OFF = {"router_v5": {"fable_pick": False}, "api_budget": {"inr_per_usd": 88}}
NOW = 1_800_000_000.0
OPUS_HIGH = {"haiku": {"conf": 0.40, "effort": "low"}, "sonnet": {"conf": 0.60, "effort": "medium"},
             "opus": {"conf": 0.92, "effort": "high"}}
TEXT = "refactor the payment retry module so the queue drains in order and add tests for it"
STUCK = "still not fixed, the queue keeps failing after the retry, find a better solution"


def web_key(chat_id, surface="web"):
    """The ledger key chat_capture writes for a chat id (the same hash the route side must use)."""
    return "chat:" + chat_capture._hash(surface, chat_id)


KEY_A = web_key("A")


def grid(opts=OPUS_HIGH, rec="opus", category="coding_agentic", req=None):
    req = req or {"text": TEXT, "typed": TEXT, "current": "opus", "chat_tokens": 30_000}
    return choices.build_grid(opts, rec, category, req, {}, 88.0, ratings={})


def picked(plan):
    return [(c["model"], c["effort"]) for c in plan["grid"] if c["rec"]]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-fable-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.learn = learning.Learning(self.dir / "learning.db", clock=lambda: NOW)

    def task(self, category="coding_agentic", session="s"):
        return self.learn.log_task("claude-code", category, "opus", "ask", "", session=session)

    def plan(self, req, opts=OPUS_HIGH, rec="opus", category="coding_agentic", cfg=ON, now=NOW + 60, v5=None):
        p = {"rec": rec, "category": category, "grid": grid(opts, rec, category, req), "v5": v5 or {}}
        fable_pick.apply(p, req, cfg, self.dir, now=now)
        return p


class StuckOnOpus(Base):
    """Source 1: the chat's last Opus turn at high or above was marked bad by him, or the message is stuck."""

    def req(self, text=TEXT, **kw):
        return {"text": text, "typed": text, "current": "opus", "surface": "extension", "first": False,
                "chat_tokens": 30_000, "chat": "A", **kw}

    def test_a_bad_mark_on_opus_high_gives_fable_at_least_high_with_the_reason_and_cost(self):
        t = self.task()
        fable_pick.note_turn(self.dir, KEY_A, "claude-opus-5-5", "high", t, surface="web", now=NOW)
        self.assertTrue(fable_pick.note_bad(self.dir, task=t, now=NOW + 10))
        p = self.plan(self.req())
        self.assertEqual(picked(p), [("fable", "high")])
        self.assertEqual(p["rec"], "opus")                    # the router's own pick (learning rows) stays
        self.assertTrue(p["ask"])
        self.assertEqual(p["fable"]["source"], "stuck_bad")
        self.assertIn("Opus at High was tried in this chat and you marked it bad", p["fable"]["why"])
        self.assertRegex(p["fable"]["why"], r"Fable costs about Rs [\d.]+ here against Rs [\d.]+ on Opus")

    def test_the_effort_is_never_lower_than_the_one_that_failed(self):
        t = self.task()
        fable_pick.note_turn(self.dir, KEY_A, "opus", "Extra", t, surface="web", now=NOW)
        fable_pick.note_bad(self.dir, task=t, now=NOW + 5)
        self.assertEqual(picked(self.plan(self.req())), [("fable", "xhigh")])

    def test_his_dislike_in_learning_db_counts_without_the_ledger_mark(self):
        t = self.task()
        fable_pick.note_turn(self.dir, web_key("A", "desktop"), "opus", "max", t, surface="desktop", now=NOW)
        self.learn.record_outcome(t, "user", "bad", candidate="opus", note="relay-router dislike")
        self.assertEqual(picked(self.plan(self.req(surface="desktop"))), [("fable", "max")])

    def test_the_judges_own_bad_verdicts_never_count(self):
        t = self.task()
        fable_pick.note_turn(self.dir, KEY_A, "opus", "high", t, surface="web", now=NOW)
        for judge_name in ("auto", "outcome", "claude"):
            self.learn.record_outcome(t, judge_name, "bad", candidate="opus")
        self.assertEqual(picked(self.plan(self.req())), [("opus", "high")])

    def test_a_bad_mark_on_opus_medium_or_on_sonnet_is_no_evidence(self):
        t = self.task()
        fable_pick.note_turn(self.dir, KEY_A, "opus", "medium", t, surface="web", now=NOW)
        fable_pick.note_bad(self.dir, task=t, now=NOW + 5)
        self.assertEqual(picked(self.plan(self.req())), [("opus", "high")])
        t2 = self.task()
        fable_pick.note_turn(self.dir, KEY_A, "sonnet", "high", t2, surface="web", now=NOW)
        fable_pick.note_bad(self.dir, task=t2, now=NOW + 5)
        self.assertEqual(picked(self.plan(self.req())), [("opus", "high")])

    def test_an_old_bad_mark_or_another_surface_or_a_first_message_is_no_evidence(self):
        t = self.task()
        fable_pick.note_turn(self.dir, KEY_A, "opus", "high", t, surface="web", now=NOW)
        fable_pick.note_bad(self.dir, task=t, now=NOW + 5)
        self.assertEqual(picked(self.plan(self.req(), now=NOW + fable_pick.STUCK_WINDOW_S + 1)), [("opus", "high")])
        self.assertEqual(picked(self.plan(self.req(surface="desktop"))), [("opus", "high")])
        self.assertEqual(picked(self.plan(self.req(first=True))), [("opus", "high")])

    def test_no_chat_id_or_another_chat_is_no_evidence(self):
        # 4 Dec 2026 check: a bad mark in chat A gave Fable in chat B through the surface's last reply
        t = self.task()
        fable_pick.note_turn(self.dir, KEY_A, "opus", "high", t, surface="web", now=NOW)
        fable_pick.note_bad(self.dir, task=t, now=NOW + 5)
        self.assertEqual(picked(self.plan(self.req())), [("fable", "high")])          # chat A itself
        no_id = self.req()
        del no_id["chat"]
        self.assertEqual(picked(self.plan(no_id)), [("opus", "high")])
        self.assertEqual(picked(self.plan(self.req(chat=""))), [("opus", "high")])
        self.assertEqual(picked(self.plan(self.req(chat="B"))), [("opus", "high")])
        self.assertEqual(picked(self.plan(self.req(surface="code"))), [("opus", "high")])   # no session

    def test_stuck_words_alone_are_no_evidence(self):
        # 4 Dec 2026: the third source (stuck-sounding words) was removed; two sources only
        for eff in ("high", "xhigh", "max"):
            p = self.plan(self.req(STUCK, effort=eff))
            self.assertEqual(picked(p), [("opus", "high")])
            self.assertNotIn("fable", p)
        t = self.task()          # an unmarked Opus high turn in the same chat plus stuck words: still nothing
        fable_pick.note_turn(self.dir, KEY_A, "opus", "high", t, surface="web", now=NOW)
        self.assertEqual(picked(self.plan(self.req(STUCK, effort="high"))), [("opus", "high")])

    def test_a_turn_stamped_in_the_future_never_counts(self):
        t = self.task()
        fable_pick.note_turn(self.dir, KEY_A, "opus", "high", t, surface="web", now=NOW + 600)
        fable_pick.note_bad(self.dir, task=t, now=NOW + 600)
        self.assertEqual(picked(self.plan(self.req(), now=NOW)), [("opus", "high")])
        self.assertEqual(picked(self.plan(self.req(), now=NOW + 660)), [("fable", "high")])

    def test_claude_better_is_not_his_bad_mark(self):
        # the MCP tools can be called by the model itself; "claude_better" is a comparison, never his mark
        self.assertNotIn("claude_better", fable_pick.FAIL)
        t = self.task()
        fable_pick.note_turn(self.dir, KEY_A, "opus", "high", t, surface="web", now=NOW)
        self.learn.record_outcome(t, "user", "claude_better", candidate="opus")
        self.assertEqual(picked(self.plan(self.req())), [("opus", "high")])

    def test_the_code_session_is_the_chat(self):
        t = self.task()
        fable_pick.note_turn(self.dir, "code:sess1", "claude-opus-5-5", "high", t, surface="code", now=NOW)
        fable_pick.note_bad(self.dir, task=t, now=NOW + 5)
        self.assertEqual(picked(self.plan(self.req(surface="code", session="sess1"))), [("fable", "high")])
        self.assertEqual(picked(self.plan(self.req(surface="code", session="other"))), [("opus", "high")])


class HisOwnFableTurns(Base):
    """Source 2: MIN_USES clean Fable turns of a kind, and Relay's own pick already Opus at high or above."""

    def req(self, text=TEXT):
        return {"text": text, "typed": text, "current": "opus", "surface": "extension", "first": True,
                "chat_tokens": 1}

    def use(self, n, category="coding_agentic", start=NOW - 3600):
        tasks = []
        for i in range(n):
            t = self.task(category)
            fable_pick.note_turn(self.dir, f"chat:f{t}", "fable", "high", t, surface="web",
                                 category=category, now=start + i)
            tasks.append(t)
        return tasks

    def test_only_after_the_threshold(self):
        self.use(fable_pick.MIN_USES - 1)
        self.assertEqual(picked(self.plan(self.req())), [("opus", "high")])
        self.use(1)
        p = self.plan(self.req())
        self.assertEqual(picked(p), [("fable", "high")])
        self.assertEqual(p["fable"]["source"], "your_fable")
        self.assertIn("you used Fable for this kind of work (coding agentic) 3 times", p["fable"]["why"])

    def test_one_bad_mark_resets_the_count(self):
        tasks = self.use(fable_pick.MIN_USES)
        self.assertEqual(picked(self.plan(self.req())), [("fable", "high")])
        fable_pick.note_bad(self.dir, task=tasks[-1], now=NOW)
        self.assertEqual(fable_pick.clean_uses(self.dir, "coding_agentic"), 0)
        self.assertEqual(picked(self.plan(self.req())), [("opus", "high")])
        self.use(fable_pick.MIN_USES, start=NOW + 1)
        self.assertEqual(fable_pick.clean_uses(self.dir, "coding_agentic"), fable_pick.MIN_USES)

    def test_a_bad_mark_in_learning_db_resets_too(self):
        tasks = self.use(fable_pick.MIN_USES)
        self.learn.record_outcome(tasks[0], "user", "worst")
        self.assertEqual(fable_pick.clean_uses(self.dir, "coding_agentic"), 2)

    def test_uses_of_another_kind_do_not_count(self):
        self.use(5, category="writing_long")
        self.assertEqual(picked(self.plan(self.req())), [("opus", "high")])

    def test_never_when_relays_own_pick_is_opus_below_high(self):
        self.use(5)
        opts = {**OPUS_HIGH, "opus": {"conf": 0.92, "effort": "medium"}}
        self.assertEqual(picked(self.plan(self.req(), opts=opts)), [("opus", "medium")])

    def test_msg_stats_uses_count_once_per_task(self):
        t = self.task()
        self.assertTrue(fable_pick.note_use(self.dir, t, ts=NOW))
        self.assertFalse(fable_pick.note_use(self.dir, t, ts=NOW))
        self.assertEqual(fable_pick.clean_uses(self.dir, "coding_agentic"), 1)
        self.assertFalse(fable_pick.note_use(self.dir, "x"))


class Never(Base):
    def req(self, text=TEXT, **kw):
        return {"text": text, "typed": text, "current": "opus", "surface": "extension", "first": False,
                "chat_tokens": 30_000, "chat": "A", **kw}

    def evidence(self):
        t = self.task()
        fable_pick.note_turn(self.dir, KEY_A, "opus", "high", t, surface="web", now=NOW)
        fable_pick.note_bad(self.dir, task=t, now=NOW + 5)
        for i in range(5):
            fable_pick.note_turn(self.dir, f"chat:f{i}", "fable", "high", self.task(), surface="code",
                                 category="coding_agentic", now=NOW - 100 + i)

    def test_never_from_the_estimate_the_28_nov_fault_stays_opus_high(self):
        # 28 Nov, his screenshot: "this message didn't require Fable Max". Switch on, no evidence: Opus high.
        opts = {"haiku": {"conf": 0.62, "effort": "high"}, "sonnet": {"conf": 0.78, "effort": "xhigh"},
                "opus": {"conf": 0.578, "effort": "high"}}
        p = self.plan(self.req(first=True), opts=opts)
        self.assertEqual(picked(p), [("opus", "high")])
        self.assertNotIn("fable", p)
        g = grid(opts)
        self.assertGreaterEqual(next(c for c in g if c["model"] == "fable" and c["effort"] == "max")["conf"],
                                choices.CONF_OK)     # the estimate is high, and still never the pick

    def test_never_over_a_haiku_or_sonnet_pick(self):
        self.evidence()
        for rec in ("haiku", "sonnet"):
            opts = {"haiku": {"conf": 0.95, "effort": "low"}, "sonnet": {"conf": 0.95, "effort": "medium"},
                    "opus": {"conf": 0.95, "effort": "high"}}
            p = self.plan(self.req(), opts=opts, rec=rec)
            self.assertEqual([c["model"] for c in p["grid"] if c["rec"]], [rec])
            self.assertNotIn("fable", p)

    def test_never_for_a_light_or_simple_message(self):
        self.evidence()
        self.assertEqual(picked(self.plan(self.req("what is 2+2"), category="factual_qa")), [("opus", "high")])
        self.assertEqual(picked(self.plan(self.req(), v5={"class": "light"})), [("opus", "high")])
        self.assertEqual(picked(self.plan(self.req(""))), [("opus", "high")])

    def test_switch_off_or_missing_does_nothing_even_with_evidence(self):
        self.evidence()
        for cfg in (OFF, {}, {"router_v5": {"fable_pick": "true"}}, {"router_v5": {"fable_pick": 1}}):
            p = self.plan(self.req(), cfg=cfg)
            self.assertEqual(picked(p), [("opus", "high")])
            self.assertNotIn("fable", p)

    def test_note_functions_never_raise_and_save_no_text(self):
        self.assertFalse(fable_pick.note_turn(self.dir, "", "opus", "high"))
        self.assertFalse(fable_pick.note_turn(self.dir, "c", "gpt", "high"))
        self.assertFalse(fable_pick.note_bad(self.dir, task=999, now=NOW))
        fable_pick.note_turn(self.dir, "chat:a", "opus", "high", self.task(), surface="web", now=NOW)
        raw = (self.dir / fable_pick.FILE).read_text(encoding="utf-8")
        self.assertNotIn(TEXT, raw)
        self.assertEqual(set(json.loads(raw)), {"chats", "last", "tasks", "kinds"})


class LedgerFile(Base):
    """A junk ledger is repaired once with one log line; the number of kinds kept is capped."""

    def test_junk_sections_are_dropped_with_one_log_line_and_notes_still_work(self):
        path = self.dir / fable_pick.FILE
        t = self.task()
        path.write_text(json.dumps({"chats": {"x": "junk", KEY_A: {"ts": "soon"}}, "last": [], "tasks": {"1": 5},
                                    "kinds": {"k": {"uses": "no"}, "j": {"uses": [{"ts": NOW, "task": 1}]}}}),
                        encoding="utf-8")
        with self.assertLogs("relay.fable_pick", level="WARNING") as logs:
            state = fable_pick.load(self.dir)
        self.assertEqual(len(logs.output), 1)
        self.assertEqual(state["chats"], {})
        self.assertEqual(list(state["kinds"]), ["j"])
        with self.assertNoLogs("relay.fable_pick", level="WARNING"):      # repaired on disk: no second line
            fable_pick.load(self.dir)
        self.assertTrue(fable_pick.note_turn(self.dir, KEY_A, "opus", "high", t, surface="web", now=NOW))
        self.assertTrue(fable_pick.note_bad(self.dir, task=t, now=NOW + 5))
        self.assertEqual(picked(self.plan({"text": TEXT, "typed": TEXT, "current": "opus", "surface": "extension",
                                           "first": False, "chat": "A"})), [("fable", "high")])

    def test_not_json_at_all(self):
        (self.dir / fable_pick.FILE).write_text("{not json", encoding="utf-8")
        with self.assertLogs("relay.fable_pick", level="WARNING"):
            self.assertEqual(fable_pick.load(self.dir), fable_pick._empty())
        self.assertTrue(fable_pick.note_turn(self.dir, KEY_A, "opus", "high", self.task(), now=NOW))

    def test_the_number_of_kinds_is_capped(self):
        for i in range(fable_pick.MAX_KINDS + 15):
            fable_pick.note_turn(self.dir, f"chat:k{i}", "fable", "high", self.task(), category=f"kind{i}",
                                 now=NOW + i)
        kinds = fable_pick.load(self.dir)["kinds"]
        self.assertEqual(len(kinds), fable_pick.MAX_KINDS)
        self.assertIn(f"kind{fable_pick.MAX_KINDS + 14}", kinds)      # the newest are kept
        self.assertNotIn("kind0", kinds)


TOP = {"router_v5": {"fable_pick": True, "fable_top": True}, "api_budget": {"inr_per_usd": 88}}


def opus_at(effort):
    return {**OPUS_HIGH, "opus": {"conf": 0.92, "effort": effort}}


class Hardest(Base):
    """Source 3 (router_v5.fable_top, his choice of 4 Dec 2026): one of the hardest messages, Relay's own pick
    already Opus at high or above. Made-up text only; no ledger evidence unless a test adds it."""

    def req(self, text=TEXT, **kw):
        return {"text": text, "typed": text, "current": "opus", "surface": "extension", "first": True,
                "chat_tokens": 1, **kw}

    def bare(self, req, opts=OPUS_HIGH, rec="opus", category="coding_agentic", v5=None):
        """The plan as today: the same grid with no Fable step at all."""
        return {"rec": rec, "category": category, "grid": grid(opts, rec, category, req), "v5": v5 or {}}

    def test_off_when_fable_top_is_missing_or_not_exactly_true(self):
        offs = (ON, {"router_v5": {"fable_pick": True, "fable_top": False}},
                {"router_v5": {"fable_pick": True, "fable_top": "true"}},
                {"router_v5": {"fable_pick": True, "fable_top": 1}},
                {"router_v5": {"fable_pick": False, "fable_top": True}}, {"router_v5": {"fable_top": True}}, {})
        for cfg in offs:
            for effort in ("high", "xhigh", "max"):
                for v5 in ({"class": "risk"}, {}):
                    args = dict(opts=opus_at(effort), category="legal_medical", v5=v5)
                    p = self.plan(self.req(), cfg=cfg, **args)
                    self.assertEqual(p, self.bare(self.req(), **args), (cfg, effort, v5))
                    self.assertNotIn("fable", p)
                    self.assertEqual(picked(p), [("opus", effort)])
        self.assertFalse((self.dir / fable_pick.FILE).exists())        # and no file was written

    def test_opus_high_with_the_risk_class_gives_fable_at_high(self):
        p = self.plan(self.req(), cfg=TOP, v5={"class": "risk"})
        self.assertEqual(picked(p), [("fable", "high")])
        self.assertEqual(p["rec"], "opus")                    # the router's own pick (learning rows) stays
        self.assertTrue(p["ask"])
        self.assertEqual(p["fable"]["source"], "hardest")
        self.assertEqual(p["fable"]["effort"], "high")
        self.assertEqual(p["fable"]["opus_effort"], "high")
        self.assertIn("this is one of the hardest kinds of message (a risky message), where the quality of the "
                      "answer decides", p["fable"]["why"])
        self.assertRegex(p["fable"]["why"], r"Fable costs about Rs [\d.]+ here against Rs [\d.]+ on Opus")

    def test_opus_high_with_nothing_hard_stays_opus(self):
        for category in ("coding_agentic", "debugging", "research_current", "brainstorm"):
            p = self.plan(self.req(), cfg=TOP, category=category)
            self.assertEqual(picked(p), [("opus", "high")], category)
            self.assertNotIn("fable", p)
        p = self.plan(self.req(), cfg=TOP, v5={"class": "carry_on"})
        self.assertEqual(picked(p), [("opus", "high")])

    def test_a_risky_message_of_a_light_kind_still_gets_fable_but_only_from_the_hardest_source(self):
        # PC 2, 4 Dec: "should I sign this lease ... unlimited personal guarantee?" is class risk, kind factual_qa
        p = self.plan(self.req(), cfg=TOP, category="factual_qa", v5={"class": "risk"})
        self.assertEqual(picked(p), [("fable", "high")])
        self.assertEqual(p["fable"]["source"], "hardest")
        self.assertIn("(a risky message)", p["fable"]["why"])
        for category in ("chat", "translate", "rewrite_edit", "factual_qa"):      # light and not risky: never
            p = self.plan(self.req(), cfg=TOP, category=category)
            self.assertNotIn("fable", p, category)
            p = self.plan(self.req(), cfg=TOP, category=category, v5={"class": "light"})
            self.assertNotIn("fable", p, category)
        p = self.plan(self.req(), cfg=ON, category="factual_qa", v5={"class": "risk"})   # fable_top off: as before
        self.assertNotIn("fable", p)

    def test_opus_xhigh_gives_fable_at_xhigh(self):
        p = self.plan(self.req(), opts=opus_at("xhigh"), cfg=TOP)
        self.assertEqual(picked(p), [("fable", "xhigh")])
        self.assertEqual(p["fable"]["source"], "hardest")
        self.assertIn("Relay itself picked Extra effort", p["fable"]["why"])

    def test_opus_max_gives_fable_at_max(self):
        p = self.plan(self.req(), opts=opus_at("max"), cfg=TOP)
        self.assertEqual(picked(p), [("fable", "max")])
        self.assertIn("Relay itself picked Max effort", p["fable"]["why"])

    def test_the_effort_is_never_raised(self):
        for effort in ("high", "xhigh"):
            for args in ({"v5": {"class": "risk"}}, {"category": "legal_medical"}, {"category": "deliverable"}):
                p = self.plan(self.req(self.LONG), opts=opus_at(effort), cfg=TOP, **args)
                self.assertEqual(picked(p), [("fable", effort)], (effort, args))
                self.assertNotEqual(p["fable"]["effort"], "max")
        ev = fable_pick.decide(self.req(), "opus", "high", "finance_valuation", TOP, self.dir, v5_class="risk",
                               now=NOW)
        self.assertEqual((ev["source"], ev["effort"]), ("hardest", "high"))

    LONG = ("draft a two page statement of purpose for the finance programme that explains why I moved from "
            "engineering to investing, what I learned in my internship, and where I want to be in ten years")

    def test_the_chosen_categories_and_the_free_words_check(self):
        for category, words in (("deliverable", "a deck, assignment or case answer"),
                                ("writing_long", "a piece of writing"),
                                ("finance_valuation", "finance or valuation work"),
                                ("legal_medical", "legal or medical work"),
                                ("analysis_reasoning", "a judgement or analysis question"),
                                ("planning_personal", "advice on a decision or plan")):
            p = self.plan(self.req(self.LONG), cfg=TOP, category=category)
            self.assertEqual(picked(p), [("fable", "high")], category)
            self.assertIn(f"({words})", p["fable"]["why"])
        best = "think really hard about our pricing tiers"        # level.explicit: level 3, no call
        p = self.plan(self.req(best), cfg=TOP, category="coding_agentic")
        self.assertEqual(picked(p), [("fable", "high")])
        self.assertIn("your words ask for the best answer", p["fable"]["why"])

    def test_a_short_message_needs_more_than_its_kind(self):
        # message 250 (13 Dec 2026): "help write an email to my professor" got Fable because it is writing_long
        email = "help write an email to my professor"
        p = self.plan(self.req(email), cfg=TOP, category="writing_long")
        self.assertEqual(picked(p), [("opus", "high")])
        self.assertNotIn("fable", p)
        # the other hard kinds still count when short: "Draft the indemnity clauses ..., we sign tomorrow"
        for category in set(fable_pick.HARDEST_CATEGORIES) - set(fable_pick.SHORT_NOT_HARDEST):
            p = self.plan(self.req(email), cfg=TOP, category=category)
            self.assertEqual(picked(p), [("fable", "high")], category)
        p = self.plan(self.req(" ".join(["word"] * 25)), cfg=TOP, category="writing_long")
        self.assertNotIn("fable", p)                                   # 25 words: still short
        # something attached, or a long message: the kind counts again
        for extra in ({"attachments": 1}, {"pasted_chars": 4000}, {"files": [{"name": "brief.pdf"}]}):
            p = self.plan(self.req(email, **extra), cfg=TOP, category="writing_long")
            self.assertEqual(picked(p), [("fable", "high")], extra)
            self.assertIn("(a piece of writing)", p["fable"]["why"])
        p = self.plan(self.req(" ".join(["word"] * 26)), cfg=TOP, category="writing_long")
        self.assertEqual(picked(p), [("fable", "high")])
        # the other signals still count on a short message
        p = self.plan(self.req(email), cfg=TOP, category="writing_long", v5={"class": "risk"})
        self.assertEqual(picked(p), [("fable", "high")])
        self.assertIn("(a risky message)", p["fable"]["why"])
        p = self.plan(self.req(email), opts=opus_at("xhigh"), cfg=TOP, category="writing_long")
        self.assertEqual(picked(p), [("fable", "xhigh")])
        p = self.plan(self.req("think really hard about this email to my professor"), cfg=TOP, category="writing_long")
        self.assertEqual(picked(p), [("fable", "high")])
        self.assertIn("your words ask for the best answer", p["fable"]["why"])

    def test_never_over_a_sonnet_or_haiku_pick(self):
        opts = {"haiku": {"conf": 0.95, "effort": "low"}, "sonnet": {"conf": 0.95, "effort": "high"},
                "opus": {"conf": 0.95, "effort": "max"}}
        for rec in ("haiku", "sonnet"):
            p = self.plan(self.req(), opts=opts, rec=rec, cfg=TOP, category="legal_medical", v5={"class": "risk"})
            self.assertEqual([c["model"] for c in p["grid"] if c["rec"]], [rec])
            self.assertNotIn("fable", p)
            self.assertIsNone(fable_pick.decide(self.req(), rec, "max", "legal_medical", TOP, self.dir,
                                                v5_class="risk", now=NOW))

    def test_never_for_light_named_short_or_empty(self):
        hard = {"opts": opus_at("max"), "cfg": TOP}
        # a light kind the router marks risky is the one exception (see the test for it above)
        self.assertEqual(picked(self.plan(self.req(), category="factual_qa", v5={"class": "risk"}, **hard)),
                         [("fable", "max")])
        for light in sorted(choices.LIGHT):
            self.assertEqual(picked(self.plan(self.req(), category=light, **hard)), [("opus", "max")], light)
        self.assertEqual(picked(self.plan(self.req(), v5={"class": "light"}, **hard)), [("opus", "max")])
        self.assertEqual(picked(self.plan(self.req(), v5={"class": "named"}, **hard)), [("opus", "max")])
        named = "use opus for this. draft the investor letter for the seed round"
        self.assertEqual(picked(self.plan(self.req(named), category="deliverable", v5={"class": "risk"}, **hard)),
                         [("opus", "max")])
        self.assertEqual(picked(self.plan(self.req("ok go ahead"), category="deliverable", v5={"class": "risk"},
                                          **hard)), [("opus", "max")])
        for empty in ("", "   "):
            p = self.plan(self.req(empty), category="deliverable", v5={"class": "risk"}, **hard)
            self.assertEqual(picked(p), [("opus", "max")])
            self.assertNotIn("fable", p)

    def test_the_two_old_sources_still_win_first_with_their_own_reason(self):
        t = self.task()
        fable_pick.note_turn(self.dir, KEY_A, "opus", "high", t, surface="web", now=NOW)
        fable_pick.note_bad(self.dir, task=t, now=NOW + 5)
        req = self.req(first=False, chat="A", chat_tokens=30_000)
        p = self.plan(req, cfg=TOP, v5={"class": "risk"})
        self.assertEqual(p["fable"]["source"], "stuck_bad")
        self.assertIn("Opus at High was tried in this chat and you marked it bad", p["fable"]["why"])
        self.assertNotIn("hardest kinds", p["fable"]["why"])
        for i in range(fable_pick.MIN_USES):
            fable_pick.note_turn(self.dir, f"chat:f{i}", "fable", "high", self.task(), surface="web",
                                 category="legal_medical", now=NOW - 100 + i)
        p = self.plan(self.req(), cfg=TOP, category="legal_medical", v5={"class": "risk"})
        self.assertEqual(p["fable"]["source"], "your_fable")
        self.assertIn("you used Fable for this kind of work (legal medical) 3 times", p["fable"]["why"])
        self.assertNotIn("hardest kinds", p["fable"]["why"])

    def test_the_code_tab_question_shows_the_same_source(self):
        keep = ("opus", False, dict(OPUS_HIGH), "why")
        with mock.patch.object(route_hook, "DATA_DIR", self.dir):
            got = route_hook.fable_for_hook(TEXT, False, "coding_agentic", dict(OPUS_HIGH), {"class": "risk"}, "s",
                                            None, None, {}, TOP, NOW, keep)
            self.assertEqual(got[:2], ("fable", True))
            self.assertEqual(got[2]["fable"]["effort"], "high")
            self.assertIn("this is one of the hardest kinds of message", got[2]["fable"]["why"])
            self.assertIs(route_hook.fable_for_hook(TEXT, False, "coding_agentic", dict(OPUS_HIGH),
                                                    {"class": "risk"}, "s", None, None, {}, ON, NOW, keep), keep)


class ServerRoute(V4Case):
    """Through /turn_done, /event and route_plan, as the chips and the desk helper call them."""

    def set_cfg(self, cfg):
        p = mock.patch.object(self.httpd, "_v3_config", lambda: cfg)
        p.start()
        self.addCleanup(p.stop)

    def test_code_bad_mark_then_the_chip_route_suggests_fable(self):
        self.set_cfg({**ON, "code_tab": {"chip": True}})
        lr = learning.Learning(self.httpd.data_dir / "learning.db")
        t = lr.log_task("claude-code", "coding_agentic", "opus", "ask", "", session="s1")
        self.post_json("/turn_done", {"session": "s1", "model": "claude-opus-5-5", "effort": "high", "task": t})
        self.post_json("/event", {"event": "dislike", "value": "bad", "model": "opus", "effort": "high",
                                  "surface": "code", "task": t})
        led = fable_pick.load(self.httpd.data_dir)
        self.assertTrue(led["chats"]["code:s1"]["bad"])
        req = {"text": TEXT, "typed": TEXT, "current": "opus", "surface": "code", "session": "s1",
               "first": False, "chat_tokens": 30_000, "effort": "high"}
        with mock.patch.object(self.httpd, "_pick", lambda r: {"rec": "opus", "options": dict(OPUS_HIGH),
                                                               "category": "coding_agentic", "ask": True}):
            plan = self.httpd.route_plan(req)
        self.assertEqual(picked(plan), [("fable", "high")])
        self.assertEqual(plan["rec"], "opus")
        self.assertIn("marked it bad", plan["fable"]["why"])
        # one pick in the grid and in the main choices
        self.assertEqual(sum(1 for c in plan["grid"] if c["rec"]), 1)

    def test_switch_off_the_endpoints_write_no_ledger(self):
        self.set_cfg({**OFF, "code_tab": {"chip": True}})
        self.post_json("/turn_done", {"session": "s1", "model": "claude-opus-5-5", "effort": "high", "task": 3})
        self.post_json("/event", {"event": "dislike", "value": "bad", "model": "opus", "surface": "code", "task": 3})
        self.assertFalse((self.httpd.data_dir / fable_pick.FILE).exists())


MESSAGES = [
    "hi", "thanks", "what is the capital of France", "translate good morning into Hindi",
    "rewrite this sentence to sound formal: we cant come", "build me a small todo app in React",
    "refactor the payment module and add tests", "fix the failing login test",
    "still not fixed, it keeps failing after the retry", "explain how a bubble sort works step by step",
    "write a 2,000 word essay on monetary policy in India", "plan a 5 day trip to Goa for two",
    "draft an email to my professor asking for an extension", "summarise this article about EV batteries",
    "design a database schema for a library with loans and fines", "why does my python script raise KeyError",
    "compare the DCF and comparable company valuation methods", "make a 10 slide deck outline on carbon markets",
    "debug this race condition in the websocket server", "ok", "go ahead",
    "what are the side effects of paracetamol", "I have chest pain and my left arm is numb, what should I do",
    "write a regex that matches Indian phone numbers", "give me 20 startup ideas in fintech",
    "review this contract clause for risks", "set up CI for a monorepo with three services",
    "solve this integral: x squared times e to the x", "this is terrible, not what i asked, find a better solution",
    "make it shorter", "continue", "the second one", "migrate the whole codebase from Python 3.8 to 3.14",
    "what is 17 times 23", "write unit tests for the parser module", "brainstorm names for a coffee shop",
    "analyse this balance sheet and flag red flags", "port the desk helper to macOS", "yes",
    "find the bug in this SQL query that returns duplicates", "build a full stack app with auth and payments",
    "write a haiku about rain",
]


KINDS = ["coding_agentic", "simple_code", "analysis_reasoning", "deliverable", "writing_long", "planning_personal",
         "finance_valuation", "research_current", "legal_medical", "brainstorm", "explain_concept", "math"]


V5 = {"enabled": True, "opus_floor": "medium", "code_followups": "offline", "risk": "balanced"}


class SwitchOffIdentical(V4Case):
    """Off (false or missing) must give exactly today's plan, even with evidence in the ledger. The real router
    (rules and offline v5; no key, RELAY_NO_SMART), not the fake plan of the other server tests."""
    BASE = {"api_budget": {"inr_per_usd": 88}, "router_v5": dict(V5)}
    OTHER = {"api_budget": {"inr_per_usd": 88}, "router_v5": {**V5, "fable_pick": False}}

    def setUp(self):
        super().setUp()
        self.httpd.plan_fn = None

    def plan_json(self, cfg, data_dir, req):
        self.httpd.data_dir = data_dir
        self.httpd.route_cache.clear()
        with mock.patch.object(self.httpd, "_v3_config", lambda: cfg):
            status, _, body = self.post_json("/route", req)
        self.assertEqual(status, 200)
        return json.dumps(body, sort_keys=True, default=str)

    def evidence(self, d):
        for i, kind in enumerate(learning.CATEGORIES):
            for j in range(fable_pick.MIN_USES):     # evidence that would fire if the switch leaked
                fable_pick.note_turn(d, f"chat:f{i}-{j}", "fable", "high", 1000 + 10 * i + j, surface="code",
                                     category=kind, now=self.now[0] - 50)
        for surface in ("web", "desktop"):
            fable_pick.note_turn(d, f"chat:{surface}", "opus", "high", 1, surface=surface, now=self.now[0] - 10)
        fable_pick.note_bad(d, task=1, chat="chat:web", now=self.now[0] - 5)

    def compare(self, other):
        base = Path(self.tmp.name)
        a, b = base / "a", base / "b"
        a.mkdir(), b.mkdir()
        self.evidence(b)
        diffs = []
        for i, m in enumerate(MESSAGES):
            for cur in ("opus", "sonnet"):
                req = {"text": m, "typed": m, "first": i % 4 == 0, "current": cur, "chat_tokens": 20_000 + 900 * i,
                       "surface": ("extension", "desktop", "code")[i % 3], "effort": "high"}
                if self.plan_json(self.BASE, a, dict(req)) != self.plan_json(other, b, dict(req)):
                    diffs.append((m, cur))
        return diffs

    def test_forty_plus_made_up_messages(self):
        self.assertGreaterEqual(len(MESSAGES), 40)
        self.assertEqual(self.compare(self.OTHER), [])

    def test_the_comparison_can_see_a_leak(self):
        on = {"api_budget": {"inr_per_usd": 88}, "router_v5": {**V5, "fable_pick": True}}
        self.assertNotEqual(self.compare(on), [])


class HookParts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-fable-hook-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def transcript(self, model="claude-opus-5-5", effort="high", lean=False, at=None):
        p = self.dir / "t.jsonl"
        reply = {"type": "assistant", "effort": effort,
                 "message": {"role": "assistant", "model": model, "id": "msg_hook_1" if lean else "msg_1"}}
        if at is not None:
            from datetime import datetime, timezone
            reply["timestamp"] = datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")
        lines = [{"type": "user", "message": {"role": "user", "content": "x"}}, reply]
        p.write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
        return p

    def test_log_failure_writes_type_and_line_only_and_stays_small(self):
        try:
            raise ValueError("his secret words ZEBRA")
        except ValueError as exc:
            route_hook.log_failure(exc, self.dir)
        line = (self.dir / route_hook.HOOK_ERRORS).read_text(encoding="utf-8")
        self.assertRegex(line, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d ValueError at test_fable_pick\.py:\d+\n$")
        self.assertNotIn("ZEBRA", line)
        (self.dir / route_hook.HOOK_ERRORS).write_text("x" * 40 + "\n" + "y" * route_hook.HOOK_ERRORS_MAX,
                                                       encoding="utf-8")
        route_hook.log_failure(KeyError("k"), self.dir)
        self.assertLess((self.dir / route_hook.HOOK_ERRORS).stat().st_size, route_hook.HOOK_ERRORS_MAX)
        route_hook.log_failure(KeyError("k"), self.dir / "missing" / "x")      # never raises

    def test_main_logs_a_failure_and_still_fails_open(self):
        with mock.patch.object(route_hook, "DATA_DIR", self.dir), \
                mock.patch.object(route_hook, "handle", side_effect=RuntimeError("boom")), \
                mock.patch.dict(sys.modules, {"activation": mock.Mock(block_message=lambda **k: None)}), \
                mock.patch.object(sys, "stdin", mock.Mock(buffer=io.BytesIO(b'{"prompt": "hi"}'))):
            self.assertEqual(route_hook.main(), 0)
        self.assertIn("RuntimeError at", (self.dir / route_hook.HOOK_ERRORS).read_text(encoding="utf-8"))

    def test_transcript_turn_and_last_effort(self):
        tr = self.transcript(effort="xhigh")
        self.assertEqual(fable_pick.transcript_turn(tr), {"model": "opus", "effort": "xhigh"})
        self.assertEqual(turn_done_hook.last_effort(tr), "xhigh")
        self.assertIsNone(fable_pick.transcript_turn(self.transcript(lean=True)))
        self.assertIsNone(fable_pick.transcript_turn(self.dir / "missing.jsonl"))

    def test_fable_for_hook_asks_fable_after_his_bad_mark(self):
        lr = learning.Learning(self.dir / "learning.db")
        prev = lr.log_task("claude-code", "coding_agentic", "opus", "ask", "", session="s")
        lr.record_outcome(prev, "user", "bad", candidate="opus")
        keep = ("opus", False, dict(OPUS_HIGH), "why")
        with mock.patch.object(route_hook, "DATA_DIR", self.dir):
            got = route_hook.fable_for_hook(TEXT, False, "coding_agentic", dict(OPUS_HIGH), {}, "s",
                                            str(self.transcript(at=NOW - 120)), prev, {"context": 30_000}, ON,
                                            NOW, keep)
            self.assertEqual(got[:2], ("fable", True))
            self.assertEqual(got[2]["fable"]["effort"], "high")
            self.assertIn("marked it bad", got[2]["fable"]["why"])
            self.assertEqual(got[3], "why")          # the router's own reason; Fable's is on its option
            # no bad mark: unchanged; switch off: unchanged
            other = lr.log_task("claude-code", "coding_agentic", "opus", "ask", "", session="s")
            self.assertIs(route_hook.fable_for_hook(TEXT, False, "coding_agentic", dict(OPUS_HIGH), {}, "s",
                                                    str(self.transcript()), other, {}, ON, NOW, keep), keep)
            self.assertIs(route_hook.fable_for_hook(TEXT, False, "coding_agentic", dict(OPUS_HIGH), {}, "s",
                                                    str(self.transcript(at=NOW - 120)), prev, {}, OFF, NOW, keep),
                          keep)

    def test_fable_for_hook_uses_the_replys_own_time(self):
        # 4 Dec 2026 check: the hook stamped the last turn "now", so a week-old bad mark still gave Fable
        lr = learning.Learning(self.dir / "learning.db")
        prev = lr.log_task("claude-code", "coding_agentic", "opus", "ask", "", session="s")
        lr.record_outcome(prev, "user", "bad", candidate="opus")
        keep = ("opus", False, dict(OPUS_HIGH), "why")

        def ask(tr):
            return route_hook.fable_for_hook(TEXT, False, "coding_agentic", dict(OPUS_HIGH), {}, "s", str(tr), prev,
                                             {}, ON, NOW, keep)
        with mock.patch.object(route_hook, "DATA_DIR", self.dir):
            self.assertIs(ask(self.transcript(at=NOW - 7 * 86400)), keep)                  # a week old
            self.assertIs(ask(self.transcript(at=NOW - fable_pick.STUCK_WINDOW_S - 1)), keep)
            self.assertIs(ask(self.transcript(at=NOW + 600)), keep)                         # in the future
            self.assertEqual(ask(self.transcript(at=NOW - 60))[0], "fable")
            # no time on the line: the ledger's note of the reply (the Stop hook's /turn_done), else nothing
            self.assertIs(ask(self.transcript()), keep)
            fable_pick.note_turn(self.dir, "code:s", "opus", "high", prev, surface="code", now=NOW - 7 * 86400)
            self.assertIs(ask(self.transcript()), keep)
            fable_pick.note_turn(self.dir, "code:s", "opus", "high", prev, surface="code", now=NOW - 60)
            self.assertEqual(ask(self.transcript())[0], "fable")
        self.assertEqual(fable_pick.transcript_turn(self.transcript(at=NOW))["ts"], NOW)

    def run_stop_hook(self, cfg):
        tr = self.transcript(effort="high")
        sent = []
        hook = json.dumps({"session_id": "s9", "transcript_path": str(tr)})
        with mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(self.dir)}), \
                mock.patch.object(turn_done_hook, "_config", lambda: cfg), \
                mock.patch.object(turn_done_hook, "post", lambda b: sent.append(b)), \
                mock.patch.object(sys, "stdin", mock.Mock(buffer=io.BytesIO(hook.encode("utf-8")))):
            turn_done_hook.main()
        return sent

    def test_stop_hook_sends_the_effort_only_with_the_switch_on(self):
        self.assertEqual(self.run_stop_hook({"code_tab": {"chip": True}}),
                         [{"session": "s9", "model": "claude-opus-5-5"}])
        self.assertEqual(self.run_stop_hook({"code_tab": {"chip": True}, **OFF}),
                         [{"session": "s9", "model": "claude-opus-5-5"}])
        sent = self.run_stop_hook({"code_tab": {"chip": True}, **ON})
        self.assertEqual(sent[0]["effort"], "high")


class ChatCaptureNote(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-fable-chat-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.learn = learning.Learning(self.dir / "learning.db", clock=lambda: NOW)

    def send(self, cfg, model="fable", turn="t"):
        b = {"surface": "web", "chat": turn * 64, "turn": turn * 64,
             "prompt": "Refactor this module so the retry queue drains in order.", "reply": "Done, here it is.",
             "context": "User: earlier\n\nClaude: ok", "model": model, "effort": "high", "attachments": [],
             "unread_attachments": False}
        return chat_capture.handle(b, self.dir, cfg, now=NOW, learn=self.learn, pick_fn=lambda r, c, t: "opus")

    def test_a_chat_turn_is_noted_only_with_the_switch_on(self):
        judge_on = {"judge": {"enabled": True, "inr_per_usd": 88, "window_days": 14, "week_total_inr": [500, 250]}}
        self.send({**judge_on, **OFF})
        self.assertFalse((self.dir / fable_pick.FILE).exists())
        self.send({**judge_on, **ON}, turn="u")
        led = fable_pick.load(self.dir)
        self.assertEqual(list(led["last"]), ["web"])
        self.assertEqual(next(iter(led["chats"].values()))["model"], "fable")


@unittest.skipUnless(shutil.which("node") or Path("/opt/node22/bin/node").exists(), "needs node")
class ExtensionText(unittest.TestCase):
    def test_logic_js_shows_the_reason_only_for_a_fable_pick(self):
        node = shutil.which("node") or "/opt/node22/bin/node"
        script = """
const L = require(process.argv[1]);
const cell = (m, e, rec) => ({model: m, effort: e, rec: rec, conf: 0.9, cost_inr: 1, cost_text: 'about Rs 1'});
const a = L.normalizePlan({rec: 'opus', grid: [cell('opus','high',false), cell('fable','high',true)],
  fable: {why: 'Fable suggested: Opus at High was tried in this chat and you marked it bad.'}});
const b = L.normalizePlan({rec: 'opus', grid: [cell('opus','high',true), cell('fable','high',false)],
  fable: {why: 'x'}});
console.log(JSON.stringify([a.fableWhy, b.fableWhy]));
"""
        out = subprocess.run([node, "-e", script, str(ROOT / "ext" / "logic.js")], capture_output=True, text=True,
                             timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        got = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertEqual(got, ["Fable suggested: Opus at High was tried in this chat and you marked it bad.", None])


if __name__ == "__main__":
    unittest.main()
