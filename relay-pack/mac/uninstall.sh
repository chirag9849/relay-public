#!/bin/bash
# Removes Relay from this Mac. Safe to run again. No sudo.
#   bash uninstall.sh [--target DIR] [--keep-data] [--keep-key] [--yes]
# --keep-data  keep the data/ folder and config.json inside the install folder
# --keep-key   keep the API key in the Keychain
set -u
SELF="$0"
TARGET=""; KEEP_DATA=0; KEEP_KEY=0; YES=0; COPY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --target) [ -n "${2:-}" ] || { echo "$1 needs a value" >&2; exit 2; }; TARGET="$2"; shift 2 ;;
    --keep-data) KEEP_DATA=1; shift ;;
    --keep-key) KEEP_KEY=1; shift ;;
    --yes|-y) YES=1; shift ;;
    --from-copy) COPY=1; shift ;;
    -h|--help) sed -n 2,6p "$0"; exit 0 ;;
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

# running from inside the folder that is about to go: carry on from a temporary copy
if [ "$COPY" = 0 ]; then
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
if [ "$YES" = 0 ] && [ -t 0 ]; then
  printf "Remove Relay from '%s'? [y/N] " "$TARGET"; read -r a
  case "$a" in y|Y|yes) ;; *) say "Cancelled."; exit 0 ;; esac
fi

PY=""
[ -f "$TARGET/python.path" ] && PY="$(head -n 1 "$TARGET/python.path")"
[ -n "$PY" ] && [ -x "$PY" ] || PY="$(command -v python3.13 || command -v python3.12 || command -v python3 || true)"
[ "$PY" = "/usr/bin/python3" ] && PY=""   # Apple's stub

LABEL="com.relay.server"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
if command -v launchctl >/dev/null 2>&1; then
  launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1
  [ -f "$PLIST" ] && launchctl unload "$PLIST" >/dev/null 2>&1
fi
if [ -f "$PLIST" ]; then rm -f "$PLIST"; say "removed the LaunchAgent"; else say "no LaunchAgent"; fi

SETUP="$TARGET/relay_setup.py"
if [ -n "$PY" ] && [ -f "$SETUP" ]; then
  "$PY" -I "$SETUP" statusline-remove --settings "$HOME/.claude/settings.json" --relay "$TARGET" || true
  "$PY" -I "$SETUP" settings-remove --settings "$HOME/.claude/settings.json" --relay "$TARGET"
  "$PY" -I "$SETUP" mcp-remove --file "$HOME/.claude.json" --relay "$TARGET"
  "$PY" -I "$SETUP" claude-md-remove --file "$HOME/.claude/CLAUDE.md"
else
  say "Could not edit Claude Code's files (no Python or no relay_setup.py): remove Relay's hooks from ~/.claude/settings.json and the 'relay' entry from ~/.claude.json by hand."
fi

# helper agents and skills Relay put in ~/.claude (mac_extras.txt): removed only if you did not change them
fingerprint() { (cd "$1" 2>/dev/null && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 shasum 2>/dev/null) | shasum | cut -c1-40; }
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
  security delete-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY >/dev/null 2>&1 && say "removed the Keychain item" || say "no Keychain item"
fi

if [ -d "$TARGET" ]; then
  if [ ! -f "$TARGET/relay.py" ]; then
    say "'$TARGET' does not look like Relay's folder; left it alone."
  elif [ "$KEEP_DATA" = 1 ]; then
    find "$TARGET" -mindepth 1 -maxdepth 1 ! -name data ! -name config.json -exec rm -rf {} +
    say "removed Relay's program files; kept data/ and config.json in $TARGET"
  else
    rm -rf "$TARGET"; say "removed $TARGET"
  fi
else
  say "no install folder"
fi
say "Relay is removed. A settings.json.bak-relay that matched your settings was removed; any other .bak-relay backup next to Claude Code's files was left in place."
exit 0
