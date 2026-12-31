"""Tests for the Relay v6 usage index and the router cost line (usage_index.py and the new /route fields).

Fake data only: a stand-in plan function, a temp data folder, a fake budget status. No network, no API key, no
paid call. Run from the relay folder:
    python -m unittest tests.test_usage_index -v
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("RELAY_NO_SMART", "1")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "hooks"))

import usage_index as ui  # noqa: E402
from tests.test_server_v3 import EXT_ORIGIN, V3Case  # noqa: E402


def grid(costs):
    """costs: {(model, effort): inr} -> grid cells shaped like choices.build_grid's."""
    return [{"model": m, "effort": e, "conf": 0.9, "cost_inr": c, "cost_text": "about Rs %.2f" % c,
             "own": False, "rec": False} for (m, e), c in costs.items()]


COSTS = {("opus", "high"): 2.0, ("opus", "medium"): 1.5, ("sonnet", "medium"): 0.76, ("sonnet", "high"): 1.0,
         ("haiku", "low"): 0.18, ("fable", "high"): 5.0}


class TestIndexMaths(unittest.TestCase):
    def test_index_is_percent_of_the_opus_baseline(self):
        self.assertEqual(ui.index_of(0.76, 2.0), 38)
        self.assertEqual(ui.index_of(0.18, 2.0), 9)
        self.assertEqual(ui.index_of(2.0, 2.0), 100)
        self.assertEqual(ui.index_of(5.0, 2.0), 250)

    def test_index_never_below_one_and_bad_input_is_none(self):
        self.assertEqual(ui.index_of(0.0001, 2.0), 1)
        self.assertIsNone(ui.index_of(1.0, 0))
        self.assertIsNone(ui.index_of(None, 2.0))
        self.assertIsNone(ui.index_of(-1, 2.0))

    def test_labels(self):
        self.assertEqual(ui.label(38), "costs 0.38x an Opus reply")
        self.assertEqual([ui.times(i) for i in (1, 25, 50, 96, 100, 105, 191, 399, 1200)],
                         ["0.01x", "0.25x", "0.5x", "0.96x", "1x", "1.1x", "1.9x", "4x", "12x"])
        self.assertEqual(ui.label(100), "costs the same as an Opus reply")
        self.assertEqual(ui.label(250), "costs 2.5x an Opus reply")
        self.assertEqual(ui.label(None), "")

    def test_baseline_is_opus_at_his_effort(self):
        plan = {"grid": grid(COSTS), "options": {}}
        self.assertEqual(ui.baseline(plan, "high")["inr"], 2.0)
        self.assertEqual(ui.baseline(plan, "medium")["inr"], 1.5)
        self.assertEqual(ui.base_effort({"effort": "max"}), "max")
        self.assertEqual(ui.base_effort({"effort": "nonsense"}), "high")
        self.assertEqual(ui.base_effort({}), "high")

    def test_baseline_falls_back_to_the_opus_option_without_a_grid(self):
        plan = {"grid": [], "options": {"opus": {"cost_inr": 4.0}, "sonnet": {"cost_inr": 1.0, "effort": "medium"}}}
        base = ui.annotate(plan, {})
        self.assertEqual(base["inr"], 4.0)
        self.assertEqual(plan["options"]["sonnet"]["idx"], 25)

    def test_no_opus_cost_means_no_index_and_nothing_added(self):
        plan = {"grid": grid({("sonnet", "high"): 1.0}), "options": {}}
        self.assertIsNone(ui.annotate(plan, {}))
        self.assertNotIn("idx", plan["grid"][0])

    def test_annotate_marks_grid_and_options(self):
        plan = {"grid": grid(COSTS),
                "options": {"sonnet": {"effort": "medium", "cost_inr": 99.0}, "haiku": {"cost_inr": 0.4}}}
        ui.annotate(plan, {"effort": "high"})
        by = {(c["model"], c["effort"]): c["idx"] for c in plan["grid"]}
        self.assertEqual(by[("sonnet", "medium")], 38)
        self.assertEqual(by[("haiku", "low")], 9)
        self.assertEqual(by[("opus", "high")], 100)
        self.assertEqual(next(c for c in plan["grid"] if (c["model"], c["effort"]) == ("sonnet", "medium"))["idx_text"],
                         "costs 0.38x an Opus reply")
        self.assertEqual(plan["options"]["sonnet"]["idx"], 38)     # taken from its grid cell, not the 99.0
        self.assertEqual(plan["options"]["haiku"]["idx"], 20)      # no effort: its own cost against the baseline

    def test_a_different_effort_changes_the_baseline_and_every_index(self):
        plan = {"grid": grid(COSTS), "options": {}}
        ui.annotate(plan, {"effort": "medium"})      # Opus medium costs 1.5
        by = {(c["model"], c["effort"]): c["idx"] for c in plan["grid"]}
        self.assertEqual(by[("sonnet", "medium")], 51)
        self.assertEqual(by[("opus", "medium")], 100)


class TestScore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-ui-")
        self.addCleanup(self.tmp.cleanup)

    def test_none_before_the_first_pick(self):
        self.assertIsNone(ui.running_score(self.tmp.name))

    def test_average_of_the_last_fifty_only(self):
        for i in range(60):
            ui.record_pick(self.tmp.name, "sonnet", "medium", 100 if i < 10 else 40, "extension", ts=1000 + i)
        s = ui.running_score(self.tmp.name)
        self.assertEqual(s["n"], 50)
        self.assertEqual(s["avg"], 40.0)
        self.assertEqual(s["saving_pct"], 60)
        self.assertIn("saving about 60%", s["text"])

    def test_one_pick_and_an_average_above_100(self):
        ui.record_pick(self.tmp.name, "fable", "high", 250, "code")
        s = ui.running_score(self.tmp.name)
        self.assertEqual((s["n"], s["saving_pct"]), (1, -150))
        self.assertTrue(s["text"].startswith("no saving yet"))
        self.assertIn("1 pick)", s["text"])

    def test_a_damaged_log_line_is_skipped(self):
        ui.record_pick(self.tmp.name, "haiku", "low", 10, "code")
        with open(ui.log_path(self.tmp.name), "a", encoding="utf-8") as f:
            f.write("not json\n")
        self.assertEqual(ui.running_score(self.tmp.name)["n"], 1)


class TestRouterCost(unittest.TestCase):
    MONTH = {"spent_inr": 4.2, "cap_inr": 300.0, "total_inr": 61.4}

    def test_rules_say_no_call_no_cost(self):
        rc = ui.router_cost({"router": "rules"}, None, self.MONTH)
        self.assertFalse(rc["called_api"])
        self.assertEqual(rc["text"], "Chosen by: simple rules, no cost")
        self.assertEqual(rc["short"], "Relay cost: Rs 0 this message (Rs 61.4 total)")

    def test_short_line_shows_this_call_and_the_total_and_no_limit(self):
        rc = ui.router_cost({"router": "haiku"}, 0.00017, self.MONTH, False, 88.0, in_chars=22000, out_chars=140)
        self.assertEqual(rc["short"], "Relay cost: Rs 0.015 on the API (Rs 61.4 total)")
        self.assertEqual(rc["total_inr"], 61.4)
        self.assertNotIn("300", rc["short"] + rc["text"])
        kept = ui.router_cost({"router": "haiku"}, 0.00017, self.MONTH, True, 88.0, 100, 100)
        self.assertEqual(kept["short"], "Relay cost: Rs 0 this message (Rs 61.4 total)")
        self.assertEqual(ui.router_cost({"router": "rules"}, None, None)["short"], "Relay cost: Rs 0 this message")

    def test_v5_offline_names_itself(self):
        rc = ui.router_cost({"router": "v5_lr"}, None, self.MONTH)
        self.assertEqual(rc["name"], "Relay offline")
        self.assertIn("no cost", rc["text"])

    def test_haiku_call_shows_tokens_rupees_and_the_month(self):
        rc = ui.router_cost({"router": "haiku"}, 0.00017, self.MONTH, False, 88.0, in_chars=22000, out_chars=140)
        self.assertTrue(rc["called_api"])
        self.assertAlmostEqual(rc["inr"], 0.015, places=3)
        self.assertEqual(rc["tokens_in_est"], 6286)
        self.assertEqual(rc["tokens_out_est"], 40)
        self.assertIn("Chosen by: Haiku 5.5", rc["text"])
        self.assertIn("Rs 0.015 for this call", rc["text"])
        self.assertNotIn("used this month", rc["text"])

    def test_a_kept_answer_costs_nothing_this_time(self):
        rc = ui.router_cost({"router": "haiku"}, 0.00017, self.MONTH, True, 88.0, 100, 100)
        self.assertTrue(rc["cached"])
        self.assertEqual(rc["inr_this_time"], 0.0)
        self.assertIn("Rs 0 this time", rc["text"])

    def test_a_cached_rules_plan_is_not_marked_cached(self):
        self.assertFalse(ui.router_cost({"router": "rules"}, None, self.MONTH, True)["cached"])

    def test_missing_month_leaves_the_total_out(self):
        self.assertNotIn("total", ui.router_cost({"router": "rules"}, None, None)["short"])


PLAN = {"rec": "sonnet", "ask": True, "why": "w", "router": "haiku", "category": "coding_agentic", "task": None,
        "options": {"sonnet": {"conf": 0.9, "effort": "medium"}, "opus": {"conf": 0.5, "effort": "high"}},
        "haiku": {"model": "sonnet", "effort": "medium", "confidence": 0.9, "usd": 0.00017, "seconds": 1.1}}
ROUTE = {"text": "please refactor this module for me", "first": False, "current": "sonnet", "chat_tokens": 20000,
         "effort": "high"}
MONTH = {"month": "2026-11", "spent_inr": 12.5, "cap_inr": 300.0, "left_inr": 287.5, "inr_per_usd": 88.0}


class TestRouteFields(V3Case):
    def setUp(self):
        super().setUp()
        self.next_plan = dict(PLAN)
        p = mock.patch("budget.status", lambda *a, **k: MONTH)
        p.start()
        self.addCleanup(p.stop)
        # picks paid with a key, whatever this PC's own config.local.json says
        self.httpd._v3_config = lambda: {"smart_router": {"plan": False}}

    def test_route_carries_index_score_and_router_cost(self):
        status, _, body = self.post_json("/route", ROUTE)
        self.assertEqual(status, 200)
        self.assertEqual(body["base"]["model"], "opus")
        self.assertEqual(body["base"]["effort"], "high")
        by = {(c["model"], c["effort"]): c for c in body["grid"]}
        self.assertEqual(by[("opus", "high")]["idx"], 100)
        self.assertLess(by[("sonnet", "low")]["idx"], by[("sonnet", "medium")]["idx"])
        self.assertLess(by[("sonnet", "medium")]["idx"], 100)
        self.assertIn("x an Opus reply", by[("sonnet", "medium")]["idx_text"])
        self.assertEqual(body["options"]["sonnet"]["idx"], by[("sonnet", "medium")]["idx"])
        rc = body["router_cost"]
        self.assertEqual(rc["name"], "Haiku 5.5")
        self.assertTrue(rc["called_api"])
        self.assertAlmostEqual(rc["inr"], 0.015, places=3)
        self.assertEqual(rc["month_inr"], 12.5)
        self.assertEqual(rc["cap_inr"], 300.0)
        self.assertIsNone(body["score"])

    def test_a_switch_event_feeds_the_running_score(self):
        _, _, body = self.post_json("/route", ROUTE)
        idx = {(c["model"], c["effort"]): c["idx"] for c in body["grid"]}[("sonnet", "medium")]
        status, _, _ = self.post_json("/event", {"event": "switched", "model": "sonnet", "effort": "medium",
                                                 "surface": "extension"}, origin=EXT_ORIGIN)
        self.assertEqual(status, 200)
        _, _, again = self.post_json("/route", {**ROUTE, "text": "a different message about files"})
        self.assertEqual(again["score"]["n"], 1)
        self.assertEqual(again["score"]["avg"], float(idx))
        self.assertEqual(again["score"]["saving_pct"], 100 - idx)

    def test_a_repeat_of_the_same_message_is_marked_as_kept(self):
        # the injected plan function bypasses the route cache, so ask the cache path directly
        self.httpd.plan_fn = None
        calls = []

        def fake_surface_plan(req, cfg):
            calls.append(cfg)
            return dict(PLAN)

        with mock.patch("route_hook.surface_plan", fake_surface_plan):
            _, _, first = self.post_json("/route", ROUTE)
            _, _, second = self.post_json("/route", ROUTE)
        self.assertFalse(first["router_cost"]["cached"])
        self.assertTrue(second["router_cost"]["cached"])
        self.assertEqual(len(calls), 1)

    def test_fast_asks_for_no_api_call_and_is_not_mixed_up_with_the_full_answer(self):
        self.httpd.plan_fn = None
        seen = []

        def fake_surface_plan(req, cfg):
            seen.append((req.get("fast"), cfg["smart_router"]["enabled"], cfg["router_v5"]["code_followups"]))
            plan = dict(PLAN, router="rules")
            plan.pop("haiku")
            return plan

        with mock.patch.object(self.httpd, "_v3_config", lambda: {"smart_router": {"enabled": True},
                                                                  "router_v5": {"code_followups": "rag"}}), \
                mock.patch("route_hook.surface_plan", fake_surface_plan):
            _, _, fast = self.post_json("/route", {**ROUTE, "fast": True})
            _, _, full = self.post_json("/route", ROUTE)
        self.assertEqual(seen[0], (True, False, "offline"))
        self.assertEqual(seen[1], (False, True, "rag"))
        self.assertEqual(fast["router_cost"]["name"], "simple rules")
        self.assertFalse(fast["router_cost"]["called_api"])
        self.assertEqual(len(seen), 2)      # separate cache entries


if __name__ == "__main__":
    unittest.main()
