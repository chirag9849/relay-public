// Relay extension service worker: the only place that talks to the local Relay server (127.0.0.1:8765).
// The content script asks it for a pick, a handover, and to record events. No API key lives here.
'use strict';

const SERVER = 'http://127.0.0.1:8765';
const ROUTE_LIMIT_MS = 6000;   // the server waits up to 2.5 s for Haiku: a shorter limit threw away its answer and the table
const HANDOVER_LIMIT_MS = 30000;
const EVENT_LIMIT_MS = 1500;
const MAX_STORED_EVENTS = 500;
const DRAFT_LIMIT_MS = 1500;
const GET_LIMIT_MS = 1500;
const CHAT_TURN_LIMIT_MS = 3000;
const GET_PATHS = ['/api/status', '/api/pause', '/api/profile_text'];   // the only read-only pages the content script may ask for
// Relay Memory search (J22): the server may start Chat Search's page (up to 6 s) and then asks it (up to 2.5 s).
// The words go only into this one request to the local server; nothing of them or the results is stored here.
// The status asks up to 11 ports at once and answers within about 1 s; it keeps a wider limit than the other GETs.
const MEMORY_LIMIT_MS = 10000;
const MEMORY_STATUS_LIMIT_MS = 6000;
// The server answers /memory/* only for the extension's own origin or a caller that names itself in this header
// (a website cannot send it without a preflight, which the server refuses).
const MEMORY_HEADERS = { 'X-Relay-Client': 'extension' };
// Free answer (rule 237): the free models may take a while; the server gives up on its own before this.
const FREE_LIMIT_MS = 90000;
const FREE_TEXT_MAX = 200000;         // never cut a draft the free model can take (24,000): a longer one is refused as too long
// The free brain (rule 237 addition, 13 Dec 2026): whether free models can take this message. It may read it with a
// model, so it gets more time than /route; the content script shows the old offer meanwhile.
const BRAIN_LIMIT_MS = 8000;
const TURNS_MAX = 6;
const TURN_CHARS = 2000;
const FILES_MAX = 10;
// Free chat (14 Dec 2026): a follow-up in the Free answer panel or the Relay Free Chat side panel sends the thread so far.
// Rule 238's limits: the newest 6 turns, 16,000 characters together (role words counted, as the free brain counts them).
const THREAD_TURNS_MAX = 6;
const THREAD_CHARS_MAX = 16000;
const CONTINUE_MAX = 40000;          // what Send to Claude may type into the claude.ai message box (never sent)
const FREE_CHAT_PAGE = 'freechat.html';

// The thread's earlier turns: newest kept first, under the limits above, oldest first again.
function cleanThread(list) {
  if (!Array.isArray(list)) return [];
  const ok = list.filter(t => t && (t.role === 'user' || t.role === 'assistant') && typeof t.text === 'string' && t.text.trim());
  const kept = [];
  let total = 0;
  for (let i = ok.length - 1; i >= 0 && kept.length < THREAD_TURNS_MAX; i--) {
    const text = ok[i].text.slice(0, THREAD_CHARS_MAX);
    total += text.length + ok[i].role.length + 2;
    if (total > THREAD_CHARS_MAX) break;
    kept.unshift({ role: ok[i].role, text: text });
  }
  return kept;
}

// Open the Relay Free Chat page beside the tab (chrome.sidePanel), or, where the browser has no side panel API (Brave
// support is not certain) or refuses, in a small window of its own. Called at once from his click, so the side panel
// still counts it as his action.
function openFreeChat(sender) {
  const win = sender && sender.tab && Number.isInteger(sender.tab.windowId) ? sender.tab.windowId : null;
  let opening = null;
  try {
    if (chrome.sidePanel && typeof chrome.sidePanel.open === 'function' && win !== null) {
      opening = chrome.sidePanel.open({ windowId: win });
    }
  } catch (e) { opening = null; }
  const popup = async () => {
    try {
      await chrome.windows.create({ url: chrome.runtime.getURL(FREE_CHAT_PAGE), type: 'popup', width: 480, height: 800 });
      return { ok: true, data: { where: 'window' } };
    } catch (e) {
      return { ok: false, error: 'open' };
    }
  };
  if (!opening) return popup();
  return Promise.resolve(opening).then(() => ({ ok: true, data: { where: 'side_panel' } }), popup);
}

// Send to Claude from the side panel: the claude.ai tab he used last types the text into its message box (content.js,
// on this message only; it never presses Enter or sends). No claude.ai tab with a message box: {ok: false}, and the
// side panel copies the text instead.
async function toClaude(body) {
  const text = body && typeof body.text === 'string' ? body.text.slice(0, CONTINUE_MAX) : '';
  if (!text.trim()) return { ok: false, error: 'text' };
  let tabs = [];
  try { tabs = await chrome.tabs.query({ url: 'https://claude.ai/*' }); } catch (e) { tabs = []; }
  tabs.sort((a, b) => ((b.active ? 1 : 0) - (a.active ? 1 : 0)) || ((b.lastAccessed || 0) - (a.lastAccessed || 0)));
  for (const tab of tabs) {
    try {
      const r = await chrome.tabs.sendMessage(tab.id, { type: 'relay_continue', text: text });
      if (r && r.ok) {
        try {
          await chrome.tabs.update(tab.id, { active: true });
          await chrome.windows.update(tab.windowId, { focused: true });
        } catch (e) { /* typed already; the tab just stays where it is */ }
        return { ok: true };
      }
    } catch (e) { /* no Relay chip in that tab (still loading, or an old copy) */ }
  }
  return { ok: false, error: tabs.length ? 'no_box' : 'no_tab' };
}

// The chat's last visible turns, as the content script read them: role and text only, cut.
function cleanTurns(list) {
  if (!Array.isArray(list)) return [];
  return list.filter(t => t && (t.role === 'user' || t.role === 'assistant') && typeof t.text === 'string' && t.text)
    .slice(-TURNS_MAX).map(t => ({ role: t.role, text: t.text.slice(0, TURN_CHARS) }));
}

// File names, kinds and sizes only (never their contents: the page does not give them).
function cleanFiles(list) {
  if (!Array.isArray(list)) return [];
  return list.filter(f => f && typeof f.name === 'string').slice(0, FILES_MAX).map(f => ({
    name: f.name.slice(0, 200), kind: typeof f.kind === 'string' ? f.kind.slice(0, 20) : '',
    bytes: Number.isInteger(f.bytes) ? f.bytes : 0 }));
}

async function postJson(path, body, limitMs, extraHeaders) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), limitMs);
  try {
    const r = await fetch(SERVER + path, {
      method: 'POST',
      headers: Object.assign({ 'Content-Type': 'application/json' }, extraHeaders || {}),
      body: JSON.stringify(body),
      signal: ctl.signal,
      cache: 'no-store'
    });
    if (!r.ok) return { ok: false, status: r.status };
    return { ok: true, data: await r.json() };
  } catch (e) {
    return { ok: false, error: String((e && e.name) || e) };
  } finally {
    clearTimeout(timer);
  }
}

async function getJson(path, limitMs, headers) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), limitMs);
  try {
    const init = { method: 'GET', signal: ctl.signal, cache: 'no-store' };
    if (headers) init.headers = headers;
    const r = await fetch(SERVER + path, init);
    if (!r.ok) return { ok: false, status: r.status };
    return { ok: true, data: await r.json() };
  } catch (e) {
    return { ok: false, error: String((e && e.name) || e) };
  } finally {
    clearTimeout(timer);
  }
}

async function storeEvent(ev) {
  try {
    const got = await chrome.storage.local.get('relayEvents');
    const list = Array.isArray(got.relayEvents) ? got.relayEvents : [];
    list.push(Object.assign({ ts: Date.now() }, ev));
    await chrome.storage.local.set({ relayEvents: list.slice(-MAX_STORED_EVENTS) });
  } catch (e) { /* nothing more to do */ }
}

async function handle(msg, sender) {
  if (msg.type === 'free_chat_open') {
    return openFreeChat(sender);           // first, before anything waits: the side panel needs his click
  }
  if (msg.type === 'free_chat_to_claude') {
    return toClaude(msg.body);
  }
  if (msg.type === 'route') {
    return postJson('/route', msg.body, ROUTE_LIMIT_MS);
  }
  if (msg.type === 'handover') {
    return postJson('/handover', msg.body, HANDOVER_LIMIT_MS);
  }
  if (msg.type === 'event') {
    const r = await postJson('/event', msg.body, EVENT_LIMIT_MS);
    if (!r.ok) await storeEvent(msg.body);
    return { ok: r.ok };
  }
  if (msg.type === 'draft') {
    // Fire and forget: the stable draft goes to the local server (memory only there). Nothing is stored here.
    const r = await postJson('/draft', msg.body, DRAFT_LIMIT_MS);
    return { ok: r.ok };
  }
  if (msg.type === 'chat_turn') {
    // A finished claude.ai turn, for Relay's learning. Local server only; if it is off the turn is dropped.
    const r = await postJson('/chat_turn', msg.body, CHAT_TURN_LIMIT_MS);
    return { ok: r.ok };
  }
  if (msg.type === 'get') {
    const path = msg.body && msg.body.path;
    if (GET_PATHS.indexOf(path) < 0) return { ok: false, error: 'path' };
    return getJson(path, GET_LIMIT_MS);
  }
  if (msg.type === 'memory_status') {
    return getJson('/memory/status', MEMORY_STATUS_LIMIT_MS, MEMORY_HEADERS);
  }
  if (msg.type === 'memory_search') {
    const q = msg.body && typeof msg.body.q === 'string' ? msg.body.q.slice(0, 500) : '';
    const n = msg.body && Number.isInteger(msg.body.limit) ? Math.max(1, Math.min(20, msg.body.limit)) : 8;
    return getJson('/memory/search?q=' + encodeURIComponent(q) + '&limit=' + n, MEMORY_LIMIT_MS, MEMORY_HEADERS);
  }
  if (msg.type === 'free_answer') {
    // Rule 237: the draft goes only to the local Relay server, which runs the privacy gate and asks a free model.
    // Nothing goes to Claude from here, and nothing is typed or sent on the page.
    const b = msg.body || {};
    if (b.op === 'verdict') {
      if (!Number.isInteger(b.id) || ['copied', 'not_good'].indexOf(b.verdict) < 0) return { ok: false, error: 'verdict' };
      return postJson('/free_answer', { op: 'verdict', id: b.id, verdict: b.verdict }, EVENT_LIMIT_MS * 2, MEMORY_HEADERS);
    }
    if (b.op !== 'answer' || typeof b.text !== 'string') return { ok: false, error: 'answer' };
    const out = {
      op: 'answer', text: b.text.slice(0, FREE_TEXT_MAX),
      pasted: typeof b.pasted === 'string' ? b.pasted.slice(0, FREE_TEXT_MAX) : '',
      pasted_chars: Number.isInteger(b.pasted_chars) ? b.pasted_chars : 0,
      first: b.first === true, surface: 'extension',
      chat_tokens: Number.isInteger(b.chat_tokens) ? b.chat_tokens : 0,
      attachments: Number.isInteger(b.attachments) ? b.attachments : 0
    };
    // the chat page's turns only when the brain said they are needed; a free chat thread's own turns (thread: true)
    const turns = b.thread === true ? cleanThread(b.prior_turns) : cleanTurns(b.prior_turns);
    if (turns.length) out.prior_turns = turns;
    return postJson('/free_answer', out, FREE_LIMIT_MS, MEMORY_HEADERS);
  }
  if (msg.type === 'free_brain') {
    // The message, file names and the last visible turns go only to the local Relay server, which decides.
    const b = msg.body || {};
    if (typeof b.text !== 'string') return { ok: false, error: 'text' };
    return postJson('/free_brain', {
      text: b.text.slice(0, FREE_TEXT_MAX),
      pasted: typeof b.pasted === 'string' ? b.pasted.slice(0, FREE_TEXT_MAX) : '',
      pasted_chars: Number.isInteger(b.pasted_chars) ? b.pasted_chars : 0,
      attachments: Number.isInteger(b.attachments) ? b.attachments : 0,
      surface: 'chat', files: cleanFiles(b.files), prior_turns: cleanTurns(b.prior_turns)
    }, BRAIN_LIMIT_MS, MEMORY_HEADERS);
  }
  if (msg.type === 'picker') {
    // Only one of the three picker names goes out, nothing else from the page.
    const p = msg.body && msg.body.picker;
    if (['7p', '10p', '17p'].indexOf(p) < 0) return { ok: false, error: 'picker' };
    return postJson('/api/picker', { picker: p }, EVENT_LIMIT_MS * 2);
  }
  if (msg.type === 'profile') {
    // One word about his Claude profile (match or old), nothing from it.
    const st = msg.body && msg.body.state;
    if (['match', 'old'].indexOf(st) < 0) return { ok: false, error: 'state' };
    return postJson('/profile_check', { state: st }, EVENT_LIMIT_MS);
  }
  if (msg.type === 'pause') {
    return postJson('/api/pause', { minutes: null }, EVENT_LIMIT_MS * 2);   // until Relay on the desktop
  }
  if (msg.type === 'policy') {
    try {
      const r = await fetch(chrome.runtime.getURL('policy.json'));
      return { ok: true, data: await r.json() };
    } catch (e) {
      return { ok: false };
    }
  }
  return { ok: false, error: 'unknown' };
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || typeof msg.type !== 'string' || sender.id !== chrome.runtime.id) return false;
  checkUpdate(false);
  handle(msg, sender).then(sendResponse, () => sendResponse({ ok: false }));
  return true;  // answer asynchronously
});

// ------------------------------------------------------------------ updating itself (4 Dec 2026)
// Update Relay replaces the files in this folder, but the browser keeps running the old copy until the extension is
// reloaded. So the worker compares the version it runs (getManifest) with the manifest on disk and reloads itself
// when they differ. The new copy then puts its chip into the claude.ai tabs that are already open and tells the
// local server which version runs (/ext_hello), so the Relay window can say whether a manual reload is still needed.
// Brave and Chrome reload an unpacked extension only while Developer mode is on (it must be on to load it at all);
// if it was turned off, the reload switches the extension off and the Relay window shows the steps instead.
// A new version is reloaded only after it was seen twice at least SETTLE_MS apart, so a half-copied folder never loads.
// This file may run under an older manifest (the browser restarts the worker from disk), so every newer API is checked.
const CHECK_GAP_MS = 15000;
const SETTLE_MS = 10000;
const PAGE_FILES = ['engine.js', 'logic.js', 'content.js'];
let lastCheck = 0;
let seen = null;          // {version, at}: a newer version on disk, first seen at

async function diskVersion() {
  try {
    const r = await fetch(chrome.runtime.getURL('manifest.json'), { cache: 'no-store' });
    const v = (await r.json()).version;
    return typeof v === 'string' ? v : '';
  } catch (e) {
    return '';               // mid-copy or unreadable: try again later
  }
}

// 13 Dec 2026: the owner's own copy is updated by git pull, and its manifest carries the release label by hand, so an
// update that changes the icons or the chip but not the label never reloaded the extension (the old logo stayed). So the
// worker also fingerprints its own files. The first look after the browser or the extension (re)loaded is what the browser
// runs: chrome.storage.session is empty then, and is cleared by every reload. A later look that finds other files on
// disk, the same twice 10 s apart, reloads like a new version does. No session storage (an old browser): this part is off.
const PRINT_FILES = ['manifest.json', 'background.js', 'engine.js', 'logic.js', 'content.js', 'chip.css',
                     'icon16.png', 'icon32.png', 'icon48.png', 'icon128.png'];

async function diskPrint() {
  try {
    const parts = [];
    for (const f of PRINT_FILES) {
      const r = await fetch(chrome.runtime.getURL(f), { cache: 'no-store' });
      if (!r.ok) return '';                  // mid-copy or missing: try again later
      const h = new Uint8Array(await crypto.subtle.digest('SHA-256', await r.arrayBuffer()));
      parts.push(f + ':' + Array.from(h.slice(0, 8), (b) => b.toString(16).padStart(2, '0')).join(''));
    }
    return parts.join('|');
  } catch (e) {
    return '';
  }
}

// '' when the files are those the browser loaded (or cannot be compared), else a name for the new set of files.
async function changedFiles() {
  const area = chrome.storage.session || null;
  if (!area) return '';
  const print = await diskPrint();
  if (!print) return '';
  const loaded = (await area.get('loadedPrint')).loadedPrint;
  if (!loaded) { await area.set({ loadedPrint: print }); return ''; }
  return loaded === print ? '' : 'files:' + print;
}

// 13 Dec 2026: several browsers, and several profiles of one browser, can each run this extension. The worker cannot
// read its profile's name (and never asks for the identity permission or an e-mail address), so each install makes a
// random id once and keeps it in chrome.storage.local (it goes with the extension when it is removed). With the
// browser's brand names it goes in the hello; the server keeps one row per install and names it only from the
// profile Relay's own "Add" button just opened. Nothing else about the browser or the person is sent.
async function installId() {
  try {
    const area = chrome.storage.local;
    const have = (await area.get('relayInstallId')).relayInstallId;
    if (typeof have === 'string' && /^[0-9a-f]{16}$/.test(have)) return have;
    const raw = crypto.getRandomValues(new Uint8Array(8));
    const id = Array.from(raw, (b) => b.toString(16).padStart(2, '0')).join('');
    await area.set({ relayInstallId: id });
    return id;
  } catch (e) {
    return '';           // no storage: the hello still carries the version, and the server shows "browser not known"
  }
}

async function browserFacts() {
  const out = { brands: [], brave: false };
  try {
    const uad = navigator.userAgentData;
    if (uad && Array.isArray(uad.brands)) out.brands = uad.brands.slice(0, 8).map((b) => String(b && b.brand || '').slice(0, 40));
  } catch (e) { /* no brand list */ }
  try {
    // Brave answers as Chrome in the brand list; only navigator.brave says what it is.
    if (navigator.brave && typeof navigator.brave.isBrave === 'function') out.brave = (await navigator.brave.isBrave()) === true;
  } catch (e) { /* not Brave */ }
  return out;
}

async function sayHello(version) {
  // Once per browser session and version; retried by the next check while the server is off.
  const area = chrome.storage.session || null;
  try {
    if (area && (await area.get('helloSent')).helloSent === version) return;
    const facts = await browserFacts();
    const r = await postJson('/ext_hello', { version: version, id: await installId(), brands: facts.brands, brave: facts.brave },
                             EVENT_LIMIT_MS);
    if (r.ok && area) await area.set({ helloSent: version });
  } catch (e) { /* the next check tries again */ }
}

async function checkUpdate(force) {
  const now = Date.now();
  if (!force && now - lastCheck < CHECK_GAP_MS) return;
  lastCheck = now;
  const running = chrome.runtime.getManifest().version;
  let disk = await diskVersion();
  if (disk === running) disk = await changedFiles();      // the same label, other files
  if (disk && disk !== running) {
    if (seen && seen.version === disk && now - seen.at >= SETTLE_MS) {
      chrome.runtime.reload();
      return;
    }
    if (!seen || seen.version !== disk) seen = { version: disk, at: now };
    setTimeout(() => checkUpdate(true), SETTLE_MS + 500);
    return;
  }
  seen = null;
  await sayHello(running);
}

async function injectIntoOpenTabs() {
  if (!chrome.scripting || !chrome.tabs) return;
  let tabs = [];
  try { tabs = await chrome.tabs.query({ url: 'https://claude.ai/*' }); } catch (e) { return; }
  for (const tab of tabs) {
    try {
      await chrome.scripting.insertCSS({ target: { tabId: tab.id }, files: ['chip.css'] });
      await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: PAGE_FILES });
    } catch (e) { /* a discarded or loading tab gets the chip when it loads */ }
  }
}

chrome.runtime.onInstalled.addListener((details) => {
  if (details && (details.reason === 'update' || details.reason === 'install')) injectIntoOpenTabs();
});
if (chrome.runtime.onStartup) chrome.runtime.onStartup.addListener(() => checkUpdate(true));
if (chrome.alarms) {
  chrome.alarms.create('relay-update-check', { periodInMinutes: 0.5 });
  chrome.alarms.onAlarm.addListener((a) => { if (a && a.name === 'relay-update-check') checkUpdate(true); });
}
checkUpdate(true);
