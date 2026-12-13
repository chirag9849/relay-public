"""Tests for nightly_improve.py: temp folders and made-up prompts only; no network, no key, no live data or weights.

    python -m unittest tests.test_nightly_improve -v
"""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RELAY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RELAY))
import learning  # noqa: E402
import proof  # noqa: E402

try:
    import numpy  # noqa: F401
    import nightly_improve as N
except ImportError:  # pragma: no cover
    N = None

WORDS = {"haiku": ("translate this short line", "low"), "sonnet": ("fix the broken login script", "medium"),
         "opus": ("design the whole billing system", "high")}
RAGNAME = "fake_rag.json"


def made_up_base():
    """45 made-up labelled prompts, a third held out, and a saved "Haiku" answer for each."""
    rows, rag = [], {}
    for model, (words, effort) in WORDS.items():
        for i in range(15):
            first = i % 2 == 0
            key = f"t:{model}{i}"
            rows.append({"key": key, "id": key, "set": "code", "first": first, "text": f"{words} number {'x' * i}",
                         "ideal": model, "effort": effort, "heldout": i % 3 == 0,
                         "ctx": {"first": first, "current": None if first else "sonnet"}})
            rag[key] = {"model": model, "effort": effort}
    return rows, rag


def counts(right, weak):
    return {m: {"n": 10, "right": right, "weak": weak, "effort_right": 5} for m in ("rag", "lr")}


def isolate(test, data: Path, proof_on: bool = False) -> None:
    """This test's own data folder, and a config with the weekly proof as given. read_labels reads config.json (and
    the PC's config.local.json); with "proof" on there, a new random salt sealed about 1 message in 4, so on 4 Dec the
    PC run lost judged rows by chance (not by date) and left proof_salt.txt in the shared test folder."""
    p = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(data)})
    p.start()
    test.addCleanup(p.stop)
    c = mock.patch("config_file.load", return_value={"proof": {"enabled": proof_on}})
    c.start()
    test.addCleanup(c.stop)


def snapshot(folder: Path) -> dict:
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


@unittest.skipIf(N is None, "needs numpy, like the trainer")
class NightlyImproveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base, cls.rag = made_up_base()
        cls.start = N.T.build(cls.base, cls.rag, cls.rag, RAGNAME)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.data = self.dir / "data"
        self.weights = self.dir / "weights.json"
        self.weights.write_text(json.dumps(self.start), encoding="utf-8")
        self.db = self.data / "learning.db"
        isolate(self, self.data)
        self.learn = learning.Learning(self.db)
        self.good = self.judged("sonnet", "auto", "same", "zebra secret words for the first judged message")
        self.bad = self.judged("sonnet", "auto", "claude_better", "second judged message in the same chat")

    def judged(self, cand, judge_name, verdict, text, source="claude-code", session="s1", sensitive=False,
               note="judge pair: made up"):
        task = self.learn.log_task(source, "debugging", cand, "ask", text, session=session, sensitive=sensitive)
        self.learn.record_outcome(task, judge_name, verdict, candidate=cand, note=note)
        return task

    def run_once(self, **kw):
        return N.run(self.weights, self.db, self.data, base=self.base, haiku=self.rag, rag=self.rag, **kw)

    def log_lines(self):
        p = self.data / N.LOG_NAME
        return p.read_text(encoding="utf-8").splitlines() if p.exists() else []

    def test_labels_leave_out_anything_that_never_ran_or_is_not_real_use(self):
        self.judged("haiku", "estimate", "same", "an estimate only", session="s2")
        self.judged("haiku", "auto", "same", "an old guess stored as auto", session="s3",
                    note="msg_stats rubric_pick: guess")
        self.judged("haiku", "user", "declined", "he said no to the switch", session="s4")
        self.judged("haiku", "user", "good", "automated test", source="claude-code-test", session="s5")
        self.judged("haiku", "user", "good", "something private", sensitive=True, session="s6")
        rated = self.judged("haiku", "user", "good", "his own rating counts", session="s7", note="")
        self.judged("haiku", "auto", "same", "a kind nobody has listed", session="s8", note="judge outcome: made up")
        self.judged("haiku", "auto", "same", "an auto verdict with no kind", session="s9", note="")
        ran = self.judged("haiku", "auto", "same", "a tool turn the model itself ran", session="s10",
                          note="msg_stats rubric: made up")
        before = snapshot(self.data)
        rows = N.read_labels(self.db)
        self.assertEqual({r["id"]: r["ideal"] for r in rows},
                         {self.good: "sonnet", self.bad: "opus", rated: "haiku", ran: "haiku"})
        self.assertEqual({r["id"]: r["first"] for r in rows},
                         {self.good: True, self.bad: False, rated: True, ran: True})
        self.assertTrue(all(r["effort"] is None for r in rows))
        self.assertEqual(snapshot(self.data), before)
        self.assertEqual(len(self.learn.export_rows()), 11)

    def test_proof_on_leaves_the_sealed_rows_out_with_this_folders_salt_only(self):
        isolate(self, self.data, proof_on=True)
        ids = [self.judged("haiku", "user", "good", f"rated message {i}", session=f"r{i}", note="") for i in range(40)]
        ids += [self.good, self.bad]
        (self.data / "proof_salt.txt").write_text("fixed", encoding="utf-8")
        before = snapshot(self.data)
        kept = {r["id"] for r in N.read_labels(self.db)}
        self.assertEqual(kept, {i for i in ids if not proof.is_sealed(i, "fixed")})
        self.assertTrue(0 < len(kept) < len(ids))
        self.assertEqual(snapshot(self.data), before)              # the salt was read, nothing written
        self.assertEqual({r["id"] for r in N.read_labels(self.db, keep_sealed=True)}, set(ids))

    def test_dry_run_trains_and_scores_but_changes_nothing(self):
        before = snapshot(self.dir)
        row = self.run_once(dry_run=True)
        self.assertIn(row["result"], ("adopted", "kept"))
        self.assertEqual(row["held_out"]["current"]["lr"]["n"], 15)
        self.assertEqual(row["all_rows"]["retrained"]["rag"]["n"], 45)  # judged messages are never scored
        self.assertEqual(snapshot(self.dir), before)

    def test_adopts_when_no_worse_then_has_nothing_new_to_learn(self):
        live = json.loads(json.dumps(self.start))
        for tables in live["levels"].values():
            tables["balanced"]["q"] = 0.123  # a value tuning would never pick: it must come through untouched
        live["calibration"]["lr"]["balanced"]["right"] = [[0.5, 0.321]]
        live["effort_calibration"]["lr"] = [[0.5, 0.456]]
        live["tuned_metrics"] = {"made": "up"}
        self.weights.write_text(json.dumps(live), encoding="utf-8")
        old = self.weights.read_bytes()
        with mock.patch.object(N, "score", return_value=counts(8, 1)):  # a tie is "not worse"
            row = self.run_once()
        self.assertEqual(row["result"], "adopted")
        self.assertEqual((self.dir / row["backup"]).read_bytes(), old)
        new = json.loads(self.weights.read_text(encoding="utf-8"))
        self.assertEqual(new["extra_labels"], [[self.good, "sonnet"], [self.bad, "opus"]])
        self.assertEqual(new["trained_on"], 45)
        for key in N.FROZEN:
            self.assertEqual(new[key], live[key], key)
        self.assertNotEqual(new["model"], live["model"])  # the weights themselves were retrained
        self.assertNotIn("zebra secret words", self.weights.read_text(encoding="utf-8"))
        self.assertEqual(self.run_once()["result"], "no_new_labels")
        self.assertEqual(len(list(self.dir.glob("weights.json.bak-*"))), 1)
        lines = self.log_lines()
        self.assertEqual([json.loads(ln)["result"] for ln in lines], ["adopted", "no_new_labels"])
        self.assertNotIn("judged message", "".join(lines))

    def check_kept(self, scores):
        old = self.weights.read_bytes()
        with mock.patch.object(N, "score", side_effect=scores):
            row = self.run_once()
        self.assertEqual(row["result"], "kept")
        self.assertEqual(self.weights.read_bytes(), old)
        self.assertEqual(list(self.dir.glob("weights.json.*")), [])
        self.assertEqual(json.loads(self.log_lines()[-1])["result"], "kept")

    def test_keeps_the_old_model_when_it_would_under_pick_more(self):
        # calls in order: held-out current, held-out retrained, all rows current, all rows retrained
        self.check_kept([counts(8, 1), counts(9, 2), counts(8, 1), counts(8, 1)])

    def test_keeps_the_old_model_when_the_actual_file_is_less_accurate(self):
        self.check_kept([counts(8, 1), counts(8, 1), counts(8, 1), counts(7, 1)])

    def test_score_uses_the_given_weights_and_puts_the_old_ones_back(self):
        cache = dict(N.R5._CACHE)
        out = N.score(self.start, self.base, {})
        self.assertEqual(out["rag"]["n"], 0)  # no saved answer, nothing scored
        self.assertEqual(out["lr"]["n"], 45)
        self.assertGreater(out["lr"]["right"], 30)
        self.assertEqual(N.R5._CACHE, cache)
        self.assertFalse(N.no_worse(out, out))  # a mode with nothing to score never passes

    def test_a_missing_store_is_an_error_not_an_empty_label_set(self):
        old = self.weights.read_bytes()
        with self.assertRaises(FileNotFoundError):
            N.run(self.weights, self.dir / "nowhere.db", self.data)
        self.assertEqual(self.weights.read_bytes(), old)


@unittest.skipIf(N is None, "needs numpy, like the trainer")
class MainTests(unittest.TestCase):
    """The after-each-judged-message runs (owner, 28 Nov): the switch, nothing twice, never two at once."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        isolate(self, self.data)
        self.learn = learning.Learning(self.data / "learning.db")
        self.judged("first judged message")

    def judged(self, text):
        task = self.learn.log_task("claude-code", "debugging", "sonnet", "ask", text, session="s1")
        self.learn.record_outcome(task, "auto", "same", candidate="sonnet", note="judge pair: made up")

    def main(self, *args):
        def fake_run(weights, db, data_dir, dry_run=False, **kw):
            N._log(Path(data_dir), {"ts": 1, "result": "kept", "labels_sig": N.labels_sig(N.read_labels(db))})
            return {"result": "kept"}
        with mock.patch.object(N, "run", side_effect=fake_run) as run, mock.patch("builtins.print") as out:
            code = N.main(list(args))
        return code, run.call_count, json.loads(out.call_args[0][0])["result"]

    def test_switched_off_trains_nothing(self):
        (self.data / "learning_switch.json").write_text(json.dumps({"state": "off"}), encoding="utf-8")
        self.assertEqual(self.main(), (0, 0, "learning_off"))
        self.assertEqual(self.main("--if-new"), (0, 0, "learning_off"))

    def test_if_new_trains_only_when_the_labels_changed(self):
        self.assertEqual(self.main("--if-new"), (0, 1, "kept"))
        self.assertEqual(self.main("--if-new"), (0, 0, "unchanged"))
        self.judged("second judged message")
        self.assertEqual(self.main("--if-new"), (0, 1, "kept"))

    def test_two_runs_never_train_at_once(self):
        with N.only_one(self.data) as first:
            self.assertTrue(first)
            self.assertEqual(self.main(), (3, 0, "busy"))
        self.assertEqual(self.main(), (0, 1, "kept"))

    def test_a_real_run_writes_the_signature_of_the_labels_it_used(self):
        base, rag = made_up_base()
        weights = self.data / "weights.json"
        weights.write_text(json.dumps(N.T.build(base, rag, rag, RAGNAME)), encoding="utf-8")
        row = N.run(weights, self.data / "learning.db", self.data, base=base, haiku=rag, rag=rag)
        self.assertEqual(row["labels_sig"], N.labels_sig(N.read_labels(self.data / "learning.db")))


@unittest.skipIf(N is None, "needs numpy, like the trainer")
class FinalRetrainTests(unittest.TestCase):
    """--final (13 Dec 2026, rule 236): the last retrain. Every label, and adopted only if better on unseen messages."""
    setUpClass = classmethod(NightlyImproveTests.setUpClass.__func__)
    setUp = NightlyImproveTests.setUp
    judged = NightlyImproveTests.judged
    run_once = NightlyImproveTests.run_once

    def test_the_final_picker_labels_join_after_judged_ones_and_before_the_text_round(self):
        a = self.judged("sonnet", "user", "declined", "first made-up message the final test judged", session="f1")
        b = self.judged("sonnet", "user", "declined", "second made-up message both rounds labelled", session="f2")
        (self.data / N.FINAL_LABELS_NAME).write_text(
            "".join(json.dumps(x) + "\n" for x in [{"task": a, "ideal": "haiku"}, {"task": b, "ideal": "opus"},
                                                    {"task": self.good, "ideal": "haiku"}, {"task": 99999, "ideal": "opus"}]),
            encoding="utf-8")
        (self.data / N.TEXT_LABELS_NAME).write_text(json.dumps({"task": b, "ideal": "haiku"}) + "\n", encoding="utf-8")
        rows = {r["id"]: (r["ideal"], r["set"]) for r in N.read_labels(self.db, with_text=True)}
        self.assertEqual(rows[self.good], ("sonnet", "judge"))     # a judged label wins
        self.assertEqual(rows[a], ("haiku", "final"))
        self.assertEqual(rows[b], ("opus", "final"))                # the final test's label wins over the text round's
        self.assertNotIn(99999, rows)
        self.assertEqual({r["id"] for r in N.read_labels(self.db)}, {self.good, self.bad})

    def test_final_needs_better_on_the_held_out_third_when_nothing_is_sealed(self):
        old = self.weights.read_bytes()
        with mock.patch.object(N, "score", return_value=counts(8, 1)):      # a tie: the nightly would adopt
            row = self.run_once(final=True)
        self.assertEqual(row["result"], "kept")
        self.assertEqual(row["gates"], {"held_out": True, "all_rows": True, "held_out_better": False})
        self.assertTrue(row["final"])
        self.assertEqual(self.weights.read_bytes(), old)
        with mock.patch.object(N, "score", side_effect=[counts(8, 1), counts(9, 1), counts(8, 1), counts(8, 1)]):
            row = self.run_once(final=True)
        self.assertEqual(row["result"], "adopted")
        self.assertEqual(len(list(self.dir.glob("weights.json.bak-*"))), 1)

    def test_final_uses_the_sealed_messages_when_there_are_any(self):
        isolate(self, self.data, proof_on=True)
        (self.data / "proof_salt.txt").write_text("fixed", encoding="utf-8")
        for i in range(40):
            self.judged("haiku", "user", "good", f"rated message {i}", session=f"r{i}", note="")
        sealed = [r for r in N.read_labels(self.db, keep_sealed=True) if proof.is_sealed(r["id"], "fixed")]
        self.assertTrue(sealed)
        # the retrained model (it carries the new labels) gets every sealed message right, the live one none
        with mock.patch.object(N, "score", return_value=counts(8, 1)), \
                mock.patch.object(N, "picks_right", side_effect=lambda w, rows: [bool(w.get("extra_labels"))] * len(rows)):
            row = self.run_once(final=True)
        self.assertNotIn("held_out_better", row["gates"])
        self.assertEqual(row["sealed"], {"n": len(sealed), "current": 0, "retrained": len(sealed)})
        self.assertFalse({r["id"] for r in sealed} & {t for t, _m in json.loads(self.weights.read_text())["extra_labels"]})
        self.assertEqual(row["gates"]["sealed_better"], len(sealed) >= 2)      # two wins, no loss: 1 in 4 by luck
        self.assertEqual(row["result"], "adopted" if len(sealed) >= 2 else "kept")

    def test_main_final_runs_although_learning_is_closed_or_switched_off(self):
        (self.data / "learning_switch.json").write_text(json.dumps({"state": "off"}), encoding="utf-8")
        seen = []

        def fake_run(weights, db, data_dir, dry_run=False, final=False, **kw):
            seen.append(final)
            return {"result": "kept", "final": final}
        with mock.patch.object(N, "run", side_effect=fake_run), mock.patch.object(N, "closed", return_value=True), \
                mock.patch("builtins.print") as out:
            self.assertEqual(N.main([]), 0)
            self.assertEqual(json.loads(out.call_args[0][0])["result"], "learning_off")
            self.assertEqual(N.main(["--final"]), 0)
        self.assertEqual(seen, [True])
        (self.data / "learning_switch.json").unlink()
        with mock.patch.object(N, "run", side_effect=fake_run), mock.patch.object(N, "closed", return_value=True), \
                mock.patch("builtins.print") as out:
            N.main([])
            self.assertEqual(json.loads(out.call_args[0][0])["result"], "learning_closed")
        self.assertEqual(seen, [True])


if __name__ == "__main__":
    unittest.main()
