import type { SessionMessage } from 'claude-code'

// Trim-first compaction (Relay v3, spec section A). Pure functions only: no engine calls, so they are tested
// without a session. register.ts wires them to the start of each prompt and to the session.compact event.
//
// Measured on his own sessions, his and Claude's words are about 7% of what is re-read; the rest is tool data
// that is already on disk (tool outputs, written file contents, screenshots). So a trim REMOVES ONLY THAT, with
// no model call, and keeps every word. It runs only between prompts. A summary is the fallback for when the
// words alone are huge, and what the engine's own (threshold or manual) compactions get.

// ---- the numbers to tune (replay report 27 Nov: trim_report_2026-11-27.md); change them here and nowhere else ----
export const TRIM_AT = 200000          // at the start of a prompt, compact when the context is over this many tokens
export const MIN_STALE = 120000        // ... and old tool data is at least this big, so a trim always frees a lot
export const KEEP_PROMPTS = 2          // the last this-many prompts keep everything they brought in
export const SUMMARY_WORDS_AT = 150000 // only when the words themselves pass this does a summary run
export const ENGINE_WINDOW = 300000    // settings.json autoCompactWindow (engine-triggered compactions: summary)
export const BIG_INPUT = 2000          // a tool call's input field longer than this many characters is stubbed
export const MIN_RESULT = 300          // a tool output shorter than this many characters is not worth a stub

export const REMOVED = ': removed, '

// Spec A2: what a summary keeps, when one is needed.
export const COMPACT_INSTRUCTIONS = `Write a handover note of at most 1,500 words with exactly these headings:
## Task and goal
His words for the task and what he wants at the end.
## His rules and decisions from this chat
Short verbatim quotes. A rule already in RULES.md is named by its number only.
## Current state
What is done and verified, what is in progress, and the next step.
## Files changed
Path and one line each.
## Key facts
Numbers, ids, commands, settings and open errors, exactly as written.
## Waiting on him
What he still has to answer or do.
## Do not redo
Failed approaches, one line each.

Leave out: tool outputs and file contents (they can be read again from disk), solved debugging, old drafts,
repeated status and chit-chat. After the compaction the project rule makes Claude re-read RULES.md and
PROGRESS.md, which are short.`

export const SUMMARY_HEADINGS = [
  'Task and goal',
  'His rules and decisions',
  'Current state',
  'Files changed',
  'Key facts',
  'Waiting on him',
  'Do not redo',
]

export function buildInstructions(existing?: string): string {
  return existing && existing.trim() ? `${COMPACT_INSTRUCTIONS}\n\nAlso, as he asked: ${existing}` : COMPACT_INSTRUCTIONS
}

export function words(s: string): number {
  const t = s.trim()
  return t ? t.split(/\s+/).length : 0
}

function isPrompt(m: SessionMessage): boolean {
  return m.role === 'user' && !(m.toolResults && m.toolResults.length > 0) && m.text.trim() !== ''
}

// A tool result that may hold a picture the transcript rows cannot show (a screenshot, an image file).
const IMAGE_TOOL = /screenshot|zoom|computer|browser|chrome|capture|image|snapshot/i
const IMAGE_FILE = /\.(png|jpe?g|gif|webp|bmp|ico)\b/i

type Use = { tool: string; input: Record<string, unknown> }

export function target(input: Record<string, unknown>): string {
  const pick = (k: string): string | undefined => (typeof input[k] === 'string' ? (input[k] as string) : undefined)
  const t = pick('file_path') ?? pick('path') ?? pick('notebook_path') ?? pick('url') ?? pick('pattern') ??
    pick('query') ?? pick('command') ?? pick('description') ?? pick('action') ?? pick('prompt') ?? ''
  const one = t.split('\n')[0].trim()
  return one.length > 70 ? `${one.slice(0, 67)}...` : one
}

function isStub(text: string): boolean {
  return text.length < 400 && text.includes(REMOVED)
}

function resultStub(tool: string, input: Record<string, unknown>, text: string, image: boolean): string {
  const where = target(input)
  const name = where ? `${tool} ${where}` : tool
  if (image) return `[image or output of ${name}${REMOVED}take it again if needed]`
  return `[output of ${name}, ${text.split('\n').length} lines${REMOVED}read it again if needed]`
}

function inputStub(tool: string, key: string, len: number, where: string): string {
  const name = where ? `${tool} ${where}` : tool
  return `[${len} characters of ${key} in ${name}${REMOVED}it is on disk or in the command's effect]`
}

export type TrimResult = { messages: SessionMessage[]; freedTokens: number; wordTokens: number }

// Keeps every text block of every message. Replaces, in messages from before the last `keepPrompts` prompts: tool
// outputs (and images) with a one-line stub, and tool-call input fields over BIG_INPUT characters with a stub.
// tool_use ids are kept, so every call still has its result. A message nothing changes in is returned as it
// came, with the engine's handle; a changed one is rebuilt (the engine then reads it from its role, text and tool
// blocks).
export function trimMessages(messages: readonly SessionMessage[], keepPrompts: number): TrimResult {
  const uses = new Map<string, Use>()
  for (const m of messages) {
    for (const u of m.toolUses ?? []) uses.set(u.tool_use_id, { tool: u.tool, input: u.input ?? {} })
  }
  // Everything from the keepPrompts-th prompt from the end stays whole; fewer prompts than that: nothing is old.
  let cut = 0
  if (keepPrompts > 0) {
    let seen = 0
    for (let i = messages.length - 1; i >= 0; i--) {
      if (isPrompt(messages[i]) && ++seen === keepPrompts) {
        cut = i
        break
      }
    }
  } else {
    cut = messages.length
  }

  let freedChars = 0
  let wordChars = 0
  const out: SessionMessage[] = messages.map((m, i) => {
    wordChars += m.text.length
    if (i >= cut) return m
    let changed = false
    let toolUses = m.toolUses
    let toolResults = m.toolResults
    if (m.toolResults && m.toolResults.length > 0) {
      toolResults = m.toolResults.map(r => {
        const u = uses.get(r.tool_use_id)
        const tool = u?.tool ?? 'tool'
        const input = u?.input ?? {}
        const image = IMAGE_TOOL.test(tool) || (tool === 'Read' && IMAGE_FILE.test(target(input)))
        const big = r.text.length >= MIN_RESULT
        if ((!big && !image) || isStub(r.text)) return r
        const stub = resultStub(tool, input, r.text, image && !big)
        // an image result is stubbed even when its text is tiny: the picture inside cannot be measured
        if (stub.length >= r.text.length && !image) return r
        freedChars += Math.max(0, r.text.length - stub.length)
        changed = true
        return { tool_use_id: r.tool_use_id, text: stub, isError: r.isError }
      })
    }
    if (m.toolUses && m.toolUses.length > 0) {
      toolUses = m.toolUses.map(u => {
        const input = u.input ?? {}
        let inputChanged = false
        const next: Record<string, unknown> = {}
        for (const [k, v] of Object.entries(input)) {
          const len = typeof v === 'string' ? v.length : v === null || typeof v !== 'object' ? 0 : JSON.stringify(v).length
          if (len > BIG_INPUT) {
            const stub = inputStub(u.tool, k, len, target(input))
            next[k] = stub
            freedChars += len - stub.length
            inputChanged = true
          } else {
            next[k] = v
          }
        }
        if (!inputChanged) return u
        changed = true
        // the stored outcome would only repeat the removed material
        return { tool_use_id: u.tool_use_id, tool: u.tool, input: next }
      })
    }
    if (!changed) return m
    const rebuilt: SessionMessage = { role: m.role, text: m.text, toolUses: toolUses ?? [] }
    if (toolResults) rebuilt.toolResults = toolResults
    return rebuilt
  })
  return { messages: out, freedTokens: Math.ceil(freedChars / 4), wordTokens: Math.ceil(wordChars / 4) }
}

export type Plan =
  | { kind: 'trim'; result: TrimResult }
  | { kind: 'summary'; wordTokens: number; freedTokens: number }

// What a between-prompts compaction does: trim when that frees at least MIN_STALE and the words are under
// SUMMARY_WORDS_AT, else a summary with the short structured instructions.
export function planCompaction(messages: readonly SessionMessage[], keepPrompts: number = KEEP_PROMPTS): Plan {
  const result = trimMessages(messages, keepPrompts)
  if (result.freedTokens >= MIN_STALE && result.wordTokens < SUMMARY_WORDS_AT) return { kind: 'trim', result }
  return { kind: 'summary', wordTokens: result.wordTokens, freedTokens: result.freedTokens }
}

// At the start of a prompt: compact only when the context is over TRIM_AT AND it would do real good (a trim that
// frees a lot, or words so many only a summary helps). A big context made of the current work is left alone.
export function shouldCompactAtPromptStart(
  contextTokens: number | undefined,
  messages: readonly SessionMessage[],
  keepPrompts: number = KEEP_PROMPTS,
): { compact: boolean; why: 'trim' | 'summary' | 'none' } {
  if (contextTokens === undefined || contextTokens <= TRIM_AT) return { compact: false, why: 'none' }
  const plan = planCompaction(messages, keepPrompts)
  if (plan.kind === 'trim') return { compact: true, why: 'trim' }
  if (plan.wordTokens >= SUMMARY_WORDS_AT) return { compact: true, why: 'summary' }
  return { compact: false, why: 'none' }
}

export function kilo(n: number): string {
  return `${Math.round(n / 1000)}k`
}

export function statusText(before: number, after: number): string {
  return `Relay: trimmed ${kilo(before)} to ${kilo(after)}, nothing said was removed`
}

// Spec A3: a summary must carry the headings and stay under 2,500 words.
export function checkSummary(text: string): { ok: boolean; words: number; missing: string[] } {
  const missing = SUMMARY_HEADINGS.filter(h => !text.toLowerCase().includes(h.toLowerCase()))
  const w = words(text)
  return { ok: missing.length === 0 && w <= 2500, words: w, missing }
}

// "relay compact off" / "on" / "now" typed as a whole prompt.
export function parseCommand(text: string): 'off' | 'on' | 'now' | null {
  const m = /^\s*relay compact (off|on|now)\s*[.!]?\s*$/i.exec(text)
  return m ? (m[1].toLowerCase() as 'off' | 'on' | 'now') : null
}
