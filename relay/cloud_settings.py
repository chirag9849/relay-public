"""Copy the cloud-safe part of the user's Claude Code settings into a repo (`relay cloud-settings`).

Claude Code cloud chats do not read ~/.claude/settings.json; they only read .claude/settings.json committed in the
repo. This copies `autoCompactWindow` and the `env` entries that are safe anywhere (no local paths, no secrets).
It never commits or pushes. Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

SECRET_NAME_RE = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|AUTH|CREDENTIAL", re.I)
LOCAL_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]|\\|^[/~]")
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}
MAX_DEPTH = 3
KIT_SRC = Path(__file__).resolve().parent / "cloud_kit"
KIT_FILES = ("route.py", "handoff.py", "agent_model.py")
KIT_REL = ".claude/relay-cloud"
NL = chr(10)
KIT_MARK = "relay-cloud/"
CLOUD_MD = Path(__file__).resolve().parent / "cloud" / "CLAUDE.cloud.md"
VERSION_RE = re.compile(r"^KIT_VERSION = (\d+)", re.M)
# Helpers with no model named run on Sonnet, in every chat (owner, 14 Dec 2026, message 266). Only a default: a model
# named on the Agent call or in an agent's own file still wins, so "OPUS NEEDED" helpers keep Opus.
HELPER_ENV = {"CLAUDE_CODE_SUBAGENT_MODEL": "sonnet"}
# The compaction window (rule 85) for every model in every cloud chat. A chat with more than one repo starts above them
# and reads no repo's settings file, and a window saved with /autocompact covers one model only, so each new model fell
# back to about 400k there (rule 241, 22 Dec 2026). While this is set, /autocompact cannot change the size.
# Only in the script a person pastes into a cloud environment, never in a repo (rule 242).
WINDOW_ENV = {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "300000"}


def _hook(script: str) -> dict:
    # fails open: no python3 (Windows) or any error means "do nothing"
    return {"type": "command", "command": f'python3 "$CLAUDE_PROJECT_DIR/{KIT_REL}/{script}" 2>/dev/null || exit 0',
            "timeout": 5}


KIT_HOOKS = {
    "UserPromptSubmit": [{"hooks": [_hook("route.py")]}, {"hooks": [_hook("handoff.py")]}],
    "PreToolUse": [{"matcher": "Agent", "hooks": [_hook("agent_model.py")]}],
}


def _ours(entry) -> bool:
    return KIT_MARK in json.dumps(entry)


def _kit_version(path: Path) -> int:
    try:
        m = VERSION_RE.search(path.read_text(encoding="utf-8"))
        return int(m.group(1)) if m else 0
    except OSError:
        return -1


def user_settings_path() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else Path.home() / ".claude") / "settings.json"


def looks_local_path(value) -> bool:
    return isinstance(value, str) and bool(LOCAL_PATH_RE.search(value.strip()))


def cloud_safe(settings: dict) -> dict:
    out: dict = {}
    if "autoCompactWindow" in settings:
        out["autoCompactWindow"] = settings["autoCompactWindow"]
    env = {k: v for k, v in (settings.get("env") or {}).items()
           if not SECRET_NAME_RE.search(k) and not looks_local_path(v)}
    for k in WINDOW_ENV:                         # autoCompactWindow above does this job; the variable would stop
        env.pop(k, None)                         # /autocompact from saving a size to the Claude account (rule 242)
    for k, v in HELPER_ENV.items():              # every repo gets the helper default, even if the user's file has none
        env.setdefault(k, v)
    if env:
        out["env"] = env
    return out


def _has_local_path(node) -> bool:
    if isinstance(node, dict):
        return any(_has_local_path(v) for v in node.values())
    if isinstance(node, list):
        return any(_has_local_path(v) for v in node)
    return looks_local_path(node)


def plan(repo: Path, safe: dict) -> dict:
    """What would change in <repo>/.claude: settings.json (keys, kit hooks) and the kit scripts.
    Returns state (ok/missing/stale/error), new settings text, kit files to copy, warnings."""
    repo = Path(repo)
    f = repo / ".claude" / "settings.json"
    warnings: list[str] = []
    if f.is_file():
        try:
            cur = json.loads(f.read_text(encoding="utf-8-sig"))
            if not isinstance(cur, dict):
                raise ValueError("not an object")
        except ValueError as e:
            return {"file": f, "state": "error", "text": None, "kit": [], "warnings": [f"cannot read {f}: {e}"]}
    else:
        cur = {}
    # the kit's own hooks are ours; any other hook or local path breaks in cloud chats
    theirs = {k: [e for e in v if not _ours(e)] for k, v in (cur.get("hooks") or {}).items()}
    theirs = {k: v for k, v in theirs.items() if v}
    rest = {k: v for k, v in cur.items() if k != "hooks"}
    if theirs or _has_local_path(rest):
        warnings.append(f"{f} holds hooks or local paths, which break in cloud chats; "
                        f"move them to .claude/settings.local.json (git-ignored)")
    new = dict(cur)
    if "autoCompactWindow" in safe:
        new["autoCompactWindow"] = safe["autoCompactWindow"]
    if "env" in safe:
        env = dict(new.get("env") or {})
        env.update(safe["env"])
        for k in WINDOW_ENV:                     # an earlier version wrote it; a different size is someone's own
            if env.get(k) == str(new.get("autoCompactWindow")):
                del env[k]
        new["env"] = env
    hooks = dict(theirs)
    for ev, entries in KIT_HOOKS.items():
        hooks[ev] = hooks.get(ev, []) + entries
    new["hooks"] = hooks
    kit = []
    for name in KIT_FILES:
        src, dest = KIT_SRC / name, repo / ".claude" / "relay-cloud" / name
        if _kit_version(dest) < _kit_version(src):
            kit.append((src, dest))
    if new == cur and f.is_file() and not kit:
        return {"file": f, "state": "ok", "text": None, "kit": [], "warnings": warnings}
    missing = (not f.is_file() or "hooks" not in cur or any(not d.is_file() for _, d in kit)
               or any(k not in cur for k in safe if k != "env")
               or any(k not in (cur.get("env") or {}) for k in safe.get("env", {})))
    return {"file": f, "state": "missing" if missing else "stale",
            "text": json.dumps(new, indent=2) + "\n" if new != cur or not f.is_file() else None,
            "kit": kit, "warnings": warnings}


def find_repos(roots, depth: int = MAX_DEPTH) -> list[Path]:
    found: list[Path] = []

    def walk(d: Path, level: int):
        if (d / ".git").exists():
            found.append(d)
            return
        if level >= depth:
            return
        try:
            kids = sorted(p for p in d.iterdir() if p.is_dir() and p.name not in SKIP_DIRS)
        except OSError:
            return
        for k in kids:
            walk(k, level + 1)

    for r in roots:
        if Path(r).is_dir():
            walk(Path(r), 0)
    return found


def run(paths, check: bool = False, settings_file: Path | None = None, out=print) -> int:
    src = settings_file or user_settings_path()
    try:
        safe = cloud_safe(json.loads(Path(src).read_text(encoding="utf-8-sig")))
    except (OSError, ValueError) as e:
        out(f"Cannot read your settings {src}: {e}")
        return 2
    if not safe:
        out("Nothing cloud-safe in your settings.")
        return 0
    bad = changed = 0
    for repo in paths:
        p = plan(repo, safe)
        for w in p["warnings"]:
            out("warning: " + w)
        if p["state"] == "error":
            bad += 1
        elif p["state"] == "ok":
            out(f"up to date: {repo}")
        elif check:
            out(f"{p['state']}: {repo}")
            bad += 1
        else:
            p["file"].parent.mkdir(parents=True, exist_ok=True)
            if p["text"]:
                p["file"].write_text(p["text"], encoding="utf-8")
            for src, dest in p["kit"]:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(src.read_bytes())
            out(f"changed: {repo}")
            changed += 1
    if changed:
        out("Commit and push these so cloud chats get them.")
    return 1 if bad else 0


def settings_merge_lines() -> list[str]:
    """Bash lines that add HELPER_ENV and WINDOW_ENV to ~/.claude/settings.json, keeping every other key and any value already set.
    A file that is not valid JSON is left alone; any error does nothing (|| true), so a setup script never fails here."""
    pairs = ", ".join(f'"{k}": "{v}"' for k, v in {**HELPER_ENV, **WINDOW_ENV}.items())
    return [
        "python3 - <<'RELAY_SETTINGS_END' || true",
        "import json, os",
        'p = os.path.expanduser("~/.claude/settings.json")',
        "d = {}",
        "if os.path.exists(p):",
        "    try:",
        '        d = json.load(open(p, encoding="utf-8"))',
        "    except ValueError:",
        "        d = None",
        'if isinstance(d, dict) and isinstance(d.setdefault("env", {}), dict):',
        "    for k, v in {" + pairs + "}.items():",
        '        d["env"].setdefault(k, v)',
        "    os.makedirs(os.path.dirname(p), exist_ok=True)",
        '    tmp = p + ".relay-tmp"',
        '    with open(tmp, "w", encoding="utf-8") as f:',
        "        json.dump(d, f, indent=2)",
        "    os.replace(tmp, p)",
        "RELAY_SETTINGS_END",
    ]


def setup_script() -> str:
    """A bash setup script for the claude.ai cloud environment (Settings, root setup script), plus the env line to paste.
    Only a placeholder for the key; the real value is typed into the environment's variables in the claude.ai UI."""
    md = CLOUD_MD.read_text(encoding="utf-8").rstrip(NL)
    return NL.join([
        "#!/bin/bash",
        "# Relay: global rules for cloud chats. Paste into the cloud environment's setup script.",
        "mkdir -p ~/.claude",
        "cat > ~/.claude/CLAUDE.md <<'RELAY_CLAUDE_MD_END'",
        md,
        "RELAY_CLAUDE_MD_END",
        "",
        "# Helpers with no model named run on Sonnet, and chats compact at 300k on every model (only added when missing).",
        *settings_merge_lines(),
        "",
        "# Environment variables to add in the same environment (optional; the Haiku check in the kit):",
        "#   RELAY_ANTHROPIC_API_KEY=<your key>",
        "# Anyone who can use that environment can read its variables, so use a key with a spend limit.",
        ""])


def cli(path: str | None, all_repos: bool, check: bool, roots=(), script: bool = False) -> int:
    if script:
        print(setup_script())
        return 0
    if all_repos:
        paths = find_repos(roots)
        if not paths:
            print("No repos found. Set cloud_settings_roots in config.local.json.")
            return 0
    else:
        paths = [Path(path or ".").resolve()]
    return run(paths, check=check)


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1] if len(sys.argv) > 1 else None, False, False))
