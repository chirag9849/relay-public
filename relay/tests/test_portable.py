"""macOS / Linux portability: file lock, Keychain key lookup, CA bundle hook, dialogs, machine id, no elevation."""
import os
import shutil
import time
import ssl
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import activation  # noqa: E402
import claude_code_update as cu  # noqa: E402
import filelock  # noqa: E402
import macos_ssl  # noqa: E402
import message_share  # noqa: E402
import pause  # noqa: E402
import relay  # noqa: E402


class FileLock(unittest.TestCase):
    def test_second_holder_is_refused_until_released(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.lock"
            with open(p, "a+b") as a, open(p, "a+b") as b:
                filelock.try_lock(a)
                with self.assertRaises(OSError):
                    filelock.try_lock(b)
                filelock.unlock(a)
                filelock.try_lock(b)
                filelock.unlock(b)

    def test_activation_lock_is_the_same_thing(self):
        with tempfile.TemporaryDirectory() as d:
            with activation._lock(Path(d)):
                with open(Path(d) / activation.LOCK_NAME, "a+b") as other:
                    with self.assertRaises(OSError):
                        activation.try_lock(other)


class NoRealKeysInTests(unittest.TestCase):
    def test_the_windows_user_environment_is_off_in_test_runs(self):
        self.assertEqual(os.environ.get("RELAY_NO_USER_ENV"), "1")
        with mock.patch.object(os, "name", "nt"):          # even on Windows the registry is not opened
            with mock.patch.dict(sys.modules, {"winreg": None}):      # importing it would raise
                self.assertIsNone(relay._windows_user_env("RELAY_ANTHROPIC_API_KEY"))

    def test_without_the_switch_the_lookup_is_unchanged(self):
        asked = []
        fake = SimpleNamespace(HKEY_CURRENT_USER=1, OpenKey=lambda *a: mock.MagicMock(),
                               QueryValueEx=lambda key, name: (asked.append(name) or " made-up-value ", 1))
        with mock.patch.object(os, "name", "nt"), mock.patch.dict(sys.modules, {"winreg": fake}), \
                mock.patch.dict(os.environ, {"RELAY_NO_USER_ENV": "0"}):
            self.assertEqual(relay._windows_user_env("SOME_NAME"), "made-up-value")
        self.assertEqual(asked, ["SOME_NAME"])


class Keychain(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def runner(cmd, **kw):
            self.calls.append(cmd)
            return SimpleNamespace(returncode=0, stdout="sk-from-keychain\n", stderr="")
        self.runner = runner
        if not hasattr(os, "getuid"):          # Windows: the macOS path names its marker file by user id
            p = mock.patch.object(os, "getuid", lambda: 0, create=True)
            p.start()
            self.addCleanup(p.stop)

    def get(self, name, platform="darwin", env=None):
        env = dict(env or {})
        if not hasattr(self, "marks"):
            self.marks = tempfile.mkdtemp()
            self.addCleanup(shutil.rmtree, self.marks, True)
        with mock.patch.object(relay, "_keychain_run", self.runner), mock.patch.object(sys, "platform", platform), \
                mock.patch.object(relay, "_windows_user_env", return_value=None), \
                mock.patch.object(relay, "KEYCHAIN_MARK_DIR", self.marks), mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop(name, None)
            os.environ.pop("RELAY_NO_KEYCHAIN", None)
            os.environ.update(env)
            return relay.get_key(name)

    def test_reads_the_keychain_on_macos_when_the_environment_has_nothing(self):
        self.assertEqual(self.get("RELAY_ANTHROPIC_API_KEY"), "sk-from-keychain")
        self.assertEqual(self.calls[0], ["security", "find-generic-password", "-s", "Relay", "-a",
                                         "RELAY_ANTHROPIC_API_KEY", "-w"])

    def test_old_anthropic_name_maps_to_the_relay_account_and_other_keys_use_their_own(self):
        self.get("ANTHROPIC_API_KEY")
        self.assertEqual(self.calls[0][5], "RELAY_ANTHROPIC_API_KEY")
        self.get("GROQ_API_KEY")
        self.assertEqual(self.calls[1][5], "GROQ_API_KEY")

    def test_environment_wins_and_the_switch_turns_it_off(self):
        self.assertEqual(self.get("GROQ_API_KEY", env={"GROQ_API_KEY": "from-env"}), "from-env")
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.get("GROQ_API_KEY", env={"RELAY_NO_KEYCHAIN": "1"}))
        self.assertEqual(self.calls, [])

    def test_not_on_other_systems_and_failures_give_none(self):
        self.assertIsNone(self.get("GROQ_API_KEY", platform="linux"))
        self.assertEqual(self.calls, [])

        def failing(cmd, **kw):
            return SimpleNamespace(returncode=44, stdout="", stderr="could not be found")
        self.runner = failing
        self.assertIsNone(self.get("GROQ_API_KEY"))

        def broken(cmd, **kw):
            raise subprocess.TimeoutExpired(cmd, 5)
        self.runner = broken
        self.assertIsNone(self.get("GROQ_API_KEY"))

    @unittest.skipIf(sys.platform == "win32", "macOS path: os.getuid")
    def test_a_keychain_that_waits_is_cut_short_and_then_skipped_for_a_while(self):
        seen = []

        def waits(cmd, **kw):
            seen.append(kw.get("timeout"))
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        self.runner = waits
        self.assertIsNone(self.get("RELAY_ANTHROPIC_API_KEY"))
        self.assertEqual(seen, [relay.KEYCHAIN_WAIT_S])
        self.assertLess(relay.KEYCHAIN_WAIT_S, 5)                      # inside Claude Code's 5 s hook limit
        self.runner = lambda cmd, **kw: seen.append("asked") or SimpleNamespace(returncode=0, stdout="sk-x\n")
        self.assertIsNone(self.get("RELAY_ANTHROPIC_API_KEY"))          # skipped: the next hook does not wait again
        self.assertEqual(seen, [relay.KEYCHAIN_WAIT_S])
        mark = next(Path(self.marks).iterdir())
        old = time.time() - relay.KEYCHAIN_SKIP_S - 5
        os.utime(mark, (old, old))
        self.assertEqual(self.get("RELAY_ANTHROPIC_API_KEY"), "sk-x")    # asked again once the pause is over


class MacCa(unittest.TestCase):
    def test_sets_the_variable_only_when_needed(self):
        with tempfile.TemporaryDirectory() as d:
            pem = Path(d) / macos_ssl.CA_NAME
            empty = ssl.DefaultVerifyPaths(None, None, "X", "/nonexistent", "Y", "/nonexistent")
            with mock.patch.dict(os.environ, {}, clear=False), mock.patch("ssl.get_default_verify_paths", return_value=empty):
                os.environ.pop("SSL_CERT_FILE", None)
                self.assertFalse(macos_ssl.ensure_ca(d, "linux"))
                self.assertFalse(macos_ssl.ensure_ca(d, "darwin"))        # no pem yet
                pem.write_text("x")
                self.assertTrue(macos_ssl.ensure_ca(d, "darwin"))
                self.assertEqual(os.environ["SSL_CERT_FILE"], str(pem))
                self.assertFalse(macos_ssl.ensure_ca(d, "darwin"))        # already set
                os.environ.pop("SSL_CERT_FILE")
                good = ssl.DefaultVerifyPaths(str(pem), None, "X", str(pem), "Y", "/nonexistent")
                with mock.patch("ssl.get_default_verify_paths", return_value=good):
                    self.assertFalse(macos_ssl.ensure_ca(d, "darwin"))    # python already has a bundle
                    self.assertNotIn("SSL_CERT_FILE", os.environ)


class Dialogs(unittest.TestCase):
    def test_macos_uses_osascript_with_arguments_not_string_building(self):
        seen = []
        ok = lambda cmd, **kw: seen.append(cmd) or SimpleNamespace(returncode=0)
        text = 'say "hi" \\ there'
        with mock.patch.object(sys, "platform", "darwin"), mock.patch("subprocess.run", ok):
            self.assertTrue(message_share._message_box(text, "T"))
            pause._box(text)
        self.assertEqual(seen[0][0], "osascript")
        self.assertIn(text, seen[0])
        self.assertEqual(seen[1][0], "osascript")

    def test_linux_shows_nothing(self):
        with mock.patch.object(sys, "platform", "linux"):
            pause._box("x")
            with self.assertRaises(OSError):
                message_share._message_box("x", "T")


class MachineAndProcesses(unittest.TestCase):
    def test_macos_machine_id_comes_from_ioreg(self):
        out = '  | "IOPlatformUUID" = "AAAA-BBBB"\n'
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch("subprocess.run", return_value=SimpleNamespace(stdout=out, returncode=0)):
            self.assertEqual(activation.machine_guid(), "AAAA-BBBB")

    @unittest.skipUnless(sys.platform != "win32", "POSIX machine id")
    def test_pc_id_is_a_hash_here(self):
        try:
            value = activation.pc_id()
        except OSError:
            self.skipTest("no machine id in this container")
        self.assertEqual(len(value), 64)

    def test_no_elevation_off_windows(self):
        calls = []

        def runner(cmd, **kw):
            calls.append(cmd)
            if cmd[1:] == ["update"]:
                return SimpleNamespace(returncode=1, stdout="", stderr="EACCES: permission denied")
            return SimpleNamespace(returncode=0, stdout="2.1.200", stderr="")
        said = []
        with mock.patch.object(sys, "platform", "darwin"):
            r = cu.ensure(said.append, runner=runner, which=lambda n: "/usr/local/bin/claude")
        self.assertFalse(r["asked_admin"])
        self.assertTrue(all("powershell.exe" not in c[0] for c in calls))

    def test_ollama_is_found_on_the_usual_mac_places(self):
        with mock.patch("shutil.which", return_value="/opt/homebrew/bin/ollama"):
            self.assertEqual(relay._find_ollama(), "/opt/homebrew/bin/ollama")


if __name__ == "__main__":
    unittest.main()


class KeyHint(unittest.TestCase):
    """The 'where do I save a key' hint names the right place on each system (Windows wording unchanged)."""

    def test_each_system(self):
        with mock.patch.object(relay.sys, "platform", "win32"):
            self.assertEqual(relay.key_hint("GROQ_API_KEY"), "save it as the Windows user variable GROQ_API_KEY")
        with mock.patch.object(relay.sys, "platform", "darwin"):
            self.assertIn("security add-generic-password -U -s Relay -a GROQ_API_KEY -w",
                          relay.key_hint("GROQ_API_KEY"))
        with mock.patch.object(relay.sys, "platform", "linux"):
            self.assertIn("export GROQ_API_KEY=", relay.key_hint("GROQ_API_KEY"))


@unittest.skipIf(os.name == "nt", "the plain no-Ollama message is for macOS and Linux")
class NoOllama(unittest.TestCase):
    def test_plain_message(self):
        r = relay.Relay.__new__(relay.Relay)
        r.starter = None
        r.cfg = {"local": {}}
        with mock.patch.object(relay, "_find_ollama", return_value=None):
            ok, msg = r.start_ollama()
        self.assertFalse(ok)
        self.assertIn("Ollama is not installed", msg)
        self.assertNotIn("ollama.exe", msg)
