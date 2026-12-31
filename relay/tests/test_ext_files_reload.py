"""The extension's worker reloads itself when the files on disk are not the ones the browser loaded, also when the
version label is the same (13 Dec 2026: the owner's copy, updated by git pull, kept its old icons and chip).

background.js is run under node with a made-up chrome and a folder of made-up files: no browser, no network.
Skipped where node is missing."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

EXT = Path(__file__).resolve().parent.parent / "ext"
NODE = shutil.which("node")

HARNESS = r"""
const fs = require('fs'), vm = require('vm'), path = require('path');
const dir = process.argv[2];
const src = fs.readFileSync(path.join(dir, 'background.js'), 'utf8');
const log = { reloads: 0, timers: [] };
let now = 1000000;
const store = { local: {}, session: {} };
const area = (o) => ({ get: async (k) => (k in o ? { [k]: o[k] } : {}), set: async (v) => Object.assign(o, v) });
const manifest = () => JSON.parse(fs.readFileSync(path.join(dir, 'manifest.json'), 'utf8'));
const running = manifest().version;
const noop = { addListener() {} };
const ctx = {
  console, crypto: require('crypto').webcrypto, TextEncoder, URL, Uint8Array, Array, JSON, Promise, Object, Number, Math,
  setTimeout: (fn, ms) => { log.timers.push([fn, ms]); return 1; }, clearTimeout() {},
  Date: { now: () => now },
  AbortController,
  fetch: async (u) => {
    const f = String(u).replace('chrome-extension://x/', '');
    const p = path.join(dir, f);
    if (!fs.existsSync(p)) return { ok: false, json: async () => ({}), arrayBuffer: async () => new ArrayBuffer(0) };
    const b = fs.readFileSync(p);
    return { ok: true, json: async () => JSON.parse(b.toString()), arrayBuffer: async () => b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength), text: async () => b.toString() };
  },
  chrome: {
    runtime: { id: 'x', getManifest: () => ({ version: running }), getURL: (f) => 'chrome-extension://x/' + f, reload: () => { log.reloads++; },
               onMessage: noop, onInstalled: noop, onStartup: noop },
    storage: { local: area(store.local), session: area(store.session) },
    alarms: { create() {}, onAlarm: noop }, tabs: { query: async () => [] }, scripting: {},
  },
};
ctx.self = ctx;
vm.createContext(ctx);
vm.runInContext(src, ctx);
const sleep = () => new Promise((r) => setImmediate(r));
(async () => {
  const out = [];
  for (let i = 0; i < 200 && !('loadedPrint' in store.session); i++) await new Promise((r) => setTimeout(r, 5));
  out.push(['loaded print kept', Object.keys(store.session).includes('loadedPrint')]);
  now += 40000; await ctx.checkUpdate(true);
  out.push(['no change: no reload', log.reloads === 0]);
  fs.writeFileSync(path.join(dir, 'icon16.png'), 'new icon');
  now += 40000; await ctx.checkUpdate(true);
  out.push(['changed once: not yet', log.reloads === 0]);
  now += 5000; await ctx.checkUpdate(true);
  out.push(['changed but not settled: not yet', log.reloads === 0]);
  now += 11000; await ctx.checkUpdate(true);
  out.push(['settled: reloads once', log.reloads === 1]);
  console.log(JSON.stringify(out));
})();
"""


@unittest.skipUnless(NODE, "node is not installed")
class FilesChangedReload(unittest.TestCase):
    def run_in(self, tmp, edit=None):
        for f in ("background.js", "manifest.json", "engine.js", "logic.js", "content.js", "chip.css",
                  "humanize.js", "humanize_prompt.txt", "stopguard.js",
                  "icon16.png", "icon32.png", "icon48.png", "icon128.png"):
            shutil.copy(EXT / f, tmp / f)
        (tmp / "harness.js").write_text(HARNESS, encoding="utf-8")
        r = subprocess.run([NODE, str(tmp / "harness.js"), str(tmp)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_other_files_same_label_reload_once_after_settling(self):
        with tempfile.TemporaryDirectory() as d:
            out = self.run_in(Path(d))
        failed = [name for name, ok in out if not ok]
        self.assertEqual(failed, [], out)

    def test_the_label_check_is_still_there(self):
        bg = (EXT / "background.js").read_text(encoding="utf-8")
        self.assertIn("seen.version === disk && now - seen.at >= RELOAD_WAIT_MS", bg)
        self.assertEqual(bg.count("chrome.runtime.reload()"), 1)


if __name__ == "__main__":
    unittest.main()
