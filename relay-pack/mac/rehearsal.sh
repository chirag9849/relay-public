#!/bin/bash
# A person's whole path with the released Mac download of the public edition, on a real Mac, with a picture at every
# step they see. Only for GitHub's throwaway Macs (the public copy's .github/workflows/macos.yml): it moves Python aside,
# edits /etc/hosts, installs, uninstalls. Pictures and Terminal transcripts go to $SHOTS. The Anthropic key is made up.
# PASS / FAIL are checks, FACT is what the Mac did.
# PART=first (download, install, install again, check, uninstall) and PART=rest (app, sign-in, extension, update, a home
# with a space) run side by side on two Macs of each kind: one after another they took 13 minutes.
set -u
[ "$(uname -s)" = Darwin ] && [ "${GITHUB_ACTIONS:-}" = true ] || { echo "SKIP: only on GitHub's throwaway Macs"; exit 0; }
. "$(dirname "$0")/testlib.sh"
export PART="${PART:?first or rest}" SHOTS="${SHOTS:-$PWD/mac-shots}"; mkdir -p "$SHOTS"
W="$(mktemp -d "${TMPDIR:-/tmp}/relay-rehearsal.XXXXXX")"
DL="$HOME/Downloads"
T="$HOME/Library/Application Support/Relay"
FAKE_KEY="sk-""ant-api03-made_up_rehearsal_key_0123456789"
PYTHON_URL="https://www.python.org/ftp/python/3.15.3/python-3.15.3-macos11.pkg"   # "Latest" on python.org today
N=0
snap() { N=$((N+1)); shot "$(printf '%02d' "$N")-$1"; }
phase() { echo; echo "=== $1 (at ${SECONDS}s)"; }
osa() { limited 20 osascript "$@" 2>>"$SHOTS/applescript-errors.txt"; }
events() { osa -e "tell application \"System Events\" to $1"; }
open() { limited 40 /usr/bin/open "$@"; }   # 'open' waits for as long as a macOS warning is on the screen
# press APP BUTTON: press this button wherever it stands in the app's windows; "ok", or the buttons it did find
press() {
  osa -e 'on run argv' -e 'set seen to ""' -e 'tell application "System Events" to tell process (item 1 of argv)' \
    -e 'repeat with w in windows' -e 'set all_ to entire contents of w' -e 'repeat with e in all_' -e 'try' -e 'if role of e is "AXButton" then' \
    -e 'set seen to seen & (name of e as text) & ", "' -e 'if (name of e as text) is (item 2 of argv) then' -e 'click e' -e 'return "ok"' \
    -e 'end if' -e 'end if' -e 'end try' -e 'end repeat' -e 'end repeat' -e 'end tell' -e 'return "only: " & seen' -e 'end run' "$1" "$2"
}
# words APP: the text in the app's windows
words() {
  osa -e 'on run argv' -e 'set seen to ""' -e 'tell application "System Events" to tell process (item 1 of argv)' \
    -e 'repeat with w in windows' -e 'set all_ to entire contents of w' -e 'repeat with e in all_' -e 'try' \
    -e 'if role of e is "AXStaticText" then set seen to seen & (value of e as text) & " / "' \
    -e 'end try' -e 'end repeat' -e 'end repeat' -e 'end tell' -e 'return seen' -e 'end run' "$1"
}
quit_apps() { local a; for a in "$@"; do pgrep -x "$a" >/dev/null && osa -e "quit app \"$a\"" >/dev/null; done; sleep 2; for a in "$@"; do pkill -x "$a" >/dev/null 2>&1; done; return 0; }

# ---- the friend's Terminal window
WIN=0   # its window id: Terminal opens a second window of its own at start, which can come to the front later
term_new() { WIN="$(osa -e 'tell application "Terminal"' -e 'activate' -e 'set t to do script ""' -e 'set y to tty of t' -e 'repeat with w in windows' -e 'try' \
  -e 'if tty of selected tab of w is y then' -e 'set number of columns of w to 130' -e 'set number of rows of w to 42' -e 'return id of w' \
  -e 'end if' -e 'end try' -e 'end repeat' -e 'end tell')"; sleep 4; }
term_found() { WIN="$(osa -e 'tell application "Terminal" to get id of front window')"; }   # a window that something else opened
term_send() { osa -e 'on run argv' -e "tell application \"Terminal\" to do script (item 1 of argv) in selected tab of window id $WIN" -e 'end run' "$1" >/dev/null; }
term_text() { osa -e "tell application \"Terminal\" to get history of selected tab of window id $WIN"; }
term_front() { osa -e 'tell application "Terminal"' -e "set index of window id $WIN to 1" -e 'activate' -e 'end tell' >/dev/null; sleep 1; }
last_line() { printf '%s\n' "$1" | sed '/^[[:space:]]*$/d' | tail -n 1; }

# answer PROMPT: what a beginner types at this line (REPLY). Fails when the line is not a question.
KEYS_TYPED=0; MODE=first
answer() {
  case "$1" in
    *"Press Return to open this page"*) [ "$MODE" = first ] && REPLY="" || REPLY="s" ;;
    *"Paste your key here"*)
      KEYS_TYPED=$((KEYS_TYPED+1)); REPLY=""
      case "$MODE:$KEYS_TYPED" in first:1) REPLY="abc123" ;; first:2|again:1) REPLY="$FAKE_KEY" ;; esac ;;
    *"type numbers to switch parts"*|*"Install Relay into"*|*"Set up free models now"*|*"Link 'relay' into"*) REPLY="" ;;
    *"Add Relay to Chrome"*) [ "$MODE" = first ] && REPLY="" || REPLY="s" ;;
    *"Add Relay to "*) REPLY="s" ;;
    *"Press Return when the card"*|*"Press Return to close this window"*) REPLY="" ;;
    *"Remove Relay from"*) REPLY="y" ;;
    *) return 1 ;;
  esac
}

# drive NAME SECONDS: answer questions until the command line ends, a picture at each new question
drive() {
  local until_s=$((SECONDS + $2)) last="" seen="" txt="" line key q=0
  while [ "$SECONDS" -lt "$until_s" ]; do
    sleep 2
    txt="$(term_text)"; line="$(last_line "$txt")"; key="$(printf '%s\n' "$txt" | wc -l | tr -d ' ')|$line"
    printf '%s\n' "$txt" > "$SHOTS/terminal-$1.txt"
    [ "$key" = "$last" ] || { last="$key"; continue; }      # still printing
    if printf '%s\n' "$txt" | grep -q '^REHEARSAL-END [0-9]'; then term_front; snap "$1-end"; return 0; fi
    [ "$key" = "$seen" ] && continue
    answer "$line" || continue
    seen="$key"; q=$((q+1)); term_front; snap "$1-question$q"; term_send "$REPLY"
    case "$line" in
      *"Press Return to open this page"*) [ -z "$REPLY" ] && { sleep 7; snap "$1-page-opened$q"; term_front; } ;;
      *"Add Relay to Chrome"*) [ -z "$REPLY" ] && { sleep 8; snap "$1-chrome-extensions-page"; term_front; } ;;
    esac
  done
  term_front; snap "$1-stuck"; return 1
}
# run NAME SECONDS COMMAND: type the command in a new Terminal window and answer it; EXIT holds its exit status
EXIT=""
run() {
  local name="$1" secs="$2"; quit_apps Terminal; term_new
  [ -n "$WIN" ] || { allow_prompts "$name"; term_new; }     # the first time, macOS asks whether this may control Terminal
  term_send "$3; echo REHEARSAL-END \$?"
  sleep 3; allow_prompts "$name"
  drive "$name" "$secs" || fail "$name: the command did not finish in ${secs}s (see terminal-$name.txt)"
  EXIT="$(sed -n 's/^REHEARSAL-END \([0-9]*\).*/\1/p' "$SHOTS/terminal-$name.txt" | tail -n 1)"
  fact "$name: exit status ${EXIT:-none}"
}
# macOS's own "would like to access" questions: a picture, then Allow
allow_prompts() {
  local p b
  for p in UserNotificationCenter CoreServicesUIAgent; do
    if [ "$(events "exists window 1 of process \"$p\"")" = true ]; then
      snap "$1-macos-asks"; fact "macOS asks: $(words "$p" | tr '\n' ' ')"
      for b in Allow OK Done; do [ "$(press "$p" "$b")" = ok ] && break; done
    fi
  done
}
network_question() { words UserNotificationCenter | grep -qi "local network"; }   # Relay must never cause this one

phase "0. this Mac, and the releases to walk"
fact "macOS $(sw_vers -productVersion) ($(sw_vers -buildVersion)) $(uname -m); $(spctl --status 2>&1); bash $(/bin/bash -c 'echo $BASH_VERSION')"
# newest first, only releases with a Mac file; the older one is a full release, never a test one (v1.2.3-mac.1)
TAGS="$(gh api "repos/$GITHUB_REPOSITORY/releases" --jq 'sort_by(.published_at)|reverse|.[]|select(any(.assets[];.name=="RelayPack-mac-public.zip"))|.tag_name')"
NEW_TAG="${RELEASE_TAG:-$(printf '%s\n' "$TAGS" | sed -n 1p)}"; OLD_TAG="$(printf '%s\n' "$TAGS" | grep -vxF "$NEW_TAG" | grep -v -- - | sed -n 1p)"
[ -n "$OLD_TAG" ] || { echo "FAIL  two releases could not be listed"; exit 1; }
fact "the newest release is $NEW_TAG, the one before it $OLD_TAG"
pack_url() { echo "https://github.com/$GITHUB_REPOSITORY/releases/download/$1/RelayPack-mac-public.zip"; }
# The made-up key reaches the real Anthropic service once per run (Apple chip, the first install), to see a refused key
# and a new Python's certificates. Everywhere else Anthropic is pointed at this Mac, so nothing leaves.
block_anthropic() { grep -q api.anthropic.com /etc/hosts || echo "127.0.0.1 api.anthropic.com" | sudo tee -a /etc/hosts >/dev/null; }
REFUSAL="does not accept this key"
[ "$(uname -m)" = arm64 ] || { REFUSAL="Could not reach Anthropic"; block_anthropic; }

phase "1. a clean Mac: no Homebrew or python.org Python, zsh, no shell files"
mkdir -p "$W/hidden"
for f in /Library/Frameworks/Python.framework /opt/homebrew/bin/python3* /usr/local/bin/python3*; do
  { [ -e "$f" ] || [ -L "$f" ]; } && sudo mv "$f" "$W/hidden/$(echo "$f" | tr / _)"
done
sudo xattr -dr com.apple.quarantine "/Applications/Google Chrome.app" 2>/dev/null   # a person has opened their Chrome before
for f in .zshrc .zprofile .zshenv .bash_profile .bashrc .profile; do [ -f "$HOME/$f" ] && mv "$HOME/$f" "$W/hidden/$f"; done
sudo dscl . -create "/Users/$USER" UserShell /bin/zsh
quit_apps Terminal Safari "Google Chrome"
INSTALL='bash ~/Downloads/RelayPack-mac/install.sh'
curl -sSL -o "$W/python.pkg" "$PYTHON_URL" & PY_PID=$!
run terminal 30 true   # macOS asks here, once, whether this may control Terminal

if [ "$PART" = first ]; then
phase "2. download the newest release in Safari, then double-click the installer"
open -a Safari "$(pack_url "$NEW_TAG")"; sleep 7; snap safari-download
n=0; r=""   # Safari asks "allow downloads?" some seconds later on a slow Mac
while [ $n -lt 40 ] && [ ! -f "$DL/RelayPack-mac/install.sh" ]; do
  [ "$r" = ok ] || { r="$(press Safari Allow)"; [ "$r" = ok ] && fact "Safari asked whether to allow the download: Allow"; }
  sleep 3; n=$((n+1))
done
[ "$r" = ok ] || fact "no Allow button was pressed in Safari (${r:-no answer})"
snap after-download
if [ -f "$DL/RelayPack-mac/install.sh" ]; then pass "Safari downloaded and unzipped it to Downloads/RelayPack-mac"
else
  fact "Safari left no folder ($(ls "$DL" 2>/dev/null | tr '\n' ' ')); fetched with curl and marked as Safari marks it"
  curl -sSL -o "$DL/RelayPack-mac.zip" "$(pack_url "$NEW_TAG")"
  xattr -w com.apple.quarantine "0083;$(printf '%x' "$(date +%s)");Safari;$(uuidgen)" "$DL/RelayPack-mac.zip"
  ditto -x -k "$DL/RelayPack-mac.zip" "$DL"
fi
CMD="$DL/RelayPack-mac/Install Relay.command"
[ -f "$CMD" ] || { echo "FAIL  the released Mac zip could not be downloaded"; exit 1; }
if xattr -p com.apple.quarantine "$CMD" >/dev/null 2>&1; then pass "the unzipped installer carries the download mark"
else fact "the unzipped installer carries no download mark"; fi
t "Install Relay.command is runnable after unzipping" test -x "$CMD"
quit_apps Safari Terminal
fact "spctl -a -vv -t execute: $(spctl -a -vv -t execute "$CMD" 2>&1 | tr '\n' ' ')"
open "$CMD" & sleep 9; snap double-click-the-installer
term_found
if pgrep -f 'bash ./install.sh' >/dev/null || term_text | grep -q "Press Return to close this window"; then   # Terminal itself also starts behind the warning
  fact "double-click: macOS let it run"; quit_apps Terminal
else
  fact "double-click: macOS blocked it (the installer did not start)"
  r="$(press CoreServicesUIAgent Done)"; fact "the warning's Done button: ${r:-no answer}"; [ "$r" = ok ] || events 'key code 53' >/dev/null
  open "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Security"; sleep 10; snap system-settings-privacy-and-security
  quit_apps "System Settings"
fi

phase "3. the steps as written, on a Mac with no Python"
quit_apps Safari "Google Chrome" Terminal
MODE=first; KEYS_TYPED=0
run nopython 60 "$INSTALL"
{ [ "$EXIT" = 1 ] && grep -q "python.org/downloads/macos" "$SHOTS/terminal-nopython.txt" && [ ! -e "$T/relay.py" ]; } \
  && pass "no Python: it stops, says where to get it, installs nothing" || fail "no Python: it stops and says where to get it"
fi

phase "4. the person installs Python from python.org"
wait "$PY_PID" && sudo installer -pkg "$W/python.pkg" -target / >/dev/null
fact "python.org Python: $(/usr/local/bin/python3 --version 2>&1)"

snapshot() { { find "$HOME/.claude" "$HOME/.claude.json" "$HOME/Library/LaunchAgents" "$HOME/Applications" "$HOME/.local" /usr/local/bin/relay
  find "$HOME/Library/Application Support" -maxdepth 1; } 2>/dev/null | LC_ALL=C sort; }
uninstall_check() {
  phase "11. uninstall, as the README says, and what is left"
  quit_apps "Google Chrome" Safari Terminal
  MODE=again; run uninstall 90 'bash "$HOME/Library/Application Support/Relay/uninstall.sh"'
  [ "$EXIT" = 0 ] && pass "uninstall exits 0" || fail "uninstall exits 0"
  sleep 2; snapshot > "$W/after"
  diff "$W/before" "$W/after" > "$SHOTS/uninstall-leftovers.txt" && pass "uninstall leaves no file behind" || fact "differences after uninstall: $(grep '^[<>]' "$SHOTS/uninstall-leftovers.txt" | head -n 20 | tr '\n' ' ')"
  [ ! -e "$T" ] && [ ! -e "$HOME/Applications/Relay.app" ] && [ ! -e "$HOME/Library/LaunchAgents/$LABEL.plist" ] && pass "folder, app and LaunchAgent are gone" || fail "folder, app and LaunchAgent are gone"
  security find-generic-password -s Relay >/dev/null 2>&1 && fail "no Keychain item is left" || pass "no Keychain item is left"
  wait_silent 10 && pass "nothing runs on 8765" || fail "nothing runs on 8765"
}
snapshot > "$W/before"

if [ "$PART" = first ]; then
phase "5. installed as a beginner"
quit_apps Safari "Google Chrome" Terminal
MODE=first; KEYS_TYPED=0
run install 200 "$INSTALL"
[ "$EXIT" = 0 ] && grep -q "DONE. RELAY IS INSTALLED." "$SHOTS/terminal-install.txt" && pass "install ends with DONE" || fail "install ends with DONE"
grep -q "not a key" "$SHOTS/terminal-install.txt" && pass "text that is not a key is refused at once" || fail "text that is not a key is refused at once"
grep -q "$REFUSAL" "$SHOTS/terminal-install.txt" && pass "a key that does not work is explained: $REFUSAL" || fail "a key that does not work is explained: $REFUSAL"
fact "clipboard after 'Add Relay to Chrome': $(pbpaste)"
network_question && fail "macOS does not ask about devices on the local network" || pass "macOS does not ask about devices on the local network"
quit_apps Safari "Google Chrome"

phase "6. run the installer again (Anthropic is now unreachable, so the key is saved without a test)"
block_anthropic
MODE=again; KEYS_TYPED=0
run again 150 "$INSTALL"
[ "$EXIT" = 0 ] && pass "second run of the installer exits 0" || fail "second run of the installer exits 0"
[ "$(security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY -w 2>/dev/null)" = "$FAKE_KEY" ] && pass "the key is in the login Keychain" || fail "the key is in the login Keychain"

phase "7. check.sh and the server"
MODE=again; run check 60 '"$HOME/Library/Application Support/Relay/check.sh"'
[ "$EXIT" = 0 ] && pass "check.sh: every row passes" || fail "check.sh: every row passes ($(grep '^FAIL' "$SHOTS/terminal-check.txt" | tr '\n' ' '))"
t "the server answers on 127.0.0.1:8765" wait_answers 20

uninstall_check
finish; exit
fi

block_anthropic
curl -sSL -o "$W/new.zip" "$(pack_url "$NEW_TAG")"; ditto -x -k "$W/new.zip" "$DL"
cp "$DL/RelayPack-mac/Relay/pack_version.json" "$W/new_version.json"
bash "$DL/RelayPack-mac/install.sh" --yes --no-key > "$SHOTS/rest-install.txt" 2>&1 || fail "the newest release installs"
security add-generic-password -U -s Relay -a RELAY_ANTHROPIC_API_KEY -w "$FAKE_KEY"
wait_answers 25

phase "8. the Relay app, every menu item"
quit_apps Terminal Safari
app_front() { open "$HOME/Applications/Relay.app"; sleep 2; }   # as a person does: it is closed after an item that opens another program
app_front; sleep 4; snap app-opened
APPP="$(events 'name of first process whose frontmost is true')"; fact "the app's process is named: $APPP"
pick() { # pick "menu item": select it in the list and press Go
  app_front
  osa -e 'on run argv' -e 'tell application "System Events" to tell process (item 2 of argv)' \
    -e 'set t to table 1 of scroll area 1 of window 1' \
    -e 'repeat with r in rows of t' -e 'if (value of text field 1 of r) is (item 1 of argv) then' -e 'select r' \
    -e 'click button "Go" of window 1' -e 'return "ok"' -e 'end if' -e 'end repeat' -e 'end tell' -e 'return "missing"' -e 'end run' "$1" "$APPP"
}
dialog() { events "click button \"$1\" of window 1 of process \"$APPP\"" >/dev/null || events 'keystroke return' >/dev/null; sleep 2; }
item() { # item "menu item" picture-name seconds; when the script cannot read the list, it types the name, as a person can
  local r="" k; for k in 1 2 3 4 5; do r="$(pick "$1")"; [ "$r" = ok ] && break; sleep 3; done   # the list comes back a moment later
  if [ "$r" != ok ]; then app_front; events "keystroke \"$1\"" >/dev/null; sleep 1; events 'keystroke return' >/dev/null; r="typed"; fi
  sleep "${3:-5}"; snap "app-$2"
  [ -n "$(events 'get name of windows of (first process whose frontmost is true)')" ] && [ "$r" = ok ] && pass "app item: $1" || fail "app item: $1 (picked: $r; see the picture)"
}
item "Open chat" open-chat 7; quit_apps Safari
item "Take the tour" tour 8; quit_apps Safari
item "Pause Relay" paused 4
item "Start Relay" started-again 4
item "Check Relay" check-relay 20; dialog OK
item "Free models on/off" free-models 6; dialog Close
item "Free model key" free-model-key 4; dialog Skip
item "Browsers" browsers 6; events 'key code 53' >/dev/null; sleep 2
item "Change API key" change-key 6
term_found; term_front; printf '%s\n' "$(term_text)" > "$SHOTS/terminal-change-key.txt"; term_send ""; sleep 4; snap app-change-key-skipped; term_send ""; quit_apps Terminal
phase "9. sign out and in again (the LaunchAgent is unloaded and loaded)"
quit_apps Safari "Google Chrome" Terminal
UIDN="$(id -u)"; launchctl bootout "gui/$UIDN/$LABEL" >/dev/null 2>&1; wait_silent 15
launchctl bootstrap "gui/$UIDN" "$HOME/Library/LaunchAgents/$LABEL.plist"
t "the server starts again by itself" wait_answers 25
sleep 6; snap after-sign-in
if pgrep -x Safari >/dev/null || pgrep -x "Google Chrome" >/dev/null; then fail "nothing opens by itself at sign-in (a browser opened)"; else pass "nothing opens by itself at sign-in"; fi

phase "10. the extension through 'Load unpacked', as on the extensions page, and the chip on a local copy of claude.ai"
printf '%s' "$T/ext" | pbcopy
cat > "$W/ext.js" <<'JS'
const { chromium } = require(process.env.PW + "/node_modules/playwright");
const { execFileSync } = require("child_process");
const fs = require("fs");
const [profile, shots, fixture] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const screen = (n) => execFileSync("screencapture", ["-x", `${shots}/ext-${n}.png`], { timeout: 15000 });
const keys = (s) => execFileSync("osascript", ["-e", `tell application "System Events" to ${s}`], { timeout: 15000 });
let bad = 0;
const check = (name, ok, more = "") => { console.log((ok ? "PASS  " : "FAIL  ") + name + (more ? ` (${more})` : "")); if (!ok) bad++; };
(async () => {
  const ctx = await chromium.launchPersistentContext(profile, { headless: false, channel: "chromium", viewport: null,
    ignoreDefaultArgs: ["--disable-extensions"] });
  const page = ctx.pages()[0] || (await ctx.newPage());
  await page.goto("chrome://extensions");
  await page.locator("#devMode").click();
  await page.locator("#loadUnpacked").click();
  await sleep(4000); screen("1-load-unpacked-window");
  keys('keystroke "g" using {command down, shift down}'); await sleep(1500);
  keys('keystroke "v" using {command down}'); await sleep(1500); screen("2-go-to-folder-pasted");
  keys("keystroke return"); await sleep(2000); screen("3-folder-chosen");
  keys("keystroke return"); await sleep(5000); screen("4-card");
  const cards = await page.locator("extensions-item #name").allInnerTexts();
  check("Load unpacked from the pasted path adds the card", cards.includes("Relay model picker"), cards.join(", "));
  const html = fs.readFileSync(fixture, "utf8").replace('<script src="scenarios.js"></script>', "");
  await ctx.route(/^https:\/\/claude\.ai\/.*/, (route) => route.request().url().includes("/api/")
    ? route.fulfill({ status: 404, contentType: "application/json", body: "{}" })
    : route.fulfill({ status: 200, contentType: "text/html; charset=utf-8", body: html }));
  await page.goto("https://claude.ai/new");
  await page.locator('[data-testid="chat-input"]').click();
  await page.keyboard.type("Please review this long contract clause by clause and list every legal risk you find.", { delay: 5 });
  const chip = await page.waitForSelector("#relay-chip", { state: "attached", timeout: 15000 }).catch(() => null);
  await sleep(3000); screen("5-relay-box-on-claude");
  check("the Relay box shows while typing", !!chip);
  await page.goto("http://127.0.0.1:8765/");
  await sleep(2000);
  await page.locator("#chipCloud").click(); await sleep(1000);
  await page.screenshot({ path: `${shots}/ext-6-chat-page-setup-help.png` });
  await page.goto("http://127.0.0.1:8765/tour"); await sleep(2000);
  await page.screenshot({ path: `${shots}/ext-7-tour.png` });
  await ctx.close();
  process.exit(bad ? 1 : 0);
})().catch((e) => { screen("error"); console.log("FAIL  the extension walk stopped: " + String(e).split("\n")[0]); process.exit(1); });
JS
limited 150 node "$W/ext.js" "$W/chrome-profile" "$SHOTS" "$REPO/relay/ext/test/fixture.html" || fail "extension walk"

uninstall_check   # again, now that the app and the extension were used

phase "12. update: the release before this one, then the newest one run over it (the public copy's way to update)"
OLD="$W/old"; mkdir -p "$OLD"
curl -sSL -o "$OLD/pack.zip" "$(pack_url "$OLD_TAG")"; ditto -x -k "$OLD/pack.zip" "$OLD"
bash "$OLD/RelayPack-mac/install.sh" --yes --no-key > "$SHOTS/old-release-install.txt" 2>&1 && pass "$OLD_TAG installs" || fail "$OLD_TAG installs"
sleep 4; snap old-release-installed
network_question && fact "$OLD_TAG: macOS asks about devices on the local network" || fact "$OLD_TAG: no question about the local network"
echo kept > "$T/data/rehearsal-marker"
quit_apps Safari "Google Chrome" Terminal
MODE=update; KEYS_TYPED=0
run update 200 "$INSTALL"
[ "$EXIT" = 0 ] && cmp -s "$W/new_version.json" "$T/pack_version.json" && pass "the newest release updates it" || fail "the newest release updates it"
[ "$(cat "$T/data/rehearsal-marker" 2>/dev/null)" = kept ] && pass "the data folder is kept" || fail "the data folder is kept"
t "the server answers after the update" wait_answers 20
bash "$T/uninstall.sh" --yes > "$SHOTS/update-uninstall.txt" 2>&1
[ ! -e "$T" ] && wait_silent 15 && pass "uninstalls after the update" || fail "uninstalls after the update"

phase "13. a home folder with a space in its name"
H="$W/Friend Home"; mkdir -p "$H"
clean() { env -i HOME="$H" USER="$USER" SHELL=/bin/zsh TMPDIR="${TMPDIR:-/tmp}" PATH=/usr/bin:/bin:/usr/sbin:/sbin "$@"; }
S="$H/Library/Application Support/Relay"
clean /bin/bash "$DL/RelayPack-mac/install.sh" --no-key --yes > "$SHOTS/space-home-install.txt" 2>&1; rc=$?
[ $rc = 0 ] && pass "installs into a home with a space" || { fail "installs into a home with a space ($rc)"; tail -n 15 "$SHOTS/space-home-install.txt"; }
t "its server answers" wait_answers 25
clean /bin/bash "$S/check.sh" > "$SHOTS/space-home-check.txt" 2>&1
fact "check.sh there: $(grep -E '^FAIL' "$SHOTS/space-home-check.txt" | tr '\n' ' ')$(tail -n 1 "$SHOTS/space-home-check.txt")"
clean /bin/bash "$S/uninstall.sh" --keep-key --yes > "$SHOTS/space-home-uninstall.txt" 2>&1
[ ! -e "$S" ] && wait_silent 10 && pass "uninstalls from it" || fail "uninstalls from it"

echo; echo "pictures: $(ls "$SHOTS"/*.png 2>/dev/null | wc -l | tr -d ' ')"
finish
