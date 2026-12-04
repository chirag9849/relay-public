"""Tests for tools/check_handoff.py (the split of RULES.md / PROGRESS.md loses nothing)."""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "check_handoff.py"
spec = importlib.util.spec_from_file_location("check_handoff", SCRIPT)
ch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ch)

OLD_RULES = """# Rules

## Owner's rules

1. **Always ask first.** He said "never act on my real data" in passing.
2. **Be brief.** "keep every answer short and plain" (2026-11-27)

## Prompt log

- 2026-11-27 10:00: "please make the files shorter", done.
"""
OLD_PROGRESS = """# Progress

## Right now

- Server runs on 8765.

## Finished earlier

- Built the thing.
  Tested it twice.
"""
NEW_RULES = """# Rules

## Owner's rules

1. **Always ask first.** He said "never act on my real data" in passing.
2. **Be brief.** "keep every answer short and plain" (2026-11-27)
"""
NEW_PROGRESS = """# Progress

## Right now

- Server runs on 8765.
"""
LOG = """# Log

## Prompt log

- 2026-11-27 10:00: "please make the files shorter",
  done.

## Progress history

## Finished earlier

- Built the thing.
  Tested it twice.
"""


class CheckHandoff(unittest.TestCase):
    def test_check_handoff_passes_when_moved_to_log(self):
        self.assertEqual(ch.check(OLD_RULES, OLD_PROGRESS, NEW_RULES, NEW_PROGRESS, LOG), [])

    def test_check_handoff_detects_missing_rule(self):
        new = NEW_RULES.replace("2. **Be brief.**", "**Be brief.**")
        problems = ch.check(OLD_RULES, OLD_PROGRESS, new, NEW_PROGRESS, LOG)
        self.assertTrue(any("rule 2" in p for p in problems), problems)

    def test_check_handoff_detects_missing_quote(self):
        new = NEW_RULES.replace("never act on my real data", "never act on real data")
        problems = ch.check(OLD_RULES, OLD_PROGRESS, new, NEW_PROGRESS, LOG)
        self.assertTrue(any("never act on my real data" in p for p in problems), problems)

    def test_check_handoff_detects_missing_progress_line(self):
        log = LOG.replace("Tested it twice.", "")
        problems = ch.check(OLD_RULES, OLD_PROGRESS, NEW_RULES, NEW_PROGRESS, log)
        self.assertTrue(any("Tested it twice" in p for p in problems), problems)

    def test_short_quotes_are_ignored(self):
        old = OLD_RULES + '\n3. **Short.** He said "ok go" once.\n'
        new = NEW_RULES + "\n3. **Short.** He said it once.\n"
        self.assertEqual(ch.check(old, OLD_PROGRESS, new, NEW_PROGRESS, LOG), [])

    def test_command_line_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for name, text in (("or", OLD_RULES), ("op", OLD_PROGRESS), ("nr", NEW_RULES),
                               ("np", NEW_PROGRESS), ("log", LOG)):
                p = Path(d) / f"{name}.md"
                p.write_text(text, encoding="utf-8")
                paths.append(str(p))
            env = dict(os.environ, PYTHONIOENCODING="utf-8")
            ok = subprocess.run([sys.executable, "-I", str(SCRIPT), *paths],
                                capture_output=True, text=True, env=env)
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            Path(paths[4]).write_text("# Log\n", encoding="utf-8")
            bad = subprocess.run([sys.executable, "-I", str(SCRIPT), *paths],
                                 capture_output=True, text=True, env=env)
            self.assertEqual(bad.returncode, 1, bad.stdout)


if __name__ == "__main__":
    unittest.main()
