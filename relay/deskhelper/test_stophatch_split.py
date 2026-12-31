"""The glass over Stop in the app's split view (31 Dec 2026): several chats side by side, each with its own Stop. Run through run_hidden.py."""
import ctypes
import subprocess
import time
from ctypes import wintypes

from test_deskhelper import HERE, NO_WINDOW, PS, Base, grid_reply, tearDownModule  # noqa: F401 (unittest calls the last one)

u = ctypes.windll.user32
SEEN = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)


class SplitTests(Base):
    def start(self, *helper_args):
        u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        self.server.reply = grid_reply()
        self.start_standin("-Messages", "2", "-Stop", "-Split", "-Width", "1500")
        self.start_helper(None, *helper_args)
        self.hatch_is("closed|closed")
        self.in_place()

    def hatch_is(self, state, timeout=15):
        self.wait(lambda: self.helper_state()["hatch"] == state, timeout, "the glasses are not " + state)

    def in_place(self):
        """Every Stop the app shows has its glass exactly there, and no glass is anywhere else."""
        def there():
            return self.helper_state()["hatch_stop"] == self.standin_state()["stops"] and len(self.glasses()) * 4 == len(self.standin_state()["stops"])
        self.wait(there, 5, "a Stop without its glass")

    def glasses(self):
        """The glass windows on the screen, left to right."""
        found, name = [], ctypes.create_unicode_buffer(200)

        @SEEN
        def look(h, _):
            h = ctypes.c_void_p(h)
            u.GetWindowTextW(h, name, 200)
            if name.value == self.chip_title + " stop glass" and u.IsWindowVisible(h):
                r = wintypes.RECT()
                u.GetWindowRect(h, ctypes.byref(r))
                found.append((r.left, r.top, h))
            return True
        u.EnumWindows(look, 0)
        return sorted(found, key=lambda g: g[0])

    def mid(self, i):
        x, y, w, h = self.standin_state()["stops"][4 * i:4 * i + 4]
        return x + w // 2, y + h // 2

    def covered(self, i):
        return self.driver("at", name="%d,%d" % self.mid(i))["title"] == self.chip_title + " stop glass"

    def slide(self, i, dy=-60):
        left, top, h = self.glasses()[i]
        x, y = self.mid(i)
        for msg, wp, at in (0x0201, 1, y), (0x0200, 1, y + dy), (0x0202, 0, y + dy):
            u.PostMessageW(h, msg, wp, ((at - top) & 0xFFFF) << 16 | (x - left) & 0xFFFF)

    def esc(self, i, times):
        h = self.glasses()[i][2]
        for _ in range(times):
            u.PostMessageW(h, 0x0312, 0, 0)
            time.sleep(0.1)

    def keys_are(self, n):
        self.wait(lambda: self.helper_state()["hatch_keys"] == n, 10, "not %d keys held" % n)

    def presses(self):
        st = self.standin_state()
        return st["stop_presses"], st["stop_presses2"]

    def stays(self, i, verb, seconds=2):
        """Does verb in the stand-in; the glass i must not be gone for a moment meanwhile."""
        h, gone = self.glasses()[i][2], 0
        self._cmd_n = getattr(self, "_cmd_n", 0) + 1
        (self.tmp / "cmd.txt").write_text("%d %s" % (self._cmd_n, verb), encoding="utf-8")
        end = time.time() + seconds
        while time.time() < end:
            gone += not u.IsWindowVisible(h)
            time.sleep(0.01)
        self.assertEqual(gone, 0, "the other chat's glass went at " + verb)

    def test_each_stop_has_its_own_glass(self):
        self.start("-HatchOpenMs", "4000")
        self.wait(lambda: self.covered(0) and self.covered(1), 10, "a click would reach a Stop")
        self.slide(1)
        self.hatch_is("closed|open")
        self.assertEqual((self.covered(0), self.covered(1)), (True, False))
        self.hatch_is("closed|closed", 10)
        self.slide(0)
        self.hatch_is("open|closed")
        self.assertEqual((self.covered(0), self.covered(1)), (False, True))
        self.hatch_is("closed|closed", 10)
        self.stays(0, "stopgone2")          # the right chat has ended
        self.hatch_is("closed")
        self.in_place()
        self.cmd("stopback2")
        self.hatch_is("closed|closed")
        self.stays(1, "stopgone")
        self.hatch_is("closed")
        self.in_place()
        self.cmd("stopback")
        self.hatch_is("closed|closed")
        (self.tmp / "pause.json").write_text('{"paused": true, "until": null}', encoding="utf-8")
        self.hatch_is("hidden")             # as "Uncover Stop" does: all of them
        self.assertEqual(self.glasses(), [])
        (self.tmp / "pause.json").unlink()
        self.hatch_is("closed|closed")
        self.assertEqual(self.presses(), (0, 0))
        self.assertNoKeys()

    def test_the_glasses_follow_when_the_chats_are_resized_closed_and_opened(self):
        self.start("-HatchOpenMs", "20000")
        self.slide(1)
        self.hatch_is("closed|open")
        for width in (900, 500, 760) * 4:            # often: one chat's Stop was given to the other in one resize of ten
            self.stays(0, "wide%d" % width, 1)
            self.in_place()
        self.assertEqual(self.helper_state()["hatch"], "closed|open")
        self.stays(0, "close2")
        self.hatch_is("closed")             # the open one went with its chat, and the left chat's is where its Stop is now
        self.in_place()
        self.stays(0, "open2")
        self.hatch_is("closed|closed")
        self.in_place()

    def test_no_glass_outside_claudes_window(self):
        """The right chat pushed past the window's edge: a glass out there would block the clicks of whatever is under it."""
        self.start()
        window = wintypes.RECT()
        u.GetWindowRect(ctypes.c_void_p(u.FindWindowW(None, "Claude (stand-in)")), ctypes.byref(window))
        self.cmd("wide1150")
        self.wait(lambda: self.mid(1)[0] >= window.right, 5, "the right Stop is not past the edge")
        self.hatch_is("closed", 5)
        self.assertEqual(len(self.glasses()), 1)
        self.assertLess(self.glasses()[0][0], self.mid(0)[0])       # the left chat's
        self.cmd("wide760")
        self.hatch_is("closed|closed")
        self.in_place()

    def test_esc_counts_for_the_chat_with_the_keyboard_only(self):
        self.start("-HatchOpenMs", "20000")
        self.cmd("stopgone2")               # the right chat has ended: with the keyboard there Esc is the app's own
        self.hatch_is("closed")
        for other, keys in ("box2", 0), ("plain", 1), ("plain2", 0), ("plain0", 1), ("box", 1):
            with self.subTest(other):
                self.cmd("focus" + other)
                self.keys_are(keys)
        self.cmd("stopback2")
        self.hatch_is("closed|closed")
        self.esc(1, 5)                      # the keyboard is in the left box: the right glass counts nothing
        time.sleep(0.7)
        self.assertEqual(self.helper_state()["hatch"], "closed|closed")
        self.esc(0, 3)
        self.cmd("focusbox2")
        self.keys_are(1)
        self.esc(1, 4)                      # one count: the three on the left are void
        self.wait(lambda: self.helper_state()["hatch_hint"] == "Esc 4 of 5", 5, "not counted on the right")
        self.esc(1, 1)
        self.hatch_is("closed|open")
        self.assertEqual(self.presses(), (0, 0))
        self.esc(1, 1)
        self.wait(lambda: self.presses() == (0, 1), 5, "not the right chat's Stop alone")
        self.hatch_is("closed|closed")
        self.cmd("focusstop2")
        self.keys_are(3)
        self.cmd("focusplain0")             # cannot be told: still held, for the chat that had the keyboard last
        self.keys_are(1)
        self.esc(0, 5)
        time.sleep(0.7)
        self.assertEqual(self.helper_state()["hatch"], "closed|closed")
        self.esc(1, 5)
        self.hatch_is("closed|open")
        self.assertEqual(self.presses(), (0, 1))
        self.assertNoKeys()

    def test_a_draft_in_one_chat_leaves_the_others_glass(self):
        self.start("-HatchOpenMs", "20000")
        self.cmd("focusbox2")
        self.stays(0, "draft2")             # Send where the right chat's Stop was, and it still answers
        self.hatch_is("closed|busy closed")
        self.assertTrue(self.covered(0))
        self.keys_are(1)
        self.esc(1, 5)
        self.hatch_is("closed|busy open")
        self.keys_are(0)                    # the next Esc is the app's own, for the right chat
        self.cmd("focusbox")
        self.keys_are(1)                    # but not for the left one
        self.assertEqual(self.helper_state()["hatch"].split("|")[0], "closed")
        self.cmd("focusbox2")
        self.stays(0, "idle2")              # the right chat has ended, its draft still waits
        self.hatch_is("closed")
        self.keys_are(0)
        self.assertEqual(self.presses(), (0, 0))
        self.assertNoKeys()

    def test_a_slow_search_is_no_proof_that_stop_went(self):
        """The app replaces Stop for a moment, and the search of the page that follows takes 0.4 s, as on a slow PC: the glass stays."""
        self.start_standin("-Messages", "2", "-Stop")
        src, search = (HERE / "StopHatch.ps1").read_text(encoding="ascii"), "using (All.Activate()) all = p.FindAll(TreeScope.Descendants, Parts);"
        self.assertEqual(src.count(search), 1)
        (self.tmp / "hatch.ps1").write_text(src.replace(search, search + " Thread.Sleep(400);"), encoding="ascii")
        (self.tmp / "slow.ps1").write_text(r"""
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
. "$PSScriptRoot\hatch.ps1"
$A = [System.Windows.Automation.AutomationElement]; $C = [System.Windows.Automation.PropertyCondition]
foreach ($root in $A::RootElement.FindAll('Children', $C::new($A::ProcessIdProperty, %d))) {
    $box = $root.FindFirst('Descendants', $C::new($A::NameProperty, 'Write your prompt to Claude')); if ($box) { break }
}
$g = New-Object StopHatch -ArgumentList 'slow test', 5000, $true
$g.Watch($box, $root, [IntPtr]$root.Current.NativeWindowHandle)
for ($i = 0; $i -lt 100 -and $g.State -ne 'closed'; $i++) { Start-Sleep -Milliseconds 100 }
Set-Content "$PSScriptRoot\ready" 1
$all = @{}; for ($i = 0; $i -lt 400; $i++) { Start-Sleep -Milliseconds 10; $all[$g.State] = 1 }
@($all.Keys) -join '+'
""" % self.standin.pid, encoding="ascii")
        run = subprocess.Popen(PS + ["-File", str(self.tmp / "slow.ps1")], stdout=subprocess.PIPE, text=True, creationflags=NO_WINDOW)
        self.wait((self.tmp / "ready").exists, 60, "no glass")
        for n, verb in enumerate(["stopgone", "stopback"] * 4):      # gone for about 0.16 s each time
            (self.tmp / "cmd.txt").write_text("%d %s" % (n, verb), encoding="utf-8")
            time.sleep(0.8 if n % 2 else 0.16)
        self.assertEqual(run.communicate(timeout=60)[0].strip(), "closed")
