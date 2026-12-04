"""Tests for the Claude Code routing hook and the v2 MCP tools. Each test uses its own temp
data folder (never the real relay/data)."""
from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
RELAY_DIR = HERE.parent
sys.path.insert(0, str(RELAY_DIR))
sys.path.insert(0, str(RELAY_DIR / "hooks"))

import learning  # noqa: E402
import mcp_server  # noqa: E402
import route_hook  # noqa: E402
import smart_route  # noqa: E402
import budget  # noqa: E402


class HookBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-hook-")
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        # the free-cloud machinery stays tested; his real config turns it off for Claude chats (27 Nov night)
        self.cfg = {"learning": {"shadow_until": "2099-01-01"}, "router": {"claude_chats_cloud": True},
                    "router_v5": {"enabled": False}}  # these tests pin the rules output; v5 is tested in test_router_v5_wire
        patches = [
            mock.patch.object(route_hook, "DATA_DIR", d),
            mock.patch.object(route_hook, "STATE_PATH", d / "hook_state.json"),
            mock.patch.object(route_hook, "_config", lambda: self.cfg),
            mock.patch.object(route_hook, "_sensitive", lambda t: ["phone"] if "9876543210" in t else []),
            # Relay v3: whatever the real config or registry holds, a test never finds a real API key
            mock.patch.object(smart_route, "_key", lambda name: None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.learn = learning.Learning(d / "learning.db", config=self.cfg)

    def send(self, prompt, session="s1"):
        return route_hook.handle({"prompt": prompt, "session_id": session})

    def tasks(self):
        return self.learn.export_rows()

    def turn_file(self, session="s1"):
        return json.loads((Path(self.tmp.name) / "turn_model" / f"{session}.json").read_text(encoding="utf-8"))


class TestHook(HookBase):
    def test_new_chat_asks_before_switching_not_for_a_mode(self):
        # Rule 45: no Opus turn spent asking for a mode; the app asks before each switch.
        note = self.send("rewrite this paragraph to sound more formal: hello team")
        self.assertIn("Relay's pick: Haiku", note)
        self.assertNotIn("set_mode", note)
        f = self.turn_file()
        self.assertEqual(f["model"], "haiku")
        self.assertTrue(f["ask"])
        self.assertTrue(f["allow_up"])
        self.assertEqual(f["why"], "this is a rewrite")
        self.assertEqual(len(self.tasks()), 1)

    def test_default_mode_never_uses_the_free_cloud(self):
        note = self.send("write a regex to pull email addresses out of text")
        self.assertNotIn("delegate", note)
        self.assertEqual(self.turn_file()["model"], "haiku")

    def test_default_mode_finance_goes_to_top_model(self):
        self.send("Build a DCF valuation for a listed food delivery company with WACC and terminal value")
        f = self.turn_file()
        self.assertEqual(f["model"], "opus")
        self.assertTrue(f["ask"])

    def test_default_mode_follow_up_stays_on_last_model_without_asking(self):
        t = Path(self.tmp.name) / "t.jsonl"
        t.write_text(json.dumps({"type": "assistant", "timestamp": "2099-01-01T00:00:00Z", "message": {
            "model": "claude-haiku-5-5", "usage": {"input_tokens": 5, "cache_read_input_tokens": 90000}}}) + "\n",
            encoding="utf-8")
        route_hook.handle({"prompt": "yes do it", "session_id": "s1", "transcript_path": str(t)})
        f = self.turn_file()
        self.assertEqual(f["model"], "haiku")
        self.assertFalse(f["ask"])
        self.assertEqual(f["why"], "this continues the last answer")

    def test_mod_events_become_outcomes(self):
        self.send("translate into hindi: good morning")
        task = self.tasks()[-1]["id"]
        ev = Path(self.tmp.name) / "mod_events"
        (ev / "1-a.json").write_text(json.dumps({"event": "declined", "task": task, "model": "haiku"}),
                                     encoding="utf-8")
        (ev / "2-b.json").write_text(json.dumps({"event": "rating", "value": "good", "task": task,
                                                 "model": "haiku"}), encoding="utf-8")
        (ev / "3-c.json").write_text("broken", encoding="utf-8")
        self.send("translate into hindi: good night")
        verdicts = sorted(o["verdict"] for o in self.tasks()[-2]["outcomes"])
        self.assertEqual(verdicts, ["declined", "good"])
        self.assertEqual(list(ev.glob("*.json")), [])

    def test_declines_step_the_default_up(self):
        for i in range(3):
            self.send(f"translate into hindi: good morning {i}")
            task = self.tasks()[-1]["id"]
            self.learn.record_outcome(task, "user", "declined", candidate="haiku")
        self.send("translate into hindi: see you soon")
        self.assertEqual(self.turn_file()["model"], "sonnet")

    def test_lean_only_for_simple_self_contained_messages(self):
        cases = [("translate into hindi: good morning", True),
                 ("How do I take a scrolling screenshot on Windows 11?", True),
                 ("Write a LinkedIn post about my internship, 150 words", False),          # his skill's work
                 ("Make a consulting-style deck, 8 slides, on tier-2 growth", False),      # deliverable
                 ("my bluetooth headphones keep disconnecting on my pc, fix it", False),  # his PC
                 ("What are the latest RBI rules on account aggregators this year?", False)]  # needs the web
        for i, (text, lean) in enumerate(cases):
            with self.subTest(text=text):
                self.send(text, session=f"lean{i}")
                self.assertEqual(self.turn_file(f"lean{i}")["lean"], lean)

    def test_lean_costs_far_below_full_turn(self):
        self.send("translate into hindi: good morning")
        costs = self.turn_file()["costs"]
        self.assertLess(costs["lean_haiku"] * 10, costs["haiku"])
        self.assertLess(costs["lean_sonnet"] * 10, costs["sonnet"])

    def test_three_options_with_confidence_and_effort(self):
        # Rule 47: Haiku, Sonnet and Opus, each with confidence, effort and cost
        self.send("translate into hindi: good morning")
        opts = self.turn_file()["options"]
        self.assertEqual(sorted(opts), ["haiku", "opus", "sonnet"])
        for m, o in opts.items():
            self.assertTrue(0 < o["conf"] <= 0.99, m)
            self.assertIn(o["effort"], ("low", "medium", "high", "xhigh"))
            self.assertIsNotNone(o["cost"])
        self.assertEqual(opts["haiku"]["effort"], "medium")   # lean answers think first (27 Nov lean test)
        self.assertTrue(opts["haiku"]["lean"])
        self.assertFalse(opts["opus"]["lean"])
        self.assertLess(opts["haiku"]["conf"], opts["opus"]["conf"] + 0.001)

    def test_hard_work_recommends_a_bigger_model_with_more_effort(self):
        self.send("explain how a bloom filter works and when it gives a wrong answer")
        f = self.turn_file()
        self.assertEqual(f["model"], "sonnet")          # Haiku is not sure enough for explanations
        self.assertLess(f["options"]["haiku"]["conf"], 0.85)
        self.assertEqual(f["options"]["sonnet"]["effort"], "high")   # lean explanation: think first

    def test_free_cloud_off_in_claude_chats_by_default(self):
        self.cfg.pop("router")
        note = self.send("mode free")
        self.assertIn("set to decider", note)
        note = self.send("write a regex to pull email addresses out of text")
        self.assertNotIn("delegate", note)
        self.assertNotIn("cloud", note.split("|")[3] if note.count("|") >= 3 else "")
        self.assertEqual(self.turn_file()["model"], "haiku")

    def test_old_free_mode_chats_become_automatic(self):
        self.send("mode free")          # stored as free while the cloud was allowed
        self.cfg.pop("router")
        note = self.send("translate into hindi: good morning")
        self.assertIn("mode: decider", note)

    def _chat_on(self, model):
        t = Path(self.tmp.name) / "t.jsonl"
        t.write_text(json.dumps({"type": "assistant", "timestamp": "2099-01-01T00:00:00Z", "message": {
            "model": f"claude-{model}-5-5", "usage": {"input_tokens": 5, "cache_read_input_tokens": 90000}}})
            + chr(10), encoding="utf-8")
        return str(t)

    def test_follow_up_in_a_chat_continues_on_its_model(self):
        # Rule 48: "Build the demo" or a bug report inside a chat stays on the chat's model, no question
        path = self._chat_on("sonnet")
        self.send("build me a dashboard app for my tasks")
        for text in ("Build the demo", "Not on that page", "I didn't get any notifications."):
            with self.subTest(text=text):
                route_hook.handle({"prompt": text, "session_id": "s1", "transcript_path": path})
                f = self.turn_file()
                self.assertEqual(f["model"], "sonnet")
                self.assertFalse(f["ask"])

    def test_failed_fix_offers_opus(self):
        path = self._chat_on("sonnet")
        self.send("build me a dashboard app for my tasks")
        route_hook.handle({"prompt": "It's still not opening the page, you have again broken the menu",
                           "session_id": "s1", "transcript_path": path})
        f = self.turn_file()
        self.assertEqual(f["model"], "opus")
        self.assertTrue(f["ask"])
        self.assertIn("earlier fix did not work", f["why"])

    def test_haiku_chat_moves_up_for_hard_follow_up(self):
        path = self._chat_on("haiku")
        self.send("translate into hindi: good morning")
        route_hook.handle({"prompt": "now explain how this translation app should work and fix the bug in it",
                           "session_id": "s1", "transcript_path": path})
        f = self.turn_file()
        self.assertTrue(f["ask"])
        self.assertNotEqual(f["model"], "haiku")

    def test_high_stakes_offers_opus_and_auto_modes_stay(self):
        self.send("write a cover letter for this analyst job at a fund", session="hs1")
        self.assertEqual(self.turn_file("hs1")["model"], "opus")
        self.send("mode decider", session="hs2")
        self.send("write a cover letter for this analyst job at a fund", session="hs2")
        self.assertIsNone(self.turn_file("hs2")["model"])   # automatic mode: stays on his model

    def test_default_mode_costs_written(self):
        self.send("translate into hindi: good morning")
        costs = self.turn_file()["costs"]
        self.assertLess(costs["haiku"], costs["sonnet"])
        self.assertLess(costs["sonnet"], costs["opus"])

    def test_mode_command_sets_session_mode(self):
        note = self.send("mode free")
        self.assertIn("set to free for this chat", note)
        note = self.send("translate this into hindi: good morning")
        self.assertIn("mode: free", note)
        self.assertIn("run this turn on Haiku", note)  # simple turns switch to Haiku (rule 43)
        self.assertNotIn("AskUserQuestion \"How should", note)

    def test_default_mode_applies_to_new_chats(self):
        self.send("mode default decider", session="a")
        note = self.send("summarise this text: lorem ipsum", session="b")
        self.assertIn("mode: decider", note)
        self.assertIn("run this turn on Haiku", note)

    def test_mode_ask_clears(self):
        self.send("mode default free")
        self.send("mode default ask")
        self.assertIn("Relay's pick", self.send("hi there", session="new"))

    def test_claude_mode_is_quiet(self):
        self.send("mode claude")
        note = self.send("explain recursion")
        self.assertIn("No delegation", note)
        self.assertNotIn("record_comparison", note)

    def test_follow_up_needing_context_gets_one_line(self):
        self.cfg["learning"]["switch_models"] = False
        self.send("mode free")
        self.send("build me a dashboard app for my tasks")
        note = self.send("still not working, can you check the logs again and fix my hook")
        self.assertIn("needs this chat's context", note)
        self.assertEqual(note.count(chr(10)), 0)

    def test_simple_turn_switches_to_haiku_and_file_written(self):
        self.send("mode free")
        note = self.send("translate into hindi: good morning")
        self.assertIn("run this turn on Haiku", note)
        self.assertEqual(self.turn_file()["model"], "haiku")
        self.assertEqual(self.tasks()[-1]["routed_to"], "haiku")

    def test_claude_mode_writes_no_model(self):
        self.send("mode claude")
        self.send("what does git rebase do")
        self.assertIsNone(self.turn_file()["model"])

    def test_sonnet_chosen_at_start_and_kept(self):
        self.send("mode default free", session="x")
        note = self.send("build me a dashboard app for my tasks", session="c1")
        self.assertIn("run this turn on Sonnet", note)
        note = self.send("still not working, check the logs again and fix my hook", session="c1")
        self.assertIn("run this turn on Sonnet", note)

    def test_sonnet_not_switched_mid_chat(self):
        self.send("mode default free", session="x")
        self.send("translate into hindi: good morning", session="c2")       # Haiku turn first
        self.send("now help me debug why my python script crashes on import", session="c2")
        self.assertIsNone(self.turn_file("c2")["model"])                       # stays on his model

    def test_follow_up_keeps_last_model(self):
        self.send("mode free")
        self.send("translate into hindi: good morning")
        self.send("ok")
        self.assertEqual(self.turn_file()["model"], "haiku")

    def test_testing_period_asks_rating_on_switched_turn(self):
        self.send("mode free")
        note = self.send("translate into hindi: good morning")
        self.assertIn("the app asks the user to rate switched turns itself", note)

    def test_cloud_task_in_testing_keeps_his_model_for_the_comparison(self):
        self.send("mode free")
        self.send("write a regex to pull email addresses out of text")   # simple_code: free cloud
        self.assertIsNone(self.turn_file()["model"])
        self.cfg["learning"] = {"shadow": False}
        self.send("write a python function that reverses a string")
        self.assertEqual(self.turn_file()["model"], "haiku")  # Haiku drives the hand-off

    def test_first_self_contained_message_gets_full_note(self):
        self.send("mode default free", session="z")
        note = self.send("translate into hindi: thank you for your time today", session="fresh2")
        self.assertIn("subagent", note)
        self.assertNotIn("needs this chat's context", note)

    def test_rating_word_recorded(self):
        self.send("mode free")
        self.send("rewrite: hello")
        note = self.send("good")
        self.assertIn("rating", note)
        rows = self.tasks()
        self.assertEqual(rows[-1]["outcomes"][0]["verdict"], "good")
        self.assertEqual(rows[-1]["outcomes"][0]["judge"], "user")

    def test_rating_variants(self):
        for word, want in (("best", "best"), ("Worst!", "worst"), ("rate: ok", "ok"), ("5", "best"),
                           ("same", "same"), ("claude better", "claude_better")):
            self.assertEqual(route_hook.parse_rating(word), want, word)
        for not_rating in ("good morning, rewrite this", "is this ok to send?", "5 ways to save money"):
            self.assertIsNone(route_hook.parse_rating(not_rating), not_rating)

    def test_mode_parse_only_short_commands(self):
        self.assertEqual(route_hook.parse_mode("mode free"), ("free", False))
        self.assertEqual(route_hook.parse_mode("Mode: default claude"), ("claude", True))
        self.assertIsNone(route_hook.parse_mode("mode of transport in the 1800s was mostly free horses"))

    def test_rating_without_task_adds_nothing(self):
        self.assertIsNone(self.send("rate good", session="fresh"))

    def test_sensitive_flag_and_no_cloud(self):
        self.send("mode free")
        note = self.send("rewrite my message, call me on 9876543210")
        self.assertIn("sensitive: phone", note)
        self.assertIn("run this turn on Haiku", note)
        self.assertNotIn('tier="cloud"', note)

    def test_cloud_suggestion_says_delegate(self):
        self.send("mode free")
        note = self.send("write a python function that reverses a list")
        self.assertIn("suggestion: cloud", note)
        self.assertIn('tier="cloud"', note)

    def test_test_marker_routes_only_the_task_and_is_excluded(self):
        self.send("mode free")
        note = self.send("write a python function that reverses a list [relay-test] report back, edit no files")
        self.assertIn("simple_code", note)
        row = self.tasks()[-1]
        self.assertEqual(row["source"], "claude-code-test")
        for _ in range(6):
            self.learn.record_outcome(row["id"], "user", "claude_better", candidate="cloud")
        self.assertEqual(self.learn.recommend("simple_code", "free")["target"], "cloud")  # tests ignored

    def test_test_marker_inside_app_wrapper_routes_the_task_line(self):
        # A chat started by the app wraps the task in a system note and a background paragraph.
        self.send("mode free")
        wrapped = ("<system-reminder>\nLinked sessions now.\n</system-reminder>\n\nBackground (from the session "
                   "that started this one):\nAutomated test.\n\nTask:\ntranslate into hindi: good morning "
                   "[relay-test] answer in one line")
        note = self.send(wrapped)
        self.assertIsNotNone(note)
        self.assertIn("translate", note)
        self.assertEqual(self.tasks()[-1]["source"], "claude-code-test")

    def test_switched_turn_says_which_model_it_is(self):
        self.send("mode free")
        note = self.send("translate into hindi: good morning")
        self.assertIn("do not suggest switching models", note)

    def test_heavy_or_pc_work_never_goes_to_the_free_cloud(self):
        # 27 Nov layer-3 test: these went to the free cloud before the fix
        for text in ("Connect to my printer and figure out why it keeps going offline every few hours.",
                     "Make a consulting-style deck, 8 slides, on how a quick commerce company can grow in tier-2 cities.",
                     "Mock interview me for a consulting case, profitability case, one question at a time.",
                     "Give me 10 questions a VC would ask in a first-round interview, with crisp answers."):
            with self.subTest(text=text):
                self.send("mode free")
                note = self.send(text)
                self.assertNotIn('tier="cloud"', note)
                self.assertNotIn("suggestion: cloud", note)

    def test_a_message_behind_an_app_note_is_read_without_the_marker(self):
        # rule 133: Relay reads every message he sends (this asserted the skip before, which was the fault)
        self.send("mode free")
        self.assertIn("task #", self.send("<system-reminder>\nnote\n</system-reminder>\n\nTask:\ntranslate: hi"))

    def test_testing_period_instructions(self):
        self.send("mode free")
        self.assertIn("Testing period ON", self.send("rewrite: hi"))
        self.cfg["learning"] = {"shadow": False}
        self.assertNotIn("Testing period ON", self.send("rewrite: hi again"))

    def test_system_events_ignored(self):
        for p in ("<task-notification>x</task-notification>", "", "   ", "[SYSTEM NOTIFICATION] x"):
            self.assertIsNone(self.send(p))
        self.assertEqual(self.tasks(), [])

    def test_other_person_mode_excluded(self):
        self.assertIsNone(self.send("/asha-mode", session="m"))
        self.assertIsNone(self.send("help me write an essay", session="m"))
        self.assertEqual(self.tasks(), [])

    def test_fails_open_without_learning(self):
        with mock.patch.object(route_hook, "_learning", side_effect=ImportError("x")):
            self.send("mode free")
            note = self.send("rewrite: hi")
        self.assertIn("mode: free", note)

    def test_fast(self):
        self.send("mode free")
        t0 = time.perf_counter()
        for i in range(20):
            self.send(f"rewrite this sentence number {i}")
        self.assertLess((time.perf_counter() - t0) / 20, 0.2)

    def test_state_keeps_bounded(self):
        state = {"sessions": {str(i): {"ts": i} for i in range(400)}, "default_mode": None}
        route_hook.save_state(state, route_hook.STATE_PATH, keep=300)
        self.assertEqual(len(route_hook.load_state()["sessions"]), 300)

    def test_main_end_to_end_subprocess(self):
        env = dict(__import__("os").environ, RELAY_DATA_DIR=self.tmp.name, RELAY_NO_SMART="1")
        cmd = [sys.executable, str(RELAY_DIR / "hooks" / "route_hook.py")]
        r = subprocess.run(cmd, input=json.dumps({"prompt": "rewrite: hi", "session_id": "x"}).encode(),
                           capture_output=True, env=env, timeout=20)
        self.assertEqual(r.returncode, 0)
        out = json.loads(r.stdout)
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.assertIn("[Relay router]", out["hookSpecificOutput"]["additionalContext"])
        bad = subprocess.run(cmd, input=b"not json", capture_output=True, env=env, timeout=20)
        self.assertEqual(bad.returncode, 0)
        self.assertEqual(bad.stdout, b"")


class TestTools(HookBase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(mcp_server, "_learn", lambda: (learning, self.learn))
        p.start()
        self.addCleanup(p.stop)

    def call(self, name, **args):
        return mcp_server.TOOL_HANDLERS[name](args, lambda: None)

    def text(self, res):
        return res["content"][0]["text"]

    def test_set_mode_returns_instructions(self):
        self.send("translate to hindi: good morning")
        res = self.call("set_mode", mode="free", session="s1", prompt="translate to hindi: good morning")
        self.assertFalse(res["isError"])
        self.assertIn("mode: free", self.text(res))
        self.assertEqual(route_hook.load_state()["sessions"]["s1"]["mode"], "free")

    def test_set_mode_default(self):
        self.call("set_mode", mode="decider", session="s9", default=True)
        self.assertEqual(route_hook.load_state()["default_mode"], "decider")

    def test_set_mode_bad(self):
        self.assertTrue(self.call("set_mode", mode="fast", session="s")["isError"])
        self.assertTrue(self.call("set_mode", mode="free")["isError"])

    def test_set_mode_bad_default_is_a_tool_error(self):
        res = self.call("set_mode", mode="free", session="s7", default="maybe")
        self.assertTrue(res["isError"], res)
        self.assertIn("Invalid argument", self.text(res))
        self.assertNotIn("s7", route_hook.load_state().get("sessions", {}))

    def test_record_comparison_and_feedback(self):
        tid = self.learn.log_task("claude-code", "rewrite_edit", "local", "free", "rewrite: hi")
        self.assertFalse(self.call("record_comparison", task_id=tid, verdict="same", candidate="local")["isError"])
        self.assertFalse(self.call("feedback", task_id=str(tid), rating="Free model")["isError"])
        outs = self.tasks()[-1]["outcomes"]
        self.assertEqual([(o["judge"], o["verdict"]) for o in outs], [("claude", "same"), ("user", "free_better")])

    def test_bad_verdict_and_rating(self):
        tid = self.learn.log_task("claude-code", "chat", "local", "free", "hi")
        self.assertTrue(self.call("record_comparison", task_id=tid, verdict="great")["isError"])
        self.assertTrue(self.call("feedback", task_id=tid, rating="amazing!!")["isError"])
        self.assertTrue(self.call("feedback", task_id="abc", rating="good")["isError"])

    def test_route_advice_logs_task(self):
        res = self.call("route_advice", prompt="summarise this paragraph: the market grew", session="chat1")
        self.assertIn("[Relay router] task #", self.text(res))
        self.assertEqual(self.tasks()[-1]["source"], "claude-chat")

    def test_route_advice_gives_best_fit_with_confidence_and_no_cloud(self):
        # Rule 47 in the Chat tab: best fit among Claude models, confidence and effort, no free cloud
        text = self.text(self.call("route_advice", prompt="translate into hindi: good morning", session="c9"))
        self.assertIn("best fit: Haiku", text)
        self.assertIn("% sure", text)
        self.assertIn("medium effort", text)
        self.assertIn("Sonnet", text)
        self.assertIn("Opus", text)
        self.assertNotIn("delegate", text)
        hard = self.text(self.call("route_advice", prompt="Build a DCF valuation with WACC for a listed company"))
        self.assertIn("best fit: Opus", hard)

    def test_learning_report(self):
        self.learn.log_task("claude-code", "chat", "local", "free", "hi")
        self.assertFalse(self.call("learning_report")["isError"])

    def test_remember_uses_memory_pack(self):
        saved = []

        class FakePack:
            def remember(self, text, personal=True):
                saved.append((text, personal))
        fake_mod = mock.Mock(MemoryPack=FakePack)
        with mock.patch.dict(sys.modules, {"memory_pack": fake_mod}):
            res = self.call("remember", text="He prefers short answers.", personal=False)
        self.assertFalse(res["isError"])
        self.assertEqual(saved, [("He prefers short answers.", False)])


# --------------------------------------------------------------------------- Relay v3: the Haiku router

HAIKU_SAYS = {"model": "opus", "effort": "xhigh", "confidence": 0.93, "category": "analysis_reasoning",
              "why": "Big vague project, quality matters.", "usd": 0.0002, "seconds": 0.4}
UNSURE = ("sonnet", {"haiku": {"conf": 0.4, "checks": 1, "effort": "low", "cost": 0.01, "lean": False},
                     "sonnet": {"conf": 0.6, "checks": 1, "effort": "medium", "cost": 0.05, "lean": False},
                     "opus": {"conf": 0.7, "checks": 1, "effort": "high", "cost": 0.2, "lean": False}})
SURE = ("haiku", {"haiku": {"conf": 0.97, "checks": 9, "effort": "low", "cost": 0.01, "lean": False},
                  "sonnet": {"conf": 0.98, "checks": 9, "effort": "medium", "cost": 0.05, "lean": False},
                  "opus": {"conf": 0.99, "checks": 9, "effort": "high", "cost": 0.2, "lean": False}})
SELF_CONTAINED = ("Explain how compound interest works and give me a simple worked example with a principal of "
                  "one lakh over five years")


class FakeSmart:
    """Stands in for the smart_route module inside the hook: records calls, answers from a script."""

    def __init__(self, answer=HAIKU_SAYS):
        self.answer = answer
        self.calls = []
        self.LAST = {"reason": None}

    def classify(self, text, ctx, config, timeout=2.5, opener=None):
        self.calls.append({"text": text, "ctx": dict(ctx), "timeout": timeout})
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is None:
            self.LAST["reason"] = "timeout"
        return dict(self.answer) if self.answer else None


class HaikuHookBase(HookBase):
    def setUp(self):
        super().setUp()
        self.cfg["smart_router"] = {"enabled": True}
        self.smart = FakeSmart()
        p = mock.patch.dict(sys.modules, {"smart_route": self.smart})
        p.start()
        self.addCleanup(p.stop)


class TestHaikuInTheHook(HaikuHookBase):
    def test_first_message_is_classified_and_haiku_replaces_the_rules_pick(self):
        note = self.send("rewrite this paragraph to sound more formal: hello team")
        self.assertEqual(len(self.smart.calls), 1)
        call = self.smart.calls[0]
        self.assertTrue(call["ctx"]["first"])
        self.assertEqual(call["timeout"], 2.5)
        f = self.turn_file()
        self.assertEqual(f["router"], "haiku")
        self.assertEqual(f["model"], "opus")
        self.assertTrue(f["ask"])
        self.assertEqual(f["options"]["opus"]["effort"], "xhigh")
        self.assertEqual(f["options"]["opus"]["conf"], 0.93)
        self.assertEqual(f["why"], "Big vague project, quality matters.")
        self.assertEqual(f["haiku"]["model"], "opus")
        self.assertIn("Relay's pick: Opus", note)
        self.assertEqual(self.tasks()[-1]["routed_to"], "opus")

    def test_the_answer_is_logged_without_the_message_text(self):
        self.send("rewrite this paragraph to sound more formal: hello team")
        rows = [json.loads(x) for x in (Path(self.tmp.name) / "smart_answers.jsonl").read_text().splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["haiku"], rows[0]["surface"], rows[0]["first"]), ("opus", "code", True))
        self.assertIn("rules", rows[0])
        self.assertNotIn("hello team", json.dumps(rows[0]))

    def test_haiku_that_fails_leaves_the_rules_pick_and_says_rules(self):
        self.smart.answer = None
        self.send("rewrite this paragraph to sound more formal: hello team")
        f = self.turn_file()
        self.assertEqual(f["router"], "rules")
        self.assertEqual(f["model"], "haiku")
        self.assertIsNone(f["haiku"])
        self.assertFalse((Path(self.tmp.name) / "smart_answers.jsonl").exists())

    def test_a_crash_inside_the_router_never_reaches_the_hook(self):
        self.smart.answer = RuntimeError("boom")
        note = self.send("rewrite this paragraph to sound more formal: hello team")
        self.assertIn("Relay's pick: Haiku", note)
        self.assertEqual(self.turn_file()["router"], "rules")

    def test_follow_ups_that_stay_on_the_chat_model_do_not_call_haiku(self):
        self.send("build me a small app that tracks my water intake")
        calls = len(self.smart.calls)
        self.send("yes do it")
        self.send("also make it faster and add the dark theme we talked about")
        self.assertEqual(len(self.smart.calls), calls)
        self.assertEqual(self.turn_file()["router"], "rules")

    def test_a_second_message_the_rules_are_sure_about_does_not_call_haiku(self):
        self.send("first thing here, translate into hindi: good morning")
        self.assertEqual(len(self.smart.calls), 1)
        with mock.patch.object(route_hook, "plan_options", lambda *a, **k: SURE):
            self.send(SELF_CONTAINED)
        self.assertEqual(len(self.smart.calls), 1)
        self.assertEqual(self.turn_file()["router"], "rules")

    def test_a_second_message_the_rules_are_unsure_about_does_call_haiku(self):
        self.send("first thing here, translate into hindi: good morning")
        with mock.patch.object(route_hook, "plan_options", lambda *a, **k: UNSURE):
            self.send(SELF_CONTAINED)
        self.assertEqual(len(self.smart.calls), 2)
        self.assertFalse(self.smart.calls[1]["ctx"]["first"])
        self.assertEqual(self.smart.calls[1]["ctx"]["rules_rec"], "sonnet")
        f = self.turn_file()
        self.assertEqual((f["router"], f["model"]), ("haiku", "opus"))

    def test_sensitive_text_is_never_sent(self):
        self.send("call me on 9876543210 and rewrite this email")
        self.assertEqual(self.smart.calls, [])
        self.assertEqual(self.turn_file()["router"], "rules")

    def test_test_markers_and_explicit_modes_do_not_call_haiku(self):
        self.send("translate into hindi: good morning [relay-test] answer in one line", session="t1")
        self.assertEqual(self.smart.calls, [])
        self.send("mode decider", session="m1")
        self.send("translate into hindi: good evening", session="m1")
        self.assertEqual(self.smart.calls, [])
        self.assertEqual(self.turn_file("m1")["router"], "rules")

    def test_off_without_the_config_section(self):
        del self.cfg["smart_router"]
        self.send("translate into hindi: good morning")
        self.assertEqual(self.smart.calls, [])
        self.cfg["smart_router"] = {"enabled": False}
        self.send("translate into hindi: good night", session="s2")
        self.assertEqual(self.smart.calls, [])

    def test_the_time_limit_comes_from_the_config(self):
        self.cfg["smart_router"]["hook_timeout"] = 1.25
        self.send("translate into hindi: good morning")
        self.assertEqual(self.smart.calls[0]["timeout"], 1.25)

    def test_real_router_against_a_fake_server_sets_haiku_and_a_slow_server_falls_back_to_rules(self):
        from tests.fakes import FakeServer, hang, json_resp
        fake = FakeServer().start()
        self.addCleanup(fake.stop)
        self.cfg["smart_router"] = {"enabled": True, "base_url": fake.base + "/anthropic", "hook_timeout": 0.5}
        self.cfg["api_budget"] = {"monthly_inr": 300, "inr_per_usd": 88}
        answer = {"id": "m", "type": "message", "role": "assistant", "stop_reason": "end_turn",
                  "content": [{"type": "text", "text": json.dumps(
                      {"model": "sonnet", "effort": "high", "confidence": 0.9, "category": "coding_agentic",
                       "why": "Multi-step app work."})}],
                  "usage": {"input_tokens": 100, "cache_read_input_tokens": 5000, "output_tokens": 30}}
        import os
        env = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("RELAY_NO_SMART", None)  # this test needs the real router; patch.dict restores it
        real = [mock.patch.dict(sys.modules, {"smart_route": smart_route}),
                mock.patch.object(smart_route, "_key", lambda name: "sk-ant-test-0123456789")]
        for p in real:
            p.start()
            self.addCleanup(p.stop)
        fake.on("anthropic", "v1/messages", json_resp(answer), json_resp(answer))   # the pick and its think-first answer
        self.send("rewrite this paragraph to sound more formal: hello team", session="real1")
        f = self.turn_file("real1")
        self.assertEqual((f["router"], f["model"]), ("haiku", "sonnet"))
        self.assertEqual(f["options"]["sonnet"]["effort"], "high")
        self.assertGreater(budget.month_spend_inr(), 0)
        for t in threading.enumerate():       # the first message's think-first call must not take the next reply
            if t.name == "first_think":
                t.join(10)
        # a server that sleeps 5 s: the hook is back within the limit and the rules decide
        fake.on("anthropic", "v1/messages", hang(5), hang(5))
        t0 = time.monotonic()
        self.send("rewrite this paragraph to sound more formal: hello again", session="real2")
        self.assertLess(time.monotonic() - t0, 3.0)
        self.assertEqual(self.turn_file("real2")["router"], "rules")
        smart_route._pause(-1)


class TestSurfacePlan(HaikuHookBase):
    """route_hook.surface_plan: the same pick for the Brave extension and the desktop helper (via the server)."""

    def plan(self, text, **kw):
        req = {"text": text, "first": True, "current": "opus", "chat_tokens": 0, "attachments": 0}
        req.update(kw)
        return route_hook.surface_plan(req, self.cfg, smart=self.smart)

    def test_first_message_uses_haiku(self):
        p = self.plan("Build me a small desktop app that reminds me to drink water")
        self.assertEqual((p["router"], p["rec"]), ("haiku", "opus"))
        self.assertTrue(p["ask"])
        self.assertEqual(p["options"]["opus"]["effort"], "xhigh")
        self.assertEqual(p["why"], "Big vague project, quality matters.")
        self.assertEqual(self.smart.calls[0]["ctx"]["current"], "opus")

    def test_sure_follow_up_is_rules_only(self):
        with mock.patch.object(route_hook, "plan_options", lambda *a, **k: SURE):
            p = self.plan(SELF_CONTAINED, first=False, current="sonnet")
        self.assertEqual(p["router"], "rules")
        self.assertEqual(self.smart.calls, [])
        self.assertEqual(p["rec"], "haiku")

    def test_unsure_follow_up_calls_haiku(self):
        with mock.patch.object(route_hook, "plan_options", lambda *a, **k: UNSURE):
            p = self.plan(SELF_CONTAINED, first=False, current="sonnet")
        self.assertEqual(p["router"], "haiku")

    def test_sensitive_text_gets_rules_only_with_the_reason(self):
        p = self.plan("call me on 9876543210 about the deck")
        self.assertEqual(p["router"], "rules")
        self.assertEqual(self.smart.calls, [])
        self.assertIn("sensitive", p["reason"])

    def test_haiku_failure_gives_rules_and_the_reason(self):
        self.smart.answer = None
        p = self.plan("Build me a small desktop app that reminds me to drink water")
        self.assertEqual(p["router"], "rules")
        self.assertEqual(p["reason"], "timeout")
        self.assertIn(p["rec"], ("haiku", "sonnet", "opus"))

    def test_log_records_the_task_and_the_haiku_answer(self):
        p = self.plan("Build me a small desktop app that reminds me to drink water", log=True, session="brave-1",
                      surface="brave")
        self.assertIsNotNone(p["task"])
        task = self.tasks()[-1]
        self.assertEqual(task["source"], "extension")
        rows = [json.loads(x) for x in (Path(self.tmp.name) / "smart_answers.jsonl").read_text().splitlines()]
        self.assertEqual((rows[0]["task"], rows[0]["surface"]), (p["task"], "brave"))

    def test_not_logged_unless_asked(self):
        self.plan("Build me a small desktop app that reminds me to drink water")
        self.assertEqual(self.tasks(), [])

    def test_a_missing_learning_store_still_answers(self):
        with mock.patch.object(route_hook, "_learning", side_effect=ImportError("x")):
            p = self.plan("hello there", current="sonnet")
        self.assertEqual(p["rec"], "sonnet")
        self.assertEqual(p["router"], "rules")

    def test_odd_input_never_raises(self):
        p = route_hook.surface_plan({"text": "", "first": None, "current": "gpt", "chat_tokens": "x",
                                     "attachments": None}, self.cfg, smart=self.smart)
        self.assertIn("router", p)


class TestFiles(unittest.TestCase):
    def test_no_dashes_or_control_characters(self):
        for p in (RELAY_DIR / "hooks" / "route_hook.py", Path(__file__)):
            text = p.read_text(encoding="utf-8")
            self.assertNotIn(chr(0x2013), text, p.name)
            self.assertNotIn(chr(0x2014), text, p.name)
            self.assertEqual([c for c in text if ord(c) < 32 and c not in "\n\r\t"], [], p.name)


if __name__ == "__main__":
    unittest.main()
