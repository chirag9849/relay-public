# Relay desktop helper (chip for the Claude app's Chat tab and Code tab)

Files
- `DeskHelper.ps1`: the helper (PowerShell 5.1, .NET UI Automation, a WinForms chip window).
- `config.json`: settings (auto switch on or off, 85% bar, new chat text limit, long chat limit, action button names; `settle_ms` when only this helper should wait differently).
  Optional keys with built-in defaults: the attachment names (`attach_remove_rx`, `attach_file_rx`, `attach_strip_rx`, `pasted_rx`,
  `pasted_count_rx`, `attach_above_px`), what the picker offers until its menu is read (`picker_models`, `picker_efforts`) and
  `alive_file`.
- `standin.ps1`, `driver.ps1`, `test_deskhelper.py`: tests against a stand-in window (never his real app). Tests start
  everything hidden (`-WindowStyle Hidden`, CREATE_NO_WINDOW, stand-in without a taskbar button; the stand-in and the
  test chip both at opacity 0, because at 1% they showed on the owner's screen as a faint box; the stand-in also has the
  no-activate style, so Windows never hands it the owner's keyboard), never bring a window to
  the front, run with `-NoAuto` unless a test is about auto switching, point the heartbeat and clipboard at a temp
  folder, and kill every process in a cleanup, at module end and at exit.
  `driver.ps1 -Action paint` reads each table cell as painted (edge colour, ink at the right end where `now` sits); the
  state file carries `info_open`, `layout` (row kinds, top to bottom), `split_tip` and `table_style`.
  The stand-in's effort menu says Low, Medium, High, Extra (with a description), Max, after a decoy `Extra usage` item;
  `-Missing` takes model or effort names. `driver.ps1 -Action shot -Name <png>` saves a picture of the chip window.
  `FitTests` lay out every kind of row with the longest realistic texts at 100, 125, 150 and 175 percent (`-TestScale`) and
  check that the state file's `clipped` list is empty (every text inside its control, every control inside the chip, none
  on another) and that the chip is on the screen. `-TestScale` imitates a scaling on one screen; moving between screens of
  different scaling is not tested.
  Run only from this folder with `python run_hidden.py test_deskhelper` (or `test_deskhelper.Class.test`). It runs
  them on a Windows desktop that is never shown, so no test window can take your typing (28 Nov 2026: one received two
  keypresses). Run any other way, the window tests refuse.
- Started hidden by `powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File DeskHelper.ps1 -NoAuto` (the sign-in task, the Startup shortcut, Check Relay and the Relay window all run exactly that; `..\Start-DeskHelper.vbs` is kept for old callers only, a Windows with no VBScript cannot run it). Add a Startup shortcut only after he says yes.

What it does
- Polls every 700 ms. UI Automation work only happens while the front window belongs to process `claude` and either tab is
  showing: the radio "Claude" selected is the Chat tab (`surface` "desktop"), not selected is the Code tab (`surface` "code";
  same Edit box "Write your prompt to Claude" and the same "Model: ..." button). Otherwise it looks every 1.4 s, about 2 ms a time.
- Searches read only the page that holds the message box (`$script:page`), not a page open in the pane beside it (28 Dec 2026: that
  page had 4,145 of the window's 4,207 texts and cost 3.5 s before every `/route`). The app's menus are looked for in the whole window.
- Reads the draft (Value pattern). A draft is 3 characters or more, or an attached file without any words (only files or pictures: one line asks for words and no pick is asked for; a pasted block gets a pick); adding or removing a
  file counts as a change (`Get-FileSig`: the "Remove ..." buttons beside the box, looked at every 1.5 s, less often on a slow page).

Waiting for the finished prompt (rule 70)
- While the draft changes the chip shows a small spinner ("Relay is waiting for you to stop typing") and calls nothing.
  Only when the draft has stayed the same for `settle_ms` (`SETTLE_MS` in `..\ext\logic.js`, 2000, the extension's too; `settle_ms` in the config or `-SettleMs` overrides) it calls
  `POST /route` once. Typing again goes back to the spinner and drops the old picks. `POST /draft` is sent only for a settled draft.
- A later message in the Chat tab goes with the last exchange (`history`), as the extension's: Claude's last answer (about 1,500
  characters) and his message before it (about 600). It is read from the page once, for that one call (`Get-LastExchange`), never on a
  tick, for the fast ask or in a temporary chat, and it is never stored or logged.
- Loading words (rule 97): just before that full call the words change to "Relay is working out the pick" (a first-paint table
  stays under them). No answer in 6 s: the words stay and it asks again, twice at most (`Request-Again`, the same way as for a late
  Opus). After that, or when the server is down, it tries every 5 s and shows nothing until an answer comes; a changed draft starts fresh.

Moving the chip (rule 97)
- Drag it by its background or any text (not a button); it stays on the screen, and the place is kept as an offset from the
  message box in `deskhelper_place.json` next to the rated file (`-PlaceFile`). Double-click a text or the background to reset it.

Sizes (owner, 28 Nov 2026: no text out of bounds)
- Every size comes from the measured text or grows with the Windows scaling. A long line wraps and its row gets taller;
  nothing ends in a Windows ellipsis. Hover text is broken into lines of about 80 characters.
- A helper that is already running keeps its old code: a change shows only after it is restarted.

Layout, top to bottom (owner, 28 Nov 2026: far less text; nothing else is shown)
1. Header: `Relay` and a small cross (its accessible name is `Close`). While loading, the loading words are the header.
2. Only when they apply: the long chat warning, the switched notice with Undo or "could not switch", a short message.
3. The table, the largest type on the chip, with the pick in words just above it in bold gold: `Best pick: <model>,
   <effort>`. It ends `, even counting the switch` (or `, even counting the cache` when the pick is on his current model)
   only when the server really compared those costs: the chat has history, the current model is known, the pick is at least
   85 percent sure, and it is not simply the router's own sure pick (the same rule as the extension's `countedNote`).
4. Code tab only, when the server sent `split`: the split line, then `Add to my message` and what it adds.
5. Footer in the smallest dim type: `router_cost.short` (what the pick cost, and whether it ran on local Claude or the API) and an `Info` button.
6. Info, closed by default; it opens and closes on its button and is closed again for a new draft and after Close. In
   order: what a cell means (100 = the `base` model and effort), what the gold box and `now` mean, that the costs assume
   the chat is still cached (only when the pick line says "even counting"), `router_cost.text`, the long `split.text`, and outside the Code tab "Helpers run only in the Code tab." with Copy. A month figure or limit in an older server's router text is cut out.
- The score (`score`) is not shown.

The table and "now" (rules 71, 75, 83; server v4.1 and v4.2; owner 28 Nov 2026)
- The chip reads `grid` (20 cells) from `/route`.
- The full table is always on the chip: no quick picks and no toggle. Models are the columns (Haiku, Sonnet, Opus, Fable),
  efforts the rows (low, medium, high, extra, max; the server's id for extra is `xhigh`), every cell with conf and index (`93% (dot) 13`, `*` when the
  confidence comes from his own ratings). Nothing is capped. A click sets model and effort in the app's picker (same
  model: only the effort is changed). Close hides the whole chip for this draft (a changed draft brings it back).
- The pick cell has a 3 px gold edge, a small `BEST` tag, bold type and 12 pt against 10 pt in the other cells. It is the
  only gold edge.
- Heat map (the same shading as the extension): d = columns apart plus rows apart from the recommended cell, capped at 4;
  level 1 - d/4. Backgrounds for d 0 to 4: `#1a63ee`, `rgb(24,84,200)`, `rgb(19,63,150)`, `rgb(15,43,100)`, `rgb(11,25,55)`.
  No recommended cell: every cell is d 4. Text is white on the pick, off-white on the other shades.
- Cells the app's picker does not offer are greyed and say `, not in this app`, never hidden. What the picker offers comes from
  config (`picker_models`, `picker_efforts`) until his first click on a table cell; after that switch the helper opens the
  model menu once, reads the model and effort names, and closes it again (fail soft: on any problem the config lists stay).
  Showing the chip never opens the menu. A model missing from the lists is greyed until then, except Fable: until the menu
  was read in this run its cells can be clicked; that click reads the menu first, then picks Fable, or says
  `Fable is not offered here`.
- The cell he is on has the small word `now` inside it and a thin dashed edge; its accessible name ends in `(now)`. A pick
  that is also current has the pick style and `now`.
- Rule 83: the table stays after any switch (his click, the Undo, an automatic switch, in both tabs). The
  `Switched from Opus.` notice with Undo sits above it. It stays when he is already on the best pick. It goes away only
  when the draft changes (spinner, then a fresh table) or he presses Close.
- Placement: above the composer at its top right corner (right edges in line), and always entirely on the composer's screen. When there is not enough room above, the chip
  is clamped to the top of the screen and then overlaps the composer.
- An older server without `grid` and `choices` still works: the old three buttons (`Haiku low (dot) 2` ...), hidden when his
  model already fits.
- Switching: ExpandCollapse on the "Model: ..." button, select the radio whose name starts with the model name (looking
  inside "More models"), verify the button name changed, set the effort (best effort), collapse the menu. Failure shows
  "Could not switch, pick it yourself" for 4 s and leaves the menu closed. For `xhigh` the app's menu item and button say
  `Extra`: the helper matches that word, alone or with a description after it (the old `Extra high` and `X-High` too),
  never `Extra usage` and the like. When only the effort changes, it checks the button name afterwards.
- Brand-new chat (Chat tab only) and `conf >= 0.85`: it switches by itself (once; Undo stops it for that draft; `-NoAuto` or
  `"auto_switch": false` turns it off). The Code tab never switches by itself.
- Events (best effort) to `POST /event` with the keys the server keeps (`event`, `value`, `model`, `effort`, `surface`):
  shown, switched, undone, failed, long_chat (the server still accepts the old dislike and rating events; nothing sends them since 28 Dec 2026). No message text is sent in events.
- Code tab sends: when the box empties it posts `/sent {surface: "code", text, pick, ago_ms}` to the local server only:
  the message that was in the box, the pick that was on the chip (`"none"` when none had appeared) and how long ago the box
  was last seen holding it. The server records it only against a message the Code hook logs within a few seconds, so a
  draft that was cleared records nothing.
- Never types, never takes focus (WS_EX_NOACTIVATE, MA_NOACTIVATE), never blocks Enter. The only text it ever writes into the box is
  `split.how`, after his click on "Add to my message", Humanize's whole-document request, after "Whole document", and its result, after
  "Use in Claude" in ChatGPT. That last one is also the only thing it ever sends (rule 297, `Step-HumanSend`).

Pasted blocks and attached files (rule 76)
- At the moment of the `/route` call it reads thumbnails around the composer (up to `attach_above_px` above it, in its column)
  from UI Automation and sends `pasted` (preview text, up to 20,000 characters), `pasted_chars`, `files` (`name`, `kind` empty,
  `bytes`, up to 50) and `attachments` (thumbnail count). Names longer than 120 characters are shortened in the middle and keep
  their extension.
- What it looks for (all regexes in config, case-insensitive): one Button per thumbnail named like `Remove ...` (`attach_remove_rx`,
  gives the count; without one nothing is attached, whatever file names the chat shows); a name containing a file name with an extension (`attach_file_rx`, a leading `Remove ` or `Open ` is
  stripped by `attach_strip_rx`) with a size text such as `2.0 MB` close below it; a pasted block starting with `Pasted`
  (`pasted_rx`) with its preview text below it and a `120 lines` or `3,400 characters` text (`pasted_count_rx`; lines are
  counted as 60 characters each when no character count is shown).
- Fail soft: a name that cannot be read only means that thumbnail counts through `attachments`, and the server then counts it as a
  typical file. A bad regex or a UI Automation error sends zeros and the helper carries on.
- NOT VERIFIED LIVE: the real element names and layout of the Claude app's thumbnails. The defaults above are a guess matching
  the stand-in. They need one read-only dump of the live composer with a pasted block and a file in place (needs his yes), then
  the config values are set to the real names.

Split card (rule 77, v4.2)
- When `/route` returns `split`, the Code tab shows `<title>. <gain>.` under the table (an older server without them:
  `split.text`). Under it, the button "Add to my message" and one dim line, `split.adds` (without it: `Adds: ` and the start
  of `split.how`, at most 90 characters, cut at a word and ending ` ...`); a long line wraps; all of `split.how` is the
  tooltip of both. The button appends `split.how`
  to the draft (two line breaks first), only on his click; if the box refuses the text the text is copied instead and the
  chip says so. The button and its line disappear once the draft contains `how`; the split line stays. In the Chat tab the
  split is only inside Info, with "Helpers run only in the Code tab." and a "Copy" button for `how`; nothing is typed.

Heartbeat
- Every 10 s (`-AliveMs`) it writes `..\data\deskhelper_alive.json` (`pid`, `ts`, `tab`; path from `-AliveFile` or config
  `alive_file`). The Relay hook reads its age (under 30 s) to know the chip is running. Tests always pass a temp path.

Cost, paused and draft in the Chat tab (v4)
- Missing effort, confidence or cost is left out. Rows wrap onto a new line instead of growing past 640 px (840 px with the table).
- `/route` with `paused: true`: nothing shown, no `/draft`.
- `POST /draft {text, surface, model, effort, chat_tokens}` once per distinct settled draft of 40+ characters, fire and forget.
- A tick that fails (a UI Automation element went away) no longer hides the chip; three failed ticks in a row do. Before, one
  bad tick rebuilt the chip and a click landing at that moment was lost.
- Tests: the stand-in reads `cmd.txt` ("1 send", "2 stream", "3 done") to fake a sent message and a finished reply, `-Attach`,
  `-Paste` for thumbnails and `-ReadOnlyBox` for a box that refuses text.

How "new chat" (`first`) is detected
Using one cached UI Automation search per query (at most every 3 s): `first` is true when, in the composer's
column and above it, there is no message action button (Copy, Retry, Give positive/negative feedback, Edit) and the
visible text is at most `new_chat_max_chars` (200) characters (the greeting). Unverified on the live app. If those
buttons are not exposed by his app, `first` would be true too often; set `"auto_switch": false` in `config.json`
(or pass `-NoAuto`) and the chip then only offers a click. Chat tab only.

Long chat (D5, version 1)
`chat_tokens` = characters of all Text elements in that column / 4. Past 60,000 the chip adds "This chat is long: a
fresh chat would cost less per message" for 12 s, once per chat (chat key = window title plus the first text).
A virtualised chat shows only part of its text, so this under-counts and warns late rather than wrongly.
In the Code tab the server uses the chat's real size instead (the last request in its transcript) for the costs and
the stay-or-switch line, when it finds the chat that logged the message or was focused last.

Run for a live test (only after he says yes)
1. Make sure the Relay server is running (`relay\Start-Relay.bat`) and `POST /route` exists.
2. Open the Claude app, Chat or Code tab, with the window in front.
3. In a normal PowerShell window: `powershell -NoProfile -STA -ExecutionPolicy Bypass -File "<Relay folder>\relay\deskhelper\DeskHelper.ps1" -StateFile "$env:TEMP\deskhelper_state.json" -LogFile "$env:TEMP\deskhelper.log"`
4. Type a draft; after about 2 s without typing the chip shows the picks above the box. Stop with Ctrl+C or `Stop-Process` on that PowerShell.
   `$env:TEMP\deskhelper_state.json` shows what it sees (tab, first, tokens, chip text, spinner, grid_shown, attachments).
Hidden start for daily use: run the `powershell.exe ... -WindowStyle Hidden -File relay\deskhelper\DeskHelper.ps1 -NoAuto` line above (stop it from Task Manager, powershell.exe).

## v6: usage index, router cost, first paint, SUI look

- No rupee prices per model. Labels show the server's `idx` as a price (100 is 1x, an Opus reply at the effort he has set); the no-table
  fallback also shows `idx_text` in its pick line. The request now carries `effort` (the picker's current effort).
- The only rupees on the chip are what the router itself costs: `router_cost.short` in the footer and `router_cost.text`
  under Info. `base` says what 1x means. See "Layout" above.
- One answer (rule 244): after `quick_ms` (600) of quiet the helper sends `fast: true` and keeps the free offline pick as a
  stand-in, never shown while the full call (at `settle_ms`) may still answer. `opus: late` keeps the loading words up and asks
  again, twice at most. Only a failed full call shows the stand-in, and then it is final. `-QuickMs 0` turns the stand-in off.
- Look: the same SUI colours as the extension chip (black panel, blue heat map, dim small lines, a gold edge on the pick).

## Free answer row (Chat tab, rule 237; one small row or none since 28 Dec 2026)

- Shown only when a free model can do the message: the button "Free answer" and "A free model can do this. Saves your Claude
  usage." beside it. Otherwise (it cannot, private text, free models off, paused) there is no row and no dimmed button.
- It waits for `POST /free_brain`, so it never appears and goes away again. If that route is missing or fails, the offer in the
  `/route` reply stands. An open Free answer panel is not closed by this.

## Humanize (28 Dec 2026; docs/2026-12-28-humanize-design.md)

- "Humanize" is a small button of its own at Claude's last answer, right of the last item in the row under it (Copy and so on), and
  never on the chip. It shows once the answer is finished (no Stop button, no "Claude is responding"). The row is looked for every
  3 s, less often when the page is slow to read (`Find-AnswerBar`: the ToolBar with a Copy button; a code block's Copy is in none). Every
  tick reads only its place (`Update-HumanButton`). The button goes away while the page scrolls, when the row is off the page or
  under the message box or the chip, when another program is in front, and while Relay is paused.
- A click reads the whole last answer (`Read-LastAnswer`, the reader of `ChatCapture.ps1`, also with `capture_chat` off; nothing
  is saved or posted to `/chat_turn`). If a part is missing, unfolded or unclear nothing is sent: the panel asks him to press Copy under
  the answer and for 2 minutes takes the next copy made in the Claude app by itself (`Test-ClaudeCopied`; a copy made in another program is
  not read). "Use copied text" works on any text. Passwords, keys and card numbers ask first (`Test-Secret`, the shapes of `ext/logic.js`).
- `POST /humanize/job` with the text and, once the Claude chat's address has an id, `chat` (that id, hashed): one Claude chat keeps one
  ChatGPT chat. Then the default browser opens the address, only if it starts with `https://chatgpt.com/`. Then
  `GET /humanize/result` every 1.5 s until the panel is closed, a 404, five failures in a row or 30 minutes. Still waiting after
  12 s (no extension in that browser): the request goes on the clipboard and the panel says to press Ctrl+V in ChatGPT. Sent, but
  nothing back after 2 minutes: the panel says so and what to do.
- The panel first asks "All of it" or "Only the marked part": what he has selected in that answer is read through the page's TextPattern
  (`Read-HumanPart`; tried on a Chromium window, not in the app itself). If it cannot be read, "Use copied text" takes a part he copied.
- The result, his click on "Use in Claude" in ChatGPT, is sent to the chat it came from (rule 297, `Step-HumanSend`): `Get-HumanUse`
  (or `$DocUse`), then the text. When the app is not in front or shows another chat, `claude://claude.ai/chat/<id>` opens it. It sends
  only with that chat open, Claude not writing (it waits `-HumanWaitMs`, 2 minutes) and nothing but this message in the box, by one
  Invoke of the "Send" / "Send message" button, never a key; chat and box are read once more right before it. His own words or files
  stay, the text is added and not sent. No chat id, or two message boxes on screen (split view: the address does not say whose box it
  is): it goes in no box, the panel offers Copy. No such button or any other doubt: it stays in the box and the panel says "Press Enter
  to send it". "Sent." only once the message is seen in the chat. Such a turn is not posted to `/chat_turn`. "Close" stops a waiting one.
- The chat is noted when the answer is read (`Send-LastAnswer`). If he opens another chat while the panel still asks something, it closes,
  and a press that comes sooner sends nothing. "Use copied text" later on is a new request, for the chat that is open then.
- The panel is a never-activating window: beside the message box while Claude is in front, otherwise in the screen's bottom right corner.
- A whole document: when the last answer mentions an artifact, presentation, slides, a deck or a .pptx, .docx, .pdf or .html
  file (`Test-HasDocument`), the panel has a "Whole document" button too. It (also offered when the
  answer cannot be read) puts `$DocAsk` in the message box and never sends it (copied instead if the box refuses). An answer or
  copied text with `$DocMark` ("Full text for Humanize:") in its first 400 characters goes without the mark and without a
  question, and `$DocUse` goes before the human version. The three texts are the same as in `ext/logic.js`.
- The first click explains it and asks. "Hide this button" and Info > "Show Humanize" / "Hide Humanize" are kept in
  `deskhelper_humanize.json` next to the rated file.
- Texts are never logged or put in the state file.
- Code tab (`Read-FeedAnswer`): the app's last message, with what Claude wrote between its tool calls but not the tools' lines, output or
  cards. The app keeps only the parts near the screen, so the start of a long answer is often missing: then the Copy way above.

## The glass over Stop (rule 262, 29 Dec 2026; `StopHatch.ps1`, the website's twin is `ext/stopguard.js`)

- While the app shows its Stop button beside the message box, a small glass hatch lies over it (6 px more on each side). A click on it
  only shakes it. A mouse moved onto it shows "Slide up to stop, or press Esc 5 times" until it leaves, 2.6 s at most (without the Esc part while Esc is not held). Dragged up 34 px it is fully open; let go past 55% it stays open, else it
  falls shut. Open: every click goes to the app. It falls shut after 5 s (`-HatchOpenMs`) and goes with the Stop button.
- The keyboard: while the glass is there it holds Esc, the app's own stop key (`RegisterHotKey`; no key is watched or logged). Five presses,
  each within 1.5 s of the last, lift it open ("Esc 2 of 5"); one more presses Stop. A held key counts once. Enter and Space count the same way
  while Stop itself has the keyboard. The press that stops also shuts the glass, so one Esc too many cannot stop the next answer. Esc is held on any other button of the page too, but not in a menu, list, dialog or another text field,
  which use it themselves, not while the draft ends in a "/" or "@" word, not with a keyboard language that composes words (Chinese, Japanese,
  Korean, Vietnamese, Indian ones), and not in another program.
- While he records his voice (the microphone button is called "Stop dictation"), Esc is not held: one press ends the recording, and
  Claude's own code keeps that Esc away from the answer.
- With a draft in the box the app shows Send instead of Stop, but Esc still stops Claude. While its text "Claude is responding" is on the page
  the same five presses count, with the hint and no glass; then Esc is let go for 5 s and the next press is the app's own.
- It presses Stop only for that last key, never takes the focus and asks nothing of the server.
- Once there it goes only on proof: the answer ended, Send took Stop's place, another program's window lies on Stop, Claude's window is
  minimised, Relay is paused, or it is turned off. Another program in front changes nothing while Stop can still be seen and clicked, and
  neither does a failed reading, a slow tick or a fault of the chip. After 5 s without one good reading it goes, so Stop works as always.
- Two threads of its own, in the screen's real pixels (his screens have two scales): one reads the button each 0.1 s, one draws. The helper's
  tick only tells it which box and window. While Stop cannot be seen the app's page is not read at all.
- Split view (31 Dec 2026): each message box on the page has its own Stop and its own glass (`Pane`). The page is searched once for all of
  them, and only when something changed or each 30 s. Esc is held once, for the chat that has the keyboard: if that one is not answering, Esc
  is the app's own. If it cannot be told which chat has it, Esc stays held for the last one that did. Tests: `test_stophatch_split.py`.
- Info > "Uncover Stop" / "Cover Stop", kept in `deskhelper_hatch.json` next to the rated file.

## Relay Memory: search past chats from the app (Dec 2026)

- The helper asks `GET /memory/status` on the Relay server when the app first comes to the front, then at most once a
  minute. Only `ok: true` and `installed: true` (real JSON true) count; any other answer means "not installed":
  no button, no key, never an error. A status call that gets no answer within 2 s is "unknown": the button and key stay as
  they were and it is asked again 10 s later (4 s while starting). Every request carries `X-Relay-Client: deskhelper`;
  the server answers `/memory/*` only for that header or the extension's own origin. A search waits up to 10 s (the
  server may start the page, up to 6 s, then asks it, up to 2.5 s).
- Installed (13 Dec 2026): a small round **search button** with a magnifier (drawn with GDI+, no picture file; tooltip
  "Search my chats (Alt+M)") is its own never-activating window at a fixed place in the top bar of the Claude window,
  180 px (scaled) in from the right edge, 10 px down, while the app is in front. It is no longer a line of the chip. Dragging is optional (an offset from the app window's top left is kept
  in `deskhelper_dock.json` next to `deskhelper_place.json`); a double-click puts it back. A press opens the search
  window, a second press closes it. Tests (`-InvisibleChip`) make it fully see-through (rule 106). Windows only: the
  PowerShell was not run when it was written.
- **Alt+M** opens the same window while the Claude app is in front: `RegisterHotKey` is taken when the app comes to the
  front and released when it (and the search window) leave, on the helper's tick. If another program holds Alt+M there is
  one try each time the app comes to the front and no error; the button still works. Tests never take the real key.
- The window: borderless and topmost, under the search button (above it when the button sits low), at most 720 px (scaled) and never wider than it.
  A search box, a line with the state ("Type to search your chats", "Searching...", "Nothing found", "No clear match.
  Closest chats:", "Relay Memory is not running" with **Start it**, which runs `chatsearch page start` hidden), up to 6 rows
  (title; source and date; the snippet with the `marks` in bold) and "<n> chats · Open Relay Memory". Search from 2
  characters, 180 ms after the last key, on .NET's own threads (its own 50 ms timer looks for the answer, so the tick
  never waits); an answer for older words is thrown away. Up/Down move, Enter or a click opens, Esc or losing the focus
  closes; it also closes when the app window is minimised or closed. It works while Relay is paused (Alt+M; the chip is hidden then).
- Opening: a `url` must be exactly `https://claude.ai/chat/<36 hex-or-dash>`; the helper builds `claude://claude.ai/chat/<uuid>`
  when that protocol is registered for this user (`HKCU\Software\Classes\claude` or `HKCR\claude`) and config `memory_open`
  is `"app"` (default), else the https address. No `url` (a Claude Code session): `<page>?chat=<id>` on Relay Memory's
  own page. `Invoke-MemoryOpen` is the only place that starts an address, and only one beginning with `https://claude.ai/`,
  `claude://claude.ai/chat/` or `http://127.0.0.1:`; anything else opens nothing.
- Privacy: the search words and results stay in memory; they go only to the Relay server, never to a file, the log, the
  state file (counts only: `memory_*`) or the app's message box. The window belongs to the helper, so `Get-FrontTarget` (and
  through it the draft watcher and `ChatCapture.ps1`) never reads it.
- Tests: `MemoryTests` (fake `/memory/status` and `/memory/search` in `FakeServer`; `-OpenFile` gets the address instead of
  starting anything; `-MemoryProtocol yes|no`; `driver.ps1 -Action post|type|key`). Whether the desktop app really opens a chat
  from a `claude://claude.ai/chat/<uuid>` address has not been seen yet.

## Chat tab turn capture (on for everyone since 30 Nov 2026, rule 196)

`ChatCapture.ps1` posts each finished Chat tab turn to `POST /chat_turn` (`surface: "desktop"`) so Relay can check the
reply like a Code tab turn (rule 126). The check was removed 31 Dec 2026, rule 310: the turn is counted and its text
is not kept. `"capture_chat": false` in `deskhelper/config.json` turns it off; if the file is
missing or fails to parse, the helper logs that and runs without it. It is in the friend pack.

- Flow: the box empties (a send while watching) -> the helper waits for a new Copy/Retry button twice, no Stop button, and
  the message and reply text unchanged for `capture_stable_ms` (3000) -> reads the last user message, its reply and up to
  6000 characters before them through UI Automation (read only) -> one `Post-Async`. Prompt cut to 40,000 and reply to 80,000
  characters (start third and end), so a body stays under the server's 512 KB.
- Unsure means nothing is sent: address not exactly `https://claude.ai/chat/<id>` (a new chat must have been on
  `https://claude.ai/new`), chat changed, a button named like "incognito" or "temporary chat" on screen, the message on the
  page is not the one typed, a thinking or tool part unfolded, Relay paused (`/api/pause`), the server address not on this
  PC, any error. Chat text is in memory only; `deskhelper.log` gets "sent" or the reason (never text). The server itself
  drops private text and chats marked private.
- What it reads (claude.ai seen in Brave on 30 Nov 2026; its UI Automation form read from a copy of that structure in Edge):
  messages are Groups named "Message N of M", only the few near the screen exist; the first Text (class `sr-only`) starts
  "You said" or "Claude responded"; the thinking line is a Group of class `group/status-line`; the action row a ToolBar;
  a file a Group of class `group/tile`. All in `$capDefaults`, and config can change them. The desktop app itself was not
  read in the Chat tab.
- Tests: `standin.ps1 -Chat [-Url ...]` shows that shape (`chat.txt`: `user`, `claude`, `begin`, `append`, `block`, `status`,
  `statusopen`, `file`, `stop on|off`, `url`, `private on|off`, `bar`, `scroll top|end`; `cmd.txt` `done` adds Copy and Retry), `driver.ps1 -Action
  chatparts` reads what a reader finds, and `ChatCaptureTests` in `test_deskhelper.py` cover it. The stand-in window stays
  fully see-through, click-through and no-activate, with a test.
