// DOM checks of the Relay Free Chat page (ext/freechat.html) with a fake chrome API, in Chromium through Playwright.
// Run by tests/test_free_chat.py. No network: the fake worker answers every request here.
//   node freechat_page.js <ext dir> [shot dir]
// With a shot dir it also saves freechat-1920.png and freechat-390.png of a fake thread.
'use strict';
const path = require('path');
const { chromium } = require('playwright');

const EXT = path.resolve(process.argv[2] || path.join(__dirname, '..'));
const SHOTS = process.argv[3] || '';
const PAGE = 'file://' + path.join(EXT, 'freechat.html');
const DAY = 86400000;

// Installed before the page's scripts: the fake worker, storage and clipboard.
function fakeChrome(seed) {
  const T = window.T = { calls: [], copied: [], storage: seed.storage || {}, listeners: [], tab: seed.tab, reply: seed.reply || null };
  window.RELAY_FREECHAT_TEST = { now: () => seed.now, copy: (t) => { T.copied.push(t); return true; } };
  const clone = (x) => JSON.parse(JSON.stringify(x));
  window.chrome = {
    runtime: {
      id: 'test', lastError: undefined,
      sendMessage(msg, cb) {
        T.calls.push(clone(msg));
        let r = { ok: false };
        if (msg.type === 'free_answer' && msg.body.op === 'verdict') r = { ok: true, data: { ok: true } };
        else if (msg.type === 'free_answer') r = typeof T.reply === 'function' ? T.reply(msg.body) : (T.reply || { ok: false });
        else if (msg.type === 'free_chat_to_claude') r = T.tab ? { ok: true } : { ok: false, error: 'no_tab' };
        setTimeout(() => cb(r), 5);
      }
    },
    storage: {
      local: {
        get(k, cb) { const o = {}; if (k in T.storage) o[k] = clone(T.storage[k]); setTimeout(() => cb(o), 1); },
        set(o, cb) {
          Object.keys(o).forEach((k) => {
            const old = T.storage[k]; T.storage[k] = clone(o[k]);
            T.listeners.forEach((fn) => fn({ [k]: { oldValue: old, newValue: clone(o[k]) } }, 'local'));
          });
          setTimeout(() => cb && cb(), 1);
        }
      },
      onChanged: { addListener(fn) { T.listeners.push(fn); } }
    }
  };
}

const NOW = Date.UTC(2026, 11, 14, 10, 0, 0);
function thread(id, at, turns) { return { id, created: at, updated: at, turns }; }
const STORED = {
  relayFreeChats: {
    current: 'aaaaaa111111',
    threads: [
      thread('aaaaaa111111', NOW - 60000, [
        { role: 'user', text: 'Rewrite this more politely: send me the report by tomorrow', at: NOW - 70000 },
        { role: 'assistant', text: 'Could you please send me the report by tomorrow? <b>Thanks</b>', by: 'Groq', model: 'llama-3.3-70b', id: 7, at: NOW - 60000 }
      ]),
      thread('bbbbbb222222', NOW - DAY, [
        { role: 'user', text: 'What does amortisation mean?', at: NOW - DAY },
        { role: 'assistant', text: 'Spreading a cost over time.', by: 'Gemini', model: 'gemini-2.5-flash', id: 3, at: NOW - DAY }
      ]),
      thread('cccccc333333', NOW - 40 * DAY, [{ role: 'user', text: 'Too old to keep', at: NOW - 40 * DAY }])
    ]
  }
};

const results = [];
function check(label, ok, detail) { results.push({ label, ok: !!ok, detail: ok ? '' : String(detail === undefined ? '' : detail) }); }

async function open(browser, seed, width) {
  const page = await browser.newPage({ viewport: { width: width || 480, height: 820 }, deviceScaleFactor: 1 });
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.addInitScript(fakeChrome, seed);
  await page.goto(PAGE);
  await page.waitForFunction(() => document.querySelectorAll('#fc-threads option').length > 0);
  await page.waitForTimeout(60);
  return { page, errors };
}
const until = (page, fn, arg) => page.waitForFunction(fn, arg, { timeout: 3000 }).then(() => true, () => false);

async function stored(browser) {
  const { page, errors } = await open(browser, { now: NOW, storage: JSON.parse(JSON.stringify(STORED)), tab: true });
  const s = await page.evaluate(() => ({
    options: [...document.querySelectorAll('#fc-threads option')].map((o) => o.textContent),
    turns: [...document.querySelectorAll('.fc-turn')].map((t) => t.textContent),
    bold: !!document.querySelector('.fc-turn b'),
    models: [...document.querySelectorAll('.fc-model')].map((m) => m.textContent)
  }));
  check('the stored threads are listed, the 40-day-old one left out', s.options.length === 2 && s.options[0].indexOf('Rewrite this') === 0, JSON.stringify(s.options));
  check('the current thread shows, model text as text only', s.turns.length === 2 && !s.bold && s.turns[1].indexOf('<b>Thanks</b>') >= 0, JSON.stringify(s));
  check('the model name is under the reply', s.models[0] === 'Groq (llama-3.3-70b)', JSON.stringify(s.models));

  // A follow-up: the thread goes with it as prior turns; the answer shows and is kept.
  await page.evaluate(() => { T.reply = { ok: true, data: { ok: true, answer: 'Please send the report by tomorrow.', provider: 'Gemini', model: 'gemini-2.5-flash', id: 8 } }; });
  await page.fill('#fc-box', 'make it shorter');
  await page.press('#fc-box', 'Enter');
  check('plain Enter only makes a new line', (await page.evaluate(() => T.calls.length)) === 0 && (await page.inputValue('#fc-box')) === 'make it shorter\n');
  await page.fill('#fc-box', 'make it shorter');
  await page.press('#fc-box', 'Control+Enter');
  check('Ctrl+Enter asks', await until(page, () => document.querySelectorAll('.fc-turn').length === 4), await page.textContent('#fc-thread'));
  const call = await page.evaluate(() => T.calls.filter((c) => c.type === 'free_answer')[0]);
  check('a thread follow-up with the turns so far', call && call.body.thread === true && call.body.first === false && call.body.text === 'make it shorter' &&
    call.body.prior_turns.length === 2 && call.body.prior_turns[1].role === 'assistant', JSON.stringify(call));
  const kept = await page.evaluate(() => T.storage.relayFreeChats);
  check('the thread is kept with its answer, at most 20 threads', kept.threads[0].turns.length === 4 && kept.threads.length === 2 && kept.current === 'aaaaaa111111', JSON.stringify(kept));

  // Judged for Claude: the reason shows, no free answer; Send to Claude carries the follow-up.
  await page.evaluate(() => { T.reply = { ok: true, data: { ok: false, code: 'brain_claude', reason: 'This needs careful reasoning, so Claude should answer it.' } }; });
  await page.fill('#fc-box', 'now compare the three contracts');
  await page.click('#fc-ask');
  check('the reason shows with Send to Claude', await until(page, () => /^This needs careful reasoning, so Claude should answer it\. Send to Claude/.test(document.getElementById('fc-status').textContent)),
    await page.textContent('#fc-status'));
  check('no free answer was added', (await page.locator('.fc-ai').count()) === 2 && (await page.locator('.fc-refused').count()) === 1);
  await page.click('#fc-claude');
  check('Send to Claude says it was typed and not sent', await until(page, () => document.getElementById('fc-status').textContent.indexOf('Nothing was sent') >= 0), await page.textContent('#fc-status'));
  const to = await page.evaluate(() => T.calls.filter((c) => c.type === 'free_chat_to_claude')[0]);
  check('it carries the question, the draft and the follow-up', to && to.body.text.indexOf('Rewrite this more politely') === 0 &&
    to.body.text.indexOf('Free model (latest):\nPlease send the report by tomorrow.') > 0 && /now compare the three contracts$/.test(to.body.text), JSON.stringify(to));

  // Not good on one answer, then Copy copies the latest.
  await page.locator('.fc-ai button', { hasText: 'Not good' }).first().click();
  check('Not good sends a verdict for that answer only', await until(page, () => T.calls.some((c) => c.body.op === 'verdict' && c.body.id === 7 && c.body.verdict === 'not_good')));
  await page.click('#fc-copy');
  check('Copy copies the latest answer', await until(page, () => T.copied[0] === 'Please send the report by tomorrow.'), JSON.stringify(await page.evaluate(() => T.copied)));

  // Pick the other thread, then New chat, then Clear all (two clicks).
  await page.selectOption('#fc-threads', 'bbbbbb222222');
  check('picking a thread shows it', await until(page, () => document.getElementById('fc-thread').textContent.indexOf('amortisation') >= 0));
  await page.click('#fc-new');
  check('New chat starts empty', (await page.locator('.fc-turn').count()) === 0 && (await page.inputValue('#fc-threads')) !== 'bbbbbb222222');
  await page.click('#fc-clear');
  check('Clear all asks to be sure first', (await page.textContent('#fc-clear')) === 'Sure? Clear all' && (await page.evaluate(() => T.storage.relayFreeChats.threads.length)) === 2);
  await page.click('#fc-clear');
  check('then removes every thread', await until(page, () => T.storage.relayFreeChats.threads.length === 0), JSON.stringify(await page.evaluate(() => T.storage)));
  check('no page errors', errors.length === 0, errors.join(' | '));
  await page.close();
}

async function noTab(browser) {
  const { page, errors } = await open(browser, { now: NOW, storage: JSON.parse(JSON.stringify(STORED)), tab: false });
  await page.click('#fc-claude');
  check('no claude.ai tab: the text is copied and it says so', await until(page, () => T.copied.length === 1 && document.getElementById('fc-status').textContent.indexOf('copied') >= 0),
    await page.textContent('#fc-status'));
  // The in-page panel moves a thread here: the page shows it at once.
  await page.evaluate(() => {
    const s = JSON.parse(JSON.stringify(T.storage.relayFreeChats));
    s.threads.unshift({ id: 'dddddd444444', created: Date.now(), updated: Date.UTC(2026, 11, 14, 10, 0, 0), turns: [
      { role: 'user', text: 'Moved from the panel', at: 1 }, { role: 'assistant', text: 'Moved answer', by: 'Groq', at: 2 }] });
    s.current = 'dddddd444444';
    chrome.storage.local.set({ relayFreeChats: s });
  });
  check('a thread moved from the panel shows', await until(page, () => document.getElementById('fc-thread').textContent.indexOf('Moved from the panel') >= 0),
    await page.textContent('#fc-thread'));
  check('no page errors', errors.length === 0, errors.join(' | '));
  await page.close();
}

async function widths(browser) {
  for (const w of [1920, 390]) {
    const { page } = await open(browser, { now: NOW, storage: JSON.parse(JSON.stringify(STORED)), tab: true }, w);
    await page.evaluate(() => {
      T.reply = { ok: true, data: { ok: true, answer: 'Please send the report by tomorrow. Thank you for your help with this.', provider: 'Gemini', model: 'gemini-2.5-flash', id: 8 } };
    });
    await page.fill('#fc-box', 'make it shorter and a bit warmer');
    await page.click('#fc-ask');
    await until(page, () => document.querySelectorAll('.fc-turn').length === 4);
    await page.evaluate(() => { T.reply = { ok: true, data: { ok: false, code: 'brain_claude', reason: 'This needs careful reasoning, so Claude should answer it.' } }; });
    await page.fill('#fc-box', 'now compare the three vendor contracts and pick the safest one');
    await page.click('#fc-ask');
    await until(page, () => !document.getElementById('fc-status').hidden && document.querySelectorAll('.fc-refused').length === 1);
    const m = await page.evaluate(() => {
      const r = (s) => document.querySelector(s).getBoundingClientRect();
      return { sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth, box: r('#fc-box').width, thread: r('#fc-thread').width };
    });
    check('no sideways scroll at ' + w + ' px', m.sw <= m.cw, JSON.stringify(m));
    check('the thread fills the width at ' + w + ' px', m.thread >= w - 40, JSON.stringify(m));
    if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'freechat-' + w + '.png') });
    await page.close();
  }
}

(async () => {
  const browser = await chromium.launch();
  try {
    await stored(browser);
    await noTab(browser);
    await widths(browser);
  } catch (e) {
    check('the page checks ran to the end', false, e && e.stack || e);
  } finally {
    await browser.close();
  }
  process.stdout.write(JSON.stringify(results) + '\n');
  process.exit(results.every((r) => r.ok) ? 0 : 1);
})();
