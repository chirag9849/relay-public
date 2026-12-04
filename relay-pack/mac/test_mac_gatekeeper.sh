#!/bin/bash
# What a friend's Mac does with a pack downloaded in a browser (CI VM only). Every downloaded file carries the
# com.apple.quarantine mark; Gatekeeper checks marked files when they are opened from Finder. This test acts that
# out: a zip with Safari's mark, unpacked the way Archive Utility does (ditto -x -k, and Archive Utility itself),
# then "double-click" (open) of an unsigned .command next to the README's Terminal route. FACT lines record what
# this macOS answered; the screenshots go into the workflow's artifact so the dialog text can be read.
#   bash relay-pack/mac/test_mac_gatekeeper.sh
set -u
[ "$(uname -s)" = "Darwin" ] || { echo "SKIP: needs macOS"; exit 0; }
. "$(dirname "$0")/testlib.sh"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/relay-gk.XXXXXX")"
trap 'osascript -e "quit app \"Terminal\"" >/dev/null 2>&1; pkill -f "Relay GK Test.app" >/dev/null 2>&1; rm -rf "$WORK"' EXIT
fact "macOS $(sw_vers -productVersion) ($(sw_vers -buildVersion)), $(uname -m); $(spctl --status 2>&1)"

# --- a pack folder with a probe .command (the same kind of file as Install Relay.command: unsigned shell script)
P="$WORK/dl/RelayPack-mac"; mkdir -p "$P"
cp "$HERE/install.sh" "$HERE/Install Relay.command" "$P/"
MARK="$WORK/probe-ran"
printf '#!/bin/bash\ntouch "%s"\nexit 0\n' "$MARK" > "$P/Probe.command"; chmod +x "$P"/*.command "$P/install.sh"
( cd "$WORK/dl" && ditto -c -k --keepParent RelayPack-mac RelayPack-mac.zip ) && rm -rf "$P"
QV="0083;$(printf '%x' "$(date +%s)");Safari;$(uuidgen)"
xattr -w com.apple.quarantine "$QV" "$WORK/dl/RelayPack-mac.zip"
t "the downloaded zip carries Safari's quarantine mark" xattr -p com.apple.quarantine "$WORK/dl/RelayPack-mac.zip"

# --- unpack 1: ditto -x -k (what Archive Utility uses)
mkdir -p "$WORK/u1"; ditto -x -k "$WORK/dl/RelayPack-mac.zip" "$WORK/u1"
U="$WORK/u1/RelayPack-mac"
if xattr -p com.apple.quarantine "$U/Probe.command" >/dev/null 2>&1; then pass "ditto -x -k passes the mark to every file ($(xattr -p com.apple.quarantine "$U/install.sh"))"
else fail "ditto -x -k passes the mark to every file"; fi
# --- unpack 2: Archive Utility itself (the real double-click on a zip), when this machine lets it run
cp -p "$WORK/dl/RelayPack-mac.zip" "$WORK/au.zip"; mkdir -p "$WORK/au"; mv "$WORK/au.zip" "$WORK/au/RelayPack-mac.zip"
limited 40 open -W -a "Archive Utility" "$WORK/au/RelayPack-mac.zip" >/dev/null 2>&1
if [ -f "$WORK/au/RelayPack-mac/Probe.command" ]; then
  xattr -p com.apple.quarantine "$WORK/au/RelayPack-mac/Probe.command" >/dev/null 2>&1 \
    && pass "Archive Utility passes the mark to every file" || fail "Archive Utility passes the mark to every file"
else fact "Archive Utility did not unpack within 40 s on this machine (no GUI unpack here); ditto above is the same code path"; fi

# --- Gatekeeper's own answer for the unsigned script
fact "spctl --assess --type execute: $(spctl --assess --type execute -vv "$U/Probe.command" 2>&1 | tr '\n' ' ')"
fact "spctl --assess --type open: $(spctl --assess --type open --context context:primary-signature -vv "$U/Probe.command" 2>&1 | tr '\n' ' ')"
command -v syspolicy_check >/dev/null 2>&1 && fact "syspolicy_check distribution: $(limited 60 syspolicy_check distribution "$U/Probe.command" 2>&1 | tail -n 6 | tr '\n' ' ')"

# --- "double-click": open the quarantined .command through LaunchServices, as Finder does
rm -f "$MARK"; START="$(date '+%Y-%m-%d %H:%M:%S')"
limited 20 open "$U/Probe.command" >/dev/null 2>&1; rc=$?
n=0; while [ $n -lt 20 ] && [ ! -f "$MARK" ]; do sleep 1; n=$((n+1)); done
shot "1-double-click-quarantined-command"
if [ -f "$MARK" ]; then DC=ran; fact "double-click on the quarantined, unsigned .command: it RAN (open exit $rc)"
else DC=blocked; fact "double-click on the quarantined, unsigned .command: it did NOT run within 20 s (open exit $rc); Gatekeeper blocked it (see screenshot 1)"; fi
log show --start "$START" --style compact --predicate 'process == "syspolicyd" OR subsystem == "com.apple.syspolicy" OR subsystem == "com.apple.syspolicy.exec"' 2>/dev/null \
  | grep -iE 'probe|command|deny|reject|notarized|malware|unidentified' | head -n 15 | sed 's/^/LOG   /'
osascript -e 'quit app "Terminal"' >/dev/null 2>&1; pkill -x Terminal >/dev/null 2>&1; sleep 1
echo "$DC" > "${SHOTS:-$WORK}/double_click_result.txt" 2>/dev/null || true

# --- the README's Terminal route works on the quarantined folder (bash reads the script; Gatekeeper is not asked)
out="$(bash "$U/install.sh" --help 2>&1)"; case "$out" in *"Relay installer for macOS"*|*"--source DIR"*) pass "bash install.sh runs from the quarantined folder (Terminal route)" ;; *) fail "bash install.sh runs from the quarantined folder: $out" ;; esac
# --- after removing the mark (the README's one-liner) the double-click runs
xattr -dr com.apple.quarantine "$U"; rm -f "$MARK"
limited 20 open "$U/Probe.command" >/dev/null 2>&1
n=0; while [ $n -lt 20 ] && [ ! -f "$MARK" ]; do sleep 1; n=$((n+1)); done
if [ -f "$MARK" ]; then pass "after xattr -dr com.apple.quarantine, the double-click runs the .command"
else shot "2-double-click-unquarantined"; fact "even an unquarantined .command did not run here within 20 s (Terminal may not start on this CI machine); the double-click result above is then not meaningful"; DC=unknown; fi
osascript -e 'quit app "Terminal"' >/dev/null 2>&1; pkill -x Terminal >/dev/null 2>&1; sleep 1

# --- the Update item's way: 'open -a Terminal' on a .command made on this Mac (no mark, no Apple Events permission)
L="$WORK/local/Update Relay.command"; mkdir -p "$WORK/local"; printf '#!/bin/bash\ntouch "%s.upd"\n' "$MARK" > "$L"; chmod +x "$L"
limited 20 /usr/bin/open -a Terminal "$L" >/dev/null 2>&1
n=0; while [ $n -lt 20 ] && [ ! -f "$MARK.upd" ]; do sleep 1; n=$((n+1)); done
[ -f "$MARK.upd" ] && pass "open -a Terminal runs a .command made on this Mac (the Update Relay item; no permission prompt)" \
  || { [ "$DC" = unknown ] && fact "open -a Terminal did not run here (Terminal does not start on this CI machine)" || fail "open -a Terminal runs a .command made on this Mac"; }
osascript -e 'quit app "Terminal"' >/dev/null 2>&1; pkill -x Terminal >/dev/null 2>&1
# --- for comparison: telling Terminal through Apple Events (what the Update item did before): may need Automation
limited 20 osascript -e 'tell application "Terminal" to do script "true"' >/dev/null 2>"$WORK/ae.err"; rc=$?
fact "tell application \"Terminal\" to do script: exit $rc $(head -c 200 "$WORK/ae.err" | tr '\n' ' ') (a user's Mac asks 'Relay wants access to control Terminal' here; the Update item no longer does this)"
osascript -e 'quit app "Terminal"' >/dev/null 2>&1; pkill -x Terminal >/dev/null 2>&1

# --- the Relay app: built on this Mac with osacompile it opens; the same app downloaded (marked) would be checked
AS="$WORK/app.applescript"; printf 'display dialog "Relay GK test" giving up after 30\n' > "$AS"
APP="$WORK/Relay GK Test.app"; osacompile -o "$APP" "$AS" >/dev/null 2>&1 && pass "osacompile builds an app on this Mac" || fail "osacompile builds an app on this Mac"
fact "codesign of an osacompile app: $(codesign -dv "$APP" 2>&1 | grep -E 'Signature|Authority|flags' | tr '\n' ' ')"
xattr -p com.apple.quarantine "$APP" >/dev/null 2>&1 && fail "a locally built app has no quarantine mark" || pass "a locally built app has no quarantine mark"
limited 20 open "$APP" >/dev/null 2>&1; n=0; while [ $n -lt 15 ] && ! pgrep -f "Relay GK Test.app/Contents/MacOS" >/dev/null; do sleep 1; n=$((n+1)); done
shot "3-local-app-open"
pgrep -f "Relay GK Test.app/Contents/MacOS" >/dev/null && pass "the locally built app opens (no Gatekeeper block)" || fail "the locally built app opens (no Gatekeeper block)"
pkill -f "Relay GK Test.app/Contents/MacOS" >/dev/null 2>&1; sleep 1
xattr -w com.apple.quarantine "$QV" "$APP"; xattr -r -w com.apple.quarantine "$QV" "$APP" 2>/dev/null
limited 20 open "$APP" >/dev/null 2>&1; n=0; while [ $n -lt 15 ] && ! pgrep -f "Relay GK Test.app/Contents/MacOS" >/dev/null; do sleep 1; n=$((n+1)); done
shot "4-downloaded-app-open"
pgrep -f "Relay GK Test.app/Contents/MacOS" >/dev/null && fact "the same app with a download mark: it opened" || fact "the same app with a download mark: it did NOT open (Gatekeeper); building it on the Mac avoids this"
pkill -f "Relay GK Test.app/Contents/MacOS" >/dev/null 2>&1
finish
