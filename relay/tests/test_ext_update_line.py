"""The extension's worker asks the Relay server about a new version once an hour, for all tabs together (rule 253).
background.js runs under node with a made-up chrome and server. The line itself: ext/test, scenarios update_line*."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

EXT = Path(__file__).resolve().parent.parent / "ext"
NODE = shutil.which("node")

HARNESS = r"""
const fs = require('fs'), vm = require('vm');
const src = fs.readFileSync(process.argv[2], 'utf8');
const session = {}, asked = [], noop = { addListener() {} };
let now = 5000000, up = true, onMessage = null;
const answer = { installed: '5.3', newest: '5.4', whats_new: [], can_update: true, page: '', updating: false };
const ctx = {
  console, crypto: require('crypto').webcrypto, TextEncoder, URL, AbortController, setTimeout, clearTimeout, Date: { now: () => now },
  fetch: async (u, o) => {
    u = String(u);
    if (u.endsWith('/api/update')) { asked.push((o && o.method) || 'GET'); if (!up) throw new TypeError('off'); return { ok: true, status: 200, json: async () => answer }; }
    return { ok: false, status: 404, json: async () => ({}), arrayBuffer: async () => new ArrayBuffer(0) };
  },
  chrome: { runtime: { id: 'x', getManifest: () => ({ version: '1' }), getURL: (f) => 'ext:' + f, onInstalled: noop, onStartup: noop, onMessage: { addListener: (f) => { onMessage = f; } } },
    storage: { local: { get: async () => ({}), set: async () => {} },
               session: { get: async (k) => (k in session ? { [k]: session[k] } : {}), set: async (v) => { Object.assign(session, v); } } } },
};
ctx.self = ctx;
vm.createContext(ctx);
vm.runInContext(src, ctx);
const ask = () => new Promise((r) => onMessage({ type: 'get', body: { path: '/api/update' } }, { id: 'x', tab: { id: 1 } }, r));
(async () => {
  const out = [];
  let r = await ask();
  out.push(['the answer comes through', r.ok && r.data.newest === '5.4']);
  now += 59 * 60000; r = await ask();
  out.push(['within the hour: the kept answer', asked.length === 1 && r.data.newest === '5.4']);
  now += 2 * 60000; up = false; r = await ask();
  out.push(['after it: asked again, a server that is off is no error', asked.length === 2 && r.ok === false]);
  up = true; now += 60000; r = await ask();
  out.push(['and it is left alone for the hour too', asked.length === 2 && r.ok === false]);
  out.push(['only ever a GET', asked.every((m) => m === 'GET')]);
  console.log(JSON.stringify(out));
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
"""


@unittest.skipUnless(NODE, "node is not installed")
class UpdateLine(unittest.TestCase):
    def test_once_an_hour_for_all_tabs(self):
        with tempfile.TemporaryDirectory() as d:
            harness = Path(d) / "harness.js"
            harness.write_text(HARNESS, encoding="utf-8")
            r = subprocess.run([NODE, str(harness), str(EXT / "background.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual([row for row in out if not row[1]], [])
        self.assertEqual(len(out), 5)


if __name__ == "__main__":
    unittest.main()
