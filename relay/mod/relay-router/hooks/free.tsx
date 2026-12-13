import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'
import {
  answerBody, freeText, normalizeBrain, priorTurns, readAnswer, readSwitch, verdictReason, verdictWords, worthAsking,
} from './free-parts'
import type { Brain, Switch } from './free-parts'

// Free answer in the Code tab (rule 237, the standing yes of 13 Dec 2026). Three pieces, all quiet:
//  1. A band above the prompt with the free brain's word on the draft: "Free: could go to free models",
//     "Part: 2 pieces can go free" or "Claude", and the brain's reason in grey. Relay's POST /free_brain decides;
//     a Relay without it (404) shows nothing, as the old rule never offered the Code tab a free answer.
//  2. When the word is "free", a "Free answer" button on the band, and the /free command any time ("/free" alone
//     answers the draft, "/free <words>" answers those words). Relay's POST /free_answer asks the free models.
//  3. The answer opens in a pane beside the chat with Copy, "Ask Claude instead" (closes the pane, nothing else)
//     and "Not good" (a verdict Relay counts).
// It never types into the box, never sends, never presses Enter and never answers in Claude's place: whatever he
// sends still goes to Claude as before. The switch is Relay's free_answer.enabled; packs and the public copy ship it
// off, so there it does nothing. Paused Relay: nothing is asked.
const RELAY_HOME = 'C:/path/to/relay'
const CONFIG = `${RELAY_HOME}/config.json`
const PAUSE = `${RELAY_HOME}/data/pause.json`
const OPT_IN = `${RELAY_HOME}/data/free_models.json`   // a friend's own yes to free models (read only in a pack)
const PACKED = false                   // build_pack.py makes this true in a friend's pack; his copy: config.json alone decides
const CLIENT = 'code-tab'              // server.MEMORY_CLIENTS knows this name
const PANE = 'relay-free'
const WAIT_MS = 900                    // quiet typing time before the brain is asked
const BRAIN_MS = 8000
const ANSWER_MS = 60000
const BRAIN_OFF_MS = 10 * 60 * 1000    // a Relay without /free_brain is not asked again for this long
const SWITCH_MS = 30 * 1000            // config.json is read again after this long
const TURNS_READ = 12

type Band = { text: string; brain: Brain | null }
type Pane = {
  state: 'idle' | 'asking' | 'done' | 'failed'
  answer: string
  provider: string
  id: number | null
  reason: string
  marked: '' | 'copied' | 'not_good'
}
const EMPTY_BAND: Band = { text: '', brain: null }
const EMPTY_PANE: Pane = { state: 'idle', answer: '', provider: '', id: null, reason: '', marked: '' }

const band = atom({ plugin: 'relay-router', key: 'freeBand' } as const, EMPTY_BAND, { shape: 'free-band-1' })
const pane = atom({ plugin: 'relay-router', key: 'freePane' } as const, EMPTY_PANE, { shape: 'free-pane-1' })

let seq = 0              // the newest draft; an older question's answer is dropped
let ask = 0              // the newest Free answer request
let brainOffUntil = 0
let cached: { sw: Switch; at: number } | null = null

async function switchNow($: EngineInterface): Promise<Switch> {
  const now = await $.clock.now()
  if (cached && now - cached.at < SWITCH_MS) return cached.sw
  let text: string | null = null
  try {
    text = String(await $.fs.read(CONFIG))
  } catch {
    text = null
  }
  let optIn: string | null = null
  if (PACKED) {
    try {
      optIn = String(await $.fs.read(OPT_IN))
    } catch {
      optIn = null
    }
  }
  cached = { sw: readSwitch(text, optIn), at: now }
  return cached.sw
}

async function paused($: EngineInterface): Promise<boolean> {
  try {
    const p = JSON.parse(String(await $.fs.read(PAUSE))) as { paused?: boolean; until?: number | null }
    if (!p?.paused) return false
    return p.until == null || Number(p.until) * 1000 > (await $.clock.now())
  } catch {
    return false
  }
}

async function recent($: EngineInterface): Promise<unknown[]> {
  try {
    const got = await $.session.messages({ last: TURNS_READ })
    return Array.isArray(got) ? got : []
  } catch {
    return []
  }
}

function post(sw: Switch, path: string, body: unknown, timeoutMs: number) {
  return {
    url: `http://127.0.0.1:${sw.port}${path}`,
    init: {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Relay-Client': CLIENT },
      body: JSON.stringify(body),
      timeoutMs,
    },
  }
}

async function clearBand($: EngineInterface): Promise<void> {
  const b = await read($, band)
  if (b.brain || b.text) await update($, band, () => EMPTY_BAND)
}

// Asks the brain about the draft once he stops typing for a moment. Fails quiet: no band.
async function askBrain($: EngineInterface, text: string, my: number): Promise<void> {
  try {
    const sw = await switchNow($)
    if (!worthAsking(text, sw)) {
      if (my === seq) await clearBand($)
      return
    }
    await $.clock.sleep(WAIT_MS)
    if (my !== seq || (await $.clock.now()) < brainOffUntil) return
    if (await paused($)) {
      await clearBand($)
      return
    }
    const turns = priorTurns(await recent($))
    const req = post(sw, '/free_brain', { text, surface: 'code', files: [], prior_turns: turns }, BRAIN_MS)
    const r = await $.http.fetch(req.url, req.init)
    if (my !== seq) return
    if (r.status === 404) {
      brainOffUntil = (await $.clock.now()) + BRAIN_OFF_MS
      await clearBand($)
      return
    }
    const brain = r.status === 200 ? normalizeBrain(JSON.parse(r.text)) : null
    await update($, band, () => (brain ? { text, brain } : EMPTY_BAND))
  } catch {
    if (my === seq) await clearBand($).catch(() => undefined)
  }
}

// His click on Free answer, or /free: the free models answer in the pane. Claude is not asked and not replaced.
async function freeAnswer($: EngineInterface, text: string, brain: Brain | null): Promise<void> {
  const my = ++ask
  const set = (p: Pane) => (my === ask ? update($, pane, () => p) : Promise.resolve())
  await set({ ...EMPTY_PANE, state: 'asking' })
  await $.ui.open({ id: PANE, title: 'Free answer' })
  try {
    const sw = await switchNow($)
    if (!sw.enabled) return void (await set({ ...EMPTY_PANE, state: 'failed', reason: 'Free answer is off.' }))
    if (await paused($)) return void (await set({ ...EMPTY_PANE, state: 'failed', reason: 'Relay is paused.' }))
    const turns = priorTurns(await recent($))
    const req = post(sw, '/free_answer', answerBody(text, brain, turns, turns.length === 0), ANSWER_MS)
    const r = await $.http.fetch(req.url, req.init)
    const a = readAnswer(r.status, r.text)
    await set(a.ok
      ? { ...EMPTY_PANE, state: 'done', answer: a.answer, provider: a.provider, id: a.id }
      : { ...EMPTY_PANE, state: 'failed', reason: a.reason })
  } catch {
    await set({ ...EMPTY_PANE, state: 'failed', reason: 'Relay is not running.' })
  }
}

async function mark($: EngineInterface, verdict: 'copied' | 'not_good'): Promise<void> {
  const p = await read($, pane)
  if (p.state !== 'done' || p.marked === 'not_good') return
  await update($, pane, (q) => ({ ...q, marked: verdict }))
  if (p.id == null) return
  try {
    const req = post(await switchNow($), '/free_answer', { op: 'verdict', id: p.id, verdict }, 5000)
    await $.http.fetch(req.url, req.init)
  } catch {
    // the verdict is a count only; a missed one changes nothing he sees
  }
}

// register.ts calls these from its own session.start and prompt.submit hooks (a module may hook an event without a
// matcher only once).
export async function freeOnStart($: EngineInterface): Promise<void> {
  try {
    if ((await switchNow($)).enabled) {
      await $.command.register({ name: 'free', description: 'Relay: free models answer the draft (or the words after /free). Never sent to Claude.' })
    }
  } catch {
    // without the command the band still works
  }
}

export function freeOnSubmit($: EngineInterface): void {
  seq += 1                          // a question still out is about a draft that is gone
  void clearBand($).catch(() => undefined)
}

// Called by register.ts: a plugin has one hooks module, so this adds its hooks there.
export const registerFree: Register = (on) => {
  on('prompt.change', async ($, e, next) => {
    const out = await next(e)
    const my = ++seq
    void askBrain($, e.text, my)
    return out
  }).catch(($, e, next) => next(e))

  on('command.run', { command: 'free' }, async ($, e) => {
    const sw = await switchNow($)
    if (!sw.enabled) return { text: PACKED ? 'Relay: Free models are off. Switch them on in the Relay window (or: relay free on).' : 'Relay: Free answer is off (free_answer.enabled in Relay\'s config.json).' }
    let draft = ''
    try {
      draft = (await $.prompt.read()).text
    } catch {
      draft = ''
    }
    const text = freeText(e.args, draft)
    if (!text) return { text: 'Relay: type the question after /free.' }
    const b = await read($, band)
    void freeAnswer($, text, b.text.trim() === text ? b.brain : null)
    return { text: 'Relay: asking the free models. The answer opens in a pane; nothing is sent to Claude.' }
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const below = await next(e)
    const b = await read($, band)
    if (e.props.hasSurvey || !b.brain) return below
    const { Box, Button, Text } = $.ui.resolve(e)
    const brain = b.brain
    const text = b.text
    return (
      <Box flexDirection="column">
        {below}
        <Box>
          <Text dimColor>Relay · {verdictWords(brain)}  </Text>
          {brain.offer && <Button key="relay-free-answer" label="Free answer" onPress={() => freeAnswer($, text, brain)} />}
        </Box>
        <Text dimColor>{verdictReason(brain)}</Text>
      </Box>
    )
  }).catch(($, e, next) => next(e))

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const p = await read($, pane)
    const { Box, Button, Text } = $.ui.resolve(e)
    const close = <Button key="relay-free-claude" label="Ask Claude instead" onPress={() => $.ui.close({ id: PANE })} />
    if (p.state === 'asking' || p.state === 'idle') {
      return (
        <Box flexDirection="column">
          <Text dimColor>Asking the free models...</Text>
          {close}
        </Box>
      )
    }
    if (p.state === 'failed') {
      return (
        <Box flexDirection="column">
          <Text>No free answer: {p.reason}</Text>
          {close}
        </Box>
      )
    }
    return (
      <Box flexDirection="column">
        <Text>{p.answer}</Text>
        <Text dimColor>From {p.provider}. Not sent to Claude.{p.marked === 'not_good' ? ' Marked not good.' : p.marked === 'copied' ? ' Copied.' : ''}</Text>
        <Box>
          <Button key="relay-free-copy" label="Copy" onPress={async (press) => {
            const done = await $.ui.copy({ text: p.answer, surface: press.surface })
            if (done.isCopied) await mark($, 'copied')
          }} />
          {close}
          <Button key="relay-free-bad" label="Not good" onPress={() => mark($, 'not_good')} />
        </Box>
      </Box>
    )
  })
}
