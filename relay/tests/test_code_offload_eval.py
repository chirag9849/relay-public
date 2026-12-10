"""The code_piece evaluation script (eval/code_offload_eval.py): the baseline's money cap with a fake client, the screen
and the child runner. No network, no keys, no live data. eval/ is private, so a copy without it skips."""
from __future__ import annotations

import shutil
import sys
import unittest
from pathlib import Path

EVAL = Path(__file__).resolve().parent.parent / "eval"
if str(EVAL) not in sys.path:
    sys.path.insert(0, str(EVAL))
try:
    import code_offload_eval as ev
except ImportError:
    ev = None


def client(out_tokens, calls):
    def post(payload, key):
        calls.append(payload)
        return {"content": [{"type": "text", "text": "x"}], "usage": {"input_tokens": 100, "output_tokens": out_tokens}}
    return post


@unittest.skipIf(ev is None, "no eval folder in this copy")
class TestCap(unittest.TestCase):
    def test_stops_before_the_cap(self):
        calls = []
        base = ev.Baseline("k", 0.30, client=client(ev.BASE_MAX_TOKENS, calls))
        got = [base.ask("s", "u")["status"] for _ in range(10)]
        self.assertEqual(got[-1], "capped")
        self.assertEqual(got.count("ok"), len(calls))
        self.assertLessEqual(base.spent, 0.30)

    def test_never_above_the_hard_cap(self):
        self.assertEqual(ev.Baseline("k", 99, client=client(1, [])).cap, 1.50)
        self.assertEqual(ev.Baseline("k", float("nan"), client=client(1, [])).cap, 0.0)

    def test_failure_and_missing_usage_count_the_worst_case(self):
        def boom(payload, key):
            raise OSError("down")
        for post in (boom, lambda p, k: {"content": []}):
            base = ev.Baseline("k", 1.0, client=post)
            base.ask("s", "u")
            self.assertAlmostEqual(base.spent, base.worst_usd(2))


@unittest.skipIf(ev is None, "no eval folder in this copy")
class TestContainment(unittest.TestCase):
    def test_screen_refuses(self):
        for code in ("import os", "import socket", "import subprocess", "open('x')", "from typing import sys",
                     "x = ().__class__", "eval('1')"):
            self.assertIsNotNone(ev.screen("python", code), code)
        for code in ("require('fs')", "process.exit()", "fetch('x')", "({}).constructor", "import('fs')"):
            self.assertIsNotNone(ev.screen("javascript", code), code)

    def test_python_runner(self):
        code = "def f():\n    return 1\n"
        self.assertEqual(ev.run_hidden("python", code, "assert f() == 1\n"), ("pass", ""))
        self.assertEqual(ev.run_hidden("python", code, "assert f() == 2\n")[0], "fail")
        self.assertEqual(ev.run_hidden("python", "raise SystemExit(0)\n", "assert True\n")[0], "fail")
        got = ev.run_hidden("python", "import os\nos.system('echo x')\n", "assert True\n")   # past the screen
        self.assertIn("blocked", got[1])

    @unittest.skipUnless(shutil.which("node"), "node not found")
    def test_javascript_runner(self):
        code = "function f() { return 1; }\nmodule.exports = { f };\n"
        self.assertEqual(ev.run_hidden("javascript", code, "assert.strictEqual(module.exports.f(), 1);\n"), ("pass", ""))
        self.assertEqual(ev.run_hidden("javascript", code, "assert.strictEqual(module.exports.f(), 2);\n")[0], "fail")


if __name__ == "__main__":
    unittest.main()
