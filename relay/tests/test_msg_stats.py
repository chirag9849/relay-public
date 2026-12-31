"""Tests for msg_stats.py: per-message stats for the Relay page (his ask, 28 Nov 16:50).

Each logged Code tab message is matched to its turn in the chat file; Relay's pick is set against the model that
answered (accuracy, and usage priced on both). No network and no API call.
Run from relay/: python -m unittest tests.test_msg_stats -v
"""
from __future__ import annotations

import json
import unittest
from unittest import mock

from tests.test_judge import NOW, Base, line  # noqa: E402

import judge  # noqa: E402
import msg_stats  # noqa: E402

USAGE = {"input_tokens": 3000, "cache_read_input_tokens": 40000, "cache_creation_input_tokens": 2000,
         "output_tokens": 800}


def asst(text=None, model="claude-opus-5-5", mid="m1", tools=()):
    content = [{"type": "tool_use", "id": f"{mid}{i}", "name": t, "input": {}} for i, t in enumerate(tools)]
    if text:
        content.append({"type": "text", "text": text})
    return json.dumps({"type": "assistant", "message": {"id": mid, "role": "assistant", "model": model,
                                                         "content": content, "usage": USAGE}})


def tool_result(i):
    return line("user", [{"type": "tool_result", "tool_use_id": f"x{i}", "content": "ok"}])


class MsgStatsBase(Base):
    def setUp(self):
        super().setUp()
        self.projects = self.dir / "projects"
        (self.projects / "E--proj").mkdir(parents=True)

    def chat(self, session, turns):
        """turns: list of (prompt, model, answer, tools)."""
        rows = []
        for n, (prompt, model, answer, tools) in enumerate(turns):
            rows.append(line("user", prompt))
            for i, t in enumerate(tools):
                rows.append(asst(model=model, mid=f"{session}{n}t{i}", tools=(t,)))
                rows.append(tool_result(i))
            rows.append(asst(answer, model=model, mid=f"{session}{n}a"))
        (self.projects / "E--proj" / f"{session}.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")

    def log(self, session, prompt, pick, category="explain_concept", sensitive=False):
        """pick = what he was shown (tasks.routed_to; None = not recorded). suggested is something else on purpose:
        learning.recommend()'s target is not what he saw."""
        task = self.learn.log_task("claude-code", category, "claude", "ask", prompt, session=session,
                                   sensitive=sensitive)
        if pick:
            self.learn.update_task(task, routed_to=pick)
        return task

    def build(self):
        return msg_stats.build(self.dir, self.learn, projects=self.projects, now=NOW, since=0)

    def row(self, rows, task):
        return next(r for r in rows if r["task"] == task)


class MatchTests(MsgStatsBase):
    def test_each_message_matched_to_its_own_turn(self):
        self.chat("s1", [("Explain the cache rule in two lines", "claude-opus-5-5", "First answer.", ()),
                         ("Now explain the judge", "claude-sonnet-5-5", "Second answer.", ())])
        t1 = self.log("s1", "Explain the cache rule in two lines", "opus")
        t2 = self.log("s1", "Now explain the judge", "sonnet")
        rows = self.build()["rows"]
        self.assertEqual(self.row(rows, t1)["used"], "opus")
        self.assertEqual(self.row(rows, t2)["used"], "sonnet")

    def queued(self, session, prompt, answer, model="claude-opus-5-5", mid="late"):
        p = self.projects / "E--proj" / f"{session}.jsonl"
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "attachment", "attachment": {"type": "queued_command", "commandMode": "prompt",
                                                                     "prompt": prompt}}) + "\n")
            f.write(asst(answer, model=model, mid=mid) + "\n")

    def test_message_sent_mid_turn_joins_that_turn(self):
        # a message sent while Claude works (a queued_command attachment) is part of the same job, not a new turn:
        # judging the first half alone saw an unfinished reply (28 Nov 17:05)
        self.chat("s1", [("Explain the cache rule in two lines", "claude-opus-5-5", "First answer.", ())])
        self.queued("s1", "Also upload it to a folder", "Uploaded.")
        tl = msg_stats.turns((self.projects / "E--proj" / "s1.jsonl").read_bytes())
        self.assertEqual(len(tl), 1)
        self.assertEqual(tl[0]["prompts"], ["Explain the cache rule in two lines", "Also upload it to a folder"])
        t1 = self.log("s1", "Explain the cache rule in two lines", "opus")
        t2 = self.log("s1", "Also upload it to a folder", "haiku")
        rows = self.build()["rows"]
        self.assertEqual((self.row(rows, t1)["used"], self.row(rows, t2)["used"]), ("opus", "opus"))
        # the job's cost is split between its messages, not counted twice
        self.assertAlmostEqual(self.row(rows, t1)["used_cost"] + self.row(rows, t2)["used_cost"],
                               msg_stats.price("opus", tl[0]["requests"]), places=5)

    def test_a_scan_that_fails_is_read_again_from_the_start(self):
        chat = self.projects / "E--proj" / "s1.jsonl"
        chat.write_text(line("user", "hi there") + "\n", encoding="utf-8")   # shorter than the 200 byte mark
        msg_stats._chat(chat)
        self.queued("s1", "x" * 500, "Uploaded.")
        with mock.patch.object(msg_stats.json, "loads", side_effect=[{}, OSError("gone")]), self.assertRaises(OSError):
            msg_stats._chat(chat)
        got = msg_stats._chat(chat)
        self.assertEqual(got["turns"], msg_stats.turns(chat.read_bytes()))
        self.assertIs(msg_stats._CHATS[chat], got)

    def test_a_pass_reads_only_what_is_new(self):
        """28 Dec 2026: every pass read every chat whole, once per message, and held them all in memory (2 GB)."""
        turn = ("Explain the cache rule in two lines", "claude-opus-5-5", "First answer.", ())
        self.chat("s1", [turn, ("Now explain the judge", "claude-sonnet-5-5", "Second answer.", ())])
        t1, t2 = self.log("s1", turn[0], None), self.log("s1", "Now explain the judge", None)
        first = self.build()["rows"]
        chat = self.projects / "E--proj" / "s1.jsonl"
        with mock.patch("builtins.open", side_effect=AssertionError("read again")):
            self.assertIs(msg_stats._chat(chat), msg_stats._CHATS[chat])
        self.assertEqual(self.build()["rows"], first)

        size = chat.stat().st_size
        self.queued("s1", "Also upload it to a folder", "Uploaded.", model="claude-sonnet-5-5")
        with chat.open("a", encoding="utf-8") as f:
            f.write('{"type": "user", "mess')                      # a line the app is still writing
        t3 = self.log("s1", "Also upload it to a folder", None)
        with mock.patch.object(msg_stats.json, "loads", wraps=json.loads) as parsed:
            got = msg_stats._chat(chat)
        self.assertEqual(parsed.call_count, 3)
        self.assertEqual((got["pos"] > size, got["turns"][-1]["end"]), (True, chat.stat().st_size))
        self.assertFalse([v for v in got.values() if isinstance(v, bytes) and len(v) > 200])      # no chat text is held
        rows = self.build()["rows"]
        self.assertEqual([self.row(rows, t)["used"] for t in (t1, t2, t3)], ["opus", "sonnet", "sonnet"])

        self.chat("s1", [turn])                                    # written anew, shorter: read from the start
        self.assertEqual(len(msg_stats._chat(chat)["turns"]), 1)

    def test_a_pass_opens_the_database_once(self):
        self.chat("s1", [("Explain the cache rule in two lines", "claude-opus-5-5", "First answer.", ())])
        for _ in range(5):
            self.log("s1", "Explain the cache rule in two lines", None)
        with mock.patch.object(self.learn, "_connect", wraps=self.learn._connect) as opened:
            self.build()
        self.assertEqual(opened.call_count, 1)

    def test_a_helpers_prompt_does_not_start_a_new_job(self):
        # a sidechain line is a helper's own work, as in judge.read_turn: it must not cut the real job short
        self.chat("s1", [("Explain the cache rule in two lines", "claude-opus-5-5", "First answer.", ())])
        p = self.projects / "E--proj" / "s1.jsonl"
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "isSidechain": True,
                                "message": {"role": "user", "content": "Search the repo for the cache rule"}}) + "\n")
            f.write(json.dumps({"type": "attachment", "isSidechain": True,
                                "attachment": {"type": "queued_command", "prompt": "helper note"}}) + "\n")
        tl = msg_stats.turns(p.read_bytes())
        self.assertEqual(len(tl), 1)
        self.assertEqual(tl[0]["prompts"], ["Explain the cache rule in two lines"])
        self.assertEqual(tl[0]["end"], p.stat().st_size)

    def test_spacing_differences_still_match(self):
        self.chat("s1", [("Schedule it for 5:20 a.m.\n\nwhen my  thing resets", "claude-opus-5-5", "Done.", ())])
        t = self.log("s1", "Schedule it for 5:20 a.m. when my thing resets", "opus")
        self.assertEqual(self.row(self.build()["rows"], t)["used"], "opus")

    def test_unmatched_message_is_unknown_with_no_costs(self):
        t = self.log("gone", "a chat file that does not exist", "sonnet")
        r = self.row(self.build()["rows"], t)
        self.assertEqual((r["used"], r["verdict"], r["used_cost"], r["pick_cost"]), (None, "unknown", 0.0, 0.0))

    def test_cost_priced_on_both_models(self):
        self.chat("s1", [("Explain the cache rule in two lines", "claude-opus-5-5", "Answer.", ())])
        t = self.log("s1", "Explain the cache rule in two lines", "haiku")
        r = self.row(self.build()["rows"], t)
        self.assertGreater(r["used_cost"], 0)
        self.assertLess(r["pick_cost"], r["used_cost"] / 5)      # Haiku is far cheaper than Opus
        self.assertIn("pick_reread", r)                             # the switch's re-read, kept apart

    def test_reread_prices_the_first_cache_read_as_a_write(self):
        reqs = {"a": {"input_tokens": 10, "cache_read_input_tokens": 100_000, "output_tokens": 5},
                "b": {"input_tokens": 10, "cache_read_input_tokens": 200_000, "output_tokens": 5}}
        p = msg_stats.turn_cost.prices("sonnet", 100_010)
        self.assertAlmostEqual(msg_stats.reread("sonnet", reqs), 100_000 * (p["write"] - p["read"]) / 1e6, places=5)
        self.assertEqual(msg_stats.reread("sonnet", {"a": {"input_tokens": 10}}), 0.0)
        self.assertEqual(msg_stats.reread("sonnet", {}), 0.0)


class VerdictTests(MsgStatsBase):
    def test_pick_stronger_than_used_is_right_without_a_call(self):
        self.chat("s1", [("Explain the cache rule in two lines", "claude-sonnet-5-5", "Answer.", ())])
        t = self.log("s1", "Explain the cache rule in two lines", "opus")
        self.assertEqual(self.row(self.build()["rows"], t)["verdict"], "right")

    def test_opus_pick_on_opus_is_right_without_a_call(self):
        self.chat("s1", [("Explain the cache rule in two lines", "claude-opus-5-5", "Answer.", ())])
        t = self.log("s1", "Explain the cache rule in two lines", "opus")
        self.assertEqual(self.row(self.build()["rows"], t)["verdict"], "right")

    def test_a_fable_answered_turn_is_unknown_and_does_not_stop_the_stats(self):
        # Fable is not in RANK: build() raised KeyError, so msg_stats.json was never written again (bug hunt 1)
        self.chat("s1", [("Explain the cache rule in two lines", "claude-fable-5-2", "Answer.", ())])
        self.chat("s2", [("Now explain the judge", "claude-sonnet-5-5", "Second answer.", ())])
        t1 = self.log("s1", "Explain the cache rule in two lines", "opus")
        t2 = self.log("s2", "Now explain the judge", "opus")
        rows = self.build()["rows"]
        r1 = self.row(rows, t1)
        self.assertEqual((r1["used"], r1["verdict"]), ("fable", "unknown"))
        self.assertGreater(r1["used_cost"], 0)
        self.assertEqual(self.row(rows, t2)["verdict"], "right")      # the other rows are still worked out

    def test_weaker_pick_on_a_turn_that_changed_things_is_unknown_and_buys_nothing(self):
        # the pick never ran and a replay cannot redo edits, so nothing can be claimed about it
        self.chat("s1", [("Fix the parser and run the tests", "claude-opus-5-5", "Done.", ("Read", "Edit", "Bash"))])
        t = self.log("s1", "Fix the parser and run the tests", "sonnet")
        self.assertEqual(self.row(self.build()["rows"], t)["verdict"], "unknown")
        self.assertEqual(self.outcomes(), [])

    def test_old_estimates_are_still_read(self):
        self.chat("s1", [("Fix the parser and run the tests", "claude-opus-5-5", "Done.", ("Read", "Edit", "Bash"))])
        t = self.log("s1", "Fix the parser and run the tests", "sonnet", category="coding_agentic")
        self.learn.record_outcome(t, "estimate", "claude_better", candidate="sonnet")
        self.assertEqual(self.build()["rows"][0]["verdict"], "wrong")

class ShownPickRowTests(MsgStatsBase):
    PROMPT = "Explain the cache rule in two lines"

    def test_no_recorded_pick_says_pick_unknown_and_buys_nothing(self):
        self.chat("s1", [(self.PROMPT, "claude-opus-5-5", "Answer.", ())])
        t = self.log("s1", self.PROMPT, None)                  # suggested is set; he was never shown it
        r = self.row(self.build()["rows"], t)
        self.assertEqual((r["pick"], r["verdict"], r["used"], r["pick_cost"]), (None, "pick unknown", "opus", 0.0))
        self.assertGreater(r["used_cost"], 0)

    def route(self, task, **row):
        with open(self.dir / "v5_routes.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": NOW - 20, "task": task, "surface": "code", **row}) + chr(10))

    def test_a_pick_worked_out_at_send_time_counts_but_is_marked_unseen(self):
        """He was shown nothing, yet Relay had picked before the reply ran: scored for accuracy, never "used Relay"."""
        self.chat("s1", [(self.PROMPT, "claude-sonnet-5-5", "Answer.", ())])
        t = self.log("s1", self.PROMPT, None)
        self.route(t, rec="sonnet", v5_model="sonnet")
        self.route(t, rec="opus", v5_model="sonnet")             # the newest route of a task is the one
        r = self.row(self.build()["rows"], t)
        self.assertEqual((r["pick"], r["verdict"], r["seen"]), ("opus", "right", False))
        self.assertNotIn("followed", r)

    def test_a_shown_pick_wins_and_an_old_route_row_gives_no_pick(self):
        self.chat("s1", [(self.PROMPT, "claude-sonnet-5-5", "Answer.", ())])
        t = self.log("s1", self.PROMPT, None)
        self.route(t, v5_model="opus")                           # written before "rec" was logged: never backfilled
        self.assertEqual(self.row(self.build()["rows"], t)["verdict"], "pick unknown")
        self.route(t, rec="haiku")
        judge.note_shown(self.dir, self.PROMPT, "opus", "code", NOW - 20)
        r = self.row(self.build()["rows"], t)
        self.assertEqual((r["pick"], r.get("seen")), ("opus", None))
        self.assertIn("followed", r)

    def test_the_suggested_effort_is_read_under_the_final_pick(self):
        """A route's effort belongs to rec (or kept_model), not v5_model (bug found 4 Dec 2026: v5 said Haiku, the class
        rule made it Sonnet medium, he ran Sonnet max; keyed by v5_model the effort was lost and "followed" said yes)."""
        self.route(5, v5_model="haiku", rec="sonnet", effort="medium")
        self.route(6, v5_model="opus", rec="sonnet", kept_model="sonnet", effort="high")
        self.route(7, v5_model="sonnet")                        # an old row with no rec: still read under v5_model
        got = msg_stats._route_efforts(self.dir)
        self.assertEqual((got.get((5, "sonnet")), got.get((6, "sonnet")), got.get((7, "sonnet"))),
                         ("medium", "high", None))
        self.assertNotIn((5, "haiku"), got)
        self.assertFalse(msg_stats.followed("sonnet", got[(5, "sonnet")], "sonnet", "max"))   # 3 steps away
        self.assertTrue(msg_stats.followed("sonnet", got[(5, "sonnet")], "sonnet", "high"))   # 1 step

    def test_the_chip_answer_is_the_pick(self):
        self.chat("s1", [(self.PROMPT, "claude-sonnet-5-5", "Answer.", ())])
        t = self.log("s1", self.PROMPT, None)
        judge.note_shown(self.dir, self.PROMPT, "opus", "code", NOW - 20)
        r = self.row(self.build()["rows"], t)
        self.assertEqual((r["pick"], r["verdict"]), ("opus", "right"))


class UsedVerdictTests(MsgStatsBase):
    def test_a_check_of_the_model_that_ran_shows_apart_when_the_pick_is_unknown(self):
        self.chat("s1", [("Explain the cache rule in two lines", "claude-sonnet-5-5", "Answer.", ())])
        t = self.log("s1", "Explain the cache rule in two lines", None)
        self.learn.record_outcome(t, "outcome", "bad", candidate="sonnet")
        r = self.row(self.build()["rows"], t)
        self.assertEqual((r["pick"], r["verdict"], r["used_verdict"]), (None, "pick unknown", "bad"))


class OutputTests(MsgStatsBase):
    def test_rows_that_leave_the_newest_window_are_kept(self):
        """The page counts every message since the new version, so only judging is limited to the newest ones."""
        self.chat("s1", [("Explain the cache rule in two lines", "claude-sonnet-5-5", "Answer one.", ()),
                         ("Explain the judge in two lines", "claude-sonnet-5-5", "Answer two.", ())])
        t1 = self.log("s1", "Explain the cache rule in two lines", "opus")
        msg_stats.write(self.dir, self.build())
        t2 = self.log("s1", "Explain the judge in two lines", "opus")
        with mock.patch.object(msg_stats, "LIMIT_ROWS", 1):
            msg_stats.write(self.dir, self.build())
            rows = self.build()["rows"]
        self.assertEqual([r["task"] for r in rows], [t1, t2])
        self.assertEqual(self.row(rows, t1)["verdict"], "right")

    def test_writes_the_file_the_stats_page_reads(self):
        self.chat("s1", [("Explain the cache rule in two lines", "claude-sonnet-5-5", "Answer.", ())])
        self.log("s1", "Explain the cache rule in two lines", "opus")
        msg_stats.write(self.dir, self.build())
        d = json.loads((self.dir / "msg_stats.json").read_text(encoding="utf-8"))
        self.assertEqual(set(d["rows"][0]), {"task", "ts", "pick", "used", "verdict", "used_cost", "pick_cost",
                                             "pick_reread", "pick_effort", "used_effort", "followed", "basis"})
        self.assertEqual(d["rows"][0]["basis"], "rule")                    # Opus picked, Sonnet ran: right by rule
        self.assertNotIn("cache rule", json.dumps(d))                       # never any message text


class BasisTests(unittest.TestCase):
    """basis and the tested accuracy (4 Dec 2026): rule-rights can never be wrong, so they are counted apart."""

    def test_each_kind_of_row(self):
        cases = [("opus", "sonnet", "right", "rule"), ("opus", "opus", "right", "rule"), ("sonnet", "haiku", "right", "rule"),
                 ("sonnet", "opus", "right", "tested"), ("haiku", "haiku", "wrong", "tested"),
                 ("sonnet", "sonnet", "right", "tested"), ("opus", "fable", "unknown", None),
                 ("sonnet", "opus", "pending", None), (None, "opus", "pick unknown", None)]
        for pick, used, verdict, basis in cases:
            with self.subTest(pick=pick, used=used):
                row = {"pick": pick, "used": used, "verdict": verdict}
                msg_stats._note_basis(row)
                self.assertEqual(row.get("basis"), basis)

    def test_accuracy_splits_the_tested_part_and_reads_old_rows(self):
        rows = ([{"pick": "opus", "used": "sonnet", "verdict": "right", "basis": "rule"}] * 78
                + [{"pick": "sonnet", "used": "opus", "verdict": "right", "basis": "tested"}] * 14
                + [{"pick": "sonnet", "used": "opus", "verdict": "right"}]          # written before basis existed
                + [{"pick": "haiku", "used": "sonnet", "verdict": "wrong"}] * 4
                + [{"pick": "sonnet", "used": "opus", "verdict": "pending"}] * 69)
        got = msg_stats.accuracy(rows)
        self.assertEqual(got["all"], [93, 97])
        self.assertEqual(got["tested"], [15, 19, 57, 91])

    def test_wilson_edges(self):
        self.assertEqual(msg_stats.wilson(0, 0), (0, 100))
        self.assertEqual(msg_stats.wilson(5, 5)[1], 100)
        self.assertEqual(msg_stats.wilson(0, 5)[0], 0)
        lo, hi = msg_stats.wilson(50, 100)
        self.assertTrue(lo < 50 < hi)


class ClickedTests(MsgStatsBase):
    """A row says "clicked" when he clicked any Relay choice for that message (owner, 28 Nov)."""

    def setUp(self):
        super().setUp()
        self.chat("s1", [("Explain the cache rule in two lines", "claude-sonnet-5-5", "Answer one.", ()),
                         ("Explain the judge in two lines", "claude-sonnet-5-5", "Answer two.", ())])
        self.t1 = self.log("s1", "Explain the cache rule in two lines", "opus")
        self.t2 = self.log("s1", "Explain the judge in two lines", "opus")
        for task, ts in ((self.t1, NOW - 5000), (self.t2, NOW - 4000)):
            self.learn._exec("UPDATE tasks SET ts=? WHERE id=?", (ts, task))

    def events(self, *rows, pending=()):
        (self.dir / "mod_events.log").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        folder = self.dir / "mod_events"
        folder.mkdir(exist_ok=True)
        for i, r in enumerate(pending):
            (folder / f"ext-{i}.json").write_text(json.dumps(r), encoding="utf-8")

    def clicked(self):
        return [r["task"] for r in self.build()["rows"] if r.get("clicked")]

    def test_no_events_means_nothing_was_clicked(self):
        self.assertEqual(self.clicked(), [])

    def test_a_click_that_names_the_task_marks_it_whatever_model_ran(self):
        self.events({"event": "choice", "choice": "picked", "task": self.t2, "ts": NOW - 3000})
        self.assertEqual(self.clicked(), [self.t2])

    def test_a_chip_click_belongs_to_the_next_message_on_that_surface(self):
        self.events({"event": "picked", "surface": "code", "model": "haiku", "ts": NOW - 4030})
        self.assertEqual(self.clicked(), [self.t2])

    def test_pending_event_files_count_too(self):
        self.events(pending=[{"event": "split_added", "surface": "code", "ts": NOW - 5010}])
        self.assertEqual(self.clicked(), [self.t1])

    def test_shown_ratings_an_undo_and_another_surface_are_not_clicks(self):
        self.events({"event": "shown", "surface": "code", "ts": NOW - 4010},
                    {"event": "rating", "surface": "code", "ts": NOW - 4010},
                    {"event": "dismissed", "task": self.t2, "ts": NOW - 3990},
                    {"event": "failed", "surface": "code", "value": "undo", "ts": NOW - 4010},
                    {"event": "switched", "surface": "desktop", "ts": NOW - 4010},
                    {"event": "switched", "surface": "extension", "ts": NOW - 4010})
        self.assertEqual(self.clicked(), [])

    def test_a_click_long_before_the_message_is_not_its_click(self):
        self.events({"event": "switched", "surface": "code", "ts": NOW - 4000 - 1000})
        self.assertNotIn(self.t2, self.clicked())

    def test_a_failed_switch_after_his_click_still_counts(self):
        self.events({"event": "failed", "surface": "code", "value": "click", "ts": NOW - 5010})
        self.assertEqual(self.clicked(), [self.t1])

    def test_an_event_from_another_session_is_not_matched(self):
        self.events({"event": "switched", "surface": "code", "session": "other", "ts": NOW - 4010})
        self.assertEqual(self.clicked(), [])

    def test_chat_rows_take_their_clicks_from_their_own_surface(self):
        web = self.learn.log_task("chat-web", "debugging", "sonnet", "ask", "")
        desk = self.learn.log_task("chat-desktop", "debugging", "sonnet", "ask", "")
        for task, ts in ((web, NOW - 2000), (desk, NOW - 1000)):
            self.learn._exec("UPDATE tasks SET ts=?, routed_to='sonnet', model='sonnet' WHERE id=?", (ts, task))
        self.events({"event": "switched", "surface": "extension", "ts": NOW - 2040},
                    {"event": "switched", "surface": "desktop", "ts": NOW - 1040})
        self.assertEqual(sorted(self.clicked()), sorted([web, desk]))


if __name__ == "__main__":
    unittest.main()
