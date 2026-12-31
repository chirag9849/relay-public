"""The hidden Claude Code on a Mac and on Windows: where `claude` is found when Relay is started with a short PATH.
Every install is an empty file in a temporary folder; nothing is run."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import claude_code_update as cu
import plan_calls
from tests.test_plan_state import auth

APP = ("Library", "Application Support", "Claude", "claude-code")
BUNDLE = ("claude.app", "Contents", "MacOS", "claude")


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="relay-[find] ")      # "[" must not read as a pattern
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.brew = [self.root / "opt-homebrew", self.root / "usr-local"]
        patch = mock.patch.object(cu, "_BREW_BINS", tuple(map(str, self.brew)))
        patch.start()
        self.addCleanup(patch.stop)

    def put(self, *parts) -> str:
        path = self.root.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
        path.chmod(0o755)
        return str(path)


class Mac(Case):
    def find(self, on_path=None):
        return cu.find_claude(which=lambda name: on_path, env={"HOME": str(self.root)}, platform="darwin")

    def test_nothing_installed(self):
        self.assertIsNone(self.find())

    def test_each_place_and_the_order(self):
        # weakest first: each one added must win over all before it
        for parts in ((*APP, "2.1.358", *BUNDLE), (".nvm", "versions", "node", "v24.1.0", "bin", "claude"),
                      (".npm-global", "bin", "claude"), ("usr-local", "claude"), ("opt-homebrew", "claude")):
            want = self.put(*parts)
            self.assertEqual(self.find(), want)
        self.assertEqual(self.find(on_path="/mine/claude"), "/mine/claude")
        native = self.put(".local", "bin", "claude")
        self.assertEqual(self.find(on_path="/mine/claude"), native)

    def test_newest_nvm_node_by_number(self):
        self.put(".nvm", "versions", "node", "v9.11.0", "bin", "claude")
        want = self.put(".nvm", "versions", "node", "v24.1.0", "bin", "claude")
        self.assertEqual(self.find(), want)

    def test_newest_desktop_copy_in_any_of_its_layouts(self):
        self.put(*APP, "2.1.76", "claude")
        self.put(*APP, "2.1.87", *BUNDLE)
        self.assertEqual(self.find(), str(self.root.joinpath(*APP, "2.1.87", *BUNDLE)))
        want = self.put(*APP, "2.1.358", "30b9c0b19dc4", *BUNDLE)
        self.assertEqual(self.find(), want)
        (self.root.joinpath(*APP) / "predownload-version").write_text("2.2.0")
        self.assertEqual(self.find(), want)

    def test_found_with_the_path_the_launch_agent_gives(self):
        native = self.put(".local", "bin", "claude")
        script = (Path(__file__).resolve().parents[2] / "relay-pack" / "mac" / "install.sh")
        if not script.is_file():
            self.skipTest("no relay-pack in this copy")
        short = script.read_text(encoding="utf-8").split("<key>PATH</key><string>")[1].split("</string>")[0]
        self.assertNotIn(".local", short)
        got = cu.find_claude(which=lambda n: shutil.which(n, path=short), env={"HOME": str(self.root)}, platform="darwin")
        self.assertEqual(got, native)


class Windows(Case):
    def find(self, on_path=None):
        env = {"USERPROFILE": str(self.root / "home"), "APPDATA": str(self.root / "roaming"),
               "LOCALAPPDATA": str(self.root / "local"), "ProgramFiles": str(self.root / "programs")}
        return cu.find_claude(which=lambda name: on_path, env=env, platform="win32")

    def test_each_place_and_the_order(self):
        msix = ("local", "Packages", "Claude_x", "LocalCache", "Roaming", "Claude", "claude-code")
        for parts in ((*msix, "2.1.100", "claude.exe"), ("roaming", "Claude", "claude-code", "2.1.200", "claude.exe"),
                      ("local", "Claude-Data", "claude_x", "claude-code", "2.1.358", "30b9c0", "claude.exe"),
                      ("roaming", "npm", "claude.cmd"), ("programs", "WinGet", "Links", "claude.exe"),
                      ("local", "Microsoft", "WinGet", "Links", "claude.exe")):
            want = self.put(*parts)
            self.assertEqual(self.find(), want)
        self.assertEqual(self.find(on_path=r"C:\path\to\claude.cmd"), r"C:\path\to\claude.cmd")
        native = self.put("home", ".local", "bin", "claude.exe")
        self.assertEqual(self.find(on_path=r"C:\path\to\claude.cmd"), native)

    def test_the_desktop_apps_alias_is_not_the_command(self):
        alias = r"C:\Users\x\AppData\Local\Microsoft\WindowsApps\Claude.exe"
        self.assertIsNone(self.find(on_path=alias))
        npm = self.put("roaming", "npm", "claude.cmd")
        self.assertEqual(self.find(on_path=alias), npm)

    def test_unset_variables_look_nowhere(self):
        self.put(".local", "bin", "claude.exe")
        here = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, here)
        self.assertIsNone(cu.find_claude(which=lambda n: None, env={}, platform="win32"))

    def test_npms_cmd_is_passed_by_for_the_exe_it_starts(self):
        with tempfile.TemporaryDirectory() as tmp:
            npm = Path(tmp) / "R&D" / "npm"
            exe = npm / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"x")
            (npm / "claude.cmd").write_bytes(b"x")
            for found in (cu.find_claude(which=lambda n: str(npm / "claude.CMD"), env={}, platform="win32"),
                          cu.find_claude(which=lambda n: None, env={"APPDATA": str(npm.parent)}, platform="win32")):
                self.assertEqual(Path(found), exe)


class Server(unittest.TestCase):
    def test_hidden_looks_here_and_stays_in_the_servers_process_group(self):
        """launchd ends what is left in the job's process group: a child in its own group would be left behind."""
        made = []

        def run(cmd, **k):      # `claude auth status` and `--version`: signed in to a plan
            out = "2.1.300 (Claude Code)" if cmd[1] == "--version" else auth()
            return subprocess.CompletedProcess(cmd, 0, out, "")

        with tempfile.TemporaryDirectory() as tmp:
            h = plan_calls.Hidden(tmp, 1, popen=lambda *a, **k: made.append(k), find=lambda: "claude", run=run)
            h.check(True)
        self.assertEqual(set(made[0]) & {"start_new_session", "process_group", "preexec_fn"}, set())
        self.assertIs(plan_calls.Hidden.__init__.__defaults__[1], cu.find_claude)


if __name__ == "__main__":
    unittest.main()
