"""Humanize in the extension's worker (rule 247): one job per ChatGPT tab, kept in chrome.storage.session, sent once.

background.js is run under node with a made-up chrome and a made-up Relay server: no browser, no network. What the two
pages do is tested in ext/test (scenarios hz_* and gpt_*). Skipped where node is missing."""
import json
import os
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
const session = {}, local = {}, posts = [], tabMsgs = [], focused = [];
let removed = null, claudeThere = true, slowTabs = 0, openChat = null, appChat = '', claudeTab = 0, openTabs = [], claudeAt = '', deaf = 0, asleep = false;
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
      if (u.endsWith('/humanize/job?id=' + ID)) return say({ text: 'from the app', chat: appChat });
      if (u.includes('/humanize/') && o && o.method === 'POST') { posts.push([u.split('/humanize/')[1], JSON.parse(o.body)]); return say({ ok: true }); }
      return say({}, false);
    },
    chrome: {
      runtime: { id: 'x', getManifest: () => ({ version: '1' }), getURL: (f) => 'ext:' + f, reload() {}, onInstalled: noop, onStartup: noop,
                 onMessage: { addListener: (f) => { onMessage = f; } } },
      storage: { local: { get: async (k) => (local[k] ? { [k]: JSON.parse(JSON.stringify(local[k])) } : {}), set: async (v) => { Object.assign(local, v); } },
                 session: { get: async (k) => (k in session ? { [k]: JSON.parse(JSON.stringify(session[k])) } : {}),
                            set: async (v) => { Object.assign(session, JSON.parse(JSON.stringify(v))); }, remove: async (k) => { delete session[k]; } } },
      alarms: { create() {}, onAlarm: noop }, scripting: {},
      windows: { update: async (id) => { focused.push('window ' + id); } },
      tabs: { query: async (q) => (q.url === 'https://chatgpt.com/*' ? openTabs : openChat && q.url === 'https://chatgpt.com' + openChat + '*' ? [{ id: 50, windowId: 3 }] : claudeTab && q.url === 'https://claude.ai/chat/' + 'c'.repeat(36) + '*' ? [{ id: claudeTab, url: 'https://claude.ai/chat/' + 'c'.repeat(36) }] : []),
              get: async (id) => { if (!claudeThere) throw new Error('No tab with id'); return { id, url: 'https://claude.ai' + claudeAt }; }, reload: async (id) => { focused.push('reload ' + id); }, remove: async (id) => { focused.push('remove ' + id); }, onRemoved: { addListener: (f) => { removed = f; } },
              create: async (o) => { made.push(o); await new Promise((r) => setTimeout(r, slowTabs)); return { id: 50 }; },
              update: async (id, o) => { focused.push('tab ' + id + (o.url ? ' ' + o.url : '')); return { windowId: 3 }; },
              sendMessage: async (id, m) => { if (!claudeThere) throw new Error('gone'); if (asleep && focused.indexOf('tab ' + id) < 0) return null; if (deaf-- > 0) throw new Error('Could not establish connection. Receiving end does not exist.'); tabMsgs.push([id, m]); return { ok: true }; } },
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
  const soon = () => new Promise((x) => setTimeout(x, 20));
  await soon();
  out.push(['then the tab Relay opened closes', focused.join() === 'tab 7,window 3,remove 50', focused]);
  claudeThere = false; focused.length = 0;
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
  // one ChatGPT chat per Claude chat
  const A = '/c/' + 'a'.repeat(36), B = '/c/' + 'b'.repeat(36), from = { n: 1, path: '/chat/' + 'c'.repeat(36) }, open = (p) => ask('humanize_open', { text: 'T', answer: { n: 1, path: p || from.path } }, claude);
  const sentIn = async (p) => { await ask('humanize_state', { state: 'sending', old: ['k'] }, gpt); await ask('humanize_state', { state: 'sent' }, gpt); return ask('humanize_chat', { path: p }, gpt); };
  const url = () => made[made.length - 1].url, links = () => local.relayGptChats || {};
  claudeThere = true; claudeAt = from.path;
  await open();
  out.push(['the first text: a new chat', url() === 'https://chatgpt.com/?model=instant' && !Object.keys(links()).length, url()]);
  out.push(['a passing address is not kept', (await sentIn('/c/WEB:' + 'a'.repeat(30))).ok === false]);
  out.push(['its chat is kept', (await ask('humanize_chat', { path: A }, gpt)).ok && links()[from.path].c === A && links()[from.path].n === 1, links()]);
  await open();
  r = await ask('humanize_job', {}, gpt);
  out.push(['the next one opens that chat', url() === 'https://chatgpt.com' + A && r.data.path === A, [url(), r]]);
  await open('/chat/' + 'd'.repeat(36));
  out.push(['another Claude chat has its own', url() === 'https://chatgpt.com/?model=instant']);
  await open(); await sentIn(A);
  out.push(['counted, and the older answers are known', links()[from.path].n === 2 && (await ask('humanize_job', {}, gpt)).data.old.join() === 'k', links()]);
  openChat = A;
  session['humanize:50'].state = 'waiting';
  await open();
  out.push(['a text still being typed is left alone', url() === 'https://chatgpt.com/?model=instant']);
  await sentIn(A);
  await ask('humanize_open', { text: 'T2', answer: { n: 9, path: from.path } }, claude);      // the answer before it was not taken yet
  r = await ask('humanize_job', {}, gpt);
  out.push(['two texts in a row: one tab, and it knows the turns of the first', r.data.path === A && JSON.stringify(r.data.past) === '[["k"]]', r]);
  await sentIn(A);
  tabMsgs.length = 0; focused.length = 0;
  await ask('humanize_result', { text: 'First.', n: 0 }, gpt); await soon();
  out.push(['the first answer goes to its own place, the tab stays for the second', tabMsgs[0][1].answer.n === 1 && focused.indexOf('remove 50') < 0, [tabMsgs, focused]]);
  await ask('humanize_result', { text: 'Second.', n: 1 }, gpt); await soon();
  out.push(['the second to its own, and the tab closes', tabMsgs[1][1].answer.n === 9 && focused.indexOf('remove 50') > 0, [tabMsgs, focused]]);
  session['humanize:50'].mine = false; focused.length = 0;    // as in a tab he opened himself
  await ask('humanize_result', { text: 'Human.', n: 1 }, gpt);
  await soon();
  out.push(['his own tab stays open', focused.indexOf('remove 50') < 0, focused]);
  let n = made.length; focused.length = 0;
  await open();
  out.push(['an open tab is used again', made.length === n && focused.join() === 'tab 50,window 3,reload 50' && session['humanize:50'].state === 'waiting' && !session['humanize:50'].mine, focused]);
  await sentIn(A); await ask('humanize_result', { text: 'Human.' }, gpt);
  links()[from.path].n = 10;
  await open();
  out.push(['after ten texts a new chat', made.length === n + 1 && url() === 'https://chatgpt.com/?model=instant']);
  await sentIn(B);
  out.push(['which takes its place', links()[from.path].c === B && links()[from.path].n === 1, links()]);
  // opened again later in any tab, with everything in the session gone
  r = await ask('humanize_job', { path: B }, { id: 70 });
  out.push(['a linked chat opened again has its job back', r.ok && r.data.state === 'sent' && r.data.old.join() === 'k' && r.data.message === '', r]);
  claudeTab = 9; tabMsgs.length = 0; focused.length = 0;
  r = await ask('humanize_result', { text: 'Later.', n: 0 }, { id: 70 }); await soon();
  out.push(['its answer goes to the tab with that Claude chat, and his tab stays', r.ok && tabMsgs[0][0] === 9 && tabMsgs[0][1].text === 'Later.' && focused.indexOf('remove 70') < 0, [r, tabMsgs, focused]]);
  out.push(['a chat of his own has none', (await ask('humanize_job', { path: '/c/' + 'e'.repeat(36) }, { id: 70 })).ok === false && (await ask('humanize_job', { path: '/c/' + 'e'.repeat(36) }, { id: 71 })).ok === false]);
  asleep = true; tabMsgs.length = 0; focused.length = 0;
  r = await ask('humanize_result', { text: 'Later.', n: 0 }, { id: 70 });
  out.push(['a Claude tab the browser put to sleep is shown first, so it answers', r.ok && tabMsgs.length === 1 && focused[0] === 'tab 9', [r, tabMsgs, focused]]);
  asleep = false; claudeTab = 0; deaf = 2; tabMsgs.length = 0;
  await ask('humanize_job', { path: B }, { id: 72 });
  r = await ask('humanize_result', { text: 'Later.' }, { id: 72 });
  out.push(['no tab with that Claude chat: it is opened, and told once it listens', r.ok && url() === 'https://claude.ai' + from.path && tabMsgs.length === 1 && tabMsgs[0][0] === 50, [r, made, tabMsgs]]);
  // his tab went on to another chat: it is left alone, and a part's words are never stored
  session['humanize:80'] = { state: 'sent', from: 7, chat: from.path, answer: { n: 1, path: from.path, part: { first: 'secret first', last: 'secret last' } }, old: ['k'], message: '' };
  await ask('humanize_chat', { path: A }, { id: 80 });
  out.push(['a part is remembered without its words', JSON.stringify(local).indexOf('secret') < 0 && !!links()[from.path].job.answer.part, links()]);
  claudeAt = '/chat/' + 'z'.repeat(36); tabMsgs.length = 0;
  const m0 = made.length;
  r = await ask('humanize_result', { text: 'Part.' }, { id: 80 });
  out.push(['his tab shows another chat: the right one is opened beside it', r.ok && made.length === m0 + 1 && url() === 'https://claude.ai' + from.path && tabMsgs.length === 1 && tabMsgs[0][0] === 50 && tabMsgs[0][1].answer.part.first === 'secret first', [r, tabMsgs]]);
  claudeAt = from.path; removed(80);
  removed(70); removed(72);
  await open('/new'); await sentIn(A);
  out.push(['a chat without an address is never linked', !links()['/new'] && url() === 'https://chatgpt.com/?model=instant']);
  // the Claude app: the tab it opened goes to the linked chat, or makes way for the tab that shows it
  appChat = 'h1'; local.relayGptChats['app:h1'] = { c: B, n: 1 }; openChat = null; focused.length = 0;
  r = await ask('humanize_job', { id: ID }, { id: 60 });
  out.push(['the app: its tab goes on to the linked chat', r.ok === false && focused.join() === 'tab 60 https://chatgpt.com' + B && (await ask('humanize_job', {}, { id: 60 })).data.path === B, focused]);
  delete session['humanize:60']; delete session['humanize:50']; openChat = B; focused.length = 0;
  await ask('humanize_job', { id: ID }, { id: 60 });
  out.push(['the app: an open one is used, the new tab closed', focused.join() === 'tab 50,window 3,reload 50,remove 60' && session['humanize:50'].id === ID, focused]);
  // one tab for all of Relay's texts
  openChat = null; appChat = ''; focused.length = 0; n = made.length;
  session['humanize:50'] = { mine: true, state: 'sent', path: A, old: [] };
  const at = (p) => { openTabs = [{ id: 40, windowId: 1, url: 'https://chatgpt.com/' }, { id: 50, windowId: 3, url: 'https://chatgpt.com' + p }]; };
  at(A);
  await open('/chat/' + 'f'.repeat(36));
  out.push(['another Claude chat: the same tab, a new ChatGPT chat', made.length === n && focused.join() === 'tab 50 https://chatgpt.com/?model=instant,window 3' && session['humanize:50'].state === 'waiting' && session['humanize:50'].mine && !session['humanize:50'].past, [focused, session]]);
  await open('/chat/' + 'g'.repeat(36));
  out.push(['still typing there: one more tab', made.length === n + 1]);
  await sentIn(A); at(B);
  await open('/chat/' + 'f'.repeat(36));
  out.push(['he went on to a chat of his own in it: left alone', made.length === n + 2]);
  session['humanize:50'] = { mine: false, state: 'sent', path: A }; at(A);
  await open('/chat/' + 'h'.repeat(36));
  out.push(['a tab he opened himself is never taken', made.length === n + 3]);
  session['humanize:50'] = { mine: true, state: 'sent', path: A }; focused.length = 0;
  await ask('humanize_job', { id: ID }, { id: 61 });
  out.push(['the app: the same tab too, the new one closes', focused.join() === 'tab 50 https://chatgpt.com/?model=instant,window 3,remove 61' && session['humanize:50'].id === ID, focused]);
  // the one tab went to another Claude chat and comes back: the first text's answer can still be taken over
  local.relayGptChats = {}; openChat = null; focused.length = 0;
  const F = '/chat/' + 'i'.repeat(36);
  session['humanize:50'] = { mine: true, state: 'sent', path: B }; at(B);
  await open(F); await sentIn(A);
  session['humanize:50'] = { mine: true, state: 'sent', path: B };
  await open(F);
  r = await ask('humanize_job', {}, gpt);
  out.push(['back in its chat: the older text is known', r.data.path === A && JSON.stringify(r.data.past) === '[["k"]]' && links()[F].job.from === undefined, [r, links()]]);
  await sentIn(A);
  out.push(['and stays known for later', links()[F].job.past.length === 1 && !('from' in links()[F].job.past[0]), links()]);
  // loaded again before it told its address
  session['humanize:50'] = { mine: true, state: 'sent', chat: F, old: [] };
  r = await ask('humanize_job', { path: B }, gpt);
  out.push(['loaded again right after sending: still its chat', r.ok && r.data.path === B && links()[F].c === B, [r, links()]]);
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
        self.assertEqual(len(out), 53)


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


@unittest.skipUnless(NODE, "needs node")
class WholeDocumentTests(unittest.TestCase):
    def test_the_claude_app_says_the_same_as_the_browser(self):
        """Rule 267: the extension reads an answer the app asked for, and the other way round."""
        js = "const L=require(%s);console.log(JSON.stringify([L.DOC_MARK,L.DOC_ASK,L.DOC_USE]))" % json.dumps(str(EXT / "logic.js"))
        mark, ask, use = json.loads(subprocess.run([NODE, "-e", js], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
        self.assertIn(mark, ask)
        ps = (EXT.parent / "deskhelper" / "DeskHelper.ps1").read_text(encoding="utf-8-sig")
        said = dict(re.findall(r"(?m)^\$(Doc\w+) = '(.*)'(?: \+ .*)?$", ps))
        self.assertEqual((said["DocMark"], said["DocAsk"], said["DocUse"] + "\n\nText:\n\n"), (mark, ask, use))

    def test_the_line_before_a_human_version_is_the_same_in_the_app(self):
        """Rule 297. The app's functions run in PowerShell, cut out of the script."""
        text = 'One "two" three four - five\nsix seven 8.'
        js = "const L=require(%s);const t=%s;console.log(JSON.stringify([L.humanUse(),L.humanUse({}),L.humanUse(L.humanPart(t))]))" % (json.dumps(str(EXT / "logic.js")), json.dumps(text))
        want = json.loads(subprocess.run([NODE, "-e", js], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
        self.assertEqual(want[2], 'This is the humanized version of the part of your answer from "One \'two\' three four" to "five six seven 8.". '
                                  "Use it instead of what you wrote, from now on. If I asked in this chat for something made from it (a Word file, a document, slides, a page, an artifact) that is not made yet or still has your old words, make or update it now with the text below, without asking first. If not, reply with only the text below, word for word. Do not send or post it anywhere.\n\n")
        ps = (EXT.parent / "deskhelper" / "DeskHelper.ps1").read_text(encoding="utf-8-sig")
        fn = re.search(r"(?ms)^function Get-HumanUse\b.*?^\}", ps).group(0)
        shell = shutil.which("powershell")
        if not shell:
            self.skipTest("needs Windows PowerShell")
        script = fn + "\nConvertTo-Json @((Get-HumanUse ''), (Get-HumanUse $env:RELAY_PART))"
        out = subprocess.run([shell, "-NoProfile", "-Command", script], capture_output=True, text=True, env={**os.environ, "RELAY_PART": text}, timeout=60)
        self.assertEqual(json.loads(out.stdout), [want[0], want[2]], out.stderr)


if __name__ == "__main__":
    unittest.main()
