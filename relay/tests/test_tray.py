"""The icon beside the clock (tray.py) with fakes: no icon, no window and no process is made."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pause
import tray


class Fake:
    """A user32 / shell32 / kernel32 that records the calls."""

    def __init__(self, choice=0, add=True):
        self.calls, self.choice, self.add = [], choice, add

    def __getattr__(self, name):
        def call(*args):
            self.calls.append((name, args))
            if name == "Shell_NotifyIconW":
                return self.add if args[0] == tray.NIM_ADD else args[0] == tray.NIM_DELETE or self.add
            return self.choice if name == "TrackPopupMenu" else 1
        return call

    def notify(self):
        return [a[0] for n, a in self.calls if n == "Shell_NotifyIconW"]


class PauseCloseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = self.tmp.name

    def test_close_then_reopen(self):
        pause.close(self.data)
        self.assertTrue(pause.closed(self.data))
        self.assertTrue(pause.is_paused(data_dir=self.data))      # so every hook stays quiet
        pause.close(self.data)                                    # twice: what was before is not lost
        pause.reopen(self.data)
        self.assertEqual((False, False), (pause.closed(self.data), pause.is_paused(data_dir=self.data)))

    def test_his_own_pause_comes_back(self):
        pause.set_paused(60, 1000, self.data)
        pause.close(self.data)
        pause.reopen(self.data, now=1001)
        self.assertEqual({"paused": True, "until": 4600.0}, pause.state(1001, self.data))
        pause.close(self.data)
        pause.reopen(self.data, now=9999)                         # it ran out while Relay was closed
        self.assertFalse(pause.is_paused(9999, self.data))

    def test_reopen_leaves_a_plain_pause(self):
        pause.set_paused(None, data_dir=self.data)
        pause.reopen(self.data)
        self.assertTrue(pause.is_paused(data_dir=self.data))


class TipTests(unittest.TestCase):
    def test_words(self):
        self.assertEqual("Relay: paused", tray.tip_text(True, {"state": "ready"}))
        self.assertEqual("Relay is using your Claude plan to choose models",
                         tray.tip_text(False, {"on": True, "state": "ready", "text": "Relay is using your Claude plan to choose models"}))
        self.assertEqual("Relay: on", tray.tip_text(False, {"state": "off"}))


@unittest.skipUnless(sys.platform == "win32", "Windows icon")
class IconTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data, self.words, self.stopped = self.tmp.name, ["Relay: on"], []

    def icon(self, fake):
        icon = tray.WindowsIcon(self.data, lambda: self.words[0], lambda: self.stopped.append(1), dlls=(fake, fake, fake))
        icon.hwnd = 7
        return icon

    def test_one_add_then_only_changes(self):
        fake = Fake()
        icon = self.icon(fake)
        icon.sync()
        icon.sync()
        self.words[0] = "Relay: paused"
        icon.sync()
        self.assertEqual([tray.NIM_ADD, tray.NIM_MODIFY], fake.notify())

    def test_no_taskbar_yet_is_tried_again(self):
        fake = Fake(add=False)
        icon = self.icon(fake)
        icon.sync()
        fake.add = True
        icon.sync()
        self.assertTrue(icon.added)

    def test_explorer_restart_adds_it_again(self):
        fake = Fake()
        icon = self.icon(fake)
        icon.sync()
        icon._reborn = 0xC123
        icon.proc(7, 0xC123, 0, 0)
        self.assertEqual([tray.NIM_ADD, tray.NIM_ADD], fake.notify())

    def test_menu_has_three_entries(self):
        fake = Fake()
        icon = self.icon(fake)
        icon.menu()
        self.assertEqual(["Open Relay", "Pause", None, "Close Relay"], [a[3] for n, a in fake.calls if n == "AppendMenuW"])
        pause.set_paused(data_dir=self.data)
        fake.calls.clear()
        icon.menu()
        self.assertIn("Resume", [a[3] for n, a in fake.calls if n == "AppendMenuW"])

    def test_close_asks_first(self):
        icon = self.icon(Fake())
        order = []
        icon.close(ask=lambda: False, stop_helpers=lambda: order.append("helpers"))
        self.assertEqual(([], [], False), (order, self.stopped, pause.closed(self.data)))
        icon.close(ask=lambda: True, stop_helpers=lambda: order.append(("helpers", pause.closed(self.data))))
        self.assertEqual(([("helpers", True)], [1]), (order, self.stopped))       # marked closed before anything ends
        self.assertIn("SendMessageTimeoutW", [n for n, _ in icon.user32.calls])   # the icon went

    def test_stop_names_only_this_folder(self):
        seen = {}
        tray.stop_helpers(run=lambda cmd, **kw: seen.update(cmd=cmd, **kw))
        self.assertEqual(str(tray.HERE) + os.sep, seen["env"]["RELAY_STOP_DIR"])
        self.assertEqual(tray.NO_WINDOW, seen["creationflags"])
        for name in ("DeskHelper.ps1", "RelayApp.ps1", "gamewatch.py"):
            self.assertIn(name, seen["cmd"][-1])

    def test_close_running_finds_this_folder_only(self):
        fake = Fake()
        tray.close_running("C:\\x", dlls=(fake, fake, fake))
        self.assertEqual(("FindWindowW", (tray.CLASS, "C:\\x")), fake.calls[0])


class MacTests(unittest.TestCase):
    def test_the_menu_choice_is_read_and_the_state_is_written(self):
        with tempfile.TemporaryDirectory() as data:
            chosen, ran = [], {}
            icon = tray.MacIcon(data, lambda: "Relay: on", lambda: None)
            icon.chosen = chosen.append

            def popen(cmd, **kw):
                ran["cmd"] = cmd
                return mock.Mock(stdout=iter(["2\n", "noise\n", "3\n"]), poll=lambda: 0)
            icon.run(popen=popen)
            self.assertEqual([tray.TOGGLE, tray.CLOSE], chosen)
            self.assertEqual("on\tRelay: on\t", Path(ran["cmd"][-1]).read_text(encoding="utf-8"))
            self.assertEqual("/usr/bin/osascript", ran["cmd"][0])


class ServerCopyTests(unittest.TestCase):
    def test_no_icon_in_a_test_run(self):
        import server
        httpd = mock.Mock(server_address=("127.0.0.1", 8765))
        with mock.patch.dict(os.environ, {"RELAY_NO_SHARED": "1"}), mock.patch.object(tray, "start") as start:
            self.assertIsNone(server.start_tray(httpd, "unused"))
        start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
