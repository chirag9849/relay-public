"""Which browser installs of the Relay extension say hello, per browser and profile (13 Dec 2026).

The extension cannot read its own profile's name (and Relay never asks for the identity permission or an e-mail
address). So each install makes a random id once (chrome.storage.local) and posts it with the browser's brand names
(navigator.userAgentData.brands, plus Brave's own navigator.brave) in /ext_hello. The server keeps one row per
(brand, id) in data/ext_installs.json.

To NAME a row, browsers.py `add` writes data/ext_add_pending.json {browser, folder, name, ts} when a person presses
"Add" for one browser profile. The first hello from a NEW id inside WINDOW_S after that, from a matching browser, takes
the profile's folder and name; with none pending the install stays "unnamed profile". A second install in the same
browser profile (the person removed it and loaded it again) replaces the older row with the same folder.

Old extensions send only a version: that still goes to ext_version.py and is shown as "seen, browser not known".

Privacy: a profile name can be a person's name. This file is read only by browsers.py, Check-Relay and the Relay
window on this computer; shared_learning, message_share, friend stats and every log never touch it (a test keeps it so).
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

STATE_FILE = "ext_installs.json"
PENDING_FILE = "ext_add_pending.json"
WINDOW_S = 15 * 60               # a hello this soon after "Add" is that profile's
USED_WITHIN_S = 30 * 24 * 3600   # as ext_version.extension_used: a hello this recent means the install is alive
MAX_INSTALLS = 40
ID_RE = re.compile(r"[0-9a-f]{12,32}")
GREASE = re.compile(r"not.{0,3}a.{0,3}brand", re.I)
GENERIC = {"chrome", "chromium", "unknown"}
_lock = threading.Lock()


def brand_of(brands, brave: bool = False) -> str:
    """One short brand: brave, edge, opera, vivaldi, chrome, chromium or unknown, from userAgentData brand names.
    Brave hides behind Chrome's names and says so only through navigator.brave (the `brave` flag)."""
    if brave is True:
        return "brave"
    names = [str(b).lower() for b in (brands if isinstance(brands, list) else [])
             if isinstance(b, str) and not GREASE.search(b)]
    for key, brand in (("microsoft edge", "edge"), ("opera", "opera"), ("vivaldi", "vivaldi"), ("brave", "brave"),
                       ("google chrome", "chrome")):
        if any(key in n for n in names):
            return brand
    return "chromium" if any("chromium" in n for n in names) else "unknown"


def _atomic(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + str(os.getpid()) + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def read(data_dir) -> dict:
    try:
        data = json.loads((Path(data_dir) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"installs": []}
    rows = data.get("installs") if isinstance(data, dict) else None
    ok = [r for r in rows or [] if isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("brand"), str)
          and isinstance(r.get("ts"), (int, float))]
    return {"installs": ok}


def note_add(data_dir, browser: str, folder: str, name: str, now: float | None = None) -> None:
    import time
    row = {"browser": str(browser)[:20], "folder": str(folder)[:60], "name": str(name)[:60],
           "ts": time.time() if now is None else float(now)}
    with _lock:
        _atomic(Path(data_dir) / PENDING_FILE, row)


def _pending(data_dir, now: float):
    try:
        p = json.loads((Path(data_dir) / PENDING_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(p, dict) or not isinstance(p.get("ts"), (int, float)) or not 0 <= now - p["ts"] <= WINDOW_S:
        return None
    return p if all(isinstance(p.get(k), str) for k in ("browser", "folder", "name")) else None


def _matches(pending_browser: str, brand: str) -> bool:
    """The browser the person opened and the brand that said hello: the same, or the hello could not tell
    (Chromium / unknown), or Brave said Chrome (its brand flag was not readable)."""
    return pending_browser == brand or brand in ("chromium", "unknown") or (pending_browser == "brave" and brand == "chrome")


def record(body, data_dir, now: float):
    """Keep one hello. Returns the row, or None when it carries no usable id (an older extension)."""
    if not isinstance(body, dict):
        return None
    iid = body.get("id")
    if not isinstance(iid, str) or not ID_RE.fullmatch(iid):
        return None
    version = body.get("version") if isinstance(body.get("version"), str) else ""
    brand = brand_of(body.get("brands"), body.get("brave") is True)
    with _lock:
        state = read(data_dir)
        rows = state["installs"]
        row = next((r for r in rows if r["id"] == iid and r["brand"] == brand), None)
        if row is None:
            row = next((r for r in rows if r["id"] == iid), None)     # the same id, a brand that read differently
        if row is None:
            row = {"id": iid, "brand": brand, "version": version, "first": float(now), "ts": float(now)}
            pend = _pending(data_dir, now)
            if pend and _matches(pend["browser"], brand):
                row.update({"folder": pend["folder"], "profile": pend["name"]})
                if brand in GENERIC:
                    row["brand"] = pend["browser"]
                rows[:] = [r for r in rows if not (r.get("folder") == pend["folder"] and r["brand"] == row["brand"])]
                try:
                    (Path(data_dir) / PENDING_FILE).unlink()
                except OSError:
                    pass
            rows.append(row)
        else:
            row["version"] = version or row.get("version", "")
            row["ts"] = float(now)
            if row["brand"] in GENERIC and brand not in GENERIC:
                row["brand"] = brand
        rows.sort(key=lambda r: r["ts"])
        del rows[:-MAX_INSTALLS]
        _atomic(Path(data_dir) / STATE_FILE, {"installs": rows})
    return dict(row)


def recent(state: dict, browser: str, now: float) -> list[dict]:
    return [r for r in state["installs"] if r["brand"] == browser and now - r["ts"] <= USED_WITHIN_S]


def find(state: dict, browser: str, folder: str, now: float):
    """The install the person named for this browser profile (by its Add), or None."""
    hits = [r for r in recent(state, browser, now) if r.get("folder") == folder]
    return max(hits, key=lambda r: r["ts"]) if hits else None


def any_seen(data_dir, now: float) -> bool:
    return any(now - r["ts"] <= USED_WITHIN_S for r in read(data_dir)["installs"])
