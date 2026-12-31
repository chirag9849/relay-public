r"""Small helper the Relay installer and uninstaller call (Python standard library only).

PowerShell 5.1 is poor at editing JSON without reordering or dropping keys, so the edits to the user's own
files (settings.json, .claude.json, CLAUDE.md, config.json) are done here. Every command is safe to run again.

    python relay_setup.py settings-add    --settings F --python PY --relay DIR [--backup]
    python relay_setup.py settings-remove --settings F --relay DIR
    python relay_setup.py claude-md-add    --file F --section SECTION.md
    python relay_setup.py claude-md-remove --file F
    python relay_setup.py mcp-add          --file <profile>\.claude.json --python PY --relay DIR
    python relay_setup.py mcp-remove       --file <profile>\.claude.json --relay DIR
    python relay_setup.py config-init      --config F --shared on|off
    python relay_setup.py config-upgrade   --config F --defaults F
    python relay_setup.py statusline-add    --settings F --python PY --relay DIR [--wrap]
    python relay_setup.py statusline-remove --settings F --relay DIR
    python relay_setup.py statusline-check  --settings F --relay DIR
    python relay_setup.py free-models-apply --relay DIR [--owner] [--providers groq]
    python relay_setup.py parts-get    --relay DIR --platform windows|mac [--save]
    python relay_setup.py parts-set    --relay DIR --platform P --parts all|none|code,extras,...
    python relay_setup.py parts-menu   --platform P --current LIST
    python relay_setup.py parts-answer --platform P --current LIST --answer TEXT

Exit codes: 0 done (or nothing to do), 2 a file could not be read or understood (nothing was changed).
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

START_MARK = "<!-- relay-pack start -->"
END_MARK = "<!-- relay-pack end -->"
AUTO_COMPACT = 300000
# Helper agents on Sonnet: an A/B test on two coding tasks gave the same quality as Opus at 64 to 73% less cost.
SUBAGENT_ENV = "CLAUDE_CODE_SUBAGENT_MODEL"
SUBAGENT_MODEL = "sonnet"
# live_rules.py brings CLAUDE.md changes (such as a Relay update) into chats that were already open.
HOOKS = (("UserPromptSubmit", "route_hook.py"), ("UserPromptSubmit", "live_rules.py"), ("UserPromptSubmit", "handoff_hook.py"), ("Stop", "turn_done_hook.py"),
         ("PreToolUse", "agent_model_hook.py"))
# handoff_hook.py suggests a cheaper helper for specified work (one Haiku question, only on an Opus chat).
# agent_model_hook.py keeps helper agents off Opus; it only needs to see Agent calls
MATCHERS = {"agent_model_hook.py": "Agent"}
# set only where the user has no value; the ones Relay set are noted in ADDED_FILE so Uninstall can take them back
ENV_DEFAULTS = {"BASH_MAX_OUTPUT_LENGTH": "20000", "MCP_TOOL_TIMEOUT": "600000"}
ADDED_FILE = "settings_added.json"
KEPT_FILE = os.path.join("data", "keep_settings.json")   # what keep_settings.py puts back when it goes missing
# The folders Claude Code loads add-ons from. It splits this with the system's path separator (";" on Windows).
PLUGIN_ENV = "CLAUDE_CODE_PLUGIN_DIRS"
BACKUP_SUFFIX = ".bak-relay"


class SetupError(Exception):
    pass


def _hook_path(relay_dir: str, script: str) -> str:
    return os.path.join(relay_dir, "hooks", script)


def hook_command(python_exe: str, path: str) -> str:
    """The command Claude Code runs for one hook. `|| exit 0` keeps a missing hook file or a missing Python from ever
    blocking a message: Python exits 2 for a missing script (Claude Code reads 2 as "block the prompt" or "do not
    stop"), and the shell gives 9009 (cmd.exe) or 127 (Git Bash) for a missing python.exe. `A || B` and `exit 0` mean
    the same in cmd.exe and in bash, whichever one Claude Code runs the command with on Windows, and with exit 0
    Claude Code shows nothing (it ignores stderr then). A real run of the hook exits 0, so B never runs."""
    return f'"{python_exe}" "{path}" || exit 0'


def _flat(s: str) -> str:
    return s.replace("/", "\\").replace("\\\\", "\\").lower()


def _command_mentions(command, path: str) -> bool:
    """True when a hook command runs this script (the python path in front may differ)."""
    return isinstance(command, str) and _flat(path) in _flat(command)


def load_settings(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            text = f.read()
    except OSError as e:
        raise SetupError(f"cannot read {path}: {e}")
    except UnicodeDecodeError:   # Windows PowerShell's ">" writes UTF-16
        raise SetupError(f"{path} is not saved as UTF-8 text; left untouched")
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError as e:
        raise SetupError(f"{path} is not valid JSON ({e}); left untouched")
    if not isinstance(data, dict):
        raise SetupError(f"{path} does not hold a JSON object; left untouched")
    return data


def save_settings(path: str, data: dict) -> None:
    try:
        raw = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    except UnicodeEncodeError:  # half of an emoji (a lone surrogate) in a value: it can only be written as an escape
        raw = (json.dumps(data, indent=2) + "\n").encode("ascii")
    real = os.path.realpath(path)  # a linked file stays a link
    os.makedirs(os.path.dirname(real), exist_ok=True)
    tmp = real + ".relay-tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())     # a power cut must not leave a blank file
        os.replace(tmp, real)
    except OSError:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def add_to_settings(data: dict, python_exe: str, relay_dir: str) -> list[str]:
    """Merge our keys into the user's settings in place; return plain-words notes of what changed."""
    notes: list[str] = []
    if "autoCompactWindow" not in data:
        data["autoCompactWindow"] = AUTO_COMPACT
        notes.append(f"set autoCompactWindow to {AUTO_COMPACT} (you had none)")
    else:
        notes.append(f"kept your autoCompactWindow ({data['autoCompactWindow']})")
    env = data.get("env")
    if env is None:
        env = data["env"] = {}
    if not isinstance(env, dict):
        raise SetupError("the 'env' entry in settings.json is not an object; left untouched")
    if SUBAGENT_ENV not in env:
        env[SUBAGENT_ENV] = SUBAGENT_MODEL
        notes.append(f"set helper agents to {SUBAGENT_MODEL} ({SUBAGENT_ENV}; you had none)")
    else:
        notes.append(f"kept your helper agent model ({env[SUBAGENT_ENV]})")
    for name, value in ENV_DEFAULTS.items():
        if name not in env:
            env[name] = value
            notes.append(f"set {name} to {value} (you had none)")
        else:
            notes.append(f"kept your {name} ({env[name]})")
    notes.append(_add_plugin_dir(env, relay_dir))
    hooks = data.get("hooks")
    if hooks is None:
        hooks = data["hooks"] = {}
    if not isinstance(hooks, dict):
        raise SetupError("the 'hooks' entry in settings.json is not an object; left untouched")
    for event, script in HOOKS:
        path = _hook_path(relay_dir, script)
        groups = hooks.get(event)
        if groups is None:
            groups = hooks[event] = []
        if not isinstance(groups, list):
            raise SetupError(f"hooks.{event} in settings.json is not a list; left untouched")
        command = hook_command(python_exe, path)
        if any(_group_has(g, path) for g in groups):
            # an older install wrote the command without `|| exit 0`: bring it up to date
            old = [h for g in groups if isinstance(g, dict) for h in (g.get("hooks") or [])
                   if isinstance(h, dict) and _command_mentions(h.get("command"), path) and h.get("command") != command]
            for h in old:
                h["command"] = command
            notes.append(f"updated the {event} hook for {script}" if old else f"{event} hook for {script} was already there")
            continue
        group = {"hooks": [{"type": "command", "command": command, "timeout": 5}]}
        if script in MATCHERS:
            group = {"matcher": MATCHERS[script], **group}
        groups.append(group)
        notes.append(f"added the {event} hook for {script}")
    return notes


def _addon_dir(relay_dir: str) -> str:
    return os.path.join(relay_dir, "mod", "relay-router")


def _same_path(a: str, b: str) -> bool:
    return _flat(a.strip()).rstrip("\\") == _flat(b).rstrip("\\")


def _add_plugin_dir(env: dict, relay_dir: str) -> str:
    mine = _addon_dir(relay_dir)
    if os.pathsep in mine:
        return ("did not add the Relay add-on for the Code tab: the install folder has a semicolon in its name, "
                "which Claude Code reads as two folders")
    old = env.get(PLUGIN_ENV)
    if old is None or (isinstance(old, str) and not old.strip()):
        env[PLUGIN_ENV] = mine
    elif not isinstance(old, str):
        return f"kept your {PLUGIN_ENV} (it is not text), so the Relay add-on for the Code tab was not added"
    elif any(_same_path(p, mine) for p in old.split(os.pathsep)):
        return "the Relay add-on for the Code tab was already listed"
    else:
        env[PLUGIN_ENV] = old.rstrip(os.pathsep) + os.pathsep + mine
    return f"added the Relay add-on for the Code tab to {PLUGIN_ENV}"


def _remove_env(data: dict, relay_dir: str, added: dict) -> list[str]:
    """Take back the add-on folder, and each value Relay set that still reads as Relay left it."""
    notes: list[str] = []
    env = data.get("env")
    if not isinstance(env, dict):
        return notes
    for name, value in added.items():
        if name in ENV_DEFAULTS and env.get(name) == value:
            del env[name]
            notes.append(f"removed {name} (Relay had set it)")
    old = env.get(PLUGIN_ENV)
    if isinstance(old, str):
        parts = old.split(os.pathsep)
        kept = [p for p in parts if not _same_path(p, _addon_dir(relay_dir))]
        if len(kept) != len(parts):
            if any(p.strip() for p in kept):
                env[PLUGIN_ENV] = os.pathsep.join(kept)
            else:
                del env[PLUGIN_ENV]
            notes.append(f"removed the Relay add-on from {PLUGIN_ENV}")
    return notes


def _load_added(relay_dir: str) -> dict:
    try:
        with open(os.path.join(relay_dir, ADDED_FILE), "r", encoding="utf-8") as f:
            added = json.load(f)
    except (OSError, ValueError):
        return {}
    return added if isinstance(added, dict) else {}


def write_addon_dir(relay_dir: str) -> None:
    """Tell the Code tab add-on where Relay is installed (the pack ships relay-dir.ts with an empty path).
    json.dumps gives an ASCII string literal that TypeScript reads back exactly, whatever the folder is called."""
    path = os.path.join(_addon_dir(relay_dir), "hooks", "relay-dir.ts")
    if not os.path.isdir(os.path.dirname(path)):
        return
    _write_text(path, "// Written by the Relay installer (relay_setup.py settings-add): the folder Relay is installed in.\n"
                      f"export const RELAY_DIR = {json.dumps(relay_dir.replace(os.sep, '/'))}\n", "\n")


def _group_has(group, path: str) -> bool:
    if not isinstance(group, dict):
        return False
    for h in group.get("hooks") or []:
        if isinstance(h, dict) and _command_mentions(h.get("command"), path):
            return True
    return False


def _forget_kept(relay_dir: str, names) -> None:
    """Relay may go on running (only its Claude Code part was removed): it must not put these back."""
    path = os.path.join(relay_dir, KEPT_FILE)
    try:
        with open(path, "r", encoding="utf-8") as f:
            record = json.load(f)
        values = record["values"]
        left = {k: v for k, v in values.items() if k not in names}
        if left != values:
            save_settings(path, {**record, "values": left})
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass    # no record: nothing would come back


def remove_from_settings(data: dict, relay_dir: str, added: dict | None = None) -> list[str]:
    """Remove only what Relay added: the hook entries that run our scripts from this install folder, its add-on
    folder, and the values in `added` (what settings-add noted) that are still unchanged."""
    env_notes = _remove_env(data, relay_dir, added or {})
    notes: list[str] = []
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return env_notes + ["no hooks in settings.json"]
    for event, script in HOOKS:
        path = _hook_path(relay_dir, script)
        groups = hooks.get(event)
        if not isinstance(groups, list):
            continue
        kept_groups = []
        removed = 0
        for g in groups:
            if not isinstance(g, dict) or not isinstance(g.get("hooks"), list):
                kept_groups.append(g)
                continue
            kept = [h for h in g["hooks"] if not (isinstance(h, dict) and _command_mentions(h.get("command"), path))]
            removed += len(g["hooks"]) - len(kept)
            if kept:
                g["hooks"] = kept
                kept_groups.append(g)
            elif len(kept) != len(g["hooks"]):
                continue  # the group held only our hook: drop the whole group
            else:
                kept_groups.append(g)
        if removed:
            notes.append(f"removed the {event} hook for {script}")
            if kept_groups:
                hooks[event] = kept_groups
            else:
                del hooks[event]
    if not notes:
        notes.append("none of our hooks were in settings.json")
    return env_notes + notes


def cmd_settings_add(a) -> int:
    write_addon_dir(a.relay)  # first: an update has just copied the empty one over it
    data = load_settings(a.settings)
    if a.backup and os.path.exists(a.settings):
        bak = a.settings + BACKUP_SUFFIX
        if not os.path.exists(bak):  # keep the first copy: it is the file as it was before Relay
            shutil.copy2(a.settings, bak)
            print(f"backed up settings.json to {os.path.basename(bak)}")
        else:
            print(f"{os.path.basename(bak)} already exists, kept it")
    before = json.dumps(data, sort_keys=True)
    had = set(data["env"]) if isinstance(data.get("env"), dict) else set()
    notes = add_to_settings(data, a.python, a.relay)
    if json.dumps(data, sort_keys=True) != before or not os.path.exists(a.settings):
        save_settings(a.settings, data)
    new = {name: value for name, value in ENV_DEFAULTS.items() if name not in had}
    if new:  # a later run adds nothing, so the first note stays
        os.makedirs(a.relay, exist_ok=True)
        save_settings(os.path.join(a.relay, ADDED_FILE), {**_load_added(a.relay), **new})
    for n in notes:
        print(n)
    return 0


def cmd_settings_remove(a) -> int:
    if not os.path.exists(a.settings):
        print("no settings.json, nothing to remove")
        return 0
    data = load_settings(a.settings)
    before = json.dumps(data, sort_keys=True)
    had = set(data["env"]) if isinstance(data.get("env"), dict) else set()
    notes = remove_from_settings(data, a.relay, _load_added(a.relay))
    if json.dumps(data, sort_keys=True) != before:
        save_settings(a.settings, data)
    _forget_kept(a.relay, had - set(data.get("env") or {}))
    for n in notes:
        print(n)
    return 0


# ---- .claude.json: the Relay tools (MCP server). This is Claude Code's main state file: only mcpServers.relay
# is ever touched, every other key is written back as read, and a file that cannot be understood is left alone.

def _program_gone(program) -> bool:
    """True when a saved command starts a program that is no longer on this PC (Python was upgraded and the old folder
    removed). The hooks get the new path on every setup; the tools and the status line kept the old one and died quietly."""
    if not isinstance(program, str) or not program.strip():
        return True
    return not os.path.exists(program) and shutil.which(program) is None


def _mcp_script(relay_dir: str) -> str:
    return os.path.join(relay_dir, "mcp_server.py")


def _not_json(word: str):
    raise ValueError(f"{word} is not allowed in JSON")


def _load_state(path: str) -> tuple[dict, dict]:
    """(the whole file, its mcpServers or {})."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.loads(f.read(), parse_constant=_not_json)
    except OSError as e:
        raise SetupError(f"cannot read {path}: {e}")
    except ValueError as e:  # also bytes that are not UTF-8
        raise SetupError(f"{path} is not valid JSON ({e}); left untouched")
    if not isinstance(data, dict):
        raise SetupError(f"{path} does not hold a JSON object; left untouched")
    servers = data.get("mcpServers")
    if servers is None:
        servers = {}
    if not isinstance(servers, dict):
        raise SetupError(f"the 'mcpServers' entry in {path} is not an object; left untouched")
    return data, servers


def _save_state(path: str, data: dict) -> None:
    """Write beside the file, then swap it in, so the file is never half written."""
    try:
        try:
            raw = (json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
        except UnicodeEncodeError:  # half of an emoji in a saved message: it can only be written as an escape
            raw = (json.dumps(data, indent=2, allow_nan=False) + "\n").encode("ascii")
    except ValueError as e:
        raise SetupError(f"cannot rewrite {path} exactly ({e}); left untouched")
    real = os.path.realpath(path)  # a linked file stays a link
    tmp = real + ".relay-tmp"
    try:
        os.makedirs(os.path.dirname(real), exist_ok=True)
        with open(tmp, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())     # a power cut must not leave a blank file
        os.replace(tmp, real)
    except OSError as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise SetupError(f"cannot write {path} ({e}); left untouched. Close Claude and try again")


def _is_our_server(entry, relay_dir: str) -> bool:
    args = entry.get("args") if isinstance(entry, dict) else None
    return (isinstance(args, list) and len(args) == 1 and isinstance(args[0], str)
            and _same_path(args[0], _mcp_script(relay_dir)))


def cmd_mcp_add(a) -> int:
    exists = os.path.exists(a.file)
    data, servers = _load_state(a.file) if exists else ({}, {})
    if "relay" in servers:
        if _is_our_server(servers["relay"], a.relay):
            if _program_gone(servers["relay"].get("command")) and servers["relay"].get("command") != a.python:
                servers["relay"]["command"] = a.python
                _save_state(a.file, data)
                print("the Relay tools pointed at a Python that is gone: they now use this one")
            else:
                print("the Relay tools were already added")
        else:
            print("you already have your own MCP server called relay: kept yours, so the Relay tools were not added")
        return 0
    if exists:
        bak = a.file + BACKUP_SUFFIX
        if not os.path.exists(bak):  # keep the first copy: it is the file as it was before Relay
            shutil.copy2(a.file, bak)
            print(f"backed up {os.path.basename(a.file)} to {os.path.basename(bak)}")
    servers["relay"] = {"type": "stdio", "command": a.python, "args": [_mcp_script(a.relay)], "env": {}}
    data["mcpServers"] = servers
    _save_state(a.file, data)
    print("added the Relay tools to Claude Code (MCP server 'relay')")
    return 0


def cmd_mcp_remove(a) -> int:
    if not os.path.exists(a.file):
        print(f"no {os.path.basename(a.file)}, nothing to remove")
        return 0
    data, servers = _load_state(a.file)
    if "relay" not in servers:
        print("the Relay tools were not there")
    elif not _is_our_server(servers["relay"], a.relay):
        print("the MCP server called relay is not the one from this install, so it was left as it is")
    else:
        del servers["relay"]
        _save_state(a.file, data)
        print("removed the Relay tools from Claude Code")
    return 0


# ---- CLAUDE.md block

def _read_text(path: str) -> tuple[str, str]:
    """(text with \\n newlines, the file's own newline style)."""
    if not os.path.exists(path):
        return "", "\n"
    with open(path, "rb") as f:
        raw = f.read()
    text = raw.decode("utf-8-sig")
    nl = "\r\n" if "\r\n" in text else "\n"
    return text.replace("\r\n", "\n"), nl


def _write_text(path: str, text: str, nl: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as f:
        f.write(text.replace("\n", nl).encode("utf-8"))


_BLOCK_RE = re.compile(re.escape(START_MARK) + r".*?" + re.escape(END_MARK) + r"\n?", re.S)


def add_block(text: str, section: str) -> str:
    block = f"{START_MARK}\n{section.strip()}\n{END_MARK}\n"
    if _BLOCK_RE.search(text):
        return _BLOCK_RE.sub(lambda m: block, text, count=1)
    if text and not text.endswith("\n"):
        text += "\n"
    if text.strip():
        text += "\n"
    return text + block


def remove_block(text: str) -> str:
    m = _BLOCK_RE.search(text)
    if not m:
        return text
    before, after = text[:m.start()], text[m.end():]
    before = before.rstrip("\n")
    after = after.lstrip("\n")
    if before and after:
        return before + "\n\n" + after
    if before:
        return before + "\n"
    return after


def cmd_claude_md_add(a) -> int:
    with open(a.section, "r", encoding="utf-8") as f:
        section = f.read()
    text, nl = _read_text(a.file)
    new = add_block(text, section)
    if new == text:
        print("CLAUDE.md already has the Relay block, nothing to change")
        return 0
    had = _BLOCK_RE.search(text) is not None
    _write_text(a.file, new, nl)
    print("updated the Relay block in CLAUDE.md" if had else "added the Relay block to CLAUDE.md")
    return 0


def cmd_claude_md_remove(a) -> int:
    if not os.path.exists(a.file):
        print("no CLAUDE.md, nothing to remove")
        return 0
    text, nl = _read_text(a.file)
    new = remove_block(text)
    if new == text:
        print("no Relay block in CLAUDE.md")
        return 0
    if new.strip():
        _write_text(a.file, new, nl)
    else:
        os.remove(a.file)  # the file only held our block, so we made it
    print("removed the Relay block from CLAUDE.md")
    return 0


# ---- config.json

# sections added after the first packs; an update keeps config.json, so an older one lacks them
# switch: real steps for the switch question (5.2, rule 219); picker: the one fixed picker of the final version (rule 236)
UPGRADE_SECTIONS = ("judge", "shared", "helpers", "switch", "picker", "claude_keep", "claude_mem_full")
# keys added later inside router_v5: added when missing, never changed (the values friends get from a new pack)
ROUTER_V5_KEYS = {"send_private": False, "code_followups": "chat", "first_haiku_min": 0.92,
                  "first_effort": {"haiku": "high"}}


def _load_config(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        raise SetupError(f"cannot read {path}: {e}")


def _save_config(path: str, cfg: dict) -> None:
    tmp = path + ".relay-tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


# Free providers Relay shipped before 28 Dec 2026 (rule 250: one provider, Groq). Their keys are never touched.
RETIRED_PROVIDERS = ("gemini", "gemini-lite", "openrouter", "openrouter-auto", "cerebras", "cloudflare")


def _provider_list(old, new) -> list:
    """The pack's providers (a person's own on / off choice for one stays), then the person's own other ones."""
    old = [p for p in old if isinstance(p, dict)]
    names = [p.get("name") for p in new]
    out = []
    for p in new:
        mine = next((o for o in old if o.get("name") == p.get("name")), {})
        out.append({**p, **({"enabled": mine["enabled"]} if "enabled" in mine else {})})
    return out + [o for o in old if o.get("name") not in names and o.get("name") not in RETIRED_PROVIDERS]


def _upgrade_providers(cfg: dict, new: dict) -> str:
    """Moves an older copy to the pack's free providers (offload.providers and cloud). Every other offload setting and
    the on / off choice stay. Returns "" (nothing to do), "changed" or "retired" (an old provider was taken out)."""
    noff = new.get("offload")
    if isinstance(noff, dict) and not isinstance(cfg.get("offload"), dict):
        cfg["offload"] = noff
        return "changed"
    res = ""
    for old_in, new_in, key in ((cfg.get("offload"), noff, "providers"), (cfg, new, "cloud")):
        if not isinstance(old_in, dict) or not isinstance(new_in, dict) or not isinstance(new_in.get(key), list):
            continue
        old = old_in.get(key) if isinstance(old_in.get(key), list) else []
        now = _provider_list(old, new_in[key])
        if now != old:
            old_in[key] = now
            gone = any(isinstance(o, dict) and o.get("name") in RETIRED_PROVIDERS and o not in now for o in old)
            res = "retired" if gone or res == "retired" else "changed"
    return res


def cmd_config_upgrade(a) -> int:
    """Add the sections this pack has and an older config.json lacks. A section that is there is never changed, except
    the list of free providers (_upgrade_providers)."""
    cfg, new = _load_config(a.config), _load_config(a.defaults)
    if not isinstance(cfg, dict):
        raise SetupError(f"{a.config} does not hold a JSON object; left untouched")
    added = [s for s in UPGRADE_SECTIONS if s not in cfg and s in new]
    # "savings" (the daily saving totals, 4.8) is a new key inside the "shared" section older installs already have
    savings = (isinstance(cfg.get("shared"), dict) and "savings" not in cfg["shared"]
               and isinstance(new.get("shared"), dict) and "savings" in new["shared"])
    r5 = cfg.get("router_v5")
    r5_new = {}
    if isinstance(r5, dict):
        # the first pack shipped code_followups "lr" and had no send_private: that is a shipped value, not a choice
        if r5.get("code_followups") == "lr" and "send_private" not in r5:
            r5_new["code_followups"] = ROUTER_V5_KEYS["code_followups"]
        r5_new.update({k: v for k, v in ROUTER_V5_KEYS.items() if k not in r5 and k not in r5_new})
    # learning.closed (rule 236, final version): a pack that ships it true closes learning in an installed copy too.
    # One way only: an update never opens learning that is closed, and a pack without it changes nothing.
    lr = cfg.get("learning")
    close = (isinstance(new.get("learning"), dict) and new["learning"].get("closed") is True
             and (not isinstance(lr, dict) or lr.get("closed") is not True))
    provs = _upgrade_providers(cfg, new)
    # smart_router.plan: added when missing, never changed. config.local.json (the installer's choice) still wins.
    sr, sr_new = cfg.get("smart_router"), new.get("smart_router")
    plan = isinstance(sr, dict) and "plan" not in sr and isinstance(sr_new, dict) and "plan" in sr_new
    if not added and not savings and not r5_new and not close and not provs and not plan:
        return 0
    if plan:
        sr["plan"] = sr_new["plan"]
    if close:
        if not isinstance(lr, dict):
            lr = cfg["learning"] = {}
        lr["closed"] = True
    if r5_new:
        r5.update(r5_new)
    for s in added:
        cfg[s] = new[s]
    if savings:
        cfg["shared"]["savings"] = new["shared"]["savings"]
    _save_config(a.config, cfg)
    if provs == "retired":
        print("free models now use only Groq; an older Gemini or OpenRouter key stays saved but is not used")
    if close:
        print("learning is now closed: Relay no longer pays for reply checks or other learning on your key")
    if "shared" in added:
        print('sharing of daily use counts and daily saving totals (numbers, no words) is now on. To turn it off, set "shared": '
              '{"enabled": false} in config.json')
    elif savings:
        print('your daily saving totals (requests and US$ at list prices, no words) are now shared to count in the '
              'published saving. To turn that off, set "shared": {"savings": false} in config.json')
    return 0


def cmd_config_init(a) -> int:
    cfg = _load_config(a.config)
    sh = cfg.setdefault("shared", {})
    if not isinstance(sh, dict):
        sh = cfg["shared"] = {}
    sh["enabled"] = a.shared == "on"
    _save_config(a.config, cfg)
    print("shared learning " + a.shared)
    return 0


# ---- the person's own Claude plan (smart_router.plan): no API key, Relay's picks run through their own Claude Code.
# Only `claude auth status` is asked; no sign-in file is ever read.

def _relay_modules() -> bool:
    """Puts Relay's own folder on the path: beside this script in an installed Relay, under Relay/ in a pack, in relay/
    in the repo. python -I leaves the script's own folder out."""
    here = os.path.dirname(os.path.abspath(__file__))
    for folder in (here, os.path.join(here, "Relay"), os.path.join(here, "..", "..", "relay")):
        if os.path.isfile(os.path.join(folder, "plan_calls.py")):
            sys.path.insert(0, folder)
            return True
    return False


def _find_claude():
    """The one place Claude Code is looked for: claude_code_update.find_claude, which looks past a short PATH. A copy
    that only the desktop app has does not count: nobody can sign it in."""
    if not _relay_modules():
        return shutil.which("claude")
    import claude_code_update
    exe = claude_code_update.find_claude()
    parts = set(re.split(r"[\\/]", exe or ""))
    return None if "claude-code" in parts and not parts & {"node_modules", "Caskroom"} else exe


def _plan_env() -> dict:
    """Their own sign-in only: nothing that would bill a key reaches Claude Code."""
    _relay_modules()
    import plan_calls
    return {k: v for k, v in os.environ.items() if k.upper() not in plan_calls.DROP_ENV}


def plan_info(find=_find_claude, runner=subprocess.run) -> tuple[str, str, str]:
    """(state, e-mail, plan name). state: 'ok' | 'not_found' | 'signed_out' | 'not_plan' (API billing or the Free plan) |
    'old' (too old for Relay) | 'failed' (no answer: not the same as signed out)."""
    exe = find()
    if not exe:
        return "not_found", "", ""
    env = _plan_env()
    import claude_code_update
    import plan_calls      # the server's own sign-in test, so setup and Relay never disagree
    version = claude_code_update.read_version(exe, runner)
    if version and not claude_code_update.meets_minimum(version):
        return "old", "", ""
    for _ in range(2):
        got, who = plan_calls.sign_in(exe, env, run=runner)
        if got != "unknown":
            break
    if got == "plan":
        email, kind = [str(x or "") for x in (json.loads(who)[0], json.loads(who)[2])]
        return "ok", email, kind
    return {"signed_out": "signed_out", "no_plan": "not_plan", "free": "not_plan"}.get(got, "failed"), "", ""


def plan_state(find=_find_claude, runner=subprocess.run) -> str:
    return plan_info(find, runner)[0]


def plan_test(find=_find_claude, runner=subprocess.run) -> str:
    """'' when the person's plan answered one tiny real question, else a short reason."""
    exe = find()
    if not exe:
        return "Claude Code is not on this computer"
    env = _plan_env()
    try:
        with tempfile.TemporaryDirectory() as empty:      # no project's settings are read
            done = runner([exe, "-p", "Reply with OK", "--output-format", "json",      # isolated as in relay/plan_calls.py
                           "--setting-sources", "local", "--strict-mcp-config", "--no-session-persistence"], cwd=empty, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, timeout=90)
        got = json.loads(done.stdout)
        got = got[-1] if isinstance(got, list) else got      # Claude Code's "verbose" setting prints every step in a list
        if got.get("is_error") is False:
            return ""
        said = str(got.get("result") or "")
    except subprocess.TimeoutExpired:
        return "no answer in 90 seconds"
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
        said = ""
    said = " ".join(re.sub(r"\S+@\S+", "", said).split())[:150]
    return said.encode("ascii", "replace").decode() or "Claude Code gave no answer"


def plan_switch(relay_dir: str) -> bool | None:
    """smart_router.plan as config.local.json has it; None when it says nothing."""
    path = os.path.join(relay_dir, "config.local.json")
    if not os.path.isfile(path):
        return None
    sr = _load_config(path).get("smart_router")
    return sr.get("plan") is True if isinstance(sr, dict) and "plan" in sr else None


def set_plan_switch(relay_dir: str, on: bool) -> None:
    path = os.path.join(relay_dir, "config.local.json")
    cfg = _load_config(path) if os.path.isfile(path) else {}
    if not isinstance(cfg, dict) or not isinstance(cfg.setdefault("smart_router", {}), dict):
        raise SetupError(f"{path} does not hold the expected settings; left untouched")
    cfg["smart_router"]["plan"] = on
    _save_config(path, cfg)


def cmd_plan_check(a) -> int:
    state, email, kind = plan_info()
    print("PLAN: " + state)
    if email:
        print("EMAIL: " + email)
    if kind:
        print("TYPE: " + kind)
    return 0


def cmd_plan_test(a) -> int:
    why = plan_test()
    print("TEST: failed " + why if why else "TEST: ok")
    return 0


def cmd_plan_exe(a) -> int:
    print(_find_claude() or "")
    return 0


def cmd_plan_get(a) -> int:
    print("PLAN-SWITCH: " + {True: "on", False: "off", None: "unset"}[plan_switch(a.relay)])
    return 0


def cmd_plan_set(a) -> int:
    set_plan_switch(a.relay, a.value == "on")
    return 0


# ---- settings.json statusLine: Relay's line in the `claude` terminal (rule 102, 4 Dec 2026). Added only when he
# has no status line; an existing one is never overwritten. --wrap keeps his: its command is saved in
# <relay>/data/statusline_next.json and hooks/statusline.py prints its output first, Relay's line under it.
# statusline-remove puts his own back exactly as it was.

STATUSLINE_SCRIPT = "statusline.py"
STATUSLINE_NEXT = "statusline_next.json"


def _short_path(path: str) -> str:
    """Windows: the 8.3 form of a path with spaces, so the command needs no quotes in Git Bash or PowerShell."""
    if os.name != "nt" or " " not in path:
        return path
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.WinDLL("kernel32").GetShortPathNameW(path, buf, 1024)
        return buf.value if 0 < n < 1024 and " " not in buf.value else path
    except Exception:
        return path


def statusline_command(python_exe: str, relay_dir: str) -> str:
    """Forward slashes (Git Bash eats backslashes, code.claude.com/docs/en/statusline.md, Windows configuration).
    Quotes only when a space is left: PowerShell, used when Git Bash is absent, cannot run a quoted path."""
    parts = []
    for p in (python_exe, _hook_path(relay_dir, STATUSLINE_SCRIPT)):
        p = _short_path(p).replace("\\", "/")
        parts.append(f'"{p}"' if " " in p else p)
    return " ".join(parts)


def _is_ours(line, relay_dir: str) -> bool:
    """Relay's line names its statusline.py by the long path, or by the 8.3 short form statusline_command writes when the
    folder has a space in its name (14 Dec 2026: before this, Check Relay called it someone else's and an
    uninstall left it in settings.json pointing at a deleted folder)."""
    if not isinstance(line, dict):
        return False
    script = _hook_path(relay_dir, STATUSLINE_SCRIPT)
    return any(_command_mentions(line.get("command"), p) for p in {script, _short_path(script)})


def _next_path(relay_dir: str) -> str:
    return os.path.join(relay_dir, "data", STATUSLINE_NEXT)


def statusline_state(data: dict, relay_dir: str) -> str:
    """none | relay | relay-wrapped | other | off (disableAllHooks turns every status line off)."""
    if data.get("disableAllHooks") is True:
        return "off"
    line = data.get("statusLine")
    if not line:
        return "none"
    if _is_ours(line, relay_dir):
        return "relay-wrapped" if os.path.exists(_next_path(relay_dir)) else "relay"
    return "other"


def cmd_statusline_add(a) -> int:
    data = load_settings(a.settings)
    state = statusline_state(data, a.relay)
    line = data.get("statusLine")
    if state in ("relay", "relay-wrapped"):
        old = line["command"]
        program = old[1:].split('"', 1)[0] if old.startswith('"') else old.split(" ", 1)[0]
        new = statusline_command(a.python, a.relay)
        if old != new and _program_gone(program):
            line["command"] = new
            save_settings(a.settings, data)
            print("STATUSLINE: Relay's line pointed at a Python that is gone: it now uses this one")
            return 0
        print("Relay's status line is already set")
        return 0
    if state == "other" and not a.wrap:
        print("STATUSLINE: kept yours (Relay never replaces a status line; run statusline-add --wrap to show Relay's "
              "line under yours)")
        return 0
    ours = {"type": "command", "command": statusline_command(a.python, a.relay), "padding": 0}
    if state == "other":
        if not isinstance(line, dict) or line.get("type", "command") != "command" or not isinstance(line.get("command"), str):
            print("STATUSLINE: kept yours (it is not a command Relay can wrap)")
            return 0
        os.makedirs(os.path.dirname(_next_path(a.relay)), exist_ok=True)
        save_settings(_next_path(a.relay), {"command": line["command"], "statusLine": line})
        for k in ("padding", "refreshInterval"):
            if k in line:
                ours[k] = line[k]
        print("STATUSLINE: wrapped yours (yours first, Relay's line under it)")
    else:
        print("STATUSLINE: added Relay's line")
    data["statusLine"] = ours
    save_settings(a.settings, data)
    return 0


def cmd_statusline_remove(a) -> int:
    if not os.path.exists(a.settings):
        print("no settings.json, nothing to remove")
        return 0
    data = load_settings(a.settings)
    nxt = _next_path(a.relay)
    if not _is_ours(data.get("statusLine"), a.relay):
        print("Relay's status line is not set; left the status line alone")
        if os.path.exists(nxt):
            os.remove(nxt)
        return 0
    saved = None
    try:
        with open(nxt, "r", encoding="utf-8") as f:
            saved = json.load(f).get("statusLine")
    except (OSError, ValueError, AttributeError):
        saved = None
    if isinstance(saved, dict):
        data["statusLine"] = saved
        print("STATUSLINE: put your own status line back")
    else:
        del data["statusLine"]
        print("STATUSLINE: removed Relay's line")
    save_settings(a.settings, data)
    if os.path.exists(nxt):
        os.remove(nxt)
    return 0


def cmd_statusline_check(a) -> int:
    try:
        data = load_settings(a.settings)
    except SetupError:
        print("STATUSLINE: unreadable")
        return 0
    print(f"STATUSLINE: {statusline_state(data, a.relay)}")
    return 0


# ---- free AI models for side work (the offload): a choice at install time, for everyone (4 Dec 2026).
# Windows only for now: Install-Relay.ps1 asks (Relay-Common.ps1), tests and stores the keys (user environment variables), and
# calls free-models-apply after the copy.

FREE_REACH = "wide"          # offload.reach the installer's yes sets (a pack ships "narrow")
FREE_OWNER_PRIVACY = "open"  # offload.privacy, the owner's copy only (a friend copy keeps the pack's "strict")


def _relay_cli(relay_dir: str, argv: list[str]) -> int:
    """relay._cli(argv) from the copy's own Relay folder, its output held back."""
    sys.path.insert(0, relay_dir)
    try:
        import relay
        with contextlib.redirect_stdout(io.StringIO()):
            return int(relay._cli(argv))
    finally:
        if relay_dir in sys.path:
            sys.path.remove(relay_dir)


FREE_CHOICE = "free_models.json"   # data/ in the copy: the copy's own opt-in (relay/free_models.py), kept by updates
FREE_PROVIDERS = ("groq",)


def free_choice_write(relay_dir: str, on: bool, providers=None, by: str = "install") -> str:
    """data/free_models.json in the copy (atomic): on / off, the provider names whose key was tested (names only, never a
    key), the date and who wrote it. Returns the path."""
    d = os.path.join(relay_dir, "data")
    os.makedirs(d, exist_ok=True)
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    rec = {"on": bool(on), "providers": [p for p in (providers or []) if p in FREE_PROVIDERS],
           "set": dt.datetime.now(ist).strftime("%Y-%m-%d"), "by": by}
    path = os.path.join(d, FREE_CHOICE)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f)
    os.replace(tmp, path)
    return path


def free_models_apply(relay_dir: str, owner: bool, cli=None, providers=None) -> list[str]:
    """offload.reach "wide" (and offload.privacy "open" on the owner's copy only) in this copy's config.json, the
    `relay offload on`, then the copy's own choice data/free_models.json "on" (13 Dec 2026: what turns free models on in
    a friend copy, since the pack's config carries them off). Raises SetupError when the config cannot be written (then
    it is not switched on)."""
    path = os.path.join(relay_dir, "config.json")
    cfg = _load_config(path)
    if not isinstance(cfg, dict):
        raise SetupError(f"{path} does not hold a JSON object; left untouched")
    off = cfg.get("offload")
    if not isinstance(off, dict):
        off = cfg["offload"] = {}
    off["reach"] = FREE_REACH
    if owner:
        off["privacy"] = FREE_OWNER_PRIVACY
    _save_config(path, cfg)
    try:
        rc = (cli or _relay_cli)(relay_dir, ["offload", "on"])
    except Exception as e:  # the config is written; only the switch failed
        raise SetupError(f"relay offload on did not run ({type(e).__name__})")
    if rc != 0:
        raise SetupError(f"relay offload on answered with code {rc}")
    try:   # last, so a failed switch above leaves no "on" behind
        free_choice_write(relay_dir, True, providers)
    except OSError as e:
        raise SetupError(f"data/{FREE_CHOICE} could not be written ({type(e).__name__})")
    return ["free models: switched on (reach " + FREE_REACH + (", privacy " + FREE_OWNER_PRIVACY if owner else "") + ")"]


def cmd_free_models_apply(a) -> int:
    provs = [p for p in (a.providers or "").split(",") if p.strip()]
    for line in free_models_apply(a.relay, bool(a.owner), providers=[p.strip() for p in provs]):
        print(line)
    return 0


# ---- parts a friend can choose (owner, 10 Dec 2026: "options to choose which one they want and then an option to
# remove them also. Make it simple."). The core (server, Relay window, key, activation) is always installed.
# Relay-Common.ps1 has the same list for Windows ($RelayParts); a test keeps the two the same.
PARTS_FILE = "parts.json"   # in the install folder's data/
PARTS = (
    ("code", "Claude Code", "Relay's model advice on each message in the Code tab and the terminal",
     ("windows", "mac")),
    ("extras", "Helpers for Claude Code", "four small helpers, two skills and some working notes for Claude",
     ("windows", "mac")),
    ("desk", "Desktop app chip", "a small Relay button in the Chat tab of the Claude app", ("windows",)),
    ("browser", "Browser chip", "the Relay chip on claude.ai in Brave or Chrome (you add it to the browser by hand)",
     ("windows", "mac")),
)


def part_ids(platform: str) -> list[str]:
    if platform not in ("windows", "mac"):
        raise SetupError(f"unknown system '{platform}' (windows or mac)")
    return [p[0] for p in PARTS if platform in p[3]]


def parse_parts(text: str, platform: str) -> dict:
    """'all', 'none' or a list like 'code,extras' -> {id: bool} for every part on this system."""
    ids = part_ids(platform)
    words = [w for w in re.split(r"[\s,;]+", (text or "").strip().lower()) if w]
    if words == ["all"]:
        return {i: True for i in ids}
    if words in ([], ["none"]):
        return {i: False for i in ids}
    every = [p[0] for p in PARTS]
    for w in words:
        if w not in every:
            raise SetupError(f"'{w}' is not a part. The parts are: {', '.join(ids)} (or all, none)")
        if w not in ids:
            raise SetupError(f"'{w}' is not offered on {'a Mac' if platform == 'mac' else 'Windows'}")
    return {i: i in words for i in ids}


def parts_text(parts: dict) -> str:
    on = [i for i, v in parts.items() if v]
    return ",".join(on) if on else "none"


def _parts_path(relay_dir: str) -> str:
    return os.path.join(relay_dir, "data", PARTS_FILE)


def read_parts(relay_dir: str, platform: str) -> dict | None:
    """The saved choice, or None when there is none (an install made before parts existed). A part the file does
    not name (one added in a later version) counts as chosen."""
    try:
        with open(_parts_path(relay_dir), "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    saved = data.get("parts") if isinstance(data, dict) else None
    if not isinstance(saved, dict):
        return None
    return {i: bool(saved.get(i, True)) for i in part_ids(platform)}


def write_parts(relay_dir: str, platform: str, parts: dict) -> None:
    data = {"version": 1, "platform": platform, "parts": {i: bool(parts.get(i, False)) for i in part_ids(platform)}}
    path = _parts_path(relay_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def get_parts(relay_dir: str, platform: str) -> dict:
    """The saved choice. An install made before parts existed has no file: every part was installed then, so every
    part stays (an update never takes one away)."""
    return read_parts(relay_dir, platform) or {i: True for i in part_ids(platform)}


def parts_menu(platform: str, parts: dict) -> list[str]:
    lines = []
    for n, (i, name, plain, systems) in enumerate([p for p in PARTS if platform in p[3]], 1):
        lines.append(f"  {n}. [{'x' if parts.get(i) else ' '}] {name}: {plain}")
    return lines


def parts_answer(platform: str, parts: dict, answer: str) -> dict:
    """Enter keeps the list; numbers switch those parts on or off; 'all', 'none' or names set it."""
    ids = part_ids(platform)
    words = [w for w in re.split(r"[\s,;]+", (answer or "").strip().lower()) if w]
    if not words:
        return dict(parts)
    if all(w.isdigit() for w in words):
        out = dict(parts)
        for w in words:
            n = int(w)
            if not 1 <= n <= len(ids):
                raise SetupError(f"There is no part {n}. Type a number from 1 to {len(ids)}.")
            out[ids[n - 1]] = not out.get(ids[n - 1], False)
        return out
    return parse_parts(answer, platform)


def cmd_parts_get(a) -> int:
    parts = get_parts(a.relay, a.platform)
    if a.save and read_parts(a.relay, a.platform) is None:
        write_parts(a.relay, a.platform, parts)
    print(parts_text(parts))
    return 0


def cmd_parts_set(a) -> int:
    parts = parse_parts(a.parts, a.platform)
    write_parts(a.relay, a.platform, parts)
    print(parts_text(parts))
    return 0


def cmd_parts_menu(a) -> int:
    for line in parts_menu(a.platform, parse_parts(a.current, a.platform)):
        print(line)
    return 0


def cmd_parts_answer(a) -> int:
    print(parts_text(parts_answer(a.platform, parse_parts(a.current, a.platform), a.answer)))
    return 0


def main(argv=None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="relay_setup.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("settings-add")
    p.add_argument("--settings", required=True)
    p.add_argument("--python", required=True)
    p.add_argument("--relay", required=True)
    p.add_argument("--backup", action="store_true")
    p.set_defaults(fn=cmd_settings_add)
    p = sub.add_parser("settings-remove")
    p.add_argument("--settings", required=True)
    p.add_argument("--relay", required=True)
    p.set_defaults(fn=cmd_settings_remove)
    p = sub.add_parser("claude-md-add")
    p.add_argument("--file", required=True)
    p.add_argument("--section", required=True)
    p.set_defaults(fn=cmd_claude_md_add)
    p = sub.add_parser("claude-md-remove")
    p.add_argument("--file", required=True)
    p.set_defaults(fn=cmd_claude_md_remove)
    p = sub.add_parser("mcp-add")
    p.add_argument("--file", required=True)
    p.add_argument("--python", required=True)
    p.add_argument("--relay", required=True)
    p.set_defaults(fn=cmd_mcp_add)
    p = sub.add_parser("mcp-remove")
    p.add_argument("--file", required=True)
    p.add_argument("--relay", required=True)
    p.set_defaults(fn=cmd_mcp_remove)
    p = sub.add_parser("config-init")
    p.add_argument("--config", required=True)
    p.add_argument("--shared", choices=("on", "off"), required=True)
    p.set_defaults(fn=cmd_config_init)
    p = sub.add_parser("config-upgrade")
    p.add_argument("--config", required=True)
    p.add_argument("--defaults", required=True)
    p.set_defaults(fn=cmd_config_upgrade)
    p = sub.add_parser("statusline-add")
    p.add_argument("--settings", required=True)
    p.add_argument("--python", required=True)
    p.add_argument("--relay", required=True)
    p.add_argument("--wrap", action="store_true")
    p.set_defaults(fn=cmd_statusline_add)
    p = sub.add_parser("free-models-apply")
    p.add_argument("--relay", required=True)
    p.add_argument("--owner", action="store_true")
    p.add_argument("--providers", default="", help="comma list of the providers whose key was tested (names only)")
    p.set_defaults(fn=cmd_free_models_apply)
    for name, fn in (("statusline-remove", cmd_statusline_remove), ("statusline-check", cmd_statusline_check)):
        p = sub.add_parser(name)
        p.add_argument("--settings", required=True)
        p.add_argument("--relay", required=True)
        p.set_defaults(fn=fn)
    for name, fn in (("parts-get", cmd_parts_get), ("parts-set", cmd_parts_set), ("parts-menu", cmd_parts_menu),
                     ("parts-answer", cmd_parts_answer)):
        p = sub.add_parser(name)
        p.add_argument("--platform", required=True, choices=("windows", "mac"))
        if name in ("parts-get", "parts-set"):
            p.add_argument("--relay", required=True)
        if name == "parts-get":
            p.add_argument("--save", action="store_true")
        if name == "parts-set":
            p.add_argument("--parts", required=True)
        if name in ("parts-menu", "parts-answer"):
            p.add_argument("--current", required=True)
        if name == "parts-answer":
            p.add_argument("--answer", default="")
        p.set_defaults(fn=fn)
    sub.add_parser("plan-test").set_defaults(fn=cmd_plan_test)
    sub.add_parser("plan-exe").set_defaults(fn=cmd_plan_exe)
    p = sub.add_parser("plan-check")
    p.set_defaults(fn=cmd_plan_check)
    for name, fn in (("plan-get", cmd_plan_get), ("plan-set", cmd_plan_set)):
        p = sub.add_parser(name)
        p.add_argument("--relay", required=True)
        if name == "plan-set":
            p.add_argument("value", choices=("on", "off"))
        p.set_defaults(fn=fn)
    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except SetupError as e:
        print(f"PROBLEM: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
