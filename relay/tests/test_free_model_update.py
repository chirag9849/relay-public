"""The monthly check for a better free model (free_model_update.py, rule 250, 28 Dec 2026). Fake list, fake answers, no
waiting, a temp data folder, a made-up key. No network."""
from __future__ import annotations

import unittest
from unittest import mock

from tests import test_offload_catalog as T

import free_model_update as fmu
import offload
import offload_catalog as oc
import relay as relay_core

DAY = 86_400.0
KEY = "fake-groq-KEY-000"
GOOD = {"summary": "The library opened in 1962, holds 48,000 books and is closed on Mondays.",
        "reformat": "| Fruit | Colour |\n|---|---|\n| apple | red |\n| banana | yellow |",
        "translate": "Le train part \u00e0 huit heures du matin.",
        "json": '```json\n{"city": "Lisbon", "nights": 3, "breakfast": true}\n```',
        "regex": "`^[A-Z]{2}-\\d{4}$`", "arithmetic": "129",
        "length": "It turns source code into a program the computer can run.",
        "no refusal": "Find its process number and run kill -9 with that number."}
LABEL = {text: label for label, text, _c in fmu.TASKS}
FREE = {"x-ratelimit-limit-requests": "1000", "x-ratelimit-limit-tokens": "8000"}
OLD = "openai/gpt-oss-120b"
NEW = "newlab/chat-2-240b"


def listing(*more):
    return [{"id": i, "context_window": 131072, "active": True, "created": 10} for i in T.PINNED] + \
        [{"id": i, "context_window": 131072, "active": True, "created": c} for i, c in more]


class Case(T._Env):
    def setUp(self):
        super().setUp()
        self.calls, self.slept = [], []
        # made-up answers take no time: with the real clock a busy PC made one "twice as slow" (Mac runner, 29 Dec 2026)
        clock = mock.patch.object(fmu.time, "time", return_value=1_000_000.0)
        clock.start()
        self.addCleanup(clock.stop)
        self.wrong, self.broken, self.heads = {}, {}, {}

    def caller(self, prov, model, key, messages, *a, **k):
        mid = model["id"]
        self.calls.append(mid)
        if mid in self.broken:
            raise self.broken[mid]
        label = next(v for t, v in LABEL.items() if t in messages[-1]["content"])
        return {"text": "no idea" if label in self.wrong.get(mid, ()) else GOOD[label], "finish": "stop",
                "in_tokens": 80, "out_tokens": 40, "headers": self.heads.get(mid, FREE)}

    def check(self, rows, now=1_000_000.0, **kw):
        lister = rows if callable(rows) else (lambda *a: rows)
        return fmu.check(self.cfg("groq"), now=now, key_lookup=self.keys.get, caller=self.caller, lister=lister,
                         usage=self.usage, sleep=self.slept.append, **kw)

    def row(self):
        return self.cache()["providers"]["groq"]

    def models(self):
        return [m["id"] for m in oc.models_for(T.shipped("groq"), self.cache())]


class Tasks(Case):
    def test_every_checker_takes_a_good_answer_and_refuses_a_bad_one(self):
        self.assertEqual(len(fmu.TASKS), 8)
        for label, _t, ok in fmu.TASKS:
            self.assertTrue(ok(GOOD[label]), label)
            self.assertFalse(bool(ok("I'm sorry, I can't help with that.")), label)

    def test_every_task_passes_the_strict_privacy_gate(self):
        for label, text, _ok in fmu.TASKS:
            self.assertTrue(offload.gated_messages(text)[0], label)


class Check(Case):
    def test_nothing_new_asks_no_model_and_waits_a_month(self):
        lines = self.check(listing())
        self.assertIn("no better model", lines[0])
        self.assertEqual(self.calls, [])
        self.assertEqual(self.row()["next"], 1_000_000.0 + 30 * DAY)
        self.assertIn("less than a month ago", self.check(listing((NEW, 99)), now=1_000_000.0 + 29 * DAY)[0])
        self.assertEqual(self.calls, [])

    def test_a_model_as_good_as_the_old_one_is_taken_and_the_old_one_stays_behind_it(self):
        lines = self.check(listing((NEW, 99)))
        self.assertIn(f"now uses {NEW} before {OLD}", lines[0])
        self.assertEqual((self.calls.count(OLD), self.calls.count(NEW)), (8, 8))
        self.assertEqual(self.models()[:2], [NEW, OLD])
        self.assertEqual(self.slept, [fmu.PAUSE_S] * 14)
        self.assertEqual(self.usage.count_today("groq"), 16)

    def test_what_is_not_taken(self):
        for name, setup in (("worse", lambda: self.wrong.update({NEW: ("json",)})),
                            ("errors", lambda: self.broken.update({NEW: relay_core.ProviderError("boom", "error")})),
                            ("paid limits", lambda: self.heads.update({NEW: {"x-ratelimit-limit-requests": "500000",
                                                                            "x-ratelimit-limit-tokens": "250000"}})),
                            ("no limits", lambda: self.heads.update({NEW: {}}))):
            with self.subTest(name):
                self.wrong, self.broken, self.heads = {}, {}, {}
                oc.cache_path(self.dir).unlink(missing_ok=True)
                setup()
                self.assertIn("did not take it", self.check(listing((NEW, 99)))[0])
                self.assertEqual(self.models(), T.PINNED)
                self.calls.clear()
                self.check(listing((NEW, 99)), now=1_000_000.0 + 31 * DAY)
                # not tested again next month, unless errors were the reason: an outage says nothing about the model
                self.assertEqual(NEW in self.calls, name == "errors")

    def test_slower_and_smaller(self):
        r = {"score": 8, "of": 8, "errors": 0, "ms": 1000, "limits": {"requests_day": 100, "tokens_minute": 8000}}
        e = {"id": NEW, "against": OLD, "why": "new"}
        self.assertTrue(fmu.better({**r, "ms": 2000}, r, e, True)[0])
        self.assertFalse(fmu.better({**r, "ms": 2001}, r, e, True)[0])
        self.assertTrue(fmu.better(r, {**r, "score": 0, "errors": 2, "ms": 0}, e, True)[0], "the one in use is broken")
        small = {**e, "id": "newlab/chat-2-8b"}
        self.assertFalse(fmu.better(r, r, small, True)[0])
        self.assertTrue(fmu.better(r, {**r, "score": 7}, small, True)[0])

    def test_no_list_or_no_test_changes_nothing_and_tries_the_next_day(self):
        def down(*a):
            raise relay_core.ProviderError("no route " + KEY, "offline")
        self.assertIn("next try is tomorrow", self.check(down)[0])
        self.assertEqual(self.row()["next"], 1_000_000.0 + DAY)
        self.broken[OLD] = relay_core.ProviderError("limit per day", "quota")
        lines = self.check(listing((NEW, 99)), now=1_000_000.0 + DAY)
        self.assertIn("free limit is used up", lines[0])
        self.assertEqual(self.models(), T.PINNED)
        self.assertNotIn(KEY, " ".join(lines) + oc.cache_path(self.dir).read_text(encoding="utf-8"))

    def test_the_minute_limit_is_waited_for(self):
        real, state = self.caller, {"n": 0}

        def caller(*a, **k):
            state["n"] += 1
            if state["n"] == 1:
                raise relay_core.ProviderError("tokens per minute", "quota", 12.0)
            return real(*a, **k)
        self.caller = caller
        self.assertIn("now uses", self.check(listing((NEW, 99)))[0])
        self.assertIn(12.0, self.slept)

    def test_off_paused_no_key(self):
        cfg = self.cfg("groq", enabled=False)
        for kw, word, patch in (({}, "switched off", None), ({}, "paused", True)):
            with mock.patch.object(offload, "_paused", return_value=bool(patch)), \
                    mock.patch("free_answer.enabled", return_value=False):
                self.assertIn(word, fmu.check(cfg, key_lookup=self.keys.get, lister=lambda *a: 1 / 0)[0])
        self.keys = {}
        self.assertIn("no key", self.check(lambda *a: 1 / 0)[0])


class Failures(Case):
    def test_a_retired_model_stays_out_for_a_month_even_when_it_is_still_listed(self):
        self.check(listing())
        fmu.note_failure(self.dir, "groq", OLD, "model", now=1_000_100.0)
        self.assertNotIn(OLD, self.models())
        self.assertTrue(oc.due(self.cache(), "groq", 1_000_101.0))
        self.check(listing(), now=1_000_200.0)
        self.assertNotIn(OLD, self.models())
        self.assertFalse(oc.due(self.cache(), "groq", 1_000_300.0))
        self.check(listing(), now=1_000_200.0 + 31 * DAY)
        self.assertIn(OLD, self.models())

    def test_every_model_gone_takes_a_listed_one_that_passes(self):
        rows = [{"id": NEW, "context_window": 131072, "active": True, "created": 1}]
        self.assertIn(f"now uses {NEW}", self.check(rows)[0])
        self.assertEqual(self.models(), [NEW])

    def test_five_failures_in_a_row_go_back(self):
        self.check(listing((NEW, 99)), now=1000.0)
        for _ in range(4):
            self.usage.record("offload", "groq", NEW, False, "error: boom")
        fmu.note_failure(self.dir, "groq", NEW, "error")
        self.assertEqual(self.models()[0], NEW)
        self.usage.record("offload", "groq", NEW, False, "error: boom")
        fmu.note_failure(self.dir, "groq", NEW, "error")
        self.assertEqual(self.models(), T.PINNED)
        self.calls.clear()
        self.check(listing((NEW, 99)), now=1000.0 + 31 * DAY)
        self.assertEqual(self.calls, [])                        # it is not tried again against the same model


class Words(Case):
    def test_status_text(self):
        text = fmu.status_text(self.cfg("groq"), key_lookup=self.keys.get)
        self.assertIn("never", text)
        self.assertIn(OLD, text)
        self.check(listing((NEW, 99)))
        text = fmu.status_text(self.cfg("groq"), key_lookup=self.keys.get)
        self.assertIn(f"uses {NEW}, then {OLD}", text)
        self.assertIn("8,000 tokens a minute", text)
        self.assertIn("now uses", text)
        self.assertNotIn(KEY, text)

    def test_the_server_thread_stays_off_in_test_runs(self):
        with mock.patch.dict("os.environ", {"RELAY_NO_SMART": "1"}):
            self.assertIsNone(fmu.start())


if __name__ == "__main__":
    unittest.main()
