"""The Chromium browsers on this computer, their profiles, and "Add Relay to this profile" (13 Dec 2026).

A browser cannot install an unpacked extension silently, and Relay does not try policies, force-install registry keys
or a command-line load flag. So "Add" only helps the person do the by-hand steps in the right browser and profile:
it copies the extension folder's path to the clipboard, starts that browser on that profile with its extensions page
open, and tells ext_installs.py which profile was just opened (so the first hello from the new extension can be named).

  python browsers.py list [--json] [--relay DIR]     found browsers, their profiles and whether Relay saw each one
  python browsers.py add BROWSER FOLDER [--relay DIR] copy the path, open the browser's extensions page on that profile

Windows: Brave, Chrome, Edge, Vivaldi, Opera and Arc, found by their usual install folders and the registry's App Paths.
Mac: the same names as application bundles in /Applications and ~/Applications. Profiles come from the browser's own
"Local State" file (profile.info_cache), READ ONLY; nothing in it but each profile's folder name and display name is
read (never an e-mail address, never a cookie or a password). Python standard library only.

Profile names can be a person's name: they stay on this computer (data/ext_installs.json, console and the Relay
window). Nothing here is sent anywhere, and no log line carries one.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

PLATFORM = "mac" if sys.platform == "darwin" else "windows" if os.name == "nt" else "other"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

# id, name, the page that lists extensions, Windows exe (under Program Files / Local AppData), Windows user data folder
# (under Local AppData unless it starts with "%APPDATA%"), Mac app bundle, Mac user data folder (under Application Support)
BROWSERS = (
    {"id": "brave", "name": "Brave", "page": "brave://extensions",
     "win_exe": ["BraveSoftware/Brave-Browser/Application/brave.exe"], "win_data": "BraveSoftware/Brave-Browser/User Data",
     "mac_app": "Brave Browser", "mac_data": "BraveSoftware/Brave-Browser", "app_path": "brave.exe"},
    {"id": "chrome", "name": "Chrome", "page": "chrome://extensions",
     "win_exe": ["Google/Chrome/Application/chrome.exe"], "win_data": "Google/Chrome/User Data",
     "mac_app": "Google Chrome", "mac_data": "Google/Chrome", "app_path": "chrome.exe"},
    {"id": "edge", "name": "Edge", "page": "edge://extensions",
     "win_exe": ["Microsoft/Edge/Application/msedge.exe"], "win_data": "Microsoft/Edge/User Data",
     "mac_app": "Microsoft Edge", "mac_data": "Microsoft Edge", "app_path": "msedge.exe"},
    {"id": "vivaldi", "name": "Vivaldi", "page": "vivaldi://extensions",
     "win_exe": ["Vivaldi/Application/vivaldi.exe"], "win_data": "Vivaldi/User Data",
     "mac_app": "Vivaldi", "mac_data": "Vivaldi", "app_path": "vivaldi.exe"},
    {"id": "opera", "name": "Opera", "page": "opera://extensions",
     "win_exe": ["Programs/Opera/opera.exe", "Programs/Opera/launcher.exe"], "win_data": "%APPDATA%/Opera Software/Opera Stable",
     "mac_app": "Opera", "mac_data": "com.operasoftware.Opera", "app_path": "opera.exe"},
    {"id": "arc", "name": "Arc", "page": "chrome://extensions",
     "win_exe": ["Microsoft/WindowsApps/Arc.exe"], "win_data": "Packages/TheBrowserCompany.Arc_ttt1ap7aakyb4/LocalCache/Local/Arc/User Data",
     "mac_app": "Arc", "mac_data": "Arc/User Data", "app_path": "arc.exe"},
)
BY_ID = {b["id"]: b for b in BROWSERS}
FOLDER_OK = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.\-]{0,60}")


def _join(base: str, rel: str) -> Path:
    return Path(base).joinpath(*rel.split("/"))


def _registry_exe(name: str) -> str:
    """The exe an App Paths entry names (Windows only; '' elsewhere or when there is none)."""
    try:
        import winreg
    except ImportError:
        return ""
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + name) as k:
                value = winreg.QueryValueEx(k, "")[0]
                if value:
                    return str(value).strip('"')
        except OSError:
            continue
    return ""


def find_browsers(platform: str = PLATFORM, env=None, exists=os.path.exists, registry=_registry_exe,
                  home: str | None = None) -> list[dict]:
    """[{id, name, page, exe (Windows) or app (Mac), data}] for each browser found, in the table's order.
    A browser counts as found when its program is there; its user data folder is reported even if it is missing."""
    env = os.environ if env is None else env
    out = []
    fake = env.get("RELAY_BROWSERS_FAKE")        # tests only: a JSON list of browsers, as this function returns them
    if fake:
        try:
            return [b for b in json.loads(Path(fake).read_text(encoding="utf-8")) if isinstance(b, dict) and b.get("id") in BY_ID]
        except (OSError, ValueError):
            return []
    if platform == "windows":
        roots = [env.get(k, "") for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        local = env.get("LOCALAPPDATA", "")
        roaming = env.get("APPDATA", "")
        for b in BROWSERS:
            exe = ""
            for rel in b["win_exe"]:
                for root in roots:
                    if root and exists(str(_join(root, rel))):
                        exe = str(_join(root, rel))
                        break
                if exe:
                    break
            if not exe:
                found = registry(b["app_path"])
                if found and exists(found):
                    exe = found
            if not exe:
                continue
            data = b["win_data"]
            if data.startswith("%APPDATA%/"):
                base, rel = roaming, data[len("%APPDATA%/"):]
            else:
                base, rel = local, data
            out.append({"id": b["id"], "name": b["name"], "page": b["page"], "exe": exe,
                        "data": str(_join(base, rel)) if base else ""})
    elif platform == "mac":
        home = home or str(Path.home())
        mac = PurePosixPath   # Mac paths are built the Mac way wherever this runs (the tests also run on Windows)
        for b in BROWSERS:
            app = ""
            for base in ("/Applications", str(mac(home) / "Applications")):
                cand = str(mac(base) / (b["mac_app"] + ".app"))
                if exists(cand):
                    app = cand
                    break
            if not app:
                continue
            out.append({"id": b["id"], "name": b["name"], "page": b["page"], "app": app, "app_name": b["mac_app"],
                        "data": str(mac(home) / "Library" / "Application Support" / b["mac_data"])})
    return out


def read_profiles(data_dir: str) -> list[dict]:
    """[{folder, name}] from the browser's Local State (profile.info_cache), read only. A browser that keeps no such
    list (Opera, a fresh install) gets one row, "Default". Only the folder name and the display name are read."""
    rows = []
    try:
        text = Path(data_dir, "Local State").read_text(encoding="utf-8-sig")
        cache = ((json.loads(text) or {}).get("profile") or {}).get("info_cache") or {}
    except (OSError, ValueError, AttributeError):
        cache = {}
    if isinstance(cache, dict):
        for folder, info in cache.items():
            if not isinstance(folder, str) or not FOLDER_OK.fullmatch(folder):
                continue
            name = info.get("name") if isinstance(info, dict) else None
            name = " ".join(str(name).split())[:60] if isinstance(name, str) and name.strip() else folder
            rows.append({"folder": folder, "name": name})
    rows.sort(key=lambda r: (r["folder"] != "Default", _natural(r["folder"])))
    return rows or [{"folder": "Default", "name": "Default"}]


def _natural(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def launch_command(b: dict, folder: str, platform: str = PLATFORM) -> list[str]:
    """The command that starts this browser on that profile with its extensions page open. The page is passed as an
    argument; no browser lets another program type into its address bar."""
    if not FOLDER_OK.fullmatch(folder or ""):
        raise ValueError("not a profile folder name")
    flag = "--profile-directory=" + folder
    if platform == "mac":
        # -n: a new instance, because `open -a` on a running browser drops the arguments
        return ["/usr/bin/open", "-na", b["app_name"], "--args", flag, b["page"]]
    return [b["exe"], flag, b["page"]]


def copy_to_clipboard(text: str, platform: str = PLATFORM, run=subprocess.run) -> bool:
    try:
        if platform == "mac":
            run(["/usr/bin/pbcopy"], input=text.encode("utf-8"), timeout=10, check=True)
        else:
            run(["clip.exe"], input=text.encode("utf-16-le"), timeout=10, check=True, creationflags=NO_WINDOW)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def steps(platform: str = PLATFORM) -> list[str]:
    # a Mac folder window has no address bar, and ~/Library is hidden in it: Cmd+Shift+G is the way in
    pick = (("  3. In the folder window that opens, press Cmd+Shift+G, press Cmd+V to paste the path, press Return,",
             "     then click \"Select\".") if platform == "mac" else
            ("  3. In the window that opens, click its address bar, press Ctrl+V to paste the path, press Enter,",
             "     then click \"Select Folder\"."))
    return ["In the browser window that just opened (its Extensions page):",
            "  1. At the top right, switch \"Developer mode\" ON, and leave it on.",
            "  2. Click \"Load unpacked\".",
            *pick,
            "  4. A card called \"Relay model picker\" appears, switched on.",
            "Do not delete that folder later: the browser reads the extension from it."]


def add(browser_id: str, folder: str, relay_dir: str, platform: str = PLATFORM, run=subprocess.run,
        popen=subprocess.Popen, finder=None, profiles=read_profiles, note=None, clip=copy_to_clipboard) -> dict:
    """Copy the extension folder's path, tell ext_installs which profile is being opened, start the browser on it.
    Returns {ok, copied, path, page, steps, why}. Never raises for an unknown browser or profile (ok False, why)."""
    found = {b["id"]: b for b in (finder or find_browsers)(platform)}
    b = found.get(browser_id)
    if not b:
        return {"ok": False, "why": "That browser was not found on this computer."}
    known = {p["folder"]: p for p in profiles(b["data"])} if b.get("data") else {"Default": {"folder": "Default", "name": "Default"}}
    if folder not in known:
        return {"ok": False, "why": "That profile was not found in the browser."}
    ext = str(Path(relay_dir) / "ext")
    if not Path(ext, "manifest.json").exists():
        return {"ok": False, "why": "Relay's extension folder is missing: " + ext}
    copied = clip(ext, platform)
    if note is None:
        import ext_installs
        note = lambda *a: ext_installs.note_add(*a)       # noqa: E731
    try:
        note(Path(relay_dir) / "data", b["id"], folder, known[folder]["name"])
    except OSError:
        pass
    try:
        if platform == "mac":
            run(launch_command(b, folder, platform), capture_output=True, timeout=30, check=False)
        else:
            popen(launch_command(b, folder, platform), creationflags=DETACHED, close_fds=True,
                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "copied": copied, "path": ext, "why": "The browser could not be started. Open " + b["page"] +
                " yourself in profile \"" + known[folder]["name"] + "\"."}
    return {"ok": True, "copied": copied, "path": ext, "page": b["page"], "steps": steps(platform)}


def listing(relay_dir: str, platform: str = PLATFORM, now: float | None = None, finder=None,
            profiles=read_profiles) -> list[dict]:
    """Each found browser with its profiles, each marked seen / not yet from data/ext_installs.json."""
    import ext_installs
    import time
    now = time.time() if now is None else now
    state = ext_installs.read(Path(relay_dir) / "data")
    rows = []
    for b in (finder or find_browsers)(platform):
        plist = profiles(b["data"]) if b.get("data") else [{"folder": "Default", "name": "Default"}]
        row = {"id": b["id"], "name": b["name"], "page": b["page"], "profiles": [], "other": 0}
        named = set()
        for p in plist:
            hit = ext_installs.find(state, b["id"], p["folder"], now)
            if hit:
                named.add(hit["id"])
            row["profiles"].append({"folder": p["folder"], "name": p["name"], "state": "seen" if hit else "not yet",
                                    "version": (hit or {}).get("version", "")})
        row["other"] = sum(1 for i in ext_installs.recent(state, b["id"], now) if i["id"] not in named)
        rows.append(row)
    return rows


def summary_lines(rows: list[dict]) -> list[str]:
    """Plain lines, one per profile ("Brave, Profile 1 (Work): seen")."""
    lines = []
    for r in rows:
        for p in r["profiles"]:
            label = r["name"] + (" - " + p["name"] if len(r["profiles"]) > 1 or p["name"] != "Default" else "")
            lines.append(f"{label}: {p['state']}")
        if r["other"]:
            lines.append(f"{r['name']}: {r['other']} more install(s) seen in a profile Relay did not open")
    return lines


def main(argv=None) -> int:
    sys.dont_write_bytecode = True
    ap = argparse.ArgumentParser(prog="browsers.py", allow_abbrev=False)
    here = str(Path(__file__).resolve().parent)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("list")
    a.add_argument("--json", action="store_true")
    a.add_argument("--menu", action="store_true", help="tab-separated lines for the Mac Relay app: browser, folder, label, state")
    a.add_argument("--relay", default=here)
    b = sub.add_parser("add")
    b.add_argument("browser")
    b.add_argument("folder")
    b.add_argument("--text", action="store_true", help="plain sentences (the Mac Relay app) instead of JSON")
    b.add_argument("--relay", default=here)
    args = ap.parse_args(argv)
    sys.path.insert(0, here)
    if args.cmd == "list":
        rows = listing(args.relay)
        if args.menu:
            for r in rows:
                for p in r["profiles"]:
                    label = r["name"] + (" - " + p["name"] if len(r["profiles"]) > 1 or p["name"] != "Default" else "")
                    print("\t".join((r["id"], p["folder"], label.replace("\t", " "), "seen" if p["state"] == "seen" else "not yet")))
        elif args.json:
            print(json.dumps(rows))
        else:
            for line in summary_lines(rows) or ["No Chromium browser was found."]:
                print(line)
        return 0
    res = add(args.browser, args.folder, args.relay)
    if args.text:
        if res.get("ok"):
            print(("The extension folder's path is on your clipboard (paste it with Cmd+V). " if res.get("copied")
                   else "The extension folder is: " + res["path"] + ". ") + "\n\n" + "\n".join(res["steps"]))
        else:
            print(res.get("why") or "The browser could not be opened.")
    else:
        print(json.dumps(res))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
