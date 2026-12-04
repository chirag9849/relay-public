// Rule 108: before a switch that makes Claude re-read a cached chat, ask him in one short line whether
// to stay or switch anyway. Only when Relay's hook spotted a warm cache for the chat's current model
// (turn_cost.switch_cache, passed as `cache` in the turn plan); a chat with no spotted cache works as before.
// A switch that wins its re-read back within a few messages is not discouraged: no stay/switch question,
// only a short note. A lean answer never touches the chat's cache, so it never gets the question.

export type CacheTarget = {
  stay_rs: number
  switch_rs: number
  steady_rs: number
  extra_rs: number
  payback: number | null
  worth: boolean
  from?: string        // set by cacheFor: the model the chat's cache is on
}
export type CacheInfo = { from?: string; tokens?: number; to?: Record<string, CacheTarget> }

export const SWITCH_ANYWAY = 'Switch anyway'
const NAMES: Record<string, string> = { haiku: 'Haiku', sonnet: 'Sonnet', opus: 'Opus', fable: 'Fable' }

function name(fam: string): string {
  return NAMES[fam] ?? fam
}

export function rs(x: number): string {
  return x >= 10 ? `Rs ${Math.round(x)}` : `Rs ${x.toFixed(2)}`
}

// The figures for moving from `cur` to `want`, or null when no cache was spotted for `cur` or the move
// re-reads nothing (lean answer, same model, target already warm).
export function cacheFor(info: CacheInfo | undefined, cur: string, want: string, lean: boolean): CacheTarget | null {
  if (lean || !info || info.from !== cur || want === cur) return null
  const t = info.to?.[want]
  return t ? { ...t, from: cur } : null
}

export function stayLabel(cur: string): string {
  return `Stay on ${name(cur)} for this message`
}

// The one-line question and its two choices, staying first (the default).
export function cacheQuestion(cur: string, want: string, e: CacheTarget, tokens?: number): { q: string; options: string[] } {
  const size = tokens ? ` (${tokens.toLocaleString('en-US')} tokens)` : ''
  const back = e.payback ? ` It would pay back in about ${e.payback} messages.` : ''
  const q = `Relay: should you switch? This chat's context is on ${name(cur)}. Switching to ${name(want)} makes ` +
    `Claude re-read this chat${size}, about ${rs(e.extra_rs)} more than staying on ${name(cur)} for this message (${rs(e.switch_rs)} against ${rs(e.stay_rs)}).${back} Stay or switch?`
  return { q, options: [stayLabel(cur), SWITCH_ANYWAY] }
}

// What to do about the cache for a switch from `cur` to `want`: nothing (no cache spotted, or no re-read),
// a note in the usual question (it pays back within a few messages), or the stay/switch question.
export function cacheGate(info: CacheInfo | undefined, cur: string, want: string | null | undefined,
                          lean: boolean): { kind: 'none' } | { kind: 'note' | 'ask'; e: CacheTarget } {
  const e = want ? cacheFor(info, cur, want, lean) : null
  if (!e || e.extra_rs <= 0) return { kind: 'none' }
  return { kind: e.worth ? 'note' : 'ask', e }
}

// For a switch that pays back: one short sentence added to the usual question.
export function cacheNote(want: string, e: CacheTarget): string {
  if (e.extra_rs <= 0) return ''
  const back = e.payback ? `, won back in about ${e.payback} message${e.payback === 1 ? '' : 's'}` : ''
  const on = e.from ? name(e.from) : 'your model'
  return ` Should you switch? This chat's context is on ${on}. Yes, switch to ${name(want)}: the one-time re-read ` +
    `is counted (about ${rs(e.extra_rs)} extra${back}).`
}

// Turns the router hook makes no plan for (its RATING_RE, MODE_RE and app events, route_hook.py): a plan still lying there
// from the message before must not decide them.
const RATING = /^\s*(?:rate|rating|feedback)?\s*[:=]?\s*(?:claude better|free better|both bad|excellent|terrible|perfect|great|worst|equal|wrong|best|good|nice|fine|okay|poor|same|meh|bad|ok|[1-5])\s*[.!]*\s*$/i
const MODE = /^\s*(?:\/?relay\s+)?mode\s*[:=]?\s*(?:default\s+)?(?:free|decider|claude|ask)\b/i
const APP_NOTES = /^(?:\s*<system-reminder>[\s\S]*?<\/system-reminder>)+/

export function hasNoPlan(message: string): boolean {
  const text = message.replace(APP_NOTES, '').trim()
  return !text || (text.startsWith('<') && !text.startsWith('<pasted_content')) || text.startsWith('[SYSTEM') ||
    RATING.test(text) || (text.length <= 40 && MODE.test(text))
}

export function readCacheAnswer(ans: string): 'switch' | 'stay' | 'dismissed' {
  if (ans === SWITCH_ANYWAY) return 'switch'
  if (ans.startsWith('Stay on ')) return 'stay'
  return 'dismissed' // closed, skipped ("[No preference]") or typed: stay, the default
}

// What goes into the mod event for his choice.
export function cacheEvent(choice: string, cur: string, want: string, e: CacheTarget, task?: number,
                           where = 'ask'): Record<string, unknown> {
  return { event: `cache_${choice}`, current: cur, model: want, task, where, extra_rs: e.extra_rs,
    stay_rs: e.stay_rs, switch_rs: e.switch_rs, payback: e.payback }
}
