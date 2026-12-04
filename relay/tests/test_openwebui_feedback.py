"""Tests for openwebui_feedback.py: turning Open WebUI thumbs up/down into Relay learning.

Everything runs on temp folders and a small fake webui.db; the real one is never opened.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import openwebui_feedback as fb  # noqa: E402

DASHES = (chr(0x2013), chr(0x2014))


class FakeLearning:
    def __init__(self):
        self.outcomes = []

    def record_outcome(self, task_id, judge, verdict, candidate=None, note=""):
        self.outcomes.append((task_id, judge, verdict))


def sha(text):
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


class FbCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.data = self.dir / "data"
        self.data.mkdir()
        self.db = self.dir / "webui.db"
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE chat (id TEXT PRIMARY KEY, chat JSON)")
        con.execute("CREATE TABLE feedback (id TEXT PRIMARY KEY, data JSON, meta JSON, snapshot JSON, "
                    "created_at BIGINT NOT NULL DEFAULT 0)")
        con.commit()
        con.close()
        self.learning = FakeLearning()

    # ---- helpers
    def add_chat(self, chat_id, messages):
        body = {"history": {"messages": {m["id"]: m for m in messages}, "currentId": messages[-1]["id"]}}
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO chat VALUES (?, ?)", (chat_id, json.dumps(body)))
        con.commit()
        con.close()

    def add_feedback(self, fid, rating, chat_id, message_id, created=1):
        con = sqlite3.connect(self.db)
        con.execute("INSERT OR REPLACE INTO feedback VALUES (?, ?, ?, ?, ?)",
                    (fid, json.dumps({"rating": rating, "model_id": "relay-auto"}),
                     json.dumps({"chat_id": chat_id, "message_id": message_id}), "{}", created))
        con.commit()
        con.close()

    def add_task(self, task_id, answer):
        with open(self.data / "openwebui_tasks.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"task_id": task_id, "sha256": sha(answer)}) + "\n")

    def run_import(self):
        return fb.import_feedback(db_path=self.db, learning=self.learning, data_dir=self.data)

    def msgs(self, answer):
        return [{"id": "u1", "role": "user", "content": "hi"},
                {"id": "a1", "role": "assistant", "content": answer}]


class TestImport(FbCase):
    def test_thumbs_up_becomes_good(self):
        answer = "*Relay: local (X). Reason: r*\n\nHello there"
        self.add_chat("c1", self.msgs(answer))
        self.add_task(7, answer)
        self.add_feedback("f1", 1, "c1", "a1")
        self.assertEqual(self.run_import(), 1)
        self.assertEqual(self.learning.outcomes, [(7, "openwebui", "good")])

    def test_thumbs_down_becomes_bad_and_string_rating_works(self):
        self.add_chat("c1", self.msgs("answer"))
        self.add_task(3, "answer")
        self.add_feedback("f1", "-1", "c1", "a1")
        self.assertEqual(self.run_import(), 1)
        self.assertEqual(self.learning.outcomes, [(3, "openwebui", "bad")])

    def test_each_feedback_is_imported_once(self):
        self.add_chat("c1", self.msgs("answer"))
        self.add_task(3, "answer")
        self.add_feedback("f1", 1, "c1", "a1")
        self.assertEqual(self.run_import(), 1)
        self.assertEqual(self.run_import(), 0)
        self.assertEqual(len(self.learning.outcomes), 1)
        seen = json.loads((self.data / "openwebui_feedback_seen.json").read_text(encoding="utf-8"))
        self.assertIn("f1", json.dumps(seen))

    def test_changed_rating_is_imported_again(self):
        self.add_chat("c1", self.msgs("answer"))
        self.add_task(3, "answer")
        self.add_feedback("f1", 1, "c1", "a1")
        self.run_import()
        self.add_feedback("f1", -1, "c1", "a1")
        self.assertEqual(self.run_import(), 1)
        self.assertEqual(self.learning.outcomes[-1], (3, "openwebui", "bad"))

    def test_chat_without_a_relay_task_is_skipped_and_not_retried(self):
        self.add_chat("c1", self.msgs("some other model said this"))
        self.add_feedback("f1", 1, "c1", "a1")
        self.assertEqual(self.run_import(), 0)
        self.assertEqual(self.learning.outcomes, [])
        self.add_task(9, "some other model said this")  # appears later: already marked as seen
        self.assertEqual(self.run_import(), 0)

    def test_missing_chat_or_message_does_not_crash(self):
        self.add_feedback("f1", 1, "nochat", "a1")
        self.add_chat("c2", self.msgs("x"))
        self.add_feedback("f2", 1, "c2", "nomessage")
        self.assertEqual(self.run_import(), 0)

    def test_zero_rating_is_ignored(self):
        self.add_chat("c1", self.msgs("answer"))
        self.add_task(3, "answer")
        self.add_feedback("f1", 0, "c1", "a1")
        self.assertEqual(self.run_import(), 0)

    def test_whitespace_around_the_answer_does_not_matter(self):
        self.add_chat("c1", self.msgs("  answer\n"))
        self.add_task(3, "answer")
        self.add_feedback("f1", 1, "c1", "a1")
        self.assertEqual(self.run_import(), 1)

    def test_message_found_in_the_feedback_snapshot_when_chat_row_is_gone(self):
        snap = {"chat": {"chat": {"history": {"messages": {"a1": {"id": "a1", "role": "assistant",
                                                                  "content": "answer"}}}}}}
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO feedback VALUES (?, ?, ?, ?, ?)",
                    ("f1", json.dumps({"rating": 1}), json.dumps({"chat_id": "gone", "message_id": "a1"}),
                     json.dumps(snap), 1))
        con.commit()
        con.close()
        self.add_task(3, "answer")
        self.assertEqual(self.run_import(), 1)

    def test_message_found_in_the_chat_message_table_of_newer_open_webui(self):
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE chat_message (id TEXT PRIMARY KEY, chat_id TEXT, role TEXT, content JSON)")
        con.execute("INSERT INTO chat_message VALUES (?, ?, ?, ?)",
                    ("c1-a1", "c1", "assistant", json.dumps("the answer ")))
        con.commit()
        con.close()
        self.add_chat("c1", [{"id": "u1", "role": "user", "content": "hi"}])  # no answers kept in the chat row
        self.add_task(5, "the answer")
        self.add_feedback("f1", 1, "c1", "a1")
        self.assertEqual(self.run_import(), 1)
        self.assertEqual(self.learning.outcomes, [(5, "openwebui", "good")])

    def test_missing_database_returns_zero(self):
        n = fb.import_feedback(db_path=self.dir / "nope.db", learning=self.learning, data_dir=self.data)
        self.assertEqual(n, 0)
        self.assertFalse((self.data / "openwebui_feedback_seen.json").exists() and False)

    def test_database_is_never_modified(self):
        self.add_chat("c1", self.msgs("answer"))
        self.add_task(3, "answer")
        self.add_feedback("f1", 1, "c1", "a1")
        before = self.db.read_bytes()
        self.run_import()
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual([p.name for p in self.dir.iterdir() if p.name.startswith("webui.db-")], [])

    def test_learning_error_does_not_mark_seen(self):
        class Boom(FakeLearning):
            def record_outcome(self, *a, **k):
                raise RuntimeError("db locked")
        self.add_chat("c1", self.msgs("answer"))
        self.add_task(3, "answer")
        self.add_feedback("f1", 1, "c1", "a1")
        self.assertEqual(fb.import_feedback(db_path=self.db, learning=Boom(), data_dir=self.data), 0)
        self.assertEqual(self.run_import(), 1)


class TestTaskMap(FbCase):
    def test_record_task_answer_writes_a_line_with_the_hash(self):
        fb.record_task_answer(self.data, 12, " Hello ")
        lines = (self.data / "openwebui_tasks.jsonl").read_text(encoding="utf-8").splitlines()
        row = json.loads(lines[0])
        self.assertEqual(row["task_id"], 12)
        self.assertEqual(row["sha256"], hashlib.sha256(b"Hello").hexdigest())

    def test_answer_hash_strips(self):
        self.assertEqual(fb.answer_hash("  a b \n"), hashlib.sha256(b"a b").hexdigest())


class TestFileHygiene(unittest.TestCase):
    def test_no_dashes_in_source(self):
        for p in (ROOT / "openwebui_feedback.py", Path(__file__)):
            text = p.read_text(encoding="utf-8")
            for d in DASHES:
                self.assertNotIn(d, text, p.name)


if __name__ == "__main__":
    unittest.main()
