"""The free models key (Groq) on a Mac: the guided sign-up at install time and `relay key --provider groq` later.

One provider since 28 Dec 2026 (rule 250, the owner: three free cloud models are overkill). The Mac twin of
Install-Relay.ps1's "Free models (optional)" step and the Relay window's guided sign-up. THE WORDS LIVE HERE: TITLE,
WORDS, GUIDE and the PROVIDERS entry (address, key pattern, steps); Windows shows the same ones with "this PC" for
"this computer". The rules:

  * Nothing is changed unless the person says yes. A first install asks; an update never asks.
  * guided(): opens the sign-up page and waits for a copied key (pbpaste). Only text that matches the key pattern in
    full is used; any other clipboard text is dropped at once, never kept, shown or sent. It stops after 10 minutes or
    on Return, which leads to pasting by hand (enter_key).
  * The key is tested with ONE tiny free call (the model list: no tokens used), then saved in the login Keychain
    (service "Relay", account GROQ_API_KEY), exactly where the Anthropic key lives. relay.get_key reads it from there.
  * The key goes to `security -i` on standard input: never on a command line, in a file or in a log, and it is never
    printed. An unattended run (--free yes with no one to ask) takes a key only from the environment variable of the
    same name. After a guided sign-up the clipboard is emptied when it still holds the key.
  * Only when the answer is yes AND the key works are free models switched on (relay_setup.free_models_apply: reach
    "wide", data/free_models.json on, then `relay offload on`). A friend's copy keeps privacy "strict" (the owner's
    copy only gets "open"). Nothing here ever stops the install.

Keys of the earlier providers (Gemini, OpenRouter) stay where they are, unused. Nothing here deletes them.
Python standard library only. No network except the one test call per key, and only when this file is run.
"""
from __future__ import annotations

import getpass
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

SERVICE = "Relay"
USER_AGENT = "Relay-Setup/1"
TRIES = 3

TITLE = "Free models (optional)"
# The words a friend reads at install (13 Dec 2026, owner: "You can ask people to set it up or skip it"). The same lines
# as Relay-Common.ps1 $FreeWords, with "this computer" for "this PC".
WORDS = (
    "What it does: simple messages (rewording, summaries, short explanations) and small side tasks can be answered "
    "free by Groq instead of Claude. This saves your Claude usage.",
    "Private or sensitive text never leaves this computer: passwords, keys, codes, card, bank and ID numbers and "
    "health details are never sent, in a file or anywhere else.",
    "What you need: one free Groq key from console.groq.com (no card). Groq does not train on what it gets. It takes "
    "about two minutes. Or skip this step.",
    "You can switch it off any time (relay free off, or in the Relay app).",
)
# The guided sign-up, the same on Windows (28 Dec 2026).
GUIDE = {
    "intro": ("Relay opens Groq's page in your browser. Sign in there and make one free key; no card is needed.",
              "Then copy the key. Relay sees it, tests it, saves it and switches free models on. Anything else you "
              "copy is ignored and never kept."),
    "waiting": "Waiting for the key you copy (10 minutes at most). To paste it by hand or to stop, press Return.",
    "testing": "Found a Groq key. Testing it with one tiny free call...",
    "refused": "Groq does not accept this key: it is wrong, cut short or deleted. Nothing was saved. Copy a new key.",
    "busy": "Groq is busy right now. Relay tries again in a few seconds.",
    "offline": "Could not reach Groq. Check this computer's internet connection. Relay tries again in a few seconds.",
    "not_saved": "The key works, but it could not be saved. Nothing was changed.",
    "done": "Done. Your Groq key is saved and free models are on.",
    "cleared": "The key was removed from the clipboard.",
    "timeout": "No key was copied in 10 minutes, so nothing was changed. You can start again any time.",
    "stopped": "Stopped. Nothing was changed. You can start again any time.",
    "needs_key": "Free models need a Groq key. Relay now uses only Groq for them; your older Gemini or OpenRouter key "
                 "is not used any more (it was not deleted). Making a free Groq key takes about two minutes.",
}
GUIDE_WAIT_S = 600
OWNER_NOTE = ("On your own copy, text files from this computer that Claude passes along (inside your working folder only) "
              "and plain money amounts (a price, a total) may also be sent. Card, bank and account numbers never are.")

PROVIDERS = (
    {"id": "groq", "var": "GROQ_API_KEY", "label": "Groq", "base": "https://api.groq.com/openai/v1",
     "path": "/models", "where": "console.groq.com, free, no card", "signup": "https://console.groq.com/keys",
     "key": r"^gsk_[A-Za-z0-9]{20,}$",
     "steps": ("1. Sign in, or make a free account with Google or your email address. The page says that continuing "
               "accepts Groq's Services Agreement, so read it there and decide for yourself.",
               "2. Press Create API Key and give it any name, for example Relay.",
               "3. Press Copy. Groq shows the key only once.")},
)
IDS = tuple(p["id"] for p in PROVIDERS)
RETIRED = {"gemini": "Gemini", "openrouter": "OpenRouter"}     # out of use since 28 Dec 2026; older Mac menus still name them


def provider(pid: str) -> dict | None:
    return next((p for p in PROVIDERS if p["id"] == pid), None)


def looks_like_key(key: str, pid: str = "groq") -> bool:
    """The provider's own pattern, in full: letters, digits and "_" only, so nothing can break the `security` command."""
    p = provider(pid)
    return bool(p and len(key or "") <= 300 and re.fullmatch(p["key"].strip("^$"), key or ""))


def test_key(pid: str, key: str, opener=urllib.request.urlopen, timeout: float = 20) -> str:
    """ONE tiny free call. 'ok', 'refused' (wrong key), 'busy' (429 or 5xx), 'offline' or 'unknown'."""
    p = provider(pid)
    if not p:
        return "unknown"
    req = urllib.request.Request(p["base"].rstrip("/") + p["path"],
                                 headers={"Authorization": "Bearer " + key, "User-Agent": USER_AGENT})
    try:
        with opener(req, timeout=timeout) as reply:
            return "ok" if 200 <= reply.status < 300 else "unknown"
    except urllib.error.HTTPError as err:
        if err.code in (400, 401, 403):
            return "refused"
        if err.code == 429 or err.code >= 500:
            return "busy"
        return "unknown"
    except Exception:                               # noqa: BLE001 - DNS, TLS, timeout: the key was not judged
        return "offline"


def have_key(pid: str, run=subprocess.run) -> bool:
    """True when the Keychain holds an item for this provider. Asks for the item's attributes only, never its value."""
    p = provider(pid)
    if not p or sys.platform != "darwin":
        return False
    try:
        done = run(["security", "find-generic-password", "-s", SERVICE, "-a", p["var"]],
                   capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return getattr(done, "returncode", 1) == 0


def store(pid: str, key: str, run=subprocess.run) -> bool:
    """Saves the key in the login Keychain through standard input and reads it back. True only when the Keychain now
    holds exactly it."""
    p = provider(pid)
    if not p or not looks_like_key(key, pid):
        return False
    command = f'add-generic-password -U -s {SERVICE} -a {p["var"]} -w "{key}"\n'
    try:
        run(["security", "-i"], input=command, capture_output=True, text=True, timeout=90, check=False)
        back = run(["security", "find-generic-password", "-s", SERVICE, "-a", p["var"], "-w"],
                   capture_output=True, text=True, timeout=90, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return (back.stdout or "").strip() == key


def forget(pid: str, run=subprocess.run) -> bool:
    p = provider(pid)
    if not p:
        return False
    try:
        done = run(["security", "delete-generic-password", "-s", SERVICE, "-a", p["var"]],
                   capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return getattr(done, "returncode", 1) == 0


def enter_key(pid: str, seed: str = "", ask=getpass.getpass, answer=input, say=print, tester=test_key,
              saver=store, saved=have_key) -> str:
    """One provider's key: 'ok' (tested and saved), 'kept' (a saved key was kept), 'skipped', or 'bad' (not accepted or
    could not be tested: nothing is saved). seed is a key from the environment (an unattended run)."""
    p = provider(pid)
    if not p:
        return "bad"
    secret = seed.strip()
    already = bool(saved(pid))
    for _ in range(TRIES + 1):
        if not secret:
            if already:
                prompt = f"  A {p['label']} key is already saved. Paste a new one (nothing shows) or press Enter to keep it: "
            else:
                prompt = f"  {p['label']} key ({p['where']}). Paste it (nothing shows) or press Enter to skip: "
            try:
                secret = (ask(prompt) or "").strip()
            except (EOFError, KeyboardInterrupt):
                secret = ""
            if not secret:
                return "kept" if already else "skipped"
        if not looks_like_key(secret, pid):
            say(f"That does not look like a {p['label']} key (a Groq key starts with gsk_ and has only letters "
                "and digits after it). Copy the whole key and try again.")
            secret = ""
            continue
        say(f"Testing the {p['label']} key with one tiny free call...")
        kind = tester(pid, secret)
        if kind == "ok":
            if not saver(pid, secret):
                say(f"The Keychain would not store the {p['label']} key. Nothing was saved. "
                    "Unlock the Keychain (Keychain Access) and try again.")
                return "bad"
            say(f"The {p['label']} key works. Saved in your login Keychain as {p['var']} (not written to any file).")
            return "ok"
        if kind == "refused":
            say(f"{p['label']} does not accept this key: it is wrong, cut short or deleted. Nothing was saved.")
            try:
                again = (answer("  Press Return to paste it again, or type S to skip: ") or "").strip().lower()
            except (EOFError, KeyboardInterrupt):
                again = "s"
            if again.startswith("s"):
                return "bad"
            secret = ""
            continue
        if kind == "busy":
            say(f"{p['label']} is busy right now.")
        elif kind == "offline":
            say(f"Could not reach {p['label']}. Check this computer's internet connection.")
        else:
            say(f"{p['label']} gave an answer I do not understand.")
        say("The key was NOT saved, because it could not be tested.")
        try:
            again = (answer("  Press Return to try again, or type S to skip: ") or "").strip().lower()
        except (EOFError, KeyboardInterrupt):
            again = "s"
        if again.startswith("s"):
            say("You can add it later: relay key --provider " + pid)
            return "bad"
        continue                                    # the same key, tested again
    return "bad"


def _return_pressed() -> bool:
    import select
    try:
        if select.select([sys.stdin], [], [], 0)[0]:
            sys.stdin.readline()
            return True
    except (OSError, ValueError):
        pass
    return False


def _copied(run) -> str:
    try:
        return (run(["pbpaste"], capture_output=True, text=True, timeout=5, check=False).stdout or "").strip()
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return ""


def guided(pid: str, say=print, run=subprocess.run, tester=test_key, saver=store, stop=_return_pressed,
           clock=time.monotonic, sleep=time.sleep) -> str:
    """The guided sign-up: 'ok' (a copied key was tested and saved, the clipboard emptied), 'stopped' (Return), 'timeout'
    or 'bad' (the key works but could not be saved)."""
    p = provider(pid)
    for line in GUIDE["intro"] + p["steps"]:
        say(line)
    try:
        run(["open", p["signup"]], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass
    say("The page: " + p["signup"])
    say(GUIDE["waiting"])
    end, refused, said = clock() + GUIDE_WAIT_S, set(), ""
    while clock() < end:
        if stop():
            return "stopped"
        key = _copied(run)
        if not looks_like_key(key, pid) or key in refused:
            sleep(1)
            continue
        if not said:
            say(GUIDE["testing"])
        kind = tester(pid, key)
        if kind == "ok":
            if not saver(pid, key):
                say(GUIDE["not_saved"] + " Unlock the Keychain (Keychain Access) and try again.")
                return "bad"
            if _copied(run) == key:
                try:
                    run(["pbcopy"], input="", capture_output=True, text=True, timeout=5, check=False)
                    say(GUIDE["cleared"])
                except (OSError, subprocess.TimeoutExpired):
                    pass
            return "ok"
        if kind == "refused":
            refused.add(key)
            say(GUIDE["refused"])
            said = ""
            continue
        now = "offline" if kind == "offline" else "busy"
        if now != said:                              # said once, not every few seconds
            say(GUIDE[now])
            said = now
        sleep(5)
    return "timeout"


def sign_up(pid: str, say=print, guide=guided, **kw) -> str:
    """guided(), and pasting by hand after Return. Answers like enter_key: ok, kept, skipped or bad."""
    res = guide(pid, say=say)
    if res == "stopped":
        return enter_key(pid, say=say, **kw)
    if res == "timeout":
        say(GUIDE["timeout"])
        return "skipped"
    return res


def enter_keys(can_ask: bool, env=os.environ, say=print, got: list | None = None, **kw) -> int:
    """The guided sign-up (an unattended run takes the key from the environment only). Returns how many keys are good
    (new or kept); their names go into got when given."""
    good = 0
    for p in PROVIDERS:
        if can_ask:
            res = sign_up(p["id"], say=say, **kw)
        else:
            seed = (env.get(p["var"]) or "").strip()
            if not seed:
                continue
            res = enter_key(p["id"], seed, say=say, **{**kw, "ask": lambda _p: "", "answer": lambda _p: "s"})
        if res in ("ok", "kept"):
            good += 1
            if got is not None:
                got.append(p["id"])
    return good


def run_install(relay_dir: str, free: str = "", owner: bool = False, can_ask: bool = True, ask_yes=None,
                say=print, keys=None, apply=None) -> int:
    """The install step. free is '', 'yes' or 'no' (--free). Returns 0 always: this step never stops an install.
    Prints what happened. 'no' and an unanswerable question change nothing."""
    if free != "no":
        say(TITLE)
        for line in WORDS:
            say(line)
        if owner:
            say(OWNER_NOTE)
    choice = False
    if free == "yes":
        choice = True
    elif free != "no":
        if not can_ask:
            say("This window cannot ask questions, so free models stay off. You can switch them on any time: "
                "relay key --provider groq, then relay free on.")
        else:
            reply = (ask_yes or _ask_yes)("  Set up free models now? (Y/n) " if owner
                                          else "  Set up free models now? Type y, or press Return to skip: ", owner)
            choice = bool(reply)
    if not choice:
        say("Free models: left off. You can switch them on any time (relay key --provider groq, then relay free on).")
        return 0
    got: list = []
    n = keys(can_ask, say=say) if keys else enter_keys(can_ask, say=say, got=got)
    if n <= 0:
        say("Free models: no working free key was given, so they stay off. Add a key any time: relay key --provider groq")
        return 0
    try:
        if apply is None:
            sys.path.insert(0, relay_dir)
            import relay_setup
            lines = relay_setup.free_models_apply(relay_dir, owner, providers=got)
        else:
            lines = apply(relay_dir, owner)
        for line in lines:
            say(line)
        say(GUIDE["done"])
    except Exception as e:                           # noqa: BLE001 - never stops the install
        say(f"Free models could not be switched on ({type(e).__name__}). Run: relay free on")
    return 0


def _ask_yes(prompt: str, default: bool) -> bool | None:
    for _ in range(TRIES):
        try:
            a = input(prompt).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return None
        if not a:
            return default
        if a in ("y", "yes"):
            return True
        if a in ("n", "no", "s", "skip"):
            return False
        print("Please type y or n, or press Return for the default.")
    return False


def _is_on() -> bool:
    try:
        import free_models
        if free_models.packed():
            return free_models.opted_in()
        import offload
        return bool(offload.enabled())
    except Exception:                                # noqa: BLE001 - unknown: do not offer
        return True


def _switch_on() -> list[str]:
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    import relay_setup
    owner = not os.path.exists(os.path.join(here, "activation_policy.json")) and not os.path.exists(os.path.join(here, "edition.json"))
    try:
        import free_models
        provs = free_models.key_providers()
    except Exception:                                # noqa: BLE001 - names only; the switch still works without them
        provs = []
    return relay_setup.free_models_apply(here, owner, providers=provs)


def _offer_switch_on(answer, say, is_on, switch_on) -> None:
    """The Relay window's Switch on button, as one question: only when free models are off, and only on a yes."""
    if is_on():
        return
    say("Free models are still OFF, so the saved key is not used.")
    try:
        yes = (answer("  Switch free models on now? (y/N) ") or "").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        yes = False
    if not yes:
        say("Left off. Switch them on any time: relay free on")
        return
    try:
        for line in switch_on():
            say(line)
    except Exception as e:                           # noqa: BLE001
        say(f"Free models could not be switched on ({type(e).__name__}). Run: relay free on")


def run_add(pid: str, ask=getpass.getpass, answer=input, say=print, platform: str = sys.platform,
            env=os.environ, is_on=_is_on, switch_on=_switch_on, **kw) -> int:
    """`relay key --provider groq`: the guided sign-up. A new key switches free models on (the guide says so before);
    a kept one only offers it. 0 when a key was saved or kept, 1 when nothing changed (also for a provider that is no
    longer used)."""
    if pid in RETIRED:
        say(f"Relay now uses only Groq for free models, so a {RETIRED[pid]} key is not needed. Nothing was changed. "
            "Add a Groq key: " + ("relay key --provider groq" if platform == "darwin" else
                                  "the Relay window, Free models card."))
        return 1
    if platform != "darwin":
        say("On Windows, open Relay from the Desktop, go to the Free models card and follow the steps there.")
        return 1
    p = provider(pid)
    if not p:
        say("The provider must be one of: " + ", ".join(IDS) + ".")
        return 1
    res = sign_up(pid, ask=ask, answer=answer, say=say, **kw)
    if res == "ok":
        try:
            if not is_on():
                for line in switch_on():
                    say(line)
            say(GUIDE["done"])
        except Exception as e:                       # noqa: BLE001
            say(f"The key is saved, but free models could not be switched on ({type(e).__name__}). Run: relay free on")
        return 0
    if res == "kept":
        say("The saved key was kept.")
        _offer_switch_on(answer, say, is_on, switch_on)
        return 0
    say("No change.")
    return 1


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Relay's free models key (Mac)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("install", help="the installer's free-models step")
    i.add_argument("--relay", required=True)
    i.add_argument("--free", choices=("yes", "no", ""), default="")
    i.add_argument("--owner", action="store_true")
    i.add_argument("--no-ask", action="store_true", help="no one can answer questions")
    a = sub.add_parser("add", help="add or change the key")
    a.add_argument("provider", choices=IDS + tuple(RETIRED))
    args = ap.parse_args(argv)
    if sys.platform == "darwin":                    # Python without a CA bundle: use the installer's roots
        try:
            import macos_ssl
            macos_ssl.ensure_ca()
        except ImportError:
            pass
    if args.cmd == "add":
        return run_add(args.provider)
    can_ask = sys.stdin.isatty() and not args.no_ask
    return run_install(args.relay, args.free, args.owner, can_ask)


if __name__ == "__main__":
    sys.exit(main())
