"""plan_meter.py: what Relay takes of the person's Claude plan.

    python -m unittest tests.test_plan_meter -v
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import budget  # noqa: E402
import offload_plan  # noqa: E402
import plan_meter  # noqa: E402
import server  # noqa: E402
import smart_route  # noqa: E402

NOW = dt.datetime(2026, 12, 31, 12, 0, tzinfo=budget.IST).timestamp()      # a Thursday
HAIKU = {"model": "claude-haiku-5-5", "usage": {"input_tokens": 1000, "output_tokens": 100}}    # US$0.00015
SECOND = {"model": "claude-sonnet-5-6", "usage": {"input_tokens": 1000, "output_tokens": 100}}      # US$0.003


class MeterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="relay-meter-")
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def summary(self, owner=True, week_usd=1.0, plan="max20", now=NOW):
        with mock.patch.object(plan_meter, "WEEK_USD", {"max20": week_usd} if week_usd else {}), \
                mock.patch.object(offload_plan, "owners_copy", lambda folder=None: owner):
            return plan_meter.summary({"offload": {"plan": plan}}, now)

    def test_counts_this_weeks_questions_tokens_and_share(self):
        for kind, reply, age in (("classify-10p", HAIKU, 60), ("classify-opus-10p", SECOND, 59),
                                 ("classify-chat", HAIKU, 2 * 86400), ("classify-chat-think", HAIKU, 2 * 86400),
                                 ("handover", HAIKU, 5 * 86400), ("classify", HAIKU, 8 * 86400)):
            plan_meter.record(kind, reply, NOW - age)
        got = self.summary()
        # no reset time from a reply: the week starts Monday 00:00 in India, so Saturday's handover is not in it
        self.assertEqual((got["questions"], got["tokens"], got["used_percent"]), (4, 4400, None))
        self.assertAlmostEqual(got["week_percent"], 0.345)

    def test_the_headers_say_the_week_and_how_full_it_is(self):
        reset = NOW - 3600      # already passed: the next one is a week later
        said = {**HAIKU, "usage": {**HAIKU["usage"], "week_used": 0.91, "week_reset": reset}}
        plan_meter.record("classify", HAIKU, NOW - 7200)      # before the reset: not this week
        plan_meter.record("classify", said, NOW - 60)
        got = self.summary()
        self.assertEqual((got["questions"], got["used_percent"]), (1, 91))

    def test_a_used_up_fable_week_is_remembered_until_a_reply_says_otherwise(self):
        data = Path(os.environ["RELAY_DATA_DIR"])
        said = lambda used: {**HAIKU, "usage": {**HAIKU["usage"], "fable_used": used, "fable_reset": NOW + 3600}}
        self.assertFalse(plan_meter.fable_full(data, NOW))        # nothing said: unknown is open
        for reply, full in ((said(1.0), True), (HAIKU, True), (said(0.2), False)):   # a reply without it keeps it
            plan_meter.record("classify", reply, NOW)
            self.assertIs(plan_meter.fable_full(data, NOW), full)

    def test_no_share_is_invented(self):
        plan_meter.record("classify", HAIKU, NOW - 60)
        for other in ({"owner": False}, {"plan": "pro"}, {"week_usd": None}):
            got = self.summary(**other)
            self.assertEqual((got["questions"], got["week_percent"]), (1, None), other)

    def test_kept_60_days_and_nothing_toward_the_money_caps(self):
        plan_meter.record("classify", HAIKU, NOW - 61 * 86400)
        plan_meter.record("classify", HAIKU, NOW)
        with plan_meter._db() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM plan_calls").fetchone()[0], 1)
        self.assertEqual((budget.month_spend_inr(NOW), budget.total_spend_inr()), (0, 0))

    def test_a_broken_file_or_reply_never_raises(self):
        plan_meter.record("classify", None)
        budget.db_path().parent.mkdir(parents=True, exist_ok=True)
        budget.db_path().write_bytes(b"not a database, not at all" * 100)
        plan_meter.record("classify", HAIKU)
        self.assertIsNone(plan_meter.summary({}))

    def test_a_plan_answer_is_recorded_by_its_kind(self):
        reply = {**HAIKU, "content": [{"type": "text", "text": "x"}]}
        config = {"smart_router": {"plan": True}}
        with mock.patch.object(smart_route, "_ask_plan", lambda *a: ("ok", reply)):
            r = smart_route._request(smart_route._opts(config), config, [], "secret words", 50, 1.0, None, "classify", False, last={})
        self.assertEqual(r, "x")
        with plan_meter._db() as con:
            row = con.execute("SELECT kind, model, inp, out FROM plan_calls").fetchall()
        self.assertEqual(row, [("classify", "claude-haiku-5-5", 1000, 100)])
        self.assertNotIn(b"secret words", budget.db_path().read_bytes())

    def test_the_status_route_carries_it(self):
        relay = mock.Mock()
        relay.status.return_value = {}
        plan_meter.record("classify", HAIKU)
        httpd = server.make_server(relay, "127.0.0.1", 0)
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        with urllib.request.urlopen("http://127.0.0.1:%d/api/status" % httpd.server_address[1], timeout=15) as r:
            self.assertEqual(json.load(r)["plan_use"]["questions"], 1)


if __name__ == "__main__":
    unittest.main()
