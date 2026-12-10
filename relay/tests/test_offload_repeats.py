"""Repeated text sent once on the free path (owner's yes, 3 Dec 2026; audit wave 3, 4 Dec 2026). offload.py
leave_out_repeats: an exact repeat of whole paragraphs, 400 characters or more, becomes one line naming the earlier
copy's line numbers; the result must fill back to the original exactly. The privacy gate reads the whole text first.
Made-up text only, a fake HTTP server, a temp data folder."""
from __future__ import annotations

import json
import random
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (str(ROOT), str(ROOT / "hooks")):
    if p not in sys.path:
        sys.path.insert(0, p)

import offload  # noqa: E402
from tests.test_offload import Base, completion  # noqa: E402

WORDS = ("alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa quebec "
         "romeo sierra tango uniform victor whiskey xray yankee zulu").split()


def block(tag: str, lines: int = 12) -> str:
    return "\n".join(f"{tag} step {WORDS[i % len(WORDS)]} failed while reading the widget table" for i in range(lines))


LOG = block("worker")
TASK = f"Explain this error and why it happens twice:\n\n{LOG}\n\nThe job was started again and printed:\n\n{LOG}\n\nWhat is wrong?"


class LeaveOutTests(unittest.TestCase):
    def test_a_repeat_is_sent_once_and_fills_back_exactly(self):
        sent, counts = offload.leave_out_repeats(TASK)
        self.assertEqual(counts["blocks"], 1)
        self.assertEqual(counts["lines"], 12)
        self.assertEqual(counts["chars"], len(TASK) - len(sent))
        self.assertEqual(sent.count(LOG), 1)                     # the earlier copy is whole
        self.assertIn("[Relay: 12 repeated lines left out here.", sent)
        self.assertIn("lines 3 to 14 of this message", sent)
        self.assertEqual(offload.expand_repeats(sent), TASK)
        self.assertTrue(sent.endswith("What is wrong?"))         # the request itself is untouched

    def test_nothing_repeated_or_too_short_goes_whole(self):
        for text in (f"Explain:\n\n{block('a')}\n\nand\n\n{block('b')}",
                     f"Explain:\n\n{block('a', 3)}\n\nagain\n\n{block('a', 3)}",       # under 400 characters
                     ""):
            sent, counts = offload.leave_out_repeats(text)
            self.assertIs(sent, text)
            self.assertEqual(counts, {"blocks": 0, "lines": 0, "chars": 0})

    def test_a_near_repeat_keeps_both_copies(self):
        changed = LOG.replace("worker step charlie", "worker step CHARLIE")
        text = f"Explain:\n\n{LOG}\n\nthen\n\n{changed}"
        self.assertIs(offload.leave_out_repeats(text)[0], text)

    def test_an_odd_code_fence_is_never_cut(self):
        text = f"Explain:\n\n```\n{LOG}\n\nend\n```\n\nagain:\n\n```\n{LOG}\n\nend 2\n```"
        sent, _ = offload.leave_out_repeats(text)
        self.assertEqual(sent.count("```"), text.count("```"))
        self.assertEqual(offload.expand_repeats(sent), text)

    def test_text_that_already_has_a_mark_goes_whole(self):
        text = TASK + "\n\n[Relay: 3 repeated lines left out here.]"
        self.assertIs(offload.leave_out_repeats(text)[0], text)

    def test_several_paragraphs_in_a_row_become_one_line(self):
        a, b = block("first", 6), block("second", 6)
        text = f"Summarize:\n\n{a}\n\n{b}\n\nsaid again:\n\n{a}\n\n{b}\n\ndone"
        sent, counts = offload.leave_out_repeats(text)
        self.assertEqual(counts["blocks"], 1)
        self.assertEqual(counts["lines"], 13)                    # 6 + the blank line + 6
        self.assertEqual(offload.expand_repeats(sent), text)

    def test_windows_line_ends_and_hindi_fill_back(self):
        hindi = "\r\n".join(f"काम {w} रुका क्योंकि "
                            f"टेबल नहीं मिली" for w in WORDS[:14])
        text = f"Explain:\r\n\r\n{hindi}\r\n\r\nagain\r\n\r\n{hindi}\r\n\r\nwhy"
        sent, counts = offload.leave_out_repeats(text)
        self.assertEqual(counts["blocks"], 1)
        self.assertEqual(offload.expand_repeats(sent), text)

    def test_random_pastes_always_fill_back(self):
        rnd = random.Random(4)
        pool = [block(f"p{i}", rnd.randint(2, 14)) for i in range(6)] + ["short note", "", "  "]
        for _ in range(200):
            text = "Summarize:\n\n" + "\n\n".join(rnd.choice(pool) for _ in range(rnd.randint(1, 9)))
            sent, counts = offload.leave_out_repeats(text, rnd.choice((100, 400, 800)))
            self.assertEqual(offload.expand_repeats(sent), text)
            self.assertEqual(counts["chars"], len(text) - len(sent))

    def test_an_error_inside_sends_the_text_whole(self):
        with mock.patch.object(offload, "_leave_out_repeats", side_effect=RuntimeError("boom")):
            self.assertEqual(offload.leave_out_repeats(TASK), (TASK, {"blocks": 0, "lines": 0, "chars": 0}))


class GateFirstTests(unittest.TestCase):
    def test_the_gate_reads_the_whole_text_before_any_trim(self):
        seen = []
        real = offload.gate

        def spy(task, *a, **k):
            seen.append(task)
            return real(task, *a, **k)
        with mock.patch.object(offload, "gate", spy):
            repeats = {"min_chars": 400}
            ok, why, messages, ticket = offload.gated_messages(TASK, repeats=repeats)
        self.assertTrue(ok, why)
        self.assertEqual(seen, [TASK])
        self.assertEqual(repeats["blocks"], 1)
        self.assertEqual(messages[-1]["content"].count(LOG), 1)

    def test_a_refusal_in_the_repeated_block_still_refuses(self):
        def refuse_widget(text):
            return ["made-up private word"] if text.count("widget table") >= 24 else []
        ok, _, messages, _ = offload.gated_messages(TASK, sensitive_check=refuse_widget, repeats={"min_chars": 400})
        self.assertFalse(ok)
        self.assertIsNone(messages)

    def test_the_ticket_covers_the_trimmed_messages_only(self):
        ok, _, messages, ticket = offload.gated_messages(TASK, repeats={"min_chars": 400})
        self.assertTrue(ok)
        self.assertEqual(ticket, offload._issue(messages))
        whole = [messages[0], {"role": "user", "content": TASK}]
        with self.assertRaises(offload.GateRefused):
            offload.send(ticket, whole, {"name": "x"}, {"id": "m"}, "k", 10, 1, caller=lambda *a: {"text": ""})

    def test_without_repeats_the_message_is_as_before(self):
        ok, _, messages, _ = offload.gated_messages(TASK)
        self.assertEqual(messages[-1]["content"], TASK)


class RunTests(Base):
    def sent_user(self):
        return self.chat_reqs()[-1]["body"]["messages"][-1]["content"]

    def test_explain_error_task_goes_trimmed_and_logs_counts_only(self):
        self.srv.on("pa", "chat", completion("the worker step reads the widget table before it exists"))
        res = self.off().run({"task": TASK, "public_ok": True})
        self.assertTrue(res["offloaded"], res)
        self.assertEqual(res["kind"], "explain_error")
        self.assertEqual(self.sent_user().count(LOG), 1)
        self.assertEqual(offload.expand_repeats(self.sent_user()), TASK)
        self.assertEqual(res["repeats_left_out"]["blocks"], 1)
        row = self.store._exec("SELECT * FROM offload WHERE id=?", (res["offload_id"],), fetch=True)[0]
        self.assertIn("1 repeat(s) left out", " ".join(str(v) for v in row))
        self.assertNotIn("widget", json.dumps(row))             # no task text in the log

    def test_the_switch_off_sends_it_whole(self):
        self.srv.on("pa", "chat", completion("the worker step reads the widget table before it exists"))
        cfg = dict(self.cfg, offload={**self.cfg["offload"], "repeats_once": False})
        res = self.off(cfg).run({"task": TASK, "public_ok": True})
        self.assertTrue(res["offloaded"], res)
        self.assertEqual(self.sent_user(), TASK)
        self.assertEqual(res["repeats_left_out"], {"blocks": 0, "lines": 0, "chars": 0})

    def test_a_conversion_always_sees_every_copy(self):
        self.srv.on("pa", "chat", completion("[]"))
        task = f"Convert these rows to JSON:\n\n{LOG}\n\n{LOG}"
        res = self.off().run({"task": task, "public_ok": True})
        self.assertEqual(res["kind"], "convert")
        self.assertEqual(self.sent_user(), task)

    def test_the_public_check_reads_the_whole_text(self):
        seen = []
        import offload_gate as og
        real = og.public_problem

        def spy(text):
            seen.append(text)
            return real(text)
        self.srv.on("pa", "chat", completion("the worker step reads the widget table before it exists"))
        with mock.patch.object(og, "public_problem", spy):
            self.off().run({"task": TASK, "public_ok": True})
        self.assertTrue(seen)
        self.assertTrue(all(t.count(LOG) == 2 for t in seen))


if __name__ == "__main__":
    unittest.main()
