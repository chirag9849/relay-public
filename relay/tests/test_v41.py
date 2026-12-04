"""Tests for Relay v4.1 and phase 2 server parts: the model and effort choices (rules 71, 72), pasted blocks and
files in /route, the Code tab rating (/turn_done, /rating_due, rule 68), the Stop hook and the chip check in
route_hook. Fake clock, temp folders, no network beyond a local test server, no API key.
    python -m unittest tests.test_v41 -v
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("RELAY_NO_SMART", "1")
ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "hooks"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import choices  # noqa: E402
import code_rating  # noqa: E402
import route_hook  # noqa: E402
import turn_done_hook  # noqa: E402
from tests.test_server_v4 import V4Case  # noqa: E402

OPTS = {"haiku": {"conf": 0.70, "effort": "low"}, "sonnet": {"conf": 0.90, "effort": "medium"},
        "opus": {"conf": 0.95, "effort": "high"}}
REQ = {"text": "fix the failing login test", "typed": "fix the failing login test", "current": "sonnet",
       "chat_tokens": 40_000}
CFG = {}
TESTING = {"learning": {"shadow_until": "2026-12-04"}}
T_IN = time.mktime(time.strptime("2026-11-28", "%Y-%m-%d")) + 3600
T_AFTER = time.mktime(time.strptime("2026-12-06", "%Y-%m-%d"))


def grid(opts=OPTS, rec="sonnet", category="coding_agentic", req=REQ, ratings=None):
    return choices.build_grid(opts, rec, category, req, CFG, 88.0, ratings=ratings or {})


def build(**kw):
    return choices.pick_main(grid(**kw))


def cell(cells, model, effort):
    return next(c for c in cells if c["model"] == model and c["effort"] == effort)


class TestChoices(unittest.TestCase):
    def test_grid_has_every_model_and_effort_and_one_recommended(self):
        g = grid()
        self.assertEqual(len(g), 20)
        self.assertEqual({(c["model"], c["effort"]) for c in g},
                         {(m, e) for m in choices.MODELS for e in choices.EFFORTS})
        self.assertEqual([(c["model"], c["effort"]) for c in g if c["rec"]], [("sonnet", "medium")])
        for c in g:
            self.assertTrue(0 < c["conf"] <= choices.CONF_TOP)
            self.assertRegex(c["cost_text"], r"^about Rs \d+\.\d{1,2}$")
            self.assertIn(c["effort_label"], ("low", "medium", "high", "extra", "max"))
        self.assertEqual(cell(g, "opus", "xhigh")["effort_label"], "extra")   # the Claude app's word
        self.assertEqual(cell(g, "fable", "high")["basis"], "estimate")

    def test_nothing_is_capped(self):
        g = grid(opts=dict(OPTS, haiku={"conf": 0.8, "effort": "xhigh"}))
        self.assertIn(("haiku", "max"), {(c["model"], c["effort"]) for c in g})
        self.assertIn(("opus", "max"), {(c["model"], c["effort"]) for c in g})
        self.assertTrue(cell(g, "haiku", "xhigh")["own"])

    def test_fable_is_estimated_from_the_best_other_model(self):
        g = grid()
        self.assertAlmostEqual(cell(g, "fable", "high")["conf"], 0.97, places=2)
        self.assertGreater(cell(g, "fable", "high")["cost_inr"], cell(g, "opus", "high")["cost_inr"])

    def test_main_picks_four_to_six_sorted_with_each_models_own_effort(self):
        out = build()
        self.assertGreaterEqual(len(out), 4)
        self.assertLessEqual(len(out), 6)
        self.assertEqual(sum(1 for c in out if c["rec"]), 1)
        pairs = {(c["model"], c["effort"]) for c in out}
        for m, o in OPTS.items():
            self.assertIn((m, o["effort"]), pairs)
        order = [(choices.MODELS.index(c["model"]), choices.EFFORTS.index(c["effort"])) for c in out]
        self.assertEqual(order, sorted(order))

    def test_an_unsure_pick_moves_to_the_cheapest_sure_cell(self):
        g = grid(opts={"haiku": {"conf": 0.6, "effort": "low"}, "sonnet": {"conf": 0.80, "effort": "medium"},
                       "opus": {"conf": 0.90, "effort": "high"}}, rec="sonnet")
        rec = next(c for c in g if c["rec"])
        self.assertEqual((rec["model"], rec["effort"]), ("opus", "high"))   # not Sonnet pushed over by extra effort

    def test_nothing_sure_keeps_the_routers_own_pick(self):
        g = grid(opts={"haiku": {"conf": 0.3, "effort": "low"}, "sonnet": {"conf": 0.4, "effort": "medium"}},
                 rec="sonnet", category="chat")
        self.assertEqual([(c["model"], c["effort"]) for c in g if c["rec"]], [("sonnet", "medium")])

    def test_an_estimate_for_fable_never_wins_on_its_own(self):
        # 28 Nov, his screenshot: Fable max (all estimate) was offered because it was the only cell over 85%
        opts = {"haiku": {"conf": 0.62, "effort": "high"}, "sonnet": {"conf": 0.78, "effort": "xhigh"},
                "opus": {"conf": 0.578, "effort": "high"}}
        g = grid(opts=opts, rec="opus")
        self.assertGreaterEqual(cell(g, "fable", "max")["conf"], choices.CONF_OK)   # still shown, as an estimate
        self.assertEqual([(c["model"], c["effort"]) for c in g if c["rec"]], [("opus", "high")])

    def test_extra_effort_alone_never_makes_a_model_sure(self):
        opts = {"haiku": {"conf": 0.62, "effort": "medium"}, "sonnet": {"conf": 0.78, "effort": "high"},
                "opus": {"conf": 0.65, "effort": "high"}}
        g = grid(opts=opts, rec="opus")
        self.assertEqual([(c["model"], c["effort"]) for c in g if c["rec"]], [("opus", "high")])

    def test_his_own_ratings_can_still_put_the_pick_on_any_cell(self):
        opts = {"haiku": {"conf": 0.62, "effort": "high"}, "sonnet": {"conf": 0.78, "effort": "xhigh"},
                "opus": {"conf": 0.578, "effort": "high"}}
        g = grid(opts=opts, rec="opus", ratings={"coding_agentic|fable|max": {"good": 20, "n": 20}})
        self.assertEqual([(c["model"], c["effort"]) for c in g if c["rec"]], [("fable", "max")])

    def test_less_effort_costs_confidence_more_for_hard_work(self):
        hard, _ = choices.effort_conf(0.9, "medium", "low", "debugging", "sonnet", {})
        light, _ = choices.effort_conf(0.9, "medium", "low", "translate", "sonnet", {})
        self.assertLess(hard, light)
        self.assertLess(light, 0.9)
        up, _ = choices.effort_conf(0.9, "medium", "high", "debugging", "sonnet", {})
        self.assertGreater(up, 0.9)
        self.assertLessEqual(choices.effort_conf(0.96, "medium", "max", "debugging", "opus", {})[0],
                             choices.CONF_TOP)

    def test_more_effort_costs_more(self):
        g = grid()
        cost = [cell(g, "sonnet", e)["cost_inr"] for e in choices.EFFORTS]
        self.assertEqual(cost, sorted(cost))
        self.assertLess(cost[0], cost[-1])

    def test_no_kept_extra_choice_is_pricier_and_no_surer_than_another(self):
        g = grid()
        out = build()
        for c in out:
            if c["rec"] or c["own"]:
                continue
            for d in g:
                self.assertFalse((d["model"], d["effort"]) != (c["model"], c["effort"])
                                 and d["conf"] >= c["conf"] and d["cost_inr"] < c["cost_inr"], (c, d))

    def test_his_ratings_take_over_once_there_are_enough(self):
        few = {"coding_agentic|sonnet|medium": {"good": 1, "n": 4}}
        many = {"coding_agentic|sonnet|medium": {"good": 2, "n": 20}}
        c_few = cell(grid(ratings=few), "sonnet", "medium")
        c_many = cell(grid(ratings=many), "sonnet", "medium")
        self.assertEqual(c_few["basis"], "estimate")
        self.assertEqual(c_many["basis"], "your ratings")
        self.assertLess(c_many["conf"], c_few["conf"])
        self.assertFalse(c_many["rec"])

    def test_bad_input_gives_an_empty_list(self):
        self.assertEqual(choices.build_grid(None, None, "", {}, {}, 88.0, ratings={}), [])
        self.assertEqual(choices.build_grid({"sonnet": {"conf": "x"}}, "sonnet", "", REQ, {}, 88.0,
                                            ratings={}), [])
        self.assertEqual(choices.pick_main([]), [])
        self.assertEqual(choices.pick_main(None), [])
        self.assertEqual(choices.load_ratings(Path(tempfile.gettempdir()) / "no-such-relay-file.json"), {})


class TestExtraTokens(unittest.TestCase):
    def test_pasted_and_files(self):
        self.assertEqual(choices.extra_tokens({"pasted_chars": 4000}), 1000)
        self.assertEqual(choices.extra_tokens({"files": [{"name": "a.png"}]}), 1600)
        self.assertEqual(choices.extra_tokens({"files": [{"name": "r.pdf", "bytes": 400_000}]}), 10_000)
        self.assertEqual(choices.extra_tokens({"files": [{"name": "d.csv", "bytes": 8000}]}), 2000)
        self.assertEqual(choices.extra_tokens({"files": [{"name": "x.bin"}]}), 3000)

    def test_counted_attachments_without_names_and_limits(self):
        # 2 thumbnails, one of them the pasted block: one unknown file left
        self.assertEqual(choices.extra_tokens({"attachments": 2, "pasted_chars": 400}), 100 + 3000)
        self.assertEqual(choices.extra_tokens({"files": [{"name": "big.txt", "bytes": 10**9}]}), 200_000)
        self.assertEqual(choices.extra_tokens({"files": "nope", "pasted_chars": "x"}), 0)

    def test_file_kinds(self):
        for name, kind in (("A.JPG", "image"), ("b.pdf", "pdf"), ("c.xlsx", "sheet"), ("d.docx", "doc"),
                           ("e.py", "text"), ("f", "other")):
            self.assertEqual(choices.file_kind(name), kind)


class TestRoutePastedAndFiles(V4Case):
    def test_the_pick_reads_the_pasted_block_and_the_cost_counts_it(self):
        base = {"text": "summarise this", "current": "sonnet", "chat_tokens": 20_000}
        _, _, plain = self.post_json("/route", base)
        pasted = "quarterly revenue table " * 400
        _, _, withp = self.post_json("/route", dict(base, pasted=pasted, pasted_chars=len(pasted)))
        self.assertIn("quarterly revenue table", self.plans[-1]["text"])
        self.assertEqual(self.plans[-1]["typed"], "summarise this")
        self.assertGreater(withp["options"]["sonnet"]["cost_inr"], plain["options"]["sonnet"]["cost_inr"])
        self.assertEqual(withp["extra_tokens"], len(pasted) // 4)

    def test_files_are_cleaned_and_counted(self):
        files = [{"name": "x" * 500 + ".pdf", "bytes": 80_000, "junk": 1}, "bad", {"name": "p.png"}]
        _, _, body = self.post_json("/route", {"text": "read these", "current": "sonnet", "chat_tokens": 1000,
                                               "files": files, "attachments": 2})
        got = self.plans[-1]["files"]
        self.assertEqual(len(got), 2)
        self.assertEqual(len(got[0]["name"]), 120)
        self.assertNotIn("junk", got[0])
        self.assertEqual(body["extra_tokens"], 2000 + 1600)

    def test_choices_come_back_with_the_plan(self):
        self.next_plan = dict(self.next_plan, options=dict(OPTS), rec="sonnet")
        self.httpd.effort_ratings = {}
        _, _, body = self.post_json("/route", {"text": "fix the bug", "current": "sonnet", "chat_tokens": 1000})
        self.assertTrue(4 <= len(body["choices"]) <= 6)
        self.assertEqual(sum(1 for c in body["choices"] if c["rec"]), 1)
        self.assertEqual(len(body["grid"]), 20)
        self.assertEqual(sum(1 for c in body["grid"] if c["rec"]), 1)


class TestCodeRating(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-rate-")
        self.addCleanup(self.tmp.cleanup)
        self.now = [T_IN]
        self.cr = code_rating.CodeRating(self.tmp.name, clock=lambda: self.now[0])

    def test_the_dislike_row_is_due_after_every_reply(self):
        # rule 109: an optional "I didn't like it" after every reply, any time, not once per session
        self.assertTrue(self.cr.turn_done("s1", "claude-sonnet-5-5", "medium", TESTING, task=42))
        d = self.cr.due()
        self.assertEqual((d["due"], d["session"], d["model"], d["effort"], d["task"]),
                         (True, "s1", "sonnet", "medium", 42))
        self.cr.answered()
        self.assertFalse(self.cr.due()["due"])
        self.assertTrue(self.cr.turn_done("s1", "claude-sonnet-5-5", None, TESTING))
        self.assertIsNone(self.cr.due()["task"])
        self.now[0] = T_AFTER
        self.assertTrue(self.cr.turn_done("s1", "claude-haiku-5-5", None, {}))        # no testing gate

    def test_not_without_a_model_or_session(self):
        self.assertFalse(self.cr.turn_done("s1", "gpt-x", None, TESTING))
        self.assertFalse(self.cr.turn_done("", "claude-haiku-5-5", None, TESTING))

    def test_a_due_rating_expires(self):
        self.cr.turn_done("s2", "claude-haiku-5-5", None, TESTING)
        self.now[0] += code_rating.DUE_SECONDS + 1
        self.assertEqual(self.cr.due(), {"due": False})
        self.cr.answered()   # nothing due: no error, nothing saved
        self.assertFalse((Path(self.tmp.name) / "code_rated.json").exists())


class TestRatingEndpoints(V4Case):
    def setUp(self):
        super().setUp()
        self.now[0] = T_IN
        p = mock.patch.object(self.httpd, "_v3_config", lambda: TESTING)
        p.start()
        self.addCleanup(p.stop)

    def test_turn_done_then_rating_due_then_his_dislike_clears_it(self):
        _, _, r = self.post_json("/turn_done", {"session": "abc", "model": "claude-opus-5-5", "task": 7})
        self.assertEqual(r, {"due": True})
        _, _, d = self.get_json("/rating_due")
        self.assertEqual((d["due"], d["model"], d["task"]), (True, "opus", 7))
        self.post_json("/event", {"event": "dislike", "value": "bad", "model": "opus", "surface": "code", "task": 7})
        self.assertEqual(self.get_json("/rating_due")[2], {"due": False})
        _, _, r2 = self.post_json("/turn_done", {"session": "abc", "model": "claude-opus-5-5"})
        self.assertEqual(r2, {"due": True})          # due again after the next reply

    def test_a_chat_tab_rating_does_not_clear_the_code_tab_one(self):
        self.post_json("/turn_done", {"session": "abc", "model": "claude-haiku-5-5"})
        self.post_json("/event", {"event": "rating", "value": "ok", "model": "haiku", "surface": "desktop"})
        self.assertTrue(self.get_json("/rating_due")[2]["due"])

    def test_paused_nothing_is_due(self):
        self.post_json("/api/pause", {"minutes": 30})
        self.assertEqual(self.post_json("/turn_done", {"session": "a", "model": "claude-opus-5-5"})[2],
                         {"due": False, "paused": True})
        self.assertEqual(self.get_json("/rating_due")[2], {"due": False})

    def test_a_web_page_cannot_call_them(self):
        status, _, _ = self.get_json("/rating_due", origin="https://evil.example")
        self.assertEqual(status, 403)


class TestTurnDoneHook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-stop-")
        self.addCleanup(self.tmp.cleanup)
        self.tr = Path(self.tmp.name) / "t.jsonl"
        lines = [{"type": "user", "message": {"role": "user", "content": "hi"}},
                 {"type": "assistant", "message": {"role": "assistant", "model": "claude-sonnet-5-5"}},
                 {"type": "user", "message": {"role": "user", "content": "more"}},
                 {"type": "assistant", "message": {"role": "assistant", "model": "claude-opus-5-5"}},
                 "not json \"assistant\""]
        self.tr.write_text("\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines), encoding="utf-8")

    def test_reads_the_last_assistant_model(self):
        self.assertEqual(turn_done_hook.last_model(self.tr), "claude-opus-5-5")
        self.assertIsNone(turn_done_hook.last_model(Path(self.tmp.name) / "missing.jsonl"))

    def test_payload_has_no_text_and_skips_a_continued_stop(self):
        hook = {"session_id": "s9", "transcript_path": str(self.tr)}
        self.assertEqual(turn_done_hook.payload_for(hook), {"session": "s9", "model": "claude-opus-5-5"})
        self.assertIsNone(turn_done_hook.payload_for(dict(hook, stop_hook_active=True)))
        self.assertIsNone(turn_done_hook.payload_for({"transcript_path": str(self.tr)}))

    def run_main(self, cfg, stdin):
        sent = []
        with mock.patch.object(turn_done_hook, "_config", lambda: cfg), \
                mock.patch.object(turn_done_hook, "post", lambda b: sent.append(b)), \
                mock.patch.object(sys, "stdin", mock.Mock(buffer=io.BytesIO(stdin.encode("utf-8")))):
            rc = turn_done_hook.main()
        return rc, sent

    def test_main_posts_only_with_the_chip_on_and_never_fails(self):
        hook = json.dumps({"session_id": "s9", "transcript_path": str(self.tr)})
        self.assertEqual(self.run_main({}, hook), (0, []))
        rc, sent = self.run_main({"code_tab": {"chip": True}}, hook)
        self.assertEqual((rc, sent), (0, [{"session": "s9", "model": "claude-opus-5-5"}]))
        self.assertEqual(self.run_main({"code_tab": {"chip": True}}, "{broken"), (0, []))

    def test_main_queues_the_turn_for_the_judge_and_posts_its_task(self):
        import budget
        import judge
        import learning
        ddir = Path(self.tmp.name) / "data"
        with mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(ddir)}):
            ddir.mkdir()
            tid = learning.Learning(ddir / "learning.db").log_task("claude-code", "chat", "opus", "ask", "more",
                                                                    session="s9")
            hook = json.dumps({"session_id": "s9", "transcript_path": str(self.tr)})
            rc, sent = self.run_main({"code_tab": {"chip": True}, "judge": {"enabled": True}}, hook)
            q = judge.load_queue(budget.data_dir())
        self.assertEqual((rc, sent), (0, [{"session": "s9", "model": "claude-opus-5-5", "task": tid}]))
        self.assertEqual([(i["session"], i["model"], i["task"]) for i in q], [("s9", "opus", tid)])

    def test_server_down_is_silent(self):
        hook =json.dumps({"session_id": "s9", "transcript_path": str(self.tr)})
        with mock.patch.object(turn_done_hook, "_config", lambda: {"code_tab": {"chip": True}}), \
                mock.patch.object(turn_done_hook, "URL", "http://127.0.0.1:9"), \
                mock.patch.object(sys, "stdin", mock.Mock(buffer=io.BytesIO(hook.encode("utf-8")))):
            self.assertEqual(turn_done_hook.main(), 0)


class TestCodeChipActive(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-chip-")
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(route_hook, "DATA_DIR", Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)
        env = mock.patch.dict("os.environ", {"CLAUDE_CODE_ENTRYPOINT": "claude-desktop"})
        env.start()
        self.addCleanup(env.stop)
        self.beat = Path(self.tmp.name) / "deskhelper_alive.json"

    def test_a_terminal_chat_never_counts_on_the_desktop_chip(self):
        # the chip is drawn on the desktop app only, so a fresh heartbeat must not silence a terminal chat
        on = {"code_tab": {"chip": True}}
        self.beat.write_text('{"tab": "code", "code_ok": true}', encoding="utf-8")
        now = self.beat.stat().st_mtime + 5
        for entry in ("cli", "sdk-cli", "claude-vscode"):
            with mock.patch.dict("os.environ", {"CLAUDE_CODE_ENTRYPOINT": entry}):
                self.assertFalse(route_hook.code_chip_active(on, now), entry)
        with mock.patch.dict("os.environ"):   # not set at all: as before
            os.environ.pop("CLAUDE_CODE_ENTRYPOINT", None)
            self.assertTrue(route_hook.code_chip_active(on, now))

    def test_needs_the_setting_and_a_fresh_heartbeat(self):
        on = {"code_tab": {"chip": True}}
        self.assertFalse(route_hook.code_chip_active(on))          # no heartbeat
        self.beat.write_text('{"tab": "code", "code_ok": true}', encoding="utf-8")
        now = self.beat.stat().st_mtime
        self.assertTrue(route_hook.code_chip_active(on, now + 5))
        self.assertFalse(route_hook.code_chip_active(on, now + route_hook.CHIP_ALIVE_S + 1))
        self.assertFalse(route_hook.code_chip_active({}, now + 5))
        self.assertFalse(route_hook.code_chip_active({"code_tab": {"chip": False}}, now + 5))

    def test_a_running_helper_that_cannot_see_the_code_tab_does_not_count(self):
        # 28 Nov: the app dropped its tab buttons; the helper ran on, showed nothing, and the dialog stayed off too
        on = {"code_tab": {"chip": True}}
        for body in ('{"tab": "unknown"}', '{"tab": "unknown", "code_ok": false}', '{"tab": "code", "code_ok": false}',
                     "{}", "not json", "[]"):
            self.beat.write_text(body, encoding="utf-8")
            self.assertFalse(route_hook.code_chip_active(on, self.beat.stat().st_mtime + 5), body)


class TestPastedMessagesAreRouted(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-paste-")
        self.addCleanup(self.tmp.cleanup)
        seen = self.seen = []

        def spy():
            seen.append(True)
            raise StopIteration   # far enough: the message was not dropped as an automated event
        p = mock.patch.object(route_hook, "load_state", spy)
        p.start()
        self.addCleanup(p.stop)

    def reaches_routing(self, prompt):
        del self.seen[:]
        try:
            route_hook._handle({"prompt": prompt, "session_id": "s"})
        except StopIteration:
            pass
        return bool(self.seen)

    def test_a_message_that_is_only_a_pasted_block_is_routed(self):
        self.assertTrue(self.reaches_routing(
            '\n<pasted_content id="ab12">\nThen make the website show a downloader\n</pasted_content id="ab12">'))

    def test_automated_events_are_still_ignored(self):
        note = "<system-reminder>x</system-reminder>\n\n"
        for prompt in ("<system-reminder>x</system-reminder>", "<task-notification>done</task-notification>",
                       "[SYSTEM NOTIFICATION] x", note + note, note + "<task-notification>done</task-notification>",
                       note + "<side-sessions-event>done</side-sessions-event>", note + "[SYSTEM NOTIFICATION] x",
                       "<system-reminder>never closed, then some words"):
            self.assertFalse(self.reaches_routing(prompt), prompt)

    def test_a_message_behind_the_app_s_own_note_is_routed(self):
        note = "<system-reminder>\nThe app's note.\n</system-reminder>\n"
        for prompt in (note + "fix the login page", note + "\n" + note + "fix the login page",
                       note + '<pasted_content id="ab12">\nfix this\n</pasted_content id="ab12">'):
            self.assertTrue(self.reaches_routing(prompt), prompt)

    def test_only_leading_app_notes_are_taken_off(self):
        note = "<system-reminder>a</system-reminder>"
        self.assertEqual(route_hook.typed_text(f"  {note}\n{note}\n\nfix it  "), "fix it")
        later = f"why does {note} show up in my chat?"
        self.assertEqual(route_hook.typed_text(later), later)


if __name__ == "__main__":
    unittest.main()
