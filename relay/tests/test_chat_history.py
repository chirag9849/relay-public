"""A claude.ai chat's later message is picked with its last exchange (/route "history"): fakes only, no network."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "hooks")]
import route_hook  # noqa: E402
import server  # noqa: E402
import smart_route as sr  # noqa: E402

LATER = "now do the same for the second table and explain what changed"
SAID = [{"role": "user", "text": "compare the zebra ledgers"}, {"role": "assistant", "text": "I can rebuild the zebra model next."}]
CFG = {"smart_router": {"enabled": True, "plan": True}, "router_v5": {"enabled": True, "code_followups": "chat"}}


class History(unittest.TestCase):
    def ask(self, history, text=LATER, answer="opus", **kw):
        """(what each question to the reader held, the plan, every file written meanwhile)."""
        sent = []

        def request(o, config, system, user, *a, **k):
            sent.append(user)
            sr.LAST["reason"] = None if answer else "timeout"
            return answer and json.dumps({"model": answer, "effort": "low", "confidence": 0.9, "category": "other", "why": "x"})
        req = {"text": text, "typed": text, "first": False, "surface": "extension", "current": "sonnet", "chat_tokens": 30000,
               "log": True, "history": history, **kw}
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, \
                mock.patch.dict(os.environ, {"RELAY_DATA_DIR": tmp, "RELAY_NO_SMART": "0"}), mock.patch.object(route_hook, "DATA_DIR", Path(tmp)), \
                mock.patch.object(sr, "_request", side_effect=request):
            plan = route_hook.surface_plan(req, CFG)
            kept = b"".join(p.read_bytes() for p in Path(tmp).rglob("*") if p.is_file())
        return sent, plan, kept

    def test_read_with_the_chat_and_kept_nowhere(self):
        sent, plan, kept = self.ask(SAID)
        self.assertEqual(len(sent), 1)                       # not a second question about the words alone
        self.assertIn("HIM: compare the zebra ledgers\nCLAUDE: I can rebuild the zebra model next.", sent[0])
        self.assertIn("not a coding one", sent[0])
        self.assertEqual((plan["rec"], plan["v5"]["stage"]), ("opus", "quick_opus"))
        self.assertIn(b"quick_opus", kept)      # the pick is logged,
        self.assertNotIn(b"zebra", kept)                                   # the chat is not
        self.assertNotIn("zebra", json.dumps(plan))

    def test_without_it_all_is_as_before(self):
        for why, history, kw in (("older extension", [], {}), ("private words in the chat", [
                {"role": "user", "text": "my card is 4111 1111 1111 1111"}, SAID[1]], {})):
            with self.subTest(why):
                sent, plan, _ = self.ask(history, **kw)
                self.assertEqual(len(sent), 1)
                self.assertTrue(sent[0].startswith("Header: "))
                self.assertNotIn("4111", sent[0])
                self.assertEqual(plan["router"], "haiku")
        for why, kw in (("private message", {"text": "my card is 4111 1111 1111 1111, now do the same for it"}),
                        ("short reply", {"text": "yes, do it"})):
            with self.subTest(why):
                self.assertEqual(self.ask(SAID, **kw)[0], [])

    def test_a_late_answer_is_asked_again(self):
        _, plan, _ = self.ask(SAID, answer=None)
        self.assertEqual(plan["reason"], "timeout")
        self.assertTrue(server._unread(plan))

    def test_odd_history_is_dropped(self):
        for odd in (None, "x", {"role": "user"}, [1, None, {"role": "system", "text": "x"}, {"role": "user", "text": 5}, {"role": "user", "text": " "}]):
            self.assertEqual(server._history(odd), [])
        self.assertEqual(server._history([{**SAID[0], "extra": 1}, "x", SAID[1]]), SAID)
        self.assertLess(len(server._history([{"role": "assistant", "text": "a" * 90000}])[0]["text"]), 2100)


if __name__ == "__main__":
    unittest.main()
