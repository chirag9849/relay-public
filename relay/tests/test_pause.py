"""Tests for relay/pause.py and the pause check in hooks/route_hook.py (Relay v4, contract 2).

Uses temp folders and a fake clock; never touches relay/data. Run from the relay folder:
    python -m unittest tests.test_pause -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "hooks"))

import pause  # noqa: E402

T0 = 1_800_000_000.0


class TestPauseModule(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-pause-")
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)

    def test_not_paused_by_default(self):
        self.assertFalse(pause.is_paused(T0, self.d))
        self.assertEqual(pause.state(T0, self.d), {"paused": False, "until": None})

    def test_pause_until_resumed(self):
        st = pause.set_paused(None, T0, self.d)
        self.assertEqual(st, {"paused": True, "until": None})
        self.assertTrue(pause.is_paused(T0 + 10 ** 7, self.d))
        self.assertEqual(json.loads((self.d / "pause.json").read_text()), {"paused": True, "until": None})

    def test_timed_pause_expires_on_the_fake_clock(self):
        st = pause.set_paused(30, T0, self.d)
        self.assertEqual(st, {"paused": True, "until": T0 + 1800})
        self.assertTrue(pause.is_paused(T0 + 1799, self.d))
        self.assertFalse(pause.is_paused(T0 + 1800, self.d))
        self.assertEqual(pause.state(T0 + 1801, self.d), {"paused": False, "until": None})

    def test_resume(self):
        pause.set_paused(None, T0, self.d)
        self.assertEqual(pause.resume(self.d), {"paused": False, "until": None})
        self.assertFalse(pause.is_paused(T0, self.d))
        self.assertEqual(pause.resume(self.d), {"paused": False, "until": None})   # twice is fine

    def test_bad_minutes_are_refused(self):
        for bad in (0, -5, "10", True, float("nan"), 10 ** 9):
            with self.assertRaises(ValueError, msg=repr(bad)):
                pause.set_paused(bad, T0, self.d)
        self.assertFalse(pause.is_paused(T0, self.d))

    def test_the_desktop_icon_pauses_and_starts_again(self):
        said = []
        self.assertEqual(pause.main(said.append, self.d), 0)
        self.assertEqual(json.loads((self.d / "pause.json").read_text()), {"paused": True, "until": None})
        self.assertTrue(pause.is_paused(data_dir=self.d))
        self.assertEqual(pause.main(said.append, self.d), 0)
        self.assertFalse(pause.is_paused(data_dir=self.d))
        self.assertEqual(said, [pause.PAUSED_BOX, pause.STARTED_BOX])

    def test_the_icon_says_when_it_could_not_save(self):
        said = []
        with mock.patch.object(pause, "set_paused", side_effect=OSError):
            self.assertEqual(pause.main(said.append, self.d), 1)
        self.assertEqual(said, ["Relay could not save the change. Please try again."])

    def test_the_background_loops_stop_while_paused(self):
        import server
        with mock.patch.object(server.activation, "block_message", return_value=None):
            self.assertFalse(server._stopped(self.d))
            pause.set_paused(data_dir=self.d)
            self.assertTrue(server._stopped(self.d))

    def test_tools_refuse_while_paused(self):
        import activation
        import mcp_server
        with mock.patch.object(activation, "block_message", return_value=None), \
                mock.patch.object(pause, "is_paused", return_value=True):
            got = mcp_server._call_tool({"name": "relay_status", "arguments": {}}, None)
        self.assertTrue(got["isError"])
        self.assertIn(pause.PAUSED_TEXT, json.dumps(got))

    def test_a_broken_file_reads_as_not_paused(self):
        (self.d / "pause.json").write_text("{not json", encoding="utf-8")
        self.assertFalse(pause.is_paused(T0, self.d))
        (self.d / "pause.json").write_text('["x"]', encoding="utf-8")
        self.assertFalse(pause.is_paused(T0, self.d))

    def test_default_folder_follows_relay_data_dir(self):
        old = os.environ.get("RELAY_DATA_DIR")
        os.environ["RELAY_DATA_DIR"] = str(self.d)
        try:
            pause.set_paused(None, T0)
            self.assertTrue((self.d / "pause.json").exists())
            self.assertTrue(pause.is_paused(T0))
            pause.resume()
            self.assertFalse(pause.is_paused(T0))
        finally:
            if old is None:
                os.environ.pop("RELAY_DATA_DIR", None)
            else:
                os.environ["RELAY_DATA_DIR"] = old


class TestHookPause(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-pause-hook-")
        self.addCleanup(self.tmp.cleanup)
        self.old = os.environ.get("RELAY_DATA_DIR")
        os.environ["RELAY_DATA_DIR"] = self.tmp.name
        self.addCleanup(self._restore)
        import route_hook
        self.hook = route_hook
        self.state_before = None

    def _restore(self):
        if self.old is None:
            os.environ.pop("RELAY_DATA_DIR", None)
        else:
            os.environ["RELAY_DATA_DIR"] = self.old

    def test_paused_hook_adds_nothing_and_leaves_no_state(self):
        pause.set_paused(None, T0, self.tmp.name)
        out = self.hook.handle({"prompt": "build me a small web app with a login page", "session_id": "s-pause"}, now=T0)
        self.assertIsNone(out)
        # it returned before touching the hook's own state file
        state_path = self.hook.STATE_PATH
        if state_path.exists():
            self.assertNotIn("s-pause", json.loads(state_path.read_text(encoding="utf-8")).get("sessions", {}))

    def test_timed_pause_ends_on_the_fake_clock(self):
        pause.set_paused(10, T0, self.tmp.name)
        calls = []
        real = pause.is_paused

        def spy(now=None, data_dir=None):
            calls.append(now)
            return real(now, self.tmp.name)
        pause.is_paused = spy
        self.addCleanup(setattr, pause, "is_paused", real)
        self.assertIsNone(self.hook.handle({"prompt": "build me a small web app", "session_id": "s-p2"}, now=T0 + 599))
        self.assertEqual(calls, [T0 + 599])
        self.hook.handle({"prompt": "build me a small web app", "session_id": "s-p3"}, now=T0 + 601)
        self.assertEqual(calls[-1], T0 + 601)
        self.assertFalse(real(T0 + 601, self.tmp.name))


if __name__ == "__main__":
    unittest.main()
