"""Relay uses only the key it was given: RELAY_ANTHROPIC_API_KEY. It never uses ANTHROPIC_API_KEY.

No network, and the real environment and registry are never read: the process environment is patched and the
Windows user environment (relay._windows_user_env) is replaced by a fake that records every name asked for.
Run from relay/: python -m unittest tests.test_own_key -v
"""
from __future__ import annotations

import os
import sys
import unittest
import urllib.error
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import relay  # noqa: E402

try:                                   # these need the rest of the project (judge is Windows only)
    import smart_route  # noqa: E402
except ImportError:
    smart_route = None
try:
    import judge  # noqa: E402
except ImportError:
    judge = None

OWN, OLD = "RELAY_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY"
FREE = ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY")
SHARED_VALUE = "test-shared-not-a-key"
OWN_VALUE = "test-own-not-a-key"


@contextmanager
def fake_env(process: dict | None = None, user: dict | None = None):
    """Process environment and Windows user environment holding no real key: only what the test passes in. Yields
    the list of user-environment names that were asked for."""
    asked: list[str] = []

    def fake_user(name: str):
        asked.append(name)
        return (user or {}).get(name)

    with mock.patch.dict(os.environ, process or {}):
        for n in (OWN, OLD, *FREE):
            if n not in (process or {}):
                os.environ.pop(n, None)
        with mock.patch.object(relay, "_windows_user_env", side_effect=fake_user):
            yield asked


class GetKeyTests(unittest.TestCase):

    def test_only_the_shared_key_gives_no_key(self):
        for process, user in (({OLD: SHARED_VALUE}, {}), ({}, {OLD: SHARED_VALUE}),
                              ({OLD: SHARED_VALUE}, {OLD: SHARED_VALUE})):
            with self.subTest(process=process, user=user), fake_env(process, user):
                self.assertIsNone(relay.get_key(OLD))
                self.assertIsNone(relay.get_key(OWN))

    def test_the_shared_key_is_never_even_looked_up(self):
        with fake_env({OLD: SHARED_VALUE}, {OLD: SHARED_VALUE}) as asked:
            relay.get_key(OLD)
            relay.get_key(OWN)
        self.assertNotIn(OLD, asked)
        self.assertEqual(set(asked), {OWN})

    def test_the_own_key_is_used_from_the_process_environment(self):
        with fake_env({OWN: " " + OWN_VALUE + " "}):
            self.assertEqual(relay.get_key(OLD), OWN_VALUE)      # an old config says ANTHROPIC_API_KEY
            self.assertEqual(relay.get_key(OWN), OWN_VALUE)

    def test_the_own_key_is_used_from_the_windows_user_environment(self):
        with fake_env({}, {OWN: OWN_VALUE}):
            self.assertEqual(relay.get_key(OLD), OWN_VALUE)
            self.assertEqual(relay.get_key(OWN), OWN_VALUE)

    def test_the_own_key_wins_when_both_exist(self):
        with fake_env({OLD: SHARED_VALUE, OWN: OWN_VALUE}, {OLD: SHARED_VALUE}):
            self.assertEqual(relay.get_key(OLD), OWN_VALUE)
        with fake_env({OLD: SHARED_VALUE}, {OLD: SHARED_VALUE, OWN: OWN_VALUE}):
            self.assertEqual(relay.get_key(OLD), OWN_VALUE)

    def test_a_changed_key_is_used_without_a_restart(self):
        # The server and Claude Code's hooks keep the environment they were started with. After the key is changed
        # in the Relay window, the saved (new) value must win over the old one still in this process.
        with fake_env({OWN: "test-old-not-a-key"}, {OWN: OWN_VALUE}):
            self.assertEqual(relay.get_key(OWN), OWN_VALUE)
            self.assertEqual(relay.get_key(OLD), OWN_VALUE)
        with fake_env({OWN: OWN_VALUE}, {}):                 # nothing saved: this process's value, as before
            self.assertEqual(relay.get_key(OWN), OWN_VALUE)

    def test_an_empty_own_key_is_no_key(self):
        with fake_env({OLD: SHARED_VALUE, OWN: "   "}, {OLD: SHARED_VALUE}):
            self.assertIsNone(relay.get_key(OLD))

    def test_free_cloud_providers_are_read_as_before(self):
        with fake_env({"GROQ_API_KEY": "test-groq"}, {"GEMINI_API_KEY": "test-gemini"}):
            self.assertEqual(relay.get_key("GROQ_API_KEY"), "test-groq")
            self.assertEqual(relay.get_key("GEMINI_API_KEY"), "test-gemini")
            self.assertIsNone(relay.get_key("OPENROUTER_API_KEY"))
            self.assertIsNone(relay.get_key(""))


@unittest.skipIf(smart_route is None, "smart_route needs the rest of the project")
class ModelPickingTests(unittest.TestCase):

    def request(self, opener):
        o = smart_route._opts({"smart_router": {"enabled": True, "key_env": OLD}})
        return smart_route._request(o, {}, [], "hello", 10, 1.0, opener, "route", False)

    def test_with_only_the_shared_key_no_call_is_made(self):
        opener = mock.Mock(side_effect=AssertionError("a paid call was made"))
        with fake_env({OLD: SHARED_VALUE}, {OLD: SHARED_VALUE}), \
                mock.patch.object(smart_route, "_post", side_effect=AssertionError("a paid call was made")):
            self.assertIsNone(self.request(opener))
        self.assertEqual(smart_route.LAST["reason"], "no_key")
        opener.assert_not_called()

    def test_with_the_own_key_it_gets_past_the_key_check(self):
        opener = mock.Mock()
        with fake_env({OWN: OWN_VALUE}), mock.patch.object(smart_route, "_paused", return_value=False), \
                mock.patch.object(smart_route.budget, "reserve", return_value=False):
            self.assertIsNone(self.request(opener))
        self.assertEqual(smart_route.LAST["reason"], "budget")   # stopped later, by the budget, not by the key
        opener.assert_not_called()


@unittest.skipIf(judge is None, "judge needs the rest of the project and Windows")
class ReplyCheckTests(unittest.TestCase):

    def test_with_only_the_shared_key_no_call_is_made(self):
        with fake_env({OLD: SHARED_VALUE}, {OLD: SHARED_VALUE}), \
                mock.patch.object(judge.urllib.request, "urlopen") as urlopen:
            post = judge.default_post(judge.opts(None))
            self.assertEqual(post({"model": "m"}), ("nokey", None))
        urlopen.assert_not_called()

    def test_with_the_own_key_the_call_is_tried(self):
        refused = urllib.error.URLError(ConnectionRefusedError())
        with fake_env({OWN: OWN_VALUE}), mock.patch.object(judge.urllib.request, "urlopen", side_effect=refused) as urlopen:
            post = judge.default_post(judge.opts(None))
            self.assertEqual(post({"model": "m"})[0], "offline")
        urlopen.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
