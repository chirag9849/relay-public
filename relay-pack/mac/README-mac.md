# Relay for Mac

Relay sends each request to the cheapest model that can do it well, and adds helpers to Claude Code.
A copy from an invite asks once for your PIN (like ABCD-2345; the same PIN you downloaded it with, on Windows or Mac). The
public edition needs no PIN and sends nothing to anyone (shared learning is off).

## Which model is which

- **Haiku**: small and quick, for simple questions.
- **Sonnet**: the everyday one.
- **Opus**: the strongest, uses up your plan fastest.

You do not have to know which one to use: Relay tells you, on every message.

## What you need

- macOS 13 (Ventura) or newer
- Python 3.12 or newer. Apple's own `/usr/bin/python3` is too old and is not used. Install one of:
  - the official signed installer from https://www.python.org/downloads/macos/ , or
  - Homebrew: `brew install python@3.13`
- Claude Code (https://claude.com/claude-code)
- Your own Anthropic key (see "Your key" below; the installer shows the same steps)

No admin password and no `sudo` is needed at any point.

## Your key

A key is like a password that lets Relay ask Anthropic which model fits. It is separate from your Claude plan. It costs
a few paise per message, and Relay stops at Rs 300 a month.

1. Open https://platform.claude.com/keys/api-keys and sign in (make an account if you have none).
2. Open https://platform.claude.com/spending/billing and press **Buy credits** (at least 5 US dollars, by card). A new
   account gets no free credit. Credit lasts one year and is not paid back.
3. Go back to the first page and press **Create key**. If it first shows other ways to connect, press **Somewhere
   else**. Give the key a name, for example Relay, and pick no end date (a key that expires stops Relay on that day).
   Copy the key straight away: it is shown only once. It starts with `sk-ant`. Paste it into the installer.

## Install

The surest way, on every macOS version (nothing to allow, no right-click tricks):

1. Unzip the download (double-click the zip). Open the folder.
2. Open **Terminal** (Applications > Utilities). Type `bash ` (with a space), drag **install.sh** from the folder into
   the Terminal window, and press Return.
3. If macOS asks "Terminal would like to access files in your Downloads folder", click **Allow**.
4. Paste your key when asked (nothing shows while you paste; that is normal). Press Return to skip and add it later.
   A copy from an invite then asks for your PIN.
   Then choose the parts you want (all are ticked; press Return to keep them, or type a number to untick one):
   - Claude Code: Relay's pick on each message in the Code tab and the terminal (hooks, tools, status line).
   - Helpers for Claude Code: four helper agents, two skills and Relay's working rules in your CLAUDE.md.
   - Browser chip: the Relay chip on claude.ai in Brave or Chrome (you add it to the browser by hand).
   Relay itself (the server, the Relay app and your key) is always installed.
5. The installer ends with one block between lines of `=`:
   - `DONE. RELAY IS INSTALLED.` You are finished and can close the window. If Claude is open, quit it and open it
     again, write a message and look for Relay's pick. Anything left is under "When you have time".
   - `NOT FINISHED. RELAY IS NOT INSTALLED YET.` It says why and what to do. Running the installer again is safe:
     what is already done is kept.
6. Open **Relay** from the Applications folder inside your home folder (status, Pause or Start, Open chat, Take the tour, Check Relay).

Double-clicking **Install Relay.command** also works, but macOS blocks it the first time, because it came from the
internet and is not signed by Apple. See "If macOS blocks it" below.

The installer is safe to run again: an update keeps your `data` folder and `config.json`.
Options: `--target DIR`, `--no-key`, `--key-from-env`, `--no-start`, `--pin XXXX-XXXX`, `--parts LIST`, `--yes`.
An update keeps the parts you chose. `--parts code,extras,browser` (or `all`, `none`) sets them in any run.
If Python 3.12 or newer is missing, the installer stops before it changes anything and says how to get it.

Relay lives in `~/Library/Application Support/Relay`. The `relay` command is in `bin/` there; it is also linked into
`/usr/local/bin` or `~/.local/bin` when one of them is writable without a password.

## If macOS blocks it (Gatekeeper)

A file downloaded in a browser is marked "quarantined", and unzipping passes the mark to every file inside. A
double-click on the unsigned **Install Relay.command** is then refused ("Apple could not verify ... is free of
malware"). Click **Done** (not Move to Trash), then either:

- macOS 15 (Sequoia) and newer: open System Settings > Privacy & Security, scroll to the bottom, click
  **Open Anyway** next to "Install Relay.command was blocked", confirm with your password or Touch ID, and
  double-click the file again. (Right-click > Open no longer skips the check on macOS 15 and newer.)
- macOS 13 and 14: right-click (or Control-click) **Install Relay.command**, choose **Open**, then **Open** again.
- Any version: use the Terminal steps above. `bash install.sh` is never blocked, because you started `bash` yourself.

The Relay app is built on your own Mac by the installer (with `osacompile`), so it carries no quarantine mark and
opens without any of this. Nothing in Relay is signed or notarized.

## What the prompts mean

- **Keychain**: Relay stores your API key in your login Keychain (item `Relay`, account `RELAY_ANTHROPIC_API_KEY`),
  not in a file. Both storing and reading go through Apple's own `security` tool, which the item trusts, so macOS
  normally asks nothing. If your login keychain is locked, or the item was made another way, Relay does not wait for
  you: each Claude Code message goes on without the key for 2 minutes and Check Relay says what to do (unlock it,
  or click Allow when macOS asks). The installer hands the key over through `security -i` (standard input), so it
  does not appear in the process list.
- **Downloads folder**: macOS may ask once whether Terminal may open files in Downloads. Allow it to run the installer
  from there.
- **Accessibility, Automation, Screen Recording**: not needed. Relay does not control any other app; the Relay app's
  Update item opens a file in Terminal with `open`, which needs no permission.
- **Background item notice**: macOS 13+ shows a "Background Items Added" notice for a Python item. That is the
  LaunchAgent `~/Library/LaunchAgents/com.relay.server.plist`, which starts Relay's chat server at sign-in on
  `127.0.0.1:8765` only. If you turn it off in System Settings > General > Login Items & Extensions, Check Relay
  shows the LaunchAgent as FAIL.
- **Network**: Relay calls the Anthropic API (and the free providers you add keys for). Humanize, only when you click
  it, sends the text you chose to your own ChatGPT account (OpenAI): the browser extension may open chatgpt.com as
  well as claude.ai, and uses chatgpt.com only for this. The installer tests your key
  with one tiny call (a fraction of a paisa). No messages or counts go to
  Relay's authors. A copy from an invite checks about once an hour that the invite still stands: it sends the invite number,
  a scrambled code for this Mac and a random number.
  Free models are off until you add a free Groq key (menu: Free model key, or `relay key --provider groq`; it guides you and
  switches them on) or say yes at install. Use a free-tier key only: Relay calls only free models, but a key on a paid
  (billed) plan could still be charged.

## Check, pause, remove

- Open **Relay** (the app) > Check Relay, or run `"$HOME/Library/Application Support/Relay/check.sh"`.
- Pause or Start: the Relay app, or `relay-python -c "import pause; pause.toggle()"` from `bin/`.
- Remove everything: `bash "$HOME/Library/Application Support/Relay/uninstall.sh"`. It stops and removes the LaunchAgent,
  takes Relay's hooks out of Claude Code's files (only what Relay added), deletes the app, the Keychain item and the
  folder. `--keep-data` keeps your `data` folder and `config.json`; `--keep-key` keeps the Keychain item.
  It does not remove the browser chip: remove that in the browser (`chrome://extensions`, Remove on "Relay model picker").
- Remove one part and keep Relay: `bash "$HOME/Library/Application Support/Relay/uninstall.sh" --part code` (or
  `extras`, `browser`). It takes out only what Relay added for that part. Add a part back by running `install.sh`
  again: it shows your parts with the current ones ticked.

## If an install goes wrong (a copy from an invite)

What goes to the person who invited you, only when an install goes wrong: the step, the error, the last part of the
setup's log, your macOS version, free disk space and memory. Keys, PIN, your user name and email addresses are
taken out first. They can see that it came from you. An install that works sends nothing. The public edition sends
nothing, ever.

## Updates

A copy from an invite: open the Relay app and choose **Update Relay**, or run `relay update` in Terminal. It
  fetches the newest pack signed by the person who invited you, checks the signature and installs it over your copy. No
  new PIN, and your settings and data are kept. The public edition has no Update item: download the new release and
  run `install.sh` again.

## Not in the Mac version yet

- The desk helper chip in the Claude desktop app (DeskHelper) and Chat tab capture are Windows-only.
- Games detection (Relay stops the local AI while a game runs) is Windows-only.
- The Brave/Chrome extension works on Mac: in the browser open `chrome://extensions`, turn on Developer mode, click
  Load unpacked, press Cmd+Shift+G and type `~/Library/Application Support/Relay/ext` (Library is hidden in that
  window, so it cannot be clicked to).

## The 5-minute test on a real Mac (for the person who checks a release)

GitHub's Macs test everything a machine can (see `.github/workflows/macos.yml`). These steps add what only a real
Mac with a person in front of it can show: the real download and the dialogs, your real login Keychain, the
Relay app on screen and Claude Code itself. Use a test key or your own; nothing is sent anywhere else.

1. Download the Mac zip in Safari or Brave, double-click it to unzip, double-click **Install Relay.command**. Write
   down what macOS showed, then get past it as "If macOS blocks it" says (or use the Terminal steps).
2. Paste the key when asked. Watch for any Keychain or "Background Items" notice.
3. Open **Relay** from `~/Applications`, choose Check Relay. Restart Claude Code and send one message.
4. In Terminal run the one check (it asks three yes / no questions, then prints one block):

   ```
   bash "$HOME/Library/Application Support/Relay/check.sh" --real-mac
   ```

5. Send back the block between the `=====` lines, plus what step 1 showed. To remove everything afterwards:
   `bash "$HOME/Library/Application Support/Relay/uninstall.sh"`.
