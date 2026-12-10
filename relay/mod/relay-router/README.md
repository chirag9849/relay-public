# relay-router

A Claude Code mod for Relay. Relay's routing hook (`relay\hooks\route_hook.py`)
classifies each typed message with plain Python (no model call, no tokens), prices the turn on each Claude
model (`relay\turn_cost.py`), and writes its pick to `relay\data\turn_model\<session id>.json`. This mod applies
the pick before any model request is made:

- **Never asks in the chat (owner, 4 Dec 2026).** "Anything that is shown in chat, in Claude chat, that is
  something to be removed. A person can choose what they want to do." Relay's choices live in the Relay chip
  (the draggable desk helper box in the desktop app, and the claude.ai extension chip): the model x effort table,
  a Fable pick as a highlight, the stay-or-switch cost note, and the switch itself on his click. In the default
  "ask" mode this mod keeps his own model and effort and, when Relay's pick differs, shows one quiet status line,
  e.g. "Relay: Fable, high effort suggested · pick it in the Relay box"; nothing when they agree. In "mode
  decider" (and "mode free", which now means the same) it switches without asking, and only down from his model.
  In "mode claude" it never switches.
- **Only when it saves.** A switch that would cost more than staying (a long chat must be written into the new
  model's cache) is skipped, and so is one that would make Claude re-read a warm chat without winning it back
  (it stays on his model; no stay-or-switch question).
- **Lean answers (automatic modes).** A simple, self-contained message is answered with one `$.model.complete` call holding only
  his message and his style rules (`relay\context\style.md`), about 600 tokens instead of Claude Code's 100,000.
  If the model replies `RELAY_NEEDS_FULL`, the turn runs normally on that model.
- **Learning.** No rating question (rule 109): after a turn the status line says to send "bad" if he did not
  like the answer. Automatic stays are written to `relay\data\mod_events\` for the hook's log.

Subagents and turns with no typed text are never touched; a pick older than two minutes is ignored. The status
line shows "Relay: Haiku, medium effort" or "Relay: Haiku, lean answer" when an automatic mode switched. Turn it off by removing its folder from
`CLAUDE_CODE_PLUGIN_DIRS` in `~/.claude/settings.json`, or with `"switch_models": false` under `learning` in
Relay's `config.json`.
