"""Tests for mcp_server.py (Relay's MCP bridge for Claude).

Standard library unittest only. No network, no Ollama, no API keys, and nothing is written
into the project's data folder: every test uses a scripted FakeRelay, and the end-to-end
test runs the server with its hidden --fake flag.

Run:  python -m unittest tests.test_mcp -v   (from the relay folder)
"""
from __future__ import annotations

import io
import json
import logging
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import mcp_server as ms  # noqa: E402

logging.getLogger("relay_mcp").setLevel(logging.CRITICAL)  # keep expected tracebacks quiet

DASHES = ("\u2013", "\u2014")


class FakeRelay:
    """Scripted stand-in for relay.Relay: records ask() calls and returns canned results."""

    def __init__(self, result=None, status=None, raise_on_ask=None, raise_on_status=None, cfg=None):
        self.result = result
        self._status = status
        self.raise_on_ask = raise_on_ask
        self.raise_on_status = raise_on_status
        self.cfg = cfg if cfg is not None else {"local": {"max_input_chars": 45000}}
        self.calls = []

    def ask(self, prompt, tier="auto", private=False, think=None, system=None, history=None):
        self.calls.append({"prompt": prompt, "tier": tier, "private": private, "think": think, "system": system})
        if self.raise_on_ask:
            raise self.raise_on_ask
        if self.result is not None:
            return dict(self.result)
        return cloud_result()

    def status(self):
        if self.raise_on_status:
            raise self.raise_on_status
        return self._status or sample_status()


def cloud_result(text="The answer.", **over):
    r = {"text": text, "tier": "cloud", "provider": "openrouter", "model": "inclusionai/ling-3.2-flash:free",
         "reason": "you picked this tier", "handoff": None, "errors": [], "fallbacks": []}
    r.update(over)
    return r


def sample_status():
    return {
        "local": {"running": True, "model_installed": True, "models": ["qwen3.8:27b"], "model": "qwen3.8:27b"},
        "cloud": [
            {"name": "gemini", "label": "Google Gemini (free tier)", "has_key": True, "key_env": "GEMINI_API_KEY",
             "signup": "https://aistudio.google.com/apikey", "enabled": True, "used_today": 3, "daily_limit": None,
             "blocked": None,
             "models": [{"id": "gemini-3.8-flash", "used_today": 3, "daily_limit": 20,
                         "blocked": "out of free quota"},
                        {"id": "gemini-3.5-flash-lite", "used_today": 0, "daily_limit": 500, "blocked": None}]},
            {"name": "openrouter", "label": "OpenRouter (free models)", "has_key": True,
             "key_env": "OPENROUTER_API_KEY", "signup": "https://openrouter.ai/keys", "enabled": True,
             "used_today": 3, "daily_limit": 50, "blocked": None,
             "models": [{"id": "inclusionai/ling-3.2-flash:free", "used_today": 3, "daily_limit": None,
                         "blocked": None}]},
            {"name": "groq", "label": "Groq (free tier)", "has_key": False, "key_env": "GROQ_API_KEY",
             "signup": "https://console.groq.com/keys", "enabled": True, "used_today": 0, "daily_limit": None,
             "blocked": None, "models": [{"id": "openai/gpt-oss-120b", "used_today": 0, "daily_limit": 1000,
                                          "blocked": None}]},
        ],
        "cloud_ready": 2,
        "today": [],
    }


def req(method, params=None, mid=1):
    m = {"jsonrpc": "2.0", "id": mid, "method": method}
    if params is not None:
        m["params"] = params
    return m


def call(fake, name, arguments=None, mid=7):
    resp = ms.handle_message(req("tools/call", {"name": name, "arguments": arguments or {}}, mid), lambda: fake)
    return resp


def text_of(resp):
    content = resp["result"]["content"]
    assert len(content) == 1 and content[0]["type"] == "text"
    return content[0]["text"]


# --------------------------------------------------------------------------- protocol basics

class TestProtocol(unittest.TestCase):
    def test_initialize_echoes_supported_versions(self):
        for v in ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"):
            resp = ms.handle_message(req("initialize", {"protocolVersion": v, "capabilities": {},
                                                        "clientInfo": {"name": "t", "version": "0"}}), FakeRelay)
            self.assertEqual(resp["result"]["protocolVersion"], v)
            self.assertEqual(resp["id"], 1)
            self.assertEqual(resp["jsonrpc"], "2.0")

    def test_initialize_unknown_or_missing_version_falls_back(self):
        for params in ({"protocolVersion": "1999-01-01"}, {"protocolVersion": 5}, {}, None):
            resp = ms.handle_message(req("initialize", params), FakeRelay)
            self.assertEqual(resp["result"]["protocolVersion"], "2025-06-18")

    def test_initialize_shape_and_instructions(self):
        r = ms.handle_message(req("initialize", {"protocolVersion": "2025-06-18"}), FakeRelay)["result"]
        self.assertEqual(r["capabilities"], {"tools": {}})
        self.assertEqual(r["serverInfo"], {"name": "relay", "version": "1.0.0"})
        instr = r["instructions"]
        self.assertLess(len(instr), 1800)
        for word in ("PERMISSION RULE", "auto-delegate", "private=true", "files", "local", "cloud"):
            self.assertIn(word, instr)
        for d in DASHES:
            self.assertNotIn(d, instr)

    def test_notifications_get_no_reply(self):
        for method in ("notifications/initialized", "notifications/cancelled", "notifications/whatever",
                       "tools/list"):
            msg = {"jsonrpc": "2.0", "method": method, "params": {}}
            self.assertIsNone(ms.handle_message(msg, FakeRelay), method)

    def test_client_response_is_ignored(self):
        self.assertIsNone(ms.handle_message({"jsonrpc": "2.0", "id": 3, "result": {}}, FakeRelay))

    def test_ping(self):
        self.assertEqual(ms.handle_message(req("ping", mid="abc"), FakeRelay),
                         {"jsonrpc": "2.0", "id": "abc", "result": {}})

    def test_unknown_method(self):
        resp = ms.handle_message(req("resources/list", {}, 9), FakeRelay)
        self.assertEqual(resp["id"], 9)
        self.assertEqual(resp["error"]["code"], -32601)

    def feed(self, line):
        """What the real read loop writes for one line, or None when it writes nothing."""
        out = io.StringIO()
        with self.assertNoLogs("relay_mcp", "ERROR"):  # the loop logs, not raises, so silence is not enough
            ms.StdioServer(FakeRelay, out).serve(io.BytesIO(line) if isinstance(line, bytes) else io.StringIO(line))
        return json.loads(out.getvalue()) if out.getvalue() else None

    def test_malformed_json(self):
        for bad in ('{"jsonrpc": "2.0", "id": 1, "method": ', "not json", b"{\xff\xfe"):
            resp = self.feed(bad)
            self.assertEqual(resp["error"]["code"], -32700)
            self.assertIsNone(resp["id"])
        self.assertIsNone(self.feed("   "))

    def test_bom_prefixed_line_is_accepted(self):
        for line in ('﻿{"jsonrpc":"2.0","id":7,"method":"ping"}',
                     b'\xef\xbb\xbf{"jsonrpc":"2.0","id":7,"method":"ping"}'):
            resp = self.feed(line)
            self.assertEqual(resp, {"jsonrpc": "2.0", "id": 7, "result": {}})
        self.assertIsNone(self.feed("﻿  "))

    def test_invalid_requests(self):
        self.assertEqual(ms.handle_message("hello", FakeRelay)["error"]["code"], -32600)
        self.assertEqual(ms.handle_message({"jsonrpc": "2.0", "id": 2}, FakeRelay)["error"]["code"], -32600)
        self.assertEqual(ms.handle_message({"jsonrpc": "2.0", "id": 2, "method": 5}, FakeRelay)["error"]["code"],
                         -32600)
        self.assertEqual(ms.handle_message(req("tools/list", [1, 2]), FakeRelay)["error"]["code"], -32602)

    def test_batch(self):
        out = ms.handle_message([req("ping", mid=1), {"jsonrpc": "2.0", "method": "notifications/initialized"},
                                 req("ping", mid=2)], FakeRelay)
        self.assertEqual([r["id"] for r in out], [1, 2])

    def test_unknown_tool(self):
        resp = call(FakeRelay(), "rm_rf")
        self.assertEqual(resp["error"]["code"], -32602)

    def test_non_object_arguments(self):
        resp = ms.handle_message(req("tools/call", {"name": "delegate", "arguments": "hi"}), FakeRelay)
        self.assertTrue(resp["result"]["isError"])


class TestToolsList(unittest.TestCase):
    def setUp(self):
        self.tools = {t["name"]: t for t in ms.handle_message(req("tools/list"), FakeRelay)["result"]["tools"]}

    def test_names(self):
        self.assertEqual(set(self.tools), {"delegate", "relay_status", "set_mode", "record_comparison", "feedback", "route_advice", "remember", "learning_report"})
        for t in self.tools.values():
            self.assertIsInstance(t["description"], str)
            self.assertEqual(t["inputSchema"]["type"], "object")

    def test_delegate_schema(self):
        d = self.tools["delegate"]
        s = d["inputSchema"]
        self.assertEqual(s["required"], ["prompt"])
        p = s["properties"]
        self.assertEqual(set(p), {"prompt", "files", "tier", "private", "think", "system", "task_id"})
        self.assertEqual(p["prompt"]["type"], "string")
        self.assertIn("cannot see this conversation", p["prompt"]["description"])
        self.assertEqual(p["files"], {**p["files"], "type": "array", "items": {"type": "string"}})
        self.assertEqual(p["tier"]["enum"], ["auto", "local", "cloud"])
        self.assertEqual(p["tier"]["default"], "cloud")
        self.assertEqual(p["private"]["type"], "boolean")
        self.assertEqual(p["think"]["type"], "boolean")
        self.assertEqual(p["system"]["type"], "string")
        self.assertIs(d["annotations"]["readOnlyHint"], False)
        self.assertIs(d["annotations"]["openWorldHint"], True)

    def test_status_schema(self):
        s = self.tools["relay_status"]
        self.assertEqual(s["inputSchema"]["properties"], {})
        self.assertIs(s["annotations"]["readOnlyHint"], True)

    def test_json_serialisable_and_no_dashes(self):
        blob = json.dumps(self.tools, ensure_ascii=False)
        for d in DASHES:
            self.assertNotIn(d, blob)


# --------------------------------------------------------------------------- delegate

class TestDelegate(unittest.TestCase):
    def test_happy_path(self):
        fake = FakeRelay()
        resp = call(fake, "delegate", {"prompt": "Summarise: cats are nice."})
        r = resp["result"]
        self.assertFalse(r["isError"])
        text = text_of(resp)
        self.assertEqual(text, "[Relay] cloud via openrouter/inclusionai/ling-3.2-flash:free "
                               "(you picked this tier)\n\nThe answer.")
        self.assertEqual(fake.calls, [{"prompt": "Summarise: cats are nice.", "tier": "cloud",
                                       "private": False, "think": None, "system": None}])

    def test_arguments_pass_through(self):
        fake = FakeRelay(result=cloud_result(tier="local", provider="ollama", model="qwen3.8:27b",
                                             reason="private mode: nothing leaves this PC"))
        resp = call(fake, "delegate", {"prompt": "x", "tier": "LOCAL", "private": True, "think": True,
                                       "system": "Be brief."})
        self.assertFalse(resp["result"]["isError"])
        self.assertEqual(fake.calls[0], {"prompt": "x", "tier": "local", "private": True, "think": True,
                                         "system": "Be brief."})
        self.assertTrue(text_of(resp).startswith("[Relay] local via ollama/qwen3.8:27b (private mode"))
        self.assertNotIn("cloud tier was unavailable", text_of(resp))

    def test_auto_tier(self):
        fake = FakeRelay()
        call(fake, "delegate", {"prompt": "x", "tier": "auto", "think": False})
        self.assertEqual(fake.calls[0]["tier"], "auto")
        self.assertIs(fake.calls[0]["think"], False)

    def test_fallback_notes(self):
        fb = [{"type": "fallback", "from": "gemini/gemini-3.8-flash", "error": "out of free quota (HTTP 429)"}]
        fake = FakeRelay(result=cloud_result(fallbacks=fb))
        text = text_of(call(fake, "delegate", {"prompt": "x"}))
        lines = text.split("\n")
        self.assertTrue(lines[0].startswith("[Relay] cloud via openrouter/"))
        self.assertEqual(lines[1], "[Relay] gemini/gemini-3.8-flash failed, so Relay tried the next option: "
                                   "out of free quota (HTTP 429)")
        self.assertEqual(lines[2], "")
        self.assertEqual(lines[3], "The answer.")

    def test_local_fallback_is_noted(self):
        for reason in ("no free cloud quota or keys available, so local",
                       "every free cloud option failed or is out of quota, so local"):
            fake = FakeRelay(result=cloud_result(text="local answer", tier="local", provider="ollama",
                                                 model="qwen3.8:27b", reason=reason))
            resp = call(fake, "delegate", {"prompt": "x"})
            self.assertFalse(resp["result"]["isError"])
            self.assertIn("local fallback", text_of(resp))
            self.assertTrue(text_of(resp).endswith("\n\nlocal answer"))

    def test_no_fallback_note_when_local_was_asked(self):
        fake = FakeRelay(result=cloud_result(tier="local", provider="ollama", model="q",
                                             reason="you picked this tier"))
        self.assertNotIn("fallback", text_of(call(fake, "delegate", {"prompt": "x", "tier": "local"})))

    def test_cloud_fallback_from_local_is_flagged(self):
        res = cloud_result(reason="Ollama is not running, so the free cloud answered instead")
        res["fell_back_to_cloud"] = True
        text = text_of(call(FakeRelay(result=res), "delegate", {"prompt": "x", "tier": "auto"}))
        self.assertIn("left this PC", text)

    def test_no_cloud_fallback_note_for_plain_cloud_answer(self):
        text = text_of(call(FakeRelay(result=cloud_result()), "delegate", {"prompt": "x"}))
        self.assertNotIn("left this PC", text)

    def test_long_input_warning_for_local(self):
        fake = FakeRelay(result=cloud_result(tier="local", provider="ollama", model="q",
                                             reason="private mode: nothing leaves this PC"),
                         cfg={"local": {"max_input_chars": 100}})
        text = text_of(call(fake, "delegate", {"prompt": "y" * 500, "private": True}))
        self.assertIn("may have seen only part", text)

    def test_claude_tier(self):
        fake = FakeRelay(result={"text": "", "tier": "claude", "provider": None, "model": None,
                                 "reason": "the local model judged this a claude task", "handoff": "prompt",
                                 "errors": [], "fallbacks": []})
        resp = call(fake, "delegate", {"prompt": "Refactor my whole codebase", "tier": "auto"})
        self.assertFalse(resp["result"]["isError"])
        self.assertEqual(text_of(resp), "Relay's router judged this needs Claude-level work. "
                                        "No free model was used; handle it yourself.")

    def test_errors_without_text_is_error(self):
        fake = FakeRelay(result=cloud_result(text="", tier="local", provider="ollama", model="qwen3.8:27b",
                                             reason="no free cloud quota or keys available, so local",
                                             errors=["local model failed: cannot reach the server. Is Ollama running?"]))
        resp = call(fake, "delegate", {"prompt": "x"})
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("local model failed: cannot reach the server", text_of(resp))

    def test_empty_answer_without_errors_is_error(self):
        resp = call(FakeRelay(result=cloud_result(text="   ")), "delegate", {"prompt": "x"})
        self.assertTrue(resp["result"]["isError"])

    def test_errors_with_text_are_warnings(self):
        fake = FakeRelay(result=cloud_result(text="partial", errors=["openrouter stopped mid-answer: boom"]))
        resp = call(fake, "delegate", {"prompt": "x"})
        self.assertFalse(resp["result"]["isError"])
        text = text_of(resp)
        self.assertIn("[Relay] Warning: openrouter stopped mid-answer: boom", text)
        self.assertTrue(text.endswith("\n\npartial"))

    def test_exceptions_become_is_error(self):
        resp = call(FakeRelay(raise_on_ask=RuntimeError("database locked")), "delegate", {"prompt": "x"})
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("database locked", text_of(resp))

        def broken_factory():
            raise FileNotFoundError("config.json missing")
        resp = ms.handle_message(req("tools/call", {"name": "delegate", "arguments": {"prompt": "x"}}),
                                 broken_factory)
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("config.json missing", text_of(resp))

    def test_bad_arguments(self):
        fake = FakeRelay()
        for args in ({}, {"prompt": ""}, {"prompt": "   "}, {"prompt": 5}, {"prompt": "x", "tier": "claude"},
                     {"prompt": "x", "tier": "turbo"}, {"prompt": "x", "files": 5},
                     {"prompt": "x", "private": "maybe"}, {"prompt": "x", "system": ["a"]}):
            resp = call(fake, "delegate", args)
            self.assertTrue(resp["result"]["isError"], args)
        self.assertEqual(fake.calls, [])


class TestDelegateTaskPrivacy(unittest.TestCase):
    """The learning task a delegate creates says whether the text is sensitive (it then stays out of shared counts)."""

    def logged(self, **args):
        got = []

        class Learn:
            def log_task(self, *a, **k):
                got.append(k.get("sensitive"))
                return 5

            def update_task(self, *a, **k):
                pass

        class Module:
            categorize = staticmethod(lambda text: "other")

        env = {k: v for k, v in os.environ.items() if k not in ("RELAY_FAKE", "RELAY_NO_LEARNING")}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(ms, "_learn", lambda: (Module, Learn())):
            call(FakeRelay(), "delegate", args)
        return got

    def test_plain_text_is_not_sensitive(self):
        self.assertEqual(self.logged(prompt="Summarise: cats are nice."), [False])

    def test_sensitive_text_or_private_mode_is(self):
        self.assertEqual(self.logged(prompt="Reply to someone@example.com politely."), [True])
        self.assertEqual(self.logged(prompt="Summarise: cats are nice.", private=True), [True])

    def test_sensitive_text_in_an_attached_file_is(self):
        with tempfile.TemporaryDirectory(prefix="relay mcp test ") as d:
            f = Path(d) / "contacts.txt"
            f.write_text("write to someone@example.com", encoding="utf-8")
            self.assertEqual(self.logged(prompt="Summarise this file.", files=[str(f)]), [True])


class TestDelegateFiles(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="relay mcp test ")
        self.dir = Path(self._tmp.name) / "folder with spaces"
        self.dir.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name, text=None, data=None, encoding="utf-8"):
        p = self.dir / name
        if data is not None:
            p.write_bytes(data)
        else:
            p.write_text(text, encoding=encoding)
        return str(p)

    def test_mixed_files(self):
        good = self.write("my notes.txt", "Hello caf\u00e9 \u65e5\u672c\nline two\n")
        binary = self.write("image.bin", data=b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRsecretbinary")
        big = self.write("big.txt", "\u00a7" * 250_000)
        empty = self.write("empty.txt", "")
        utf16 = self.write("utf16.txt", "wide text here", encoding="utf-16")
        missing = str(self.dir / "nope.txt")
        fake = FakeRelay()
        resp = call(fake, "delegate", {"prompt": "Summarise these.",
                                       "files": [good, binary, missing, big, empty, utf16, "relative.txt",
                                                 str(self.dir), good]})
        self.assertFalse(resp["result"]["isError"])
        prompt = fake.calls[0]["prompt"]
        self.assertTrue(prompt.startswith("Summarise these.\n\n"))
        self.assertIn(f"===== FILE: {good} =====\nHello caf\u00e9 \u65e5\u672c\nline two\n", prompt)
        self.assertIn(f"===== END OF FILE: {good} =====", prompt)
        self.assertNotIn("secretbinary", prompt)
        self.assertNotIn(f"FILE: {binary}", prompt)
        self.assertEqual(prompt.count("\u00a7"), 200_000)
        self.assertIn("wide text here", prompt)
        self.assertIn("[Relay: this file is empty.]", prompt)
        self.assertEqual(prompt.count(f"===== FILE: {good} ====="), 1)

        text = text_of(resp)
        header = text.split("\n\n")[0]
        self.assertIn(f"included {good} (", header)
        self.assertIn(f"skipped {binary} (binary file)", header)
        self.assertIn(f"skipped {missing} (file not found)", header)
        self.assertIn(f"truncated {big} to its first 200,000 characters", header)
        self.assertIn("skipped relative.txt (not an absolute path)", header)
        self.assertIn(f"skipped {self.dir} (a folder, not a file)", header)
        self.assertIn(f"skipped {good} (listed twice)", header)
        self.assertTrue(text.endswith("\n\nThe answer."))

    def test_total_cap(self):
        marks = ["\u00c6", "\u00d8", "\u00c5", "\u00df"]  # letters that never occur in paths or Relay's text
        paths = [self.write(f"f{i}.txt", m * 190_000) for i, m in enumerate(marks)]
        fake = FakeRelay()
        resp = call(fake, "delegate", {"prompt": "P", "files": paths})
        prompt = fake.calls[0]["prompt"]
        self.assertEqual([prompt.count(m) for m in marks], [190_000, 190_000, 20_000, 0])
        header = text_of(resp).split("\n\n")[0]
        self.assertIn(f"included {paths[0]}", header)
        self.assertIn(f"included {paths[1]}", header)
        self.assertIn(f"truncated {paths[2]} to its first 20,000 characters", header)
        self.assertIn("400,000 character total", header)
        self.assertIn(f"skipped {paths[3]} (the 400,000 character total", header)

    def test_single_string_files_and_missing_only(self):
        fake = FakeRelay()
        missing = str(self.dir / "gone.txt")
        resp = call(fake, "delegate", {"prompt": "Do it.", "files": missing})
        self.assertFalse(resp["result"]["isError"])
        self.assertEqual(fake.calls[0]["prompt"], "Do it.")
        self.assertIn(f"skipped {missing} (file not found)", text_of(resp))


class TestDelegateDocuments(unittest.TestCase):
    """delegate converts PDFs and Office files with MarkItDown (always a fake converter here)."""

    def setUp(self):
        import relay
        self.relay = relay
        self._tmp = tempfile.TemporaryDirectory(prefix="relay mcp docs ")
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name) / "my files"
        self.dir.mkdir()
        self.ok = self.script("fake_ok.py", 'import os, sys\nsys.stdout.reconfigure(encoding="utf-8")\n'
                              'print("# Fake Markdown for", os.path.basename(sys.argv[1]))\n'
                              'print("\\u0928\\u092e\\u0938\\u094d\\u0924\\u0947")\n')
        self.fail_ = self.script("fake_fail.py", 'import sys\nsys.stderr.write("boom: bad file\\n")\nsys.exit(2)\n')
        self.big = self.script("fake_big.py", 'import sys\nsys.stdout.write("\\u00c6" * 250000)\n')

    def script(self, name, body):
        p = self.dir.parent / name
        p.write_text(body, encoding="utf-8")
        return [sys.executable, str(p)]

    def doc(self, name, data=b"%PDF-1.7\x00binary"):
        p = self.dir / name
        p.write_bytes(data)
        return str(p)

    def delegate(self, files, converter):
        fake = FakeRelay()
        with mock.patch.object(self.relay, "MARKITDOWN_OVERRIDE", converter):
            resp = call(fake, "delegate", {"prompt": "Summarise.", "files": files})
        return fake, resp

    def test_pdf_and_docx_are_converted(self):
        pdf, docx, txt = self.doc("Q3 report.pdf"), self.doc("memo.docx"), self.doc("n.txt", b"plain")
        fake, resp = self.delegate([pdf, docx, txt], self.ok)
        self.assertFalse(resp["result"]["isError"])
        prompt = fake.calls[0]["prompt"]
        self.assertIn(f"===== FILE: {pdf} =====\n# Fake Markdown for Q3 report.pdf", prompt)
        self.assertIn("# Fake Markdown for memo.docx", prompt)
        self.assertIn("नमस्ते", prompt)
        self.assertIn("plain", prompt)
        self.assertNotIn("binary", prompt)
        header = text_of(resp).split("\n\n")[0]
        self.assertIn(f"included {pdf} (", header)
        self.assertIn("converted with MarkItDown", header)

    def test_converter_missing_is_a_skip_note(self):
        pdf = self.doc("a.pdf")
        fake = FakeRelay()
        with mock.patch.object(self.relay, "find_markitdown", return_value=None):
            resp = call(fake, "delegate", {"prompt": "P", "files": [pdf]})
        self.assertFalse(resp["result"]["isError"])
        self.assertEqual(fake.calls[0]["prompt"], "P")
        self.assertIn(f"skipped {pdf} (MarkItDown is not installed, so this PDF was skipped)", text_of(resp))

    def test_converter_failure_is_a_skip_note(self):
        pdf = self.doc("bad.pdf")
        fake, resp = self.delegate([pdf], self.fail_)
        self.assertFalse(resp["result"]["isError"])
        self.assertEqual(fake.calls[0]["prompt"], "Summarise.")
        self.assertIn(f"skipped {pdf} (conversion failed: boom: bad file)", text_of(resp))

    def test_converted_text_respects_caps(self):
        a, b, c = self.doc("a.pdf"), self.doc("b.pdf"), self.doc("c.pdf")
        fake, resp = self.delegate([a, b, c], self.big)
        prompt = fake.calls[0]["prompt"]
        self.assertEqual(prompt.count("Æ"), 400_000)
        header = text_of(resp).split("\n\n")[0]
        self.assertIn(f"truncated {a} to its first 200,000 characters", header)
        self.assertIn("converted with MarkItDown", header)
        self.assertIn(f"skipped {c} (the 400,000 character total", header)

    def test_duplicates_relative_and_folders_still_handled(self):
        pdf = self.doc("a.pdf")
        fake, resp = self.delegate([pdf, pdf, "rel.pdf", str(self.dir)], self.ok)
        header = text_of(resp).split("\n\n")[0]
        self.assertIn(f"skipped {pdf} (listed twice)", header)
        self.assertIn("skipped rel.pdf (not an absolute path)", header)
        self.assertIn("(a folder, not a file)", header)
        self.assertEqual(fake.calls[0]["prompt"].count(f"===== FILE: {pdf} ====="), 1)

    def test_tool_text_mentions_documents(self):
        tool = {t["name"]: t for t in ms.TOOLS}["delegate"]
        self.assertIn("PDFs, Word, PowerPoint and Excel files are converted to text automatically",
                      tool["description"])
        self.assertIn("PDF", tool["inputSchema"]["properties"]["files"]["description"])


class TestStatus(unittest.TestCase):
    def test_summary(self):
        resp = call(FakeRelay(), "relay_status")
        self.assertFalse(resp["result"]["isError"])
        text = text_of(resp)
        self.assertIn("Local: ready (qwen3.8:27b", text)
        self.assertIn("Cloud options ready now: 2", text)
        self.assertIn("Google Gemini (free tier) [gemini]: key yes", text)
        self.assertIn("gemini-3.8-flash: used today 3 / 20, blocked: out of free quota", text)
        self.assertIn("[openrouter]: key yes, used today 3 / 50", text)
        self.assertIn("[groq]: key no", text)
        if sys.platform == "win32":
            self.assertIn("set user env var GROQ_API_KEY", text)
        else:  # macOS: Keychain line, Linux: export line
            import relay as relay_core
            self.assertIn(relay_core.key_hint("GROQ_API_KEY"), text)
        for d in DASHES:
            self.assertNotIn(d, text)

    def test_not_ready(self):
        st = sample_status()
        st["local"] = {"running": False, "model_installed": False, "detail": "cannot reach the server",
                       "model": "qwen3.8:27b"}
        st["cloud_ready"] = 0
        text = text_of(call(FakeRelay(status=st), "relay_status"))
        self.assertIn("Local: NOT ready. Ollama is not reachable", text)
        self.assertIn("will use the local model", text)
        st["local"] = {"running": True, "model_installed": False, "model": "qwen3.8:27b"}
        self.assertIn("ollama pull qwen3.8:27b", text_of(call(FakeRelay(status=st), "relay_status")))

    def test_status_exception(self):
        resp = call(FakeRelay(raise_on_status=OSError("disk gone")), "relay_status")
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("disk gone", text_of(resp))


class TestStyle(unittest.TestCase):
    def test_no_em_or_en_dashes_in_sources(self):
        for path in (ROOT / "mcp_server.py", Path(__file__)):
            src = path.read_text(encoding="utf-8")
            for d in DASHES:
                self.assertNotIn(d, src, path.name)


# --------------------------------------------------------------------------- end to end

class TestEndToEnd(unittest.TestCase):
    """Run `python mcp_server.py --fake` over real stdin/stdout pipes."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="relay e2e ")
        env = dict(os.environ)
        env.pop("RELAY_FAKE", None)
        env["RELAY_FAKE_DELAY"] = "0.4"
        env["RELAY_PROGRESS_SECONDS"] = "0.1"
        env["PYTHONIOENCODING"] = "cp1252"  # prove the server forces UTF-8 itself
        self.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "mcp_server.py"), "--fake"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=self._tmp.name, env=env)
        self.lines: queue.Queue = queue.Queue()
        self.raw: list[bytes] = []
        threading.Thread(target=self._pump, daemon=True).start()
        threading.Thread(target=self.proc.stderr.read, daemon=True).start()

    def _pump(self):
        for raw in self.proc.stdout:
            self.raw.append(raw)
            self.lines.put(raw)
        self.lines.put(None)

    def tearDown(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()
        self.proc.stderr.close()
        self._tmp.cleanup()

    def send(self, obj):
        data = obj if isinstance(obj, (bytes, str)) else json.dumps(obj)
        if isinstance(data, str):
            data = data.encode("utf-8")
        self.proc.stdin.write(data + b"\n")
        self.proc.stdin.flush()

    def recv_for(self, mid, timeout=15):
        """Read lines until the response with this id; return (response, other messages seen)."""
        others = []
        deadline = time.time() + timeout
        while True:
            raw = self.lines.get(timeout=max(0.1, deadline - time.time()))
            self.assertIsNotNone(raw, "server closed stdout early")
            msg = json.loads(raw.decode("utf-8"))
            if isinstance(msg, dict) and msg.get("id") == mid and "method" not in msg:
                return msg, others
            others.append(msg)

    def test_session(self):
        notes = Path(self._tmp.name) / "notes with spaces.txt"
        notes.write_text("Line one of the notes.\nSecond line \u00e9\n", encoding="utf-8")

        self.send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                   "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                              "clientInfo": {"name": "e2e", "version": "1"}}})
        init, _ = self.recv_for(1)
        self.assertEqual(init["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(init["result"]["serverInfo"]["name"], "relay")

        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.send("this is not json {")
        bad, _ = self.recv_for(None)
        self.assertEqual(bad["error"]["code"], -32700)

        self.send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tl, _ = self.recv_for(2)
        self.assertEqual({t["name"] for t in tl["result"]["tools"]}, {"delegate", "relay_status", "set_mode", "record_comparison", "feedback", "route_advice", "remember", "learning_report"})

        self.send({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                   "params": {"name": "delegate", "_meta": {"progressToken": "tok"},
                              "arguments": {"prompt": "Summarise the notes. \u00fcber",
                                            "files": [str(notes)]}}})
        # While the (fake, slow) tool call runs, the server must still answer ping.
        self.send({"jsonrpc": "2.0", "id": 4, "method": "ping"})
        ping, _ = self.recv_for(4, timeout=5)
        self.assertEqual(ping["result"], {})
        res, others = self.recv_for(3)
        self.assertFalse(res["result"]["isError"])
        text = res["result"]["content"][0]["text"]
        self.assertTrue(text.startswith("[Relay] cloud via fakecloud/fake-model:free (you picked this tier)"))
        self.assertIn(f"included {notes}", text)
        self.assertIn("First line: Summarise the notes. \u00fcber", text)
        progress = [m for m in others if m.get("method") == "notifications/progress"]
        self.assertGreaterEqual(len(progress), 1)
        self.assertEqual(progress[0]["params"]["progressToken"], "tok")

        self.send({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                   "params": {"name": "relay_status", "arguments": {}}})
        st, _ = self.recv_for(5)
        self.assertIn("Local: ready", st["result"]["content"][0]["text"])

        self.send({"jsonrpc": "2.0", "id": 6, "method": "no/such"})
        unk, _ = self.recv_for(6)
        self.assertEqual(unk["error"]["code"], -32601)

        self.proc.stdin.close()
        self.assertEqual(self.proc.wait(timeout=10), 0)
        time.sleep(0.05)
        # stdout must contain only valid JSON-RPC lines, LF endings, plain ASCII.
        self.assertTrue(self.raw)
        for raw in self.raw:
            self.assertTrue(raw.endswith(b"\n") and not raw.endswith(b"\r\n"), raw[-10:])
            raw.decode("ascii")
            msg = json.loads(raw)
            self.assertEqual(msg["jsonrpc"], "2.0")

    def test_env_var_fake_mode(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)
        env = dict(os.environ, RELAY_FAKE="1")
        out = subprocess.run(
            [sys.executable, str(ROOT / "mcp_server.py")],
            input=(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": "delegate", "arguments": {"prompt": "hi"}}}) + "\n").encode(),
            capture_output=True, env=env, cwd=self._tmp.name, timeout=20)
        lines = out.stdout.decode("ascii").splitlines()
        self.assertEqual(len(lines), 1)
        resp = json.loads(lines[0])
        self.assertIn("FAKE ANSWER", resp["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
