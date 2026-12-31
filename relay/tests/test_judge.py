"""Tests for what is left of judge.py: the shown-pick record, reading a turn and the server
Worker. Each test gets its own data folder (RELAY_DATA_DIR) and learning.db, so nothing touches relay/data."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import budget  # noqa: E402
import judge  # noqa: E402
import learning  # noqa: E402

NOW = 1_795_800_000.0

CFG = {"judge": {"enabled": True}}


def line(kind, content, **kw):
    role = "assistant" if kind == "assistant" else "user"
    msg = {"role": role, "content": content}
    if role == "assistant":
        msg["model"] = kw.pop("model", "claude-sonnet-5-5")
    return json.dumps({"type": kind, "message": msg, **kw})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self._env = os.environ.get("RELAY_DATA_DIR")
        os.environ["RELAY_DATA_DIR"] = str(self.dir)
        # the owner's switch reads on (learning_switch.py)
        (self.dir / "learning_switch.json").write_text(json.dumps({"state": "on"}), encoding="utf-8")
        self.learn = learning.Learning(self.dir / "learning.db", clock=lambda: NOW)

    def tearDown(self):
        if self._env is None:
            os.environ.pop("RELAY_DATA_DIR", None)
        else:
            os.environ["RELAY_DATA_DIR"] = self._env
        self.tmp.cleanup()

    def task(self, category="debugging", session="s1", sensitive=False, prompt="explain the queue"):
        return self.learn.log_task("claude-code", category, "sonnet", "ask", prompt, session=session,
                                   sensitive=sensitive)

    def outcomes(self):
        return self.learn._exec("SELECT task_id, judge, verdict, candidate FROM outcomes", fetch=True)


class WorkerTests(Base):
    def test_stats_pass_runs_every_interval(self):
        w = judge.Worker(self.dir, lambda: self.learn, lambda: CFG)
        with mock.patch("msg_stats.update") as heavy:
            for after, rounds in ((0, 1), (30, 1), (660, 2)):
                w.tick(CFG, now=NOW + after)
                self.assertEqual(heavy.call_count, rounds, after)

    def test_a_switched_off_relay_runs_no_round(self):
        for reason, rounds in (("cancelled", 0), (None, 1)):
            w = judge.Worker(self.dir, lambda: self.learn, lambda: CFG, gate=lambda r=reason: r)
            with mock.patch("learning_switch.refresh"), mock.patch.object(w, "tick") as tick,                     mock.patch.object(w.stop, "wait", side_effect=[False, True]):
                w.run()
            self.assertEqual(tick.call_count, rounds, reason)

    def test_waiting_chat_text_is_purged_while_relay_is_switched_off(self):
        # a cancelled invite skips every round, and /chat_turn is locked too: only run() can still delete (bug hunt 4)
        d = self.dir / "chat_turns"
        d.mkdir()
        (d / "old.json").write_text(json.dumps({"ts": 1.0, "prompt": "ZEBRA"}), encoding="utf-8")
        w = judge.Worker(self.dir, lambda: self.learn, lambda: CFG, gate=lambda: "cancelled")
        with mock.patch.object(w, "tick") as tick, mock.patch.object(w.stop, "wait", side_effect=[False, True]):
            w.run()
        self.assertEqual(tick.call_count, 0)
        self.assertEqual(list(d.glob("*")), [])

class BudgetPoolTests(Base):
    def test_router_and_judge_caps_are_separate(self):
        budget.record(2.0, "smart_route", now=NOW)          # Rs 176 router
        budget.record(3.0, "judge-compare", now=NOW)        # Rs 264 judge
        self.assertAlmostEqual(budget.month_spend_inr(NOW), 176.0, places=6)
        self.assertAlmostEqual(budget.month_spend_inr(NOW, pool="judge"), 264.0, places=6)
        self.assertTrue(budget.can_spend(1.0, NOW, cfg={"monthly_inr": 300}))       # 176 + 88 <= 300
        self.assertTrue(budget.can_spend(2.5, NOW, cfg={"monthly_inr": 500}, pool="judge"))   # 264 + 220 <= 500
        self.assertFalse(budget.can_spend(3.0, NOW, cfg={"monthly_inr": 500}, pool="judge"))

    def test_judge_cap_read_from_config_judge_section(self):
        self.assertEqual(budget.settings({"monthly_inr": 500}, pool="judge")["monthly_inr"], 500.0)


class ShownPickTests(Base):
    PROMPT = "Why does the parser  drop the last line?"

    def test_the_chip_answer_is_found_by_the_same_text_on_the_same_surface_in_time(self):
        judge.note_shown(self.dir, "Why does the parser drop\nthe last line?", "haiku", "code", NOW - 100)
        self.assertEqual(judge.shown_pick(self.dir, self.PROMPT, ("code",), NOW), "haiku")
        self.assertIsNone(judge.shown_pick(self.dir, self.PROMPT, ("desktop",), NOW))
        self.assertIsNone(judge.shown_pick(self.dir, "Another message", ("code",), NOW))
        self.assertIsNone(judge.shown_pick(self.dir, self.PROMPT, ("code",), NOW + 7200))
        self.assertIsNone(judge.shown_pick(self.dir, self.PROMPT, ("code",), NOW - 1000))
        judge.note_shown(self.dir, self.PROMPT, "opus", "code", NOW - 50)            # the later answer was on screen
        self.assertEqual(judge.shown_pick(self.dir, self.PROMPT, ("code",), NOW), "opus")
        self.assertNotIn("parser", (self.dir / judge.SHOWN_NAME).read_text(encoding="utf-8"))

    def test_the_list_is_capped_and_a_missing_pick_is_not_kept(self):
        judge.note_shown(self.dir, "x", None, "code", NOW)
        self.assertFalse((self.dir / judge.SHOWN_NAME).exists())
        with mock.patch.object(judge, "SHOWN_MAX", 3):
            for i in range(5):
                judge.note_shown(self.dir, f"m{i}", "sonnet", "code", NOW)
        self.assertEqual(len(json.loads((self.dir / judge.SHOWN_NAME).read_text(encoding="utf-8"))), 3)

    def test_recorded_pick_first_then_the_chip_else_unknown(self):
        judge.note_shown(self.dir, "m", "haiku", "code", NOW)
        self.assertEqual(judge.code_pick(self.dir, "opus", "m", NOW), ("opus", "hook"))
        self.assertEqual(judge.code_pick(self.dir, None, "m", NOW), ("haiku", "chip"))
        self.assertEqual(judge.code_pick(self.dir, None, "other", NOW), (None, None))
        with open(self.dir / "v5_routes.jsonl", "a", encoding="utf-8") as f:      # worked out as the message was sent
            for row in ({"task": 7, "surface": "code", "rec": "sonnet"}, {"task": 8, "surface": "extension", "rec": "haiku"}):
                f.write(json.dumps(row) + chr(10))
        self.assertEqual(judge.code_pick(self.dir, None, "other", NOW, 7), ("sonnet", "route"))
        self.assertEqual(judge.code_pick(self.dir, None, "other", NOW, 8), (None, None))       # not a Code tab route
        self.assertEqual(judge.code_pick(self.dir, "opus", "other", NOW, 7), ("opus", "hook"))
        self.assertEqual(judge.code_pick(self.dir, None, "m", NOW, 7), ("haiku", "chip"))     # what he saw comes first

    def test_a_kept_model_is_read_before_rec(self):
        with open(self.dir / "v5_routes.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"task": 9, "surface": "code", "rec": "opus", "kept_model": "sonnet"}) + chr(10))
            f.write(json.dumps({"task": 10, "surface": "code", "rec": "haiku", "kept_model": "fable"}) + chr(10))
        self.assertEqual(judge.code_pick(self.dir, None, "other", NOW, 9), ("sonnet", "route"))
        self.assertEqual(judge.code_pick(self.dir, None, "other", NOW, 10), ("haiku", "route"))   # not a family: rec stands

    def test_pasted_chars_is_kept_in_the_row_only_when_above_zero(self):
        judge.note_shown(self.dir, "first message", "haiku", "code", NOW, pasted_chars=1234)
        judge.note_shown(self.dir, "second message", "sonnet", "code", NOW)
        rows = json.loads((self.dir / judge.SHOWN_NAME).read_text(encoding="utf-8"))
        self.assertEqual(rows[0]["pasted_chars"], 1234)
        self.assertNotIn("pasted_chars", rows[1])

class KeptRowsTests(Base):
    def test_the_picks_shown_are_not_parsed_again_until_the_file_changes(self):
        judge.note_shown(self.dir, "one", "haiku", "code", NOW)
        with mock.patch.object(judge.json, "loads", side_effect=AssertionError("parsed again")):
            judge.note_shown(self.dir, "two", "opus", "code", NOW)
            self.assertEqual(judge.shown_pick(self.dir, "one", ("code",), NOW), "haiku")
        judge._shown_rows(self.dir).clear()                         # a caller's own list
        p = self.dir / judge.SHOWN_NAME
        self.assertEqual(judge._shown_rows(self.dir), json.loads(p.read_text(encoding="utf-8")))
        p.write_text("[]", encoding="utf-8")                       # another program wrote it
        self.assertEqual(judge._shown_rows(self.dir), [])




class TypedTextTests(Base):
    NOTE = "<system-reminder>\nappnote\n</system-reminder>"
    PASTE = '<pasted_content id="1">\nline one\n</pasted_content id="1">\nwhy does this fail?'

    def test_it_reads_messages_as_the_routing_hook_does(self):
        sys.path.insert(0, str(ROOT / "hooks"))
        import route_hook
        self.assertEqual(judge.APP_NOTES_RE.pattern, route_hook.APP_NOTES_RE.pattern)
        for t in ("Fix it", self.PASTE, self.NOTE + "\n" + self.PASTE, self.NOTE + self.NOTE + " Fix it", self.NOTE):
            self.assertEqual(judge.typed_text(t), route_hook.typed_text(t), t)
        for meta in ("<command-name>/x</command-name>", "[SYSTEM] note", "  "):
            self.assertEqual(judge.typed_text(meta), "", meta)


if __name__ == "__main__":
    unittest.main()
