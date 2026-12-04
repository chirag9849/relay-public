"""run_hidden.py's watch over the desk helper tests (3 Dec 2026: a full run printed nothing for 14 minutes and was taken
for a hang). Only the pure parts: no process, no desktop, fake clock."""
import io
import tempfile
import unittest
from pathlib import Path

from deskhelper import run_hidden


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class FollowTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="run_hidden_test_"))
        self.log = self.dir / "log.txt"
        self.log.write_bytes(b"")
        self.clock = Clock()
        self.out = io.StringIO()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_output_is_copied_as_it_comes_and_the_end_is_seen(self):
        steps = [b"..", b"F.", b"\nOK\n"]

        def exited(ms):
            self.clock.t += ms / 1000
            with open(self.log, "ab") as f:
                f.write(steps.pop(0))
            return not steps

        self.assertEqual(run_hidden.follow(exited, self.log, self.out, 3600, clock=self.clock), "done")
        self.assertEqual(self.out.getvalue(), "..F.\nOK\n")

    def test_no_new_output_for_too_long_stops_the_wait(self):
        def exited(ms):
            self.clock.t += ms / 1000
            return False

        self.assertEqual(run_hidden.follow(exited, self.log, self.out, 7200, quiet_s=600, clock=self.clock), "quiet")
        self.assertAlmostEqual(self.clock.t, 600, delta=1)

    def test_steady_output_still_ends_at_the_overall_limit(self):
        def exited(ms):
            self.clock.t += ms / 1000
            with open(self.log, "ab") as f:
                f.write(b".")
            return False

        self.assertEqual(run_hidden.follow(exited, self.log, self.out, 120, quiet_s=600, clock=self.clock), "limit")

    def test_a_missing_log_is_no_output(self):
        self.log.unlink()

        def exited(ms):
            self.clock.t += ms / 1000
            return self.clock.t >= 3

        self.assertEqual(run_hidden.follow(exited, self.log, self.out, 3600, clock=self.clock), "done")
        self.assertEqual(self.out.getvalue(), "")


class ArgsTests(unittest.TestCase):
    def test_names_and_timeout(self):
        self.assertEqual(run_hidden.split_args([]), ([], run_hidden.TIMEOUT_MIN * 60))
        self.assertEqual(run_hidden.split_args(["--timeout", "2", "-v", "test_deskhelper.V6Tests"]),
                         (["-v", "test_deskhelper.V6Tests"], 120.0))


if __name__ == "__main__":
    unittest.main()
