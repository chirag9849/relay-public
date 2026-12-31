"""Tests for message_share.py: nothing is shared any more; what was sent can still be deleted.

Fakes only: no network (the service is a fake urlopen), a temp data folder.
Run from relay/: python -m unittest tests.test_message_share -v
"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import message_share as M  # noqa: E402
import shared_learning as SL  # noqa: E402

PROOF = {"payload": "p", "sig": "s"}
URL = "http://127.0.0.1:9"


class Forget(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="relay-share-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.queue = self.dir / "share_queue.jsonl"
        self.queue.write_text('{"text": "hello"}\n', encoding="utf-8")
        self.code, self.posts, self.out = 200, [], []

    def web(self, req, timeout=None):
        self.posts.append((req.full_url.replace(URL, ""), json.loads(req.data)))
        if self.code == 0:
            raise OSError("down")
        if self.code != 200:
            raise urllib.error.HTTPError(req.full_url, self.code, "x", {}, io.BytesIO(b"{}"))
        return io.BytesIO(b'{"deleted": 1}')

    def sl(self, proof=PROOF):
        return SL.SharedLearning({"shared": {"enabled": True, "endpoint": URL}}, data_dir=self.dir, urlopen=self.web,
                                 proof_fn=lambda: proof)

    def window(self, typed, proof=PROOF):
        M.main([], input_fn=lambda p: typed, out=self.out.append, sl=self.sl(proof))
        return " ".join(self.out)

    def test_forget_clears_the_old_queue_and_asks_the_service_to_delete(self):
        self.assertEqual(M.forget(self.sl()), "deleted")
        self.assertEqual(self.posts, [("/v1/messages/forget", {"proof": PROOF})])
        self.assertFalse(self.queue.exists())

    def test_a_delete_that_did_not_reach_the_service_can_be_run_again(self):
        # also for someone who had typed stop in an older version (data/message_share.json)
        (self.dir / "message_share.json").write_text('{"epoch": 1, "answer": "no", "at": 2}', encoding="utf-8")
        self.code = 0
        self.assertIn("could not reach", self.window("stop"))
        self.assertFalse(self.queue.exists())
        self.code = 200
        self.assertIn("has been deleted", self.window("stop"))
        self.assertEqual([p for p, _ in self.posts], ["/v1/messages/forget"] * 2)

    def test_anything_else_sends_nothing(self):
        said = self.window("start")
        self.assertIn("has ended", said)
        self.assertEqual(self.posts, [])

    def test_the_owner_pc_is_not_asked(self):
        self.assertIn("does not apply", self.window("stop", proof=None))
        self.assertEqual(self.posts, [])


if __name__ == "__main__":
    unittest.main()
