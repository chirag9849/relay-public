"""Round 2 fixes from the release hunt (3 Dec 2026): the offload gate's non-Indian forms, its speed on long
repeated text, answer handling, a deeply nested config.local.json and the route hook's slow pattern.
All values are made up. Key-shaped strings are built at run time so secret scanners do not flag this file."""
import base64
import pathlib
import re
import tempfile
import time
import unittest

import config_file
import offload
import offload_gate
import router_v5_wire


def block(body, lead="Reformat this:"):
    return lead + "\n```\n" + body + "\n```"


def _tok(*parts):
    return "".join(parts)


class GateForms(unittest.TestCase):
    def refused(self, task):
        ok, why = offload.gate(task, "", None, 10 ** 6)
        self.assertFalse(ok, "passed the gate: " + task[:80])

    def passed(self, task):
        ok, why = offload.gate(task, "", None, 10 ** 6)
        self.assertTrue(ok, f"refused: {task[:80]} ({why})")

    def test_money_in_other_currencies(self):
        for t in ("invoice total $4,250.00", "USD 4250", "EUR 12.50", "4250 dollars", "£300",
                  "amount due: 4250.00", "two thousand dollars", "€ 99"):
            with self.subTest(t):
                self.refused(block(t))

    def test_health_statements_without_a_pronoun(self):
        for t in ("diagnosed with type 2 diabetes", "blood pressure 150/95, prescribed lisinopril",
                  "suffers from depression, therapy on Tuesdays", "MRI shows a tumour in the left lobe",
                  "tested positive last week"):
            with self.subTest(t):
                self.refused(block(t))

    def test_iban_and_seed_phrase(self):
        self.refused(block("IBAN GB82WEST12345698765432"))
        self.refused(block("GB82 WEST 1234 5698 7654 32"))
        self.refused(block("abandon ability able about above absent absorb abstract absurd abuse access accident"))

    def test_bare_tokens_whatever_the_instruction_says(self):
        toks = ("q8Zr2LmN4xV7bT1cK9dW3eF6gH0jY5uS3pL7",
                _tok("do", "p_v1_", "0123456789abcdef" * 4),
                _tok("S", "G.", "a1B2c3D4e5F6g7H8i9J0kL", ".", "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8S9T0uVw"))
        for lead in ("Reformat this:", "Convert this to YAML:", "Convert to JSON:", "Decode this:", "Encode to base64:"):
            for tok in toks:
                with self.subTest(lead + " " + tok[:10]):
                    self.refused(block(tok, lead))

    def test_encoded_secrets_in_json(self):
        self.refused(block(base64.b64encode(b'{"password": "hunter2", "user": "admin"}').decode(), "Convert this:"))
        self.refused(block('"auth": "' + base64.b64encode(b"user:password").decode() + '"', "Convert this to YAML:"))

    def test_ordinary_tasks_still_pass(self):
        for t in (block("SGVsbG8gd29ybGQgdGhpcyBpcyBhIHRlc3QgMTIz", "Decode this base64:"),
                  block("48656c6c6f20776f726c64203132333435", "Decode this hex:"),
                  block("The meeting is due on 12.05", "Translate to French:"),
                  block("Total rows: 1500", "Reformat this:"),
                  block("s/(foo)/bar$1/g", "Explain this sed command:"),
                  block("apple, banana, cherry", "Sort these words:")):
            with self.subTest(t[:40]):
                self.passed(t)


class GateSpeed(unittest.TestCase):
    """A long repeated text was quadratic in the email, UPI, money and handle patterns (16k chars took 7 s)."""

    def test_long_repeated_text_is_linear(self):
        for body in ("1 " * 8000, "a a " * 4000, "a." * 8000, "1-" * 8000):
            t0 = time.process_time()
            offload.gate(block(body), "", None, 10 ** 6)
            self.assertLess(time.process_time() - t0, 3.0, body[:4])

    def test_stricter_gate_patterns_are_linear(self):
        t0 = time.process_time()
        offload_gate.public_problem("a." * 20000)
        self.assertLess(time.process_time() - t0, 3.0)


class AnswerHandling(unittest.TestCase):
    def test_python_check_survives_a_hostile_answer(self):
        ok, passed, failed = offload.run_checks("-" * 100000 + "1", {"python": True})
        self.assertFalse(ok)
        self.assertTrue(any("compile" in f for f in failed))

    def test_json_check_survives_deep_nesting(self):
        ok, passed, failed = offload.run_checks("[" * 200000, {"json": True})
        self.assertFalse(ok)

    def test_answer_handed_to_claude_is_capped(self):
        res = {"offloaded": True, "offload_id": 1, "provider": "p", "model": "m", "ms": 1, "tokens": {},
               "result": "lorem ipsum " * 20000}
        out = offload.format_result(res)
        self.assertLess(len(out), offload.RESULT_MAX_CHARS + 2000)
        self.assertIn("Relay cut the answer here", out)

    def test_normal_answer_is_untouched(self):
        res = {"offloaded": True, "offload_id": 1, "provider": "p", "model": "m", "ms": 1, "tokens": {},
               "result": "short answer"}
        out = offload.format_result(res)
        self.assertIn("short answer", out)
        self.assertNotIn("Relay cut", out)


class ConfigLocalDeep(unittest.TestCase):
    def test_deeply_nested_local_file_is_a_broken_file(self):
        d = pathlib.Path(tempfile.mkdtemp())
        (d / "config.json").write_text('{"judge": {"a": 1}}')
        (d / "config.local.json").write_text("[" * 200000)
        # a broken local file: the plan, never his key (config_file.load)
        self.assertEqual(config_file.load(d, strict=False), {"judge": {"a": 1}, "smart_router": {"plan": True}})
        with self.assertRaises(ValueError):
            config_file.load(d, strict=True)


class NamedModelPattern(unittest.TestCase):
    OLD = re.compile(
        r"(?:^|[.!?;\n])\s*(?:(?:please|pls|plz|ok(?:ay)?|and|also|but|just|now|then|so|bro|this time|can you|"
        r"could you)\b[\s,]+)*(?:use|switch to|go with|stick with|stay on)\s+(?:claude\s+)?"
        r"(haiku|sonnet|opus)\b(?:\s*\d+(?:\.\d+)*)?(?=\s*(?:$|[.!?,:;)\-]|(?:for|on) (?:this|it|that|now|the rest|"
        r"these|all)\b|this\b|here\b|please\b|pls\b|only\b|instead\b))", re.I)

    def test_same_answers_as_before(self):
        import random
        pieces = ["use opus", " use sonnet.", "\n", "\n\n", " ", ".", " ok ", "please ", "switch to haiku", "x",
                  "\t", "; ", "stay on claude opus 4 now", "!\n  use haiku", "and "]
        rnd = random.Random(7)
        for _ in range(5000):
            t = "".join(rnd.choice(pieces) for _ in range(rnd.randint(1, 8)))
            self.assertEqual(self.OLD.findall(t)[-1:], router_v5_wire._NAMED_RE.findall(t)[-1:], repr(t))

    def test_many_blank_lines_are_fast(self):
        t0 = time.process_time()
        router_v5_wire._NAMED_RE.findall("mode" + "\n" * 20000 + "x")
        self.assertLess(time.process_time() - t0, 1.0)



class NoKeyShapedLiterals(unittest.TestCase):
    """Made-up keys in the tests are built at run time, so secret scanners pass without an ignore list."""

    def test_test_files_hold_no_key_shaped_text(self):
        shapes = re.compile(r"gh" r"p_[A-Za-z0-9]{30,}|xo" r"xb-\d{6,}|AI" r"za[\w\-]{30,}")
        here = pathlib.Path(__file__).resolve().parent
        for name in ("test_privacy.py", "test_server_v4.py", "test_round2_fixes.py"):
            with self.subTest(name):
                self.assertIsNone(shapes.search((here / name).read_text(encoding="utf-8")))



@unittest.skipUnless(__import__("shutil").which("node"), "needs node")
class ExtensionProfileCheck(unittest.TestCase):
    """The profile check reads the second account address only when the first has no match, and stops once a match
    was sent. Runs content.js's own function with fake calls."""

    def run_check(self, answers, rounds):
        import json as _json
        import subprocess
        ext = pathlib.Path(__file__).resolve().parent.parent / "ext"
        src = (ext / "content.js").read_text(encoding="utf-8")
        m = re.search(r"  var PROFILE_GAP = .*?\n  async function profileCheck\(\) \{.*?\n  \}\n", src, re.S)
        js = ("var T = null, reads = [], sends = []; var L = require(%s);\n"
              "var ANSW = %s;\n"
              "async function send(kind, body) { if (kind === 'get') return {ok: true, data: {text: 'RELAY TEXT'}};"
              " sends.push(body.state); return {ok: true}; }\n"
              "async function getJson(u) { reads.push(u); return ANSW[u] || null; }\n"
              "%s\n(async function () { for (var i = 0; i < %d; i++) { profileAt = 0; await profileCheck(); }"
              " console.log(JSON.stringify({reads: reads, sends: sends})); })();\n") % (
            _json.dumps(str(ext / "logic.js")), _json.dumps(answers), m.group(0), rounds)
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return _json.loads(out.stdout)

    def test_a_match_in_the_first_address_stops_there(self):
        r = self.run_check({"/api/account_profile": {"p": "Model advice (Relay) RELAY TEXT"}}, 3)
        self.assertEqual(r["reads"], ["/api/account_profile"])
        self.assertEqual(r["sends"], ["match"])

    def test_no_match_reads_both_and_keeps_checking(self):
        r = self.run_check({"/api/account": {"p": "Model advice (Relay) older text"}}, 2)
        self.assertEqual(r["reads"], ["/api/account_profile", "/api/account"] * 2)
        self.assertEqual(r["sends"], ["old"])


if __name__ == "__main__":
    unittest.main()
