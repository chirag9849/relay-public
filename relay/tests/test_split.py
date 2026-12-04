"""Tests for the split advice (rule 77): an orchestrator plans and checks, cheaper helpers do independent
parts at once. Pure estimates, no network, temp folders only.
    python -m unittest tests.test_split -v
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock
from pathlib import Path

os.environ.setdefault("RELAY_NO_SMART", "1")
ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "hooks"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import orchestrate  # noqa: E402
import route_hook  # noqa: E402
from tests.test_hook import HookBase  # noqa: E402
from tests.test_server_v4 import V4Case  # noqa: E402

OPTS = {"haiku": {"conf": 0.70}, "sonnet": {"conf": 0.90}, "opus": {"conf": 0.95}}
FOUR = ("Fix these:\n1. the login test fails\n2. the logout button does nothing\n"
        "3. a typo in README.md\n4. slow search in api.py")


class TestCountParts(unittest.TestCase):
    def test_lists_files_and_each(self):
        self.assertEqual(orchestrate.count_parts(FOUR)[0], 4)
        self.assertEqual(orchestrate.count_parts("update a.py, b.py and c.ts")[0], 3)
        self.assertEqual(orchestrate.count_parts("translate each of these paragraphs")[0], 3)
        self.assertEqual(orchestrate.count_parts("fix the bug")[0], 0)
        self.assertEqual(orchestrate.count_parts("read these", files=5)[0], 5)

    def test_sequence_and_parallel_words(self):
        _, said, seq = orchestrate.count_parts("1. read a.py\n2. then change b.py based on that\n3. then test")
        self.assertTrue(seq)
        self.assertFalse(said)
        _, said, _ = orchestrate.count_parts("do these two in parallel: a and b")
        self.assertTrue(said)


class TestBulletsThatAreJobs(unittest.TestCase):
    def count(self, text):
        return orchestrate.count_parts(text)[0]

    def test_a_run_of_short_noun_bullets_is_one_part(self):
        fields = "- guests invited\n- accepted\n- turned down\n\n- weekly counter"
        self.assertEqual(self.count("The party page:\n" + fields), 1)
        text = ("- add a recipe page\n- fix the broken timer\n" + fields.replace("\n\n", "\n")
                + "\n- write the help text")
        self.assertEqual(self.count(text), 4)

    def test_another_line_or_a_job_ends_the_run(self):
        self.assertEqual(self.count("Page one:\n- title\n- price\nPage two:\n- colour\n- size"), 2)

    def test_job_bullets_each_count(self):
        for lines in (["Add a map", "please rename the menu", "can you also remove the banner"],
                      ["the home page should show opening hours", "the form must keep the typed name",
                       "the footer on the small screen needs to shrink"],
                      ["the signup form crashes", "the map does not load", "the bell is not working"],
                      ["Menu page: add a vegan filter", "**Fix** the footer", "[ ] update the logo"]):
            self.assertEqual(self.count("\n".join("- " + x for x in lines)), len(lines), lines)

    def test_a_verb_like_noun_late_in_a_field_is_not_a_job(self):
        self.assertEqual(self.count("- total of the last test\n- name on the export\n- date of review"), 1)

    def test_numbered_lists_and_file_names_count_as_before(self):
        self.assertEqual(self.count("1. title\n2. price\n3. colour"), 3)
        self.assertEqual(self.count("- a.py\n- b.py\n- c.py"), 3)

    def test_no_card_for_the_fields_of_one_page(self):
        self.assertIsNone(orchestrate.advise("Make a party page:\n- guests invited\n- accepted\n- turned down\n"
                                             "- weekly counter", "coding_agentic", OPTS, "opus", {}))


class TestResearchFirst(unittest.TestCase):
    JOBS = "\n- add a recipe page\n- add a shopping list\n- add a meal timer"

    def how(self, lead):
        return orchestrate.advise(lead + self.JOBS, "coding_agentic", OPTS, "opus", {})["how"]

    def test_research_or_a_base_to_compare_against_comes_first(self):
        for lead in ("What is the starting figure? Compare against it.",
                     "Research how other kitchen apps do this.",
                     "Find out which oven we own.",
                     "Set a baseline for load time.",
                     "Check the old layout before you build."):
            self.assertEqual(self.how(lead), orchestrate.FIRST + " " + orchestrate.HOW, lead)

    def test_several_real_questions_come_first(self):
        self.assertEqual(self.how("Which oven do we use? How long does it take to heat?"),
                         orchestrate.FIRST + " " + orchestrate.HOW)

    def test_no_extra_sentence_without_a_link(self):
        for lead in ("Why is cooking so hard?", "Can you do these? Could you do them today?", "Do these:",
                     "Add a compare button to the toolbar."):
            self.assertEqual(self.how(lead), orchestrate.HOW, lead)

    def test_no_extra_sentence_when_there_is_nothing_to_build(self):
        self.assertFalse(orchestrate.needs_answers_first("Which oven is it? How old is it?"))


class TestSameModelHelpers(unittest.TestCase):
    TWO = "Do these two in parallel:\n- add a recipe page\n- add a meal timer"

    def test_same_model_needs_three_parts_even_when_parallel_is_said(self):
        self.assertIsNone(orchestrate.advise(self.TWO, "coding_agentic", OPTS, "sonnet", {}))
        a = orchestrate.advise(self.TWO + "\n- add a shopping list", "coding_agentic", OPTS, "sonnet", {})
        self.assertEqual((a["parts"], a["orchestrator"], a["helper"]), (3, "sonnet", "sonnet"))

    def test_cheaper_helpers_keep_the_two_part_exception(self):
        self.assertEqual(orchestrate.advise(self.TWO, "coding_agentic", OPTS, "opus", {})["parts"], 2)


class TestAdvise(unittest.TestCase):
    def test_four_independent_parts_split_with_cheaper_helpers(self):
        a = orchestrate.advise(FOUR, "coding_agentic", OPTS, "opus", {"chat_tokens": 40_000})
        self.assertEqual((a["parts"], a["orchestrator"], a["helper"]), (4, "opus", "sonnet"))
        self.assertLess(a["split"]["seconds"], a["single"]["seconds"])
        self.assertGreaterEqual(a["speedup"], orchestrate.MIN_SPEEDUP)
        self.assertEqual(a["how"], orchestrate.HOW)
        self.assertEqual(a["where"], "code_tab")
        self.assertNotIn("—", a["text"] + a["how"])
        self.assertNotIn("–", a["text"] + a["how"])

    def test_the_wording_is_open_with_no_fixed_count_or_model(self):
        """Rule 121: Relay sees less than the chat does, so it asks for helpers and leaves the plan to Claude."""
        a = orchestrate.advise(FOUR, "coding_agentic", OPTS, "opus", {"chat_tokens": 40_000})
        seen = " ".join(a[k] for k in ("title", "gain", "adds", "text", "how"))
        self.assertIn("subagents", a["how"])
        self.assertIn("whichever models fit", a["how"])
        for fixed in ("Opus", "Sonnet", "Haiku", "Fable", "orchestrator", "independent parts", "separate jobs",
                      "times faster"):
            self.assertNotIn(fixed.lower(), seen.lower(), fixed)
        self.assertNotRegex(seen, r"\d")
        self.assertTrue(a["adds"].startswith("Adds: "), a["adds"])
        self.assertLessEqual(len(a["adds"]), 52)   # one line beside the button; a longer one gets cut off

    def test_the_added_text_carries_the_brief_and_the_test_rule(self):
        how = orchestrate.HOW.lower()
        for words in ("truly independent and each real work", "shared brief", "test once, twice at most"):
            self.assertIn(words, how)
        added = orchestrate.FIRST + " " + orchestrate.HOW
        self.assertNotRegex(added, r"\d|\b(?:Rs|minutes?|seconds?|Opus|Sonnet|Haiku|Fable)\b")
        self.assertNotRegex(added, "[\u2013\u2014]")
        self.assertLessEqual(len(added), 360)

    def test_relays_own_added_text_changes_nothing(self):
        """28 Nov: clicking "Add to my message" changed the suggestion, because Relay read its own sentences."""
        import learning
        import smart_route
        typed = "Please fix the login page so the button works again and the form keeps what I typed. " * 3
        for added in (typed + "\n\n" + orchestrate.HOW, typed + "\n\n" + orchestrate.FIRST + " " + orchestrate.HOW,
                      typed + " " + orchestrate.HOW.replace(" ", "\n", 3)):
            self.assertEqual(orchestrate.strip_added(added).split(), typed.split())
            self.assertEqual(learning.categorize(added), learning.categorize(typed))
            for m in ("haiku", "sonnet", "opus"):
                self.assertEqual(learning.effort_for(m, "coding_agentic", added),
                                 learning.effort_for(m, "coding_agentic", typed), m)
            self.assertIsNone(orchestrate.advise(added + "\n" + FOUR, "coding_agentic", OPTS, "opus",
                                                 {"chat_tokens": 40_000}))   # helpers are already asked for
        sent = []
        with mock.patch.dict(os.environ, {"RELAY_NO_SMART": ""}), mock.patch.object(smart_route, "_system_prompt", return_value="rules"),                 mock.patch.object(smart_route, "_request", side_effect=lambda o, c, s, user, *a: sent.append(user)):
            smart_route.classify(typed + "\n\n" + orchestrate.HOW, {}, {"smart_router": {"enabled": True}})
        self.assertEqual(len(sent), 1)
        self.assertNotIn("subagents", sent[0])
        self.assertEqual(orchestrate.strip_added(typed), typed)                # untouched without it
        self.assertEqual(orchestrate.strip_added(None), None)

    def test_the_router_does_not_see_the_added_text(self):
        import router_v5_wire
        seen = []

        def rag(text, ctx, config):
            seen.append(text)
            return {"model": "sonnet", "effort": "medium"}, None
        typed = "now also make the report table sort by date and keep the totals row at the bottom"
        router_v5_wire.refine(typed + "\n\n" + orchestrate.HOW, {"first": False, "surface": "code"}, "sonnet", OPTS,
                              {"router_v5": {"enabled": True, "code_followups": "rag"}}, rag_fn=rag)
        self.assertEqual([t.split() for t in seen], [typed.split()])

    def test_fable_orchestrator_saves_money(self):
        a = orchestrate.advise(FOUR, "coding_agentic", OPTS, "fable", {"chat_tokens": 40_000})
        self.assertGreater(a["saving_pct"], 0)

    def test_mechanical_work_gets_haiku_helpers(self):
        a = orchestrate.advise("translate each of these 3 paragraphs", "translate",
                               {"haiku": {"conf": 0.9}, "sonnet": {"conf": 0.95}}, "sonnet", {})
        self.assertEqual(a["helper"], "haiku")
        self.assertGreater(a["saving_pct"], 30)

    def test_no_split_when_it_would_not_help(self):
        self.assertIsNone(orchestrate.advise("fix the login bug", "coding_agentic", OPTS, "opus", {}))
        self.assertIsNone(orchestrate.advise("1. read a.py\n2. then change b.py based on that\n3. then run tests",
                                             "coding_agentic", OPTS, "opus", {}))
        self.assertIsNone(orchestrate.advise(FOUR, "chat", OPTS, "opus", {}))
        self.assertIsNone(orchestrate.advise(FOUR, "coding_agentic", OPTS, "haiku", {}))
        weak = {"haiku": {"conf": 0.4}, "sonnet": {"conf": 0.6}, "opus": {"conf": 0.9}}
        self.assertIsNone(orchestrate.advise(FOUR, "coding_agentic", weak, "opus", {}))

    def test_helpers_never_dearer_than_the_orchestrator(self):
        for rec in ("sonnet", "opus", "fable"):
            a = orchestrate.advise(FOUR, "coding_agentic", OPTS, rec, {})
            order = orchestrate.SPEED  # any fixed order of the families
            fams = ("haiku", "sonnet", "opus", "fable")
            self.assertLessEqual(fams.index(a["helper"]), fams.index(a["orchestrator"]), order)

    def test_bad_input_is_none(self):
        self.assertIsNone(orchestrate.advise(None, None, None, None, None, None))
        self.assertIsNone(orchestrate.advise(FOUR, "coding_agentic", {"sonnet": {"conf": "x"}}, "opus", {}))


class TestSplitInTheHook(HookBase):
    def test_the_note_carries_the_split_line(self):
        note = self.send("Build these for the app:\n1. a settings page in settings.py\n2. an export button in "
                         "export.py\n3. a dark theme in theme.css\n4. tests for each in tests.py")
        self.assertIn("Splits well (4 independent parts)", note)
        self.assertIn(orchestrate.HOW, note)

    def test_no_split_line_for_one_job_or_in_mode_claude(self):
        self.assertNotIn("Splits well", self.send("fix the failing login test in auth.py") or "")
        self.send("mode claude")
        self.assertNotIn("Splits well", self.send("Build these:\n1. a.py page\n2. b.py button\n3. c.css theme") or "")

    def test_split_line_text(self):
        self.assertEqual(route_hook.split_line(None), "")
        line = route_hook.split_line({"parts": 3, "how": "Split it.", "split": {"cost_inr": 5.0, "seconds": 60},
                                      "single": {"cost_inr": 9.0, "seconds": 150}})
        self.assertIn("Rs 5.0 and 60 s split", line)


class TestSplitInRoute(V4Case):
    def test_route_returns_split_advice(self):
        self.next_plan = dict(self.next_plan, options=dict(OPTS), rec="opus", category="coding_agentic")
        self.httpd.effort_ratings = {}
        _, _, body = self.post_json("/route", {"text": FOUR, "current": "opus", "chat_tokens": 40_000})
        self.assertEqual(body["split"]["parts"], 4)
        _, _, body = self.post_json("/route", {"text": "fix the bug", "current": "opus", "chat_tokens": 1000})
        self.assertIsNone(body["split"])


class TestFileRe(unittest.TestCase):
    def test_a_long_run_is_fast_and_names_still_count(self):
        import time

        def took(n):        # the best of three, so one busy moment on the machine does not count
            best = None
            for _ in range(3):
                t0 = time.perf_counter()
                orchestrate.FILE_RE.findall("a-" * n)
                orchestrate.FILE_RE.findall("a." * n)
                best = min(best or 1e9, time.perf_counter() - t0)
            return best
        # Twice the text must take about twice as long, not four times (runaway backtracking). A fixed 0.5 s limit
        # failed on GitHub's slower Intel Mac (1.1 s, 2 Dec 2026) while the growth there was still straight.
        small, big = took(2500), took(5000)
        self.assertLess(big, 3 * small + 0.01, (small, big))
        self.assertLess(big, 5.0)
        self.assertEqual([m.group(0) for m in orchestrate.FILE_RE.finditer("edit src/app.py and README.md")],
                         ["src/app.py", "README.md"])


if __name__ == "__main__":
    unittest.main()
