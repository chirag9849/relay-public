import { expect, test } from 'claude-code/testing'
import type { SessionMessage } from 'claude-code'
import {
  COMPACT_INSTRUCTIONS, KEEP_PROMPTS, MIN_STALE, SUMMARY_WORDS_AT, TRIM_AT,
  buildInstructions, checkSummary, parseCommand, planCompaction, shouldCompactAtPromptStart, trimMessages,
} from './trim'

const big = (n: number, ch = 'x'): string => ch.repeat(n)

function prompt(text: string): SessionMessage {
  return { role: 'user', text, toolUses: [], handle: `h-${text}` }
}
function call(id: string, tool: string, input: Record<string, unknown>, said = ''): SessionMessage {
  return { role: 'assistant', text: said, toolUses: [{ tool_use_id: id, tool, input, text: 'outcome' }], handle: `h-${id}` }
}
function result(id: string, text: string): SessionMessage {
  return { role: 'user', text: '', toolUses: [], toolResults: [{ tool_use_id: id, text, isError: false }], handle: `r-${id}` }
}

// prompts p1..p4; p1 and p2 are old with a big read, a big write and a screenshot; p3 and p4 are the last two
function convo(huge = 0): SessionMessage[] {
  return [
    prompt('p1 please read the file'),
    call('a', 'Read', { file_path: 'relay/learning.py' }, 'Reading it now.'),
    result('a', big(40000, 'a\n')),
    call('b', 'Write', { file_path: 'out.py', content: big(30000) }, 'Writing out.py.'),
    result('b', 'File created'),
    call('c', 'mcp__Claude_Browser__computer', { action: 'screenshot' }, 'Looking.'),
    result('c', '[image]'),
    { role: 'assistant', text: 'Done with p1.', toolUses: [], handle: 'h-d1' },
    prompt('p2 now do more'),
    call('d', 'Bash', { command: 'ls -la' }, 'Listing.'),
    result('d', big(5000, 'l\n')),
    { role: 'assistant', text: 'Done with p2.', toolUses: [], handle: 'h-d2' },
    prompt('p3 and then this'),
    call('e', 'Read', { file_path: 'big3.txt' }, 'Reading big3.'),
    result('e', big(4000 + huge, 'e\n')),
    { role: 'assistant', text: 'Done with p3.', toolUses: [], handle: 'h-d3' },
    prompt('p4 the current one'),
    call('f', 'Read', { file_path: 'big4.txt' }, 'Reading big4.'),
    result('f', big(4000 + huge, 'f\n')),
  ]
}

test('keeps_every_text_block', () => {
  const src = convo()
  const r = trimMessages(src, KEEP_PROMPTS)
  expect(r.messages.length).toBe(src.length)
  for (let i = 0; i < src.length; i++) {
    expect(r.messages[i].text).toBe(src[i].text)
    expect(r.messages[i].role).toBe(src[i].role)
  }
  expect(r.freedTokens).toBeGreaterThan(25000)
  expect(r.wordTokens).toBeGreaterThan(0)
})

test('stubs_old_tool_results_and_images', () => {
  const r = trimMessages(convo(), KEEP_PROMPTS)
  const read = r.messages[2].toolResults![0].text
  expect(read.startsWith('[output of Read relay/learning.py, ')).toBe(true)
  expect(read.includes('lines: removed, read it again if needed]')).toBe(true)
  // a tiny screenshot result is stubbed by its tool name, since a picture may sit inside it
  expect(r.messages[6].toolResults![0].text.includes('image or output of mcp__Claude_Browser__computer')).toBe(true)
  // the Write body in the tool call is stubbed, the path stays
  const w = r.messages[3].toolUses[0]
  expect(w.input.file_path).toBe('out.py')
  expect(String(w.input.content).includes('removed')).toBe(true)
  expect(w.result).toBeUndefined()
  // a small old result stays as it was (and keeps its engine handle)
  expect(r.messages[0].handle).toBe('h-p1 please read the file')
  // stubbing twice changes nothing more
  const again = trimMessages(r.messages, KEEP_PROMPTS)
  expect(again.freedTokens).toBe(0)
})

test('keeps_current_prompt_even_if_huge', () => {
  // 500k tokens of output inside the last two prompts: never trimmed
  const src = convo(2000000)
  const r = trimMessages(src, KEEP_PROMPTS)
  expect(r.messages[14]).toBe(src[14])
  expect(r.messages[18]).toBe(src[18])
  expect(r.messages[14].toolResults![0].text.length).toBeGreaterThan(1000000)
  // and a context made only of the current work is not compacted at the start of a prompt
  const only = [prompt('p1 one'), call('z', 'Read', { file_path: 'huge' }), result('z', big(2000000, 'z\n'))]
  const d = shouldCompactAtPromptStart(900000, only)
  expect(d.compact).toBe(false)
})

test('keeps_tool_pairs', () => {
  const r = trimMessages(convo(), KEEP_PROMPTS)
  const useIds = r.messages.flatMap(m => m.toolUses.map(u => u.tool_use_id)).sort()
  const resIds = r.messages.flatMap(m => (m.toolResults ?? []).map(x => x.tool_use_id)).sort()
  expect(useIds).toEqual(resIds)
  // engine handles stay on every message nothing changed in
  const src = convo()
  r.messages.forEach((m, i) => {
    if (m === src[i]) expect(m.handle).toBe(src[i].handle)
  })
  expect(r.messages[0].handle).toBe('h-p1 please read the file')
  expect(r.messages[2].handle).toBeUndefined()
})

test('adds_instructions_when_trim_not_enough', () => {
  // old tool data under MIN_STALE: a summary with our instructions, not a trim
  const few = [prompt('a'), call('a', 'Read', { file_path: 'f' }), result('a', big(8000)), prompt('b'), prompt('c'), prompt('d')]
  expect(planCompaction(few).kind).toBe('summary')
  // old tool data over MIN_STALE but the words themselves over SUMMARY_WORDS_AT: also a summary
  const wordy = [
    prompt(big(SUMMARY_WORDS_AT * 4 + 400, 'w')), call('a', 'Read', { file_path: 'f' }), result('a', big(MIN_STALE * 4 + 400)),
    prompt('b'), prompt('c'),
  ]
  expect(planCompaction(wordy).kind).toBe('summary')
  const i = buildInstructions('keep the plan')
  expect(i.startsWith(COMPACT_INSTRUCTIONS)).toBe(true)
  expect(i.endsWith('keep the plan')).toBe(true)
  expect(buildInstructions(undefined)).toBe(COMPACT_INSTRUCTIONS)
  for (const h of ['Task and goal', 'Current state', 'Files changed', 'Key facts', 'Waiting on him', 'Do not redo']) {
    expect(COMPACT_INSTRUCTIONS.includes(h)).toBe(true)
  }
  expect(COMPACT_INSTRUCTIONS.includes('1,500 words')).toBe(true)
  expect(checkSummary(COMPACT_INSTRUCTIONS).ok).toBe(true)
  expect(checkSummary('just prose').ok).toBe(false)
})

test('no_compact_below_threshold', () => {
  const src = convo()
  expect(shouldCompactAtPromptStart(TRIM_AT, src).compact).toBe(false)
  expect(shouldCompactAtPromptStart(undefined, src).compact).toBe(false)
  // above the threshold with enough old tool data: trim
  const old = [prompt('p1'), call('a', 'Read', { file_path: 'f' }), result('a', big(MIN_STALE * 4 + 400)), prompt('p2'), prompt('p3')]
  expect(shouldCompactAtPromptStart(TRIM_AT + 1, old)).toEqual({ compact: true, why: 'trim' })
  // above the threshold but nothing old to free: left alone
  expect(shouldCompactAtPromptStart(TRIM_AT + 1, [prompt('p1'), prompt('p2')]).compact).toBe(false)
})

test('typed_commands', () => {
  expect(parseCommand('relay compact off')).toBe('off')
  expect(parseCommand('  Relay compact NOW.')).toBe('now')
  expect(parseCommand('relay compact on')).toBe('on')
  expect(parseCommand('please relay compact off now')).toBe(null)
})
