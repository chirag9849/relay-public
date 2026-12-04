import type { SessionMessage } from 'claude-code'
import { COMPACT_INSTRUCTIONS, SUMMARY_HEADINGS, target, words } from './trim'

// A long break: the first message after it makes Claude re-read the whole chat at full price. So a big chat restarts
// from a note instead: fuller than a summary (about double), far less than the chat, with the last two exchanges word
// for word. Sonnet writes it from the words and short tool lines, so the cold chat itself is not re-read. Pure
// functions only; register.ts asks for the note and compacts. Any problem leaves the chat exactly as it is.
export const IDLE_MS = 65 * 60 * 1000   // Claude's cache of a chat lasts an hour
export const MIN_CONTEXT = 100000       // smaller chats are cheap to re-read
export const MIN_FREED = 30000          // ... and the restart must free at least this many tokens
export const KEEP_EXCHANGES = 2         // the last this-many prompts and the replies stay word for word
export const NOTE_TOKENS = 8000         // what the note is expected to take at most
const MAX_SOURCE = 400000               // characters handed to the model that writes the note
const MAX_TAIL = 60000                  // characters of the last exchanges
const SNIPPET = 300                     // characters of a tool output that the note's writer sees

export const COLD_INSTRUCTIONS = COMPACT_INSTRUCTIONS
  .replace('of at most 1,500 words', 'of 1,500 to 3,000 words')
  .replace(/\nLeave out:[\s\S]*$/, `
The note replaces a long chat after a break, so write it fuller than a summary. Keep every open request, every decision
with its reason, every promise, what was tried and how it ended, and exact paths, commands, ids, numbers and errors.
Leave out tool outputs, file contents, old drafts, repeated status and chit-chat. Write only what the chat says; where
the chat does not settle something, say so. Start at once with the first heading.`)

function size(m: SessionMessage): number {
  let n = m.text.length
  for (const u of m.toolUses ?? []) n += JSON.stringify(u.input ?? {}).length
  for (const r of m.toolResults ?? []) n += r.text.length
  return n
}

type ApiBlock = { type: string; [field: string]: unknown }

function blockText(content: unknown): string {
  if (typeof content === 'string') return content
  if (!Array.isArray(content)) return ''
  return content.map(b => (b && b.type === 'text' ? String(b.text ?? '') : '')).filter(Boolean).join('\n')
}

// What the next request is built from, in the shape the rest of this file reads. The engine's plain list leaves out
// what came in by other ways than typing (messages from other sessions, notices), so the full one is read instead.
export function fromApi(messages: readonly { role: 'user' | 'assistant'; content: ApiBlock[] }[]): SessionMessage[] {
  return messages.map(m => {
    const of = (type: string) => m.content.filter(b => b.type === type)
    return {
      role: m.role,
      text: blockText(of('text')).replace(/<system-reminder>[\s\S]*?<\/system-reminder>/g, '').trim(),
      toolUses: of('tool_use').map(b => ({ tool_use_id: String(b.id), tool: String(b.name), input: b.input ?? {} })),
      toolResults: of('tool_result').map(b => ({ tool_use_id: String(b.tool_use_id), text: blockText(b.content), isError: b.is_error === true })),
    } as unknown as SessionMessage
  })
}

function isPrompt(m: SessionMessage): boolean {
  return m.role === 'user' && !(m.toolResults && m.toolResults.length > 0) && m.text.trim() !== '' &&
    !/^(Stop hook feedback|\[SYSTEM NOTIFICATION|<task-notification)/.test(m.text)
}

function snippet(text: string, max: number): string {
  const t = text.trim()
  return t.length <= max ? t : `${t.slice(0, max)} [cut, ${t.split('\n').length} lines]`
}

// The chat as plain text: every word, one line per tool call, and the start of each tool output (0 = none).
export function render(messages: readonly SessionMessage[], output: number): string {
  const out: string[] = []
  for (const m of messages) {
    if (m.text.trim()) out.push(`${m.role === 'user' ? 'USER' : 'CLAUDE'}: ${m.text.trim()}`)
    for (const u of m.toolUses ?? []) out.push(`[tool ${u.tool} ${target(u.input ?? {})}]`)
    if (output > 0) {
      for (const r of m.toolResults ?? []) if (r.text.trim()) out.push(`[output: ${snippet(r.text, output)}]`)
    }
  }
  return out.join('\n\n')
}

export type ColdPlan = { source: string; tail: string }

// What to send and what to keep, or null when the chat should be left as it is. The context size may not be known yet
// right after a restart. Messages from other sessions count as prompts.
export function planCold(messages: readonly SessionMessage[], idleMs: number,
                         contextTokens: number | undefined): ColdPlan | null {
  if (idleMs < IDLE_MS || (contextTokens ?? MIN_CONTEXT) < MIN_CONTEXT) return null
  let cut = messages.length
  let seen = 0
  for (let i = messages.length - 1; i >= 0; i--) {
    if (isPrompt(messages[i]) && ++seen <= KEEP_EXCHANGES) cut = i
  }
  let tail = render(messages.slice(cut), SNIPPET)
  if (tail.length > MAX_TAIL) tail = `[the start of this is only in the note]

${tail.slice(-MAX_TAIL)}`
  const total = messages.reduce((n, m) => n + size(m), 0)
  if (total / 4 - tail.length / 4 - NOTE_TOKENS < MIN_FREED) return null
  let source = render(messages, SNIPPET)
  if (source.length > MAX_SOURCE) source = render(messages, 0)
  return source.length > MAX_SOURCE ? null : { source, tail }
}

export function checkNote(text: string): boolean {
  const w = words(text)
  return w >= 250 && w <= 4500 && SUMMARY_HEADINGS.every(h => text.toLowerCase().includes(h.toLowerCase()))
}

export function coldMessage(note: string, tail: string, sid: string): SessionMessage {
  return { role: 'user', toolUses: [], text: `This chat continues after a long break. To save cost, what came before is replaced by the note below, and the last
exchanges follow word for word. Files, tool outputs and skills read before the break are not in it: read or load
again what you need. If an exact detail is missing, the full transcript is ${sid}.jsonl in this project's folder under
~/.claude/projects. Carry on from here without mentioning the note.

${note.trim()}

# The last exchanges, word for word

${tail}` }
}
