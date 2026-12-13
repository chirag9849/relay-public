"""handoff_hook.habits_note (13 Dec 2026): once per chat and again after each compaction, any model, counts only."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
import handoff_hook as H  # noqa: E402


class Habits(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        p = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(self.d)})
        p.start()
        self.addCleanup(p.stop)
        self.tp = self.d / "t.jsonl"
        self.tp.write_text('{"type":"user"}\n', encoding="utf-8")
        self.ev = {"prompt": "please change the timer", "session_id": "abc", "transcript_path": str(self.tp)}

    def add(self, line):
        with self.tp.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    def test_first_message_then_quiet_then_after_compaction(self):
        self.assertEqual(H.habits_note(self.ev, {}), H.HABITS)
        self.add('{"type":"assistant"}')
        self.assertIsNone(H.habits_note(self.ev, {}))
        self.add('{"type":"user","isCompactSummary": true,"message":{}}')
        self.assertEqual(H.habits_note(self.ev, {}), H.HABITS)
        self.add('{"type":"assistant"}')
        self.assertIsNone(H.habits_note(self.ev, {}))

    def test_state_holds_no_text_and_a_new_transcript_counts_as_new(self):
        H.habits_note(self.ev, {})
        state = json.loads((self.d / H.HABITS_DIR / "abc.json").read_text(encoding="utf-8"))
        self.assertEqual(set(state), {"offset"})
        self.tp.write_text("", encoding="utf-8")
        self.assertEqual(H.habits_note(self.ev, {}), H.HABITS)

    def test_skips(self):
        self.assertIsNone(H.habits_note({**self.ev, "prompt": "/compact"}, {}))
        self.assertIsNone(H.habits_note({**self.ev, "session_id": ""}, {}))
        self.assertIsNone(H.habits_note(self.ev, {"helpers": {"habits": False}}))
        self.assertEqual(H.habits_note({**self.ev, "session_id": "../x"}, {}), H.HABITS)
        self.assertTrue((self.d / H.HABITS_DIR / ".._x.json").is_file())   # no path outside the folder

    def test_old_state_files_are_pruned(self):
        f = self.d / H.HABITS_DIR / "old.json"
        f.parent.mkdir(parents=True)
        f.write_text('{"offset": 1}', encoding="utf-8")
        old = time.time() - (H.STATE_DAYS + 1) * 86400
        os.utime(f, (old, old))
        H.habits_note(self.ev, {})
        self.assertFalse(f.exists())

    def test_errors_fail_open(self):
        with mock.patch.object(H, "_data_dir", side_effect=RuntimeError("x")):
            self.assertIsNone(H.habits_note(self.ev, {}))

    def test_main_puts_it_first(self):
        ev = json.dumps(self.ev)
        fake_level = mock.Mock(read=lambda *a: None)
        with mock.patch.dict(sys.modules, {"level": fake_level}), \
                mock.patch("sys.stdin", mock.Mock(buffer=mock.Mock(read=lambda: ev.encode()))), \
                mock.patch.object(H, "offload_note", lambda *a: "OFFLOAD"), mock.patch("builtins.print") as pr:
            H.main()
        ctx = json.loads(pr.call_args[0][0])["hookSpecificOutput"]["additionalContext"]
        self.assertTrue(ctx.startswith(H.HABITS) and ctx.endswith("OFFLOAD"))


if __name__ == "__main__":
    unittest.main()
