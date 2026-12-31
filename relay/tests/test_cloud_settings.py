"""Tests for relay/cloud_settings.py. Temp folders only. Run from the relay folder:
    python -m unittest tests.test_cloud_settings -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cloud_settings as cs  # noqa: E402

USER = {
    "autoCompactWindow": 300000,
    "env": {"MCP_TOOL_TIMEOUT": "600000", "MY_API_KEY": "x", "AUTH_THING": "y",
            "PLUGIN_DIRS": r"C:\a\b", "OTHER": "/usr/x", "HOME_DIR": "~/x", "FWD": "D:/x"},
    "hooks": {"Stop": []},
}


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.src = self.dir / "user.json"
        self.src.write_text(json.dumps(USER), encoding="utf-8")
        self.repo = self.dir / "repo"
        self.repo.mkdir()
        self.f = self.repo / ".claude" / "settings.json"
        self.out: list[str] = []

    def tearDown(self):
        self.tmp.cleanup()

    def run_cs(self, check=False):
        return cs.run([self.repo], check=check, settings_file=self.src, out=self.out.append)

    def test_filter(self):
        self.assertEqual(cs.cloud_safe(USER), {"autoCompactWindow": 300000, "env": {
            "MCP_TOOL_TIMEOUT": "600000",
        "CLAUDE_CODE_SUBAGENT_MODEL": "sonnet"}})

    def test_creates_file(self):
        self.assertEqual(self.run_cs(), 0)
        d = json.loads(self.f.read_text())
        self.assertEqual(d["autoCompactWindow"], 300000)
        self.assertNotIn("CLAUDE_CODE_AUTO_COMPACT_WINDOW", d["env"])      # it would block /autocompact (rule 242)
        self.assertEqual(set(d["hooks"]), {"UserPromptSubmit", "PreToolUse"})
        for n in cs.KIT_FILES:
            self.assertTrue((self.repo / ".claude" / "relay-cloud" / n).is_file())
        self.assertTrue(any("Commit and push" in o for o in self.out))

    def test_an_older_repo_loses_the_window_variable_only(self):
        self.f.parent.mkdir()
        self.f.write_text(json.dumps({"env": {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "300000", "MINE": "1"}}))
        self.run_cs()
        env = json.loads(self.f.read_text())["env"]
        self.assertNotIn("CLAUDE_CODE_AUTO_COMPACT_WINDOW", env)
        self.assertEqual(env["MINE"], "1")
        d = json.loads(self.f.read_text())
        d["env"]["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = "500000"             # a size of its own stays
        self.f.write_text(json.dumps(d))
        self.run_cs()
        self.assertEqual(json.loads(self.f.read_text())["env"]["CLAUDE_CODE_AUTO_COMPACT_WINDOW"], "500000")

    def test_merge_keeps_other_keys_and_warns(self):
        self.f.parent.mkdir()
        self.f.write_text(json.dumps({"model": "x", "env": {"KEEP": "1"}, "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo"}]}]}}))
        self.run_cs()
        d = json.loads(self.f.read_text())
        self.assertEqual(d["model"], "x")
        self.assertEqual(d["env"]["KEEP"], "1")
        self.assertEqual(d["env"]["MCP_TOOL_TIMEOUT"], "600000")
        self.assertIn("Stop", d["hooks"])
        self.assertTrue(any(o.startswith("warning") for o in self.out))

    def test_noop_when_up_to_date(self):
        self.run_cs()
        before = self.f.stat().st_mtime_ns
        self.out.clear()
        self.assertEqual(self.run_cs(), 0)
        self.assertEqual(self.f.stat().st_mtime_ns, before)
        self.assertFalse(any("Commit" in o for o in self.out))

    def test_check_exit_code_and_no_write(self):
        self.assertEqual(self.run_cs(check=True), 1)
        self.assertFalse(self.f.exists())
        self.run_cs()
        self.assertEqual(self.run_cs(check=True), 0)
        d = json.loads(self.f.read_text())
        d["env"]["MCP_TOOL_TIMEOUT"] = "1"
        self.f.write_text(json.dumps(d))
        self.assertEqual(self.run_cs(check=True), 1)
        self.assertEqual(json.loads(self.f.read_text())["env"]["MCP_TOOL_TIMEOUT"], "1")

    def test_kit_update_only_when_older(self):
        self.run_cs()
        route = self.repo / ".claude" / "relay-cloud" / "route.py"
        route.write_text("KIT_VERSION = 0\n# old", encoding="utf-8")
        self.assertEqual(self.run_cs(check=True), 1)
        self.run_cs()
        self.assertIn("KIT_VERSION = 3", route.read_text(encoding="utf-8"))
        route.write_text("KIT_VERSION = 9\n# newer", encoding="utf-8")
        self.assertEqual(self.run_cs(check=True), 0)

    def test_the_projects_own_kit_is_the_current_one(self):
        own = ROOT.parent / ".claude" / "relay-cloud"
        if not own.is_dir():
            self.skipTest("a public copy has no .claude folder")
        for n in cs.KIT_FILES:
            self.assertEqual(cs._kit_version(own / n), cs._kit_version(cs.KIT_SRC / n), n)

    def test_setup_script_clean(self):
        s = cs.setup_script()
        self.assertNotIn("API_KEY", s)
        for bad in ("sk-ant", "C:" + chr(92), "E:" + chr(92), "USERNAME", "@", "Ravi"):
            self.assertNotIn(bad, s)

    def test_helper_default_in_every_repo(self):
        self.assertEqual(cs.cloud_safe({})["env"], {"CLAUDE_CODE_SUBAGENT_MODEL": "sonnet"})
        mine = cs.cloud_safe({"env": {"CLAUDE_CODE_SUBAGENT_MODEL": "haiku"}})
        self.assertEqual(mine["env"]["CLAUDE_CODE_SUBAGENT_MODEL"], "haiku")   # the user's own value wins

    def _merge(self, before):
        """Run the setup script's settings lines with HOME pointed at a temp folder; return the file after."""
        import os
        import subprocess
        home = self.dir / "home"
        f = home / ".claude" / "settings.json"
        if before is not None:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(before, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
        env["HOME"] = str(home)
        r = subprocess.run(["bash", "-c", chr(10).join(cs.settings_merge_lines())], env=env,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return f.read_text(encoding="utf-8") if f.exists() else None

    @unittest.skipIf(os.name == "nt", "the setup script runs in a Linux cloud session; Windows would run WSL's bash")
    def test_setup_script_settings_merge(self):
        self.assertIn(chr(10).join(cs.settings_merge_lines()), cs.setup_script())
        made = json.loads(self._merge(None))
        self.assertEqual(made, {"env": {"CLAUDE_CODE_SUBAGENT_MODEL": "sonnet",
                                        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "300000"}})   # every model, rule 241
        kept = json.loads(self._merge(json.dumps({"modelSettings": {"a": 1}, "env": {"X": "1"}})))
        self.assertEqual(kept, {"modelSettings": {"a": 1}, "env": {"X": "1", "CLAUDE_CODE_SUBAGENT_MODEL": "sonnet",
                                                                   "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "300000"}})
        own = json.loads(self._merge(json.dumps({"env": {"CLAUDE_CODE_SUBAGENT_MODEL": "opus",
                                                              "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "500000"}})))
        self.assertEqual(own["env"]["CLAUDE_CODE_SUBAGENT_MODEL"], "opus")
        self.assertEqual(own["env"]["CLAUDE_CODE_AUTO_COMPACT_WINDOW"], "500000")
        self.assertEqual(self._merge("{not json"), "{not json")                # a broken file is left alone

    def test_find_repos(self):
        (self.repo / ".git").mkdir()
        deep = self.dir / "a" / "b" / "c" / "d" / ".git"
        deep.mkdir(parents=True)
        self.assertEqual(cs.find_repos([self.dir]), [self.repo])


if __name__ == "__main__":
    unittest.main()
