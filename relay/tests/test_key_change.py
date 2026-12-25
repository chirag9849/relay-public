"""relay key (key_change.py): the Mac Relay app's "Change API key". No network, no Keychain: the test, the store and the
questions are fakes. Run from relay/: python -m unittest tests.test_key_change -v"""
from __future__ import annotations

import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import key_change  # noqa: E402

NEW = "sk-ant-api03-" + "test" * 6          # built at run time: no key-like literal for the secret scan
OTHER = "sk-ant-api03-" + "next" * 6


class Run:
    def __init__(self, pasted, tested=(), answers=(), saved=True):
        self.pasted, self.tested, self.answers, self.saved = list(pasted), list(tested), list(answers), saved
        self.lines, self.stored, self.tests = [], [], []

    def go(self, platform="darwin"):
        def ask(_):
            return self.pasted.pop(0)

        def answer(_):
            return self.answers.pop(0)

        def tester(key):
            self.tests.append(key)
            return self.tested.pop(0)

        def saver(key):
            self.stored.append(key)
            return self.saved
        return key_change.run_change(ask=ask, answer=answer, say=self.lines.append, tester=tester, saver=saver,
                                     platform=platform)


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

    def test_windows_points_to_the_relay_window(self):
        r = Run([NEW], ["ok"])
        self.assertEqual(r.go(platform="win32"), 1)
        self.assertEqual((r.tests, r.stored), ([], []))
        self.assertIn("Change", r.lines[0])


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
