"""The visible notice (13 Dec 2026): a request answered by a free model says so in the tool result, with the kind,
provider, model, an estimated rupee saving and today's count. No task text and no answer text in the line.
Fake HTTP server only, temp data folder."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (str(ROOT), str(ROOT / "hooks")):
    if p not in sys.path:
        sys.path.insert(0, p)

import offload  # noqa: E402
from tests.test_offload import Base, TASK, completion  # noqa: E402


class NoticeLine(unittest.TestCase):
    def test_line_has_provider_kind_and_rupees_only(self):
        res = {"offloaded": True, "label": "Groq", "provider": "groq", "model": "gpt-oss-120b", "kind": "code_piece",
               "lines": 84, "saved_inr": 1.234, "today_done": 3, "result": "SECRET ANSWER BODY"}
        line = offload.notice_line(res)
        self.assertIn("Sent to a free model (Groq gpt-oss-120b)", line)
        self.assertIn("code_piece, 84 lines", line)
        self.assertIn("Rs 1.23", line)
        self.assertIn("Today: 3 tasks went to free models.", line)
        self.assertNotIn("SECRET", line)

    def test_missing_fields_do_not_raise(self):
        line = offload.notice_line({"offloaded": True})
        self.assertIn("Sent to a free model", line)
        self.assertIn("Rs 0.00", line)
        self.assertNotIn("Today", line)

    def test_one_task_is_singular(self):
        self.assertIn("1 task went", offload.notice_line({"today_done": 1}))


class NoticeInResult(Base):
    def test_single_result_starts_with_notice_and_counts_today(self):
        self.srv.default("pa", "chat", completion("hello world"))
        text, err = offload.tool_offload({"task": TASK, "public_ok": True}, lambda: self.off())
        self.assertFalse(err)
        self.assertTrue(text.startswith("[Relay notice] Sent to a free model ("), text[:120])
        self.assertIn("Today: 1 task went to free models.", text)
        self.assertIn("Start your reply to the user", text)
        text2, _ = offload.tool_offload({"task": TASK, "public_ok": True}, lambda: self.off())
        self.assertIn("Today: 2 tasks went to free models.", text2)

    def test_notice_line_holds_no_task_text(self):
        self.srv.default("pa", "chat", completion("the answer text"))
        res = self.off().run({"task": TASK, "public_ok": True})
        self.assertTrue(res["offloaded"])
        line = offload.notice_line(res)
        self.assertNotIn("the answer text", line)
        self.assertNotIn(TASK[:30], line)

    def test_batch_lists_one_notice_per_done_task(self):
        self.srv.default("pa", "chat", completion("ok"))
        text, err = offload.tool_offload({"tasks": [{"task": TASK, "public_ok": True},
                                                    {"task": TASK, "public_ok": True}]}, lambda: self.off())
        self.assertFalse(err)
        self.assertEqual(text.count("Sent to a free model"), 2)
        self.assertEqual(text.count("Start your reply to the user"), 1)

    def test_a_refused_task_has_no_notice(self):
        text = offload.format_result({"offloaded": False, "reason": "off"})
        self.assertNotIn("Sent to a free model", text)

    def test_the_store_keeps_counts_not_text(self):
        self.srv.default("pa", "chat", completion("zzz-answer-zzz"))
        self.off().run({"task": TASK, "public_ok": True})
        n = self.store.summary(offload.ist_day(self.clock()))["done"]
        self.assertEqual(n, 1)
        raw = self.store.path.read_bytes()
        self.assertNotIn(b"zzz-answer-zzz", raw)


if __name__ == "__main__":
    unittest.main()
