// Relay shared learning: Cloudflare Worker + D1. Data comes only from real Relay PCs (28 Nov 2026).
//   POST /v1/sync   stores the caller's snapshot of anonymous rating counts (one row per install, replaced when it
//                   changes) and answers with the combined counts of the OTHER installs
//   POST /v1/savings  stores a friend PC's daily saving totals (numbers only: requests and US$ at list prices, per
//                   day), one row per install and date, replaced on a repeat so nothing counts twice. Friends only: the
//                   owner's key gets 403 (the owner's own figures never come through here)
//   POST /v1/messages  friends' messages (4.12): the text of what a friend sent Claude, plus Relay's pick, ONLY while the
//                   owner's "friends' messages" switch is on (it stays on until he turns it off) and only from a friend PC
//                   that showed its person the information window. Friends only (the owner's key gets 403); see "friends' messages" below
//   POST /v1/friend_stats  a friend PC's daily use counts (4 Dec 2026, rule 117, friend pack 5.2): per day the messages
//                   routed, how many had Relay's pick on screen, how many of those followed it, and the picks by model.
//                   Whole numbers only, one row per install and date, replaced on a repeat. Friends only (the owner's key: 403)
//   GET  /v1/friend_stats  the owner reads them per invite, named by his own label for it (OWNER_KEY only)
//   POST /v1/messages/forget  deletes every message of the caller's install, at any time, switch on or off
//   GET  /v1/messages  the owner reads them (OWNER_KEY only)
//   GET  /v1/pickers  the owner reads each friend PC's newest picker counts (whole numbers already sent with /v1/sync,
//                   rule 236, 13 Dec 2026), for the one-time picker test eval/picker_final.py (OWNER_KEY only)
//   /v1/batch, /v1/table   switched off (410): they took data and gave the table to anyone
// Who may call /v1/sync: either
//   - a friend's PC, with "proof": {payload, sig} in the body, the invite service's signed activation token. The
//     signature is checked with the PUBLIC key in the vars ACTIVATION_N and ACTIVATION_E (RSASSA-PKCS1-v1_5, SHA-256),
//     kind "activation", v 1; then the invite database (binding INVITES, SELECT only) must hold that invite, activated
//     on the same pc and not cancelled, so cancelling an invite also stops its sharing;
//   - the owner's PC, with "Authorization: Bearer <OWNER_KEY>" (a Worker secret, compared in constant time).
// Fail closed: without a valid proof nothing is stored and no table is returned. The install id the client sends is
// ignored: the stored one is a SHA-256 of the invite id (or "owner") shaped as a UUID, so one invite is one install.
// Prompt text is accepted on ONE route only, POST /v1/messages, and only while the owner's switch is on (a setting in the
// invite database, read with a SELECT) and the friend's PC sent the switch's own epoch. Every other route takes no text: every
// field is checked against a fixed list and unknown fields are rejected.

export const MAX_BODY = 64 * 1024;
export const MAX_ROWS = 300;
export const MAX_N = 200;
export const MIN_INSTALLS = 2;        // a cell is given out only when this many different installs contributed to it
export const PER_PC_CAP = 8;          // one install counts at most this many ratings in a cell
export const MEDIAN_FROM = 3;         // from this many installs the middle good share counts: one cannot swing it
export const MAX_INSTALLS = 60;       // beyond this many installs a new id is refused (about 20 PCs, plus reinstalls)
export const MIN_WRITE_SECONDS = 600; // an install's snapshot is rewritten at most this often
export const KEEP_DAYS = 90;          // older batches are deleted by the cron
export const MAX_SAVINGS_DAYS = 40;   // days in one /v1/savings post
export const MAX_SAVINGS_AGE = 45;    // a day older than this (UTC days ago) is refused
export const MIN_OWNER_KEY = 32;      // a shorter OWNER_KEY secret is treated as not set
export const MAX_STATS_DAYS = 40;     // days in one /v1/friend_stats post
export const MAX_STATS_N = 20000;     // messages a day

const EFFORTS = ["low", "medium", "high", "xhigh", "max"];
const SIZES = ["<20", "20-100", "100-400", "400+"];
const SURFACES = ["code", "chat"];
const TOP_FIELDS = ["install_id", "version", "day", "rows"];
const ROW_FIELDS = ["category", "size", "has_attachment", "surface", "model", "effort", "good", "ok", "bad", "n"];
export const MSG_MAX_BODY = 256 * 1024;
export const MSG_MAX_ITEMS = 50;
export const MSG_MAX_TEXT = 2000;
export const MSG_PER_DAY = 400;        // new rows an install may add a day
export const MSG_READ_ROWS = 5000;     // the owner's read gives the newest this many
const MESSAGES_CRON = "*/15 * * * *";
const MSG_TOP = ["version", "epoch", "messages"];
// How each picker (7p, 10p, 17p) did on that PC: whole numbers only (relay/picker_stats.py). Optional in /v1/sync.
const PICKERS = ["7p", "10p", "17p"];
const PICKER_FIELDS = ["n", "asked", "failed", "haiku", "sonnet", "opus", "weaker", "same", "stronger", "right",
  "wrong", "paise"];
const MAX_PICKER_N = 1_000_000;
// What the two pickers that were off would have chosen, per picker that was on ("7p>10p"): whole numbers only. Optional in /v1/sync.
const SHADOW_FIELDS = ["n", "failed", "weaker", "same", "stronger", "right_weaker", "right_same", "right_stronger",
  "wrong_weaker", "wrong_same", "wrong_stronger"];
// What the other pickers would have chosen for a message, e.g. "10p:sonnet,17p:opus". Optional per message.
const OTHERS_RE = /^(7p|10p|17p):(haiku|sonnet|opus)(,(7p|10p|17p):(haiku|sonnet|opus))?$/;
const MSG_FIELDS = ["id", "at", "source", "text", "pick", "shown", "used", "effort", "category"];
const MSG_SOURCES = ["code", "web", "desktop"];
const MSG_LABEL_RE = /^[a-z0-9_ .-]{1,40}$/;
const MSG_ID_RE = /^[0-9a-f]{32}$/;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const CAT_RE = /^[a-z_]{1,40}$/;
const MODEL_RE = /^[a-z0-9._-]{1,32}$/;
const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
const INVITE_RE = /^[0-9a-f]{32}$/;
const PC_RE = /^[0-9a-f]{64}$/;
const RSA = { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" };

const SQL = {
  putBatch: "INSERT OR REPLACE INTO batches (install_id, day, body) VALUES (?, ?, ?)",
  recent: "SELECT install_id, day, body FROM batches WHERE day >= ?",
  drop: "DELETE FROM batches WHERE install_id = ?",
  prune: "DELETE FROM batches WHERE day < ?",
  putSavings: "INSERT OR REPLACE INTO savings (install_id, date, requests, base_usd, actual_usd, relay_usd, chat_usd, "
    + "helpers_usd, window_usd, effort_usd, t) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
  savingsIds: "SELECT DISTINCT install_id FROM savings",
  msgRecent: "SELECT COUNT(*) AS n FROM messages WHERE install_id = ? AND t >= ?",
  msgPut: "INSERT INTO messages (install_id, id, t, at, source, text, pick, shown, used, effort, category, picker, others) "
    + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(install_id, id) DO UPDATE SET at = excluded.at, "
    + "source = excluded.source, text = excluded.text, pick = excluded.pick, shown = excluded.shown, "
    + "used = excluded.used, effort = excluded.effort, category = excluded.category, picker = excluded.picker, others = excluded.others",
  statsPut: "INSERT OR REPLACE INTO friend_stats (install_id, date, version, messages, shown, followed, followed_of, "
    + "haiku, sonnet, opus, fable, t) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
  statsIds: "SELECT DISTINCT install_id FROM friend_stats",
  statsRead: "SELECT install_id, date, version, messages, shown, followed, followed_of, haiku, sonnet, opus, fable, t "
    + "FROM friend_stats",
  savingsRead: "SELECT install_id, date, requests, base_usd, actual_usd, t FROM savings",
  msgForget: "DELETE FROM messages WHERE install_id = ?",
  msgPurgeAll: "DELETE FROM messages",
  msgPurgeOld: "DELETE FROM messages WHERE t * 1000 < ?",
  msgRead: "SELECT install_id, id, t, at, source, text, pick, shown, used, effort, category, picker, others FROM messages "
    + "ORDER BY t DESC, id LIMIT " + MSG_READ_ROWS,
};
// The only statement run on the invite database (binding INVITES): never a write.
const INVITE_SQL = "SELECT pc, cancelled_at FROM pins WHERE invite_id = ?";
const SETTING_SQL = "SELECT v, changed FROM settings WHERE k = 'messages'";
// The owner's read of the per-friend counts: his label for each activated invite. Only a SELECT.
const LABELS_SQL = "SELECT invite_id, label, activated_at, cancelled_at FROM pins WHERE invite_id IS NOT NULL AND pc IS NOT NULL";

function json(obj, status = 200, extra = {}) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json", ...extra },
  });
}

const isInt = (v) => typeof v === "number" && Number.isInteger(v);

// Returns {ok: true, value: {install_id, version, day, rows}} or {ok: false, error}.
export function validateBatch(body, todayUtc) {
  if (body === null || typeof body !== "object" || Array.isArray(body)) return bad("body must be an object");
  let pickers = null;
  if ("pickers" in body) {
    ({ pickers, ...body } = body);
    if (pickers === null || typeof pickers !== "object" || Array.isArray(pickers)) return bad("pickers");
    for (const [k, p] of Object.entries(pickers)) {
      if (!PICKERS.includes(k) || p === null || typeof p !== "object" || Array.isArray(p)) return bad("pickers");
      delete p.disliked;      // copies from before 28 Dec 2026 still send it: taken, not kept
      if (Object.keys(p).length !== PICKER_FIELDS.length) return bad("pickers");
      for (const f of PICKER_FIELDS) if (!isInt(p[f]) || p[f] < 0 || p[f] > MAX_PICKER_N) return bad("pickers");
    }
  }
  let shadow = null;
  if ("shadow" in body) {
    ({ shadow, ...body } = body);
    if (shadow === null || typeof shadow !== "object" || Array.isArray(shadow)) return bad("shadow");
    for (const [k, p] of Object.entries(shadow)) {
      const [on, other, ...rest] = k.split(">");
      if (rest.length || (on !== "later" && !PICKERS.includes(on)) || !PICKERS.includes(other) || on === other) return bad("shadow");
      if (p === null || typeof p !== "object" || Array.isArray(p)) return bad("shadow");
      if (Object.keys(p).length !== SHADOW_FIELDS.length) return bad("shadow");
      for (const f of SHADOW_FIELDS) if (!isInt(p[f]) || p[f] < 0 || p[f] > MAX_PICKER_N) return bad("shadow");
    }
  }
  for (const k of Object.keys(body)) if (!TOP_FIELDS.includes(k)) return bad("unknown field: " + k);
  for (const k of TOP_FIELDS) if (!(k in body)) return bad("missing field: " + k);
  if (typeof body.install_id !== "string" || !UUID_RE.test(body.install_id)) return bad("install_id");
  if (typeof body.version !== "string" || !/^[0-9A-Za-z._-]{1,16}$/.test(body.version)) return bad("version");
  if (typeof body.day !== "string" || !DAY_RE.test(body.day)) return bad("day");
  if (todayUtc) {
    const diff = Math.abs(Date.parse(body.day + "T00:00:00Z") - Date.parse(todayUtc + "T00:00:00Z")) / 86400000;
    if (!(diff <= 1)) return bad("day out of range");
  }
  if (!Array.isArray(body.rows)) return bad("rows");
  if (body.rows.length > MAX_ROWS) return bad("too many rows");
  const rows = [];
  for (const r of body.rows) {
    if (r === null || typeof r !== "object" || Array.isArray(r)) return bad("row must be an object");
    for (const k of Object.keys(r)) if (!ROW_FIELDS.includes(k)) return bad("unknown row field: " + k);
    for (const k of ROW_FIELDS) if (!(k in r)) return bad("missing row field: " + k);
    if (typeof r.category !== "string" || !CAT_RE.test(r.category) || r.category === "private") return bad("category");
    if (!SIZES.includes(r.size)) return bad("size");
    if (typeof r.has_attachment !== "boolean") return bad("has_attachment");
    if (!SURFACES.includes(r.surface)) return bad("surface");
    if (typeof r.model !== "string" || !MODEL_RE.test(r.model)) return bad("model");
    if (!EFFORTS.includes(r.effort)) return bad("effort");
    for (const k of ["good", "ok", "bad", "n"]) if (!isInt(r[k]) || r[k] < 0) return bad(k);
    if (r.n < 1 || r.n > MAX_N) return bad("n out of range");
    if (r.good + r.ok + r.bad !== r.n) return bad("counts do not add up");
    rows.push(ROW_FIELDS.reduce((o, k) => ((o[k] = r[k]), o), {}));
  }
  const value = { install_id: body.install_id, version: body.version, day: body.day, rows };
  if (pickers && Object.keys(pickers).length) value.pickers = pickers;
  if (shadow && Object.keys(shadow).length) value.shadow = shadow;
  return { ok: true, value };
}

function bad(error) {
  return { ok: false, error };
}

const SAVINGS_TOP = ["version", "days"];
const SAVINGS_DAY = ["date", "requests", "base_usd", "actual_usd", "relay_usd", "chat_usd", "helpers_usd", "window_usd",
  "effort_usd"];
const isNum = (v) => typeof v === "number" && Number.isFinite(v);

// Returns {ok: true, value: {version, days}} or {ok: false, error}. Whitelisted names, finite numbers inside fixed bounds;
// the four parts must add up to base - actual. One bad day refuses the whole post.
export function validateSavings(body, todayUtc) {
  if (body === null || typeof body !== "object" || Array.isArray(body)) return bad("body must be an object");
  for (const k of Object.keys(body)) if (!SAVINGS_TOP.includes(k)) return bad("unknown field: " + k);
  for (const k of SAVINGS_TOP) if (!(k in body)) return bad("missing field: " + k);
  if (typeof body.version !== "string" || !/^[0-9A-Za-z._-]{1,16}$/.test(body.version)) return bad("version");
  if (!Array.isArray(body.days) || body.days.length < 1 || body.days.length > MAX_SAVINGS_DAYS) return bad("days");
  const today = Date.parse((todayUtc || new Date().toISOString().slice(0, 10)) + "T00:00:00Z");
  const seen = new Set();
  const days = [];
  for (const d of body.days) {
    if (d === null || typeof d !== "object" || Array.isArray(d)) return bad("day must be an object");
    for (const k of Object.keys(d)) if (!SAVINGS_DAY.includes(k)) return bad("unknown day field: " + k);
    for (const k of SAVINGS_DAY) if (!(k in d)) return bad("missing day field: " + k);
    if (typeof d.date !== "string" || !DAY_RE.test(d.date)) return bad("date");
    const at = Date.parse(d.date + "T00:00:00Z");
    if (!Number.isFinite(at) || new Date(at).toISOString().slice(0, 10) !== d.date) return bad("date");
    const ago = (today - at) / 86400000;
    if (ago > MAX_SAVINGS_AGE || ago < -1) return bad("date out of range");
    if (seen.has(d.date)) return bad("date twice");
    seen.add(d.date);
    if (!isInt(d.requests) || d.requests < 0 || d.requests > 20000) return bad("requests");
    for (const k of SAVINGS_DAY.slice(2)) if (!isNum(d[k])) return bad(k);
    if (d.base_usd < 0 || d.base_usd > 2000) return bad("base_usd");
    if (d.actual_usd < 0 || d.actual_usd > 2000) return bad("actual_usd");
    if (d.relay_usd < 0 || d.relay_usd > 50) return bad("relay_usd");
    const parts = d.chat_usd + d.helpers_usd + d.window_usd + d.effort_usd;
    for (const k of SAVINGS_DAY.slice(5)) if (Math.abs(d[k]) > 2000) return bad(k);
    if (!(Math.abs(parts - (d.base_usd - d.actual_usd)) <= Math.max(0.05, 0.01 * d.base_usd))) return bad("parts do not add up");
    days.push(SAVINGS_DAY.reduce((o, k) => ((o[k] = d[k]), o), {}));
  }
  return { ok: true, value: { version: body.version, days } };
}

const STATS_TOP = ["version", "days"];
const STATS_DAY = ["date", "messages", "shown", "followed", "followed_of", "haiku", "sonnet", "opus", "fable"];

// Returns {ok: true, value: {version, days}} or {ok: false, error}. Whitelisted names, whole numbers that must fit
// together: shown and the picks by model at most the messages, followed at most followed_of at most shown. No text.
export function validateFriendStats(body, todayUtc) {
  if (body === null || typeof body !== "object" || Array.isArray(body)) return bad("body must be an object");
  for (const k of Object.keys(body)) if (!STATS_TOP.includes(k)) return bad("unknown field: " + k);
  for (const k of STATS_TOP) if (!(k in body)) return bad("missing field: " + k);
  if (typeof body.version !== "string" || !/^[0-9A-Za-z._-]{1,32}$/.test(body.version)) return bad("version");
  if (!Array.isArray(body.days) || body.days.length < 1 || body.days.length > MAX_STATS_DAYS) return bad("days");
  const today = Date.parse((todayUtc || new Date().toISOString().slice(0, 10)) + "T00:00:00Z");
  const seen = new Set();
  const days = [];
  for (const d of body.days) {
    if (d === null || typeof d !== "object" || Array.isArray(d)) return bad("day must be an object");
    for (const k of Object.keys(d)) if (!STATS_DAY.includes(k)) return bad("unknown day field: " + k);
    for (const k of STATS_DAY) if (!(k in d)) return bad("missing day field: " + k);
    if (typeof d.date !== "string" || !DAY_RE.test(d.date)) return bad("date");
    const at = Date.parse(d.date + "T00:00:00Z");
    if (!Number.isFinite(at) || new Date(at).toISOString().slice(0, 10) !== d.date) return bad("date");
    const ago = (today - at) / 86400000;
    if (ago > MAX_SAVINGS_AGE || ago < -1) return bad("date out of range");
    if (seen.has(d.date)) return bad("date twice");
    seen.add(d.date);
    for (const k of STATS_DAY.slice(1)) if (!isInt(d[k]) || d[k] < 0 || d[k] > MAX_STATS_N) return bad(k);
    if (d.shown > d.messages || d.followed_of > d.shown || d.followed > d.followed_of) return bad("counts do not fit");
    if (d.haiku + d.sonnet + d.opus + d.fable > d.messages) return bad("picks do not fit");
    days.push(STATS_DAY.reduce((o, k) => ((o[k] = d[k]), o), {}));
  }
  return { ok: true, value: { version: body.version, days } };
}

const MSG_STRINGS = ["pick", "shown", "used", "effort", "category"];

// Returns {ok: true, value: {epoch, messages}} or {ok: false, error}. Whitelisted names; ids repeated in one post are kept once
// (the last); text 1 to 2000 characters; the model words only a short label. No other text can ride along.
export function validateMessages(body, nowSeconds = Math.floor(Date.now() / 1000)) {
  if (body === null || typeof body !== "object" || Array.isArray(body)) return bad("body must be an object");
  for (const k of Object.keys(body)) if (!MSG_TOP.includes(k)) return bad("unknown field: " + k);
  for (const k of MSG_TOP) if (!(k in body)) return bad("missing field: " + k);
  if (typeof body.version !== "string" || !/^[0-9A-Za-z._-]{1,16}$/.test(body.version)) return bad("version");
  if (!isInt(body.epoch) || body.epoch < 0) return bad("epoch");
  if (!Array.isArray(body.messages) || body.messages.length < 1 || body.messages.length > MSG_MAX_ITEMS) return bad("messages");
  const byId = new Map();
  for (const m of body.messages) {
    if (m === null || typeof m !== "object" || Array.isArray(m)) return bad("message must be an object");
    for (const k of Object.keys(m)) if (k !== "picker" && k !== "others" && !MSG_FIELDS.includes(k)) return bad("unknown message field: " + k);
    for (const k of MSG_FIELDS) if (!(k in m)) return bad("missing message field: " + k);
    if (typeof m.id !== "string" || !MSG_ID_RE.test(m.id)) return bad("id");
    if (!isInt(m.at) || m.at < 1_000_000_000 || m.at > nowSeconds + 86400) return bad("at");
    if (!MSG_SOURCES.includes(m.source)) return bad("source");
    if (typeof m.text !== "string" || m.text.length < 1 || m.text.length > MSG_MAX_TEXT) return bad("text");
    for (const k of MSG_STRINGS) if (m[k] !== null && (typeof m[k] !== "string" || !MSG_LABEL_RE.test(m[k]))) return bad(k);
    const picker = m.picker ?? null;          // optional: versions before 4.15 do not send it
    if (picker !== null && !PICKERS.includes(picker)) return bad("picker");
    const others = m.others ?? null;          // optional: what the other pickers would have chosen
    if (others !== null && (typeof others !== "string" || !OTHERS_RE.test(others))) return bad("others");
    byId.set(m.id, { ...MSG_FIELDS.reduce((o, k) => ((o[k] = m[k]), o), {}), picker, others });
  }
  return { ok: true, value: { epoch: body.epoch, messages: [...byId.values()] } };
}

// ---- who may call

const hex = (bytes) => [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");

async function sha256(text) {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));
}

// The stored install id: a SHA-256 of who the caller is, shaped as a UUID. "who" is "owner" or "invite:<invite id>".
export async function installIdFor(who) {
  const h = hex(await sha256("relay-learning-install:" + who));
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20, 32)}`;
}

// Constant time: both sides are hashed to the same length first, then every byte is compared.
async function sameSecret(given, secret) {
  const a = await sha256(given);
  const b = await sha256(secret);
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}

let keyCache = null;   // the imported public key, kept for as long as the var does not change

async function publicKey(env) {
  const n = env.ACTIVATION_N;
  if (typeof n !== "string" || !/^[0-9a-fA-F]{512,}$/.test(n) || String(env.ACTIVATION_E) !== "65537") return null;
  if (keyCache && keyCache.n === n) return keyCache.key;
  const padded = n.length % 2 ? "0" + n : n;
  const bytes = Uint8Array.from(padded.match(/../g).map((h) => parseInt(h, 16)));
  const b64url = btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const key = await crypto.subtle.importKey("jwk", { kty: "RSA", n: b64url, e: "AQAB", alg: "RS256", ext: true },
    RSA, false, ["verify"]);
  keyCache = { n, key };
  return key;
}

// {invite, pc} when proof is a token the invite service signed (kind activation, v 1); otherwise null.
export async function checkProof(proof, env) {
  if (proof === null || typeof proof !== "object" || typeof proof.payload !== "string" || typeof proof.sig !== "string"
    || proof.payload.length > 2048 || proof.sig.length > 2048) return null;
  try {
    const key = await publicKey(env);
    if (!key) return null;
    const sig = Uint8Array.from(atob(proof.sig), (c) => c.charCodeAt(0));
    if (!(await crypto.subtle.verify(RSA.name, key, sig, new TextEncoder().encode(proof.payload)))) return null;
    const body = JSON.parse(proof.payload);
    if (body === null || typeof body !== "object" || body.kind !== "activation" || body.v !== 1
      || typeof body.invite !== "string" || !INVITE_RE.test(body.invite)
      || typeof body.pc !== "string" || !PC_RE.test(body.pc)) return null;
    return { invite: body.invite, pc: body.pc };
  } catch {
    return null;
  }
}

// The invite must exist, be activated on that same pc and not be cancelled. Only ever a SELECT.
async function inviteStands(env, token) {
  if (!env.INVITES) return false;
  const row = await env.INVITES.prepare(INVITE_SQL).bind(token.invite).first();
  return !!row && row.pc === token.pc && (row.cancelled_at === null || row.cancelled_at === undefined);
}

// "owner" or "invite:<id>" for an allowed caller, otherwise null.
async function whoIs(request, env, proof) {
  const given = /^Bearer (.+)$/.exec(request.headers.get("authorization") || "");
  const secret = typeof env.OWNER_KEY === "string" ? env.OWNER_KEY.trim() : "";   // a piped secret may end in a newline
  if (given && secret.length >= MIN_OWNER_KEY && (await sameSecret(given[1], secret))) return "owner";
  const token = await checkProof(proof, env);
  if (token && (await inviteStands(env, token))) return "invite:" + token.invite;
  return null;
}

// ---- aggregation

// Validated rows as {"category|model|effort": [good, n]}, keys sorted. A rating counts as good = good + 0.5 * ok.
export function cellsOf(rows) {
  const sum = {};
  for (const r of rows) {
    const c = (sum[r.category + "|" + r.model + "|" + r.effort] ||= [0, 0]);
    c[0] += r.good + 0.5 * r.ok;
    c[1] += r.n;
  }
  return Object.fromEntries(Object.keys(sum).sort().map((k) => [k, sum[k]]));
}

// A stored row: a snapshot {t, c: cells, a: 1}, or the row array an older client's batch left. Only a snapshot with
// a:1 came from a caller that was checked (since 28 Nov); everything else is left out of every table.
function stored(row) {
  const body = JSON.parse(row.body);
  const legacy = Array.isArray(body);
  return { install_id: row.install_id, day: row.day, legacy, verified: !legacy && body.a === 1, t: body.t,
    cells: legacy ? cellsOf(body) : body.c, pickers: legacy ? undefined : body.p, shadow: legacy ? undefined : body.s };
}

function median(values) {
  const v = [...values].sort((a, b) => a - b);
  const mid = v.length >> 1;
  return v.length % 2 ? v[mid] : (v[mid - 1] + v[mid]) / 2;
}

// batches: [{install_id, cells}]. Returns {key: {good, n, installs}}; the key is "category|model|effort", or
// "category|model" without byEffort. A cell needs MIN_INSTALLS installs in all. Its numbers come from every one of
// them but `exclude` (the caller, who must not count itself again); "installs" is how many the numbers come from.
export function aggregate(batches, { byEffort = true, exclude = null } = {}) {
  const cells = new Map();   // key -> Map(install -> [good, n])
  for (const b of batches) {
    for (const [full, [good, n]] of Object.entries(b.cells)) {
      const key = byEffort ? full : full.slice(0, full.lastIndexOf("|"));
      if (!cells.has(key)) cells.set(key, new Map());
      const m = cells.get(key);
      const cur = m.get(b.install_id) || [0, 0];
      m.set(b.install_id, [cur[0] + good, cur[1] + n]);
    }
  }
  const out = {};
  for (const [key, m] of [...cells.entries()].sort()) {
    if (m.size < MIN_INSTALLS) continue;
    const per = [...m].filter(([id, v]) => id !== exclude && v[1] > 0)
      .map(([, v]) => ({ rate: v[0] / v[1], n: Math.min(v[1], PER_PC_CAP) }));
    if (!per.length) continue;
    const n = per.reduce((a, p) => a + p.n, 0);
    const rate = per.length >= MEDIAN_FROM ? median(per.map((p) => p.rate))
      : per.reduce((a, p) => a + p.n * p.rate, 0) / n;
    out[key] = { good: Math.round(rate * n * 100) / 100, n, installs: per.length };
  }
  return out;
}

const todayUtc = (now = new Date()) => now.toISOString().slice(0, 10);
const daysAgo = (n, now = new Date()) => new Date(now.getTime() - n * 86400000).toISOString().slice(0, 10);

// The caller and the checked body of a POST: {value, who} (value.install_id is the derived one), or {error: Response}.
async function readBatch(request, env, validate = validateBatch, max = MAX_BODY) {
  const declared = Number(request.headers.get("content-length") || 0);
  if (declared > max) return { error: json({ error: "too large" }, 413) };
  const text = await request.text();
  if (text.length > max) return { error: json({ error: "too large" }, 413) };
  let body;
  try {
    body = JSON.parse(text);
  } catch {
    return { error: json({ error: "bad json" }, 400) };
  }
  let proof = null;
  if (body !== null && typeof body === "object" && !Array.isArray(body) && "proof" in body) {
    ({ proof, ...body } = body);
  }
  const who = await whoIs(request, env, proof);
  if (!who) return { error: json({ error: "not allowed" }, 401) };      // before anything is read or stored
  const v = validate(body, todayUtc());
  if (!v.ok) return { error: json({ error: v.error }, 400) };
  return { value: { ...v.value, install_id: await installIdFor(who) }, who };
}

async function recentRows(env, now = new Date()) {
  const { results } = await env.DB.prepare(SQL.recent).bind(daysAgo(KEEP_DAYS, now)).all();
  return results || [];
}

// A new install id is refused once the service is full, so the table cannot grow without end.
function full(rows, id) {
  const ids = new Set(rows.map((r) => r.install_id));
  return !ids.has(id) && ids.size >= MAX_INSTALLS;
}

async function handleSync(request, env) {
  const { value, error } = await readBatch(request, env);
  if (error) return error;
  const id = value.install_id;
  const rows = (await recentRows(env)).map(stored).filter((r) => r.verified);
  if ((value.rows.length || value.pickers || value.shadow) && full(rows, id)) return json({ error: "full" }, 429);
  const mine = rows.filter((r) => r.install_id === id);
  const cells = cellsOf(value.rows);
  if (!value.rows.length && !value.pickers && !value.shadow) {
    if (mine.length) await env.DB.prepare(SQL.drop).bind(id).run();
  } else {
    // one row per install, rewritten only when the counts or the day changed, and not within MIN_WRITE_SECONDS
    const now = Math.floor(Date.now() / 1000);
    const old = mine.length === 1 ? mine[0] : null;
    const keep = old && (now - old.t < MIN_WRITE_SECONDS
      || (old.day === value.day && JSON.stringify(old.cells) === JSON.stringify(cells)
        && JSON.stringify(old.pickers) === JSON.stringify(value.pickers)
        && JSON.stringify(old.shadow) === JSON.stringify(value.shadow)));
    if (!keep) {
      await env.DB.batch([
        env.DB.prepare(SQL.drop).bind(id),
        env.DB.prepare(SQL.putBatch).bind(id, value.day, JSON.stringify({ t: now, c: cells, a: 1, p: value.pickers, s: value.shadow })),
      ]);
    }
  }
  const batches = rows.filter((r) => r.install_id !== id);
  if (value.rows.length) batches.push({ install_id: id, cells });
  return json({ table: aggregate(batches, { byEffort: false, exclude: id }) }, 200, { "cache-control": "no-store" });
}

// A friend's daily saving totals. Rows are replaced by (install, date), so a retry never counts twice. The 60 install cap
// holds here too. No prune: they are sums, one small row a day.
async function handleSavings(request, env) {
  const { value, who, error } = await readBatch(request, env, validateSavings);
  if (error) return error;
  if (who === "owner") return json({ error: "friends only" }, 403);
  const id = value.install_id;
  const { results } = await env.DB.prepare(SQL.savingsIds).all();
  const ids = new Set((results || []).map((r) => r.install_id));
  if (!ids.has(id) && ids.size >= MAX_INSTALLS) return json({ error: "full" }, 429);
  const now = Math.floor(Date.now() / 1000);
  await env.DB.batch(value.days.map((d) => env.DB.prepare(SQL.putSavings).bind(id, d.date, d.requests, d.base_usd,
    d.actual_usd, d.relay_usd, d.chat_usd, d.helpers_usd, d.window_usd, d.effort_usd, now)));
  return json({ ok: true, days: value.days.length }, 200, { "cache-control": "no-store" });
}

// ---- per-friend counts (4 Dec 2026, rule 117)

// A friend's daily use counts, replaced by (install, date) so a retry never counts twice. The 60 install cap holds.
async function handleFriendStats(request, env) {
  const { value, who, error } = await readBatch(request, env, validateFriendStats);
  if (error) return error;
  if (who === "owner") return json({ error: "friends only" }, 403);
  const id = value.install_id;
  const { results } = await env.DB.prepare(SQL.statsIds).all();
  const ids = new Set((results || []).map((r) => r.install_id));
  if (!ids.has(id) && ids.size >= MAX_INSTALLS) return json({ error: "full" }, 429);
  const now = Math.floor(Date.now() / 1000);
  await env.DB.batch(value.days.map((d) => env.DB.prepare(SQL.statsPut).bind(id, d.date, value.version, d.messages,
    d.shown, d.followed, d.followed_of, d.haiku, d.sonnet, d.opus, d.fable, now)));
  return json({ ok: true, days: value.days.length }, 200, { "cache-control": "no-store" });
}

// The owner only: one entry per activated invite (named by his label) and per install that sent counts but whose invite
// is not found. Sums over every stored day; the newest day's version; last seen = the newest write of either table.
export async function friendTable(env) {
  const [stats, savings] = await Promise.all([env.DB.prepare(SQL.statsRead).all(), env.DB.prepare(SQL.savingsRead).all()]);
  const byId = new Map();
  const entry = (id) => byId.get(id) ?? (byId.set(id, { who: id.slice(0, 8), label: null, invite: null, activated: null,
    cancelled: false, version: null, last_seen: null, active_days: 0, messages: 0, shown: 0, followed: 0, followed_of: 0,
    followed_share: null, picks: { haiku: 0, sonnet: 0, opus: 0, fable: 0 }, first_day: null, last_day: null,
    savings: { days: 0, requests: 0, base_usd: 0, actual_usd: 0, saved_usd: 0 } }), byId.get(id));
  if (env.INVITES) {
    const { results } = await env.INVITES.prepare(LABELS_SQL).all();
    for (const r of results || []) {
      if (typeof r.invite_id !== "string" || !INVITE_RE.test(r.invite_id)) continue;
      const e = entry(await installIdFor("invite:" + r.invite_id));
      e.label = typeof r.label === "string" && r.label ? r.label : null;
      e.invite = r.invite_id.slice(0, 8);
      e.activated = Number.isFinite(Number(r.activated_at)) && r.activated_at !== null ? Number(r.activated_at) : null;
      e.cancelled = r.cancelled_at !== null && r.cancelled_at !== undefined;
    }
  }
  const newest = new Map();
  for (const r of stats.results || []) {
    const e = entry(r.install_id);
    if (r.messages > 0) e.active_days++;
    for (const k of ["messages", "shown", "followed", "followed_of"]) e[k] += r[k];
    for (const k of ["haiku", "sonnet", "opus", "fable"]) e.picks[k] += r[k];
    if (!e.first_day || r.date < e.first_day) e.first_day = r.date;
    if (!e.last_day || r.date >= e.last_day) { e.last_day = r.date; e.version = r.version; }
    newest.set(r.install_id, Math.max(newest.get(r.install_id) ?? 0, r.t));
  }
  for (const r of savings.results || []) {
    const e = entry(r.install_id);
    e.savings.days++;
    e.savings.requests += r.requests;
    e.savings.base_usd += r.base_usd;
    e.savings.actual_usd += r.actual_usd;
    newest.set(r.install_id, Math.max(newest.get(r.install_id) ?? 0, r.t));
  }
  const round = (x) => Math.round(x * 100) / 100;
  for (const [id, e] of byId) {
    e.last_seen = newest.has(id) ? newest.get(id) : null;
    e.followed_share = e.followed_of ? round(e.followed / e.followed_of) : null;
    e.savings.base_usd = round(e.savings.base_usd);
    e.savings.actual_usd = round(e.savings.actual_usd);
    e.savings.saved_usd = round(e.savings.base_usd - e.savings.actual_usd);
  }
  return [...byId.values()].sort((a, b) => (b.last_seen ?? 0) - (a.last_seen ?? 0) || (a.who < b.who ? -1 : 1));
}

async function handleReadFriendStats(request, env) {
  if ((await whoIs(request, env, null)) !== "owner") return json({ error: "not allowed" }, 401);
  return json({ friends: await friendTable(env) }, 200, { "cache-control": "no-store" });
}

// ---- /v1/pickers: each friend install's newest checked snapshot, its picker counts and shadow pairs only (rule 236).
// The owner's own install is left out (his PC reads its own numbers). Whole numbers that /v1/sync already validated.
async function handleReadPickers(request, env) {
  if ((await whoIs(request, env, null)) !== "owner") return json({ error: "not allowed" }, 401);
  const own = await installIdFor("owner");
  const newest = new Map();
  for (const r of (await recentRows(env)).map(stored)) {
    if (!r.verified || r.install_id === own || (!r.pickers && !r.shadow)) continue;
    const old = newest.get(r.install_id);
    if (!old || (r.t ?? 0) > (old.t ?? 0)) newest.set(r.install_id, r);
  }
  const installs = [...newest.values()].map((r) => ({ who: String(r.install_id).slice(0, 8), day: r.day,
    pickers: r.pickers || {}, shadow: r.shadow || {} })).sort((a, b) => (a.who < b.who ? -1 : 1));
  return json({ installs }, 200, { "cache-control": "no-store" });
}

// ---- friends' messages

// {state: "on"|"off", changed: ms} from the invite service's setting. "on" stays on until the owner turns it off.
// No row, or any other value, is off. Throws when it cannot be read: every caller then treats it as off and deletes nothing.
export async function messagesSetting(env, nowMs = Date.now()) {
  if (!env.INVITES) throw new Error("no invite database");
  const row = await env.INVITES.prepare(SETTING_SQL).first();
  const changed = Number(row?.changed);
  const on = row?.v === "on" && Number.isFinite(changed);
  return { state: on ? "on" : "off", changed: on ? changed : 0 };
}

// Switch off: every row goes. On: rows stored before the switch-on (rows are never deleted by age). A setting that cannot
// be read deletes nothing. Returns the setting, or null when it could not be read.
export async function purgeMessages(env, nowMs = Date.now()) {
  let setting;
  try {
    setting = await messagesSetting(env, nowMs);
  } catch {
    return null;
  }
  if (setting.state === "off") await env.DB.prepare(SQL.msgPurgeAll).run();
  else await env.DB.prepare(SQL.msgPurgeOld).bind(setting.changed).run();
  return setting;
}

async function handleMessages(request, env) {
  const { value, who, error } = await readBatch(request, env, (b) => validateMessages(b), MSG_MAX_BODY);
  if (error) return error;
  if (who === "owner") return json({ error: "friends only" }, 403);
  let setting = { state: "off" };
  try {
    setting = await messagesSetting(env);
  } catch { /* fail closed: off */ }
  if (setting.state !== "on" || value.epoch !== setting.changed) return json({ error: "off" }, 403);
  const id = value.install_id;
  const now = Math.floor(Date.now() / 1000);
  const ids = value.messages.map((m) => m.id);
  const known = await env.DB.prepare("SELECT id FROM messages WHERE install_id = ? AND id IN (" + ids.map(() => "?").join(",") + ")")
    .bind(id, ...ids).all();
  const have = new Set((known.results || []).map((r) => r.id));
  const fresh = ids.filter((x) => !have.has(x)).length;
  const recent = (await env.DB.prepare(SQL.msgRecent).bind(id, now - 86400).first())?.n ?? 0;
  if (recent + fresh > MSG_PER_DAY) return json({ error: "too many today" }, 429);
  await env.DB.batch(value.messages.map((m) => env.DB.prepare(SQL.msgPut).bind(id, m.id, now, m.at, m.source, m.text,
    m.pick, m.shown, m.used, m.effort, m.category, m.picker, m.others)));
  return json({ stored: value.messages.length }, 200, { "cache-control": "no-store" });
}

async function handleForget(request, env) {
  const { value, who, error } = await readBatch(request, env, (b) => (b !== null && typeof b === "object" && !Array.isArray(b)
    && !Object.keys(b).length ? { ok: true, value: {} } : bad("only a proof")));
  if (error) return error;
  if (who === "owner") return json({ error: "friends only" }, 403);
  const r = await env.DB.prepare(SQL.msgForget).bind(value.install_id).run();
  return json({ deleted: r?.meta?.changes ?? 0 }, 200, { "cache-control": "no-store" });
}

// The owner only. Purges first, so what is read is what may still be kept. When the setting cannot be read it says off.
async function handleReadMessages(request, env) {
  if ((await whoIs(request, env, null)) !== "owner") return json({ error: "not allowed" }, 401);
  const setting = await purgeMessages(env);
  if (!setting || setting.state !== "on") return json({ state: "off", rows: [] }, 200, { "cache-control": "no-store" });
  const { results } = await env.DB.prepare(SQL.msgRead).all();
  const rows = (results || []).map((r) => ({ who: String(r.install_id).slice(0, 8), id: r.id, stored: r.t, at: r.at,
    source: r.source, text: r.text, pick: r.pick, shown: r.shown, used: r.used, effort: r.effort, category: r.category,
    picker: r.picker, others: r.others }));
  return json({ state: "on", rows }, 200, { "cache-control": "no-store" });
}

// The daily cron only removes snapshots older than KEEP_DAYS; no table is published any more.
export async function recompute(env, now = new Date()) {
  await env.DB.prepare(SQL.prune).bind(daysAgo(KEEP_DAYS, now)).run();
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    try {
      if (url.pathname === "/v1/sync") {
        if (request.method !== "POST") return json({ error: "POST only" }, 405);
        return await handleSync(request, env);
      }
      if (url.pathname === "/v1/savings") {
        if (request.method !== "POST") return json({ error: "POST only" }, 405);
        return await handleSavings(request, env);
      }
      if (url.pathname === "/v1/friend_stats") {
        if (request.method === "GET") return await handleReadFriendStats(request, env);
        if (request.method !== "POST") return json({ error: "POST or GET only" }, 405);
        return await handleFriendStats(request, env);
      }
      if (url.pathname === "/v1/messages") {
        if (request.method === "GET") return await handleReadMessages(request, env);
        if (request.method !== "POST") return json({ error: "POST or GET only" }, 405);
        return await handleMessages(request, env);
      }
      if (url.pathname === "/v1/pickers") {
        if (request.method !== "GET") return json({ error: "GET only" }, 405);
        return await handleReadPickers(request, env);
      }
      if (url.pathname === "/v1/messages/forget") {
        if (request.method !== "POST") return json({ error: "POST only" }, 405);
        return await handleForget(request, env);
      }
      if (url.pathname === "/v1/batch" || url.pathname === "/v1/table") {
        return json({ error: "switched off" }, 410);
      }
      return json({ error: "not found" }, 404);
    } catch {
      return json({ error: "server error" }, 500);
    }
  },
  async scheduled(event, env, ctx) {
    // the 15-minute cron only purges messages; the daily one does what it always did
    const p = event && event.cron === MESSAGES_CRON ? purgeMessages(env) : recompute(env);
    if (ctx && ctx.waitUntil) ctx.waitUntil(p); else await p;
  },
};
