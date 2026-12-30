"""Tests for how the Relay server uses shared learning (rule 78): the background loop and which ratings file
the grid reads. No network: SharedLearning is replaced by a fake. Run from the relay folder:
    python -m unittest tests.test_shared_wiring -v
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import server  # noqa: E402
import shared_learning  # noqa: E402


class Stop(BaseException):
    """Ends the loop thread quietly (not an Exception, so the loop does not swallow it)."""


class RatingsPathTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="relay-shared-"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def path_for(self, cfg):
        fake = types.SimpleNamespace(data_dir=self.dir, _v3_config=lambda: cfg)
        return server.RelayHTTPServer._ratings_path(fake)

    def test_off_uses_his_own_ratings(self):
        (self.dir / "effort_ratings_blended.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.path_for({"shared": {"enabled": False}}).name, "effort_ratings.json")
        self.assertEqual(self.path_for({}).name, "effort_ratings.json")

    def test_on_uses_the_blend_when_it_exists(self):
        self.assertEqual(self.path_for({"shared": {"enabled": True}}).name, "effort_ratings.json")
        (self.dir / "effort_ratings_blended.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.path_for({"shared": {"enabled": True}}).name, "effort_ratings_blended.json")

    def test_only_true_counts_as_on(self):
        (self.dir / "effort_ratings_blended.json").write_text("{}", encoding="utf-8")
        for v in ("true", 1, "yes", None):
            self.assertEqual(self.path_for({"shared": {"enabled": v}}).name, "effort_ratings.json", v)

    def test_broken_config_falls_back(self):
        def boom():
            raise ValueError("bad json")
        fake = types.SimpleNamespace(data_dir=self.dir, _v3_config=boom)
        self.assertEqual(server.RelayHTTPServer._ratings_path(fake).name, "effort_ratings.json")


class LoopTests(unittest.TestCase):
    def run_loop(self, rounds, tick_side_effect=None, configs=None):
        calls, waits = [], []
        replays = self.replays = []
        done = threading.Event()
        cfgs = list(configs or [{"shared": {"enabled": False}}] * rounds)

        class FakeSL:
            def __init__(self, config, data_dir):
                calls.append((config, data_dir))

            def tick(self):
                replays.append(self.replay_ok)
                if tick_side_effect:
                    raise tick_side_effect
                return {"upload": "off", "pull": "off"}

        def sleep(s):
            waits.append(s)
            if len(waits) >= rounds:
                done.set()
                raise Stop()

        with mock.patch.object(shared_learning, "SharedLearning", FakeSL), \
                mock.patch.dict("os.environ", {"RELAY_NO_SMART": "", "RELAY_NO_SHARED": ""}):
            t = server.start_shared_learning("D", every_s=42, load_config=lambda: cfgs[len(calls) % len(cfgs)],
                                             sleep=sleep)
            self.assertTrue(done.wait(5), "loop did not run")
            t.join(5)
        return t, calls, waits

    def test_loop_ticks_each_round_and_is_a_daemon(self):
        t, calls, waits = self.run_loop(3)
        self.assertTrue(t.daemon)
        self.assertEqual(len(calls), 3)
        self.assertEqual(waits, [42, 42, 42])
        self.assertTrue(all(d == "D" for _c, d in calls))
        self.assertEqual(self.replays, [False, True, True])     # no history replay right after a start

    def test_reads_config_every_round(self):
        on, off = {"shared": {"enabled": True}}, {"shared": {"enabled": False}}
        _t, calls, _w = self.run_loop(2, configs=[off, on])
        self.assertEqual([c for c, _d in calls], [off, on])

    def test_errors_never_stop_the_loop(self):
        _t, calls, waits = self.run_loop(3, tick_side_effect=RuntimeError("network down"))
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(waits), 3)

    def test_test_runs_never_start_the_loop(self):
        started = []
        with mock.patch.object(threading, "Thread", side_effect=lambda *a, **k: started.append(1)):
            for env in ({"RELAY_NO_SMART": "1", "RELAY_NO_SHARED": ""}, {"RELAY_NO_SMART": "", "RELAY_NO_SHARED": "1"}):
                with mock.patch.dict("os.environ", env):
                    self.assertIsNone(server.start_shared_learning("D"))
        self.assertEqual(started, [])

    def test_default_interval_is_half_an_hour_to_an_hour(self):
        self.assertTrue(1800 <= server.SHARED_EVERY_S <= 3600)


if __name__ == "__main__":
    unittest.main()
