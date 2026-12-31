// Free answer in the Code tab (rule 237, the standing yes of 13 Dec 2026): the pure parts, no engine calls, so the
// tests can check every rule without a session. free.tsx does the reading, the asking and the drawing.
//
// What it never does: it never types into the box, never sends the message, never presses Enter, and never answers
// in Claude's place. The free answer is shown in a pane of its own; Claude still answers whatever is sent.

export const VERDICTS = ['free', 'part', 'claude'] as const
export type Verdict = (typeof VERDICTS)[number]
export type Brain = {
  verdict: Verdict
  kind: string
  reason: string
  pieces: number
  contextNeeded: boolean
  private: boolean
  offer: boolean
}
export type Switch = { enabled: boolean; port: number; maxChars: number }
export type Turn = { role: 'user' | 'assistant'; text: string }
export type Answer =
  | { ok: true; answer: string; provider: string; id: number | null; kind: string }
  | { ok: false; reason: string }

export const TURNS_MAX = 6          // the last visible turns that may go with a question, as on claude.ai
export const TURN_CHARS = 2000      // each cut to this
export const MIN_CHARS = 12         // a shorter draft is not worth a question
export const DEFAULT_PORT = 8765
export const DEFAULT_MAX_CHARS = 12000

function plain(s: unknown, max: number): string {
  return typeof s === 'string' ? s.replace(/[–—]/g, ', ').replace(/\s+/g, ' ').trim().slice(0, max) : ''
}

// The switch is Relay's own: free_answer.enabled in config.json. Friend packs and the public copy carry it false, so
// there the band, the command and the pane do nothing at all. Anything unreadable counts as off.
// A friend's pack (13 Dec 2026) also passes its data/free_models.json: {"on": true} there is the friend's own yes to
// free models (made at install or in the Relay window). Relay's server still checks that a free key is present.
export function readSwitch(configText: string | null | undefined, optInText?: string | null): Switch {
  const off: Switch = { enabled: false, port: DEFAULT_PORT, maxChars: DEFAULT_MAX_CHARS }
  if (!configText) return off
  let optedIn = false
  try {
    const o = optInText ? (JSON.parse(optInText) as Record<string, unknown>) : null
    optedIn = o?.on === true
  } catch {
    optedIn = false
  }
  try {
    const cfg = JSON.parse(configText) as Record<string, unknown>
    const fa = cfg?.free_answer as Record<string, unknown> | undefined
    const p = (cfg?.server as Record<string, unknown> | undefined)?.port
    const port = Number.isInteger(p) && (p as number) > 0 && (p as number) < 65536 ? (p as number) : DEFAULT_PORT
    const maxChars = Number.isInteger(fa?.max_chars) && (fa!.max_chars as number) > 0
      ? (fa!.max_chars as number) : DEFAULT_MAX_CHARS
    return { enabled: fa?.enabled === true || optedIn, port, maxChars }
  } catch {
    return off
  }
}

// A draft worth asking about: not empty, not a slash command, not too short, not over the size free models take.
export function worthAsking(text: string, sw: Switch): boolean {
  const t = (text ?? '').trim()
  if (!sw.enabled || t.length < MIN_CHARS || t.length > sw.maxChars) return false
  return !t.startsWith('/') && !t.startsWith('!') && !t.startsWith('#')
}

// The brain's answer (POST /free_brain), checked field by field. Anything off shape is null: no band.
export function normalizeBrain(raw: unknown): Brain | null {
  if (!raw || typeof raw !== 'object') return null
  const b = raw as Record<string, unknown>
  if (!VERDICTS.includes(b.verdict as Verdict)) return null
  const verdict = b.verdict as Verdict
  const priv = b.private === true
  return {
    verdict,
    kind: plain(b.kind, 40),
    reason: plain(b.reason, 200),
    pieces: Array.isArray(b.pieces) ? b.pieces.length : 0,
    contextNeeded: b.context_needed === true,
    private: priv,
    offer: b.offer === true && verdict === 'free' && !priv,
  }
}

// The band's words, as the chips say them.
export function verdictWords(br: Brain): string {
  if (br.verdict === 'free') return 'Free: could go to free models'
  if (br.verdict === 'part') {
    return br.pieces > 0 ? `Part: ${br.pieces} ${br.pieces === 1 ? 'piece' : 'pieces'} can go free`
      : 'Part: some of it can go free'
  }
  return 'Claude'
}

// The quiet reason under the verdict. Private wins over anything else the brain said.
export function verdictReason(br: Brain): string {
  if (br.private) return 'It holds private details, which stay on this PC.'
  if (br.reason) return br.reason
  if (br.verdict === 'free') return 'A free model can answer this.'
  if (br.verdict === 'part') return 'Claude answers the rest.'
  return 'Claude should answer this one.'
}

// The last visible turns of this chat, oldest first, from $.session.messages(): his typed text and Claude's
// words only, never tool calls or their output. Sent only when the brain says context is needed and the
// message is not private.
export function priorTurns(messages: unknown): Turn[] {
  const out: Turn[] = []
  for (const m of Array.isArray(messages) ? messages : []) {
    if (!m || typeof m !== 'object') continue
    const role = (m as { role?: unknown }).role
    const text = (m as { text?: unknown }).text
    if ((role !== 'user' && role !== 'assistant') || typeof text !== 'string') continue
    const t = text.trim()
    if (!t || /^<(task-notification|system-reminder|command-name|local-command)/.test(t)) continue
    out.push({ role, text: t.slice(0, TURN_CHARS) })
  }
  return out.slice(-TURNS_MAX)
}

// What the /free command answers: its own words when he typed some ("/free rewrite this ..."), else the draft.
export function freeText(args: string | undefined, draft: string | undefined): string {
  const a = (args ?? '').trim()
  return a || (draft ?? '').trim()
}

// POST /free_answer's reply, read for the pane. Never throws.
export function readAnswer(status: number, text: string): Answer {
  if (status !== 200) {
    // Relay's own refusal (paused, not activated, a caller it does not know) says why in "error".
    let why = ''
    try { why = plain((JSON.parse(text) as Record<string, unknown>)?.error, 200) } catch { /* no body */ }
    return { ok: false, reason: why || (status === 403 ? 'Relay refused the request.' : `Relay answered ${status}.`) }
  }
  try {
    const b = JSON.parse(text) as Record<string, unknown>
    if (b?.ok === true && typeof b.answer === 'string' && b.answer.trim()) {
      return {
        ok: true,
        answer: b.answer,
        provider: plain(b.provider, 40) || 'a free model',
        id: Number.isInteger(b.id) ? (b.id as number) : null,
        kind: plain(b.kind, 40),
      }
    }
    return { ok: false, reason: plain(b?.reason, 200) || 'No free answer this time.' }
  } catch {
    return { ok: false, reason: 'Relay sent an answer that could not be read.' }
  }
}

// The body of POST /free_answer from the Code tab. Turns go only when the brain asked for them and nothing is private.
// `first` is true only when the chat has no earlier message.
export function answerBody(text: string, brain: Brain | null, turns: Turn[], first: boolean): Record<string, unknown> {
  const body: Record<string, unknown> = { op: 'answer', text, pasted: '', first, surface: 'code' }
  if (brain?.contextNeeded && !brain.private && turns.length) body.prior_turns = turns
  return body
}
