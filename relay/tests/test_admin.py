r"""Admin mode (relay\admin.py, rule 288). A throwaway key and a fake service on 127.0.0.1: no real invite, password or
download. Everything is in temp folders."""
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
INSTALLER = RELAY.parent / "relay-pack" / "src" / "Install-Relay.ps1"
sys.path.insert(0, str(RELAY))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import activation_fakes as fakes  # noqa: E402
import activation  # noqa: E402
import admin  # noqa: E402
import daily_savings  # noqa: E402
import offload_plan  # noqa: E402
import shared_learning  # noqa: E402
import updater  # noqa: E402

ACT = admin.activation
PASSWORD = "correct horse battery"
_AS_WINDOWS = mock.patch.object(updater, "PLATFORM", "windows")


def setUpModule():
    _AS_WINDOWS.start()


def tearDownModule():
    _AS_WINDOWS.stop()


def extras_zip(files=None, extra_names=()):
    files = files if files is not None else {"one.py": "new one", "context/style.md": "my style"}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr("RelayExtras/" + name, text)
        for name in extra_names:
            z.writestr(name, "bad")
        z.writestr("RelayExtras/admin_extras.json",
                   json.dumps({"version": "20261231.120000", "parts": {"Part A": list(files)}, "link": "https://example.invalid/s"}))
    return buf.getvalue()


def answer(key, packed, kind="extras", **changes):
    body = {"v": 1, "kind": kind, "version": "20261231.120000", "sha256": hashlib.sha256(packed).hexdigest(), "notes": "",
            "size": len(packed), **changes}
    return {"manifest": key.signed(body), "pack": base64.b64encode(packed).decode()}


class Service:
    """Fake /extras and /update. routes[path] is a dict to answer, or bytes: a reply cut off half way."""

    def __init__(self):
        self.asked, self.routes = [], {}
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                service.asked.append(self.path)
                out = service.routes.get(self.path, {})
                cut = isinstance(out, bytes)
                data = out if cut else json.dumps(out).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data) * (2 if cut else 1)))
                self.end_headers()
                self.wfile.write(data)
                self.close_connection = True

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/activate"
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class AdminTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="relay-admin-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.folder, self.data = self.root / "Relay", self.root / "data"
        (self.folder / "context").mkdir(parents=True)
        self.data.mkdir()
        (self.folder / "context" / "style.md").write_text("pack style", encoding="utf-8")
        self.key = fakes.key()
        self.service = Service()
        self.addCleanup(self.service.close)
        (self.folder / ACT.POLICY_NAME).write_text(json.dumps({**self.key.public, "url": self.service.url}), encoding="utf-8")
        self.packed = extras_zip()
        self.service.routes["/extras"] = answer(self.key, self.packed)
        self.invite(owner=True)
        self.said = []
        self.now = 1_000_000.0
        for target, name, value in ((admin, "clock", lambda: self.now), (admin, "ROUNDS", 1000)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def invite(self, **mark):
        pc, now = ACT.pc_id(), time.time()
        record = {**self.key.receipt(pc), "ok_at": now, "tried_at": now, "seen": now,
                  "proof": self.key.check_reply(pc, "n" * 32, **mark)}
        (self.data / ACT.RECEIPT_NAME).write_text(json.dumps(record), encoding="utf-8")

    def unlock(self, password=PASSWORD, confirm=PASSWORD):
        return admin.unlock(password, confirm, self.folder, self.data, say=self.said.append)

    def read(self, rel):
        path = self.folder / rel
        return path.read_text(encoding="utf-8") if path.is_file() else None

    def assert_untouched(self):
        self.assertEqual((self.read("one.py"), self.read("context/style.md")), (None, "pack style"))
        self.assertFalse(admin.view(self.folder, self.data)["on"])
        self.assertEqual([p.name for p in self.folder.glob("admin-new-*")], [])

    def test_only_the_owners_signed_mark_opens_it(self):
        for mark in ({}, {"owner": "true"}, {"owner": True, "state": "cancelled"}):
            self.invite(**mark)
            self.assertIsNone(admin.view(self.folder, self.data), mark)
            self.assertEqual(self.unlock(), 1, mark)
        # a flag written beside the signed answer counts for nothing
        self.invite()
        record = json.loads((self.data / ACT.RECEIPT_NAME).read_text(encoding="utf-8"))
        (self.data / ACT.RECEIPT_NAME).write_text(json.dumps({**record, "owner": True}), encoding="utf-8")
        self.assertIsNone(admin.view(self.folder, self.data))
        self.assertEqual(self.service.asked, [])
        self.assertFalse((self.data / admin.STATE).exists())
        self.assertNotIn("admin", updater.status(self.folder, self.data, 0.5))

    def test_the_owner_sees_it_in_the_status(self):
        self.assertEqual(updater.status(self.folder, self.data, 0.5)["admin"],
                         {"password": False, "on": False, "parts": [], "link": ""})

    def test_the_password_is_chosen_twice_and_never_stored_as_typed(self):
        self.assertEqual(self.unlock("short", "short"), 2)
        self.assertEqual(self.unlock(PASSWORD, PASSWORD + "x"), 2)
        self.assertFalse((self.data / admin.STATE).exists())
        self.assertEqual(self.unlock(), 0)
        kept = (self.data / admin.STATE).read_bytes()
        self.assertNotIn(PASSWORD.encode(), kept)
        if sys.platform == "win32":
            self.assertGreater(len(json.loads(kept)["secret"]), 96)     # locked by Windows, so longer than salt and hash

    def test_three_wrong_tries_then_a_wait_that_grows_and_stays(self):
        self.assertEqual(admin.check_password(self.data, PASSWORD, PASSWORD), "")
        self.assertEqual(admin.check_password(self.data, "no"), "Wrong password.")
        self.assertEqual(admin.check_password(self.data, "no"), "Wrong password.")
        self.assertEqual(admin.check_password(self.data, "no"), "Wrong password. Wait 30 seconds, then try again.")
        for wait in (60, 300, 900, 900):
            # everything is on disk, so a restart changes nothing; even the right password waits
            self.assertIn("Too many wrong tries.", admin.check_password(self.data, PASSWORD))
            self.now = json.loads((self.data / admin.STATE).read_text())["until"] + 1
            self.assertIn("Wrong password.", admin.check_password(self.data, "no"))
            self.assertEqual(json.loads((self.data / admin.STATE).read_text())["until"], self.now + wait)
        self.now += 901
        self.assertEqual(admin.check_password(self.data, PASSWORD), "")
        self.assertEqual(admin.check_password(self.data, "no"), "Wrong password.")    # the count starts again

    def test_the_right_password_downloads_once_and_off_puts_the_pack_back(self):
        self.assertEqual(self.unlock(), 0)
        self.assertEqual((self.read("one.py"), self.read("context/style.md")), ("new one", "my style"))
        self.assertIn("##100", self.said)
        self.assertEqual(self.said[-1], "Admin mode is on.")
        self.assertEqual(admin.view(self.folder, self.data),
                         {"password": True, "on": True, "parts": [{"name": "Part A", "on": True}],
                          "link": "https://example.invalid/s"})
        self.assertEqual(self.unlock(confirm=""), 0)
        self.assertEqual(self.service.asked, ["/extras"])
        self.assertEqual(admin.off(self.folder, self.data, say=self.said.append), 0)
        self.assert_untouched()
        self.assertTrue(admin.view(self.folder, self.data)["password"])
        self.assertEqual([p.name for p in self.folder.glob("admin-new-*")], [])

    def test_a_cut_download_starts_again_and_leaves_the_old_state(self):
        self.service.routes["/extras"] = json.dumps(answer(self.key, self.packed)).encode()[:100]
        self.assertEqual(self.unlock(), 3)
        self.assertEqual(self.service.asked, ["/extras"] * 3)
        self.assert_untouched()
        self.service.routes["/extras"] = answer(self.key, self.packed)     # Try again
        self.assertEqual(self.unlock(confirm=""), 0)
        self.assertEqual(self.read("one.py"), "new one")

    def test_a_bad_signature_size_kind_or_sha_installs_nothing(self):
        other = fakes.key(1)
        for bad in (answer(other, self.packed), answer(self.key, self.packed, size=1),
                    answer(self.key, self.packed, kind="pack"), answer(self.key, self.packed, sha256="0" * 64)):
            self.service.routes["/extras"] = bad
            self.assertEqual(self.unlock(), 3)
            self.assert_untouched()

    def test_a_path_outside_the_folder_installs_nothing(self):
        for name in ("RelayExtras/../../escape.py", "other/escape.py", "/escape.py"):
            self.service.routes["/extras"] = answer(self.key, extras_zip(extra_names=[name]))
            self.assertEqual(self.unlock(), 3, name)
            self.assert_untouched()
        self.assertEqual(list(self.root.rglob("escape.py")), [])

    def test_a_normal_update_puts_the_extras_back_over_the_new_pack(self):
        self.assertEqual(self.unlock(), 0)
        files = {"RelayPack/Install-Relay.ps1": "#", "RelayPack/Relay/server.py": "#", "RelayPack/Relay/activation.py": "#",
                 "RelayPack/Relay/activation_policy.json": "{}", "RelayPack/Relay/updater.py": "#",
                 "RelayPack/Relay/pack_version.json": json.dumps({"version": "20261231.130000"})}
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name, text in files.items():
                z.writestr(name, text)
        self.service.routes["/update"] = answer(self.key, buf.getvalue(), kind="pack", version="20261231.130000")

        def installer(pack, target):
            (target / "context" / "style.md").write_text("newer pack style", encoding="utf-8")
            return 0

        self.assertEqual(updater.run_update(self.folder, self.data, say=lambda text="": self.said.append(text), installer=installer), 0)
        self.assertIn("Your admin files are up to date.", self.said)
        self.assertEqual(self.read("context/style.md"), "my style")
        self.service.routes["/extras"] = {}
        self.assertIn("old ones stay", admin.refresh(self.folder, self.data))
        self.assertEqual(self.read("one.py"), "new one")
        admin.off(self.folder, self.data, say=self.said.append)
        self.assertEqual(self.read("context/style.md"), "newer pack style")

    def test_the_command_reads_the_password_from_standard_input(self):
        for name in ("admin.py", "updater.py", "activation.py"):
            shutil.copy(RELAY / name, self.folder / name)
        if sys.platform == "darwin":      # the child is a real Mac Relay: _AS_WINDOWS does not reach it
            self.service.routes["/extras"] = answer(self.key, self.packed, platform="mac")
        log = self.root / "log.txt"
        typed = ("\ufeff" + PASSWORD + "\n" + PASSWORD + "\n").encode("utf-8")      # PowerShell may send the mark first
        p = subprocess.run([sys.executable, "-I", str(self.folder / "admin.py"), "unlock", "--data", str(self.data),
                            "--log", str(log)], input=typed, capture_output=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(log.read_text(encoding="utf-8").splitlines()[-1], "Admin mode is on.")
        self.assertNotIn(PASSWORD, log.read_text(encoding="utf-8"))
        self.assertEqual(self.read("one.py"), "new one")

    # ---- the owner's own PC on an installed copy (31 Dec 2026)

    def installed(self):
        """This folder as an installed pack: the policy built into both copies of activation.py."""
        policy = json.loads((self.folder / ACT.POLICY_NAME).read_text(encoding="utf-8"))
        for module in (ACT, activation):
            for name, value in (("PACKED_POLICY", policy), ("HERE", self.folder)):
                patch = mock.patch.object(module, name, value)
                patch.start()
                self.addCleanup(patch.stop)
        for patch in (mock.patch.dict("os.environ", {"RELAY_DATA_DIR": str(self.data)}),
                      mock.patch.object(offload_plan, "OWNER_BUILD", True)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_owners_copy_needs_admin_mode_and_the_signed_mark(self):
        self.installed()
        self.assertFalse(offload_plan.owners_copy(self.folder))           # his PC, admin mode not on yet
        self.assertEqual(self.unlock(), 0)
        self.assertTrue(offload_plan.owners_copy(self.folder))
        with mock.patch.object(offload_plan, "OWNER_BUILD", False):       # the public copy
            self.assertFalse(offload_plan.owners_copy(self.folder))
        for mark in ({}, {"owner": "true"}, {"owner": True, "state": "cancelled"}):
            self.invite(**mark)                                           # a friend who wrote "on" into admin.json
            self.assertFalse(offload_plan.owners_copy(self.folder), mark)

    def test_a_friends_own_key_does_not_make_the_owners_copy(self):
        self.installed()
        self.assertEqual(self.unlock(), 0)
        with mock.patch.object(ACT, "PACKED_POLICY", {**fakes.key().public, "e": 65537, "url": "https://x.invalid"}):
            self.assertFalse(offload_plan.owners_copy(self.folder))       # the policy file is not the pack's
        (self.folder / "pack_version.json").write_text('{"version": "20261231.120000", "edition": "public"}', encoding="utf-8")
        with mock.patch.object(ACT, "PACKED_POLICY", None), mock.patch.object(activation, "PACKED_POLICY", None):
            self.assertFalse(offload_plan.owners_copy(self.folder))       # a public pack: no built-in key to hold on to

    def test_the_owners_savings_keep_the_days_before_the_activation(self):
        self.installed()
        with mock.patch.object(daily_savings, "ROOT", self.folder), \
                mock.patch.object(daily_savings, "START", 1.0):
            self.assertEqual(daily_savings.start_time(), 1.0)
            self.invite()
            self.assertGreater(daily_savings.start_time(), 1.0)           # a friend: from the activation

    def test_the_owners_pc_has_no_friends_proof(self):
        self.installed()
        sharing = shared_learning.SharedLearning({"shared": {"enabled": True, "endpoint": self.service.url}}, data_dir=self.data,
                                                 savings_runner=lambda *a: None)
        for send in (sharing.sync_savings, sharing.sync_friend_stats):
            self.assertEqual(send(), {"status": "no_proof"})
        self.assertEqual(self.service.asked, [])
        self.invite()
        self.assertIsNotNone(sharing._proof())                            # a friend

    @unittest.skipUnless(sys.platform == "win32" and INSTALLER.is_file(), "the Windows installer's own lines")
    def test_setup_run_again_puts_the_extras_back(self):
        """The installer's own lines, with the lock it holds while it copies."""
        self.assertEqual(self.unlock(), 0)
        for name in ("admin.py", "updater.py", "activation.py"):
            shutil.copy(RELAY / name, self.folder / name)
        text = INSTALLER.read_text(encoding="ascii")
        lock = text[text.index("    if (-not $fromUpdater) {      # the updater holds"):text.index("    $tray = Join-Path $Target")]
        again = text[text.index("    # Admin mode (rule 288)"):text.index("    # ------------------------------------------------------------ 11. Start")]
        script = self.root / "part.ps1"

        def run(updating="$false"):
            script.write_text(f"""$ErrorActionPreference = 'Stop'
$Target = '{self.folder}'; $fromUpdater = {updating}; $py = @{{ Exe = '{sys.executable}' }}
function Say($t) {{ Write-Output $t }}
function Warn($t) {{ Write-Output ('WARN ' + $t) }}
function Stop-Install($t) {{ throw $t }}
{lock}
{again}
""", encoding="utf-8-sig")
            p = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                               capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual((p.returncode, p.stderr), (0, ""), p.stdout)
            return p.stdout.strip()

        data = self.folder / "data"                                       # where the installer looks
        shutil.copytree(self.data, data)
        style = self.folder / "context" / "style.md"
        style.write_text("newer pack style", encoding="utf-8")
        self.assertEqual(run("$true"), "")                                # updater.py refreshes them itself
        self.assertEqual(run(), "Your admin files are up to date.")
        self.assertEqual(self.read("context/style.md"), "my style")
        (data / admin.STATE).unlink()                                     # a friend: nothing said, nothing asked
        asked = len(self.service.asked)
        style.write_text("newer pack style", encoding="utf-8")
        self.assertEqual(run(), "")
        self.assertEqual((self.read("context/style.md"), len(self.service.asked)), ("newer pack style", asked))


if __name__ == "__main__":
    unittest.main()
