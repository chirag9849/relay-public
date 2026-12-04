"""The one-week Haiku-first helper test (haiku_helpers.py + hooks/agent_model_hook.py, owner 4 Dec 2026).
Temp folders and fakes only: no network, no key, no API call."""
from __future__ import annotations

import datetime as dt
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "hooks"))

import agent_model_hook as h  # noqa: E402
import haiku_helpers as H  # noqa: E402

CFG = {"haiku_helpers": {"enabled": True, "days": 7}}
BRIEF = ("In /tmp/proj, rename the function fetch_rows to load_rows in pkg/store.py and every caller.\n"
         "CHECK: python3 -m unittest discover -s tests must pass and grep -r fetch_rows finds nothing.")


def ts(day: dt.date, hour: int = 12) -> float:
    return dt.datetime(day.year, day.month, day.day, hour, tzinfo=H.IST).timestamp()


DAY = dt.date(2026, 12, 5)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="haiku-helpers-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        p = mock.patch.dict("os.environ", {"RELAY_DATA_DIR": str(self.dir)})
        p.start()
        self.addCleanup(p.stop)
        self.home = self.dir / "home"
        (self.home / ".claude" / "agents").mkdir(parents=True)
        p = mock.patch("os.path.expanduser", lambda s: str(self.home) if s == "~" else s)
        p.start()
        self.addCleanup(p.stop)
        self.tp = str(self.dir / "t.jsonl")
        Path(self.tp).write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "go"}}) + "\n",
                                 encoding="utf-8")

    def event(self, **ti):
        ti.setdefault("prompt", BRIEF)
        ti.setdefault("subagent_type", "general-purpose")
        return {"tool_name": "Agent", "tool_input": ti, "transcript_path": self.tp, "session_id": "s"}


class Briefs(Base):
    def test_clear_brief_with_its_own_check(self):
        self.assertEqual(H.clear_with_check(BRIEF), (True, ""))
        for p in ("Count the ERROR lines in logs/app.log. The answer must be a single number.\nVerify: grep -c ERROR",
                  "Convert data/orders.csv to JSON.\nDone when: python3 check.py prints OK",
                  "Fix test_wrong in tests/test_store.py; the tests must pass after the change."):
            self.assertTrue(H.clear_with_check(p)[0], p)

    def test_no_check_risky_careful_long_or_empty(self):
        self.assertEqual(H.clear_with_check("Look around the repo and tell me what you think"), (False, "no_check"))
        self.assertEqual(H.clear_with_check(BRIEF + "\nThen deploy it to production."), (False, "risky"))
        self.assertEqual(H.clear_with_check(BRIEF, "delete old rows"), (False, "risky"))
        self.assertEqual(H.clear_with_check("Think carefully. " + BRIEF), (False, "asks_care"))
        self.assertEqual(H.clear_with_check(BRIEF + " x" * 4000), (False, "long"))
        self.assertEqual(H.clear_with_check("   "), (False, "empty"))

    def test_tags(self):
        self.assertEqual(H.tag_of("RELAY CHECK h01234567: did it pass?"), ("check", "h01234567"))
        self.assertEqual(H.tag_of("  sonnet redo h01234567: " + BRIEF), ("redo", "h01234567"))
        self.assertIsNone(H.tag_of("Please RELAY CHECK h01234567: later in the text"))
        self.assertIsNone(H.tag_of(BRIEF))


class Hook(Base):
    def test_off_by_default_and_by_one_setting(self):
        for cfg in ({}, {"haiku_helpers": {"enabled": False}}):
            out, rec = h.decide(self.event(), cfg)
            self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["model"], "sonnet")
            self.assertEqual(rec["reason"], "no_model")
        self.assertEqual(H.read_rows(self.dir), [])

    def test_clear_helper_goes_to_haiku_with_the_check_note(self):
        out, rec = h.decide(self.event(description="rename"), CFG)
        o = out["hookSpecificOutput"]
        self.assertEqual(o["updatedInput"]["model"], "haiku")
        self.assertEqual(o["updatedInput"]["prompt"], BRIEF)
        self.assertNotIn("permissionDecision", o)
        self.assertIn('model "sonnet"', o["additionalContext"])
        hid = H.read_rows(self.dir)[0]["id"]
        self.assertIn(f"RELAY CHECK {hid}:", o["additionalContext"])
        self.assertIn(f"SONNET REDO {hid}:", o["additionalContext"])
        self.assertEqual(rec, {"type": "general-purpose", "from": "inherit", "to": "haiku", "reason": "haiku_first_test"})
        row = H.read_rows(self.dir)[0]
        self.assertEqual(set(row), {"t", "id", "event", "type", "from", "chars"})
        self.assertNotIn("fetch_rows", json.dumps(row))                  # numbers only, no brief text

    def test_a_judging_or_review_helper_never_goes_to_haiku(self):
        for kw in ({"description": "grade the answers"}, {"prompt": "Review this diff for bugs.\n" + BRIEF}):
            out, rec = h.decide(self.event(**kw), CFG)
            self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["model"], "sonnet")
        self.assertEqual(H.read_rows(self.dir), [])

    def test_unclear_brief_keeps_sonnet(self):
        out, rec = h.decide(self.event(prompt="Have a look at the code and improve what you can"), CFG)
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["model"], "sonnet")

    def test_existing_rules_still_win(self):
        # OPUS NEEDED keeps Opus
        out, rec = h.decide(self.event(model="opus", prompt="OPUS NEEDED: hard proof\n" + BRIEF), CFG)
        self.assertIsNone(out)
        self.assertEqual(rec["reason"], "opus_needed")
        # a review / judging brief keeps Opus
        out, rec = h.decide(self.event(model="opus", description="review the diff"), CFG)
        self.assertIsNone(out)
        # an explicit sonnet or haiku chosen by the chat is left alone
        for m in ("sonnet", "haiku"):
            self.assertEqual(h.decide(self.event(model=m), CFG), (None, None))
        # a pinned agent type is left alone
        self.assertEqual(h.decide(self.event(subagent_type="Explore"), CFG), (None, None))
        # his own named model
        Path(self.tp).write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "use opus"}}) + "\n",
                                 encoding="utf-8")
        out, rec = h.decide(self.event(), CFG)
        self.assertIsNone(out)
        self.assertEqual(rec["reason"], "owner_named_model")
        self.assertEqual(H.read_rows(self.dir), [])

    def test_opus_brief_the_hook_already_moves_goes_to_haiku(self):
        with mock.patch.object(h, "_level", return_value={"level": 1, "specified": True, "risky": False}):
            out, rec = h.decide(self.event(model="opus"), CFG)
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["model"], "haiku")
        self.assertEqual(rec["from"], "opus")
        with mock.patch.object(h, "_level", return_value={"level": 3, "specified": True, "risky": False}):
            out, rec = h.decide(self.event(model="opus"), CFG)
        self.assertIsNone(out)                                            # level keeps Opus, as before

    def test_no_paid_call_for_a_no_model_helper(self):
        with mock.patch.object(h, "_level", side_effect=AssertionError("paid call")):
            out, _ = h.decide(self.event(), CFG)
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["model"], "haiku")

    def test_check_and_redo_always_run_on_sonnet(self):
        for m in ("haiku", None, "opus", "inherit"):
            kw = {"prompt": "RELAY CHECK h00000001: brief, check and result below. PASS or FAIL?"}
            if m:
                kw["model"] = m
            out, rec = h.decide(self.event(**kw), CFG)
            self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["model"], "sonnet", m)
            self.assertEqual(rec["reason"], "haiku_test_check")
        out, rec = h.decide(self.event(model="sonnet", prompt="SONNET REDO h00000001: " + BRIEF), CFG)
        self.assertIsNone(out)                                            # already Sonnet: nothing to change
        self.assertEqual(rec["reason"], "haiku_test_redo")
        events = [r["event"] for r in H.read_rows(self.dir)]
        self.assertEqual(events, ["check"] * 4 + ["redo"])

    def test_hook_fails_open_to_sonnet(self):
        with mock.patch.object(H, "start_haiku", side_effect=RuntimeError("boom")):
            out, rec = h.decide(self.event(), CFG)
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["model"], "sonnet")


class Week(Base):
    def start(self, day, hour=12):
        return H.start_haiku({"prompt": BRIEF}, "general-purpose", "inherit", CFG, ts(day, hour), self.dir)

    def test_ends_after_seven_days(self):
        self.assertIsNotNone(self.start(DAY))
        self.assertIsNotNone(self.start(DAY + dt.timedelta(days=6)))
        self.assertIsNone(self.start(DAY + dt.timedelta(days=7)))
        self.assertTrue(H.load_state(self.dir)["ended"])
        self.assertIsNone(self.start(DAY + dt.timedelta(days=1)))       # an ended test never restarts

    def test_summary_and_early_stop(self):
        ids = []
        for n in range(12):
            new, _ = self.start(DAY, 10) if n == 0 else H.start_haiku({"prompt": BRIEF}, "g", "inherit", CFG,
                                                                     ts(DAY, 10) + n, self.dir)
            ids.append(H.read_rows(self.dir)[-1]["id"])
        for i, hid in enumerate(ids[:10]):
            H.force_sonnet({"prompt": f"RELAY CHECK {hid}: x", "model": "haiku"}, "g", ts(DAY, 11), self.dir)
            if i < 4:
                H.force_sonnet({"prompt": f"SONNET REDO {hid}: x"}, "g", ts(DAY, 11), self.dir)
        s = H.summary(self.dir)
        self.assertEqual((s["haiku"], s["checked"], s["passed"], s["redone"], s["unchecked"]), (12, 10, 6, 4, 2))
        self.assertEqual(s["check_moved_to_sonnet"], 14)
        self.assertTrue(H.maybe_stop(CFG, ts(DAY, 12), self.dir))     # 4 of 12 redone: 33% >= 30%
        self.assertIsNone(self.start(DAY + dt.timedelta(days=1)))
        out = H.report(self.dir, CFG, ts(DAY, 13))
        self.assertIn("checked by Sonnet: 10; passed: 6 (60.0% of checked)", out)
        self.assertIn("stopped early", out)

    def test_few_redos_do_not_stop(self):
        self.start(DAY)
        hid = H.read_rows(self.dir)[-1]["id"]
        H.force_sonnet({"prompt": f"SONNET REDO {hid}: x"}, "g", ts(DAY), self.dir)
        self.assertFalse(H.maybe_stop(CFG, ts(DAY), self.dir))


if __name__ == "__main__":
    unittest.main()
