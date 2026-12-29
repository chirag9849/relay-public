"""One-PC activation (the pack version only). A throwaway key and a fake /activate on 127.0.0.1: no real
service, key or PIN. Every file is written in a temp folder; relay\\ itself is only read."""
from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

RELAY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RELAY))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import activation  # noqa: E402
import activation_fakes as fakes  # noqa: E402
import mcp_server  # noqa: E402
import relay as relay_core  # noqa: E402
import server  # noqa: E402

NO_WINDOW = 0x08000000 if os.name == "nt" else 0
HOW = "activation.py" if sys.platform == "darwin" else "Activate-Relay.cmd"      # a Mac has no .cmd files: the message says to run this in Terminal


class TempCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="relay-activation-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.folder = self.root / "Relay"
        self.folder.mkdir()
        self.data = self.root / "data"
        self.key = fakes.key()
        self.pc = activation.pc_id()

    def policy(self, url="http://127.0.0.1:9/activate", **changes):
        body = {**self.key.public, "url": url, **changes}
        (self.folder / activation.POLICY_NAME).write_text(json.dumps(body), encoding="utf-8")

    def receipt(self, obj=None):
        """Write the activation file. By default: made for this PC just now, and no check due."""
        self.data.mkdir(exist_ok=True)
        if obj is None:
            obj = {**self.key.receipt(self.pc), "ok_at": time.time(), "tried_at": time.time()}
        text = obj if isinstance(obj, str) else json.dumps(obj)
        (self.data / activation.RECEIPT_NAME).write_text(text, encoding="utf-8")

    def record(self, token_age=0, checked_ago=0, tried_ago=None, **extra):
        """An activation file with a token token_age seconds old, last checked checked_ago seconds ago."""
        now = time.time()
        self.receipt({**self.key.receipt(self.pc, age_s=token_age), "ok_at": now - checked_ago,
                      "tried_at": now - (checked_ago if tried_ago is None else tried_ago), **extra})

    def saved(self) -> dict:
        for _ in range(100):          # a background check may be swapping the file this very moment
            try:
                return json.loads((self.data / activation.RECEIPT_NAME).read_text(encoding="utf-8"))
            except OSError:
                time.sleep(0.02)
        raise AssertionError("the activation file cannot be read")

    def wait_for(self, what, seconds=30):
        end = time.time() + seconds
        while time.time() < end:
            if what():
                return True
            time.sleep(0.1)
        return False

    def blocked(self):
        return activation.block_message(self.folder, self.data)

    def status(self):
        return activation.status(self.folder, self.data)


# ------------------------------------------------------------------ the PC id and the signature

class TestPcId(unittest.TestCase):
    def test_is_a_hash_and_never_the_raw_id(self):
        with mock.patch.object(activation, "machine_guid", lambda: "made-up-guid"):
            got = activation.pc_id()
        self.assertEqual(got, hashlib.sha256(b"relay-setup:made-up-guid").hexdigest())
        self.assertNotIn("made-up-guid", got)

    def test_same_id_as_the_download_setup(self):
        setup = (RELAY.parent / "relay-pack" / "invite" / "setup" / "Get-Relay.ps1")
        if not setup.is_file():
            self.skipTest("no download setup next to this relay folder")
        self.assertIn("'" + activation.PC_PREFIX + "' + $guid", setup.read_text(encoding="utf-8"))
        self.assertRegex(activation.pc_id(), r"^[0-9a-f]{64}$")


class TestSignature(unittest.TestCase):
    def setUp(self):
        self.key = fakes.key()
        self.policy = {**self.key.public, "url": "https://example.test/activate"}
        self.payload = '{"v":1,"pc":"abc"}'

    def ok(self, payload, sig):
        return activation.verify(self.policy, payload, sig)

    def test_good_signature(self):
        self.assertIs(self.ok(self.payload, self.key.sign(self.payload)), True)

    def test_changed_payload_or_other_key(self):
        sig = self.key.sign(self.payload)
        self.assertFalse(self.ok(self.payload + " ", sig))
        self.assertFalse(self.ok(self.payload, fakes.key(1).sign(self.payload)))

    def test_malformed_signatures(self):
        raw = base64.b64decode(self.key.sign(self.payload))
        flipped = bytes([raw[0], raw[1] ^ 1]) + raw[2:]
        for bad in ("", "not base64!!", None, 5, base64.b64encode(raw[:-1]).decode(), base64.b64encode(b"\x00" + raw).decode(),
                    base64.b64encode(flipped).decode(), base64.b64encode(b"\xff" * self.key.k).decode()):
            self.assertFalse(self.ok(self.payload, bad), repr(bad)[:40])

    def test_signature_plus_modulus_is_refused(self):
        # s + n verifies under plain pow(), so the "sig < n" check has to stop it
        for i in range(60):
            payload = self.payload + str(i)
            s = int.from_bytes(base64.b64decode(self.key.sign(payload)), "big") + self.key.n
            if s.bit_length() <= self.key.k * 8:
                self.assertFalse(self.ok(payload, base64.b64encode(s.to_bytes(self.key.k, "big")).decode()))
                return
        self.skipTest("this throwaway key leaves no room above n")

    def test_forged_padding_is_refused(self):
        t = fakes.SHA256_PREFIX + hashlib.sha256(self.payload.encode()).digest()
        k = self.key.k
        blocks = [
            b"\x00\x01" + b"\xff" * 8 + b"\x00" + t + b"\x00" * (k - len(t) - 11),     # short padding, junk after
            b"\x00\x02" + b"\xff" * (k - len(t) - 3) + b"\x00" + t,                    # wrong block type
            b"\x00\x01" + b"\xff" * (k - len(t) - 4) + b"\x00\x00" + t,                # a zero inside the padding
            b"\x00\x01" + b"\xff" * (k - 32 - 3) + b"\x00" + t[-32:],                  # no DigestInfo
        ]
        for block in blocks:
            self.assertEqual(len(block), k)
            self.assertFalse(self.ok(self.payload, self.key.sign_block(block)))

    def test_matches_the_web_crypto_the_service_uses(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        code = """(async () => {
  const a = { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" };
  const k = await crypto.subtle.generateKey(a, true, ["sign", "verify"]);
  const payload = JSON.stringify({ v: 1, pc: "ab".repeat(32), invite: "x", at: new Date().toISOString() });
  const sig = await crypto.subtle.sign(a.name, k.privateKey, new TextEncoder().encode(payload));
  const jwk = await crypto.subtle.exportKey("jwk", k.publicKey);
  console.log(JSON.stringify({ payload, sig: Buffer.from(sig).toString("base64"),
                               n: Buffer.from(jwk.n, "base64url").toString("hex") }));
})();"""
        p = subprocess.run([node, "-e", code], capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        self.assertEqual(p.returncode, 0, p.stderr)
        got = json.loads(p.stdout)
        policy = {"n": got["n"], "e": 65537, "url": "https://example.test/activate"}
        activation.check_policy(policy)
        self.assertTrue(activation.verify(policy, got["payload"], got["sig"]))


# ------------------------------------------------------------------ when the check is needed

class TestWhenRequired(TempCase):
    def test_owner_copy_has_no_policy_file_and_needs_nothing(self):
        self.assertFalse((RELAY / activation.POLICY_NAME).exists(), "relay\\ must never hold a policy file")
        boom = mock.Mock(side_effect=AssertionError("the owner's copy must not look at this PC or the network"))
        with mock.patch.object(activation, "machine_guid", boom), mock.patch("urllib.request.urlopen", boom), \
                mock.patch.object(activation, "start_check", boom), mock.patch("subprocess.Popen", boom):
            for folder, data in ((None, None), (self.folder, self.data)):    # his relay\ and any copy without a policy
                self.assertIsNone(activation.block_message(folder, data))
                self.assertIsNone(activation.block_message(folder, data, detached=True))
                self.assertEqual(activation.status(folder, data), "off")
                activation.run_check(folder, data)
                activation.refresh_if_lapsed(folder, data)
        boom.assert_not_called()
        self.assertFalse(self.data.exists())

    def test_policy_without_activation_blocks_and_says_how(self):
        self.policy()
        msg = self.blocked()
        self.assertIn("not activated", msg)
        self.assertIn(str(self.folder / HOW), msg)
        self.assertIn("type your PIN", msg)

    def test_valid_receipt_unblocks_with_no_network(self):
        self.policy()
        self.receipt()
        with mock.patch("urllib.request.urlopen", mock.Mock(side_effect=AssertionError("no phoning home"))):
            self.assertIsNone(self.blocked())

    def test_receipt_for_another_pc_blocks(self):
        self.policy()
        self.receipt()
        with mock.patch.object(activation, "machine_guid", lambda: "another-pc"):
            self.assertIsNotNone(self.blocked())

    def test_bad_receipts_block(self):
        self.policy()
        other = fakes.key(1)
        signed_text = {"payload": "not json", "sig": self.key.sign("not json")}
        a_list = {"payload": "[1]", "sig": self.key.sign("[1]")}
        for bad in ("", "{", "[]", "null", json.dumps({"payload": "x"}), json.dumps(other.receipt(self.pc)),
                    json.dumps(self.key.receipt("0" * 64)), json.dumps(self.key.receipt(self.pc, v=2)),
                    json.dumps(signed_text), json.dumps(a_list), json.dumps(self.key.receipt(self.pc, invite=5)),
                    json.dumps(self.key.receipt(self.pc, at="yesterday")),
                    json.dumps(self.key.signed({"v": 1, "pc": self.pc, "invite": fakes.INVITE, "at": fakes.stamp()})),
                    json.dumps(self.key.receipt(self.pc, kind="check"))):
            self.receipt(bad)
            self.assertIsNotNone(self.blocked(), bad[:60])

    def test_broken_policy_fails_closed(self):
        self.receipt()                       # a good receipt must not help when the policy is broken
        good = {**self.key.public, "url": "https://example.test/activate"}
        broken = ["", "{", "[]", "{}", json.dumps({"n": good["n"], "url": good["url"]}),
                  json.dumps({**good, "e": 3}), json.dumps({**good, "e": "65537"}), json.dumps({**good, "n": "zz"}),
                  json.dumps({**good, "n": "ab" * 64}), json.dumps({**good, "n": 12345}),
                  json.dumps({**good, "url": "http://example.test/activate"}), json.dumps({**good, "url": "file:///x"}),
                  json.dumps({**good, "url": ""}), json.dumps({**good, "d": "1234"})]
        for text in broken:
            (self.folder / activation.POLICY_NAME).write_text(text, encoding="utf-8")
            self.assertIsNotNone(self.blocked(), text[:60])
        (self.folder / activation.POLICY_NAME).unlink()
        (self.folder / activation.POLICY_NAME).mkdir()               # unreadable counts as broken
        self.assertIsNotNone(self.blocked())

    def test_data_folder_follows_the_test_variable_then_sits_next_to_the_code(self):
        with mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(self.data)}):
            self.assertEqual(activation.default_data_dir(self.folder), self.data)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RELAY_DATA_DIR", None)
            self.assertEqual(activation.default_data_dir(self.folder), self.folder / "data")


class TestProof(TempCase):
    """activation.proof(): the signed token shared_learning.py sends, only to the learning Worker."""
    HOUR, DAY = 3600, 86400

    def test_an_activated_pc_gives_its_signed_token_and_nothing_else(self):
        self.policy()
        self.record()
        got = activation.proof(self.folder, self.data)
        saved = self.saved()
        self.assertEqual(got, {"payload": saved["payload"], "sig": saved["sig"]})
        body = json.loads(got["payload"])
        self.assertEqual((body["kind"], body["v"], body["pc"]), ("activation", 1, self.pc))
        self.assertNotIn("proof", got)                      # not the check replies, times or any PIN
        self.assertNotIn(fakes.GOOD_PIN, json.dumps(got))

    def test_never_touches_the_network(self):
        self.policy()
        self.record(checked_ago=2 * self.HOUR)               # a check is due: asking for the proof must not start it
        boom = mock.Mock(side_effect=AssertionError("no network, no check"))
        with mock.patch("urllib.request.urlopen", boom), mock.patch.object(activation, "start_check", boom):
            self.assertIsNotNone(activation.proof(self.folder, self.data))
        boom.assert_not_called()

    def test_none_without_a_policy_file_the_owner_copy(self):
        self.record()
        self.assertIsNone(activation.proof(self.folder, self.data))
        self.assertIsNone(activation.proof(None, self.data))     # relay\ itself has no policy file

    def test_none_when_not_activated_cancelled_lapsed_or_for_another_pc(self):
        self.policy()
        self.assertIsNone(activation.proof(self.folder, self.data))                  # nothing saved
        self.record(cancelled=self.key.check_reply(self.pc, "0" * 32, "cancelled"))
        self.assertIsNone(activation.proof(self.folder, self.data))
        self.record(token_age=10 * self.DAY, checked_ago=10 * self.DAY)
        self.assertIsNone(activation.proof(self.folder, self.data))
        self.record()
        with mock.patch.object(activation, "machine_guid", lambda: "another-pc"):
            self.assertIsNone(activation.proof(self.folder, self.data))
        self.receipt(json.dumps(fakes.key(1).receipt(self.pc)))                       # signed by another key
        self.assertIsNone(activation.proof(self.folder, self.data))
        self.receipt("{")
        self.assertIsNone(activation.proof(self.folder, self.data))

    def test_activated_at_is_the_signed_tokens_time_and_none_for_anything_else(self):
        self.policy()
        self.record(token_age=5 * self.DAY, checked_ago=self.HOUR)
        want = activation._epoch(json.loads(self.saved()["payload"])["at"])
        self.assertAlmostEqual(activation.activated_at(self.folder, self.data), want, places=3)
        self.assertAlmostEqual(want, time.time() - 5 * self.DAY, delta=60)
        with mock.patch.object(activation, "machine_guid", lambda: "another-pc"):
            self.assertIsNone(activation.activated_at(self.folder, self.data))
        self.receipt(json.dumps(fakes.key(1).receipt(self.pc)))                       # signed by another key
        self.assertIsNone(activation.activated_at(self.folder, self.data))
        self.receipt("{")
        self.assertIsNone(activation.activated_at(self.folder, self.data))
        (self.data / activation.RECEIPT_NAME).unlink()
        self.assertIsNone(activation.activated_at(self.folder, self.data))


# ------------------------------------------------------------------ activating

class TestActivate(TempCase):
    def setUp(self):
        super().setUp()
        self.service = fakes.FakeService(self.key)
        self.addCleanup(self.service.close)
        self.policy(url=self.service.url)

    def refused(self, pin=fakes.GOOD_PIN):
        with self.assertRaises(activation.ActivationError) as caught:
            activation.activate(pin, self.folder, self.data)
        self.assertFalse(self.data.exists(), "nothing may be created when activation fails")
        return caught.exception

    def test_good_pin_activates_and_then_works_offline(self):
        activation.activate(fakes.GOOD_PIN, self.folder, self.data)
        self.assertIsNone(self.blocked())
        [req] = self.service.requests
        self.assertEqual(req["body"], {"pin": fakes.GOOD_PIN, "pc": self.pc})
        self.assertEqual((req["path"], req["agent"], req["type"]), ("/activate", "Relay-Activate/1", "application/json"))
        self.assertEqual(sorted(p.name for p in self.data.iterdir()), [activation.RECEIPT_NAME, activation.LOCK_NAME])
        saved = self.saved()
        self.assertEqual(set(saved), {"payload", "sig", "seen", "ok_at", "tried_at"})
        self.assertNotIn(fakes.GOOD_PIN, json.dumps(saved))
        self.service.close()
        self.assertIsNone(self.blocked())
        self.assertEqual(self.service.checks, [])     # a fresh activation counts as a successful check

    def test_wrong_pin_gives_the_servers_words_and_may_be_retried(self):
        err = self.refused("000000")
        self.assertEqual(str(err), fakes.REFUSAL)
        self.assertIs(err.retry, True)

    def test_busy_or_closed_service_is_not_retried(self):
        for status in (429, 503):
            self.service.reply = lambda pin, pc: (status, {"error": "Please wait."})
            err = self.refused()
            self.assertEqual((str(err), err.retry), ("Please wait.", False))
        self.service.reply = lambda pin, pc: (500, b"<html>oops</html>")
        err = self.refused()
        self.assertFalse(err.retry)
        self.assertNotIn("<html>", str(err))

    def test_servers_words_are_cleaned_before_printing(self):
        self.service.reply = lambda pin, pc: (403, {"error": "bad\x1b[31m\r\nline " + "x" * 1000})
        words = str(self.refused())
        self.assertTrue(words.isprintable())
        self.assertLessEqual(len(words), 300)

    def test_unsigned_or_wrong_answers_are_never_saved(self):
        other = fakes.key(1)
        for reply in (lambda pin, pc: (200, other.receipt(pc)),
                      lambda pin, pc: (200, self.key.receipt("1" * 64)),
                      lambda pin, pc: (200, {"payload": "x"}),
                      lambda pin, pc: (200, b"not json"),
                      lambda pin, pc: (200, [1, 2]),
                      lambda pin, pc: (200, self.key.check_reply(pc, "0" * 32, "cancelled"))):
            self.service.reply = reply
            self.assertFalse(self.refused().retry)

    def test_no_connection(self):
        self.service.close()
        err = self.refused()
        self.assertIn("Could not reach", str(err))
        self.assertFalse(err.retry)

    def test_a_pin_of_the_wrong_shape_is_not_sent(self):
        for pin in ("", "12345", "1234567", "12a456", "١٢٣٤٥٦", "ABCD234", "ABCD23456", "ABCD-234!", "x" * 65,
                    "ABCD 2345" + " " * 60):
            self.assertTrue(self.refused(pin).retry)
        self.assertEqual(self.service.requests, [])

    def test_a_look_alike_character_is_named_and_not_sent(self):
        for pin in ("ABCD-2340", "abcd-234o", "IBCD-2345", "LBCD-2345", "1BCD-2345"):
            err = self.refused(pin)
            self.assertTrue(err.retry)
            self.assertIn("0, O, 1, I or L", str(err))
        self.assertEqual(self.service.requests, [])

    def test_a_new_pin_in_any_spelling_is_sent_as_its_8_capitals(self):
        for pin in ("ABCD-2345", "abcd-2345", "abcd2345", " AbCd 2345 ", "ABCD\u20132345", "AB-CD-23-45",
                    "ABCD\u200b2345"):
            activation.activate(pin, self.folder, self.data)
            self.assertEqual(self.service.requests[-1]["body"]["pin"], fakes.NEW_PIN)
        self.assertEqual(activation.status(self.folder, self.data), "ok")

    def test_an_old_6_digit_pin_still_activates_with_or_without_spaces(self):
        for pin in (fakes.GOOD_PIN, "246 810", "246-810"):
            activation.activate(pin, self.folder, self.data)
            self.assertEqual(self.service.requests[-1]["body"]["pin"], fakes.GOOD_PIN)
        self.assertEqual(activation.status(self.folder, self.data), "ok")

    def test_broken_policy_sends_nothing(self):
        self.policy(url="http://example.test/activate")
        self.refused()
        self.assertEqual(self.service.requests, [])


class TestActivateCommand(TempCase):
    """activation.py run as the installer and Activate-Relay.cmd run it: python -I, the PIN typed on stdin."""

    def setUp(self):
        super().setUp()
        self.service = fakes.FakeService(self.key)
        self.addCleanup(self.service.close)
        shutil.copy2(RELAY / "activation.py", self.folder / "activation.py")
        self.policy(url=self.service.url)

    def run_cli(self, typed: str):
        cmd = [sys.executable, "-I", str(self.folder / "activation.py"), "--data", str(self.data)]
        return subprocess.run(cmd, input=typed, capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)

    def assert_pins_not_kept(self, p, *pins):
        for pin in pins:
            self.assertNotIn(pin, p.stdout + p.stderr)
            for f in self.root.rglob("*"):
                if f.is_file():
                    self.assertNotIn(pin.encode(), f.read_bytes(), f.name)

    def test_wrong_then_right(self):
        p = self.run_cli("000000\n" + fakes.GOOD_PIN + "\n")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn(fakes.REFUSAL, p.stdout)
        self.assertIn("activated", p.stdout)
        self.assertEqual(self.service.pins(), ["000000", fakes.GOOD_PIN])
        self.assert_pins_not_kept(p, "000000", fakes.GOOD_PIN)

    def test_a_new_pin_typed_with_a_hyphen_in_small_letters(self):
        p = self.run_cli("abcd-234o\nabcd-2345\n")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("0, O, 1, I or L", p.stdout)
        self.assertIn("activated", p.stdout)
        self.assertEqual(self.service.pins(), [fakes.NEW_PIN])
        self.assert_pins_not_kept(p, "abcd-2345", fakes.NEW_PIN)

    def test_three_wrong_pins_then_it_stops_and_creates_nothing(self):
        p = self.run_cli("000000\n111111\n222222\n" + fakes.GOOD_PIN + "\n")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(self.service.pins(), ["000000", "111111", "222222"])
        self.assertFalse(self.data.exists())
        self.assert_pins_not_kept(p, "000000", "111111", "222222")

    def test_too_many_tries_stops_at_once(self):
        self.service.reply = lambda pin, pc: (429, {"error": "Too many tries. Wait an hour."})
        p = self.run_cli(fakes.GOOD_PIN + "\n" + fakes.GOOD_PIN + "\n")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(len(self.service.requests), 1)
        self.assertIn("Too many tries. Wait an hour.", p.stdout)

    def test_nothing_typed(self):
        p = self.run_cli("")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        self.assertEqual(self.service.requests, [])

    def test_already_activated_does_not_ask(self):
        self.record(checked_ago=60)
        p = self.run_cli("")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("already activated", p.stdout)
        self.assertNotIn("Type your", p.stdout)
        self.assertEqual(self.service.requests, [])
        self.assertEqual(len(self.service.checks), 1)      # a fresh answer while the person is here

    def test_already_activated_works_without_internet(self):
        self.record(checked_ago=7200)
        self.service.close()
        p = self.run_cli("")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("already activated", p.stdout)

    def test_says_what_the_hourly_check_sends_and_that_access_can_be_switched_off(self):
        text = " ".join(self.run_cli(fakes.GOOD_PIN + "\n").stdout.split()).lower()
        for words in ("about once an hour", "invite id", "scrambled id of this mac" if sys.platform == "darwin" else "scrambled id of this pc", "random number",
                      "switch your access off", "3 days"):
            self.assertIn(words, text)

    def test_cancelled_pc_takes_a_new_pin(self):
        for already_known in (True, False):
            self.record(**({"cancelled": self.key.check_reply(self.pc, "0" * 32, "cancelled")} if already_known else {}))
            self.service.state = "active" if already_known else "cancelled"
            p = self.run_cli(fakes.GOOD_PIN + "\n")
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("cancelled", p.stdout)
            self.assertIn("Type your", p.stdout)
            self.assertNotIn("cancelled", self.saved())
            self.assertIsNone(self.blocked())

    def test_lapsed_pc_comes_back_without_a_pin(self):
        self.record(token_age=5 * 86400, checked_ago=5 * 86400)
        p = self.run_cli("")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("No PIN needed", p.stdout)
        self.assertEqual(self.service.requests, [])

    def test_background_check_prints_nothing(self):
        self.record(checked_ago=7200)
        self.service.state = "cancelled"
        cmd = [sys.executable, "-I", str(self.folder / "activation.py"), "--check", "--data", str(self.data)]
        p = subprocess.run(cmd, input="", capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertIn("cancelled", self.saved())

    def test_pin_cannot_be_given_on_the_command_line(self):
        cmd = [sys.executable, "-I", str(self.folder / "activation.py"), "--pin", fakes.GOOD_PIN, "--data", str(self.data)]
        p = subprocess.run(cmd, input="", capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(self.service.requests, [])


# ------------------------------------------------------------------ the kill switch: checks, the 3 day lease, cancelling

HOUR, DAY = 3600, 86400


class LeaseCase(TempCase):
    def setUp(self):
        super().setUp()
        self.service = fakes.FakeService(self.key)
        self.addCleanup(self.service.close)
        self.policy(url=self.service.url)

    def check(self):
        activation.run_check(self.folder, self.data)

    def cancel(self):
        self.service.state = "cancelled"
        self.check()


class TestCheckRequestAndReply(LeaseCase):
    def test_named_limits(self):
        self.assertEqual((activation.LEASE_S, activation.CHECK_EVERY_S, activation.CHECK_RETRY_S,
                          activation.FUTURE_SLACK_S), (3 * DAY, HOUR, 600, DAY))
        self.assertEqual(activation.check_url({"url": "https://x.example/activate"}), "https://x.example/check")

    def test_what_is_sent(self):
        self.record(checked_ago=2 * HOUR)
        self.check()
        self.check()
        first, second = self.service.checks
        mac = {"platform"} if sys.platform == "darwin" else set()       # a Mac names itself (rule 208)
        self.assertEqual(set(first["body"]), {"invite", "pc", "nonce"} | mac)
        self.assertEqual(first["body"].get("platform"), "mac" if mac else None)
        self.assertEqual((first["body"]["invite"], first["body"]["pc"]), (fakes.INVITE, self.pc))
        self.assertRegex(first["body"]["nonce"], r"^[0-9a-f]{32}$")
        self.assertNotEqual(first["body"]["nonce"], second["body"]["nonce"])
        self.assertEqual((first["path"], first["agent"], first["type"]), ("/check", "Relay-Activate/1", "application/json"))

    def test_active_reply_renews_the_lease(self):
        self.record(token_age=2.5 * DAY, checked_ago=2 * HOUR)
        self.check()
        saved = self.saved()
        self.assertEqual(json.loads(saved["proof"]["payload"])["state"], "active")
        self.assertAlmostEqual(saved["ok_at"], time.time(), delta=20)
        self.assertEqual(self.status(), "ok")

    def test_replies_that_do_not_check_out_neither_renew_nor_block(self):
        pc, key = self.pc, self.key
        old = key.check_reply(pc, "0" * 32)           # a real "active" reply replayed: its nonce is not ours

        def reply(**changes):
            return lambda b: (200, key.signed({"v": 1, "kind": "check", "pc": pc, "invite": fakes.INVITE,
                                               "nonce": b["nonce"], "state": "active", "at": fakes.stamp(), **changes}))

        cases = [lambda b: (200, fakes.key(1).check_reply(pc, b["nonce"])),
                 lambda b: (200, fakes.key(1).check_reply(pc, b["nonce"], "cancelled")),
                 lambda b: (200, old), reply(kind="activate"), reply(pc="1" * 64), reply(invite="someone-else"),
                 reply(nonce="f" * 32), reply(state="maybe"), reply(state="unknown"), reply(v=2),
                 reply(pc="1" * 64, state="cancelled"), reply(nonce="f" * 32, state="cancelled"),
                 lambda b: (200, key.receipt(pc)),       # an activation token is not a check reply
                 lambda b: (200, {"payload": "x", "sig": key.sign("x")}), lambda b: (200, b"not json"),
                 lambda b: (500, b"<html>"), lambda b: (403, {"error": "no", "state": "cancelled"}),
                 lambda b: (200, {"state": "cancelled"})]
        for i, case in enumerate(cases):
            self.record(token_age=DAY, checked_ago=2 * HOUR)
            before = self.saved()
            self.service.check_reply = case
            self.check()
            self.assertEqual(self.saved(), before, f"case {i}")
            self.assertEqual(self.status(), "ok", f"case {i}")

    def test_no_network_neither_renews_nor_blocks_early(self):
        self.record(token_age=2.9 * DAY, checked_ago=2 * HOUR)
        self.service.close()
        before = self.saved()
        self.check()
        self.assertEqual(self.saved(), before)
        self.assertEqual(self.status(), "ok")


class TestLease(LeaseCase):
    def test_lasts_3_days_from_the_activation_token(self):
        self.record(token_age=2.9 * DAY)
        self.assertEqual(self.status(), "ok")
        self.record(token_age=3.1 * DAY)
        self.assertEqual(self.status(), "lapsed")

    def test_lasts_3_days_from_the_newest_active_reply(self):
        self.record(token_age=30 * DAY, proof=self.key.check_reply(self.pc, "0" * 32, age_s=2.9 * DAY))
        self.assertEqual(self.status(), "ok")
        self.record(token_age=30 * DAY, proof=self.key.check_reply(self.pc, "0" * 32, age_s=3.1 * DAY))
        self.assertEqual(self.status(), "lapsed")

    def test_only_a_real_active_reply_counts_as_proof(self):
        for proof in (fakes.key(1).check_reply(self.pc, "0" * 32), self.key.check_reply(self.pc, "0" * 32, "unknown"),
                      self.key.check_reply("1" * 64, "0" * 32), self.key.check_reply(self.pc, "0" * 32, invite="other"),
                      self.key.receipt(self.pc), "junk", {"payload": "x"}):
            self.record(token_age=30 * DAY, proof=proof)
            self.assertEqual(self.status(), "lapsed", str(proof)[:80])

    def test_one_active_check_brings_a_lapsed_pc_back(self):
        self.record(token_age=10 * DAY, checked_ago=10 * DAY)
        self.assertEqual(self.status(), "lapsed")
        self.service.state = "unknown"
        self.check()
        self.assertEqual(self.status(), "lapsed")
        self.service.state = "active"
        self.check()
        self.assertEqual(self.status(), "ok")

    def test_proof_dated_over_a_day_in_the_future_is_refused(self):
        self.record(token_age=-0.9 * DAY)
        self.assertEqual(self.status(), "ok")
        self.record(token_age=-2 * DAY)
        self.assertEqual(self.status(), "lapsed")
        self.record(token_age=5 * DAY, checked_ago=2 * HOUR)
        self.service.check_reply = lambda b: (200, self.key.check_reply(b["pc"], b["nonce"], age_s=-2 * DAY))
        self.check()
        self.assertNotIn("proof", self.saved())
        self.assertEqual(self.status(), "lapsed")

    def test_clock_turned_back_needs_a_successful_check(self):
        self.record(seen=time.time() + 0.9 * DAY)
        self.assertEqual(self.status(), "ok")
        self.record(seen=time.time() + 2 * DAY, checked_ago=2 * HOUR)
        self.assertEqual(self.status(), "lapsed")
        self.service.state = "unknown"
        self.check()
        self.assertEqual(self.status(), "lapsed")
        self.service.state = "active"
        self.check()
        self.assertEqual(self.status(), "ok")
        self.assertAlmostEqual(self.saved()["seen"], time.time(), delta=20)

    def test_latest_time_seen_is_kept_and_never_goes_back(self):
        self.record(seen=time.time() - DAY)
        self.status()
        self.assertAlmostEqual(self.saved()["seen"], time.time(), delta=20)
        later = time.time() + 0.5 * DAY
        self.record(seen=later)
        self.status()
        self.assertEqual(self.saved()["seen"], later)

    def test_time_passing_then_the_clock_set_back_does_not_revive(self):
        self.record()
        with mock.patch.object(activation, "clock", lambda: time.time() + 5 * DAY):
            self.assertEqual(self.status(), "lapsed")
        self.assertEqual(self.status(), "lapsed")


class TestCancel(LeaseCase):
    def test_blocks_at_once_and_keeps_the_signed_reply(self):
        self.record(checked_ago=2 * HOUR, mine="untouched")
        self.cancel()
        self.assertEqual(self.status(), "cancelled")
        kept = self.saved()["cancelled"]
        self.assertTrue(activation.verify({**self.key.public}, kept["payload"], kept["sig"]))
        self.assertEqual(json.loads(kept["payload"])["state"], "cancelled")
        self.assertIn("cancelled", self.blocked())

    def test_nothing_older_revives_it_and_no_more_checks_are_sent(self):
        self.record(checked_ago=2 * HOUR, proof=self.key.check_reply(self.pc, "0" * 32))
        self.cancel()
        sent = len(self.service.checks)
        self.service.state = "active"
        self.check()
        activation.refresh_if_lapsed(self.folder, self.data)
        with mock.patch.object(activation, "start_check") as start:
            for _ in range(3):
                self.assertIsNotNone(self.blocked())
        start.assert_not_called()
        self.assertEqual((len(self.service.checks), self.status()), (sent, "cancelled"))

    def test_a_slow_active_answer_cannot_undo_a_cancel(self):
        self.record(checked_ago=2 * HOUR)

        def active_but_late(body):
            record = self.saved()
            record["cancelled"] = self.key.check_reply(self.pc, "0" * 32, "cancelled")
            (self.data / activation.RECEIPT_NAME).write_text(json.dumps(record), encoding="utf-8")
            return 200, self.key.check_reply(body["pc"], body["nonce"])

        self.service.check_reply = active_but_late
        self.check()
        self.assertEqual(self.status(), "cancelled")

    def test_cancel_counts_even_when_this_clock_is_far_behind(self):
        self.record(checked_ago=2 * HOUR)
        self.service.check_reply = lambda b: (200, self.key.check_reply(b["pc"], b["nonce"], "cancelled", age_s=-9 * DAY))
        self.check()
        self.assertEqual(self.status(), "cancelled")

    def test_an_answer_about_the_old_invite_does_not_touch_a_new_activation(self):
        self.record(checked_ago=2 * HOUR)

        def new_pin_meanwhile(body):
            self.receipt({**self.key.receipt(self.pc, invite="new-invite"), "ok_at": time.time(), "tried_at": time.time()})
            return 200, self.key.check_reply(body["pc"], body["nonce"], "cancelled")

        self.service.check_reply = new_pin_meanwhile
        self.check()
        self.assertEqual(self.status(), "ok")

    def test_new_pin_replaces_the_cancelled_record(self):
        self.record(checked_ago=2 * HOUR)
        self.cancel()
        activation.activate(fakes.GOOD_PIN, self.folder, self.data)
        self.assertNotIn("cancelled", self.saved())
        self.assertEqual(self.status(), "ok")

    def test_the_three_messages_are_different_and_plain(self):
        self.assertEqual(self.status(), "not_activated")
        messages = [self.blocked()]
        self.record(checked_ago=2 * HOUR)
        self.cancel()
        messages.append(self.blocked())
        self.record(token_age=4 * DAY)
        messages.append(self.blocked())
        for msg, words in zip(messages, ("not activated", "has been cancelled", "could not confirm")):
            self.assertIn(words, msg)
            self.assertIn(HOW, msg)
            self.assertTrue(msg.isascii())
        self.assertIn("3 days", messages[2])
        self.assertIn("internet", messages[2])
        self.assertEqual(len(set(messages)), 3)


class TestWhenToCheck(LeaseCase):
    def started(self, **record):
        self.record(**record)
        with mock.patch.object(activation, "start_check") as start:
            self.blocked()
            self.blocked()           # the first call claims the attempt, so a second one starts nothing
        return start.call_count

    def test_after_an_hour_and_not_within_10_minutes_of_the_last_try(self):
        self.assertEqual(self.started(checked_ago=30 * 60), 0)
        self.assertEqual(self.started(checked_ago=61 * 60), 1)
        self.assertEqual(self.started(checked_ago=2 * HOUR, tried_ago=9 * 60), 0)
        self.assertEqual(self.started(checked_ago=2 * HOUR, tried_ago=11 * 60), 1)
        self.assertEqual(self.started(checked_ago=-2 * HOUR), 1)          # clock turned back: still checks

    def test_lapsed_tries_right_away(self):
        self.assertEqual(self.started(token_age=4 * DAY, checked_ago=4 * DAY, tried_ago=2 * 60), 1)
        self.assertEqual(self.started(token_age=4 * DAY, checked_ago=4 * DAY, tried_ago=10), 0)

    def test_never_when_cancelled_or_not_activated(self):
        self.assertEqual(self.started(checked_ago=2 * HOUR,
                                      cancelled=self.key.check_reply(self.pc, "0" * 32, "cancelled")), 0)
        (self.data / activation.RECEIPT_NAME).unlink()
        with mock.patch.object(activation, "start_check") as start:
            self.blocked()
        start.assert_not_called()

    def test_the_gate_does_not_wait_for_the_check(self):
        self.record(checked_ago=2 * HOUR)
        self.service.check_delay = 3
        began = time.monotonic()
        self.assertIsNone(self.blocked())
        self.assertLess(time.monotonic() - began, 1.5)
        self.assertTrue(self.wait_for(lambda: "proof" in self.saved()), "the background check never arrived")

    @unittest.skipUnless(sys.platform == "win32", "Windows only: checks CREATE_NO_WINDOW / priority flags")
    def test_detached_check_runs_in_its_own_windowless_process(self):
        shutil.copy2(RELAY / "activation.py", self.folder / "activation.py")
        self.record(checked_ago=2 * HOUR)
        real = subprocess.Popen
        with mock.patch("subprocess.Popen", side_effect=real) as popen:
            self.assertIsNone(activation.block_message(self.folder, self.data, detached=True))
        args, kwargs = popen.call_args
        self.assertIn("--check", args[0])
        self.assertTrue(kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)
        for stream in ("stdin", "stdout", "stderr"):
            self.assertEqual(kwargs[stream], subprocess.DEVNULL)
        self.assertTrue(self.wait_for(lambda: "proof" in self.saved()), "the detached check never arrived")


class TestSharedLearningGate(unittest.TestCase):
    def rounds(self, message):
        ticks, done = [], threading.Event()

        class Fake:
            def __init__(self, *a, **k):
                pass

            def tick(self):
                ticks.append(1)

        def sleep(_):
            done.set()
            raise SystemExit      # ends the background thread after one round

        import shared_learning
        env = {k: v for k, v in os.environ.items() if k not in ("RELAY_NO_SHARED", "RELAY_NO_SMART")}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(shared_learning, "SharedLearning", Fake), \
                mock.patch.object(activation, "block_message", lambda *a, **k: message):
            thread = server.start_shared_learning(RELAY / "never-used", load_config=dict, sleep=sleep)
            self.assertTrue(done.wait(10))
            thread.join(10)
        return len(ticks)

    def test_blocked_sends_nothing(self):
        self.assertEqual(self.rounds("HOW-TO"), 0)

    def test_allowed_as_before(self):
        self.assertEqual(self.rounds(None), 1)


# ------------------------------------------------------------------ the gates

class RunningRelay:
    """Stands in for relay.Relay: records whether any model work was asked of it."""

    def __init__(self):
        self.calls = []

    def run(self, *a, **k):
        self.calls.append("run")
        return iter([{"type": "text", "text": "hi"}])

    def status(self):
        self.calls.append("status")
        return {}


class TestServerGate(TempCase):
    def setUp(self):
        super().setUp()
        self.relay = RunningRelay()
        self.httpd = server.make_server(self.relay, "127.0.0.1", 0)
        self.httpd.data_dir = self.root / "server-data"
        self.httpd.learning = None
        self.planned, self.handed = [], []
        self.httpd.plan_fn = lambda req: self.planned.append(req) or {"rec": None, "options": {}}
        self.httpd.handover_fn = lambda text: self.handed.append(text) or "note"
        t = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def lock(self):
        self.policy()
        self.httpd.activation_gate = lambda: activation.block_message(self.folder, self.data)

    def call(self, path, body=None, headers=None):
        url = f"http://127.0.0.1:{self.httpd.server_address[1]}{path}"
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    def test_default_gate_leaves_the_owner_copy_as_today(self):
        status, body = self.call("/api/pause")
        self.assertEqual(status, 200)
        self.assertNotIn("activated", json.loads(body))
        self.assertIs(json.loads(body)["paused"], False)
        status, _ = self.call("/route", {"text": "hello there", "first": True})
        self.assertEqual((status, len(self.planned)), (200, 1))
        self.assertEqual(self.call("/api/status")[0], 200)
        self.assertEqual(self.call("/")[0], 200)

    def test_locked_server_refuses_and_says_how_to_activate(self):
        self.lock()
        chat = {"messages": [{"role": "user", "content": "x" * 200_000}]}
        for path, body in (("/", None), ("/api/status", None), ("/v1/models", None), ("/api/learning/import", None),
                           ("/draft", None), ("/rating_due", None), ("/api/chat", chat), ("/v1/chat/completions", chat),
                           ("/handover", {"conversation": "abc"}), ("/event", {"event": "x"}),
                           ("/draft", {"text": "abc"}), ("/api/resume", {}), ("/turn_done", {})):
            status, text = self.call(path, body)
            self.assertEqual(status, 403, path)
            self.assertIn(HOW, json.loads(text)["error"], path)
        self.assertEqual((self.relay.calls, self.planned, self.handed), ([], [], []))
        self.assertFalse(self.httpd.data_dir.exists(), "a locked server writes nothing")

    def test_locked_chips_are_told_to_stay_quiet(self):
        # "paused" is what makes the browser extension show nothing instead of falling back to its own rules
        self.lock()
        for path, body in (("/route", {"text": "hello there", "first": True}), ("/api/pause", None),
                           ("/api/pause", {"minutes": 0})):
            status, text = self.call(path, body)
            got = json.loads(text)
            self.assertEqual((status, got["paused"], got["activated"]), (200, True, False), path)
            self.assertIn(HOW, got["error"])
        self.assertEqual(self.planned, [])

    def test_activating_unlocks_the_running_server(self):
        self.lock()
        self.assertEqual(self.call("/api/status")[0], 403)
        self.receipt()
        self.assertEqual(self.call("/api/status")[0], 200)
        self.assertIs(json.loads(self.call("/api/pause")[1])["paused"], False)

    def test_a_cancel_takes_effect_on_the_running_server(self):
        self.lock()
        with fakes.FakeService(self.key) as service:
            self.policy(url=service.url)
            self.record(checked_ago=2 * 3600)
            service.state = "cancelled"
            self.assertEqual(self.call("/api/status")[0], 200)       # answered at once; the check runs behind it
            self.assertTrue(self.wait_for(lambda: self.call("/api/status")[0] == 403))
            self.assertIn("has been cancelled", json.loads(self.call("/api/status")[1])["error"])
            self.assertIs(json.loads(self.call("/route", {"text": "hello there"})[1])["paused"], True)

    def test_other_websites_are_still_refused_first(self):
        self.lock()
        status, text = self.call("/api/status", headers={"Origin": "https://example.test"})
        self.assertEqual(status, 403)
        self.assertNotIn("Activate", text)
        status, text = self.call("/route", {"text": "x"}, headers={"Origin": "https://example.test"})
        self.assertEqual(status, 403)
        self.assertNotIn("Activate", text)


class TestServerStart(unittest.TestCase):
    def start(self, message):
        started = []
        out = io.StringIO()
        with mock.patch.object(activation, "block_message", lambda *a, **k: message), \
                mock.patch.object(server, "start_shared_learning", lambda *a, **k: started.append(1)), \
                mock.patch.object(server.RelayHTTPServer, "serve_forever", lambda self, **k: None), \
                contextlib.redirect_stdout(out):
            code = server.main(["--port", "0", "--no-browser"], relay_factory=RunningRelay)
        return code, started, out.getvalue()

    def test_locked_server_says_how(self):
        # the shared learning loop still starts: it asks the gate before every round (TestSharedLearningGate)
        code, started, out = self.start("Relay is not activated on this PC. HOW-TO")
        self.assertEqual((code, started), (0, [1]))
        self.assertIn("HOW-TO", out)

    def test_unlocked_server_starts_as_before(self):
        code, started, out = self.start(None)
        self.assertEqual((code, started), (0, [1]))
        self.assertNotIn("activated", out)


class TestCliGate(unittest.TestCase):
    def test_locked_ask_never_builds_relay(self):
        built = mock.Mock(side_effect=AssertionError("Relay must not be built"))
        err = io.StringIO()
        with mock.patch.object(activation, "block_message", lambda *a, **k: "HOW-TO activate"), \
                mock.patch.object(relay_core, "Relay", built), contextlib.redirect_stderr(err):
            self.assertEqual(relay_core._cli(["ask", "hello"]), 1)
        self.assertIn("HOW-TO activate", err.getvalue())

    def test_locked_status_still_works(self):
        fake = mock.Mock()
        fake.return_value.status.return_value = {"x": 1}
        out = io.StringIO()
        with mock.patch.object(activation, "block_message", lambda *a, **k: "HOW-TO"), \
                mock.patch.object(relay_core, "Relay", fake), contextlib.redirect_stdout(out):
            self.assertEqual(relay_core._cli(["status", "--json"]), 0)
        self.assertIn('"x": 1', out.getvalue())


class TestCliLapsed(LeaseCase):
    def test_ask_makes_one_quick_check_before_refusing(self):
        self.record(token_age=5 * DAY, checked_ago=5 * DAY)
        fake = mock.Mock()
        fake.return_value.run.return_value = iter([{"type": "text", "text": "hi"}])
        with mock.patch.object(activation, "HERE", self.folder), \
                mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(self.data)}), \
                mock.patch.object(relay_core, "Relay", fake), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(relay_core._cli(["ask", "hello"]), 0)
        self.assertEqual(len(self.service.checks), 1)


class TestMcpGate(unittest.TestCase):
    def call(self, name):
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": {"prompt": "hi"}}}
        built = mock.Mock(side_effect=AssertionError("Relay must not be built"))
        return mcp_server.handle_message(msg, built)["result"]

    def test_locked_tools_say_how_and_do_nothing(self):
        handlers = {name: mock.Mock(side_effect=AssertionError(name)) for name in mcp_server.TOOL_HANDLERS}
        with mock.patch.object(activation, "block_message", lambda *a, **k: "HOW-TO activate"), \
                mock.patch.dict(mcp_server.TOOL_HANDLERS, handlers):
            for name in handlers:
                got = self.call(name)
                self.assertIs(got["isError"], True, name)
                self.assertEqual(got["content"][0]["text"], "HOW-TO activate")


class TestCopiedFolder(TempCase):
    """The real entry points run from a copy of the code, which is what another PC would get."""

    def setUp(self):
        super().setUp()
        for f in RELAY.glob("*.py"):
            shutil.copy2(f, self.folder / f.name)
        shutil.copy2(RELAY / "config.json", self.folder / "config.json")
        (self.folder / "hooks").mkdir()
        shutil.copy2(RELAY / "hooks" / "route_hook.py", self.folder / "hooks" / "route_hook.py")
        self.data.mkdir()
        self.env = {**os.environ, "RELAY_NO_SMART": "1", "RELAY_NO_LEARNING": "1", "RELAY_DATA_DIR": str(self.data),
                    "PYTHONDONTWRITEBYTECODE": "1"}

    def hook(self):
        payload = {"prompt": "please explain in detail how a made up widget works and why it matters to the team",
                   "session_id": "test-activation", "hook_event_name": "UserPromptSubmit", "cwd": str(self.root)}
        p = subprocess.run([sys.executable, str(self.folder / "hooks" / "route_hook.py")], input=json.dumps(payload),
                           capture_output=True, text=True, encoding="utf-8", env=self.env, timeout=60,
                           creationflags=NO_WINDOW)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        return p.stdout

    def test_hook_is_silent_until_activated_and_never_blocks(self):
        self.assertIn("additionalContext", self.hook())          # no policy file: as today
        shutil.rmtree(self.data)
        self.data.mkdir()
        self.policy()
        self.assertEqual(self.hook(), "")
        self.assertEqual(list(self.data.iterdir()), [], "a locked hook writes nothing")
        (self.folder / activation.POLICY_NAME).write_text("{ broken", encoding="utf-8")
        self.assertEqual(self.hook(), "")
        self.policy()
        self.receipt()
        self.assertIn("additionalContext", self.hook())

    def test_hook_starts_the_check_without_waiting_then_goes_quiet_when_cancelled(self):
        with fakes.FakeService(self.key) as service:
            self.policy(url=service.url)
            self.record(checked_ago=2 * 3600)
            service.state, service.check_delay = "cancelled", 6
            self.assertIn("additionalContext", self.hook())
            # run() waits until the hook's output pipe closes: had the hook, or a child holding that pipe,
            # waited for the 6 second answer, the cancel would already be saved here
            self.assertNotIn("cancelled", self.saved())
            self.assertTrue(self.wait_for(lambda: "cancelled" in self.saved()), "the detached check never arrived")
            self.assertEqual(self.hook(), "")
            self.assertEqual(len(service.checks), 1)

    def test_hook_stays_silent_when_the_check_itself_is_missing(self):
        self.policy()
        (self.folder / "activation.py").unlink()
        self.assertEqual(self.hook(), "")

    def test_cli_ask_is_refused(self):
        self.policy()
        p = subprocess.run([sys.executable, str(self.folder / "relay.py"), "ask", "hello"], capture_output=True,
                           text=True, encoding="utf-8", env=self.env, timeout=60, creationflags=NO_WINDOW)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn(HOW, p.stderr)
        self.assertEqual(p.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
