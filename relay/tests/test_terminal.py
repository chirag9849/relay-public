"""Relay in the `claude` terminal (4 Dec 2026): the visible line, the status line, a typed "bad".
Temp folders only; no real settings, no key, no network."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
RELAY_DIR = HERE.parent
sys.path.insert(0, str(RELAY_DIR))
sys.path.insert(0, str(RELAY_DIR / "hooks"))

import learning  # noqa: E402
import route_hook  # noqa: E402
import smart_route  # noqa: E402
import statusline  # noqa: E402
import terminal  # noqa: E402

CLI = {"CLAUDE_CODE_ENTRYPOINT": "cli"}
DESK = {"CLAUDE_CODE_ENTRYPOINT": "claude-desktop"}
PLAN = {"model": "sonnet", "ts": 0, "task": 7, "why": "this is debugging",
        "options": {"haiku": {"effort": "low"}, "sonnet": {"effort": "high"}, "opus": {"effort": "high"}}}


class TestPieces(unittest.TestCase):
    def test_entrypoint(self):
        self.assertTrue(terminal.is_terminal(CLI))
        self.assertFalse(terminal.is_terminal(DESK))
        self.assertFalse(terminal.is_terminal({}))
        self.assertTrue(terminal.is_terminal({"RELAY_TERMINAL_LINE": "1"}))
        self.assertFalse(terminal.is_terminal({**CLI, "RELAY_TERMINAL_LINE": "0"}))

    def test_wants_line_and_off_switch(self):
        self.assertTrue(terminal.wants_line({}, CLI))
        self.assertFalse(terminal.wants_line({}, DESK))
        self.assertFalse(terminal.wants_line({"terminal": {"line": "off"}}, CLI))
        self.assertTrue(terminal.wants_line({"terminal": {"line": "always"}}, DESK))
        self.assertTrue(terminal.wants_line({"terminal": {"line": "nonsense"}}, CLI))   # unknown = default "cli"

    def test_dislike_words(self):
        for t in ("bad", "Bad.", " relay bad ", "/relay bad", "didn't like it", "I did not like this answer", "dislike!"):
            self.assertTrue(terminal.dislike_word(t), t)
        for t in ("bad request error in the log", "is this bad?", "not bad", "good", "", "badge"):
            self.assertFalse(terminal.dislike_word(t), t)

    def test_pick_line_names_the_keys_and_never_types_model_name(self):
        line = terminal.pick_line(PLAN, "claude-opus-5-5", None, "Relay cost: Rs 0 this message")
        self.assertIn("Relay: Sonnet, high effort (this is debugging).", line)
        self.assertIn("/model, pick Sonnet, press s", line)
        self.assertIn("/effort, high, s", line)
        self.assertIn("(this chat only)", line)
        self.assertNotIn("/model sonnet", line)     # typed /model <name> would save a default (model-config.md)
        self.assertLess(len(line), 300)

    def test_pick_line_same_model(self):
        line = terminal.pick_line(PLAN, "claude-sonnet-5", "high", "")
        self.assertIn("You are on it.", line)
        self.assertNotIn("/model", line)

    def test_pick_line_no_switch(self):
        line = terminal.pick_line({"model": None, "options": {"opus": {"effort": "high"}}}, "opus", None, "")
        self.assertTrue(line.startswith("Relay: stay on Opus, high effort"), line)
        self.assertNotIn("/model", line)

    def test_paused_file(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            self.assertFalse(terminal.is_paused(base))
            (base / "pause.json").write_text(json.dumps({"paused": True, "until": None}))
            self.assertTrue(terminal.is_paused(base))
            (base / "pause.json").write_text(json.dumps({"paused": True, "until": 100}))
            self.assertFalse(terminal.is_paused(base, now=200))


class TestShownLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        (self.base / "turn_model").mkdir()
        smart_route.LAST.clear()        # an earlier test file in the same run may have left a cost there

    def write_plan(self, session="s1", **kw):
        body = {**PLAN, "ts": time.time(), **kw}
        (self.base / "turn_model" / f"{session}.json").write_text(json.dumps(body))

    def test_line_shown_and_state_saved(self):
        started = time.time() - 1
        self.write_plan()
        line = terminal.shown_line({"session_id": "s1"}, {}, started, env=CLI, usd=None, total=12.0, base=self.base)
        self.assertIn("Relay: Sonnet", line)
        self.assertIn("Relay cost: Rs 0 this message (Rs 12.0 total)", line)
        for plan, usd, want in ((False, 0.00017, "Rs 0.015 on the API (Rs 12.0 total)"),
                                (True, 0.0, "Rs 0, runs on local Claude")):
            self.assertIn("Relay cost: " + want, terminal.shown_line(
                {"session_id": "s1"}, {"smart_router": {"plan": plan}}, started, env=CLI, usd=usd, total=12.0,
                base=self.base))
        st = terminal.read_state("s1", self.base)
        self.assertEqual((st["model"], st["effort"], st["surface"], st["seen"], st["task"]),
                         ("sonnet", "high", "terminal", True, 7))

    def test_desktop_saves_but_does_not_show(self):
        self.write_plan()
        self.assertIsNone(terminal.shown_line({"session_id": "s1"}, {}, time.time() - 1, env=DESK, total=0, base=self.base))
        st = terminal.read_state("s1", self.base)
        self.assertEqual((st["surface"], st["seen"]), ("code", False))

    def test_old_turn_file_is_ignored(self):
        self.write_plan(ts=time.time() - 60)
        self.assertIsNone(terminal.shown_line({"session_id": "s1"}, {}, time.time(), env=CLI, total=0, base=self.base))
        self.assertIsNone(terminal.read_state("s1", self.base))

    def test_never_raises(self):
        self.assertIsNone(terminal.shown_line(None, None, 0, env=CLI, base=self.base))


class TestStatusLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.info = {"session_id": "s1", "model": {"id": "claude-opus-5-5", "display_name": "Opus"},
                     "effort": {"level": "high"}}

    def save(self, **kw):
        terminal.save_state("s1", {"ts": time.time(), "model": "sonnet", "effort": "high", **kw}, self.base)

    def test_no_pick_yet(self):
        self.assertEqual(statusline.relay_line(self.info, self.base), "Relay: no pick yet · you: Opus high")

    def test_pick_differs(self):
        self.save()
        self.assertEqual(statusline.relay_line(self.info, self.base),
                         "Relay: Sonnet high for the last message · you: Opus high · /model, s")

    def test_pick_same(self):
        self.save(model="opus")
        self.assertEqual(statusline.relay_line(self.info, self.base),
                         "Relay: Opus high for the last message · you: Opus high")

    def test_paused(self):
        self.save()
        (self.base / "pause.json").write_text(json.dumps({"paused": True}))
        self.assertTrue(statusline.relay_line(self.info, self.base).startswith("Relay: paused"))

    def test_stale_pick(self):
        terminal.save_state("s1", {"ts": time.time() - 7 * 3600, "model": "sonnet"}, self.base)
        self.assertIn("no pick yet", statusline.relay_line(self.info, self.base))

    def test_missing_fields(self):
        self.assertIn("Relay:", statusline.relay_line({}, self.base))

    def run_script(self, stdin: bytes, env_extra=None):
        env = {**os.environ, "RELAY_DATA_DIR": str(self.base), **(env_extra or {})}
        t0 = time.perf_counter()
        r = subprocess.run([sys.executable, str(RELAY_DIR / "hooks" / "statusline.py")], input=stdin,
                           capture_output=True, env=env, timeout=20)
        return r, time.perf_counter() - t0

    def test_script_end_to_end_and_fast(self):
        self.save()
        r, secs = self.run_script(json.dumps(self.info).encode())
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.decode("utf-8").strip(), "Relay: Sonnet high for the last message · you: Opus high · /model, s")
        t0 = time.perf_counter()
        for _ in range(200):
            statusline.relay_line(self.info, self.base)
        self.assertLess((time.perf_counter() - t0) / 200, 0.01)   # the reading itself, well under 100 ms

    def test_script_bad_input_still_exit_0(self):
        r, _ = self.run_script(b"not json")
        self.assertEqual(r.returncode, 0)
        self.assertTrue(r.stdout.decode("utf-8").startswith("Relay"))

    @unittest.skipIf(os.name == "nt", "uses sh")
    def test_wraps_his_own_status_line(self):
        (self.base / "statusline_next.json").write_text(json.dumps({"command": "cat >/dev/null; echo his line"}))
        r, _ = self.run_script(json.dumps(self.info).encode())
        self.assertEqual(r.stdout.decode().splitlines(), ["his line", "Relay: no pick yet · you: Opus high"])

    @unittest.skipIf(os.name == "nt", "uses sh")
    def test_broken_wrapped_command_shows_relay_only(self):
        (self.base / "statusline_next.json").write_text(json.dumps({"command": "exit 3"}))
        r, _ = self.run_script(json.dumps(self.info).encode())
        self.assertEqual(r.stdout.decode().splitlines(), ["Relay: no pick yet · you: Opus high"])

    def test_off_switch(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            p.write_text(json.dumps({"terminal": {"statusline": False}}))
            self.assertFalse(statusline.relay_on(p))
            p.write_text(json.dumps({}))
            self.assertTrue(statusline.relay_on(p))

    def test_shell_args_windows_prefers_git_bash(self):
        with mock.patch.object(statusline.os, "name", "nt"):
            self.assertEqual(statusline.shell_args("x", env={}, which=lambda n: "C:/Program Files/Git/bin/bash.exe" if n == "bash" else None)[:2],
                             ["C:/Program Files/Git/bin/bash.exe", "-c"])
            self.assertEqual(statusline.shell_args("x", env={}, which=lambda n: None)[1:3], ["-NoProfile", "-Command"])


class TestHookInTheTerminal(unittest.TestCase):
    """route_hook end to end with a temp data folder: the systemMessage and a typed "bad"."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-term-")
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.cfg = {"learning": {"shadow_until": "2000-01-01"}, "router_v5": {"enabled": False}}
        for p in (mock.patch.object(route_hook, "DATA_DIR", d),
                  mock.patch.object(route_hook, "STATE_PATH", d / "hook_state.json"),
                  mock.patch.object(route_hook, "_config", lambda: self.cfg),
                  mock.patch.object(route_hook, "_sensitive", lambda t: []),
                  mock.patch.object(smart_route, "_key", lambda name: None)):
            p.start()
            self.addCleanup(p.stop)
        self.learn = learning.Learning(d / "learning.db", config=self.cfg)

    def send(self, prompt, session="t1"):
        return route_hook.handle({"prompt": prompt, "session_id": session})

    def test_bare_bad_is_a_dislike_in_the_default_mode(self):
        self.send("write a python function that reverses a list")
        before = len(self.learn.export_rows())
        note = self.send("bad")
        rows = self.learn.export_rows()
        self.assertEqual(len(rows), before)                       # no new task for the word
        self.assertIn('rating "bad"', note)
        self.assertEqual([(o["judge"], o["verdict"]) for o in rows[-1]["outcomes"]], [("user", "bad")])

    def test_bad_with_no_task_yet_is_an_ordinary_message(self):
        self.assertNotIn('rating "bad"', self.send("bad", session="new") or "")

    def test_a_sentence_with_bad_is_not_a_dislike(self):
        self.send("write a python function that reverses a list")
        note = self.send("bad request error when I run it")
        self.assertNotIn('rating "bad"', note or "")

    def run_main(self, prompt, env_extra):
        env = {**os.environ, "RELAY_DATA_DIR": self.tmp.name, "RELAY_NO_SMART": "1", **env_extra}
        env.pop("RELAY_TERMINAL_LINE", None)
        env.update({k: v for k, v in env_extra.items()})
        r = subprocess.run([sys.executable, str(RELAY_DIR / "hooks" / "route_hook.py")],
                           input=json.dumps({"prompt": prompt, "session_id": "m1"}).encode(),
                           capture_output=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0)
        return json.loads(r.stdout) if r.stdout else {}

    def test_main_shows_the_line_in_the_terminal_only(self):
        out = self.run_main("rewrite: hi there", CLI)
        self.assertTrue(out.get("systemMessage", "").startswith("Relay: "), out)
        self.assertIn("Relay cost: Rs 0", out["systemMessage"])      # the rest depends on this PC's plan setting
        self.assertIn("additionalContext", out.get("hookSpecificOutput", {}))
        out = self.run_main("rewrite: hi again", DESK)
        self.assertNotIn("systemMessage", out)


if __name__ == "__main__":
    unittest.main()
