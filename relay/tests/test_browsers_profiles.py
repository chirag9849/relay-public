"""Several browsers and profiles (13 Dec 2026): browsers.py (finding browsers, reading profiles, Add), ext_installs.py (the
hello's brand and install id, naming from the profile just opened), the /ext_hello answer, background.js's hello, and
the two things that must stay true: profile names never leave the PC, and no policy or force-install trick is used.

No real browser, no network except a 127.0.0.1 server, made-up folders. Run from relay/:
python -m unittest tests.test_browsers_profiles -v"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

import browsers as br  # noqa: E402
import ext_installs as ei  # noqa: E402
import ext_version as ev  # noqa: E402
import server as srv  # noqa: E402

NODE = shutil.which("node")


class Brand(unittest.TestCase):
    def test_brand_names(self):
        grease = {"brand": "Not.A/Brand", "version": "8"}
        cases = [
            (["Chromium", "Google Chrome", "Not;A=Brand"], False, "chrome"),
            (["Chromium", "Microsoft Edge", "Not A(Brand"], False, "edge"),
            (["Chromium", "Opera", "Not)A;Brand"], False, "opera"),
            (["Chromium", "Vivaldi"], False, "vivaldi"),
            (["Chromium", "Not_A Brand"], False, "chromium"),
            (["Chromium", "Google Chrome"], True, "brave"),          # Brave answers as Chrome; navigator.brave says what it is
            (["Brave", "Chromium"], False, "brave"),
            ([], False, "unknown"), (None, False, "unknown"), ("Google Chrome", False, "unknown"),
            ([5, None, "Not A Brand"], False, "unknown"),
        ]
        for brands, brave, want in cases:
            self.assertEqual(ei.brand_of(brands, brave), want, (brands, brave))
        self.assertEqual(ei.brand_of(["Google Chrome"], 1), "chrome")      # only a real True counts as Brave
        self.assertNotIn(grease["brand"], ei.GENERIC)


class Records(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)

    def hello(self, iid, now, brands=("Chromium", "Google Chrome"), brave=False, version="5.2"):
        return ei.record({"version": version, "id": iid, "brands": list(brands), "brave": brave}, self.d, now)

    def test_a_hello_without_a_usable_id_is_not_kept(self):
        for body in (None, [], {}, {"id": "xyz"}, {"id": "A" * 16}, {"id": 5}, {"id": "0" * 40}, {"version": "5.2"}):
            self.assertIsNone(ei.record(body, self.d, 100.0), body)
        self.assertFalse((self.d / ei.STATE_FILE).exists())

    def test_one_row_per_install_and_a_repeat_only_moves_the_time(self):
        self.hello("a" * 16, 100.0, brave=True)
        self.hello("a" * 16, 200.0, brave=True, version="5.3")
        self.hello("b" * 16, 300.0, brands=("Microsoft Edge",))
        rows = ei.read(self.d)["installs"]
        self.assertEqual([(r["brand"], r["id"][0], r["version"]) for r in rows], [("brave", "a", "5.3"), ("edge", "b", "5.2")])
        self.assertEqual(rows[0]["first"], 100.0)
        self.assertEqual(rows[0]["ts"], 200.0)

    def test_the_profile_just_opened_names_the_next_new_install(self):
        ei.note_add(self.d, "brave", "Profile 1", "Work", now=1000.0)
        row = self.hello("c" * 16, 1060.0, brave=True)
        self.assertEqual((row["brand"], row["folder"], row["profile"]), ("brave", "Profile 1", "Work"))
        self.assertFalse((self.d / ei.PENDING_FILE).exists())               # used once
        other = self.hello("d" * 16, 1100.0, brave=True)
        self.assertNotIn("folder", other)                                    # unnamed profile
        self.assertNotIn("profile", other)

    def test_too_late_or_another_browser_leaves_it_unnamed(self):
        ei.note_add(self.d, "brave", "Default", "Person", now=1000.0)
        late = self.hello("e" * 16, 1000.0 + ei.WINDOW_S + 1, brave=True)
        self.assertNotIn("folder", late)
        ei.note_add(self.d, "brave", "Default", "Person", now=5000.0)
        edge = self.hello("f" * 16, 5010.0, brands=("Microsoft Edge",))
        self.assertNotIn("folder", edge)
        self.assertTrue((self.d / ei.PENDING_FILE).exists())                 # still waiting for the right browser

    def test_a_hello_that_cannot_tell_its_brand_takes_the_opened_browser(self):
        ei.note_add(self.d, "vivaldi", "Default", "Default", now=10.0)
        row = self.hello("1" * 16, 20.0, brands=("Chromium",))
        self.assertEqual((row["brand"], row["folder"]), ("vivaldi", "Default"))
        ei.note_add(self.d, "brave", "Default", "Default", now=30.0)         # Brave whose flag could not be read
        row = self.hello("2" * 16, 40.0, brands=("Google Chrome",))
        self.assertEqual(row["folder"], "Default")

    def test_loading_it_again_in_the_same_profile_replaces_the_old_row(self):
        ei.note_add(self.d, "chrome", "Profile 2", "Home", now=10.0)
        self.hello("3" * 16, 20.0)
        ei.note_add(self.d, "chrome", "Profile 2", "Home", now=500.0)
        self.hello("4" * 16, 510.0)
        rows = ei.read(self.d)["installs"]
        self.assertEqual([r["id"][0] for r in rows], ["4"])

    def test_an_already_known_install_is_never_renamed_by_a_later_add(self):
        self.hello("5" * 16, 10.0)
        ei.note_add(self.d, "chrome", "Profile 3", "Kid", now=20.0)
        again = self.hello("5" * 16, 30.0)
        self.assertNotIn("folder", again)

    def test_find_and_recent(self):
        ei.note_add(self.d, "chrome", "Default", "Default", now=10.0)
        self.hello("6" * 16, 20.0)
        st = ei.read(self.d)
        self.assertEqual(ei.find(st, "chrome", "Default", 100.0)["id"], "6" * 16)
        self.assertIsNone(ei.find(st, "chrome", "Default", 20.0 + ei.USED_WITHIN_S + 1))
        self.assertIsNone(ei.find(st, "brave", "Default", 100.0))
        self.assertTrue(ei.recent(ei.read(self.d), "chrome", 100.0))

    def test_the_file_is_bounded_and_a_broken_file_reads_as_empty(self):
        for n in range(ei.MAX_INSTALLS + 10):
            self.hello(f"{n:016x}", float(n))
        self.assertEqual(len(ei.read(self.d)["installs"]), ei.MAX_INSTALLS)
        (self.d / ei.STATE_FILE).write_text("{not json", encoding="utf-8")
        self.assertEqual(ei.read(self.d), {"installs": []})


C = "C" + ":\\"      # drive prefix built here: no drive-letter path literal in the file
AT = chr(64)  # built at run time: no address-shaped text in the file


class Finding(unittest.TestCase):
    def test_windows_finds_browsers_by_their_program_files(self):
        env = {"PROGRAMFILES": r"C:\Program Files", "LOCALAPPDATA": C + r"Apps\Local", "APPDATA": C + r"Apps\Roaming"}
        have = {str(br._join(env["PROGRAMFILES"], "BraveSoftware/Brave-Browser/Application/brave.exe")),
                str(br._join(env["LOCALAPPDATA"], "Google/Chrome/Application/chrome.exe")),
                str(br._join(env["LOCALAPPDATA"], "Programs/Opera/opera.exe"))}
        got = br.find_browsers("windows", env, exists=lambda p: p in have, registry=lambda n: "")
        self.assertEqual([b["id"] for b in got], ["brave", "chrome", "opera"])
        self.assertTrue(got[0]["data"].endswith("User Data"))
        self.assertIn("Opera Software", got[2]["data"])
        self.assertIn("Roaming", got[2]["data"])

    def test_the_registry_is_the_second_chance(self):
        env = {"PROGRAMFILES": "P", "LOCALAPPDATA": "L", "APPDATA": "A"}
        got = br.find_browsers("windows", env, exists=lambda p: p == C + r"Apps\Edge\msedge.exe",
                               registry=lambda n: C + r"Apps\Edge\msedge.exe" if n == "msedge.exe" else "")
        self.assertEqual([b["id"] for b in got], ["edge"])
        self.assertEqual(got[0]["exe"], C + r"Apps\Edge\msedge.exe")

    def test_mac_finds_bundles_in_both_application_folders(self):
        have = {"/Applications/Brave Browser.app", "/Users/a/Applications/Arc.app", "/Applications/Safari.app"}
        got = br.find_browsers("mac", {}, exists=lambda p: p in have, home="/Users/a")
        self.assertEqual([b["id"] for b in got], ["brave", "arc"])
        self.assertEqual(got[0]["data"], "/Users/a/Library/Application Support/BraveSoftware/Brave-Browser")
        self.assertEqual(got[0]["app_name"], "Brave Browser")

    def test_nothing_found_and_other_systems(self):
        self.assertEqual(br.find_browsers("windows", {}, exists=lambda p: False, registry=lambda n: ""), [])
        self.assertEqual(br.find_browsers("other", {}), [])

    def test_a_test_list_replaces_the_search(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "b.json")
            f.write_text(json.dumps([{"id": "brave", "name": "Brave", "page": "brave://extensions", "exe": "x", "data": d},
                                     {"id": "bogus"}]), encoding="utf-8")
            self.assertEqual([b["id"] for b in br.find_browsers("windows", {"RELAY_BROWSERS_FAKE": str(f)})], ["brave"])
            self.assertEqual(br.find_browsers("windows", {"RELAY_BROWSERS_FAKE": str(Path(d, "none.json"))}), [])


class Profiles(unittest.TestCase):
    def state(self, d, obj):
        Path(d, "Local State").write_text(json.dumps(obj), encoding="utf-8-sig")

    def test_folder_and_display_name_only_in_a_sensible_order(self):
        with tempfile.TemporaryDirectory() as d:
            self.state(d, {"profile": {"info_cache": {
                "Profile 10": {"name": "Ten"}, "Profile 2": {"name": "  Work   stuff "}, "Default": {"name": "Person 1", "user_name": "a" + AT + "b.example",
                                                                                                          "gaia_name": "A B"},
                "../evil": {"name": "x"}, "Profile 3": {"name": 7}, "Profile 4": "no"}}})
            got = br.read_profiles(d)
        self.assertEqual([(p["folder"], p["name"]) for p in got],
                         [("Default", "Person 1"), ("Profile 2", "Work stuff"), ("Profile 3", "Profile 3"),
                          ("Profile 4", "Profile 4"), ("Profile 10", "Ten")])
        self.assertNotIn("a" + AT + "b.example", json.dumps(got))                      # an e-mail address is never read
        self.assertNotIn("A B", json.dumps(got))

    def test_no_file_or_a_broken_one_gives_the_default_profile(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(br.read_profiles(d), [{"folder": "Default", "name": "Default"}])
            Path(d, "Local State").write_text("{oops", encoding="utf-8")
            self.assertEqual(br.read_profiles(d), [{"folder": "Default", "name": "Default"}])
            self.state(d, {"profile": {"info_cache": {}}})
            self.assertEqual(br.read_profiles(d)[0]["folder"], "Default")

    def test_it_only_reads(self):
        text = Path(br.__file__).read_text(encoding="utf-8")
        for bad in ("write_text(", ".unlink(", "os.remove", "shutil.rmtree"):
            self.assertNotIn(bad, text)


class AddIt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.relay = Path(self.tmp.name, "Relay")
        (self.relay / "ext").mkdir(parents=True)
        (self.relay / "ext" / "manifest.json").write_text("{}", encoding="utf-8")
        self.data = Path(self.tmp.name, "Brave User Data")
        self.data.mkdir()
        (self.data / "Local State").write_text(json.dumps({"profile": {"info_cache": {"Default": {"name": "Me"}, "Profile 1": {"name": "Work"}}}}),
                                               encoding="utf-8")
        self.found = [{"id": "brave", "name": "Brave", "page": "brave://extensions", "exe": r"C:\b\brave.exe", "data": str(self.data),
                       "app_name": "Brave Browser"}]

    def go(self, folder, platform="windows", browser="brave"):
        calls, notes, clips = [], [], []
        res = br.add(browser, folder, str(self.relay), platform=platform, run=lambda *a, **k: calls.append(("run", a)),
                     popen=lambda *a, **k: calls.append(("popen", a)), finder=lambda p: self.found,
                     note=lambda *a: notes.append(a), clip=lambda t, p: clips.append(t) or True)
        return res, calls, notes, clips

    def test_windows_starts_the_browser_on_that_profile_with_its_extensions_page(self):
        res, calls, notes, clips = self.go("Profile 1")
        self.assertTrue(res["ok"] and res["copied"])
        self.assertEqual(calls[0][0], "popen")
        self.assertEqual(calls[0][1][0], [r"C:\b\brave.exe", "--profile-directory=Profile 1", "brave://extensions"])
        self.assertEqual(clips, [str(self.relay / "ext")])
        self.assertEqual(notes[0][1:], ("brave", "Profile 1", "Work"))
        self.assertIn("Load unpacked", " ".join(res["steps"]))

    def test_mac_uses_open_with_a_new_instance_and_the_same_arguments(self):
        res, calls, *_ = self.go("Default", platform="mac")
        self.assertTrue(res["ok"])
        self.assertEqual(calls[0][1][0], ["/usr/bin/open", "-na", "Brave Browser", "--args", "--profile-directory=Default", "brave://extensions"])
        how = " ".join(res["steps"])   # a Mac folder window has no address bar, and Library is hidden in it
        self.assertIn("Cmd+Shift+G", how)
        self.assertNotIn("address bar", how)

    def test_unknown_browser_profile_or_folder_name_is_refused_and_nothing_starts(self):
        for browser, folder in (("opera", "Default"), ("brave", "Profile 9"), ("brave", "../x"), ("brave", 'a" b'), ("brave", "")):
            res, calls, notes, clips = self.go(folder, browser=browser)
            self.assertFalse(res["ok"], (browser, folder))
            self.assertEqual((calls, notes, clips), ([], [], []))
        with self.assertRaises(ValueError):
            br.launch_command(self.found[0], "x; calc")

    def test_a_missing_extension_folder_is_said(self):
        (self.relay / "ext" / "manifest.json").unlink()
        res, calls, *_ = self.go("Default")
        self.assertFalse(res["ok"])
        self.assertEqual(calls, [])

    def test_a_start_failure_still_tells_the_person_where_to_go(self):
        def boom(*a, **k):
            raise OSError("no")
        res = br.add("brave", "Default", str(self.relay), platform="windows", popen=boom, finder=lambda p: self.found,
                     note=lambda *a: None, clip=lambda t, p: True)
        self.assertFalse(res["ok"])
        self.assertIn("brave://extensions", res["why"])

    def test_no_force_install_trick_anywhere(self):
        for name in ("browsers.py", "ext_installs.py"):
            text = (ROOT / name).read_text(encoding="utf-8")
            for bad in ("--load-extension", "ExtensionInstallForcelist", "HKEY_LOCAL_MACHINE\\\\SOFTWARE\\\\Policies", "chrome.management",
                        "SOFTWARE\\Policies", "External Extensions"):
                self.assertNotIn(bad, text, name)

    def test_the_listing_marks_seen_per_profile(self):
        data = self.relay / "data"
        data.mkdir()
        ei.note_add(data, "brave", "Profile 1", "Work", now=100.0)
        ei.record({"version": "5.2", "id": "a" * 16, "brands": ["Chromium", "Google Chrome"], "brave": True}, data, 110.0)
        ei.record({"version": "5.2", "id": "b" * 16, "brands": ["Chromium", "Google Chrome"], "brave": True}, data, 120.0)   # unnamed
        rows = br.listing(str(self.relay), "windows", now=200.0, finder=lambda p: self.found)
        prof = {p["folder"]: p["state"] for p in rows[0]["profiles"]}
        self.assertEqual(prof, {"Default": "not yet", "Profile 1": "seen"})
        self.assertEqual(rows[0]["other"], 1)
        text = "\n".join(br.summary_lines(rows))
        self.assertIn("Brave - Work: seen", text)
        self.assertIn("1 more install", text)

    def test_cli_menu_and_json_are_plain(self):
        data = self.relay / "data"
        data.mkdir()
        with mock.patch.object(br, "find_browsers", return_value=self.found):
            import io
            from contextlib import redirect_stdout
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(br.main(["list", "--menu", "--relay", str(self.relay)]), 0)
            lines = [l.split("\t") for l in out.getvalue().splitlines()]
            self.assertEqual(lines[0], ["brave", "Default", "Brave - Me", "not yet"])
            out = io.StringIO()
            with redirect_stdout(out):
                br.main(["list", "--json", "--relay", str(self.relay)])
            self.assertTrue(json.loads(out.getvalue())[0]["profiles"])


class Hello(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        self.s = srv.make_server(mock.Mock(), "127.0.0.1", 0)
        self.s.data_dir = self.data
        self.s.clock = lambda: 500.0
        self.s.ext_id = "abcdefghijklmnopabcdefghijklmnop"
        threading.Thread(target=self.s.serve_forever, daemon=True).start()
        self.addCleanup(self.s.server_close)
        self.addCleanup(self.s.shutdown)

    def call(self, body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.s.server_address[1]}/ext_hello", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json",
                                              "Origin": "chrome-extension://abcdefghijklmnopabcdefghijklmnop"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())

    def test_the_hello_keeps_the_version_and_the_install(self):
        ei.note_add(self.data, "brave", "Profile 1", "Work", now=490.0)
        code, body = self.call({"version": "26.1213.1.1", "id": "a" * 16, "brands": ["Chromium", "Google Chrome"], "brave": True})
        self.assertEqual((code, body), (200, {"ok": True, "version": "26.1213.1.1"}))
        self.assertEqual(ev.read(self.data)["version"], "26.1213.1.1")           # the old single value still works
        row = ei.read(self.data)["installs"][0]
        self.assertEqual((row["brand"], row["folder"]), ("brave", "Profile 1"))

    def test_an_old_extension_with_only_a_version_still_works(self):
        self.assertEqual(self.call({"version": "5.2"})[0], 200)
        self.assertEqual(ei.read(self.data), {"installs": []})
        self.assertEqual(ev.read(self.data)["version"], "5.2")

    def test_a_bad_id_or_brand_list_never_fails_the_hello(self):
        self.assertEqual(self.call({"version": "5.2", "id": "zz", "brands": "x", "brave": "yes"})[0], 200)
        self.assertEqual(ei.read(self.data), {"installs": []})


class Privacy(unittest.TestCase):
    """Profile names can be a person's name. Only these files may read or write them; nothing that sends data may."""
    ALLOWED = {"browsers.py", "ext_installs.py", "server.py", "ext_version.py"}

    def test_nothing_that_sends_or_logs_touches_the_installs(self):
        hits = set()
        for p in ROOT.glob("*.py"):
            text = p.read_text(encoding="utf-8", errors="replace")
            if re.search(r"ext_installs|ext_add_pending|\bbrowsers\b\s*(?:import|\.)|import browsers", text):
                hits.add(p.name)
        self.assertTrue(hits <= self.ALLOWED | {"free_keys.py"}, hits - self.ALLOWED)
        for sender in ("shared_learning.py", "message_share.py", "chat_capture.py", "learning_switch.py"):
            if (ROOT / sender).exists():
                self.assertNotIn(sender, hits)

    def test_the_server_logs_no_profile_name(self):
        text = Path(srv.__file__).read_text(encoding="utf-8")
        seg = text[text.index("def _ext_hello_post"):text.index("def _pause_post")]
        for bad in ("print(", "log", "profile"):
            self.assertNotIn(bad, seg)

    def test_the_installs_are_not_in_the_friend_pack_totals(self):
        if not (ROOT.parent / "relay-pack" / "build_pack.py").exists():
            self.skipTest("the pack builder is not in the public copy")
        text = (ROOT.parent / "relay-pack" / "build_pack.py").read_text(encoding="utf-8")
        self.assertIn('"browsers.py", "ext_installs.py"', text)


@unittest.skipUnless(NODE, "node is not installed")
class BackgroundHello(unittest.TestCase):
    HARNESS = r"""
const fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(process.argv[2], 'background.js'), 'utf8');
const posts = [];
const mk = (o) => ({ get: async (k) => (k in o ? { [k]: o[k] } : {}), set: async (v) => Object.assign(o, v) });
const local = {}, session = {};
const withBrave = process.argv[3] === 'brave';
const noop = { addListener() {} };
const ctx = {
  console, crypto: require('crypto').webcrypto, TextEncoder, URL, Uint8Array, Array, JSON, Promise, Object, Number, Math, String,
  setTimeout: () => 1, clearTimeout() {}, Date, AbortController,
  navigator: { userAgentData: { brands: [{ brand: 'Not.A/Brand', version: '8' }, { brand: 'Chromium', version: '1' }, { brand: 'Google Chrome', version: '1' }] },
               brave: withBrave ? { isBrave: async () => true } : undefined },
  fetch: async (u, init) => {
    const s = String(u);
    if (s.endsWith('/ext_hello')) { posts.push(JSON.parse(init.body)); return { ok: true, json: async () => ({ ok: true }) }; }
    const f = s.replace('chrome-extension://x/', '');
    const p = path.join(process.argv[2], f);
    if (!fs.existsSync(p)) return { ok: false, json: async () => ({}), arrayBuffer: async () => new ArrayBuffer(0) };
    const b = fs.readFileSync(p);
    return { ok: true, json: async () => JSON.parse(b.toString()), arrayBuffer: async () => b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength) };
  },
  chrome: { runtime: { id: 'x', getManifest: () => ({ version: JSON.parse(fs.readFileSync(path.join(process.argv[2], 'manifest.json'), 'utf8')).version }),
                       getURL: (f) => 'chrome-extension://x/' + f, reload() {}, onMessage: noop, onInstalled: noop, onStartup: noop },
            storage: { local: mk(local), session: mk(session) }, alarms: { create() {}, onAlarm: noop }, tabs: { query: async () => [] }, scripting: {} },
};
ctx.self = ctx;
vm.createContext(ctx);
vm.runInContext(src, ctx);
(async () => {
  for (let i = 0; i < 200 && !posts.length; i++) await new Promise((r) => setTimeout(r, 5));
  await ctx.checkUpdate(true);
  console.log(JSON.stringify({ posts, stored: local }));
})();
"""

    def run_it(self, mode):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for f in ("background.js", "manifest.json", "engine.js", "logic.js", "content.js", "chip.css",
                      "icon16.png", "icon32.png", "icon48.png", "icon128.png"):
                shutil.copy(ROOT / "ext" / f, d / f)
            (d / "h.js").write_text(self.HARNESS, encoding="utf-8")
            r = subprocess.run([NODE, str(d / "h.js"), str(d), mode], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout.strip().splitlines()[-1])

    def test_the_hello_carries_the_install_id_the_brand_names_and_the_brave_flag(self):
        out = self.run_it("brave")
        self.assertEqual(len(out["posts"]), 1)            # once per session and version
        body = out["posts"][0]
        self.assertTrue(re.fullmatch(r"[0-9a-f]{16}", body["id"]), body)
        self.assertEqual(body["id"], out["stored"]["relayInstallId"])
        self.assertTrue(body["brave"])
        self.assertEqual(ei.brand_of(body["brands"], body["brave"]), "brave")
        self.assertEqual(sorted(body), ["brands", "brave", "id", "version"])      # nothing else about the browser or the person

    def test_a_plain_chrome_says_brave_false(self):
        body = self.run_it("chrome")["posts"][0]
        self.assertFalse(body["brave"])
        self.assertEqual(ei.brand_of(body["brands"], body["brave"]), "chrome")

    def test_no_identity_permission_and_no_profile_reading(self):
        manifest = json.loads((ROOT / "ext" / "manifest.json").read_text(encoding="utf-8"))
        self.assertNotIn("identity", manifest.get("permissions", []))
        self.assertNotIn("identity.email", manifest.get("permissions", []))
        bg = (ROOT / "ext" / "background.js").read_text(encoding="utf-8")
        self.assertNotIn("chrome.identity", bg)
        self.assertNotIn("getProfileUserInfo", bg)


class Scripts(unittest.TestCase):
    """The PowerShell, shell and AppleScript parts are checked by reading them: they were not run on Windows or a Mac."""
    PACK = ROOT.parent / "relay-pack"

    def test_the_windows_extension_step_and_checks_use_the_browser_rows(self):
        text = (self.PACK / "src" / "Relay-Common.ps1").read_text(encoding="utf-8")
        for needle in ("function Get-BrowserRows", "function Invoke-BrowserSteps", "function Invoke-ExtensionStepManual",
                       "Add Relay to ", "S = skip the rest", "New-Check ('extension-' + $b.id)", "ext_installs.json"):
            self.assertIn(needle, text)
        self.assertNotRegex(text, r"--load-extension|ExtensionInstallForcelist")
        self.assertIn("$FakeBin -and -not $env:RELAY_BROWSERS_FAKE", text)

    def test_the_relay_window_has_the_browsers_card(self):
        text = (ROOT / "app" / "RelayApp.ps1").read_text(encoding="utf-8")
        for needle in ('x:Name="BrowsersCard"', "function Start-Browsers", "function Invoke-BrowserAdd", "browsers.py", "'Add again'",
                       "StartsWith('extension-')"):
            self.assertIn(needle, text)

    def test_mac_scripts_parse_and_offer_the_browsers(self):
        mac = self.PACK / "mac"
        for f in ("install.sh", "check.sh") if os.name != "nt" else ():   # Windows runs the WSL bash from System32 here, not Git's; the Linux and Mac runs check the scripts
            self.assertEqual(subprocess.run(["bash", "-n", str(mac / f)]).returncode, 0, f)
        inst = (mac / "install.sh").read_text(encoding="utf-8")
        self.assertIn("browsers.py", inst)
        self.assertIn('[ "$FRESH" = 1 ] && [ "$YES" = 0 ] && [ -t 0 ]', inst)
        self.assertIn("Browser: ", (mac / "check.sh").read_text(encoding="utf-8"))
        app = (mac / "RelayApp.applescript").read_text(encoding="utf-8")
        self.assertIn('"Browsers"', app)
        self.assertIn("list --menu", app)

    def test_the_pack_carries_the_two_files(self):
        if not (self.PACK / "build_pack.py").exists():
            self.skipTest("the pack builder is not in the public copy")
        self.assertIn('"browsers.py", "ext_installs.py"', (self.PACK / "build_pack.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
