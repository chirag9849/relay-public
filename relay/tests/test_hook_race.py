"""Two turns that overlap must not lose each other's saved state (audit, 4 Dec 2026). route_hook.save_state read the
file, merged its chat and wrote it back with no lock: a second writer between the read and the write was undone.
Temp folders only; the slow read is made by a patched load_state."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

RELAY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RELAY))
sys.path.insert(0, str(RELAY / "hooks"))

import route_hook  # noqa: E402

REAL_LOAD = route_hook.load_state


def slow_load(path=None):
    state = REAL_LOAD(path)
    time.sleep(0.05)              # the window in which another turn writes
    return state


class HookRaceTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="relay-race-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = self.dir / "hook_state.json"

    def writers(self, sessions, fn):
        gate = threading.Barrier(len(sessions))
        errors = []

        def run(sid):
            try:
                gate.wait()
                fn(sid)
            except Exception as err:           # pragma: no cover - reported below
                errors.append(err)
        threads = [threading.Thread(target=run, args=(s,)) for s in sessions]
        for th in threads:
            th.start()
        for th in threads:
            th.join(10)
        self.assertEqual(errors, [])

    def test_two_chats_saving_at_once_both_survive(self):
        sessions = [f"chat-{i}" for i in range(6)]

        def save(sid):
            state = {"sessions": {sid: {"mode": "ask", "ts": time.time()}}}
            route_hook.save_state(state, self.path, session=sid)
        # Six writers each hold the lock for slow_load's 0.05 s, so the last one waits about 0.3 s, near the real
        # 0.5 s fail-open wait on a slow machine (GitHub's Macs lost one chat on 10 Dec 2026). This test checks that
        # the lock keeps every chat, so it gives the wait room; test_a_held_lock_never_blocks_a_turn_for_long checks
        # the real wait.
        with mock.patch.object(route_hook, "load_state", slow_load), mock.patch.object(route_hook, "LOCK_WAIT_S", 10.0):
            self.writers(sessions, save)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(sorted(saved["sessions"]), sessions)
        self.assertEqual([p.name for p in self.dir.glob("*.tmp")], [])

    def test_a_held_lock_never_blocks_a_turn_for_long(self):
        """Another process holding the lock for ever: the write goes on after the short wait (fail open)."""
        import filelock
        lock = self.path.with_name(self.path.name + ".lock")
        with open(lock, "a+b") as other:
            filelock.try_lock(other)
            began = time.monotonic()
            route_hook.save_state({"sessions": {"s": {"ts": 1}}}, self.path, session="s")
            took = time.monotonic() - began
            filelock.unlock(other)
        self.assertLess(took, route_hook.LOCK_WAIT_S + 1.0)
        self.assertIn("s", json.loads(self.path.read_text(encoding="utf-8"))["sessions"])

    def test_no_filelock_still_writes(self):
        with mock.patch.dict(sys.modules, {"filelock": None}):
            route_hook.save_state({"sessions": {"s": {"ts": 1}}}, self.path, session="s")
        self.assertIn("s", json.loads(self.path.read_text(encoding="utf-8"))["sessions"])

    def test_turn_model_file_is_whole_and_a_later_turn_wins(self):
        with mock.patch.object(route_hook, "DATA_DIR", self.dir):
            route_hook.write_turn_model("chat/1", "opus", 7)
            target = self.dir / route_hook.TURN_DIR_NAME / "chat_1.json"
            first = json.loads(target.read_text(encoding="utf-8"))
            # a later turn has already written: an older turn finishing late does not replace it
            later = {**first, "model": "haiku", "ts": first["ts"] + 100}
            target.write_text(json.dumps(later), encoding="utf-8")
            route_hook.write_turn_model("chat/1", "sonnet", 8)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["model"], "haiku")
            # many writers at once: the file always reads as whole JSON
            self.writers([f"w{i}" for i in range(8)],
                         lambda sid: route_hook.write_turn_model("chat/2", sid, 1))
            body = json.loads((self.dir / route_hook.TURN_DIR_NAME / "chat_2.json").read_text(encoding="utf-8"))
            self.assertIn(body["model"], {f"w{i}" for i in range(8)})
            self.assertEqual(sorted(p.name for p in (self.dir / route_hook.TURN_DIR_NAME).glob("*.json")),
                             ["chat_1.json", "chat_2.json"])


if __name__ == "__main__":
    unittest.main()
