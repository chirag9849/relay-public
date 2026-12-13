"""A friend copy stays a friend copy (audit M3, 4 Dec 2026): deleting or changing activation_policy.json no longer turns
the PIN activation and the kill switch off. His own copy (no policy, no pack_version.json) and the public edition stay
un-gated. A throwaway key and temp folders only; no network (the policy's address is a closed port on 127.0.0.1)."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

RELAY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RELAY))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import activation  # noqa: E402
import activation_fakes as fakes  # noqa: E402

DAY = 86400
URL = "http://127.0.0.1:9/activate"
STAMP_51 = "20261204.120000"


def load_activation(path: Path):
    spec = importlib.util.spec_from_file_location(f"_act_{abs(hash(str(path)))}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FriendCopyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="relay-friend-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.folder = self.root / "Relay"
        self.folder.mkdir()
        self.data = self.root / "data"
        self.data.mkdir()
        self.key = fakes.key()
        self.other = fakes.key(1)
        self.pc = activation.pc_id()
        self.policy = {**self.key.public, "url": URL}

    # -- helpers
    def write_policy(self, body=None):
        (self.folder / activation.POLICY_NAME).write_text(json.dumps(body or self.policy), encoding="utf-8")

    def pack_version(self, **extra):
        (self.folder / "pack_version.json").write_text(json.dumps({"version": STAMP_51, "label": "5.1", **extra}),
                                                      encoding="utf-8")

    def record(self, token_age=0, checked_ago=0, **extra):
        now = time.time()
        body = {**self.key.receipt(self.pc, age_s=token_age), "ok_at": now - checked_ago, "tried_at": now - checked_ago,
                "seen": now, **extra}
        (self.data / activation.RECEIPT_NAME).write_text(json.dumps(body), encoding="utf-8")

    def state(self, packed=None):
        with mock.patch.object(activation, "PACKED_POLICY", packed):
            return activation.status(self.folder, self.data)

    def blocked(self, packed=None):
        with mock.patch.object(activation, "PACKED_POLICY", packed), \
                mock.patch.object(activation, "start_check", lambda *a, **k: None):
            return activation.block_message(self.folder, self.data)

    # -- his own copy and the public edition: nothing changes
    def test_his_own_copy_is_not_gated(self):
        self.assertFalse(activation.is_friend_copy(self.folder))
        self.assertEqual(self.state(), "off")
        self.assertIsNone(self.blocked())
        self.record()                                 # even a stray receipt in data does not gate his copy
        self.assertEqual(self.state(), "off")

    def test_the_source_file_carries_no_policy(self):
        self.assertIsNone(activation.PACKED_POLICY)
        self.assertEqual((RELAY / "activation.py").read_text(encoding="utf-8").count("\nPACKED_POLICY = None\n"), 1)

    def test_public_edition_is_not_gated(self):
        self.pack_version(edition="public")
        self.assertEqual(self.state(), "off")
        (self.folder / "pack_version.json").write_text(json.dumps({"version": STAMP_51, "label": "1.0-public"}))
        (self.folder / "edition.json").write_text(json.dumps({"edition": "public"}))
        self.assertEqual(self.state(), "off")

    # -- a friend copy with the policy deleted
    def test_deleted_policy_refuses_with_the_built_in_mark(self):
        self.record()
        self.write_policy()
        self.assertEqual(self.state(self.policy), "ok")
        (self.folder / activation.POLICY_NAME).unlink()
        self.assertEqual(self.state(self.policy), "not_activated")
        self.assertIn("not activated", self.blocked(self.policy))

    def test_deleted_policy_refuses_with_only_pack_version(self):
        self.record()
        self.pack_version()
        self.assertTrue(activation.is_friend_copy(self.folder))
        self.assertEqual(self.state(), "not_activated")
        self.assertIsNotNone(self.blocked())

    def test_garbage_pack_version_is_not_a_mark(self):
        (self.folder / "pack_version.json").write_text("{not json")
        self.assertFalse(activation.is_friend_copy(self.folder))
        (self.folder / "pack_version.json").write_text(json.dumps({"version": "5.1"}))
        self.assertFalse(activation.is_friend_copy(self.folder))

    # -- a friend copy with the policy changed
    def test_changed_policy_refuses(self):
        self.record()
        for changed in ({**self.policy, "url": "https://example.invalid/activate"},
                        {**self.other.public, "url": URL}):
            with self.subTest(changed=changed["url"]):
                self.write_policy(changed)
                self.assertEqual(self.state(self.policy), "not_activated")
                self.assertIsNotNone(self.blocked(self.policy))

    def test_a_friends_own_key_cannot_activate_a_changed_copy(self):
        """Swapping in his own key and a receipt signed with it: still refused (the built-in policy decides)."""
        own = {**self.other.public, "url": URL}
        self.write_policy(own)
        now = time.time()
        (self.data / activation.RECEIPT_NAME).write_text(json.dumps(
            {**self.other.receipt(self.pc), "ok_at": now, "tried_at": now, "seen": now}), encoding="utf-8")
        self.assertEqual(self.state(), "ok")                  # without the mark, that would have passed
        self.assertEqual(self.state(self.policy), "not_activated")

    # -- the lease and the cancel still hold
    def test_three_days_without_a_signed_answer_still_lapse(self):
        self.write_policy()
        self.record(token_age=4 * DAY, checked_ago=4 * DAY)
        self.assertEqual(self.state(self.policy), "lapsed")

    def test_a_cancel_still_blocks_for_good(self):
        self.write_policy()
        self.record(cancelled=self.key.check_reply(self.pc, "0" * 32, "cancelled"))
        self.assertEqual(self.state(self.policy), "cancelled")
        (self.folder / activation.POLICY_NAME).unlink()       # deleting the file does not undo it
        self.assertEqual(self.state(self.policy), "not_activated")
        self.assertIsNotNone(self.blocked(self.policy))

    # -- repair and the command
    def test_repair_puts_the_file_back(self):
        self.record()
        with mock.patch.object(activation, "PACKED_POLICY", self.policy):
            self.assertTrue(activation.repair_policy(self.folder))
            self.assertEqual(activation.read_policy(self.folder), self.policy)
            self.write_policy({**self.policy, "url": "https://example.invalid/x"})
            self.assertTrue(activation.repair_policy(self.folder))
            self.assertEqual(activation.status(self.folder, self.data), "ok")
        self.assertFalse(activation.repair_policy(self.folder))   # his own copy: nothing to put back

    def test_activate_command_repairs_and_needs_no_pin(self):
        self.record()
        out = io.StringIO()
        with mock.patch.object(activation, "PACKED_POLICY", self.policy), \
                mock.patch.object(activation, "HERE", self.folder), \
                mock.patch.object(activation, "run_check", lambda *a, **k: None), \
                contextlib.redirect_stdout(out):
            code = activation.main(["--data", str(self.data)])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("put back", out.getvalue())
        self.assertIn("already activated", out.getvalue())

    def test_activate_command_without_a_built_in_copy_says_fresh_download(self):
        self.pack_version()
        out = io.StringIO()
        with mock.patch.object(activation, "HERE", self.folder), contextlib.redirect_stdout(out):
            code = activation.main(["--data", str(self.data)])
        self.assertEqual(code, 1)
        self.assertIn("fresh download", out.getvalue())

    # -- an update from 5.1
    def test_update_from_51_keeps_working(self):
        """A 5.1 copy (policy file, receipt, pack_version.json, activation.py without the mark) gets the new
        activation.py with the same policy built in: still ok, with no new PIN."""
        self.write_policy()
        self.pack_version()
        self.record(checked_ago=1800)
        old = (RELAY / "activation.py").read_text(encoding="utf-8")
        (self.folder / "activation.py").write_text(old, encoding="utf-8")
        before = load_activation(self.folder / "activation.py")
        self.assertEqual(before.status(self.folder, self.data), "ok")
        if not (RELAY.parent / "relay-pack" / "build_pack.py").exists():
            self.skipTest("build_pack.py is private (not in the public copy)")
        sys.path.insert(0, str(RELAY.parent / "relay-pack"))
        try:
            import build_pack
        finally:
            sys.path.remove(str(RELAY.parent / "relay-pack"))
        (self.folder / "activation.py").write_text(build_pack.embed_policy(old, self.policy), encoding="utf-8")
        after = load_activation(self.folder / "activation.py")
        self.assertEqual(after.PACKED_POLICY, self.policy)
        self.assertEqual(after.status(self.folder, self.data), "ok")
        (self.folder / activation.POLICY_NAME).unlink()
        self.assertEqual(after.status(self.folder, self.data), "not_activated")

    def test_updater_does_not_say_nothing_to_update_for_a_damaged_friend_copy(self):
        import updater
        self.pack_version()
        said = []
        with mock.patch.object(updater.activation, "PACKED_POLICY", None):
            code = updater.run_update(self.folder, self.data, say=said.append, fetcher=None, installer=None)
        self.assertEqual(code, 1)
        self.assertNotIn("does not use the invite service", " ".join(said))
        self.assertIn("not activated", " ".join(said))


if __name__ == "__main__":
    unittest.main()
