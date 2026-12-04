"""Live check of the extension's update in a real Chromium (4 Dec 2026). Slow (about 100 seconds a case), so it runs
only with RELAY_LIVE=1, and skips without node, Playwright or Chromium, or when port 8765 is taken (the extension
talks to that port only). Run from relay/:  RELAY_LIVE=1 python -m unittest tests.test_ext_reload_live -v

self:   the extension of this version sees new files on disk, reloads itself, puts its chip into the open tab and
        tells the real server its new version (POST /ext_hello), which is what ext_version.py waits for.
manual: an extension from before this version (the files at OLD_COMMIT) cannot reload itself; after one manual
        reload the new copy removes the old copy's chip and says hello.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "ext"
SCRIPT = Path(__file__).resolve().parent / "live" / "ext_reload.js"
NODE_PATH = os.environ.get("NODE_PATH") or "/opt/node-tools/node_modules"
OLD_COMMIT = "0f7d3a9"                 # the last commit with the extension that cannot reload itself
OLD_FILES = ("manifest.json", "background.js", "content.js", "engine.js", "logic.js", "chip.css", "policy.json")
OLD_V, NEW_V = "26.1201.1000.0", "26.1204.1305.12"


def _why_skip() -> str:
    if os.environ.get("RELAY_LIVE") != "1":
        return "live browser test: set RELAY_LIVE=1"
    if not shutil.which("node"):
        return "no node"
    env = dict(os.environ, NODE_PATH=NODE_PATH)
    probe = subprocess.run(["node", "-e", "require('playwright')"], env=env, capture_output=True)
    if probe.returncode:
        return "no Playwright for node"
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", 8765)) == 0:
            return "port 8765 is in use (the real Relay server?)"
    return ""


def _copy(src: Path, dst: Path) -> None:
    # Never a top-level __pycache__: Chromium will not load or reload an unpacked extension with one.
    shutil.copytree(src, dst, ignore=lambda d, names: ["__pycache__", "test"] if Path(d) == src else [])


def _set_version(folder: Path, version: str) -> None:
    m = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    m["version"] = version
    (folder / "manifest.json").write_text(json.dumps(m), encoding="utf-8")


SKIP = _why_skip()


@unittest.skipIf(SKIP, SKIP)
class LiveReload(unittest.TestCase):
    def run_case(self, mode: str, old: Path):
        import server as srv
        import ext_version as ev
        tmp = Path(tempfile.mkdtemp(prefix="relay-live-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        ext, new, data = tmp / "ext", tmp / "new", tmp / "data"
        _copy(old, ext)
        _copy(EXT, new)
        _set_version(ext, OLD_V)
        _set_version(new, NEW_V)
        s = srv.make_server(mock.Mock(), "127.0.0.1", 8765)
        s.data_dir = data
        s.ext_id = _ext_id()
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        res = tmp / "res.json"
        p = subprocess.run(["node", str(SCRIPT), str(ext), str(new), NEW_V, mode, str(res)],
                           env=dict(os.environ, NODE_PATH=NODE_PATH), capture_output=True, text=True, timeout=300)
        self.assertEqual(p.returncode, 0, p.stderr[-800:])
        out = json.loads(res.read_text(encoding="utf-8"))
        self.assertNotIn("error", out, out.get("error"))
        return out, ev.read(data)

    def check_after(self, out, hello):
        self.assertEqual(out["after_version"], NEW_V)
        self.assertEqual(len(out["injected"]), 1, out)                       # one chip, not two
        self.assertNotEqual(out["injected"][0]["gen"], out["before"][0]["gen"])
        self.assertTrue(out["after_shown"] and out["after_shown"][0]["show"] == "1", out)   # it reacts to typing
        self.assertEqual(out["text_kept"], "Now explain recursion with a simple example in javascript please")
        self.assertEqual([c["gen"] for c in out["after_foreign"]], [out["injected"][0]["gen"]])  # old chip removed
        self.assertEqual(hello and hello["version"], NEW_V)                  # what ext_version.py waits for

    def test_this_version_reloads_itself(self):
        out, hello = self.run_case("self", EXT)
        self.assertIsNotNone(out["reload_after_s"], out)
        self.assertLess(out["reload_after_s"], 90)
        self.check_after(out, hello)

    def test_an_old_extension_after_one_manual_reload(self):
        old = Path(tempfile.mkdtemp(prefix="relay-old-ext-"))
        self.addCleanup(shutil.rmtree, old, True)
        for name in OLD_FILES:
            got = subprocess.run(["git", "show", f"{OLD_COMMIT}:relay/ext/{name}"], cwd=ROOT, capture_output=True)
            if got.returncode:
                self.skipTest("the old extension files are not in this checkout's history")
            (old / name).write_bytes(got.stdout)
        out, hello = self.run_case("manual", old)
        self.assertIsNone(out["before"][0]["gen"])                           # the old copy had no generation
        self.check_after(out, hello)


def _ext_id() -> str:
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location("relay_ext_build_zip_live", EXT / "build_zip.py")
    mod = importlib.util.module_from_spec(spec)
    old, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    key = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))["key"]
    return mod.ext_id_from_key(key)


if __name__ == "__main__":
    unittest.main()
