"""Used Relay counts a range of strength, not only the exact model (rule 161, 29 Nov 2026)."""
import json
import unittest

import msg_stats as m


class Followed(unittest.TestCase):
    def test_his_examples_and_the_edges(self):
        for pick, pe, used, ue, want in (
                ("sonnet", "medium", "sonnet", "high", True), ("sonnet", "medium", "sonnet", "low", True),
                ("sonnet", "xhigh", "opus", "low", True), ("sonnet", "xhigh", "opus", "medium", True),
                ("sonnet", "medium", "sonnet", "xhigh", False), ("sonnet", "medium", "opus", "low", False),
                ("opus", "high", "sonnet", "high", False), ("opus", None, "opus", "max", True),
                ("sonnet", None, "opus", "low", False), ("opus", "low", None, None, False)):
            self.assertIs(m.followed(pick, pe, used, ue), want, (pick, pe, used, ue))

    def test_turns_keep_the_effort_of_the_reply(self):
        rows = [{"type": "user", "message": {"content": "make the header blue"}},
                {"type": "assistant", "effort": "high", "message": {"id": "a", "model": "claude-sonnet-5-5", "content": []}}]
        data = "\n".join(json.dumps(r) for r in rows).encode()
        self.assertEqual(m.turns(data)[0]["effort"], "high")


if __name__ == "__main__":
    unittest.main()
