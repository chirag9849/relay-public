"""Tests for privacy.py. All personal data here is fake (example.com, made-up names).

Run:  python -m unittest tests.test_privacy -v   (from the relay folder)
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import privacy  # noqa: E402

POSITIVE = [
    # (text, expected kind)
    ("mail me at riya.sharma@example.com tomorrow", "email"),
    ("Contact: support+tag@mail.example.org", "email"),
    ("my id is a.b-c_d@sub.example.co.in ok", "email"),
    ("call me on +91 98765 43210", "phone"),
    ("my number is 9876543210", "phone"),
    ("phone: +91-9123456780", "phone"),
    ("reach 98765-43210 after 6", "phone"),
    ("whatsapp +1 415 555 0132 please", "phone"),
    ("office +44 20 7946 0958", "phone"),
    ("my aadhaar is 2345 6789 0123", "aadhaar"),
    ("aadhaar 234567890123", "aadhaar"),
    ("2345-6789-0123", "aadhaar"),
    ("PAN ABCDE1234F for tax", "pan"),
    ("his pan is QWERT9876Z", "pan"),
    ("card 4111 1111 1111 1111 expires 12/30", "card"),
    ("4111-1111-1111-1111", "card"),
    ("pay with 5500005555555559", "card"),
    ("amex 3782 822463 10005", "card"),
    ("ifsc SBIN0001234 branch", "ifsc"),
    ("transfer to HDFC0004321", "ifsc"),
    ("account number 123456789012", "bank_account"),
    ("a/c no. 00112233445", "bank_account"),
    ("my acct: 9988776655443", "bank_account"),
    ("bank account is 50100123456789", "bank_account"),
    ("pay riya@okicici now", "upi"),
    ("upi id: neha.k@ybl", "upi"),
    ("send to 9876543210@paytm", "upi"),
    ("my vpa arjun99@oksbi.", "upi"),
    ("my passport number is K1234567", "passport"),
    ("Passport: Z7654321 issued 2021", "passport"),
    ("sk-abcdefghijklmnopqrstuvwx1234", "api_key"),
    ("key sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWx", "api_key"),
    ("AIza" + "SyA1234567890abcdefghijklmnopqrstuv", "api_key"),
    ("gsk_abcdefghijklmnopqrstuv1234", "api_key"),
    ("AQ." + "Ab8RN6x_-" * 5 + "Zz12", "api_key"),                       # Google's new keys, about 53 characters
    ("use AQ." + "Ab8RN6x_-" * 5 + "Zz12.", "api_key"),
    ("gh" + "p_abcdefghijklmnopqrstuvwxyz0123456789", "api_key"),
    ("xo" + "xb-1234567890-abcdefghij", "api_key"),
    ("api key: " + "0123456789abcdef" * 2, "api_key"),
    ("export SECRET=" + "Ab3dEf6hIj9k" + "Lm2nOp5qRs8t", "api_key"),
    ("my password: hunter2", "password"),
    ("pwd = Tr0ub4dor&3", "password"),
    ("the password is blueFish77", "password"),
    ("otp 123456", "otp"),
    ("OTP is 482913", "otp"),
    ("verification code: 5821", "otp"),
    ("flat no 12, Green Park", "address"),
    ("house no. 45 near the temple", "address"),
    ("lives at Lake Road, Pune 411001", "address"),
    ("12 MG Road, Mumbai", "address"),
    ("I was diagnosed with type 2 diabetes", "health"),
    ("my mother was diagnosed with cancer", "health"),
    ("my prescription is for sertraline", "health"),
    ("I am taking 50 mg of it daily", "health"),
    ("my therapist said to rest", "health"),
    ("my mental health has been poor", "health"),
    ("my blood test results came back", "health"),
    ("symptoms of diabetes keep showing", "health"),
    ("my salary is 12 lakh", "money"),
    ("my salary is Rs 85,000 per month", "money"),
    ("my bank balance is 450000", "money"),
    ("my loan of Rs 5 lakh", "money"),
    ("my credit score is 780", "money"),
    ("my net worth is 2 crore", "money"),
    ("salary: 90000", "money"),
]

NEGATIVE = [
    "what is a DCF and how do I build one",
    "a Rs 500 laptop stand",
    "laptop under Rs 50,000 for coding",
    "released v3.14.2 on 2026-11-27",
    "version 1.2.3.4 of the lib",
    "pip install requests==2.31.0",
    "def add(a, b):\n    return a + b",
    "the meeting is on 27/11/2026 at 10:30",
    "timestamp 1732700000 seconds",
    "server on 127.0.0.1:8765",
    "C:\\Users\\someone\\Documents\\notes.txt",
    "id 123e4567-e89b-12d3-a456-426614174000",
    "1234567890123456 is just a counter",
    "the PAN card is required for KYC",
    "what is an IFSC code used for",
    "password manager comparison",
    "read the FAQ. Then ask on the AQ.forum or mail the team",
    "FAQ." + "averylongwordwithoutanyspaces" * 2,
    "password is required",
    "reset your password from settings",
    "the otp flow is slow",
    "explain how UPI works",
    "@dataclass class Point: x: int",
    "git clone git@github.com:foo/bar.git",
    "average salary of an analyst in India",
    "salary negotiation tips",
    "what is a good credit score",
    "net worth of Apple is large",
    "gene therapy stocks to watch",
    "mental health app market size",
    "health insurance premium rules",
    "the bug was diagnosed in the parser",
    "the sector had 120000 crore of loans",
    "order 400001 units shipped",
    "token = get_authentication_token_value",
    "max_new_tokens = 512",
    "an account of the events",
    "call 1 2 3 4 5 6 7 8 9 10 11 12 13 14",
    "what is the repo rate and inflation outlook",
    "rewrite my LinkedIn post about my internship",
    "I am applying for a summer role at a bank",
    "price 1,23,456.78 rupees",
]


class ScanPositive(unittest.TestCase):
    def test_positive_cases(self):
        for text, kind in POSITIVE:
            with self.subTest(text=text):
                kinds = [f["kind"] for f in privacy.scan(text)]
                self.assertIn(kind, kinds, kinds)
                self.assertTrue(privacy.is_sensitive(text))

    def test_positive_count(self):
        self.assertGreaterEqual(len(POSITIVE), 40)


class ScanNegative(unittest.TestCase):
    def test_negative_cases(self):
        for text in NEGATIVE:
            with self.subTest(text=text):
                self.assertEqual(privacy.scan(text), [])
                self.assertFalse(privacy.is_sensitive(text))

    def test_negative_count(self):
        self.assertGreaterEqual(len(NEGATIVE), 30)

    def test_empty(self):
        self.assertEqual(privacy.scan(""), [])
        self.assertEqual(privacy.scan(None), [])


class Samples(unittest.TestCase):
    def test_sample_is_masked(self):
        cases = {
            "riya.sharma@example.com": "email",
            "4111 1111 1111 1111": "card",
            "ABCDE1234F": "pan",
            "sk-abcdefghijklmnopqrstuvwx1234": "api_key",
            "hunter2": "password",
        }
        for value, kind in cases.items():
            text = "password: " + value if kind == "password" else "x " + value + " y"
            found = [x for x in privacy.scan(text) if x["kind"] == kind]
            self.assertTrue(found, kind)
            self.assertNotIn(value, found[0]["sample"])
            self.assertIn("***", found[0]["sample"])

    def test_email_sample_shape(self):
        self.assertEqual(privacy.scan("write to someone@gmail.com")[0]["sample"], "s***@g***")

    def test_finding_has_only_kind_and_sample(self):
        for f in privacy.scan("mail a@example.com"):
            self.assertEqual(set(f), {"kind", "sample"})


class Redact(unittest.TestCase):
    def test_redact_email(self):
        self.assertEqual(privacy.redact("mail riya@example.com now"), "mail [hidden] now")

    def test_redact_multiple(self):
        out = privacy.redact("PAN ABCDE1234F and otp 123456 and a@example.com")
        self.assertNotIn("ABCDE1234F", out)
        self.assertNotIn("123456", out)
        self.assertNotIn("a@example.com", out)
        self.assertEqual(out.count("[hidden]"), 3)

    def test_redact_clean_text_unchanged(self):
        t = "what is a DCF"
        self.assertEqual(privacy.redact(t), t)

    def test_redact_password_value(self):
        self.assertNotIn("hunter2", privacy.redact("password: hunter2 ok"))

    def test_redact_idempotent(self):
        once = privacy.redact("mail riya@example.com")
        self.assertEqual(privacy.redact(once), once)


class ExtraTerms(unittest.TestCase):
    def test_term_whole_word_case_insensitive(self):
        found = privacy.scan("Ask priya nair about it", extra_terms=["Priya Nair"])
        self.assertEqual([x["kind"] for x in found], ["private_term"])

    def test_term_not_inside_word(self):
        self.assertEqual(privacy.scan("Pennsylvania city", extra_terms=["Penn"]), [])

    def test_term_redacted(self):
        self.assertEqual(privacy.redact("meet Sandeep at noon", extra_terms=["sandeep"]),
                         "meet [hidden] at noon")

    def test_is_sensitive_with_term(self):
        self.assertFalse(privacy.is_sensitive("meet Sandeep"))
        self.assertTrue(privacy.is_sensitive("meet Sandeep", extra_terms=["Sandeep"]))

    def test_blank_terms_ignored(self):
        self.assertEqual(privacy.scan("hello there", extra_terms=["", "  "]), [])


class LoadTerms(unittest.TestCase):
    def test_load_terms(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "private_terms.txt"
            p.write_text("# names\nPriya Nair\n\n  Koregaon Park  \n# end\n", encoding="utf-8")
            self.assertEqual(privacy.load_terms(p), ["Priya Nair", "Koregaon Park"])

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(privacy.load_terms(Path(d) / "nope.txt"), [])


if __name__ == "__main__":
    unittest.main()
