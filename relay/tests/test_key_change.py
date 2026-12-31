"""relay key (key_change.py): the Mac Relay app's "Change API key". No network, no Keychain: the test, the store and the
questions are fakes. Run from relay/: python -m unittest tests.test_key_change -v"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import key_change  # noqa: E402

NEW = "sk-ant-api03-" + "test" * 6          # built at run time: no key-like literal for the secret scan
OTHER = "sk-ant-api03-" + "next" * 6


def settings(case, local=None) -> Path:
    """A temp Relay folder, so no test reads or writes this PC's own config.local.json."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    folder = Path(tmp.name)
    (folder / "config.json").write_text('{"smart_router": {"enabled": true, "plan": false}}', encoding="utf-8")
    if local is not None:
        (folder / "config.local.json").write_text(local, encoding="utf-8")
    return folder


def local_of(folder) -> dict:
    return json.loads((folder / "config.local.json").read_text(encoding="utf-8"))


ON = '{"server": {"port": 1}, "smart_router": {"plan": true}}'


class Run:
    def __init__(self, pasted, tested=(), answers=(), saved=True):
        self.pasted, self.tested, self.answers, self.saved = list(pasted), list(tested), list(answers), saved
        self.lines, self.stored, self.tests = [], [], []

    def go(self, platform="darwin", folder=None):
        def ask(_):
            return self.pasted.pop(0)

        def answer(_):
            a = self.answers.pop(0)
            if a is EOFError:
                raise EOFError
            return a

        def tester(key):
            self.tests.append(key)
            return self.tested.pop(0)

        def saver(key):
            self.stored.append(key)
            return self.saved
        return key_change.run_change(ask=ask, answer=answer, say=self.lines.append, tester=tester, saver=saver,
                                     platform=platform, folder=folder or NO_PLAN)


NO_PLAN = ROOT / "tests" / "no-such-folder"     # no settings there: the plan is off


class ChangeTests(unittest.TestCase):
    def test_a_good_key_is_tested_then_saved(self):
        r = Run([NEW], ["ok"])
        self.assertEqual(r.go(), 0)
        self.assertEqual(r.stored, [NEW])
        self.assertIn("no restart", " ".join(r.lines).replace("nothing needs a restart", "no restart"))
        self.assertNotIn(NEW, " ".join(r.lines))                 # never printed

    def test_a_refused_key_is_never_saved_and_the_next_one_is(self):
        r = Run([NEW, OTHER], ["refused", "ok"])
        self.assertEqual(r.go(), 0)
        self.assertEqual(r.stored, [OTHER])

    def test_three_refusals_change_nothing(self):
        r = Run([NEW] * 3, ["refused"] * 3)
        self.assertEqual(r.go(), 1)
        self.assertEqual(r.stored, [])

    def test_a_key_with_no_credit_is_saved_only_on_yes_and_the_next_step_is_said(self):
        r = Run([NEW], ["nocredit"], ["y"])                      # Anthropic shows a key once: it must not get lost
        self.assertEqual((r.go(), r.stored), (0, [NEW]))
        self.assertIn("as soon as your Anthropic account has credit", r.lines[-1])
        self.assertNotIn("NOT TESTED", r.lines[-1])
        r = Run([NEW, ""], ["nocredit"], [""])
        self.assertEqual(r.go(), 1)
        self.assertEqual((r.tests, r.stored), ([NEW], []))
        said = " ".join(r.lines)
        self.assertIn("no credit", said)
        self.assertIn("https://platform.claude.com/spending/billing and press Buy credits (at least 5 US dollars)", said)
        r = Run([NEW, NEW], ["nocredit", "ok"], ["n"])                  # credit bought, the same key pasted again
        self.assertEqual(r.go(), 0)
        self.assertEqual(r.stored, [NEW])

    def test_a_refused_key_names_the_key_page(self):
        r = Run([NEW, ""], ["refused"])
        r.go()
        self.assertIn("https://platform.claude.com/keys/api-keys", " ".join(r.lines))

    def test_an_answer_that_is_not_understood_saves_only_on_yes(self):
        r = Run([NEW], ["unknown"], [""])
        self.assertEqual(r.go(), 1)
        self.assertEqual(r.stored, [])

    def test_nothing_pasted_changes_nothing(self):
        r = Run([""])
        self.assertEqual(r.go(), 1)
        self.assertEqual((r.stored, r.tests), ([], []))

    def test_text_that_is_not_a_key_is_not_sent_to_anthropic(self):
        for bad in ('sk-ant-abc"; rm -rf ~', "hello", "sk-ant-short", "sk-ant-" + "a" * 30 + " b"):
            with self.subTest(bad=bad):
                r = Run([bad, ""])
                self.assertEqual(r.go(), 1)
                self.assertEqual((r.tests, r.stored), ([], []))

    def test_offline_asks_and_saves_only_on_yes(self):
        r = Run([NEW], ["offline"], ["n"])
        self.assertEqual(r.go(), 1)
        self.assertEqual(r.stored, [])
        r = Run([NEW], ["busy"], ["y"])
        self.assertEqual(r.go(), 0)
        self.assertEqual(r.stored, [NEW])
        self.assertIn("NOT TESTED", r.lines[-1])

    def test_a_keychain_that_will_not_store_reports_no_change(self):
        r = Run([NEW], ["ok"], saved=False)
        self.assertEqual(r.go(), 1)
        self.assertIn("No change", r.lines[-1])

    def test_windows_needs_no_key(self):
        r = Run([NEW], ["ok"])
        self.assertEqual(r.go(platform="win32"), 1)
        self.assertEqual((r.tests, r.stored), ([], []))
        self.assertIn("needs no key", r.lines[0])


class PlanTests(unittest.TestCase):
    def test_on_the_plan_a_new_key_is_used_only_on_yes(self):
        for said in ("", "n", EOFError):
            folder = settings(self, ON)
            r = Run([NEW], ["ok"], [said])
            self.assertEqual((r.go(folder=folder), r.stored), (0, [NEW]))
            text = " ".join(r.lines)
            self.assertIn("needs no key", r.lines[0])
            self.assertNotIn("uses the new key", text)
            self.assertIn("stays on your Claude plan", r.lines[-1])
            self.assertIs(local_of(folder)["smart_router"]["plan"], True)
        folder = settings(self, ON)
        r = Run([NEW], ["ok"], ["y"])
        self.assertEqual(r.go(folder=folder), 0)
        self.assertIn("uses the new key", r.lines[-1])
        self.assertEqual(local_of(folder), {"server": {"port": 1}, "smart_router": {"plan": False}})

    def test_key_plan_switches_back_and_says_what_is_wrong(self):
        for state, word in (("ok", ""), ("not_found", "not found"), ("signed_out", "claude auth login")):
            folder, lines = settings(self, '{"server": {"port": 1}}'), []
            self.assertEqual(key_change.run_plan(say=lines.append, state=lambda: state, folder=folder), 0)
            self.assertEqual(local_of(folder), {"server": {"port": 1}, "smart_router": {"plan": True}})
            self.assertTrue(key_change.plan_on(folder))
            self.assertIn(word, " ".join(lines))
            self.assertEqual(len(lines), 1 if state == "ok" else 3)

    def test_key_plan_changes_nothing_without_a_paid_plan_or_with_a_broken_file(self):
        folder, lines = settings(self), []
        self.assertEqual(key_change.run_plan(say=lines.append, state=lambda: "not_plan", folder=folder), 1)
        self.assertFalse((folder / "config.local.json").exists())
        folder = settings(self, "{broken")
        self.assertEqual(key_change.run_plan(say=lines.append, state=lambda: "ok", folder=folder), 1)
        self.assertEqual((folder / "config.local.json").read_text(encoding="utf-8"), "{broken")
        self.assertNotIn("Done", " ".join(lines))

    def test_key_remove_deletes_only_relays_own_key_after_a_yes(self):
        class Store:
            def __init__(self, saved, deletes=True):
                self.saved, self.deletes, self.calls = saved, deletes, []

            def __call__(self, cmd, **kw):
                self.calls.append(" ".join(cmd))
                if "delete-generic-password" in cmd or "SetEnvironmentVariable" in cmd[-1]:
                    self.saved = self.saved and not self.deletes
                    return mock.Mock(returncode=0)
                return mock.Mock(returncode=0 if self.saved else 44)

        def go(store, platform, said="y"):
            lines, asked = [], []
            rc = key_change.run_remove(answer=lambda q: asked.append(q) or said, say=lines.append, run=store,
                                       platform=platform, folder=NO_PLAN)
            return rc, len(asked), " ".join(lines)
        for platform in ("darwin", "win32"):
            store = Store(True)
            rc, asked, text = go(store, platform)
            self.assertEqual((rc, asked, store.saved), (0, 1, False))
            self.assertIn("relay key plan", text)
            for call in store.calls:
                self.assertIn("RELAY_ANTHROPIC_API_KEY", call)
                self.assertNotRegex(call, r"(?<!RELAY_)ANTHROPIC_API_KEY| -w\b")
            store = Store(True)
            self.assertEqual((go(store, platform, "")[0], store.saved, len(store.calls)), (1, True, 1))
            rc, asked, text = go(Store(False), platform)
            self.assertEqual((rc, asked), (0, 0))
            self.assertIn("no saved key", text)
            self.assertEqual(go(Store(True, deletes=False), platform)[0], 1)
            rc, asked, text = go(lambda *a, **k: mock.Mock(returncode=1), platform)
            self.assertEqual((rc, asked), (1, 0))
            self.assertIn("Could not check", text)

    def test_the_command_and_status(self):
        import relay
        with mock.patch.object(key_change, "run_plan", return_value=0) as rp, \
                mock.patch.object(key_change, "run_change", side_effect=AssertionError):
            self.assertEqual(relay._cli(["key", "plan"]), 0)
        rp.assert_called_once_with()
        with mock.patch.object(key_change, "run_remove", return_value=0) as rm:
            self.assertEqual(relay._cli(["key", "remove"]), 0)
        rm.assert_called_once_with()
        with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            relay._cli(["key", "plan", "--provider", "groq"])
        st = {"cloud": [{"name": "groq", "has_key": False, "key_env": "GROQ_API_KEY", "signup": "https://g.test"}]}
        self.assertIn("key: no", relay.status_text(st))
        self.assertNotIn("key: no", relay.status_text(st, on_plan=True))


class TestAndStoreTests(unittest.TestCase):
    def test_the_answer_words(self):
        class Reply:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def raises(code, body=b""):
            def opener(req, timeout):
                raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(body))
            return opener
        sent = []

        def ok(req, timeout):
            sent.append(req)
            return Reply()
        self.assertEqual(key_change.test_key(NEW, opener=ok), "ok")
        self.assertEqual(sent[0].get_header("X-api-key"), NEW)
        self.assertEqual(sent[0].get_method(), "POST")               # one token out: the free list cannot see "no credit"
        self.assertEqual(sent[0].full_url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(json.loads(sent[0].data), {"model": "claude-haiku-5-5", "max_tokens": 1,
                                                    "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(key_change.test_key(NEW, opener=raises(401)), "refused")
        self.assertEqual(key_change.test_key(NEW, opener=raises(403)), "refused")
        self.assertEqual(key_change.test_key(NEW, opener=raises(529)), "busy")
        self.assertEqual(key_change.test_key(NEW, opener=raises(429)), "busy")
        self.assertEqual(key_change.test_key(NEW, opener=raises(402)), "nocredit")       # whatever its text says
        low = b'{"error":{"message":"Your credit balance is too low"}}'
        self.assertEqual(key_change.test_key(NEW, opener=raises(400, low)), "nocredit")
        self.assertEqual(key_change.test_key(NEW, opener=raises(400, b"Billing problem")), "nocredit")
        self.assertEqual(key_change.test_key(NEW, opener=raises(400, b"bad request")), "unknown")
        self.assertEqual(key_change.test_key(NEW, opener=raises(404)), "unknown")

        def down(req, timeout):
            raise OSError("no route")
        self.assertEqual(key_change.test_key(NEW, opener=down), "offline")

    def test_store_sends_the_key_on_standard_input_only_and_reads_it_back(self):
        calls = []

        class Done:
            def __init__(self, out=""):
                self.stdout = out

        def run(cmd, **kw):
            calls.append((cmd, kw.get("input")))
            return Done(NEW + "\n" if "find-generic-password" in cmd else "")
        self.assertTrue(key_change.store(NEW, run=run))
        self.assertEqual(calls[0][0], ["security", "-i"])
        self.assertIn(NEW, calls[0][1])
        for cmd, _ in calls:
            self.assertNotIn(NEW, " ".join(cmd))                     # never on a command line
        self.assertFalse(key_change.store(OTHER, run=run))           # read-back differs: not stored
        self.assertFalse(key_change.store('sk-ant-x" -A', run=lambda *a, **k: Done()))


if __name__ == "__main__":
    unittest.main()
