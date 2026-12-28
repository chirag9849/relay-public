"""The newest free models without an app update (offload_catalog.py, 4 Dec 2026; Groq only and once a month since
28 Dec 2026, rule 250; the monthly check itself: test_free_model_update.py).

Fake HTTP servers on 127.0.0.1 only, made-up model ids, a temp data folder, fake keys. No network, nothing paid."""
from __future__ import annotations

import copy
import http.server
import json
import os
import socketserver
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import offload  # noqa: E402
import offload_catalog as oc  # noqa: E402
import relay as relay_core  # noqa: E402

SHIPPED = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
TASK = "Convert this CSV to JSON:\n```\nfruit,qty\napple,3\n```"

# ---------------------------------------------------------------- a fake provider: /models and /chat/completions

STATE: dict = {"models": {}, "chat": {}, "hits": []}


class _H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _out(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        prov = self.path.strip("/").split("/")[0]
        STATE["hits"].append(("GET", self.path, ""))
        code, body = STATE["models"].get(prov, (404, {"error": "none"}))
        self._out(code, body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        STATE["hits"].append(("POST", self.path, body.get("model")))
        rule = STATE["chat"].get(body.get("model"), (200, "ready"))
        if rule[0] != 200:
            return self._out(rule[0], {"error": {"message": "boom"}})
        self._out(200, {"choices": [{"message": {"content": rule[1]}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 5, "completion_tokens": 2}})


class _TS(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


GROQ_LIST = {"object": "list", "data": [
    {"id": "openai/gpt-oss-20b", "context_window": 131072, "active": True, "created": 1},
    {"id": "openai/gpt-oss-120b", "context_window": 131072, "active": True, "created": 1},
    {"id": "openai/gpt-oss-240b", "context_window": 131072, "active": True, "created": 9},    # newer and bigger
    {"id": "openai/gpt-oss-safeguard-20b", "context_window": 131072, "active": True},         # deny: safeguard
    {"id": "whisper-large-v4", "context_window": 448, "active": True},                         # not allowed
    {"id": "qwen/qwen4-32b", "context_window": 131072, "active": False},                       # switched off
    {"id": "meta-llama/llama-4-tiny", "context_window": 8000, "active": True},                 # context too small
]}

PRICED_LIST = {"data": [                               # the "price_zero" rule, for a provider that names prices
    {"id": "deepseek/deepseek-v5:free", "context_length": 163840, "created": 50,
     "pricing": {"prompt": "0", "completion": "0", "request": "0"}},
    {"id": "deepseek/deepseek-v5", "context_length": 163840, "created": 50,          # the paid twin: no :free
     "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "deepseek/deepseek-v6:free", "context_length": 163840, "created": 60,     # priced: never free
     "pricing": {"prompt": "0.0000003", "completion": "0"}},
    {"id": "google/gemma-5-12b-it:free", "context_length": 32000, "expiration_date": "2026-12-10",
     "pricing": {"prompt": "0", "completion": "0"}},                                  # going away: skipped
    {"id": "nvidia/nemotron-4-nano-30b:free", "context_length": 128000,
     "pricing": {"prompt": "0", "completion": "0"}},
]}
PINNED = [m["id"] for m in next(p for p in SHIPPED["offload"]["providers"] if p["name"] == "groq")["models"]]


def shipped(name: str) -> dict:
    return copy.deepcopy(next(p for p in SHIPPED["offload"]["providers"] if p["name"] == name))


class Pure(unittest.TestCase):
    def test_only_groq_is_shipped(self):
        self.assertEqual([p["name"] for p in SHIPPED["offload"]["providers"]], ["groq"])
        self.assertTrue(all(p["name"] == "groq" for p in SHIPPED.get("cloud") or []))
        self.assertEqual(PINNED[:2], ["openai/gpt-oss-120b", "openai/gpt-oss-20b"])

    def test_the_shipped_rule_leaves_out_everything_that_is_not_a_chat_model(self):
        cat = shipped("groq")["catalog"]
        self.assertEqual([e["id"] for e in oc.candidates(GROQ_LIST["data"], cat)],
                         ["openai/gpt-oss-240b", "openai/gpt-oss-120b", "openai/gpt-oss-20b"])
        odd = [{"id": i, "context_window": 131072, "active": True} for i in
               ("groq/compound", "groq/compound-mini", "canopylabs/orpheus-v1-english", "playai-tts", "whisper-large-v3",
                "meta-llama/llama-guard-4-12b", "meta-llama/llama-prompt-guard-2-86m", "openai/gpt-oss-300b-preview")]
        self.assertEqual(oc.candidates(odd, cat), [])

    def test_the_price_rule_takes_only_free_ids_with_zero_prices(self):
        ids = [e["id"] for e in oc.candidates(PRICED_LIST["data"], {"free": "price_zero", "allow": ["^deepseek/", "."]})]
        self.assertEqual(ids, ["deepseek/deepseek-v5:free", "nvidia/nemotron-4-nano-30b:free"])

    def test_no_allow_list_picks_nothing_and_broken_patterns_name_nothing(self):
        self.assertEqual(oc.candidates(GROQ_LIST["data"], {"allow": []}), [])
        self.assertEqual(oc.candidates(GROQ_LIST["data"], {"allow": ["(unclosed"]}), [])

    def test_odd_ids_are_skipped(self):
        rows = [{"id": "openai/gpt-oss-120b; rm -rf"}, {"id": "x" * 300}, {"id": None}, "not a dict"]
        self.assertEqual(oc.candidates(rows, {"allow": ["."]}), [])

    def test_family_and_version(self):
        self.assertEqual(oc.family("qwen/qwen3.8-27b"), oc.family("qwen/qwen4-32b"))
        self.assertEqual(oc.family("openai/gpt-oss-120b"), oc.family("openai/gpt-oss-2-120b"))
        self.assertNotEqual(oc.family("openai/gpt-oss-120b"), oc.family("qwen/qwen4-32b"))
        self.assertGreater(oc.version("qwen/qwen4-32b"), oc.version("qwen/qwen3.8-27b"))

    def test_challengers(self):
        prov = shipped("groq")
        rows = [{"id": i, "context_window": 131072, "created": c} for i, c in
                (("openai/gpt-oss-120b", 10), ("openai/gpt-oss-20b", 10), ("qwen/qwen3.8-27b", 12),
                 ("qwen/qwen4-32b", 5), ("newlab/chat-1-200b", 20), ("oldlab/chat-1-200b", 3))]
        got = {e["id"]: (e["why"], e["against"]) for e in oc.challengers(rows, prov["catalog"], prov["models"])}
        self.assertEqual(got, {"qwen/qwen4-32b": ("family", "qwen/qwen3.8-27b"),        # a higher version
                               "newlab/chat-1-200b": ("new", "openai/gpt-oss-120b")})    # came out later
        self.assertEqual([e["id"] for e in oc.challengers(rows, prov["catalog"], prov["models"], {"qwen/qwen4-32b"})],
                         ["newlab/chat-1-200b"])

    def test_models_for_puts_chosen_ones_first_then_pinned_without_the_gone(self):
        prov = shipped("groq")
        row = {"picked": [{"id": "openai/gpt-oss-240b"}, {"id": "openai/gpt-oss-20b"}, {"id": "priced", "price_in": 1},
                          {"id": "never/tested"}],
               "smoke": {"openai/gpt-oss-240b": {"ok": True}, "priced": {"ok": True}}}
        cache = {"providers": {"groq": row}}
        rest = [m for m in PINNED if m != "openai/gpt-oss-20b"]
        self.assertEqual([m["id"] for m in oc.models_for(prov, cache)],
                         ["openai/gpt-oss-240b", "openai/gpt-oss-20b"] + rest)
        self.assertEqual([m["id"] for m in oc.models_for(prov, cache, use_catalog=False)], PINNED)
        self.assertEqual([m["id"] for m in oc.models_for(prov, None)], PINNED)
        row["gone"] = {"openai/gpt-oss-240b": 1}
        self.assertEqual([m["id"] for m in oc.models_for(prov, cache)][0], "openai/gpt-oss-20b")
        row["gone"] = {i: 1 for i in PINNED + ["openai/gpt-oss-240b"]}
        self.assertTrue(oc.models_for(prov, cache))             # all gone: tried, not left with nothing

    def test_real_limits_win_over_the_written_ones(self):
        prov = shipped("groq")
        with tempfile.TemporaryDirectory() as d:
            path = oc.cache_path(Path(d))
            head = {"x-ratelimit-limit-requests": "1000", "x-ratelimit-limit-tokens": "6000"}
            oc.note_limits(path, prov, PINNED[0], head)
            stamp = path.stat().st_mtime_ns
            oc.note_limits(path, prov, PINNED[0], head)               # the same again: nothing is written
            oc.note_limits(path, prov, PINNED[0], {"x-ratelimit-limit-tokens": "junk"})
            self.assertEqual(path.stat().st_mtime_ns, stamp)
            first, second = oc.models_for(prov, oc.load(path))[:2]
        self.assertEqual((first["daily_limit"], first["tokens_per_minute"]), (1000, 6000))
        self.assertEqual(second["daily_limit"], prov["models"][1]["daily_limit"])

    def test_due_once_a_month_and_the_next_day_after_a_failure(self):
        cache = {"providers": {"groq": {"next": 1000.0 + oc.REFRESH_S}}}
        self.assertFalse(oc.due(cache, "groq", 1000.0 + 86_400))
        self.assertTrue(oc.due(cache, "groq", 1000.0 + oc.REFRESH_S))
        self.assertTrue(oc.due({"providers": {"groq": {"tried": 5.0}}}, "groq", 6.0))    # a row from the daily reading
        self.assertTrue(oc.due(cache, "other", 0))
        self.assertTrue(oc.due({"providers": {"groq": {"next": 10 ** 12}}}, "groq", 1000.0))   # the clock was wrong


class _Env(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = _TS(("127.0.0.1", 0), _H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        STATE.update({"models": {}, "chat": {}, "hits": []})
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(self.dir)})
        env.start()
        self.addCleanup(env.stop)
        p = mock.patch.object(offload, "_paused", return_value=False)
        p.start()
        self.addCleanup(p.stop)
        bg = mock.patch.object(offload, "_refresh_in_background")
        self.bg = bg.start()
        self.addCleanup(bg.stop)
        self.usage = relay_core.Usage(self.dir / "usage.db")
        self.keys = {"GROQ_API_KEY": "fake-groq-KEY-000"}

    def cfg(self, *names, **over):
        provs = []
        for n in names:
            p = shipped(n)
            p["base_url"] = f"{self.base}/{n}"
            p.pop("daily_limit", None)
            provs.append(p)
        off = {"enabled": True, "timeout": 5, "max_attempts": 6, "privacy": "loose", "providers": provs}
        off.update(over)
        return {"router": {"quota_backoff_seconds": 1}, "offload": off}

    def refresh(self, cfg, **kw):
        return offload.refresh_catalog(cfg, key_lookup=self.keys.get, usage=self.usage, **kw)

    def cache(self):
        return oc.load(oc.cache_path(self.dir))


class Chain(_Env):
    def pick(self, mid="openai/gpt-oss-240b"):
        def fn(row):
            row.update(picked=[{"id": mid, "context_tokens": 131072, "strength": "strong"}],
                       smoke={mid: {"ok": True, "ts": 1}}, next=10 ** 12)
        oc.change(oc.cache_path(self.dir), "groq", fn)

    def offloader(self, cfg):
        return offload.Offloader(cfg, usage=self.usage, key_lookup=self.keys.get,
                                 store=offload.Store(self.dir / "offload.db"))

    def test_the_chosen_model_first_then_falls_through_to_pinned(self):
        self.pick()
        o = self.offloader(self.cfg("groq"))
        STATE["chat"]["openai/gpt-oss-240b"] = (200, '[{"fruit": "apple", "qty": 3}]')
        res = o.run({"task": TASK})
        self.assertTrue(res["offloaded"], res)
        self.assertEqual(res["model"], "openai/gpt-oss-240b")
        # the new model breaks: the next model answers, the task is not lost
        STATE["chat"]["openai/gpt-oss-240b"] = (500, "")
        STATE["chat"]["openai/gpt-oss-120b"] = (200, '[{"fruit": "apple", "qty": 3}]')
        with mock.patch.object(relay_core.Relay, "_handle_failure", lambda *a: None):
            res = o.run({"task": TASK})
        self.assertTrue(res["offloaded"], res)
        self.assertNotEqual(res["model"], "openai/gpt-oss-240b")

    def test_a_retired_model_is_left_out_and_a_check_is_due_at_once(self):
        self.pick()
        STATE["chat"]["openai/gpt-oss-240b"] = (404, "")
        STATE["chat"]["openai/gpt-oss-120b"] = (200, '[{"fruit": "apple", "qty": 3}]')
        res = self.offloader(self.cfg("groq")).run({"task": TASK})
        self.assertEqual(res["model"], "openai/gpt-oss-120b")
        self.assertIn("openai/gpt-oss-240b", self.cache()["providers"]["groq"]["gone"])
        self.assertTrue(oc.due(self.cache(), "groq"))
        self.assertIsNone(self.usage.blocked_reason("groq", "*"))      # the key is fine, only the model is gone

    def test_a_config_from_a_test_never_starts_a_check(self):
        self.offloader(self.cfg("groq")).candidates()
        self.bg.assert_not_called()

    def test_the_real_config_starts_one_background_check_when_due(self):
        with mock.patch.object(offload, "load_config", return_value=self.cfg("groq")):
            self.offloader(None).candidates()
        self.bg.assert_called_once()

    def test_catalog_off_uses_pinned_only(self):
        self.pick()
        self.assertEqual([m["id"] for _p, m, _k in self.offloader(self.cfg("groq", catalog=False)).candidates()], PINNED)

    def test_too_much_for_one_minute_goes_to_claude_with_the_reason(self):
        big = "Summarise this text:\n```\n" + "The river rose in spring and fell in autumn. " * 1200 + "\n```"
        res = self.offloader(self.cfg("groq")).run({"task": big})
        self.assertFalse(res["offloaded"], res)
        self.assertIn("tokens a minute", res["reason"])
        self.assertEqual(STATE["hits"], [])


if __name__ == "__main__":
    unittest.main()
