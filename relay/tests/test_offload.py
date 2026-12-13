"""Free model offload (offload.py): providers, limits, fallback, the gate, checks, batch, hook note, savings, and
"no keys or switched off = nothing changes". Fake HTTP server only, no network, a temp data folder per test."""
from __future__ import annotations

import copy
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (str(ROOT), str(ROOT / "hooks")):
    if p not in sys.path:
        sys.path.insert(0, p)

import offload  # noqa: E402
import relay as relay_core  # noqa: E402
from tests.fakes import FakeServer, http_error, json_resp  # noqa: E402

KEYS = {"KEY_A": "sk-a-SECRET-123", "KEY_B": "sk-b-SECRET-456", "KEY_C": "sk-c-SECRET-789", "ACCT": "acct42"}


def completion(text, finish="stop", usage=(40, 12), headers=None):
    body = {"id": "x", "object": "chat.completion",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": finish}],
            "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]}}
    return json_resp(body, headers=headers)


def make_cfg(base: str, **over) -> dict:
    off = {
        "enabled": True, "timeout": 5, "parallel": 4, "per_provider_parallel": 2,
        "providers": [
            {"name": "pa", "label": "Provider A", "base_url": f"{base}/pa", "key_env": "KEY_A", "signup": "https://a",
             "no_training": True,
             "models": [{"id": "a-strong", "daily_limit": 100, "context_tokens": 32000, "strength": "strong"},
                        {"id": "a-fast", "daily_limit": 100, "context_tokens": 32000, "speed": "fast"}]},
            {"name": "pb", "label": "Provider B", "base_url": f"{base}/pb", "key_env": "KEY_B", "signup": "https://b",
             "no_training": False,
             "models": [{"id": "b-strong", "daily_limit": 100, "context_tokens": 32000, "strength": "strong"}]},
            {"name": "pc", "label": "Provider C", "base_url": f"{base}/pc", "key_env": "KEY_C", "signup": "https://c",
             "no_training": False,
             "models": [{"id": "c-model", "context_tokens": 1000000, "strength": "strong"}]},
        ]}
    off.update(over)
    return {"router": {"quota_backoff_seconds": 120}, "offload": off}


class FakeClock:
    def __init__(self, t=1_765_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def no_sensitive(text):
    return []


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = FakeServer().start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def setUp(self):
        self.srv.reset()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(self.dir)})
        env.start()
        self.addCleanup(env.stop)
        self.keys = dict(KEYS)
        self.cfg = make_cfg(self.srv.base)
        self.clock = FakeClock()
        self.usage = relay_core.Usage(self.dir / "usage.db", clock=self.clock)
        self.store = offload.Store(self.dir / "offload.db", clock=self.clock)

    def lookup(self, name):
        return self.keys.get(name)

    def off(self, cfg=None, sensitive=no_sensitive):
        return offload.Offloader(cfg or self.cfg, usage=self.usage, key_lookup=self.lookup,
                                 sensitive_check=sensitive, store=self.store)

    def chat_reqs(self, route=None):
        return [r for r in self.srv.requests if r["path"].endswith("/chat/completions")
                and (route is None or r["path"].startswith(f"/{route}/"))]


TASK = "Convert this CSV to JSON, one object per row:\nname,qty\napple,3\npear,5"


# --------------------------------------------------------------------------- adapters, limits, fallback

class TestAdapters(Base):
    def test_success_parses_and_records(self):
        self.srv.on("pa", "chat", completion('[{"name": "apple", "qty": 3}]'))
        res = self.off().run({"task": TASK, "public_ok": True, "check": "json"})
        self.assertTrue(res["offloaded"], res)
        self.assertEqual((res["provider"], res["model"]), ("pa", "a-strong"))
        self.assertEqual(res["tokens"]["in"], 40)
        self.assertIn("valid JSON", res["checks_passed"])
        req = self.chat_reqs()[0]
        self.assertEqual(req["headers"]["authorization"], "Bearer " + KEYS["KEY_A"])
        body = req["body"]
        self.assertFalse(body["stream"])
        self.assertEqual(body["messages"][0], {"role": "system", "content": offload.SYSTEM})
        self.assertEqual(len(body["messages"]), 2)          # no memory, no history
        self.assertEqual(self.usage.count_today("pa", "a-strong"), 1)

    def test_no_memory_or_private_terms_in_request(self):
        self.srv.on("pa", "chat", completion("ok"))
        self.off().run({"task": "Write a docstring for: def add(a, b): return a + b"})
        sent = json.dumps(self.chat_reqs()[0]["body"])
        self.assertNotIn("CLAUDE.md", sent)
        self.assertNotIn("memory", sent.lower())

    def test_429_falls_back_and_blocks(self):
        self.srv.on("pa", "chat", http_error(429, {"error": {"message": "Rate limit reached"}}, {"Retry-After": "30"}),
                    model="a-strong")
        self.srv.on("pb", "chat", completion("done"))
        res = self.off().run({"task": TASK, "public_ok": True})
        self.assertTrue(res["offloaded"])
        self.assertEqual(res["provider"], "pb")
        self.assertTrue(any("pa/a-strong" in a for a in res["attempts"]))
        self.assertEqual(self.usage.blocked_reason("pa", "a-strong"), "out of free quota")
        self.clock.t += 31
        self.assertIsNone(self.usage.blocked_reason("pa", "a-strong"))

    def test_per_day_429_blocks_until_midnight(self):
        self.srv.on("pa", "chat", http_error(429, {"error": {"message": "Rate limit exceeded: requests per day (RPD)"}}),
                    model="a-strong")
        self.srv.on("pb", "chat", completion("done"))
        self.off().run({"task": TASK, "public_ok": True})
        self.clock.t += 3600
        self.assertTrue(self.usage.blocked_reason("pa", "a-strong"))

    def test_rate_limit_header_blocks_next_call(self):
        self.srv.on("pa", "chat", completion("one", headers={"x-ratelimit-remaining-requests-day": "0"}),
                    model="a-strong")
        o = self.off()
        self.assertEqual(o.run({"task": TASK, "public_ok": True})["model"], "a-strong")
        self.assertTrue(self.usage.blocked_reason("pa", "a-strong"))
        self.srv.on("pa", "chat", completion("two"))
        self.assertNotEqual(o.run({"task": TASK, "public_ok": True})["model"], "a-strong")

    def test_auth_error_blocks_whole_provider_and_masks_key(self):
        self.srv.on("pa", "chat", http_error(401, {"error": {"message": "bad key sk-a-SECRET-123"}}), model="a-strong")
        self.srv.on("pb", "chat", completion("done"))
        res = self.off().run({"task": TASK, "public_ok": True})
        self.assertEqual(res["provider"], "pb")
        self.assertNotIn("SECRET", json.dumps(res))
        self.assertEqual(self.usage.blocked_reason("pa", "*"), "API key rejected")
        notes = self.usage._q("SELECT note FROM calls", fetch=True) if hasattr(self.usage, "_q") else []
        self.assertNotIn("SECRET", json.dumps(notes))

    def test_timeout_falls_back(self):
        from tests.fakes import hang
        cfg = make_cfg(self.srv.base, timeout=0.5)
        self.srv.on("pa", "chat", hang(2), model="a-strong")
        self.srv.on("pb", "chat", completion("done"))
        res = self.off(cfg).run({"task": TASK, "public_ok": True})
        self.assertEqual(res["provider"], "pb")

    def test_missing_key_skipped(self):
        del self.keys["KEY_A"]
        self.srv.on("pb", "chat", completion("done"))
        res = self.off().run({"task": TASK, "public_ok": True})
        self.assertEqual(res["provider"], "pb")
        self.assertFalse(self.chat_reqs("pa"))

    def test_daily_limit_skips(self):
        for _ in range(100):
            self.usage.record("cloud", "pa", "a-strong", True, "")
        self.srv.on("pa", "chat", completion("fast"), model="a-fast")
        res = self.off().run({"task": TASK, "public_ok": True})
        self.assertNotEqual(res["model"], "a-strong")

    def test_anthropic_key_never_used(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["offload"]["providers"] = [dict(cfg["offload"]["providers"][0], key_env="ANTHROPIC_API_KEY")]
        self.keys["ANTHROPIC_API_KEY"] = self.keys["RELAY_ANTHROPIC_API_KEY"] = "sk-ant-x"
        res = self.off(cfg).run({"task": TASK, "public_ok": True})
        self.assertFalse(res["offloaded"])
        self.assertFalse(self.chat_reqs())

    def test_url_variable_filled_or_skipped(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["offload"]["providers"][0]["base_url"] = self.srv.base + "/{ACCT}"
        self.srv.on("acct42", "chat", completion("done"))
        self.assertEqual(self.off(cfg).run({"task": TASK, "public_ok": True})["provider"], "pa")
        self.assertTrue(self.chat_reqs("acct42"))
        del self.keys["ACCT"]
        self.srv.on("pb", "chat", completion("done"))
        self.assertEqual(self.off(cfg).run({"task": TASK, "public_ok": True})["provider"], "pb")

    def test_all_fail_says_not_offloaded(self):
        for r in ("pa", "pb", "pc"):
            self.srv.default(r, "chat", http_error(500, "boom"))
        res = self.off().run({"task": TASK, "public_ok": True})
        self.assertFalse(res["offloaded"])
        self.assertIn("not offloaded", offload.format_result(res))
        self.assertLessEqual(len(self.chat_reqs()), 4)          # max_attempts

    def test_paid_provider_never_in_the_chain(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["offload"]["providers"][2]["paid"] = True
        self.assertNotIn("pc", [p["name"] for p, _m, _u in self.off(cfg).chain("good", "convert", 1000)])
        cfg = copy.deepcopy(self.cfg)
        cfg["offload"]["providers"][2]["models"][0]["price_in"] = 0.3
        self.assertNotIn("pc", [p["name"] for p, _m, _u in self.off(cfg).chain("good", "convert", 1000)])

    def test_quality_fast_puts_fast_models_first(self):
        chain = self.off().chain("fast", "convert", 1000)
        self.assertEqual(chain[0][1]["id"], "a-fast")
        chain = self.off().chain("good", "convert", 1000)
        self.assertEqual(chain[0][1]["id"], "a-strong")

    def test_context_too_small_skipped(self):
        cfg = copy.deepcopy(self.cfg)
        for p in cfg["offload"]["providers"][:2]:
            for m in p["models"]:
                m["context_tokens"] = 100
        self.srv.on("pc", "chat", completion("done"))
        self.assertEqual(self.off(cfg).run({"task": TASK, "public_ok": True})["provider"], "pc")

    def test_reset_parsing(self):
        self.assertAlmostEqual(offload.parse_reset("2m59.56s"), 179.56)
        self.assertAlmostEqual(offload.parse_reset("350ms"), 0.35)
        self.assertEqual(offload.parse_reset("60"), 60)
        self.assertIsNone(offload.parse_reset("1765000000"))
        self.assertIsNone(offload.parse_reset("soon"))
        self.assertIsNone(offload.header_block({"x-ratelimit-remaining-requests": "3"}))
        self.assertEqual(offload.header_block({"x-ratelimit-remaining-requests": "0",
                                               "x-ratelimit-reset-requests": "7.5s"})[0], 7.5)


# --------------------------------------------------------------------------- the gate

class TestGate(Base):
    QUALIFY = [
        TASK,
        "Write a regex that matches ISO dates like 2026-12-02 and nothing else.",
        "Write a Python function slugify(s) that lowercases, trims and joins words with hyphens, with unittest tests.",
        "Summarise this paragraph in two sentences: The mitochondria is the powerhouse of the cell. It makes ATP.",
        "Translate into French: The meeting starts at noon.",
        "Generate 10 rows of fake test data as CSV with columns id, city, temperature.",
        "Extract every URL from this text: see https://example.com and http://example.org/page for details.",
        "Explain this error: TypeError: unsupported operand type(s) for +: 'int' and 'str'",
        "Write a docstring for this function: def area(r): return 3.14159 * r * r",
        "Write boilerplate for a Python argparse CLI with --verbose and --out options.",
    ]
    REFUSE = [
        ("Fix the bug in the code you wrote above.", "chat"),
        ("Refactor my repo's server.py to use asyncio.", "chat"),
        ("Read C:\\Users\\you\\Documents\\notes.txt and summarise it.", "files"),
        ("Summarise /home/user/project/README.md", "files"),
        ("Should I use SQLite or Postgres for my app?", "judgement"),
        ("Write an email to my boss asking for leave next week.", "personal"),
        ("My doctor said my symptoms are mild; summarise what that means.", "personal"),
        ("Search the web for today's news about Nvidia.", "tools"),
        ("Reformat: contact a.b@example.com or +91 98765 43210", "sensitive"),
        ("Convert to JSON: card 4111 1111 1111 1111 expiry 12/29", "sensitive"),
        ("", "empty"),
    ]

    def test_qualifying_tasks_pass(self):
        for t in self.QUALIFY:
            ok, why = offload.gate(t, "", no_sensitive)
            self.assertTrue(ok, (t, why))

    def test_real_privacy_scan_used_by_default(self):
        ok, why = offload.gate("Reformat: contact a.b@example.com today", "")
        self.assertFalse(ok)
        self.assertIn("sensitive", why)

    def test_non_qualifying_refused(self):
        for t, _ in self.REFUSE:
            ok, why = offload.gate(t, "")
            self.assertFalse(ok, t)
            self.assertTrue(why)

    def test_scan_failure_fails_closed(self):
        def broken(text):
            raise RuntimeError("x")
        self.assertFalse(offload.gate(TASK, "", broken)[0])

    def test_too_long_refused(self):
        self.assertFalse(offload.gate("x " * 40_000, "", no_sensitive)[0])

    def test_refused_task_never_sent_and_logged_without_text(self):
        res = self.off(sensitive=None).run({"task": "Write an email to my boss asking for leave."})
        self.assertFalse(res["offloaded"])
        self.assertFalse(self.srv.requests)
        rows = self.store._exec("SELECT * FROM offload", fetch=True)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("boss", json.dumps(rows))

    def test_expected_output_is_scanned_too(self):
        res = self.off(sensitive=None).run({"task": TASK, "expected_output": "mail it to a.b@example.com"})
        self.assertFalse(res["offloaded"])

    def test_private_goes_only_to_no_training(self):
        self.srv.default("pa", "chat", http_error(500, "down"))
        res = self.off().run({"task": TASK, "private": True})
        self.assertFalse(res["offloaded"])
        self.assertFalse(self.chat_reqs("pb"))
        self.assertFalse(self.chat_reqs("pc"))

    def test_kinds(self):
        self.assertEqual(offload.task_kind(TASK), "convert")
        self.assertEqual(offload.task_kind("Write a regex for emails"), "regex")
        self.assertEqual(offload.task_kind("Translate into Hindi: hello"), "translate")
        self.assertEqual(offload.task_kind("anything", "docstring"), "docstring")
        self.assertEqual(offload.task_kind("hmm"), "other")


# --------------------------------------------------------------------------- checks and the retry

class TestChecks(Base):
    def test_json_schema(self):
        schema = {"type": "array", "items": {"type": "object", "required": ["name", "qty"],
                                             "properties": {"qty": {"type": "integer", "minimum": 0}}}}
        ok, _, _ = offload.run_checks('```json\n[{"name": "a", "qty": 1}]\n```', {"json_schema": schema})
        self.assertTrue(ok)
        ok, _, failed = offload.run_checks('[{"name": "a", "qty": -1}]', {"json_schema": schema})
        self.assertFalse(ok)
        self.assertIn("below", failed[0])
        ok, _, _ = offload.run_checks('[{"name": "a"}]', {"json_schema": schema})
        self.assertFalse(ok)

    def test_python_regex_contains(self):
        self.assertTrue(offload.run_checks("```python\ndef f(x):\n    return x\n```", {"python": True})[0])
        self.assertFalse(offload.run_checks("def f(x) return x", {"python": True})[0])
        self.assertTrue(offload.run_checks("abc 123", {"regex": r"\d{3}"})[0])
        self.assertFalse(offload.run_checks("abc", {"contains": ["xyz"]})[0])
        self.assertFalse(offload.run_checks("   ", {})[0])
        self.assertFalse(offload.run_checks("cut", {}, "length")[0])

    def test_normalise_check(self):
        self.assertEqual(offload.normalise_check("json"), {"json": True})
        self.assertEqual(offload.normalise_check("must compile as Python"), {"python": True})
        self.assertEqual(offload.normalise_check("regex:^a"), {"regex": "^a"})
        with self.assertRaises(ValueError):
            offload.normalise_check("regex:(")
        with self.assertRaises(ValueError):
            offload.normalise_check("looks good")

    def test_failed_check_retries_once_on_another_provider(self):
        self.srv.on("pa", "chat", completion("not json"), model="a-strong")
        self.srv.on("pb", "chat", completion('{"ok": true}'))
        res = self.off().run({"task": TASK, "public_ok": True, "check": "json"})
        self.assertTrue(res["offloaded"])
        self.assertEqual(res["provider"], "pb")
        self.assertIn("check failed", res["attempts"][0])

    def test_only_one_retry_on_check(self):
        for r in ("pa", "pb", "pc"):
            self.srv.default(r, "chat", completion("not json"))
        res = self.off().run({"task": TASK, "public_ok": True, "check": "json"})
        self.assertFalse(res["offloaded"])
        self.assertIn("failed the check", res["reason"])
        self.assertEqual(len(self.chat_reqs()), 2)

    def test_bad_check_refused_before_sending(self):
        res = self.off().run({"task": TASK, "public_ok": True, "check": {"regex": "("}})
        self.assertFalse(res["offloaded"])
        self.assertFalse(self.srv.requests)

    def test_cut_off_answer_retried(self):
        self.srv.on("pa", "chat", completion("half", finish="length"), model="a-strong")
        self.srv.on("pb", "chat", completion("whole"))
        self.assertEqual(self.off().run({"task": TASK, "public_ok": True})["provider"], "pb")


# --------------------------------------------------------------------------- batch

class TestBatch(Base):
    def test_batch_runs_all_in_order_spread_over_providers(self):
        for r in ("pa", "pb", "pc"):
            self.srv.default(r, "chat", completion(f"{r} answer"))
        specs = [{"task": f"Translate into French: sentence number {i}."} for i in range(4)]
        out = self.off().run_batch(specs)
        self.assertEqual(len(out), 4)
        self.assertTrue(all(r["offloaded"] for r in out))
        firsts = {(r["provider"], r["model"]) for r in out}
        self.assertGreater(len(firsts), 1)                  # not all on the first provider

    def test_batch_cap_and_mixed_results(self):
        self.srv.default("pa", "chat", completion("ok"))
        specs = [{"task": TASK, "public_ok": True}] * 3 + [{"task": "Write an email to my boss."}] + [{"task": TASK, "public_ok": True}] * 10
        out = self.off().run_batch(specs)
        self.assertEqual(len(out), len(specs))              # nothing is dropped silently
        self.assertFalse(out[3]["offloaded"])
        cap = offload.DEFAULTS["batch_max"]
        self.assertTrue(all(not r["offloaded"] and "at most" in r["reason"] for r in out[cap:]))
        text = offload.format_batch(out)
        self.assertIn("14 tasks: 7 done, 7 not offloaded", text)

    def test_tool_entry_batch_and_single(self):
        self.srv.default("pa", "chat", completion('{"a": 1}'))
        factory = lambda: self.off()  # noqa: E731
        text, err = offload.tool_offload({"tasks": [{"task": TASK, "public_ok": True, "check": "json"}, {"task": TASK, "public_ok": True}]}, factory)
        self.assertFalse(err)
        self.assertIn("2 tasks: 2 done", text)
        text, err = offload.tool_offload({"task": TASK, "public_ok": True}, factory)
        self.assertFalse(err)
        self.assertIn("DRAFT from a free model", text)
        self.assertIn("record_comparison", text)
        self.assertTrue(offload.tool_offload({}, factory)[1])
        self.assertTrue(offload.tool_offload({"tasks": "x"}, factory)[1])


# --------------------------------------------------------------------------- verdicts and learning

class TestVerdicts(Base):
    def test_verdict_updates_saving(self):
        self.srv.on("pa", "chat", completion("x" * 4000))
        res = self.off().run({"task": TASK, "public_ok": True, "claude_model": "opus"})
        oid = res["offload_id"]
        o = self.off()
        self.assertEqual(o.record_verdict(oid, "accepted"), "accepted")
        self.assertGreater(self.store.get(oid)["saved_usd"], 0)
        self.assertEqual(o.record_verdict(f"#{oid}", "claude_better"), "rejected")
        self.assertEqual(self.store.get(oid)["saved_usd"], 0)        # rejected counts nothing (a free provider)
        with self.assertRaises(ValueError):
            o.record_verdict(oid, "meh")
        with self.assertRaises(ValueError):
            o.record_verdict(9999, "accepted")

    def test_kind_that_keeps_failing_stops(self):
        self.srv.default("pa", "chat", completion("ok"))
        o = self.off()
        for _ in range(5):
            o.record_verdict(o.run({"task": "Write a regex for dates."})["offload_id"], "rejected")
        res = o.run({"task": "Write a regex for times."})
        self.assertFalse(res["offloaded"])
        self.assertIn("keep failing", res["reason"])
        self.assertTrue(o.run({"task": TASK, "public_ok": True})["offloaded"])     # other kinds still go

    def test_weak_provider_goes_last_for_that_kind(self):
        self.srv.default("pa", "chat", completion("ok"))
        o = self.off()
        for _ in range(3):
            res = o.run({"task": "Translate into French: hello."})
            self.assertEqual(res["provider"], "pa")
            o.record_verdict(res["offload_id"], "fixed" if _ == 0 else "rejected")
        chain = o.chain("good", "translate", 100)
        self.assertNotEqual(chain[0][0]["name"], "pa")


# --------------------------------------------------------------------------- savings

class TestSavings(Base):
    def test_saving_formula(self):
        # opus output US$20 per Mtok: (1000 - 200) * 20e-6
        self.assertAlmostEqual(offload.saving_usd("opus", 1000, 200), 0.016)
        self.assertAlmostEqual(offload.saving_usd("sonnet", 1000, 200), 0.008)
        self.assertEqual(offload.saving_usd("opus", 100, 200), 0)
        self.assertAlmostEqual(offload.saving_usd("opus", 1000, 200, "fixed"), 0.008)
        self.assertEqual(offload.saving_usd("opus", 1000, 200, "rejected"), 0)
        self.assertAlmostEqual(offload.saving_usd("opus", 100_000, 200, "accepted", cap_tokens=1000), 0.016)

    def test_no_paid_cost_left(self):
        self.assertFalse(hasattr(offload, "provider_cost"))
        self.assertFalse(hasattr(offload, "reserve_spend"))

    def test_claude_model_from_turn_file(self):
        d = self.dir / "turn_model"
        d.mkdir()
        (d / "s1.json").write_text(json.dumps({"model": "claude-sonnet-5"}), encoding="utf-8")
        self.assertEqual(offload.claude_family(), ("sonnet", True))
        self.assertEqual(offload.claude_family("haiku"), ("haiku", True))

    def test_claude_model_assumed_opus(self):
        self.assertEqual(offload.claude_family(), ("opus", False))

    def test_summary_and_daily_savings_block(self):
        import daily_savings
        self.assertIsNone(daily_savings.offload_savings(self.dir / "offload.db.missing"))
        self.srv.default("pa", "chat", completion("y" * 2000))
        o = self.off()
        oid = o.run({"task": TASK, "public_ok": True, "claude_model": "opus"})["offload_id"]
        block = daily_savings.offload_savings(self.dir / "offload.db")
        self.assertEqual(block["saved_inr"], 0)             # nothing counts before Claude's verdict
        o.record_verdict(oid, "accepted")
        block = daily_savings.offload_savings(self.dir / "offload.db")
        self.assertEqual(block["tasks"], 1)
        self.assertEqual(block["answer_tokens"], 500)
        self.assertGreater(block["saved_inr"], 0)
        self.assertEqual(sum(d["tasks"] for d in block["days"].values()), 1)

    def test_status_line(self):
        self.clock.t = time.time()
        self.srv.default("pa", "chat", completion("y" * 2000))
        self.off().run({"task": TASK, "public_ok": True})
        line = offload.status_line(self.cfg, self.lookup)
        self.assertIn("Free offload: on, 3 providers with a key", line)
        self.assertIn("Today 1 tasks", line)


# --------------------------------------------------------------------------- the hook note

class TestHint(Base):
    MSG = "Please convert the attached list of 40 cities into a JSON array and write a regex for the postcodes."

    def test_note_when_on_with_key(self):
        note = offload.hint(self.MSG, self.cfg, self.lookup, no_sensitive)
        self.assertEqual(note, offload.NOTE)
        self.assertLess(len(note), 600)

    def test_no_note_when_off_or_no_key_or_sensitive_or_plain(self):
        off_cfg = make_cfg(self.srv.base, enabled=False)
        self.assertIsNone(offload.hint(self.MSG, off_cfg, self.lookup, no_sensitive))
        self.assertIsNone(offload.hint(self.MSG, self.cfg, lambda n: None, no_sensitive))
        self.assertIsNone(offload.hint(self.MSG, self.cfg, self.lookup, lambda t: ["email"]))
        self.assertIsNone(offload.hint("Why does the server crash when I click the Pause button twice in a row?",
                                       self.cfg, self.lookup, no_sensitive))
        self.assertIsNone(offload.hint("json", self.cfg, self.lookup, no_sensitive))
        hint_off = make_cfg(self.srv.base, hint=False)
        self.assertIsNone(offload.hint(self.MSG, hint_off, self.lookup, no_sensitive))

    def test_paused_means_off(self):
        with mock.patch.object(offload, "_paused", return_value=True):
            self.assertIsNone(offload.hint(self.MSG, self.cfg, self.lookup, no_sensitive))

    def test_handoff_hook_appends_note(self):
        import handoff_hook
        event = {"prompt": self.MSG, "session_id": "s"}
        with mock.patch.object(offload, "hint", return_value=offload.NOTE):
            self.assertEqual(handoff_hook.offload_note(event), offload.NOTE)
            self.assertIsNone(handoff_hook.offload_note({"prompt": "/compact"}))
        self.assertIsNone(handoff_hook.offload_note(event))       # the real config is off

    def test_handoff_hook_main_prints_note_alone(self):
        import handoff_hook
        event = {"prompt": self.MSG, "session_id": "s"}
        out = io.StringIO()
        with mock.patch.object(handoff_hook, "decide", return_value=(None, None)), \
                mock.patch.object(handoff_hook, "_offload_may_be_on", return_value=True), \
                mock.patch.object(offload, "hint", return_value=offload.NOTE), \
                mock.patch.object(sys, "stdin", mock.Mock(buffer=io.BytesIO(json.dumps(event).encode()))), \
                mock.patch("sys.stdout", out):
            handoff_hook.main()
        self.assertIn("[Relay offload]", json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"])


# --------------------------------------------------------------------------- nothing changes until switched on

class TestNoChangeWhenOff(Base):
    def setUp(self):
        super().setUp()
        import mcp_server
        self.ms = mcp_server

    def rpc(self, method, params=None):
        return self.ms.handle_message({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                                      lambda: None)

    def test_shipped_config_is_off(self):
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertIs(cfg["offload"]["enabled"], False)
        self.assertFalse(offload.enabled(cfg))
        self.assertFalse(offload.active(cfg, self.lookup))     # off even with every key present

    def test_switched_on_without_keys_is_inactive(self):
        offload.set_switch(True)
        self.assertTrue(offload.enabled())
        self.assertFalse(offload.active(key_lookup=lambda n: None))
        offload.set_switch(False)
        self.assertFalse(offload.enabled(self.cfg))              # the switch file wins over config

    def test_mcp_unchanged_when_off(self):
        before = list(self.dir.iterdir())
        tools = self.rpc("tools/list")["result"]["tools"]
        self.assertIs(tools, self.ms.TOOLS)
        self.assertNotIn("offload", [t["name"] for t in tools])
        rc = next(t for t in tools if t["name"] == "record_comparison")
        self.assertNotIn("offload_id", rc["inputSchema"]["properties"])
        self.assertEqual(self.rpc("initialize", {"protocolVersion": "2025-06-18"})["result"]["instructions"],
                         self.ms.INSTRUCTIONS)
        err = self.rpc("tools/call", {"name": "offload", "arguments": {"task": TASK, "public_ok": True}})
        self.assertIn("Unknown tool", err["error"]["message"])
        self.assertEqual(list(self.dir.iterdir()), before)        # nothing written
        self.assertIsNone(offload.status_line())

    def test_relay_status_unchanged_when_off(self):
        class R:
            def status(self):
                return {"local": {}, "cloud": [], "cloud_ready": 0}
        text = self.ms.tool_relay_status({}, R)["content"][0]["text"]
        self.assertNotIn("offload", text.lower())

    def test_cli_status_unchanged_when_off(self):
        """`relay status` prints exactly status_text(st) while offload is off: no extra line."""
        st = {"local": {}, "cloud": [], "cloud_ready": 0}
        fake = mock.Mock(status=mock.Mock(return_value=st))
        out = io.StringIO()
        with mock.patch.object(relay_core, "Relay", return_value=fake), mock.patch("sys.stdout", out):
            self.assertEqual(relay_core._cli(["status"]), 0)
        self.assertEqual(out.getvalue(), relay_core.status_text(st) + "\n")
        out = io.StringIO()
        with mock.patch.object(relay_core, "Relay", return_value=fake), mock.patch("sys.stdout", out):
            relay_core._cli(["status", "--json"])
        self.assertEqual(json.loads(out.getvalue()), st)

    def test_handoff_hook_output_unchanged_when_off(self):
        """With offload off the handoff hook prints its own note only, and nothing when it has none."""
        import handoff_hook
        event = {"prompt": TestHint.MSG, "session_id": "s"}

        def run(decided):
            out = io.StringIO()
            with mock.patch.object(handoff_hook, "decide", return_value=decided), \
                    mock.patch.object(handoff_hook, "habits_note", return_value=None), \
                    mock.patch.object(sys, "stdin", mock.Mock(buffer=io.BytesIO(json.dumps(event).encode()))), \
                    mock.patch("sys.stdout", out):
                handoff_hook.main()
            return out.getvalue()

        self.assertEqual(run((None, None)), "")
        printed = json.loads(run(("Hand this to one Sonnet helper.", None)))
        self.assertEqual(printed["hookSpecificOutput"]["additionalContext"], "Hand this to one Sonnet helper.")

    def test_other_hooks_never_load_offload(self):
        """route_hook and turn_done_hook do not import offload at all, so their output cannot change.
        agent_model_hook (13 Dec 2026, offload push) loads it only when offload.push is true and offload is switched
        on: with the shipped config (offload off) and no switch file it never does."""
        for name in ("route_hook.py", "turn_done_hook.py"):
            self.assertNotIn("offload", (ROOT / "hooks" / name).read_text(encoding="utf-8"), name)
        import agent_model_hook
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        ev = {"tool_name": "Agent", "session_id": "s", "transcript_path": "",
              "tool_input": {"subagent_type": "general-purpose", "description": "d",
                             "prompt": "Summarize this text:\n\n" + "The build compiles, then the tests run. " * 6}}
        with mock.patch.object(agent_model_hook, "_offload_mod", side_effect=AssertionError("offload loaded")):
            out, rec = agent_model_hook.decide(ev, cfg)
        self.assertNotEqual((rec or {}).get("reason"), "offload_push")

    def test_daily_savings_shape_unchanged_when_off(self):
        """data/daily_savings.json (read by the site page) gets no `offload` key while offload is off, even when
        an old offload.db with done tasks exists; the block appears only while it is on."""
        import daily_savings
        self.srv.default("pa", "chat", completion("y" * 2000))
        self.off().run({"task": TASK, "public_ok": True, "claude_model": "opus"})          # a done row in data/offload.db
        root = self.dir / "projects"
        root.mkdir()
        out = self.dir / "daily_savings.json"

        def keys():
            daily_savings.run(root=str(root), db=str(self.dir / "usage.db"), out=str(out), window_now_k=300)
            return set(json.loads(out.read_text(encoding="utf-8")))

        self.assertEqual(keys(), {"generated_at", "base", "window_now_k", "total", "days"})
        offload.set_switch(True)
        self.assertIn("offload", keys())
        offload.set_switch(False)
        self.assertNotIn("offload", keys())

    def test_mcp_when_on(self):
        real = offload.Offloader
        make = lambda: real(self.cfg, usage=self.usage, key_lookup=self.lookup,  # noqa: E731
                            sensitive_check=no_sensitive, store=self.store)
        with mock.patch.object(offload, "active", return_value=True), \
                mock.patch.object(offload, "Offloader", make):
            tools = self.rpc("tools/list")["result"]["tools"]
            names = [t["name"] for t in tools]
            self.assertIn("offload", names)
            rc = next(t for t in tools if t["name"] == "record_comparison")
            self.assertIn("offload_id", rc["inputSchema"]["properties"])
            self.assertIn("accepted", rc["inputSchema"]["properties"]["verdict"]["enum"])
            self.assertNotIn("offload_id", next(t for t in self.ms.TOOLS if t["name"] == "record_comparison")
                             ["inputSchema"]["properties"])          # the shared list is not changed
            self.assertIn("Free offload is ON", self.rpc("initialize", {})["result"]["instructions"])
            self.srv.default("pa", "chat", completion("done"))
            r = self.rpc("tools/call", {"name": "offload", "arguments": {"task": TASK, "public_ok": True}})["result"]
            self.assertFalse(r.get("isError"))
            text = r["content"][0]["text"]
            oid = int(text.split("#")[1].split("]")[0])
            r = self.rpc("tools/call", {"name": "record_comparison",
                                        "arguments": {"offload_id": oid, "verdict": "accepted"}})["result"]
            self.assertIn("recorded \"accepted\"", r["content"][0]["text"])

    def test_cli_on_off_and_keys(self):
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            self.assertEqual(relay_core._cli(["offload", "on"]), 0)
            self.assertEqual(relay_core._cli(["keys"]), 0)
        text = out.getvalue()
        self.assertIn("Free offload switched on", text)
        self.assertIn("GROQ_API_KEY: missing", text)
        self.assertNotIn("SECRET", text)
        self.assertTrue(offload.enabled())
        with mock.patch("sys.stdout", io.StringIO()):
            relay_core._cli(["offload", "off"])
        self.assertFalse(offload.enabled())

    def test_live_test_masks_and_skips(self):
        self.srv.on("pa", "chat", completion("ready"))
        self.srv.on("pb", "chat", http_error(401, {"error": {"message": "bad sk-b-SECRET-456"}}))
        del self.keys["KEY_C"]
        lines = offload.live_test(self.cfg, key_lookup=self.lookup, usage=self.usage)
        self.assertIn("ok", lines[0])
        self.assertIn("FAILED", lines[1])
        self.assertNotIn("SECRET", "\n".join(lines))
        self.assertIn("no key", lines[2])

    def test_pack_carries_offload_switched_off(self):
        sys.path.insert(0, str(ROOT.parent / "relay-pack"))
        try:
            import build_pack
        except Exception as e:  # pragma: no cover
            self.skipTest(f"build_pack not importable: {e}")
        src = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        src["offload"]["enabled"] = True
        import datetime
        cfg, _ = build_pack.make_config(src, datetime.date.today(), public=True)
        self.assertIs(cfg["offload"]["enabled"], False)
        # every pack (friend and public) carries privacy "strict" (rule 218), reach "narrow" and no file_roots, whatever the owner's own copy says
        src["offload"]["privacy"] = "open"            # his own settings; a pack never carries them
        src["offload"]["reach"] = "wide"
        src.setdefault("router_v5", {})["opus_floor"] = "medium"   # his own trial setting
        for public in (True, False):
            packed, _ = build_pack.make_config(json.loads(json.dumps(src)), datetime.date.today(), public=public)
            self.assertEqual(packed["offload"]["privacy"], "strict", public)
            self.assertEqual(offload.settings(packed)["privacy"], "strict", public)
            self.assertEqual(packed["offload"]["reach"], "narrow", public)
            self.assertEqual(offload.settings(packed)["reach"], "narrow", public)
            self.assertEqual(packed["router_v5"]["opus_floor"], "high", public)   # his "medium" is his own trial
            # code_piece (5 Dec 2026): off in every pack; offload.code_piece_on also needs the owner's own folder
            self.assertIsNot(packed["offload"].get("code_piece"), True, public)
            with mock.patch("offload_plan.owners_copy", return_value=False):
                self.assertFalse(offload.code_piece_on(offload.settings(packed)), public)
        self.assertIn("offload.py", build_pack.RELAY_MODULES)
        # The pack refuses he / his / him in strings: offload.py must pass that scan as it is.
        self.assertIn("offload_gate.py", build_pack.RELAY_MODULES)
        for name in ("offload.py", "offload_gate.py"):
            text = (ROOT / name).read_text(encoding="utf-8")
            build_pack.check_py_strings(text, name)
            self.assertEqual(build_pack.scan_text(text, name), [])


if __name__ == "__main__":
    unittest.main()
