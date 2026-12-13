"""The Relay icon after an update (13 Dec 2026): icon_refresh.py with a fake PowerShell, and the text of the scripts that
carry it out. The owner: "I tried updating my relay, but the logo and all didn't update."

Cause: Windows keeps a shortcut's icon picture in its icon cache under the icon file's name; an update replaced
app\\relay.ico under the same name and nothing told Explorer. Whether Explorer then really shows the new picture can
only be seen on Windows (listed in PROGRESS.md); here the pieces are checked without a Windows desktop."""
import subprocess
import tempfile
import unittest
from pathlib import Path

import icon_refresh as ir

HERE = Path(__file__).resolve().parent.parent
PACK = HERE.parent / "relay-pack"


class Fake:
    def __init__(self, code=0, boom=None):
        self.calls, self.code, self.boom = [], code, boom

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if self.boom:
            raise self.boom
        return subprocess.CompletedProcess(cmd, self.code, "ICONS: refreshed", "")


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="relay-icon-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, True))
        (self.tmp / "app").mkdir()
        (self.tmp / "app" / "relay.ico").write_bytes(b"icon one")
        (self.tmp / "app" / "Refresh-Icons.ps1").write_text("# fake", encoding="utf-8")
        self.data = self.tmp / "data"

    def test_not_windows_does_nothing(self):
        f = Fake()
        self.assertTrue(ir.run(self.tmp, self.data, runner=f, platform="linux").startswith("skipped"))
        self.assertEqual(f.calls, [])

    def test_first_run_refreshes_and_remembers_the_icon(self):
        f = Fake()
        self.assertEqual(ir.run(self.tmp, self.data, runner=f, platform="win32"), "refreshed")
        cmd = f.calls[0][0]
        self.assertEqual(cmd[0], "powershell.exe")
        self.assertIn(str(self.tmp / "app" / "Refresh-Icons.ps1"), cmd)
        self.assertEqual(cmd[cmd.index("-Target") + 1], str(self.tmp))
        self.assertEqual((self.data / "icon_stamp.txt").read_text(), ir.icon_hash(self.tmp))

    def test_same_icon_again_is_left_alone_and_a_new_one_is_refreshed(self):
        f = Fake()
        ir.run(self.tmp, self.data, runner=f, platform="win32")
        self.assertEqual(ir.run(self.tmp, self.data, runner=f, platform="win32"), "current")
        self.assertEqual(len(f.calls), 1)
        (self.tmp / "app" / "relay.ico").write_bytes(b"icon two")     # an update (git pull or the pack) changed the picture
        self.assertEqual(ir.run(self.tmp, self.data, runner=f, platform="win32"), "refreshed")
        self.assertEqual(len(f.calls), 2)

    def test_a_failure_is_not_remembered_so_the_next_start_tries_again(self):
        self.assertTrue(ir.run(self.tmp, self.data, runner=Fake(code=3), platform="win32").startswith("failed"))
        self.assertFalse((self.data / "icon_stamp.txt").exists())
        self.assertTrue(ir.run(self.tmp, self.data, runner=Fake(boom=OSError("no powershell")), platform="win32").startswith("failed"))
        self.assertTrue(ir.run(self.tmp, self.data, runner=Fake(boom=subprocess.TimeoutExpired("x", 1)), platform="win32").startswith("failed"))

    def test_no_script_or_no_icon_means_nothing_to_do(self):
        (self.tmp / "app" / "Refresh-Icons.ps1").unlink()
        f = Fake()
        self.assertEqual(ir.run(self.tmp, self.data, runner=f, platform="win32"), "current")
        self.assertEqual(f.calls, [])

    def test_the_switch_turns_it_off(self):
        import os
        old = os.environ.get("RELAY_NO_ICON_REFRESH")
        os.environ["RELAY_NO_ICON_REFRESH"] = "1"
        try:
            f = Fake()
            self.assertTrue(ir.run(self.tmp, self.data, runner=f, platform="win32").startswith("skipped"))
            self.assertEqual(f.calls, [])
        finally:
            if old is None:
                os.environ.pop("RELAY_NO_ICON_REFRESH")
            else:
                os.environ["RELAY_NO_ICON_REFRESH"] = old

    def test_the_server_starts_it_and_the_pack_carries_it(self):
        server = (HERE / "server.py").read_text(encoding="utf-8")
        self.assertIn("icon_refresh.start(DATA_DIR)", server)
        if not (PACK / "build_pack.py").is_file():
            return   # relay-pack is not in the public copy; the server half above is still checked
        build = (PACK / "build_pack.py").read_text(encoding="utf-8")
        self.assertIn('"icon_refresh.py"', build)
        self.assertIn('"app/Refresh-Icons.ps1"', build)


class ScriptText(unittest.TestCase):
    """What the PowerShell does, read as text (it runs only on Windows)."""

    def test_the_refresh_script_repoints_only_relays_own_shortcuts_to_a_named_copy_and_tells_explorer(self):
        ps = (HERE / "app" / "Refresh-Icons.ps1").read_text(encoding="ascii")
        for part in ("'relay-' + $hash + '.ico'", "$lnk.IconLocation = $want", "$lnk.Save()", "SHChangeNotify", "0x08000000",
                     "ie4uinit.exe", "'-show'", "exit 0", "$needle", "'Relay.lnk'", "-NoNotify"):
            self.assertIn(part, ps)
        self.assertNotIn("New-Object -ComObject WScript.Shell).CreateShortcut($path)).Save", ps)
        self.assertNotIn("Remove-Item -LiteralPath $path", ps)         # a shortcut is never deleted

    def test_the_installer_runs_it_after_the_relay_shortcuts_and_before_the_old_icons_go(self):
        src = (PACK / "src" / "Install-Relay.ps1").read_bytes().decode("utf-8", "replace")
        i_make = src.index("New-RelayShortcut (Join-Path $StartMenuDir 'Relay.lnk')")
        i_run = src.index("Refresh-Icons.ps1")
        i_old = src.index("The two older Desktop icons")
        self.assertTrue(i_make < i_run < i_old)
        self.assertIn("-DesktopDir', $DesktopDir, '-StartMenuDir', $StartMenuDir", src)
        self.assertIn("if ($IsThrowaway) { $refreshArgs += '-NoNotify' }", src)
        self.assertIn("$lnk.IconLocation = Join-Path $Target 'app\\relay.ico'", src)      # the shortcut is still made with the plain name first

    def test_the_script_is_ascii_and_in_the_pack_list(self):
        (HERE / "app" / "Refresh-Icons.ps1").read_bytes().decode("ascii")


if __name__ == "__main__":
    unittest.main()
