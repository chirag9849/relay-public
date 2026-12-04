"""One-PC activation, and the owner's kill switch, for the copy of Relay that friends get.

All of it is on only when activation_policy.json (a public key and the activation address) sits next to this
file. build_pack.py writes that file into the pack only; without it nothing here does or sends anything.

Activating sends two things, once: the 6-digit PIN and a SHA-256 hash of this PC's Windows ID. The answer is a
signed token. After that, about once an hour while Relay is in use, /check sends the invite id from the token,
the same hash and a random number. The signed answer says active, cancelled or unknown.

Relay runs while the newest signed proof (an "active" answer, or the token itself at the start) is no older
than 3 days. "cancelled" blocks at once and stays until a new PIN. Anything else neither renews nor blocks.
Blocked means Relay switches off; nothing is deleted.

Standard library only, and no imports from the rest of Relay: the installer runs this file with python -I.

    python -I activation.py [--data DIR]     asks for the PIN (never taken from the command line)
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import http.client
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit

if sys.platform == "darwin":   # python.org Python has no CA bundle: use the one the installer exported (no-op elsewhere)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import macos_ssl
        macos_ssl.ensure_ca()
    except Exception:
        pass


HERE = Path(__file__).resolve().parent
POLICY_NAME = "activation_policy.json"
RECEIPT_NAME = "activation.json"
LOCK_NAME = "activation.lock"
ACTIVATE_CMD = "Activate-Relay.cmd"
PC_PREFIX = "relay-setup:"          # the same as the download setup, so both PIN steps name the PC the same way
MIN_KEY_BITS = 2048
TRIES = 3
TIMEOUT_S = 30                      # activating
MAX_REPLY = 64 * 1024
# DER header of a SHA-256 DigestInfo (RFC 8017, section 9.2)
SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")

LEASE_DAYS = 3
LEASE_S = LEASE_DAYS * 24 * 3600    # Relay runs while the newest signed proof is no older than this
CHECK_EVERY_S = 3600                # check when the last successful check is older than this ...
CHECK_RETRY_S = 600                 # ... and the last attempt is older than this
LAPSED_RETRY_S = 60                 # switched off after a lapse: try again sooner
FUTURE_SLACK_S = 24 * 3600          # how far a proof may be ahead of this clock, or this clock behind the latest seen
SEEN_STEP_S = 600                   # how often the latest time seen is written down
CHECK_TIMEOUT_S = 10                # a check nobody is waiting for
SHORT_TIMEOUT_S = 5                 # a check somebody is waiting for

clock = time.time                   # tests move it


class ActivationError(Exception):
    """The message is plain words for the person. retry: typing the PIN again may help."""

    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.retry = retry


# ---------------------------------------------------------------- this PC

def machine_guid() -> str:
    if sys.platform != "win32":
        return _posix_machine_id()
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                        winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
        return str(winreg.QueryValueEx(key, "MachineGuid")[0])


def _posix_machine_id() -> str:
    """macOS: the hardware UUID (IOPlatformUUID); Linux: /etc/machine-id. Windows never comes here."""
    if sys.platform == "darwin":
        try:                                     # a hung or missing ioreg falls through to the files below
            out = subprocess.run(["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True,
                                 text=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            out = ""
        found = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out)
        if found:
            return found.group(1)
    for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            value = Path(path).read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if value:
            return value
    raise OSError("no machine id on this computer")


def pc_id() -> str:
    """A one-way hash: the Windows ID itself never leaves the PC."""
    return hashlib.sha256((PC_PREFIX + machine_guid()).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- the policy file and the signature

def check_policy(policy) -> dict:
    """Raise ValueError unless this is exactly a public key (n, e) and an activation address."""
    if not isinstance(policy, dict) or set(policy) != {"n", "e", "url"}:
        raise ValueError("it must hold exactly n, e and url")
    n, e, url = policy["n"], policy["e"], policy["url"]
    if not isinstance(n, str) or not re.fullmatch(r"[0-9a-fA-F]+", n) or int(n, 16).bit_length() < MIN_KEY_BITS:
        raise ValueError(f"n must be a hex public key of at least {MIN_KEY_BITS} bits")
    if type(e) is not int or e != 65537:
        raise ValueError("e must be the number 65537")
    parts = urlsplit(url) if isinstance(url, str) else None
    if not parts or not parts.hostname or not (
            parts.scheme == "https" or (parts.scheme == "http" and parts.hostname == "127.0.0.1")):
        raise ValueError("url must start with https")
    return policy


def read_policy(folder: Path) -> dict:
    return check_policy(json.loads((folder / POLICY_NAME).read_text(encoding="utf-8")))


def check_url(policy: dict) -> str:
    return urljoin(policy["url"], "check")


def verify(policy: dict, payload: str, sig: str) -> bool:
    """RSASSA-PKCS1-v1_5 with SHA-256. The whole expected block is built and compared; the padding is never parsed."""
    try:
        n, e = int(policy["n"], 16), policy["e"]
        size = (n.bit_length() + 7) // 8
        raw = base64.b64decode(sig, validate=True)
        s = int.from_bytes(raw, "big")
        digest = SHA256_PREFIX + hashlib.sha256(payload.encode("utf-8")).digest()
    except (TypeError, ValueError, AttributeError):
        return False
    if len(raw) != size or s >= n or size < len(digest) + 11:
        return False
    expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    return pow(s, e, n).to_bytes(size, "big") == expected


def signed_body(policy: dict, message) -> dict | None:
    """The payload of a {"payload", "sig"} message, only if the service signed it."""
    if not isinstance(message, dict) or not verify(policy, message.get("payload"), message.get("sig")):
        return None
    try:
        body = json.loads(message["payload"])
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _epoch(text) -> float | None:
    try:
        when = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()


def token_body(policy: dict, message, pc: str) -> dict | None:
    """An activation token for this PC. Only an answer the service labelled "activation" counts as one."""
    body = signed_body(policy, message)
    if (body is None or body.get("kind") != "activation" or body.get("v") != 1 or body.get("pc") != pc
            or not isinstance(body.get("invite"), str) or _epoch(body.get("at")) is None):
        return None
    return body


def check_body(policy: dict, message, token: dict) -> dict | None:
    """A signed check reply about this PC and this invite."""
    body = signed_body(policy, message)
    if (body is None or body.get("v") != 1 or body.get("kind") != "check" or body.get("pc") != token["pc"]
            or body.get("invite") != token["invite"]):
        return None
    return body


# ---------------------------------------------------------------- the activation file

def default_data_dir(folder: Path) -> Path:
    return Path(os.environ.get("RELAY_DATA_DIR") or (folder / "data"))


# One-byte non-blocking file lock: msvcrt on Windows (as before), fcntl.flock elsewhere. Kept in this file because the
# activation tests and the pack copy activation.py on its own. try_lock raises OSError at once if the lock is held.
if sys.platform == "win32":
    import msvcrt

    def try_lock(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def unlock(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def try_lock(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def unlock(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def _lock(data: Path):
    """One writer at a time, across processes and threads. Windows frees the lock if a process dies."""
    with open(data / LOCK_NAME, "a+b") as handle:
        handle.seek(0)
        for attempt in range(200):
            try:
                try_lock(handle)
                break
            except OSError:
                if attempt == 199:
                    raise
                time.sleep(0.01)
        try:
            yield
        finally:
            unlock(handle)


def _read(data: Path) -> dict | None:
    for _ in range(10):
        try:
            record = json.loads((data / RECEIPT_NAME).read_text(encoding="utf-8"))
        except PermissionError:      # another process is swapping the file this very moment
            time.sleep(0.02)
            continue
        except (OSError, ValueError):
            return None
        return record if isinstance(record, dict) else None
    return None


def _write(data: Path, record: dict) -> None:
    temp = data / (RECEIPT_NAME + ".tmp")
    temp.write_text(json.dumps(record), encoding="utf-8")
    for _ in range(100):
        try:
            os.replace(temp, data / RECEIPT_NAME)
            return
        except PermissionError:      # a reader has it open
            time.sleep(0.02)
    os.replace(temp, data / RECEIPT_NAME)


def _change(data: Path, edit) -> bool:
    """Read, edit and save under the lock, so that no writer undoes another one (a cancel above all)."""
    with _lock(data):
        record = _read(data)
        if record is None or not edit(record):
            return False
        _write(data, record)
        return True


# ---------------------------------------------------------------- is Relay allowed to run?

def _is_time(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _evaluate(policy: dict, record: dict, pc: str, now: float) -> str:
    token = token_body(policy, record, pc)
    if token is None:
        return "not_activated"
    if "cancelled" in record:
        return "cancelled"
    proofs = [_epoch(token["at"])]
    reply = check_body(policy, record.get("proof"), token)
    if reply and reply.get("state") == "active":
        proofs.append(_epoch(reply.get("at")))
    usable = [at for at in proofs if at is not None and at <= now + FUTURE_SLACK_S]
    if not usable or now - max(usable) > LEASE_S:
        return "lapsed"
    seen = record.get("seen")
    if _is_time(seen) and now < seen - FUTURE_SLACK_S:     # the clock was turned back
        return "lapsed"
    return "ok"


def _remember_time(data: Path, record: dict, now: float) -> None:
    """Keep the latest time seen (it only moves forward here; a successful check resets it)."""
    seen = record.get("seen")
    if _is_time(seen) and now <= seen + SEEN_STEP_S:
        return

    def edit(current):
        if _is_time(current.get("seen")) and now <= current["seen"]:
            return False
        current["seen"] = now
        return True

    with contextlib.suppress(OSError):
        _change(data, edit)


def _look(folder: Path, data: Path) -> tuple[str, dict | None]:
    """(state, record). Never touches the network. Anything unexpected means not activated (fail closed)."""
    if not os.path.lexists(folder / POLICY_NAME):
        return "off", None
    try:
        policy = read_policy(folder)
        record = _read(data)
        if record is None:
            return "not_activated", None
        now = clock()
        state = _evaluate(policy, record, pc_id(), now)
    except Exception:
        return "not_activated", None
    if state in ("ok", "lapsed"):
        _remember_time(data, record, now)
    return state, record


def _places(folder, data) -> tuple[Path, Path]:
    folder = Path(folder or HERE)
    return folder, Path(data or default_data_dir(folder))


def status(folder=None, data=None) -> str:
    """off (no policy file: no check at all), ok, not_activated, cancelled or lapsed."""
    return _look(*_places(folder, data))[0]


def proof(folder=None, data=None) -> dict | None:
    """This PC's signed activation token, {"payload", "sig"}, only while access stands (state ok); otherwise None.
    shared_learning.py sends it, to the learning Worker alone, as the proof that this is a real Relay PC. It holds the
    invite id and the hash of the Windows ID, never the PIN. Never touches the network."""
    state, record = _look(*_places(folder, data))
    if state != "ok" or record is None:
        return None
    return {"payload": record["payload"], "sig": record["sig"]}


def activated_at(folder=None, data=None) -> float | None:
    """When this PC was activated (epoch seconds): the time in the signed activation token. None without a valid token
    for this PC. A new PIN gives a new token, so this is the time of the latest activation. Never touches the network."""
    folder, data = _places(folder, data)
    try:
        token = token_body(read_policy(folder), _read(data), pc_id())
        return _epoch(token["at"]) if token else None
    except Exception:
        return None


def message_for(state: str, folder: Path) -> str:
    command = f'"{folder / ACTIVATE_CMD}"'
    if state == "cancelled":
        return ("Relay access for this PC has been cancelled, so Relay is switched off. Nothing of yours was "
                f"deleted. If you are given a new PIN, double-click {command} and type it.")
    if state == "lapsed":
        return (f"Relay could not confirm your access for {LEASE_DAYS} days, so it is switched off for now. Connect "
                "to the internet: Relay checks again by itself. If this stays, check this PC's date and time, or "
                f"double-click {command}.")
    return f"Relay is not activated on this PC. To activate it, double-click {command} and type your 6-digit PIN."


def block_message(folder=None, data=None, *, detached: bool = False) -> str | None:
    """The gate. None when Relay may run, otherwise why not and what to do. Ask it every time: it answers at once,
    and when a check is due it starts one behind the caller's back (detached=True: in its own process, for a
    caller that is about to exit)."""
    folder, data = _places(folder, data)
    state, record = _look(folder, data)
    if state == "off":
        return None
    if record is not None and _due(state, record, clock()) and _claim(state, data):
        with contextlib.suppress(Exception):
            start_check(folder, data, detached)
    return None if state == "ok" else message_for(state, folder)


# ---------------------------------------------------------------- the check

def _recent(then, now: float, within: float) -> bool:
    return _is_time(then) and abs(now - then) < within     # abs: a clock turned back must not stop the checks


def _due(state: str, record: dict, now: float) -> bool:
    if state not in ("ok", "lapsed"):
        return False
    lapsed = state == "lapsed"
    if _recent(record.get("tried_at"), now, LAPSED_RETRY_S if lapsed else CHECK_RETRY_S):
        return False
    return lapsed or not _recent(record.get("ok_at"), now, CHECK_EVERY_S)


def _claim(state: str, data: Path) -> bool:
    """Note the attempt first, so calls that arrive together start one check, not many."""
    def edit(record):
        now = clock()
        if "cancelled" in record or not _due(state, record, now):
            return False
        record["tried_at"] = now
        return True

    try:
        return _change(data, edit)
    except OSError:
        return False


def start_check(folder: Path, data: Path, detached: bool) -> None:
    if not detached:
        threading.Thread(target=run_check, args=(folder, data), name="relay-access-check", daemon=True).start()
        return
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe") if sys.platform == "win32" else python   # off Windows: sys.executable
    quiet = subprocess.DEVNULL     # none of the caller's pipes: whoever waits for the hook must not wait for this
    subprocess.Popen(
        [str(windowless if windowless.is_file() else python), "-I", str(folder / "activation.py"), "--check",
         "--data", str(data)],
        stdin=quiet, stdout=quiet, stderr=quiet, close_fds=True, cwd=str(folder),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


def _post(url: str, body: dict, timeout: float):
    request = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "Relay-Activate/1"})
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        return reply.read(MAX_REPLY)


def run_check(folder=None, data=None, timeout: float = CHECK_TIMEOUT_S) -> None:
    """Ask the service once. Only a signed answer to this very question changes anything: "active" renews and
    "cancelled" blocks. Everything else is ignored. Never raises."""
    folder, data = _places(folder, data)
    if not os.path.lexists(folder / POLICY_NAME):
        return
    try:
        policy = read_policy(folder)
        record = _read(data)
        if record is None or "cancelled" in record:        # cancelled stays until a new PIN: nothing to ask
            return
        token = token_body(policy, record, pc_id())
        if token is None:
            return
        nonce = secrets.token_hex(16)
        # a Mac also says so, so the newest-version answer is about the Mac pack (rule 208); Windows sends what it always did
        mac = {"platform": "mac"} if sys.platform == "darwin" else {}
        answer = json.loads(_post(check_url(policy), {"invite": token["invite"], "pc": token["pc"], "nonce": nonce, **mac},
                                  timeout))
        body = check_body(policy, answer, token)
        if body is None or body.get("nonce") != nonce:
            return
        reply = {"payload": answer["payload"], "sig": answer["sig"]}

        def edit(current):
            if current.get("payload") != record["payload"] or "cancelled" in current:
                return False                                # activated again meanwhile, or already cancelled
            now = clock()
            at = _epoch(body.get("at"))
            if body.get("state") == "cancelled":            # the random number proves it is fresh, whatever its date
                current["cancelled"] = reply
            elif body.get("state") == "active" and at is not None and at <= now + FUTURE_SLACK_S:
                current.update(proof=reply, ok_at=now, seen=now)
            else:
                return False
            return True

        _change(data, edit)
    except urllib.error.HTTPError as err:
        err.close()
    except Exception:       # no network, a damaged answer, a busy file: neither renew nor block
        pass


def refresh_if_lapsed(folder=None, data=None) -> None:
    """For a command somebody is waiting on: after a lapse, one quick check before saying no."""
    if status(folder, data) == "lapsed":
        run_check(folder, data, SHORT_TIMEOUT_S)


# ---------------------------------------------------------------- activating

def _plain(words) -> str:
    """The service's own message, made safe to print."""
    if not isinstance(words, str):
        return ""
    return " ".join("".join(c if c.isprintable() else " " for c in words).split())[:300]


def _ask_to_activate(policy: dict, pin: str, pc: str):
    try:
        raw = _post(policy["url"], {"pin": pin, "pc": pc}, TIMEOUT_S)
    except urllib.error.HTTPError as err:
        try:
            words = _plain(json.loads(err.read(MAX_REPLY)).get("error"))
        except (ValueError, AttributeError, OSError, http.client.HTTPException):
            words = ""
        err.close()
        raise ActivationError(words or "The activation service is not ready. Try again later, or tell the person "
                                       "who invited you.", retry=err.code == 403) from None
    except (OSError, http.client.HTTPException):
        raise ActivationError("Could not reach the activation service. Check your internet connection and try "
                              "again.") from None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def activate(pin: str, folder=None, data=None) -> None:
    """Send the PIN once, check the signed answer and save it in place of any older record (a cancelled one
    included). Nothing is written unless the answer checks out."""
    folder, data = _places(folder, data)
    if not re.fullmatch(r"[0-9]{6}", pin):
        raise ActivationError("A PIN is exactly 6 digits. Nothing was sent.", retry=True)
    try:
        policy = read_policy(folder)
    except (OSError, ValueError):
        raise ActivationError("This copy of Relay has a damaged activation file. Ask the person who invited you "
                              "for a fresh download.") from None
    try:
        pc = pc_id()
    except (OSError, ImportError):
        raise ActivationError("Windows did not give an ID for this PC, so Relay cannot be activated.") from None
    answer = _ask_to_activate(policy, pin, pc)
    if token_body(policy, answer, pc) is None:
        raise ActivationError("The activation service sent an answer that does not check out, so nothing was saved. "
                              "Tell the person who invited you.")
    now = clock()
    try:
        data.mkdir(parents=True, exist_ok=True)
        with _lock(data):
            _write(data, {"payload": answer["payload"], "sig": answer["sig"], "seen": now, "ok_at": now,
                          "tried_at": now})
    except OSError as err:
        raise ActivationError(f"The activation could not be saved in {data}: {err.strerror}") from None


# ---------------------------------------------------------------- the command

NOTICE = (
    "Once activated, Relay checks with the invite server about once an hour while you use it.",
    "It sends only your invite id, a scrambled ID of this PC and a random number.",
    "The person who invited you can switch your access off.",
    f"If Relay cannot check for {LEASE_DAYS} days (for example with no internet), it switches off until it can.",
)


def _say(text: str) -> None:
    # a console that cannot show a character must not crash the installer
    encoding = sys.stdout.encoding or "ascii"
    print("  " + text.encode(encoding, "replace").decode(encoding), flush=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="activation.py", description="Activate Relay on this PC with your PIN.",
                                 allow_abbrev=False)
    ap.add_argument("--data", default=None, help="Relay's data folder (default: data next to this file)")
    ap.add_argument("--check", action="store_true", help="check access once, quietly (Relay runs this itself)")
    args = ap.parse_args(argv)
    folder, data = _places(HERE, args.data)
    if args.check:
        run_check(folder, data)
        return 0
    if not os.path.lexists(folder / POLICY_NAME):
        _say("This copy of Relay needs no activation.")
        return 0
    for line in NOTICE:
        _say(line)
    state = status(folder, data)
    if state in ("ok", "lapsed"):
        run_check(folder, data, SHORT_TIMEOUT_S)        # a person is here: get a fresh answer
        state = status(folder, data)
    if state == "ok":
        _say("Relay is already activated on this PC. No PIN needed.")
        return 0
    if state == "cancelled":
        _say("Relay access for this PC was cancelled. If you were given a new PIN, type it now.")
    elif state == "lapsed":
        _say("Relay could not confirm your access. Check your internet connection and this PC's date and time.")
    _say("Use your 6-digit PIN (a new install: the same PIN you downloaded Relay with).")
    for left in range(TRIES - 1, -1, -1):
        _say("Type your 6-digit PIN, then press Enter:")
        try:
            pin = input("  > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            _say("No PIN was typed.")
            return 1
        try:
            activate(pin, folder, data)
        except ActivationError as err:
            _say(str(err))
            if not err.retry or not left:
                return 1
            continue
        _say("Relay is now activated on this PC.")
        if status(folder, data) != "ok":
            _say("But this PC's date and time look wrong. Set them right and Relay will confirm itself.")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
