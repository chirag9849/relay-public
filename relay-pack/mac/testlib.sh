#!/bin/bash
# Shared helpers for the Mac CI tests (sourced, never run). They run on GitHub's throwaway macOS machines only.
# PASS / FAIL lines are checks; FACT lines record what this macOS did (Gatekeeper, prompts) without judging it.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
LABEL="com.relay.server"
DUMMY="sk-ant-api03-test_dummy-KEY0123456789"
FAILS=0
pass() { echo "PASS  $1"; }
fail() { echo "FAIL  $1"; FAILS=$((FAILS+1)); }
fact() { echo "FACT  $1"; }
t() { # t "name" command...
  local name="$1"; shift
  if "$@" >/dev/null 2>&1; then pass "$name"; else fail "$name"; fi
}
# limited SECONDS command... : run with a hard time limit (macOS has no 'timeout'); exit 142 when the limit hit
limited() { local s="$1"; shift; perl -e 'alarm shift @ARGV; exec @ARGV or exit 127' "$s" "$@"; }
now_ms() { perl -MTime::HiRes=time -e 'printf "%d\n", time()*1000'; }
shot() { # shot NAME : a screenshot of the CI machine's screen into $SHOTS (uploaded as a workflow artifact)
  [ -n "${SHOTS:-}" ] || return 0
  mkdir -p "$SHOTS"; limited 15 screencapture -x "$SHOTS/$1.png" >/dev/null 2>&1 || true
}
server_pid() { launchctl print "gui/$(id -u)/$LABEL" 2>/dev/null | awk '$1 == "pid" {print $3; exit}'; }
answers() { curl -s -m 2 -o /dev/null http://127.0.0.1:8765/; }
wait_answers() { local n=0; while [ "$n" -lt "${1:-20}" ]; do answers && return 0; n=$((n+1)); sleep 1; done; return 1; }
wait_silent() { local n=0; while [ "$n" -lt "${1:-20}" ]; do answers || return 0; n=$((n+1)); sleep 1; done; return 1; }

# Back up Claude Code's files of the CI user and put them back at the end (also used to prove uninstall leaves none).
backup_claude() { # backup_claude DIR
  local bk="$1"; mkdir -p "$bk"; : > "$bk/list"; : > "$bk/absent"
  for f in .claude/settings.json .claude.json .claude/CLAUDE.md; do
    if [ -f "$HOME/$f" ]; then mkdir -p "$bk/$(dirname "$f")"; cp -p "$HOME/$f" "$bk/$f"; echo "$f" >> "$bk/list"; else echo "$f" >> "$bk/absent"; fi
  done
}
restore_claude() {
  local bk="$1"
  while read -r f; do [ -n "$f" ] && cp -p "$bk/$f" "$HOME/$f"; done < "$bk/list"
  while read -r f; do [ -n "$f" ] && rm -f "$HOME/$f"; done < "$bk/absent"
}
# A signed-in `claude` with a paid plan, first on PATH (the installer puts its folder in the LaunchAgent's PATH too).
# No real sign-in is ever used.
fake_claude() { # fake_claude DIR
  mkdir -p "$1"
  # signed in on a paid plan; `-p` answers the installer's one tiny test question
  printf '#!/bin/sh\n[ "$1" = -p ] && { echo %s; exit 0; }\necho %s\n' "'{\"is_error\":false,\"result\":\"OK\"}'" \
    "'{\"loggedIn\":true,\"apiProvider\":\"firstParty\",\"authMethod\":\"claude.ai\",\"subscriptionType\":\"pro\"}'" > "$1/claude"
  chmod +x "$1/claude"; PATH="$1:$PATH"
}
finish() { echo; if [ "$FAILS" = 0 ]; then echo "ALL PASSED"; else echo "$FAILS FAILED"; fi; [ "$FAILS" = 0 ]; }
