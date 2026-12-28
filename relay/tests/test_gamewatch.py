"""Game watcher tests: fake process list, fake clock, fake stop. No real processes, no real data dir."""
import json
import tempfile
import unittest
from pathlib import Path

import gamewatch
import gaming
from unittest import mock
from gamewatch import Proc, Watcher


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def make(procs, roots=(), names=(), ollama=None, dry=False, tmp=None):
    tmp = Path(tmp or tempfile.mkdtemp())
    state = {"procs": procs, "stops": 0, "ollama": ollama if ollama is not None else [False]}
    clock = Clock()

    def stop():
        state["stops"] += 1
        state["ollama"][0] = False

    w = Watcher(lister=lambda: state["procs"], clock=clock, stop=stop,
                ollama_running=lambda: state["ollama"][0], data_dir=tmp,
                roots=list(roots), names=list(names), dry_run=dry)
    return w, state, clock, tmp


class IsGameTests(unittest.TestCase):
    def test_path_under_root_is_game(self):
        p = Proc(10, "thing.exe", r"D:\Games\Fortnite\bin\thing.exe")
        self.assertTrue(gamewatch.is_game(p, [r"D:\Games"], [], gamewatch.DEFAULT_EXCLUDES))

    def test_root_match_is_case_insensitive_and_whole_folder(self):
        ok = Proc(1, "a.exe", r"d:\games\x\a.exe")
        sibling = Proc(2, "b.exe", r"D:\GamesExtra\b.exe")
        self.assertTrue(gamewatch.is_game(ok, [r"D:\Games"], [], []))
        self.assertFalse(gamewatch.is_game(sibling, [r"D:\Games"], [], []))

    def test_known_name_without_path(self):
        p = Proc(3, "VALORANT-Win64-Shipping.exe", None)
        self.assertTrue(gamewatch.is_game(p, [], gamewatch.DEFAULT_NAMES, []))

    def test_unrelated_process_is_not_game(self):
        p = Proc(4, "notepad.exe", r"C:\Windows\notepad.exe")
        self.assertFalse(gamewatch.is_game(p, [r"D:\Games"], gamewatch.DEFAULT_NAMES, gamewatch.DEFAULT_EXCLUDES))

    def test_excluded_launchers_and_helpers_inside_roots(self):
        for name in ["Steam.exe", "steamwebhelper.exe", "EpicGamesLauncher.exe", "RiotClientServices.exe",
                     "RiotClientUx.exe", "RiotClientUxRender.exe", "Riot Client.exe", "vgtray.exe",
                     "UnityCrashHandler64.exe", "CrashReportClient.exe", "vcredist_x64.exe", "setup.exe",
                     "install.exe", "EasyAntiCheat_EOS.exe", "BEService_x64.exe", "EpicWebHelper.exe"]:
            p = Proc(5, name, r"D:\Games\Riot Games\x\\" + name)
            self.assertFalse(gamewatch.is_game(p, [r"D:\Games"], gamewatch.DEFAULT_NAMES,
                                               gamewatch.DEFAULT_EXCLUDES), name)

    def test_exclude_beats_known_name(self):
        p = Proc(6, "cs2.exe", None)
        self.assertFalse(gamewatch.is_game(p, [], ["cs2.exe"], ["cs2.exe"]))


class DetectRootsTests(unittest.TestCase):
    def test_parse_vdf_libraries(self):
        text = '''"libraryfolders"
{
  "0" { "path"  "C:\\\\Program Files (x86)\\\\Steam"  "label" "" }
  "1" { "path"  "C:\\\\path\\\\to\\\\Lib"  }
}'''
        self.assertEqual(gamewatch.parse_vdf_libraries(text), [r"C:\Program Files (x86)\Steam", r"C:\path\to\Lib"])

    def test_epic_manifest_install_locations(self):
        d = Path(tempfile.mkdtemp())
        (d / "a.item").write_text(json.dumps({"InstallLocation": r"C:\path\to\GameA"}), "utf-8")
        (d / "bad.item").write_text("not json", "utf-8")
        (d / "none.item").write_text("{}", "utf-8")
        self.assertEqual(gamewatch.epic_roots(d), [r"C:\path\to\GameA"])
        self.assertEqual(gamewatch.epic_roots(d / "missing"), [])

    def test_detect_roots_uses_steam_common_and_existing_dirs_only(self):
        tmp = Path(tempfile.mkdtemp())
        lib = tmp / "lib"
        (lib / "steamapps" / "common").mkdir(parents=True)
        vdf = tmp / "libraryfolders.vdf"
        vdf.write_text('"0" { "path" "%s" }' % str(lib).replace("\\", "\\\\"), "utf-8")
        games = tmp / "Games"
        games.mkdir()
        roots = gamewatch.detect_roots(vdf_path=vdf, epic_dir=tmp / "none", fixed=[str(games), str(tmp / "nope")],
                                       drives=[])
        self.assertIn(str(lib / "steamapps" / "common"), roots)
        self.assertIn(str(games), roots)
        self.assertNotIn(str(tmp / "nope"), roots)

    def test_detect_roots_finds_drive_steamlibrary(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "SteamLibrary" / "steamapps" / "common").mkdir(parents=True)
        roots = gamewatch.detect_roots(vdf_path=tmp / "x", epic_dir=tmp / "y", fixed=[], drives=[str(tmp)])
        self.assertIn(str(tmp / "SteamLibrary" / "steamapps" / "common"), roots)

    def test_load_games_json(self):
        tmp = Path(tempfile.mkdtemp())
        f = tmp / "games.json"
        f.write_text(json.dumps({"extra_roots": ["Z:\\G"], "names": ["x.exe"], "exclude": ["y.exe"]}), "utf-8")
        cfg = gamewatch.load_games_config(f)
        self.assertEqual(cfg["extra_roots"], ["Z:\\G"])
        self.assertEqual(gamewatch.load_games_config(tmp / "missing.json")["names"], [])
        f.write_text("{{", "utf-8")
        self.assertEqual(gamewatch.load_games_config(f)["extra_roots"], [])


class WatcherTests(unittest.TestCase):
    GAME = Proc(77, "cs2.exe", r"C:\SteamLibrary\steamapps\common\CS\cs2.exe")

    def test_no_game_does_nothing(self):
        w, st, _, tmp = make([Proc(1, "notepad.exe", None)], roots=[r"C:\SteamLibrary"])
        w.tick()
        self.assertEqual(st["stops"], 0)
        self.assertFalse((tmp / "gaming.json").exists())

    def test_game_start_stops_ai_and_writes_state(self):
        w, st, clock, tmp = make([self.GAME], roots=[r"C:\SteamLibrary"])
        w.tick()
        self.assertEqual(st["stops"], 1)
        data = json.loads((tmp / "gaming.json").read_text("utf-8"))
        self.assertEqual(data["game"], "cs2.exe")
        self.assertEqual(data["pid"], 77)
        self.assertEqual(data["since"], 1000.0)
        self.assertEqual(data["heartbeat"], 1000.0)
        self.assertIn("cs2.exe", (tmp / "gamewatch.log").read_text("utf-8"))

    def test_heartbeat_refreshes_and_no_extra_stop(self):
        w, st, clock, tmp = make([self.GAME], roots=[r"C:\SteamLibrary"])
        w.tick()
        clock.t += 3
        w.tick()
        data = json.loads((tmp / "gaming.json").read_text("utf-8"))
        self.assertEqual(st["stops"], 1)
        self.assertEqual(data["since"], 1000.0)
        self.assertEqual(data["heartbeat"], 1003.0)

    def test_ollama_restarted_during_game_is_stopped_again(self):
        w, st, clock, _ = make([self.GAME], roots=[r"C:\SteamLibrary"])
        w.tick()
        st["ollama"][0] = True
        clock.t += 3
        w.tick()
        self.assertEqual(st["stops"], 2)

    def test_game_exit_removes_state_and_logs(self):
        w, st, clock, tmp = make([self.GAME], roots=[r"C:\SteamLibrary"])
        w.tick()
        st["procs"] = []
        clock.t += 3
        w.tick()
        self.assertFalse((tmp / "gaming.json").exists())
        self.assertIn("ended", (tmp / "gamewatch.log").read_text("utf-8"))
        self.assertEqual(st["stops"], 1)

    def test_dry_run_never_stops(self):
        w, st, _, tmp = make([self.GAME], roots=[r"C:\SteamLibrary"], dry=True)
        st["ollama"][0] = True
        w.tick()
        w.tick()
        self.assertEqual(st["stops"], 0)
        self.assertTrue((tmp / "gaming.json").exists())

    def test_a_process_is_looked_at_once(self):
        w, state, _, _ = make([Proc(1, "a.exe", "/a.exe")], names=["game.exe"])
        w.tick()
        with mock.patch.object(gamewatch, "is_game", wraps=gamewatch.is_game) as asked:
            w.tick()
            state["procs"] = state["procs"] + [Proc(2, "game.exe", None)]
            w.tick()
        self.assertEqual((asked.call_count, w.current["game"]), (1, "game.exe"))
        state["procs"] = []
        w.tick()
        self.assertEqual(w.known, {})

    @unittest.skipUnless(gamewatch.os.name == "nt", "lists Windows processes")
    def test_a_path_is_asked_for_once(self):
        me = gamewatch.os.getpid()
        first = {p.pid: p.path for p in gamewatch.list_processes()}
        key = next(k for k in gamewatch._paths if k[0] == me)
        with mock.patch.dict(gamewatch._paths, {key: "kept"}):
            again = {p.pid: p.path for p in gamewatch.list_processes()}
        self.assertTrue(first[me].lower().endswith(".exe"))
        self.assertEqual(again[me], "kept")

    def test_lister_failure_keeps_state_and_does_not_raise(self):
        w, st, _, tmp = make([self.GAME], roots=[r"C:\SteamLibrary"])
        w.tick()

        def boom():
            raise OSError("snapshot failed")
        w.lister = boom
        w.tick()
        self.assertTrue((tmp / "gaming.json").exists())

    def test_game_switch_updates_name(self):
        w, st, _, tmp = make([self.GAME], roots=[r"C:\SteamLibrary"])
        w.tick()
        st["procs"] = [Proc(99, "FortniteClient-Win64-Shipping.exe", None)]
        w.names = list(gamewatch.DEFAULT_NAMES)
        w.tick()
        self.assertEqual(json.loads((tmp / "gaming.json").read_text("utf-8"))["game"],
                         "FortniteClient-Win64-Shipping.exe")

    def test_log_rotates_at_1mb(self):
        w, st, _, tmp = make([], roots=[])
        log = tmp / "gamewatch.log"
        log.write_text("x" * (1024 * 1024 + 1), "utf-8")
        w.log("hello")
        self.assertTrue((tmp / "gamewatch.log.1").exists())
        self.assertLess(log.stat().st_size, 1000)


class GamingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.f = self.tmp / "gaming.json"

    def test_missing_returns_none(self):
        self.assertIsNone(gaming.game_running(self.f, clock=lambda: 5))

    def test_fresh_returns_dict(self):
        self.f.write_text(json.dumps({"game": "cs2.exe", "pid": 1, "since": 90, "heartbeat": 100}), "utf-8")
        r = gaming.game_running(self.f, clock=lambda: 120)
        self.assertEqual(r["name"], "cs2.exe")
        self.assertEqual(r["since"], 90)

    def test_stale_heartbeat_returns_none(self):
        self.f.write_text(json.dumps({"game": "cs2.exe", "pid": 1, "since": 90, "heartbeat": 100}), "utf-8")
        self.assertIsNone(gaming.game_running(self.f, clock=lambda: 131))

    def test_a_reader_holding_the_file_does_not_stop_the_watcher(self):
        import gamewatch
        real, calls = gamewatch.os.replace, []

        def busy(a, b):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError("in use")
            return real(a, b)
        w = gamewatch.Watcher.__new__(gamewatch.Watcher)
        w.current, w.data_dir = {"game": "g.exe", "pid": 1, "since": 5}, self.f.parent
        with mock.patch.object(gamewatch.os, "replace", busy), mock.patch.object(gamewatch.time, "sleep"):
            w._write_state(9)
        self.assertEqual(json.loads(self.f.read_text("utf-8"))["heartbeat"], 9)

    def test_corrupt_returns_none(self):
        self.f.write_text("{{{", "utf-8")
        self.assertIsNone(gaming.game_running(self.f, clock=lambda: 1))


if __name__ == "__main__":
    unittest.main()
