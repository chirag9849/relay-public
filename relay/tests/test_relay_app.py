"""The Relay window (app/RelayApp.ps1) on a fake install, with no window: -Shot draws to a file. And Start-RelayApp.vbs."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RELAY = Path(__file__).resolve().parent.parent
CHECKS = [("python", "OK", "found"), ("key", "NOT TESTED", "saved"), ("server", "OK", "answers"), ("hooks", "OK", "in settings"),
          ("activation", "OK", "activated."), ("extension", "NOT YET", "not loaded in the browser yet."),
          ("tools", "NOT YET", "missing: uv"), ("profile", "OK", "saved")]


@unittest.skipUnless(os.name == "nt", "Windows only")
class RelayAppTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="relay app "))          # a space, as in many user names
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "data").mkdir()
        (self.dir / "app").mkdir()
        for f in ("app/RelayApp.ps1", "app/relay.ico", "pause.py"):
            shutil.copy(RELAY / f, self.dir / f)
        (self.dir / "pythonw.path").write_text(str(Path(sys.executable).with_name("pythonw.exe")), encoding="ascii")
        self.checks(CHECKS)

    def friend(self, **status):
        (self.dir / "activation_policy.json").write_text("{}", encoding="ascii")
        s = {"state": "ok", "version": "4.21", "newer": "", "asked": True, **status}
        (self.dir / "updater.py").write_text(
            "import sys\nif '--status' in sys.argv:\n    print(%r)\nelse:\n    print('Relay is now on version 4.22.')\n"
            "    raise SystemExit(%d)\n" % (json.dumps(s), status.get("code", 0)), encoding="utf-8")

    def checks(self, rows):
        body = json.dumps({"checks": [{"id": i, "label": i, "status": s, "note": n, "fix": "Run the setup."} for i, s, n in rows]})
        (self.dir / "Check-Relay.ps1").write_text(
            "param($Target,$Json,[switch]$TestKey,$Only)\n"
            "Add-Content -LiteralPath (Join-Path $Target 'calls.txt') \"json=$([bool]$Json) key=$TestKey only=$Only\"\n"
            f"if ($Json) {{ [IO.File]::WriteAllText($Json, '{body}') }}\n", encoding="ascii")

    def shot(self, press=""):
        png = self.dir / "shot.png"
        p = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File",
                            str(self.dir / "app/RelayApp.ps1"), "-Shot", str(png), "-Press", press],
                           capture_output=True, text=True, timeout=120, creationflags=0x08000000)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertGreater(png.stat().st_size, 5000)
        return json.loads(Path(str(png) + ".json").read_text(encoding="utf-8"))

    def calls(self):
        return (self.dir / "calls.txt").read_text().splitlines()

    def test_a_friends_window_shows_status_update_and_setup_and_never_tests_the_key_by_itself(self):
        self.friend(newer="4.22")
        got = self.shot()["texts"]
        for t in ("Relay is working", "Activated on this PC", "[Pause]", "Version 4.22 is ready", "You have 4.21", "[Update]",
                  "Anthropic key", "Saved. Press Check again to test it.", "[Change]", "[Fix]", "Browser extension", "Connected", "2 to finish."):
            self.assertIn(t, got)
        self.assertIn("Missing: uv. Run the setup.", got)
        self.assertEqual(self.calls(), ["json=True key=False only="])

    def test_a_working_key_can_be_changed(self):
        self.checks([(i, "OK" if i == "key" else s, n) for i, s, n in CHECKS])
        got = self.shot()["texts"]
        self.assertIn("Tested", got)
        self.assertIn("[Change]", got)
        self.assertEqual(got.count("[Change]"), 1)
        self.assertNotIn("Not tested", got)

    def test_check_again_tests_the_key(self):
        self.friend()
        got = self.shot("Again")["texts"]
        self.assertIn("You have the newest version.", got)
        self.assertNotIn("[Update]", got)
        self.assertEqual(self.calls()[-1], "json=True key=True only=")

    def test_pause_and_start_go_through_pause_py(self):
        self.friend()
        got = self.shot("Power")
        self.assertIn("Relay is paused", got["texts"])
        self.assertIn("[Start]", got["texts"])
        self.assertTrue(json.loads((self.dir / "data/pause.json").read_text())["paused"])
        self.assertIn("Relay is working", self.shot("Power")["texts"])
        self.assertFalse((self.dir / "data/pause.json").exists())

    def test_update_shows_its_lines_and_the_result(self):
        self.friend(newer="4.22")
        got = self.shot("Update")
        self.assertIn("Updated to version 4.22", got["texts"])
        self.assertIn("Relay is now on version 4.22.", got["lines"])
        self.friend(newer="4.22", code=1)
        got = self.shot("Update")
        self.assertIn("The update did not finish", got["texts"])
        self.assertIn("[Update]", got["texts"])

    def test_not_activated_and_not_running_come_before_working(self):
        self.friend(state="not_activated", newer="4.22")
        got = self.shot()
        self.assertIn("Not activated on this PC", got["texts"])
        self.assertEqual(got["action"], "activate")
        self.assertNotIn("[Update]", got["texts"])
        self.friend()
        self.checks([(i, "NOT YET" if i == "server" else s, n) for i, s, n in CHECKS])
        got = self.shot()
        self.assertIn("Relay is not running", got["texts"])
        self.assertEqual(got["action"], "start")

    def test_opened_before_the_server_is_up_it_starts_it_and_looks_again(self):
        # Windows runs the Startup shortcuts last; a window opened earlier must not stay on "not running".
        (self.dir / "Start-RelayServer.vbs").write_text(
            "CreateObject(\"Scripting.FileSystemObject\").CreateTextFile(\"%s\").Close\n"
            % (self.dir / "started.txt"), encoding="ascii")
        body = {s: json.dumps({"checks": [{"id": i, "label": i, "status": s if i == "server" else st, "note": n,
                                           "fix": "Run the setup."} for i, st, n in CHECKS]}) for s in ("NOT YET", "OK")}
        (self.dir / "Check-Relay.ps1").write_text(
            "param($Target,$Json,[switch]$TestKey,$Only)\n"
            "Add-Content -LiteralPath (Join-Path $Target 'calls.txt') 'json'\n"
            "$up = Test-Path -LiteralPath (Join-Path $Target 'started.txt')\n"
            f"if ($Json) {{ [IO.File]::WriteAllText($Json, $(if ($up) {{ '{body['OK']}' }} else {{ '{body['NOT YET']}' }})) }}\n",
            encoding="ascii")
        got = self.shot()
        self.assertTrue((self.dir / "started.txt").exists(), "the window started the server")
        self.assertIn("Relay is working", got["texts"])
        self.assertEqual(len(self.calls()), 2)

    def test_a_copy_without_the_invite_service_has_no_version_card(self):
        got = self.shot()["texts"]
        self.assertIn("Relay is working", got)
        for t in ("Activated on this PC", "Activation", "Profile text in Claude", "Looking for updates..."):
            self.assertNotIn(t, got)

    def test_the_starter_holds_no_folder_and_no_owner_path(self):
        t = (RELAY / "Start-RelayApp.vbs").read_text(encoding="ascii")
        self.assertIn("%WINDIR%", t)
        self.assertNotIn(":\\", t)


if __name__ == "__main__":
    unittest.main()
