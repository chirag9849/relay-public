import { expect, mock, test } from 'claude-code/testing'
import { OPEN, after, blocked, fullUntil, toRequest, week } from './plan'

const BODY = {
  model: 'claude-haiku-5-5', max_tokens: 120,
  system: [{ type: 'text', text: 'Pick.', cache_control: { type: 'ephemeral' } }, { type: 'text', text: 'Short.' }],
  messages: [{ role: 'user', content: 'hello' }],
  output_config: { effort: 'low' as const, format: { type: 'json_schema', schema: { type: 'object' } } },
  thinking: { type: 'disabled' },
}

test('a_messages_body_maps_to_one_completion', () => {
  expect(toRequest(BODY, 2500)).toEqual({
    model: 'claude-haiku-5-5', maxTokens: 120, prompt: 'hello', effort: 'low', schema: { type: 'object' },
    thinking: false, timeoutMs: 2500, system: [{ text: 'Pick.', cache: true }, { text: 'Short.' }],
  })
  const bare = toRequest({ model: 'claude-opus-5-5', max_tokens: 9, system: 'S', messages: [{ content: 'q' }] }, 1)
  expect([bare.system, bare.effort, bare.schema]).toEqual(['S', undefined, undefined])
})

const limits = (of: Record<string, string>) =>
  Object.fromEntries(Object.entries(of).map(([k, v]) => [`anthropic-ratelimit-unified-${k}`, v]))
const NOW = 1_800_000_000_000
const RESET = '1800003600'      // an hour after NOW
const HOUR = 1_800_003_600_000
const HELD = NOW + 600_000
const DATE = new Date(NOW).toUTCString()

test('a_rejected_window_extra_usage_or_100_percent_is_full_until_the_reset', () => {
  const of = (h: Record<string, string>, now = NOW) => fullUntil({ ...limits({ reset: RESET, ...h }), date: DATE }, now)
  expect([of({}), of({ status: 'allowed' }), of({ status: 'allowed_warning', 'overage-status': 'allowed' })]).toEqual([0, 0, 0])
  expect([of({ 'overage-in-use': 'False' }), of({ '7d-utilization': '0.99', 'overage-utilization': '1.0' }), fullUntil({}, NOW)]).toEqual([0, 0, 0])
  expect([of({ status: 'Rejected' }), of({ 'overage-in-use': 'true' })]).toEqual([HOUR, HOUR])
  expect([of({ '5h-utilization': '1.0', '5h-reset': RESET }), of({ '7d-utilization': '1.2' })]).toEqual([HOUR, HELD])
  expect(fullUntil({ 'Anthropic-RateLimit-Unified-Status': 'rejected', Date: DATE }, NOW)).toBe(HELD)      // no reset given
  expect(of({ status: 'rejected', reset: '1700000000' })).toBe(HELD)                     // a reset in the past
  // a PC clock two hours ahead or a day behind still holds for the hour that is left
  expect([of({ status: 'rejected' }, NOW + 7_200_000), of({ status: 'rejected' }, NOW - 86_400_000)]).toEqual([HOUR + 7_200_000, HOUR - 86_400_000])
  expect(of({ status: 'rejected', reset: '1800000001' })).toBe(NOW + 60_000)
  expect(fullUntil(limits({ status: 'rejected', reset: '1700000000' }), NOW)).toBe(HOUR)      // no date: an hour at least
})

test('the_week_share_and_reset_come_from_the_headers', () => {
  expect(week(limits({ '7d-utilization': '0.21', '7d-reset': RESET }))).toEqual({ week_used: 0.21, week_reset: 1800003600 })
  const fable = { '7d_oi-utilization': '1.0', '7d_oi-reset': RESET }         // Fable's own week: not the whole plan's
  expect([week(limits(fable)), fullUntil(limits(fable), NOW)]).toEqual([{ fable_used: 1, fable_reset: 1800003600 }, 0])
  expect(week({})).toEqual({})
})

type Seen = { done: any[]; asked: any[]; polls: number; clock: any }

// The server hands out `jobs` one poll at a time, then refuses (so the loop sleeps).
function world(on: any, jobs: unknown[], port: string | null = '4321', failed?: unknown, hold?: (() => void)[], warm?: string): Seen {
  const seen: Seen = { done: [], asked: [], polls: 0, clock: mock.clock(on, { now: 1_800_000_000_000 }) }
  on('env.get', (_: any, e: any) => ({ value: (e.name === 'RELAY_PLAN_WARM' ? warm : port) ?? undefined }) as any)
  on('http.fetch', (_: any, e: any) => {
    const reply = (status: number, body: unknown) =>
      ({ value: { status, ok: status === 200, headers: {}, text: JSON.stringify(body) } }) as any
    if (e.url === 'http://127.0.0.1:4321/plan/next') {
      const job = jobs[seen.polls++]
      return job ? reply(200, job) : reply(403, {})
    }
    if (e.url === 'http://127.0.0.1:4321/plan/done') {
      seen.done.push(JSON.parse(e.init.body))
      return reply(200, { ok: true })
    }
    return reply(404, {})
  })
  on('model.complete', async ($: any, e: any) => {
    seen.asked.push(e)
    if (hold) await new Promise<void>((ok) => hold.push(ok))
    if (failed) return { value: failed } as any
    return { value: { isAnswered: true, text: '{"model":"sonnet"}', usage: { input_tokens: 5 }, model: e.model } } as any
  })
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }) as any)
  return seen
}

const job = (id: string) => ({ id, timeoutMs: 2500, body: BODY })
const start = async ($: any, seen: Seen) => {
  await $.session.start({ cwd: '/', surface: null, isInteractive: false })
  for (let i = 0; i < 20; i++) await seen.clock.advance(0)
}

test('each_job_is_answered_and_a_refusal_is_retried_later', async ($, on) => {
  const seen = world(on, [job('a'), {}, job('b')])
  await start($, seen)
  expect(seen.polls).toBe(4)
  expect(seen.done.map((d) => [d.id, d.text])).toEqual([['a', '{"model":"sonnet"}'], ['b', '{"model":"sonnet"}']])
  await seen.clock.advance(3000)
  expect(seen.polls).toBe(5)
})

test('a_refused_sign_in_is_said_as_such', async ($, on) => {
  const seen = world(on, [job('a')], '4321', { isAnswered: false, reason: 'api-error', error: 'authentication_failed', status: null })
  await start($, seen)
  expect(seen.done).toEqual([{ id: 'a', reason: 'signed_out' }])
})

test('only_haiku_sonnet_and_opus_are_asked', async ($, on) => {
  const seen = world(on, [{ ...job('a'), body: { ...BODY, model: 'claude-fable-5' } }])
  await start($, seen)
  expect([seen.asked.length, seen.done]).toEqual([0, [{ id: 'a', reason: 'model' }]])
})

test('the_first_question_goes_alone', async ($, on) => {
  const hold: (() => void)[] = []
  const seen = world(on, [job('a'), job('b'), job('c')], '4321', undefined, hold)
  await start($, seen)
  expect(seen.asked.length).toBe(1)
  hold[0]?.()
  for (let i = 0; i < 20; i++) await seen.clock.advance(0)
  expect(seen.asked.length).toBe(3)
})

test('without_a_port_it_does_nothing', async ($, on) => {
  const seen = world(on, [job('a')], null)
  await start($, seen)
  expect(seen.polls).toBe(0)
})

test('an_opus_or_sonnet_limit_of_its_own_leaves_the_others_working', () => {
  const now = 1_800_000_000_000
  const of = (h: Record<string, string>) => after(OPEN, { ...limits({ status: 'rejected', reset: RESET, ...h }), date: DATE }, now)
  const said = (l: typeof OPEN) => ['claude-haiku-5-5', 'claude-sonnet-5-6', 'claude-opus-5-6'].map((m) => blocked(l, m, now))
  expect(said(OPEN)).toEqual([undefined, undefined, undefined])
  expect(said(of({ 'representative-claim': 'seven_day_sonnet' }))).toEqual([undefined, 'sonnet_full', undefined])
  expect(said(of({ 'representative-claim': 'seven_day_opus' }))).toEqual([undefined, undefined, 'opus_full'])
  for (const claim of ['five_hour', 'seven_day']) expect(said(of({ 'representative-claim': claim }))).toEqual(['full', 'full', 'full'])
  expect(blocked(of({}), 'claude-haiku-5-5', 1_800_003_600_000)).toBe(undefined)
})

test('a_try_is_free_only_when_no_extra_usage_can_pay', () => {
  const free = (h: Record<string, string>) => after(OPEN, { ...limits({ reset: RESET, ...h }), date: DATE }, NOW).free
  expect([free({ status: 'rejected', 'overage-status': 'rejected' }), free({ status: 'rejected' }), free({ status: 'rejected', 'overage-status': 'allowed' }),
    free({ status: 'allowed', 'overage-in-use': 'true', 'overage-status': 'allowed' })]).toEqual([true, false, false, false])
})

test('the_warm_up_question_is_asked_before_any_job', async ($, on) => {
  const seen = world(on, [job('a')], '4321', undefined, undefined, '1')
  await start($, seen)
  expect(seen.asked.map((e) => e.prompt)).toEqual(['ok', 'hello'])
  expect(seen.done.map((d) => d.id)).toEqual(['a'])
})
