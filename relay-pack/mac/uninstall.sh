#!/bin/bash
# Removes Relay from this Mac. Safe to run again. No sudo.
#   bash uninstall.sh [--target DIR] [--keep-data] [--keep-key] [--part NAME] [--yes]
# --keep-data  keep the data/ folder and config.json inside the install folder
# --keep-key   keep the API key in the Keychain
# --part NAME  remove one part only and keep Relay: code, extras or browser (add it back: install.sh --parts ...)
set -u
SELF="$0"
TARGET=""; KEEP_DATA=0; KEEP_KEY=0; YES=0; COPY=0; PART=""
while [ $# -gt 0 ]; do
  case "$1" in
    --target) [ -n "${2:-}" ] || { echo "$1 needs a value" >&2; exit 2; }; TARGET="$2"; shift 2 ;;
    --keep-data) KEEP_DATA=1; shift ;;
    --keep-key) KEEP_KEY=1; shift ;;
    --yes|-y) YES=1; shift ;;
    --from-copy) COPY=1; shift ;;
    --part) [ -n "${2:-}" ] || { echo "$1 needs a value" >&2; exit 2; }; PART="$2"; shift 2 ;;
    -h|--help) sed -n 2,7p "$0"; exit 0 ;;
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
HERE="$(cd "$(dirname "$SELF")" && pwd)"
if [ -z "$TARGET" ]; then
  if [ -f "$HERE/relay.py" ]; then TARGET="$HERE"; else TARGET="$HOME/Library/Application Support/Relay"; fi
fi
case "$TARGET" in ""|"/"|"$HOME"|"$HOME/") echo "Refusing to remove '$TARGET'." >&2; exit 1 ;; esac
case "$HOME/" in "$TARGET"/*) echo "Refusing to remove '$TARGET': it holds your home folder." >&2; exit 1 ;; esac

case "$PART" in ""|code|extras|browser) ;;
  desk) echo "The desktop app chip is Windows-only; there is nothing to remove on a Mac." >&2; exit 2 ;;
  *) echo "'$PART' is not a part. The parts are: code, extras, browser." >&2; exit 2 ;;
esac

# running from inside the folder that is about to go: carry on from a temporary copy (one part only: the folder stays)
if [ "$COPY" = 0 ] && [ -z "$PART" ]; then
  case "$HERE/" in "$TARGET"/*)
    TMP="$(mktemp "${TMPDIR:-/tmp}/relay-uninstall.XXXXXX")" && cp "$SELF" "$TMP" && chmod +x "$TMP"
    set -- --from-copy --target "$TARGET"
    [ "$KEEP_DATA" = 1 ] && set -- "$@" --keep-data
    [ "$KEEP_KEY" = 1 ] && set -- "$@" --keep-key
    [ "$YES" = 1 ] && set -- "$@" --yes
    exec bash "$TMP" "$@" ;;
  esac
fi
[ "$COPY" = 1 ] && trap 'rm -f "$SELF"' EXIT

say() { printf '%s\n' "$*"; }
PART_NAME=""
case "$PART" in code) PART_NAME="Relay inside Claude Code (its messages, tools and status line)" ;;
  extras) PART_NAME="the helpers for Claude Code (agents, skills, CLAUDE.md rules)" ;; browser) PART_NAME="the browser chip" ;; esac
if [ "$YES" = 0 ] && [ -t 0 ]; then
  if [ -n "$PART" ]; then printf "Remove %s? Relay itself stays. [y/N] " "$PART_NAME"; else printf "Remove Relay from '%s'? [y/N] " "$TARGET"; fi
  read -r a
  case "$a" in y|Y|yes) ;; *) say "Cancelled."; exit 0 ;; esac
fi

PY=""
[ -f "$TARGET/python.path" ] && PY="$(head -n 1 "$TARGET/python.path")"
[ -n "$PY" ] && [ -x "$PY" ] || PY="$(command -v python3.13 || command -v python3.12 || command -v python3 || true)"
[ "$PY" = "/usr/bin/python3" ] && PY=""   # Apple's stub
SETUP="$TARGET/relay_setup.py"
fingerprint() { (cd "$1" 2>/dev/null && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 shasum 2>/dev/null) | shasum | cut -c1-40; }
remove_code() {
  "$PY" -I "$SETUP" statusline-remove --settings "$HOME/.claude/settings.json" --relay "$TARGET" || true
  "$PY" -I "$SETUP" settings-remove --settings "$HOME/.claude/settings.json" --relay "$TARGET" || ok=0
  "$PY" -I "$SETUP" mcp-remove --file "$HOME/.claude.json" --relay "$TARGET" || ok=0
}
remove_extras() { # the CLAUDE.md block, then the agents and skills Relay put in ~/.claude (mac_extras.txt) if unchanged
  "$PY" -I "$SETUP" claude-md-remove --file "$HOME/.claude/CLAUDE.md" || ok=0
  [ -f "$TARGET/mac_extras.txt" ] || return 0
  : > "$TARGET/mac_extras.txt.left"
  while IFS="$(printf '\t')" read -r f p; do
    [ -n "$p" ] && [ -e "$p" ] || continue
    case "$p" in "$HOME/.claude/agents/"*|"$HOME/.claude/skills/"*) ;; *) continue ;; esac
    if [ -d "$p" ]; then now="$(fingerprint "$p")"; else now="$(shasum "$p" | cut -c1-40)"; fi
    if [ "$now" = "$f" ]; then rm -rf "$p"; say "removed ${p#$HOME/}"; else say "kept ${p#$HOME/} (you changed it)"; printf '%s\t%s\n' "$f" "$p" >> "$TARGET/mac_extras.txt.left"; fi
  done < "$TARGET/mac_extras.txt"
  mv "$TARGET/mac_extras.txt.left" "$TARGET/mac_extras.txt"
}
browser_steps() {
  say "Only you can remove the add-on from your browser:"
  say "  1. Open chrome://extensions (or brave://extensions)."
  say "  2. On the \"Relay model picker\" card, click Remove."
}

# ---- one part only (owner, 10 Dec 2026): that part goes, Relay and the other parts stay, the choice is saved
if [ -n "$PART" ]; then
  [ -f "$TARGET/relay.py" ] || { say "'$TARGET' does not hold Relay; nothing was changed."; exit 1; }
  if [ "$PART" != browser ] && { [ -z "$PY" ] || [ ! -f "$SETUP" ]; }; then
    say "Python or relay_setup.py was not found, so this part cannot be removed now. Nothing was changed."; exit 1
  fi
  ok=1
  say "Removing $PART_NAME:"
  case "$PART" in code) remove_code ;; extras) remove_extras ;; browser) browser_steps ;; esac
  if [ -n "$PY" ] && [ -f "$SETUP" ]; then
    left="$("$PY" -I "$SETUP" parts-get --relay "$TARGET" --platform mac)" && left="$(printf ',%s,' "$left" | sed -e "s/,$PART,/,/" -e 's/^,//' -e 's/,$//')"
    [ -n "$left" ] || left=none
    "$PY" -I "$SETUP" parts-set --relay "$TARGET" --platform mac --parts "$left" >/dev/null || ok=0
  fi
  if [ "$ok" = 1 ]; then say "Done: $PART_NAME is removed. To add it back, run the installer you downloaded again, with --parts."; exit 0; fi
  say "Not finished: see the lines above."; exit 1
fi

# what Relay added to what starts with the Mac (relay/startup_app.py), before its files go
if [ -f "$TARGET/startup_app.py" ] && [ -x "$TARGET/bin/relay" ]; then "$TARGET/bin/relay" startup off >/dev/null || say "Could not undo Relay's start-up setting."; fi

LABEL="com.relay.server"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
if command -v launchctl >/dev/null 2>&1; then
  launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1
  [ -f "$PLIST" ] && launchctl unload "$PLIST" >/dev/null 2>&1
fi
if [ -f "$PLIST" ]; then rm -f "$PLIST"; say "Relay no longer starts when you sign in"; else say "Relay was not set to start at sign-in"; fi
# ---- hidden claude (relay-pack/tests/test_mac_plan.py runs this block on its own)
# The server's hidden Claude Code ends with the server: wait for it before its files go. Only this install's is matched
# (by its plugin folder), never another claude.
REAL_TARGET="$(cd "$TARGET" 2>/dev/null && pwd -P)"
hidden_claude() { [ -n "$REAL_TARGET" ] && ps -axo pid=,command= 2>/dev/null | grep -F -- "--plugin-dir $REAL_TARGET/mod/relay-plan" | grep -v grep | awk '{print $1}'; }
n=0; while [ -n "$(hidden_claude)" ] && [ "$n" -lt 10 ]; do n=$((n+1)); sleep 1; done
for p in $(hidden_claude); do kill "$p" 2>/dev/null; done
# ---- end hidden claude

ok=1
if [ -n "$PY" ] && [ -f "$SETUP" ]; then
  remove_code
  "$PY" -I "$SETUP" claude-md-remove --file "$HOME/.claude/CLAUDE.md" || ok=0
elif [ -d "$TARGET" ] || grep -qsF -e route_hook.py -e "$TARGET/" "$HOME/.claude/settings.json" "$HOME/.claude.json"; then
  ok=0
  say "Could not edit Claude Code's files (no Python or no relay_setup.py): remove Relay's hooks from ~/.claude/settings.json and the 'relay' entry from ~/.claude.json by hand."
fi

# helper agents and skills Relay put in ~/.claude (mac_extras.txt): removed only if you did not change them
if [ -f "$TARGET/mac_extras.txt" ]; then
  while IFS="$(printf '\t')" read -r f p; do
    [ -n "$p" ] && [ -e "$p" ] || continue
    case "$p" in "$HOME/.claude/agents/"*|"$HOME/.claude/skills/"*) ;; *) continue ;; esac
    if [ -d "$p" ]; then now="$(fingerprint "$p")"; else now="$(shasum "$p" | cut -c1-40)"; fi
    if [ "$now" = "$f" ]; then rm -rf "$p"; say "removed ${p#$HOME/}"; else say "kept ${p#$HOME/} (you changed it)"; fi
  done < "$TARGET/mac_extras.txt"
fi
# what the first install noted (mac_install_record.json): put Claude Code's files back exactly as they were
REC="$TARGET/mac_install_record.json"
if [ -n "$PY" ] && [ -f "$REC" ]; then
  "$PY" -I - "$REC" "$HOME" <<'PYEOF'
import json, os, sys
rec, home = json.load(open(sys.argv[1], encoding="utf-8")), sys.argv[2]
claude = os.path.join(home, ".claude")
def load(p):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return None
def save(p, d):
    with open(p + ".relay-tmp", "w", encoding="utf-8", newline="\n") as f:
        json.dump(d, f, indent=2, ensure_ascii=False); f.write("\n")
    os.replace(p + ".relay-tmp", p)
# updated over a version that kept no record: what existed before is unknown, so only files and folders that are
# empty now (nothing of anyone's left in them) are removed
unknown = bool(rec.get("updated_unrecorded"))
def empty(d):
    return isinstance(d, dict) and all(isinstance(v, (dict, list)) and not v for v in d.values())
s = os.path.join(claude, "settings.json")
d = load(s)
if isinstance(d, dict):
    changed = False
    if not rec.get("auto_compact_set") and d.get("autoCompactWindow") == 300000:
        del d["autoCompactWindow"]; changed = True; print("removed autoCompactWindow (Relay had set it)")
    env = d.get("env")
    if isinstance(env, dict) and not rec.get("subagent_set") and env.get("CLAUDE_CODE_SUBAGENT_MODEL") == "sonnet":
        del env["CLAUDE_CODE_SUBAGENT_MODEL"]; changed = True; print("removed CLAUDE_CODE_SUBAGENT_MODEL (Relay had set it)")
    for k in ("env", "hooks"):
        if d.get(k) == {}:
            del d[k]; changed = True
    if changed:
        save(s, d)
    if (not rec.get("settings") or unknown) and empty(d):
        os.remove(s); print("removed ~/.claude/settings.json (Relay had made it; it is empty now)")
    elif os.path.exists(s + ".bak-relay") and load(s + ".bak-relay") == load(s):
        os.remove(s + ".bak-relay"); print("removed settings.json.bak-relay (your settings.json is the same as before Relay)")
cj = os.path.join(home, ".claude.json")
d = load(cj)
if isinstance(d, dict) and (not rec.get("claude_json") or unknown) and empty(d):
    os.remove(cj); print("removed ~/.claude.json (Relay had made it; it is empty now)")
md = os.path.join(claude, "CLAUDE.md")
if not rec.get("claude_md") and os.path.exists(md) and not open(md, encoding="utf-8").read().strip():
    os.remove(md); print("removed ~/.claude/CLAUDE.md (Relay had made it; it is empty now)")
for sub, key in (("agents", "agents_dir"), ("skills", "skills_dir"), ("", "claude_dir")):
    p = os.path.join(claude, sub) if sub else claude
    if (not rec.get(key) or unknown) and os.path.isdir(p):
        try:
            os.rmdir(p); print(f"removed {p.replace(home, '~')} (Relay had made it; it is empty now)")
        except OSError:
            pass
PYEOF
fi
if [ -e "$HOME/Applications/Relay.app" ]; then rm -rf "$HOME/Applications/Relay.app" && say "removed Relay.app"; else say "no Relay.app"; fi
for d in /usr/local/bin "$HOME/.local/bin"; do
  if [ -L "$d/relay" ]; then
    case "$(readlink "$d/relay")" in "$TARGET"/*) rm -f "$d/relay"; say "removed $d/relay" ;; esac
  fi
done
if [ "$KEEP_KEY" = 0 ] && command -v security >/dev/null 2>&1; then
  security delete-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY >/dev/null 2>&1 && say "removed the saved API key from your Keychain" || say "no saved API key in your Keychain"
  for v in GROQ_API_KEY GEMINI_API_KEY OPENROUTER_API_KEY; do   # the free-model keys (13 Dec 2026)
    security delete-generic-password -s Relay -a "$v" >/dev/null 2>&1 && say "removed the saved key $v from your Keychain"
  done
fi

if [ "$ok" = 0 ]; then   # Relay's entries are still in Claude Code's files: its folder stays, so this can run again
  say "NOT FINISHED. Relay's folder is kept: $TARGET"
  say "Fix what the lines above say, then run this again: bash \"$TARGET/uninstall.sh\""
  exit 1
fi
if [ -d "$TARGET" ]; then
  if [ ! -f "$TARGET/relay.py" ]; then
    say "'$TARGET' does not look like Relay's folder; left it alone."
  elif [ "$KEEP_DATA" = 1 ]; then
    find "$TARGET" -mindepth 1 -maxdepth 1 ! -name data ! -name config.json -exec rm -rf {} +
    say "removed Relay's program files; kept data/ and config.json in $TARGET"
  else
    rm -rf "$TARGET" && say "removed $TARGET" || { say "NOT FINISHED. Could not remove $TARGET. Delete that folder in Finder."; exit 1; }
  fi
else
  say "no install folder"
fi
say "Relay is removed. A backup file (.bak-relay) that was the same as your settings is deleted. Other backup files stay next to Claude Code's files."
say "One step for you: if you added the browser chip, remove it in the browser (chrome://extensions or brave://extensions,"
say "then Remove on the \"Relay model picker\" card)."
exit 0
