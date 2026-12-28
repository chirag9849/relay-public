"""The friend opt-in for free models (13 Dec 2026, owner: "It should also be an option for my friends to install by
putting in their Groq and Gemini key").

data/free_models.json {"on": true|false, "providers": [...], "set": "YYYY-MM-DD", "by": "..."} holds a copy's own
choice. It lives in data/, so an update (which replaces the code and config.json) never changes it. Only the
installer (relay_setup.free_models_apply), the Relay window and `relay free on|off|status` write it.

On the owner's own copy nothing changes: free_answer, free_brain and the offload follow config.json and
data/offload.json exactly as before. On every other copy (a friend's pack, the public edition, any pack) the three count
as on only when this file says on AND the free key (Groq, the one provider since 28 Dec 2026) is present. A copy that
said yes with only a Gemini or OpenRouter key gets state() "needs_key" and a plain sentence, so the app can show the
guided sign-up; its old key and its yes stay where they are. The pack's config
keeps carrying them switched off; the file is what turns them on. Privacy stays as the pack set it (strict).

An older friend copy that said yes before this file existed has data/offload.json {"enabled": true}: that yes still
counts for the offload alone (offload_on returns None without the file); the Free answer button and the free brain
need the new choice (`relay free on`, the Relay window, or the next first install).

No key value is ever read into output: key_providers returns names only.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "free_models.json"

# The provider a friend brings a key for, by the user variable (Windows) or Keychain name (Mac) the key lives in.
KEY_VARS = (("groq", "GROQ_API_KEY"),)
LABELS = {"groq": "Groq"}
OLD_KEY_VARS = (("gemini", "GEMINI_API_KEY"), ("openrouter", "OPENROUTER_API_KEY"))    # out of use since 28 Dec 2026

CACHE_S = 5.0
_cache: dict = {}


def data_dir() -> Path:
    return Path(os.environ.get("RELAY_DATA_DIR") or (ROOT / "data"))


def path() -> Path:
    return data_dir() / NAME


def _today() -> str:
    ist = _dt.timezone(_dt.timedelta(hours=5, minutes=30))
    return _dt.datetime.now(ist).strftime("%Y-%m-%d")


def read() -> dict | None:
    """The saved choice, or None when it was never made (or the file is unreadable)."""
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("on"), bool):
        return None
    provs = data.get("providers")
    data["providers"] = [p for p in provs if p in LABELS] if isinstance(provs, list) else []
    return data


def write(on: bool, providers=None, by: str = "cli") -> dict:
    """Save the choice (atomic). providers = names only, never a key."""
    d = data_dir()
    d.mkdir(parents=True, exist_ok=True)
    rec = {"on": bool(on), "providers": [p for p in (providers or []) if p in LABELS], "set": _today(),
           "by": str(by)[:20]}
    tmp = d / f"{NAME}.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(rec), encoding="utf-8")
    os.replace(tmp, d / NAME)
    _cache.clear()
    return rec


def packed(folder=None) -> bool:
    """True on any copy that is not the owner's own folder: a friend copy, the public edition (also run from source:
    offload_plan.OWNER_BUILD is off there), any pack. The same marks offload_plan.owners_copy reads; any doubt is True,
    the safer side (the config's off then stands unless the copy's own yes and a key say otherwise)."""
    try:
        import offload_plan
        return not offload_plan.owners_copy(folder or ROOT)
    except Exception:
        return True


def _default_lookup():
    import relay as relay_core
    return relay_core.get_key


def key_providers(key_lookup=None, among=KEY_VARS) -> list[str]:
    """Names of the providers with a key present. Never returns or prints a key."""
    try:
        key_lookup = key_lookup or _default_lookup()
    except Exception:
        return []
    out = []
    for name, var in among:
        try:
            if key_lookup(var):
                out.append(name)
        except Exception:
            continue
    return out


def opted_in(key_lookup=None) -> bool:
    """The file says on AND at least one free key is present. Cached a few seconds
    (the key lookup can read the Windows registry or the Keychain). Never raises."""
    now = time.monotonic()
    if key_lookup is None and _cache.get("at") and now - _cache["at"] < CACHE_S:
        return _cache["value"]
    try:
        rec = read()
        value = bool(rec is not None and rec["on"] and key_providers(key_lookup))
    except Exception:
        value = False
    if key_lookup is None:
        _cache.update(at=now, value=value)
    return value


def allowed(config_on: bool, folder=None, key_lookup=None) -> bool:
    """Whether free_answer / free_brain may run. The owner's copy: the config's own switch, as before. Any other copy:
    the opt-in alone (the pack's config always carries them off)."""
    if not packed(folder):
        return bool(config_on)
    return opted_in(key_lookup)


def offload_on(folder=None) -> bool | None:
    """The offload switch for a packed copy, or None to leave offload.enabled as it was (the owner's copy, and a copy
    that never made the choice: then data/offload.json or the config decide, as before)."""
    if not packed(folder):
        return None
    rec = read()
    if rec is None:
        return None
    if not rec["on"]:
        return False
    try:
        import offload
        return offload.switch_state() is not False
    except Exception:
        return False


def state(key_lookup=None, folder=None) -> dict:
    """What an app shows: {"state": "on" | "off" | "needs_key", "text": a sentence or ""}. needs_key = free models were
    switched on, but there is no Groq key, so nothing is used until the guided sign-up is done. Never raises."""
    try:
        import offload
        rec = read()
        if not packed(folder):
            wanted = bool(offload.enabled())
        else:                                    # no choice file: a yes from before it existed (offload_on)
            wanted = rec["on"] if rec is not None else offload.switch_state() is True
        if not wanted:
            return {"state": "off", "text": ""}
        if key_providers(key_lookup):
            return {"state": "on", "text": ""}
        import free_keys
        old = key_providers(key_lookup, OLD_KEY_VARS)
        return {"state": "needs_key", "text": free_keys.GUIDE["needs_key"] if old else
                "Free models need a Groq key, and none is saved, so nothing is sent."}
    except Exception:
        return {"state": "off", "text": ""}


# --------------------------------------------------------------------------- the CLI: relay free on|off|status|models

def add_key_hint() -> str:
    if sys.platform == "darwin":
        return "relay key --provider groq"
    return "the Relay window, Free models card"


def _feature_lines(cfg=None) -> list[str]:
    lines = []
    try:
        import offload
        lines.append("  Side tasks (offload): " + ("on" if offload.active(cfg) else "off"))
    except Exception:
        lines.append("  Side tasks (offload): unknown")
    for mod, label in (("free_answer", "Free answer button"), ("free_brain", "Free brain")):
        try:
            if mod == "free_answer":
                import free_answer as m
            else:
                import free_brain as m
            c = cfg if cfg is not None else _config()
            lines.append(f"  {label}: " + ("on" if m.enabled(c) else "off"))
        except Exception:
            lines.append(f"  {label}: unknown")
    return lines


def _config():
    try:
        import relay as relay_core
        return relay_core.load_config()
    except Exception:
        return {}


def status_text(key_lookup=None, folder=None) -> str:
    rec = read()
    keys = key_providers(key_lookup)
    owner = not packed(folder)
    if owner:
        on = None
        head = "Free models: owner's copy (config.json decides)"
    else:
        on = opted_in(key_lookup)
        head = "Free models: " + ("ON" if on else "off")
    lines = [head,
             "  Keys: " + (", ".join(LABELS[k] for k in keys) if keys else "none"),
             "  Choice: " + ("never made" if rec is None else ("on" if rec["on"] else "off") + f" (set {rec.get('set', '?')})")]
    lines += _feature_lines()
    now = state(key_lookup, folder)
    if now["state"] == "needs_key":
        lines.append("  Needs a Groq key: " + now["text"] + " Add one: " + add_key_hint() + ".")
    lines.append("  Private or sensitive text never leaves this computer.")
    return "\n".join(lines)


def cli(action: str, key_lookup=None, out=None) -> int:
    out = out or sys.stdout
    action = (action or "status").lower()
    if action == "status":
        print(status_text(key_lookup), file=out)
        return 0
    if action == "models":
        import free_model_update
        print(free_model_update.status_text(), file=out)
        return 0
    if action not in ("on", "off"):
        print("Use: relay free on | off | status | models", file=out)
        return 2
    import offload
    if action == "off":
        write(False, key_providers(key_lookup), by="cli")
        offload.set_switch(False)
        print("Free models switched off. Nothing is sent to Groq.", file=out)
        return 0
    keys = key_providers(key_lookup)
    if not keys:
        if key_providers(key_lookup, OLD_KEY_VARS):
            import free_keys
            print(free_keys.GUIDE["needs_key"], file=out)
        print("No Groq key is saved yet. Add one first (" + add_key_hint() + "), then switch free models on.", file=out)
        return 1
    write(True, keys, by="cli")
    offload.set_switch(True)
    print("Free models switched on (" + ", ".join(LABELS[k] for k in keys) + "). Private or sensitive text never "
          "leaves this computer.", file=out)
    return 0
