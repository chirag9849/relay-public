"""Humanize in the extension's worker (rule 247): one job per ChatGPT tab, kept in chrome.storage.session, sent once.

background.js is run under node with a made-up chrome and a made-up Relay server: no browser, no network. What the two
pages do is tested in ext/test (scenarios hz_* and gpt_*). Skipped where node is missing."""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

EXT = Path(__file__).resolve().parent.parent / "ext"
NODE = shutil.which("node")

HARNESS = r"""
const fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(process.argv[2], 'background.js'), 'utf8');
const prompt = fs.readFileSync(path.join(process.argv[2], 'humanize_prompt.txt'), 'utf8').replace(/\r\n/g, '\n');
const session = {}, posts = [], tabMsgs = [], focused = [];
let removed = null, claudeThere = true, slowTabs = 0;
const noop = { addListener() {} };
const ID = 'a'.repeat(32);
function worker() {                       // a fresh worker with nothing in memory, as after 30 idle seconds
  let onMessage = null;
  const ctx = {
    console, crypto: require('crypto').webcrypto, TextEncoder, URL, AbortController, setTimeout, clearTimeout,
    fetch: async (u, o) => {
      u = String(u);
      const say = (d, ok) => ({ ok: ok !== false, status: ok === false ? 404 : 200, json: async () => d, text: async () => (typeof d === 'string' ? d : JSON.stringify(d)), arrayBuffer: async () => new ArrayBuffer(0) });
      if (u === 'ext:humanize_prompt.txt') return say(prompt);
      if (u.endsWith('/humanize/job?id=' + ID)) return say({ text: 'from the app' });
      if (u.includes('/humanize/') && o && o.method === 'POST') { posts.push([u.split('/humanize/')[1], JSON.parse(o.body)]); return say({ ok: true }); }
      return say({}, false);
    },
    chrome: {
      runtime: { id: 'x', getManifest: () => ({ version: '1' }), getURL: (f) => 'ext:' + f, reload() {}, onInstalled: noop, onStartup: noop,
                 onMessage: { addListener: (f) => { onMessage = f; } } },
      storage: { local: { get: async () => ({}), set: async () => {} },
                 session: { get: async (k) => (k in session ? { [k]: JSON.parse(JSON.stringify(session[k])) } : {}),
                            set: async (v) => { Object.assign(session, JSON.parse(JSON.stringify(v))); }, remove: async (k) => { delete session[k]; } } },
      alarms: { create() {}, onAlarm: noop }, scripting: {},
      windows: { update: async (id) => { focused.push('window ' + id); } },
      tabs: { query: async () => [], onRemoved: { addListener: (f) => { removed = f; } },
              create: async (o) => { made.push(o); await new Promise((r) => setTimeout(r, slowTabs)); return { id: 50 }; },
              update: async (id) => { focused.push('tab ' + id); return { windowId: 3 }; },
              sendMessage: async (id, m) => { if (!claudeThere) throw new Error('gone'); tabMsgs.push([id, m]); return { ok: true }; } },
    },
  };
  ctx.self = ctx;
  vm.createContext(ctx);
  vm.runInContext(src, ctx);
  return (type, body, tab) => new Promise((r) => { onMessage({ type, body }, { id: 'x', tab, url: 'https://chatgpt.com/' }, r); });
}
const made = [];
(async () => {
  const out = [], claude = { id: 7, index: 4, windowId: 3 }, gpt = { id: 50 }, other = { id: 51 };
  let ask = worker(), r;
  slowTabs = 60;
  const opening = ask('humanize_open', { text: 'An answer.', answer: { n: 2 } }, claude);
  await new Promise((x) => setTimeout(x, 40));
  r = await ask('humanize_job', {}, gpt);                    // the new tab asks before its job is stored
  out.push(['the job waits for the tab', r.ok && r.data.state === 'waiting' && r.data.message === prompt + 'An answer.', r]);
  await opening;
  out.push(['next to the Claude tab', made.length === 1 && made[0].url === 'https://chatgpt.com/?model=instant' && made[0].index === 5 && made[0].windowId === 3 && made[0].openerTabId === 7, made]);
  out.push(['another tab has no job', (await ask('humanize_job', {}, other)).ok === false]);
  out.push(['too long', (await ask('humanize_open', { text: 'x'.repeat(100001) }, claude)).error === 'long' && made.length === 1]);
  r = await ask('humanize_open', { text: 'Relay: Haiku (low effort) would do this well, 90% sure. Pick it in the model picker to save usage.\n\nRelay: my note stays.', answer: { n: 2 } }, claude);
  out.push(["Relay's own advice line is left out", session['humanize:50'].message === prompt + 'Relay: my note stays.', session['humanize:50']]);
  await ask('humanize_open', { text: 'Haiku would do this well; pick it in the model picker to save usage.\n\nBody.', answer: { n: 2 } }, claude);
  out.push(['also as Claude words it', session['humanize:50'].message === prompt + 'Body.', session['humanize:50']]);
  ask = worker();
  out.push(['signin changes nothing', (await ask('humanize_state', { state: 'signin' }, gpt)).ok && session['humanize:50'].state === 'waiting']);
  out.push(['leave to send', (await ask('humanize_state', { state: 'sending' }, gpt)).ok === true]);
  ask = worker();
  out.push(['given once', (await ask('humanize_state', { state: 'sending' }, gpt)).ok === false]);
  await ask('humanize_state', { state: 'sent' }, gpt);
  out.push(['the text is dropped once sent', session['humanize:50'].message === '' && JSON.stringify(session).indexOf('An answer.') < 0]);
  out.push(['no more leave after that', (await ask('humanize_state', { state: 'sending' }, gpt)).ok === false]);
  r = await ask('humanize_result', { text: 'Human.' }, gpt);
  out.push(['back to the Claude tab and its answer', r.ok && r.data.where === 'claude' && tabMsgs[0][0] === 7 && tabMsgs[0][1].text === 'Human.' && tabMsgs[0][1].answer.n === 2 && focused.join() === 'tab 7,window 3', [r, tabMsgs, focused]]);
  claudeThere = false;
  out.push(['the Claude tab is gone', (await ask('humanize_result', { text: 'Human.' }, gpt)).ok === false]);
  out.push(['nothing of it went to the Relay server', posts.length === 0, posts]);
  // a job made by the Relay server
  r = await ask('humanize_job', { id: ID }, other);
  out.push(['fetched by its id', r.ok && r.data.message === prompt + 'from the app' && JSON.stringify(posts) === JSON.stringify([['state', { id: ID, state: 'picked' }]]), [r, posts]]);
  await ask('humanize_job', { id: ID }, other);
  out.push(['once', posts.length === 1]);
  await ask('humanize_state', { state: 'sending' }, other); await ask('humanize_state', { state: 'sent' }, other);
  out.push(['still its job after a reload', (await ask('humanize_job', { id: ID }, other)).data.state === 'sent']);
  r = await ask('humanize_result', { text: 'Human two.' }, other);
  out.push(['its result goes to the server', r.data.where === 'server' && JSON.stringify(posts.slice(1)) === JSON.stringify([['state', { id: ID, state: 'sent' }], ['result', { id: ID, text: 'Human two.' }]]), posts]);
  out.push(['an unknown id is no job', (await ask('humanize_job', { id: 'b'.repeat(32) }, { id: 52 })).ok === false && (await ask('humanize_job', { id: '../x' }, { id: 52 })).ok === false]);
  removed(50); removed(51);
  await new Promise((x) => setTimeout(x, 5));
  out.push(['gone with the tab', !Object.keys(session).some((k) => k.startsWith('humanize:')), Object.keys(session)]);
  console.log(JSON.stringify(out));
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
"""


@unittest.skipUnless(NODE, "node is not installed")
class HumanizeWorker(unittest.TestCase):
    def test_one_job_one_send_and_the_way_back(self):
        with tempfile.TemporaryDirectory() as d:
            harness = Path(d) / "harness.js"
            harness.write_text(HARNESS, encoding="utf-8")
            r = subprocess.run([NODE, str(harness), str(EXT)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual([row for row in out if not row[1]], [])
        self.assertEqual(len(out), 20)


class HumanizeFiles(unittest.TestCase):
    def test_the_chatgpt_script_clicks_only_send_and_logs_nothing(self):
        code = re.sub(r"/\*.*?\*/|//[^\n]*", "", (EXT / "humanize.js").read_text(encoding="utf-8"), flags=re.S)
        self.assertEqual(re.findall(r"\w+(?:\(\))?\.click\(\)", code), ["sendButton().click()"])
        for bad in ("console.", "fetch(", "localStorage", "innerHTML", "keydown", "XMLHttpRequest"):
            self.assertNotIn(bad, code)

    def test_both_new_files_count_for_the_update_and_are_in_the_zip(self):
        bg = (EXT / "background.js").read_text(encoding="utf-8")
        prints = bg[bg.index("const PRINT_FILES"):]
        zipped = (EXT / "build_zip.py").read_text(encoding="utf-8")
        for name in ("humanize.js", "humanize_prompt.txt"):
            self.assertIn(f"'{name}'", prints[:prints.index("]")])
            self.assertIn(f'"{name}"', zipped)


if __name__ == "__main__":
    unittest.main()
