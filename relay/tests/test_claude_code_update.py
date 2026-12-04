"""claude_code_update: every call to Claude Code and to the Windows admin prompt is faked. The real `claude update` and
a real admin prompt are never run here."""
import json
import subprocess
import unittest
from types import SimpleNamespace

import claude_code_update as cu


def done(code=0, out="", err=""):
    return SimpleNamespace(returncode=code, stdout=out, stderr=err)


class Fake:
    """A fake `claude`: `versions` is read one per --version call; `update` is a list of results or exceptions."""

    def __init__(self, versions, update):
        self.versions, self.update, self.calls = list(versions), list(update), []

    def __call__(self, command, **kw):
        self.calls.append(list(command))
        if command[-1] == "--version":
            return done(0, f"{self.versions.pop(0)} (Claude Code)\n")
        item = self.update.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def updates(self):
        return [c for c in self.calls if c[-1] == "update"]


EXE = lambda name: "C:/fake/claude.cmd"
SAY = []


def run(fake, **kw):
    SAY.clear()
    kw.setdefault("writable", lambda exe: True)
    kw.setdefault("elevate", lambda exe, runner=None: self_fail())
    return cu.ensure(say=SAY.append, runner=fake, which=EXE, **kw)


def self_fail():
    raise AssertionError("the admin prompt must not be asked here")


class Versions(unittest.TestCase):
    def test_minimum_compare(self):
        self.assertTrue(cu.meets_minimum("2.1.288"))
        self.assertTrue(cu.meets_minimum("2.2.0"))
        self.assertTrue(cu.meets_minimum("10.0.0"))
        self.assertFalse(cu.meets_minimum("2.1.287"))
        self.assertFalse(cu.meets_minimum(None))
        self.assertFalse(cu.meets_minimum("nonsense"))


class Ensure(unittest.TestCase):
    def test_old_version_is_updated(self):
        f = Fake(["2.1.100", "2.1.290"], [done(0, "updated")])
        r = run(f)
        self.assertEqual((r["result"], r["before"], r["after"], r["ok"]), ("updated", "2.1.100", "2.1.290", True))
        self.assertEqual(len(f.updates()), 1)
        self.assertIn("Updating Claude Code...", SAY)
        self.assertIn("Claude Code updated from 2.1.100 to 2.1.290.", SAY)

    def test_current_version_still_runs_update_once(self):
        f = Fake(["2.1.300", "2.1.300"], [done(0)])
        r = run(f)
        self.assertEqual(r["result"], "current")
        self.assertTrue(r["ok"])
        self.assertEqual(len(f.updates()), 1)

    def test_missing_claude_does_not_crash(self):
        SAY.clear()
        r = cu.ensure(say=SAY.append, runner=Fake([], []), which=lambda n: None)
        self.assertEqual(r["result"], "missing")
        self.assertIn("not found", SAY[0])

    def test_update_fails_for_another_reason(self):
        f = Fake(["2.1.100"], [done(1, "", "network down")])
        r = run(f)
        self.assertEqual(r["result"], "failed")
        self.assertIn("Relay will try again next update", SAY[-1])
        self.assertFalse(any("PowerShell" in line for line in SAY))

    def test_timeout(self):
        f = Fake(["2.1.100"], [subprocess.TimeoutExpired("claude", 180)])
        r = run(f)
        self.assertEqual(r["result"], "timeout")
        self.assertIn("Relay will try again next update", SAY[-1])

    def test_still_old_after_a_clean_update_says_so(self):
        f = Fake(["2.1.100", "2.1.101"], [done(0)])
        r = run(f)
        self.assertFalse(r["ok"])
        self.assertIn("still on 2.1.101", SAY[-1])


class Admin(unittest.TestCase):
    def test_no_rights_then_approved(self):
        asked = []
        f = Fake(["2.1.100", "2.1.290"], [done(1, "", "EACCES: permission denied")])
        r = run(f, elevate=lambda exe, runner=None: asked.append(exe) or "ok")
        self.assertEqual(asked, ["C:/fake/claude.cmd"])
        self.assertEqual((r["result"], r["after"], r["asked_admin"]), ("updated", "2.1.290", True))
        self.assertTrue(any("click Yes" in line for line in SAY))

    def test_no_rights_then_declined(self):
        f = Fake(["2.1.100"], [done(1, "", "Access is denied")])
        r = run(f, elevate=lambda exe, runner=None: "declined")
        self.assertEqual(r["result"], "declined")
        self.assertEqual(SAY[-1], "Claude Code is still on 2.1.100; Relay will try again next update.")

    def test_no_rights_approved_but_still_fails(self):
        f = Fake(["2.1.100"], [done(1, "", "EPERM")])
        r = run(f, elevate=lambda exe, runner=None: "failed")
        self.assertEqual(r["result"], "failed")
        self.assertIn("did not finish", SAY[-2])
        self.assertIn("will try again next update", SAY[-1])

    def test_unwritable_folder_asks_after_a_plain_failure(self):
        asked = []
        f = Fake(["2.1.100", "2.1.290"], [done(1, "", "something odd")])
        r = run(f, writable=lambda exe: False, elevate=lambda exe, runner=None: asked.append(1) or "ok")
        self.assertEqual(len(asked), 1)
        self.assertEqual(r["result"], "updated")

    def test_admin_is_asked_at_most_once(self):
        asked = []
        f = Fake(["2.1.100"], [done(1, "", "EACCES")])
        run(f, elevate=lambda exe, runner=None: asked.append(1) or "declined")
        self.assertEqual(len(asked), 1)
        self.assertEqual(len(f.updates()), 1)

    def test_elevated_update_reads_the_prompt_answer(self):
        def runner(command, **kw):
            self.assertEqual(command[0], "powershell.exe")
            self.assertIn("-Verb RunAs", command[-1])
            return runner.answer
        for answer, want in ((done(0), "ok"), (done(1, "RELAY_DECLINED\n"), "declined"), (done(1), "failed")):
            runner.answer = answer
            if cu.sys.platform == "win32":
                self.assertEqual(cu.elevated_update("C:/fake/claude.cmd", runner), want)


class Check(unittest.TestCase):
    def test_check_reports_without_updating(self):
        f = Fake(["2.1.100"], [])
        r = cu.check(runner=f, which=EXE)
        self.assertEqual((r["found"], r["version"], r["ok"]), (True, "2.1.100", False))
        self.assertEqual(f.updates(), [])
        self.assertEqual(json.loads(json.dumps(r))["minimum"], cu.MIN_CLAUDE_CODE)

    def test_check_with_no_claude(self):
        r = cu.check(runner=Fake([], []), which=lambda n: None)
        self.assertEqual((r["found"], r["ok"]), (False, False))


if __name__ == "__main__":
    unittest.main()
