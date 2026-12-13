import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import plugin_effects as PE  # noqa: E402

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
SECRET = "SECRET-WORDS-do-not-leak"


def iso(days_ago):
    return (NOW - timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")


def asst(mid, days_ago, **u):
    return {"type": "assistant", "timestamp": iso(days_ago),
            "message": {"id": mid, "content": [{"type": "text", "text": SECRET}], "usage": u}}


def hook(days_ago, text):
    return {"type": "attachment", "timestamp": iso(days_ago),
            "attachment": {"type": "hook_additional_context", "hookName": "SessionStart:startup", "content": text}}


def put(path, rows, age_days=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    t = (NOW - timedelta(days=age_days)).timestamp()
    os.utime(path, (t, t))


class Effects(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "projects"
        obs = self.root / "C--x-claude-mem-observer-sessions"
        # one observer session: 2 distinct turns (one streamed twice) in the window, 1 old turn
        put(obs / "o1.jsonl", [
            asst("a", 1, input_tokens=10, output_tokens=5, cache_read_input_tokens=100, cache_creation_input_tokens=7),
            asst("a", 1, input_tokens=10, output_tokens=6, cache_read_input_tokens=100, cache_creation_input_tokens=7),
            asst("b", 2, input_tokens=1, output_tokens=2, cache_read_input_tokens=3, cache_creation_input_tokens=4),
            asst("old", 30, input_tokens=999)], 1)
        put(obs / "o_old.jsonl", [asst("z", 40, input_tokens=999)], 40)
        proj = self.root / "C--work-app"
        put(proj / "c1.jsonl", [hook(1, "# claude-mem recent context " + "x" * 100), asst("q", 1, input_tokens=50)], 1)
        put(proj / "c2.jsonl", [hook(2, "claude-mem " + "y" * 300)], 2)
        put(proj / "c3.jsonl", [hook(3, "some other hook, nothing here")], 3)
        put(proj / "c_old.jsonl", [hook(40, "claude-mem " + "z" * 900)], 40)
        put(proj / "c1" / "subagents" / "s.jsonl", [asst("s", 1, input_tokens=1)], 1)

    def tearDown(self):
        self.tmp.cleanup()

    def test_counts(self):
        r = PE.measure(self.root, None, 7, NOW.timestamp())
        self.assertEqual(r["observer_sessions"], 1)
        self.assertEqual(r["observer_turns"], 2)
        self.assertEqual(r["observer_tokens"], {"input": 11, "output": 8, "cache_read": 103, "cache_write": 11})
        self.assertEqual(r["code_chats"], 3)          # c1, c2, c3; not the old one, not the helper
        self.assertEqual(r["start_note_chars"], round((len("# claude-mem recent context ") + 100 + len("claude-mem ") + 300) / 2))
        self.assertEqual(r["days"], 7)
        self.assertEqual(r["measured_at"], "2026-12-05")

    def test_no_note_is_null(self):
        for f in (self.root / "C--work-app").glob("c[123].jsonl"):
            f.write_text(json.dumps(asst("q", 1, input_tokens=1)) + "\n")
        self.assertIsNone(PE.measure(self.root, None, 7, NOW.timestamp())["start_note_chars"])

    def test_no_text_in_file(self):
        out = Path(self.tmp.name) / "d" / "plugin_effects.json"
        PE.write(out, self.root, 7, NOW.timestamp())
        raw = out.read_text()
        for bad in (SECRET, "claude-mem-observer", "work-app", "c1", ".jsonl", "xxxx"):
            self.assertNotIn(bad, raw)
        self.assertFalse(list(out.parent.glob("*.tmp")))
        for k, v in json.loads(raw).items():
            self.assertTrue(isinstance(v, (int, dict, str)) or v is None, k)

    def test_missing_folder_gives_zeros(self):
        r = PE.measure(Path(self.tmp.name) / "none", None, 7, NOW.timestamp())
        self.assertEqual((r["observer_sessions"], r["code_chats"], r["start_note_chars"]), (0, 0, None))

    def test_fail_open(self):
        orig = PE._read
        PE._read = lambda p: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            self.assertIsNone(PE.measure(self.root, None, 7, NOW.timestamp()))
            out = Path(self.tmp.name) / "x.json"
            self.assertIsNone(PE.write(out, self.root, 7, NOW.timestamp()))
            self.assertFalse(out.exists())
        finally:
            PE._read = orig
        bad = Path(self.tmp.name) / "file"
        bad.write_text("x")
        self.assertIsNone(PE.write(bad / "sub" / "o.json", self.root, 7, NOW.timestamp()))


if __name__ == "__main__":
    unittest.main()
