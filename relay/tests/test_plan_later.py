"""On the person's own plan a claude.ai chat's later message is put to the reader too (route_hook.surface_plan)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "hooks")]
import route_hook  # noqa: E402

LATER = "now do the same for the second table and explain what changed"      # leans on the chat: the rules do not ask


class Reader:
    LAST = {}

    def __init__(self):
        self.asked = []

    def classify(self, text, ctx, config, **kw):
        self.asked.append(ctx)
        return {"model": "opus", "effort": "high", "confidence": 0.9, "category": "other", "why": "hard"}


class LaterMessage(unittest.TestCase):
    def ask(self, text=LATER, plan=True, surface="extension"):
        reader = Reader()
        config = {"smart_router": {"enabled": True, "plan": plan}, "router_v5": {"enabled": False}}      # no second reader
        req = {"text": text, "first": False, "surface": surface, "current": "sonnet", "chat_tokens": 2000}
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, \
                mock.patch.dict(os.environ, {"RELAY_DATA_DIR": tmp}), \
                mock.patch.object(route_hook, "DATA_DIR", Path(tmp)):
            got = route_hook.surface_plan(req, config, smart=reader)
        return reader.asked, got

    def test_asked_on_the_plan(self):
        asked, got = self.ask()
        self.assertEqual([(c["first"], c["current"], c["chat_tokens"]) for c in asked], [(False, "sonnet", 2000)])
        self.assertEqual((got["router"], got["rec"]), ("haiku", "opus"))

    def test_not_asked(self):
        for why, kw in (("key way", {"plan": False}), ("short reply", {"text": "yes go ahead"}),
                        ("code tab", {"surface": "code"})):
            with self.subTest(why):
                self.assertEqual(self.ask(**kw)[0], [])


if __name__ == "__main__":
    unittest.main()
