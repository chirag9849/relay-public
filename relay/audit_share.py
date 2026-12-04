"""Optional chat sharing for the instant audit, in the copy of Relay that friends get (the pack version only).

This sends a person's own chat text off their PC, so the rule everywhere is: in doubt, send nothing.

It does anything only when BOTH are true:
  activation_policy.json sits next to this file (a friend's pack; only build_pack.py writes it), and
  data\\share.json holds an explicit yes to the current consent words.
Anything else (no file, a damaged file, any other value) means no: no queue, no network call.

  queue_turn()   the Stop hook notes a finished Code tab or terminal turn in data\\share_queue.jsonl. No chat text:
                 task id, session, transcript path and its size at that moment, model family, time.
  tick()         the Relay server's background thread. It builds each item from the transcript (your message,
                 Claude's reply, tool names, a little of the earlier chat; never tool outputs or file contents),
                 drops anything sensitive or unsure, first asks the invite service with nothing in the request
                 whether it is collecting, and only then sends. Verdicts that come back go into learning.db.

Standard library only, so it also runs with python -I.

    python -I audit_share.py ask       ask once (the installer; does nothing if already answered)
    python -I audit_share.py settings  show the setting and ask again (Relay-Chat-Sharing.cmd)
    python -I audit_share.py off       turn sharing off without a question
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import json
import os
import re
import sys
import textwrap
import threading
import time
import urllib.error
import urllib.request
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
if str(HERE) not in sys.path:                      # python -I leaves the script's own folder out
    sys.path.insert(0, str(HERE))

import activation  # noqa: E402

SHARE_NAME = "share.json"
QUEUE_NAME = "share_queue.jsonl"
STATE_NAME = "share_state.json"
LOCK_NAME = "share.lock"
SHARING_CMD = "Relay-Chat-Sharing.cmd"
CONSENT_VERSION = 1                                # new words need a new number: an old yes does not cover them
CONSENT_WORDS = (
    "Help improve Relay (optional). If you say yes, then for now Relay sends your Claude Code tab and terminal chats "
    "to the person who invited you, to check whether Relay suggested the right model: your message, Claude's reply, "
    "the names of the tools used and a little of the earlier chat. An AI (Claude, through Anthropic's API) does the "
    "check. The text is kept on the invite service until it is checked, at most 3 days, then deleted; the result is "
    "kept with your invite. The person who invited you runs that service, so they could read the text while it is "
    "there. Messages Relay recognises as sensitive (passwords, ID, card or bank numbers, health, money and the like) "
    "are not sent, but the filter can miss things. Say no if you use Claude for anything confidential. Relay works "
    "the same either way, and you can turn this off at any time.")

INTERVAL_S = 60                    # the server thread looks this often
FETCH_EVERY_S = 3600               # with nothing to send: ask for verdicts this often
RETRY_S = 600                      # after a failed call
CLOSED_RETRY_S = 24 * 3600         # the service said it is not collecting: ask again at most once a day
KEEP_S = 24 * 3600                 # a queued turn that could not be sent is dropped after this
MAX_QUEUE = 50
MAX_SENT_REMEMBERED = 1000
MAX_ITEMS = 5                      # per call
MAX_BODY = 256_000                 # bytes per call (the service takes 256 KB)
MAX_TEXT = 12_000                  # prompt and answer
MAX_CONTEXT = 6_000
MAX_TOOLS = 200
MAX_TOOL_NAME = 60
MAX_CATEGORY = 40
MAX_VERDICTS = 100
MAX_REPLY = 256 * 1024
TIMEOUT_S = 20

FAMILIES = ("haiku", "sonnet", "opus")
VERDICTS = ("same", "claude_better")
# a typed "/something-mode" command marks a chat as set apart: it is never shared
PRIVATE_RE = re.compile(r"(?:^|<command-name>)\s*/[\w:-]+-mode\b", re.I | re.M)
ACK_RE = re.compile(r"^(ok|okay|k|thanks|thank you|thx|yes|yep|no|nope|cool|great|nice|done|go on|continue|"
                    r"perfect|good|fine|sure|got it)\b", re.I)
ERROR_RE = re.compile(r"\bAPI Error\b|\[Request interrupted", re.I)


# --------------------------------------------------------------------------- may anything be shared?

def friend_pack(folder=None) -> bool:
    return os.path.lexists(Path(folder or HERE) / activation.POLICY_NAME)


def consent(data) -> bool | None:
    """True: an explicit yes. False: an explicit no. None: no usable answer. Only True ever shares."""
    try:
        record = json.loads((Path(data) / SHARE_NAME).read_text(encoding="utf-8-sig"))
        version, share = record.get("consent"), record.get("share")
    except (OSError, ValueError, AttributeError, RecursionError):
        return None
    if type(version) is not int or version != CONSENT_VERSION or not isinstance(share, bool):
        return None
    return share


def enabled(folder=None, data=None) -> bool:
    folder, data = activation._places(folder, data)
    return friend_pack(folder) and consent(data) is True


@contextlib.contextmanager
def _lock(data: Path):
    """The Stop hook, the server thread and the on/off command all touch the queue."""
    with open(Path(data) / LOCK_NAME, "a+b") as handle:
        handle.seek(0)
        for attempt in range(100):
            try:
                activation.try_lock(handle)
                break
            except OSError:
                if attempt == 99:
                    raise
                time.sleep(0.01)
        try:
            yield
        finally:
            activation.unlock(handle)


def _replace(path: Path, text: str) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8")
    for _ in range(50):
        try:
            os.replace(temp, path)
            return
        except PermissionError:                    # a reader has it open
            time.sleep(0.02)
    os.replace(temp, path)


def set_consent(data, yes: bool) -> None:
    """Save the answer. A no also deletes the local queue."""
    data = Path(data)
    data.mkdir(parents=True, exist_ok=True)
    with _lock(data):
        try:
            _replace(data / SHARE_NAME, json.dumps({"share": bool(yes), "consent": CONSENT_VERSION,
                                                    "at": time.strftime("%Y-%m-%dT%H:%M:%S")}) + "\n")
        except OSError:
            if not yes:                            # an old yes must not stay behind: no file means no
                (data / SHARE_NAME).unlink(missing_ok=True)
            raise
        finally:
            if not yes:
                (data / QUEUE_NAME).unlink(missing_ok=True)


# --------------------------------------------------------------------------- the queue (no chat text)

def load_queue(data) -> list[dict]:
    try:
        lines = (Path(data) / QUEUE_NAME).read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return []
    out = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if (isinstance(entry, dict) and type(entry.get("ref")) is int and entry["ref"] >= 1
                and type(entry.get("upto")) is int and entry["upto"] > 0
                and isinstance(entry.get("ts"), (int, float))):
            out.append(entry)
    return out


def _save_queue(data: Path, entries: list[dict]) -> None:
    """Only under _lock."""
    path = Path(data) / QUEUE_NAME
    if entries:
        _replace(path, "".join(json.dumps(e) + "\n" for e in entries))
    else:
        path.unlink(missing_ok=True)


def _prune(entries: list[dict], now: float) -> list[dict]:
    return [e for e in entries if abs(now - e["ts"]) < KEEP_S][-MAX_QUEUE:]


def _drop(data: Path, refs=None, now: float | None = None) -> list[dict]:
    """Remove these task ids (None: everything), and with `now` the entries that are too old. Returns what is left.
    It reads the file again under the lock, so a turn the hook added meanwhile is kept."""
    data = Path(data)
    if not os.path.lexists(data / QUEUE_NAME):
        return []
    with _lock(data):
        entries = load_queue(data)
        left = [] if refs is None else [e for e in entries if e["ref"] not in refs]
        if now is not None:
            left = _prune(left, now)
        if left != entries or not left:
            _save_queue(data, left)
    return left


def _read_state(data: Path) -> dict:
    try:
        state = json.loads((Path(data) / STATE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _write_state(data: Path, state: dict) -> None:
    _replace(Path(data) / STATE_NAME, json.dumps(state) + "\n")


def _family(model) -> str | None:
    name = str(model or "").lower()
    return next((f for f in FAMILIES if f in name), None)


def queue_turn(hook: dict, model, folder=None, data=None, now: float | None = None) -> bool:
    """For the Stop hook: note this finished turn. No text is read or written here. True when it was queued."""
    folder, data = activation._places(folder, data)
    if not enabled(folder, data) or hook.get("stop_hook_active"):
        return False
    session = str(hook.get("session_id") or "")[:80]
    transcript = str(hook.get("transcript_path") or "")
    family = _family(model)
    if not session or not transcript or not family:
        return False
    try:
        upto = os.path.getsize(transcript)         # the turn as it ended (the chat goes on)
    except OSError:
        return False
    import pause
    now = time.time() if now is None else now
    if upto <= 0 or pause.is_paused(now, data):
        return False
    import learning
    task = learning.Learning(data / "learning.db").last_task(session=session)
    if task is None or task in (_read_state(data).get("sent") or []):
        return False
    entry = {"ref": int(task), "session": session, "transcript": transcript, "upto": upto, "model": family, "ts": now}
    with _lock(data):
        if consent(data) is not True:              # turned off a moment ago
            return False
        _save_queue(data, _prune([e for e in load_queue(data) if e["ref"] != entry["ref"]] + [entry], now))
    return True


# --------------------------------------------------------------------------- reading one turn

def _texts(content) -> tuple[list[str], bool]:
    """(text parts, has a tool result) of a message's content."""
    if isinstance(content, str):
        return [content], False
    texts, tool = [], False
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and block.get("text"):
            texts.append(str(block["text"]))
        elif block.get("type") == "tool_result":
            tool = True
    return texts, tool


_INJECTED_RE = re.compile(r"<(system-reminder|ide_[a-z_]+)>.*?(</\1>|\Z)", re.S)


def read_turn(path, upto: int) -> dict | None:
    """The last turn of a Claude Code transcript as it was when it ended (the first `upto` bytes only):
    {prompt, answer, tools, context, context_scan, excluded, failed}, or None. Only what the person typed, what
    Claude wrote back and the names of the tools: never a tool result, a file, a summary or a helper's messages."""
    if not isinstance(upto, int) or upto <= 0:
        return None
    try:
        with open(str(path), "rb") as handle:
            raw = handle.read(upto)
    except OSError:
        return None
    entries: list[tuple[str, str]] = []
    excluded = False
    failed: list[int] = []                         # positions of Claude Code's own error messages
    for line in raw.decode("utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        message = row.get("message") if isinstance(row, dict) else None
        if not isinstance(message, dict) or row.get("isSidechain"):
            continue
        if row.get("type") == "user" and not row.get("isMeta"):
            texts, tool = _texts(message.get("content"))
            text = "\n".join(texts).strip()
            if PRIVATE_RE.search(text):
                excluded = True
            # a compact summary can retell files and tool output, so it is left out
            if (row.get("isCompactSummary") or row.get("isVisibleInTranscriptOnly") or row.get("toolUseResult")
                    or tool or not text or text.startswith("<")):
                continue
            text = _INJECTED_RE.sub("", text).strip()
            if text:
                entries.append(("user", text))
        elif row.get("type") == "assistant":
            if row.get("isApiErrorMessage") or message.get("model") == "<synthetic>":
                failed.append(len(entries))
                continue
            content = message.get("content")
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "text" and block.get("text"):
                    entries.append(("assistant", str(block["text"])))
                elif isinstance(block, dict) and block.get("type") == "tool_use":
                    entries.append(("tool", str(block.get("name") or "tool")))
    last = max((i for i, e in enumerate(entries) if e[0] == "user"), default=None)
    if last is None:
        return None
    after = entries[last + 1:]
    earlier = [("User: " if kind == "user" else "Assistant: ") + text
               for kind, text in entries[:last] if kind in ("user", "assistant")]
    # every earlier message that puts even one character into the context is checked whole, so a cut can never
    # separate a secret from the words that give it away
    start, size = len(earlier), 0
    while start and size < MAX_CONTEXT:
        start -= 1
        size += len(earlier[start]) + 1
    context_scan = "\n".join(earlier[start:])
    return {"prompt": entries[last][1], "answer": "\n".join(t for k, t in after if k == "assistant").strip(),
            "tools": [t for k, t in after if k == "tool"], "context": context_scan[-MAX_CONTEXT:],
            "context_scan": context_scan, "excluded": excluded, "failed": any(i > last for i in failed)}


# --------------------------------------------------------------------------- building one item

def _clean(text: str) -> str:
    return text.encode("utf-8", "replace").decode("utf-8")


def _units(text: str) -> int:
    """Length as the service counts it (JavaScript: an emoji is two)."""
    return len(text) + sum(1 for c in text if c > "￿")


def _head(text: str, n: int) -> str:
    cut = text[:n]
    extra = _units(cut) - n
    return cut[:-extra] if extra > 0 else cut


def _tail(text: str, n: int) -> str:
    cut = text[-n:]
    extra = _units(cut) - n
    return cut[extra:] if extra > 0 else cut


def _keep_end(text: str, n: int) -> str:
    if _units(text) <= n:
        return text
    mark = "[earlier text shortened]\n"
    return mark + _tail(text, n - len(mark))


def _keep_ends(text: str, n: int) -> str:
    if _units(text) <= n:
        return text
    mark = "\n[middle shortened]\n"
    room = n - len(mark)
    return _head(text, room // 2) + mark + _tail(text, room - room // 2)


def _same_prompt(prompt: str, prompt_hash, excerpt) -> bool:
    """Is this turn the one the task was logged for? (Its sensitive mark and the verdict belong to that one.)"""
    if prompt_hash and hashlib.sha256(prompt.encode("utf-8", "replace")).hexdigest() == prompt_hash:
        return True

    def squash(s):
        return " ".join(str(s or "").split())[:120]
    short = squash(excerpt)
    return len(short) >= 8 and squash(prompt) == short


def _excluded_session(data: Path, session: str) -> bool:
    """The routing hook's own mark. A state file that cannot be read counts as marked."""
    try:
        state = json.loads((data / "hook_state.json").read_text(encoding="utf-8-sig"))
        return bool(((state.get("sessions") or {}).get(session) or {}).get("excluded"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError, AttributeError):
        return True


def _pick(suggested) -> str | None:
    name = str(suggested or "").lower()
    return "opus" if name == "claude" else (name if name in FAMILIES else None)


def build_item(entry: dict, learn, data: Path) -> dict | None:
    """The item for one queued turn, or None when it must not (or cannot safely) be sent."""
    try:
        import privacy                             # without the filter nothing is sent
        ref, session = entry["ref"], str(entry.get("session") or "")
        family = entry.get("model")
        rows = learn._exec("SELECT category, suggested, sensitive, source, session, prompt_excerpt, prompt_hash "
                           "FROM tasks WHERE id=?", (ref,), fetch=True)
        if not rows or family not in FAMILIES:
            return None
        category, suggested, sensitive, source, task_session, excerpt, prompt_hash = rows[0]
        if sensitive or source != "claude-code" or task_session != session or _excluded_session(data, session):
            return None
        turn = read_turn(entry.get("transcript"), entry["upto"])
        if turn is None or turn["excluded"] or turn["failed"] or not turn["answer"]:
            return None
        prompt, answer, tools = turn["prompt"], turn["answer"], turn["tools"]
        if ERROR_RE.search(answer[-500:]) or (len(prompt.split()) <= 4 and ACK_RE.match(prompt.strip())):
            return None
        if not _same_prompt(prompt, prompt_hash, excerpt):
            return None
        terms = privacy.load_terms(data / "private_terms.txt")
        if privacy.is_sensitive("\n".join((prompt, answer, turn["context_scan"], "\n".join(tools))), terms):
            return None
        import learning
        if learning.looks_serious_medical(prompt):
            return None
        item = {"ref": ref, "model": family, "pick": _pick(suggested),
                "category": _head(_clean(str(category or "unknown")), MAX_CATEGORY),
                "tools": [_head(_clean(t), MAX_TOOL_NAME) for t in tools[:MAX_TOOLS]],
                "prompt": _keep_ends(_clean(prompt), MAX_TEXT), "answer": _keep_end(_clean(answer), MAX_TEXT),
                "context": _keep_end(_clean(turn["context"]), MAX_CONTEXT)}
        # once more on exactly what would leave
        if privacy.is_sensitive("\n".join((item["prompt"], item["answer"], item["context"])), terms):
            return None
        return item
    except Exception:
        return None


# --------------------------------------------------------------------------- talking to the invite service

def audit_url(policy: dict) -> str:
    return urljoin(policy["url"], "audit")


def post(url: str, raw: bytes, timeout: float = TIMEOUT_S):
    """(HTTP status, the answer). Status 0 when the service was not reached or its answer cannot be read."""
    request = urllib.request.Request(url, data=raw, method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "Relay-Audit/1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            return reply.status, json.loads(reply.read(MAX_REPLY))
    except urllib.error.HTTPError as err:
        err.close()
        return err.code, None
    except (OSError, ValueError, http.client.HTTPException):
        return 0, None


def _body(token: dict, items: list[dict]) -> bytes:
    return json.dumps({"invite": token["invite"], "pc": token["pc"], "items": items},
                      ensure_ascii=False).encode("utf-8")


def _batch(token: dict, items: list[dict]) -> list[dict]:
    batch: list[dict] = []
    for item in items[:MAX_ITEMS]:
        if len(_body(token, batch + [item])) > MAX_BODY:
            break
        batch.append(item)
    return batch


def apply_verdicts(data: Path, verdicts) -> int:
    """Put each verdict into this PC's learning.db (judge "auto"), once per task."""
    if not isinstance(verdicts, list) or not verdicts:
        return 0
    import learning
    learn = learning.Learning(Path(data) / "learning.db")
    done = 0
    for v in verdicts[:MAX_VERDICTS]:
        try:
            ref, verdict, candidate = v["ref"], v["verdict"], v["candidate"]
            if type(ref) is not int or ref < 1 or verdict not in VERDICTS or candidate not in FAMILIES:
                continue
            if learn._exec("SELECT 1 FROM outcomes WHERE task_id=? AND judge='auto' LIMIT 1", (ref,), fetch=True):
                continue
            learn.record_outcome(ref, "auto", verdict, candidate=candidate, note="shared audit")  # unknown task: raises
            done += 1
        except Exception:
            continue
    return done


def tick(folder=None, data=None, now: float | None = None, send=post) -> None:
    """One look by the server thread. Calls the service only when something is queued or the hourly fetch is due."""
    folder, data = activation._places(folder, data)
    if not friend_pack(folder):
        return
    if consent(data) is not True:
        _drop(data)                                # no yes, no queue
        return
    now = time.time() if now is None else now
    queue = _drop(data, set(), now)                # forget what is too old
    if activation.status(folder, data) != "ok":    # switched off or not activated: nothing leaves
        return
    state = _read_state(data)

    def recent(key, within):
        then = state.get(key)
        return isinstance(then, (int, float)) and abs(now - then) < within

    if recent("closed_at", CLOSED_RETRY_S):
        _drop(data)
        return
    if recent("failed_at", RETRY_S):
        return
    fetch_due = not recent("called_at", FETCH_EVERY_S)
    if not queue and not fetch_due:
        return
    policy = activation.read_policy(folder)
    token = activation.token_body(policy, activation._read(data), activation.pc_id())
    if token is None:
        return
    items = []
    if queue:
        import learning
        learn = learning.Learning(data / "learning.db")
        already = set(state.get("sent") or [])
        unsendable = set()
        for entry in queue:
            item = None if entry["ref"] in already else build_item(entry, learn, data)
            if item is None:
                unsendable.add(entry["ref"])
            else:
                items.append(item)
        if unsendable:
            _drop(data, unsendable)
    if not items and not fetch_due:
        return

    def call(batch):
        """One request. Returns (status, the reply when it is usable, else None)."""
        if consent(data) is not True:
            return None, None
        status, reply = send(audit_url(policy), _body(token, batch))
        if status != 200 or not isinstance(reply, dict) or not isinstance(reply.get("accepting"), bool):
            return status, None
        state.update(called_at=now, failed_at=None, closed_at=None if reply["accepting"] else now)
        with contextlib.suppress(Exception):
            apply_verdicts(data, reply.get("verdicts"))
        return status, reply

    try:
        # first with nothing in it: no chat text goes out unless the service says it is collecting right now
        _, reply = call([])
        if reply is None:
            state["failed_at"] = now
            return
        if not reply["accepting"]:
            _drop(data)
            return
        batch = _batch(token, items)
        if not batch:
            return
        status, reply = call(batch)
        refs = {item["ref"] for item in batch}
        if reply is None:
            state["failed_at"] = now
            if status in (400, 413):               # refused as it is: sending the same text again cannot help
                _drop(data, refs)
            return
        # sent once is enough, whether or not every one was stored
        state["sent"] = (list(state.get("sent") or []) + sorted(refs))[-MAX_SENT_REMEMBERED:]
        _drop(data, refs)
        if not reply["accepting"]:
            _drop(data)
        elif reply.get("stored") != len(batch):
            state["failed_at"] = now               # a limit was reached: wait before sending more
    finally:
        _write_state(data, state)


class Worker(threading.Thread):
    """Runs tick() about once a minute in the Relay server. Never raises."""

    def __init__(self, data_dir, folder=None, interval_s: float = INTERVAL_S):
        super().__init__(daemon=True, name="relay-share")
        self.data_dir, self.folder, self.interval_s = data_dir, folder, interval_s
        self.stop = threading.Event()

    def run(self):
        while not self.stop.wait(self.interval_s):
            try:
                tick(self.folder, self.data_dir)
            except Exception:
                pass


# --------------------------------------------------------------------------- asking the person

def _say(text: str = "") -> None:
    encoding = sys.stdout.encoding or "ascii"      # a console that cannot show a character must not crash
    print(("  " + text if text else "").encode(encoding, "replace").decode(encoding), flush=True)


def _how_to_change(folder: Path) -> str:
    return f'To turn it on or off at any time, double-click {SHARING_CMD} in "{folder}".'


def _now_is(data: Path) -> str:
    return "Chat sharing is ON." if consent(data) is True else "Chat sharing is OFF: nothing from your chats is sent."


def question(folder: Path, data: Path, *, interactive: bool | None = None, ask=input, say=_say) -> None:
    """Show the consent words and ask. Only "y" or "yes" is a yes; Enter or anything else is a no. When nobody can
    answer, nothing is saved or changed (so with no earlier yes, nothing is shared)."""
    say()
    for line in textwrap.wrap(CONSENT_WORDS, 76, break_long_words=False, break_on_hyphens=False):
        say(line)
    say()
    if interactive is None:
        try:
            interactive = sys.stdin is not None and sys.stdin.isatty()
        except (OSError, ValueError):
            interactive = False
    answer = None
    if interactive:
        try:
            answer = ask("  Say yes? [y/N] ")
        except (EOFError, KeyboardInterrupt, OSError):
            say()
    if answer is None:
        say("No answer was given, so nothing was changed. " + _now_is(data))
        say(_how_to_change(folder))
        return
    yes = answer.strip().lower() in ("y", "yes")
    try:
        set_consent(data, yes)
    except OSError as err:
        say(f"Your answer could not be saved ({err.strerror}). " + _now_is(data))
    else:
        say(_now_is(data))
        if not yes:
            say("Relay works the same.")
    say(_how_to_change(folder))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="audit_share.py", description="Optional chat sharing to help improve Relay.",
                                 allow_abbrev=False)
    ap.add_argument("command", nargs="?", default="settings", choices=("settings", "ask", "off"))
    ap.add_argument("--data", default=None, help="Relay's data folder (default: data next to this file)")
    args = ap.parse_args(argv)
    folder, data = activation._places(HERE, args.data)
    if not friend_pack(folder):
        _say("This copy of Relay never shares chats.")
        return 0
    if args.command == "off":
        try:
            set_consent(data, False)
        except OSError as err:
            _say(f"It could not be saved ({err.strerror}). " + _now_is(data))
            return 1
        _say(_now_is(data))
        return 0
    if args.command == "ask":
        if consent(data) is not None:
            _say(_now_is(data) + " (your earlier answer)")
            _say(_how_to_change(folder))
            return 0
    else:
        _say(_now_is(data))
    question(folder, data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
