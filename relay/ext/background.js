// Relay extension service worker: the only place that talks to the local Relay server (127.0.0.1:8765).
// The content script asks it for a pick, a handover, and to record events. No API key lives here.
'use strict';

const SERVER = 'http://127.0.0.1:8765';
const ROUTE_LIMIT_MS = 6000;   // the server waits up to 2.5 s for Haiku: a shorter limit threw away its answer and the table
const HANDOVER_LIMIT_MS = 30000;
const EVENT_LIMIT_MS = 1500;
const DRAFT_LIMIT_MS = 1500;
const GET_LIMIT_MS = 1500;
const CHAT_TURN_LIMIT_MS = 3000;
const GET_PATHS = ['/api/status', '/api/pause', '/api/profile_text', '/api/update'];   // the only read-only pages the content script may ask for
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

// Humanize (rule 247): an answer goes to the person's own ChatGPT in a tab, where humanize.js types and sends it.
// One job per ChatGPT tab, in chrome.storage.session only (memory: it goes with the browser or the tab, and this worker
// may stop at any moment). {from, answer} is where it came from on claude.ai; {id} a job of the Relay server (the Claude
// app). The text is dropped from it as soon as it is sent.
const HUMANIZE_MAX = 100000;
const CHAT_OPEN_MS = 20000;                  // for a Claude chat Relay opens to load
const HUMANIZE_ID = /^[\w-]{20,64}$/;
// Rule 259: a new chat on ChatGPT's "Instant" setting by default. The address names no model on purpose: ChatGPT keeps
// its newest quick model behind Instant, so a new one is used the day it comes. Instant costs a paid plan none of its
// allowance, and the person's own default stays as it is; the free plan runs on its default (seen 28 Dec 2026).
// server.py has the same address for the Claude app. Another model the person picks there is left as it is.
const CHATGPT_URL = 'https://chatgpt.com/?model=instant';
// Relay's own advice above an answer ("Haiku would do this well; pick it in the model picker...") is no part of it.
// humanize.py has the same line for the message the server hands out.
const MODEL_ADVICE = /^[\s*_>]*(?:Relay:?\s*)?(?:Claude )?(?:Haiku|Sonnet|Opus)\b[^\n]{0,200}(?:model picker|would do this well)[^\n]{0,80}\n+(?=\S)/;
// Each Claude chat keeps its own ChatGPT chat, so that the list there stays short: {<its address>: {c: '/c/...', n: texts so
// far, job: whose text the last one was, and the answers that were there before it}} in storage.local, the last used last.
// After GPT_TEXTS a new one is started: a long chat gets slow and mixes texts up.
const GPT_CHATS = 'relayGptChats', GPT_CHAT = /^\/c\/[\w-]{20,64}$/, GPT_TEXTS = 10, GPT_KEEP = 1000;
let humanizeOpening = Promise.resolve();     // the new tab may ask for its job before it is stored

const jobKey = (tabId) => 'humanize:' + tabId;
const readJob = async (tabId) => (await chrome.storage.session.get(jobKey(tabId)))[jobKey(tabId)] || null;
const saveJob = (tabId, job) => chrome.storage.session.set({ [jobKey(tabId)]: job });

async function humanizeJob(from, text) {
  const prompt = await (await fetch(chrome.runtime.getURL('humanize_prompt.txt'))).text();
  return Object.assign({ message: prompt.replace(/\r\n/g, '\n') + text.replace(MODEL_ADVICE, ''), state: 'waiting', at: Date.now() }, from);
}

async function humanizeOpen(tab, body) {
  const text = typeof body.text === 'string' ? body.text : '';
  if (!text.trim()) return { ok: false, error: 'text' };
  if (text.length > HUMANIZE_MAX) return { ok: false, error: 'long' };
  const where = String(body.answer && body.answer.path || '');
  const chat = /[\w-]{20,}/.test(where) ? where : '';           // a temporary or unsaved chat has no address: a new ChatGPT chat
  const job = await humanizeJob({ from: tab.id, answer: body.answer, chat: chat }, text);
  const open = (async () => {
    if (await humanizeAgain(job)) return;
    const made = await chrome.tabs.create({ url: gptUrl(job), index: tab.index + 1, windowId: tab.windowId, openerTabId: tab.id });
    await saveJob(made.id, Object.assign(job, { mine: true }));      // Relay opened this tab, so Relay closes it (gptDone)
  })();
  humanizeOpening = open.catch(() => {});
  await open;
  return { ok: true };
}

async function gptChats() { return (await chrome.storage.local.get(GPT_CHATS))[GPT_CHATS] || {}; }

const gptUrl = (job) => (job.path ? 'https://chatgpt.com' + job.path : CHATGPT_URL);

// The tab Relay opened for an earlier text, once that text is sent. Not when he went on to a chat of his own in it.
async function relayTab() {
  for (const t of await chrome.tabs.query({ url: 'https://chatgpt.com/*' })) {
    const j = await readJob(t.id);
    if (j && j.mine && j.state === 'sent' && j.path && new URL(t.url).pathname === j.path) return t;
  }
  return null;
}

// Finds the ChatGPT chat of this job's Claude chat (job.path), and a tab for it, so that they never pile up: the one that
// shows this chat, else the one Relay opened before. True when there is one: that tab does the job.
async function humanizeAgain(job) {
  const link = job.chat && (await gptChats())[job.chat];
  let there = null, last = null;
  if (link && link.n < GPT_TEXTS) {
    there = (await chrome.tabs.query({ url: 'https://chatgpt.com' + link.c + '*' }))[0];
    last = there && await readJob(there.id);
    if (last && ['waiting', 'sending'].indexOf(last.state) >= 0) there = null;      // still typing the text before this one
    else job.path = link.c;
  }
  const same = !!there;
  // Its earlier answers can still be taken over: where each belongs, and the turns that were there before it.
  const before = (same && last) || (job.path && link.job);
  if (before) job.past = (before.past || []).concat(before.old && (before === link.job || before.state === 'sent') ? { id: before.id, from: before.from, answer: before.answer, chat: before.chat, old: before.old, used: before === link.job || before.used } : []);
  there = there || await relayTab();
  if (!there) return false;
  job.mine = same ? !!(last && last.mine) : true;
  await saveJob(there.id, job);
  await chrome.tabs.update(there.id, same ? { active: true } : { active: true, url: gptUrl(job) });
  await chrome.windows.update(there.windowId, { focused: true });
  if (same) await chrome.tabs.reload(there.id);          // humanize.js starts again and asks for its job
  return true;
}

// The text was sent in this ChatGPT chat: the next one from the same Claude chat goes there too.
async function humanizeChat(tab, path) {
  const job = await readJob(tab.id);
  if (!job || !GPT_CHAT.test(path || '')) return { ok: false };
  job.path = path;                              // he may open another chat in this tab
  await saveJob(tab.id, job);
  if (!job.chat) return { ok: false };
  const all = await gptChats(), old = all[job.chat];
  delete all[job.chat];
  // No tab id: it means nothing later. Of a part no words, only that it was one.
  const kept = (j) => ({ id: j.id, answer: j.answer && j.answer.part ? Object.assign({}, j.answer, { part: {} }) : j.answer, chat: job.chat, old: j.old });
  all[job.chat] = { c: path, n: old && old.c === path ? old.n + 1 : 1,
    job: Object.assign(kept(job), { past: (job.past || []).map((p) => Object.assign(kept(p), { used: true })) }) };      // used: it keeps no tab open
  Object.keys(all).slice(0, -GPT_KEEP).forEach((k) => delete all[k]);
  await chrome.storage.local.set({ [GPT_CHATS]: all });
  return { ok: true };
}

// What this ChatGPT tab has to do, if anything. `id`: the fragment of an address the Relay server made. `path`: the chat it
// shows. One that Relay sent a text to, opened again later, gets the buttons under its answers back.
async function humanizeAsk(tab, id, path) {
  await humanizeOpening;
  let job = await readJob(tab.id);
  if (HUMANIZE_ID.test(id || '') && (!job || job.id !== id)) {
    const r = await getJson('/humanize/job?id=' + id, EVENT_LIMIT_MS * 2, MEMORY_HEADERS);
    if (!r.ok || !r.data || typeof r.data.text !== 'string') return { ok: false };
    job = await humanizeJob({ id: id, mine: true, chat: typeof r.data.chat === 'string' && r.data.chat ? 'app:' + r.data.chat : '' }, r.data.text);
    const moved = await humanizeAgain(job);
    if (!moved) await saveJob(tab.id, job);
    await postJson('/humanize/state', { id: id, state: 'picked' }, EVENT_LIMIT_MS, MEMORY_HEADERS);
    if (moved) await chrome.tabs.remove(tab.id);
    else if (job.path) await chrome.tabs.update(tab.id, { url: gptUrl(job) });
    if (moved || job.path) return { ok: false };            // it goes on in that chat's own page
  }
  if (job && job.state === 'sent' && !job.path) {             // the page was loaded again before it told its chat
    await humanizeChat(tab, path);
    job = await readJob(tab.id);
  }
  if (GPT_CHAT.test(path || '') && (!job || (job.state === 'sent' && job.path !== path))) {
    const link = Object.values(await gptChats()).find((l) => l.c === path && l.job);
    job = link ? Object.assign({ state: 'sent', message: '', path: path, mine: !!(job && job.mine) }, link.job) : null;
    if (job) await saveJob(tab.id, job);
  }
  return job ? { ok: true, data: { state: job.state, at: job.at, message: job.message, path: job.path || '/', old: job.old, past: (job.past || []).map((p) => p.old) } } : { ok: false };
}

// 'sending' is the one leave to press send: given once, whatever is reloaded or redrawn after it.
async function humanizeState(tab, state, old) {
  const job = await readJob(tab.id);
  if (!job || ['sending', 'signin', 'sent', 'failed'].indexOf(state) < 0) return { ok: false };
  if (state === 'sending' && job.state !== 'waiting') return { ok: false };
  if (state !== 'signin') job.state = state;
  if (state === 'sent') job.message = '';
  if (Array.isArray(old)) job.old = old;
  await saveJob(tab.id, job);
  if (job.id && state !== 'sending') await postJson('/humanize/state', { id: job.id, state: state }, EVENT_LIMIT_MS, MEMORY_HEADERS);
  return { ok: true };
}

// An answer was taken over. A tab Relay opened closes after the last one (the chat stays in ChatGPT's list); one he opened
// himself stays.
async function gptDone(tab, job, one, ms) {
  one.used = true;
  await saveJob(tab.id, job);
  if (job.mine && [job].concat(job.past || []).every((j) => j.used)) setTimeout(() => chrome.tabs.remove(tab.id).catch(() => {}), ms);
}

// The claude.ai tab that shows the chat a text came from; opened when there is none. His tab may have gone on to another
// chat, with a draft of his in it, so it is never sent back. A chat with no address of its own is only in its own tab.
async function claudeTab(one) {
  const open = one.from ? await chrome.tabs.get(one.from).catch(() => null) : null;
  if (!one.chat) return open;
  const shows = (t) => !!t && !!t.url && new URL(t.url).pathname === one.chat;
  return shows(open) ? open : (await chrome.tabs.query({ url: 'https://claude.ai' + one.chat + '*' })).find(shows) ||
    chrome.tabs.create({ url: 'https://claude.ai' + one.chat });
}

// To content.js in that tab, which sends it there once. Only a message that reached nobody (the page is still loading) is
// tried again.
async function showTab(id) {
  const shown = await chrome.tabs.update(id, { active: true });
  await chrome.windows.update(shown.windowId, { focused: true });
}
async function toChat(tabId, msg) {
  for (const end = Date.now() + CHAT_OPEN_MS; ;) {
    try { return await chrome.tabs.sendMessage(tabId, msg); } catch (e) {
      if (!/Receiving end does not exist/.test(String(e && e.message)) || Date.now() > end) return null;
      await new Promise((r) => setTimeout(r, 300));
    }
  }
}

// "Use in Claude" under a ChatGPT answer: to the Relay server's job, or to the Claude chat it came from.
async function humanizeResult(tab, body) {
  const job = await readJob(tab.id);
  const text = typeof body.text === 'string' ? body.text.slice(0, 2 * HUMANIZE_MAX) : '';
  if (!job || !text.trim()) return { ok: false };
  const one = (job.past || [])[body.n] || job;       // the text this answer belongs to
  if (one.id) {
    const r = await postJson('/humanize/result', { id: one.id, text: text }, EVENT_LIMIT_MS * 2, MEMORY_HEADERS);
    if (!r.ok) return { ok: false };
    await gptDone(tab, job, one, 4000);             // time to read "Go back to the Claude app"
    return { ok: true, data: { where: 'server' } };
  }
  try {
    const there = await claudeTab(one);
    if (!there) return { ok: false };
    await showTab(there.id);           // first: a tab the browser put to sleep does not answer
    const r = await toChat(there.id, { type: 'relay_human', text: text, answer: one.answer });
    if (!r || !r.ok) { await showTab(tab.id); return { ok: false }; }      // ChatGPT's tab says what to do
    await gptDone(tab, job, one, 0);
    return { ok: true, data: { where: 'claude' } };
  } catch (e) {
    return { ok: false };              // that tab was closed meanwhile
  }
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

// Is a new Relay ready (rule 253)? One question an hour for all tabs together, an answer or none; kept in session storage,
// which a reload of the extension (so an update) empties.
const UPDATE_GAP_MS = 60 * 60 * 1000;
async function getUpdate() {
  const kept = (await chrome.storage.session.get('relayUpdate')).relayUpdate;
  if (kept && Date.now() - kept.at < UPDATE_GAP_MS) return kept.r;
  const at = Date.now();
  await chrome.storage.session.set({ relayUpdate: { at, r: { ok: false } } });     // noted first: a server that is off is not asked again
  const r = await getJson('/api/update', GET_LIMIT_MS);
  await chrome.storage.session.set({ relayUpdate: { at, r } });
  return r;
}

async function handle(msg, sender) {
  if (msg.type === 'free_chat_open') {
    return openFreeChat(sender);           // first, before anything waits: the side panel needs his click
  }
  if (msg.type === 'free_chat_to_claude') {
    return toClaude(msg.body);
  }
  if (/^humanize_/.test(msg.type)) {
    const tab = sender.tab, body = msg.body || {};
    if (!tab) return { ok: false };
    if (msg.type === 'humanize_open') return humanizeOpen(tab, body);
    if (msg.type === 'humanize_job') return humanizeAsk(tab, body.id, body.path);
    if (msg.type === 'humanize_state') return humanizeState(tab, body.state, body.old);
    if (msg.type === 'humanize_chat') return humanizeChat(tab, body.path);
    if (msg.type === 'humanize_result') return humanizeResult(tab, body);
  }
  if (msg.type === 'route') {
    return postJson('/route', msg.body, ROUTE_LIMIT_MS);
  }
  if (msg.type === 'tour') {
    // Skip or Done on the tour's card (rule 274): the box can only switch the tour off.
    const r = await postJson('/tour', { on: false }, EVENT_LIMIT_MS);
    return { ok: r.ok };
  }
  if (msg.type === 'handover') {
    return postJson('/handover', msg.body, HANDOVER_LIMIT_MS);
  }
  if (msg.type === 'event') {
    const r = await postJson('/event', msg.body, EVENT_LIMIT_MS);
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
    if (path === '/api/update') return getUpdate();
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
      if (!Number.isInteger(b.id) || b.verdict !== 'copied') return { ok: false, error: 'verdict' };
      return postJson('/free_answer', { op: 'verdict', id: b.id, verdict: 'copied' }, EVENT_LIMIT_MS * 2, MEMORY_HEADERS);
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
// A new version is reloaded only after it was seen twice at least RELOAD_WAIT_MS apart, so a half-copied folder never loads.
// This file may run under an older manifest (the browser restarts the worker from disk), so every newer API is checked.
const CHECK_GAP_MS = 15000;
const RELOAD_WAIT_MS = 10000;
const PAGE_FILES = ['engine.js', 'logic.js', 'content.js', 'stopguard.js'];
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
const PRINT_FILES = ['manifest.json', 'background.js', 'engine.js', 'logic.js', 'content.js', 'stopguard.js', 'chip.css',
                     'humanize.js', 'humanize_prompt.txt',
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
    if (seen && seen.version === disk && now - seen.at >= RELOAD_WAIT_MS) {
      chrome.runtime.reload();
      return;
    }
    if (!seen || seen.version !== disk) seen = { version: disk, at: now };
    setTimeout(() => checkUpdate(true), RELOAD_WAIT_MS + 500);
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
if (chrome.tabs && chrome.tabs.onRemoved) {
  chrome.tabs.onRemoved.addListener((tabId) => { if (chrome.storage.session) chrome.storage.session.remove(jobKey(tabId)); });
}
if (chrome.runtime.onStartup) chrome.runtime.onStartup.addListener(() => checkUpdate(true));
if (chrome.alarms) {
  chrome.alarms.create('relay-update-check', { periodInMinutes: 0.5 });
  chrome.alarms.onAlarm.addListener((a) => { if (a && a.name === 'relay-update-check') checkUpdate(true); });
}
checkUpdate(true);
