"""config learning.closed (5 Dec 2026): each paid learning loop stops spending, routing is unchanged, and the last
round's spend has its own budget pool. No network, no key."""
import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import budget
import judge
from tests import needs_eval

RELAY = Path(__file__).resolve().parent.parent


def _cfg(closed: bool) -> dict:
    start = time.strftime("%Y-%m-%dT%H:%M:%S+05:30", time.localtime(time.time() - 86400))
    return {"judge": {"enabled": True, "window_days": 14, "window_start": start, "week_total_inr": [400, 250]},
            "learning": {"closed": closed}, "api_budget": {"monthly_inr": 300, "inr_per_usd": 88}}


class BudgetPoolTest(unittest.TestCase):
    def test_text_learning_has_its_own_pool(self):
        self.assertEqual(budget.pool_of("text-learning"), "text")
        self.assertEqual(budget.pool_of("text-learning-pending"), "text")
        self.assertEqual(budget.pool_of("judge-shadow-later-haiku"), "judge")
        self.assertEqual(budget.pool_of("classify"), "router")
        router, text, total = (budget.month_spend_inr(), budget.month_spend_inr(pool="text"),
                               budget.total_spend_inr())
        budget.record(1.0, "text-learning", cfg={"inr_per_usd": 88})
        self.assertAlmostEqual(budget.month_spend_inr(), router)            # not in the Rs 300 picker budget
        self.assertAlmostEqual(budget.month_spend_inr(pool="text"), text + 88.0)
        self.assertAlmostEqual(budget.total_spend_inr(), total + 88.0)    # but in all spend


class JudgeClosedTest(unittest.TestCase):
    def setUp(self):
        self.p = [mock.patch.object(judge.learning_switch, "is_on", return_value=True),
                  mock.patch.object(judge.learning_switch, "answered", return_value=True)]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()

    def test_opts_off_only_when_closed_is_true(self):
        self.assertTrue(judge.opts(_cfg(False))["enabled"])
        self.assertFalse(judge.opts(_cfg(True))["enabled"])
        for odd in ("true", 1, None):                                       # only a literal true closes it
            cfg = _cfg(False)
            cfg["learning"]["closed"] = odd
            self.assertTrue(judge.opts(cfg)["enabled"])

    def test_judge_buys_nothing(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(judge, "_judge_due") as due:
            self.assertEqual(judge.run_once(d, mock.Mock(), _cfg(True)), [])
            due.assert_not_called()

    def test_window_closed_for_msg_stats_and_picker_shadow(self):
        """msg_stats and picker_shadow (first and later messages) buy only inside judge.in_window / affordable."""
        now = time.time()
        with tempfile.TemporaryDirectory() as d:
            o = judge.in_window(d, judge.live_opts(d, _cfg(True)), now)
            self.assertFalse(o["enabled"])
            self.assertFalse(o.get("window"))
            self.assertFalse(judge.affordable(o, 0.0, now))
            self.assertTrue(judge.live_opts(d, _cfg(False))["enabled"])

    def test_picker_shadow_stops(self):
        try:
            import picker_shadow
        except ImportError as e:
            self.skipTest(f"picker_shadow needs {e.name}")
        now = time.time()
        cfg = {**_cfg(True), "smart_router": {"enabled": True}}           # the picker itself stays on
        with tempfile.TemporaryDirectory() as d, mock.patch.object(budget, "data_dir", return_value=Path(d)):
            self.assertFalse(picker_shadow._learning(d, cfg, now).get("window"))
            self.assertFalse(picker_shadow.may_spend(0.0, cfg, now))
            plan = mock.Mock()
            self.addCleanup(picker_shadow._chats.clear)
            picker_shadow.chat(7, "a made-up first message about tea", "extension", "17p", 0, now)
            self.assertEqual(picker_shadow.run_once(d, cfg, plan, now=now, projects=Path(d)), 0)
            plan.assert_not_called()
            self.assertFalse((Path(d) / picker_shadow.FILE_NAME).exists())
            self.assertFalse((Path(d) / picker_shadow.TEXT_NAME).exists())

    def test_worker_skips_the_retrain(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(judge, "run_once", return_value=[]):
            for closed, called in ((True, False), (False, True)):
                w = judge.Worker(d, mock.Mock, lambda: _cfg(closed))
                w.retrain = mock.Mock()
                w.last_stats = time.time() + 3600                          # no stats pass in this test
                w.tick(_cfg(closed), now=time.time())
                self.assertEqual(w.retrain.step.called, called)
                self.assertEqual(w.retrain.poke.called, called)


@needs_eval
class NightlyClosedTest(unittest.TestCase):
    def test_closed_trains_nothing(self):
        import nightly_improve
        self.assertTrue(nightly_improve.closed({"learning": {"closed": True}}))
        self.assertFalse(nightly_improve.closed({"learning": {"closed": False}}))
        with mock.patch.object(nightly_improve, "closed", return_value=True), \
                mock.patch.object(nightly_improve.learning_switch, "is_on", return_value=True), \
                mock.patch.object(nightly_improve, "run") as run, mock.patch("builtins.print") as out:
            self.assertEqual(nightly_improve.main([]), 0)
            run.assert_not_called()
            self.assertIn("learning_closed", str(out.call_args))


class RoutingUnchangedTest(unittest.TestCase):
    def test_same_routing_inputs_either_way(self):
        live = json.loads((RELAY / "config.json").read_text(encoding="utf-8"))
        self.assertIn(live["learning"]["closed"], (True, False))            # his copy: closed since 5 Dec 2026
        live["learning"]["closed"] = False                                  # compare open against closed
        shut = copy.deepcopy(live)
        shut["learning"]["closed"] = True
        import smart_route
        self.assertEqual(smart_route._opts(live), smart_route._opts(shut))
        import learning
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "learning.db"
            a, b = learning.Learning(db, config=live), learning.Learning(db, config=shut)
            t = a.log_task("claude-code", "debugging", "sonnet", "ask", "a made-up message about a slow laptop")
            a.record_outcome(t, "user", "good", candidate="haiku")
            for cat in ("debugging", "factual_qa", "coding_agentic"):
                self.assertEqual(a.confidence(cat), b.confidence(cat))
                self.assertEqual(a.recommend(cat, "free"), b.recommend(cat, "free"))
            self.assertEqual((a.min_evidence, a.pass_rate, a.fail_rate), (b.min_evidence, b.pass_rate, b.fail_rate))


if __name__ == "__main__":
    unittest.main()
