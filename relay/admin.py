"""Admin mode (rule 288): extras for the one PC whose invite the owner marked as his own.

Whose PC it is comes only from the service's signed check answer (never a local flag). The password is chosen on this
PC, kept here as a salted PBKDF2 hash locked to this Windows account (a Mac: a file only its user reads), and never
sent, logged or put on a command line. The extras come as one signed zip, checked like an update, unpacked to a side
folder and then swapped in. This file names none of them: the zip does. Standard library only.

    python -I admin.py unlock [--log FILE]     password on standard input, one line (typed twice the first time)
    python -I admin.py off [--log FILE]        remove the extras' files
    python -I admin.py refresh                 the extras again after a setup run; nothing where admin mode is not on
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))       # python -I leaves the script's folder out
import updater  # noqa: E402

activation = updater.activation

STATE = "admin.json"                # in the data folder: the locked password hash, wrong tries, which files are extras
BEFORE = "admin_before"             # in the data folder: what an extra replaced, put back when admin mode goes off
ROOT = "RelayExtras"
INFO = "admin_extras.json"
MIN_PASSWORD = 8
FREE_TRIES = 3
WAITS_S = (30, 60, 300, 900)        # after the third wrong try, and each one after it
ROUNDS = 600_000
DOWNLOAD_TRIES = 3                  # a cut download starts again
clock = time.time                   # tests move it


def _load(data) -> dict:
    return activation._json_file(Path(data) / STATE) or {}


def _put(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".relay-tmp")
    temp.write_bytes(body)
    os.replace(temp, path)


def _save(data, state: dict) -> None:
    path = Path(data) / STATE
    _put(path, json.dumps(state).encode("utf-8"))
    if os.name != "nt":
        os.chmod(path, 0o600)


def _dpapi(call: str, body: bytes) -> bytes:
    """CryptProtectData or CryptUnprotectData: only this Windows account can open what it locked."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    keep = ctypes.create_string_buffer(body, len(body))
    source, out = Blob(len(body), ctypes.cast(keep, ctypes.POINTER(ctypes.c_char))), Blob()
    if not getattr(ctypes.windll.crypt32, call)(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(out)):
        raise OSError("Windows did not lock or open the password")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(out.data)


def _lock_up(body: bytes) -> str:
    return (_dpapi("CryptProtectData", body) if os.name == "nt" else body).hex()


def _secret(state: dict) -> bytes:
    """16 bytes of salt and the 32 byte hash, or b"" when none is saved (or this account cannot open it)."""
    try:
        body = bytes.fromhex(state["secret"])
        return _dpapi("CryptUnprotectData", body) if os.name == "nt" else body
    except (KeyError, TypeError, ValueError, OSError):
        return b""


def is_owner(folder=None, data=None) -> bool:
    """True only while this PC is activated and the last signed check answer says the invite is the owner's."""
    folder, data = activation._places(folder, data)
    try:
        if activation.status(folder, data) != "ok":
            return False
        policy, record = activation.read_policy(folder), activation._read(data)
        token = activation.token_body(policy, record, activation.pc_id())
        reply = activation.check_body(policy, record.get("proof"), token)
        return bool(reply and reply.get("state") == "active" and reply.get("owner") is True)
    except Exception:
        return False


def mode_on(folder=None, data=None) -> bool:
    """Admin mode is on, on the owner's PC. The "on" in admin.json alone counts for nothing: anyone can write it."""
    folder, data = activation._places(folder, data)
    return bool(_load(data).get("on")) and is_owner(folder, data)


def view(folder=None, data=None) -> dict | None:
    """What the Relay window shows, or None on anyone else's PC."""
    folder, data = activation._places(folder, data)
    if not is_owner(folder, data):
        return None
    state = _load(data)
    on = bool(state.get("on"))
    parts = [{"name": name, "on": all((folder / f).is_file() for f in files)}
             for name, files in (state.get("parts") or {}).items()] if on else []
    return {"password": bool(_secret(state)), "on": on, "parts": parts, "link": state.get("link", "") if on else ""}


def _wait_words(seconds: float) -> str:
    if seconds <= 60:
        return f"Wait {int(-(-seconds // 1))} seconds, then try again."
    return f"Wait {int(-(-seconds // 60))} minutes, then try again."


def check_password(data, password: str, confirm: str = "") -> str:
    """"" when the password is right (or has just been chosen), else why not. Wrong tries and the wait are on disk, and
    a try is counted before it is looked at, so closing the window never resets or skips them."""
    state = _load(data)

    def stretch(salt: bytes) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ROUNDS)

    secret = _secret(state)
    if not secret:
        if len(password) < MIN_PASSWORD:
            return f"Use at least {MIN_PASSWORD} characters."
        if password != confirm:
            return "The two passwords are not the same."
        salt = os.urandom(16)
        state.update(secret=_lock_up(salt + stretch(salt)), wrong=0, until=0)
        _save(data, state)
        return ""
    left = state.get("until", 0) - clock()
    if left > 0:
        return "Too many wrong tries. " + _wait_words(left)
    wrong = state.get("wrong", 0) + 1
    wait = WAITS_S[min(wrong - FREE_TRIES, len(WAITS_S) - 1)] if wrong >= FREE_TRIES else 0
    state.update(wrong=wrong, until=clock() + wait if wait else 0)
    _save(data, state)
    if not hmac.compare_digest(stretch(secret[:16]), secret[16:]):
        return "Wrong password." + (" " + _wait_words(wait) if wait else "")
    state.update(wrong=0, until=0)
    _save(data, state)
    return ""


# ---------------------------------------------------------------- the files

def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _remove(folder: Path, data, rel: str, wrote: str) -> None:
    """Take one extra away, only while it is still the file we wrote, and put back what it replaced."""
    dest, kept = folder / rel, Path(data) / BEFORE / rel
    if dest.is_file() and _sha(dest.read_bytes()) == wrote:
        if kept.is_file():
            os.replace(kept, dest)
        else:
            dest.unlink()
    kept.unlink(missing_ok=True)


def _apply(folder: Path, data, new: dict, state: dict) -> None:
    wrote = state.setdefault("files", {})
    for rel in [r for r in wrote if r not in new]:        # an extra this version no longer has
        _remove(folder, data, rel, wrote.pop(rel))
    for rel, source in new.items():
        body = source.read_bytes()
        dest, kept = folder / rel, Path(data) / BEFORE / rel
        if not dest.is_file():
            kept.unlink(missing_ok=True)
        elif _sha(dest.read_bytes()) != wrote.get(rel):   # not ours (the pack's own): keep it for "turn off"
            _put(kept, dest.read_bytes())
        wrote[rel] = _sha(body)
        _save(data, state)                                # noted first, so "turn off" also clears a half-done copy
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, dest)


def _download(policy: dict, token: dict, say, fetcher) -> bytes:
    """The admin file's bytes, its signature, size and sha256 checked. Lines "##40" move the progress bar."""
    for attempt in range(DOWNLOAD_TRIES):
        say("Downloading your admin files...")
        try:
            reply = fetcher(policy, token, updater.TIMEOUT_S, "extras", lambda done: say(f"##{done * 8 // 10}"))
            body, packed = updater.verify_reply(policy, reply, "extras")
            if body.get("size") != len(packed):
                raise updater.UpdateError("The admin file has the wrong size, so nothing was installed.")
            return packed
        except updater.UpdateError:
            if attempt == DOWNLOAD_TRIES - 1:
                raise


def install(folder: Path, data, say, fetcher) -> None:
    """Download, check, unpack to a side folder, swap in. Nothing is touched until the whole file checked out."""
    policy = activation.read_policy(folder)
    token = activation.token_body(policy, activation._read(data), activation.pc_id())
    with updater._one_at_a_time(data), tempfile.TemporaryDirectory(prefix="admin-new-", dir=folder,
                                                                   ignore_cleanup_errors=True) as side:
        packed = _download(policy, token, say, fetcher)
        say("##90")
        say("Signature checked. Installing...")
        updater.unzip(packed, Path(side), ROOT)
        root = Path(side) / ROOT
        info = json.loads((root / INFO).read_text(encoding="utf-8"))
        new = {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file() and p != root / INFO}
        state = _load(data)
        state.update(parts=info["parts"], link=info.get("link", ""))
        _apply(folder, data, new, state)
        state["on"] = True
        _save(data, state)
    say("##100")


FAILED = (updater.UpdateError, OSError, ValueError, KeyError)


def unlock(password: str, confirm: str = "", folder=None, data=None, *, say=print, fetcher=updater.fetch) -> int:
    """0: admin mode is on. 1: not this PC. 2: the password. 3: the download or the copy (try again)."""
    folder, data = activation._places(folder, data)
    if not is_owner(folder, data):
        say("Admin mode is not available on this PC.")
        return 1
    say("Checking the password...")
    with activation._lock(data):                          # one try at a time
        problem = check_password(data, password, confirm)
    if problem:
        say(problem)
        return 2
    state = _load(data)
    if not (state.get("on") and all((folder / f).is_file() for f in state.get("files", {}))):
        try:
            install(folder, data, say, fetcher)
        except FAILED as err:
            say(str(err) if isinstance(err, updater.UpdateError) else "Your admin files could not be written. Try again.")
            return 3
    say("Admin mode is on.")
    return 0


def off(folder=None, data=None, *, say=print) -> int:
    folder, data = activation._places(folder, data)
    try:
        with updater._one_at_a_time(data):
            state = _load(data)
            for rel, wrote in state.get("files", {}).items():
                _remove(folder, data, rel, wrote)
            _save(data, {k: state[k] for k in ("secret", "wrong", "until") if k in state})
    except FAILED as err:
        say(str(err) if isinstance(err, updater.UpdateError) else "Some files are in use. Try again.")
        return 3
    say("Admin mode is off.")
    return 0


def refresh(folder=None, data=None, *, fetcher=updater.fetch) -> str:
    """After an update or a setup run again: the extras again, over the new pack. "" where admin mode is not on."""
    folder, data = activation._places(folder, data)
    if not mode_on(folder, data):
        return ""
    try:
        install(folder, data, lambda _: None, fetcher)
    except FAILED:
        return "Your admin files could not be refreshed just now, so the old ones stay."
    return "Your admin files are up to date."


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="admin.py", allow_abbrev=False)
    ap.add_argument("what", choices=("unlock", "off", "refresh"))
    ap.add_argument("--data", default=None)
    ap.add_argument("--log", default=None, help="write the progress lines here, for the Relay window")
    args = ap.parse_args(argv)

    def say(text):
        if not args.log:
            print(text, flush=True)
            return
        with open(args.log, "a", encoding="utf-8") as f:
            f.write(text + "\n")

    if args.what == "off":
        return off(HERE, args.data, say=say)
    if args.what == "refresh":
        note = refresh(HERE, args.data)
        if note:
            say(note)
        return 0
    # utf-8-sig and the replace: Windows PowerShell may put a byte order mark on a pipe
    lines = sys.stdin.buffer.read().decode("utf-8-sig", "replace").replace("\ufeff", "").replace("\r", "").split("\n")
    return unlock(lines[0], lines[1] if len(lines) > 1 else "", HERE, args.data, say=say)


if __name__ == "__main__":
    sys.exit(main())
