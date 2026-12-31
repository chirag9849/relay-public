"""Tests for followup.py (the pick from the chat) and its place in router_v5_wire.refine: fakes only, no network."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import followup as F
import learning
import router_v5_wire as W
import smart_route as sr
from tests import needs_eval  # noqa: E402

CFG = {"router_v5": {"enabled": True, "code_followups": "chat", "risk": "balanced"}, "smart_router": {"enabled": True}}
REQ = {"first": False, "current": "sonnet", "chat_tokens": 90_000, "attachments": 0, "surface": "code"}
OPTIONS = {"haiku": {"conf": 0.9, "effort": "low"}, "sonnet": {"conf": 0.7, "effort": "medium"}, "opus": {"conf": 0.5, "effort": "high"}}
TEXT = "the export is still empty, please look at it once more"
DRAFT = {**REQ, "typed": TEXT, "chat_tokens": 5_000}      # what the chip asks with: nothing is sent or logged yet


def user(t, **k):
    return {"type": "user", "message": {"content": t}, **k}


def reply(t, tools=0):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": t}] + [{"type": "tool_use", "name": "Bash"}] * tools}}


CHAT = [user("build me an export page"), reply("done", 3), user([{"type": "tool_result", "is_error": True, "content": "boom"}]),
        user("<note>from the app</note>"), user("it is empty"), reply("first try", 1), reply("fixed it", 2),
        user("helper text", isSidechain=True), user("thanks, and the header"), reply("header done")]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.projects = d / "projects"
        (self.projects / "p").mkdir(parents=True)
        self.app = d / "app"
        self.chat = self.projects / "p" / "s1.jsonl"
        self.chat.write_text("\n".join(json.dumps(x, separators=(",", ":")) for x in CHAT + [user(TEXT)]), encoding="utf-8")
        self.learn = learning.Learning(d / "learning.db", config={})
        for p in (mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(d), "RELAY_NO_SMART": "0",
                                               "RELAY_APP_SESSIONS": str(self.app)}),
                  mock.patch.object(sr, "_key", return_value="fake-key"), mock.patch.object(sr, "_paused", return_value=False),
                  mock.patch.object(sr.budget, "reserve", return_value=True), mock.patch.object(sr.budget, "record"),
                  mock.patch.object(F, "PAST_PATH", d / "past.jsonl")):
            p.start()
            self.addCleanup(p.stop)
        self.sent = []
        self.addCleanup(self.tmp.cleanup)

    def log(self, text=TEXT, session="s1"):
        self.learn.log_task("claude-code", "coding_agentic", "sonnet", "ask", text, session=session)

    def app_chat(self, name, session, focused, archived=False):
        """One chat as the desktop app lists it."""
        folder = self.app / "account" / "org"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"local_{name}.json").write_text(json.dumps(
            {"cliSessionId": session, "lastFocusedAt": focused, "isArchived": archived}), encoding="utf-8")

    def ask(self, *models, text=TEXT, req=None):
        """followup.pick with these Haiku answers in turn (None = the call timed out)."""
        answers = list(models)

        def post(o, key, body, timeout, opener):
            self.sent.append(body)
            m = answers.pop(0)
            if m is None:
                return "timeout", None
            return "ok", {"content": [{"type": "text", "text": json.dumps({"model": m})}], "usage": {"input_tokens": 1000, "output_tokens": 10}}
        with mock.patch.object(sr, "_post", side_effect=post):
            return F.pick(text, req or REQ, CFG, projects=self.projects)


class Pick(Base):
    def test_quick_answer_alone_for_haiku_and_opus(self):
        self.log()
        got, why = self.ask("haiku")
        self.assertEqual((got["model"], got["stage"], why), ("sonnet", "quick_haiku", None))   # never below Sonnet
        got, _ = self.ask("opus")
        self.assertEqual((got["model"], got["conf"]["sonnet"]), ("opus", 0.60))
        self.assertEqual(len(self.sent), 2)

    def test_second_answer_can_only_raise(self):
        self.log()
        for second, model, stage in (("opus", "opus", "second_opus"), ("sonnet", "sonnet", "sonnet"), ("haiku", "sonnet", "sonnet")):
            got, why = self.ask("sonnet", second)
            self.assertEqual((got["model"], got["stage"], why), (model, stage, None))
        self.assertGreater(got["usd"], 0)

    def test_failures(self):
        self.assertEqual(self.ask("opus"), (None, "no_chat"))            # no logged message, so no chat
        self.log(session="other")
        self.assertEqual(self.ask("opus"), (None, "no_chat"))            # no transcript
        self.log()
        self.assertEqual(self.ask(None), (None, "timeout"))
        got, why = self.ask("sonnet", None)                              # the first answer stands
        self.assertEqual((got["model"], got["stage"]), ("sonnet", "sonnet"))
        self.assertIn("second answer", why)
        with mock.patch.object(sr, "_sensitive", return_value=True):
            n = len(self.sent)
            self.assertEqual(self.ask("opus"), (None, "private_chat"))
            self.assertEqual(len(self.sent), n)                          # nothing of the chat was sent

    def test_a_friends_copy_holds_back_a_private_new_message(self):
        """His copy sends it (rule 89). The friend pack sets send_private false, as its README says."""
        self.log()
        theirs = {**CFG, "router_v5": {**CFG["router_v5"], "send_private": False}}
        with mock.patch.object(sr, "_sensitive", side_effect=lambda s: s == TEXT):
            self.assertEqual(self.ask("opus")[1], None)
            n = len(self.sent)
            with mock.patch.object(sr, "_post", side_effect=AssertionError("nothing may be sent")):
                self.assertEqual(F.pick(TEXT, REQ, theirs, projects=self.projects), (None, "private_chat"))
            self.assertEqual(len(self.sent), n)

    def test_what_is_sent(self):
        F.PAST_PATH.write_text(json.dumps({"text": "the export is broken", "n_tools": 4, "errors": 1, "next": "works"}), encoding="utf-8")
        self.log()
        self.ask("sonnet", "sonnet")
        one, two = (b["messages"][0]["content"] for b in self.sent)
        self.assertIn('<turn tools="3" tool_errors="1">\nHIM: build me an export page\nCLAUDE: done', one)
        self.assertIn("CLAUDE: fixed it", one)
        self.assertIn("HIM: thanks, and the header", one)
        self.assertEqual(one.count(TEXT), 1)                             # the app had saved this message already
        self.assertNotIn("helper text", one)
        self.assertNotIn("from the app", one)
        self.assertNotIn("similar_past_turns", one)
        self.assertIn("it took 4 tool calls", two)
        self.assertEqual(self.sent[0]["output_config"]["effort"], "low")
        self.assertNotIn("thinking", self.sent[0])

    def test_long_transcript_reads_the_end_and_keeps_the_first_message(self):
        with mock.patch.object(F, "TAIL_BYTES", 300):
            c = F.read_case(self.chat, TEXT, 40)
        self.assertEqual((c["goal"], c["turn"]), ("build me an export page", 40))
        self.assertEqual(c["turns"][-1]["him"], "thanks, and the header")


    def test_a_message_sent_while_claude_worked_is_part_of_the_chat(self):
        """31 Dec 2026: 120 of 613 Code follow-ups in a week were picked without their chat; in long sessions nearly every
        message is typed while Claude works, and the app keeps those as attachments."""
        def queued(prompt, **kw):
            return json.dumps({"type": "attachment", "attachment": {"type": "queued_command", "prompt": prompt, **kw}}, separators=(",", ":"))
        with self.chat.open("a", encoding="utf-8") as f:
            f.write("\n" + "\n".join([queued("make the totals bold", commandMode="prompt"), queued([{"type": "text", "text": "and blue"}]),
                                      queued("<task-notification>a helper is done"), queued("a helper", commandMode="task-notification"),
                                      queued("an app line", isMeta=True)]) + "\n")
        c = F.read_case(self.chat, "next one", 3)
        self.assertEqual([t["him"] for t in c["turns"][-2:]], ["make the totals bold", "and blue"])


    def test_a_long_run_since_his_last_message_still_tells_the_first_message_and_the_last_reply(self):
        with self.chat.open("a", encoding="utf-8") as f:
            f.write("\n" + json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "all pages are done " * 30}]}},
                                      separators=(",", ":")) + "\n")
        with mock.patch.object(F, "TAIL_BYTES", 700):
            c = F.read_case(self.chat, TEXT, 40)
        self.assertEqual([t["him"] for t in c["turns"]], ["build me an export page"])
        self.assertIn("all pages are done", c["turns"][0]["reply"])


class ReadOnce(Base):
    """28 Dec 2026: one pick for a Code chat looked for the chat three times and read 12 MB of it each time."""

    def test_an_unchanged_chat_is_not_read_again(self):
        first = F.read_case(self.chat, TEXT, 3)
        with mock.patch.object(F, "_events", side_effect=AssertionError("read again")):
            self.assertEqual(F.read_case(self.chat, TEXT, 3), first)
        with self.chat.open("a", encoding="utf-8") as f:
            f.write("\n" + json.dumps({"type": "user", "message": {"content": "and a footer"}}, separators=(",", ":")) + "\n")
        self.assertEqual(F.read_case(self.chat, TEXT, 3)["turns"][-1]["him"], "and a footer")

    def test_the_chat_of_a_request_is_looked_up_once(self):
        self.app_chat("b", "s1", 2000)
        req = dict(DRAFT)
        with mock.patch.object(F, "focused_chat", wraps=F.focused_chat) as asked:
            self.assertEqual(F.chat_of(req, Path(self.tmp.name))[0], "s1")
            F.chat_of({**req, "chat_tokens": 5}, Path(self.tmp.name))
        self.assertEqual(asked.call_count, 1)


class Draft(Base):
    """The chip asks before he sends, so no task is logged: the chat he focused last in the app is the chat."""

    def test_a_draft_reads_the_chat_he_focused_last(self):
        self.log(text="an earlier message")
        self.app_chat("a", "another", 1000)
        self.app_chat("b", "s1", 2000)
        self.app_chat("c", "closed", 3000, archived=True)
        got, why = self.ask("opus", req=DRAFT)
        self.assertEqual((got["model"], why), ("opus", None))
        self.assertIn("HIM: thanks, and the header", self.sent[0]["messages"][0]["content"])

    def test_no_focused_chat_for_the_hook_or_an_almost_empty_screen(self):
        self.assertEqual(self.ask("opus", req=DRAFT), (None, "no_chat"))        # the app lists nothing
        self.app_chat("b", "s1", 2000)
        self.assertEqual(self.ask("opus"), (None, "no_chat"))                   # the hook only trusts its own log
        self.assertEqual(self.ask("opus", req={**DRAFT, "chat_tokens": 20}), (None, "no_chat"))   # a new chat's screen
        self.assertEqual(self.sent, [])

    def test_a_chat_deleted_while_listing_is_skipped(self):
        self.app_chat("b", "s1", 2000)
        gone = mock.Mock(**{"stat.side_effect": FileNotFoundError})
        gone.name = "local_gone.json"
        listed = F._listed
        with mock.patch.object(F, "_listed", lambda folder: [gone, *listed(folder)]):
            self.assertEqual(F.focused_chat(), "s1")

    def test_sending_the_draft_does_not_pay_again(self):
        self.app_chat("b", "s1", 2000)
        first, _ = self.ask("sonnet", "opus", req=DRAFT)
        self.log()
        got, why = self.ask()                                                    # the hook, same words, same chat
        self.assertEqual((got["model"], got["stage"], got["usd"], why), ("opus", "second_opus", 0.0, None))
        self.assertEqual((len(self.sent), sr.LAST.get("usd")), (2, 0.0))
        self.assertGreater(first["usd"], 0)

    def test_a_chat_that_moved_on_is_asked_again(self):
        self.app_chat("b", "s1", 2000)
        self.ask("opus", req=DRAFT)
        self.chat.write_text(chr(10).join(json.dumps(x, separators=(",", ":"))
                                       for x in CHAT + [reply("and one more fix", 2), user(TEXT)]), encoding="utf-8")
        self.log()
        got, _ = self.ask("sonnet", "sonnet")
        self.assertEqual((got["model"], len(self.sent)), ("sonnet", 3))


class Refine(unittest.TestCase):
    def refine(self, chat, text=TEXT, req=REQ, rag=None, rules="opus"):
        return W.refine(text, req, rules, OPTIONS, CFG, rag_fn=rag or (lambda *a: (None, "budget")), chat_fn=lambda *a: chat)

    def answer(self, stage, model):
        return {"model": model, "conf": F.CONF[stage], "stage": stage, "usd": 0.0004}, None

    @needs_eval
    def test_the_answer_wins_with_measured_chances(self):
        r = self.refine(self.answer("sonnet", "sonnet"))
        self.assertEqual((r["rec"], r["router"], r["info"]["stage"]), ("sonnet", "chat", "sonnet"))
        self.assertEqual([r["options"][m]["conf"] for m in ("haiku", "sonnet", "opus")], [0.07, 0.87, 0.98])
        r = self.refine(self.answer("quick_opus", "opus"), rules="sonnet")
        self.assertEqual((r["rec"], r["changed"], r["options"]["sonnet"]["conf"]), ("opus", True, 0.60))

    @needs_eval
    def test_openers_classes_and_named_models_are_as_before(self):
        r = self.refine(self.answer("quick_opus", "opus"), req={**REQ, "first": True}, rules="sonnet")
        self.assertEqual((r["rec"], r["router"]), ("sonnet", "v5_lr"))
        self.assertEqual(self.refine(self.answer("sonnet", "sonnet"), text="thanks a lot!")["rec"], "haiku")
        self.assertEqual(self.refine(self.answer("quick_opus", "opus"), text="use sonnet for this. fix the export")["rec"], "sonnet")

    @needs_eval
    def test_no_chat_falls_back_to_examples_then_offline(self):
        r = self.refine((None, "no_chat"), rag=lambda *a: ({"model": "sonnet", "effort": "medium"}, None))
        self.assertEqual(r["router"], "v5_rag")
        rag = mock.Mock(side_effect=AssertionError("no second paid call after a timeout"))
        r = self.refine((None, "timeout"), rag=rag)
        self.assertEqual((r["router"], r["info"]["reason"]), ("v5_lr", "timeout"))
        self.assertIn(r["rec"], ("sonnet", "opus"))     # still never Haiku

    def test_a_copy_with_no_examples_never_pays_for_the_old_call(self):
        options = {"enabled": True, "max_tokens": 50}
        with mock.patch.object(W, "similar", return_value=[]), mock.patch.object(sr, "_system_prompt", return_value="x"):
            with mock.patch.object(sr, "_opts", return_value=options), mock.patch.object(sr, "_request") as paid:
                self.assertEqual(W.rag_call(TEXT, {}, CFG, 1.0), (None, "no_shots"))
        paid.assert_not_called()


class PrivateChat(Base):
    def test_a_number_at_the_start_of_a_line_in_the_chat_is_private(self):
        chat = [user("My details:\n9876543210\nthanks"), reply("noted"), user(TEXT)]
        self.chat.write_text("\n".join(json.dumps(x, separators=(",", ":")) for x in chat), encoding="utf-8")
        self.log()
        self.assertEqual(self.ask("opus"), (None, "private_chat"))
        self.assertEqual(self.sent, [])


class PrivateFallback(Base):
    """refine() falls back to rag_call when the chat picker gives private_chat or no_chat: that call must hold back a
    private message too when send_private is false (friends), by key and by plan. His copy sends it (rule 89)."""
    PRIVATE = "my number is 9876543210, the export is still empty"

    def sent_by_refine(self, send_private, plan, text):
        cfg = {"router_v5": {**CFG["router_v5"], "send_private": send_private},
               "smart_router": {"enabled": True, "plan": plan}}
        sent = []

        def post(o, key, body, timeout, opener):
            sent.append(body)
            return "failed", None

        def ask_plan(config, body, timeout):
            sent.append(body)
            return "failed", "plan_not_ready"
        chat = lambda t, req, config: F.pick(t, req, config, projects=self.projects)
        with mock.patch.object(sr, "_post", side_effect=post), mock.patch.object(sr, "_ask_plan", side_effect=ask_plan), \
                mock.patch.object(W, "similar", return_value=['- "x" -> sonnet, low']), \
                mock.patch.object(sr, "_system_prompt", return_value="x"):
            r = W.refine(text, REQ, "sonnet", OPTIONS, cfg, chat_fn=chat)
        return sent, r["info"]["reason"]

    def test_private_message(self):
        middle = "a " * 1400 + self.PRIVATE + " b" * 1000      # cut out of what is sent, still a private message
        for logged in (False, True):                          # no_chat, then private_chat
            if logged:
                self.log(self.PRIVATE)
            for plan in (False, True):
                with self.subTest(logged=logged, plan=plan):
                    self.assertEqual(self.sent_by_refine(False, plan, self.PRIVATE), ([], "private"))
                    if not logged:
                        self.assertEqual(self.sent_by_refine(False, plan, middle), ([], "private"))
                        self.assertEqual(len(self.sent_by_refine(False, plan, TEXT)[0]), 1)     # a clean one still goes
                        self.assertIn(self.PRIVATE, self.sent_by_refine(True, plan, self.PRIVATE)[0][0]["messages"][0]["content"])


if __name__ == "__main__":
    unittest.main()
