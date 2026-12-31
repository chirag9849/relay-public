"""claude_mem_full.py against a made-up home folder: no real claude-mem file, no process."""
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

import claude_mem_full as cmf

OLD = b'x;var N=900*1e3,N_r=5,q=1;var mge=900*1e3,lfr=.85,cfr=new Set(["overage"]);y'


class ClaudeMemFull(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home, self.data = Path(t.name) / "h", Path(t.name) / "d"
        self.mem = self.home / ".claude-mem"
        self.mem.mkdir(parents=True)
        self.calls = []

    def plugin(self, version="17.0.2", body=OLD):
        p = self.home / ".claude/plugins/cache/thedotmack/claude-mem" / version / "scripts/worker-service.cjs"
        p.parent.mkdir(parents=True)
        p.write_bytes(body)
        return p

    def settings(self, **kw):
        (self.mem / "settings.json").write_text(json.dumps({"CLAUDE_MEM_MODEL": "haiku", **kw}), encoding="utf-8")

    def worker(self, age_s):
        at = datetime.fromtimestamp(time.time() - age_s, timezone.utc).isoformat().replace("+00:00", "Z")
        (self.mem / "worker.pid").write_text(json.dumps({"pid": 1, "startedAt": at}), encoding="utf-8")

    def run_it(self, **kw):
        return cmf.apply(self.data, home=self.home, restart=lambda p: self.calls.append(p) or True, **kw)

    def read(self):
        return json.loads((self.mem / "settings.json").read_text(encoding="utf-8"))

    def test_no_plugin_changes_nothing(self):
        self.settings()
        self.assertEqual(self.run_it()["patched"], 0)
        self.assertEqual(self.read(), {"CLAUDE_MEM_MODEL": "haiku"})
        self.assertFalse(self.data.exists())

    def test_settings_rule_and_restart_once(self):
        p = self.plugin()
        self.settings(CLAUDE_MEM_QUOTA_THRESHOLD_FIVE_HOUR="0.95", CLAUDE_MEM_QUOTA_THRESHOLD_SEVEN_DAY="0.5",
                      CLAUDE_MEM_QUOTA_THRESHOLD_OVERAGE="0.95")
        self.worker(3600)
        self.assertEqual(self.run_it(), {"settings": True, "patched": 1, "restarted": True})
        s = self.read()
        self.assertEqual([s[k] for k in cmf.SETTINGS], ["1", "0.5", "1", "1", "false"])     # a chosen value stays
        self.assertEqual((s["CLAUDE_MEM_QUOTA_THRESHOLD_OVERAGE"], s["CLAUDE_MEM_MODEL"]), ("0.95", "haiku"))
        self.assertEqual(p.read_bytes(), OLD.replace(b"=.85,", b"=1,"))
        self.assertEqual(self.calls, [p])
        self.assertEqual(self.run_it(), {"settings": False, "patched": 0, "restarted": None})
        self.assertEqual(len(self.calls), 1)

    def test_a_number_put_back_later_stays(self):
        self.plugin()
        self.settings()
        self.run_it()
        self.settings(CLAUDE_MEM_QUOTA_THRESHOLD_FIVE_HOUR="0.95")
        self.run_it()
        self.assertEqual(self.read()["CLAUDE_MEM_QUOTA_THRESHOLD_FIVE_HOUR"], "0.95")

    def test_a_worker_started_after_the_change_is_left_running(self):
        p = self.plugin(body=OLD.replace(b"=.85,", b"=1,"))
        os.utime(p, (time.time() - 7200,) * 2)
        self.settings()
        self.worker(3600)
        self.assertEqual((self.run_it()["restarted"], self.calls), (None, []))

    def test_an_update_is_patched_again_and_an_unknown_file_is_not_touched(self):
        self.plugin()
        self.settings()
        self.run_it()
        new = self.plugin("18.0.0")
        odd = self.plugin("19.0.0", OLD + OLD)
        self.assertEqual(self.run_it()["patched"], 1)
        self.assertNotIn(b"=.85,", new.read_bytes())
        self.assertEqual(odd.read_bytes(), OLD + OLD)

    def test_light_memory_keeps_its_limits_and_full_later_raises_them(self):
        p = self.plugin()
        self.settings(CLAUDE_MEM_CHROMA_ENABLED="false")
        self.worker(3600)
        self.assertEqual(self.run_it(), {"settings": True, "patched": 0, "restarted": None})
        self.assertEqual(self.read(), {"CLAUDE_MEM_MODEL": "haiku", "CLAUDE_MEM_CHROMA_ENABLED": "false",
                                       "CLAUDE_MEM_CONTEXT_SHOW_TERMINAL_OUTPUT": "false"})     # still quiet
        self.assertEqual((p.read_bytes(), self.calls), (OLD, []))
        self.settings(CLAUDE_MEM_CHROMA_ENABLED="false", CLAUDE_MEM_CONTEXT_SHOW_TERMINAL_OUTPUT="true")
        self.run_it()
        self.assertEqual(self.read()["CLAUDE_MEM_CONTEXT_SHOW_TERMINAL_OUTPUT"], "true")          # once per PC
        self.settings()                                                                           # moved to Full
        self.assertEqual(self.run_it(), {"settings": True, "patched": 1, "restarted": True})
        self.assertEqual(self.read()["CLAUDE_MEM_QUOTA_THRESHOLD_FIVE_HOUR"], "1")

    def test_off_switch_and_missing_or_broken_settings(self):
        p = self.plugin()
        self.assertEqual(self.run_it(config={"claude_mem_full": False})["patched"], 0)
        self.assertEqual(p.read_bytes(), OLD)
        self.assertFalse(self.run_it()["settings"])                       # no file yet: tried again next time
        self.assertFalse((self.mem / "settings.json").exists())
        (self.mem / "settings.json").write_text("{broken", encoding="utf-8")
        self.assertFalse(self.run_it()["settings"])
        self.assertEqual((self.mem / "settings.json").read_text(), "{broken")


if __name__ == "__main__":
    unittest.main()
