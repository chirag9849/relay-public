"""The points where the 5.2 branches meet (join of 4 Dec 2026). Made-up text, temp folders, no network, no key.

  1. a pick printed in the `claude` terminal is recorded as shown (terminal.py state -> pick_record, source "terminal");
  2. the terminal line gives the Fable suggestion's own reason;
  3. a bad mark written through the MCP `feedback` tool is not his own mark for the Fable pick's first source;
  4. the extension's chat id reaches the route request only as a 64-character hash, and separates the route cache.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
RELAY_DIR = HERE.parent
sys.path.insert(0, str(RELAY_DIR))
sys.path.insert(0, str(RELAY_DIR / "hooks"))

import chat_capture  # noqa: E402
import choices  # noqa: E402
import fable_pick  # noqa: E402
import learning  # noqa: E402
import mcp_server  # noqa: E402
import pick_record  # noqa: E402
import route_hook  # noqa: E402
import terminal  # noqa: E402
from tests.test_server_v4 import V4Case  # noqa: E402

NOW = 1_800_000_000.0
ON = {"router_v5": {"fable_pick": True}, "api_budget": {"inr_per_usd": 88}}
OPUS_HIGH = {"haiku": {"conf": 0.40, "effort": "low"}, "sonnet": {"conf": 0.60, "effort": "medium"},
             "opus": {"conf": 0.92, "effort": "high"}}
TEXT = "refactor the payment retry module so the queue drains in order and add tests for it"


class TerminalPickIsShown(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-join-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.cfg = {"learning": {"shadow_until": "2000-01-01"}}
        for p in (mock.patch.object(route_hook, "DATA_DIR", self.dir),
                  mock.patch.object(route_hook, "_config", lambda: self.cfg)):
            p.start()
            self.addCleanup(p.stop)
        self.learn = learning.Learning(self.dir / "learning.db", config=self.cfg)

    def task(self):
        return self.learn.log_task("claude-code", "coding_agentic", "opus", "ask", "", session="s1")

    def state(self, task, **kw):
        body = {"ts": NOW, "task": task, "model": "sonnet", "effort": "high", "why": "this is debugging",
                "current": "opus", "cost": "", "line": "Relay: Sonnet, high effort.", "surface": "terminal",
                "seen": True, **kw}
        terminal.save_state("s1", body, base=self.dir)

    def record(self, prompt="fix the failing queue test please"):
        return route_hook.record_terminal_pick({"prompt": prompt, "session_id": "s1"})

    def test_a_line_on_screen_is_recorded_as_shown_with_its_surface(self):
        t = self.task()
        self.state(t)
        self.assertTrue(self.record())
        row = pick_record.get(self.learn, t)
        self.assertEqual((row["pick"], row["effort"], bool(row["shown"]), row["source"], row["surface"]),
                         ("sonnet", "high", True, "terminal", "terminal"))

    def test_it_replaces_the_hooks_unshown_row_and_is_not_undone_by_a_later_unshown_one(self):
        t = self.task()
        pick_record.record(self.learn, t, "code", "sonnet", "high", False, "computed")
        self.state(t)
        self.assertTrue(self.record())
        self.assertFalse(pick_record.record(self.learn, t, "code", "opus", None, False, "computed"))
        row = pick_record.get(self.learn, t)
        self.assertEqual((row["pick"], bool(row["shown"]), row["source"]), ("sonnet", True, "terminal"))

    def test_a_line_that_was_only_saved_for_the_status_line_is_not_a_shown_pick(self):
        t = self.task()
        self.state(t, seen=False, surface="code")           # the desktop app: saved, not printed
        self.assertFalse(self.record())
        self.assertIsNone(pick_record.get(self.learn, t))

    def test_nothing_is_recorded_without_a_task_a_model_or_a_state_file(self):
        self.assertFalse(self.record())                     # no state file
        t = self.task()
        self.state(None)
        self.assertFalse(self.record())
        self.state(t, model=None)                           # "stay on your model": no pick was offered
        self.assertFalse(self.record())
        self.state(t, model="fable")                        # rule 221: learning rows keep the three-model pick
        self.assertFalse(self.record())
        self.assertIsNone(pick_record.get(self.learn, t))

    def test_a_test_message_is_never_recorded(self):
        t = self.task()
        self.state(t)
        self.assertFalse(self.record("[relay-test] fix the failing queue test please"))
        self.assertIsNone(pick_record.get(self.learn, t))

    def test_terminal_is_a_known_source_and_counts_in_health(self):
        self.assertIn("terminal", pick_record.SOURCES)
        t = self.task()
        self.state(t)
        self.record()
        self.assertEqual(pick_record.get(self.learn, t)["source"], "terminal")   # not downgraded to "unseen"

    def test_never_raises_on_a_broken_state_file(self):
        (self.dir / terminal.DIR_NAME).mkdir(parents=True, exist_ok=True)
        (self.dir / terminal.DIR_NAME / "s1.json").write_text("{not json", encoding="utf-8")
        self.assertFalse(self.record())
        self.assertFalse(route_hook.record_terminal_pick({}))


class FableReasonInTheTerminal(unittest.TestCase):
    def test_the_fable_options_own_reason_is_printed_whole(self):
        why = ("Opus at High was tried in this chat and you marked it bad. Fable costs about Rs 9.1 here against "
               "Rs 4.2 on Opus")
        plan = {"model": "fable", "why": "this is debugging",
                "options": {"opus": {"effort": "high"}, "fable": {"effort": "high", "why": why}}}
        line = terminal.pick_line(plan, "opus", "high")
        self.assertIn("Relay: Fable, high effort (" + why + ").", line)
        self.assertNotIn("this is debugging", line)
        self.assertIn("/model, pick Fable, press s", line)

    def test_every_other_pick_keeps_the_turns_reason(self):
        plan = {"model": "sonnet", "why": "this is debugging", "options": {"sonnet": {"effort": "high"}}}
        self.assertIn("(this is debugging)", terminal.pick_line(plan, "opus", "high"))


class McpMarkIsNotHisOwn(unittest.TestCase):
    """Rule 221, first source: only his own mark. The model calls the MCP feedback tool, so its row is not proof."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-join-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.learn = learning.Learning(self.dir / "learning.db", clock=lambda: NOW)
        self.key = "chat:" + chat_capture._hash("web", "A")

    def task(self, category="coding_agentic"):
        return self.learn.log_task("claude-code", category, "opus", "ask", "", session="s")

    def picked(self):
        req = {"text": TEXT, "typed": TEXT, "current": "opus", "surface": "extension", "first": False,
               "chat_tokens": 30_000, "chat": "A"}
        p = {"rec": "opus", "category": "coding_agentic", "v5": {},
             "grid": choices.build_grid(OPUS_HIGH, "opus", "coding_agentic", req, {}, 88.0, ratings={})}
        fable_pick.apply(p, req, ON, self.dir, now=NOW + 60)
        return [(c["model"], c["effort"]) for c in p["grid"] if c["rec"]]

    def feedback(self, task, rating="bad", note=None):
        args = {"rating": rating, "task_id": task, **({"note": note} if note is not None else {})}
        with mock.patch.object(mcp_server, "_learn", lambda: (learning, self.learn)):
            return mcp_server.tool_feedback(args, None)

    def notes(self, task):
        return [o.get("note") for r in self.learn.export_rows() if r["id"] == task for o in r["outcomes"]]

    def test_the_tool_marks_its_rows(self):
        t = self.task()
        self.assertFalse(self.feedback(t).get("isError"))
        self.feedback(t, note="he said it was wrong")
        self.assertEqual(self.notes(t), ["[mcp]", "[mcp] he said it was wrong"])
        self.assertTrue(all(n.startswith(fable_pick.MCP_NOTE) for n in self.notes(t)))

    def test_a_bad_mark_from_the_tool_does_not_bring_fable(self):
        t = self.task()
        fable_pick.note_turn(self.dir, self.key, "opus", "high", t, surface="web", now=NOW)
        self.feedback(t)
        self.assertEqual(self.picked(), [("opus", "high")])

    def test_his_own_mark_on_the_same_reply_still_does(self):
        t = self.task()
        fable_pick.note_turn(self.dir, self.key, "opus", "high", t, surface="web", now=NOW)
        self.feedback(t)
        self.learn.record_outcome(t, "user", "bad", candidate="opus")       # as the hook records his typed "bad"
        self.assertEqual(self.picked(), [("fable", "high")])

    def test_a_note_that_only_mentions_mcp_later_is_his_own(self):
        t = self.task()
        fable_pick.note_turn(self.dir, self.key, "opus", "high", t, surface="web", now=NOW)
        self.learn.record_outcome(t, "user", "bad", candidate="opus", note="typed bad, see [mcp] docs")
        self.assertEqual(self.picked(), [("fable", "high")])

    def test_own_only_is_the_only_difference(self):
        t = self.task()
        self.feedback(t)
        self.assertEqual(fable_pick._user_bad(self.dir, [t]), {t})
        self.assertEqual(fable_pick._user_bad(self.dir, [t], own_only=True), set())

    def test_a_tool_mark_still_resets_the_clean_fable_count(self):
        tasks = []
        for i in range(fable_pick.MIN_USES):
            t = self.task()
            tasks.append(t)
            fable_pick.note_turn(self.dir, f"code:u{i}", "fable", "high", t, surface="code",
                                 category="coding_agentic", now=NOW - 100 + i)
        self.assertEqual(fable_pick.clean_uses(self.dir, "coding_agentic"), fable_pick.MIN_USES)
        self.feedback(tasks[-1])                                           # that direction only makes Fable rarer
        self.assertLess(fable_pick.clean_uses(self.dir, "coding_agentic"), fable_pick.MIN_USES)


class ChatIdOnRoute(V4Case):
    HASH = "ab" * 32

    def setUp(self):
        super().setUp()
        self.seen = []
        inner = self.httpd.plan_fn
        self.httpd.plan_fn = lambda req: (self.seen.append(dict(req)), inner(req))[1]

    def route(self, **kw):
        self.httpd.route_cache.clear()
        status, _, _ = self.post_json("/route", {"text": TEXT, "first": False, "current": "opus", "chat_tokens": 30_000,
                                                 "attachments": 0, "surface": "extension", **kw})
        self.assertEqual(status, 200)
        return self.seen[-1]

    def test_a_hash_is_passed_on(self):
        self.assertEqual(self.route(chat=self.HASH).get("chat"), self.HASH)

    def test_anything_else_is_dropped(self):
        for bad in ("A", "AB" * 32, self.HASH + "0", self.HASH[:-1], "", None, 7, ["x"], {"a": 1},
                    "0123456789abcdef-0123-0123-0123-0123456789ab"):
            self.assertNotIn("chat", self.route(chat=bad), bad)
        self.assertNotIn("chat", self.route())

    def test_the_route_side_key_is_the_capture_side_key(self):
        req = self.route(chat=self.HASH)
        self.assertEqual(fable_pick._chat_key(req, self.httpd.data_dir), "chat:" + chat_capture._hash("web", self.HASH))

    def test_two_chats_do_not_share_a_cached_plan(self):
        self.httpd.route_cache.clear()
        body = {"text": TEXT, "first": False, "current": "opus", "chat_tokens": 30_000, "attachments": 0,
                "surface": "extension"}
        self.post_json("/route", {**body, "chat": self.HASH})
        self.post_json("/route", {**body, "chat": self.HASH})
        self.post_json("/route", {**body, "chat": "cd" * 32})
        self.assertEqual(len(self.httpd.route_cache), 2)


if __name__ == "__main__":
    unittest.main()
