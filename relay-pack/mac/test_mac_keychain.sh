#!/bin/bash
# Relay's API key in the Keychain, through the real code paths (CI VM only): install.sh stores it with /usr/bin/security,
# relay.get_key reads it, a second install updates it, check.sh looks for it, uninstall.sh deletes it. A temporary
# keychain is made the default for the test, so the CI user's own keychain is not used; it is put back at the end.
# Also: a locked keychain, a missing item, an item macOS must ask about (not made by security), odd characters, and
# the time each hook takes meanwhile (a hook runs inside every Claude chat: it must never hang).
#   bash relay-pack/mac/test_mac_keychain.sh
set -u
[ "$(uname -s)" = "Darwin" ] || { echo "SKIP: needs macOS"; exit 0; }
. "$(dirname "$0")/testlib.sh"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/relay-kc.XXXXXX")"
T="$WORK/Relay Kéy Test"
KC="$WORK/relay-test.keychain-db"; KCPW="relay-test-pw"
OLD_DEFAULT="$(security default-keychain -d user | sed -e 's/^ *"//' -e 's/"$//')"
OLD_LIST="$(security list-keychains -d user | sed -e 's/^ *"//' -e 's/"$//')"
backup_claude "$WORK/bk"
cleanup() {
  bash "$HERE/uninstall.sh" --target "$T" --yes >/dev/null 2>&1
  security delete-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY "$KC" >/dev/null 2>&1
  security default-keychain -d user -s "$OLD_DEFAULT" >/dev/null 2>&1
  # shellcheck disable=SC2086
  (IFS='
'; security list-keychains -d user -s $OLD_LIST) >/dev/null 2>&1
  security delete-keychain "$KC" >/dev/null 2>&1
  restore_claude "$WORK/bk"; rm -rf "$WORK"
}
trap cleanup EXIT
security create-keychain -p "$KCPW" "$KC" || { fail "create a temporary keychain"; exit 1; }
security set-keychain-settings "$KC"            # no auto-lock during the test
security unlock-keychain -p "$KCPW" "$KC"
# shellcheck disable=SC2086
(IFS='
'; security list-keychains -d user -s "$KC" $OLD_LIST)
security default-keychain -d user -s "$KC"
fact "default keychain for this test: $(security default-keychain -d user | tr -d ' ')"

inst() { # inst KEY [more args]: install (or update) with this key, no server, no link
  local k="$1"; shift
  RELAY_ANTHROPIC_API_KEY="$k" bash "$HERE/install.sh" --source "$REPO/relay" --target "$T" --key-from-env --skip-key-test --no-start --no-link --yes "$@" > "$WORK/inst.log" 2>&1
}
readkey() { # what Relay itself reads (no environment variable): relay.get_key through the Keychain
  env -u RELAY_ANTHROPIC_API_KEY -u RELAY_NO_KEYCHAIN "$T/bin/relay-python" -c 'import relay; k = relay.get_key("RELAY_ANTHROPIC_API_KEY"); print("<none>" if k is None else k)' 2>/dev/null
}
timed() { # timed SECONDS command... : prints "<ms> <exit>"
  local a b rc; a="$(now_ms)"; limited "$1" "${@:2}" >/dev/null 2>&1; rc=$?; b="$(now_ms)"; echo "$((b - a)) $rc"
}
hook_ms() { # the route hook and the Stop hook on a sample prompt, as Claude Code runs them
  local d="$WORK/hookdata.$1" r
  r="$(echo '{"session_id":"kc","prompt":"write a short poem about tea","hook_event_name":"UserPromptSubmit","cwd":"/tmp"}' \
       | { a="$(now_ms)"; limited 30 env -u RELAY_ANTHROPIC_API_KEY RELAY_DATA_DIR="$d" "$PYB" "$T/hooks/route_hook.py" >/dev/null 2>&1; rc=$?; b="$(now_ms)"; echo "$((b - a)) $rc"; })"
  echo "$r"
}

# 1. store and read back
inst "$DUMMY"; [ $? = 0 ] && pass "install stores a key" || { fail "install stores a key"; tail -n 20 "$WORK/inst.log"; }
PYB="$(head -n 1 "$T/python.path")"
[ "$(security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY -w "$KC" 2>/dev/null)" = "$DUMMY" ] && pass "the item is in the default keychain (service Relay)" || fail "the item is in the default keychain (service Relay)"
[ "$(readkey)" = "$DUMMY" ] && pass "relay.get_key reads it back (no environment variable)" || fail "relay.get_key reads it back: got $(readkey | cut -c1-12)..."
fact "the item's access list: $(security dump-keychain -a "$KC" 2>/dev/null | grep -E 'applications|/usr/bin/security|description' | head -n 4 | tr -s ' ' | tr '\n' ' ')"
# no prompt is needed: written and read by the same program, /usr/bin/security
r="$(timed 10 security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY -w)"; set -- $r
[ "$2" = 0 ] && [ "$1" -lt 3000 ] && pass "reading it needs no prompt ($1 ms)" || fail "reading it needs no prompt ($1 ms, exit $2)"

# 2. odd characters (keys are pasted; the installer refuses only spaces, quotes and backslashes)
for k in 'sk-ant-api03-Ab_c-9xYz-AA' 'sk-ant-$HOME%s%%#!&*?=+/;|<>(){}[]~^@,.:' "sk-ant-api03-$(head -c 66 /dev/urandom | base64 | tr -d '\n=' | tr '+/' '-_' | cut -c1-95)-AA"; do
  inst "$k"
  if [ $? = 0 ] && [ "$(readkey)" = "$k" ]; then pass "key with characters $(printf '%s' "$k" | tr -d 'A-Za-z0-9' | cut -c1-30) stored and read back exactly (update with -U)"
  else fail "key with characters $(printf '%s' "$k" | tr -d 'A-Za-z0-9' | cut -c1-30) stored and read back exactly"; tail -n 5 "$WORK/inst.log"; fi
  # which way did it go in: 'security -i' (key not on any command line) or the fallback
  printf 'add-generic-password -U -s RelayProbe -a probe -w "%s"\n' "$k" | security -i >/dev/null 2>&1
  [ "$(security find-generic-password -s RelayProbe -a probe -w 2>/dev/null)" = "$k" ] && pass "  ... through 'security -i' (never on a command line)" \
    || fact "  ... 'security -i' changed this key; the installer used its fallback (the key was on a command line for a moment)"
  security delete-generic-password -s RelayProbe -a probe >/dev/null 2>&1
done
for k in 'sk-ant with-space' 'sk-ant"quote' "sk-ant'quote" 'sk-ant\back'; do
  before="$(readkey)"; inst "$k"; rc=$?
  { [ $rc = 1 ] && grep -q "pasted wrongly" "$WORK/inst.log" && [ "$(readkey)" = "$before" ]; } \
    && pass "a pasted key with a space / quote / backslash is refused and the stored key is unchanged" || fail "refusal of a bad key ($rc)"
done
inst "$DUMMY" >/dev/null

# 3. check.sh sees it; a missing item gives a clear FAIL and a quick None
out="$(bash "$T/check.sh" --target "$T" --skip-agent 2>&1)"; echo "$out" | grep -q "PASS  API key" && pass "check.sh: API key PASS" || fail "check.sh: API key PASS"
security delete-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY "$KC" >/dev/null 2>&1
r="$(timed 10 "$T/bin/relay-python" -c 'import relay; assert relay.get_key("RELAY_ANTHROPIC_API_KEY") is None')"; set -- $r
[ "$2" = 0 ] && [ "$1" -lt 3000 ] && pass "no item: get_key gives None in $1 ms" || fail "no item: get_key gives None quickly ($1 ms, exit $2)"
out="$(bash "$T/check.sh" --target "$T" --skip-agent 2>&1)"; rc=$?
{ [ $rc = 1 ] && echo "$out" | grep -q "FAIL  API key: no Keychain item"; } && pass "check.sh: no item is a FAIL with the command to add it" || fail "check.sh: no item is a FAIL ($rc)"
set -- $(hook_ms missing); [ "$2" = 0 ] && [ "$1" -lt 5000 ] && pass "route hook with no key: exit 0 in $1 ms (limit 5000)" || fail "route hook with no key: $1 ms, exit $2"

# 4. a locked keychain: nobody types a password in CI, so this shows the worst case for a hook
inst "$DUMMY" >/dev/null
security lock-keychain "$KC"
( sleep 3; shot "kc-1-locked-read" ) &
r="$(timed 30 "$T/bin/relay-python" -c 'import relay; print(relay.get_key("RELAY_ANTHROPIC_API_KEY"))')"; set -- $r
fact "locked keychain: get_key took $1 ms (exit $2)"
[ "$1" -lt 7000 ] && pass "locked keychain: get_key returns within its time limit ($1 ms)" || fail "locked keychain: get_key returns within its time limit ($1 ms)"
set -- $(hook_ms locked); fact "locked keychain: route hook took $1 ms (exit $2)"
[ "$2" = 0 ] && [ "$1" -lt 5000 ] && pass "locked keychain: route hook ends inside Claude Code's 5 s hook limit ($1 ms)" || fail "locked keychain: route hook ends inside Claude Code's 5 s hook limit ($1 ms, exit $2)"
set -- $(hook_ms locked2); fact "locked keychain, second prompt: route hook took $1 ms (exit $2)"
[ "$2" = 0 ] && [ "$1" -lt 5000 ] && pass "locked keychain, second prompt: route hook inside 5 s ($1 ms)" || fail "locked keychain, second prompt: route hook inside 5 s ($1 ms, exit $2)"
r="$(timed 40 bash "$T/check.sh" --target "$T" --skip-agent)"; set -- $r
fact "locked keychain: check.sh took $1 ms (exit $2)"; [ "$2" != 142 ] && pass "locked keychain: check.sh finishes ($1 ms)" || fail "locked keychain: check.sh finishes (hit 40 s)"
( sleep 5; shot "kc-2-locked-install" ) &
a="$(now_ms)"; limited 150 env RELAY_ANTHROPIC_API_KEY="$DUMMY-2" RELAY_KEYCHAIN_WAIT=20 bash "$HERE/install.sh" --source "$REPO/relay" --target "$T" --key-from-env --skip-key-test --no-start --no-link --yes > "$WORK/inst.log" 2>&1; rc=$?; b="$(now_ms)"
fact "locked keychain: install.sh took $((b - a)) ms (exit $rc) with a 20 s Keychain wait (90 s by default)"
{ [ $rc = 1 ] && grep -q "did not answer within 20 seconds" "$WORK/inst.log" && grep -q "security unlock-keychain" "$WORK/inst.log"; } \
  && pass "locked keychain: install.sh stops after its wait with a clear message ($((b - a)) ms)" || { fail "locked keychain: install.sh stops with a clear message (exit $rc)"; tail -n 6 "$WORK/inst.log"; }
security unlock-keychain -p "$KCPW" "$KC"

# 5. an item macOS must ask about: made with an access list that does not trust /usr/bin/security
security delete-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY "$KC" >/dev/null 2>&1
security add-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY -w "$DUMMY" -T /usr/bin/true "$KC"
( sleep 3; shot "kc-3-acl-prompt" ) &
r="$(timed 30 "$T/bin/relay-python" -c 'import relay; print(relay.get_key("RELAY_ANTHROPIC_API_KEY") is not None)')"; set -- $r
fact "item that needs a prompt: get_key took $1 ms (exit $2)"
[ "$1" -lt 7000 ] && pass "item that needs a prompt: get_key returns within its time limit ($1 ms)" || fail "item that needs a prompt: get_key returns within its time limit ($1 ms)"
set -- $(hook_ms acl); [ "$2" = 0 ] && [ "$1" -lt 5000 ] && pass "item that needs a prompt: route hook inside 5 s ($1 ms)" || fail "item that needs a prompt: route hook inside 5 s ($1 ms, exit $2)"
pkill -f SecurityAgent >/dev/null 2>&1; sleep 1
security delete-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY "$KC" >/dev/null 2>&1

# 6. uninstall removes the item
inst "$DUMMY" >/dev/null
bash "$T/uninstall.sh" --yes > "$WORK/un.log" 2>&1
grep -q "removed the Keychain item" "$WORK/un.log" && ! security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY "$KC" >/dev/null 2>&1 \
  && pass "uninstall.sh deletes the item and says so" || fail "uninstall.sh deletes the item and says so"
inst "$DUMMY" >/dev/null; bash "$T/uninstall.sh" --yes --keep-key > "$WORK/un.log" 2>&1
security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY "$KC" >/dev/null 2>&1 && pass "uninstall.sh --keep-key keeps it" || fail "uninstall.sh --keep-key keeps it"
finish
