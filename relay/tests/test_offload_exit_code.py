"""`relay offload status` is a success: it prints the status and exits with code 0 (13 Dec 2026: seen exiting 255 on a PC).

Nothing real is touched: a temp data folder, no key, no network (status only reads local files)."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class OffloadExitCode(unittest.TestCase):
    def test_cli_returns_the_int_zero_for_every_read_only_action(self):
        import relay
        for argv in (["offload", "status"], ["offload"], ["keys"]):
            rc = relay._cli(argv)
            self.assertIs(type(rc), int, argv)
            self.assertEqual(rc, 0, argv)

    def test_the_command_line_exits_zero_and_prints_the_status(self):
        with tempfile.TemporaryDirectory() as d:
            env = {**os.environ, "RELAY_DATA_DIR": d, "RELAY_NO_USER_ENV": "1", "RELAY_NO_KEYCHAIN": "1",
                   "PYTHONDONTWRITEBYTECODE": "1"}
            r = subprocess.run([sys.executable, str(ROOT / "relay.py"), "offload", "status"], env=env,
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Free offload:", r.stdout)


if __name__ == "__main__":
    unittest.main()
