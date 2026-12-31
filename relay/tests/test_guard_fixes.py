"""Fixes from the release guard (2 Dec 2026).

1. A config.local.json that cannot be read: the hooks and budget.py use config.json alone, never an empty config.
2. handoff_hook does not import offload.py while offload was never switched on.
3. route_hook: a prompt with a long run of spaces no longer takes many seconds (RATING_RE, MODE_RE).
4. The Mac scripts stop with an error when --target, --source or --pin has no value (they looped forever).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "hooks"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
import config_file  # noqa: E402
import handoff_hook  # noqa: E402
import route_hook  # noqa: E402

MAC = ROOT.parent / "relay-pack" / "mac"


class BrokenLocalFile(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "config.json").write_text(json.dumps({"helpers": {"handoff": True}, "port": 1}), "utf-8")

    def test_broken_local_file_gives_config_json_alone(self):
        (self.dir / "config.local.json").write_text("{not json", "utf-8")
        self.assertEqual(config_file.load(self.dir, strict=False),
                         {"helpers": {"handoff": True}, "port": 1, "smart_router": {"plan": True}})    # no key is spent
        with self.assertRaises(ValueError):
            config_file.load(self.dir)

    def test_local_file_that_is_not_an_object(self):
        (self.dir / "config.local.json").write_text("[1, 2]", "utf-8")
        self.assertEqual(config_file.load(self.dir, strict=False)["port"], 1)

    def test_good_local_file_still_merges(self):
        (self.dir / "config.local.json").write_text(json.dumps({"helpers": {"bar": 2}}), "utf-8")
        self.assertEqual(config_file.load(self.dir, strict=False)["helpers"], {"handoff": True, "bar": 2})

    def test_route_hook_config_is_not_empty(self):
        (self.dir / "config.local.json").write_text("{bad", "utf-8")
        with mock.patch.object(route_hook, "RELAY_DIR", self.dir):
            self.assertEqual(route_hook._config().get("port"), 1)


class OffloadNotImported(unittest.TestCase):
    def test_off_means_no_import(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        saved = sys.modules.pop("offload", None)
        self.addCleanup(lambda: saved is not None and sys.modules.__setitem__("offload", saved))
        with mock.patch.dict(os.environ, {"RELAY_DATA_DIR": d}):
            got = handoff_hook.offload_note({"prompt": "Sort this list of numbers: 5 3 9 1"}, {"offload": {"enabled": False}})
        self.assertIsNone(got)
        self.assertNotIn("offload", sys.modules)

    def test_switch_file_or_setting_counts_as_maybe_on(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        with mock.patch.dict(os.environ, {"RELAY_DATA_DIR": str(d)}):
            self.assertFalse(handoff_hook._offload_may_be_on({}))
            self.assertTrue(handoff_hook._offload_may_be_on({"offload": {"enabled": True}}))
            (d / "offload.json").write_text("{}", "utf-8")
            self.assertTrue(handoff_hook._offload_may_be_on({}))


OLD_RATING = re.compile(
    r"^\s*(?:rate|rating|feedback)?\s*[:=]?\s*(" + "|".join(sorted(map(re.escape, route_hook.RATING_WORDS), key=len, reverse=True))
    + r")\s*[.!]*\s*$", re.I)


class LongSpaces(unittest.TestCase):
    def test_rating_pattern_matches_the_old_one(self):
        cases = ["good", " rate: good ", "rating=bad!!", "feedback 5.", "rate:", "free better .", "rate good!? ",
                 "ratinggood", "Rate : Same ! ", "4", "good bad", ":good", "= 3 .!. "]
        for c in cases:
            a, b = OLD_RATING.match(c), route_hook.RATING_RE.match(c)
            self.assertEqual(bool(a), bool(b), c)
            if a:
                self.assertEqual(a.group(1), b.group(1), c)

    def test_long_space_runs_are_quick(self):
        for p in ("rate" + " " * 20000 + "x", "mode" + " " * 20000 + "x", " " * 20000):
            t = time.monotonic()
            route_hook.RATING_RE.match(p)
            route_hook.parse_mode(p)
            self.assertLess(time.monotonic() - t, 1.0)


@unittest.skipUnless(os.name != "nt" and shutil.which("bash") and MAC.is_dir(),
                     "needs bash on macOS or Linux and relay-pack/mac (the scripts are for the Mac)")
class MacMissingValue(unittest.TestCase):
    def test_flag_without_value_stops(self):
        for script in ("install.sh", "check.sh", "uninstall.sh"):
            text = (MAC / script).read_text("utf-8")
            for flag in ("--target", "--source", "--pin"):
                if f"{flag})" not in text:
                    continue
                r = subprocess.run(["bash", str(MAC / script), flag], capture_output=True, text=True, timeout=10,
                                   stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 2, f"{script} {flag}: {r.stderr}")
                self.assertIn("needs a value", r.stderr)


if __name__ == "__main__":
    unittest.main()
