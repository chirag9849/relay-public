"""Tests for relay.py (core router). Run from the relay folder:

    python -m unittest tests.test_relay -v

No real network, no real Ollama, no real keys: every HTTP call goes to tests.fakes.FakeServer
on 127.0.0.1, every usage DB lives in a temporary directory, and time comes from a fake clock.
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import io
import json
import os
import socket
import sqlite3
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import relay  # noqa: E402
from tests.fakes import (FakeServer, close_now, hang, http_error, json_resp, ndjson,  # noqa: E402
                         sse)

UTC = _dt.timezone.utc
T0 = _dt.datetime(2026, 11, 27, 10, 0, 0, tzinfo=UTC).timestamp()          # 10:00 UTC
MIDNIGHT = _dt.datetime(2026, 11, 28, 0, 0, 0, tzinfo=UTC).timestamp()     # next UTC midnight

KEYS = {
    "FAKE_GEMINI_KEY": "AIzaFAKEgeminiKEY0123456789",
    "FAKE_OPENROUTER_KEY": "sk-or-v1-FAKEopenrouterKEY987654",
    "FAKE_GROQ_KEY": "gsk_FAKEgroqKEY112233445566",
}

_saved_opener = None


def setUpModule():
    # Never let a system proxy intercept 127.0.0.1 traffic during tests.
    global _saved_opener
    _saved_opener = urllib.request._opener  # type: ignore[attr-defined]
    urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))


def tearDownModule():
    urllib.request._opener = _saved_opener  # type: ignore[attr-defined]


class FakeClock:
    def __init__(self, t: float):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float):
        self.t += seconds

    def set(self, t: float):
        self.t = t


def make_config(base: str) -> dict:
    return {
        "local": {"base_url": base + "/ollama", "model": "qwen3.8:27b", "num_ctx": 16384, "keep_alive": "30m",
                  "think_by_default": False, "max_input_chars": 45000, "timeout": 5},
        "cloud": [
            {"name": "gemini", "label": "Gemini", "base_url": base + "/gemini", "key_env": "FAKE_GEMINI_KEY",
             "signup": "https://example.test/gemini-signup", "timeout": 5,
             "models": [{"id": "gem-a"}, {"id": "gem-b"}]},
            {"name": "openrouter", "label": "OpenRouter", "base_url": base + "/openrouter",
             "key_env": "FAKE_OPENROUTER_KEY", "signup": "https://example.test/openrouter-signup", "timeout": 5,
             "daily_limit": 50, "headers": {"X-Title": "Relay"},
             "models": [{"id": "or-a:free"}, {"id": "or-b:free"}]},
            {"name": "groq", "label": "Groq", "base_url": base + "/groq", "key_env": "FAKE_GROQ_KEY",
             "signup": "https://example.test/groq-signup", "timeout": 5,
             "models": [{"id": "groq-a"}]},
        ],
        "router": {"classifier": "local", "long_input_chars": 45000, "handoff_url": "https://claude.ai/new"},
    }


def closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def of_type(evs, t):
    return [e for e in evs if e["type"] == t]


def text_of(evs):
    return "".join(e["text"] for e in evs if e["type"] == "text")


def models_tried(evs):
    return [(e["provider"], e["model"]) for e in evs if e["type"] == "model"]


class RelayTestBase(unittest.TestCase):
    srv: FakeServer

    @classmethod
    def setUpClass(cls):
        cls.srv = FakeServer().start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def setUp(self):
        self.srv.reset()
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-test-")
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "usage.db"
        self.clock = FakeClock(T0)
        self.keys = dict(KEYS)
        self.cfg = make_config(self.srv.base)
        self.usage = relay.Usage(self.db_path, clock=self.clock)
        # Never start or kill the real Ollama from a test: record the calls instead.
        self.start_calls, self.kill_calls = [], []
        self.start_result = (False, "test double: not started")
        self.relay = relay.Relay(config=self.cfg, usage=self.usage, key_lookup=lambda n: self.keys.get(n),
                                 starter=lambda: (self.start_calls.append(1), self.start_result)[1],
                                 killer=lambda: self.kill_calls.append(1))

    # ---------------- helpers

    def run_relay(self, content, **kw) -> list[dict]:
        msgs = content if isinstance(content, list) else [{"role": "user", "content": content}]
        evs = []
        try:
            for ev in self.relay.run(msgs, **kw):
                evs.append(ev)
        except Exception as e:  # a crash is a bug: report it as a failure, not an error
            self.fail(f"run() raised {type(e).__name__}: {e!r} after events {evs}")
        self.assert_well_formed(evs)
        return evs

    def assert_well_formed(self, evs):
        self.assertTrue(evs, "no events")
        self.assertEqual(evs[-1]["type"], "done", f"last event is not done: {evs}")
        self.assertEqual(len(of_type(evs, "done")), 1, f"more than one done event: {evs}")
        for e in evs:
            self.assertIn(e["type"], ("route", "model", "text", "fallback", "handoff", "error", "done", "status"))

    def db_notes(self) -> list[str]:
        con = sqlite3.connect(self.db_path)
        try:
            return [r[0] for r in con.execute("SELECT note FROM calls")]
        finally:
            con.close()

    def db_rows(self) -> list[tuple]:
        con = sqlite3.connect(self.db_path)
        try:
            return list(con.execute("SELECT tier, provider, model, ok, note FROM calls ORDER BY rowid"))
        finally:
            con.close()


# =========================================================================== 1. routing


class TestRouting(RelayTestBase):

    def test_explicit_local_tier(self):
        evs = self.run_relay("hello", tier="local")
        self.assertEqual(of_type(evs, "route"), [{"type": "route", "tier": "local", "reason": "you picked this tier"}])
        self.assertEqual(text_of(evs), "local answer")
        self.assertEqual(self.srv.calls(), [("ollama", "qwen3.8:27b")])
        self.assertEqual(evs[-1], {"type": "done", "tier": "local", "provider": "ollama", "model": "qwen3.8:27b"})

    def test_explicit_cloud_tier_request_shape(self):
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(of_type(evs, "route")[0]["tier"], "cloud")
        self.assertEqual(text_of(evs), "gemini answer")
        self.assertEqual(self.srv.calls(), [("gemini", "gem-a")])
        req = self.srv.chat_requests("gemini")[0]
        self.assertEqual(req["method"], "POST")
        self.assertEqual(req["path"], "/gemini/chat/completions")
        self.assertEqual(req["headers"]["authorization"], "Bearer " + KEYS["FAKE_GEMINI_KEY"])
        self.assertEqual(req["body"]["model"], "gem-a")
        self.assertIs(req["body"]["stream"], True)
        self.assertEqual(req["body"]["messages"], [{"role": "user", "content": "hello"}])
        self.assertEqual(evs[-1], {"type": "done", "tier": "cloud", "provider": "gemini", "model": "gem-a"})

    def test_explicit_claude_tier_makes_no_calls(self):
        evs = self.run_relay("hello there", tier="claude")
        self.assertEqual(self.srv.requests, [])
        ho = of_type(evs, "handoff")
        self.assertEqual(len(ho), 1)
        self.assertEqual(ho[0]["prompt"], "hello there")
        self.assertEqual(ho[0]["url"], "https://claude.ai/new")
        self.assertEqual(evs[-1], {"type": "done", "tier": "claude"})
        rows = self.usage.today()
        self.assertEqual([(r["tier"], r["provider"], r["model"]) for r in rows], [("claude", "claude", "handoff")])

    def test_prefix_overrides_tier_and_is_stripped(self):
        cases = [("/local what is 2+2", "cloud", "local", "what is 2+2"),
                 ("/cloud what is 2+2", "local", "cloud", "what is 2+2"),
                 ("/claude what is 2+2", "local", "claude", "what is 2+2"),
                 ("  /CLOUD   what is 2+2", "auto", "cloud", "what is 2+2"),
                 ("/cloud\nwhat is 2+2", "local", "cloud", "what is 2+2")]
        for text, tier, want_tier, want_text in cases:
            with self.subTest(text=text):
                self.srv.reset()
                evs = self.run_relay(text, tier=tier)
                self.assertEqual(of_type(evs, "route")[0]["tier"], want_tier)
                if want_tier == "claude":
                    self.assertEqual(of_type(evs, "handoff")[0]["prompt"], want_text)
                    self.assertEqual(self.srv.requests, [])
                else:
                    reqs = self.srv.chat_requests()
                    self.assertEqual(len(reqs), 1, self.srv.calls())
                    self.assertEqual(reqs[0]["route"], "ollama" if want_tier == "local" else "gemini")
                    self.assertEqual(reqs[0]["body"]["messages"][-1]["content"], want_text)

    def test_prefix_not_matched_inside_a_word(self):
        self.run_relay("/localhost refuses connections, why?", tier="local")
        self.assertEqual(self.srv.chat_requests()[0]["body"]["messages"][-1]["content"],
                         "/localhost refuses connections, why?")

    def test_prefix_only_read_from_last_user_message(self):
        msgs = [{"role": "user", "content": "/claude old question"},
                {"role": "assistant", "content": "old answer"},
                {"role": "user", "content": "new question"}]
        evs = self.run_relay(msgs, tier="local")
        self.assertEqual(of_type(evs, "route")[0]["tier"], "local")
        sent = self.srv.chat_requests("ollama")[0]["body"]["messages"]
        self.assertEqual([m["content"] for m in sent], ["/claude old question", "old answer", "new question"])

    def test_prefix_does_not_mutate_callers_messages(self):
        msgs = [{"role": "user", "content": "/local hi"}]
        list(self.relay.run(msgs, tier="auto"))
        self.assertEqual(msgs, [{"role": "user", "content": "/local hi"}])

    def test_private_forces_local(self):
        for text, tier in [("hello", "cloud"), ("hello", "claude"), ("/cloud hello", "auto"),
                           ("/claude prove this theorem", "local")]:
            with self.subTest(text=text, tier=tier):
                self.srv.reset()
                evs = self.run_relay(text, tier=tier, private=True)
                route = of_type(evs, "route")
                self.assertEqual(len(route), 1)
                self.assertEqual(route[0]["tier"], "local")
                self.assertIn("private", route[0]["reason"])
                self.assertEqual([r["route"] for r in self.srv.chat_requests()], ["ollama"])
                self.assertEqual(of_type(evs, "handoff"), [])

    def test_auto_uses_local_classifier_answer(self):
        cases = [(["LOCAL"], "local"), (["CLOUD"], "cloud"), (["CLAUDE"], "claude"),
                 (["cloud."], "cloud"), (["I think CLAUDE"], "claude"), ([" Local\n"], "local"),
                 (["CL", "OUD"], "cloud"), (["Answer: claude!"], "claude")]
        for answer, want in cases:
            with self.subTest(answer=answer):
                self.srv.reset()
                self.srv.on("ollama", "chat", ndjson(answer))
                evs = self.run_relay("tell me something", tier="auto")
                route = of_type(evs, "route")[0]
                self.assertEqual(route["tier"], want)
                self.assertEqual(route["reason"], f"the local model judged this a {want} task")
                calls = self.srv.calls()
                self.assertEqual(calls[0], ("ollama", "qwen3.8:27b"))
                if want == "local":
                    self.assertEqual(calls[1:], [("ollama", "qwen3.8:27b")])
                elif want == "cloud":
                    self.assertEqual(calls[1:], [("gemini", "gem-a")])
                else:
                    self.assertEqual(calls[1:], [])
                    self.assertEqual(of_type(evs, "handoff")[0]["prompt"], "tell me something")

    def test_classifier_request_shape(self):
        self.srv.on("ollama", "chat", ndjson(["LOCAL"]))
        self.run_relay("summarise this paragraph", tier="auto")
        body = self.srv.chat_requests("ollama")[0]["body"]
        self.assertIs(body["think"], False)
        self.assertIs(body["stream"], True)
        # Room for models that reason silently before the one-word answer.
        self.assertEqual(body["options"]["num_predict"], 400)
        self.assertEqual(body["options"]["num_ctx"], 16384)
        self.assertEqual(body["keep_alive"], "30m")
        prompt = body["messages"][0]["content"]
        self.assertIn("summarise this paragraph", prompt)
        self.assertIn("Answer (LOCAL, CLOUD or CLAUDE):", prompt)

    def test_classifier_garbage_answer_falls_back_to_rules(self):
        self.srv.on("ollama", "chat", ndjson(["banana"]))
        evs = self.run_relay("write a python function that sorts a list", tier="auto")
        route = of_type(evs, "route")[0]
        self.assertEqual(route["tier"], "cloud")
        self.assertTrue(route["reason"].startswith("rules:"), route["reason"])

    def test_classifier_ollama_down_falls_back_to_rules(self):
        for broken in (close_now(), http_error(500, {"error": "boom"}), ndjson([], error="model crashed")):
            with self.subTest(broken=broken["kind"]):
                self.srv.reset()
                self.srv.on("ollama", "chat", broken)
                evs = self.run_relay("prove that sqrt(2) is irrational", tier="auto")
                route = of_type(evs, "route")[0]
                self.assertEqual(route["tier"], "claude")
                self.assertTrue(route["reason"].startswith("rules:"))
                self.assertEqual(len(self.srv.chat_requests()), 1)

    def test_auto_with_ollama_fully_down_falls_back_to_free_cloud(self):
        # Auto picked local, but Ollama is down: the user still gets an answer from the cloud.
        self.srv.default("ollama", "chat", close_now())
        evs = self.run_relay("hello there", tier="auto")
        routes = of_type(evs, "route")
        self.assertEqual([r["tier"] for r in routes], ["local", "cloud"])
        self.assertIn("Ollama", routes[1]["reason"])
        self.assertEqual(text_of(evs), "gemini answer")
        self.assertEqual(of_type(evs, "error"), [])
        self.assertEqual(evs[-1]["tier"], "cloud")
        res = self.relay.ask("hello again", tier="auto")
        self.assertTrue(res["fell_back_to_cloud"])
        self.assertFalse(res["fell_back_to_local"])
        self.assertEqual(res["tier"], "cloud")

    def test_auto_with_local_model_missing_falls_back_to_cloud(self):
        self.srv.default("ollama", "chat", http_error(404, {"error": "model 'qwen3.8:27b' not found"}))
        evs = self.run_relay("hello there", tier="auto")
        self.assertEqual([r["tier"] for r in of_type(evs, "route")], ["local", "cloud"])
        self.assertEqual(text_of(evs), "gemini answer")

    def test_explicit_local_never_goes_to_cloud(self):
        # The user asked for local (maybe to stay offline): report the problem, don't send it away.
        self.srv.default("ollama", "chat", close_now())
        for kw in ({"tier": "local"}, {"tier": "auto", "private": True}):
            with self.subTest(**kw):
                self.srv.reset()
                self.srv.default("ollama", "chat", close_now())
                evs = self.run_relay("hello there", **kw)
                self.assertEqual([r["tier"] for r in of_type(evs, "route")], ["local"])
                self.assertEqual(self.srv.calls(), [("ollama", self.cfg["local"]["model"])])
                err = of_type(evs, "error")
                self.assertEqual(len(err), 1)
                self.assertIn("Ollama", err[0]["message"])

    def test_auto_local_failure_with_no_cloud_reports_helpful_error(self):
        for p in self.cfg["cloud"]:
            p["enabled"] = False
        self.srv.default("ollama", "chat", close_now())
        evs = self.run_relay("hello there", tier="auto")
        self.assertEqual([r["tier"] for r in of_type(evs, "route")], ["local"])
        err = of_type(evs, "error")
        self.assertEqual(len(err), 1)
        self.assertIn("Ollama", err[0]["message"])

    def test_cloud_to_local_to_nowhere_does_not_loop(self):
        # Cloud all failing, then local failing too: one error, no second trip to the cloud.
        self.srv.default("gemini", "chat", http_error(500, {"error": "down"}))
        self.srv.default("openrouter", "chat", http_error(500, {"error": "down"}))
        self.srv.default("groq", "chat", http_error(500, {"error": "down"}))
        self.srv.default("ollama", "chat", close_now())
        evs = self.run_relay("debug this python script", tier="auto")
        self.assertEqual([r["tier"] for r in of_type(evs, "route")], ["cloud", "local"])
        self.assertEqual(len(of_type(evs, "error")), 1)
        self.assertEqual(evs[-1]["type"], "done")

    # ---------------- GPU only when asked (a design rule)

    def test_localhost_is_rewritten_to_ipv4(self):
        # "localhost" costs ~2 s per request on Windows (IPv6 tried first, Ollama is IPv4 only).
        cfg = make_config(self.srv.base)
        cfg["local"]["base_url"] = "http://localhost:11434"
        r = relay.Relay(config=cfg, usage=self.usage, key_lookup=lambda n: None)
        self.assertEqual(r.cfg["local"]["base_url"], "http://127.0.0.1:11434")

    def test_auto_with_ollama_switched_off_uses_cloud_without_starting_gpu(self):
        for endpoint in ("api/version", "api/ps", "chat"):  # Ollama fully off
            self.srv.default("ollama", endpoint, close_now())
        evs = self.run_relay("hi there", tier="auto")
        self.assertEqual(self.start_calls, [])
        routes = of_type(evs, "route")
        self.assertEqual([r["tier"] for r in routes], ["local", "cloud"])
        self.assertIn("graphics card", routes[1]["reason"])
        self.assertEqual(text_of(evs), "gemini answer")
        self.assertEqual(self.srv.chat_requests("ollama"), [])

    def test_explicit_local_starts_ollama_on_demand(self):
        state = {"up": False}
        self.srv.default("ollama", "api/version", close_now())

        def start():
            self.start_calls.append(1)
            self.srv.defaults.pop(("ollama", "api/version"), None)  # now it answers
            return True, "started"
        self.relay.starter = start
        evs = self.run_relay("hello", tier="local")
        self.assertEqual(self.start_calls, [1])
        self.assertTrue(of_type(evs, "status"))
        self.assertIn("graphics card", of_type(evs, "status")[0]["message"])
        self.assertEqual(text_of(evs), "local answer")

    def test_private_starts_ollama_and_never_uses_cloud(self):
        self.srv.default("ollama", "api/version", close_now())
        evs = self.run_relay("my diary entry", tier="auto", private=True)
        self.assertEqual(self.start_calls, [1])
        self.assertEqual([c for c in self.srv.calls() if c[0] != "ollama"], [])
        self.assertIn("could not be started", of_type(evs, "error")[0]["message"])

    def test_auto_switched_off_and_cloud_all_failing_then_starts_local(self):
        self.srv.default("ollama", "api/version", close_now())
        for p in ("gemini", "openrouter", "groq"):
            self.srv.default(p, "chat", http_error(500, {"error": "down"}))
        self.start_result = (True, "started")
        self.srv.on("ollama", "chat", ndjson(["local ", "answer"]))

        def start():
            self.start_calls.append(1)
            self.srv.defaults.pop(("ollama", "api/version"), None)
            return True, "started"
        self.relay.starter = start
        evs = self.run_relay("hi there", tier="auto")
        self.assertEqual(self.start_calls, [1])
        self.assertEqual(text_of(evs), "local answer")
        self.assertEqual(len(of_type(evs, "fallback")), 5)  # each cloud model tried once, no loop

    def test_autostart_can_be_switched_off(self):
        self.cfg["local"]["autostart"] = False
        for endpoint in ("api/version", "api/ps", "chat"):  # Ollama fully off
            self.srv.default("ollama", endpoint, close_now())
        evs = self.run_relay("hello", tier="local")
        self.assertEqual(self.start_calls, [])
        self.assertIn("Is Ollama running?", of_type(evs, "error")[0]["message"])

    def test_stop_unloads_models_then_stops_ollama(self):
        self.srv.default("ollama", "api/ps", json_resp({"models": [{"name": "qwen3.8:27b"}, {"name": "other:1b"}]}))
        self.srv.default("ollama", "api/generate", json_resp({"done": True}))
        lines = self.relay.stop_local()
        unloads = [r["body"] for r in self.srv.requests if r["endpoint"] == "api/generate"]
        self.assertEqual(sorted(b["model"] for b in unloads), ["other:1b", "qwen3.8:27b"])
        self.assertTrue(all(b["keep_alive"] == 0 for b in unloads))
        self.assertEqual(self.kill_calls, [1])
        self.assertTrue(any("graphics card" in line for line in lines))

    def test_stop_when_ollama_already_off(self):
        self.srv.default("ollama", "api/ps", close_now())
        lines = self.relay.stop_local()
        self.assertEqual(self.kill_calls, [1])
        self.assertTrue(any("was not running" in line for line in lines))

    def test_classifier_stops_reading_once_tier_appears(self):
        # Tier word arrives in the 2nd chunk; the rest must not be needed (stream is cut short).
        self.srv.on("ollama", "chat", ndjson(["Let me think. ", "CLOUD", " because it needs more", " words"]))
        tier, reason = self.relay.classify([{"role": "user", "content": "tell me something"}])
        self.assertEqual(tier, "cloud")
        self.assertIn("local model", reason)

    def test_hybrid_decides_clear_and_short_cases_without_model(self):
        self.cfg["router"]["classifier"] = "hybrid"
        for text, want in (("hi there", "local"), ("debug this python script", "cloud"),
                           ("build a DCF valuation for my fund", "claude")):
            with self.subTest(text=text):
                self.srv.reset()
                tier, reason = self.relay.classify([{"role": "user", "content": text}])
                self.assertEqual(tier, want)
                self.assertTrue(reason.startswith("rules:"), reason)
                self.assertEqual(self.srv.chat_requests("ollama"), [])

    def test_hybrid_asks_model_for_long_unclear_requests(self):
        self.cfg["router"]["classifier"] = "hybrid"
        self.srv.on("ollama", "chat", ndjson(["CLAUDE"]))
        text = "I have been thinking about whether to take the offer from the bigger firm " * 4
        tier, reason = self.relay.classify([{"role": "user", "content": text}])
        self.assertEqual(tier, "claude")
        self.assertIn("local model", reason)
        self.assertEqual(len(self.srv.chat_requests("ollama")), 1)

    def test_cold_local_model_skips_classifier(self):
        # Model on disk but not loaded: classifying would force a multi-minute cold load.
        self.srv.default("ollama", "api/ps", json_resp({"models": []}))
        evs = self.run_relay("debug this script for me", tier="auto")
        route = of_type(evs, "route")[0]
        self.assertEqual(route["tier"], "cloud")
        self.assertTrue(route["reason"].startswith("rules:"), route["reason"])
        self.assertEqual(self.srv.calls(), [("gemini", "gem-a")])

    def test_ps_unreachable_skips_classifier(self):
        self.srv.default("ollama", "api/ps", close_now())
        evs = self.run_relay("prove that sqrt(2) is irrational", tier="auto")
        self.assertEqual(of_type(evs, "route")[0]["tier"], "claude")
        self.assertEqual(len(self.srv.chat_requests()), 0)

    def test_rules_classifier_mode_skips_ollama(self):
        self.cfg["router"]["classifier"] = "rules"
        evs = self.run_relay("debug this script for me", tier="auto")
        self.assertEqual(of_type(evs, "route")[0]["tier"], "cloud")
        self.assertEqual(self.srv.calls(), [("gemini", "gem-a")])

    def test_rule_classify_varied_inputs(self):
        cases = {
            "hello, how are you?": "local",
            "translate to French: good morning": "local",
            "syntax highlighting colours for my editor": "local",
            "": "local",
            "x" * 6000: "local",
            "x" * 6001: "cloud",
            "write a python function that reverses a list": "cloud",
            "Debugging a flaky test": "cloud",
            "what is the latest news on AI": "cloud",
            "Write an ESSAY on monsoons": "cloud",
            "explain this step by step": "cloud",
            "prove that there are infinitely many primes": "claude",
            "refactor the codebase into modules": "claude",
            "review this contract clause": "claude",
            "please use Claude for this": "claude",
            "debug the production server": "claude",
            "build a DCF valuation": "claude",
        }
        for text, want in cases.items():
            with self.subTest(text=text[:40]):
                tier, reason = relay.rule_classify(text)
                self.assertEqual(tier, want)
                self.assertTrue(reason.startswith("rules:"))

    def test_long_input_routes_to_cloud_without_classifier(self):
        self.cfg["router"]["long_input_chars"] = 100
        evs = self.run_relay("hello " * 40, tier="auto")
        route = of_type(evs, "route")[0]
        self.assertEqual(route["tier"], "cloud")
        self.assertIn("long input", route["reason"])
        self.assertEqual(self.srv.calls(), [("gemini", "gem-a")])

    def test_long_input_counts_whole_history(self):
        self.cfg["router"]["long_input_chars"] = 100
        msgs = [{"role": "user", "content": "a" * 60}, {"role": "assistant", "content": "b" * 60},
                {"role": "user", "content": "short"}]
        evs = self.run_relay(msgs, tier="auto")
        self.assertEqual(of_type(evs, "route")[0]["tier"], "cloud")

    def test_local_too_long_moves_to_cloud(self):
        self.cfg["local"]["max_input_chars"] = 50
        evs = self.run_relay("z" * 100, tier="local")
        route = of_type(evs, "route")[0]
        self.assertEqual(route["tier"], "cloud")
        self.assertIn("too long", route["reason"])
        self.assertEqual(self.srv.calls(), [("gemini", "gem-a")])

    def test_local_too_long_stays_local_without_cloud(self):
        self.cfg["local"]["max_input_chars"] = 50
        self.keys.clear()
        evs = self.run_relay("z" * 100, tier="local")
        self.assertEqual(of_type(evs, "route")[0]["tier"], "local")
        self.assertEqual(self.srv.calls(), [("ollama", "qwen3.8:27b")])

    def test_local_too_long_private_stays_local(self):
        self.cfg["local"]["max_input_chars"] = 50
        evs = self.run_relay("z" * 100, tier="local", private=True)
        self.assertEqual(of_type(evs, "route")[0]["tier"], "local")
        self.assertEqual([r["route"] for r in self.srv.chat_requests()], ["ollama"])

    def test_cloud_without_keys_falls_to_local(self):
        self.keys.clear()
        evs = self.run_relay("hello", tier="cloud")
        route = of_type(evs, "route")
        self.assertEqual(len(route), 1)
        self.assertEqual(route[0]["tier"], "local")
        self.assertIn("no free cloud", route[0]["reason"])
        self.assertEqual(self.srv.calls(), [("ollama", "qwen3.8:27b")])
        self.assertEqual(text_of(evs), "local answer")

    def test_disabled_providers_and_models_are_skipped(self):
        self.cfg["cloud"][0]["enabled"] = False
        self.cfg["cloud"][1]["models"][0]["enabled"] = False
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(models_tried(evs), [("openrouter", "or-b:free")])

    def test_provider_with_missing_key_is_skipped(self):
        del self.keys["FAKE_GEMINI_KEY"]
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(models_tried(evs), [("openrouter", "or-a:free")])
        self.assertEqual(self.srv.chat_requests()[0]["headers"]["authorization"],
                         "Bearer " + KEYS["FAKE_OPENROUTER_KEY"])

    def test_unknown_tier_is_treated_as_auto(self):
        self.srv.on("ollama", "chat", ndjson(["CLOUD"]))
        evs = self.run_relay("hello", tier="Banana")
        self.assertEqual(of_type(evs, "route")[0]["tier"], "cloud")

    def test_system_prompt_is_prepended(self):
        self.run_relay("hello", tier="cloud", system="Answer in one line.")
        sent = self.srv.chat_requests("gemini")[0]["body"]["messages"]
        self.assertEqual(sent, [{"role": "system", "content": "Answer in one line."},
                                {"role": "user", "content": "hello"}])

    def test_tool_and_unknown_roles_are_dropped(self):
        msgs = [{"role": "tool", "content": "tool output"}, {"role": "user", "content": "hello"}]
        self.run_relay(msgs, tier="local")
        sent = self.srv.chat_requests("ollama")[0]["body"]["messages"]
        self.assertEqual(sent, [{"role": "user", "content": "hello"}])


# =========================================================================== 2. cloud fallback chain


QUOTA_BODY = {"error": {"message": "Resource has been exhausted (e.g. check quota).", "code": 429}}
PER_DAY_BODY = {"error": {"message": "Rate limit exceeded: free-models-per-day. Add 10 credits to unlock "
                                     "1000 free model requests per day", "code": 429}}


class TestCloudFallback(RelayTestBase):

    def test_429_on_first_falls_to_next_with_fallback_event(self):
        self.srv.default("gemini", "chat", http_error(429, QUOTA_BODY))
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(text_of(evs), "openrouter answer")
        fb = of_type(evs, "fallback")
        self.assertGreaterEqual(len(fb), 1)
        self.assertEqual(fb[0]["from"], "gemini/gem-a")
        self.assertIn("429", fb[0]["error"])
        self.assertEqual(evs[-1]["provider"], "openrouter")

    def test_per_day_quota_blocks_model_until_next_utc_midnight(self):
        body = {"error": {"message": "Quota exceeded for metric: generate_content_free_tier_requests, "
                                     "limit: 20, quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                          "code": 429}}
        self.srv.on("gemini", "chat", http_error(429, body), model="gem-a")
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(models_tried(evs), [("gemini", "gem-a"), ("gemini", "gem-b")])
        self.assertEqual(self.usage.blocked_reason("gemini", "gem-a"), "out of free quota")
        self.assertIsNone(self.usage.blocked_reason("gemini", "*"))  # gemini has no provider-wide daily_limit
        self.clock.set(MIDNIGHT - 1)
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("gemini", "gem-b"))
        self.clock.set(MIDNIGHT + 1)
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("gemini", "gem-a"))

    def test_quota_without_day_signal_backs_off_briefly(self):
        # Real OpenRouter reply seen 2026-11-27: a short upstream burst limit, not a daily cap.
        upstream = {"error": {"message": "Provider returned error", "code": 429, "metadata": {
            "raw": "x:free is temporarily rate-limited upstream. Please retry shortly, or add your own key"}}}
        for body in (QUOTA_BODY, upstream):
            with self.subTest(body=str(body)[:40]):
                self.usage.unblock_all()
                self.srv.reset()
                self.srv.on("gemini", "chat", http_error(429, body), model="gem-a")
                self.run_relay("hello", tier="cloud")
                self.assertEqual(self.usage.blocked_reason("gemini", "gem-a"), "out of free quota")
                self.clock.advance(119)
                self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("gemini", "gem-b"))
                self.clock.advance(2)
                self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("gemini", "gem-a"))

    def test_retry_after_under_an_hour_blocks_only_that_long(self):
        self.srv.on("gemini", "chat", http_error(429, QUOTA_BODY, {"Retry-After": "120"}), model="gem-a")
        self.run_relay("hello", tier="cloud")
        self.clock.advance(119)
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("gemini", "gem-b"))
        self.clock.advance(2)
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("gemini", "gem-a"))

    def test_retry_after_over_an_hour_is_honoured(self):
        # Wait exactly as long as the provider asks (capped at the next UTC midnight).
        self.srv.on("gemini", "chat", http_error(429, QUOTA_BODY, {"Retry-After": "7200"}), model="gem-a")
        self.run_relay("hello", tier="cloud")
        self.clock.advance(7199)
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("gemini", "gem-b"))
        self.clock.advance(2)
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("gemini", "gem-a"))

    def test_retry_after_zero_does_not_block_until_midnight(self):
        # BUG: retry_after 0.0 is falsy, so "Retry-After: 0" blocks the model for the rest of the day.
        self.srv.on("gemini", "chat", http_error(429, QUOTA_BODY, {"Retry-After": "0"}), model="gem-a")
        self.run_relay("hello", tier="cloud")
        self.clock.advance(60)
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("gemini", "gem-a"))

    def test_per_day_message_blocks_whole_provider_with_daily_limit(self):
        self.cfg["cloud"][0]["enabled"] = False
        self.srv.default("openrouter", "chat", http_error(429, PER_DAY_BODY, {"Retry-After": "30"}))
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(text_of(evs), "groq answer")
        self.assertEqual(self.usage.blocked_reason("openrouter", "*"), "out of free quota")
        self.clock.advance(31)  # Retry-After is ignored for a per-day limit
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud")), [("groq", "groq-a")])
        self.clock.set(MIDNIGHT + 1)
        self.srv.reset()
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud")), [("openrouter", "or-a:free")])

    def test_per_day_block_skips_rest_of_provider_in_same_run(self):
        # BUG: cloud_candidates() is computed once per run, so after the provider-wide block the
        # remaining models of the same provider are still called (wasted request, extra 429).
        self.cfg["cloud"][0]["enabled"] = False
        self.srv.default("openrouter", "chat", http_error(429, PER_DAY_BODY))
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(models_tried(evs), [("openrouter", "or-a:free"), ("groq", "groq-a")])

    def test_per_day_message_without_provider_limit_blocks_only_model(self):
        body = {"error": {"message": "Quota exceeded for metric generate_requests_per_day (RPD)", "code": 429}}
        self.srv.on("gemini", "chat", http_error(429, body), model="gem-a")
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(text_of(evs), "gemini answer")
        self.assertIsNone(self.usage.blocked_reason("gemini", "*"))
        self.assertEqual(self.usage.blocked_reason("gemini", "gem-a"), "out of free quota")
        self.assertIsNone(self.usage.blocked_reason("gemini", "gem-b"))

    def test_402_is_treated_as_quota(self):
        self.srv.on("gemini", "chat", http_error(402, {"error": {"message": "Insufficient credits"}}), model="gem-a")
        evs = self.run_relay("hello", tier="cloud")
        self.assertIn("402", of_type(evs, "fallback")[0]["error"])
        self.assertEqual(self.usage.blocked_reason("gemini", "gem-a"), "out of free quota")
        self.clock.set(MIDNIGHT - 1)
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("gemini", "gem-b"))

    def test_401_blocks_provider_for_an_hour(self):
        self.srv.default("gemini", "chat", http_error(401, {"error": {"message": "API key not valid"}}))
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(text_of(evs), "openrouter answer")
        self.assertEqual(self.usage.blocked_reason("gemini", "*"), "API key rejected")
        self.srv.reset()
        self.clock.advance(3599)
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("openrouter", "or-a:free"))
        self.clock.advance(2)
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("gemini", "gem-a"))

    def test_401_skips_rest_of_provider_in_same_run(self):
        # BUG: same root cause as the per-day case; gem-b is called with the key just rejected.
        self.srv.default("gemini", "chat", http_error(401, {"error": {"message": "API key not valid"}}))
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(models_tried(evs), [("gemini", "gem-a"), ("openrouter", "or-a:free")])

    def test_403_blocks_provider(self):
        self.srv.default("gemini", "chat", http_error(403, {"error": {"message": "Permission denied"}}))
        self.run_relay("hello", tier="cloud")
        self.assertEqual(self.usage.blocked_reason("gemini", "*"), "API key rejected")
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("openrouter", "or-a:free"))

    def test_404_blocks_only_that_model(self):
        body = {"error": {"message": "The model `gem-a` does not exist or you do not have access to it.",
                          "code": "model_not_found"}}
        self.srv.on("gemini", "chat", http_error(404, body), model="gem-a")
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(models_tried(evs), [("gemini", "gem-a"), ("gemini", "gem-b")])
        self.assertEqual(self.usage.blocked_reason("gemini", "gem-a"), "model not available")
        self.assertIsNone(self.usage.blocked_reason("gemini", "*"))
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud")), [("gemini", "gem-b")])

    def test_400_model_not_found_blocks_only_that_model(self):
        body = [{"error": {"code": 400, "message": "models/gem-a is not found for API version v1beta",
                           "status": "INVALID_ARGUMENT"}}]
        self.srv.on("gemini", "chat", http_error(400, body), model="gem-a")
        self.run_relay("hello", tier="cloud")
        self.assertEqual(self.usage.blocked_reason("gemini", "gem-a"), "model not available")
        self.assertIsNone(self.usage.blocked_reason("gemini", "gem-b"))

    def test_400_not_a_valid_model_id_blocks_model(self):
        # BUG: OpenRouter's wording "is not a valid model ID" is not matched by the 400 regex,
        # so the dead model is retried (and fails) on every single request.
        self.cfg["cloud"][0]["enabled"] = False
        body = {"error": {"message": "or-a:free is not a valid model ID", "code": 400}}
        self.srv.on("openrouter", "chat", http_error(400, body), model="or-a:free")
        self.run_relay("hello", tier="cloud")
        self.assertEqual(self.usage.blocked_reason("openrouter", "or-a:free"), "model not available")

    def test_400_context_length_does_not_block_model(self):
        # BUG: "This model's maximum context length ..." with type invalid_request_error matches
        # both 'model' and 'invalid', so one over-long prompt blocks a working model for 24 hours.
        body = {"error": {"message": "This model's maximum context length is 8192 tokens. However, your "
                                     "messages resulted in 9100 tokens.",
                          "type": "invalid_request_error", "code": "context_length_exceeded"}}
        self.srv.on("gemini", "chat", http_error(400, body), model="gem-a")
        self.run_relay("hello", tier="cloud")
        self.assertIsNone(self.usage.blocked_reason("gemini", "gem-a"))

    def test_400_other_error_falls_back_without_block(self):
        self.srv.on("gemini", "chat", http_error(400, {"error": {"message": "messages: field required"}}),
                    model="gem-a")
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(len(of_type(evs, "fallback")), 1)
        self.assertIsNone(self.usage.blocked_reason("gemini", "gem-a"))

    def test_500_falls_back_without_block(self):
        self.srv.on("gemini", "chat", http_error(500, "Internal error"), model="gem-a")
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(models_tried(evs), [("gemini", "gem-a"), ("gemini", "gem-b")])
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud")), [("gemini", "gem-a")])

    def test_unreachable_provider_falls_back_without_block(self):
        self.srv.default("gemini", "chat", close_now())
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(text_of(evs), "openrouter answer")
        self.assertIn("cannot reach", of_type(evs, "fallback")[0]["error"])
        self.assertIsNone(self.usage.blocked_reason("gemini", "*"))

    def test_timeout_before_first_byte_falls_back(self):
        self.cfg["cloud"][0]["timeout"] = 0.3
        self.srv.on("gemini", "chat", hang(2.0), model="gem-a")
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(models_tried(evs), [("gemini", "gem-a"), ("gemini", "gem-b")])
        self.assertEqual(text_of(evs), "gemini answer")

    def test_model_daily_limit_stops_using_model(self):
        self.cfg["cloud"][0]["models"][0]["daily_limit"] = 2
        firsts = [models_tried(self.run_relay("hello", tier="cloud"))[0] for _ in range(3)]
        self.assertEqual(firsts, [("gemini", "gem-a"), ("gemini", "gem-a"), ("gemini", "gem-b")])
        self.assertEqual(self.usage.count_today("gemini", "gem-a"), 2)
        self.clock.set(MIDNIGHT + 1)
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("gemini", "gem-a"))

    def test_failed_calls_do_not_count_toward_daily_limit(self):
        self.cfg["cloud"][0]["models"][0]["daily_limit"] = 1
        self.srv.on("gemini", "chat", http_error(500, "oops"), model="gem-a")
        self.run_relay("hello", tier="cloud")
        self.assertEqual(models_tried(self.run_relay("hello", tier="cloud"))[0], ("gemini", "gem-a"))

    def test_provider_daily_limit_stops_using_provider(self):
        self.cfg["cloud"][0]["enabled"] = False
        self.cfg["cloud"][1]["daily_limit"] = 2
        self.srv.on("openrouter", "chat", http_error(500, "x"), model="or-a:free")
        firsts = [models_tried(self.run_relay("hello", tier="cloud"))[-1] for _ in range(4)]
        # run 1: or-a fails, or-b answers (1 ok); run 2: or-a ok (2 ok); runs 3 and 4: groq
        self.assertEqual(firsts, [("openrouter", "or-b:free"), ("openrouter", "or-a:free"),
                                  ("groq", "groq-a"), ("groq", "groq-a")])
        self.assertEqual(self.usage.count_today("openrouter"), 2)

    def test_all_cloud_failing_falls_back_to_local(self):
        for r in ("gemini", "openrouter", "groq"):
            self.srv.default(r, "chat", http_error(500, "down"))
        evs = self.run_relay("hello", tier="cloud")
        routes = of_type(evs, "route")
        self.assertEqual([r["tier"] for r in routes], ["cloud", "local"])
        self.assertIn("every free cloud option failed", routes[1]["reason"])
        self.assertEqual(len(of_type(evs, "fallback")), 5)
        self.assertEqual(text_of(evs), "local answer")
        self.assertEqual(evs[-1]["tier"], "local")
        self.assertEqual(self.srv.calls()[-1], ("ollama", "qwen3.8:27b"))

    def test_in_stream_error_mid_answer_stops_without_duplicate(self):
        self.srv.on("gemini", "chat", sse(["partial "], error={"message": "upstream overloaded", "code": 502},
                                          done=False), model="gem-a")
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(text_of(evs), "partial ")
        self.assertEqual(of_type(evs, "fallback"), [])
        err = of_type(evs, "error")
        self.assertEqual(len(err), 1)
        self.assertIn("stopped mid-answer", err[0]["message"])
        self.assertEqual(self.srv.calls(), [("gemini", "gem-a")])

    def test_connection_drop_mid_answer_yields_error_and_stops(self):
        # BUG: a chunked stream cut off mid-answer ends silently in http.client (no exception), and
        # stream_openai() does not require "data: [DONE]" or a finish_reason, so a truncated answer
        # is shown as complete and recorded as a success.
        self.srv.on("gemini", "chat", sse(["partial "], done=False, end="drop"), model="gem-a")
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(text_of(evs), "partial ")
        self.assertEqual(len(of_type(evs, "error")), 1, evs)
        self.assertEqual(self.srv.calls(), [("gemini", "gem-a")])
        self.assertEqual(self.db_rows()[-1][2:4], ("gem-a", 0))

    def test_read_timeout_mid_answer_yields_error_and_stops(self):
        # BUG: a socket timeout while reading the stream (TimeoutError raised by the response
        # iterator, outside _open()) is not turned into ProviderError, so it escapes run().
        self.cfg["cloud"][0]["timeout"] = 0.3
        self.srv.on("gemini", "chat", sse(["partial "], done=False, end="stall", stall=2.0), model="gem-a")
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(text_of(evs), "partial ")
        self.assertEqual(len(of_type(evs, "error")), 1)
        self.assertEqual(self.srv.calls(), [("gemini", "gem-a")])

    def test_empty_stream_counts_as_failure(self):
        for i, empty in enumerate((sse([]), sse(["", ""]), sse([], done=False))):
            with self.subTest(case=i):
                self.srv.reset()
                self.srv.on("gemini", "chat", empty, model="gem-a")
                evs = self.run_relay("hello", tier="cloud")
                self.assertEqual(models_tried(evs)[:2], [("gemini", "gem-a"), ("gemini", "gem-b")])
                if i < 2:
                    self.assertIn("empty answer", of_type(evs, "fallback")[0]["error"])
                self.assertEqual(text_of(evs), "gemini answer")
        rows = [r for r in self.db_rows() if r[2] == "gem-a"]
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r[3] == 0 for r in rows), rows)

    def test_in_stream_rate_limit_before_text_falls_back_and_blocks(self):
        self.srv.on("gemini", "chat", sse([], error={"message": "Rate limit reached", "code": 429}, done=False),
                    model="gem-a")
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(text_of(evs), "gemini answer")
        self.assertEqual(self.usage.blocked_reason("gemini", "gem-a"), "out of free quota")

    def test_usage_chunk_tokens_recorded(self):
        self.srv.on("gemini", "chat", sse(["hi"], usage={"prompt_tokens": 5, "completion_tokens": 2}))
        self.run_relay("hello", tier="cloud")
        row = [r for r in self.usage.today() if r["provider"] == "gemini"][0]
        self.assertEqual((row["ok"], row["calls"], row["in_tokens"], row["out_tokens"]), (1, 1, 5, 2))

    def test_keepalive_comments_and_extra_headers(self):
        self.cfg["cloud"][0]["enabled"] = False
        self.srv.on("openrouter", "chat", sse(["one ", "two"], comments=True))
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(text_of(evs), "one two")
        h = self.srv.chat_requests("openrouter")[0]["headers"]
        self.assertEqual(h["x-title"], "Relay")
        self.assertEqual(h["authorization"], "Bearer " + KEYS["FAKE_OPENROUTER_KEY"])


# =========================================================================== 3. secrets


class TestSecrets(RelayTestBase):

    def assert_no_keys(self, blob: str, where: str):
        for k in KEYS.values():
            self.assertNotIn(k, blob, f"API key leaked in {where}")

    def test_echoed_keys_never_reach_events_db_or_status(self):
        g, o, q = KEYS["FAKE_GEMINI_KEY"], KEYS["FAKE_OPENROUTER_KEY"], KEYS["FAKE_GROQ_KEY"]
        self.srv.default("gemini", "chat", http_error(401, {"error": {"message": f"API key not valid: {g}"}}))
        self.srv.default("openrouter", "chat", http_error(429, f"quota for key {o} per day; key={o}"))
        self.srv.default("groq", "chat", http_error(500, f"internal error for Bearer {q}"))
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(text_of(evs), "local answer")
        self.assertGreaterEqual(len(of_type(evs, "fallback")), 3)
        self.assert_no_keys(json.dumps(evs), "events")
        self.assertIn("***", json.dumps(evs))
        self.assert_no_keys(json.dumps(self.db_notes()), "usage DB notes")
        self.assert_no_keys(json.dumps(self.relay.status()), "status()")

    def test_echoed_key_in_mid_answer_error_is_masked(self):
        g = KEYS["FAKE_GEMINI_KEY"]
        self.srv.on("gemini", "chat", sse(["par"], error={"message": f"bad key {g}"}, done=False))
        evs = self.run_relay("hello", tier="cloud")
        self.assert_no_keys(json.dumps(evs), "mid-answer error")
        self.assert_no_keys(json.dumps(self.db_notes()), "usage DB notes")

    def test_echoed_key_in_ask_result_is_masked(self):
        g = KEYS["FAKE_GEMINI_KEY"]
        self.srv.on("gemini", "chat", http_error(500, f"oops {g}"), model="gem-a")
        res = self.relay.ask("hello", tier="cloud")
        self.assert_no_keys(json.dumps(res), "ask() result")

    def test_doctor_masks_echoed_key(self):
        g = KEYS["FAKE_GEMINI_KEY"]
        self.srv.on("gemini", "models", http_error(401, {"error": {"message": f"API key not valid: {g}"}}))
        lines = self.relay.doctor()
        self.assert_no_keys("\n".join(lines), "doctor()")
        self.assertTrue(any(line.startswith("CLOUD  gemini: key rejected") for line in lines), lines)

    def test_mask_unit(self):
        self.assertEqual(relay.mask("a SECRET123 b SECRET123", ["SECRET123"]), "a *** b ***")
        self.assertEqual(relay.mask("short abc", ["abc"]), "short abc")  # too short to be a key
        self.assertEqual(relay.mask("nothing", []), "nothing")
        self.assertEqual(relay.mask("x", ["", None]), "x")


# =========================================================================== 4. local


class TestLocal(RelayTestBase):

    def test_think_flag_passed_through(self):
        for think, default, want in [(True, False, True), (False, True, False), (None, True, True),
                                     (None, False, False)]:
            with self.subTest(think=think, default=default):
                self.srv.reset()
                self.cfg["local"]["think_by_default"] = default
                self.run_relay("hello", tier="local", think=think)
                self.assertIs(self.srv.chat_requests("ollama")[0]["body"]["think"], want)

    def test_body_has_num_ctx_keep_alive_and_stream(self):
        self.run_relay("hello", tier="local")
        body = self.srv.chat_requests("ollama")[0]["body"]
        self.assertEqual(body["model"], "qwen3.8:27b")
        self.assertIs(body["stream"], True)
        self.assertEqual(body["options"], {"num_ctx": 16384})
        self.assertEqual(body["keep_alive"], "30m")
        self.assertEqual(body["messages"], [{"role": "user", "content": "hello"}])
        self.assertEqual(self.srv.chat_requests("ollama")[0]["path"], "/ollama/api/chat")

    def test_optional_settings_omitted_when_not_configured(self):
        del self.cfg["local"]["num_ctx"]
        del self.cfg["local"]["keep_alive"]
        self.run_relay("hello", tier="local")
        body = self.srv.chat_requests("ollama")[0]["body"]
        self.assertNotIn("options", body)
        self.assertNotIn("keep_alive", body)

    def test_ollama_not_running_and_cannot_start_gives_start_hint(self):
        self.cfg["local"]["base_url"] = f"http://127.0.0.1:{closed_port()}"
        evs = self.run_relay("hello", tier="local")
        self.assertEqual(self.start_calls, [1])
        err = of_type(evs, "error")
        self.assertEqual(len(err), 1)
        self.assertIn("could not be started", err[0]["message"])
        self.assertIn("Start", err[0]["message"])
        self.assertEqual(evs[-1]["tier"], "local")
        self.assertEqual(self.db_rows()[-1][:4], ("local", "ollama", "qwen3.8:27b", 0))

    def test_ollama_closing_connection_gives_start_hint(self):
        self.srv.default("ollama", "chat", close_now())
        evs = self.run_relay("hello", tier="local")
        self.assertIn("Is Ollama running?", of_type(evs, "error")[0]["message"])

    def test_ollama_404_gives_pull_hint(self):
        self.srv.on("ollama", "chat", http_error(404, {"error": "model 'qwen3.8:27b' not found"}))
        evs = self.run_relay("hello", tier="local")
        msg = of_type(evs, "error")[0]["message"]
        self.assertIn("ollama pull qwen3.8:27b", msg)
        self.assertNotIn("Is Ollama running", msg)

    def test_ollama_mid_stream_error(self):
        self.srv.on("ollama", "chat", ndjson(["par"], error="model ran out of memory", done=False))
        evs = self.run_relay("hello", tier="local")
        self.assertEqual(text_of(evs), "par")
        self.assertIn("out of memory", of_type(evs, "error")[0]["message"])

    def test_ollama_connection_drop_mid_answer(self):
        # BUG: same root cause as the cloud drop; stream_ollama() does not require the final
        # {"done": true} line, so a cut-off answer is reported as complete and recorded as ok.
        self.srv.on("ollama", "chat", ndjson(["par"], done=False, end="drop"))
        evs = self.run_relay("hello", tier="local")
        self.assertEqual(text_of(evs), "par")
        self.assertEqual(len(of_type(evs, "error")), 1, evs)
        self.assertEqual(self.db_rows()[-1][3], 0)

    def test_ollama_empty_answer_reports_error(self):
        self.srv.on("ollama", "chat", ndjson([]))
        evs = self.run_relay("hello", tier="local")
        self.assertIn("returned nothing", of_type(evs, "error")[0]["message"])
        self.assertEqual(self.db_rows()[-1][3:], (0, "empty answer"))

    def test_ollama_tokens_recorded(self):
        self.srv.on("ollama", "chat", ndjson(["hi"], prompt_eval_count=21, eval_count=4))
        self.run_relay("hello", tier="local")
        row = self.usage.today()[0]
        self.assertEqual((row["tier"], row["ok"], row["in_tokens"], row["out_tokens"]), ("local", 1, 21, 4))


# =========================================================================== 5. handoff


class TestClosedPort(unittest.TestCase):
    def test_an_ai_that_is_off_answers_at_once(self):
        """Windows tries a closed port for 2 s, so the status page took that long while Ollama was off (28 Dec 2026)."""
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        began = time.monotonic()
        with self.assertRaises(relay.ProviderError) as e:
            relay.get_json(f"http://127.0.0.1:{port}/api/version", {}, 5)
        self.assertLess(time.monotonic() - began, 1)
        self.assertEqual(e.exception.kind, "offline")


class TestHandoff(RelayTestBase):

    def test_single_message(self):
        self.assertEqual(self.relay.handoff([{"role": "user", "content": "do X"}]), "do X")

    def test_empty(self):
        self.assertEqual(self.relay.handoff([]), "")

    def test_context_truncated_and_last_task(self):
        msgs = [{"role": "user", "content": "a" * 2000},
                {"role": "assistant", "content": "b" * 1500},
                {"role": "user", "content": "final task"}]
        p = self.relay.handoff(msgs)
        self.assertTrue(p.startswith("Context from an earlier chat"), p[:80])
        self.assertIn("[user] " + "a" * 1500 + " [...]", p)
        self.assertNotIn("a" * 1501, p)
        self.assertIn("[assistant] " + "b" * 1500 + "\n", p)  # exactly 1500 is not cut
        self.assertNotIn("b" * 1500 + " [...]", p)
        self.assertTrue(p.endswith("\n\nTask:\nfinal task"), p[-60:])

    def test_keeps_only_last_eight_earlier_messages(self):
        msgs = []
        for i in range(10):
            msgs += [{"role": "user", "content": f"u{i}"}, {"role": "assistant", "content": f"a{i}"}]
        msgs.append({"role": "user", "content": "task"})
        p = self.relay.handoff(msgs)
        self.assertNotIn("[user] u5\n", p)
        self.assertIn("[user] u6\n", p)
        self.assertIn("[assistant] a9\n", p)
        self.assertEqual(p.count("[user]") + p.count("[assistant]"), 8)

    def test_system_and_non_text_messages_skipped(self):
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": ["not", "text"]},
                {"role": "assistant", "content": "ok"}, {"role": "user", "content": "task"}]
        p = self.relay.handoff(msgs)
        self.assertNotIn("sys", p)
        self.assertIn("[assistant] ok", p)
        self.assertTrue(p.endswith("Task:\ntask"))

    def test_last_message_from_assistant_does_not_duplicate_task(self):
        # BUG: when the conversation ends with an assistant turn, the last user task is placed both
        # in the context and as the task, and the assistant's reply is dropped.
        msgs = [{"role": "user", "content": "task A"}, {"role": "assistant", "content": "draft answer A"}]
        p = self.relay.handoff(msgs)
        self.assertEqual(p.count("task A"), 1, p)
        self.assertIn("draft answer A", p)

    def test_handoff_via_run_strips_prefix(self):
        msgs = [{"role": "user", "content": "earlier"}, {"role": "assistant", "content": "reply"},
                {"role": "user", "content": "/claude refactor my code"}]
        evs = self.run_relay(msgs, tier="local")
        p = of_type(evs, "handoff")[0]["prompt"]
        self.assertTrue(p.endswith("Task:\nrefactor my code"), p)
        self.assertNotIn("/claude", p)

    def test_handoff_url_default(self):
        del self.cfg["router"]["handoff_url"]
        evs = self.run_relay("x", tier="claude")
        self.assertEqual(of_type(evs, "handoff")[0]["url"], "https://claude.ai/new")


# =========================================================================== 6. ask()


class TestAsk(RelayTestBase):

    def test_ask_local(self):
        res = self.relay.ask("hi", tier="local")
        self.assertEqual(res["text"], "local answer")
        self.assertEqual((res["tier"], res["provider"], res["model"]), ("local", "ollama", "qwen3.8:27b"))
        self.assertEqual((res["fallbacks"], res["errors"], res["handoff"]), ([], [], None))
        self.assertEqual(res["reason"], "you picked this tier")

    def test_ask_with_fallback(self):
        self.srv.on("gemini", "chat", http_error(500, "x"), model="gem-a")
        res = self.relay.ask("hi", tier="cloud")
        self.assertEqual((res["tier"], res["provider"], res["model"]), ("cloud", "gemini", "gem-b"))
        self.assertEqual(len(res["fallbacks"]), 1)
        self.assertEqual(res["fallbacks"][0]["from"], "gemini/gem-a")
        self.assertEqual(res["text"], "gemini answer")
        self.assertEqual(res["errors"], [])

    def test_ask_all_cloud_fail_reports_local(self):
        for r in ("gemini", "openrouter", "groq"):
            self.srv.default(r, "chat", http_error(503, "busy"))
        res = self.relay.ask("hi", tier="cloud")
        self.assertEqual((res["tier"], res["provider"], res["model"]), ("local", "ollama", "qwen3.8:27b"))
        self.assertEqual(len(res["fallbacks"]), 5)
        self.assertEqual(res["text"], "local answer")
        self.assertIn("every free cloud option failed", res["reason"])

    def test_ask_collects_errors(self):
        self.srv.on("ollama", "chat", http_error(404, {"error": "model not found"}))
        res = self.relay.ask("hi", tier="local")
        self.assertEqual(res["text"], "")
        self.assertEqual(len(res["errors"]), 1)
        self.assertIn("ollama pull", res["errors"][0])

    def test_ask_claude(self):
        res = self.relay.ask("plan my thesis", tier="claude")
        self.assertEqual(res["tier"], "claude")
        self.assertEqual(res["handoff"], "plan my thesis")
        self.assertIsNone(res["provider"])
        self.assertEqual(res["text"], "")

    def test_ask_history_and_system(self):
        hist = [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"}]
        self.relay.ask("q2", tier="cloud", history=hist, system="be brief")
        sent = self.srv.chat_requests("gemini")[0]["body"]["messages"]
        self.assertEqual([m["content"] for m in sent], ["be brief", "q1", "a1", "q2"])
        self.assertEqual(len(hist), 2)  # caller's history is not modified


# =========================================================================== 7. status() and doctor()


class TestStatusDoctor(RelayTestBase):

    def test_status_after_a_call(self):
        self.run_relay("hello", tier="cloud")
        st = self.relay.status()
        self.assertEqual(st["local"], {"running": True, "model_installed": True, "models": ["qwen3.8:27b"],
                                       "model": "qwen3.8:27b"})
        self.assertEqual([c["name"] for c in st["cloud"]], ["gemini", "openrouter", "groq"])
        gem = st["cloud"][0]
        self.assertTrue(gem["has_key"])
        self.assertEqual(gem["key_env"], "FAKE_GEMINI_KEY")
        self.assertEqual(gem["used_today"], 1)
        self.assertEqual(gem["models"][0], {"id": "gem-a", "used_today": 1, "daily_limit": None, "blocked": None})
        self.assertEqual(st["cloud"][1]["daily_limit"], 50)
        self.assertEqual(st["cloud_ready"], 5)
        self.assertEqual(len(st["today"]), 1)
        self.assertEqual(self.srv.requests[-1]["path"], "/ollama/api/tags")

    def test_status_missing_key_and_blocked(self):
        del self.keys["FAKE_GROQ_KEY"]
        self.srv.on("gemini", "chat", http_error(404, "model does not exist"), model="gem-a")
        self.run_relay("hello", tier="cloud")
        st = self.relay.status()
        groq = st["cloud"][2]
        self.assertFalse(groq["has_key"])
        self.assertEqual(groq["key_env"], "FAKE_GROQ_KEY")
        self.assertEqual(groq["signup"], "https://example.test/groq-signup")
        self.assertEqual(st["cloud"][0]["models"][0]["blocked"], "model not available")
        self.assertEqual(st["cloud_ready"], 3)  # gem-b, or-a, or-b

    def test_status_ollama_model_missing(self):
        self.srv.tags = {"models": [{"name": "llama3:latest"}, {"name": "qwen3.8:14b"}]}
        st = self.relay.status()
        self.assertTrue(st["local"]["running"])
        self.assertFalse(st["local"]["model_installed"])

    def test_status_ollama_down(self):
        self.srv.default("ollama", "tags", close_now())
        st = self.relay.status()
        self.assertFalse(st["local"]["running"])
        self.assertIn("cannot reach", st["local"]["detail"])

    def test_local_status_latest_suffix(self):
        self.cfg["local"]["model"] = "llama3"
        self.srv.tags = {"models": [{"name": "llama3:latest"}]}
        self.assertTrue(self.relay.local_status()["model_installed"])
        self.cfg["local"]["model"] = "llama3:8b"
        self.assertFalse(self.relay.local_status()["model_installed"])

    def test_doctor_all_ok(self):
        self.srv.models = {"gemini": ["gem-a", "gem-b"], "openrouter": ["or-a:free", "or-b:free"],
                           "groq": ["groq-a"]}
        lines = self.relay.doctor()
        self.assertEqual(lines[0], "LOCAL  ok: qwen3.8:27b")
        self.assertEqual(lines[1:], ["CLOUD  gemini: gem-a ok", "CLOUD  gemini: gem-b ok",
                                     "CLOUD  openrouter: or-a:free ok", "CLOUD  openrouter: or-b:free ok",
                                     "CLOUD  groq: groq-a ok"])
        reqs = [r for r in self.srv.requests if r["endpoint"] == "models"]
        self.assertEqual(reqs[0]["headers"]["authorization"], "Bearer " + KEYS["FAKE_GEMINI_KEY"])
        self.assertEqual(reqs[1]["headers"]["x-title"], "Relay")
        self.assertEqual(reqs[0]["method"], "GET")

    def test_doctor_gemini_style_ids_and_not_offered(self):
        self.srv.models = {"gemini": ["models/gem-a", "models/other"], "openrouter": ["or-a:free"], "groq": []}
        lines = self.relay.doctor()
        self.assertIn("CLOUD  gemini: gem-a ok", lines)
        self.assertIn("CLOUD  gemini: gem-b NOT OFFERED (edit config.json)", lines)
        self.assertIn("CLOUD  openrouter: or-b:free NOT OFFERED (edit config.json)", lines)
        self.assertIn("CLOUD  groq: groq-a NOT OFFERED (edit config.json)", lines)

    def test_doctor_missing_key_names_env_var_and_signup(self):
        del self.keys["FAKE_GROQ_KEY"]
        lines = self.relay.doctor()
        line = [x for x in lines if x.startswith("CLOUD  groq")]
        self.assertEqual(len(line), 1)
        self.assertIn("FAKE_GROQ_KEY", line[0])
        self.assertIn("https://example.test/groq-signup", line[0])
        self.assertFalse([r for r in self.srv.requests if r["route"] == "groq"])

    def test_doctor_local_lines(self):
        self.srv.tags = {"models": []}
        self.assertEqual(self.relay.doctor()[0], "LOCAL  Ollama runs, but qwen3.8:27b is not downloaded")
        self.srv.default("ollama", "tags", close_now())
        self.assertTrue(self.relay.doctor()[0].startswith("LOCAL  Ollama is not reachable at "))


# =========================================================================== 8. get_key()


class TestGetKey(unittest.TestCase):
    NAME = "RELAY_TEST_ONLY_KEY_9F3A"

    def test_saved_value_wins_over_the_process_copy(self):
        """4 Dec 2026: a process started before the key was changed keeps the old value in its environment, so the
        saved (registry) value comes first; the process value is only the fallback."""
        with mock.patch.dict(os.environ, {self.NAME: "from-env"}), \
                mock.patch.object(relay, "_windows_user_env", return_value="from-registry"):
            self.assertEqual(relay.get_key(self.NAME), "from-registry")
        with mock.patch.dict(os.environ, {self.NAME: "from-env"}), \
                mock.patch.object(relay, "_windows_user_env", return_value=None):
            self.assertEqual(relay.get_key(self.NAME), "from-env")

    def test_env_value_is_stripped(self):
        with mock.patch.dict(os.environ, {self.NAME: "  from-env \n"}), \
                mock.patch.object(relay, "_windows_user_env", return_value=None):
            self.assertEqual(relay.get_key(self.NAME), "from-env")

    def test_empty_or_blank_env_falls_back_to_registry(self):
        for val in ("", "   ", "\t"):
            with self.subTest(val=val), mock.patch.dict(os.environ, {self.NAME: val}), \
                    mock.patch.object(relay, "_windows_user_env", return_value="from-registry") as reg:
                self.assertEqual(relay.get_key(self.NAME), "from-registry")
                reg.assert_called_once_with(self.NAME)

    def test_missing_env_uses_registry(self):
        env = {k: v for k, v in os.environ.items() if k != self.NAME}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(relay, "_windows_user_env", return_value="from-registry"):
            self.assertEqual(relay.get_key(self.NAME), "from-registry")

    def test_missing_everywhere_is_none(self):
        env = {k: v for k, v in os.environ.items() if k != self.NAME}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(relay, "_windows_user_env", return_value=None):
            self.assertIsNone(relay.get_key(self.NAME))

    def test_empty_name_is_none_without_lookup(self):
        with mock.patch.object(relay, "_windows_user_env", return_value="x") as reg:
            self.assertIsNone(relay.get_key(""))
            self.assertIsNone(relay.get_key(None))
            reg.assert_not_called()

    def anthropic(self, env, registry):
        # an empty process environment and a fake registry: no real key on this PC is ever read
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(relay, "_windows_user_env", side_effect=registry.get):
            return relay.get_key("ANTHROPIC_API_KEY")

    def test_relays_own_anthropic_name_wins(self):
        both = {"RELAY_ANTHROPIC_API_KEY": "own", "ANTHROPIC_API_KEY": "shared"}
        self.assertEqual(self.anthropic(both, {}), "own")
        self.assertEqual(self.anthropic({}, both), "own")
        # saved for Relay in the registry beats an ANTHROPIC_API_KEY this process inherited
        self.assertEqual(self.anthropic({"ANTHROPIC_API_KEY": "shared"}, {"RELAY_ANTHROPIC_API_KEY": "own"}), "own")

    def test_another_anthropic_key_on_the_pc_is_never_used(self):
        # owner, 29 Nov: Relay uses only a key given to it, never one that happens to be on the PC
        shared = {"ANTHROPIC_API_KEY": "shared"}
        self.assertIsNone(self.anthropic(shared, {}))
        self.assertIsNone(self.anthropic({}, shared))
        self.assertIsNone(self.anthropic(shared, shared))
        self.assertIsNone(self.anthropic({"RELAY_ANTHROPIC_API_KEY": "  "}, shared))
        self.assertIsNone(self.anthropic({}, {}))

    def test_other_names_do_not_look_at_the_anthropic_names(self):
        with mock.patch.dict(os.environ, {"RELAY_ANTHROPIC_API_KEY": "own"}, clear=True), \
                mock.patch.object(relay, "_windows_user_env", return_value=None) as reg:
            self.assertIsNone(relay.get_key("GROQ_API_KEY"))
            reg.assert_called_once_with("GROQ_API_KEY")


# =========================================================================== 9. Usage


class TestUsage(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="relay-usage-")
        self.addCleanup(self.tmp.cleanup)
        self.clock = FakeClock(MIDNIGHT - 1)  # 23:59:59 UTC
        self.u = relay.Usage(Path(self.tmp.name) / "nested" / "dir" / "usage.db", clock=self.clock)

    def test_creates_parent_dirs(self):
        self.assertTrue((Path(self.tmp.name) / "nested" / "dir" / "usage.db").exists())

    def test_count_today_day_boundary(self):
        self.u.record("cloud", "p", "m", True)
        self.assertEqual(self.u.count_today("p"), 1)
        self.assertEqual(self.u.count_today("p", "m"), 1)
        self.clock.advance(2)  # 00:00:01 next day
        self.assertEqual(self.u.count_today("p"), 0)
        self.u.record("cloud", "p", "m", True)
        self.assertEqual(self.u.count_today("p", "m"), 1)

    def test_count_today_only_ok_and_per_model(self):
        self.u.record("cloud", "p", "m1", True)
        self.u.record("cloud", "p", "m1", False, "fail")
        self.u.record("cloud", "p", "m2", True)
        self.u.record("cloud", "q", "m1", True)
        self.assertEqual(self.u.count_today("p"), 2)
        self.assertEqual(self.u.count_today("p", "m1"), 1)
        self.assertEqual(self.u.count_today("p", "m3"), 0)

    def test_today_aggregation(self):
        self.u.record("cloud", "p", "m", True, "", 10, 5)
        self.u.record("cloud", "p", "m", False, "x", None, None)
        self.u.record("local", "ollama", "q", True, "", 3, None)
        self.clock.advance(-3600)  # yesterday's... same day, earlier; still today
        self.u.record("cloud", "p", "m", True, "", 1, 1)
        self.clock.set(MIDNIGHT - 2 * 86400)
        self.u.record("cloud", "p", "m", True, "", 100, 100)  # two days ago: excluded
        self.clock.set(MIDNIGHT - 1)
        rows = self.u.today()
        self.assertEqual(rows, [
            {"tier": "cloud", "provider": "p", "model": "m", "ok": 2, "calls": 3, "in_tokens": 11, "out_tokens": 6},
            {"tier": "local", "provider": "ollama", "model": "q", "ok": 1, "calls": 1, "in_tokens": 3,
             "out_tokens": 0},
        ])

    def test_block_expiry_and_star_scope(self):
        now = self.clock()
        self.u.block("p", "m", now + 10, "r1")
        self.assertEqual(self.u.blocked_reason("p", "m"), "r1")
        self.assertIsNone(self.u.blocked_reason("p", "other"))
        self.clock.advance(9.99)
        self.assertEqual(self.u.blocked_reason("p", "m"), "r1")
        self.clock.advance(0.01)
        self.assertIsNone(self.u.blocked_reason("p", "m"))
        self.u.block("p", "*", self.clock() + 10, "whole")
        self.assertEqual(self.u.blocked_reason("p", "anything"), "whole")
        self.assertEqual(self.u.blocked_reason("p", "*"), "whole")
        self.assertIsNone(self.u.blocked_reason("q", "anything"))

    def test_block_replaces_previous(self):
        self.u.block("p", "m", self.clock() + 10, "old")
        self.u.block("p", "m", self.clock() + 20, "new")
        self.assertEqual(self.u.blocked_reason("p", "m"), "new")

    def test_unblock_all(self):
        self.u.block("p", "m", self.clock() + 100, "a")
        self.u.block("q", "*", self.clock() + 100, "b")
        self.u.unblock_all()
        self.assertIsNone(self.u.blocked_reason("p", "m"))
        self.assertIsNone(self.u.blocked_reason("q", "x"))

    def test_note_truncated(self):
        self.u.record("cloud", "p", "m", False, "n" * 1000)
        con = sqlite3.connect(self.u.path)
        try:
            note = con.execute("SELECT note FROM calls").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(len(note), 300)

    def test_day_helpers(self):
        self.assertEqual(relay.utc_day(T0), "2026-11-27")
        self.assertEqual(relay.next_utc_midnight(T0), MIDNIGHT)
        self.assertEqual(relay.next_utc_midnight(MIDNIGHT), MIDNIGHT + 86400)
        self.assertEqual(relay.utc_day(MIDNIGHT - 0.001), "2026-11-27")
        self.assertEqual(relay.utc_day(MIDNIGHT), "2026-11-28")


# =========================================================================== 10. unicode and CRLF


HINDI = "नमस्ते! कृपया इसका अनुवाद करें 🚀🙏"


class TestUnicode(RelayTestBase):

    def test_hindi_and_emoji_cloud_round_trip(self):
        answer = ["उत्तर ", "यहाँ है 👍", "🎉 ठीक"]
        self.srv.on("gemini", "chat", sse(answer, split=3))  # 3-byte pieces split UTF-8 characters
        evs = self.run_relay(HINDI, tier="cloud")
        self.assertEqual(text_of(evs), "".join(answer))
        self.assertEqual(self.srv.chat_requests("gemini")[0]["body"]["messages"][0]["content"], HINDI)

    def test_hindi_and_emoji_local_round_trip(self):
        answer = ["नम", "स्ते 🙂", " दोस्त"]
        self.srv.on("ollama", "chat", ndjson(answer, crlf=True, split=2))
        evs = self.run_relay(HINDI, tier="local")
        self.assertEqual(text_of(evs), "".join(answer))
        self.assertEqual(self.srv.chat_requests("ollama")[0]["body"]["messages"][0]["content"], HINDI)

    def test_crlf_sse_lines(self):
        self.srv.on("gemini", "chat", sse(["line one\n", "line two"], crlf=True, comments=True,
                                          usage={"prompt_tokens": 1, "completion_tokens": 2}))
        evs = self.run_relay("hello", tier="cloud")
        self.assertEqual(text_of(evs), "line one\nline two")
        self.assertEqual(evs[-1]["provider"], "gemini")

    def test_unicode_handoff_and_prefix(self):
        evs = self.run_relay("/claude " + HINDI, tier="local")
        self.assertEqual(of_type(evs, "handoff")[0]["prompt"], HINDI)

    def test_unicode_classifier(self):
        self.srv.on("ollama", "chat", ndjson(["CLOUD"]))
        evs = self.run_relay(HINDI, tier="auto")
        self.assertEqual(of_type(evs, "route")[0]["tier"], "cloud")
        self.assertIn(HINDI, self.srv.chat_requests("ollama")[0]["body"]["messages"][0]["content"])


# =========================================================================== 11. run() edge cases


class TestRunEdgeCases(RelayTestBase):
    EMPTY = [{"type": "error", "message": "empty request"}, {"type": "done", "tier": None}]

    def test_empty_messages(self):
        self.assertEqual(self.run_relay([]), self.EMPTY)

    def test_blank_user_text(self):
        for content in ("", "   ", "\n\t "):
            with self.subTest(content=content):
                self.assertEqual(self.run_relay(content, tier="cloud"), self.EMPTY)
        self.assertEqual(self.srv.requests, [])

    def test_no_user_message(self):
        msgs = [{"role": "system", "content": "s"}, {"role": "assistant", "content": "a"},
                {"role": "tool", "content": "t"}]
        self.assertEqual(self.run_relay(msgs), self.EMPTY)

    def test_prefix_alone_is_an_empty_request(self):
        # BUG: the empty check runs before the /tier prefix is stripped, so "/cloud" alone sends an
        # empty prompt to a model (wasting quota) instead of reporting an empty request.
        for text in ("/cloud", "/local   ", "/claude\n"):
            with self.subTest(text=text):
                self.srv.reset()
                evs = self.run_relay(text, tier="auto")
                self.assertEqual(evs, self.EMPTY)
                self.assertEqual(self.srv.requests, [])

    def test_list_content_parts_do_not_crash(self):
        # BUG: OpenAI-style content parts (a list) reach re.match() in the prefix check -> TypeError,
        # and would be sent to Ollama, whose /api/chat only accepts a string content.
        msgs = [{"role": "user", "content": [{"type": "text", "text": "hello there"}]}]
        evs = self.run_relay(msgs, tier="local")
        self.assertEqual(text_of(evs), "local answer")
        self.assertIsInstance(self.srv.chat_requests("ollama")[0]["body"]["messages"][0]["content"], str)


# =========================================================================== 12. documents (MarkItDown)


FAKE_OK = '''import os, sys
sys.stdout.reconfigure(encoding="utf-8")
print("# Converted by fake")
print()
print("File:", os.path.basename(sys.argv[1]))
print("\\u0928\\u092e\\u0938\\u094d\\u0924\\u0947 \\u0926\\u0941\\u0928\\u093f\\u092f\\u093e")
'''
FAKE_FAIL = '''import sys
sys.stderr.write("Traceback (most recent call last):\\nValueError: this PDF is encrypted\\n")
sys.exit(3)
'''
FAKE_SLEEP = '''import time
time.sleep(60)
print("never printed")
'''
FAKE_BIG = '''import sys
sys.stdout.write("x" * 5000)
'''
FAKE_BLANK = '''print("   ")
'''


class TestDocuments(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="relay docs ")
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.docs = self.dir / "my documents"
        self.docs.mkdir()
        self.ok = self.script("fake_ok.py", FAKE_OK)
        self.fail_ = self.script("fake_fail.py", FAKE_FAIL)
        self.sleep = self.script("fake_sleep.py", FAKE_SLEEP)
        self.big = self.script("fake_big.py", FAKE_BIG)
        self.blank = self.script("fake_blank.py", FAKE_BLANK)

    def script(self, name, body):
        p = self.dir / name
        p.write_text(body, encoding="utf-8")
        return [sys.executable, str(p)]

    def doc(self, name, data=b"%PDF-1.4 fake\x00\x01"):
        p = self.docs / name
        p.write_bytes(data)
        return p

    def test_plain_text_file(self):
        p = self.doc("notes.txt", "hello\nworld".encode())
        self.assertEqual(relay.document_text(p), ("hello\nworld", ""))

    def test_plain_text_never_calls_converter(self):
        p = self.doc("notes.md", b"# title")
        with mock.patch.object(relay, "find_markitdown", side_effect=AssertionError("called")):
            self.assertEqual(relay.document_text(p, converter=self.fail_), ("# title", ""))

    def test_bom_file(self):
        p = self.doc("bom.txt", "\ufeffcaf\u00e9".encode("utf-8"))
        self.assertEqual(relay.document_text(p), ("caf\u00e9", ""))
        u16 = self.doc("wide.txt", "wide text".encode("utf-16"))
        self.assertEqual(relay.document_text(u16), ("wide text", ""))

    def test_binary_is_skipped(self):
        p = self.doc("blob.bin", b"\x89PNG\r\n\x00\x00data")
        self.assertEqual(relay.document_text(p), ("", "binary file"))

    def test_empty_plain_file_is_not_a_skip(self):
        self.assertEqual(relay.document_text(self.doc("empty.txt", b"")), ("", ""))

    def test_plain_text_truncation(self):
        p = self.doc("long.txt", b"a" * 500)
        text, note = relay.document_text(p, max_chars=100)
        self.assertEqual((len(text), note), (100, "truncated to 100 characters"))

    def test_missing_and_folder_never_raise(self):
        text, note = relay.document_text(self.docs / "nope.txt")
        self.assertEqual(text, "")
        self.assertTrue(note)
        text, note = relay.document_text(self.docs)
        self.assertEqual(text, "")
        self.assertTrue(note)

    def test_pdf_converted_via_fake(self):
        p = self.doc("report.pdf")
        text, note = relay.document_text(p, converter=self.ok)
        self.assertIn("# Converted by fake", text)
        self.assertIn("File: report.pdf", text)
        self.assertEqual(note, "converted with MarkItDown")

    def test_every_listed_extension_uses_the_converter(self):
        for ext in sorted(relay.MARKITDOWN_EXTS):
            with self.subTest(ext=ext):
                text, note = relay.document_text(self.doc("f" + ext), converter=self.ok)
                self.assertIn("Converted by fake", text)
        text, note = relay.document_text(self.doc("UPPER.PDF"), converter=self.ok)
        self.assertIn("Converted by fake", text)

    def test_converter_missing(self):
        p = self.doc("report.pdf")
        with mock.patch.object(relay, "find_markitdown", return_value=None):
            self.assertEqual(relay.document_text(p), ("", "MarkItDown is not installed, so this PDF was skipped"))
            self.assertEqual(relay.document_text(self.doc("a.docx"))[1],
                             "MarkItDown is not installed, so this DOCX was skipped")

    def test_converter_that_cannot_start(self):
        text, note = relay.document_text(self.doc("r.pdf"), converter=[str(self.dir / "no_such_tool.exe")])
        self.assertEqual(text, "")
        self.assertTrue(note.startswith("conversion failed:"), note)

    def test_converter_failing(self):
        text, note = relay.document_text(self.doc("secret.pdf"), converter=self.fail_)
        self.assertEqual(text, "")
        self.assertEqual(note, "conversion failed: ValueError: this PDF is encrypted")

    def test_converter_with_no_output(self):
        text, note = relay.document_text(self.doc("scan.pdf"), converter=self.blank)
        self.assertEqual(text, "")
        self.assertIn("no text", note)

    def test_timeout(self):
        t0 = time.time()
        text, note = relay.document_text(self.doc("slow.pdf"), converter=self.sleep, timeout=1)
        self.assertEqual((text, note), ("", "conversion timed out"))
        self.assertLess(time.time() - t0, 20)

    def test_truncation_of_converted_text(self):
        text, note = relay.document_text(self.doc("big.pdf"), converter=self.big, max_chars=100)
        self.assertEqual(len(text), 100)
        self.assertEqual(note, "converted with MarkItDown, truncated to 100 characters")

    def test_hindi_output_and_path_with_spaces(self):
        p = self.doc("\u0930\u093f\u092a\u094b\u0930\u094d\u091f final.pdf")
        text, note = relay.document_text(p, converter=self.ok)
        self.assertIn("\u0928\u092e\u0938\u094d\u0924\u0947 \u0926\u0941\u0928\u093f\u092f\u093e", text)
        self.assertIn("final.pdf", text)
        self.assertEqual(note, "converted with MarkItDown")

    def test_module_override_and_string_setting(self):
        p = self.doc("o.pdf")
        with mock.patch.object(relay, "MARKITDOWN_OVERRIDE", self.ok):
            self.assertIn("Converted by fake", relay.document_text(p)[0])
        self.assertEqual(relay._as_command("  C:\\tools\\markitdown.exe "), ["C:\\tools\\markitdown.exe"])
        self.assertIsNone(relay._as_command(""))
        self.assertIsNone(relay._as_command([1, 2]))

    def test_find_markitdown_order(self):
        cfg = {"tools": {"markitdown": self.ok}}
        self.assertEqual(relay.find_markitdown(cfg), self.ok)
        on_path = lambda n: "C:\\fake\\markitdown.exe" if n == "markitdown" else None  # noqa: E731
        with mock.patch.object(relay.shutil, "which", side_effect=on_path):
            self.assertEqual(relay.find_markitdown({"tools": {"markitdown": ["nonexistent_tool_xyz"]}}),
                             ["C:\\fake\\markitdown.exe"])
        fake_home = self.dir / "home"
        (fake_home / ".local" / "bin").mkdir(parents=True)
        exe = fake_home / ".local" / "bin" / "markitdown.exe"
        exe.write_bytes(b"")
        with mock.patch.object(relay.shutil, "which", return_value=None), \
                mock.patch.dict(os.environ, {"USERPROFILE": str(fake_home), "APPDATA": str(self.dir / "ad")}):
            self.assertEqual(relay.find_markitdown({}), [str(exe)])
            exe.unlink()
            self.assertIsNone(relay.find_markitdown({}))

    def test_cli_file_flag(self):
        seen = {}

        class FakeRelay:
            def __init__(self):
                pass

            def run(self, messages, **kw):
                seen["messages"] = messages
                yield {"type": "text", "text": "ok"}
                yield {"type": "done", "tier": "cloud"}

        txt = self.doc("my notes.txt", b"plain words")
        pdf = self.doc("deck summary.pdf")
        missing = self.docs / "gone.pdf"
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(relay, "Relay", FakeRelay), mock.patch.object(relay, "MARKITDOWN_OVERRIDE", self.ok), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = relay._cli(["ask", "Summarise", "these", "--file", str(txt), "--file", str(pdf),
                               "--file", str(self.docs / "blob.bin")])
        self.assertEqual(code, 0)
        prompt = seen["messages"][0]["content"]
        self.assertTrue(prompt.startswith("Summarise these\n\n===== FILE: my notes.txt ====="))
        self.assertIn("plain words", prompt)
        self.assertIn("===== FILE: deck summary.pdf =====", prompt)
        self.assertIn("Converted by fake", prompt)
        self.assertIn("===== END OF FILE: deck summary.pdf =====", prompt)
        self.assertIn("[relay] file my notes.txt: included", err.getvalue())
        self.assertIn("[relay] file deck summary.pdf: converted with MarkItDown", err.getvalue())
        self.assertNotIn("blob.bin =====", prompt)
        self.assertIn("[relay] file blob.bin:", err.getvalue())

    def test_status_text_is_plain_english(self):
        st = {"local": {"running": False, "model_installed": False, "model": "inkling-2-mini:26b-a5b"},
              "cloud_ready": 2,
              "cloud": [{"name": "openrouter", "label": "OpenRouter (free models)", "has_key": True,
                         "key_env": "OPENROUTER_API_KEY", "signup": "https://x.test", "enabled": True,
                         "used_today": 3, "daily_limit": 50, "blocked": None,
                         "models": [{"id": "a:free", "used_today": 3, "daily_limit": None,
                                     "blocked": "out of free quota"}]},
                        {"name": "groq", "label": "Groq (free tier)", "has_key": False, "key_env": "GROQ_API_KEY",
                         "signup": "https://g.test", "enabled": True, "used_today": 0, "daily_limit": None,
                         "blocked": None, "models": [{"id": "g", "used_today": 0, "daily_limit": 1000,
                                                      "blocked": None}]}],
              "today": []}
        text = relay.status_text(st)
        self.assertIn("Local: switched off", text)
        self.assertIn("starts by itself", text)
        self.assertIn("OpenRouter (free models): key: yes, used today 3 of 50", text)
        self.assertIn("a:free: blocked (out of free quota)", text)
        self.assertIn("Groq (free tier): key: no", text)
        self.assertIn("GROQ_API_KEY", text)
        self.assertNotIn("g: used today", text)  # no key: its models aren't listed
        st["cloud"][1]["has_key"] = True
        self.assertIn("g: used today 0 of 1000", relay.status_text(st))
        self.assertNotRegex(text, "[" + chr(0x2013) + chr(0x2014) + "]")  # no en or em dashes
        st["local"] = {"running": True, "model_installed": True, "model": "inkling-2-mini:26b-a5b"}
        self.assertIn("Local: ready (inkling-2-mini:26b-a5b)", relay.status_text(st))
        st["local"] = {"running": True, "model_installed": False, "model": "inkling-2-mini:26b-a5b"}
        self.assertIn("ollama pull inkling-2-mini:26b-a5b", relay.status_text(st))

    def test_cli_status_prints_text_and_json_on_request(self):
        class FakeRelay:
            cfg = {}

            def status(self):
                return {"local": {"running": True, "model_installed": True, "model": "m"}, "cloud": [],
                        "cloud_ready": 0, "today": []}
        for args, want in ((["status"], "Local: ready (m)"), (["status", "--json"], '"cloud_ready": 0')):
            out = io.StringIO()
            with mock.patch.object(relay, "Relay", FakeRelay), contextlib.redirect_stdout(out):
                self.assertEqual(relay._cli(args), 0)
            self.assertIn(want, out.getvalue())

    def test_cli_start(self):
        calls = []

        def fake(running, result=(True, "started")):
            class FakeRelay:
                def ollama_running(self):
                    return running

                def start_ollama(self):
                    calls.append(1)
                    return result
            return FakeRelay
        for running, result, code, want, starts in (
                (True, (True, ""), 0, "already running", 0),
                (False, (True, "started"), 0, "is running", 1),
                (False, (False, "it did not answer"), 1, "could not start", 1)):
            calls.clear()
            out = io.StringIO()
            with mock.patch.object(relay, "Relay", fake(running, result)), contextlib.redirect_stdout(out):
                self.assertEqual(relay._cli(["start"]), code)
            self.assertIn(want, out.getvalue())
            self.assertEqual(len(calls), starts)

    def test_cli_skipped_file_is_reported(self):
        seen = {}

        class FakeRelay:
            def __init__(self):
                pass

            def run(self, messages, **kw):
                seen["messages"] = messages
                yield {"type": "done", "tier": "cloud"}

        pdf = self.doc("x.pdf")
        err = io.StringIO()
        with mock.patch.object(relay, "Relay", FakeRelay), mock.patch.object(relay, "MARKITDOWN_OVERRIDE", self.fail_), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            relay._cli(["ask", "hi", "--file", str(pdf)])
        self.assertEqual(seen["messages"][0]["content"], "hi")
        self.assertIn("conversion failed", err.getvalue())

    def test_no_dashes_in_notes(self):
        notes = [relay.document_text(self.doc("n.pdf"), converter=self.fail_)[1],
                 relay.document_text(self.doc("n2.pdf"), converter=self.big, max_chars=10)[1]]
        with mock.patch.object(relay, "find_markitdown", return_value=None):
            notes.append(relay.document_text(self.doc("n3.pdf"))[1])
        for n in notes:
            self.assertNotIn("\u2013", n)
            self.assertNotIn("\u2014", n)


if __name__ == "__main__":
    unittest.main(verbosity=2)
