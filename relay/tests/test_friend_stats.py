"""Per-friend daily use counts (4 Dec 2026, rule 117): shared_learning.friend_days and sync_friend_stats.
No internet: the fake service from test_shared_learning on 127.0.0.1, temp folders, made-up rows.
Run:  python -m unittest tests.test_friend_stats -v   (from the relay folder)
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from tests.test_shared_learning import DAY, MIN, PROOF, T0, Clock, FakeService, make_db, proof
import shared_learning as sl

FIELDS = {"date", "messages", "shown", "followed", "followed_of", "haiku", "sonnet", "opus", "fable"}
ACTIVATED = T0 - 10 * DAY


def task(db, ts, source="claude-code", model="sonnet", effort=None, excerpt="SECRET-PROMPT-TEXT", session="chat-xyz"):
    con = sqlite3.connect(db)
    cur = con.execute("INSERT INTO tasks (ts, source, session, category, model, prompt_excerpt, prompt_hash, effort) "
                      "VALUES (?,?,?,?,?,?,?,?)", (ts, source, session, "debugging", model, excerpt, "HASHVALUE", effort))
    con.commit()
    con.close()
    return cur.lastrowid


def shown(db, task_id, pick, effort=None, was_shown=1):
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE IF NOT EXISTS pick_shown (task INTEGER PRIMARY KEY, ts REAL, surface TEXT, pick TEXT, "
                "effort TEXT, shown INTEGER, source TEXT, why TEXT)")
    con.execute("INSERT OR REPLACE INTO pick_shown VALUES (?,?,?,?,?,?,?,?)",
                (task_id, 0, "code", pick, effort, was_shown, "chip", ""))
    con.commit()
    con.close()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data = self.tmp / "data"
        self.data.mkdir()
        self.db = self.data / "learning.db"
        make_db(self.db, extra_cols=True)
        self.clock = Clock()
        self.today = _dt.datetime.fromtimestamp(T0).date()

    def at(self, ago_days, hour=12):
        day = self.today - _dt.timedelta(days=ago_days)
        return _dt.datetime.combine(day, _dt.time(hour)).timestamp()


class TestDays(Base):
    def test_counts_per_local_day_only_the_routed_sources_and_no_text(self):
        a = task(self.db, self.at(1), model="sonnet")
        shown(self.db, a, "sonnet")                                            # shown, followed
        b = task(self.db, self.at(1), model="claude-opus-5-5")
        shown(self.db, b, "haiku")                                             # shown, not followed
        c = task(self.db, self.at(1), source="chat-web", model=None)
        shown(self.db, c, "opus")                                              # shown, the model used is unknown
        d = task(self.db, self.at(1), source="chat-desktop", model="haiku")
        shown(self.db, d, "haiku", was_shown=0)                                # worked out, never shown
        task(self.db, self.at(1), model="opus")                                # no row at all
        task(self.db, self.at(1), source="claude-code-test")                   # a test run: left out
        task(self.db, self.at(1), source="relay")                              # Relay's own: left out
        e = task(self.db, self.at(0), model="fable")
        shown(self.db, e, "fable")
        days = sl.friend_days(self.db, ACTIVATED, self.today)
        self.assertEqual(days, [
            {"date": (self.today - _dt.timedelta(days=1)).isoformat(), "messages": 5, "shown": 3, "followed": 1,
             "followed_of": 2, "haiku": 2, "sonnet": 1, "opus": 1, "fable": 0},
            {"date": self.today.isoformat(), "messages": 1, "shown": 1, "followed": 1, "followed_of": 1,
             "haiku": 0, "sonnet": 0, "opus": 0, "fable": 1}])
        text = json.dumps(days)
        for secret in ("SECRET", "HASH", "chat-xyz", "debugging"):
            self.assertNotIn(secret, text)

    def test_followed_uses_the_one_step_rule_when_both_efforts_are_known(self):
        near = task(self.db, self.at(1), model="opus", effort="low")
        shown(self.db, near, "sonnet", effort="max")                            # sonnet max next to opus low: followed
        far = task(self.db, self.at(1), model="sonnet", effort="low")
        shown(self.db, far, "sonnet", effort="high")                            # two steps apart: not followed
        (day,) = sl.friend_days(self.db, ACTIVATED, self.today)
        self.assertEqual((day["followed"], day["followed_of"]), (1, 2))

    def test_nothing_before_activation_or_older_than_40_days_and_none_from_the_future(self):
        task(self.db, ACTIVATED - 60)
        task(self.db, self.at(1))
        task(self.db, self.at(-2))
        self.assertEqual([d["date"] for d in sl.friend_days(self.db, ACTIVATED, self.today)],
                         [(self.today - _dt.timedelta(days=1)).isoformat()])
        task(self.db, self.at(45))
        task(self.db, self.at(39))
        dates = [d["date"] for d in sl.friend_days(self.db, 0, self.today)]
        self.assertEqual(dates[0], (self.today - _dt.timedelta(days=39)).isoformat())
        self.assertLessEqual(len(dates), sl.FRIEND_DAYS)

    def test_an_old_database_without_the_pick_table_or_the_effort_column_still_counts_messages(self):
        old = self.tmp / "old.db"
        make_db(old, extra_cols=False)
        con = sqlite3.connect(old)
        con.execute("INSERT INTO tasks (ts, source, model) VALUES (?,?,?)", (self.at(1), "claude-code", "sonnet"))
        con.commit()
        con.close()
        (day,) = sl.friend_days(old, ACTIVATED, self.today)
        self.assertEqual((day["messages"], day["shown"], day["sonnet"]), (1, 0, 0))
        self.assertEqual(sl.friend_days(self.tmp / "missing.db", ACTIVATED, self.today), [])

    def test_the_database_is_only_read(self):
        a = task(self.db, self.at(1))
        shown(self.db, a, "sonnet")
        before = self.db.read_bytes()
        sl.friend_days(self.db, ACTIVATED, self.today)
        self.assertEqual(self.db.read_bytes(), before)


class TestSync(Base):
    def setUp(self):
        super().setUp()
        self.svc = FakeService()
        self.addCleanup(self.svc.close)
        a = task(self.db, self.at(1))
        shown(self.db, a, "sonnet")

    def mk(self, proof_fn=proof, activated=ACTIVATED, version="5.2", **shared):
        cfg = {"shared": {"enabled": True, "endpoint": self.svc.url, **shared}}
        return sl.SharedLearning(cfg, data_dir=self.data, db_path=self.db, clock=self.clock, proof_fn=proof_fn,
                                 activated_fn=lambda: activated, version_fn=lambda: version)

    def sent(self):
        return [b for path, b in self.svc.posts if path == "/v1/friend_stats"]

    def test_sends_version_days_and_the_proof_only(self):
        self.assertEqual(self.mk().sync_friend_stats(), {"status": "sent", "days": 1})
        (body,) = self.sent()
        self.assertEqual(set(body), {"version", "days", "proof"})
        self.assertEqual((body["version"], body["proof"]), ("5.2", PROOF))
        self.assertEqual(set(body["days"][0]), FIELDS)
        self.assertEqual(self.svc.auths, [None])
        self.assertEqual(self.svc.agents, [sl.USER_AGENT])
        self.assertNotIn("install_id", body)

    def test_only_when_changed_and_at_most_every_25_minutes(self):
        c = self.mk()
        self.assertEqual(c.sync_friend_stats()["status"], "sent")
        self.assertEqual(c.sync_friend_stats()["status"], "gated")
        self.clock.t += 26 * MIN
        self.assertEqual(c.sync_friend_stats()["status"], "unchanged")
        task(self.db, self.at(0))
        self.clock.t += 26 * MIN
        self.assertEqual(c.sync_friend_stats()["status"], "sent")
        self.clock.t += 26 * MIN
        self.assertEqual(self.mk(version="5.3").sync_friend_stats()["status"], "sent", "a new version is sent again")
        self.assertEqual(len(self.sent()), 3)

    def test_failed_or_refused_is_tried_again(self):
        c = self.mk()
        self.svc.mode = "down"
        self.assertEqual(c.sync_friend_stats()["status"], "failed")
        self.svc.mode = "refuse"
        self.clock.t += 26 * MIN
        self.assertEqual(c.sync_friend_stats()["status"], "refused")
        self.svc.mode = "ok"
        self.clock.t += 26 * MIN
        self.assertEqual(c.sync_friend_stats()["status"], "sent")

    def test_the_owner_pc_and_an_unactivated_copy_never_send(self):
        (self.data / sl.OWNER_KEY_FILE).write_text("k" * 40, encoding="utf-8")
        self.assertEqual(self.mk(proof_fn=lambda: None).sync_friend_stats()["status"], "no_proof")
        self.assertEqual(self.mk(activated=None).sync_friend_stats()["status"], "no_proof")
        self.assertEqual(self.svc.posts, [])

    def test_off_switches(self):
        self.assertEqual(self.mk(friend_stats=False).sync_friend_stats()["status"], "disabled")
        self.assertEqual(self.mk(enabled=False).sync_friend_stats()["status"], "disabled")
        self.assertEqual(self.mk(version=None).sync_friend_stats()["status"], "nothing")
        self.assertEqual(self.svc.posts, [])

    def test_the_learning_switch_no_longer_stops_the_free_counts(self):      # rule 236
        (self.data / "learning_switch.json").write_text(json.dumps({"state": "off"}), encoding="utf-8")
        self.assertNotEqual(self.mk().sync_friend_stats()["status"], "learning_off")

    def test_tick_sends_it_and_keeps_its_old_answer(self):
        self.assertEqual(self.mk().tick(), {"sync": "synced"})
        self.assertIn("/v1/friend_stats", [p for p, _ in self.svc.posts])

    def test_version_is_the_label_or_the_stamp(self):
        folder = self.tmp / "pack"
        folder.mkdir()
        self.assertIsNone(sl.relay_version(folder))
        (folder / "pack_version.json").write_text(json.dumps({"version": "20261204.153000", "label": "5.2"}))
        self.assertEqual(sl.relay_version(folder), "5.2")
        (folder / "pack_version.json").write_text(json.dumps({"version": "20261204.153000"}))
        self.assertEqual(sl.relay_version(folder), "20261204.153000")


class TestReadmeTellsFriends(unittest.TestCase):
    def test_the_pack_readme_names_what_is_sent_and_the_switch(self):
        text = (Path(__file__).resolve().parents[2] / "relay-pack" / "src" / "README.txt").read_text(encoding="utf-8")
        self.assertIn("daily use counts", text.lower())
        self.assertIn('"friend_stats": false', text)


if __name__ == "__main__":
    unittest.main()
