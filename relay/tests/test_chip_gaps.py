"""/route for the desk helper's chip: Fable as the current model, and the Code chat's real size for the costs and the
stay-or-switch line (4 Dec 2026). Stand-in server, temp folders, no network. Run from the relay folder:
    python -m unittest tests.test_chip_gaps -v
"""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest import mock

import msg_stats
from tests.test_server_v4 import V4Case

OPTIONS = {m: {"conf": c, "effort": e} for m, c, e in
           (("haiku", 0.5, "low"), ("sonnet", 0.9, "medium"), ("opus", 0.97, "high"))}
CHIP = {"text": "fix the export button", "current": "opus", "chat_tokens": 3_000, "surface": "code"}


class CodeChatSizeTests(V4Case):
    def setUp(self):
        super().setUp()
        self.next_plan = {"rec": "sonnet", "ask": True, "options": OPTIONS, "router": "rules", "category": "coding_agentic"}
        tmp = Path(self.tmp.name)
        self.app, self.projects = tmp / "app", tmp / "projects"
        for p in (mock.patch.dict(os.environ, {"RELAY_APP_SESSIONS": str(self.app)}),
                  mock.patch.object(msg_stats, "PROJECTS", self.projects)):
            p.start()
            self.addCleanup(p.stop)

    def focus_chat(self, tokens):
        (self.app / "a" / "b").mkdir(parents=True)
        (self.app / "a" / "b" / "local_1.json").write_text(
            json.dumps({"cliSessionId": "s1", "lastFocusedAt": 5}), encoding="utf-8")
        (self.projects / "p").mkdir(parents=True)
        row = {"type": "assistant", "message": {"id": "m1", "model": "claude-opus-5-5", "usage": {"input_tokens": tokens}}}
        (self.projects / "p" / "s1.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")

    def route(self, **more):
        status, _, body = self.post_json("/route", dict(CHIP, **more))
        self.assertEqual(status, 200)
        return body

    def test_the_focused_chats_real_size_brings_the_stay_or_switch_line(self):
        before = self.route()
        self.assertIsNone(before["switch"], "no chat found: the chip's 3,000 stands")
        self.focus_chat(150_000)
        after = self.route()
        self.assertEqual((after["switch"]["from"], after["switch"]["to"]), ("opus", "sonnet"))
        self.assertGreater(after["options"]["opus"]["cost_inr"], before["options"]["opus"]["cost_inr"])
        self.assertEqual(self.plans[-1]["chat_tokens"], 3_000, "the router still sees the chip's own count")

    def test_the_chips_count_stands_outside_the_code_tab_and_on_a_new_screen(self):
        self.focus_chat(150_000)
        self.assertIsNone(self.route(surface="desktop", first=False, chat_tokens=19_000)["switch"])
        self.assertIsNone(self.route(chat_tokens=50)["switch"])
        self.assertIsNone(self.route(chat_tokens=0)["switch"])

    def test_fable_is_kept_as_the_current_model(self):
        self.focus_chat(150_000)
        body = self.route(current="fable")
        self.assertEqual(self.plans[-1]["current"], "fable")
        self.assertEqual(body["switch"]["from"], "fable")


if __name__ == "__main__":
    unittest.main()
