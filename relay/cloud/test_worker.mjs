// Tests for worker.js with a fake D1 (two of them: its own and the invite service's) and real WebCrypto keys.
// No network. Run: node test_worker.mjs
import assert from "node:assert/strict";
import worker, { validateBatch, validateSavings, validateMessages, validateFriendStats, aggregate, recompute, purgeMessages,
  installIdFor, MAX_ROWS, MAX_INSTALLS, MSG_PER_DAY } from "./worker.js";

let passed = 0;
const tests = [];
const test = (name, fn) => tests.push([name, fn]);

const UUID = (i) => `00000000-0000-4000-8000-${String(i).padStart(12, "0")}`;
const INVITE = (i) => i.toString(16).padStart(32, "0");
const PC = (i) => i.toString(16).padStart(64, "0");
const today = new Date().toISOString().slice(0, 10);
const row = (o = {}) => ({ category: "debugging", size: "20-100", has_attachment: false, surface: "code",
  model: "sonnet", effort: "medium", good: 3, ok: 1, bad: 1, n: 5, ...o });
const batch = (o = {}) => ({ install_id: UUID(1), version: "1", day: today, rows: [row()], ...o });

// ---- fakes

function fakeD1() {
  const db = { batches: new Map(), savings: new Map(), messages: new Map(), stats: new Map(), writes: 0, reads: 0, calls: 0 };
  const stmt = (sql) => {
    const s = { sql, args: [] };
    s.bind = (...a) => ((s.args = a), s);
    s.run = async () => exec(s);
    s.all = async () => exec(s);
    s.first = async () => exec(s);
    return s;
  };
  function exec(s) {
    const q = s.sql.trim();
    db.calls++;
    if (q.startsWith("INSERT OR REPLACE INTO batches")) {
      db.batches.set(s.args[0] + "|" + s.args[1], { install_id: s.args[0], day: s.args[1], body: s.args[2] });
      db.writes++;
      return { success: true };
    }
    if (q.startsWith("SELECT install_id, day, body FROM batches")) {
      const rows = [...db.batches.values()].filter((b) => b.day >= s.args[0]);
      db.reads += rows.length;
      return { results: rows };
    }
    if (q.startsWith("DELETE FROM batches WHERE install_id")) {
      for (const [k, b] of db.batches) if (b.install_id === s.args[0]) db.batches.delete(k);
      db.writes++;
      return { success: true };
    }
    if (q.startsWith("DELETE FROM batches WHERE day")) {
      for (const [k, b] of db.batches) if (b.day < s.args[0]) db.batches.delete(k);
      db.writes++;
      return { success: true };
    }
    if (q.startsWith("INSERT OR REPLACE INTO savings")) {
      const [install_id, date, requests, base_usd, actual_usd, relay_usd, chat_usd, helpers_usd, window_usd, effort_usd, t] = s.args;
      db.savings.set(install_id + "|" + date, { install_id, date, requests, base_usd, actual_usd, relay_usd, chat_usd,
        helpers_usd, window_usd, effort_usd, t });
      db.writes++;
      return { success: true };
    }
    if (q.startsWith("INSERT OR REPLACE INTO friend_stats")) {
      const [install_id, date, version, messages, shown, followed, followed_of, haiku, sonnet, opus, fable, t] = s.args;
      db.stats.set(install_id + "|" + date, { install_id, date, version, messages, shown, followed, followed_of, haiku, sonnet,
        opus, fable, t });
      db.writes++;
      return { success: true };
    }
    if (q.startsWith("SELECT DISTINCT install_id FROM friend_stats")) {
      return { results: [...new Set([...db.stats.values()].map((r) => r.install_id))].map((install_id) => ({ install_id })) };
    }
    if (q.startsWith("SELECT install_id, date, version, messages")) return { results: [...db.stats.values()] };
    if (q.startsWith("SELECT install_id, date, requests, base_usd, actual_usd, t FROM savings")) {
      return { results: [...db.savings.values()] };
    }
    if (q.startsWith("SELECT DISTINCT install_id FROM savings")) {
      return { results: [...new Set([...db.savings.values()].map((r) => r.install_id))].map((install_id) => ({ install_id })) };
    }
    if (q.startsWith("SELECT id FROM messages WHERE install_id")) {
      const [install_id, ...ids] = s.args;
      return { results: [...db.messages.values()].filter((m) => m.install_id === install_id && ids.includes(m.id)).map((m) => ({ id: m.id })) };
    }
    if (q.startsWith("SELECT COUNT(*) AS n FROM messages")) {
      return { n: [...db.messages.values()].filter((m) => m.install_id === s.args[0] && m.t >= s.args[1]).length };
    }
    if (q.startsWith("INSERT INTO messages")) {
      const [install_id, id, t, at, source, text, pick, shown, used, effort, category, picker, others] = s.args;
      const old = db.messages.get(install_id + "|" + id);
      db.messages.set(install_id + "|" + id, { install_id, id, t: old ? old.t : t, at, source, text, pick, shown, used, effort, category, picker, others });
      db.writes++;
      return { success: true };
    }
    if (q.startsWith("DELETE FROM messages WHERE install_id")) {
      let n = 0;
      for (const [k, m] of db.messages) if (m.install_id === s.args[0]) { db.messages.delete(k); n++; }
      db.writes++;
      return { success: true, meta: { changes: n } };
    }
    if (q.startsWith("DELETE FROM messages WHERE t * 1000")) {
      for (const [k, m] of db.messages) if (m.t * 1000 < s.args[0] || m.t < s.args[1]) db.messages.delete(k);
      db.writes++;
      return { success: true };
    }
    if (q === "DELETE FROM messages") {
      db.messages.clear();
      db.writes++;
      return { success: true };
    }
    if (q.startsWith("SELECT install_id, id, t, at, source, text")) {
      return { results: [...db.messages.values()].sort((a, b) => b.t - a.t || (a.id < b.id ? -1 : 1)).slice(0, 5000) };
    }
    throw new Error("unexpected sql " + q);
  }
  db.prepare = stmt;
  db.batch = async (list) => Promise.all(list.map((s) => s.run()));
  return db;
}

// The invite service's database. An invite id made by INVITE(n) belongs to PC(n), unless a list says otherwise.
// It can only be read: prepare() refuses anything but a SELECT and nothing else is offered.
function fakeInvites({ cancelled = [], missing = [], wrongPc = [], notActivated = [], labels = {} } = {}) {
  const db = { queries: [], setting: null, settingFails: false };   // setting: {v, changed} of the key 'messages', or none
  db.prepare = (sql) => {
    db.queries.push(sql);
    assert.match(sql.trim(), /^SELECT /, "the invite database is only ever read");
    const s = { args: [] };
    s.bind = (...a) => ((s.args = a), s);
    if (/FROM settings/.test(sql)) {
      assert.equal(sql, "SELECT v, changed FROM settings WHERE k = 'messages'");
      s.first = async () => { if (db.settingFails) throw new Error("down"); return db.setting; };
      return s;
    }
    if (/FROM pins WHERE invite_id IS NOT NULL/.test(sql)) {     // the owner's labels: every activated invite in labels
      s.all = async () => ({ results: Object.entries(labels).map(([n, label]) => ({ invite_id: INVITE(Number(n)), label,
        activated_at: 1_790_000_000_000, cancelled_at: cancelled.includes(Number(n)) ? 1_700_000_000_000 : null })) });
      return s;
    }
    s.first = async () => {
      const n = parseInt(s.args[0], 16);
      if (missing.includes(n)) return null;
      return { pc: notActivated.includes(n) ? null : wrongPc.includes(n) ? PC(n + 5000) : PC(n),
        cancelled_at: cancelled.includes(n) ? 1_700_000_000_000 : null };
    };
    return s;
  };
  return db;
}

const RSA = { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" };
const keys = await crypto.subtle.generateKey(RSA, true, ["sign", "verify"]);
const otherKeys = await crypto.subtle.generateKey(RSA, true, ["sign", "verify"]);
const hexN = async (pair) => Buffer.from((await crypto.subtle.exportKey("jwk", pair.publicKey)).n, "base64url").toString("hex");
const ACTIVATION_N = await hexN(keys);
const OWNER_KEY = "owner-secret-" + "x".repeat(30);

// A token as the invite service makes it: {payload, sig}, the signature over the exact payload text.
async function sign(fields, pair = keys) {
  const payload = typeof fields === "string" ? fields : JSON.stringify(fields);
  const sig = await crypto.subtle.sign(RSA.name, pair.privateKey, new TextEncoder().encode(payload));
  return { payload, sig: Buffer.from(sig).toString("base64") };
}
const activation = (i, o = {}) => ({ v: 1, kind: "activation", pc: PC(i), invite: INVITE(i), at: new Date().toISOString(), ...o });
const tokens = new Map();
const tokenFor = async (i) => tokens.get(i) ?? (tokens.set(i, await sign(activation(i))), tokens.get(i));

const mkenv = (o = {}, invites = {}) => ({ DB: fakeD1(), INVITES: fakeInvites(invites), ACTIVATION_N, ACTIVATION_E: "65537",
  OWNER_KEY, ...o });

// POST /v1/sync as PC number i (proof: null sends none; headers add e.g. an owner key; raw replaces the body)
const send = async (body, env, { i = 1, proof, headers = {}, raw } = {}) => {
  const p = proof === undefined ? await tokenFor(i) : proof;
  const b = p === null ? body : { ...body, proof: p };
  return worker.fetch(new Request("https://x.test/v1/sync", { method: "POST", body: raw ?? JSON.stringify(b),
    headers: { "content-type": "application/json", ...headers } }), env, {});
};
const owner = { proof: null, headers: { authorization: "Bearer " + OWNER_KEY } };

// ---- validation (the body, without the proof)
test("valid snapshot accepted and stored once per install (the last one wins)", async () => {
  const env = mkenv();
  assert.equal((await send(batch(), env)).status, 200);
  env.DB.batches.forEach((r) => (r.body = JSON.stringify({ ...JSON.parse(r.body), t: 1 })));   // old enough to rewrite
  assert.equal((await send(batch({ rows: [row({ good: 5, ok: 0, bad: 0, n: 5 })] }), env)).status, 200);
  assert.equal(env.DB.batches.size, 1);
  assert.deepEqual(JSON.parse([...env.DB.batches.values()][0].body).c, { "debugging|sonnet|medium": [5, 5] });
  assert.equal(JSON.parse([...env.DB.batches.values()][0].body).a, 1, "marked as checked");
});
test("unknown top-level and row fields are rejected (no text can ride along)", async () => {
  assert.equal(validateBatch(batch({ prompt: "hi" })).ok, false);
  assert.equal(validateBatch(batch({ rows: [{ ...row(), note: "hello" }] })).ok, false);
  const env = mkenv();
  assert.equal((await send(batch({ prompt: "hi" }), env)).status, 400);   // even with a good proof
  assert.equal(env.DB.batches.size, 0);
});
test("missing fields rejected", () => {
  const b = batch(); delete b.version;
  assert.equal(validateBatch(b).ok, false);
  const r = row(); delete r.effort;
  assert.equal(validateBatch(batch({ rows: [r] })).ok, false);
});
test("n over 200, zero, and counts that do not add up are rejected", () => {
  assert.equal(validateBatch(batch({ rows: [row({ good: 201, ok: 0, bad: 0, n: 201 })] })).ok, false);
  assert.equal(validateBatch(batch({ rows: [row({ good: 0, ok: 0, bad: 0, n: 0 })] })).ok, false);
  assert.equal(validateBatch(batch({ rows: [row({ n: 6 })] })).ok, false);
  assert.equal(validateBatch(batch({ rows: [row({ good: 200, ok: 0, bad: 0, n: 200 })] })).ok, true);
});
test("more than 300 rows rejected, 300 accepted", () => {
  assert.equal(validateBatch(batch({ rows: Array(MAX_ROWS + 1).fill(row()) })).ok, false);
  assert.equal(validateBatch(batch({ rows: Array(MAX_ROWS).fill(row()) })).ok, true);
});
test("bad values rejected: category private, size, surface, effort, model text, install id, day", () => {
  for (const bad of [row({ category: "private" }), row({ category: "Has Space" }), row({ size: "huge" }),
    row({ surface: "web" }), row({ effort: "ultra" }), row({ model: "a b c" }), row({ has_attachment: "no" }),
    row({ good: 1.5, ok: 0, bad: 3.5, n: 5 })])
    assert.equal(validateBatch(batch({ rows: [bad] })).ok, false, JSON.stringify(bad));
  assert.equal(validateBatch(batch({ install_id: "not-a-uuid" })).ok, false);
  assert.equal(validateBatch(batch({ day: "2020-01-01" }), today).ok, false);
  assert.equal(validateBatch(batch({ day: "yesterday" })).ok, false);
});
test("body over 64 KB rejected, with and without content-length", async () => {
  const env = mkenv();
  const big = JSON.stringify({ ...batch({ rows: [row()] }), pad: "x".repeat(70000), proof: await tokenFor(1) });
  assert.equal((await send(null, env, { raw: big })).status, 413);
  assert.equal(env.DB.batches.size, 0);
});
test("bad json, wrong method and unknown path", async () => {
  const env = mkenv();
  assert.equal((await send(null, env, { raw: "{nope" })).status, 400);
  assert.equal((await worker.fetch(new Request("https://x.test/v1/sync"), env, {})).status, 405);
  assert.equal((await worker.fetch(new Request("https://x.test/other"), env, {})).status, 404);
});

// ---- aggregation
const KEY = "debugging|sonnet|medium";
const b = (i, n, good, key = KEY) => ({ install_id: UUID(i), cells: { [key]: [good, n] } });
test("cell needs MIN_INSTALLS (2) different installs", () => {
  assert.deepEqual(aggregate([b(1, 5, 4)]), {});
  assert.deepEqual(aggregate([b(1, 5, 4), b(2, 5, 4)])[KEY], { good: 8, n: 10, installs: 2 });
});
test("the same install twice still counts as one install", () => {
  assert.deepEqual(aggregate([b(1, 5, 4), b(1, 5, 4)]), {});
});
test("one install counts at most 8 ratings in a cell, keeping its good share", () => {
  assert.deepEqual(aggregate([b(1, 10000, 10000), b(2, 8, 4)])[KEY], { good: 12, n: 16, installs: 2 });
});
test("from 3 installs one bad PC cannot move the good share outside what the others say", () => {
  const honest = [b(1, 8, 6), b(2, 1, 1)];                       // 75% and 100% good
  const withLiar = aggregate([...honest, b(3, 10000, 0)])[KEY];  // a broken PC: 10000 times bad
  assert.deepEqual(withLiar, { good: 12.75, n: 17, installs: 3 });   // the middle share, 75%
  const praising = aggregate([b(1, 8, 2), b(2, 8, 1), b(3, 10000, 10000)])[KEY];
  assert.ok(praising.good / praising.n <= 0.25, JSON.stringify(praising));
});
test("the caller counts toward MIN_INSTALLS but never in the numbers it gets back", () => {
  const all = [b(1, 4, 4), b(2, 4, 0)];
  assert.deepEqual(aggregate(all, { exclude: UUID(1) })[KEY], { good: 0, n: 4, installs: 1 });
  assert.deepEqual(aggregate(all, { exclude: UUID(2) })[KEY], { good: 4, n: 4, installs: 1 });
  assert.deepEqual(aggregate([b(1, 4, 4)], { exclude: UUID(1) }), {});   // only its own: nothing back
  assert.deepEqual(aggregate([b(2, 4, 4)], { exclude: UUID(1) }), {});   // one other PC alone: not given out
});
test("without effort, an install's efforts are added before its cap; other keys do not mix", () => {
  const two = (i) => ({ install_id: UUID(i), cells: { [KEY]: [6, 6], "debugging|sonnet|high": [0, 6] } });
  assert.deepEqual(Object.keys(aggregate([two(1), two(2)])), ["debugging|sonnet|high", KEY]);
  assert.deepEqual(aggregate([two(1), two(2)], { byEffort: false }),
    { "debugging|sonnet": { good: 8, n: 16, installs: 2 } });
});

// ---- pickers (4.15)
const counts = (o = {}) => ({ n: 3, asked: 1, failed: 0, haiku: 1, sonnet: 1, opus: 1, weaker: 0, same: 3, stronger: 0,
  right: 2, wrong: 1, paise: 40, ...o });
test("picker counts: whole numbers under fixed names only, optional, stored with the snapshot even with no ratings", async () => {
  const ok = validateBatch({ ...batch(), pickers: { "10p": counts() } });
  assert.deepEqual(ok.value.pickers, { "10p": counts() });
  assert.equal("pickers" in validateBatch(batch()).value, false);
  // copies from before 28 Dec 2026 send "disliked": taken, not kept
  assert.deepEqual(validateBatch({ ...batch(), pickers: { "10p": counts({ disliked: 2 }) } }).value.pickers, { "10p": counts() });
  for (const p of [null, [], { "9p": counts() }, { "7p": 5 }, { "7p": counts({ n: -1 }) }, { "7p": counts({ n: 1.5 }) },
    { "7p": counts({ n: "3" }) }, { "7p": counts({ text: "hello" }) }, { "7p": { n: 1 } }, { "7p": counts({ paise: 2e6 }) }]) {
    assert.equal(validateBatch({ ...batch(), pickers: p }).ok, false);
  }
  const env = mkenv();
  assert.equal((await send(batch({ rows: [], pickers: { "17p": counts() } }), env)).status, 200);
  const stored = [...env.DB.batches.values()].map((r) => JSON.parse(r.body));
  assert.deepEqual(stored.map((b) => [b.p, b.c, b.a]), [[{ "17p": counts() }, {}, 1]]);
});

const sh = (o = {}) => ({ n: 3, failed: 0, weaker: 1, same: 1, stronger: 1, right_weaker: 0, right_same: 1, right_stronger: 1,
  wrong_weaker: 1, wrong_same: 0, wrong_stronger: 0, ...o });
test("shadow counts: optional, keys 'on>other' of two different pickers, exact whole-number fields, stored as s", async () => {
  const ok = validateBatch({ ...batch(), shadow: { "7p>10p": sh(), "17p>7p": sh() } });
  assert.deepEqual(ok.value.shadow, { "7p>10p": sh(), "17p>7p": sh() });
  assert.equal(validateBatch({ ...batch(), shadow: { "later>10p": sh() } }).ok, true);
  assert.equal(validateBatch({ ...batch(), shadow: { "10p>later": sh() } }).ok, false);
  assert.equal("shadow" in validateBatch(batch()).value, false);
  assert.equal("shadow" in validateBatch({ ...batch(), shadow: {} }).value, false);
  for (const p of [null, [], 5, { "7p>7p": sh() }, { "7p>9p": sh() }, { "7p": sh() }, { "7p>10p>17p": sh() }, { "7p>10p": 5 },
    { "7p>10p": sh({ n: -1 }) }, { "7p>10p": sh({ n: 1.5 }) }, { "7p>10p": sh({ n: "3" }) }, { "7p>10p": sh({ n: 2e6 }) },
    { "7p>10p": { ...sh(), text: "hi" } }, { "7p>10p": { n: 1 } }]) {
    assert.equal(validateBatch({ ...batch(), shadow: p }).ok, false);
  }
  const env = mkenv();
  assert.equal((await send(batch({ rows: [], shadow: { "17p>10p": sh() } }), env)).status, 200);
  const stored = [...env.DB.batches.values()].map((r) => JSON.parse(r.body));
  assert.deepEqual(stored.map((b) => [b.s, b.p ?? null, b.c, b.a]), [[{ "17p>10p": sh() }, null, {}, 1]]);
  assert.equal((await send(batch({ rows: [], shadow: "x" }), env)).status, 400);
});

// ---- GET /v1/pickers (rule 236): the owner reads each friend PC's newest picker counts, nothing else
const readPickers = (env, headers = owner.headers, method = "GET") =>
  worker.fetch(new Request("https://x.test/v1/pickers", { method, headers }), env, {});
test("pickers read: owner only, newest snapshot per friend PC, his own install left out, no ids beyond 8 characters", async () => {
  const env = mkenv();
  assert.equal((await send(batch({ rows: [], pickers: { "7p": counts() }, shadow: { "7p>10p": sh() } }), env, { i: 1 })).status, 200);
  assert.equal((await send(batch({ rows: [], pickers: { "10p": counts({ n: 9, right: 5, wrong: 4 }) } }), env, { i: 2 })).status, 200);
  assert.equal((await send(batch({ rows: [], pickers: { "17p": counts() } }), env, owner)).status, 200);
  assert.equal((await send(batch(), env, { i: 3 })).status, 200);          // ratings only: no picker numbers to give
  for (const h of [{}, { authorization: "Bearer " + OWNER_KEY + "x" }]) assert.equal((await readPickers(env, h)).status, 401);
  assert.equal((await readPickers(env, owner.headers, "POST")).status, 405);
  const res = await readPickers(env);
  assert.equal(res.status, 200);
  const { installs } = await res.json();
  assert.equal(installs.length, 2, "two friends; the owner's own snapshot and a ratings-only one are left out");
  for (const r of installs) {
    assert.deepEqual(Object.keys(r).sort(), ["day", "pickers", "shadow", "who"]);
    assert.equal(r.who.length, 8);
  }
  const all = installs.map((r) => r.pickers);
  assert.ok(all.some((p) => p["7p"] && p["7p"].n === 3));
  assert.ok(all.some((p) => p["10p"] && p["10p"].wrong === 4));
  assert.ok(installs.some((r) => r.shadow["7p>10p"]));
  assert.ok(!all.some((p) => p["17p"]), "the owner's numbers never come back from here");
});

// ---- sync
const mineBack = async (i, env, rows = [row()]) => (await (await send(batch({ rows }), env, { i })).json()).table;
const age = (db) => {       // make every stored snapshot older than MIN_WRITE_SECONDS
  for (const r of db.batches.values()) {
    const body = JSON.parse(r.body);
    if (!Array.isArray(body)) { body.t -= 3600; r.body = JSON.stringify(body); }
  }
};
const good = (n) => [row({ good: n, ok: 0, bad: 0, n })];
const poor = (n) => [row({ good: 0, ok: 0, bad: n, n })];

test("sync gives back the other installs only, never the caller's own counts", async () => {
  const env = mkenv();
  assert.deepEqual(await mineBack(1, env, good(4)), {});
  assert.deepEqual(await mineBack(2, env, poor(3)), { "debugging|sonnet": { good: 4, n: 4, installs: 1 } });
  assert.deepEqual(await mineBack(1, env, good(4)), { "debugging|sonnet": { good: 0, n: 3, installs: 1 } });
});
test("a repeat or a retry replaces the snapshot: nothing counts twice, and nothing is written", async () => {
  const env = mkenv();
  for (let k = 0; k < 5; k++) await mineBack(1, env, good(4));
  assert.equal(env.DB.batches.size, 1);
  assert.equal(env.DB.writes, 2);          // the first sync's delete and insert only
  age(env.DB);
  await mineBack(1, env, good(4));
  assert.equal(env.DB.writes, 2, "unchanged counts are not rewritten");
  assert.deepEqual((await mineBack(2, env, good(1)))["debugging|sonnet"], { good: 4, n: 4, installs: 1 });
});
test("a changed verdict replaces the old one, at most once in 10 minutes", async () => {
  const env = mkenv();
  await mineBack(1, env, good(1));
  await mineBack(1, env, poor(1));                            // too soon: kept for the next sync
  assert.deepEqual((await mineBack(2, env))["debugging|sonnet"], { good: 1, n: 1, installs: 1 });
  age(env.DB);
  await mineBack(1, env, poor(1));
  assert.deepEqual((await mineBack(2, env))["debugging|sonnet"], { good: 0, n: 1, installs: 1 });
  assert.equal(env.DB.batches.size, 2);
});
test("an empty snapshot removes the caller's rows and still gets the table", async () => {
  const env = mkenv();
  await mineBack(1, env, good(2));
  await mineBack(2, env, good(2));
  await mineBack(3, env, poor(2));
  const table = await mineBack(1, env, []);
  assert.equal(env.DB.batches.size, 2);
  assert.deepEqual(table["debugging|sonnet"], { good: 2, n: 4, installs: 2 });
  const writes = env.DB.writes;
  await mineBack(1, env, []);
  assert.equal(env.DB.writes, writes, "nothing to delete, nothing written");
});
test("beyond MAX_INSTALLS a new install is refused; known ones carry on", async () => {
  const env = mkenv();
  for (let i = 1; i <= MAX_INSTALLS; i++) assert.equal((await send(batch(), env, { i })).status, 200);
  assert.equal((await send(batch(), env, { i: 999 })).status, 429);
  assert.equal(env.DB.batches.size, MAX_INSTALLS);
  assert.equal((await send(batch(), env, { i: 1 })).status, 200);
  assert.equal((await send(batch({ rows: [] }), env, { i: 999 })).status, 200);   // reading stores nothing
  assert.equal(env.DB.batches.size, MAX_INSTALLS);
});
test("sync checks the body, is POST only and is not cached", async () => {
  const env = mkenv();
  assert.equal((await send(batch({ rows: [row({ n: 6 })] }), env)).status, 400);
  assert.equal(env.DB.batches.size, 0);
  assert.equal((await worker.fetch(new Request("https://x.test/v1/sync"), env, {})).status, 405);
  assert.equal((await send(batch(), env)).headers.get("cache-control"), "no-store");
});

// ---- who may call: a friend's activation token, or the owner's key; nothing else
const nothingHappened = async (res, env) => {
  assert.equal(res.status, 401);
  const text = await res.text();
  assert.ok(!text.includes("table"), "no table in a refusal");
  assert.equal(env.DB.batches.size, 0, "nothing stored");
  assert.equal(env.DB.writes, 0);
  assert.equal(env.DB.calls, 0, "the learning database was not even read");
};

test("no proof and no key: refused, nothing stored, no table", async () => {
  const env = mkenv();
  await nothingHappened(await send(batch(), env, { proof: null }), env);
  await nothingHappened(await send(batch({ rows: [] }), env, { proof: null }), env);    // not even a read
  await nothingHappened(await send(batch(), env, { proof: null, headers: { authorization: "Bearer nope" } }), env);
  await nothingHappened(await send(batch(), env, { proof: null, headers: { authorization: OWNER_KEY } }), env);
});
test("a proof signed by another key, or changed after signing, is refused", async () => {
  const env = mkenv();
  await nothingHappened(await send(batch(), env, { proof: await sign(activation(1), otherKeys) }), env);
  const t = await tokenFor(1);
  await nothingHappened(await send(batch(), env, { proof: { ...t, payload: t.payload.replace(INVITE(1), INVITE(2)) } }), env);
  await nothingHappened(await send(batch(), env, { proof: { ...t, sig: t.sig.slice(4) + "AAAA" } }), env);
  await nothingHappened(await send(batch(), env, { proof: { payload: t.payload } }), env);
  await nothingHappened(await send(batch(), env, { proof: { payload: t.payload, sig: "!!not base64!!" } }), env);
  await nothingHappened(await send(batch(), env, { proof: { payload: 5, sig: t.sig } }), env);
  await nothingHappened(await send(batch(), env, { proof: "token" }), env);
  await nothingHappened(await send(batch(), env, { proof: { payload: "x".repeat(5000), sig: t.sig } }), env);
});
test("only a signed activation token v 1 counts: not a check reply, not another version, no loose ids", async () => {
  const env = mkenv();
  for (const fields of [activation(1, { kind: "check" }), activation(1, { kind: undefined }), activation(1, { v: 2 }),
    activation(1, { v: undefined }), activation(1, { invite: "abc" }), activation(1, { invite: 5 }),
    activation(1, { pc: "abc" }), activation(1, { pc: undefined }), activation(1, { invite: "A".repeat(32) })])
    await nothingHappened(await send(batch(), env, { proof: await sign(fields) }), env);
  await nothingHappened(await send(batch(), env, { proof: await sign("[1,2]") }), env);
  await nothingHappened(await send(batch(), env, { proof: await sign("not json") }), env);
});
test("the invite must exist, be activated on the same PC and not be cancelled", async () => {
  for (const invites of [{ missing: [1] }, { cancelled: [1] }, { wrongPc: [1] }, { notActivated: [1] }]) {
    const env = mkenv({}, invites);
    await nothingHappened(await send(batch(), env), env);
    assert.equal(env.INVITES.queries.length, 1, "one lookup");
  }
  const env = mkenv({}, { cancelled: [1] });
  assert.equal((await send(batch(), env, { i: 2 })).status, 200, "another invite is not affected");
});
test("cancelling an invite stops its sharing from then on", async () => {
  const invites = { cancelled: [] };
  const env = mkenv({}, invites);
  assert.equal((await send(batch(), env)).status, 200);
  invites.cancelled.push(1);                                   // the owner's cancel button
  const writes = env.DB.writes;
  age(env.DB);
  assert.equal((await send(batch({ rows: good(2) }), env)).status, 401);
  assert.equal(env.DB.writes, writes);
});
test("the invite database is only read, and a lookup is made for a valid signature only", async () => {
  const env = mkenv();
  await send(batch(), env);
  await send(batch(), env, { proof: await sign(activation(1), otherKeys) });
  await send(batch(), env, { proof: null });
  assert.equal(env.INVITES.queries.length, 1);
  assert.match(env.INVITES.queries[0], /^SELECT pc, cancelled_at FROM pins WHERE invite_id = \?$/);
  assert.deepEqual(Object.keys(env.INVITES).sort(), ["prepare", "queries", "setting", "settingFails"], "the fake offers no write path either");
});
test("the stored install id comes from the invite; the client's id is ignored", async () => {
  const env = mkenv();
  await send(batch({ install_id: UUID(7) }), env, { i: 1 });
  await send(batch({ install_id: UUID(8) }), env, { i: 1 });          // the same invite posing as another install
  await send(batch({ install_id: UUID(1) }), env, { i: 1 });
  assert.equal(env.DB.batches.size, 1, "one invite is one install");
  const id = await installIdFor("invite:" + INVITE(1));
  assert.match(id, /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/);
  assert.deepEqual([...env.DB.batches.values()].map((r) => r.install_id), [id]);
  assert.ok(![UUID(1), UUID(7), UUID(8)].includes(id));
  assert.notEqual(id, await installIdFor("invite:" + INVITE(2)));
  assert.notEqual(id, await installIdFor("owner"));
  assert.equal(await installIdFor("invite:" + INVITE(1)), id, "stable");
});
test("one invite cannot fill the service with made-up installs", async () => {
  const env = mkenv();
  for (let k = 1; k <= 80; k++) await send(batch({ install_id: UUID(k) }), env, { i: 3 });
  assert.equal(env.DB.batches.size, 1);
});
test("the owner's key is accepted, with no proof, and counts as one install of its own", async () => {
  const env = mkenv();
  assert.equal((await send(batch({ install_id: UUID(9), rows: good(4) }), env, owner)).status, 200);
  assert.deepEqual([...env.DB.batches.values()].map((r) => r.install_id), [await installIdFor("owner")]);
  assert.equal(env.INVITES.queries.length, 0, "the owner needs no invite");
  assert.deepEqual((await mineBack(2, env, poor(3)))["debugging|sonnet"], { good: 4, n: 4, installs: 1 });
  const back = await (await send(batch({ rows: good(4) }), env, owner)).json();
  assert.deepEqual(back.table["debugging|sonnet"], { good: 0, n: 3, installs: 1 }, "the owner gets the others, not itself");
});
test("a wrong, missing or too short owner key is refused", async () => {
  const bearer = (k) => ({ proof: null, headers: { authorization: "Bearer " + k } });
  for (const [env, k] of [[mkenv(), OWNER_KEY + "x"], [mkenv(), OWNER_KEY.slice(1)], [mkenv(), ""],
    [mkenv({ OWNER_KEY: undefined }), OWNER_KEY], [mkenv({ OWNER_KEY: "" }), ""],
    [mkenv({ OWNER_KEY: "short" }), "short"], [mkenv({ OWNER_KEY: 12345 }), "12345"]])
    await nothingHappened(await send(batch(), env, bearer(k)), env);
  const env = mkenv({ OWNER_KEY: OWNER_KEY + "\n" });          // a secret piped in may end in a newline
  assert.equal((await send(batch(), env, owner)).status, 200);
});
test("without the public key or the invite database nothing is accepted", async () => {
  // the changed key must differ: a random key starts with "e" one time in eight (failed on GitHub's Mac, 2 Dec 2026)
  for (const env of [mkenv({ ACTIVATION_N: undefined }), mkenv({ ACTIVATION_N: "abcd" }), mkenv({ ACTIVATION_E: "3" }),
    mkenv({ ACTIVATION_E: undefined }), mkenv({ INVITES: undefined }), mkenv({ ACTIVATION_N: (ACTIVATION_N[0] === "e" ? "d" : "e") + ACTIVATION_N.slice(1) })])
    await nothingHappened(await send(batch(), env), env);
  const env = mkenv({ INVITES: undefined });
  assert.equal((await send(batch(), env, owner)).status, 200, "the owner's key needs neither");
});
test("a failing invite database gives 500 and stores nothing", async () => {
  const env = mkenv({ INVITES: { prepare: () => { throw new Error("down"); } } });
  assert.equal((await send(batch(), env)).status, 500);
  assert.equal(env.DB.batches.size, 0);
});
test("snapshots stored before the check (no a flag, or an older client's batch) are never counted", async () => {
  const env = mkenv();
  env.DB.batches.set("a", { install_id: UUID(21), day: today, body: JSON.stringify(good(3)) });
  env.DB.batches.set("b", { install_id: UUID(22), day: today, body: JSON.stringify({ t: 1, c: { [KEY]: [3, 3] } }) });
  assert.deepEqual(await mineBack(2, env, good(1)), {});                           // nobody else counted yet
  assert.equal(env.DB.batches.size, 3);
  assert.deepEqual((await mineBack(3, env, good(1)))["debugging|sonnet"], { good: 1, n: 1, installs: 1 });
  for (let i = 1; i <= MAX_INSTALLS - 2; i++) env.DB.batches.set("n" + i, { install_id: UUID(100 + i), day: today,
    body: JSON.stringify({ t: 1, c: { [KEY]: [1, 1] }, a: 1 }) });
  assert.equal((await send(batch(), env, { i: 4 })).status, 429, "only checked installs fill the places");
  assert.equal((await send(batch(), env, { i: 2 })).status, 200);
});

// ---- the old open routes, and the cron
test("/v1/batch and /v1/table are switched off for everyone, the owner included", async () => {
  const env = mkenv();
  for (const path of ["/v1/batch", "/v1/table"])
    for (const method of ["GET", "POST"]) {
      const req = (extra = {}) => new Request("https://x.test" + path, { method, body: method === "POST" ? JSON.stringify(batch()) : undefined, ...extra });
      assert.equal((await worker.fetch(req(), env, {})).status, 410, method + " " + path);
      assert.equal((await worker.fetch(req({ headers: { authorization: "Bearer " + OWNER_KEY } }), env, {})).status, 410);
    }
  assert.equal(env.DB.calls, 0);
  assert.equal(env.INVITES.queries.length, 0);
});
test("the cron only deletes snapshots older than 90 days", async () => {
  const env = mkenv();
  for (let i = 1; i <= 3; i++) await send(batch(), env, { i });
  env.DB.batches.set("old", { install_id: UUID(9), day: "2020-01-01", body: JSON.stringify({ t: 1, c: {}, a: 1 }) });
  await recompute(env);
  assert.ok(![...env.DB.batches.values()].some((x) => x.day === "2020-01-01"));
  assert.equal(env.DB.batches.size, 3);
  env.DB.batches.set("old", { install_id: UUID(9), day: "2020-01-01", body: "[]" });
  await worker.scheduled({}, env, {});
  assert.equal(env.DB.batches.size, 3);
});
test("D1 failure gives 500, not a crash", async () => {
  const env = mkenv({ DB: { prepare: () => { throw new Error("down"); } } });
  assert.equal((await send(batch(), env)).status, 500);
});

// ---- /v1/savings: a friend's daily totals
const dayAgo = (n) => new Date(Date.now() - n * 86400000).toISOString().slice(0, 10);
const sday = (o = {}) => ({ date: today, requests: 120, base_usd: 10, actual_usd: 6, relay_usd: 0.2, chat_usd: 2, helpers_usd: 1,
  window_usd: 0.5, effort_usd: 0.5, ...o });
const sbody = (days = [sday()]) => ({ version: "2", days });
const sendSavings = async (body, env, { i = 1, proof, headers = {}, raw } = {}) => {
  const p = proof === undefined ? await tokenFor(i) : proof;
  const b = p === null ? body : { ...body, proof: p };
  return worker.fetch(new Request("https://x.test/v1/savings", { method: "POST", body: raw ?? JSON.stringify(b),
    headers: { "content-type": "application/json", ...headers } }), env, {});
};

test("savings: a friend's days are stored under the invite's id, and a repeat replaces them", async () => {
  const env = mkenv();
  assert.equal((await sendSavings(sbody([sday(), sday({ date: dayAgo(1), requests: 7 })]), env)).status, 200);
  assert.equal(env.DB.savings.size, 2);
  const id = await installIdFor("invite:" + INVITE(1));
  assert.ok([...env.DB.savings.values()].every((r) => r.install_id === id));
  assert.equal((await sendSavings(sbody([sday({ requests: 130 })]), env)).status, 200);   // a later, bigger send
  assert.equal(env.DB.savings.size, 2, "same install and date: replaced, never doubled");
  assert.equal(env.DB.savings.get(id + "|" + today).requests, 130);
  assert.equal(env.DB.batches.size, 0, "the rating snapshots are not touched");
});
test("savings: the owner's key gets 403, others get 401, and nothing is stored", async () => {
  const env = mkenv();
  assert.equal((await sendSavings(sbody(), env, owner)).status, 403);
  assert.equal((await sendSavings(sbody(), env, { proof: null })).status, 401);
  assert.equal((await sendSavings(sbody(), env, { proof: await sign(activation(1), otherKeys) })).status, 401);
  assert.equal((await sendSavings(sbody(), mkenv({}, { cancelled: [1] }))).status, 401);
  assert.equal(env.DB.savings.size, 0);
  assert.equal(env.DB.writes, 0);
});
test("savings: unknown fields, text, wrong types and bad numbers are refused", async () => {
  const bad = [
    { ...sbody(), install_id: UUID(1) }, { ...sbody(), note: "hi" }, { version: "2" }, { days: [sday()] },
    sbody([]), sbody([{ ...sday(), project: "x" }]), sbody([{ ...sday(), prompt: "hello" }]),
    sbody([(({ effort_usd, ...r }) => r)(sday())]), sbody("x"), sbody([null]), sbody([[]]),
    sbody([sday({ date: "2026-13-01" })]), sbody([sday({ date: "2026-02-30" })]), sbody([sday({ date: "yesterday" })]),
    sbody([sday({ date: dayAgo(46) })]), sbody([sday({ date: dayAgo(-2) })]), sbody([sday(), sday()]),
    sbody([sday({ requests: -1 })]), sbody([sday({ requests: 20001 })]), sbody([sday({ requests: 1.5 })]),
    sbody([sday({ requests: "5" })]), sbody([sday({ base_usd: "10" })]), sbody([sday({ base_usd: null })]),
    sbody([sday({ base_usd: -1 })]), sbody([sday({ base_usd: 2001, chat_usd: 1995, actual_usd: 6 })]),
    sbody([sday({ actual_usd: 2001, base_usd: 2000 })]), sbody([sday({ relay_usd: 51 })]), sbody([sday({ relay_usd: -0.1 })]),
    sbody([sday({ chat_usd: 2001, helpers_usd: -1998.5 })]),
    sbody([sday({ chat_usd: 5 })]),
    { ...sbody(), version: "a b" }, { ...sbody(), version: 2 },
    sbody(Array.from({ length: 41 }, (_, k) => sday({ date: dayAgo(k) }))),
  ];
  for (const body of bad) {
    const env = mkenv();
    assert.equal((await sendSavings(body, env)).status, 400, JSON.stringify(body).slice(0, 120));
    assert.equal(env.DB.savings.size, 0);
  }
  const env = mkenv();
  assert.equal((await sendSavings(null, env, { raw: "{ nope" })).status, 400);
  // not finite: JSON cannot carry them, and the validator refuses them if something else does
  assert.equal(validateSavings(sbody([sday({ base_usd: Infinity })]), today).ok, false);
  assert.equal(validateSavings(sbody([sday({ base_usd: NaN })]), today).ok, false);
});
test("savings: one bad day refuses the whole post; the edges of the bounds pass", async () => {
  const env = mkenv();
  assert.equal((await sendSavings(sbody([sday(), sday({ date: dayAgo(1), relay_usd: 99 })]), env)).status, 400);
  assert.equal(env.DB.savings.size, 0);
  const edge = [sday({ date: dayAgo(45), requests: 0, base_usd: 0, actual_usd: 0, relay_usd: 0, chat_usd: 0, helpers_usd: 0, window_usd: 0, effort_usd: 0 }),
    sday({ date: dayAgo(-1), requests: 20000, base_usd: 2000, actual_usd: 2000, relay_usd: 50, chat_usd: 5, helpers_usd: -5, window_usd: 0, effort_usd: 0 }),
    sday({ date: dayAgo(2), base_usd: 10, actual_usd: 10, chat_usd: 0.04, helpers_usd: 0, window_usd: 0, effort_usd: 0 }),   // within 0.05
    sday({ date: dayAgo(3), base_usd: 1000, actual_usd: 600, chat_usd: 395, helpers_usd: 0, window_usd: 0, effort_usd: 0 })];  // within 1%
  assert.equal((await sendSavings(sbody(edge), env)).status, 200);
  assert.equal(env.DB.savings.size, 4);
  assert.equal((await sendSavings(sbody(Array.from({ length: 40 }, (_, k) => sday({ date: dayAgo(k) }))), mkenv())).status, 200);
});
test("savings: more than 60 installs are refused, known ones carry on; GET is 405; large bodies 413", async () => {
  const env = mkenv();
  for (let k = 1; k <= MAX_INSTALLS; k++) env.DB.savings.set(UUID(k) + "|" + today, { install_id: UUID(k), date: today });
  assert.equal((await sendSavings(sbody(), env, { i: 3 })).status, 429);
  const id = await installIdFor("invite:" + INVITE(4));
  env.DB.savings.set(id + "|" + dayAgo(1), { install_id: id, date: dayAgo(1) });
  env.DB.savings.delete(UUID(1) + "|" + today);
  assert.equal((await sendSavings(sbody(), env, { i: 4 })).status, 200);
  assert.equal((await worker.fetch(new Request("https://x.test/v1/savings"), env, {})).status, 405);
  assert.equal((await sendSavings(sbody(), env, { raw: " ".repeat(70 * 1024) })).status, 413);
});
test("savings: a failing database gives 500", async () => {
  const env = mkenv({ DB: { prepare: () => { throw new Error("down"); } } });
  assert.equal((await sendSavings(sbody(), env)).status, 500);
});

// ---- /v1/friend_stats: a friend's daily use counts (4 Dec 2026, rule 117)
const fday = (o = {}) => ({ date: today, messages: 20, shown: 15, followed: 9, followed_of: 12, haiku: 5, sonnet: 10, opus: 4,
  fable: 0, ...o });
const fbody = (days = [fday()], version = "5.2") => ({ version, days });
const sendStats = async (body, env, { i = 1, proof, headers = {}, raw } = {}) => {
  const p = proof === undefined ? await tokenFor(i) : proof;
  const b = p === null ? body : { ...body, proof: p };
  return worker.fetch(new Request("https://x.test/v1/friend_stats", { method: "POST", body: raw ?? JSON.stringify(b),
    headers: { "content-type": "application/json", ...headers } }), env, {});
};
const readStats = (env, headers = owner.headers) => worker.fetch(new Request("https://x.test/v1/friend_stats",
  { headers }), env, {});

test("friend stats: a friend's days are stored under the invite's id, and a repeat replaces them", async () => {
  const env = mkenv();
  assert.equal((await sendStats(fbody([fday(), fday({ date: dayAgo(1), messages: 3, shown: 1, followed: 0,
    followed_of: 1, haiku: 1, sonnet: 1, opus: 0 })]), env)).status, 200);
  assert.equal(env.DB.stats.size, 2);
  const id = await installIdFor("invite:" + INVITE(1));
  assert.ok([...env.DB.stats.values()].every((r) => r.install_id === id && r.version === "5.2"));
  assert.equal((await sendStats(fbody([fday({ messages: 25 })]), env)).status, 200);
  assert.equal(env.DB.stats.size, 2, "same install and date: replaced, never doubled");
  assert.equal(env.DB.stats.get(id + "|" + today).messages, 25);
  assert.equal(env.DB.batches.size + env.DB.savings.size + env.DB.messages.size, 0, "the other tables are not touched");
});
test("friend stats: the owner's key gets 403, no proof or a cancelled invite 401, nothing stored", async () => {
  const env = mkenv();
  assert.equal((await sendStats(fbody(), env, owner)).status, 403);
  assert.equal((await sendStats(fbody(), env, { proof: null })).status, 401);
  assert.equal((await sendStats(fbody(), env, { proof: await sign(activation(1), otherKeys) })).status, 401);
  assert.equal((await sendStats(fbody(), mkenv({}, { cancelled: [1] }))).status, 401);
  assert.equal((await sendStats(fbody(), mkenv({}, { wrongPc: [1] }))).status, 401);
  assert.equal(env.DB.stats.size, 0);
  assert.equal(env.DB.writes, 0);
});
test("friend stats: unknown fields, text, counts that do not fit and bad dates are refused", async () => {
  const bad = [
    { ...fbody(), install_id: UUID(1) }, { ...fbody(), note: "hi" }, { version: "5.2" }, { days: [fday()] }, fbody([]),
    fbody([{ ...fday(), prompt: "hello" }]), fbody([(({ fable, ...r }) => r)(fday())]), fbody([null]), fbody("x"),
    fbody([fday({ date: "2026-02-30" })]), fbody([fday({ date: dayAgo(46) })]), fbody([fday({ date: dayAgo(-2) })]),
    fbody([fday(), fday()]), fbody([fday({ messages: -1 })]), fbody([fday({ messages: 20001 })]),
    fbody([fday({ messages: 1.5 })]), fbody([fday({ messages: "20" })]), fbody([fday({ shown: 21 })]),
    fbody([fday({ followed_of: 16 })]), fbody([fday({ followed: 13 })]), fbody([fday({ opus: 6 })]),
    fbody([fday()], "a b"), fbody([fday()], 5), fbody(Array.from({ length: 41 }, (_, k) => fday({ date: dayAgo(k) }))),
  ];
  for (const body of bad) {
    const env = mkenv();
    assert.equal((await sendStats(body, env)).status, 400, JSON.stringify(body).slice(0, 120));
    assert.equal(env.DB.stats.size, 0);
  }
  assert.equal(validateFriendStats(fbody([fday({ messages: 0, shown: 0, followed: 0, followed_of: 0, haiku: 0, sonnet: 0,
    opus: 0 })]), today).ok, true, "a day with nothing is fine");
});
test("friend stats: more than 60 installs are refused, known ones carry on; PUT is 405; large bodies 413", async () => {
  const env = mkenv();
  for (let k = 1; k <= MAX_INSTALLS; k++) env.DB.stats.set(UUID(k) + "|" + today, { install_id: UUID(k), date: today });
  assert.equal((await sendStats(fbody(), env, { i: 3 })).status, 429);
  const id = await installIdFor("invite:" + INVITE(4));
  env.DB.stats.set(id + "|" + dayAgo(1), { install_id: id, date: dayAgo(1) });
  env.DB.stats.delete(UUID(1) + "|" + today);
  assert.equal((await sendStats(fbody(), env, { i: 4 })).status, 200);
  assert.equal((await worker.fetch(new Request("https://x.test/v1/friend_stats", { method: "PUT" }), env, {})).status, 405);
  assert.equal((await sendStats(fbody(), env, { raw: " ".repeat(70 * 1024) })).status, 413);
});
test("friend stats: the owner reads them per invite, by his label, with savings; others get 401", async () => {
  const env = mkenv({}, { labels: { 1: "Rahul laptop", 2: "", 3: "Old one" }, cancelled: [3] });
  assert.equal((await sendStats(fbody([fday(), fday({ date: dayAgo(1), messages: 0, shown: 0, followed: 0, followed_of: 0,
    haiku: 0, sonnet: 0, opus: 0 })]), env, { i: 1 })).status, 200);
  assert.equal((await sendStats(fbody([fday({ date: dayAgo(2) })], "5.1"), env, { i: 1 })).status, 200);
  assert.equal((await sendSavings(sbody([sday(), sday({ date: dayAgo(1), requests: 7 })]), env, { i: 1 })).status, 200);
  for (const h of [{}, { authorization: "Bearer nope" }]) assert.equal((await readStats(env, h)).status, 401);
  const proofOnly = await worker.fetch(new Request("https://x.test/v1/friend_stats", { method: "GET" }), env, {});
  assert.equal(proofOnly.status, 401);
  const r = await readStats(env);
  assert.equal(r.status, 200);
  assert.equal(r.headers.get("cache-control"), "no-store");
  const { friends } = await r.json();
  assert.equal(friends.length, 3);
  const one = friends.find((f) => f.label === "Rahul laptop");
  assert.equal(one.invite, INVITE(1).slice(0, 8));
  assert.equal(friends.filter((f) => f.label === null).length, 1);
  assert.deepEqual([one.active_days, one.messages, one.shown, one.followed, one.followed_of, one.followed_share],
    [2, 40, 30, 18, 24, 0.75]);
  assert.deepEqual(one.picks, { haiku: 10, sonnet: 20, opus: 8, fable: 0 });
  assert.equal(one.version, "5.2", "the newest day's version");
  assert.deepEqual([one.first_day, one.last_day], [dayAgo(2), today]);
  assert.deepEqual(one.savings, { days: 2, requests: 127, base_usd: 20, actual_usd: 12, saved_usd: 8 });
  assert.ok(one.last_seen > 0);
  const quiet = friends.find((f) => f.label === null);              // invite 2: an empty label, nothing sent yet
  assert.deepEqual([quiet.label, quiet.messages, quiet.last_seen, quiet.followed_share], [null, 0, null, null]);
  assert.equal(friends.find((f) => f.label === "Old one").cancelled, true);
  assert.ok(env.INVITES.queries.every((q) => /^SELECT /.test(q)), "the invite database is only read");
  assert.ok(!JSON.stringify(friends).includes(INVITE(1)), "only the first 8 characters of an invite id");
});
test("friend stats: counts from an install whose invite is gone are listed without a label", async () => {
  const env = mkenv();
  assert.equal((await sendStats(fbody(), env, { i: 1 })).status, 200);
  const env2 = { ...env, INVITES: fakeInvites({ labels: {} }) };
  const { friends } = await (await readStats(env2)).json();
  assert.deepEqual([friends.length, friends[0].label, friends[0].messages], [1, null, 20]);
});

// ---- /v1/messages: friends' messages, only while the owner's switch is on

const NOW_MS = () => Date.now();
const mid = (n) => n.toString(16).padStart(32, "0");
const msg = (n = 1, o = {}) => ({ id: mid(n), at: Math.floor(Date.now() / 1000) - 60, source: "code", text: "please fix my parser " + n,
  pick: "sonnet", shown: "sonnet", used: "opus", effort: "medium", category: "debugging", ...o });
const mbody = (epoch, messages = [msg()]) => ({ version: "4.12", epoch, messages });
const onEnv = (o = {}, invites = {}) => {
  const changed = NOW_MS() - 3600e3;
  const env = mkenv(o, invites);
  env.INVITES.setting = { v: "on", changed };
  env.changed = changed;
  return env;
};
const post = async (path, body, env, { i = 1, proof, headers = {}, raw } = {}) => {
  const p = proof === undefined ? await tokenFor(i) : proof;
  const b = p === null ? body : { ...body, proof: p };
  return worker.fetch(new Request("https://x.test" + path, { method: "POST", body: raw ?? JSON.stringify(b),
    headers: { "content-type": "application/json", ...headers } }), env, {});
};
const sendMsgs = (body, env, o) => post("/v1/messages", body, env, o);
const readMsgs = (env, headers = { authorization: "Bearer " + OWNER_KEY }) =>
  worker.fetch(new Request("https://x.test/v1/messages", { headers }), env, {});
const rowFor = async (i) => installIdFor("invite:" + INVITE(i));

test("messages: a friend's message is stored under the invite's id with its fields; a repeat replaces it", async () => {
  const env = onEnv();
  const r = await sendMsgs(mbody(env.changed, [msg(1), msg(2)]), env);
  assert.deepEqual([r.status, await r.json()], [200, { stored: 2 }]);
  const id = await rowFor(1);
  assert.equal(env.DB.messages.size, 2);
  const first = env.DB.messages.get(id + "|" + mid(1));
  assert.deepEqual([first.install_id, first.text, first.pick, first.shown, first.used, first.effort, first.category, first.source],
    [id, "please fix my parser 1", "sonnet", "sonnet", "opus", "medium", "debugging", "code"]);
  assert.ok(Math.abs(first.t - Date.now() / 1000) < 5);
  first.t -= 1000;
  const kept = first.t;
  assert.equal((await sendMsgs(mbody(env.changed, [msg(1, { text: "edited", pick: null })]), env)).status, 200);
  assert.equal(env.DB.messages.size, 2, "same install and id: replaced, never doubled");
  assert.deepEqual([env.DB.messages.get(id + "|" + mid(1)).text, env.DB.messages.get(id + "|" + mid(1)).pick, env.DB.messages.get(id + "|" + mid(1)).t],
    ["edited", null, kept]);
  assert.equal((await sendMsgs(mbody(env.changed), env, { i: 2 })).status, 200);
  assert.equal(env.DB.messages.size, 3, "another install has its own rows");
  assert.equal(env.DB.batches.size + env.DB.savings.size, 0, "the other tables are not touched");
});
test("messages: the same id twice in one post is kept once", async () => {
  const env = onEnv();
  const r = await sendMsgs(mbody(env.changed, [msg(1), msg(1, { text: "later" })]), env);
  assert.deepEqual(await r.json(), { stored: 1 });
  assert.equal([...env.DB.messages.values()][0].text, "later");
});
test("messages: the edges pass: 50 items, 2000 characters, no model words, the three sources", async () => {
  const env = onEnv();
  const items = Array.from({ length: 50 }, (_, k) => msg(k + 1, { source: ["code", "web", "desktop"][k % 3], text: "x".repeat(2000),
    pick: null, shown: null, used: null, effort: null, category: null }));
  assert.equal((await sendMsgs(mbody(env.changed, items), env)).status, 200);
  assert.equal(env.DB.messages.size, 50);
  assert.equal((await sendMsgs(mbody(env.changed, [msg(60, { pick: "a".repeat(40) + "" })]), env)).status, 200);
});
test("messages: unknown fields, text where none belongs, wrong types and bad values are refused, nothing stored", async () => {
  const E = 5;
  const bad = [
    { ...mbody(E), install_id: UUID(1) }, { ...mbody(E), note: "hi" }, { version: "1", epoch: E }, { epoch: E, messages: [msg()] },
    { ...mbody(E), version: "a b" }, { ...mbody(E), version: 4 }, { ...mbody(E), epoch: "5" }, { ...mbody(E), epoch: 1.5 }, { ...mbody(E), epoch: -1 },
    mbody(E, []), mbody(E, "x"), mbody(E, [null]), mbody(E, [[]]), mbody(E, Array.from({ length: 51 }, (_, k) => msg(k + 1))),
    mbody(E, [{ ...msg(), reply: "hello" }]), mbody(E, [{ ...msg(), name: "A" }]), mbody(E, [(({ category, ...r }) => r)(msg())]),
    mbody(E, [msg(1, { id: "abc" })]), mbody(E, [msg(1, { id: "A".repeat(32) })]), mbody(E, [msg(1, { id: 5 })]),
    mbody(E, [msg(1, { at: "now" })]), mbody(E, [msg(1, { at: 1.5 })]), mbody(E, [msg(1, { at: 5 })]),
    mbody(E, [msg(1, { at: Math.floor(Date.now() / 1000) + 2 * 86400 })]),
    mbody(E, [msg(1, { source: "mail" })]), mbody(E, [msg(1, { source: null })]),
    mbody(E, [msg(1, { text: "" })]), mbody(E, [msg(1, { text: "x".repeat(2001) })]), mbody(E, [msg(1, { text: 5 })]), mbody(E, [msg(1, { text: null })]),
    mbody(E, [msg(1, { pick: "a".repeat(41) })]), mbody(E, [msg(1, { shown: "Opus" })]), mbody(E, [msg(1, { used: "my secret text" + "!" })]),
    mbody(E, [msg(1, { effort: "" })]), mbody(E, [msg(1, { category: 5 })]), mbody(E, [msg(1, { pick: undefined })]),
  ];
  for (const body of bad) {
    const env = onEnv();
    const b = JSON.parse(JSON.stringify(body));
    if ("epoch" in b && b.epoch === E) b.epoch = env.changed;
    const r = await sendMsgs(b, env);
    assert.equal(r.status, 400, JSON.stringify(body).slice(0, 140));
    assert.equal(env.DB.messages.size, 0);
  }
  const env = onEnv();
  assert.equal((await sendMsgs(null, env, { raw: "{ nope" })).status, 400);
  assert.equal(validateMessages(mbody(E, [msg(1, { text: "x".repeat(2000) })])).ok, true);
});
test("messages: only a friend: the owner's key gets 403, no or wrong proof and cancelled invites get 401, nothing stored", async () => {
  const env = onEnv();
  assert.equal((await sendMsgs(mbody(env.changed), env, owner)).status, 403);
  assert.equal((await sendMsgs(mbody(env.changed), env, { proof: null })).status, 401);
  assert.equal((await sendMsgs(mbody(env.changed), env, { proof: await sign(activation(1), otherKeys) })).status, 401);
  assert.equal((await sendMsgs(mbody(env.changed), env, { proof: await sign({ ...activation(1), kind: "check" }) })).status, 401);
  const cancelled = onEnv({}, { cancelled: [1] });
  assert.equal((await sendMsgs(mbody(cancelled.changed), cancelled)).status, 401);
  assert.equal(env.DB.messages.size + cancelled.DB.messages.size, 0);
});
test("messages: off when there is no setting, it is off, or the epoch is not the switch's: 403 off, nothing stored", async () => {
  const cases = [
    (e) => { e.INVITES.setting = null; },
    (e) => { e.INVITES.setting = { v: "off", changed: e.changed }; },
    (e) => { e.changed -= 1; },                       // an older switch-on
    (e) => { e.changed += 1; },
    (e) => { e.INVITES.settingFails = true; },         // fail closed
    (e) => { e.INVITES.setting = { v: "maybe", changed: e.changed }; },
    (e) => { e.INVITES.setting = { v: "on", changed: "soon" }; },
  ];
  for (const change of cases) {
    const env = onEnv();
    change(env);
    const r = await sendMsgs(mbody(env.changed), env);
    assert.deepEqual([r.status, await r.json()], [403, { error: "off" }]);
    assert.equal(env.DB.messages.size, 0);
    assert.equal(env.DB.writes, 0);
  }
  const old = onEnv();
  old.INVITES.setting = { v: "on", changed: NOW_MS() - 30 * 86400e3 };           // on for 30 days: still on, no end
  assert.equal((await sendMsgs(mbody(old.INVITES.setting.changed), old)).status, 200);
});
test("messages: 400 new rows an install a day, then 429; replacing rows and other installs still work", async () => {
  const env = onEnv();
  const id = await rowFor(1);
  const t = Math.floor(Date.now() / 1000);
  for (let k = 1; k <= MSG_PER_DAY - 1; k++) env.DB.messages.set(id + "|" + mid(1000 + k), { install_id: id, id: mid(1000 + k), t: t - 10 });
  assert.equal((await sendMsgs(mbody(env.changed, [msg(1)]), env)).status, 200);      // the 400th
  const writes = env.DB.writes;
  const r = await sendMsgs(mbody(env.changed, [msg(2)]), env);
  assert.deepEqual([r.status, env.DB.writes, env.DB.messages.size], [429, writes, MSG_PER_DAY]);
  assert.equal((await sendMsgs(mbody(env.changed, [msg(1, { text: "again" })]), env)).status, 200, "a replace is not new");
  assert.equal((await sendMsgs(mbody(env.changed, [msg(1), msg(3)]), env)).status, 429, "one new one is too many");
  assert.equal((await sendMsgs(mbody(env.changed, [msg(2)]), env, { i: 2 })).status, 200);
  for (const m of env.DB.messages.values()) if (m.install_id === id) m.t -= 90000;       // a day later
  assert.equal((await sendMsgs(mbody(env.changed, [msg(2)]), env)).status, 200);
});
test("messages: body over 256 KB is 413, GET on forget and other methods are refused, other routes are unchanged", async () => {
  const env = onEnv();
  assert.equal((await sendMsgs(mbody(env.changed), env, { raw: " ".repeat(257 * 1024) })).status, 413);
  assert.equal((await sendMsgs(mbody(env.changed, [msg(1, { text: "é".repeat(2000) })]), env)).status, 200);
  const big = Array.from({ length: 50 }, (_, k) => msg(k + 1, { text: "y".repeat(2000) }));
  assert.equal((await sendMsgs(mbody(env.changed, big), env)).status, 200, "50 full items fit well under the limit");
  for (const [path, method] of [["/v1/messages", "PUT"], ["/v1/messages", "DELETE"], ["/v1/messages/forget", "GET"]]) {
    assert.equal((await worker.fetch(new Request("https://x.test" + path, { method }), env, {})).status, 405, method + path);
  }
  assert.equal((await worker.fetch(new Request("https://x.test/v1/messages/other", { method: "POST" }), env, {})).status, 404);
  assert.equal((await worker.fetch(new Request("https://x.test/v1/batch", { method: "POST", body: "{}" }), env, {})).status, 410);
  assert.equal((await worker.fetch(new Request("https://x.test/v1/table"), env, {})).status, 410);
  assert.equal((await worker.fetch(new Request("https://x.test/v1/nothing"), env, {})).status, 404);
  assert.equal((await send(batch(), env)).status, 200, "sync still works");
  assert.equal((await sendSavings(sbody(), env)).status, 200, "savings still works");
  assert.equal(env.DB.messages.size, 50, "and neither touched the messages");
});
test("messages: the messages route never reads the other tables, and the invite database only ever sees SELECTs", async () => {
  const env = onEnv();
  await sendMsgs(mbody(env.changed), env);
  assert.ok(env.INVITES.queries.every((q) => /^SELECT /.test(q)));
  assert.ok(env.INVITES.queries.some((q) => /settings/.test(q)));
});

test("forget: a friend deletes all their own rows at any time, switch on or off; others keep theirs", async () => {
  const env = onEnv();
  await sendMsgs(mbody(env.changed, [msg(1), msg(2), msg(3)]), env);
  await sendMsgs(mbody(env.changed, [msg(1)]), env, { i: 2 });
  env.INVITES.setting = { v: "off", changed: env.changed };
  const r = await post("/v1/messages/forget", {}, env);
  assert.deepEqual([r.status, await r.json()], [200, { deleted: 3 }]);
  assert.deepEqual([...env.DB.messages.values()].map((m) => m.install_id), [await rowFor(2)]);
  assert.deepEqual(await (await post("/v1/messages/forget", {}, env)).json(), { deleted: 0 });
  env.INVITES.settingFails = true;                      // even with the setting unreadable
  assert.equal((await post("/v1/messages/forget", {}, env, { i: 2 })).status, 200);
  assert.equal(env.DB.messages.size, 0);
});
test("forget: friends only, needs a proof, takes nothing else", async () => {
  const env = onEnv();
  await sendMsgs(mbody(env.changed), env);
  assert.equal((await post("/v1/messages/forget", {}, env, owner)).status, 403);
  assert.equal((await post("/v1/messages/forget", {}, env, { proof: null })).status, 401);
  assert.equal((await post("/v1/messages/forget", {}, env, { proof: await sign(activation(1), otherKeys) })).status, 401);
  assert.equal((await post("/v1/messages/forget", { note: "x" }, env)).status, 400);
  assert.equal((await post("/v1/messages/forget", {}, env, { raw: " ".repeat(70 * 1024) })).status, 413);
  assert.equal(env.DB.messages.size, 1);
});

test("read: only the owner's key; a friend's proof, a wrong key and no key cannot read", async () => {
  const env = onEnv();
  await sendMsgs(mbody(env.changed), env);
  assert.equal((await readMsgs(env)).status, 200);
  for (const headers of [{}, { authorization: "Bearer wrong-" + "k".repeat(40) }, { authorization: "Bearer " + OWNER_KEY + "x" }, { authorization: OWNER_KEY }]) {
    assert.equal((await readMsgs(env, headers)).status, 401);
  }
  // a friend's signed token in a header or as a query is no key
  const token = await tokenFor(1);
  assert.equal((await readMsgs(env, { authorization: "Bearer " + btoa(JSON.stringify(token)) })).status, 401);
  assert.equal((await worker.fetch(new Request("https://x.test/v1/messages?proof=" + encodeURIComponent(JSON.stringify(token))), env, {})).status, 401);
  assert.equal((await readMsgs(mkenv({ OWNER_KEY: "short" }), { authorization: "Bearer short" })).status, 401);
  assert.equal((await readMsgs(mkenv({ OWNER_KEY: undefined }), { authorization: "Bearer undefined" })).status, 401);
});
test("messages: 'others' is optional; only 'pick:model' pairs of the three pickers are accepted; stored and read back", async () => {
  const env = onEnv();
  for (const o of ["10p:sonnet", "10p:sonnet,17p:opus", "7p:haiku,17p:opus"]) assert.equal(validateMessages(mbody(5, [msg(1, { others: o })])).ok, true, o);
  assert.equal(validateMessages(mbody(5, [msg(1, { others: null })])).value.messages[0].others, null);
  assert.equal(validateMessages(mbody(5, [msg(1)])).value.messages[0].others, null);
  for (const o of ["", "10p", "10p:gpt", "9p:opus", "10p:sonnet,", "10p:sonnet,17p:opus,7p:haiku", "10p:sonnet 17p:opus", " 10p:sonnet", 5, [], {}]) {
    assert.equal(validateMessages(mbody(5, [msg(1, { others: o })])).ok, false, String(o));
  }
  assert.equal((await sendMsgs(mbody(env.changed, [msg(1, { others: "10p:sonnet,17p:opus" }), msg(2)]), env)).status, 200);
  assert.equal((await sendMsgs(mbody(env.changed, [msg(3, { others: "x" })]), env)).status, 400);
  const rows = (await (await readMsgs(env)).json()).rows;
  assert.equal(rows.find((r) => r.id === mid(1)).others, "10p:sonnet,17p:opus");
  assert.equal(rows.find((r) => r.id === mid(2)).others, null);
});
test("read: the state and the rows, newest first, with who as the first 8 characters of the install id only", async () => {
  const env = onEnv();
  await sendMsgs(mbody(env.changed, [msg(1), msg(2)]), env);
  await sendMsgs(mbody(env.changed, [msg(3)]), env, { i: 2 });
  const id1 = await rowFor(1);
  env.DB.messages.get(id1 + "|" + mid(1)).t -= 500;
  const body = await (await readMsgs(env)).json();
  assert.equal(body.state, "on");
  assert.ok(!("ends" in body), "no end date");
  assert.equal(body.rows.length, 3);
  assert.deepEqual(body.rows.map((r) => r.id).slice(0, 2).sort(), [mid(2), mid(3)].sort());
  assert.equal(body.rows[2].id, mid(1), "oldest last");
  assert.equal(body.rows[2].who, id1.slice(0, 8));
  assert.ok(body.rows.every((r) => r.who.length === 8 && !("install_id" in r)));
  assert.equal(body.rows[2].text, "please fix my parser 1");
  assert.ok(!JSON.stringify(body).includes(id1));
});
test("read: purges first: off, old epoch rows are gone before anything is given", async () => {
  const env = onEnv();
  const id = await rowFor(1);
  const t = Math.floor(Date.now() / 1000);
  const put = (n, tt) => env.DB.messages.set(id + "|" + mid(n), { install_id: id, id: mid(n), t: tt, at: tt, source: "code", text: "t" + n });
  put(1, t - 100); put(2, Math.floor(env.changed / 1000) - 5);
  let body = await (await readMsgs(env)).json();
  assert.deepEqual(body.rows.map((r) => r.id), [mid(1)]);
  env.INVITES.setting = { v: "off", changed: env.changed };
  body = await (await readMsgs(env)).json();
  assert.deepEqual(body, { state: "off", rows: [] });
  assert.equal(env.DB.messages.size, 0);
});
test("read: when the setting cannot be read it says off, gives nothing and deletes nothing", async () => {
  const env = onEnv();
  await sendMsgs(mbody(env.changed, [msg(1)]), env);
  env.INVITES.settingFails = true;
  const body = await (await readMsgs(env)).json();
  assert.deepEqual(body, { state: "off", rows: [] });
  assert.equal(env.DB.messages.size, 1);
});

test("purge: switch off deletes every row, the old epoch rows go and rows are never deleted by age", async () => {
  const env = onEnv();
  const id = await rowFor(1);
  const t = Math.floor(Date.now() / 1000);
  const put = (n, tt) => env.DB.messages.set(id + "|" + mid(n), { install_id: id, id: mid(n), t: tt });
  put(1, t - 100); put(2, Math.floor(env.changed / 1000) - 1);
  await purgeMessages(env);
  assert.deepEqual([...env.DB.messages.values()].map((m) => m.id), [mid(1)], "before the switch-on goes");
  env.INVITES.setting = { v: "on", changed: NOW_MS() - 40 * 86400e3 };       // on for 40 days
  put(3, t - 20 * 86400); put(4, t - 39 * 86400);
  await purgeMessages(env);
  assert.deepEqual([...env.DB.messages.values()].map((m) => m.id).sort(), [mid(1), mid(3), mid(4)].sort(), "old rows after the switch-on stay");
  env.INVITES.setting = { v: "off", changed: NOW_MS() };
  await purgeMessages(env);
  assert.equal(env.DB.messages.size, 0);
  put(5, t);
  env.INVITES.setting = null;
  await purgeMessages(env);
  assert.equal(env.DB.messages.size, 0);
});
test("purge: a setting that cannot be read deletes nothing", async () => {
  const env = onEnv();
  const id = await rowFor(1);
  env.DB.messages.set(id + "|" + mid(1), { install_id: id, id: mid(1), t: 5 });
  env.INVITES.settingFails = true;
  assert.equal(await purgeMessages(env), null);
  const noInvites = { DB: env.DB };
  assert.equal(await purgeMessages(noInvites), null);
  assert.equal(env.DB.messages.size, 1);
  assert.equal(env.DB.writes, 0);
});
test("purge: the 15-minute cron purges messages only; the daily cron does what it did and leaves messages alone", async () => {
  const env = onEnv();
  const id = await rowFor(1);
  env.DB.messages.set(id + "|" + mid(1), { install_id: id, id: mid(1), t: 5 });                  // far too old
  env.DB.batches.set("old", { install_id: UUID(9), day: "2020-01-01", body: JSON.stringify({ t: 1, c: {}, a: 1 }) });
  await worker.scheduled({ cron: "*/15 * * * *" }, env, {});
  assert.equal(env.DB.messages.size, 0);
  assert.equal(env.DB.batches.size, 1, "the 90-day cleaning did not run");
  env.DB.messages.set(id + "|" + mid(1), { install_id: id, id: mid(1), t: 5 });
  await worker.scheduled({ cron: "17 3 * * *" }, env, {});
  assert.equal(env.DB.batches.size, 0);
  assert.equal(env.DB.messages.size, 1, "the daily cron does not touch messages");
  const waited = [];
  await worker.scheduled({ cron: "*/15 * * * *" }, env, { waitUntil: (p) => waited.push(p) });
  await Promise.all(waited);
  assert.equal(env.DB.messages.size, 0);
});

for (const [name, fn] of tests) {
  try { await fn(); passed++; console.log("ok   " + name); }
  catch (e) { console.log("FAIL " + name + "\n     " + e.message); process.exitCode = 1; }
}
console.log(`${passed}/${tests.length} passed`);
