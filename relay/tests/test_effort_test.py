"""The one-week measurement of router_v5.opus_floor "medium" (effort_test.py, 4 Dec 2026). Temp
folders and fakes only: no network, no key."""
from __future__ import annotations

import datetime as dt
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "hooks"))

import effort_test as E  # noqa: E402
import route_hook  # noqa: E402

CFG = {"effort_test": {"enabled": True, "days": 7}, "router_v5": {"opus_floor": "medium"}}
TEXT = "Translate this paragraph into French: the shop opens at nine and closes at six on weekdays."
HARD = "Add a unit test for the parse_date helper in utils.py"            # coding_agentic: the rule keeps high
DAY = dt.date(2026, 12, 5)


def ts(day: dt.date, hour: int = 12) -> float:
    return dt.datetime(day.year, day.month, day.day, hour, tzinfo=E.IST).timestamp()


def opts(effort="medium"):
    return {"haiku": {"effort": "low"}, "sonnet": {"effort": "medium"}, "opus": {"effort": effort, "conf": 0.9}}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="effort-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def turn(self, day=DAY, text=TEXT, rec="opus", effort="medium", info=None, cfg=CFG, hour=12, task=None,
             session=None):
        o = opts(effort)
        test = E.apply(text, rec, o, info or {}, cfg, ts(day, hour), self.dir)
        if test:
            E.record(self.dir, test, task, session, "code", "translate", text, ts(day, hour))
        self.assertEqual(o, opts(effort))                        # never changes the pick
        return test


class Which(Base):
    def test_simple_kind_at_medium_and_at_high_are_the_two_arms(self):
        self.assertEqual(self.turn()["arm"], "medium")
        self.assertEqual(self.turn(effort="high")["arm"], "high")

    def test_not_measured(self):
        self.assertIsNone(self.turn(rec="sonnet"))
        self.assertIsNone(self.turn(effort="low"))
        self.assertIsNone(self.turn(effort="xhigh"))
        self.assertIsNone(self.turn(text=HARD))                                  # hard kind: high by the rule
        self.assertIsNone(self.turn(info={"class": "risk"}))
        self.assertIsNone(self.turn(info={"named": "opus"}))
        self.assertIsNone(self.turn(cfg={**CFG, "router_v5": {"opus_floor": "high"}}))   # the change undone

    def test_asks_opus_floor_for_with_his_config(self):
        seen = []

        def floor(text, info, config):
            seen.append(config)
            return "high"
        self.assertIsNone(E.apply(TEXT, "opus", opts(), {}, CFG, ts(DAY), self.dir, floor))
        self.assertEqual(seen, [CFG])

    def test_off_by_one_setting_and_off_when_missing(self):
        for cfg in ({"effort_test": {"enabled": False}, "router_v5": {"opus_floor": "medium"}},
                    {"router_v5": {"opus_floor": "medium"}}, None):
            self.assertIsNone(self.turn(cfg=cfg))
        self.assertFalse((self.dir / E.STATE_FILE).exists())

    def test_starts_on_first_turn_and_stops_recording_after_seven_days(self):
        self.assertEqual(self.turn()["day"], 0)
        self.assertEqual(E.load_state(self.dir)["start"], DAY.isoformat())
        self.assertEqual(self.turn(DAY + dt.timedelta(days=6))["day"], 6)
        self.assertIsNone(self.turn(DAY + dt.timedelta(days=7)))
        self.assertTrue(E.load_state(self.dir)["ended"])


class Records(Base):
    def test_rows_redo_and_summary(self):
        self.turn(task=11, session="s1")
        self.assertFalse(E.note_message(self.dir, "s1", "thanks, looks good", ts(DAY) + 60))
        self.turn(task=12, session="s1", hour=13)
        self.assertTrue(E.note_message(self.dir, "s1", "that didn't work, try again", ts(DAY, 13) + 300))
        self.turn(task=13, session="s2", effort="high")
        rows = E.read_rows(self.dir)
        self.assertEqual(len(rows), 4)
        self.assertNotIn("French", json.dumps(rows))                      # numbers only, no text
        s = E.summary(self.dir)
        self.assertEqual((s["medium"]["turns"], s["medium"]["failed"], s["medium"]["redo"]), (2, 1, 1))
        self.assertEqual((s["high"]["turns"], s["high"]["failed"]), (1, 0))

    def test_a_late_redo_does_not_count(self):
        self.turn(task=5, session="s")
        self.assertFalse(E.note_message(self.dir, "s", "try again", ts(DAY) + E.REDO_WINDOW_S + 5))

    def test_dislike_and_judge_signals_from_learning_db(self):
        con = sqlite3.connect(self.dir / "learning.db")
        con.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY, effort TEXT)")
        con.execute("CREATE TABLE outcomes (id INTEGER PRIMARY KEY, task_id INTEGER, judge TEXT, verdict TEXT, "
                    "candidate TEXT)")
        con.executemany("INSERT INTO tasks VALUES (?, ?)", [(1, "medium"), (2, None), (3, "high")])
        con.executemany("INSERT INTO outcomes (task_id, judge, verdict, candidate) VALUES (?,?,?,?)",
                        [(1, "user", "bad", "opus"), (2, "outcome", "bad", "opus"), (3, "auto", "claude_better", "x"),
                         (3, "outcome", "good", "opus")])
        con.commit()
        con.close()
        for task, effort in ((1, "medium"), (2, "medium"), (3, "high")):
            self.turn(task=task, effort=effort)
        s = E.summary(self.dir)
        self.assertEqual((s["medium"]["dislike"], s["medium"]["judge_bad"], s["medium"]["failed"]), (1, 1, 2))
        self.assertEqual((s["high"]["failed"], s["high"]["judged"], s["high"]["judge_good"]), (0, 1, 1))
        self.assertEqual(s["medium"]["ran"], {"medium": 1, "unknown": 1})


class Verdict(Base):
    @staticmethod
    def arms(m, h, mj=(0, 0), hj=(0, 0)):
        def a(turns, failed, judged, bad):
            return {"turns": turns, "failed": failed, "judged": judged, "judge_bad": bad}
        return {"medium": a(*m, *mj), "high": a(*h, *hj)}

    def test_clear_rise_rule(self):
        self.assertFalse(E.clear_rise((9, 9), (20, 0)))
        self.assertFalse(E.clear_rise((20, 2), (20, 0)))
        self.assertTrue(E.clear_rise((20, 8), (20, 1)))
        self.assertFalse(E.clear_rise((20, 4), (20, 3)))
        self.assertTrue(E.clear_rise((10, 4), (3, 0)))

    def test_verdicts(self):
        self.assertEqual(E.verdict(self.arms((20, 2), (20, 2), (8, 1), (8, 1)))[0], "keep medium")
        self.assertEqual(E.verdict(self.arms((20, 8), (20, 1)))[0], "go back to high")
        self.assertEqual(E.verdict(self.arms((20, 2), (20, 2), (6, 3), (6, 1)))[0], "go back to high")   # 50% vs 17%
        v, why = E.verdict(self.arms((4, 0), (3, 0)))
        self.assertEqual(v, "keep medium")
        self.assertIn("too few", why)

    def test_report_has_the_verdict_line_and_numbers(self):
        for n in range(3):
            self.turn(task=n)
        out = E.report(self.dir, ts(DAY), CFG)
        self.assertIn("router_v5.opus_floor now: medium", out)
        self.assertIn("Verdict: keep medium", out)
        self.assertIn("failed: medium 0/3 = 0.0%", out)


class Wiring(Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(route_hook, "DATA_DIR", self.dir)
        p.start()
        self.addCleanup(p.stop)

    def test_effort_trial_records_changes_nothing_and_fails_open(self):
        o = opts()
        self.assertIsNone(route_hook.effort_trial(TEXT, "s", 7, "opus", o, {}, "translate", CFG, ts(DAY), "code"))
        self.assertEqual(o, opts())
        self.assertEqual(E.read_rows(self.dir)[0]["task"], 7)
        with mock.patch.object(E, "apply", side_effect=RuntimeError("boom")):
            self.assertIsNone(route_hook.effort_trial(TEXT, "s", 8, "opus", o, {}, "translate", CFG, ts(DAY), "code"))

    def _surface(self, req):
        learn = mock.Mock()
        learn.log_task.return_value = 42
        lm = mock.Mock()
        lm.categorize.return_value = "translate"
        lm.needs_context.return_value = False
        with mock.patch.object(route_hook, "_learning", return_value=(lm, learn)), \
                mock.patch.object(route_hook, "_sensitive", return_value=False), \
                mock.patch.object(route_hook, "plan_options", return_value=("opus", opts())), \
                mock.patch.object(route_hook, "decide_ask_mode", return_value=("opus", True, None)), \
                mock.patch.object(route_hook, "wants_haiku", return_value=False), \
                mock.patch.object(route_hook, "apply_v5", return_value=None), \
                mock.patch.object(E, "ist_day", return_value=DAY):
            return route_hook.surface_plan(req, CFG)

    def test_surface_plan_records_a_sent_chat_turn_only(self):
        out = self._surface({"text": TEXT, "first": True, "current": "opus", "surface": "extension", "log": True,
                             "session": "c1"})
        self.assertEqual(out["options"]["opus"]["effort"], "medium")
        self.assertEqual([r["task"] for r in E.read_rows(self.dir)], [42])
        self._surface({"text": TEXT, "first": True, "current": "opus", "surface": "code", "log": True})   # the hook does Code
        self._surface({"text": TEXT, "first": True, "current": "opus", "surface": "extension"})           # a draft
        self.assertEqual(len(E.read_rows(self.dir)), 1)


class Script(unittest.TestCase):
    @unittest.skipUnless((ROOT / "eval" / "effort_test_report.py").exists(), "needs relay/eval (left out of the public copy)")
    def test_report_script_runs(self):
        import subprocess
        d = tempfile.mkdtemp(prefix="effort-script-")
        self.addCleanup(shutil.rmtree, d, True)
        env = {**__import__("os").environ, "RELAY_DATA_DIR": d}
        r = subprocess.run([sys.executable, str(ROOT / "eval" / "effort_test_report.py")], capture_output=True,
                           text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Verdict:", r.stdout)


if __name__ == "__main__":
    unittest.main()
