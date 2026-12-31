#!/bin/bash
# Checks a Relay install on macOS. Prints PASS/FAIL/SKIP rows, exits 1 if any FAIL.
#   bash check.sh [--target DIR] [--json] [--skip-agent] [--real-mac]
# --skip-agent  do not require the LaunchAgent/server (an install made with --no-start)
# --real-mac    the end of README-mac.md's 5-minute test on a real Mac: adds timed checks and asks three yes / no
#               questions about what macOS showed, then prints one PASS / FAIL block to send back
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
TARGET=""; JSON=0; SKIP_AGENT=0; REAL=0
while [ $# -gt 0 ]; do
  case "$1" in
    --target) [ -n "${2:-}" ] || { echo "$1 needs a value" >&2; exit 2; }; TARGET="$2"; shift 2 ;;
    --json) JSON=1; shift ;;
    --skip-agent) SKIP_AGENT=1; shift ;;
    --real-mac) REAL=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
case "$TARGET" in ""|/*) ;; *) TARGET="$PWD/$TARGET" ;; esac   # the relay wrapper cd-s here from anywhere
if [ -n "$TARGET" ]; then   # resolve "." and ".." so a folder is never named two ways (and the safety check below sees it)
  _d="$TARGET"; _t=""; _s=0
  while [ ! -d "$_d" ]; do _b="$(basename "$_d")"; _d="$(dirname "$_d")"
    case "$_b" in .) ;; ..) _s=$((_s+1)) ;; *) if [ "$_s" -gt 0 ]; then _s=$((_s-1)); else _t="/$_b$_t"; fi ;; esac; done
  _p="$(cd "$_d" && pwd)"; while [ "$_s" -gt 0 ]; do _p="$(dirname "$_p")"; _s=$((_s-1)); done
  [ "$_p" = / ] && _p=""; TARGET="$_p$_t"; [ -n "$TARGET" ] || TARGET=/
fi
if [ -z "$TARGET" ]; then
  if [ -f "$HERE/relay.py" ]; then TARGET="$HERE"; else TARGET="$HOME/Library/Application Support/Relay"; fi
fi
FAILS=0; ROWS=""; JROWS=""
row() { # status name detail
  [ "$1" = FAIL ] && FAILS=$((FAILS+1))
  ROWS="${ROWS}$1  $2: $3
"
  d="$(printf '%s' "$3" | LC_ALL=C tr '\000-\037\177' ' ' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')"   # control characters would break the JSON
  JROWS="${JROWS}${JROWS:+,}{\"status\":\"$1\",\"name\":\"$2\",\"detail\":\"$d\"}"
}

PY=""; [ -f "$TARGET/python.path" ] && PY="$(head -n 1 "$TARGET/python.path")"
if [ -n "$PY" ] && [ -x "$PY" ]; then
  v="$("$PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3]); sys.exit(0 if sys.version_info >= (3,12) else 1)' 2>&1)" \
    && row PASS "Python" "$v ($PY)" || row FAIL "Python" "needs 3.12 or newer, found: $v"
else
  row FAIL "Python" "no usable Python recorded in $TARGET/python.path; run the installer again"
fi

missing=""
for f in relay.py server.py mcp_server.py router_v5.py config.json hooks/route_hook.py hooks/turn_done_hook.py pause.py bin/relay bin/relay-python web/index.html web/tour.html; do
  [ -e "$TARGET/$f" ] || missing="$missing $f"
done
[ -z "$missing" ] && row PASS "Files" "Relay's files are in $TARGET" || row FAIL "Files" "missing:$missing"

login_cmd() { # the whole path: a fresh Terminal window does not know `claude`
  local c; c="$("$PY" -I "$TARGET/relay_setup.py" plan-exe 2>/dev/null | tr -d '\r')"
  printf '"%s" auth login' "${c:-$HOME/.local/bin/claude}"
}
PLAN=""
if [ -n "$PY" ] && [ -x "$PY" ] && [ -f "$TARGET/relay_setup.py" ]; then PLAN="$("$PY" -I "$TARGET/relay_setup.py" plan-get --relay "$TARGET" 2>/dev/null)"; fi
[ "$PLAN" != "PLAN-SWITCH: unset" ] || PLAN="PLAN-SWITCH: on"   # config.json ships it on
kc=44   # "no such item"
if [ "$PLAN" != "PLAN-SWITCH: on" ] && command -v security >/dev/null 2>&1; then
  # only for a key an older Relay saved. A locked keychain or a macOS question waits for the user: give it 10 s
  # (perl's alarm: macOS has no 'timeout')
  perl -e 'alarm shift @ARGV; exec @ARGV or exit 127' 10 security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY -w >/dev/null 2>&1; kc=$?
fi
if [ "$PLAN" = "PLAN-SWITCH: on" ]; then
  # asked with the server's own PATH (from its LaunchAgent): the Relay app's PATH is shorter than Terminal's
  P="$(sed -n 's|.*<key>PATH</key><string>\(.*\)</string>.*|\1|p' "$HOME/Library/LaunchAgents/com.relay.server.plist" 2>/dev/null)"
  # only the PLAN line is read: the other lines hold the account's e-mail, which never goes into this report
  case "$(PATH="${P:-$PATH}" "$PY" -I "$TARGET/relay_setup.py" plan-check 2>/dev/null | tr -d '\r' | sed -n 's/^PLAN: //p')" in
    ok) row PASS "Claude plan" "Relay uses your own Claude plan; Claude Code is signed in" ;;
    not_found) row FAIL "Claude plan" "Relay cannot find Claude Code. In Terminal type: curl -fsSL https://claude.ai/install.sh | bash" ;;
    signed_out) row FAIL "Claude plan" "Claude Code is not signed in. In Terminal type: $(login_cmd)" ;;
    not_plan) row FAIL "Claude plan" "Relay needs a paid Claude plan. This Claude Code is signed in with a free account, or one that charges for each use. To sign in with another account, type in Terminal: $(login_cmd)" ;;
    old) row FAIL "Claude plan" "Claude Code is too old for Relay. To update it, type in Terminal: curl -fsSL https://claude.ai/install.sh | bash" ;;
    *) row FAIL "Claude plan" "Claude Code did not answer. Run this check again in a few minutes." ;;
  esac
elif [ "$kc" = 0 ]; then row PASS "API key" "Relay uses your API key; to use your Claude plan instead, type in Terminal: \"$TARGET/bin/relay\" key plan"
elif [ "$kc" = 142 ] || [ "$kc" = 36 ] || [ "$kc" = 51 ] || [ "$kc" = 128 ]; then row FAIL "API key" "your Keychain did not answer (it is locked, or macOS is asking you for permission); unlock it by typing: security unlock-keychain, then click Allow if macOS asks"
else row FAIL "Claude plan" "Relay is not using your Claude plan. Run the Relay installer again."; fi

if [ "$SKIP_AGENT" = 1 ]; then
  row SKIP "LaunchAgent" "not required (--skip-agent)"; row SKIP "Server" "not required (--skip-agent)"
else
  if command -v launchctl >/dev/null 2>&1 && launchctl print "gui/$(id -u)/com.relay.server" >/dev/null 2>&1; then row PASS "LaunchAgent" "Relay is set to start when you sign in"
  else row FAIL "LaunchAgent" "Relay is not set to start when you sign in; in Terminal type: launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.relay.server.plist (if it turns itself off, allow 'python3' in System Settings > General > Login Items & Extensions)"; fi
  code="$(curl -s -m 3 -o /dev/null -w '%{http_code}' http://127.0.0.1:8765/ 2>/dev/null)"
  case "$code" in ""|000) row FAIL "Server" "Relay is not answering at http://127.0.0.1:8765 (the reason may be in: $TARGET/data/logs/server.err.log)" ;; *) row PASS "Server" "answers at http://127.0.0.1:8765 (HTTP $code)" ;; esac
fi

# Only the parts chosen at install are checked (data/parts.json; no file = an older install with every part).
PARTS_NOW="code,extras,browser"
if [ -n "$PY" ] && [ -x "$PY" ] && [ -f "$TARGET/relay_setup.py" ]; then
  got="$("$PY" -I "$TARGET/relay_setup.py" parts-get --relay "$TARGET" --platform mac 2>/dev/null)" && [ -n "$got" ] && PARTS_NOW="$got"
fi
row PASS "Parts" "$PARTS_NOW (add one: run the installer you downloaded with --parts; remove one: uninstall.sh --part NAME)"
# One row per Chromium browser profile (13 Dec 2026): did Relay hear from the extension in it? Never a FAIL: adding it to a
# profile is the person's choice (the Relay app's Browsers item, or run: relay-python browsers.py add BROWSER FOLDER).
case ",$PARTS_NOW," in *,browser,*)
if [ -n "$PY" ] && [ -x "$PY" ] && [ -f "$TARGET/browsers.py" ]; then
  MENU="$("$PY" -I "$TARGET/browsers.py" list --menu --relay "$TARGET" 2>/dev/null)"
  if [ -z "$MENU" ]; then row SKIP "Browsers" "no Chromium browser found in Applications"
  else
    TAB="$(printf '\t')"
    printf '%s\n' "$MENU" | while IFS="$TAB" read -r _id _folder _label _state; do
      [ -n "$_id" ] || continue
      if [ "$_state" = seen ]; then echo "PASS${TAB}$_label${TAB}Relay saw the extension working"; else echo "SKIP${TAB}$_label${TAB}not added (optional)"; fi
    done > "${TMPDIR:-/tmp}/relay-browsers.$$"
    while IFS="$TAB" read -r _st _lb _dt; do row "$_st" "Browser: $_lb" "$_dt"; done < "${TMPDIR:-/tmp}/relay-browsers.$$"
    rm -f "${TMPDIR:-/tmp}/relay-browsers.$$"
  fi
fi
;;
esac
S="$HOME/.claude/settings.json"
case ",$PARTS_NOW," in *,code,*)
if [ -f "$S" ] && grep -qF "$TARGET/hooks/route_hook.py" "$S" && grep -qF "$TARGET/hooks/turn_done_hook.py" "$S"; then row PASS "Claude Code hooks" "Relay is connected to Claude Code"
else row FAIL "Claude Code hooks" "Relay is not connected to Claude Code; run the installer again"; fi
# Terminal status line (4 Dec 2026): information only. Yours is never replaced.
if [ -n "$PY" ] && [ -f "$TARGET/relay_setup.py" ]; then
  case "$("$PY" -I "$TARGET/relay_setup.py" statusline-check --settings "$S" --relay "$TARGET" 2>/dev/null)" in
    "STATUSLINE: relay") row PASS "Terminal" "the status line shows the model Relay suggests" ;;
    "STATUSLINE: relay-wrapped") row PASS "Terminal" "your status line first, Relay's suggestion under it" ;;
    "STATUSLINE: other") row PASS "Terminal" "your own status line is kept; each message still shows Relay's line" ;;
    "STATUSLINE: none") row PASS "Terminal" "status line off; each message still shows Relay's line" ;;
  esac
fi
;;
*) row SKIP "Claude Code hooks" "the Claude Code part is not chosen" ;;
esac

if command -v security >/dev/null 2>&1; then
  [ -s "$TARGET/macos_ca.pem" ] && row PASS "Certificates" "macos_ca.pem present" || row FAIL "Certificates" "macos_ca.pem missing (HTTPS may fail with python.org Python)"
else
  row SKIP "Certificates" "not macOS"
fi

if [ -f "$TARGET/activation_policy.json" ]; then
  st=""; [ -n "$PY" ] && [ -x "$PY" ] && st="$("$PY" -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import activation; print(activation.status())' "$TARGET" 2>/dev/null)"
  case "$st" in
    ok) row PASS "Activation" "this Mac is activated with an invite PIN" ;;
    *) row FAIL "Activation" "not activated (${st:-unknown}); run: \"$TARGET/bin/relay-python\" \"$TARGET/activation.py\"" ;;
  esac
else
  row SKIP "Activation" "not needed (public edition)"
fi

if [ "$REAL" = 1 ]; then
  ms() { perl -MTime::HiRes=time -e 'printf "%d\n", time()*1000'; }
  if [ -n "$PY" ] && [ -x "$PY" ]; then
    a="$(ms)"; echo '{"session_id":"realmac","prompt":"write a haiku about tea","hook_event_name":"UserPromptSubmit","cwd":"/tmp"}' \
      | perl -e 'alarm shift @ARGV; exec @ARGV or exit 127' 15 "$PY" "$TARGET/hooks/route_hook.py" >/dev/null 2>&1; rc=$?; b="$(ms)"
    [ "$rc" = 0 ] && [ $((b - a)) -lt 5000 ] && row PASS "Route hook" "$((b - a)) ms (Claude Code allows 5000)" || row FAIL "Route hook" "exit $rc in $((b - a)) ms"
  fi
  A="$HOME/Applications/Relay.app"
  if [ -d "$A" ]; then xattr -p com.apple.quarantine "$A" >/dev/null 2>&1 && row FAIL "Relay app" "macOS still treats it as a downloaded file and may block it" || row PASS "Relay app" "made on this Mac, so macOS does not block it"
  else row FAIL "Relay app" "not in ~/Applications"; fi
  row PASS "This Mac" "macOS $(sw_vers -productVersion 2>/dev/null) $(uname -m), Python $("${PY:-false}" -c 'import sys; print(sys.version.split()[0])' 2>/dev/null)"
  if [ -t 0 ]; then
    q() { printf '%s [y/n] ' "$2"; read -r a; case "$a" in y|Y|yes) row PASS "$1" "$3" ;; *) row FAIL "$1" "$4" ;; esac; }
    echo
    q "Install" "Did the steps in README-mac.md install Relay without anything you could not get past?" "yes" "no: note the exact message"
    q "Relay app" "Open Relay from ~/Applications. Does it show its window, and does Check Relay say everything checks out?" "yes" "no"
    q "Claude Code" "Restart Claude Code and send one message. Does it answer normally (no hook error)?" "yes" "no: note the error"
  fi
fi

if [ "$JSON" = 1 ]; then
  printf '{"ok":%s,"rows":[%s]}\n' "$([ "$FAILS" = 0 ] && echo true || echo false)" "$JROWS"
else
  [ "$REAL" = 1 ] && printf '\n===== RELAY REAL MAC RESULT: %s (copy this block) =====\n' "$([ "$FAILS" = 0 ] && echo PASS || echo FAIL)"
  printf '%s' "$ROWS"
  [ "$FAILS" = 0 ] && echo "Everything checks out." || echo "$FAILS check(s) failed."
  echo "To remove Relay, type in Terminal: bash \"$TARGET/uninstall.sh\""
  [ "$REAL" = 1 ] && echo "====="
fi
[ "$FAILS" = 0 ]
