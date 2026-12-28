/*
 * Relay content script for chatgpt.com (rule 247, docs/2026-12-28-humanize-design.md).
 *
 * It does nothing unless the service worker has a job for this very tab: the person pressed "Humanize" on a Claude
 * answer. Then it types the ready-made message, presses send once (the worker gives that leave only once per job), and
 * puts "Use in Claude" and "Copy" under each finished answer. An answer is read only when one of those is pressed.
 *
 * Rule 259: the address picks ChatGPT's cheap "Instant" setting (background.js). A model the person picks is theirs: it
 * is not read here.
 *
 * Hard rules: the send button is the only thing on the page it ever clicks. Sign-in pages, cookie choices, human checks
 * and words the person already typed are never touched.
 */
(function () {
  'use strict';
  if (window.__relayHumanize) return;
  window.__relayHumanize = true;

  var L = window.RelayLogic;
  var T = window.RELAY_TEST || null;   // set only by the DOM tests

  // Lists are tried in order. The first entry of each was seen live on 28 Dec 2026; the others are the page's older marks.
  var SEL = {
    composer: ['form div.ProseMirror[contenteditable="true"]', '#prompt-textarea[contenteditable="true"]'],
    send: ['button[type="submit"]', '[data-testid="send-button"]', '#composer-submit-button'],     // inside the composer's form
    pastedFile: ['[aria-label*="Remove pasted"]'],
    stop: ['[data-testid="stop-button"]'],
    turn: ['[data-talvt-turn-state="complete"]', '[data-message-author-role="assistant"]'],        // finished answers
    body: ['[data-markdown-text-style="assistant-message"]', '.markdown'],                         // inside a turn
    notBody: ['[data-markdown-copy="exclude"]']           // code box headers, and the action row after the answer
  };

  var POLL = T ? 40 : 500;
  var SIGNIN_MS = T ? 300 : 6000;              // no message box after this long: signed out, or a check to pass
  var WAIT_MS = T ? T.waitMs || 60000 : 10 * 60 * 1000;   // it waits this long for the sign-in
  var PIECE = 3000;                            // one paste of 10,000 characters becomes a file attachment, 3,000 never did
  var PIECE_GAP = 30;
  var TYPED_MS = T ? 400 : 3000;               // for the page to show what was pasted
  var SENT_MS = T ? 600 : 10000;               // for the page to take the message

  var job = null, line = null, hideTimer = null;

  function all(list, root) {
    for (var i = 0; i < list.length; i++) {
      var els = (root || document).querySelectorAll(list[i]);
      if (els.length) return Array.prototype.slice.call(els);
    }
    return [];
  }
  function path() { return T ? T.path : location.pathname; }
  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  async function waitFor(fn, ms) {
    for (var end = Date.now() + ms; ; await sleep(50)) {
      var v = fn();
      if (v || Date.now() > end) return v;
    }
  }
  function send(type, body) {
    return new Promise(function (resolve) {
      try {
        chrome.runtime.sendMessage({ type: type, body: body || {} }, function (r) {
          resolve(chrome.runtime.lastError || !r ? { ok: false } : r);
        });
      } catch (e) { resolve({ ok: false }); }     // the extension was reloaded or removed
    });
  }
  function setState(state) { job.state = state; return send('humanize_state', { state: state }); }

  // ------------------------------------------------------------------ the small line at the top

  function el(tag, text, cls) {
    var e = document.createElement(tag);
    if (text != null) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  }
  function btn(label, fn, cls) {
    var b = el('button', label, cls);
    b.type = 'button';
    b.addEventListener('click', function (e) { e.stopPropagation(); fn(b); });
    return b;
  }

  // o: {copy: a "Copy text" button for the message, hide: goes by itself}
  function say(text, o) {
    o = o || {};
    clearTimeout(hideTimer);
    if (!line) { line = el('div', null, 'relay-gpt-line'); line.id = 'relay-gpt-line'; line.setAttribute('role', 'status'); }
    line.textContent = '';
    line.appendChild(el('b', 'Relay'));
    line.appendChild(el('span', text));
    if (o.copy) line.appendChild(btn('Copy text', function (b) {
      copy(job.message).then(function (ok) { b.textContent = ok ? 'Copied' : 'Could not copy'; });
    }));
    if (o.copy || o.hide) line.appendChild(btn('Close', hush));
    if (o.hide) hideTimer = setTimeout(hush, 8000);
    keepLine();
  }
  function hush() { if (line) line.remove(); line = null; }
  function keepLine() { if (line && !line.isConnected && document.body) document.body.appendChild(line); }   // the page may redraw itself

  async function copy(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch (e) { return false; }
  }

  // ------------------------------------------------------------------ typing and sending

  function composer() { return all(SEL.composer)[0] || null; }
  function tight(s) { return String(s || '').replace(/[\s\u200b\ufeff]+/g, ''); }
  function inBox() { var c = composer(); return c ? tight(c.textContent) : ''; }
  function wholeText() { return inBox() === tight(job.message) && !all(SEL.pastedFile).length; }
  function sendButton() {
    var c = composer(), form = c && c.closest('form');
    var b = form && all(SEL.send, form)[0];
    return b && !b.disabled && b.getAttribute('aria-disabled') !== 'true' ? b : null;
  }
  // The page took the message: the chat has its own address, or an answer is there.
  function arrived() { return /^\/c\//.test(path()) || all(SEL.turn).length > 0; }

  // Pieces of at most PIECE characters, never cut beside white space (the page may trim it) or inside a character.
  function pieces(text) {
    var out = [];
    while (text.length > PIECE) {
      var cut = PIECE;
      while (cut > 1 && !(/\S/.test(text[cut - 1]) && /[^\s\udc00-\udfff]/.test(text[cut]))) cut--;
      if (cut === 1) cut = PIECE;
      out.push(text.slice(0, cut));
      text = text.slice(cut);
    }
    out.push(text);
    return out;
  }

  // '' once the whole message is in the box, else why not. A box that holds nothing afterwards (the page was still
  // starting) is tried again. A paste event is what the page's editor accepts, with the line breaks kept.
  async function type() {
    for (var tries = 0; tries < 3; tries++) {
      if (inBox()) {
        if (wholeText()) return '';                    // from before a reload
        if (tight(job.message).indexOf(inBox()) !== 0) return tries ? 'typing' : 'draft';
        composer().focus();
        document.execCommand('selectAll');             // the start of this very message: the paste replaces it
        await sleep(50);
      }
      var list = pieces(job.message);
      for (var i = 0; i < list.length && composer(); i++) {
        var data = new DataTransfer();
        data.setData('text/plain', list[i]);
        composer().focus();
        composer().dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
        await sleep(PIECE_GAP);
      }
      if (await waitFor(wholeText, TYPED_MS)) return '';
    }
    return 'typing';
  }

  async function fail(why) {
    setState('failed');
    var ok = await copy(job.message), key = /Mac/.test(navigator.platform) ? 'Cmd+V' : 'Ctrl+V';
    say(why + (ok ? ' It is on the clipboard: press ' + key + ', then Enter.' : ' Press Copy text, then ' + key + ' in the message box, then Enter.'),
        { copy: true });
  }

  async function deliver() {
    var t0 = Date.now(), told = '';
    while (path() !== '/' || !composer()) {            // only ever into a new chat
      if (Date.now() - job.at > WAIT_MS) { fail('Relay stopped waiting for ChatGPT. Your text was not sent.'); return; }
      var tell = arrived() ? 'Open a new chat here and Relay will carry on.'
        : /^\/auth/.test(path()) || Date.now() - t0 > SIGNIN_MS ? 'Sign in to ChatGPT and Relay will carry on.' : '';
      if (tell && tell !== told) { say(tell); if (!told) setState('signin'); told = tell; }
      await sleep(POLL);
    }
    say('Relay is typing your text...');
    var bad = await type();
    if (bad) {
      if (bad === 'typing' && inBox()) { composer().focus(); document.execCommand('selectAll'); }     // so that his own paste replaces the part
      fail(bad === 'draft' ? 'There is a draft in the box already, so Relay did not type your text.' : 'Relay could not type your text.');
      return;
    }
    if (!(await waitFor(sendButton, SENT_MS))) { fail('ChatGPT would not take the text.'); return; }
    if (!(await setState('sending')).ok || !wholeText() || !sendButton()) { fail('Relay could not send your text.'); return; }
    sendButton().click();
    if (await waitFor(function () { return arrived() || !inBox(); }, SENT_MS)) sent();
    else fail('ChatGPT did not take the text.');
  }

  function sent() {
    setState('sent');
    job.message = '';
    say('Sent. When the answer is ready, "Use in Claude" is under it.', { hide: true });
  }

  // ------------------------------------------------------------------ under each finished answer

  function answerText(turn) {
    return all(SEL.body, turn).map(function (b) { return L.domText(b, SEL.notBody[0]); }).filter(Boolean).join('\n\n');
  }

  function sweep() {
    keepLine();
    var turns = all(SEL.turn).filter(function (t) { return all(SEL.body, t).length > 0; });
    if (all(SEL.stop).length) turns.pop();             // the older page marks no turn as finished: the last one is still coming
    all(['.relay-gpt']).forEach(function (bar) {
      if (!turns.some(function (t) { return t.contains(bar); })) bar.remove();      // being answered again
    });
    turns.forEach(function (turn) {
      if (turn.querySelector('.relay-gpt')) return;
      if (job.state === 'failed') hush();            // he pasted and sent it himself: the hint has done its work
      var body = all(SEL.body, turn).pop();
      var row = all(SEL.notBody, turn).filter(function (e) {        // the action row: the last such block after the answer
        return (body.compareDocumentPosition(e) & 4) && !body.contains(e) && !e.parentElement.closest(SEL.notBody[0]);
      }).pop();
      var bar = el('div', null, 'relay-gpt');
      bar.appendChild(btn('Use in Claude', function () { use(turn); }, 'relay-gpt-main'));
      bar.appendChild(btn('Copy', function (b) {
        copy(answerText(turn)).then(function (ok) { b.textContent = ok ? 'Copied' : 'Could not copy'; });
      }));
      (row || body).insertAdjacentElement('afterend', bar);
    });
  }

  async function use(turn) {
    var text = answerText(turn);
    if (!text) { say('There is no text in this answer.', { hide: true }); return; }
    var copied = await copy(text);
    var r = await send('humanize_result', { text: text });
    var key = /Mac/.test(navigator.platform) ? 'Cmd+V' : 'Ctrl+V';
    if (r.ok) say(r.data.where === 'server' ? 'Done. Go back to the Claude app.' : 'Shown in your Claude tab.', { hide: true });
    else say(copied ? 'Relay could not reach the Claude tab. The text is on the clipboard: press ' + key + ' in your Claude chat.'
      : 'Relay could not reach the Claude tab. Press Copy under the answer and paste it into your Claude chat.', { hide: true });
  }

  async function start() {
    // The Relay server's address carries the job in its fragment; a sign-in page keeps it, encoded, in "next".
    var id = /relay-humanize(?:=|%3D|%253D)([\w-]{20,64})/i.exec(location.href);
    var r = await send('humanize_job', id ? { id: id[1] } : {});
    if (!r.ok) return;                                 // no job for this tab: nothing else ever happens here
    job = r.data;
    setInterval(sweep, POLL);
    if (job.state === 'waiting') deliver();
    // Reloaded right after the click: never a second send.
    else if (job.state === 'sending') { if (await waitFor(arrived, SENT_MS)) sent(); else fail('Relay sends a text only once.'); }
  }
  start();
})();
