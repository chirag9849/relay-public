/* Relay: the glass over Stop (rule 262). While Claude answers, a small glass hatch lies on the page's Stop button, which
 * sits where the voice button was. A click on the glass does nothing but shake it; slide it up and Stop is free for a few
 * seconds. The keyboard respects it too: Escape (or Enter/Space on Stop) lifts it a step a press, the last press opens it,
 * and one more Escape presses Stop. Relay never presses Stop by itself, and any fault here leaves Stop as the page made it.
 * The glass is part of the page's own Stop button (its ::before, chip.css), on for as long as <html> says data-relay-hatch:
 * it comes, moves and goes with Stop, in the same frame. As a layer of its own, placed by a timer, it flickered. */
(function () {
  'use strict';
  var T = window.RELAY_TEST;
  var STOP = '[data-testid="chat-input-stop"],[data-testid="stop-button"],[data-testid="code-prompt-stop"],button[aria-label="Stop response"]';      // chip.css has the same list
  var SEND = '[data-testid="code-prompt-send"],[data-testid="chat-input-send"],button[aria-label="Send message"]';
  var SIGN = 'Claude is responding';       // the page's screen reader text while it answers
  var OPEN_MS = T && T.hatchOpen != null ? T.hatchOpen : 5000;
  var FULL = 34;               // px of upward drag that open it fully
  var LET_GO = 0.55;           // let go past this part of the way: it opens by itself
  var ANGLE = 152;             // degrees when open: the glass stands above its hinge
  var STEP = 12;               // degrees a key press lifts it: near 90 it is edge-on and looks gone
  var PRESSES = 5;             // key presses in a row that open it
  var GAP_MS = 1500;           // a longer pause between two and it falls shut, count back to 0
  var GONE_MS = 20000;         // the extension is gone this long, not just loading its new version: take the glass away
  var HINT_MS = 2600;
  var HINT = 'Slide up to stop, or press Esc ' + PRESSES + ' times';
  var POPUP = '[role="menu"],[role="listbox"],[role="dialog"],[role="alertdialog"],dialog[open]';     // Relay's own panels are dialogs
  var root = document.documentElement, hint = null;
  var off = false, open = false, startY = null, slid = false, shutTimer = null, hintTimer = null, pressTimer = null;
  var dead = false, gone = 0, presses = 0, tookEsc = false, page = path(), mouse = '';

  function path() { return (T && T.path) || location.pathname; }
  function seen(b) { return !!b && b.checkVisibility({ opacityProperty: true, visibilityProperty: true }); }
  function stopButton() { var b = document.querySelector(STOP); return seen(b) ? b : null; }
  // No glass at all: a newer copy took over, it was turned off in Info, or Relay is paused (content.js says so).
  function idle() { return dead || off || !!window.__relayPaused?.(); }
  // The glass can be seen on Stop. When it cannot, for any reason, Stop and Escape are left alone.
  function glassed(b) { return !!b && !idle() && getComputedStyle(b, '::before').content !== 'none'; }

  function state(name) { if (root.getAttribute('data-relay-hatch') !== name) root.setAttribute('data-relay-hatch', name); }
  function turn(deg) { if (deg) root.style.setProperty('--relay-hatch-turn', deg + 'deg'); else root.style.removeProperty('--relay-hatch-turn'); }

  // The line above the button, `on` being Stop, or Send while a draft waits.
  function say(text, on, ms) {
    if (!on) return;
    if (!hint || !hint.isConnected) {
      hint = document.createElement('div');
      hint.id = 'relay-hatch-hint';
      hint.setAttribute('role', 'status');       // the count is read out too
      document.body.appendChild(hint);
    }
    hint.textContent = text;
    var r = on.getBoundingClientRect();
    hint.style.left = Math.max(4, r.right + 4 - hint.offsetWidth) + 'px';      // never past the window's left edge
    hint.style.top = r.top - 16 - hint.offsetHeight + 'px';
    clearTimeout(hintTimer);
    if (ms) hintTimer = setTimeout(quiet, ms);
  }
  function quiet() { clearTimeout(hintTimer); if (hint) hint.remove(); hint = null; }

  function setOpen(on) {
    open = on;
    presses = 0;
    startY = null;
    clearTimeout(shutTimer); clearTimeout(pressTimer);
    turn(0);
    quiet();
    if (!idle()) state(on ? 'open' : 'shut');
    if (on) shutTimer = setTimeout(function () { setOpen(false); }, OPEN_MS);
  }

  // One key press toward opening (Escape, or Enter/Space on Stop).
  function press(name, on) {
    if (++presses >= PRESSES) {
      setOpen(true);
      say(name + ' once more to stop', on);
      return;
    }
    clearTimeout(pressTimer);
    turn(presses * STEP);
    say(name + ' ' + presses + ' of ' + PRESSES, on);
    pressTimer = setTimeout(function () { setOpen(false); }, GAP_MS);
  }

  function refuse(b) {
    state('shut');
    void b.offsetWidth;                    // so that the shake starts again
    state('shake');
    say(HINT, b, HINT_MS);
  }

  function take(e) { e.preventDefault(); e.stopImmediatePropagation(); }
  function part(e) { return Math.max(0, Math.min(1, (startY - e.clientY) / FULL)); }

  // Every press on Stop is held while the glass is shut; the page's own code may still press it. One press on an open Stop
  // shuts it again, so that a second one cannot stop the next reply.
  function hold(e) {
    var b = e.target && e.target.closest && e.target.closest(STOP);
    if (e.type === 'click' && slid) { slid = false; if (b) take(e); return; }       // the end of a slide is no click
    if (!b) return;
    if (open) { if (e.type === 'click') setOpen(false); return; }
    if (!(e.isTrusted || T) || !glassed(b)) return;
    take(e);
    if (e.type === 'pointerdown' && e.button === 0) { startY = e.clientY; slid = false; }
    if (e.type === 'click') { if (e.detail === 0) press('Press', b); else refuse(b); }     // detail 0: Enter or Space
  }

  function slide(e) {
    if (startY == null) return;
    if (e.type === 'pointermove') { state('drag'); turn(part(e) * ANGLE); return; }
    var p = e.type === 'pointerup' ? part(e) : 0;
    startY = null;
    if (p < 0.1) { turn(0); state('shut'); return; }          // a plain click: hold() answers it
    slid = true;
    setTimeout(function () { slid = false; }, 0);
    setOpen(p >= LET_GO);
  }

  // The hint is for a mouse moved onto the glass, and goes by itself. One left lying where Send was is no hover: the glass came
  // to it, and the hint stood there through the whole answer.
  function rest(e) {
    var b = e.target && e.target.closest && e.target.closest(STOP), now = e.screenX + ',' + e.screenY, moved = now !== mouse;
    if (e.type === 'pointermove') mouse = now;          // the last of the events one move sends
    if (!b || open || !glassed(b)) return;
    if (/over$|move$/.test(e.type)) e.stopImmediatePropagation();        // else the page's own tip, "Stop Esc", lies beside ours
    if (presses || /^mouse/.test(e.type)) return;
    if (e.type === 'pointerout') quiet(); else if (moved) say(HINT, b, HINT_MS);
  }

  // Keys respect the glass too. Only Escape is acted on (claude.ai/code stops on it), and a held Enter on Stop is stopped
  // from clicking over and over. content.js listens first, so a panel it just closed shows as prevented.
  function keys(e) {
    if (!(e.isTrusted || T)) return;
    if (e.type === 'keyup') { if (tookEsc && e.key === 'Escape') { tookEsc = false; take(e); } return; }
    if (idle()) return;
    if (e.key === 'Enter') {
      if (e.repeat && glassed(e.target.closest?.(STOP))) e.preventDefault();
      return;
    }
    if (e.key !== 'Escape') return;
    tookEsc = false;
    if (e.isComposing || e.defaultPrevented) return;
    if (document.head.hasAttribute('data-mic-open')) return;        // the page's mark while he records: this Escape ends the recording, not the answer
    // Another text field (editing a sent message, renaming a chat) keeps its Escape.
    var field = e.target.closest?.('input,textarea,[contenteditable]:not([contenteditable="false"])');
    if (field && !field.closest('[data-testid="chat-input"],[data-testid="code-prompt-input"],[aria-label="Write your prompt to Claude"]')) return;
    if (Array.prototype.some.call(document.querySelectorAll(POPUP), function (p) { return p.checkVisibility({ visibilityProperty: true }); })) return;
    var b = stopButton(), send = null;
    if (b) {
      if (!glassed(b)) return;
    } else {
      // With a draft waiting, claude.ai/code shows Send where Stop was, yet Escape still ends the answer: count there too,
      // with only the hint to see. The sixth goes on to the page.
      send = document.querySelector(SEND);
      if (!send || !Array.prototype.some.call(document.querySelectorAll('.sr-only'), function (x) { return x.textContent.trim() === SIGN; })) return;
      if (open && !e.repeat) { setOpen(false); return; }
    }
    tookEsc = true; take(e);
    if (e.repeat) return;                      // a held key counts once, and never presses Stop
    if (open) b.click(); else press('Esc', b || send);
  }

  function retire() {                      // a newer copy of this script runs in the tab (the extension was updated)
    dead = true;
    clearInterval(timer);
    setOpen(false);
    root.removeAttribute('data-relay-hatch');
    [[HELD, hold], [SLID, slide], [REST, rest], [KEYS, keys]].forEach(function (x) {
      x[0].forEach(function (t) { window.removeEventListener(t, x[1], true); });
    });
  }

  // On or off, nothing else: the glass itself needs no timer.
  function look() {
    if (idle()) { if (root.hasAttribute('data-relay-hatch')) { setOpen(false); root.removeAttribute('data-relay-hatch'); } return; }
    if (!root.hasAttribute('data-relay-hatch')) state('shut');
    if (page !== path()) { page = path(); if (open) setOpen(false); }      // opened for the other chat's Stop
    if (hint && !stopButton() && !presses && !open) quiet();        // the answer ended under a resting pointer
  }

  var HELD = ['pointerdown', 'mousedown', 'click'], SLID = ['pointermove', 'pointerup', 'pointercancel'];
  var REST = ['pointerover', 'pointerout', 'pointermove', 'mouseover', 'mousemove'], KEYS = ['keydown', 'keyup'];
  document.dispatchEvent(new CustomEvent('relay-hatch-retire'));
  document.querySelectorAll('#relay-hatch').forEach(function (e) { e.remove(); });       // 5.6 and older
  document.addEventListener('relay-hatch-retire', retire, { once: true });
  [[HELD, hold], [SLID, slide], [REST, rest], [KEYS, keys]].forEach(function (x) {
    x[0].forEach(function (t) { window.addEventListener(t, x[1], true); });
  });
  var timer = setInterval(function () {
    if (T || chrome.runtime?.id) gone = 0;
    else if (!gone) gone = Date.now();
    else if (Date.now() - gone > GONE_MS) { retire(); return; }
    look();
  }, T ? 40 : 250);
  try {
    chrome.storage.local.get('relayHatch', function (s) { off = !!(s && s.relayHatch && s.relayHatch.off); look(); });
    chrome.storage.onChanged.addListener(function (ch, area) {
      if (area === 'local' && ch && ch.relayHatch) { off = !!(ch.relayHatch.newValue && ch.relayHatch.newValue.off); look(); }
    });
  } catch (e) { look(); /* no storage: the glass stays on */ }
})();
