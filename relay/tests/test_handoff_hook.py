import sys
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
