#!/bin/bash
# macOS only (CI VM). Proves the python.org certificate problem is real and that Relay's fix solves it:
# python.org's Python has no CA bundle until "Install Certificates.command" is run, so HTTPS fails;
# the installer exports Apple's root certificates to macos_ca.pem and relay/macos_ssl.py points Python at them.
set -u
[ "$(uname -s)" = "Darwin" ] || { echo "SKIP: needs macOS"; exit 0; }
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
V=3.13.1
PKG="python-$V-macos11.pkg"
FAILS=0
pass() { echo "PASS  $1"; }
fail() { echo "FAIL  $1"; FAILS=$((FAILS+1)); }
WORK="$(mktemp -d)"
curl -sSfL -o "$WORK/$PKG" "https://www.python.org/ftp/python/$V/$PKG" || { fail "download python.org $V"; exit 1; }
pkgutil --check-signature "$WORK/$PKG" | head -n 3
sudo installer -pkg "$WORK/$PKG" -target / >/dev/null || { fail "install python.org $V"; exit 1; }
PY=/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13
"$PY" --version
PROBE='import urllib.request, urllib.error, sys
try:
    urllib.request.urlopen("https://api.anthropic.com/v1/models", timeout=15)
except urllib.error.HTTPError as e:
    print("TLS ok, HTTP", e.code); sys.exit(0)
except Exception as e:
    print("failed:", type(e).__name__, str(e)[:120]); sys.exit(1)
print("TLS ok"); sys.exit(0)'
echo "== plain python.org Python, no certificates installed"
# A friend's fresh python.org install has no CA file until "Install Certificates.command" runs. This VM may already
# have one (a link made by an earlier Python install), so it is moved aside for the test and put back after.
CAF="$("$PY" -c 'import ssl; print(ssl.get_default_verify_paths().openssl_cafile)')"
CAP="$("$PY" -c 'import ssl; print(ssl.get_default_verify_paths().openssl_capath)')"
echo "python.org's own CA file: $CAF ($( [ -e "$CAF" ] && echo present || echo absent )), CA folder: $CAP"
MOVED=""
for f in "$CAF" "$CAP"; do
  if [ -e "$f" ] || [ -L "$f" ]; then sudo mv "$f" "$f.relaytest" && MOVED="$MOVED$f
"; fi
done
putback() { printf '%s' "$MOVED" | while IFS= read -r f; do [ -n "$f" ] && sudo mv "$f.relaytest" "$f"; done; MOVED=""; }
trap putback EXIT
if env -u SSL_CERT_FILE -u SSL_CERT_DIR "$PY" -c "$PROBE"; then
  fail "the certificate problem is reproduced on plain python.org Python (it verified TLS anyway)"
else
  pass "the certificate problem is real on plain python.org Python (CERTIFICATE_VERIFY_FAILED without a CA file)"
fi
echo "== with Relay's fix"
security find-certificate -a -p /System/Library/Keychains/SystemRootCertificates.keychain > "$WORK/macos_ca.pem"
test -s "$WORK/macos_ca.pem" && pass "Apple root certificates exported" || fail "Apple root certificates exported"
cp "$REPO/relay/macos_ssl.py" "$WORK/" 2>/dev/null || fail "relay/macos_ssl.py exists"
cd "$WORK" && env -u SSL_CERT_FILE -u SSL_CERT_DIR "$PY" -c "import sys; sys.path.insert(0, '$WORK')
import macos_ssl
macos_ssl.ensure_ca()
$PROBE" && pass "HTTPS verifies with Relay's macos_ssl.ensure_ca()" || fail "HTTPS verifies with Relay's macos_ssl.ensure_ca()"
rm -rf "$WORK"
putback
echo "certificate test: $FAILS failure(s)"
[ "$FAILS" = 0 ]
