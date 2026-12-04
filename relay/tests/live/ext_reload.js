// Live check of the extension's self-update in a real Chromium (tests/test_ext_reload_live.py runs it).
// argv: <ext folder> <new files folder> <new version> <mode: self|manual> <result file>
// 1. Loads the extension from <ext folder> (Developer mode on, as in his Brave), opens a stand-in claude.ai page and
//    types, so the chip shows. 2. Copies <new files folder> over <ext folder>, like Update Relay does. 3. self: waits
//    for the extension to notice and reload itself; manual: reloads it the way the reload arrow does (an extension from
//    before this version cannot reload itself). 4. Types again and writes what it saw to <result file>.
'use strict';
const { chromium } = require('playwright');
const fs = require('fs');
const os = require('os');
const path = require('path');

const [extDir, newDir, newVersion, mode, resultFile] = process.argv.slice(2);
const PAGE = '<!doctype html><html><body><main><div data-testid="chat-input" contenteditable="true" ' +
  'style="width:600px;height:80px;border:1px solid #888;margin:300px auto 0"><p><br></p></div></main></body></html>';
const out = { steps: [] };
const note = (s) => out.steps.push(s);

async function chips(page) {
  return page.evaluate(() => Array.from(document.querySelectorAll('#relay-chip')).map((c) => ({
    gen: c.getAttribute('data-relay-gen'), show: c.getAttribute('data-show'), text: (c.textContent || '').slice(0, 40) })));
}

async function typeSome(page, text) {
  const box = page.locator('[data-testid="chat-input"]');
  await box.click();
  await page.keyboard.press('Control+A');
  await page.keyboard.press('Backspace');
  await page.keyboard.type(text, { delay: 5 });
}

async function waitFor(fn, ms, step = 250) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    const v = await fn();
    if (v) return v;
    await new Promise((r) => setTimeout(r, step));
  }
  return null;
}

(async () => {
  const prof = fs.mkdtempSync(path.join(os.tmpdir(), 'relay-live-'));
  fs.mkdirSync(path.join(prof, 'Default'));
  fs.writeFileSync(path.join(prof, 'Default', 'Preferences'), JSON.stringify({ extensions: { ui: { developer_mode: true } } }));
  const ctx = await chromium.launchPersistentContext(prof, { headless: true, channel: 'chromium',
    args: [`--disable-extensions-except=${extDir}`, `--load-extension=${extDir}`] });
  try {
    await ctx.route('https://claude.ai/**', (r) => r.fulfill({ contentType: 'text/html', body: PAGE }));
    const page = await ctx.newPage();
    await page.goto('https://claude.ai/new');
    let [sw] = ctx.serviceWorkers();
    if (!sw) sw = await ctx.waitForEvent('serviceworker', { timeout: 20000 });
    out.before_version = await sw.evaluate(() => chrome.runtime.getManifest().version);
    await typeSome(page, 'Write a short python function that adds two numbers and explain it');
    out.before = await waitFor(async () => { const c = await chips(page); return c.length ? c : null; }, 15000);
    note('chip before: ' + JSON.stringify(out.before));
    await page.waitForTimeout(4000);
    out.before_settled = await chips(page);                   // the same moment as out.after, to compare like for like

    fs.cpSync(newDir, extDir, { recursive: true });           // Update Relay replaces the files in place
    note('files replaced');
    const t0 = Date.now();
    const reloaded = new Promise((resolve) => ctx.on('serviceworker', (w) => resolve(w)));
    if (mode === 'manual') {
      await sw.evaluate(() => chrome.runtime.reload()).catch(() => {});
    }
    const sw2 = await Promise.race([reloaded, new Promise((r) => setTimeout(() => r(null), 100000))]);
    out.reload_after_s = sw2 ? Math.round((Date.now() - t0) / 100) / 10 : null;
    if (sw2) out.after_version = await sw2.evaluate(() => chrome.runtime.getManifest().version).catch((e) => 'err ' + e);
    // the new copy is put into the open tab without reloading it: its chip gets a new generation
    out.injected = await waitFor(async () => {
      const c = await chips(page);
      return c.length && c.every((x) => x.gen && (!out.before || x.gen !== out.before[0].gen)) ? c : null;
    }, 15000) || await chips(page);
    await typeSome(page, 'Now explain recursion with a simple example in javascript please');
    out.after_shown = await waitFor(async () => {
      const c = await chips(page);
      return c.length && c.some((x) => x.show === '1') ? c : null;
    }, 8000);
    await page.waitForTimeout(4000);
    out.after = await chips(page);
    out.text_kept = await page.evaluate(() => document.querySelector('[data-testid="chat-input"]').textContent);
    // an older copy's chip (no generation) put back by the dead copy is removed at once
    await page.evaluate(() => { const d = document.createElement('div'); d.id = 'relay-chip'; d.textContent = 'old'; document.body.appendChild(d); });
    await page.waitForTimeout(300);
    out.after_foreign = await chips(page);
  } catch (e) {
    out.error = String(e && e.stack || e);
  } finally {
    fs.writeFileSync(resultFile, JSON.stringify(out, null, 2));
    await ctx.close().catch(() => {});
    fs.rmSync(prof, { recursive: true, force: true });
  }
})();
