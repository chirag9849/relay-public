import { expect, test } from 'claude-code/testing'
import type { SessionMessage } from 'claude-code'
import { COLD_INSTRUCTIONS, IDLE_MS, checkNote, coldMessage, fromApi, planCold, render } from './cold'
import { SUMMARY_HEADINGS } from './trim'

const NOW = 1795800000000
const NOTE = SUMMARY_HEADINGS.map(h => `## ${h}\n${'detail '.repeat(60)}`).join('\n')

function chat(): SessionMessage[] {
  const m: SessionMessage[] = []
  for (let i = 1; i <= 5; i++) {
    m.push({ role: 'user', text: `prompt ${i}`, toolUses: [] })
    m.push({ role: 'assistant', text: `reply ${i}`, toolUses: [{ tool_use_id: `t${i}`, tool: 'Read', input: { file_path: `f${i}.py` } }] } as any)
    m.push({ role: 'user', text: '', toolUses: [], toolResults: [{ tool_use_id: `t${i}`, text: 'x'.repeat(60000), isError: false }] } as any)
  }
  return m
}

test('plan_needs_a_long_break_a_big_chat_and_something_old', () => {
  expect(planCold(chat(), IDLE_MS, 200000) !== null).toBe(true)
  expect(planCold(chat(), IDLE_MS - 1, 200000)).toBe(null)
  expect(planCold(chat(), IDLE_MS, 90000)).toBe(null)
  expect(planCold(chat(), IDLE_MS, undefined) !== null).toBe(true)
  expect(planCold(chat().slice(0, 6), IDLE_MS, 200000)).toBe(null)
})

test('plan_keeps_the_words_and_the_last_two_exchanges', () => {
  const p = planCold(chat(), IDLE_MS, 200000)!
  for (let i = 1; i <= 5; i++) expect(p.source.includes(`USER: prompt ${i}`)).toBe(true)
  expect(p.tail.includes('prompt 3')).toBe(false)
  expect(p.tail.includes('prompt 4')).toBe(true)
  expect(p.tail.includes('reply 5')).toBe(true)
  expect(p.source.length < 5000).toBe(true)
})

test('one_prompt_and_a_lot_of_work_counts', () => {
  const m = chat().filter((x, i) => i === 0 || !x.text.startsWith('prompt'))
  const p = planCold(m, IDLE_MS, 200000)!
  expect(p.tail.includes('prompt 1')).toBe(true)
  m.push({ role: 'assistant', text: 'w '.repeat(40000), toolUses: [] })
  const q = planCold(m, IDLE_MS, 200000)!
  expect(q.tail.length < 61000).toBe(true)
  expect(q.tail.startsWith('[the start')).toBe(true)
})

test('a_huge_chat_of_words_is_left_alone', () => {
  const m = chat()
  m[1] = { role: 'assistant', text: 'w '.repeat(250000), toolUses: [] }
  expect(planCold(m, IDLE_MS, 250000)).toBe(null)
})

test('render_shows_tools_and_cut_outputs', () => {
  const t = render(chat().slice(0, 3), 300)
  expect(t.includes('[tool Read f1.py]')).toBe(true)
  expect(t.includes('[cut, 1 lines]')).toBe(true)
  expect(render(chat().slice(0, 3), 0).includes('output')).toBe(false)
})

test('note_check_and_instructions', () => {
  expect(checkNote(NOTE)).toBe(true)
  expect(checkNote('short')).toBe(false)
  expect(checkNote(NOTE.replace('## Key facts', '## Facts'))).toBe(false)
  expect(COLD_INSTRUCTIONS.includes('1,500 to 3,000 words')).toBe(true)
  expect(COLD_INSTRUCTIONS.includes('After the compaction')).toBe(false)
  for (const h of SUMMARY_HEADINGS) expect(COLD_INSTRUCTIONS.includes(h)).toBe(true)
  expect(coldMessage(NOTE, 'TAIL', 'sid-1').text.includes('sid-1.jsonl')).toBe(true)
})

test('messages_from_other_sessions_are_kept_and_reminders_are_not', () => {
  const m = fromApi([
    { role: 'user', content: [{ type: 'text', text: '<system-reminder>\nrules\n</system-reminder>' }, { type: 'text', text: 'Another Claude session sent a message: the driver is Asha' }] },
    { role: 'assistant', content: [{ type: 'thinking', thinking: 'x' }, { type: 'text', text: 'noted' }, { type: 'tool_use', id: 't1', name: 'Read', input: { file_path: 'a.py' } }] },
    { role: 'user', content: [{ type: 'tool_result', tool_use_id: 't1', content: [{ type: 'text', text: 'file text' }] }] },
    { role: 'user', content: [{ type: 'text', text: 'Stop hook feedback:\nupdate the log' }] },
  ])
  const t = render(m, 300)
  expect(t.includes('the driver is Asha')).toBe(true)
  expect(t.includes('rules')).toBe(false)
  expect(t.includes('[tool Read a.py]')).toBe(true)
  expect(t.includes('[output: file text]')).toBe(true)
})

// the engine's `as: "api"` form of a chat
function api(m: SessionMessage[]) {
  return m.map(x => ({ role: x.role, content: [
    ...(x.text ? [{ type: 'text', text: x.text }] : []),
    ...(x.toolUses ?? []).map((u: any) => ({ type: 'tool_use', id: u.tool_use_id, name: u.tool, input: u.input })),
    ...(x.toolResults ?? []).map((u: any) => ({ type: 'tool_result', tool_use_id: u.tool_use_id, content: u.text })),
  ] }))
}

type Opts = { idle?: number; answer?: any; off?: boolean; moved?: boolean; paused?: number | null }

function world(engine: any, on: any, o: Opts) {
  const seen = { models: [] as any[], compactions: [] as any[], results: [] as any[], timers: [] as any[], writes: {} as Record<string, string> }
  on('session.id', () => ({ value: 'sess-cold' }))
  on('fs.read', (_: any, e: any) => {
    const path = e.path.split('\\').join('/')
    if (path.endsWith('last_turn/sess-cold.json') && o.idle !== undefined) return { value: JSON.stringify({ ts: NOW - o.idle + (o.moved && seen.models.length ? 1 : 0) }) }
    if (path.endsWith('/pause.json') && o.paused !== undefined) return { value: JSON.stringify({ paused: true, until: o.paused }) }
    if (path.endsWith('compact_flags/sess-cold.json') && o.off) return { value: JSON.stringify({ off: true }) }
    return e.path in seen.writes ? { value: seen.writes[e.path] } : { deny: 'no such file' }
  })
  on('fs.write', (_: any, e: any) => { seen.writes[e.path] = e.text; return { value: undefined } })
  on('clock.now', () => ({ value: NOW }))
  on('ui.status', () => ({ value: undefined }))
  on('session.usage', () => ({ value: { startedAt: 0, context: { tokens: 190000, window: 1000000 }, rateLimits: [] } }))
  on('session.messages', (_: any, e: any) => ({ value: e.as === 'api' ? api(chat()) : chat() }))
  on('model.complete', (_: any, e: any) => { seen.models.push(e); return { value: o.answer ?? { isAnswered: true, text: NOTE, usage: {} } } })
  on('session.compact', (_: any, e: any) => { seen.compactions.push(e); return { messages: [{ role: 'user', text: 'engine', toolUses: [] }] } })
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('clock.every', (_: any, e: any) => { seen.timers.push(e); return seen.timers.length === 1 ? { value: undefined } : new Promise(() => {}) })
  // the engine's /compact: the session.compact event with trigger manual
  on('command.run', async (_: any, e: any) => {
    if (e.command === 'compact') seen.results.push(await engine.session.compact({ trigger: 'manual', messages: chat() }))
    return { text: '' }
  })
  return seen
}

async function start($: any): Promise<void> {
  await $.session.start({ cwd: '/', surface: null, isInteractive: false })
  for (let i = 0; i < 200; i++) await Promise.resolve()
  await new Promise<void>(r => { const c = (globalThis as any).setTimeout; c ? c(r, 50) : r() })
}

const log = (w: any): string => String(Object.entries(w.writes).find(([k]) => k.endsWith('compactions.log'))?.[1] ?? '')

test('after_a_break_the_chat_restarts_from_the_note', async ($, on) => {
  const w = world($, on, { idle: IDLE_MS + 1 })
  await start($)
  expect(w.models.length).toBe(1)
  expect(w.models[0].model).toBe('sonnet')
  expect(log(w).includes('kind=cold ')).toBe(true)
  expect(w.compactions.length).toBe(0)                       // the engine's own summary was never asked for
})

test('a_chat_that_moved_on_while_the_note_was_written_stays', async ($, on) => {
  const w = world($, on, { idle: IDLE_MS + 1, moved: true })
  await start($)
  expect(w.models.length).toBe(1)
  expect(w.results.length).toBe(1)
  expect(w.results[0].skip !== undefined).toBe(true)
  expect(log(w).includes('kind=cold ')).toBe(false)
})

test('no_break_changes_nothing', async ($, on) => {
  const w = world($, on, { idle: 1000 })
  await start($)
  expect(w.models.length).toBe(0)
  expect(log(w).includes('cold')).toBe(false)
})

test('off_for_this_chat', async ($, on) => {
  const w = world($, on, { idle: IDLE_MS + 1, off: true })
  await start($)
  expect(w.models.length).toBe(0)
})

test('paused_changes_nothing', async ($, on) => {
  const w = world($, on, { idle: IDLE_MS + 1, paused: null })
  await start($)
  expect(w.models.length).toBe(0)
  expect(log(w).includes('cold')).toBe(false)
})

test('a_pause_that_is_over_changes_nothing', async ($, on) => {
  const w = world($, on, { idle: IDLE_MS + 1, paused: 1000 })
  await start($)
  expect(w.models.length).toBe(1)
})

test('a_thin_note_leaves_the_chat_alone', async ($, on) => {
  const w = world($, on, { idle: IDLE_MS + 1, answer: { isAnswered: true, text: 'sorry', usage: {} } })
  await start($)
  expect(w.models.length).toBe(1)
  expect(log(w).includes('kind=cold_failed')).toBe(true)
  expect(log(w).includes('kind=cold ')).toBe(false)
})

test('no_answer_leaves_the_chat_alone', async ($, on) => {
  const w = world($, on, { idle: IDLE_MS + 1, answer: { isAnswered: false, reason: 'aborted', usage: {} } })
  await start($)
  expect(log(w).includes('kind=cold ')).toBe(false)
})
