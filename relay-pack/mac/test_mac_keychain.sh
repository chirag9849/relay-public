#!/bin/bash
# A key an older Relay saved in the Keychain (CI VM only): an update leaves it alone, relay.get_key still reads it,
# check.sh never FAILs over a key, uninstall.sh deletes it. A temporary keychain is made the default for the test, so the
# CI user's own keychain is not used; it is put back at the end. Also: a locked keychain, a missing item, an item macOS
# must ask about (not made by security), and the time each hook takes meanwhile (a hook runs inside every Claude chat).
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

fake_claude "$WORK/bin"
inst() { bash "$HERE/install.sh" --source "$REPO/relay" --target "$T" --no-start --no-link --yes > "$WORK/inst.log" 2>&1; }
store() { security add-generic-password -U -s Relay -a RELAY_ANTHROPIC_API_KEY -w "$1" "$KC"; }   # as an older Relay saved it
plan() { "$PYB" -I "$T/relay_setup.py" plan-set --relay "$T" "$1" >/dev/null; }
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

# 1. an install leaves the saved key alone, and Relay can still read it
store "$DUMMY"
inst; [ $? = 0 ] && pass "install over a saved key" || { fail "install over a saved key"; tail -n 20 "$WORK/inst.log"; }
PYB="$(head -n 1 "$T/python.path")"
grep -q "no longer needs or uses your saved API key" "$WORK/inst.log" && pass "it says the key is not used" || fail "it says the key is not used"
[ "$(security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY -w "$KC" 2>/dev/null)" = "$DUMMY" ] && pass "the item is unchanged (service Relay)" || fail "the item is unchanged (service Relay)"
[ "$(readkey)" = "$DUMMY" ] && pass "relay.get_key reads it back (no environment variable)" || fail "relay.get_key reads it back: got $(readkey | cut -c1-12)..."
fact "the item's access list: $(security dump-keychain -a "$KC" 2>/dev/null | grep -E 'applications|/usr/bin/security|description' | head -n 4 | tr -s ' ' | tr '\n' ' ')"
# no prompt is needed: written and read by the same program, /usr/bin/security
r="$(timed 10 security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY -w)"; set -- $r
[ "$2" = 0 ] && [ "$1" -lt 3000 ] && pass "reading it needs no prompt ($1 ms)" || fail "reading it needs no prompt ($1 ms, exit $2)"

# 3. check.sh: the plan while it is on, the saved key while it is off; with neither, the plan row fails
out="$(bash "$T/check.sh" --target "$T" --skip-agent 2>&1)"; echo "$out" | grep -q "PASS  Claude plan" && ! echo "$out" | grep -q "API key" \
  && pass "check.sh: Claude plan PASS, no key row" || fail "check.sh: Claude plan PASS, no key row"
plan off
out="$(bash "$T/check.sh" --target "$T" --skip-agent 2>&1)"; echo "$out" | grep -q "PASS  API key" && pass "check.sh: saved key PASS while the plan is off" || fail "check.sh: saved key PASS while the plan is off"
security delete-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY "$KC" >/dev/null 2>&1
r="$(timed 10 "$T/bin/relay-python" -c 'import relay; assert relay.get_key("RELAY_ANTHROPIC_API_KEY") is None')"; set -- $r
[ "$2" = 0 ] && [ "$1" -lt 3000 ] && pass "no item: get_key gives None in $1 ms" || fail "no item: get_key gives None quickly ($1 ms, exit $2)"
out="$(bash "$T/check.sh" --target "$T" --skip-agent 2>&1)"
{ echo "$out" | grep -q "FAIL  Claude plan" && ! echo "$out" | grep -qE "FAIL +API key"; } && pass "check.sh: plan off and no key: the plan row says so" || fail "check.sh: plan off and no key"
set -- $(hook_ms missing); [ "$2" = 0 ] && [ "$1" -lt 5000 ] && pass "route hook with no key: exit 0 in $1 ms (limit 5000)" || fail "route hook with no key: $1 ms, exit $2"

# 4. a locked keychain: nobody types a password in CI, so this shows the worst case for a hook
store "$DUMMY"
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
limited 150 bash "$HERE/install.sh" --source "$REPO/relay" --target "$T" --no-start --no-link --yes > "$WORK/inst.log" 2>&1 \
  && pass "locked keychain: install.sh still finishes" || { fail "locked keychain: install.sh still finishes"; tail -n 6 "$WORK/inst.log"; }
security unlock-keychain -p "$KCPW" "$KC"

# 5. an item macOS must ask about: made with an access list that does not trust /usr/bin/security
plan off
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
store "$DUMMY"
bash "$T/uninstall.sh" --yes > "$WORK/un.log" 2>&1
grep -q "removed the saved API key from your Keychain" "$WORK/un.log" && ! security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY "$KC" >/dev/null 2>&1 \
  && pass "uninstall.sh deletes the item and says so" || fail "uninstall.sh deletes the item and says so"
inst; store "$DUMMY"; bash "$T/uninstall.sh" --yes --keep-key > "$WORK/un.log" 2>&1
security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY "$KC" >/dev/null 2>&1 && pass "uninstall.sh --keep-key keeps it" || fail "uninstall.sh --keep-key keeps it"
finish
