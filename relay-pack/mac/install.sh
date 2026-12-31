#!/bin/bash
# Relay installer for macOS (bash 3.2 compatible). No sudo, no admin. Only a copy from an invite sends anything: why an
# install went wrong, to the person who invited you (see "failure report" below).
#   bash install.sh [--source DIR] [--target DIR] [--no-start] [--no-link] [--pin XXXX-XXXX] [--parts LIST] [--free yes|no] [--yes]
# Relay picks on your own Claude plan: no API key is asked for, tested or stored.
# --source DIR       folder holding Relay's files (default: ../../relay in the repo, or ./Relay inside a built pack)
# --target DIR       install folder (default "$HOME/Library/Application Support/Relay")
# --no-key           ask nothing about your plan or the free models (an update passes it)
# --key-from-env, --skip-key-test   accepted and ignored (older commands)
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
PIN=""; PARTS=""; FREE=""; NO_KEY=0; NO_START=0; NO_LINK=0; ANY_OS=0; YES=0

while [ $# -gt 0 ]; do
  case "$1" in
    --source) [ -n "${2:-}" ] || { echo "$1 needs a value" >&2; exit 2; }; SOURCE="$2"; shift 2 ;;
    --target) [ -n "${2:-}" ] || { echo "$1 needs a value" >&2; exit 2; }; TARGET="$2"; shift 2 ;;
    --no-key) NO_KEY=1; shift ;;
    --key-from-env|--skip-key-test) shift ;;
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
    for (split /\n/, env("R_SECRETS")) {        # the PIN of this run, however it is written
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
    R_SECRETS="$PIN" R_NAMES="$names" perl -e "$REPORT_PL" 2>/dev/null)"
  [ -n "$body" ] || return 0
  printf '%s' "$body" | curl -fs -m 10 -A Relay-Setup -H 'Content-Type: application/json; charset=utf-8' -H 'Expect:' \
    --data-binary @- "$url" 2>/dev/null | grep -q '"ok": *true' &&
    say "We told the person who invited you what went wrong. Your keys and PIN were not sent."
  return 0
}
# ---- end failure report
die()  {
  if [ "$UPDATE" = 1 ]; then printf '\nSTOPPED: %s\n' "$1" >&2; [ -n "${2:-}" ] && printf '%s\n' "$2" >&2; exit 1; fi
  { printf '\n'; bar "$RED"
    printf '%sNOT FINISHED. RELAY IS NOT INSTALLED YET.%s\n' "$BOLD" "$PLAIN"
    printf 'STOPPED: %s\n' "$1"
    printf 'What to do:\n%s\n' "${2:-Read the line above, then run this installer again.}"
    printf 'It is safe to run the installer again. What is already done stays.\n'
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
# Claude Code needs macOS 13. An update of a Relay that is already there is left to run.
if [ "$IS_MAC" = 1 ] && [ "$UPDATE" = 0 ]; then
  case "$(sw_vers -productVersion 2>/dev/null)" in 10.*|11|11.*|12|12.*) THEIRS=1
    die "Relay needs macOS 13 or newer." "Update your Mac in System Settings, General, Software Update, then run the installer again." ;; esac
fi
ask_yes() { # ask_yes "question" : default yes; no terminal = yes
  [ "$YES" = 1 ] && return 0
  [ -t 0 ] || return 0
  printf '%s [Y/n] ' "$1"; read -r a; case "$a" in n|N|no|NO) return 1 ;; *) return 0 ;; esac
}

# ---- pages (relay-pack/tests/test_mac_beginner.py runs this block on its own)
offer_page() { # offer_page URL : OFFER is 1 only when a person is at a Mac, never in an unattended or test run
  [ "$OFFER" = 1 ] || return 0
  local a
  printf '     Press Return to open this page (or type s and press Return to skip): '
  read -r a || return 0
  case "$a" in s|S) return 0 ;; esac
  open "$1" >/dev/null 2>&1 || say "     The page did not open. Type the address into your browser."
}
# ---- end pages

# ---- plan helpers (relay-pack/tests/test_mac_plan.py runs this block on its own)
# Relay's picks run on the person's own Claude plan (smart_router.plan), through a hidden Claude Code that the server
# starts. No API key is asked for or stored. Nothing here reads a sign-in: relay_setup.py asks `claude`.
claude_path() { "$PY" -I "$SETUP" plan-exe 2>/dev/null | tr -d '\r'; }   # one finder: claude_code_update.find_claude
login_cmd() { # the whole path: a fresh Terminal window does not know `claude` after Anthropic's installer
  local c; c="$(claude_path)"; printf '"%s" auth login' "${c:-$HOME/.local/bin/claude}"
}
saved_key() { # an earlier Relay stored a key (this looks for the Keychain item, it never reads the key)
  [ "$IS_MAC" = 1 ] && perl -e 'alarm shift @ARGV; exec @ARGV or exit 127' 10 security find-generic-password -s Relay -a RELAY_ANTHROPIC_API_KEY >/dev/null 2>&1
}
plan_check() { # PLAN_STATE: ok, not_found, signed_out, not_plan, old or failed. PLAN_EMAIL is only ever put in a box
  local out n
  for n in 1 2; do
    out="$("$PY" -I "$SETUP" plan-check | tr -d '\r')"
    PLAN_STATE="$(printf '%s\n' "$out" | sed -n 's/^PLAN: //p')"
    case "$PLAN_STATE" in ok|not_found|signed_out|not_plan|old) break ;; *) PLAN_STATE=failed ;; esac
  done
  PLAN_EMAIL="$(printf '%s\n' "$out" | sed -n 's/^EMAIL: //p')"
}
plan_test() { # one tiny real question: only its answer lets setup say it is finished
  local out
  PLAN_TESTED=no; TEST_WHY=""
  [ "$PLAN_STATE" = ok ] || return 0
  say "     Asking your Claude plan one tiny test question..."
  out="$("$PY" -I "$SETUP" plan-test | tr -d '\r')"
  case "$out" in *"TEST: ok"*) PLAN_TESTED=ok ;; *) TEST_WHY="$(printf '%s\n' "$out" | sed -n 's/^TEST: failed *//p')" ;; esac
}
plan_missing() { # what is missing and how to fix it
  case "$PLAN_STATE" in
    not_found) say "Claude Code is not on this Mac yet. To get it, open Terminal and type: curl -fsSL https://claude.ai/install.sh | bash  (or see https://claude.com/claude-code). Then type: $(login_cmd)" ;;
    signed_out) say "Claude Code is not signed in. In Terminal type: $(login_cmd)" ;;
    not_plan) say "Relay needs a paid Claude plan. This Claude Code is signed in with a free account, or one that charges for each use."
      say "    Relay starts by itself once you upgrade. To sign in with another account, type in Terminal: $(login_cmd)" ;;
    old) say "Claude Code on this Mac is too old for Relay. To update it, open Terminal and type: curl -fsSL https://claude.ai/install.sh | bash" ;;
    failed) say "Claude Code did not answer. Run this installer again in a few minutes." ;;
    ok) say "Your Claude plan did not answer the test question${TEST_WHY:+ ($TEST_WHY)}. Run this installer again in a few minutes." ;;
  esac
}
claude_app() { [ -d "/Applications/Claude.app" ] || [ -d "$HOME/Applications/Claude.app" ]; }
tick() { printf '  %s\xe2\x9c\x93%s %s\n' "${GREEN:-}" "${PLAIN:-}" "$1"; }
button() { # button TEXT NAME [OTHER]: a real Mac box; true only when NAME is clicked. OTHER is "Finish later"
  local other="${3:-Finish later}"
  say "     A box is open on your screen. Click $2 or $other."
  CLICKED="$(osascript -e 'on run a' -e 'activate' -e 'display dialog (item 1 of a) with title "Relay setup" buttons {item 3 of a, item 2 of a} default button 2' -e 'return button returned of result' -e 'end run' "$1" "$2" "$other" 2>/dev/null)"
  [ "$CLICKED" = "$2" ]
}
not_done() { FAILED="$1 "; say "     $1"; }   # said here, and again in the next box
install_claude_code() { # Anthropic's own installer, only after the click. Control+C stops it, not the setup
  say "     Installing Claude Code. This can take a few minutes, and nothing shows while it downloads. To stop, press Control+C."
  trap : INT
  curl -fsSL --max-time 900 https://claude.ai/install.sh | bash
  trap - INT
  plan_check
  case "$PLAN_STATE" in not_found|old) not_done "Claude Code did not install." ;; esac
}
sign_in() { # Claude Code's own sign-in, in the browser. It ends after 10 minutes, or with Control+C
  local c; c="$(claude_path)"
  [ -n "$c" ] || { not_done "Claude Code could not be found to sign in."; return 0; }
  say "     Your browser will open. Setup waits 10 minutes. To stop waiting, press Control+C."
  trap : INT
  perl -e 'alarm shift @ARGV; exec @ARGV or exit 127' 600 "$c" auth login --claudeai || not_done "The sign-in did not finish."
  trap - INT
  plan_check
}
offer_app() { # the Claude app is an extra: offered once, never required, never waited for
  local d
  { claude_app || [ -n "${APP_ASKED:-}" ]; } && return 0
  APP_ASKED=1
  button "Extra: the Claude app from Anthropic. Relay does not need it. It opens an install window that may ask for your Mac password." "Install Claude" || return 0
  say "     Downloading the Claude app. To stop, press Control+C."
  trap : INT
  d="$(mktemp -d)" && curl -fL --max-time 1800 --progress-bar -o "$d/Claude.pkg" https://claude.ai/api/desktop/darwin/universal/pkg/latest/redirect && open "$d/Claude.pkg" &&
    say "     Follow the steps in the install window. Setup goes on; you do not need to wait." ||
    say "     The Claude app did not download. Relay does not need it. You can get it from https://claude.com/download"
  trap - INT
}
plan_help() { # sets PLAN_STATE, PLAN_TESTED and PLAN_SET; a person at the keyboard (ASK=1) gets a button for each step
  local what
  FAILED=""
  plan_check
  if [ "$ASK" = 1 ]; then
    what=""
    case "$PLAN_STATE" in
      not_found) what="Claude Code is not on this Mac yet. Relay needs it." ;;
      old) what="Claude Code on this Mac is too old for Relay." ;;
    esac
    [ -z "$what" ] || ! button "$what Install Claude gets it from Anthropic, the company that makes Claude. Nothing is installed unless you click it." "Install Claude" || install_claude_code
    [ "$PLAN_STATE" != signed_out ] || ! button "${FAILED}The Claude app and browser sign-in do not sign in Claude Code, so Relay needs you to sign in once more. Sign in to Claude opens Claude's page in your browser. Setup never asks for, sees or stores your password or a code." "Sign in to Claude" || sign_in
    # whose account: shown in a box on this screen only, never printed (the failure report holds what is printed)
    case "$PLAN_STATE" in
      ok) if [ -n "$PLAN_EMAIL" ]; then
          button "Claude Code is signed in as $PLAN_EMAIL. Is this the one with your paid plan? Signing in with another account also changes Claude Code on this Mac for your other work." "Yes" "Sign in with another account"
          [ "$CLICKED" != "Sign in with another account" ] || sign_in
        fi ;;
      not_plan) ! button "Relay needs a paid Claude plan. Claude Code is signed in${PLAN_EMAIL:+ as $PLAN_EMAIL}, with a free account or one that charges for each use. Signing in with another account also changes Claude Code on this Mac. Your browser may offer the same account: sign out on claude.ai first." "Sign in to Claude" || sign_in ;;
    esac
    offer_app
  fi
  plan_test
  if claude_app; then tick "Claude app"; fi
  case "$PLAN_STATE" in ok|signed_out|not_plan) tick "Claude Code" ;; esac
  case "$PLAN_STATE" in ok|not_plan) tick "Signed in" ;; esac
  if [ "$PLAN_TESTED" = ok ]; then tick "Paid plan"; else skip "$(plan_missing)"; fi
  # no saved key: on, and Relay starts by itself later (the server refuses an account that could be billed).
  # A saved key is never deleted here and no longer used. Setup never writes "off": an "off" beside a saved key is the
  # person's own choice (relay key), and only an install run by hand with a plan that answers changes it.
  local was=""
  ! saved_key || was="$("$PY" -I "$SETUP" plan-get --relay "$TARGET" | tr -d '\r')"
  if [ "$was" = "PLAN-SWITCH: off" ] && { [ "$UPDATE" = 1 ] || [ "$PLAN_TESTED" != ok ]; }; then PLAN_SET=""
  else PLAN_SET=on
    ! saved_key || say "Relay no longer needs or uses your saved API key. To remove it: \"$TARGET/bin/relay\" key remove"
  fi
}
# ---- end plan helpers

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
  say "You do not need to know which one to use. Relay tells you, on every message."
  say ""
  say "Relay uses your own Claude plan (a paid plan, with Claude Code signed in). It needs no API key."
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

# ---- 2. Your Claude plan (the switch is written after the folder exists)
step "2. Your Claude plan"
ASK=0; OFFER=0; PLAN_SET=""; PLAN_STATE=""
if [ -t 0 ] && [ "$YES" = 0 ] && [ "$NO_KEY" = 0 ]; then ASK=1; [ "$IS_MAC" = 1 ] && OFFER=1; fi
[ "$UPDATE" = 1 ] || say "On Claude Pro, 15,000 messages use about 1% of your week. You will run out of things to say first. If you reach your plan's limit, Relay makes its own simple guess until the limit resets. You are not charged."
plan_help

ca_export() { # the Mac's own certificates into Relay's folder (python.org's Python has none of its own)
  security find-certificate -a -p /System/Library/Keychains/SystemRootCertificates.keychain > "$TARGET/macos_ca.pem.tmp" 2>/dev/null &&
    [ -s "$TARGET/macos_ca.pem.tmp" ] && mv "$TARGET/macos_ca.pem.tmp" "$TARGET/macos_ca.pem" || { rm -f "$TARGET/macos_ca.pem.tmp"; return 1; }
}

# ---- 2b. Invite copies only: activate this Mac with the PIN before anything changes (as on Windows).
# The public edition has no activation_policy.json, so it never asks.
if [ -f "$SOURCE/activation_policy.json" ]; then
  step "2b. Activating Relay on this Mac with your PIN"
  act_state() { "$PY" -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import activation; print(activation.status(sys.argv[1], sys.argv[2]))' "$SOURCE" "$TARGET/data" 2>/dev/null; }
  mkdir -p "$TARGET/data" || die "Cannot create $TARGET/data."
  # the PIN check is the first thing that needs certificates; macos_ssl says whether this Python has none
  if [ "$IS_MAC" = 1 ] && command -v security >/dev/null 2>&1 && ca_export; then
    CA="$("$PY" -I -c 'import os,sys; sys.path.insert(0,sys.argv[1]); import macos_ssl; macos_ssl.ensure_ca(sys.argv[2]) and print(os.environ["SSL_CERT_FILE"])' "$SOURCE" "$TARGET" 2>/dev/null)"
    [ -z "$CA" ] || export SSL_CERT_FILE="$CA"
  fi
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
      die "Your PIN did not switch Relay on, so setup stopped. Relay was not installed." \
"Check the PIN (8 characters like ABCD-2345, from the person who invited you)
and run the installer again:
  bash \"$HERE/install.sh\" --pin XXXX-XXXX"; fi
  fi
fi

# ---- 2c. The parts you want (owner, 10 Dec 2026). Relay itself (the server and the Relay app) is always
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
  say "Relay and the Relay app are always installed. You choose the extra parts."
  say "To add or remove a part later, run this installer again."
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
ask_yes "Install Relay into '$TARGET'? If you say yes, setup copies Relay there." || { THEIRS=1; die "You said no. Nothing was changed."; }
mkdir -p "$TARGET/data/logs" "$TARGET/bin" || die "Cannot create $TARGET."
# ---- update notice
# On an update, before the new files go in: the build being replaced, so the new one can say "Relay is updated" once.
if [ "$FRESH" = 0 ] && [ ! -f "$TARGET/data/update_seen.json" ]; then
  "$PY" -I -c 'import json,sys; v=json.load(open(sys.argv[1],encoding="utf-8"))["version"]; open(sys.argv[2],"w",encoding="utf-8").write(json.dumps({"version":v}))' \
    "$TARGET/pack_version.json" "$TARGET/data/update_seen.json" 2>/dev/null || true
fi
# ---- end update notice
# ---- version kept (relay-pack/tests/test_mac_plan.py runs this block on its own)
# The new files bring the new version number with them. An update that fails or is stopped puts the old number back, so
# Update offers the new version again instead of saying this Mac already has it.
UPDATE_OK=0; OLD_VERSION=""
if [ "$UPDATE" = 1 ] && [ -f "$TARGET/pack_version.json" ]; then
  OLD_VERSION="$TARGET/data/pack_version.before-update"
  cp "$TARGET/pack_version.json" "$OLD_VERSION" || die "Cannot write in $TARGET/data."
  trap '[ "$UPDATE_OK" = 1 ] || cp "$OLD_VERSION" "$TARGET/pack_version.json"; rm -f "$OLD_VERSION"' EXIT
fi
# ---- end version kept
OUT="$("$PY" -I "$COPIER" "$SOURCE" "$TARGET")" || die "Copying Relay's files failed." "$OUT"
say "$OUT"
cp "$SETUP" "$TARGET/relay_setup.py" || die "Could not copy relay_setup.py into $TARGET."
for f in install.sh uninstall.sh check.sh copy_relay.py README-mac.md; do
  if [ -f "$HERE/$f" ] && [ "$HERE/$f" != "$TARGET/$f" ]; then cp "$HERE/$f" "$TARGET/$f" || wrong "could not copy $f into $TARGET"; fi
done
chmod +x "$TARGET/install.sh" "$TARGET/uninstall.sh" "$TARGET/check.sh" 2>/dev/null
printf '%s\n' "$PY" > "$TARGET/python.path" || die "Cannot write $TARGET/python.path."
# files copied from a downloaded folder must not carry the browser's quarantine mark
command -v xattr >/dev/null 2>&1 && xattr -dr com.apple.quarantine "$TARGET" 2>/dev/null
did "Relay's files copied to $TARGET ($OUT; your data/ and config.json are kept)"
# A part that was installed and is no longer chosen goes now (uninstall.sh --part), then the choice is saved.
for p in code extras browser; do
  case ",$PARTS_BEFORE," in *",$p,"*) has_part "$p" || bash "$TARGET/uninstall.sh" --part "$p" --target "$TARGET" --yes || wrong "could not remove the part $p" ;; esac
done
parts_say parts-set --relay "$TARGET" --parts "$PARTS_NOW" >/dev/null || die "Could not save the parts you chose."
did "parts: $PARTS_NOW (saved; an update keeps them)"

# config: an update only gains new settings
if [ "$FRESH" != 1 ]; then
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
did "sharing is off: nothing about how you use Relay is counted and sent"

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
rm -f "$TARGET/bin/Change Key.command"   # an older install's "Change API key"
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
chmod +x "$TARGET/bin/relay-python" "$TARGET/bin/relay" "$TARGET/bin/Update Relay.command" || die "Cannot make the relay command in $TARGET/bin."
did "the 'relay' command: $TARGET/bin/relay"

# ---- 4. TLS roots
step "4. Certificates for HTTPS"
if [ "$IS_MAC" = 1 ] && command -v security >/dev/null 2>&1; then
  if ca_export; then
    did "your Mac's security certificates copied to macos_ca.pem (so Relay can use secure internet connections)"
  else
    wrong "could not copy your Mac's security certificates; if you see HTTPS errors, run Python's 'Install Certificates.command'"
  fi
else
  skip "certificate export (not macOS)"
fi

# ---- 5. The plan switch
step "5. Saving how Relay chooses a model"
save_plan() { [ -z "$PLAN_SET" ] || "$PY" -I "$SETUP" plan-set --relay "$TARGET" "$PLAN_SET" || die "Could not save how Relay chooses a model (config.local.json)."; }
save_plan
if [ "$PLAN_SET" != on ]; then skip "the way Relay chooses a model is left as it was (your saved API key stays)"
elif [ "$PLAN_TESTED" = ok ]; then did "Relay uses your own Claude plan to choose a model (no API key)"
else did "Relay will use your Claude plan once Claude Code is signed in with a paid one (no API key)"; fi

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
    if [ "$FREE" = "no" ]; then skip "free models (left off; to turn on: \"$TARGET/bin/relay\" key --provider groq, then \"$TARGET/bin/relay\" free on)"
    elif [ -f "$TARGET/data/free_models.json" ] && grep -q '"on": true' "$TARGET/data/free_models.json" 2>/dev/null; then did "free models are switched on (see the lines above; \"$TARGET/bin/relay\" free off turns them off)"
    else skip "free models stay off (skipped or no working key; to turn on: \"$TARGET/bin/relay\" key --provider groq, then \"$TARGET/bin/relay\" free on)"; fi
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
did "Relay is now connected to Claude Code (changed: ~/.claude/settings.json)"
"$PY" -I "$SETUP" mcp-add --file "$HOME/.claude.json" --python "$PY" --relay "$TARGET" || die "Could not add the Relay tools to ~/.claude.json (left as it was)."
# Terminal (4 Dec 2026): Relay's status line for the `claude` command, only where there is none (yours is kept).
[ "${RELAY_NO_STATUSLINE:-}" = 1 ] || "$PY" -I "$SETUP" statusline-add --settings "$CLAUDE_DIR/settings.json" --python "$PY" --relay "$TARGET" || true
did "Relay's tools are added to Claude Code (changed: ~/.claude.json)"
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
  "$PY" -I "$SETUP" claude-md-add --file "$CLAUDE_DIR/CLAUDE.md" --section "$EXTRAS/claude-md-section.md" && did "Relay's working rules added to ~/.claude/CLAUDE.md" || wrong "could not add Relay's working rules to ~/.claude/CLAUDE.md"
else
  skip "CLAUDE.md rules (optional extra, only in a built pack; Relay works without it)"
fi
if [ -d "$EXTRAS/agents" ]; then
  mkdir -p "$CLAUDE_DIR/agents"
  for a in Explore.md quick-edit.md builder.md architect.md; do
    if [ -f "$CLAUDE_DIR/agents/$a" ]; then say "$a: you already have one, kept yours"
    elif [ -f "$EXTRAS/agents/$a" ]; then if cp "$EXTRAS/agents/$a" "$CLAUDE_DIR/agents/$a"; then say "$a: installed"; note_extra "$CLAUDE_DIR/agents/$a"; else wrong "could not copy the helper $a"; fi; fi
  done
  did "helper agents in place"
else skip "helper agents (optional extra, only in a built pack)"; fi
if [ -d "$EXTRAS/skills" ]; then
  for s in "$EXTRAS"/skills/*; do
    [ -d "$s" ] || continue
    n="$(basename "$s")"
    if [ -e "$CLAUDE_DIR/skills/$n" ]; then say "skill $n: you already have one, kept yours"
    elif mkdir -p "$CLAUDE_DIR/skills" && cp -R "$s" "$CLAUDE_DIR/skills/$n"; then say "skill $n: installed"; note_extra "$CLAUDE_DIR/skills/$n"
    else wrong "could not copy the skill $n"; fi
  done
  did "skills in place"
else skip "skills (optional extra, only in a built pack)"; fi
fi

# ---- 7. Background server (LaunchAgent)
step "7. Setting Relay to start when you sign in"
# launchd gives a very short PATH. Relay looks for `claude` in the usual places itself; the folder it was found in here
# covers the others (and the node beside an npm install).
SERVER_PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
CLAUDE_BIN="$(claude_path)"
[ -z "$CLAUDE_BIN" ] || SERVER_PATH="$(dirname "$CLAUDE_BIN"):$SERVER_PATH"
LABEL="com.relay.server"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
xml() { printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL || die "Cannot write $PLIST."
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
    <key>PATH</key><string>$(xml "$SERVER_PATH")</string>
  </dict>
</dict>
</plist>
PL
if command -v plutil >/dev/null 2>&1; then plutil -lint "$PLIST" >/dev/null || die "The LaunchAgent file is not valid: $PLIST"; fi
did "Relay is set to start when you sign in (file: $PLIST)"
if [ "$NO_START" = 1 ]; then
  skip "server not started (--no-start)"
elif [ "$IS_MAC" = 1 ] && command -v launchctl >/dev/null 2>&1; then
  UIDN="$(id -u)"
  launchctl bootout "gui/$UIDN/$LABEL" >/dev/null 2>&1
  if launchctl bootstrap "gui/$UIDN" "$PLIST" >/dev/null 2>&1; then did "Relay is started (it also starts every time you sign in)"
  else
    launchctl unload "$PLIST" >/dev/null 2>&1
    if launchctl load -w "$PLIST" >/dev/null 2>&1; then did "Relay is started (the way older macOS does it)"
    else wrong "Relay could not be started. Allow it in System Settings, General, Login Items & Extensions, then type in Terminal: launchctl bootstrap gui/$UIDN \"$PLIST\""; fi
  fi
else
  skip "server not started (no launchctl: not macOS)"
fi

# ---- startup (relay-pack/tests/test_mac_plan.py runs this block on its own)
if [ "$IS_MAC" = 1 ] && [ "$NO_START" = 0 ] && [ "$UPDATE" = 0 ] && [ -f "$TARGET/startup_app.py" ]; then
  "$TARGET/bin/relay" startup on || wrong "could not check what starts with your Mac"
fi
# ---- end startup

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
  NEWAPP="$HOME/Applications/Relay.new.app"; rm -rf "$NEWAPP"   # the old app goes only once the new one is built
  if OSAERR="$(osacompile -o "$NEWAPP" "$TMPAS" 2>&1 >/dev/null)" && rm -rf "$APP" && mv "$NEWAPP" "$APP"; then
    xattr -dr com.apple.quarantine "$APP" 2>/dev/null
    did "Relay app built on this Mac: $APP (open it from Finder or Launchpad)"
  else
    rm -rf "$NEWAPP"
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
  # an answer on the port is not enough: it must come from this person's own Relay, not another program or Mac user
  ours() { pid="$(launchctl print "gui/$(id -u)/$LABEL" 2>/dev/null | awk '$1 == "pid" {print $3; exit}')"
           [ -n "$pid" ] && lsof -a -p "$pid" -nP -iTCP:8765 -sTCP:LISTEN >/dev/null 2>&1; }
  answers() { curl -s -m 2 -o /dev/null http://127.0.0.1:8765/; }
  n=0; while [ $n -lt 20 ]; do ours && answers && break; n=$((n+1)); sleep 1; done
  if [ $n -lt 20 ]; then did "Relay is working: its chat page is at http://127.0.0.1:8765"
  elif answers; then
    wrong "another program, or another person signed in to this Mac, already uses port 8765, so your Relay could not start"
    later "Close the other program (or have the other person close Relay or sign out), then restart your Mac."
  else
    wrong "Relay is not answering yet; the reason may be in $TARGET/data/logs/server.err.log"
    later "Relay has not started yet. In System Settings, General, Login Items & Extensions, allow it. Then sign out of your Mac, sign in again and open Relay."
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
  say "Relay's browser add-on may open claude.ai and chatgpt.com. It uses chatgpt.com only when you click Humanize."
  # A first install with a person at the keyboard offers every Chromium browser profile found, one after another, each
  # skippable (13 Dec 2026). A browser cannot take an unpacked extension silently: the step copies the folder's path and
  # opens that profile's extensions page. Anything else (an update, no terminal, none found) prints the steps once.
  OFFERED=0; ADDED=0
  if [ "$FRESH" = 1 ] && [ "$YES" = 0 ] && [ -t 0 ] && [ "$IS_MAC" = 1 ] && [ -f "$TARGET/browsers.py" ]; then
    MENU="$("$PY" -I "$TARGET/browsers.py" list --menu --relay "$TARGET" 2>/dev/null)"
    if [ -n "$MENU" ]; then
      OFFERED=1
      step "Add the Relay chip to your browsers"
      say "Relay found these browser profiles. Say yes for each one you use. You add Relay's add-on there with a few clicks."
      TAB="$(printf '\t')"
      printf '%s\n' "$MENU" > "${TMPDIR:-/tmp}/relay-menu.$$"
      while IFS="$TAB" read -r _id _folder _label _state <&3; do
        [ -n "$_id" ] || continue
        [ "$_state" = seen ] && { say "$_label: Relay already saw the add-on there. Skipped."; ADDED=1; continue; }
        printf '  Add Relay to %s? [Y/n, s = skip the rest] ' "$_label"; read -r a
        case "$a" in s|S) break ;; n|N|no|NO) continue ;; esac
        "$PY" -I "$TARGET/browsers.py" add "$_id" "$_folder" --text --relay "$TARGET"
        printf '  When you see a card called "Relay model picker", press Return. '; read -r _
        # counted only when Relay has heard from the add-on there
        "$PY" -I "$TARGET/browsers.py" list --menu --relay "$TARGET" 2>/dev/null | tr -d '\r' |
          awk -F'\t' -v i="$_id" -v f="$_folder" '$1 == i && $2 == f && $4 == "seen" {ok = 1} END {exit !ok}' && ADDED=1
      done 3< "${TMPDIR:-/tmp}/relay-menu.$$"
      rm -f "${TMPDIR:-/tmp}/relay-menu.$$"
      say "More profiles any time: the Relay app, item Browsers."
    fi
  fi
  if [ "$OFFERED" = 0 ] && [ "$UPDATE" = 1 ]; then
    say "To add Relay's small box (the chip) to your browser: open chrome://extensions (or brave://extensions),"
    say "turn on Developer mode, click Load unpacked, press Cmd+Shift+G and type: $TARGET/ext"
  elif [ "$OFFERED" = 0 ]; then
    later "If the Relay chip is not in your browser yet: open chrome://extensions (or brave://extensions),
    turn on Developer mode, click Load unpacked, press Cmd+Shift+G and type: $TARGET/ext"
  elif [ "$ADDED" = 0 ]; then
    later "Add the Relay chip to your browser: open the Relay app and choose Browsers."
  fi
fi

if [ "$UPDATE" = 1 ]; then
  UPDATE_OK=1      # the new files are in: one failed small step must not offer the same update for ever
  [ -z "$WRONG" ] || { report "$WRONG" "$DONE_LIST$SKIP_LIST" 1; say "The update finished with problems: $WRONG"; exit 0; }
  say "Close Claude Code and open it again to finish the update."; exit 0
fi

# the last page: what is left comes with its button once more
if [ "$PLAN_TESTED" != ok ] && [ "$ASK" = 1 ]; then step "One step is left"; plan_help; save_plan; fi

# ---- the end: one block that cannot be misread. "Finished" only when the plan answered and nothing failed
printf '\n'; bar "$GREEN"
if [ "$PLAN_TESTED" = ok ] && [ -z "$WRONG" ]; then
  printf '%sDONE. RELAY IS INSTALLED.%s\n' "$BOLD" "$PLAIN"
  say "You are finished. You can close this window."
else
  printf '%sRELAY IS INSTALLED. SOMETHING IS STILL LEFT.%s\n' "$BOLD" "$PLAIN"
  [ -z "$WRONG" ] || say "This did not work: $WRONG"
  if [ "$PLAN_TESTED" != ok ]; then
    case "$PLAN_SET:$PLAN_STATE" in on:signed_out|on:not_found) say "Relay is installed. Sign in to Claude to start. Relay starts by itself once you do." ;; esac
    plan_missing
    if [ "$PLAN_SET" = on ]; then say "Until then Relay makes its own simple guess, and you are not charged."; fi
  fi
fi
say ""
say "How to use it:"
if has_part code; then
  say "  1. If Claude is open, quit it and open it again."
  say "  2. Write a message."
  say "  3. Relay shows which model to use."
elif has_part browser; then
  say "  1. Open claude.ai in your browser, with the Relay chip added."
  say "  2. Write a message."
  say "  3. Relay shows which model to use."
else
  say "  Open the Relay app: it is in the Applications folder inside your home folder."
fi
has_part browser && say "Humanize: click it under a Claude answer. Your own ChatGPT rewrites it to sound more human."
if [ -n "$LATER" ]; then printf '\nWhen you have time:\n%s' "$LATER"; fi
if has_part browser && [ "$NO_START" = 0 ]; then
  printf '\n%sTake the tour:%s http://127.0.0.1:8765/tour\n' "$BOLD" "$PLAIN"
  offer_page http://127.0.0.1:8765/tour
fi
bar "$GREEN"
[ -z "$WRONG" ] || report "$WRONG" "$DONE_LIST$SKIP_LIST" 1
exit 0
