import { expect, test } from 'claude-code/testing'
import { IDLE_MS } from './cold'
import { register } from './register'

// While the plan window is used up (the engine's own reply headers say so), the router asks for nothing of its own.
// The test's $ cannot raise the engine's http.fetch, so the real hooks are collected here and run on a mocked reply.

const NOW = 1_800_000_000_000
const limits = (of: Record<string, string>) =>
  Object.fromEntries(Object.entries(of).map(([k, v]) => [`anthropic-ratelimit-unified-${k}`, v]))

async function run(headers: Record<string, string>, from = 'engine') {
  const hooks: Record<string, any> = {}
  register(((name: string, a: any, b?: any) => {
    hooks[name] ??= b ?? a
    return { catch: () => undefined }
  }) as any, {} as any)
  const asked: string[] = []
  let summaries = 0
  const timers: (() => void)[] = []
  const files: Record<string, unknown> = {
    'turn_model/s.json': { model: 'sonnet', ts: Date.now() / 1000, ask: false, lean: true,
      options: { sonnet: { effort: 'medium', lean: true } }, costs: { opus: 1, lean_sonnet: 0.01 } },
    'last_turn/s.json': { ts: NOW - IDLE_MS - 1 },
  }
  const chat = (words: number) => Array.from({ length: 6 }, (_, i) => {
    const text = 'word '.repeat(words)
    return { role: i % 2 ? 'assistant' : 'user', text, content: [{ type: 'text', text }] }
  })
  const $: any = {
    // at a prompt the chat is big enough in words for a summary; the cold note's writer gets one it can take
    session: { id: async () => 's', usage: async () => ({ context: { tokens: 250000 } }),
      messages: async (o?: { as?: string }) => chat(o?.as === 'api' ? 12000 : 24000),
      compact: async () => { summaries++; return {} } },
    fs: { write: async () => undefined, read: async (path: string) => {
      const hit = Object.keys(files).find((k) => path.endsWith(k))
      if (!hit) throw new Error('no such file')
      return JSON.stringify(files[hit])
    } },
    clock: { now: async () => NOW, every: (_: number, fn: () => void) => { timers.push(fn) } },
    ui: { status: () => undefined },
    model: { complete: async (r: any) => { asked.push(r.model); return { isAnswered: true, text: 'Tuesday.', usage: {} } } },
  }
  const next: any = async () => ({ value: { status: 200, headers: limits(headers) } })
  next.origin = { plugin: from }
  await hooks['http.fetch']($, {}, next)

  let normal = 0
  await hooks['turn.start']($, { turnId: 't', text: 'Which day comes after Monday' }, async () => undefined)
  const step = hooks['turn.step']($, { turnId: 't', index: 0, model: 'claude-opus-5-5', effort: 'medium' },
    async function* () { normal++ })
  while (!(await step.next()).done) { /* drain */ }
  const lean = asked.splice(0)

  await hooks['prompt.submit']($, { text: 'carry on' }, async () => undefined)

  await hooks['session.start']($, {}, async () => undefined)
  timers[0]()
  for (let i = 0; i < 200; i++) await Promise.resolve()
  return { lean, normal, note: asked, summaries }
}

test('a_window_with_room_lets_the_router_make_its_own_calls', async () => {
  const open = { lean: ['sonnet'], normal: 0, note: ['sonnet'], summaries: 1 }
  expect(await run({ status: 'allowed', 'overage-in-use': 'false' })).toEqual(open)
  expect(await run({ status: 'rejected', reset: String(NOW / 1000 - 60) })).toEqual(open)     // its reset has passed
  expect(await run({ status: 'rejected' }, 'another-plugin')).toEqual(open)                   // not the engine's reply
})

test('a_used_up_window_takes_the_normal_turn_and_starts_no_note_or_summary', async () => {
  const full = { lean: [], normal: 1, note: [], summaries: 0 }
  expect(await run({ status: 'rejected', reset: String(NOW / 1000 + 60) })).toEqual(full)
  expect(await run({ status: 'allowed', 'overage-in-use': 'true' })).toEqual(full)
})
