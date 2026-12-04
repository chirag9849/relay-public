"""picker_shadow.py: the two pickers that are not switched on, worked out afterwards. Fakes only, no network, no key."""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import budget
import chat_capture
import judge
import learning
import picker
import picker_shadow as ps
import picker_stats
import server as srv
import shared_learning
import smart_route as sr
from tests.test_picker import CFG, RAW, TEXT, said

NOW = 1_800_000_000.0
LEARN = {**CFG, "judge": {"enabled": True, "inr_per_usd": 88, "window_days": 14, "window_start": "2027-01-14T00:00:00+05:30",
                          "week_total_inr": [400, 250]}}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)     # a think thread may still hold usage.db
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for p in (mock.patch.dict(os.environ, {"RELAY_DATA_DIR": tmp.name, "RELAY_NO_SMART": "0"}),
                  mock.patch("learning_switch.answered", return_value=True), mock.patch.object(ps, "_last_later", NOW),
                  mock.patch.object(budget, "CONFIG_OVERRIDE", None), mock.patch.object(sr, "_key", lambda name: "fake"),
                  mock.patch.object(sr, "_sensitive", lambda text: False), mock.patch.object(budget, "_reserved_usd", 0.0)):
            p.start()
            self.addCleanup(p.stop)
        ps._chats.clear()
        ps._tried.clear()
        ps._fails.clear()
        self.addCleanup(ps._chats.clear)
        self.addCleanup(ps._tried.clear)
        self.addCleanup(ps._fails.clear)
        self.sent, self.bodies = [], []
        self.clock(NOW)

    def clock(self, t):
        p = mock.patch.object(sr, "now_fn", lambda: t)
        p.start()
        self.addCleanup(p.stop)

    def post(self, o, key, body, timeout, opener):
        self.body = body
        self.bodies.append(body)
        if "opus" in body["model"]:
            self.sent.append("opus")
            text = said(80, 20, 3)
        elif "task" in str(body.get("output_config")) and "haiku" in str(body.get("output_config")):
            self.sent.append("haiku-new")
            text = said(60, 19, 3)
        else:
            self.sent.append("haiku-old" if "thinking" in body else "think")
            text = '{"model":"haiku","effort":"low","confidence":0.97,"category":"chat"}'
        return "ok", {"content": [{"type": "text", "text": text}], "usage": {"input_tokens": 1000, "output_tokens": 100}}

    def server(self):
        s = srv.make_server(mock.Mock(), "127.0.0.1", 0)
        self.addCleanup(s.server_close)
        s.data_dir, s._v3_config = self.dir, lambda: LEARN
        return s

    def run_once(self, plan_fn=None, config=None, **kw):
        config = config or LEARN
        fn = plan_fn or self.server().shadow_plan
        with mock.patch.object(sr, "_post", side_effect=self.post):
            return ps.run_once(self.dir, config, fn, now=NOW, **kw)

    def spent(self):
        with closing(sqlite3.connect(self.dir / "usage.db")) as con:
            return {r[0] for r in con.execute("SELECT kind FROM api_spend")}


class Forced(Base):
    def test_forced_is_for_this_thread_only_and_ends(self):
        picker.choose("17p")
        seen = []
        with picker.forced("10p"):
            t = threading.Thread(target=lambda: seen.append((picker.current(), picker.shadowing())))
            t.start()
            t.join()
            self.assertEqual((picker.current(), picker.current(self.dir), picker.shadowing()), ("10p", "10p", True))
        self.assertEqual((seen, picker.current(), picker.shadowing()), ([("17p", False)], "17p", False))

    def test_a_failed_shadow_call_never_pauses_a_real_pick(self):
        with mock.patch.object(sr, "_post", return_value=("timeout", None)), mock.patch.object(sr, "_pause", side_effect=AssertionError("paused")):
            with picker.forced("7p"):
                self.assertIsNone(sr.classify(TEXT, {"first": True}, LEARN))
            with picker.forced("17p"):
                self.assertIsNone(sr.classify(TEXT, {"first": True}, LEARN))


class Chat(Base):
    def test_the_other_two_are_worked_out_and_the_choice_and_its_costs_stay_clean(self):
        picker.choose("17p")
        ps.chat(7, TEXT, "extension", "17p", 0, NOW - 5)
        self.assertEqual(self.run_once(), 1)
        row = ps.rows(self.dir)[0]
        self.assertEqual((row["task"], row["on"], row["surface"], set(row["others"])), (7, "17p", "extension", {"7p", "10p"}))
        self.assertEqual((row["others"]["10p"]["model"], row["others"]["10p"]["asked"], row["others"]["10p"]["opus"]), ("sonnet", True, "ok"))
        self.assertEqual(row["others"]["10p"]["haiku_chances"], {"haiku": 60, "sonnet": 19, "opus": 3})
        self.assertIn(row["others"]["7p"]["model"], picker.MODELS)
        self.assertIsNone(row["others"]["7p"]["reason"])
        self.assertIn("haiku-old", self.sent)
        self.assertTrue(self.spent() and all(k.startswith("judge-shadow-") for k in self.spent()), self.spent())
        self.assertNotIn("toy app", (self.dir / ps.FILE_NAME).read_text(encoding="utf-8"))
        self.assertEqual(picker.current(), "17p")
        self.assertEqual(ps.picks(self.dir)[7]["10p"], "sonnet")
        ps.chat(7, TEXT, "extension", "17p", 0, NOW - 5)            # never twice
        self.assertEqual(self.run_once(), 0)

    def test_a_failed_answer_is_kept_as_failed(self):
        ps.chat(8, TEXT, "extension", "7p", 0, NOW)
        with mock.patch.object(sr, "_post", return_value=("error", None)):
            ps.run_once(self.dir, LEARN, self.server().shadow_plan, now=NOW)
        others = ps.rows(self.dir)[0]["others"]
        self.assertEqual([(others[k]["model"], others[k]["reason"]) for k in ("10p", "17p")], [(None, "network")] * 2)
        self.assertEqual(ps.picks(self.dir), {8: {}})

    def test_nothing_is_asked_when_off_paused_private_old_or_past_the_share(self):
        fn = mock.Mock(side_effect=AssertionError("asked"))
        ps.chat(1, TEXT, "extension", "7p", 0, NOW - ps.FRESH_S - 1)
        self.assertEqual(self.run_once(fn), 0)
        for patch, cfg in ((mock.patch("pause.is_paused", return_value=True), LEARN),
                           (mock.patch("learning_switch.is_on", return_value=False), LEARN),
                           (mock.patch.object(sr, "_paused", return_value=True), LEARN),
                           (mock.patch.object(sr, "_sensitive", return_value=True), LEARN),
                           (mock.patch("learning_switch.answered", return_value=False), LEARN),
                           (mock.patch.object(ps, "KEEP_DAYS", 21), {**LEARN, "judge": {**LEARN["judge"], "window_days": 1}}),
                           (mock.patch.object(ps, "KEEP_DAYS", 21), {**LEARN, "smart_router": {"enabled": False}})):
            ps._chats.clear()
            ps.chat(2, TEXT, "extension", "7p", 0, NOW)
            with patch:
                self.assertEqual(self.run_once(fn, cfg), 0)
        self.assertEqual(ps.rows(self.dir), [])

    def test_a_captured_first_message_waits_for_it(self):
        text = "Explain how a bubble sort works, step by step, for a beginner."
        judge.note_shown(self.dir, text, "sonnet", "extension", 1000.0, picker="17p", first=True)
        chat_capture.handle(
            {"surface": "web", "chat": "c" * 64, "turn": "t" * 64, "prompt": text, "reply": "It swaps neighbours.", "context": "",
             "model": "opus", "effort": "high", "attachments": [], "unread_attachments": False},
            self.dir, {"judge": {"enabled": True, "inr_per_usd": 88, "window_days": 14, "week_total_inr": [500, 250]}},
            now=1010.0, learn=learning.Learning(self.dir / "learning.db", clock=lambda: 1010.0), pick_fn=lambda req, c, t: "sonnet")
        self.assertEqual([(c["text"], c["surface"], c["on"], c["files"]) for c in ps._chats], [(text, "extension", "17p", 0)])


class Money(Base):
    def test_tracking_is_paid_from_the_learning_money_up_to_its_week(self):
        self.assertTrue(ps.may_spend(0.01, LEARN, NOW))
        self.assertFalse(ps.may_spend(0.01, CFG, NOW))                       # no learning weeks: nothing
        budget.record(40 / 88, "judge-shadow-later-opus", NOW, cfg=LEARN["judge"])
        self.assertTrue(ps.may_spend(300 / 88, LEARN, NOW))                  # no daily limit (rule 201)
        budget.record(340 / 88, "judge-outcome", NOW, cfg=LEARN["judge"])
        self.assertFalse(ps.may_spend(25 / 88, LEARN, NOW + 86400))          # 400 a week, the checks included
        self.assertEqual(budget.month_spend_inr(NOW), 0)                     # the picking money is untouched

    def test_out_of_money_the_record_is_kept_without_ratings(self):
        with mock.patch.object(ps, "may_spend", return_value=False):
            ps.chat(5, "and now shorter", "extension", "later", 0, NOW - 5, dict(LATER))
            self.assertEqual(self.run_once(), 1)
        row = ps.rows(self.dir)[0]
        self.assertEqual((row["read"]["haiku"]["reason"], row["others"]["17p"]["model"], self.sent), ("budget", None, []))


LATER = {"context": "Owner: plan a trip\nAssistant: here is a plan", "reply": "Shorter plan.", "pick": "opus", "model": "opus",
         "effort": "high", "chat": "c1", "chat_tokens": 900}


class Later(Base):
    def test_a_later_chat_message_is_rated_with_its_context(self):
        ps.chat(5, "and now shorter", "extension", "later", 1, NOW - 5, dict(LATER))
        self.assertEqual(self.run_once(), 1)
        row = ps.rows(self.dir)[0]
        self.assertEqual((row["on"], row["pick"], row["read"]["haiku"]["chances"]["haiku"], row["read"]["opus"]["chances"]["sonnet"]),
                         ("later", "opus", 60, 20))
        self.assertEqual((row["others"]["10p"], row["others"]["17p"]["model"]), ({"model": "sonnet", "raw": "sonnet", "asked": True}, "sonnet"))
        self.assertIn("here is a plan", self.body["messages"][0]["content"])
        self.assertNotIn("plan", (self.dir / ps.FILE_NAME).read_text(encoding="utf-8"))
        kept = json.loads((self.dir / ps.TEXT_NAME).read_text(encoding="utf-8"))
        self.assertEqual((kept["case"]["context"], kept["reply"]), (LATER["context"], "Shorter plan."))
        self.assertEqual(self.spent(), {"judge-shadow-later-haiku", "judge-shadow-later-opus"})
        self.assertEqual(ps.picks(self.dir), {5: {"10p": "sonnet", "17p": "sonnet"}})

    def test_a_friend_keeps_numbers_only_and_private_is_never_kept(self):
        with mock.patch.object(ps, "_owner", return_value=False):
            ps.chat(5, "and now shorter", "extension", "later", 0, NOW - 5, dict(LATER))
            self.assertEqual(self.run_once(), 1)
        self.assertFalse((self.dir / ps.TEXT_NAME).exists())
        with mock.patch.object(sr, "_sensitive", lambda text: "trip" in text):
            ps.chat(6, "and now shorter", "extension", "later", 0, NOW - 5, dict(LATER))
            self.assertEqual(self.run_once(), 0)
        self.assertEqual([r["task"] for r in ps.rows(self.dir)], [5])

    def test_the_picks_follow_from_the_two_ratings(self):
        h, o = {"haiku": 14, "sonnet": 8, "opus": 2}, {"haiku": 60, "sonnet": 45, "opus": 4}
        self.assertEqual(ps.later_pick("10p", h, None, True), {"model": "sonnet", "raw": "haiku", "asked": False})
        self.assertEqual(ps.later_pick("17p", h, None, False)["model"], "haiku")
        hard = {"haiku": 70, "sonnet": 19, "opus": 3}
        self.assertEqual((ps.later_pick("10p", hard, o, True)["model"], ps.later_pick("17p", hard, o, True)["model"]), ("opus", "opus"))
        self.assertEqual(ps.later_pick("17p", hard, None, True), {"model": None, "reason": "no_opus", "asked": True})
        self.assertIsNone(ps.later_pick("10p", None, o, True)["model"])

    def line(self, kind, text, ts, **kw):
        when = f"2027-01-15T0{7 + ts // 3600}:{ts % 3600 // 60:02d}:00.000Z"
        if kind == "user":
            return {"type": "user", "timestamp": when, "message": {"role": "user", "content": text}}
        return {"type": "assistant", "timestamp": when, "effort": "high", "message": {
            "id": kw.get("id", "m1"), "model": "claude-opus-5-5", "stop_reason": "end_turn",
            "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}, {"type": "text", "text": text}],
            "usage": {"input_tokens": 10, "cache_read_input_tokens": 5000, "cache_creation_input_tokens": 90, "output_tokens": 200}}}

    def test_a_later_code_message_is_recorded_with_the_chat_and_how_it_went(self):
        learn = learning.Learning(self.dir / "learning.db", clock=lambda: NOW - 900)
        msgs = ["Build the toy timer", "still wrong, fix the toy timer", "hidden one", "also add a bell", "thanks"]
        ids = [learn.log_task("claude-code", "coding", "sonnet", "ask", m, session="s1", sensitive=m.startswith("hidden"), shadow=False) for m in msgs]
        queued = ids[3]
        out = [self.line("user", msgs[0], 0), self.line("a", "Built it.", 60), self.line("user", msgs[1], 600),
               {"type": "attachment", "attachment": {"type": "queued_command", "commandMode": "prompt", "prompt": "also add a bell"}},
               self.line("a", "Fixed the timer.", 660, id="m2"), self.line("user", msgs[4], 1200), self.line("a", "Welcome.", 1260, id="m3")]
        d = self.dir / "projects" / "p"
        d.mkdir(parents=True)
        (d / "s1.jsonl").write_text("".join(json.dumps(x, separators=(",", ":")) + "\n" for x in out), encoding="utf-8")
        (self.dir / "v5_routes.jsonl").write_text("".join(json.dumps(
            {"ts": NOW - 900, "task": t, "surface": "code", "first": False, "rec": "opus", "class": None, "stage": "second_opus"}) + "\n"
            for t in (ids[1], ids[2], queued)), encoding="utf-8")
        ps._last_later = NOW - ps.LATER_S
        self.assertEqual(self.run_once(projects=self.dir / "projects"), 2)
        rows = {r["task"]: r for r in ps.rows(self.dir)}
        r = rows[ids[1]]
        self.assertEqual((r["turn_no"], r["pick"], r["queued"], r["route"]["stage"], r["others"]["17p"]["model"]), (2, "opus", False, "second_opus", "sonnet"))
        t = r["turn"]
        self.assertEqual((t["model"], t["effort"], t["tools"], t["context"], t["context_cached"], t["seconds"], t["pause_s"], t["joined"]),
                         ("opus", "high", {"Bash": 1}, 5100, 5000, 60, 540, 1))
        self.assertGreater(t["usd"]["opus"], t["usd"]["haiku"])
        self.assertEqual((rows[queued]["queued"], rows[queued]["read"], rows[queued]["others"]), (True, {}, {}))
        self.assertNotIn("timer", (self.dir / ps.FILE_NAME).read_text(encoding="utf-8"))
        kept = {k["task"]: k for k in map(json.loads, (self.dir / ps.TEXT_NAME).read_text(encoding="utf-8").splitlines())}[ids[1]]
        self.assertEqual((kept["case"]["turns"][0]["reply"], kept["reply"], kept["next"], kept["joined"]),
                         ("Built it.", "Fixed the timer.", "thanks", ["also add a bell"]))
        self.assertIn("Bash", kept["work"])
        self.assertEqual(list(self.dir.glob("*.tmp")), [])
        ps._last_later = NOW - ps.LATER_S
        self.assertEqual(self.run_once(projects=self.dir / "projects"), 0)          # never twice

    def test_the_text_goes_after_three_weeks(self):
        (self.dir / ps.TEXT_NAME).write_text("".join(json.dumps({"task": i, "ts": NOW - d * 86400}) + "\n" for i, d in ((1, 22), (2, 5))), encoding="utf-8")
        ps._purge(self.dir, NOW)
        self.assertEqual([json.loads(x)["task"] for x in (self.dir / ps.TEXT_NAME).read_text(encoding="utf-8").splitlines()], [2])

    def test_a_captured_later_message_waits_with_its_context(self):
        chat_capture.handle(
            {"surface": "web", "chat": "c" * 64, "turn": "t" * 64, "prompt": "Make the second part shorter and friendlier please.",
             "reply": "Here it is.", "context": "Owner: write a note\nAssistant: a note", "model": "opus", "effort": "high",
             "attachments": [], "unread_attachments": False},
            self.dir, LEARN, now=NOW, learn=learning.Learning(self.dir / "learning.db", clock=lambda: NOW), pick_fn=lambda req, c, t: "sonnet")
        c = ps._chats[0]
        self.assertEqual((c["on"], c["pick"], c["model"], c["reply"], "a note" in c["context"]), ("later", "sonnet", "opus", "Here it is.", True))


class Code(Base):
    def test_a_code_first_message_is_found_in_its_transcript(self):
        learn = learning.Learning(self.dir / "learning.db", clock=lambda: NOW - 60)
        long = TEXT + " and the rest of it" * 40                       # longer than the 300 characters the store keeps
        ids = {}
        for name, text, sensitive in (("ok", long, False), ("private", "my secret", True), ("mode", "/asha-mode hello", False),
                                      ("left", "another one", False)):
            ids[name] = learn.log_task("claude-code", "general", "sonnet", "ask", text, session=name, sensitive=sensitive, shadow=False)
            d = self.dir / "projects" / "p"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{name}.jsonl").write_text(json.dumps({"type": "user", "message": {"content": text}}) + "\n", encoding="utf-8")
        (self.dir / "hook_state.json").write_text(json.dumps({"sessions": {"left": {"excluded": True}}}), encoding="utf-8")
        rows = [{"ts": NOW - 60, "task": ids[n], "surface": "code", "first": True, "picker": "7p", "rec": "opus"} for n in ids]
        rows += [{"ts": NOW - 60, "task": 99, "surface": "code", "first": False, "picker": "7p"},
                 {"ts": NOW - ps.FRESH_S - 9, "task": ids["ok"], "surface": "code", "first": True, "picker": "7p"}]
        (self.dir / "v5_routes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        asked = []

        def plan(req):
            asked.append((picker.current(), req["text"], req["surface"], req["first"]))
            return {"reason": None, "haiku": None, "v5": {}}, "sonnet", "high"
        self.assertEqual(self.run_once(plan, projects=self.dir / "projects"), 1)
        self.assertEqual(asked, [("10p", long, "code", True), ("17p", long, "code", True)])
        self.assertEqual([r["task"] for r in ps.rows(self.dir)], [ids["ok"]])
        self.assertEqual(self.run_once(plan, projects=self.dir / "projects"), 0)


class Compare(Base):
    def test_paired_counts_and_they_go_with_the_round(self):
        self.assertEqual(picker_stats.paired(self.dir), {})
        shadow = [{"task": 1, "on": "7p", "others": {"10p": {"model": "sonnet"}, "17p": {"model": "opus"}}},
                  {"task": 2, "on": "7p", "others": {"10p": {"model": "haiku"}, "17p": {"model": None, "reason": "timeout"}}},
                  {"task": 7, "on": "later", "pick": "opus", "others": {"10p": {"model": "sonnet"}}},
                  {"task": 3, "on": "9p", "others": {"10p": {"model": "haiku"}}}, {"task": 4, "on": "7p", "others": {"10p": {"model": "opus"}}}]
        (self.dir / ps.FILE_NAME).write_text("".join(json.dumps(r) + "\n" for r in shadow) + "broken\n", encoding="utf-8")
        (self.dir / "v5_routes.jsonl").write_text(json.dumps({"task": 1, "first": True, "rec": "sonnet"}) + "\n", encoding="utf-8")
        (self.dir / "msg_stats.json").write_text(json.dumps({"rows": [
            {"task": 1, "verdict": "right"}, {"task": 2, "pick": "sonnet", "verdict": "wrong"}]}), encoding="utf-8")
        got = picker_stats.paired(self.dir)
        self.assertEqual({k: {a: b for a, b in v.items() if b} for k, v in got.items()},
                         {"later>10p": {"n": 1, "weaker": 1}, "7p>10p": {"n": 2, "weaker": 1, "same": 1, "right_same": 1, "wrong_weaker": 1},
                          "7p>17p": {"n": 2, "failed": 1, "stronger": 1, "right_stronger": 1}})
        sent = []

        def urlopen(req, timeout=None):
            sent.append(json.loads(req.data))
            raise OSError("no network in tests")
        with mock.patch("learning_switch.is_on", return_value=True):
            s = shared_learning.SharedLearning({"shared": {"enabled": True, "endpoint": "http://127.0.0.1:9"}}, data_dir=self.dir, urlopen=urlopen)
            with mock.patch.object(s, "_proof", return_value={"payload": "x", "sig": "y"}):
                s.sync()
        self.assertEqual(sent[0]["shadow"], got)


def real_scan(text):
    import privacy
    return privacy.is_sensitive(text, privacy.load_terms())


class Fixes(Base):
    def test_an_unpaid_opus_is_no_pick_and_the_readers_are_timed(self):
        plan = lambda req: ({"reason": None, "haiku": {"model": "sonnet", "asked": True, "opus": "budget", "haiku_s": 1.1, "opus_s": None}, "v5": {}}, "sonnet", "high")
        got = ps.one("17p", {}, plan)
        self.assertEqual((got["model"], got["opus"], got["haiku_s"]), (None, "budget", 1.1))
        plan = lambda req: ({"reason": None, "haiku": {"model": "sonnet", "asked": True, "opus": "ok", "haiku_s": 1.1, "opus_s": 2.0}, "v5": {}}, "sonnet", "high")
        self.assertEqual((ps.one("17p", {}, plan)["model"], ps.one("17p", {}, plan)["opus_s"]), ("sonnet", 2.0))

    def test_no_daily_limit_only_the_weeks_money(self):
        old = {**LEARN, "judge": {**LEARN["judge"], "shadow_per_day_inr": 0, "week_per_day": [0, 0]}}      # a friend's older config
        budget.record(380 / 88, "judge-shadow-haiku", now=NOW)
        for cfg in (LEARN, old):
            self.assertTrue(ps.may_spend(0.01, cfg, NOW))
            self.assertFalse(ps.may_spend(0.5, cfg, NOW))      # Rs 44 would pass Rs 400

    def test_the_later_reader_for_haiku_has_thinking_off_and_is_timed(self):
        ps.chat(5, "and now shorter", "extension", "later", 0, NOW - 5, dict(LATER))
        self.run_once()
        later = [b for b in self.bodies if "task" in str(b.get("output_config"))]
        self.assertTrue(any("haiku" in b["model"] and b["thinking"] == {"type": "disabled"} for b in later))
        self.assertTrue(all("thinking" not in b for b in later if "opus" in b["model"]))
        self.assertIsInstance(ps.rows(self.dir)[0]["read"]["haiku"]["seconds"], float)

    def test_private_work_or_a_line_start_in_the_text_keeps_the_row_out(self):
        base = {"case": {"text": "x", "context": "c"}, "reply": "", "work": "", "joined": [], "next": ""}
        with mock.patch.object(sr, "_sensitive", real_scan):
            for part in ("work", "joined", "next", "reply"):
                text = {**base, part: [RAW] if part == "joined" else RAW}
                self.assertEqual(ps._later(self.dir, LEARN, {"queued": False}, text, False), 0, part)
        self.assertEqual(self.sent, [])

    def test_a_leftover_part_file_is_removed_at_the_start_of_a_pass(self):
        (self.dir / ps.PART_NAME).write_bytes(b"x")
        self.run_once()
        self.assertFalse((self.dir / ps.PART_NAME).exists())

    def test_a_turn_stays_queued_until_its_row_is_written(self):
        ps.chat(1, TEXT, "extension", "17p", 0, NOW - 5)
        ps.chat(2, TEXT + " too", "extension", "17p", 0, NOW - 5)
        real, calls = ps._append, []

        def append(d, name, row):
            calls.append(row["task"])
            if len(calls) == 2:
                raise OSError("locked")
            real(d, name, row)
        with mock.patch.object(ps, "_append", append):
            self.run_once()      # one turn's error leaves the others alone
        self.assertEqual(([r["task"] for r in ps.rows(self.dir)], [c["task"] for c in ps._chats]), ([1], [2]))
        self.assertEqual(self.run_once(), 1)
        self.assertEqual(ps._chats, [])

    def test_a_chat_that_turns_private_loses_its_queued_turns(self):
        def send(turn, prompt, context):
            return chat_capture.handle(
                {"surface": "web", "chat": "c9", "turn": turn, "prompt": prompt, "reply": "A whole reply here.", "context": context,
                 "attachments": [], "unread_attachments": False, "model": "sonnet", "effort": "medium", "chat_tokens": 900},
                self.dir, LEARN, now=NOW, learn=learning.Learning(self.dir / "learning.db", clock=lambda: NOW), pick_fn=lambda r, c, t: "sonnet")
        send("t1", "please explain the second step in more detail", "User: hi\nClaude: hello")
        self.assertEqual(len(ps._chats), 1)
        send("t2", "/asha-mode", "User: hi\nClaude: hello")
        self.assertEqual(ps._chats, [])

    def test_the_same_words_sent_twice_are_matched_to_their_own_turns(self):
        import datetime as dt
        learn = learning.Learning(self.dir / "learning.db", clock=lambda: NOW - 900)
        msgs = ["start the toy timer", "fix the toy timer again", "fix the toy timer again", "thanks"]
        ids = [learn.log_task("claude-code", "coding", "sonnet", "ask", m, session="s1", sensitive=False, shadow=False) for m in msgs]
        line = lambda *a, **k: Later.line(self, *a, **k)
        out = [line("user", msgs[0], 0), line("a", "Started.", 60), line("user", msgs[1], 600), line("a", "First try.", 660, id="m2"),
               line("user", msgs[2], 1200), line("a", "Second try.", 1260, id="m3"), line("user", "thanks", 1800), line("a", "Welcome.", 1860, id="m4")]
        d = self.dir / "projects" / "p"
        d.mkdir(parents=True)
        (d / "s1.jsonl").write_text("".join(json.dumps(x, separators=(",", ":")) + "\n" for x in out), encoding="utf-8")
        at =lambda minute: dt.datetime(2027, 1, 15, 7, minute, tzinfo=dt.timezone.utc).timestamp()
        (self.dir / "v5_routes.jsonl").write_text("".join(json.dumps(
            {"ts": t, "task": i, "surface": "code", "first": False, "rec": "opus", "class": None}) + "\n"
            for i, t in ((ids[1], at(10)), (ids[2], at(20)))), encoding="utf-8")
        ps._last_later = NOW - ps.LATER_S
        self.assertEqual(self.run_once(projects=self.dir / "projects"), 2)
        self.assertEqual({r["task"]: r["turn_no"] for r in ps.rows(self.dir)}, {ids[1]: 2, ids[2]: 3})


class Round2(Base):
    def project(self, session, msgs, stops=None, age=900):
        """A transcript where each message gets one reply; returns the task ids."""
        learn = learning.Learning(self.dir / "learning.db", clock=lambda: NOW - 900)
        ids = [learn.log_task("claude-code", "coding", "sonnet", "ask", m, session=session, sensitive=False, shadow=False) for m in msgs]
        out = []
        for k, m in enumerate(msgs):
            out += [Later.line(self, "user", m, k * 600), Later.line(self, "a", f"Done {k}.", k * 600 + 60, id=f"m{k}")]
            if stops and stops.get(k):
                out[-1]["message"]["stop_reason"] = stops[k]
        d = self.dir / "projects" / "p"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{session}.jsonl").write_text("".join(json.dumps(x, separators=(",", ":")) + "\n" for x in out), encoding="utf-8")
        (self.dir / "v5_routes.jsonl").write_text("".join(json.dumps(
            {"ts": NOW - age, "task": t, "surface": "code", "first": False, "rec": "opus", "class": None}) + "\n" for t in ids[1:]), encoding="utf-8")
        os.utime(d / f"{session}.jsonl", (NOW - 10,) * 2)       # written just now
        return ids

    def go(self):
        ps._last_later = NOW - ps.LATER_S
        return self.run_once(projects=self.dir / "projects")

    def test_a_job_still_running_waits_and_only_handled_tasks_are_tried(self):
        ids = self.project("s1", ["start the toy timer", "fix the toy timer", "add a toy bell"], age=ps.QUIET_S + 100)
        self.assertEqual(self.go(), 1)                       # the last job may still be running
        self.assertEqual(ps._tried, {ids[1]})
        os.utime(self.dir / "projects" / "p" / "s1.jsonl", (NOW - ps.QUIET_S - 10,) * 2)         # quiet long enough: it is over
        self.assertEqual(self.go(), 1)
        self.assertEqual({r["task"] for r in ps.rows(self.dir)}, {ids[1], ids[2]})

    def test_a_job_that_stopped_for_a_tool_waits(self):
        ids = self.project("s2", ["start the toy timer", "fix the toy timer", "add a toy bell", "thanks"], {1: "tool_use"})
        self.assertEqual(self.go(), 1)
        self.assertEqual({r["task"] for r in ps.rows(self.dir)}, {ids[2]})

    def test_append_takes_a_lone_surrogate_and_the_row_comes_before_the_text(self):
        ps._append(self.dir, ps.FILE_NAME, {"task": 1, "others": {}, "x": "a" + chr(0xD800) + "b"})
        self.assertEqual(len(ps.rows(self.dir)), 1)
        names = []
        with mock.patch.object(ps, "_append", lambda d, name, row: names.append(name)):
            ps._later(self.dir, LEARN, {"queued": True, "task": 1}, {"case": {}, "reply": "", "work": "", "joined": [], "next": ""}, True)
        self.assertEqual(names, [ps.FILE_NAME, ps.TEXT_NAME])

    def test_a_turn_that_fails_does_not_stop_the_others_and_is_dropped_after_two_failures(self):
        ps.chat(1, TEXT, "extension", "17p", 0, NOW - 5)
        ps.chat(2, TEXT + " too", "extension", "17p", 0, NOW - 5)
        calls = []

        def plan(req):
            calls.append(req["text"])
            if req["text"] == TEXT:
                raise ValueError("boom")
            return {"reason": None, "haiku": None, "v5": {}}, "sonnet", "high"
        for _ in range(4):
            self.run_once(plan)
        self.assertEqual([r["task"] for r in ps.rows(self.dir)], [2])
        self.assertEqual(sum(c == TEXT for c in calls), 2)              # asked once per pass, two passes, then dropped
        self.assertEqual(ps._chats, [])

    def test_a_chat_that_turns_private_during_a_pass_is_not_asked_again_or_written(self):
        ps.chat(1, TEXT, "extension", "7p", 0, NOW - 5, {"chat": "c1"})
        calls = []

        def plan(req):
            calls.append(1)
            ps.drop_chat("c1")
            return {"reason": None, "haiku": None, "v5": {}}, "sonnet", "high"
        self.assertEqual(self.run_once(plan), 0)
        self.assertEqual((len(calls), ps.rows(self.dir)), (1, []))

    def test_a_turn_added_during_a_pass_is_kept(self):
        ps.chat(1, TEXT, "extension", "7p", 0, NOW - 5)

        def plan(req):
            if not any(c["task"] == 2 for c in ps._chats):
                ps.chat(2, "another", "extension", "7p", 0, NOW - 5)
            return {"reason": None, "haiku": None, "v5": {}}, "sonnet", "high"
        self.run_once(plan)
        self.assertEqual([c["task"] for c in ps._chats], [2])

    def test_a_later_message_ruled_by_class_or_name_has_no_other_picks(self):
        for task, text in ((5, "use opus for this one"), (6, "thanks")):
            ps.chat(task, text, "extension", "later", 0, NOW - 5, dict(LATER))
        self.assertEqual(self.run_once(), 2)
        got = {r["task"]: r for r in ps.rows(self.dir)}
        self.assertEqual(got[5]["others"]["10p"], {"model": None, "reason": "named"})
        self.assertEqual(got[6]["others"]["17p"], {"model": None, "reason": "class"})
        self.assertEqual(self.sent, [])

    def test_a_code_shadow_uses_the_hooks_limits(self):
        seen = []

        @contextlib.contextmanager
        def limits(total, haiku):
            seen.append((total, haiku))
            yield
        plan = lambda req: ({"reason": None, "haiku": None, "v5": {}}, "sonnet", "high")
        with mock.patch.object(picker, "limits", limits, create=True):
            ps.one("10p", {"surface": "code"}, plan)
            ps.one("10p", {"surface": "extension"}, plan)
        self.assertEqual(seen, [(3.8, 2.5)])

    def test_a_long_code_text_is_clipped_as_the_hook_reads_it(self):
        long = "start " + "x" * 25000 + " the end"
        job = {"task": 1, "text": long, "surface": "code", "on": "7p", "files": 0, "ts": NOW - 5}
        seen = []

        def plan(req):
            seen.append(req["text"])
            return {"reason": None, "haiku": None, "v5": {}}, "sonnet", "high"
        with mock.patch.object(ps, "_code", return_value=[job]):
            self.run_once(plan)
        self.assertEqual(seen[0], sr._clip(long))
        self.assertTrue(seen[0].endswith("the end"))

    def test_the_text_file_is_not_reread_every_minute_when_paused(self):
        ps._last_later = NOW - ps.LATER_S
        with mock.patch("pause.is_paused", return_value=True), mock.patch.object(ps, "_purge") as purge:
            self.run_once()
            self.run_once()
        self.assertEqual(purge.call_count, 1)


if __name__ == "__main__":
    unittest.main()
