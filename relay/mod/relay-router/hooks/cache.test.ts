import { expect, test } from 'claude-code/testing'
import {
  cacheEvent, cacheFor, cacheGate, hasNoPlan,
} from './cache'
import type { CacheInfo, CacheTarget } from './cache'

// Figures as turn_cost.switch_cache gives them for 155,000 tokens warm on Sonnet (28 Nov 2026 prices).
const toOpus: CacheTarget = { stay_rs: 3.61, switch_rs: 113.61, steady_rs: 7.22, extra_rs: 110, payback: null, worth: false }
const toHaiku: CacheTarget = { stay_rs: 7.04, switch_rs: 14.08, steady_rs: 1.54, extra_rs: 7.04, payback: 2, worth: true }
const warmSonnet: CacheInfo = { from: 'sonnet', tokens: 155000, to: { opus: toOpus, haiku: toHaiku } }

test('messages_the_hook_skips_have_no_plan', () => {
  for (const t of ['', 'good', 'Rate: best!', 'claude better', '3', 'mode free', 'relay mode: ask', '<task-notification>x</task-notification>',
    '<system-reminder>note</system-reminder>', '<system-reminder>note</system-reminder> ok', '[SYSTEM NOTIFICATION] x'])
    expect(hasNoPlan(t)).toBe(true)
  for (const t of ['good idea, now build it', '3 ideas please', 'mode free is broken, please find out why and fix it', '<pasted_content>x</pasted_content>',
    '<system-reminder>note</system-reminder> write a poem', 'explain the sort', 'bestow'])
    expect(hasNoPlan(t)).toBe(false)
})

test('no_cache_spotted_means_no_question', async () => {
  expect(cacheGate(undefined, 'sonnet', 'opus', false).kind).toBe('none')
  expect(cacheGate({}, 'sonnet', 'opus', false).kind).toBe('none')
  // the cache belongs to another model than the one he is on now
  expect(cacheGate({ ...warmSonnet, from: 'opus' }, 'sonnet', 'opus', false).kind).toBe('none')
  // staying, a target that needs no re-read, or no target
  expect(cacheGate(warmSonnet, 'sonnet', 'sonnet', false).kind).toBe('none')
  expect(cacheGate(warmSonnet, 'sonnet', 'fable', false).kind).toBe('none')
  expect(cacheGate(warmSonnet, 'sonnet', null, false).kind).toBe('none')
})

test('lean_answer_never_reads_the_chat_cache', async () => {
  expect(cacheFor(warmSonnet, 'sonnet', 'haiku', true)).toBe(null)
  expect(cacheGate(warmSonnet, 'sonnet', 'opus', true).kind).toBe('none')
})

test('switch_that_does_not_pay_back_asks', async () => {
  const g = cacheGate(warmSonnet, 'sonnet', 'opus', false)
  expect(g.kind).toBe('ask')
})

test('switch_that_pays_back_gets_a_note_not_a_question', async () => {
  expect(cacheGate(warmSonnet, 'sonnet', 'haiku', false).kind).toBe('note')
  // a switch that is cheaper even now says nothing
  expect(cacheGate({ from: 'sonnet', to: { haiku: { ...toHaiku, extra_rs: -2 } } }, 'sonnet', 'haiku', false).kind).toBe('none')
})

test('event_records_his_choice_and_the_figures', async () => {
  const ev = cacheEvent('stay', 'sonnet', 'opus', toOpus, 42, 'ask')
  expect(ev.event).toBe('cache_stay')
  expect(ev.task).toBe(42)
  expect(ev.extra_rs).toBe(110)
  expect(ev.current).toBe('sonnet')
  expect(ev.model).toBe('opus')
})
