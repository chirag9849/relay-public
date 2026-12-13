# Free model offload in a Claude Code cloud chat

Relay's `offload` tool sends small, self-contained tasks to free models (Groq, Gemini and others) instead of
Claude. On a PC the keys come from the user environment. In a cloud chat the keys are not in the container:
the session's network proxy adds them. This page says how to use offload there.

## What the cloud environment needs

- Network secrets for the providers, saved on the environment:
  - `api.groq.com` (Groq), injected as `Authorization: Bearer <key>`. Relay calls
    `https://api.groq.com/openai/v1/chat/completions`.
  - `generativelanguage.googleapis.com` (Gemini), injected as header `x-goog-api-key: <key>` with no prefix.
    With the switch below on, Relay calls Gemini's native API,
    `https://generativelanguage.googleapis.com/v1beta/models/<model>:generateContent`, and reads the model list
    from `.../v1beta/models`. The OpenAI-compatible Gemini address refuses that header (HTTP 400), so in a cloud
    chat Relay does not use it. On a PC, with a real key and no switch, Gemini is called as before.
- No key in the container, in a file or in an environment variable.

## The switch: RELAY_OFFLOAD_PROXY_KEYS

Relay counts a provider as keyed only when it can read its key. In a cloud chat it cannot, so set
`RELAY_OFFLOAD_PROXY_KEYS` for the Relay MCP server:

| Value | Providers counted as keyed (with a dummy value the proxy replaces) |
|---|---|
| `1` (or `true`, `yes`) | `groq`, `gemini`, `gemini-lite` |
| `all` | every provider in `config.json` (only if the proxy has a key for each) |
| `groq,gemini` | exactly these provider names |
| unset, `0`, `false` | none (keys as on the PC) |

A real key, when one is present, is always used first. With the switch on, Relay also opens its https calls through
the session's proxy (`HTTPS_PROXY`, a CONNECT tunnel; `NO_PROXY` is honoured), because the proxy is what adds the key. Cloudflare needs an account id in its address, so it stays
out unless that id is set. Relay still calls free models only, and the privacy gate still reads every task first.

## Project MCP config (`.mcp.json` at the repository root)

```json
{
  "mcpServers": {
    "relay": {
      "command": "python3",
      "args": ["relay/mcp_server.py"],
      "env": {"RELAY_OFFLOAD_PROXY_KEYS": "1"}
    }
  }
}
```

The server name must be `relay`, so the tool is `mcp__relay__offload` (the offload note names it so).

## Switch offload on and check it

```bash
python3 relay/relay.py offload on        # writes data/offload.json in this checkout only
RELAY_OFFLOAD_PROXY_KEYS=1 python3 relay/relay.py offload status
RELAY_OFFLOAD_PROXY_KEYS=1 python3 relay/relay.py offload test groq     # one tiny free call
RELAY_OFFLOAD_PROXY_KEYS=1 python3 relay/relay.py offload test gemini-lite
RELAY_OFFLOAD_PROXY_KEYS=1 python3 relay/relay.py offload refresh        # read the model lists once
python3 relay/relay.py offload log --days 1                             # what happened, no text
```

Then start a new chat (or restart the MCP server) so Claude sees the `offload` tool.

## Notes

- Gemini models change names. If a model answers 404 ("not found" or "no longer available"), run
  `offload refresh` and set a model the list offers in `config.json`.
- A 401 from a provider means the proxy has no secret for that host: add one, or name only the providers it has
  in `RELAY_OFFLOAD_PROXY_KEYS`.
- The log (`data/offload_log.jsonl`) holds counts, providers, models, token counts, times, statuses, verdicts and
  Relay's own refusal reasons. It never holds a task, an answer, a file or a message.
