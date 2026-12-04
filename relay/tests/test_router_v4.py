"""Tests for the Relay v4 router work: the rebuilt Haiku router prompt (eval/build_smart_prompt.py), the in-memory
rule proposals (eval/router_v4_patches.py), the held-out check (eval/smart_heldout.py, dry run only) and the
measurement script. No network and no paid call: the dry run is checked to send nothing. Run from the relay folder:
    python -m unittest tests.test_router_v4 -v
"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "eval"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

if not (ROOT / "eval" / "build_smart_prompt.py").exists():
    raise unittest.SkipTest("needs relay/eval (owner's data, not in the repo)")

import build_smart_prompt as B  # noqa: E402
import learning  # noqa: E402
import router_v4_patches as P  # noqa: E402
import smart_heldout  # noqa: E402

PROMPT = ROOT / "context" / "smart_router_prompt.md"
LAST_ANSWER = re.compile(r"^\{.*\}$")


class TestPrompt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # rule 184: one hand-kept prompt for the owner and the friends (it no longer comes out of B.build())
        cls.text = PROMPT.read_text(encoding="utf-8")
        blocks = [b.split("\n", 1) for b in cls.text.split("\n\n") if b.startswith("[") and "\n{" in b]
        cls.items = [{**json.loads(b[1]), "first": b[0].startswith("[first"), "text": b[0].split("<<<", 1)[1][:-3]}
                     for b in blocks]

    def test_the_builder_never_writes_the_live_prompt(self):
        self.assertNotEqual(B.OUT.resolve(), PROMPT.resolve())

    def test_every_answer_is_valid_json_with_known_values(self):
        blocks = self.text.split("\n\n")
        answers = [b.split("\n", 1)[1] for b in blocks if b.startswith("[") and "\n{" in b]
        self.assertGreaterEqual(len(answers), 55)
        for a in answers:
            d = json.loads(a)
            self.assertIn(d["model"], ("haiku", "sonnet", "opus"))
            self.assertIn(d["effort"], ("low", "medium", "high", "xhigh"))
            self.assertLessEqual(len(d["why"].split()), 15, a)
            if d["model"] == "haiku":
                self.assertEqual(d["effort"], "low", a)      # the policy says haiku is always low

    def test_effort_is_spread_not_all_medium(self):
        seen = {(i["model"], i["effort"]) for i in self.items}
        for combo in B.QUOTAS:
            self.assertIn(combo, seen)
        high = sum(1 for i in self.items if i["model"] == "sonnet" and i["effort"] == "high")
        self.assertGreaterEqual(high, 8)
        xhigh = sum(1 for i in self.items if i["effort"] == "xhigh")
        self.assertLessEqual(xhigh, 4)                        # xhigh is rare

    def test_no_dashes_control_characters_or_links(self):
        self.assertNotIn(chr(0x2013), self.text)
        self.assertNotIn(chr(0x2014), self.text)
        self.assertEqual([c for c in self.text if ord(c) < 32 and c not in "\n\t"], [])
        self.assertNotRegex(self.text, r"https?://|@\S+\.\w{2,4}\b")

    def test_size_stays_near_the_old_prompt(self):
        self.assertGreater(len(self.text), 15_000)
        self.assertLess(len(self.text), 24_000)               # cache write cost grows with size

    def test_policy_has_effort_and_task_type_guidance(self):
        for phrase in ("haiku: always low", "Usual work", "xhigh is rare"):
            self.assertIn(phrase, self.text)

    def test_no_bare_follow_up_examples_for_big_models(self):
        for it in self.items:
            if it["model"] != "haiku" and not it["first"]:
                self.assertGreaterEqual(len(it["text"].split()), 8, it["text"])


class TestPatches(unittest.TestCase):
    NAMES = ("_effort_full", "_STAKES_RE", "looks_high_stakes")

    def setUp(self):
        self.saved = {n: getattr(learning, n) for n in self.NAMES}

    def tearDown(self):
        for n, v in self.saved.items():
            setattr(learning, n, v)
        learning.__dict__.pop("_orig_stakes_re", None)

    def test_minimal_caps_haiku_and_opus(self):
        P.apply(learning, mode="minimal")
        long_stuck = "it is still not working " + "word " * 80
        self.assertEqual(learning.effort_for("haiku", "debugging", long_stuck), "low")
        self.assertEqual(learning.effort_for("opus", "debugging", long_stuck), "high")
        self.assertEqual(learning.effort_for("sonnet", "debugging", long_stuck), "high")
        self.assertEqual(learning.effort_for("sonnet", "debugging", "check it"), "medium")
        self.assertEqual(learning.effort_for("sonnet", "chat", "yes"), "low")

    def test_minimal_never_gives_xhigh_for_opus_without_a_think_cue(self):
        P.apply(learning, mode="minimal")
        for cat in sorted(learning._HARD_TYPES):
            self.assertNotEqual(learning.effort_for("opus", cat, "still broken, " + "w " * 100), "xhigh")

    def test_full_mode_gives_deliverables_high_on_sonnet(self):
        P.apply(learning, mode="full")
        self.assertEqual(learning.effort_for("sonnet", "deliverable", "make a deck"), "high")
        self.assertEqual(learning.effort_for("sonnet", "finance_valuation", "what is wacc " * 3), "medium")
        self.assertEqual(learning.effort_for("haiku", "factual_qa", "what is x"), "low")

    def test_extra_stakes_words(self):
        # P2 was kept: learning.py itself now has these words, before and after the patch.
        self.assertTrue(learning.looks_high_stakes("please do my homework"))
        P.apply(learning)
        self.assertTrue(learning.looks_high_stakes("please do my homework"))
        self.assertTrue(learning.looks_high_stakes("I just got shortlisted for a role"))
        self.assertFalse(learning.looks_high_stakes("what is the capital of france"))
        self.assertTrue(learning.looks_high_stakes("write my cover letter"))    # the old words still work

    def test_apply_twice_is_stable(self):
        P.apply(learning)
        P.apply(learning)
        self.assertTrue(learning.looks_high_stakes("an homework question"))


class TestHeldOut(unittest.TestCase):
    def test_none_of_the_prompt_examples_are_held_out(self):
        _t, items = B.build()
        used = {(i["pool"], i["id"]) for i in items}
        rows = smart_heldout.held_out(150)
        self.assertEqual(len(rows), 150)
        for r in rows:
            pool = "hist" if r["set"] == "code" else "chat"
            self.assertNotIn((pool, r["id"]), used)
        self.assertGreaterEqual(sum(1 for r in rows if r["set"] == "code" and r["first"]), 10)

    def test_dry_run_sends_nothing(self):
        import smart_route
        with mock.patch.object(smart_route, "classify", side_effect=AssertionError("paid call")), \
                mock.patch.object(smart_route, "classify_ex", side_effect=AssertionError("paid call")):
            self.assertEqual(smart_heldout.main(["--n", "40"]), 0)


class TestFiles(unittest.TestCase):
    def test_no_dashes_or_control_characters_in_new_files(self):
        for p in (ROOT / "eval" / "router_v4_eval.py", ROOT / "eval" / "router_v4_patches.py",
                  ROOT / "eval" / "smart_heldout.py", ROOT / "eval" / "build_smart_prompt.py", Path(__file__)):
            text = p.read_text(encoding="utf-8")
            self.assertNotIn(chr(0x2013), text, p.name)
            self.assertNotIn(chr(0x2014), text, p.name)
            self.assertEqual([c for c in text if ord(c) < 32 and c not in "\n\r\t"], [], p.name)


if __name__ == "__main__":
    unittest.main()
