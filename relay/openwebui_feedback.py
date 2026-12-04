"""Turn Open WebUI thumbs up/down into Relay learning.

Open WebUI keeps its data in webui.db (SQLite). This module only ever reads it, through a
read-only connection. Tables used: `feedback` (columns id, data, meta, snapshot, created_at)
and `chat` (columns id, chat). The rated answer is found by chat_id and message_id from the
feedback `meta`, its text is hashed, and the hash is matched against
data/openwebui_tasks.jsonl, which server.py writes for every answer it streams to Open WebUI.

Python standard library only.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("RELAY_DATA_DIR") or (ROOT / "data"))   # tests set RELAY_DATA_DIR (tests/__init__.py)
DEFAULT_DB = Path(os.path.expanduser("~")) / ".open-webui-data" / "webui.db"
TASKS_FILE = "openwebui_tasks.jsonl"
SEEN_FILE = "openwebui_feedback_seen.json"

_lock = threading.Lock()


def answer_hash(text: str) -> str:
    """sha256 of the answer text with surrounding whitespace removed."""
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()


def record_task_answer(data_dir, task_id, text: str) -> None:
    """Remember which Relay task produced which answer text (one JSON line)."""
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"task_id": task_id, "sha256": answer_hash(text)}) + "\n"
    with _lock, open(data_dir / TASKS_FILE, "a", encoding="utf-8") as f:
        f.write(line)


def _load_tasks(data_dir: Path) -> dict:
    out = {}
    try:
        with open(data_dir / TASKS_FILE, encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                    out[row["sha256"]] = row["task_id"]
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        pass
    return out


def _load_seen(data_dir: Path) -> dict:
    try:
        raw = json.loads((data_dir / SEEN_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if isinstance(raw, list):  # older shape: just ids
        return {str(i): None for i in raw}
    return raw if isinstance(raw, dict) else {}


def _save_seen(data_dir: Path, seen: dict) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    tmp = data_dir / (SEEN_FILE + ".tmp")
    tmp.write_text(json.dumps(seen), encoding="utf-8")
    os.replace(tmp, data_dir / SEEN_FILE)


def _json(value):
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, (str, bytes)):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return None


def _rating(data) -> int:
    r = (data or {}).get("rating") if isinstance(data, dict) else None
    try:
        r = int(r)
    except (TypeError, ValueError):
        return 0
    return 1 if r > 0 else -1 if r < 0 else 0


def _content_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return ""


def _message_text(chat_json, message_id: str):
    """Find a message's text in an Open WebUI chat JSON (history.messages dict or messages list)."""
    if not isinstance(chat_json, dict):
        return None
    inner = chat_json
    while isinstance(inner.get("chat"), dict):  # snapshot -> chat row -> chat body
        inner = inner["chat"]
    msgs = (inner.get("history") or {}).get("messages") if isinstance(inner.get("history"), dict) else None
    if isinstance(msgs, dict) and isinstance(msgs.get(message_id), dict):
        return _content_text(msgs[message_id].get("content"))
    for m in inner.get("messages") or []:
        if isinstance(m, dict) and m.get("id") == message_id:
            return _content_text(m.get("content"))
    return None


def _default_learning():
    try:
        from learning import Learning  # type: ignore
        return Learning()
    except Exception:
        return None


def import_feedback(db_path=None, learning=None, data_dir=None) -> int:
    """Record new thumbs up/down as learning outcomes. Returns how many were recorded."""
    db_path = Path(db_path or DEFAULT_DB)
    data_dir = Path(data_dir or DATA)
    if not db_path.is_file():
        return 0
    if learning is None:
        learning = _default_learning()
        if learning is None:
            return 0
    with _lock:
        try:
            con = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        except sqlite3.Error:
            return 0
        try:
            try:
                rows = con.execute("SELECT id, data, meta, snapshot FROM feedback ORDER BY created_at").fetchall()
            except sqlite3.Error:
                return 0
            seen = _load_seen(data_dir)
            tasks = _load_tasks(data_dir)
            done = 0
            changed = False
            for fid, data, meta, snapshot in rows:
                fid = str(fid)
                rating = _rating(_json(data))
                if rating == 0 or (fid in seen and seen[fid] == rating):
                    continue
                meta = _json(meta) or {}
                chat_id, message_id = meta.get("chat_id"), meta.get("message_id")
                text = None
                if chat_id and message_id:
                    try:
                        row = con.execute("SELECT chat FROM chat WHERE id = ?", (chat_id,)).fetchone()
                    except sqlite3.Error:
                        row = None
                    if row:
                        text = _message_text(_json(row[0]), message_id)
                    if text is None:  # newer Open WebUI keeps messages in chat_message, id "<chat>-<message>"
                        try:
                            row = con.execute("SELECT content FROM chat_message WHERE id = ?",
                                              (f"{chat_id}-{message_id}",)).fetchone()
                        except sqlite3.Error:
                            row = None
                        if row:
                            value = _json(row[0])
                            text = _content_text(value if value is not None else row[0])
                    if text is None:
                        text = _message_text(_json(snapshot), message_id)
                task_id = tasks.get(answer_hash(text)) if text else None
                if task_id is not None:
                    try:
                        learning.record_outcome(task_id, "openwebui", "good" if rating > 0 else "bad")
                    except Exception:
                        continue  # try again next time
                    done += 1
                seen[fid] = rating
                changed = True
            if changed:
                _save_seen(data_dir, seen)
            return done
        finally:
            con.close()
