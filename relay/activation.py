"""One-PC activation, and the owner's kill switch, for the copy of Relay that friends get.

All of it is on only when activation_policy.json (a public key and the activation address) sits next to this
file. build_pack.py writes that file into the pack only; without it nothing here does or sends anything.

Activating sends two things, once: the PIN (8 characters shown XXXX-XXXX; one given before 4 Dec 2026 has 6
digits) and a SHA-256 hash of this PC's Windows ID. The answer is a signed token. After that, about once an hour while Relay is in use, /check sends the invite id from the token,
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

# The "this is a friend copy" fact (4 Dec 2026, audit M3). His own copy and the public edition keep None. build_pack.py
# writes the pack's policy here, in every friend pack (Windows and Mac), as a Python literal. A friend copy then cannot
# switch the check off by deleting activation_policy.json: a missing or changed policy file means "not activated"
# (fail closed), and Activate-Relay puts the file back from this copy. Removing it means editing Python.
PACKED_POLICY = None
PACK_VERSION_NAME = "pack_version.json"    # written by build_pack.py into every pack (updater.VERSION_FILE)
EDITION_NAME = "edition.json"              # the public edition's mark


class ActivationError(Exception):
    """The message is plain words for the person. retry: typing the PIN again may help. offline: the service was never
    reached, so the PIN was not judged and can be sent again."""

    def __init__(self, message: str, retry: bool = False, offline: bool = False):
        super().__init__(message)
        self.retry = retry
        self.offline = offline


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
    policy = check_policy(json.loads((folder / POLICY_NAME).read_text(encoding="utf-8")))
    if PACKED_POLICY is not None and policy != PACKED_POLICY:
        raise ValueError("the activation file differs from the one this pack was built with")
    return policy


def _json_file(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def is_friend_copy(folder=None) -> bool:
    """True for a copy from a friend pack, whether or not its activation_policy.json is still there. Two marks, either
    is enough: the policy built into this file (PACKED_POLICY), or the pack's pack_version.json with a build stamp and
    no public-edition mark. His own copy has neither (no pack_version.json at all); the public edition says so."""
    if PACKED_POLICY is not None:
        return True
    folder = Path(folder or HERE)
    info = _json_file(folder / PACK_VERSION_NAME)
    if info is None or not re.fullmatch(r"\d{8}\.\d{6}", str(info.get("version") or "")):
        return False
    if info.get("edition") == "public" or (_json_file(folder / EDITION_NAME) or {}).get("edition") == "public":
        return False
    return True


def _needs_policy(folder: Path) -> bool:
    """Is the activation check on here? Yes where the policy file is, and in every friend copy (fail closed)."""
    return os.path.lexists(folder / POLICY_NAME) or is_friend_copy(folder)


def repair_policy(folder=None) -> bool:
    """Put back a missing or changed activation_policy.json from the copy built into this file. False when there is
    nothing to put back (no built-in copy) or it cannot be written."""
    if PACKED_POLICY is None:
        return False
    folder = Path(folder or HERE)
    try:
        read_policy(folder)
        return True
    except Exception:
        pass
    try:
        if os.path.lexists(folder / POLICY_NAME) and not (folder / POLICY_NAME).is_file():
            return False
        temp = folder / (POLICY_NAME + ".tmp")
        temp.write_text(json.dumps(PACKED_POLICY, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, folder / POLICY_NAME)
        read_policy(folder)
        return True
    except (OSError, ValueError):
        return False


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
    """(state, record). Never touches the network. Anything unexpected means not activated (fail closed). A friend
    copy without its policy file, or with a changed one, is not activated (read_policy raises)."""
    if not _needs_policy(folder):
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
    """off (his own copy or the public edition: no check at all), ok, not_activated, cancelled or lapsed."""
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


def _words(text: str) -> str:
    """The same sentences on a Mac, without the Windows words."""
    if sys.platform != "darwin":
        return text
    text = re.sub(r"\bPC\b", "Mac", text).replace("press Enter", "press Return")
    return text.replace("Windows did not", "macOS did not")


def message_for(state: str, folder: Path) -> str:
    # a Mac has no .cmd files: the friend runs the activation in Terminal
    how = (f'run this in Terminal: "{folder / "bin" / "relay-python"}" "{folder / "activation.py"}"'
           if sys.platform == "darwin" else f'double-click "{folder / ACTIVATE_CMD}"')
    return _words(_message(state, how))


def _message(state: str, how: str) -> str:
    if state == "cancelled":
        return ("Relay access for this PC has been cancelled, so Relay is switched off. Nothing of yours was "
                f"deleted. If you are given a new PIN, {how} and type it.")
    if state == "lapsed":
        return (f"Relay could not confirm your access for {LEASE_DAYS} days, so it is switched off for now. Connect "
                "to the internet: Relay checks again by itself. If this stays, check this PC's date and time, or "
                f"{how}.")
    return f"Relay is not activated on this PC. To activate it, {how} and type your PIN."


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
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            return reply.read(MAX_REPLY)
    except urllib.error.URLError as err:
        # A fresh Windows holds few root certificates and fetches the rest only when its own web code needs one;
        # Python checks against what is there, so the first call can fail (Suite Sandbox test, 2026-12-10). One
        # Windows web request fetches the root for good; then one more try. Anything else is raised as before.
        if not (sys.platform == "win32" and _cert_failed(err) and _fetch_root(url)):
            raise
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        return reply.read(MAX_REPLY)


def _cert_failed(err) -> bool:
    import ssl
    if isinstance(err, urllib.error.HTTPError):
        return False
    reason = getattr(err, "reason", err)
    return isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(err)


def https_origin(url) -> str | None:
    """https://host[:port]/ of a URL, or None for anything else (only a plain https address is passed on)."""
    try:
        parts = urlsplit(str(url))
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or not host or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host):
        return None
    return f"https://{host}:{port}/" if port else f"https://{host}/"


def _fetch_root(url, run=subprocess.run) -> bool:
    """Ask Windows to reach the site once, so it fetches a missing root certificate. True when it went through."""
    origin = https_origin(url)
    if origin is None:
        return False
    quoted = "'" + origin.replace("'", "''") + "'"
    try:
        done = run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                    "$ProgressPreference = 'SilentlyContinue'; "
                    f"try {{ $null = Invoke-WebRequest -UseBasicParsing -Method Head -TimeoutSec 20 -Uri {quoted}; 'ok' }} "
                    "catch { if ($_.Exception.Response) { 'ok' } else { 'no' } }"],
                   capture_output=True, text=True, timeout=40,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0 and (done.stdout or "").strip() == "ok"


def run_check(folder=None, data=None, timeout: float = CHECK_TIMEOUT_S) -> None:
    """Ask the service once. Only a signed answer to this very question changes anything: "active" renews and
    "cancelled" blocks. Everything else is ignored. Never raises."""
    folder, data = _places(folder, data)
    if not os.path.lexists(folder / POLICY_NAME):
        return
    try:
        policy = read_policy(folder)          # a changed file in a friend copy raises: nothing is asked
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
                              "again.", offline=True) from None
    try:
        return json.loads(raw)
    except ValueError:
        return None


PIN_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"     # the same as relay-pack/invite/pin.js
PIN_LENGTH = 8
# spaces, hyphens, other dashes and the invisible characters a paste can bring (pin.js PIN_SEPARATORS)
_PIN_SEPARATORS = re.compile(r"[\s\-\u2010-\u2015\u2212\u200b-\u200d\u2060\ufeff]")
_NEW_PIN = re.compile(f"[{PIN_ALPHABET}]{{{PIN_LENGTH}}}")
_OLD_PIN = re.compile("[0-9]{6}")
PIN_HOW = "Type the 8 characters of your PIN, like ABCD-2345 (a PIN given before 4 December has 6 digits)."


def read_pin(text: str) -> str:
    """The PIN as the service takes it: a new one as its 8 capitals, an old one as its 6 digits. Small letters,
    the hyphen and spaces are allowed. Anything else raises ActivationError (retry) before anything is sent."""
    if not isinstance(text, str) or len(text) > 64:
        raise ActivationError(PIN_HOW + " Nothing was sent.", retry=True)
    bare = _PIN_SEPARATORS.sub("", text).upper()
    if _NEW_PIN.fullmatch(bare) or _OLD_PIN.fullmatch(bare):
        return bare
    if not bare.isdigit() and re.search("[01IOL]", bare):
        raise ActivationError("A PIN never uses 0, O, 1, I or L. Check its characters. Nothing was sent.",
                              retry=True)
    raise ActivationError(PIN_HOW + " Nothing was sent.", retry=True)


def activate(pin: str, folder=None, data=None) -> None:
    """Send the PIN once, check the signed answer and save it in place of any older record (a cancelled one
    included). Nothing is written unless the answer checks out."""
    folder, data = _places(folder, data)
    pin = read_pin(pin)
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
    text = _words(text)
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
    if not _needs_policy(folder):
        _say("This copy of Relay needs no activation.")
        return 0
    try:
        read_policy(folder)
    except Exception:                       # a friend copy whose activation file is missing or changed
        if repair_policy(folder):
            _say("Relay's activation file was missing or changed. It has been put back.")
        else:
            _say("This copy of Relay has a missing or damaged activation file. Ask the person who invited you for a "
                 "fresh download.")
            return 1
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
    _say("Use your PIN (a new install: the same PIN you downloaded Relay with).")
    # The setup window (Relay-Setup.exe, through Install-Relay.ps1) asks with its own page: one "##relay " line per
    # question, the answer on standard input. The PIN is never written out.
    window, why = os.environ.get("RELAY_SETUP_UI") == "1", ""
    if window:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    for left in range(TRIES - 1, -1, -1):
        _say("Type your PIN (like ABCD-2345, or 6 digits for an older PIN), then press Enter:")
        if window:
            print("##relay " + json.dumps({"t": "ask", "id": "pin", "kind": "text", "prompt": "Type your PIN",
                                           "data": {"error": why, "tries_left": left + 1}}), flush=True)
        try:
            pin = input("" if window else "  > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            _say("No PIN was typed.")
            return 1
        try:
            activate(pin, folder, data)
        except ActivationError as err:
            why = str(err)
            _say(why)
            if not (err.retry or err.offline) or not left:
                return 1
            continue
        _say("Relay is now activated on this PC.")
        if status(folder, data) != "ok":
            _say("But this PC's date and time look wrong. Set them right and Relay will confirm itself.")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
