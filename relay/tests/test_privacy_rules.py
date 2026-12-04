"""privacy.py: one positive and one near miss per rule, plus ordinary coding text that must stay clean.
Every value is made up. Key-shaped values are built from pieces so no file holds a real-looking key."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import privacy  # noqa: E402

BODY = "a1B2c3D4" * 4  # 32 made-up characters
DASH = "-" * 5


def dev(s: str) -> str:
    """ASCII digits -> Devanagari digits."""
    return "".join(chr(0x0966 + int(c)) if c.isdigit() else c for c in s)


def wide(s: str) -> str:
    """ASCII digits -> full-width digits."""
    return "".join(chr(0xFF10 + int(c)) if c.isdigit() else c for c in s)


# (kind, positive text, near miss that must find nothing at all)
CASES = [
    ("api_key", f"{DASH}BEGIN RSA PRIVATE KEY{DASH}\n{BODY}\n{DASH}END RSA PRIVATE KEY{DASH}",
     f"{DASH}BEGIN PUBLIC KEY{DASH}"),
    ("api_key", "sk" + "-" + BODY, "sk-learn is a library"),
    ("api_key", "sk" + "_live_" + BODY, "sk_live_mode = True"),
    ("api_key", "key " + "AI" + "za" + (BODY * 2)[:34] + "-", "AI" + "za" + BODY[:20]),
    ("api_key", "gsk" + "_" + BODY, "gsk_short"),
    ("api_key", "ghp" + "_" + BODY, "ghp_abc"),
    ("api_key", "github" + "_pat_" + BODY, "github_pat_example"),
    ("api_key", "hf" + "_" + BODY, "hf_model_name"),
    ("api_key", "nvapi" + "-" + BODY, "nvapi-docs"),
    ("api_key", "xox" + "b-" + "1234567890-abcdef", "xoxo hugs"),
    ("api_key", "AK" + "IA" + "ABCDEFGH12345678", "AK" + "IA" + "SHORT1"),
    ("api_key", "eyJ" + "hbGciOiJIUzI1" + ".eyJ" + "zdWIiOiIxMjM0" + ".sig_part", "eyJ" + "hbGciOiJIUzI1"),
    ("api_key", "Authorization: Bearer " + BODY, "Authorization: Bearer <token>"),
    ("api_key", "client_secret=" + BODY, "max_tokens = 4096 and token_count: 12"),
    ("api_key", "AWS_SECRET_ACCESS_KEY=" + BODY, "csrf_token = request.cookies.get('csrf')"),
    ("api_key", '{"api_key": "' + BODY + '"}', '{"api_key": "YOUR_KEY_HERE"}'),
    ("password", "postgres://admin:" + "S3cret" + "@db:5432/app", "postgres://user:${DB_PASS}@db/app"),
    ("password", "mongodb://u:" + "p9" + "@localhost:27017", "http://localhost:8080/api"),
    ("email", "write to ravi.k@example.com", "git clone git@github.com:me/repo"),
    ("upi", "pay ravi.k@okaxis", "pip install pkg@latest"),
    ("upi", "UPI id: ravi.k@acmebank", "UPI is fast"),
    ("password", "DB_PASSWORD=" + "Sup3r" + "S3cret!", "password_field = forms.CharField()"),
    ("password", '{"password": "' + "hunter" + '22"}', "password = getpass()"),
    ("password", "password is " + "tiger" + "99", "self.password = password"),
    ("otp", "OTP for login is 482913", "otp length is 6"),
    ("otp", "482913 is your OTP", "2024 is the year"),
    ("bank_account", "account number 501001234567", "account created on 2026-11-28"),
    ("bank_account", "a/c 5010 0123 4567", "account 1234 5678"),
    ("bank_account", "50100123456789 is my savings account", "1234 is my account id"),
    ("bank_account", "खाता संख्या 123456789012", "खाता खोलना है"),
    ("card", "4111 1111 1111 1111", "4111111111111112"),
    ("card", "8100000000000002", "8300000000000000"),
    ("card", "3056 930902 5904", "3056 930902 5905"),
    ("pan", "GSTIN 27ABCDE1234F1Z5", "GSTIN 27ABCDE1234F1X5"),
    ("pan", "ABCDE1234F", "ABCDE12345"),
    ("pan", "ABCDE 1234 F", "ABCD 1234 F"),
    ("pan", "my pan card no abcde1234f", "pan the camera 90 degrees"),
    ("ifsc", "SBIN0001234", "SBIN1001234"),
    ("ifsc", "ifsc code sbin0001234", "file0000123"),
    ("aadhaar", "2345 6789 0123", "1234 5678 9012"),
    ("aadhaar", "234567890123", "123456789012"),
    ("aadhaar", wide("2345 6789 0123"), wide("1234 5678 9012")),
    ("passport", "passport no J1234567", "passport photo size 35mm"),
    ("phone", "call 09876543210", "order ORD-9876543210"),
    ("phone", "Ravi,9876543210", "timestamp 1732780800"),
    ("phone", "tel.9876 543210", "pi is 3.9876543210"),
    ("phone", "987-654-3210", "version 1.2.3"),
    ("phone", dev("98765 43210"), dev("12345 67890")),
    ("phone", "+1 415 555 0132", "+5 points"),
    ("address", "Flat no 12B", "flat file format"),
    ("address", "MG Road, Bengaluru 560001", "road map for 2026"),
    ("address", "14 MG Road", "line 14 of the road test"),
    ("address", "Flat 402, Lotus Heights, Pune 411014", "sector 21, revenue fell 4 percent"),
    ("address", "Sector 21, Dwarka, New Delhi 110075", "flat 3 times faster"),
    ("health", "I've been diagnosed with PCOS", "the linter diagnosed a missing import"),
    ("health", "my mother has stage 3 breast cancer", "I have a diabetes dataset"),
    ("health", "I am HIV positive", "HIV research paper summary"),
    ("health", "I take metformin 500 mg", "I take notes in 500 words"),
    ("health", "my prescription ran out", "the prescription drug market"),
    ("health", "I'm on insulin", "taking notes on 5 topics"),
    ("health", "symptoms of diabetes", "symptoms of a memory leak"),
    ("health", "I started therapy", "gene therapy research"),
    ("money", "my salary is Rs 85,000", "salary calculator in python"),
    ("money", "my balance is 12,000", "load balance the servers"),
    ("money", "my home loan is 50 lakh", "loan amortisation formula"),
    ("money", "my CIBIL score is 780", "credit score model"),
    ("money", "my net worth is 2 crore", "net worth formula"),
    ("money", "salary: 50000", "salary_field"),
    ("money", "I earn 25 lakh a year", "I earn 5 points per level"),
    ("money", "my EMI is 32,000", "my rent is due tomorrow"),
    ("money", "my savings are 40 lakh", "my savings goal"),
    ("money", "I have a home loan of 50 lakh", "I have a loan calculator to build"),
]

CODING = [
    "def password_field(self):\n    return self.token_count + 1",
    "line 42: max_tokens = 4096, total_tokens = 128000",
    "2026-11-28T10:30:00Z request took 1532 ms",
    "order id ORD-20261128-7781 failed at line 1204",
    "self.password = password\npassword: str = None",
    "pwd = os.getcwd()\nPWD=/home/user/project",
    "hashed_password = bcrypt.hashpw(pw, salt)",
    "token = tokenizer.encode(text)",
    "commit a1b2c3d fixed issue #4521",
]


class Rules(unittest.TestCase):
    def test_positive_and_near_miss_per_rule(self):
        for kind, pos, near in CASES:
            with self.subTest(pos=pos):
                self.assertIn(kind, [f["kind"] for f in privacy.scan(pos)])
            with self.subTest(near=near):
                self.assertEqual(privacy.scan(near), [])

    def test_ordinary_coding_text_is_clean(self):
        for text in CODING:
            with self.subTest(text=text):
                self.assertEqual(privacy.scan(text), [])

    def test_sample_is_masked(self):
        key = "client_secret=" + BODY
        for f in privacy.scan(key):
            self.assertNotIn(BODY, f["sample"])

    def test_redact_keeps_length_alignment_with_unicode_digits(self):
        text = "call " + dev("98765 43210") + " today"
        self.assertEqual(privacy.redact(text), "call [hidden] today")


class LoadTerms(unittest.TestCase):
    def write(self, data: bytes) -> Path:
        tmp = tempfile.TemporaryDirectory(prefix="relay-privacy-")
        self.addCleanup(tmp.cleanup)
        p = Path(tmp.name) / "private_terms.txt"
        p.write_bytes(data)
        return p

    def test_bom_does_not_hide_the_first_term(self):
        p = self.write("Zorbulon\n# note\nQuixlee\n".encode("utf-8-sig"))
        self.assertEqual(privacy.load_terms(p), ["Zorbulon", "Quixlee"])

    def test_utf16_file_is_read(self):
        p = self.write("Zorbulon\r\nQuixlee\r\n".encode("utf-16"))
        self.assertEqual(privacy.load_terms(p), ["Zorbulon", "Quixlee"])

    def test_bad_byte_does_not_raise_or_lose_other_terms(self):
        p = self.write(b"Zorbulon\n\xff\xfdbad\nQuixlee\n")
        terms = privacy.load_terms(p)
        self.assertIn("Zorbulon", terms)
        self.assertIn("Quixlee", terms)

    def test_missing_file_is_empty(self):
        self.assertEqual(privacy.load_terms(Path(tempfile.gettempdir()) / "no-such-relay-terms.txt"), [])

    def test_a_file_that_cannot_be_read_makes_every_text_sensitive(self):
        # S1: locked by OneDrive or antivirus, or no access: fail closed, never "no terms"
        p = self.write(b"Zorbulon\n")
        for err in (PermissionError(13, "locked"), OSError(5, "I/O error")):
            with self.subTest(err=err), mock.patch("pathlib.Path.read_bytes", side_effect=err):
                terms = privacy.load_terms(p)
            self.assertTrue(privacy.is_sensitive("plain coding question", terms))
            self.assertEqual([f["kind"] for f in privacy.scan("plain coding question", terms)], ["private_term"])
            self.assertFalse(privacy.is_sensitive("", terms))
        self.assertTrue(privacy.is_sensitive("plain", privacy.load_terms(p.parent)))     # a folder: not readable

    def test_term_is_found(self):
        self.assertEqual([f["kind"] for f in privacy.scan("ask zorbulon", ["Zorbulon"])], ["private_term"])
        self.assertEqual(privacy.scan("ask zorbulons", ["Zorbulon"]), [])


class SlowTextTests(unittest.TestCase):
    """30 Nov: no pattern grows with the square of a long run of one character (a-, 1., a.a. took 1 to 2 s)."""

    def test_long_repeats_are_fast(self):
        import time
        for unit in ("a-", "1.", "a.a.", "a@", " ", "1", "नमस्ते ", "a:", "a-@"):
            text = (unit * 20000)[:20000]
            t0 = time.perf_counter()
            privacy.is_sensitive(text)
            self.assertLess(time.perf_counter() - t0, 0.5, repr(unit))

    def test_bounded_patterns_still_find_ordinary_values(self):
        self.assertTrue(privacy.is_sensitive("mail ravi.kumar@example.com now"))
        self.assertTrue(privacy.is_sensitive("pay ravi.k-1@okhdfcbank please"))
        self.assertTrue(privacy.is_sensitive("postgres+ssl://admin:hunter22@db"))
        self.assertTrue(privacy.is_sensitive("m" * 200 + "@big.com"))


if __name__ == "__main__":
    unittest.main()
