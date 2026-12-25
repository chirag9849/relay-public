import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
import handoff_hook as H  # noqa: E402

YES = {"level": 2, "specified": True, "big": True, "risky": False}
MSG = "Add a CSV export to the report page with these columns: date, client, amount, tax; dates as ISO, amounts with 2 decimals."


class Handoff(unittest.TestCase):
    def run_it(self, msg=MSG, got=YES, config=None, model="claude-opus-5-5"):
        self.calls = 0

        def read(text, case, cfg):
            self.calls += 1
            return got
        return H.decide({"prompt": msg}, config or {}, read, case=lambda e, t: None, model=model)[0]

    def test_long_checkable_work_on_opus_gets_the_note(self):
        self.assertEqual(self.run_it(got={**YES, "specified": False}), H.NOTE)
        self.assertEqual(self.run_it(), H.NOTE)

    def test_unknown_model_gets_it_too(self):
        self.assertEqual(self.run_it(model=""), H.NOTE)

    def test_open_risky_small_or_unread_work_does_not(self):
        for k, v in (("big", False), ("risky", True), ("risky", None)):
            self.assertIsNone(self.run_it(got={**YES, k: v}), k)
        self.assertIsNone(self.run_it(got=None))

    def test_a_log_that_cannot_be_written_does_not_stop_the_note(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"RELAY_DATA_DIR": os.path.join(os.path.dirname(__file__), "no", "such", "dir")}):
            H._log({"a": 1})

    def test_injected_text_is_not_a_message(self):
        for head in ("Stop hook feedback: ", "Caveat: ", "This session is being continued ", "> "):
            self.assertIsNone(self.run_it(head + "x" * 200))

    def test_level_3_gets_the_bar_not_the_handoff(self):
        self.assertEqual(self.run_it(got={**YES, "level": 3}), H.BAR)
        self.assertIsNone(self.run_it(got={**YES, "level": 3}, config={"helpers": {"bar": False}}))

    def test_not_asked_when_it_cannot_apply(self):
        for kw in ({"model": "claude-sonnet-5-5"}, {"msg": "yes, go on"}, {"msg": MSG + " Use Opus for it."},
                   {"msg": MSG + " Don't use any subagents."}, {"msg": MSG + " Do it yourself."}, {"msg": "/loop " + MSG},
                   {"config": {"helpers": {"handoff": False}}}):
            self.assertIsNone(self.run_it(**kw), kw)
            self.assertEqual(self.calls, 0, kw)

    def test_reminders_are_not_his_words(self):
        self.assertIsNone(self.run_it(msg="ok<system-reminder>" + MSG + "</system-reminder>"))
        self.assertEqual(self.calls, 0)

    def test_note_leaves_the_plan_to_claude(self):
        self.assertIn("your call", H.NOTE)


class PastedText(unittest.TestCase):
    """A message that begins with pasted text ("<pasted_content ...>") is his own message: route_hook always read it as
    one, this hook skipped it like a slash command, so no level, hand-off, habits or offload note came (21 Dec 2026)."""
    MSG = ('<pasted_content id="ab12">\nThe weekly export stops half way and the totals are wrong.\n</pasted_content>\n'
           "Please find the cause in the export code, fix it everywhere and run the tests.")

    def test_the_level_is_read_and_the_note_is_given(self):
        seen = []
        read = lambda t, c, cfg: seen.append(t) or {"level": 1, "specified": False, "big": True, "risky": False}  # noqa: E731
        note, _ = H.decide({"prompt": self.MSG}, {}, read, case=lambda *a: None, model="claude-opus-5-6")
        self.assertEqual((note, len(seen)), (H.NOTE, 1))

    def test_the_offload_and_habits_notes_are_given(self):
        import offload
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"RELAY_DATA_DIR": d}), \
                mock.patch.object(offload, "hint", lambda *a, **k: "NOTE"):
            self.assertEqual(H.offload_note({"prompt": self.MSG}), "NOTE")
            self.assertEqual(H.habits_note({"prompt": self.MSG, "session_id": "s"}, {}), H.HABITS)

    def test_the_apps_own_blocks_are_still_skipped(self):
        for text in ("<task-notification>" + "x" * 80, "<command-name>/compact</command-name>" + "x" * 80):
            self.assertEqual(H.decide({"prompt": text}, {}, lambda *a: self.fail("read"), model="opus"), (None, None))
            self.assertIsNone(H.offload_note({"prompt": text}))
            self.assertIsNone(H.habits_note({"prompt": text, "session_id": "s"}, {}))


if __name__ == "__main__":
    unittest.main()
