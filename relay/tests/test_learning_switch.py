"""Tests for learning_switch.py: the remote switch that turns learning off everywhere (owner, 28 Nov).

No network: every fetch goes to a fake urlopen, and the signing key is a throwaway test key.
Run from relay/: python -m unittest tests.test_learning_switch -v
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import learning_switch as S
from tests import activation_fakes as fakes

NOW = 1_795_800_000.0
AT = 1_795_800_000_000


class Web:
    """A fake urlopen: gives the queued answer and remembers the addresses asked."""

    def __init__(self, answer=None):
        self.answer, self.asked = answer, []

    def __call__(self, req, timeout=None):
        self.asked.append(req.full_url)
        if isinstance(self.answer, Exception):
            raise self.answer
        return io.BytesIO(json.dumps(self.answer).encode("utf-8"))


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.folder = self.dir / "Relay"
        self.folder.mkdir()
        self.data = self.dir / "data"
        self.key = fakes.key()
        self.public = {"n": format(self.key.n, "x"), "e": 65537}
        self.key_file = self.dir / "activation_public.json"
        self.key_file.write_text(json.dumps(self.public), encoding="utf-8")
        patch = mock.patch.object(S, "KEY_FILE", self.key_file)
        patch.start()
        self.addCleanup(patch.stop)

    def answer(self, state="off", at=AT, kind="learning", key=None, **extra):
        return (key or self.key).signed({"kind": kind, "state": state, "changed": at - 5, "at": at, **extra})

    def refresh(self, web, now=NOW):
        return S.refresh(self.data, now=now, urlopen=web, folder=self.folder)


class SwitchTests(Base):
    def test_default_is_on_and_reading_it_never_fetches(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("no network")):
            self.assertTrue(S.is_on(self.data))

    def test_answered_only_once_a_signed_answer_is_stored(self):
        self.assertFalse(S.answered(self.data))
        self.refresh(Web(OSError("unreachable")))
        self.assertFalse(S.answered(self.data))
        self.refresh(Web(self.answer("off")), now=NOW + 3600)
        self.assertTrue(S.answered(self.data))

    def test_a_signed_off_turns_learning_off_and_a_newer_on_turns_it_on(self):
        web = Web(self.answer("off"))
        self.assertFalse(self.refresh(web))
        self.assertFalse(S.is_on(self.data))
        self.assertTrue(self.refresh(Web(self.answer("on", at=AT + 1)), now=NOW + 3600))
        self.assertTrue(S.is_on(self.data))

    def test_the_owner_copy_asks_the_invite_service_with_the_public_key_file(self):
        web = Web(self.answer("off"))
        self.refresh(web)
        self.assertEqual(web.asked, ["https://relay-invite.example.invalid/learning"])

    def test_a_pack_uses_the_address_and_key_in_its_activation_policy(self):
        other = fakes.key(1)
        (self.folder / "activation_policy.json").write_text(json.dumps(
            {"n": format(other.n, "x"), "e": 65537, "url": "https://invite.example.test/activate"}), encoding="utf-8")
        web = Web(self.answer("off", key=other))
        self.assertFalse(self.refresh(web))
        self.assertEqual(web.asked, ["https://invite.example.test/learning"])

    def test_at_most_one_fetch_an_hour_even_when_it_fails(self):
        web = Web(OSError("unreachable"))
        self.assertTrue(self.refresh(web))
        self.refresh(web, now=NOW + 3599)
        self.assertEqual(len(web.asked), 1)
        self.refresh(web, now=NOW + 3600)
        self.assertEqual(len(web.asked), 2)

    def test_the_last_good_value_stays_when_unreachable(self):
        self.refresh(Web(self.answer("off")))
        self.assertFalse(self.refresh(Web(OSError("down")), now=NOW + 7200))
        self.assertFalse(S.is_on(self.data))

    def test_refused_wrong_signature_wrong_kind_older_or_odd_answers(self):
        bad = [self.answer("off", key=fakes.key(1)),
               self.answer("off", kind="check"),
               self.answer("off", kind="activation"),
               self.answer("maybe"),
               self.key.signed({"kind": "learning", "state": "off", "changed": 1, "at": "later"}),
               {"payload": json.dumps({"kind": "learning", "state": "off", "changed": 1, "at": AT}), "sig": "AAAA"},
               ["not", "an", "object"]]
        for i, message in enumerate(bad):
            self.assertTrue(self.refresh(Web(message), now=NOW + 3600 * i), i)

    def test_an_older_answer_never_replaces_a_newer_one(self):
        self.refresh(Web(self.answer("off", at=AT)))
        self.assertFalse(self.refresh(Web(self.answer("on", at=AT - 1)), now=NOW + 3600))
        self.assertFalse(S.is_on(self.data))

    def test_without_a_usable_key_nothing_is_fetched(self):
        self.key_file.unlink()
        web = Web(self.answer("off"))
        self.assertTrue(self.refresh(web))
        self.assertEqual(web.asked, [])

    def test_a_test_run_never_reaches_the_real_service(self):
        with mock.patch.dict(os.environ, {"RELAY_NO_SMART": "1"}), \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("no network")) as real:
            self.assertTrue(S.refresh(self.data, now=NOW, folder=self.folder))
        self.assertEqual(real.call_count, 0)

    def test_is_on_uses_the_relay_data_folder_by_default(self):
        self.refresh(Web(self.answer("off")))
        with mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(self.data)}):
            self.assertFalse(S.is_on())


if __name__ == "__main__":
    unittest.main()
