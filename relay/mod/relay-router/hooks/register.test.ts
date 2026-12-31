import { expect, test } from 'claude-code/testing'

// Owner, 4 Dec 2026: nothing of Relay's is asked in the chat. In the default "ask" mode the turn stays on his own
// model and effort, and at most one quiet status line names Relay's pick; the choice is his, in the Relay chip.

type Seen = { models: string[]; asks: string[]; status: (string | undefined)[]; writes: string[] }

// Windows hands the test the path with backslashes.
const slashed = (p: unknown): string => String(p ?? '').split('\\').join('/')

function world(on: any, plan: Record<string, unknown>): Seen {
  const seen: Seen = { models: [], asks: [], status: [], writes: [] }
  on('session.id', () => ({ value: 'sess-1' }))
  on('clock.now', () => ({ value: Date.now() }))
  on('fs.read', (_: any, e: any) => {
    if (slashed(e.path).endsWith('/turn_model/sess-1.json')) return { value: JSON.stringify(plan) } as any
    return { value: '{}' } as any   // pause.json, flags, last turn: nothing set
  })
  on('fs.write', (_: any, e: any) => {
    seen.writes.push(slashed(e.path))
    return { value: undefined } as any
  })
  on('ui.status', (_: any, e: any) => {
    seen.status.push(e.text)
    return { value: undefined } as any
  })
  on('tool.call', (_: any, e: any) => {
    if (e.tool !== 'AskUserQuestion') return { result: {} } as any
    const q = e.questions[0]
    seen.asks.push(q.question)
    return { result: { questions: e.questions, answers: { [q.question]: q.options?.[0]?.label ?? '' } } } as any
  })
  on('turn.start', (_: any, e: any) => ({ turnId: e.turnId, text: e.text }) as any)
  on('turn.step', async function* (_: any, e: any) {
    seen.models.push(`${e.model}/${e.effort}`)
    return { turnId: e.turnId, index: e.index, answer: 'x', toolUses: [], stopReason: 'end_turn', usage: {} } as any
  })
  return seen
}

async function runTurn($: any, text: string, model = 'claude-opus-5-5', effort = 'medium') {
  await $.turn.start({ text, turnId: 't1' })
  const s = $.turn.step({ turnId: 't1', index: 0, model, effort })
  for await (const _ of s) { /* drain */ }
  await s.result
}

const fablePlan = () => ({
  model: 'fable', ts: Date.now() / 1000, task: 7, ask: true, why: 'this is legal or medical',
  options: {
    haiku: { conf: 0.2, effort: 'low', cost: 0.01 }, sonnet: { conf: 0.6, effort: 'medium', cost: 0.05 },
    opus: { conf: 0.9, effort: 'high', cost: 0.2 }, fable: { effort: 'high', why: 'one of the hardest kinds of message' },
  },
})

test('ask_mode_fable_pick_never_asks_keeps_his_model_and_names_fable_once', async ($, on) => {
  const seen = world(on, fablePlan())
  await runTurn($, 'Draft the indemnity clause for the investor agreement')
  expect(seen.asks.length).toBe(0)
  expect(seen.models).toEqual(['claude-opus-5-5/medium'])
  const lines = seen.status.filter(s => typeof s === 'string' && s.includes('suggested'))
  expect(lines).toEqual(['Relay: Fable, high effort suggested · pick it in the Relay box'])
})

test('ask_mode_lower_pick_is_named_but_never_applied', async ($, on) => {
  const seen = world(on, { ...fablePlan(), model: 'haiku', lean: true,
    options: { ...fablePlan().options, haiku: { conf: 0.95, effort: 'xhigh', cost: 0.01, lean: true } } })
  await runTurn($, 'What is the capital of France?')
  expect(seen.asks.length).toBe(0)
  expect(seen.models).toEqual(['claude-opus-5-5/medium'])   // no lean answer, no switch
  expect(seen.status.filter(s => typeof s === 'string' && s.includes('suggested')))
    .toEqual(['Relay: Haiku, extra effort suggested · pick it in the Relay box'])
})

test('ask_mode_pick_that_matches_his_model_shows_nothing', async ($, on) => {
  const seen = world(on, { ...fablePlan(), model: 'opus' })
  await runTurn($, 'Draft the indemnity clause for the investor agreement')
  expect(seen.asks.length).toBe(0)
  expect(seen.models).toEqual(['claude-opus-5-5/medium'])
  expect(seen.status.filter(s => typeof s === 'string' && s.includes('suggested')).length).toBe(0)
})

test('auto_mode_switch_that_would_reread_a_warm_chat_stays_without_asking', async ($, on) => {
  const toOpus = { stay_rs: 3.61, switch_rs: 113.61, steady_rs: 7.22, extra_rs: 110, payback: null, worth: false }
  const seen = world(on, { model: 'opus', ts: Date.now() / 1000, task: 8, ask: false, allow_up: true,
    options: { opus: { effort: 'high' } }, cache: { from: 'sonnet', tokens: 155000, to: { opus: toOpus } } })
  await runTurn($, 'Refactor the router so the cache check runs first', 'claude-sonnet-5-5', 'medium')
  expect(seen.asks.length).toBe(0)
  expect(seen.models).toEqual(['claude-sonnet-5-5/medium'])
  expect(seen.writes.some(w => w.includes('/mod_events/'))).toBe(true)
})

test('auto_mode_still_switches_down_when_it_saves', async ($, on) => {
  const seen = world(on, { model: 'sonnet', ts: Date.now() / 1000, task: 9, ask: false,
    options: { sonnet: { effort: 'medium' } }, costs: { opus: 1.0, sonnet: 0.2 } })
  await runTurn($, 'Rename the variable in this short function please')
  expect(seen.asks.length).toBe(0)
  expect(seen.models).toEqual(['sonnet/medium'])
})

async function leanTurn($: any, on: any, answered: string | undefined, effort: string | undefined) {
  const seen = world(on, { model: 'sonnet', ts: Date.now() / 1000, task: 10, ask: false, lean: true,
    options: { sonnet: { effort, lean: true } }, costs: { opus: 1.0, lean_sonnet: 0.01 } })
  const asked: any[] = []
  const usage = { input_tokens: 900, output_tokens: 20, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 }
  on('model.complete', (_: any, e: any) => {
    asked.push(e)
    return { value: { isAnswered: true, text: 'Tuesday.', usage, ...(answered ? { model: answered } : {}) } } as any
  })
  await $.turn.start({ text: 'Which day comes after Monday', turnId: 't1' })
  const s = $.turn.step({ turnId: 't1', index: 0, model: 'claude-opus-5-6', effort: 'medium' })
  let model: string | undefined
  for await (const c of s) if (c.kind === 'stop') model = c.usage.model
  await s.result
  expect(seen.models).toEqual([])                  // the lean call answered, the chat's model never ran
  return { req: asked[0], model }
}

test('lean_answer_names_an_effort_and_leaves_room_to_think', async ($, on) => {
  const { req, model } = await leanTurn($, on, undefined, undefined)
  expect([req.model, req.effort, req.maxTokens]).toEqual(['sonnet', 'medium', 16000])
  expect(model).toBe('claude-sonnet-5-6')
})

test('lean_answer_keeps_the_plans_effort_and_reports_the_model_that_answered', async ($, on) => {
  const { req, model } = await leanTurn($, on, 'claude-sonnet-5-5', 'high')
  expect(req.effort).toBe('high')
  expect(model).toBe('claude-sonnet-5-5')
})
