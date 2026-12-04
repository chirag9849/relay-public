"""Tests for tools/cloud_setup.py. Temp home, fake version: no network, no installs."""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cloud_setup as cs  # noqa: E402


class CloudSetupTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="cstest_")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.lines = []

    def go(self, remote="true", version=(3, 12, 3)):
        env = {"CLAUDE_CODE_REMOTE": remote} if remote is not None else {}
        self.lines = []
        return cs.main(env=env, home=self.home, version=version, out=self.lines.append)

    def test_noop_without_remote(self):
        for val in (None, "false", ""):
            self.assertEqual(self.go(val), 0)
            self.assertEqual(self.lines, [])
        self.assertFalse(os.path.exists(os.path.join(self.home, ".cache")))

    def test_prints_once_then_skips_then_reruns_on_change(self):
        self.assertEqual(self.go(), 0)
        self.assertEqual(len(self.lines), 1)
        self.assertIn("no packages needed", self.lines[0])
        self.go()
        self.assertEqual(len(self.lines), 1)
        self.assertIn("already done", self.lines[0])
        self.go(version=(3, 13, 0))
        self.assertIn("no packages needed", self.lines[0])

    def test_old_python_is_noted_and_exit_is_zero(self):
        self.assertEqual(self.go(version=(3, 9, 1)), 0)
        self.assertIn("older than", self.lines[0])

    def test_unwritable_home_still_exits_zero(self):
        f = os.path.join(self.home, "file")
        open(f, "w").close()
        self.lines = []
        self.assertEqual(cs.main(env={"CLAUDE_CODE_REMOTE": "true"}, home=f, version=(3, 12, 0),
                                 out=self.lines.append), 0)


if __name__ == "__main__":
    unittest.main()
