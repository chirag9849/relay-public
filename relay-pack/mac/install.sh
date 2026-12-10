#!/bin/bash
# Relay installer for macOS (bash 3.2 compatible). No sudo, no admin, nothing is sent to anyone.
#   bash install.sh [--source DIR] [--target DIR] [--no-key] [--key-from-env] [--skip-key-test] [--no-start] [--no-link] [--pin XXXX-XXXX] [--yes]
# --source DIR       folder holding Relay's files (default: ../../relay in the repo, or ./Relay inside a built pack)
# --target DIR       install folder (default "$HOME/Library/Application Support/Relay")
# --no-key           do not ask for or store an API key
# --key-from-env     read RELAY_ANTHROPIC_API_KEY from the environment instead of asking
# --skip-key-test    store the key without testing it online
# --no-start         do not load the background server (the LaunchAgent file is still written)
# --no-link          do not link the relay command into /usr/local/bin (if writable) or ~/.local/bin
# --pin XXXX-XXXX    the invite PIN (8 characters; one given before 4 Dec 2026 has 6 digits) (only a copy from an invite asks for one; the public edition never does)
# --yes              no questions (assume yes)
# --any-os           allow a test run on a system that is not macOS (most macOS steps are then skipped)
# Safe to run again: an update keeps your data/ folder and config.json.
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
SOURCE=""
TARGET="$HOME/Library/Application Support/Relay"
PIN=""; NO_KEY=0; KEY_ENV=0; SKIP_TEST=0; NO_START=0; NO_LINK=0; ANY_OS=0; YES=0

while [ $# -gt 0 ]; do
  case "$1" in
    --source) [ -n "${2:-}" ] || { echo "$1 needs a value" >&2; exit 2; }; SOURCE="$2"; shift 2 ;;
    --target) [ -n "${2:-}" ] || { echo "$1 needs a value" >&2; exit 2; }; TARGET="$2"; shift 2 ;;
    --no-key) NO_KEY=1; shift ;;
    --key-from-env) KEY_ENV=1; shift ;;
    --skip-key-test) SKIP_TEST=1; shift ;;
    --no-start) NO_START=1; shift ;;
    --no-link) NO_LINK=1; shift ;;
    --pin) [ -n "${2:-}" ] || { echo "$1 needs a value" >&2; exit 2; }; PIN="$2"; shift 2 ;;
    --any-os) ANY_OS=1; shift ;;
    --yes|-y) YES=1; shift ;;
    -h|--help) sed -n 2,14p "$0"; exit 0 ;;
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

DONE_LIST=""; SKIP_LIST=""
did()  { DONE_LIST="${DONE_LIST}  [done]    $1
"; }
skip() { SKIP_LIST="${SKIP_LIST}  [skipped] $1
"; }
say()  { printf '%s\n' "$*"; }
step() { printf '\n== %s\n' "$*"; }
die()  { printf '\nSTOPPED: %s\n' "$1" >&2; [ -n "${2:-}" ] && printf '%s\n' "$2" >&2; exit 1; }
IS_MAC=0; [ "$(uname -s)" = "Darwin" ] && IS_MAC=1
if [ "$IS_MAC" = 0 ]; then
  [ "$ANY_OS" = 1 ] || die "This installer is for macOS." "On Windows use Install-Relay.cmd. For a test run elsewhere, add --any-os."
  say "Not macOS: test run. The Keychain, certificates, background server and Relay app steps are skipped."
fi
ask_yes() { # ask_yes "question" : default yes; no terminal = yes
  [ "$YES" = 1 ] && return 0
  [ -t 0 ] || return 0
  printf '%s [Y/n] ' "$1"; read -r a; case "$a" in n|N|no|NO) return 1 ;; *) return 0 ;; esac
}

# ---- source folder
if [ -z "$SOURCE" ]; then
  # a built pack (Relay/ beside this script) wins over the repo layout, so a pack unzipped inside a checkout installs itself
  if [ -f "$HERE/Relay/relay.py" ]; then SOURCE="$HERE/Relay"
  elif [ -f "$HERE/../../relay/relay.py" ]; then SOURCE="$HERE/../../relay"
  else die "Cannot find Relay's files." "Run this from the Relay folder you downloaded, or pass --source DIR."; fi
fi
[ -f "$SOURCE/relay.py" ] || die "$SOURCE does not hold relay.py." "Pass --source with the folder that holds Relay's files."
SOURCE="$(cd "$SOURCE" && pwd)"
case "$TARGET" in ""|"/"|"$HOME"|"$HOME/") die "Refusing to install into '$TARGET'." ;; esac
case "$TARGET" in *\<*|*\>*|*\&*|*\"*|*\;*|*\$*|*\`*|*\\*) die "The install folder name has a character (< > & \" ; \$ \` \\) that Relay cannot use." ;; esac

# helper files: a built pack has them beside this script, the repo has relay_setup.py in relay-pack/src
SETUP="$HERE/relay_setup.py"; [ -f "$SETUP" ] || SETUP="$HERE/../src/relay_setup.py"
COPIER="$HERE/copy_relay.py"
APPSRC="$HERE/RelayApp.applescript"
EXTRAS="$HERE/Extras"; [ -d "$EXTRAS" ] || EXTRAS="$HERE/../Extras"
[ -f "$SETUP" ] || die "relay_setup.py is missing next to the installer." "Download the Relay pack again."
[ -f "$COPIER" ] || die "copy_relay.py is missing next to the installer." "Download the Relay pack again."

# ---- 1. Python 3.12+
step "1. Looking for Python 3.12 or newer"
py_ok() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1; }
PY=""
CANDS=""
for n in python3.14 python3.13 python3.12 python3; do
  p="$(command -v "$n" 2>/dev/null || true)"; [ -n "$p" ] && CANDS="${CANDS}${p}
"
done
# Where to look besides PATH: Homebrew (Apple silicon, Intel) and python.org. RELAY_PYTHON_DIRS (colon-separated,
# may be empty) replaces this list; the Mac tests use it to act out a Mac with no Homebrew or no Python at all.
if [ "${RELAY_PYTHON_DIRS+set}" = set ]; then PYDIRS="$RELAY_PYTHON_DIRS"
else
  PYDIRS="/opt/homebrew/bin:/usr/local/bin"
  for d in /Library/Frameworks/Python.framework/Versions/3.*/bin; do [ -d "$d" ] && PYDIRS="$PYDIRS:$d"; done
fi
OLDIFS="$IFS"; IFS=':'
for d in $PYDIRS; do
  [ -n "$d" ] || continue
  for n in python3.14 python3.13 python3.12 python3; do [ -x "$d/$n" ] && CANDS="${CANDS}$d/$n
"; done
done
IFS='
'
TOO_OLD=""
for p in $CANDS; do
  case "$p" in /usr/bin/python3) continue ;; esac   # Apple's stub: running it can pop up an Xcode tools install
  if py_ok "$p"; then PY="$p"; break; fi
  v="$("$p" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null)"
  [ -n "$v" ] && TOO_OLD="${TOO_OLD}  - $p is Python $v (too old)
"
done
IFS="$OLDIFS"
if [ -z "$PY" ]; then
  die "Python 3.12 or newer was not found. Nothing was changed." \
"${TOO_OLD}Install it one of these ways, then run this installer again:
  - download the official installer from https://www.python.org/downloads/macos/ (signed, no Terminal needed)
  - or, with Homebrew: brew install python@3.13
(Apple's own /usr/bin/python3 is too old and is not used; it is never run, so no Xcode window opens.)"
fi
PYVER="$("$PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')"
say "Using $PY (Python $PYVER)"
did "Python $PYVER found ($PY)"

# ---- 2. API key (read now, stored after the folder exists)
step "2. API key"
KEY=""
if [ "$NO_KEY" = 1 ]; then
  skip "API key (--no-key). Add it later: security add-generic-password -U -s Relay -a RELAY_ANTHROPIC_API_KEY -w"
elif [ "$KEY_ENV" = 1 ]; then
  KEY="${RELAY_ANTHROPIC_API_KEY:-}"
  [ -n "$KEY" ] || die "--key-from-env was given but RELAY_ANTHROPIC_API_KEY is empty."
elif [ -t 0 ]; then
  say "Relay uses your own Anthropic API key (https://console.anthropic.com/settings/keys)."
  say "Typing is hidden. It is stored in your login Keychain, never in a file."
  printf 'API key (Enter to skip): '; read -r -s KEY; printf '\n'
  [ -n "$KEY" ] || skip "API key (you pressed Enter)"
else
  skip "API key (no terminal to ask in; use --key-from-env or --no-key)"
fi
case "$KEY" in *[[:space:]]*|*\"*|*\'*|*\\*) die "The key has a space, quote or backslash in it; it was probably pasted wrongly. Nothing was changed." ;; esac

# ---- 2b. Invite copies only: activate this Mac with the PIN before anything changes (as on Windows).
# The public edition has no activation_policy.json, so it never asks.
if [ -f "$SOURCE/activation_policy.json" ]; then
  step "2b. Activating Relay on this Mac with your PIN"
  act_state() { "$PY" -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import activation; print(activation.status(sys.argv[1], sys.argv[2]))' "$SOURCE" "$TARGET/data" 2>/dev/null; }
  mkdir -p "$TARGET/data" || die "Cannot create $TARGET/data."
  STATE="$(act_state)"
  if [ "$STATE" = "ok" ]; then
    did "already activated on this Mac (no PIN needed)"
  else
    if [ -n "$PIN" ]; then printf '%s\n' "$PIN" | "$PY" -I "$SOURCE/activation.py" --data "$TARGET/data"
    elif [ "$YES" = 0 ] && [ -t 0 ]; then "$PY" -I "$SOURCE/activation.py" --data "$TARGET/data"
    else say "No PIN was given (--pin XXXX-XXXX) and there is no one to type it."; fi
    if [ "$(act_state)" = "ok" ]; then did "activated on this Mac with your PIN"
    else die "Relay was not activated, so I stopped. Nothing else was installed or changed." \
"Check the PIN (8 characters like ABCD-2345, or 6 digits for an older PIN, from the person who invited you)
and run the installer again:
  bash install.sh --pin XXXX-XXXX"; fi
  fi
fi

# ---- 3. Install folder
step "3. Copying Relay to $TARGET"
ask_yes "Install Relay into '$TARGET'?" || die "Cancelled. Nothing was changed."
FRESH=0; [ -f "$TARGET/config.json" ] || FRESH=1
mkdir -p "$TARGET/data/logs" "$TARGET/bin" || die "Cannot create $TARGET."
OUT="$("$PY" -I "$COPIER" "$SOURCE" "$TARGET")" || die "Copying Relay's files failed." "$OUT"
say "$OUT"
cp "$SETUP" "$TARGET/relay_setup.py"
for f in install.sh uninstall.sh check.sh copy_relay.py README-mac.md; do
  if [ -f "$HERE/$f" ] && [ "$HERE/$f" != "$TARGET/$f" ]; then cp "$HERE/$f" "$TARGET/$f"; fi
done
chmod +x "$TARGET/install.sh" "$TARGET/uninstall.sh" "$TARGET/check.sh" 2>/dev/null
printf '%s\n' "$PY" > "$TARGET/python.path"
# files copied from a downloaded folder must not carry the browser's quarantine mark
command -v xattr >/dev/null 2>&1 && xattr -dr com.apple.quarantine "$TARGET" 2>/dev/null
did "Relay's files copied to $TARGET ($OUT; your data/ and config.json are kept)"

# config: a new install gets the testing period; an update only gains new settings
if [ "$FRESH" = 1 ]; then
  "$PY" -I "$SETUP" config-init --config "$TARGET/config.json" --days 7 --shared off || die "Could not prepare config.json."
else
  "$PY" -I "$SETUP" config-upgrade --config "$TARGET/config.json" --defaults "$SOURCE/config.json" || die "Your config.json could not be updated."
fi
# the Mac edition sends nothing: shared learning and the daily saving totals are off
"$PY" -I - "$TARGET/config.json" <<'PYEOF' || die "Could not turn sharing off in config.json."
import json, sys
p = sys.argv[1]
c = json.load(open(p, encoding="utf-8"))
sh = c.get("shared")
if not isinstance(sh, dict):
    sh = c["shared"] = {}
sh["enabled"] = False
sh["savings"] = False
json.dump(c, open(p, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
PYEOF
did "shared learning and saving totals are OFF (nothing is sent anywhere)"

# wrapper scripts (the paths are written quoted, so spaces are fine)
cat > "$TARGET/bin/relay-python" <<WRAP
#!/bin/bash
# Runs Relay's Python from Relay's folder.
cd "$TARGET" || exit 1
exec "$PY" "\$@"
WRAP
cat > "$TARGET/bin/relay" <<WRAP
#!/bin/bash
cd "$TARGET" || exit 1
exec "$PY" "$TARGET/relay.py" "\$@"
WRAP
# The Relay app's Update item opens this file in Terminal with 'open', which needs no "control Terminal" permission
# (telling Terminal what to run through Apple Events would ask for one). Made here, so it carries no quarantine mark.
cat > "$TARGET/bin/Update Relay.command" <<WRAP
#!/bin/bash
"$TARGET/bin/relay" update
status=\$?
echo
read -r -p "Press Return to close this window. " _
exit \$status
WRAP
# The Relay app's "Change API key" opens this one the same way: the key is typed in Terminal, never in a dialog.
cat > "$TARGET/bin/Change Key.command" <<WRAP
#!/bin/bash
"$TARGET/bin/relay" key
status=\$?
echo
read -r -p "Press Return to close this window. " _
exit \$status
WRAP
chmod +x "$TARGET/bin/relay-python" "$TARGET/bin/relay" "$TARGET/bin/Update Relay.command" "$TARGET/bin/Change Key.command"
did "the 'relay' command: $TARGET/bin/relay"

# ---- 4. TLS roots
step "4. Certificates for HTTPS"
if [ "$IS_MAC" = 1 ] && command -v security >/dev/null 2>&1; then
  if security find-certificate -a -p /System/Library/Keychains/SystemRootCertificates.keychain > "$TARGET/macos_ca.pem.tmp" 2>/dev/null && [ -s "$TARGET/macos_ca.pem.tmp" ]; then
    mv "$TARGET/macos_ca.pem.tmp" "$TARGET/macos_ca.pem"
    did "Apple's root certificates exported to macos_ca.pem (so python.org Python can check HTTPS)"
  else
    rm -f "$TARGET/macos_ca.pem.tmp"; skip "certificate export failed; if HTTPS errors appear, run Python's 'Install Certificates.command'"
  fi
else
  skip "certificate export (not macOS)"
fi

# ---- 5. Key: test, then Keychain
step "5. Storing the key"
KEY_RESULT="none"
if [ -n "$KEY" ]; then
  if [ "$SKIP_TEST" = 0 ]; then
    IFS= read -r -d '' KEYTEST_PY <<'PYEOF' || true
import os, urllib.request, urllib.error
req = urllib.request.Request("https://api.anthropic.com/v1/models?limit=1",
    headers={"x-api-key": os.environ["RELAY_TEST_KEY"], "anthropic-version": "2023-06-01"})
try:
    print(urllib.request.urlopen(req, timeout=10).status)
except urllib.error.HTTPError as e:
    print(e.code)
except Exception:
    print("net")
PYEOF
    CODE="$(
      if [ -s "$TARGET/macos_ca.pem" ]; then export SSL_CERT_FILE="$TARGET/macos_ca.pem"; fi
      RELAY_TEST_KEY="$KEY" "$PY" -I -c "$KEYTEST_PY" 2>/dev/null
    )"
    case "$CODE" in
      200) say "The key works."; KEY_RESULT="ok" ;;
      401|403) die "Anthropic says this key is not valid (HTTP $CODE). Nothing was stored." "Check it at https://console.anthropic.com/settings/keys and run the installer again." ;;
      *) say "Could not test the key (no answer from api.anthropic.com); storing it untested."; KEY_RESULT="untested" ;;
    esac
  else
    KEY_RESULT="untested"
  fi
  if [ "$IS_MAC" = 1 ] && command -v security >/dev/null 2>&1; then
    # 'security -i' reads its command from stdin, so the key never shows in the process list.
    # A locked keychain makes macOS ask for its password; wait for that at most KC_WAIT seconds, then stop clearly
    # (perl's alarm: macOS has no 'timeout'). Exit 142 = the time ran out.
    KC_WAIT="${RELAY_KEYCHAIN_WAIT:-90}"
    kc() { perl -e 'alarm shift @ARGV; exec @ARGV or exit 127' "$KC_WAIT" "$@"; }
    say "Storing the key in your login Keychain (if macOS asks for your Mac password to unlock it, type it)."
    printf 'add-generic-password -U -s Relay -a RELAY_ANTHROPIC_API_KEY -w "%s"\n' "$KEY" | kc security -i >/dev/null 2>&1; rc=$?
    [ "$rc" = 142 ] && die "The Keychain did not answer within $KC_WAIT seconds (it is locked, or macOS is waiting for you to allow it). Nothing was stored." \
      "Unlock it (Keychain Access, or: security unlock-keychain), then run the installer again."
    BACK="$(kc security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY -w 2>/dev/null)"
    if [ "$BACK" != "$KEY" ]; then
      # fallback: -w on the command line is visible to 'ps' (same machine) for a moment
      kc security add-generic-password -U -s Relay -a RELAY_ANTHROPIC_API_KEY -w "$KEY" >/dev/null 2>&1
      BACK="$(kc security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY -w 2>/dev/null)"
    fi
    if [ "$BACK" = "$KEY" ]; then did "API key stored in your login Keychain (item 'Relay', $KEY_RESULT)"
    else die "The Keychain would not store the key." "Add it by hand: security add-generic-password -U -s Relay -a RELAY_ANTHROPIC_API_KEY -w"; fi
    BACK=""
  else
    skip "API key not stored: no Keychain here (not macOS)"
  fi
  KEY=""
fi

# ---- 6. Claude Code settings
step "6. Claude Code hooks, tools and rules"
CLAUDE_DIR="$HOME/.claude"
# What was there before Relay, noted once (the first install), so uninstall.sh can leave things exactly as they were:
# files Relay created, and the two settings Relay sets only when you had none (autoCompactWindow, helper model).
"$PY" -I - "$TARGET/mac_install_record.json" "$HOME" <<'PYEOF' || die "Could not note what was there before Relay."
import json, os, sys
rec, home = sys.argv[1], sys.argv[2]
if not os.path.exists(rec):
    s = os.path.join(home, ".claude", "settings.json")
    data = {}
    try:
        data = json.load(open(s, encoding="utf-8"))
    except Exception:
        pass
    env = data.get("env") if isinstance(data, dict) and isinstance(data.get("env"), dict) else {}
    out = {"claude_dir": os.path.isdir(os.path.join(home, ".claude")), "settings": os.path.exists(s),
           "claude_json": os.path.exists(os.path.join(home, ".claude.json")),
           "claude_md": os.path.exists(os.path.join(home, ".claude", "CLAUDE.md")),
           "agents_dir": os.path.isdir(os.path.join(home, ".claude", "agents")),
           "skills_dir": os.path.isdir(os.path.join(home, ".claude", "skills")),
           "auto_compact_set": isinstance(data, dict) and "autoCompactWindow" in data,
           "subagent_set": "CLAUDE_CODE_SUBAGENT_MODEL" in env}
    if os.path.exists(os.path.join(os.path.dirname(rec), "relay.py")):
        # an update over a version that kept no record: Claude Code's files were there "before" only because of
        # Relay, but nobody knows for sure, so they stay; Relay's own default values are taken as Relay's
        out["updated_unrecorded"] = True
        out["auto_compact_set"] = out["auto_compact_set"] and data.get("autoCompactWindow") != 300000
        out["subagent_set"] = out["subagent_set"] and env.get("CLAUDE_CODE_SUBAGENT_MODEL") != "sonnet"
    json.dump(out, open(rec, "w", encoding="utf-8"), indent=2)
PYEOF
# Both files are read first, so a broken ~/.claude.json stops the install before settings.json is changed.
"$PY" -I - "$SETUP" "$CLAUDE_DIR/settings.json" "$HOME/.claude.json" <<'PYEOF' || die "Claude Code's settings could not be read; nothing in them was changed."
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
import relay_setup
try:
    relay_setup.load_settings(sys.argv[2])
    if os.path.exists(sys.argv[3]):
        relay_setup._load_state(sys.argv[3])
except relay_setup.SetupError as e:
    print(e, file=sys.stderr); sys.exit(1)
PYEOF
mkdir -p "$CLAUDE_DIR"
"$PY" -I "$SETUP" settings-add --settings "$CLAUDE_DIR/settings.json" --python "$PY" --relay "$TARGET" --backup || die "Could not add Relay's hooks to Claude Code's settings.json (it was left as it was)."
did "Claude Code hooks and the Code tab add-on added to ~/.claude/settings.json"
"$PY" -I "$SETUP" mcp-add --file "$HOME/.claude.json" --python "$PY" --relay "$TARGET" || die "Could not add the Relay tools to ~/.claude.json (left as it was)."
# Terminal (4 Dec 2026): Relay's status line for the `claude` command, only where there is none (yours is kept).
[ "${RELAY_NO_STATUSLINE:-}" = 1 ] || "$PY" -I "$SETUP" statusline-add --settings "$CLAUDE_DIR/settings.json" --python "$PY" --relay "$TARGET" || true
did "Relay tools (MCP server 'relay') added to ~/.claude.json"
# each helper agent or skill Relay puts in ~/.claude is noted with a fingerprint; uninstall.sh removes it only if unchanged
fingerprint() { (cd "$1" 2>/dev/null && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 shasum 2>/dev/null) | shasum | cut -c1-40; }
note_extra() {
  if [ -d "$1" ]; then f="$(fingerprint "$1")"; else f="$(shasum "$1" | cut -c1-40)"; fi
  printf '%s\t%s\n' "$f" "$1" >> "$TARGET/mac_extras.txt"
}
if [ -f "$EXTRAS/claude-md-section.md" ]; then
  "$PY" -I "$SETUP" claude-md-add --file "$CLAUDE_DIR/CLAUDE.md" --section "$EXTRAS/claude-md-section.md" && did "Relay's working rules added to ~/.claude/CLAUDE.md"
else
  skip "CLAUDE.md rules (optional extra, only in a built pack; Relay works without it)"
fi
if [ -d "$EXTRAS/agents" ]; then
  mkdir -p "$CLAUDE_DIR/agents"
  for a in Explore.md quick-edit.md builder.md architect.md; do
    if [ -f "$CLAUDE_DIR/agents/$a" ]; then say "$a: you already have one, kept yours"
    elif [ -f "$EXTRAS/agents/$a" ]; then cp "$EXTRAS/agents/$a" "$CLAUDE_DIR/agents/$a"; say "$a: installed"; note_extra "$CLAUDE_DIR/agents/$a"; fi
  done
  did "helper agents in place"
else skip "helper agents (optional extra, only in a built pack)"; fi
if [ -d "$EXTRAS/skills" ]; then
  for s in "$EXTRAS"/skills/*; do
    [ -d "$s" ] || continue
    n="$(basename "$s")"
    if [ -e "$CLAUDE_DIR/skills/$n" ]; then say "skill $n: you already have one, kept yours"
    else mkdir -p "$CLAUDE_DIR/skills" && cp -R "$s" "$CLAUDE_DIR/skills/$n" && say "skill $n: installed" && note_extra "$CLAUDE_DIR/skills/$n"; fi
  done
  did "skills in place"
else skip "skills (optional extra, only in a built pack)"; fi

# ---- 7. Background server (LaunchAgent)
step "7. Starting Relay's server at sign-in"
LABEL="com.relay.server"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
xml() { printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$(xml "$PY")</string>
    <string>$(xml "$TARGET/server.py")</string>
  </array>
  <key>WorkingDirectory</key><string>$(xml "$TARGET")</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$(xml "$TARGET/data/logs/server.out.log")</string>
  <key>StandardErrorPath</key><string>$(xml "$TARGET/data/logs/server.err.log")</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
</dict>
</plist>
PL
if command -v plutil >/dev/null 2>&1; then plutil -lint "$PLIST" >/dev/null || die "The LaunchAgent file is not valid: $PLIST"; fi
did "LaunchAgent file written: $PLIST"
if [ "$NO_START" = 1 ]; then
  skip "server not started (--no-start)"
elif [ "$IS_MAC" = 1 ] && command -v launchctl >/dev/null 2>&1; then
  UIDN="$(id -u)"
  launchctl bootout "gui/$UIDN/$LABEL" >/dev/null 2>&1
  if launchctl bootstrap "gui/$UIDN" "$PLIST" >/dev/null 2>&1; then did "server loaded (starts now and at every sign-in)"
  else
    launchctl unload "$PLIST" >/dev/null 2>&1
    if launchctl load -w "$PLIST" >/dev/null 2>&1; then did "server loaded with launchctl load (older macOS)"
    else skip "server could not be loaded; sign out and in again, or run: launchctl bootstrap gui/$UIDN \"$PLIST\""; fi
  fi
else
  skip "server not started (no launchctl: not macOS)"
fi

# ---- 8. relay command on PATH
step "8. The relay command"
LINKED=""
LINKDIR=""
if [ "$NO_LINK" = 1 ]; then :
elif [ -d /usr/local/bin ] && [ -w /usr/local/bin ]; then LINKDIR=/usr/local/bin
elif [ -d "$HOME/.local/bin" ] || mkdir -p "$HOME/.local/bin" 2>/dev/null; then LINKDIR="$HOME/.local/bin"; fi
# Replace an existing link only when it is Relay's own (it points into this install); never another program's "relay".
if [ -n "$LINKDIR" ] && [ -L "$LINKDIR/relay" ]; then case "$(readlink "$LINKDIR/relay")" in "$TARGET"/*) ;; *) skip "$LINKDIR/relay already links to something else; left as it was"; LINKDIR="" ;; esac; fi
if [ -n "$LINKDIR" ] && { [ ! -e "$LINKDIR/relay" ] || [ -L "$LINKDIR/relay" ]; }; then
  if ask_yes "Link 'relay' into $LINKDIR so you can type it in Terminal?"; then ln -sf "$TARGET/bin/relay" "$LINKDIR/relay" && LINKED="$LINKDIR/relay"; fi
fi
if [ -n "$LINKED" ]; then
  did "'relay' linked at $LINKED"
  case ":$PATH:" in *":$LINKDIR:"*) ;; *) say "Note: $LINKDIR is not on your PATH yet; add it to ~/.zshrc, or use $TARGET/bin/relay." ;; esac
else skip "no 'relay' link (use $TARGET/bin/relay)"; fi

# ---- 9. Relay app
step "9. The Relay app"
APP="$HOME/Applications/Relay.app"
if [ "$IS_MAC" = 1 ] && command -v osacompile >/dev/null 2>&1 && [ -f "$APPSRC" ]; then
  mkdir -p "$HOME/Applications"
  TMPAS="$(mktemp "${TMPDIR:-/tmp}/relayapp.XXXXXX")"
  esc="$(printf '%s' "$TARGET" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e 's/[&|]/\\&/g')"
  sed "s|@@TARGET@@|$esc|" "$APPSRC" > "$TMPAS"
  rm -rf "$APP"
  if osacompile -o "$APP" "$TMPAS" >/dev/null 2>&1; then
    xattr -dr com.apple.quarantine "$APP" 2>/dev/null
    did "Relay app built on this Mac: $APP (open it from Finder or Launchpad)"
  else skip "the Relay app could not be built (osacompile failed)"; fi
  rm -f "$TMPAS"
else
  skip "Relay app (needs macOS osacompile)"
fi

# ---- 10. Wait for the server
if [ "$NO_START" = 0 ] && [ "$IS_MAC" = 1 ]; then
  n=0; while [ $n -lt 20 ]; do curl -s -m 2 -o /dev/null http://127.0.0.1:8765/ && break; n=$((n+1)); sleep 1; done
  if [ $n -lt 20 ]; then did "the chat server answers at http://127.0.0.1:8765"; else skip "the server did not answer yet; see $TARGET/data/logs/server.err.log"; fi
fi

# ---- 11. An update (the updater passes --yes --no-key --no-link): does the browser run the new extension?
# ext_version.py waits for it to reload itself and, when it did not, shows a dialog with the steps (4 Dec 2026).
if [ "$YES" = 1 ] && [ "$NO_KEY" = 1 ] && [ "$NO_LINK" = 1 ] && [ "$IS_MAC" = 1 ] && [ -f "$TARGET/ext_version.py" ]; then
  "$PY" -I "$TARGET/ext_version.py" --after-update --target "$TARGET" || true
fi

printf '\n================ Result ================\n'
printf '%s' "$DONE_LIST"
[ -n "$SKIP_LIST" ] && printf '%s' "$SKIP_LIST"
printf '\nRelay is installed in: %s\n' "$TARGET"
say "Check it any time:  \"$TARGET/check.sh\""
say "Remove it:          \"$TARGET/uninstall.sh\""
say "Restart Claude Code so it picks up the new hooks."
exit 0
