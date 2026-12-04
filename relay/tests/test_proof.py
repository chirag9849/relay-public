"""Tests for proof.py: made-up picks and temp files only."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import proof  # noqa: E402


class Seal(unittest.TestCase):
    def setUp(self):
        # Each test gets its own empty data folder: the package's folder is shared by the whole run, and another
        # module's test may already have left a salt there (4 Dec on the PC: test_nightly_improve ran first).
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        p = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": tmp.name})
        p.start()
        self.addCleanup(p.stop)

    def test_coin_is_fixed_and_about_one_in_four(self):
        self.assertEqual(proof.is_sealed(17, "s"), proof.is_sealed(17, "s"))
        sealed = sum(proof.is_sealed(i, "s") for i in range(4000))
        self.assertTrue(900 < sealed < 1100, sealed)
        self.assertNotEqual([proof.is_sealed(i, "s") for i in range(200)],
                            [proof.is_sealed(i, "other") for i in range(200)])

    def test_split_keeps_every_row_once(self):
        rows = [{"id": i} for i in range(100)]
        train, sealed = proof.split(rows, "s")
        self.assertEqual(sorted(r["id"] for r in train + sealed), list(range(100)))

    def test_off_returns_the_same_list_and_writes_nothing(self):
        rows = [{"id": i} for i in range(50)]
        for cfg in (None, {}, {"proof": {}}, {"proof": {"enabled": False}}):
            self.assertIs(proof.training_rows(rows, cfg), rows)
        self.assertFalse(proof.ledger_path().with_name("proof_salt.txt").exists())
        self.assertEqual(list(self.data.iterdir()), [])

    def test_the_salt_and_ledger_live_only_in_the_data_folder_the_run_names(self):
        self.assertEqual(proof.ledger_path().parent, self.data)
        value = proof.salt()
        self.assertEqual((self.data / "proof_salt.txt").read_text(encoding="utf-8"), value)
        self.assertEqual([p.name for p in self.data.iterdir()], ["proof_salt.txt"])
        rows = [{"id": i} for i in range(40)]
        self.assertEqual(proof.training_rows(rows, {"proof": {"enabled": True}}), proof.split(rows, value)[0])
        self.assertEqual([p.name for p in self.data.iterdir()], ["proof_salt.txt"])

    def test_on_leaves_sealed_rows_out(self):
        rows = [{"id": i} for i in range(200)]
        kept = proof.training_rows(rows, {"proof": {"enabled": True}}, "s")
        self.assertEqual(len(kept), len(proof.split(rows, "s")[0]))
        self.assertTrue(all(not proof.is_sealed(r["id"], "s") for r in kept))

    def test_salt_is_made_once(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "salt.txt"
            self.assertEqual(proof.salt(p), proof.salt(p))


class Statistics(unittest.TestCase):
    def test_sign_test_known_values(self):
        self.assertAlmostEqual(proof.sign_test(8, 2), 56 / 1024)
        self.assertEqual(proof.sign_test(0, 5), 1.0)
        self.assertAlmostEqual(proof.sign_test(5, 0), 1 / 32)

    def test_interval_known_values(self):
        lo, hi = proof.interval(30, 40)
        self.assertAlmostEqual(lo, 0.588, places=3)
        self.assertAlmostEqual(hi, 0.873, places=3)
        self.assertEqual(proof.interval(0, 10)[0], 0.0)
        self.assertEqual(proof.interval(10, 10)[1], 1.0)
        self.assertEqual(proof.interval(0, 0), (0.0, 1.0))


class Scoring(unittest.TestCase):
    def test_too_weak_pays_for_the_redo(self):
        t = proof.tally([0, 1, 2], [1, 1, 1])
        self.assertEqual((t["right"], t["weak"], t["strong"]), (1, 1, 1))
        self.assertEqual(t["net_cost"], 0.5 + 10 + 10 + 20)

    def test_same_cost_mix_matches_the_bill(self):
        truth = [1, 1, 2, 2]
        mix = proof.same_cost_mix(truth, 60.0)             # the bill of two Sonnet and two Opus picks
        self.assertEqual(mix["opus_share"], 0.5)
        self.assertEqual(mix["right"], 2.0)                # half of each kind, by expectation

    def test_verdicts(self):
        truth = [2] * 12 + [1] * 8
        old = [1] * 20
        new = [2] * 12 + [1] * 8
        self.assertEqual(proof.compare(old, new, truth)["verdict"], "better")
        self.assertEqual(proof.compare(new, old, truth)["verdict"], "worse")
        self.assertEqual(proof.compare(old, old, truth)["verdict"], "no proof either way")
        small = proof.compare([1, 1, 1], [2, 1, 1], [2, 1, 1])
        self.assertEqual(small["verdict"], "no proof either way")       # one win is luck as far as anyone can tell

    def test_more_right_but_more_too_weak_is_not_better(self):
        truth = [1] * 10 + [2] * 3
        old = [2] * 10 + [2] * 3            # 3 right, never too weak
        new = [1] * 10 + [1] * 3            # 10 right, 3 too weak
        self.assertEqual(proof.compare(old, new, truth)["verdict"], "no proof either way")


class Ledger(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "ledger.jsonl"
        self.rows = [{"id": i, "ts": 2000 + i, "truth": 2, "old": 1, "new": 2} for i in range(8)]

    def tearDown(self):
        self.dir.cleanup()

    def test_a_week_needs_its_rule_first(self):
        with self.assertRaises(ValueError):
            proof.weekly("2026-W49", self.rows, self.path)

    def test_messages_older_than_the_rule_are_refused(self):
        proof.register("2026-W49", "abc", self.path, now=2004)
        with self.assertRaises(ValueError):
            proof.weekly("2026-W49", self.rows, self.path)

    def test_a_week_is_scored_once(self):
        proof.register("2026-W49", "abc", self.path, now=1000)
        first = proof.weekly("2026-W49", self.rows, self.path, now=3000)
        self.assertEqual(first["verdict"], "better")
        worse = [dict(r, new=0) for r in self.rows]
        again = proof.weekly("2026-W49", worse, self.path, now=3001)
        self.assertTrue(again["already_scored"])
        self.assertEqual(again["verdict"], "better")
        self.assertEqual(len(proof.read(self.path)), 2)

    def test_register_once_per_week(self):
        a = proof.register("2026-W49", "abc", self.path, now=1000)
        b = proof.register("2026-W49", "other", self.path, now=1500)
        self.assertEqual(a["hash"], b["hash"])

    def test_a_changed_line_shows(self):
        proof.register("2026-W49", "abc", self.path, now=1000)
        proof.weekly("2026-W49", self.rows, self.path, now=3000)
        self.assertEqual(proof.verify(self.path), (True, "intact"))
        text = self.path.read_text().replace('"verdict": "better"', '"verdict": "worse"')
        self.path.write_text(text)
        self.assertFalse(proof.verify(self.path)[0])

    def test_a_removed_line_shows(self):
        proof.register("2026-W49", "abc", self.path, now=1000)
        proof.weekly("2026-W49", self.rows, self.path, now=3000)
        self.path.write_text(self.path.read_text().splitlines()[1] + "\n")
        self.assertFalse(proof.verify(self.path)[0])

    def test_trend_adds_the_weeks(self):
        for i, week in enumerate(("2026-W49", "2026-W50")):
            proof.register(week, "abc", self.path, now=1000)
            proof.weekly(week, self.rows[:3], self.path, now=3000 + i)
        t = proof.trend(self.path)
        self.assertEqual((t["weeks"], t["wins"], t["losses"]), (2, 6, 0))
        self.assertEqual(t["verdicts"], ["no proof either way"] * 2)     # 3 wins a week prove nothing alone
        self.assertLessEqual(t["p_better"], 0.05)                          # 6 wins and no loss together do


class Gate(unittest.TestCase):
    def test_tie_is_not_adopted(self):
        self.assertFalse(proof.sealed_gate([True, False], [False, True]))
        self.assertFalse(proof.sealed_gate([True] * 5, [True] * 5))
        self.assertTrue(proof.sealed_gate([True] * 5, [False] * 5))


if __name__ == "__main__":
    unittest.main()
