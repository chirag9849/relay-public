#!/bin/bash
# A real user's set-up on a CI VM: a home folder and install folder with spaces and non-ASCII letters, zsh (the Mac's
# own shell) with a typical .zshrc / .zprofile / .zshenv that print things and change PATH, and the hooks run the way
# Claude Code runs them (through the shell). Then uninstall must leave the home folder as it was.
#   bash relay-pack/mac/test_mac_env.sh
set -u
[ "$(uname -s)" = "Darwin" ] || { echo "SKIP: needs macOS"; exit 0; }
. "$(dirname "$0")/testlib.sh"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/relay-env.XXXXXX")"
H="$WORK/Users/user nämé (Wörk)"; mkdir -p "$H"
T="$H/Library/Application Support/Rélay Tëst"
trap 'HOME="$H" bash "$HERE/uninstall.sh" --target "$T" --yes >/dev/null 2>&1; rm -rf "$WORK"' EXIT
cat > "$H/.zshenv" <<'Z'
export LANG=en_US.UTF-8
Z
cat > "$H/.zprofile" <<'Z'
eval "$(/opt/homebrew/bin/brew shellenv 2>/dev/null)"
echo "zprofile says hello"
Z
cat > "$H/.zshrc" <<'Z'
export PATH="$HOME/bin:$PATH"
alias python=python3
setopt AUTO_CD
echo "Welcome back"
autoload -Uz compinit && compinit -u
Z
mkdir -p "$H/.claude"; printf '{\n  "theme": "dark"\n}\n' > "$H/.claude/settings.json"
canon() { python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1])), sort_keys=True))' "$1" 2>/dev/null; }
before="$(cd "$H" && find . -print | LC_ALL=C sort; canon "$H/.claude/settings.json")"

out="$(HOME="$H" bash "$HERE/install.sh" --source "$REPO/relay" --target "$T" --no-key --no-start --no-link --yes 2>&1)"; rc=$?
[ $rc = 0 ] && pass "install into '$T' (spaces, accents, brackets) exits 0" || { fail "install with spaces and accents exits 0 ($rc)"; echo "$out" | tail -n 15; }
HOME="$H" bash "$T/check.sh" --target "$T" --skip-agent > "$WORK/check.log" 2>&1
grep -q "PASS  Files" "$WORK/check.log" && grep -q "PASS  Claude Code hooks" "$WORK/check.log" && pass "check.sh finds the files and hooks under that path" || { fail "check.sh under that path"; cat "$WORK/check.log"; }

# the hook commands exactly as written into settings.json, run through sh and zsh as Claude Code does
"$T/bin/relay-python" -c '
import json, sys
s = json.load(open(sys.argv[1], encoding="utf-8"))
for ev, groups in s.get("hooks", {}).items():
    for g in groups:
        for h in g.get("hooks", []):
            if "Rélay Tëst" in h.get("command", ""):
                print(ev + "\t" + h["command"])' "$H/.claude/settings.json" > "$WORK/hooks.txt"
n="$(wc -l < "$WORK/hooks.txt" | tr -d ' ')"; [ "$n" -ge 2 ] && pass "settings.json holds $n Relay hook commands" || fail "settings.json holds Relay's hook commands ($n)"
while IFS="$(printf '\t')" read -r ev cmd; do
  for sh in /bin/sh /bin/zsh; do
    r="$(echo '{"session_id":"env","prompt":"hello there","hook_event_name":"'"$ev"'","cwd":"/tmp","transcript_path":"/nonexistent"}' \
        | limited 20 env HOME="$H" RELAY_DATA_DIR="$WORK/hd" RELAY_NO_SMART=1 "$sh" -c "$cmd" 2>"$WORK/hook.err"; echo "rc=$?")"
    case "$r" in *rc=0) pass "$ev hook runs through $sh with the accented path" ;; *) fail "$ev hook through $sh: ${r##*rc=} $(head -c 300 "$WORK/hook.err")" ;; esac
    case "$r" in *"Welcome back"*|*"zprofile says"*) fail "  ... a .zshrc message leaked into the hook's output" ;; esac
  done
done < "$WORK/hooks.txt"
r="$(HOME="$H" ZDOTDIR="$H" limited 30 /bin/zsh -lic "'$T/bin/relay' --help" 2>&1)"; rc=$?
[ $rc = 0 ] && pass "the relay command runs from an interactive login zsh with that .zshrc" || fail "relay from zsh -lic ($rc): $(echo "$r" | tail -n 3)"
HOME="$H" "$T/bin/relay-python" -c 'import json,sys; json.load(open(sys.argv[1], encoding="utf-8"))' "$H/.claude.json" && pass "~/.claude.json is valid JSON with the accented path" || fail "~/.claude.json is valid JSON"

# a second install (an update) changes nothing twice
HOME="$H" bash "$HERE/install.sh" --source "$REPO/relay" --target "$T" --no-key --no-start --no-link --yes >/dev/null 2>&1 && pass "second install exits 0" || fail "second install exits 0"
c="$(grep -o 'route_hook.py' "$H/.claude/settings.json" | wc -l | tr -d ' ')"; [ "$c" = 1 ] && pass "hook listed once" || fail "hook listed once ($c)"

out="$(HOME="$H" bash "$T/uninstall.sh" --yes 2>&1)"; rc=$?
[ $rc = 0 ] && pass "uninstall exits 0" || fail "uninstall exits 0 ($rc)"
after="$(cd "$H" && find . -print | LC_ALL=C sort | grep -v -E '^\./\.zcompdump|^\./Library$|^\./Library/Application Support$|^\./Library/LaunchAgents$|^\./Applications$'; canon "$H/.claude/settings.json")"
if [ "$before" = "$after" ]; then pass "uninstall leaves the home folder exactly as it was (settings.json the same)"
else fail "uninstall leaves the home folder as it was"; diff <(echo "$before") <(echo "$after") | head -n 20; fi
echo "$out" | sed 's/^/      /' | head -n 25
finish
