// Parity: every labelled prompt through ext/engine.js with ext/policy.json, compared with Python's answer.
//
//   node tests/parity/run_parity.mjs [--policy ext/policy.json] [--expected FILE]
//
// Without --expected it runs `python eval/parity_dump.py` (stdlib only) into a temp file first.
// Required: category, rec and effort identical for 100% of cases. Also compared and reported (not required):
// ask, why, needs_context, plan_rec and every option's conf, effort, cost, lean.
// Exit code 0 only when the required three are identical everywhere.
import { createRequire } from 'node:module';
import { readFileSync, mkdtempSync, rmSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { tmpdir } from 'node:os';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const RELAY = resolve(HERE, '..', '..');
const require = createRequire(import.meta.url);

export function loadEngine(policyPath = join(RELAY, 'ext', 'policy.json')) {
  // a fresh copy of the engine per call: it keeps the policy in module state
  const path = join(RELAY, 'ext', 'engine.js');
  delete require.cache[require.resolve(path)];
  const engine = require(path);
  engine.setPolicy(JSON.parse(readFileSync(policyPath, 'utf8')));
  return engine;
}

export function pythonExpected(policyPath) {
  const dir = mkdtempSync(join(tmpdir(), 'relay-parity-'));
  const out = join(dir, 'expected.json');
  try {
    execFileSync(process.env.RELAY_PYTHON || 'python', [join(RELAY, 'eval', 'parity_dump.py'), '--policy', policyPath, '--out', out],
      { stdio: ['ignore', 'pipe', 'inherit'], maxBuffer: 1 << 28 });
    return JSON.parse(readFileSync(out, 'utf8'));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

export function compare(engine, dump) {
  const sets = {};
  const diffs = [];
  for (const c of dump.cases) {
    const s = (sets[c.set] ||= { cases: 0, required: 0, full: 0 });
    s.cases++;
    const got = engine.plan(c.text, c.ctx);
    const exp = c.expected;
    const gotEffort = got.rec && got.options[got.rec] ? got.options[got.rec].effort : null;
    const req = got.category === exp.category && got.rec === exp.rec && gotEffort === exp.effort;
    const gotOptions = {};
    for (const [m, o] of Object.entries(got.options)) {
      gotOptions[m] = { conf: o.conf, checks: o.checks, effort: o.effort, cost: o.cost, lean: o.lean };
    }
    const full = req && got.ask === exp.ask && got.why === exp.why && got.needsContext === exp.needs_context &&
      got.planRec === exp.plan_rec && same(gotOptions, exp.options);
    if (req) s.required++;
    if (full) s.full++;
    if (!full && diffs.length < 60) {
      diffs.push({ set: c.set, id: c.id, variant: c.variant, text: c.text.slice(0, 120),
        expected: { category: exp.category, rec: exp.rec, effort: exp.effort, ask: exp.ask, nc: exp.needs_context },
        got: { category: got.category, rec: got.rec, effort: gotEffort, ask: got.ask, nc: got.needsContext, error: got.error },
        optionsEqual: same(gotOptions, exp.options) });
    }
  }
  return { sets, diffs };
}

function main() {
  const args = process.argv.slice(2);
  const opt = (name, dflt) => { const i = args.indexOf(name); return i >= 0 ? args[i + 1] : dflt; };
  const policyPath = resolve(opt('--policy', join(RELAY, 'ext', 'policy.json')));
  const expectedPath = opt('--expected', null);
  const dump = expectedPath ? JSON.parse(readFileSync(expectedPath, 'utf8')) : pythonExpected(policyPath);
  const engine = loadEngine(policyPath);
  const { sets, diffs } = compare(engine, dump);
  let total = 0, req = 0, full = 0;
  for (const [name, s] of Object.entries(sets)) {
    total += s.cases; req += s.required; full += s.full;
    const pct = (100 * s.required / s.cases).toFixed(2);
    console.log(`${name.padEnd(14)} ${String(s.cases).padStart(5)} cases  category+rec+effort identical ${pct}%  (all fields ${(100 * s.full / s.cases).toFixed(2)}%)`);
  }
  console.log(`TOTAL          ${String(total).padStart(5)} cases  category+rec+effort identical ${(100 * req / total).toFixed(2)}%  (all fields ${(100 * full / total).toFixed(2)}%)`);
  if (diffs.length) {
    console.log(`first ${diffs.length} differences:`);
    for (const d of diffs) console.log(JSON.stringify(d));
  }
  process.exit(req === total ? 0 : 1);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();
