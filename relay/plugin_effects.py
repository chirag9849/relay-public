"""Counts of what the claude-mem plugin costs in Code chats (4 Dec 2026): data/plugin_effects.json.

    python plugin_effects.py [--out PATH] [--days N]

Read-only on the Claude Code transcripts. Output is whole numbers and dates only: no text, file names or project
names. It shows a COST, never a saving: claude-mem's background "observer" sessions (project folders whose name has
"claude-mem-observer"; savings_replay.py leaves them out of the replay) and the start note it adds to a chat.

Start note: claude-mem's SessionStart hook prints its past-session notes, which a transcript keeps as an attachment
line (type hook_success / hook_additional_context, hookName "SessionStart...", text in "content" or "stdout"). A
hook's text counts only when it carries a claude-mem marker (MARKERS); with no such text in any chat in the window
`start_note_chars` is None (not guessed). The marker list was NOT checked against a live claude-mem output.

Fails open: any error gives None and one log line.
"""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import budget  # noqa: E402

LOG = logging.getLogger("relay.plugin_effects")
NAME = "plugin_effects.json"
OBSERVER = "claude-mem-observer"
MARKERS = ("claude-mem", "recent context", "<claude-mem-context>")
TOKEN_KEYS = (("input_tokens", "input"), ("output_tokens", "output"),
              ("cache_read_input_tokens", "cache_read"), ("cache_creation_input_tokens", "cache_write"))


def _ts(v):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _text(att):
    """The hook text of an attachment line, as one string ('' when there is none)."""
    c = att.get("content")
    if isinstance(c, list):
        c = "\n".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in c)
    if not isinstance(c, str) or not c:
        c = att.get("stdout") if isinstance(att.get("stdout"), str) else ""
    return c or ""


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if isinstance(d, dict):
                    yield d
    except OSError:
        return


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def measure(projects_dir=None, db_path=None, days=7, now=None):
    """Counts for the last `days` days, or None on any error. db_path is kept for the caller's signature (unused)."""
    try:
        root = Path(projects_dir or Path.home() / ".claude" / "projects")
        now = float(now) if now is not None else datetime.now(timezone.utc).timestamp()
        since = now - days * 86400
        out = {"observer_sessions": 0, "observer_turns": 0, "observer_tokens": {k: 0 for _, k in TOKEN_KEYS},
               "code_chats": 0, "start_note_chars": None}
        notes = []
        if not root.is_dir():
            return _finish(out, days, now)
        for proj in sorted(p for p in root.iterdir() if p.is_dir()):
            observer = OBSERVER in proj.name
            for f in proj.rglob("*.jsonl"):
                sub = "subagents" in f.relative_to(proj).parts
                if sub and not observer:
                    continue
                try:
                    if f.stat().st_mtime < since:
                        continue
                except OSError:
                    continue
                first, seen, hit = None, {}, False
                for d in _read(f):
                    t = _ts(d.get("timestamp"))
                    if t is not None and first is None:
                        first = t
                    if observer:
                        m = d.get("message")
                        if d.get("type") == "assistant" and isinstance(m, dict) and t is not None and t >= since:
                            seen[m.get("id") or id(d)] = m.get("usage") or {}
                    elif d.get("type") == "attachment" and isinstance(d.get("attachment"), dict):
                        a = d["attachment"]
                        if str(a.get("hookName", "")).startswith("SessionStart") and (t or 0) >= since:
                            s = _text(a)
                            if s and any(k in s.lower() for k in MARKERS):
                                notes.append(len(s))
                                hit = True
                if first is None:
                    continue
                if observer:
                    if seen:
                        out["observer_sessions"] += 1
                        out["observer_turns"] += len(seen)
                        for u in seen.values():
                            if isinstance(u, dict):
                                for src, dst in TOKEN_KEYS:
                                    out["observer_tokens"][dst] += _int(u.get(src))
                elif not sub and first >= since:
                    out["code_chats"] += 1
        if notes:
            out["start_note_chars"] = int(round(sum(notes) / len(notes)))
        return _finish(out, days, now)
    except Exception as e:
        LOG.warning("plugin_effects: measure failed (%s)", type(e).__name__)
        return None


def _finish(out, days, now):
    out["days"] = int(days)
    out["measured_at"] = datetime.fromtimestamp(now, budget.IST).date().isoformat()
    return out


def write(path=None, projects_dir=None, days=7, now=None):
    """Measures and writes the file atomically; returns what it wrote, or None (nothing written) on any error."""
    try:
        res = measure(projects_dir, None, days, now)
        if res is None:
            return None
        path = Path(path or budget.data_dir() / NAME)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name("%s.%d.tmp" % (path.name, os.getpid()))
        tmp.write_text(json.dumps(res, indent=1), encoding="utf-8")
        os.replace(tmp, path)
        return res
    except Exception as e:
        LOG.warning("plugin_effects: write failed (%s)", type(e).__name__)
        return None


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--days", type=int, default=7)
    a = ap.parse_args()
    print(json.dumps(write(a.out, days=a.days), indent=1))
