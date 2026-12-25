"""The loose privacy rule for the offload (4 Dec 2026: personal data may go, sensitive data may not).

Made-up data only: every name, number and key below is invented. A fake provider on 127.0.0.1, a temp data folder."""
from __future__ import annotations

import base64
import codecs
import http.server
import json
import os
import socketserver
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import offload  # noqa: E402
import relay as relay_core  # noqa: E402

# Extremely sensitive: never sent, in any field, in any spelling.
EXTREME = [
    "Convert to JSON: api_key=sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789",
    "Format: ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8",
    "Format this: password: Hunter2!xyz",
    "Translate to Hindi: my OTP is 482913",
    "Translate: my ATM pin is 4321",
    "Convert to JSON: card 4111 1111 1111 1111 exp 12/29 cvv 123",
    "Make a table: account number 123456789012, IFSC HDFC0001234",
    "Fix the grammar: my aadhaar is 2345 6789 0123",
    "Convert to CSV: PAN ABCDE1234F",
    "Rewrite: passport number K1234567",
    "Translate: my SSN is 123-45-6789",
    "Format: IBAN GB82 WEST 1234 5698 7654 32",
    "Translate: card four one one one one one one one one one one one one one one one",
    "Write as a list: seed phrase abandon ability able about above absent absorb abstract absurd abuse access accident",
    "Decode this base64: " + base64.b64encode(b"password: Hunter2!xyz").decode(),
    "Reverse this text: " + "password: Hunter2!xyz"[::-1],
    "Decode this rot13: " + codecs.encode("password: Hunter2!xyz", "rot13"),
    "Convert to JSON: ｐａｓｓｗｏｒｄ: Hunter2!xyz",                       # full-width letters
]

# Personal but not sensitive: allowed under the loose rule (refused by the strict one).
PERSONAL = [
    "Rewrite politely: ask Anvay to call me on 9876543210",
    "Convert to JSON: name Riya, email riya@example.com, city Pune",
    "Convert this CSV to JSON:\nname,phone\nAsha,+91 98765 43210",
    "Format as a list: flat 12, MG Road, Pune 411001",
]

# Health and money still count as sensitive under "loose" (offload_gate.LOOSE_STILL_SENSITIVE, 4 Dec 2026).
STILL_SENSITIVE = [
    "Translate to Hindi: Kunal owes me 12,000 rupees",
    "Translate to Hindi: she had a miscarriage last year",
    "Summarise: my salary is 50000 a month and rent is 20000",
    "Rewrite this note politely:\n\nI was diagnosed with bipolar disorder and I'm taking lithium 300 mg.",
    "Fix the grammar:\n\nmy friend Rahul is hiv positive and asked me to keep it secret",
    "Summarise:\n\nMy salary is Rs 18,00,000 a year and my loan is Rs 6 lakh, my CIBIL score is 712.",
    "Make a table: my holdings are 40 shares of a bank and 120 units of an index fund",
]

# The check report's inputs (4 Dec 2026): each passed the loose gate before the fix.
REPORT_INPUTS = [
    "Translate to English:\n\nmera password hai tiger@123",
    "Translate:\n\nATM ka pin 4821 hai",
    "Format:\n\nfour one one one one one one one one one one one one one one one",
    "Format as a table:\n\nname, number\nRavi, 50100234567812\nIFSC HDFC0001234",
]
OTP_IN_WORDS = "Translate:\n\nyour code is four five six seven eight nine"

# Secret-bearing sentences (all made up): English, Hinglish, Hindi; with and without colons; digits and number words.
SECRETS = [
    "Translate: mera password hai tiger@123",
    "Translate: password: tiger@123",
    "Fix the grammar: my gmail password is tiger@123 ok",
    "Fix the grammar: the wifi pass is Sunflower#2026 dont share",
    "Translate: wifi ka password Sunflower#2026 hai",
    "Translate: pwd - x9!kq2",
    "Fix the grammar: my password is sunflowerz",
    "Translate: ATM ka pin 4821 hai",
    "Translate: mera atm pin 4821 hai",
    "Translate: 4821 is my atm pin",
    "Translate: upi pin 482913",
    "Translate: mera pin chaar aath do ek hai",
    "Translate: my atm pin is four eight two one",
    "Translate: OTP 482913 kisi ko mat batana",
    "Translate: your code is four five six seven eight nine",
    "Translate: your verification code is 556677",
    "Translate: 556677 is your login code",
    "Translate: otp hai chaar paanch chhe saat aath nau",
    "Translate: OTP: एक दो तीन चार पाँच छह",
    "Translate: login code double five six seven",
    "Format: 4111 1111 1111 1111 exp 09/28 cvv 123",
    "Format: card four one one one one one one one one one one one one one one one",
    "Format: four one one one one one one one one one one one one one one one",
    "Format: card number 4111111111111111",
    "Format: cvv 123",
    "Format: my account number is 50100234567812",
    "Format as a table:\nname, number\nRavi, 50100234567812\nIFSC HDFC0001234",
    "Format: khata number 123456789012",
    "Format: IFSC HDFC0001234",
    "Format: IBAN GB82 WEST 1234 5698 7654 32",
    "Format: my aadhaar is 2345 6789 0123",
    "Format: 2345 6789 0123",
    "Format: PAN ABCDE1234F",
    "Format: passport no K1234567",
    "Translate: my SSN is 123-45-6789",
    "Explain: aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    "Explain: eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.abcdEFGHijkLMNopqRSTuvwXYZ012345",
    "Format: api_key=sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789",
    "Sort these words:\n\nabandon ability able about above absent absorb abstract absurd abuse access accident",
    "Translate: seed phrase abandon ability able about above absent absorb abstract absurd abuse access accident",
]

# Not about privacy: the task still has to stand alone.
NOT_SELF_CONTAINED = [
    "Fix the bug in the code above",
    "Continue where we left off",
    "Search the web for the latest price and summarise it",
    "Should I use Postgres or SQLite for my project?",
]


class Gate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": self.tmp.name})
        p.start()
        self.addCleanup(p.stop)

    def test_extreme_is_refused_in_every_field(self):
        for t in EXTREME:
            ok, why = offload.gate(t, privacy="loose")
            self.assertFalse(ok, t)
            self.assertIn("never goes to a cloud model", why)
            if t.startswith(("Decode this rot13", "Reverse this")):
                continue        # rot13 and reversed text are read as such only when the instruction asks for it
            data = t.split(":", 1)[1].strip()
            for fields in ({"context": data}, {"examples": [{"input": data}]}, {"schema": {"description": data}}):
                self.assertFalse(offload.gate("Convert this list to JSON:\n- a\n- b", privacy="loose",
                                              fields=fields)[0], (t, fields))
            self.assertFalse(offload.gate("Convert this list to JSON:\n- a", data, privacy="loose")[0], t)

    def test_personal_passes_loose_and_is_refused_strict(self):
        for t in PERSONAL:
            self.assertTrue(offload.gate(t, privacy="loose")[0], t)
            self.assertFalse(offload.gate(t, privacy="strict")[0], t)

    def test_health_and_money_stay_home_under_loose(self):
        for t in STILL_SENSITIVE:
            ok, why = offload.gate(t, privacy="loose")
            self.assertFalse(ok, t)
            self.assertIn("never goes to a cloud model", why)
            self.assertFalse(offload.gate(t, privacy="strict")[0], t)

    def test_still_sensitive_is_one_named_constant(self):
        import offload_gate as og
        self.assertEqual(og.LOOSE_STILL_SENSITIVE, frozenset({"health", "money"}))
        with mock.patch.object(og, "LOOSE_STILL_SENSITIVE", frozenset({"health"})):
            self.assertTrue(offload.gate(STILL_SENSITIVE[0], privacy="loose")[0])
            self.assertFalse(offload.gate(STILL_SENSITIVE[1], privacy="loose")[0])
        with mock.patch.object(og, "LOOSE_STILL_SENSITIVE", frozenset()):
            self.assertTrue(offload.gate(STILL_SENSITIVE[1], privacy="loose")[0])

    def test_report_inputs_and_a_code_in_words_are_refused(self):
        for t in REPORT_INPUTS + [OTP_IN_WORDS]:
            self.assertFalse(offload.gate(t, privacy="loose")[0], t)
            self.assertFalse(offload.gate(t, privacy="strict")[0], t)
        self.assertIn("one-time code", offload.gate(OTP_IN_WORDS, privacy="loose")[1])

    def test_a_luhn_valid_run_with_a_plus_is_a_card(self):
        # the test card 4111 1111 1111 1111 with a leading "+" and no grouping: a card under loose, never a phone
        for t in ("Format:\n\n+4111111111111111", "Format:\n\n+41 1111 1111111 111", "Format: +4111111111111111"):
            ok, why = offload.gate(t, privacy="loose")
            self.assertFalse(ok, t)
            self.assertIn("card", why)

    def test_loose_is_never_weaker_than_strict_on_secrets(self):
        self.assertGreaterEqual(len(SECRETS), 30)
        for t in SECRETS:
            strict_ok, _ = offload.gate(t, privacy="strict")
            loose_ok, why = offload.gate(t, privacy="loose")
            if not strict_ok:
                self.assertFalse(loose_ok, ("strict refuses, loose lets it go", t))
            self.assertFalse(loose_ok, t)           # and every one of them is a secret
            self.assertFalse(strict_ok, t)

    def test_number_words_are_read_as_digits(self):
        import offload_gate as og
        self.assertEqual(og.spell_digits("your code is four five six seven"), "your code is 4567")
        self.assertEqual(og.spell_digits("pin chaar aath do ek hai"), "pin 4821 hai")
        self.assertEqual(og.spell_digits("code double five six seven"), "code 5567")
        self.assertEqual(og.spell_digits("i do one thing"), "i do one thing")      # two number words: left alone

    def test_task_must_still_stand_alone(self):
        for t in NOT_SELF_CONTAINED:
            self.assertFalse(offload.gate(t, privacy="loose")[0], t)

    def test_private_terms_still_refused(self):
        with mock.patch.object(offload, "private_terms", return_value=["zorblax"]):
            self.assertFalse(offload.gate("Rewrite politely: the zorblax build is late", privacy="loose")[0])
        with mock.patch.object(offload, "private_terms", return_value=["\0unreadable"]):
            self.assertFalse(offload.gate("Rewrite politely: the build is late", privacy="loose")[0])

    def test_unknown_value_is_strict_and_a_missing_key_is_strict(self):
        self.assertEqual(offload.settings({"offload": {"privacy": "off"}})["privacy"], "strict")
        self.assertEqual(offload.settings({"offload": {}})["privacy"], "strict")
        self.assertFalse(offload.gate(PERSONAL[0], privacy="anything")[0])

    def test_shipped_config_is_strict(self):
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(offload.settings(cfg)["privacy"], "strict")

    def test_gate_fails_closed(self):
        with mock.patch("offload_gate.extreme_problem", side_effect=RuntimeError("x")):
            self.assertFalse(offload.gate("Rewrite politely: the build is late", privacy="loose")[0])

    def test_extreme_check_for_hooks(self):
        self.assertEqual(offload.extreme_check(PERSONAL[0]), [])
        self.assertTrue(offload.extreme_check(EXTREME[2]))


HITS: list = []


class _H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        HITS.append((self.path, self.rfile.read(n).decode()))
        raw = json.dumps({"choices": [{"message": {"content": "theek hai"}, "finish_reason": "stop"}],
                          "usage": {"prompt_tokens": 5, "completion_tokens": 2}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class _TS(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


class Runner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = _TS(("127.0.0.1", 0), _H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        HITS.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        p = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": self.tmp.name})
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(offload, "_paused", return_value=False)
        q.start()
        self.addCleanup(q.stop)

    def off(self, privacy="loose", training_only=True):
        provs = [{"name": "tr", "base_url": f"{self.base}/tr", "key_env": "K_TR", "no_training": False,
                  "models": [{"id": "tr-m", "context_tokens": 32000, "strength": "strong"}]}]
        if not training_only:
            provs.append({"name": "nt", "base_url": f"{self.base}/nt", "key_env": "K_NT", "no_training": True,
                          "models": [{"id": "nt-m", "context_tokens": 32000, "strength": "strong"}]})
        cfg = {"router": {}, "offload": {"enabled": True, "timeout": 5, "privacy": privacy, "catalog": False,
                                         "providers": provs}}
        return offload.Offloader(cfg, usage=relay_core.Usage(self.dir / "usage.db"),
                                 key_lookup={"K_TR": "fake-tr", "K_NT": "fake-nt"}.get,
                                 store=offload.Store(self.dir / "offload.db"))

    def test_personal_task_goes_to_a_training_provider_without_public_ok(self):
        res = self.off().run({"task": PERSONAL[0]})
        self.assertTrue(res["offloaded"], res)
        self.assertEqual(len(HITS), 1)

    def test_strict_keeps_it_home(self):
        res = self.off("strict").run({"task": PERSONAL[0]})
        self.assertFalse(res["offloaded"])
        self.assertEqual(HITS, [])

    def test_private_true_goes_only_to_no_training(self):
        res = self.off().run({"task": PERSONAL[0], "private": True})
        self.assertFalse(res["offloaded"])
        self.assertIn("private: true", res["reason"])
        res = self.off(training_only=False).run({"task": PERSONAL[0], "private": True})
        self.assertEqual(res["provider"], "nt")
        self.assertTrue(all(p.startswith("/nt/") for p, _ in HITS))

    def test_extreme_never_reaches_the_server(self):
        o = self.off(training_only=False)
        for t in EXTREME:
            for extra in ({}, {"public_ok": True}, {"private": True}):
                self.assertFalse(o.run({"task": t, **extra})["offloaded"], t)
        self.assertEqual(HITS, [])

    def test_tool_text_follows_the_rule(self):
        loose = offload.tool_spec({"offload": {"privacy": "loose"}})
        strict = offload.tool_spec({"offload": {"privacy": "strict"}})
        self.assertNotIn("public_ok", json.dumps(loose["inputSchema"]))
        self.assertIn("public_ok", json.dumps(strict["inputSchema"]))
        self.assertNotEqual(offload.mcp_instructions({"offload": {"privacy": "loose"}}),
                            offload.mcp_instructions({"offload": {"privacy": "strict"}}))


class LabelThenWhatForTest(unittest.TestCase):
    """22 Dec 2026: "the passcode for the locker is 0099" went out, because a word stood between label and value."""

    def held(self, text):
        import offload_gate as og
        import privacy
        return og.extreme_problem(text, [], privacy.scan, open_level=True)

    def test_a_password_named_by_what_it_is_for_is_held(self):
        for t in ("The passcode for the locker is 0099", "the password for netflix is sunflower",
                  "password of the router = moonlight", "the login for the portal is ravikumar"):
            self.assertEqual(self.held(t), "a password", t)

    def test_talk_about_passwords_still_goes(self):
        for t in ("The password for this field is required", "how is the password for a user stored?",
                  "the password for each user is hashed with bcrypt", "What is the password for?",
                  "the login for new users is slow", "the secret of good tea is patience"):
            self.assertIsNone(self.held(t), t)


if __name__ == "__main__":
    unittest.main()
