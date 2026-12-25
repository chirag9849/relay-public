"""Relay v4 phase 2: Stop hook for the Code tab rating in the chip (rule 68).

When a Code tab reply finishes, post {session, model} to the Relay server's POST /turn_done, which decides whether
a rating is due (testing period, once per session and model); the desk helper shows it in the chip. Only when
config code_tab.chip is on. Registered as a Stop hook, so it runs for his own turns only, never for helpers
(those fire SubagentStop, rule 74). Never blocks: it returns 0 on any error and waits at most 0.8 s for the
server. No message text is sent. It prints nothing, except in a friend's pack when a newer pack is out: then one
"update available" line as a systemMessage (updater.notice_once: the first time, then once a day), or
the line that asks for /autocompact on a new model (keep_settings.cloud_note, once a week until done).
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

if sys.platform == "darwin":   # python.org Python has no CA bundle: use the one the installer exported (no-op elsewhere)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        import macos_ssl
        macos_ssl.ensure_ca()
    except Exception:
        pass


RELAY_DIR = Path(__file__).resolve().parent.parent
URL = os.environ.get("RELAY_URL") or "http://127.0.0.1:8765"
TAIL_BYTES = 200_000
# Stop hook input "background_tasks" types that mean the job goes on: helpers still working. A "shell" or "monitor"
# can be a server that never ends, so they do not count.
HELPERS = {"subagent", "workflow", "teammate", "cloud session"}


def _config() -> dict:
    try:
        if str(RELAY_DIR) not in sys.path:
            sys.path.insert(0, str(RELAY_DIR))
        import config_file                       # config.json with config.local.json over it, as the server reads it
        return config_file.load(RELAY_DIR, strict=False)
    except Exception:
        return {}


def last_model(transcript_path, lean_is_none: bool = False) -> str | None:
    """The model of the last assistant message in the transcript (read from its end only). A lean answer of the
    relay-router mod (id msg_hook_) is labelled with the chat's model, not the one that wrote it: with lean_is_none
    that last message gives None."""
    try:
        p = Path(str(transcript_path))
        with p.open("rb") as f:
            size = p.stat().st_size
            f.seek(max(0, size - TAIL_BYTES))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except Exception:
        return None
    for line in reversed(lines):
        if '"assistant"' not in line:
            continue
        try:
            msg = json.loads(line).get("message") or {}
        except Exception:
            continue
        if msg.get("role") == "assistant" and msg.get("model"):
            if lean_is_none and str(msg.get("id") or "").startswith("msg_hook_"):
                return None
            return str(msg["model"])[:60]
    return None


def last_effort(transcript_path) -> str | None:
    """The effort Claude Code wrote on the last assistant line (its top-level "effort"), or None."""
    try:
        p = Path(str(transcript_path))
        with p.open("rb") as f:
            size = p.stat().st_size
            f.seek(max(0, size - TAIL_BYTES))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except Exception:
        return None
    for line in reversed(lines):
        if '"assistant"' not in line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        if (d.get("message") or {}).get("role") == "assistant" and (d.get("message") or {}).get("model"):
            e = d.get("effort")
            return str(e)[:12] if isinstance(e, str) and e else None
    return None


def payload_for(hook: dict) -> dict | None:
    if hook.get("stop_hook_active"):
        return None                     # a Stop hook made the turn continue: not the end of the reply
    session = str(hook.get("session_id") or "")[:80]
    model = last_model(hook.get("transcript_path"))
    if not session or not model:
        return None
    return {"session": session, "model": model}


def task_for(session: str) -> int | None:
    """The newest task logged in this Code chat (a Fable turn is never queued for the judge, so it has no item)."""
    try:
        sys.path.insert(0, str(RELAY_DIR))
        import budget
        import learning
        return learning.Learning(budget.data_dir() / "learning.db").last_task(session=session)
    except Exception:
        return None


def judge_item(hook: dict, learn, now: float | None = None) -> dict | None:
    """The judge queue line for this turn (rule 109): session, transcript path, model family, task id. No text.
    "busy" marks a reply that ended with helpers still working: the judge waits for a later one."""
    import time
    if hook.get("stop_hook_active"):
        return None
    session = str(hook.get("session_id") or "")[:80]
    model = (last_model(hook.get("transcript_path"), lean_is_none=True) or "").lower()
    fam = next((f for f in ("haiku", "sonnet", "opus") if f in model), None)
    if not session or not fam:
        return None
    task = learn.last_task(session=session)
    if task is None:
        return None
    try:
        upto = os.path.getsize(str(hook.get("transcript_path")))   # the turn as it ended (the chat goes on)
    except OSError:
        upto = None
    item = {"session": session, "transcript": str(hook.get("transcript_path")), "model": fam, "task": task,
            "ts": time.time() if now is None else now, "upto": upto}
    running = hook.get("background_tasks")
    if isinstance(running, list) and any(isinstance(t, dict) and t.get("type") in HELPERS for t in running):
        item["busy"] = True
    return item


def queue_for_judge(hook: dict) -> dict | None:
    """Queue this turn for the judge; returns the item (its task id goes to the dislike row) or None."""
    try:
        sys.path.insert(0, str(RELAY_DIR))
        import activation
        import budget
        import judge
        import learning
        import pause
        if not judge.opts(_config())["enabled"]:
            return None
        if pause.is_paused(data_dir=budget.data_dir()) or activation.block_message(detached=True):
            return None     # paused or switched off: no task was logged for this turn, so nothing may be judged
        item = judge_item(hook, learning.Learning(budget.data_dir() / "learning.db"))
        if item:
            judge.enqueue(item)
        return item
    except Exception:
        return None


def post(body: dict, timeout: float = 0.8) -> None:
    req = urllib.request.Request(URL + "/turn_done", data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        r.read(2000)


def update_notice() -> str | None:
    """The one-line "Relay update available" text, or None (always None where there is no activation policy)."""
    try:
        sys.path.insert(0, str(RELAY_DIR))
        import updater
        return updater.notice_once()
    except Exception:
        return None


def cloud_window_note() -> str | None:
    """keep_settings.cloud_note: only with config claude_keep, once a week per model until it is done."""
    try:
        cfg = _config()
        if not cfg.get("claude_keep"):
            return None
        import keep_settings
        return keep_settings.cloud_note(Path(__file__).resolve().parent.parent / "data", config=cfg)
    except Exception:
        return None


def main() -> int:
    try:
        import pause
        if pause.is_paused():
            return 0
    except Exception:
        pass
    code = _work()
    note = update_notice() or cloud_window_note()
    if note:
        sys.stdout.write(json.dumps({"systemMessage": note}))
    return code


def _work() -> int:
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", "replace")
        hook = json.loads(raw.lstrip("﻿") or "{}")
        item = queue_for_judge(hook)
        if not bool((_config().get("code_tab") or {}).get("chip", False)):
            return 0
        body = payload_for(hook)
        if body and item:
            body["task"] = item["task"]
        if body and ((_config().get("router_v5") or {}).get("fable_pick") is True):
            effort = last_effort(hook.get("transcript_path"))   # rule 221: the stuck-on-Opus check needs the effort
            if effort:
                body["effort"] = effort
            if "task" not in body:
                task = task_for(body["session"])      # a Fable turn is never queued for the judge, so it has no item
                if task is not None:
                    body["task"] = task
        if body:
            post(body)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
