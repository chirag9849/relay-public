"""Tests for relay/keep_settings.py. Temp folders only. Run from the relay folder:
    python -m unittest tests.test_keep_settings -v
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import keep_settings as ks  # noqa: E402

DAY = 86400
FULL = {"autoCompactWindow": 300000, "theme": "dark", "hooks": {"Stop": [1]},
        "env": {"CLAUDE_CODE_SUBAGENT_MODEL": "sonnet", "MCP_TOOL_TIMEOUT": "600000", "MINE": "1"}}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"
        self.data.mkdir()
        self.f = Path(tmp.name) / "claude" / "settings.json"
        self.f.parent.mkdir()

    def put(self, d):
        self.f.write_text(d if isinstance(d, str) else json.dumps(d), encoding="utf-8")

    def got(self):
        return json.loads(self.f.read_text(encoding="utf-8"))

    def go(self, day=0, config=None):
        return ks.apply(self.data, config=config, path=self.f, now=1000 * DAY + day * DAY)


class KeepSettings(Base):
    def test_nothing_to_do_writes_nothing(self):
        self.put(FULL)
        before = self.f.read_bytes()
        self.assertEqual(self.go(), [])
        self.assertEqual(self.go(1), [])
        self.assertEqual(self.f.read_bytes(), before)

    def test_dropped_values_come_back_and_the_rest_stays(self):
        self.put(FULL)
        self.go()
        self.put({"theme": "light", "modelSettings": {"claude-new": {"effortLevel": "low"}}, "env": {"MINE": "2"}})
        self.assertEqual(self.go(30), ["autoCompactWindow", "CLAUDE_CODE_SUBAGENT_MODEL", "MCP_TOOL_TIMEOUT"])
        self.assertEqual(self.got(), {
            "theme": "light", "modelSettings": {"claude-new": {"effortLevel": "low"}}, "autoCompactWindow": 300000,
            "env": {"MINE": "2", "CLAUDE_CODE_SUBAGENT_MODEL": "sonnet", "MCP_TOOL_TIMEOUT": "600000"}})

    def test_his_own_new_value_is_kept_and_remembered(self):
        self.put(FULL)
        self.go()
        self.put({**FULL, "autoCompactWindow": 500000})
        self.assertEqual(self.go(1), [])
        self.assertEqual(self.got()["autoCompactWindow"], 500000)
        self.put({"env": FULL["env"]})
        self.assertEqual(self.go(2), ["autoCompactWindow"])
        self.assertEqual(self.got()["autoCompactWindow"], 500000)

    def test_taken_out_twice_is_his_choice(self):
        self.put(FULL)
        self.go()
        less = {k: v for k, v in FULL.items() if k != "autoCompactWindow"}
        self.put(less)
        self.assertEqual(self.go(1), ["autoCompactWindow"])
        self.put(less)
        self.assertEqual(self.go(2), [])
        self.assertEqual(self.go(40), [])
        self.assertEqual(self.got(), less)

    def test_never_set_is_never_added(self):
        self.put({"theme": "dark"})
        self.assertEqual(self.go(), [])
        self.assertEqual(self.got(), {"theme": "dark"})

    def test_file_gone(self):
        self.put(FULL)
        self.go()
        self.f.unlink()
        self.assertEqual(len(self.go(1)), 3)
        self.assertEqual(self.got()["autoCompactWindow"], 300000)

    def test_unreadable_or_odd_file_is_left_alone(self):
        self.put(FULL)
        self.go()
        for odd in ("{not json", "[]", '{"env": "text"}'):
            self.put(odd)
            self.assertEqual(self.go(1), [], odd)
            self.assertEqual(self.f.read_text(encoding="utf-8"), odd)

    def test_off_switch_and_no_claude_code(self):
        self.put(FULL)
        self.go()
        self.put({})
        self.assertEqual(self.go(1, {"keep_settings": False}), [])
        self.assertEqual(self.got(), {})
        self.assertEqual(ks.apply(self.data, path=self.f.parent / "none" / "settings.json"), [])


class Effort(Base):
    HIGH = {"claude_keep": {"effort": "high"}}

    def setUp(self):
        super().setUp()
        self.models = ks._models()

    def levels(self):
        per = self.got().get("modelSettings", {})
        return [per.get(m, {}).get("effortLevel") for m in self.models]

    def test_off_without_the_config_key_or_with_a_wrong_word(self):
        self.put(FULL)
        self.go()
        self.go(1, {"claude_keep": {"effort": "maximum"}})
        self.assertEqual(self.got(), FULL)

    def test_both_models_get_it_and_other_values_stay(self):
        self.put({**FULL, "modelSettings": {self.models[0]: {"autoCompactWindow": 5}, "old": {"effortLevel": "low"}}})
        self.go(0, self.HIGH)
        self.assertEqual(self.levels(), ["high", "high"])
        d = self.got()
        self.assertEqual(d["modelSettings"][self.models[0]]["autoCompactWindow"], 5)
        self.assertEqual(d["modelSettings"]["old"], {"effortLevel": "low"})
        self.assertEqual({k: v for k, v in d.items() if k != "modelSettings"}, FULL)

    def test_his_later_pick_is_kept_and_comes_back_after_an_update(self):
        self.put(FULL)
        self.go(0, self.HIGH)
        d = self.got()
        d["modelSettings"][self.models[0]]["effortLevel"] = "medium"
        self.put(d)
        self.go(1, self.HIGH)
        self.assertEqual(self.levels(), ["medium", "high"])
        self.put(FULL)                                     # an update dropped both
        self.go(30, self.HIGH)
        self.assertEqual(self.levels(), ["medium", "high"])

    def test_a_new_model_gets_it_and_a_new_level_goes_to_all(self):
        self.put(FULL)
        self.go(0, self.HIGH)
        self.models = ["claude-next", self.models[1]]
        old, ks._models = ks._models, lambda: self.models
        self.addCleanup(setattr, ks, "_models", old)
        self.go(1, self.HIGH)
        self.assertEqual(self.levels(), ["high", "high"])
        self.go(2, {"claude_keep": {"effort": "medium"}})
        self.assertEqual(self.levels(), ["medium", "medium"])


class Always(Base):
    CFG = {"claude_keep": {"window": 300000, "effort": "high"}}

    def test_a_pc_that_never_had_a_window_gets_it(self):
        self.put({"theme": "dark"})
        self.go(0, self.CFG)
        self.assertEqual(self.got()["autoCompactWindow"], 300000)

    def test_comes_back_every_time_and_his_own_size_wins(self):
        self.put(FULL)
        self.go(0, self.CFG)
        for day in (1, 2, 3):                              # three updates in a row, each dropping everything
            self.put({})
            self.go(day, self.CFG)
            d = self.got()
            self.assertEqual(d["autoCompactWindow"], FULL["autoCompactWindow"])
            self.assertEqual(d["env"], {k: v for k, v in FULL["env"].items() if k != "MINE"})
        self.put({**self.got(), "autoCompactWindow": 500000})
        self.go(4, self.CFG)
        self.put({})
        self.go(5, self.CFG)
        self.assertEqual(self.got()["autoCompactWindow"], 500000)

    def test_a_silly_size_is_not_used(self):
        for bad in (300, True, "300000", None):
            self.put({"theme": "dark"})
            self.go(0, {"claude_keep": {"window": bad}})
            self.assertEqual(self.got(), {"theme": "dark"})

    def test_cloud_note_until_the_size_is_saved(self):
        opus, sonnet = ks._models()
        self.put({"modelSettings": {opus: {"autoCompactWindow": 300000}}})
        note = lambda day, cfg=self.CFG: ks.cloud_note(self.data, config=cfg, path=self.f, now=1000 * DAY + day * DAY)
        self.assertIsNone(note(0, {}))                     # a copy without the entry never shows it
        first = note(0)
        self.assertIn("/autocompact 300k", first)
        self.assertIn(sonnet, first)
        self.assertNotIn(opus, first)
        self.assertIsNone(note(1))
        self.assertIsNotNone(note(8))
        self.put({"modelSettings": {m: {"autoCompactWindow": 300000} for m in (opus, sonnet)}})
        self.assertIsNone(note(30))


if __name__ == "__main__":
    unittest.main()
