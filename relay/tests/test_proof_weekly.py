"""proof_weekly.py: freeze once per week, score a due week once, refuse a changed frozen router, numbers-only summary.
Temp folders only; router picks are faked (the real weights are the owner's, not in the repo)."""
import datetime
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import proof
import proof_weekly as PW


def ts(y, m, d, h=12):
    return datetime.datetime(y, m, d, h, tzinfo=datetime.timezone.utc).timestamp()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.weights = self.data / "w.json"
        self.weights.write_text(json.dumps({"v": 1}), encoding="utf-8")
        self.ledger = self.data / "proof_ledger.jsonl"
        self.folder = self.data / PW.FROZEN_DIR

    def tearDown(self):
        self.tmp.cleanup()


class Freeze(Base):
    def test_once_per_week(self):
        now = ts(2026, 12, 2)                       # Wednesday of 2026-W49
        a = PW.freeze(now, self.weights, self.folder, self.ledger)
        self.assertEqual(a["week"], "2026-W50")
        self.weights.write_text(json.dumps({"v": 2}), encoding="utf-8")
        b = PW.freeze(now + 3600, self.weights, self.folder, self.ledger)
        self.assertEqual(a["hash"], b["hash"])
        self.assertEqual(json.loads((self.folder / "2026-W50.json").read_text())["v"], 1)
        self.assertEqual(len(proof.read(self.ledger)), 1)

    def test_week_start(self):
        self.assertEqual(PW.week_start("2026-W50").date().isoformat(), "2026-12-07")


class Scoring(Base):
    def labels(self, salt):
        out, i = [], 0
        while len(out) < 12:
            i += 1
            if proof.is_sealed(i, salt):
                out.append({"id": i, "ideal": "sonnet" if len(out) % 2 else "opus", "text": "x", "ctx": {}})
        return out

    def test_due_then_scored_once(self):
        PW.freeze(ts(2026, 12, 2), self.weights, self.folder, self.ledger)       # rule for W50
        self.assertIsNone(PW.due_week(ts(2026, 12, 14), self.ledger))            # W50 ended, grace not over
        self.assertEqual(PW.due_week(ts(2026, 12, 16), self.ledger), "2026-W50")
        self.weights.write_text(json.dumps({"v": 2}), encoding="utf-8")            # the router retrained since
        salt = "s"
        labels = self.labels(salt)
        times = {r["id"]: ts(2026, 12, 9) for r in labels}
        times[999] = ts(2026, 12, 9)                                              # unsealed or unlabelled: ignored
        with mock.patch.object(PW, "picks", side_effect=lambda w, rows: [1] * len(rows) if w["v"] == 1 else
                               [2 if r["ideal"] == "opus" else 1 for r in rows]):
            res = PW.score("2026-W50", labels, times, self.folder, self.weights, self.ledger, salt)
        self.assertEqual(res["n"], 12)
        self.assertEqual(res["this_week"]["right"], 12)
        self.assertEqual(res["last_week"]["right"], 6)
        self.assertEqual(res["verdict"], "better")
        self.assertIsNone(PW.due_week(ts(2026, 12, 20), self.ledger))
        with mock.patch.object(PW, "picks", return_value=[0] * 12):
            again = PW.score("2026-W50", labels, times, self.folder, self.weights, self.ledger, salt)
        self.assertTrue(again.get("already_scored"))
        self.assertEqual(again["this_week"]["right"], 12)

    def test_changed_frozen_router_refused(self):
        PW.freeze(ts(2026, 12, 2), self.weights, self.folder, self.ledger)
        (self.folder / "2026-W50.json").write_text("{\"v\": 9}", encoding="utf-8")
        with self.assertRaises(ValueError):
            PW.score("2026-W50", [], {}, self.folder, self.weights, self.ledger, "s")
        self.assertEqual([r["kind"] for r in proof.read(self.ledger)], ["rule"])

    def test_messages_outside_the_week_left_out(self):
        PW.freeze(ts(2026, 12, 2), self.weights, self.folder, self.ledger)
        labels = self.labels("s")
        times = {r["id"]: ts(2026, 12, 15) for r in labels}                       # next week
        with mock.patch.object(PW, "picks", side_effect=lambda w, rows: [1] * len(rows)):
            res = PW.score("2026-W50", labels, times, self.folder, self.weights, self.ledger, "s")
        self.assertEqual(res["n"], 0)


class Summary(Base):
    def test_numbers_only(self):
        PW.freeze(ts(2026, 12, 2), self.weights, self.folder, self.ledger)
        rows = [{"id": i, "ts": ts(2026, 12, 9), "truth": 1 + (i % 2), "old": 1, "new": 1 + (i % 2)} for i in range(10)]
        proof.weekly("2026-W50", rows, self.ledger)
        s = PW.summary(self.ledger)
        self.assertTrue(s["intact"])
        self.assertEqual(s["last"]["week"], "2026-12-07")
        self.assertEqual(s["last"]["right_pct"], 100.0)
        self.assertEqual(s["last"]["sonnet_right_pct"], 50.0)
        for v in list(s["last"].values()) + list(s["trend"].values()):
            self.assertIsInstance(v, (int, float, bool, str, type(None)))
        self.assertNotIn("ids_sha", json.dumps(s))

    def test_empty(self):
        s = PW.summary(self.ledger)
        self.assertEqual((s["weeks"], s["last"], s["next_week"]), (0, None, None))


class Run(Base):
    def test_run_freezes_and_writes_summary(self):
        out = PW.run(now=ts(2026, 12, 2), data=self.data, weights=self.weights)
        self.assertEqual(out["result"], "ok")
        self.assertEqual(out["done"], [])
        self.assertTrue((self.data / PW.SUMMARY_NAME).is_file())

    def test_broken_ledger_stops(self):
        PW.freeze(ts(2026, 12, 2), self.weights, self.folder, self.ledger)
        text = self.ledger.read_text().replace("2026-W50", "2026-W51")
        self.ledger.write_text(text)
        self.assertEqual(PW.run(now=ts(2026, 12, 3), data=self.data, weights=self.weights)["result"], "ledger_broken")

    def test_off_by_setting(self):
        with mock.patch.object(PW.config_file, "load", return_value={"proof": {"enabled": False}}), \
             mock.patch.object(PW, "run") as run, mock.patch("builtins.print"):
            self.assertEqual(PW.main([]), 0)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
