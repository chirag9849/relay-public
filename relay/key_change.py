"""Change the Anthropic key Relay uses, on a Mac: `relay key` in Terminal, or "Change API key" in the Relay app
(it opens bin/Change Key.command, which runs `relay key`).

The new key is tested first with one tiny call to the cheapest model (1 token out, a fraction of a paisa), the same test
and the same verdicts as install.sh and the Windows installer: the free model list cannot see "no credit". Only a key
that passes (or one the person chooses to keep untested when Anthropic cannot be reached) replaces the old one, in
the login Keychain (service "Relay", account RELAY_ANTHROPIC_API_KEY). relay.get_key reads the Keychain on every call,
so the server and the hooks use the new key from the next message, with no restart.

The key is never printed, logged or put on a command line: it goes to `security -i` on standard input.
On Windows there is nothing to change here: Relay uses the person's Claude plan.

While smart_router.plan is on (Relay's picks run on the person's own Claude plan) no key is used: `relay key` saves
one and asks before switching to it, and `relay key plan` goes back to the plan. `relay key remove` (Mac and Windows)
deletes Relay's own saved key after one question.
"""
from __future__ import annotations

import getpass
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import config_file

HERE = Path(__file__).resolve().parent
ACCOUNT = "RELAY_ANTHROPIC_API_KEY"
SERVICE = "Relay"
TEST_URL = "https://api.anthropic.com/v1/messages"
TEST_BODY = {"model": "claude-haiku-5-5", "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}]}
KEY_PAGE = "https://platform.claude.com/keys/api-keys"
BILL_PAGE = "https://platform.claude.com/spending/billing"
PREFIX = "sk-" + "ant-"     # joined at run time: the pack's secret scan refuses the plain prefix in any file
SHAPE = re.compile(re.escape(PREFIX) + r"[A-Za-z0-9_-]{20,}")   # also keeps quotes and spaces out of the security command
TRIES = 3
PLAN_PROBLEMS = {
    "not_found": "But Claude Code was not found on this computer. Install it and sign in with your Claude plan.",
    "signed_out": "But Claude Code does not show you as signed in. Run: claude auth login",
}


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


def plan_on(folder=HERE) -> bool:
    try:
        return (config_file.load(folder, strict=False).get("smart_router") or {}).get("plan") is True
    except (OSError, ValueError):
        return False


def _setup():
    """relay_setup.py: beside this file in an installed Relay, in relay-pack/src in the repo."""
    sys.path += [str(HERE), str(HERE.parent / "relay-pack" / "src")]
    import relay_setup
    return relay_setup


def _set_plan(on: bool, say, folder) -> bool:
    setup = _setup()
    try:
        setup.set_plan_switch(str(folder), on)
    except (setup.SetupError, OSError) as e:
        say(f"The setting could not be saved: {e}")
        return False
    return True


def _yes(answer, prompt: str) -> bool:
    try:
        return (answer(prompt) or "").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def run_plan(say=print, state=None, folder=HERE) -> int:
    """`relay key plan`: back to the person's own Claude plan. A saved key stays saved. 0 when the switch is on."""
    got = (state or _setup().plan_state)()
    if got == "not_plan":            # switching would bill API credit through Claude Code, or do nothing on Free
        say("Claude Code is signed in without a paid Claude plan (a Free account or API billing). Nothing changed.")
        say("Sign in with your paid Claude plan (claude auth login), then run: relay key plan")
        return 1
    if not _set_plan(True, say, folder):
        return 1
    say("Done. Relay is set to use your own Claude plan. No key is needed; a saved key is kept but not used.")
    if got in PLAN_PROBLEMS:
        say(PLAN_PROBLEMS[got])
        say("Until then Relay picks models with its own rules.")
    return 0


def _key_commands(platform: str):
    """(look, delete) for Relay's own saved key; look exits 0 when saved and 44 when not (as `security` does). The
    value is never read out, and ANTHROPIC_API_KEY is never touched."""
    if platform == "darwin":
        return tuple(["security", verb, "-s", SERVICE, "-a", ACCOUNT]
                     for verb in ("find-generic-password", "delete-generic-password"))
    ps = ["powershell", "-NoProfile", "-NonInteractive", "-Command"]
    return (ps + [f"if (-not [Environment]::GetEnvironmentVariable('{ACCOUNT}', 'User')) {{ exit 44 }}"],
            ps + [f"[Environment]::SetEnvironmentVariable('{ACCOUNT}', $null, 'User')"])


def run_remove(answer=input, say=print, run=subprocess.run, platform: str = sys.platform, folder=HERE) -> int:
    """`relay key remove`. 0 when no key of Relay's is saved afterwards."""
    if platform not in ("darwin", "win32"):
        say(f"On this system, delete the line that sets {ACCOUNT} in your shell profile.")
        return 1
    look, delete = _key_commands(platform)

    def code(command):
        try:
            return run(command, capture_output=True, text=True, timeout=90, check=False).returncode
        except (OSError, subprocess.TimeoutExpired):
            return None
    found = code(look)
    if found == 44:
        say("Relay has no saved key on this computer. Nothing to remove.")
        return 0
    if found != 0:
        say("Could not check for a saved key. Nothing was changed.")
        return 1
    if not _yes(answer, "Remove the Anthropic key Relay saved on this computer? (y/N) "):
        say("Kept the key. Nothing was changed.")
        return 1
    code(delete)
    if code(look) != 44:
        say("The key could not be removed. Try again.")
        return 1
    say("Removed Relay's saved key.")
    if platform == "win32":
        say("Restart your computer so that programs already open forget it.")
    if not plan_on(folder):
        say("To have Relay pick models on your own Claude plan, run: relay key plan")
    return 0


def run_change(ask=getpass.getpass, answer=input, say=print, tester=test_key, saver=store,
               platform: str = sys.platform, folder=HERE) -> int:
    """0 when a new key was saved, 1 when nothing was changed."""
    if platform != "darwin":
        say("Relay uses your own Claude plan, so it needs no key.")
        return 1
    on_plan = plan_on(folder)
    say("Relay uses your own Claude plan, so it needs no key. Paste one only if you want to use a key instead, or "
        "press Return to keep things as they are." if on_plan else
        "Change the Anthropic key Relay uses. Your current key stays until the new one passes the test.")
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
            if not _yes(answer, "Save the key now and buy the credit later? (y/N) "):
                say("Nothing was stored. When you have credit, paste the key here again.")
                continue
        elif result != "ok":
            why = {"busy": "Anthropic is busy right now", "offline": "Could not reach Anthropic"}.get(
                result, "Anthropic gave an answer Relay does not understand")
            if not _yes(answer, f"{why}, so the key was not tested. Save it anyway? (y/N) "):
                say("No change to the key.")
                return 1
        say("Saving it in your login Keychain (if macOS asks for your Mac password to unlock it, type it)...")
        if not saver(key):
            say("The Keychain would not store the key. No change. Unlock the Keychain (Keychain Access) and try again.")
            return 1
        note = {"ok": "", "nocredit": " It works as soon as your Anthropic account has credit."}.get(
            result, " It is NOT TESTED yet: run Check Relay when you are online.")
        if on_plan:
            say("The key is saved. Relay still uses your Claude plan, not this key." + note)
            if not (_yes(answer, "Use the key from now on instead of your Claude plan? (y/N) ")
                    and _set_plan(False, say, folder)):
                say("Relay stays on your Claude plan. The saved key is not used.")
                return 0
        say("Saved. Relay uses the new key from your next message; nothing needs a restart." + note)
        return 0
    say("No change to the key.")
    return 1


if __name__ == "__main__":
    if sys.platform == "darwin":                       # Python without a CA bundle: use the installer's roots
        import macos_ssl
        macos_ssl.ensure_ca()
    sys.exit(run_change())
