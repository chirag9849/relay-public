"""startup_app.py with a made-up computer: no registry, task or launchctl of this one is read or written."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import server
import startup_app as s


class FakePC(s.PC):
    def __init__(self, root: Path, platform="win32"):
        self.platform, self.home = platform, root
        self.folder = root / "Relay"
        self.env = {"LOCALAPPDATA": str(root / "local"), "APPDATA": str(root / "roaming")}
        self.values, self.opened, self.ran = {}, [], []
        self.task = "on"            # on | off | missing | broken
        self.loaded, self.disabled = True, False
        self.folder.mkdir(parents=True)

    def reg(self, key, name):
        return self.values.get((key, name))

    def reg_set(self, key, name, value):
        self.values[key, name] = value

    def reg_delete(self, key, name):
        self.values.pop((key, name), None)

    def open(self, command):
        self.opened.append(command)

    def uid(self):
        return 501

    def run(self, command):
        self.ran.append(command)
        if command[0] == "launchctl":
            if command[1] == "print-disabled":
                return 0, '\t"com.relay.server" => disabled\n' if self.disabled else "{}"
            if command[1] == "enable":
                self.disabled = False
                return 0, ""
            return (0 if self.loaded else 113), ""
        if command[0] == "powershell.exe":
            self.task = "on"
            return 0, ""
        if self.task == "broken":
            return 1, ""
        if "/tn" in command:
            if self.task == "missing":
                return 1, ""
            enabled = "false" if self.task == "off" else "true"
            return 0, f"<Enabled>{enabled}</Enabled><Arguments>\"{self.folder / 'server.py'}\"</Arguments>"
        return 0, '"\\Other","N/A","Ready"\n'

    # ---- what the tests set up
    def packaged(self, state=None):
        (Path(self.env["LOCALAPPDATA"]) / "Packages" / s.PACKAGE).mkdir(parents=True, exist_ok=True)
        if state is not None:
            self.values[s.PACKAGE_STATE, "State"] = state

    def classic(self, run=None, approved=None):
        exe = Path(self.env["LOCALAPPDATA"]) / "AnthropicClaude" / "claude.exe"
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"")
        if run:
            self.values[s.RUN, "Claude"] = run
        if approved:
            self.values[s.APPROVED + r"\Run", "Claude"] = approved
        return exe


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "data"
        self.pc = FakePC(self.root)


class Windows(Case):
    def test_packaged_states(self):
        self.assertEqual(s.state(self.pc)["app"], "no_app")
        self.pc.packaged()
        for value, want in ((None, "missing"), (0, "missing"), (1, "off"), (2, "on"), (3, "unknown"), (4, "on")):
            self.pc.values[s.PACKAGE_STATE, "State"] = value
            self.assertEqual(s.state(self.pc)["app"], want, value)

    def test_nothing_is_said_when_all_is_on_or_not_known(self):
        self.pc.packaged(2)
        self.assertEqual(s.report(self.pc)["line"], "")
        self.pc.values[s.PACKAGE_STATE, "State"] = 3
        self.pc.task = "broken"
        self.pc.run = lambda command: None
        got = s.report(self.pc)
        self.assertEqual((got["app"], got["relay"], got["line"]), ("unknown", "unknown", ""))

    def test_an_unreadable_registry_is_unknown_never_removed(self):
        self.pc.packaged()
        def refuse(*a):
            raise PermissionError
        self.pc.reg = refuse
        self.assertEqual(s.state(self.pc)["app"], "unknown")

    def test_the_words(self):
        self.pc.packaged(1)
        self.assertEqual(s.report(self.pc)["line"],
                         "Claude no longer starts with your PC. Relay is set up to work with it.")
        self.pc.values[s.PACKAGE_STATE, "State"] = 0
        got = s.report(self.pc)
        self.assertEqual((got["line"], got["button"]),
                         ("Claude does not start with your PC. Relay is set up to work with it.", "Turn it on"))
        self.pc.task = "off"
        self.assertEqual(s.report(self.pc)["line"],
                         "Claude and Relay no longer start with your PC. Relay is set up to work with Claude.")

    def test_packaged_app_is_switched_by_the_person_in_windows_settings(self):
        for state in (0, 1):                 # 0: never switched on, 1: switched off by hand
            self.pc.packaged(state)
            quiet = s.turn_on(False, self.pc, self.data)      # an installer: says where, opens nothing
            self.assertEqual((self.pc.opened, quiet["done"]), ([], False))
            self.assertIn("Windows Settings", quiet["line"])
        got = s.turn_on(True, self.pc, self.data)
        self.assertEqual(self.pc.opened, [s.SETTINGS_PAGE])
        self.assertFalse(got["done"])
        self.assertEqual(self.pc.values[s.PACKAGE_STATE, "State"], 1)     # Windows' own record is never written

    def test_classic_app_gets_its_own_run_entry_and_the_uninstaller_takes_it_back(self):
        exe = self.pc.classic()
        self.assertEqual(s.state(self.pc)["app"], "missing")
        got = s.turn_on(False, self.pc, self.data)
        self.assertEqual((got["app"], got["done"], got["line"]), ("on", True, "Done. Claude and Relay start with your PC."))
        self.assertEqual(self.pc.values[s.RUN, "Claude"].replace('"', ""), f"{exe} --startup")
        s.turn_off(self.pc, self.data)
        self.assertNotIn((s.RUN, "Claude"), self.pc.values)

    def test_uninstall_leaves_an_entry_it_did_not_add(self):
        self.pc.classic(run="theirs")
        s.turn_on(False, self.pc, self.data)
        s.turn_off(self.pc, self.data)
        self.assertEqual(self.pc.values[s.RUN, "Claude"], "theirs")

    def test_switched_off_by_hand_stays_off_until_the_button(self):
        self.pc.classic(run="x", approved=b"\x03" + bytes(11))
        self.assertFalse(s.turn_on(False, self.pc, self.data)["done"])
        self.assertEqual(s.state(self.pc)["app"], "off")
        self.assertTrue(s.turn_on(True, self.pc, self.data)["done"])
        self.assertEqual(s.state(self.pc)["app"], "on")

    def test_relay_task(self):
        self.pc.packaged(2)
        self.pc.task = "off"
        self.assertIn("switched off", s.turn_on(False, self.pc, self.data)["line"])
        self.assertEqual(self.pc.task, "off")
        self.assertTrue(s.turn_on(True, self.pc, self.data)["done"])
        self.assertIn("Enable-ScheduledTask -TaskName 'Relay Server'",
                      next(c for c in self.pc.ran if c[0] == "powershell.exe")[-1])

    def test_missing_task_is_made_by_the_installers_own_function(self):
        self.pc.packaged(2)
        self.pc.task = "missing"
        self.assertEqual(s.state(self.pc)["relay"], "missing")
        self.assertIn("setup again", s.turn_on(False, self.pc, self.data)["line"])     # no Relay-Common.ps1 here
        (self.pc.folder / "Relay-Common.ps1").write_text("", encoding="ascii")
        self.assertTrue(s.turn_on(False, self.pc, self.data)["done"])
        self.assertIn("Register-RelayStartTask 'Relay Server' 'server'",
                      next(c for c in self.pc.ran if c[0] == "powershell.exe")[-1])

    def test_another_copys_task_is_left_alone(self):
        self.pc.packaged(2)
        self.pc.folder = self.root / "Other"
        self.pc.run = lambda command: (0, "<Arguments>C:\\path\\to\\server.py</Arguments>")
        self.assertEqual(s.state(self.pc)["relay"], "unknown")
        self.assertTrue(s.turn_on(True, self.pc, self.data)["done"])

    def test_startup_shortcut_counts_until_switched_off(self):
        self.pc.task = "missing"
        link = Path(self.pc.env["APPDATA"]) / r"Microsoft\Windows\Start Menu\Programs\Startup" / s.LINK
        link.parent.mkdir(parents=True)
        link.write_bytes(b"")
        self.assertEqual(s.state(self.pc)["relay"], "on")
        self.pc.values[s.APPROVED + r"\StartupFolder", s.LINK] = b"\x03" + bytes(11)
        self.assertEqual(s.state(self.pc)["relay"], "off")


class Mac(Case):
    def setUp(self):
        super().setUp()
        self.pc.platform = "darwin"
        (self.root / "Applications" / "Claude.app").mkdir(parents=True)
        agents = self.root / "Library" / "LaunchAgents"
        agents.mkdir(parents=True)
        (agents / "com.relay.server.plist").write_text("x", encoding="ascii")

    def test_states(self):
        self.assertEqual(s.state(self.pc), {"app": "unknown", "relay": "on"})
        self.pc.loaded = False
        self.assertEqual(s.state(self.pc)["relay"], "unknown")
        self.pc.disabled = True
        got = s.report(self.pc)
        self.assertEqual((got["relay"], got["line"]), ("off", "Relay no longer starts with your Mac."))

    def test_button_enables_and_installer_asks_for_the_app(self):
        self.pc.disabled, self.pc.loaded = True, False
        got = s.turn_on(True, self.pc, self.data)
        self.assertEqual((got["done"], got["line"], self.pc.opened), (True, "Done.", []))
        got = s.turn_on(False, self.pc, self.data)
        self.assertEqual(self.pc.opened, [])      # nothing opens by itself (rule 293)
        self.assertIn("Run on startup", got["line"])


class Kept(unittest.TestCase):
    def test_get_never_waits_and_reads_again_sooner_while_something_is_off(self):
        now, lines = [0.0], ["off", "", "new"]
        watch = s.Watch(lambda: {"line": lines.pop(0)}, lambda: now[0])
        self.assertIsNone(watch.get())
        watch.reading.join(5)
        self.assertEqual(watch.get()["line"], "off")
        now[0] = 6
        watch.get()
        watch.reading.join(5)
        self.assertEqual(watch.get()["line"], "")
        now[0] = 100
        watch.get()
        self.assertEqual(lines, ["new"])

class Button(Case):
    """POST /api/startup: the Relay page only, like the page's other buttons."""

    def setUp(self):
        super().setUp()
        self.httpd = server.make_server(object(), "127.0.0.1", 0)
        self.httpd.data_dir = self.data
        self.httpd.startup = s.Watch(lambda: {"line": ""})
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def post(self, body, origin):
        port = self.httpd.server_address[1]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        self.addCleanup(conn.close)
        conn.request("POST", "/api/startup", json.dumps(body),
                     {"Content-Type": "application/json", "Origin": origin.format(port=port)})
        res = conn.getresponse()
        res.read()
        return res.status

    def test_only_the_relay_page_may_press_it(self):
        with mock.patch.object(s, "turn_on", return_value={"done": True}) as pressed:
            self.assertEqual(self.post({"on": True}, "https://example.com"), 403)
            self.assertEqual(self.post({"on": True}, "http://127.0.0.1:1"), 403)
            self.assertEqual(self.post({}, "http://127.0.0.1:{port}"), 400)
            pressed.assert_not_called()
            self.assertEqual(self.post({"on": True}, "http://127.0.0.1:{port}"), 200)
            pressed.assert_called_once_with(asked=True, data=self.data)


if __name__ == "__main__":
    unittest.main()
