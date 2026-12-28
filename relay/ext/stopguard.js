/* Relay: the glass over Stop (rule 262). While Claude answers, a small glass hatch lies on the page's Stop button, which
 * sits where the voice button was. A click on the glass does nothing but shake it; slide it up and Stop is free for a few
 * seconds. The keyboard respects it too: Escape (or Enter/Space on Stop) lifts it a step a press, the last press opens it,
 * and one more Escape presses Stop. Relay never presses Stop by itself, and any fault here leaves Stop as the page made it. */
(function () {
  'use strict';
  var T = window.RELAY_TEST;
  var STOP = '[data-testid="chat-input-stop"],[data-testid="stop-button"],button[aria-label="Stop response"]';
  var OPEN_MS = T && T.hatchOpen != null ? T.hatchOpen : 5000;
  var FULL = 34;               // px of upward drag that open it fully
  var LET_GO = 0.55;           // let go past this part of the way: it opens by itself
  var ANGLE = 152;             // degrees when open: the glass stands above its hinge
  var SIDE = 4, TOP = 8, BOTTOM = 4;       // px around Stop; Dictate begins 8 px to its left
  var PRESSES = 5;             // key presses in a row that open it
  var GAP_MS = 1500;           // a longer pause between two and it falls shut, count back to 0
  var HINT = 'Slide up to stop, or press Esc ' + PRESSES + ' times';
  var POPUP = '[role="menu"],[role="listbox"],[role="dialog"],[role="alertdialog"],dialog[open]';     // Relay's own panels are dialogs
  var hatch = null, glass = null, off = false, open = false, startY = null, shutTimer = null, hintTimer = null, dead = false;
  var hint = null, presses = 0, pressTimer = null, tookEsc = false;

  function stopButton() {
    var b = document.querySelector(STOP);
    return b && b.checkVisibility({ opacityProperty: true, visibilityProperty: true }) ? b : null;
  }

  // No glass at all: a newer copy took over, it was turned off in Info, or Relay is paused (content.js says so).
  function idle() { return dead || off || !!window.__relayPaused?.(); }
  function shown() { return !!hatch && glass.checkVisibility({ opacityProperty: true, visibilityProperty: true }); }

  function make(tag, cls, parent) {
    var e = document.createElement(tag);
    e.className = cls;
    if (parent) parent.appendChild(e);
    return e;
  }

  function build() {
    hatch = make('div', '');
    hatch.id = 'relay-hatch';
    make('span', 'relay-hatch-ring', hatch);
    glass = make('button', 'relay-hatch-glass', hatch);
    glass.type = 'button';
    glass.setAttribute('aria-label', 'Glass over Stop. Slide it up, or press Escape ' + PRESSES + ' times, to open it');
    make('span', 'relay-hatch-hinge', glass);
    make('span', 'relay-hatch-grip', glass);
    hint = make('span', 'relay-hatch-hint', hatch);
    hint.setAttribute('role', 'status');       // the count is read out too
    hint.textContent = HINT;
    glass.addEventListener('pointerdown', function (e) {
      if (e.button !== 0) return;
      e.preventDefault();                  // the cursor stays in the message box
      startY = e.clientY;
      try { glass.setPointerCapture(e.pointerId); } catch (x) { /* the drag then ends at the glass's edge */ }
      hatch.classList.add('drag');
    });
    glass.addEventListener('mousedown', function (e) { e.preventDefault(); });
    glass.addEventListener('pointermove', function (e) { if (startY != null) turn(part(e) * ANGLE); });
    glass.addEventListener('pointerup', function (e) {
      if (startY == null) return;
      var p = part(e);
      endDrag();
      if (p >= LET_GO) setOpen(true); else if (p < 0.1) refuse();
    });
    glass.addEventListener('pointercancel', endDrag);
    glass.addEventListener('click', function (e) {          // Enter or Space on the glass
      if (e.detail !== 0 || !(e.isTrusted || T)) return;
      if (open) stopButton()?.click(); else press('Press');
    });
    document.body.appendChild(hatch);
  }

  function part(e) { return Math.max(0, Math.min(1, (startY - e.clientY) / FULL)); }
  function turn(deg) { glass.style.transform = deg == null ? '' : 'rotateX(' + deg + 'deg)'; }
  function endDrag() { startY = null; hatch.classList.remove('drag'); turn(null); }

  function setOpen(on) {
    open = on;
    presses = 0;
    clearTimeout(shutTimer); clearTimeout(pressTimer);
    turn(null);
    hint.textContent = HINT;
    hatch.classList.toggle('open', on);
    hatch.classList.remove('hint', 'shake');
    if (on) shutTimer = setTimeout(function () { if (hatch) setOpen(false); }, OPEN_MS);
  }

  // One key press toward opening (Escape, or Enter/Space on Stop or the glass).
  function press(name) {
    if (++presses >= PRESSES) {
      setOpen(true);
      hint.textContent = name + ' once more to stop';
      hatch.classList.add('hint');
      return;
    }
    clearTimeout(pressTimer); clearTimeout(hintTimer);
    turn(presses * ANGLE / PRESSES);
    hint.textContent = name + ' ' + presses + ' of ' + PRESSES;
    hatch.classList.add('hint');
    pressTimer = setTimeout(function () { if (hatch) setOpen(false); }, GAP_MS);
  }

  function refuse() {
    hatch.classList.remove('shake');
    void hatch.offsetWidth;                // so that the shake starts again
    hatch.classList.add('shake', 'hint');
    clearTimeout(hintTimer);
    hintTimer = setTimeout(function () { if (hatch) hatch.classList.remove('hint', 'shake'); }, 2600);
  }

  function clear() {
    clearTimeout(shutTimer); clearTimeout(hintTimer); clearTimeout(pressTimer);
    if (hatch) hatch.remove();
    hatch = glass = hint = startY = null; open = false; presses = 0;
  }

  function place() {
    if (hatch && !hatch.isConnected) clear();              // the page redrew and took it: build a new one
    var b = idle() ? null : stopButton();
    if (!b) { if (hatch) clear(); return; }
    var r = b.getBoundingClientRect();
    // A dialog or menu over Stop: the glass must not float above it (nothing is met when Stop is off screen).
    var over = document.elementsFromPoint(r.left + r.width / 2, r.top + r.height / 2)
      .find(function (e) { return !(hatch && hatch.contains(e)); });
    if (over && !b.contains(over)) { if (hatch) clear(); return; }
    if (!hatch) build();
    var s = hatch.style;
    s.left = r.left - SIDE + 'px'; s.top = r.top - TOP + 'px';
    s.width = r.width + 2 * SIDE + 'px'; s.height = r.height + TOP + BOTTOM + 'px';
    hint.style.right = Math.min(0, r.right + SIDE - hint.offsetWidth - 4) + 'px';      // never past the window's left edge
  }

  // A press on Stop itself before the glass is there (Stop has only just come) is held too. The page's own code may
  // still press it. No glass to see, for any reason: the press goes through. One press on an open Stop shuts it again,
  // so that a second one cannot stop the next reply.
  function hold(e) {
    if (!(e.target && e.target.closest && e.target.closest(STOP))) return;
    if (open) { if (e.type === 'click') setOpen(false); return; }
    if (idle() || !(e.isTrusted || T)) return;
    try { place(); } catch (x) { clear(); }
    if (!shown()) return;
    take(e);
    if (e.type === 'click') { if (e.detail === 0) press('Press'); else refuse(); }     // detail 0: Enter or Space
  }

  function take(e) { e.preventDefault(); e.stopImmediatePropagation(); }

  // Keys respect the glass too. Only Escape is acted on (claude.ai/code stops on it), and a held Enter on Stop or the
  // glass is stopped from clicking over and over. content.js listens first, so a panel it just closed shows as prevented.
  function keys(e) {
    if (!(e.isTrusted || T)) return;
    if (e.type === 'keyup') { if (tookEsc && e.key === 'Escape') { tookEsc = false; take(e); } return; }
    if (idle()) return;
    if (e.key === 'Enter') {
      if (hatch && e.repeat && e.target.closest?.(STOP + ',.relay-hatch-glass')) e.preventDefault();
      return;
    }
    if (e.key !== 'Escape') return;
    tookEsc = false;
    var b = shown() && stopButton();
    if (!b || e.isComposing || e.defaultPrevented) return;
    // Another text field (editing a sent message, renaming a chat) keeps its Escape.
    var field = e.target.closest?.('input,textarea,[contenteditable]:not([contenteditable="false"])');
    if (field && !field.closest('[data-testid="chat-input"]')) return;
    if (Array.prototype.some.call(document.querySelectorAll(POPUP), function (p) { return p.checkVisibility({ visibilityProperty: true }); })) return;
    tookEsc = true; take(e);
    if (e.repeat) return;                      // a held key counts once, and never presses Stop
    if (open) b.click(); else press('Esc');
  }

  function retire() {                      // a newer copy of this script runs in the tab (the extension was updated)
    dead = true;
    clearInterval(timer);
    clear();
    HELD.forEach(function (t) { window.removeEventListener(t, hold, true); });
    KEYS.forEach(function (t) { window.removeEventListener(t, keys, true); });
  }

  var HELD = ['pointerdown', 'mousedown', 'click'], KEYS = ['keydown', 'keyup'];
  document.dispatchEvent(new CustomEvent('relay-hatch-retire'));
  document.querySelectorAll('#relay-hatch').forEach(function (e) { e.remove(); });
  document.addEventListener('relay-hatch-retire', retire, { once: true });
  HELD.forEach(function (t) { window.addEventListener(t, hold, true); });
  KEYS.forEach(function (t) { window.addEventListener(t, keys, true); });
  var timer = setInterval(function () {
    try {
      if (!T && !chrome.runtime?.id) retire(); else place();     // the extension is gone: take the glass with it
    } catch (e) { clear(); }
  }, T ? 40 : 200);
  try {
    chrome.storage.local.get('relayHatch', function (s) { off = !!(s && s.relayHatch && s.relayHatch.off); });
    chrome.storage.onChanged.addListener(function (ch, area) {
      if (area === 'local' && ch && ch.relayHatch) off = !!(ch.relayHatch.newValue && ch.relayHatch.newValue.off);
    });
  } catch (e) { /* no storage: the glass stays on */ }
})();
