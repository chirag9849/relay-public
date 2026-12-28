"""Free answer (rule 237): the eligibility rule, the answerer with a fake caller, the /free_answer endpoint and the
/route field, the savings block, and the switch forced off in packs and the public copy. Made-up text only; no
network, no real provider (tests/__init__.py removes every *_API_KEY and points RELAY_DATA_DIR at a temp folder).
Run from relay/:  python -m unittest tests.test_free_answer -v
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("RELAY_NO_SMART", "1")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import free_answer  # noqa: E402
import relay as relay_core  # noqa: E402
from tests.test_offload import make_cfg  # noqa: E402
from tests.test_server_v3 import EXT_ORIGIN  # noqa: E402
from tests.test_server_v4 import V4Case  # noqa: E402

EXT = ROOT / "ext"

# (draft, first message?, expected kind or refusal code), all at the loose level (his own copy)
CASES = [
    ("Rewrite this more politely: send me the report by tomorrow or we will have a problem", True, "rewrite"),
    ("Make this sound more professional: hey guys the meeting moved to 4, come on time", True, "rewrite"),
    ("Fix the grammar in this sentence: me and him goes to the market every days", True, "rewrite"),
    ("Shorten this to two lines: our team has been working on the new onboarding flow for weeks and we finally "
     "shipped it to all users on Monday", True, "rewrite"),
    ("Summarise this in three bullets:\nThe committee met on Tuesday. It agreed to move the deadline to March. "
     "It asked each lead to send a plan.", True, "summary"),
    ("Give me a summary of the following: the library opens at nine, closes at six, and is shut on public "
     "holidays for cleaning.", True, "summary"),
    ("Translate to Hindi: good morning, how are you today", True, "translate"),
    ("Translate this into French: the train leaves at noon from platform two", True, "translate"),
    ("How do you say thank you very much in Japanese", True, "translate"),
    ("What does amortisation mean?", True, "define"),
    ("Define opportunity cost in one line", True, "define"),
    ("What is the full form of EBITDA", True, "define"),
    ("what is EBITDA?", True, "define"),
    ("What is GST?", True, "define"),
    ("Explain what a P/E ratio is", True, "explain"),
    ("Explain the difference between TCP and UDP", True, "explain"),
    ("Write a short email to my professor asking for a two day extension on the assignment", True, "email"),
    ("Draft a quick message to the team saying the call is moved to Friday", True, "email"),
    ("Convert this list into a markdown table: apples 3, pears 5, plums 2", True, "format"),
    ("Turn these notes into bullet points: buy milk, call the bank, book tickets, pay rent", True, "format"),
    ("What does amortisation mean?", False, "define"),
    ("Translate to Hindi: good morning, how are you today", False, "translate"),
    ("Rewrite this more politely: send me the report by tomorrow or we will have a problem", False, "rewrite"),
    ("whats up", True, "too_short"),
    ("what is the capital of australia", True, "facts"),
    ("what is the time", True, "facts"),
    ("Write a python function that reverses a linked list", True, "code"),
    ("Give me ten names for a coffee shop", True, "brainstorm"),
    ("Take a mock interview for an investment banking role", True, "not_simple"),
    ("Rewrite this nicely: my password is hunter22abc and the pin is 4821", True, "private"),
    ("Make this polite: my card number is 4111 1111 1111 1111 please charge it", True, "private"),
    ("What is the latest news on the Indian stock market today", True, "needs_web"),
    ("Should I join Goldman or McKinsey after my MBA", True, "judgement"),
    ("Write a cover letter for the Goldman Sachs analyst role", True, "high_stakes"),
    ("I have chest pain and my left arm is numb, what should I do", True, "high_stakes"),
    ("Explain what I did wrong in the code above", False, "follow_up"),
    ("rewrite it again but shorter", False, "follow_up"),
    ("Rewrite the above more politely: hello there friend of mine", False, "follow_up"),
    ("what does it mean", False, "follow_up"),
    ("Fix the error in C:\\Users\\someone\\app\\main.py where it crashes", True, "follow_up"),
    ("Convert this into a table", True, "no_text"),
    ("Summarise this article for me", True, "no_text"),
    ("Write a 2000 word essay on climate change and its effects on agriculture", True, "long_writing"),
    ("Explain step by step how to value a company with a DCF, including the terminal value and the discount rate "
     "choice and sensitivity", True, "reasoning"),
]


class EligibilityTest(unittest.TestCase):
    def test_cases_at_the_loose_level(self):
        self.assertGreaterEqual(len(CASES), 40)
        for text, first, want in CASES:
            kind, code = free_answer.classify(text, "", first, privacy="loose")
            with self.subTest(text=text[:50], first=first):
                self.assertEqual(kind or code, want)

    def test_strict_level_holds_names_and_people(self):
        for text in ("Make this sound more professional: hey guys the meeting moved to 4, come on time",
                     "Write a short email to my professor asking for a two day extension on the assignment"):
            kind, code = free_answer.classify(text, "", True, privacy="strict")
            self.assertIsNone(kind)
            self.assertIn(code, ("private", "personal"))
        self.assertEqual(free_answer.classify("Translate to Hindi: good morning, how are you today", "", True,
                                              privacy="strict"), ("translate", ""))

    def test_files_size_surface_and_pasted_text(self):
        pasted = "The board met on Monday and agreed to raise prices by five percent from April."
        self.assertEqual(free_answer.classify("Summarise this", pasted, True, attachments=1, privacy="loose"),
                         ("summary", ""))
        self.assertEqual(free_answer.classify("Summarise this file", "", True, attachments=1, privacy="loose"),
                         (None, "attachments"))
        self.assertEqual(free_answer.classify("Summarise this: one two three four five", "", True, files=1,
                                              privacy="loose"), (None, "attachments"))
        self.assertEqual(free_answer.classify("Rewrite this more politely: send me the report now please", "", True,
                                              surface="code", privacy="loose"), (None, "code_surface"))
        self.assertEqual(free_answer.classify("Rewrite this more politely: " + "word " * 3000, "", True,
                                              privacy="loose"), (None, "too_long"))
        self.assertEqual(free_answer.classify("", "", True), (None, "empty"))

    def test_every_code_has_a_sentence(self):
        for _t, _f, want in CASES:
            if want not in free_answer.KINDS:
                self.assertIn(want, free_answer.REASONS)
        for kind in free_answer.KINDS:
            self.assertIn(kind, free_answer.ELIGIBLE_TEXT)
        for text in list(free_answer.REASONS.values()) + list(free_answer.ELIGIBLE_TEXT.values()):
            self.assertNotIn("\u2014", text)

    def test_privacy_level_is_strict_off_his_copy(self):
        cfg = {"offload": {"privacy": "loose"}}
        with mock.patch("offload_plan.owners_copy", return_value=False):
            self.assertEqual(free_answer.privacy_level(cfg), "strict")
        with mock.patch("offload_plan.owners_copy", return_value=True):
            self.assertEqual(free_answer.privacy_level(cfg), "loose")
            self.assertEqual(free_answer.privacy_level({"offload": {"privacy": "strict"}}), "strict")


def fa_cfg(enabled=True, **free):
    cfg = make_cfg("http://127.0.0.1:9")
    cfg["offload"]["privacy"] = "loose"
    cfg["free_answer"] = {"enabled": enabled, **free}
    cfg["api_budget"] = {"inr_per_usd": 88}
    return cfg


class FakeCaller:
    """Stands in for offload.call. Records which provider and model were asked; never touches the network."""

    def __init__(self, text="Here is the tidy version.", fail=()):
        self.calls, self.text, self.fail = [], text, set(fail)

    def __call__(self, prov, model, key, messages, max_tokens, timeout, url=None):
        self.calls.append({"prov": prov["name"], "model": model["id"], "roles": [m["role"] for m in messages],
                           "system": messages[0]["content"] if messages[0]["role"] == "system" else ""})
        if prov["name"] in self.fail:
            raise relay_core.ProviderError("offline", prov["name"], "down")
        text = self.text(messages) if callable(self.text) else self.text
        return {"text": text, "finish": "stop", "in_tokens": 40, "out_tokens": 12}


def _switch_follows_config(case):
    """The switch is the config's, as on his own copy. On any other copy (the public one included) only a free-key
    opt-in turns it on (free_models.allowed); these tests are about the answering itself, so they set it directly."""
    p = mock.patch.object(free_answer, "_allowed", lambda config_on: config_on)
    p.start()
    case.addCleanup(p.stop)


class AnswererCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        _switch_follows_config(self)
        self.cfg = fa_cfg()
        self.caller = FakeCaller()
        self.now = [1_800_000_000.0]
        self.fa = self.make()

    def make(self, keys=True, level="loose"):
        return free_answer.Answerer(lambda: self.cfg, self.d, key_lookup=(lambda env: "k-" + env) if keys else
                                    (lambda env: None), usage=relay_core.Usage(self.d / "usage.db"),
                                    caller=self.caller, clock=lambda: self.now[0], owners_privacy=level)


class AnswererTest(AnswererCase):
    DRAFT = "Rewrite this more politely: send me the report by tomorrow or we will have a problem"

    def test_answers_from_a_free_provider_and_counts_without_text(self):
        got = self.fa.answer({"text": self.DRAFT, "first": True})
        self.assertTrue(got["ok"], got)
        self.assertEqual((got["kind"], got["provider"]), ("rewrite", "Provider A"))
        self.assertEqual(self.caller.calls[0]["system"], free_answer.SYSTEM)
        self.assertGreater(got["claude_inr"], 0)
        raw = (self.d / free_answer.DB_NAME).read_bytes()
        self.assertNotIn(b"politely", raw)
        self.assertNotIn(b"tidy version", raw)
        s = self.fa.store.summary()
        self.assertEqual((s["asked"], s["answered"]), (1, 1))

    def test_a_held_message_never_reaches_a_provider(self):
        got = self.fa.answer({"text": "Rewrite this nicely: my password is hunter22abc and the pin is 4821",
                              "first": True})
        self.assertEqual((got["ok"], got["code"]), (False, "private"))
        self.assertEqual(self.caller.calls, [])
        self.assertEqual(self.fa.store.summary()["refused"], 1)

    def test_strict_uses_no_training_providers_only(self):
        fa = self.make(level="strict")
        got = fa.answer({"text": "Translate to Hindi: good morning, how are you today", "first": True})
        self.assertTrue(got["ok"], got)
        self.assertEqual({c["prov"] for c in self.caller.calls}, {"pa"})

    def test_paid_providers_are_never_asked(self):
        for p in self.cfg["offload"]["providers"]:
            p["paid"] = True
        got = self.fa.answer({"text": self.DRAFT, "first": True})
        self.assertFalse(got["ok"])
        self.assertEqual(self.caller.calls, [])

    def test_falls_over_to_the_next_free_model(self):
        self.caller.fail = {"pa"}
        got = self.fa.answer({"text": self.DRAFT, "first": True})
        self.assertTrue(got["ok"], got)
        self.assertNotEqual(got["provider"], "Provider A")

    def test_too_much_for_the_free_minute_limit_says_so_and_asks_no_one(self):
        for p in self.cfg["offload"]["providers"]:
            for m in p["models"]:
                m["tokens_per_minute"] = 100
        self.assertEqual(self.fa.answer({"text": self.DRAFT, "first": True})["code"], "too_long")
        self.assertEqual(self.caller.calls, [])

    def test_all_failed_and_no_key(self):
        self.caller.fail = {"pa", "pb", "pc"}
        self.assertEqual(self.fa.answer({"text": self.DRAFT, "first": True})["code"], "all_failed")
        fa = self.make(keys=False)
        self.assertEqual(fa.answer({"text": self.DRAFT, "first": True})["code"], "no_key")

    def test_switch_off(self):
        self.cfg["free_answer"]["enabled"] = False
        self.assertEqual(self.fa.answer({"text": self.DRAFT, "first": True})["code"], "off")
        self.assertIsNone(self.fa.offer({"first": True}, self.DRAFT, "", {"rec": "sonnet"}))

    def test_verdicts_and_a_failing_kind_stops_being_offered(self):
        for _ in range(5):
            aid = self.fa.answer({"text": self.DRAFT, "first": True})["id"]
            self.assertEqual(self.fa.verdict(aid, "not_good"), {"ok": True})
        self.assertEqual(self.fa.verdict("1", "copied"), {"ok": False})
        self.assertEqual(self.fa.verdict(1, "great"), {"ok": False})
        self.assertEqual(self.fa.verdict(10_000, "copied"), {"ok": False})
        got = self.fa.answer({"text": self.DRAFT, "first": True})
        self.assertEqual(got["code"], "kind_failing")
        self.assertEqual(self.fa.store.summary()["not_good"], 5)

    def test_offer_prices_the_pick_and_counts_each_draft_once(self):
        plan = {"rec": "opus", "grid": [{"model": "opus", "effort": "high", "cost_inr": 4.2, "rec": True}]}
        a = self.fa.offer({"first": True}, self.DRAFT, "", plan)
        self.assertEqual((a["eligible"], a["kind"], a["claude_inr"]), (True, "rewrite", 4.2))
        self.fa.offer({"first": True}, self.DRAFT, "", plan)
        self.assertEqual(self.fa.store.summary()["offered"], 1)
        got = self.fa.answer({"text": self.DRAFT, "first": True})
        self.assertEqual((got["claude_inr"], got["pick"]), (4.2, "opus"))
        no = self.fa.offer({"first": True}, "Write a python function that reverses a linked list", "", plan)
        self.assertEqual((no["eligible"], no["code"]), (False, "code"))
        self.assertNotIn("claude_inr", no)
        self.assertIsNone(self.fa.offer({"first": True}, self.DRAFT, "", {"rec": "opus", "paused": True}))

    def test_savings_block(self):
        self.assertIsNone(free_answer.savings(self.d / "missing.db"))
        self.fa.offer({"first": True}, self.DRAFT, "", {"rec": "sonnet", "grid": [
            {"model": "sonnet", "effort": "medium", "cost_inr": 1.5, "rec": True}]})
        aid = self.fa.answer({"text": self.DRAFT, "first": True})["id"]
        self.fa.verdict(aid, "copied")
        block = free_answer.savings(self.d / free_answer.DB_NAME)
        self.assertEqual((block["offered"], block["answered"], block["copied"]), (1, 1, 1))
        self.assertAlmostEqual(block["saved_inr"], 1.5)
        self.assertTrue(block["days"])
        import daily_savings
        with mock.patch("budget.data_dir", return_value=self.d):
            self.assertEqual(daily_savings.free_answer_savings()["copied"], 1)


class EndpointTest(V4Case):
    DRAFT = "Rewrite this more politely: send me the report by tomorrow or we will have a problem"

    def setUp(self):
        super().setUp()
        _switch_follows_config(self)
        self.cfg = fa_cfg()
        p = mock.patch.object(self.httpd, "_v3_config", lambda: self.cfg)
        p.start()
        self.addCleanup(p.stop)
        self.caller = FakeCaller()
        d = Path(self.tmp.name)
        self.httpd.free_answer = free_answer.Answerer(lambda: self.cfg, d, key_lookup=lambda env: "k-" + env,
                                                      usage=relay_core.Usage(d / "usage.db"), caller=self.caller,
                                                      clock=lambda: self.now[0], owners_privacy="loose")

    def test_route_carries_the_offer_and_none_when_off(self):
        status, _, body = self.post_json("/route", {"text": self.DRAFT, "first": True, "current": "opus"},
                                         origin=EXT_ORIGIN)
        self.assertEqual(status, 200)
        self.assertEqual((body["free_answer"]["eligible"], body["free_answer"]["kind"]), (True, "rewrite"))
        self.cfg["free_answer"]["enabled"] = False
        status, _, body = self.post_json("/route", {"text": self.DRAFT + " today", "first": True, "current": "opus"},
                                         origin=EXT_ORIGIN)
        self.assertEqual(status, 200)
        self.assertNotIn("free_answer", body)

    def test_answer_from_the_extension_and_the_desk_helper(self):
        status, _, body = self.post_json("/free_answer", {"op": "answer", "text": self.DRAFT, "first": True},
                                         origin=EXT_ORIGIN)
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        status, _, body = self.post_json("/free_answer", {"op": "verdict", "id": body["id"], "verdict": "copied"},
                                         headers={"X-Relay-Client": "deskhelper"})
        self.assertEqual((status, body), (200, {"ok": True}))

    def test_the_code_tab_mod_is_a_known_caller(self):
        # rule 237 (13 Dec 2026): the Code tab mod names itself code-tab; mod/relay-router/hooks/free.tsx sends it
        mod = (Path(__file__).resolve().parents[1] / "mod" / "relay-router" / "hooks" / "free.tsx").read_text(encoding="utf-8")
        self.assertIn("const CLIENT = 'code-tab'", mod)
        import server
        self.assertIn("code-tab", server.MEMORY_CLIENTS)
        status, _, body = self.post_json("/free_answer", {"op": "verdict", "id": 1, "verdict": "not_good"},
                                         headers={"X-Relay-Client": "code-tab"})
        self.assertNotEqual(status, 403, body)

    def test_other_callers_are_refused_and_nothing_is_asked(self):
        for kw in ({}, {"headers": {"X-Relay-Client": "someone-else"}},
                   {"headers": {"X-Relay-Client": "extension", "Sec-Fetch-Site": "cross-site"}}):
            status, _, _ = self.post_json("/free_answer", {"op": "answer", "text": self.DRAFT, "first": True}, **kw)
            self.assertEqual(status, 403, kw)
        status, _, _ = self.post_json("/free_answer", {"op": "answer", "text": self.DRAFT},
                                      origin="https://evil.example")
        self.assertEqual(status, 403)
        self.assertEqual(self.caller.calls, [])

    def test_refused_while_paused(self):
        status, _, _ = self.post_json("/api/pause", {"minutes": 15})
        self.assertEqual(status, 200)
        status, _, _ = self.post_json("/free_answer", {"op": "answer", "text": self.DRAFT, "first": True},
                                      origin=EXT_ORIGIN)
        self.assertEqual(status, 403)
        self.assertEqual(self.caller.calls, [])

    def test_privacy_refusal_and_bad_requests(self):
        status, _, body = self.post_json("/free_answer", {"op": "answer", "first": True,
                                                          "text": "Make this polite: my card number is 4111 1111 1111 "
                                                                  "1111 please charge it"}, origin=EXT_ORIGIN)
        self.assertEqual((status, body["ok"], body["code"]), (200, False, "private"))
        self.assertEqual(self.caller.calls, [])
        for bad in ({"op": "send", "text": "x"}, {"op": "answer", "text": 5}, ["answer"]):
            status, _, _ = self.post_json("/free_answer", bad, origin=EXT_ORIGIN)
            self.assertEqual(status, 400, bad)


class PackAndPublicTest(unittest.TestCase):
    def test_his_config_has_it_on(self):
        if not (ROOT.parent / ".publicreplace").exists():
            self.skipTest("the public copy carries it switched off")
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertIs(cfg["free_answer"]["enabled"], True)

    def test_packs_force_it_off(self):
        pack = ROOT.parent / "relay-pack"
        if not (pack / "build_pack.py").exists():
            self.skipTest("build_pack.py is private (not in the public copy)")
        sys.path.insert(0, str(pack))
        try:
            import build_pack
        finally:
            sys.path.remove(str(pack))
        src = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        for public in (False, True):
            cfg, _ = build_pack.make_config(src, dt.date(2026, 12, 13), public=public)
            self.assertIs(cfg["free_answer"]["enabled"], False)
        self.assertIn('"free_answer.py"', (pack / "build_pack.py").read_text(encoding="utf-8"))

    def test_public_copy_rule_turns_it_off(self):
        rules = ROOT.parent / ".publicreplace"
        if not rules.exists():
            self.skipTest(".publicreplace is private")
        line = next(ln for ln in rules.read_text(encoding="utf-8").splitlines()
                    if ln.startswith("[relay/config.json]") and "max_chars\": 12000" in ln)
        pattern, repl = line.split("] re:", 1)[1].split(" => ", 1)
        text = (ROOT / "config.json").read_text(encoding="utf-8")
        out, n = re.subn(pattern, repl, text)
        self.assertEqual(n, 1)
        self.assertIs(json.loads(out)["free_answer"]["enabled"], False)
        check = next(ln[3:] for ln in (ROOT.parent / ".publiccheck").read_text(encoding="utf-8").splitlines()
                     if ln.startswith("re:") and "max_chars" in ln)
        self.assertTrue(re.search(check, text))
        self.assertFalse(re.search(check, out))


def _has_node() -> bool:
    try:
        return subprocess.run(["node", "--version"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@unittest.skipUnless(_has_node(), "needs node")
class LogicTest(unittest.TestCase):
    def node(self, expr):
        js = f"const L=require({json.dumps(str(EXT / 'logic.js'))});console.log(JSON.stringify({expr}))"
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_normalize_free(self):
        plan = "{rec:'sonnet',options:{sonnet:{conf:0.9,effort:'medium'}},free_answer:%s}"
        f = self.node("L.normalizePlan(" + plan % "{eligible:true,kind:'rewrite',reason:'A free model can rewrite "
                      "this.',claude_inr:1.234}" + ",'opus').freeAnswer")
        self.assertEqual((f["eligible"], f["kind"]), (True, "rewrite"))
        self.assertIsNone(self.node("L.normalizePlan(" + plan % "null" + ",'opus').freeAnswer"))
        self.assertIsNone(self.node("L.normalizePlan(" + plan % "'junk'" + ",'opus').freeAnswer"))
        bad = self.node("L.normalizePlan(" + plan % "{eligible:true,kind:'hack'}" + ",'opus').freeAnswer")
        self.assertFalse(bad and bad.get("eligible"))

    def test_free_line_and_reply(self):
        on = self.node("L.freeLine(L.normalizeFree({eligible:true,kind:'rewrite',"
                       "reason:'A free model can rewrite this.',claude_inr:1.5}))")
        self.assertTrue(on["on"])
        self.assertEqual(on["label"], "Free answer")
        self.assertIn("1.5", on["cost"])
        off = self.node("L.freeLine({eligible:false,code:'code',reason:'Code questions stay with Claude.'})")
        self.assertFalse(off["on"])
        self.assertIn("Code questions", off["title"])
        ok = self.node("L.freeReply({ok:true,data:{ok:true,answer:'Done.',provider:'Groq',id:3,ms:400}})")
        self.assertEqual((ok["ok"], ok["text"], ok["id"], ok["by"]), (True, "Done.", 3, "Groq"))
        no = self.node("L.freeReply({ok:true,data:{ok:false,code:'private',reason:'It holds private details.'}})")
        self.assertEqual((no["ok"], no["text"]), (False, "It holds private details."))
        self.assertFalse(self.node("L.freeReply({ok:false,status:403})")["ok"])
        self.assertFalse(self.node("L.freeReply(null)")["ok"])


class ExtensionStaticTest(unittest.TestCase):
    def test_free_answer_wiring_and_no_box_writes(self):
        content = (EXT / "content.js").read_text(encoding="utf-8")
        bg = (EXT / "background.js").read_text(encoding="utf-8")
        self.assertIn("'free_answer'", content)
        self.assertIn("msg.type === 'free_answer'", bg)
        self.assertIn("'/free_answer'", bg)
        start = content.index("function openFree(")
        part = content[start:content.index("function freeAnchor(")]
        for bad in ("innerHTML", "execCommand", ".submit(", "keydown", "insertText", "dispatchEvent"):
            self.assertNotIn(bad, part)
        self.assertIn("textContent = got.text", part)
        self.assertFalse((EXT / "__pycache__").exists())


if __name__ == "__main__":
    unittest.main()
