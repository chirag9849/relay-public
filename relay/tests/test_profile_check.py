"""Relay's text in the Claude profile (profile_check.py, server endpoints, extension helpers; owner 2 Dec 2026)."""
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import profile_check
import server as srv

HERE = Path(__file__).resolve().parent.parent
BLOCK = ("Model advice (Relay):\n1. If the Relay tools are available: call relay route_advice.\n"
         "2. If the Relay tools are not available: say so in one line.")
FILE_TEXT = ("TEXT FOR THE CLAUDE CHAT TAB (desktop app, claude.ai and phone)\n" + "=" * 62 + "\n"
             "Open Claude, Settings, Profile, and paste the lines between the two rows of dashes.\n\n"
             + "-" * 62 + "\n" + BLOCK + "\n" + "-" * 62 + "\n")


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)


class Module(Base):
    def test_expected_is_the_block_between_the_dashes(self):
        (self.dir / profile_check.FILE_NAME).write_text(FILE_TEXT, encoding="utf-8")
        self.assertEqual(profile_check.expected(self.dir), BLOCK)

    def test_windows_line_endings_and_a_bom_read_the_same(self):
        (self.dir / profile_check.FILE_NAME).write_bytes(b"\xef\xbb\xbf" + FILE_TEXT.replace("\n", "\r\n").encode())
        self.assertEqual(profile_check.expected(self.dir), BLOCK)

    def test_no_file_or_a_wrong_shape_gives_none(self):
        self.assertIsNone(profile_check.expected(self.dir))
        (self.dir / profile_check.FILE_NAME).write_text("no dashes here", encoding="utf-8")
        self.assertIsNone(profile_check.expected(self.dir))
        (self.dir / profile_check.FILE_NAME).write_text("-" * 20 + "\nsomething else\n" + "-" * 20, encoding="utf-8")
        self.assertIsNone(profile_check.expected(self.dir))

    @unittest.skipUnless((HERE.parent / "relay-pack" / "build_pack.py").is_file(), "the pack builder is not in this copy")
    def test_the_built_pack_text_is_found(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("bp", HERE.parent / "relay-pack" / "build_pack.py")
        bp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bp)
        if not bp.CHAT_MD.is_file():
            self.skipTest("CHAT-TAB-INSTRUCTIONS.md is only on his PC")
        (self.dir / profile_check.FILE_NAME).write_text(bp.make_chat_text(), encoding="utf-8")
        self.assertTrue(profile_check.expected(self.dir).startswith(profile_check.MARKER))

    def test_record_and_read(self):
        self.assertIsNone(profile_check.read(self.dir))
        self.assertEqual(profile_check.record("match", self.dir, 100.0), {"state": "match", "ts": 100.0})
        self.assertEqual(profile_check.read(self.dir), {"state": "match", "ts": 100.0})
        profile_check.record("old", self.dir, 101.0)
        self.assertEqual(profile_check.read(self.dir)["state"], "old")
        for bad in ("none", "", None, ["match"], "MATCH"):
            with self.assertRaises(ValueError):
                profile_check.record(bad, self.dir, 102.0)
        (self.dir / profile_check.STATE_FILE).write_text("broken", encoding="utf-8")
        self.assertIsNone(profile_check.read(self.dir))


class Server(Base):
    def call(self, path, body=None, origin=None):
        url = f"http://127.0.0.1:{self.s.server_address[1]}{path}"
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            e.close()
            return e.code, None

    def setUp(self):
        super().setUp()
        self.s = srv.make_server(mock.Mock(), "127.0.0.1", 0)
        self.s.data_dir = self.dir
        self.s.clock = lambda: 500.0
        t = threading.Thread(target=self.s.serve_forever, daemon=True)
        t.start()
        self.addCleanup(self.s.server_close)
        self.addCleanup(self.s.shutdown)

    def test_the_text_is_served_and_none_without_the_file(self):
        relay_dir = self.dir / "relay"
        relay_dir.mkdir()
        with mock.patch.object(profile_check, "HERE", relay_dir):
            self.assertEqual(self.call("/api/profile_text"), (200, {"text": None}))
            (relay_dir / profile_check.FILE_NAME).write_text(FILE_TEXT, encoding="utf-8")
            self.assertEqual(self.call("/api/profile_text"), (200, {"text": BLOCK}))

    def test_one_word_is_kept_and_anything_else_refused(self):
        self.assertEqual(self.call("/profile_check", {"state": "match"}), (200, {"ok": True, "state": "match"}))
        self.assertEqual(profile_check.read(self.dir), {"state": "match", "ts": 500.0})
        codes = [self.call("/profile_check", b)[0] for b in ({"state": "none"}, {}, [], {"state": ["old"]}, {"text": BLOCK})]
        self.assertEqual(codes, [400] * 5)
        self.assertEqual(profile_check.read(self.dir)["state"], "match")

    def test_a_web_page_may_not_post_it(self):
        self.assertEqual(self.call("/profile_check", {"state": "match"}, origin="https://example.com")[0], 403)
        self.assertIsNone(profile_check.read(self.dir))


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Extension(unittest.TestCase):
    def node(self, expr):
        js = ("const L = require(%s); process.stdout.write(JSON.stringify(%s));"
              % (json.dumps(str(HERE / "ext" / "logic.js")), expr))
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout) if out.stdout else None

    def state(self, account):
        return self.node("L.profileState(L.markedStrings(%s), %s)" % (json.dumps(account), json.dumps(BLOCK)))

    def test_word_for_word_with_his_own_text_around_it_is_a_match(self):
        prefs = "My own rule.\r\n\r\n" + BLOCK.replace("\n", "\r\n").replace(": call", ":  call") + "\n\nMore of mine."
        self.assertEqual(self.state({"uuid": "x", "settings": {"a": 1}, "conversation_preferences": prefs}), "match")
        self.assertEqual(self.state({"deep": [{"x": {"y": BLOCK}}]}), "match")

    def test_another_relay_text_is_old(self):
        self.assertEqual(self.state({"p": "Model advice (Relay):\n1. An older first point."}), "old")
        self.assertEqual(self.state({"p": BLOCK.replace("one line", "two lines")}), "old")

    def test_no_relay_text_or_nothing_to_compare_sends_nothing(self):
        self.assertIsNone(self.state({"p": "My own rule only.", "n": 3, "list": [None, True]}))
        self.assertIsNone(self.state(None))
        self.assertIsNone(self.node("L.profileState(['Model advice (Relay): x'], '')"))

    def test_only_strings_with_the_marker_are_kept(self):
        got = self.node("L.markedStrings({a: 'private words', b: ['Model advice (Relay): x', 'other'], c: {d: 7}})")
        self.assertEqual(got, ["Model advice (Relay): x"])


if __name__ == "__main__":
    unittest.main()
