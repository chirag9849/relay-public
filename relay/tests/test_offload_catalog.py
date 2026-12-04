"""The newest free models without an app update (offload_catalog.py and offload.refresh_catalog, 4 Dec 2026).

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

OPENROUTER_LIST = {"data": [
    {"id": "deepseek/deepseek-v5:free", "context_length": 163840, "created": 50,
     "pricing": {"prompt": "0", "completion": "0", "request": "0"}},
    {"id": "deepseek/deepseek-v5", "context_length": 163840, "created": 50,          # the paid twin: no :free
     "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "deepseek/deepseek-v6:free", "context_length": 163840, "created": 60,     # priced: never free
     "pricing": {"prompt": "0.0000003", "completion": "0"}},
    {"id": "deepseek/deepseek-r3-distill-70b:free", "context_length": 64000,        # deny: distill
     "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "google/gemma-5-12b-it:free", "context_length": 32000, "expiration_date": "2026-12-10",
     "pricing": {"prompt": "0", "completion": "0"}},                                  # going away: skipped
    {"id": "nvidia/nemotron-4-nano-30b:free", "context_length": 128000,
     "pricing": {"prompt": "0", "completion": "0"}},
]}


def shipped(name: str) -> dict:
    return copy.deepcopy(next(p for p in SHIPPED["offload"]["providers"] if p["name"] == name))


class Pure(unittest.TestCase):
    def test_shipped_groq_rule_picks_the_newest_biggest_and_a_fast_one(self):
        picks = oc.pick(GROQ_LIST["data"], shipped("groq")["catalog"])
        self.assertEqual([m["id"] for m in picks], ["openai/gpt-oss-240b", "openai/gpt-oss-20b"])
        self.assertEqual(picks[0]["strength"], "strong")
        self.assertEqual(picks[1]["speed"], "fast")
        self.assertTrue(all(m["daily_limit"] == 1000 for m in picks))

    def test_shipped_openrouter_rule_takes_only_free_ids_with_zero_prices(self):
        ids = [e["id"] for e in oc.candidates(OPENROUTER_LIST["data"], shipped("openrouter")["catalog"])]
        self.assertEqual(ids, ["deepseek/deepseek-v5:free", "nvidia/nemotron-4-nano-30b:free"])

    def test_shipped_gemini_rules(self):
        listing = [{"name": "models/gemini-3.8-flash", "inputTokenLimit": 1048576},
                   {"name": "models/gemini-3.9-flash-preview", "inputTokenLimit": 1048576},
                   {"name": "models/gemini-3.8-flash-image", "inputTokenLimit": 1048576},
                   {"name": "models/gemini-3.6-flash-lite", "inputTokenLimit": 1048576},
                   {"name": "models/gemini-4-carbon", "inputTokenLimit": 1048576},      # paid codename: never
                   {"name": "models/gemini-3.8-pro", "inputTokenLimit": 1048576}]
        rows = [{**r, "id": r["name"]} for r in listing]
        self.assertEqual([m["id"] for m in oc.pick(rows, shipped("gemini")["catalog"])], ["gemini-3.9-flash-preview"])
        self.assertEqual([m["id"] for m in oc.pick(rows, shipped("gemini-lite")["catalog"])], ["gemini-3.6-flash-lite"])

    def test_no_allow_list_picks_nothing_and_broken_patterns_name_nothing(self):
        self.assertEqual(oc.pick(GROQ_LIST["data"], {"allow": []}), [])
        self.assertEqual(oc.pick(GROQ_LIST["data"], {"allow": ["(unclosed"]}), [])

    def test_odd_ids_are_skipped(self):
        rows = [{"id": "openai/gpt-oss-120b; rm -rf"}, {"id": "x" * 300}, {"id": None}, "not a dict"]
        self.assertEqual(oc.candidates(rows, {"allow": ["."]}), [])

    def test_models_for_puts_smoked_picks_first_then_pinned(self):
        prov = shipped("groq")
        cache = {"providers": {"groq": {"picked": [{"id": "openai/gpt-oss-240b"}, {"id": "openai/gpt-oss-20b"},
                                                    {"id": "priced", "price_in": 1}],
                                        "smoke": {"openai/gpt-oss-240b": {"ok": True}, "priced": {"ok": True},
                                                  "openai/gpt-oss-20b": {"ok": False, "ts": 0}}}}}
        ids = [m["id"] for m in oc.models_for(prov, cache)]
        self.assertEqual(ids, ["openai/gpt-oss-240b", "openai/gpt-oss-120b", "openai/gpt-oss-20b"])
        self.assertEqual([m["id"] for m in oc.models_for(prov, cache, use_catalog=False)],
                         ["openai/gpt-oss-120b", "openai/gpt-oss-20b"])
        self.assertEqual([m["id"] for m in oc.models_for(prov, None)], ["openai/gpt-oss-120b", "openai/gpt-oss-20b"])

    def test_due_once_a_day(self):
        cache = {"providers": {"groq": {"tried": 1000.0}}}
        self.assertFalse(oc.due(cache, "groq", 1000.0 + 3600))
        self.assertTrue(oc.due(cache, "groq", 1000.0 + oc.REFRESH_S))
        self.assertTrue(oc.due(cache, "gemini", 0))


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
        self.keys = {"GROQ_API_KEY": "fake-groq-KEY-000", "OPENROUTER_API_KEY": "fake-or-KEY-000"}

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


class Refresh(_Env):
    def test_reads_lists_smokes_new_picks_once_and_caches(self):
        STATE["models"] = {"groq": (200, GROQ_LIST), "openrouter": (200, OPENROUTER_LIST)}
        lines = self.refresh(self.cfg("groq", "openrouter"), now=10_000.0)
        self.assertIn("groq: 7 listed, using openai/gpt-oss-240b, openai/gpt-oss-20b", lines)
        gets = [h for h in STATE["hits"] if h[0] == "GET"]
        self.assertEqual(sorted(h[1] for h in gets), ["/groq/models", "/openrouter/models"])
        smokes = [h[2] for h in STATE["hits"] if h[0] == "POST"]
        self.assertEqual(sorted(smokes), sorted(["openai/gpt-oss-240b", "openai/gpt-oss-20b",
                                                 "deepseek/deepseek-v5:free", "nvidia/nemotron-4-nano-30b:free"]))
        row = self.cache()["providers"]["groq"]
        self.assertTrue(row["ok"])
        self.assertTrue(row["smoke"]["openai/gpt-oss-240b"]["ok"])
        # a second refresh the same day reads nothing; force reads again but never smokes a model twice
        STATE["hits"].clear()
        self.refresh(self.cfg("groq", "openrouter"), now=10_100.0)
        self.assertEqual(STATE["hits"], [])
        self.refresh(self.cfg("groq", "openrouter"), now=10_200.0, force=True)
        self.assertEqual([h[0] for h in STATE["hits"]], ["GET", "GET"])

    def test_smoke_sends_only_the_fixed_line_and_counts_in_usage(self):
        STATE["models"] = {"groq": (200, GROQ_LIST)}
        seen = []
        real = offload.call

        def caller(prov, model, key, messages, *a):
            seen.append([m["content"] for m in messages])
            return real(prov, model, key, messages, *a)
        offload.refresh_catalog(self.cfg("groq"), key_lookup=self.keys.get, usage=self.usage, caller=caller)
        self.assertTrue(seen)
        self.assertTrue(all(s == [offload.LIVE_TEST_TEXT] for s in seen))
        self.assertEqual(self.usage.count_today("groq"), len(seen))

    def test_failed_smoke_keeps_the_model_out(self):
        STATE["models"] = {"groq": (200, GROQ_LIST)}
        STATE["chat"]["openai/gpt-oss-240b"] = (500, "")
        self.refresh(self.cfg("groq"))
        o = offload.Offloader(self.cfg("groq"), usage=self.usage, key_lookup=self.keys.get,
                              store=offload.Store(self.dir / "offload.db"))
        ids = [m["id"] for _p, m, _k in o.candidates()]
        self.assertNotIn("openai/gpt-oss-240b", ids)
        self.assertEqual(ids[0], "openai/gpt-oss-20b")          # the smoked fast pick, then the pinned ones
        self.assertIn("openai/gpt-oss-120b", ids)

    def test_list_failure_keeps_old_picks_and_waits_a_day(self):
        STATE["models"] = {"groq": (200, GROQ_LIST)}
        self.refresh(self.cfg("groq"), now=1_000.0)
        STATE["models"] = {"groq": (500, {"error": "down"})}
        lines = self.refresh(self.cfg("groq"), now=1_000.0 + oc.REFRESH_S)
        self.assertIn("list not read", " ".join(lines))
        row = self.cache()["providers"]["groq"]
        self.assertFalse(row["ok"])
        self.assertEqual(row["picked"][0]["id"], "openai/gpt-oss-240b")
        STATE["hits"].clear()
        self.refresh(self.cfg("groq"), now=1_000.0 + oc.REFRESH_S + 60)
        self.assertEqual(STATE["hits"], [])

    def test_no_key_no_request_and_switch_off(self):
        STATE["models"] = {"groq": (200, GROQ_LIST)}
        lines = offload.refresh_catalog(self.cfg("groq"), key_lookup={}.get, usage=self.usage)
        self.assertIn("groq: no key, list not read", lines)
        lines = self.refresh(self.cfg("groq", catalog=False))
        self.assertIn("switched off", lines[0])
        self.assertEqual(STATE["hits"], [])

    def test_a_paid_provider_list_is_never_read(self):
        cfg = self.cfg("groq")
        cfg["offload"]["providers"][0]["paid"] = True
        STATE["models"] = {"groq": (200, GROQ_LIST)}
        self.refresh(cfg)
        self.assertEqual(STATE["hits"], [])

    def test_key_never_in_lines_or_cache(self):
        STATE["models"] = {"groq": (401, {"error": "bad key fake-groq-KEY-000"})}
        lines = self.refresh(self.cfg("groq"))
        self.assertNotIn("fake-groq-KEY-000", " ".join(lines))
        self.assertNotIn("fake-groq-KEY-000", oc.cache_path(self.dir).read_text(encoding="utf-8"))


class Chain(_Env):
    def test_new_model_first_then_falls_through_to_pinned(self):
        STATE["models"] = {"groq": (200, GROQ_LIST)}
        self.refresh(self.cfg("groq"))
        o = offload.Offloader(self.cfg("groq"), usage=self.usage, key_lookup=self.keys.get,
                              store=offload.Store(self.dir / "offload.db"))
        STATE["hits"].clear()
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

    def test_a_config_from_a_test_never_starts_a_refresh(self):
        offload.Offloader(self.cfg("groq"), usage=self.usage, key_lookup=self.keys.get,
                          store=offload.Store(self.dir / "offload.db")).candidates()
        self.bg.assert_not_called()

    def test_the_real_config_starts_one_background_refresh_when_stale(self):
        with mock.patch.object(offload, "load_config", return_value=self.cfg("groq")):
            o = offload.Offloader(None, usage=self.usage, key_lookup=self.keys.get,
                                  store=offload.Store(self.dir / "offload.db"))
            o.candidates()
        self.bg.assert_called_once()

    def test_catalog_off_uses_pinned_only(self):
        STATE["models"] = {"groq": (200, GROQ_LIST)}
        self.refresh(self.cfg("groq"))
        o = offload.Offloader(self.cfg("groq", catalog=False), usage=self.usage, key_lookup=self.keys.get,
                              store=offload.Store(self.dir / "offload.db"))
        self.assertEqual([m["id"] for _p, m, _k in o.candidates()], ["openai/gpt-oss-120b", "openai/gpt-oss-20b"])


if __name__ == "__main__":
    unittest.main()
