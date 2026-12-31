import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import server


class Keep(unittest.TestCase):
    def play(self, codes, ran=1.0):
        left, seen, now = list(codes), [], [0.0]

        def run(command):
            seen.append(command)
            now[0] += ran
            return left.pop(0)
        code = server.keep_running(["--no-browser"], run=run, sleep=lambda s: None, clock=lambda: now[0])
        return code, len(seen), seen[0][-1]

    def test_a_crash_is_started_again_and_close_relay_is_not(self):
        self.assertEqual(self.play([0]), (0, 1, "--no-browser"))
        self.assertEqual(self.play([1, -1, 0])[:2], (0, 3))

    def test_it_gives_up_after_quick_deaths_only(self):
        self.assertEqual(self.play([1] * 9)[:2], (1, 4))
        self.assertEqual(self.play([1] * 5 + [0], ran=700)[:2], (0, 6))


@unittest.skipUnless(os.name == "nt", "a Windows folder link (junction)")
class FolderLink(unittest.TestCase):
    def test_a_start_through_a_folder_link_keeps_the_path_setup_wrote(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        link = os.path.join(tmp, "Relay")
        subprocess.run(["cmd", "/c", "mklink", "/J", link, str(Path(server.__file__).parent)],
                       check=True, capture_output=True)
        self.addCleanup(os.rmdir, link)     # runs first; rmdir takes the link away, never what is behind it
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import server, startup_app, tray; seen = []; "
                "server.keep_running([], run=lambda c: seen.append(c) or 0); "
                "print(server.INSTALL_ID, seen[0][1], startup_app.PC.folder, tray.HERE, sep=chr(10))")
        out = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", code, link], cwd=tmp, check=True, timeout=60,
                             capture_output=True, encoding="utf-8",
                             env={**os.environ, "RELAY_DATA_DIR": tmp}).stdout.splitlines()
        setup = hashlib.sha256(link.lower().encode("utf-8")).hexdigest()[:16]      # Get-InstallId in Relay-Common.ps1
        self.assertEqual(out, [setup, os.path.join(link, "server.py"), link, link])


if __name__ == "__main__":
    unittest.main()
