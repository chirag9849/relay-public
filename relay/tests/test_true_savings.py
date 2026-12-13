"""true_savings.py on small made-up transcripts in a temp folder (never his real chats or data). No model call."""
import json
import os
import time
from pathlib import Path
from unittest import mock

import daily_savings as DS
import true_savings as TS
from tests.test_daily_savings import Base, grow, ist

ON = {"true_savings": {"enabled": True}}


class TrueBase(Base):
    def setUp(self):
        super().setUp()
        self.data = Path(self.tmp) / "data"
        self.data.mkdir()
        p = mock.patch("budget.data_dir", return_value=self.data)
        p.start()
        self.addCleanup(p.stop)
        self.true_out = Path(self.tmp) / TS.NAME

    def run_true(self, cfg=ON, **kw):
        with mock.patch.object(TS, "settings", return_value=cfg["true_savings"]):
            DS.run(root=self.root, db=self.db, out=self.out, base=dict(DS.BASE), window_now_k=300)
        return json.loads(self.true_out.read_text(encoding="utf-8")) if self.true_out.exists() else None

    def prompts(self, sid, before):
        """Typed prompts before the requests at these positions (the replay keeps one model per prompt turn)."""
        path = Path(self.root, "proj-a", sid + ".jsonl")
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        for i in sorted(before, reverse=True):
            lines.insert(i, json.dumps({"type": "user", "message": {"role": "user", "content": "go on %d" % i}},
                                       separators=(",", ":")) + "\n")
        path.write_text("".join(lines), encoding="utf-8")

    def rows(self, rows):
        (self.data / "msg_stats.json").write_text(json.dumps({"rows": rows}), encoding="utf-8")

    def assert_steps_add_up(self, t):
        self.assertAlmostEqual(t["dashboard_pct"] - t["reread_pts"] - t["tests_pts"] - t["redo_pts"], t["saved_pct"],
                               delta=0.02)


class Steps(TrueBase):
    def test_no_switch_no_test_no_check_equals_the_dashboard(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000, 120_000]))
        got = self.run_true()
        t = got["total"]
        self.assertEqual((t["reread_pts"], t["tests_pts"], t["redo_pts"]), (0.0, 0.0, 0.0))
        self.assertEqual(t["saved_pct"], t["dashboard_pct"])
        self.assertTrue(got["missing"]["redo"])        # nothing checked: the redo step cannot be worked out
        self.assertTrue(got["missing"]["friends"])

    def test_mid_chat_switch_counts_the_reread(self):
        reqs = grow(ist(28, 9), [150_000, 160_000, 170_000]) + grow(ist(28, 9, 5), [180_000, 190_000], fam="sonnet")
        self.chat(reqs)
        self.prompts("s1", [0, 3])
        dash = DS.run(root=self.root, db=self.db, out=self.out, base=dict(DS.BASE), window_now_k=300)["total"]
        os.remove(self.out)
        t = self.run_true()["total"]
        self.assertEqual(t["dashboard_pct"], dash["saved_pct"])
        self.assertGreater(t["reread_pts"], 0)
        self.assertLess(t["saved_pct"], t["dashboard_pct"])
        self.assert_steps_add_up(t)

    def test_test_helpers_are_left_out(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000]))
        self.chat(grow(ist(28, 10), [60_000, 70_000, 80_000], fam="sonnet"), helper="agent-1")
        meta = Path(self.root, "proj-a", "s1", "subagents", "agent-1.meta.json")
        meta.write_text(json.dumps({"description": "judging the replies blind"}), encoding="utf-8")
        got = self.run_true()
        t = got["total"]
        self.assertGreater(t["tests_pts"], 0)
        self.assertEqual(t["test_days"], 1)
        self.assertTrue(got["days"][0]["test_day"])
        self.assert_steps_add_up(t)

    def test_failed_cheap_turns_come_out(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000], fam="sonnet"))
        self.rows([{"ts": ist(28, 9), "pick": "sonnet", "used": "sonnet", "verdict": "wrong", "used_cost": 0.002,
                    "pick_cost": 0.002},
                   {"ts": ist(28, 9), "pick": "sonnet", "used": "sonnet", "verdict": "right", "used_cost": 0.002,
                    "pick_cost": 0.002}])
        got = self.run_true()
        t = got["total"]
        self.assertFalse(got["missing"]["redo"])
        self.assertGreater(t["redo_pts"], 0)
        self.assertEqual((t["failed_turns"], t["checked_weak"]), (1, 2))
        self.assertLessEqual(t["saved_pct"], t["bound_pct"])
        self.assert_steps_add_up(t)


class Switches(TrueBase):
    def test_off_writes_nothing_and_the_dashboard_is_unchanged(self):
        self.chat(grow(ist(28, 9), [150_000, 160_000]) + grow(ist(28, 9, 5), [170_000], fam="sonnet"))
        self.assertIsNone(self.run_true(cfg={"true_savings": {"enabled": False}}))
        before = json.loads(Path(self.out).read_text(encoding="utf-8"))
        os.remove(self.out)
        self.run_true()
        after = json.loads(Path(self.out).read_text(encoding="utf-8"))
        before.pop("generated_at"), after.pop("generated_at")
        self.assertEqual(before, after)

    def test_at_most_every_few_hours(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000]))
        self.run_true()
        stamp = self.true_out.stat().st_mtime
        self.assertIsNone(TS.refresh([], [], out=self.true_out, cfg=ON, now=stamp + 60))
        self.assertIsNotNone(TS.refresh([], [], out=self.true_out, cfg=ON, now=stamp + 60, force=True))

    def test_fails_open(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000]))
        self.run_true()
        old = self.true_out.read_text(encoding="utf-8")
        with mock.patch("score.test_flags", side_effect=RuntimeError):
            self.assertIsNone(TS.refresh([], [], out=self.true_out, cfg=ON, force=True))
        self.assertEqual(self.true_out.read_text(encoding="utf-8"), old)

    def test_kept_day_survives_deleted_transcripts(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000, 120_000]))
        self.chat(grow(ist(29, 9), [100_000, 110_000]), sid="s2")
        first = self.run_true()
        os.remove(os.path.join(self.root, "proj-a", "s1.jsonl"))
        os.utime(self.true_out, (time.time() - 86400, time.time() - 86400))
        again = self.run_true()
        self.assertEqual([d["date"] for d in again["days"]], [d["date"] for d in first["days"]])
        self.assertEqual(again["total"]["requests"], first["total"]["requests"])


class Privacy(TrueBase):
    def test_no_text_ids_or_paths(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000]), sid="secretchatid")
        raw = (json.dumps(self.run_true()))
        for bad in ("secretchatid", "private words", self.root):
            self.assertNotIn(bad, raw)

    def test_union_skip(self):
        self.assertEqual(TS.union_skip({"d1": "abc"}, {"d1": ("x", "y"), "d2": ("z",)}),
                         {"d1": ("abc", "x", "y"), "d2": ("z",)})


if __name__ == "__main__":
    import unittest
    unittest.main()


class HaikuFirstAgrees(TrueBase):
    def test_dashboard_and_true_savings_agree_on_a_checked_and_redone_haiku_helper(self):
        from tests.test_daily_savings import HaikuFirst
        hf = HaikuFirst("test_no_brief_words_are_kept")
        hf.root, hf.n, hf.chat = self.root, 0, self.chat
        rows = hf.setup_task()
        with mock.patch.object(DS, "haiku_rows", return_value=rows):
            got = self.run_true()
        dash = json.loads(Path(self.out).read_text(encoding="utf-8"))["total"]
        t = got["total"]
        self.assertEqual((t["reread_pts"], t["tests_pts"], t["redo_pts"]), (0.0, 0.0, 0.0))
        self.assertEqual(t["dashboard_pct"], dash["saved_pct"])
        self.assertEqual(t["saved_pct"], dash["saved_pct"])
        self.assertEqual(t["helpers_pts"], dash["helpers_pts"])


class OffloadStep(TrueBase):
    """13 Dec 2026: the free-model step, separate from the true figure."""

    def store(self, rows):
        import offload
        st = offload.Store(self.data / "offload.db")
        for day, verdict, saved in rows:
            oid = st.add(status="done", kind="summarize", provider="p", model="m", answer_tokens=1000, task_tokens=50,
                         claude_model="opus", saved_usd=0.0)
            st.set_verdict(oid, verdict, saved) if verdict else None
            st._exec("UPDATE offload SET day=? WHERE id=?", (day, oid))
        return st

    DAYS = [{"date": "2026-12-10"}, {"date": "2026-12-11"}]

    def test_no_database_is_zero(self):
        self.assertEqual(TS.offload_step(self.DAYS, 10.0),
                         {"offload_pts": 0.0, "offload_tasks": 0, "offload_checked": 0})

    def test_no_verdicts_is_zero_points_but_counts_the_tasks(self):
        self.store([("2026-12-10", None, 0.0), ("2026-12-11", None, 0.0)])
        got = TS.offload_step(self.DAYS, 10.0)
        self.assertEqual((got["offload_pts"], got["offload_tasks"], got["offload_checked"]), (0.0, 2, 0))

    def test_points_are_stored_saving_over_the_base_and_only_kept_tasks_count_as_checked(self):
        self.store([("2026-12-10", "accepted", 0.2), ("2026-12-11", "fixed", 0.1), ("2026-12-11", "rejected", 0.0),
                    ("2026-12-01", "accepted", 5.0)])      # a day the replay does not cover is left out of the points
        got = TS.offload_step(self.DAYS, 10.0)
        self.assertEqual(got["offload_pts"], 3.0)
        self.assertEqual((got["offload_tasks"], got["offload_checked"]), (4, 3))

    def test_zero_base_and_a_damaged_file_fail_open(self):
        self.store([("2026-12-10", "accepted", 0.2)])
        self.assertEqual(TS.offload_step(self.DAYS, 0.0)["offload_pts"], 0.0)
        (self.data / "offload.db").write_bytes(b"not a database")
        self.assertEqual(TS.offload_step(self.DAYS, 10.0), {"offload_pts": 0.0, "offload_tasks": 0, "offload_checked": 0})

    def test_the_true_file_carries_the_step_and_the_steps_still_add_up(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000, 120_000]))
        got = self.run_true()
        t = got["total"]
        self.assertEqual((t["offload_pts"], t["offload_tasks"], t["offload_checked"]), (0.0, 0, 0))
        self.assert_steps_add_up(t)
        self.assertNotIn("offload_pts", json.dumps(got["days"]))
