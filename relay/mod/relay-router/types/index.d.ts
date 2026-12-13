// The relay-router mod's state, as the engine's contract asks (rule 237, 13 Dec 2026: the Code tab's Free answer).
// RelayRouterFreeBand: the free brain's word on the draft. RelayRouterFreePane: the Free answer pane.
export type RelayRouterFreeBrain = {
  verdict: 'free' | 'part' | 'claude'
  kind: string
  reason: string
  pieces: number
  contextNeeded: boolean
  private: boolean
  offer: boolean
}
export type RelayRouterFreeBand = { text: string; brain: RelayRouterFreeBrain | null }
export type RelayRouterFreePane = {
  state: 'idle' | 'asking' | 'done' | 'failed'
  answer: string
  provider: string
  id: number | null
  reason: string
  marked: '' | 'copied' | 'not_good'
}

declare module 'claude-code' {
  interface PluginState {
    'relay-router': { freeBand: Shaped<RelayRouterFreeBand>; freePane: Shaped<RelayRouterFreePane> }
  }
}
