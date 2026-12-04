"""Sprint 2 Dec 2026, joined 4 Dec: the honest scoreboard (score.py) and real steps for the switch pay-back. The
effort trial is not part of this join. Temp folders and made-up data only; no model call, nothing sent."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent / "hooks"))
sys.path.insert(0, str(HERE.parent / "tools"))

import budget  # noqa: E402
import choices  # noqa: E402
import daily_savings as DS  # noqa: E402
import score  # noqa: E402
import score_sim  # noqa: E402
from tests.test_daily_savings import Base as SavingsBase, ist  # noqa: E402

DAY = datetime(2026, 12, 4, 12, tzinfo=budget.IST).timestamp()     # an even IST date


def row(pick, used, verdict="unknown", used_verdict=None, used_cost=0.01, pick_cost=None, ts=DAY):
    r = {"ts": ts, "pick": pick, "used": used, "verdict": verdict, "used_cost": used_cost,
         "pick_cost": used_cost if pick_cost is None else pick_cost}
    if used_verdict:
        r["used_verdict"] = used_verdict
    return r


class Scoreboard(unittest.TestCase):
    def test_off_unless_exactly_true(self):
        for cfg in ({}, {"score": {}}, {"score": {"enabled": "yes"}}, None, {"score": None}):
            self.assertFalse(score.enabled(cfg), cfg)
        self.assertTrue(score.enabled({"score": {"enabled": True}}))

    def test_opus_equivalent(self):
        self.assertEqual(score.opus_equivalent(row("opus", "sonnet", used_cost=0.1, pick_cost=0.2)), 0.2)
        self.assertAlmostEqual(score.opus_equivalent(row("sonnet", "sonnet", used_cost=0.1)), 0.2)
        self.assertAlmostEqual(score.opus_equivalent(row("haiku", "haiku", used_cost=0.1)), 0.4)
        self.assertEqual(score.opus_equivalent({"used": "x"}), 0.0)

    def test_weak_turns_counts_failures_and_checks(self):
        rows = [row("sonnet", "sonnet", "wrong", used_cost=0.1),        # checked, failed
                row("sonnet", "sonnet", "right", used_cost=0.1),        # checked, fine
                row("opus", "sonnet", "right", "bad", used_cost=0.1, pick_cost=0.3),   # ran cheaper, bad
                row("opus", "haiku", "right", used_cost=0.1, pick_cost=0.5),           # unchecked (right by rule)
                row("opus", "opus", "right"),                            # not a cheaper turn
                dict(row("haiku", "haiku", "wrong"), surface="chat")]    # Chat tab: no model ran
        w = score.weak_turns(rows)["2026-12-04"]
        self.assertEqual((w["weak"], w["checked"], w["failed"]), (4, 3, 2))
        self.assertAlmostEqual(w["failed_opus_usd"], 0.2 + 0.3)
        self.assertAlmostEqual(w["unchecked_opus_usd"], 0.5)

    def test_true_saving_takes_failed_turns_out_of_the_base(self):
        days = [{"date": "2026-12-04", "base_usd": 10.0, "actual_usd": 5.0, "relay_usd": 1.0, "saved_pct": 40.0}]
        weak = {"2026-12-04": {"weak": 4, "checked": 2, "failed": 1, "failed_opus_usd": 2.0,
                               "unchecked_opus_usd": 2.0}}
        t = score.true_saving(days, weak)["total"]
        self.assertEqual(t["dashboard_pct"], 40.0)
        self.assertEqual(t["true_bound_pct"], 25.0)                # (8 - 5 - 1) / 8
        self.assertAlmostEqual(t["true_estimate_pct"], 14.29, 2)   # cut 2 + 0.5 * 2 = 3: (7 - 6) / 7
        self.assertEqual(t["failure_rate_checked"], 50.0)
        self.assertEqual(score.true_saving([], {})["total"]["dashboard_pct"], None)

    def test_always_opus_cannot_score_full_marks(self):
        # Relay picks Opus every time. He tried a cheaper model on some turns and it was enough on most of them.
        rows = [row("opus", "opus", "right") for _ in range(16)]
        rows += [row("opus", "sonnet", "right", "good") for _ in range(3)] + [row("opus", "sonnet", "right", "bad")]
        a = score.accuracy(rows)
        self.assertEqual(a["strong_enough"], 100.0)               # the old figure: always Opus looks perfect
        self.assertGreater(a["over_pick"], 50.0)                   # 3 of 4 cheaper runs were enough: most picks too strong
        self.assertLess(a["over_pick_shown"], a["over_pick"])
        self.assertGreater(a["right_by_rule"], a["right_checked"])  # most "right" picks were never checked

    def test_under_pick_counts_judged_too_weak(self):
        rows = [row("haiku", "haiku", "wrong"), row("sonnet", "sonnet", "right"), row("opus", "opus", "right")]
        a = score.accuracy(rows)
        self.assertGreater(a["under_pick"], 0)
        self.assertLess(a["strong_enough"], 100.0)

    def test_fails_open(self):
        self.assertIsNone(score.accuracy([]))
        self.assertIsNone(score.accuracy(None))
        b = score.build([{"date": "x"}], "not rows")             # a broken day row: that part is None, no error
        self.assertIsNone(b["true"])
        self.assertIn("Relay score", score.text(b))
        self.assertIn("Relay score", score.text(None))

    def test_live_on_empty_folder(self):
        with tempfile.TemporaryDirectory() as d:
            got = score.live(data_dir=d, root=d, db=os.path.join(d, "usage.db"), replay=True)
            self.assertEqual(got["version"], 1)
            self.assertIsNone(got["accuracy"])


class NeedlessReread(unittest.TestCase):
    def test_needless_counts_the_switch_reread(self):
        import picker_stats
        r = row("opus", "sonnet", verdict="right", used_verdict="good", used_cost=0.01, pick_cost=0.03)
        self.assertAlmostEqual(picker_stats.live_card([r])["needless_usd"], 0.02, places=4)
        r["pick_reread"] = 0.05
        self.assertAlmostEqual(picker_stats.live_card([r])["needless_usd"], 0.07, places=4)


class TestDays(SavingsBase):
    def helper(self, sid, name, brief, t, n=4):
        d = os.path.join(self.root, "proj-a", sid, "subagents")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name + ".jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "timestamp": datetime.fromtimestamp(t, timezone.utc).isoformat(),
                                "message": {"role": "user", "content": brief}}, separators=(",", ":")) + "\n")
            for k in range(n):
                self.n += 1
                f.write(json.dumps({"type": "assistant", "effort": "medium",
                                    "timestamp": datetime.fromtimestamp(t + k, timezone.utc).isoformat(),
                                    "message": {"id": "m%d" % self.n, "model": "claude-sonnet-5-5", "content": [],
                                                "usage": {"input_tokens": 0, "cache_read_input_tokens": 40000,
                                                          "output_tokens": 500}}}, separators=(",", ":")) + "\n")

    def test_rule_flags_a_day_dominated_by_test_helpers(self):
        for h in range(6):
            self.helper("test-chat", "j%d" % h, "You are judging two blind answers.", ist(28, 15, h))
        self.helper("work-chat", "w0", "Find where the parser reads dates", ist(28, 11))
        self.helper("work-chat", "w1", "Find where the parser reads dates", ist(29, 11))
        got = score.test_flags(self.root, 0)
        self.assertTrue(got["days"]["2026-11-28"]["flagged"])
        self.assertFalse(got["days"]["2026-11-29"]["flagged"])
        self.assertEqual(got["skip"], {"2026-11-28": ("test-chat",)})
        hand = score.compare_hand(got["days"], {"2026-11-28": "test-chat", "2026-11-30": "zzz"})
        self.assertEqual([(h["date"], h["hand"], h["rule"], h["agree"]) for h in hand],
                         [("2026-11-28", True, True, True), ("2026-11-30", True, False, False)])

    def test_a_day_with_some_test_helpers_is_not_flagged(self):
        # Breaking case: a real working day that also ran a few judging helpers (under half the helper cost).
        for h in range(2):
            self.helper("test-chat", "j%d" % h, "You are judging two blind answers.", ist(28, 15, h))
        for h in range(3):
            self.helper("work-chat", "w%d" % h, "Find where the parser reads dates", ist(28, 11, h))
        got = score.test_flags(self.root, 0)
        self.assertEqual(got["days"]["2026-11-28"]["share"], 40.0)
        self.assertFalse(got["days"]["2026-11-28"]["flagged"])
        self.assertEqual(got["skip"], {})

    def test_daily_savings_file_unchanged_with_score_off(self):
        self.chat([{"t": ist(28, 10), "ctx": 120000, "fam": "sonnet"}, {"t": ist(28, 11), "ctx": 130000}])
        self.helper("s1", "j0", "You are judging two blind answers.", ist(28, 15))
        with mock.patch.object(DS, "score_block", side_effect=AssertionError("must not run")):
            with mock.patch.object(DS, "score_on", return_value=False):
                off = DS.run(root=self.root, db=self.db, out=self.out)
        raw_off = Path(self.out).read_bytes()
        self.assertNotIn("score", off)
        with mock.patch.object(DS, "score_on", return_value=True):
            on = DS.run(root=self.root, db=self.db, out=self.out)
        self.assertIn("score", on)
        self.assertEqual(on["score"]["version"], 1)
        on.pop("score")
        with mock.patch.object(DS, "score_on", return_value=False):
            DS.run(root=self.root, db=self.db, out=self.out)
        self.assertEqual(Path(self.out).read_bytes(), raw_off)    # every other key as before
        self.assertEqual(json.dumps(on["days"]), json.dumps(off["days"]))

    def test_score_on_reads_the_config_and_fails_open(self):
        with mock.patch("config_file.load", return_value={}):
            self.assertFalse(DS.score_on())
        with mock.patch("config_file.load", side_effect=OSError):
            self.assertFalse(DS.score_on())
        with mock.patch("config_file.load", return_value={"score": {"enabled": True}}):
            self.assertTrue(DS.score_on())
        with mock.patch("score.build", side_effect=RuntimeError):
            self.assertIsNone(DS.score_block([], [], self.root, self.db, 0))


class MadeUpMonth(unittest.TestCase):
    """The scoreboard on a month with a known truth (tools/score_sim.py)."""

    @classmethod
    def setUpClass(cls):
        cls.full = score_sim.run(days=30, checked=1.0, seed=5)
        cls.part = score_sim.run(days=30, checked=0.6, seed=5)

    def test_test_days_found_by_the_rule(self):
        for r in (self.full, self.part):
            self.assertEqual(r["test_days_found"], r["test_days_truth"])

    def test_true_saving_recovered_and_dashboard_too_high(self):
        for r in (self.full, self.part):
            self.assertGreater(r["dashboard_pct"], r["true_truth_pct"] + 5)
            self.assertLess(abs(r["score_estimate_pct"] - r["true_truth_pct"]), 2.0, r)
            self.assertGreaterEqual(r["score_bound_pct"] + 0.01, r["score_estimate_pct"])   # the bound is the upper one

    def test_over_and_under_picks_recovered(self):
        t, s = self.full["accuracy_truth"], self.full["accuracy_score"]
        self.assertLess(abs(s["over_pick"] - t["over_pick"]), 3.0, (s, t))
        self.assertLess(abs(s["under_pick"] - t["under_pick"]), 3.0, (s, t))


class SwitchSteps(unittest.TestCase):
    GRID = [{"model": "opus", "conf": 0.9, "cost_inr": 40.0}, {"model": "sonnet", "conf": 0.9, "cost_inr": 20.0,
                                                                "rec": True}]
    REQ = {"chat_tokens": 150_000, "current": "opus", "text": "x" * 900, "surface": "code", "steps": 40}

    def test_off_is_the_same_answer_as_before(self):
        with mock.patch("turn_cost.switch_cache", wraps=__import__("turn_cost").switch_cache) as sc:
            a = choices.switch_advice(self.GRID, dict(self.REQ), {}, 88.0)
            b = choices.switch_advice(self.GRID, dict(self.REQ), {"switch": {"real_steps": False}}, 88.0)
        self.assertEqual(a, b)
        self.assertNotIn("steps", a)
        for c in sc.call_args_list:
            self.assertNotIn("steps", c.kwargs)
        self.assertIsNone(choices.real_steps(self.REQ, {}))

    def test_on_uses_the_real_steps(self):
        on = {"switch": {"real_steps": True}}
        self.assertEqual(choices.real_steps(self.REQ, on), 40)
        a = choices.switch_advice(self.GRID, dict(self.REQ), on, 88.0)
        self.assertEqual(a["steps"], 40)
        self.assertIsNone(choices.real_steps({"surface": "chat"}, on))       # no transcript for a Chat tab message
        with mock.patch("followup.session_of", side_effect=RuntimeError):
            self.assertIsNone(choices.real_steps({"surface": "code", "text": "y"}, on))   # fails open




if __name__ == "__main__":
    unittest.main()
