import { expect, mock, test } from 'claude-code/testing'
import {
  answerBody, freeText, normalizeBrain, priorTurns, readAnswer, readSwitch, verdictReason, verdictWords, worthAsking,
} from './free-parts'

// Rule 237, the standing yes of 13 Dec 2026: the Code tab's Free answer. A quiet band with the free brain's word, a
// "Free answer" button only when it says free, /free, and a pane with Copy, Ask Claude instead and Not good. It never
// types into the box, never sends and never answers in Claude's place; it does nothing while the switch is off.

const slashed = (p: unknown): string => String(p ?? '').split('\\').join('/')
const ON = JSON.stringify({ server: { port: 8765 }, free_answer: { enabled: true, max_chars: 12000 } })
const OFF = JSON.stringify({ server: { port: 8765 }, free_answer: { enabled: false } })
const BAND = { plugin: 'relay-router', component: 'AbovePrompt',
  props: { hasSurvey: false, isCollapsed: false, isWorking: false, maxRows: 10, bodyColumns: 80, scroll: { offset: 0, bodyRows: 10 },
    view: {} } } as const
const RUN = { origin: { kind: 'composer' }, presentation: { isFullscreen: false, columns: 80 } } as const
const PANE = { plugin: 'relay-router', component: 'Pane', requestId: 'relay-free',
  props: { title: 'Free answer', isFocused: false, bodyColumns: 60, placement: 'dock', scroll: { offset: 0, bodyRows: 20 }, view: {} } } as const

type Seen = { fetches: { url: string; body: any; headers: any }[]; opened: string[]; closed: string[]; filled: string[];
  submitted: string[]; copied: string[]; commands: string[]; clock: any }

function world(on: any, opts: { config?: string; brain?: { status: number; body?: unknown }; answer?: unknown;
  paused?: boolean; messages?: unknown[] } = {}): Seen {
  const seen: Seen = { fetches: [], opened: [], closed: [], filled: [], submitted: [], copied: [], commands: [],
    clock: mock.clock(on, { now: 1_800_000_000_000 }) }
  on('session.id', () => ({ value: 'sess-1' }))
  on('fs.read', (_: any, e: any) => {
    const p = slashed(e.path)
    if (p.endsWith('/relay/config.json')) return { value: opts.config ?? ON } as any
    if (p.endsWith('/data/pause.json')) return { value: JSON.stringify({ paused: !!opts.paused, until: null }) } as any
    return { value: '{}' } as any
  })
  on('fs.write', () => ({ value: undefined }) as any)
  on('ui.status', () => ({ value: undefined }) as any)
  on('session.messages', () => ({ value: opts.messages ?? [] }) as any)
  on('http.fetch', (_: any, e: any) => {
    const body = e.init?.body ? JSON.parse(e.init.body) : null
    seen.fetches.push({ url: e.url, body, headers: e.init?.headers })
    if (e.url.endsWith('/free_brain')) {
      const b = opts.brain ?? { status: 404, body: { error: 'not found' } }
      return { value: { status: b.status, ok: b.status === 200, headers: {}, text: JSON.stringify(b.body ?? {}) } } as any
    }
    if (e.url.endsWith('/free_answer')) {
      const out = body?.op === 'verdict' ? { ok: true } : (opts.answer ?? { ok: true, answer: 'Short and kind.', provider: 'Groq', id: 9 })
      return { value: { status: 200, ok: true, headers: {}, text: JSON.stringify(out) } } as any
    }
    return { value: { status: 404, ok: false, headers: {}, text: '' } } as any
  })
  on('ui.open', (_: any, e: any) => { seen.opened.push(e.id); return { value: { isPlaced: true } } as any })
  on('ui.close', (_: any, e: any) => { seen.closed.push(e.id); return { value: undefined } as any })
  on('ui.copy', (_: any, e: any) => { seen.copied.push(e.text); return { value: { isCopied: true } } as any })
  on('prompt.fill', (_: any, e: any) => { seen.filled.push(e.text); return { isFilled: true, text: e.text, cursor: 0 } as any })
  on('prompt.read', () => ({ value: { text: 'please rewrite this note to sound friendlier', cursor: 0 } }) as any)
  on('command.register', (_: any, e: any) => { seen.commands.push(e.name); return { value: { command: e.name } } as any })
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }) as any)
  on('prompt.change', (_: any, e: any) => ({ text: e.text }) as any)
  on('prompt.submit', (_: any, e: any) => { seen.submitted.push(e.text); return e as any })
  return seen
}

async function typeDraft($: any, seen: Seen, text: string) {
  await $.prompt.change({ text, cursor: text.length, origin: { kind: 'keyboard' } })
  await seen.clock.advance(1000)
}

const FREE = { status: 200, body: { verdict: 'free', kind: 'rewrite', reason: 'A short rewrite.', pieces: [],
  context_needed: true, private: false, offer: true } }

test('the_pure_rules', () => {
  expect(readSwitch(ON).enabled).toBe(true)
  expect(readSwitch(OFF).enabled).toBe(false)
  expect(readSwitch('not json').enabled).toBe(false)
  expect(readSwitch(JSON.stringify({ free_answer: { enabled: 'yes' } })).enabled).toBe(false)
  expect(readSwitch(JSON.stringify({ server: { port: 9999 }, free_answer: { enabled: true } })).port).toBe(9999)
  expect(readSwitch(OFF, JSON.stringify({ on: true, providers: ['groq'] })).enabled).toBe(true)   // a friend's own yes
  expect(readSwitch(OFF, JSON.stringify({ on: false })).enabled).toBe(false)
  expect(readSwitch(OFF, JSON.stringify({ on: 'yes' })).enabled).toBe(false)
  expect(readSwitch(OFF, 'not json').enabled).toBe(false)
  expect(readSwitch(null, JSON.stringify({ on: true })).enabled).toBe(false)                       // no config: off
  const sw = readSwitch(ON)
  expect(worthAsking('rewrite this note to be kinder', sw)).toBe(true)
  for (const t of ['', 'hi', '/compact', '!ls -la something', '# remember this thing']) expect(worthAsking(t, sw)).toBe(false)
  expect(worthAsking('rewrite this note to be kinder', readSwitch(OFF))).toBe(false)
  expect(normalizeBrain({ verdict: 'maybe' })).toBe(null)
  expect(normalizeBrain(null)).toBe(null)
  const priv = normalizeBrain({ verdict: 'free', offer: true, private: true, reason: 'Easy.' })!
  expect(priv.offer).toBe(false)
  expect(verdictReason(priv)).toBe('It holds private details, which stay on this PC.')
  expect(normalizeBrain({ verdict: 'claude', offer: true })!.offer).toBe(false)
  expect(verdictWords(normalizeBrain({ verdict: 'part', pieces: [{}, {}] })!)).toBe('Part: 2 pieces can go free')
  expect(verdictWords(normalizeBrain({ verdict: 'part', pieces: [{}] })!)).toBe('Part: 1 piece can go free')
  expect(verdictWords(normalizeBrain({ verdict: 'part' })!)).toBe('Part: some of it can go free')
  expect(verdictWords(normalizeBrain({ verdict: 'free' })!)).toBe('Free: could go to free models')
  expect(verdictWords(normalizeBrain({ verdict: 'claude' })!)).toBe('Claude')
  expect(normalizeBrain({ verdict: 'free', reason: 'a \u2014 b' })!.reason).toBe('a ,  b'.replace('  ', ' '))
  const turns = priorTurns([{ role: 'user', text: 'one' }, { role: 'assistant', text: 'two', toolUses: [{}] },
    { role: 'user', text: '<system-reminder>x</system-reminder>' }, { role: 'tool', text: 'out' },
    { role: 'user', text: 'x'.repeat(5000) }])
  expect(turns.map((t) => t.role)).toEqual(['user', 'assistant', 'user'])
  expect(turns[2]!.text.length).toBe(2000)
  expect(priorTurns(Array.from({ length: 10 }, (_, i) => ({ role: 'user', text: `m${i}` }))).length).toBe(6)
  expect(freeText('  words here ', 'draft')).toBe('words here')
  expect(freeText('', ' draft ')).toBe('draft')
  const br = normalizeBrain(FREE.body)!
  expect(answerBody('q', br, turns, false).prior_turns).toEqual(turns)
  expect('prior_turns' in answerBody('q', { ...br, contextNeeded: false }, turns, false)).toBe(false)
  expect('prior_turns' in answerBody('q', { ...br, private: true }, turns, false)).toBe(false)
  expect(answerBody('q', null, [], true)).toEqual({ op: 'answer', text: 'q', pasted: '', first: true, surface: 'code' })
  expect(readAnswer(200, JSON.stringify({ ok: true, answer: 'A', provider: 'Groq', id: 3 }))).toEqual(
    { ok: true, answer: 'A', provider: 'Groq', id: 3, kind: '' })
  expect(readAnswer(200, JSON.stringify({ ok: false, reason: 'It holds private details.' }))).toEqual(
    { ok: false, reason: 'It holds private details.' })
  expect(readAnswer(403, JSON.stringify({ error: 'Relay is paused.' }))).toEqual({ ok: false, reason: 'Relay is paused.' })
  expect(readAnswer(500, 'x')).toEqual({ ok: false, reason: 'Relay answered 500.' })
  expect(readAnswer(200, 'x').ok).toBe(false)
})

test('a_free_draft_gets_the_band_and_the_free_answer_pane', async ($, on) => {
  const seen = world(on, { brain: FREE, messages: [{ role: 'user', text: 'my note to the landlord' }, { role: 'assistant', text: 'Here it is.' }] })
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await seen.clock.settle()        // the command is registered without holding the start
  expect(seen.commands).toEqual(['free'])
  await typeDraft($, seen, 'make it shorter and friendlier please')
  const brainAsk = seen.fetches.find((f) => f.url === 'http://127.0.0.1:8765/free_brain')!
  expect(brainAsk.body.surface).toBe('code')
  expect(brainAsk.body.text).toBe('make it shorter and friendlier please')
  expect(brainAsk.body.prior_turns.length).toBe(2)
  expect(brainAsk.headers['X-Relay-Client']).toBe('code-tab')
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...BAND, surface })
    expect((await ui.find({ type: 'Text', text: /Free: could go to free models/ })) !== undefined).toBe(true)
    expect((await ui.find({ type: 'Text', text: /A short rewrite\./ })) !== undefined).toBe(true)
    expect((await ui.find({ type: 'Button', key: 'relay-free-answer' })) !== undefined).toBe(true)
    await ui.unmount()
  }
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  await ui.press({ key: 'relay-free-answer' })
  await ui.unmount()
  expect(seen.opened).toEqual(['relay-free'])
  const ask = seen.fetches.find((f) => f.url.endsWith('/free_answer'))!
  expect(ask.body).toEqual({ op: 'answer', text: 'make it shorter and friendlier please', pasted: '', first: false,
    surface: 'code', prior_turns: [{ role: 'user', text: 'my note to the landlord' }, { role: 'assistant', text: 'Here it is.' }] })
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect((await pane.find({ type: 'Text', text: /Short and kind\./ })) !== undefined).toBe(true)
  expect((await pane.find({ type: 'Text', text: /From Groq\. Not sent to Claude\./ })) !== undefined).toBe(true)
  await pane.press({ key: 'relay-free-copy' })
  expect(seen.copied).toEqual(['Short and kind.'])
  await pane.press({ key: 'relay-free-bad' })
  const verdicts = seen.fetches.filter((f) => f.body?.op === 'verdict').map((f) => f.body)
  expect(verdicts).toEqual([{ op: 'verdict', id: 9, verdict: 'copied' }, { op: 'verdict', id: 9, verdict: 'not_good' }])
  await pane.press({ key: 'relay-free-claude' })
  expect(seen.closed).toEqual(['relay-free'])
  await pane.unmount()
  // never typed into the box, never sent
  expect(seen.filled).toEqual([])
  expect(seen.submitted).toEqual([])
})

test('part_and_claude_show_the_word_without_a_button', async ($, on) => {
  const seen = world(on, { brain: { status: 200, body: { verdict: 'part', pieces: [{ kind: 'summary' }, { kind: 'format' }], reason: '' } } })
  await typeDraft($, seen, 'summarise the report and then pick a vendor for us')
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /Part: 2 pieces can go free/ })) !== undefined).toBe(true)
  expect(await ui.find({ type: 'Button', key: 'relay-free-answer' })).toBeUndefined()
  await ui.unmount()
})

test('no_brain_on_relay_means_no_band_and_no_second_question', async ($, on) => {
  const seen = world(on)          // /free_brain answers 404: Relay without the brain
  await typeDraft($, seen, 'rewrite this note to be a bit kinder')
  await typeDraft($, seen, 'rewrite this note to be a lot kinder')
  expect(seen.fetches.filter((f) => f.url.endsWith('/free_brain')).length).toBe(1)
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await ui.find({ type: 'Text', text: /Relay/ })).toBeUndefined()
  await ui.unmount()
})

test('switch_off_or_paused_asks_nothing', async ($, on) => {
  const seen = world(on, { config: OFF, brain: FREE })
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await seen.clock.settle()        // the command is registered without holding the start
  expect(seen.commands).toEqual([])
  await typeDraft($, seen, 'rewrite this note to be a bit kinder')
  expect(seen.fetches).toEqual([])
  const out = await $.command.run({ ...RUN, command: 'free', args: 'rewrite this' })
  expect(out.text).toContain('off')
  expect(seen.fetches).toEqual([])
})

test('paused_relay_asks_nothing', async ($, on) => {
  const seen = world(on, { brain: FREE, paused: true })
  await typeDraft($, seen, 'rewrite this note to be a bit kinder')
  expect(seen.fetches).toEqual([])
})

test('slash_free_answers_its_words_or_the_draft', async ($, on) => {
  const seen = world(on)
  const out = await $.command.run({ ...RUN, command: 'free', args: 'translate good morning to Hindi' })
  expect(out.text).toContain('nothing is sent to Claude')
  await seen.clock.advance(10)
  const ask = seen.fetches.find((f) => f.url.endsWith('/free_answer'))!
  expect(ask.body).toEqual({ op: 'answer', text: 'translate good morning to Hindi', pasted: '', first: true, surface: 'code' })
  expect(seen.opened).toEqual(['relay-free'])
  await $.command.run({ ...RUN, command: 'free', args: '' })
  await seen.clock.advance(10)
  expect(seen.fetches.filter((f) => f.url.endsWith('/free_answer')).at(-1)!.body.text).toBe('please rewrite this note to sound friendlier')
  expect(seen.filled).toEqual([])
})

test('a_refusal_shows_its_reason_and_ask_claude_instead', async ($, on) => {
  const seen = world(on, { answer: { ok: false, code: 'private', reason: 'It holds private details, which stay on this PC.' } })
  await $.command.run({ ...RUN, command: 'free', args: 'rewrite my bank note' })
  await seen.clock.advance(10)
  const pane = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await pane.find({ type: 'Text', text: /No free answer: It holds private details/ })) !== undefined).toBe(true)
  expect(await pane.find({ type: 'Button', key: 'relay-free-copy' })).toBeUndefined()
  await pane.press({ key: 'relay-free-claude' })
  expect(seen.closed).toEqual(['relay-free'])
  await pane.unmount()
})
