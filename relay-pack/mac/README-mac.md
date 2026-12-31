# Relay for Mac

Relay tells you the cheapest Claude model that can do each request well. It also adds helpers to Claude Code.
Relay uses your own Claude plan (a paid plan with Claude Code, signed in) and needs no key.

If you were invited, Relay asks once for your PIN (like ABCD-2345). It is the same PIN you downloaded it with, on
Windows or Mac. The public edition needs no PIN and sends nothing to anyone (shared learning is off).

## Which model is which

- **Haiku**: small and quick, for simple questions.
- **Sonnet**: the everyday one.
- **Opus**: the strongest, uses up your plan fastest.

You do not need to know which one to use. Relay tells you, on every message.

## What you need

- macOS 13 (Ventura) or newer
- Python 3.12 or newer. Apple's own `/usr/bin/python3` is too old and is not used. Install one of:
  - the official signed installer from https://www.python.org/downloads/macos/ , or
  - Homebrew: `brew install python@3.13`
- Claude Code (https://claude.com/claude-code), signed in with a paid Claude plan (Pro, Max, Team or Enterprise). The
  Claude desktop app alone is not enough. In Terminal: `curl -fsSL https://claude.ai/install.sh | bash`
- No API key

Relay needs no admin password and no `sudo`. Only the Claude app's own install window may ask for your Mac password.

## How Relay chooses a model

Relay starts its own copy of Claude Code, which runs hidden. It asks that copy which model fits each message. This
uses almost nothing. On Claude Pro, 15,000 messages use about 1% of your week. You will run out of things to say first. If you reach your plan's limit, Relay makes its own simple guess until the limit resets.
You are not charged.

Relay needs only Claude Code. The installer checks for it, your sign-in and a paid plan, and shows a tick for each.
If Claude Code is missing, the **Install Claude** button gets it from Anthropic. The **Sign in to Claude** button opens
Claude's page in your browser, and you sign in there yourself; the Claude app and browser sign-in do not sign in Claude
Code. Setup never sees your password. It says you are finished only after your plan has answered one tiny test
question. **Finish later** skips a step: Relay still installs, and starts by itself once you sign in. Until then Relay
makes its own simple guess and you are not charged. The Claude app is offered as an extra.

Claude Code may be signed in with a Free account, or one that charges you for each use. Relay will not use such an
account. It starts by itself once you upgrade, or once you sign in with your paid plan.

Did an older Relay save an API key on your Mac? Relay no longer needs or uses it. To delete the key, type this in
Terminal: `"$HOME/Library/Application Support/Relay/bin/relay" key remove`

## Install

This way works on every macOS version, and macOS does not block it:

1. Unzip the download (double-click the zip). Open the folder.
2. Open **Terminal** (Applications > Utilities). Type `bash ` (with a space), drag **install.sh** from the folder into
   the Terminal window, and press Return.
3. If macOS asks "Terminal would like to access files in your Downloads folder", click **Allow**.
4. If the installer shows a box, click the button that fits, or **Finish later**.
   If you were invited, it asks for your PIN.
   Then choose the parts you want (all are ticked; press Return to keep them, or type a number to untick one):
   - Claude Code: Relay suggests a model on each message in the Code tab and the terminal.
   - Helpers for Claude Code: four helper agents, two skills and Relay's working rules, added to your CLAUDE.md file.
   - Browser chip: a small Relay box on claude.ai in Brave or Chrome (you add it to the browser yourself).
   Relay and the Relay app are always installed.
5. The installer ends with one block between lines of `=`:
   - `DONE. RELAY IS INSTALLED.` You are finished and can close the window. If Claude is open, quit it and open it
     again, write a message. Relay shows which model to use. Anything left is under "When you have time".
   - `NOT FINISHED. RELAY IS NOT INSTALLED YET.` It says why and what to do. It is safe to run the installer again:
     what is already done stays.
6. Open **Relay** from the Applications folder inside your home folder (status, Pause or Start, Open chat, Take the tour, Check Relay).

Double-clicking **Install Relay.command** also works, but macOS blocks it the first time, because it came from the
internet and is not signed by Apple. See "If macOS blocks it" below.

The installer is safe to run again: an update keeps your `data` folder and `config.json`.
Options: `--target DIR`, `--no-start`, `--pin XXXX-XXXX`, `--parts LIST`, `--yes`.
An update keeps the parts you chose. `--parts code,extras,browser` (or `all`, `none`) sets them in any run.
If Python 3.12 or newer is missing, the installer stops before it changes anything and says how to get it.

Relay lives in `~/Library/Application Support/Relay`. The `relay` command is in `bin/` there; it is also linked into
`/usr/local/bin` or `~/.local/bin` when one of them is writable without a password.

## If macOS blocks it (Gatekeeper)

macOS marks every file you download from the internet, and the files inside a downloaded zip. It does not know
who made **Install Relay.command**, so a double-click on it is refused ("Apple could not verify ... is free of
malware"). Click **Done** (not Move to Trash), then either:

- macOS 15 (Sequoia) and newer: open System Settings > Privacy & Security, scroll to the bottom, click
  **Open Anyway** next to "Install Relay.command was blocked", confirm with your password or Touch ID, and
  double-click the file again. (Right-click > Open no longer skips the check on macOS 15 and newer.)
- macOS 13 and 14: right-click (or Control-click) **Install Relay.command**, choose **Open**, then **Open** again.
- Any version: use the Terminal steps above. `bash install.sh` is never blocked, because you typed the command yourself.

The installer makes the Relay app on your own Mac, so macOS opens it without any of this. Nothing in Relay is signed
or checked (notarized) by Apple.

## What the prompts mean

- **Keychain**: Relay uses your Keychain (the Mac's password store) only if you add a free Groq key. It saves that key
  there under the name `Relay`, with Apple's own `security` tool. Claude Code keeps its own sign-in; Relay never reads it.
- **Downloads folder**: macOS may ask once whether Terminal may open files in Downloads. Allow it to run the installer
  from there.
- **Accessibility, Automation, Screen Recording**: not needed. Relay does not control any other app; the Relay app's
  Update item opens a file in Terminal with `open`, which needs no permission.
- **Background item notice**: macOS 13+ says "Background Items Added" and names Python. That is Relay: it now starts
  when you sign in (file `~/Library/LaunchAgents/com.relay.server.plist`). Its chat page can be opened only on this
  Mac, at `127.0.0.1:8765`. If you turn it off in System Settings > General > Login Items & Extensions, Check Relay
  shows FAIL next to LaunchAgent.
- **Network**: Relay asks your own Claude Code which model fits. It also contacts any free AI service you add a
  key for. Humanize sends the text you chose to your own ChatGPT account (OpenAI), and only when you click it. For
  that, the browser add-on may open chatgpt.com as well as claude.ai. It uses chatgpt.com only for this. No messages
  or counts go to Relay's authors. If you were invited, Relay checks about once an hour that your invite is still
  allowed. It sends your invite number, a scrambled code for this Mac and a random number.
  Free models are off until you add a free Groq key (menu: Free model key, or `relay key --provider groq`; it guides you and
  switches them on) or say yes at install. Use only a free key. Relay asks only for free models, but a key from a paid
  account could still cost you money.

## Check, pause, remove

- Open **Relay** (the app) > Check Relay, or run `"$HOME/Library/Application Support/Relay/check.sh"`.
- Pause or Start: the Relay app, or `relay-python -c "import pause; pause.toggle()"` from `bin/`.
- Remove everything: `bash "$HOME/Library/Application Support/Relay/uninstall.sh"`. It stops Relay and stops it starting at sign-in.
  It takes out of Claude Code's files only what Relay added. It deletes the app, any saved Relay keys and the folder. `--keep-data` keeps your `data` folder and `config.json`; `--keep-key` keeps the saved keys.
  It does not remove the browser chip: remove that in the browser (`chrome://extensions`, Remove on "Relay model picker").
- Remove one part and keep Relay: `bash "$HOME/Library/Application Support/Relay/uninstall.sh" --part code` (or
  `extras`, `browser`). It takes out only what Relay added for that part. Add a part back by running `install.sh`
  again: it shows your parts with the current ones ticked.

## If an install goes wrong (if you were invited)

Only when an install goes wrong, the person who invited you gets: the step that failed, the error, the last part of
the setup's record, your macOS version, free disk space and memory. Keys, PIN, your user name and email addresses are
removed first. They can see that it came from you. An install that works sends nothing. The public edition sends
nothing, ever.

## Updates

If you were invited: open the Relay app and choose **Update Relay**, or run `relay update` in Terminal. It
  downloads the newest version, checks that it really comes from the person who invited you, and installs it over your
  copy. You need no new PIN, and your settings and data stay. The public edition has no Update item: download the new release and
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
Relay app on screen and Claude Code itself. Use your own Claude plan; nothing is sent anywhere else.

1. Download the Mac zip in Safari or Brave, double-click it to unzip, double-click **Install Relay.command**. Write
   down what macOS showed, then get past it as "If macOS blocks it" says (or use the Terminal steps).
2. Sign in to Claude Code if asked. Watch for any Keychain or "Background Items" notice.
3. Open **Relay** from `~/Applications`, choose Check Relay. Restart Claude Code and send one message.
4. In Terminal run the one check (it asks three yes / no questions, then prints one block):

   ```
   bash "$HOME/Library/Application Support/Relay/check.sh" --real-mac
   ```

5. Send back the block between the `=====` lines, plus what step 1 showed. To remove everything afterwards:
   `bash "$HOME/Library/Application Support/Relay/uninstall.sh"`.
