"""The free brain (rule 238): one decision for every surface, its counts and summary, the hook note, the Free answer
button with the brain on, the /free_brain endpoint and the /route record, and the switch forced off in packs and the
public copy. Made-up text only; fake providers, a temp data folder, no network, no real keys.
Run from relay/:  python -m unittest tests.test_free_brain -t . -v
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("RELAY_NO_SMART", "1")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "hooks") not in sys.path:
    sys.path.insert(0, str(ROOT / "hooks"))

import free_answer  # noqa: E402
import free_brain  # noqa: E402
import relay as relay_core  # noqa: E402
from tests.test_free_answer import FakeCaller, fa_cfg  # noqa: E402
from tests.test_server_v3 import EXT_ORIGIN  # noqa: E402
from tests.test_server_v4 import V4Case  # noqa: E402

NOW = 1_800_000_000.0
TRACE = ('Traceback (most recent call last):\n  File "app.py", line 12, in <module>\n    main()\n'
         '  File "app.py", line 8, in main\n    x = int(value)\nValueError: invalid literal for int() with base 10: \'abc\'')


def brain_cfg(enabled=True, **over):
    cfg = fa_cfg()
    cfg["free_brain"] = {"enabled": enabled, "max_chars": 24000, **over}
    return cfg


class Owner(unittest.TestCase):
    """His own copy: the loose privacy level (owners_copy True), as on his PC."""

    def setUp(self):
        p = mock.patch("offload_plan.owners_copy", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.cfg = brain_cfg()

    def d(self, text, surface="chat", **kw):
        return free_brain.decide(text, surface, cfg=self.cfg, **kw)


class DecideTest(Owner):
    def test_shape_and_plain_reason(self):
        d = self.d("Translate to Hindi: good morning, how are you today")
        self.assertEqual(set(d), {"verdict", "kind", "reason", "code", "pieces", "context_needed", "private"})
        self.assertEqual((d["verdict"], d["kind"]), ("free", "translate"))
        self.assertNotIn("good morning", d["reason"])
        for text in free_brain.REASONS.values():
            self.assertNotIn("—", text)

    def test_chat_surfaces_free_kinds(self):
        for surface in ("chat", "desktop_chat", "extension", "deskhelper"):
            for text, kind in (("Rewrite this more politely: send me the report by tomorrow or else", "rewrite"),
                               ("What does amortisation mean?", "define"),
                               ("Rewrite this paragraph to sound more formal: we gonna ship it next week for sure",
                                "rewrite")):
                d = self.d(text, surface)
                with self.subTest(surface=surface, text=text[:30]):
                    self.assertEqual((d["verdict"], d["kind"]), ("free", kind))

    def test_follow_ups_need_their_turns(self):
        d = self.d("make it shorter")
        self.assertEqual((d["verdict"], d["kind"], d["context_needed"]), ("claude", "follow_up", True))
        prior = [{"role": "user", "text": "Write a two line note inviting the team to lunch on Friday"},
                 {"role": "assistant", "text": "Hi all, lunch is on Friday at one. Please join us at the cafe."}]
        d = self.d("make it shorter", prior_turns=prior)
        self.assertEqual((d["verdict"], d["code"], d["context_needed"]), ("free", "free_followup", True))
        self.cfg["free_brain"]["followups"] = False
        self.assertEqual(self.d("make it shorter", prior_turns=prior)["code"], "follow_up_off")

    def test_private_earlier_turn_holds_the_follow_up(self):
        prior = [{"role": "user", "text": "my password is hunter22abc please remember it"}]
        d = self.d("make it shorter", prior_turns=prior)
        self.assertEqual((d["verdict"], d["private"]), ("claude", True))

    def test_files(self):
        self.assertEqual(self.d("Summarise this", files=2)["kind"], "attachment")
        files = [{"name": "notes.txt", "text": "The board met on Monday and agreed to raise prices from April."}]
        d = self.d("Summarise this in two lines", files=files)
        self.assertEqual((d["verdict"], d["code"]), ("free", "free_files"))
        self.cfg["free_brain"]["inline_text_files"] = False
        self.assertEqual(self.d("Summarise this in two lines", files=files)["kind"], "attachment")

    def test_reasoning_goes_free(self):
        ask = ("If a train leaves at 3pm going 60 km/h and another at 4pm going 80 km/h, when does the second one "
               "catch up? Reason it out.")
        d = self.d(ask)
        self.assertEqual((d["verdict"], d["kind"], d["code"]), ("free", "reasoning", "free_reasoning"))
        self.assertEqual(self.d("Explain step by step how to value a company with a DCF, including the terminal "
                                "value and the discount rate choice and sensitivity")["code"], "finance")
        self.cfg["free_brain"]["reasoning"] = False
        self.assertEqual(self.d(ask)["code"], "reasoning_off")

    def test_questions_about_the_work_stay_with_claude(self):
        for surface in ("code", "chat"):
            for text in ("Where are we on the export feature? Is it done? How much is left?",
                         "Is there anything still pending my permission in the other chat?",
                         "Are you doing something right now, or can I restart the server?"):
                d = self.d(text, surface)
                with self.subTest(surface=surface, text=text[:30]):
                    self.assertEqual(d["verdict"], "claude")
        self.assertEqual(self.d("What is the capital of Canada", "chat")["verdict"], "free")
        self.assertEqual(self.d("Can you give me ten names for a bakery", "chat")["verdict"], "free")

    def test_an_unplaced_request_is_not_reasoning(self):
        d = self.d("I would like you to look into the thing we talked about with the vendor last week and so on")
        self.assertEqual(d["verdict"], "claude")

    def test_never_free(self):
        for text, code in (("Rewrite this nicely: my password is hunter22abc and the pin is 4821", "private"),
                           ("What is the latest news on the Indian stock market today", "needs_web"),
                           ("Write a cover letter for the Goldman Sachs analyst role", "high_stakes"),
                           ("Should I join Goldman or McKinsey after my MBA", "judgement"),
                           ("whats up", "too_short"),
                           ("", "empty")):
            d = self.d(text)
            with self.subTest(text=text[:30]):
                self.assertEqual((d["verdict"], d["code"]), ("claude", code))

    def test_code_tab(self):
        d = self.d("What is the difference between git rebase and git merge?", "code")
        self.assertEqual((d["verdict"], d["kind"]), ("free", "explain"))
        d = self.d("Fix this crash in our app:\n" + TRACE, "code")
        self.assertEqual((d["verdict"], d["pieces"]), ("part", ["explain error"]))
        d = self.d("Add a regex that checks the order id in orders.py, write unit tests for it, then commit", "code")
        self.assertEqual(d["verdict"], "part")
        self.assertIn("write tests", d["pieces"])
        d = self.d("Refactor the payment module in src/billing/ so it uses the new client", "code")
        self.assertEqual((d["verdict"], d["code"]), ("claude", "needs_repo"))
        self.cfg["free_brain"]["code_parts"] = False
        self.assertEqual(self.d("Fix this crash in our app:\n" + TRACE, "code")["verdict"], "claude")

    def test_kinds_off(self):
        self.cfg["free_brain"]["kinds_off"] = ["translate"]
        self.assertEqual(self.d("Translate to Hindi: good morning, how are you today")["code"], "kind_off")

    def test_privacy_fails_closed(self):
        with mock.patch("offload.private_terms", side_effect=RuntimeError("boom")):
            d = self.d("Translate to Hindi: good morning, how are you today")
        self.assertEqual((d["verdict"], d["code"], d["private"]), ("claude", "check_failed", True))
        with mock.patch("offload.private_terms", return_value=["\0unreadable"]):
            self.assertEqual(self.d("What does amortisation mean?")["code"], "check_failed")
        with mock.patch.object(free_brain, "_decide", side_effect=ValueError("x")):
            d = self.d("What does amortisation mean?")
        self.assertEqual((d["verdict"], d["code"], d["private"]), ("claude", "error", True))


class NoteAndOfferTest(Owner):
    def test_hook_note(self):
        part = self.d("Fix this crash in our app:\n" + TRACE, "code")
        note = free_brain.hook_note(part, self.cfg, True)
        self.assertIn("explain error", note)
        self.assertIn("BEFORE you write it yourself", note)
        free = self.d("What is the difference between git rebase and git merge?", "code")
        self.assertEqual(free_brain.hook_note(free, self.cfg, True), free_brain.NOTE_FREE)
        self.assertIsNone(free_brain.hook_note(part, self.cfg, False))
        self.assertIsNone(free_brain.hook_note({**part, "private": True}, self.cfg, True))
        self.assertIsNone(free_brain.hook_note(part, brain_cfg(False), True))
        self.assertIsNone(free_brain.hook_note(self.d("Refactor src/billing/ to the new client", "code"), self.cfg,
                                               True))
        self.assertNotIn("—", free_brain.NOTE_PART + free_brain.NOTE_FREE)

    def test_offer(self):
        d = self.d("What does amortisation mean?")
        self.assertTrue(free_brain.offer(d, self.cfg, True))
        self.assertFalse(free_brain.offer(d, self.cfg, False))
        self.assertFalse(free_brain.offer(d, brain_cfg(False), True))
        self.assertFalse(free_brain.offer(self.d("make it shorter"), self.cfg, True))

    def test_handoff_hook_uses_the_brain_and_falls_back(self):
        import handoff_hook as H
        import offload
        self.cfg["offload"]["enabled"] = True
        with mock.patch.object(offload, "active", return_value=True), \
                mock.patch.object(offload, "log_event") as log, \
                mock.patch.object(offload, "hint", return_value="GENERIC") as hint:
            got = H.offload_note({"prompt": "Fix this crash in our app:\n" + TRACE}, self.cfg)
            self.assertIn("explain error", got)
            log.assert_called_with("note", note="brain_part")
            hint.assert_not_called()
            got = H.offload_note({"prompt": "Refactor the payment module in src/billing/ to the new client"},
                                 self.cfg)
            self.assertEqual(got, "GENERIC")
            self.cfg["free_brain"]["enabled"] = False
            got = H.offload_note({"prompt": "Fix this crash in our app:\n" + TRACE}, self.cfg)
            self.assertEqual(got, "GENERIC")
        with mock.patch.object(free_brain, "decide", side_effect=RuntimeError("x")):
            self.cfg["free_brain"]["enabled"] = True
            self.assertIsNone(H.free_brain_note("anything at all here", self.cfg, offload))


class RecordSummaryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def rec(self, verdict, surface="chat", key="", source="hook", ts=NOW, **kw):
        d = {"verdict": verdict, "kind": "explain", "code": "free" if verdict == "free" else "needs_repo",
             "pieces": ["explain error"] if verdict == "part" else [], "context_needed": False, "private": False}
        return free_brain.record(d, surface, key=key, source=source, now=ts, data_dir_=self.dir, **kw)

    def test_counts_only_and_exact_shape(self):
        key = free_brain.text_key("What does amortisation mean?")
        self.assertRegex(key, r"^[0-9a-f]{16}$")
        self.assertTrue(self.rec("free", key=key, claude_inr=1.5))
        raw = (self.dir / free_brain.DB_NAME).read_bytes()
        self.assertNotIn(b"amortisation", raw)
        s = free_brain.summary(30, now=NOW + 60, data_dir_=self.dir)
        self.assertEqual(set(s), {"days", "saved_inr", "claude_inr", "by_surface", "verdicts", "reasons"})
        self.assertEqual(set(s["by_surface"]), set(free_brain.SURFACES))
        self.assertEqual(set(s["by_surface"]["chat"]), {"seen", "free", "part", "claude", "asked", "answered",
                                                        "good", "bad", "saved_inr"})
        self.assertEqual(set(s["verdicts"]), {"free", "part", "claude"})
        self.assertEqual((s["verdicts"]["free"], s["claude_inr"], s["reasons"]), (1, 1.5, {"free": 1}))

    def test_one_message_counts_once_and_study_rows_are_left_out(self):
        key = free_brain.text_key("Explain the difference between TCP and UDP")
        self.rec("free", key=key, source="route")
        self.rec("free", key=key, source="free_answer", ts=NOW + 5, acted=True)
        self.rec("claude", key=key, surface="code", source="hook", ts=NOW + 6)
        self.rec("part", source="study", surface="code")
        self.rec("part", surface="code")
        s = free_brain.summary(30, now=NOW + 60, data_dir_=self.dir)
        self.assertEqual(s["by_surface"]["chat"]["seen"], 1)
        self.assertEqual((s["by_surface"]["code"]["seen"], s["by_surface"]["code"]["part"]), (2, 1))
        self.assertEqual(s["verdicts"], {"free": 1, "part": 1, "claude": 1})

    def test_bad_fields_are_never_stored_as_text(self):
        d = {"verdict": "free", "kind": "my secret plan", "code": "Rewrite: hello", "pieces": ["password hunter2"]}
        self.assertTrue(free_brain.record(d, "chat", key="not-a-hash", source="anything", now=NOW,
                                          data_dir_=self.dir))
        raw = (self.dir / free_brain.DB_NAME).read_bytes()
        for word in (b"secret", b"hello", b"hunter2", b"not-a-hash", b"anything"):
            self.assertNotIn(word, raw)
        self.assertFalse(free_brain.record("nope", "chat", data_dir_=self.dir))

    def test_old_rows_fall_out_of_the_window(self):
        self.rec("free", ts=NOW - 40 * 86400)
        self.assertEqual(free_brain.summary(30, now=NOW, data_dir_=self.dir)["verdicts"]["free"], 0)

    def _fa_db(self, with_surface):
        con = sqlite3.connect(str(self.dir / "free_answer.db"))
        cols = "ts REAL, status TEXT, copied INTEGER, verdict TEXT, claude_inr REAL" + (
            ", surface TEXT" if with_surface else "")
        con.execute(f"CREATE TABLE asks ({cols})")
        rows = [(NOW, "answered", 1, None, 2.0), (NOW, "answered", 0, "not_good", 3.0), (NOW, "refused", 0, None, 0)]
        for i, r in enumerate(rows):
            if with_surface:
                r = r + (("chat", "desktop_chat", "code")[i],)
            con.execute(f"INSERT INTO asks VALUES ({','.join('?' * len(r))})", r)
        con.commit()
        con.close()

    def test_button_answers_old_database_counts_as_chat(self):
        self._fa_db(False)
        s = free_brain.summary(30, now=NOW + 1, data_dir_=self.dir)
        chat = s["by_surface"]["chat"]
        self.assertEqual((chat["asked"], chat["answered"], chat["good"], chat["bad"], chat["saved_inr"]),
                         (3, 2, 1, 1, 2.0))
        self.assertEqual(s["saved_inr"], 2.0)

    def test_button_answers_by_surface_and_offload_pieces(self):
        self._fa_db(True)
        con = sqlite3.connect(str(self.dir / "offload.db"))
        con.execute("CREATE TABLE offload (ts REAL, status TEXT, verdict TEXT, saved_usd REAL)")
        con.executemany("INSERT INTO offload VALUES (?,?,?,?)", [(NOW, "done", "accepted", 0.05),
                                                                 (NOW, "done", "rejected", 0.02),
                                                                 (NOW, "failed", None, 0)])
        con.commit()
        con.close()
        s = free_brain.summary(30, now=NOW + 1, data_dir_=self.dir)
        self.assertEqual(s["by_surface"]["chat"]["good"], 1)
        self.assertEqual(s["by_surface"]["desktop_chat"]["bad"], 1)
        code = s["by_surface"]["code"]
        self.assertEqual((code["asked"], code["answered"], code["good"], code["bad"], code["saved_inr"]),
                         (4, 2, 1, 1, 4.4))
        self.assertEqual(s["saved_inr"], 6.4)

    def test_route_hook_records_only_when_on(self):
        import route_hook
        with mock.patch.object(route_hook, "DATA_DIR", self.dir), \
                mock.patch("offload_plan.owners_copy", return_value=True):
            route_hook.record_free_brain("Fix this crash in our app:\n" + TRACE, brain_cfg(False), NOW)
            self.assertFalse((self.dir / free_brain.DB_NAME).exists())
            route_hook.record_free_brain("Fix this crash in our app:\n" + TRACE, brain_cfg(), NOW)
            route_hook.record_free_brain(None, brain_cfg(), NOW)          # never raises
        s = free_brain.summary(30, now=NOW + 1, data_dir_=self.dir)
        self.assertEqual((s["by_surface"]["code"]["part"], s["by_surface"]["code"]["seen"]), (1, 1))


class AnswererBrainTest(Owner):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.caller = FakeCaller()
        self.fa = free_answer.Answerer(lambda: self.cfg, self.dir, key_lookup=lambda env: "k-" + env,
                                       usage=relay_core.Usage(self.dir / "usage.db"), caller=self.caller,
                                       clock=lambda: NOW, owners_privacy="loose")

    def test_code_tab_question_is_answered_and_counted(self):
        got = self.fa.answer({"text": "What is the difference between git rebase and git merge?", "first": True,
                              "surface": "code"})
        self.assertTrue(got["ok"], got)
        s = free_brain.summary(30, now=NOW + 1, data_dir_=self.dir)
        self.assertEqual(s["by_surface"]["code"]["asked"], 1)
        self.assertEqual(s["by_surface"]["code"]["free"], 1)

    def test_follow_up_with_turns_sends_them(self):
        prior = [{"role": "user", "text": "Write a two line note inviting the team to lunch on Friday"},
                 {"role": "assistant", "text": "Hi all, lunch is on Friday at one. Please join us at the cafe."}]
        got = self.fa.answer({"text": "make it shorter", "first": False, "prior_turns": prior})
        self.assertTrue(got["ok"], got)
        self.assertIn("context only", self.caller.calls[0]["system"])
        got = self.fa.answer({"text": "make it shorter", "first": False})
        self.assertFalse(got["ok"])
        self.assertEqual(len(self.caller.calls), 1)

    def test_private_turns_are_refused_before_any_call(self):
        prior = [{"role": "user", "text": "my password is hunter22abc please remember it"}]
        got = self.fa.answer({"text": "make it shorter", "first": False, "prior_turns": prior})
        self.assertFalse(got["ok"])
        self.assertEqual(self.caller.calls, [])

    def test_brain_off_keeps_the_old_rule(self):
        self.cfg["free_brain"]["enabled"] = False
        got = self.fa.answer({"text": "What is the difference between git rebase and git merge?", "first": True,
                              "surface": "code"})
        self.assertFalse(got["ok"])
        self.assertFalse((self.dir / free_brain.DB_NAME).exists())


class EndpointTest(V4Case):
    def setUp(self):
        super().setUp()
        p = mock.patch("offload_plan.owners_copy", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.cfg = brain_cfg()
        p = mock.patch.object(self.httpd, "_v3_config", lambda: self.cfg)
        p.start()
        self.addCleanup(p.stop)
        d = Path(self.tmp.name)
        self.httpd.free_answer = free_answer.Answerer(lambda: self.cfg, d, key_lookup=lambda env: "k-" + env,
                                                      usage=relay_core.Usage(d / "usage.db"), caller=FakeCaller(),
                                                      clock=lambda: self.now[0], owners_privacy="loose")

    def test_decision_and_offer_for_allowed_callers(self):
        body = {"text": "What is the difference between git rebase and git merge?", "surface": "code"}
        for kw in ({"origin": EXT_ORIGIN}, {"headers": {"X-Relay-Client": "deskhelper"}}):
            with mock.patch.object(free_answer.Answerer, "keys_ready", return_value=True):
                status, _, got = self.post_json("/free_brain", body, **kw)
            self.assertEqual(status, 200, kw)
            self.assertEqual((got["verdict"], got["offer"], got["enabled"]), ("free", True, True))
        s = free_brain.summary(30, now=self.now[0] + 1, data_dir_=Path(self.tmp.name))
        self.assertEqual(s["by_surface"]["code"]["seen"], 1)

    def test_part_has_no_offer(self):
        with mock.patch.object(free_answer.Answerer, "keys_ready", return_value=True):
            status, _, got = self.post_json("/free_brain", {"text": "Fix this crash in our app:\n" + TRACE,
                                                            "surface": "code"}, origin=EXT_ORIGIN)
        self.assertEqual((status, got["verdict"], got["offer"]), (200, "part", False))
        self.assertEqual(got["pieces"], ["explain error"])

    def test_refused_for_others_bad_bodies_and_while_paused(self):
        for kw in ({}, {"headers": {"X-Relay-Client": "someone-else"}}):
            status, _, _ = self.post_json("/free_brain", {"text": "What does amortisation mean?"}, **kw)
            self.assertEqual(status, 403, kw)
        status, _, _ = self.post_json("/free_brain", {"text": 5}, origin=EXT_ORIGIN)
        self.assertEqual(status, 400)
        self.post_json("/api/pause", {"minutes": 15})
        status, _, _ = self.post_json("/free_brain", {"text": "What does amortisation mean?"}, origin=EXT_ORIGIN)
        self.assertNotEqual(status, 200)

    def test_off_still_answers_and_never_offers(self):
        self.cfg["free_brain"]["enabled"] = False
        status, _, got = self.post_json("/free_brain", {"text": "What does amortisation mean?"}, origin=EXT_ORIGIN)
        self.assertEqual((status, got["enabled"], got["offer"]), (200, False, False))
        self.assertFalse((Path(self.tmp.name) / free_brain.DB_NAME).exists())

    def test_route_records_the_decision(self):
        status, _, _ = self.post_json("/route", {"text": "Translate to Hindi: good morning, how are you today",
                                                 "first": True, "current": "opus"}, origin=EXT_ORIGIN)
        self.assertEqual(status, 200)
        s = free_brain.summary(30, now=self.now[0] + 1, data_dir_=Path(self.tmp.name))
        self.assertEqual((s["by_surface"]["chat"]["seen"], s["verdicts"]["free"]), (1, 1))


class PackAndPublicTest(unittest.TestCase):
    def test_his_config_has_it_on(self):
        if not (ROOT.parent / ".publicreplace").exists():
            self.skipTest("the public copy carries it switched off")
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertIs(cfg["free_brain"]["enabled"], True)

    def test_default_is_off(self):
        self.assertFalse(free_brain.enabled({}))
        self.assertFalse(free_brain.enabled({"free_brain": {"enabled": "yes"}}))

    def test_packs_force_it_off(self):
        pack = ROOT.parent / "relay-pack"
        if not (pack / "build_pack.py").exists():
            self.skipTest("build_pack.py is private")
        sys.path.insert(0, str(pack))
        try:
            import build_pack
        finally:
            sys.path.remove(str(pack))
        src = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        for public in (False, True):
            cfg, _ = build_pack.make_config(src, dt.date(2026, 12, 13), public=public)
            self.assertIs(cfg["free_brain"]["enabled"], False)
        self.assertIn('"free_brain.py"', (pack / "build_pack.py").read_text(encoding="utf-8"))

    def test_public_copy_rule_turns_it_off(self):
        rules = ROOT.parent / ".publicreplace"
        if not rules.exists():
            self.skipTest(".publicreplace is private")
        line = next(ln for ln in rules.read_text(encoding="utf-8").splitlines()
                    if ln.startswith("[relay/config.json]") and "24000" in ln)
        pattern, repl = line.split("] re:", 1)[1].split(" => ", 1)
        text = (ROOT / "config.json").read_text(encoding="utf-8")
        out, n = re.subn(pattern, repl, text)
        self.assertEqual(n, 1)
        self.assertIs(json.loads(out)["free_brain"]["enabled"], False)
        self.assertIs(json.loads(out)["free_answer"]["enabled"], True)    # only its own switch moves
        check = next(ln[3:] for ln in (ROOT.parent / ".publiccheck").read_text(encoding="utf-8").splitlines()
                     if ln.startswith("re:") and "24000" in ln)
        self.assertTrue(re.search(check, text))
        self.assertFalse(re.search(check, out))


if __name__ == "__main__":
    unittest.main()
