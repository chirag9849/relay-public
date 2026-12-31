"""One-click updates for the copy of Relay that friends get (the pack version only).

Two jobs, both on only where activation_policy.json sits next to this file (see activation.py):

  notice()       the one line "Relay update available ...", from the hourly signed check answer that activation.py
                 already stores. It reads a file and sends nothing.
  status()       what the Relay window shows (relaypp): the installed version, and the newer one if there is one. It asks
                 the invite service first, the same question as the hourly check.
  run_update()   Update in the Relay window, or Update-Relay.cmd: ask the invite service for the newest pack with this PC's invite (no new
                 PIN; a cancelled invite is refused), check the owner's signature and the checksum, unpack it in a
                 temporary folder and run its installer over this copy. Settings and data are kept.

Nothing from the network is run before it is verified. The owner signs each pack on his own PC with the private key
(sign_pack.py). This file only holds the public key (activation_policy.json), so the invite service alone cannot make
Relay run new code: a pack whose signature does not check out, or whose checksum differs, is thrown away.

Standard library only; it loads activation.py from this folder, so it also runs with python -I.

    python -I updater.py [--again]     update now (--again: install even if this is already the newest)
    python -I updater.py --status      one JSON line for the Relay window; changes nothing
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import hmac
import http.client
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urljoin

if sys.platform == "darwin":   # python.org Python has no CA bundle: use the one the installer exported (no-op elsewhere)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import macos_ssl
        macos_ssl.ensure_ca()
    except Exception:
        pass


HERE = Path(__file__).resolve().parent
VERSION_FILE = "pack_version.json"
NOTICE_FILE = "update_notice.json"
LOCK_FILE = "update.lock"
NOTES_FILE = "update_notes.json"                    # what the version just installed brought (update_notice.py)
UPDATE_CMD = "Update-Relay.cmd"
VERSION_RE = re.compile(r"\d{8}\.\d{6}")           # a build stamp, day then time: a later one sorts later
LABEL_RE = re.compile(r"\d{1,3}\.\d{1,3}")         # the version people see ("1.2"): shown only, never compared
SHA_RE = re.compile(r"[0-9a-f]{64}")
MAX_REPLY = 4 * 1024 * 1024                         # the pack is at most 1.5 MB of base64
MAX_UNPACKED = 80 * 1024 * 1024
MAX_FILES = 2000
MAX_NOTES = 900
TIMEOUT_S = 120
LOCK_STALE_S = 30 * 60
NOTICE_EVERY_S = 24 * 3600                          # say "update available" at most once a day, unless a newer one comes
PACK_ROOT = "RelayPack"
# rule 208: a Mac asks for the Mac pack (top folder RelayPack-mac, installer install.sh). Windows sends no platform field,
# so its requests stay exactly as before; the service reads a missing field as windows.
PLATFORM = "mac" if sys.platform == "darwin" else "windows"
MAC_PACK_ROOT = "RelayPack-mac"


def pack_root(platform: str | None = None) -> str:
    return MAC_PACK_ROOT if (platform or PLATFORM) == "mac" else PACK_ROOT


def _platform_fields(platform: str | None = None) -> dict:
    return {"platform": "mac"} if (platform or PLATFORM) == "mac" else {}


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"_relay_{name}_for_updater", HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


activation = _load("activation")
clock = time.time                                   # tests move it


class UpdateError(Exception):
    """The message is plain words for the person."""


# ---------------------------------------------------------------- versions

def valid_version(text) -> bool:
    return isinstance(text, str) and VERSION_RE.fullmatch(text) is not None


def shown(version, label) -> str:
    """What a person is told: the label when there is a good one, else the stamp."""
    return label if isinstance(label, str) and LABEL_RE.fullmatch(label) else version


def _installed(folder=None) -> dict:
    try:
        info = json.loads((Path(folder or HERE) / VERSION_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return info if isinstance(info, dict) else {}


def local_version(folder=None) -> str:
    """The build stamp of the installed pack, or "" when there is none (a pack from before updates existed)."""
    version = _installed(folder).get("version")
    return version if valid_version(version) else ""


def is_newer(latest, installed) -> bool:
    """A valid latest stamp that is later than the installed one (or when nothing is installed with a stamp)."""
    return valid_version(latest) and (not valid_version(installed) or latest > installed)


def plain_lines(text, most: int = 3, width: int = 200) -> list:
    """Up to three "what's new" lines that are fit to show or to put in a notification: plain characters, short."""
    lines = text.split("\n") if isinstance(text, str) else text if isinstance(text, list) else []
    out = []
    for line in lines:
        line = " ".join(re.sub(r"[^\w .,:;!?()'/+%&-]", " ", str(line)).split()).lstrip("- ")
        if line:
            out.append(line if len(line) <= width else line[:width - 3].rsplit(" ", 1)[0] + "...")
    return out[:most]


# ---------------------------------------------------------------- the notice

def offered_pack(folder=None, data=None) -> dict:
    """The newest pack ({"version", and "label" if it has one}) named by the last signed check answer for this PC,
    or {}. Reads files only."""
    folder, data = activation._places(folder, data)
    if not os.path.lexists(folder / activation.POLICY_NAME):
        return {}
    try:
        policy = activation.read_policy(folder)
        record = activation._read(data)
        if record is None or "cancelled" in record:
            return {}
        token = activation.token_body(policy, record, activation.pc_id())
        reply = activation.check_body(policy, record.get("proof"), token) if token else None
        pack = reply.get("pack") if reply and reply.get("state") == "active" else None
        return pack if isinstance(pack, dict) and valid_version(pack.get("version")) else {}
    except Exception:
        return {}


def notice(folder=None, data=None):
    """One plain line when a newer pack is out, else None."""
    folder, data = activation._places(folder, data)
    pack = offered_pack(folder, data)
    if not is_newer(pack.get("version"), local_version(folder)):
        return None
    if PLATFORM == "mac":
        return (f"Relay update available (version {shown(pack['version'], pack.get('label'))}). To update, open the Relay app "
                f"and choose Update Relay (or run: relay update). It takes about a minute and keeps your settings.")
    return (f"Relay update available (version {shown(pack['version'], pack.get('label'))}). To update, open Relay on your Desktop "
            f"and press Update "
            f"(or double-click {folder / UPDATE_CMD}). It takes about a minute and keeps your settings.")


def notice_once(folder=None, data=None, every_s: float = NOTICE_EVERY_S):
    """notice(), but only the first time for each newer version and then once a day, so it never nags."""
    folder, data = activation._places(folder, data)
    text = notice(folder, data)
    if text is None:
        return None
    version = offered_pack(folder, data).get("version")
    now = clock()
    path = Path(data) / NOTICE_FILE
    try:
        last = json.loads(path.read_text(encoding="utf-8"))
        if last.get("version") == version and abs(now - float(last.get("at", 0))) < every_s:
            return None
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    with contextlib.suppress(OSError):
        Path(data).mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": version, "at": now}), encoding="utf-8")
    return text


# ---------------------------------------------------------------- fetching and checking the pack

def fetch(policy: dict, token: dict, timeout: float = TIMEOUT_S, page: str = "update", progress=None):
    """Ask for the newest pack (or, page "extras", the owner's admin file). The service answers
    {manifest: {payload, sig}, pack: base64} to an activated PC."""
    request = urllib.request.Request(
        urljoin(policy["url"], page), data=json.dumps({"invite": token["invite"], "pc": token["pc"], **_platform_fields()}).encode("utf-8"),
        method="POST", headers={"Content-Type": "application/json", "User-Agent": "Relay-Update/1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            if progress is None:
                raw = reply.read(MAX_REPLY + 1)
            else:                        # in pieces, saying how far it is (percent)
                total, raw = int(reply.headers.get("Content-Length") or 0), b""
                while len(raw) <= MAX_REPLY and (piece := reply.read(8192)):
                    raw += piece
                    if total:
                        progress(min(len(raw) * 100 // total, 100))
    except urllib.error.HTTPError as err:
        try:
            words = activation._plain(json.loads(err.read(64 * 1024)).get("error"))
        except Exception:
            words = ""
        err.close()
        raise UpdateError(words or "The update service is not ready. Try again later.") from None
    except (OSError, http.client.HTTPException):   # the second: a download cut off half way
        raise UpdateError("Could not reach the update service. Check your internet connection and try again.") from None
    if len(raw) > MAX_REPLY:
        raise UpdateError("The update service sent something too big, so nothing was installed.")
    try:
        return json.loads(raw)
    except ValueError:
        raise UpdateError("The update service sent an answer that does not make sense, so nothing was installed.") from None


def verify_reply(policy: dict, reply, kind: str = "pack") -> tuple[dict, bytes]:
    """(the signed description, the pack's bytes), or UpdateError. Everything the owner's signature covers is
    checked here: that he signed it, that it is a pack, and that these very bytes are the ones he signed."""
    refused = "The update did not check out (it is not signed by the person who invited you), so nothing was installed."
    manifest = reply.get("manifest") if isinstance(reply, dict) else None
    body = activation.signed_body(policy, manifest)
    if (body is None or body.get("v") != 1 or body.get("kind") != kind or not valid_version(body.get("version"))
            or not isinstance(body.get("sha256"), str) or not SHA_RE.fullmatch(body["sha256"])
            or not isinstance(body.get("notes"), str) or len(body["notes"]) > MAX_NOTES):
        raise UpdateError(refused)
    if body.get("platform", "windows") != PLATFORM:   # a pack for the other system is never installed
        raise UpdateError("The update is for another kind of computer (Windows or Mac), so nothing was installed. "
                          "Tell the person who invited you.")
    try:
        packed = base64.b64decode(reply.get("pack"), validate=True)
    except (TypeError, ValueError):
        raise UpdateError(refused) from None
    if not hmac.compare_digest(hashlib.sha256(packed).hexdigest(), body["sha256"]):
        raise UpdateError("The download was damaged or changed on the way (its checksum is wrong), so nothing was "
                          "installed. Try again.")
    return body, packed


def unzip(packed: bytes, dest: Path, root_name: str) -> None:
    """Write the zip into dest, only if every name stays inside root_name and the sizes are sane. Files are written one
    by one, never with extractall."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(packed))
    except zipfile.BadZipFile:
        raise UpdateError("The update is not a valid zip file, so nothing was installed.") from None
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if not infos or len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED:
        raise UpdateError("The update has an odd shape (too many or too large files), so nothing was installed.")
    root = dest.resolve()
    for info in zf.infolist():
        name = info.filename
        parts = (name[:-1] if info.is_dir() else name).split("/")
        if (name.startswith("/") or "\\" in name or ":" in name or ".." in parts or parts[0] != root_name
                or any(p in ("", ".") or p != p.rstrip(". ") for p in parts)):
            raise UpdateError("The update has a file name that is not allowed, so nothing was installed.")
        target = (dest / name).resolve()
        if root not in target.parents and target != root:
            raise UpdateError("The update has a file name that is not allowed, so nothing was installed.")
        if info.is_dir():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)


def unpack(packed: bytes, dest: Path, version: str, platform: str | None = None) -> Path:
    """unzip() a pack and see that it is whole. Returns the RelayPack folder."""
    root_name = pack_root(platform)
    unzip(packed, dest, root_name)
    pack = dest / root_name
    installer = "install.sh" if root_name == MAC_PACK_ROOT else "Install-Relay.ps1"
    for need in (installer, "Relay/server.py", "Relay/activation.py", "Relay/activation_policy.json", "Relay/updater.py"):
        if not (pack / need).is_file():
            raise UpdateError(f"The update is missing {need}, so nothing was installed.")
    if local_version(pack / "Relay") != version:
        raise UpdateError("The update's own version does not match what was signed, so nothing was installed.")
    return pack


# ---------------------------------------------------------------- doing it

def run_installer(pack: Path, target: Path) -> int:
    """The pack's own installer, over this copy. No questions: the key and plugins are left as they are."""
    if PLATFORM == "mac":   # the key stays in the Keychain; the PIN record in data/ is kept, so no PIN is asked
        command = ["/bin/bash", str(pack / "install.sh"), "--target", str(target), "--yes", "--no-key", "--no-link"]
        return subprocess.run(command, cwd=str(pack), check=False).returncode
    ps1 = pack / "Install-Relay.ps1"
    command = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1), "-Target", str(target),
               "-PythonExe", sys.executable, "-SkipKey", "-NoPlugins", "-NoExtension"]
    return subprocess.run(command, cwd=str(pack), check=False).returncode


@contextlib.contextmanager
def _one_at_a_time(data: Path):
    path = Path(data) / LOCK_FILE
    Path(data).mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if clock() - path.stat().st_mtime < LOCK_STALE_S:
                    raise UpdateError("An update is already running. Wait for it to finish.") from None
                path.unlink()
            except OSError:
                pass
    else:
        raise UpdateError("An update is already running. Wait for it to finish.")
    os.close(handle)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            path.unlink()


def _say(text: str = "") -> None:
    encoding = sys.stdout.encoding or "ascii"       # a console that cannot show a character must not crash the update
    print(("  " + text if text else "").encode(encoding, "replace").decode(encoding), flush=True)


def run_update(folder=None, data=None, *, again: bool = False, say=_say, installer=run_installer,
               fetcher=fetch, timeout: float = TIMEOUT_S) -> int:
    """0 when Relay is now (or already was) on the newest version, 1 when nothing was changed or it did not finish."""
    folder, data = activation._places(folder, data)
    if not os.path.lexists(folder / activation.POLICY_NAME) and not activation.is_friend_copy(folder):
        say("This copy of Relay does not use the invite service, so there is nothing to update from here.")
        return 1
    activation.refresh_if_lapsed(folder, data)
    state = activation.status(folder, data)
    if state != "ok":
        say(activation.message_for(state, folder))
        return 1
    try:
        policy = activation.read_policy(folder)
        token = activation.token_body(policy, activation._read(data), activation.pc_id())
        if token is None:
            raise UpdateError("Relay is not activated on this PC, so it cannot update.")
        installed = local_version(folder)
        mine = shown(installed, _installed(folder).get("label"))
        say("Asking for the newest Relay" + (f" (you have version {mine})" if installed else "") + "...")
        body, packed = verify_reply(policy, fetcher(policy, token, timeout))
        version = body["version"]
        if not again and installed and not is_newer(version, installed):
            say(f"You already have the newest Relay (version {mine}). Nothing to do.")
            return 0
        name = shown(version, body.get("label"))
        say(f"Checked: version {name} is signed by the person who invited you and arrived intact.")
        # ignore_cleanup_errors: a program the installer started may still hold the folder; the update itself is done
        with _one_at_a_time(data), tempfile.TemporaryDirectory(prefix="relay-update-", ignore_cleanup_errors=True) as temp:
            pack = unpack(packed, Path(temp), version)
            say("Installing it over your current copy. Your settings and data are kept.")
            say()
            code = installer(pack, folder)
    except UpdateError as err:
        say(str(err))
        return 1
    say()
    if code != 0:
        say("The installer did not finish, so Relay may be half updated. Open Relay and press Update again. If it keeps "
            "failing, tell the person who invited you.")
        return 1
    with contextlib.suppress(OSError):
        Path(data).mkdir(parents=True, exist_ok=True)
        (Path(data) / NOTES_FILE).write_text(
            json.dumps({"version": version, "whats_new": plain_lines(body["notes"])}), encoding="utf-8")
    say(f"Relay is now on version {name}.")
    with contextlib.suppress(Exception):      # admin mode (rule 288): the new pack wrote over some extras
        note = _load("admin").refresh(folder, data)
        if note:
            say(note)
    lines = [line.strip() for line in body["notes"].split("\n") if line.strip()]
    if lines:
        say("What changed:")
        for line in lines:
            say("  " + line)
    # The browser extension: the installer's last lines said whether it reloaded itself (ext_version.py), and it showed
    # a message box with the steps when it did not (4 Dec 2026).
    return 0


def status(folder=None, data=None, timeout: float = activation.SHORT_TIMEOUT_S) -> dict:
    """For the Relay window. state: "off" where this copy does not update itself, else activation's word. newer: the
    version to update to, or "". asked: whether the service answered just now."""
    folder, data = activation._places(folder, data)
    info = _installed(folder)
    mine = local_version(folder)
    out = {"state": activation.status(folder, data), "version": shown(mine, info.get("label")), "newer": "", "asked": False}
    if out["state"] == "off":
        return out
    began = clock()
    activation.run_check(folder, data, timeout)
    out["state"] = activation.status(folder, data)
    record = activation._read(data) or {}
    out["asked"] = isinstance(record.get("ok_at"), (int, float)) and record["ok_at"] >= began
    pack = offered_pack(folder, data)
    if is_newer(pack.get("version"), mine):
        out["newer"] = shown(pack["version"], pack.get("label"))
    with contextlib.suppress(Exception):      # only on the PC whose invite is the owner's; nothing is added elsewhere
        admin = _load("admin").view(folder, data)
        if admin:
            out["admin"] = admin
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="updater.py", description="Update Relay to the newest version.", allow_abbrev=False)
    ap.add_argument("--data", default=None, help="Relay's data folder (default: data next to this file)")
    ap.add_argument("--again", action="store_true", help="install even when this is already the newest version")
    ap.add_argument("--status", action="store_true", help="print what is installed and what is newest, as JSON")
    args = ap.parse_args(argv)
    if args.status:
        print(json.dumps(status(HERE, args.data)))
        return 0
    return run_update(HERE, args.data, again=args.again)


if __name__ == "__main__":
    sys.exit(main())
