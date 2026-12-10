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

async function postJson(path, body, limitMs) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), limitMs);
  try {
    const r = await fetch(SERVER + path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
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

async function handle(msg) {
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
  handle(msg).then(sendResponse, () => sendResponse({ ok: false }));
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

async function sayHello(version) {
  // Once per browser session and version; retried by the next check while the server is off.
  const area = chrome.storage.session || null;
  try {
    if (area && (await area.get('helloSent')).helloSent === version) return;
    const r = await postJson('/ext_hello', { version: version }, EVENT_LIMIT_MS);
    if (r.ok && area) await area.set({ helloSent: version });
  } catch (e) { /* the next check tries again */ }
}

async function checkUpdate(force) {
  const now = Date.now();
  if (!force && now - lastCheck < CHECK_GAP_MS) return;
  lastCheck = now;
  const running = chrome.runtime.getManifest().version;
  const disk = await diskVersion();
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
