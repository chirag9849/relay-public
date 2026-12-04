"""The owner's remote switch for learning (28 Nov 2026): off on his website turns learning off on every PC.

GET <invite service>/learning is public and answers in the same signed {payload, sig} envelope as activation, with
payload {"kind": "learning", "state": "on" | "off", "changed": ms, "at": ms}. Only an answer signed with the invite
service's key, labelled "learning" and no older than the stored one is kept. The default is on, and the last good
answer stays when the service cannot be reached.

"off" stops judge queueing and checks (outcome reviews and the stats page's own comparisons too), retraining and
shared_learning's sync. Routing does not read this switch. For spending money the default is not enough: the judge
buys nothing until one signed answer has been stored (answered).

is_on() only reads data/learning_switch.json. refresh() is the only network call: the judge Worker calls it in its own
thread, and it asks at most once an hour. A friend's PC takes the key and the address from activation_policy.json;
the owner's copy has no such file and reads relay-pack/activation_public.json. Python standard library only.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urljoin

import activation
import budget

if sys.platform == "darwin":   # python.org Python has no CA bundle: use the one the installer exported (no-op elsewhere)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import macos_ssl
        macos_ssl.ensure_ca()
    except Exception:
        pass


HERE = Path(__file__).resolve().parent
KEY_FILE = HERE.parent / "relay-pack" / "activation_public.json"      # the owner's copy
URL = "https://relay-invite.example.invalid/learning"
STATE_NAME = "learning_switch.json"
EVERY_S = 3600
TIMEOUT_S = 10
MAX_REPLY = 16 * 1024
USER_AGENT = "relay-learning-switch/1"     # Cloudflare refuses the default Python-urllib one


def _path(data_dir) -> Path:
    return Path(data_dir if data_dir is not None else budget.data_dir()) / STATE_NAME


def _stored(data_dir) -> dict:
    try:
        got = json.loads(_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _save(data_dir, state: dict) -> None:
    p = _path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, p)


def is_on(data_dir=None) -> bool:
    return _stored(data_dir).get("state") != "off"


def answered(data_dir=None) -> bool:
    """True once a signed answer has been stored. Only the judge asks: it spends nothing before that."""
    return _stored(data_dir).get("state") in ("on", "off")


def _source(folder: Path) -> tuple[dict, str] | None:
    """(public key, address), or None without a usable key."""
    try:
        if (folder / activation.POLICY_NAME).exists():
            policy = activation.read_policy(folder)
            return policy, urljoin(policy["url"], "learning")
        key = json.loads(KEY_FILE.read_text(encoding="utf-8"))
        return activation.check_policy({**key, "url": URL}), URL
    except (OSError, ValueError, TypeError):
        return None


def _number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def refresh(data_dir=None, now: float | None = None, urlopen=None, folder: Path = HERE) -> bool:
    """Ask the service when the last try is an hour old. Returns is_on(); never raises."""
    try:
        if urlopen is None and (os.environ.get("RELAY_NO_SMART") or os.environ.get("RELAY_NO_SHARED")):
            return is_on(data_dir)                      # test runs never reach the real service
        now = time.time() if now is None else now
        state = _stored(data_dir)
        tried = state.get("tried")
        if _number(tried) and 0 <= now - tried < EVERY_S:
            return is_on(data_dir)
        source = _source(Path(folder))
        if source is None:
            return is_on(data_dir)
        state["tried"] = now
        _save(data_dir, state)                          # first, so a failure also waits an hour
        policy, url = source
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with (urlopen or urllib.request.urlopen)(req, timeout=TIMEOUT_S) as r:
            message = json.loads(r.read(MAX_REPLY).decode("utf-8"))
        body = activation.signed_body(policy, message)
        if (body is None or body.get("kind") != "learning" or body.get("state") not in ("on", "off")
                or not _number(body.get("at")) or not _number(body.get("changed"))):
            return is_on(data_dir)
        if _number(state.get("at")) and body["at"] < state["at"]:
            return is_on(data_dir)                      # an old answer sent again
        _save(data_dir, {"state": body["state"], "changed": body["changed"], "at": body["at"], "tried": now,
                         "messages": _messages_field(body.get("messages"))})
    except Exception:                                   # unreachable or unreadable: the last good value stays
        pass
    return is_on(data_dir)


def _messages_field(m) -> dict:
    """The answer's "messages" field, checked. Missing or malformed is stored as off. Since 30 Nov 2026 the service sends
    no "ends" (the switch stays on until the owner turns it off); Relay 4.12 needs "ends" and so reads that as off."""
    if isinstance(m, dict) and m.get("state") in ("on", "off") and _number(m.get("changed")):
        return {"state": m["state"], "changed": m["changed"]}
    return {"state": "off", "changed": 0}


def messages(data_dir=None, now: float | None = None) -> dict | None:
    """{"epoch": changed} while the owner's message-sharing switch is on: the last signed answer says on and is
    under 24 hours old (and not more than 10 minutes in the future). There is no end time. Else None."""
    try:
        state = _stored(data_dir)
        m = state.get("messages")
        at = state.get("at")
        if not (isinstance(m, dict) and m.get("state") == "on" and _number(at)
                and _number(m.get("changed"))):
            return None
        now_ms = (time.time() if now is None else now) * 1000
        if not -10 * 60_000 <= now_ms - at < 24 * 3600_000:
            return None
        return {"epoch": m["changed"]}
    except Exception:
        return None
