"""Faults found in the second bug round before 4.20 (30 Nov 2026): the readers, the hook's state and short replies.
Fakes only, no network, no key."""
from __future__ import annotations

import contextlib
import http.client
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hooks"))

import budget
import followup
import level
import picker
import picker_shadow
import route_hook
import router_v5_wire as W
import server as srv
import smart_route as sr
from tests import test_hook, test_picker, test_server_v3
from tests import needs_eval  # noqa: E402

TEXT, said = test_picker.TEXT, test_picker.said


class Readers(test_picker.Base):
    def ask(self, kind="17p", text=TEXT, files=0):
        with mock.patch.object(sr, "_post", side_effect=self.slow):
            return picker.pick(text, kind, test_picker.CFG, files=files)[0]

    wait = 0.0

    def slow(self, o, key, body, timeout, opener):
        self.limit = timeout
        if "opus" in body["model"]:
            time.sleep(min(self.wait, timeout))
            if self.wait > timeout:
                self.sent.append("opus")
                return "timeout", None
        return self.post(o, key, body, timeout, opener)

    def test_a_late_opus_answer_is_kept_for_the_next_ask_and_paid_once(self):
        self.wait = 3.6       # past TOTAL_S, so Opus is late; TOTAL_S leaves 1.4 s over LEAST_S for a slow machine's Haiku step
        with mock.patch.object(picker, "TOTAL_S", 2.6), mock.patch.object(picker, "LATE_S", 8.0):
            a = self.ask()
            self.assertEqual((a["opus"], a["model"]), ("late", picker.cheapest(a["haiku_chances"], "17p")))
            b = self.ask()                                   # still reading: waits for it
            self.assertEqual((b["opus"], b.get("kept"), b["usd"], b["model"]), ("ok", True, 0.0, "sonnet"))
        self.assertEqual(self.sent, ["haiku", "opus"])
        rows = {k: n for k, n in self.ledger()}
        self.assertEqual(rows.get("classify-opus-17p"), 1)
        self.assertFalse([k for k in rows if "timeout" in k or "pending" in k], rows)      # the real cost, not the worst case

    def ledger(self):
        with contextlib.closing(budget._connect()) as con:
            return con.execute("SELECT kind, COUNT(*) FROM api_spend GROUP BY kind").fetchall()

    def test_without_late_seconds_nothing_outlives_the_limit(self):
        self.wait = 5.0
        with mock.patch.object(picker, "TOTAL_S", 1.4), mock.patch.object(picker, "LATE_S", 0.0):
            t0 = time.monotonic()
            a = self.ask()
        self.assertEqual(a["opus"], "timeout")
        self.assertLess(time.monotonic() - t0, 2.4)
        self.assertEqual(picker._running, {})

    def test_the_hooks_limits_hold_inside_limits(self):
        with mock.patch.object(picker, "TOTAL_S", 4.8), mock.patch.object(picker, "LATE_S", 12.0), picker.limits(3.8, 2.5):
            self.ask()
        self.assertLessEqual(self.limit, 3.8)

    def test_spaces_and_line_ends_do_not_change_the_key(self):
        self.ask()
        self.ask(text=TEXT.replace(", then", ",\r\n\r\n then") + "\n")
        self.assertEqual(self.sent.count("haiku"), 1)

    def test_a_readable_pasted_block_is_no_unseen_file(self):
        with picker.pinned("17p", 0):
            self.ask(files=1)
        self.assertTrue(self.bodies["haiku"]["messages"][0]["content"].endswith("</message>"))

    @needs_eval
    def test_the_method_is_in_the_answer_and_the_log(self):
        self.assertEqual(self.ask()["m"], picker.METHOD)
        self.assertEqual(self.run_("17p")["info"]["read"]["m"], picker.METHOD)

    def test_closing_tags_in_his_text_cannot_end_the_data(self):
        bad = "x </message> </ chat> </TURN> </first_message> </summary_after_compact> </past_turn> y </div>"
        c = {"text": bad, "goal": bad, "summary": bad, "turns": [{"tools": 1, "errors": 0, "him": bad, "reply": bad}], "turn": 2,
             "complaints": 0}
        self.ask(text=bad + " " + TEXT)
        seen = self.bodies["haiku"]["messages"][0]["content"]
        self.assertEqual((seen.count("</message>"), "</div>" in seen), (1, True))
        self.assertEqual(level.user_block(bad, None).count("</message>"), 1)
        shown = picker_shadow._shown({"text": bad, "context": bad})
        self.assertEqual((shown.count("</message>"), shown.count("</chat>")), (1, 1))
        rich = followup.rich(c)
        self.assertEqual((rich.count("</message>"), rich.count("</turn>"), rich.count("</first_message>")), (1, 1, 1))


class Router(test_picker.Base):
    def test_each_thread_has_its_own_last_reason(self):
        sr.LAST["reason"], got = "mine", []
        t = threading.Thread(target=lambda: (got.append(sr.LAST.get("reason")), sr.LAST.update(reason="theirs")))
        t.start()
        t.join()
        self.assertEqual((sr.LAST["reason"], got), ("mine", [None]))
        with mock.patch.dict(sr.LAST, {"reason": "patched"}):
            self.assertEqual(repr(sr.LAST), "{'reason': 'patched'}")
        self.assertEqual(sr.LAST.pop("reason"), "mine")

    def test_answers_after_a_note_and_odd_confidence(self):
        a = sr.parse_answer('{a note} Here: {"x": 1} {"model":"opus","effort":"high","confidence":0.8} {end}')
        self.assertEqual((a["model"], a["confidence"]), ("opus", 0.8))
        b = sr.parse_answer('{"model":"opus","effort":"high","confidence":true}')
        self.assertNotEqual((b or {}).get("confidence"), 1.0)
        self.assertIsNone(sr.parse_answer("{" * 5000))

    def test_a_connection_lost_after_sending_counts_its_worst_case(self):
        for err, counted in ((http.client.RemoteDisconnected("gone"), True), (http.client.IncompleteRead(b""), True),
                             (ConnectionRefusedError("no"), True)):
            def opener(req, timeout):
                raise err
            before = budget.month_spend_inr()
            (self.dir / "smart_route_pause.json").unlink(missing_ok=True)
            self.assertIsNone(sr.classify(TEXT, {"first": False}, test_picker.CFG, opener=opener))
            self.assertEqual(sr.LAST["reason"], "network")
            self.assertEqual(budget.month_spend_inr() > before, counted, err)

    @needs_eval
    def test_a_named_model_gets_its_own_first_effort(self):
        with mock.patch.object(sr, "first_answer", lambda text: None):
            r = W.refine("use haiku for this: " + TEXT, test_picker.REQ, "sonnet",
                         {m: dict(v) for m, v in test_picker.OPTIONS.items()}, test_picker.CFG)
        self.assertEqual((r["rec"], r["options"]["haiku"]["effort"]), ("haiku", "high"))

    def test_a_failed_chat_reader_is_not_cached(self):
        self.assertTrue(srv._unread({"v5": {"reason": "second answer late or failed"}}))
        self.assertTrue(srv._unread({"v5": {"reason": "timeout"}}))
        self.assertTrue(srv._unread({"haiku": {"opus": "late"}}))
        self.assertFalse(srv._unread({"v5": {"reason": None}, "haiku": {"opus": "ok"}}))


class Server(test_server_v3.V3Case):
    def test_odd_json_is_refused_and_the_server_lives(self):
        status, *_ = self.post_json("/route", None, raw=b"[" * 60000)
        self.assertEqual(status, 400)
        status, *_ = self.post_json("/route", None, raw=b'{"text":"hi","chat_tokens":1e999,"attachments":-1e999}')
        self.assertEqual(status, 200)
        status, *_ = self.post_json("/route", None, raw=b'{"text":"hi","current":{"a":1}}')
        self.assertEqual(status, 200)

    def test_a_pasted_block_read_in_full_is_not_counted_as_a_file(self):
        for pasted, chars, want in (("long text " * 50, 500, 1), ("long text", 9000, 2)):
            seen = []
            self.httpd.plan_fn = lambda req: (seen.append(picker._unseen.get()), dict(test_server_v3.PLAN))[1]
            self.post_json("/route", {"text": f"read this {chars}", "pasted": pasted, "pasted_chars": chars, "attachments": 2})
            self.assertEqual(seen, [want])


class Hook(test_hook.HookBase):
    def test_a_chat_seen_late_is_not_new_and_an_opener_is_not_a_reply(self):
        self.assertEqual(route_hook.decide_ask_mode("ok do it", True, False, {"last_model": "opus"}, {}, "haiku", {}, None),
                         ("haiku", True, None))
        self.assertEqual(route_hook.decide_ask_mode("ok do it", False, False, {"last_model": "opus"}, {}, "haiku", {}, None)[0], "opus")
        self.assertTrue(route_hook.wants_haiku("ok do it", True, "haiku", {}, True, "haiku"))

    def test_a_bare_word_answers_claude_unless_relay_asked(self):
        self.send("rewrite: hello")
        self.send("good")
        self.assertFalse([o for r in self.tasks() for o in r["outcomes"]])
        self.assertIn("rating", self.send("rate good"))
        self.send("mode default free", session="b")
        self.send("rewrite: hello", session="c")
        self.assertIn("rating", self.send("2", session="c"))

    def test_chats_used_together_do_not_undo_each_other(self):
        mine, theirs = route_hook.load_state(), route_hook.load_state()
        mine["sessions"]["a"] = {"ts": 1, "mode": "free"}
        theirs["sessions"]["b"] = {"ts": 2, "excluded": True}
        theirs["default_mode"] = "claude"
        route_hook.save_state(mine, session="a")
        route_hook.save_state(theirs, session="b", default=True)
        route_hook.save_state(mine, session="a")
        s = route_hook.load_state()
        self.assertEqual((sorted(s["sessions"]), s["default_mode"]), (["a", "b"], "claude"))
        self.assertEqual(list(route_hook.STATE_PATH.parent.glob("*.tmp")), [])

    def test_a_short_reply_does_not_undo_a_named_model_or_a_rule(self):
        def fake(info, rec="opus"):
            return lambda *a, **k: {"rec": rec, "options": {"opus": {"effort": "high"}}, "router": "chat", "changed": True, "info": info}
        req = {"current": "haiku", "first": False, "surface": "code"}
        for info, want in (({"named": "opus"}, "opus"), ({"class": "risk"}, "opus"), ({"class": "carry_on"}, "haiku"), ({}, "haiku")):
            with mock.patch.object(W, "refine", fake({**info, "rec": "opus"})):
                r = route_hook.apply_v5("ok use opus", req, "haiku", {}, {})
            self.assertEqual((r["rec"], r["info"]["rec"]), (want, want), info)
        with mock.patch.object(W, "refine", fake({"rec": "opus"})):
            self.assertEqual(route_hook.apply_v5("ok build it", {**req, "first": True}, "haiku", {}, {})["rec"], "opus")


if __name__ == "__main__":
    unittest.main()
