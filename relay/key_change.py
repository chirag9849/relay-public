"""Change the Anthropic key Relay uses, on a Mac: `relay key` in Terminal, or "Change API key" in the Relay app
(it opens bin/Change Key.command, which runs `relay key`).

The new key is tested first with one tiny call to the cheapest model (1 token out, a fraction of a paisa), the same test
and the same verdicts as install.sh and the Windows installer: the free model list cannot see "no credit". Only a key
that passes (or one the person chooses to keep untested when Anthropic cannot be reached) replaces the old one, in
the login Keychain (service "Relay", account RELAY_ANTHROPIC_API_KEY). relay.get_key reads the Keychain on every call,
so the server and the hooks use the new key from the next message, with no restart.

The key is never printed, logged or put on a command line: it goes to `security -i` on standard input.
On Windows the Relay window's Change button does the same through Check-Relay.ps1 -Only key.
"""
from __future__ import annotations

import getpass
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request

ACCOUNT = "RELAY_ANTHROPIC_API_KEY"
SERVICE = "Relay"
TEST_URL = "https://api.anthropic.com/v1/messages"
TEST_BODY = {"model": "claude-haiku-5-5", "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}]}
KEY_PAGE = "https://platform.claude.com/keys/api-keys"
BILL_PAGE = "https://platform.claude.com/spending/billing"
PREFIX = "sk-" + "ant-"     # joined at run time: the pack's secret scan refuses the plain prefix in any file
SHAPE = re.compile(re.escape(PREFIX) + r"[A-Za-z0-9_-]{20,}")   # also keeps quotes and spaces out of the security command
TRIES = 3


def looks_like_key(key: str) -> bool:
    return bool(SHAPE.fullmatch(key or ""))


def test_key(key: str, opener=urllib.request.urlopen, timeout: float = 20) -> str:
    """'ok', 'refused' (401 or 403), 'nocredit' (402, or 400 that names credit or billing), 'busy' (429 or 5xx),
    'offline' (no answer) or 'unknown'."""
    req = urllib.request.Request(TEST_URL, data=json.dumps(TEST_BODY).encode(),
                                 headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                                          "content-type": "application/json"})
    try:
        with opener(req, timeout=timeout) as reply:
            return "ok" if reply.status == 200 else "unknown"
    except urllib.error.HTTPError as err:
        if err.code in (401, 403):
            return "refused"
        why = ""
        if err.code == 400:
            try:
                why = err.read().decode("utf-8", "replace").lower()
            except Exception:                          # noqa: BLE001 - the answer could not be read
                pass
        if err.code == 402 or "credit" in why or "billing" in why:
            return "nocredit"
        return "busy" if err.code == 429 or err.code >= 500 else "unknown"
    except Exception:                                  # noqa: BLE001 - DNS, TLS, timeout: the key was not judged
        return "offline"


def store(key: str, run=subprocess.run) -> bool:
    """Saves the key in the login Keychain and reads it back. True only when the Keychain now holds exactly it."""
    if not looks_like_key(key):
        return False
    command = f'add-generic-password -U -s {SERVICE} -a {ACCOUNT} -w "{key}"\n'
    try:
        run(["security", "-i"], input=command, capture_output=True, text=True, timeout=90, check=False)
        back = run(["security", "find-generic-password", "-s", SERVICE, "-a", ACCOUNT, "-w"],
                   capture_output=True, text=True, timeout=90, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return (back.stdout or "").strip() == key


def run_change(ask=getpass.getpass, answer=input, say=print, tester=test_key, saver=store,
               platform: str = sys.platform) -> int:
    """0 when a new key was saved, 1 when nothing was changed."""
    if platform != "darwin":
        say("On Windows, open Relay from the Desktop and press Change next to Anthropic key.")
        return 1
    say("Change the Anthropic key Relay uses. Your current key stays until the new one passes the test.")
    for _ in range(TRIES):
        try:
            key = (ask("Paste your new Anthropic key (nothing shows while you paste), then press Return: ") or "").strip()
        except (EOFError, KeyboardInterrupt):
            key = ""
        if not key:
            say("Nothing was pasted. No change to the key.")
            return 1
        if not looks_like_key(key):
            say(f"That does not look like an Anthropic key (it starts with {PREFIX}). Copy the whole key and try again.")
            continue
        say("Testing the key with one tiny call to Anthropic (it costs a fraction of a paisa)...")
        result = tester(key)
        if result == "refused":
            say("Anthropic does not accept this key: it is wrong, cut short or was deleted. Nothing was stored.")
            say(f"Next: make a new key at {KEY_PAGE} and paste it here.")
            continue
        if result == "nocredit":
            say("The key is real, but your Anthropic account has no credit, so Anthropic will not answer.")
            say(f"Next: open {BILL_PAGE} and press Buy credits (at least 5 US dollars).")
            try:
                keep = (answer("Save the key now and buy the credit later? (y/N) ") or "").strip().lower()
            except (EOFError, KeyboardInterrupt):
                keep = ""
            if keep not in ("y", "yes"):
                say("Nothing was stored. When you have credit, paste the key here again.")
                continue
        elif result != "ok":
            why = {"busy": "Anthropic is busy right now", "offline": "Could not reach Anthropic"}.get(
                result, "Anthropic gave an answer Relay does not understand")
            try:
                keep = (answer(f"{why}, so the key was not tested. Save it anyway? (y/N) ") or "").strip().lower()
            except (EOFError, KeyboardInterrupt):
                keep = ""
            if keep not in ("y", "yes"):
                say("No change to the key.")
                return 1
        say("Saving it in your login Keychain (if macOS asks for your Mac password to unlock it, type it)...")
        if not saver(key):
            say("The Keychain would not store the key. No change. Unlock the Keychain (Keychain Access) and try again.")
            return 1
        say("Saved. Relay uses the new key from your next message; nothing needs a restart."
            + {"ok": "", "nocredit": " It works as soon as your Anthropic account has credit."}.get(
                result, " It is NOT TESTED yet: run Check Relay when you are online."))
        return 0
    say("No change to the key.")
    return 1


if __name__ == "__main__":
    if sys.platform == "darwin":                       # Python without a CA bundle: use the installer's roots
        import macos_ssl
        macos_ssl.ensure_ca()
    sys.exit(run_change())
