"""The Relay window (app/RelayApp.ps1) on a fake install, with no window: -Shot draws to a file. And Start-RelayApp.vbs."""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RELAY = Path(__file__).resolve().parent.parent
_hidden = importlib.util.spec_from_file_location("_hidden_desktop", Path(__file__).resolve().parent / "hidden_desktop.py")
hidden_desktop = importlib.util.module_from_spec(_hidden)
_hidden.loader.exec_module(hidden_desktop)
CHECKS = [("python", "OK", "found"), ("plan", "NOT TESTED", "could not check Claude Code."), ("server", "OK", "answers"), ("hooks", "OK", "in settings"),
          ("activation", "OK", "activated."), ("extension", "NOT YET", "not loaded in the browser yet."),
          ("tools", "NOT YET", "missing: uv"), ("profile", "OK", "saved")]


def _owner_build() -> bool:
    """False in the public copy, where offload_plan.OWNER_BUILD is published off: no folder is the owner's copy there."""
    if str(RELAY) not in sys.path:
        sys.path.insert(0, str(RELAY))
    try:
        import offload_plan
        return bool(offload_plan.OWNER_BUILD)
    except Exception:
        return False


OWNER_ONLY = "the owner's copy only (the public copy has OWNER_BUILD off, so every copy reads as a friend copy)"


@unittest.skipUnless(os.name == "nt", "Windows only")
class RelayAppTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="relay app "))          # a space, as in many user names
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "data").mkdir()
        (self.dir / "app").mkdir()
        for f in ("app/RelayApp.ps1", "app/relay.ico", "pause.py"):
            shutil.copy(RELAY / f, self.dir / f)
        (self.dir / "pythonw.path").write_text(str(Path(sys.executable).with_name("pythonw.exe")), encoding="ascii")
        self.checks(CHECKS)

    def friend(self, **status):
        (self.dir / "activation_policy.json").write_text("{}", encoding="ascii")
        s = {"state": "ok", "version": "4.21", "newer": "", "asked": True, **status}
        (self.dir / "updater.py").write_text(
            "import sys\nif '--status' in sys.argv:\n    print(%r)\nelse:\n    print('Relay is now on version 4.22.')\n"
            "    raise SystemExit(%d)\n" % (json.dumps(s), status.get("code", 0)), encoding="utf-8")

    def checks(self, rows, parts=None):
        doc = {"checks": [{"id": i, "label": i, "status": s, "note": n, "fix": "Run the setup."} for i, s, n in rows]}
        if parts is not None:
            doc["parts"] = [{"id": i, "name": n, "plain": "what " + i + " does", "on": on} for i, n, on in parts]
        body = json.dumps(doc)
        (self.dir / "Check-Relay.ps1").write_text(
            "param($Target,$Json,[switch]$TestKey,$Only)\n"
            "Add-Content -LiteralPath (Join-Path $Target 'calls.txt') \"json=$([bool]$Json) key=$TestKey only=$Only\"\n"
            f"if ($Json) {{ [IO.File]::WriteAllText($Json, '{body}') }}\n", encoding="ascii")

    def shot(self, press="", env=None):
        png = self.dir / "shot.png"
        p = hidden_desktop.run(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File",
                                self.dir / "app/RelayApp.ps1", "-Shot", png, "-Press", press],
                               env={**os.environ, **env} if env else None, timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertGreater(png.stat().st_size, 5000)
        got = json.loads(Path(str(png) + ".json").read_text(encoding="utf-8"))
        # every picture any test takes: no text under 4.5:1, as drawn, hovered, switched off or selected
        self.assertTrue(got["contrast"], "nothing was measured")
        self.assertEqual([c for c in got["contrast"] if c["ratio"] < 4.5], [], "hidden or hard to read text")
        return got

    def calls(self):
        return (self.dir / "calls.txt").read_text().splitlines()

    def test_the_window_tests_run_on_a_desktop_nobody_sees(self):
        code = ("import importlib.util,sys;s=importlib.util.spec_from_file_location('h',sys.argv[1]);"
                "h=importlib.util.module_from_spec(s);s.loader.exec_module(h);print(h.desktop_name())")
        p = hidden_desktop.run([sys.executable, "-c", code, RELAY / "deskhelper" / "run_hidden.py"], timeout=60)
        self.assertEqual(p.stdout.strip(), "RelayWindowTests", p.stderr)

    def test_a_friends_window_shows_status_update_and_setup_and_never_tests_the_key_by_itself(self):
        self.friend(newer="4.22")
        got = self.shot()["texts"]
        for t in ("Relay is working", "Activated on this PC", "[Pause]", "Version 4.22 is ready", "You have 4.21", "[Update]",
                  "Claude plan", "Could not check Claude Code.", "[Fix]", "Browser extension", "2 left to set up.", "[Show]"):
            self.assertIn(t, got)
        self.assertNotIn("Connected", got)      # finished rows are folded away until he asks
        self.assertIn("Missing: uv. Run the setup.", got)
        self.assertEqual(self.calls(), ["json=True key=False only="])

    def startup(self):
        """A made-up startup_app.py: off until the button was pressed (nothing of this computer is read)."""
        (self.dir / "startup_app.py").write_text(
            "import json, sys\n"
            "off = {'line': 'Claude no longer starts with your PC. Relay is set up to work with it.', 'button': 'Turn it back on'}\n"
            "on = {'line': 'Done. Claude starts with your PC.', 'done': True}\n"
            "print(json.dumps(on if 'on' in sys.argv else off))\n", encoding="utf-8")

    def test_a_start_that_was_removed_is_said_on_top_and_one_click_sets_it_back(self):
        self.friend()
        self.startup()
        line = "Claude no longer starts with your PC. Relay is set up to work with it."
        got = self.shot()["texts"]
        i = got.index(line)
        self.assertEqual(got[i:i + 3], [line, "[Turn it back on]", "[Not now]"])
        self.assertLess(i, got.index("Relay is working"))      # on top
        got = self.shot("StartFix")["texts"]
        i = got.index("Done. Claude starts with your PC.")
        self.assertEqual(got[i + 1], "[Close]")
        self.assertNotIn("[Not now]", got)
        self.assertNotIn("[Not now]", self.shot("StartLater")["texts"])

    def admin(self, on):
        """A stand-in admin.py that records what it was given; the status says admin only after it ran."""
        state = {"password": on, "on": on, "parts": [{"name": "Part A", "on": True}] if on else [],
                 "link": "https://example.invalid/s" if on else ""}
        self.friend(admin=state)

    def stub_admin(self, code):
        (self.dir / "admin.py").write_text(
            "import json, sys, time, pathlib\n"
            "d = pathlib.Path(__file__).parent\n"
            "(d / 'admin_seen.json').write_text(json.dumps({'argv': sys.argv, 'stdin': sys.stdin.buffer.read().decode('utf-8-sig')}))\n"
            "log = pathlib.Path(sys.argv[sys.argv.index('--log') + 1])\n"
            "log.write_text('Downloading your admin files...\\n##40\\n', encoding='utf-8')\n"
            "time.sleep(6)\n"
            "with log.open('a', encoding='utf-8') as f: f.write('##100\\nAdmin mode is on.\\n' if %d == 0 else 'It was cut. Try again.\\n')\n"
            "raise SystemExit(%d)\n" % (code, code), encoding="utf-8")

    def test_admin_a_friend_sees_nothing(self):
        self.friend()
        got = self.shot("AdminKeys")
        self.assertFalse(got["adminKeys"], "no key handler at all")
        for t in ("Admin mode", "[Unlock]", "Choose a password"):
            self.assertNotIn(t, got["texts"])

    def test_admin_the_box_shows_only_after_the_keys(self):
        self.admin(False)
        got = self.shot()
        self.assertTrue(got["adminKeys"])
        self.assertNotIn("Admin mode", got["texts"])
        got = self.shot("AdminKeys")["texts"]
        for t in ("Admin mode", "Choose a password", "Type it again", "[Unlock]"):
            self.assertIn(t, got)

    def test_admin_progress_and_a_cut_download_and_the_password_only_on_stdin(self):
        self.admin(False)
        self.stub_admin(3)
        env = {"RELAY_TEST_ADMIN_PASS": "correct horse"}
        got = self.shot("AdminKeys,AdminGo&", env)["texts"]        # the picture while it runs
        self.assertIn("Downloading your admin files...", got)
        got = self.shot("AdminKeys,AdminGo", env)["texts"]
        self.assertIn("It was cut. Try again.", got)
        self.assertIn("[Try again]", got)
        seen = json.loads((self.dir / "admin_seen.json").read_text())
        self.assertEqual(seen["stdin"].split(), ["correct", "horse", "correct", "horse"])
        self.assertNotIn("horse", " ".join(seen["argv"]))

    def test_admin_on_lists_the_extras_with_the_link_and_turn_off(self):
        self.admin(True)
        got = self.shot("AdminKeys,AdminLink")
        for t in ("Part A: on", "[Open your savings page]", "[Turn off admin mode]"):
            self.assertIn(t, got["texts"])
        self.assertNotIn("[Unlock]", got["texts"])
        self.assertEqual(got["opened"], ["https://example.invalid/s"])

    def test_show_opens_the_finished_rows(self):
        self.friend()
        got = self.shot("Fix:done")["texts"]
        self.assertIn("Connected", got)
        self.assertIn("[Hide]", got)

    def test_a_plan_that_is_missing_has_a_fix_button_and_a_working_one_is_folded_away(self):
        self.checks([(i, "NOT YET" if i == "plan" else s, n) for i, s, n in CHECKS])
        got = self.shot()["texts"]
        self.assertIn("Relay needs attention", got)
        self.assertNotIn("Anthropic key", got)
        self.checks([(i, "OK" if i == "plan" else s, n) for i, s, n in CHECKS])
        self.assertNotIn("Claude plan", self.shot()["texts"])

    def test_check_again_reads_the_list_again(self):
        self.friend()
        got = self.shot("Again")["texts"]
        self.assertIn("You have the newest version.", got)
        self.assertNotIn("[Update]", got)
        self.assertEqual(self.calls()[-1], "json=True key=False only=")

    def test_pause_and_start_go_through_pause_py(self):
        self.friend()
        got = self.shot("Power")
        self.assertIn("Relay is paused", got["texts"])
        self.assertIn("[Start]", got["texts"])
        self.assertTrue(json.loads((self.dir / "data/pause.json").read_text())["paused"])
        self.assertIn("Relay is working", self.shot("Power")["texts"])
        self.assertFalse((self.dir / "data/pause.json").exists())

    def test_update_shows_its_lines_and_the_result(self):
        self.friend(newer="4.22")
        got = self.shot("Update")
        self.assertIn("Updated to version 4.22", got["texts"])
        self.assertIn("Relay is now on version 4.22.", got["lines"])
        self.friend(newer="4.22", code=1)
        got = self.shot("Update")
        self.assertIn("The update did not finish", got["texts"])
        self.assertIn("[Update]", got["texts"])

    def test_not_activated_and_not_running_come_before_working(self):
        self.friend(state="not_activated", newer="4.22")
        got = self.shot()
        self.assertIn("Not activated on this PC", got["texts"])
        self.assertEqual(got["action"], "activate")
        self.assertNotIn("[Update]", got["texts"])
        self.friend()
        self.checks([(i, "NOT YET" if i == "server" else s, n) for i, s, n in CHECKS])
        got = self.shot()
        self.assertIn("Relay is not running", got["texts"])
        self.assertEqual(got["action"], "start")

    def test_the_tour_button_opens_the_tour_and_shows_only_while_relay_runs(self):
        got = self.shot("Tour")
        self.assertIn("[Take the tour]", got["texts"])
        self.assertEqual(got["opened"], ["http://127.0.0.1:8765/tour"])
        self.checks([(i, "NOT YET" if i == "server" else s, n) for i, s, n in CHECKS])
        self.assertNotIn("[Take the tour]", self.shot()["texts"])

    def test_opened_before_the_server_is_up_it_starts_it_and_looks_again(self):
        # Windows runs the Startup shortcuts last; a window opened earlier must not stay on "not running".
        # no VBScript: the window runs pythonw.exe (pythonw.path) on server.py itself; this stand-in only leaves a file
        (self.dir / "server.py").write_text("open(%r, 'w').close()\n" % str(self.dir / "started.txt"), encoding="ascii")
        body = {s: json.dumps({"checks": [{"id": i, "label": i, "status": s if i == "server" else st, "note": n,
                                           "fix": "Run the setup."} for i, st, n in CHECKS]}) for s in ("NOT YET", "OK")}
        (self.dir / "Check-Relay.ps1").write_text(
            "param($Target,$Json,[switch]$TestKey,$Only)\n"
            "Add-Content -LiteralPath (Join-Path $Target 'calls.txt') 'json'\n"
            "$up = Test-Path -LiteralPath (Join-Path $Target 'started.txt')\n"
            f"if ($Json) {{ [IO.File]::WriteAllText($Json, $(if ($up) {{ '{body['OK']}' }} else {{ '{body['NOT YET']}' }})) }}\n",
            encoding="ascii")
        got = self.shot()
        self.assertTrue((self.dir / "started.txt").exists(), "the window started the server")
        self.assertIn("Relay is working", got["texts"])
        self.assertEqual(len(self.calls()), 2)

    def test_opening_it_after_close_relay_starts_relay_again(self):
        # "Close Relay" on the icon left pause.json marked closed; this stand-in lifts it as the real server's start does
        (self.dir / "data/pause.json").write_text('{"paused": true, "until": null, "closed": true}', encoding="utf-8")
        (self.dir / "server.py").write_text(
            "import pause, pathlib\nd = pathlib.Path(__file__).parent\npause.reopen(d / 'data')\n"
            "(d / 'started.txt').touch()\n", encoding="ascii")
        got = self.shot()
        self.assertTrue((self.dir / "started.txt").exists(), "the window started the server")
        self.assertIn("Relay is working", got["texts"])

    def test_a_copy_without_the_invite_service_has_no_version_card(self):
        got = self.shot()["texts"]
        self.assertIn("Relay is working", got)
        for t in ("Activated on this PC", "Activation", "Profile text in Claude", "Looking for updates..."):
            self.assertNotIn(t, got)

    PARTS = [("code", "Claude Code", True), ("extras", "Helpers for Claude Code", True), ("desk", "Desktop app chip", False),
             ("browser", "Browser chip", True)]

    def parts_tool(self, exit_code=0):
        """A stand-in Relay-Parts.ps1 (never the real one: no settings, shortcuts or tasks are touched)."""
        (self.dir / "Relay-Parts.ps1").write_text(
            "param($Target,$Add,$Remove)\n"
            "Add-Content -LiteralPath (Join-Path $Target 'parts_calls.txt') \"add=$Add remove=$Remove\"\n"
            "Write-Host 'Removing Claude Code'\n"
            "Write-Host '  Done: Claude Code is removed.'\n"
            "exit %d\n" % exit_code, encoding="ascii")

    def test_the_parts_card_shows_each_part_and_only_where_the_installer_put_the_tool(self):
        self.checks(CHECKS, self.PARTS)
        got = self.shot()["texts"]
        self.assertNotIn("Parts", got)                                  # no Relay-Parts.ps1: the owner's own folder
        self.parts_tool()
        got = self.shot("Fix:done")["texts"]
        for t in ("Parts", "Claude Code", "what code does", "Installed", "Not installed", "[Remove]", "[Add]"):
            self.assertIn(t, got)
        self.assertNotIn("Desktop app", got)                            # the desk chip was not chosen: no setup row for it

    def test_a_part_button_runs_the_tool_hidden_and_reads_the_list_again(self):
        self.checks(CHECKS, self.PARTS)
        self.parts_tool()
        got = self.shot("Part:code")["texts"]
        self.assertEqual((self.dir / "parts_calls.txt").read_text().split(), ["add=", "remove=code"])
        self.assertIn("Done: Claude Code is removed.", got)
        self.assertEqual(len(self.calls()), 2)                          # the list was read again
        self.shot("Part:desk")
        self.assertEqual((self.dir / "parts_calls.txt").read_text().split()[-2:], ["add=desk", "remove="])

    def bridge(self, exit_code=None, line=""):
        """A stand-in chatsearch_bridge.py (never the real one: no browser, no real Chat Search). exit_code None = not installed."""
        cmd = "None"
        if exit_code is not None:
            fake = self.dir / "fake_chatsearch.py"
            fake.write_text("import sys\nprint(%r)\nraise SystemExit(%d)\n" % (line, exit_code), encoding="utf-8")
            cmd = "[%r, %r]" % (sys.executable, str(fake))
        (self.dir / "chatsearch_bridge.py").write_text("def _command():\n    return %s\n" % cmd, encoding="utf-8")

    def test_the_memory_button_is_there_only_when_the_bridge_is(self):
        self.assertNotIn("[Relay Memory]", self.shot()["texts"])          # a friend pack: no chatsearch_bridge.py
        self.bridge()
        self.assertIn("[Relay Memory]", self.shot()["texts"])
        self.assertIn("[Check again]", self.shot()["texts"])

    def test_the_memory_button_shows_one_plain_line(self):
        self.bridge(0, "Relay Memory is at http://127.0.0.1:8765/")
        self.assertIn("Relay Memory is at http://127.0.0.1:8765/", self.shot("Memory")["texts"])
        self.bridge(0, "")                                          # it is off and he said No to turning it on
        self.assertIn("Relay Memory was not opened", self.shot("Memory")["texts"])
        self.bridge(1)
        self.assertIn("Relay Memory did not start", self.shot("Memory")["texts"])
        self.bridge(None)
        self.assertIn("Relay Memory is not installed on this PC yet", self.shot("Memory")["texts"])

    # ---- the Free models card: a thin relay.py that logs each call, then runs Relay's REAL command (relay._cli ->
    # offload.cli) on this folder's own data. No network, no real key: the one key is a made-up value.
    FAKE_RELAY = (
        "import importlib.util, os, sys\n"
        "HERE = os.path.dirname(os.path.abspath(__file__))\n"
        "REAL = %(real)r\n"
        "def _cli(argv):\n"
        "    with open(os.path.join(HERE, 'relay_calls.txt'), 'a') as f:\n"
        "        f.write(' '.join(argv) + '\\n')\n"
        "    os.environ['RELAY_DATA_DIR'] = os.path.join(HERE, 'data')\n"
        "    os.environ['RELAY_NO_USER_ENV'] = '1'\n"
        "    if os.environ.get('FAKE_NO_FREE_KEY') != '1':\n"
        "        os.environ['GROQ_API_KEY'] = 'not-a-real-key'\n"
        "    sys.path.insert(0, REAL)\n"
        "    if os.environ.get('FAKE_PACKED') == '1':\n"
        "        import free_models\n"
        "        free_models.packed = lambda folder=None: True\n"
        "    spec = importlib.util.spec_from_file_location('relay', os.path.join(REAL, 'relay.py'))\n"
        "    real = importlib.util.module_from_spec(spec)\n"
        "    sys.modules['relay'] = real\n"
        "    spec.loader.exec_module(real)\n"
        "    return real._cli(argv)\n")

    def free(self, on=False):
        (self.dir / "relay.py").write_text(self.FAKE_RELAY % {"real": str(RELAY)}, encoding="ascii")
        if on:
            (self.dir / "data" / "offload.json").write_text('{"enabled": true}', encoding="ascii")
        if str(RELAY) not in sys.path:
            sys.path.insert(0, str(RELAY))
        import offload                                   # three tasks done today, 1,200 answer tokens, in this folder's data
        store = offload.Store(self.dir / "data" / "offload.db")
        for _ in range(3):
            store.add(status="done", answer_tokens=400)
        # a stand-in Check-Relay.ps1 that takes the free-key arguments; it notes what it was given, never the key itself
        (self.dir / "Check-Relay.ps1").write_text(
            "param($Target,$Json,[switch]$TestKey,$Only,$Provider)\n"
            "Add-Content -LiteralPath (Join-Path $Target 'calls.txt') \"json=$([bool]$Json) only=$Only provider=$Provider "
            "keylen=$($env:RELAY_FREE_KEY_IN.Length)\"\n"
            "if ($Json) { [IO.File]::WriteAllText($Json, '{\"checks\": []}') }\n"
            "if ($Only -eq 'freekey') { exit ([int]$(if ($env:FAKE_FREE_EXIT) { $env:FAKE_FREE_EXIT } else { 0 })) }\n", encoding="ascii")

    def relay_calls(self):
        p = self.dir / "relay_calls.txt"
        return p.read_text().splitlines() if p.exists() else []

    @unittest.skipUnless(_owner_build(), OWNER_ONLY)
    def test_the_free_models_card_shows_off_and_what_it_can_do(self):
        self.free()
        got = self.shot()["texts"]
        for t in ("Free models", "Off", "[Switch on]", "[Change the Groq key]", "Claude does the small jobs itself."):
            self.assertIn(t, got)
        self.assertNotIn("Free models: off (optional)", got)          # the check row is not repeated under the card
        self.assertEqual(self.relay_calls(), ["free status", "offload status"])   # the owner's copy keeps the offload switch

    @unittest.skipUnless(_owner_build(), OWNER_ONLY)
    def test_the_free_models_button_switches_it_on_and_shows_today(self):
        self.free()
        got = self.shot("FreeToggle")["texts"]
        self.assertEqual(self.relay_calls(), ["free status", "offload status", "offload on", "offload status"])
        for t in ("On", "[Switch off]", "Today: 3 tasks done free, saving Claude 1,200 tokens"):
            self.assertIn(t, got)

    @unittest.skipUnless(_owner_build(), OWNER_ONLY)
    def test_the_free_models_button_switches_it_off(self):
        self.free(on=True)
        got = self.shot("FreeToggle")["texts"]
        self.assertIn("offload off", self.relay_calls())
        self.assertIn("Off", got)
        self.assertIn("[Switch on]", got)

    # ---- a friend's copy (13 Dec 2026): the card reads and switches the copy's own choice, `relay free status|on|off`
    def test_a_friend_copy_with_no_key_shows_off_and_asks_for_a_key(self):
        self.free()
        got = self.shot("", {"FAKE_PACKED": "1", "FAKE_NO_FREE_KEY": "1"})["texts"]
        self.assertEqual(self.relay_calls(), ["free status"])
        for t in ("Off", "[Switch on]", "[Set it up]", "Off. To use it, set up a free Groq key."):
            self.assertIn(t, got)

    def test_a_friend_copy_switches_on_with_relay_free_and_off_again(self):
        self.free()
        got = self.shot("FreeToggle", {"FAKE_PACKED": "1"})["texts"]
        self.assertEqual(self.relay_calls(), ["free status", "free on", "free status"])
        self.assertIn("[Switch off]", got)
        self.assertTrue((self.dir / "data" / "free_models.json").exists())
        self.assertNotIn("not-a-real-key", (self.dir / "data" / "free_models.json").read_text())
        self.shot("FreeToggle", {"FAKE_PACKED": "1"})
        self.assertIn("free off", self.relay_calls())

    def test_when_the_state_cannot_be_read_the_card_says_so_and_the_button_is_off(self):
        got = self.shot()["texts"]                                    # no relay.py in this folder
        self.assertIn("Not available", got)
        self.assertIn("Could not read the state. Press Check again.", got)

    def test_a_free_key_is_passed_in_the_environment_and_never_in_a_file_or_on_a_command_line(self):
        self.free()
        key = "gsk_" + "pretend-window-key"
        got = self.shot("FreeKeyOpen,FreeKeySave", {"RELAY_TEST_FREE_KEY": key})["texts"]
        self.assertIn("Done. Free models are on.", got)
        calls = self.calls()
        self.assertIn("json=False only=freekey provider=groq keylen=%d" % len(key), calls)
        for p in self.dir.rglob("*"):
            if p.is_file() and p.suffix in (".txt", ".json", ".py", ".ps1"):
                self.assertNotIn(key, p.read_text(errors="replace"), str(p))

    def test_a_refused_free_key_says_nothing_was_saved_and_an_empty_box_asks_for_a_key(self):
        self.free()
        got = self.shot("FreeKeyOpen,FreeKeySave", {"RELAY_TEST_FREE_KEY": "gsk_" + "pretend-bad", "FAKE_FREE_EXIT": "3"})["texts"]
        self.assertIn("Groq does not accept this key: it is wrong, cut short or deleted. Nothing was saved. Copy a new key.", got)
        got = self.shot("FreeKeyOpen,FreeKeySave")["texts"]
        self.assertIn("Paste a key first.", got)

    def test_a_copied_groq_key_is_taken_only_while_the_steps_are_open(self):
        self.free()
        key = "gsk_" + "madeUpWatchKey00000001"                       # a fake, the shape of a real one; a fake clipboard
        env = {"FAKE_PACKED": "1", "FAKE_NO_FREE_KEY": "1"}
        tested = lambda: [c for c in self.calls() if "only=freekey" in c]
        # not open, closed again with Skip, or other text with a key inside it: nothing is taken
        for press in ("Clip:" + key, "FreeKeyOpen,FreeSkip,Clip:" + key, "FreeKeyOpen,Clip:hello " + key):
            got = self.shot(press, env)
            self.assertEqual(tested(), [], press)
            self.assertNotEqual(got["clip"], "", press)
        self.assertIn("Waiting for the key you copy (10 minutes at most). Anything else you copy is ignored and never kept.",
                      got["texts"])
        got = self.shot("FreeKeyOpen,FreeSignUp,Clip:" + key, env)
        self.assertEqual(tested(), ["json=False only=freekey provider=groq keylen=%d" % len(key)])
        self.assertEqual((got["clip"], got["opened"]), ("", ["https://console.groq.com/keys"]))       # emptied once saved
        self.assertIn("free on", self.relay_calls())
        for p in self.dir.rglob("*"):
            if p.is_file() and p.suffix in (".txt", ".json", ".py", ".ps1") and p.name != "shot.png.json":
                self.assertNotIn(key, p.read_text(errors="replace"), str(p))

    def test_an_old_gemini_key_alone_is_said_in_one_line_with_the_guide(self):
        self.free()
        (self.dir / "data" / "free_models.json").write_text('{"on": true, "providers": ["gemini"], "set": "install"}', encoding="ascii")
        got = self.shot("", {"FAKE_PACKED": "1", "FAKE_NO_FREE_KEY": "1", "GEMINI_API_KEY": "made-up-old-key"})["texts"]
        self.assertTrue(any(t.startswith("Free models need a Groq key. Relay now uses only Groq for them;") for t in got), got)
        self.assertIn("[Set it up]", got)

    # ---- contrast: shot() checks it on every picture; these reach the texts no test above shows
    def measured(self, got):
        return {(c["what"], c["state"]) for c in got["contrast"]}

    def test_the_key_box_the_parts_and_the_buttons_are_measured_in_every_state(self):
        self.friend()
        self.free()
        self.checks(CHECKS, self.PARTS)                      # after free(): it writes its own stand-in checker
        self.parts_tool()
        seen = self.measured(self.shot("FreeKeyOpen", {"FAKE_PACKED": "1"}))
        for what in ("Open the sign-up page", "Skip", "Test and save", "Remove", "Pause"):
            for state in ("shown", "hover", "disabled"):
                self.assertIn((what, state), seen)
        for state in ("shown", "selected"):
            self.assertIn(("<PasswordBox FreeKey>", state), seen)
        self.assertIn(("Relay does nothing until you press Start", "tooltip"), seen)

    def test_the_browser_rows_and_their_steps_can_be_read(self):
        (self.dir / "browsers.py").write_text(
            "import json, sys\n"
            "if 'list' in sys.argv:\n"
            "    print(json.dumps([{'id': 'brave', 'name': 'Brave', 'other': 1, 'profiles': [\n"
            "        {'folder': 'Default', 'name': 'Default', 'state': 'seen'}, {'folder': 'P1', 'name': 'Work', 'state': 'no'}]},\n"
            "        {'id': 'edge', 'name': 'Edge', 'other': 0, 'profiles': [{'folder': 'Default', 'name': 'Default', 'state': 'no'}]}]))\n"
            "else:\n"
            "    print(json.dumps({'ok': True, 'copied': True, 'steps': ['open', '1. Turn on Developer mode.']}))\n", encoding="ascii")
        got = self.shot("Browser:brave|Default")
        for what in ("Brave - Work", "Edge", "Added", "Not yet", "Add again", "<TextBox BrowserSteps>"):
            self.assertIn((what, "shown"), self.measured(got))

    def test_an_update_while_it_runs_can_be_read(self):
        self.friend(newer="4.22")
        # this stand-in prints its lines, then stays until the picture and its .json are written
        (self.dir / "updater.py").write_text(
            "import os, sys, time\n"
            "if '--status' in sys.argv:\n"
            "    print('{\"state\": \"ok\", \"version\": \"4.21\", \"newer\": \"4.22\", \"asked\": true}')\n"
            "else:\n"
            "    print('\\n'.join('Step %%d' %% i for i in range(40)))\n"
            "    end = time.time() + 30\n"
            "    while time.time() < end and not os.path.exists(%r):\n"
            "        time.sleep(0.2)\n" % str(self.dir / "shot.png.json"), encoding="ascii")
        got = self.shot("Update&")
        self.assertIn("Relay is updating", got["texts"])
        self.assertIn("Step 39", got["lines"])
        self.assertIn(("<TextBox Lines>", "shown"), self.measured(got))

    def test_the_reload_warning_after_an_update_can_be_read(self):
        self.friend(newer="4.22")
        f = self.dir / "updater.py"
        f.write_text(f.read_text(encoding="utf-8").replace("version 4.22.')", "version 4.22.\\nEXTENSION: needs_reload')"), encoding="utf-8")
        got = self.shot("Update")
        self.assertTrue(any(c["what"].startswith("ACTION NEEDED") for c in got["contrast"]))

    def test_the_starter_holds_no_folder_and_no_owner_path(self):
        t = (RELAY / "Start-RelayApp.vbs").read_text(encoding="ascii")
        self.assertIn("%WINDIR%", t)
        self.assertNotIn(":\\", t)


@unittest.skipUnless(os.name == "nt", "Windows only")
class PlanCardTests(unittest.TestCase):
    """The Picks card against a stand-in server on a spare port: never the real one."""
    setUp, checks, shot = RelayAppTests.setUp, RelayAppTests.checks, RelayAppTests.shot

    def serve(self, plan):
        state = {"plan": plan, "posts": []}

        class Handler(BaseHTTPRequestHandler):
            def reply(self, data):
                body = json.dumps(data).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.reply({"plan": state["plan"]})

            def do_POST(self):
                got = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                state["posts"].append((self.path, got, self.headers.get("Origin")))
                if self.path == "/api/plan":
                    state["plan"] = {**state["plan"], "on": got["on"], "text": "Relay is using your API key to choose models"}
                self.reply(got)

            def log_message(self, *a):
                pass

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        shutil.copy(RELAY / "config_file.py", self.dir / "config_file.py")
        (self.dir / "config.json").write_text(json.dumps({"server": {"port": httpd.server_address[1]}}), encoding="utf-8")
        return state

    def test_the_card_says_how_picks_are_made(self):
        self.serve({"on": True, "state": "ready", "until": None, "has_key": True, "text": "Relay is using your Claude plan to choose models",
                    "button": "Sign in with another account", "email": "a@example.com"})
        got = self.shot()["texts"]
        for t in ("Relay is using your Claude plan to choose models", "a@example.com", "[Sign in with another account]", "[Use API key]"):
            self.assertIn(t, got)

    def test_the_sign_in_button_asks_the_server(self):
        state = self.serve({"on": True, "state": "signed_out", "until": None, "has_key": False,
                            "text": "Sign in to Claude Code first", "button": "Sign in to Claude"})
        got = self.shot("PlanSign")["texts"]
        self.assertEqual([p[0] for p in state["posts"]], ["/api/signin"])
        self.assertIn("[Sign in to Claude]", got)

    def test_off_without_a_key_still_shows_use_my_plan(self):
        self.serve({"on": False, "state": "off", "until": None, "has_key": False, "text": "Relay is choosing models by itself, in a simpler way"})
        self.assertIn("[Use my plan]", self.shot()["texts"])

    def test_one_button_switches_between_plan_and_key(self):
        state = self.serve({"on": True, "state": "ready", "until": None, "has_key": True, "text": "Relay is using your Claude plan to choose models"})
        got = self.shot("PlanSwitch")["texts"]
        self.assertEqual(state["posts"], [("/api/plan", {"on": False}, None)])
        self.assertIn("Relay is using your API key to choose models", got)
        self.assertIn("[Use my plan]", got)


    def test_without_a_key_on_the_plan_there_is_no_switch_and_no_paid_test(self):
        self.serve({"on": True, "state": "ready", "until": None, "has_key": False, "text": "Relay is using your Claude plan to choose models"})
        cfg = json.loads((self.dir / "config.json").read_text(encoding="utf-8"))
        (self.dir / "config.local.json").write_text(json.dumps({**cfg, "smart_router": {"plan": True}}), encoding="utf-8")
        self.checks([("server", "OK", "answers")])
        got = self.shot("Again")["texts"]
        for t in ("Relay is using your Claude plan to choose models", "Relay is working", "Everything is installed."):
            self.assertIn(t, got)
        for t in ("Anthropic key", "[Use API key]", "[Fix]"):
            self.assertNotIn(t, got)
        self.assertNotIn("key=True", (self.dir / "calls.txt").read_text())


class FreeSkipTests(unittest.TestCase):
    def test_skip_is_off_exactly_while_a_free_key_is_being_tested(self):
        t = (RELAY / "app" / "RelayApp.ps1").read_text(encoding="ascii")
        for state in ("$false", "$true"):
            self.assertEqual(t.count("$ui.FreeSkip.IsEnabled = " + state), t.count("$ui.FreeKeySave.IsEnabled = " + state), state)


class NoVbscriptTests(unittest.TestCase):
    """Any machine: the window starts the server and the desk helper without a .vbs (10 Dec 2026, Windows with no VBScript)."""

    def test_the_window_starts_its_parts_without_wscript_or_a_vbs(self):
        t = (RELAY / "app" / "RelayApp.ps1").read_text(encoding="ascii")
        body = t[t.index("function Start-Parts"):t.index("function Open-Console")]
        self.assertIn("Get-Pythonw", body)
        self.assertIn("server.py", body)
        self.assertIn("--no-browser", body)
        self.assertIn("deskhelper\\DeskHelper.ps1", body)
        self.assertIn("-WindowStyle Hidden", body)
        self.assertNotIn("wscript", body.lower())
        self.assertNotIn(".vbs", body.lower())


if __name__ == "__main__":
    unittest.main()
