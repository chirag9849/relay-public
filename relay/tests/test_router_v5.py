"""Tests for router_v5.py: the learned model and effort picker.

    python -m unittest tests.test_router_v5 -v

Deterministic. No network (sockets are blocked while the tests run), no API key, no database. Every prompt below is
made up; none comes from his chats.
"""
from __future__ import annotations

import json
import socket
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import router_v5 as R5  # noqa: E402
from tests import needs_eval  # noqa: E402

RANK = R5.RANK

SHORT_FOLLOW = "yes, go ahead and run it"
THANKS = "thanks, that worked"
FACT = "what is the capital of australia"
BIG_BUILD = ("I want you to build a complete dashboard that reads three spreadsheets, merges the sales and cost "
             "data, builds a forecast for the next four quarters, explains every assumption in a short memo and "
             "formats the whole thing as a deck for the board, and I need it to be right because the final "
             "submission goes to the investors tomorrow. Please think carefully about every step and check the "
             "numbers twice.")
STUCK = "It still does not work. Same error again, and the last two fixes you tried did nothing. Find the real cause."
ATTACH = 'Summarise these @"report_a.pdf" @"report_b.pdf" @"report_c.pdf" for my case competition and build a deck.'


class NoNetwork:
    """Blocks sockets for the length of a test, so a hidden network call fails loudly."""

    def setUp(self):
        self._sock = socket.socket

        def boom(*a, **k):
            raise AssertionError("router_v5 must not use the network")
        socket.socket = boom

    def tearDown(self):
        socket.socket = self._sock


class Features(NoNetwork, unittest.TestCase):
    def test_dense_features_are_deterministic(self):
        a = R5.dense_features(BIG_BUILD, {"first": True})
        b = R5.dense_features(BIG_BUILD, {"first": True})
        self.assertEqual(a, b)
        self.assertIn("bias_first", a)
        self.assertNotIn("bias_follow", a)

    def test_follow_up_flag_and_previous_model(self):
        f = R5.dense_features(SHORT_FOLLOW, {"first": False, "current": "sonnet"})
        self.assertIn("bias_follow", f)
        self.assertEqual(f["prev:sonnet"], 1.0)
        self.assertEqual(f["short_follow"], 1.0)
        self.assertEqual(f["follow_word"], 1.0)

    def test_markers(self):
        f = R5.dense_features(ATTACH + " see `x = 1` in C:\\temp\\a.py", {"first": True})
        self.assertGreater(f["att_doc"], 0)
        self.assertEqual(f["code"], 1.0)
        self.assertEqual(f["path"], 1.0)
        self.assertEqual(R5.dense_features(FACT, {})["att_any"], 0.0)

    def test_attachment_count_from_context_wins(self):
        f = R5.dense_features("look at this", {"first": True, "attachments": 5})
        self.assertEqual(f["att"], 1.0)

    def test_ngrams_and_tokens(self):
        self.assertEqual(R5.tokens("Fix THE bug, now!"), ["fix", "the", "bug", "now"])
        g = R5.ngrams("fix the bug")
        self.assertIn("fix", g)
        self.assertIn("fix the", g)
        self.assertIn("the bug", g)

    def test_build_vector_uses_only_known_names(self):
        vocab = {"fix": 3, "fix the": 4}
        dense = {"bias_first": 0, "lw": 1}
        vec = R5.build_vector("fix the bug", {"first": True}, vocab, dense)
        self.assertIn(0, vec)
        self.assertIn(3, vec)
        self.assertIn(4, vec)
        self.assertTrue(all(i in (0, 1, 3, 4) for i in vec))
        self.assertAlmostEqual(vec[3], 1 / 2 ** 0.5)


class Decision(NoNetwork, unittest.TestCase):
    def test_decide_model_is_the_cheapest_model_that_is_sure_enough(self):
        p = {"haiku": 0.5, "sonnet": 0.3, "opus": 0.2}
        self.assertEqual(R5.decide_model(p, 0.5), "haiku")
        self.assertEqual(R5.decide_model(p, 0.8), "sonnet")
        self.assertEqual(R5.decide_model(p, 0.81), "opus")
        self.assertEqual(R5.decide_model(p, 0.95), "opus")

    def test_decide_model_never_gets_cheaper_as_q_rises(self):
        p = {"haiku": 0.2, "sonnet": 0.5, "opus": 0.3}
        ranks = [RANK[R5.decide_model(p, q / 100)] for q in range(50, 100, 3)]
        self.assertEqual(ranks, sorted(ranks))

    def test_calibration_interpolates_and_is_monotone(self):
        table = [[0.4, 0.3], [0.6, 0.5], [0.9, 0.9]]
        self.assertEqual(R5._calibrated(0.1, table), 0.3)
        self.assertEqual(R5._calibrated(0.6, table), 0.5)
        self.assertAlmostEqual(R5._calibrated(0.75, table), 0.7)
        self.assertEqual(R5._calibrated(0.99, table), 0.9)
        self.assertEqual(R5._calibrated(0.7, None), 0.7)
        xs = [R5._calibrated(v / 20, table) for v in range(21)]
        self.assertEqual(xs, sorted(xs))


class Pick(NoNetwork, unittest.TestCase):
    def check_shape(self, r):
        self.assertIn(r["model"], R5.MODELS)
        self.assertIn(r["effort"], R5.EFFORTS)
        for k in ("conf", "enough_conf", "effort_conf"):
            self.assertGreaterEqual(r[k], 0.0)
            self.assertLessEqual(r[k], 1.0)
        self.assertAlmostEqual(sum(r["probs"].values()), 1.0, places=2)
        self.assertGreaterEqual(r["enough_conf"] + 1e-9, 0.0)

    @needs_eval
    def test_result_shape(self):
        for text in (SHORT_FOLLOW, THANKS, FACT, BIG_BUILD, STUCK, ATTACH):
            for first in (True, False):
                r = R5.pick(text, {"first": first, "current": None if first else "sonnet"})
                self.check_shape(r)

    def test_is_deterministic(self):
        a = R5.pick(BIG_BUILD, {"first": True})
        b = R5.pick(BIG_BUILD, {"first": True})
        self.assertEqual(a, b)

    def test_empty_text_gets_the_safe_default(self):
        for t in ("", "   ", None, 5):
            r = R5.pick(t, {})
            self.assertEqual((r["model"], r["effort"], r["conf"]), ("sonnet", "medium", 0.0))

    def test_no_context_means_a_first_message(self):
        self.assertEqual(R5.pick(FACT), R5.pick(FACT, {"first": True}))
        self.assertEqual(R5.pick(FACT), R5.pick(FACT, None))

    def test_easy_messages_never_cost_more_than_hard_ones(self):
        easy = R5.pick(THANKS, {"first": False, "current": "sonnet"})
        hard = R5.pick(BIG_BUILD, {"first": True})
        self.assertLessEqual(RANK[easy["model"]], RANK[hard["model"]])

    def test_safer_risk_never_picks_a_cheaper_model(self):
        for text in (FACT, BIG_BUILD, STUCK, ATTACH, SHORT_FOLLOW):
            ctx = {"first": True}
            ranks = [RANK[R5.pick(text, dict(ctx, risk=k))["model"]] for k in ("loose", "balanced", "safe")]
            self.assertEqual(ranks, sorted(ranks), text)

    def test_default_risk_is_balanced_and_unknown_risk_falls_back(self):
        self.assertEqual(R5.pick(FACT)["risk"], "balanced")
        self.assertEqual(R5.pick(FACT, {"risk": "reckless"})["risk"], "balanced")
        self.assertEqual(R5.pick(FACT, {"risk": "safe"})["risk"], "safe")

    @needs_eval
    def test_haiku_answer_moves_the_probabilities_towards_it(self):
        base = R5.pick(BIG_BUILD, {"first": True})
        for target in R5.MODELS:
            r = R5.pick(BIG_BUILD, {"first": True, "haiku": {"model": target, "effort": "low"}})
            self.assertEqual(r["mode"], "haiku")
            self.assertGreaterEqual(r["probs"][target], base["probs"][target])
            self.check_shape(r)
        r = R5.pick(BIG_BUILD, {"first": True, "haiku": {"model": "opus", "effort": "high"}, "haiku_rag": True})
        self.assertEqual(r["mode"], "rag")

    @needs_eval
    def test_bad_haiku_answer_is_ignored(self):
        for bad in (None, {}, {"model": "gpt"}, "opus", 5):
            self.assertEqual(R5.pick(FACT, {"haiku": bad})["mode"], "lr")

    def test_effort_follows_the_model_and_is_a_valid_level(self):
        r = R5.pick(FACT, {"first": True, "risk": "loose"})
        self.assertIn(r["effort"], R5.EFFORTS)
        r = R5.pick(STUCK, {"first": False, "current": "sonnet", "risk": "safe"})
        self.assertIn(r["effort"], R5.EFFORTS)


@needs_eval
class WeightsFile(NoNetwork, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = json.loads(R5.WEIGHTS_PATH.read_text(encoding="utf-8"))

    def test_small_enough_to_ship(self):
        self.assertLess(R5.WEIGHTS_PATH.stat().st_size, 600_000)

    def test_shapes_agree(self):
        n = len(self.w["dense"]) + len(self.w["vocab"])
        self.assertEqual(len(self.w["model"]["W"]), n)
        self.assertEqual(len(self.w["model"]["b"]), 3)
        self.assertEqual(len(self.w["effort"]["W"]), n + 3)
        self.assertEqual(len(self.w["effort"]["b"]), 4)
        self.assertEqual(len(self.w["model"]["W"][0]), 3)
        self.assertEqual(len(self.w["effort"]["W"][0]), 4)
        idx = sorted(list(self.w["dense"].values()) + list(self.w["vocab"].values()))
        self.assertEqual(idx, list(range(n)))

    def test_vocabulary_holds_no_digits_and_no_private_words(self):
        for g in self.w["vocab"]:
            self.assertFalse(any(c.isdigit() for c in g), g)
        long_names = ("ravi", "verma", "asha", "meera", "jarvis", "examplecap", "paytm", "examplebank", "exampleco")
        short_names = {"usr0", "y99", "resume", "cv", "salary", "interview"}
        for g in self.w["vocab"]:
            for p in long_names:
                self.assertNotIn(p, g)
            self.assertFalse(short_names & set(g.split()), g)

    def test_every_mode_and_risk_level_is_present(self):
        for mode in ("lr", "haiku", "rag"):
            self.assertIn(mode, self.w["effort_calibration"])
            for risk in R5.RISKS:
                cfg = self.w["levels"][mode][risk]
                self.assertTrue(0.5 <= cfg["q"] < 1.0)
                self.assertGreaterEqual(cfg["w"], 0.0)
                cal = self.w["calibration"][mode][risk]
                for key in ("right", "enough"):
                    self.assertGreaterEqual(len(cal[key]), 1)

    def test_risk_levels_get_safer_in_order(self):
        for mode in ("lr", "haiku", "rag"):
            q = [self.w["levels"][mode][r]["q"] for r in ("loose", "balanced", "safe")]
            self.assertEqual(q, sorted(q), mode)

    def test_calibration_tables_are_monotone_probabilities(self):
        tables = [self.w["effort_calibration"][m] for m in self.w["effort_calibration"]]
        for mode in self.w["calibration"].values():
            for lv in mode.values():
                tables += [lv["right"], lv["enough"]]
        for t in tables:
            xs = [p[0] for p in t]
            ys = [p[1] for p in t]
            self.assertEqual(xs, sorted(xs))
            self.assertEqual(ys, sorted(ys))
            self.assertTrue(all(0.0 <= y <= 1.0 for y in ys))


class PlainAndHashedWeights(NoNetwork, unittest.TestCase):
    @needs_eval
    def test_plain_weights_still_work(self):
        w = json.loads(R5.WEIGHTS_PATH.read_text(encoding="utf-8"))
        self.assertFalse(w.get("vocab_hashed"))
        r = R5.pick("please explain how a made up widget works", {"first": True})
        self.assertIn(r["model"], R5.MODELS)
        self.assertEqual(r["mode"], "lr")

    def test_hashed_vocab_maps_to_the_same_columns(self):
        plain = {"made up": 7, "widget": 8}
        hashed = {R5.gram_key(g): i for g, i in plain.items()}
        a = R5.build_vector("a made up widget", {"first": True}, plain, {})
        b = R5.build_vector("a made up widget", {"first": True}, hashed, {}, True)
        self.assertEqual(a, b)
        self.assertEqual(set(a), {7, 8})
        # hashed keys are not readable
        self.assertTrue(all(k.startswith("h") and len(k) == 17 for k in hashed))


if __name__ == "__main__":
    unittest.main()
