"""Edge cases found by an end-to-end run on a fresh clone (2 Dec 2026).

1. A lone UTF-16 surrogate in a JSON body (a browser string cut in the middle of an emoji, sent as "\\ud83d")
   used to make the server answer with an internal error, or with no HTTP answer at all.
2. judge.py imported msvcrt at the top, so on macOS and Linux it, and every module that imports it (chat capture,
   message stats, the picker), could not load.
3. A config.local.json written as the README shows a Windows path (single backslashes) stopped every command with a
   Python traceback, and server.py blamed config.json.

No network beyond 127.0.0.1, no keys, no real Relay: the server runs on a fake.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import relay  # noqa: E402
import server  # noqa: E402

CUT = "a long draft cut in the middle of an emoji \\ud83d"     # JSON text: the escape, not the character


class HandOff:
    """The real Relay's hand-off path: it repeats the user's text back in the answer."""

    def run(self, messages, tier="auto", private=False, think=None, system=None):
        last = [m["content"] for m in messages if m["role"] == "user"][-1]
        yield {"type": "route", "tier": "claude", "reason": "you picked this tier"}
        yield {"type": "handoff", "prompt": last, "url": "https://claude.ai/new"}
        yield {"type": "done", "tier": "claude"}

    def status(self):
        return {}


class LoneSurrogate(unittest.TestCase):
    def setUp(self):
        self.httpd = server.make_server(HandOff(), "127.0.0.1", 0)
        self.httpd.activation_gate = lambda: None
        tmp = tempfile.TemporaryDirectory(prefix="relay-edge-")
        self.addCleanup(tmp.cleanup)
        self.httpd.data_dir = Path(tmp.name)      # never relay/data: /v1/chat/completions logs Open WebUI tasks there
        self.httpd.learning = None
        self.port = self.httpd.server_address[1]
        t = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        self.addCleanup(t.join, 5)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def post(self, path, raw_json: str):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=raw_json.encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode("utf-8")

    def test_the_chat_page_hands_off_instead_of_an_internal_error(self):
        status, body = self.post("/api/chat", '{"messages": [{"role": "user", "content": "%s"}], "tier": "claude"}' % CUT)
        self.assertEqual(status, 200)
        self.assertNotIn("internal error", body)
        self.assertIn("cut in the middle of an emoji �", body)

    def test_the_openai_endpoint_still_answers(self):
        status, body = self.post("/v1/chat/completions",
                                 '{"model": "relay-auto", "messages": [{"role": "user", "content": "%s"}]}' % CUT)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["object"], "chat.completion")

    def test_a_whole_emoji_is_kept(self):
        status, body = self.post("/api/chat",
                                 '{"messages": [{"role": "user", "content": "ok \\ud83d\\ude00"}], "tier": "claude"}')
        self.assertEqual(status, 200)
        self.assertIn("ok \U0001F600", body)

    def test_cleaning_reaches_keys_and_nested_lists(self):
        got = server.well_formed({"a\ud83d": ["x\udc00", {"y": "\ud83d"}], "n": 3, "z": None})
        self.assertEqual(got, {"a�": ["x�", {"y": "�"}], "n": 3, "z": None})


class JudgeLoadsEverywhere(unittest.TestCase):
    def test_judge_imports_and_its_lock_is_exclusive(self):
        import judge     # failed with "No module named 'msvcrt'" off Windows
        with tempfile.TemporaryDirectory() as d:
            with judge.only_one(d) as first:
                with judge.only_one(d) as second:
                    self.assertEqual((first, second), (True, False))
            with judge.only_one(d) as again:
                self.assertTrue(again)


class BrokenLocalConfig(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="relay-cfg-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir, True))
        (self.dir / "config.json").write_text('{"server": {"port": 8765}, "local": {"model": "m"}}', encoding="utf-8")

    def load(self, local_text: str, encoding="utf-8"):
        (self.dir / "config.local.json").write_text(local_text, encoding=encoding)
        return relay.load_config(self.dir / "config.json")

    def test_single_backslashes_name_the_file_and_the_fix(self):
        with self.assertRaises(relay.ConfigError) as got:
            self.load('{"local": {"ollama_exe": "C:\\Users\\me\\ollama.exe"}}')   # one backslash each in the file
        text = str(got.exception)
        self.assertIn("config.local.json", text)
        self.assertIn("forward slashes", text)

    def test_a_list_is_refused_with_a_message_not_an_attribute_error(self):
        with self.assertRaises(relay.ConfigError) as got:
            self.load("[]")
        self.assertIn("one JSON object", str(got.exception))

    def test_a_config_error_is_still_a_json_error_for_reload(self):
        self.assertTrue(issubclass(relay.ConfigError, json.JSONDecodeError))

    def test_a_byte_order_mark_is_fine_in_both_files(self):
        (self.dir / "config.json").write_text('{"server": {"port": 8765}}', encoding="utf-8-sig")
        self.assertEqual(self.load('{"server": {"port": 9000}}', encoding="utf-8-sig")["server"]["port"], 9000)

    def test_the_command_line_prints_one_line_and_exits_2(self):
        import contextlib
        import io
        (self.dir / "config.local.json").write_text("[]", encoding="utf-8")
        from unittest import mock
        err = io.StringIO()
        with mock.patch.object(relay.load_config, "__defaults__", (self.dir / "config.json",)), \
                contextlib.redirect_stderr(err):
            code = relay._cli(["cloud-settings", "--check", str(self.dir)])
        self.assertEqual(code, 2)
        self.assertEqual(len(err.getvalue().strip().splitlines()), 1)
        self.assertIn("config.local.json", err.getvalue())


class BrokenUsageFile(unittest.TestCase):
    """A damaged data/usage.db used to end every command with "sqlite3.DatabaseError: file is not a database"."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="relay-usage-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir, True))
        self.db = self.dir / "usage.db"
        self.db.write_bytes(b"garbage, not a database\n" * 200)

    def test_the_error_names_the_file_and_says_it_is_safe_to_start_fresh(self):
        with self.assertRaises(relay.UsageFileError) as got:
            relay.Usage(self.db)
        text = str(got.exception)
        self.assertIn("usage.db", text)
        self.assertIn("rename or delete it", text)

    def test_the_command_line_prints_one_line_and_exits_2(self):
        import contextlib
        import io
        from unittest import mock
        err = io.StringIO()
        with mock.patch.object(relay, "DB_PATH", self.db), \
                mock.patch.object(relay.Usage.__init__, "__defaults__", (self.db, relay.time.time)), \
                contextlib.redirect_stderr(err):
            code = relay._cli(["status"])
        self.assertEqual(code, 2)
        self.assertEqual(len(err.getvalue().strip().splitlines()), 1)
        self.assertIn("usage.db", err.getvalue())

    def test_a_locked_file_is_not_called_damaged(self):
        # another process holding the file is not damage: never tell the user to delete it
        from unittest import mock
        self.db.unlink()
        locked = sqlite3.OperationalError("database is locked")
        with mock.patch.object(relay.Usage, "_exec", side_effect=locked):
            with self.assertRaises(sqlite3.OperationalError) as got:
                relay.Usage(self.db)
        self.assertNotIsInstance(got.exception, relay.UsageFileError)

    def test_a_healthy_file_still_works(self):
        self.db.unlink()
        relay.Usage(self.db)
        self.assertTrue(self.db.exists())


class LearningUsesTheTestDataFolder(unittest.TestCase):
    """learning.py ignored RELAY_DATA_DIR, so a test that built Learning() with no path opened relay/data/learning.db
    (on the author's PC, his real learning database)."""

    def test_the_default_folder_follows_relay_data_dir(self):
        import os
        import learning
        self.assertEqual(learning.DATA, Path(os.environ["RELAY_DATA_DIR"]))
        self.assertNotEqual(learning.DATA, ROOT / "data")

    def test_open_webui_task_notes_follow_it_too(self):
        import os
        import openwebui_feedback     # server.py wrote data/openwebui_tasks.jsonl there during test_server
        self.assertEqual(openwebui_feedback.DATA, Path(os.environ["RELAY_DATA_DIR"]))


class LocalSettingsReachTheHooks(unittest.TestCase):
    """The README tells users to put their own values in config.local.json. The server merged it, but the Claude Code
    hooks and budget.py read config.json only, so turning the Haiku router off there still left paid calls on."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="relay-local-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir, True))
        (self.dir / "config.json").write_text(json.dumps({
            "smart_router": {"enabled": True, "hook_timeout": 2.5},
            "api_budget": {"monthly_inr": 300, "inr_per_usd": 88},
            "helpers": {"model_hook": True}}), encoding="utf-8")
        (self.dir / "config.local.json").write_text(json.dumps({
            "smart_router": {"enabled": False}, "api_budget": {"monthly_inr": 0},
            "helpers": {"model_hook": False}}), encoding="utf-8")

    def test_every_hook_sees_the_local_values(self):
        from unittest import mock
        sys.path.insert(0, str(ROOT / "hooks"))
        import agent_model_hook
        import route_hook
        import turn_done_hook
        for hook in (route_hook, turn_done_hook, agent_model_hook):
            with mock.patch.object(hook, "RELAY_DIR", self.dir):
                cfg = hook._config()
            self.assertIs(cfg["smart_router"]["enabled"], False, hook.__name__)
            self.assertEqual(cfg["smart_router"]["hook_timeout"], 2.5, hook.__name__)    # merged, not replaced
            self.assertEqual(cfg["api_budget"]["monthly_inr"], 0, hook.__name__)
        with mock.patch.object(agent_model_hook, "RELAY_DIR", self.dir):
            self.assertFalse(agent_model_hook.enabled(agent_model_hook._config()))

    def test_the_spend_cap_follows_the_local_value(self):
        from unittest import mock
        import budget
        with mock.patch.object(budget, "ROOT", self.dir), mock.patch.object(budget, "CONFIG_OVERRIDE", None):
            self.assertEqual(budget.settings()["monthly_inr"], 0.0)

    def test_the_merge_matches_the_server(self):
        import config_file
        self.assertEqual(config_file.load(self.dir), relay.load_config(self.dir / "config.json"))

    def test_a_broken_local_file_is_an_error_the_hooks_already_catch(self):
        import config_file
        (self.dir / "config.local.json").write_text("[]", encoding="utf-8")
        with self.assertRaises(ValueError):
            config_file.load(self.dir)


if __name__ == "__main__":
    unittest.main()
