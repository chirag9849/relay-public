/*
 * Relay content script for claude.ai (Brave and Chrome, Manifest V3).
 *
 * While he types, a small chip above the message box shows Relay's pick. For a brand-new chat with at least 85%
 * confidence it switches the page's own model picker when he pauses (with Undo); otherwise one click on the chip.
 *
 * Under each finished answer it puts a "Humanize" button (rule 247): on his click only, the answer's text goes to his own
 * ChatGPT in a new tab (humanize.js types it there).
 *
 * Hard rules: it never presses send, with one exception (rule 297): his click on "Use in Claude" under a ChatGPT answer sends
 * that human version to the chat it came from (hzDeliver). It never listens to or blocks Enter in the message box (this file's one key listener is
 * for Alt+M and the keys typed in its own Relay Memory panel and Free answer box; stopguard.js has one more, for Escape
 * while the glass is on Stop and a held Enter on Stop or the glass; no other key is blocked), and
 * writes into the box only the handover text, the Continue in Claude text or the human version, only after he clicks. No API key, no model call here: picks come
 * from the local Relay server through the service worker, or from engine.js (rules) when it is slow or fails, and in a
 * temporary chat. No server at all (Relay closed): no chip, until it answers again.
 */
(function () {
  'use strict';
  if (window.__relayLoaded) return;
  window.__relayLoaded = true;

  // One live copy per page (4 Dec 2026). After an update the extension reloads itself and puts a fresh copy into
  // every open claude.ai tab. The old copy keeps running in its own world with a dead connection, so the new copy
  // tells copies that know this event to stop, and removes any chip or rating row it did not make itself (copies from
  // before this version do not know the event). A copy whose connection died retires on its next message.
  var GEN = 'g' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
  var dead = false;
  var offs = [];       // how to undo each page listener and timer this copy added
  var guard = null;
  try { document.dispatchEvent(new CustomEvent('relay-ext-retire', { detail: GEN })); } catch (e) { /* nothing older */ }

  function on(target, type, fn, opts) {
    target.addEventListener(type, fn, opts);
    offs.push(function () { target.removeEventListener(type, fn, opts); });
  }

  function every(fn, ms) {
    var id = setInterval(function () { if (!dead) fn(); }, ms);
    offs.push(function () { clearInterval(id); });
  }

  function retire() {
    if (dead) return;
    dead = true;
    for (var i = 0; i < offs.length; i++) { try { offs[i](); } catch (e) { /* already gone */ } }
    offs = [];
    if (guard) guard.disconnect();
    var mine = document.querySelectorAll('[data-relay-gen="' + GEN + '"]');
    for (var j = 0; j < mine.length; j++) mine[j].remove();
  }

  function sweepForeign() {
    var nodes = document.querySelectorAll('#relay-chip,#relay-rate,#relay-dock,#relay-free,#relay-human,.relay-hz-btn');
    for (var i = 0; i < nodes.length; i++) if (nodes[i].getAttribute('data-relay-gen') !== GEN) nodes[i].remove();
  }

  function guardPage() {
    on(document, 'relay-ext-retire', function (e) { if (!e || e.detail !== GEN) retire(); });
    sweepForeign();
    try {
      guard = new MutationObserver(function (recs) {   // runs before the next paint: an old copy's chip never shows
        if (dead) return;
        for (var i = 0; i < recs.length; i++) {
          var added = recs[i].addedNodes;
          for (var j = 0; j < added.length; j++) {
            var id = added[j].id;
            if ((id === 'relay-chip' || id === 'relay-rate' || id === 'relay-dock' || id === 'relay-free') && added[j].getAttribute('data-relay-gen') !== GEN) {
              sweepForeign();
              return;
            }
          }
        }
      });
      guard.observe(document.body, { childList: true });
    } catch (e) { /* no observer: the old copy may show a second chip until the page reloads */ }
  }

  function connectionDead() {
    try { return !(chrome.runtime && chrome.runtime.id); } catch (e) { return true; }
  }

  var L = window.RelayLogic;
  var E = window.RelayEngine;
  var T = window.RELAY_TEST || null;   // set only by the DOM tests
  // Click-only (28 Nov 2026): switching by itself opened the page's model menu while he was typing and took the
  // cursor out of the box. Relay changes the model only after his click. Only the old tests turn this on.
  var AUTO_SWITCH = !!(T && T.auto);

  var SEL = {
    // The second of each is Claude Code on the web, the last the label that every page gives it (read live on 29 Dec 2026).
    composer: '[data-testid="chat-input"],[data-testid="code-prompt-input"],[role="textbox"][aria-label="Write your prompt to Claude"]',
    picker: '[data-testid="model-selector-dropdown"],button[aria-haspopup="menu"][aria-label^="Model: "]',
    send: '[data-testid="chat-input-send"],[data-testid="code-prompt-send"],button[aria-label="Send message"]',
    // A reply is still streaming while the stop button exists. Seen live on 28 Nov 2026.
    stop: '[aria-label="Stop response"],[data-testid="stop-button"],[data-testid="code-prompt-stop"]',
    // The composer's attachment thumbnails (rule 72), all changeable from extension storage (key relaySelectors); a
    // selector that matches nothing just means "no attachments read". Seen live: a pasted block is a file-thumbnail
    // with buttons "<label>", "Remove <label>", "Edit <label>" next to it, and its own text is the pasted text.
    // Everything else here is unverified (real files, and how a sent message shows them).
    thumb: '[data-testid="file-thumbnail"],[data-testid="pasted-content"],[data-testid="paste-thumbnail"]',
    thumbName: '[data-testid="file-name"],[class*="file-name"],[class*="filename"]',
    thumbSize: '[data-testid="file-size"],[class*="file-size"]',
    thumbPreview: '[data-testid="pasted-preview"],[data-testid="paste-preview"]',
    // Finished chat turns for Relay's learning. userMsg and replyMsg are lists tried in order (the first one that
    // matches anything is used). A stream is the stop button above or `streaming` (on the reply element itself).
    // Seen live on 28 Nov 2026: the first entry of each list, `streaming`, `actions` (inside the reply element, with
    // a relative time such as "just now"), `replyDone`, `notAnswer` and `temporary`. The other entries are guesses.
    // `notAnswer` also lists guessed marks for other thinking and tool-use blocks (unverified), and sendTurn sends nothing for a reply that still shows a block header it could not strip.
    userMsg: ['[data-testid="user-message"]', '.font-user-message'],
    replyMsg: ['[data-testid="assistant-message"]', '.font-claude-response', '.font-claude-message'],
    streaming: '[data-is-streaming="true"]',
    actions: '[data-testid="message-actions"]',
    replyDone: '[data-testid="message-actions"] [data-testid="action-bar-retry"]',
    doc: '[data-testid="frame-card-open"]',      // the card of an artifact Claude made, seen live 29 Dec 2026
    // parts of a reply that are not it: the first four seen live (the fourth, 30 Nov 2026, is the thinking or tool line
    // above the answer and what it opens), the rest guesses at thinking and tool-use blocks
    notAnswer: '.sr-only,[data-find-omitted],[data-testid="message-actions"],[data-testid="turn-output-row"],[class~="group/status"],' +
      '[data-testid*="thinking"],[data-testid*="thought"],[data-testid*="tool-use"],[data-testid*="tool_use"],' +
      '[data-testid*="tool-call"],[data-testid*="tool-result"],[data-testid*="tool_result"],' +
      '#relay-human,.relay-hz-btn',      // Relay's own card and button under an answer (rule 247)
    temporary: '[data-testid="incognito-frame"],[data-testid="chat-input"][aria-label^="Incognito chat"],button[aria-label="Exit incognito"]'
  };
  // Rule 70: the draft must stay unchanged this long before Relay asks the server: SETTLE_MS in logic.js. Storage key relaySettings
  // { settle_ms } changes it; the DOM tests set RELAY_TEST.settle.
  var SETTLE_MIN = 300;
  var SETTLE_MAX = 10000;
  var settleMs = T && (T.settle != null || T.debounce != null) ? (T.settle != null ? T.settle : T.debounce) : L.SETTLE_MS;
  // Rule 244: one answer, the final one. After this much quiet the instant answer (rules and offline v5, free, no API
  // call) is fetched but never shown: it only stands in when the full answer (after settleMs) does not come. The DOM
  // tests set RELAY_TEST.quick (or leave it off with a short settle, which skips it).
  var QUICK_DEFAULT = 600;
  var quickMs = T && T.quick != null ? T.quick : QUICK_DEFAULT;
  var QUICK_LIMIT = 900;           // the instant answer is a local call: it either comes back fast or the built-in rules answer
  var CONVO_WAIT = 400;            // the chat-size read may not hold the pick back longer than this
  var ATT_POLL = T && T.attPoll != null ? T.attPoll : 400;
  var LATE_MS = T && T.lateMs != null ? T.lateMs : 100;    // Opus still reading: ask again at once, the server holds that call until Opus is done
  var PAUSE_POLL = T && T.pausePoll != null ? T.pausePoll : 3000;     // is Relay still there, paused or started again
  var LATE_ASKS = 2;               // so often at most (the server lets Opus run 12 s in all), then the pick in hand is final
  var WARM_MS = T && T.warmMs != null ? T.warmMs : 3000;   // Relay just started: its hidden Claude Code needs about 2.5 s
  var STEP_WAIT = T && T.stepWait != null ? T.stepWait : 1500;
  var SELF_WAIT = T && T.selfWait != null ? T.selfWait : 8000;
  var STABLE_MS = T && T.stableMs != null ? T.stableMs : 1500;      // stop button gone and reply text unchanged this long
  var REPLY_POLL = T && T.replyPoll != null ? T.replyPoll : 500;
  var QUIET_MAX = 500;                                                      // chats remembered as "don't show again"
  var LONG_STABLE_MS = T && T.longStableMs != null ? T.longStableMs : 6000;   // quiet needed when no action row is found
  var ARM_MS = T && T.armMs != null ? T.armMs : 2000;     // a chat must be watched this long before regenerate or edit counts
  var ANCHOR_MS = T && T.anchorMs != null ? T.anchorMs : 2000;   // the sent message must be on the page this soon
  var SENT_MS = 15000;             // what was in the box counts as "just sent" this long
  var GIVE_UP_MS = 30000;          // quiet with no readable reply this long: the turn is dropped
  var CONTEXT_MAX = 6000;
  var PROMPT_MAX = 100000;         // bytes as sent: /chat_turn refuses a body over 512 KB, and with the context
  var REPLY_MAX = 320000;          // (CONTEXT_MAX) and the file names these two leave room for it
  var DRAFT_MIN = 40;
  var DRAFT_MAX = 20000;
  var ROUTE_LIMIT = T && T.routeLimit != null ? T.routeLimit : 6300;   // a little over the service worker's limit
  var BRAIN_LIMIT = T && T.brainLimit != null ? T.brainLimit : 8300;   // rule 237: the free brain may read with a model (the worker gives up at 8 s)
  var PLACE_GAP = 8;               // the chip keeps this far from the window edges and the message box
  var ROOM_MIN = 220;              // with this much room above the message box the chip scrolls inside rather than cover it
  var MSG_FAILED = 'Could not switch, pick it yourself';
  var MSG_PAUSED = 'Relay: claude.ai changed, routing paused';
  var PENDING_MAX_AGE = 10 * 60 * 1000;

  var state = {
    paused: false,
    serverPaused: false, // the last /route said Relay is paused: show nothing, send no draft
    lastDraftSent: null,
    pick: null,          // { plan, current }
    msg: null,           // { text, bad, undo }
    long: null,          // { tokens, files }
    awaiting: null,      // in-chat handover waiting for his reply
    notice: null,        // one-off line (files to re-attach, budget note)
    autoDone: false,
    suppressed: false,
    settling: false,     // the draft is still changing (or the answer is on its way): show the spinner
    quick: null,         // { typed, plan }: the server's instant answer for the current draft
    closed: null,        // { hadText } after he closes the chip: nothing shown or asked until the box empties
    pos: null,           // { left, top } where he dragged the chip, or null for above the message box
    dockPos: null,       // { left, top } where he dragged the search dock, or null for its place in the top bar
    offer: null,         // what the page's picker offers: { models, efforts, forModel }, read after a failed switch
    unknown: false,      // the model that is set has a name Relay does not know
    needWords: false,    // only a file or a picture in the box: Relay cannot read it, so a line stands in for the pick
    split: null,         // { text, how } from the last settled answer
    copied: false,
    infoOpen: false,     // the Info part: closed for every new draft and after the chip was closed
    busy: false,
    prev: null,          // { model, effort } before the last switch
    lastSource: null,
    shownKey: null,
    chatId: null,
    quiet: false,        // "Don't show this again for this chat": hides the long-chat note and the switch advice (owner, 13 Dec 2026)
    quietKey: null,      // SHA-256 of this chat's id: the only thing kept about the chat
    convo: null,
    convoAt: 0,
    typed: 0,            // counts every change of the draft or its attachments
    seq: 0,
    update: null,        // { version, href }: a new Relay is ready (rule 253)
    updateHidden: null,  // { version, day }: the x on that line, for that version until the next day
    tour: null,          // rule 274: the tour's cards, from the last full pick (null: the tour is off)
    tourStep: 0          // the card shown; kept in memory only
  };

  // Relay Memory search panel (J22). Its words and results live here only: never in storage, never in a draft, and
  // never sent anywhere but the one /memory/search request through the service worker.
  // Free answer (rule 237): the panel with a free model's answer and his follow-ups (free chat, 14 Dec 2026). Its text
  // lives only in the panel, unless he moves the thread to the Relay Free Chat page (this browser's storage only).
  var free = { panel: null, card: null, body: null, foot: null, status: null, box: null, askBtn: null, copyBtn: null,
               side: null, seq: 0, busy: false, thread: null, base: [] };

  // Humanize (rule 247). hidden stays true until storage says otherwise, so a hidden button never flashes.
  // look: draws the card's part choice again when he selects something. run: counts up when he closes a card, which stops a
  // human version that is still waiting to be sent. msg: that message, one at a time.
  var hz = { hidden: true, seen: false, card: null, ref: null, keep: false, busy: false, look: null, frame: null, timer: null, run: 0, msg: '' };

  var mem = {
    installed: null,     // what /memory/status last said (null: not asked yet or no answer)
    chats: 0, page: '',
    askedAt: 0, asking: null,
    panel: null, box: null, list: null, foot: null, card: null,
    words: '', rows: [], sel: -1, clear: true,
    view: 'idle',        // idle | searching | rows | none | down | missing | noserver
    seq: 0, timer: null
  };

  // ------------------------------------------------------------------ small helpers

  function qs(sel, root) { return (root || document).querySelector(sel); }
  function qsa(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }
  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function path() { return (T && T.path) || location.pathname; }

  function waitFor(fn, ms) {
    return new Promise(function (resolve) {
      var t0 = Date.now();
      (function tick() {
        var v = null;
        try { v = fn(); } catch (e) { v = null; }
        if (v) return resolve(v);
        if (Date.now() - t0 >= ms) return resolve(null);
        setTimeout(tick, 25);
      })();
    });
  }

  function withTimeout(p, ms) {
    return new Promise(function (resolve) {
      var done = false;
      var t = setTimeout(function () { if (!done) { done = true; resolve(null); } }, ms);
      p.then(function (v) { if (!done) { done = true; clearTimeout(t); resolve(v); } },
             function () { if (!done) { done = true; clearTimeout(t); resolve(null); } });
    });
  }

  // Ask the service worker (it alone talks to the local server).
  function send(type, body) {
    return new Promise(function (resolve) {
      if (dead) { resolve({ ok: false }); return; }
      if (connectionDead()) { retire(); resolve({ ok: false }); return; }   // the extension was reloaded or removed
      try {
        chrome.runtime.sendMessage({ type: type, body: body }, function (r) {
          if (chrome.runtime.lastError) resolve({ ok: false });
          else resolve(r || { ok: false });
        });
      } catch (e) {
        if (connectionDead()) retire();
        resolve({ ok: false });
      }
    });
  }

  // What is private is held here only, never written to disk (store.hold).
  var ram = Object.create(null);
  var store = {
    hold: function (k, v, priv) {
      delete ram[k];
      if (!priv) return store.set(k, v);
      ram[k] = v;
      return Promise.resolve();
    },
    get: function (k) {
      return new Promise(function (resolve) {
        if (k in ram) return resolve(ram[k]);
        try { chrome.storage.local.get(k, function (o) { resolve((o && o[k]) || null); }); } catch (e) { resolve(null); }
      });
    },
    set: function (k, v) {
      return new Promise(function (resolve) {
        var o = {}; o[k] = v;
        try { chrome.storage.local.set(o, function () { resolve(); }); } catch (e) { resolve(); }
      });
    },
    remove: function (k) {
      return new Promise(function (resolve) {
        if (k in ram) { delete ram[k]; return resolve(); }
        try { chrome.storage.local.remove(k, function () { resolve(); }); } catch (e) { resolve(); }
      });
    }
  };

  function ev(event, model, effort, router) {
    var body = { event: event, surface: surface() };
    if (model) body.model = model;
    if (model) body.value = model;
    if (effort) body.effort = effort;
    if (router) body.router = router;
    send('event', body);
  }

  function go(url) {
    if (T && T.navigate) { T.navigate(url); return; }
    location.assign(url);
  }

  // ------------------------------------------------------------------ page access

  // The message box and the model button stay put: kept while still on the page, not searched for through a long chat.
  var kept = {};
  function one(name) {
    var e = kept[name];
    return e && e.isConnected && e.matches(SEL[name]) ? e : (kept[name] = qs(SEL[name]));
  }

  // The Relay Memory panel's search box is never the message box, whatever the selector (J22): its words are never a draft.
  function composerEl() {
    var c = one('composer');
    return c && mem.panel && mem.panel.contains(c) ? null : c;
  }
  function pickerEl() { return one('picker'); }

  // False only in an incognito chat whose model is plain text or a dead control (seen live on 28 Dec 2026): nothing is
  // broken there, so no alarm; the chip shows its pick without buttons.
  function canSwitch() {
    if (!isTemporary()) return true;
    var p = pickerEl();
    return !!p && !p.disabled && p.getAttribute('aria-disabled') !== 'true' && p.hasAttribute('aria-haspopup');
  }

  function readDraft() {
    var c = composerEl();
    return c && c.textContent ? (c.innerText || c.textContent).replace(/ /g, ' ').trim() : '';
  }

  function currentPick() {
    var p = pickerEl();
    var pick = L.parseLabel(p ? p.getAttribute('aria-label') : '');
    return pick.model || !p ? pick : L.parseLabel(textOf(p));
  }

  function safeQsa(sel, root) {
    try { return qsa(sel, root); } catch (e) { return []; }
  }

  function textOf(el) { return el ? (el.innerText || el.textContent || '') : ''; }

  function outermost(els) {                  // els is in page order, so what is inside a kept one comes right after it
    var last = null;
    return els.filter(function (e) {
      if (last && last !== e && last.contains(e)) return false;
      last = e;
      return true;
    });
  }

  // The "Remove <label>" button next to a thumbnail in the composer, as its label; '' when there is none. Looks a few
  // levels up, only while that box holds this one thumbnail.
  function removeLabel(thumb) {
    for (var box = thumb.parentElement, i = 0; box && i < 3 && safeQsa(SEL.thumb, box).length === 1; box = box.parentElement, i++) {
      var b = box.querySelector('button[aria-label^="Remove "]');
      if (b) return b.getAttribute('aria-label').slice(7).trim();
    }
    return '';
  }

  // Read the composer's thumbnails: pasted blocks and files (rule 72). Never throws. Returns
  // { count, pasted, pasted_chars, blocks, files: [{name, kind, bytes}], names }. A thumbnail that cannot be read
  // still counts in `count`, so the server adds a typical file for it. A thumbnail's own text is never its name (for
  // a pasted block it is the pasted text): with a button label next to it, only the label is read.
  function readAttachments(list) {
    var out = { count: 0, pasted: '', pasted_chars: 0, blocks: 0, files: [], names: [] };
    var els = outermost(list || safeQsa(SEL.thumb));
    out.count = els.length;
    var previews = [];
    els.forEach(function (e) {
      try {
        var nameEl = safeQsa(SEL.thumbName, e)[0], sizeEl = safeQsa(SEL.thumbSize, e)[0], prevEl = safeQsa(SEL.thumbPreview, e)[0];
        var img = e.querySelector('img');
        var label = removeLabel(e), first = label.split(', ')[0];
        var t = L.parseThumb({
          testid: e.getAttribute('data-testid') || '', aria: e.getAttribute('aria-label') || label, text: label || textOf(e),
          name: textOf(nameEl) || (img && img.getAttribute('alt')) || e.getAttribute('title') ||
                (/\.[A-Za-z0-9]{1,6}$/.test(first) ? first : ''),
          size: textOf(sizeEl), preview: prevEl ? (prevEl.textContent || '') : '', hasImage: !!img
        });
        var shown = t.pasted ? L.truncName(label) : t.name;
        if (shown && out.names.length < L.FILES_MAX) out.names.push(shown);
        if (t.pasted) {
          out.blocks++;
          out.pasted_chars += t.chars;
          if (t.preview) previews.push(t.preview);
        } else if (t.name && out.files.length < L.FILES_MAX) {
          out.files.push({ name: t.name, kind: t.kind, bytes: t.bytes });
        }
      } catch (x) { /* an unreadable thumbnail still counts above */ }
    });
    out.pasted = previews.join('\n\n').slice(0, L.PASTED_MAX);
    return out;
  }

  // Something to route: a few typed characters, or a block or file waiting in the box (it has a Remove button; the
  // thumbnails of sent messages or of a project's files do not count).
  function hasDraft(text, thumbs) {
    return text.length >= 3 || (thumbs || safeQsa(SEL.thumb)).some(function (e) { return !!removeLabel(e); });
  }

  // Only files or pictures, no words. A pasted block is words.
  function needsWords() {
    return readDraft().length < 3 && hasDraft('') && !readAttachments().blocks;
  }

  // Changes when a thumbnail is added or removed, so a paste or an attach (which may not fire an input event in
  // the box) restarts the settle wait too.
  function attSignature(thumbs) {
    var a = readAttachments(thumbs);
    return a.count + '|' + a.pasted_chars + '|' + a.files.map(function (f) { return f.name + ':' + f.bytes; }).join(',');
  }

  // Any page with a message box. Never a list of addresses: Code chats and Code projects were left out by one (29 Dec 2026).
  function isChatPage() {
    var p = path();
    return L.isFirstPath(p) || !!L.chatIdFromPath(p) || !!composerEl();
  }

  function isFirst() {
    var p = path();
    return L.isFirstPath(p) || !(L.chatIdFromPath(p) || firstMatches(SEL.userMsg).length || firstMatches(SEL.replyMsg).length);
  }

  // Claude Code on the web. A new one is priced by the server as a new Code chat. An open one has no chat to read here,
  // so its size is the start every Code chat has. shortcut: a longer one is counted too small, until the page shows its size.
  var CODE_START = 99500;
  function onCode() { return /^\/code(\/|$)/.test(path()); }
  function surface() { return onCode() && isFirst() ? 'code' : 'extension'; }
  function chatSize(first) {
    return state.long ? state.long.tokens : state.convo ? L.estimateTokens(state.convo) : onCode() && !first ? CODE_START : 0;
  }

  // Put text into the box (only the handover, only after his click). Uses the editor's own insert command.
  function setComposerText(text) {
    var c = composerEl();
    if (!c) return false;
    c.focus();
    var ok = false;
    try {
      document.execCommand('selectAll', false, null);
      var lines = String(text).split('\n');
      ok = true;
      for (var i = 0; i < lines.length; i++) {
        if (i > 0) document.execCommand('insertParagraph', false, null);
        if (lines[i]) ok = document.execCommand('insertText', false, lines[i]) && ok;
      }
      if (!text) document.execCommand('delete', false, null);    // nothing to type over the selection: clear it
    } catch (e) { ok = false; }
    if (!ok || !readDraft()) {
      c.textContent = text;
      c.dispatchEvent(new Event('input', { bubbles: true }));
    }
    return true;
  }

  // The free thread for Claude goes in before what he is typing: his unsent words stay after it, unless the text holds
  // them already (Continue in Claude starts with the draft that was answered).
  function addToComposer(text) {
    var flat = function (s) { return String(s).replace(/\s+/g, ' ').trim(); };
    var draft = readDraft();
    if (draft && flat(text).indexOf(flat(draft)) < 0) text = String(text).replace(/\s+$/, '') + '\n\n' + draft;
    return setComposerText(text);
  }

  // ------------------------------------------------------------------ the page's own model picker

  function mouseSeq(el, kinds) {
    var r = el.getBoundingClientRect();
    var base = { bubbles: true, cancelable: true, composed: true, button: 0, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 };
    kinds.forEach(function (k) {
      var Ctor = k.indexOf('pointer') === 0 && window.PointerEvent ? window.PointerEvent : MouseEvent;
      var init = Object.assign({}, base);
      if (k.indexOf('pointer') === 0) { init.pointerType = 'mouse'; init.isPrimary = true; }
      if (k === 'pointerdown' || k === 'mousedown') init.buttons = 1;
      el.dispatchEvent(new Ctor(k, init));
    });
  }

  // Radix-style menus open on pointerdown and select on click, so send the whole sequence.
  function press(el) { mouseSeq(el, ['pointerover', 'pointerenter', 'pointermove', 'pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']); }
  function hoverOpen(el) { mouseSeq(el, ['pointerover', 'pointerenter', 'pointermove', 'mouseover']); }

  // A menu row's name and its note are separate elements with no space between them ("EffortLow", "Sonnet 5.5Most
  // efficient"), so its text is read piece by piece and joined with spaces.
  function itemName(el) {
    var aria = el.getAttribute('aria-label'), parts = [], n;
    if (!aria) {
      var walk = document.createTreeWalker(el, 4);   // 4: text nodes only
      while ((n = walk.nextNode())) parts.push(n.nodeValue);
    }
    return (aria || parts.join(' ')).replace(/\s+/g, ' ').trim();
  }

  function menuItems() {
    return qsa('[role="menuitemradio"],[role="menuitem"],[role="option"]').filter(function (el) {
      return !el.closest('[hidden],[aria-hidden="true"],[data-state="closed"]');
    });
  }

  function findItem(rx, notRx) {
    var items = menuItems();
    for (var i = 0; i < items.length; i++) {
      var n = itemName(items[i]);
      if (rx.test(n) && !(notRx && notRx.test(n))) return items[i];
    }
    return null;
  }

  // Among the items whose name matches, the newest version ("Sonnet 5.5" beats "Sonnet 4.5").
  function findNewest(rx) {
    var best = null, bestV = -1;
    menuItems().forEach(function (it) {
      var n = itemName(it);
      if (!rx.test(n)) return;
      var m = /\b(\d+(?:\.\d+)?)\b/.exec(n);
      var v = m ? parseFloat(m[1]) : 0;
      if (v > bestV) { best = it; bestV = v; }
    });
    return best;
  }

  // Only into a menu that stays open (a choice shuts it by itself): on claude.ai/code any other Escape stops the answer.
  async function closeMenu() {
    function open() { return menuItems()[0] || qs('[role="menu"]:not([hidden],[data-state="closed"])'); }
    await waitFor(function () { return !open(); }, 300);
    try {
      var it = open();
      if (it) (it.closest('[role="menu"]') || it).dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }));
    } catch (e) { /* ignore */ }
  }

  async function openPicker() {
    var p = pickerEl();
    if (!p) return false;
    press(p);
    return !!(await waitFor(function () { return menuItems().length > 0; }, STEP_WAIT));
  }

  async function chooseModel(model) {
    var rx = L.modelRegex(model);
    var item = findNewest(rx);
    if (!item) {
      var more = findItem(/^\s*more models\b/i);
      if (!more) return false;
      hoverOpen(more); press(more);
      item = await waitFor(function () { return findNewest(rx); }, STEP_WAIT);
      if (!item) return false;
      await sleep(60);            // let a slower submenu finish listing, then take the newest
      item = findNewest(rx) || item;
    }
    press(item);
    return true;
  }

  async function chooseEffort(level) {
    var rx = L.effortRegex(level);
    if (!rx) return false;
    var trigger = findItem(/^\s*effort\b/i);
    if (!trigger) return false;
    hoverOpen(trigger); press(trigger);
    var item = await waitFor(function () { return findItem(rx, /^\s*(effort|more models)\b/i); }, STEP_WAIT);
    if (!item) return false;
    press(item);
    return true;
  }

  // Read, without choosing anything, which models and effort levels the page's picker lists right now (only after
  // a switch that did not work: the table is always on screen, and opening the menu while he types would take the
  // keyboard from him). Returns { models, efforts, forModel } or null when nothing readable was found; the menu is
  // closed again either way. The effort list belongs to the model that is set now.
  async function probeOffer() {
    var cur = currentPick();
    var offer = { models: {}, efforts: {}, forModel: cur.model };
    function readModels() {
      menuItems().forEach(function (it) {
        var n = itemName(it);
        L.ALL_MODELS.forEach(function (m) { if (L.modelRegex(m).test(n)) offer.models[m] = true; });
      });
    }
    try {
      if (!(await openPicker())) { await closeMenu(); return null; }
      readModels();
      var more = findItem(/^\s*more models\b/i);
      if (more) { hoverOpen(more); press(more); await sleep(150); readModels(); }
      var trigger = findItem(/^\s*effort\b/i);
      if (trigger) {
        hoverOpen(trigger); press(trigger);
        await waitFor(function () {
          return L.EFFORTS.some(function (lvl) { return !!findItem(L.effortRegex(lvl), /^\s*(effort|more models)\b/i); });
        }, STEP_WAIT);
        L.EFFORTS.forEach(function (lvl) {
          if (findItem(L.effortRegex(lvl), /^\s*(effort|more models)\b/i)) offer.efforts[lvl] = true;
        });
      }
    } catch (e) { offer = null; }
    await closeMenu();
    if (!offer || !Object.keys(offer.models).length) return null;
    return offer;
  }

  // Models a switch could not be made to (no paid plan, taken off the menu): greyed until the page is loaded again.
  var shutModels = {};
  function shut(m) {
    if (currentPick().model === m) delete shutModels[m];      // it was only slow
    return !!shutModels[m];
  }

  // Switch the page's picker; verify the picker's own label afterwards. Returns { ok, effortFailed, noModel }.
  // The model menu takes the cursor: after his click, put it back in the message box.
  async function backToBox() {
    await sleep(60);         // after the page's own "focus back to the menu button"
    var box = composerEl();
    if (box) box.focus();
  }

  async function switchTo(model, effort) {
    var before = currentPick();
    try {
      if (before.model !== model) {
        if (!(await openPicker())) { await closeMenu(); return { ok: false }; }
        if (!(await chooseModel(model))) { await closeMenu(); return { ok: false, noModel: true }; }
        var changed = await waitFor(function () { return currentPick().model === model; }, STEP_WAIT);
        await closeMenu();
        if (!changed) return { ok: false, noModel: true };
      }
      var res = { ok: true, effortFailed: false };
      if (effort && currentPick().effort !== effort) {
        var good = false;
        if (await openPicker() && await chooseEffort(effort)) {
          good = !!(await waitFor(function () { return currentPick().effort === effort; }, STEP_WAIT));
        }
        await closeMenu();
        res.effortFailed = !good;
      }
      return res;
    } catch (e) {
      await closeMenu();
      return { ok: false };
    }
  }

  // ------------------------------------------------------------------ chat size (read-only, same origin)

  var orgId = null;

  async function getJson(url) {
    var r = await withTimeout(fetch(url, { credentials: 'include', headers: { Accept: 'application/json' } }), 8000);
    if (!r || !r.ok) return null;
    return withTimeout(r.json(), 8000);
  }

  async function findOrg() {
    if (orgId) return orgId;
    var orgs = await getJson('/api/organizations');
    if (!Array.isArray(orgs) || !orgs.length) return null;
    var chosen = orgs.filter(function (o) { return o && Array.isArray(o.capabilities) && o.capabilities.indexOf('chat') >= 0; })[0] || orgs[0];
    orgId = chosen && chosen.uuid ? chosen.uuid : null;
    return orgId;
  }

  async function getConvo(force) {
    var id = L.chatIdFromPath(path());
    if (!id) return null;
    if (!force && state.convo && state.chatId === id && Date.now() - state.convoAt < 60000) return state.convo;
    var org = await findOrg();
    if (!org) return null;
    var c = await getJson('/api/organizations/' + org + '/chat_conversations/' + id + '?tree=False&rendering_mode=messages');
    if (c && typeof c === 'object') { state.convo = c; state.chatId = id; state.convoAt = Date.now(); return c; }
    return null;
  }

  // Per chat, kept in this browser (chrome.storage.local "relayQuiet", {sha256(chat id): true}); never sent anywhere.
  async function loadQuiet() {
    var id = L.chatIdFromPath(path());
    if (!id) { state.quietKey = null; state.quiet = false; return; }
    try {
      var key = await sha256(id), all = (await store.get('relayQuiet')) || {};
      if (L.chatIdFromPath(path()) !== id) return;       // he moved on while this was read
      state.quietKey = key; state.quiet = all[key] === true;
    } catch (e) { state.quietKey = null; state.quiet = false; }
  }

  async function hideForChat() {
    if (!state.quietKey) return;
    if (!isTemporary()) {                                          // a temporary chat cannot be opened again anyway
      var all = (await store.get('relayQuiet')) || {};
      all[state.quietKey] = true;
      var keys = Object.keys(all);
      while (keys.length > QUIET_MAX) delete all[keys.shift()];    // the oldest go first
      await store.set('relayQuiet', all);
    }
    state.quiet = true;
    render();
  }

  async function refreshLong() {
    await loadQuiet();
    var c = await getConvo(false);
    if (!c) { state.long = null; return; }
    var tokens = L.estimateTokens(c);
    state.long = tokens > L.LONG_TOKENS ? { tokens: tokens, files: L.fileNames(c) } : null;
  }

  // ------------------------------------------------------------------ Relay's text in his Claude profile (read-only, same origin)
  // The setup skips its by-hand Profile step when this finds the text there (profile_check.py). Only one word
  // (match or old) goes to the local server; the profile itself never leaves the page.

  var PROFILE_GAP = 15000;
  var PROFILE_URLS = ['/api/account_profile', '/api/account'];   // wherever claude.ai keeps the preferences
  var profileAt = 0, profileText = null, profileSent = null;

  async function profileCheck() {
    if (T && !T.profile) return;
    if (profileSent === 'match') return;   // found and told: the account is not read again this page
    if (Date.now() - profileAt < PROFILE_GAP) return;
    profileAt = Date.now();
    try {
      if (!profileText) {
        var r = await send('get', { path: '/api/profile_text' });
        if (!(r && r.ok && r.data && typeof r.data.text === 'string' && r.data.text)) return;
        profileText = r.data.text;
      }
      var found = [];
      for (var i = 0; i < PROFILE_URLS.length; i++) {
        var j = await getJson(PROFILE_URLS[i]);
        if (j) found = found.concat(L.markedStrings(j));
        if (L.profileState(found, profileText) === 'match') break;   // the next address is not read
      }
      var st = L.profileState(found, profileText);
      if (st && st !== profileSent) {
        var sent = await send('profile', { state: st });
        if (sent && sent.ok) profileSent = st;
      }
    } catch (e) { /* a help for the setup, never a blocker */ }
  }

  // ------------------------------------------------------------------ the pick

  // Nothing listens on Relay's port (the fetch itself failed): it is closed. A slow answer is an 'AbortError', not this.
  function noServer(r) { return !!r && r.error === 'TypeError'; }

  async function loadPolicy() {
    if (E.hasPolicy()) return true;
    var r = await withTimeout(send('policy'), 3000);
    if (r && r.ok && r.data) { try { E.setPolicy(r.data); } catch (e) { /* no policy */ } }
    return E.hasPolicy();
  }

  async function getPick(text, ctx, fast) {
    var req = { text: text, first: ctx.first, current: ctx.current, chat_tokens: ctx.chatTokens, attachments: ctx.attachments, surface: surface() };
    if (ctx.effort) req.effort = ctx.effort;
    if (fast) req.fast = true;
    // Which chat this is (a hash of its id, as /chat_turn sends it), so the server can tell this chat's last reply
    // from another chat's (the Fable suggestion, rule 221). Not on a new chat, never for a temporary one.
    var cid = !ctx.first && !isPrivate() ? L.chatIdFromPath(path()) : null;
    if (cid) { try { req.chat = await sha256(cid); } catch (e) { /* no hash: the server gets no chat, as before */ } }
    var att = ctx.att;
    if (att) {
      if (att.pasted_chars > 0) req.pasted_chars = att.pasted_chars;
      if (att.pasted) req.pasted = att.pasted;
      if (att.files.length) req.files = att.files;
    }
    // "yes, do it" says nothing on its own: a later message goes with the last exchange (none from a temporary chat).
    if (!ctx.first && !fast && !onCode()) {
      var said = L.lastExchange(pageTurns());
      if (said.length) req.history = said;
    }
    // A temporary (incognito) chat: the draft is never sent to the server (/route may call Haiku, /draft keeps it in
    // memory). The built-in rules answer, from the policy file shipped inside the extension.
    var priv = isPrivate() || wasPrivate(text);       // wasPrivate: the page may bring an unsent draft back later
    var r = priv ? null : await withTimeout(send('route', req), fast ? QUICK_LIMIT : ROUTE_LIMIT);
    if (noServer(r) || (priv && state.serverPaused)) return { paused: true, source: 'server' };   // no Relay, no pick
    if (r && r.ok && r.data && typeof r.data === 'object' && !Array.isArray(r.data)) {
      var plan = L.normalizePlan(r.data, ctx.current);
      if (plan.ok && (plan.paused || Object.keys(plan.options).length)) {
        plan.source = 'server'; plan.asked = ctx.current; plan.chatTokens = ctx.chatTokens;   // for the best pick words
        if (!fast && plan.grid.length) noteTour(r.data.tour);     // the instant answer, a reply without the table and the built-in rules never take the card away
        // Opus is still reading (the server keeps its answer), or the reader was too slow and this is only the rules' guess
        plan.late = !fast && (r.data.reason === 'timeout' || !!(r.data.haiku && r.data.haiku.opus === 'late'));
        // The plan is not up yet: one wait for it (warmEnd), then the rules' pick stands. A reader's answer ends the episode.
        if (r.data.haiku) warmEnd = 0;
        else if (!fast && r.data.reason === 'plan_not_ready') { warmEnd = warmEnd || Date.now() + WARM_MS; plan.warmMs = warmEnd - Date.now(); }
        if (onCode()) plan.freeAnswer = null;      // it needs his project, and its text never goes to a free model
        if (plan.freeAnswer) {           // rule 237: what the Free answer button sends, the same draft the pick read
          plan.freeReq = { text: text, pasted: (att && att.pasted) || '', pasted_chars: (att && att.pasted_chars) || 0,
                           first: ctx.first === true,
                           chat_tokens: ctx.chatTokens || 0, attachments: ctx.attachments || 0 };
          if (!fast) askBrain(plan, text, ctx, att);    // the free brain's word follows; the pick is not held for it
        }
        return plan;
      }
    }
    if (!(await loadPolicy())) return null;
    var local = L.normalizePlan(E.plan(text, { first: ctx.first, current: ctx.current, chatTokens: ctx.chatTokens, attachments: ctx.attachments, lastModel: ctx.current }), ctx.current);
    local.source = 'local';
    return local;
  }

  // Rule 274: the server sends the tour's cards with each pick while the tour is on.
  function noteTour(t) {
    state.tour = Array.isArray(t) ? t.filter(function (s) { return s && Array.isArray(s.rows); }) : null;
    if (!state.tour) state.tourStep = 0;
  }

  // Rule 237 addition (13 Dec 2026): the free brain (POST /free_brain) says whether free models can take this
  // message, part of it, or none, and whether it needs the chat so far. Asked only while the server offers free
  // answers at all (the plan has a free_answer field), never for a temporary chat (getPick asks no server there).
  // A 404 means a Relay without the brain: the old offer rule stands and the brain is not asked again for a while.
  var BRAIN_RETRY_MS = 10 * 60 * 1000;
  var brainOffUntil = 0;

  async function askBrain(plan, text, ctx, att) {
    if (Date.now() < brainOffUntil || isPrivate()) return;
    plan.freePending = true;           // no Free answer row until the final word: it never appears and goes again
    try { await brainWord(plan, text, ctx, att); }
    finally {
      plan.freePending = false;
      if (!dead && state.pick && state.pick.plan === plan) render();
    }
  }

  async function brainWord(plan, text, ctx, att) {
    var turns = ctx.first ? [] : L.priorTurns(pageTurns());
    var body = { text: text, pasted: (att && att.pasted) || '', pasted_chars: (att && att.pasted_chars) || 0,
                 attachments: ctx.attachments || 0, surface: 'chat',
                 files: (att && att.files) || [], prior_turns: turns };
    var r = await withTimeout(send('free_brain', body), BRAIN_LIMIT);
    if (dead || !r) return;
    if (!r.ok) { if (r.status === 404) brainOffUntil = Date.now() + BRAIN_RETRY_MS; return; }
    var br = L.normalizeBrain(r.data);
    if (!br || isPrivate()) return;
    plan.freeAnswer = L.mergeBrain(plan.freeAnswer, br);
    // The chat so far goes with the click only when the brain says it is needed and the message is not private.
    if (plan.freeReq) plan.freeReq.prior_turns = br.contextNeeded && !br.private && turns.length ? turns : null;
  }

  // The last few turns shown on the page, oldest first, uncut. Nothing from a temporary chat, and nothing that was
  // seen in one.
  function pageTurns() {
    if (isPrivate()) return [];
    var els = firstMatches(SEL.userMsg).map(function (e) { return { el: e, role: 'user' }; })
      .concat(firstMatches(SEL.replyMsg).map(function (e) { return { el: e, role: 'assistant' }; }));
    els.sort(function (a, b) { return follows(a.el, b.el) ? -1 : follows(b.el, a.el) ? 1 : 0; });
    return els.slice(-L.TURNS_MAX).map(function (t) {
      var s = t.role === 'user' ? rawText(t.el) : answerText(t.el, rawText);
      return wasPrivate(s) ? null : { role: t.role, text: s };
    }).filter(Boolean);
  }

  function effortFor(plan, model) {
    var t = L.recTarget(plan);
    if (t && t.model === model && plan.recCell) return t.effort;
    var o = plan.options[model];
    return o && o.effort ? o.effort : null;
  }

  // Rule 70: runs once, after the draft has been unchanged for settleMs. The spinner stays until the answer is in.
  async function evaluate() {
    var mine = state.typed;
    var waiting = false;
    try { waiting = await evaluateNow(); }
    finally {
      if (waiting !== true && mine === state.typed && state.settling) { state.settling = false; render(); }   // he has not typed again since
    }
  }

  async function evaluateNow() {
    if (state.paused || state.closed || !isChatPage()) return;
    var mySeq = ++state.seq;
    var text = readDraft();
    if (!hasDraft(text)) { state.pick = null; state.split = null; state.unknown = false; render(); return; }
    var fixed = !canSwitch();
    if (!fixed && (!composerEl() || !pickerEl() || !(qs(SEL.send) || qs(SEL.stop)))) { pause(); return; }   // Stop can stand in for Send while a reply streams
    var cur = currentPick();
    state.unknown = !fixed && !cur.model && !!cur.name;
    state.needWords = needsWords();
    if (state.needWords || (!cur.model && !fixed)) { state.pick = null; state.split = null; render(); return; }
    var first = isFirst();
    if (!first && !state.long) await withTimeout(refreshLong(), CONVO_WAIT);   // v6: never hold the pick back for a slow page read
    if (mySeq !== state.seq) return;
    var tokens = chatSize(first);
    chipTokens = { path: path(), n: tokens };
    var att = readAttachments();
    // The server counts a pasted block once; extra blocks are folded into pasted_chars, so they are not "attachments".
    var attachments = Math.max(0, att.count - Math.max(0, att.blocks - 1));
    var plan = await getPick(text, { first: first, current: cur.model, effort: cur.effort, chatTokens: tokens, attachments: attachments, att: att });
    if (mySeq !== state.seq || state.paused) return;
    // The full answer did not come: the server's best earlier answer for the same draft (it has the table) stands,
    // rather than the built-in rules, which have none.
    if ((!plan || plan.source !== 'server') && state.quick && state.quick.typed === state.typed && !isPrivate()) plan = state.quick.plan;
    state.lastSource = plan ? plan.source : null;
    state.serverPaused = !!(plan && plan.paused);
    if (state.serverPaused) { state.pick = null; state.split = null; render(); return; }   // paused: nothing shown, no draft sent
    if (plan && plan.source === 'server') postDraft(text, cur, tokens);
    // Opus is still reading, or the plan is starting: keep loading and ask again (rule 244)
    if (plan && (plan.late || plan.warmMs > 0) && !state.suppressed) {
      if (lateText !== text) { lateText = text; lateAsks = 0; }
      var wait = plan.warmMs > 0 ? plan.warmMs : lateAsks < LATE_ASKS ? (lateAsks++, LATE_MS) : 0;
      if (wait) {
        state.quick = { typed: state.typed, plan: plan };      // stands if the next ask fails
        state.settling = true; state.pick = null; state.split = null;
        render();
        askLater(state.typed, text, wait);
        return true;
      }
    }
    state.split = plan && plan.source === 'server' && !state.suppressed ? plan.split : null;
    state.copied = false;
    var now0 = currentPick();
    if (!plan || state.suppressed) { state.pick = null; render(); return; }
    if (!L.shouldShow(plan, now0.model, now0.effort)) {
      // Already on the best pick: the table still shows, so he can choose another (rule 83).
      state.pick = plan.source === 'server' && plan.grid.length
        ? { plan: plan, current: now0.model, effort: now0.effort } : null;
      render(); return;
    }
    var now = currentPick();
    if (AUTO_SWITCH && L.shouldAuto(plan, now.model, first, state.autoDone, now.effort) && !shut(L.recTarget(plan).model)) {
      state.autoDone = true;
      state.settling = false;      // the answer is in: the loading line goes while the picker switches
      var t = L.recTarget(plan);
      await doSwitch(t.model, effortFor(plan, t.model), now, true, plan);
      return;
    }
    state.pick = { plan: plan, current: now.model, effort: now.effort };
    var tt = L.recTarget(plan);
    var key = tt.model + '|' + (tt.effort || '') + '|' + now.model;
    if (state.shownKey !== key) { state.shownKey = key; ev('shown', tt.model, effortFor(plan, tt.model), plan.router); }
    state.notice = plan.note || null;
    render();
  }

  function askLater(typed, text, ms) {
    clearTimeout(lateTimer);
    lateTimer = setTimeout(function () {
      if (typed !== state.typed || state.paused || state.closed || readDraft() !== text) return;
      if (state.busy) { askLater(typed, text, LATE_MS); return; }
      evaluate();
    }, ms);
  }

  // The stand-in: same question as evaluateNow but the server is asked for the instant answer (no Haiku call). It is
  // kept for a failed full call and never shown before that (rule 244).
  async function evaluateQuick() {
    var mine = state.typed;
    if (state.paused || state.closed || state.suppressed || state.serverPaused || !isChatPage()) return;
    var text = readDraft();
    if (!hasDraft(text) || !composerEl() || !pickerEl()) return;
    var cur = currentPick();
    if (!cur.model) return;
    var mySeq = state.seq;
    var first = isFirst();
    var tokens = chatSize(first);
    chipTokens = { path: path(), n: tokens };
    var att = readAttachments();
    var attachments = Math.max(0, att.count - Math.max(0, att.blocks - 1));
    var plan = await getPick(text, { first: first, current: cur.model, effort: cur.effort, chatTokens: tokens, attachments: attachments, att: att }, true);
    if (mine !== state.typed || mySeq !== state.seq || state.paused || !plan || plan.paused) return;
    if (plan.source === 'server') state.quick = { typed: mine, plan: plan };
  }

  // The stable draft goes to the local server once per distinct draft (contract 3). Fire and forget: no await,
  // no retry, nothing kept here. Never while paused, never under 40 characters.
  function postDraft(text, cur, tokens) {
    if (state.serverPaused || isPrivate() || wasPrivate(text) || text.length < DRAFT_MIN || text === state.lastDraftSent) return;
    state.lastDraftSent = text;
    send('draft', { text: text.slice(0, DRAFT_MAX), surface: 'extension', model: cur.model, effort: cur.effort || null, chat_tokens: tokens || 0 });
  }

  // Rule 83: after a switch the table stays (with the cell he is on marked "current"), so he can still choose
  // another. Plans without a table (built-in rules, an older server) keep the old behaviour.
  function keepPicks(plan) {
    if (plan && plan.source === 'server' && plan.grid && plan.grid.length) {
      var now = currentPick();
      state.pick = { plan: plan, current: now.model, effort: now.effort };
    } else state.pick = null;
  }

  async function doSwitch(model, effort, before, auto, plan) {
    state.busy = true; render();
    var res = await switchTo(model, effort);
    // It did not work: read what the page's picker lists, so cells it does not offer are greyed.
    if (!res.ok || res.effortFailed) state.offer = (await probeOffer()) || state.offer;
    if (res.noModel) shutModels[model] = true;
    await backToBox();   // last: every menu Relay opened has given the cursor to the menu button
    state.busy = false;
    if (!res.ok) {
      keepPicks(plan);
      state.msg = { text: MSG_FAILED, bad: true };
      ev('failed', model, effort);
    } else {
      state.prev = { model: before.model, effort: before.effort, to: model };    // to: what Relay set
      keepPicks(plan);
      var txt = before.model === model
        ? 'Set ' + L.NAMES[model] + ' to ' + (L.LEVEL_WORDS[effort] || effort || 'its own') + ' effort. '
        : 'Switched from ' + L.NAMES[before.model] + ' to ' + L.NAMES[model] + '. ';
      if (res.effortFailed) txt += 'Could not set the effort level. ';
      state.msg = { text: txt, undo: true };
      ev('switched', model, effort, plan ? plan.router : null);
      if (!auto) ev('chosen', model, effort, plan ? plan.router : null);
    }
    render();
  }

  async function undo() {
    var p = state.prev;
    if (!p) return;
    state.busy = true; render();
    var res = await switchTo(p.model, p.effort);
    await backToBox();
    state.busy = false;
    state.suppressed = true;
    state.pick = null;
    if (res.ok) { state.prev = null; state.msg = { text: 'Back on ' + L.NAMES[p.model] + '. Relay will stay quiet in this chat.', undo: false }; ev('undone', p.model, p.effort); }
    else { state.msg = { text: MSG_FAILED, bad: true, undo: true }; ev('failed', p.model, p.effort); }   // the way back stays
    render();
  }

  // ------------------------------------------------------------------ long chats and handover

  function pendingFor(text, files, project) {
    return store.set('relayPending', { text: text, draft: readDraft(), files: files, project: project || null, at: Date.now() });
  }

  async function continueFresh() {
    var priv = isPrivate(), chat = L.chatIdFromPath(path());
    var convo = await getConvo(true);
    if (L.chatIdFromPath(path()) !== chat) return;     // he moved on while it was read
    if (!convo) { state.msg = { text: 'Could not read this chat, so no summary was made.', bad: true }; render(); return; }
    var files = L.fileNames(convo);
    var project = convo.project_uuid || null;
    state.busy = true; state.notice = 'Asking for a summary...'; render();
    // A temporary chat's text never goes to the server: the summary is asked for inside the chat instead.
    var r = priv ? null : await withTimeout(send('handover', { conversation: L.transcript(convo) }), 35000);
    state.busy = false; state.notice = null;
    if (L.chatIdFromPath(path()) !== chat) { render(); return; }
    var text = r && r.ok && r.data && typeof r.data.text === 'string' ? r.data.text.trim() : '';
    if (text) {
      ev('chosen', null, null, 'handover');
      await pendingFor(text, files, project);
      go(project ? '/project/' + project : '/new');
      return;
    }
    await inChatHandover(convo, files, project);
  }

  // No server, or it refused (sensitive text, budget): ask Haiku inside this chat. He sends the request himself.
  async function inChatHandover(convo, files, project) {
    var before = currentPick();
    state.busy = true; render();
    var priv = isPrivate(), chat = L.chatIdFromPath(path());
    var res = await switchTo('haiku', null);
    state.busy = false;
    if (res.ok) state.prev = before.model ? { model: before.model, effort: before.effort, to: 'haiku' } : null;
    if (L.chatIdFromPath(path()) !== chat) {      // never put the request over another chat's box
      if (res.ok) state.msg = { text: 'Relay switched to Haiku for the summary.', undo: true };
      render(); return;
    }
    if (!res.ok) { state.msg = { text: MSG_FAILED, bad: true }; ev('failed', 'haiku'); render(); return; }
    var draft = readDraft();
    setComposerText(L.HANDOVER_REQUEST);
    state.awaiting = { chat: L.chatIdFromPath(path()), files: files, project: project, draft: draft, before: state.prev, at: Date.now() };
    await store.hold('relayAwaiting', state.awaiting, priv);
    state.msg = { text: 'This chat is on Haiku and the summary request is in the box. Press send yourself, then click Use this summary.', undo: false };
    ev('chosen', 'haiku', null, 'handover');
    render();
  }

  async function useSummary() {
    var a = state.awaiting;
    if (!a) return;
    var priv = isPrivate();
    var convo = await getConvo(true);
    if (state.awaiting !== a || L.chatIdFromPath(path()) !== a.chat) return;     // he left, or cancelled, meanwhile
    var ms = convo ? convo.chat_messages || [] : [];
    var humanReq = false, reply = '';
    for (var i = ms.length - 1; i >= 0; i--) {
      if (ms[i].sender === 'assistant' && !reply && !humanReq) reply = L.msgText(ms[i]).trim();
      if (ms[i].sender === 'human') { humanReq = L.msgText(ms[i]).indexOf(L.HANDOVER_REQUEST.slice(0, 40)) >= 0; break; }
    }
    if (!humanReq || !reply) {
      state.msg = { text: 'No summary yet. Send the request and wait for the reply, then click Use this summary.', bad: true };
      render(); return;
    }
    await store.hold('relayPending', { text: reply, draft: a.draft || '', files: a.files || [], project: a.project || null, at: Date.now(), priv: priv }, priv);
    await store.remove('relayAwaiting');
    state.awaiting = null;
    // Loading a page would drop what is only in memory: he opens the new chat himself, inside this page.
    if (priv) { state.msg = { text: 'The summary is ready. Open a new chat and Relay puts it in the box.' }; render(); return; }
    go(a.project ? '/project/' + a.project : '/new');
  }

  // Cancel: his message and his model come back. Nothing he typed since is lost.
  async function cancelAwaiting() {
    var a = state.awaiting;
    if (!a) return;
    state.awaiting = null; state.msg = null;
    await store.remove('relayAwaiting');
    if (sameWords(readDraft(), L.HANDOVER_REQUEST)) setComposerText(a.draft || '');
    else if (a.draft) addToComposer(a.draft);          // in front of whatever is in the box now
    var back = a.draft ? 'Your message is back' : '';
    var m = a.before && a.before.model;
    if (!m) {                                          // a model Relay does not know: it cannot pick it again
      state.prev = null;
      state.msg = { text: 'Cancelled. ' + (back ? back + '. ' : '') + 'Pick your model yourself.' };
    } else {
      state.busy = true; render();
      var res = await switchTo(m, a.before.effort);
      await backToBox();
      state.busy = false; state.prev = res.ok ? null : a.before;
      state.msg = res.ok ? { text: 'Cancelled. ' + (back ? back + ' and you are' : 'You are') + ' on ' + L.NAMES[m] + ' again.' }
        : { text: MSG_FAILED, bad: true, undo: true };
    }
    render();
  }

  // On a fresh chat page: put a carried handover in the box (his draft goes after it). He sends.
  async function applyPending() {
    var p = await store.get('relayPending');
    if (!p || !L.isFirstPath(path())) return;          // kept until a new chat is opened
    await store.remove('relayPending');
    if (!p.at || Date.now() - p.at > PENDING_MAX_AGE) return;
    var box = await waitFor(composerEl, SELF_WAIT);
    if (!box) return;
    var text = p.text;
    if (p.draft) text += '\n\nMy message:\n' + p.draft;
    addToComposer(text);
    if (p.priv) { carried = ''; privatePage(); }       // private until the chat changes or he empties the box
    var files = Array.isArray(p.files) ? p.files : [];
    state.notice = 'The summary is in the message box. Read it, then send it.' + (files.length ? ' Files in the old chat, re-attach what you need: ' + files.join(', ') + '.' : '');
    render();
  }

  async function restoreAwaiting() {
    var a = await store.get('relayAwaiting');
    var id = L.chatIdFromPath(path());
    if (a && id && a.chat === id) { state.awaiting = a; render(); }
  }

  // ------------------------------------------------------------------ the chip

  var chip = null;

  function ensureChip() {
    if (chip && chip.isConnected) return chip;
    chip = document.createElement('div');
    chip.id = 'relay-chip';
    chip.setAttribute('data-relay-gen', GEN);
    chip.setAttribute('role', 'status');
    document.body.appendChild(chip);
    memCheck(false);                   // is Relay Memory there? (the Search chats button)
    return chip;
  }

  function el(tag, text, cls) {
    var e = document.createElement(tag);
    if (text != null) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  }

  function btn(label, fn, pressed) {
    var b = el('button', label);
    b.type = 'button';
    if (pressed != null) b.setAttribute('aria-pressed', pressed ? 'true' : 'false');
    b.addEventListener('click', function (e) { e.stopPropagation(); fn(); });
    return b;
  }

  // Choose a table cell: sets both the model and the effort in the page's own picker.
  function chooseCell(c, plan) {
    ev('picked', c.model, c.effort, plan.router);   // at his click, whatever the switch then does
    ev('chosen', c.model, c.effort, plan.router);
    if (state.tour) state.tourStep = Math.max(state.tourStep, 2);   // he has chosen a box: that card is done
    doSwitch(c.model, c.effort, currentPick(), false, plan);
  }

  // A button for one table cell: "93% · 0.13x" (the colour carries the rest); the full sentence is the tooltip.
  // A cell the page's picker does not offer stays visible, greyed, saying "not in this app".
  function cellButton(c, plan) {
    var full = L.cellLabel(c);
    var offered = L.cellOffered(c, state.offer) && !shut(c.model);
    var cur = state.pick;
    var same = !!cur && cur.current === c.model && !!cur.effort && cur.effort === c.effort;
    var b = btn(null, function () { chooseCell(c, plan); }, same);
    var pct = Math.round((c.conf || 0) * 100);
    var sub = el('span', null, 'relay-bs');
    sub.appendChild(el('span', (pct ? pct + '%' : '') + (pct && c.idx != null ? ' · ' : '') + (c.idx != null ? L.timesText(c.idx) : ''), 'relay-idx'));
    b.appendChild(sub);
    b.className = 'relay-cell' + (c.rec && offered ? ' relay-rec' : '') + (offered ? '' : ' relay-na');
    b.title = full + (c.rec && offered ? ' (recommended)' : '') + (offered ? '' : ' (not in this app)');
    b.setAttribute('aria-label', b.title);
    if (same) { b.classList.add('relay-current'); b.appendChild(el('span', 'now', 'relay-cur')); }
    if (!offered) { b.disabled = true; b.appendChild(el('span', 'not in this app', 'relay-nai')); }
    return b;
  }

  // The tour (rule 274): one card at a time under the table, two columns. Its words go in as text, never as HTML.
  function tourCard() {
    var n = state.tour ? state.tour.length : 0;
    if (!n) return null;
    var i = Math.min(state.tourStep, n - 1), step = state.tour[i];
    var card = el('div', null, 'relay-row relay-tour');
    card.setAttribute('role', 'group');
    card.setAttribute('aria-label', 'Tour');
    card.setAttribute('aria-live', 'polite');
    card.appendChild(el('span', (i + 1) + ' of ' + n, 'relay-tour-count'));
    card.appendChild(el('b', step.head, 'relay-tour-head'));
    step.rows.forEach(function (r) {
      card.appendChild(el('b', (r || [])[0], 'relay-tour-word'));
      card.appendChild(el('span', (r || [])[1]));
    });
    var acts = el('div', null, 'relay-tour-acts'), last = i === n - 1;
    if (!last) { acts.appendChild(btn('Skip', endTour)); acts.lastChild.className = 'relay-tour-skip'; }
    acts.appendChild(btn(last ? 'Done' : 'Next', last ? endTour : nextCard));
    acts.lastChild.className = 'relay-tour-main';
    card.appendChild(acts);
    return card;
  }

  function nextCard() {
    state.tourStep++;
    render();
    var b = chip.querySelector('.relay-tour-main');   // the redrawn button: the keyboard stays on it
    if (b) b.focus();
  }

  function endTour() {
    noteTour(null);
    render();
    send('tour');        // a failure shows nothing: the next pick says again whether the tour is on
    backToBox();
  }

  // The lines of the Info part: only what applies to what the chip is showing.
  function infoLines(plan) {
    var lines = [], table = plan.grid.length > 0;
    var indexed = table || L.MODELS.some(function (m) { return !!plan.options[m] && plan.options[m].idx != null; });
    if (indexed) lines.push((table ? 'Each box: how sure Relay is · price. ' : '') + L.indexLine(plan.base));
    if (table) lines.push('Gold box: Relay\'s pick. now: what you have selected.');
    if (L.countedNote(plan)) lines.push('The costs assume your current model still has this chat stored.');
    if (plan.routerCost) lines.push(L.routerLine(plan.routerCost));
    return lines;
  }

  // Nothing shown until Relay is started again (the desktop icon).
  function goQuiet() {
    state.serverPaused = true; state.pick = null; state.split = null; state.settling = false; state.infoOpen = false;
    clearTimeout(timer); clearTimeout(qtimer);
    render();
  }

  async function pauseRelay() {
    var r = await withTimeout(send('pause', {}), 3000);
    state.pauseError = !(r && r.ok && r.data && r.data.paused === true);
    if (state.pauseError) render(); else goQuiet();
  }

  // Every few seconds while the tab is seen: Relay may have been paused, closed or started again meanwhile.
  async function checkPause() {
    var r = await withTimeout(send('get', { path: '/api/pause' }), 2500);
    var quiet = noServer(r) ? true : r && r.ok && r.data ? r.data.paused === true : null;   // null (slow): nothing changes
    if (quiet === true && !state.serverPaused) goQuiet();
    else if (quiet === false && state.serverPaused) { state.serverPaused = false; noteChange(); }
  }

  // The footer (the server's one cost line and the Info button) and, when he opened it, the Info part. A split
  // sits in Info because helpers cannot run in a chat.
  function addFooter(root, plan) {
    var note = plan.source === 'local' ? (isTemporary() ? 'Temporary chat: picked in your browser, nothing sent to Relay.'
      : isPrivate() || wasPrivate(readDraft()) ? 'Words from a temporary chat: picked in your browser, nothing sent to Relay.' : 'Relay did not answer, so this is a simpler guess')
      : (plan.routerCost && plan.routerCost.short) || '';
    var lines = infoLines(plan), split = state.split, server = plan.source === 'server', more = lines.length > 0 || !!split || server || hz.hidden;
    if (!note && !more) return;
    var foot = el('div', null, 'relay-row relay-foot');
    if (note) foot.appendChild(el('span', note));
    if (more) {
      var toggle = btn(state.infoOpen ? 'Info ▴' : 'Info ▾', function () {
        state.infoOpen = !state.infoOpen;
        render();
        if (state.infoOpen) chip.scrollTop = chip.scrollHeight;   // a chip that scrolls inside shows what he opened
      });
      toggle.className = 'relay-info-btn';
      toggle.setAttribute('aria-expanded', state.infoOpen ? 'true' : 'false');
      foot.appendChild(toggle);
    }
    root.appendChild(credit());
    root.appendChild(foot);
    if (!more || !state.infoOpen) return;
    var info = el('div', null, 'relay-row relay-info');
    lines.forEach(function (t) { info.appendChild(el('span', t)); });
    if (server) {
      var zrow = el('div', null, 'relay-infoact relay-pause');
      zrow.appendChild(btn('Pause Relay', function () { pauseRelay(); }));
      zrow.appendChild(el('span', state.pauseError ? 'Could not pause Relay' : 'Start it again from Relay on the desktop.'));
      info.appendChild(zrow);
    }
    var hrow = el('div', null, 'relay-infoact relay-hz-set');
    hrow.appendChild(btn(hz.hidden ? 'Show Humanize' : 'Hide Humanize', function () { hzSave(hz.seen, !hz.hidden); render(); }));
    hrow.appendChild(el('span', 'The button under Claude\'s answers.'));
    info.appendChild(hrow);
    var grow = el('div', null, 'relay-infoact');
    grow.appendChild(btn(hatchOff ? 'Cover Stop' : 'Uncover Stop', function () {
      hatchOff = !hatchOff;
      store.set('relayHatch', { off: hatchOff });
      render();
    }));
    grow.appendChild(el('span', 'Stops you pressing Stop by mistake.'));
    info.appendChild(grow);
    if (split) {
      info.appendChild(el('span', split.text, 'relay-infosplit'));
      var act = el('div', null, 'relay-infoact');
      act.appendChild(el('span', 'Helpers run only in the Code tab.'));
      if (split.how) {
        act.appendChild(btn('Copy', function () {
          copyText(split.how).then(function (ok) { state.copied = !!ok; render(); });
        }));
        if (state.copied) act.appendChild(el('span', 'Copied'));
      }
      info.appendChild(act);
    }
    root.appendChild(info);
  }

  // The full table as a heat map (owner, 28 Nov 2026): models as columns, their efforts below, each cell "93% · 13"
  // (confidence and index). The pick is the deepest blue; the others fade with distance from it (L.heatLevels).
  function gridRow(plan) {
    var row = el('div', null, 'relay-row relay-grid');
    var table = el('table');
    var head = el('tr'), byKey = {}, heat = L.heatLevels(plan.grid);
    var models = L.ALL_MODELS.filter(function (m) { return plan.grid.some(function (c) { return c.model === m; }); });
    head.appendChild(el('th', ''));
    models.forEach(function (m) { head.appendChild(el('th', L.NAMES[m])); });
    table.appendChild(head);
    plan.grid.forEach(function (c) { byKey[c.model + '|' + c.effort] = c; });
    L.EFFORTS.forEach(function (e) {
      if (!plan.grid.some(function (c) { return c.effort === e; })) return;
      var tr = el('tr');
      tr.appendChild(el('th', L.LEVEL_WORDS[e]));
      models.forEach(function (m) {
        var td = el('td'), c = byKey[m + '|' + e];
        if (c) {
          var b = cellButton(c, plan);
          if (!b.disabled) b.style.backgroundColor = L.heatColor(heat[m + '|' + e] || 0);
          td.appendChild(b);
        }
        tr.appendChild(td);
      });
      table.appendChild(tr);
    });
    row.appendChild(table);
    return row;
  }

  // Copy text for him to paste himself. Nothing is ever typed into the box.
  async function copyText(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(text); return true; }
    } catch (e) { /* fall through to the older way */ }
    var keep = document.activeElement, ok = false;
    try {
      var ta = document.createElement('textarea');
      ta.value = text; ta.setAttribute('readonly', '');
      ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
      document.body.appendChild(ta); ta.select();
      ok = document.execCommand('copy');
      ta.remove();
    } catch (e) { ok = false; }
    try { if (keep && keep.focus) keep.focus(); } catch (e) { /* ignore */ }
    return ok;
  }

  // The message box with its frame: up to three parents, but never a tall wrapper such as the whole chat column,
  // which would put the chip at the top of the window.
  // The message box he sees: the rounded box around the text area (claude.ai, 29 Nov). Without one, the old guess.
  function boxRect(c) {
    for (var k = 0, e = c.parentElement; k < 10 && e && e !== document.body; k++, e = e.parentElement) {
      if (parseFloat(getComputedStyle(e).borderTopLeftRadius) >= 10) return e.getBoundingClientRect();
    }
    var box = c, inner = c.getBoundingClientRect().height;
    for (var i = 0; i < 3 && box.parentElement && box.parentElement !== document.body; i++) {
      var pr = box.parentElement.getBoundingClientRect();
      if (pr.height > inner + ROOM_MIN) break;
      if (pr.width > 0 && pr.width <= window.innerWidth) box = box.parentElement;
    }
    return box.getBoundingClientRect();
  }

  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

  // The table slims down and wraps its words only when it does not fit the chip (a narrow window, larger text). If
  // one word is still wider than its column, words may break. Nothing is ever outside its box.
  function fitTable() {
    var row = chip.querySelector('.relay-grid');
    chip.classList.remove('relay-tight', 'relay-break');
    if (!row) return;
    ['relay-tight', 'relay-break'].forEach(function (c) { if (row.scrollWidth > row.clientWidth + 1) chip.classList.add(c); });
  }

  var placedAt = '';
  function spot(r) {                       // what the chip's place hangs on; a dragged chip does not follow the box
    var d = document.documentElement;
    return [r && r.top, r && r.right, d.clientWidth, d.clientHeight].join();
  }
  // Placing writes and then measures, so the page lays out again each time: only when the box or the window has moved.
  function follow() {
    if (!chip || chip.getAttribute('data-show') !== '1') return;
    var c = state.pos ? null : composerEl();
    if (spot(c && boxRect(c)) !== placedAt) place();
  }
  var framed = false;
  function followSoon() {                  // once a frame, however many scroll events or keys came in it
    if (framed) return;
    framed = true;
    requestAnimationFrame(function () { framed = false; if (!dead) follow(); });
  }

  // The whole chip is always inside the window. Where he dragged it, or above the message box; when it is too tall
  // for the room there it scrolls inside, and only when that room is too small for the table does it cover the box.
  function place() {
    if (!chip) return;
    // The visible area without any page scrollbar: that is what a fixed element is placed against.
    var root = document.documentElement;
    var keep = chip.scrollTop, vw = root.clientWidth || window.innerWidth, vh = root.clientHeight || window.innerHeight, most = vh - 2 * PLACE_GAP;
    chip.style.maxHeight = '';
    if (state.pos) {
      placedAt = spot(null);
      chip.style.maxWidth = Math.min(780, vw - 2 * PLACE_GAP) + 'px';
      chip.style.maxHeight = most + 'px';
      chip.style.bottom = 'auto';
      fitTable();
      chip.style.left = clamp(state.pos.left, PLACE_GAP, vw - PLACE_GAP - chip.offsetWidth) + 'px';
      chip.style.top = clamp(state.pos.top, PLACE_GAP, vh - PLACE_GAP - chip.offsetHeight) + 'px';
    } else {
      var c = composerEl(), r = c ? boxRect(c) : null;
      placedAt = spot(r);
      var above = r ? Math.max(PLACE_GAP, vh - r.top + PLACE_GAP) : 16;
      chip.style.top = 'auto';
      chip.style.left = PLACE_GAP + 'px';                       // measured here, so nothing squeezes it
      chip.style.maxWidth = Math.min(780, vw - 2 * PLACE_GAP) + 'px';
      fitTable();
      var h = chip.offsetHeight, room = vh - above - PLACE_GAP;
      if (h <= room) chip.style.bottom = above + 'px';
      else if (room >= ROOM_MIN) { chip.style.bottom = above + 'px'; chip.style.maxHeight = room + 'px'; }
      else { chip.style.bottom = Math.max(PLACE_GAP, vh - PLACE_GAP - h) + 'px'; chip.style.maxHeight = most + 'px'; }
      fitTable();                                               // again: a scrollbar takes some of the width
      // Owner, 29 Nov 2026: top right corner of the box, right edges lined up, moved left only as far as the window
      // needs. Done last, because a height limit adds a scrollbar, which widens the chip.
      chip.style.left = clamp(r ? r.right - chip.offsetWidth : 16, PLACE_GAP, vw - PLACE_GAP - chip.offsetWidth) + 'px';
    }
    // Brave keeps an empty sideways scrollbar once the height limit has brought the other one.
    chip.style.overflowX = chip.scrollWidth > chip.clientWidth + 1 ? '' : 'hidden';
    chip.scrollTop = keep;
  }

  // ---- close and drag. Pointer events only; nothing is prevented or blocked.

  function closeChip() {
    state.closed = { hadText: !!readDraft() };
    state.infoOpen = false;
    clearTimeout(timer); clearTimeout(qtimer); clearTimeout(lateTimer);
    state.seq++;                       // an answer still on its way is dropped
    state.settling = false;
    render();
  }

  // Closed with a message in the box: it stays closed until that message is sent or cleared. Closed over an empty
  // box: until he starts the next one. A new chat page also opens it again.
  function checkReopen() {
    if (!state.closed || !!readDraft() === state.closed.hadText) return;
    state.closed = null; state.pick = null; state.split = null; state.msg = null;
    render();
  }

  var drag = null;

  function onButton(e) { return !!(e.target && e.target.closest && e.target.closest('button')); }

  function startDrag(e) {
    if (e.button !== 0 || onButton(e)) return;
    var r = chip.getBoundingClientRect();
    drag = { dx: e.clientX - r.left, dy: e.clientY - r.top, x: e.clientX, y: e.clientY, moved: false };
  }

  function moveDrag(e) {
    if (!drag) return;
    if (e.buttons === 0) { endDrag(); return; }
    if (!drag.moved && Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) < 4) return;
    drag.moved = true;
    state.pos = { left: e.clientX - drag.dx, top: e.clientY - drag.dy };
    place();
  }

  function endDrag() {
    if (!drag) return;
    var moved = drag.moved;
    drag = null;
    if (!moved) return;
    var r = chip.getBoundingClientRect();
    state.pos = { left: Math.round(r.left), top: Math.round(r.top) };
    store.set('relayPos', state.pos);    // kept in this browser for claude.ai
  }

  function resetPos(e) {
    if (onButton(e)) return;
    state.pos = null;
    store.remove('relayPos');
    place();
  }

  function spinner() {
    var s = el('span', null, 'relay-spinner');
    s.setAttribute('aria-hidden', 'true');
    for (var i = 0; i < 4; i++) s.appendChild(el('i'));
    return s;
  }

  // The Relay mark (the icon he picked, 4 Dec 2026: two bars of blue squares, the lower one stepped right), drawn
  // as shapes so the page's policy has nothing to load. No text and no title in it: it is decoration next to "Relay".
  var MARK = [[0, 0, '#1b62ea'], [1, 0, '#164fc0'], [2, 0, '#164fc0'], [3, 0, '#113b95'],
              [2, 3, '#3a7efe'], [3, 3, '#7fabfd'], [4, 3, '#d9e5fa'], [5, 3, '#d9e5fa']];
  function logo() {
    var NS = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('class', 'relay-logo');
    svg.setAttribute('viewBox', '12 12 40 40');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    for (var i = 0; i < MARK.length; i++) {
      for (var row = 0; row < 2; row++) {
        var r = document.createElementNS(NS, 'rect');
        r.setAttribute('x', String(12.875 + 6.5 * MARK[i][0]));
        r.setAttribute('y', String(16.125 + 6.5 * (MARK[i][1] + row)));
        r.setAttribute('width', '5.75');
        r.setAttribute('height', '5.75');
        r.setAttribute('fill', MARK[i][2]);
        svg.appendChild(r);
      }
    }
    return svg;
  }

  // ---- "Relay 5.4 is ready" (rule 253): one slim line in the chip when the chip shows anyway, never a reason to open it.
  // The button only opens a page; installing is the Relay page's own button (the server refuses it from here).
  // Asked an hour apart (the worker keeps that for all tabs), not while he types; it shows with the chip's next drawing.

  var UPDATE_GAP = T && T.updateGap != null ? T.updateGap : 60 * 60 * 1000;
  var UPDATE_LOOK = T && T.updateLook != null ? T.updateLook : 30000;
  var TYPING_MS = T && T.typingMs != null ? T.typingMs : 10000;
  var updateAt = 0, typedAt = 0;

  function today() { var d = new Date(); return [d.getFullYear(), d.getMonth() + 1, d.getDate()].join('-'); }

  async function updateLook() {
    if (Date.now() - typedAt < TYPING_MS || Date.now() - updateAt < UPDATE_GAP) return;
    updateAt = Date.now();
    var r = await send('get', { path: '/api/update' });
    state.update = r && r.ok ? L.updateNews(r.data) : null;
  }

  function updateRow() {
    var u = state.update, h = state.updateHidden;
    if (!u || (h && h.version === u.version && h.day === today())) return null;
    var row = el('div', null, 'relay-row relay-update');
    row.appendChild(el('span', 'Relay ' + u.version + ' is ready'));
    row.appendChild(btn('Update now', function () { openTab(u.href); }));
    var x = btn('×', function () {
      state.updateHidden = { version: u.version, day: today() };
      store.set('relayUpdateHidden', state.updateHidden);
      render();
    });
    x.className = 'relay-x';
    x.title = 'Hide until tomorrow';
    x.setAttribute('aria-label', 'Hide until tomorrow');
    row.appendChild(x);
    return row;
  }

  function credit() { return el('span', 'Built by Chirag', 'relay-by'); }      // rule 273: a tiny watermark in every box

  // The top line: drag handle, the loading words while an answer is on its way, and the close button.
  function barRow(loading) {
    var bar = el('div', null, 'relay-bar');
    bar.title = 'Drag to move. Double-click to put it back above the message box.';
    bar.appendChild(logo());
    bar.appendChild(el('span', 'Relay', 'relay-name'));
    if (loading) {
      var wait = el('span', null, 'relay-spin');
      wait.appendChild(spinner());
      wait.appendChild(el('span', 'Choosing a model...'));
      bar.appendChild(wait);
    }
    var x = btn('×', closeChip);
    x.className = 'relay-x';
    x.title = 'Close. It comes back with your next message.';
    x.setAttribute('aria-label', 'Close Relay');
    bar.appendChild(x);
    bar.addEventListener('pointerdown', startDrag);
    bar.addEventListener('dblclick', resetPos);
    return bar;
  }

  var drawnModel = null;      // the model the last drawing saw, while Relay is closed
  function render() {
    if (dead) return;
    var root = ensureChip(), scrolled = root.scrollTop, was = root.querySelector('.relay-tour-count');
    while (root.firstChild) root.removeChild(root.firstChild);
    // Relay closed or paused: nothing, but what needs no Relay stays: a summary he is waiting for, and the way back
    // from a model Relay switched to (it would stay, with nothing on screen).
    var now = state.serverPaused && state.prev && !state.awaiting ? currentPick().model : null;     // in the summary step Haiku is meant
    drawnModel = now;
    var left = !!now && now === state.prev.to && now !== state.prev.model;          // not a model he picked himself
    if (state.closed || (state.serverPaused && !state.awaiting && !left)) { root.setAttribute('data-show', '0'); return; }
    var any = false;

    var msg = left ? { text: 'You are still on ' + L.NAMES[now] + '. Change it back?', undo: true } : state.serverPaused && !state.awaiting ? null : state.msg;
    if (msg) {
      var row = el('div', null, 'relay-row relay-msg' + (msg.bad ? ' relay-bad' : ''));
      row.appendChild(el('span', msg.text));
      if (msg.undo && state.prev) row.appendChild(btn(left ? 'Change it back' : 'Undo', undo));
      row.appendChild(btn('Dismiss', function () { if (left) state.prev = null; state.msg = null; render(); }));
      root.appendChild(row); any = true;
    }

    var quiet = state.paused || state.suppressed;
    // On its way: the draft is still changing, or the final answer has not come.
    var loading = !quiet && state.settling && !state.serverPaused;

    if (state.busy) {
      var rb = el('div', null, 'relay-row'); rb.appendChild(el('span', state.notice || 'Working...'));
      root.appendChild(rb); any = true;
    }

    if (!state.paused && state.awaiting) {
      var ra = el('div', null, 'relay-row relay-await');
      ra.appendChild(el('span', 'Waiting for the summary from this chat.'));
      ra.appendChild(btn('Use this summary', useSummary));
      ra.appendChild(btn('Cancel', cancelAwaiting));
      root.appendChild(ra); any = true;
    } else if (!state.paused && state.long && !state.busy && !state.quiet) {
      var rl = el('div', null, 'relay-row relay-long');
      rl.appendChild(el('span', 'This chat is long (about ' + Math.round(state.long.tokens / 1000) + 'k tokens).'));
      rl.appendChild(btn('Continue in a fresh chat with a summary', continueFresh));
      if (state.quietKey) rl.appendChild(btn("Don't show this again for this chat", hideForChat));
      if (state.long.files.length) rl.appendChild(el('span', 'Files here: ' + state.long.files.join(', '), 'relay-note'));
      root.appendChild(rl); any = true;
    }

    if (state.notice && !state.busy) {
      var rn = el('div', null, 'relay-row'); rn.appendChild(el('span', state.notice, 'relay-note'));
      rn.appendChild(btn('Dismiss', function () { state.notice = null; render(); }));
      root.appendChild(rn); any = true;
    }

    if (!quiet && state.unknown) {
      var ru = el('div', null, 'relay-row'); ru.appendChild(el('span', 'Relay does not know this model yet. Update Relay.', 'relay-note'));
      root.appendChild(ru); any = true;
    }

    if (!quiet && state.needWords && !state.unknown) {
      var rw = el('div', null, 'relay-row'); rw.appendChild(el('span', "Relay can't read files or pictures. Type what you want, and it picks a model.", 'relay-note'));
      root.appendChild(rw); any = true;
    }

    // Rule 70: while the draft is changing no pick is shown, only the loading line in the top bar.
    if (!state.paused && state.pick && !state.busy && !state.settling) {
      var plan = state.pick.plan;
      // Rule 237, only when a free model can do it. It may come after the table, so it goes where the table does not move:
      // on top while the chip grows upwards from the message box, under the table where he dragged the chip (fixed top).
      var freeOn = !!(plan.freeAnswer && plan.freeAnswer.eligible && !plan.freePending && plan.freeReq && !isPrivate());
      if (freeOn && !state.pos) root.appendChild(freeRow(plan));
      if (plan.grid.length) {
        // Owner, 28 Nov 2026: the whole table of models and efforts, every time, with the best pick also said in words.
        var gone = shut((L.recTarget(plan) || {}).model);
        root.appendChild(el('div', L.bestLine(plan, gone), 'relay-row relay-best'));
        if (plan.fableWhy && !gone) root.appendChild(el('div', plan.fableWhy, 'relay-row relay-best relay-should'));
        var should = state.quiet ? '' : L.switchLine(plan, state.pick.current);
        if (should && !gone) {
          root.appendChild(el('div', should, 'relay-row relay-best relay-should'));
          if (state.quietKey) {
            var rq = el('div', null, 'relay-row relay-quiet');
            rq.appendChild(btn("Don't show this again for this chat", hideForChat));
            root.appendChild(rq);
          }
        }
        var table = gridRow(plan);
        if (plan.why) table.title = plan.why;
        root.appendChild(table);
        var card = tourCard();
        if (card) root.appendChild(card);
      } else {
        // Built-in rules and older servers send no table: the pick in words and a button per model.
        var row2 = el('div', null, 'relay-row relay-pick');
        row2.appendChild(el('span', L.pickText(plan)));
        if (!canSwitch()) row2.appendChild(el('span', 'The model cannot be switched in this incognito chat.', 'relay-note'));
        else L.MODELS.forEach(function (m) {
          var b = btn(L.optionLabel(plan, m), function () {
            var o = plan.options[m];
            ev('chosen', m, o && o.effort, plan.router);
            doSwitch(m, o && o.effort, currentPick(), false, plan);
          }, m === state.pick.current);
          b.disabled = shut(m);
          row2.appendChild(b);
        });
        if (plan.why) row2.title = plan.why;
        root.appendChild(row2);
      }
      if (freeOn && state.pos) root.appendChild(freeRow(plan));
      noteShown(plan);
      addFooter(root, plan);
      any = true;
    }

    var news = any && !loading ? updateRow() : null;
    if (news) root.insertBefore(news, state.pos ? null : root.firstChild);     // on the side the chip grows, like the Free answer row
    if (any || loading) { root.insertBefore(barRow(loading), root.firstChild); any = true; }
    root.setAttribute('data-show', any ? '1' : '0');
    root.scrollTop = scrolled;
    place();
    // Little room (a new chat's box sits mid-page) and the chip scrolls inside: a card that is new is brought into view.
    var card = root.querySelector('.relay-tour');
    if (card && (!was || was.textContent !== card.firstChild.textContent)) card.scrollIntoView({ block: 'nearest' });
  }

  // ---- Relay Memory search panel (J22): search his past chats from claude.ai. One overlay in the middle of the page,
  // like a command palette. Every piece of result text goes in with textContent or text nodes; the matched words are
  // bold through L.markParts. It sends no chat text, so it works the same in a temporary chat.

  var MEM_GAP_MS = 60000;          // /memory/status at most once a minute (first draw and window focus)
  var MEM_TYPE_MS = T && T.memTypeMs != null ? T.memTypeMs : 180;   // quiet after the last key before a search
  var MEM_LIMIT = 8;
  var MEM_PAGE = 'http://127.0.0.1:8740/';

  function memCheck(force) {
    if (mem.asking) return mem.asking;
    if (!force && mem.askedAt && Date.now() - mem.askedAt < MEM_GAP_MS) return Promise.resolve();
    mem.askedAt = Date.now();
    mem.asking = withTimeout(send('memory_status', {}), 7000).then(function (r) {
      mem.asking = null;
      if (dead || !r || !r.ok || !r.data || r.data.ok !== true) return;
      var was = mem.installed;
      mem.installed = r.data.installed === true;
      mem.chats = typeof r.data.chats === 'number' && isFinite(r.data.chats) && r.data.chats >= 0 ? Math.floor(r.data.chats) : 0;
      mem.page = L.memPageUrl(r.data.page) || MEM_PAGE;
      if (was !== mem.installed) renderDock();
      if (mem.panel) memFoot();
    });
    return mem.asking;
  }

  function memOpen() { return !!(mem.panel && mem.panel.isConnected); }

  // ---- the search dock (owner, 13 Dec 2026: "a weird box that I can move around ... somewhere easy to locate with a
  // search icon ... I shouldn't have to move it"). A small round button with a magnifying glass, fixed in the top bar
  // area (a class in chip.css, never over the chat text), only while Relay Memory is installed. Dragging is optional:
  // the place is kept in storage (relayDockPos), a double-click puts it back. The panel opens under it.

  var dock = null, dockDrag = null, dockMoved = false;
  var DOCK_GAP = 8;

  function searchIcon() {
    var NS = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('class', 'relay-dock-icon');
    svg.setAttribute('viewBox', '0 0 20 20');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    var c = document.createElementNS(NS, 'circle');
    c.setAttribute('cx', '8.5'); c.setAttribute('cy', '8.5'); c.setAttribute('r', '5.5');
    var l = document.createElementNS(NS, 'path');
    l.setAttribute('d', 'M12.6 12.6 17 17');
    svg.appendChild(c); svg.appendChild(l);
    return svg;
  }

  function renderDock() {
    if (dead) return;
    if (mem.installed !== true) {
      if (dock) { dock.remove(); dock = null; }
      return;
    }
    if (dock && dock.isConnected) { placeDock(); return; }
    dock = document.createElement('button');
    dock.type = 'button';
    dock.id = 'relay-dock';
    dock.setAttribute('data-relay-gen', GEN);
    dock.title = 'Search my chats (Alt+M)';
    dock.setAttribute('aria-label', 'Search my chats');
    dock.setAttribute('aria-keyshortcuts', 'Alt+M');
    dock.appendChild(searchIcon());
    dock.addEventListener('pointerdown', startDock);
    dock.addEventListener('dblclick', resetDock);
    dock.addEventListener('click', function (e) {
      e.stopPropagation();
      if (dockMoved) { dockMoved = false; return; }     // the end of a drag is not a click
      if (memOpen()) closeMemory(true); else openMemory();
    });
    document.body.appendChild(dock);
    placeDock();
  }

  // Default: the place the style sheet gives it. Dragged: kept inside the window.
  function placeDock() {
    if (!dock) return;
    if (state.dockPos) {
      var root = document.documentElement, vw = root.clientWidth || window.innerWidth, vh = root.clientHeight || window.innerHeight;
      dock.style.right = 'auto';
      dock.style.left = clamp(state.dockPos.left, DOCK_GAP, Math.max(DOCK_GAP, vw - DOCK_GAP - dock.offsetWidth)) + 'px';
      dock.style.top = clamp(state.dockPos.top, DOCK_GAP, Math.max(DOCK_GAP, vh - DOCK_GAP - dock.offsetHeight)) + 'px';
    } else {
      dock.style.left = ''; dock.style.top = ''; dock.style.right = '';
    }
  }

  function startDock(e) {
    if (e.button !== 0) return;
    var r = dock.getBoundingClientRect();
    dockMoved = false;
    dockDrag = { dx: e.clientX - r.left, dy: e.clientY - r.top, x: e.clientX, y: e.clientY, moved: false };
  }

  function moveDock(e) {
    if (!dockDrag) return;
    if (e.buttons === 0) { endDock(); return; }
    if (!dockDrag.moved && Math.abs(e.clientX - dockDrag.x) + Math.abs(e.clientY - dockDrag.y) < 4) return;
    dockDrag.moved = true;
    state.dockPos = { left: e.clientX - dockDrag.dx, top: e.clientY - dockDrag.dy };
    placeDock();
    memAnchor();
  }

  function endDock() {
    if (!dockDrag) return;
    var moved = dockDrag.moved;
    dockDrag = null;
    if (!moved || !dock) return;
    dockMoved = true;
    var r = dock.getBoundingClientRect();
    state.dockPos = { left: Math.round(r.left), top: Math.round(r.top) };
    store.set('relayDockPos', state.dockPos);
  }

  function resetDock() {
    state.dockPos = null;
    dockMoved = false;
    store.remove('relayDockPos');
    placeDock();
    memAnchor();
  }

  // The panel opens under the dock (right edges lined up), or above it when the dock sits low in the window.
  function memAnchor() {
    var card = mem.card;
    if (!card || !card.isConnected) return;
    var root = document.documentElement, vw = root.clientWidth || window.innerWidth, vh = root.clientHeight || window.innerHeight;
    var w = Math.min(720, vw * 0.92);
    if (!dock || !dock.isConnected) {      // no dock (it cannot happen while it is installed): the middle, as before
      card.style.left = Math.max(0, (vw - w) / 2) + 'px'; card.style.top = Math.round(vh * 0.12) + 'px'; card.style.bottom = 'auto';
      card.style.maxHeight = Math.round(vh * 0.88 - 16) + 'px';
      return;
    }
    var r = dock.getBoundingClientRect();
    card.style.left = clamp(r.right - w, DOCK_GAP, Math.max(DOCK_GAP, vw - DOCK_GAP - w)) + 'px';
    if (vh - r.bottom < 260 && r.top > vh - r.bottom) {
      card.style.top = 'auto';
      card.style.bottom = (vh - r.top + DOCK_GAP) + 'px';
      card.style.maxHeight = Math.max(120, r.top - 2 * DOCK_GAP) + 'px';
    } else {
      card.style.bottom = 'auto';
      card.style.top = (r.bottom + DOCK_GAP) + 'px';
      card.style.maxHeight = Math.max(120, vh - r.bottom - 2 * DOCK_GAP) + 'px';
    }
  }

  function onResize() { place(); placeDock(); memAnchor(); freeAnchor(free.card); freeAnchor(hz.card); }

  // ---- Free answer (rule 237). His click sends the draft to Relay on this PC, which runs the privacy gate and asks a
  // free model. The answer shows in a panel beside the composer.
  // Free chat (14 Dec 2026, his choice of options 1, 2, 3 and 5): the panel is a small thread. Under the answers a box
  // takes a follow-up (Ctrl+Enter or Ask; plain Enter is a new line in this box only), sent with the thread so far
  // (L.threadPrior: rule 238's 6 turns and 16,000 characters) and judged again by the server's free brain before any
  // free model sees it; a follow-up it keeps for Claude shows the reason, and nothing is asked. Copy copies the latest
  // answer. Continue in Claude (on his click only) types his first question, the free
  // draft (or a compact transcript) and any follow-up left for Claude into the message box and leaves the cursor at the
  // end: it never presses Enter and never sends (rule 122). Open in side panel keeps the thread in this browser's
  // storage only (never in a temporary chat) and opens the Relay Free Chat page. Model text is only ever textContent.

  function freeRow(plan) {
    var line = L.freeLine(plan.freeAnswer);
    var row = el('div', null, 'relay-row relay-free-row');
    var b = btn(line.label, function () { openFree(plan.freeReq); });
    b.className = 'relay-free-btn relay-free-lit';
    b.title = line.title;
    row.appendChild(b);
    row.appendChild(el('span', 'A free model can do this. Saves your Claude usage.', 'relay-note'));
    return row;
  }

  function freeOpen() { return !!(free.panel && free.panel.isConnected); }

  function freeChatId() {
    var raw = new Uint8Array(10);
    try { crypto.getRandomValues(raw); } catch (e) { for (var i = 0; i < raw.length; i++) raw[i] = Math.floor(Math.random() * 256); }
    return Array.prototype.map.call(raw, function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
  }

  function openFree(req) {
    if (dead || !req) return;
    closeFree(false);
    var temp = isPrivate();
    var wrap = el('div', null, 'relay-free-wrap');
    wrap.id = 'relay-free';
    wrap.setAttribute('data-relay-gen', GEN);
    var card = el('div', null, 'relay-free');
    card.setAttribute('role', 'dialog');
    card.setAttribute('aria-label', 'Free answer');
    var head = el('div', null, 'relay-free-head');
    head.appendChild(el('span', 'Free answer', 'relay-free-title'));
    var tools = el('span', null, 'relay-free-tools');
    var side = null;
    if (!temp) {                                       // a temporary chat's thread is never kept anywhere
      side = btn('Open in side panel', function () { freeToSide(); });
      side.className = 'relay-free-side';
      tools.appendChild(side);
    }
    var x = btn('Close', function () { closeFree(true); });
    x.className = 'relay-free-x';
    tools.appendChild(x);
    head.appendChild(tools);
    var body = el('div', null, 'relay-free-body relay-free-list');
    body.setAttribute('aria-live', 'polite');
    var status = el('div', '', 'relay-free-status');
    var ask = el('div', null, 'relay-free-ask');
    var box = document.createElement('textarea');
    box.className = 'relay-free-input';
    box.rows = 2;
    box.setAttribute('aria-label', 'Ask a follow-up');
    box.placeholder = 'Ask a follow-up. Ctrl+Enter asks.';
    var askBtn = btn('Ask', function () { freeFollow(); });
    askBtn.className = 'relay-free-ask-btn';
    ask.appendChild(box); ask.appendChild(askBtn);
    var foot = el('div', null, 'relay-free-foot');
    var cp = btn('Copy', function () { freeCopy(cp); });
    foot.appendChild(cp);
    foot.appendChild(btn('Continue in Claude', function () { freeContinue(); }));
    foot.appendChild(el('span', 'Free models only. Not sent to Claude.', 'relay-free-by'));
    card.appendChild(head); card.appendChild(body); card.appendChild(status); card.appendChild(ask); card.appendChild(credit()); card.appendChild(foot);
    wrap.appendChild(card);
    free.panel = wrap; free.card = card; free.body = body; free.foot = foot; free.status = status;
    free.box = box; free.askBtn = askBtn; free.copyBtn = cp; free.side = side; free.busy = false;
    free.base = req.prior_turns && req.prior_turns.length && !temp ? req.prior_turns.slice() : [];
    free.thread = { id: freeChatId(), temp: temp, created: Date.now(), turns: [] };
    document.body.appendChild(wrap);
    var question = { role: 'user', text: ((req.text || '').trim() + ((req.pasted || '').trim() ? '\n\n' + req.pasted.trim() : '')), at: Date.now() };
    free.thread.turns.push(question);
    var first = { op: 'answer', text: req.text, pasted: req.pasted, pasted_chars: req.pasted_chars || 0, first: req.first,
                  chat_tokens: req.chat_tokens, attachments: req.attachments, surface: 'extension' };
    if (free.base.length) first.prior_turns = free.base;
    freeAsk(first, question, '');
  }

  // One question to the free models (the first from the chip, or a follow-up from the panel's box).
  function freeAsk(body, question, note) {
    free.busy = true;
    free.status.textContent = 'Asking a free model...';
    free.status.className = 'relay-free-status relay-free-wait';
    renderFree();
    var seq = ++free.seq;
    send('free_answer', body).then(function (r) {
      if (dead || seq !== free.seq || !freeOpen()) return;   // closed or asked again meanwhile
      free.busy = false;
      var got = L.freeReply(r);
      if (got.ok) {
        free.thread.turns.push({ role: 'assistant', text: got.text, by: got.by, model: got.model, id: got.id, at: Date.now() });
        free.status.textContent = note || '';
        free.status.className = 'relay-free-status' + (note ? ' relay-free-wait' : '');
      } else {
        question.refused = got.text;                  // no free answer: Continue in Claude carries this question
        free.status.textContent = got.text + ' Continue in Claude to ask Claude instead.';
        free.status.className = 'relay-free-status relay-free-bad';
      }
      renderFree();
    });
  }

  // His follow-up from the panel's box: the thread so far goes with it, and the server judges it again.
  function freeFollow() {
    if (dead || !freeOpen() || free.busy) return;
    var text = (free.box.value || '').trim();
    if (!text) return;
    var p = L.threadPrior(free.base.concat(free.thread.turns));
    var question = { role: 'user', text: text, at: Date.now() };
    free.thread.turns.push(question);
    free.box.value = '';
    var body = { op: 'answer', text: text, pasted: '', first: false, chat_tokens: 0, attachments: 0, surface: 'extension',
                 thread: true };
    if (p.turns.length) body.prior_turns = p.turns;
    freeAsk(body, question, L.priorNote(p));
  }

  function freeLatest() {
    var turns = free.thread ? free.thread.turns : [];
    for (var i = turns.length - 1; i >= 0; i--) if (turns[i].role === 'assistant') return turns[i];
    return null;
  }

  // The thread, as text only: nothing from the model is read as markup.
  function renderFree() {
    if (!freeOpen()) return;
    var list = free.body;
    while (list.firstChild) list.removeChild(list.firstChild);
    free.thread.turns.forEach(function (t) {
      var item = el('div', null, 'relay-free-turn ' + (t.role === 'user' ? 'relay-free-me' : 'relay-free-ai'));
      if (t.role === 'user') {
        item.appendChild(el('div', 'You', 'relay-free-who'));
        item.appendChild(el('div', t.text, 'relay-free-text'));
        if (t.refused) item.appendChild(el('div', 'No free answer: ' + t.refused, 'relay-free-refused'));
      } else {
        item.appendChild(el('div', t.text, 'relay-free-text'));
        var meta = el('div', null, 'relay-free-meta');
        meta.appendChild(el('span', 'From ' + t.by + (t.model ? ' (' + t.model + ')' : '') + '. Not sent to Claude.', 'relay-free-by'));
        item.appendChild(meta);
      }
      list.appendChild(item);
    });
    list.scrollTop = list.scrollHeight;
    free.status.hidden = !free.status.textContent;
    free.askBtn.disabled = free.busy;
    free.copyBtn.disabled = free.copyBtn.hidden = !freeLatest();   // no answer yet: nothing to copy
    if (free.side) free.side.disabled = free.busy;
    freeAnchor(free.card);
  }

  function freeCopy(cp) {
    var a = freeLatest();
    if (!a) return;
    copyText(a.text).then(function (ok) {
      cp.textContent = ok ? 'Copied' : 'Could not copy';
      if (ok && a.id !== null && a.id !== undefined) send('free_answer', { op: 'verdict', id: a.id, verdict: 'copied' });
    });
  }

  // On his click only: the question, the free draft and any follow-up left for Claude go into the message box, with
  // the cursor at the end. Nothing is pressed and nothing is sent; he reads it, adds what to change and sends it himself.
  function freeContinue() {
    if (dead || !free.thread) return;
    var text = L.continueText(free.thread.turns);
    closeFree(false);
    if (text) addToComposer(text);
    else backToBox();
  }

  // Move the thread to the Relay Free Chat page. The worker opens it first (it needs this click), then the thread is
  // kept in this browser's storage only; the page shows the newest thread it finds there.
  function freeToSide() {
    if (dead || !free.thread || free.thread.temp || free.busy) return;
    var thread = { id: free.thread.id, created: free.thread.created, turns: free.thread.turns.slice() };
    send('free_chat_open', {});
    store.get(L.CHAT_KEY).then(function (have) {
      return store.set(L.CHAT_KEY, L.chatPut(have, thread, Date.now()));
    }).then(function () { if (free.thread && free.thread.id === thread.id) closeFree(true); });
  }

  // Close the panel; with toBox the cursor goes back into the message box (rule 122), nothing else happens there.
  function closeFree(toBox) {
    free.seq++;
    if (free.panel) free.panel.remove();
    free.panel = free.card = free.body = free.foot = free.status = free.box = free.askBtn = free.copyBtn = free.side = null;
    free.thread = null; free.busy = false;
    if (toBox) backToBox();
  }

  // From the worker only (its own messages): Send to Claude on the Relay Free Chat page, or "Use in Claude" under a
  // ChatGPT answer (rule 247).
  function onWorkerMessage(msg, sender, reply) {
    if (dead || !msg || (msg.type !== 'relay_continue' && msg.type !== 'relay_human')) return false;
    var mine = false;
    try { mine = !!sender && sender.id === chrome.runtime.id && !sender.tab; } catch (e) { mine = false; }
    if (mine && msg.type === 'relay_human') {
      var good = typeof msg.text === 'string' && !!msg.text.trim();
      reply({ ok: good && hzResult(msg.text, msg.answer) });
      return false;
    }
    if (!mine || typeof msg.text !== 'string' || !msg.text.trim() || !composerEl()) { reply({ ok: false }); return false; }
    closeFree(false);
    reply({ ok: addToComposer(msg.text.slice(0, L.CONTINUE_MAX)) });
    return false;
  }

  // ------------------------------------------------------------------ Humanize (rule 247)
  // One small button in the action row of every finished answer. The page redraws its rows as it likes, so a slow look
  // (hzSweep) puts back what is missing instead of an observer. The one card (first click, a question, the human version)
  // stands by the message box: at the end of its answer that box hid it, or it was far off the screen. Nothing here takes the focus but sending the human version.

  var HZ_PAGE_MS = T ? 1500 : 20000;       // for a chat Relay has just opened to show its messages
  var HZ_WAIT_MS = T && T.hzWait || 120000;      // for Claude to finish writing
  var HZ_BOX_MS = T ? 500 : 5000;          // for the box to hold the text and switch Send on
  var HZ_SENT_MS = T ? 700 : 10000;        // for the message to show in the chat
  var DOC_WORDS = /\bartifacts?\b|\bpresentation\b|\bslides?\b|\bdeck\b|\bmarkdown\b|\.(?:pptx|docx|pdf|html?|md)\b/i;
  var HZ_TIP = 'Rewrite this answer with your own ChatGPT so it sounds human';

  function hzText(reply) { return L.domText(reply, SEL.notAnswer + ',:has(' + SEL.actions + ')'); }
  function squeezed(s) { return String(s || '').replace(/[\s\u200b\ufeff]+/g, ''); }

  // The part of this answer that he selected, as clean text; '' for none, and when words outside the answer are in it.
  function hzPart(reply) {
    var s = window.getSelection();
    if (!s.rangeCount || s.isCollapsed) return '';
    var all = s.getRangeAt(0), r = all.cloneRange(), box = document.createRange();
    if (!all.intersectsNode(reply)) return '';
    box.selectNodeContents(reply);         // a triple click reaches into the next block, without a word of it
    if (r.compareBoundaryPoints(Range.START_TO_START, box) < 0) r.setStart(reply, 0);
    if (r.compareBoundaryPoints(Range.END_TO_END, box) > 0) r.setEnd(reply, reply.childNodes.length);
    if (squeezed(r.toString()) !== squeezed(all.toString())) return '';
    var e = r.commonAncestorContainer, part = r.cloneContents(), out = document.createElement('div');
    if (e.nodeType !== 1) e = e.parentElement;
    if (e.closest(SEL.notAnswer)) return '';
    for (; e !== reply; e = e.parentElement) { var around = e.cloneNode(false); around.appendChild(part); part = around; }     // a list, a table or code stays one
    out.appendChild(part);
    out.hidden = true;
    reply.appendChild(out);                // for the moment of reading: only on the page is it known which line breaks count
    try { return hzText(out); } finally { out.remove(); }
  }

  // Which answer: its chat, its place on the page and a fingerprint of its words (never the words themselves).
  function hzPrint(text) {
    for (var h = 5381, i = 0; i < text.length; i++) h = ((h * 33) ^ text.charCodeAt(i)) >>> 0;
    return text.length + '.' + h.toString(36);
  }

  function hzFind(ref) {
    if (!ref || ref.path !== path()) return null;
    var all = firstMatches(SEL.replyMsg);
    function same(r) { return !!r && hzPrint(hzText(r)) === ref.print; }
    return same(all[ref.n]) ? all[ref.n] : all.filter(same)[0] || null;
  }

  var hatchOff = false;                    // the glass over Stop (stopguard.js) was turned off in Info
  function hzSave(seen, hidden) {
    hz.seen = seen; hz.hidden = hidden;
    store.set('relayHumanize', { seen: seen, hidden: hidden });
    hzSweep();
  }

  async function hzLoad() {
    var s = await store.get('relayHumanize');
    hz.seen = !!(s && s.seen); hz.hidden = !!(s && s.hidden);
    s = await store.get('relayHatch');
    hatchOff = !!(s && s.off);
    hzSweep();                        // no page change tells the timer that the choice is in
  }

  function hzSweep() {
    if (hz.card) hzPlace();
    var off = hz.hidden || state.serverPaused || !isChatPage(), rows = safeQsa(SEL.actions);
    Array.from(document.getElementsByClassName('relay-hz-btn')).forEach(function (b) {
      if (off || b.getAttribute('data-relay-gen') !== GEN || b.closest(SEL.streaming) || (rows.length && !b.closest(SEL.actions))) b.remove();
    });
    if (off || (rows.length && rows.every(function (r) { return r.querySelector('.relay-hz-btn'); }))) return;
    var all = firstMatches(SEL.replyMsg), last = all[all.length - 1], asked = firstMatches(SEL.userMsg).pop();
    var busy = qs(SEL.stop) || safeQsa(SEL.streaming).length;
    // A Code project shows no action rows: there the button stands at the end of the answer itself.
    (rows.length ? rows : all).forEach(function (row) {
      // Claude Code keeps the newest answer's row below the list, outside that answer.
      var tail = row.closest('[data-testid="transcript-tail-actions"]') && !(asked && last && follows(last, asked));
      var reply = tail ? last : all.filter(function (r) { return r.contains(row); })[0];
      if (!reply || (busy && reply === last) || row.querySelector('.relay-hz-btn')) return;
      var b = btn('Humanize', function () { hzClick(reply); });
      b.className = 'relay-hz-btn';
      b.title = HZ_TIP;
      b.setAttribute('aria-label', 'Humanize: ' + HZ_TIP);
      b.setAttribute('data-relay-gen', GEN);
      row.appendChild(b);
    });
  }

  function hzClick(reply) {
    if (hz.busy) return;
    var text = hzText(reply), ref = { path: path(), n: firstMatches(SEL.replyMsg).indexOf(reply), print: hzPrint(text) };
    if (!text) { hzCard(ref, 'Humanize', 'There is no text in this answer to rewrite.', []); return; }
    if (hz.seen) { hzStart(text, ref, reply); return; }
    hzCard(ref, 'Humanize', 'Humanize opens ChatGPT in a new tab and asks it to make this answer sound more human. It uses your ' +
      'own ChatGPT account, free or paid. The text goes to OpenAI.', [
      btn('Continue', function () { hzSave(true, false); hzStart(text, ref, reply); }),
      btn('Hide this button', function () {
        hzSave(true, true);
        hzCard(ref, 'Humanize', 'The button is hidden. To show it again later: type a message, open Info on the Relay box above ' +
          'the message box and press Show Humanize.', [btn('Show it again', function () { hzSave(true, false); hzClose(); })]);
      })]);
  }

  // Rule 267: a finished document has its words outside the chat, so Claude writes them out first. That answer starts with
  // DOC_MARK and goes to ChatGPT like any other; ref.doc says that its human version belongs back in the document.
  function hzStart(text, ref, reply) {
    var at = text.indexOf(L.DOC_MARK);
    if (at >= 0 && at < 400) { ref.doc = true; hzCheck(text.slice(at + L.DOC_MARK.length).trim(), ref); return; }
    var doc = DOC_WORDS.test(text) || qs(SEL.doc);
    function picked() { return hzPart(reply.isConnected ? reply : hzFind(ref) || reply); }
    var part = btn('', function () {
      var t = picked();
      if (t) hzCheck(t, Object.assign({}, ref, { part: L.humanPart(t) }));
    });
    var all = btn('All of it', function () { hzCheck(text, ref); }), was = null;
    hzCard(ref, 'Humanize', '', [all, part].concat(doc ? [
      btn('Whole document', function () {
        hzCard(ref, 'Humanize', (addToComposer(L.DOC_ASK) ? 'The request is in the message box. Send it' : (copyText(L.DOC_ASK),
          'Relay could not write in the message box. The request is copied: paste it and send it')) + ', and when Claude has ' +
          'written the text out, click Humanize under that answer.', []);
      })] : []));
    hz.look = function () {
      var t = picked(), w = t ? t.split(/\s+/) : [], body = hz.card.querySelector('.relay-human-text');
      if (t === was) return;                 // the example's highlight moves once, not at every click on the page
      was = t;
      part.disabled = !t;
      part.textContent = 'Only the marked part' + (t ? ' (' + w.length + (w.length === 1 ? ' word)' : ' words)') : '');
      part.className = t ? 'relay-human-main' : ''; all.className = t ? '' : 'relay-human-main';
      body.textContent = t ? 'You marked this part:' : 'Want only a part? Drag your mouse over it in the answer, like this:';
      var show = el('div', t ? '' : 'Some words of the answer, ', 'relay-human-part');
      show.appendChild(el('mark', !t ? 'the part you want' : w.length > 24 ? w.slice(0, 12).join(' ') + ' \u2026 ' + w.slice(-12).join(' ') : w.join(' ')));
      if (!t) show.appendChild(document.createTextNode(', and the rest.'));
      body.appendChild(show);
      if (doc) body.appendChild(document.createTextNode('This chat has a document too. For that, Claude writes its text out first.'));
    };
    hz.frame = reply.isConnected ? reply : hzFind(ref) || reply;
    hz.frame.setAttribute('data-relay-hz', '');       // a frame around the answer: where he can mark
    hz.look();
  }

  function hzCheck(text, ref) {
    if (!L.hasSecret(text)) { hzOpen(text, ref); return; }
    hzCard(ref, 'Humanize', 'This text seems to hold a password, a key or a card number. It would go to ChatGPT (OpenAI).', [
      btn('Cancel', hzClose), btn('Send it anyway', function () { hzOpen(text, ref); })]);
  }

  async function hzOpen(text, ref) {
    if (hz.busy) return;
    hz.busy = true;
    var r = await send('humanize_open', { text: text, answer: ref });
    hz.busy = false;
    if (dead) return;
    if (r && r.ok) hzClose();
    else hzCard(ref, 'Humanize', r && r.error === 'long' ? 'This answer is too long for one ChatGPT message (over 100,000 characters).'
      : 'Relay could not open ChatGPT. Reload this page and try again.', []);
  }

  // "Use in Claude" was pressed under a ChatGPT answer: his click to send it here (rule 297). One at a time: false for
  // another text while one is still on its way.
  function hzResult(text, ref) {
    var msg = (ref && ref.doc ? L.DOC_USE : L.humanUse(ref && ref.part)) + text;
    if (hz.msg) return hz.msg === msg;
    hz.msg = msg;
    hzDeliver(msg, text, ref || {}).catch(function () { hzSay('Relay could not send it. Look in the message box.', text); })
      .then(function () { hz.msg = ''; });
    return true;
  }

  // A line by the message box about the human version. `text`: what Copy copies; without it the line goes by itself.
  function hzSay(line, text) {
    var cp = btn('Copy', function () {
      copyText(text).then(function (ok) { cp.textContent = ok ? 'Copied' : 'Could not copy'; });
    });
    hzCard(null, 'Human version', line, text ? [cp] : [], true);
    var card = hz.card;
    if (!text) setTimeout(function () { if (hz.card === card) hzClose(); }, 6000);
  }

  // Sends it only while the chat it came from is open, Claude is not writing and the box holds this message and nothing
  // else. Send is pressed in one place, once; "Sent" is said when the message is seen in the chat.
  async function hzDeliver(msg, text, ref) {
    var run = hz.run, plain = function (s) { return String(s).replace(/[^\p{L}\p{N}]+/gu, ''); }, want = [msg, msg.replace(/^[\s>]*\d+[.)]\s+/gm, '')].map(plain);      // the page may show a numbered list, whose numbers are no text
    function here() { return ref.path === path() && (/[\w-]{20,}/.test(ref.path) || !!hzFind(ref)); }     // a chat with no address of its own: only by its answer
    function busy() { return !!(qs(SEL.stop) || safeQsa(SEL.streaming).length); }
    function there() { return firstMatches(SEL.userMsg).some(function (u) { var t = plain(rawText(u)); return want.some(function (w) { return t.indexOf(w) >= 0; }); }); }
    function files() { return safeQsa(SEL.thumb).some(function (e) { return !!removeLabel(e); }); }
    function ours() { return squeezed(readDraft()) === squeezed(msg); }
    function his() { return files() || (!!readDraft() && !ours()); }
    function stopped() { return dead || run !== hz.run; }
    function sendButton() { return safeQsa(SEL.send).filter(function (b) { return !b.disabled && b.getAttribute('aria-disabled') !== 'true'; })[0]; }

    hzSay('Relay is putting it in this chat.', text);
    await waitFor(function () { return stopped() || !here() || (!document.hidden && composerEl() && firstMatches(SEL.replyMsg).length); }, HZ_PAGE_MS);
    if (!stopped() && here() && !his() && !there() && busy()) {
      hzSay('Claude is still writing. Relay sends the human version when it has finished.', text);
      for (var end = Date.now() + HZ_WAIT_MS; Date.now() < end && !stopped() && here() && !his() && busy();) await sleep(T ? 25 : 500);
    }
    if (stopped()) return;
    if (!here() || !composerEl()) { hzSay('The chat it came from is not open here, so Relay sent nothing.', text); return; }
    if (there()) { hzSay('It is already in this chat.'); return; }
    if (his()) {
      if (squeezed(readDraft()).indexOf(squeezed(msg)) < 0) setComposerText(readDraft() ? msg + '\n\n' + readDraft() : msg);
      hzSay('You had your own words or files in the message box, so Relay did not send it. The human version is in the box with them.', text);
      return;
    }
    if (!ours()) setComposerText(msg);
    function ready() { return ours() && !files() && !busy() && here() && sendButton(); }
    if (!(await waitFor(ready, HZ_BOX_MS)) || stopped() || !ready()) { hzSay('It is in the message box. Press Enter to send it.', text); return; }
    ready().click();
    if (await waitFor(there, HZ_SENT_MS)) hzSay('Sent.');
    else hzSay(ours() ? 'It is in the message box. Press Enter to send it.'
      : 'Relay pressed Send but cannot see the message in the chat. Look there before you send it again.', text);
  }

  function hzCard(ref, title, text, buttons, keep) {
    hzClose();
    var card = el('div', null, 'relay-human');
    card.id = 'relay-human';
    card.setAttribute('data-relay-gen', GEN);
    card.setAttribute('role', 'region');
    card.setAttribute('aria-label', title);
    var head = el('div', null, 'relay-human-head');
    head.appendChild(el('span', title, 'relay-human-title'));
    head.appendChild(btn('Close', function () { if (keep) hz.run++; hzClose(); }));      // a question's Close stops no sending
    var body = el('div', text, 'relay-human-text');    // text only: nothing from a page or a model is read as markup
    body.setAttribute('aria-live', 'polite');
    if (keep) { body.tabIndex = 0; body.setAttribute('role', 'group'); body.setAttribute('aria-label', title); }   // a long one scrolls: keys must reach it
    card.appendChild(head); card.appendChild(body); card.appendChild(credit());
    if (buttons.length) {
      var foot = el('div', null, 'relay-human-foot');
      buttons.forEach(function (b) { foot.appendChild(b); });
      buttons[0].className = 'relay-human-main';
      card.appendChild(foot);
    }
    hz.card = card; hz.ref = ref; hz.keep = !!keep;
    hzPlace();
  }

  // A question goes when its answer is gone (another chat, scrolled out); what is said about the human version (keep) stays.
  function hzPlace() {
    if (!hz.keep && !hzFind(hz.ref)) { hzClose(); return; }
    if (hz.card.isConnected) return;
    document.body.appendChild(hz.card);
    freeAnchor(hz.card);
  }

  function hzClose() {
    if (hz.card) hz.card.remove();
    if (hz.frame) hz.frame.removeAttribute('data-relay-hz');
    hz.card = hz.ref = hz.look = hz.frame = null;
  }

  // Beside the composer: to its right when there is room, else just above it.
  function freeAnchor(card) {
    if (!card || !card.isConnected) return;
    var root = document.documentElement, vw = root.clientWidth || window.innerWidth, vh = root.clientHeight || window.innerHeight;
    var c = composerEl(), r = c ? boxRect(c) : null;
    var w = Math.min(560, vw - 2 * PLACE_GAP);
    if (r && vw - r.right >= 340 + 2 * PLACE_GAP) {
      w = Math.min(w, vw - r.right - 2 * PLACE_GAP);
      card.style.left = (r.right + PLACE_GAP) + 'px';
      card.style.top = 'auto';
      card.style.bottom = Math.max(PLACE_GAP, vh - r.bottom) + 'px';
      card.style.maxHeight = Math.max(160, r.bottom - 2 * PLACE_GAP) + 'px';
    } else {
      var above = r ? Math.max(PLACE_GAP, vh - r.top + PLACE_GAP) : 120;
      card.style.left = clamp(r ? r.left : (vw - w) / 2, PLACE_GAP, Math.max(PLACE_GAP, vw - PLACE_GAP - w)) + 'px';
      card.style.top = 'auto';
      card.style.bottom = above + 'px';
      card.style.maxHeight = Math.max(160, vh - above - 2 * PLACE_GAP) + 'px';
    }
    card.style.width = w + 'px';
  }

  function openTab(href) {
    if (T && T.openTab) { T.openTab(href); return; }
    window.open(href, '_blank', 'noopener,noreferrer');
  }

  function openMemory() {
    if (dead) return;
    if (memOpen()) { mem.box.focus(); return; }
    var wrap = el('div', null, 'relay-mem-wrap');
    wrap.id = 'relay-memory';
    wrap.setAttribute('data-relay-gen', GEN);
    var panel = el('div', null, 'relay-mem');
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'true');
    panel.setAttribute('aria-label', 'Search your chats');
    var box = document.createElement('input');
    box.type = 'text';
    box.className = 'relay-mem-q';
    box.placeholder = 'Search your chats';
    box.setAttribute('aria-label', 'Search your chats');
    box.setAttribute('autocomplete', 'off');
    box.setAttribute('spellcheck', 'false');
    box.setAttribute('aria-controls', 'relay-mem-list');
    box.addEventListener('input', memTyped);
    var list = el('div', null, 'relay-mem-list');
    list.id = 'relay-mem-list';
    list.setAttribute('role', 'listbox');
    list.setAttribute('aria-label', 'Chats found');
    var foot = el('div', null, 'relay-mem-foot');
    panel.appendChild(box); panel.appendChild(list); panel.appendChild(foot);
    wrap.appendChild(panel);
    wrap.addEventListener('click', function (e) { if (e.target === wrap) closeMemory(true); });   // a click outside
    panel.addEventListener('click', function (e) {   // a click on a line or an empty spot keeps the typing in the box
      if (!(e.target && e.target.closest && e.target.closest('button')) && mem.box) mem.box.focus();
    });
    mem.card = panel;
    mem.panel = wrap; mem.box = box; mem.list = list; mem.foot = foot;
    mem.words = ''; mem.rows = []; mem.sel = -1; mem.clear = true; mem.view = 'idle';
    document.body.appendChild(wrap);
    memAnchor();
    box.focus();
    memDraw();
    memFoot();
    memCheck(false);
  }

  // Esc, a click outside or opening a row: the panel goes, its words and results with it, and (rule 122) the cursor
  // goes back into the message box with the same helper the model picker uses.
  function closeMemory(toBox) {
    clearTimeout(mem.timer);
    mem.seq++;                         // an answer still on its way is dropped
    if (mem.panel) mem.panel.remove();
    mem.panel = mem.box = mem.list = mem.foot = mem.card = null;
    mem.words = ''; mem.rows = []; mem.sel = -1; mem.view = 'idle';
    if (toBox) backToBox();
  }

  function memTyped() {
    if (!memOpen()) return;
    mem.words = mem.box.value;
    mem.seq++;                         // an answer for older words is thrown away
    clearTimeout(mem.timer);
    if (mem.words.trim().length < 2) {
      mem.rows = []; mem.sel = -1; mem.view = 'idle';
      memDraw();
      return;
    }
    var seq = mem.seq;
    mem.timer = setTimeout(function () { memSearch(seq); }, MEM_TYPE_MS);
  }

  async function memSearch(seq) {
    if (!memOpen() || seq !== mem.seq) return;
    var words = mem.words.trim();
    if (words.length < 2) return;
    mem.view = 'searching';
    memDraw();
    var r = await send('memory_search', { q: words, limit: MEM_LIMIT });
    if (dead || !memOpen() || seq !== mem.seq) return;   // closed, or he typed more meanwhile
    var d = r && r.ok && r.data && typeof r.data === 'object' ? r.data : null;
    if (!d) { mem.rows = []; mem.view = 'noserver'; }
    else if (d.ok !== true) {
      mem.rows = [];
      mem.view = d.why === 'not_installed' ? 'missing' : 'down';
    } else {
      mem.rows = L.memoryRows(d);
      mem.clear = d.clear_match !== false;
      mem.view = mem.rows.length ? 'rows' : 'none';
    }
    mem.sel = mem.rows.length ? 0 : -1;
    memDraw();
    memCheck(false);                   // the count under the list, at most once a minute
  }

  function memLine(text, cls) { return el('div', text, 'relay-mem-line' + (cls ? ' ' + cls : '')); }

  function memDraw() {
    var list = mem.list;
    if (!list) return;
    while (list.firstChild) list.removeChild(list.firstChild);
    mem.box.removeAttribute('aria-activedescendant');
    var v = mem.view;
    if (v === 'idle') list.appendChild(memLine('Type to search your chats'));
    else if (v === 'searching') list.appendChild(memLine('Searching...'));
    else if (v === 'none') list.appendChild(memLine('Nothing found'));
    else if (v === 'missing') list.appendChild(memLine('Relay Memory is not installed'));
    else if (v === 'noserver') list.appendChild(memLine('Relay did not answer'));
    else if (v === 'down') {
      var line = memLine('Relay Memory is not running', 'relay-mem-down');
      var start = btn('Start it', function () {   // asks again; the server starts the page
        mem.seq++; clearTimeout(mem.timer);
        memSearch(mem.seq);
        if (mem.box) mem.box.focus();
      });
      start.className = 'relay-mem-start';
      line.appendChild(start);
      list.appendChild(line);
    }
    if (v === 'rows' || (v === 'searching' && mem.rows.length)) {
      if (!mem.clear) list.appendChild(memLine('No clear match. Closest chats:'));
      mem.rows.forEach(function (row, i) { list.appendChild(memRow(row, i)); });
      memMark();
    }
  }

  function memRow(row, i) {
    var item = el('div', null, 'relay-mem-row');
    item.id = 'relay-mem-opt-' + i;
    item.setAttribute('role', 'option');
    item.appendChild(el('div', row.title, 'relay-mem-title'));
    var meta = [row.label, row.date].filter(function (s) { return !!s; }).join(' · ');
    if (meta) item.appendChild(el('div', meta, 'relay-mem-meta'));
    if (row.snippet) {
      var sn = el('div', null, 'relay-mem-snip');
      L.markParts(row.snippet, row.marks).forEach(function (p) {
        sn.appendChild(p.bold ? el('b', p.text) : document.createTextNode(p.text));
      });
      item.appendChild(sn);
    }
    if (!row.url && row.resume_cmd) {
      var cp = btn('Copy resume command', function () {
        copyText(row.resume_cmd).then(function (ok) { cp.textContent = ok ? 'Copied' : 'Could not copy'; });
      });
      cp.className = 'relay-mem-copy';
      item.appendChild(cp);
    }
    item.addEventListener('click', function (e) { memGo(i, !!(e.ctrlKey || e.metaKey)); });
    return item;
  }

  function memMark() {
    if (!mem.list) return;
    var items = mem.list.querySelectorAll('.relay-mem-row');
    for (var i = 0; i < items.length; i++) {
      var on = i === mem.sel;
      items[i].classList.toggle('relay-mem-sel', on);
      items[i].setAttribute('aria-selected', on ? 'true' : 'false');
      if (on) {
        mem.box.setAttribute('aria-activedescendant', items[i].id);
        try { items[i].scrollIntoView({ block: 'nearest' }); } catch (e) { /* old browser */ }
      }
    }
  }

  function memMove(step) {
    var n = mem.rows.length;
    if (!n) return;
    mem.sel = ((mem.sel < 0 ? (step > 0 ? -1 : 0) : mem.sel) + step + n) % n;
    memMark();
  }

  // A claude.ai chat opens in this tab (a new one with Ctrl); a Claude Code session on Relay Memory's page, in a new tab.
  function memGo(i, ctrl) {
    var o = L.memoryOpen(mem.rows[i], ctrl);
    if (!o) return;
    if (o.newTab) { openTab(o.href); closeMemory(true); return; }
    closeMemory(false);
    go(o.href);
  }

  function memFoot() {
    var foot = mem.foot;
    if (!foot) return;
    while (foot.firstChild) foot.removeChild(foot.firstChild);
    var n = mem.chats;
    var b = btn((n ? n + (n === 1 ? ' chat' : ' chats') + ' · ' : '') + 'Open Relay Memory', function () {
      openTab(mem.page || MEM_PAGE);
      closeMemory(true);
    });
    b.className = 'relay-mem-open';
    foot.appendChild(b);
    foot.appendChild(credit());
  }

  // This file's one key listener (on the window, before the page's own): it returns at once unless the key is exactly Alt+M
  // or the key was pressed inside the panel. It never reads or changes the message box, and Enter in the message box
  // is never handled (rule 122). Keys typed in the panel stop here, so the page (its Enter handler too) never sees them.
  function onMemoryKey(e) {
    if (dead || !e) return;
    var t = e.target;
    if (free.box && t === free.box) {          // the Free answer panel's own box: Ctrl+Enter asks, Enter is a new line
      e.stopPropagation();
      if (!e.isComposing && e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); freeFollow(); }
      return;
    }
    if (memOpen() && e.key === 'Escape') {   // wherever the focus is: the panel is modal
      e.stopPropagation(); e.preventDefault(); closeMemory(true);
      return;
    }
    if (memOpen() && t && t.nodeType === 1 && mem.panel.contains(t)) {
      e.stopPropagation();
      if (e.isComposing) return;
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); memMove(e.key === 'ArrowDown' ? 1 : -1); }
      else if (e.key === 'Enter' && t === mem.box) {
        e.preventDefault();
        if (mem.sel >= 0) memGo(mem.sel, !!(e.ctrlKey || e.metaKey));
      }
      return;
    }
    if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.repeat) return;
    if (e.code !== 'KeyM' && String(e.key || '').toLowerCase() !== 'm') return;
    if (mem.installed === true) {
      e.preventDefault();              // on a Mac, Alt+M would otherwise type a letter into the box
      e.stopPropagation();
      openMemory();
      return;
    }
    memCheck(false).then(function () { if (mem.installed === true) openMemory(); });
  }

  // ------------------------------------------------------------------ finished turns, for Relay's learning
  // When a reply he asked for while Relay was watching has finished, that one turn is read from the page and sent to
  // the local server (through the service worker). Read only: nothing here types, clicks, focuses or changes the
  // page. Polled, no observer: while a reply streams only the stream signals are looked at (after the first moment).
  // Anything doubtful sends nothing.

  var typed = null;        // what was last seen in the message box: { path, at, text, pick, shown, att, users, lastEl, lastPrompt }
  var onScreen = null;     // the pick the chip has shown since the box was last empty, or null: none appeared yet
  var chipTokens = null;   // { path, n }: the chat size the chip last asked with
  var stopAt = 0;          // when he last pressed Stop under a reply
  var idle = null;         // the last quiet look at the open chat: { path, since, prompt, reply }
  var turn = null;         // the reply being followed
  var sentTurns = {};
  var privateWords = Object.create(null);   // typed or shown in a temporary chat (memory only): never sent, wherever it shows later
  var privateEls = new WeakSet();
  var carried = null;       // words from a temporary chat were put in an ordinary one: its chat id, '' while it is new
  var unsent = null;        // those words as last seen in the new chat's box: the page may bring them back until they are sent

  function firstMatches(list) {
    for (var i = 0; i < list.length; i++) {
      var els = safeQsa(list[i]);
      if (els.length) return outermost(els);
    }
    return [];
  }

  // b comes after a on the page and is not inside it.
  function follows(a, b) {
    var pos = a.compareDocumentPosition(b);
    return !!(pos & 4) && !(pos & 16);
  }

  function rawText(el) { return ((el && el.textContent) || '').trim(); }

  // A reply element also holds a screen-reader heading ("Claude responded: ...") and the action row. Only the rest is
  // the answer. `read` is textOf (as shown) or rawText (cheap).
  function answerText(el, read) {
    if (!el.querySelector(SEL.notAnswer)) return read(el).trim();
    return Array.prototype.map.call(el.childNodes, function (n) {
      if (n.nodeType === 3) return n.textContent.trim();
      if (n.nodeType !== 1 || n.matches(SEL.notAnswer) || n.querySelector(SEL.actions)) return '';
      return answerText(n, read);
    }).filter(Boolean).join('\n');
  }

  // A header of a thinking or tool-use block (a button or summary such as "Thought process") that notAnswer did not
  // strip: its text would travel as part of the answer. Unsure means send nothing (the reply is dropped).
  var BLOCK_HEAD = /^(thought process|thinking\b|thought for\b|extended thinking|searched the web|searching the web|web search|used \d+ tools?|used (a|an|the) [^.]{0,40}tool|ran (code|a command|\d+ commands?)|running (code|a command))/i;
  function hasBlockHead(el) {
    return safeQsa('button,summary,[role="button"]', el).some(function (h) {
      return !h.closest(SEL.notAnswer) && BLOCK_HEAD.test(rawText(h).slice(0, 80));
    });
  }

  // The last message he sent and the reply under it. A reply is only ever taken from after that message.
  function lookTurn() {
    var users = firstMatches(SEL.userMsg), all = firstMatches(SEL.replyMsg), last = users[users.length - 1] || null;
    var replies = last ? all.filter(function (r) { return follows(last, r); }) : [];
    return { users: users, all: all, last: last, replies: replies, prompt: last ? rawText(last) : null,
             reply: replies.map(function (r) { return answerText(r, rawText); }).join('\n').trim() };
  }

  function tight(s) { return String(s || '').replace(/\s+/g, '').slice(0, 200); }
  function letters(s) { return String(s || '').replace(/[^\p{L}]+/gu, '').slice(0, 200); }

  // The same words in the box and in the sent message (the page may drop markdown marks and line breaks).
  function sameWords(a, b) {
    if (tight(a) && tight(a) === tight(b)) return true;
    return letters(a).length >= 8 && letters(a) === letters(b);
  }

  function isTemporary() {
    var search = T && T.search != null ? T.search : location.search;
    return /[?&](incognito|temporary)(=|&|$)/i.test(search) || safeQsa(SEL.temporary).length > 0;
  }

  function remember(s) {
    if (tight(s)) privateWords[tight(s)] = true;
    if (letters(s).length >= 8) privateWords['~' + letters(s)] = true;
  }

  function wasPrivate(s) { return !!privateWords[tight(s)] || !!privateWords['~' + letters(s)]; }

  // The one test for "goes to no server and no disk": a temporary chat, or a chat its words were carried into.
  function isPrivate() { return carried !== null || isTemporary(); }

  // In a temporary chat nothing is followed; what is typed or shown there is only remembered, to be refused later.
  function privatePage() {
    if (!isPrivate()) return false;
    var words = readDraft(), users = firstMatches(SEL.userMsg);
    if (carried === '' && words) unsent = words;
    else if (carried && unsent && users.some(function (u) { return sameWords(unsent, rawText(u)); })) unsent = null;
    remember(words);
    users.forEach(function (u) { privateEls.add(u); remember(rawText(u)); });
    typed = null; idle = null; turn = null;
    return true;
  }

  // The composer's own thumbnails: those in the largest box around the message box that holds no message.
  function composerAttachments() {
    var box = composerEl();
    if (!box || !safeQsa(SEL.thumb).length) return readAttachments([]);
    var msgs = firstMatches(SEL.userMsg).concat(firstMatches(SEL.replyMsg));
    while (box.parentElement && !msgs.some(function (m) { return box.parentElement.contains(m); })) box = box.parentElement;
    return readAttachments(safeQsa(SEL.thumb, box));
  }

  // Called each time a pick is drawn. With a draft in the box it belongs to that message.
  function noteShown(plan) {
    var best = (L.recTarget(plan) || {}).model || plan.rec;
    if (!readDraft()) return;
    onScreen = L.MODELS.indexOf(best) < 0 ? null : best;      // fable is not recorded, nor is an older pick kept over it
    if (typed && typed.path === path()) typed.shown = onScreen;
  }

  // Passive: only notes that he pressed Stop (such a reply is unfinished, so it is never judged).
  function noteStop(e) {
    if (e.target && e.target.closest && e.target.closest(SEL.stop)) stopAt = Date.now();
  }

  // Called while he types and by the attachment poll; an emptied box (a send) leaves the last look in place.
  function noteTyped(withAttachments) {
    if (privatePage() || !isChatPage()) return;
    var text = readDraft(), p = path();
    if (!text) return;
    // On a keystroke what was already seen for this message is kept (its thumbnails, and the messages that were on
    // the page before it); the first keystroke and the attachment poll read them again.
    var keep = !withAttachments && typed && typed.path === p ? typed : null;
    var users = keep ? null : firstMatches(SEL.userMsg);
    typed = { path: p, at: Date.now(), text: text, pick: currentPick(), shown: onScreen, att: keep ? keep.att : composerAttachments(),
              users: keep ? keep.users : users.length, lastEl: keep ? keep.lastEl : users[users.length - 1] || null,
              lastPrompt: keep ? keep.lastPrompt : rawText(users[users.length - 1]) };
  }

  // The message that was just in the box is now on the page as a new message. This does not depend on catching the
  // reply while it streams: a very short one can come and go between two looks.
  function justSent(t, p, now) {
    if (!typed || !t.last || now - typed.at > SENT_MS || readDraft() === typed.text) return false;
    // A new chat whose address changed before this look: only a longer message, alone in that chat.
    if (typed.path !== p && !(L.isFirstPath(typed.path) && t.users.length === 1 && typed.text.length >= 20)) return false;
    var isNew = t.users.length > typed.users || (t.last !== typed.lastEl && t.prompt !== typed.lastPrompt);
    return isNew && sameWords(typed.text, t.prompt);
  }

  // The model shown when the message was sent: the look from just before. A picker that now says otherwise: unsure.
  // Only known for a message tied to what was in the box (retry and edit may run on a model the picker does not show).
  function pickAtSend(was) {
    var now = currentPick();
    if (!was || !was.model || (now.model && now.model !== was.model)) return { model: null, effort: null };
    return { model: was.model, effort: now.model && now.effort !== was.effort ? null : was.effort };
  }

  function startTurn(now, p) {
    var chat = L.chatIdFromPath(p);
    var sent = typed && now - typed.at <= SENT_MS && (typed.path === p || L.isFirstPath(typed.path)) ? typed : null;
    var base = idle && idle.path === p && idle.since && now - idle.since >= ARM_MS ? idle : null;
    typed = null;                    // used once: a later regenerate cannot borrow it
    var size = chipTokens && chipTokens.path === p && (chipTokens.n > 0 || L.isFirstPath(p)) ? chipTokens.n : null;
    return { path: p, chat: chat, sent: sent, base: base, pick: pickAtSend(sent && sent.pick), tokens: size, from: sent ? sent.at : now,
             anchor: null, anchorUntil: now + ANCHOR_MS, sig: null, quietSince: 0, wasQuiet: false, streamed: false };
  }

  function learnPoll() {
    if (privatePage()) return;
    if (!isChatPage()) { turn = null; idle = null; return; }
    var now = Date.now(), p = path(), streaming = !!qs(SEL.stop) || safeQsa(SEL.streaming).length > 0;
    if (!turn) {
      var sentAlready = null;
      if (!streaming) {
        var seen = lookTurn();
        if (justSent(seen, p, now)) sentAlready = seen.prompt;
        else {
          if (!idle || idle.path !== p) idle = { path: p, since: 0 };
          if (seen.prompt === null) idle.since = 0;
          else if (!idle.since) idle.since = now;
          idle.prompt = seen.prompt; idle.reply = seen.reply;
          return;
        }
      }
      turn = startTurn(now, p);
      turn.anchor = sentAlready;
    }
    // Never mix chats: leaving drops the turn. The one allowed change is a new chat getting its own address.
    var chat = L.chatIdFromPath(p);
    if (turn.chat ? chat !== turn.chat : (!chat && p !== turn.path)) { turn = null; idle = null; return; }
    if (!turn.chat && chat) turn.chat = chat;

    var seenNow = null;
    // Which message this reply belongs to is fixed early. If the list later shows another one (scrolled away,
    // re-rendered, another chat), nothing is sent.
    if (now <= turn.anchorUntil) {
      seenNow = lookTurn();
      var typedNow = !!(turn.sent && seenNow.last && sameWords(turn.sent.text, seenNow.prompt));
      if (seenNow.last && (typedNow || p === turn.path)) turn.anchor = seenNow.prompt;
    }
    if (streaming) {
      turn.streamed = true;
      // He sent the next message before the last reply had settled: follow the new one.
      if (turn.wasQuiet && typed) {
        var next = lookTurn();
        if (next.prompt !== turn.anchor && sameWords(typed.text, next.prompt)) {
          turn = startTurn(now, p); turn.anchor = next.prompt; turn.streamed = true; return;
        }
      }
      turn.quietSince = 0; return;
    }

    turn.wasQuiet = true;
    var t = seenNow || lookTurn();
    var sig = t.prompt + '\n' + t.reply;
    if (!turn.quietSince || sig !== turn.sig) { turn.quietSince = now; turn.sig = sig; return; }
    var quiet = now - turn.quietSince;
    if (!t.reply) { if (quiet >= GIVE_UP_MS) turn = null; return; }
    var lastReply = t.replies[t.replies.length - 1];
    var done = !!lastReply.querySelector(SEL.replyDone);
    // Never seen streaming: only the finished reply's own action row counts as proof that it is complete.
    if (!turn.streamed && !done) { if (quiet >= GIVE_UP_MS) turn = null; return; }
    if (quiet < (done ? STABLE_MS : LONG_STABLE_MS)) return;
    var finished = turn;
    turn = null;
    idle = { path: p, since: now - ARM_MS, prompt: t.prompt, reply: t.reply };
    sendTurn(finished, t);
  }

  // The attachments of the sent message: thumbnails between the message before it and its reply.
  function sentThumbs(t) {
    var before = t.users.slice(0, -1).concat(t.all.filter(function (r) { return follows(r, t.last); }));
    return safeQsa(SEL.thumb).filter(function (th) {
      return before.every(function (m) { return follows(m, th); }) && follows(th, t.replies[0]);
    });
  }

  // The earlier messages on the page, newest kept, at most CONTEXT_MAX characters.
  function contextOf(t) {
    var list = t.users.slice(0, -1).map(function (e) { return { who: 'User: ', el: e }; })
      .concat(t.all.filter(function (r) { return follows(r, t.last); }).map(function (e) { return { who: 'Claude: ', el: e }; }));
    list.sort(function (a, b) { return follows(a.el, b.el) ? -1 : 1; });
    var parts = [], len = 0;
    for (var i = list.length - 1; i >= 0 && len < CONTEXT_MAX; i--) {
      var s = list[i].who + (list[i].who === 'Claude: ' ? answerText(list[i].el, textOf) : textOf(list[i].el).trim());
      parts.unshift(s);
      len += s.length + 2;
    }
    return parts.join('\n\n').slice(-CONTEXT_MAX);
  }

  // At most max bytes of s as it travels (JSON, UTF-8): its start (a third) and its end, as the judge clips.
  function clipBytes(s, max) {
    var enc = new TextEncoder();
    function fits(x) { return enc.encode(JSON.stringify(x)).length <= max; }
    if (s.length <= max && fits(s)) return s;
    var chars = Array.from(s), lo = 0, hi = Math.min(chars.length, max), best = '';
    while (lo <= hi) {
      var k = (lo + hi) >> 1, head = Math.floor(k / 3);
      var x = chars.slice(0, head).join('') + '\n[middle shortened]\n' + chars.slice(chars.length - (k - head)).join('');
      if (fits(x)) { best = x; lo = k + 1; } else hi = k - 1;
    }
    return best;
  }

  async function sha256(s) {
    var buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(s));
    return Array.prototype.map.call(new Uint8Array(buf), function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
  }

  // Everything is read from the page before the first await, so a later change of page cannot slip in.
  async function sendTurn(f, t) {
    if (!f.chat || f.anchor === null || t.prompt !== f.anchor) return;
    if (wasPrivate(t.prompt) || t.users.some(function (u) { return privateEls.has(u); })) return;
    if (t.replies.some(hasBlockHead)) return;
    if (L.isHuman(t.prompt)) return;       // Relay's own message (rule 297), not his
    // Either it is what was just in the box (a draft from the new-chat page only fits a chat with that one message),
    // or a chat already being watched changed under a stream (retry, edit).
    var typedHere = !!(f.sent && (f.sent.path === f.path || t.users.length === 1) && sameWords(f.sent.text, t.prompt));
    if (!typedHere && !(f.base && (t.prompt !== f.base.prompt || t.reply !== f.base.reply))) return;
    var own = readAttachments(sentThumbs(t));
    var box = typedHere && f.sent.att ? f.sent.att : { count: 0, files: [] };
    var names = [];
    (box.names || []).concat(own.names).forEach(function (n) { if (names.indexOf(n) < 0) names.push(n); });
    var body = {
      surface: 'web', chat: null, turn: null,
      prompt: clipBytes(textOf(t.last).trim(), PROMPT_MAX),
      reply: clipBytes(t.replies.map(function (r) { return answerText(r, textOf); }).join('\n').trim(), REPLY_MAX),
      context: contextOf(t), model: typedHere ? f.pick.model : null, effort: typedHere ? f.pick.effort : null,
      attachments: names.slice(0, L.FILES_MAX).map(function (n) { return n.slice(0, 200); }),
      // The extension never opens a file or a whole pasted block, so any of them is unread.
      unread_attachments: Math.max(own.count, box.count) > 0
    };
    if (typedHere) {                     // only for a message seen in the box: what was on the chip when he sent it
      body.shown = f.sent.shown || 'none';
      if (f.tokens != null) body.chat_tokens = f.tokens;
    }
    if (stopAt >= f.from) body.unfinished = true;
    if (!body.prompt || !body.reply) return;
    try {
      var settings = await store.get('relaySettings');
      if (settings && settings.learn_chats === false) return;
      if (state.serverPaused) return;
      var ps = await withTimeout(send('get', { path: '/api/pause' }), 2500);
      if (ps && ps.ok && ps.data && ps.data.paused) return;
      body.chat = await sha256(f.chat);
      body.turn = await sha256([f.chat, body.prompt, body.reply].join('\u0000'));
      if (sentTurns[body.turn]) return;
      sentTurns[body.turn] = true;
      send('chat_turn', body);       // fire and forget: if the server is off it is dropped
    } catch (e) { /* drop silently */ }
  }

  // ------------------------------------------------------------------ self-check and wiring

  function pause() {
    if (state.paused) return;
    state.paused = true;
    state.pick = null; state.long = null; state.awaiting = null; state.settling = false; state.split = null;
    var shown = false;
    try { shown = sessionStorage.getItem('relayPausedShown') === '1'; sessionStorage.setItem('relayPausedShown', '1'); } catch (e) { /* ignore */ }
    state.msg = shown ? null : { text: MSG_PAUSED, bad: true };
    render();
  }

  function pageReady() { return !!composerEl() && (!!pickerEl() || !canSwitch()); }

  // The page was only slow (28 Dec 2026: over 8 s on a busy PC, and the warning then stayed for good): start again.
  function resumeIfReady() {
    if (!state.paused || !isChatPage() || !pageReady()) return;
    try { sessionStorage.removeItem('relayPausedShown'); } catch (e) { /* ignore */ }
    onUrlChange();
  }

  async function selfCheck() {
    if (!isChatPage()) return true;
    var ok = await waitFor(pageReady, SELF_WAIT);
    if (!ok) { if (canSwitch()) pause(); return false; }
    return true;
  }

  // Rule 70: every change of the draft restarts the wait. While it runs the chip shows only the loading line and
  // no call is made; one call goes out when the draft has been unchanged for settleMs.
  var timer = null, qtimer = null, lateTimer = null, lateText = null, lateAsks = 0, warmEnd = 0;
  // The box's text at the last noteChange. Text can come without an input event (a draft claude.ai puts back, dictated
  // speech, some pastes: 28 Dec 2026, no chip for any of them), so pollAttachments compares it too.
  var notedText = null;
  function boxText() { var c = composerEl(); return c ? c.textContent : ''; }
  function noteChange() {
    var loading = state.settling && !!chip && chip.isConnected;
    notedText = boxText();
    if (!readDraft()) onScreen = null;
    if (state.paused || !isChatPage()) return;
    checkReopen();
    if (state.closed) return;
    state.typed++;
    state.infoOpen = false;            // a new draft: Info starts closed again
    state.seq++;                       // an answer still on its way is out of date now
    clearTimeout(timer); clearTimeout(qtimer); clearTimeout(lateTimer);
    var bare = needsWords();
    state.needWords = state.needWords && bare;
    state.settling = !state.suppressed && !state.serverPaused && !bare && hasDraft(readDraft());
    if (!state.settling) { state.pick = null; state.split = null; }
    if (!(loading && state.settling)) render();      // already loading: another key changes nothing on the chip
    timer = setTimeout(evaluate, settleMs);
    if (state.settling && settleMs > quickMs + 150) qtimer = setTimeout(evaluateQuick, quickMs);
  }

  function onInput(e) {
    var c = composerEl();
    if (!c || !e.target || !(e.target === c || c.contains(e.target))) return;
    typedAt = Date.now();
    lookHref();                        // typed before the next look at the address: the old chat's privacy must not decide
    if (carried === '' && !readDraft() && !firstMatches(SEL.userMsg).length) carried = unsent = null;
    noteTyped(false);
    noteChange();
    followSoon();                      // the message box grows as he types
  }

  // A long chat is thousands of elements: a look that found nothing new is not made again until the page or the address
  // changes. stamp() takes the changes not yet delivered too, so it is never behind.
  var edits = 0, watch = new MutationObserver(function () { edits++; });
  function stamp() {
    if (watch.takeRecords().length) edits++;
    return edits + ' ' + path() + (T && T.search != null ? T.search : location.search);
  }
  function onChange(fn, waiting) {         // waiting(): fn is timing something, so it runs on a still page too
    var seen = null, again = false;
    return function () {
      var now = stamp(), busy = !!(waiting && waiting());
      if (now === seen && !busy && !again) return;
      seen = now;
      again = busy;                        // one more look after it is done: what it was too busy to see is still there
      fn();
    };
  }

  var lastAtt = null, hadDraft = false, polled = null;
  function pollAttachments() {
    if (!document.hidden) follow();    // the message box can move without a resize or scroll event
    var now = stamp(), text = boxText();
    if (document.hidden || (now === polled && (typed || !text))) {     // nothing to read again
      if (typed && text) typed.at = Date.now();                        // what was in the box is still there
      return;
    }
    polled = now;
    noteTyped(true);
    resumeIfReady();
    if (state.serverPaused && state.prev && !state.awaiting && !state.busy && currentPick().model !== drawnModel) render();
    if (state.paused || !isChatPage()) return;
    checkReopen();                     // sending empties the box without an input event
    var sig, has;
    try { var thumbs = safeQsa(SEL.thumb); sig = attSignature(thumbs); has = hasDraft(readDraft(), thumbs); } catch (e) { return; }
    // Ctrl+A, Delete can empty the box without an input event too: the table goes, and the Undo notice with it.
    var emptied = hadDraft && !has && !!composerEl();
    if (emptied) onScreen = null;
    if (emptied && state.msg && state.msg.undo) state.msg = null;
    if (emptied) lateText = null;
    // He changed the model in the page's own picker: the "now" in the table follows, unless Relay is switching itself.
    if (state.pick && !state.busy && !emptied) {
      var cp = currentPick();
      if (cp.model && (cp.model !== state.pick.current || (cp.effort || null) !== (state.pick.effort || null))) {
        state.pick.current = cp.model; state.pick.effort = cp.effort;
        render();
      }
    }
    if (emptied || (has && boxText() !== notedText && pageReady()) || (lastAtt !== null && sig !== lastAtt && (has || state.pick || state.settling))) noteChange();
    lastAtt = sig;
    hadDraft = has;
  }

  // settle_ms from extension storage: relaySettings { settle_ms }. Out-of-range or missing values keep the default.
  async function loadSettings() {
    if (!(T && (T.settle != null || T.debounce != null))) {      // the DOM tests fix their own wait
      var s = await store.get('relaySettings');
      var n = s && typeof s === 'object' ? +s.settle_ms : NaN;
      if (isFinite(n) && n >= SETTLE_MIN && n <= SETTLE_MAX) settleMs = Math.round(n);
    }
    var pos = await store.get('relayPos');   // where he dragged the chip
    if (pos && typeof pos === 'object' && isFinite(pos.left) && isFinite(pos.top)) { state.pos = { left: +pos.left, top: +pos.top }; place(); }
    var dpos = await store.get('relayDockPos');   // where he dragged the search dock
    if (dpos && typeof dpos === 'object' && isFinite(dpos.left) && isFinite(dpos.top)) { state.dockPos = { left: +dpos.left, top: +dpos.top }; placeDock(); }
    state.updateHidden = await store.get('relayUpdateHidden');
    var sel = await store.get('relaySelectors');
    if (sel && typeof sel === 'object') {
      ['thumb', 'thumbName', 'thumbSize', 'thumbPreview'].forEach(function (k) {
        if (typeof sel[k] !== 'string' || !sel[k]) return;
        try { document.querySelector(sel[k]); SEL[k] = sel[k]; } catch (e) { /* a broken selector is ignored */ }
      });
    }
  }

  var lastHref = null, lastPath = null, firstCheck = null;
  function lookHref() {
    var h = path() + '|' + location.search;
    if (h !== lastHref) { lastHref = h; onUrlChange(); }
  }
  async function onUrlChange() {
    state.seq++;      // a pick still on its way belongs to the old chat
    var id = L.chatIdFromPath(path()) || '';
    if (unsent && !id) carried = '';                  // back on the new chat page: they may still be in its box
    else if (carried !== null && carried !== id) carried = carried ? null : id;      // '' to an id: the new chat got its own
    if (ram.relayAwaiting && ram.relayAwaiting.chat !== id) delete ram.relayAwaiting;    // no way back to a temporary chat
    state.pick = null; state.msg = null; state.long = null; state.quiet = false; state.quietKey = null; state.convo = null; state.awaiting = null; state.notice = null;
    state.autoDone = false; state.suppressed = false; state.shownKey = null; state.prev = null; state.paused = false;
    state.settling = false; state.quick = null; state.split = null; state.copied = false; state.offer = null; state.infoOpen = false; state.unknown = false; state.needWords = false;
    clearTimeout(timer); clearTimeout(qtimer); clearTimeout(lateTimer); lateText = null; notedText = null;
    if (path() !== lastPath) state.closed = null;      // a new ?query alone keeps a dismissed box closed
    lastPath = path();
    kept = {};
    hzClose();
    render();
    if (!isChatPage()) return;
    if (await selfCheck()) {
      await firstCheck;                // closed: known before anything of this page is shown
      await applyPending();
      await restoreAwaiting();
      if (L.chatIdFromPath(path())) { await refreshLong(); render(); }
    }
  }

  function start() {
    guardPage();
    watch.observe(document.documentElement, { subtree: true, childList: true, attributes: true, characterData: true });
    offs.push(function () { watch.disconnect(); });
    // Passive input and click listeners, and one key listener here that lets every key but Alt+M and the keys typed in the
    // Relay Memory panel through untouched: nothing can delay or block typing or Enter in the message box.
    on(document, 'input', onInput, { capture: true, passive: true });
    on(window, 'keydown', onMemoryKey, true);
    on(window, 'focus', function () { memCheck(false); });
    on(document, 'click', noteStop, { capture: true, passive: true });
    on(document, 'selectionchange', function () {
      clearTimeout(hz.timer);
      if (hz.look) hz.timer = setTimeout(function () { if (hz.look) hz.look(); }, 80);
    });
    offs.push(hzClose);
    on(window, 'resize', onResize, { passive: true });
    try {                                      // Send to Claude from the Relay Free Chat page (free chat, 14 Dec 2026)
      if (chrome.runtime.onMessage) {
        chrome.runtime.onMessage.addListener(onWorkerMessage);
        offs.push(function () { try { chrome.runtime.onMessage.removeListener(onWorkerMessage); } catch (e) { /* gone */ } });
      }
    } catch (e) { /* no messages from the worker: Send to Claude copies the text instead */ }
    try {
      if (chrome.storage.onChanged) chrome.storage.onChanged.addListener(function (ch, area) {   // another tab moved the chip
        if (dead) return;
        if (area !== 'local' || !ch) return;
        if (ch.relayUpdateHidden) state.updateHidden = ch.relayUpdateHidden.newValue || null;
        if (ch.relayHumanize || ch.relayHatch) hzLoad();         // hidden or shown again in another tab
        if (ch.relayDockPos && !dockDrag) {     // another tab moved the search dock
          var dv = ch.relayDockPos.newValue;
          state.dockPos = dv && isFinite(dv.left) && isFinite(dv.top) ? { left: +dv.left, top: +dv.top } : null;
          placeDock();
        }
        if (!ch.relayPos || drag) return;
        var v = ch.relayPos.newValue;
        state.pos = v && isFinite(v.left) && isFinite(v.top) ? { left: +v.left, top: +v.top } : null;
        place();
      });
    } catch (e) { /* no storage events here */ }
    on(window, 'focus', checkPause);
    on(document, 'visibilitychange', function () { if (!document.hidden) checkPause(); });
    every(function () { if (!document.hidden) checkPause(); }, PAUSE_POLL);
    firstCheck = checkPause();
    on(window, 'scroll', function (e) {
      if (!(chip && e.target && e.target.nodeType === 1 && chip.contains(e.target))) followSoon();
    }, { passive: true, capture: true });
    on(window, 'pointermove', moveDrag, { passive: true });
    on(window, 'pointerup', endDrag, { passive: true });
    on(window, 'pointercancel', endDrag, { passive: true });
    on(window, 'pointermove', moveDock, { passive: true });
    on(window, 'pointerup', endDock, { passive: true });
    on(window, 'pointercancel', endDock, { passive: true });
    memCheck(false);                   // is Relay Memory there? (the search dock; it needs no chip)
    lastHref = path() + '|' + location.search;
    every(lookHref, 1000);
    every(onChange(learnPoll, function () { return turn; }), REPLY_POLL);
    every(onChange(hzSweep), REPLY_POLL);
    hzLoad();
    updateLook();
    every(updateLook, UPDATE_LOOK);
    every(pollAttachments, ATT_POLL);
    onUrlChange();
    loadPolicy();
    loadSettings();
    profileCheck();
    on(window, 'focus', profileCheck);
    every(function () { if (/^\/settings/.test(path())) profileCheck(); }, PROFILE_GAP + 1000);   // he may be saving it now
  }

  window.__relayPaused = function () { return state.serverPaused; };     // stopguard.js: no glass while Relay is paused
  if (T) window.__relay = { state: state, evaluate: evaluate, switchTo: switchTo, render: render, undo: undo, readAttachments: readAttachments, learnPoll: learnPoll };
  start();
})();
