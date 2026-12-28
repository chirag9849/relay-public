"""The "a new Relay is here" notices (relay\\update_notice.py) and their routes. A throwaway key, made-up folders, a
fake notifier, a fake GitHub reply and a fake process starter: no real notification, update, window or network."""
from __future__ import annotations

import io
import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

RELAY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RELAY))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pause  # noqa: E402
import update_notice  # noqa: E402
import updater  # noqa: E402
from tests.test_server_v3 import EXT, V3Case  # noqa: E402
from tests.test_updater import NEW, NOTES, OLD, Base, Service, pack_zip  # noqa: E402

DAY = 24 * 3600


def as_platform(name):
    """Only update_notice thinks it runs elsewhere: the activation check keeps this PC's id."""
    return mock.patch.object(update_notice, "sys", mock.Mock(platform=name, executable=sys.executable))


class Shown:
    def __init__(self):
        self.all = []

    def __call__(self, title, body, launch, folder):
        self.all.append((title, body, launch))
        return True


class Friend(Base):
    """An activated friend copy on 5.3 whose last signed check named 5.4."""

    def setUp(self):
        super().setUp()
        self.policy()
        self.activated(offered=NEW, label="5.4")
        self.installed(OLD, label="5.3")
        self.shown = Shown()

    def tick(self, **kw):
        update_notice.tick(self.folder, self.data, show=self.shown, **kw)

    def later(self, seconds):
        return mock.patch.object(update_notice, "clock", lambda: time.time() + seconds)


class FriendTests(Friend):
    def test_what_there_is_to_say(self):
        self.assertEqual(update_notice.info(self.folder, self.data),
                         {"installed": "5.3", "newest": "5.4", "whats_new": [], "can_update": True, "page": "",
                          "updating": False})

    def test_the_build_stamp_decides_not_the_label(self):
        self.activated(offered=OLD, label="9.9")
        self.assertEqual(update_notice.info(self.folder, self.data)["newest"], "")
        self.tick()
        self.assertEqual(self.shown.all, [])

    def test_a_cancelled_invite_gets_nothing(self):
        self.activated(offered=NEW, state="cancelled")
        got = update_notice.info(self.folder, self.data)
        self.assertFalse(got["can_update"])
        self.tick()
        self.assertEqual(self.shown.all, [])

    def test_ready_is_said_once_a_day_per_version(self):
        self.tick()
        self.tick()
        self.assertEqual([s[0] for s in self.shown.all], ["Relay 5.4 is ready"])
        with self.later(DAY + 60):
            self.tick()
        self.assertEqual(len(self.shown.all), 2)
        self.activated(offered="20261201.000000", label="5.5")      # a newer one is said at once
        with self.later(DAY + 120):
            self.tick()
        self.assertEqual(self.shown.all[-1][0], "Relay 5.5 is ready")

    def test_click_on_windows_opens_relay_and_a_mac_is_told_where(self):
        with as_platform("win32"):
            self.tick()
        self.assertEqual(self.shown.all[0][1:], ("Click to update. It takes about a minute.", "relay-window:open"))
        with as_platform("darwin"), self.later(2 * DAY):
            self.tick()
        self.assertEqual(self.shown.all[1][1:], ("Open Relay to update. It takes about a minute.", ""))

    def test_nothing_while_paused_or_while_an_update_runs(self):
        pause.set_paused(data_dir=self.data)
        self.tick()
        pause.resume(data_dir=self.data)
        (self.data / updater.LOCK_FILE).write_text("", encoding="utf-8")
        self.tick()
        self.assertEqual(self.shown.all, [])
        self.assertTrue(update_notice.info(self.folder, self.data)["updating"])

    def test_first_start_after_an_update_says_so_once(self):
        self.activated()
        self.tick()                                   # first install: nothing
        self.tick()                                   # the same build again: nothing
        self.assertEqual(self.shown.all, [])
        self.installed(NEW, label="5.4")
        (self.data / updater.NOTES_FILE).write_text(json.dumps({"version": NEW, "whats_new": ["A Humanize button"]}),
                                                    encoding="utf-8")
        self.tick()
        self.tick()
        self.assertEqual(self.shown.all, [("Relay is updated to 5.4", "A Humanize button", "")])

    def test_updater_keeps_what_the_new_version_brought(self):
        self.installed(OLD)
        service = Service(self.key, pack_zip())
        self.addCleanup(service.close)
        self.policy(service.url)
        with mock.patch.object(updater, "PLATFORM", "windows"):
            code = updater.run_update(self.folder, self.data, say=lambda t="": None, installer=lambda p, t: 0, timeout=5)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads((self.data / updater.NOTES_FILE).read_text(encoding="utf-8")),
                         {"version": NEW, "whats_new": NOTES.split("\n")})


class OwnerCopyTests(Base):
    def test_shows_nothing_and_asks_nothing(self):
        def network(*a, **k):
            self.fail("the owner's copy must not ask anything")

        self.installed(OLD)                           # no policy, not the public edition
        update_notice.tick(self.folder, self.data, show=lambda *a: self.fail("shown"), opener=network)
        self.assertEqual(update_notice.info(self.folder, self.data)["newest"], "")


class PublicCopyTests(Base):
    PAGE = "https://github.com/someone/relay-public/releases/tag/v0.5.0"
    BODY = ("- A Humanize button: your own ChatGPT\n  rewrites an answer.\n- Update notices.\n\n"
            "Relay 5.4, build " + NEW + "\n\nSHA-256 of the files:\n\n    abc  Relay-Setup.exe\n")

    def setUp(self):
        super().setUp()
        self.installed(OLD, label="5.3-public", edition="public")
        self.asked = []
        self.shown = Shown()

    def opener(self, body, page=PAGE):
        def open_(request, timeout):
            self.asked.append(request)
            return io.BytesIO(json.dumps({"tag_name": "v0.5.0", "body": body, "html_url": page}).encode("utf-8"))
        return open_

    def tick(self, body=BODY, page=PAGE):
        update_notice.tick(self.folder, self.data, show=self.shown, opener=self.opener(body, page))

    def test_the_github_release_offers_the_download_page(self):
        self.tick()
        self.tick()
        self.assertEqual(len(self.asked), 1, "GitHub is asked once a day")
        request = self.asked[0]
        self.assertRegex(request.full_url, r"^https://api\.github\.com/repositories/\d+/releases/latest$")
        self.assertEqual(request.get_header("User-agent"), "update-check")
        self.assertIsNone(request.data)
        got = update_notice.info(self.folder, self.data)
        self.assertEqual((got["installed"], got["newest"], got["can_update"], got["page"]),
                         ("5.3", "5.4", False, self.PAGE))
        self.assertEqual(got["whats_new"],
                         ["A Humanize button: your own ChatGPT rewrites an answer.", "Update notices."])
        self.assertEqual([s[0] for s in self.shown.all], ["Relay 5.4 is ready"])

    def test_only_a_github_release_page_is_ever_opened(self):
        for page in ("https://evil.example/releases/tag/v1", "javascript:alert(1)", self.PAGE + '" onclick="x', None):
            self.asked.clear()
            (self.data / update_notice.RELEASE_FILE).unlink(missing_ok=True)
            self.tick(page=page)
            self.assertEqual(update_notice.info(self.folder, self.data)["page"], "", page)
        self.assertEqual(self.shown.all, [])

    def test_a_release_with_no_build_line_is_never_announced(self):
        self.tick("Just notes.")
        self.assertEqual(update_notice.info(self.folder, self.data)["newest"], "")
        self.assertEqual(self.shown.all, [])

    def test_no_network_breaks_nothing(self):
        def down(request, timeout):
            self.asked.append(request)
            raise OSError("no network")

        update_notice.tick(self.folder, self.data, show=self.shown, opener=down)
        update_notice.tick(self.folder, self.data, show=self.shown, opener=down)
        self.assertEqual((len(self.asked), self.shown.all), (1, []))


class NotifyTests(unittest.TestCase):
    def test_words_from_the_network_are_made_plain(self):
        nasty = 'Fix "$(calc)" `n <b>x</b> | & more \u0007\u2014 ' + "y" * 400
        lines = updater.plain_lines([nasty, "", "two", "three", "four"])
        self.assertEqual(len(lines), 3)
        self.assertLessEqual(len(lines[0]), 200)
        for bad in '"$`<>|\u0007\u2014':
            self.assertNotIn(bad, lines[0])

    def run_notify(self, platform, code=0, error=None):
        calls = []

        def run(command, **kw):
            calls.append((command, kw))
            if error:
                raise error
            return mock.Mock(returncode=code)

        with as_platform(platform):
            shown = update_notice.notify("Relay 5.4 is ready", "from the network", "", RELAY, run=run,
                                         register=lambda folder: None)
        return shown, calls

    def test_the_words_go_through_the_environment_never_the_command_line(self):
        for platform in ("win32", "darwin"):
            shown, [(command, kw)] = self.run_notify(platform)
            self.assertTrue(shown)
            self.assertNotIn("from the network", " ".join(command))
            self.assertNotIn("5.4", " ".join(command))
            self.assertEqual((kw["env"]["RELAY_NOTE_TITLE"], kw["env"]["RELAY_NOTE_BODY"]),
                             ("Relay 5.4 is ready", "from the network"))

    def test_a_notification_that_cannot_be_shown_breaks_nothing(self):
        self.assertFalse(self.run_notify("win32", code=1)[0])
        self.assertFalse(self.run_notify("win32", error=OSError("no powershell"))[0])
        self.assertEqual(self.run_notify("linux"), (False, []))


class RouteTests(V3Case, Base):
    def setUp(self):
        V3Case.setUp(self)
        Base.setUp(self)
        self.policy()
        self.activated(offered=NEW, label="5.4")
        self.installed(OLD, label="5.3")
        self.started = []
        self.httpd.data_dir = self.data
        self.httpd.update_folder = self.folder
        self.httpd.update_popen = self.popen
        self.own = f"http://127.0.0.1:{self.port}"

    def popen(self, command, **kw):
        self.started.append(command)
        return mock.Mock(poll=lambda: None)

    def get(self, headers=None):
        status, _, payload = self.call("GET", "/api/update", headers=headers)
        return status, json.loads(payload)

    def post(self, origin=None, **headers):
        return self.post_json("/api/update", None, origin=origin, headers=headers)[0]

    def test_the_page_and_the_extension_read_the_same_answer(self):
        expected = {"installed": "5.3", "newest": "5.4", "whats_new": [], "can_update": True, "page": "",
                    "updating": False}
        self.assertEqual(self.get({"Sec-Fetch-Site": "same-origin"}), (200, expected))
        self.assertEqual(self.get({"Origin": f"chrome-extension://{EXT}"}), (200, expected))
        self.assertEqual(self.get({"Origin": "https://example.com"})[0], 403)

    def test_only_the_relay_page_may_start_the_update(self):
        for origin in ("https://example.com", "http://127.0.0.1:1", f"chrome-extension://{EXT}", "null", None):
            self.assertEqual(self.post(origin), 403, origin)
        self.assertEqual(self.started, [])
        pause.set_paused(data_dir=self.data)          # his own click works while paused, as in the Relay window
        with as_platform("win32"):
            self.assertEqual(self.post(self.own), 200)
            self.assertEqual(self.post(self.own), 200)     # already running: not started twice
        [command] = self.started
        self.assertEqual(command[-3:], [str(self.folder / "updater.py"), "--data", str(self.data)])
        self.assertTrue(self.get()[1]["updating"])

    def test_a_mac_updates_in_terminal_as_its_app_does(self):
        with as_platform("darwin"):
            self.assertEqual(self.post(self.own), 200)
        self.assertEqual(self.started, [["/usr/bin/open", "-a", "Terminal",
                                         str(self.folder / "bin" / "Update Relay.command")]])

    def test_nothing_to_update_starts_nothing(self):
        self.installed(NEW)
        self.assertEqual(self.post(self.own), 409)
        self.assertEqual(self.started, [])


if __name__ == "__main__":
    unittest.main()
