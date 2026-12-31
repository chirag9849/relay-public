"""picker_stats.py: only rows a picker really answered are counted for it. Fakes only."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import picker
import picker_stats


class Answered(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def routes(self, rows):
        (self.dir / "v5_routes.jsonl").write_text("".join(json.dumps({"first": True, "rec": "sonnet", **r}) + "\n" for r in rows), encoding="utf-8")

    def test_ten_and_seventeen_count_only_rows_they_answered_and_ten_only_from_4_20(self):
        self.routes([
            {"task": 1, "picker": "7p"},
            {"task": 2, "picker": "10p", "read": {"picker": "10p", "m": picker.METHOD}},
            {"task": 3, "picker": "10p", "read": {"picker": "10p"}},          # before 4.20: another rule
            {"task": 4, "picker": "10p"},                                     # nobody answered
            {"task": 5, "picker": "17p", "read": {"picker": "17p", "m": picker.METHOD}},
            {"task": 6, "picker": "17p", "read": {"picker": "10p", "m": picker.METHOD}},   # read from another picker
            {"task": 7, "picker": "17p"}])
        got = picker_stats.counts(self.dir)
        self.assertEqual({k: v["n"] for k, v in got.items()}, {"7p": 1, "10p": 1, "17p": 1})


if __name__ == "__main__":
    unittest.main()
