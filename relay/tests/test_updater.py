"""One-click updates (relay\\updater.py, the pack version only). A throwaway key and a fake /update on 127.0.0.1: no real
service, key, PIN or pack. Everything is written in temp folders; the installer is a stand-in that only records its call."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

RELAY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RELAY))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(RELAY / "hooks"))

import activation_fakes as fakes  # noqa: E402
import turn_done_hook  # noqa: E402
import updater  # noqa: E402

# These tests are about the Windows pack (RelayPack, Install-Relay.ps1, no platform in the description), so they run as
# Windows on every system, a Mac included. The Mac pack's update path is tested in relay-pack/tests/test_mac_pack.py.
_AS_WINDOWS = mock.patch.object(updater, "PLATFORM", "windows")


def setUpModule():
    _AS_WINDOWS.start()


def tearDownModule():
    _AS_WINDOWS.stop()

ACT = updater.activation          # the module the updater itself uses
OLD, NEW = "20261120.100000", "20261128.173012"
NOTES = "Cache switch warning\nA button for when you did not like an answer"


def pack_zip(version=NEW, extra=None, skip=(), **label):
    files = {
        "RelayPack/Install-Relay.ps1": "# installer",
        "RelayPack/Relay/server.py": "# server",
        "RelayPack/Relay/activation.py": "# activation",
        "RelayPack/Relay/activation_policy.json": "{}",
        "RelayPack/Relay/updater.py": "# updater",
        "RelayPack/Relay/pack_version.json": json.dumps({"version": version, **label}),
        **(extra or {}),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            if name not in skip:
                z.writestr(name, text)
    return buf.getvalue()


def manifest(key, packed, version=NEW, notes=NOTES, **changes):
    body = {"v": 1, "kind": "pack", "version": version, "sha256": hashlib.sha256(packed).hexdigest(), "notes": notes,
            **changes}
    return key.signed(body)


class Service:
    """A fake /update. `answer` can be replaced by a function (body) -> (status, dict)."""

    def __init__(self, key, packed, **changes):
        self.requests = []
        self.answer = lambda body: (200, {"manifest": manifest(key, packed, **changes), "pack": base64.b64encode(packed).decode()})
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                service.requests.append({"path": self.path, "agent": self.headers.get("User-Agent"), "body": body})
                status, out = service.answer(body)
                data = json.dumps(out).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/activate"
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="relay-updater-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.folder = self.root / "Relay"
        self.folder.mkdir()
        self.data = self.root / "data"
        self.key = fakes.key()
        self.pc = ACT.pc_id()
        self.said: list[str] = []

    def policy(self, url="http://127.0.0.1:9/activate"):
        (self.folder / ACT.POLICY_NAME).write_text(json.dumps({**self.key.public, "url": url}), encoding="utf-8")
        return ACT.read_policy(self.folder)

    def activated(self, offered=None, state="active", label=None, **extra):
        """An activation file for this PC; with `offered`, the last signed check named that version (and `label`)."""
        self.data.mkdir(exist_ok=True)
        now = time.time()
        record = {**self.key.receipt(self.pc), "ok_at": now, "tried_at": now, "seen": now, **extra}
        if offered is not None or state != "active":
            pack = {"version": offered, **({} if label is None else {"label": label})}
            changes = {"pack": pack} if offered else {}
            record["proof"] = self.key.check_reply(self.pc, "n" * 32, state, **changes)
        (self.data / ACT.RECEIPT_NAME).write_text(json.dumps(record), encoding="utf-8")

    def installed(self, version, **label):
        (self.folder / updater.VERSION_FILE).write_text(json.dumps({"version": version, **label}), encoding="utf-8")


class VersionTests(Base):
    def test_local_version_reads_the_stamp_or_says_none(self):
        self.assertEqual(updater.local_version(self.folder), "")
        self.installed(OLD)
        self.assertEqual(updater.local_version(self.folder), OLD)
        for bad in ("not json", '{"version": 5}', '{"version": "2026-11-28"}', "[]"):
            (self.folder / updater.VERSION_FILE).write_text(bad, encoding="utf-8")
            self.assertEqual(updater.local_version(self.folder), "", bad)

    def test_newer_means_a_later_valid_stamp(self):
        self.assertTrue(updater.is_newer(NEW, OLD))
        self.assertTrue(updater.is_newer(NEW, ""))            # a pack from before stamps existed
        self.assertFalse(updater.is_newer(OLD, NEW))
        self.assertFalse(updater.is_newer(NEW, NEW))
        for junk in (None, 5, "", "20261128", "20261128.17301", "x" * 15, "20261128.173012\n"):
            self.assertFalse(updater.is_newer(junk, OLD), repr(junk))


class StatusTests(Base):
    """What the Relay window asks for."""
    def test_it_names_the_newer_version_and_says_when_it_could_not_ask(self):
        self.policy()                                     # nothing answers at this address
        self.installed(OLD, label="1.1")
        self.activated(offered=NEW, label="1.2")
        self.assertEqual(updater.status(self.folder, self.data, 0.5),
                         {"state": "ok", "version": "1.1", "newer": "1.2", "asked": False})
        self.installed(NEW, label="1.2")
        self.assertEqual(updater.status(self.folder, self.data, 0.5)["newer"], "")

    def test_a_copy_that_does_not_update_itself_and_one_not_activated(self):
        self.installed(OLD, edition="public")       # the public edition has no policy and no invite service
        self.assertEqual(updater.status(self.folder, self.data)["state"], "off")
        self.installed(OLD)                          # a friend copy whose policy file is gone (audit M3, 4 Dec 2026)
        self.assertEqual(updater.status(self.folder, self.data)["state"], "not_activated")
        self.policy()
        self.assertEqual(updater.status(self.folder, self.data, 0.5)["state"], "not_activated")


class NoticeTests(Base):
    def setUp(self):
        super().setUp()
        self.policy()
        self.installed(OLD)

    def test_a_newer_pack_gives_one_plain_line_naming_how_to_update(self):
        self.activated(offered=NEW)
        text = updater.notice(self.folder, self.data)
        self.assertIn(NEW, text)
        self.assertIn("press Update", text)
        self.assertNotIn("\n", text)
        self.assertFalse(any(c in text for c in "\u2013\u2014"), "rule 26: no dashes")

    def test_it_shows_the_label_when_there_is_a_good_one_else_the_stamp(self):
        self.activated(offered=NEW, label="1.2")
        text = updater.notice(self.folder, self.data)
        self.assertIn("(version 1.2)", text)
        self.assertNotIn(NEW, text)
        for bad in ("1", "1.2.3", "<b>", 1.2, "1.2\n"):
            self.activated(offered=NEW, label=bad)
            self.assertIn(f"(version {NEW})", updater.notice(self.folder, self.data), repr(bad))

    def test_the_label_never_decides_what_is_newer(self):
        self.installed(OLD, label="9.0")
        self.activated(offered=NEW, label="1.0")
        self.assertIsNotNone(updater.notice(self.folder, self.data))        # a later stamp, whatever the labels say
        self.installed(NEW, label="1.0")
        self.activated(offered=OLD, label="9.0")
        self.assertIsNone(updater.notice(self.folder, self.data))

    def test_nothing_to_say_when_up_to_date_older_or_unknown(self):
        for offered, mine in ((OLD, OLD), (OLD, NEW), (None, OLD)):
            self.activated(offered=offered)
            self.installed(mine)
            self.assertIsNone(updater.notice(self.folder, self.data), (offered, mine))
        self.activated()                                       # no check answer at all yet
        self.assertIsNone(updater.notice(self.folder, self.data))
        (self.data / ACT.RECEIPT_NAME).unlink()
        self.assertIsNone(updater.notice(self.folder, self.data))

    def test_an_answer_that_is_not_signed_by_the_service_or_is_cancelled_is_ignored(self):
        self.activated(offered=NEW)
        record = json.loads((self.data / ACT.RECEIPT_NAME).read_text())
        forged = fakes.key(1).check_reply(self.pc, "n" * 32, "active", pack={"version": NEW})
        (self.data / ACT.RECEIPT_NAME).write_text(json.dumps({**record, "proof": forged}), encoding="utf-8")
        self.assertIsNone(updater.notice(self.folder, self.data))
        self.activated(offered=NEW, cancelled={"payload": "x", "sig": "y"})
        self.assertIsNone(updater.notice(self.folder, self.data))
        self.activated(offered=NEW, state="cancelled")
        self.assertIsNone(updater.notice(self.folder, self.data))

    def test_no_policy_file_means_no_notice_at_all(self):
        (self.folder / ACT.POLICY_NAME).unlink()
        self.activated(offered=NEW)
        self.assertIsNone(updater.notice(self.folder, self.data))
        self.assertIsNone(updater.notice_once(self.folder, self.data))

    def test_it_is_said_once_a_day_and_at_once_for_a_still_newer_pack(self):
        self.activated(offered=NEW)
        with mock.patch.object(updater, "clock", lambda: 1000.0):
            self.assertIsNotNone(updater.notice_once(self.folder, self.data))
        with mock.patch.object(updater, "clock", lambda: 1000.0 + 3600):
            self.assertIsNone(updater.notice_once(self.folder, self.data))
        self.activated(offered="20261129.090000")
        with mock.patch.object(updater, "clock", lambda: 1000.0 + 3700):
            self.assertIn("20261129.090000", updater.notice_once(self.folder, self.data))
        with mock.patch.object(updater, "clock", lambda: 1000.0 + 3700 + 24 * 3600 + 1):
            self.assertIsNotNone(updater.notice_once(self.folder, self.data))

    @mock.patch.object(turn_done_hook, "cloud_window_note", lambda: None)     # it reads and marks the real PC
    def test_the_stop_hook_prints_it_as_a_system_message_and_nothing_otherwise(self):
        with mock.patch.object(updater, "notice_once", return_value="Relay update available (version X)."), \
                mock.patch.object(turn_done_hook, "_work", return_value=0), mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(turn_done_hook.main(), 0)
        self.assertEqual(json.loads(out.getvalue()), {"systemMessage": "Relay update available (version X)."})
        with mock.patch.object(updater, "notice_once", return_value=None), mock.patch.object(turn_done_hook, "_work", return_value=0), \
                mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(turn_done_hook.main(), 0)
        self.assertEqual(out.getvalue(), "")
        with mock.patch.object(updater, "notice_once", side_effect=RuntimeError("boom")), \
                mock.patch.object(turn_done_hook, "_work", return_value=0), mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(turn_done_hook.main(), 0)           # a broken notice never breaks the hook
        self.assertEqual(out.getvalue(), "")


class VerifyTests(Base):
    def setUp(self):
        super().setUp()
        self.policy_ = self.policy()
        self.packed = pack_zip()

    def reply(self, **changes):
        return {"manifest": manifest(self.key, self.packed, **changes), "pack": base64.b64encode(self.packed).decode()}

    def test_a_signed_matching_pack_is_accepted(self):
        body, packed = updater.verify_reply(self.policy_, self.reply())
        self.assertEqual((body["version"], body["notes"], packed), (NEW, NOTES, self.packed))

    def test_everything_else_is_refused_and_nothing_is_run(self):
        good = self.reply()
        forged = {"manifest": fakes.key(1).signed(json.loads(good["manifest"]["payload"])), "pack": good["pack"]}
        wrong_kind = {"manifest": self.key.receipt(self.pc), "pack": good["pack"]}      # an activation answer is not a pack
        tampered = {"manifest": good["manifest"], "pack": base64.b64encode(self.packed + b"x").decode()}
        edited = {"manifest": {"payload": good["manifest"]["payload"].replace(NEW, "20300101.000000"),
                               "sig": good["manifest"]["sig"]}, "pack": good["pack"]}
        cases = {
            "signed by someone else": forged, "an activation answer": wrong_kind, "pack bytes changed": tampered,
            "description edited after signing": edited, "no manifest": {"pack": good["pack"]}, "not a dict": [],
            "bad base64": {"manifest": good["manifest"], "pack": "***"}, "no pack": {"manifest": good["manifest"]},
            "bad version": self.reply(version="2026-11-28"), "bad checksum text": self.reply(sha256="abc"),
            "notes not text": self.reply(notes=5), "notes too long": self.reply(notes="x" * 901),
            "wrong v": self.reply(v=2), "wrong kind": self.reply(kind="check"),
        }
        for name, reply in cases.items():
            with self.subTest(name), self.assertRaises(updater.UpdateError):
                updater.verify_reply(self.policy_, reply)

    def test_a_checksum_mismatch_says_it_was_damaged(self):
        with self.assertRaisesRegex(updater.UpdateError, "checksum"):
            updater.verify_reply(self.policy_, {"manifest": manifest(self.key, self.packed),
                                                "pack": base64.b64encode(self.packed + b"x").decode()})


class UnpackTests(Base):
    def unpack(self, packed, version=NEW):
        dest = self.root / "out"
        dest.mkdir(exist_ok=True)
        return updater.unpack(packed, dest, version)

    def test_a_good_pack_is_written_where_the_installer_expects_it(self):
        pack = self.unpack(pack_zip(extra={"RelayPack/Extras/agents/a.md": "x"}))
        self.assertTrue((pack / "Install-Relay.ps1").is_file())
        self.assertTrue((pack / "Relay" / "server.py").is_file())
        self.assertTrue((pack / "Extras" / "agents" / "a.md").is_file())

    def test_names_that_climb_out_or_are_absolute_are_refused_and_nothing_lands_outside(self):
        for name in ("RelayPack/../evil.txt", "RelayPack/Relay/../../evil.txt", "/evil.txt", "evil.txt", "Other/x.py",
                     "RelayPack\\..\\evil.txt", "C:/path/to/evil.txt", "RelayPack/C:evil.txt", "RelayPack//x", "RelayPack/./x",
                     "RelayPack/Relay/server.py."):
            with self.subTest(name), self.assertRaises(updater.UpdateError):
                self.unpack(pack_zip(extra={name: "bad"}))
            self.assertFalse((self.root / "evil.txt").exists())
            self.assertFalse((self.root.parent / "evil.txt").exists())

    def test_a_pack_that_is_odd_is_refused(self):
        with self.assertRaises(updater.UpdateError):
            self.unpack(b"not a zip")
        with self.assertRaisesRegex(updater.UpdateError, "missing"):
            self.unpack(pack_zip(skip=("RelayPack/Relay/updater.py",)))
        with self.assertRaisesRegex(updater.UpdateError, "does not match"):
            self.unpack(pack_zip(version=OLD))
        with mock.patch.object(updater, "MAX_FILES", 3), self.assertRaisesRegex(updater.UpdateError, "odd shape"):
            self.unpack(pack_zip())
        with mock.patch.object(updater, "MAX_UNPACKED", 10), self.assertRaisesRegex(updater.UpdateError, "odd shape"):
            self.unpack(pack_zip())


class RunUpdateTests(Base):
    def setUp(self):
        super().setUp()
        self.packed = pack_zip()
        self.service = Service(self.key, self.packed)
        self.addCleanup(self.service.close)
        self.policy(self.service.url)
        self.activated(offered=NEW)
        self.installed(OLD)
        self.calls = []
        self.code = 0

    def installer(self, pack, target):
        self.calls.append({"pack": pack, "target": target, "files": sorted(p.name for p in (pack / "Relay").iterdir()),
                           "alive": (pack / "Install-Relay.ps1").is_file()})
        return self.code

    def run_it(self, **kw):
        self.said = []
        return updater.run_update(self.folder, self.data, say=lambda t="": self.said.append(t), installer=self.installer,
                                  timeout=5, **kw)

    def text(self):
        return "\n".join(self.said)

    def test_an_activated_pc_updates_with_no_pin_and_is_told_what_changed(self):
        self.assertEqual(self.run_it(), 0, self.text())
        [call] = self.calls
        self.assertEqual(call["target"], self.folder)
        self.assertTrue(call["alive"])
        self.assertIn("server.py", call["files"])
        self.assertFalse(call["pack"].exists(), "the temporary folder is gone afterwards")
        self.assertIn(f"Relay is now on version {NEW}", self.text())
        self.assertIn("Cache switch warning", self.text())
        self.assertIn("A button for when you did not like an answer", self.text())
        # The extension line now comes from the installer (ext_version.py: reloaded by itself, or a message box with
        # the steps), so the updater no longer prints its own generic reload line (4 Dec 2026).
        self.assertNotIn("reload arrow", self.text())
        self.assertNotIn("PIN", self.text())

    def test_a_program_still_sitting_in_the_temporary_folder_does_not_turn_a_good_update_into_an_error(self):
        def installer(pack, target):
            sitting = subprocess.Popen([sys.executable, "-c", "input()"], cwd=str(pack), stdin=subprocess.PIPE)
            self.addCleanup(shutil.rmtree, pack.parent, ignore_errors=True)     # runs last, once nothing holds it
            self.addCleanup(sitting.wait)
            self.addCleanup(sitting.kill)
            self.addCleanup(sitting.stdin.close)
            time.sleep(0.5)
            return 0
        self.installer = installer
        self.assertEqual(self.run_it(), 0, self.text())
        self.assertIn(f"Relay is now on version {NEW}", self.text())

    def serve(self, label):
        packed = pack_zip(label=label)
        self.service.answer = lambda body: (200, {"manifest": manifest(self.key, packed, label=label),
                                                  "pack": base64.b64encode(packed).decode()})

    def test_every_version_it_says_is_the_label_when_known(self):
        self.installed(OLD, label="1.1")
        self.serve("1.2")
        self.assertEqual(self.run_it(), 0, self.text())
        for line in ("(you have version 1.1)", "Checked: version 1.2 is signed", "Relay is now on version 1.2."):
            self.assertIn(line, self.text())
        self.installed(NEW, label="1.2")
        self.assertEqual(self.run_it(), 0)
        self.assertIn("You already have the newest Relay (version 1.2).", self.text())
        self.assertNotIn(NEW, self.text())

    def test_an_installed_pack_with_no_label_is_named_by_its_stamp(self):
        self.serve("1.0")
        self.assertEqual(self.run_it(), 0, self.text())
        self.assertIn(f"(you have version {OLD})", self.text())
        self.assertIn("Relay is now on version 1.0.", self.text())

    def test_the_request_carries_only_the_invite_and_this_pcs_hash(self):
        self.run_it()
        [req] = self.service.requests
        self.assertEqual(req["path"], "/update")
        self.assertEqual(req["agent"], "Relay-Update/1")
        self.assertEqual(sorted(req["body"]), ["invite", "pc"])
        self.assertEqual(req["body"]["pc"], self.pc)
        self.assertEqual(req["body"]["invite"], fakes.INVITE)

    def test_already_the_newest_changes_nothing_unless_asked(self):
        self.installed(NEW)
        self.assertEqual(self.run_it(), 0)
        self.assertEqual(self.calls, [])
        self.assertIn("already have the newest", self.text())
        self.assertEqual(self.run_it(again=True), 0)
        self.assertEqual(len(self.calls), 1)

    def test_an_older_pack_from_the_service_never_replaces_a_newer_one(self):
        self.installed("20270101.000000")
        self.assertEqual(self.run_it(), 0)
        self.assertEqual(self.calls, [])

    def test_a_pack_from_before_stamps_existed_is_updated(self):
        (self.folder / updater.VERSION_FILE).unlink()
        self.assertEqual(self.run_it(), 0, self.text())
        self.assertEqual(len(self.calls), 1)

    def test_a_cancelled_or_not_activated_pc_cannot_update_and_asks_nothing(self):
        self.activated(offered=NEW, cancelled={"payload": "x", "sig": "y"})
        self.assertEqual(self.run_it(), 1)
        self.assertIn("cancelled", self.text())
        (self.data / ACT.RECEIPT_NAME).unlink()
        self.assertEqual(self.run_it(), 1)
        self.assertIn("not activated", self.text())
        self.assertEqual((self.calls, self.service.requests), ([], []))

    def test_the_service_refusing_is_shown_in_its_own_words_and_nothing_is_installed(self):
        words = "Updates are only for a PC with a valid invite. If your access was switched off, ask the person who invited you."
        self.service.answer = lambda body: (403, {"error": words})
        self.assertEqual(self.run_it(), 1)
        self.assertIn(words, self.text())
        self.assertEqual(self.calls, [])

    def test_no_network_is_said_plainly(self):
        self.service.close()
        self.assertEqual(self.run_it(), 1)
        self.assertIn("Could not reach the update service", self.text())
        self.assertEqual(self.calls, [])

    def test_a_pack_the_owner_did_not_sign_is_never_run(self):
        self.service.answer = lambda body: (200, {"manifest": manifest(fakes.key(1), self.packed),
                                                  "pack": base64.b64encode(self.packed).decode()})
        self.assertEqual(self.run_it(), 1)
        self.assertIn("not signed", self.text())
        evil = pack_zip(extra={"RelayPack/Relay/evil.py": "import os"})
        self.service.answer = lambda body: (200, {"manifest": manifest(self.key, self.packed),
                                                  "pack": base64.b64encode(evil).decode()})
        self.assertEqual(self.run_it(), 1)
        self.assertIn("checksum", self.text())
        self.assertEqual(self.calls, [])

    def test_an_installer_that_fails_is_reported_and_not_hidden(self):
        self.code = 1
        self.assertEqual(self.run_it(), 1)
        self.assertIn("did not finish", self.text())
        self.assertNotIn("Relay is now on version", self.text())

    def test_a_second_update_at_the_same_time_is_refused_and_an_old_lock_is_ignored(self):
        self.data.mkdir(exist_ok=True)
        lock = self.data / updater.LOCK_FILE
        lock.write_text("x")
        self.assertEqual(self.run_it(), 1)
        self.assertIn("already running", self.text())
        old = time.time() - 3 * 3600
        import os
        os.utime(lock, (old, old))
        self.assertEqual(self.run_it(), 0, self.text())
        self.assertFalse(lock.exists(), "the lock is removed afterwards")

    def test_a_copy_with_no_policy_file_has_nothing_to_update_from(self):
        """Since 4 Dec 2026 (audit M3) only a copy that is not a friend copy says so; a friend copy whose policy file
        was deleted is told it is not activated (tests/test_friend_copy.py)."""
        (self.folder / ACT.POLICY_NAME).unlink()
        (self.folder / updater.VERSION_FILE).unlink(missing_ok=True)
        self.assertEqual(self.run_it(), 1)
        self.assertIn("does not use the invite service", self.text())

    def test_every_line_it_says_is_free_of_dashes(self):
        self.run_it()
        self.service.answer = lambda body: (403, {"error": "No."})
        self.run_it()
        self.assertFalse(any(c in self.text() for c in "\u2013\u2014"))


class CommandTests(unittest.TestCase):
    def test_it_runs_isolated_and_a_copy_without_a_policy_file_is_told_so(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            for name in ("updater.py", "activation.py"):
                shutil.copy(RELAY / name, folder / name)
            run = subprocess.run([sys.executable, "-I", str(folder / "updater.py"), "--data", str(folder / "data")],
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 1, run.stderr)
            self.assertIn("nothing to update", run.stdout)

    def test_the_cmd_file_exists_where_the_pack_builds_it_from(self):
        cmd = RELAY.parent / "relay-pack" / "src" / "Update-Relay.cmd"
        if not (RELAY.parent / "relay-pack" / "build_pack.py").is_file():
            self.skipTest("no pack builder next to this relay folder (the public copy leaves it out)")
        self.assertTrue(cmd.is_file())
        text = cmd.read_text(encoding="ascii")
        self.assertIn("updater.py", text)
        self.assertIn("pythonw.path", text)


if __name__ == "__main__":
    unittest.main()
