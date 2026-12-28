"""Game watcher: stops the local AI (Ollama) as soon as a game starts and keeps it off until the
game closes. Started hidden at Windows sign-in (a sign-in task or Startup shortcut runs pythonw.exe on it). Standard library only.

Process names and pids come from a ToolHelp snapshot (works for anti-cheat protected games such
as VALORANT where OpenProcess fails); full paths from QueryFullProcessImageNameW when allowed.

Options: --once (one pass then exit), --dry-run (detect and report, never stop anything),
--roots DIR [DIR ...] (use only these game roots), env RELAY_GAMEWATCH_ROOTS (extra roots, ;-separated).
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
GAMES_JSON = HERE / "games.json"
STEAM_VDF = r"C:\Program Files (x86)\Steam\steamapps\libraryfolders.vdf"
EPIC_DIR = r"C:\ProgramData\Epic\EpicGamesLauncher\Data\Manifests"
FIXED_ROOTS = [r"C:\XboxGames", r"D:\Games", r"C:\Riot Games", r"D:\Riot Games", r"E:\Riot Games"]
LOG_LIMIT = 1024 * 1024
MUTEX_NAME = "Global\\RelayGameWatch"

DEFAULT_NAMES = [
    "FortniteClient-Win64-Shipping.exe", "VALORANT-Win64-Shipping.exe", "League of Legends.exe",
    "cs2.exe", "csgo.exe", "dota2.exe", "RocketLeague.exe", "r5apex.exe", "r5apex_dx12.exe",
    "Overwatch.exe", "GTA5.exe", "GTA5_Enhanced.exe", "RDR2.exe", "eldenring.exe", "Cyberpunk2077.exe",
    "Minecraft.Windows.exe", "TslGame.exe", "RainbowSix.exe", "RainbowSix_Vulkan.exe",
    "destiny2.exe", "Warframe.x64.exe", "BaldursGate3.exe", "bg3.exe", "bg3_dx11.exe", "hogwartslegacy.exe",
    "Palworld-Win64-Shipping.exe", "FIFA23.exe", "FC24.exe", "FC25.exe", "FC26.exe", "NBA2K25.exe",
    "Cities2.exe", "SHProto-Win64-Shipping.exe", "ForzaHorizon5.exe", "Marvel-Win64-Shipping.exe",
    "Fallout4.exe", "SkyrimSE.exe", "witcher3.exe", "HELLDIVERS2.exe", "Roblox.exe", "RobloxPlayerBeta.exe",
]
DEFAULT_EXCLUDES = [
    "steam.exe", "steamwebhelper.exe", "steamservice.exe", "epicgameslauncher.exe", "epicwebhelper.exe",
    "riotclientservices.exe", "riotclientux*.exe", "riot client.exe", "riotclientcrashhandler.exe",
    "vgtray.exe", "vgc.exe", "unitycrashhandler*.exe", "crashreportclient.exe", "*redist*", "*redistributable*",
    "setup.exe", "*install*", "*unins*", "easyanticheat*", "beservice*", "dxsetup.exe", "launcher.exe",
    "gamingservices*.exe", "xboxpcapp.exe",
]


class Proc(NamedTuple):
    pid: int
    name: str
    path: str | None


# ---------------------------------------------------------------- classification

def _norm(p: str) -> str:
    return os.path.normpath(p).lower().rstrip("\\/")


def is_game(proc: Proc, roots, names, excludes) -> bool:
    lname = proc.name.lower()
    if any(fnmatch.fnmatchcase(lname, pat.lower()) for pat in excludes):
        return False
    if lname in {n.lower() for n in names}:
        return True
    if proc.path:
        path = _norm(proc.path)
        for root in roots:
            r = _norm(root)
            if path.startswith(r + "\\"):
                return True
    return False


# ---------------------------------------------------------------- game roots

def parse_vdf_libraries(text: str) -> list[str]:
    pat = r'"path"\s+"((?:[^"\\]|\\.)*)"'
    return [m.replace("\\\\", "\\") for m in re.findall(pat, text, re.I)]


def epic_roots(manifest_dir) -> list[str]:
    out = []
    try:
        files = sorted(Path(manifest_dir).glob("*.item"))
    except OSError:
        return out
    for f in files:
        try:
            loc = json.loads(f.read_text("utf-8")).get("InstallLocation")
        except (OSError, ValueError, AttributeError):
            continue
        if loc:
            out.append(loc)
    return out


def load_games_config(path=GAMES_JSON) -> dict:
    cfg = {"extra_roots": [], "names": [], "exclude": []}
    try:
        data = json.loads(Path(path).read_text("utf-8"))
        for k in cfg:
            v = data.get(k, [])
            if isinstance(v, list):
                cfg[k] = [str(x) for x in v]
    except (OSError, ValueError, AttributeError):
        pass
    return cfg


def _drives() -> list[str]:
    return [f"{c}:\\" for c in "CDEFGH" if os.path.isdir(f"{c}:\\")]


def detect_roots(vdf_path=STEAM_VDF, epic_dir=EPIC_DIR, fixed=None, drives=None, extra=()) -> list[str]:
    cands: list[str] = []
    libs: list[str] = []
    try:
        libs = parse_vdf_libraries(Path(vdf_path).read_text("utf-8", errors="replace"))
    except OSError:
        pass
    for d in (_drives() if drives is None else drives):
        libs.append(os.path.join(d, "SteamLibrary"))
    for lib in libs:
        cands.append(os.path.join(lib, "steamapps", "common"))
    cands += epic_roots(epic_dir)
    cands += FIXED_ROOTS if fixed is None else fixed
    cands += list(extra)
    out, seen = [], set()
    for c in cands:
        k = _norm(c)
        if k not in seen and os.path.isdir(c):
            seen.add(k)
            out.append(c)
    return out


# ---------------------------------------------------------------- process listing (Windows)

_paths: dict = {}       # (pid, parent, name) -> path, for the processes of the last look


def list_processes() -> list[Proc]:
    """Every running process. A path is asked for once per process: asking all 600 again at every look, every 3 s all
    day, was most of what the watcher used (28 Dec 2026)."""
    global _paths
    import ctypes
    from ctypes import wintypes

    class ENTRY(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ENTRY)]
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ENTRY)]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                               ctypes.POINTER(wintypes.DWORD)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snap in (None, wintypes.HANDLE(-1).value):
        raise OSError("CreateToolhelp32Snapshot failed")
    procs: list[Proc] = []
    seen: dict = {}
    try:
        e = ENTRY()
        e.dwSize = ctypes.sizeof(ENTRY)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        buf = ctypes.create_unicode_buffer(1024)
        while ok:
            pid, name = e.th32ProcessID, e.szExeFile
            key = pid, e.th32ParentProcessID, name
            path = _paths.get(key)
            if pid > 4 and not path:
                h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
                if h:
                    size = wintypes.DWORD(1024)
                    if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                        path = buf.value
                    k32.CloseHandle(h)
            seen[key] = path
            procs.append(Proc(pid, name, path))
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    _paths = seen
    return procs


# ---------------------------------------------------------------- watcher

class Watcher:
    def __init__(self, lister, clock, stop, ollama_running, data_dir=DATA, roots=(), names=(),
                 excludes=None, dry_run=False):
        self.lister, self.clock, self.stop, self.ollama_running = lister, clock, stop, ollama_running
        self.data_dir = Path(data_dir)
        self.roots, self.names = list(roots), list(names)
        self.excludes = list(DEFAULT_EXCLUDES if excludes is None else excludes)
        self.dry_run = dry_run
        self.current: dict | None = None  # {"game", "pid", "since"}
        self.known: dict = {}             # process -> is it a game, for the processes of the last look

    @property
    def state_file(self) -> Path:
        return self.data_dir / "gaming.json"

    def log(self, msg: str):
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            log = self.data_dir / "gamewatch.log"
            if log.exists() and log.stat().st_size > LOG_LIMIT:
                old = self.data_dir / "gamewatch.log.1"
                old.unlink(missing_ok=True)
                log.replace(old)
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.clock()))
            with log.open("a", encoding="utf-8") as f:
                f.write(f"{stamp} {msg}\n")
        except OSError:
            pass

    def _write_state(self, beat: float):
        c = self.current
        tmp = self.state_file.with_suffix(".tmp")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({"game": c["game"], "pid": c["pid"], "since": c["since"],
                                   "heartbeat": beat}), "utf-8")
        for attempt in range(3):                  # Windows refuses while something is reading the file
            try:
                os.replace(tmp, self.state_file)
                return
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(0.1)

    def _stop_ai(self):
        if self.dry_run:
            return
        try:
            self.stop()
        except Exception as e:  # never let the loop die
            self.log(f"stop failed: {e}")

    def tick(self):
        try:
            procs = self.lister()
        except Exception as e:
            self.log(f"process list failed: {e}")
            return
        self.known = {p: self.known[p] if p in self.known else is_game(p, self.roots, self.names, self.excludes)
                      for p in procs}
        games = [p for p in procs if self.known[p]]
        now = self.clock()
        if not games:
            if self.current:
                self.log(f"game ended: {self.current['game']}")
                self.current = None
                self.state_file.unlink(missing_ok=True)
            return
        # keep the same game if it is still there, else the first one found
        game = next((g for g in games if self.current and g.pid == self.current["pid"]), games[0])
        if not self.current or game.pid != self.current["pid"]:
            first = self.current is None
            self.current = {"game": game.name, "pid": game.pid, "since": now if first else self.current["since"]}
            self.log(f"game started: {game.name} (pid {game.pid})" + (" [dry run]" if self.dry_run else ""))
            self._write_state(now)
            if first:
                self._stop_ai()
        else:
            self._write_state(now)
        if self.current and not self.dry_run:
            try:
                if self.ollama_running():
                    self.log("Ollama came back during a game, stopping it again")
                    self._stop_ai()
            except Exception:
                pass


# ---------------------------------------------------------------- single instance

_mutex_handle = None


def acquire_single_instance() -> bool:
    global _mutex_handle
    if os.name != "nt":
        return True
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    _mutex_handle = k32.CreateMutexW(None, False, MUTEX_NAME)
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Stop the local AI while a game runs.")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--roots", nargs="+")
    ap.add_argument("--interval", type=float, default=None)
    ap.add_argument("--data-dir", default=None)
    args = ap.parse_args(argv)

    if os.name != "nt":
        # Game detection lists Windows processes (kernel32) and game folders; there is no macOS/Linux version, so
        # the watcher exits quietly and gaming.game_running() stays None (no heartbeat file = no game).
        if args.once:
            print(json.dumps({"roots": [], "game": None}))
        return 0

    if not args.once and not acquire_single_instance():
        return 0
    cfg = load_games_config()
    extra = [r for r in os.environ.get("RELAY_GAMEWATCH_ROOTS", "").split(";") if r]
    if args.roots:
        roots = [r for r in args.roots if os.path.isdir(r)]
        names = []
    else:
        roots = detect_roots(extra=cfg["extra_roots"] + extra)
        names = DEFAULT_NAMES + cfg["names"]
    excludes = DEFAULT_EXCLUDES + cfg["exclude"]

    sys.path.insert(0, str(HERE))
    import relay
    r = relay.Relay()
    w = Watcher(list_processes, time.time, lambda: r.stop_local(), r.ollama_running,
                data_dir=args.data_dir or DATA, roots=roots, names=names, excludes=excludes, dry_run=args.dry_run)
    w.log(f"watcher started{' [dry run]' if args.dry_run else ''}; roots: {'; '.join(roots)}")
    interval = args.interval or float(r.cfg.get("gaming", {}).get("interval", 3))
    if args.once:
        w.tick()
        print(json.dumps({"roots": roots, "game": w.current}))
        return 0
    import pause
    while True:
        try:
            if not pause.is_paused(data_dir=args.data_dir or DATA):
                w.tick()
        except Exception as e:  # one bad look must not end the watcher
            try:
                w.log(f"look failed: {e}")
            except Exception:
                pass
        time.sleep(interval)


if __name__ == "__main__":
    sys.exit(main())
