# Changelog

Versions (v0.x.y) are this repository's releases; "Relay 4.x" and "Relay 5.0" are the app's own version numbers. Entries
that mention Update Relay, activation or Relay Kit are about copies installed from an invite; the public installers
run without a PIN.

## Unreleased

## v0.4.23 - 2027-01-02 (Relay 7.4)
- Windows: the helper for the Claude app no longer leaves a terminal window in the taskbar. An update changes the start-up
  task and shortcut by itself.

## v0.4.22 - 2026-12-31 (Relay 7.4)
- The box is easier to read. The first number is how sure Relay is of a good answer ("90% sure"), and the price is now a
  multiple: Opus is 1x, so 0.5x costs half.
- The prices of the higher effort levels come from measured use, so they are more accurate.
- A short request for something big, such as "build me a game", can now get Opus. Small talk still never does.
- With only a file or a picture in the box, Relay says that it cannot read it and asks for a few words, instead of guessing a model.

## v0.4.21 - 2026-12-31 (Relay 7.3)
- The Relay window keeps every card up to date by itself, also when something was changed outside it.
- Humanize, only a part: a short example with a highlight shows how to mark it, and your own marked words appear the same way.
- After Use in Claude, Claude goes on with the human version: it makes the file, slides or page you had asked for, or writes the
  text in the chat.
- The line under each pick says where it ran and what it cost: on your own local Claude, which costs nothing, or on the API.
- Humanize takes the whole answer or only the part you select. The human version is copied by itself, and one click on Use in
  Claude sends it to the chat it came from.
- Relay also reads the last answer when it picks a model for your next message, so its picks are more often right. Changing the
  model or using Humanize no longer freezes the Claude window.
- A lot of old code that nothing used any more is gone.
- Relay now runs on your own Claude: it asks which model fits through a copy of Claude Code that runs hidden on your computer,
  signed in to your own paid plan. Setup helps you install Claude Code and sign in. At your plan's limit Relay makes its own
  simple guess until the limit resets.
- An icon beside the clock (Windows) shows that Relay runs, says in plain words when something needs you, and tells you if Relay
  no longer starts with your computer.
- Two chats side by side in the Claude app: each has its own glass over Stop.
- Text typed while Relay's box is open is never lost, and a temporary chat's words are not sent to Relay.

## v0.4.20 - 2026-12-31 (Relay 6.8)
- Lighter on slower laptops. The desk helper searches the Claude window far less often, and a model switch needs fewer searches.
- The browser add-on reads the page only when it changed: on a long chat at rest it now takes 16 to 58 ms of processor time a
  minute, before it was 770 to 2,510.
- The daily look at past chats for the savings figures reads only what changed and no longer runs right after a start.
- Code tab: with Relay's box on, a message no longer waits for a second model question whose answer nobody saw.
- Setup offers claude-mem (memory across sessions) in three levels: Full, Light or none. It suggests the one that fits the PC's
  memory. An update never adds it and never changes one that is there.
- Setup now shows a step that failed in its result list, instead of only in the details.
- Relay Kit: when an install fails, setup sends what went wrong to the person who sent the invite, without keys or PIN. The
  public installers send nothing.

## v0.4.19 - 2026-12-30 (Relay 6.7)
- Setup now shows, while it happens, which tool it is installing and which environment variables and settings it changes.
  A key's value is never shown, only the variable's name.

## v0.4.18 - 2026-12-30 (Relay 6.6)
- Better picks: old ratings no longer change which Claude model Relay picks. Measured on 243 messages with a known right answer,
  picks were right 163 times without them and 153 times with them.
- The browser add-on no longer carries a copy of those ratings.

## v0.4.17 - 2026-12-29 (Relay 6.5)
- Fixed: a first message such as "help me build a game" could get Haiku. When Relay's quick check of a message was slow,
  Relay skipped that check for a minute and guessed by simple rules. It now waits a little longer, asks again, and never skips
  the next message.
- The simple rules now know that building a game or an app needs a stronger model than small talk.
- Public copy: a model you name in your message ("use opus: ...") is now picked, the rules for kinds of work count, and the check of
  follow-ups in the Code tab is used. All three were lost, because this copy comes without the learned weights.
- Public copy: Relay no longer changes the claude-mem plugin's settings unless you switch that on.
- On a Mac, the Relay window closes after it opens your browser or Terminal. It used to wait behind them and could stop with
  an error.

## v0.4.16 - 2026-12-29 (Relay 6.4)
- The tour now runs in Claude itself, on your own message: four short cards in Relay's own box. The first two say what the
  percentage and the number beside it mean, and how to choose a model with them.
- Humanize shows in Claude's new projects in the Claude app too. There, and in the browser, its button
  stays in view all the way down a long answer.
- "Humanize the document" also knows Markdown documents.

## v0.4.15 - 2026-12-29 (Relay 6.3)
- A very small "Built by Chirag" on every box and window of Relay, on the right just above Info.

## v0.4.14 - 2026-12-29 (Relay 6.2)
- Fixed: after an update on Windows, an open Relay window went on showing the old version, with none of the changes. The
  update now closes the old window and opens the new one by itself, also when you update from an older version.
- The Relay window has the logo at the top, and setup steps that are done are folded into one line.

## v0.4.13 - 2026-12-29 (Relay 6.1)
- Fixed: in the Claude app the glass over Stop could stay away in every chat after the Claude window was moved to another
  screen, until Relay was started again.

## v0.4.12 - 2026-12-29 (Relay 6.0)
- New: a hands-on tour shows you how to use Relay. The installer offers it on its last page, on Windows and Mac.
- "Take the tour" in the Relay window (Windows and Mac) and on the Relay page opens it whenever you like.
- Fixed: the Relay window's Browsers list works when you have more than one browser.
- Old code that nothing used any more is gone.

## v0.4.11 - 2026-12-29 (Relay 5.9)
- Relay's helper for the Claude app for Windows needs much less of the processor: in most moments under 1% of one core, before
  about 2.8%. While nothing changes on the screen it takes one short look instead of reading everything again.
- About 2,500 lines of code that nothing used any more are gone. Nothing you can see or do has changed.

## v0.4.10 - 2026-12-29 (Relay 5.8)
- Humanize can do a whole document, presentation or page. Click Humanize in a chat that has one, choose "Whole document" and
  send the request Relay puts in the box: Claude writes out all the text. Humanize that answer in your own ChatGPT, press "Use
  in Claude", and send: Claude changes the document with it and keeps facts, numbers, links and layout as they were. In the
  browser on Windows and Mac, and in the Claude app for Windows.
- Not happy with ChatGPT's version? Ask for changes right there: every later answer gets "Use in Claude" and "Copy" too, also
  when you open that ChatGPT chat again later. In the browser on Windows and Mac.
- Humanize uses one ChatGPT tab for everything instead of a new one each time. A second tab opens only while Relay is still
  typing in the first, and a tab you opened yourself is left alone.
- In the Claude app for Windows the Humanize button now sits at Claude's last answer, no longer by the message box.
- One Esc ends a voice recording again, in the browser and in the Claude app. Five presses are only for an Esc that would stop
  Claude's work.
- The line that says how to open the glass over Stop shows only when you move the mouse onto the glass, and goes by itself.
  Before, it stayed for as long as the mouse lay where Send had been.

## v0.4.9 - 2026-12-29 (Relay 5.6)
- The browser extension now works on every claude.ai page with a message box: chats, projects, and Claude Code on the web
  with its sessions and projects. Before, it knew a fixed list of addresses, and Claude Code was not on it.
- The glass over Stop is rebuilt. In the browser it is now part of the Stop button itself instead of a layer laid over
  it by a timer, so it no longer flickers or goes missing, also when another extension puts its mark on the button.
- With a draft waiting, Esc needs five presses and one more in the browser too.
- Humanize also sits under the answers in Claude Code on the web.
- Humanize sends your text by itself again. ChatGPT opens with a starter page and swaps in the full one some seconds later,
  which changed the text in the box, so Relay held it back with "Relay could not send your text". Now it waits for the full
  page, checks the text and types it again if ChatGPT changed it. Same on Windows and Mac.
- One ChatGPT chat per Claude chat: Humanize goes back to the same ChatGPT chat for every answer of a Claude chat, also weeks
  later, so your ChatGPT list stays short. After ten texts it starts a new one. Each text is sent as its own piece of work,
  with nothing taken from the earlier ones.
- "Use in Claude" closes the ChatGPT tab that Relay opened. The chat stays in ChatGPT; a tab you opened yourself stays open.
- Switching the model no longer risks stopping a running answer.

## v0.4.8 - 2026-12-29 (Relay 5.5)
- The glass over Stop no longer blinks away in the Claude app for Windows while an answer is being written, and it is
  back at once after you switch chats.
- While you dictate or have a draft waiting, the app shows Send instead of Stop, but Esc could still end the answer. Now
  Esc needs five presses there too, and one more.

## v0.4.7 - 2026-12-29 (Relay 5.4)
- Humanize: one click under a Claude answer and your own ChatGPT rewrites it so it sounds human. No key and nothing to
  set up. It asks for ChatGPT's quick model by default; you can pick any other yourself. The browser extension now also
  has access to chatgpt.com and uses it only when you click Humanize.
- A glass cover over Claude's Stop button, on claude.ai and in the Claude app for Windows, so that a slip cannot end an
  answer. Slide it up, then press Stop; or press Esc five times and once more. You can turn it off in the box's Info.
- The choice box now also comes for text you did not type: dictated, pasted or attached.
- Relay's server uses about half the memory and less of the processor.
- Free models now use one provider, Groq, set up step by step: Relay opens the sign-up page, takes the key you copy,
  tests it and switches free models on. Gemini, OpenRouter, Cerebras and Cloudflare are no longer used; saved keys are
  not deleted. If you used one of those before, add a free Groq key to keep free models.
- Relay tells you when a new version is ready.
- The same savings numbers on every page, and a shorter download page.

## v0.4.6 - 2026-12-25 (Relay 5.3)
- Windows: an easy setup file, `Relay-Setup.exe`. Download it, double-click it and follow the window. The zip with
  `Install-Relay.cmd` stays as the second way.
- A plain guide to the three Claude models and to keys: what a key is, how to get one, and a test of the key.
- Colours that can be read everywhere in the installer.
- A clear last page that says if Relay is installed or not finished.
- The Mac installer uses the same words.
- Windows may say it does not know the file, because it has no paid certificate: More info, then Run anyway. A PC with Smart
  App Control switched on blocks it without that choice.

## v0.4.5 - 2026-12-25 (Relay 5.3)
- Claude's new models: Relay's picks and its own calls now use Opus 5.6 and Sonnet 5.6.
- One final pick: the chip keeps loading until the answer is final, then shows only that. It no longer shows a first
  pick that changes a moment later.
- Free answers read your whole message, with the pasted text, or are not offered at all. A paste that the page shows only
  in part is never sent to a free model. The same check for passwords, keys and private details now runs everywhere.
- Your Claude Code settings stay set: when a Claude Code update drops one that Relay set, Relay puts it back. Change a value
  and yours is kept; `"keep_settings": false` in `config.json` switches this off. Settings that go
  when you remove only the Claude Code part of Relay now stay gone.
- After a Python upgrade, the next setup or update repairs the Relay tools and the status line.
- Fixed: a server reply could be lost when a request was refused.
- Clearer words on what the API key is for and what is sent where.

## v0.4.4 - 2026-12-21 (Relay 5.3)
- Mac: the Relay app is built again during install. Some names in its script clashed with words AppleScript keeps for
  itself, so the build failed. If it ever fails again, the installer now shows the reason.
- Windows, from source: the game watcher no longer takes Wallpaper Engine's programs for a game, so the wallpaper does
  not close the local AI. The list is `exclude` in `relay/games.json`.

## v0.4.3 - 2026-12-14 (Relay 5.3)
- Free answer follow-ups: the Free answer panel now has its own box. Ask a follow-up with Ctrl+Enter or the Ask button
  (plain Enter is a new line). The last few turns go with it, and each reply names its model and has its own "Not good".
- Each follow-up is judged again first. If a free model should not answer it, the panel says why and asks no provider.
- Continue in Claude replaces "Ask Claude instead". On your click it types your question and the free draft (or a short
  transcript of a longer thread) into Claude's box, with the cursor at the end. It never presses Enter or sends.
- Free Chat page: "Open in side panel" moves the thread to a side panel (or a small window where the browser has no side
  panel), with a list of past threads, New chat, Clear all and Send to Claude. Threads stay in the browser only (20
  threads, 30 days); a temporary chat is never kept.

## v0.4.2 - 2026-12-14 (Relay 5.3)
- The final version. Learning is closed in invited copies: no learning check is paid for, an update switches the
  learning settings off, and messages are no longer shared. Only the daily use counts (numbers only) are still sent;
  `"shared": {"friend_stats": false}` switches that off.
- One model picker for everyone, chosen from tests on real messages, so the chip no longer offers a picker choice.
- Free models with your own key: setup and the Relay window can take a Groq or Gemini key (or skip it). With a tested
  key, simple drafts can be answered by a free model on your click (the Free answer button), and offload and the free
  brain switch on; without one, nothing changes. On a Mac the key is asked for during install too.
- Helpers (sub-agents) with no model named run on Sonnet: setup sets `CLAUDE_CODE_SUBAGENT_MODEL` where it is not set,
  the profile text asks Claude to name a helper's model, and `relay cloud-settings --setup-script` writes the same default in
  a cloud session. It is only a default; a helper given a model keeps it.
- Lean helpers: a short footer on each helper's brief asks it to stop once the task is done; a read-only search goes
  to the Explore agent. `relay slim [FOLDER]` moves rarely needed CLAUDE.md sections into rule files that load only
  when needed (`--apply`, `--undo`; a backup is kept).
- Every Relay part starts without VBScript, so Relay works on a Windows with the VBScript feature off; an update moves
  older start tasks over.
- After an update the Relay icon refreshes and the extension reloads itself when its files changed. Long-chat notes
  and switch advice have "Don't show this again for this chat".
- The extension can be added to every browser and profile where you use Claude.
- A visible "[Relay notice]" line marks every hand-off to a free model.

## v0.4.1 - 2026-12-10 (Relay 5.2)
- Invite PINs are now 8 characters from 31 that cannot be mistaken for each other (the digits 2 to 9 and the capital
  letters without I, L and O), shown as XXXX-XXXX and accepted in any case, with or without the hyphen or spaces.
  They are made from the platform's cryptographic random source with no modulo bias (`relay-pack/invite/pin.js`).
- PINs given before keep working: a 6-digit PIN is still accepted for the download and for activation, and no invite
  is changed or made again. The invite service keeps a stricter daily ceiling for 6-digit tries.
- The setup (`Get-Relay.ps1`), `activation.py` and the Mac installer (`--pin XXXX-XXXX`) read the PIN the same way and
  name a look-alike character when one is typed. An older setup or installer only takes 6 digits, so an 8-character
  PIN needs this version's RelaySetup.zip; every new invite downloads it.
- Invite service limits: 5 tries an hour and 10 wrong a day per address, 250 wrong a day from every address together
  (then PINs pause until 00:00 UTC), and at most 20 wrong 6-digit tries a day. A refusal for too many tries says which
  wait applies.
- Relay in the `claude` terminal: after each message one line shows Relay's pick, its cost and the keys to use it, and a
  status line shows the last pick (`relay/terminal.py`, `relay/hooks/statusline.py`). Setup and Update add the status
  line only where there is none; an existing one is kept. Typing `bad` after a reply counts as "I didn't like it".
- An invited copy knows it is one from a mark inside the pack: if its activation file goes missing it stays off instead
  of running unchecked.
- Free model offload: a block of text repeated exactly inside one task is sent once; each later copy becomes one
  line that names the earlier copy (`offload.repeats_once`, on by default; the privacy check still reads the whole
  task first).
- Picks are recorded when they are shown (`relay/pick_record.py`), so the figures count a pick the person really saw. A
  pick shown in the terminal counts as shown.
- An invited copy sends its daily use counts (numbers only, never text) to the person who gave the invite. Off with
  `"shared": {"friend_stats": false}`.
- Built in and switched off (`router_v5.fable_pick` false): a suggestion to use Fable when Opus got stuck in the same
  chat. It never calls a model and adds no cost.
- A new Relay icon in the window, the extension and the page.

## v0.4.0 - 2026-12-04 (Relay 5.1)
- Change the Anthropic key from the Relay window (Change button on Windows, Change API key in the Mac Relay app): the
  new key is tested first and used at once, no restart (`key_change.py`).
- After an update the browser extension reloads itself; when it cannot, a message box and a bold red line in the
  Relay window say what to do (`ext_version.py`). The first update to this version still needs one manual reload.
- Opus effort floor setting `router_v5.opus_floor` ("high", the default, or "medium" for simple kinds of work).
- Free model offload: use free-tier keys only. Relay calls only free models, but a key on a paid (billed) plan could
  still be charged by that provider.
- Offload uses free models only. The paid clouds (Amazon Ergo on Bedrock, OpenCode Go, Gemini paid tier, Z.ai, OpenAI,
  DeepSeek) and `relay clouds` are removed; a provider or model with a price is refused before any call.
- The newest free models without an app update: each provider's model list is read at most once a day, the newest
  model its `catalog` rule allows is tried once with a tiny free call, then used ahead of the pinned ones
  (`offload.catalog`, `relay offload refresh`).
- A looser privacy rule for the offload (`offload.privacy` "loose"; the shipped default stays "strict"): personal data may go; keys, passwords,
  codes, card, bank and ID numbers never do. `"strict"` keeps the old gate.
- The answer check (`offload.answer_check`): an answer with a number, link, email or name that is not in the task goes
  back to Claude.

## v0.3.0 - 2026-12-03 (Relay 5.0)
- Offload, off by default: Claude Code can hand small, self-contained jobs (convert this JSON, write a regex, sort a
  list) to a free cloud model through the MCP tool `offload`. Each task passes a privacy gate first; Claude checks each
  answer. Nothing is sent until you add a provider key and run `relay offload on`. See "Free model offload" in the README.
- Paid and stronger clouds for the offload, also off by default (Amazon Ergo on Bedrock, OpenCode Go, Gemini paid tier,
  Z.ai, OpenAI). Each is used only after you save its key and run `relay clouds use <name>`. Paid spend stops at
  Rs 300 a month. Never used inside a Claude chat.
- Relay for Mac: `relay-pack/mac/install.sh` installs Relay on macOS (Python 3.12 or newer, no admin rights): the server
  starts at sign-in (a LaunchAgent), the key is kept in the login Keychain, Claude Code's hooks and MCP server are set
  up, and a small Relay app (Open chat, Pause or Start, Check Relay) is built on your Mac. `check.sh` and `uninstall.sh`
  come with it. Tested on GitHub's Mac test machines; not yet on a person's Mac. The installer is not signed by Apple:
  run it from Terminal (`bash install.sh`) or right-click and choose Open.
- A copy from an invite now stops at once with a clear message when its PIN does not work, before anything is copied
  (as the Windows setup does). Invite copies on a Mac update with `relay update` or Update Relay in the Relay app.
- Each public release carries two files: `RelayPack-public.zip` (Windows) and `RelayPack-mac-public.zip` (Mac).
- The public repo now includes the installers (`relay-pack/src/` for Windows, `relay-pack/mac/`). They need no PIN.
  The public packs carry no trained router weights; Relay uses its rules router there.

## v0.2.2 - 2026-12-02 (Relay 4.25)
- Setup and Update add a sign-in task, "Relay Server", so Relay starts as soon as you sign in to Windows instead of a
  minute or two later. It needs no administrator rights. The Startup shortcut stays as a backup, and Uninstall removes the task.

## v0.2.1 - 2026-12-02 (Relay 4.24)
- Relay window: if it finds the Relay server not running, it now starts it once and checks again every 10 seconds for
  2 minutes. Before, a window opened right after signing in to Windows (Windows runs the Startup shortcuts last) kept
  showing "Relay is not running" although the server came up a minute later. Friends get it with Update Relay.

## v0.2.0 - 2026-12-02 (Relay 4.23)
- Relay Kit 4.23 published: friends now get `relay cloud-settings` (cloud chats use Relay's 300K autocompact window, the safe
  settings and a small Relay kit; `--setup-script` prints a script for the cloud environment).
- New `claude_code_update.py`: setup and Update Relay run `claude update` once so Claude Code is at least 2.1.288 (needed for
  autoCompactWindow). If it needs administrator rights, Windows asks once (the normal prompt); declining is fine. Check Relay shows the version.
- Pack build fixes: the build no longer fails on the MCP register line or the desk helper starter, and a doubled README.txt was repaired.

## v0.1.0 - 2026-12-02
- Relay: sends each Claude Code request to the cheapest model that can do it well (Haiku, Sonnet or Opus), with a local
  and free-cloud tier for simple work.
- Router hooks, MCP tools, a Claude Code mod, a Brave extension chip and a Windows desk helper chip.
- Learning from ratings and judged replies, with a monthly spend cap on the Anthropic API.
- Relay Kit (`relay-pack`): builds the installer for friends, with a one-time-PIN download service.
- `relay cloud-settings`: copies the cloud-safe settings, a small Relay kit and the global rules (setup script) into a
  repo, so Claude Code cloud chats get them too.
- Personal settings now live in a git-ignored `config.local.json` (example: `config.local.example.json`).
