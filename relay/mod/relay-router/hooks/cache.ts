// Rule 108: a switch that makes Claude re-read a cached chat is weighed first. Only when Relay's hook
// spotted a warm cache for the chat's current model (turn_cost.switch_cache, passed as `cache` in the turn plan);
// a chat with no spotted cache works as before. A switch that wins its re-read back within a few messages is
// marked 'note', one that does not is marked 'ask'. A lean answer never touches the chat's cache.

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

// The figures for moving from `cur` to `want`, or null when no cache was spotted for `cur` or the move
// re-reads nothing (lean answer, same model, target already warm).
export function cacheFor(info: CacheInfo | undefined, cur: string, want: string, lean: boolean): CacheTarget | null {
  if (lean || !info || info.from !== cur || want === cur) return null
  const t = info.to?.[want]
  return t ? { ...t, from: cur } : null
}

// What to do about the cache for a switch from `cur` to `want`: nothing (no cache spotted, or no re-read),
// 'note' (it pays back within a few messages), or 'ask' (it does not).
export function cacheGate(info: CacheInfo | undefined, cur: string, want: string | null | undefined,
                          lean: boolean): { kind: 'none' } | { kind: 'note' | 'ask'; e: CacheTarget } {
  const e = want ? cacheFor(info, cur, want, lean) : null
  if (!e || e.extra_rs <= 0) return { kind: 'none' }
  return { kind: e.worth ? 'note' : 'ask', e }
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

// What goes into the mod event for his choice.
export function cacheEvent(choice: string, cur: string, want: string, e: CacheTarget, task?: number,
                           where = 'ask'): Record<string, unknown> {
  return { event: `cache_${choice}`, current: cur, model: want, task, where, extra_rs: e.extra_rs,
    stay_rs: e.stay_rs, switch_rs: e.switch_rs, payback: e.payback }
}
