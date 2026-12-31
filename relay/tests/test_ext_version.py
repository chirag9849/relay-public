"""The browser extension updates itself (4 Dec 2026): ext_version.py (the hello record, the after-update check, the
message and the box), the server's /ext_hello, and the pieces of background.js and content.js that do the reload.
The real reload in a real Chromium is tests/test_ext_reload_live.py."""
import io
import json
import os
import re
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import ext_version as ev
import server as srv

HERE = Path(__file__).resolve().parent.parent
EXT = HERE / "ext"
DAY = 24 * 3600


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.data = self.dir / "data"
        (self.dir / "ext").mkdir()
        self.set_disk("26.1204.1305.12")

    def set_disk(self, version):
        (self.dir / "ext" / "manifest.json").write_text(json.dumps({"version": version}), encoding="utf-8")

    def shown(self, surface="extension", ts=1000.0):
        self.data.mkdir(exist_ok=True)
        (self.data / ev.SHOWN_FILE).write_text(json.dumps([{"k": "x", "surface": surface, "ts": ts}]), encoding="utf-8")


class Record(Base):
    def test_a_version_is_kept_and_read_back(self):
        self.assertEqual(ev.record("26.1204.1305.12", self.data, 5.0), {"version": "26.1204.1305.12", "ts": 5.0})
        self.assertEqual(ev.read(self.data), {"version": "26.1204.1305.12", "ts": 5.0})

    def test_only_chrome_version_numbers(self):
        for bad in (None, "", "1.2.3.4.5", "1.0.0-beta", "123456.1", " 1.0", 7, "1..0", "../x"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ev.record(bad, self.data, 1.0)
        self.assertIsNone(ev.read(self.data))
        self.data.mkdir(exist_ok=True)
        (self.data / ev.STATE_FILE).write_text('{"version": "x"}', encoding="utf-8")
        self.assertIsNone(ev.read(self.data))

    def test_disk_version(self):
        self.assertEqual(ev.disk_version(self.dir / "ext"), "26.1204.1305.12")
        self.assertIsNone(ev.disk_version(self.dir / "nowhere"))
        (self.dir / "ext" / "manifest.json").write_text("{half", encoding="utf-8")
        self.assertIsNone(ev.disk_version(self.dir / "ext"))

    def test_the_source_manifest_has_a_valid_version(self):
        self.assertTrue(ev.disk_version(EXT))


class Clock:
    def __init__(self, at=1000.0):
        self.t = at
        self.slept = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s
        self.slept += s


class AfterUpdate(Base):
    def run_check(self, running=True, during=None, wait_s=150):
        c = Clock()

        def sleep(s):
            c.sleep(s)
            if during:
                during(c.t)
        return ev.after_update(self.dir, wait_s=wait_s, sleep=sleep, clock=c, running=lambda: running), c

    def test_never_used_returns_at_once(self):
        state, c = self.run_check()
        self.assertEqual((state, c.slept), ("not_used", 0))
        self.shown(surface="chat_tab")                       # a pick on another surface is not the extension
        self.assertEqual(self.run_check()[0], "not_used")

    def test_an_extension_unused_for_a_month_is_not_asked_about(self):
        ev.record("26.1101.1000.0", self.data, 1000.0 - 31 * DAY)
        self.shown(ts=1000.0 - 31 * DAY)
        self.assertEqual(self.run_check()[0], "not_used")

    def test_already_on_the_new_version(self):
        ev.record("26.1204.1305.12", self.data, 990.0)
        self.assertEqual(self.run_check()[0], "reloaded")

    def test_a_browser_that_loads_the_extension_from_another_folder_is_compared_with_that_one(self):
        other = self.dir / "other"
        other.mkdir()
        (other / "manifest.json").write_text('{"version": "26.1101.1.1"}', encoding="utf-8")
        ev.record("26.1101.1.1", self.data, 990.0)
        self.assertEqual(self.run_check(wait_s=0)[0], "needs_reload")
        (self.dir / "config.local.json").write_text(json.dumps({"extension": {"folder": str(other)}}), encoding="utf-8")
        self.assertEqual(self.run_check(wait_s=0)[0], "reloaded")

    def test_an_old_extension_cannot_reload_itself_so_no_waiting(self):
        self.shown()                                         # used, but it never said hello: from before 4 Dec 2026
        state, c = self.run_check()
        self.assertEqual((state, c.slept), ("needs_reload", 0))

    def test_a_python_cache_in_the_extension_folder_is_removed_first(self):
        ext = self.dir / "ext"
        (ext / "__pycache__").mkdir()
        (ext / "__pycache__" / "build_zip.cpython-314.pyc").write_bytes(b"x")
        (ext / "test" / "__pycache__").mkdir(parents=True)       # nested: Chromium does not mind, left alone
        (ext / "_locales").mkdir()                               # a reserved name Chromium allows: never touched
        self.run_check()                                         # not used: still cleaned, the reload needs it
        self.assertFalse((ext / "__pycache__").exists())
        self.assertTrue((ext / "test" / "__pycache__").is_dir())
        self.assertTrue((ext / "_locales").is_dir())
        self.assertEqual(ev.clear_reserved(ext), [])

    def test_closed_browser(self):
        self.shown()
        self.assertEqual(self.run_check(running=False)[0], "browser_closed")
        self.assertEqual(self.run_check(running=None)[0], "needs_reload")   # cannot tell: treated as running

    def test_waits_for_the_new_hello(self):
        ev.record("26.1201.900.0", self.data, 990.0)

        def hello(t):
            if t >= 1040:
                ev.record("26.1204.1305.12", self.data, t)
        state, c = self.run_check(during=hello)
        self.assertEqual(state, "reloaded")
        self.assertLess(c.slept, 50)

    def test_no_hello_in_time(self):
        ev.record("26.1201.900.0", self.data, 990.0)
        state, c = self.run_check(wait_s=20)
        self.assertEqual(state, "needs_reload")
        self.assertGreaterEqual(c.slept, 20)

    def test_no_manifest_on_disk(self):
        (self.dir / "ext" / "manifest.json").unlink()
        self.assertEqual(self.run_check()[0], "unknown")


class Report(unittest.TestCase):
    def lines(self, state, tty=False):
        out, boxes = [], []
        ev.report(state, out=out.append, tty=tty, show=boxes.append)
        return out, boxes

    def test_needs_reload_shows_the_box_and_a_marked_line(self):
        out, boxes = self.lines("needs_reload")
        self.assertEqual(out[0], "EXTENSION: needs_reload")
        self.assertIn("ACTION NEEDED", out[1])
        self.assertEqual(len(boxes), 1)
        for word in ("brave://extensions", "Relay model picker", "reload arrow", "Developer mode", "claude.ai"):
            self.assertIn(word, boxes[0])

    def test_red_only_on_a_terminal(self):
        self.assertNotIn("\033[", "".join(self.lines("needs_reload")[0]))
        self.assertIn("\033[1;31m", self.lines("needs_reload", tty=True)[0][1])
        self.assertNotIn("\033[", "".join(self.lines("reloaded", tty=True)[0]))

    def test_other_states_show_no_box(self):
        for state in ("reloaded", "browser_closed", "not_used", "unknown"):
            out, boxes = self.lines(state)
            self.assertEqual((out[0], boxes), ("EXTENSION: " + state, []))
        self.assertEqual(self.lines("not_used")[0], ["EXTENSION: not_used"])     # nothing else for people without it

    def test_no_em_dash_in_what_people_read(self):
        for text in [ev.STEPS, ev.TITLE] + list(ev.SAY.values()):
            self.assertNotIn("—", text)

    def test_the_box_is_off_in_tests(self):
        self.assertEqual(os.environ.get("RELAY_NO_POPUP"), "1")
        ran = []
        self.assertFalse(ev.popup("x", platform="mac", run=lambda *a, **k: ran.append(a)))
        self.assertEqual(ran, [])

    def test_the_mac_dialog_gets_the_text_as_an_argument(self):
        ran = []
        with mock.patch.dict(os.environ, {"RELAY_NO_POPUP": ""}):
            self.assertTrue(ev.popup('say "hi" & quit', platform="mac", run=lambda cmd, **k: ran.append(cmd)))
        cmd = ran[0]
        self.assertEqual(cmd[0], "/usr/bin/osascript")
        self.assertEqual(cmd[-2:], ['say "hi" & quit', ev.TITLE])         # never pasted into the script itself
        self.assertNotIn("hi", " ".join(cmd[:-2]))


class Browsers(unittest.TestCase):
    def run_with(self, text):
        return lambda *a, **k: mock.Mock(stdout=text)

    def test_windows_task_list(self):
        listed = '"System Idle Process","0","Services","0","8 K"\n"brave.exe","4242","Console","1","200,000 K"\n'
        self.assertTrue(ev.browser_running("windows", self.run_with(listed)))
        self.assertFalse(ev.browser_running("windows", self.run_with('"notbrave.exe.log","1","x","1","1 K"\n')))
        self.assertFalse(ev.browser_running("windows", self.run_with("")))

    def test_mac_process_list(self):
        ps = "/sbin/launchd\n/Applications/Brave Browser.app/Contents/MacOS/Brave Browser\n"
        self.assertTrue(ev.browser_running("mac", self.run_with(ps)))
        helper = "/Applications/Brave Browser.app/Contents/Frameworks/x/Brave Browser Helper (Renderer)\n"
        self.assertFalse(ev.browser_running("mac", self.run_with(helper)))

    def test_cannot_tell(self):
        def broken(*a, **k):
            raise OSError("no tasklist")
        self.assertIsNone(ev.browser_running("windows", broken))
        self.assertIsNone(ev.browser_running("other", self.run_with("brave.exe")))


class Cli(Base):
    def test_the_installer_call_prints_the_marker_and_never_fails(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(ev.main(["--after-update", "--target", str(self.dir), "--wait", "0"]), 0)
        self.assertEqual(out.getvalue().splitlines()[0], "EXTENSION: not_used")
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(ev, "after_update", side_effect=RuntimeError("boom")):
            self.assertEqual(ev.main(["--after-update", "--target", str(self.dir)]), 0)
        self.assertEqual(out.getvalue().splitlines()[0], "EXTENSION: unknown")


class Server(Base):
    def call(self, body, origin=None):
        url = f"http://127.0.0.1:{self.s.server_address[1]}/ext_hello"
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            e.close()
            return e.code, None

    def setUp(self):
        super().setUp()
        self.s = srv.make_server(mock.Mock(), "127.0.0.1", 0)
        self.s.data_dir = self.data
        self.s.clock = lambda: 500.0
        self.s.ext_id = "abcdefghijklmnopabcdefghijklmnop"
        threading.Thread(target=self.s.serve_forever, daemon=True).start()
        self.addCleanup(self.s.server_close)
        self.addCleanup(self.s.shutdown)

    def test_the_extension_says_its_version(self):
        ok = self.call({"version": "26.1204.1305.12"}, origin="chrome-extension://abcdefghijklmnopabcdefghijklmnop")
        self.assertEqual(ok, (200, {"ok": True, "version": "26.1204.1305.12"}))
        self.assertEqual(ev.read(self.data), {"version": "26.1204.1305.12", "ts": 500.0})

    def test_anything_else_is_refused(self):
        codes = [self.call(b)[0] for b in ({"version": "x"}, {}, [], {"version": ["1"]}, {"text": "hello"})]
        self.assertEqual(codes, [400] * 5)
        self.assertEqual(self.call({"version": "1.0.0"}, origin="https://claude.ai")[0], 403)
        self.assertIsNone(ev.read(self.data))

    def test_it_is_answered_while_relay_is_paused(self):
        self.assertIn("/ext_hello", srv.PAUSED_OK)


def _code(name):
    src = (EXT / name).read_text(encoding="utf-8")
    return re.sub(r"(?m)^\s*//.*$", "", src)


class ExtensionFiles(unittest.TestCase):
    def test_the_worker_reloads_only_to_a_settled_different_version(self):
        bg = _code("background.js")
        self.assertIn("chrome.runtime.getURL('manifest.json')", bg)
        self.assertIn("chrome.runtime.reload()", bg)
        self.assertIn("seen.version === disk && now - seen.at >= RELOAD_WAIT_MS", bg)
        self.assertEqual(bg.count("chrome.runtime.reload()"), 1)
        self.assertIn("postJson('/ext_hello'", bg)
        for guard in ("if (chrome.alarms)", "if (!chrome.scripting || !chrome.tabs)", "chrome.storage.session"):
            self.assertIn(guard, bg)          # it may run under an older manifest without these

    def test_it_puts_only_its_own_files_into_claude_ai_tabs(self):
        bg = _code("background.js")
        self.assertIn("chrome.tabs.query({ url: 'https://claude.ai/*' })", bg)
        self.assertIn("const PAGE_FILES = ['engine.js', 'logic.js', 'content.js', 'stopguard.js'];", bg)
        self.assertNotIn("func:", bg)                  # no code built at run time, only the extension's files
        man = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(man["content_scripts"][0]["js"], ["engine.js", "logic.js", "content.js", "stopguard.js"])

    def test_the_page_copy_retires_and_removes_foreign_chips(self):
        cs = _code("content.js")
        self.assertIn("new CustomEvent('relay-ext-retire'", cs)
        self.assertIn("chip.setAttribute('data-relay-gen', GEN)", cs)
        self.assertIn("querySelectorAll('#relay-chip,#relay-rate,", cs)     # a dislike line an older copy left (28 Dec 2026)
        self.assertIn("guard.observe(document.body, { childList: true })", cs)
        start = cs[cs.index("function start() {"):]
        start = start[:start.index("\n  }\n")]
        self.assertNotIn("setInterval(", start)            # every timer and page listener can be undone by retire()
        self.assertNotIn("window.addEventListener(", start)
        self.assertNotIn("document.addEventListener(", start)


if __name__ == "__main__":
    unittest.main()
