import type { EngineInterface, ModelCompleteRequest, ModelEffort, Register } from 'claude-code'

// The hidden Claude Code that Relay starts (relay/plan_calls.py) loads this and nothing else of Relay's. It takes each
// question from the local server, runs it with $.model.complete on the person's own plan and sends the reply back.
// Relay never sees a sign-in; nothing is stored or logged here. Without RELAY_PLAN_PORT it does nothing.

const RETRY_MS = 3000
const POLL_MS = 30000           // the server holds a poll for 25 s

type Body = {
  model: string
  max_tokens: number
  system?: string | { text: string; cache_control?: unknown }[]
  messages: { content: string }[]
  output_config?: { effort?: ModelEffort; format?: { schema?: Record<string, unknown> } }
}
type Job = { id: string; timeoutMs: number; body: Body }

// The Messages body Relay would send to the API, as a $.model.complete request.
export function toRequest(body: Body, timeoutMs: number): ModelCompleteRequest {
  const { system, output_config: out } = body
  return {
    model: body.model,
    system: typeof system === 'string' ? system
      : system?.map((b) => (b.cache_control ? { text: b.text, cache: true as const } : { text: b.text })),
    prompt: body.messages[0]?.content ?? '',
    maxTokens: body.max_tokens,
    effort: out?.effort,
    schema: out?.format?.schema,
    thinking: false,
    timeoutMs,
  }
}

const HOLD_MS = 600000          // how long a full plan is held when the reply gives no reset time ahead

// The reply's plan limits, names and values in lower case. Its date is the only other header looked at.
export function planLimits(headers: Readonly<Record<string, string>>): Record<string, string> {
  const prefix = 'anthropic-ratelimit-unified-'
  return Object.fromEntries(Object.entries(headers).filter(([name]) => name.toLowerCase().startsWith(prefix))
    .map(([name, value]) => [name.toLowerCase().slice(prefix.length), value.toLowerCase()]))
}

// When (ms) the plan can be asked again, 0 when it can now. A rejected window, a window used to 100% or extra usage in
// use means a further call would spend bought credit. A warning alone does not.
export function fullUntil(headers: Readonly<Record<string, string>>, now: number): number {
  const limit = planLimits(headers)
  // A reset is on the server's clock, so what is left is measured against the reply's own date: a PC clock that runs
  // ahead or behind changes nothing.
  const sent = Date.parse(Object.entries(headers).find(([name]) => name.toLowerCase() === 'date')?.[1] ?? '')
  const reset = (name: string) => {
    const ms = Number(limit[name]) * 1000
    if (Number.isNaN(sent)) return Math.max(ms || 0, now + 3600000)
    return now + (ms > sent ? Math.max(60000, ms - sent) : HOLD_MS)
  }
  const extra = limit['overage-in-use']
  if (limit['status'] === 'rejected' || (extra !== undefined && extra !== 'false')) return reset('reset')
  let until = 0
  for (const [name, value] of Object.entries(limit)) {
    const window = /^(\d+[hd])-utilization$/.exec(name)?.[1]     // 5h, 7d; not extra usage's, nor 7d_oi (Fable's alone)
    if (window && Number(value) >= 1) until = Math.max(until, reset(`${window}-reset`))
  }
  return until
}

// What a reply's headers say of the whole plan's week, for Relay's count of its own part, and of Fable's own week
// (7d_oi, the "overage included" per-model window), so none is suggested once it is used up (relay/plan_meter.py)
export function week(headers: Readonly<Record<string, string>>):
  { week_used?: number; week_reset?: number; fable_used?: number; fable_reset?: number } {
  const said = (name: string, window: string) => {
    const value = headers[`anthropic-ratelimit-unified-${window}`]
    return value ? { [name]: Number(value) } : {}
  }
  return { ...said('week_used', '7d-utilization'), ...said('week_reset', '7d-reset'),
    ...said('fable_used', '7d_oi-utilization'), ...said('fable_reset', '7d_oi-reset') }
}

// until: the plan is full until then (ms). opus, sonnet: the same for that model alone, which can have a weekly limit of
// its own. free: full, and no extra usage could pay, so a further call is refused and never billed.
export type Limits = { until: number; opus: number; sonnet: number; free: boolean }
export const OPEN: Limits = { until: 0, opus: 0, sonnet: 0, free: false }

export function after(now: Limits, headers: Readonly<Record<string, string>>, time: number): Limits {
  const said = planLimits(headers)
  const limit = (name: string) => said[name]
  const full = fullUntil(headers, time)
  if (!full) return now
  const claim = limit('representative-claim')
  if (claim === 'seven_day_opus') return { ...now, opus: Math.max(now.opus, full) }
  if (claim === 'seven_day_sonnet') return { ...now, sonnet: Math.max(now.sonnet, full) }
  return { ...now, until: Math.max(now.until, full), free: limit('status') === 'rejected' && limit('overage-status') === 'rejected' }
}

// Why this model may not be asked at this time, or undefined.
export function blocked(limits: Limits, model: string, time: number): string | undefined {
  if (time < limits.until) return 'full'
  if (model.startsWith('claude-opus-') && time < limits.opus) return 'opus_full'
  return model.startsWith('claude-sonnet-') && time < limits.sonnet ? 'sonnet_full' : undefined
}

let limits = OPEN
let noPlan = false        // a reply came without any plan limit: this sign-in pays per use
let said: ReturnType<typeof week> = {}      // of the last reply that said it
let first: Promise<void> | undefined   // the first question since the start: the others wait to see its reply's headers

type Server = { port: string; key: string }

function post($: EngineInterface, to: Server, path: string, body: unknown) {
  return $.http.fetch(`http://127.0.0.1:${to.port}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Relay-Client': 'claude-code', 'X-Relay-Key': to.key },
    body: JSON.stringify(body),
    timeoutMs: POLL_MS,
  })
}

async function answer($: EngineInterface, to: Server, job: Job): Promise<void> {
  const ahead = first
  let seen = () => {}
  if (!ahead) first = new Promise<void>((ok) => { seen = ok })
  try {
    await ahead
    let reply: Record<string, unknown>
    try {
      const why = blocked(limits, job.body.model, await $.clock.now())
      if (!/^claude-(haiku|sonnet|opus)-/.test(job.body.model)) {
        reply = { reason: 'model' }     // the picker asks only these
      } else if (noPlan) {
        reply = { reason: 'no_plan' }
      } else if (why) {
        reply = { reason: why }
      } else {
        const r = await $.model.complete(toRequest(job.body, job.timeoutMs))
        reply = r.isAnswered ? { text: r.text, usage: { ...r.usage, ...said }, model: r.model }
          : { reason: r.reason === 'api-error' && r.error === 'authentication_failed' ? 'signed_out' : r.reason }
      }
    } catch {
      reply = { reason: 'refused' }   // the engine would not send it
    } finally {
      seen()
    }
    // Relay keeps the reset time and the pay-per-use mark, so it stops handing out questions
    await post($, to, '/plan/done', { id: job.id, ...reply, until: limits.until || undefined, free: limits.free || undefined,
      noPlan: noPlan || undefined })
  } catch {
    // Relay gives up on the question by itself
  }
}

async function planLoop($: EngineInterface): Promise<void> {
  const port = await $.env.get('RELAY_PLAN_PORT')
  if (!port) return
  const to = { port, key: (await $.env.get('RELAY_PLAN_KEY')) ?? '' }
  if ((await $.env.get('RELAY_PLAN_WARM')) === '1') {
    // One tiny question at the start is the "first" one, so no real question waits for the headers (about 1 s).
    first = $.model.complete({ model: 'haiku', prompt: 'ok', maxTokens: 1, thinking: false, timeoutMs: 10000 })
      .then(() => undefined, () => undefined)
  }
  for (;;) {
    try {
      const r = await post($, to, '/plan/next', {})
      if (r.status !== 200) throw new Error('not now')
      const got = JSON.parse(r.text) as Partial<Job>
      if (got.id) void answer($, to, got as Job)   // not awaited: the next question may be taken meanwhile
    } catch {
      try {
        await $.clock.sleep(RETRY_MS)   // Relay is busy starting, or paused
      } catch {
        return                          // the session is ending
      }
    }
  }
}

export const register: Register = (on) => {
  limits = OPEN
  noPlan = false
  said = {}
  first = undefined
  // Every model request the engine sends passes here. Only the reply's rate limit headers are looked at.
  on('http.fetch', async ($, e, next) => {
    const r = await next(e)
    if (next.origin.plugin === 'engine' && r.value) {
      limits = after(limits, r.value.headers, await $.clock.now())
      said = { ...said, ...week(r.value.headers) }
      if (r.value.ok && e.url.includes('/v1/messages') && !Object.keys(planLimits(r.value.headers)).length) noPlan = true
    }
    return r
  })
  on('session.start', async ($, e, next) => {
    const r = await next(e)
    void planLoop($).catch(() => undefined)
    return r
  }).catch(($, e, next) => next(e))
}
