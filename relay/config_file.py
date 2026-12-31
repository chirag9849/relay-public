"""Relay's settings as the server sees them: config.json with config.local.json laid over it.

Standard library only and quick to import, so the Claude Code hooks and budget.py can use it on every run without
loading relay.py (about 70 ms). The merge is the same as relay.load_config: a section that is an object in both files
is updated key by key, anything else in config.local.json replaces the value. Errors in config.json are the caller's
to handle (OSError for a missing file, ValueError for bad JSON or a file that is not one object). A config.local.json
that cannot be read is an error only with strict=True (the server's way); the hooks and budget.py pass strict=False
and then use config.json alone, as they did before they read config.local.json (2 Dec 2026), never an empty config,
with smart_router.plan on so that no API key is spent;
with strict=False a local value that would replace one of config.json's sections with something that is not an
object (null, a list, a number) is skipped, so a hook never meets a section of the wrong type.
"""
from __future__ import annotations

import json
from pathlib import Path


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))     # utf-8-sig: Notepad may save a byte order mark
    except RecursionError:                                         # nested too deep to be a real settings file
        raise ValueError(f"{path.name} is nested too deeply to be a settings file") from None
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must hold one JSON object")
    return data


def load(folder, strict: bool = True) -> dict:
    """config.json in folder, with config.local.json (git-ignored, this PC's own values) laid over it."""
    folder = Path(folder)
    cfg = _read(folder / "config.json")
    local = folder / "config.local.json"
    if local.is_file():
        try:
            over = _read(local)
        except (OSError, ValueError):
            if strict:
                raise
            # a broken local file: config.json alone, never {}. It may have said "my plan, not my key": so it is the plan,
            cfg.setdefault("smart_router", {})["plan"] = True      # and nothing is spent until the file is fixed
            return cfg
        for k, v in over.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            elif not strict and isinstance(cfg.get(k), dict):
                continue                         # a section the hooks read as an object stays config.json's object
            else:
                cfg[k] = v
    return cfg
