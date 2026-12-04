"""The offload answer check (4 Dec 2026): an answer that brings in a number, a link, an email address or a name the
task did not have is not returned as good; Claude is told to do the task itself. Made-up text, a fake caller."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import offload  # noqa: E402
import relay as relay_core  # noqa: E402

AC = offload.answer_check


class Pure(unittest.TestCase):
    def test_invented_number(self):
        src = "Summarise: the shop sold 40 apples and 12 pears on Monday."
        self.assertIsNone(AC(src, "The shop sold 40 apples and 12 pears.", "summarize"))
        self.assertEqual(AC(src, "The shop sold 45 apples.", "summarize"), "a number the task did not have")
        self.assertEqual(AC(src, "Sales were 3.5 times higher.", "summarize"), "a number the task did not have")

    def test_number_forms_that_are_the_same(self):
        src = "Convert to JSON: qty 1,200 price 9.50 count fifteen, twenty five left"
        self.assertIsNone(AC(src, '{"qty": 1200, "price": 9.5, "count": 15, "left": 25}', "convert"))
        self.assertIsNone(AC(src, '{"qty": 1200, "id": 7}', "convert"))          # one digit is not flagged

    def test_invented_link_and_email(self):
        src = "Rewrite: see the docs at https://example.org/a for help."
        self.assertIsNone(AC(src, "For help, read https://example.org/a.", "rewrite"))
        self.assertEqual(AC(src, "Read https://evil.example/x for help.", "rewrite"), "a link the task did not have")
        self.assertEqual(AC("Rewrite: write to the team.", "Write to help@example.com.", "rewrite"),
                         "an email address the task did not have")

    def test_invented_name_only_for_summaries_rewrites_extracts(self):
        src = "Summarise: the meeting moved to next week and the budget was approved."
        self.assertEqual(AC(src, "The meeting, led by Zorvath, moved.", "summarize"), "a name the task did not have")
        self.assertIsNone(AC(src, "The meeting moved. The budget was approved.", "summarize"))
        self.assertIsNone(AC("Translate to French: hello", "bonjour Zorvath", "translate"))

    def test_other_kinds_and_empty_are_not_checked(self):
        self.assertIsNone(AC("Write a regex for ISO dates", r"^\d{4}-\d{2}-\d{2}$", "regex"))
        self.assertIsNone(AC("Write a function that adds 2 numbers", "def add(a, b): return a + b  # 1234", "code"))
        self.assertIsNone(AC("Convert to JSON: a", "", "convert"))

    def test_reason_never_echoes_the_answer(self):
        why = AC("Summarise: x", "SECRETWORD 98765", "summarize")
        self.assertNotIn("98765", why)
        self.assertNotIn("SECRETWORD", why)


class Runner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        p = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": self.tmp.name})
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(offload, "_paused", return_value=False)
        q.start()
        self.addCleanup(q.stop)

    def off(self, answers, **over):
        provs = [{"name": n, "base_url": f"http://127.0.0.1:9/{n}", "key_env": "K", "no_training": True,
                  "models": [{"id": n + "-m", "context_tokens": 32000, "strength": "strong"}]} for n in ("pa", "pb")]
        cfg = {"router": {}, "offload": {"enabled": True, "privacy": "loose", "catalog": False, "providers": provs,
                                         **over}}
        it = iter(answers)

        def caller(prov, model, key, messages, *a):
            return {"text": next(it), "finish": "stop", "headers": {}, "in_tokens": 5, "out_tokens": 5}
        return offload.Offloader(cfg, usage=relay_core.Usage(self.dir / "usage.db"), key_lookup={"K": "fake"}.get,
                                 store=offload.Store(self.dir / "offload.db"), caller=caller)

    TASK = "Summarise: the shop sold 40 apples and 12 pears on Monday."

    def test_bad_answer_retried_on_the_next_provider(self):
        res = self.off(["The shop sold 45 apples.", "The shop sold 40 apples and 12 pears."]).run({"task": self.TASK})
        self.assertTrue(res["offloaded"], res)
        self.assertEqual(res["provider"], "pb")
        self.assertIn("answer check", res["checks_passed"])
        self.assertIn("answer check: a number the task did not have", " ".join(res["attempts"]))

    def test_every_answer_bad_goes_back_to_claude(self):
        res = self.off(["Sold 45.", "Sold 46."]).run({"task": self.TASK})
        self.assertFalse(res["offloaded"])
        text = offload.format_result(res)
        self.assertIn("not offloaded", text)
        self.assertIn("Do it yourself", text)
        self.assertNotIn("45", res["reason"])

    def test_switch_off(self):
        res = self.off(["The shop sold 45 apples."], answer_check=False).run({"task": self.TASK})
        self.assertTrue(res["offloaded"], res)
        self.assertNotIn("answer check", res["checks_passed"])

    def test_shipped_config_has_it_on(self):
        import json
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertIs(offload.settings(cfg)["answer_check"], True)


if __name__ == "__main__":
    unittest.main()
