import { expect, test } from 'claude-code/testing'
import type { SessionMessage } from 'claude-code'
import { COMPACT_INSTRUCTIONS } from './trim'

const big = (n: number, ch = 'x'): string => ch.repeat(n)

function convo(): SessionMessage[] {
  const m: SessionMessage[] = []
  const p = (t: string): void => { m.push({ role: 'user', text: t, toolUses: [], handle: `h-${t}` }) }
  const pair = (id: string, tool: string, input: Record<string, unknown>, out: string): void => {
    m.push({ role: 'assistant', text: `using ${tool}`, toolUses: [{ tool_use_id: id, tool, input, text: out }], handle: `a-${id}` })
    m.push({ role: 'user', text: '', toolUses: [], toolResults: [{ tool_use_id: id, text: out, isError: false }], handle: `r-${id}` })
  }
  p('p1')
  pair('a', 'Read', { file_path: 'a.py' }, big(500000, 'a\n'))
  pair('b', 'Write', { file_path: 'b.py', content: big(9000) }, 'ok')
  p('p2')
  pair('c', 'Read', { file_path: 'c.py' }, big(1000, 'c\n'))
  p('p3')
  pair('d', 'Read', { file_path: 'd.py' }, big(2000, 'd\n'))
  return m
}

type Writes = Record<string, string>

// Stands in for the engine beneath the plugin: files, session id, usage, clock, status line.
function world(on: any, opts: { ctx: number; messages: SessionMessage[]; files?: Writes }): { writes: Writes; status: string[]; compactions: any[] } {
  const writes: Writes = { ...(opts.files ?? {}) }
  const status: string[] = []
  const compactions: any[] = []
  // Every stand-in for a call on $ answers with a result object: { value } (or { deny } to refuse).
  on('session.id', () => ({ value: 'sess-1234567890' }))
  on('fs.read', (_: any, e: any) => {
    if (e.path in writes) return { value: writes[e.path] }
    return { deny: 'no such file' }
  })
  on('fs.write', (_: any, e: any) => { writes[e.path] = e.text; return { value: undefined } })
  on('clock.now', () => ({ value: 1795800000000 }))
  on('ui.status', (_: any, e: any) => { status.push(String(e.text ?? e.message ?? JSON.stringify(e))); return { value: undefined } })
  on('session.usage', () => ({ value: { startedAt: 0, context: { tokens: opts.ctx, window: 1000000 }, rateLimits: [] } }))
  on('session.messages', () => ({ value: opts.messages }))
  return { writes, status, compactions }
}

test('spike_hook_answers_messages_built_from_e_messages', async ($, on) => {
  const src = convo()
  const w = world(on, { ctx: 265000, messages: src })
  // the engine's own bottom: what it would summarise; the answer below must not reach it
  on('session.compact', (_: any, e: any) => { w.compactions.push(e); return { messages: [{ role: 'user', text: 'summary', toolUses: [] }] } })
  const r: any = await ($.session.compact as any)({ messages: src, trigger: 'plugin' })
  // no model was needed to answer: either the plugin answered, or it fell through with our instructions
  expect(Array.isArray(r.messages)).toBe(true)
  w.compactions.forEach(e => expect(String(e.instructions).startsWith(COMPACT_INSTRUCTIONS)).toBe(true))
})

test('engine_trigger_gets_instructions_not_a_trim', async ($, on) => {
  const src = convo()
  const w = world(on, { ctx: 265000, messages: src })
  on('session.compact', (_: any, e: any) => { w.compactions.push(e); return { messages: [{ role: 'user', text: 'summary', toolUses: [] }] } })
  const r: any = await ($.session.compact as any)({ messages: src, trigger: 'auto', instructions: 'keep the plan' })
  expect(w.compactions.length).toBe(1)
  expect(w.compactions[0].instructions.startsWith(COMPACT_INSTRUCTIONS)).toBe(true)
  expect(w.compactions[0].instructions.includes('keep the plan')).toBe(true)
  expect(r.messages.length).toBe(1)
})

test('precompute_is_skipped', async ($, on) => {
  const src = convo()
  const w = world(on, { ctx: 265000, messages: src })
  on('session.compact', (_: any, e: any) => { w.compactions.push(e); return { messages: [{ role: 'user', text: 'summary', toolUses: [] }] } })
  const r: any = await ($.session.compact as any)({ messages: src, trigger: 'precompute' })
  expect(typeof r.skip).toBe('string')
  expect(w.compactions.length).toBe(0)
})
