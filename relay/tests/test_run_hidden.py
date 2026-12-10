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


class EndTreeTests(unittest.TestCase):
    """4 Dec 2026: the finally step lists the run's processes still alive, ends them by id and closes the job."""

    def setUp(self):
        self.out = io.StringIO()
        self.calls = []

    def kill(self, pid, tree):
        self.calls.append(("kill", pid, tree))

    def close(self):
        self.calls.append(("close",))

    def test_leftovers_are_named_ended_by_id_and_the_job_is_closed_last(self):
        left = run_hidden.end_tree(0, lambda: [4410, 5120], self.kill, self.close, self.out)
        self.assertEqual(left, [4410, 5120])
        self.assertEqual(self.calls, [("kill", 4410, False), ("kill", 5120, False), ("close",)])
        self.assertIn("4410, 5120", self.out.getvalue())

    def test_a_stopped_run_ends_the_childs_tree_first_and_never_twice(self):
        run_hidden.end_tree(77, lambda: [77, 90], self.kill, self.close, self.out)
        self.assertEqual(self.calls, [("kill", 77, True), ("kill", 90, False), ("close",)])

    def test_nothing_left_says_so_and_still_closes_the_job(self):
        self.assertEqual(run_hidden.end_tree(0, lambda: [], self.kill, self.close, self.out), [])
        self.assertEqual(self.calls, [("close",)])
        self.assertIn("No test processes left", self.out.getvalue())

    def test_each_step_goes_on_when_another_fails(self):
        def broken_list():
            raise OSError("access denied")

        def broken_kill(pid, tree):
            self.calls.append(("kill", pid, tree))
            raise OSError("gone")
        run_hidden.end_tree(12, broken_list, broken_kill, self.close, self.out)
        self.assertEqual(self.calls, [("kill", 12, True), ("close",)])
        self.assertIn("Could not list", self.out.getvalue())

    def test_run_ends_the_tree_in_a_finally_block(self):
        import inspect
        src = inspect.getsource(run_hidden.run)
        self.assertIn("finally:", src)
        self.assertLess(src.index("finally:"), src.index("end_tree("))
        self.assertIn("CREATE_SUSPENDED", src)       # in the job before it can start anything


class ArgsTests(unittest.TestCase):
    def test_names_and_timeout(self):
        self.assertEqual(run_hidden.split_args([]), ([], run_hidden.TIMEOUT_MIN * 60))
        self.assertEqual(run_hidden.split_args(["--timeout", "2", "-v", "test_deskhelper.V6Tests"]),
                         (["-v", "test_deskhelper.V6Tests"], 120.0))


if __name__ == "__main__":
    unittest.main()
