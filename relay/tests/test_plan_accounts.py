"""smart_router.plan with more than one Claude account: a fake `claude auth status`, a fake process, no real sign-in."""
import json
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import plan_calls
from tests.test_plan_calls import BODY, FakeProc


def account(name, tier="max", method="claude.ai"):
    return json.dumps({"loggedIn": True, "apiProvider": "firstParty", "authMethod": method,
                       "email": f"{name}@example.com", "orgId": f"org-{name}", "subscriptionType": tier})


A, B, OUT = account("a"), account("b"), '{"loggedIn": false}'
CONSOLE = '{"loggedIn": true, "apiProvider": "firstParty", "authMethod": "api_key"}'
FULL = ("ok", {"reason": "plan_full"})


class AccountTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="relay-accounts-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.now, self.auth, self.made = 1000.0, A, []
        clock = mock.patch.object(plan_calls.time, "monotonic", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.server_starts()

    def server_starts(self):
        def popen(*a, **k):
            self.made.append(FakeProc(*a, **k))
            return self.made[-1]
        self.q = plan_calls.Queue()
        self.h = plan_calls.Hidden(self.dir, 4321, popen=popen, find=lambda: "claude", clock=lambda: self.now,
                                   run=lambda *a, **k: subprocess.CompletedProcess(a[0], 0, self.auth))
        self.turn(0)

    def turn(self, seconds):
        self.now += seconds
        self.q._polled = self.now       # the plugin is there
        plan_calls.turn(self.h, self.q, True)

    def state(self):
        return plan_calls.status(True, False, self.h, self.q)["state"]

    def running(self):
        return [p.code is None for p in self.made]

    def fill(self, **k):
        self.q.hold(time.time() + 5 * 86400, **k)
        self.assertEqual((self.q.call(BODY, 5), self.state()), (FULL, "full"))

    def test_a_second_account_is_not_full_and_gets_a_fresh_process(self):
        self.fill()
        self.auth = B
        self.turn(plan_calls.LOOK_S - 1)
        self.assertEqual(self.state(), "full")
        self.turn(1)
        self.assertEqual((self.state(), self.running()), ("ready", [False, True]))
        self.auth = A                                   # and back: still full, not asked again
        self.turn(plan_calls.LOOK_S)
        self.assertEqual((self.state(), self.running()), ("full", [False, False, True]))

    def test_a_switch_while_relay_was_off_is_noticed_at_the_start(self):
        self.fill()
        self.server_starts()
        self.assertEqual(self.state(), "full")          # still the same account
        self.auth = B
        self.server_starts()
        self.assertEqual(self.state(), "ready")

    def test_out_and_in_again_with_the_same_account_stays_full(self):
        self.fill()
        self.auth = OUT
        self.turn(plan_calls.LOOK_S)
        self.assertEqual((self.state(), self.running()), ("signed_out", [False]))
        self.auth = A
        self.turn(plan_calls.RETRY_S)
        self.assertEqual((self.state(), self.running()), ("full", [False, True]))

    def test_a_console_account_ends_it_and_is_never_started(self):
        self.fill()
        self.auth, self.q.signed_out = CONSOLE, True    # what a running claude says after such a switch
        self.turn(plan_calls.LOOK_S)
        self.turn(plan_calls.RETRY_S)
        self.assertEqual((self.state(), self.running()), ("signed_out", [False]))

    def test_an_upgraded_plan_is_asked_again(self):
        self.fill()
        self.auth = account("a", "ultra")
        self.turn(plan_calls.LOOK_S)
        self.assertEqual(self.state(), "ready")

    def test_a_status_that_cannot_be_read_ends_nothing(self):
        self.auth = ""
        self.turn(plan_calls.LOOK_S)
        self.assertEqual((self.state(), self.running()), ("ready", [True]))

    def test_full_is_tried_early_only_when_a_try_is_free(self):
        self.fill()
        self.turn(plan_calls.TRY_S)
        self.assertEqual((self.state(), self.running()), ("full", [True]))
        self.fill(free=True)
        self.turn(plan_calls.TRY_S - 1)
        self.assertEqual(self.state(), "full")
        self.turn(1)
        self.assertEqual((self.state(), self.running()), ("full", [False, True]))       # until an answer comes
        self.turn(5)
        self.assertEqual(self.running(), [False, True])                                 # one fresh claude for the try

        def answered():
            job = self.q.next(2, lambda: True)
            self.q.done(job["id"], {"text": "ok"})

        t = threading.Thread(target=answered, daemon=True)
        self.q._polled = self.now
        t.start()
        self.assertEqual(self.q.call(BODY, 5), ("ok", {"text": "ok"}))                  # the try is let through
        t.join(3)
        self.q._polled = self.now
        self.assertEqual(self.state(), "ready")

    def test_nothing_kept_names_the_person(self):
        self.fill()
        kept = "".join(p.name + p.read_text(encoding="utf-8") for p in self.dir.iterdir() if p.is_file())
        self.assertIn(self.h.who, kept)
        self.assertNotRegex(kept + repr(vars(self.h)), "example|org-a")


if __name__ == "__main__":
    unittest.main()
