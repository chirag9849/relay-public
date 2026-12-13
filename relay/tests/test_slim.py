"""relay slim: preview changes nothing, --apply moves notes word for word with a backup, --undo restores."""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout

import slim

NOTE_A = ("- `pkg/alpha.py`: the alpha module reads the queue, keeps the last ten entries, retries a failed read once "
          "after half a second and logs one line per retry. Tests: `tests/test_alpha.py`. It never writes to the queue "
          "and never blocks the caller for more than two seconds, whatever happens upstream of it.")
NOTE_B = ("  - `beta.run` (sub-note): beta starts its own thread, polls every two seconds and stops on the event "
          "named in its config. It keeps no state on disk and leaves nothing running when the process ends. "
          "A longer explanation that pushes this note well above the minimum size, so that it is worth moving out.")
DOC = "\n".join([
    "# Project", "", "## Read this first", "",
    "- Never delete `pkg/alpha.py` data. " + "x" * 400, "",
    "## Layout", "", NOTE_A, "- `pkg/gamma.py`: short.", "- Parent bullet naming `pkg/alpha.py` " + "y" * 300,
    NOTE_B, "- A long note naming no file at all. " + "z" * 400, "",
    "## Testing", "", "- Run `tests/test_alpha.py` like this. " + "w" * 400, ""])
FILES = ["pkg/alpha.py", "pkg/beta.py", "pkg/gamma.py", "tests/test_alpha.py", "CLAUDE.md"]


class SlimTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        for f in FILES:
            os.makedirs(os.path.join(self.d, os.path.dirname(f)), exist_ok=True)
            open(os.path.join(self.d, f), "w").write("")
        open(os.path.join(self.d, "CLAUDE.md"), "w", encoding="utf-8").write(DOC)

    def read(self, *p):
        return open(os.path.join(self.d, *p), encoding="utf-8").read()

    def test_preview_changes_nothing_and_picks_only_long_module_notes(self):
        p = slim.plan(self.d)
        names = [m["name"] for m in p["moves"]]
        self.assertEqual(names, ["alpha.md", "beta.md"])          # not: rules section, short, parent, no file, testing
        self.assertEqual(self.read("CLAUDE.md"), DOC)
        self.assertFalse(os.path.exists(os.path.join(self.d, slim.RULES_DIR)))
        self.assertEqual(slim._rebuild(p["chunks"], []), DOC)     # the parser keeps the text exactly

    def test_apply_moves_word_for_word_and_undo_restores(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(slim.cli(self.d, do_apply=True), 0)
        new = self.read("CLAUDE.md")
        self.assertIn(slim.INTRO_MARK, new)
        self.assertNotIn("keeps the last ten entries", new)
        self.assertIn("-> `.claude/rules/slim/alpha.md`", new)
        self.assertIn("  - `beta.run` (sub-note) -> `.claude/rules/slim/beta.md`", new)
        rule = self.read(slim.RULES_DIR, "alpha.md")
        self.assertTrue(rule.startswith('---\npaths:\n  - "pkg/alpha.py"\n  - "tests/test_alpha.py"\n---\n'))
        self.assertIn(NOTE_A, rule)
        self.assertIn('  - "pkg/beta.py"', self.read(slim.RULES_DIR, "beta.md"))
        self.assertIn(NOTE_B.strip(), self.read(slim.RULES_DIR, "beta.md"))
        self.assertEqual(self.read(slim.RULES_DIR, slim.BACKUP), DOC)
        self.assertIn("already slimmed", slim.plan(self.d)["error"])
        with redirect_stdout(io.StringIO()):
            self.assertEqual(slim.cli(self.d, do_undo=True), 0)
        self.assertEqual(self.read("CLAUDE.md"), DOC)
        self.assertFalse(os.path.exists(os.path.join(self.d, slim.RULES_DIR)))

    def test_refuses_when_a_line_would_be_lost(self):
        p = slim.plan(self.d)
        self.assertEqual(slim.lost_lines(p["text"], p["new_text"], []) != [], True)   # without the rule files: lost
        rules = [slim._rule_text(p["chunks"][m["i"]], m) for m in p["moves"]]
        self.assertEqual(slim.lost_lines(p["text"], p["new_text"], rules), [])

    def test_existing_rule_file_is_never_overwritten(self):
        os.makedirs(os.path.join(self.d, slim.RULES_DIR))
        open(os.path.join(self.d, slim.RULES_DIR, "alpha.md"), "w").write("mine")
        r = slim.apply(self.d)
        self.assertIn("already exist", r["error"])
        self.assertEqual(self.read("CLAUDE.md"), DOC)
        self.assertEqual(self.read(slim.RULES_DIR, "alpha.md"), "mine")

    def test_no_claude_md_and_nothing_to_undo(self):
        e = tempfile.mkdtemp()
        self.assertIn("no CLAUDE.md", slim.plan(e)["error"])
        self.assertIn("nothing to undo", slim.undo(e)["error"])

    def test_option_text_is_two_lines(self):
        self.assertEqual(len(slim.OPTION_TEXT.split("\n")), 2)
        out = io.StringIO()
        with redirect_stdout(out):
            slim.cli(self.d)
        self.assertTrue(out.getvalue().startswith(slim.OPTION_TEXT))
        self.assertIn("Nothing changed", out.getvalue())


if __name__ == "__main__":
    unittest.main()
