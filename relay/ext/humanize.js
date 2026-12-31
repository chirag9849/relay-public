/*
 * Relay content script for chatgpt.com (rule 247, docs/2026-12-28-humanize-design.md).
 *
 * It does nothing unless the service worker has a job for this very tab (the person pressed "Humanize" on a Claude
 * answer) or the chat on show is one it sent a text to before. Then it types the ready-made message, presses send once
 * (the worker gives that leave only once per job), and puts "Use in Claude" and "Copy" under each finished answer. The
 * answer to a text of Relay's is copied by itself, once, when it has finished (rule 297).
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
    coming: ['[data-talvt-turn-state="in_progress"]', '[data-testid="stop-button"]'],              // an answer still being written
    turn: ['[data-talvt-turn-state="complete"]', '[data-message-author-role="assistant"]'],        // finished answers
    body: ['[data-markdown-text-style="assistant-message"]', '.markdown'],                         // inside a turn
    notBody: ['[data-markdown-copy="exclude"]']           // code box headers, and the action row after the answer
  };

  var POLL = T ? 40 : 500;
  var SIGNIN_MS = T ? 300 : 6000;              // no message box after this long: signed out, or a check to pass
  var WAIT_MS = T ? T.waitMs || 60000 : 10 * 60 * 1000;   // it waits this long for the sign-in
  var PIECE = 3000;                            // one paste of 10,000 characters becomes a file attachment, 3,000 never did
  var PIECE_GAP = 30;
  var FULL_MS = T ? 400 : 15000;               // for ChatGPT's full page to replace its starter page
  var SEND_MS = T ? 600 : 60000;               // for its Send button, which only the full page switches on
  var TYPED_MS = T ? 400 : 3000;               // for the page to show what was pasted
  var SENT_MS = T ? 600 : 10000;               // for the page to take the message

  var CHAT = /^\/c\/[\w-]{20,64}$/;           // a chat's lasting address; for a moment it may have another

  var job = null, line = null, hideTimer = null;
  var writing = false, waits = '', clip = '';  // an answer is on its way; its text until it is copied; what Relay copied last
  var using = false;                           // "Use in Claude" was pressed and the worker has not answered yet
  var shown = '';                              // the chat the job was asked for; '' while a text is on its way to one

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
  function setState(state) { job.state = state; return send('humanize_state', { state: state, old: job.old }); }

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
    b.addEventListener('click', function (e) { e.stopPropagation(); fn(b, e); });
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
    try { await navigator.clipboard.writeText(text); } catch (e) { return false; }
    clip = text;
    all(['.relay-gpt']).forEach(mark);
    return true;
  }

  // ------------------------------------------------------------------ typing and sending

  function composer() { return all(SEL.composer)[0] || null; }
  function tight(s) { return String(s || '').replace(/[\s\u200b\ufeff]+/g, ''); }
  function inBox() { var c = composer(); return c ? tight(c.textContent) : ''; }
  function wholeText() { return inBox() === tight(job.message) && !all(SEL.pastedFile).length; }
  // The box holds Relay's own request, maybe an earlier one: ChatGPT keeps a draft of its box and writes it back with a
  // backslash on every line. Only letters and digits are compared: the first line, or, once Relay has typed (`typed`), any
  // part of the message, since the page may swap itself between two pastes and keep only the second.
  function ours(typed) {
    var plain = function (s) { return s.replace(/[^\p{L}\p{N}]+/gu, ''); };
    var there = plain(composer().textContent);
    return there.indexOf(plain(job.message.split('\n')[0])) === 0 || (typed && plain(job.message).indexOf(there) >= 0);
  }
  function form() { var c = composer(); return c && c.closest('form'); }
  // ChatGPT opens with a starter page, its buttons switched off, and swaps the full page in a second or so later. What was
  // typed before that comes back changed, so Relay types after it (seen live on 29 Dec 2026).
  function fullPage() { var f = form(); return !!f && !f.querySelector('button:disabled'); }
  function sendButton() {
    var f = form();
    var b = f && all(SEL.send, f)[0];
    return b && !b.disabled && b.getAttribute('aria-disabled') !== 'true' ? b : null;
  }
  // The chat may hold earlier texts (one ChatGPT chat per Claude chat): job.old has the ids of the turns that were there.
  function turnId(t) { var k = t.closest('[data-turn-key]'); return k ? k.getAttribute('data-turn-key') : ''; }
  // ChatGPT unloads far turns: one that stands before a known old one is old too.
  function wasThere(t, old) { var ts = all(SEL.turn); return ts.slice(ts.indexOf(t)).some(function (x) { return old.indexOf(turnId(x)) >= 0; }); }
  function isNew(t) { return !wasThere(t, job.old); }
  // Which of the texts sent from this tab a turn answers: the last one that came before it, -1 for none.
  function owner(t) {
    var olds = job.past.concat([job.old]), n = olds.length - 1;
    while (n >= 0 && wasThere(t, olds[n])) n--;
    return n;
  }
  // The page took the message: the chat has a new address, or an answer is there.
  function arrived() { return (path() !== job.path && /^\/c\//.test(path())) || (!!job.old && all(SEL.turn).some(isNew)); }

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
        if (!ours(tries) && tight(job.message).indexOf(inBox()) !== 0) return tries ? 'typing' : 'draft';
        composer().focus();
        document.execCommand('selectAll');             // Relay's own text: the paste replaces it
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
    while ((path() !== '/' && path() !== job.path) || !composer()) {      // only a new chat, or the one of this Claude chat
      if (Date.now() - job.at > WAIT_MS) { fail('Relay stopped waiting for ChatGPT. Your text was not sent.'); return; }
      var tell = arrived() ? 'Open a new chat here and Relay will carry on.'
        : /^\/auth/.test(path()) || Date.now() - t0 > SIGNIN_MS ? 'Sign in to ChatGPT and Relay will carry on.' : '';
      if (tell && tell !== told) { say(tell); if (!told) setState('signin'); told = tell; }
      await sleep(POLL);
    }
    await waitFor(fullPage, FULL_MS);
    // A chat he deleted sends the page on to a new one.
    await waitFor(function () { return path() === '/' || all(SEL.turn).length; }, FULL_MS);
    if (all(SEL.coming).length) say('ChatGPT is still writing the answer before this one. Relay types your text after it.');
    await waitFor(function () { return !all(SEL.coming).length; }, 3 * SEND_MS);
    say('Relay is typing your text...');
    job.old = [].concat.apply([], job.past).concat(all(SEL.turn).map(turnId)).filter(Boolean);
    // ChatGPT may still change the box up to the last moment: then the text is typed again. Send is pressed once at most.
    for (var tries = 0, leave = false; tries < 3 && !(leave && wholeText() && sendButton()); tries++) {
      var bad = await type();
      if (bad) {
        if (bad === 'typing' && inBox() && ours(true)) { composer().focus(); document.execCommand('selectAll'); document.execCommand('delete'); }     // a part left there would block the next text
        fail(bad === 'draft' ? 'There is a draft in the box already, so Relay did not type your text.' : 'Relay could not type your text.');
        return;
      }
      if (!(await waitFor(sendButton, SEND_MS))) { fail('ChatGPT would not take the text.'); return; }
      if (wholeText() && !leave && !(leave = (await setState('sending')).ok)) break;
    }
    if (!leave || !wholeText() || !sendButton()) { fail('Relay could not send your text.'); return; }
    sendButton().click();
    if (await waitFor(function () { return arrived() || !inBox(); }, SENT_MS)) sent();
    else fail('ChatGPT did not take the text.');
  }

  function sent() {
    shown = ''; writing = true;
    var saved = setState('sent');
    job.message = '';
    say('Sent. The answer is copied when it is finished, and "Use in Claude" under it sends it to your Claude chat. You can ask for changes here first.', { hide: true });
    waitFor(function () { return CHAT.test(path()); }, SENT_MS).then(async function (there) {
      if (!there) return;
      shown = path();
      await saved;                                     // both change the job: one after the other
      send('humanize_chat', { path: shown });
    });
  }

  // ------------------------------------------------------------------ under each finished answer

  function answerText(turn) {
    return all(SEL.body, turn).map(function (b) { return L.domText(b, SEL.notBody[0]); }).filter(Boolean).join('\n\n');
  }

  function mark(bar) {
    var turn = bar.closest(SEL.turn.join());
    bar.lastChild.textContent = clip && turn && answerText(turn) === clip ? 'Copied' : 'Copy';
  }

  // The page takes a copy only while it is in front, so a refused one is tried again until then.
  function copyFinished(turns) {
    var last = turns[turns.length - 1];
    if (all(SEL.coming).length) { writing = true; waits = ''; }
    else if (writing && last && isNew(last)) { writing = false; waits = answerText(last); }
    var text = waits;
    if (!text || !document.hasFocus()) return;
    waits = '';
    copy(text).then(function (ok) {
      if (ok) say('The answer is copied.', { hide: true });         // maybe over something he copied since he left this tab
      else if (!waits && !writing) waits = text;
    });
  }

  function sweep() {
    keepLine();
    if (!job.old) return;
    var turns = all(SEL.turn).filter(function (t) { return owner(t) >= 0 && all(SEL.body, t).length > 0; });
    if (all(SEL.stop).length) turns.pop();             // the older page marks no turn as finished: the last one is still coming
    all(['.relay-gpt']).forEach(function (bar) {
      if (!turns.some(function (t) { return t.contains(bar); })) bar.remove();      // being answered again
    });
    turns.forEach(function (turn) {
      if (turn.querySelector('.relay-gpt')) return;
      if (job.state === 'failed' && isNew(turn)) hush();            // he pasted and sent it himself: the hint has done its work
      var body = all(SEL.body, turn).pop();
      var row = all(SEL.notBody, turn).filter(function (e) {        // the action row: the last such block after the answer
        return (body.compareDocumentPosition(e) & 4) && !body.contains(e) && !e.parentElement.closest(SEL.notBody[0]);
      }).pop();
      var bar = el('div', null, 'relay-gpt');
      bar.appendChild(btn('Use in Claude', function (b, e) { if (e.isTrusted || (T && !T.strict)) use(turn); }, 'relay-gpt-main'));
      bar.appendChild(btn('Copy', function (b) {
        waits = '';                                    // his own choice counts
        copy(answerText(turn)).then(function (ok) { if (!ok) b.textContent = 'Could not copy'; });
      }));
      (row || body).insertAdjacentElement('afterend', bar);
      mark(bar);
    });
    copyFinished(turns);
  }

  async function use(turn) {
    if (using) return;
    var text = answerText(turn);
    if (!text) { say('There is no text in this answer.', { hide: true }); return; }
    using = true; waits = '';
    var copied = await copy(text);
    say('Relay is taking it to your Claude chat...');
    var r = await send('humanize_result', { text: text, n: owner(turn) });
    using = false;
    var key = /Mac/.test(navigator.platform) ? 'Cmd+V' : 'Ctrl+V';
    if (r.ok) say(r.data.where === 'server' ? 'Done. Go back to the Claude app.' : 'Relay sends it in your Claude chat now.', { hide: true });
    else say(copied ? 'Relay could not reach your Claude chat. The text is on the clipboard: press ' + key + ' there.'
      : 'Relay could not reach your Claude chat. Press Copy under the answer and paste it there.', { hide: true });
  }

  async function ask(id) {
    shown = path(); writing = false; waits = '';
    var r = await send('humanize_job', { id: id, path: shown });
    job = r.ok ? r.data : null;
    if (!job) { all(['.relay-gpt']).forEach(function (b) { b.remove(); }); return; }     // nothing happens in this chat
    job.path = job.path || '/';
    job.past = job.past || [];
    if (job.path === '/') job.old = job.old || [];
  }

  async function start() {
    // The Relay server's address carries the job in its fragment; a sign-in page keeps it, encoded, in "next".
    var id = /relay-humanize(?:=|%3D|%253D)([\w-]{20,64})/i.exec(location.href);
    await ask(id && id[1]);
    setInterval(function () {
      if (job) sweep();
      // ChatGPT goes from chat to chat without loading the page again.
      if (CHAT.test(path()) && path() !== shown && (!job || (job.state === 'sent' && shown))) ask();
    }, POLL);
    if (!job) return;
    if (job.state === 'waiting') deliver();
    // Reloaded right after the click: never a second send.
    else if (job.state === 'sending') { if (await waitFor(arrived, SENT_MS)) sent(); else fail('Relay could not see your text arrive. It will not send it again.'); }
  }
  start();
})();
