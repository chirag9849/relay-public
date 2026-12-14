/*
 * Relay Free Chat page (14 Dec 2026): the side panel (or small window) where he chats with free models only.
 *
 * Every question goes through the extension's worker to Relay on this PC (POST /free_answer, thread: true), which runs
 * the privacy gate and the free brain on it, with the thread so far as earlier turns (rule 238: the newest 6, 16,000
 * characters). A question the brain keeps for Claude, or a private one, gets no free answer: its reason shows, and Send
 * to Claude carries it. Model text is only ever set as textContent.
 *
 * Threads live only in this browser's chrome.storage.local (logic.js chatClean: 20 threads, 30 days); nothing of them is
 * sent anywhere but the one request to the local Relay server, which keeps counts only. Send to Claude asks the worker to
 * have the claude.ai tab type the text into its message box (never Enter, never sent); with no claude.ai tab it copies.
 */
(function () {
  'use strict';
  var L = window.RelayLogic;
  var T = window.RELAY_FREECHAT_TEST || null;     // set only by the DOM tests
  var CLEAR_CONFIRM_MS = 4000;

  var state = {
    store: { threads: [], current: null },
    draft: null,          // a new chat with no question yet (not kept until it has one)
    busy: false,
    seq: 0,
    notice: '',
    bad: false,
    clearArmed: 0,
    writing: 0            // our own storage writes still on their way (their change events are ours)
  };

  function $(id) { return document.getElementById(id); }
  function now() { return T && T.now ? T.now() : Date.now(); }

  function send(type, body) {
    return new Promise(function (resolve) {
      try {
        chrome.runtime.sendMessage({ type: type, body: body }, function (r) {
          if (chrome.runtime.lastError) resolve({ ok: false });
          else resolve(r || { ok: false });
        });
      } catch (e) { resolve({ ok: false }); }
    });
  }

  function load() {
    return new Promise(function (resolve) {
      try {
        chrome.storage.local.get(L.CHAT_KEY, function (o) { resolve(L.chatClean(o && o[L.CHAT_KEY], now())); });
      } catch (e) { resolve(L.chatClean(null, now())); }
    });
  }

  function save() {
    state.writing++;
    var o = {}; o[L.CHAT_KEY] = state.store;
    return new Promise(function (resolve) {
      try { chrome.storage.local.set(o, function () { resolve(); }); } catch (e) { resolve(); }
    }).then(function () { setTimeout(function () { state.writing = Math.max(0, state.writing - 1); }, 50); });
  }

  function newId() {
    var raw = new Uint8Array(10);
    try { crypto.getRandomValues(raw); } catch (e) { for (var i = 0; i < raw.length; i++) raw[i] = Math.floor(Math.random() * 256); }
    return Array.prototype.map.call(raw, function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
  }

  // The thread on screen: the stored current one, or the new chat he has not asked in yet.
  function current() {
    if (state.draft) return state.draft;
    var id = state.store.current;
    var t = state.store.threads.filter(function (x) { return x.id === id; })[0] || state.store.threads[0] || null;
    if (t) return t;
    state.draft = { id: newId(), created: now(), turns: [] };
    return state.draft;
  }

  function keep(thread) {
    state.store = L.chatPut(state.store, thread, now());
    if (state.draft && state.draft.id === thread.id) state.draft = null;
    return save();
  }

  function el(tag, text, cls) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== null && text !== undefined) e.textContent = text;
    return e;
  }

  function latest(thread) {
    for (var i = thread.turns.length - 1; i >= 0; i--) if (thread.turns[i].role === 'assistant') return thread.turns[i];
    return null;
  }

  function say(text, bad) { state.notice = text || ''; state.bad = !!bad; }

  function dateWords(ms) {
    try { return new Date(ms).toLocaleDateString(undefined, { day: 'numeric', month: 'short' }); } catch (e) { return ''; }
  }

  function render() {
    var thread = current();
    var pick = $('fc-threads');
    while (pick.firstChild) pick.removeChild(pick.firstChild);
    if (state.draft) pick.appendChild(new Option('New chat', state.draft.id, true, true));
    state.store.threads.forEach(function (t) {
      var o = new Option(t.title + (t.updated ? ' (' + dateWords(t.updated) + ')' : ''), t.id);
      o.selected = !state.draft && t.id === thread.id;
      pick.appendChild(o);
    });
    pick.disabled = state.busy;

    var list = $('fc-thread');
    while (list.firstChild) list.removeChild(list.firstChild);
    if (!thread.turns.length) {
      list.appendChild(el('div', 'Ask anything a free model can do well: rewrite, summarise, translate, explain, a short ' +
        'email. Relay checks each question first and keeps private ones on this PC.', 'fc-empty'));
    }
    thread.turns.forEach(function (t) {
      var item = el('div', null, 'fc-turn ' + (t.role === 'user' ? 'fc-me' : 'fc-ai'));
      if (t.role === 'user') {
        item.appendChild(el('div', 'You', 'fc-who'));
        item.appendChild(el('div', t.text, 'fc-text'));
        if (t.refused) item.appendChild(el('div', 'No free answer: ' + t.refused, 'fc-refused'));
      } else {
        item.appendChild(el('div', t.text, 'fc-text'));
        var meta = el('div', null, 'fc-meta');
        meta.appendChild(el('span', (t.by || 'A free model') + (t.model ? ' (' + t.model + ')' : ''), 'fc-model'));
        if (t.id !== null && t.id !== undefined) {
          var bad = el('button', t.verdict === 'not_good' ? 'Noted' : 'Not good');
          bad.type = 'button';
          bad.disabled = t.verdict === 'not_good';
          bad.addEventListener('click', function () { notGood(thread, t); });
          meta.appendChild(bad);
        }
        item.appendChild(meta);
      }
      list.appendChild(item);
    });
    list.scrollTop = list.scrollHeight;

    var status = $('fc-status');
    status.textContent = state.notice;
    status.className = 'fc-status' + (state.bad ? ' fc-bad' : '');
    status.hidden = !state.notice;
    $('fc-ask').disabled = state.busy;
    $('fc-copy').disabled = !latest(thread);
    $('fc-claude').disabled = !thread.turns.length;
    $('fc-new').disabled = state.busy;
    $('fc-clear').disabled = state.busy || !state.store.threads.length;
    var armed = state.clearArmed && now() - state.clearArmed < CLEAR_CONFIRM_MS;
    $('fc-clear').textContent = armed ? 'Sure? Clear all' : 'Clear all';
    $('fc-clear').classList.toggle('fc-sure', !!armed);
  }

  function ask() {
    if (state.busy) return;
    var box = $('fc-box');
    var text = (box.value || '').trim();
    if (!text) return;
    var thread = current();
    var p = L.threadPrior(thread.turns);
    var question = { role: 'user', text: text, at: now() };
    thread.turns.push(question);
    box.value = '';
    var body = { op: 'answer', text: text, pasted: '', first: thread.turns.length === 1, chat_tokens: 0, attachments: 0,
                 surface: 'extension', thread: true };
    if (p.turns.length) body.prior_turns = p.turns;
    var note = L.priorNote(p);
    state.busy = true;
    say('Asking a free model...', false);
    var seq = ++state.seq;
    keep(thread);
    render();
    send('free_answer', body).then(function (r) {
      if (seq !== state.seq) return;
      state.busy = false;
      var got = L.freeReply(r);
      if (got.ok) {
        thread.turns.push({ role: 'assistant', text: got.text, by: got.by, model: got.model, id: got.id, at: now() });
        say(note, false);
      } else {
        question.refused = got.text;
        say(got.text + ' Send to Claude to ask Claude instead.', true);
      }
      keep(thread);
      render();
    });
  }

  function notGood(thread, turn) {
    if (turn.verdict === 'not_good') return;
    turn.verdict = 'not_good';
    send('free_answer', { op: 'verdict', id: turn.id, verdict: 'not_good' });
    keep(thread);
    render();
  }

  function copyText(text) {
    if (T && T.copy) return Promise.resolve(T.copy(text));
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(text).then(function () { return true; }, function () { return false; });
    } catch (e) { /* fall through */ }
    return Promise.resolve(false);
  }

  function copyLatest() {
    var thread = current(), a = latest(thread);
    if (!a) return;
    copyText(a.text).then(function (ok) {
      say(ok ? 'Copied the latest answer.' : 'Could not copy.', !ok);
      if (ok && a.id !== null && a.id !== undefined) send('free_answer', { op: 'verdict', id: a.id, verdict: 'copied' });
      render();
    });
  }

  // On his click: the claude.ai tab types the question, the free draft and any question left for Claude into its
  // message box. It never presses Enter and never sends. No claude.ai tab: the same text is copied instead.
  function toClaude() {
    var text = L.continueText(current().turns);
    if (!text) return;
    send('free_chat_to_claude', { text: text }).then(function (r) {
      if (r && r.ok) { say('Typed into the Claude message box. Nothing was sent: add what to change, then send it yourself.', false); render(); return; }
      copyText(text).then(function (ok) {
        say(ok ? 'No claude.ai tab is open, so the text was copied. Paste it into Claude.'
          : 'No claude.ai tab is open, and the text could not be copied.', !ok);
        render();
      });
    });
  }

  function newChat() {
    if (state.busy) return;
    state.draft = { id: newId(), created: now(), turns: [] };
    say('', false);
    render();
    $('fc-box').focus();
  }

  function clearAll() {
    if (state.busy) return;
    if (!(state.clearArmed && now() - state.clearArmed < CLEAR_CONFIRM_MS)) {
      state.clearArmed = now();
      render();
      setTimeout(render, CLEAR_CONFIRM_MS + 50);
      return;
    }
    state.clearArmed = 0;
    state.store = { threads: [], current: null };
    state.draft = null;
    state.seq++;
    say('All free chats were removed from this browser.', false);
    save().then(render);
    render();
  }

  function choose() {
    var id = $('fc-threads').value;
    if (state.draft && id === state.draft.id) return;
    state.draft = null;
    state.store.current = id;
    say('', false);
    save();
    render();
  }

  function onKey(e) {
    if (e.target !== $('fc-box') || e.isComposing) return;
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); ask(); }
  }

  function start() {
    $('fc-ask').addEventListener('click', ask);
    $('fc-copy').addEventListener('click', copyLatest);
    $('fc-claude').addEventListener('click', toClaude);
    $('fc-new').addEventListener('click', newChat);
    $('fc-clear').addEventListener('click', clearAll);
    $('fc-threads').addEventListener('change', choose);
    $('fc-box').addEventListener('keydown', onKey);
    try {
      chrome.storage.onChanged.addListener(function (ch, area) {
        // The Free answer panel on claude.ai moved a thread here (Open in side panel): show it, unless an answer
        // is on its way here.
        if (area !== 'local' || !ch || !ch[L.CHAT_KEY] || state.writing || state.busy) return;
        state.store = L.chatClean(ch[L.CHAT_KEY].newValue, now());
        state.draft = null;
        render();
      });
    } catch (e) { /* no change events: the page shows what it read at start */ }
    load().then(function (s) {
      state.store = s;
      if (state.draft && !state.draft.turns.length && s.threads.length) state.draft = null;   // show the newest kept chat
      render();
    });
    render();
  }

  start();
})();
