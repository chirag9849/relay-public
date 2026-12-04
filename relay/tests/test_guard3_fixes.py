"""Fixes from the third release guard (3 Dec 2026).

1. A config.local.json section that is not an object (null, a list) never replaces one of config.json's sections in
   the hooks' reading (strict=False); the server's strict reading is unchanged.
2. `relay doctor` on Windows keeps its old wording for a missing cloud key.
3. Money (changed 4 Dec 2026, offload is free only): a paid provider or a priced model is never called, whatever
   its usage report, and nothing reaches the shared monthly cap.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import config_file  # noqa: E402


class NonObjectSection(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "config.json").write_text(json.dumps(
            {"router": {"claude_chats_cloud": False}, "helpers": {"handoff": True}, "port": 1}), "utf-8")

    def test_hooks_keep_the_object_section(self):
        (self.dir / "config.local.json").write_text(json.dumps({"router": None, "helpers": [1], "port": 2,
                                                                "extra": {"a": 1}}), "utf-8")
        cfg = config_file.load(self.dir, strict=False)
        self.assertEqual(cfg["router"], {"claude_chats_cloud": False})
        self.assertEqual(cfg["helpers"], {"handoff": True})
        self.assertEqual(cfg["port"], 2)                    # a plain value is still replaced
        self.assertEqual(cfg["extra"], {"a": 1})            # a new section is still added

    def test_strict_reading_is_as_before(self):
        (self.dir / "config.local.json").write_text(json.dumps({"router": None}), "utf-8")
        self.assertIsNone(config_file.load(self.dir, strict=True)["router"])

    def test_object_section_still_merges_key_by_key(self):
        (self.dir / "config.local.json").write_text(json.dumps({"helpers": {"bar": False}}), "utf-8")
        self.assertEqual(config_file.load(self.dir, strict=False)["helpers"], {"handoff": True, "bar": False})


class DoctorWording(unittest.TestCase):
    def test_windows_wording_unchanged(self):
        import relay
        r = relay.Relay.__new__(relay.Relay)
        r.cfg = {"local": {"base_url": "http://127.0.0.1:1", "models": []},
                 "cloud": [{"name": "groq", "key_env": "GROQ_API_KEY", "signup": "https://x"}]}
        r.key_lookup = lambda name: None
        r.reload = lambda: None
        r.local_status = lambda: {"running": False}
        with mock.patch.object(relay.sys, "platform", "win32"):
            text = "\n".join(r.doctor())
        self.assertIn("CLOUD  groq: no key (set user env var GROQ_API_KEY; get one at https://x)", text)


class PaidMoney(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        p = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": self.dir})
        p.start()
        self.addCleanup(p.stop)
        import offload
        self.o = offload
        ok, why, self.msgs, self.ticket = offload.gated_messages("Sort these numbers: 3 1 2")
        self.assertTrue(ok, why)
        self.cfg = {"api_budget": {"monthly_inr": 300, "inr_per_usd": 88}}
        self.calls = []

    def caller(self, usage):
        def call(prov, model, key, messages, max_tokens, timeout, url):
            self.calls.append(max_tokens)
            return {"text": "1 2 3", "finish": "stop", "headers": {}, **usage}
        return call

    def test_paid_or_priced_is_never_called(self):
        for prov, model in (({"name": "p", "paid": True}, {"id": "m"}),
                            ({"name": "p"}, {"id": "m", "price_in": 1.0, "price_out": 3.0}),
                            ({"name": "p", "flat_monthly_usd": 10}, {"id": "m"})):
            with self.assertRaises(self.o.PaidRefused):
                self.o.send(self.ticket, self.msgs, prov, model, "k", 100, 3,
                            caller=self.caller({"in_tokens": 9_999_999, "out_tokens": 9_999_999}))
        self.assertEqual(self.calls, [])

    def test_free_call_spends_nothing(self):
        import budget
        got = self.o.send(self.ticket, self.msgs, {"name": "p"}, {"id": "m"}, "k", 100, 3,
                          caller=self.caller({"in_tokens": 9_999_999, "out_tokens": 9_999_999}))
        self.assertEqual(got["text"], "1 2 3")
        con = budget._connect()
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM api_spend").fetchone()[0], 0)
        finally:
            con.close()


if __name__ == "__main__":
    unittest.main()
