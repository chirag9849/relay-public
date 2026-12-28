"""The friend opt-in for free models (13 Dec 2026, owner: "It should also be an option for my friends to install by
putting in their Groq and Gemini key"). free_models.py, its wiring in free_answer / free_brain / offload, `relay free`,
the installer's apply step, and what a pack carries. No network, no real key: keys are fake lookups or made-up text."""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import free_answer  # noqa: E402
import free_brain  # noqa: E402
import free_models  # noqa: E402
import offload  # noqa: E402

PACK = ROOT.parent / "relay-pack"
FAKE_KEY = "gsk_" + "MadeUpForTests" * 3          # never a real key; joined so no scan sees a key shape in this file


def fake_lookup(*present):
    """A key lookup that has a made-up key for the named variables only."""
    return lambda var: FAKE_KEY if var in present else None


def _import_pack(name):
    if not (PACK / "build_pack.py").exists():
        raise unittest.SkipTest("relay-pack is private (not in the public copy)")
    sys.path.insert(0, str(PACK / "src")) if name == "relay_setup" else sys.path.insert(0, str(PACK))
    try:
        return __import__(name)
    finally:
        sys.path.pop(0)


class Base(unittest.TestCase):
    def setUp(self):
        free_models._cache.clear()
        for name in (free_models.NAME, offload.STATE_NAME):
            try:
                (free_models.data_dir() / name).unlink()
            except FileNotFoundError:
                pass
        self.addCleanup(free_models._cache.clear)

    def packed(self, on=True):
        p = mock.patch.object(free_models, "packed", return_value=on)
        p.start()
        self.addCleanup(p.stop)

    def keys(self, *present):
        p = mock.patch.object(free_models, "_default_lookup", return_value=fake_lookup(*present))
        p.start()
        self.addCleanup(p.stop)


class OwnerCopyTests(Base):
    """The owner's own folder behaves exactly as before: config.json and data/offload.json decide."""

    def test_this_folder_is_the_owners_copy(self):
        import offload_plan
        if not offload_plan.OWNER_BUILD:
            self.skipTest("the public copy is never the owner's copy")
        self.assertFalse(free_models.packed())

    def test_config_decides_whatever_the_file_says(self):
        self.packed(False)
        self.keys()                                   # no key at all
        free_models.write(False)
        self.assertTrue(free_models.allowed(True))
        free_models.write(True)
        self.assertFalse(free_models.allowed(False))
        self.assertIsNone(free_models.offload_on())

    def test_free_answer_and_brain_follow_the_config(self):
        self.packed(False)
        self.keys()
        free_models.write(False)
        self.assertTrue(free_answer.enabled({"free_answer": {"enabled": True}}))
        self.assertFalse(free_answer.enabled({"free_answer": {"enabled": False}}))
        self.assertTrue(free_brain.enabled({"free_brain": {"enabled": True}}))
        self.assertFalse(free_brain.enabled({"free_brain": {"enabled": False}}))

    def test_offload_unchanged(self):
        self.packed(False)
        free_models.write(False)
        offload.set_switch(True)
        self.assertTrue(offload.enabled({"offload": {"enabled": False}}))
        offload.set_switch(False)
        self.assertFalse(offload.enabled({"offload": {"enabled": True}}))


class PackedCopyTests(Base):
    """A friend copy, the public edition, any pack: on only by the copy's own yes AND a free key."""

    def test_no_file_means_off(self):
        self.packed()
        self.keys("GROQ_API_KEY")
        self.assertIsNone(free_models.read())
        self.assertFalse(free_models.opted_in())
        self.assertFalse(free_models.allowed(True))     # the config's on never counts in a pack

    def test_file_on_without_a_key_is_off(self):
        self.packed()
        self.keys()
        free_models.write(True, ["groq"])
        self.assertFalse(free_models.allowed(False))
        self.assertFalse(free_answer.enabled({"free_answer": {"enabled": False}}))
        self.assertFalse(free_brain.enabled({"free_brain": {"enabled": False}}))

    def test_file_on_with_a_key_is_on(self):
        self.packed()
        self.keys("GROQ_API_KEY")
        free_models.write(True)
        self.assertTrue(free_models.allowed(False))
        self.assertTrue(free_answer.enabled({"free_answer": {"enabled": False}}))
        self.assertTrue(free_brain.enabled({"free_brain": {"enabled": False}}))

    def test_an_older_key_only_needs_a_groq_key_and_nothing_is_deleted(self):
        """28 Dec 2026, rule 250: a friend who linked only Gemini or OpenRouter is told, not left with silence."""
        self.packed()
        self.assertEqual(free_models.state(fake_lookup("GEMINI_API_KEY"))["state"], "off")
        free_models.data_dir().mkdir(parents=True, exist_ok=True)
        old = '{"on": true, "providers": ["gemini"], "ts": 1}'          # written before the change
        free_models.path().write_text(old, encoding="utf-8")
        for var in ("GEMINI_API_KEY", "OPENROUTER_API_KEY"):
            free_models._cache.clear()
            self.assertFalse(free_models.opted_in(fake_lookup(var)))
            got = free_models.state(fake_lookup(var))
            self.assertEqual(got["state"], "needs_key")
            self.assertIn("only Groq", got["text"])
            out = io.StringIO()
            self.assertEqual(free_models.cli("status", key_lookup=fake_lookup(var), out=out), 0)
            self.assertIn("Needs a Groq key", out.getvalue())
        self.assertEqual(free_models.path().read_text(encoding="utf-8"), old)
        self.assertEqual(free_models.state(fake_lookup("GROQ_API_KEY")), {"state": "on", "text": ""})
        self.assertIn("none is saved", free_models.state(fake_lookup())["text"])

    def test_file_off_with_a_key_is_off(self):
        self.packed()
        self.keys("GROQ_API_KEY", "GEMINI_API_KEY")
        free_models.write(False)
        self.assertFalse(free_models.allowed(True))

    def test_an_error_is_off(self):
        self.packed()
        with mock.patch.object(free_models, "_default_lookup", side_effect=RuntimeError("boom")):
            free_models.write(True)
            self.assertFalse(free_models.opted_in())
        with mock.patch.object(free_answer, "_allowed", wraps=free_answer._allowed), \
                mock.patch.object(free_models, "allowed", side_effect=RuntimeError("boom")):
            self.assertFalse(free_answer.enabled({"free_answer": {"enabled": True}}))

    def test_packed_reads_doubt_as_packed(self):
        with mock.patch("offload_plan.owners_copy", side_effect=RuntimeError("boom")):
            self.assertTrue(free_models.packed())
        with mock.patch("offload_plan.owners_copy", return_value=False):
            self.assertTrue(free_models.packed())

    def test_bad_file_counts_as_never_made(self):
        self.packed()
        self.keys("GROQ_API_KEY")
        free_models.data_dir().mkdir(parents=True, exist_ok=True)
        free_models.path().write_text('{"on": "yes"}', encoding="utf-8")
        self.assertIsNone(free_models.read())
        self.assertFalse(free_models.opted_in())

    def test_offload_follows_the_choice(self):
        self.packed()
        offload.set_switch(True)                    # an older friend yes
        self.assertTrue(offload.enabled({}))        # no choice file: as before
        free_models.write(False)
        self.assertFalse(offload.enabled({"offload": {"enabled": True}}))
        free_models.write(True)
        self.assertTrue(offload.enabled({}))
        offload.set_switch(False)
        self.assertFalse(offload.enabled({}))


class CliTests(Base):
    def run_cli(self, action, *present):
        out = io.StringIO()
        rc = free_models.cli(action, key_lookup=fake_lookup(*present), out=out)
        return rc, out.getvalue()

    def test_no_key_value_in_any_output(self):
        self.packed()
        for action in ("status", "on", "status", "off", "status", "nonsense"):
            rc, text = self.run_cli(action, "GROQ_API_KEY", "GEMINI_API_KEY")
            self.assertNotIn(FAKE_KEY, text, action)
            self.assertNotIn("MadeUpForTests", text, action)
            saved = free_models.path().read_text(encoding="utf-8") if free_models.path().exists() else ""
            self.assertNotIn("MadeUpForTests", saved)

    def test_on_without_a_key_refuses_and_writes_nothing(self):
        self.packed()
        rc, text = self.run_cli("on")
        self.assertEqual(rc, 1)
        self.assertIn("No Groq key", text)
        self.assertIsNone(free_models.read())

    def test_on_then_off(self):
        self.packed()
        rc, text = self.run_cli("on", "GROQ_API_KEY", "GEMINI_API_KEY")
        self.assertEqual(rc, 0)
        self.assertEqual(free_models.read()["providers"], ["groq"])
        self.assertTrue(free_models.read()["on"])
        self.assertIs(offload.switch_state(), True)
        rc, text = self.run_cli("off", "GROQ_API_KEY")
        self.assertEqual(rc, 0)
        self.assertFalse(free_models.read()["on"])
        self.assertIs(offload.switch_state(), False)

    def test_models_prints_the_monthly_check(self):
        rc, text = self.run_cli("models")
        self.assertEqual(rc, 0)
        self.assertIn("once a month", text)

    def test_bad_action(self):
        self.assertEqual(self.run_cli("maybe")[0], 2)

    def test_status_names_the_copy(self):
        self.packed(False)
        self.assertIn("owner's copy", self.run_cli("status")[1])
        self.packed(True)
        free_models.write(True)
        text = self.run_cli("status")[1]
        self.assertTrue(text.startswith("Free models: off"))
        self.assertIn("Needs a Groq key", text)

    def test_relay_cli_has_the_command(self):
        import relay as relay_core
        with mock.patch.object(free_models, "cli", return_value=0) as cli:
            with mock.patch("sys.stdout", io.StringIO()):
                self.assertEqual(relay_core._cli(["free", "off"]), 0)
        self.assertEqual(cli.call_args.args[0], "off")


class InstallerApplyTests(Base):
    def setUp(self):
        super().setUp()
        self.rs = _import_pack("relay_setup")
        self.dir = tempfile.mkdtemp(prefix="relay-free-apply-")
        self.addCleanup(__import__("shutil").rmtree, self.dir, True)
        with open(os.path.join(self.dir, "config.json"), "w", encoding="utf-8") as f:
            json.dump({"offload": {"enabled": False, "privacy": "strict", "reach": "narrow"}}, f)

    def choice(self):
        p = os.path.join(self.dir, "data", self.rs.FREE_CHOICE)
        return json.loads(Path(p).read_text(encoding="utf-8")) if os.path.exists(p) else None

    def test_friend_yes_writes_the_choice_after_the_switch(self):
        seen = []

        def cli(d, argv):
            seen.append((argv, self.choice()))
            return 0
        self.rs.free_models_apply(self.dir, owner=False, cli=cli, providers=["groq", "made-up", "gemini"])
        self.assertEqual(seen, [(["offload", "on"], None)])          # nothing was "on" before the switch ran
        self.assertEqual(self.choice()["providers"], ["groq"])
        self.assertIs(self.choice()["on"], True)
        cfg = json.loads(Path(self.dir, "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["offload"]["privacy"], "strict")       # a friend copy keeps strict

    def test_failed_switch_leaves_no_on_behind(self):
        with self.assertRaises(self.rs.SetupError):
            self.rs.free_models_apply(self.dir, owner=False, cli=lambda d, a: 1, providers=["groq"])
        self.assertIsNone(self.choice())

    def test_the_file_is_what_free_models_reads(self):
        rec = self.rs.free_choice_write(self.dir, True, ["groq"])
        with mock.patch.dict(os.environ, {"RELAY_DATA_DIR": os.path.join(self.dir, "data")}):
            self.assertEqual(free_models.read()["providers"], ["groq"])
        self.assertTrue(rec.endswith(free_models.NAME))


class PackTests(unittest.TestCase):
    def setUp(self):
        self.bp = _import_pack("build_pack")

    def test_pack_carries_everything_off_with_no_opt_in(self):
        src = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        for public in (False, True):
            cfg, _ = self.bp.make_config(src, dt.date(2026, 12, 13), public=public)
            self.assertIs(cfg["free_answer"]["enabled"], False)
            self.assertIs(cfg["free_brain"]["enabled"], False)
            off = cfg["offload"]
            self.assertEqual((off["enabled"], off["privacy"], off["reach"], off["code_piece"], off["file_roots"]),
                             (False, "strict", "narrow", False, []))
            self.assertNotIn("plan", off)
            self.assertNotIn("free_models", json.dumps(cfg))            # the choice is never in the config

    def test_pack_ships_the_module_and_no_choice_file(self):
        self.assertIn("free_models.py", self.bp.RELAY_MODULES)
        self.assertTrue(any("data/" == p for p in self.bp.FORBIDDEN_PATH_PARTS))   # data/ never ships

    def test_mod_reads_the_choice_only_in_a_pack(self):
        src = (ROOT / "mod" / "relay-router" / "hooks" / "free.tsx").read_text(encoding="utf-8")
        self.assertRegex(src, r"(?m)^const PACKED = false\b")
        packed = self.bp.rewrite_free(src)
        self.assertRegex(packed, r"(?m)^const PACKED = true\b")

    def test_touched_files_pass_the_pack_scan(self):
        files = [ROOT / "free_models.py", ROOT / "free_keys.py", PACK / "src" / "relay_setup.py",
                 PACK / "src" / "Relay-Common.ps1", PACK / "src" / "Install-Relay.ps1", PACK / "mac" / "install.sh",
                 PACK / "mac" / "RelayApp.applescript"]
        for f in files:
            self.assertEqual(self.bp.scan_text(f.read_text(encoding="utf-8", errors="ignore"), f.name), [], f.name)
        for f in (PACK / "src" / "Relay-Common.ps1", PACK / "src" / "Install-Relay.ps1"):
            self.assertFalse(any(b > 127 for b in f.read_bytes()), f.name)


class UpdatePathTests(unittest.TestCase):
    """Rule 177: an update never asks; the step is for a first install only."""

    def test_windows_installer_never_asks_on_update(self):
        text = (PACK / "src" / "Install-Relay.ps1").read_text(encoding="utf-8", errors="ignore")
        self.assertRegex(text, r"\$askFree = \(-not \$isUpdate\)")
        calls = [m.start() for m in re.finditer(r"Invoke-FreeModelsChoice", text)]
        self.assertEqual(len(calls), 1)
        guard = text.rfind("if ($askFree) {", 0, calls[0])
        self.assertGreater(guard, 0)
        self.assertNotIn("\n    }", text[guard:calls[0]])        # the only call sits inside the $askFree block

    def test_mac_installer_never_asks_on_update(self):
        path = PACK / "mac" / "install.sh"
        if not path.exists():
            self.skipTest("installer missing")
        text = path.read_text(encoding="utf-8")
        block = text[text.index("# ---- 5b. Free AI models"):]
        self.assertIn('if [ "$FRESH" = 1 ] || [ -n "$FREE" ]; then', block[:2000])

    def test_mac_step_with_no_asks_nothing_and_writes_nothing(self):
        import free_keys
        asked, said = [], []
        d = tempfile.mkdtemp(prefix="relay-free-no-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        rc = free_keys.run_install(d, free="no", ask_yes=lambda *a: asked.append(a) or True, say=said.append,
                                   keys=lambda *a, **k: self.fail("asked for keys"),
                                   apply=lambda *a, **k: self.fail("switched on"))
        self.assertEqual((rc, asked), (0, []))
        self.assertFalse(os.path.exists(os.path.join(d, "data", free_models.NAME)))


class WordingTests(unittest.TestCase):
    """The friend reads the same words on Windows and on the Mac."""

    def test_same_lines_on_both(self):
        import free_keys
        ps = (PACK / "src" / "Relay-Common.ps1").read_text(encoding="utf-8")
        self.assertIn("$FreeTitle = '" + free_keys.TITLE + "'", ps)
        for step in free_keys.PROVIDERS[0]["steps"]:
            self.assertIn(step.replace("'", "''"), ps)
        for line in free_keys.WORDS[:3]:           # the last line names each system's own off switch
            self.assertIn(line.replace("this computer", "this PC").replace("'", "''"), ps)


if __name__ == "__main__":
    unittest.main()
