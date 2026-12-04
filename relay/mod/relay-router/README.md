# relay-router

A Claude Code mod for Relay. Relay's routing hook (`relay\hooks\route_hook.py`)
classifies each typed message with plain Python (no model call, no tokens), prices the turn on each Claude
model (`relay\turn_cost.py`), and writes its pick to `relay\data\turn_model\<session id>.json`. This mod applies
the pick before any model request is made:

- **Ask first (the default mode).** When Relay's pick differs from his model, the app's own question dialog
  lists Haiku, Sonnet and Opus, each with how sure Relay is that it does the task well, the effort it would use
  and the cost, Relay's pick first, plus "Relay picks for the rest of this chat". The question costs no tokens.
  His choice sets the model and the effort for every step of the turn. In "mode decider" (and "mode free",
  which now means the same) it switches without asking, and only down from his model. In "mode claude" it
  never switches.
- **Only when it saves.** A switch that would cost more than staying (a long chat must be written into the new
  model's cache) is skipped. Moving up to Opus is offered when the task needs it.
- **Lean answers.** A simple, self-contained message is answered with one `$.model.complete` call holding only
  his message and his style rules (`relay\context\style.md`), about 600 tokens instead of Claude Code's 100,000.
  If the model replies `RELAY_NEEDS_FULL`, the turn runs normally on that model.
- **Learning.** In the testing period it asks once per chat and model "How was this Haiku answer?". His answers
  and any "No" go to `relay\data\mod_events\`, and the hook records them, so Relay stops suggesting a model he
  keeps declining for that kind of task.

Subagents and turns with no typed text are never touched; a pick older than two minutes is ignored. The status
line shows "Relay: Haiku for this turn" or "Relay: Haiku, lean answer". Turn it off by removing its folder from
`CLAUDE_CODE_PLUGIN_DIRS` in `~/.claude/settings.json`, or with `"switch_models": false` under `learning` in
Relay's `config.json`.
