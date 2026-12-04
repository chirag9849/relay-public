"""Tests for budget.py: the hard monthly cap on the Anthropic API router, in Indian time.

Each test gets its own empty data folder (RELAY_DATA_DIR) and a fake clock, so nothing touches the real
relay/data/usage.db. Run from the relay folder: python -m unittest tests.test_budget -v
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import budget  # noqa: E402

IST = budget.IST
UTC = dt.timezone.utc
CFG = {"monthly_inr": 300, "inr_per_usd": 88}


def ist(y, m, d, hh=12, mm=0) -> float:
    return dt.datetime(y, m, d, hh, mm, tzinfo=IST).timestamp()


class BudgetCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-budget-")
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": self.tmp.name})
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(budget, "CONFIG_OVERRIDE", dict(CFG))
        q.start()
        self.addCleanup(q.stop)
        budget._reserved_usd = 0.0
        self.addCleanup(setattr, budget, "_reserved_usd", 0.0)


class TestMonth(BudgetCase):
    def test_spend_adds_up_in_the_same_month(self):
        now = ist(2026, 11, 10)
        budget.record(0.5, "classify", now)
        budget.record(0.25, "classify", now + 60)
        self.assertAlmostEqual(budget.month_spend_inr(now), 0.75 * 88, places=6)

    def test_new_month_in_indian_time_starts_at_zero(self):
        spend_time = ist(2026, 11, 30, 23, 59)
        budget.record(3.0, "classify", spend_time)
        self.assertAlmostEqual(budget.month_spend_inr(spend_time), 264.0, places=6)
        first_of_dec = ist(2026, 12, 1, 0, 0)
        self.assertEqual(budget.month_spend_inr(first_of_dec), 0.0)
        self.assertEqual(budget.month_key(first_of_dec), "2026-12")
        self.assertEqual(budget.month_key(spend_time), "2026-11")

    def test_the_month_turns_at_midnight_in_india_not_utc(self):
        # 30 Nov 19:00 UTC is already 1 Dec 00:30 in India.
        t = dt.datetime(2026, 11, 30, 19, 0, tzinfo=UTC).timestamp()
        self.assertEqual(budget.month_key(t), "2026-12")
        # 30 Nov 18:29 UTC is still 30 Nov 23:59 in India.
        t2 = dt.datetime(2026, 11, 30, 18, 29, tzinfo=UTC).timestamp()
        self.assertEqual(budget.month_key(t2), "2026-11")

    def test_cap_reached_stops_calls_and_the_first_of_the_month_resumes(self):
        nov = ist(2026, 11, 20)
        budget.record(300 / 88, "classify", nov)           # exactly the cap
        self.assertFalse(budget.can_spend(0.0001, nov))
        self.assertFalse(budget.can_spend(0.0001, ist(2026, 11, 30, 23, 59)))
        self.assertTrue(budget.can_spend(0.0001, ist(2026, 12, 1, 0, 0)))

    def test_datetime_arguments_work_and_naive_means_india(self):
        budget.record(1.0, "x", dt.datetime(2026, 11, 5, 10, 0))
        self.assertEqual(budget.month_key(dt.datetime(2026, 11, 5, 10, 0)), "2026-11")
        self.assertAlmostEqual(budget.month_spend_inr(dt.datetime(2026, 11, 28, tzinfo=IST)), 88.0, places=6)

    def test_other_months_do_not_count(self):
        budget.record(3.0, "x", ist(2026, 10, 15))
        self.assertEqual(budget.month_spend_inr(ist(2026, 11, 15)), 0.0)

    def test_spend_survives_in_usage_db_table(self):
        budget.record(0.1, "classify", ist(2026, 11, 1))
        con = sqlite3.connect(Path(self.tmp.name) / "usage.db")
        try:
            row = con.execute("SELECT month, kind, usd FROM api_spend").fetchone()
        finally:
            con.close()
        self.assertEqual(row, ("2026-11", "classify", 0.1))


class TestCap(BudgetCase):
    def test_exactly_the_cap_is_allowed_one_paisa_more_is_not(self):
        now = ist(2026, 11, 3)
        budget.record(299 / 88, "x", now)
        self.assertTrue(budget.can_spend(1 / 88, now))
        self.assertFalse(budget.can_spend(1.01 / 88, now))

    def test_worst_case_check_never_crosses_the_cap(self):
        now = ist(2026, 11, 3)
        worst = 0.5  # US$, 44 rupees a call at the worst case
        done = 0
        for _ in range(1000):
            if budget.can_spend(worst, now):
                budget.record(worst, "classify", now)  # the worst case really happens every time
                done += 1
            self.assertLessEqual(budget.month_spend_inr(now), 300.0 + 1e-6)
        self.assertEqual(done, 6)                      # 6 x 44 = 264; a 7th would reach 308
        self.assertLessEqual(budget.month_spend_inr(now), 300)

    def test_cheap_real_costs_leave_room_the_worst_case_check_needs(self):
        now = ist(2026, 11, 3)
        for _ in range(100):
            self.assertTrue(budget.can_spend(0.0013, now))  # worst case of a classify call
            budget.record(0.0002, "classify", now)           # what it really cost
        self.assertAlmostEqual(budget.month_spend_inr(now), 100 * 0.0002 * 88, places=6)

    def test_bad_amounts_are_refused(self):
        for bad in (-1, float("nan"), None, "abc"):
            self.assertFalse(budget.can_spend(bad, ist(2026, 11, 3)))

    def test_rate_and_cap_come_from_config(self):
        cfg = {"monthly_inr": 10, "inr_per_usd": 100}
        now = ist(2026, 11, 3)
        self.assertTrue(budget.can_spend(0.1, now, cfg=cfg))     # 10 rupees
        self.assertFalse(budget.can_spend(0.11, now, cfg=cfg))
        budget.record(0.05, "x", now, cfg=cfg)
        self.assertAlmostEqual(budget.month_spend_inr(now), 5.0, places=6)

    def test_missing_or_bad_config_falls_back_to_300_and_88(self):
        with mock.patch.object(budget, "CONFIG_OVERRIDE", {"monthly_inr": "x", "inr_per_usd": -3}):
            self.assertEqual(budget.settings(), {"monthly_inr": 300.0, "inr_per_usd": 88.0})
        with mock.patch.object(budget, "CONFIG_OVERRIDE", {"monthly_inr": 0, "inr_per_usd": 0}):
            self.assertEqual(budget.settings(), {"monthly_inr": 0.0, "inr_per_usd": 88.0})     # 0 is a cap of 0
        with mock.patch.object(budget, "CONFIG_OVERRIDE", {"monthly_inr": -5}):
            self.assertEqual(budget.settings()["monthly_inr"], 300.0)

    def test_status_reports_the_month(self):
        now = ist(2026, 11, 3)
        budget.record(1.0, "x", now)
        st = budget.status(now)
        self.assertEqual(st["month"], "2026-11")
        self.assertAlmostEqual(st["spent_inr"], 88.0, places=3)
        self.assertAlmostEqual(st["left_inr"], 212.0, places=3)

    def test_status_total_covers_every_month(self):
        budget.record(1.0, "x", ist(2026, 10, 20))
        budget.record(0.5, "x", ist(2026, 11, 3))
        st = budget.status(ist(2026, 11, 3))
        self.assertAlmostEqual(st["spent_inr"], 44.0, places=3)
        self.assertAlmostEqual(st["total_inr"], 132.0, places=3)


class TestReserve(BudgetCase):
    def test_judge_spend_does_not_count_against_the_router_cap(self):
        now = ist(2026, 11, 10)
        budget.record(4.0, "judge-rubric", now)      # Rs 352 of checks, over the router's Rs 300
        self.assertFalse(budget.reserve(float("nan"), now))
        self.assertTrue(budget.reserve(0.01, now))
        budget.release(0.01)

    def test_two_calls_in_flight_cannot_both_take_the_last_rupees(self):
        now = ist(2026, 11, 3)
        self.assertTrue(budget.reserve(2.0, now))       # 176 rupees held
        self.assertFalse(budget.reserve(2.0, now))      # 352 would cross the cap
        budget.release(2.0)
        self.assertTrue(budget.reserve(2.0, now))
        budget.release(2.0)
        self.assertEqual(budget._reserved_usd, 0.0)

    def test_threads_never_reserve_more_than_the_cap(self):
        now = ist(2026, 11, 3)
        got = []

        def go():
            got.append(budget.reserve(1.0, now))        # 88 rupees each: only 3 fit in 300

        threads = [threading.Thread(target=go) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(got), 3)

    def test_release_never_goes_negative(self):
        budget.release(5.0)
        self.assertEqual(budget._reserved_usd, 0.0)


class TestFiles(unittest.TestCase):
    def test_no_dashes_or_control_characters(self):
        for p in (ROOT / "budget.py", Path(__file__)):
            text = p.read_text(encoding="utf-8")
            self.assertNotIn(chr(0x2013), text, p.name)
            self.assertNotIn(chr(0x2014), text, p.name)
            bad = [c for c in text if ord(c) < 32 and c not in "\n\r\t"]
            self.assertEqual(bad, [], p.name)


class TestDailyCap(BudgetCase):
    """The first 7 days of learning are capped by the Indian day, not by the month (owner, 28 Nov)."""
    DAY = {"monthly_inr": 500, "inr_per_usd": 88, "daily_inr": 400}

    def test_a_daily_cap_counts_only_today_and_ignores_the_month(self):
        budget.record(900 / 88, "judge-outcome", now=ist(2026, 11, 9, 23, 59))
        today = ist(2026, 11, 10, 0, 1)
        self.assertTrue(budget.can_spend(399 / 88, today, cfg=self.DAY, pool="judge"))
        budget.record(399 / 88, "judge-outcome", now=today)
        self.assertTrue(budget.can_spend(1 / 88, today, cfg=self.DAY, pool="judge"))
        self.assertFalse(budget.can_spend(2 / 88, today, cfg=self.DAY, pool="judge"))
        self.assertTrue(budget.can_spend(2 / 88, ist(2026, 11, 11, 0, 0), cfg=self.DAY, pool="judge"))

    def test_the_other_pool_is_not_counted(self):
        now = ist(2026, 11, 10)
        budget.record(900 / 88, "smart_route", now=now)
        self.assertEqual(budget.day_spend_inr(now, pool="judge"), 0.0)
        self.assertAlmostEqual(budget.day_spend_inr(now), 900.0, places=6)


if __name__ == "__main__":
    unittest.main()
