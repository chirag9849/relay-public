"""Keeps Claude Code new enough for the settings Relay sets (owner request, 2 Dec 2026).

autoCompactWindow needs Claude Code MIN_CLAUDE_CODE or later. Relay's setup and Update Relay call this once:

    python -I claude_code_update.py          read `claude --version`, run `claude update` once, say what happened
    python -I claude_code_update.py --check  read the version only, print one JSON line (Check Relay uses it)

It is not a service and not a hook: it runs only when setup or Update Relay runs. The only time it asks for more rights is the normal Windows admin prompt, once, and only when the plain update failed for lack of rights; it
never hides or skips that prompt, never edits the user's settings (not DISABLE_AUTOUPDATER either) and always ends with exit code 0, so it can
never stop an install. The desktop app's Code tab ships its own Claude Code and updates it with the app: this leaves
that one alone. Standard library only.

find_claude is for Relay's hidden Claude Code (plan_calls.py): it looks further than PATH, the desktop app's copy too.
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import sys

MIN_CLAUDE_CODE = "2.1.288"
VERSION_TIMEOUT_S = 30
UPDATE_TIMEOUT_S = 180
_NO_WINDOW = 0x08000000   # CREATE_NO_WINDOW: no console flashes, also under pythonw
_NO_RIGHTS = re.compile(r"(?i)EACCES|EPERM|permission denied|access is denied|operation not permitted|administrator")
_BREW_BINS = ("/opt/homebrew/bin", "/usr/local/bin")     # Apple silicon, Intel


def parse(text) -> tuple | None:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", str(text or ""))
    return tuple(int(x) for x in m.groups()) if m else None


def meets_minimum(version, minimum: str = MIN_CLAUDE_CODE) -> bool:
    got = parse(version)
    return got is not None and got >= parse(minimum)


def _run(command, timeout, runner):
    flags = _NO_WINDOW if sys.platform == "win32" else 0
    return runner(command, capture_output=True, text=True, timeout=timeout, creationflags=flags,
                  encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)


def _newest(*patterns) -> str | None:
    """The file with the highest version among what the patterns match. "" matches nothing."""
    found = [p for pattern in patterns for p in glob.glob(pattern) if os.path.isfile(p)]
    return max(found, key=lambda p: parse(re.split("claude-code|node", p)[-1]) or (), default=None)


def _behind(shim: str) -> str:
    """npm's claude.cmd only starts claude.exe: start that one, so cmd.exe never reads the person's paths (& ^ %)
    and a time-out leaves nothing running."""
    real = os.path.join(os.path.dirname(shim), "node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe")
    return real if shim.lower().endswith(".cmd") and os.path.isfile(real) else shim


def find_claude(which=shutil.which, env=os.environ, platform=sys.platform):
    """The claude command for the hidden Claude Code, or None. A server started by launchd or at sign-in can have a
    short PATH, so the usual install places are looked in too. Order: the native install (it updates itself), PATH,
    the other installs, and the desktop app's own copy last."""
    win = platform == "win32"

    def at(var, *parts):      # "" when the variable is not set: never a path under the current folder
        base = env.get(var)
        return os.path.join(glob.escape(base), *parts) if base else ""

    home = "USERPROFILE" if win else "HOME"
    native = _newest(at(home, ".local", "bin", "claude.exe" if win else "claude"))
    if native:
        return native
    found = which("claude")
    # an old desktop app put its own Claude.exe in WindowsApps: starting that would open the app
    if found and not (win and "windowsapps" in found.lower()):
        return _behind(found)
    if win:
        others = [at("LOCALAPPDATA", "Microsoft", "WinGet", "Links", "claude.exe"),
                  at("ProgramFiles", "WinGet", "Links", "claude.exe"), at("APPDATA", "npm", "claude.cmd")]
        apps = [at("APPDATA", "Claude"), at("LOCALAPPDATA", "Claude-Data", "*"),
                at("LOCALAPPDATA", "Packages", "Claude_*", "LocalCache", "Roaming", "Claude")]
        tails = [("claude.exe",)]
    else:
        others = [os.path.join(glob.escape(d), "claude") for d in _BREW_BINS] + [
            at(home, ".npm-global", "bin", "claude"), at(home, ".nvm", "versions", "node", "*", "bin", "claude")]
        apps = [at(home, "Library", "Application Support", "Claude")]
        tails = [("claude",), ("claude.app", "Contents", "MacOS", "claude")]
    for pattern in others:
        found = _newest(pattern)
        if found:
            return _behind(found)
    # <app folder>/claude-code/<version>[/<hash>]/claude
    return _newest(*(os.path.join(a, "claude-code", *deep, *tail)
                     for a in apps if a for deep in (("*",), ("*", "*")) for tail in tails))


def read_version(exe: str, runner=subprocess.run) -> str | None:
    """The version text such as "2.1.290", or None when it cannot be read."""
    try:
        done = _run([exe, "--version"], VERSION_TIMEOUT_S, runner)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"\d+\.\d+\.\d+", (done.stdout or "") + " " + (done.stderr or "")) if done.returncode == 0 else None
    return m.group(0) if m else None


def check(runner=subprocess.run, which=shutil.which) -> dict:
    """Changes nothing. found: the command exists; version: text or None; ok: version meets the minimum."""
    exe = which("claude")
    if not exe:
        return {"found": False, "version": None, "ok": False, "minimum": MIN_CLAUDE_CODE}
    version = read_version(exe, runner)
    return {"found": True, "version": version, "ok": meets_minimum(version), "minimum": MIN_CLAUDE_CODE}


def folder_writable(exe: str) -> bool:
    """False when Claude Code sits in a folder this user cannot write to (Program Files, a shared npm prefix)."""
    try:
        return os.access(os.path.dirname(os.path.realpath(exe)) or ".", os.W_OK)
    except OSError:
        return True


# The normal Windows admin prompt (UAC) is the only way in: the friend clicks Yes or No. Nothing here hides or skips it.
_ELEVATE_PS = (
    "try { $p = Start-Process -FilePath $env:RELAY_CLAUDE_EXE -ArgumentList 'update' -Verb RunAs -WindowStyle Hidden "
    "-Wait -PassThru -ErrorAction Stop; exit $p.ExitCode } catch { Write-Output 'RELAY_DECLINED'; exit 1 }")


def elevated_update(exe: str, runner=subprocess.run) -> str:
    """Runs `claude update` once with the Windows admin prompt. Returns "ok", "declined" or "failed"."""
    if sys.platform != "win32":
        return "failed"
    env = dict(os.environ, RELAY_CLAUDE_EXE=exe)
    try:
        done = runner(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", _ELEVATE_PS],
                      capture_output=True, text=True, timeout=UPDATE_TIMEOUT_S, creationflags=_NO_WINDOW, env=env,
                      encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return "failed"
    if "RELAY_DECLINED" in (done.stdout or ""):
        return "declined"
    return "ok" if done.returncode == 0 else "failed"


def ensure(say=print, runner=subprocess.run, which=shutil.which, elevate=elevated_update, writable=folder_writable) -> dict:
    """Reads the version, runs `claude update` once (with the admin prompt, once, only if that failed for lack of rights),
    reads the version again and says what happened in plain lines.
    Returns {"result": "missing" | "updated" | "current" | "failed" | "declined" | "timeout", "before", "after", "ok", "asked_admin"}."""
    exe = which("claude")
    if not exe:
        say("Claude Code (the claude command) was not found on this PC, so I could not check its version.")
        return {"result": "missing", "before": None, "after": None, "ok": False, "asked_admin": False}
    before = read_version(exe, runner)
    result = {"result": "failed", "before": before, "after": before, "ok": meets_minimum(before), "asked_admin": False}
    retry = lambda: say(f"Claude Code is still on {result['after'] or 'an unknown version'}; Relay will try again next update.")
    if before is not None and not meets_minimum(before):
        say(f"Claude Code {before} is older than {MIN_CLAUDE_CODE}, which Relay's autoCompactWindow setting needs.")
    say("Updating Claude Code...")
    needs_rights = False
    try:
        done = _run([exe, "update"], UPDATE_TIMEOUT_S, runner)
        needs_rights = done.returncode != 0 and bool(_NO_RIGHTS.search((done.stdout or "") + " " + (done.stderr or "")))
        failed_other = done.returncode != 0 and not needs_rights
    except subprocess.TimeoutExpired:
        say(f"claude update took more than {UPDATE_TIMEOUT_S // 60} minutes, so I stopped waiting.")
        result["result"] = "timeout"
        retry()
        return result
    except (OSError, subprocess.SubprocessError) as err:
        say(f"I could not run claude update ({err}).")
        retry()
        return result
    if failed_other and not writable(exe):
        needs_rights = True
    if needs_rights and elevate is elevated_update and sys.platform != "win32":
        # macOS/Linux: only the plain `claude update`, never an elevation prompt and never PowerShell
        say("claude update needs more rights than this user has; run `claude update` yourself in a terminal.")
        retry()
        return result
    if needs_rights:
        say("Claude Code needs administrator rights to update. Windows will ask you: please click Yes.")
        result["asked_admin"] = True
        outcome = elevate(exe, runner)
        if outcome == "declined":
            result["result"] = "declined"
            retry()
            return result
        if outcome != "ok":
            say("The update with administrator rights did not finish.")
            retry()
            return result
    elif failed_other:
        say("claude update did not finish.")
        retry()
        return result
    after = read_version(exe, runner)
    result.update({"after": after, "ok": meets_minimum(after)})
    if before and after and after != before:
        result["result"] = "updated"
        say(f"Claude Code updated from {before} to {after}.")
    else:
        result["result"] = "current"
        say(f"Claude Code is up to date ({after or before or 'version unknown'}).")
    if not result["ok"]:
        retry()
    return result


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    try:
        if "--check" in argv:
            print(json.dumps(check()))
        else:
            ensure(lambda t: print("  " + t, flush=True))
    except Exception as err:   # never stop a setup or an update
        print(f"  Could not check Claude Code ({type(err).__name__}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
