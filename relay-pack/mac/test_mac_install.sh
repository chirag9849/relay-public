#!/bin/bash
# End-to-end test of the Mac installer on a THROWAWAY macOS machine (CI VM). It uses the real HOME, because launchd
# and the Keychain need the real user, but backs up and restores ~/.claude/settings.json and ~/.claude.json.
# A fake claude and a dummy saved key: no real sign-in or key is ever used. Prints PASS/FAIL lines; exits non-zero on any FAIL.
#   bash relay-pack/mac/test_mac_install.sh
set -u
[ "$(uname -s)" = "Darwin" ] || { echo "SKIP: this test needs macOS"; exit 0; }

. "$(dirname "$0")/testlib.sh"
TARGET="$HOME/Library/Application Support/Relay Test Space"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/relay-mactest.XXXXXX")"
BK="$WORK/backup"; mkdir -p "$BK"
for f in .claude/settings.json .claude.json .claude/CLAUDE.md; do
  if [ -f "$HOME/$f" ]; then mkdir -p "$BK/$(dirname "$f")"; cp -p "$HOME/$f" "$BK/$f"; echo "$f" >> "$BK/list"; else echo "$f" >> "$BK/absent"; fi
done
restore() {
  bash "$HERE/uninstall.sh" --target "$TARGET" --yes >/dev/null 2>&1
  [ -f "$BK/list" ] && while read -r f; do cp -p "$BK/$f" "$HOME/$f"; done < "$BK/list"
  [ -f "$BK/absent" ] && while read -r f; do rm -f "$HOME/$f"; done < "$BK/absent"
  security delete-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY >/dev/null 2>&1
  rm -rf "$WORK"
}
trap restore EXIT

echo "== install (target has a space: $TARGET)"
fake_claude "$WORK/bin"
security add-generic-password -U -s Relay -a RELAY_ANTHROPIC_API_KEY -w "$DUMMY"   # a key an older Relay saved
bash "$HERE/install.sh" --source "$REPO/relay" --target "$TARGET" --yes
[ $? = 0 ] && pass "install.sh exits 0" || fail "install.sh exits 0"

t "relay.py copied" test -f "$TARGET/relay.py"
t "server.py copied" test -f "$TARGET/server.py"
t "hooks copied" test -f "$TARGET/hooks/route_hook.py"
t "tests/ not copied" test ! -e "$TARGET/tests"
t "no .ps1 copied" test -z "$(find "$TARGET" -name '*.ps1' | head -1)"
t "macos_ca.pem present" test -s "$TARGET/macos_ca.pem"
t "bin/relay present" test -x "$TARGET/bin/relay"
BACK="$(security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY -w 2>/dev/null)"
[ "$BACK" = "$DUMMY" ] && pass "the saved key is left as it was" || fail "the saved key is left as it was"
BACK=""
t "no Change Key.command" test ! -e "$TARGET/bin/Change Key.command"
t "Relay picks on the Claude plan" grep -q '"plan": true' "$TARGET/config.local.json"
t "LaunchAgent loaded" launchctl print "gui/$(id -u)/$LABEL"
n=0; while [ $n -lt 20 ]; do curl -s -m 2 -o /dev/null http://127.0.0.1:8765/ && break; n=$((n+1)); sleep 1; done
[ $n -lt 20 ] && pass "server answers within 20 s" || { fail "server answers within 20 s"; tail -n 20 "$TARGET/data/logs/server.err.log" 2>/dev/null; }
bash "$TARGET/check.sh" --target "$TARGET"; [ $? = 0 ] && pass "check.sh exits 0" || fail "check.sh exits 0"
APP="$HOME/Applications/Relay.app"
t "Relay.app exists" test -d "$APP"
if xattr -p com.apple.quarantine "$APP" >/dev/null 2>&1; then fail "Relay.app has no quarantine attribute"; else pass "Relay.app has no quarantine attribute"; fi
t "settings.json has Relay's route hook" grep -qF "$TARGET/hooks/route_hook.py" "$HOME/.claude/settings.json"
t "claude.json has the relay MCP server" grep -qF "$TARGET/mcp_server.py" "$HOME/.claude.json"
PYB="$(head -n 1 "$TARGET/python.path")"
echo '{"session_id":"mactest","prompt":"hello there","hook_event_name":"UserPromptSubmit","cwd":"/tmp"}' | RELAY_DATA_DIR="$WORK/hookdata" "$PYB" "$TARGET/hooks/route_hook.py" >/dev/null 2>&1
[ $? = 0 ] && pass "route hook exits 0 on a sample prompt" || fail "route hook exits 0 on a sample prompt"
"$TARGET/bin/relay-python" -c "import pause, os; os.environ['RELAY_DATA_DIR']='$WORK/pd'; print(pause.toggle()); print(pause.toggle())" >/dev/null 2>&1
[ $? = 0 ] && pass "pause toggle works" || fail "pause toggle works"

echo "== install again (idempotent)"
bash "$HERE/install.sh" --source "$REPO/relay" --target "$TARGET" --yes >/dev/null
[ $? = 0 ] && pass "second install exits 0" || fail "second install exits 0"
N="$(grep -o 'route_hook.py' "$HOME/.claude/settings.json" | wc -l | tr -d ' ')"
[ "$N" = 1 ] && pass "hook listed once after a second install" || fail "hook listed once after a second install (found $N)"
bash "$TARGET/check.sh" --target "$TARGET" >/dev/null; [ $? = 0 ] && pass "check.sh exits 0 after update" || fail "check.sh exits 0 after update"

echo "== uninstall"
bash "$TARGET/uninstall.sh" --yes
[ $? = 0 ] && pass "uninstall.sh exits 0" || fail "uninstall.sh exits 0"
sleep 1
t "target folder gone" test ! -e "$TARGET"
t "LaunchAgent file gone" test ! -e "$HOME/Library/LaunchAgents/$LABEL.plist"
if launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1; then fail "LaunchAgent unloaded"; else pass "LaunchAgent unloaded"; fi
t "Relay.app gone" test ! -e "$APP"
if security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY >/dev/null 2>&1; then fail "Keychain item gone"; else pass "Keychain item gone"; fi
if [ -f "$HOME/.claude/settings.json" ] && grep -qF "route_hook.py" "$HOME/.claude/settings.json"; then fail "hooks removed from settings.json"; else pass "hooks removed from settings.json"; fi
if curl -s -m 2 -o /dev/null http://127.0.0.1:8765/; then fail "server stopped"; else pass "server stopped"; fi
bash "$HERE/uninstall.sh" --target "$TARGET" --yes >/dev/null; [ $? = 0 ] && pass "uninstall again exits 0" || fail "uninstall again exits 0"

echo "== quarantine: a downloaded folder still installs"
Q="$WORK/q"; mkdir -p "$Q/pack/mac" "$Q/pack/Relay" "$Q/out"
cp "$HERE"/*.sh "$HERE"/*.py "$HERE"/*.applescript "$HERE/Install Relay.command" "$Q/pack/mac/" 2>/dev/null
cp "$REPO/relay-pack/src/relay_setup.py" "$Q/pack/mac/"
"$PYB" -I "$HERE/copy_relay.py" "$REPO/relay" "$Q/pack/Relay" >/dev/null
( cd "$Q" && ditto -c -k --keepParent pack pack.zip )
xattr -w com.apple.quarantine "0081;00000000;Safari;" "$Q/pack.zip"
ditto -x -k "$Q/pack.zip" "$Q/out"
if xattr -p com.apple.quarantine "$Q/out/pack/mac/install.sh" >/dev/null 2>&1; then pass "extracted files carry the quarantine mark (as Safari does)"; else echo "NOTE  extracted files carry no quarantine mark on this macOS (the test still proves the install runs)"; fi
bash "$Q/out/pack/mac/install.sh" --source "$Q/out/pack/Relay" --target "$TARGET" --no-start --yes >/dev/null
[ $? = 0 ] && pass "bash install.sh runs from the quarantined, extracted folder" || fail "bash install.sh runs from the quarantined, extracted folder"
if xattr -lr "$TARGET" 2>/dev/null | grep -q com.apple.quarantine; then fail "installed files carry no quarantine mark"; else pass "installed files carry no quarantine mark"; fi

echo
if [ "$FAILS" = 0 ]; then echo "ALL PASSED"; else echo "$FAILS FAILED"; fi
[ "$FAILS" = 0 ]
