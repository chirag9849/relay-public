"""Free-model keys on a Mac (free_keys.py, `relay key --provider`) and the Gemini model choice for a friend's new key
(offload_catalog.pick / offload.refresh_catalog walking past a closed model). 13 Dec 2026.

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
import offload  # noqa: E402
import offload_catalog as oc  # noqa: E402
from tests import test_offload_catalog as T  # noqa: E402

GROQ = "gsk_" + "g" * 24
GEM = "AIza" + "x" * 30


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
        for pid, host in (("groq", "api.groq.com/openai/v1/models"),
                          ("gemini", "generativelanguage.googleapis.com/v1beta/openai/models"),
                          ("openrouter", "openrouter.ai/api/v1/auth/key")):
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
        for bad in ("", "short", 'a" b' + "x" * 10, "has space " + "x" * 10, "line\nbreak" + "x" * 10, "q'uote" + "x" * 10):
            self.assertFalse(free_keys.looks_like_key(bad), repr(bad))
        self.assertTrue(free_keys.looks_like_key(GROQ))
        self.assertTrue(free_keys.looks_like_key(GEM))


class Store(unittest.TestCase):
    def test_the_key_goes_through_standard_input_never_the_command_line(self):
        sec = FakeSecurity()
        self.assertTrue(free_keys.store("groq", GROQ, run=sec))
        self.assertEqual(sec.items[("Relay", "GROQ_API_KEY")], GROQ)
        for args, _stdin in sec.calls:
            self.assertNotIn(GROQ, " ".join(args))
        self.assertIn(GROQ, sec.calls[0][1])

    def test_each_provider_has_its_own_account_name(self):
        sec = FakeSecurity()
        free_keys.store("gemini", GEM, run=sec)
        free_keys.store("openrouter", "sk-or-" + "o" * 20, run=sec)
        self.assertEqual({a for (_s, a) in sec.items}, {"GEMINI_API_KEY", "OPENROUTER_API_KEY"})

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
            res, stored, said = self.go("gemini", [GEM], [kind], answers=["s"])
            self.assertEqual((res, stored), ("bad", []), kind)
            self.assertIn("NOT saved", said)
            self.assertNotIn(GEM, said)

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


class Install(unittest.TestCase):
    def run_it(self, free="", owner=False, can_ask=True, yes=True, keys=1, apply=None):
        lines, applied = [], []
        free_keys.run_install("/r", free, owner, can_ask, ask_yes=lambda p, d: yes, say=lines.append,
                              keys=lambda can, say=None: keys,
                              apply=apply or (lambda d, o: applied.append((d, o)) or ["free models: switched on"]))
        return "\n".join(lines), applied

    def test_the_words_are_the_windows_words_and_the_google_line_is_there(self):
        said, _ = self.run_it()
        self.assertIn("Free models (optional)", said)
        self.assertIn("can be answered free by Groq or Gemini", said)
        self.assertIn("Private or sensitive text never leaves this computer", said)
        self.assertIn("console.groq.com, no card", said)
        self.assertIn("Or skip this step.", said)
        # the Gemini key prompt carries the Google line once, as on Windows; the install asks for Groq and Gemini only
        lines, asked = [], []
        free_keys.enter_keys(True, say=lines.append, ask=lambda p: asked.append(p) or "", answer=lambda _p: "s",
                             saved=lambda p: False)
        self.assertEqual(lines.count(free_keys.GOOGLE_NOTE), 1)
        self.assertIn("Google's free Gemini tier may use the text sent to it", free_keys.GOOGLE_NOTE)
        self.assertIn("Groq does not train on it", free_keys.GOOGLE_NOTE)
        self.assertEqual(len(asked), 2)
        self.assertFalse(any("OpenRouter" in a for a in asked))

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

    def test_a_saved_key_offers_the_switch_only_when_off(self):
        for on, answer, expect_calls in ((False, "y", 1), (False, "", 0), (True, "y", 0)):
            lines, calls = [], []
            rc = free_keys.run_add("gemini", ask=lambda _p: GEM, answer=lambda _p: answer, say=lines.append,
                                   platform="darwin", tester=lambda p, k: "ok", saver=lambda p, k: True,
                                   saved=lambda p: False, is_on=lambda: on,
                                   switch_on=lambda: calls.append(1) or ["free models: switched on"])
            self.assertEqual((rc, len(calls)), (0, expect_calls), (on, answer))
            self.assertIn(free_keys.GOOGLE_NOTE, lines)
            self.assertNotIn(GEM, "\n".join(lines))

    def test_a_refused_key_changes_nothing(self):
        lines = []
        rc = free_keys.run_add("groq", ask=lambda _p: GROQ, answer=lambda _p: "s", say=lines.append,
                               platform="darwin", tester=lambda p, k: "refused", saver=lambda p, k: 1 / 0,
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

    def test_install_sh_parses_and_has_the_step_after_the_key(self):
        text = (self.MAC / "install.sh").read_text(encoding="utf-8")
        if os.name != "nt":   # Windows runs the WSL bash from System32 here, not Git's; the Linux and Mac runs check the scripts
            self.assertEqual(subprocess.run(["bash", "-n", str(self.MAC / "install.sh")]).returncode, 0)
        self.assertIn("--free", text)
        self.assertLess(text.index("# ---- 5. Key"), text.index("# ---- 5b. Free AI models"))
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
        self.assertIn("Google may use the text sent to it", app)
        self.assertIn('"Free models on/off"', app)
        self.assertIn("free \" & act", app)
        sh = (self.MAC / "install.sh").read_text(encoding="utf-8")
        self.assertIn("for fp in groq gemini openrouter", sh)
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


# ---------------------------------------------------------------- the Gemini model for a new key

GEMINI_LIST = {"models": [
    {"name": "models/gemini-3.9-flash", "inputTokenLimit": 1048576},        # listed, but closed to new users
    {"name": "models/gemini-3.8-flash", "inputTokenLimit": 1048576},
    {"name": "models/gemini-3.5-flash", "inputTokenLimit": 1048576},
    {"name": "models/gemini-3.5-flash-lite", "inputTokenLimit": 1048576},
    {"name": "models/gemini-2.5-flash", "inputTokenLimit": 1048576},
]}


class GeminiNewKey(T._Env):
    def setUp(self):
        super().setUp()
        self.keys = {"GEMINI_API_KEY": "fake-gem-KEY-0000"}

    def cfg2(self):
        cfg = self.cfg("gemini", "gemini-lite")
        return cfg

    def test_a_listed_but_closed_model_is_skipped_and_the_next_one_is_used(self):
        T.STATE["models"] = {"gemini": (200, GEMINI_LIST), "gemini-lite": (200, GEMINI_LIST)}
        T.STATE["chat"]["gemini-3.9-flash"] = (404, "")        # "no longer available to new users"
        lines = self.refresh(self.cfg2())
        self.assertIn("gemini: 5 listed, using gemini-3.8-flash", lines)
        smoked = [h[2] for h in T.STATE["hits"] if h[0] == "POST"]
        self.assertEqual(smoked[:2], ["gemini-3.9-flash", "gemini-3.8-flash"])
        o = offload.Offloader(self.cfg2(), usage=self.usage, key_lookup=self.keys.get,
                              store=offload.Store(self.dir / "offload.db"))
        ids = [m["id"] for _p, m, _k in o.candidates()]
        self.assertNotIn("gemini-3.9-flash", ids)
        self.assertEqual(ids[0], "gemini-3.8-flash")

    def test_the_walk_is_bounded(self):
        T.STATE["models"] = {"gemini": (200, {"models": [{"name": f"models/gemini-3.{n}-flash", "inputTokenLimit": 1048576}
                                                          for n in range(1, 20)]})}
        for n in range(1, 20):
            T.STATE["chat"][f"gemini-3.{n}-flash"] = (404, "")
        self.refresh(self.cfg("gemini"))
        smoked = [h for h in T.STATE["hits"] if h[0] == "POST"]
        self.assertEqual(len(smoked), oc.max_models(T.shipped("gemini")["catalog"]) + oc.SMOKE_EXTRA)
        o = offload.Offloader(self.cfg("gemini"), usage=self.usage, key_lookup=self.keys.get,
                              store=offload.Store(self.dir / "offload.db"))
        self.assertEqual([m["id"] for _p, m, _k in o.candidates()], ["gemini-3.8-flash"])   # only the pinned one is left

    def test_a_404_at_call_time_falls_to_the_next_model_and_blocks_only_that_one(self):
        # no catalog yet (a friend's first task): the pinned model is closed to this key, the Flash-Lite one answers
        T.STATE["chat"]["gemini-3.8-flash"] = (404, "")
        T.STATE["chat"]["gemini-3.5-flash-lite"] = (200, '[{"fruit": "apple", "qty": 3}]')
        o = offload.Offloader(self.cfg("gemini", "gemini-lite", catalog=False), usage=self.usage, key_lookup=self.keys.get,
                              store=offload.Store(self.dir / "offload.db"))
        res = o.run({"task": T.TASK})
        self.assertTrue(res["offloaded"], res)
        self.assertEqual(res["model"], "gemini-3.5-flash-lite")
        self.assertIsNotNone(self.usage.blocked_reason("gemini", "gemini-3.8-flash"))
        self.assertIsNone(self.usage.blocked_reason("gemini", "*"))         # the key is fine, only the model is closed

    def test_every_gemini_model_closed_leaves_the_task_to_claude(self):
        T.STATE["chat"]["gemini-3.8-flash"] = (404, "")
        T.STATE["chat"]["gemini-3.5-flash-lite"] = (404, "")
        o = offload.Offloader(self.cfg("gemini", "gemini-lite", catalog=False), usage=self.usage, key_lookup=self.keys.get,
                              store=offload.Store(self.dir / "offload.db"))
        res = o.run({"task": T.TASK})
        self.assertFalse(res["offloaded"])


if __name__ == "__main__":
    unittest.main()
