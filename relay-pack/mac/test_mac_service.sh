#!/bin/bash
# The background server as launchd runs it (CI VM, real user, a fake claude): it starts, comes back after a crash, stops
# and starts with bootout / bootstrap, writes its logs where check.sh says, listens only on this Mac, and check.sh
# tells the truth at each point.
#   bash relay-pack/mac/test_mac_service.sh
set -u
[ "$(uname -s)" = "Darwin" ] || { echo "SKIP: needs macOS"; exit 0; }
. "$(dirname "$0")/testlib.sh"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/relay-svc.XXXXXX")"
T="$HOME/Library/Application Support/Relay Svc Test"
D="gui/$(id -u)"; PL="$HOME/Library/LaunchAgents/$LABEL.plist"
backup_claude "$WORK/bk"
trap 'bash "$HERE/uninstall.sh" --target "$T" --yes >/dev/null 2>&1; restore_claude "$WORK/bk"; rm -rf "$WORK"' EXIT

fake_claude "$WORK/bin"
bash "$HERE/install.sh" --source "$REPO/relay" --target "$T" --no-link --yes > "$WORK/inst.log" 2>&1 \
  && pass "install with the server" || { fail "install with the server"; tail -n 20 "$WORK/inst.log"; }
wait_answers 30 && pass "server answers after install" || fail "server answers after install"
plutil -lint "$PL" >/dev/null && pass "the LaunchAgent file is valid (plutil -lint)" || fail "the LaunchAgent file is valid"
P1="$(server_pid)"; [ -n "$P1" ] && pass "launchd runs the server (pid $P1)" || fail "launchd runs the server"
L="$(lsof -nP -a -p "${P1:-0}" -iTCP -sTCP:LISTEN 2>/dev/null | awk 'NR>1 {print $9}' | sort -u | tr '\n' ' ')"
case "$L" in "127.0.0.1:8765 ") pass "listens only on 127.0.0.1:8765" ;; *) fail "listens only on 127.0.0.1:8765 (found: $L)" ;; esac
[ -f "$T/data/logs/server.err.log" ] && [ -f "$T/data/logs/server.out.log" ] && pass "logs are in data/logs/ (server.out.log, server.err.log)" || fail "logs are in data/logs/"
# the menu bar icon (tray.py): one osascript child of the server
n=0; while [ $n -lt 15 ] && ! pgrep -f RelayTarget >/dev/null; do sleep 1; n=$((n+1)); done
[ "$(pgrep -f RelayTarget | wc -l | tr -d ' ')" = 1 ] && pass "one menu bar icon runs" || fail "one menu bar icon runs"
fact "menu bar icon memory: $(ps -o rss= -p "$(pgrep -f RelayTarget | head -n 1)" 2>/dev/null | tr -d ' ') KB"
bash "$T/check.sh" --target "$T" > "$WORK/c.log" 2>&1 && pass "check.sh: all PASS while it runs" || { fail "check.sh: all PASS while it runs"; cat "$WORK/c.log"; }

# a crash: kill -9 (launchd counts it as a failed exit and starts it again, at most every 30 s)
kill -9 "$P1" 2>/dev/null; a="$(now_ms)"
wait_silent 5 >/dev/null
n=0; while [ $n -lt 75 ]; do P2="$(server_pid)"; [ -n "$P2" ] && [ "$P2" != "$P1" ] && answers && break; n=$((n+1)); sleep 1; done
b="$(now_ms)"
[ -n "${P2:-}" ] && [ "$P2" != "$P1" ] && answers && pass "after kill -9 launchd starts it again ($(( (b - a) / 1000 )) s, new pid $P2)" || fail "after kill -9 launchd starts it again (waited 75 s)"
# a plain stop signal (as at log-out, or Activity Monitor's Quit)
P2="$(server_pid)"; kill -TERM "$P2" 2>/dev/null
n=0; while [ $n -lt 75 ]; do P3="$(server_pid)"; [ -n "$P3" ] && [ "$P3" != "$P2" ] && answers && break; n=$((n+1)); sleep 1; done
[ -n "${P3:-}" ] && [ "$P3" != "$P2" ] && fact "after kill -TERM launchd started it again ($n s)" || fact "after kill -TERM it stays stopped until the next sign-in (launchd treats it as a clean exit); check.sh shows it"
answers || { launchctl kickstart -k "$D/$LABEL" >/dev/null 2>&1; wait_answers 30; }
launchctl kickstart -k "$D/$LABEL" >/dev/null 2>&1 && wait_answers 40 && pass "launchctl kickstart -k restarts it" || fail "launchctl kickstart -k restarts it"

# bootout: check.sh must say FAIL with the fix, not PASS
launchctl bootout "$D/$LABEL" >/dev/null 2>&1; wait_silent 15
bash "$T/check.sh" --target "$T" > "$WORK/c.log" 2>&1; rc=$?
{ [ $rc = 1 ] && grep -q "FAIL  LaunchAgent" "$WORK/c.log" && grep -q "FAIL  Server" "$WORK/c.log" && grep -q "launchctl bootstrap" "$WORK/c.log"; } \
  && pass "after bootout check.sh says FAIL for LaunchAgent and Server, with the command to fix it" || { fail "check.sh after bootout ($rc)"; cat "$WORK/c.log"; }
launchctl bootstrap "$D" "$PL" >/dev/null 2>&1 && wait_answers 40 && pass "bootstrap brings it back" || fail "bootstrap brings it back"
bash "$T/check.sh" --target "$T" >/dev/null 2>&1 && pass "check.sh all PASS again" || fail "check.sh all PASS again"
launchctl bootout "$D/$LABEL" >/dev/null 2>&1; sleep 2
launchctl bootstrap "$D" "$PL" >/dev/null 2>&1 && wait_answers 40 && pass "a second bootout / bootstrap round works" || fail "a second bootout / bootstrap round works"
# what macOS 13 and later list under Login Items (the user sees a 'Background item added' notice once)
command -v sfltool >/dev/null 2>&1 && fact "Login Items entry: $(sudo -n sfltool dumpbtm 2>/dev/null | grep -i -A6 'com.relay.server' | grep -iE 'name|disposition|executable' | head -n 3 | tr -s ' ' | tr '\n' ' ')"
grep -c . "$T/data/logs/server.err.log" >/dev/null 2>&1 && fact "server.err.log has $(wc -l < "$T/data/logs/server.err.log" | tr -d ' ') lines after the restarts"

# uninstall: no agent, nothing answering
bash "$T/uninstall.sh" --yes > "$WORK/u.log" 2>&1
! launchctl print "$D/$LABEL" >/dev/null 2>&1 && [ ! -e "$PL" ] && wait_silent 10 && pass "uninstall stops and removes the LaunchAgent" || fail "uninstall stops and removes the LaunchAgent"
finish
