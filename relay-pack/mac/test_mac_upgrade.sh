#!/bin/bash
# An update from the previous Mac version (CI VM, real user, dummy key): install the old installer's Relay, keep some
# data and a setting, install this version over it, then uninstall and prove nothing is left: Claude Code's files as
# they were, no LaunchAgent, no app, no Keychain item, no folder.
#   OLD_REF=<commit> bash relay-pack/mac/test_mac_upgrade.sh
set -u
[ "$(uname -s)" = "Darwin" ] || { echo "SKIP: needs macOS"; exit 0; }
. "$(dirname "$0")/testlib.sh"
OLD_REF="${OLD_REF:-019b9824d023fb8f1069431709dc759b3567ed9b}"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/relay-up.XXXXXX")"
T="$HOME/Library/Application Support/Relay"     # the default place, as a friend has it
OLD="$WORK/old"
backup_claude "$WORK/bk"
canon() { python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1])), sort_keys=True))' "$1" 2>/dev/null; }
claude_state() { for f in .claude/settings.json .claude.json .claude/CLAUDE.md; do printf '%s: ' "$f"; [ -f "$HOME/$f" ] && { canon "$HOME/$f" || cksum < "$HOME/$f"; } || echo absent; done; ls "$HOME/.claude/agents" "$HOME/.claude/skills" 2>/dev/null; }
BEFORE="$(claude_state)"
trap 'bash "$HERE/uninstall.sh" --target "$T" --yes >/dev/null 2>&1; security delete-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY >/dev/null 2>&1; git -C "$REPO" worktree remove --force "$OLD" >/dev/null 2>&1; restore_claude "$WORK/bk"; rm -rf "$WORK"' EXIT
[ -e "$T" ] && { fail "a Relay is already at $T on this machine"; finish; exit 1; }

git -C "$REPO" cat-file -e "$OLD_REF^{commit}" 2>/dev/null || git -C "$REPO" fetch -q --depth=1 origin "$OLD_REF" 2>/dev/null
git -C "$REPO" worktree add -q --detach "$OLD" "$OLD_REF" 2>/dev/null && pass "previous version checked out ($(git -C "$OLD" log -1 --format='%h %cs'))" || { fail "check out the previous version $OLD_REF"; finish; exit 1; }
RELAY_ANTHROPIC_API_KEY="$DUMMY" bash "$OLD/relay-pack/mac/install.sh" --source "$OLD/relay" --target "$T" --key-from-env --skip-key-test --no-link --yes > "$WORK/old.log" 2>&1 \
  && pass "the previous version installs" || { fail "the previous version installs"; tail -n 15 "$WORK/old.log"; }
wait_answers 30 && pass "  ... and its server answers" || fail "  ... and its server answers"
mkdir -p "$T/data"; echo "keep me" > "$T/data/upgrade_marker.txt"
printf '{"router": {"mode": "ask"}}\n' > "$T/config.local.json"
P1="$(server_pid)"

fake_claude "$WORK/bin"
bash "$HERE/install.sh" --source "$REPO/relay" --target "$T" --no-link --yes > "$WORK/new.log" 2>&1 \
  && pass "this version installs over it" || { fail "this version installs over it"; tail -n 15 "$WORK/new.log"; }
[ "$(cat "$T/data/upgrade_marker.txt" 2>/dev/null)" = "keep me" ] && pass "  ... the data folder is kept" || fail "  ... the data folder is kept"
[ -f "$T/config.local.json" ] && grep -q '"ask"' "$T/config.local.json" && pass "  ... his own settings (config.local.json) are kept" || fail "  ... config.local.json is kept"
cmp -s "$REPO/relay/relay.py" "$T/relay.py" && pass "  ... relay.py is the new one" || fail "  ... relay.py is the new one"
[ "$(security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY -w 2>/dev/null)" = "$DUMMY" ] && grep -q "no longer needs or uses your saved API key" "$WORK/new.log" \
  && pass "  ... the saved key is left in place, and the log says it is not used" || fail "  ... the saved key is left in place"
grep -q '"plan": true' "$T/config.local.json" && pass "  ... Relay now picks on the Claude plan" || fail "  ... the plan is switched on"
wait_answers 40 && P2="$(server_pid)" && [ -n "$P2" ] && [ "$P2" != "$P1" ] && pass "  ... the server restarted on the new code (pid $P1 -> $P2)" || fail "  ... the server restarted on the new code ($P1 -> ${P2:-none})"
c="$(grep -o 'route_hook.py' "$HOME/.claude/settings.json" | wc -l | tr -d ' ')"; [ "$c" = 1 ] && pass "  ... the hook is listed once" || fail "  ... the hook is listed once ($c)"
bash "$T/check.sh" --target "$T" > "$WORK/c.log" 2>&1 && pass "  ... check.sh all PASS" || { fail "  ... check.sh all PASS"; cat "$WORK/c.log"; }

out="$(bash "$T/uninstall.sh" --yes 2>&1)"; rc=$?
[ $rc = 0 ] && pass "uninstall exits 0" || fail "uninstall exits 0 ($rc)"
wait_silent 10 && pass "nothing answers at 127.0.0.1:8765" || fail "nothing answers at 127.0.0.1:8765"
[ ! -e "$T" ] && pass "no Relay folder" || fail "no Relay folder"
[ ! -e "$HOME/Library/LaunchAgents/$LABEL.plist" ] && ! launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1 && pass "no LaunchAgent (file or loaded)" || fail "no LaunchAgent"
[ ! -e "$HOME/Applications/Relay.app" ] && pass "no Relay.app" || fail "no Relay.app"
! security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY >/dev/null 2>&1 && pass "no Keychain item" || fail "no Keychain item"
for l in /usr/local/bin/relay /opt/homebrew/bin/relay "$HOME/.local/bin/relay" "$HOME/bin/relay"; do [ -L "$l" ] && fail "a relay link is left at $l"; done
AFTER="$(claude_state)"
if [ "$BEFORE" = "$AFTER" ]; then pass "Claude Code's files are as they were before the first install"
else fail "Claude Code's files are as they were before the first install"; diff <(echo "$BEFORE") <(echo "$AFTER") | head -n 20; fi
echo "$out" | sed 's/^/      /' | head -n 25
finish
