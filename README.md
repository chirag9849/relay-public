# Relay

Relay helps you spend less on Claude. It watches the messages you send in Claude Code and suggests the cheapest Claude
model (Haiku, Sonnet or Opus) and effort level that can still do each job well.
Simple work can optionally go to a free local model (Ollama) or to free cloud models instead.

It is for people who use Claude Code a lot and want to stop running the most expensive model for everything.
"Effort" is how long Claude thinks before it answers (low, medium, high and above). A smaller model or a lower effort
costs less.

**Humanize.** One click under a Claude answer opens ChatGPT in a new browser tab, types a ready request to make that
answer sound human, and sends it. You read the result there, ask for changes if you like, and click "Use in Claude" to
bring it back. It uses your own ChatGPT account, free or paid: no API key and nothing to set up.

![The Relay chip: every Claude model at every effort, with Relay's pick outlined in gold](assets/relay-chip.png)

The chip from `relay/ext`, drawn on the repo's own test page (a stand-in for claude.ai, with a made-up message). Each
cell shows how sure Relay is that the model and effort do the task well, then a relative cost (Opus at high effort is
100). "now" marks the current setting.

How well it works, measured by the author (28 and 29 November 2026): on 204 of the author's own messages, Relay picked a
model at least as strong as needed 91.7% of the time (always choosing Opus would score 100%). Replaying one person's
Claude Code use against default Claude settings gave an estimated saving of 49%. Both are the author's estimates; your
numbers will differ.

> Status: works on Windows 10 and 11 (the author's daily setup). macOS 13 or newer: tested on GitHub's Mac test
> machines; not yet on a person's Mac, so treat it as new. Linux: there is no installer, but the steps under
> "Run from source" work (checked on Linux); nothing starts at login.

This is Relay 6.7, release v0.4.19. What changed in each release: `CHANGELOG.md`.

## New here? Two things to know

### Which model is which

- **Haiku:** small and quick, for simple questions.
- **Sonnet:** the everyday one.
- **Opus:** the strongest. It uses up your plan fastest.

You do not have to know which one to use. Relay tells you, on every message.

### What is a key?

A key is like a password that lets Relay ask Anthropic which model fits your message. It is separate from your Claude
plan. It costs a few paise (very small coins) per message, and Relay stops at Rs 300 a month. The Windows setup window
shows you step by step how to get one.

## What it needs

- **Claude Code**, installed and signed in.
- **Python 3.12 or newer.** Relay uses only Python's standard library, so there is nothing to `pip install`.
  - Windows: the installer (the setup file or the zip) accepts Python 3.11 or newer and offers to install Python with
    winget if it is missing.
  - macOS: Apple's own `/usr/bin/python3` is too old. Install Python from https://www.python.org/downloads/macos/ or run
    `brew install python@3.13`.
- **Your own Anthropic API key**, with credit on the account. Make the key at
  https://platform.claude.com/keys/api-keys ("Create key"). Add credit at https://platform.claude.com/spending/billing
  ("Buy credits", at least 5 US dollars); a new account has no free credit. Relay uses the key for one small Haiku
  question per message to pick the model. A monthly cap stops it at about Rs 300 (about US$3.40); you can change the cap in
  `relay/config.json` under `api_budget`. Without a key Relay still works, using its built-in rules only. The Windows
  installer asks for a key and tests it (the zip's README.txt calls the key required); from source you can leave it out.
- Optional: Ollama (https://ollama.com) for free local answers, and a free API key from Groq for the free cloud tier.

## What it sends, and to whom

- Your messages go only to the services you already use: Anthropic (with your key) and, if you add its key, the free
  provider Groq. The offload uses free models only; it never calls a paid model.
- Humanize, only when you click it, sends the text you chose to your own ChatGPT account (OpenAI).
- Text that looks sensitive (ID numbers, card or bank numbers, keys, phone numbers, addresses, health details) is never
  sent to the free cloud providers.
- The check (`relay/privacy.py`) is tuned for Indian formats and is a pattern check, not a guarantee: for example, a US
  Social Security number or an IBAN is not caught. Put your own names, places or words, one per line, in
  `relay/data/private_terms.txt` and they count as private too.
- Nothing is sent to the author of Relay. The shared-learning and invite features in the code are for the author's own
  friends and stay switched off without an invite.

## Install on macOS

```bash
git clone https://github.com/chirag9849/relay-public.git relay
cd relay
bash relay-pack/mac/install.sh
```

The installer asks for your API key (see "What is a key?" above). Typing is hidden, and the key is stored in your login
Keychain, not in a file. The installer then:
copies Relay to `~/Library/Application Support/Relay`, adds Relay's hooks and tools to Claude Code, starts a small
background server at login (a LaunchAgent), and builds a **Relay** app in `~/Applications` (status, pause, checks).
It never asks for your administrator password. If `/usr/local/bin` is writable it also links the `relay` command there
(otherwise into `~/.local/bin`); add `--no-link` to skip that. Run `bash relay-pack/mac/install.sh --help` for every option.
An install from source leaves out three optional extras that only the built pack carries (a CLAUDE.md section, helper
agents and skills); Relay works without them.

What macOS may show you:
- **"Background items added"**: this is Relay's server starting at login. You can switch it off in System Settings >
  General > Login Items.
- **Usually no Keychain prompt**: the installer stores the key so Relay can read it. If macOS does ask, choose
  "Always Allow" (see `relay-pack/mac/README-mac.md`).
- **"Install Relay.command cannot be opened"** if you double-click the installer from a download. The Mac installer is
  not signed by Apple, so macOS stops it. On macOS 15 and newer: **System Settings > Privacy & Security > Open Anyway**
  (on 13 and 14: right-click it and choose Open). Or run `bash install.sh` in Terminal as above.

Without git: download `RelayPack-mac-public.zip` from this repo's Releases page, double-click it, then run
`bash ~/Downloads/RelayPack-mac/install.sh` in Terminal.

Check it: `bash "$HOME/Library/Application Support/Relay/check.sh"`. Remove it:
`bash "$HOME/Library/Application Support/Relay/uninstall.sh"`. More detail: `relay-pack/mac/README-mac.md`.

## Install on Windows

**The easy way is one file, `Relay-Setup.exe`.**

1. Download `Relay-Setup.exe` from this repo's Releases page.
2. Double-click it.
3. Follow the window, one page at a time.

The window explains the three Claude models. It shows you step by step how to get an Anthropic key, and it tests the
key. It installs what is missing (Python and the other tools), and it asks you first. It ends on a large green tick with
the words "Relay is installed". No PIN or invite is needed in the public edition.

**Windows may show "Windows protected your PC".** This is because the file is not signed with a paid certificate. Click
**More info**, then **Run anyway**.

If Smart App Control is On, Windows blocks the setup and there is no "Run anyway"; install without the setup program, as
in "Run from source" below.

**The second way is the zip.** Download `RelayPack-public.zip` from the same page, unzip it and run `Install-Relay.cmd`.
It checks Python and your key, sets everything up and puts a Relay icon on the Desktop. No PIN or invite is needed: the
public pack runs in open mode. The installer scripts themselves are in `relay-pack/src/` if you want to read them first.

## Run from source (Windows, or Linux)

In `cmd` on Windows (on Linux use `python3`, `$HOME` and `/` paths), from the folder you cloned into:

1. Clone this repo.
2. Optional: copy `relay\config.local.example.json` to `relay\config.local.json` and keep only the lines you need (it
   explains each one). That file is git-ignored.
3. Put your key in the user environment variable `RELAY_ANTHROPIC_API_KEY` (System Properties > Environment Variables,
   or `setx RELAY_ANTHROPIC_API_KEY <your key>`). Relay never reads `ANTHROPIC_API_KEY`.
4. Register the hooks, the Code-tab add-on and the MCP server in Claude Code (use your own python.exe path):
   ```
   python relay-pack\src\relay_setup.py settings-add --settings "%USERPROFILE%\.claude\settings.json" --python "C:\path\to\python.exe" --relay "%CD%\relay" --backup
   python relay-pack\src\relay_setup.py mcp-add --file "%USERPROFILE%\.claude.json" --python "C:\path\to\python.exe" --relay "%CD%\relay"
   ```
5. Start the server: `cd relay` then `python server.py` (a page on http://127.0.0.1:8765; it keeps its data in
   `relay\data\`, which is git-ignored). Its chat answers only once Ollama or a free cloud key is set up.
6. The Code-tab add-on (`relay/mod/relay-router`, loaded through `CLAUDE_CODE_PLUGIN_DIRS`) has two paths at the top
   of `hooks/register.ts`, `DATA` and `STYLE`: set them to your `relay/data` folder and `relay/context/style.md`
   (forward slashes). The installers do this for you.
7. Restart Claude Code. Your next message gets a short "[Relay router]" note with its pick.

## Browser extension (claude.ai)

The extension in `relay/ext/` shows Relay's pick next to the message box on claude.ai and, only when you click, switches
the page's own model picker. It never sends a message to Claude. It needs the Relay server running (step 5 or an installer).
It may also open chatgpt.com, and uses it only when you click Humanize: there it types the request and sends it.
In Chrome, Edge or Brave: open `chrome://extensions`, switch on Developer mode, choose "Load unpacked" and pick the
`relay/ext` folder.

## Everyday use

- Use Claude Code as usual. Before a message runs, Relay adds a short note with its pick. In the desktop app's Code tab
  the add-on can ask you before switching model.
- Terminal commands: `relay status`, `relay doctor`, `relay ask "..."`, `relay stop` (stops Ollama so the graphics card
  is free). The `relay` command exists after the macOS installer or the Windows zip; from a plain clone use
  `python3 relay/relay.py status` and so on.
- A free Groq key is optional. `relay status` says where to save it on your system: a Windows user variable, the macOS
  Keychain, or an `export` line on Linux.
- Rate an answer with one word (best, good, ok, bad, worst) and Relay keeps it in its own list on your computer. Ratings do
  not change which model it picks.

## claude-mem

If you use the claude-mem plugin, `server.py` can let it save until the Claude limit is used up. It does this by editing
claude-mem's own settings and worker file and restarting its worker (`claude_mem_full.py`). This copy ships with it off (`claude_mem_full` is false in `config.json`). Set it to `true` in `config.local.json` only if you want that.

## Free model offload

Offload is off when you install Relay. It does nothing until you add at least one provider key and switch it on.
Until then no task goes anywhere new and Claude Code does not see the `offload` tool.

When it is on, Claude Code can hand small, self-contained jobs that only need compute to a free model through the MCP
tool `offload`. Examples: convert this JSON, write a regex, sort and dedupe a list, write a small helper function with
tests, translate plain text. Claude checks each answer and records a verdict. Relay learns which kinds of task the free
models do well and stops sending a kind that keeps failing.

Two privacy rules. `offload.privacy` in `relay/config.json` picks one.

- `"loose"`: names, phone numbers, email addresses and postal addresses may go to a free
  model, even one that trains on what it gets. Sensitive data never goes: API keys, passwords, one-time codes and PINs
  (also when written in number words), card numbers and CVVs, bank account numbers, IFSC codes and IBANs, government ID
  numbers (Aadhaar, PAN, passport, Social Security, National Insurance), wallet recovery phrases, health details and
  money details (salary, balances, holdings, amounts tied to a person). The loose gate runs the strict gate's own
  detectors for the secret kinds, so it is never weaker than strict on them. Encoded copies are decoded and checked too. A task still may not point at your chat or files
  ("above", "the file"), and words you list in `private_terms.txt` are refused.
- `"strict"` (the default): the tighter gate described next.

How a task is checked under `"strict"`. Every field is checked: the task, examples, context, schema, check, expected output and each
batch item. A check refuses before any call, and says why.

1. The instruction must be short and plain. It may not speak of a person (I, my, you, he, she, we and the same words
   in Hinglish and Hindi), name people or relations, or point at things outside the task ("above", "as discussed",
   "the file", "my project"). The data goes after the instruction: after a colon, on a new line, or in a fenced block.
2. Text is normalised before the check: width forms, look-alike letters, hidden characters and letter-spaced words
   are undone, and both the raw and the normalised text are checked. Encoded text (base64, hex, base32, URL
   encoding, reversed or rot13) is decoded and checked. Encoded text in the instruction is refused.
3. Never sent: names used as people, IDs (PAN, Aadhaar, passport, vehicle), card and account numbers, UPI ids, phone
   numbers in any spacing or in words, email addresses (also written with "at" and "dot"), keys and passwords,
   addresses, health, money amounts in digits or words, Drive, Docs and Gmail links, links with tokens, and file
   paths. Words you list in `private_terms.txt` in Relay's data folder are refused too.
4. The privacy scan runs after this, as a second layer.

The gate is a pattern check, not a guarantee. It also refuses dollar, euro and pound amounts, IBANs, wallet recovery
phrases and plain health statements, but it cannot know every form of private data. Hand it only work you would be
fine to paste into a public chat.

Tasks are private by default. A private task goes only to providers that do not train on it. A provider that may
train on what it gets is used only when the task says `public_ok: true` and passes a stricter check (no licence
headers, company names, internal hosts or secrets). A short task with no data block counts as public when it passes
that check.

The call and the answer. Only a fixed list of provider hosts is used, over HTTPS with certificate checks. A redirect
counts as a failure and the next provider is tried. The answer has a size limit and a total time limit; any transport
error moves on to the next provider. Control and escape characters are removed. The answer is returned between two
lines that carry a random marker, with a note that it is untrusted text from a weaker model. It is never run.

No text of a task or an answer is stored. The usage databases, the logs and `relay status` keep only the task kind,
the provider and model, token counts, time taken, the verdict, the error kind and the HTTP status. Keys are masked in
every form.

One provider: Groq (free tier; does not train on what you send). Nothing paid is ever called. Its free limits are
small: on the main model, 100 requests a day and 8,000 tokens a minute. Daily limits hold across threads and processes.
A "retry after" wait is capped at one day. Free allowances change often; the limits are in the `offload` section of
`relay/config.json`. A provider or model marked `paid`, with a monthly fee or with a price is refused before any call.

The newest free models, with no app update (`offload.catalog`, on by default). Once a day at most, Relay reads Groq's
model list and keeps the result in `data/offload_catalog.json`. The provider's `catalog` block says which models may be
used: an `allow` list (the model families, best first) and a `deny` list. Among the allowed ones the newest version and
the biggest size win. A model seen for the first time gets one tiny free test call before it is used. The pinned
`models` always come after it, so when a new model fails, is rate-limited or disappears, the next one is tried.
`relay offload refresh` reads the list now.

The answer check (`offload.answer_check`, on by default). For conversion, extraction, summaries, translation, rewrites,
error explanations and docstrings, an answer that brings in a number, a link, an email address or a name that is not in
the task is not returned as a good answer: Claude is told to do the task itself.

When every free model fails, is out of quota or is refused, the tool says so ("not offloaded ... Do it yourself") and
Claude does the task. Nothing is paid and nothing fails silently.

To switch it on:

1. Save a free Groq key (`GROQ_API_KEY`). The Relay window's Free models card, or `relay key --provider groq` on a
   Mac, guides you. Use a free-tier key only: Relay calls only free models, but a key on a paid (billed) plan could
   still be charged.
2. Run `relay offload on`. `relay offload off` stops it again.
3. Run `relay offload test`. It sends one tiny made-up task to Groq and shows what came back.
4. Restart Claude Code so the `offload` tool appears.

To see the saving: `relay offload` (calls, verdicts and estimated Claude output saved, per kind and provider),
`relay status`, the `relay_status` MCP tool, and the `offload` block in `data/daily_savings.json` (written only while
offload is on). The saving counts the Claude output tokens a free answer replaced, and never more than the expected answer size. Only answers Claude accepts count in full. A fixed answer counts half. A
rejected or unchecked answer counts nothing. Two parts are not done yet: Claude Code's helpers (subagents) get no offload hint,
and the saving is not shown on any web page.

## Remove a from-source setup

1. Take Relay out of Claude Code, with the same paths you used to add it:
   `python relay-pack/src/relay_setup.py settings-remove --settings <your settings.json> --relay <your relay folder>`
   and `python relay-pack/src/relay_setup.py mcp-remove --file <your .claude.json> --relay <your relay folder>`.
2. Stop the Relay server and run `python relay/relay.py stop` to stop Ollama.
3. Remove the browser extension, if you loaded it, then delete the folder. `relay/data` holds Relay's local databases
   and logs.

The installers have their own uninstall (`Uninstall-Relay.cmd` on Windows, `uninstall.sh` on macOS).

## Limits

- On macOS there is no chip in the Claude desktop app's Chat tab yet (that part uses Windows UI Automation). Claude Code,
  the hooks, the MCP tools and the browser extension work on both systems.
- Costs on screen are in Indian rupees for now.
- The trained router weights are not in the repository (they are made from the author's own messages). Without them Relay
  uses its rules router, which is less accurate. No public release file carries them either.

## Tests

```bash
cd relay
python3 -m unittest discover -s tests -t .
```

About 1,950 tests, with no network, in about two and a half minutes. On macOS or Linux about 75 skip themselves (Windows
only, or they need the author's private data). A few tracebacks from background threads appear while it runs; they are
expected, and the last line (`OK`) is what counts.

The macOS installer tests (`relay-pack/mac/test_mac_*.sh`, `relay-pack/mac/test_copy_relay.py`) need macOS. They run on
GitHub's Mac test machines from `.github/workflows/macos.yml` on every push to `main`.

## Where to start in the code

- `relay/relay.py`: configuration, keys, providers, the router and the `relay` command.
- `relay/hooks/route_hook.py`: the Claude Code hook that picks a model for each message.
- `relay/server.py`: the small local server (127.0.0.1:8765) the hooks, the browser extension and the chat page use.
- `relay/offload.py`: the free model offload (providers, the gate, checks, verdicts, savings).
- `relay/mcp_server.py`: Relay's tools inside Claude Code. `relay/mod/relay-router`: the Code-tab add-on.
- `relay-pack/`: the installers (`src/` Windows, `mac/` macOS).

Comments in the code often cite "rule NN", TESTS.md or LOG.md. Those are the author's private working notes, not part of
this repository; the code works without them.

## Claude Code cloud chats

Cloud chats do not read your own `~/.claude/settings.json`; they read only what is committed in the repo. `relay
cloud-settings PATH` copies the cloud-safe settings and a small Relay kit into a repo (`--check` reports only,
`--setup-script` prints a script for the cloud environment). Commit and push the result yourself.

## License

MIT. See `LICENSE`.
