"""A free model gets the whole message or none of it (second look, Dec 2026): the free brain reads the pasted block the
way /route and the button do, and a block or a draft that Relay holds only in part is never answered as if it were
whole. Made-up text only, no network. Run from relay/:  python -m unittest tests.test_free_whole_text -v"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import free_answer  # noqa: E402
import free_brain  # noqa: E402
from tests import test_free_brain  # noqa: E402  (its test case is used, not run again)
from tests.test_free_answer import _has_node  # noqa: E402
from tests.test_server_v3 import EXT_ORIGIN  # noqa: E402

BLOCK = ("The library opens at nine and closes at six. It is shut on public holidays for cleaning. Members may take "
         "four books at a time, and each loan lasts three weeks. ")
ASK = "Summarise this in three bullets"


class WholeTextTest(test_free_brain.EndpointTest):
    # only this file's own tests, not the base class's again
    test_decision_and_offer_for_allowed_callers = test_part_has_no_offer = None
    test_refused_for_others_bad_bodies_and_while_paused = test_off_still_answers_and_never_offers = None
    test_route_records_the_decision = None

    def setUp(self):
        super().setUp()
        self.sent = []

        def keep(messages):
            self.sent.append(messages[-1]["content"])
            return "- open nine to six\n- shut on holidays\n- four books, three weeks"
        self.httpd.free_answer.caller.text = keep

    def brain(self, **body):
        with mock.patch.object(free_answer.Answerer, "keys_ready", return_value=True):
            status, _, got = self.post_json("/free_brain", {"surface": "chat", **body}, origin=EXT_ORIGIN)
        self.assertEqual(status, 200)
        return got

    def test_the_brain_reads_the_pasted_block(self):
        got = self.brain(text=ASK, pasted=BLOCK, pasted_chars=len(BLOCK), attachments=1)
        self.assertEqual((got["verdict"], got["kind"], got["offer"]), ("free", "summary", True))

    def test_a_secret_in_the_pasted_block_is_private(self):
        got = self.brain(text="Rewrite this politely: hello there my friend of old",
                         pasted="my password is hunter22abc", attachments=1)
        self.assertEqual((got["private"], got["offer"]), (True, False))

    def test_the_message_counts_once_with_its_block(self):
        body = {"text": ASK, "first": True, "pasted": BLOCK, "pasted_chars": len(BLOCK), "attachments": 1}
        self.post_json("/route", body, origin=EXT_ORIGIN)
        self.brain(**body)
        s = free_brain.summary(30, now=self.now[0] + 1, data_dir_=Path(self.tmp.name))
        self.assertEqual(s["by_surface"]["chat"]["seen"], 1)

    def test_a_block_shown_only_in_part_is_never_offered_or_answered(self):
        body = {"text": ASK, "first": True, "pasted": BLOCK, "pasted_chars": 9000, "attachments": 1}
        _, _, plan = self.post_json("/route", body, origin=EXT_ORIGIN)
        self.assertFalse(plan["free_answer"]["eligible"])
        self.assertFalse(self.brain(**body)["offer"])
        _, _, got = self.post_json("/free_answer", {"op": "answer", **body}, origin=EXT_ORIGIN)
        self.assertEqual((got["ok"], got["code"]), (False, "attachment"))
        self.assertEqual(self.sent, [])

    def test_an_attachment_with_no_name_is_not_offered(self):
        got = self.brain(text="Explain what a P/E ratio is", attachments=1, files=[])
        self.assertEqual((got["verdict"], got["kind"], got["offer"]), ("claude", "attachment", False))

    def test_a_long_draft_is_refused_not_cut(self):
        text = ASK + ":\n" + BLOCK * 160           # about 26,000 characters, over free_brain's 24,000
        _, _, plan = self.post_json("/route", {"text": text, "first": True}, origin=EXT_ORIGIN)
        self.assertEqual((plan["free_answer"]["eligible"], plan["free_answer"]["code"]), (False, "too_long"))
        _, _, got = self.post_json("/free_answer", {"op": "answer", "text": text, "first": True}, origin=EXT_ORIGIN)
        self.assertEqual((got["ok"], got["code"]), (False, "too_long"))

    def test_a_draft_between_20000_and_24000_goes_whole(self):
        text = ASK + ":\n" + BLOCK * 125 + "The last line names the cat Biscuit."
        self.assertTrue(20_000 < len(text) < 24_000, len(text))
        _, _, got = self.post_json("/free_answer", {"op": "answer", "text": text, "first": True}, origin=EXT_ORIGIN)
        self.assertTrue(got["ok"], got)
        self.assertTrue("Biscuit" in self.sent[0], "the end of the draft was cut off")

    def test_brain_off_keeps_the_same_rule(self):
        self.cfg["free_brain"]["enabled"] = False
        body = {"text": ASK, "first": True, "pasted": BLOCK, "pasted_chars": 9000, "attachments": 1}
        _, _, got = self.post_json("/free_answer", {"op": "answer", **body}, origin=EXT_ORIGIN)
        self.assertEqual((got["ok"], got["code"]), (False, "attachments"))


def run_js(expr: str):
    js = f"const L=require({json.dumps(str(ROOT / 'ext' / 'logic.js'))});console.log(JSON.stringify({expr}))"
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30, check=True).stdout)


@unittest.skipUnless(_has_node(), "needs node")
class ChipOfferTest(unittest.TestCase):
    def test_the_brains_kinds_are_offered_with_their_cost(self):
        """/route offers the free brain's wider kinds too; the chip dropped them, and their rupees, as unknown."""
        for kind in free_brain.FREE_KINDS:
            got = run_js(f"L.normalizeFree({{eligible: true, kind: '{kind}', reason: 'r', claude_inr: 1.5}})")
            self.assertEqual((got["eligible"], got["kind"], got["claudeInr"]), (True, kind, 1.5), kind)

    def test_a_paste_known_only_by_its_lines(self):
        """Whole only when the text here has all the lines; the size is a guess and must not decide it."""
        def whole(label, text):
            chars = run_js(f"L.parseThumb({{testid: 'pasted', text: {json.dumps(label)}, preview: {json.dumps(text)}}}).chars")
            return not free_answer.unread_paste(text, chars)
        self.assertTrue(whole("Pasted content 40 lines", "\n".join(["a line of twenty char"] * 40)))
        self.assertFalse(whole("Pasted content 5 lines", "x" * 500), "a 500-character preview of long lines")
        self.assertFalse(whole("Pasted content 1 line", "x" * 500))
        self.assertFalse(whole("Pasted content 50 lines", "the first line"))
        self.assertFalse(whole("Pasted content 4,300 characters", "x" * 500))

    def test_the_desk_helper_knows_the_same_kinds(self):
        text = (ROOT / "deskhelper" / "DeskHelper.ps1").read_text(encoding="utf-8")
        listed = re.search(r"\$script:freeKinds = @\((.*?)\)", text).group(1)
        self.assertEqual(set(re.findall(r"'(\w+)'", listed)), set(free_brain.FREE_KINDS))


if __name__ == "__main__":
    unittest.main()
