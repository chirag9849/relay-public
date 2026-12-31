"""config learning.closed (5 Dec 2026): each paid learning loop stops spending, routing is unchanged, and the last
round's spend has its own budget pool. No network, no key."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

import budget

RELAY = Path(__file__).resolve().parent.parent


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
                self.assertEqual(a.recommend(cat, "free"), b.recommend(cat, "free"))
            self.assertEqual((a.min_evidence, a.pass_rate, a.fail_rate), (b.min_evidence, b.pass_rate, b.fail_rate))


if __name__ == "__main__":
    unittest.main()
