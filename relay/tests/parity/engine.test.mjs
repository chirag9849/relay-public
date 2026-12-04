// node --test tests/parity/engine.test.mjs   (node 24 built-ins only)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadEngine, pythonExpected, compare } from './run_parity.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const RELAY = resolve(HERE, '..', '..');
const POLICY = join(RELAY, 'ext', 'policy.json');
const require = createRequire(import.meta.url);

const NEW = { first: true, current: 'opus', chatTokens: 0, attachments: 0, lastModel: null };
const MID = { first: false, current: 'sonnet', chatTokens: 40000, attachments: 0, lastModel: 'sonnet' };

test('parity_all_labelled_sets_100_percent', () => {
  const dump = pythonExpected(POLICY);
  const { sets, diffs } = compare(loadEngine(POLICY), dump);
  const names = Object.keys(sets);
  for (const want of ['layer3', 'history', 'chat_openers', 'prompts']) assert.ok(names.includes(want), `missing set ${want}`);
  for (const [name, s] of Object.entries(sets)) {
    assert.ok(s.cases > 0, name);
    assert.equal(s.required, s.cases, `${name}: category, rec and effort differ: ${JSON.stringify(diffs.slice(0, 3))}`);
    assert.equal(s.full, s.cases, `${name}: other fields differ: ${JSON.stringify(diffs.slice(0, 3))}`);
  }
});

test('parity_catches_a_changed_policy', () => {
  const dump = pythonExpected(POLICY);
  const policy = JSON.parse(readFileSync(POLICY, 'utf8'));
  policy.route.conf_ok = 0.999;
  policy.effort.base.sonnet = 2;
  policy.categorize.rules.translate[0].w = 0;
  const engine = require(join(RELAY, 'ext', 'engine.js'));
  engine.setPolicy(policy);
  const { sets } = compare(engine, dump);
  const bad = Object.values(sets).reduce((n, s) => n + (s.cases - s.required), 0);
  assert.ok(bad > 0, 'a tampered policy must change some answers');
  loadEngine(POLICY); // put the real policy back for the other tests (module state)
});

test('plan_has_the_documented_shape', () => {
  const e = loadEngine(POLICY);
  const r = e.plan('summarise this article in 3 bullets please', NEW);
  assert.deepEqual(Object.keys(r.options).sort(), ['haiku', 'opus', 'sonnet']);
  for (const o of Object.values(r.options)) {
    for (const k of ['conf', 'effort', 'cost', 'lean']) assert.ok(k in o, k);
    assert.equal(typeof o.conf, 'number');
    assert.ok(['low', 'medium', 'high', 'xhigh'].includes(o.effort));
  }
  assert.ok(['haiku', 'sonnet', 'opus'].includes(r.rec));
  assert.equal(typeof r.category, 'string');
  assert.equal(typeof r.why, 'string');
  assert.equal(typeof r.ask, 'boolean');
  assert.ok(r.policyVersion >= 1);
});

test('plan_known_behaviours', () => {
  const e = loadEngine(POLICY);
  assert.equal(e.plan('hi', NEW).category, 'chat');
  assert.equal(e.plan('yes do it', MID).rec, 'sonnet');            // a short reply stays on the last model
  assert.equal(e.plan('yes do it', MID).ask, false);
  const stuck = e.plan("it's still not working, you made it worse, fix it", MID);
  assert.equal(stuck.rec, 'opus');                                  // an earlier fix failed
  assert.equal(stuck.ask, true);
  assert.equal(e.plan('Why does my python script throw a KeyError? Traceback attached', NEW).category, 'debugging');
});

test('attachments_do_not_count_as_high_stakes', () => {
  // Python (learning.looks_high_stakes) has no attachment rule: three files change nothing
  const e = loadEngine(POLICY);
  const t = 'please read these and tell me what you think of them';
  const a = e.plan(t, { ...NEW, attachments: 0 });
  const b = e.plan(t, { ...NEW, attachments: 3 });
  assert.equal(a.stakes, false);
  assert.equal(b.stakes, false);
  assert.equal(b.options.haiku.conf, a.options.haiku.conf);
});

test('engine_handles_extremes', () => {
  // the very first call on a fresh engine, 20,000 words, in Latin, Devanagari and emoji text (cold regexes)
  const words20k = Array.from({ length: 20000 }, (_, i) => 'w' + (i % 97)).join(' ');
  const hindi = 'मुझे यह लेख सरल भाषा में समझाओ और इसका सारांश दो';
  const hi20k = 'मुझे यह लेख सरल '.repeat(5000);
  for (const t of [words20k, hi20k, '😀 word '.repeat(10000)]) {
    const fresh = loadEngine(POLICY);
    const t0 = performance.now();
    fresh.plan(t, MID);
    const ms = performance.now() - t0;
    assert.ok(ms < 50, `first call on 20,000 words took ${ms.toFixed(1)} ms`);
  }
  const e = loadEngine(POLICY);
  // empty and blank
  for (const t of ['', '   ', '\n\t ', ' ']) {
    const r = e.plan(t, NEW);
    assert.equal(r.rec, null);
    assert.deepEqual(r.options, {});
  }
  // Hindi and other scripts
  const h = e.plan(hindi, NEW);
  assert.equal(typeof h.category, 'string');
  assert.ok(h.rec === null || ['haiku', 'sonnet', 'opus'].includes(h.rec));
  // 20,000 words, several kinds of text, each under 50 ms
  const texts = {
    plain: 'lorem ipsum dolor sit amet consectetur '.repeat(3400),
    hindi: (hindi + ' ').repeat(1300),
    code: 'build the app and fix the error in the repo, still not working, check my pc. '.repeat(1500),
    spaces: 'a' + ' '.repeat(120000) + 'b',
    emoji: '😀 word '.repeat(10000),
    oneword: 'x'.repeat(120000),
  };
  for (const [name, t] of Object.entries(texts)) {
    for (const ctx of [NEW, MID]) {
      const t0 = performance.now();
      const r = e.plan(t, ctx);
      const ms = performance.now() - t0;
      assert.ok(ms < 50, `${name}: ${ms.toFixed(1)} ms`);
      assert.ok(r && typeof r.category === 'string', name);
    }
  }
  // never throws, whatever it is given
  const junk = [undefined, null, 0, 42, NaN, {}, [], ['a'], true, () => 1, Symbol('s'), '\ud800', 'a\u0000b', '\udc00x\ud800'];
  const ctxs = [undefined, null, {}, { first: 'yes', chatTokens: 'lots', lastModel: 42, attachments: -5 }, { chatTokens: Infinity },
    { chatTokens: -1, lastModel: 'fable' }, { lastModel: '__proto__' }, 'ctx'];
  for (const j of junk) for (const c of ctxs) assert.doesNotThrow(() => e.plan(j, c));
  const r = e.plan(junk[0], undefined);
  assert.equal(r.rec, null);
});

test('engine_without_a_policy_answers_instead_of_throwing', () => {
  const path = join(RELAY, 'ext', 'engine.js');
  delete require.cache[require.resolve(path)];
  delete globalThis.RelayEngine;
  const e = require(path);
  const r = e.plan('hello there, summarise this', NEW);
  assert.equal(r.rec, null);
  assert.equal(r.error, 'no policy loaded');
  assert.equal(globalThis.RelayEngine, e);
  loadEngine(POLICY);
});

test('engine_is_plain_script_without_requires', () => {
  const src = readFileSync(join(RELAY, 'ext', 'engine.js'), 'utf8');
  assert.ok(!/\brequire\s*\(/.test(src), 'no require');
  assert.ok(!/^\s*(import|export)\s/m.test(src), 'no ES module syntax');
  assert.ok(!/\bfetch\s*\(|XMLHttpRequest|chrome\.|localStorage/.test(src), 'no network or storage');
  // runs as a classic script in a bare context (like a content script)
  const vm = require('node:vm');
  const ctx = vm.createContext({ performance });
  vm.runInContext(src, ctx);
  vm.runInContext('RelayEngine.setPolicy(' + readFileSync(POLICY, 'utf8') + ')', ctx);
  const out = JSON.parse(vm.runInContext('JSON.stringify(RelayEngine.plan("translate this to french", {first:true}))', ctx));
  assert.equal(out.category, 'translate');
});
