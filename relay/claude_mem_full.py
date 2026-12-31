"""claude-mem saves until the Claude limit is really used up, and prints nothing in the chat (rules 162, 195),
on his PC and friends'.

claude-mem stops early in two places: four settings (0.92 to 0.95) and a rule inside its own worker file that pauses
from 85% in the last 15 minutes of the 5-hour window. A plugin update puts that rule back, and a worker that is
already running keeps the old one. So server.py calls apply() at start and every few hours:

  1. settings.json: the four limits become "1", once per PC, only where they are missing or claude-mem's own default.
     A value someone chose themselves, and the paid extra-usage limit, are left alone. In the same step its printed
     list ("SessionStart says: ...", with an advert for its paid plan) goes off; Claude still gets the notes.
  2. the worker file of every installed version: .85 becomes 1, only where the known line is there exactly once.
  3. a worker started before its file was changed is restarted once, with claude-mem's own restart command.

Only in the Full memory tier: Light (the installer's table in Relay-Common.ps1, search by meaning off) keeps
claude-mem's own limits and worker file, and only the printed list goes off.

Only where the plugin is installed. Off: "claude_mem_full": false in config.json. Never raises.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# setting: (claude-mem's default, Relay's value)
SETTINGS = {"CLAUDE_MEM_QUOTA_THRESHOLD_FIVE_HOUR": ("0.95", "1"),
            "CLAUDE_MEM_QUOTA_THRESHOLD_SEVEN_DAY": ("0.93", "1"),
            "CLAUDE_MEM_QUOTA_THRESHOLD_SEVEN_DAY_OPUS": ("0.93", "1"),
            "CLAUDE_MEM_QUOTA_THRESHOLD_SEVEN_DAY_SONNET": ("0.92", "1"),
            "CLAUDE_MEM_CONTEXT_SHOW_TERMINAL_OUTPUT": ("true", "false")}
RULE = re.compile(rb"(=900\*1e3,[A-Za-z_$][\w$]*)=\.85,")
MARK = "claude_mem_full.json"


def _json(p: Path) -> dict:
    try:
        got = json.loads(p.read_text(encoding="utf-8-sig"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(p: Path, data: bytes) -> None:
    tmp = p.with_name(p.name + ".relay-tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)


def _light(mem: Path) -> bool:
    """The installer's own test for Light memory (Get-ClaudeMemTier)."""
    return str(_json(mem / "settings.json").get("CLAUDE_MEM_CHROMA_ENABLED", "")).lower() == "false"


def _settings(mem: Path, light: bool) -> bool:
    """True when the settings are done (nothing left to change)."""
    p = mem / "settings.json"
    s = _json(p)
    if not s or isinstance(s.get("env"), dict):      # no file yet, unreadable, or a layout this does not know
        return False
    todo = {k: ours for k, (default, ours) in SETTINGS.items() if str(s.get(k, "")).strip() in ("", default)
            and not (light and "QUOTA" in k)}
    if todo:
        _write(p, json.dumps({**s, **todo}, indent=2, ensure_ascii=False).encode("utf-8"))
    return True


def _restart(worker: Path) -> bool:
    bun = shutil.which("bun") or str(Path.home() / ".bun" / "bin" / ("bun.exe" if sys.platform == "win32" else "bun"))
    try:
        r = subprocess.run([bun, "--no-install", str(worker), "restart"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120, cwd=str(worker.parent),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def apply(data_dir, home=None, config=None, restart=_restart) -> dict:
    """What it did: {"settings": bool, "patched": n, "restarted": bool or None}."""
    out: dict = {"settings": False, "patched": 0, "restarted": None}
    try:
        if (config or {}).get("claude_mem_full") is False:
            return out
        base = Path(home) if home else Path.home()
        env = {} if home else os.environ             # a test's own folder never follows the real variables
        plugins = Path(env.get("CLAUDE_CONFIG_DIR") or base / ".claude") / "plugins"
        mem = Path(env.get("CLAUDE_MEM_DATA_DIR") or base / ".claude-mem")
        installed = sorted(plugins.glob("cache/thedotmack/claude-mem/*/scripts/worker-service.cjs"))
        if not installed:
            return out
        mark_file = Path(data_dir) / MARK
        mark = _json(mark_file)
        light = _light(mem)
        done = mark.get("settings")     # "light": only the quiet one, so a later move to Full still sets the limits
        if done is not True and not (light and done):
            out["settings"] = _settings(mem, light)
            mark["settings"] = "light" if light and out["settings"] else out["settings"]
        workers = [] if light else [*installed, plugins / "marketplaces/thedotmack/plugin/scripts/worker-service.cjs"]
        for p in workers:
            try:
                new, n = RULE.subn(rb"\1=1,", p.read_bytes())
                if n == 1:
                    _write(p, new)
                    out["patched"] += 1
            except OSError:
                pass
        pid = _json(mem / "worker.pid")
        newest = max(installed, key=lambda p: p.stat().st_mtime)
        changed = newest.stat().st_mtime
        started = datetime.fromisoformat(str(pid["startedAt"]).replace("Z", "+00:00")).timestamp() if pid.get("startedAt") else None
        if not light and started and started < changed and mark.get("restarted_for") != changed:
            mark["restarted_for"] = changed           # once per change, whether or not it worked
            out["restarted"] = restart(newest)
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        _write(mark_file, json.dumps(mark).encode("utf-8"))
    except Exception as e:
        out["error"] = type(e).__name__
    return out


if __name__ == "__main__":
    import relay
    print(apply(Path(__file__).parent / "data", config=relay.load_config()))
