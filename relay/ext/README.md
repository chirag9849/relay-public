# Relay extension for Brave

While you type a message on claude.ai, a small chip above the message box says which Claude model fits it
(Haiku, Sonnet or Opus). It only suggests: one click on the chip switches the model picker and puts the cursor back
in the message box, and an Undo button appears. It never opens claude.ai's menu by itself (until 28 Nov 2026 it
switched a new chat by itself, which took the cursor out of the box while you were typing).

It also works in Claude Code on the web (claude.ai/code and its sessions, since 5.6). A session there is never read for
size or learning.

It never sends your message (one exception, a click of yours that says so: "Use in Claude" under Humanize), never touches the Enter key in the message box, and holds no API key. The only keys it takes
are Alt+M, the keys typed in its own panels, and, while Claude is answering, Escape and a held Enter on Stop (the glass).
It reads the message box, the model picker, each finished turn on the page (see "Learning from your chats") and, for long chats, the chat text
through claude.ai's own page. All of it is read only.

It also has access to chatgpt.com, for one thing: only when you click **Humanize** under an answer, that answer is
handed to your own ChatGPT tab and sent there (see "Humanize" below).

## Put it on the desktop (this PC)

1. Open Brave and go to `brave://extensions`.
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked** and choose the folder `<Relay folder>\relay\ext`.
4. The card "Relay model picker" appears. Its ID must read `flaedcmdbiobpellclbojnliakgjkidb`. If it does, you are done.
5. Open claude.ai and type a few words in a new chat. The chip appears after you pause for a moment.

Keep the Relay server running (the Start-Relay shortcut, or it starts with Windows). Without it the chip is hidden:
when Relay is closed it goes within about 5 seconds, and it comes back by itself when Relay runs again. If the server is
only slow or answers with an error, the built-in rules pick.

After any change to the files, go to `brave://extensions` and press the round reload arrow on the card.

## Put it on the laptop

The laptop does not have this folder, so use the zip.

1. On this PC, run `python "<Relay folder>\relay\ext\build_zip.py"`. It writes
   `<Relay folder>\relay\ext\dist\relay-brave.zip`.
2. Copy the zip to the laptop (USB stick, email to yourself, or cloud drive).
3. On the laptop, right-click the zip and choose **Extract All**. Pick a folder you will keep, for example
   `Documents\relay-brave`. Do not delete this folder later, Brave reads the extension from it.
4. In Brave on the laptop: `brave://extensions`, turn on **Developer mode**, click **Load unpacked**, choose the
   extracted folder (the one that has `manifest.json` directly inside).
5. The ID shown must be the same `flaedcmdbiobpellclbojnliakgjkidb`. The same ID on both machines is on purpose.

The chip shows only where a Relay server runs, so the laptop needs Relay too. If the server refuses to write the
summary for a long chat, Haiku writes it inside that chat: Relay switches the chat to Haiku, puts the request
in the box, you press send, then click **Use this summary**.

## What you will see

- **The word "Relay", the table and one small footer line.** The table is every model at every effort. Relay's pick is
  the cell with the gold border, a "best" tag and bigger bold numbers; "now" marks what you have selected. The footer shows what
  Relay cost, with an **Info** button for the rest. If only the built-in rules answered (server slow or failing, or a temporary chat), you get a line
  with the pick and Haiku / Sonnet / Opus buttons instead of the table, and the footer says so.
- **"Switched from Opus to Sonnet" with Undo**: it changed the picker for you. Undo puts it back and Relay stays
  quiet for the rest of that chat.
- **"Could not switch, pick it yourself"**: the menu did not change. Use the picker as normal.
- **"Relay: claude.ai changed, routing paused"**: claude.ai's page no longer looks the way Relay expects. Nothing
  else happens; reload the page to try again. If it keeps appearing, the extension needs an update.
- **"This chat is long"**: over about 60,000 tokens. The button starts a fresh chat with a short summary in the box.
  You read it and send it yourself. Files from the old chat are listed so you can attach them again.

## Cost, effort and drafts (v4)

- Without a table (older server or built-in rules) the chip line shows effort and the price, for example "Relay:
  Sonnet, medium effort, 91% sure, costs 0.19x an Opus reply", and each button shows its own effort and price
  ("Haiku low 0.02x"). There are no rupee prices per model (see "Usage index and router cost (v6)" below). The index part
  is left out when the server sends none.
- When Relay is paused (by voice: "pause Relay"), the chip shows nothing and no draft is sent.
- Once you stop typing for a moment and the draft is 40 characters or more, the draft goes to the local server
  (`POST /draft`, once per distinct draft, kept in its memory only) so Second Brain can offer a better prompt.

## A new version (rule 253)

- When the Relay server says a newer Relay is ready, the chip carries one slim line, "Relay 5.4 is ready", with **Update
  now**: it opens the Relay page, where the update is installed (or the download page). The x hides it until the next day.
  The question goes to the local server at most once an hour and not while you type.

## The glass over Stop (rule 262)

- While Claude answers, a small glass hatch lies on the Stop button (`stopguard.js`). A click on it only shakes it. Slide it
  up, then press Stop; it falls shut after 5 seconds. Turn it off or on in the box's Info. Moving the mouse onto it says
  how; the line goes when the mouse leaves, or after 2.6 seconds.
- Keys: Escape five times in a row (under 1.5 s apart) lifts it step by step and opens it; a sixth Escape presses Stop.
  Enter or Space on Stop counts the same way. A held key counts once. One press on the open Stop shuts the glass again.
  While Relay is paused there is no glass. Escape is left alone in other text fields, inside menus, lists and
  dialogs, while a menu or dialog is open, while typing with an input method, and when there is no glass (except below).
- With a draft waiting, the page shows Send where Stop was. While Claude is still answering, the five Escapes are still
  held and only the hint shows; the sixth reaches the page.
- While you record your voice, one Escape ends the recording, as if Relay were not there (`data-mic-open`, the page's own mark on
  its `<head>`). It does not end the answer.

## Humanize (rule 247)

- Every finished Claude answer has a small **Humanize** button in its action row. A click asks **All of it** or **Only the
  marked part**: drag the mouse over the part in that answer, before or after the click. The card shows an example, the
  answer gets a frame, and the marked words show in the card. The question stands by the message box, always in
  view, and goes when its answer goes. Then it opens ChatGPT in a tab next to this
  one, types the request in `humanize_prompt.txt` with the answer under it, and sends it once. It uses your own
  ChatGPT account, free or paid; no key. The first click explains this and offers "Hide this button"; the button can be
  hidden or shown again under **Info** on the chip.
- An answer that seems to hold a password, a key or a card number is not sent before you say so.
- In that ChatGPT tab each finished answer is copied by itself (once; the bar says "Copied" and the line at the top "The answer is copied", at that moment) and gets **Use in Claude** and
  **Copy**. "Use in Claude" is the one click that sends (rule 297): the Claude chat it came from comes to the front (opened again if
  you closed it), and Relay sends the text there with one line on top: it is the humanized version of that answer, or of the part
  from "first words" to "last words", and Claude uses it from now on. It waits up to 2 minutes while Claude is still writing. When
  you have words or files of your own in the message box, or anything else is not sure, it does not send: the text is in the box and
  the "Human version" card says so. "Sent." shows when the message is seen in the chat. That message is Relay's, so it is not learned from.
- You can also ask ChatGPT for changes there first: every later answer gets the two buttons too, so you pick the version you
  like. They come back when you open that ChatGPT chat again later.
- One ChatGPT chat per Claude chat: every answer of a Claude chat goes to the same ChatGPT chat, also weeks later, and a new one
  starts after ten texts or when you deleted the old one. "Use in Claude" closes the tab if Relay opened it; a tab you opened
  yourself stays open.
- One ChatGPT tab for all of them: the tab Relay opened goes to the right ChatGPT chat for the next text. A second one opens only
  while Relay is still typing in the first. A tab you opened, or went on to a chat of your own in, is left alone.
- A whole document, deck or page (rule 267): when the chat holds one, there is a third button, "Whole document". It
  puts a request in the message box; you send it, and Claude writes all the text out under the line "Full text for Humanize:".
  Humanize under that answer sends it to ChatGPT, and "Use in Claude" sends the human version with the request to change
  the document. Claude decides how: facts, numbers, links and layout stay.
- If you are signed out, sign in: Relay waits up to 10 minutes and carries on. If ChatGPT does not take the text, it is put
  on the clipboard and the line at the top says to press Ctrl+V, then Enter (Cmd+V on a Mac).
- `humanize.js` runs on chatgpt.com but does nothing in a tab without a Relay job. The job is in `chrome.storage.session`
  (memory, gone with the tab); the text goes to ChatGPT and nowhere else. Which ChatGPT chat belongs to which Claude chat (the
  two addresses, no text) stays in `chrome.storage.local`, the last 1,000. The page marks it relies on are in `SEL` at the
  top of `humanize.js` (seen live on 29 Dec 2026).

## Waiting, the table, files and split advice

- **Loading, then one call (rule 70).** While you type, the chip shows "Choosing a model..." with four blue blocks,
  one lit in turn, and Relay asks nothing. When the draft has been unchanged for 2 seconds it asks the server once
  and shows the answer. A quick first answer says "Still checking, this may change" until the full one arrives; if
  the full one does not arrive (limit about 6 seconds), the quick one stays, with its table. Typing again, or
  adding or removing a pasted block or file, brings the loading line back and restarts the wait. The draft is posted for
  Second Brain only when it has settled. The wait is `SETTLE_MS` in `logic.js`, for the desk helper too. To change it in one browser, store `relaySettings` as `{ "settle_ms": 3000 }` in the
  extension's storage (allowed 300 to 10000; anything else keeps it as it is).
- **The table, every time (rules 71 and 75).** Haiku, Sonnet, Opus and Fable as columns, low, medium, high, extra
  and max as rows, every cell "93% · 13" (confidence and index). It is a heat map: the recommended cell has the
  deepest blue, and cells get fainter the further they are from it (columns away plus rows away, four steps). The pick
  also has a 3 px gold border, a "best" tag and bold numbers 2 px larger; the cell you have selected says "now" and has a dim dashed
  border. One click sets the model and the effort
  in the page's picker. Nothing is switched until you click.
- **Nothing outside its box.** When the table does not fit (a narrow window, larger text) its cells slim down and
  wrap their words. `python ext/test/run_dom_tests.py --only text_fits` checks every chip state at several window
  widths and text sizes.
- **Cells the page does not offer.** Relay does not open claude.ai's menu while you type. Only after a switch fails
  does it read what the menu lists; cells it does not offer (for example Fable, or max) then stay in the table greyed
  with "not in this app". The effort list belongs to the model set at that moment, so effort levels are only judged
  for that model.
- **After a switch (rule 83).** The table stays, with the cell you are now on marked "now" and the "Switched from
  X to Y" line (with Undo) above it. When you are already on the best pick the table alone shows it: one cell has both
  the gold border and "now". Undo still makes Relay quiet for that chat.
- **Close.** The × at the top closes the chip. It stays closed until you send or clear that message (closed over an
  empty box: until you start the next one), and Relay asks nothing meanwhile.
- **Move.** Drag the top bar. The place is remembered on claude.ai in this browser; double-click the bar to put it
  back above the message box. The chip always stays fully inside the window; when it is too tall for the room above
  the box it scrolls inside, and it covers the box only when that room is under about 220 px.
- **Pasted blocks and files (rule 72).** Before each call the chip reads the composer's thumbnails (name, kind, size
  label such as "1.2 MB", and for a pasted block its preview text and its character or line count when the page
  shows them) and sends `pasted`, `pasted_chars`, `files` (name, kind, bytes) and `attachments`. A long file name is
  cut to 80 characters with its extension kept. A block known only by its line count counts 60 characters a line. A
  thumbnail it cannot read still counts in `attachments`, so the cost includes a typical file. If the page's markup
  does not match, you simply get no file details; nothing breaks. The selectors are in `SEL` at the top of
  `content.js` (`thumb`, `thumbName`, `thumbSize`, `thumbPreview`) and can be replaced without editing code by storing
  `relaySelectors` in the extension's storage, for example `{ "thumb": ".my-file" }` (a broken selector is ignored).
- **Split advice (rule 77).** Helpers cannot run in a chat, so split advice sits inside **Info**: its text, the line
  "Helpers run only in the Code tab." and a Copy button for the ready-made instruction. Nothing is typed into your
  message box.
- **Checked on the live site (28 Nov 2026):** the message, reply, streaming, action row, incognito and picker marks,
  and how a pasted block looks in the box. Not checked: this build running there, real uploaded files, how a sent
  message shows its attachments, thinking and tool-use blocks. A pasted block alone in the box shows the
  chip too (with the server on). A file or picture alone shows one line asking for a few words, and no pick is asked for
  (31 Dec 2026).
- **Temporary (incognito) chats (28 Nov 2026).** Nothing typed there goes to the server: no `/route` (which may call
  Haiku), no `/draft`, no handover (the summary is asked for inside the chat). The built-in rules (`engine.js` with
  `policy.json`) pick the model, so the chip shows a pick without the server's table. Turns are not captured either.
  Test `incognito_no_route_no_draft`. Where the incognito page shows the model as plain text (seen 28 Dec 2026), the chip
  gives its pick with "The model cannot be switched in this incognito chat." and no "claude.ai changed" alarm.
- **A later message goes with the last exchange (31 Dec 2026).** `/route` gets `history`: the last answer (start and end,
  about 1,500 characters) and the message before it (about 600), so the picker reads "make that one shorter" with its
  chat. Never from a temporary chat, never stored. A short go-ahead ("yes, do it") still stays on the chat's model
  (`route_hook.apply_v5`). Test `route_history`.
- **Thinking and tool-use text in captured replies (28 Nov 2026, guesses).** `SEL.notAnswer` also skips elements whose
  `data-testid` contains thinking, thought, tool-use, tool-call or tool-result. If a button or summary in the reply
  is headed like "Thought process" or "Searched the web" and was not skipped, the whole turn is not sent. Neither the
  marks nor the headers have been seen on the live site. Test `learn_thinking` (written, not run when it was added).

## Search your past chats (Relay Memory)

When Relay Memory (Chat Search) is installed on this computer, a small round **search button** with a magnifying glass
sits at a fixed place in the top bar area of claude.ai (top right, left of the page's own buttons; a class in `chip.css`,
never over the chat text; tooltip "Search my chats (Alt+M)"), and **Alt+M** opens the same panel. The panel opens under
the button. (13 Dec 2026: this replaces the old Search chats button inside the movable chip, which he found a weird box.)
Dragging the button is optional; its place is kept in the browser (`relayDockPos`), a double-click puts it back, and it
is always kept inside the window. A second click on it closes the panel. Type at least two letters: the closest chats come as you type, with the
matched words in bold. Up and Down move, Enter opens (Ctrl+Enter in a new tab), Esc or a click outside closes it and
the cursor goes back into the message box. A Claude Code session opens on Relay Memory's own page in a new tab and
has a **Copy resume command** button. If Relay Memory is not running, **Start it** starts it. The words and the
results go only to Relay's server on this computer (`/memory/search`), which asks Relay Memory's page; nothing of
them is stored, logged or treated as a draft, and it works the same in a temporary chat. The service worker sends
`X-Relay-Client: extension` with these two calls; the server refuses `/memory/*` to any other website. Tests: the
`mem_` scenarios, run headless on Windows (all 138 DOM scenarios passed, 4 Dec 2026); not yet tried on live claude.ai.

## Notes

- If you press Enter right after typing, before the pause, the message goes to the model that was selected. Relay
  does not hold Enter back, on purpose.
- A record of what you picked is sent to the local server (`127.0.0.1:8765`) for the learning store. If the server
  is off, the last 500 records stay in the extension's own storage.
- Tests: `python ext/test/run_dom_tests.py` (headless Brave, a stand-in page, no real account). Claude Code on the web:
  `code_web_new`, `code_web_session`, `code_web_stop`.

## Usage index and router cost (v6)

- **Price.** Each model and effort shows its price against an Opus reply (0.5x costs half). 1x is Opus at your usual
  effort (Info names it when the server sends it). The server works it out (one shared place), the chip only prints it.
  The server's running score is not shown.
- **Footer and Info.** The footer is the server's one short cost line ("Relay cost: Rs 0, runs on local Claude",
  or "Rs 0.015 on the API (Rs 61.4 total)") and the Info button. Info is closed for every new draft and after you close the chip. Open, it explains the
  boxes, the gold border, "now" and `*`, says which router answered (rules, v5 offline, or Haiku, with its tokens and
  the rupees for that call) and holds any split advice. No monthly figure or limit is shown.
- **One answer.** The chip shows its loading line until the final pick is in, and that pick does not change by itself.
  After a short quiet (600 ms) it also fetches the instant offline pick (a free "fast" request) as a stand-in: that one is
  shown only when the full answer fails. While Opus is still reading, the chip keeps loading and asks again (twice at most).
- **Look.** The chip uses the SUI design tokens: black panel, fine dot grid, 5 px corners. The table is the largest type
  and the footer the smallest. The desk helper uses the same colours.
