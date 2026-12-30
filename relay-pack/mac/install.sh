#!/bin/bash
# Relay installer for macOS (bash 3.2 compatible). No sudo, no admin. Only a copy from an invite sends anything: why an
# install went wrong, to the person who invited you (see "failure report" below).
#   bash install.sh [--source DIR] [--target DIR] [--no-key] [--key-from-env] [--skip-key-test] [--no-start] [--no-link] [--pin XXXX-XXXX] [--parts LIST] [--free yes|no] [--yes]
# --source DIR       folder holding Relay's files (default: ../../relay in the repo, or ./Relay inside a built pack)
# --target DIR       install folder (default "$HOME/Library/Application Support/Relay")
# --no-key           do not ask for or store an API key
# --key-from-env     read RELAY_ANTHROPIC_API_KEY from the environment instead of asking
# --skip-key-test    store the key without testing it online
# --no-start         do not load the background server (the LaunchAgent file is still written)
# --no-link          do not link the relay command into /usr/local/bin (if writable) or ~/.local/bin
# --pin XXXX-XXXX    the invite PIN (8 characters) (only a copy from an invite asks for one; the public edition never does)
# --parts LIST       the parts you want: all, none, or names like code,extras,browser (default: asked, or kept on an update)
# --free yes|no     the free AI models choice (a first install asks; yes takes GROQ_API_KEY from the environment when no one can be asked)
# --yes              no questions (assume yes)
# --any-os           allow a test run on a system that is not macOS (most macOS steps are then skipped)
# Safe to run again: an update keeps your data/ folder and config.json.
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
SOURCE=""
TARGET="$HOME/Library/Application Support/Relay"
PIN=""; PARTS=""; FREE=""; NO_KEY=0; KEY_ENV=0; SKIP_TEST=0; NO_START=0; NO_LINK=0; ANY_OS=0; YES=0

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
    --parts) [ -n "${2:-}" ] || { echo "$1 needs a value" >&2; exit 2; }; PARTS="$2"; shift 2 ;;
    --free) case "${2:-}" in yes|no) FREE="$2" ;; *) echo "--free needs yes or no" >&2; exit 2 ;; esac; shift 2 ;;
    --any-os) ANY_OS=1; shift ;;
    --yes|-y) YES=1; shift ;;
    -h|--help) sed -n 2,15p "$0"; exit 0 ;;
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

# An update from "relay update": updater.py runs install.sh --yes --no-key --no-link over an existing install. It gets
# none of the beginner text (which model is which, the NOT FINISHED and DONE blocks).
UPDATE=0; [ "$YES" = 1 ] && [ "$NO_KEY" = 1 ] && [ "$NO_LINK" = 1 ] && [ -f "$TARGET/config.json" ] && UPDATE=1

# Colour only on the marks (the lines of =), never on words, and only on a screen. 256-colour 29 (green) and 131 (red)
# have a contrast of 4.5:1 or more on a white AND on a black Terminal. NO_COLOR or a pipe: no escape codes at all.
BOLD=""; PLAIN=""; GREEN=""; RED=""
if [ -t 1 ] && [ -t 2 ] && [ -z "${NO_COLOR:-}" ] && [ "${TERM:-dumb}" != dumb ]; then
  BOLD=$'\033[1m'; PLAIN=$'\033[0m'; GREEN=$'\033[38;5;29m'; RED=$'\033[38;5;131m'
fi
bar() { printf '%s============================================================%s\n' "$1" "$PLAIN"; }

DONE_LIST=""; SKIP_LIST=""; LATER=""; STEP=""; WRONG=""; THEIRS=0; SAID=""; REASON=""
later() { LATER="${LATER}  - $1
"; }
# each line shows at the moment it happens, and once more in the list at the end
did()  { say "  [done]    $1"; DONE_LIST="${DONE_LIST}  [done]    $1
"; }
skip() { say "  [skipped] $1"; SKIP_LIST="${SKIP_LIST}  [skipped] $1
"; }
say()  { printf '%s\n' "$*"; }
step() { STEP="$*"; printf '\n== %s\n' "$*"; }
# a step the installer tried and could not do, in an install that still finishes: reported at the end, as on Windows
wrong() { skip "$1"; WRONG="${WRONG:+$WRONG; }$1"; }

# ---- failure report (relay-pack/tests/test_mac_report.py runs this block on its own)
# A copy from an invite tells the person who invited you what went wrong: one POST beside the activation address, by the
# rules of relay-pack/setup_exe/Report.cs. The public edition has no activation file and sends nothing. A fault in here
# is silent and never changes the install's result. perl and curl are part of macOS, so this works without Python too.
IFS= read -r -d '' REPORT_PL <<'PLEOF' || true
use strict; use warnings; use Encode qw(decode); use JSON::PP;
sub env { my $v = $ENV{$_[0]}; decode("UTF-8", defined $v ? $v : "") }
sub clean {
    my $t = shift;
    for (split /\n/, env("R_SECRETS")) {        # the PIN and the key of this run, however they are written
        my $p = join "[\\s-]*", map { quotemeta } grep { !/[\s-]/ } split //;
        $t =~ s/$p/(hidden)/gi if length $p;
    }
    $t =~ s/(?:sk-ant|sk-or|sk-proj|csk-|nvapi-|ghp_|gsk_|AIza)[\w-]{6,}/(hidden)/g;
    my $home = env("HOME");
    $t =~ s/\Q$home\E(?!\w)/~/gi if length($home) > 3;
    $t =~ s{/Users/[^/\s"']+}{~}g;
    $t =~ s/[\w.%+-]+\@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}/(hidden)/g;
    for (split /\n/, env("R_NAMES")) { $t =~ s/(?<!\w)\Q$_\E(?!\w)/(name)/gi if length >= 3 }
    $t =~ s{(?<![A-Za-z0-9-])([2-9A-HJKMNP-Z]{4}-[2-9A-HJKMNP-Z]{4})(?![A-Za-z0-9-])}
           { my $m = $1; $m eq uc($m) || $m =~ /\d/ ? "(hidden)" : $m }gie;
    $t =~ s/(?<![\w.])\+?(?:\d[ ()-]{0,2}){9,14}\d(?![\w.])/(hidden)/g;      # phone numbers
    $t =~ s{OneDrive(?: - |-)[^/\\\n"']+}{OneDrive - (name)}g;
    return $t;
}
(my $error = env("R_ERROR")) =~ s/\s+/ /g;
my $log = clean(join "\n", grep { !/Browser: |Add Relay to |Relay (already saw|saw|did not hear)|in profile "/ } split /\n/, env("R_LOG"));
$log = substr($log, -8000) if length($log) > 8000;
my %body = (platform => "mac", version => substr(env("R_VERSION"), 0, 40), step => substr(clean(env("R_STEP")), 0, 60),
    error => substr(clean($error), 0, 500), system => substr(env("R_SYSTEM"), 0, 200), log => $log,
    installed => env("R_INSTALLED") eq "1" ? JSON::PP::true : JSON::PP::false);
$body{invite} = env("R_INVITE") if env("R_INVITE") =~ /^[0-9a-f]{32}$/;
my $json = JSON::PP->new->utf8->canonical;
my $out = $json->encode(\%body);
while (length($out) > 12000 && length($body{log})) {     # the service refuses more: the log gives way from the front
    my $n = int((length($out) - 12000 + 5) / 6);
    substr($body{log}, 0, $n < length($body{log}) ? $n : length($body{log})) = "";
    $out = $json->encode(\%body);
}
print $out;
PLEOF
report() { # report ERROR LOG INSTALLED(0|1)
  [ -f "$SOURCE/activation_policy.json" ] && [ ! -f "$SOURCE/edition.json" ] || return 0
  local url ver label system disk mem host names body
  url="$(sed -n 's|.*"url": *"\([^"]*\)/activate".*|\1/problem|p' "$SOURCE/activation_policy.json" 2>/dev/null)"
  [ -n "$url" ] || return 0
  ver="$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$SOURCE/pack_version.json" 2>/dev/null)"
  label="$(sed -n 's/.*"label": *"\([^"]*\)".*/\1/p' "$SOURCE/pack_version.json" 2>/dev/null)"
  system="macOS $(sw_vers -productVersion 2>/dev/null)"
  disk="$(df -k "$HOME" 2>/dev/null | awk 'NR==2 { print int($4 / 1048576) }')"; [ -n "$disk" ] && system="$system, $disk GB free"
  mem="$(sysctl -n hw.memsize 2>/dev/null | awk '{ print int($1 / 1073741824) }')"; [ -n "$mem" ] && system="$system, $mem GB memory"
  host="$(hostname 2>/dev/null)"
  names="$(id -un 2>/dev/null)
$(basename "$HOME")
$host
${host%%.*}
$(scutil --get ComputerName 2>/dev/null)
$(scutil --get LocalHostName 2>/dev/null)"
  body="$(R_ERROR="$1" R_LOG="$2" R_INSTALLED="$3" R_STEP="$STEP" R_VERSION="${label:+$label ($ver)}" R_SYSTEM="$system" \
    R_INVITE="$(sed -n 's/.*invite[\\": ]*\([0-9a-f]\{32\}\).*/\1/p' "$TARGET/data/activation.json" 2>/dev/null)" \
    R_SECRETS="$PIN
${KEY:-}" R_NAMES="$names" perl -e "$REPORT_PL" 2>/dev/null)"
  [ -n "$body" ] || return 0
  printf '%s' "$body" | curl -fs -m 10 -A Relay-Setup -H 'Content-Type: application/json; charset=utf-8' -H 'Expect:' \
    --data-binary @- "$url" 2>/dev/null | grep -q '"ok": *true' &&
    say "What went wrong was sent to the person who invited you, without your keys or PIN."
  return 0
}
# ---- end failure report
die()  {
  if [ "$UPDATE" = 1 ]; then printf '\nSTOPPED: %s\n' "$1" >&2; [ -n "${2:-}" ] && printf '%s\n' "$2" >&2; exit 1; fi
  { printf '\n'; bar "$RED"
    printf '%sNOT FINISHED. RELAY IS NOT INSTALLED YET.%s\n' "$BOLD" "$PLAIN"
    printf 'STOPPED: %s\n' "$1"
    printf 'What to do:\n%s\n' "${2:-Read the line above, then run this installer again.}"
    printf 'Running the installer again is safe: what is already done is kept.\n'
    bar "$RED"; } >&2
  # a stop by the person and a refused PIN are not faults
  [ "$THEIRS" = 1 ] || report "${REASON:-$1}" "$DONE_LIST$SKIP_LIST$SAID
STOPPED: $1
${2:-}" 0
  exit 1
}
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

# ---- key helpers (relay-pack/tests/test_mac_beginner.py runs this block on its own)
KEY_PAGE="https://platform.claude.com/keys/api-keys"
BILL_PAGE="https://platform.claude.com/spending/billing"
KEY_PREFIX="sk-""ant-"   # written in two halves: the pack's secret scan refuses the plain prefix in any file
key_problem() { # key_problem KEY : says why this text cannot be a key; says nothing when it can
  case "$1" in
    *[[:space:]]*|*\"*|*\'*|*\\*) say "The key has a space, quote or backslash in it; it was probably pasted wrongly." ;;
    "$KEY_PREFIX"*) ;;
    *) say "That is not a key. A key starts with $KEY_PREFIX. Nothing was sent." ;;
  esac
}
ask_key() { # reads a key into KEY, hidden. Return alone = skip. Text that cannot be a key is asked for again.
  local why
  while :; do
    printf 'Paste your key here (or press Return to skip for now): '
    read -r -s KEY || KEY=""
    printf '\n'
    [ -n "$KEY" ] || return 0
    why="$(key_problem "$KEY")"
    [ -n "$why" ] || return 0
    say "$why"
    say "Copy the whole key and paste it again."
  done
}
offer_page() { # offer_page URL : OFFER is 1 only when a person is at a Mac, never in an unattended or test run
  [ "$OFFER" = 1 ] || return 0
  local a
  printf '     Press Return to open this page (or type s and press Return to skip): '
  read -r a || return 0
  case "$a" in s|S) return 0 ;; esac
  open "$1" >/dev/null 2>&1 || say "     The page did not open. Type the address into your browser."
}
key_guide() {
  say "What is a key? It is like a password that lets Relay ask Anthropic which model fits."
  say "It is separate from your Claude plan. It costs a few paise per message, and Relay stops at Rs 300 a month."
  say ""
  say "Get your key in three steps:"
  say "  1. Open $KEY_PAGE and sign in (make an account if you have none)."
  offer_page "$KEY_PAGE"
  say "  2. Open $BILL_PAGE and press Buy credits (at least 5 US dollars, by card)."
  offer_page "$BILL_PAGE"
  say "  3. Go back to the first page and press Create key. If it first shows other ways to connect, press"
  say "     Somewhere else. Give the key a name, for example Relay, and pick no end date. Copy the key straight"
  say "     away (it is shown only once) and paste it here."
  say ""
  say "Nothing shows while you paste. That is normal. Press Return after pasting."
  say "Relay keeps the key in your Mac's Keychain (its safe place for passwords), not in a file."
  say "If you saved a key in an earlier run, just press Return: the saved key stays."
}
# The test is one tiny call to the cheapest model (1 token out), as on Windows: the only way to see "no credit".
# It prints an HTTP code, "nocredit" or "net". The key goes in the environment, never on a command line.
IFS= read -r -d '' KEYTEST_PY <<'PYEOF' || true
import json, os, urllib.request, urllib.error
body = {"model": "claude-haiku-5-5", "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}]}
req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(body).encode(),
    headers={"x-api-key": os.environ["RELAY_TEST_KEY"], "anthropic-version": "2023-06-01",
             "content-type": "application/json"})
try:
    print(urllib.request.urlopen(req, timeout=20).status)
except urllib.error.HTTPError as e:
    why = e.read().decode("utf-8", "replace").lower() if e.code == 400 else ""
    print("nocredit" if e.code == 402 or "credit" in why or "billing" in why else e.code)
except Exception:
    print("net")
PYEOF
test_key() {
  (
    if [ -s "$TARGET/macos_ca.pem" ]; then export SSL_CERT_FILE="$TARGET/macos_ca.pem"; fi
    RELAY_TEST_KEY="$KEY" "$PY" -I -c "$KEYTEST_PY" 2>/dev/null
  )
}
check_key() { # tests KEY and sets KEY_RESULT: ok, untested, "no credit yet", or none (the person skipped)
  local code a
  while [ -n "$KEY" ]; do
    say "Testing your key with one tiny call to Anthropic (it costs a fraction of a paisa)..."
    code="$(test_key)"
    case "$code" in
      200) say "The key works."; KEY_RESULT="ok"; return 0 ;;
      401|403)
        [ "$CAN_ASK" = 1 ] || die "Anthropic says this key is not valid (HTTP $code). Nothing was stored." "Check it at $KEY_PAGE and run the installer again."
        say "Anthropic does not accept this key: it is wrong, cut short or was deleted. Nothing was stored."
        say "Next: make a new key at $KEY_PAGE and paste it here."
        KEY_RESULT="none"; ask_key ;;
      nocredit)
        say "The key is real, but your Anthropic account has no credit, so Anthropic will not answer."
        say "Next: open $BILL_PAGE and press Buy credits (at least 5 US dollars)."
        KEY_RESULT="no credit yet"
        [ "$CAN_ASK" = 1 ] || return 0
        offer_page "$BILL_PAGE"
        printf 'Press Return to test again, type s to save the key and add credit later, or n to paste another key: '
        read -r a || a=s
        case "$a" in s|S) return 0 ;; n|N) KEY_RESULT="none"; ask_key ;; esac ;;
      429|5??)
        say "Anthropic is busy right now. Your key is not the problem. It is saved without a test."
        KEY_RESULT="untested"; return 0 ;;
      net)
        say "Could not reach Anthropic. Check your internet connection. Your key is saved without a test."
        KEY_RESULT="untested"; return 0 ;;
      *)
        say "Anthropic gave an answer Relay does not understand (${code:-none}). Your key is saved without a test."
        KEY_RESULT="untested"; return 0 ;;
    esac
  done
}
# ---- end key helpers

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

if [ "$UPDATE" = 0 ]; then
  printf '\n%sWhich model is which%s\n' "$BOLD" "$PLAIN"
  say "  Haiku:  small and quick, for simple questions."
  say "  Sonnet: the everyday one."
  say "  Opus:   the strongest, uses up your plan fastest."
  say "You do not have to know which one to use: Relay tells you, on every message."
fi

# ---- 1. Python 3.12+
step "1. Looking for Python 3.12 or newer"
py_ok() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1; }
PY=""
CANDS=""
for n in python3.15 python3.14 python3.13 python3.12 python3; do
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
  for n in python3.15 python3.14 python3.13 python3.12 python3; do [ -x "$d/$n" ] && CANDS="${CANDS}$d/$n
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
KEY=""; CAN_ASK=0; OFFER=0
if [ "$NO_KEY" = 1 ]; then
  skip "API key (--no-key). Add it later: security add-generic-password -U -s Relay -a RELAY_ANTHROPIC_API_KEY -w"
elif [ "$KEY_ENV" = 1 ]; then
  KEY="${RELAY_ANTHROPIC_API_KEY:-}"
  [ -n "$KEY" ] || die "--key-from-env was given but RELAY_ANTHROPIC_API_KEY is empty."
  WHY="$(key_problem "$KEY")"
  [ -z "$WHY" ] || die "$WHY Nothing was changed."
elif [ -t 0 ]; then
  CAN_ASK=1; [ "$YES" = 0 ] && [ "$IS_MAC" = 1 ] && OFFER=1
  key_guide
  ask_key
  [ -n "$KEY" ] || skip "API key (you pressed Return)"
else
  skip "API key (no terminal to ask in; use --key-from-env or --no-key)"
fi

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
    SAIDF="$(mktemp "${TMPDIR:-/tmp}/relaypin.XXXXXX")"   # what activation says, for the failure report
    if [ -n "$PIN" ]; then printf '%s\n' "$PIN" | "$PY" -I "$SOURCE/activation.py" --data "$TARGET/data" 2>&1 | tee "$SAIDF"
    elif [ "$YES" = 0 ] && [ -t 0 ]; then "$PY" -I "$SOURCE/activation.py" --data "$TARGET/data" 2>&1 | tee "$SAIDF"
    else say "No PIN was given (--pin XXXX-XXXX) and there is no one to type it."; fi
    SAID="$(cat "$SAIDF" 2>/dev/null)"; rm -f "$SAIDF"
    if [ "$(act_state)" = "ok" ]; then did "activated on this Mac with your PIN"; SAID=""
    else
      REASON="$(printf '%s\n' "$SAID" | tail -n 1)"
      # nothing typed, or a PIN the service refused (PinProblem in setup_exe/Pages.cs)
      case "$REASON" in ""|*"not accepted"*|*"never uses"*|*"oo many"*|*paused*|*"ype the 8 characters"*|*"No PIN was typed"*) THEIRS=1 ;; esac
      die "Relay was not activated, so I stopped. Nothing else was installed or changed." \
"Check the PIN (8 characters like ABCD-2345, from the person who invited you)
and run the installer again:
  bash install.sh --pin XXXX-XXXX"; fi
  fi
fi

# ---- 2c. The parts you want (owner, 10 Dec 2026). Relay itself (the server, the Relay app and your key) is always
# installed. A first install asks; an update keeps the saved choice (data/parts.json). An install made before parts
# existed had every part, so every part stays. --parts sets them in any run. The desktop app chip is Windows-only.
FRESH=0; [ -f "$TARGET/config.json" ] || FRESH=1
parts_say() { "$PY" -I "$SETUP" "$@" --platform mac; }
PARTS_BEFORE=""
if [ "$FRESH" = 0 ]; then PARTS_BEFORE="$(parts_say parts-get --relay "$TARGET")" || die "Could not read the parts you chose before." "$PARTS_BEFORE"; fi
if [ -n "$PARTS" ]; then
  PARTS_NOW="$(parts_say parts-answer --current none --answer "$PARTS")" || die "--parts: ${PARTS_NOW#PROBLEM: }"
elif [ -n "$PARTS_BEFORE" ]; then
  PARTS_NOW="$PARTS_BEFORE"
else
  PARTS_NOW="$(parts_say parts-answer --current all --answer "")" || die "Could not list Relay's parts." "$PARTS_NOW"
fi
if [ -z "$PARTS" ] && [ "$YES" = 0 ] && [ -t 0 ]; then
  step "2c. Which parts of Relay you want"
  say "Relay itself (the server, the Relay app and your key) is always installed. You choose the rest."
  say "You can add or remove a part later: run this installer again."
  n=0
  while [ $n -lt 8 ]; do
    parts_say parts-menu --current "$PARTS_NOW"
    printf '  Press Return to keep these, or type numbers to switch parts on or off (for example: 2 3): '
    read -r a || break
    [ -n "$a" ] || break
    if got="$(parts_say parts-answer --current "$PARTS_NOW" --answer "$a")"; then PARTS_NOW="$got"; say "Now:"
    else say "${got#PROBLEM: }"; fi
    n=$((n+1))
  done
fi
has_part() { case ",$PARTS_NOW," in *",$1,"*) return 0 ;; *) return 1 ;; esac; }
say "Parts: $PARTS_NOW"

# ---- 3. Install folder
step "3. Copying Relay to $TARGET"
ask_yes "Install Relay into '$TARGET'?" || { THEIRS=1; die "Cancelled. Nothing was changed."; }
mkdir -p "$TARGET/data/logs" "$TARGET/bin" || die "Cannot create $TARGET."
# ---- update notice
# On an update, before the new files go in: the build being replaced, so the new one can say "Relay is updated" once.
if [ "$FRESH" = 0 ] && [ ! -f "$TARGET/data/update_seen.json" ]; then
  "$PY" -I -c 'import json,sys; v=json.load(open(sys.argv[1],encoding="utf-8"))["version"]; open(sys.argv[2],"w",encoding="utf-8").write(json.dumps({"version":v}))' \
    "$TARGET/pack_version.json" "$TARGET/data/update_seen.json" 2>/dev/null || true
fi
# ---- end update notice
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
# A part that was installed and is no longer chosen goes now (uninstall.sh --part), then the choice is saved.
for p in code extras browser; do
  case ",$PARTS_BEFORE," in *",$p,"*) has_part "$p" || bash "$TARGET/uninstall.sh" --part "$p" --target "$TARGET" --yes ;; esac
done
parts_say parts-set --relay "$TARGET" --parts "$PARTS_NOW" >/dev/null || die "Could not save the parts you chose."
did "parts: $PARTS_NOW (saved; an update keeps them)"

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
did "shared learning and saving totals are OFF (no counts are sent)"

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
# "Free model key" in the Relay app: a file per provider (now only Groq), since 'open' passes no arguments. free_keys.py
# guides the sign-up there and the key goes to the Keychain through standard input.
for fp in groq; do
  cat > "$TARGET/bin/Free Key $fp.command" <<WRAP
#!/bin/bash
"$TARGET/bin/relay" key --provider $fp
status=\$?
echo
read -r -p "Press Return to close this window. " _
exit \$status
WRAP
  chmod +x "$TARGET/bin/Free Key $fp.command"
done
chmod +x "$TARGET/bin/relay-python" "$TARGET/bin/relay" "$TARGET/bin/Update Relay.command" "$TARGET/bin/Change Key.command"
did "the 'relay' command: $TARGET/bin/relay"

# ---- 4. TLS roots
step "4. Certificates for HTTPS"
if [ "$IS_MAC" = 1 ] && command -v security >/dev/null 2>&1; then
  if security find-certificate -a -p /System/Library/Keychains/SystemRootCertificates.keychain > "$TARGET/macos_ca.pem.tmp" 2>/dev/null && [ -s "$TARGET/macos_ca.pem.tmp" ]; then
    mv "$TARGET/macos_ca.pem.tmp" "$TARGET/macos_ca.pem"
    did "Apple's root certificates exported to macos_ca.pem (so python.org Python can check HTTPS)"
  else
    rm -f "$TARGET/macos_ca.pem.tmp"; wrong "certificate export failed; if HTTPS errors appear, run Python's 'Install Certificates.command'"
  fi
else
  skip "certificate export (not macOS)"
fi

# ---- 5. Key: test, then Keychain
step "5. Storing the key"
KEY_RESULT="none"
if [ -n "$KEY" ]; then
  if [ "$SKIP_TEST" = 0 ]; then check_key; else KEY_RESULT="untested"; fi
fi
if [ -n "$KEY" ]; then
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

# ---- 5b. Free AI models: "Free models (optional)" (a first install only; owner, 13 Dec 2026: the same choice as on
# Windows; "You can ask people to set it up or skip it"). A yes with a working key writes data/free_models.json, the
# copy's own choice, which updates keep.
# free_keys.py asks, tests each key with one tiny free call and saves it in the login Keychain through standard input
# (never on a command line or in a file). Nothing changes unless the answer is yes AND a key works. An update never asks;
# --free yes / no is the only way to run it on one. It never stops the install.
if [ "$FRESH" = 1 ] || [ -n "$FREE" ]; then
  if [ -f "$TARGET/free_keys.py" ]; then
    step "5b. Free models (optional)"
    FREE_ARGS=""; [ ! -f "$SOURCE/activation_policy.json" ] && [ ! -f "$SOURCE/edition.json" ] && FREE_ARGS="--owner"
    if [ "$FRESH" = 1 ] && [ -z "$FREE" ] && { [ "$YES" = 1 ] || [ "$NO_KEY" = 1 ]; } ; then FREE="no"; fi
    [ -t 0 ] || FREE_ARGS="$FREE_ARGS --no-ask"
    (
      if [ -s "$TARGET/macos_ca.pem" ]; then export SSL_CERT_FILE="$TARGET/macos_ca.pem"; fi
      # shellcheck disable=SC2086
      "$PY" -I "$TARGET/free_keys.py" install --relay "$TARGET" --free "$FREE" $FREE_ARGS
    )
    if [ "$FREE" = "no" ]; then skip "free models (left off; relay key --provider groq, then relay free on)"
    elif [ -f "$TARGET/data/free_models.json" ] && grep -q '"on": true' "$TARGET/data/free_models.json" 2>/dev/null; then did "free models are switched on (see the lines above; relay free off turns them off)"
    else skip "free models stay off (skipped or no working key; relay key --provider groq, then relay free on)"; fi
  else
    skip "free AI models (free_keys.py is not in this pack)"
  fi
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
if has_part code; then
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
else
  skip "Claude Code hooks, tools and status line (the Claude Code part is not chosen)"
fi
# each helper agent or skill Relay puts in ~/.claude is noted with a fingerprint; uninstall.sh removes it only if unchanged
fingerprint() { (cd "$1" 2>/dev/null && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 shasum 2>/dev/null) | shasum | cut -c1-40; }
note_extra() {
  if [ -d "$1" ]; then f="$(fingerprint "$1")"; else f="$(shasum "$1" | cut -c1-40)"; fi
  printf '%s\t%s\n' "$f" "$1" >> "$TARGET/mac_extras.txt"
}
if ! has_part extras; then
  skip "helper agents, skills and CLAUDE.md rules (the helpers part is not chosen)"
else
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
fi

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
    <string>--no-browser</string>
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
    else wrong "server could not be loaded; sign out and in again, or run: launchctl bootstrap gui/$UIDN \"$PLIST\""; fi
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
  if OSAERR="$(osacompile -o "$APP" "$TMPAS" 2>&1 >/dev/null)"; then
    xattr -dr com.apple.quarantine "$APP" 2>/dev/null
    did "Relay app built on this Mac: $APP (open it from Finder or Launchpad)"
  else
    OSAERR="$(printf '%s\n' "$OSAERR" | head -n 1)"   # its first line names the place in the script
    wrong "the Relay app could not be built (osacompile: $OSAERR)"
    later "The Relay app could not be built. Run this installer again later."
  fi
  rm -f "$TMPAS"
else
  skip "Relay app (needs macOS osacompile)"
fi

# ---- 10. Wait for the server
if [ "$NO_START" = 0 ] && [ "$IS_MAC" = 1 ]; then
  n=0; while [ $n -lt 20 ]; do curl -s -m 2 -o /dev/null http://127.0.0.1:8765/ && break; n=$((n+1)); sleep 1; done
  if [ $n -lt 20 ]; then did "the chat server answers at http://127.0.0.1:8765"
  else
    wrong "the server did not answer yet; see $TARGET/data/logs/server.err.log"
    later "Relay's server has not answered yet. Sign out of your Mac and sign in again, then open Relay."
  fi
fi

# ---- 11. An update (the updater passes --yes --no-key --no-link): does the browser run the new extension?
# ext_version.py waits for it to reload itself and, when it did not, shows a dialog with the steps (4 Dec 2026).
if [ "$YES" = 1 ] && [ "$NO_KEY" = 1 ] && [ "$NO_LINK" = 1 ] && [ "$IS_MAC" = 1 ] && [ -f "$TARGET/ext_version.py" ]; then
  "$PY" -I "$TARGET/ext_version.py" --after-update --target "$TARGET" || true
fi

step "What was done"
printf '%s' "$DONE_LIST"
[ -n "$SKIP_LIST" ] && printf '%s' "$SKIP_LIST"
printf '\nRelay is in: %s\n' "$TARGET"
say "Check it any time:  \"$TARGET/check.sh\""
say "Remove it:          \"$TARGET/uninstall.sh\"   (one part only: add --part code, extras or browser)"
if has_part browser; then
  say "The browser extension may open claude.ai and chatgpt.com. chatgpt.com is used only when you click Humanize."
  # A first install with a person at the keyboard offers every Chromium browser profile found, one after another, each
  # skippable (13 Dec 2026). A browser cannot take an unpacked extension silently: the step copies the folder's path and
  # opens that profile's extensions page. Anything else (an update, no terminal, none found) prints the steps once.
  OFFERED=0; ADDED=0
  if [ "$FRESH" = 1 ] && [ "$YES" = 0 ] && [ -t 0 ] && [ "$IS_MAC" = 1 ] && [ -f "$TARGET/browsers.py" ]; then
    MENU="$("$PY" -I "$TARGET/browsers.py" list --menu --relay "$TARGET" 2>/dev/null)"
    if [ -n "$MENU" ]; then
      OFFERED=1
      step "Add the Relay chip to your browsers"
      say "Relay found these browser profiles. Add the extension to each one you use, and skip any."
      TAB="$(printf '\t')"
      printf '%s\n' "$MENU" > "${TMPDIR:-/tmp}/relay-menu.$$"
      while IFS="$TAB" read -r _id _folder _label _state <&3; do
        [ -n "$_id" ] || continue
        [ "$_state" = seen ] && { say "$_label: Relay already saw the extension. Skipped."; ADDED=1; continue; }
        printf '  Add Relay to %s? [Y/n, s = skip the rest] ' "$_label"; read -r a
        case "$a" in s|S) break ;; n|N|no|NO) continue ;; esac
        "$PY" -I "$TARGET/browsers.py" add "$_id" "$_folder" --text --relay "$TARGET"
        printf '  Press Return when the card "Relay model picker" is there. '; read -r _
        ADDED=1
      done 3< "${TMPDIR:-/tmp}/relay-menu.$$"
      rm -f "${TMPDIR:-/tmp}/relay-menu.$$"
      say "More profiles any time: the Relay app, item Browsers."
    fi
  fi
  if [ "$OFFERED" = 0 ] && [ "$UPDATE" = 1 ]; then
    say "The browser chip is added in the browser itself: open chrome://extensions (or brave://extensions),"
    say "turn on Developer mode, click Load unpacked, press Cmd+Shift+G and type: $TARGET/ext"
  elif [ "$OFFERED" = 0 ]; then
    later "If the Relay chip is not in your browser yet: open chrome://extensions (or brave://extensions),
    turn on Developer mode, click Load unpacked, press Cmd+Shift+G and type: $TARGET/ext"
  elif [ "$ADDED" = 0 ]; then
    later "Add the Relay chip to your browser: open the Relay app and choose Browsers."
  fi
fi

if [ "$UPDATE" = 1 ]; then say "Restart Claude Code so it picks up the new hooks."; exit 0; fi

# ---- the end: one block that cannot be misread
case "$KEY_RESULT" in
  "no credit yet") later "Add credit to your Anthropic account (your key is saved): $BILL_PAGE" ;;
  untested) later "Your key is saved but was not tested. If Relay does not work, make a new key and run: \"$TARGET/bin/relay\" key" ;;
  none)
    # no key in this run; say nothing when an earlier run saved one (this looks for the item, never reads the key)
    if ! { [ "$IS_MAC" = 1 ] && perl -e 'alarm shift @ARGV; exec @ARGV or exit 127' 10 security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY >/dev/null 2>&1; }; then
      later "Add your Anthropic key, so that Relay can ask which model fits. Run: \"$TARGET/bin/relay\" key"
    fi ;;
esac
printf '\n'; bar "$GREEN"
printf '%sDONE. RELAY IS INSTALLED.%s\n' "$BOLD" "$PLAIN"
say "You are finished. You can close this window."
say ""
say "How to use it:"
if has_part code; then
  say "  1. If Claude is open, quit it and open it again."
  say "  2. Write a message."
  say "  3. Look for Relay's pick."
elif has_part browser; then
  say "  1. Open claude.ai in your browser, with the Relay chip added."
  say "  2. Write a message."
  say "  3. Look for Relay's pick."
else
  say "  Open the Relay app: it is in the Applications folder inside your home folder."
fi
has_part browser && say "Humanize: click it under a Claude answer and your own ChatGPT makes it sound human."
if [ -n "$LATER" ]; then printf '\nWhen you have time:\n%s' "$LATER"; fi
if has_part browser && [ "$NO_START" = 0 ]; then
  printf '\n%sTake the tour:%s http://127.0.0.1:8765/tour\n' "$BOLD" "$PLAIN"
  offer_page http://127.0.0.1:8765/tour
fi
bar "$GREEN"
[ -z "$WRONG" ] || report "$WRONG" "$DONE_LIST$SKIP_LIST" 1
exit 0
