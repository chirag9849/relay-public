import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_relay


class CopyRelayTest(unittest.TestCase):
    def test_copies_runtime_files_only_and_keeps_config(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "src"), os.path.join(d, "dst folder")
            files = ["relay.py", "config.json", "hooks/route_hook.py", "tests/test_x.py", "data/usage.db", "eval/e.py",
                     "deskhelper/DeskHelper.ps1", "app/RelayApp.ps1", "app/relay.ico", "Start.vbs", "a.bat", "b.cmd",
                     "x/__pycache__/m.pyc", "config.local.json", "startup-backup/s.lnk", "mod/relay-router/index.ts"]
            for f in files:
                p = os.path.join(src, f); os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "w").write("new")
            os.makedirs(dst); open(os.path.join(dst, "config.json"), "w").write("mine")
            self.assertEqual(copy_relay.main(["x", src, dst]), 0)
            got = sorted(os.path.relpath(os.path.join(r, n), dst) for r, _, ns in os.walk(dst) for n in ns)
            self.assertEqual(got, sorted(["relay.py", "config.json", "hooks/route_hook.py", "app/relay.ico", "mod/relay-router/index.ts"]))
            self.assertEqual(open(os.path.join(dst, "config.json")).read(), "mine")

    def test_refuses_a_folder_without_relay_py(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(copy_relay.main(["x", d, os.path.join(d, "t")]), 2)


if __name__ == "__main__":
    unittest.main()
