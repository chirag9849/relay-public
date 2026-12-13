"""eval/free_answer_replay.py (rule 237) on made-up messages: the counts, the report holds no text, --dry-run asks
nothing, --answer uses a fake caller and a fake judge. No network, no key (tests/__init__.py removes every *_API_KEY).
Skips where the owner's eval/ folder is not present."""
import importlib.util
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import learning
import pick_record
import relay as relay_core
from tests.test_offload import make_cfg

RELAY = Path(__file__).resolve().parent.parent
SCRIPT = RELAY / "eval" / "free_answer_replay.py"
BASE = time.time() - 3 * 86400


def _load():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("free_answer_replay_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# every text is invented: (text, model used, expected kind or refusal code)
CHATS = [
    ("Translate to Hindi: good morning, how are you today", "sonnet", "translate"),
    ("What does amortisation mean?", "opus", "define"),
    ("Rewrite this more politely: send me the report by tomorrow or we will have a problem", "opus", "rewrite"),
    ("Turn these notes into bullet points: buy milk, call the bank, book tickets, pay rent", "haiku", "format"),
    ("Write a python function that reverses a linked list", "sonnet", "code"),
    ("Should I join Goldman or McKinsey after my MBA", "opus", "judgement"),
    ("Give me ten names for a coffee shop", "sonnet", "brainstorm"),
    ("My salary is Rs 85,000 a month, how much income tax do I pay", "sonnet", None),   # never read
]
CODE = "Explain the difference between TCP and UDP in a couple of lines"


class FakeSources:
    def __init__(self, sessions):
        self.sessions = sessions

    def code_jobs(self, session):
        return self.sessions.get(session, [])

    def chat_text(self, capture):
        return None

    def price(self, model, requests):
        per = {"haiku": 0.5, "sonnet": 10.0, "opus": 20.0}[model]
        return sum(u["output_tokens"] for u in requests.values()) * per / 1e6

    def excluded_sessions(self):
        return set()

    def private(self, text):
        return "/alpha-mode" in text

    def private_session(self, session):
        return False


class Caller:
    def __init__(self, verdict="PASS"):
        self.calls, self.verdict = [], verdict

    def __call__(self, prov, model, key, messages, max_tokens, timeout, url=None):
        system = messages[0]["content"] if messages[0]["role"] == "system" else ""
        judge = system.startswith("You check")
        self.calls.append("judge" if judge else "answer")
        text = (self.verdict + " it does what was asked.") if judge else "A tidy made-up answer."
        return {"text": text, "finish": "stop", "in_tokens": 30, "out_tokens": 8}


class NoCaller:
    def __call__(self, *a, **k):
        raise AssertionError("a provider was called")


@unittest.skipUnless(SCRIPT.exists(), "needs relay/eval/free_answer_replay.py (the owner's eval folder)")
class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.r = _load()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        self.clock = [BASE]
        learn = learning.Learning(self.d / "learning.db", clock=lambda: self.clock[0])
        later = []
        for i, (text, used, _want) in enumerate(CHATS):
            self.clock[0] += 3600
            tid = learn.log_task("chat-web", "explain_concept", None, "ask", "", session=f"chat-{i}", words=9,
                                 effort="medium")
            learn.update_task(tid, model=f"claude-{used}-5-5")
            pick_record.record(learn, tid, "extension", used, "medium", shown=True, source="sender")
            later.append(json.dumps({"task": tid, "ts": self.clock[0], "case": {"text": text, "context": ""}}))
        (self.d / "later_turns.jsonl").write_text("\n".join(later) + "\n", encoding="utf-8")
        self.clock[0] += 60
        tid = learn.log_task("claude-code", "explain_concept", None, "ask", CODE, session="s1")
        pick_record.record(learn, tid, "code", "sonnet", "medium", shown=True, source="mod")
        self.sources = FakeSources({"s1": [{"prompts": [CODE], "model": "claude-sonnet-5-5", "effort": "medium",
                                            "requests": {"m1": {"output_tokens": 1000}}}]})
        self.cfg = make_cfg("http://127.0.0.1:9")
        self.cfg["offload"]["privacy"] = "loose"
        self.cfg["api_budget"] = {"inr_per_usd": 88}
        self.now = self.clock[0] + 600
        p = mock.patch("offload_plan.owners_copy", return_value=True)
        p.start()
        self.addCleanup(p.stop)

    def go(self, argv, caller=None):
        return self.r.run(self.r.parse_args(argv), ddir=self.d, sources=self.sources, cfg=self.cfg, now=self.now,
                          usage=relay_core.Usage(self.d / "usage.db"), key_lookup=lambda env: "k-" + env,
                          caller=caller or NoCaller(), answers={})

    def report(self):
        return (self.d / self.r.REPORT_NAME).read_text(encoding="utf-8")

    def assert_no_text(self, blob):
        for text, _u, _w in CHATS:
            self.assertNotIn(text, blob)
        for words in ("amortisation", "Goldman", "linked list", "coffee shop", "85,000", "good morning", "buy milk",
                      "TCP and UDP"):
            self.assertNotIn(words, blob)

    def test_counts_by_kind_model_and_reason(self):
        res = self.go(["--dry-run"])
        self.assertEqual(res["messages"], len(CHATS) + 1)
        self.assertEqual(res["never_read"], 1)
        self.assertEqual((res["chat"], res["code"]), (len(CHATS) - 1, 1))
        want = [w for _t, _u, w in CHATS if w in ("translate", "define", "rewrite", "format")]
        self.assertEqual(res["eligible"], len(want))
        self.assertEqual(res["kinds"], {k: 1 for k in want})
        self.assertEqual(res["reasons"], {"code": 1, "judgement": 1, "brainstorm": 1})
        self.assertGreater(res["inr_eligible"], 0)
        self.assertLess(res["inr_eligible"], res["inr_all"])
        report = self.report()
        self.assertIn("## Eligible by kind", report)
        self.assertIn("| opus | 3 | 2 |", report)
        self.assertIn("## Levers", report)
        self.assertIn("1 of 1 Code messages", report)
        self.assert_no_text(report)
        self.assert_no_text(json.dumps(res))

    def test_dry_run_asks_nothing(self):
        res = self.go(["--dry-run", "--answer", "10"])
        self.assertEqual(res["would_answer"], 4)
        self.assertNotIn("answer", res)
        self.assertFalse((self.d / "free_answer.db").exists())

    def test_answer_and_judge_with_a_fake_caller(self):
        caller = Caller("PASS")
        res = self.go(["--answer", "3"], caller)
        self.assertEqual(res["answer"]["tried"], 3)
        self.assertEqual((res["answer"]["answered"], res["answer"]["judged"], res["answer"]["pass"]), (3, 3, 3))
        self.assertEqual(caller.calls.count("answer"), 3)
        self.assertEqual(caller.calls.count("judge"), 3)
        report = self.report()
        self.assertIn("Pass share: **100%**", report)
        self.assert_no_text(report)
        self.assertFalse((self.d / "free_answer.db").exists())       # the replay never writes his store

    def test_fail_verdicts_and_a_paused_pc(self):
        res = self.go(["--answer", "2"], Caller("FAIL"))
        self.assertEqual((res["answer"]["pass"], res["answer"]["fail"]), (0, 2))
        import pause
        with mock.patch.object(pause, "is_paused", return_value=True):
            with self.assertRaises(self.r.tl.Stop):
                self.go(["--answer", "2"], NoCaller())

    def test_main_reports_a_missing_store_without_text(self):
        empty = tempfile.TemporaryDirectory()
        self.addCleanup(empty.cleanup)
        with mock.patch.object(self.r.tl, "data_dir", return_value=Path(empty.name)), \
                mock.patch("builtins.print") as out:
            self.assertEqual(self.r.main(["--dry-run"]), 2)
        self.assertIn("no_learning_db", out.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
