"""What is left of message sharing (4.12 to 5.2; friends' PCs only). Pure standard library.

Relay sends nobody's messages any more. A friend who shared some earlier can still have them deleted:
`python message_share.py`, which "Message Sharing.cmd" runs. shared_learning.tick() removes the queue of unsent
texts an older version may have left on the PC.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

if sys.platform == "darwin":   # python.org Python has no CA bundle: use the one the installer exported (no-op elsewhere)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import macos_ssl
        macos_ssl.ensure_ca()
    except Exception:
        pass


HERE = Path(__file__).resolve().parent
QUEUE_NAME = "share_queue.jsonl"    # unsent texts an older version kept
TIMEOUT = 5


def _post(sl, path: str, payload: dict):
    """The HTTP status (200 ok), or 0 when the service could not be reached. Never raises."""
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8", "replace")
    req = urllib.request.Request(sl._endpoint().rstrip("/") + path, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": _agent()})
    try:
        with sl._urlopen(req, timeout=TIMEOUT) as resp:
            resp.read(1_000_000)
            return 200
    except urllib.error.HTTPError as err:
        err.close()
        return err.code
    except Exception:
        return 0


def _agent() -> str:
    try:
        import shared_learning
        return "relay-message-share/" + shared_learning.VERSION
    except Exception:
        return "relay-message-share/2"


def forget(sl) -> str:
    """Ask the service to delete everything this PC sent. Returns "deleted" or "not_reached"."""
    try:
        (Path(sl.data_dir) / QUEUE_NAME).unlink(missing_ok=True)
    except OSError:
        pass
    proof = sl._proof()
    if not proof or not sl.enabled:
        return "not_reached"
    return "deleted" if _post(sl, "/v1/messages/forget", {"proof": proof}) == 200 else "not_reached"


def main(argv=None, input_fn=input, out=print, sl=None) -> int:
    """The "Message Sharing" window."""
    if sl is None:
        import budget
        import shared_learning
        try:
            import config_file                   # config.json with config.local.json over it, as the server reads it
            cfg = config_file.load(HERE, strict=False).get("shared") or {}
        except (OSError, ValueError):
            cfg = {}
        sl = shared_learning.SharedLearning({"shared": cfg}, data_dir=budget.data_dir())
    out("")
    out("  Message Sharing")
    if not sl._proof():
        out("  Message sharing does not apply on this PC.")
        out("")
        return 0
    out("  Message sharing has ended. Relay sends your messages to nobody for this.")
    out("")
    out("  Type stop to delete what this PC sent earlier. Anything else closes this window.")
    if input_fn("  > ").strip().lower() == "stop":
        out("  " + ("What was sent has been deleted." if forget(sl) == "deleted" else
                    "Relay could not reach the service to delete what was sent. Run this again later to try once more."))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    raise SystemExit(main(sys.argv[1:]))
