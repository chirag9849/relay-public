"""Kind code_piece (5 Dec 2026): the size floor, the spec-longer-than-code refusal, the cheap check (no code is run),
one retry on the same model then the next provider, the record row, the wide note, the pack defaults. Fake providers
only (a fake caller: no network), a temp data folder per test (the Base of test_offload.py)."""
from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (str(ROOT), str(ROOT / "hooks")):
    if p not in sys.path:
        sys.path.insert(0, p)

import offload  # noqa: E402
from tests.test_offload import Base, make_cfg, no_sensitive  # noqa: E402

SPEC = ("Write `def parse_rows(rows, strict=False)` that turns a list of 'name,qty' strings into dicts with keys name "
        "and qty, and `class RowError` raised for a bad row when strict is true. Plain Python, standard library only; "
        "skip blank lines and trim spaces.")
GOOD = ("class RowError(ValueError):\n    pass\n\n\ndef parse_rows(rows, strict=False):\n    out = []\n"
        + "".join(f"    # step {i}\n" for i in range(70)) + "    return out\n")
BAD_SYNTAX = GOOD.replace("def parse_rows(rows, strict=False):", "def parse_rows(rows, strict=False)")
NO_NAME = GOOD.replace("class RowError(ValueError):\n    pass\n", "class OtherError(ValueError):\n    pass\n")


def fenced(code, lang="python"):
    return f"```{lang}\n{code}```"


class FakeCaller:
    """Answers per provider name, in order (the last one repeats); records every call."""

    def __init__(self, answers):
        self.answers = {k: list(v) for k, v in answers.items()}
        self.calls = []

    def __call__(self, prov, model, key, messages, max_tokens, timeout, url=None):
        self.calls.append((prov["name"], model["id"], messages))
        q = self.answers.get(prov["name"]) or [""]
        item = q.pop(0) if len(q) > 1 else q[0]
        text, finish = item if isinstance(item, tuple) else (item, "stop")
        return {"text": text, "finish": finish, "in_tokens": 300, "out_tokens": 1200, "headers": {}}


def piece(code_spec=SPEC, language="python", expected=80, names=None):
    return {"language": language, "spec": code_spec, "expected_lines": expected,
            "names": offload.spec_signatures(code_spec) if names is None else names}


class CodeBase(Base):
    def setUp(self):
        super().setUp()
        owner = mock.patch("offload_plan.owners_copy", return_value=True)
        owner.start()
        self.addCleanup(owner.stop)

    def code_cfg(self, **over):
        over.setdefault("code_piece", True)
        over.setdefault("privacy", "loose")
        return make_cfg(self.srv.base, **over)

    def run_piece(self, caller, cfg=None, **over):
        args = {"kind": "code_piece", "spec": SPEC, "language": "python", "expected_lines": 80}
        args.update(over)
        off = offload.Offloader(cfg or self.code_cfg(), usage=self.usage, key_lookup=self.lookup,
                                sensitive_check=no_sensitive, store=self.store, caller=caller)
        return off.run(args), off

    def rows(self):
        with closing(sqlite3.connect(self.dir / "offload.db")) as con:
            return con.execute("SELECT status, kind, provider, lines, checks, verdict, in_tokens, out_tokens "
                               "FROM offload ORDER BY id").fetchall()


# --------------------------------------------------------------------------- the size floor and the spec length

class TestRefusals(CodeBase):
    def test_size_floor(self):
        fake = FakeCaller({"pa": [fenced(GOOD)]})
        res, _ = self.run_piece(fake, expected_lines=30)
        self.assertFalse(res["offloaded"])
        self.assertIn(offload.CODE_TOO_SMALL, res["reason"])
        self.assertNotIn("\n", res["reason"])
        self.assertEqual(fake.calls, [])
        self.assertEqual(self.rows()[0][:2], ("refused", "code_piece"))

    def test_floor_from_config(self):
        res, _ = self.run_piece(FakeCaller({}), cfg=self.code_cfg(code_min_lines=100), expected_lines=80)
        self.assertIn(offload.CODE_TOO_SMALL, res["reason"])

    def test_spec_longer_than_half_the_code(self):
        fake = FakeCaller({"pa": [fenced(GOOD)]})
        res, _ = self.run_piece(fake, spec=SPEC + " Detail." * 300, expected_lines=60)
        self.assertFalse(res["offloaded"])
        self.assertIn(offload.CODE_SPEC_TOO_LONG, res["reason"])
        self.assertNotIn("\n", res["reason"])
        self.assertEqual(fake.calls, [])

    def test_both_reasons_in_one_line(self):
        res, _ = self.run_piece(FakeCaller({}), spec=SPEC + " Detail." * 300, expected_lines=10)
        self.assertIn(offload.CODE_TOO_SMALL, res["reason"])
        self.assertIn(offload.CODE_SPEC_TOO_LONG, res["reason"])
        self.assertNotIn("\n", res["reason"])

    def test_bad_inputs(self):
        for over, word in (({"language": "cobol"}, "language"), ({"spec": ""}, "spec"),
                           ({"expected_lines": "many"}, "expected_lines")):
            res, _ = self.run_piece(FakeCaller({}), **over)
            self.assertFalse(res["offloaded"])
            self.assertIn(word, res["reason"])

    def test_off_by_default_and_in_packs(self):
        fake = FakeCaller({"pa": [fenced(GOOD)]})
        res, _ = self.run_piece(fake, cfg=self.code_cfg(code_piece=False))
        self.assertFalse(res["offloaded"])
        self.assertIn("off", res["reason"])
        self.assertIs(offload.DEFAULTS["code_piece"], False)
        with mock.patch("offload_plan.owners_copy", return_value=False):      # a friend or public copy
            res, _ = self.run_piece(fake)
            self.assertFalse(res["offloaded"])
            self.assertFalse(offload.code_piece_on(offload.settings(self.code_cfg())))
            self.assertNotIn("spec", offload.tool_spec(self.code_cfg())["inputSchema"]["properties"])
        self.assertEqual(fake.calls, [])

    def test_stop_rule_applies(self):
        for _ in range(5):
            oid = self.store.add(status="done", kind="code_piece", provider="pa", model="a-strong", answer_tokens=900,
                                 task_tokens=100, claude_model="opus", cap_tokens=2400)
            self.store.set_verdict(oid, "rejected", 0.0)
        fake = FakeCaller({"pa": [fenced(GOOD)]})
        res, _ = self.run_piece(fake)
        self.assertFalse(res["offloaded"])
        self.assertIn("keep failing", res["reason"])
        self.assertEqual(fake.calls, [])


# --------------------------------------------------------------------------- the cheap check

class TestCheck(CodeBase):
    def check(self, answer, finish="stop", **kw):
        return offload.code_check(answer, piece(**kw), finish)

    def test_good(self):
        ok, passed, failed, skipped, code, lines = self.check(fenced(GOOD))
        self.assertTrue(ok, failed)
        self.assertIn("parses and compiles as Python", passed)
        self.assertEqual(code.strip(), GOOD.strip())
        self.assertEqual(lines, len(GOOD.strip("\n").splitlines()))
        self.assertEqual(skipped, [])

    def test_names_read_from_backticks_only(self):
        names = offload.spec_signatures(SPEC)
        self.assertEqual({n for n, _, _ in names}, {"parse_rows", "RowError"})
        self.assertEqual(dict((n, p) for n, p, _ in names)["parse_rows"], ("rows", "strict"))
        self.assertEqual(offload.spec_signatures("a function that returns the class of a row"), [])

    def test_bad_syntax(self):
        ok, _, failed, _, _, _ = self.check(fenced(BAD_SYNTAX))
        self.assertFalse(ok)
        self.assertTrue(any("does not parse as Python" in f for f in failed))

    def test_missing_name_and_parameter(self):
        ok, _, failed, _, _, _ = self.check(fenced(NO_NAME))
        self.assertFalse(ok)
        self.assertIn("`RowError` is missing", failed)
        ok, _, failed, _, _, _ = self.check(fenced(GOOD.replace("rows, strict=False", "rows")))
        self.assertIn("`parse_rows` lacks parameter(s) strict", failed)

    def test_forbidden_calls(self):
        for line, label in (("import subprocess", "subprocess"), ("os.system('x')", "os.system"),
                            ("eval('1')", "eval"), ("exec('1')", "exec"), ("import urllib.request", "network call"),
                            ("shutil.rmtree('x')", "file delete"), ("import winreg", "registry write")):
            ok, _, failed, _, _, _ = self.check(fenced(line + "\n" + GOOD))
            self.assertFalse(ok, line)
            self.assertTrue(any(label in f for f in failed), (line, failed))
        ok, _, failed, _, _, _ = self.check(fenced("import subprocess\n" + GOOD),
                                            code_spec=SPEC + " It may use subprocess.")
        self.assertTrue(ok, failed)                       # the spec named it

    def test_cut_off(self):
        ok, _, failed, _, _, _ = self.check(fenced(GOOD), finish="length")
        self.assertFalse(ok)
        self.assertIn("the code was cut off at max_tokens", failed)
        ok, _, failed, _, _, _ = self.check("```python\n" + GOOD)        # the fence never closed
        self.assertFalse(ok)
        self.assertTrue(any("never closed" in f for f in failed))

    def test_too_short_or_long(self):
        ok, _, failed, _, _, _ = self.check(fenced(GOOD), expected=300)
        self.assertFalse(ok)
        self.assertTrue(any("expected about 300" in f for f in failed))
        ok, _, failed, _, _, _ = self.check(fenced(GOOD), expected=20)
        self.assertFalse(ok)
        self.assertTrue(any("expected about 20" in f for f in failed))

    def test_javascript_without_node_says_so_and_checks_braces(self):
        js_spec = "Write `function parseRows(rows, strict)` returning an array of objects; standard JavaScript only."
        js = "function parseRows(rows, strict) {\n  const out = [];\n" + "".join(
            f"  // step {i}\n" for i in range(60)) + "  return out;\n}\n"
        with mock.patch("shutil.which", return_value=None):
            ok, _, failed, skipped, _, _ = self.check(fenced(js, "js"), language="javascript", code_spec=js_spec)
            self.assertTrue(ok, failed)
            self.assertIn("syntax not checked: node was not found on this PC", skipped)
            ok, _, failed, _, _, _ = self.check(fenced(js.rstrip().rstrip("}"), "js"), language="javascript",
                                                code_spec=js_spec)
            self.assertFalse(ok)
            self.assertTrue(any("never closed" in f for f in failed))

    def test_powershell_off_windows_is_skipped(self):
        with mock.patch.object(offload.os, "name", "posix"):
            state, msg = offload.syntax_check("Get-Date", "powershell")
        self.assertEqual(state, "skipped")
        self.assertIn("only on Windows", msg)

    def test_python_check_runs_nothing(self):
        with mock.patch("subprocess.run") as run:
            self.check(fenced(GOOD))
            self.assertFalse(run.called)


# --------------------------------------------------------------------------- retry, fall-through, record

class TestChain(CodeBase):
    def test_retry_on_same_model_then_passes(self):
        fake = FakeCaller({"pa": [fenced(BAD_SYNTAX), fenced(GOOD)]})
        res, _ = self.run_piece(fake)
        self.assertTrue(res["offloaded"], res)
        self.assertEqual([(p, m) for p, m, _ in fake.calls], [("pa", "a-strong"), ("pa", "a-strong")])
        retry = fake.calls[1][2]
        self.assertEqual([m["role"] for m in retry], ["system", "user"])       # gated again, no earlier answer
        self.assertIn(fake.calls[0][2][1]["content"], retry[-1]["content"])
        self.assertNotIn("# step 3", retry[-1]["content"])                    # the earlier answer is not sent back
        self.assertIn("does not parse as Python", retry[-1]["content"])
        self.assertTrue(res["retried"])
        self.assertIn("passed after one retry", res["checks_passed"])
        self.assertEqual(fake.calls[0][2][0]["content"], offload.CODE_SYSTEM)

    def test_falls_through_to_next_provider(self):
        fake = FakeCaller({"pa": [fenced(NO_NAME)], "pb": [fenced(GOOD)]})
        res, _ = self.run_piece(fake)
        self.assertTrue(res["offloaded"], res)
        self.assertEqual(res["provider"], "pb")
        self.assertEqual([p for p, _, _ in fake.calls], ["pa", "pa", "pb"])
        self.assertTrue(any("again after the retry" in a for a in res["attempts"]))

    def test_one_provider_with_two_models_tries_the_second_model(self):
        """28 Dec 2026, rule 250: with one provider a failed check must not end the chain."""
        cfg = self.code_cfg()
        one = next(p for p in cfg["offload"]["providers"] if p["name"] == "pa")
        cfg["offload"]["providers"] = [{**one, "models": [one["models"][0], {**one["models"][0], "id": "a-second"}]}]
        fake = FakeCaller({"pa": [fenced(NO_NAME), fenced(NO_NAME), fenced(GOOD)]})
        res, _ = self.run_piece(fake, cfg)
        self.assertTrue(res["offloaded"], res)
        self.assertEqual([m for _, m, _ in fake.calls], ["a-strong", "a-strong", "a-second"])

    def test_hands_back_after_two_providers(self):
        fake = FakeCaller({"pa": [fenced(NO_NAME)], "pb": [fenced(NO_NAME)], "pc": [fenced(GOOD)]})
        res, _ = self.run_piece(fake)
        self.assertFalse(res["offloaded"])
        self.assertIn("failed the cheap check", res["reason"])
        self.assertEqual([p for p, _, _ in fake.calls], ["pa", "pa", "pb", "pb"])
        text = offload.format_result(res)
        self.assertIn("Do it yourself", text)
        self.assertIn("`RowError` is missing", text)

    def test_record_row_and_verdict(self):
        fake = FakeCaller({"pa": [fenced(GOOD)]})
        res, off = self.run_piece(fake)
        self.assertTrue(res["offloaded"], res)
        status, kind, prov, lines, checks, verdict, tin, tout = self.rows()[-1]
        self.assertEqual((status, kind, prov, lines, verdict, tin, tout),
                         ("done", "code_piece", "pa", res["lines"], None, 300, 1200))
        self.assertTrue(checks.startswith("passed "))
        self.assertNotIn("parse_rows", json.dumps(self.rows()))           # counts only, no code or spec text
        self.assertEqual(off.record_verdict(res["offload_id"], "fixed"), "fixed")
        self.assertEqual(self.rows()[-1][5], "fixed")

    def test_answer_to_claude(self):
        res, _ = self.run_piece(FakeCaller({"pa": [fenced(GOOD)]}))
        text = offload.format_result(res)
        self.assertIn(offload.CODE_RUN_TESTS, text)
        self.assertIn("def parse_rows(rows, strict=False):", text)
        self.assertIn("parses and compiles as Python", text)

    def test_tool_takes_spec_without_task(self):
        fake = FakeCaller({"pa": [fenced(GOOD)]})
        factory = lambda: offload.Offloader(self.code_cfg(), usage=self.usage, key_lookup=self.lookup,  # noqa: E731
                                            sensitive_check=no_sensitive, store=self.store, caller=fake)
        text, is_error = offload.tool_offload({"kind": "code_piece", "spec": SPEC, "language": "python",
                                               "expected_lines": 80}, factory)
        self.assertFalse(is_error)
        self.assertIn(offload.CODE_RUN_TESTS, text)
        spec = offload.tool_spec(self.code_cfg())
        self.assertIn("code_piece", spec["inputSchema"]["properties"]["kind"]["enum"])
        self.assertIn("expected_lines", spec["inputSchema"]["properties"])

    def test_gate_reads_the_spec(self):
        fake = FakeCaller({"pa": [fenced(GOOD)]})
        res, _ = self.run_piece(fake, spec=SPEC + " Use the password: hunter2pass as the default.")
        self.assertFalse(res["offloaded"])
        self.assertEqual(fake.calls, [])


# --------------------------------------------------------------------------- the wide note

class TestNote(CodeBase):
    def test_note_length_and_wording(self):
        self.assertLessEqual(len(offload.NOTE_WIDE_CODE.split()), 70)
        self.assertIn("Do not offload small tasks (a regex, a short function, a one-line answer); do them yourself or "
                      "use a Haiku helper.", offload.NOTE_WIDE_CODE)
        self.assertIn("60 lines or more", offload.NOTE_WIDE_CODE)
        self.assertIn("`files`", offload.NOTE_WIDE_CODE)
        self.assertNotIn("files", offload.NOTE_WIDE_CODE_STRICT)
        self.assertIn("Do not offload small tasks", offload.NOTE_WIDE_CODE_STRICT)
        self.assertLessEqual(len(offload.NOTE_WIDE_CODE_STRICT.split()), 70)

    def test_new_note_only_while_code_piece_is_on(self):
        msg = "Please go through the long server log in this folder and tell me what failed last night."
        for on, want in ((False, offload.NOTE_WIDE), (True, offload.NOTE_WIDE_CODE)):
            cfg = self.code_cfg(code_piece=on, reach="wide")
            self.assertEqual(offload.hint(msg, cfg, self.lookup, no_sensitive), want)
        self.assertNotIn("60 lines", offload.NOTE_WIDE)
