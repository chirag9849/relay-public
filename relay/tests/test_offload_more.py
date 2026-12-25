"""Offload push, the offload log, cloud proxy keys and the Gemini native route (13 Dec 2026, rule 232).
Fake HTTP only (the FakeServer, or offload._http patched), no real keys, no network, a temp data folder per test."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (str(ROOT), str(ROOT / "hooks"), str(ROOT.parent / "relay-pack")):
    if p not in sys.path:
        sys.path.insert(0, p)

import offload  # noqa: E402
import offload_plan  # noqa: E402
import relay as relay_core  # noqa: E402
from tests.test_offload import Base, completion, make_cfg  # noqa: E402

TASK = "Convert this CSV to JSON, one object per row:\nname,qty\napple,3\npear,5"
SECRET_WORDS = ("apple", "pear", "qty", "CSV")


def push_cfg(base, **over):
    cfg = make_cfg(base, push=True, **over)
    return cfg


class OwnerCopy:
    """Patch offload_plan.owners_copy for one test."""

    def owner(self, value=True):
        p = mock.patch.object(offload_plan, "owners_copy", lambda folder=None: value)
        p.start()
        self.addCleanup(p.stop)


# --------------------------------------------------------------------------- push: owner's copy only

class PushSwitch(OwnerCopy, unittest.TestCase):
    def test_push_needs_true_and_the_owners_copy(self):
        self.owner(True)
        self.assertTrue(offload.push_on({"push": True}))
        self.assertFalse(offload.push_on({"push": "true"}))
        self.assertFalse(offload.push_on({"push": False}))
        self.assertFalse(offload.push_on({}))

    def test_friend_copy_public_and_packs_never_push(self):
        self.owner(False)
        self.assertFalse(offload.push_on({"push": True}))

    def test_public_build_flag_off_means_no_push(self):
        with mock.patch.object(offload_plan, "OWNER_BUILD", False):
            self.assertFalse(offload.push_on({"push": True}))

    def test_default_is_off(self):
        self.owner(True)
        self.assertIs(offload.DEFAULTS["push"], False)
        self.assertFalse(offload.push_on(cfg={"offload": {}}))

    def test_shipped_config_keeps_offload_off_narrow_strict(self):
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))["offload"]
        self.assertIs(cfg["enabled"], False)
        self.assertEqual(cfg.get("reach", "narrow"), "narrow")
        mine = (ROOT.parent / ".publicreplace").exists()    # only his private repo has the control files
        self.assertIs(cfg["push"], mine)               # his copy: read only where owners_copy() is true; the public copy ships it off
        self.assertIs(cfg["helper_redirect"], mine)

    def test_pack_config_forces_push_off(self):
        try:
            import build_pack
        except Exception as e:      # pragma: no cover
            self.skipTest(f"build_pack not importable here: {e}")
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        import datetime as dt
        made, _ = build_pack.make_config(cfg, dt.date(2026, 12, 13))
        off = made["offload"]
        self.assertIs(off["push"], False)
        self.assertIs(off["helper_redirect"], False)
        self.assertIs(off["enabled"], False)
        self.assertIs(off.get("code_piece", False), False)

    def test_public_copy_rules_turn_push_off(self):
        if not (ROOT.parent / ".publicreplace").exists():
            self.skipTest("private control files are not in the public copy")
        on, off = " true,", " false,"          # the rule text is built here, so the public copy holds no such line
        text = (ROOT.parent / ".publicreplace").read_text(encoding="utf-8")
        self.assertIn('"push":' + on + ' => "push":' + off, text)
        self.assertIn('"helper_redirect":' + on + ' => "helper_redirect":' + off, text)
        check = (ROOT.parent / ".publiccheck").read_text(encoding="utf-8")
        self.assertIn('re:"push":' + on, check)


class PushNote(OwnerCopy, Base):
    def test_note_on_an_ordinary_request_when_pushing(self):
        self.owner(True)
        cfg = push_cfg(self.srv.base)
        text = "Please look into why the weekly report shows the wrong totals and tidy up its wording."
        note = offload.hint(text, cfg, key_lookup=self.lookup, sensitive_check=lambda t: [])
        self.assertTrue(note)
        self.assertIn("mcp__relay__offload", note)
        self.assertEqual(offload.note_kind(cfg), "push")
        # without push the same message gets nothing (narrow reach, no word from the list)
        self.assertIsNone(offload.hint(text, make_cfg(self.srv.base), key_lookup=self.lookup,
                                       sensitive_check=lambda t: []))

    def test_not_on_the_friend_copy(self):
        self.owner(False)
        text = "Please look into why the weekly report shows the wrong totals and tidy up its wording."
        self.assertIsNone(offload.hint(text, push_cfg(self.srv.base), key_lookup=self.lookup,
                                       sensitive_check=lambda t: []))

    def test_sensitive_slash_or_inactive_gets_nothing(self):
        self.owner(True)
        cfg = push_cfg(self.srv.base)
        text = "Please look into why the weekly report shows the wrong totals and tidy up its wording."
        self.assertIsNone(offload.hint(text, cfg, key_lookup=self.lookup, sensitive_check=lambda t: ["money"]))
        self.assertIsNone(offload.hint("/compact " + text, cfg, key_lookup=self.lookup, sensitive_check=lambda t: []))
        self.assertIsNone(offload.hint(text, cfg, key_lookup=lambda n: None, sensitive_check=lambda t: []))
        off_cfg = push_cfg(self.srv.base, enabled=False)
        self.assertIsNone(offload.hint(text, off_cfg, key_lookup=self.lookup, sensitive_check=lambda t: []))

    def test_real_privacy_check_still_holds_a_password(self):
        self.owner(True)
        cfg = push_cfg(self.srv.base)
        text = "Here is my login, password: Hunter2-Zebra!9 please convert the list below to JSON for me."
        self.assertIsNone(offload.hint(text, cfg, key_lookup=self.lookup))

    def test_strict_and_loose_wording(self):
        self.owner(True)
        strict = offload.push_note(push_cfg(self.srv.base))
        loose = offload.push_note(push_cfg(self.srv.base, privacy="loose"))
        self.assertNotEqual(strict, loose)
        self.assertIn("personal or private", strict)
        self.assertLess(len(strict.split()), 140)
        self.assertLess(len(loose.split()), 140)

    def test_tool_description_and_instructions_lead_with_push(self):
        self.owner(True)
        cfg = push_cfg(self.srv.base)
        self.assertTrue(offload.tool_spec(cfg)["description"].startswith(offload.TOOL_PUSH_LEAD))
        self.assertFalse(offload.tool_spec(make_cfg(self.srv.base))["description"].startswith(offload.TOOL_PUSH_LEAD))
        self.assertTrue(offload.instructions_first(cfg))
        self.assertFalse(offload.instructions_first(make_cfg(self.srv.base)))
        self.assertIn("offload", offload.mcp_instructions(cfg))

    def test_mcp_puts_offload_first_when_pushing(self):
        self.owner(True)
        import mcp_server
        with mock.patch.object(mcp_server, "_offload_active", lambda: True), \
                mock.patch.object(offload, "mcp_instructions", lambda cfg=None: "OFFLOAD WORDS. "), \
                mock.patch.object(offload, "instructions_first", lambda cfg=None: True):
            self.assertTrue(mcp_server._instructions().startswith("OFFLOAD WORDS. "))
        with mock.patch.object(mcp_server, "_offload_active", lambda: True), \
                mock.patch.object(offload, "mcp_instructions", lambda cfg=None: "OFFLOAD WORDS. "), \
                mock.patch.object(offload, "instructions_first", lambda cfg=None: False):
            self.assertTrue(mcp_server._instructions().startswith(mcp_server.INSTRUCTIONS))
        with mock.patch.object(mcp_server, "_offload_active", lambda: False):
            self.assertEqual(mcp_server._instructions(), mcp_server.INSTRUCTIONS)


# --------------------------------------------------------------------------- the log

class Log(Base):
    def test_a_call_and_its_verdict_are_logged_without_text(self):
        self.srv.on("pa", "chat", completion('[{"name": "apple", "qty": 3}, {"name": "pear", "qty": 5}]'))
        res = self.off().run({"task": TASK, "public_ok": True, "check": "json"})
        self.assertTrue(res["offloaded"], res)
        self.off().record_verdict(res["offload_id"], "accepted")
        raw = (self.dir / offload.LOG_NAME).read_text(encoding="utf-8")
        for w in SECRET_WORDS:
            self.assertNotIn(w, raw)
        rows = offload.read_log(None, self.dir / offload.LOG_NAME)
        call = [r for r in rows if r["event"] == "call"][0]
        self.assertEqual((call["status"], call["provider"], call["model"], call["in_tokens"]),
                         ("done", "pa", "a-strong", 40))
        self.assertIn("ms", call)
        self.assertEqual([r["verdict"] for r in rows if r["event"] == "verdict"], ["accepted"])
        table = offload.log_table(None, self.dir / offload.LOG_NAME)
        self.assertIn("accepted", table)
        self.assertIn("pa/a-strong", table)
        for w in SECRET_WORDS:
            self.assertNotIn(w, table)

    def test_refusal_is_logged_with_a_scrubbed_reason(self):
        offload.log_event("call", path=self.dir / "l.jsonl", status="refused", kind="other",
                          reason='mentions file "C:/Users/me/secret plan.txt" and /home/me/x.py and 9876543210 '
                                 '(paid model) [quote] file budget.xlsx: holds money')
        row = offload.read_log(None, self.dir / "l.jsonl")[0]
        for bad in ("secret plan", "Users", "x.py", "9876543210", "budget", "paid model", "quote"):
            self.assertNotIn(bad, json.dumps(row))
        self.assertTrue(row["reason"])

    def test_unknown_fields_and_events_are_dropped(self):
        path = self.dir / "l.jsonl"
        offload.log_event("call", path=path, status="done", task="Convert apple", text="pear", answer="x")
        offload.log_event("anything", path=path, status="done")
        rows = offload.read_log(None, path)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("task", rows[0])
        self.assertNotIn("apple", path.read_text())

    def test_days_filter_and_rotation(self):
        path = self.dir / "l.jsonl"
        now = 1_765_000_000.0
        offload.log_event("note", path=path, ts=now - 10 * 86_400, note="push")
        offload.log_event("note", path=path, ts=now, note="push")
        self.assertEqual(len(offload.read_log(1, path, now)), 1)
        self.assertEqual(len(offload.read_log(None, path, now)), 2)
        with mock.patch.object(offload, "LOG_MAX_BYTES", 10):
            offload.log_event("note", path=path, ts=now, note="push")
        self.assertTrue(path.with_name(path.name + ".1").exists())
        self.assertEqual(len(offload.read_log(None, path, now)), 3)

    def test_status_line_counts_today_and_all_time(self):
        path = self.dir / offload.LOG_NAME
        now = 1_765_000_000.0
        offload.log_event("note", path=path, ts=now - 5 * 86_400, note="push")
        offload.log_event("note", path=path, ts=now, note="push")
        offload.log_event("redirect", path=path, ts=now, kind="summarize")
        line = offload.log_status_line(path, now)
        self.assertIn("Log today: 1 notes shown, 1 helpers", line)
        self.assertIn("All time: 2 notes shown", line)
        self.assertIsNone(offload.log_status_line(self.dir / "none.jsonl", now))

    def test_cli_log_prints_a_table(self):
        offload.log_event("note", note="push")
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = offload.cli("log", days=3)
        self.assertEqual(code, 0)
        self.assertIn("Offload log (the last 3 days)", buf.getvalue())
        buf = io.StringIO()
        with redirect_stdout(buf):
            offload.cli("log", days=0)
        self.assertIn("all time", buf.getvalue())

    def test_empty_log_says_so(self):
        self.assertIn("nothing yet", offload.log_table(7, self.dir / "none.jsonl"))

    def test_log_failure_never_stops_a_call(self):
        with mock.patch.object(offload, "_log_value", side_effect=RuntimeError("boom")):
            offload.log_event("note", note="push")       # no raise


class PushNoteOncePerChat(OwnerCopy, Base):
    """21 Dec 2026: the full push note goes once per chat and again after each compaction; every other fitting message
    gets the one-line reminder (rule 234: a note still goes with every message). The chat keeps the full text, so
    repeating it only made every later request re-read the same words."""
    MSG = "Please look into why the weekly report shows the wrong totals and tidy up its wording."

    def setUp(self):
        super().setUp()
        self.owner(True)
        import handoff_hook
        self.H = handoff_hook
        self.cfg = push_cfg(self.srv.base)
        self.tp = self.dir / "chat.jsonl"
        self.tp.write_text('{"type":"user"}\n', encoding="utf-8")
        p = mock.patch.object(offload, "hint", lambda *a, **k: offload.push_note(self.cfg))
        p.start()
        self.addCleanup(p.stop)

    def note(self, sid="chat-1", **over):
        ev = {"prompt": self.MSG, "session_id": sid, "transcript_path": str(self.tp), **over}
        return self.H.offload_note(ev, self.cfg)

    def grow(self, line):
        with self.tp.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    def test_full_once_then_the_reminder_then_full_after_a_compaction(self):
        full = offload.push_note(self.cfg)
        self.assertEqual(self.note(), full)
        for _ in range(3):
            self.grow('{"type":"assistant"}')
            self.assertEqual(self.note(), offload.NOTE_PUSH_AGAIN)
        self.grow('{"type":"user","isCompactSummary": true,"message":{}}')
        self.assertEqual(self.note(), full)
        self.assertEqual(self.note(), offload.NOTE_PUSH_AGAIN)
        self.assertEqual(self.note(sid="chat-2"), full)           # another chat has not seen it

    def test_the_reminder_is_short_names_the_tool_and_keeps_the_limits(self):
        r = offload.NOTE_PUSH_AGAIN
        self.assertLess(len(r), len(offload.push_note(self.cfg)) / 2)
        for words in ("mcp__relay__offload", "instead of writing them yourself", "Never", "passwords", "personal"):
            self.assertIn(words, r)

    def test_no_chat_id_or_a_failure_gives_the_full_note(self):
        full = offload.push_note(self.cfg)
        self.note()
        self.assertEqual(self.note(sid=""), full)
        with mock.patch.object(self.H, "_fresh", side_effect=RuntimeError("x")):
            self.assertEqual(self.note(), full)

    def test_every_note_is_still_logged(self):
        self.note()
        self.note()
        self.assertEqual([(r["event"], r.get("note")) for r in offload.read_log(None)], [("note", "push")] * 2)

    def test_the_other_notes_are_not_shortened(self):
        with mock.patch.object(offload, "hint", lambda *a, **k: offload.NOTE), \
                mock.patch.object(offload, "note_kind", lambda *a: "narrow"):
            self.assertEqual([self.note(), self.note()], [offload.NOTE] * 2)


class HandoffNoteLogged(OwnerCopy, Base):
    def test_note_is_logged_by_kind_only(self):
        self.owner(True)
        import handoff_hook
        cfg = push_cfg(self.srv.base)
        text = "Please look into why the weekly report shows the wrong totals and tidy up its wording."
        with mock.patch.object(offload, "hint", lambda *a, **k: "NOTE"):
            note = handoff_hook.offload_note({"prompt": text}, cfg)
        self.assertTrue(note)
        rows = offload.read_log(None)
        self.assertEqual([(r["event"], r.get("note")) for r in rows], [("note", "push")])
        self.assertNotIn("weekly", offload.log_path().read_text())


# --------------------------------------------------------------------------- helper redirect

class Redirect(OwnerCopy, Base):
    BRIEF = ("Summarize this text in three bullet points:\n\n" +
             "The build step compiles the sources, then the test step runs the unit tests in parallel. "
             "If a test fails, the pipeline stops and the report lists the failing cases with their timings. " * 2)

    def setUp(self):
        super().setUp()
        import agent_model_hook
        self.h = agent_model_hook
        self.cfg = push_cfg(self.srv.base)
        p = mock.patch.object(offload, "active", lambda *a, **k: True)
        p.start()
        self.addCleanup(p.stop)

    def ev(self, prompt, **kw):
        return {"tool_name": "Agent", "session_id": "s", "transcript_path": "",
                "tool_input": {"subagent_type": "general-purpose", "description": "d", "prompt": prompt, **kw}}

    def test_fitting_brief_is_sent_to_offload(self):
        self.owner(True)
        out, rec = self.h.decide(self.ev(self.BRIEF), self.cfg)
        o = out["hookSpecificOutput"]
        self.assertEqual(o["permissionDecision"], "deny")
        self.assertIn("offload", o["permissionDecisionReason"])
        self.assertIn("RELAY KEEP", o["permissionDecisionReason"])
        self.assertEqual(rec["reason"], "offload_push")
        rows = offload.read_log(None)
        self.assertEqual([(r["event"], r["kind"]) for r in rows], [("redirect", "summarize")])
        self.assertNotIn("pipeline", offload.log_path().read_text())

    def test_relay_keep_sensitive_or_off_run_as_before(self):
        self.owner(True)
        for prompt in ("RELAY KEEP: " + self.BRIEF,
                       self.BRIEF + "\nMy card number is 4111 1111 1111 1111 and my password: Zebra-9988!x",
                       "Fix the failing test in the repo and run it."):
            out, rec = self.h.decide(self.ev(prompt), self.cfg)
            self.assertNotEqual((rec or {}).get("reason"), "offload_push", prompt[:40])
        self.owner(False)
        out, rec = self.h.decide(self.ev(self.BRIEF), self.cfg)
        self.assertNotEqual((rec or {}).get("reason"), "offload_push")
        self.owner(True)
        no_redirect = push_cfg(self.srv.base, helper_redirect=False)
        out, rec = self.h.decide(self.ev(self.BRIEF), no_redirect)
        self.assertNotEqual((rec or {}).get("reason"), "offload_push")

    def test_inactive_offload_runs_as_before(self):
        self.owner(True)
        with mock.patch.object(offload, "active", lambda *a, **k: False):
            out, rec = self.h.decide(self.ev(self.BRIEF), self.cfg)
        self.assertNotEqual((rec or {}).get("reason"), "offload_push")


# --------------------------------------------------------------------------- cloud: proxy keys and tunnel

class ProxyKeys(unittest.TestCase):
    def env(self, **values):
        p = mock.patch.dict(os.environ, values)
        p.start()
        self.addCleanup(p.stop)

    def test_off_by_default(self):
        self.assertIsNone(offload.proxy_names())
        self.assertIsNone(offload.provider_key({"name": "groq", "key_env": "GROQ_API_KEY"}, lambda n: None))

    def test_values(self):
        for raw, want in (("1", offload.PROXY_DEFAULT), ("true", offload.PROXY_DEFAULT), ("all", ("*",)),
                          ("groq, Gemini", ("groq", "gemini")), ("0", None), ("off", None)):
            with mock.patch.dict(os.environ, {offload.PROXY_ENV: raw}):
                self.assertEqual(offload.proxy_names(), want, raw)

    def test_dummy_only_for_named_and_never_anthropic(self):
        self.env(**{offload.PROXY_ENV: "1"})
        none = lambda n: None
        self.assertEqual(offload.provider_key({"name": "groq", "key_env": "GROQ_API_KEY"}, none), offload.PROXY_DUMMY)
        self.assertIsNone(offload.provider_key({"name": "openrouter", "key_env": "OPENROUTER_API_KEY"}, none))
        self.assertIsNone(offload.provider_key({"name": "groq", "key_env": "ANTHROPIC_API_KEY"}, none))
        self.assertEqual(offload.provider_key({"name": "groq", "key_env": "G"}, lambda n: "real"), "real")

    def test_tunnel_only_with_the_switch(self):
        self.env(HTTPS_PROXY="http://127.0.0.1:40423", NO_PROXY="localhost,.example.org")
        self.assertIsNone(offload._tunnel_proxy("api.groq.com"))
        os.environ[offload.PROXY_ENV] = "1"
        self.assertEqual(offload._tunnel_proxy("api.groq.com"), ("127.0.0.1", 40423))
        self.assertIsNone(offload._tunnel_proxy("x.example.org"))
        os.environ["HTTPS_PROXY"] = "http://user:pw" + chr(64) + "127.0.0.1:1"
        self.assertIsNone(offload._tunnel_proxy("api.groq.com"))


# --------------------------------------------------------------------------- Gemini native (cloud chats only)

GEMINI = {"name": "gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
          "key_env": "GEMINI_API_KEY"}


class GeminiNative(unittest.TestCase):
    def test_only_with_the_switch_and_the_google_host(self):
        self.assertFalse(offload.gemini_native(GEMINI))
        with mock.patch.dict(os.environ, {offload.PROXY_ENV: "1"}):
            self.assertTrue(offload.gemini_native(GEMINI))
            self.assertFalse(offload.gemini_native({"base_url": "https://api.groq.com/openai/v1"}))

    def fake_http(self, status, body):
        seen = {}

        def _http(method, url, prov, key, data, timeout, cap):
            seen.update(method=method, url=url, body=json.loads(data) if data else None)
            return status, {}, json.dumps(body).encode()
        return seen, _http

    def test_request_and_answer_conversion(self):
        answer = {"candidates": [{"content": {"parts": [{"text": "thinking...", "thought": True}, {"text": "[1, 2]"}]},
                                  "finishReason": "MAX_TOKENS"}],
                  "usageMetadata": {"promptTokenCount": 21, "candidatesTokenCount": 4}}
        seen, fake = self.fake_http(200, answer)
        msgs = [{"role": "system", "content": "be brief"}, {"role": "user", "content": "list"},
                {"role": "assistant", "content": "ok"}, {"role": "user", "content": "again"}]
        with mock.patch.dict(os.environ, {offload.PROXY_ENV: "1"}), mock.patch.object(offload, "_http", fake):
            out = offload.call(GEMINI, {"id": "gemini-3.5-flash-lite"}, "k", msgs, 50, 5)
        self.assertEqual(seen["url"], "https://generativelanguage.googleapis.com/v1beta/models/"
                                      "gemini-3.5-flash-lite:generateContent")
        body = seen["body"]
        self.assertEqual(body["systemInstruction"], {"parts": [{"text": "be brief"}]})
        self.assertEqual([c["role"] for c in body["contents"]], ["user", "model", "user"])
        self.assertEqual(body["generationConfig"]["maxOutputTokens"], 50)
        self.assertEqual((out["text"], out["finish"], out["in_tokens"], out["out_tokens"]), ("[1, 2]", "length", 21, 4))

    def test_errors_map_like_the_openai_route(self):
        with mock.patch.dict(os.environ, {offload.PROXY_ENV: "1"}):
            for status, kind in ((429, "quota"), (403, "auth"), (404, "model"), (500, "error")):
                _, fake = self.fake_http(status, {"error": {"message": "x"}})
                with mock.patch.object(offload, "_http", fake):
                    with self.assertRaises(relay_core.ProviderError) as cm:
                        offload.call(GEMINI, {"id": "gemini-3.5-flash-lite"}, "k", [{"role": "user", "content": "q"}],
                                     10, 5)
                self.assertEqual(cm.exception.kind, kind, status)

    def test_bad_model_id_is_refused_before_any_call(self):
        _, fake = self.fake_http(200, {})
        with mock.patch.dict(os.environ, {offload.PROXY_ENV: "1"}), \
                mock.patch.object(offload, "_http", side_effect=AssertionError("no call")):
            with self.assertRaises(relay_core.ProviderError):
                offload.call(GEMINI, {"id": "../x?y"}, "k", [{"role": "user", "content": "q"}], 10, 5)

    def test_native_model_list(self):
        seen, fake = self.fake_http(200, {"models": [{"name": "models/gemini-3.5-flash-lite"}, {"name": "other"}]})
        with mock.patch.dict(os.environ, {offload.PROXY_ENV: "1"}), mock.patch.object(offload, "_http", fake):
            rows = offload.list_models(GEMINI, "k")
        self.assertEqual(seen["url"], "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200")
        self.assertEqual([r["id"] for r in rows], ["gemini-3.5-flash-lite", "other"])

    def test_pc_path_unchanged_without_the_switch(self):
        seen, fake = self.fake_http(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})
        with mock.patch.object(offload, "_http", fake):
            out = offload.call(GEMINI, {"id": "gemini-3.5-flash-lite"}, "k", [{"role": "user", "content": "q"}], 10, 5)
        self.assertTrue(seen["url"].endswith("/v1beta/openai/chat/completions"))
        self.assertEqual(out["text"], "ok")


if __name__ == "__main__":
    unittest.main()
