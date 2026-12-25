"""Relay's own Claude Code settings stay set, whatever an update does (rule 241, 22 Dec 2026).

A Claude Code update can drop a saved setting: 2.1.354 stopped carrying the compaction window over to new models.
So server.py calls apply() at start and every few hours. It remembers the values that are in ~/.claude/settings.json
and puts one back when it has gone missing:

  autoCompactWindow at the top level: it covers every model with no entry of its own, so a new model gets it too
  the env values in ENV_NAMES: helpers' model, output limit, MCP wait

A value he changed himself is remembered as the new one, never changed back. One that goes missing again within
AGAIN_DAYS of being put back was taken out on purpose: it is forgotten. Off: "keep_settings": false in config.json.

"claude_keep" in config.json (rule 242), {"window": 300000, "effort": "high"}; a pack carries the window only:
the settings always come back, however often they go missing. A value he sets himself is still kept; to stop, take
the entry out of config.json.
- window: a PC that never had one gets this size, at the top level, so every model has it, new ones too.
- effort (low | medium | high | xhigh): Claude Code keeps it per model and starts each new model at its own default,
  so the newest Opus and Sonnet (judge.MODEL_ID) get it in modelSettings.<model>.effortLevel.
Cloud chats never read this file. There /autocompact, typed once per model, saves the size to the Claude account;
cloud_note() asks for that when a model has none yet (it can only see a size typed on this PC). Never raises.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from cloud_settings import user_settings_path

WINDOW = "autoCompactWindow"
ENV_NAMES = ("CLAUDE_CODE_SUBAGENT_MODEL", "BASH_MAX_OUTPUT_LENGTH", "MCP_TOOL_TIMEOUT")
AGAIN_DAYS = 7
MARK = "keep_settings.json"
NOTE_MARK = "cloud_window_note.json"
NOTE_DAYS = 7
EFFORTS = ("low", "medium", "high", "xhigh")


def _read(p: Path):
    """The JSON object in p, {} when there is no file, None when it cannot be read (then nothing is touched)."""
    try:
        got = json.loads(p.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) else None


def _write(p: Path, data: dict) -> None:
    real = Path(os.path.realpath(p))         # a linked file stays a link
    tmp = real.with_name(real.name + ".relay-tmp")
    tmp.write_bytes((json.dumps(data, indent=2) + "\n").encode("utf-8"))
    os.replace(tmp, real)


def plan(settings: dict, record: dict, now: float, window: int | None = None, always: bool = False) -> tuple[dict, dict, list[str]]:
    """(settings to have, record to keep, names put back). Pure: the inputs are not changed."""
    env = settings.get("env", {})
    if not isinstance(env, dict):
        return settings, record, []
    have = {n: env[n] for n in ENV_NAMES if n in env}
    if WINDOW in settings:
        have[WINDOW] = settings[WINDOW]
    values, put_back = dict(record.get("values") or {}), dict(record.get("put_back") or {})
    if window:
        values.setdefault(WINDOW, window)
    back = []
    for name in (WINDOW, *ENV_NAMES):
        if name in have:
            values[name] = have[name]
        elif name in values:
            if not always and now - put_back.get(name, 0) < AGAIN_DAYS * 86400:
                del values[name]             # taken out again right after: his choice
                put_back.pop(name, None)
            else:
                put_back[name] = now
                back.append(name)
    new = settings
    if back:
        new = dict(settings)
        new_env = {**env, **{n: values[n] for n in back if n != WINDOW}}
        if new_env:
            new["env"] = new_env
        if WINDOW in back:
            new[WINDOW] = values[WINDOW]
    return new, {**record, "values": values, "put_back": put_back}, back


def plan_effort(settings: dict, record: dict, level, models) -> tuple[dict, dict, list[str]]:
    """The same for the effort level of each model in models. Pure."""
    per = settings.get("modelSettings", {})
    if level not in EFFORTS or not isinstance(per, dict):
        return settings, record, []
    fresh = record.get("effort_level") != level          # first time, or he changed config.json: applied to all once
    values = dict(record.get("effort") or {})
    new_per, done = dict(per), []
    for m in models:
        entry = per.get(m, {})
        if not isinstance(entry, dict):
            continue
        own = entry.get("effortLevel")
        if fresh:
            want = level
        elif own is not None:
            want = own                                    # his own pick
        else:
            want = values.get(m, level)                   # went missing, or a new model
        values[m] = want
        if own != want:
            new_per[m] = {**entry, "effortLevel": want}
            done.append("effort " + m)
    rec = {**record, "effort_level": level, "effort": values}
    return ({**settings, "modelSettings": new_per} if done else settings), rec, done


def _keep(config) -> dict:
    got = (config or {}).get("claude_keep")
    return got if isinstance(got, dict) else {}


def _size(keep: dict) -> int | None:
    n = keep.get("window")
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 100_000 else None


def _models() -> list[str]:
    from judge import MODEL_ID
    return [MODEL_ID["opus"], MODEL_ID["sonnet"]]


def apply(data_dir, config=None, path: Path | None = None, now: float | None = None) -> list[str]:
    """Runs the check once; returns the names put back."""
    try:
        if (config or {}).get("keep_settings") is False:
            return []
        p, mark = Path(path or user_settings_path()), Path(data_dir) / MARK
        if not p.parent.is_dir():            # no Claude Code on this PC
            return []
        settings, record = _read(p), _read(mark) or {}
        if settings is None:
            return []
        now = time.time() if now is None else now
        keep = _keep(config)
        new, rec, back = plan(settings, record, now, window=_size(keep), always=bool(keep))
        if keep.get("effort"):
            new, rec, more = plan_effort(new, rec, keep["effort"], _models())
            back += more
        if rec != record:                    # first, so a failed write below is never repeated for ever
            _write(mark, rec)
        if back:
            _write(p, new)
        return back
    except Exception:
        return []


def cloud_note(data_dir, config=None, path: Path | None = None, now: float | None = None) -> str | None:
    """One line for the chat when a current model has no /autocompact size on this PC, at most once every NOTE_DAYS."""
    try:
        size = _size(_keep(config))
        settings = _read(Path(path or user_settings_path())) if size else None
        if not settings or (config or {}).get("keep_settings") is False:
            return None
        per = settings.get("modelSettings")
        per = per if isinstance(per, dict) else {}
        need = [m for m in _models() if not (isinstance(per.get(m), dict) and WINDOW in per[m])]
        mark, now = Path(data_dir) / NOTE_MARK, time.time() if now is None else now
        told = _read(mark) or {}
        need = [m for m in need if now - told.get(m, 0) >= NOTE_DAYS * 86400]
        if not need:
            return None
        _write(mark, {**told, **{m: now for m in need}})
        return (f"Relay: to keep cloud chats at {size // 1000}k, type /autocompact {size // 1000}k once in a chat on "
                + " and once on ".join(need) + ". Claude saves it to your account.")
    except Exception:
        return None
