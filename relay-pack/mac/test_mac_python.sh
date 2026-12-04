#!/bin/bash
# Which Python a friend's Mac has, acted out on a CI VM: none at all (only Apple's /usr/bin/python3), an old one (3.9),
# and only python.org's (no Homebrew). The installer must find out before it changes anything, say what to do, and
# never run /usr/bin/python3 (on a Mac without the developer tools that opens an "install the tools" window).
#   bash relay-pack/mac/test_mac_python.sh
set -u
[ "$(uname -s)" = "Darwin" ] || { echo "SKIP: needs macOS"; exit 0; }
. "$(dirname "$0")/testlib.sh"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/relay-py.XXXXXX")"
T="$WORK/Relay Py Test"
backup_claude "$WORK/bk"
trap 'bash "$HERE/uninstall.sh" --target "$T" --yes >/dev/null 2>&1; restore_claude "$WORK/bk"; rm -rf "$WORK"' EXIT
fact "Apple's /usr/bin/python3 here: $(/usr/bin/python3 --version 2>&1 | head -n 1) (developer tools at: $(xcode-select -p 2>&1)); a new Mac without them shows an install window instead"
snap() { ls -la "$HOME/.claude" "$HOME/Library/LaunchAgents" "$HOME/Applications" 2>/dev/null | grep -v ' \.$\| \.\.$' | awk '{print $NF}' | sort; cksum "$HOME/.claude/settings.json" "$HOME/.claude.json" 2>/dev/null; }

# 1. no Python at all besides Apple's
before="$(snap)"
out="$(env PATH=/usr/bin:/bin RELAY_PYTHON_DIRS="" bash "$HERE/install.sh" --source "$REPO/relay" --target "$T" --no-key --yes 2>&1)"; rc=$?
{ [ $rc = 1 ] && echo "$out" | grep -q "Nothing was changed" && echo "$out" | grep -q "python.org/downloads/macos"; } \
  && pass "no usable Python: stops with 'Nothing was changed' and the python.org link" || { fail "no usable Python: stops clearly (exit $rc)"; echo "$out" | tail -n 8; }
[ ! -e "$T" ] && [ "$before" = "$(snap)" ] && pass "no usable Python: nothing was created or changed" || fail "no usable Python: nothing was created or changed"
echo "$out" | grep -q "1. Looking for Python" && ! echo "$out" | grep -q "^== 2" && pass "the Python check is the first step" || fail "the Python check is the first step"

# 2. an old Python (3.9) is refused and named
mkdir -p "$WORK/old"
printf '#!/bin/sh\ncase "$*" in *"(3, 12)"*) exit 1 ;; *version_info*) echo 3.9 ;; *) exit 1 ;; esac\n' > "$WORK/old/python3"; chmod +x "$WORK/old/python3"
out="$(env PATH=/usr/bin:/bin RELAY_PYTHON_DIRS="$WORK/old" bash "$HERE/install.sh" --source "$REPO/relay" --target "$T" --no-key --yes 2>&1)"; rc=$?
{ [ $rc = 1 ] && echo "$out" | grep -q "is Python 3.9 (too old)"; } && pass "Python 3.9 is refused and named in the message" || { fail "Python 3.9 is refused and named (exit $rc)"; echo "$out" | tail -n 8; }
[ ! -e "$T" ] && pass "Python 3.9: nothing was created" || fail "Python 3.9: nothing was created"

# 3. only python.org's Python (no Homebrew on PATH or in the search)
FW="$(ls -d /Library/Frameworks/Python.framework/Versions/3.1[2-9]/bin 2>/dev/null | tail -n 1)"
if [ -z "$FW" ]; then fact "no python.org Python on this machine (the certificates step installs one): skipped"
else
  out="$(env PATH=/usr/bin:/bin:/usr/sbin:/sbin RELAY_PYTHON_DIRS="$FW" bash "$HERE/install.sh" --source "$REPO/relay" --target "$T" --no-key --no-start --no-link --yes 2>&1)"; rc=$?
  [ $rc = 0 ] && pass "python.org Python only, no Homebrew: install works" || { fail "python.org Python only: install works (exit $rc)"; echo "$out" | tail -n 12; }
  case "$(head -n 1 "$T/python.path" 2>/dev/null)" in /Library/Frameworks/*) pass "  ... and Relay uses python.org's Python ($(head -n 1 "$T/python.path"))" ;; *) fail "  ... Relay uses python.org's Python" ;; esac
  "$T/bin/relay-python" -c 'import relay, server, smart_route' >/dev/null 2>&1 && pass "  ... Relay's modules import with it" || fail "  ... Relay's modules import with it"
  bash "$T/uninstall.sh" --yes >/dev/null 2>&1
fi
finish
