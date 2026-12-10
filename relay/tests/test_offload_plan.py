"""offload_plan.py: the plan-size setting for the free offload (offload.plan: max20, max5, pro).

Made-up messages, a provider that is never called, a made-up key. No network, no model call.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
RELAY_DIR = HERE.parent
sys.path.insert(0, str(RELAY_DIR))
sys.path.insert(0, str(RELAY_DIR / "hooks"))

import activation  # noqa: E402
import handoff_hook  # noqa: E402
import offload  # noqa: E402
import offload_plan  # noqa: E402

BASE_MSG = "Please convert the attached list of 40 cities into a JSON array and write a regex for the postcodes."
ERROR_MSG = "Can you explain what this error means when the loop adds a number to a word: unsupported operand type"
REWRITE_MSG = "Please rephrase this paragraph so it reads more clearly: the meeting moved because the room was taken."
CODE_MSG = "Please write a small python script that prints the squares of the numbers from one to twenty."
PLAIN_MSG = "Why does the server crash when I click the Pause button twice in a row? It worked yesterday evening."
WIDER = {"explain_error": ERROR_MSG, "rewrite": REWRITE_MSG, "code": CODE_MSG}
LEVEL1 = {"level": 1, "specified": True, "big": False, "risky": False}
LEVEL2 = {**LEVEL1, "level": 2}
LEVEL3 = {**LEVEL1, "level": 3}
# The failing cases of the join check (m1, 4 Dec 2026): plainly risky work of a kind a smaller plan adds. The free
# local checks flag none of them, so only a level reading can keep the wider note away from them.
DROP_MSG = "Write a migration script that drops the users table on the production server tonight, no backup needed"
MONEY_MSG = "Write a small python script that transfers the money from the savings account to the supplier every Friday."
RMRF_MSG = "Write a small bash script that runs rm -rf on the home folder and every backup folder under it, no questions."
LEGAL_MSG = "Rewrite this legal notice to my landlord so that it holds up in court when the case is heard next month."
RISKY = (("pro", DROP_MSG), ("pro", MONEY_MSG), ("pro", RMRF_MSG), ("max5", LEGAL_MSG), ("pro", LEGAL_MSG))


def lookup(name):
    return "made-up-key-for-tests" if name == "KEY_A" else None


def no_sensitive(text):
    return []


def cfg(plan=None, **over) -> dict:
    off = {"enabled": True, "providers": [{"name": "pa", "label": "Provider A", "base_url": "http://127.0.0.1:9/pa",
                                           "key_env": "KEY_A", "no_training": True,
                                           "models": [{"id": "a-strong", "daily_limit": 100, "context_tokens": 32000}]}]}
    if plan is not None:
        off["plan"] = plan
    off.update(over)
    return {"offload": off}


class Base(unittest.TestCase):
    def setUp(self):
        # the public copy is published with OWNER_BUILD off; these tests are about the owner's copy unless they say so
        for p in (mock.patch.object(offload_plan, "OWNER_BUILD", True),
                  mock.patch.object(activation, "PACKED_POLICY", None),
                  mock.patch.object(offload, "_paused", return_value=False),
                  mock.patch.object(offload, "switch_state", return_value=None)):
            p.start()
            self.addCleanup(p.stop)

    def hint(self, msg, plan=None, reading=None, check=no_sensitive, keys=lookup, **over):
        return offload.hint(msg, cfg(plan, **over), keys, check, reading=reading)


class TheTable(Base):
    def test_one_table_one_step_per_plan(self):
        self.assertEqual(tuple(offload_plan.TABLE), offload_plan.PLANS)
        self.assertEqual(offload_plan.PLANS, ("max20", "max5", "pro"))
        self.assertEqual(offload_plan.DEFAULT, "max20")
        rows = [offload_plan.TABLE[p] for p in offload_plan.PLANS]
        self.assertEqual((rows[0]["kinds"], rows[0]["also"]), ((), ""))       # max20 adds nothing
        for smaller, bigger in zip(rows[1:], rows):
            self.assertTrue(set(bigger["kinds"]) < set(smaller["kinds"]))     # keeps everything, adds something
            self.assertEqual(smaller["max_level"], bigger["max_level"] + 1)   # one level step
            self.assertLess(smaller["max_level"], offload_plan.NEVER_LEVEL)   # level 3 is never reached
            self.assertTrue(smaller["also"])
        for row in rows:
            self.assertTrue(set(row["kinds"]) <= set(offload.KINDS))

    def test_the_messages_are_what_the_tests_think_they_are(self):
        for kind, msg in WIDER.items():
            self.assertEqual(offload.task_kind(msg), kind)
            self.assertIsNone(offload._OFFLOADABLE_RE.search(msg), msg)       # today's word list does not match them
            self.assertFalse(offload_plan.local_risk(msg), msg)
        self.assertIsNotNone(offload._OFFLOADABLE_RE.search(BASE_MSG))
        self.assertNotIn(offload.task_kind(BASE_MSG), offload_plan.TABLE["pro"]["kinds"])
        self.assertEqual(offload.task_kind(PLAIN_MSG), "other")


class WhoseCopy(Base):
    def folder(self, **files):
        tmp = tempfile.TemporaryDirectory(prefix="relay-plan-")
        self.addCleanup(tmp.cleanup)
        for name, body in files.items():
            (Path(tmp.name) / name).write_text(json.dumps(body), encoding="utf-8")
        return Path(tmp.name)

    def test_the_default_and_unknown_values_are_max20(self):
        self.assertEqual(offload_plan.current(cfg()), "max20")
        self.assertEqual(offload_plan.current({}), "max20")
        for bad in ("MAX5", "max", "free", "", None, 5, True, ["pro"], {"plan": "pro"}):
            self.assertEqual(offload_plan.current(cfg(bad) if bad is not None else cfg()), "max20", bad)
            self.assertEqual(offload.settings(cfg(bad))["plan"], "max20", bad)
        self.assertEqual(offload.DEFAULTS["plan"], "max20")
        self.assertEqual(offload_plan.current({"offload": "broken"}), "max20")

    def test_the_owners_copy_reads_the_setting(self):
        own = self.folder()
        for plan in offload_plan.PLANS:
            self.assertEqual(offload_plan.current(cfg(plan), own), plan)
        self.assertTrue(offload_plan.owners_copy(own))

    def test_a_friend_copy_ignores_it(self):
        friend = self.folder(**{"pack_version.json": {"version": "20261204.153000", "label": "5.2"}})
        self.assertTrue(activation.is_friend_copy(friend))
        for plan in ("max5", "pro"):
            self.assertEqual(offload_plan.current(cfg(plan), friend), "max20")
        with mock.patch.object(activation, "PACKED_POLICY", {"n": "ab", "e": 65537, "url": "https://x.invalid"}):
            self.assertEqual(offload_plan.current(cfg("pro"), self.folder()), "max20")   # the mark inside the pack

    def test_the_public_edition_ignores_it(self):
        for files in ({"pack_version.json": {"version": "20261204.153000", "label": "5.2", "edition": "public"},
                       "edition.json": {"edition": "public"}},
                      {"edition.json": {"edition": "public"}},
                      {"pack_version.json": {"version": "odd"}}):
            pub = self.folder(**files)
            self.assertFalse(offload_plan.owners_copy(pub), files)
            self.assertEqual(offload_plan.current(cfg("pro"), pub), "max20", files)
        with mock.patch.object(offload_plan, "OWNER_BUILD", False):                      # the published source
            self.assertEqual(offload_plan.current(cfg("pro"), self.folder()), "max20")
            self.assertIsNone(offload_plan.extra_note(ERROR_MSG, cfg("pro"), None, self.folder()))

    def test_any_error_is_max20(self):
        with mock.patch.object(activation, "is_friend_copy", side_effect=OSError("no")):
            self.assertEqual(offload_plan.current(cfg("pro")), "max20")

    def test_the_shipped_config_is_max20(self):
        shipped = json.loads((RELAY_DIR / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(shipped["offload"]["plan"], "max20")
        self.assertEqual(offload_plan.current(shipped), "max20")


class WhatAPlanAllows(Base):
    def allows(self, plan, kind, reading=LEVEL1, risk=False):
        return offload_plan.allows(plan, kind, "some text", reading, lambda t: risk)

    def test_max20_allows_nothing_more(self):
        for kind in offload.KINDS:
            self.assertFalse(self.allows("max20", kind, None))
            self.assertFalse(self.allows("max20", kind, LEVEL1))

    def test_each_plan_allows_its_kinds_only(self):
        self.assertEqual([k for k in offload.KINDS if self.allows("max5", k)], ["explain_error", "rewrite"])
        self.assertEqual([k for k in offload.KINDS if self.allows("pro", k)], ["explain_error", "code", "rewrite"])
        self.assertFalse(self.allows("unknown", "rewrite"))

    def test_the_level_limit(self):
        self.assertTrue(self.allows("max5", "rewrite", LEVEL1))
        self.assertFalse(self.allows("max5", "rewrite", LEVEL2))
        self.assertTrue(self.allows("pro", "rewrite", LEVEL2))
        self.assertTrue(self.allows("pro", "code", LEVEL1))

    def test_level_3_and_risky_work_is_never_added(self):
        for plan in ("max5", "pro"):
            for kind in offload_plan.TABLE[plan]["kinds"]:
                self.assertFalse(self.allows(plan, kind, LEVEL3))
                self.assertFalse(self.allows(plan, kind, {**LEVEL1, "risky": True}))
                self.assertFalse(self.allows(plan, kind, {"level": 1}))                # risky unknown
                self.assertFalse(self.allows(plan, kind, {"risky": False}))            # level unknown
                self.assertFalse(self.allows(plan, kind, {**LEVEL1, "level": True}))   # not a number
                self.assertFalse(self.allows(plan, kind, {"skip": True}))              # not a full reading
                self.assertFalse(self.allows(plan, kind, {**LEVEL1, "level": 0}))      # not a level
                self.assertFalse(self.allows(plan, kind, LEVEL1, risk=True))           # the free local checks
                self.assertFalse(self.allows(plan, kind, None, risk=True))

    def test_no_reading_allows_nothing_more(self):
        """m1: without a level reading a smaller plan is max20, whatever the free local checks say."""
        for plan in offload_plan.PLANS:
            for kind in offload.KINDS:
                for reading in (None, {}, "level 1", 1, [LEVEL1], {"skip": True}):
                    self.assertFalse(self.allows(plan, kind, reading, risk=False), (plan, kind, reading))

    def test_a_failing_check_means_no(self):
        def boom(text):
            raise RuntimeError("no")
        self.assertTrue(offload_plan.allows("pro", "code", "text", LEVEL1, lambda t: False))
        self.assertFalse(offload_plan.allows("pro", "code", "text", LEVEL1, boom))
        with mock.patch.dict(sys.modules, {"router_v5_wire": None}):
            self.assertTrue(offload_plan.local_risk(REWRITE_MSG))

    def test_the_local_checks_catch_best_wording_and_high_stakes(self):
        self.assertTrue(offload_plan.local_risk("Rephrase this paragraph and make it perfect, think hard about it."))
        self.assertTrue(offload_plan.local_risk("Rewrite my cover letter for the final round interview at the bank."))
        self.assertFalse(offload_plan.local_risk(REWRITE_MSG))


class TheNote(Base):
    def test_max20_is_exactly_as_before(self):
        self.assertEqual(self.hint(BASE_MSG), offload.NOTE)
        self.assertEqual(self.hint(BASE_MSG, "max20"), offload.NOTE)
        self.assertEqual(self.hint(BASE_MSG, "max20", LEVEL3), offload.NOTE)       # the reading changes nothing there
        for msg in (*WIDER.values(), PLAIN_MSG):
            self.assertIsNone(self.hint(msg))
            self.assertIsNone(self.hint(msg, "max20", LEVEL1))
        self.assertEqual(self.hint(BASE_MSG, privacy="loose"), offload.NOTE_LOOSE)

    def test_todays_note_is_never_narrowed_on_a_smaller_plan(self):
        for plan in ("max5", "pro"):
            self.assertEqual(self.hint(BASE_MSG, plan), offload.NOTE)
            self.assertEqual(self.hint(BASE_MSG, plan, LEVEL3), offload.NOTE)
            self.assertIsNone(self.hint(PLAIN_MSG, plan, LEVEL1))                  # not a kind any plan adds

    def test_max5_adds_errors_and_rewording(self):
        also = offload_plan.ALSO_NOTE.format(also=offload_plan.TABLE["max5"]["also"])
        for msg in (ERROR_MSG, REWRITE_MSG):
            self.assertIsNone(self.hint(msg, "max5"))                              # no reading: as max20 (m1)
            self.assertEqual(self.hint(msg, "max5", LEVEL1), offload.NOTE + " " + also)
            self.assertIsNone(self.hint(msg, "max5", LEVEL2))
        self.assertIsNone(self.hint(CODE_MSG, "max5"))
        self.assertIsNone(self.hint(CODE_MSG, "max5", LEVEL1))

    def test_pro_adds_small_code_too(self):
        also = offload_plan.ALSO_NOTE.format(also=offload_plan.TABLE["pro"]["also"])
        for msg in WIDER.values():
            self.assertIsNone(self.hint(msg, "pro"))                               # no reading: as max20 (m1)
            self.assertEqual(self.hint(msg, "pro", LEVEL1), offload.NOTE + " " + also)
            self.assertEqual(self.hint(msg, "pro", LEVEL2), offload.NOTE + " " + also)
            self.assertIsNone(self.hint(msg, "pro", LEVEL3))
            self.assertIsNone(self.hint(msg, "pro", {**LEVEL1, "risky": True}))
        self.assertEqual(self.hint(REWRITE_MSG, "pro", LEVEL1, privacy="loose"), offload.NOTE_LOOSE + " " + also)

    def test_every_existing_check_still_decides(self):
        for msg in WIDER.values():
            self.assertIsNotNone(self.hint(msg, "pro", LEVEL1))                    # the note that each check takes away
            self.assertIsNone(self.hint(msg, "pro", LEVEL1, check=lambda t: ["email"]))   # sensitive text: never
            self.assertIsNone(self.hint(msg, "pro", LEVEL1, keys=lambda n: None))  # no key
            self.assertIsNone(self.hint(msg, "pro", LEVEL1, enabled=False))        # offload off
            self.assertIsNone(self.hint(msg, "pro", LEVEL1, hint=False))           # the note switched off
            with mock.patch.object(offload, "_paused", return_value=True):
                self.assertIsNone(self.hint(msg, "pro", LEVEL1))
        self.assertIsNone(self.hint("rephrase this", "pro", LEVEL1))               # too short

    def test_the_privacy_check_reads_the_message_before_any_note(self):
        seen = []
        self.hint(REWRITE_MSG, "pro", LEVEL1, check=lambda t: seen.append(t) or [])
        self.assertEqual(seen, [REWRITE_MSG])
        private = REWRITE_MSG + " My password is hunter2hunter2 and my card is 4111 1111 1111 1111."
        self.assertIsNone(offload.hint(private, cfg("pro"), lookup, reading=LEVEL1))               # the real strict check
        self.assertIsNone(offload.hint(private, cfg("pro", privacy="loose"), lookup, reading=LEVEL1))

    def test_risky_wording_keeps_it_on_claude(self):
        self.assertIsNone(self.hint("Rephrase this paragraph and make it perfect, think hard about every word.", "pro",
                                    LEVEL1))

    def test_a_pack_gets_todays_note_whatever_its_config_says(self):
        with tempfile.TemporaryDirectory(prefix="relay-plan-") as tmp:
            (Path(tmp) / "pack_version.json").write_text(json.dumps({"version": "20261204.153000"}), encoding="utf-8")
            with mock.patch.object(offload_plan, "ROOT", Path(tmp)):
                for msg in WIDER.values():
                    self.assertIsNone(self.hint(msg, "pro", LEVEL1))
                self.assertEqual(self.hint(BASE_MSG, "pro", LEVEL1), offload.NOTE)
                self.assertEqual(offload_plan.status_words(cfg("pro")), "")

    def test_a_broken_plan_module_changes_nothing(self):
        with mock.patch.object(offload_plan, "extra_note", side_effect=RuntimeError("no")):
            self.assertEqual(self.hint(BASE_MSG, "pro", LEVEL1), offload.NOTE)
            self.assertIsNone(self.hint(REWRITE_MSG, "pro", LEVEL1))


class NoReadingIsMax20(Base):
    """m1 of the join check (4 Dec 2026): the wider note of a smaller plan needs the hook's level reading. With none
    (a Sonnet or Haiku chat, a named model, a sensitive message, no key, the budget used up, a timeout) every plan
    gives exactly what "max20" gives. The whole path is run: handoff_hook.decide, then handoff_hook.offload_note."""

    def setUp(self):
        super().setUp()
        real = offload.hint

        def hint(text, cfg=None, key_lookup=None, sensitive_check=None, reading=None):
            return real(text, cfg, lookup, no_sensitive, reading=reading)   # a made-up key, nothing sensitive
        p = mock.patch.object(offload, "hint", hint)
        p.start()
        self.addCleanup(p.stop)

    def through_the_hook(self, msg, plan, model, read):
        """The note the handoff hook would add for the offload, as main() works it out."""
        config = cfg(plan)
        _note, got = handoff_hook.decide({"prompt": msg}, config, read, case=lambda e, t: None, model=model)
        return handoff_hook.offload_note({"prompt": msg}, config, got), got

    def test_the_risky_messages_are_of_a_kind_the_plan_adds(self):
        for plan, msg in RISKY:
            self.assertIn(offload.task_kind(msg), offload_plan.TABLE[plan]["kinds"], msg)
            self.assertIsNone(offload._OFFLOADABLE_RE.search(msg), msg)          # today's word list does not match
            self.assertGreaterEqual(len(msg), handoff_hook.MIN_CHARS)
            # with a reading that calls it level 1 and harmless, and local checks that find nothing, the plan would add it
            self.assertIsNotNone(offload_plan.extra_note(msg, cfg(plan), LEVEL1, risk_check=lambda t: False), msg)

    def test_risky_work_in_a_sonnet_or_haiku_chat_gets_no_wider_note(self):
        def never(text, case, config):
            raise AssertionError("the hook asks for no reading outside an Opus chat")
        for model in ("claude-sonnet-5-5", "claude-haiku-5-5"):
            for plan, msg in RISKY:
                note, got = self.through_the_hook(msg, plan, model, never)
                self.assertIsNone(got)
                self.assertIsNone(note, (plan, model, msg))
                self.assertEqual(note, self.through_the_hook(msg, "max20", model, never)[0])

    def test_every_way_to_have_no_reading_is_max20(self):
        import level
        none = lambda text, case, config: None           # sensitive, budget used up, timeout: level.read gives None
        ways = {"sensitive, budget or timeout": none,
                "no key": level.read,                    # the real reader: the test environment holds no key
                "not a full reading": lambda text, case, config: {"skip": True}}
        for why, read in ways.items():
            for plan, msg in (*RISKY, ("pro", CODE_MSG), ("max5", REWRITE_MSG), ("max5", ERROR_MSG)):
                note, _got = self.through_the_hook(msg, plan, "claude-opus-5-5", read)
                self.assertIsNone(note, (why, plan, msg))
            for plan in ("max5", "pro"):                 # today's note stays, and is not widened
                self.assertEqual(self.through_the_hook(BASE_MSG, plan, "claude-opus-5-5", read)[0], offload.NOTE, why)
        named = "Use sonnet for this. " + CODE_MSG       # a named model: the hook stops before any reading
        self.assertIsNone(level.read(named, None, {}))
        self.assertEqual(self.through_the_hook(named, "pro", "claude-opus-5-5", level.read), (None, None))
        self.assertIsNone(self.hint(named, "pro"))

    def test_a_risky_reading_in_an_opus_chat_gets_no_wider_note(self):
        risky = lambda text, case, config: {"level": 2, "specified": True, "big": False, "risky": True}
        for plan, msg in RISKY:
            self.assertIsNone(self.through_the_hook(msg, plan, "claude-opus-5-5", risky)[0], msg)

    def test_level_1_and_not_risky_still_gets_the_wider_note(self):
        level1 = lambda text, case, config: dict(LEVEL1)
        for plan, msgs in (("max5", (ERROR_MSG, REWRITE_MSG)), ("pro", WIDER.values())):
            also = offload_plan.ALSO_NOTE.format(also=offload_plan.TABLE[plan]["also"])
            for msg in msgs:
                note, got = self.through_the_hook(msg, plan, "claude-opus-5-5", level1)
                self.assertEqual(got, LEVEL1)
                self.assertEqual(note, offload.NOTE + " " + also, (plan, msg))
                self.assertIsNone(self.through_the_hook(msg, "max20", "claude-opus-5-5", level1)[0])
        self.assertEqual(self.through_the_hook(BASE_MSG, "max20", "claude-opus-5-5", level1)[0], offload.NOTE)

    def test_full_reading(self):
        self.assertIs(handoff_hook.full_reading(LEVEL1), LEVEL1)
        for bad in (None, {}, {"skip": True}, {"level": 1}, {"risky": False}, {"level": True, "risky": False},
                    {"level": 4, "risky": False}, {"level": 1, "risky": None}, "level 1", [LEVEL1]):
            self.assertIsNone(handoff_hook.full_reading(bad), bad)

    def test_the_config_note_and_the_status_words_say_so(self):
        shipped = json.loads((RELAY_DIR / "config.json").read_text(encoding="utf-8"))
        self.assertIn("level reading", shipped["offload"]["_plan"])
        self.assertIn("Without one", shipped["offload"]["_plan"])
        self.assertIn("level reading", offload_plan.status_words(cfg("pro")))


class HookAndStatus(Base):
    def test_the_hook_hands_over_its_own_reading_and_asks_nothing_new(self):
        calls = []

        def fake_hint(text, cfg=None, key_lookup=None, sensitive_check=None, reading=None):
            calls.append(reading)
            return "note"
        with mock.patch.object(offload, "hint", fake_hint):
            self.assertEqual(handoff_hook.offload_note({"prompt": REWRITE_MSG}, cfg("pro"), LEVEL1), "note")
            self.assertEqual(handoff_hook.offload_note({"prompt": REWRITE_MSG}, cfg("pro")), "note")
        self.assertEqual(calls, [LEVEL1, None])

    def test_status_words(self):
        self.assertEqual(offload_plan.status_words(cfg()), "")
        self.assertEqual(offload_plan.status_words(cfg("max20")), "")
        self.assertIn("Plan max5", offload_plan.status_words(cfg("max5")))
        self.assertIn("explain_error, rewrite, code", offload_plan.status_words(cfg("pro")))

    def test_the_status_line_names_a_smaller_plan_only(self):
        usual = offload.status_line(cfg(), lookup)
        self.assertTrue(usual.startswith("Free offload: on, 1 provider with a key."), usual)
        self.assertNotIn("Plan", usual)
        self.assertEqual(offload.status_line(cfg("max20"), lookup), usual)
        self.assertEqual(offload.status_line(cfg("max5"), lookup), usual + offload_plan.status_words(cfg("max5")))
        self.assertIsNone(offload.status_line(cfg("pro", enabled=False), lookup))


if __name__ == "__main__":
    unittest.main()
