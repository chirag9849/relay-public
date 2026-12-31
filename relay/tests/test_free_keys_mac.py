"""The free models key on a Mac (free_keys.py, `relay key --provider groq`), 13 Dec 2026; Groq only with a guided
sign-up since 28 Dec 2026 (rule 250).

No network except 127.0.0.1 fakes, no Keychain (the `security` runner is a fake), fake keys built at run time.
Run from relay/: python -m unittest tests.test_free_keys_mac -v"""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import free_keys  # noqa: E402

GROQ = "gsk_" + "g" * 24
GEM = "AIza" + "x" * 30              # an older Gemini key: no longer a key Relay takes


class FakeSecurity:
    """The `security` command: a dict of (service, account) -> value. Records every call's args and stdin."""

    def __init__(self, fail_store=False):
        self.items, self.calls, self.fail_store = {}, [], fail_store

    def __call__(self, args, input=None, **kw):
        self.calls.append((list(args), input))
        if args[:2] == ["security", "-i"]:
            m = re.match(r'add-generic-password -U -s (\S+) -a (\S+) -w "([^"]*)"', input or "")
            if m and not self.fail_store:
                self.items[(m.group(1), m.group(2))] = m.group(3)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        verb = args[1]
        s, a = args[args.index("-s") + 1], args[args.index("-a") + 1]
        if verb == "find-generic-password":
            if (s, a) in self.items:
                return SimpleNamespace(returncode=0, stdout=(self.items[(s, a)] + "\n") if "-w" in args else "attrs\n", stderr="")
            return SimpleNamespace(returncode=44, stdout="", stderr="")
        if verb == "delete-generic-password":
            return SimpleNamespace(returncode=0 if self.items.pop((s, a), None) is not None else 44, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="")


class FakeReply:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener_for(code):
    def opener(req, timeout=0):
        opener.seen.append((req.full_url, dict(req.header_items())))
        if code == "net":
            raise OSError("no network")
        if code >= 400:
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO())
        return FakeReply(code)
    opener.seen = []
    return opener


class TestKey(unittest.TestCase):
    def test_each_provider_is_tested_on_its_own_address_with_a_bearer_header(self):
        for pid, host in (("groq", "api.groq.com/openai/v1/models"),):
            op = opener_for(200)
            self.assertEqual(free_keys.test_key(pid, GROQ, opener=op), "ok")
            self.assertIn(host, op.seen[0][0])
            self.assertEqual(op.seen[0][1]["Authorization"], "Bearer " + GROQ)

    def test_answers_are_sorted_like_windows(self):
        for code, kind in ((401, "refused"), (403, "refused"), (400, "refused"), (429, "busy"), (503, "busy"),
                           (404, "unknown"), ("net", "offline")):
            self.assertEqual(free_keys.test_key("groq", GROQ, opener=opener_for(code)), kind, code)
        self.assertEqual(free_keys.test_key("nope", GROQ, opener=opener_for(200)), "unknown")

    def test_key_shape_keeps_quotes_spaces_and_newlines_out_of_the_security_command(self):
        for bad in ("", "short", GEM, "gsk_short", "my key " + GROQ, GROQ + "\n", GROQ + '"', "gsk_" + "g" * 400, 'a" b' + "x" * 10, "has space " + "x" * 10, "line\nbreak" + "x" * 10, "q'uote" + "x" * 10):
            self.assertFalse(free_keys.looks_like_key(bad), repr(bad))
        self.assertTrue(free_keys.looks_like_key(GROQ))


class Store(unittest.TestCase):
    def test_the_key_goes_through_standard_input_never_the_command_line(self):
        sec = FakeSecurity()
        self.assertTrue(free_keys.store("groq", GROQ, run=sec))
        self.assertEqual(sec.items[("Relay", "GROQ_API_KEY")], GROQ)
        for args, _stdin in sec.calls:
            self.assertNotIn(GROQ, " ".join(args))
        self.assertIn(GROQ, sec.calls[0][1])

    def test_a_keychain_that_does_not_hold_it_is_a_failure(self):
        self.assertFalse(free_keys.store("groq", GROQ, run=FakeSecurity(fail_store=True)))
        self.assertFalse(free_keys.store("groq", "bad key", run=FakeSecurity()))
        self.assertFalse(free_keys.store("nope", GROQ, run=FakeSecurity()))

    def test_have_key_asks_for_attributes_only(self):
        sec = FakeSecurity()
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertFalse(free_keys.have_key("groq", run=sec))
            free_keys.store("groq", GROQ, run=sec)
            self.assertTrue(free_keys.have_key("groq", run=sec))
        self.assertNotIn("-w", sec.calls[0][0])


class Entry(unittest.TestCase):
    def go(self, pid, pasted, kinds, answers=(), saved=False, seed=""):
        pasted, kinds, answers, lines, stored = list(pasted), list(kinds), list(answers), [], []

        def saver(p, k):
            stored.append((p, k))
            return True
        res = free_keys.enter_key(pid, seed, ask=lambda _p: pasted.pop(0), answer=lambda _p: answers.pop(0),
                                  say=lines.append, tester=lambda p, k: kinds.pop(0), saver=saver,
                                  saved=lambda p: saved)
        return res, stored, "\n".join(lines)

    def test_a_working_key_is_saved_and_never_printed(self):
        res, stored, said = self.go("groq", [GROQ], ["ok"])
        self.assertEqual((res, stored), ("ok", [("groq", GROQ)]))
        self.assertNotIn(GROQ, said)
        self.assertIn("GROQ_API_KEY", said)

    def test_enter_skips_or_keeps(self):
        self.assertEqual(self.go("groq", [""], [])[0], "skipped")
        self.assertEqual(self.go("groq", [""], [], saved=True)[0], "kept")

    def test_a_refused_key_saves_nothing_and_can_be_pasted_again_or_skipped(self):
        res, stored, said = self.go("groq", [GROQ, GROQ + "2"], ["refused", "ok"], answers=[""])
        self.assertEqual((res, stored), ("ok", [("groq", GROQ + "2")]))
        res, stored, _ = self.go("groq", [GROQ], ["refused"], answers=["s"])
        self.assertEqual((res, stored), ("bad", []))

    def test_busy_offline_and_unknown_save_nothing(self):
        for kind in ("busy", "offline", "unknown"):
            res, stored, said = self.go("groq", [GROQ], [kind], answers=["s"])
            self.assertEqual((res, stored), ("bad", []), kind)
            self.assertIn("NOT saved", said)
            self.assertNotIn(GROQ, said)

    def test_a_key_that_could_not_be_tested_can_be_tried_again(self):
        """13 Dec 2026: a failed test offers retry or skip (the same key is tested again on Return)."""
        res, stored, said = self.go("groq", [GROQ], ["offline", "ok"], answers=[""])
        self.assertEqual((res, stored), ("ok", [("groq", GROQ)]))
        self.assertNotIn(GROQ, said)

    def test_a_wrong_shape_is_not_even_tested(self):
        res, stored, said = self.go("groq", ["has a space in it", ""], [])
        self.assertEqual((res, stored), ("skipped", []))
        self.assertIn("does not look like", said)

    def test_unattended_takes_keys_from_the_environment_only(self):
        lines, stored = [], []
        n = free_keys.enter_keys(False, env={"GROQ_API_KEY": GROQ}, say=lines.append,
                                 tester=lambda p, k: "ok", saver=lambda p, k: stored.append((p, k)) or True,
                                 saved=lambda p: False)
        self.assertEqual((n, stored), (1, [("groq", GROQ)]))


class FakeMac:
    """open, pbpaste and pbcopy: the clipboard shows one text after the other, then stays on the last one."""

    def __init__(self, *clips):
        self.clips, self.opened, self.cleared, self.reads = list(clips), [], 0, 0

    def __call__(self, args, input=None, **kw):
        if args[0] == "open":
            self.opened.append(args[1])
        elif args[0] == "pbcopy":
            self.cleared, self.clips = self.cleared + 1, [input]
        elif args[0] == "pbpaste":
            self.reads += 1
            return SimpleNamespace(returncode=0, stdout=self.clips.pop(0) if len(self.clips) > 1 else self.clips[0], stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


class Guided(unittest.TestCase):
    SECRET = "my diary: nobody may read this"

    def go(self, mac, kinds=("ok",), stop=lambda: False, saver=None):
        lines, tested, stored, kinds, t = [], [], [], list(kinds), {"now": 0.0}
        res = free_keys.guided("groq", say=lines.append, run=mac, stop=stop, clock=lambda: t["now"],
                               sleep=lambda s: t.update(now=t["now"] + s),
                               tester=lambda p, k: tested.append(k) or kinds.pop(0),
                               saver=saver or (lambda p, k: stored.append((p, k)) or True))
        return res, "\n".join(lines), tested, stored

    def test_a_copied_key_is_tested_saved_and_wiped_from_the_clipboard(self):
        mac = FakeMac(self.SECRET, "gsk_no", GROQ, GROQ)
        res, said, tested, stored = self.go(mac)
        self.assertEqual((res, tested, stored), ("ok", [GROQ], [("groq", GROQ)]))      # the diary was never tested
        self.assertEqual((mac.opened, mac.cleared), (["https://console.groq.com/keys"], 1))
        self.assertNotIn(GROQ, said)
        self.assertNotIn(self.SECRET, said)

    def test_the_clipboard_is_left_alone_when_it_holds_something_else_by_then(self):
        mac = FakeMac(GROQ, self.SECRET)
        self.assertEqual(self.go(mac)[0], "ok")
        self.assertEqual(mac.cleared, 0)

    def test_a_refused_key_is_not_tested_twice_and_a_new_one_is(self):
        res, said, tested, stored = self.go(FakeMac(GROQ, GROQ, GROQ + "2"), kinds=("refused", "ok"))
        self.assertEqual((res, tested, stored), ("ok", [GROQ, GROQ + "2"], [("groq", GROQ + "2")]))
        self.assertIn(free_keys.GUIDE["refused"], said)

    def test_offline_tries_again_and_says_it_once(self):
        res, said, tested, _ = self.go(FakeMac(GROQ), kinds=("offline", "offline", "ok"))
        self.assertEqual((res, len(tested), said.count(free_keys.GUIDE["offline"])), ("ok", 3, 1))

    def test_ten_minutes_and_return_end_it(self):
        mac = FakeMac(self.SECRET)
        self.assertEqual(self.go(mac)[0], "timeout")
        self.assertLessEqual(mac.reads, 601)
        self.assertEqual(self.go(FakeMac(self.SECRET), stop=lambda: True)[0], "stopped")

    def test_a_key_that_cannot_be_saved(self):
        self.assertEqual(self.go(FakeMac(GROQ), saver=lambda p, k: False)[0], "bad")

    def test_return_leads_to_pasting_by_hand(self):
        lines = []
        res = free_keys.sign_up("groq", say=lines.append, guide=lambda pid, say: "stopped", ask=lambda _p: GROQ,
                                tester=lambda p, k: "ok", saver=lambda p, k: True, saved=lambda p: False)
        self.assertEqual(res, "ok")
        self.assertEqual(free_keys.sign_up("groq", say=lines.append, guide=lambda pid, say: "timeout"), "skipped")


class Install(unittest.TestCase):
    def run_it(self, free="", owner=False, can_ask=True, yes=True, keys=1, apply=None):
        lines, applied = [], []
        free_keys.run_install("/r", free, owner, can_ask, ask_yes=lambda p, d: yes, say=lines.append,
                              keys=lambda can, say=None: keys,
                              apply=apply or (lambda d, o: applied.append((d, o)) or ["free models: switched on"]))
        return "\n".join(lines), applied

    def test_the_words(self):
        said, _ = self.run_it()
        self.assertIn("Free models (optional)", said)
        self.assertIn("can be answered free by Groq instead of Claude", said)
        self.assertIn("Private or sensitive text never leaves this computer", said)
        self.assertIn("console.groq.com (no card)", said)
        self.assertIn("Or skip this step.", said)
        self.assertIn(free_keys.GUIDE["done"], said)

    def test_yes_with_a_working_key_switches_it_on(self):
        said, applied = self.run_it(yes=True)
        self.assertEqual(applied, [("/r", False)])

    def test_the_owner_flag_reaches_the_switch(self):
        _, applied = self.run_it(owner=True)
        self.assertEqual(applied, [("/r", True)])

    def test_no_changes_nothing(self):
        said, applied = self.run_it(yes=False)
        self.assertEqual(applied, [])
        self.assertIn("left off", said)

    def test_free_no_neither_asks_nor_shows_the_words(self):
        said, applied = self.run_it(free="no", yes=True)
        self.assertEqual(applied, [])
        self.assertNotIn("What it does", said)

    def test_free_yes_does_not_ask(self):
        said, applied = self.run_it(free="yes", yes=False)
        self.assertEqual(len(applied), 1)

    def test_yes_without_a_working_key_stays_off(self):
        said, applied = self.run_it(keys=0)
        self.assertEqual(applied, [])
        self.assertIn("stay off", said)

    def test_no_one_to_ask_stays_off(self):
        said, applied = self.run_it(can_ask=False)
        self.assertEqual(applied, [])
        self.assertIn("cannot ask", said)

    def test_a_failed_switch_never_stops_the_install(self):
        def boom(d, o):
            raise RuntimeError("x")
        said, applied = self.run_it(apply=boom)
        self.assertIn("could not be switched on", said)

    def test_free_models_apply_sets_the_pack_values_only_on_yes(self):
        """The real apply on a pack-like config: reach wide, privacy untouched for a friend, strict kept."""
        sys.path.insert(0, str(ROOT.parent / "relay-pack" / "src"))
        try:
            import relay_setup
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as d:
            Path(d, "config.json").write_text(json.dumps({"offload": {"enabled": False, "reach": "narrow",
                                                                      "privacy": "strict"}}), encoding="utf-8")
            calls = []
            relay_setup.free_models_apply(d, False, cli=lambda dd, argv: calls.append(argv) or 0)
            cfg = json.loads(Path(d, "config.json").read_text(encoding="utf-8"))["offload"]
            self.assertEqual((cfg["reach"], cfg["privacy"]), ("wide", "strict"))
            self.assertEqual(calls, [["offload", "on"]])


class Add(unittest.TestCase):
    def test_windows_points_to_the_card(self):
        lines = []
        self.assertEqual(free_keys.run_add("groq", say=lines.append, platform="win32"), 1)
        self.assertIn("Free models card", " ".join(lines))

    def add(self, pid="groq", platform="darwin", on=False, answer="", **kw):
        lines, calls = [], []
        rc = free_keys.run_add(pid, answer=lambda _p: answer, say=lines.append, platform=platform, is_on=lambda: on,
                               switch_on=lambda: calls.append(1) or ["free models: switched on"], **kw)
        return rc, len(calls), "\n".join(lines)

    def test_a_new_key_switches_free_models_on_and_says_done(self):
        for on, calls in ((False, 1), (True, 0)):
            rc, n, said = self.add(on=on, guide=lambda pid, say: "ok")
            self.assertEqual((rc, n), (0, calls))
            self.assertIn(free_keys.GUIDE["done"], said)

    def test_a_kept_key_offers_the_switch_only_when_off(self):
        for on, answer, calls in ((False, "y", 1), (False, "", 0), (True, "y", 0)):
            rc, n, said = self.add(on=on, answer=answer, guide=lambda pid, say: "stopped", ask=lambda _p: "",
                                   saved=lambda p: True)
            self.assertEqual((rc, n), (0, calls), (on, answer))

    def test_an_older_provider_changes_nothing_and_says_why(self):
        for pid in ("gemini", "openrouter"):
            for platform in ("darwin", "win32"):
                rc, n, said = self.add(pid, platform, guide=lambda *a, **k: 1 / 0)
                self.assertEqual((rc, n), (1, 0))
                self.assertIn("only Groq", said)

    def test_a_refused_key_changes_nothing(self):
        lines = []
        rc = free_keys.run_add("groq", ask=lambda _p: GROQ, answer=lambda _p: "s", say=lines.append,
                               platform="darwin", guide=lambda pid, say: "stopped",
                               tester=lambda p, k: "refused", saver=lambda p, k: 1 / 0,
                               saved=lambda p: False)
        self.assertEqual(rc, 1)

    def test_relay_key_provider_is_wired(self):
        import relay
        with mock.patch.object(free_keys, "run_add", return_value=0) as ra:
            self.assertEqual(relay._cli(["key", "--provider", "groq"]), 0)
        ra.assert_called_once_with("groq")
        with mock.patch("key_change.run_change", return_value=0) as rc:
            relay._cli(["key"])
        rc.assert_called_once()
        with self.assertRaises(SystemExit):
            relay._cli(["key", "--provider", "anthropic"])


class Scripts(unittest.TestCase):
    """The shell and AppleScript are checked by reading them (Linux has no Mac); a real Mac run is not done."""
    MAC = ROOT.parent / "relay-pack" / "mac"

    def test_install_sh_parses_and_has_the_step_after_the_plan(self):
        text = (self.MAC / "install.sh").read_text(encoding="utf-8")
        if os.name != "nt":   # Windows runs the WSL bash from System32 here, not Git's; the Linux and Mac runs check the scripts
            self.assertEqual(subprocess.run(["bash", "-n", str(self.MAC / "install.sh")]).returncode, 0)
        self.assertIn("--free", text)
        self.assertLess(text.index("# ---- 5. The plan switch"), text.index("# ---- 5b. Free AI models"))
        self.assertLess(text.index("# ---- 5b. Free AI models"), text.index("# ---- 6. Claude Code settings"))
        self.assertIn('if [ "$FRESH" = 1 ] || [ -n "$FREE" ]', text)         # a first install, or --free on an update
        self.assertNotIn("-w \"$KEY\" |", text)

    def test_the_key_never_appears_on_a_command_line_in_the_new_step(self):
        text = (self.MAC / "install.sh").read_text(encoding="utf-8")
        step = text[text.index("# ---- 5b."):text.index("# ---- 6.")]
        self.assertNotIn("add-generic-password", step)                         # free_keys.py does it, on standard input
        self.assertNotRegex(step, r"GROQ_API_KEY|GEMINI_API_KEY|OPENROUTER_API_KEY")

    def test_the_app_has_the_menu_item_and_the_files_it_opens(self):
        app = (self.MAC / "RelayApp.applescript").read_text(encoding="utf-8")
        self.assertIn('"Free model key"', app)
        self.assertIn('"Free models on/off"', app)
        self.assertIn("free \" & act", app)
        sh = (self.MAC / "install.sh").read_text(encoding="utf-8")
        self.assertRegex(sh, r"for fp in groq\b")
        self.assertIn("Free Key", sh)
        self.assertIn('"$TARGET/bin/relay" key --provider $fp', sh)

    def test_uninstall_removes_the_three_free_items_with_the_main_one(self):
        text = (self.MAC / "uninstall.sh").read_text(encoding="utf-8")
        self.assertIn("GROQ_API_KEY GEMINI_API_KEY OPENROUTER_API_KEY", text)

    @unittest.skipUnless((ROOT.parent / "relay-pack" / "build_pack.py").is_file(), "relay-pack is not in this copy")
    def test_the_pack_carries_the_file(self):
        self.assertIn('"free_keys.py"', (ROOT.parent / "relay-pack" / "build_pack.py").read_text(encoding="utf-8"))

    def test_the_packs_default_config_is_still_off_strict_narrow(self):
        import offload_plan
        off = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))["offload"]
        # His own config says "loose" (the pack build forces strict); the public copy's config already says "strict".
        level = "loose" if offload_plan.OWNER_BUILD else "strict"
        self.assertEqual((off["enabled"], off["privacy"], off["reach"]), (False, level, "narrow"))


if __name__ == "__main__":
    unittest.main()
