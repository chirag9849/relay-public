RELAY KIT
=========

Relay uses your own Claude plan (a paid plan with Claude Code, signed in) and needs no key.

Quick start (about 10 to 15 minutes, once)
------------------------------------------
Have ready: the PIN from the person who invited you (like ABCD-2345) and a paid Claude plan with Claude Code (see
"What you need").
1. The easy way: double-click Relay-Setup.exe (the download page gives you this one file; it may also be in this
   folder). A window opens and asks one thing at a time. If Windows says "Windows protected your PC", click
   "More info", then "Run anyway". If there is no "Run anyway", Smart App Control is on for this PC and the setup
   cannot run there: ask the person who invited you.
   The second way: double-click Install-Relay.cmd. Keep
   the window open until it says "DONE. RELAY IS INSTALLED." Ignore any "restart your shell" line: the window hides
   them.
2. Type the PIN when it asks. It may be the same PIN once more, the one you downloaded with: that activates Relay
   on this PC. In the second way every step is numbered ("Step 3 of 13"), with one plain line before it and a result
   line after it.
3. The setup checks that Claude Code is installed and signed in, and helps you sign in. You sign in in your own
   browser: Relay never sees your password or sign-in. See "What it costs" and "Your messages and data".
   Later it lists the extra tools and plugins you do not have yet (see "What else gets installed") and asks once.
   Say yes. If Windows asks you to allow an install, click Yes.
4. By-hand step 1, the browser extension: the installer opens the extension folder, copies its path and tells you
   the clicks. In Brave or Chrome go to brave://extensions (chrome://extensions), turn on Developer mode (and leave
   it on, or the extension is switched off), click "Load unpacked", paste the path (Ctrl+V) and pick the folder.
   Relay notices by itself when the extension talks to it; if not, the installer asks you to answer done or later.
5. By-hand step 2, the Profile text: the installer says what is in your clipboard before it replaces it, copies the
   text and opens the claude.ai settings page. Click inside the box at Settings, "Your Claude", "Instructions" (older
   layout: Settings, "Account", "Instructions for Claude"), press Ctrl+V and press Save. This covers the desktop Chat
   tab, claude.ai and the phone. The text is also in Chat-Tab-Instructions.txt in the Relay folder.
6. If the Claude desktop app was open, the installer tells you when to quit and reopen it. It never closes it for you.
7. The last screen is a list: every item is OK, NOT YET or NOT TESTED, with what to do beside it, then one line:
   "Relay is installed. You can close this window." or "Relay is NOT fully installed: ..." (then fix the NOT YET
   lines and run the setup again; what is done is kept). Setup skips what is already done.
8. Check it works, now or any time: open "Check Relay" in the Start menu (or Check-Relay.cmd in the Relay folder). It
   prints the same list and offers to finish what is left: signing in, activation, starting Relay, the by-hand steps.
   - Claude Code: send any message in a chat you already have open. A one-line Relay note appears. No new chat
     is needed: Claude Code reloads hooks by itself, and Relay adds changed instructions to open chats.
   - Desktop app: type a few words in the Chat tab box. The chip shows next to it within a second.
   - claude.ai in the browser: type a few words in a chat. The chip shows the same way.
   If one does not show, see "If something does not work" at the end.
9. Only if you want it, desktop app Code tab: open a new chat and say "refresh my pinned chats". Claude lists your
   chats and asks which to start again fresh and which to unpin. For each one you pick it writes a short handoff
   summary file in that project's folder, then asks you to reply "start". It opens the new chats, pins them and unpins the
   old ones. Old chats are never deleted. Approve the pin questions the app shows.

What it is
----------
Relay helps you spend less of your Claude usage. For each message it works out which Claude model fits
(Haiku for light jobs, Sonnet for most work, Opus for the hard ones), how much effort it needs, and roughly what
it will cost. You stay in charge: it suggests, you click.

What you get
------------
- A small box (Relay calls it a chip) on claude.ai that says which model fits what you are typing. It works in Brave
  or Chrome, with Relay's browser extension.
- The same chip in the Claude desktop app (Chat tab and Code tab). A small Relay program that runs in the background
  shows it. It only suggests: nothing changes until you click.
- Humanize: a button under a Claude answer that opens ChatGPT in a new browser tab, types a request to make that
  answer sound more human, and sends it. Click "Use in Claude" under ChatGPT's answer and Relay sends it to the chat it
  came from. It uses your own ChatGPT account, free or paid. Nothing to set up.
- Each chip shows a table of every model and effort. The suggested one is the darkest blue and has a white border.
  The others get paler the further they are from it. "now" marks what you have selected. The app does not offer the
  grey ones. Click Info to see what the numbers mean. Close the chip with the x, or drag it somewhere else.
- In Claude Code: Relay adds a one-line note to each of your messages, saying which model fits. It also passes
  changed instructions to chats that are already open, and notes when a reply is finished.
- An add-on for the Code tab (relay-router). When changing the model is worth it, it asks you first. Claude Code also
  gets some Relay tools, listed there as "relay".
- Helpers for Claude Code. A helper is a second Claude that does one part of a job: Explore and quick-edit (Haiku),
  builder (Sonnet), architect (Opus). Claude can plan on Opus and give the routine parts to cheaper helpers. Relay
  never stops a helper. A helper with no model named uses Sonnet. If an Opus helper's job is clear and low-risk,
  Relay moves it to Sonnet.
- Relay's working rules added to your CLAUDE.md, in a marked block. Your own text there is kept.
- A skill called app-build-rules that keeps RULES.md, PROGRESS.md and LOG.md up to date in each project.
- A skill called refresh-chats that moves the chats you choose into fresh ones and tidies your pins.
- Your Claude Code setting autoCompactWindow set to 300000 (only if you had none). Claude Code then shortens a long
  chat into a summary at that size.
- Claude Code kept up to date: setup and every Update Relay run `claude update` once (never on each message), because
  autoCompactWindow needs Claude Code 2.1.288 or later. If it cannot update without administrator rights, Windows asks
  you once to click Yes; if you click No, Relay tries again at the next update. The Claude desktop app's Code tab has
  its own Claude Code and updates it with the app: Relay leaves that one alone.
- Helper agents set to Sonnet (CLAUDE_CODE_SUBAGENT_MODEL in the env block, only if you had none). In a test
  on two coding tasks Sonnet helpers did as well as Opus helpers at about a third of the cost. Agents that
  name their own model, such as architect (Opus), keep it.
- In the same env block, only where you had none: BASH_MAX_OUTPUT_LENGTH 20000 and MCP_TOOL_TIMEOUT 600000. The
  add-on's folder is added to CLAUDE_CODE_PLUGIN_DIRS next to any folders you already list.
- Relay keeps these four settings (autoCompactWindow, CLAUDE_CODE_SUBAGENT_MODEL, BASH_MAX_OUTPUT_LENGTH and
  MCP_TOOL_TIMEOUT) in place, because a Claude Code update can drop them. If you delete one, Relay puts it back within
  about five minutes. To use another value, change it instead of deleting it: Relay keeps yours. To stop this, add
  "keep_settings": false to config.json in the Relay folder, then delete the setting.
- The extra tools and plugins below, so Relay works the same as on the sender's PC.

What else gets installed
------------------------
The Relay Kit installer lists only what you do not have, then asks one question (yes is the default):
- Git (downloads the plugins).
- Node.js (installed or updated if yours is older than 20.12) and Bun (the plugins run on them).
- uv, and with it MarkItDown, which lets Claude read Word, PowerPoint, Excel and PDF files.
- Claude Code, if the "claude" command is missing (the desktop app alone may not give you one).
- Three plugins from GitHub: claude-mem (remembers what each session did), superpowers (planning, debugging and
  testing skills) and karpathy skills (keeps code changes small and checked).
claude-mem is optional, and Relay works just as well without it. It comes in three sizes. The setup picks the one
that fits this PC's memory, unless you choose another ("Let me choose", or -ClaudeMem Full, Light or Off):
  Size      Best for                            What you get
  --------  ----------------------------------  ----------------------------------------------------------
  Full      more than 16 GB of memory           claude-mem as it comes, about 1 GB of memory while it works
  Light     8 to 16 GB of memory                notes, summaries and word search, without search by meaning:
                                                about 40% less memory, a third fewer Claude calls
  Off       under 7 GB, or 2 cores or fewer     claude-mem is not installed
To change the size later, run the setup again and choose one. Choosing Off removes nothing. To remove claude-mem,
first choose Off there, so that no update offers it again. Then run: claude plugin uninstall claude-mem@thedotmack
Please note: claude-mem uses your own Claude usage to write its summaries. If you have no claude-mem settings yet,
the installer sets its memory model to Haiku and turns claude-mem's own usage sharing off. If you already have
settings, they change only when you choose a size yourself, and only the settings for that size.
On its own, claude-mem stops saving when 85% to 95% of your Claude limit is used. Relay lets it save until the limit
is really used up: it sets claude-mem's limits to 100%, unless you chose your own, and ends claude-mem's pause in the
last 15 minutes before the limit resets. It also hides the list claude-mem prints in the chat. Claude still gets the
notes. You do not need claude-mem's paid plan. To switch this off, put "claude_mem_full": false in Relay's
config.json.
The tools come from winget, which is part of Windows. If an install fails, or winget is missing, the installer
carries on and prints the command to run later. If you say no, it prints all the commands.
To install no tools at all, run the installer with -NoTools. -NoPlugins skips the plugins on a first install.

What you need
-------------
- Windows 10 or 11.
- Python 3.11 or newer. If it is missing, the setup and the Relay Kit installer install it with winget. If that
  does not work, they stop and show the command to run.
- A paid Claude plan: Pro, Max, Team or Enterprise. The Free plan does not include Claude Code.
- Claude Code, signed in to that plan. Relay keeps a copy of it running hidden in the background and asks it which
  model fits. That copy uses about 220 MB of memory and has only one small Relay add-on. If you sign out of Claude
  Code, Relay can no longer use your plan and makes its own simple guess.

How to install
--------------
1. Installing is by invitation: you open Relay-Setup.exe from the download page and type your PIN.
2. The setup unpacks or downloads Relay, checks it, runs this installer and then removes that temporary copy.
3. Answer the questions. Each step is numbered and printed in plain words, and the window ends with a list of what is
   OK and what is not. To run the installer again later, run the setup again with a new PIN; the same PIN also works
   on the same PC for 24 hours. Finished steps are skipped. "Check Relay" in the Start menu shows the list any time.
4. Chats that are already open pick Relay up from your next message; you do not need to start new ones.

What it costs
-------------
Relay is free and there is no separate bill. To choose a model, Relay asks your own Claude short questions. These
use almost nothing. On Claude Pro, 15,000 messages use about 1% of your week (our estimate). You will run out of things to say first. Relay puts no price or cap on them. If you reach your plan's limit, Relay makes its
own simple guess until the limit resets, and nothing is charged. Choosing takes about 1 second.
Learning is over: from Relay 5.3 no reply is checked and nothing is paid for learning.
What Relay asks:
- To choose a model: a short question to Haiku for the first message of a chat, or when Relay's simple guess is not
  sure. For a later message, Haiku first reads the chat (Code tab) or its last answer (claude.ai, Chat tab).
  That is one question, and a second one when the first answer is Sonnet. The handover button in the browser also uses Haiku.
- To use helpers well: in an Opus chat, one question to Haiku about what kind of work your message is. For long work
  that can be checked, Relay suggests a cheaper helper. For work where looks or writing matter, Relay adds a note to
  check the quality. This sends your message and the last few turns of the chat (never if either one is private).
- To choose a helper's model: when Claude asks for an Opus helper, Haiku may read the helper's instructions to see if
  Sonnet is enough (never private ones). This can add one to three seconds.
- Nothing for learning: Relay no longer checks replies, asks other ways of choosing, or retrains
  ("learning": {"closed": true} in config.json; an update switches it off in an older copy too). Before 5.3, replies
  were checked for two weeks only. Your own ratings count only for the free models.
Free models are off. They send nothing and cost nothing unless you add a free Groq key and switch them on. Use only a
free key: Relay asks only for free models, but a key from a paid account could still cost you money.

Your messages and data
----------------------
No message, file, tool result or file name goes to the person who invited you or to any Relay service.

What Relay reads on this PC:
- Claude Code (desktop Code tab and terminal): each message you send, and the chat's transcript file on this PC (the
  model, the size of the chat, the last messages and the finished turn). While you type in the desktop
  app's Code tab, Relay also reads the app's list of Code chats to find the one you looked at last.
- claude.ai in Brave or Chrome (the extension): what is in the message box as you type, the model and effort picked,
  the rough size of the chat and how many attachments there are. To choose a model for a later message: the last
  answer and your message before it. After a reply finishes, Relay counts it and keeps none of its text. In a temporary
  (incognito) chat, what you type is not sent for picking: the extension's
  built-in rules choose the model, with no call to the Relay server or to Haiku.
- chatgpt.com in Brave or Chrome (the extension): used only when you click Humanize. Relay types the request into the
  ChatGPT tab it opened and sends it. When ChatGPT has answered in that chat, Relay copies the answer to your clipboard
  by itself. It takes the answer to Claude only when you click "Use in Claude" there, and then sends it to the chat it
  came from. If you have your own words in that message box, it adds the answer to them and leaves sending to you.
- Claude desktop app (the desktop helper): the message box and the model picker, to show the chip. To choose a
  model for a later message in the Chat tab: the last answer and your message before it. After a reply finishes in the
  Chat tab, it reads your message and the reply to count them, and keeps none of the text.
  Incognito chats are not collected. When you click Humanize, it reads the answer you clicked it for. It sends a
  message in only one case: you clicked "Use in Claude" in ChatGPT. Then it puts that text in the message box of the chat
  it came from and presses Send.

What stays on this PC, in %LOCALAPPDATA%\Relay\data:
- A learning file. For each message Relay gave a suggestion for, it holds the first 300 characters, a scrambled
  fingerprint of the message, the suggested model and ratings (and check results from older versions).
- Uninstalling deletes this folder.

What goes to Anthropic, under your own account (the same company your Claude chats already go to). Relay asks through
the hidden Claude Code on this PC, signed in as you. That Claude Code saves no chat of these questions.
- To choose a model: the text of the message. In the browser and the desktop app this can be the draft you are typing,
  before you send it (not in a temporary chat in the browser).
- For a later message in the Code tab, also: the chat's first message, its summary if the app has shortened the
  chat, and the last three turns (your messages, Claude's replies, how many tools ran and how many failed; no tool
  output). Long text is cut short. This can happen while you are still typing. With two chats side by side, or a new
  chat with a long first message, Relay can read the other chat. If it spots private details in your new message or in
  those parts, it sends none of this and makes its own simple guess.
- For a later message in claude.ai or the desktop app's Chat tab, also: Claude's last answer and your message before it.
  Long text is cut short. Not in a temporary chat, and not when Relay spots private details in that text.
- The handover button: the text of that chat (in a temporary chat the summary is asked for inside that chat instead).
Relay does not send text to choose a model when it spots private details in it (ID, card or bank numbers, keys
and passwords, phone numbers, email or street addresses, health or money details). It looks for these by pattern, so
it can miss some.
You can list private names in %LOCALAPPDATA%\Relay\data\private_terms.txt, one per line (lines starting with # are
skipped). Relay then never sends text containing them to free cloud models.

What goes to OpenAI (ChatGPT), only when you click Humanize: the answer or text you chose, typed into your own
ChatGPT account. The browser extension may open claude.ai and chatgpt.com; it uses chatgpt.com only for this.

What goes to the person who invited you, only when an install goes wrong: the step, the error, the last part of the
setup's log, your Windows version, free disk space and memory. Keys, PIN, your user name and email addresses are
taken out first. They can see that it came from you. An install that works sends nothing.

What else is sent, as numbers only (counts and daily totals):
- Only real Relay PCs send these, and you do not have to do anything. Each time, Relay also sends a proof that your PC
  was activated: your invite id and a scrambled ID of this PC. It goes only to the service that collects the counts.
  Your PIN is never sent. The service checks that the proof is real and that your invite is still allowed (so if your
  invite is cancelled, sending stops too). It files your counts under a scrambled form of your invite id, so one
  invite counts as one PC.
  Plainly: the invite id is in what is sent, so the owner, who knows which invite is whose, could match your counts
  to your invite. They contain no messages. Switch sharing off (see below) if you do not want that.
- Your saving totals. About once a day Relay also sends, for each of the last 40 days, how many requests you made and
  what they cost in US dollars at list prices with Relay and without it (split into the four parts of the difference).
  This is so the saving shown on the public page includes your use too. They are numbers only: no words, no file
  names, no paths, no chat names. The same proof as above goes with them, so the owner could tell which install they
  came from. The figure shown publicly is the pooled one for everyone, and shows no dollar amounts. Only days from the
  moment Relay was activated on your PC are counted. Turn this off with "shared": {"savings": false}, or turn all
  sharing off with "shared": {"enabled": false}.
- Your daily use counts (from Relay 5.2). Relay also sends, for each of the last 40 days since Relay was
  activated on your PC: how many messages Relay picked a model for, how many times its pick was on your screen, how
  many of those you followed (the model you used was the pick or one step from it), how many picks were Haiku,
  Sonnet, Opus and Fable, and your Relay version. Numbers only: no words, no file names, no paths, no chat names, no
  times finer than the day. The same proof as above goes with them, so the person who gave you Relay sees these counts
  next to your invite, to see whether Relay works for you. Nobody else sees them. Turn this off with
  "shared": {"friend_stats": false}, or turn all sharing off with "shared": {"enabled": false}.

Messages you shared earlier
---------------------------
- Message sharing has ended: Relay no longer sends your messages to the person who invited you, whatever their switch
  says.
- If an older copy sent some, you can still delete them: double-click "Message Sharing.cmd" in %LOCALAPPDATA%\Relay and
  type stop. What was sent is deleted from the service.

What else leaves this PC:
- Once, to activate: your PIN and a scrambled ID of this PC.
- The hourly check of your invite (see below).
- About once an hour while Relay runs, Relay asks the invite service whether learning is switched on.
  It sends no data, but like any request it shows the service your IP address.
- When you open the Relay window, it asks the invite service the same question as the hourly check: is an update out,
  and is your invite still valid.
- When you press Update, Relay downloads the new version.
Relay can be reached only from this PC (127.0.0.1, port 8765).

Free AI models for side work (your choice, asked once at install)
-----------------------------------------------------------------
- Claude hands small side tasks (summaries, rewording, boilerplate) to free AI models and checks the result. This saves Claude usage.
- The side task is sent, and text files from this PC that Claude passes along for it (inside your working folder only). Passwords, keys, codes, card, bank and ID numbers and health details are never sent, in a file or anywhere else.
- It needs one free Groq key (no card). The setup and the Relay window guide you: they open console.groq.com, take the key you copy, test it and switch this on. The key stays in your user environment variable.
- Groq does not train on what it gets. Its free limits are small: on the main model, 100 requests a day and 8,000 tokens a minute.
- The default at install is no. Switch it on or off, and set up or change the key, any time in the Relay window ("Free models").

Switching things off
--------------------
Open %LOCALAPPDATA%\Relay\config.json in Notepad. Inside the section named below, change "enabled": true to false.
- Reply checks off: "judge": {"enabled": false}. No more replies are sent to be checked. (Already off from 5.3.)
- Reading replies in the desktop app's Chat tab off: put "capture_chat": false in deskhelper\config.json, then sign out
  of Windows and in again.
- Sharing off: "shared": {"enabled": false}. No more counts or totals are sent. You can also install with -NoShare.
- Only the saving totals off: "shared": {"savings": false}. The daily use counts carry on.
- Only the daily use counts off: "shared": {"friend_stats": false}. The saving totals carry on.
- Choosing by Haiku off: "smart_router": {"enabled": false}. Relay then makes its own simple guess, and the handover
  button stops working.
- Helper notes and models off: in "helpers", change "handoff" (both notes), "bar" (the quality note) or "model_hook" (helper
  models) to false. If there is no "helpers" section, add "helpers": {"handoff": false, "model_hook": false} with a comma.
With choosing by Haiku off, Relay asks your Claude nothing. An update keeps these settings.

Activation, and switching access off
------------------------------------
- Relay works on the one PC you activated with your PIN. A copy of the Relay folder on another PC does not work.
- About once an hour while you use it, Relay checks with the invite server. It sends only your invite id, a
  scrambled ID of this PC and a random number. No messages, names or files. The daily use counts and saving totals are
  sent apart from this check: see "What else is sent" above.
- The person who invited you can switch your access off. Relay then switches itself off, usually within an hour of
  use. Nothing of yours is deleted and your Claude chats keep working.
- If Relay cannot check for 3 days (for example with no internet), it pauses. It comes back by itself after one
  successful check.
- To activate again (you got a new PIN, or Relay says it is not activated): double-click Activate-Relay.cmd in
  %LOCALAPPDATA%\Relay and type the PIN there. Never add the PIN after the file name.
- Updating Relay keeps the activation. Uninstalling removes it.

How to update
-------------
- When a newer Relay is out, Relay tells you in Claude Code ("Relay update available"). The page you downloaded
  from also shows the newest version and what changed.
- An update also installs any of the extra tools and plugins you are missing. It asks the same one question first.
  If the window cannot ask, it installs none of them and prints the commands.
- An update keeps your settings.
- Had an Anthropic API key in Relay? After the update Relay no longer asks for it or uses it, and does not delete it.
  To remove it: on Windows, open "Edit environment variables for your account" from the Start menu and delete
  RELAY_ANTHROPIC_API_KEY. On a Mac, type this in Terminal:
  "$HOME/Library/Application Support/Relay/bin/relay" key remove
- To update: open Relay on your Desktop and press Update (or run Update-Relay.cmd in %LOCALAPPDATA%\Relay). You do not
  need a PIN. It checks that your invite still stands, downloads the newest Relay, checks it is genuine, installs it
  over the old one and keeps your settings and data. It says what changed when it is done.
- If you use the browser extension, open brave://extensions (or chrome://extensions) afterwards and press the
  reload arrow on Relay model picker.
- An invite that was switched off cannot update.

The Relay window
----------------
- Open Relay on your Desktop or in the Start menu. It shows whether Relay is working, paused or needs attention, the
  version you have, an Update button when a newer one is out, and the same checks as "Check Relay" with a button to fix each one.
- Opening it asks the invite service the same question as the hourly check and sends nothing else.

How to pause it
---------------
- Open Relay on your Desktop and press Pause. Press Start there to run it again. It stays paused when the PC
  restarts, until you start it. The hidden Claude Code closes with it. There is a Pause Relay button too: press Info
  in the box Relay shows in the desktop app or the browser. Starting again is always from the Relay window.
- While paused Relay does nothing: no suggestions, no checks, no recording, no sharing and no questions to your
  Claude. Two things still run: the hourly check of your invite, and the Update button when you press it.
- To pause for an hour only, open PowerShell and run:
      Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/api/pause -ContentType application/json -Body '{"minutes":60}'
  and this to resume:
      Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/api/resume -ContentType application/json -Body '{}'
- To switch the Claude Code part off for good, set "code_tab": {"chip": false} in config.json, or run the
  uninstaller.
- To stop it for this session only: end the "python" process called pythonw.exe that runs server.py from the
  Relay folder (Task Manager, Details tab). The hidden Claude Code stops with it.

How to uninstall
----------------
      powershell -ExecutionPolicy Bypass -File "%LOCALAPPDATA%\Relay\Uninstall-Relay.ps1"
It does this:
- Stops Relay and the hidden Claude Code, and closes the Relay window.
- Removes the two Startup shortcuts, the Relay and Check Relay shortcuts (Desktop and Start menu), and the older
  "Update Relay" and "Relay On Off" Desktop shortcuts if they are still there.
- Removes only what Relay added to Claude Code: its three hook entries (hooks are small programs Claude Code runs),
  the add-on's folder in CLAUDE_CODE_PLUGIN_DIRS, the two env values above if you did not change them, the "relay"
  tools and the Relay block in your CLAUDE.md.
- Deletes the Relay folder. If it could not change settings.json, it keeps the folder and says so.
Your Claude Code and its sign-in stay as they are.
It leaves your autoCompactWindow, the agents, the skills and any plugins in place and prints how to remove those too.
The extra tools (Git, Node.js, Bun, uv, MarkItDown, Claude Code, Python) also stay. Remove them in Windows,
Settings, Apps, if you do not want them. For MarkItDown, run: uv tool uninstall markitdown
Remove the browser extension on brave://extensions.

Where things go
---------------
- Program files and settings: %LOCALAPPDATA%\Relay
- Startup shortcuts: "Relay Server" and "Relay Desk Helper" in your Startup folder (Win+R, shell:startup)
- Claude Code settings: %USERPROFILE%\.claude\settings.json (a backup is kept as settings.json.bak-relay)
- The Relay tools: one entry in %USERPROFILE%\.claude.json (a backup is kept as .claude.json.bak-relay)
- Agents, skill, CLAUDE.md note: also under %USERPROFILE%\.claude
- What is sent where: see "Your messages and data".

Cloud chats
-----------
- Claude Code cloud chats ignore your own settings file. Run `relay cloud-settings` in a repo to copy the safe
  settings and a small Relay kit into it, then commit and push. `relay cloud-settings --setup-script` prints the
  setup script for the claude.ai cloud environment (your global rules).

If something does not work
--------------------------
- The chip does not show: check that the server answers: open http://127.0.0.1:8765/api/pause in a browser.
  If it does not, open "Check Relay" in the Start menu and say Y to start it.
- An error in Claude Code that says "hook" (a small program Claude Code runs): Relay's hooks never stop a message.
  If one fails, your message is sent as it is. Uninstall Relay and install it again to fix them.
- On the Chat tab, the chip needs the Claude desktop app in front and its window not minimised.
