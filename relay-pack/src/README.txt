RELAY KIT
=========

Quick start (about 10 to 15 minutes, once)
------------------------------------------
Have ready: the PIN from the person who invited you (like ABCD-2345). You also need your own Anthropic API key with
some credit (the key is required). The setup shows you how to get one.
1. The easy way: double-click Relay-Setup.exe (the download page gives you this one file; it may also be in this
   folder). A window opens and asks one thing at a time. If Windows says "Windows protected your PC", click
   "More info", then "Run anyway". If there is no "Run anyway", Smart App Control is on for this PC and the setup
   cannot run there: ask the person who invited you.
   The second way: double-click Install-Relay.cmd (first unzip RelaySetup.zip if that is what you were sent). Keep
   the window open until it says "DONE. RELAY IS INSTALLED." Ignore any "restart your shell" line: the window hides
   them.
2. Type the PIN when it asks. It may be the same PIN once more, the one you downloaded with: that activates Relay
   on this PC. In the second way every step is numbered ("Step 3 of 13"), with one plain line before it and a result
   line after it.
3. Paste your Anthropic API key (nothing shows while you paste). No key yet? Open
   https://platform.claude.com/keys/api-keys and sign in, then buy at least 5 US dollars of credit at
   https://platform.claude.com/spending/billing, then press "Create key" and copy it straight away (it is shown only
   once). Relay tests it with one tiny call that costs a fraction of a paisa, and says in plain words if the key is
   wrong, has no credit, or Anthropic cannot be reached. You can paste again. Setup does not go on without a working
   key. Only if you are offline or Anthropic is busy can you save the key untested; the list at the end then says NOT
   TESTED. See "What it costs" and "Your messages and data".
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
   prints the same list and offers to finish what is left: the key, activation, starting Relay, the by-hand steps.
   - Claude Code: send any message in a chat you already have open. A one-line Relay note appears. No new chat
     is needed: Claude Code reloads hooks by itself, and Relay adds changed instructions to open chats.
   - Desktop app: type a few words in the Chat tab box. The chip shows next to it within a second.
   - claude.ai in the browser: type a few words in a chat. The chip shows the same way.
   If one does not show, see "If something does not work" at the end.
9. Only if you want it, desktop app Code tab: open a new chat and say "refresh my pinned chats". Claude lists your
   chats and asks which to start again fresh and which to unpin. For each one you pick it writes a short handoff
   file in that project's folder, then asks you to reply "start". It opens the new chats, pins them and unpins the
   old ones. Old chats are never deleted. Approve the pin questions the app shows.

What it is
----------
Relay helps you spend less of your Claude usage. For each message it works out which Claude model fits
(Haiku for light jobs, Sonnet for most work, Opus for the hard ones), how much effort it needs, and roughly what
it will cost. You stay in charge: it suggests, you click.

What you get
------------
- A chip in your browser on claude.ai that says which model fits what you are typing (Brave or Chrome extension).
- The same chip in the Claude desktop app (Chat tab and Code tab), through a small background helper. It only
  suggests; nothing switches until you click.
- Humanize: a button under a Claude answer that opens ChatGPT in a new browser tab, types a request to make that
  answer sound more human, and sends it. It uses your own ChatGPT account, free or paid. No key and nothing to set
  up.
- Each chip shows a table of every model and effort. The pick is the deepest blue and the other cells fade the
  further they are from it, and has a white border. "now" marks what you have selected. Greyed cells are not
  offered by that app. Info, closed until you click it, explains the numbers. Close it with the x, or drag it
  elsewhere.
- In Claude Code: a hook that adds a one-line routing note to each of your messages, plus two small hooks. One
  brings changed instructions into chats that are already open; one notes when a reply is finished.
- A Code tab add-on (relay-router) that asks before a model switch that is worth making, and a set of Relay tools
  inside Claude Code (an MCP server called "relay").
- Helper agents for Claude Code: Explore and quick-edit (Haiku), builder (Sonnet), architect (Opus). Claude can
  plan on Opus and hand the routine parts to cheaper helpers. Relay never blocks a helper, but a helper with no
  model named gets Sonnet, and a clearly specified, low-risk Opus helper is moved to Sonnet.
- Relay's working rules added to your CLAUDE.md, in a marked block. Your own text there is kept.
- A skill called app-build-rules that keeps RULES.md, PROGRESS.md and LOG.md up to date in each project.
- A skill called refresh-chats that moves the chats you choose into fresh ones and tidies your pins.
- Your Claude Code setting autoCompactWindow set to 300000 (only if you had none).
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
claude-mem is optional, and Relay works just as well without it. It comes in three tiers. The setup takes the one
that fits this PC's memory, unless you pick another ("Let me choose", or -ClaudeMem Full, Light or Off):
  Tier      Best for                            What you get
  --------  ----------------------------------  ----------------------------------------------------------
  Full      more than 16 GB of memory           claude-mem as it comes, about 1 GB of memory while it works
  Light     8 to 16 GB of memory                notes, summaries and word search, without search by meaning:
                                                about 40% less memory, a third fewer Claude calls
  Off       under 7 GB, or 2 cores or fewer     claude-mem is not installed
To change the tier later, run the setup again and pick one. Picking Off removes nothing. To remove claude-mem, pick
Off there, so that no update offers it again, then run: claude plugin uninstall claude-mem@thedotmack
Please note: claude-mem uses your own Claude usage to write its summaries. If you have no claude-mem settings yet,
the installer sets its memory model to Haiku and turns claude-mem's own usage sharing off. If you already have
settings, they change only when you pick a tier yourself, and only in that tier's own keys. Relay then lets claude-mem save until your Claude limit is really used up (it would
stop at 85% to 95%): it sets claude-mem's limits to 100%, unless you chose your own, and lifts its pause in the last
15 minutes before a reset. It also hides the list claude-mem prints in the chat; Claude still gets the notes. claude-mem's paid plan is
not needed. To switch this off, put "claude_mem_full": false in Relay's config.json.
The tools come from winget, which is part of Windows. If an install fails, or winget is missing, the installer
carries on and prints the command to run later. If you say no, it prints all the commands.
To install no tools at all, run the installer with -NoTools. -NoPlugins skips the plugins on a first install.

What you need
-------------
- Windows 10 or 11.
- Python 3.11 or newer. If it is missing, the setup and the Relay Kit installer install it with winget. If that
  does not work, they stop and show the command to run.
- Your own Anthropic API key with some credit (https://platform.claude.com/keys/api-keys; credit is bought at
  https://platform.claude.com/spending/billing, at least 5 US dollars). It is required: the
  installer asks for it, tests it and saves it only as a Windows user environment variable called
  RELAY_ANTHROPIC_API_KEY. It is never written to a file. Relay uses only a key you give it, under that name. It
  never uses ANTHROPIC_API_KEY or any other key on your PC, even if you have one (Claude Code reads
  ANTHROPIC_API_KEY and can bill that key instead of your Claude subscription). Without RELAY_ANTHROPIC_API_KEY
  Relay is not complete: the end list says so.
- To add or change the key later: open "Check Relay" in the Start menu and paste it there. Or open the Start menu,
  type "environment variables", open "Edit environment variables for your account", add or edit
  RELAY_ANTHROPIC_API_KEY and click OK. After changing a key, sign out of Windows and in again.
- Set up by an older Relay? It may have saved your key as ANTHROPIC_API_KEY. Relay no longer uses that name. To keep
  using that key for Relay, add it as RELAY_ANTHROPIC_API_KEY in that same window. Neither the installer nor the
  uninstaller changes or removes ANTHROPIC_API_KEY.

How to install
--------------
1. Installing is by invitation: you open Relay-Setup.exe from the download page (or the small RelaySetup folder you
   were sent) and type your PIN.
2. The setup unpacks or downloads Relay, checks it, runs this installer and then removes that temporary copy.
3. Answer the questions. Each step is numbered and printed in plain words, and the window ends with a list of what is
   OK and what is not. To run the installer again later, run the setup again with a new PIN; the same PIN also works
   on the same PC for 24 hours. Finished steps are skipped. "Check Relay" in the Start menu shows the list any time.
4. Chats that are already open pick Relay up from your next message; you do not need to start new ones.

What it costs
-------------
Relay itself is free. With a key, only picking models uses it, and Anthropic bills you for it in US dollars.
In short: picking models, up to 300 rupees a month. Learning is over: from Relay 5.3 no reply is checked and
nothing is paid for learning.
- Picking models, up to 300 rupees a month: a short question to Haiku for the first message of a chat, or when the
  built-in rules are unsure. For a later message in the Code tab, Haiku reads the chat first: one question, and a
  second when the first says Sonnet, about 4 paise a message in our test. The handover button in the browser also uses
  Haiku and counts here. A routing question costs a few paise.
- Helper hand-off: on an Opus chat, one question to Haiku about what kind of work your message is. Long work that can
  be checked gets a note suggesting a cheaper helper; work judged on how good it looks or reads gets a note to check
  its quality. It sends your message and the last turns of the chat (never when the message or chat is private).
- Helper models: when Claude asks for an Opus helper, Haiku may read that helper's brief to see if Sonnet is enough
  (never a private brief).
  Each question costs about 0.02 rupees, counts toward the same cap and can add one to three seconds.
- No learning costs: Relay no longer checks replies, asks other pickers or retrains, so none of that is paid
  ("learning": {"closed": true} in config.json; an update closes it in an older copy too). Before 5.3, checks of
  replies ran for two weeks only, then none. Free learning from your own ratings goes on.
Relay counts at 88 rupees to the US dollar, with days and months in Indian time. Before each call it works out the
most that call could cost, and does not make it if that could pass the cap.
Change the cap in %LOCALAPPDATA%\Relay\config.json: "api_budget" (monthly_inr).
At the routing cap, and when the key cannot be used, Relay carries on with its built-in rules.
Free model offload is off. It sends nothing and costs nothing unless you add a free Groq key and switch it on. Use a
free-tier key only: Relay calls only free models, but a key on a paid (billed) plan could still be charged.

Your messages and data
----------------------
No message, file, tool result or file name goes to the person who invited you or to any Relay service.

What Relay reads on this PC:
- Claude Code (desktop Code tab and terminal): each message you send, and the chat's transcript file on this PC (the
  model, the size of the chat, the last messages and, for checks, the finished turn). While you type in the desktop
  app's Code tab, Relay also reads the app's list of Code chats to find the one you looked at last.
- claude.ai in Brave or Chrome (the extension): what is in the message box as you type, the model and effort picked,
  the rough size of the chat and how many attachments there are. For checks, after a reply finishes: your message,
  the reply, the last part of the earlier chat and the names of attachments (it does not open the files). Temporary
  (incognito) chats are not collected for checks, and what you type there is not sent for picking: the extension's
  built-in rules choose the model, with no call to the Relay server or to Haiku.
- chatgpt.com in Brave or Chrome (the extension): used only when you click Humanize. Relay types the request into the
  ChatGPT tab it opened and sends it. It reads ChatGPT's answer only when you click "Use in Claude" or "Copy" there.
- Claude desktop app (the desktop helper): the message box and the model picker, to show the chip. For checks, after a
  reply finishes in the Chat tab: your message, the reply and the last part of the earlier chat, as for claude.ai.
  Incognito chats are not collected. It only reads: it never types, clicks or sends for you.

What stays on this PC, in %LOCALAPPDATA%\Relay\data (unless the person who gave you Relay switches on message sharing, see "Sharing your
messages" below):
- A learning file with the first 300 characters of each message Relay routed, a scrambled fingerprint of it, the
  pick, ratings and check results (a short reason for a check can mention what was in the chat).
- A list of replies waiting to be checked. For Claude Code it holds no message text, only where the transcript is.
  A claude.ai or Chat tab reply waiting for its check is stored as text until it is checked, for 3 days at most. Old ones are
  deleted by Relay itself, so if Relay was not running, they go about half a minute after it starts again.
- Uninstalling deletes this folder.

What goes to Anthropic, under your own key (the same company your Claude chats already go to):
- Picking: the text of the message. In the browser and the desktop app this can be the draft you are typing, before
  you send it (not in a temporary chat in the browser).
- Picking a later message in the Code tab: also the chat's first message, its summary if the app has shortened the
  chat, and the last three turns (your messages, Claude's replies, how many tools ran and how many failed; no tool
  output). Long text is cut short. This can happen while you are still typing. With two chats side by side, or a new
  chat with a long first message, Relay can read the other chat. If it spots private details in your new message or in
  those parts, it sends none of this and picks from its built-in rules.
- The handover button: the text of that chat (in a temporary chat the summary is asked for inside that chat instead).
- Checking: your message, recent text of the chat and the reply. Depending on the reply, Relay either asks for a
  second answer and compares the two, or reviews what was done. When Claude Code used tools or you attached files,
  this can include attached file text, what the tools were given, what they read or printed, errors, and your next
  message. Long text is cut short. Images are not sent.
Relay does not send text for picking or checking when it spots private details in it (ID, card or bank numbers, keys
and passwords, phone numbers, email or street addresses, health or money details). It looks for these by pattern, so
it can miss some. If only your next message has them, that message is left out of the check.
You can list private names in %LOCALAPPDATA%\Relay\data\private_terms.txt, one per line (lines starting with # are
skipped). Relay then never sends text containing them to free cloud models.

What goes to OpenAI (ChatGPT), only when you click Humanize: the answer or text you chose, typed into your own
ChatGPT account. The browser extension may open claude.ai and chatgpt.com; it uses chatgpt.com only for this.

What goes to the person who invited you, only when an install goes wrong: the step, the error, the last part of the
setup's log, your Windows version, free disk space and memory. Keys, PIN, your user name and email addresses are
taken out first. They can see that it came from you. An install that works sends nothing.

What is pooled with other Relay users, as numbers only (counts and daily totals):
- From time to time while it runs, Relay sends how often a model was good, OK or not enough, from your ratings and
  its checks, grouped by task type, rough message size, whether there was an attachment, app (Code or chat), model
  and effort. With it go a random number made for this install, the sharing version and the date. No messages, no
  scrambled copies of them, no names or files (unless the person who gave you Relay switches on message sharing, see below). In return
  Relay gets the combined counts of the other users, so everyone's picks get better.
- Only real Relay PCs may share, and you do nothing for it. With each round Relay sends, to the learning service
  only, the signed activation proof that your PC already holds from activating: your invite id and a scrambled
  (one-way hash) ID of this PC. Never your PIN. The service checks the signature and that your invite still stands
  (so when the invite is cancelled, sharing stops too). It then ignores the random number above and files your
  counts under a one-way hash of your invite id, so one invite counts as one install.
- How the picker did on your first messages: how many, which models it picked, how many used another model or were
  disliked, and what its calls cost. Numbers only, with the round above. This pooling stops when the person who gave
  you Relay switches learning off; the two lists below do not.
  Plainly: the invite id is in what is sent, so the owner, who knows which invite is whose, could match your counts
  to your invite. The counts stay anonymous to other users, and still contain no messages. Switch sharing off (see
  below) if you do not want that.
- Your saving totals. About once a day Relay also sends, for each of the last 40 days, how many requests you made and
  what they cost in US dollars at list prices with Relay and without it (split into the four parts of the difference).
  This is so the saving shown on the public page includes your use too. They are numbers only: no words, no file
  names, no paths, no chat names. The same proof as above goes with them, so the owner could tell which install they
  came from. The figure shown publicly is the pooled one for everyone, and shows no dollar amounts. Only days from the
  moment Relay was activated on your PC are counted. Turn this off with "shared": {"savings": false}, or turn all
  sharing off with "shared": {"enabled": false}.
- Your daily use counts (from Relay 5.2). With the same round Relay sends, for each of the last 40 days since Relay was
  activated on your PC: how many messages Relay picked a model for, how many times its pick was on your screen, how
  many of those you followed (the model you used was the pick or one step from it), how many picks were Haiku,
  Sonnet, Opus and Fable, and your Relay version. Numbers only: no words, no file names, no paths, no chat names, no
  times finer than the day. The same proof as above goes with them, so the person who gave you Relay sees these counts
  next to your invite, to see whether Relay works for you. Nobody else sees them. Turn this off with
  "shared": {"friend_stats": false}, or turn all sharing off with "shared": {"enabled": false}.

Sharing your messages (the person who gave you Relay decides, you can stop)
-----------------------------------------------------------------------------
- From Relay 5.3, with learning closed, no message is ever shared, whatever the switch says. What follows is how it
  worked in older copies.
- What: the person who gave you Relay may read the messages you send to Claude, to make Relay's picks better. This is
  separate from the counts above. It is off until that person switches it on.
- When: only while that person has it switched on. Relay then shows one information window with only an OK button
  (there is no question). Nothing is sent before that window was shown on this PC and you closed it, and never
  anything you sent before that. If the window cannot be shown, nothing is sent and Relay tries again later. If it
  is switched off and on again later, the window is shown again.
- What is sent: your messages (Code messages cut to the first 300 characters, chat messages to the first 2,000) and the
  model Relay picked (and the other two pickers' picks), with the model that answered, the effort and the task
  type. Not sent: Claude's replies, your files, messages you were still typing, and any message where Relay spots
  private details (it looks by pattern, so it can miss some).
- Who can read it: the person who gave you Relay, and Claude when they work on it. Each message is filed under the
  first 8 characters of a number made from your invite, not under your name, but they can tell which invite is
  yours.
- How long: it goes on until that person turns it off. Then everything sent is deleted. There is no end date.
- How to stop: double-click "Message Sharing.cmd" in %LOCALAPPDATA%\Relay, type stop, and what was sent is deleted
  from the service. After that nothing is sent and no window is shown, even if the person switches it on again, until
  you open "Message Sharing.cmd" again and type start. Or set "shared": {"messages": false} in config.json. Relay
  works the same either way.

What else leaves this PC: once, to activate, your PIN and a scrambled ID of this PC; the hourly access check below;
about once an hour while Relay runs, a question to the invite service whether learning and message sharing are
switched on (it sends no data, but like any request it shows the service your IP address); opening the Relay window, which asks
the invite service the same question as the hourly access check (is an update out, is your invite still valid); and the Update
button, which downloads the new version. Relay listens only on this PC (127.0.0.1, port 8765).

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
- Sharing off: "shared": {"enabled": false}. Nothing more is pooled, and at its next round Relay removes the combined
  counts. You can also install with -NoShare.
- Only the saving totals off: "shared": {"savings": false}. The rating counts carry on.
- Only the daily use counts off: "shared": {"friend_stats": false}. The rest carries on.
- Paid picking off: "smart_router": {"enabled": false}. Relay picks from its built-in rules and the handover button
  stops working.
- Helper notes and models off: in "helpers", change "handoff" (both notes), "bar" (the quality note) or "model_hook" (helper
  models) to false. If there is no "helpers" section, add "helpers": {"handoff": false, "model_hook": false} with a comma.
With reply checks and paid picking both off, Relay does not use your key. An update keeps these settings.

Activation, and switching access off
------------------------------------
- Relay works on the one PC you activated with your PIN. A copy of the Relay folder on another PC does not work.
- About once an hour while you use it, Relay checks with the invite server. It sends only your invite id, a
  scrambled ID of this PC and a random number. No messages, names or files. The daily use counts, saving totals and
  rating counts are sent apart from this check: see "What is pooled with other Relay users" above.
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
- An update never asks for your key and keeps your settings. If you have no RELAY_ANTHROPIC_API_KEY, it tells you
  that Relay needs a key and how to add it ("Check Relay" in the Start menu). If your Relay is from before reply checks, the update
  adds them to config.json, switched on, and tells you so.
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
- Opening it asks the invite service the same question as the hourly check and sends nothing else. It never tests
  your key; only the Check again button does, with one tiny call on your own key.

How to pause it
---------------
- Open Relay on your Desktop and press Pause. Press Start there to run it again. It stays paused when the PC
  restarts, until you start it. There is a Pause Relay button too: press Info in the box Relay shows in the desktop
  app or the browser. Starting again is always from the Relay window.
- While paused Relay does nothing: no suggestions, no checks, no recording, no sharing and no spending on your key. Two
  things still run: the hourly check of your invite, and the Update button when you press it.
- To pause for an hour only, open PowerShell and run:
      Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/api/pause -ContentType application/json -Body '{"minutes":60}'
  and this to resume:
      Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/api/resume -ContentType application/json -Body '{}'
- To switch the Claude Code part off for good, set "code_tab": {"chip": false} in config.json, or run the
  uninstaller.
- To stop it for this session only: end the "python" process called pythonw.exe that runs server.py from the
  Relay folder (Task Manager, Details tab).

How to uninstall
----------------
      powershell -ExecutionPolicy Bypass -File "%LOCALAPPDATA%\Relay\Uninstall-Relay.ps1"
It stops Relay, closes the Relay window, removes the two Startup shortcuts, the Relay and Check Relay shortcuts (Desktop and
Start menu) and the older "Update Relay" and "Relay On Off" Desktop shortcuts if still there, removes only what Relay added (the three Relay hook entries, the add-on's folder in CLAUDE_CODE_PLUGIN_DIRS, the two env
values above if still unchanged, the "relay" tools and the Relay block in your CLAUDE.md), asks before removing Relay's own key
(RELAY_ANTHROPIC_API_KEY), and deletes the Relay folder (if it could not change settings.json, it keeps the folder
and says so). It never removes ANTHROPIC_API_KEY, and Relay never uses it: if an older Relay saved
your key there and nothing else uses it, delete it yourself under "Edit environment variables for your account".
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
- A hook error in Claude Code: Relay's hooks never block a message; if one fails, your message goes through
  unchanged. Uninstall and reinstall to refresh them.
- On the Chat tab, the chip needs the Claude desktop app in front and its window not minimised.
