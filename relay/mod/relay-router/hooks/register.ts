import type { EngineInterface, Register, SessionMessage, TurnStepChunk, TurnStepResult } from 'claude-code'
import {
  KEEP_PROMPTS, buildInstructions, checkSummary, parseCommand, planCompaction, shouldCompactAtPromptStart,
  statusText, trimMessages,
} from './trim'
import { cacheEvent, cacheGate, cacheNote, cacheQuestion, hasNoPlan, readCacheAnswer } from './cache'
import type { CacheInfo, CacheTarget } from './cache'
import { COLD_INSTRUCTIONS, IDLE_MS, checkNote, coldMessage, fromApi, planCold } from './cold'

// Trim-first compaction (spec section A, trim.ts has the rules and the numbers): between prompts, when the context
// is big and old tool data (outputs, written file contents, screenshots) is a lot of it, the conversation is
// rewritten without that data and with every word kept, no model call. Compactions the engine starts itself
// (threshold, /compact) get a short structured summary instruction instead. Typed "relay compact off|on|now".

// Relay's UserPromptSubmit hook (relay/hooks/route_hook.py) classifies each message he types with plain
// Python (no model call, no tokens) and writes its plan for the turn to DIR under the session id: for Haiku,
// Sonnet and Opus how sure Relay is that the model does it well, the effort it would use, the turn's cost and
// whether it can answer lean, plus its pick. This mod applies the plan before any model request is made:
//  1. Default mode (rules 45 and 47): when Relay's pick differs from his model, it asks him in the app's
//     own question dialog (no tokens) with all three models, each with its confidence, effort and cost, the
//     pick first. His choice sets the turn's model and effort. "Relay picks for the rest of this chat" stops
//     the question for that chat.
//  2. Automatic modes ("mode decider"): it switches down without asking, only when that saves.
//  3. Lean answers (rule 46): a simple, self-contained message is answered with one $.model.complete
//     call with only his message and his style rules, about 1,000 tokens instead of Claude Code's 100,000. If
//     the model says it needs tools, files, the web or the chat so far, the turn runs normally on that model.
//  4. In the testing period it asks him once per chat and model how the answer was. His choices go to EVENTS
//     for the hook to record, so Relay learns from them.
// Subagents and turns with no typed text are never touched; a plan older than two minutes is ignored.
const DATA = 'C:/path/to/relay/data'
const DIR = `${DATA}/turn_model`
const EVENTS = `${DATA}/mod_events`
const STYLE = 'C:/path/to/relay/context/style.md'
const MAX_AGE_S = 120
const MODELS = ['haiku', 'sonnet', 'opus']
const RANK: Record<string, number> = { haiku: 1, sonnet: 2, opus: 3, fable: 4 }
const NAMES: Record<string, string> = { haiku: 'Haiku', sonnet: 'Sonnet', opus: 'Opus', fable: 'Fable' }
// The ids the API reports for a lean answer's usage (27 Nov 2026 models).
const IDS: Record<string, string> = { haiku: 'claude-haiku-5-5', sonnet: 'claude-sonnet-5-5' }
const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max']
const NEEDS_FULL = 'RELAY_NEEDS_FULL'
const RELAY_PICKS = 'Relay picks for the rest of this chat'
const LEAN_SYSTEM = `You are Claude, answering the user inside Claude Code through the Relay router's lean path.
You have no tools, no files, no web access and no earlier messages: only the message below.
If a good answer needs any of those (reading or changing the user's files or PC, current facts, prices or news,
or something said earlier in the chat), reply with exactly ${NEEDS_FULL} and nothing else.
Otherwise answer fully and directly, leading with the answer. Use Markdown where it helps.
Never use em dashes or en dashes. Never invent facts; use [placeholders] for details you do not know.`

type Option = { conf?: number; checks?: number; effort?: string; cost?: number | null; lean?: boolean }
type Choice = {
  model: string | null
  task?: number
  ts: number
  ask?: boolean
  allow_up?: boolean
  why?: string
  costs?: Record<string, number>
  options?: Record<string, Option>
  shadow?: boolean
  lean?: boolean
  cache?: CacheInfo  // rule 108: what a switch costs once when this chat's model is warm (turn_cost.switch_cache)
}
type Turn = { sid: string; choice: Choice; text: string }
type Plan = { model: string | null; effort?: string; lean: boolean }
type Effort = 'low' | 'medium' | 'high' | 'xhigh' | 'max'

function rank(fam: string): number {
  return RANK[fam] ?? 3
}

function family(model: string): string {
  const m = model.toLowerCase()
  for (const name of Object.keys(RANK)) if (m.includes(name)) return name
  return 'opus'
}

function pct(x: number | undefined): string {
  return x === undefined ? '?' : `${Math.round(x * 100)}%`
}

// The word he sees: the app calls xhigh "Extra". The id sent to the model stays xhigh.
function effortWord(effort: string | undefined): string {
  return effort === 'xhigh' ? 'extra' : effort ?? 'default'
}

function money(x: number | null | undefined): string {
  if (x === undefined || x === null) return 'cost unknown'
  return x < 0.01 ? `about $${x.toFixed(4)}` : `about $${x.toFixed(2)}`
}

let style: string | undefined  // his style rules, read once

async function record($: EngineInterface, ev: Record<string, unknown>): Promise<void> {
  try {
    const name = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}.json`
    await $.fs.write(`${EVENTS}/${name}`, JSON.stringify({ ...ev, ts: Date.now() / 1000 }))
  } catch {
    // the hook folder may be missing; losing one event is fine
  }
}

// Automatic modes and short follow-ups: no question; only down from his model unless allow_up, and only
// when the hook's prices say the switch saves. Rule 108: on a chat whose model is warm, a switch that
// wins its re-read back within a few messages goes ahead; one that does not asks him to stay or switch.
async function autoPlan($: EngineInterface, c: Choice, cur: string): Promise<Plan | null> {
  const want = c.model === 'top' ? (rank(cur) >= 3 ? cur : 'opus') : family(String(c.model))
  const opt = c.options?.[want] ?? {}
  if (want === cur) return null
  const up = rank(want) > rank(cur)
  if (up && !c.allow_up) return null
  const lean = !!c.lean && !up && rank(want) <= 2
  const costs = c.costs ?? {}
  const cw = lean ? costs[`lean_${want}`] : costs[want]
  const cc = costs[cur]
  const gate = cacheGate(c.cache, cur, want, lean)
  if (!up && gate.kind !== 'note' && cw !== undefined && cc !== undefined && cw > 0.75 * cc) return null // no real saving
  const plan = { model: want, effort: opt.effort, lean }
  if (gate.kind === 'ask') return (await cacheAsk($, c, cur, want, gate.e, 'auto')) ? plan : null
  return plan
}

// Rule 108: the one-line stay or switch question; staying is first and is what a dismissal means.
async function cacheAsk($: EngineInterface, c: Choice, cur: string, want: string, e: CacheTarget,
                        where: string): Promise<boolean> {
  const { q, options } = cacheQuestion(cur, want, e, c.cache?.tokens)
  let ans = ''
  try {
    ans = await $.ui.ask(q, { options, header: 'Relay' })
  } catch {
    ans = '' // dismissed, or nobody to ask: stay
  }
  const choice = readCacheAnswer(ans)
  await record($, cacheEvent(choice, cur, want, e, c.task, where))
  return choice === 'switch'
}

async function askPlan($: EngineInterface, c: Choice, cur: string, t: Turn,
                       relayPicks: Set<string>): Promise<Plan | null> {
  const opts = c.options ?? {}
  const rec = family(String(c.model))
  if (rec === cur) return null // Relay agrees with his model: no question
  const recPlan: Plan = { model: rec, effort: opts[rec]?.effort, lean: !!opts[rec]?.lean }
  // Rule 108: a switch that would not win back the chat's re-read asks only stay or switch.
  const gate = cacheGate(c.cache, cur, rec, recPlan.lean)
  if (gate.kind === 'ask') {
    return (await cacheAsk($, c, cur, rec, gate.e, relayPicks.has(t.sid) ? 'relay_picks' : 'ask')) ? recPlan : null
  }
  if (relayPicks.has(t.sid)) return recPlan
  const order = [rec, ...MODELS.filter(m => m !== rec)]
  const label = (m: string): string => {
    const o = opts[m] ?? {}
    return `${NAMES[m]}, ${o.effort ?? 'default'} effort, ${pct(o.conf)} sure, ${money(o.cost)}${m === rec ? ' (Recommended)' : ''}`
  }
  const labels = order.map(label)
  const last = MODELS.includes(cur) ? RELAY_PICKS : `Keep ${NAMES[cur] ?? cur}`
  const checks = MODELS.map(m => opts[m]?.checks ?? 0).reduce((a, b) => Math.max(a, b), 0)
  const basis = checks > 0 ? ` (from ${checks} past checks of this kind of task and your ratings)` : ''
  const q = `Relay: ${c.why ?? 'this task'}. How sure Relay is that each model does this well: ` +
    MODELS.map(m => `${NAMES[m]} ${pct(opts[m]?.conf)}`).join(', ') + `${basis}.` +
    `${gate.kind === 'note' ? cacheNote(rec, gate.e) : ''} Which model should answer?`
  let ans = ''
  try {
    ans = await $.ui.ask(q, { options: [...labels, last], header: 'Relay' })
  } catch {
    ans = '' // dismissed, or nobody to ask (a -p run): keep his model
  }
  let picked: string | null = null
  if (ans === RELAY_PICKS) {
    relayPicks.add(t.sid)
    picked = rec
  } else if (ans && !ans.startsWith('Keep ')) {
    picked = MODELS.find(m => ans.toLowerCase().startsWith(m)) ??
      MODELS.find(m => ans.toLowerCase().includes(m)) ?? null
  }
  await record($, { event: picked ? 'choice' : 'dismissed', picked, recommended: rec, current: cur,
    task: c.task, answer: ans.slice(0, 200) })
  // Picking a bigger model than Relay's pick is a "No" to the pick for this kind of task.
  if (picked && rank(picked) > rank(rec) && rank(rec) <= 2) {
    await record($, { event: 'declined', task: c.task, model: rec })
  }
  if (!picked) return null
  let effort = opts[picked]?.effort
  // typed under "Other", e.g. "sonnet, xhigh effort": longest level names first, so xhigh is not read as high
  const said = ['xhigh', 'max', 'high', 'medium', 'low'].find(x => ans.toLowerCase().includes(`${x} effort`))
  if (said && !ans.startsWith(NAMES[picked] ?? '')) effort = said
  return { model: picked === cur ? null : picked, effort, lean: !!opts[picked]?.lean && picked !== cur }
}

async function leanAnswer($: EngineInterface, want: string, text: string, effort: string | undefined) {
  if (style === undefined) {
    try {
      style = String(await $.fs.read(STYLE))
    } catch {
      style = ''
    }
  }
  const system = style ? `${LEAN_SYSTEM}

The user's writing rules:
${style}` : LEAN_SYSTEM
  const req = { model: want, prompt: text, system, maxTokens: 8000, timeoutMs: 180000 }
  const r = await $.model.complete(EFFORTS.includes(String(effort)) ? { ...req, effort: effort as Effort } : req)
  if (!r.isAnswered || !r.text.trim() || r.text.includes(NEEDS_FULL)) return undefined
  return r
}

const FLAGS = `${DATA}/compact_flags`            // <session id>.json: {"off": bool, "now": bool}; the hook may set it too
const COMPACT_LOG = `${DATA}/compactions.log`
const LOG_KEEP_CHARS = 200000
const LAST_TURN = `${DATA}/last_turn`            // <session id>.json: {"ts": ms}, when this chat last made a request
const NOTE_TIMEOUT_MS = 180000
const COLD_CHECK_MS = 300000
type CompactMode = 'trim' | 'now' | 'summary' | 'cold'
type Flags = { off?: boolean; now?: boolean }

// Relay is paused (pause.py): the mod then changes nothing at all.
async function paused($: EngineInterface): Promise<boolean> {
  try {
    const p = JSON.parse(String(await $.fs.read(`${DATA}/pause.json`))) as { paused?: boolean; until?: number | null }
    return p.paused === true && !(typeof p.until === 'number' && Date.now() / 1000 >= p.until)
  } catch {
    return false
  }
}

async function sessionKey($: EngineInterface): Promise<string> {
  return (await $.session.id()).replace(/[^A-Za-z0-9_.-]/g, '_').slice(0, 120)
}

async function readFlags($: EngineInterface, sid: string): Promise<Flags> {
  try {
    return JSON.parse(String(await $.fs.read(`${FLAGS}/${sid}.json`))) as Flags
  } catch {
    return {}
  }
}

async function writeFlags($: EngineInterface, sid: string, f: Flags): Promise<void> {
  try {
    await $.fs.write(`${FLAGS}/${sid}.json`, JSON.stringify(f))
  } catch {
    // losing a flag is fine
  }
}

// One line per compaction. $.fs has no append, so read, add, write (the log stays under LOG_KEEP_CHARS).
async function logCompaction($: EngineInterface, fields: Record<string, string | number>): Promise<void> {
  try {
    const when = new Date(await $.clock.now()).toISOString()
    const line = `${when} ${Object.entries(fields).map(([k, v]) => `${k}=${v}`).join(' ')}\n`
    let old = ''
    try {
      old = String(await $.fs.read(COMPACT_LOG))
    } catch {
      old = ''
    }
    const all = old + line
    await $.fs.write(COMPACT_LOG, all.length > LOG_KEEP_CHARS ? all.slice(all.length - LOG_KEEP_CHARS) : all)
  } catch {
    // the log is a convenience
  }
}

async function contextTokens($: EngineInterface): Promise<number | undefined> {
  try {
    return (await $.session.usage()).context.tokens
  } catch {
    return undefined
  }
}

// Asks the engine to compact now (accepted only between turns). The session.compact hook below reads `pending`
// to know this one is Relay's own, between prompts, and may trim.
async function compactBetweenPrompts($: EngineInterface, sid: string, pending: Map<string, CompactMode>,
                                     mode: CompactMode): Promise<void> {
  pending.set(sid, mode)
  try {
    const r = await $.session.compact({})
    if (r.skip) await logCompaction($, { sid: sid.slice(0, 8), kind: 'skipped', why: JSON.stringify(r.skip) })
  } finally {
    pending.delete(sid)
  }
}

// When this chat last made a request, for the long-break check (cold.ts).
async function markTurn($: EngineInterface): Promise<void> {
  try {
    await $.fs.write(`${LAST_TURN}/${await sessionKey($)}.json`, JSON.stringify({ ts: await $.clock.now() }))
  } catch {
    // no mark: the chat is never taken for cold
  }
}

async function lastTurn($: EngineInterface, sid: string): Promise<number | undefined> {
  try {
    const ts = Number((JSON.parse(String(await $.fs.read(`${LAST_TURN}/${sid}.json`))) as { ts?: number }).ts)
    return ts > 0 ? ts : undefined
  } catch {
    return undefined
  }
}

// The handover message the chat restarts from, or undefined to leave the chat as it is.
async function coldNote($: EngineInterface, sid: string, idle: number): Promise<SessionMessage | undefined> {
  const messages = fromApi(await $.session.messages({ as: 'api' }))
  const ctx = await contextTokens($)
  const plan = planCold(messages, idle, ctx)
  if (!plan) {
    await logCompaction($, { sid: sid.slice(0, 8), kind: 'cold_left', context: ctx ?? 'unknown', messages: messages.length })
    return undefined
  }
  $.ui.status('Relay: long break, writing a handover note (about a minute)')
  const r = await $.model.complete({ model: 'sonnet', effort: 'medium', maxTokens: 16000, timeoutMs: NOTE_TIMEOUT_MS,
    system: COLD_INSTRUCTIONS, prompt: `The chat so far:\n\n${plan.source}\n\nNow write the handover note.` })
  $.ui.status(undefined)
  const good = r.isAnswered && checkNote(r.text)
  await logCompaction($, { sid: sid.slice(0, 8), kind: good ? 'cold_note' : 'cold_failed', source: plan.source.length,
    idle_min: Math.round(idle / 60000), chars: r.isAnswered ? r.text.length : 0 })
  return r.isAnswered && good ? coldMessage(r.text, plan.tail, sid) : undefined
}

type Cold = { notes: Map<string, SessionMessage>; prompts: number; noteAt?: number; tried?: number }

// A long break (cold.ts): checked every few minutes while the chat's process is open, so the chat is already small
// when the next message comes. A chat whose process closed during the break is left as it is. A prompt that arrives
// while the note is being written wins: the chat then stays as it is.
async function coldRestart($: EngineInterface, c: Cold, pending: Map<string, CompactMode>): Promise<void> {
  try {
    if (await paused($)) return
    const sid = await sessionKey($)
    const at = await lastTurn($, sid)
    if (at === undefined || at === c.tried || (await $.clock.now()) - at < IDLE_MS || (await readFlags($, sid)).off) return
    c.tried = at
    const seen = c.prompts
    const note = await coldNote($, sid, (await $.clock.now()) - at)
    if (!note || c.prompts !== seen) return
    c.notes.set(sid, note)
    c.noteAt = seen
    pending.set(sid, 'cold')
    try {
      // /compact as a command: the desktop app refuses $.session.compact. The session.compact hook answers the note.
      await $.command.run({ command: 'compact' })
    } finally {
      pending.delete(sid)
      c.notes.delete(sid)
    }
  } catch (err) {                                 // the chat stays as it is
    await logCompaction($, { kind: 'cold_error', why: String(err).slice(0, 200) })
  }
}

export const register: Register = on => {
  const cold: Cold = { notes: new Map(), prompts: 0 }  // handover messages by sid, prompts seen, the break handled
  let lastMark = 0                                 // when this chat's last request was last noted
  const pending = new Map<string, CompactMode>()  // sid -> Relay is compacting between prompts, in this mode
  let trimNote: string | undefined                 // status line text to show once the next turn starts
  const turns = new Map<string, Turn>()           // turnId -> the hook's plan
  const used = new Map<string, number>()          // sid -> when the plan its last decided turn used was written
  const decided = new Map<string, Plan | null>()  // turnId -> what this turn runs on (null: as he set it)
  const relayPicks = new Set<string>()             // sessions where he said "Relay picks for the rest"

  on('session.start', async ($, e, next) => {
    const r = await next(e)
    $.clock.every(COLD_CHECK_MS, () => { void coldRestart($, cold, pending) })
    return r
  }).catch(($, e, next) => next(e))

  // Start of a prompt (the earliest point $.session.compact is accepted: no turn is running yet).
  on('prompt.submit', async ($, e, next) => {
    if (!e.command) cold.prompts++
    if (e.turnId !== undefined || e.isMeta || e.command || await paused($)) return next(e)
    try {
      const sid = await sessionKey($)
      const cmd = parseCommand(e.text)
      const flags = await readFlags($, sid)
      if (cmd === 'off' || cmd === 'on') {
        await writeFlags($, sid, { ...flags, off: cmd === 'off' })
        const msg = cmd === 'off' ? 'Relay: trimming off for this chat' : 'Relay: trimming on for this chat'
        $.ui.status(msg)
        return { drop: msg }
      }
      if (cmd === 'now' || flags.now) {
        if (flags.now) await writeFlags($, sid, { ...flags, now: false })
        if (flags.off && cmd !== 'now') return next(e)
        await compactBetweenPrompts($, sid, pending, 'now')
        if (cmd === 'now') return { drop: trimNote ?? 'Relay: compacted' }
      } else if (!flags.off) {
        const ctx = await contextTokens($)
        if (ctx !== undefined) {
          const messages = await $.session.messages()
          const d = shouldCompactAtPromptStart(ctx, messages)
          if (d.compact) await compactBetweenPrompts($, sid, pending, d.why === 'trim' ? 'trim' : 'summary')
        }
      }
    } catch {
      // never block his prompt over a compaction problem
    }
    return next(e)
  }).catch(($, e, next) => next(e))

  on('session.compact', async ($, e, next) => {
    if (e.agentId !== undefined || await paused($)) return next(e)
    let sid = ''
    let flags: Flags = {}
    try {
      sid = await sessionKey($)
      flags = await readFlags($, sid)
    } catch {
      // no session id: act as if on
    }
    if (flags.off) return next(e)
    // Summaries computed ahead of time would be unused: Relay trims between prompts instead.
    if (e.trigger === 'precompute') return { skip: 'Relay trims between prompts instead of summarising ahead' }
    const mode = pending.get(sid)
    const note = cold.notes.get(sid)
    if (mode === 'cold' && note && e.trigger !== 'auto') {
      if (cold.prompts !== cold.noteAt || await lastTurn($, sid) !== cold.tried) return { skip: 'Relay: a message came first, the chat stays as it is' }
      const before = await contextTokens($)
      trimNote = 'Relay: restarted from a handover note after the break'
      await logCompaction($, { sid: sid.slice(0, 8), kind: 'cold', before: before ?? 'unknown',
        note_tokens: Math.round(note.text.length / 4) })
      return { messages: [note] }
    }
    if (e.trigger === 'plugin' && (mode === 'trim' || mode === 'now')) {
      const keep = KEEP_PROMPTS
      const plan = planCompaction(e.messages, keep)
      const result = trimMessages(e.messages, keep)
      if ((mode === 'trim' && plan.kind === 'trim') || (mode === 'now' && result.freedTokens > 0)) {
        const ctx = await contextTokens($)
        const before = ctx ?? result.wordTokens + result.freedTokens
        const after = Math.max(0, before - result.freedTokens)
        trimNote = statusText(before, after)
        $.ui.status(trimNote)
        await logCompaction($, { sid: sid.slice(0, 8), trigger: e.trigger, kind: 'trim', before, after,
          freed: result.freedTokens, words: result.wordTokens, messages: result.messages.length })
        return { messages: result.messages, tokensBefore: before, tokensAfter: after }
      }
    }
    // everything else: the engine's summary with our short structured instructions
    const before = await contextTokens($)
    const r = await next({ ...e, instructions: buildInstructions(e.instructions) })
    if (r.messages) {
      const text = r.messages.map((m: SessionMessage) => m.text).sort((a: string, b: string) => b.length - a.length)[0] ?? ''
      const q = checkSummary(text)
      await logCompaction($, { sid: sid.slice(0, 8), trigger: e.trigger, kind: 'summary', before: before ?? 'unknown',
        after: r.tokensAfter ?? 'unknown', summary_words: q.words, headings: q.ok ? 'ok' : `missing ${q.missing.length}` })
    }
    return r
  }).catch(($, e, next) => next(e))

  on('turn.start', async ($, e, next) => {
    if (e.agentId !== undefined || !e.text || await paused($)) return next(e)
    try {
      const sid = (await $.session.id()).replace(/[^A-Za-z0-9_.-]/g, '_').slice(0, 120)
      const choice = JSON.parse(String(await $.fs.read(`${DIR}/${sid}.json`))) as Choice
      const fresh = !hasNoPlan(e.text) && used.get(sid) !== Number(choice.ts)   // a plan decides one turn, its own
      if (fresh && Date.now() / 1000 - Number(choice.ts) < MAX_AGE_S && choice.model) {
        used.set(sid, Number(choice.ts))
        turns.set(e.turnId, { sid, choice, text: e.text })
      }
    } catch {
      // no plan for this session: his own model, as always
    }
    $.ui.status(trimNote)
    trimNote = undefined
    return next(e)
  }).catch(($, e, next) => next(e))

  on('turn.step', async function* ($, e, next) {
    if (e.agentId !== undefined) return yield* next(e)
    if (Date.now() - lastMark > 60000) {
      lastMark = Date.now()
      await markTurn($)
    }
    const t = turns.get(e.turnId)
    if (t && !decided.has(e.turnId)) {
      let plan: Plan | null = null
      try {
        const cur = family(e.model)
        plan = t.choice.ask ? await askPlan($, t.choice, cur, t, relayPicks) : await autoPlan($, t.choice, cur)
      } catch {
        plan = null
      }
      decided.set(e.turnId, plan)
      if (plan?.model && plan.lean && rank(plan.model) <= 2) {
        $.ui.status(`Relay: ${NAMES[plan.model]}, lean answer`)
        let r: Awaited<ReturnType<typeof leanAnswer>>
        try {
          r = await leanAnswer($, plan.model, t.text, plan.effort)
        } catch {
          r = undefined
        }
        if (r) {
          const usage = { ...r.usage, model: IDS[plan.model] ?? plan.model }
          const chunks: TurnStepChunk[] = [
            { kind: 'text', index: 0, text: r.text },
            { kind: 'stop', stopReason: 'end_turn', usage },
          ]
          for (const c of chunks) yield c
          const result: TurnStepResult = {
            turnId: e.turnId, index: e.index, answer: r.text, toolUses: [], stopReason: 'end_turn', usage,
          }
          return result
        }
      }
      if (plan?.model) $.ui.status(`Relay: ${NAMES[plan.model]}, ${effortWord(plan.effort)} effort`)
    }
    const plan = decided.get(e.turnId)
    if (plan && (plan.model || plan.effort)) {
      const effort = EFFORTS.includes(String(plan.effort)) ? (plan.effort as Effort) : e.effort
      return yield* next({ ...e, model: plan.model ?? e.model, effort })
    }
    return yield* next(e)
  })

  on('turn.complete', async ($, e, next) => {
    const result = await next(e)
    if (e.agentId !== undefined) return result
    await markTurn($)
    const t = turns.get(e.turnId)
    turns.delete(e.turnId)
    decided.delete(e.turnId)
    // Rule 109 (28 Nov 2026): no rating question. Relay's judge checks answers itself; he only says when he
    // did not like one, by sending "bad" (route_hook records it for the last task, weight 2). No answer = fine.
    if (t && t.choice.task) {
      try { $.ui.status(`Relay: didn't like this answer? Send "bad"`) } catch { /* the hint is optional */ }
    }
    return result
  })
}
