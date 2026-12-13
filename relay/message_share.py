"""Message sharing (Relay 4.12, changed 30 Nov 2026; friends' PCs only). Pure standard library.

While the owner's website switch is on, and after this PC's person was shown an information window (OK only, no question)
and closed it, Relay sends the owner the messages they send Claude, cut short, with the model Relay picked, so that the
picker can be improved. See the window text (INFO_TEXT). There is no end date: it goes on until the owner turns the switch
off ("Make private" on his site), and then everything sent is deleted on the service.

Who decides what:
 - The owner's website switch (learning_switch.messages): on, from a signed answer under 24 hours old.
 - This PC's person: data/message_share.json {"epoch": the switch's start time, "answer": "yes"|"no", "at": seconds}.
   "yes" means "was told": the window was shown and closed for that epoch (at = when). "no" means "stopped": the person
   chose stop in Message Sharing; it holds for every later switch-on (no window, nothing sent) until they choose start there.
   A new epoch (the owner turning it off and on again) shows the window again, unless stopped.
 - This PC must be a friend's PC (activation proof). The owner's PC never shows the window and never sends.
 - If the window cannot be shown, nothing is stored or sent, and it is tried again later.
Sent, at most 50 to a post (POST /v1/messages): Code messages (the 300 character excerpt in learning.db, rows after the window
was closed, at least two minutes old, not private, not sensitive) and chat turns (data/share_queue.jsonl, written by
chat_capture, at most 2,000 characters). Never Claude's replies, files or drafts. Each text is checked again just before sending.
Kept here: the last row id and counts (data/message_share_state.json), never text; the queue is emptied as items go.
403 from the service (switch off or another epoch) clears the queue and waits for the next signed answer.

`python message_share.py` shows the state and lets the person stop (and delete what was sent) or start again.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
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
CONSENT_NAME = "message_share.json"
STATE_NAME = "message_share_state.json"
QUEUE_NAME = "share_queue.jsonl"
BATCH = 50
MAX_POST_BYTES = 240_000        # a post (the service takes 262,144)
CODE_CHARS, CHAT_CHARS = 300, 2000
MIN_AGE_S = 120                 # a Code row is sent once its model and pick are filled in
MAX_CODE_ROWS = 300             # a round (the service takes 400 a day)
QUEUE_MAX = 500
TIMEOUT = 5
_TAG_RE = re.compile(r"^[a-z0-9_ .-]{1,40}$")
_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_QLOCK = threading.RLock()
_ASK_LOCK = threading.Lock()
_ASKING = False

INFO_TITLE = "Relay: your messages are shared"
INFO_TEXT = (
    "The person who gave you Relay reads the messages you send to Claude, to make Relay's picks better.\n\n"
    "What is sent: your messages (Code messages cut to 300 characters, chat messages to 2,000) and the "
    "model Relay picked. Only messages you send after you close this window are shared.\n\n"
    "Not sent: Claude's replies, your files, and messages where Relay spots private details "
    "(it can miss some).\n\n"
    "This goes on until that person turns it off, and then all of it is deleted. To stop now, and delete what "
    "was sent, open \"Message Sharing\" in the Relay folder. Relay works the same either way.")


# --------------------------------------------------------------------------- small files

def _dir(data_dir) -> Path:
    if data_dir is not None:
        return Path(data_dir)
    import budget
    return Path(budget.data_dir())


def _read(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(p: Path, value) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(value), encoding="utf-8")
    os.replace(tmp, p)


def consent(data_dir=None) -> dict | None:
    """The stored answer {"epoch", "answer", "at"} ("yes" = was told, "no" = stopped), or None."""
    d = _read(_dir(data_dir) / CONSENT_NAME)
    if d.get("answer") in ("yes", "no") and isinstance(d.get("epoch"), (int, float)):
        return d
    return None


def _store(data_dir, epoch, answer: str, now: float) -> None:
    _write(_dir(data_dir) / CONSENT_NAME, {"epoch": epoch, "answer": answer, "at": now})


def active(data_dir=None, now: float | None = None) -> bool:
    """The switch is on and this PC's person was told (window closed) for this very epoch, and has not stopped."""
    try:
        import learning_switch
        now = time.time() if now is None else now
        sw = learning_switch.messages(data_dir, now)
        c = consent(data_dir)
        return bool(sw and c and c["answer"] == "yes" and c["epoch"] == sw["epoch"])
    except Exception:
        return False


def _is_friend(data_dir, proof_fn=None):
    try:
        if proof_fn:
            return proof_fn()
        import activation
        return activation.proof(data=_dir(data_dir))
    except Exception:
        return None


# --------------------------------------------------------------------------- the box

def _message_box(text: str, title: str) -> bool:
    """A Windows information window with only OK. True once it was shown and closed; raises when it could not be shown."""
    if sys.platform == "darwin":
        try:
            done = subprocess.run(["osascript", "-e", "on run {t, h}", "-e",
                                   'display dialog t with title h buttons {"OK"} default button "OK" with icon note',
                                   "-e", "end run", text, title], capture_output=True, timeout=3600)
        except (OSError, subprocess.SubprocessError) as e:
            raise OSError("the window could not be shown") from e
        if done.returncode != 0:
            raise OSError("the window could not be shown")
        return True
    if sys.platform != "win32":
        raise OSError("no window on this system")
    import ctypes
    flags = 0x0 | 0x40 | 0x10000 | 0x40000             # MB_OK, information icon, foreground, topmost
    if ctypes.windll.user32.MessageBoxW(0, text, title, flags) == 0:
        raise OSError("the window could not be shown")
    return True


def _blocked(data_dir, now, paused_fn=None, game_fn=None) -> bool:
    try:
        import pause
        if (paused_fn or (lambda: pause.is_paused(now, data_dir)))():
            return True
    except Exception:
        pass
    try:
        if game_fn is not None:
            return bool(game_fn())
        import gaming
        return bool(gaming.game_running(_dir(data_dir) / "gaming.json"))
    except ImportError:
        return False                    # the friends' pack has no gaming module
    except Exception:
        return False


def maybe_ask(data_dir=None, now: float | None = None, proof_fn=None, box=None, paused_fn=None, game_fn=None,
              wait: bool = False) -> str:
    """Show the information window once for the current epoch (own daemon thread, never blocks the caller unless wait=True).
    Returns "asking", or why not: "owner", "off", "stopped", "answered", "paused", "busy"."""
    global _ASKING
    try:
        now = time.time() if now is None else now
        if not _is_friend(data_dir, proof_fn):
            return "owner"
        import learning_switch
        sw = learning_switch.messages(data_dir, now)
        if sw is None:
            return "off"
        c = consent(data_dir)
        if c and c["answer"] == "no":
            return "stopped"                    # the person stopped: no window and no sending until they start again
        if c and c["epoch"] == sw["epoch"]:
            return "answered"
        if _blocked(data_dir, now, paused_fn, game_fn):
            return "paused"
        with _ASK_LOCK:
            if _ASKING:
                return "busy"
            _ASKING = True

        def run():
            global _ASKING
            try:
                opened = time.monotonic()
                try:
                    shown = bool((box or _message_box)(INFO_TEXT, INFO_TITLE))
                except Exception:
                    return                      # not shown: nothing stored, tried again later
                if not shown:
                    return
                again = consent(data_dir)
                if again and again["answer"] == "no":
                    return                      # they stopped while the window was open
                _store(data_dir, sw["epoch"], "yes", now + round(time.monotonic() - opened, 1))     # when it was closed
            except Exception:
                pass
            finally:
                with _ASK_LOCK:
                    _ASKING = False

        t = threading.Thread(target=run, name="message-share-ask", daemon=True)
        t.start()
        if wait:
            t.join()
        return "asking"
    except Exception:
        return "off"


# --------------------------------------------------------------------------- what is sent

def _tag(v):
    s = str(v).strip().lower() if v is not None else ""
    return s if _TAG_RE.match(s) else None


def _item_id(*parts) -> str:
    return hashlib.sha256("\0".join(str(p) for p in parts).encode("utf-8", "replace")).hexdigest()[:32]


def _cut(text: str, n: int) -> str:
    """At most n characters as the service counts them (UTF-16, where an emoji is two)."""
    if len(text) * 2 <= n:
        return text
    return text.encode("utf-16-le", "replace")[:n * 2].decode("utf-16-le", "ignore")


def _batches(items: list):
    """Parts of at most BATCH messages that also fit one post."""
    part, size = [], 0
    for i in items:
        n = len(json.dumps(i, ensure_ascii=False).encode("utf-8", "replace")) + 100
        if part and (len(part) == BATCH or size + n > MAX_POST_BYTES):
            yield part
            part, size = [], 0
        part.append(i)
        size += n
    if part:
        yield part


def _shadow_picks(data_dir) -> dict:
    """{task id: {"10p": "sonnet", ...}} from picker_shadow, or {} when that module is missing or fails. Never raises."""
    try:
        import picker_shadow
        picks = picker_shadow.picks(data_dir)
        return picks if isinstance(picks, dict) else {}
    except Exception:
        return {}


def _others(picks: dict, task):
    """What the other pickers would have chosen, "10p:sonnet,17p:opus" (order 7p, 10p, 17p), or None."""
    try:
        got = picks.get(int(task))
        if not isinstance(got, dict):
            return None
        parts = []
        for name in ("7p", "10p", "17p"):
            v = str(got.get(name) or "").strip().lower()
            if v in ("haiku", "sonnet", "opus"):
                parts.append(name + ":" + v)
        return ",".join(parts[:2]) or None
    except Exception:
        return None


def queue_chat(data_dir, now: float, text: str, computed, shown, used, effort, category, surface: str,
               picker=None, task=None) -> bool:
    """Called by chat_capture for a turn it recorded. Queues it only while sharing is active. Never raises."""
    try:
        if not text or not active(data_dir, now) or not _is_friend(data_dir):
            return False
        item = {"id": _item_id("chat", surface, now, text[:200]), "at": int(now),
                "source": "web" if surface == "web" else "desktop", "text": _cut(text, CHAT_CHARS),
                "pick": _tag(computed), "shown": _tag(shown), "used": _tag(used),
                "effort": _tag(effort), "category": _tag(category), "picker": _tag(picker)}
        if task is not None:
            item["_task"] = task                          # never sent: only used to look up "others" at send time
        with _QLOCK:
            p = _dir(data_dir) / QUEUE_NAME
            lines = _queue_lines(p)[-(QUEUE_MAX - 1):]
            lines.append(json.dumps(item))
            _write_lines(p, lines)
        return True
    except Exception:
        return False


def _queue_lines(p: Path) -> list:
    try:
        return [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        return []


def _write_lines(p: Path, lines: list) -> None:
    if not lines:
        p.unlink(missing_ok=True)
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def _line_id(ln: str):
    try:
        return json.loads(ln).get("id")
    except (ValueError, AttributeError):
        return None


def _clear_queue(data_dir) -> None:
    with _QLOCK:
        try:
            (_dir(data_dir) / QUEUE_NAME).unlink(missing_ok=True)
        except OSError:
            pass


def _code_rows(db_path, last_id: int, since: float, upto: float, excluded) -> tuple[list, int]:
    """(items, highest row id looked at). Items carry "_row" (removed before sending)."""
    import judge
    if not Path(db_path).exists():
        return [], last_id
    con = sqlite3.connect(str(db_path), timeout=5)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(tasks)")}
        eff = "effort" if "effort" in cols else "NULL"
        rows = con.execute(
            f"SELECT id, ts, session, category, suggested, routed_to, model, prompt_excerpt, {eff}, sensitive "
            "FROM tasks WHERE source='claude-code' AND id > ? AND ts > ? AND ts <= ? ORDER BY id LIMIT ?",
            (last_id, since, upto, MAX_CODE_ROWS)).fetchall()
    finally:
        con.close()
    routes = [r for r in judge._read_lines(Path(db_path).parent / "v5_routes.jsonl") if isinstance(r, dict)]
    pickers = {r.get("task"): r.get("picker") for r in routes if r.get("first") is True}
    finals = {}                      # the last pick logged for the task: what was picked, not the first suggestion
    for r in routes:
        if r.get("surface") == "code" and judge.route_pick(r):
            finals[r.get("task")] = judge.route_pick(r)
    out, top = [], last_id
    for rid, ts, session, cat, sug, routed, model, text, effort, sens in rows:
        top = max(top, rid)
        text = _cut(str(text or ""), CODE_CHARS)
        if sens or not text.strip() or session in excluded or judge.PRIVATE_RE.search(text):
            continue
        out.append({"id": _item_id("code", rid), "at": int(ts), "source": "code", "text": text, "pick": _tag(finals.get(rid) or routed or sug),
                    "shown": _tag(routed), "used": _tag(model), "effort": _tag(effort), "category": _tag(cat),
                    "picker": _tag(pickers.get(rid)),
                    "_row": rid})
    return out, top


def _sensitive_checker():
    """A function text -> bool, or None when the privacy check cannot be loaded (then nothing is sent)."""
    try:
        import privacy
        terms = privacy.load_terms()
        return lambda t: privacy.is_sensitive(t, terms)
    except Exception:
        return None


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


def sync(sl, refresh_fn=None, ask_fn=None, sensitive_fn=None) -> dict:
    """Called by SharedLearning.tick(). Never raises. Returns {"status": ...}."""
    try:
        data = sl.data_dir
        now = sl.clock()
        if not sl.enabled or sl.cfg.get("messages") is False:
            _clear_queue(data)
            return {"status": "disabled"}
        if getattr(sl, "closed", False):               # learning.closed (rule 236): no learning, so no messages either
            _clear_queue(data)
            return {"status": "closed"}
        proof = sl._proof()
        if not proof:                                   # the owner's PC, or access not ok: never asks, never sends
            _clear_queue(data)
            return {"status": "no_proof"}
        import learning_switch
        try:
            (refresh_fn or learning_switch.refresh)(data)    # a friend PC learns the switch even when judging is idle
        except Exception:
            pass
        sw = learning_switch.messages(data, now)
        if sw is None:
            _clear_queue(data)
            return {"status": "off"}
        (ask_fn or maybe_ask)(data, now, lambda: proof)
        c = consent(data)
        if not (c and c["answer"] == "yes" and c["epoch"] == sw["epoch"]):
            _clear_queue(data)
            return {"status": "no_consent"}
        shared_state = sl._load_state()
        try:
            waited = now - float(shared_state.get("messages_attempt"))
        except (TypeError, ValueError):
            waited = None
        import shared_learning
        if waited is not None and 0 <= waited < shared_learning.SYNC_EVERY_MIN * 60:
            return {"status": "gated"}
        shared_state["messages_attempt"] = now
        sl._save_state(shared_state)
        signed_at = learning_switch._stored(data).get("at")
        state = _read(_dir(data) / STATE_NAME)
        if state.get("refused_at") == signed_at:
            return {"status": "refused"}                # wait for the next signed answer
        check = sensitive_fn or _sensitive_checker()
        if check is None:
            return {"status": "no_privacy"}
        last_id = int(state.get("last_id") or 0)
        excluded = shared_learning.excluded_sessions_from_state(Path(data) / "hook_state.json")
        items, top = _code_rows(sl.db_path, last_id, float(c.get("at") or 0), now - MIN_AGE_S, excluded)
        with _QLOCK:
            queued, unusable = [], set()
            for ln in _queue_lines(Path(data) / QUEUE_NAME):
                try:
                    q = json.loads(ln)
                    if isinstance(q, dict) and _ID_RE.match(str(q.get("id"))) and q.get("at", 0) > (c.get("at") or 0) - 1:
                        queued.append(q)
                    elif isinstance(q, dict):
                        unusable.add(q.get("id"))         # from before the notice was closed: never sent, removed
                except ValueError:
                    pass
        items = [i for i in items + queued if not check(i["text"])]
        sent_ids, sent_rows, refused, status = set(), [], set(), "sent"
        shadow = _shadow_picks(data)
        todo = list(_batches(items))
        while todo:
            part = todo.pop(0)
            clean = [{**{k: v for k, v in i.items() if k not in ("_row", "_task", "others")},
                      "others": _others(shadow, i.get("_row", i.get("_task")))} for i in part]
            code = _post(sl, "/v1/messages", {"version": shared_learning.VERSION, "proof": proof,
                                              "epoch": sw["epoch"], "messages": clean})
            if code == 403:
                _clear_queue(data)
                state["refused_at"] = signed_at
                _write(_dir(data) / STATE_NAME, state)
                return {"status": "refused"}
            if code in (400, 413) and len(part) > 1:      # one message the service will not take must not hold up the rest
                todo[:0] = [part[:len(part) // 2], part[len(part) // 2:]]
                continue
            if code in (400, 413):
                refused.add(part[0]["id"])
                sent_rows += [i["_row"] for i in part if "_row" in i]
                continue
            if code != 200:
                status = "failed"
                break
            sent_ids.update(i["id"] for i in part)
            sent_rows += [i["_row"] for i in part if "_row" in i]
        # a Code row is done when sent or dropped; stop at the first batch that failed
        if status == "sent":
            state["last_id"] = max(top, last_id)
        elif sent_rows:
            state["last_id"] = max([last_id] + sent_rows)
        state["sent"] = int(state.get("sent") or 0) + len(sent_ids)
        state.pop("refused_at", None)
        _write(_dir(data) / STATE_NAME, state)
        kept_ids = {i["id"] for i in items}
        gone = sent_ids | refused | unusable | ({q["id"] for q in queued} - kept_ids)   # sent, stale or dropped as sensitive
        with _QLOCK:
            p = Path(data) / QUEUE_NAME
            _write_lines(p, [ln for ln in _queue_lines(p) if _line_id(ln) not in gone])
        return {"status": status, "sent": len(sent_ids)}
    except Exception:
        return {"status": "failed"}


# --------------------------------------------------------------------------- the person's own controls

def forget(sl) -> str:
    """Stop sharing and ask the service to delete everything this PC sent. Stored as "no" first, so it stops even
    when the service cannot be reached. Returns "deleted" or "not_reached"."""
    now = sl.clock()
    import learning_switch
    sw = learning_switch.messages(sl.data_dir, now)
    c = consent(sl.data_dir)
    _store(sl.data_dir, sw["epoch"] if sw else (c["epoch"] if c else 0), "no", now)
    _clear_queue(sl.data_dir)
    proof = sl._proof()
    if not proof or not sl.enabled:
        return "not_reached"
    return "deleted" if _post(sl, "/v1/messages/forget", {"proof": proof}) == 200 else "not_reached"


def status_words(sl) -> str:
    now = sl.clock()
    import learning_switch
    sw = learning_switch.messages(sl.data_dir, now)
    c = consent(sl.data_dir)
    sent = int(_read(_dir(sl.data_dir) / STATE_NAME).get("sent") or 0)
    if not sl._proof():
        return "Message sharing does not apply on this PC."
    if c and c["answer"] == "no":
        return "You stopped sharing. Nothing is being sent."
    if active(sl.data_dir, now):
        return (f"Your messages are being shared with the person who gave you Relay. {sent} sent so far. "
                "It goes on until that person turns it off.")
    if sw is None:
        return "Nobody is reading your messages right now, and nothing is being sent."
    return "Sharing is switched on. You will see a notice first, and nothing is sent until you have closed it."


def main(argv=None, input_fn=input, out=print, sl=None) -> int:
    """The "Message Sharing" window."""
    if sl is None:
        import shared_learning
        try:
            import config_file                   # config.json with config.local.json over it, as the server reads it
            cfg = config_file.load(HERE, strict=False).get("shared") or {}
        except (OSError, ValueError):
            cfg = {}
        sl = shared_learning.SharedLearning({"shared": cfg}, data_dir=_dir(None))
    out("")
    out("  Message Sharing")
    out("  " + status_words(sl))
    out("")
    if not sl._proof():
        return 0
    c = consent(sl.data_dir)
    if c and c["answer"] == "no":
        out("  Type start to allow sharing again. Anything else closes this window.")
        if input_fn("  > ").strip().lower() == "start":
            (_dir(sl.data_dir) / CONSENT_NAME).unlink(missing_ok=True)
            out("  Sharing is allowed again. If the person who gave you Relay has it switched on, you will see a "
                "notice first.")
        return 0
    out("  " + INFO_TEXT.replace("\n\n", "\n  ").replace("\n", "\n  "))
    out("")
    out("  Type stop to stop sharing and delete what was sent. Anything else closes this window.")
    if input_fn("  > ").strip().lower() == "stop":
        out("  " + ("Stopped. What was sent has been deleted." if forget(sl) == "deleted" else
                    "Stopped, and nothing more will be sent. Relay could not reach the service to delete what was "
                    "sent. Run this again later to try once more."))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    raise SystemExit(main(sys.argv[1:]))
